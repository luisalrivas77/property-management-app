"""The household goal's figures, word and routes (docs/phases/phase-10.md §7.9 (d), §7.11 (b),
(c); D289, D298, D301–D303). Pure functions over the one month walk of rules/plan/projection
(D301); nothing here calls a model, and nothing proposes a goal, a date, an amount, a rate or
a product (D247, D251, D289 (1)).

- „Heute im Monat“ is the mean monthly saved over the closed window (phase 9's household
  month), passed in.
- The value at a month comes from the walk: the net worth for a net-worth goal, the reserve
  row for a sum saved and a reserve in months; a reserve goal's target is its months × the
  monthly need, and it is walked with nothing moved out of the reserve (no split), since the
  reserve itself is what it counts.
- „Nötig im Monat“ (D302) = Heute + the smallest whole-euro extra which, added to each
  month's „Anlegbar“ from next month to the due month, makes the walk reach the target at the
  due month; found by bisection between 0 and the mean income, with growth; none above it.
  Route 2 „Mehr anlegen“ is that extra (found without the income's limit) and never decides
  the word.
- Route 4, the spending scenarios: each cuts, from next month to the due month, the extra ÷
  (1 − buffer) rounded up to the cent, one cent more when a buffer is kept (phase 9 keeps the
  buffer back from every positive free month, so a cut reaches the walk only at 1 − buffer).
  Each cut code gives the same share of its mean, rounded up to the cent; when the codes
  cannot give the cut, each goes to 0 and the rest is named. It closes the gap when the walk
  with its spending changes reaches the target by the due month.
- „Ausgewogener Weg“ (D302), shown first whenever the walk without change misses: half the
  extra (rounded up to the cent) cut from the wants by their means, each want cut at most to
  half its mean, or with the household's wants target to that share of the income (the room
  Σ wants − target × income shared by the means, each part to the cent down); then the saving
  extra = the smallest whole euro that with those cuts reaches the target, within the mean
  income; what the limit left open moves to saving and is named.
- Route 3 „Mehr Rendite“ (§7.11 (c) 3, D310 amended; rules/goal/history): the one yearly
  return for funds and crypto together that reaches the target by the due month on the walk
  with nothing else changed, smallest to 0.1 % between −50 % and +100 % (by bisection),
  against every window of the goal's months left in whole years in the invested mix's
  history (the reference series in euros), with the median, the best and N of M reached.
  Not offered in `generic` mode (D289), for a goal that is not a net worth, with nothing
  invested and no split, without the funds series, or on a history covering under half of
  the invested value; out of range above +100 %. Under 5 windows it is thin. Since §7.11 (i)
  (D311) it never decides the word and the balanced route always walks the typed rates.
- „Eigene Wahl“ (D289 (3)) is the household's own spending in play (D263) on the Ziel tab; once
  adopted with `goal_choice.spending = own`, it is read like any adopted budget.
- The path (§7.11 (i), D311; rules/goal/path.py): „Auf Kurs“ when the walk without change, or
  with the budget the household adopted, reaches the target by the due month; step 1, the
  smallest whole-euro extra within the room (the ceiling less Anlegbar) at the typed rates;
  step 2 (own use, a net-worth goal), the return needed with the whole room, reached in at
  least half of the windows of the invested mix's history. The word is the path's state:
  on_track „Auf Kurs“, doable_rates and doable_return „Machbar“, ambitious „Ehrgeizig“
  (never adoptable), hardly „Kaum erreichbar“ with the why. Route 4 and route 3 are still
  shown and decide nothing (amends D303).
- A property without a default scenario is kept (D301 (a) 5); the answer names that
  assumption with the link that replaces it.
"""

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

from hausbuch.rules.budget import fixed_budget as FB
from hausbuch.rules.household.taxonomy import FALLBACK_CODES, fallback_of
from hausbuch.rules.plan.levers import add_months, month_at, months_after
from hausbuch.rules.plan.spending import mean_of, playable
from hausbuch.rules.plan.surplus import ZERO
from hausbuch.schemas.advice import AdviceMode
from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.goal import (
    GoalAssumption,
    GoalBalanced,
    GoalBudget,
    GoalIssue,
    GoalMoreReturn,
    GoalMoreSaving,
    GoalPath,
    GoalPathAdopted,
    GoalPathWhy,
    GoalPoint,
    GoalReferenceSource,
    GoalRouteReason,
    GoalSale,
    GoalScenario,
    GoalTracked,
    GoalTrackedPoint,
    GoalUnreachable,
    GoalWord,
    HouseholdGoal,
)
from hausbuch.schemas.health import HealthTodo
from hausbuch.schemas.household import BudgetClass
from hausbuch.schemas.plan import (
    ADOPTABLE_STATES,
    Goal,
    GoalChoice,
    GoalKind,
    GoalPathState,
    GoalSpending,
    PlanClass,
    SpendingChange,
)

from . import history as H
from . import path as PA
from .walk import Projection, Walk, last_month, walk, walk_at

CENT = Decimal("0.01")
TENTH = Decimal("0.1")
# Where a property's default scenario is made (Anlagen › Immobilie, D288).
PROPERTY_SCENARIO_HREF = "/assets?tab=immobilie"
# Route 2's extra, found without the income's limit, stops looking here (a goal no saving
# reaches within the walk).
EXTRA_CEILING = Decimal(10) ** 9


