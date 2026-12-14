"""Phase 10 §7.60 (D671, Luis 14 Dec 2026: „split the old budget automatically“): the one-time
split of a saved fixed budget when Drogerie left Lebensmittel for a group of its own.

Until D671 the drugstore's budget key was `hh_groceries` (rules/budget/fixed_budget.py
`category_of`: a code is budgeted under its group's code), so a budget saved before it holds one
Lebensmittel line sized with the drugstore's spending and no Drogerie line. Read after D671 that
budget would count the drugstore twice: inside the Lebensmittel amount and once more at its usual
month as a category with spending and no line (`FB.unlined`, review 3 Dec 2026). `split_drugstore`
writes each such budget again with a Drogerie line taken out of the Lebensmittel line:

- **Which budgets**: every household scenario in force whose budget gives `hh_groceries` an
  amount and `hh_drugstore` none, where the drugstore's class is the Lebensmittel line's (a
  drugstore a household moved to the wants had its own key before D671 too, so nothing of it
  sits on the Lebensmittel line).
- **The split**: Drogerie = min(the drugstore's usual month as today's proposal computes it,
  the Lebensmittel amount); Lebensmittel = its amount − Drogerie. Every other line, the fixed
  payments, `from_month`, `income_at_save`, `saving_at_save` and `dismissed` stay, so the total
  and the planned saving do not change. A budget whose drugstore has no usual month (no
  drugstore spending in the window, or fewer than three closed months) is left as it is: there
  is nothing to take out, and a later drugstore payment counts at its usual month as any
  category without a line.
- **The write**: one new row superseding the scenario (append-only, principle 4: the old row
  stays in the history), through services.household_scenarios.create_scenario as a budget
  writer, with its `household_scenario.created` event; the caller's actor names the split
  (`cli:budget-split-drugstore`). A second run finds every split budget holding a Drogerie line
  and writes nothing.

Run once per workspace after the deploy (`hausbuch budget-split-drugstore`).
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from hausbuch.rules.budget.budget import class_of
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.plan import HouseholdLevers, HouseholdScenario, HouseholdScenarioCreate

from . import household_scenarios as scenarios
from .context import CommandContext
from .documents import LOCAL_TIME_ZONE
from .fixed_budget import budget_reads
from .health import levers_one_off_codes
from .plan_inputs import PlanInputs

ZERO = Decimal("0.00")


@dataclass(frozen=True)
class DrugstoreSplit:
    """One budget the split looked at: `written_id` the new row (None when left as it is, with
    `left_because`); the Lebensmittel line before and after, the Drogerie line and the total
    (the same before and after)."""

    scenario_id: UUID
    name: str
    is_default: bool
    groceries_before: Decimal
    groceries_after: Decimal
    drugstore: Decimal
    total: Decimal
    written_id: UUID | None = None
    left_because: str | None = None


def split_drugstore(ctx: CommandContext) -> list[DrugstoreSplit]:
    """The split of the module doc for every scenario in force, oldest first; the budgets
    already split (or without a Lebensmittel line) are not listed."""
    scenarios._lock(ctx)
    today = ctx.now.astimezone(LOCAL_TIME_ZONE).date()
    out: list[DrugstoreSplit] = []
    for row in scenarios.list_scenarios(ctx.conn):
        budget = row.levers.budget
        if budget is None or C.HH_GROCERIES not in budget.amounts:
            continue
        if C.HH_DRUGSTORE in budget.amounts:
            continue  # on today's keys (split already, or saved after D671)
        out.append(_split(ctx, today, row))
    return out


def _split(ctx: CommandContext, today: date, row: HouseholdScenario) -> DrugstoreSplit:
    budget = row.levers.budget
    assert budget is not None
    groceries = budget.amounts[C.HH_GROCERIES]
    seen = DrugstoreSplit(
        scenario_id=row.id,
        name=row.name,
        is_default=row.is_default,
        groceries_before=groceries,
        groceries_after=groceries,
        drugstore=ZERO,
        total=budget.total,
    )
    overrides = row.levers.budget_class_overrides
    codes = frozenset(levers_one_off_codes(row.levers))
    if class_of(C.HH_DRUGSTORE, overrides, codes) is not class_of(C.HH_GROCERIES, overrides, codes):
        return _left(seen, "drugstore in another class: it had its own line before D671")
    r = budget_reads(ctx.conn, today, row, PlanInputs(ctx.conn, today), goal=False)
    if r.proposal is None:
        return _left(seen, "fewer than three closed months: no usual month")
    usual = next((c.usual for c in r.proposal.categories if c.key is C.HH_DRUGSTORE), ZERO)
    if usual <= 0:
        return _left(seen, "no drugstore spending in the window: nothing to take out")
    drugstore = min(Decimal(usual).quantize(ZERO), groceries)
    amounts = {**budget.amounts, C.HH_GROCERIES: groceries - drugstore, C.HH_DRUGSTORE: drugstore}
    split = budget.model_copy(update={"amounts": amounts})
    assert split.total == budget.total
    levers = HouseholdLevers.model_validate(
        row.levers.model_copy(update={"budget": split}).model_dump(mode="json")
    )
    written = scenarios.create_scenario(
        ctx,
        HouseholdScenarioCreate(
            name=row.name, is_default=row.is_default, levers=levers, supersedes_id=row.id
        ),
        budget=True,
    )
    return DrugstoreSplit(
        scenario_id=row.id,
        name=row.name,
        is_default=row.is_default,
        groceries_before=groceries,
        groceries_after=groceries - drugstore,
        drugstore=drugstore,
        total=split.total,
        written_id=written.id,
    )


def _left(seen: DrugstoreSplit, why: str) -> DrugstoreSplit:
    return DrugstoreSplit(**{**seen.__dict__, "left_because": why})
