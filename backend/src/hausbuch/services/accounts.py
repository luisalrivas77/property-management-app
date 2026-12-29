"""Bank account commands (docs/phases/phase-2.md §4.3, §7, D21).

- The IBAN is stored as mask + keyed HMAC; the plaintext is never stored, returned or logged.
  It is unique per workspace and cannot be changed: a different IBAN is a different account.
- opening_balance on opening_balance_on is the balance anchor every import of the account
  reconciles against. Moving it re-checks those imports (statement.reconciled/unreconciled
  for each one whose result changes).
- Phase 6 (D156, migration 0025): an account has a kind, a purpose and a provider.
  is_owner_account means "one of the household's own accounts, recognised by its IBAN" and is
  true on every account; the rental account is the one of purpose `rental`. Since step 1 a
  private account imports like the rental one, and PATCH changes kind, purpose and provider
  (account.kind_set): a bank account's kind stays a bank kind (its IBAN is its identity), and
  a purpose is refused while the account holds a booking of a category the new purpose does
  not allow (D159), so no booking ever sits on an account whose purpose refuses it.
  create_account takes the bank kinds, a credit card (step 2b), a depot (step 4), an exchange
  (step 5a) and, since phase 7 step 1, a wallet (D179); an aggregator is refused with
  account.kind_not_available.
- Phase 6 D157: owner shares per account, append-only (account_ownership): a new full set
  supersedes the current one; Σ = 1 and every owner known (rules.household.ownership). An
  account without shares is the to-do „Eigentümer festlegen“ (Account.ownership_missing).
"""

import hmac
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from fractions import Fraction
from typing import TYPE_CHECKING, Any
from uuid import UUID

from pydantic import ValidationError, create_model
from sqlalchemy import Connection, Row, and_, insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from hausbuch import i18n
from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import account_extra_iban as extra_iban_table
from hausbuch.db.tables import account_ownership as ownership_table
from hausbuch.db.tables import allocation as allocation_table
from hausbuch.db.tables import event as event_table
from hausbuch.db.tables import matching_rule as matching_rule_table
from hausbuch.db.tables import owner as owner_table
from hausbuch.db.tables import statement_import as import_table
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.jobs import enqueue
from hausbuch.rules.errors import (
    ACCOUNT_KIND_NOT_AVAILABLE,
    ALLOCATION_CATEGORY_NOT_FOR_ACCOUNT,
    EXCHANGE_PROVIDER_UNKNOWN,
    RuleError,
)
from hausbuch.rules.exchange import EXCHANGE_PROVIDERS
from hausbuch.rules.household import ownership as ownership_rules
from hausbuch.rules.household.taxonomy import allowed_categories
from hausbuch.rules.matching import TRANSFER_CATEGORIES
from hausbuch.rules.statements import (
    EMPTY,
    NO_ACCOUNT_OFFER,
    NO_PAYMENT_IBAN,
    OPENING_NOT_DERIVABLE,
)
from hausbuch.schemas.allocation import (
    AllocationCategory,
    AllocationDraft,
    AllocationMethod,
    AllocationSet,
)
from hausbuch.schemas.api import (
    ConfirmAllocationsBody,
    DepotPayoutChoice,
    DepotPayoutOffer,
    DepotPayoutProvider,
    InboxItem,
    InboxItemKind,
    PaidOutFromDepotBody,
    PortfolioChoice,
    PortfolioChosen,
    PortfolioChosenBody,
    TransactionAllocations,
)
from hausbuch.schemas.bank import (
    Account,
    AccountCreate,
    ConfirmPaymentIbanBody,
    DepotIbanProposal,
    ExtraIban,
    PaymentIbanConfirmed,
    PaymentIbanProposal,
    StatementAccountBody,
    StatementAccountCreated,
    StatementFormat,
    StatementImport,
)
from hausbuch.schemas.common import Schema
from hausbuch.schemas.enums import (
    BANK_ACCOUNT_KINDS,
    AccountKind,
    AccountPurpose,
    AllocationStatus,
    EntityType,
    ImportStatus,
)
from hausbuch.schemas.events import (
    AccountCreated,
    AccountIbanAdded,
    AccountIbanForgotten,
    AccountIbanLearned,
    AccountIbanRemoved,
    AccountKindSet,
    AccountOwnershipSet,
    AccountShare,
    EventType,
    TransactionPortfolioChosen,
    Updated,
)
from hausbuch.schemas.household import (
    AccountOwnership,
    DepositIbanOutcome,
    OwnershipShare,
    SetOwnershipBody,
    TransferIbanOutcome,
)
from hausbuch.storage import BlobStore

from . import carried_iban
from .bank import BANK_EXPORT_FORMATS, depot_pdf, parse_card_statement
from .context import CommandContext
from .documents import get_document, read_original
from .errors import ConflictError, NotFoundError, RuleViolationError, violated_constraint
from .events import append_event, diff_changes
from .iban import protect_iban, protect_ref
from .lookup import require_row
from .owners import UNSET, Unset
from .rules_learned import disable_rule, enable_rule, enabled_rules
from .statements import (
    account_numbered,
    derived_opening,
    earliest_statement,
    get_import,
    import_files,
    import_stored_statement,
    recheck_account,
    refused_statement_file,
    same_account_files,
    statement_file_anchor,
    statement_file_held,
    statement_file_identity,
    statement_file_kind,
)

if TYPE_CHECKING:
    from .matching import Line

# Every column the Account read shape has; the HMACs are for matching and never leave.
_HMAC_COLUMNS = {"iban_hmac", "external_ref_hmac", "payment_iban_hmac"}
_READ_COLUMNS = [c for c in account_table.c if c.name not in _HMAC_COLUMNS]
_IBAN_TAKEN = "account_workspace_id_iban_hmac_key"
_EXTRA_TAKEN = "account_extra_iban_in_force"  # §7.47 2 (migration 0071)
_REF_TAKEN = "account_workspace_id_external_ref_hmac_key"
_ANCHOR_FIELDS = {"opening_balance", "opening_balance_on"}
# Write-only inputs (stored masked + HMAC'd); an update cannot change them.
_WRITE_ONLY = {"iban", "external_ref"}
_NOT_UPDATED = _WRITE_ONLY
# The fields account.kind_set records (D156); every other change is account.updated.
_KIND_FIELDS = ("kind", "purpose", "provider")
# AccountCreate's rules for the fields an update may change (everything but the IBAN).
_AccountFields = create_model(
    "_AccountFields",
    __base__=Schema,
    **{
        name: (field.annotation, field)
        for name, field in AccountCreate.model_fields.items()
        if name not in _NOT_UPDATED
    },
)


def create_account(
    ctx: CommandContext,
    data: AccountCreate,
    *,
    iban_key: bytes,
    store: BlobStore | None = None,
) -> Account:
    """A bank account (by its IBAN) or, since phase 6 step 2b, a credit card (D176): no IBAN,
    always private, its customer number optional (the first statement sets it) and stored
    masked + HMAC'd. Since step 4 a depot (D165 as amended): one per quirion account (the
    Verrechnungskonto and each strategy's Vermögensverwaltungskonto), always private, its
    account number optional (its first cash statement sets it) and its IBAN optional (typed
    here or confirmed from a statement, D156 amended), both masked + HMAC'd. Since step 5a an
    exchange (D178 (7)): Binance, BISON or Kraken (D178 amended (5)) as its provider, always
    private, no IBAN and no number (Binance's User ID is never stored, D178 (2)). Since phase 7 step
    1 a wallet (D179): its provider (the wallet's maker or app, typed), always private, no IBAN and
    no number; its addresses are added on the wallet page (services/wallets). An aggregator is
    refused (account.kind_not_available).

    With `store` (the API's POST /accounts, 14 Nov 2026): an account created with its IBAN or
    number takes the statement files waiting under Dokumente that print it, in statement
    order, and a depot rebuilds the waiting readings of the depot's documents
    (statements.account_numbered)."""
    if data.kind is AccountKind.EXCHANGE:
        if data.purpose not in (None, AccountPurpose.PRIVATE):
            raise RuleError(ACCOUNT_KIND_NOT_AVAILABLE, "an exchange is a private account")
        if data.external_ref is not None:
            raise RuleError(ACCOUNT_KIND_NOT_AVAILABLE, "an exchange account takes no number")
        if data.provider not in EXCHANGE_PROVIDERS:
            raise RuleError(EXCHANGE_PROVIDER_UNKNOWN, "the exchange is Binance, BISON or Kraken")
        purpose = AccountPurpose.PRIVATE
        identity = {}
    elif data.kind is AccountKind.WALLET:
        if data.purpose not in (None, AccountPurpose.PRIVATE):
            raise RuleError(ACCOUNT_KIND_NOT_AVAILABLE, "a wallet is a private account")
        if data.external_ref is not None:
            raise RuleError(ACCOUNT_KIND_NOT_AVAILABLE, "a wallet takes no number")
        if not _names_provider(data.provider):
            raise RuleError(ACCOUNT_KIND_NOT_AVAILABLE, "a wallet names its provider")
        purpose = AccountPurpose.PRIVATE
        identity = {}
    elif data.kind is AccountKind.DEPOT:
        if data.purpose not in (None, AccountPurpose.PRIVATE):
            raise RuleError(ACCOUNT_KIND_NOT_AVAILABLE, "a depot is a private account")
        purpose = AccountPurpose.PRIVATE
        ref = protect_ref(data.external_ref, iban_key) if data.external_ref else None
        depot_iban = protect_iban(data.iban, iban_key) if data.iban else None
        identity = {
            "external_ref_masked": ref.masked if ref else None,
            "external_ref_hmac": ref.hmac if ref else None,
            "iban_masked": depot_iban.masked if depot_iban else None,
            "iban_hmac": depot_iban.hmac if depot_iban else None,
        }
    elif data.kind is AccountKind.CREDIT_CARD:
        if data.purpose not in (None, AccountPurpose.PRIVATE):
            raise RuleError(ACCOUNT_KIND_NOT_AVAILABLE, "a credit card is a private account")
        purpose = AccountPurpose.PRIVATE
        ref = protect_ref(data.external_ref, iban_key) if data.external_ref else None
        identity = {
            "external_ref_masked": ref.masked if ref else None,
            "external_ref_hmac": ref.hmac if ref else None,
        }
    elif data.kind in BANK_ACCOUNT_KINDS and data.iban is not None:
        iban = protect_iban(data.iban, iban_key)
        purpose = data.purpose or (
            AccountPurpose.PRIVATE if data.is_owner_account else AccountPurpose.RENTAL
        )
        identity = {"iban_masked": iban.masked, "iban_hmac": iban.hmac}
    else:
        raise RuleError(ACCOUNT_KIND_NOT_AVAILABLE, f"accounts of kind {data.kind} come later")
    try:
        row = ctx.conn.execute(
            insert(account_table)
            .values(
                workspace_id=ctx.workspace_id,
                **data.model_dump(exclude=_WRITE_ONLY | {"purpose"}),
                purpose=purpose,
                **identity,
                created_at=ctx.now,
                updated_at=ctx.now,
            )
            .returning(*_READ_COLUMNS)
        ).one()
    except IntegrityError as exc:
        constraint = violated_constraint(exc)
        if constraint in (_IBAN_TAKEN, _REF_TAKEN):
            raise ConflictError(
                "the workspace already has an account with that IBAN or number",
                constraint=constraint,
            ) from exc
        raise
    created = _to_account(row, [])
    append_event(
        ctx,
        EventType.ACCOUNT_CREATED,
        created.id,
        AccountCreated(
            label=created.label,
            bank=created.bank,
            iban_masked=created.iban_masked,
            opening_balance=created.opening_balance,
            opening_balance_on=created.opening_balance_on,
            is_owner_account=created.is_owner_account,
            kind=created.kind,
            purpose=created.purpose,
            provider=created.provider,
            external_ref_masked=created.external_ref_masked,
        ),
    )
    # A new account with an IBAN makes the lines on the other accounts that name it transfers
    # (D162): before, they waited with the model's answer or none, or a rule learned on that
    # IBAN booked them, which _own_iban switches off (D160 amended (5)).
    rematch = created.is_owner_account or (
        created.purpose is AccountPurpose.PRIVATE and created.iban_masked is not None
    )
    if identity.get("iban_hmac") is not None:
        _own_iban(ctx, created.id, identity["iban_hmac"], rematch=rematch)
    elif rematch:
        _rematch_waiting(ctx, created.id)
    if store is not None and (
        created.iban_masked is not None
        or created.external_ref_masked is not None
        or created.kind is AccountKind.DEPOT
    ):
        account_numbered(ctx, store, created.id, iban_key=iban_key)
    return created


