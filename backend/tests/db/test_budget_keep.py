"""Phase 10 §7.18 (c), (d), D331, D332, on the database: POST /household-budget/keep's command
(services.budget_keep), the keeps in force on GET /household-budget/fixed and on the goal's
plan, the re-adopt of §7.18 (c) 5, „Budget prüfen“'s `kept_cut`, and GET /household-goal/
details' `kept_plan` and the two bridges. The arithmetic is tests/fixtures/phase10/
budget_keep.yaml and budget_bridge.yaml (tests/rules/test_phase10_budget_keep.py, _bridge.py).
The world is test_goal_path's (test_plan_inputs._projected): rows INVENTED, round values; the
goal of 320,000 € by December 2028 needs 72 € a month more, which the plan finds by cancelling
the restaurant (a fixed want of 300 €) whole."""

from decimal import Decimal

import pytest
from db.matching_support import World
from db.test_goal_path import _adopt, _answer, _goal_world
from db.test_services_health_snapshots import NOW, TODAY
from sqlalchemy import func, select

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import budget_keep as keep_table
from hausbuch.db.tables import event as event_table
from hausbuch.db.tables import household_scenario as scenario_table
from hausbuch.rules.errors import (
    BUDGET_KEEP_TARGET_INVALID,
    HOUSEHOLD_SCENARIO_BUDGET_PROPOSAL_CHANGED,
)
from hausbuch.rules.plan import projection as N_SPREAD
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.budget import BudgetKeepAnswer, BudgetKeepKind, BudgetTriggerKind
from hausbuch.schemas.plan import BudgetKeepRequest, FixedBudgetSave, GoalPathState
from hausbuch.services import budget_keep, goal_details, household_scenarios
from hausbuch.services import fixed_budget as fixed_service
from hausbuch.services.errors import (
    BudgetProposalChangedError,
    NotFoundError,
    RuleViolationError,
)

pytestmark = pytest.mark.db


@pytest.fixture(autouse=True)
def _above_target_at_once(monkeypatch):
    """Phase 10 §7.25 (b), D363: these figures were worked for the walk that invests the money
    above the reserve target in the first month (D301 (a) 3); the default is now 12 months, so
    the file runs with the at-once spread (the lever's value 1), which D363 keeps."""
    monkeypatch.setattr(N_SPREAD, "ABOVE_TARGET_MONTHS", 1)


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0], now=NOW)


def _keep(world: World, kind: BudgetKeepKind, key: str, answer=BudgetKeepAnswer.KEEP):
    return world.cmd(budget_keep.record_keep, BudgetKeepRequest(kind=kind, key=key, answer=answer))


def _fixed(world: World):
    return world.query(fixed_service.fixed_budget, TODAY, None, None)


def _restaurant(world: World):
    (f,) = [f for f in _fixed(world).proposal.fixed if f.category is C.HH_RESTAURANT]
    return f


def test_a_kept_fixed_want_is_never_cut_and_the_plan_says_what_is_missing(world):
    _goal_world(world)
    rest = _restaurant(world)
    assert rest.cancelled and not rest.kept  # the plan's cut: cancelled whole
    before = _answer(world).goal_path
    assert before.room == Decimal("269.00") and before.extra == Decimal("72.00")
    kept = _keep(world, BudgetKeepKind.FIXED, str(rest.key))
    # kept_on: the database's clock at the insert (clock_timestamp), not the test's NOW
    assert [(k.kind, k.fixed_key, k.amount) for k in kept] == [
        (BudgetKeepKind.FIXED, rest.key, rest.monthly)
    ]
    got = _fixed(world)
    (now,) = [f for f in got.proposal.fixed if f.key == rest.key]
    assert now.kept and not now.cancelled
    assert got.kept == kept
    # the room counts the kept want no more: nothing else gives, so the plan misses the 72 €
    path = _answer(world).goal_path
    assert path.room == Decimal("0.00")
    details = world.query(goal_details.goal_details, TODAY)
    k = details.kept_plan
    assert k is not None and (k.missing, k.room) == (Decimal("72.00"), Decimal("0.00"))
    assert k.smaller is not None and k.smaller < Decimal("320000.00")
    assert k.later is None or k.later > "2028-12"
    # the answer and its event are stored once; the event names the interval, never the payee
    with workspace_transaction(world.engine, world.ws) as conn:
        assert conn.execute(select(func.count()).select_from(keep_table)).scalar_one() == 1
        (payload,) = conn.execute(
            select(event_table.c.payload).where(
                event_table.c.type == "household.budget_keep_recorded"
            )
        ).scalars()
    assert payload == {"category": None, "interval": "monthly", "answer": "keep"}
    # released: the plan cuts it again
    assert _keep(world, BudgetKeepKind.FIXED, str(rest.key), BudgetKeepAnswer.RELEASE) == []
    assert _restaurant(world).cancelled
    assert _answer(world).goal_path.room == Decimal("269.00")
    assert world.query(goal_details.goal_details, TODAY).kept_plan is None


