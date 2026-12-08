"""Migration 0068 (docs/phases/phase-6.md §19 (b″), D436): `carried_counterparty`, the IBAN a
line skipped by D433 stated, carried to the line that covers it. Append-only, one row per line,
the grants, workspace isolation and the downgrade guard.

RLS, workspace_id and the table list are covered for every table by test_migration.py, the
two data-version mark sets by test_data_version.py. Synthetic values only."""

import hashlib
import uuid

import pytest
from db.db_support import APP, OWNER, _admin, _insert, alembic, create_database, drop_database
from db.test_phase2_migrations import _transaction
from db.test_phase6_migration import _account, _as_owner, _import, _new_workspace
from psycopg import errors
from sqlalchemy.exc import DBAPIError

HEAD = "0068_carried_counterparty"
PREVIOUS = "0067_dkb_pdf"
TABLE = "carried_counterparty"
PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")


def _line(conn, ws) -> tuple[uuid.UUID, uuid.UUID]:
    """A DKB PDF line without an IBAN, and the CSV import whose skipped line stated one."""
    account = _account(conn, ws)
    pdf = _import(conn, ws, account, format="dkb_pdf")
    csv = _import(conn, ws, account, format="dkb_csv")
    line = _transaction(conn, ws, account, pdf, line=uuid.uuid4().bytes)
    return line, csv


def _carry(ws, line, source, **overrides) -> dict:
    return {
        "workspace_id": ws,
        "transaction_id": line,
        "source_import_id": source,
        "iban_hmac": hashlib.sha256(b"synthetic-iban").digest(),
        "iban_masked": "DE00 **** 0000",
    } | overrides


def test_app_role_may_only_read_and_insert(connect):
    with connect(OWNER) as conn:
        granted = {
            p
            for p in PRIVILEGES
            if conn.execute("SELECT has_table_privilege(%s, %s, %s)", (APP, TABLE, p)).fetchone()[0]
        }
    assert granted == {"SELECT", "INSERT"}


def test_a_line_keeps_its_first_carried_iban(connect, workspaces):
    a, _ = workspaces
    with connect(APP, a) as conn:
        line, csv = _line(conn, a)
        _insert(conn, TABLE, _carry(a, line, csv, bic="TESTDEFFXXX", counterparty_name="Muster"))
        other = hashlib.sha256(b"another-iban").digest()
        with pytest.raises(errors.UniqueViolation), conn.transaction():
            _insert(conn, TABLE, _carry(a, line, csv, iban_hmac=other))


@pytest.mark.parametrize(
    "overrides",
    [
        {"iban_hmac": b"short"},
        {"iban_masked": ""},
        {"bic": "TOOLONGBIC123"},
        {"counterparty_name": ""},
        {"stated_name": ""},
    ],
)
def test_a_carry_takes_only_its_values(connect, workspaces, overrides):
    a, _ = workspaces
    with connect(APP, a) as conn:
        line, csv = _line(conn, a)
        with pytest.raises(errors.CheckViolation):
            _insert(conn, TABLE, _carry(a, line, csv, **overrides))


def test_a_carry_names_a_line_and_an_import_of_its_workspace(connect, workspaces):
    a, _ = workspaces
    with connect(APP, a) as conn:
        line, csv = _line(conn, a)
        with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
            _insert(conn, TABLE, _carry(a, uuid.uuid4(), csv))
        with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
            _insert(conn, TABLE, _carry(a, line, uuid.uuid4()))


@pytest.mark.parametrize(
    "statement", ["UPDATE {t} SET id = id WHERE id = %s", "DELETE FROM {t} WHERE id = %s"]
)
def test_rows_are_append_only_even_for_the_owner(connect, workspaces, statement):
    a, _ = workspaces
    with connect(OWNER, a) as conn:
        line, csv = _line(conn, a)
        row = _insert(conn, TABLE, _carry(a, line, csv))
        with pytest.raises(errors.RestrictViolation, match="append-only"):
            conn.execute(statement.format(t=TABLE), (row,))


def test_the_table_cannot_be_truncated(connect, workspaces):
    with connect(OWNER, workspaces[0]) as conn, pytest.raises(errors.RestrictViolation):
        conn.execute(f"TRUNCATE {TABLE}")


def test_a_carry_is_invisible_to_another_workspace(connect, workspaces):
    a, b = workspaces
    with connect(APP, a) as conn:
        line, csv = _line(conn, a)
        _insert(conn, TABLE, _carry(a, line, csv))
        assert conn.execute(f"SELECT count(*) FROM {TABLE}").fetchone() == (1,)
        conn.execute("SELECT set_config('app.workspace_id', %s, false)", (str(b),))
        assert conn.execute(f"SELECT count(*) FROM {TABLE}").fetchone() == (0,)
        with pytest.raises(errors.InsufficientPrivilege), conn.transaction():
            _insert(conn, TABLE, _carry(a, line, csv))


def test_0068_runs_up_down_and_up_on_an_empty_database():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        alembic(name, "downgrade", PREVIOUS)
        with _admin(name) as conn:
            assert conn.execute("SELECT to_regclass(%s)", (TABLE,)).fetchone() == (None,)
        alembic(name, "upgrade", HEAD)
    finally:
        drop_database(name)


def test_0068_downgrade_refuses_while_a_carry_exists():
    """A downgrade never drops data; the guard sees rows under forced RLS."""
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            line, csv = _line(conn, ws)
            _insert(conn, TABLE, _carry(ws, line, csv))
        reason = "a carried counterparty IBAN exists"
        with pytest.raises(DBAPIError, match=f"downgrade of {HEAD} refused: {reason}") as refused:
            alembic(name, "downgrade", PREVIOUS)
        assert isinstance(refused.value.orig, errors.RestrictViolation)
        with _admin(name) as conn:
            assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(HEAD,)]
            forced = conn.execute(
                "SELECT relforcerowsecurity FROM pg_class WHERE oid = %s::regclass", (TABLE,)
            ).fetchone()
            assert forced == (True,)
    finally:
        drop_database(name)
