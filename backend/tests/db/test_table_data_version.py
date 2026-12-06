"""Phase 10 §7.23 (f), D355: the data version per workspace and table (migration 0062).

A kept read declaring its tables (services/read_tables.py) is kept under their versions, so a
write that does not move the version of a table it wrote would leave a stale read on screen.
These tests pin: a write moves only the versions of the tables it wrote, once per transaction
and table, and the whole version as before; insert, update and delete each move; a rolled-back
write or savepoint moves nothing, a write after a rolled-back savepoint still does; a write in
one workspace never moves another's; a sign-in's event moves nothing (as 0055's whole version);
every table with 0050's marks carries 0062's on the same events; the versions only grow and
another workspace's are not visible; the pending table is empty after every commit; and two
writers of one workspace committing at the same moment, their tables in opposite orders, both
commit with every version moved once by each.
"""

import threading
import uuid
from datetime import UTC, datetime

import psycopg
import pytest
from db.db_support import (
    ADMIN_URL,
    APP,
    _admin,
    alembic,
    create_database,
    drop_database,
    insert_event,
    insert_property,
    insert_unit,
)
from psycopg import sql

from hausbuch.auth.events import append_user_event
from hausbuch.db.session import workspace_transaction
from hausbuch.schemas.events import EventType, UserSignedIn

pytestmark = pytest.mark.db

PENDING = "workspace_table_version_pending"


def _versions(dbname: str, ws: uuid.UUID) -> dict[str, int]:
    with _admin(dbname) as conn:
        rows = conn.execute(
            "SELECT table_name, version FROM workspace_table_version WHERE workspace_id = %s",
            (ws,),
        ).fetchall()
    return dict(rows)


def _whole(dbname: str, ws: uuid.UUID) -> int:
    with _admin(dbname) as conn:
        return conn.execute(
            "SELECT version FROM workspace_data_version WHERE workspace_id = %s", (ws,)
        ).fetchone()[0]


def _moved(before: dict[str, int], after: dict[str, int]) -> dict[str, int]:
    return {t: v - before.get(t, 0) for t, v in after.items() if v != before.get(t, 0)}


@pytest.fixture
def app_conn(dbname):
    opened: list[psycopg.Connection] = []

    def _open(ws: uuid.UUID) -> psycopg.Connection:
        conn = psycopg.connect(ADMIN_URL, dbname=dbname, autocommit=True)
        opened.append(conn)
        conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(APP)))
        conn.execute("SELECT set_config('app.workspace_id', %s, false)", (str(ws),))
        conn.autocommit = False
        return conn

    yield _open
    for conn in opened:
        conn.close()


def test_a_write_moves_only_its_tables_once_per_transaction(dbname, fresh_workspaces, app_conn):
    ws, _ = fresh_workspaces
    before, whole = _versions(dbname, ws), _whole(dbname, ws)
    conn = app_conn(ws)
    for n in range(3):
        prop = insert_property(conn, ws, label=f"Wohnung {n}")
        insert_unit(conn, ws, prop)
    conn.execute("UPDATE property SET label = 'Neu' WHERE workspace_id = %s", (ws,))
    conn.commit()
    assert _moved(before, _versions(dbname, ws)) == {"property": 1, "unit": 1}
    assert _whole(dbname, ws) == whole + 1
    conn.execute("UPDATE unit SET label = 'X' WHERE workspace_id = %s", (ws,))
    conn.commit()
    assert _moved(before, _versions(dbname, ws)) == {"property": 1, "unit": 2}


def test_insert_update_and_delete_each_move(dbname, fresh_workspaces, app_conn):
    ws, _ = fresh_workspaces
    before = _versions(dbname, ws)
    conn = app_conn(ws)
    prop = insert_property(conn, ws)
    conn.commit()
    conn.execute("UPDATE property SET label = 'B' WHERE id = %s", (prop,))
    conn.commit()
    with _admin(dbname) as admin:
        admin.execute("DELETE FROM property WHERE id = %s", (prop,))
    assert _moved(before, _versions(dbname, ws)) == {"property": 3}


def test_an_update_that_matches_no_row_moves_nothing(dbname, fresh_workspaces, app_conn):
    ws, _ = fresh_workspaces
    before = _versions(dbname, ws)
    conn = app_conn(ws)
    conn.execute("UPDATE property SET label = 'B' WHERE id = %s", (uuid.uuid4(),))
    conn.commit()
    assert _versions(dbname, ws) == before


