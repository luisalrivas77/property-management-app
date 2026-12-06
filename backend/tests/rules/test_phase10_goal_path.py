"""The goal's path (docs/phases/phase-10.md §7.11 (i), D311), pinned by
tests/fixtures/phase10/goal_path.yaml: the ceiling, the room, step 1 at the typed rates,
step 2 against the invested mix's history, the word, the why, the wants budget, and the
tracking rows since the day adopted."""

import inspect
from decimal import Decimal

import fixture_models_phase10 as phase10
import pytest
from test_phase10_goal import _route_inputs

from hausbuch.rules.budget import budget as B
from hausbuch.rules.budget import fixed_budget as FB
from hausbuch.rules.budget.household_reference import TypedReference
from hausbuch.rules.goal import household_goal, walk
from hausbuch.rules.goal import path as PA
from hausbuch.rules.goal.goal import (
    need_walk,
    path_months,
    path_walk,
    smaller_months,
    without_one_offs,
)
from hausbuch.rules.plan import projection as N_SPREAD
from hausbuch.schemas.goal import GoalWord
from hausbuch.schemas.household import BudgetClass
from hausbuch.schemas.plan import Goal, GoalKind, GoalPathState, OneOff
from hausbuch.services.goal_details import walks_in_parts


@pytest.fixture(autouse=True)
def _above_target_at_once(monkeypatch):
    """Phase 10 §7.25 (b), D363: this file's fixtures were worked for the walk that invests the
    money above the reserve target in the first month (D301 (a) 3); the default is now 12
    months, so they run with the at-once spread (the lever's value 1), which D363 keeps."""
    monkeypatch.setattr(N_SPREAD, "ABOVE_TARGET_MONTHS", 1)


FIXTURE = phase10.load("goal_path")


@pytest.mark.parametrize("case", FIXTURE.cases, ids=lambda c: c.id)
def test_goal_path(case) -> None:
    inputs, _, _ = _route_inputs(case)
    got = household_goal(inputs)
    want = case.expect
    assert got.word.value == want.word
    path, expect = got.goal_path, want.path
    assert path is not None
    assert path.state.value == expect.state
    c, ce = path.ceiling, expect.ceiling
    assert (
        c.income,
        c.need,
        c.wants_kept,
        c.other_spending,
        c.suggested,
        c.buffer,
        c.ceiling,
    ) == (
        ce.income,
        ce.need,
        ce.wants_kept,
        ce.other_spending,
        ce.suggested,
        ce.buffer,
        ce.ceiling,
    )
    rows = c.income + c.rental_cash - c.need - c.wants_kept - c.other_spending - c.buffer
    assert rows == c.ceiling, "the ceiling's rows add up to it"
    for name in (
        "anlegbar",
        "room",
        "extra",
        "monthly",
        "rate",
        "return_needed",
        "window_years",
        "windows",
        "reached_windows",
        "short_history",
        "mix_today_share",
        "mix_future_share",
        "wants_budget_total",
        "adoptable",
    ):
        assert getattr(path, name) == getattr(expect, name), name
    assert (tuple(path.years) if path.years else None) == expect.years
    assert {b.code: b.budget for b in path.wants_budget} == expect.wants_budget
    if expect.why is None:
        assert path.why is None
    else:
        assert (path.why.due_value, path.why.reached) == (expect.why.due_value, expect.why.reached)


@pytest.mark.parametrize("case", FIXTURE.cases, ids=lambda c: c.id)
def test_the_word_is_the_paths_state(case) -> None:
    got = household_goal(_route_inputs(case)[0])
    assert got.word is PA_WORD[got.goal_path.state]
    if got.goal_path.state is GoalPathState.HARDLY:
        assert got.unreachable is not None  # the existing card keeps its fields


def _sum(parts) -> Decimal:
    return (
        parts.start
        + parts.paid_in
        + parts.interest
        + parts.invested_growth
        + parts.proceeds
        + parts.property_growth
        + parts.repaid
    )


