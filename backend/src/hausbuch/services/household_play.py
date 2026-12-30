"""Haushalt › Durchspielen's preview and save (phase 10 §7.17, D328, mockup 33e version 24).

The page holds a draft (schemas.household_play.PlayDraft): the budget's amount per category,
the fixed wants it cancels, the income changes and the one-offs. Both commands build the levers
the same way (`draft_levers`): the default scenario in force with `income_changes` and
`one_offs` replaced and, when `amounts` is sent, the budget lever as services.fixed_budget
`saved_from` writes it, from the month running today (as POST /household-budget/fixed saves it
without a `from_month`).

- `preview` (POST /household-play/preview) answers the plan, the goal, Durchspielen's effects,
  the draft budget's side and the goal's month for those levers. Reads only: the route runs it
  in a read-only transaction, so nothing is stored (finding 2 of §7.17).
- `save` (POST /household-play/save, „Als Budget übernehmen“) writes, in the command's one
  transaction, a scenario row superseding the default with the income changes and one-offs
  (only when they differ from the default's), then, with `amounts`, the budget through
  services.fixed_budget `save_budget` (its checks and collision question). A refusal writes
  neither.

The goal's month (`goal_month`, finding 4): the goal rule fills `reached_with_budget` only from
the household's spending changes still in play (services.goal `goal_inputs`), and a change on
a budget line is cut from the budget's months (services.plan `budget_guard`); so the month is
`reached_with_budget` only while the goal counts spending changes and one is still in play,
else `reached`, which walks the budget itself (D321).
"""

from dataclasses import replace
from datetime import date
from decimal import Decimal

from sqlalchemy import Connection

from hausbuch.rules.errors import HOUSEHOLD_SCENARIO_BUDGET_INVALID
from hausbuch.rules.plan import spending as SP
from hausbuch.rules.plan.levers import add_months, from_investments
from hausbuch.rules.plan.surplus import ZERO
from hausbuch.schemas.budget import BudgetLineChange, BudgetSide
from hausbuch.schemas.goal import HouseholdGoal
from hausbuch.schemas.health import YearMonth, month_of
from hausbuch.schemas.household import BudgetClass
from hausbuch.schemas.household_play import (
    IncomeMonths,
    PlayDraft,
    PlayPreview,
    PlaySave,
    ReserveRunout,
)
from hausbuch.schemas.plan import (
    FixedBudgetSave,
    HouseholdLevers,
    HouseholdPlan,
    HouseholdScenario,
    HouseholdScenarioCreate,
    SurplusKey,
)

from . import fixed_budget as F
from . import household_scenarios as scenarios
from .context import CommandContext
from .documents import LOCAL_TIME_ZONE
from .errors import RuleViolationError
from .goal import preview_goal
from .health import levers_one_off_codes
from .plan import budget_guard, plan_parts, previewed
from .plan_inputs import PlanInputs
from .play_effects import play_effects

DEFAULT_NAME = "Standard"  # the first default's name, as the screens create it


def _refused(message: str) -> RuleViolationError:
    return RuleViolationError([HOUSEHOLD_SCENARIO_BUDGET_INVALID], message)


def draft_levers(
    conn: Connection,
    today: date,
    draft: PlayDraft,
    inputs: PlanInputs,
) -> tuple[HouseholdScenario | None, HouseholdLevers, F.BudgetReads | None]:
    """The default scenario in force (None: none saved), the levers the save would write for
    `draft` and, when the levers hold a budget, the fixed budget's reads on them (for the
    budget's side). RuleViolationError household_scenario.budget_invalid as POST
    /household-budget/fixed refuses: amounts below three closed months, an amount on a code
    that is not a budget category, a cancelled key that is not a fixed want listed today."""
    row = scenarios.default_scenario(conn)
    base = HouseholdLevers() if row is None else row.levers
    levers = base.model_copy(update=_draft_update(draft))
    if draft.amounts is None and levers.budget is None:
        return row, levers, None
    # the reads on the draft's own levers, as the save's second write reads its first (without
    # a default scenario the save writes one first, with the default levers and the draft's)
    # §7.24 (b) 7, D361: without the goal's need; the preview reads the usual months, the
    # fixed payments and the keeps, never the proposal's goal cut (its goal is preview_goal's)
    if row is None:
        r = replace(F.budget_reads(conn, today, None, inputs, goal=False), levers=levers)
    else:
        typed = row.model_copy(update={"levers": levers})
        r = F.budget_reads(conn, today, typed, inputs, goal=False)
    if r.income is None or r.first is None or r.proposal is None:
        raise _refused("a budget needs three closed months")
    if draft.amounts is None:
        return row, levers, r
    # D658 (decision B): a draft of a budget saved on hh_subscriptions keeps that line
    wrong = F.budget_categories_wrong(draft.amounts, r, F.legacy_keys(base.budget, draft.amounts))
    if wrong:
        raise _refused(f"not a budget category: {', '.join(wrong)}")
    wants = {f.key for f in r.fixed if f.budget_class is BudgetClass.WANT}
    if not set(draft.cancelled) <= wants:
        raise _refused("only a fixed want listed today can be cancelled")
    budget = F.saved_from(r, draft.amounts, month_of(today), cancelled=frozenset(draft.cancelled))
    return row, levers.model_copy(update={"budget": budget}), r


