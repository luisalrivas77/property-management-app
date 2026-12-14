"""Migration 0078 (docs/phases/phase-11.md §9, amended with step 3): the job `flag_deductions`
of `ai_call`, and the downgrade guard. Invented values only."""

import pytest
from db.db_support import APP, _admin, alembic, create_database, drop_database
from db.test_phase6_migration import _as_owner, _new_workspace
from db.test_phase10_budget_calculation_migration import _ai_call
from psycopg import errors
from sqlalchemy.exc import DBAPIError

HEAD = "0078_flag_deductions_job"
PREVIOUS = "0077_elster"


def test_a_flag_call_is_recorded_and_an_unknown_job_refused(connect, workspaces):
    a, _ = workspaces
    with connect(APP, a) as conn:
        assert _ai_call(conn, a, job="flag_deductions") is not None
        with pytest.raises(errors.CheckViolation):
            _ai_call(conn, a, job="flag")


def test_0078_downgrade_refuses_while_a_flag_call_exists():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            _ai_call(conn, ws, job="flag_deductions")
        with pytest.raises(DBAPIError, match=f"downgrade of {HEAD} refused") as refused:
            alembic(name, "downgrade", PREVIOUS)
        assert isinstance(refused.value.orig, errors.RestrictViolation)
        with _admin(name) as conn:
            assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(HEAD,)]
    finally:
        drop_database(name)


def test_0078_runs_up_down_and_up_on_an_empty_database():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        alembic(name, "downgrade", PREVIOUS)
        alembic(name, "upgrade", HEAD)
    finally:
        drop_database(name)
