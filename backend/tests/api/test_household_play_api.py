"""POST /api/household-play/preview and /save over HTTP (docs/phases/phase-10.md §7.17, D328):
Durchspielen with a budget saved by adopting the goal's plan, the state Luis tested on 4 Dec
2026. The preview stores no row and no event, serves the goal's month the screen used to miss
(finding 4), moves the figures for any category, not only those the budget changed (finding
7), and equals what GET answers after the save; the save is one transaction. The world is
tests/db/test_goal_path.py's (rows INVENTED, round values)."""

from decimal import Decimal

import pytest
from api import test_goal_adopt_api as adopt_api
from api_support import ok
from db.test_goal_path import DOABLE
from db.test_goal_tracking import _follow, _series
from db.test_household_goal import _goal
from db.test_plan_inputs import _projected
from sqlalchemy import func, select

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import event as event_table
from hausbuch.db.tables import household_scenario as scenario_table

pytestmark = pytest.mark.db

# the adopt test's fixtures (its frozen clock, client_a's user row, the world), by their names
person = adopt_api.person
world = adopt_api.world

ADOPT = "/api/household-goal/path/adopt"
GOAL = "/api/household-goal"
PLAN = "/api/household-plan"
FIXED = "/api/household-budget/fixed"
SCENARIOS = "/api/household-scenarios"
PREVIEW = "/api/household-play/preview"
SAVE = "/api/household-play/save"


def _counts(world) -> tuple[int, int]:
    with workspace_transaction(world.engine, world.ws) as conn:
        rows = conn.execute(select(func.count()).select_from(scenario_table)).scalar_one()
        events = conn.execute(select(func.count()).select_from(event_table)).scalar_one()
    return rows, events


def _adopted(client, world) -> dict:
    """The goal world with the goal's plan adopted, which saves the proposal as the budget."""
    _projected(world, groceries=True)  # a want (eating out) and a need (groceries)
    _series(world)
    _follow(world, None, goal=_goal(DOABLE))
    adopted = client.post(ADOPT)
    assert adopted.status_code == 201, adopted.text
    fixed = ok(client.get(FIXED))
    assert fixed["saved"] is not None
    return fixed


def _saved_draft(client) -> dict:
    """The draft with nothing changed: the default scenario's income changes and one-offs."""
    (row,) = [r for r in ok(client.get(SCENARIOS)) if r["is_default"]]
    return {
        "income_changes": row["levers"]["income_changes"],
        "one_offs": row["levers"]["one_offs"],
    }


def _cancelled(fixed: dict) -> list[str]:
    """The fixed wants the saved budget cancels (the goal's plan cancelled eating out)."""
    cancelled = [f["key"] for f in fixed["saved"]["fixed"] if f["cancelled"]]
    assert cancelled
    return cancelled


def _investable(plan: dict) -> list[str]:
    return [m["investable"] for m in plan["months"]]


def test_the_preview_stores_nothing_and_serves_the_goals_month(client_a, world):
    fixed = _adopted(client_a, world)
    goal = ok(client_a.get(GOAL))
    # finding 4: adopting sets the spending choice and cuts every change from the budget's
    # lines; since §7.18 (m) 4 `reached_with_budget` is then the walk with the budget, `reached`
    assert goal["choice"]["spending"] == "own"
    assert goal["reached"] is not None and goal["reached_with_budget"] == goal["reached"]
    before = _counts(world)

    today = ok(client_a.post(PREVIEW, json=_saved_draft(client_a)))
    assert today["goal_reached"] == goal["reached"]
    assert today["budget"] == fixed["sides"]["saved"]

    # groceries: a category the goal's plan did not touch (its usual month is 0 € beside the
    # weekly market, a fixed payment)
    draft = {
        **_saved_draft(client_a),
        "amounts": {**fixed["saved"]["amounts"], "hh_groceries": "50.00"},
        "cancelled": _cancelled(fixed),
        "one_offs": [{"month": "2027-09", "amount": "-500.00", "label": "Küche"}],
    }
    changed = ok(client_a.post(PREVIEW, json=draft))
    # finding 7: a category the budget did not change moves the figures too
    assert Decimal(changed["budget"]["total"]) == Decimal(today["budget"]["total"]) + 50
    assert _investable(changed["plan"]) != _investable(today["plan"])
    assert changed["goal_reached"] is not None
    assert changed["effects"]["budget"] is None
    # compared with the saved budget, line by line (frame 13's list)
    assert changed["budget_before"] == fixed["sides"]["saved"]
    assert [(c["key"], c["after"]) for c in changed["changes"]] == [("hh_groceries", "50.00")]
    # finding 2: nothing was written, Monat's budget is the saved one
    assert _counts(world) == before
    assert ok(client_a.get(FIXED))["saved"] == fixed["saved"]


