"""Haushalt › Durchspielen's draft and its preview (phase 10 §7.17, D328, mockup 33e version 24).

A draft is what the page holds while a member types: the budget's amount per category, the
fixed wants it cancels, the income changes and the one-offs. POST /household-play/preview
answers what the draft does without storing anything; POST /household-play/save writes it.
"""

from uuid import UUID

from pydantic import Field, model_validator

from .allocation import AllocationCategory
from .budget import BudgetLineChange, BudgetSide
from .common import NonNegativeMoney, Schema
from .goal import HouseholdGoal
from .health import YearMonth
from .plan import LEVER_INVALID, BudgetResolution, HouseholdPlan, IncomeChange, OneOff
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
