"""Migration 0078 (docs/phases/phase-11.md §9, amended with step 3 and its review round): the
job `flag_deductions` of `ai_call`, `deduction_scan.outcome`, the table
`deduction_scan_attempt`, and the downgrade guard. Invented values only."""

import pytest
from db.db_support import APP, OWNER, _admin, _insert, alembic, create_database, drop_database
from db.test_phase6_migration import _as_owner, _new_workspace
from db.test_phase10_budget_calculation_migration import _ai_call
from db.test_phase11_deduction_migration import PRIVILEGES, _line
from psycopg import errors
from sqlalchemy.exc import DBAPIError

HEAD = "0078_flag_deductions_job"
PREVIOUS = "0077_elster"
ATTEMPT = "deduction_scan_attempt"
RLS = "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = %s"
JOB_CHECK = (
    "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'ai_call_job_check'"
)


def _attempt(ws, tx, **overrides) -> dict:
    return {
        "workspace_id": ws,
        "transaction_id": tx,
        "catalogue_version": "2026.1",
        "reason": "output_invalid",
    } | overrides


def test_a_flag_call_is_recorded_and_an_unknown_job_refused(connect, workspaces):
    a, _ = workspaces
    with connect(APP, a) as conn:
        assert _ai_call(conn, a, job="flag_deductions") is not None
        with pytest.raises(errors.CheckViolation):
            _ai_call(conn, a, job="flag")


def test_a_mark_is_read_by_default_or_unreadable(connect, workspaces):
    a, _ = workspaces
    with connect(APP, a) as conn:
        tx, _ = _line(conn, a)
        mark = {"workspace_id": a, "transaction_id": tx, "catalogue_version": "2026.1"}
        _insert(conn, "deduction_scan", mark)
        assert conn.execute("SELECT outcome FROM deduction_scan").fetchall() == [("read",)]
        _insert(
            conn, "deduction_scan", mark | {"catalogue_version": "2026.2", "outcome": "unreadable"}
        )
        with pytest.raises(errors.CheckViolation), conn.transaction():
            _insert(conn, "deduction_scan", mark | {"catalogue_version": "2026.3", "outcome": "x"})


def test_attempts_are_append_only_and_the_workspaces_own(connect, workspaces):
    a, b = workspaces
    with connect(OWNER) as conn:
        granted = {
            p
            for p in PRIVILEGES
            if conn.execute("SELECT has_table_privilege(%s, %s, %s)", (APP, ATTEMPT, p)).fetchone()[
                0
            ]
        }
        assert granted == {"SELECT", "INSERT"}
        assert conn.execute(RLS, (ATTEMPT,)).fetchall() == [(True, True)]
    with connect(APP, a) as conn:
        tx, _ = _line(conn, a)
        call = _ai_call(conn, a, job="flag_deductions")
        _insert(conn, ATTEMPT, _attempt(a, tx, ai_call_id=call))
        _insert(conn, ATTEMPT, _attempt(a, tx, reason="call_failed"))  # a line twice is fine
        with pytest.raises(errors.CheckViolation), conn.transaction():
            _insert(conn, ATTEMPT, _attempt(a, tx, reason="tired"))
        with pytest.raises(errors.InsufficientPrivilege), conn.transaction():
            conn.execute(f"UPDATE {ATTEMPT} SET reason = 'refused'")
        with pytest.raises(errors.InsufficientPrivilege), conn.transaction():
            conn.execute(f"DELETE FROM {ATTEMPT}")
        with pytest.raises(errors.InsufficientPrivilege), conn.transaction():
            _insert(conn, ATTEMPT, _attempt(b, tx))  # another workspace's row


def _refused(name: str) -> None:
    with pytest.raises(DBAPIError, match=f"downgrade of {HEAD} refused") as refused:
        alembic(name, "downgrade", PREVIOUS)
    assert isinstance(refused.value.orig, errors.RestrictViolation)
    with _admin(name) as conn:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(HEAD,)]
        for table in ("ai_call", "deduction_scan", ATTEMPT):  # FORCE RLS is back
            assert conn.execute(RLS, (table,)).fetchall() == [(True, True)], table


@pytest.mark.parametrize("data", ["flag_call", "attempt", "unreadable"])
def test_0078_downgrade_refuses_while_its_data_exists(data):
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            if data == "flag_call":
                _ai_call(conn, ws, job="flag_deductions")
            else:
                tx, _ = _line(conn, ws)
                if data == "attempt":
                    _insert(conn, ATTEMPT, _attempt(ws, tx))
                else:
                    row = {"workspace_id": ws, "transaction_id": tx, "catalogue_version": "2026.1"}
                    _insert(conn, "deduction_scan", row | {"outcome": "unreadable"})
        _refused(name)
    finally:
        drop_database(name)


def test_0078_runs_up_down_and_up_and_restores_the_job_check():
    name = create_database()
    try:
        alembic(name, "upgrade", PREVIOUS)
        with _admin(name) as conn:
            before = conn.execute(JOB_CHECK).fetchall()
        alembic(name, "upgrade", HEAD)
        alembic(name, "downgrade", PREVIOUS)
        with _admin(name) as conn:
            assert conn.execute(JOB_CHECK).fetchall() == before
            assert conn.execute(RLS, ("ai_call",)).fetchall() == [(True, True)]
            assert conn.execute(RLS, (ATTEMPT,)).fetchall() == []
        alembic(name, "upgrade", HEAD)
    finally:
        drop_database(name)
