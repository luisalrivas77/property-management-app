"""Bank accounts, statement imports and transactions (docs/phases/phase-2.md §4.3, §7).

Transactions are immutable as imported (principle 6 applied to bank lines): the one column
that ever changes is excluded_as_duplicate_of, set once when a cross-format duplicate is
merged. Reconciliation works on balance anchors (D21): an opening balance per account and a
declared closing balance per import.
"""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Protocol, Self
from uuid import UUID

from pydantic import ConfigDict, Field, JsonValue, model_validator

from .allocation import AllocationCategory
from .common import (
    IbanInput,
    MaskedIban,
    Money,
    MutableRecord,
    NonNegativeMoney,
    Record,
    Schema,
    Sha256Hex,
)
from .enums import (
    BANK_ACCOUNT_KINDS,
    AccountKind,
    AccountPurpose,
    AccountSource,
    BalanceSource,
    Currency,
    DuplicateStatus,
    ImportStatus,
)
from .health import NameSource
from .household import ExchangeUpload, OwnershipShare, SetOwnershipBody

# Phase 6 D156: a depot or exchange's own number (a depot or customer number), masked to its
# last four characters like an IBAN's tail and HMAC'd for the statement routing of D164.
MaskedRef = Annotated[str, Field(pattern=r"^\*{4} [A-Z0-9]{4}$")]
ExternalRefInput = Annotated[str, Field(min_length=4, max_length=64)]

# --- Accounts ------------------------------------------------------------------------


class AccountCreate(Schema):
    # Validation errors never echo input: IBANs must not reach a log or an API error.
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    label: str = Field(min_length=1, max_length=100)
    bank: str = Field(min_length=1)
    # write-only; stored as iban_masked + keyed HMAC. Required for a bank kind, optional for a
    # depot (D156 amended in step 4: each quirion account prints its own IBAN), refused for an
    # exchange, a card or a wallet (phase 6 D156).
    iban: IbanInput | None = None
    opening_balance: Money  # the anchor (D21)
    opening_balance_on: date
    # One of the owners' private accounts: recognized by IBAN for owner transfers (phase 2
    # input point 1). It never holds transactions.
    is_owner_account: bool = False
    # Phase 6 D156. kind: the bank kinds, a credit card, a depot (step 4), an exchange (5a)
    # and since phase 7 step 1 a wallet (D179, its provider required); an aggregator is
    # refused. purpose:
    # None derives it from is_owner_account (an owner account is private, any other the
    # rental account), so a caller of phases 2-5 keeps its meaning until step 1. A credit card
    # (step 2b, D176) is taken too; it is always a private account.
    kind: AccountKind = AccountKind.BANK_CURRENT
    purpose: AccountPurpose | None = None
    provider: str | None = Field(default=None, min_length=1, max_length=100)
    # write-only: a depot's or exchange's own number, stored masked + HMAC'd (D156, D164); a
    # credit card's is the issuer's customer number, set by its first statement when absent
    # (D176 (3))
    external_ref: ExternalRefInput | None = None
    # Editable minimum operating buffer kept untouched by the proportional investment split.
    min_buffer: NonNegativeMoney = Decimal("0.00")

    @model_validator(mode="after")
    def _identity(self) -> Self:
        if self.kind in BANK_ACCOUNT_KINDS:
            if self.iban is None:
                raise ValueError("a bank account needs an IBAN")
            if self.external_ref is not None:
                raise ValueError("a bank account is identified by its IBAN, not external_ref")
        elif self.iban is not None and self.kind is not AccountKind.DEPOT:
            raise ValueError("only a bank account or a depot has an IBAN")
        return self


class PaymentIbanProposal(Schema):
    """The payment IBAN a card statement prints (D176 (4)), masked; POST
    /accounts/{id}/payment-iban with its import_id confirms it."""

    import_id: UUID
    payment_iban_masked: MaskedIban


class ConfirmPaymentIbanBody(Schema):
    import_id: UUID


class DepotIbanProposal(Schema):
    """The IBAN a depot's cash statement prints (phase 6 step 4, D156 amended), masked; POST
    /accounts/{id}/iban with its import_id confirms it (the D176 (4) pattern)."""

    import_id: UUID
    iban_masked: MaskedIban


