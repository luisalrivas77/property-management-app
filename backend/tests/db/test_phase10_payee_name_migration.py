"""Migration 0074 (docs/phases/phase-10.md §7.55 3, D660): the append-only table `payee_name`,
the job `name` of `ai_call`, the grants, the source checks, workspace isolation and the
downgrade guard.

RLS, workspace_id and the table list are covered for every table by test_migration.py, the
two data-version mark sets by test_data_version.py, the source values against the enum by
test_schema_consistency.py. Invented values only."""

import pytest
from db.db_support import APP, OWNER, _admin, _insert, alembic, create_database, drop_database
from db.test_phase6_migration import _as_owner, _new_workspace
from db.test_phase10_budget_calculation_migration import _ai_call
from psycopg import errors
from sqlalchemy.exc import DBAPIError

HEAD = "0074_payee_name"
PREVIOUS = "0072_statement_period_end"
TABLE = "payee_name"
PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")


def _ai_row(ws, call, **overrides) -> dict:
    return {
        "workspace_id": ws,
        "key": "STREAMDIENST MUSTER",
        "name": "Streamdienst",
        "source": "ai",
        "ai_call_id": call,
    } | overrides


def _person_row(ws, **overrides) -> dict:
    return {
        "workspace_id": ws,
        "key": "STREAMDIENST MUSTER",
        "name": "Mein Streaming",
        "source": "person",
    } | overrides


def test_app_role_may_only_read_and_insert(connect):
    with connect(OWNER) as conn:
        granted = {
            p
            for p in PRIVILEGES
            if conn.execute("SELECT has_table_privilege(%s, %s, %s)", (APP, TABLE, p)).fetchone()[0]
        }
    assert granted == {"SELECT", "INSERT"}


def test_rows_are_append_only_and_invisible_to_another_workspace(connect, workspaces):
    a, b = workspaces
    with connect(APP, a) as conn:
        call = _ai_call(conn, a, job="name")
        row = _insert(conn, TABLE, _ai_row(a, call))
        _insert(conn, TABLE, _person_row(a))
        for statement in (
            f"UPDATE {TABLE} SET name = 'X' WHERE id = %s",
            f"DELETE FROM {TABLE} WHERE id = %s",
        ):
            with pytest.raises(errors.Error), conn.transaction():
                conn.execute(statement, (row,))
        assert conn.execute(f"SELECT count(*) FROM {TABLE}").fetchone() == (2,)
        conn.execute("SELECT set_config('app.workspace_id', %s, false)", (str(b),))
        assert conn.execute(f"SELECT count(*) FROM {TABLE}").fetchone() == (0,)


@pytest.mark.parametrize(
    "overrides",
    [
        {"source": "model"},  # neither a person nor the AI
        {"source": "person"},  # a person's name with an AI call
        {"ai_call_id": None},  # the AI's name without its call
        {"name": ""},
        {"name": "x" * 61},
        {"key": ""},
    ],
)
def test_a_row_takes_its_sources_fields_only(connect, workspaces, overrides):
    a, _ = workspaces
    with connect(APP, a) as conn:
        call = _ai_call(conn, a, job="name")
        with pytest.raises(errors.CheckViolation):
            _insert(conn, TABLE, _ai_row(a, call, **overrides))


def test_a_call_of_another_workspace_is_refused(connect, workspaces):
    a, b = workspaces
    with connect(APP, b) as conn:
        foreign = _ai_call(conn, b, job="name")
    with connect(APP, a) as conn, pytest.raises(errors.ForeignKeyViolation):
        _insert(conn, TABLE, _ai_row(a, foreign))


def test_0074_downgrade_refuses_while_a_name_or_a_name_call_exists():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            call = _ai_call(conn, ws, job="name")
        with pytest.raises(DBAPIError, match=f"downgrade of {HEAD} refused"):
            alembic(name, "downgrade", PREVIOUS)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            _insert(conn, TABLE, _ai_row(ws, call))
        with pytest.raises(DBAPIError, match=f"downgrade of {HEAD} refused") as refused:
            alembic(name, "downgrade", PREVIOUS)
        assert isinstance(refused.value.orig, errors.RestrictViolation)
        with _admin(name) as conn:
            assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(HEAD,)]
    finally:
        drop_database(name)


def test_0074_runs_up_down_and_up_on_an_empty_database():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        alembic(name, "downgrade", PREVIOUS)
        alembic(name, "upgrade", HEAD)
    finally:
        drop_database(name)