@dataclass(frozen=True)
class GoalInputs:
    """What the goal is computed from. `projection` is None when phase 9's projection has
    to-dos (`todos`); `code_means` are the plan's per-code means (rules/plan/spending), and
    `classes` each code's class as the Budget shows it (D272, the household's moves too)."""

    today: date
    goal: Goal
    choice: GoalChoice | None
    heute: Decimal
    value_today: Decimal  # the net worth today, or the reserve accounts today
    need: Decimal  # the reserve's monthly need (D238)
    code_means: Mapping[AllocationCategory, Decimal]
    classes: Mapping[AllocationCategory, BudgetClass]
    household_changes: Sequence[SpendingChange]  # the default scenario's spending changes
    projection: Projection | None
    todos: Sequence[HealthTodo] = ()
    mean_income: Decimal = ZERO  # the window's mean income, the bisection's upper end (D302)
    wants_max: Decimal | None = None  # the household's wants target, % of income (D274)
    mode: AdviceMode = AdviceMode.OWN_USE
    # Route 3 (D310 amended): today's invested values and the reference series in euros
    invested: H.Invested = H.Invested()
    history: H.History = H.History()
    # „Jetzt anlegen“: the plan's money above the reserve target today (D301, GET
    # /household-plan's `above_target`), which the walk invests in its first month
    above_target: Decimal | None = None
    # §7.15 „The plan reads the proposal“ (4 Dec 2026): what the fixed budget's proposal reads
    # besides the code means (the fixed payments the Budget lists, the references for the
    # household's type, the class moves, the one-off codes); the plan's cut is that proposal
    budget_basis: FB.Basis = FB.Basis()


def none_set() -> HouseholdGoal:
    """Without a goal the card reads „Ziel festlegen“."""
    return HouseholdGoal(word=GoalWord.NONE)


def current_month(today: date) -> str:
    return f"{today.year:04d}-{today.month:02d}"


def target_of(goal: Goal, need: Decimal) -> Decimal:
    """Euros: a reserve goal's months × the monthly need, to the cent."""
    if goal.kind is GoalKind.RESERVE_MONTHS:
        return (goal.target * need).quantize(CENT, ROUND_HALF_UP)
    return goal.target


def smaller_months(goal: Goal, due_value: Decimal, need: Decimal) -> Decimal | None:
    """Phase 10 §7.14 (4 Dec 2026): a reserve goal's „Kleineres Ziel“ in months, the reserve at
    the due month ÷ the monthly need, rounded down to a half month; None for another goal,
    without a need, below half a month, or at the goal's own months and above."""
    if goal.kind is not GoalKind.RESERVE_MONTHS or need <= 0:
        return None
    months = Decimal(math.floor(Fraction(due_value) / Fraction(need) * 2)) / 2
    if months < Decimal("0.5") or months >= goal.target:
        return None
    return months.quantize(Decimal("0.1"))


def value_of(goal: Goal, month) -> Decimal:
    return month.net_worth if goal.kind is GoalKind.NET_WORTH else month.reserve


PERCENT_CAP = Decimal("999999.9")


def percent(value: Decimal, target: Decimal) -> Decimal:
    if target <= 0:
        return Decimal("0.0")
    share = max(ZERO, value) * 100 / target
    # a display share: a tiny target (1 €) would pass the schema's 7 integer digits
    return min(share.quantize(TENTH, ROUND_HALF_UP), PERCENT_CAP)


def reached_in(goal: Goal, w: Walk, target: Decimal, until: str | None = None) -> str | None:
    """The first walked month at or above the target (up to `until`), else None."""
    for m in w.months:
        if until is not None and m.month > until:
            return None
        if value_of(goal, m) >= target:
            return m.month
    return None


