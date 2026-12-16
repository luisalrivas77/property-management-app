"""Migration 0083 (phase 12 §10 (3), Q-O416, frame 43): `elster_confirmation` gains role
`signed_copy` and `document_id` referencing `document (workspace_id, id)` so the uploaded
signed Freizeichnungsdokument scan is linked append-only to the filed return; downgrade
refuses while any signed copy row is stored."""

import pytest
from db.db_support import APP, _admin, _insert, alembic, create_database, drop_database
from db.test_phase6_migration import _as_owner, _new_workspace
from db.test_phase12_elster_migration import HASH, _user
from psycopg import errors
from sqlalchemy.exc import DBAPIError

HEAD = "0083_elster_signed_copy"
PREVIOUS = "0082_elster_belege"


def _doc(conn, ws, seed: int = 1) -> str:
    sha = bytes([seed]) * 32
    conn.execute(
        "INSERT INTO document_file (workspace_id, sha256, size_bytes, media_type, storage_key) "
        "VALUES (%s, %s, %s, %s, %s)",
        (ws, sha, 16, "application/pdf", f"ws/{ws}/signed-{seed}.pdf"),
    )
    return str(
        _insert(
            conn,
            "document",
            {
                "workspace_id": ws,
                "file_sha256": sha,
                "source": "upload",
                "type": "other",
                "subtype": "tax_return_copy",
                "tax_year": 2026,
            },
        )
    )


def _signed_copy(conn, ws, doc_id: str) -> dict:
    return {
        "workspace_id": ws,
        "tax_year": 2026,
        "xml_sha256": HASH,
        "role": "signed_copy",
        "document_id": doc_id,
        "recorded_by": _user(conn, ws),
    }


@pytest.fixture
def scope(connect, workspaces):
    a, b = workspaces
    with connect(APP, a) as conn:
        yield conn, a, b


def test_signed_copy_requires_document_and_hash_and_blocks_cross_workspace(connect, workspaces):
    a, b = workspaces
    with connect(APP, b) as conn_b:
        doc_b = _doc(conn_b, b, seed=2)
    with connect(APP, a) as conn:
        doc_a = _doc(conn, a, seed=1)
        user_a = _user(conn, a)
        # Valid signed_copy row succeeds
        _insert(conn, "elster_confirmation", _signed_copy(conn, a, doc_a))
        # signed_copy without document_id refused
        with pytest.raises(errors.CheckViolation), conn.transaction():
            _insert(
                conn,
                "elster_confirmation",
                {
                    "workspace_id": a,
                    "tax_year": 2026,
                    "xml_sha256": HASH,
                    "role": "signed_copy",
                    "recorded_by": user_a,
                },
            )
        # signed_copy without xml_sha256 refused
        with pytest.raises(errors.CheckViolation), conn.transaction():
            _insert(
                conn,
                "elster_confirmation",
                {
                    "workspace_id": a,
                    "tax_year": 2026,
                    "role": "signed_copy",
                    "document_id": doc_a,
                    "recorded_by": user_a,
                },
            )
        # sender with document_id refused
        with pytest.raises(errors.CheckViolation), conn.transaction():
            _insert(
                conn,
                "elster_confirmation",
                {
                    "workspace_id": a,
                    "tax_year": 2026,
                    "xml_sha256": HASH,
                    "role": "sender",
                    "document_id": doc_a,
                    "recorded_by": user_a,
                },
            )
        # cross-workspace document_id refused by composite FK
        with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
            _insert(conn, "elster_confirmation", _signed_copy(conn, a, doc_b))


def test_0083_downgrade_refuses_while_a_signed_copy_is_stored():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            doc_id = _doc(conn, ws, seed=3)
            _insert(conn, "elster_confirmation", _signed_copy(conn, ws, doc_id))
        with pytest.raises(DBAPIError, match=f"downgrade of {HEAD} refused") as refused:
            alembic(name, "downgrade", PREVIOUS)
        assert isinstance(refused.value.orig, errors.RestrictViolation)
    finally:
        drop_database(name)


def test_0083_runs_up_down_and_up_on_an_empty_database():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        alembic(name, "downgrade", PREVIOUS)
        alembic(name, "upgrade", HEAD)
    finally:
        drop_database(name)