@pytest.mark.parametrize("case", FIXTURE.cases, ids=lambda c: c.id)
def test_the_need_and_the_plan_in_parts(case) -> None:
    """Phase 10 §7.14 (Ziel's panels 12, 15 step 1, 4 Dec 2026): the walk „Nötig im Monat“ is
    read from and the plan's walk, each in parts that add up to its net worth at the due month
    to the cent. The need's walk reaches the target, one euro less a month does not; the
    plan's walk ends at the path's due value."""
    inputs, _, _ = _route_inputs(case)
    got = household_goal(inputs)
    due = inputs.goal.year_end
    more = got.more_saving
    if more is not None and got.noetig is not None:
        w = need_walk(inputs, more.extra)
        assert w is not None and w.parts is not None and w.parts.month == due
        assert _sum(w.parts) == w.parts.net_worth == w.at(due).net_worth
        assert w.parts.net_worth >= got.target
        if more.extra >= 1:
            less = need_walk(inputs, more.extra - 1).at(due)
            assert less.net_worth < got.target
    path = got.goal_path
    assert path is not None
    w = path_walk(inputs, path)
    if w is not None and w.months and w.months[-1].month == due:
        assert w.parts is not None and _sum(w.parts) == w.parts.net_worth
        assert w.parts.net_worth == path_months(inputs, path)[-1][1]


def _reserve_goal_short() -> object:
    """The review of PR #907's reproduction: room_zero_short_history as a 24-month reserve goal
    due 2027-12, the income 100 below the spending, so the reserve shrinks and is never reached
    (`why.reached` None, „Später“ hidden)."""
    c = next(c for c in FIXTURE.cases if c.id == "room_zero_short_history")
    goal = Goal(
        kind=GoalKind.RESERVE_MONTHS,
        target=Decimal("24"),
        due_month="2027-12",
        set_on=c.levers.goal.set_on,
    )
    month = c.month.model_copy(update={"mean_income": c.month.mean_regular_spending - 100})
    levers = c.levers.model_copy(update={"goal": goal})
    return c.model_copy(update={"levers": levers, "month": month})


def test_a_reserve_goal_that_is_never_reached_has_a_smaller_goal_in_months() -> None:
    """Phase 10 §7.14 (4 Dec 2026): the hardly state of a reserve goal names a smaller goal in
    months, the reserve at the due month ÷ the monthly need rounded down to a half month."""
    got = household_goal(_route_inputs(_reserve_goal_short())[0])
    path = got.goal_path
    assert path is not None and path.state is GoalPathState.HARDLY
    why = path.why
    assert why is not None and why.reached is None
    # 28,600 at Dec 2027 ÷ 2,100 a month = 13.62 → 13.5 months
    assert why.due_value == Decimal("28600.00")
    assert why.smaller_months == Decimal("13.5")


def test_the_smaller_reserve_goal_in_months() -> None:
    """Below half a month, at the goal's own months and above, without a need, and for a
    net-worth goal: no smaller goal in months."""
    goal = Goal(
        kind=GoalKind.RESERVE_MONTHS, target=Decimal("6"), due_month="2027-12", set_on="2026-11-20"
    )
    need = Decimal("2000.00")
    assert smaller_months(goal, Decimal("1000.00"), need) == Decimal("0.5")
    assert smaller_months(goal, Decimal("999.99"), need) is None
    assert smaller_months(goal, Decimal("10999.99"), need) == Decimal("5.0")
    assert smaller_months(goal, Decimal("11000.00"), need) == Decimal("5.5")
    assert smaller_months(goal, Decimal("12000.00"), need) is None
    assert smaller_months(goal, Decimal("5000.00"), Decimal("0")) is None
    net = goal.model_copy(update={"kind": GoalKind.NET_WORTH, "target": Decimal("10000.00")})
    assert smaller_months(net, Decimal("5000.00"), need) is None


