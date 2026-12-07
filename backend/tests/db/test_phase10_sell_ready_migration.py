"""Migration 0063 (docs/phases/phase-10.md §7.26 (b), D373): `reminder_ack.scope_type` accepts
`asset` (a coin) beside 0019's six scopes, the downgrade restores 0062's CHECK exactly, and it
is refused while a row has the scope. Synthetic data only."""

import uuid

import pytest
from db.db_support import _admin, alembic, create_database, drop_database
from db.test_phase6_migration import _as_owner, _forced, _new_workspace
from psycopg import errors
from sqlalchemy.exc import DBAPIError

HEAD = "0063_sell_ready_scope"
PREVIOUS = "0062_table_data_version"


def _check(conn) -> str:
    return conn.execute(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conname = 'reminder_ack_scope_type_check'"
    ).fetchone()[0]


def _ack(conn, ws, scope_type: str) -> None:
    conn.execute(
        "INSERT INTO reminder_ack (workspace_id, reminder_key, scope_type, scope_id, due_on,"
        " action) VALUES (%s, 'crypto.sell_ready', %s, %s, '2026-12-07', 'done')",
        (ws, scope_type, uuid.uuid4()),
    )


def test_0063_runs_up_down_and_up_and_refuses_while_an_asset_scope_exists():
    name = create_database()
    try:
        alembic(name, "upgrade", PREVIOUS)
        with _admin(name) as conn:
            before = _check(conn)
        assert "'asset'" not in before
        alembic(name, "upgrade", HEAD)
        with _admin(name) as conn:
            assert "'asset'" in _check(conn)
        alembic(name, "downgrade", PREVIOUS)
        with _admin(name) as conn:
            assert _check(conn) == before
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            _ack(conn, ws, "asset")
            with pytest.raises(errors.CheckViolation), conn.transaction():
                _ack(conn, ws, "coin")
            forced = _forced(conn)
        reason = "a reminder_ack row has scope asset"
        with pytest.raises(DBAPIError, match=f"downgrade of {HEAD} refused: {reason}") as refused:
            alembic(name, "downgrade", PREVIOUS)
        assert isinstance(refused.value.orig, errors.RestrictViolation)
        with _admin(name) as conn:
            assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(HEAD,)]
            assert _forced(conn) == forced
    finally:
        drop_database(name)
