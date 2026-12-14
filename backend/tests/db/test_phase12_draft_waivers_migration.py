"""Migration 0079 (phase 12 D705 (11)): a waiver may name one draft finding,
`draft:<N|V>:<subject>:<code>`, beside the four claim keys; nothing else is accepted, and a
downgrade refuses while a draft waiver is stored."""

import pytest
from db.db_support import APP, _admin, _insert, alembic, create_database, drop_database
from db.test_phase6_migration import _as_owner, _new_workspace
from db.test_phase12_elster_migration import _user
from psycopg import errors
from sqlalchemy.exc import DBAPIError

HEAD = "0079_elster_draft_waivers"
PREVIOUS = "0078_flag_deductions_job"


def _waiver(conn, ws, key: str) -> dict:
    return {
        "workspace_id": ws,
        "tax_year": 2026,
        "role": "waiver",
        "waiver_key": key,
        "recorded_by": _user(conn, ws),
    }


@pytest.fixture
def scope(connect, workspaces):
    a, _ = workspaces
    with connect(APP, a) as conn:
        yield conn, a


@pytest.mark.parametrize(
    "key",
    ["draft:N:A:anlage_n.church_mismatch", "draft:V:565ccd86-bdc6-5bf9-a75a-285258548d69:wk.afa"],
)
def test_a_draft_finding_may_be_waived(scope, key):
    conn, a = scope
    _insert(conn, "elster_confirmation", _waiver(conn, a, key))


@pytest.mark.parametrize(
    "key", ["draft:X:A:code", "draft:N:A:", "draft:N:A:Code With Space", "drafts:N:A:x"]
)
def test_a_malformed_draft_key_is_refused(scope, key):
    conn, a = scope
    with pytest.raises(errors.CheckViolation):
        _insert(conn, "elster_confirmation", _waiver(conn, a, key))


def test_0079_downgrade_refuses_while_a_draft_waiver_is_stored():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            _insert(conn, "elster_confirmation", _waiver(conn, ws, "draft:N:B:anlage_n.estimate"))
        with pytest.raises(DBAPIError, match=f"downgrade of {HEAD} refused") as refused:
            alembic(name, "downgrade", PREVIOUS)
        assert isinstance(refused.value.orig, errors.RestrictViolation)
    finally:
        drop_database(name)


def test_0079_runs_up_down_and_up_on_an_empty_database():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        alembic(name, "downgrade", PREVIOUS)
        alembic(name, "upgrade", HEAD)
    finally:
        drop_database(name)