def test_a_need_walk_under_the_target_is_not_served_in_parts() -> None:
    """The review of PR #907's reproduction: `on_track` with a one-off of -10,000 in 2036-11
    and the target 387,427.78 is reached in its year before the one-off, so it needs no extra,
    and the need's walk ends December below the target. GET /household-goal/details leaves
    its parts out (they would show a sum ending under the goal); the plan's walk stays."""
    c = next(c for c in FIXTURE.cases if c.id == "on_track")
    goal = c.levers.goal.model_copy(update={"target": Decimal("387427.78")})
    one_off = OneOff(month="2036-11", amount=Decimal("-10000.00"))
    levers = c.levers.model_copy(update={"goal": goal, "one_offs": [one_off]})
    inputs = _route_inputs(c.model_copy(update={"levers": levers}))[0]
    got = household_goal(inputs)
    assert got.more_saving is not None and got.more_saving.extra == 0
    assert got.noetig is not None
    due = need_walk(inputs, Decimal("0")).at(inputs.goal.year_end)
    assert due is not None and due.net_worth < got.target
    served = walks_in_parts(inputs, got)
    assert "need_parts" not in served and "need_over" not in served
    # the same goal without the one-off ends at or above the target: its parts are served
    plain = _route_inputs(
        c.model_copy(update={"levers": c.levers.model_copy(update={"goal": goal})})
    )[0]
    plain_goal = household_goal(plain)
    served = walks_in_parts(plain, plain_goal)
    assert served["need_parts"].net_worth >= plain_goal.target
    assert served["need_over"] == served["need_parts"].net_worth - plain_goal.target


def test_without_one_offs_adds_back_into_the_reserve_and_keeps_refunds() -> None:
    """Phase 10 §7.14 (frame 16, 4 Dec 2026): „ohne Einmaliges“ adds the year's past one-off
    spending back into the reserve (its row and the bank row start higher alike, so the walk
    starts at today's net worth plus it), drops the planned one-off spending and keeps a
    planned refund."""
    c = next(c for c in FIXTURE.cases if c.id == "on_track")
    spend = OneOff(month="2030-03", amount=Decimal("-8000.00"))
    refund = OneOff(month="2031-05", amount=Decimal("1200.00"))
    levers = c.levers.model_copy(update={"one_offs": [spend, refund]})
    i = _route_inputs(c.model_copy(update={"levers": levers}))[0]
    added = Decimal("4300.00")
    got = without_one_offs(i, added).projection
    p = i.projection
    assert got is not None and p is not None
    assert got.reserve_start == p.reserve_start + added
    assert got.start.bank == p.start.bank + added
    assert got.levers.one_offs == [refund]
    # this reserve sits at its target, so the added money moves on into the investments like
    # any money above it: the reserve row stays, the net worth is higher by it
    first, before = walk(got).months[0], walk(p).months[0]
    assert first.reserve == before.reserve
    assert first.net_worth == before.net_worth + added
    assert got.start.total == p.start.total + added


PA_WORD = {
    GoalPathState.ON_TRACK: GoalWord.ON_TRACK,
    GoalPathState.DOABLE_RATES: GoalWord.FEASIBLE,
    GoalPathState.DOABLE_RETURN: GoalWord.FEASIBLE,
    GoalPathState.AMBITIOUS: GoalWord.AMBITIOUS,
    GoalPathState.HARDLY: GoalWord.HARDLY,
}


@pytest.mark.parametrize("case", FIXTURE.cases, ids=lambda c: c.id)
def test_a_paths_cut_is_a_valid_budget(case) -> None:
    """The adopted cut is stored as spending changes (D263): one per cut want, the budget it
    leaves, from the first month of the walk."""
    got = household_goal(_route_inputs(case)[0]).goal_path
    budgets = {b.code: b.budget for b in got.wants_budget}
    assert {s.code: s.monthly for s in got.spending_changes} == budgets


def test_generic_mode_never_names_a_return() -> None:
    for case in FIXTURE.cases:
        if case.mode.value != "generic":
            continue
        path = household_goal(_route_inputs(case)[0]).goal_path
        assert path.state in (GoalPathState.ON_TRACK, GoalPathState.DOABLE_RATES) or (
            path.state is GoalPathState.HARDLY
        )
        assert (path.return_needed, path.windows, path.years) == (None, None, None)


