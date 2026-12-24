"""Prices: ECB rates, the NAV rows an issuer file adds, and the Anlagen Übersicht tab
(docs/phases/phase-6.md D167, D174, §12, §13; phase 6 step 5b).

The price table's own shapes (PriceSourceKind, PriceDraft, PricePoint, NavPoint, the
PriceSource and IssuerNavAdapter protocols) stay in schemas/household.py, where step 0 wrote
them; they are re-exported here so price code imports one module.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import Field

from .chain import Chain, ContractId, TokenSymbol, WalletWaiting
from .common import _STRING_ONLY, Money, Schema, _string_schema
from .household import (
    AssetKind,
    CurrencyCode,
    DepotDocumentStatus,
    DepotPosition,
    NavPoint,
    PriceDraft,
    PriceEur,
    PricePoint,
    PriceSourceKind,
    Quantity,
)
from .net_worth import NetWorthLine

__all__ = [
    "AssetPriceRow",
    "AssetRow",
    "AssetsOverview",
    "EtfAccountToday",
    "EtfDistribution",
    "EtfDistributionYear",
    "EtfDocumentKind",
    "EtfPositionToday",
    "EtfToday",
    "FxRate",
    "NavPoint",
    "NavRow",
    "OverviewAccount",
    "OverviewPosition",
    "PriceDraft",
    "PricePoint",
    "PriceSourceKind",
    "TypedPriceBody",
]


class FxRate(Schema):
    """One ECB reference rate: units of the currency per euro on an ECB day (D167 (3))."""

    on: date
    per_eur: PriceEur


class NavRow(Schema):
    """One price row an issuer's NAV adds (D174 (3)): the EUR price, and the native NAV and
    currency kept in `raw`, with the ECB day used for a NAV not quoted in EUR."""

    on: date
    price_eur: PriceEur
    nav: PriceEur
    currency: CurrencyCode
    rate_on: date | None = None


# --- The Anlagen Übersicht tab (§13, mockup 09) -----------------------------------------


class PriceLabel(Schema):
    """Where a shown price comes from, in the screen's words (D174 (4))."""

    source: PriceSourceKind
    on: date
    price_eur: PriceEur
    issuer: str | None = None  # issuer_nav: the adapter's key (spdr, ishares, ...)
    # spot (phase 10 D291): the moment the price was read, for „Stand <Uhrzeit>“.
    read_at: datetime | None = None


class OverviewPosition(Schema):
    """One asset on one account: units from the confirmed movements to `on`, the price
    `rules.valuation.price_on` chose, and the value; `not_valued_reason` says why there is
    none (valuation.not_valued past the last reconciled date, price.no_source). `from_report`
    marks a price taken from a depot report (source statement) on a fund whose issuer has no
    adapter: „Kurs aus dem letzten Bericht“ (D174 (4))."""

    asset_id: UUID
    kind: AssetKind
    name: str
    symbol: str | None = None
    isin: str | None = None
    units: Quantity
    price: PriceLabel | None = None
    value_eur: Money | None = None
    stale: bool = False
    not_valued_reason: str | None = None
    from_report: bool = False
    reconciled_through: date | None = None


class OverviewAccount(Schema):
    account_id: UUID
    label: str
    kind: str
    positions: list[OverviewPosition] = Field(default_factory=list)
    value_eur: Money  # Σ of the valued positions
    # A depot's cash balance and money on its way to it, the net worth's own account lines
    # (D292), so the account's total equals its lines in the net worth.
    cash: list[NetWorthLine] = Field(default_factory=list)
    total_eur: Money  # value_eur + Σ cash
    # Phase 10 D304: a depot the household ticked „Zählt zur Reserve“ in its default scenario;
    # it counts in the reserve and is not money to invest. Set by `assets_overview` only.
    counts_to_reserve: bool = False