def test_the_save_writes_what_the_preview_showed(client_a, world):
    fixed = _adopted(client_a, world)
    draft = {
        "amounts": {"hh_dining": "20.00"},
        "cancelled": _cancelled(fixed),
        "income_changes": [
            {"monthly_net": "-200.00", "from_month": "2027-06", "to_month": "2027-08"}
        ],
        "one_offs": [
            {"month": "2027-09", "amount": "-500.00", "label": "Küche", "paid_from": "reserve"}
        ],
    }
    preview = ok(client_a.post(PREVIEW, json=draft))
    before = _counts(world)

    saved = client_a.post(SAVE, json=draft)
    assert saved.status_code == 201, saved.text
    body = saved.json()
    assert body["levers"]["one_offs"] == [
        {
            "month": "2027-09",
            "amount": "-500.00",
            "source": "typed",
            "label": "Küche",
            "paid_from": "reserve",
        }
    ]
    assert body["levers"]["budget"]["amounts"]["hh_dining"] == "20.00"
    assert body["budget_view"]["sides"]["saved"] == preview["budget"]
    # two rows (the levers, then the budget), each with its event
    assert _counts(world) == (before[0] + 2, before[1] + 2)
    after = ok(client_a.post(PREVIEW, json=_saved_draft(client_a)))
    assert _investable(ok(client_a.get(PLAN))) == _investable(preview["plan"])
    assert after["goal_reached"] == preview["goal_reached"]


def test_a_refused_budget_writes_neither(client_a, world):
    fixed = _adopted(client_a, world)
    before = _counts(world)
    draft = {
        "amounts": {**fixed["saved"]["amounts"], "hh_tax_refund": "10.00"},
        "income_changes": [{"monthly_net": "-200.00", "from_month": "2027-06"}],
        "one_offs": [],
    }
    for path in (PREVIEW, SAVE):
        got = client_a.post(path, json=draft)
        assert got.status_code == 422, got.text
        assert got.json()["code"] == "household_scenario.budget_invalid"
    assert _counts(world) == before
    (row,) = [r for r in ok(client_a.get(SCENARIOS)) if r["is_default"]]
    assert row["levers"]["income_changes"] == []


def test_a_one_off_from_the_investments_waits_for_the_walk(client_a, world):
    _adopted(client_a, world)
    before = _counts(world)
    draft = {
        **_saved_draft(client_a),
        "one_offs": [{"month": "2027-09", "amount": "-500.00", "paid_from": "investments"}],
    }
    for path in (PREVIEW, SAVE):
        got = client_a.post(path, json=draft)
        assert got.status_code == 422, got.text
        assert got.json()["code"] == "household_scenario.one_off_invalid"
    assert _counts(world) == before


def test_nothing_changed_writes_nothing(client_a, world):
    _adopted(client_a, world)
    before = _counts(world)
    got = client_a.post(SAVE, json=_saved_draft(client_a))
    assert got.status_code == 201, got.text
    assert _counts(world) == before