def household_goal(i: GoalInputs, routes: bool = True) -> HouseholdGoal:
    """The goal's answer for `i`. `routes` False (phase 10 §7.31 (a), D408): without route 3,
    the scenarios and the balanced route, which nothing else in the answer reads, for a caller
    that reads only the word, the path and route 2's extra (the fixed budget's measured goal,
    services.fixed_budget `_goal_extra`); every field it keeps is the full answer's."""
    goal = i.goal
    head = {"goal": goal, "choice": i.choice}
    if goal.kind is GoalKind.RESERVE_MONTHS and i.need <= 0:
        return HouseholdGoal(word=None, issue=GoalIssue.NO_NEED, **head)
    target = target_of(goal, i.need)
    known = {
        **head,
        "target": target,
        "value_today": i.value_today,
        "percent": percent(i.value_today, target),
        "heute": i.heute,
    }
    left = months_after(current_month(i.today), goal.year_end)
    if left <= 0:
        return HouseholdGoal(word=None, issue=GoalIssue.DUE_PASSED, **known)
    known["months_left"] = left
    p = i.projection
    if p is None:
        return HouseholdGoal(word=None, issue=GoalIssue.NO_PROJECTION, todos=list(i.todos), **known)
    if goal.kind is not GoalKind.NET_WORTH:
        p = replace(p, split=None)  # the reserve itself is counted: nothing moves out of it
    if goal.year_end > last_month(p):  # forty years after the newest closed month
        return HouseholdGoal(word=None, issue=GoalIssue.BEYOND_PROJECTION, **known)
    known["assumptions"] = _assumptions(p)
    known["walk_monthly"] = walk_monthly(p)
    known["walk_rate"] = PA.typed_rate(p.levers, p.split)
    as_is = walk(p)
    due = as_is.at(goal.year_end)
    if due is None:  # the reserve runs out on the way
        return HouseholdGoal(word=None, issue=GoalIssue.USED_UP, used_up=as_is.used_up, **known)
    projected = value_of(goal, due)
    # §7.13 (d) 8 (D316): reached at any month-end of the goal's year counts, up to 31 December;
    # a goal reached in its year and below the target again by December is on track, so it
    # needs no extra, no route and no cut
    in_year = any(
        value_of(goal, m) >= target
        for m in as_is.months
        if m.month[:4] == goal.year_end[:4] and m.month <= goal.year_end
    )
    short = projected < target and not in_year
    first = add_months(current_month(i.today), 1)
    # Review 3 Dec 2026 (Luis: „the goal triggers the calculation of the budget“): the plan
    # and the routes always start from the real months, never from a saved budget; the word
    # (on track or not) reads the saved budget's walk (D321)
    real = real_months(p)
    reaches_real = _reaches(i, real, target, first)
    # Phase 10 §7.19 (a) 1, D336: route 2's extra on the real months too (it was measured on
    # the saved budget's walk and then added to the real months' figure), and „Nötig im
    # Monat“ in the plan's unit (D332): Anlegbar + the extra, what is invested a steady month
    extra = _smallest(lambda e: reaches_real(e, ()), EXTRA_CEILING, grow=True) if short else ZERO
    rb = real.basis
    anlegbar = PA.anlegbar_of(
        rb.mean_income, rb.mean_regular_spending, rb.mean_rental_cash, rb.buffer_percent
    )
    noetig = None if extra is None or extra > i.mean_income else anlegbar + extra
    known |= {
        "projected": projected,
        "short_at_due": target - projected if short else None,
        "sales": _sales(p),
        "noetig": noetig,
        "reached": reached_in(goal, as_is, target),
        "used_up": as_is.used_up,
        "more_saving": None if extra is None else GoalMoreSaving(extra=extra, noetig=noetig),
    }
    if routes:
        more_return, _median = _more_return(i, p, target, left)
        known["more_return"] = more_return
    with_budget = None
    if i.choice is not None and i.choice.spending is not None and i.household_changes:
        adopted = walk(p, i.household_changes, until=goal.year_end)
        with_budget = reached_in(goal, adopted, target, until=goal.year_end)
        if with_budget is None:  # the adopted budget is walked to the due month only
            with_budget = reached_in(goal, walk(p, i.household_changes), target)
    elif (
        i.choice is not None
        and i.choice.spending is not None
        and p.basis.planned_spending is not None
    ):
        # Phase 10 §7.18 (m) (5 Dec 2026): a choice adopted as a fixed budget (§7.15) holds no
        # spending change on the budget's lines (services.plan `budget_guard`), and the walk
        # `as_is` already counts the saved budget (D321): reached with the budget is `reached`
        with_budget = known["reached"]
    known["reached_with_budget"] = with_budget
    on_track = not short or (with_budget is not None and with_budget <= goal.year_end)
    scenarios: list[GoalScenario] = []
    balanced_walk: Walk | None = None
    if short and routes:
        scenarios = _scenarios(i, real, target, extra, first)
        # D311: one growth assumption for every goal, the typed rates (route 3 is shown beside)
        bp, balanced = real, _balanced(i, reaches_real, extra, first)
        if balanced is not None and balanced.saving_extra is not None:
            balanced_walk = walk(
                bp,
                balanced.spending_changes,
                until=goal.year_end,
                extra=balanced.saving_extra,
                extra_from=first,
            )
            balanced = balanced.model_copy(
                update={"reached": reached_in(goal, balanced_walk, target, goal.year_end)}
            )
        known["balanced"] = balanced
    known["path"] = _path(goal, as_is, balanced_walk)
    plan = _plan_path(i, real, target, left, on_track, reaches_real, first)
    known["goal_path"] = plan
    word = WORD_OF[plan.state]
    unreachable = (
        GoalUnreachable(later=known["reached"], reaches_by_due=projected)
        if word is GoalWord.HARDLY
        else None
    )
    return HouseholdGoal(word=word, scenarios=scenarios, unreachable=unreachable, **known)


# --- The path (§7.11 (i), D311) -------------------------------------------------------------

WORD_OF = {
    GoalPathState.ON_TRACK: GoalWord.ON_TRACK,
    GoalPathState.DOABLE_RATES: GoalWord.FEASIBLE,
    GoalPathState.DOABLE_RETURN: GoalWord.FEASIBLE,
    GoalPathState.AMBITIOUS: GoalWord.AMBITIOUS,
    GoalPathState.HARDLY: GoalWord.HARDLY,
}


