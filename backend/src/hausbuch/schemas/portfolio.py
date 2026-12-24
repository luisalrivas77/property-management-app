"""GET /assets/performance (docs/phases/phase-10.md §7.6 Anlagen, items 1–3, build decision
(b)): each portfolio's gain since the start and its money-weighted yearly return, and the
totals of the Anlagen tabs. Computed on read, never stored (services/portfolio_performance.py,
rules/performance/portfolio.py)."""

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated
from uuid import UUID

from pydantic import Field, SerializerFunctionWrapHandler, model_serializer

from .common import _STRING_ONLY, Money, NonNegativeMoney, ReturnRate, Schema, _string_schema
from .enums import AccountKind
from .health import YearMonth
from .household import Quantity
from .performance import NoPercentReason, SignedPercent
from .plan import SplitPercent, ValueChangeRate

# A gain as a share of the money paid in, signed, six places (−1 = everything lost). A value
# can be negative (a depot's cash overdrawn), so a ratio can fall below −1, and a tiny sum
# paid in makes it boundless: the service shows no percent outside this range.
GainRatio = Annotated[
    Decimal,
    Field(ge=-1, max_digits=12, decimal_places=6),
    _STRING_ONLY,
    _string_schema(6, signed=True),
]


class NoRateReason(StrEnum):
    """Why a portfolio shows no yearly return (rules.performance.portfolio.NoRate)."""

    SHORT_HISTORY = "short_history"  # less than a year since the start: euros and percent only
    UNPRICED = "unpriced"  # a payment's euros are unknown (units moved on a day with no price)
    # A position held today has no value (no price, or units a depot report contradicts): the
    # value would read too low while its purchase stays paid in, so no gain is shown.
    UNVALUED = "unvalued"
    NO_FLOWS = "no_flows"  # nothing paid in or taken out
    NO_RATE = "no_rate"  # the payments have no rate


class PortfolioFlowKind(StrEnum):
    """What a payment in or out of a portfolio is (decision (b))."""

    # The portfolio's value on the first day the app knows it (item 3): a depot's cash anchor
    # and the funds it held that day.
    START = "start"
    # A line of a depot's cash statement booked as a transfer (Einlage, Auszahlung), or an
    # exchange's euro deposit or withdrawal.
    TRANSFER = "transfer"
    # A bank payment to the depot whose statement does not reach its day yet (phase 6 D292).
    IN_TRANSIT = "in_transit"
    # A payout from the depot whose bank credit arrived after the depot's latest statement
    # (amends phase 10 §7.47 11, D644).
    PAID_OUT = "paid_out"
    # Units moved in or out (between own depots, wallets and exchanges, or from outside),
    # valued at that day's price.
    UNITS = "units"
    # A purchase or sale on a depot without cash statements (its cash is in no figure).
    TRADE = "trade"
    # A distribution on a depot without cash statements: it left the valued portfolio.
    DISTRIBUTION = "distribution"


class PortfolioFlow(Schema):
    """One payment in (+) or out (−) of a portfolio, with the rows it was read from."""

    on: date
    amount_eur: Money | None  # None: no price that day for the units moved
    kind: PortfolioFlowKind
    # A move to or from another own portfolio: it nets out in the ETF, Krypto and Anlagen
    # totals, which count only money from or to outside.
    internal: bool = False
    counterpart_account_id: UUID | None = None
    transaction_id: UUID | None = None
    movement_id: UUID | None = None
    asset_id: UUID | None = None
    units: Quantity | None = None


class PortfolioFigures(Schema):
    """Gain since the start = value + taken out − paid in; `gain_ratio` = gain ÷ paid in;
    `yearly_return` the money-weighted return (xirr), None for less than a year of history
    (`no_rate`). Every figure None (but the value) when a payment's euros are unknown
    (`unpriced_flows`) or a position held today has no value (`unvalued_positions`, the value
    then leaving it out); a total is None when one of its portfolios is."""

    start: date | None = None
    value_eur: Money
    paid_in_eur: NonNegativeMoney | None = None
    taken_out_eur: NonNegativeMoney | None = None
    gain_eur: Money | None = None
    gain_ratio: GainRatio | None = None
    yearly_return: ReturnRate | None = None
    no_rate: NoRateReason | None = None
    unpriced_flows: int = Field(default=0, ge=0)
    unvalued_positions: int = Field(default=0, ge=0)
    # Phase 10 §7.16 (a), D327: gain_eur ÷ the average money invested over the holding (the same
    # flows, each weighted by its share of the period), one decimal; the average in euros; why
    # there is none (rules.performance.money_weighted).
    money_weighted_percent: SignedPercent | None = None
    average_invested_eur: Money | None = None
    no_percent: NoPercentReason | None = None


class PortfolioPerformance(Schema):
    account_id: UUID
    label: str
    kind: AccountKind
    figures: PortfolioFigures
    flows: list[PortfolioFlow] = Field(default_factory=list)
    # Lines of a depot's cash statement inside its balance that no one has booked yet: one
    # may be a payment in or out the figures miss („siehe Zu prüfen“).
    unbooked_lines: int = Field(default=0, ge=0)
    # A wallet with read transactions that wait for a person: they are in no figure yet.
    waiting: bool = False


