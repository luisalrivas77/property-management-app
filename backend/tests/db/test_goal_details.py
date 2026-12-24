"""Phase 10 §7.14 (mockup 33c v17) on the database: GET /household-goal/details' service, each
figure pinned to the answer it is read from (GET /household-goal, its tracking, the fixed
budget). The world is test_goal_path's (test_plan_inputs._projected): rows INVENTED, round
values."""

from datetime import date
from decimal import Decimal

import pytest
from db.db_support import _admin
from db.matching_support import World
from db.test_goal_path import DOABLE, HARDLY, _adopt, _answer, _goal_world, _save
from db.test_goal_tracking import _follow, _series
from db.test_household_goal import _goal
from db.test_plan_inputs import _projected
from db.test_services_health import _book
from db.test_services_health_snapshots import NOW, TODAY

from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.goal import GoalPathActionKind
from hausbuch.schemas.goal_details import GoalDetails
from hausbuch.schemas.household import BudgetClass
from hausbuch.schemas.plan import (
    GoalKind,
    GoalPathMonth,
    HouseholdScenarioCreate,
    InvestmentSplit,
    OneOff,
)
from hausbuch.schemas.recurring import OneOffMarkRequest, SpendingMarkAnswer
from hausbuch.services import (
    fixed_budget,
    goal_details,
    goal_tracking,
    household_scenarios,
    net_worth,
    plan_inputs,
    spending_marks,
)

pytestmark = pytest.mark.db


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0], now=NOW)


def _details(world: World) -> GoalDetails:
    return world.query(goal_details.goal_details, TODAY)


def test_without_a_goal_every_field_is_empty(world):
    assert _details(world) == GoalDetails()


