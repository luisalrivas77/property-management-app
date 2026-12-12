"""Migration 0072 (docs/phases/phase-10.md §7.50 3, D650): `statement_import.period_end`, the
last day of the period a statement states, nullable; the downgrade drops the column and is
refused while an import holds a period end. Synthetic data only."""

import pytest
from db.db_support import _admin, alembic, create_database, drop_database
from db.test_phase6_migration import _account, _as_owner, _forced, _import, _new_workspace
from psycopg import errors
from sqlalchemy.exc import DBAPIError

HEAD = "0072_statement_period_end"
PREVIOUS = "0071_account_extra_iban"


def _column(conn) -> list[tuple]:
    return conn.execute(
        "SELECT data_type, is_nullable FROM information_schema.columns"
        " WHERE table_name = 'statement_import' AND column_name = 'period_end'"
    ).fetchall()


def test_0072_runs_up_down_and_up_and_refuses_while_a_period_end_is_stored():
    name = create_database()
    try:
        alembic(name, "upgrade", PREVIOUS)
        with _admin(name) as conn:
            assert _column(conn) == []
        alembic(name, "upgrade", HEAD)
        with _admin(name) as conn:
            assert _column(conn) == [("date", "YES")]
        alembic(name, "downgrade", PREVIOUS)
        with _admin(name) as conn:
            assert _column(conn) == []
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            account = _account(conn, ws)
            _import(conn, ws, account)  # no period end: nothing to refuse
        alembic(name, "downgrade", PREVIOUS)
        alembic(name, "upgrade", HEAD)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            _import(conn, ws, account, format="card_pdf", period_end="2026-11-30")
            forced = _forced(conn)
        reason = "an import holds a period end"
        with pytest.raises(DBAPIError, match=f"downgrade of {HEAD} refused: {reason}") as refused:
            alembic(name, "downgrade", PREVIOUS)
        assert isinstance(refused.value.orig, errors.RestrictViolation)
        with _admin(name) as conn:
            assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(HEAD,)]
            assert _forced(conn) == forced and "statement_import" in forced
            assert _column(conn) == [("date", "YES")]
    finally:
        drop_database(name)