def _draft_update(draft: PlayDraft) -> dict:
    """The levers a draft replaces: the income changes and the one-offs, and (§7.25 (f), D367)
    the planned events and the spread above the reserve when the draft names them."""
    update: dict = {
        "income_changes": list(draft.income_changes),
        "one_offs": list(draft.one_offs),
    }
    if draft.events is not None:
        update["events"] = list(draft.events)
    if draft.above_target_months is not None:
        update["above_target_months"] = draft.above_target_months
    return update


def goal_month(goal: HouseholdGoal | None, levers: HouseholdLevers) -> YearMonth | None:
    """The month the goal is reached on `levers` (the module doc)."""
    if goal is None or goal.goal is None:
        return None
    codes = levers_one_off_codes(levers)
    in_play = budget_guard(SP.in_play(levers.spending_changes, codes), levers, codes)
    choice = goal.choice
    if choice is not None and choice.spending is not None and in_play:
        return goal.reached_with_budget
    return goal.reached


def _sides(
    r: F.BudgetReads, base: HouseholdLevers, levers: HouseholdLevers
) -> tuple[BudgetSide | None, BudgetSide | None, list[BudgetLineChange]]:
    """The draft budget's side, the side it is compared with (the saved budget, else the usual
    month as a budget) and each line that differs, as GET /household-budget/fixed counts a
    budget (its `sides`); none without a budget in the draft."""
    if levers.budget is None:
        return None, None, []
    assert r.proposal is not None and r.first is not None
    after = F.counted(r, levers.budget)
    before = F._usual(r.proposal, r.first) if base.budget is None else F.counted(r, base.budget)
    return (
        F._side(r, after),
        F._side(r, before),
        F._changes(r, before, after, all_lines=False),
    )


def preview(conn: Connection, today: date, draft: PlayDraft) -> PlayPreview:
    """POST /household-play/preview (the module doc). Reads only: no row, no event."""
    inputs = PlanInputs(conn, today)
    row, levers, r = draft_levers(conn, today, draft, inputs)
    base = HouseholdLevers() if row is None else row.levers
    # one call's reads for every part (§7.19 (b) 7); the effects' adopt-preview is not shown
    # (preview_plan's own two steps, so the plan's parts are at hand for the events, §7.25)
    previewed_row, reads = previewed(conn, today, levers, None, inputs)
    plan, parts = plan_parts(conn, today, previewed_row, levers, reads, inputs)
    goal = preview_goal(conn, today, levers, inputs=inputs) if levers.goal is not None else None
    effects = play_effects(conn, today, levers, inputs=inputs, adopt=False)
    after, before, changes = (None, None, []) if r is None else _sides(r, base, levers)
    if any(c.fixed_key is not None for c in changes):
        from .payee_names import display_payee_names, named_budget_changes
        from .recurring import recurring_found

        names = display_payee_names(inputs, today)
        if names:
            changes = named_budget_changes(changes, recurring_found(inputs, today).series, names)
    # §7.25: the levers the walk read, with the planned events in (the stored ones without)
    walked = levers if parts is None or parts.walked_levers is None else parts.walked_levers
    events = None
    if levers.events:
        from .household_events import people, view

        events = view(plan, parts, levers, people(conn, today), today)
    return PlayPreview(
        plan=plan,
        goal=goal,
        effects=effects,
        budget=after,
        budget_before=before,
        changes=changes,
        goal_reached=goal_month(goal, levers),
        income_months=income_months(plan, walked, after),
        reserve_runout=reserve_runout(plan, walked),
        events=events,
    )


def _mean_income(plan: HouseholdPlan) -> Decimal | None:
    return None if plan.surplus is None else plan.surplus.amount(SurplusKey.MEAN_INCOME)


def _income_at(mean: Decimal, levers: HouseholdLevers, month: str) -> Decimal:
    """The month's income as the walk counts it (rules/plan/levers.py `month_at`)."""
    return mean + sum(
        (
            c.monthly_net
            for c in levers.income_changes
            if c.from_month <= month and (c.to_month is None or month <= c.to_month)
        ),
        ZERO,
    )