def _names_provider(provider: str | None) -> bool:
    """A wallet's provider is required and not blank after trimming (D179)."""
    return provider is not None and provider.strip() != ""


def update_account(
    ctx: CommandContext,
    account_id: UUID,
    *,
    label: str | Unset = UNSET,
    bank: str | Unset = UNSET,
    opening_balance: Decimal | Unset = UNSET,
    opening_balance_on: date | Unset = UNSET,
    is_owner_account: bool | Unset = UNSET,
    kind: AccountKind | Unset = UNSET,
    purpose: AccountPurpose | Unset = UNSET,
    provider: str | None | Unset = UNSET,
    min_buffer: Decimal | Unset = UNSET,
) -> Account:
    """Change only the fields passed. No-op if nothing changes. A moved anchor re-checks
    every import of the account in the same transaction.

    Phase 6 D156: is_owner_account no longer decides the purpose (the flag is true on every
    account since migration 0025), and an account with imports may be any purpose. kind,
    purpose and provider are recorded as account.kind_set with their new values; a new
    purpose or a new own account re-checks the lines waiting in the inbox. §7.49 (D647): a
    depot given a provider takes the extra IBANs the provider's other depots hold
    (_join_provider_ibans)."""
    requested = {
        name: value
        for name, value in (
            ("label", label),
            ("bank", bank),
            ("opening_balance", opening_balance),
            ("opening_balance_on", opening_balance_on),
            ("is_owner_account", is_owner_account),
            ("kind", kind),
            ("purpose", purpose),
            ("provider", provider),
            ("min_buffer", min_buffer),
        )
        if value is not UNSET
    }
    # The account row is the lock every import, declaration and merge of it takes first.
    current = require_row(ctx.conn, account_table, EntityType.ACCOUNT, account_id, for_update=True)
    shares = _current_shares(ctx.conn, [account_id]).get(account_id, [])
    before = _to_account(current, shares)
    fields = set(requested)
    old = before.model_dump(include=fields)
    validated = _AccountFields.model_validate(
        before.model_dump(include=set(_AccountFields.model_fields)) | requested
    )
    new_values = validated.model_dump(include=fields)
    changes = diff_changes(old, new_values)
    if not changes:
        return before
    if "kind" in changes and (
        before.kind not in BANK_ACCOUNT_KINDS or new_values["kind"] not in BANK_ACCOUNT_KINDS
    ):
        # A bank account is identified by its IBAN, a depot or an exchange by its own number
        # (D156): a kind across that line would be another account.
        raise RuleError(ACCOUNT_KIND_NOT_AVAILABLE, "a bank account stays a bank account")
    if "purpose" in changes:
        if before.kind is AccountKind.CREDIT_CARD:
            # D176: a credit card is always private, as create_account sets it (review F4).
            raise RuleError(ACCOUNT_KIND_NOT_AVAILABLE, "a credit card is a private account")
        if before.kind is AccountKind.WALLET:
            # D179: a wallet is always private, as create_account sets it.
            raise RuleError(ACCOUNT_KIND_NOT_AVAILABLE, "a wallet is a private account")
        _require_bookings_fit(ctx.conn, account_id, AccountPurpose(new_values["purpose"]))
    if (
        "provider" in changes
        and before.kind is AccountKind.WALLET
        and not _names_provider(new_values["provider"])
    ):
        # D179: a wallet names its provider on PATCH too (review of PR #374); a card's provider
        # may still be cleared with null.
        raise RuleError(ACCOUNT_KIND_NOT_AVAILABLE, "a wallet names its provider")

    row = ctx.conn.execute(
        update(account_table)
        .where(account_table.c.id == account_id)
        .values(**new_values, updated_at=ctx.now)
        .returning(*_READ_COLUMNS)
    ).one()
    updated = _with_statement_facts(ctx.conn, [_to_account(row, shares)])[0]
    plain = {name: change for name, change in changes.items() if name not in _KIND_FIELDS}
    if plain:
        append_event(ctx, EventType.ACCOUNT_UPDATED, account_id, Updated(changes=plain))
    if set(_KIND_FIELDS) & set(changes):
        append_event(
            ctx,
            EventType.ACCOUNT_KIND_SET,
            account_id,
            AccountKindSet(kind=updated.kind, purpose=updated.purpose, provider=updated.provider),
        )
    if _ANCHOR_FIELDS & set(changes):
        recheck_account(ctx, account_id)
    if "purpose" in changes or ("is_owner_account" in changes and updated.is_owner_account):
        _rematch_waiting(ctx, account_id)
    if (
        "provider" in changes
        and before.kind is AccountKind.DEPOT
        and _provider_key(new_values["provider"]) not in ("", _provider_key(before.provider))
    ):
        _join_provider_ibans(ctx, account_id, current.iban_hmac)
    return updated


def _provider_key(provider: str | None) -> str:
    """A provider as provider_groups compares it: trimmed and case-folded, "" for none."""
    return (provider or "").strip().casefold()


def _join_provider_ibans(ctx: CommandContext, account_id: UUID, own: bytes | None) -> int:
    """§7.49 (D647): a depot that has just been given a provider (or another one) takes every
    extra IBAN the other depots of that provider hold in force, as the payout tick's fan-out
    would have given it (D645): one account_extra_iban row and one account.iban_added each
    (_add_extra_iban, naming the oldest holder's line and the learned rules still on for the
    IBAN, normally none), its rules switched off and the waiting lines naming it matched again;
    an IBAN the depot holds already, or as its own, is skipped. Two reads (the kept provider
    groups and extra IBANs, read through since the transaction has written) and nothing more
    when the provider has no other depot or they hold none. Only the depot's own rows are
    written, under its row lock (taken first by update_account); the others' are read, not
    locked, so a tick committing on them meanwhile is not joined (the next payout's fan-out
    or the provider set again reaches it). Changing the provider away or clearing it removes
    nothing („Vergessen“ on Konten does). Returns how many IBANs the depot took."""
    from .transfers import provider_groups  # transfers imports this module's callers

    group = provider_groups(ctx.conn).get(account_id, frozenset()) - {account_id}
    if not group:
        return 0
    rows = _extra_rows(ctx.conn)
    held = {bytes(r.iban_hmac) for r in rows if r.account_id == account_id}
    if own is not None:
        held.add(bytes(own))
    sources: dict[bytes, Row] = {}
    for r in rows:  # oldest first: the line that first taught the IBAN
        named = bytes(r.iban_hmac)
        if r.account_id in group and named not in held:
            sources.setdefault(named, r)
    if not sources:
        return 0
    rules = enabled_rules(ctx.conn)
    for named, source in sources.items():
        switched = [r.id for r in rules if r.matcher.counterparty_iban_hmac == named.hex()]
        _add_extra_iban(ctx, account_id, source.iban_masked, named, source.transaction_id, switched)
    return len(sources)


def opening_from_closing(ctx: CommandContext, import_id: UUID) -> StatementImport:
    """„Anfangssaldo daraus übernehmen“ (principle 7): set the account's opening balance, and
    for a file that states its opening the anchor day too, to what its earliest import
    implies (statements.derived_opening), through update_account,
    so account.updated is recorded and every import of the account is re-checked. The
    conditions are checked again under the account's lock (every import, declaration and
    merge takes it first); refused with statement.opening_not_derivable when they no longer
    hold (another import reconciled, an earlier import arrived, the closing was corrected)."""
    found = require_row(ctx.conn, import_table, EntityType.STATEMENT, import_id)
    account = require_row(
        ctx.conn, account_table, EntityType.ACCOUNT, found.account_id, for_update=True
    )
    derived = derived_opening(ctx.conn, account, import_id)
    if derived is None:
        raise RuleError(OPENING_NOT_DERIVABLE, "the import no longer implies the opening balance")
    opening, opening_on = derived
    update_account(ctx, account.id, opening_balance=opening, opening_balance_on=opening_on)
    result = get_import(ctx.conn, import_id)
    assert result is not None  # read in this transaction
    return result


