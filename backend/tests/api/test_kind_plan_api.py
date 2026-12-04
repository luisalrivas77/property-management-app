"""The Plan row on GET /api/assets/performance (docs/phases/phase-10.md §7.14,
services/kind_plan.py): none without a typed rate or a plan; the rate typed on the default
household scenario shows on its kind's row, and another workspace's rate does not. The
reads and the arithmetic are tests/db/test_services_kind_plan.py and
tests/rules/test_kind_plan.py."""

import pytest
from api_support import TOKEN_A, TOKEN_B, auth_for, create, ok
from db.db_support import _admin

pytestmark = pytest.mark.db

PERFORMANCE = "/api/assets/performance"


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


def test_the_typed_rate_makes_the_row(client_a, client_b, sessions):
    seen = ok(client_a.get(PERFORMANCE))
    assert seen["etf_plan"] is None and seen["crypto_plan"] is None
    # Nothing held: no legend percents (rules/kind_shares.py)
    assert seen["kind_percents"] is None
    create(
        client_a,
        "/api/household-scenarios",
        {"name": "Basis", "is_default": True, "levers": {"value_change": {"depot": "0.07"}}},
    )
    seen = ok(client_a.get(PERFORMANCE))
    assert seen["crypto_plan"] is None
    etf = seen["etf_plan"]
    assert (etf["rate"], etf["yearly_return"], etf["word"]) == ("0.07", None, "open")
    assert etf["monthly"] is None and etf["months"] == []
    assert ok(client_b.get(PERFORMANCE))["etf_plan"] is None
