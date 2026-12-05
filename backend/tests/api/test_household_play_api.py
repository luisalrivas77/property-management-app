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


def test_a_one_off_from_the_investments_is_walked_and_a_refund_cannot_be(client_a, world):
    """§7.17 (f), Q-O202: an expense paid from the investments leaves the month's saving and the
    reserve as they are and is taken out of the funds (the walk's arithmetic is
    one_off_paid_from.yaml); a refund paid from the investments is refused, nothing written."""
    _adopted(client_a, world)
    base = _saved_draft(client_a)
    kitchen = {"month": "2027-09", "amount": "-5000.00", "label": "Küche"}
    reserve = ok(client_a.post(PREVIEW, json={**base, "one_offs": [kitchen]}))
    invested = ok(
        client_a.post(PREVIEW, json={**base, "one_offs": [{**kitchen, "paid_from": "investments"}]})
    )
    today = ok(client_a.post(PREVIEW, json=base))
    assert _investable(invested["plan"]) == _investable(today["plan"])
    assert _investable(reserve["plan"]) != _investable(today["plan"])
    assert invested["effects"]["reserve_dip"] is None
    assert reserve["effects"]["reserve_dip"] is not None
    assert invested["plan"]["projection"] != reserve["plan"]["projection"]

    before = _counts(world)
    refund = {**base, "one_offs": [{**kitchen, "amount": "5000.00", "paid_from": "investments"}]}
    for path in (PREVIEW, SAVE):
        got = client_a.post(path, json=refund)
        assert got.status_code == 422, got.text
        assert got.json()["code"] == "household_scenario.one_off_invalid"
    assert _counts(world) == before


def test_nothing_changed_writes_nothing(client_a, world):
    _adopted(client_a, world)
    before = _counts(world)
    got = client_a.post(SAVE, json=_saved_draft(client_a))
    assert got.status_code == 201, got.text
    assert _counts(world) == before


def test_an_income_change_says_its_months_and_why_the_reserve_runs_out(client_a, world):
    """§7.19 (b) 5, D338, Q-O208: an income of 0 from a month on says the income and the
    budget's planned saving in its months, and why the walk uses the reserve up (its target is
    needs only; the walk spends the whole budget and keeps the savings plans running)."""
    _adopted(client_a, world)
    plan = ok(client_a.get(PLAN))
    mean = Decimal(next(s["amount"] for s in plan["surplus"]["rows"] if s["key"] == "mean_income"))
    draft = {
        **_saved_draft(client_a),
        "income_changes": [{"monthly_net": str(-mean), "from_month": "2027-06"}],
    }
    answer = ok(client_a.post(PREVIEW, json=draft))
    [months] = answer["income_months"]
    assert (months["from_month"], months["to_month"]) == ("2027-06", None)
    assert Decimal(months["income"]) == 0
    assert Decimal(months["saving"]) == -Decimal(answer["budget"]["total"])
    out = answer["reserve_runout"]
    assert out is not None and out["month"] == answer["plan"]["projection"]["used_up"]
    assert out["month"] >= "2027-06"
    assert out["target"] == answer["plan"]["reserve"]["target"]
    assert Decimal(out["income"]) == 0 and Decimal(out["loss"]) > 0
    walked = next(m for m in answer["plan"]["months"] if m["month"] == out["month"])
    assert out["free"] == walked["free"]
    # the goal names what its walk invests a month and at which return (§7.19 (b) 3)
    goal = answer["goal"]
    assert goal["walk_monthly"] is not None


def test_an_income_change_saved_after_adopting_raises_plan_pruefen(client_a, world):
    """§7.19 (b) 2, D337: the adopted plan reads as moved once a saved income change moves
    what the plan needs (Luis's test of 5 Dec 2026), not only its own inputs (Q-O192): half
    the income for a year turns the adopted „Machbar“ at the typed rates into one at a higher
    return."""
    _adopted(client_a, world)
    goal = ok(client_a.get(GOAL))
    assert goal["goal_path"]["adopted"]["moved"] is False
    plan = ok(client_a.get(PLAN))
    mean = Decimal(next(s["amount"] for s in plan["surplus"]["rows"] if s["key"] == "mean_income"))
    draft = {
        **_saved_draft(client_a),
        "income_changes": [
            {
                "monthly_net": str((-mean / 2).quantize(Decimal("0.01"))),
                "from_month": "2027-01",
                "to_month": "2027-12",
            }
        ],
    }
    saved = client_a.post(SAVE, json=draft)
    assert saved.status_code == 201, saved.text
    goal = ok(client_a.get(GOAL))
    assert goal["goal_path"]["adopted"]["moved"] is True
    assert "plan_check" in [t["code"] for t in goal["todos"]]