@pytest.mark.parametrize("case", FIXTURE.plan_cases, ids=lambda c: c.id)
def test_the_plan_reads_the_proposal(case) -> None:
    """§7.15 „The plan reads the proposal“ (4 Dec 2026, review findings F6, F7): the room, the
    wants kept at it and the cut for an extra are the fixed budget's proposal, which meets the
    plan's need exactly (no tolerance) and never reaches the needs within the room."""
    fixed = tuple(
        FB.Fixed(
            key=f.key,
            label=f.label,
            category=f.category,
            budget_class=f.budget_class,
            monthly=f.monthly,
            mean=f.mean,
        )
        for f in case.fixed
    )
    refs = {
        k: TypedReference(key=k, codes=frozenset(r.codes), usable=r.usable, monthly=r.monthly)
        for k, r in case.references.items()
    }
    basis = FB.Basis(fixed=fixed, references=refs)
    regular = sum(case.means.values(), Decimal("0.00"))
    cats = basis.categories(case.means)
    b = case.buffer_percent
    room = FB.plan_room(regular, cats, fixed, b)
    want = case.expect
    assert room == want.room
    at_room = FB.plan_cut(case.income, regular, cats, basis, room, b)
    assert at_room is not None and FB.wants_of(at_room) == want.wants_kept
    got = FB.plan_cut(case.income, regular, cats, basis, case.extra, b)
    assert got is not None
    assert {x.key: x.after for x in FB.want_lines(got, basis)} == want.budgets
    assert [f.key for f in got.fixed if f.cancelled] == want.cancelled
    assert FB.wants_of(got) == want.wants_budget_total
    assert (got.saving, got.missing) == (want.saving, Decimal("0.00"))
    assert got.goal_need == FB.saving_needed(case.income, regular, case.extra, b)
    for extra in (room, case.extra):  # within the room the needs keep their usual months
        cut = FB.plan_cut(case.income, regular, cats, basis, extra, b)
        assert cut is not None and cut.missing == 0
        assert all(
            c.amount == c.usual for c in cut.categories if c.budget_class is BudgetClass.NEED
        )
    # one euro above the room needs more than the wants alone give
    above = FB.plan_cut(case.income, regular, cats, basis, room + 1, b)
    assert above is not None
    assert above.missing > 0 or any(
        c.amount < c.usual for c in above.categories if c.budget_class is BudgetClass.NEED
    )


@pytest.mark.parametrize("case", FIXTURE.tracking, ids=lambda c: c.id)
def test_path_tracking(case) -> None:
    a = case.adopted
    months = [
        PA.PathMonth(
            month_end=m.month_end,
            saved=m.saved,
            principal=m.principal,
            invested_property=m.invested_property,
            invested=m.invested,
            crypto_bought=m.crypto_bought,
            wants=m.wants,
            net_worth=m.net_worth,
            path_net_worth=m.path_net_worth,
            value_now=m.value_now,
            flows=m.flows,
            invested_since=m.invested_since,
            crypto_since=m.crypto_since,
        )
        for m in case.months
    ]
    now = None if a.now is None else (a.now, a.now_crypto or Decimal("0.00"))
    rows, points = PA.track(
        a.day, a.monthly, a.wants_budget, a.rate, a.crypto_percent, case.value_then, months, now
    )
    assert len(rows) == len(points) == len(case.expect)
    for row, point, want in zip(rows, points, case.expect, strict=True):
        assert row.month_end == want.month_end
        assert row.planned == a.monthly
        for name in (
            "invest_now",
            "waiting",
            "invested_gap",
            "wants_gap",
            "net_worth_gap",
            "value_change",
            "implied_change",
            "actual_percent",
            "needed_percent",
            "value_behind",
        ):
            assert getattr(row, name) == getattr(want, name), (want.month_end, name)
        assert row.word.value == want.word
        assert (point.needed, point.actual, point.behind) == (
            want.needed_percent,
            want.actual_percent,
            want.value_behind,
        )


