"""POST /api/household/payee-names over HTTP (docs/phases/phase-10.md §7.55 3, D660): 201 with
the name stored under the payee group's key and the signed-in member as `set_by`, 404 for a
payee no group holds, 422 for a malformed request; the name shows at once on GET
/api/household/recurring, the Budget's fixed rows and GET /api/household/month-lines (the
write moves the data version, so no kept answer hides it), and never in another workspace.
What decides the name is tests/rules/test_phase10_payee_names.py; invented payees only."""

from datetime import datetime
from uuid import uuid4

import pytest
from api.test_budget_fixed_api import _household, _months, _want, person  # noqa: F401
from api_support import ok
from sqlalchemy import select, text

from hausbuch.db.tables import payee_name as name_table
from hausbuch.services.documents import LOCAL_TIME_ZONE

pytestmark = pytest.mark.db

NAMES = "/api/household/payee-names"
RECURRING = "/api/household/recurring"


def test_a_member_names_a_payee_and_every_list_shows_it(
    app_engine,
    auth_a,
    person,  # noqa: F811
    client_a,
    client_b,
):
    world, _ = _household(app_engine, auth_a.workspace_id)
    (series,) = ok(client_a.get(RECURRING))["series"]
    assert series.get("name") is None and series.get("name_source") is None
    before = _want(client_a)

    response = client_a.post(NAMES, json={"key": series["key"], "name": "Mein Stream"})
    assert response.status_code == 201
    assert response.json() == {"key": series["key"], "name": "Mein Stream", "name_source": "person"}

    (named,) = ok(client_a.get(RECURRING))["series"]
    assert (named["name"], named["name_source"]) == ("Mein Stream", "person")
    want = _want(client_a)
    (row,) = want["fixed"]
    assert (row["name"], row["name_source"]) == ("Mein Stream", "person")
    (joined,) = want["fixed_named"]
    assert (joined["name"], joined["keys"], joined["monthly"]) == (
        "Mein Stream",
        [row["key"]],
        row["monthly"],
    )
    drop = ("fixed", "fixed_named")
    assert {k: v for k, v in want.items() if k not in drop} == {
        k: v for k, v in before.items() if k not in drop
    }
    month = "{:04d}-{:02d}".format(*_months(datetime.now(LOCAL_TIME_ZONE).date(), 1)[0])
    lines = ok(client_a.get("/api/household/month-lines", params={"month": month}))["lines"]
    names = {p["payee"]: p.get("name") for line in lines for p in line["payments"]}
    assert names["Streamdienst Muster"] == "Mein Stream"

    with world.engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.workspace_id', :w, true)"), {"w": str(world.ws)})
        (stored,) = conn.execute(select(name_table.c.source, name_table.c.set_by)).all()
    assert (stored.source, stored.set_by) == ("person", auth_a.user_id)
    # another workspace sees no series and cannot name this one
    assert ok(client_b.get(RECURRING))["series"] == []
    assert client_b.post(NAMES, json={"key": series["key"], "name": "X"}).status_code == 404


def test_an_unknown_payee_is_a_404_and_a_malformed_request_a_422(client_a, auth_a, person):  # noqa: F811
    assert client_a.post(NAMES, json={"key": "KEIN EMPFAENGER", "name": "X"}).status_code == 404
    response = client_a.post(NAMES, json={"allocation_id": str(uuid4()), "name": "X"})
    assert response.status_code == 404
    for wrong in (
        {"name": "X"},
        {"key": "A", "allocation_id": str(uuid4()), "name": "X"},
        {"key": "A", "name": ""},
        {"key": "A", "name": "   "},
        {"key": "A", "name": "x" * 61},
        {"key": "A"},
    ):
        assert client_a.post(NAMES, json=wrong).status_code == 422, wrong
