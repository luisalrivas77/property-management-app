"""`GET /household-goal/details` (phase 10 §7.14, mockup 33c v17): the figures Haushalt › Ziel's
side panels show beside GET /household-goal, each read off what that answer and the stored rows
already hold (services/goal_details.py). Read only: no row, no event, nothing new stored.

What the mockup draws but no stored figure holds is left out, not approximated: the parts the
walk's growth is made of (frames 12 step 3, 15 step 1; the walk keeps only each month's net
worth and reserve), the goal without the year's one-offs (frame 16 steps 1–3, a second walk)
and which input moved an adopted plan (frame 9; rules/goal/path.moved answers yes or no).
"""

from datetime import date
from typing import Self

from pydantic import Field, model_validator

from .common import Money, NonNegativeMoney, Schema
from .goal import GoalReturn, GoalShare
from .health import TargetMonths, YearMonth
from .plan import OneOff


class GoalNetWorthParts(Schema):
    """Frame 13 step 1: today's net worth as net worth's own classes (GET /net-worth's
    `by_class`, `property_estimate` and `loan_balances`): `invested` the depot and crypto
    classes, `accounts` the bank class, `property_estimate` less `loan_balances` the
    properties, `other` the rest (another debt), so the parts add up to `total` to the cent."""

    on: date
    invested: Money
    accounts: Money
    property_estimate: Money
    loan_balances: Money  # positive: what is owed on the properties' loans
    other: Money
    total: Money

    @model_validator(mode="after")
    def _adds_up(self) -> Self:
        whole = self.invested + self.accounts + self.property_estimate - self.loan_balances
        if whole + self.other != self.total:
            raise ValueError("invested + accounts + property − loans + other = total")
        return self


class GoalWalkMonth(Schema):
    """One month-end of the plan's walk (the walk GoalPath.plan_reached is read from); a
    net-worth goal's only."""

    month: YearMonth
    net_worth: Money


class GoalRatePart(Schema):
    """Frame 17 step 1: one class's typed rate × its share of the split. The funds' part is
    rounded half-up to 0.1 %, the crypto's is the typed rate less it, so the parts add up to
    GoalPath.typed_rate."""

    asset_class: str  # "depot" or "crypto"
    rate: GoalReturn
    share: GoalShare  # the split's percent
    part: GoalReturn


class GoalRateHistory(Schema):
    """Frame 17 step 3, „So oft erreicht“: one reference series at the class's typed rate,
    over every run of `window_years` consecutive years it holds."""

    key: str  # "funds", or a coin's symbol
    rate: GoalReturn
    windows: int
    reached: int
    first_year: int
    last_year: int


class GoalWindow(Schema):
    """Frame 20 step 3: one run of years of the household's mix (route 3's mix of step 2,
    rules/goal/history.mix_of), its yearly return floored to 0.1 %, and whether it reached the
    return needed."""

    first_year: int
    last_year: int
    yearly_return: GoalReturn
    reached: bool


class GoalPathGap(Schema):
    """Frames 8, 22: the net worth at a closed month-end less the plan's path then, signed
    (positive above the path)."""

    month_end: date
    gap: Money


class GoalReserveAt(Schema):
    """Frame 8's tick „Reserve halten“: the reserve at the newest tracked month-end (its stored
    run's balances) against today's target."""

    month_end: date
    amount: Money
    target: Money
    full: bool


class GoalReserveNeed(Schema):
    """Frame 12 step 2's label and footnote: the reserve target's months and the monthly need it
    is taken of, as GET /health's reserve has them: `needs` the need-class means (Σ need_codes),
    `flat_shortfall` the flat's monthly shortfall (need − needs), so the two add up to `need`;
    both None while the reserve names no need-class means (no need-class spending)."""

    target_months: TargetMonths
    need: Money
    needs: Money | None = None
    flat_shortfall: Money | None = None

    @model_validator(mode="after")
    def _adds_up(self) -> Self:
        if (self.needs is None) != (self.flat_shortfall is None):
            raise ValueError("needs and flat_shortfall together")
        if self.needs is not None and self.needs + self.flat_shortfall != self.need:
            raise ValueError("needs + flat_shortfall = need")
        return self


class GoalDetails(Schema):
    """Every field None (or empty) when the goal answer has no figure it is read from."""

    # Frame 12 step 1: target − value today, at least 0
    missing: NonNegativeMoney | None = None
    # Frame 12 head: the plan's monthly amount (the adopted one while followed and not moved)
    # less „Nötig im Monat“, signed
    above_need: Money | None = None
    parts: GoalNetWorthParts | None = None
    # Frame 15 step 2: the plan's walk to the due month and the first month at the target
    walk: list[GoalWalkMonth] = Field(default_factory=list)
    crossing: YearMonth | None = None
    due_value: Money | None = None
    # Frame 16 step 4: the one-offs planned after the newest closed month, and their sum
    one_offs: list[OneOff] = Field(default_factory=list)
    one_offs_total: Money | None = None
    rate_parts: list[GoalRatePart] = Field(default_factory=list)
    rate_history: list[GoalRateHistory] = Field(default_factory=list)
    window_years: int | None = None
    windows: list[GoalWindow] = Field(default_factory=list)
    # Frame 21: the savings plans detected, a month in all
    plans_monthly: NonNegativeMoney | None = None
    # Frame 21: the running month's regular spending on the saved budget's categories so far
    spent_month: YearMonth | None = None
    spent_so_far: Money | None = None
    path_gaps: list[GoalPathGap] = Field(default_factory=list)
    reserve_at: GoalReserveAt | None = None
    reserve_need: GoalReserveNeed | None = None