class ExtraIban(Schema):
    """Phase 10 §7.47 2 (D635): an extra (clearing) IBAN of the account, masked; POST
    /accounts/{id}/extra-ibans/{id}/forget removes it („Vergessen“)."""

    id: UUID
    iban_masked: MaskedIban


class Account(MutableRecord):
    label: str
    bank: str
    iban_masked: MaskedIban | None  # None for a depot, an exchange or a wallet (D156)
    source: AccountSource
    opening_balance: Money
    opening_balance_on: date
    is_owner_account: bool
    # Phase 6 D156 (migration 0025)
    kind: AccountKind = AccountKind.BANK_CURRENT
    purpose: AccountPurpose = AccountPurpose.PRIVATE
    provider: str | None = None
    currency: Currency = Currency.EUR
    external_ref_masked: MaskedRef | None = None
    # Phase 6 D176 (credit_card only): the issuer's IBAN for payments to the card, confirmed
    # by a person (D176 (4), principle 3); the card's last four digits and the payment IBAN
    # the latest statement prints, when it is not the confirmed one, both read from the
    # card statements' statement.imported events.
    payment_iban_masked: MaskedIban | None = None
    card_last4: str | None = Field(default=None, pattern=r"^[0-9]{4}$")
    payment_iban_proposal: PaymentIbanProposal | None = None
    # Phase 6 step 4 (depot only): the IBAN the latest cash statement prints while it is not
    # the confirmed iban_masked, read from the statement.imported events.
    iban_proposal: DepotIbanProposal | None = None
    # Phase 10 §7.42 (D593): the IBAN (a card's payment IBAN) was learned from a transfer's
    # tick „Künftig solche Überträge automatisch verknüpfen“ and may be forgotten (POST
    # /accounts/{id}/learned-iban/forget), read from the account.iban_learned and
    # account.iban_forgotten events.
    iban_learned: bool = False
    # Phase 10 §7.47 2 (D635): the extra (clearing) IBANs the tick learned, in force.
    extra_ibans: list[ExtraIban] = Field(default_factory=list)
    # Phase 6 D157, §4.2: the current owner shares (the reason kept with them); none set is
    # the Konten screen's to-do „Eigentümer festlegen“, never an error.
    # ownership_missing is derived from ownership on every read (never set apart from it).
    ownership: list[OwnershipShare] = Field(default_factory=list)
    ownership_missing: bool = True
    # Editable minimum operating buffer kept untouched by the proportional investment split.
    min_buffer: NonNegativeMoney = Decimal("0.00")

    @model_validator(mode="after")
    def _missing_follows_ownership(self) -> Self:
        if self.ownership_missing != (not self.ownership):
            raise ValueError("ownership_missing is true exactly when no share is set")
        return self


class PaymentIbanConfirmed(Schema):
    """POST /accounts/{id}/payment-iban (D176 (4)): the card account, and how many learned
    rules on the confirmed IBAN were switched off by it (a payment to the card is a transfer
    now, so a rule booking it as spending would pre-empt the transfer matcher)."""

    account: Account
    rules_disabled: int = Field(default=0, ge=0)


# --- Parsing (BankSource) ------------------------------------------------------------


class StatementFormat(StrEnum):
    """statement_import.format (migration 0006)."""

    CSV_CAMT = "csv_camt"  # Sparkasse CSV-CAMT V2: no balances
    CAMT = "camt"  # camt.052 / .053 XML, one file or a ZIP of daily reports; balances (D33/D34)
    PDF = "pdf"  # Kontoauszug, read by the extract job
    # Phase 6 D173 (migration 0025): DKB's web-banking CSV export, its own reader in step 1;
    # no opening balance, its „Kontostand vom“ pre-fills the typed closing. MT940 only by the
    # amendment D173 names.
    DKB_CSV = "dkb_csv"
    # Phase 6 D176 (migration 0026): the credit card's monthly PDF statement, read by code
    # from its text layer (services/bank/card_pdf.py); balances from the file.
    CARD_PDF = "card_pdf"
    # Phase 6 step 4 (migration 0027): a quirion cash statement (Kontoauszug of the
    # Verrechnungskonto or a strategy's Vermögensverwaltungskonto), read by code from its text
    # layer (services/bank/depot_pdf.py); balances from the file (D165 (1) amended).
    DEPOT_PDF = "depot_pdf"
    # Phase 6 §19 (D431, migration 0067): DKB's PDF Kontoauszug of a current account, read by
    # code from its text layer (services/bank/dkb_pdf.py); balances from the file.
    DKB_PDF = "dkb_pdf"