def _plan_path(
    i: GoalInputs,
    p: Projection,
    target: Decimal,
    left: int,
    on_track: bool,
    reaches: "Reaches",
    first: str,
) -> GoalPath:
    """Step 1 at the typed rates within the room, else step 2 the return needed with the whole
    room against the invested mix's history, else why (rules/goal/path.py)."""
    b = p.basis
    net = wants_net(i)
    # `p` holds the real months (`real_months`): a saved budget is never the plan's base.
    # §7.15 „The plan reads the proposal“ (4 Dec 2026): the room, the wants kept and every cut
    # are the fixed budget's proposal (rules/budget/fixed_budget.py `plan_room`, `plan_cut`)
    regular = b.mean_regular_spending
    basis = i.budget_basis
    cats = basis.categories(i.code_means)
    room = FB.basis_room(regular, cats, basis, b.buffer_percent)  # with the keeps (D331)

    def cut_for(extra: Decimal) -> FB.BudgetProposal | None:
        return FB.plan_cut(b.mean_income, regular, cats, basis, extra, b.buffer_percent)

    at_room = cut_for(room)
    kept = FB.usual_wants(cats, basis.fixed) if at_room is None else FB.wants_of(at_room)
    ceiling = PA.ceiling_at(
        b.mean_income, regular, b.mean_rental_cash, i.need, kept, room, b.buffer_percent
    )
    anlegbar = PA.anlegbar_of(b.mean_income, regular, b.mean_rental_cash, b.buffer_percent)
    typed = PA.typed_rate(p.levers, p.split)
    now = PA.above_target_split(i.above_target, p.split, p.target)
    head = {
        "ceiling": ceiling,
        "anlegbar": anlegbar,
        "room": room,
        "typed_rate": typed,
        "above_target": None if now is None else i.above_target,
        "above_target_depot": None if now is None else now[0],
        "above_target_crypto": None if now is None else now[1],
    }
    plans = {c: sum((x.monthly for x in p.plans if x.asset_class is c), ZERO) for c in PlanClass}

    def figures(
        monthly: Decimal | None, cut: FB.BudgetProposal | None, return_needed
    ) -> PA.PlanFigures:
        return PA.PlanFigures(
            monthly=monthly,
            split=p.split,
            target=p.target,
            plans_depot=plans[PlanClass.DEPOT],
            plans_crypto=plans[PlanClass.CRYPTO],
            above_target=i.above_target,
            cuts=_budgets(cut, basis),
            wants_net=net,
            ceiling=ceiling,
            wants_max=i.wants_max,
            return_needed=return_needed,
            reserve_start=p.reserve_start,
            # on track the path's walk counts on the adopted budget (`_path_walk`)
            adopted_budget=on_track and i.choice is not None and i.choice.spending is not None,
        )

    step: dict = {}
    if on_track:
        state, extra = GoalPathState.ON_TRACK, ZERO
    else:
        extra = _smallest(lambda e: reaches(e, ()), Decimal(math.floor(room)))
        state = GoalPathState.DOABLE_RATES
    if extra is None:  # step 1 misses within the room
        state, step = _step_2(i, p, target, left, room, first)
        extra = room if state is GoalPathState.DOABLE_RETURN else None
    if extra is None:
        due = i.goal.year_end
        with_room = walk(p, extra=room, extra_from=first)
        month = with_room.at(due)
        due_value = ZERO if month is None else value_of(i.goal, month)
        why = GoalPathWhy(
            due_value=due_value,
            reached=reached_in(i.goal, with_room, target),
            smaller_months=smaller_months(i.goal, due_value, i.need),
        )
        # „Was ihr tun müsst“ without a path: the whole room (the wants cut for it) at the
        # return needed when step 2 names one, else at the typed rates (the why's walk)
        needed = step.get("return_needed")
        reached = why.reached
        if needed is not None:
            at = walk(_at_rate(p, needed), until=due, extra=room, extra_from=first)
            reached = reached_in(i.goal, at, target)
        return GoalPath(
            state=state,
            adoptable=False,
            why=why,
            actions=PA.actions_of(figures(anlegbar + room, at_room, needed)),
            plan_reached=reached,
            **head,
            **step,
        )
    cut = at_room if extra == room else cut_for(extra)
    due = i.goal.year_end

    def kept_of(proposal: FB.BudgetProposal | None) -> Decimal:
        return FB.usual_wants(cats, basis.fixed) if proposal is None else FB.wants_of(proposal)

    budgets = _budgets(cut, basis)
    path = GoalPath(
        state=state,
        extra=extra,
        monthly=anlegbar + extra,
        rate=typed if step.get("return_needed") is None else step["return_needed"],
        wants_budget=budgets,
        # the proposal's wants, as the tracking reads a saved budget (FB.class_sums); without
        # a cut the usual months'
        wants_budget_total=kept_of(cut),
        # one per category cut, at its budget (the line's whole month, D263)
        spending_changes=[
            SpendingChange(code=x.code, monthly=x.budget, from_month=first, to_month=due)
            for x in budgets
        ],
        cancelled_fixed=[] if cut is None else [f.key for f in cut.fixed if f.cancelled],
        adoptable=True,
        **head,
        **step,
    )
    w = _path_walk(i, path)
    return path.model_copy(
        update={
            "actions": PA.actions_of(figures(path.monthly, cut, step.get("return_needed"))),
            "plan_reached": None if w is None else reached_in(i.goal, w, target),
        }
    )


def _budgets(cut: "FB.BudgetProposal | None", basis: FB.Basis) -> list[GoalBudget]:
    """The want categories the plan's proposal lowers, keyed as Monat lists them (Q-O197):
    its usual month with its fixed wants (`mean`) and the budget (`budget`)."""
    if cut is None:
        return []
    return [
        GoalBudget(code=x.key, budget_class=BudgetClass.WANT, mean=x.before, budget=x.after)
        for x in FB.want_lines(cut, basis)
    ]


def path_months(i: GoalInputs, path: GoalPath) -> tuple[tuple[str, Decimal], ...]:
    """The path's walk to the due month, (YYYY-MM, net worth) per month, for adopting it
    (§7.11 (i) item 6). Empty without a projection or a path."""
    w = _path_walk(i, path)
    return () if w is None else tuple((m.month, m.net_worth) for m in w.months)


