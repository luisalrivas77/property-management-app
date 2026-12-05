"""POST /api/household-budget/keep over HTTP (phase 10 §7.18 (c), (i), D331): a code that is no
budget category (in a household without spending, every code) is refused with
budget_keep.target_invalid, a fixed key no listed fixed payment has with 404, a malformed key or
answer with 422; nothing is kept. A stored keep, its release, its re-adopt and the plan's
missing amount are tests/db/test_budget_keep.py (its world is dated 2027, after the clock this
API runs on)."""

import pytest
from api_support import TOKEN_A, TOKEN_B, auth_for, ok
from db.db_support import _admin

pytestmark = pytest.mark.db

KEEP = "/api/household-budget/keep"
FIXED = "/api/household-budget/fixed"


@pytest.fixture
def sessions(fresh_workspaces, dbname):
    a, b = fresh_workspaces
    auths = {TOKEN_A: auth_for(a), TOKEN_B: auth_for(b)}
    with _admin(dbname) as conn:
        for auth in auths.values():
            conn.execute(
                "INSERT INTO app_user (id, workspace_id, email, display_name)"
                " VALUES (%s, %s, %s, 'Test')",
                (auth.user_id, auth.workspace_id, f"{auth.user_id}@example.test"),
            )
    return auths


def _refused(response, status: int, code: str | None = None) -> None:
    assert response.status_code == status, response.text
    if code is not None:
        assert response.json()["codes"] == [code]


def test_a_keep_on_a_wrong_target_is_refused_and_nothing_is_kept(client_a, client_b, sessions):
    body = {"kind": "category", "key": "hh_restaurant", "answer": "keep"}
    # no spending yet: the household has no budget category, so none can be kept
    _refused(client_a.post(KEEP, json=body), 422, "budget_keep.target_invalid")
    _refused(
        client_a.post(KEEP, json={**body, "key": "rent_cold"}), 422, "budget_keep.target_invalid"
    )
    _refused(
        client_a.post(KEEP, json={**body, "key": "no_such_code"}), 422, "budget_keep.target_invalid"
    )
    fixed = {"kind": "fixed", "key": "00000000-0000-4000-8000-000000000001", "answer": "keep"}
    _refused(client_a.post(KEEP, json=fixed), 404)
    _refused(client_a.post(KEEP, json={**fixed, "key": "not-a-key"}), 422)
    _refused(client_a.post(KEEP, json={**body, "answer": "maybe"}), 422)
    for client in (client_a, client_b):
        assert ok(client.get(FIXED)).get("kept", []) == []