def test_rolled_back_writes_move_nothing_and_a_later_write_moves(
    dbname, fresh_workspaces, app_conn
):
    ws, _ = fresh_workspaces
    before = _versions(dbname, ws)
    conn = app_conn(ws)
    insert_property(conn, ws)
    conn.rollback()
    assert _versions(dbname, ws) == before
    with pytest.raises(RuntimeError), conn.transaction():
        insert_property(conn, ws, label="verworfen")
        raise RuntimeError
    conn.commit()
    assert _versions(dbname, ws) == before
    with pytest.raises(RuntimeError), conn.transaction():
        insert_property(conn, ws, label="verworfen")
        raise RuntimeError
    insert_property(conn, ws, label="bleibt")
    conn.commit()
    assert _moved(before, _versions(dbname, ws)) == {"property": 1}


def test_a_write_in_one_workspace_never_moves_another(dbname, fresh_workspaces, app_conn):
    a, b = fresh_workspaces
    before_a, before_b = _versions(dbname, a), _versions(dbname, b)
    conn = app_conn(b)
    insert_property(conn, b)
    conn.commit()
    assert _versions(dbname, a) == before_a
    assert _moved(before_b, _versions(dbname, b)) == {"property": 1}


def test_a_superuser_writing_two_workspaces_moves_each_once(dbname, fresh_workspaces):
    a, b = fresh_workspaces
    before_a, before_b = _versions(dbname, a), _versions(dbname, b)
    with _admin(dbname) as conn, conn.transaction():
        insert_property(conn, a)
        insert_property(conn, b)
        insert_property(conn, a)
    assert _moved(before_a, _versions(dbname, a)) == {"property": 1}
    assert _moved(before_b, _versions(dbname, b)) == {"property": 1}


def test_a_settings_change_moves_the_workspace_table(dbname, fresh_workspaces, app_conn):
    ws, _ = fresh_workspaces
    before = _versions(dbname, ws)
    conn = app_conn(ws)
    conn.execute("UPDATE workspace SET name = name WHERE id = %s", (ws,))
    conn.commit()
    assert _moved(before, _versions(dbname, ws)) == {"workspace": 1}


def test_a_sign_in_event_moves_nothing(dbname, fresh_workspaces, app_engine):
    ws, _ = fresh_workspaces
    before = _versions(dbname, ws)
    with workspace_transaction(app_engine, ws) as conn:
        append_user_event(
            conn,
            EventType.USER_SIGNED_IN,
            UserSignedIn(passkey_id=uuid.UUID(int=1)),
            workspace_id=ws,
            user_id=uuid.uuid4(),
            now=datetime.now(UTC),
        )
    assert _versions(dbname, ws) == before


def test_an_event_moves_the_event_table_and_its_type_once_each(dbname, fresh_workspaces, app_conn):
    """`event` counts any event and each type apart, once per transaction: a budget save's
    events never move a read that declares only the members' AI consent."""
    ws, _ = fresh_workspaces
    before = _versions(dbname, ws)
    conn = app_conn(ws)
    for _ in range(3):
        insert_event(conn, ws, type="household_scenario.created", entity_type="household_scenario")
    insert_event(conn, ws)  # property.created
    conn.commit()
    assert _moved(before, _versions(dbname, ws)) == {
        "event": 1,
        "event:household_scenario.created": 1,
        "event:property.created": 1,
    }


def test_the_versions_only_grow_and_stay_in_their_workspace(dbname, fresh_workspaces, app_conn):
    a, b = fresh_workspaces
    conn = app_conn(a)
    insert_property(conn, a)
    conn.commit()
    with pytest.raises(psycopg.errors.RestrictViolation):
        conn.execute(
            "UPDATE workspace_table_version SET version = 1 WHERE workspace_id = %s "
            "AND table_name = 'property'",
            (a,),
        )
    conn.rollback()
    other = app_conn(b)
    seen = other.execute("SELECT DISTINCT workspace_id FROM workspace_table_version").fetchall()
    assert seen in ([], [(b,)])
    other.rollback()


def test_the_pending_table_is_empty_after_every_commit(dbname, fresh_workspaces, app_conn):
    a, b = fresh_workspaces
    conn = app_conn(a)
    for n in range(3):
        prop = insert_property(conn, a, label=f"Wohnung {n}")
        insert_unit(conn, a, prop)
    conn.commit()
    with _admin(dbname) as admin, admin.transaction():
        insert_property(admin, a)
        insert_property(admin, b)
    with _admin(dbname) as admin:
        count = admin.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(PENDING)))
        assert count.fetchone()[0] == 0


