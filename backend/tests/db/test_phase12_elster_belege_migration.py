"""Migration 0082 (docs/phases/phase-12.md §11, D698): the data owner of a Belegabruf call, the
permissions, the fetched certificates and the decisions on them, with their shape checks, the
grants and the downgrade guard.

RLS, workspace_id and the table list are covered for every table by test_migration.py, the two
data-version mark sets by test_data_version.py. Invented values only."""

import pytest
from db.db_support import APP, OWNER, _admin, _insert, alembic, create_database, drop_database
from db.test_phase2_migrations import _document
from db.test_phase6_migration import _as_owner, _forced, _new_workspace
from db.test_phase12_elster_migration import _call, _finish, _granted, _owner, _user
from psycopg import errors
from psycopg.types.json import Jsonb
from sqlalchemy.exc import DBAPIError

HEAD = "0082_elster_belege"
PREVIOUS = "0081_elster_sender"
TABLES = ("elster_permission", "elster_beleg", "elster_beleg_decision")


def _fetch(ws, holder, data_owner, **overrides) -> dict:
    return _call(
        ws,
        purpose="fetch",
        xml_sha256=None,
        owner_id=holder,
        data_owner_id=data_owner,
        **overrides,
    )


@pytest.fixture
def scope(connect, workspaces):
    a, _ = workspaces
    with connect(APP, a) as conn:
        yield conn, a, _owner(conn, a), _owner(conn, a)


def test_grants(connect):
    with connect(OWNER) as conn:
        for table in TABLES:
            assert _granted(conn, table) == {"SELECT", "INSERT"}


def test_a_belegabruf_call_names_whose_data_it_is(scope):
    conn, a, holder, other = scope
    started = _insert(conn, "elster_transmission", _fetch(a, holder, other))
    _insert(
        conn,
        "elster_transmission",
        _finish(
            a, started, purpose="fetch", xml_sha256=None, owner_id=holder, data_owner_id=other,
            outcome="ok", eric_code=0,
        ),
    )  # fmt: skip
    # a fetch without a data owner, a list with one, a validation with one
    for row in (
        _fetch(a, holder, None),
        _call(a, purpose="permission_list", xml_sha256=None, owner_id=holder, data_owner_id=other),
        _call(a, data_owner_id=other),
    ):
        with pytest.raises(errors.CheckViolation), conn.transaction():
            _insert(conn, "elster_transmission", row)
    # a follower carries its started row's data owner
    second = _insert(conn, "elster_transmission", _fetch(a, holder, other))
    with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
        _insert(
            conn,
            "elster_transmission",
            _finish(
                a, second, purpose="fetch", xml_sha256=None, owner_id=holder,
                data_owner_id=holder, outcome="ok", eric_code=0,
            ),
        )  # fmt: skip
    listed = _call(a, purpose="permission_list", xml_sha256=None, owner_id=holder)
    _insert(conn, "elster_transmission", listed)


def test_a_permission_reading(scope):
    conn, a, holder, other = scope
    call = _insert(
        conn,
        "elster_transmission",
        _call(a, purpose="permission", xml_sha256=None, owner_id=holder, data_owner_id=other),
    )
    row = {
        "workspace_id": a,
        "data_owner_id": other,
        "fetcher_owner_id": holder,
        "antrag_id": "abc123XYZ",
        "status": "offen",
        "route": "letter",
        "approve_by": "2027-03-31",
        "transmission_id": call,
    }
    _insert(conn, "elster_permission", row)
    for bad in (
        {"status": "pending"},
        {"route": "post"},
        {"antrag_id": "has space"},
        {"route": "own"},  # another person's data are never approved at once
    ):
        with pytest.raises(errors.CheckViolation), conn.transaction():
            _insert(conn, "elster_permission", row | bad)
    own = row | {"data_owner_id": holder, "route": "own", "status": "genehmigt"}
    _insert(conn, "elster_permission", own)
    with pytest.raises(errors.CheckViolation), conn.transaction():
        _insert(conn, "elster_permission", own | {"route": "letter"})


