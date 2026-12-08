"""Migration 0069 (docs/phases/phase-10.md §7.35 (a), D456, D457): `spending_mark` accepts the
payee answer `payee_subscription` in the payee's shape only, and the nullable `series_amount` on
a payee answer only (positive); the downgrade restores 0066's CHECKs exactly, drops the column
and is refused while a mark uses the new answer or an amount. Synthetic data only."""

import uuid

import pytest
from db.db_support import _admin, alembic, create_database, drop_database
from db.test_phase6_migration import _as_owner, _forced, _new_workspace
from psycopg import errors
from sqlalchemy.exc import DBAPIError

HEAD = "0069_payee_subscription"
PREVIOUS = "0068_carried_counterparty"


def _checks(conn) -> list[str]:
    return [
        row[0]
        for row in conn.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
            " WHERE conname IN ('spending_mark_answer_check', 'spending_mark_target_check',"
            " 'spending_mark_amount_check') ORDER BY conname"
        ).fetchall()
    ]


def _has_amount(conn) -> bool:
    return bool(
        conn.execute(
            "SELECT 1 FROM information_schema.columns"
            " WHERE table_name = 'spending_mark' AND column_name = 'series_amount'"
        ).fetchall()
    )


def _payee_mark(conn, ws, answer: str, amount: str | None = None) -> None:
    conn.execute(
        "INSERT INTO spending_mark (workspace_id, series_key, answer, series_amount)"
        " VALUES (%s, 'SPIELWELT GMBH', %s, %s)",
        (ws, answer, amount),
    )


def test_0069_runs_up_down_and_up_and_refuses_while_a_new_answer_exists():
    name = create_database()
    try:
        alembic(name, "upgrade", PREVIOUS)
        with _admin(name) as conn:
            before = _checks(conn)
            assert not _has_amount(conn)
        assert len(before) == 2 and not any("payee_subscription" in c for c in before)
        alembic(name, "upgrade", HEAD)
        with _admin(name) as conn:
            after = _checks(conn)
            assert _has_amount(conn)
        assert len(after) == 3 and sum("'payee_subscription'" in c for c in after) == 3
        alembic(name, "downgrade", PREVIOUS)
        with _admin(name) as conn:
            assert _checks(conn) == before and not _has_amount(conn)
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            _payee_mark(conn, ws, "payee_subscription")
            _payee_mark(conn, ws, "payee_subscription", "14.99")
            _payee_mark(conn, ws, "payee_auto", "14.99")
            # the new answer is a payee's only, the amount a payee answer's only and positive
            with pytest.raises(errors.CheckViolation), conn.transaction():
                conn.execute(
                    "INSERT INTO spending_mark (workspace_id, series_key, series_interval, answer)"
                    " VALUES (%s, 'K', 'monthly', 'payee_subscription')",
                    (ws,),
                )
            with pytest.raises(errors.CheckViolation), conn.transaction():
                conn.execute(
                    "INSERT INTO spending_mark (workspace_id, allocation_id, answer, series_amount)"
                    " VALUES (%s, %s, 'one_off', 5)",
                    (ws, uuid.uuid4()),
                )
            with pytest.raises(errors.CheckViolation), conn.transaction():
                conn.execute(
                    "INSERT INTO spending_mark"
                    " (workspace_id, series_key, series_interval, answer, series_amount)"
                    " VALUES (%s, 'K', 'monthly', 'hidden', 5)",
                    (ws,),
                )
            with pytest.raises(errors.CheckViolation), conn.transaction():
                _payee_mark(conn, ws, "payee_subscription", "0")
            forced = _forced(conn)
        reason = "a spending mark uses a new answer"
        with pytest.raises(DBAPIError, match=f"downgrade of {HEAD} refused: {reason}") as refused:
            alembic(name, "downgrade", PREVIOUS)
        assert isinstance(refused.value.orig, errors.RestrictViolation)
        with _admin(name) as conn:
            assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(HEAD,)]
            assert _forced(conn) == forced
    finally:
        drop_database(name)
