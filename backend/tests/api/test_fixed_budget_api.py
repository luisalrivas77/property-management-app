"""The fixed budget over HTTP (docs/phases/phase-10.md §7.15 (g), D320–D326): GET
/api/household-budget/fixed reads the proposal, POST saves it with the server's figures and
answers the row with `budget_view` read after the write (into the default scenario, created
here as Durchspielen creates it), and the refusals are 422
household_scenario.budget_invalid. The world is tests/api/test_budget_fixed_api's (six months
before today: salary, a streaming fixed payment, a meal at a different place each month);
invented payees and amounts only. The arithmetic is tests/db/test_fixed_budget.py and
tests/fixtures/phase10/budget_*.yaml."""

from decimal import Decimal

import pytest
from api.test_budget_fixed_api import _household, person  # noqa: F401 (a fixture)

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