def test_a_certificate_and_its_decisions(scope):
    conn, a, holder, _ = scope
    call = _insert(conn, "elster_transmission", _fetch(a, holder, holder))
    doc = _document(conn, a)
    row = {
        "workspace_id": a,
        "owner_id": holder,
        "tax_year": 2026,
        "beleg_type": "VaSt_LStB",
        "elster_id": "vb3036bnv4",
        "schema_version": "202601",
        "document_id": doc,
        "transmission_id": call,
        "fields": Jsonb({"gross": "1000.00"}),
    }
    beleg = _insert(conn, "elster_beleg", row)
    with pytest.raises(errors.UniqueViolation), conn.transaction():
        _insert(conn, "elster_beleg", row)  # one row per certificate and fetch
    for bad in (
        {"beleg_type": "LStB"},
        {"elster_id": "a-b"},
        {"fields": Jsonb([1])},
        {"tax_year": 1999},
    ):
        with pytest.raises(errors.CheckViolation), conn.transaction():
            _insert(conn, "elster_beleg", row | bad | {"elster_id": bad.get("elster_id", "x2")})
    user = _user(conn, a)
    decision = {"workspace_id": a, "beleg_id": beleg, "recorded_by": user}
    identity = _insert(
        conn,
        "filer_identity",
        {
            "workspace_id": a,
            "subject": "owner",
            "owner_id": holder,
            "source": "elster_stammdaten",
            "document_id": doc,
            "nonce": b"\x00" * 12,
            "ciphertext": b"\x01" * 40,
            "key_version": 1,
        },
    )
    _insert(
        conn, "elster_beleg_decision", decision | {"decision": "identity",
                                                   "filer_identity_id": identity}
    )  # fmt: skip
    for bad in (
        {"decision": "identity"},
        {"decision": "keep"},
        {"decision": "take_over", "filer_identity_id": identity},
        {"decision": "ignore", "filer_identity_id": identity},
    ):
        with pytest.raises(errors.CheckViolation), conn.transaction():
            _insert(conn, "elster_beleg_decision", decision | bad)
    with pytest.raises(errors.NotNullViolation), conn.transaction():
        _insert(
            conn,
            "elster_beleg_decision",
            {"workspace_id": a, "beleg_id": beleg, "decision": "identity",
             "filer_identity_id": identity},
        )  # fmt: skip


@pytest.mark.parametrize("table", TABLES)
def test_rows_are_append_only_and_invisible_to_another_workspace(connect, workspaces, table):
    a, b = workspaces
    with connect(APP, a) as conn:
        holder = _owner(conn, a)
        call = _insert(conn, "elster_transmission", _fetch(a, holder, holder))
        doc = _document(conn, a)
        beleg = _insert(
            conn,
            "elster_beleg",
            {
                "workspace_id": a, "owner_id": holder, "tax_year": 2026,
                "beleg_type": "VaSt_Pers2", "elster_id": "p2", "document_id": doc,
                "transmission_id": call,
            },
        )  # fmt: skip
        identity = _insert(
            conn,
            "filer_identity",
            {
                "workspace_id": a, "subject": "household", "source": "typed",
                "nonce": b"\x00" * 12, "ciphertext": b"\x01" * 40, "key_version": 1,
            },
        )  # fmt: skip
        rows = {
            "elster_permission": {
                "workspace_id": a, "data_owner_id": holder, "fetcher_owner_id": holder,
                "status": "genehmigt", "route": "own", "transmission_id": call,
            },
            "elster_beleg": None,
            "elster_beleg_decision": {
                "workspace_id": a, "beleg_id": beleg, "decision": "identity",
                "filer_identity_id": identity, "recorded_by": _user(conn, a),
            },
        }  # fmt: skip
        row = beleg if rows[table] is None else _insert(conn, table, rows[table])
        for statement in (
            f"UPDATE {table} SET id = id WHERE id = %s",
            f"DELETE FROM {table} WHERE id = %s",
        ):
            with pytest.raises(errors.Error), conn.transaction():
                conn.execute(statement, (row,))
        with pytest.raises(errors.Error), conn.transaction():
            conn.execute(f"TRUNCATE {table}")
        conn.execute("SELECT set_config('app.workspace_id', %s, false)", (str(b),))
        assert conn.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)


def test_0082_runs_up_down_and_up_on_an_empty_database():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        alembic(name, "downgrade", PREVIOUS)
        with _admin(name) as conn:
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
                ).fetchall()
            }
            assert not set(TABLES) & tables
            columns = {
                r[0]
                for r in conn.execute(
                    "SELECT column_name FROM information_schema.columns"
                    " WHERE table_name = 'elster_transmission'"
                ).fetchall()
            }
            assert "data_owner_id" not in columns
        alembic(name, "upgrade", HEAD)
    finally:
        drop_database(name)


def test_0082_downgrade_refuses_while_its_data_exists():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            holder = _owner(conn, ws)
            _insert(conn, "elster_transmission", _fetch(ws, holder, holder))
            forced = _forced(conn)
        with pytest.raises(
            DBAPIError, match=f"downgrade of {HEAD} refused: a transmission names a data owner"
        ):
            alembic(name, "downgrade", PREVIOUS)
        with _admin(name) as conn:
            assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(HEAD,)]
            assert _forced(conn) == forced
    finally:
        drop_database(name)