def test_moved_when_anlegbar_drifts_past_the_room() -> None:
    from datetime import date

    from hausbuch.schemas.plan import Goal, GoalKind, GoalPathLever, ValueChange

    goal = Goal(
        kind=GoalKind.NET_WORTH,
        target=Decimal("100000.00"),
        due_month="2030-12",
        set_on=date(2026, 11, 1),
    )
    vc = ValueChange(depot=Decimal("0.06"))
    lever = GoalPathLever(
        adopted_on=date(2026, 11, 27),
        state=GoalPathState.DOABLE_RATES,
        monthly=Decimal("2234.00"),
        extra=Decimal("234.00"),
        rate=Decimal("0.060"),
        wants_budget_total=Decimal("666.00"),
        goal=goal,
        value_change=vc,
        anlegbar=Decimal("2000.00"),
        room=Decimal("450.00"),
    )
    assert not PA.moved(lever, goal, vc, Decimal("2450.00"), None)
    assert PA.moved(lever, goal, vc, Decimal("2450.01"), None)
    assert PA.moved(lever, goal, ValueChange(depot=Decimal("0.07")), Decimal("2000.00"), None)


def test_a_changed_wants_target_raises_no_plan_pruefen() -> None:
    """D323 (§7.15 „The plan reads the proposal“, 4 Dec 2026): the wants target never sizes
    the plan, so a path adopted under one target has not moved when the target changes."""
    lever, goal, vc = _lever("450.00")
    lever = lever.model_copy(update={"wants_max": Decimal("20.0")})  # the target that day
    assert "wants_max" not in inspect.signature(PA.moved).parameters
    assert not PA.moved(lever, goal, vc, lever.anlegbar, None)


def _lever(room: str, split=None):
    from datetime import date

    from hausbuch.schemas.plan import Goal, GoalKind, GoalPathLever, ValueChange

    goal = Goal(
        kind=GoalKind.NET_WORTH,
        target=Decimal("100000.00"),
        due_month="2030-12",
        set_on=date(2026, 11, 1),
    )
    vc = ValueChange(depot=Decimal("0.06"))
    lever = GoalPathLever(
        adopted_on=date(2026, 11, 27),
        state=GoalPathState.DOABLE_RATES,
        monthly=Decimal("2000.00"),
        extra=Decimal("0.00"),
        rate=Decimal("0.060"),
        wants_budget_total=Decimal("666.00"),
        goal=goal,
        value_change=vc,
        anlegbar=Decimal("2000.00"),
        room=Decimal(room),
        investment_split=split,
    )
    return lever, goal, vc


def test_moved_with_no_room_tolerates_five_percent_of_the_monthly_amount() -> None:
    """Q-O192: with room 0 the tolerance is 5 % of the stored monthly amount (100 of 2,000):
    a 1 % drift (20) raises no to-do, a 6 % drift (120) does, either way."""
    lever, goal, vc = _lever("0.00")
    for anlegbar, want in (
        ("2020.00", False),
        ("1980.00", False),
        ("2100.00", False),
        ("2100.01", True),
        ("2120.00", True),
        ("1880.00", True),
    ):
        assert PA.moved(lever, goal, vc, Decimal(anlegbar), None) is want, anlegbar
    # the room still wins when it is larger than 5 %
    lever, goal, vc = _lever("300.00")
    assert not PA.moved(lever, goal, vc, Decimal("2300.00"), None)
    assert PA.moved(lever, goal, vc, Decimal("2300.01"), None)


def test_moved_when_the_investment_split_changes() -> None:
    """Q-O195: the split lever against the stored split, by value; None equals None."""
    from hausbuch.schemas.plan import InvestmentSplit

    split = InvestmentSplit(depot=Decimal("80"), crypto=Decimal("20"))
    lever, goal, vc = _lever("0.00", split)
    same = InvestmentSplit.model_validate({"depot": "80.0", "crypto": "20.0"})
    assert not PA.moved(lever, goal, vc, Decimal("2000.00"), same)
    assert not PA.moved(lever, goal, vc, Decimal("2000.00"), split)
    other = InvestmentSplit(depot=Decimal("75"), crypto=Decimal("25"))
    assert PA.moved(lever, goal, vc, Decimal("2000.00"), other)
    assert PA.moved(lever, goal, vc, Decimal("2000.00"), None)
    lever, goal, vc = _lever("0.00", None)
    assert not PA.moved(lever, goal, vc, Decimal("2000.00"), None)
    assert PA.moved(lever, goal, vc, Decimal("2000.00"), split)