def path_walk(i: GoalInputs, path: GoalPath) -> Walk | None:
    """Phase 10 §7.14 (Ziel's panel 15): the path's walk itself, the one `plan_reached` and
    `path_months` are read from, for its parts (`Walk.parts`). None as `_path_walk`."""
    return _path_walk(i, path)


def adopted_path(path: GoalPath, adopted: GoalPathAdopted) -> GoalPath:
    """Phase 10 §7.24 (b) 1, D356: the path as adopted (its stored state, extra, return needed,
    monthly amount and return) on today's inputs, the path the screens track while it is
    followed and not moved; `_path_walk` reads its state, extra and return needed."""
    return path.model_copy(
        update={
            "state": adopted.state,
            "extra": adopted.extra,
            "monthly": adopted.monthly,
            "rate": adopted.rate,
            "return_needed": adopted.return_needed,
        }
    )


def walked_path(answer: HouseholdGoal) -> GoalPath | None:
    """The path the goal's details walk (§7.24 (b) 1, D356): the adopted one while the answer
    tracks it, else the path as read today."""
    path = answer.goal_path
    if path is None or answer.tracked is None or path.adopted is None:
        return path
    return adopted_path(path, path.adopted)


def tracked_of(i: GoalInputs, path: GoalPath, adopted: GoalPathAdopted) -> GoalTracked:
    """Phase 10 §7.24 (b) 1, D356: the adopted plan's figures and, from one walk at them, its
    month, its value at the due month and the chart's points (the months `_path` draws)."""
    head = {
        "adopted_on": adopted.adopted_on,
        "state": adopted.state,
        "monthly": adopted.monthly,
        "rate": adopted.rate,
    }
    w = _path_walk(i, adopted_path(path, adopted))
    goal = i.goal
    if w is None:
        return GoalTracked(**head)
    target = target_of(goal, i.need)
    due = goal.year_end
    at = w.at(due)
    points = [
        GoalTrackedPoint(month=m.month, value=value_of(goal, m).quantize(CENT, ROUND_HALF_UP))
        for k, m in enumerate(w.months)
        if m.month <= due and (k == 0 or m.month == due or m.month.endswith("-12"))
    ]
    return GoalTracked(
        **head,
        month=reached_in(goal, w, target),
        due_value=None if at is None else value_of(goal, at).quantize(CENT, ROUND_HALF_UP),
        points=points,
    )


def room_ways_out(
    i: GoalInputs, room: Decimal
) -> tuple[str | None, Decimal, Decimal | None] | None:
    """Phase 10 §7.18 (c) 4, D331: with the keeps in force, the two ways out, from the walk of
    the real months with `room` a month from next month at the typed rates (as the why reads
    it): the month the goal is then reached (None beyond the walk), the goal's value at the due
    month, and a reserve goal's months there (`smaller_months`). None without a projection."""
    p = i.projection
    if p is None:
        return None
    if i.goal.kind is not GoalKind.NET_WORTH:
        p = replace(p, split=None)
    real = real_months(p)
    first = add_months(current_month(i.today), 1)
    w = walk(real, extra=room, extra_from=first)
    month = w.at(i.goal.year_end)
    due_value = ZERO if month is None else value_of(i.goal, month)
    later = reached_in(i.goal, w, target_of(i.goal, i.need))
    return later, due_value, smaller_months(i.goal, due_value, i.need)


def need_walk(i: GoalInputs, extra: Decimal) -> Walk | None:
    """Phase 10 §7.14 (Ziel's panel 12): the walk „Nötig im Monat“ is read from, the
    household's projection as it is with `extra` a month from next month to the due month
    (`_reaches` at the extra `more_saving` found), for its parts. None without a projection."""
    p = i.projection
    if p is None:
        return None
    if i.goal.kind is not GoalKind.NET_WORTH:
        p = replace(p, split=None)
    first = add_months(current_month(i.today), 1)
    return walk(p, until=i.goal.year_end, extra=extra, extra_from=first)


def without_one_offs(i: GoalInputs, added_back: Decimal) -> GoalInputs:
    """Phase 10 §7.14 (Ziel's panel 16, 4 Dec 2026): the goal's inputs „ohne Einmaliges“. This
    year's past one-off spending is added back where unspent money would have gone, into the
    reserve: the walk's bank row and its reserve row start higher alike (the walk's bank is
    `start.bank` + the reserve's change from `reserve_start`), so it earns the reserve's rate
    and moves above the reserve target like the rest. The walk then runs without the planned
    one-off spending (negative `one_offs`); planned refunds (positive) stay, since
    „Einmaliges“ means one-off spending. Everything else as it is."""
    p = i.projection
    if p is None:
        return i
    start = replace(p.start, bank=p.start.bank + added_back)
    kept = [one for one in p.levers.one_offs if one.amount > 0]
    levers = p.levers.model_copy(update={"one_offs": kept})
    return replace(
        i,
        projection=replace(
            p, start=start, reserve_start=p.reserve_start + added_back, levers=levers
        ),
    )


def _path_walk(i: GoalInputs, path: GoalPath) -> Walk | None:
    """The path's walk to the due month: step 1 at the typed rates with its extra, step 2 at
    the return needed with the whole room, both without spending changes (the extra is the
    cut, D311); on track with the household's adopted budget when it has one. Off track on
    the real months (`real_months`): the extra is never walked on top of a saved budget."""
    p = i.projection
    if p is None or path.state not in ADOPTABLE_STATES:
        return None
    if path.state is not GoalPathState.ON_TRACK:
        p = real_months(p)
    if i.goal.kind is not GoalKind.NET_WORTH:
        p = replace(p, split=None)
    if path.state is GoalPathState.DOABLE_RETURN:
        assert path.return_needed is not None
        p = _at_rate(p, path.return_needed)
    budget = i.choice is not None and i.choice.spending is not None
    changes = i.household_changes if path.state is GoalPathState.ON_TRACK and budget else ()
    first = add_months(current_month(i.today), 1)
    return walk(p, changes, until=i.goal.year_end, extra=path.extra or ZERO, extra_from=first)


