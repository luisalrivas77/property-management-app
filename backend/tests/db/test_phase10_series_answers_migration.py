"""Migration 0064 (docs/phases/phase-10.md §7.29 (b), D391, D392): `spending_mark` accepts the
series answers `not_subscription` and `running` beside `hidden` and `shown`, in the series'
shape only; the downgrade restores 0063's CHECKs exactly and is refused while a mark uses a
new answer. Synthetic data only."""

import uuid

import pytest
from db.db_support import _admin, alembic, create_database, drop_database
from db.test_phase6_migration import _as_owner, _forced, _new_workspace
from psycopg import errors
from sqlalchemy.exc import DBAPIError

HEAD = "0064_series_answers"
PREVIOUS = "0063_sell_ready_scope"


def _checks(conn) -> list[str]:
    return [
        row[0]
        for row in conn.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
            " WHERE conname IN ('spending_mark_answer_check', 'spending_mark_target_check')"
            " ORDER BY conname"
        ).fetchall()
    ]


def _series_mark(conn, ws, answer: str, interval: str | None = "monthly") -> None:
    conn.execute(
        "INSERT INTO spending_mark (workspace_id, series_key, series_interval, answer)"
        " VALUES (%s, 'MUSTER ABO GMBH', %s, %s)",
        (ws, interval, answer),
    )


def _payment_mark(conn, ws, answer: str) -> None:
    conn.execute(
        "INSERT INTO spending_mark (workspace_id, allocation_id, answer) VALUES (%s, %s, %s)",
        (ws, uuid.uuid4(), answer),
    )


def test_0064_runs_up_down_and_up_and_refuses_while_a_new_answer_exists():
    name = create_database()
    try:
        alembic(name, "upgrade", PREVIOUS)
        with _admin(name) as conn:
            before = _checks(conn)
        assert len(before) == 2 and not any("running" in c for c in before)
        alembic(name, "upgrade", HEAD)
        with _admin(name) as conn:
            after = _checks(conn)
        assert all("'not_subscription'" in c and "'running'" in c for c in after)
        alembic(name, "downgrade", PREVIOUS)
        with _admin(name) as conn:
            assert _checks(conn) == before
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            for answer in ("hidden", "shown", "not_subscription", "running"):
                _series_mark(conn, ws, answer)
            # the new answers are a series' only: not on a payee key, not on a payment
            with pytest.raises(errors.CheckViolation), conn.transaction():
                _series_mark(conn, ws, "running", interval=None)
            with pytest.raises(errors.CheckViolation), conn.transaction():
                _payment_mark(conn, ws, "not_subscription")
            with pytest.raises(errors.CheckViolation), conn.transaction():
                _series_mark(conn, ws, "ended")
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