def income_months(
    plan: HouseholdPlan, levers: HouseholdLevers, budget: BudgetSide | None
) -> list[IncomeMonths]:
    """§7.19 (b) 5, D338: per stretch of months in which the same income changes are in force
    (cut at every change's first month and the month after its last), the income then and,
    with a budget, the planned saving (income − the budget's total)."""
    mean = _mean_income(plan)
    changes = levers.income_changes
    if mean is None or not changes:
        return []
    cuts = sorted(
        {c.from_month for c in changes}
        | {add_months(c.to_month, 1) for c in changes if c.to_month is not None}
    )
    out = []
    for k, start in enumerate(cuts):
        if not any(
            c.from_month <= start and (c.to_month is None or start <= c.to_month) for c in changes
        ):
            continue
        end = add_months(cuts[k + 1], -1) if k + 1 < len(cuts) else None
        income = _income_at(mean, levers, start)
        out.append(
            IncomeMonths(
                from_month=start,
                to_month=end,
                income=income,
                saving=None if budget is None else income - budget.total,
            )
        )
    return out


def reserve_runout(plan: HouseholdPlan, levers: HouseholdLevers) -> ReserveRunout | None:
    """§7.19 (b) 5, Q-O208: the month the walk uses the reserve up and that month's flows, from
    the plan's own months (None when the reserve lasts, or the month lies past them)."""
    used_up = None if plan.projection is None else plan.projection.used_up
    mean = _mean_income(plan)
    reserve = plan.reserve
    if used_up is None or mean is None or reserve is None:
        return None
    month = next((m for m in plan.months if m.month == used_up), None)
    if month is None:
        return None
    income = _income_at(mean, levers, used_up)
    one_offs = sum(
        (o.amount for o in levers.one_offs if o.month == used_up and not from_investments(o)),
        ZERO,
    )
    plans = sum(plan.plans_monthly.values(), ZERO)
    # §7.19 (c), D339: the walk's own pause that month, when it ran in „Notfallmodus“
    pause = next((e for e in plan.projection.emergency if e.month == used_up), None)
    paused_plans = ZERO if pause is None else pause.paused_plans
    paused_wants = ZERO if pause is None else pause.paused_wants
    buffer = ZERO if pause is not None else month.free - month.investable
    reaches = month.free + paused_wants - buffer
    return ReserveRunout(
        month=used_up,
        target=reserve.target,
        target_months=reserve.target_months,
        need=reserve.need,
        income=income,
        # what the walk spends that month (the budget or the usual month, with its changes)
        spending=income + month.flat + one_offs - month.free,
        flat=month.flat,
        one_offs=one_offs,
        free=month.free,
        buffer=buffer,
        investable=reaches,
        plans=plans,
        loss=plans - paused_plans - reaches,
        emergency=pause is not None,
        paused_plans=paused_plans,
        paused_wants=paused_wants,
    )


def save(ctx: CommandContext, data: PlaySave) -> HouseholdScenario:
    """POST /household-play/save (the module doc): the default scenario in force after the
    writes (the row in force when nothing differs). RuleViolationError as POST
    /household-scenarios and POST /household-budget/fixed refuse; BudgetCollisionError
    household_scenario.budget_collision for a collision `resolutions` leaves open. Nothing is
    written then (one transaction)."""
    scenarios._lock(ctx)
    row = scenarios.default_scenario(ctx.conn)
    base = HouseholdLevers() if row is None else row.levers
    levers = base.model_copy(update=_draft_update(data))
    if row is None or levers != base:
        scenarios.create_scenario(
            ctx,
            HouseholdScenarioCreate(
                name=DEFAULT_NAME if row is None else row.name,
                is_default=True,
                levers=HouseholdLevers.model_validate(levers.model_dump(mode="json")),
                supersedes_id=None if row is None else row.id,
            ),
        )
    if data.amounts is not None:
        today = ctx.now.astimezone(LOCAL_TIME_ZONE).date()
        F.save_budget(
            ctx,
            FixedBudgetSave(
                amounts=data.amounts,
                from_month=month_of(today),
                cancelled=list(data.cancelled),
                resolutions=data.resolutions,
            ),
        )
    # §7.25 (f), D367: the followed plan adopted again on the events (kept when nothing moved)
    if row is not None and (
        base.events != levers.events or base.above_target_months != levers.above_target_months
    ):
        from .household_events import readopt

        readopt(ctx)
    saved = scenarios.default_scenario(ctx.conn)
    assert saved is not None  # written above when none was in force
    return saved
