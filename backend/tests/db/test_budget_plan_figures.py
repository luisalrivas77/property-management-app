"""Phase 10 §7.18 (m), found by the Durchspielen build (5 Dec 2026), on the database: with a
saved fixed budget (written by adopting the goal's plan) the plan's savings-rate stretches
count the budget's total from its first month, as the walk does (D321); and a spending choice
adopted as a budget answers `reached_with_budget` from the walk with the budget, not None.
The world is test_goal_path's (invented, round values; dated 2027); the arithmetic of the rate
is tests/fixtures/phase10/budget_rate.yaml."""

import pytest
from db.matching_support import World
from db.test_goal_path import _adopt, _answer, _goal_world, _save
from db.test_services_health_snapshots import NOW, TODAY

from hausbuch.schemas.plan import GoalChoice, GoalSpending
from hausbuch.services import fixed_budget as fixed_service
from hausbuch.services import plan as plan_service

pytestmark = pytest.mark.db


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0], now=NOW)


def _rates(world: World):
    return world.query(plan_service.household_plan, TODAY).spending_play.rates


def _at(rates, month: str):
    (s,) = [s for s in rates if s.from_month <= month <= s.to_month]
    return s


def test_the_rate_counts_the_saved_budget_from_its_first_month(world):
    _goal_world(world)
    before = _rates(world)
    _adopt(world)
    saved = world.query(fixed_service.fixed_budget, TODAY, None, None).saved
    assert saved is not None
    after = _rates(world)
    first = saved.from_month
    was, now = _at(before, first), _at(after, first)
    # the budget's total is the month's regular spending, so the rate moves with it
    assert now.regular_spending == saved.total != was.regular_spending
    assert now.rate is not None and was.rate is not None
    assert (now.rate > was.rate) == (saved.total < was.regular_spending)


def test_a_choice_adopted_as_a_budget_says_when_the_goal_is_reached_with_it(world):
    _goal_world(world)
    _adopt(world)
    _save(world, goal_choice=GoalChoice(spending=GoalSpending.WANTS_ONLY, spending_chosen_on=TODAY))
    got = _answer(world)
    assert got.choice is not None and got.choice.spending is GoalSpending.WANTS_ONLY
    assert got.reached is not None
    assert got.reached_with_budget == got.reached