def create_account_from_statement(
    ctx: CommandContext,
    store: BlobStore,
    document_id: UUID,
    body: StatementAccountBody,
    *,
    iban_key: bytes,
) -> StatementAccountCreated:
    """POST /documents/{id}/statement-account, „Konto anlegen und einlesen“ (phase 6,
    13 Nov 2026, amends D176 (3) and D165 (b); Luis: "If I upload a statement and there's no
    account for it could the app suggest to create an account?"). For a statement file stored
    through Dokumente whose read was refused (proposal.bank_file_not_read) and that no account
    holds yet: the account its content implies is created and the file imported onto it, in
    the caller's one transaction, so a refused import leaves no account behind.

    Read from the stored original on the server, never from the browser (the D176 (4)
    pattern): the kind (a bank's export makes a Girokonto, a card statement a card, a depot's
    cash statement a depot), the identifier (the account IBAN of a bank export; the printed
    customer or account number of a card or depot, as its external_ref) and the anchor (the
    file's own opening balance, else 0,00 for a CSV, which states none: the import then waits
    for its closing balance and offers „Anfangssaldo daraus übernehmen“), dated the day before
    the file's first booking. The person sets label, bank, provider, purpose and the owner
    shares (D157; none leaves „Eigentümer festlegen“). Events as create_account,
    set_account_ownership and the import write them.

    14 Nov 2026 (D165 (a), D176 (3) amended): every other statement file waiting under
    Dokumente that prints the same IBAN or number is imported onto the new account too, in
    statement order, and the anchor is the earliest file's, so the chain reconciles; one whose
    import refuses keeps its offer and is named in `other_refused`. A depot's waiting readings
    are rebuilt with the new account among their choices.

    404 for an unknown document; 422 statement.no_account_offer for a document with no such
    offer (never refused, already imported, or a file naming no account of its own); 409 when
    an account already holds the file's IBAN or number („Auf Konto importieren“ instead)."""
    if get_document(ctx.conn, document_id) is None:
        raise NotFoundError(EntityType.DOCUMENT, document_id)
    statement = refused_statement_file(ctx.conn, store, document_id)
    kind = statement_file_kind(statement) if statement is not None else None
    identity = statement_file_identity(statement, iban_key) if statement is not None else None
    if statement is None or kind is None or identity is None:
        raise RuleError(NO_ACCOUNT_OFFER, "the document is no statement waiting for an account")
    if statement_file_held(ctx.conn, statement, identity.hmac):
        raise ConflictError("the workspace already has an account with that IBAN or number")
    if not statement.lines:
        raise RuleError(EMPTY, "the file holds no booked line")
    bank_file = statement.format in BANK_EXPORT_FORMATS
    # 14 Nov 2026: the other files of this account waiting under Dokumente are imported with
    # it, in statement order, so the account starts at the earliest one's opening.
    chain = same_account_files(ctx.conn, store, statement, identity, iban_key=iban_key)
    if document_id not in {doc for doc, _ in chain}:
        chain.append((document_id, statement))
    opening, opening_on, _ = statement_file_anchor(earliest_statement(chain) or statement)
    try:
        data = AccountCreate(
            label=body.label,
            bank=body.bank,
            iban=statement.account_iban if bank_file else None,
            external_ref=None if bank_file else statement.account_ref,
            opening_balance=opening,
            opening_balance_on=opening_on,
            is_owner_account=True,
            kind=kind,
            purpose=body.purpose,
            provider=body.provider,
        )
    except ValidationError:
        # The file's own identifier does not fit the account record; never echoed.
        raise RuleError(NO_ACCOUNT_OFFER, "the file's account cannot be created") from None
    account = create_account(ctx, data, iban_key=iban_key)
    if body.shares:
        set_account_ownership(ctx, account.id, SetOwnershipBody(shares=body.shares))
    order = [doc for doc, _ in chain]
    position = order.index(document_id)
    # The chosen file is imported without a savepoint: its refusal fails the whole request,
    # so no account is left behind; each other file keeps its offer when its import refuses.
    before = import_files(ctx, store, account.id, order[:position], iban_key=iban_key)
    imported = import_stored_statement(ctx, store, document_id, account.id, iban_key=iban_key)
    after = import_files(ctx, store, account.id, order[position + 1 :], iban_key=iban_key)
    if account.kind is AccountKind.DEPOT:
        from .proposals import rebuild_depot_proposals  # proposals imports matching

        rebuild_depot_proposals(ctx, store, iban_key=iban_key)
    return StatementAccountCreated(
        account=_account(ctx.conn, account.id),
        statement_import=get_import(ctx.conn, imported.id) or imported,
        other_imported=len(before.imported) + len(after.imported),
        other_refused=before.refused + after.refused,
    )


def _require_bookings_fit(conn: Connection, account_id: UUID, purpose: AccountPurpose) -> None:
    """D159 for a change of purpose: every live booking of the account's lines must be one
    the new purpose allows, or the change would leave a rental cost on a private account (on
    the Anlage V from an account that is not the property's) or a household code on the
    rental account (on no line and in no to-do)."""
    allowed = {c.value for c in allowed_categories(purpose)}
    booked = set(
        conn.execute(
            select(allocation_table.c.category)
            .distinct()
            .join(transaction_table, transaction_table.c.id == allocation_table.c.transaction_id)
            .where(
                transaction_table.c.account_id == account_id,
                allocation_table.c.status != AllocationStatus.SUPERSEDED.value,
            )
        ).scalars()
    )
    refused = sorted(booked - allowed)
    if refused:
        raise RuleViolationError(
            [ALLOCATION_CATEGORY_NOT_FOR_ACCOUNT],
            f"the account holds bookings a {purpose.value} account does not allow: "
            + ", ".join(refused),
        )


# --- Ownership (D157) ----------------------------------------------------------------------


def set_account_ownership(ctx: CommandContext, account_id: UUID, body: SetOwnershipBody) -> Account:
    """POST /accounts/{id}/ownership: the full new set. Every owner must be one of the
    workspace's (ownership.owner_missing) and the shares sum to exactly 1
    (ownership.sum_not_one). The current rows are superseded, never deleted; the new rows
    take effect on body.effective_from, today when absent. The same set again (shares and
    reasons) is a no-op: no rows, no event."""
    _lock(ctx, account_id)
    owners = ctx.conn.execute(select(owner_table.c.id)).scalars().all()
    ownership_rules.validate(body.shares, owners)
    current = _ownership_rows(ctx.conn, [account_id]).get(account_id, [])
    if _same_set(current, body.shares):
        return _account(ctx.conn, account_id)
    effective_from = body.effective_from or ctx.now.date()
    inserted = ctx.conn.execute(
        insert(ownership_table).returning(ownership_table.c.id, ownership_table.c.owner_id),
        [
            {
                "workspace_id": ctx.workspace_id,
                "account_id": account_id,
                "owner_id": share.owner_id,
                "share_numerator": share.share.numerator,
                "share_denominator": share.share.denominator,
                "reason": _reason(share.reason),
                "effective_from": effective_from,
                "created_at": ctx.now,
            }
            for share in body.shares
        ],
    ).all()
    new_by_owner = {row.owner_id: row.id for row in inserted}
    superseded = ownership_rules.supersede(current, body.shares)
    by_id = {row.id: row for row in current}
    for row_id in superseded:
        # Superseded by the same owner's new row, else by the set's first row (a row of the
        # same account, as the foreign key asks).
        replacement = new_by_owner.get(by_id[row_id].owner_id, inserted[0].id)
        ctx.conn.execute(
            update(ownership_table)
            .where(ownership_table.c.id == row_id)
            .values(superseded_by=replacement)
        )
    append_event(
        ctx,
        EventType.ACCOUNT_OWNERSHIP_SET,
        account_id,
        AccountOwnershipSet(
            effective_from=effective_from,
            shares=[
                AccountShare(
                    owner_id=s.owner_id,
                    share_numerator=s.share.numerator,
                    share_denominator=s.share.denominator,
                )
                for s in body.shares
            ],
            superseded=superseded,
        ),
        effective_date=effective_from,
    )
    return _account(ctx.conn, account_id)


def get_account_ownership(conn: Connection, account_id: UUID) -> list[AccountOwnership]:
    """The current rows (superseded_by null), by owner."""
    return _ownership_rows(conn, [account_id]).get(account_id, [])


def _reason(text: str | None) -> str | None:
    """A blank reason is no reason (the column holds 1-500 characters)."""
    return " ".join((text or "").split()) or None


def _same_set(current: Sequence[AccountOwnership], shares: Sequence[OwnershipShare]) -> bool:
    def key(owner_id: UUID, share: Fraction, reason: str | None) -> tuple[UUID, Fraction, str]:
        return owner_id, share, _reason(reason) or ""

    return {
        key(r.owner_id, Fraction(r.share_numerator, r.share_denominator), r.reason) for r in current
    } == {key(s.owner_id, s.share, s.reason) for s in shares} and len(current) == len(shares)


def _ownership_rows(
    conn: Connection, account_ids: Sequence[UUID]
) -> dict[UUID, list[AccountOwnership]]:
    rows = conn.execute(
        select(ownership_table)
        .where(
            ownership_table.c.account_id.in_(account_ids),
            ownership_table.c.superseded_by.is_(None),
        )
        .order_by(ownership_table.c.account_id, ownership_table.c.owner_id)
    )
    found: dict[UUID, list[AccountOwnership]] = {}
    for row in rows:
        found.setdefault(row.account_id, []).append(AccountOwnership.model_validate(row._mapping))
    return found


def _current_shares(
    conn: Connection, account_ids: Sequence[UUID]
) -> dict[UUID, list[OwnershipShare]]:
    return {
        account_id: [
            OwnershipShare(
                owner_id=r.owner_id,
                share_numerator=r.share_numerator,
                share_denominator=r.share_denominator,
                reason=r.reason,
            )
            for r in rows
        ]
        for account_id, rows in _ownership_rows(conn, account_ids).items()
    }


def _lock(ctx: CommandContext, account_id: UUID) -> Row:
    return require_row(ctx.conn, account_table, EntityType.ACCOUNT, account_id, for_update=True)


def _account(conn: Connection, account_id: UUID) -> Account:
    account = get_account(conn, account_id)
    assert account is not None
    return account


def _own_iban(
    ctx: CommandContext, account_id: UUID, iban_hmac: bytes, *, rematch: bool = True
) -> int:
    """An IBAN has just become the household's own (D160 amended (5), 15 Nov 2026): an
    account created with it, a card's payment IBAN confirmed (D176 (4)), a depot's IBAN
    confirmed (D156 amended) or an exchange's deposit IBAN learned (D162 amended). Every
    enabled learned rule on that IBAN (a payment to the account answered as spending or an
    investment with „Künftig immer so zuordnen“ before the account was in Hausbuch) is
    switched off (rules_learned.disable_rule, rule.disabled): such a rule never books a private
    line naming an own IBAN any more (rules.matching.own_rule_blind, the same amendment), so
    there this only keeps a dead rule out of the rules list (defence in depth). A rental rule
    on the IBAN is switched off too, and a rental line from it is then no rule's but goes to
    the owner-transfer matcher (rules.matching.match_owner_transfer). The lines waiting in
    Zu prüfen that name the IBAN are matched again (not with `rematch=False`: a rental
    account created without the owner flag, which create_account never re-checked); lines a
    rule already booked stay as they are. Returns how many rules were switched off."""
    named = iban_hmac.hex()
    rules = [r for r in enabled_rules(ctx.conn) if r.matcher.counterparty_iban_hmac == named]
    for rule in rules:
        disable_rule(ctx, rule.id)
    if rematch:
        _rematch_waiting(ctx, account_id)
    return len(rules)


