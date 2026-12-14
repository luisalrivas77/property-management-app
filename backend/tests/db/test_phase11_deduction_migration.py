"""Migration 0076 (docs/phases/phase-11.md §9, D678): the append-only `deduction_candidate`
with its one-subject, dismissal and fact checks, the cascade-only delete (a document's rows go
with it, phase 2 D193; a direct DELETE stays refused), `deduction_scan`, the grants, the new
value-list entries and the downgrade guard.

RLS, workspace_id and the table list are covered for every table by test_migration.py, the
two data-version mark sets by test_data_version.py, the value lists against the enums by
test_schema_consistency.py. Invented values only."""

import hashlib
import uuid

import pytest
from db.db_support import (
    APP,
    OWNER,
    _admin,
    _insert,
    alembic,
    create_database,
    drop_database,
    insert_event,
)
from db.test_phase2_migrations import _account, _allocation, _document, _import, _transaction
from db.test_phase6_migration import _as_owner, _new_workspace
from psycopg import errors
from sqlalchemy.exc import DBAPIError

HEAD = "0076_deduction_candidate"
PREVIOUS = "0075_workspace_ai_provider"
TABLES = ("deduction_candidate", "deduction_scan")
PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")


def _line(conn, ws) -> tuple[uuid.UUID, uuid.UUID]:
    """A transaction with its allocation: (transaction id, allocation id)."""
    acc = _account(conn, ws, hashlib.sha256(uuid.uuid4().bytes).digest())
    tx = _transaction(conn, ws, acc, _import(conn, ws, acc), amount="-89.50")
    return tx, _allocation(conn, ws, tx, amount="-89.50", category="hh_housing")


def _row(ws, **overrides) -> dict:
    return {
        "workspace_id": ws,
        "candidate_key": uuid.uuid4(),
        "tax_year": 2026,
        "deduction_key": "services_handwerker",
        "found_by": "rule",
        "catalogue_version": "2026.1",
        "status": "dismissed",
        "dismiss_reason": "private",
    } | overrides


@pytest.fixture
def scope(connect, workspaces):
    """(conn, workspace, transaction, allocation, document) as the app role, rolled back."""
    a, _ = workspaces
    with connect(APP, a) as conn:
        tx, alloc = _line(conn, a)
        yield conn, a, tx, alloc, _document(conn, a)


@pytest.mark.parametrize("table", TABLES)
def test_app_role_may_only_read_and_insert(connect, table):
    with connect(OWNER) as conn:
        granted = {
            p
            for p in PRIVILEGES
            if conn.execute("SELECT has_table_privilege(%s, %s, %s)", (APP, table, p)).fetchone()[0]
        }
    assert granted == {"SELECT", "INSERT"}


def test_rows_are_append_only_and_invisible_to_another_workspace(connect, workspaces, scope):
    conn, a, tx, alloc, _ = scope
    row = _insert(conn, "deduction_candidate", _row(a, transaction_id=tx, allocation_id=alloc))
    for statement in (
        "UPDATE deduction_candidate SET status = 'open' WHERE id = %s",
        "DELETE FROM deduction_candidate WHERE id = %s",
    ):
        with pytest.raises(errors.Error), conn.transaction():
            conn.execute(statement, (row,))
    assert conn.execute("SELECT count(*) FROM deduction_candidate").fetchone() == (1,)
    _, b = workspaces
    conn.execute("SELECT set_config('app.workspace_id', %s, false)", (str(b),))
    assert conn.execute("SELECT count(*) FROM deduction_candidate").fetchone() == (0,)


def test_owner_cannot_delete_or_truncate_either(connect, workspaces):
    a, _ = workspaces
    with connect(OWNER) as conn:
        _as_owner(conn, a)
        tx, alloc = _line(conn, a)
        row = _insert(conn, "deduction_candidate", _row(a, transaction_id=tx, allocation_id=alloc))
        with pytest.raises(errors.RestrictViolation), conn.transaction():
            conn.execute("DELETE FROM deduction_candidate WHERE id = %s", (row,))
        with pytest.raises(errors.RestrictViolation), conn.transaction():
            conn.execute("TRUNCATE deduction_candidate")
        conn.rollback()