def test_a_keep_on_the_adopted_plans_cut_adopts_the_plan_again(world):
    """§7.18 (c) 5 (Q-O205, the default): the plan's written budget cancels the restaurant;
    keeping it adopts the plan again in the same tap. With the restaurant kept nothing else
    gives, so the plan is step 2 (the return needed, no extra) and writes no budget: the
    household's own budget before the path (none) is in force again."""
    _goal_world(world)
    adopted = _adopt(world)
    assert [f.cancelled for f in adopted.levers.budget.fixed] == [True]
    _keep(world, BudgetKeepKind.FIXED, str(_restaurant(world).key))
    row = world.query(household_scenarios.default_scenario)
    assert row.supersedes_id == adopted.id
    assert row.levers.goal_path.state is GoalPathState.DOABLE_RETURN
    assert row.levers.goal_path.extra == Decimal("0.00")
    assert row.levers.budget is None
    assert BudgetTriggerKind.KEPT_CUT not in {t.kind for t in _fixed(world).triggers}


def test_an_own_budget_that_cuts_a_kept_item_raises_budget_pruefen(world):
    """§7.18 (c) 5: a budget the household saved itself is not rewritten; „Budget prüfen“
    fires with `kept_cut`, its fingerprint naming the payment."""
    _goal_world(world)
    rest = _restaurant(world)
    world.cmd(fixed_service.save_budget, FixedBudgetSave(amounts={}, cancelled=[rest.key]))
    saved = world.query(household_scenarios.default_scenario)
    before = _fixed(world)
    _keep(world, BudgetKeepKind.FIXED, str(rest.key))
    assert world.query(household_scenarios.default_scenario).id == saved.id
    got = _fixed(world)
    (trigger,) = [t for t in got.triggers if t.kind is BudgetTriggerKind.KEPT_CUT]
    assert (trigger.key, trigger.saved, trigger.now) == (rest.key, Decimal("0"), rest.monthly)
    assert got.fingerprint != before.fingerprint and got.todos != []


def test_the_bridges_close_on_the_plans_proposal(world):
    _goal_world(world)
    d = world.query(goal_details.goal_details, TODAY)
    one, two = d.budget_bridge, d.cuts_bridge
    assert one is not None and one.source == "proposal"
    assert one.plan == d.plan_from.monthly and one.anlegbar == d.plan_from.anlegbar
    assert one.extra_saving >= 0  # the proposal saves at least what the plan needs
    assert one.saving + one.rental_cash - one.buffer == one.invested == one.plan + one.extra_saving
    assert two is not None and two.extra == Decimal("72.00")
    assert two.cuts == sum((c.before - c.after for c in d.plan_wants.cuts), Decimal("0.00"))
    # adopted and followed: chain 1 reads the saved budget
    _adopt(world)
    after = world.query(goal_details.goal_details, TODAY).budget_bridge
    assert after is not None and after.source == "saved"