def _rematch_waiting(ctx: CommandContext, account_id: UUID) -> None:
    """Queue rematch_waiting for the lines naming this account's IBAN that wait in the inbox
    (phase-2.md §8.1). The triggers: an IBAN becoming the household's own (_own_iban: an
    account created with one, the lines on the other accounts that name it being transfers
    now, D162; a card's payment IBAN, D176 (4), matching.waiting_lines reading the payment
    IBAN for a card; a depot's or an exchange's IBAN), an account becoming an owner account
    or changing its purpose (the owner-transfer matcher books its transfers now)."""
    enqueue.enqueue_rematch_waiting(
        ctx.conn, workspace_id=ctx.workspace_id, kind=enqueue.TRIGGER_ACCOUNT, entity_id=account_id
    )


def get_account(conn: Connection, account_id: UUID) -> Account | None:
    row = conn.execute(select(*_READ_COLUMNS).where(account_table.c.id == account_id)).one_or_none()
    if row is None:
        return None
    account = _to_account(row, _current_shares(conn, [account_id]).get(account_id, []))
    return _with_statement_facts(conn, [account])[0]


def list_accounts(conn: Connection) -> list[Account]:
    """Every account of the workspace: the rental accounts first, then the household's
    private ones, each by label; each with its current owner shares (D157)."""
    rows = conn.execute(
        select(*_READ_COLUMNS).order_by(
            account_table.c.purpose != AccountPurpose.RENTAL.value,
            account_table.c.label,
            account_table.c.created_at,
            account_table.c.id,
        )
    ).all()
    shares = _current_shares(conn, [r.id for r in rows])
    return _with_statement_facts(conn, [_to_account(r, shares.get(r.id, [])) for r in rows])


def _to_account(row: Row, shares: list[OwnershipShare]) -> Account:
    values: dict[str, Any] = {k: v for k, v in row._mapping.items() if k not in _HMAC_COLUMNS}
    return Account.model_validate(values | {"ownership": shares, "ownership_missing": not shares})


# --- The credit card (phase 6 D176) ----------------------------------------------------------


def confirm_payment_iban(
    ctx: CommandContext,
    store: BlobStore,
    account_id: UUID,
    body: ConfirmPaymentIbanBody,
    *,
    iban_key: bytes,
) -> PaymentIbanConfirmed:
    """POST /accounts/{id}/payment-iban (D176 (4)): a person confirms the payment IBAN a card
    statement of this account prints. The IBAN is read again from the statement's immutable
    original (principle 6), never from a request, and stored masked + HMAC'd, recorded as
    account.updated. The same IBAN again is a no-op. Refused for an account that is no credit
    card (account.kind_not_available) and for a statement that prints none
    (statement.no_payment_iban); 404 for an import of another account.

    Every enabled learned rule on that IBAN (typically the card bill answered as spending with
    „Künftig immer so zuordnen“ before the card account existed) is switched off
    (rules_learned.disable_rule, rule.disabled): before D160 amended (5) a rule booked before
    the transfer matcher and would have kept the payment to the card as spending; since then
    the transfer by an own IBAN comes first (rules.matching.own_rule_blind) and the switch-off
    is defence in depth on a private line. A rental rule on the IBAN is switched off too, and
    a rental line from it then goes to the owner-transfer matcher. The result counts them.
    Lines a rule booked before stay as they are."""
    account = _lock(ctx, account_id)
    if account.kind != AccountKind.CREDIT_CARD.value:
        raise RuleError(ACCOUNT_KIND_NOT_AVAILABLE, "only a credit card has a payment IBAN")
    imported = ctx.conn.execute(
        select(import_table.c.document_id, import_table.c.format).where(
            import_table.c.id == body.import_id, import_table.c.account_id == account_id
        )
    ).one_or_none()
    if imported is None:
        raise NotFoundError(EntityType.STATEMENT, body.import_id)
    payment = None
    if imported.format == StatementFormat.CARD_PDF.value:
        data = read_original(ctx.conn, store, imported.document_id)
        payment = parse_card_statement(data).statement.payment_iban
    if payment is None:
        raise RuleError(NO_PAYMENT_IBAN, "the statement prints no payment IBAN")
    iban = protect_iban(payment, iban_key)
    if account.payment_iban_hmac is not None and hmac.compare_digest(
        account.payment_iban_hmac, iban.hmac
    ):
        return PaymentIbanConfirmed(account=_account(ctx.conn, account_id))
    ctx.conn.execute(
        update(account_table)
        .where(account_table.c.id == account_id)
        .values(payment_iban_masked=iban.masked, payment_iban_hmac=iban.hmac, updated_at=ctx.now)
    )
    append_event(
        ctx,
        EventType.ACCOUNT_UPDATED,
        account_id,
        Updated(
            changes=diff_changes(
                {"payment_iban_masked": account.payment_iban_masked},
                {"payment_iban_masked": iban.masked},
            )
        ),
    )
    # D176 (4): the debits to this IBAN waiting in Zu prüfen are transfers now.
    disabled = _own_iban(ctx, account_id, iban.hmac)
    return PaymentIbanConfirmed(account=_account(ctx.conn, account_id), rules_disabled=disabled)


def _with_card_facts(conn: Connection, accounts: list[Account]) -> list[Account]:
    """A card account's last four digits and its payment IBAN proposal, from its card
    statements' statement.imported events, the latest statement first (by its last booking,
    then when it was imported). The proposal is the latest printed payment IBAN, offered
    while it is not the confirmed one."""
    cards = [a.id for a in accounts if a.kind is AccountKind.CREDIT_CARD]
    if not cards:
        return accounts
    rows = conn.execute(
        select(import_table.c.account_id, import_table.c.id, event_table.c.payload)
        .join(
            event_table,
            and_(
                event_table.c.entity_id == import_table.c.id,
                event_table.c.type == EventType.STATEMENT_IMPORTED.value,
            ),
        )
        .where(
            import_table.c.account_id.in_(cards),
            import_table.c.format == StatementFormat.CARD_PDF.value,
        )
        .order_by(
            import_table.c.last_booking_on.desc().nulls_last(),
            import_table.c.created_at.desc(),
            event_table.c.seq.desc(),
        )
    ).all()
    last4: dict[UUID, str] = {}
    printed: dict[UUID, PaymentIbanProposal] = {}
    for row in rows:
        if (digits := row.payload.get("card_last4")) and row.account_id not in last4:
            last4[row.account_id] = digits
        masked = row.payload.get("payment_iban_masked")
        if masked and row.account_id not in printed:
            printed[row.account_id] = PaymentIbanProposal(
                import_id=row.id, payment_iban_masked=masked
            )
    result = []
    for account in accounts:
        proposal = printed.get(account.id)
        if proposal is not None and proposal.payment_iban_masked == account.payment_iban_masked:
            proposal = None
        result.append(
            account.model_copy(
                update={"card_last4": last4.get(account.id), "payment_iban_proposal": proposal}
            )
        )
    return result


# --- The depot (phase 6 step 4) ----------------------------------------------------------------


def confirm_depot_iban(
    ctx: CommandContext,
    store: BlobStore,
    account_id: UUID,
    body: ConfirmPaymentIbanBody,
    *,
    iban_key: bytes,
) -> PaymentIbanConfirmed:
    """POST /accounts/{id}/iban (D156 amended in step 4): a person confirms the IBAN a depot's
    cash statement prints, the D176 (4) pattern. The IBAN is read again from the statement's
    immutable original (principle 6), never from a request, and stored masked + HMAC'd as the
    depot's iban, recorded as account.updated; it then joins the household's own IBANs, so a
    transfer from a bank account to it is linked (D162). The same IBAN again is a no-op.
    Refused for an account that is no depot (account.kind_not_available) and for a statement
    that prints none (statement.no_payment_iban); 404 for an import of another account; 409
    when another account of the workspace has that IBAN.

    Every enabled learned rule on that IBAN (a transfer to quirion answered as spending before
    the depot was set up) is switched off, as for the card's payment IBAN, and the lines
    waiting in Zu prüfen are matched again."""
    account = _lock(ctx, account_id)
    if account.kind != AccountKind.DEPOT.value:
        raise RuleError(ACCOUNT_KIND_NOT_AVAILABLE, "only a depot confirms a statement's IBAN")
    imported = ctx.conn.execute(
        select(import_table.c.document_id, import_table.c.format).where(
            import_table.c.id == body.import_id, import_table.c.account_id == account_id
        )
    ).one_or_none()
    if imported is None:
        raise NotFoundError(EntityType.STATEMENT, body.import_id)
    printed = None
    if imported.format == StatementFormat.DEPOT_PDF.value:
        data = read_original(ctx.conn, store, imported.document_id)
        printed = depot_pdf.parse_depot_pdf(data).statement.account_iban
    if printed is None:
        raise RuleError(NO_PAYMENT_IBAN, "the statement prints no IBAN")
    iban = protect_iban(printed, iban_key)
    if account.iban_hmac is not None and hmac.compare_digest(account.iban_hmac, iban.hmac):
        return PaymentIbanConfirmed(account=_account(ctx.conn, account_id))
    try:
        with ctx.conn.begin_nested():
            ctx.conn.execute(
                update(account_table)
                .where(account_table.c.id == account_id)
                .values(iban_masked=iban.masked, iban_hmac=iban.hmac, updated_at=ctx.now)
            )
    except IntegrityError as exc:
        if violated_constraint(exc) == _IBAN_TAKEN:
            raise ConflictError(
                "the workspace already has an account with that IBAN", constraint=_IBAN_TAKEN
            ) from exc
        raise
    append_event(
        ctx,
        EventType.ACCOUNT_UPDATED,
        account_id,
        Updated(
            changes=diff_changes({"iban_masked": account.iban_masked}, {"iban_masked": iban.masked})
        ),
    )
    disabled = _own_iban(ctx, account_id, iban.hmac)
    # 14 Nov 2026: a depot document that prints this IBAN now finds the depot.
    from .proposals import rebuild_depot_proposals  # proposals imports matching

    rebuild_depot_proposals(ctx, store, iban_key=iban_key)
    return PaymentIbanConfirmed(account=_account(ctx.conn, account_id), rules_disabled=disabled)


# --- The exchange's deposit IBAN (D162 amended 15 Nov 2026) ---------------------------------


