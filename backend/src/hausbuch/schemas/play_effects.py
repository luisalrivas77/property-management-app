"""POST /household-plan/play-effects (phase 10 §7.14, mockup 33e version 23): the figures
Haushalt › Durchspielen shows that neither preview serves, read only, so the screen adds no
euros (D269). Computed by services.play_effects from stored data; nothing is written."""

from datetime import date, datetime

from pydantic import Field

from .allocation import AllocationCategory
from .budget import BudgetLineChange, BudgetSide
from .common import Money, Schema
from .health import YearMonth


class AdoptBudgetPreview(Schema):
    """Frames 8, 13 and 13b: the fixed budget before „Als Budget übernehmen“ (the saved one,
    else the usual months of the proposal) and after it, as POST
    /household-budget/fixed/adopt-changes would write it for the typed levers; `changes` the
    lines that differ. `saving` of each side is „Plan = Geplant gespart“."""

    before: BudgetSide
    after: BudgetSide
    changes: list[BudgetLineChange] = Field(default_factory=list)


class ReserveDip(Schema):
    """Frames 3 and 11: the reserve's lowest point on the path with every plan continued (the
    walk of the plan's `paths` row `as_is`) from the month of the first one-off on, and the
    first month after it that is back at the target (None: not within the horizon). `start`
    the reserve today."""

    start: Money
    month: YearMonth
    low: Money
    full_again: YearMonth | None = None


class YearEndDifference(Schema):
    """Frame 12 (and 11): one 31 December of the projection, the saved plan less the typed
    one, split as the projection's change splits (§7.5 (7)): `paid_in_less` paid into the
    savings plans („weniger angelegt“), `on_accounts_less` on the accounts, `return_less` the
    return („Rendite, die darauf fehlt“), `other_less` the flat's value and the loans; the four
    sum to `total_less`."""

    on: date
    paid_in_less: Money
    on_accounts_less: Money
    return_less: Money
    other_less: Money
    total_less: Money


class KeptLineMonths(Schema):
    """Frame 5b: a kept budget line's closed months since the budget's first month, and how
    many of them spent above the line (the judgement GET /household-budget/fixed?month= gives
    for each)."""

    key: AllocationCategory
    over: int = Field(ge=0)
    months: int = Field(ge=0)


class PlayEffects(Schema):
    """`budget` None without a lasting spending change (nothing to fold), where the adopt
    would refuse, or below three closed months; `reserve_dip` None without a one-off or when
    the reserve does not fall in its month; `year_ends` empty without
    a projection; `budget_saved_at` when the saved budget was written (the first row of the
    default scenario's history that holds it), None without one."""

    budget: AdoptBudgetPreview | None = None
    reserve_dip: ReserveDip | None = None
    year_ends: list[YearEndDifference] = Field(default_factory=list)
    budget_saved_at: datetime | None = None
    kept_lines: list[KeptLineMonths] = Field(default_factory=list)
