"""What moved the adopted plan (rules/goal/path.py `moved_reasons`, phase 10 §7.27 (a), D376) and
the paid-in long view split at each plan change (rules/kind_plan.py, §7.27 (b), D379): replays
tests/fixtures/phase10/goal_moved.yaml and kind_plan_parts.yaml. Invented figures only."""

from datetime import date
from decimal import Decimal

import pytest
from fixture_models_goal_moved import Items, MovedCase, PartsCase
from fixture_models_phase10 import load

from hausbuch.rules.goal import path as PA
from hausbuch.rules.kind_plan import EarlierPlan, KindPlanInputs, kind_plan
from hausbuch.schemas.goal import GoalPath
from hausbuch.schemas.plan import GoalPathLever, GoalPathState

MOVED = load("goal_moved")
PARTS = load("kind_plan_parts")


def _items(items: Items | None) -> PA.PlannedItems | None:
    if items is None:
        return None
    return PA.PlannedItems(
        one_offs=tuple(items.one_offs),
        events=tuple(items.events),
        income_changes=tuple(items.income_changes),
    )


def _args(case: MovedCase):
    base = MOVED.base
    adopted = case.adopted or base.adopted
    lever = GoalPathLever(
        adopted_on=date(2026, 12, 1),
        state=adopted.state,
        monthly=adopted.monthly,
        extra=adopted.extra,
        rate=adopted.rate,
        return_needed=adopted.return_needed,
        wants_budget_total=Decimal("1000.00"),
        goal=base.goal,
        value_change=base.value_change,
        anlegbar=adopted.anlegbar,
        room=adopted.room,
        investment_split=base.investment_split,
    )
    t = case.today
    fields = t.model_fields_set
    state = t.state if "state" in fields else adopted.state
    needed = t.return_needed if "return_needed" in fields else adopted.return_needed
    # only the state and the return needed are read of the path today (`needs_moved`)
    path = GoalPath.model_construct(state=state, return_needed=needed)
    return (
        lever,
        t.goal if t.goal is not None else base.goal,
        t.value_change if t.value_change is not None else base.value_change,
        t.anlegbar if t.anlegbar is not None else adopted.anlegbar,
        t.investment_split if "investment_split" in fields else base.investment_split,
        path,
    )


@pytest.mark.parametrize("case", MOVED.cases, ids=lambda c: c.id)
def test_moved_reasons(case: MovedCase) -> None:
    args = _args(case)
    now = _items(case.now_items)
    assert now is not None
    got = PA.moved_reasons(*args, _items(case.then_items), now)
    assert PA.moved(*args) is case.expect.moved
    want = [r.model_dump(mode="json") for r in case.expect.reasons]
    assert [r.model_dump(mode="json") for r in got] == want


@pytest.mark.parametrize("case", MOVED.cases, ids=lambda c: c.id)
def test_reasons_never_change_moved(case: MovedCase) -> None:
    """D376 (4): the reasons are empty exactly when `moved` is false, whatever the items, also
    without the path read today and without the adopting row."""
    lever, goal, vc, anlegbar, split, path = _args(case)
    now = _items(case.now_items)
    assert now is not None
    for p in (path, None):
        for then in (_items(case.then_items), None, PA.PlannedItems()):
            reasons = PA.moved_reasons(lever, goal, vc, anlegbar, split, p, then, now)
            assert bool(reasons) is PA.moved(lever, goal, vc, anlegbar, split, p)


def test_unknown_states_keep_the_old_answer() -> None:
    """Every pair of states `needs_moved` reads: the reasons follow `moved`."""
    case = MOVED.cases[0]
    lever, goal, vc, anlegbar, split, _ = _args(case)
    for adopted in (GoalPathState.DOABLE_RATES, GoalPathState.DOABLE_RETURN):
        stored = lever.model_copy(
            update={
                "state": adopted,
                "return_needed": Decimal("0.080")
                if adopted is GoalPathState.DOABLE_RETURN
                else None,
            }
        )
        for state in GoalPathState:
            for needed in (None, Decimal("0.075"), Decimal("0.095")):
                path = GoalPath.model_construct(state=state, return_needed=needed)
                reasons = PA.moved_reasons(
                    stored, goal, vc, anlegbar, split, path, None, PA.PlannedItems()
                )
                assert bool(reasons) is PA.moved(stored, goal, vc, anlegbar, split, path)


# --- kind_plan_parts.yaml ---------------------------------------------------------------------


def _months(first: str, last: str) -> list[str]:
    y, m = int(first[:4]), int(first[5:])
    out = []
    while f"{y:04d}-{m:02d}" <= last:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def _parts_inputs(case: PartsCase) -> KindPlanInputs:
    from hausbuch.rules.kind_plan import first_month, kind_monthly

    closed = _months(case.closed_from, case.closed_to)
    *earlier, current = case.plans
    bought: dict[str, Decimal] = {}
    for m in closed:
        if m in case.bought:
            bought[m] = case.bought[m]
        elif case.else_planned:
            owner = None
            for p in case.plans:
                if first_month(p.since) <= m:
                    owner = p
            if owner is not None and owner.share is not None:
                bought[m] = kind_monthly(owner.monthly, owner.share)
    return KindPlanInputs(
        yearly_return=None,
        rate=None,
        monthly=current.monthly,
        share=current.share,
        since=current.since,
        closed=closed,
        bought=bought,
        earlier=tuple(
            EarlierPlan(since=p.since, monthly=p.monthly, share=p.share) for p in earlier
        ),
    )


@pytest.mark.parametrize("case", PARTS.cases, ids=lambda c: c.id)
def test_kind_plan_parts(case: PartsCase) -> None:
    plan = kind_plan(_parts_inputs(case))
    assert plan is not None
    want = case.expect
    assert len(plan.months) == want.window.months
    assert (plan.planned, plan.paid) == (want.window.planned, want.window.paid)
    assert plan.missing == want.window.missing
    assert plan.started == want.started
    if want.parts is None:
        assert plan.parts is None
    else:
        assert plan.parts is not None
        got = [(p.since, p.first_month, p.months, p.monthly, p.planned, p.paid) for p in plan.parts]
        assert got == [
            (p.since, p.first_month, p.months, p.monthly, p.planned, p.paid) for p in want.parts
        ]
    assert (plan.total_months, plan.total_planned, plan.total_paid) == (
        want.total_months,
        want.total_planned,
        want.total_paid,
    )


def test_no_earlier_plan_reads_as_before() -> None:
    """Without earlier paths the answer has no parts and its dump no `parts` or `started`."""
    plan = kind_plan(
        KindPlanInputs(
            yearly_return=None,
            rate=None,
            monthly=Decimal("1000.00"),
            share=Decimal("50"),
            since=date(2026, 1, 1),
            closed=["2026-01"],
            bought={"2026-01": Decimal("500.00")},
        )
    )
    assert plan is not None and plan.parts is None
    dumped = plan.model_dump(mode="json")
    assert "parts" not in dumped and "started" not in dumped