def deposit_iban_outcome(
    conn: Connection, account_id: UUID, transaction_id: UUID
) -> DepositIbanOutcome | None:
    """What the first link by hand of the bank line `transaction_id` and a deposit of the
    exchange `account_id` credited short does with the line's counterparty IBAN (D162 amended
    15 Nov 2026, review), read only: None when nothing is to learn (an account that is no
    exchange or holds an IBAN already, a line without a counterparty IBAN or not on a private
    account); own_account when another own account holds the IBAN (its IBAN or a card's
    payment IBAN); shared_iban when the private lines with it carry payees that are not one
    payee (services.matching.is_shared_iban: a payment provider's IBAN); learned otherwise."""
    from .matching import is_shared_iban  # matching imports services that import this module

    acc = account_table.c
    account = conn.execute(
        select(acc.kind, acc.iban_hmac).where(acc.id == account_id)
    ).one_or_none()
    if account is None or account.kind != AccountKind.EXCHANGE.value:
        return None
    if account.iban_hmac is not None:
        return None
    t = transaction_table.c
    # The line's own IBAN, else the one carried from its CSV twin (phase 6 D437): a DKB PDF
    # line stating none learns the IBAN its CSV twin stated, as every matcher reads it.
    line = conn.execute(
        select(
            carried_iban.iban_hmac().label("counterparty_iban_hmac"),
            carried_iban.iban_masked().label("counterparty_iban_masked"),
            acc.purpose,
        )
        .join(account_table, acc.id == t.account_id)
        .where(t.id == transaction_id)
    ).one_or_none()
    if (
        line is None
        or line.purpose != AccountPurpose.PRIVATE.value
        or line.counterparty_iban_hmac is None
        or line.counterparty_iban_masked is None
    ):
        return None
    named = line.counterparty_iban_hmac
    held = conn.execute(
        select(acc.id)
        .where(acc.id != account_id, or_(acc.iban_hmac == named, acc.payment_iban_hmac == named))
        .limit(1)
    ).first()
    if held is not None:
        return DepositIbanOutcome.OWN_ACCOUNT
    if is_shared_iban(conn, named):
        return DepositIbanOutcome.SHARED_IBAN
    return DepositIbanOutcome.LEARNED


def learn_exchange_deposit_iban(
    ctx: CommandContext, account_id: UUID, transaction_id: UUID
) -> DepositIbanOutcome | None:
    """services.transfers' link by hand of a bank line and an exchange's deposit row the
    exchange credited up to 2 € short without a fee row (D162 amended 15 Nov 2026, migration
    0035): the bank line's counterparty IBAN, as the bank stored it (masked + HMAC'd, never
    read from a request), becomes the exchange account's IBAN, recorded as account.updated, the
    confirm_depot_iban pattern. It then joins the household's own IBANs, so the next deposits
    to it are transfers by IBAN, linked by it and split by code (rules.matching.match_transfer
    with the tie). Every enabled learned rule on that IBAN (a deposit answered as spending or
    an investment before) is switched off and the lines waiting in Zu prüfen that name it are
    matched again. D162 amended (8): also called when a person confirms a bank line as a
    transfer out that is the out leg of a current link with the exchange's deposit and ticks
    the panel's box „IBAN als Einzahlungskonto von <Börse> merken“, or links such an exact
    pair by hand (transfers.learn_deposit_iban_on_confirm, link_by_hand).

    Returns deposit_iban_outcome, read under the account's row lock: nothing is learned unless
    it is learned, so nothing happens (None) for an account that is no exchange or holds an
    IBAN already, or a line without a counterparty IBAN or of the rental account, and the IBAN
    is refused (review, 15 Nov 2026) when another own account holds it (own_account) or when
    it carries other payees too (shared_iban: learning a payment provider's IBAN would make
    every later payment to it a deposit). The link stands either way."""
    _lock(ctx, account_id)
    outcome = deposit_iban_outcome(ctx.conn, account_id, transaction_id)
    if outcome is not DepositIbanOutcome.LEARNED:
        return outcome
    t = transaction_table.c
    line = ctx.conn.execute(
        select(
            carried_iban.iban_hmac().label("counterparty_iban_hmac"),
            carried_iban.iban_masked().label("counterparty_iban_masked"),
        ).where(t.id == transaction_id)
    ).one()
    try:
        with ctx.conn.begin_nested():
            ctx.conn.execute(
                update(account_table)
                .where(account_table.c.id == account_id)
                .values(
                    iban_masked=line.counterparty_iban_masked,
                    iban_hmac=line.counterparty_iban_hmac,
                    updated_at=ctx.now,
                )
            )
    except IntegrityError as exc:
        if violated_constraint(exc) == _IBAN_TAKEN:
            return DepositIbanOutcome.OWN_ACCOUNT
        raise
    append_event(
        ctx,
        EventType.ACCOUNT_UPDATED,
        account_id,
        Updated(
            changes=diff_changes(
                {"iban_masked": None}, {"iban_masked": line.counterparty_iban_masked}
            )
        ),
    )
    _own_iban(ctx, account_id, bytes(line.counterparty_iban_hmac))
    return DepositIbanOutcome.LEARNED


# --- An own account's IBAN from a transfer's tick (phase 10 §7.42, D590–D594) ---------------


# D590 amended: the kinds of account that learn only from the bank debit paying them (a
# deposit into an exchange, a card's settlement), never from a credit (a withdrawal, a refund).
_DEBIT_ONLY = (AccountKind.EXCHANGE.value, AccountKind.CREDIT_CARD.value)


def tick_direction_fits(kind: str, line_amount: Decimal) -> bool:
    """D590 amended: whether a bank line of `line_amount` may teach an account of `kind` its
    IBAN; False means no tick at all (an exchange's withdrawal, a card's refund)."""
    return kind not in _DEBIT_ONLY or line_amount < 0


def has_payee_answers(conn: Connection, named: bytes) -> bool:
    """D592 amended: the IBAN has an enabled learned rule, or a confirmed line naming it (its
    own IBAN or one carried, D437) is booked as something other than a transfer: a payee's
    IBAN, which the tick never makes an own account's."""
    r = matching_rule_table.c
    if (
        conn.execute(
            select(r.id)
            .where(r.enabled.is_(True), r.matcher["counterparty_iban_hmac"].astext == named.hex())
            .limit(1)
        ).first()
        is not None
    ):
        return True
    a, t = allocation_table.c, transaction_table.c
    return (
        conn.execute(
            select(a.id)
            .join(transaction_table, t.id == a.transaction_id)
            .where(
                carried_iban.has_iban(named),
                a.status == AllocationStatus.CONFIRMED.value,
                a.category.not_in(sorted(TRANSFER_CATEGORIES)),
            )
            .limit(1)
        ).first()
        is not None
    )


def transfer_iban_outcome(
    conn: Connection, account_id: UUID, transaction_id: UUID
) -> TransferIbanOutcome | None:
    """What the tick „Künftig solche Überträge automatisch verknüpfen“ does with the bank line
    `transaction_id`'s counterparty IBAN (its own, else the one carried from its CSV twin,
    phase 6 D437) for the own account `account_id`, read only (D590, D591; the guards of
    deposit_iban_outcome, D162 amended 15 Nov 2026, for every kind of account): learned when
    the account holds no IBAN of its own (a credit card: no payment IBAN), the line is a
    private account's and names one, no other own account holds it (its IBAN or a card's
    payment IBAN) and the private lines with it carry one payee (services.matching.
    is_shared_iban). A held IBAN is never overwritten (known when it is the same, has_iban
    when another). D590 amended: None (no tick) when an exchange or a card would learn from a
    credit; D592 amended: payee when the IBAN is a payee's (has_payee_answers). §7.45 (D625):
    statement_other when the account is a depot whose imported statements print another IBAN
    (depot_printed_ibans, by mask), which the import would then refuse as another account's.
    services.transfers._Ticks reads the same for the cards."""
    from .matching import is_shared_iban  # matching imports services that import this module

    acc, t = account_table.c, transaction_table.c
    account = conn.execute(
        select(acc.kind, acc.iban_hmac, acc.payment_iban_hmac).where(acc.id == account_id)
    ).one_or_none()
    line = conn.execute(
        select(
            carried_iban.iban_hmac().label("named"),
            carried_iban.iban_masked().label("named_masked"),
            acc.purpose,
            t.amount,
        )
        .join(account_table, acc.id == t.account_id)
        .where(t.id == transaction_id)
    ).one_or_none()
    if account is None or line is None:
        return TransferIbanOutcome.NO_IBAN
    if not tick_direction_fits(account.kind, line.amount):
        return None
    if line.named is None:
        return TransferIbanOutcome.NO_IBAN
    if line.purpose != AccountPurpose.PRIVATE.value:
        return TransferIbanOutcome.NOT_PRIVATE
    named = bytes(line.named)
    held = _held_iban(account)
    extras = _extra_rows(conn)
    if any(r.account_id == account_id and bytes(r.iban_hmac) == named for r in extras):
        return TransferIbanOutcome.KNOWN  # §7.47 2: an extra IBAN of this depot already
    if held is not None:
        if hmac.compare_digest(bytes(held), named):
            return TransferIbanOutcome.KNOWN
        if account.kind != AccountKind.DEPOT.value:
            return TransferIbanOutcome.HAS_IBAN
        # §7.47 2 (D635): a depot that holds an IBAN learns this one as an extra IBAN
    # §7.47 2 (D635): a depot whose statements print another IBAN learns this one as an
    # extra IBAN (learns_extra); D625's refusal (statement_other) applies no more
    other = conn.execute(
        select(acc.id)
        .where(acc.id != account_id, or_(acc.iban_hmac == named, acc.payment_iban_hmac == named))
        .limit(1)
    ).first()
    holders = {r.account_id for r in extras if bytes(r.iban_hmac) == named} - {account_id}
    # §7.47 12 (D645): the depots of one provider may share an extra IBAN, no other account
    if other is not None or (holders and not _shares_with(conn, account_id, holders)):
        return TransferIbanOutcome.OWN_ACCOUNT
    if is_shared_iban(conn, named):
        return TransferIbanOutcome.SHARED_IBAN
    if has_payee_answers(conn, named):
        return TransferIbanOutcome.PAYEE
    return TransferIbanOutcome.LEARNED


def depot_printed_ibans(
    conn: Connection, account_ids: Sequence[UUID] | None = None
) -> dict[UUID, frozenset[str]]:
    """§7.45 (D625): per depot, the IBANs its imported cash statements print, masked: the import
    keeps the printed IBAN only so, in its statement.imported event (account_iban_masked, the
    read of _with_depot_facts' proposal). One read; a depot whose statements print none is
    absent. `account_ids` narrows it to those accounts."""
    i, e = import_table.c, event_table.c
    printed = e.payload["account_iban_masked"].astext
    query = (
        select(i.account_id, printed.label("masked"))
        .join(
            event_table,
            and_(e.entity_id == i.id, e.type == EventType.STATEMENT_IMPORTED.value),
        )
        .where(i.format == StatementFormat.DEPOT_PDF.value, printed.is_not(None))
        .distinct()
    )
    if account_ids is not None:
        query = query.where(i.account_id.in_(list(account_ids)))
    found: dict[UUID, set[str]] = {}
    for row in conn.execute(query):
        found.setdefault(row.account_id, set()).add(row.masked)
    return {k: frozenset(v) for k, v in found.items()}


