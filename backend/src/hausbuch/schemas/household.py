"""Household accounts, assets, movements, transfers, prices and net worth
(docs/phases/phase-6.md §10, §11; migration 0025).

Phase 6 step 0 writes the shapes; the steps that build each rule fill them (step 1:
ownership, taxonomy; step 2: transfers; step 4: the depot; step 5: the exchange and prices;
step 6: valuations and net worth). Money stays Decimal: EUR figures are numeric(14,2), units
numeric(38,18) (numeric(28,10) until phase 7's migration 0042), prices numeric(20,8), each
refusing a JSON number like every decimal type of schemas/common.py.

The account sets (AccountKind, AccountPurpose) live in enums.py and the transfer leg in
allocation.py (MatchContext carries it); both are re-exported here so phase 6 code imports
one module.
"""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction
from typing import Annotated, Literal, Protocol, Self
from uuid import UUID

from pydantic import AfterValidator, Field, JsonValue, StringConstraints, model_validator

from .allocation import AllocationCategory, TransferLeg, TransferLegSource
from .common import (
    _STRING_ONLY,
    Confidence,
    Money,
    MutableRecord,
    NonNegativeMoney,
    Record,
    Schema,
    _string_schema,
)
from .enums import (
    BANK_ACCOUNT_KINDS,
    AccountKind,
    AccountPurpose,
    ImportStatus,
    ReturnInputKind,
)

__all__ = [
    "DepotAccountPositions",
    "DepotDocumentStatus",
    "DepotPosition",
    "EtfOverview",
    "BANK_ACCOUNT_KINDS",
    "AccountKind",
    "AccountPurpose",
    "TransferLeg",
    "TransferLegSource",
]

# --- Value types ----------------------------------------------------------------------

QUANTITY_PLACES = 18  # numeric(38,18) since migration 0042 (phase 7 §15.1 item 9)
_PHASE6_PLACES = 10  # numeric(28,10), the columns before 0042


def _trim_places(value: Decimal) -> Decimal:
    """Drop the trailing zeros numeric(38,18) adds beyond the tenth place, never below it:
    a stored 1.5 read back as 1.500000000000000000 is 1.5000000000, as numeric(28,10) gave it
    before migration 0042, so every phase 6 figure keeps its text on the wire; an 18-decimal
    amount keeps its digits (0.000021000000147). The same number either way. Built from the
    digit tuple, never through the context (28 digits), so no digit is rounded."""
    if not value.is_finite():
        return value
    sign, digits, exponent = value.as_tuple()
    assert isinstance(exponent, int)
    while exponent < -_PHASE6_PLACES and len(digits) > 1 and digits[-1] == 0:
        digits, exponent = digits[:-1], exponent + 1
    if exponent < -_PHASE6_PLACES and digits == (0,):
        exponent = -_PHASE6_PLACES  # a stored zero: 0E-18 -> 0E-10, "0.0000000000"
    return Decimal((sign, digits, exponent))


