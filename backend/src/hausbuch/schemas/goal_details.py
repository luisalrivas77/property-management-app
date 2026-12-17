"""`GET /household-goal/details` (phase 10 §7.14, mockup 33c v17): the figures Haushalt › Ziel's
side panels show beside GET /household-goal, each read off what that answer and the stored rows
already hold (services/goal_details.py). Read only: no row, no event, nothing new stored.

Which input moved an adopted plan (frame 9) is left out: rules/goal/path.moved answers yes or
no.
"""

from datetime import date
from decimal import Decimal
from typing import Literal, Self

from pydantic import Field, model_validator

from .budget import BudgetKept, BudgetLineChange
from .common import Money, NonNegativeMoney, Schema
from .goal import GoalLiveProgress, GoalReturn, GoalShare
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


class GoalWalkParts(Schema):
    """Frames 12 step 3, 15 step 1: a walk's last month's net worth in its parts
    (rules/plan/projection.WalkParts), each the walk's own figure: the net worth at the newest
    closed month-end (`start_month`) + paid in + the reserve's interest + the investments'
    growth + the properties' growth + the loans repaid + `sale` = `net_worth` at `month`, to the
    cent. A walk that sells a flat (phase 10 §7.14, 4 Dec 2026) sends one row, `sale` („Verkauf
    der Wohnung“): the properties' growth, the loans repaid and the sale's net proceeds as one,
    `property_growth` and `repaid` then 0, since apart they read as a flat that vanished and a
    loan repaid by the sale; without a sale `sale` is 0."""

    start_month: YearMonth
    month: YearMonth
    start: Money
    paid_in: Money
    interest: Money
    invested_growth: Money
    property_growth: Money
    repaid: Money
    sale: Money
    net_worth: Money

    @model_validator(mode="after")
    def _adds_up(self) -> Self:
        parts = (
            self.start
            + self.paid_in
            + self.interest
            + self.invested_growth
            + self.property_growth
            + self.repaid
            + self.sale
        )
        if parts != self.net_worth:
            raise ValueError("the parts add up to net_worth")
        if self.sale != 0 and (self.property_growth != 0 or self.repaid != 0):
            raise ValueError("a sale is one row: property_growth and repaid are in it")
        return self


class GoalWithoutOneOffs(Schema):
    """Frame 16, „ohne Einmaliges“ (4 Dec 2026): this year's one-off spending of the closed
    months (`added_back`, the household months' one_off_spending) added back to today's net
    worth, into the reserve, and the goal walked without the planned one-off spending (planned
    refunds stay; rules/goal/goal.without_one_offs); `reached` and `reached_without`
    the first month at the target with and without, on the plan's walk when there is a plan
    (`on_plan`), else as it is."""

    year: int
    added_back: Money
    value_today: Money
    value_without: Money
    on_plan: bool
    reached: YearMonth | None = None
    reached_without: YearMonth | None = None

    @model_validator(mode="after")
    def _adds_up(self) -> Self:
        if self.value_today + self.added_back != self.value_without:
            raise ValueError("value_today + added_back = value_without")
        return self


class GoalBudgetBridge(Schema):
    """§7.18 (d) 1, D332 (Q-O203 „A“, Luis 5 Dec 2026), chain 1, budget → plan: `saving` S the
    income less the budget as the walk counts it (a steady month: no planned one-off, no
    temporary spending change); `rental_cash` C the window's mean, signed; `buffer` P the
    walk's buffer on S + C (0 when S + C ≤ 0); `invested` W = S + C − P, the walk's investable
    month under that budget; `anlegbar` the plan's „Anlegbar“; `plan` M = Anlegbar + extra;
    `extra_saving` X = W − M, the overshoot of an all-or-nothing cut and the whole-euro
    rounding (negative only for a saved budget that leaves less than the plan). `source`:
    `saved` while the adopted plan's budget is followed and not moved, else `proposal`.
    Closes to the cent by construction."""

    source: Literal["saved", "proposal"]
    saving: Money
    rental_cash: Money
    buffer: Money
    invested: Money
    anlegbar: Money
    plan: Money
    extra_saving: Money

    @model_validator(mode="after")
    def _closes(self) -> Self:
        if self.saving + self.rental_cash - self.buffer != self.invested:
            raise ValueError("saving + rental cash − buffer = invested")
        if self.plan + self.extra_saving != self.invested:
            raise ValueError("plan + extra saving = invested")
        return self


class GoalCutsBridge(Schema):
    """§7.18 (d) 2, D332, chain 2, extra → cuts: `extra` e; `buffer_on_extra` g(e) − e (the
    buffer's gross-up, rules/budget/fixed_budget `gross`); `base` D = the proposal's base (every
    fixed payment at its monthly amount, every category at its usual month) above the measured
    regular spending, in parts: `refunds` (categories whose window mean is below 0 count 0),
    `fixed_above_mean` (Σ a fixed payment's monthly amount − its window mean, signed) and
    `rounding` (Σ a category's usual month − its mean, signed); `overshoot` O = the proposal's
    saving − its need; `cuts` = the base − the proposal's total, Σ of the cuts list."""

    extra: Money
    buffer_on_extra: Money
    base: Money
    refunds: Money
    fixed_above_mean: Money
    rounding: Money
    overshoot: Money
    cuts: Money

    @model_validator(mode="after")
    def _closes(self) -> Self:
        if self.refunds + self.fixed_above_mean + self.rounding != self.base:
            raise ValueError("refunds + fixed above mean + rounding = base")
        if self.extra + self.buffer_on_extra + self.base + self.overshoot != self.cuts:
            raise ValueError("extra + buffer on extra + base + overshoot = cuts")
        return self