def statement_prints_other(printed: frozenset[str] | None, named_masked: str | None) -> bool:
    """D625: whether a depot's statements (depot_printed_ibans) print an IBAN other than the one
    a bank line names. Compared by mask (country, check digits, last four), the only form the
    import keeps; a line whose IBAN has no mask is treated as another."""
    if not printed:
        return False
    return any(masked != named_masked for masked in printed)


def _extra_rows(conn: Connection) -> list[Row]:
    from .transfers import extra_ibans  # transfers imports this module's callers

    return extra_ibans(conn)


def _shares_with(conn: Connection, account_id: UUID, holders: set[UUID]) -> bool:
    from .transfers import shares_with  # transfers imports this module's callers

    return shares_with(conn, account_id, holders)


def _provider_group(conn: Connection, account_id: UUID) -> list[UUID]:
    """§7.47 12 (D645): the depots of the account's provider, itself included, in id order (the
    lock order); [account_id] for an account in no provider group."""
    from .transfers import provider_groups  # transfers imports this module's callers

    return sorted(provider_groups(conn).get(account_id, frozenset()) | {account_id})


def learns_extra(
    conn: Connection, account_id: UUID, kind: str, held: bytes | None, named_masked: str | None
) -> bool:
    """Phase 10 §7.47 2 (D635): whether the tick adds the line's IBAN to `account_extra_iban`
    rather than make it the account's own: a depot that holds an IBAN, or whose imported
    statements print another one (depot_printed_ibans, statement_prints_other: by mask). A
    depot with neither learns it as its own, as before (§7.47 9 checks it against its first
    statement)."""
    if kind != AccountKind.DEPOT.value:
        return False
    if held is not None:
        return True
    return statement_prints_other(
        depot_printed_ibans(conn, [account_id]).get(account_id), named_masked
    )


def _held_iban(account: Row) -> bytes | None:
    """The IBAN a transfer to the account names: a credit card's payment IBAN (D176 (4)),
    every other kind's own IBAN."""
    if account.kind == AccountKind.CREDIT_CARD.value:
        return account.payment_iban_hmac
    return account.iban_hmac


def learn_transfer_iban(
    ctx: CommandContext, account_id: UUID, transaction_id: UUID
) -> TransferIbanOutcome | None:
    """D590: POST /transfers with the tick ticked. Under the account's row lock (taken before
    the transfer lock, services.transfers._lock_leg_accounts) the outcome is read again; when
    learned, the line's counterparty IBAN, as the bank stored it (masked + HMAC'd, never read
    from a request), becomes the account's IBAN (a credit card's payment IBAN), recorded as
    account.iban_learned. It then joins the household's own IBANs, so the next transfer
    naming it is booked by the IBAN and linked by the matcher (D162); the enabled learned
    rules on it are switched off and the waiting lines naming it matched again (_own_iban).
    A refusal changes nothing and the link stands.

    §7.47 12 (D645): on a payout (the line a credit) from a depot whose provider has other
    depots, the IBAN becomes an extra IBAN of every depot of that provider (one
    account.iban_added each); an IBAN other depots of the provider hold already is learned as
    an extra IBAN too, never as the depot's own. The provider's depots are locked in id order
    (services.transfers._lock_leg_accounts took them already when called from a link)."""
    group = _provider_group(ctx.conn, account_id)
    for locked in group:
        _lock(ctx, locked)
    outcome = transfer_iban_outcome(ctx.conn, account_id, transaction_id)
    if outcome is not TransferIbanOutcome.LEARNED:
        return outcome
    named = bytes(
        ctx.conn.execute(
            select(carried_iban.iban_hmac()).where(transaction_table.c.id == transaction_id)
        ).scalar_one()
    )
    switched = [  # D593 amended: what _own_iban switches off, recorded to switch back on
        r.id for r in enabled_rules(ctx.conn) if r.matcher.counterparty_iban_hmac == named.hex()
    ]
    account = ctx.conn.execute(
        select(account_table.c.kind, account_table.c.iban_hmac).where(
            account_table.c.id == account_id
        )
    ).one()
    payment = account.kind == AccountKind.CREDIT_CARD.value
    t = transaction_table.c
    line = ctx.conn.execute(
        select(
            carried_iban.iban_hmac().label("counterparty_iban_hmac"),
            carried_iban.iban_masked().label("counterparty_iban_masked"),
            t.amount,
        ).where(t.id == transaction_id)
    ).one()
    if line.counterparty_iban_masked is None:
        return TransferIbanOutcome.NO_IBAN
    # §7.47 12 (D645): a payout's tick reaches every depot of the provider
    fan = [i for i in group if i != account_id] if line.amount > 0 else []
    shared = any(
        bytes(r.iban_hmac) == named and r.account_id != account_id for r in _extra_rows(ctx.conn)
    )
    if (
        fan
        or shared
        or learns_extra(
            ctx.conn, account_id, account.kind, account.iban_hmac, line.counterparty_iban_masked
        )
    ):
        return _add_extra_iban(
            ctx,
            account_id,
            line.counterparty_iban_masked,
            bytes(line.counterparty_iban_hmac),
            transaction_id,
            switched,
            also=fan,
        )
    values = (
        {
            "payment_iban_masked": line.counterparty_iban_masked,
            "payment_iban_hmac": line.counterparty_iban_hmac,
        }
        if payment
        else {
            "iban_masked": line.counterparty_iban_masked,
            "iban_hmac": line.counterparty_iban_hmac,
        }
    )
    try:
        with ctx.conn.begin_nested():
            ctx.conn.execute(
                update(account_table)
                .where(account_table.c.id == account_id)
                .values(**values, updated_at=ctx.now)
            )
    except IntegrityError as exc:
        if violated_constraint(exc) == _IBAN_TAKEN:
            return TransferIbanOutcome.OWN_ACCOUNT
        raise
    append_event(
        ctx,
        EventType.ACCOUNT_IBAN_LEARNED,
        account_id,
        AccountIbanLearned(
            iban_masked=line.counterparty_iban_masked,
            payment=payment,
            transaction_id=transaction_id,
            rules_switched_off=switched,
        ),
    )
    _own_iban(ctx, account_id, bytes(line.counterparty_iban_hmac))
    return TransferIbanOutcome.LEARNED


def _add_extra_iban(
    ctx: CommandContext,
    account_id: UUID,
    masked: str,
    iban_hmac: bytes,
    transaction_id: UUID | None,
    switched: list[UUID],
    *,
    also: Sequence[UUID] = (),
) -> TransferIbanOutcome:
    """§7.47 2 (D635): the IBAN joins the depot's extra IBANs (account.iban_added), becomes
    an own IBAN for matching, and _own_iban switches its learned rules off and matches the
    waiting lines naming it again. §7.47 12 (D645): also the depots `also` (the provider's
    other depots, on a payout's tick), one row and one account.iban_added each for a depot
    that does not hold it yet, each naming the rules switched off (so whichever of them is
    forgotten last switches them back on); the rules and the waiting lines are done once.
    known when the depot holds it already (the partial UNIQUE index, per account)."""
    x = extra_iban_table.c
    outcome = TransferIbanOutcome.LEARNED
    for target in (account_id, *also):
        try:
            with ctx.conn.begin_nested():
                extra_id = ctx.conn.execute(
                    insert(extra_iban_table)
                    .values(
                        workspace_id=ctx.workspace_id,
                        account_id=target,
                        iban_masked=masked,
                        iban_hmac=iban_hmac,
                        transaction_id=transaction_id,
                        created_at=ctx.now,
                    )
                    .returning(x.id)
                ).scalar_one()
        except IntegrityError as exc:
            if violated_constraint(exc) != _EXTRA_TAKEN:
                raise
            if target == account_id:
                outcome = TransferIbanOutcome.KNOWN
            continue
        append_event(
            ctx,
            EventType.ACCOUNT_IBAN_ADDED,
            target,
            AccountIbanAdded(
                extra_iban_id=extra_id,
                iban_masked=masked,
                transaction_id=transaction_id,
                rules_switched_off=switched,
            ),
        )
    _own_iban(ctx, account_id, iban_hmac)
    return outcome


def forget_extra_iban(ctx: CommandContext, account_id: UUID, extra_id: UUID) -> Account:
    """§7.47 2 (D635): POST /accounts/{id}/extra-ibans/{extra_id}/forget („Vergessen“). The
    extra IBAN is removed (removed_at, account.iban_removed; the row and the added event
    stay), the rules its learning switched off are on again, and the lines naming it that wait
    in Zu prüfen are matched again (they wait for a person). Lines and links booked meanwhile
    stay as they are, as for a forgotten learned IBAN (D593). 404 for an extra IBAN not in
    force on this account.

    §7.47 12 (D645): an IBAN several depots of one provider hold is removed from this depot
    only; the rules are switched back on only when no depot holds it any more, then those every
    depot's learning switched off while this one held it. The holders are locked in id order."""
    x = extra_iban_table.c
    named = ctx.conn.execute(
        select(x.iban_hmac).where(x.id == extra_id, x.account_id == account_id)
    ).scalar_one_or_none()
    holders = (
        set(
            ctx.conn.execute(
                select(x.account_id).where(x.iban_hmac == named, x.removed_at.is_(None))
            ).scalars()
        )
        if named is not None
        else set()
    )
    for locked in sorted(holders | {account_id}):
        _lock(ctx, locked)
    row = ctx.conn.execute(
        select(x.id, x.iban_masked, x.iban_hmac, x.created_at).where(
            x.id == extra_id, x.account_id == account_id, x.removed_at.is_(None)
        )
    ).one_or_none()
    if row is None:
        raise NotFoundError(EntityType.ACCOUNT, extra_id)
    ctx.conn.execute(update(extra_iban_table).where(x.id == extra_id).values(removed_at=ctx.now))
    still = ctx.conn.execute(
        select(x.id).where(x.iban_hmac == row.iban_hmac, x.removed_at.is_(None)).limit(1)
    ).first()
    restored: list[UUID] = []
    if still is None:
        # the rows of this IBAN in force while this one was (this one included)
        cohort = ctx.conn.execute(
            select(x.id).where(
                x.iban_hmac == row.iban_hmac,
                or_(x.removed_at.is_(None), x.removed_at >= row.created_at),
            )
        ).scalars()
        e = event_table.c
        for payload in ctx.conn.execute(
            select(e.payload)
            .where(
                e.type == EventType.ACCOUNT_IBAN_ADDED.value,
                e.payload["extra_iban_id"].astext.in_([str(i) for i in cohort]),
            )
            .order_by(e.seq)
        ).scalars():
            for found in payload.get("rules_switched_off") or []:
                if UUID(str(found)) not in restored:
                    restored.append(UUID(str(found)))
    for rule_id in restored:
        enable_rule(ctx, rule_id)
    append_event(
        ctx,
        EventType.ACCOUNT_IBAN_REMOVED,
        account_id,
        AccountIbanRemoved(
            extra_iban_id=extra_id, iban_masked=row.iban_masked, rules_switched_on=restored
        ),
    )
    _rematch_waiting(ctx, account_id)
    return with_learned_iban(ctx.conn, [_account(ctx.conn, account_id)])[0]


