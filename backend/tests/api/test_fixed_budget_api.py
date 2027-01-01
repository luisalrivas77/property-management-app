"""The fixed budget over HTTP (docs/phases/phase-10.md §7.15 (g), D320–D326): GET
/api/household-budget/fixed reads the proposal, POST saves it with the server's figures and
answers the row with `budget_view` read after the write (into the default scenario, created
here as Durchspielen creates it), and the refusals are 422
household_scenario.budget_invalid. The world is tests/api/test_budget_fixed_api's (six months
before today: salary, a streaming fixed payment, a meal at a different place each month);
invented payees and amounts only. The arithmetic is tests/db/test_fixed_budget.py and
tests/fixtures/phase10/budget_*.yaml."""

from datetime import datetime
from decimal import Decimal

import pytest
from api.test_budget_fixed_api import _household, person  # noqa: F401 (a fixture)

from hausbuch.services.documents import LOCAL_TIME_ZONE

pytestmark = pytest.mark.db

FIXED = "/api/household-budget/fixed"
SCENARIOS = "/api/household-scenarios"


def _code(response) -> str:
    assert response.status_code == 422, response.text
    return response.json()["code"]


def test_read_save_and_refuse_over_http(app_engine, auth_a, person, client_a):  # noqa: F811
    _household(app_engine, auth_a.workspace_id)
    got = client_a.get(FIXED)
    assert got.status_code == 200, got.text
    view = got.json()
    assert view["saved"] is None and view["identity"] is None
    proposal = view["proposal"]
    assert proposal is not None and Decimal(view["income"]) == Decimal("3100.00")
    assert [f["monthly"] for f in proposal["fixed"]] == ["12.99"]

    basis = client_a.post(SCENARIOS, json={"name": "Basis", "is_default": True, "levers": {}})
    assert basis.status_code == 201, basis.text
    amounts = {c["key"]: c["amount"] for c in proposal["categories"]}
    saved = client_a.post(FIXED, json={"amounts": amounts})
    assert saved.status_code == 201, saved.text
    row = saved.json()
    budget = row["levers"]["budget"]
    assert budget["income_at_save"] == "3100.00"
    assert budget["saving_at_save"] == row["budget_view"]["identity"]["saving"]
    assert row["budget_view"]["saved"]["total"] == proposal["total"]
    assert client_a.get(FIXED).json()["saved"] == row["budget_view"]["saved"]

    refused = "household_scenario.budget_invalid"
    assert _code(client_a.post(FIXED, json={"amounts": {"hh_bakery": "5.00"}})) == refused
    assert _code(client_a.post(f"{FIXED}/dismiss", json={"fingerprint": "x"})) == refused
    assert _code(client_a.post(f"{FIXED}/adopt-changes")) == refused


def test_a_collision_is_refused_with_its_amounts(app_engine, auth_a, person, client_a):  # noqa: F811
    """3 Dec 2026: a spending change on a budget line (the streaming payment's code, planned at
    0) and a save that keeps the payment: 422 household_scenario.budget_collision with each
    collision in `collisions`; `resolutions` keeps the budget's amount and drops the change."""
    _household(app_engine, auth_a.workspace_id)
    month = datetime.now(LOCAL_TIME_ZONE).date().strftime("%Y-%m")
    change = {"code": "hh_streaming", "monthly": "0.00", "from_month": month}
    levers = {"spending_changes": [change]}
    basis = client_a.post(SCENARIOS, json={"name": "Basis", "is_default": True, "levers": levers})
    assert basis.status_code == 201, basis.text
    proposal = client_a.get(FIXED).json()["proposal"]
    amounts = {c["key"]: c["amount"] for c in proposal["categories"]}
    refused = client_a.post(FIXED, json={"amounts": amounts})
    assert _code(refused) == "household_scenario.budget_collision"
    # phase 10 D658: streaming is its own group's category (Medien & Unterhaltung)
    assert refused.json()["collisions"] == [
        {"key": "hh_streaming", "budget": "12.99", "change": "0.00"}
    ]
    body = {"amounts": amounts, "resolutions": {"hh_streaming": "budget"}}
    saved = client_a.post(FIXED, json=body)
    assert saved.status_code == 201, saved.text
    assert saved.json()["levers"]["spending_changes"] == []


