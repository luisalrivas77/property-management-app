"""POST /api/household-plan/play-effects over HTTP (phase 10 §7.14, mockup 33e): read only,
the budget after „Als Budget übernehmen“ for typed levers equals the budget the adopt then
writes, and a saved budget carries its save date. The world is
tests/api/test_budget_fixed_api's (invented payees and amounts); the arithmetic is
tests/db/test_play_effects.py."""

from datetime import datetime

import pytest
from api.test_budget_fixed_api import _household, person  # noqa: F401 (a fixture)

from hausbuch.services.documents import LOCAL_TIME_ZONE

pytestmark = pytest.mark.db

EFFECTS = "/api/household-plan/play-effects"
FIXED = "/api/household-budget/fixed"
SCENARIOS = "/api/household-scenarios"


def test_play_effects_read_only_over_http(app_engine, auth_a, person, client_a):  # noqa: F811
    _household(app_engine, auth_a.workspace_id)
    empty = client_a.post(EFFECTS, json={"levers": {}})
    assert empty.status_code == 200, empty.text
    assert empty.json()["budget"] is None and empty.json()["budget_saved_at"] is None

    basis = client_a.post(SCENARIOS, json={"name": "Basis", "is_default": True, "levers": {}})
    assert basis.status_code == 201, basis.text
    month = datetime.now(LOCAL_TIME_ZONE).strftime("%Y-%m")
    change = {"code": "hh_restaurant", "monthly": "10.00", "from_month": month}
    levers = {**basis.json()["levers"], "spending_changes": [change]}
    got = client_a.post(EFFECTS, json={"levers": levers})
    assert got.status_code == 200, got.text
    preview = got.json()["budget"]
    assert preview is not None and preview["changes"]
    assert len(client_a.get(SCENARIOS).json()) == 1  # nothing written

    row = client_a.post(
        SCENARIOS,
        json={
            "name": "Basis",
            "is_default": True,
            "levers": levers,
            "supersedes_id": basis.json()["id"],
        },
    )
    assert row.status_code == 201, row.text
    adopted = client_a.post(f"{FIXED}/adopt-changes")
    assert adopted.status_code == 201, adopted.text
    assert adopted.json()["budget_view"]["sides"]["saved"] == preview["after"]
    after = client_a.post(EFFECTS, json={"levers": adopted.json()["levers"]}).json()
    assert after["budget_saved_at"] == adopted.json()["created_at"]