class PlanWord(StrEnum):
    """The Plan row's word (phase 10 §7.14, mockups 33f frame 1, 33g frame 1, 33i frame 6)."""

    ON_TRACK = "on_track"  # „auf Kurs“: the return reaches the typed rate, nothing short
    BEHIND = "behind"  # „dahinter“: the return below the typed rate, or paid in short
    OPEN = "open"  # „offen“: the return unknown (or no rate typed) and nothing short


class KindPlanMonth(Schema):
    """One closed month of the plan's window: what the plan asked of this kind and what was
    bought in it (rules/investment_split.bought, a reserve account left out)."""

    month: YearMonth
    planned: NonNegativeMoney
    paid: NonNegativeMoney
    difference: Money  # paid − planned


class KindPlanPart(Schema):
    """One adopted path's part of the paid-in long view (phase 10 §7.27 (b), D379; 33f frame
    10c): the closed months it counts (from its first month up to the next path's), the kind's
    monthly amount at its split, planned = monthly × months and paid = Σ the months' purchases."""

    since: date  # the path's day adopted
    first_month: YearMonth
    months: int = Field(ge=1)
    monthly: NonNegativeMoney
    planned: NonNegativeMoney
    paid: NonNegativeMoney


class KindPlan(Schema):
    """One kind (ETF or Krypto) against the household's plan (phase 10 §7.14: mockup 33f
    frames 1, 6–6c, 10c, 10d; 33g frames 1, 6, 6b; 33i frames 6, 6b): its yearly return
    against the rate typed for it (Haushalt › Ziel, „Rendite ändern“), and what was bought in
    it over the closed months since the adopted path's start (at most the last 12) against the
    path's monthly amount times the kind's share of the saved split. Computed on read by
    rules/kind_plan.py, never stored. `monthly` is None without an adopted path or a split
    (then there is no paid-in part)."""

    word: PlanWord
    yearly_return: ReturnRate | None = None
    rate: ValueChangeRate | None = None  # the typed rate; None: none typed
    rate_met: bool | None = None  # yearly_return ≥ rate; None when either is unknown
    monthly: NonNegativeMoney | None = None
    share: SplitPercent | None = None  # the kind's percent of the split
    since: date | None = None  # the path's day adopted
    first_month: YearMonth | None = None  # the first month the plan counts
    months: list[KindPlanMonth] = Field(default_factory=list)  # the window, oldest first
    planned: NonNegativeMoney | None = None  # Σ planned over `months`
    paid: NonNegativeMoney | None = None  # Σ paid over `months`
    over: NonNegativeMoney | None = None  # Σ of the months paid above the plan
    under: NonNegativeMoney | None = None  # Σ of the months paid below the plan
    complete: bool | None = None  # paid ≥ planned
    missing: list[YearMonth] = Field(default_factory=list)  # months below the plan, if short
    # Since the first month, when that is longer than the window (the panel's long view)
    total_months: int | None = Field(default=None, ge=0)
    total_planned: NonNegativeMoney | None = None
    total_paid: NonNegativeMoney | None = None
    # §7.27 (b), D379: the long view split at each plan change, from `started` (the first
    # part's day); the totals above are then the parts' sums. Left out of the answer when None.
    parts: list[KindPlanPart] | None = None
    started: date | None = None

    @model_serializer(mode="wrap")
    def _without_no_parts(self, handler: SerializerFunctionWrapHandler):
        # No return annotation: pydantic then keeps the fields' JSON schema for the answer.
        data = handler(self)
        if isinstance(data, dict):
            for key in ("parts", "started"):
                if data.get(key) is None:
                    data.pop(key, None)
        return data


class AssetsPerformance(Schema):
    """The Anlagen tabs' figures on `as_of` (today, Berlin). Each portfolio's value is its
    `total_eur` on GET /assets/overview (positions, a depot's cash and money on its way);
    `etf` sums the depots, `crypto` the exchanges and wallets, `invested` both, each with the
    money from or to outside the set only. `total_eur` adds the property's equity (its
    estimated value less its loans, the net worth's own figures), an estimate."""

    as_of: date
    portfolios: list[PortfolioPerformance] = Field(default_factory=list)
    etf: PortfolioFigures
    crypto: PortfolioFigures
    invested: PortfolioFigures  # ETF and Krypto together
    property_estimate_eur: Money
    property_loans_eur: Money
    property_equity_eur: Money
    total_eur: Money  # invested value + property equity
    # „Ausschüttungen <Jahr>“: the distributions booked on the depots in `as_of`'s year
    distributions_year: int
    distributions_eur: Money
    distributions_tax_eur: Money
    # The Plan row of the ETF and Krypto cards (KindPlan); None: no rate typed and no plan
    etf_plan: KindPlan | None = None
    crypto_plan: KindPlan | None = None
    # Übersicht's legend (33f frame 1, „ETF 39 % Krypto 10 % Immobilie 51 %“): each kind's whole
    # percent of the positive parts (ETF, Krypto, the property's equity), adding up to 100
    # (rules/kind_shares.py); None while no part is positive. Keys "etf", "crypto", "property".
    kind_percents: dict[str, int] | None = None


__all__ = [
    "AssetsPerformance",
    "KindPlan",
    "KindPlanMonth",
    "PlanWord",
    "GainRatio",
    "NoRateReason",
    "PortfolioFigures",
    "PortfolioFlow",
    "PortfolioFlowKind",
    "PortfolioPerformance",
]