def _learned_now(conn: Connection, account_ids: Sequence[UUID] | None = None) -> dict[UUID, Row]:
    """D593: per account, its newest account.iban_learned or account.iban_forgotten event (one
    read; the event log's entity index), so an IBAN the tick learned and nobody forgot."""
    e = event_table.c
    query = select(e.entity_id, e.type, e.payload).where(
        e.entity_type == EntityType.ACCOUNT.value,
        e.type.in_([EventType.ACCOUNT_IBAN_LEARNED.value, EventType.ACCOUNT_IBAN_FORGOTTEN.value]),
    )
    if account_ids is not None:
        query = query.where(e.entity_id.in_(list(account_ids)))
    newest: dict[UUID, Row] = {}
    for row in conn.execute(query.order_by(e.seq)):
        newest[row.entity_id] = row
    return newest


def _still_learned(row: Row | None, account: Account) -> bool:
    """Whether the account still holds the IBAN its newest account.iban_learned names (a
    depot's IBAN confirmed from a statement since, say, is no longer the tick's)."""
    if row is None or row.type != EventType.ACCOUNT_IBAN_LEARNED.value:
        return False
    held = account.payment_iban_masked if row.payload.get("payment") else account.iban_masked
    return held is not None and held == row.payload.get("iban_masked")


def iban_tick_learned(conn: Connection, account_id: UUID, iban_masked: str | None) -> bool:
    """§7.47 9 (D642): whether the account's own IBAN (`iban_masked`) is still the one the
    transfer tick taught it (D593's account.iban_learned, not forgotten or replaced since)."""
    row = _learned_now(conn, [account_id]).get(account_id)
    return _tick_taught(row, iban_masked)


def _tick_taught(row: Row | None, iban_masked: str | None) -> bool:
    if row is None or row.type != EventType.ACCOUNT_IBAN_LEARNED.value:
        return False
    if row.payload.get("payment"):
        return False
    return iban_masked is not None and iban_masked == row.payload.get("iban_masked")


TEXTS = i18n.Texts(
    "accounts",
    {
        # §7.47 9 (D642): a depot's statement prints another IBAN than the tick taught it. The
        # card is the question and its buttons; the two answers are explained behind „Warum?“.
        "depot_iban": (
            "Hausbuch hat die IBAN dieses Depots aus einer Überweisung gelernt; sein "
            "Kontoauszug nennt eine andere. „Verrechnungskonto behalten“: die gelernte bleibt als "
            "Verrechnungskonto, die des Auszugs wird die des Depots. „Vergessen“: die gelernte "
            "wird vergessen, die Zahlungen mit ihr werden neu zugeordnet.",
            "Hausbuch learned this depot's IBAN from a transfer; its statement names another. "
            "“Keep as clearing account” („Verrechnungskonto behalten“): the learned one stays as "
            "the clearing account, the statement's becomes the depot's. “Forget” („Vergessen“): "
            "the learned one is forgotten and the payments naming it are matched again.",
        ),
        "depot_iban.question": ("Welche IBAN gehört zum Depot?", "Which IBAN is the depot's?"),
        # §7.47 12 (D645): a payout naming a clearing IBAN several depots share
        "payout_portfolio": (
            "Bis zur Antwort zieht Hausbuch die Auszahlung bei keinem Portfolio ab.",
            "Until you answer, Hausbuch takes the payout off no portfolio.",
        ),
        "payout_portfolio.question": ("Aus welchem Portfolio?", "From which portfolio?"),
    },
)


def portfolio_items(conn: Connection) -> list[InboxItem]:
    """§7.47 12 (D645): one Zu prüfen card per payout naming a clearing IBAN several depots of
    one provider share, booked as a transfer in, not linked and not answered, computed on read
    („Aus welchem Portfolio?“, one button per depot, POST /transactions/{id}/portfolio). Its
    one line says that until the answer the payout is taken off no portfolio. One read of the
    depots' labels besides services.transfers.waiting_payouts."""
    from datetime import UTC, datetime, time

    from .transfers import waiting_payouts  # transfers imports this module's callers

    found = waiting_payouts(conn)
    if not found:
        return []
    acc = account_table.c
    ids = sorted({i for _, holders in found for i in holders})
    labels = dict(conn.execute(select(acc.id, acc.label).where(acc.id.in_(ids))).tuples().all())
    return [
        InboxItem(
            kind=InboxItemKind.PAYOUT_PORTFOLIO,
            created_at=datetime.combine(leg.leg.booked_on, time(), tzinfo=UTC),
            reasoning=TEXTS("payout_portfolio"),
            question=TEXTS("payout_portfolio.question"),
            transaction_id=leg.leg.id,
            portfolios=sorted(
                (PortfolioChoice(account_id=i, label=labels.get(i, "")) for i in holders),
                key=lambda c: (c.label, str(c.account_id)),
            ),
        )
        for leg, holders in found
    ]


def choose_portfolio(
    ctx: CommandContext, transaction_id: UUID, body: PortfolioChosenBody
) -> PortfolioChosen:
    """§7.47 12 (D645): POST /transactions/{id}/portfolio, the answer to „Aus welchem
    Portfolio?“: transaction.portfolio_chosen on the line (append-only; a later answer
    supersedes it), then the line is matched against the chosen depot's legs at once
    (services.transfers.link_after_answer, which then tries the transfer legs near it on the
    depots holding the IBAN), so a statement already there links it. 404 for an unknown
    line; 409 when the line names no IBAN that depot shares with others, or is linked already."""
    from .transfers import (  # transfers imports this module's callers
        link_after_answer,
        shared_ibans,
    )

    t = transaction_table.c
    line = ctx.conn.execute(
        select(t.id, t.amount, t.booking_date, carried_iban.iban_hmac().label("named")).where(
            t.id == transaction_id
        )
    ).one_or_none()
    if line is None:
        raise NotFoundError(EntityType.TRANSACTION, transaction_id)
    holders = shared_ibans(ctx.conn).get(bytes(line.named).hex()) if line.named else None
    if line.amount <= 0 or holders is None or body.account_id not in holders:
        raise ConflictError("the line is no payout naming an IBAN this depot shares")
    from .transfers import _linked_ids  # transfers imports this module's callers

    if transaction_id in _linked_ids(ctx.conn):
        raise ConflictError("the payout is linked already")
    _record_portfolio(ctx, transaction_id, body.account_id, line.booking_date)
    return PortfolioChosen(linked=link_after_answer(ctx, transaction_id, holders))


def _record_portfolio(
    ctx: CommandContext, transaction_id: UUID, account_id: UUID, booking_date: date
) -> None:
    """D645: transaction.portfolio_chosen on the line, naming the depot (append-only)."""
    append_event(
        ctx,
        EventType.TRANSACTION_PORTFOLIO_CHOSEN,
        transaction_id,
        TransactionPortfolioChosen(account_id=account_id),
        effective_date=booking_date,
    )


def _payout_refusal(conn: Connection, line: "Line") -> str | None:
    """§7.48 (D646): why the bank line (a services.matching.Line) is no payout „Aus eigenem
    Depot ausgezahlt“ may book, None when it is one: a credit on a private current account, of
    a reconciled import, not excluded and not the later line of an open possible duplicate,
    naming an IBAN (its own, else the carried one) that is no account's IBAN, payment IBAN or
    extra IBAN in force, and no leg of a current transfer link. The offer and the command read
    the same test. Kept reads only, besides the line."""
    from .transfers import _linked_ids, own_account_hmacs  # it imports this module's callers

    if line.tx.amount <= 0:
        return "the line is no credit"
    if line.account_kind != AccountKind.BANK_CURRENT.value or not line.private:
        return "the line is not on a private current account"
    if line.import_status is not ImportStatus.RECONCILED or line.excluded:
        return "the line's import is not reconciled, or the line is excluded"
    if line.awaiting_duplicate:
        return "the line waits for a duplicate decision"
    if line.counterparty_iban_hmac is None:
        return "the line names no IBAN"
    if bytes(line.counterparty_iban_hmac).hex() in own_account_hmacs(conn):
        return "the line names an own account's IBAN"
    if line.tx.id in _linked_ids(conn):
        return "the line is linked already"
    # Review of §7.48: an IBAN the household's lines already show with two payees (D160) is
    # not taught, so other payees' lines never become own transfers by the matcher.
    from .matching import is_shared_iban

    if is_shared_iban(conn, bytes(line.counterparty_iban_hmac)):
        return "the IBAN is used by several payees"
    return None


def depot_payout_offer(conn: Connection, line: "Line") -> DepotPayoutOffer | None:
    """§7.48 (D646): the button „Aus eigenem Depot ausgezahlt“ for the bank line (a
    services.matching.Line) and the household's depots grouped by provider (compared trimmed
    and case-folded, as provider_groups; shown as typed on the first depot by label; the depots
    without a provider last), each by label; None when the line is no such payout or the
    household has no depot. One read of the depots, only for a line that passes the test."""
    if _payout_refusal(conn, line) is not None:
        return None
    acc = account_table.c
    depots = conn.execute(
        select(acc.id, acc.label, acc.provider)
        .where(acc.kind == AccountKind.DEPOT.value)
        .order_by(acc.label, acc.id)
    ).all()
    if not depots:
        return None
    groups: dict[str, tuple[str | None, list[DepotPayoutChoice]]] = {}
    for d in depots:
        typed = (d.provider or "").strip()
        named, choices = groups.setdefault(typed.casefold(), (typed or None, []))
        choices.append(DepotPayoutChoice(account_id=d.id, label=d.label))
    return DepotPayoutOffer(
        providers=[
            DepotPayoutProvider(provider=named, depots=choices)
            for key, (named, choices) in sorted(groups.items(), key=lambda g: (not g[0], g[0]))
        ]
    )