def _step_2(
    i: GoalInputs, p: Projection, target: Decimal, left: int, room: Decimal, first: str
) -> tuple[GoalPathState, dict]:
    """Step 2 (own use, a net-worth goal): route 3's needed return with the whole room."""
    if i.mode is AdviceMode.GENERIC or i.goal.kind is not GoalKind.NET_WORTH:
        return GoalPathState.HARDLY, {}
    years = H.window_years(left)
    # D312: the money still to come is what the walk at the whole room invests
    coming = walk(p, until=i.goal.year_end, extra=room, extra_from=first).invested
    mix = H.mix_of(i.invested, p.split, i.history, years, future=coming)
    if isinstance(mix, H.NoCount):
        return GoalPathState.HARDLY, {}
    products = H.window_products(mix.returns, years)
    needed = _needed_return(i, p, target, room, first)
    reached = None if needed is None else H.reached(needed, products, years)
    shown = {
        "return_needed": needed,
        "window_years": years,
        "windows": len(products),
        "reached_windows": reached,
        "short_history": len(products) < H.THIN_BELOW,
        "years": [min(mix.returns), max(mix.returns)] if mix.returns else None,
        "mix_today_share": mix.today_share,
        "mix_future_share": mix.future_share,
    }
    return PA.step_2_state(reached, len(products)), shown


# --- Route 3 „Mehr Rendite“ -------------------------------------------------------------------

RATE_LOW, RATE_HIGH = -500, 1000  # thousandths: −50 % … +100 % a year


def _at_rate(p: Projection, rate: Decimal) -> Projection:
    """The walk with one yearly rate for funds and crypto (the reserve's own rate kept). Not
    validated: a rate above the typed lever's ±50 % is a calculation here, never a lever."""
    vc = p.levers.value_change.model_copy(update={"depot": rate, "crypto": rate})
    return replace(p, levers=p.levers.model_copy(update={"value_change": vc}))


def _needed_return(
    i: GoalInputs,
    p: Projection,
    target: Decimal,
    extra: Decimal = ZERO,
    first: str | None = None,
) -> Decimal | None:
    """The smallest rate in thousandths that reaches the target at the due month with nothing
    else changed (or with `extra` a month from `first`, the path's step 2); −50 % when even
    that reaches it, None when +100 % does not."""
    due = i.goal.year_end

    def ok(k: int) -> bool:
        # the due month's row alone (§7.31 (b), D410): walk(...).at(due) without the others
        month = walk_at(_at_rate(p, Decimal(k) / 1000), due, extra=extra, extra_from=first)
        return month is not None and value_of(i.goal, month) >= target

    return smallest_rate(ok)


def smallest_rate(ok: Callable[[int], bool]) -> Decimal | None:
    """The smallest yearly rate in thousandths between −50 % and +100 % for which `ok` holds
    (`ok` rising with the rate), by bisection: −50 % when even that holds, None when +100 %
    does not. Route 3's needed return and the property scenario's needed growth."""
    if ok(RATE_LOW):
        return (Decimal(RATE_LOW) / 1000).quantize(H.RETURN_PLACES)
    if not ok(RATE_HIGH):
        return None
    lo, hi = RATE_LOW, RATE_HIGH
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if ok(mid):
            hi = mid
        else:
            lo = mid
    return (Decimal(hi) / 1000).quantize(H.RETURN_PLACES)


def _more_return(
    i: GoalInputs, p: Projection, target: Decimal, left: int
) -> tuple[GoalMoreReturn, Decimal | None]:
    """Route 3 and the rate the balanced route walks at (its median, only when it decides)."""
    if i.mode is AdviceMode.GENERIC:
        return GoalMoreReturn(reason=GoalRouteReason.GENERIC_MODE), None
    if i.goal.kind is not GoalKind.NET_WORTH:  # a sum saved or the reserve: nothing invested
        return GoalMoreReturn(reason=GoalRouteReason.NOTHING_INVESTED), None
    years = H.window_years(left)
    # D312: the money still to come is what the household's own walk invests
    coming = walk(p, until=i.goal.year_end).invested
    mix = H.mix_of(i.invested, p.split, i.history, years, future=coming)
    if isinstance(mix, H.NoCount):
        return GoalMoreReturn(reason=mix.reason, left_out=list(mix.left_out)), None
    products = H.window_products(mix.returns, years)
    median = H.annualised(H.median_of(products), years)
    thin = len(products) < H.THIN_BELOW
    shown = {
        "window_years": years,
        "windows": len(products),
        "median": median,
        "best": H.annualised(max(products), years),
        "thin": thin,
        "left_out": list(mix.left_out),
        "mix_today_share": mix.today_share,
        "mix_future_share": mix.future_share,
        "sources": [
            GoalReferenceSource(
                key=s.key,
                source=s.source,
                url=s.url,
                licence=s.licence,
                attribution=s.attribution,
                read_on=s.read_on,
                first_year=min(s.returns),
                last_year=max(s.returns),
            )
            for s in mix.series
        ],
    }
    needed = _needed_return(i, p, target)
    if needed is None:
        return GoalMoreReturn(reason=GoalRouteReason.OUT_OF_RANGE, **shown), None
    route = GoalMoreReturn(
        available=True,
        needed_return=needed,
        reached_windows=H.reached(needed, products, years),
        verdict=H.verdict_of(needed, products, years),
        **shown,
    )
    return route, None if thin else median


