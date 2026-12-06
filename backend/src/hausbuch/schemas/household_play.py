"""Haushalt › Durchspielen's draft and its preview (phase 10 §7.17, D328, mockup 33e version 24).

A draft is what the page holds while a member types: the budget's amount per category, the
fixed wants it cancels, the income changes and the one-offs. POST /household-play/preview
answers what the draft does without storing anything; POST /household-play/save writes it.
"""

from decimal import Decimal
from uuid import UUID

from pydantic import Field, SerializerFunctionWrapHandler, model_serializer, model_validator

from .allocation import AllocationCategory
from .budget import BudgetLineChange, BudgetSide
from .common import Money, NonNegativeMoney, Schema
from .goal import HouseholdGoal
from .health import TargetMonths, YearMonth
from .household_events import HouseholdEvents
from .plan import (
    LEVER_INVALID,
    BudgetResolution,
    HouseholdPlan,
    IncomeChange,
    OneOff,
    PlannedEvent,
)
from .play_effects import PlayEffects


class PlayDraft(Schema):
    """POST /household-play/preview: the draft. `amounts` the budget's amount a month per
    category (the keys GET /household-budget/fixed's proposal lists, Q-O197), the whole draft
    budget; None: the budget lever as saved (none stays none). `cancelled` the fixed wants
    listed today the draft budget cancels whole (only with `amounts`). `income_changes` and
    `one_offs` replace the default scenario's."""

    amounts: dict[AllocationCategory, NonNegativeMoney] | None = Field(default=None, max_length=200)
    cancelled: list[UUID] = Field(default_factory=list, max_length=200)
    income_changes: list[IncomeChange] = Field(default_factory=list, max_length=100)
    one_offs: list[OneOff] = Field(default_factory=list, max_length=100)
    # Phase 10 §7.25 (f), D367: the planned events and the spread above the reserve; None: as
    # the default scenario holds them
    events: list[PlannedEvent] | None = Field(default=None, max_length=20)
    above_target_months: int | None = Field(default=None, ge=1, le=36)

    @model_validator(mode="after")
    def _cancelled_with_amounts(self) -> "PlayDraft":
        if self.cancelled and self.amounts is None:
            raise ValueError(f"{LEVER_INVALID}: fixed wants are cancelled only with amounts")
        return self


class PlaySave(PlayDraft):
    """POST /household-play/save: the draft as previewed, and per budget category a spending
    change of the household also plans, the amount kept (as POST /household-budget/fixed's
    `resolutions`; without it such a save is refused household_scenario.budget_collision)."""

    resolutions: dict[AllocationCategory, BudgetResolution] = Field(
        default_factory=dict, max_length=200
    )


class IncomeMonths(Schema):
    """Phase 10 §7.19 (b) 5, D338: one stretch of the draft's income changes: the income in force
    a month (the mean income + every change in force at its first month) and, with a budget,
    the planned saving then (that income − the budget's total), so the page says what an income
    change does to the budget's saving although the budget stays as saved."""

    from_month: YearMonth
    to_month: YearMonth | None = None
    income: Money
    saving: Money | None = None


class ReserveRunout(Schema):
    """Phase 10 §7.19 (b) 5, D338, Q-O208: why the walk uses the reserve up in `month` (the
    projection's `used_up`): the target it keeps (its months of needs), and that month's flows as
    the walk counts them. income − spending + flat + one_offs = free; free + paused wants −
    buffer = investable (what reaches the reserve); the reserve loses plans − paused plans −
    investable that month. In „Notfallmodus“ (§7.19 (c), D339) the plans pause first, then the
    wants, and no buffer is kept; otherwise both paused amounts are 0."""

    month: YearMonth
    target: Money
    target_months: TargetMonths
    need: Money
    income: Money
    spending: Money
    flat: Money
    one_offs: Money
    free: Money
    buffer: Money
    investable: Money
    plans: Money
    loss: Money
    emergency: bool = False
    paused_plans: Money = Decimal("0.00")
    paused_wants: Money = Decimal("0.00")

    @model_validator(mode="after")
    def _closes(self) -> "ReserveRunout":
        if self.income - self.spending + self.flat + self.one_offs != self.free:
            raise ValueError("income − spending + flat + one-offs must be the free cash")
        if self.free + self.paused_wants - self.buffer != self.investable:
            raise ValueError(
                "the investable month is the free cash and paused wants less the buffer"
            )
        if self.plans - self.paused_plans - self.investable != self.loss:
            raise ValueError("the loss is the running savings plans less the investable month")
        return self


class PlayPreview(Schema):
    """POST /household-play/preview's answer, read only (§7.17 (b)): the plan and the goal for
    the levers the save would write, Durchspielen's effects on them (the reserve's dip, the
    year ends, when the budget was saved, how often each saved line held; `effects.budget`
    always None here), the draft budget's side as GET /household-budget/fixed counts a budget
    (None without one), and the month the goal is reached on these levers (`goal_reached`: on
    the walk with the budget, and with the household's spending changes while any is still in
    play; None without a goal or when it is not reached within the walk)."""

    plan: HouseholdPlan
    goal: HouseholdGoal | None = None
    effects: PlayEffects
    budget: BudgetSide | None = None
    budget_before: BudgetSide | None = None
    changes: list[BudgetLineChange] = Field(default_factory=list)
    goal_reached: YearMonth | None = None
    # §7.19 (b) 5, D338: the draft's income stretches and, when the walk uses the reserve up, why
    income_months: list[IncomeMonths] = Field(default_factory=list)
    reserve_runout: ReserveRunout | None = None
    # Phase 10 §7.25 (g) 3, D368: the draft's planned events (GET /household-events' view on the
    # draft's levers); left out of the answer when the draft holds no event
    events: HouseholdEvents | None = None

    @model_serializer(mode="wrap")
    def _without_no_events(self, handler: SerializerFunctionWrapHandler):
        data = handler(self)
        if isinstance(data, dict) and data.get("events") is None:
            data.pop("events", None)
        return data
