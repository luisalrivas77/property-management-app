"""Migration 0087: holding_statement.source accepts `export` beside `report` and `user`, the
downgrade restores 0025's CHECK, and refuses while an `export` row exists. The enum CHECK
against HoldingSource is test_schema_consistency.py's. Synthetic data only."""

from datetime import date
from decimal import Decimal

import pytest
from db.db_support import OWNER, _admin, _insert, alembic, create_database, drop_database
from db.test_phase6_migration import _account, _as_owner, _forced, _new_workspace
from psycopg import errors
from sqlalchemy.exc import DBAPIError

HEAD = "0087_holding_source_export"
PREVIOUS = "0086_web_push"


def _exchange(conn, ws):
    return _account(
        conn,
        ws,
        label="Kraken",
        bank="Kraken",
        kind="exchange",
        provider="Kraken",
        iban_masked=None,
        iban_hmac=None,
    )


def _asset(conn, ws, symbol: str = "BTC"):
    return _insert(
        conn, "asset", {"workspace_id": ws, "kind": "crypto", "symbol": symbol, "name": symbol}
    )


def _holding_statement(conn, ws, account_id, asset_id, source: str):
    return _insert(
        conn,
        "holding_statement",
        {
            "workspace_id": ws,
            "account_id": account_id,
            "asset_id": asset_id,
            "as_of": date(2026, 3, 22),
            "declared_units": Decimal("0.06"),
            "source": source,
        },
    )


def _source_check(conn) -> str:
    return conn.execute(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE conname = 'holding_statement_source_check'"
    ).fetchone()[0]


def test_export_source_is_accepted_beside_report_and_user(connect, workspaces):
    a, _ = workspaces
    with connect(OWNER, a) as conn:
        exchange = _exchange(conn, a)
        btc = _asset(conn, a)
        for source in ("report", "user", "export"):
            assert _holding_statement(conn, a, exchange, btc, source) is not None
        with pytest.raises(errors.CheckViolation), conn.transaction():
            _holding_statement(conn, a, exchange, btc, "magic")


def test_0087_runs_up_down_and_up_on_an_empty_database():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        with _admin(name) as conn:
            assert "export" in _source_check(conn)
        alembic(name, "downgrade", PREVIOUS)
        with _admin(name) as conn:
            check = _source_check(conn)
            assert "export" not in check
            assert all(s in check for s in ("report", "user"))
        alembic(name, "upgrade", HEAD)
    finally:
        drop_database(name)


def test_0087_downgrade_refuses_while_an_export_holding_exists():
    """A downgrade never leaves a row the old CHECK refuses; the guard sees rows under forced
    RLS."""
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            _holding_statement(conn, ws, _exchange(conn, ws), _asset(conn, ws), "export")
            forced = _forced(conn)
        reason = "a holding statement has source export"
        with pytest.raises(DBAPIError, match=f"downgrade of {HEAD} refused: {reason}") as refused:
            alembic(name, "downgrade", PREVIOUS)
        assert isinstance(refused.value.orig, errors.RestrictViolation)
        with _admin(name) as conn:
            assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(HEAD,)]
            assert _forced(conn) == forced
    finally:
        drop_database(name)