# numeric(38,18): units of an asset (an ETF's shares to 6 places, a coin's to 8, an ERC-20
# token's to 18). Signed: a disposal or an out-transfer is negative on the account.
Quantity = Annotated[
    Decimal,
    Field(max_digits=38, decimal_places=QUANTITY_PLACES),
    _STRING_ONLY,
    AfterValidator(_trim_places),
    _string_schema(QUANTITY_PLACES, signed=True),
]
NonNegativeQuantity = Annotated[
    Decimal,
    Field(ge=0, max_digits=38, decimal_places=QUANTITY_PLACES),
    _STRING_ONLY,
    AfterValidator(_trim_places),
    _string_schema(QUANTITY_PLACES),
]
# numeric(20,8): a price in EUR per unit (a coin's price may need 8 places).
PriceEur = Annotated[
    Decimal,
    Field(gt=0, max_digits=20, decimal_places=8),
    _STRING_ONLY,
    _string_schema(8),
]
# An ISIN: country, nine alphanumerics, one check digit (the check digit is not verified).
Isin = Annotated[str, Field(pattern=r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")]
AssetSymbol = Annotated[str, Field(pattern=r"^[A-Z0-9]{1,12}$")]
CurrencyCode = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
# A month's savings rate ((income - spending) / income, the design's Sparquote) to 4 places,
# as a string like every figure; signed (a month that spends more than it earns is negative).
SavingsRate = Annotated[
    Decimal,
    Field(max_digits=9, decimal_places=4),
    _STRING_ONLY,
    _string_schema(4, signed=True),
]


# --- Ownership (D157) -----------------------------------------------------------------


class OwnershipShare(Schema):
    owner_id: UUID
    share_numerator: int = Field(gt=0)
    share_denominator: int = Field(gt=0)
    # Why this split, kept with the record (6 Nov 2026: "joint 50/50 because the coins were
    # paid from the joint account"); the household's own words, never in an event payload.
    reason: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _proper(self) -> Self:
        if self.share_numerator > self.share_denominator:
            raise ValueError("a share is at most 1")
        return self

    @property
    def share(self) -> Fraction:
        return Fraction(self.share_numerator, self.share_denominator)


class SetOwnershipBody(Schema):
    """POST /accounts/{id}/ownership: the full current set. Σ = 1 and each owner once are
    checked here; that each owner exists is the service's (ownership.owner_missing)."""

    shares: list[OwnershipShare] = Field(min_length=1)
    effective_from: date | None = None  # None = today, set by the service

    @model_validator(mode="after")
    def _sum_one(self) -> Self:
        owners = [s.owner_id for s in self.shares]
        if len(owners) != len(set(owners)):
            raise ValueError("ownership.sum_not_one: each owner once")
        if sum((s.share for s in self.shares), Fraction(0)) != 1:
            raise ValueError("ownership.sum_not_one: the shares must sum to exactly 1")
        return self


class AccountOwnership(Record):
    """account_ownership row (append-only; a change is a new set under a new
    effective_from, an old row's superseded_by names the row that replaced it)."""

    account_id: UUID
    owner_id: UUID
    share_numerator: int = Field(gt=0)
    share_denominator: int = Field(gt=0)
    reason: str | None = None
    effective_from: date
    superseded_by: UUID | None = None


# --- Assets (D167) --------------------------------------------------------------------


class AssetKind(StrEnum):
    """asset.kind (migration 0025). EUR is an asset of kind cash, so an exchange's EUR
    balance is a position like any other."""

    CASH = "cash"
    ETF = "etf"
    STOCK = "stock"
    CRYPTO = "crypto"


class AssetCreate(Schema):
    kind: AssetKind
    symbol: AssetSymbol | None = None
    isin: Isin | None = None
    name: str = Field(min_length=1, max_length=200)
    currency: CurrencyCode = "EUR"
    coingecko_id: str | None = Field(default=None, min_length=1, max_length=100)
    kraken_pair: str | None = Field(default=None, min_length=1, max_length=20)
    decimals: int = Field(default=8, ge=0, le=10)

    @model_validator(mode="after")
    def _identified(self) -> Self:
        if self.symbol is None and self.isin is None:
            raise ValueError("an asset has a symbol or an ISIN")
        if self.kind in (AssetKind.ETF, AssetKind.STOCK) and self.isin is None:
            raise ValueError("a security is identified by its ISIN")
        return self


class Asset(MutableRecord):
    """An asset as stored (D167; phase 7 D180 amended 15 Nov 2026). AssetCreate stays
    off-chain; a row read back may be a chain asset: its `chain` a registry code, a token's
    `contract_address` (EVM lower-case, a Solana mint as written), its symbol a display label
    (schemas.chain.TokenSymbol's 1 to 32 characters without a control character, or None for
    an unlisted token), its decimals up to 18 (migration 0042), its `priced_as_asset_id` the
    symbol-level asset it is priced as, and its spam flag. The two chain types are written
    out here because schemas.chain imports this module."""

    kind: AssetKind
    symbol: str | None = Field(
        default=None, min_length=1, max_length=32, pattern=r"^[^\x00-\x1f\x7f-\x9f]+$"
    )
    isin: Isin | None = None
    name: str = Field(min_length=1, max_length=200)
    currency: CurrencyCode = "EUR"
    coingecko_id: str | None = Field(default=None, min_length=1, max_length=100)
    kraken_pair: str | None = Field(default=None, min_length=1, max_length=20)
    decimals: int = Field(default=8, ge=0, le=QUANTITY_PLACES)
    chain: str | None = None
    contract_address: str | None = Field(default=None, min_length=20, max_length=128)
    priced_as_asset_id: UUID | None = None
    spam: bool = False


class AssetPatch(Schema):
    """PATCH /assets/{id}: the name and the price-source ids only (D167)."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    # Each id becomes part of a URL the daily fetch calls: CoinGecko's ids are lower case
    # with hyphens ("usd-coin"), Kraken's pairs upper-case letters and digits ("XBTEUR").
    coingecko_id: str | None = Field(default=None, pattern=r"^[a-z0-9-]{1,100}$")
    kraken_pair: str | None = Field(default=None, pattern=r"^[A-Z0-9]{1,20}$")
    # Phase 10 §7.28 (a), D383: a fund's daily price source, an issuer adapter's key or
    # `ls_tc` (Lang & Schwarz); null: the automatic lookup. Only a fund takes it.
    price_source: str | None = Field(default=None, pattern=r"^[a-z_]{1,20}$")


# --- Asset movements (D165, D166, D175) -----------------------------------------------


class MovementKind(StrEnum):
    """asset_movement.kind (migration 0025, §8). Phase 7 widens the CHECK with the chain
    kinds of the design's §2.2."""

    ACQUISITION = "acquisition"
    DISPOSAL = "disposal"
    INTERNAL_TRANSFER_IN = "internal_transfer_in"
    INTERNAL_TRANSFER_OUT = "internal_transfer_out"
    FEE = "fee"
    STAKING_REWARD = "staking_reward"
    CASHBACK_REWARD = "cashback_reward"
    DISTRIBUTION = "distribution"
    CAPITAL_INCOME_TAX = "capital_income_tax"
    UNCATEGORIZED = "uncategorized"
    # Migration 0030 (D178 amended): a typed balance's difference a person booked, with a
    # reason, when the export misses a movement. Never a trade, a transfer or an acquisition;
    # how phase 8's FIFO counts it (a lot of unknown cost, or none) is open (phase 6 Q-O96).
    BALANCE_CORRECTION = "balance_correction"
    # Phase 7 (migration 0041, D183, D187): a token credited with no own action and in the
    # registry or already held (review), a spam token (confirmed, hidden, never priced, never
    # a lot), and the two legs of a liquidity-pool position (phase 8 decides; here they
    # consume nothing, D188 (1)).
    AIRDROP = "airdrop"
    SPAM = "spam"
    LP_DEPOSIT = "lp_deposit"
    LP_WITHDRAWAL = "lp_withdrawal"


class MovementSource(StrEnum):
    """asset_movement.source: where the row was read from."""

    CSV = "csv"  # an exchange export (D166)
    TRADE_CONFIRMATION = "trade_confirmation"  # D165 (2)
    DISTRIBUTION_NOTE = "distribution_note"  # D165 (2)
    REPORT = "report"  # a report's Umsätze list, no confirmation stored (D165 (3))
    USER = "user"  # typed by hand
    # Phase 6 step 4 (migration 0027): an Einbuchung or Ausbuchung, units moved between two
    # own depots that keep their acquisition date (D165 amended).
    SECURITIES_TRANSFER = "securities_transfer"
    # Phase 7 (migration 0041, D182): read from a chain by a wallet sync.
    CHAIN = "chain"
    # D292 (migration 0052): a security_purchase or security_sale line of a depot's cash
    # statement, its ISIN and units printed on the line; names the line and the statement.
    DEPOT_STATEMENT = "depot_statement"


class MovementStatus(StrEnum):
    """asset_movement.status: only proposed -> confirmed moves (the trigger of 0025); a
    correction is a new row and the old one's superseded_by."""

    PROPOSED = "proposed"
    CONFIRMED = "confirmed"


class AssetMovementDraft(Schema):
    """One movement as a reader, the CSV import or the user proposes it (D175: the
    withdrawal's network, transaction hash and fee in the asset's units kept for phase 7)."""

    account_id: UUID
    asset_id: UUID
    kind: MovementKind
    quantity: Quantity  # signed on the account: in positive, out negative
    eur_amount: Money | None = None  # the EUR leg, signed like the account's cash
    fee_eur: NonNegativeMoney | None = None
    fee_quantity: NonNegativeQuantity | None = None
    tax_withheld_eur: NonNegativeMoney | None = None  # a distribution's taxes (phase 8)
    occurred_at: datetime
    external_ref: str | None = Field(default=None, min_length=1, max_length=200)
    network: str | None = Field(default=None, min_length=1, max_length=50)
    tx_hash: str | None = Field(default=None, min_length=1, max_length=200)
    source: MovementSource
    document_id: UUID | None = None
    transaction_id: UUID | None = None  # the cash leg on the depot's own statement
    # A balance_correction's reason, written by the person (0030); never sent to a model.
    note: str | None = Field(default=None, min_length=1, max_length=500)
    # Phase 7 (0041, D182 (2)): a chain movement's own address and its index in the
    # transaction (Bitcoin: the vout or vin, or `net`; EVM: the log index, `internal:<trace>`
    # or `fee`; Solana: the instruction index or `fee`).
    address_id: UUID | None = None
    index: str | None = Field(default=None, min_length=1, max_length=64)

    @model_validator(mode="after")
    def _sourced(self) -> Self:
        documented = {
            MovementSource.TRADE_CONFIRMATION,
            MovementSource.DISTRIBUTION_NOTE,
            MovementSource.REPORT,
            MovementSource.SECURITIES_TRANSFER,
            MovementSource.DEPOT_STATEMENT,
        }
        if self.source in documented and self.document_id is None:
            raise ValueError(f"a movement read from a {self.source} names its document")
        if self.source is MovementSource.CHAIN and (self.address_id is None or self.index is None):
            raise ValueError("a movement read from a chain names its address and index")
        if self.source is MovementSource.DEPOT_STATEMENT and self.transaction_id is None:
            raise ValueError("a movement read from a depot statement names its cash line")
        if self.kind in _CHAIN_KINDS and self.source not in (
            MovementSource.CHAIN,
            MovementSource.USER,
        ):
            raise ValueError(f"a {self.kind} movement comes from a chain or a person")
        return self


# Phase 7 (0041): kinds only a chain sync or a person's answer writes (the CHECK
# asset_movement_chain_kind_check).
_CHAIN_KINDS = frozenset(
    {MovementKind.AIRDROP, MovementKind.SPAM, MovementKind.LP_DEPOSIT, MovementKind.LP_WITHDRAWAL}
)


class AssetMovement(AssetMovementDraft, Record):
    movement_hash: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    status: MovementStatus
    superseded_by: UUID | None = None
    group_id: UUID | None = None  # phase 7 (0041, D183 (1)): the chain transaction's group


class MovementLine(Schema):
    """The exchange CSV parser's output, format-independent (the StatementLine analogue,
    D166). One row per trade is assumed (Q-O59); step 5 settles it on the real export."""

    occurred_at: datetime
    type: str = Field(min_length=1)  # the export's own type text (Buy, Sell, Deposit, ...)
    asset: AssetSymbol
    quantity: Quantity
    eur_amount: Money | None = None
    fee_eur: NonNegativeMoney | None = None
    fee_quantity: NonNegativeQuantity | None = None
    external_ref: str | None = Field(default=None, min_length=1)  # the Transaction ID
    network: str | None = None
    tx_hash: str | None = None
    raw: dict[str, JsonValue] = Field(default_factory=dict)


class BinanceRow(Schema):
    """One row of Binance's „Transaction History“ (D178 (1)). The User ID and the Account
    column are not read; the User ID has no field here, so it reaches nothing (D178 (2))."""

    occurred_at: datetime
    operation: str = Field(min_length=1)
    coin: AssetSymbol
    change: Quantity  # signed as Binance writes it
    remark: str | None = None


class KrakenRow(Schema):
    """One row of Kraken's ledgers export (D178 amended (5)): its ledger id (txid), the
    reference that ties a trade's two rows (refid), the type, the asset, the amount as Kraken
    writes it (signed, before the fee), the fee with the asset it was paid in (the row's own
    when the export names none), and optionally the running balance and wallet label."""

    occurred_at: datetime
    txid: str = Field(min_length=1, max_length=100)
    refid: str = Field(min_length=1, max_length=100)
    type: str = Field(min_length=1, max_length=50)
    asset: AssetSymbol
    amount: Quantity
    fee: NonNegativeQuantity
    fee_asset: AssetSymbol
    balance: Quantity | None = None
    wallet: str | None = None


class WithdrawalRecord(Schema):
    """One row of Binance's „Withdraw History“ (D178 (3)). The Address has no field here: it is
    dropped by the parser and never stored (D178 (2))."""

    occurred_at: datetime
    coin: AssetSymbol
    network: str = Field(min_length=1, max_length=50)
    amount: NonNegativeQuantity  # what reached the destination
    fee: NonNegativeQuantity
    tx_hash: str = Field(min_length=1, max_length=200)
    status: str


class ExchangeMovement(Schema):
    """rules.exchange's answer for one movement of an export (D166, D178): what the import
    stores, before the asset ids are resolved. movement_hash is the dedup key (the row's
    position among identical rows already folded in); question: the card's question code."""

    occurred_at: datetime
    asset: AssetSymbol
    kind: MovementKind
    status: MovementStatus
    quantity: Quantity
    eur_amount: Money | None = None
    fee_eur: NonNegativeMoney | None = None
    fee_quantity: NonNegativeQuantity | None = None
    external_ref: str | None = Field(default=None, min_length=1, max_length=200)
    network: str | None = Field(default=None, min_length=1, max_length=50)
    tx_hash: str | None = Field(default=None, min_length=1, max_length=200)
    question: str | None = None
    movement_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    position: int = Field(default=0, ge=0)  # among identical rows (D22's fallback)


class AssetCheck(Schema):
    """rules.exchange.reconcile's answer for one typed asset (D166)."""

    asset: AssetSymbol
    held: Quantity
    typed: NonNegativeQuantity
    reconciled: bool
    difference_units: Quantity  # typed - held; non-zero on a EUR within the rounding bound


class MovementImportFormat(StrEnum):
    """movement_import.format (migration 0025; binance_csv since 0028; chain_sync since
    0041, one wallet sync's stored original, D182 (3); kraken_csv since 0059)."""

    BISON_CSV = "bison_csv"
    BINANCE_CSV = "binance_csv"
    CHAIN_SYNC = "chain_sync"
    KRAKEN_CSV = "kraken_csv"


class MovementImport(MutableRecord):
    """movement_import row: the statement_import of an exchange export (D166). status reuses
    ImportStatus's four values (imported = waiting for the typed balances)."""

    account_id: UUID
    document_id: UUID
    format: MovementImportFormat
    rows_total: int = Field(ge=0)
    rows_new: int = Field(ge=0)
    rows_skipped: int = Field(ge=0)
    first_at: datetime | None = None
    last_at: datetime | None = None
    status: ImportStatus
    error_code: str | None = None


class HoldingBalance(Schema):
    asset_id: UUID
    units: NonNegativeQuantity


class DeclareHoldingsBody(Schema):
    """POST /movement-imports/{id}/holdings: the balance per asset the exchange shows, typed
    once per import (the pending_balance precedent of D21)."""

    balances: list[HoldingBalance] = Field(min_length=1)

    @model_validator(mode="after")
    def _once(self) -> Self:
        ids = [b.asset_id for b in self.balances]
        if len(ids) != len(set(ids)):
            raise ValueError("each asset once")
        return self


class HoldingSource(StrEnum):
    """holding_statement.source."""

    REPORT = "report"  # a depot_report (D165 (3))
    USER = "user"  # typed for an exchange import (D166)
    EXPORT = "export"  # closing balances read from an exchange export (e.g. Kraken ledgers)


class HoldingStatement(Record):
    """holding_statement row (append-only): what a report or the user declares one account
    held of one asset on as_of, and whether Σ movements agreed."""

    account_id: UUID
    asset_id: UUID
    as_of: date
    declared_units: NonNegativeQuantity
    declared_value_eur: NonNegativeMoney | None = None
    source: HoldingSource
    document_id: UUID | None = None
    import_id: UUID | None = None
    reconciled: bool | None = None  # None until checked
    difference_units: Quantity | None = None


# --- The exchange account's page and answers (step 5a, D166 amended, D178) ---------------


class ImportBalance(Schema):
    """One asset of an exchange import: what the movements to its last row add up to (held)
    and, once typed, what the exchange showed and whether they agree."""

    asset_id: UUID
    symbol: str
    held: Quantity
    typed: NonNegativeQuantity | None = None
    reconciled: bool | None = None
    difference_units: Quantity | None = None  # typed - held


class ExchangeImport(MovementImport):
    """An import on the exchange account's page, with its balances per asset."""

    balances: list[ImportBalance] = Field(default_factory=list)


class ExchangeUpload(Schema):
    """POST /accounts/{id}/movement-imports. A transaction export gives its import (the same
    file again returns the stored one); Binance's withdrawal history gives no import, only
    how many withdrawals it completed and how many still have no network and hash."""

    movement_import: MovementImport | None = None
    withdrawals_completed: int = Field(default=0, ge=0)
    withdrawals_open: int = Field(default=0, ge=0)
    # Why a withdrawal history left withdrawals open: exchange.withdrawal_history_no_match,
    # the code the overview's `todos` then shows; None when nothing stays open.
    withdrawals_reason: str | None = None


class ExchangePosition(Schema):
    """Σ current movements of one asset on the exchange account (EUR with the trades' EUR
    legs, D178 (6)), and its last typed balance."""

    asset_id: UUID
    symbol: str
    name: str
    units: Quantity
    typed_units: NonNegativeQuantity | None = None
    typed_as_of: date | None = None
    reconciled: bool | None = None
    # typed - held at the typing; non-zero on a reconciled EUR within the rounding bound
    difference_units: Quantity | None = None


class LearnedExchangeAddress(Schema):
    """D261: what a person's link taught about the exchange, as its page lists it with
    „Vergessen“: a deposit address on a chain (masked, never in clear, D179), or an own wallet
    address its withdrawals arrive on (`wallet_label` names the wallet)."""

    id: UUID
    kind: Literal["deposit_address", "withdrawal_pair"]
    chain: str
    address_masked: str
    wallet_label: str | None = None
    created_at: datetime


class ExchangeOverview(Schema):
    """GET /accounts/{id}/exchange: the exchange account's page. `withdrawals_open` counts
    the crypto withdrawals without network and hash; on Binance they are the to-do
    „Auszahlungsverlauf hochladen“ (D178 (4)), named by `todos`. `learned` the live deposit
    addresses and withdrawal pairs (D261), oldest first."""

    account_id: UUID
    provider: str
    positions: list[ExchangePosition] = Field(default_factory=list)
    imports: list[ExchangeImport] = Field(default_factory=list)
    withdrawals_open: int = Field(default=0, ge=0)
    movements_to_answer: int = Field(default=0, ge=0)
    todos: list[str] = Field(default_factory=list)  # error codes, e.g. the history missing
    learned: list[LearnedExchangeAddress] = Field(default_factory=list)
    # Phase 10 §7.13 (a), D313: the account's one state from its positions
    # (rules.exchange.overall), read by the Konten row and the account page alike.
    reconciled: bool | None = None


class ExchangeMovementRow(AssetMovement):
    """GET /accounts/{id}/movements: a current movement with its asset's symbol and, while it
    waits, its question (an error code) and the kinds a person may answer."""

    symbol: str
    question: str | None = None
    answers: list[MovementKind] = Field(default_factory=list)
    # D261 (review fixes 16 Nov 2026): the current link the app wrote from a learned deposit
    # address or withdrawal pair, which „Verknüpfung lösen“ (POST /transfers/{id}/release) ends
    learned_link_id: UUID | None = None
    # Phase 10 §7.43 (a), D600, D603: who confirmed a movement after its last proposal (a
    # person; the app: an entry under a cent booked by code, §7.42 (c), or a link the matcher
    # wrote under a job, which holds the movement); None when it was never asked or still is.
    # `undoable`: „Antwort zurücknehmen“ applies (an answer no current transfer link holds).
    answered_by: Literal["person", "app"] | None = None
    undoable: bool = False
    # D606 amended (§7.43 review): an answer a current transfer link holds (services.transfers
    # ._current_links), so it cannot be taken back until the link is gone; the row says so in
    # one quiet line, pointing to „Verknüpfung lösen“ where `learned_link_id` offers it.
    linked: bool = False
    # Phase 10 §7.46 (4), D631: for a `linked` movement, whether „Verknüpfung lösen“ can end its
    # link here (learned_link_id set: a link code wrote from a learned row, a balance rise or an
    # own-wallet pick), and the account of the link's other side, named in „Verknüpft mit … –
    # diese Antwort steht fest“ with a link to it when the link is fixed.
    link_releasable: bool = False
    linked_account_id: UUID | None = None
    linked_account_name: str | None = None


# D261: what a ticked box „Adresse als Einzahlungsadresse von <Börse> merken“ or
# „Abhebungen von <Börse> an diese Adresse künftig automatisch verknüpfen“ on a person's pick
# of two legs did. learned: a row was stored; already: it was learned before; no_counterparty:
# the send names no single external address (a Bitcoin spend paying several outputs);
# own_address: the address is an own wallet address; balance_only: BNB Smart Chain, whose
# sends are not read. Only `learned` stores anything; the link stands either way.
LearnOutcome = Literal["learned", "already", "no_counterparty", "own_address", "balance_only"]


class AnswerMovementBody(Schema):
    """POST /movements/{id}/answer: what the movement really was. The movement is replaced
    by a confirmed row of that kind (the old one kept, superseded_by)."""

    kind: MovementKind


class MovementAnswered(Schema):
    """POST /movements/{id}/answer: the movement that now stands for the answered one."""

    movement_id: UUID


class WithdrawalsConfirmed(Schema):
    """POST /movement-imports/{id}/withdrawals/confirm: „Alle Auszahlungen gingen an eigene
    Wallets“ (D178 (4)); how many proposed withdrawals of the import it confirmed."""

    confirmed: int = Field(ge=0)


class BalanceCorrectionBody(Schema):
    """POST /movement-imports/{id}/corrections: „Differenz als Korrektur buchen“ (D178
    amended, 0030). The coin whose typed balance differs, and why, in the person's words
    (stored on the movement, never sent to a model). The person types no amount: code books
    the typed balance's difference."""

    asset_id: UUID
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]


# --- Transfers (D162) -----------------------------------------------------------------


class TransferLinkKind(StrEnum):
    """transfer_link.kind (migration 0025; chain, bridge and wrap since 0041, phase 7 D184).
    A link by hand (TransferLinkCreate) of two EUR legs takes the kind rules.matching
    .transfer_link_kind gives the two accounts; of two coin legs (phase 7 step 5,
    services.chain.transfers) the kind rules.chain.match_transfer reads from the legs."""

    BANK = "bank"
    EXCHANGE_EUR = "exchange_eur"
    DEPOT_CASH = "depot_cash"
    CHAIN = "chain"  # same chain, same asset, linked by hash or amount and window (D184 (1))
    BRIDGE = "bridge"  # two chains, the registry's bridge_pairs (D184 (2))
    WRAP = "wrap"  # one chain, the registry's wraps pairs (D184 (3))


class TransferMatchedBy(StrEnum):
    MATCHER = "matcher"
    USER = "user"


class DepositIbanOutcome(StrEnum):
    """D162 amended 15 Nov 2026, review: what the first link by hand of a deposit an exchange
    credited short (or, D162 amended (8), a person's confirmation, with the panel's box ticked,
    of a bank line paired with an exchange's deposit) does with the bank line's counterparty
    IBAN, recorded on its
    transfer.linked. learned: it became the exchange's deposit IBAN. shared_iban: not learned,
    the IBAN carries other payees too (rules.matching.shared_iban). own_account: not learned,
    another own account holds it."""

    LEARNED = "learned"
    SHARED_IBAN = "shared_iban"
    OWN_ACCOUNT = "own_account"


class TransferIbanOutcome(StrEnum):
    """Phase 10 §7.42 (D590–D592): what the transfer panel's tick „Künftig solche Überträge
    automatisch verknüpfen“ does with the counterparty IBAN of the pair's bank line for the
    other leg's account (services.transfers._Ticks, accounts.transfer_iban_outcome).
    learned: the IBAN becomes that account's (offered; on POST /transfers, it was learned).
    Every other value greys the tick out with its reason: unnamed (neither leg is a bank line
    naming an IBAN), not_private (the line is the rental account's), known (the other account
    holds this IBAN already), holds_other (it holds another one, never overwritten),
    own_account (another own account holds it), shared (other payees use it too),
    statement_other (§7.45, D625: the other account is a depot whose imported statements print
    another one; learning it would make the import refuse them). No value and no field name of
    a card holds the word „IBAN“: a card never names one (tests/api)."""

    LEARNED = "learned"
    NO_IBAN = "unnamed"
    NOT_PRIVATE = "not_private"
    KNOWN = "known"
    HAS_IBAN = "holds_other"
    OWN_ACCOUNT = "own_account"
    SHARED_IBAN = "shared"
    PAYEE = "payee"  # D592 amended: a learned rule or a confirmed non-transfer line names it
    STATEMENT_OTHER = "statement_other"  # D625: a depot's own statements print another one


class TransferCandidate(Schema):
    out_leg: TransferLeg
    in_leg: TransferLeg
    kind: TransferLinkKind
    # D162 amended 15 Nov 2026: what an exchange kept of a bank deposit without recording a fee
    # (rules.matching.deposit_gap); the bank line is then booked as two parts on linking.
    deposit_fee: Money | None = None

    @model_validator(mode="after")
    def _directions(self) -> Self:
        if self.out_leg.amount >= 0 or self.in_leg.amount <= 0:
            raise ValueError("out_leg is negative, in_leg positive")
        if self.out_leg.account_id == self.in_leg.account_id:
            raise ValueError("a transfer links two different accounts")
        return self


class TransferMatch(Schema):
    """rules.matching.match_transfer's answer for one leg (D162; fixture transfers.yaml).
    category: the transfer code the leg is booked as (by an own IBAN, or the depot or exchange
    leg's own type), None when it is no transfer by either; link: the one counterpart, written
    by the matcher; proposed_link: a leg without an own IBAN that fits one exchange or depot
    EUR movement exactly, for review only, or (D162 amended 15 Nov 2026) a deposit an exchange
    credited up to 2 € short without a fee row, untied by the exchange's deposit IBAN (its
    deposit_fee set); card: transfer.ambiguous (candidates listed) or, past the window,
    transfer.unmatched_leg."""

    category: AllocationCategory | None = None
    confidence: Confidence | None = None
    link: TransferCandidate | None = None
    proposed_link: TransferCandidate | None = None
    card: str | None = None
    candidates: list[UUID] = Field(default_factory=list)


class TransferLinkCreate(Schema):
    """POST /transfers (a link by hand): exactly one out and one in leg."""

    kind: TransferLinkKind
    out_transaction_id: UUID | None = None
    out_movement_id: UUID | None = None
    in_transaction_id: UUID | None = None
    in_movement_id: UUID | None = None

    @model_validator(mode="after")
    def _one_each(self) -> Self:
        if (self.out_transaction_id is None) == (self.out_movement_id is None):
            raise ValueError("exactly one of out_transaction_id, out_movement_id")
        if (self.in_transaction_id is None) == (self.in_movement_id is None):
            raise ValueError("exactly one of in_transaction_id, in_movement_id")
        return self


class TransferLinkRequest(TransferLinkCreate):
    """POST /transfers' body. rebook (D176 (4), review of step 2b): a leg booked as something
    other than a transfer (typically a card bill answered hh_credit_card before the card
    account existed) is first re-booked as internal_transfer_out or _in by the person's answer
    (method user: the click is the confirmation), then the two are linked. Allowed only for a
    bank line tied to the other leg by an own IBAN (one leg names the other's account IBAN or
    the card's confirmed payment IBAN); otherwise transfer.legs_invalid."""

    rebook: bool = False
    # Phase 10 §7.42 (D590): the tick „Künftig solche Überträge automatisch verknüpfen“. The
    # IBAN is read from the stored bank line, never from the request; ignored for coin legs.
    remember_iban: bool = False
    # D261 (2), (3), two coin legs only: a wallet send linked to an exchange's deposit teaches
    # the exchange's deposit address on that chain; an exchange's withdrawal linked to a
    # receipt on an own address teaches the pair (exchange, address). Ignored otherwise.
    remember_deposit_address: bool = False
    remember_withdrawal_pair: bool = False


class TransferLink(TransferLinkCreate, Record):
    matched_by: TransferMatchedBy
    superseded_by: UUID | None = None
    # D261: what a remember box of POST /transfers did (None: none ticked, or not applicable).
    learned: LearnOutcome | None = None
    # Phase 10 §7.42 (D590): what the IBAN tick did (None: not ticked, or a coin link).
    iban_learned: TransferIbanOutcome | None = None


class TransferLegView(Schema):
    """One leg as the screens show it: its account by label, never an IBAN."""

    source: TransferLegSource
    id: UUID
    account_id: UUID
    account_label: str
    booked_on: date
    # None only on a coin leg (phase 7 step 5: a chain or exchange coin movement has no EUR
    # amount, and the screens never show an invented 0 €, D188); quantity and asset_symbol
    # then say what moved.
    amount: Money | None
    counterparty_name: str | None = None
    account_kind: AccountKind | None = None
    # The line's one live category (None for a split or an unbooked line) and whether it is a
    # transfer category. A candidate of GET /transfers/open with rebook_on_link is booked
    # otherwise but tied to the waiting leg by an own IBAN, so its card's button re-books it as
    # a transfer before linking (TransferLinkRequest.rebook, D176 (4)).
    booked_category: AllocationCategory | None = None
    booked_as_transfer: bool = False
    rebook_on_link: bool = False
    # D162 amended 15 Nov 2026: a bank deposit the exchange credited short without recording
    # a fee; linking books the gap as bank_fees, and deposit_fee_text says so in German. D162
    # amended (8): on an exact exchange deposit whose bank line a person confirmed as a
    # transfer out, deposit_fee_text (deposit_fee null) says the link learns the line's IBAN.
    deposit_fee: Money | None = None
    deposit_fee_text: str | None = None
    # Phase 7 step 5 (D184): a coin leg's signed quantity, its symbol (a token without a
    # registry symbol shows its name), the chain (None for an exchange row), and on a candidate
    # of GET /transfers/open the kind a link to it takes (chain, bridge or wrap), which POST
    # /transfers must name. Never an address or a transaction hash (D179).
    quantity: Quantity | None = None
    asset_symbol: str | None = None
    chain: str | None = None
    link_kind: TransferLinkKind | None = None
    # Phase 10 §7.42 (D591): on a EUR candidate of GET /transfers/open, what the tick „Künftig
    # solche Überträge automatisch verknüpfen“ would do for this pair (learned: offered; any
    # other value greys it out with its reason). None on a coin leg, on the waiting leg itself
    # and where D162 amended (8)'s own text says what the link does with the IBAN.
    link_tick: TransferIbanOutcome | None = None


class TransferLinkView(Schema):
    """GET /transfers?month=: a current link with both legs."""

    id: UUID
    kind: TransferLinkKind
    matched_by: TransferMatchedBy
    created_at: datetime
    out_leg: TransferLegView
    in_leg: TransferLegView


class OpenTransferCode(StrEnum):
    """GET /transfers/open: why a leg waits for a person (D162). proposed: a counterpart
    fits but no link was written (a leg without an own IBAN, or one booked before the
    other)."""

    AMBIGUOUS = "transfer.ambiguous"
    UNMATCHED_LEG = "transfer.unmatched_leg"
    PROPOSED = "transfer.proposed"
    # Phase 7 step 5 review (D184 (1)(a)): a coin leg whose transaction pays an own leg of
    # other units (part of the coins went elsewhere, or one send paid several own receipts).
    # The candidates are shown, never offered as a pick: no link of them is right.
    PARTIAL = "transfer.partial"


class OwnWalletChoice(Schema):
    """D181 (c) amended 16 Nov 2026: an own address on a balance-only chain (BNB Smart Chain)
    an exchange's withdrawal may be booked to by hand, „An eigene Wallet: <Wallet> (<Chain>)“.
    The masked address only (D179)."""

    address_id: UUID
    account_id: UUID
    account_label: str
    chain: str
    address_masked: str


class OpenTransfer(Schema):
    """One leg waiting for its counterpart, with the legs it may be linked to.

    own_wallets (D181 (c) amended 16 Nov 2026): on a transfer.unmatched_leg card of an
    exchange's withdrawal to a balance-only chain that no hash can prove (none in the export,
    or the node did not know it a day later), the own addresses on that chain it may be
    booked to (POST /transfers/own-wallet-deposit). paired_address_id: the one address the
    exchange's withdrawals are learned to arrive on; the app links them itself once the
    address's last read balance covers them, so this one waits because it does not yet.
    paired_addresses: how many own addresses on that chain the exchange's withdrawals are
    learned to arrive on; above one the app cannot tell which this one paid, so it links none
    by itself and the person picks (review of 16 Nov 2026).

    history_todo: on an unmatched withdrawal of an exchange whose withdrawals its withdrawal
    history completes (Binance), the exchange page's to-do (exchange.withdrawal_history_missing
    or exchange.withdrawal_history_no_match, D178 (4)): its transaction export lists the gross
    amount with no fee, network or hash, so nothing is offered until the history completed it
    (review of 16 Nov 2026)."""

    code: OpenTransferCode
    leg: TransferLegView
    candidates: list[TransferLegView]
    window_end: date
    own_wallets: list[OwnWalletChoice] = Field(default_factory=list)
    paired_address_id: UUID | None = None
    paired_addresses: int = 0
    history_todo: str | None = None


class OwnWalletDepositCreate(Schema):
    """POST /transfers/own-wallet-deposit (D181 (c) amended 16 Nov 2026): book an exchange's
    withdrawal to an own address on a balance-only chain. The app writes the deposit (the
    withdrawal less its fee, on its date), links it (matched_by user) and confirms both legs;
    remember_withdrawal_pair (ticked by default) learns the pair (exchange, address), so the
    next such withdrawals are linked by code while the address's balance covers them."""

    withdrawal_movement_id: UUID
    address_id: UUID
    remember_withdrawal_pair: bool = True


class OpenReturn(Schema):
    """D162 amended (7), 15 Nov 2026: a credit on a private account that returns an earlier
    debit of the same account (rules.household.returns), with the debits it may return: one
    when the rule found one, several when it cannot tell which (never guessed). Booked by
    POST /returns (ReturnedPaymentCreate)."""

    leg: TransferLegView  # the returning credit
    candidates: list[TransferLegView]  # the debits it may return, in booking order


class ReturnedPaymentCreate(Schema):
    """POST /returns' body (D162 amended (7)): the debit that left and the credit that brought
    it back, both bank lines of one private account. Both are booked as transfer parts by the
    person's answer and linked to each other (a transfer_link on one account), so together they
    count as nothing."""

    out_transaction_id: UUID
    in_transaction_id: UUID


class TransferUnlinkBody(Schema):
    """POST /transfers/{id}/unlink: the link that replaces the wrong one (append-only, D162:
    the old row names the new one in superseded_by)."""

    replacement: TransferLinkCreate


# --- Prices (D167, D174) --------------------------------------------------------------


class PriceSourceKind(StrEnum):
    """price.source (migration 0025). Named ...Kind because §11's PriceSource is the fetcher
    protocol below. The precedence among one day's rows is rules.valuation's data."""

    TRADE = "trade"
    STATEMENT = "statement"
    ISSUER_NAV = "issuer_nav"
    COINGECKO_DAILY = "coingecko_daily"
    KRAKEN_DAILY = "kraken_daily"
    ECB_FX = "ecb_fx"
    USER = "user"
    # Phase 6 D264 (migration 0049): an exchange's daily price in euros (Lang & Schwarz),
    # for a fund whose issuer publishes no usable daily NAV; never a NAV.
    EXCHANGE_CLOSE = "exchange_close"
    # Phase 10 D291 (migration 0053): a coin's current price read on demand („Jetzt
    # aktualisieren“), several a day; read for today only (rules.valuation.price_on).
    SPOT = "spot"


class PriceDraft(Schema):
    asset_id: UUID
    on: date
    price_eur: PriceEur
    source: PriceSourceKind
    document_id: UUID | None = None
    raw: dict[str, JsonValue] = Field(default_factory=dict)  # the native figure and currency


class Price(PriceDraft, Record):
    fetched_at: datetime


class PricePoint(Schema):
    asset_id: UUID
    on: date
    price_eur: PriceEur
    source: PriceSourceKind
    fetched_at: datetime


class NavPoint(Schema):
    """One day of an issuer's published NAV (D174), in the fund's NAV currency."""

    on: date
    nav: PriceEur  # positive, 8 places; the currency is `currency`, not always EUR
    currency: CurrencyCode


class PriceSource(Protocol):
    """services/prices/: ecb_fx, coingecko_daily, kraken_daily, issuer_nav (D167 (3))."""

    def daily(self, asset: Asset, start: date, end: date) -> list[PriceDraft]: ...


class IssuerNavAdapter(Protocol):
    """services/prices/issuer_nav/: one adapter per issuer, keyed through the asset registry
    (rules/household/assets.yaml: ISIN -> issuer, fund_ref, nav_currency; D174 (2))."""

    issuer: str

    def fetch(self, fund_ref: str) -> list[NavPoint]: ...


# --- Valuations and net worth (D167) --------------------------------------------------


class Position(Schema):
    account_id: UUID
    asset_id: UUID
    units: Quantity
    reconciled_through: date | None = None


class Valuation(Schema):
    position: Position
    on: date
    price: PricePoint | None = None
    value_eur: Money | None = None
    stale: bool = False
    not_valued_reason: str | None = None  # valuation.not_valued, price.no_source

    @model_validator(mode="after")
    def _valued(self) -> Self:
        if (self.value_eur is None) == (self.not_valued_reason is None):
            raise ValueError("a valuation has a value or a reason it has none")
        return self


class NetWorthClass(StrEnum):
    """Mockup 07's bar (D167 (4))."""

    BANK = "bank"
    DEPOT = "depot"
    CRYPTO = "crypto"
    PROPERTY = "property"
    LIABILITIES = "liabilities"


class ValuationSnapshot(Record):
    """valuation_snapshot row (immutable): one per run of exactly one of an account (asset_id
    None: its balance; else a position on it), a property (its estimate) or a loan (its
    balance by the schedule, negative); migration 0040, D167 (5) amended."""

    account_id: UUID | None = None
    asset_id: UUID | None = None
    as_of: date
    units: Quantity | None = None
    price_eur: PriceEur | None = None
    price_source: PriceSourceKind | None = None
    value_eur: Money
    net_worth_run_id: UUID
    property_id: UUID | None = None
    loan_id: UUID | None = None


# --- The household taxonomy (D159) -----------------------------------------------------


class HouseholdGroup(StrEnum):
    """The group a household code is shown under (mockup 10's spending groups and the
    others; rules/household/taxonomy.py)."""

    INCOME = "income"
    HOUSING = "housing"
    GROCERIES = "groceries"
    FAMILY_CHILD = "family_child"
    MOBILITY = "mobility"
    INSURANCE = "insurance"
    LEISURE_TRAVEL = "leisure_travel"
    HEALTH = "health"
    OTHER = "other"
    TAX = "tax"
    MOVEMENTS = "movements"
    DEPOT = "depot"
    # D159 amended 13 Nov 2026 (migration 0029): one group per new code, as mockup 10's
    # groups are one per spending code.
    PERSONAL_CARE = "personal_care"
    CLOTHING = "clothing"
    DINING = "dining"
    HOME = "home"
    ELECTRONICS = "electronics"
    ONLINE_SHOPPING = "online_shopping"
    FEES = "fees"
    GIFTS = "gifts"
    FAMILY_TRANSFERS = "family_transfers"
    TELECOM = "telecom"
    WORK_EDUCATION = "work_education"
    SPORT = "sport"
    TRAVEL = "travel"
    INVESTMENT = "investment"
    REFUND = "refund"
    # Phase 10 §7.55 1, D658 (13 Dec 2026): „Abos & Verträge“ (`subscriptions`) is no group any
    # more; its codes sit in two Wünsche groups („Mitgliedschaften & Vereine“ in Freizeit).
    MEDIA = "media"  # „Medien & Unterhaltung“
    DIGITAL = "digital"  # „Software & Digitales“
    # Phase 10 §7.60, D671 (14 Dec 2026): Drogerie leaves Lebensmittel for a group of its own
    # (Luis: a drugstore payment mixes cleaning products, toilet paper and cosmetics).
    DRUGSTORE = "drugstore"  # „Drogerie“


class Relevance(StrEnum):
    INCOME = "income"
    SPENDING = "spending"
    TRANSFER = "transfer"
    TAX = "tax"
    # Phase 4b D397 (7 Dec 2026): money that passes through the household, neither income nor
    # spending nor a move between own accounts (a business trip and its payback).
    PASS_THROUGH = "pass_through"


class ProposedInput(StrEnum):
    """The input a tax-relevant household line proposes (D159, D161), through the existing
    commands, confirmed by the user."""

    RETURN_SPECIAL_EXPENSE = "return_input:" + ReturnInputKind.SPECIAL_EXPENSE.value
    RETURN_HOUSEHOLD_SERVICES = "return_input:" + ReturnInputKind.HOUSEHOLD_SERVICES.value
    RETURN_CHILDCARE_COST = "return_input:" + ReturnInputKind.CHILDCARE_COST.value
    # D159 amended (8) 15 Nov 2026: hh_wage_replacement's yearly Lohnersatzleistung
    RETURN_REPLACEMENT_INCOME = "return_input:" + ReturnInputKind.REPLACEMENT_INCOME.value
    # Phase 4b D397 (7 Dec 2026): hh_business_travel's trips
    RETURN_BUSINESS_TRIP = "return_input:" + ReturnInputKind.BUSINESS_TRIP.value
    TAX_PRIVATE_COST = "tax_input:private_cost"


class BudgetClass(StrEnum):
    """Phase 10 D272: where a spending euro sits in the Budget, Notwendiges or Wünsche."""

    NEED = "need"
    WANT = "want"


class HouseholdCode(Schema):
    """One row of rules/household/taxonomy.py's table."""

    category: AllocationCategory
    group: HouseholdGroup
    relevance: Relevance
    proposes: ProposedInput | None = None
    # Phase 9 D236: one-off spending (hh_car_purchase), out of the regular spending.
    one_off: bool = False
    # Phase 10 D272: every spending or tax code's default class (Q-O176), None elsewhere.
    budget_class: BudgetClass | None = None


class HouseholdCashflow(Schema):
    """GET /household/cashflow?month= (the Haushalt screen): confirmed allocations only."""

    month: Annotated[str, Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]
    income: Money
    spending_by_group: dict[HouseholdGroup, Money]
    saved: Money  # links whose in-leg is a savings, depot or exchange account (D162)
    surplus: Money
    savings_rate: SavingsRate | None = None  # surplus / income; None without income
    # Step 2: the income box's rows, and the month's private lines no confirmed answer
    # explains yet (the „Ohne Kategorie“ card, linked to Zu prüfen).
    income_by_category: dict[AllocationCategory, Money] = Field(default_factory=dict)
    open_lines: int = Field(default=0, ge=0)
    # D159 amended 14 Nov 2026 (migration 0032): each spending group's figure by its codes
    # (subcategories and the group's fallback), keyed by the group, so a group row can list
    # them; bank_fees and uncategorized under their own codes in „Sonstiges“ as in
    # spending_by_group. A group of spending_by_group is here exactly when it is there.
    spending_by_category: dict[HouseholdGroup, dict[AllocationCategory, Money]] = Field(
        default_factory=dict
    )
    # D159 amended (6) 15 Nov 2026 (migration 0036): the part of `saved` booked in the
    # Geldanlage group (its four subcategories and the fallback hh_investment), by code and
    # signed as `saved` (a payout back lowers it), codes that net to zero left out, so the
    # „Gespart, nicht ausgegeben“ figure opens to its subcategories; the transfer links' part
    # of `saved` is not here.
    invested_by_category: dict[AllocationCategory, Money] = Field(default_factory=dict)


# --- The Anlagen ETF tab (phase 6 step 4, §13, mockup 09b) ------------------------------


class DepotPosition(Schema):
    """One fund on one depot account. `units` are the confirmed movements to today; the
    report figures are those of the latest report that lists it; a fund the account's latest
    report does not list is 0 on that report (0 by omission), with no value and no price.
    `value_eur` is that report's stated value, shown only while the report reconciles
    against today's movements and nothing moved since (D165 (3): no valuation past the last
    reconciled date; computed prices and NAVs come with steps 5 and 6). `cost_eur` is the
    plain Σ of the purchases' amounts while the fund was only bought on this account (§13:
    right for ETFs bought and never sold; lots are phase 7), and `gain_eur` value − cost when
    both are shown.

    Phase 10 §7.14 (mockup 33g frames 8, 8b), read only: `units_since_report` is the net units
    of the confirmed movements after the report's day („Gekauft seit“), and `expected_units`
    the report's units plus those („Soll heute“); both None without a report."""

    asset_id: UUID
    isin: str | None = None
    name: str
    units: Quantity
    report_on: date | None = None
    report_units: NonNegativeQuantity | None = None
    units_since_report: Quantity | None = None
    expected_units: Quantity | None = None
    report_value_eur: Money | None = None
    report_price_eur: PriceEur | None = None
    reconciled: bool | None = None
    moved_since_report: bool = False
    value_eur: Money | None = None
    cost_eur: Money | None = None
    gain_eur: Money | None = None


class DepotAccountPositions(Schema):
    account_id: UUID
    label: str
    positions: list[DepotPosition] = Field(default_factory=list)


class DepotDocumentStatus(Schema):
    """One document of the depot's Postbox list: its subtype, title and date as typed, and
    the status of its latest reading (None: stored, never read, e.g. while the switch
    „Private Konten mit KI zuordnen“ is off, or a tax certificate, read in phase 8)."""

    document_id: UUID
    subtype: str | None = None
    title: str | None = None
    document_date: date | None = None
    created_at: datetime
    reading: str | None = None  # ProposalStatus of the latest reading
    # Phase 10 §7.28 (c), D385 (33g frame 11): the depot whose movements, reports or imports
    # were read from the document; None when it names none or more than one. Read only.
    account_id: UUID | None = None
    account_label: str | None = None


class EtfOverview(Schema):
    """GET /assets/etf: every depot account with its funds, and the depot's documents."""

    accounts: list[DepotAccountPositions] = Field(default_factory=list)
    documents: list[DepotDocumentStatus] = Field(default_factory=list)