def test_a_document_delete_takes_its_candidates_and_scans(scope):
    """D193: „Dokument löschen“ cascades; the trigger lets only the cascade through."""
    conn, a, _, _, doc = scope
    root = _insert(conn, "deduction_candidate", _row(a, document_id=doc, item_key="haushaltsnah"))
    key = conn.execute(
        "SELECT candidate_key FROM deduction_candidate WHERE id = %s", (root,)
    ).fetchone()[0]
    _insert(
        conn,
        "deduction_candidate",
        _row(
            a,
            candidate_key=key,
            document_id=doc,
            item_key="haushaltsnah",
            status="open",
            dismiss_reason=None,
            supersedes_id=root,
        ),
    )
    _insert(
        conn,
        "deduction_scan",
        {"workspace_id": a, "document_id": doc, "catalogue_version": "2026.1"},
    )
    conn.execute("DELETE FROM document WHERE id = %s", (doc,))
    assert conn.execute("SELECT count(*) FROM deduction_candidate").fetchone() == (0,)
    assert conn.execute("SELECT count(*) FROM deduction_scan").fetchone() == (0,)


def test_one_root_per_candidate_and_a_row_supersedes_its_own_candidate(scope):
    conn, a, tx, alloc, _ = scope
    key = uuid.uuid4()
    subject = {"transaction_id": tx, "allocation_id": alloc}
    root = _insert(conn, "deduction_candidate", _row(a, candidate_key=key, **subject))
    with pytest.raises(errors.UniqueViolation), conn.transaction():
        _insert(conn, "deduction_candidate", _row(a, candidate_key=key, **subject))
    with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
        _insert(conn, "deduction_candidate", _row(a, supersedes_id=root, **subject))
    reopened = _row(a, candidate_key=key, supersedes_id=root, status="open", **subject)
    _insert(conn, "deduction_candidate", reopened | {"dismiss_reason": None})
    with pytest.raises(errors.UniqueViolation), conn.transaction():
        _insert(
            conn, "deduction_candidate", _row(a, candidate_key=key, supersedes_id=root, **subject)
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {},  # no subject
        {"group_key": "telecom:A", "transaction_id": "TX"},  # two subjects
        {"transaction_id": "TX"},  # a line without its allocation
        {"group_key": "telecom:A", "item_key": "x"},  # an item outside a document
        {"group_key": "g", "status": "dismissed", "dismiss_reason": None},
        {"group_key": "g", "status": "open", "dismiss_reason": "private"},
        {"group_key": "g", "status": "open", "dismiss_reason": None, "dismissed_amount": "1.00"},
        {"group_key": "g", "status": "confirmed", "dismiss_reason": None},  # no fact
        {"group_key": "g", "status": "dismissed", "dismissed_amount": "-1.00"},
        {"group_key": "g", "deduction_key": "Telecom"},
        {"group_key": "g", "found_by": "person"},
        {"group_key": "g", "tax_year": 1999},
        {"group_key": "g", "reason": "[]"},
    ],
)
def test_a_row_names_one_subject_and_a_consistent_status(scope, overrides):
    conn, a, tx, _, _ = scope
    if overrides.get("transaction_id") == "TX":
        overrides = overrides | {"transaction_id": tx}
    with pytest.raises(errors.CheckViolation):
        _insert(conn, "deduction_candidate", _row(a, **overrides))


def test_a_scan_is_once_per_subject_and_version(scope):
    conn, a, _, alloc, _ = scope
    mark = {"workspace_id": a, "allocation_id": alloc, "catalogue_version": "2026.1"}
    _insert(conn, "deduction_scan", mark)
    with pytest.raises(errors.UniqueViolation), conn.transaction():
        _insert(conn, "deduction_scan", mark)
    _insert(conn, "deduction_scan", mark | {"catalogue_version": "2026.2"})
    with pytest.raises(errors.CheckViolation), conn.transaction():
        _insert(conn, "deduction_scan", {"workspace_id": a, "catalogue_version": "2026.1"})


def test_the_new_subtype_and_entity_type_are_allowed(scope):
    conn, a, _, _, doc = scope
    conn.execute(
        "UPDATE document SET type = 'letter', subtype = 'own_home_costs_statement' WHERE id = %s",
        (doc,),
    )
    insert_event(conn, a, entity_type="deduction", type="deduction.dismissed")


def test_0076_downgrade_refuses_while_a_candidate_exists():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            _insert(conn, "deduction_candidate", _row(ws, group_key="booked:donation:x"))
        with pytest.raises(DBAPIError, match=f"downgrade of {HEAD} refused") as refused:
            alembic(name, "downgrade", PREVIOUS)
        assert isinstance(refused.value.orig, errors.RestrictViolation)
        with _admin(name) as conn:
            assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(HEAD,)]
    finally:
        drop_database(name)


def test_0076_runs_up_down_and_up_on_an_empty_database():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        alembic(name, "downgrade", PREVIOUS)
        alembic(name, "upgrade", HEAD)
    finally:
        drop_database(name)