def _sales(p: Projection) -> list[GoalSale]:
    """Each property the walk sells, by its sale year (D301 (a) 4)."""
    return sorted(
        (
            GoalSale(year=f.sale_year, net_proceeds=f.net_proceeds)
            for f in p.flats.values()
            if f.sale_year is not None
        ),
        key=lambda s: s.year,
    )


def _path(goal: Goal, as_is: Walk, balanced: Walk | None) -> list[GoalPoint]:
    """The chart's points up to the due month: the first walked month, each December before
    the due month and the due month, from the walk without change and the balanced route's."""
    due = goal.year_end
    months = [
        m
        for k, m in enumerate(as_is.months)
        if m.month <= due and (k == 0 or m.month == due or m.month.endswith("-12"))
    ]
    out: list[GoalPoint] = []
    for m in months:
        other = None if balanced is None else balanced.at(m.month)
        out.append(
            GoalPoint(
                month=m.month,
                as_is=value_of(goal, m).quantize(CENT, ROUND_HALF_UP),
                balanced=None
                if other is None
                else value_of(goal, other).quantize(CENT, ROUND_HALF_UP),
            )
        )
    return out


def _assumptions(p: Projection) -> list[GoalAssumption]:
    if not any(f.kept for f in p.flats.values()):
        return []
    return [
        GoalAssumption(
            text="Annahme: Wohnung wird behalten, Wert unverändert.",
            action="Szenario anlegen",
            href=PROPERTY_SCENARIO_HREF,
        )
    ]


Reaches = Callable[[Decimal, Sequence[SpendingChange]], bool]


def _reaches(i: GoalInputs, p: Projection, target: Decimal, first: str) -> Reaches:
    """Whether the walk with `extra` a month from next month and the spending `changes` reaches
    the target at the due month."""
    due = i.goal.year_end

    def reaches(extra: Decimal, changes: Sequence[SpendingChange]) -> bool:
        month = walk_at(p, due, changes, extra=extra, extra_from=first)  # §7.31 (b), D410
        return month is not None and value_of(i.goal, month) >= target

    return reaches


def _smallest(fn: Callable[[Decimal], bool], hi: Decimal, grow: bool = False) -> Decimal | None:
    """The smallest whole euro e in [0, hi] with fn(e), fn growing with e; None when fn(hi)
    fails. With `grow`, the upper end starts at 1,000 and doubles up to `hi`."""
    if fn(ZERO):
        return ZERO
    lo = 0  # fn(lo) is false
    top = min(Decimal(1000), hi) if grow else hi
    while not fn(top):
        if not grow or top >= hi:
            return None
        lo = int(top)
        top = min(top * 2, hi)
    up = math.ceil(top)
    while up - lo > 1:
        mid = (lo + up) // 2
        if fn(Decimal(mid)):
            up = mid
        else:
            lo = mid
    return Decimal(up).quantize(CENT)


# --- The spending scenarios ---------------------------------------------------------------


def _scenarios(
    i: GoalInputs, p: Projection, target: Decimal, extra: Decimal | None, first: str
) -> list[GoalScenario]:
    codes = _codes(i)
    if extra is None:  # no saving reaches it within the walk: every code to 0
        wanted = sum(codes.values(), ZERO) + CENT
    else:
        buffer = p.basis.buffer_percent
        wanted = _ceil_cent(Fraction(extra) / (1 - Fraction(buffer) / 100))
        wanted += CENT if buffer > 0 else ZERO
    out = []
    for kind, chosen in (
        (GoalSpending.WANTS_ONLY, {c for c in codes if i.classes[c] is BudgetClass.WANT}),
        (GoalSpending.ALL_EQUAL, set(codes)),
    ):
        out.append(_cut(i, p, target, kind, {c: codes[c] for c in chosen}, wanted, first))
    return out


def walk_monthly(p: Projection) -> Decimal:
    """§7.19 (b) 3, D338: what the walk invests in a steady month, the first walked month (or,
    with a saved budget, its first month when later), without income changes and one-offs
    (rules/plan/levers.py `month_at`), with the spending changes in play."""
    b = p.basis
    first = add_months(b.newest_closed, 1)
    if b.planned_spending is not None and b.planned_from is not None and b.planned_from > first:
        first = b.planned_from
    return month_at(b, months_after(b.newest_closed, first), None).investable


def real_months(p: Projection) -> Projection:
    """The projection on the real months: without a saved budget's total (D321), the base the
    goal's plan and its routes always start from (review 3 Dec 2026)."""
    if p.basis.planned_spending is None:
        return p
    return replace(p, basis=replace(p.basis, planned_spending=None, planned_from=None))


def wants_net(i: GoalInputs) -> Decimal:
    """The want class's net mean: every want code's mean, a refund (negative) and a code
    netting to 0 included, as the Budget's Wünsche line nets them (rules/budget, D273)."""
    return sum((m for c, m in i.code_means.items() if i.classes.get(c) is BudgetClass.WANT), ZERO)


