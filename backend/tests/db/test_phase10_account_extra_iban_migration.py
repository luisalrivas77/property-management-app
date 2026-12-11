"""Migration 0071 (docs/phases/phase-10.md §7.47 2, D635): `account_extra_iban`, a depot's extra
(clearing) IBANs. The grants, one IBAN in force per account (D645), the mask and hash checks,
workspace isolation, and the downgrade guard.

RLS, workspace_id and the table list are covered for every table by test_migration.py, the
two data-version mark sets by test_data_version.py. Synthetic values only."""

import hashlib

import pytest
from db.db_support import APP, OWNER, _admin, _insert, alembic, create_database, drop_database
from db.test_phase6_migration import _account, _as_owner, _new_workspace
from psycopg import errors
from sqlalchemy.exc import DBAPIError

HEAD = "0071_account_extra_iban"
PREVIOUS = "0070_tenant_ibans_loan_account"
TABLE = "account_extra_iban"
PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")
MASKED = "DE00 **** 0000"


def _hmac(seed: bytes = b"synthetic-clearing-iban") -> bytes:
    return hashlib.sha256(seed).digest()


def _row(ws, account, **overrides) -> dict:
    return {
        "workspace_id": ws,
        "account_id": account,
        "iban_masked": MASKED,
        "iban_hmac": _hmac(),
    } | overrides


def test_app_role_may_read_add_and_remove_but_never_delete(connect):
    with connect(OWNER) as conn:
        granted = {
            p
            for p in PRIVILEGES
            if conn.execute("SELECT has_table_privilege(%s, %s, %s)", (APP, TABLE, p)).fetchone()[0]
        }
    assert granted == {"SELECT", "INSERT", "UPDATE"}


def test_an_iban_is_in_force_once_per_account_and_may_come_back_after_its_removal(
    connect, workspaces
):
    """§7.47 12 (D645, 0071 amended before it went live): once per account; several depots
    (of one provider, which the write checks) may hold the same IBAN."""
    a, _ = workspaces
    with connect(APP, a) as conn:
        depot, other = _account(conn, a), _account(conn, a)
        first = _insert(conn, TABLE, _row(a, depot))
        _insert(conn, TABLE, _row(a, depot, iban_hmac=_hmac(b"second")))
        with pytest.raises(errors.UniqueViolation), conn.transaction():
            _insert(conn, TABLE, _row(a, depot))
        _insert(conn, TABLE, _row(a, other))
        conn.execute(f"UPDATE {TABLE} SET removed_at = now() WHERE id = %s", (first,))
        _insert(conn, TABLE, _row(a, depot))


@pytest.mark.parametrize(
    "overrides",
    [{"iban_hmac": b"short"}, {"iban_masked": "DE00123"}, {"iban_masked": ""}],
)
def test_a_row_takes_only_a_mask_and_a_hash(connect, workspaces, overrides):
    a, _ = workspaces
    with connect(APP, a) as conn:
        depot = _account(conn, a)
        with pytest.raises(errors.CheckViolation):
            _insert(conn, TABLE, _row(a, depot, **overrides))


def test_a_row_names_an_account_of_its_own_workspace_and_is_invisible_to_another(
    connect, workspaces
):
    a, b = workspaces
    with connect(APP, b) as conn:
        foreign = _account(conn, b)
    with connect(APP, a) as conn:
        with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
            _insert(conn, TABLE, _row(a, foreign))
        _insert(conn, TABLE, _row(a, _account(conn, a)))
        assert conn.execute(f"SELECT count(*) FROM {TABLE}").fetchone() == (1,)
        conn.execute("SELECT set_config('app.workspace_id', %s, false)", (str(b),))
        assert conn.execute(f"SELECT count(*) FROM {TABLE}").fetchone() == (0,)


def test_0071_downgrade_refuses_while_a_row_exists():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            _insert(conn, TABLE, _row(ws, _account(conn, ws)))
        with pytest.raises(DBAPIError, match=f"downgrade of {HEAD} refused") as refused:
            alembic(name, "downgrade", PREVIOUS)
        assert isinstance(refused.value.orig, errors.RestrictViolation)
        with _admin(name) as conn:
            assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(HEAD,)]
    finally:
        drop_database(name)


def test_0071_runs_up_down_and_up_on_an_empty_database():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        alembic(name, "downgrade", PREVIOUS)
        alembic(name, "upgrade", HEAD)
    finally:
        drop_database(name)
