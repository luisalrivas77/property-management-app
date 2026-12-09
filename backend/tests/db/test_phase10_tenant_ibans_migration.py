"""Migration 0070 (docs/phases/phase-10.md §7.41 (a), D575–D578): `tenant_iban`, a tenant's
IBANs, and `loan.paying_account_id`. The grants, one IBAN in force per tenant, workspace
isolation, the copy of the tenants' one IBAN, and the downgrade guard.

RLS, workspace_id and the table list are covered for every table by test_migration.py, the
two data-version mark sets by test_data_version.py. Synthetic values only."""

import hashlib
import uuid

import pytest
from db.db_support import APP, OWNER, _admin, _insert, alembic, create_database, drop_database
from db.test_phase2_migrations import _loan
from db.test_phase6_migration import _account, _as_owner, _new_workspace
from psycopg import errors
from sqlalchemy.exc import DBAPIError

HEAD = "0070_tenant_ibans_loan_account"
PREVIOUS = "0069_payee_subscription"
TABLE = "tenant_iban"
PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")
MASKED = "DE00 **** 0000"


def _hmac(seed: bytes = b"synthetic-iban") -> bytes:
    return hashlib.sha256(seed).digest()


def _tenant(conn, ws, **overrides) -> uuid.UUID:
    return _insert(conn, "tenant", {"workspace_id": ws, "full_name": "Mieterin Muster"} | overrides)


def _iban(ws, tenant, **overrides) -> dict:
    return {
        "workspace_id": ws,
        "tenant_id": tenant,
        "iban_masked": MASKED,
        "iban_hmac": _hmac(),
    } | overrides


def test_app_role_may_read_add_remove_and_erase_but_not_truncate(connect):
    with connect(OWNER) as conn:
        granted = {
            p
            for p in PRIVILEGES
            if conn.execute("SELECT has_table_privilege(%s, %s, %s)", (APP, TABLE, p)).fetchone()[0]
        }
    assert granted == {"SELECT", "INSERT", "UPDATE", "DELETE"}


def test_an_iban_is_in_force_once_per_tenant_and_may_come_back_after_its_removal(
    connect, workspaces
):
    a, _ = workspaces
    with connect(APP, a) as conn:
        tenant, other = _tenant(conn, a), _tenant(conn, a)
        first = _insert(conn, TABLE, _iban(a, tenant))
        _insert(conn, TABLE, _iban(a, tenant, iban_hmac=_hmac(b"second")))
        _insert(conn, TABLE, _iban(a, other))  # two tenants may share one, as before
        with pytest.raises(errors.UniqueViolation), conn.transaction():
            _insert(conn, TABLE, _iban(a, tenant))
        conn.execute(f"UPDATE {TABLE} SET removed_at = now() WHERE id = %s", (first,))
        _insert(conn, TABLE, _iban(a, tenant))


@pytest.mark.parametrize(
    "overrides",
    [{"iban_hmac": b"short"}, {"iban_masked": "DE00123"}, {"iban_masked": ""}],
)
def test_a_row_takes_only_a_mask_and_a_hash(connect, workspaces, overrides):
    a, _ = workspaces
    with connect(APP, a) as conn:
        tenant = _tenant(conn, a)
        with pytest.raises(errors.CheckViolation):
            _insert(conn, TABLE, _iban(a, tenant, **overrides))


def test_a_removal_is_not_before_the_iban_was_added(connect, workspaces):
    a, _ = workspaces
    with connect(APP, a) as conn:
        row = _insert(conn, TABLE, _iban(a, _tenant(conn, a)))
        with pytest.raises(errors.CheckViolation):
            conn.execute(
                f"UPDATE {TABLE} SET removed_at = created_at - interval '1 day' WHERE id = %s",
                (row,),
            )


def test_rows_and_the_paying_account_name_rows_of_their_own_workspace(connect, workspaces):
    a, b = workspaces
    with connect(APP, b) as conn:
        foreign_tenant = _tenant(conn, b)
        foreign_account = _account(conn, b)
    with connect(APP, a) as conn:
        with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
            _insert(conn, TABLE, _iban(a, foreign_tenant))
        loan = _loan(conn, a)
        with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
            conn.execute(
                "UPDATE loan SET paying_account_id = %s WHERE id = %s", (foreign_account, loan)
            )
        own = _account(conn, a)
        conn.execute("UPDATE loan SET paying_account_id = %s WHERE id = %s", (own, loan))


