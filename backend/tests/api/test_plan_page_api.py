"""GET /api/household-goal/plan (phase 10 §7.11 (h), D306) over HTTP: the plan's cards Ziel
reads, English texts and workspace isolation. The service on the database is
tests/db/test_plan_page.py; the cards' arithmetic tests/fixtures/phase10/plan_page.yaml. The
share view („Zum Teilen“, `?view=share` and its five switches) was removed on 4 Dec 2026 with
the plan page."""

import sys
from datetime import UTC, datetime
from pathlib import Path

import pytest
from api_support import ok

# tests/db's helpers import one another bare (test_services_card_import), which resolves only
# while tests/db is on sys.path, as when tests/db is collected; appended, so nothing here is
# shadowed by it.
sys.path.append(str(Path(__file__).parents[1] / "db"))

from db.db_support import _admin
from db.matching_support import World
from db.test_plan_page import _feasible
from db.test_services_health_snapshots import NOW, TODAY

from hausbuch.api.routes import household_plan

pytestmark = pytest.mark.db

PLAN = "/api/household-goal/plan"
FLAT = "Beispielweg 7, Wohnung 3"  # invented
GIRO = "Girokonto Muster"  # invented


@pytest.fixture
def world(app_engine, fresh_workspaces, monkeypatch) -> World:
    monkeypatch.setattr(household_plan, "_today", lambda: TODAY)
    return World(app_engine, fresh_workspaces[0], now=NOW)


@pytest.fixture
def planned(world, dbname) -> World:
    _feasible(world)
    with _admin(dbname) as conn:
        conn.execute("UPDATE property SET label = %s WHERE id = %s", (FLAT, world.property_id))
        conn.execute(
            "UPDATE account SET label = %s WHERE workspace_id = %s AND kind = 'bank_current'"
            " AND purpose = 'private'",
            (GIRO, world.ws),
        )
    return world


def test_without_a_goal(client_a, world):
    got = ok(client_a.get(PLAN))
    assert (got["word"], got["goal"], got["todos"]) == ("none", None, [])
    assert "view" not in got and "switches" not in got


def test_own_view_has_everything(client_a, client_b, planned):
    got = ok(client_a.get(PLAN))
    assert got["word"] == "feasible"
    assert [p["label"] for p in got["assumptions"]["properties"]] == [FLAT]
    assert any(GIRO in a for a in got["heute"]["reserve_accounts"])
    assert [t["code"] for t in got["risks"]["todos"]] == ["living_area_missing"]
    assert got["plan"]["wants"], "the balanced route cuts the restaurant"
    assert isinstance(got["goal"]["target"], str)  # money is a string
    assert isinstance(got["heute"]["above_target"], str)  # GET /household-plan's „Anlegbar jetzt“
    assert ok(client_b.get(PLAN))["word"] == "none"


def test_the_share_query_is_gone(client_a, planned):
    """`?view=share` no longer rounds anything or leaves a label out: the query is ignored."""
    own = ok(client_a.get(PLAN))
    asked = client_a.get(PLAN, params={"view": "share", "round_amounts": "true"})
    assert ok(asked) == own
    assert FLAT in asked.text and GIRO in asked.text


def test_english(client_a, planned):
    got = ok(client_a.get(PLAN, headers={"Accept-Language": "en"}))
    [todo] = got["risks"]["todos"]
    assert todo["action"] == "Enter living area"
    assert todo["text"].startswith("No living area is entered for the flat")


def test_a_kept_answer(client_a, planned, api_app):
    """The route is a kept answer (§7.4): the second read is the kept one."""
    store = api_app.state.kept_answers
    store.clock = lambda: datetime(2026, 11, 21, 10, 0, tzinfo=UTC)
    first = client_a.get(PLAN)
    assert store.counters.hits == 0
    assert FLAT in first.text and GIRO in first.text
    again = client_a.get(PLAN)
    assert store.counters.hits == 1 and again.content == first.content