def test_jetzt_anlegen_split_to_the_cent_adding_up() -> None:
    """„Jetzt anlegen“: 1,000.05 € above the target at 33.3 / 66.7: funds 333.016… → 333.02
    half-up, crypto the rest 667.03, so the two add up; nothing without an amount above 0, a
    split or a target (the walk then invests none of it)."""
    from hausbuch.schemas.plan import InvestmentSplit

    split = InvestmentSplit(depot=Decimal("33.3"), crypto=Decimal("66.7"))
    target = Decimal("9000.00")
    assert PA.above_target_split(Decimal("1000.05"), split, target) == (
        Decimal("333.02"),
        Decimal("667.03"),
    )
    assert PA.above_target_split(Decimal("0.00"), split, target) is None
    assert PA.above_target_split(None, split, target) is None
    assert PA.above_target_split(Decimal("1000.05"), None, target) is None
    assert PA.above_target_split(Decimal("1000.05"), split, None) is None


# „Was ihr tun müsst“ (the plan panel's steps): pinned per state over the fixture's cases,
# and hand-worked on sample numbers below.
_ORDER = ["save_monthly", "invest_now", "keep_reserve", "wants_cut", "wants_none", "return_needed"]


@pytest.mark.parametrize("case", FIXTURE.cases, ids=lambda c: c.id)
def test_the_plans_steps_per_state(case) -> None:
    inputs, _, _ = _route_inputs(case)
    path = household_goal(inputs).goal_path
    kinds = [a.kind.value for a in path.actions]
    assert kinds == sorted(kinds, key=_ORDER.index), "the steps keep their order"
    by = {k: [a for a in path.actions if a.kind.value == k] for k in _ORDER}
    # save a month: the path's monthly amount, else Anlegbar + the whole room; only above 0
    monthly = path.monthly if path.adoptable else path.anlegbar + path.room
    assert [a.amount for a in by["save_monthly"]] == ([monthly] if monthly > 0 else [])
    for a in path.actions:
        if a.amount_depot is not None:
            assert a.amount_depot + a.amount_crypto == a.amount, "the parts add up"
    # the reserve kept only when the walk invests above it (a net-worth goal with a split);
    # below its target the reserve is filled first, so the monthly saving names no parts
    p = inputs.projection
    walks = p is not None and p.split is not None and p.target is not None
    assert len(by["keep_reserve"]) == (1 if walks else 0)
    full = walks and p.reserve_start >= p.target
    for a in by["keep_reserve"]:
        assert a.within_target == full
    if not full:
        assert all(a.amount_depot is None for a in by["save_monthly"])
    assert by["invest_now"] == [], "no money above the target is given here"
    # the wants: one row per cut (on a path the wants budget), else one row that nothing is cut
    if path.adoptable:
        assert [(a.code, a.amount, a.mean) for a in by["wants_cut"]] == [
            (b.code, b.budget, b.mean) for b in path.wants_budget
        ]
    for a in by["wants_cut"]:  # every state: a real cut of a want, never „400 → 400“
        # keyed by category as Monat lists them (§7.15 „The plan reads the proposal“)
        assert B.class_of(a.code, inputs.budget_basis.overrides) is BudgetClass.WANT
        assert a.mean > 0 and 0 <= a.amount < a.mean
    assert len({a.code for a in by["wants_cut"]}) == len(by["wants_cut"])
    assert (len(by["wants_cut"]) > 0) != (len(by["wants_none"]) == 1)
    for a in by["wants_none"]:
        kept = path.ceiling.wants_kept
        if inputs.wants_max is not None:  # the target itself, a check only (D323)
            kept = (inputs.wants_max * path.ceiling.income / 100).quantize(Decimal("0.01"))
        assert a.within_target == (a.amount <= kept)
        assert (a.wants_percent is None) == (inputs.wants_max is None)
    # the return needed only in step 2's states, as the path names it
    assert [a.rate for a in by["return_needed"]] == (
        [] if path.return_needed is None else [path.return_needed]
    )
    # the month the plan reaches the goal: on a path and at a return needed by the due month
    # (the return needed is the one that reaches it then), else the why's at the typed rates
    if path.adoptable or path.return_needed is not None:
        assert path.plan_reached is not None
        assert path.plan_reached <= inputs.goal.year_end
    else:
        assert path.plan_reached == path.why.reached