def test_a_target_that_is_no_budget_item_is_refused(world):
    _goal_world(world)
    with pytest.raises(RuleViolationError) as refused:
        _keep(world, BudgetKeepKind.CATEGORY, "hh_rent")  # housing's code, not its category
    assert list(refused.value.codes) == [BUDGET_KEEP_TARGET_INVALID]
    with pytest.raises(RuleViolationError):
        _keep(world, BudgetKeepKind.CATEGORY, "no_such_code")
    with pytest.raises(RuleViolationError):
        _keep(world, BudgetKeepKind.FIXED, "not-a-uuid")
    with pytest.raises(NotFoundError):
        _keep(world, BudgetKeepKind.FIXED, "00000000-0000-4000-8000-000000000000")
    assert _keep(world, BudgetKeepKind.CATEGORY, C.HH_DINING.value)[0].key is C.HH_DINING


def _save_of(view, mark: str | None = "shown") -> FixedBudgetSave:
    """„Budget übernehmen“'s body for the proposal `view` showed (fixedBudget.tsx
    useSaveProposal): its amounts, its cancelled fixed wants and, unless None, its
    fingerprint."""
    p = view.proposal
    return FixedBudgetSave(
        amounts={c.key: c.amount for c in p.categories},
        cancelled=[f.key for f in p.fixed if f.cancelled],
        proposal_fingerprint=view.proposal_fingerprint if mark == "shown" else mark,
    )


def _rows(world: World) -> int:
    with workspace_transaction(world.engine, world.ws) as conn:
        return conn.execute(select(func.count()).select_from(scenario_table)).scalar_one()


def test_a_save_of_a_proposal_that_is_no_longer_todays_is_refused(world):
    """§7.18 (c), D349, the bug of 5 Dec 2026: „Budget übernehmen“ pressed while the reload
    after „Behalten“ still ran sent the proposal from before the keep; after „Nicht mehr
    behalten“ the same race sent the kept one. With the fingerprint the screen showed, each is
    refused household_scenario.budget_proposal_changed and nothing is stored; today's saves;
    a save without one is not compared (Durchspielen's own amounts)."""
    _goal_world(world)
    rest = _restaurant(world)
    cut = _fixed(world)
    assert cut.proposal_fingerprint is not None
    _keep(world, BudgetKeepKind.FIXED, str(rest.key))
    kept = _fixed(world)
    assert kept.proposal_fingerprint not in (None, cut.proposal_fingerprint)
    rows = _rows(world)
    with pytest.raises(BudgetProposalChangedError) as refused:
        world.cmd(fixed_service.save_budget, _save_of(cut))
    assert refused.value.code == HOUSEHOLD_SCENARIO_BUDGET_PROPOSAL_CHANGED
    assert _rows(world) == rows
    # released: the proposal cuts the restaurant again, the same proposal as before the keep
    _keep(world, BudgetKeepKind.FIXED, str(rest.key), BudgetKeepAnswer.RELEASE)
    released = _fixed(world)
    assert released.proposal_fingerprint == cut.proposal_fingerprint
    with pytest.raises(BudgetProposalChangedError):
        world.cmd(fixed_service.save_budget, _save_of(kept))
    assert _rows(world) == rows
    assert world.query(household_scenarios.default_scenario).levers.budget is None
    # today's proposal with today's fingerprint saves, the restaurant cancelled as shown
    world.cmd(fixed_service.save_budget, _save_of(released))
    saved = world.query(household_scenarios.default_scenario).levers.budget
    assert [f.cancelled for f in saved.fixed] == [True]
    # without a fingerprint the save is the household's own amounts, not compared
    world.cmd(fixed_service.save_budget, _save_of(kept, None))
    saved = world.query(household_scenarios.default_scenario).levers.budget
    assert [f.cancelled for f in saved.fixed] == [False]


def test_the_fingerprint_ignores_a_write_that_leaves_the_proposal(world):
    """D349: only what the save consumes; a write that moves no amount, no cancelled want and
    no keep (an own budget saved here: a new default row, a new data version) keeps it."""
    _goal_world(world)
    before = _fixed(world)
    row = world.query(household_scenarios.default_scenario)
    world.cmd(fixed_service.save_budget, FixedBudgetSave(amounts={}))
    assert world.query(household_scenarios.default_scenario).id != row.id
    after = _fixed(world)
    assert after.proposal == before.proposal
    assert after.proposal_fingerprint == before.proposal_fingerprint