def _codes(i: GoalInputs) -> dict[AllocationCategory, Decimal]:
    # The means hold no one-off code in force (rules/plan/spending.month_spending), so only the
    # structural test is left here (phase 10 D307: a switch decides the one-offs).
    return {c: m for c, m in i.code_means.items() if m > 0 and playable(c, ()) and c in i.classes}


def _balanced(
    i: GoalInputs, reaches: Reaches, extra: Decimal | None, first: str
) -> GoalBalanced | None:
    """„Ausgewogener Weg“: half of the extra from the wants, within their limit, the rest
    saved. The wants can give up only what the want class nets above the wants kept (the
    path's `cuttable`, so refunds booked as wants lower it as the Budget's Wünsche line
    does); that room is shared over the positive want codes by their means, and without a
    wants target no code gives up more than half of its mean (the suggestion)."""
    if extra is None:
        return None
    wants = {c: m for c, m in _codes(i).items() if i.classes[c] is BudgetClass.WANT}
    total = sum(wants.values(), ZERO)
    half = _ceil_cent(Fraction(extra) / 2)
    cuts: dict[AllocationCategory, Decimal] = {}
    if total > 0:
        net = wants_net(i)
        room = PA.cuttable(net, PA.wants_kept(i.mean_income, wants, net, i.wants_max))
        limits = {
            c: _floor_cent(Fraction(room) * Fraction(m) / Fraction(total)) for c, m in wants.items()
        }
        # never more than a code's mean: the net wants can exceed the playable ones (a refund's
        # code, or a code moved to Wünsche that no change can play, counts in the net only)
        limits = {c: min(v, wants[c]) for c, v in limits.items()}
        if i.wants_max is None:
            limits = {c: min(v, _floor_cent(Fraction(wants[c]) / 2)) for c, v in limits.items()}
        for code, mean in wants.items():
            share = _ceil_cent(Fraction(mean) * Fraction(half) / Fraction(total))
            if (cut := min(limits[code], share)) > 0:
                cuts[code] = cut
    cut = sum(cuts.values(), ZERO)
    changes = _changes(i.code_means, cuts, first, i.goal.year_end)
    saving_extra = _smallest(lambda e: reaches(e, changes), i.mean_income)
    return GoalBalanced(
        budgets=[
            GoalBudget(code=c, budget_class=i.classes[c], mean=wants[c], budget=wants[c] - cuts[c])
            for c in sorted(cuts, key=lambda c: c.value)
        ],
        cut=cut,
        saving_extra=saving_extra,
        moved_to_saving=ZERO if saving_extra is None else max(ZERO, saving_extra - half),
        saving=None if saving_extra is None else i.heute + saving_extra,
        closes=saving_extra is not None,
        spending_changes=changes,
    )


def _cut(
    i: GoalInputs,
    p: Projection,
    target: Decimal,
    kind: GoalSpending,
    means: Mapping[AllocationCategory, Decimal],
    wanted: Decimal,
    first: str,
) -> GoalScenario:
    total = sum(means.values(), ZERO)
    cuts: dict[AllocationCategory, Decimal] = {}
    for code, mean in means.items():
        share = (
            mean
            if wanted >= total
            else _ceil_cent(Fraction(mean) * Fraction(wanted) / Fraction(total))
        )
        cuts[code] = min(mean, share)
    given = sum(cuts.values(), ZERO)
    budgets = [
        GoalBudget(code=c, budget_class=i.classes[c], mean=means[c], budget=means[c] - cuts[c])
        for c in sorted(means, key=lambda c: c.value)
    ]
    changes = _changes(i.code_means, cuts, first, i.goal.year_end)
    return GoalScenario(
        kind=kind,
        closes=_closes(i, p, target, changes),
        cut=given,
        rest=max(ZERO, wanted - given) if wanted > total else ZERO,
        saving=i.heute + given,
        budgets=budgets,
        spending_changes=changes,
    )


def _changes(
    code_means: Mapping[AllocationCategory, Decimal],
    cuts: Mapping[AllocationCategory, Decimal],
    first: str,
    due: str,
) -> list[SpendingChange]:
    """D263 planned amounts from `first` to the due month: one per cut code, or one per group
    whose fallback code has spending of its own (a fallback stands for its whole group, and one
    beside its own subcategory is refused, §7.6 (1)); sorted by code."""
    planned_by: dict[AllocationCategory, Decimal] = {}
    for code, cut in cuts.items():
        group = code if code in FALLBACK_CODES else fallback_of(code)
        if group is not None and code_means.get(group, ZERO) > 0:
            planned_by.setdefault(group, mean_of(group, code_means))
            planned_by[group] -= cut
        else:
            planned_by[code] = code_means[code] - cut
    return [
        SpendingChange(code=code, monthly=amount, from_month=first, to_month=due)
        for code, amount in sorted(planned_by.items(), key=lambda kv: kv[0].value)
    ]


def _closes(
    i: GoalInputs, p: Projection, target: Decimal, changes: Sequence[SpendingChange]
) -> bool:
    w = walk(p, changes, until=i.goal.year_end)
    month = w.at(i.goal.year_end)
    return month is not None and value_of(i.goal, month) >= target


def _ceil_cent(value: Fraction) -> Decimal:
    return (Decimal(math.ceil(value * 100)) / 100).quantize(CENT)


def _floor_cent(value: Fraction) -> Decimal:
    return (Decimal(math.floor(value * 100)) / 100).quantize(CENT)


__all__ = [
    "GoalInputs",
    "current_month",
    "household_goal",
    "none_set",
    "target_of",
]