def test_the_plans_steps_on_sample_numbers() -> None:
    """1,000.00 € a month at 60 / 40 with savings plans of 100.00 into funds and 50.00 into
    crypto: the rest 850.00 at the split gives funds 100.00 + 510.00 = 610.00, crypto 390.00;
    2,500.00 € above the reserve target of 12,000.00: funds 1,500.00, crypto 1,000.00; one want
    cut from 300.00 to 180.00; the return needed 6.500 %."""
    from dataclasses import replace

    from hausbuch.schemas.allocation import AllocationCategory
    from hausbuch.schemas.goal import GoalBudget, GoalPathActionKind, GoalPathCeiling
    from hausbuch.schemas.household import BudgetClass
    from hausbuch.schemas.plan import InvestmentSplit

    d = Decimal
    code = AllocationCategory.HH_RESTAURANT
    ceiling = GoalPathCeiling(
        income=d("4000.00"),
        rental_cash=d("0.00"),
        need=d("2000.00"),
        wants_kept=d("400.00"),
        other_spending=d("0.00"),
        suggested=False,
        buffer=d("100.00"),
        ceiling=d("1500.00"),
    )
    cut = GoalBudget(code=code, budget_class=BudgetClass.WANT, mean=d("300.00"), budget=d("180.00"))
    figures = PA.PlanFigures(
        monthly=d("1000.00"),
        split=InvestmentSplit(depot=d("60"), crypto=d("40")),
        target=d("12000.00"),
        plans_depot=d("100.00"),
        plans_crypto=d("50.00"),
        above_target=d("2500.00"),
        cuts=[cut],
        wants_net=d("300.00"),
        ceiling=ceiling,
        wants_max=d("10"),
        return_needed=d("6.500"),
        reserve_start=d("14500.00"),  # the target plus the 2,500.00 above it
    )
    K = GoalPathActionKind
    got = [
        (a.kind, a.amount, a.amount_depot, a.amount_crypto, a.code, a.mean, a.rate)
        for a in PA.actions_of(figures)
    ]
    assert got == [
        (K.SAVE_MONTHLY, d("1000.00"), d("610.00"), d("390.00"), None, None, None),
        (K.INVEST_NOW, d("2500.00"), d("1500.00"), d("1000.00"), None, None, None),
        (K.KEEP_RESERVE, d("12000.00"), None, None, None, None, None),
        (K.WANTS_CUT, d("180.00"), None, None, code, d("300.00"), None),
        (K.RETURN_NEEDED, None, None, None, None, None, d("6.500")),
    ]
    # nothing cut: one row with the wants' net mean 300.00, within the 400.00 kept at 10 %
    none = PA.actions_of(replace(figures, cuts=[], return_needed=None))
    last = none[-1]
    assert (last.kind, last.amount, last.within_target, last.wants_percent) == (
        K.WANTS_NONE,
        d("300.00"),
        True,
        d("10"),
    )
    # wants of 450.00 above the 400.00 kept and nothing cut (on track), at the suggestion
    above = PA.actions_of(
        replace(figures, cuts=[], wants_net=d("450.00"), wants_max=None, return_needed=None)
    )[-1]
    assert (above.amount, above.within_target, above.wants_percent) == (d("450.00"), False, None)
    # review of PR #899: income 5,000, wants 900, a target of 3 % (150): above the target,
    # although the wants the plan keeps (here the usual months' 900, room 0) hold all of it
    low = ceiling.model_copy(
        update={"income": d("5000.00"), "wants_kept": d("900.00"), "suggested": True}
    )
    three = PA.actions_of(
        replace(
            figures,
            cuts=[],
            ceiling=low,
            wants_net=d("900.00"),
            wants_max=d("3"),
            return_needed=None,
        )
    )[-1]
    assert (three.kind, three.amount, three.within_target, three.wants_percent) == (
        K.WANTS_NONE,
        d("900.00"),
        False,
        d("3"),
    )
    # and a target of 30 % (1,500) holds the 900 although the plan keeps only 450
    thirty = PA.actions_of(
        replace(
            figures,
            cuts=[],
            ceiling=low.model_copy(update={"wants_kept": d("450.00")}),
            wants_net=d("900.00"),
            wants_max=d("30"),
            return_needed=None,
        )
    )[-1]
    assert (thirty.within_target, thirty.wants_percent) == (True, d("30"))
    # no split (a goal of a sum or the reserve): no parts, nothing invested now, no reserve row
    kept = PA.actions_of(replace(figures, split=None))
    assert [(a.kind, a.amount_depot) for a in kept] == [
        (K.SAVE_MONTHLY, None),
        (K.WANTS_CUT, None),
        (K.RETURN_NEEDED, None),
    ]
    # the reserve 3,000.00 below its target: the walk fills it first, so the monthly saving
    # names no parts, nothing is invested now and the reserve row says it is not full yet
    low = PA.actions_of(replace(figures, reserve_start=d("9000.00"), above_target=None))
    assert [(a.kind, a.amount_depot, a.within_target) for a in low][:2] == [
        (K.SAVE_MONTHLY, None, None),
        (K.KEEP_RESERVE, None, False),
    ]
    assert next(a for a in PA.actions_of(figures) if a.kind is K.KEEP_RESERVE).within_target is True
    # on track with an adopted budget: the wants row says the plan counts on it
    budget = PA.actions_of(replace(figures, cuts=[], return_needed=None, adopted_budget=True))
    assert budget[-1].kind is K.WANTS_NONE and budget[-1].adopted_budget is True
    # the plans alone above the monthly amount: no parts rather than a negative rest
    plans_above = PA.monthly_split(d("120.00"), figures.split, figures.target, d("100"), d("50"))
    assert plans_above is None


