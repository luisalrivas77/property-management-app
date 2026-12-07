"""Migration 0067 (docs/phases/phase-6.md §19, D431): statement_import.format accepts `dkb_pdf`
beside the formats of 0027, the downgrade restores 0027's CHECK, and it is refused while a DKB
PDF import exists. The enum CHECK against StatementFormat is test_schema_consistency.py's.
Synthetic data only."""

import pytest
from db.db_support import OWNER, _admin, alembic, create_database, drop_database
from db.test_phase6_migration import _account, _as_owner, _forced, _import, _new_workspace
from psycopg import errors
from sqlalchemy.exc import DBAPIError

HEAD = "0067_dkb_pdf"
PREVIOUS = "0066_series_answers"
OLD = ("csv_camt", "camt", "pdf", "dkb_csv", "card_pdf", "depot_pdf")


def test_a_dkb_pdf_import_is_accepted_beside_the_others(connect, workspaces):
    a, _ = workspaces
    with connect(OWNER, a) as conn:
        account = _account(conn, a)
        for fmt in ("dkb_pdf", "dkb_csv", "camt"):
            assert _import(conn, a, account, format=fmt) is not None
        with pytest.raises(errors.CheckViolation), conn.transaction():
            _import(conn, a, account, format="sparkasse_pdf")


def _format_check(conn) -> str:
    return conn.execute(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conname = 'statement_import_format_check'"
    ).fetchone()[0]


def test_0067_runs_up_down_and_up_on_an_empty_database():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        with _admin(name) as conn:
            assert "dkb_pdf" in _format_check(conn)
        alembic(name, "downgrade", PREVIOUS)
        with _admin(name) as conn:
            check = _format_check(conn)
            assert "dkb_pdf" not in check
            assert all(f"'{f}'" in check for f in OLD)
        alembic(name, "upgrade", HEAD)
    finally:
        drop_database(name)


def test_0067_downgrade_refuses_while_a_dkb_pdf_import_exists():
    """A downgrade never leaves a row the old CHECK refuses; the guard sees rows under forced
    RLS."""
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            _import(conn, ws, _account(conn, ws), format="dkb_pdf")
            forced = _forced(conn)
        reason = "an import is of format dkb_pdf"
        with pytest.raises(DBAPIError, match=f"downgrade of {HEAD} refused: {reason}") as refused:
            alembic(name, "downgrade", PREVIOUS)
        assert isinstance(refused.value.orig, errors.RestrictViolation)
        with _admin(name) as conn:
            assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(HEAD,)]
            assert _forced(conn) == forced
    finally:
        drop_database(name)