class GoalKeptPlan(Schema):
    """§7.18 (c) 4, D331: with a keep in force, what the plan still misses a month (`missing`,
    the extra the goal needs at the typed rates less `room`, the room under the keeps; above
    0) and the two ways out, from the walk with that room at the typed rates: `later` the month
    the goal is then reached (None beyond 40 years), `smaller` the net worth at the due month
    (a reserve goal in months: `smaller_months`)."""

    missing: NonNegativeMoney
    room: NonNegativeMoney
    later: YearMonth | None = None
    smaller: Money | None = None
    smaller_months: TargetMonths | None = None


class GoalPlanWants(Schema):
    """Frames 5, 12, 21 („Wünsche · statt Ø …“, 4 Dec 2026, Luis: „The plan doesn't show what
    is cut from the wants“): where the plan asks for more saving, the wishes are cut inside the
    budget the plan reads, the fixed budget's proposal (GET /household-budget/fixed, the same
    `propose` call; never a second computation): `usual` the wants of the usual month
    (`sides.usual.want`), `planned` the proposal's (`sides.proposal.want`), `cuts` its want
    lines it lowers, each category old → new and each fixed want it cancels (after 0), each
    once (§7.18 (b), D330); `kept` the items a member keeps („Behalten“, D331), never cut."""

    usual: Money
    planned: Money
    cuts: list[BudgetLineChange] = Field(default_factory=list)
    kept: list[BudgetKept] = Field(default_factory=list)


class GoalPlanFrom(Schema):
    """Frame 12 step 5 (4 Dec 2026, the coordinator's check of 12m on a real answer): how the
    plan's monthly amount comes about, in the plan's own unit. „Anlegbar“ is the surplus of the
    real months less the buffer (rules/goal/path.anlegbar_of), and the plan adds `extra` to it,
    so `anlegbar` + `extra` = `monthly` exactly. „Nötig im Monat“ is counted in another unit,
    the mean saved („Heute“) plus the goal's extra, so the two amounts differ by the buffer
    while both add the same extra on a path at the typed rates. For an adopted plan (followed,
    not moved) `anlegbar` is its monthly less its extra, as adopted."""

    anlegbar: Money
    extra: Money
    monthly: Money


class GoalMonthProgress(Schema):
    """Live running-month progress on Haushalt › Ziel's PlanCard: monthly plan targets,
    monthly above-reserve slice, live reserve status, and running-month wants spending."""

    month: YearMonth
    depot_target: NonNegativeMoney | None = None
    depot_invested: NonNegativeMoney = Decimal("0.00")
    depot_remaining: NonNegativeMoney = Decimal("0.00")
    depot_done: bool = False
    crypto_target: NonNegativeMoney | None = None
    crypto_invested: NonNegativeMoney = Decimal("0.00")
    crypto_remaining: NonNegativeMoney = Decimal("0.00")
    crypto_done: bool = False
    total_target: NonNegativeMoney
    total_invested: NonNegativeMoney = Decimal("0.00")
    total_remaining: NonNegativeMoney = Decimal("0.00")
    total_done: bool = False
    reserve_slice_target: NonNegativeMoney | None = None
    reserve_slice_invested: NonNegativeMoney = Decimal("0.00")
    reserve_slice_remaining: NonNegativeMoney = Decimal("0.00")
    reserve_slice_done: bool = False
    reserve_above_total: NonNegativeMoney | None = None
    reserve_spread_months: int | None = Field(default=None, ge=1)
    reserve_current: Money | None = None
    reserve_target: NonNegativeMoney | None = None
    reserve_missing: NonNegativeMoney = Decimal("0.00")
    reserve_done: bool = False
    wants_spent: Money | None = None
    wants_budget: NonNegativeMoney | None = None
    wants_over: NonNegativeMoney = Decimal("0.00")
    wants_done: bool = False
    done_count: int = Field(ge=0)
    total_count: int = Field(ge=0)


class GoalDetails(Schema):
    """Every field None (or empty) when the goal answer has no figure it is read from."""

    # Frame 12 step 1: target − value today, at least 0
    missing: NonNegativeMoney | None = None
    # Frame 12 step 5: the plan's extra a month (the adopted one while followed and not moved)
    # less the goal's extra („Nötig im Monat“ less „Heute“), signed: both in one unit, since
    # „Nötig“ counts the mean saved and the plan „Anlegbar“ after the buffer (4 Dec 2026; it was
    # the plan's monthly less „Nötig“, which put a plan at the typed rates under the need by
    # the buffer)
    above_need: Money | None = None
    # Frame 12 step 5: „Anlegbar“ + the extra = the plan's monthly amount
    plan_from: GoalPlanFrom | None = None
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
    # Frame 12 step 3: the walk „Nötig im Monat“ is read from, in parts, and how far its due
    # month lies above the target (None below it, which the need never is)
    need_parts: GoalWalkParts | None = None
    need_over: NonNegativeMoney | None = None
    # Frame 15 step 1: the plan's walk in parts (a net-worth goal with a plan)
    plan_parts: GoalWalkParts | None = None
    without_one_offs: GoalWithoutOneOffs | None = None
    # Frames 5, 12, 21: the wants the plan's budget cuts (None when the plan cuts nothing)
    plan_wants: GoalPlanWants | None = None
    # §7.18 (d), D332: the two chains that make the budget's saving and the plan one figure
    budget_bridge: GoalBudgetBridge | None = None
    cuts_bridge: GoalCutsBridge | None = None
    # §7.18 (c) 4, D331: with a keep, what is still missing a month and the two ways out
    kept_plan: GoalKeptPlan | None = None
    # Running-month live progress for Haushalt › Ziel's PlanCard
    month_progress: GoalMonthProgress | None = None
    # Confirmed net-worth goal's live progress against the adopted plan's milestone
    live_progress: GoalLiveProgress | None = None