def paid_out_from_depot(
    ctx: CommandContext, transaction_id: UUID, body: PaidOutFromDepotBody, *, iban_key: bytes
) -> TransactionAllocations:
    """§7.48 (D646): POST /transactions/{id}/paid-out-from-depot, „Aus eigenem Depot
    ausgezahlt“. Under the rows of the chosen depot's provider group (locked in id order before
    the line and the transfer lock, as the tick's link takes them):
    (b) the line's counterparty IBAN, as the bank stored it, becomes an extra IBAN of the
    chosen depot and of every other depot of its provider (_add_extra_iban, D645's fan-out; one
    account.iban_added each), its enabled learned rules switched off and the waiting lines
    naming it matched again, as the tick does; (c) when several depots then hold it,
    transaction.portfolio_chosen names the chosen one (D645's answer); (a) the line is booked
    as one internal_transfer_in row, the person's answer (review.allocate_transaction: method
    user, the earlier rows superseded, no rule learned), after (b) and (c) so its own matching
    sees the IBAN as the chosen depot's; (d) transfers.link_after_answer. Returns the line's
    panel as the booking answered it. 404 for an unknown line or account; 409 for an account
    that is no depot, and for a line _payout_refusal names (nothing written). The tick's payee
    and shared-IBAN guards do not apply: the person says it is the household's own money."""
    from . import matching, review  # both import modules that import this one
    from .transfers import link_after_answer

    acc = account_table.c
    depot = ctx.conn.execute(select(acc.kind).where(acc.id == body.account_id)).scalar_one_or_none()
    if depot is None:
        raise NotFoundError(EntityType.ACCOUNT, body.account_id)
    if depot != AccountKind.DEPOT.value:
        raise ConflictError("the account is no depot")
    group = _provider_group(ctx.conn, body.account_id)
    for locked in group:
        _lock(ctx, locked)
    line = matching.load_line(ctx.conn, transaction_id, lock=True)
    if line is None:
        raise NotFoundError(EntityType.TRANSACTION, transaction_id)
    refusal = _payout_refusal(ctx.conn, line)
    if refusal is not None:
        raise ConflictError(refusal)
    named = bytes(line.counterparty_iban_hmac)
    masked = ctx.conn.execute(
        select(carried_iban.iban_masked()).where(transaction_table.c.id == transaction_id)
    ).scalar_one()
    switched = [
        r.id for r in enabled_rules(ctx.conn) if r.matcher.counterparty_iban_hmac == named.hex()
    ]
    others = [i for i in group if i != body.account_id]
    _add_extra_iban(ctx, body.account_id, masked, named, transaction_id, switched, also=others)
    if others:
        _record_portfolio(ctx, transaction_id, body.account_id, line.tx.booking_date)
    answer = AllocationSet(
        transaction_id=transaction_id,
        allocations=[
            AllocationDraft(amount=line.tx.amount, category=AllocationCategory.INTERNAL_TRANSFER_IN)
        ],
        method=AllocationMethod.USER,
        confidence=Decimal(1),
    )
    view = review.allocate_transaction(
        ctx,
        transaction_id,
        ConfirmAllocationsBody(allocation_set=answer, learn_rule=False),
        iban_key=iban_key,
    )
    link_after_answer(ctx, transaction_id, frozenset(group))
    return view


def _depot_checks(conn: Connection) -> list[tuple[Row, Row]]:
    """§7.47 9 (D642): each depot whose own IBAN is still the tick's and whose imported
    statements print another one, with its learned event. Three reads at most, one when no
    depot holds an IBAN."""
    acc = account_table.c
    depots = conn.execute(
        select(acc.id, acc.iban_masked, acc.updated_at).where(
            acc.kind == AccountKind.DEPOT.value, acc.iban_hmac.is_not(None)
        )
    ).all()
    if not depots:
        return []
    newest = _learned_now(conn, [d.id for d in depots])
    learned = [(d, newest[d.id]) for d in depots if _tick_taught(newest.get(d.id), d.iban_masked)]
    if not learned:
        return []
    printed = depot_printed_ibans(conn, [d.id for d, _ in learned])
    return [
        (d, event)
        for d, event in learned
        if statement_prints_other(printed.get(d.id), d.iban_masked)
    ]


def depot_iban_items(conn: Connection) -> list[InboxItem]:
    """§7.47 9 (D642): one Zu prüfen card per depot whose statement prints an IBAN other than
    the one the transfer tick taught it, computed on read („Welche IBAN gehört zum Depot?“),
    answered by POST /accounts/{id}/learned-iban/keep („Verrechnungskonto behalten“) or
    /learned-iban/forget („Vergessen“); either answer ends it. Texts quote no IBAN."""
    return [
        InboxItem(
            kind=InboxItemKind.DEPOT_IBAN_CHECK,
            created_at=depot.updated_at,
            reasoning=TEXTS("depot_iban"),
            question=TEXTS("depot_iban.question"),
            account_id=depot.id,
        )
        for depot, _event in _depot_checks(conn)
    ]


def keep_learned_as_clearing(
    ctx: CommandContext, store: BlobStore, account_id: UUID, *, iban_key: bytes
) -> Account:
    """§7.47 9 (D642): „Verrechnungskonto behalten“. The IBAN the tick taught the depot becomes
    its extra (clearing) IBAN (account.iban_added, its rules kept off), and the IBAN the
    latest statement prints, read again from that statement's original, becomes the depot's
    own (confirm_depot_iban: account.updated). 409 when the depot's IBAN is not the tick's
    or no statement prints another."""
    _lock(ctx, account_id)
    found = next((c for c in _depot_checks(ctx.conn) if c[0].id == account_id), None)
    if found is None:
        raise ConflictError("the depot's IBAN is not the tick's, or no statement prints another")
    _depot, event = found
    acc = account_table.c
    held = ctx.conn.execute(
        select(acc.iban_masked, acc.iban_hmac).where(acc.id == account_id)
    ).one()
    ctx.conn.execute(
        update(account_table)
        .where(acc.id == account_id)
        .values(iban_masked=None, iban_hmac=None, updated_at=ctx.now)
    )
    # the learned IBAN leaves the depot's own (account.iban_forgotten, its rules stay off:
    # they move with it to the extra IBAN) ...
    append_event(
        ctx,
        EventType.ACCOUNT_IBAN_FORGOTTEN,
        account_id,
        AccountIbanForgotten(iban_masked=held.iban_masked, payment=False, rules_switched_on=[]),
    )
    proposal = _with_depot_facts(ctx.conn, [_account(ctx.conn, account_id)])[0].iban_proposal
    if proposal is None:
        raise ConflictError("no statement prints another IBAN")
    tx = event.payload.get("transaction_id")
    switched = [UUID(str(r)) for r in event.payload.get("rules_switched_off") or []]
    outcome = _add_extra_iban(
        ctx,
        account_id,
        held.iban_masked,
        bytes(held.iban_hmac),
        UUID(tx) if tx else None,
        switched,
    )
    if outcome is not TransferIbanOutcome.LEARNED:
        raise ConflictError("another account holds the learned IBAN")
    confirm_depot_iban(
        ctx,
        store,
        account_id,
        ConfirmPaymentIbanBody(import_id=proposal.import_id),
        iban_key=iban_key,
    )
    return with_learned_iban(ctx.conn, [_account(ctx.conn, account_id)])[0]


def with_learned_iban(conn: Connection, accounts: list[Account]) -> list[Account]:
    """GET /accounts and GET /accounts/{id}: each account's `iban_learned` (D593), from one
    read of the two events."""
    if not accounts:
        return accounts
    newest = _learned_now(conn, [a.id for a in accounts])
    extras: dict[UUID, list[ExtraIban]] = {}
    for r in _extra_rows(conn):  # §7.47 2 (D635), the kept read
        extras.setdefault(r.account_id, []).append(ExtraIban(id=r.id, iban_masked=r.iban_masked))
    return [
        a.model_copy(
            update={
                "iban_learned": _still_learned(newest.get(a.id), a),
                "extra_ibans": extras.get(a.id, []),
            }
        )
        for a in accounts
    ]


def forget_learned_iban(ctx: CommandContext, account_id: UUID) -> Account:
    """D593: POST /accounts/{id}/learned-iban/forget. The IBAN the tick learned (and nobody
    forgot or replaced since) is removed from the account, recorded as account.iban_forgotten;
    the account then holds none, as before the tick, and a later transfer naming it waits for
    a person again; the rules its learning switched off are switched on again
    (D593 amended). The lines naming it that wait in Zu prüfen are matched again (§7.47 9,
    D642: matching.waiting_lines reads the IBAN from the learned event's line). Lines and links
    booked meanwhile stay as they are (a person re-books one in Konten › Umsätze or ends a link
    with „Verknüpfung lösen“). 409 when the account holds no learned IBAN. Append-only: the
    learned and the forgotten event both stay."""
    _lock(ctx, account_id)
    account = _account(ctx.conn, account_id)
    row = _learned_now(ctx.conn, [account_id]).get(account_id)
    if not _still_learned(row, account):
        raise ConflictError("the account holds no IBAN learned from a transfer")
    assert row is not None
    payment = bool(row.payload.get("payment"))
    values = (
        {"payment_iban_masked": None, "payment_iban_hmac": None}
        if payment
        else {"iban_masked": None, "iban_hmac": None}
    )
    ctx.conn.execute(
        update(account_table)
        .where(account_table.c.id == account_id)
        .values(**values, updated_at=ctx.now)
    )
    restored = [UUID(str(r)) for r in row.payload.get("rules_switched_off") or []]
    for rule_id in restored:
        enable_rule(ctx, rule_id)
    append_event(
        ctx,
        EventType.ACCOUNT_IBAN_FORGOTTEN,
        account_id,
        AccountIbanForgotten(
            iban_masked=row.payload["iban_masked"], payment=payment, rules_switched_on=restored
        ),
    )
    _rematch_waiting(ctx, account_id)
    return with_learned_iban(ctx.conn, [_account(ctx.conn, account_id)])[0]


def _with_statement_facts(conn: Connection, accounts: list[Account]) -> list[Account]:
    return _with_depot_facts(conn, _with_card_facts(conn, accounts))


def _with_depot_facts(conn: Connection, accounts: list[Account]) -> list[Account]:
    """A depot's IBAN proposal: the IBAN its latest cash statement prints (by its last
    booking, then when it was imported), from the statement.imported events, offered while it
    is not the confirmed one."""
    depots = [a.id for a in accounts if a.kind is AccountKind.DEPOT]
    if not depots:
        return accounts
    rows = conn.execute(
        select(import_table.c.account_id, import_table.c.id, event_table.c.payload)
        .join(
            event_table,
            and_(
                event_table.c.entity_id == import_table.c.id,
                event_table.c.type == EventType.STATEMENT_IMPORTED.value,
            ),
        )
        .where(
            import_table.c.account_id.in_(depots),
            import_table.c.format == StatementFormat.DEPOT_PDF.value,
        )
        .order_by(
            import_table.c.last_booking_on.desc().nulls_last(),
            import_table.c.created_at.desc(),
            event_table.c.seq.desc(),
        )
    ).all()
    printed: dict[UUID, DepotIbanProposal] = {}
    for row in rows:
        masked = row.payload.get("account_iban_masked")
        if masked and row.account_id not in printed:
            printed[row.account_id] = DepotIbanProposal(import_id=row.id, iban_masked=masked)
    result = []
    for account in accounts:
        proposal = printed.get(account.id)
        if proposal is not None and proposal.iban_masked == account.iban_masked:
            proposal = None
        if proposal is not None:
            account = account.model_copy(update={"iban_proposal": proposal})
        result.append(account)
    return result