def test_moved_when_what_the_plan_needs_moved() -> None:
    """§7.19 (b) 2, D337: an income change or a one-off saved after adopting moves what the plan
    needs, which Q-O192's inputs do not hold; the path read today decides. Invented figures."""
    from hausbuch.schemas.goal import GoalPath

    lever, goal, vc = _lever("450.00")
    ret = lever.model_copy(
        update={
            "state": GoalPathState.DOABLE_RETURN,
            "rate": Decimal("0.080"),
            "return_needed": Decimal("0.080"),
        }
    )

    def path(state: GoalPathState, needed: str | None = None) -> GoalPath:
        # only the state and the return needed are read (`needs_moved`)
        return GoalPath.model_construct(
            state=state, return_needed=None if needed is None else Decimal(needed)
        )

    a = lever.anlegbar
    # an adopted „Machbar“ at the typed rates read „Auf Kurs“: the budget it wrote, at work
    assert not PA.moved(lever, goal, vc, a, None, path(GoalPathState.ON_TRACK))
    assert not PA.moved(lever, goal, vc, a, None, path(GoalPathState.DOABLE_RATES))
    assert PA.moved(lever, goal, vc, a, None, path(GoalPathState.DOABLE_RETURN, "0.070"))
    assert PA.moved(lever, goal, vc, a, None, path(GoalPathState.HARDLY))
    # adopted at a higher return: one percentage point of drift is tolerated (Q-O207 (1))
    assert not PA.moved(ret, goal, vc, a, None, path(GoalPathState.DOABLE_RETURN, "0.090"))
    assert not PA.moved(ret, goal, vc, a, None, path(GoalPathState.DOABLE_RETURN, "0.070"))
    assert PA.moved(ret, goal, vc, a, None, path(GoalPathState.DOABLE_RETURN, "0.091"))
    assert PA.moved(ret, goal, vc, a, None, path(GoalPathState.DOABLE_RETURN, "0.100"))
    assert PA.moved(ret, goal, vc, a, None, path(GoalPathState.ON_TRACK))
    assert PA.moved(ret, goal, vc, a, None, path(GoalPathState.AMBITIOUS, "0.120"))
    # without the path read today, as before
    assert not PA.moved(ret, goal, vc, a, None)