def test_two_writers_committing_together_in_opposite_orders(dbname, fresh_workspaces, app_conn):
    """Each writer marks property and owner in its own order; both commit at the same moment.
    The whole version's row lock, taken first at every commit, orders them; neither deadlocks
    and each moves both tables once."""
    ws, _ = fresh_workspaces
    setup = app_conn(ws)
    prop = insert_property(setup, ws, label="vorher")
    setup.commit()
    before, whole = _versions(dbname, ws), _whole(dbname, ws)
    one, two = app_conn(ws), app_conn(ws)
    insert_property(one, ws, label="eins")
    one.execute("INSERT INTO owner (workspace_id, full_name) VALUES (%s, 'A')", (ws,))
    two.execute("INSERT INTO owner (workspace_id, full_name) VALUES (%s, 'B')", (ws,))
    two.execute("UPDATE property SET label = 'zwei' WHERE id = %s", (prop,))
    start = threading.Barrier(2)
    errors: list[BaseException] = []

    def commit(conn: psycopg.Connection) -> None:
        try:
            start.wait(5)
            conn.commit()
        except BaseException as error:  # noqa: BLE001  # reported below
            errors.append(error)

    threads = [threading.Thread(target=commit, args=(c,)) for c in (one, two)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert errors == []
    assert _moved(before, _versions(dbname, ws)) == {"property": 2, "owner": 2}
    assert _whole(dbname, ws) == whole + 2


def test_every_table_with_the_whole_marks_carries_the_table_marks(dbname):
    """Coverage: 0050's marks and 0062's sit on the same tables and events; each of 0062's
    names its own table in its WHEN; one deferred trigger, on the pending table."""
    with _admin(dbname) as conn:
        rows = conn.execute(
            "SELECT c.relname, t.tgname, p.proname, t.tgdeferrable, t.tgenabled,"
            " pg_get_triggerdef(t.oid)"
            " FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid"
            " JOIN pg_proc p ON p.oid = t.tgfoid"
            " WHERE p.proname IN ('mark_workspace_data_version', 'mark_workspace_table_version')"
        ).fetchall()
        deferred = conn.execute(
            "SELECT c.relname, t.tgdeferrable, t.tginitdeferred FROM pg_trigger t"
            " JOIN pg_class c ON c.oid = t.tgrelid"
            " WHERE t.tgfoid = 'bump_workspace_table_version'::regproc"
        ).fetchall()
    whole = {(r[0], r[1].rsplit("_", 1)[1]) for r in rows if r[2] == "mark_workspace_data_version"}
    table = {(r[0], r[1].rsplit("_", 1)[1]) for r in rows if r[2] == "mark_workspace_table_version"}
    assert len(whole) >= 180
    assert table == whole
    for relname, tgname, proname, deferrable, enabled, definition in rows:
        if proname == "mark_workspace_table_version":
            assert tgname.startswith("mark_table_version_"), relname
            assert not deferrable and enabled == "O", relname
            if relname == "event" and "INSERT" in definition:  # per type (0062's docstring)
                assert "WHEN (table_version_queue_first(('event:'::text || " in definition
            elif relname == "event":  # UPDATE, DELETE (refused by forbid_mutation): every row
                assert " WHEN " not in definition, definition
            else:
                assert f"WHEN (table_version_queue_first('{relname}'::text, " in definition
    assert deferred == [(PENDING, True, True)]


def test_0062_downgrades_and_upgrades_again():
    """The downgrade drops every table mark, both tables and the functions, leaving 0050's
    marks; the upgrade after it builds them again."""
    name = create_database()
    try:
        alembic(name, "upgrade", "0062_table_data_version")
        alembic(name, "downgrade", "0061_budget_calculation")
        with _admin(name) as conn:
            left = conn.execute(
                "SELECT count(*) FROM pg_trigger WHERE tgname LIKE 'mark\\_table\\_version\\_%'"
            ).fetchone()[0]
            assert left == 0
            gone = conn.execute("SELECT to_regclass('workspace_table_version')").fetchone()
            assert gone == (None,)
            whole = conn.execute(
                "SELECT count(*) FROM pg_trigger"
                " WHERE tgfoid = 'mark_workspace_data_version'::regproc"
            ).fetchone()[0]
            assert whole >= 180
        alembic(name, "upgrade", "0062_table_data_version")
        with _admin(name) as conn:
            again = conn.execute(
                "SELECT count(*) FROM pg_trigger"
                " WHERE tgfoid = 'mark_workspace_table_version'::regproc"
            ).fetchone()[0]
            assert again == whole
    finally:
        drop_database(name)