class AssetsOverview(Schema):
    """GET /assets/overview: every depot and exchange account with its positions on `on`
    (today by default), their total and the split by class (Depot, Krypto)."""

    on: date
    accounts: list[OverviewAccount] = Field(default_factory=list)
    total_eur: Money
    by_kind: dict[str, Money] = Field(default_factory=dict)  # "etf", "crypto", "cash", "stock"
    stale_positions: int = Field(default=0, ge=0)
    unvalued_positions: int = Field(default=0, ge=0)
    # Wallets whose read movements wait for a person: not in `accounts` yet (16 Nov 2026).
    waiting: list[WalletWaiting] = Field(default_factory=list)


# --- The Anlagen ETF tab at the newest daily price (phase 10 D280) ----------------------


# A depot's share of the ETF total (phase 10 §7.14, mockup 33g frames 1, 5b): a ratio, 0 to 1.
ShareRatio = Annotated[
    Decimal, Field(ge=0, le=1, decimal_places=6), _STRING_ONLY, _string_schema(6)
]


class FundSourceOffer(Schema):
    """One price source a fund is offered on „Kursquelle wählen“ (phase 10 §7.28 (a), D383,
    rules/fund_sources): an issuer adapter's key or `ls_tc`, its name, and whether it is the
    app's proposal."""

    key: str
    name: str
    proposed: bool = False


class EtfPositionToday(DepotPosition):
    """One fund on the ETF tab (phase 10 D280): the row shows `units` and `value_today_eur`,
    both copied from the Übersicht's OverviewPosition of the same account, asset and day
    (`rules.valuation`, D167), with the price's source and day in `price`; never a sum or a
    product of its own. `from_report` with `price.on` is „Kurs aus dem Bericht vom …“
    (D174 (4)); a fund past its last reconciled report has no value and `not_valued_reason`
    valuation.not_valued (D165 (3), „siehe Zu prüfen“). `gain_today_eur` is
    `value_today_eur` − `cost_eur` while both are shown. The inherited report figures
    (`report_*`, `value_eur`, `gain_eur`, `reconciled`) are the panel's check only. A fund
    the Übersicht does not hold on `on` (0 units then) has no value."""

    price: PriceLabel | None = None
    value_today_eur: Money | None = None
    gain_today_eur: Money | None = None
    stale: bool = False
    not_valued_reason: str | None = None
    from_report: bool = False
    # Phase 10 §7.14 (mockup 33g frame 8b, „Mehr in der App“): `units` − `expected_units`,
    # the units the app holds beyond what the report and the movements since give; None
    # without a report. Read only.
    report_difference_units: Quantity | None = None
    # Phase 10 §7.28 (a), D383: the source the household chose (None: automatic) and the
    # offers of „Kursquelle wählen“, the proposal first. Read only.
    price_source: str | None = None
    price_sources: list[FundSourceOffer] = Field(default_factory=list)


class EtfAccountToday(Schema):
    account_id: UUID
    label: str
    positions: list[EtfPositionToday] = Field(default_factory=list)
    value_eur: Money  # Σ of the valued positions: the Übersicht's value of this account
    # The depot's cash balance and the money on its way to it, as the net worth counts them
    # (net_worth.depot_cash, 23 Nov 2026), and the portfolio's total: funds + those lines.
    cash: list[NetWorthLine] = Field(default_factory=list)
    total_eur: Money
    # Phase 10 §7.14 (mockup 33g frames 1 and 5b, the legend's „Depot A 57 %“ and „Anteil je
    # Depot“): `total_eur` ÷ Σ the accounts' `total_eur`; None when that sum is not positive or
    # this total is below zero. Read only.
    share: ShareRatio | None = None


class EtfDistribution(Schema):
    """One distribution booked on a depot (a confirmed movement of kind distribution, mockup
    33g frame 9): its day, fund and depot, the amount before tax, the tax the bank kept and
    what reached the depot's cash (gross − tax, as the cash line books it)."""

    on: date
    account_id: UUID
    account_label: str
    asset_id: UUID
    name: str
    gross_eur: Money
    tax_eur: Money
    net_eur: Money