def test_a_stale_proposal_is_refused_409(app_engine, auth_a, person, client_a):  # noqa: F811
    """§7.18 (c), D349: the proposal's fingerprint as GET served it; a save that sends another
    is refused 409 household_scenario.budget_proposal_changed with nothing stored; today's
    saves, and the answer's `budget_view` carries the fingerprint to send next."""
    _household(app_engine, auth_a.workspace_id)
    basis = client_a.post(SCENARIOS, json={"name": "Basis", "is_default": True, "levers": {}})
    assert basis.status_code == 201, basis.text
    view = client_a.get(FIXED).json()
    mark = view["proposal_fingerprint"]
    assert isinstance(mark, str) and len(mark) == 32
    amounts = {c["key"]: c["amount"] for c in view["proposal"]["categories"]}
    stale = client_a.post(FIXED, json={"amounts": amounts, "proposal_fingerprint": "0" * 32})
    assert stale.status_code == 409, stale.text
    body = stale.json()
    code = "household_scenario.budget_proposal_changed"
    assert (body["error"], body["code"], body["codes"]) == ("conflict", code, [code])
    assert client_a.get(FIXED).json()["saved"] is None
    saved = client_a.post(FIXED, json={"amounts": amounts, "proposal_fingerprint": mark})
    assert saved.status_code == 201, saved.text
    assert saved.json()["budget_view"]["proposal_fingerprint"] == mark


def test_the_category_panels_month_over_http(app_engine, auth_a, person, client_a):  # noqa: F811
    """§7.50 1 (D648): with a saved budget, GET /household-budget serves the running month by
    code (`running.month_codes`, adding up to `month_groups` per group) and GET
    /household-budget/fixed the judgement per class and group (`judgement_groups`), whose
    spent is the group's amount. A meal of 35 EUR on the month's first day (INVENTED)."""
    from datetime import date

    from api_support import ok
    from db.test_services_recurring import _booked

    from hausbuch.schemas.allocation import AllocationCategory as C

    world, private = _household(app_engine, auth_a.workspace_id)
    today = datetime.now(LOCAL_TIME_ZONE).date()
    meal = private.line(date(today.year, today.month, 1), "-35.00", name="Trattoria Neu")
    _booked(world, meal, "-35.00", C.HH_RESTAURANT)
    assert client_a.post(SCENARIOS, json={"name": "Basis", "is_default": True}).status_code == 201
    proposal = ok(client_a.get(FIXED))["proposal"]
    amounts = {c["key"]: c["amount"] for c in proposal["categories"]}
    assert client_a.post(FIXED, json={"amounts": amounts}).status_code == 201

    running = ok(client_a.get("/api/household-budget"))["running"]
    assert running["month"] == today.strftime("%Y-%m")
    codes = running["month_codes"]
    assert {"key": "want", "group": "dining", "category": "hh_restaurant", "amount": "35.00"} in (
        codes
    )
    for group in running["month_groups"]:
        parts = [
            Decimal(c["amount"])
            for c in codes
            if (c["key"], c["group"]) == (group["key"], group["group"])
        ]
        assert sum(parts, Decimal("0.00")) == Decimal(group["amount"])

    fixed_body = ok(client_a.get(FIXED))
    judged = {(j["budget_class"], j["group"]): j for j in fixed_body["judgement_groups"]}
    dining = judged[("want", "dining")]
    assert dining["spent"] == "35.00"
    assert Decimal(dining["left"]) == Decimal(dining["budget"]) - Decimal("35.00")
    rows = fixed_body["judgement"]
    assert all(Decimal(r["difference"]) == Decimal(r["spent"]) - Decimal(r["budget"]) for r in rows)
    totals = fixed_body["judgement_totals"]
    assert Decimal(totals["spent"]) == sum((Decimal(r["spent"]) for r in rows), Decimal("0.00"))
    assert Decimal(totals["budget"]) == sum((Decimal(r["budget"]) for r in rows), Decimal("0.00"))
    assert Decimal(totals["difference"]) == Decimal(totals["spent"]) - Decimal(totals["budget"])
