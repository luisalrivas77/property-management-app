"""Migration 0081 (docs/phases/phase-12.md §10, Q-O433 (a)): the workspace's ELSTER sender (an
owner of the same workspace) and the preview PDF a finished validation names, with the
downgrade guard. Invented values only."""

import hashlib

import pytest
from db.db_support import APP, _admin, _insert, alembic, create_database, drop_database
from db.test_phase6_migration import _as_owner, _forced, _new_workspace
from db.test_phase12_elster_migration import _call, _finish, _owner
from psycopg import errors
from sqlalchemy.exc import DBAPIError

HEAD = "0081_elster_sender"
PREVIOUS = "0080_maintenance"


def _file(conn, ws, data: bytes = b"%PDF-1.4 preview") -> bytes:
    sha = hashlib.sha256(data).digest()
    conn.execute(
        "INSERT INTO document_file (workspace_id, sha256, size_bytes, media_type, storage_key)"
        " VALUES (%s, %s, %s, 'application/pdf', %s)",
        (ws, sha, len(data), f"{ws}/{sha.hex()}"),
    )
    return sha


def test_the_sender_is_an_owner_of_the_same_workspace(connect, workspaces):
    a, b = workspaces
    with connect(APP, b) as conn:
        other = _owner(conn, b)
    with connect(APP, a) as conn:
        owner = _owner(conn, a)
        conn.execute("UPDATE workspace SET elster_sender_owner_id = %s WHERE id = %s", (owner, a))
        assert conn.execute(
            "SELECT elster_sender_owner_id FROM workspace WHERE id = %s", (a,)
        ).fetchone() == (owner,)
        with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
            conn.execute(
                "UPDATE workspace SET elster_sender_owner_id = %s WHERE id = %s", (other, a)
            )
        conn.execute("UPDATE workspace SET elster_sender_owner_id = NULL WHERE id = %s", (a,))


def test_only_a_finished_validation_names_its_preview(connect, workspaces):
    a, _ = workspaces
    with connect(APP, a) as conn:
        sha = _file(conn, a)
        started = _insert(conn, "elster_transmission", _call(a))
        with pytest.raises(errors.CheckViolation), conn.transaction():
            _insert(conn, "elster_transmission", _call(a, preview_file_sha256=sha))
        _insert(
            conn,
            "elster_transmission",
            _finish(a, started, outcome="ok", eric_code=0, preview_file_sha256=sha),
        )
        owner = _owner(conn, a)
        send = _insert(
            conn,
            "elster_transmission",
            _call(a, purpose="test_send", owner_id=owner, test_mark=True),
        )
        with pytest.raises(errors.CheckViolation), conn.transaction():
            _insert(
                conn,
                "elster_transmission",
                _finish(
                    a,
                    send,
                    purpose="test_send",
                    owner_id=owner,
                    outcome="rejected",
                    eric_code=610001002,
                    preview_file_sha256=sha,
                ),
            )
        missing = hashlib.sha256(b"never stored").digest()
        other = _insert(conn, "elster_transmission", _call(a))
        with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
            _insert(
                conn,
                "elster_transmission",
                _finish(a, other, outcome="ok", eric_code=0, preview_file_sha256=missing),
            )


def test_0081_runs_up_down_and_up_on_an_empty_database():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        alembic(name, "downgrade", PREVIOUS)
        with _admin(name) as conn:
            columns = {
                r[0]
                for r in conn.execute(
                    "SELECT column_name FROM information_schema.columns"
                    " WHERE table_name IN ('workspace', 'elster_transmission')"
                ).fetchall()
            }
            assert not {"elster_sender_owner_id", "preview_file_sha256"} & columns
        alembic(name, "upgrade", HEAD)
    finally:
        drop_database(name)


@pytest.mark.parametrize("what", ["sender", "preview"])
def test_0081_downgrade_refuses_while_its_data_exists(what):
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            if what == "sender":
                owner = _owner(conn, ws)
                conn.execute(
                    "UPDATE workspace SET elster_sender_owner_id = %s WHERE id = %s", (owner, ws)
                )
                message = "a workspace names its ELSTER sender"
            else:
                sha = _file(conn, ws)
                started = _insert(conn, "elster_transmission", _call(ws))
                _insert(
                    conn,
                    "elster_transmission",
                    _finish(ws, started, outcome="ok", eric_code=0, preview_file_sha256=sha),
                )
                message = "a validation names its preview"
            forced = _forced(conn)
        with pytest.raises(DBAPIError, match=f"downgrade of {HEAD} refused: {message}") as refused:
            alembic(name, "downgrade", PREVIOUS)
        assert isinstance(refused.value.orig, errors.RestrictViolation)
        with _admin(name) as conn:
            assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(HEAD,)]
            assert _forced(conn) == forced
    finally:
        drop_database(name)