class EtfDistributionYear(Schema):
    """One year of distributions on the depots (mockup 33g frames 1, 9): Σ of its payments,
    newest payment first. `gross_eur` and `tax_eur` equal GET /assets/performance's
    `distributions_eur` and `distributions_tax_eur` for the same year."""

    year: int
    gross_eur: Money
    tax_eur: Money
    net_eur: Money
    payments: list[EtfDistribution] = Field(default_factory=list)


class EtfDocumentKind(Schema):
    """How many of the depot's documents are of one kind (mockup 33g frame 11)."""

    subtype: str
    count: int = Field(ge=0)


class EtfToday(Schema):
    """GET /assets/etf?on=: every depot account with its funds valued on `on` (today by
    default) as the Übersicht and the net worth value them (D280), and the depot's
    documents. `total_eur` is Σ of the accounts' values.

    Phase 10 §7.14 (mockup 33g), read only, never stored: `distributions` this year and the
    year before (frames 1, 9); the documents' counts over all of them, not only the listed
    newest (`documents` is capped): their number, the unread ones, by kind, and the ones
    stored since `documents_new_since`, the first day of the month before `on` (frame 11's
    „neu seit Okt.“)."""

    on: date
    accounts: list[EtfAccountToday] = Field(default_factory=list)
    total_eur: Money
    documents: list[DepotDocumentStatus] = Field(default_factory=list)
    # The main card's grey „+ N weitere“ part (33g frame 4b): with more than three accounts the
    # bar keeps the two largest by `total_eur`; this is the rest's share, Σ their totals ÷ Σ
    # all; None with three accounts or fewer, or when the sum is not positive.
    others_share: ShareRatio | None = None
    distributions: list[EtfDistributionYear] = Field(default_factory=list)
    documents_total: int = Field(default=0, ge=0)
    documents_unread: int = Field(default=0, ge=0)
    documents_by_kind: list[EtfDocumentKind] = Field(default_factory=list)
    documents_new_since: date | None = None
    documents_new: int = Field(default=0, ge=0)
    # Phase 10 §7.28 (d), D386 (33g frame 5, „zusammen 400 €“): Σ of the depots' valued cash
    # lines not in transit and not paid out, the lines their cards show; None without one.
    # Read only.
    cash_total_eur: Money | None = None


class AssetRow(Schema):
    """GET /assets: an asset with how it is priced (D167 (1), D174 (2)). A chain asset
    (phase 7 D180 amended 15 Nov 2026) also carries its chain, a token's contract, the
    symbol-level asset it is priced as and its spam flag; its symbol is a label
    (TokenSymbol: wstETH, USD₮0), so it reads without failing."""

    id: UUID
    kind: AssetKind
    name: str
    symbol: TokenSymbol | None = None
    chain: Chain | None = None
    contract_address: ContractId | None = None
    priced_as_asset_id: UUID | None = None
    spam: bool = False
    isin: str | None = None
    currency: CurrencyCode
    coingecko_id: str | None = None
    kraken_pair: str | None = None
    issuer: str | None = None  # the registry's issuer adapter for an ETF
    # D264 (8): „Lang & Schwarz“ for a fund with no issuer source priced by the exchange
    price_venue: str | None = None
    has_source: bool  # a fetched source can price it; False: „Kursquelle wählen“
    # Phase 10 §7.28 (a), D383: a fund's chosen source (None: automatic) and its offers.
    price_source: str | None = None
    price_sources: list[FundSourceOffer] = Field(default_factory=list)
    latest_price: PriceLabel | None = None
    updated_at: datetime


class PricePreview(Schema):
    """GET /assets/price-preview (phase 10 §7.28 (b), D384): units × the typed price, half-up
    to the cent, for the price box's line „42 Anteile × 44,80 € = 1.882 €“; nothing stored."""

    value_eur: Money


class TypedPriceBody(Schema):
    """POST /assets/{id}/prices: a price typed by a person („Kurs eintragen“, source user;
    it wins on its own day, D167 amended 13 Nov 2026)."""

    on: date
    price_eur: PriceEur


class AssetPriceRow(Schema):
    id: UUID
    asset_id: UUID
    on: date
    price_eur: PriceEur
    source: PriceSourceKind
    fetched_at: datetime
