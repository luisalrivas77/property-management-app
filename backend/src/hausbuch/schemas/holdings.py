"""The Anlagen › Krypto tab and the year-end holdings export (docs/phases/phase-7.md D188 (5),
D190, §13, §14; step 6).

Every euro figure here is computed by `rules.holdings` from the lots of `rules.lots` and the
day's price (principle 1); every lot carries its id and the movement that created it
(principle 2). A figure that would contain an unpriced lot or an unpriced coin is not a
number: it is None, or the total leaves it out and says how many (D188 (4)). The figures are
informational until phase 8 applies the Freigrenze and the loss rules.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from .chain import Lot, WalletWaiting
from .common import _STRING_ONLY, Money, Schema, Sha256Hex, _string_schema
from .household import OwnershipShare, PriceEur, PriceSourceKind, Quantity

# A fraction, 6 places, signed: the gain against the cost (−1 when the coin is worth nothing),
# or an account's part of the tab's total (0 … 1). Never stored; read-only (phase 10 §7.14).
HoldingsRatio = Annotated[
    Decimal, Field(ge=-1, decimal_places=6), _STRING_ONLY, _string_schema(6, signed=True)
]


class LotPriceNeed(Schema):
    """„Kurs eintragen“ for this coin and day prices the lot (a typed `user` price, D167)."""

    asset_id: UUID
    symbol: str | None = None
    on: date


class CoinAverage(Schema):
    """„Ø Kaufpreis“ (phase 10 §7.33 (a), (b), D420, D421; rules/coin_average.py): the cost of
    the units still held ÷ those units, both of the open lots; `versus` today's price against
    it (price × units ÷ cost − 1, signed; None without a price) and `below` when the price is
    more than 10 % below it (the chip „N % unter eurem Schnitt“). Computed on read, never
    stored. A coin with a purchase price missing, a cost of 0 or nothing held has none."""

    cost_eur: Money  # Σ of the open lots' cost
    units: Quantity  # Σ of the open lots' units („Menge, die ihr noch haltet“)
    average_eur: PriceEur
    versus: HoldingsRatio | None = None
    below: bool = False


class CryptoLot(Lot):
    """An open lot as the tab shows it: tax-free today or from `tax_free_from`, its value at
    the coin's price, and what resolves a missing cost. A lot of source `unknown` (an in-leg
    no transfer explains, a correction) has no price need: its cost is unknown for another
    reason, and the tab names that instead."""

    tax_free: bool
    value_eur: Money | None = None
    price_needs: list[LotPriceNeed] = Field(default_factory=list)


class CryptoCoin(Schema):
    """One coin on one account (FIFO is per account and coin, D188 (1))."""

    account_id: UUID
    asset_id: UUID
    symbol: str | None = None
    name: str = ""
    units: Quantity
    price_eur: PriceEur | None = None
    price_on: date | None = None
    price_source: PriceSourceKind | None = None
    # spot (phase 10 D291): the moment the price was read, „Stand <Uhrzeit>“.
    price_read_at: datetime | None = None
    value_eur: Money | None = None  # None: no price
    cost_eur: Money | None = None  # None: a lot without a cost
    cost_priced_eur: Money  # Σ of the lots with a cost
    unpriced_lots: int = Field(ge=0)
    unrealized_eur: Money | None = None  # value − cost, only when both are known
    tax_free_units: Quantity
    tax_free_value_eur: Money | None = None
    next_tax_free_from: date | None = None
    next_tax_free_units: Quantity | None = None
    reconciled: bool = True
    lots: list[CryptoLot] = Field(default_factory=list)
    # Phase 10 §7.14 (mockup 33i frames 8, 10), read-only: the gain as a fraction of the cost
    # (unrealized ÷ cost, only when both are known and the cost is above zero); the token's
    # chain; whether „Nie gekauft, ausblenden“ (POST /assets/{id}/demote, D187) applies: a
    # chain token with a contract, never a native coin or an exchange's coin.
    unrealized_ratio: HoldingsRatio | None = None
    chain: str | None = None
    hideable: bool = False
    # The coin this position is, for „each coin once“ (by_asset): a chain token's
    # `priced_as_asset_id` when set (BTC on the hardware wallet is the exchange's BTC), else
    # its own asset id (phase 10 §7.14, 4 Dec 2026).
    coin_id: UUID | None = None
    # Phase 10 §7.33 (a), D420: this position's average purchase price; None: none (see CoinAverage)
    average: CoinAverage | None = None


class CryptoAccount(Schema):
    account_id: UUID
    label: str
    kind: str
    provider: str | None = None
    ownership: list[OwnershipShare] = Field(default_factory=list)
    value_eur: Money  # Σ of its valued coins
    unvalued_coins: int = Field(default=0, ge=0)
    # Phase 10 §7.14 (mockup 33i frames 1, 5, 7c), read-only: an exchange's euros after its
    # trades, the Anlagen overview's own figure (`assets_overview`, D178 amended (2)), so this
    # tab and the Übersicht count the same; `total_eur` = value_eur + cash_eur; `share` its
    # part of the tab's `total_with_cash_eur` (None while that is zero).
    cash_eur: Money = Decimal("0.00")
    total_eur: Money = Decimal("0.00")
    share: HoldingsRatio | None = None
    # Phase 10 §7.29 (e), D394 (mockup 33i frames 7, 7b „Gewinn seit Kauf“), read-only: over
    # its coins whose gain is known (a price and a cost for every open lot), their value today
    # less what they cost = the gain; `unrealized_excluded` the coins left out. None while no
    # coin's gain is known. The tab's own `unrealized_eur` is the Σ over every account.
    bought_value_eur: Money | None = None  # „Wert heute“
    bought_eur: Money | None = None  # „Gekauft für“
    unrealized_eur: Money | None = None  # „Gewinn“
    unrealized_excluded: int = Field(default=0, ge=0)


class CryptoAssetSum(Schema):
    """One coin over every account that holds it (phase 10 §7.14, mockup 33i frames 1, 7c, 9):
    „Alle Coins“ lists a coin held on the wallet and the exchange once, and the „Verkaufsplan“
    has one row per coin. Each figure is the Σ of the coin's per-account figures (already
    rounded to the cent), so the rows add up to `total_eur` and `tax_free_today_eur`."""

    asset_id: UUID  # the coin: the asset its chain tokens are priced as, else its own
    symbol: str | None = None
    name: str = ""
    units: Quantity
    value_eur: Money | None = None  # None: no price
    account_ids: list[UUID] = Field(default_factory=list)  # largest value first
    tax_free_units: Quantity
    tax_free_value_eur: Money | None = None  # None: no price
    tax_free_lots: int = Field(default=0, ge=0)  # the purchases tax-free today
    lots: int = Field(default=0, ge=0)  # every purchase held (lots of known origin)
    # Phase 10 §7.33 (a), (b), D420, D421: the coin's average over all its accounts and the chip
    average: CoinAverage | None = None


class TranchePart(Schema):
    account_id: UUID
    asset_id: UUID
    symbol: str | None = None
    units: Quantity
    value_eur: Money | None = None  # None: the coin has no price


class NextTranche(Schema):
    """„Nächste Tranche steuerfrei“: the earliest future `tax_free_from` over every open lot,
    with the units of every coin that becomes free that day (D188 (5))."""

    on: date
    parts: list[TranchePart] = Field(default_factory=list)
    value_eur: Money | None = None  # None when one of its coins has no price


class CryptoHoldings(Schema):
    """GET /holdings/crypto: the Krypto tab on `on` (today by default)."""

    on: date
    total_eur: Money  # Σ of the valued coins
    unvalued_coins: int = Field(default=0, ge=0)
    unrealized_eur: Money  # Σ over the coins whose value and cost are both known
    unrealized_excluded: int = Field(default=0, ge=0)  # coins left out of it
    tax_free_today_eur: Money  # Σ value of the lots free today, of the priced coins
    tax_free_today_excluded: int = Field(default=0, ge=0)  # free lots of unpriced coins
    next_tranche: NextTranche | None = None
    accounts: list[CryptoAccount] = Field(default_factory=list)
    coins: list[CryptoCoin] = Field(default_factory=list)
    # Movements that took more units than any lot held (an incomplete history): their units
    # have no lot, never a cost (D188 (4)).
    unfilled_movements: int = Field(default=0, ge=0)
    # The accounts those movements are on, so the notice links each one's Umsätze.
    unfilled_account_ids: list[UUID] = Field(default_factory=list)
    # Wallets whose read movements wait for a person: not counted above (16 Nov 2026).
    waiting: list[WalletWaiting] = Field(default_factory=list)
    # Phase 10 D291: the newest price read on demand of the day `on`, when `on` is today and
    # „Jetzt aktualisieren“ stored one; a coin it did not price then keeps yesterday's close
    # („Kurs von gestern“).
    spot_read_at: datetime | None = None
    # Phase 10 §7.14 (mockup 33i), read-only: each coin once over its accounts, largest
    # first, unpriced last; the exchanges' euros (Σ `cash_eur`) and the tab's total with them
    # (the main card's number, as the Übersicht counts Krypto).
    by_asset: list[CryptoAssetSum] = Field(default_factory=list)
    cash_eur: Money = Decimal("0.00")
    total_with_cash_eur: Money = Decimal("0.00")


class HoldingsExportCreate(Schema):
    """POST /exports/holdings: the statement of 31 Dec of `year` for every wallet and exchange
    account with a confirmed movement on or before it (D190)."""

    year: int = Field(ge=2009, le=2100)


class HoldingsExport(Schema):
    """A `holdings_export` row (immutable, D190) without its statement, with signed download
    URLs valid a few minutes (fetch the list right before downloading)."""

    id: UUID
    account_id: UUID
    account_label: str
    as_of: date
    pdf_sha256: Sha256Hex
    csv_sha256: Sha256Hex
    created_at: datetime
    pdf_url: str | None = None
    csv_url: str | None = None


HoldingsFileFormat = Literal["pdf", "csv"]