class StatementLine(Schema):
    """The BankSource output, format-independent. The counterparty IBAN is plaintext here
    only; it is masked and HMAC'd on store."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    booking_date: date
    value_date: date | None = None
    amount: Money  # signed: credit positive, debit negative
    currency: Currency = Currency.EUR
    counterparty_name: str | None = None
    counterparty_iban: str | None = None
    purpose: str = ""
    booking_text: str | None = None  # Buchungstext
    bank_reference: str | None = None  # camt AcctSvcrRef, else NtryRef
    end_to_end_ref: str | None = None  # camt EndToEndId / CSV Kundenreferenz (End-to-End)
    mandate_ref: str | None = None
    pending: bool = False  # camt PDNG; CSV "Umsatz vorgemerkt" lines never get this far
    raw: dict[str, JsonValue] = Field(default_factory=dict)


class ParsedStatement(Schema):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    format: StatementFormat
    account_iban: str | None
    opening_balance: Money | None  # None for CSV (D21)
    closing_balance: Money | None
    lines: list[StatementLine]
    warnings: list[str] = Field(default_factory=list)
    # Phase 6 D173 (3): a balance the file states beside its lines without tying it to them
    # (DKB's „Kontostand vom DD.MM.YYYY“). Never reconciled against: it only pre-fills the
    # closing balance the user confirms, so the import waits at pending_balance.
    stated_balance: Money | None = None
    stated_balance_on: date | None = None
    # Phase 6 D176: a card statement names its account by the issuer's customer number, not
    # an IBAN (routed by account.external_ref, D164); plaintext here only, masked and HMAC'd
    # on store. Of the card number only the last four digits are read. payment_iban: the
    # issuer's IBAN for payments to the card, proposed as the account's payment IBAN.
    account_ref: str | None = None
    card_last4: str | None = Field(default=None, pattern=r"^[0-9]{4}$")
    payment_iban: str | None = None
    # Phase 10 §7.50 3 (D650): the last day of the period the file states (the card
    # statement's „Zeitraum“); None when it states none, and for every other format for now.
    period_end: date | None = None


class BankSource(Protocol):
    """services/bank/: csv_camt.py, camt.py, pdf.py (via the extract job)."""

    def parse(self, data: bytes, media_type: str) -> ParsedStatement: ...


# --- Imports and transactions --------------------------------------------------------


class StatementImport(MutableRecord):
    account_id: UUID
    document_id: UUID
    format: StatementFormat
    lines_total: int = Field(ge=0)
    lines_new: int = Field(ge=0)
    lines_skipped: int = Field(ge=0)
    first_booking_on: date | None
    last_booking_on: date | None
    declared_opening: Money | None
    declared_closing: Money | None
    balance_source: BalanceSource
    computed_opening: Money | None
    computed_closing: Money | None
    status: ImportStatus
    error_code: str | None
    # Phase 6 D173 (3): the balance the file states beside its lines (DKB's „Kontostand
    # vom“), kept with the statement.imported event; it pre-fills the closing the user
    # confirms and is never reconciled against on its own.
    stated_closing: Money | None = None
    stated_closing_on: date | None = None
    # Principle 7: the account's opening balance this import implies (its closing less the
    # stored lines since the anchor), on the anchor's day, offered as „Anfangssaldo daraus
    # übernehmen“ only while it is the account's earliest import, unreconciled by its closing
    # alone (statement.unreconciled, no opening in the file) and no import reconciles yet.
    derived_opening_balance: Money | None = None
    derived_opening_balance_on: date | None = None


class DeclareBalanceBody(Schema):
    """POST /imports/{id}/balances: the closing balance Luis reads in online banking."""

    closing_balance: Money
    opening_balance: Money | None = None


# --- A stored document imported as a statement (phase 6 D176 (3), step 4) ------------------


class ImportStoredStatementBody(Schema):
    """POST /documents/{id}/import-statement: the account the stored file is a statement of."""

    account_id: UUID


class StatementFileImport(Schema):
    """One import of a stored document: the account it went to (GET /documents/{id})."""

    import_id: UUID
    account_id: UUID
    account_label: str
    status: ImportStatus


class StatementFileCandidate(Schema):
    """An account of the kind the file imports onto that may take it: its number is the one
    the file prints, or it has none yet (its first statement sets it)."""

    account_id: UUID
    label: str
    bank: str
    external_ref_masked: MaskedRef | None = None


class StatementNewAccount(Schema):
    """„Konto anlegen und einlesen“ (phase 6, 13 Nov 2026, amends D176 (3) and D165 (b)): the
    account the file's own content implies, offered when no account holds the file's IBAN or
    number yet. The kind comes from the format; `bank`, `provider` and `label` are suggestions
    the person edits (None where the format does not tell, e.g. a camt file); the identifier is
    shown masked only (an IBAN as „DE89 **** 3000“, a number as „**** 4567“) and never travels
    back from the browser: POST /documents/{id}/statement-account reads it from the original."""

    kind: AccountKind
    label: str
    bank: str | None = None
    provider: str | None = None
    iban_masked: MaskedIban | None = None
    external_ref_masked: MaskedRef | None = None
    # The starting balance the account is created with (phase 2 D132: every value the button
    # saves is shown first), read from the file on the server and never sent back: the file's
    # own opening, else 0,00 for a CSV that states none (`opening_from_file` false; the
    # import then waits for its closing balance and offers „Anfangssaldo daraus übernehmen“),
    # dated the day before the file's first booking.
    opening_balance: Money
    opening_balance_on: date
    opening_from_file: bool
    # Phase 6, 14 Nov 2026 (D165 (a), D176 (3) amended; Luis: "when you create the account they
    # are all assigned directly to it"): the other statement files under Dokumente that print
    # the same IBAN or number and wait for an account; the button imports them too, in
    # statement order, and the opening above is the earliest one's.
    other_statements: int = 0


class StatementFileOffer(Schema):
    """A statement file uploaded through Dokumente (a credit card's PDF statement, a depot's
    cash statement or, since 13 Nov 2026, a bank's own export: camt, Sparkasse CSV, DKB CSV),
    whose read failed with proposal.bank_file_not_read and which no account holds yet: the
    accounts it can be imported onto with „Auf Konto importieren“ (principle 7: the app
    proposes, the person confirms). `suggested_account_id` is the account whose stored number
    or IBAN is the one the file prints, else the only candidate; none when there is no
    candidate or several without a number. No candidate means no account of this kind takes
    it yet (`account_kind` names the kind to create). `new_account` is set whenever no account
    holds the file's own IBAN or number and the file holds a booked line, also beside
    candidates without a number (a second depot), for „Konto anlegen und einlesen“."""

    format: StatementFormat
    account_kind: AccountKind
    candidates: list[StatementFileCandidate] = Field(default_factory=list)
    suggested_account_id: UUID | None = None
    new_account: StatementNewAccount | None = None


class StatementAccountBody(Schema):
    """POST /documents/{id}/statement-account, „Konto anlegen und einlesen“: what the person
    sets for the new account. The kind, the IBAN or number and the opening balance come from
    the stored file on the server, never from the browser (the D176 (4) pattern). `shares`
    as POST /accounts/{id}/ownership takes them (D157); empty leaves the to-do „Eigentümer
    festlegen“."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    label: str = Field(min_length=1, max_length=100)
    bank: str = Field(min_length=1)
    provider: str | None = Field(default=None, min_length=1, max_length=100)
    purpose: AccountPurpose = AccountPurpose.PRIVATE
    shares: list[OwnershipShare] = Field(default_factory=list)

    @model_validator(mode="after")
    def _shares(self) -> Self:
        if self.shares:
            SetOwnershipBody(shares=self.shares)  # Σ = 1, each owner once
        return self


class StatementRefusal(Schema):
    """A statement file the app tried to import onto its account by itself and the import
    refused (phase 6, 14 Nov 2026): the document keeps its „Auf Konto importieren“ offer, and
    `code` is the import's statement.* (or other rule) code, which says why."""

    document_id: UUID
    code: str


class StatementAccountCreated(Schema):
    """The account „Konto anlegen und einlesen“ created and the file's import onto it, both
    written in one transaction. Since 14 Nov 2026 the other statement files waiting under
    Dokumente that print the same IBAN or number are imported with it, in statement order
    (`other_imported`); one whose import refuses keeps its offer (`other_refused`)."""

    account: Account
    statement_import: StatementImport
    other_imported: int = 0
    other_refused: list[StatementRefusal] = Field(default_factory=list)


# --- An exchange's export stored through Dokumente (phase 6 §19, D428–D430) ------------------


class ExchangeFileKind(StrEnum):
    """Which of the exchanges' exports a stored file is (services.exchange.read_export):
    a transaction export (BISON's, Binance's transaction history, Kraken's ledgers), Binance's
    withdrawal history (completes the withdrawals of a Binance account, never starts one), or
    Binance's spot trade history (never imported, D178 (1))."""

    TRANSACTIONS = "transactions"
    WITHDRAWALS = "withdrawals"
    SPOT_HISTORY = "spot_history"


class ExchangeFileCandidate(Schema):
    account_id: UUID
    label: str


class ExchangeFileOffer(Schema):
    """D428: an exchange's export uploaded through Dokumente, whose read stopped with
    proposal.exchange_export_not_read and which no import holds yet: the exchange read from
    the file (`provider`), the accounts of that exchange it can be read onto with „Auf Konto
    importieren“ (the only one pre-selected), and whether „Konto anlegen und einlesen“ may
    create the exchange's account from it (a transaction export only: a withdrawal history
    needs the transactions first, a spot trade history is never read)."""

    provider: str
    kind: ExchangeFileKind
    candidates: list[ExchangeFileCandidate] = Field(default_factory=list)
    suggested_account_id: UUID | None = None
    can_create: bool = False


class ImportStoredExportBody(Schema):
    """POST /documents/{id}/import-exchange: the exchange account to read the file onto."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    account_id: UUID


class ExchangeAccountBody(Schema):
    """POST /documents/{id}/exchange-account, „Konto anlegen und einlesen“ for an exchange's
    export (D428): what the person sets. The exchange comes from the stored file on the
    server; `shares` as POST /accounts/{id}/ownership takes them (D157), empty leaves the to-do
    „Eigentümer festlegen“."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    label: str = Field(min_length=1, max_length=100)
    shares: list[OwnershipShare] = Field(default_factory=list)

    @model_validator(mode="after")
    def _shares(self) -> Self:
        if self.shares:
            SetOwnershipBody(shares=self.shares)  # Σ = 1, each owner once
        return self


class ExchangeAccountCreated(Schema):
    """The exchange account „Konto anlegen und einlesen“ created and the export read onto it,
    in one transaction."""

    account: Account
    upload: ExchangeUpload


class TransactionAllocationStatus(StrEnum):
    """Where a bank line stands, for Konten › Umsätze (read-only, computed per read from the
    line, its import, its open possible duplicate and its current allocation rows; first
    match wins):

    - excluded: merged away as a duplicate (excluded_as_duplicate_of is set);
    - not_reconciled: its import does not reconcile (yet), so the line cannot be allocated
      (allocation.import_not_reconciled) and is not in the review queue;
    - duplicate_open: the later line of an open possible duplicate, decided first;
    - proposed: at least one current (not superseded, D23) row is proposed;
    - confirmed: every current row is confirmed;
    - open: no current row ("Nicht zugeordnet").
    """

    EXCLUDED = "excluded"
    NOT_RECONCILED = "not_reconciled"
    DUPLICATE_OPEN = "duplicate_open"
    PROPOSED = "proposed"
    CONFIRMED = "confirmed"
    OPEN = "open"


class ReturnedPartner(Schema):
    """Phase 6 D162 amended (7): the other line of a returned payment booked as such (the
    debit that left, or the credit that brought it back, on the same account)."""

    transaction_id: UUID
    booking_date: date
    amount: Money


class Transaction(Record):
    """Read shape. The counterparty IBAN is shown masked only. allocation_status and
    allocation_categories are computed on read, never stored: the distinct categories of
    the line's current allocation rows, the largest amount first."""

    account_id: UUID
    import_id: UUID
    line_hash: Sha256Hex
    booking_date: date
    value_date: date | None
    amount: Money
    currency: Currency
    counterparty_name: str | None
    counterparty_iban_masked: MaskedIban | None
    purpose: str
    booking_text: str | None
    bank_reference: str | None
    end_to_end_ref: str | None
    excluded_as_duplicate_of: UUID | None = None
    allocation_status: TransactionAllocationStatus
    allocation_categories: list[AllocationCategory]
    # Phase 6 D162 amended (7): set by GET /accounts/{id}/transactions when the line is one
    # half of a returned payment booked as such; the other half.
    returned_with: ReturnedPartner | None = None
    # Phase 10 §7.55 3, D660: saved payee name for display only; counterparty_name stays intact.
    payee_name: str | None = None
    payee_name_source: NameSource | None = None


class PossibleDuplicate(Record):
    """transaction_id was stored first; other_transaction_id is the later-imported line,
    the one `merged` excludes."""

    transaction_id: UUID
    other_transaction_id: UUID
    status: DuplicateStatus
    decided_at: datetime | None = None


class DuplicateDecisionBody(Schema):
    """POST /possible-duplicates/{id}."""

    status: DuplicateStatus

    @model_validator(mode="after")
    def _decided(self) -> Self:
        if self.status is DuplicateStatus.OPEN:
            raise ValueError("decide kept_both or merged")
        return self


# --- Inputs and outputs of rules.statements -------------------------------------------


class LineForHash(Schema):
    """A parsed line as rules.statements.line_hash reads it (line_hash.yaml). The service
    builds it from a StatementLine after computing the counterparty IBAN's keyed HMAC: the
    hash never sees the plaintext IBAN, so a stored hash cannot be brute-forced back to it."""

    booking_date: date
    value_date: date | None = None
    amount: Money
    counterparty_name: str | None = None
    counterparty_iban_hmac: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    purpose: str = ""
    booking_text: str | None = None
    bank_reference: str | None = None
    end_to_end_ref: str | None = None


class StoredLine(Schema):
    """A transaction as the dedup and balance rules see it. counterparty_iban_hmac is hex;
    counterparty_name is as stored (the rule normalizes it)."""

    id: UUID
    account_id: UUID
    format: StatementFormat
    line_hash: Sha256Hex
    booking_date: date
    amount: Money
    counterparty_iban_hmac: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    counterparty_name: str | None = None
    excluded_as_duplicate_of: UUID | None = None
    # What tells equal twins apart when an IBAN is carried (D436 amended); read only for the
    # overlap of another format (services.statements._stored_lines(with_text=True)).
    purpose: str = ""
    end_to_end_ref: str | None = None
    mandate_ref: str | None = None


class WindowSums(Schema):
    """Σ of stored, non-excluded transactions before the file's first booking day and up to
    and including its last one (§7.2)."""

    stored_before: Money
    stored_through: Money


class ReconcileStatus(StrEnum):
    RECONCILED = "reconciled"
    UNRECONCILED = "unreconciled"
    PENDING_BALANCE = "pending_balance"  # stored as import status `imported`


class ReconcileResult(Schema):
    """difference = declared_closing - computed_closing, null while no closing is declared;
    opening_difference = the file's declared opening - computed_opening, null when the file
    declares no opening. Both are reported whenever they can be computed, so a mismatch can
    be explained. error_code: statement.before_anchor; else statement.opening_mismatch when
    the opening differs (it wins); else statement.unreconciled when the closing differs."""

    status: ReconcileStatus
    computed_opening: Money
    computed_closing: Money
    difference: Money | None
    opening_difference: Money | None = None
    error_code: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if (self.status is ReconcileStatus.UNRECONCILED) != (self.error_code is not None):
            raise ValueError("error_code exactly when unreconciled")
        if self.status is ReconcileStatus.RECONCILED and (
            self.difference != 0 or self.opening_difference not in (None, 0)
        ):
            raise ValueError("a reconciled import has no difference")
        return self