def test_the_figures_match_the_goal_answer(world):
    """„Machbar“ (320,000 € by December 2028): what is missing, the plan above the need, the
    net worth's parts, the plan's walk and its first month at the target."""
    _goal_world(world, DOABLE)
    answer = _answer(world)
    path = answer.goal_path
    got = _details(world)
    assert got.missing == answer.target - answer.value_today
    # the plan and the need in one unit (D336, phase 10 §7.19 (b) 1): both add the same extra
    # at the typed rates to „Anlegbar“ (after the buffer)
    assert (
        answer.more_saving is not None and answer.noetig == path.anlegbar + answer.more_saving.extra
    )
    assert got.plan_from is not None
    assert (got.plan_from.anlegbar, got.plan_from.extra) == (path.anlegbar, path.extra)
    assert got.plan_from.anlegbar + got.plan_from.extra == got.plan_from.monthly == path.monthly
    assert got.above_need == path.extra - answer.more_saving.extra == 0
    assert got.parts is not None and got.parts.total == answer.value_today
    assert got.walk[-1].month == answer.goal.year_end
    assert got.due_value == got.walk[-1].net_worth
    assert got.crossing == path.plan_reached
    assert [m.month for m in got.walk] == sorted(m.month for m in got.walk)
    plans = path.today.plans if path.today else []
    assert got.plans_monthly == (sum((p.monthly for p in plans), Decimal(0)) if plans else None)
    # the funds series in euros (6 % in dollars, with the exchange rate): one window per run
    # of `window_years` years, some of them reaching the typed 3 %
    assert got.window_years == max(1, answer.months_left // 12)
    funds = [r for r in got.rate_history if r.key == "funds"]
    assert len(funds) == 1
    f = funds[0]
    assert f.windows == f.last_year - f.first_year + 2 - got.window_years
    assert 0 < f.reached <= f.windows
    for part in got.rate_parts:
        assert part.asset_class in ("depot", "crypto")
    if got.rate_parts:
        assert sum((p.part for p in got.rate_parts), Decimal(0)) == path.typed_rate


def test_the_windows_are_the_paths_own_count(world):
    """„Kaum erreichbar“ (330,000 €): step 2's mix run by run, as many windows and as many
    reached as the path counts."""
    _goal_world(world, HARDLY)
    path = _answer(world).goal_path
    got = _details(world)
    assert path.return_needed is not None and path.windows
    assert len(got.windows) == path.windows
    assert sum(1 for w in got.windows if w.reached) == path.reached_windows
    assert [w.first_year for w in got.windows] == sorted(w.first_year for w in got.windows)


def test_planned_one_offs_after_the_newest_closed_month(world):
    """A one-off in March 2027 (closed) is ignored by the plan, so it is not listed; the two
    after it are, by month, with their sum."""
    _goal_world(world, DOABLE)
    current = world.query(household_scenarios.default_scenario)
    offs = [
        OneOff(month="2027-09", amount=Decimal("-2100.00")),
        OneOff(month="2027-03", amount=Decimal("-500.00")),
        OneOff(month="2027-06", amount=Decimal("-14500.00")),
    ]
    _follow(world, None, one_offs=offs, goal=current.levers.goal)
    got = _details(world)
    assert [o.month for o in got.one_offs] == ["2027-06", "2027-09"]
    assert got.one_offs_total == Decimal("-16600.00")


def test_the_signed_gap_to_the_path_and_the_reserve_at_the_newest_month_end(world):
    """test_goal_path's adopted world: January's path 100 € above the stored net worth (gap
    −100, the tracking's 100 € behind), February's 100 € below it (+100)."""
    _goal_world(world, DOABLE)
    for end in (date(2027, 1, 31), date(2027, 2, 28)):
        world.cmd(net_worth.capture_month_end, end)
    lever = _adopt(world).levers.goal_path
    current = world.query(household_scenarios.default_scenario)
    stored = {t.month_end: t.total for t in world.query(goal_tracking.run_totals)}
    jan, feb = date(2027, 1, 31), date(2027, 2, 28)
    walk = [
        GoalPathMonth(month="2027-01", net_worth=stored[jan] + 100),
        GoalPathMonth(month="2027-02", net_worth=stored[feb] - 100),
        *lever.months,
    ]
    early = lever.model_copy(update={"adopted_on": date(2027, 1, 2), "months": walk})
    choice = current.levers.goal_choice.model_copy(
        update={"investment_chosen_on": date(2027, 1, 2)}
    )
    world.cmd(
        household_scenarios.create_scenario,
        HouseholdScenarioCreate(
            name="Basis",
            is_default=True,
            supersedes_id=current.id,
            levers=current.levers.model_copy(update={"goal_path": early, "goal_choice": choice}),
        ),
        adopt=True,
    )
    rows = world.query(goal_tracking.goal_tracking, TODAY).rows
    got = _details(world)
    assert [(g.month_end, g.gap) for g in got.path_gaps] == [
        (jan, Decimal("-100.00")),
        (feb, Decimal("100.00")),
    ]
    behind = {r.month_end: r.net_worth_gap for r in rows if r.net_worth_gap is not None}
    assert all(abs(g.gap) == behind[g.month_end] for g in got.path_gaps if g.gap < 0)
    assert got.reserve_at is not None
    assert got.reserve_at.month_end == max(r.month_end for r in rows)
    assert got.reserve_at.full == (got.reserve_at.amount >= got.reserve_at.target)
    # the adopted plan is followed and has not moved: the plan card's amount is the adopted one
    answer = _answer(world)
    adopted = answer.goal_path.adopted
    assert adopted is not None and not adopted.moved
    assert got.plan_from is not None and got.plan_from.monthly == adopted.monthly
    assert got.plan_from.anlegbar + got.plan_from.extra == adopted.monthly
    assert got.above_need == adopted.extra - answer.more_saving.extra
    # the reserve's target is the plan's „Reserve halten“
    keep = next(a for a in answer.goal_path.actions if a.kind is GoalPathActionKind.KEEP_RESERVE)
    assert got.reserve_at.target == keep.amount
    # adopting saved the budget: the month's spending on its categories, as Monat judges it
    view = world.query(fixed_budget.fixed_budget, TODAY)
    assert view.judgement is not None
    assert got.spent_month == view.month
    assert got.spent_so_far == sum((j.spent for j in view.judgement), Decimal(0))


def test_rate_times_share_adds_up_to_the_typed_rate(world):
    """A saved split of 80 / 20 (the walk's effective split from it): the funds' part rounded
    half-up, the crypto's the rest, so the two add up to the path's typed rate."""
    _goal_world(world, DOABLE)
    _save(world, investment_split=InvestmentSplit(depot=Decimal("80"), crypto=Decimal("20")))
    path = _answer(world).goal_path
    got = _details(world)
    assert [p.asset_class for p in got.rate_parts] == ["depot", "crypto"]
    # the walk's effective split (rules/investment_split.py), the one the typed rate is weighted by
    assert sum((p.share for p in got.rate_parts), Decimal(0)) == 100
    assert sum((p.part for p in got.rate_parts), Decimal(0)) == path.typed_rate


def test_a_reserve_goal_has_no_net_worth_walk(world):
    """The walk's months carry the net worth: a reserve goal gets none of them, nor the parts,
    nor the walks in parts, nor the goal without one-offs (frames 12, 15, 16)."""
    _goal_world(world, DOABLE)
    _follow(world, None, goal=_goal("6", kind=GoalKind.RESERVE_MONTHS))
    got = _details(world)
    assert (got.walk, got.crossing, got.due_value, got.parts) == ([], None, None, None)
    assert (got.need_parts, got.plan_parts, got.without_one_offs) == (None, None, None)


def test_the_reserve_need_names_its_months_and_parts(world):
    """Frame 12 step 2: the target months and the need of the reserve the goal reads; the
    need-class means and the flat's shortfall add up to the need."""
    _goal_world(world, DOABLE)
    got = _details(world).reserve_need
    assert got is not None
    # this world books no need-class spending: the need is the flat's shortfall alone
    assert got.needs is None and got.flat_shortfall is None
    keep = next(
        a for a in _answer(world).goal_path.actions if a.kind is GoalPathActionKind.KEEP_RESERVE
    )
    assert (got.target_months * got.need).quantize(Decimal("0.01")) == keep.amount


def test_the_need_and_the_plan_walks_in_parts(world):
    """Frames 12, 15: the need's walk and the plan's walk end at the due month, their parts
    add up (the schema checks it to the cent), the plan's net worth is the walk's due value,
    and the need's walk ends at or above the target by `need_over`."""
    _goal_world(world, DOABLE)
    answer = _answer(world)
    got = _details(world)
    need, plan = got.need_parts, got.plan_parts
    assert need is not None and plan is not None
    assert need.month == plan.month == answer.goal.year_end
    assert need.start_month == plan.start_month == "2027-03"
    assert need.start == plan.start
    assert plan.net_worth == got.due_value
    assert got.need_over == need.net_worth - answer.target >= 0


def test_without_this_years_one_offs(world):
    """Frame 16: a one-off of 2,100 € in February 2027 (a closed month) added back to today's
    net worth, the goal walked without it: never later than with it. Marked one-off by a
    person: the world's history starts in January 2027, too short for the size rule (phase 10
    §7.18 (f) 1 step 6, amended 5 Dec 2026: three months of history)."""
    _, private = _projected(world)
    _series(world)
    _follow(world, None, goal=_goal(DOABLE))
    line = private.line(date(2027, 2, 20), "-2100.00", name="Elektro Muster")
    (part,) = _book(world, line, "-2100.00", C.HH_ELECTRONICS)
    world.cmd(
        spending_marks.record_one_off,
        OneOffMarkRequest(allocation_id=part.id, answer=SpendingMarkAnswer.ONE_OFF),
        TODAY,
    )
    answer = _answer(world)
    got = _details(world).without_one_offs
    assert got is not None
    assert got.year == 2027 and got.added_back == Decimal("2100.00")
    assert got.value_without == answer.value_today + Decimal("2100.00")
    assert got.on_plan and got.reached == answer.goal_path.plan_reached
    assert got.reached_without is not None and got.reached_without <= got.reached


def _cut_world(world: World) -> None:
    """A plan that asks for more saving than today: a variable want (clothing, 100 € a month at
    three shops, a refund of 100 € beside it) the plan's budget can cut (test_goal_path's
    refund case)."""
    _, private = _projected(world)
    for month, (shop, amount) in enumerate(
        (("Laden Eins", "-120.00"), ("Laden Zwei", "-80.00"), ("Laden Drei", "-100.00")), 1
    ):
        line = private.line(date(2027, month, 12), amount, name=shop)
        _book(world, line, amount, C.HH_CLOTHING)
        line = private.line(date(2027, month, 22), "100.00", name=f"Erstattung {month}")
        _book(world, line, "100.00", C.HH_REFUND)
    _series(world)
    _follow(world, None, goal=_goal(DOABLE))


def test_the_plans_rows_and_the_wants_it_cuts(world):
    """Luis, 4 Dec 2026: „The plan doesn't show what is cut from the wants.“ The plan card's
    rows are the plan's: funds and crypto add up to the plan's monthly amount; the wants line
    is the fixed budget's proposal (the plan's cut), the usual month's wants beside it, and the
    cuts listed are the proposal's own want lines it lowers (GET /household-budget/fixed)."""
    _cut_world(world)
    answer = _answer(world)
    path = answer.goal_path
    assert path is not None and path.extra > 0 and path.wants_budget, path
    save = next(a for a in path.actions if a.kind is GoalPathActionKind.SAVE_MONTHLY)
    assert save.amount == path.monthly
    if save.amount_depot is not None:
        assert save.amount_depot + save.amount_crypto == path.monthly
    got = _details(world).plan_wants
    view = world.query(fixed_budget.fixed_budget, TODAY)
    assert got is not None
    assert view.sides is not None
    assert got.planned == view.sides.proposal.want == path.wants_budget_total
    assert got.usual == view.sides.usual.want
    want_lines = [
        c
        for c in view.sides.proposal_changes
        if c.budget_class is BudgetClass.WANT and c.difference < 0
    ]
    assert got.cuts == want_lines
    assert sum((c.difference for c in got.cuts), Decimal(0)) == got.planned - got.usual
    # the categories the plan lowers are the ones it lists in its own wants budget
    assert {c.key for c in got.cuts if c.fixed_key is None} <= {b.code for b in path.wants_budget}


def test_a_plan_without_a_cut_lists_no_wants(world):
    """On track (the plan asks no more than today): no wants are cut, so none are listed and the
    card keeps „Wünsche höchstens …“."""
    _goal_world(world, "100000.00")
    path = _answer(world).goal_path
    assert path is not None and path.extra == 0
    assert _details(world).plan_wants is None


def test_the_reserve_at_an_earlier_month_end_when_the_newest_is_not_stored(world, dbname):
    """31 March's month-end not stored (its job runs on the 1st, or failed) while January's and
    February's are: the reserve is read at February's, from that month-end's run (phase 10
    §7.23 (f): the reserve's rows take the run's tables, read_tables.USES), next to the goal's
    other values kept in the same call (they once made that lookup raise)."""
    _goal_world(world, DOABLE)
    jan, feb = date(2027, 1, 31), date(2027, 2, 28)
    for end in (jan, feb):
        world.cmd(net_worth.capture_month_end, end)
    lever = _adopt(world).levers.goal_path
    current = world.query(household_scenarios.default_scenario)
    stored = {t.month_end: t.total for t in world.query(goal_tracking.run_totals)}
    walk = [
        GoalPathMonth(month="2027-01", net_worth=stored[jan] + 100),
        GoalPathMonth(month="2027-02", net_worth=stored[feb] - 100),
        *lever.months,
    ]
    early = lever.model_copy(update={"adopted_on": date(2027, 1, 2), "months": walk})
    choice = current.levers.goal_choice.model_copy(
        update={"investment_chosen_on": date(2027, 1, 2)}
    )
    world.cmd(
        household_scenarios.create_scenario,
        HouseholdScenarioCreate(
            name="Basis",
            is_default=True,
            supersedes_id=current.id,
            levers=current.levers.model_copy(update={"goal_path": early, "goal_choice": choice}),
        ),
        adopt=True,
    )
    # THE THROWAWAY TEST DATABASE ONLY: 31 March's stored month-end taken away (a plan is
    # adopted only on a stored newest month-end), its triggers off, so the kept parts are emptied
    with _admin(dbname) as c:
        c.execute("SET session_replication_role = replica")
        c.execute(
            "DELETE FROM valuation_snapshot WHERE workspace_id = %s AND as_of = '2027-03-31'",
            (world.ws,),
        )
    plan_inputs.clear()
    assert sorted(t.month_end for t in world.query(goal_tracking.run_totals)) == [jan, feb]
    got = _details(world)
    assert got.reserve_at is not None and got.reserve_at.month_end == feb


def test_live_progress_month_1_and_reserve_none(world):
    """Live progress is None before adopting and for reserve goals; in month 1 before
    month-end closes it returns `is_first_month=True`, `closed_months=0`, and `tracked_from`."""
    _goal_world(world, DOABLE)
    assert _details(world).live_progress is None

    adopted = _adopt(world)
    answer = _answer(world)
    tracked_1 = world.query(goal_tracking.goal_tracking, TODAY)
    got_1 = _details(world)
    lp_1 = got_1.live_progress
    assert lp_1 is not None
    assert lp_1.is_first_month is True
    assert lp_1.closed_months == 0
    assert lp_1.as_of == TODAY
    assert lp_1.milestone_month == "2027-04"
    assert lp_1.actual_net_worth == answer.value_today
    months = adopted.levers.goal_path.months
    april_target = next(m.net_worth for m in months if m.month == "2027-04")
    assert lp_1.target_net_worth == april_target
    assert lp_1.gap == lp_1.actual_net_worth - lp_1.target_net_worth
    assert lp_1.percent == answer.percent
    assert lp_1.tracked_from == tracked_1.tracked_from == date(2027, 5, 1)

    _follow(world, None, goal=_goal("6", kind=GoalKind.RESERVE_MONTHS))
    assert _details(world).live_progress is None


def test_live_progress_closed_months(world):
    """Once closed month-end snapshots exist, live progress uses the latest closed row with
    `is_first_month=False`, `closed_months >= 1`, and `tracked_from=None`."""
    _goal_world(world, DOABLE)
    jan, feb = date(2027, 1, 31), date(2027, 2, 28)
    for end in (jan, feb):
        world.cmd(net_worth.capture_month_end, end)
    lever = _adopt(world).levers.goal_path
    current = world.query(household_scenarios.default_scenario)
    stored = {t.month_end: t.total for t in world.query(goal_tracking.run_totals)}
    walk = [
        GoalPathMonth(month="2027-01", net_worth=stored[jan] + 100),
        GoalPathMonth(month="2027-02", net_worth=stored[feb] - 250),
        *lever.months,
    ]
    early = lever.model_copy(update={"adopted_on": date(2027, 1, 2), "months": walk})
    choice = current.levers.goal_choice.model_copy(
        update={"investment_chosen_on": date(2027, 1, 2)}
    )
    world.cmd(
        household_scenarios.create_scenario,
        HouseholdScenarioCreate(
            name="Basis",
            is_default=True,
            supersedes_id=current.id,
            levers=current.levers.model_copy(update={"goal_path": early, "goal_choice": choice}),
        ),
        adopt=True,
    )
    got_2 = _details(world)
    lp_2 = got_2.live_progress
    assert lp_2 is not None
    assert lp_2.is_first_month is False
    assert lp_2.closed_months == 2
    assert lp_2.as_of == feb
    assert lp_2.milestone_month == "2027-02"
    assert lp_2.actual_net_worth == stored[feb]
    assert lp_2.target_net_worth == stored[feb] - Decimal("250.00")
    assert lp_2.gap == lp_2.actual_net_worth - lp_2.target_net_worth == Decimal("250.00")
    assert lp_2.percent is not None
    assert lp_2.tracked_from is None


def test_adopted_plan_checklist_split_adds_up_to_adopted_monthly(world):
    """When an adopted plan with a wants cut is current (`not moved`), the live goal recomputes
    under the adopted budget as `on_track` with a smaller `path.monthly` (`extra == 0`). Both
    `goal_path.actions[SAVE_MONTHLY]` and `details.month_progress` must split `adopted.monthly`
    so funds + crypto always equal the monthly target shown on the plan card."""
    _cut_world(world)
    _save(world, investment_split=InvestmentSplit(depot=Decimal("50"), crypto=Decimal("50")))
    pre = _answer(world).goal_path
    assert pre is not None and pre.extra > 0 and pre.monthly is not None
    adopted_monthly = pre.monthly
    _adopt(world)

    after = _answer(world).goal_path
    assert after is not None and after.adopted is not None
    assert not after.adopted.moved
    assert after.adopted.monthly == adopted_monthly
    assert after.monthly is not None and after.monthly < adopted_monthly
    save = next(a for a in after.actions if a.kind is GoalPathActionKind.SAVE_MONTHLY)
    assert save.amount == adopted_monthly
    assert save.amount_depot is not None and save.amount_crypto is not None
    assert save.amount_depot + save.amount_crypto == adopted_monthly

    mp = _details(world).month_progress
    assert mp is not None
    assert mp.depot_target == save.amount_depot
    assert mp.crypto_target == save.amount_crypto
    assert mp.depot_target is not None and mp.crypto_target is not None
    assert mp.depot_target + mp.crypto_target == adopted_monthly == mp.total_target