def test_a_row_is_invisible_to_another_workspace(connect, workspaces):
    a, b = workspaces
    with connect(APP, a) as conn:
        tenant = _tenant(conn, a)
        _insert(conn, TABLE, _iban(a, tenant))
        assert conn.execute(f"SELECT count(*) FROM {TABLE}").fetchone() == (1,)
        conn.execute("SELECT set_config('app.workspace_id', %s, false)", (str(b),))
        assert conn.execute(f"SELECT count(*) FROM {TABLE}").fetchone() == (0,)
        with pytest.raises(errors.InsufficientPrivilege), conn.transaction():
            _insert(conn, TABLE, _iban(a, tenant))


def test_0070_copies_each_tenants_one_iban_under_forced_rls():
    """The copy runs as the owner without a workspace: tenant's FORCE is lifted for it, so the
    rows arrive (and only for tenants not erased with an IBAN); FORCE is back afterwards."""
    name = create_database()
    try:
        alembic(name, "upgrade", PREVIOUS)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            with_iban = _tenant(conn, ws, iban_masked=MASKED, iban_hmac=_hmac())
            _tenant(conn, ws)
            _insert(conn, "tenant", {"workspace_id": ws, "erased_at": "2026-01-01T00:00:00Z"})
        alembic(name, "upgrade", HEAD)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            rows = conn.execute(
                f"SELECT tenant_id, iban_masked, iban_hmac, removed_at FROM {TABLE}"
            ).fetchall()
            assert rows == [(with_iban, MASKED, _hmac(), None)]
            forced = conn.execute(
                "SELECT relname FROM pg_class WHERE relname IN ('tenant', %s)"
                " AND relforcerowsecurity",
                (TABLE,),
            ).fetchall()
            assert sorted(r[0] for r in forced) == ["tenant", TABLE]
        # Nothing but the copies: the downgrade passes, and the old column still has the IBAN.
        alembic(name, "downgrade", PREVIOUS)
        with _admin(name) as conn:
            assert conn.execute("SELECT to_regclass(%s)", (TABLE,)).fetchone() == (None,)
            _as_owner(conn, ws)
            kept = conn.execute("SELECT iban_hmac FROM tenant WHERE id = %s", (with_iban,))
            assert kept.fetchone() == (_hmac(),)
    finally:
        drop_database(name)


@pytest.mark.parametrize("what", ["second_iban", "removed_iban", "paying_account"])
def test_0070_downgrade_refuses_while_the_new_data_says_more(what):
    """A downgrade never drops data: a second IBAN, a removed one or a paying account would be
    lost with the table or the column."""
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            tenant = _tenant(conn, ws, iban_masked=MASKED, iban_hmac=_hmac())
            copy = _insert(conn, TABLE, _iban(ws, tenant))
            if what == "second_iban":
                _insert(conn, TABLE, _iban(ws, tenant, iban_hmac=_hmac(b"second")))
            elif what == "removed_iban":
                conn.execute(f"UPDATE {TABLE} SET removed_at = now() WHERE id = %s", (copy,))
            else:
                account, loan = _account(conn, ws), _loan(conn, ws)
                conn.execute(
                    "UPDATE loan SET paying_account_id = %s WHERE id = %s", (account, loan)
                )
        with pytest.raises(DBAPIError, match=f"downgrade of {HEAD} refused") as refused:
            alembic(name, "downgrade", PREVIOUS)
        assert isinstance(refused.value.orig, errors.RestrictViolation)
        with _admin(name) as conn:
            assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(HEAD,)]
            forced = conn.execute(
                "SELECT count(*) FROM pg_class WHERE relname IN ('tenant', 'loan', %s)"
                " AND relforcerowsecurity",
                (TABLE,),
            ).fetchone()
            assert forced == (3,)
    finally:
        drop_database(name)


def test_0070_runs_up_down_and_up_on_an_empty_database():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        alembic(name, "downgrade", PREVIOUS)
        alembic(name, "upgrade", HEAD)
    finally:
        drop_database(name)
