"""Migration 0077 (docs/phases/phase-12.md §8): the encrypted certificate (replaceable), the
append-only identity, transmission and confirmation tables with their shape checks, the one
root per identity subject, `workspace.elster_live`, the grants, the new value-list entries
and the downgrade guard.

RLS, workspace_id and the table list are covered for every table by test_migration.py, the
two data-version mark sets by test_data_version.py, the value lists against the enums by
test_schema_consistency.py. Invented values only: no ERiC output, no real identity."""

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
from db.test_phase2_migrations import _document
from db.test_phase6_migration import _as_owner, _new_workspace
from psycopg import errors
from sqlalchemy.exc import DBAPIError

HEAD = "0077_elster"
PREVIOUS = "0076_deduction_candidate"
APPEND_ONLY = ("filer_identity", "elster_transmission", "elster_confirmation")
PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")
HASH = "ab" * 32


def _owner(conn, ws) -> uuid.UUID:
    return _insert(conn, "owner", {"workspace_id": ws, "full_name": "Eigentümer A"})


def _sealed() -> dict:
    return {"nonce": b"\x00" * 12, "ciphertext": b"\x01" * 40, "key_version": 1}


def _identity(ws, **overrides) -> dict:
    return {"workspace_id": ws, "subject": "household", "source": "typed"} | _sealed() | overrides


def _call(ws, **overrides) -> dict:
    return {
        "workspace_id": ws,
        "tax_year": 2026,
        "purpose": "validate",
        "phase": "started",
        "xml_sha256": HASH,
        "eric_version": "45.2.6.0",
        "test_mark": True,
    } | overrides


@pytest.fixture
def scope(connect, workspaces):
    """(conn, workspace, owner) as the app role, rolled back after the test."""
    a, _ = workspaces
    with connect(APP, a) as conn:
        yield conn, a, _owner(conn, a)


def _granted(conn, table) -> set[str]:
    return {
        p
        for p in PRIVILEGES
        if conn.execute("SELECT has_table_privilege(%s, %s, %s)", (APP, table, p)).fetchone()[0]
    }


def test_grants(connect):
    with connect(OWNER) as conn:
        assert _granted(conn, "elster_certificate") == {"SELECT", "INSERT", "UPDATE", "DELETE"}
        for table in APPEND_ONLY:
            assert _granted(conn, table) == {"SELECT", "INSERT"}


def test_a_certificate_is_one_per_owner_and_replaceable(scope):
    conn, a, owner = scope
    row = {
        "workspace_id": a,
        "owner_id": owner,
        "valid_until": "2029-12-31",
        "holder_kind": "personal_idnr",
    } | _sealed()
    cert = _insert(conn, "elster_certificate", row)
    with pytest.raises(errors.UniqueViolation), conn.transaction():
        _insert(conn, "elster_certificate", row)
    conn.execute("UPDATE elster_certificate SET valid_until = '2030-01-31' WHERE id = %s", (cert,))
    conn.execute("DELETE FROM elster_certificate WHERE id = %s", (cert,))
    with pytest.raises(errors.CheckViolation), conn.transaction():
        _insert(conn, "elster_certificate", row | {"holder_kind": "anyone"})
    with pytest.raises(errors.CheckViolation), conn.transaction():
        _insert(conn, "elster_certificate", row | {"nonce": b"\x00" * 8})


@pytest.mark.parametrize("table", APPEND_ONLY)
def test_rows_are_append_only_and_invisible_to_another_workspace(connect, workspaces, table):
    a, b = workspaces
    with connect(APP, a) as conn:
        rows = {
            "filer_identity": _identity(a),
            "elster_transmission": _call(a),
            "elster_confirmation": {
                "workspace_id": a,
                "tax_year": 2026,
                "role": "sender",
                "xml_sha256": HASH,
                "recorded_by": _user(conn, a),
            },
        }
        row = _insert(conn, table, rows[table])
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


def test_one_identity_root_per_subject_and_a_row_supersedes_its_own_subject(scope):
    conn, a, owner = scope
    other = _owner(conn, a)
    household = _insert(conn, "filer_identity", _identity(a))
    with pytest.raises(errors.UniqueViolation), conn.transaction():
        _insert(conn, "filer_identity", _identity(a))
    mine = _insert(conn, "filer_identity", _identity(a, subject="owner", owner_id=owner))
    _insert(conn, "filer_identity", _identity(a, subject="owner", owner_id=other))
    # another subject's row, or another owner's, cannot be superseded
    with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
        _insert(conn, "filer_identity", _identity(a, supersedes_id=mine))
    with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
        _insert(
            conn,
            "filer_identity",
            _identity(a, subject="owner", owner_id=other, supersedes_id=mine),
        )
    _insert(conn, "filer_identity", _identity(a, supersedes_id=household))
    with pytest.raises(errors.UniqueViolation), conn.transaction():
        _insert(conn, "filer_identity", _identity(a, supersedes_id=household))


@pytest.mark.parametrize(
    "overrides",
    [
        {"subject": "owner"},  # an owner's row without the owner
        {"subject": "household", "owner_id": "OWNER"},
        {"subject": "child"},  # a child's row without its return_input row
        {"source": "elster_stammdaten"},  # master data without its document
        {"source": "guessed"},
        {"key_version": 0},
    ],
)
def test_an_identity_row_names_its_subject(scope, overrides):
    conn, a, owner = scope
    if overrides.get("owner_id") == "OWNER":
        overrides = overrides | {"owner_id": owner}
    with pytest.raises(errors.CheckViolation):
        _insert(conn, "filer_identity", _identity(a, **overrides))


def test_master_data_names_the_fetched_document_which_then_stays(scope):
    conn, a, owner = scope
    doc = _document(conn, a)
    conn.execute(
        "UPDATE document SET type = 'other', subtype = 'elster_beleg' WHERE id = %s", (doc,)
    )
    _insert(
        conn,
        "filer_identity",
        _identity(a, subject="owner", owner_id=owner, source="elster_stammdaten", document_id=doc),
    )
    with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
        conn.execute("DELETE FROM document WHERE id = %s", (doc,))


def _user(conn, ws) -> uuid.UUID:
    return _insert(
        conn,
        "app_user",
        {"workspace_id": ws, "email": f"{uuid.uuid4().hex}@example.org", "display_name": "A"},
    )


def _send(owner, **overrides) -> dict:
    return {"purpose": "send", "owner_id": owner, "test_mark": False} | overrides


def _finish(ws, started, **overrides) -> dict:
    return _call(ws, phase="finished", follows_id=started, follows_link="started", **overrides)


def test_a_finished_call_follows_its_started_call_of_the_same_purpose(scope):
    conn, a, owner = scope
    started = _insert(conn, "elster_transmission", _call(a))
    finished = _finish(a, started, outcome="ok", eric_code=0)
    _insert(conn, "elster_transmission", finished)
    with pytest.raises(errors.UniqueViolation), conn.transaction():
        _insert(conn, "elster_transmission", finished)
    # a test send cannot finish a validation
    other = _insert(conn, "elster_transmission", _call(a))
    with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
        _insert(
            conn,
            "elster_transmission",
            _finish(
                a,
                other,
                purpose="test_send",
                owner_id=owner,
                outcome="ok",
                eric_code=0,
                transfer_ticket="et-1",
            ),
        )


def test_an_unknown_send_is_answered_once_by_a_person(scope):
    conn, a, owner = scope
    person = _user(conn, a)
    # the runner could not tell: a finished row of outcome unknown, no ERiC code
    sent = _insert(conn, "elster_transmission", _call(a, **_send(owner)))
    unknown = _insert(
        conn, "elster_transmission", _finish(a, sent, **_send(owner), outcome="unknown")
    )
    answer = _call(
        a,
        **_send(owner),
        phase="answered",
        follows_id=unknown,
        follows_link="unknown",
        outcome="not_arrived",
        recorded_by=person,
    )
    answered = _insert(conn, "elster_transmission", answer)
    # once: a second answer to the same row, and any row following the answer, are refused
    with pytest.raises(errors.UniqueViolation), conn.transaction():
        _insert(conn, "elster_transmission", answer | {"outcome": "ok"})
    with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
        _insert(
            conn,
            "elster_transmission",
            answer | {"follows_id": answered, "outcome": "ok"},
        )
    # the process died after the started row: the answer follows the started row itself
    died = _insert(conn, "elster_transmission", _call(a, **_send(owner)))
    _insert(
        conn,
        "elster_transmission",
        answer | {"follows_id": died, "follows_link": "started", "outcome": "ok"},
    )


def test_the_reviewers_inserts_are_refused(scope):
    """Review of 14 Dec 2026, finding 1: each of these was accepted by the first 0077."""
    conn, a, owner = scope
    person = _user(conn, a)
    owner_b = _insert(conn, "owner", {"workspace_id": a, "full_name": "Eigentümer B"})

    def refused(error, row):
        with pytest.raises(error), conn.transaction():
            _insert(conn, "elster_transmission", row)

    # 1. a finished 'failed' without ERiC's code (it would read as a person's answer)
    s1 = _insert(conn, "elster_transmission", _call(a, **_send(owner)))
    refused(errors.CheckViolation, _finish(a, s1, **_send(owner), outcome="failed"))
    # ... and a person's answer without the person
    refused(
        errors.CheckViolation,
        _call(
            a,
            **_send(owner),
            phase="answered",
            follows_id=s1,
            follows_link="started",
            outcome="not_arrived",
        ),
    )
    # 2. a follower of another year, XML hash or owner than its started row
    s2 = _insert(conn, "elster_transmission", _call(a, **_send(owner)))
    done = {"outcome": "ok", "eric_code": 0, "transfer_ticket": "et-2"}
    refused(errors.ForeignKeyViolation, _finish(a, s2, **_send(owner), tax_year=2025, **done))
    refused(
        errors.ForeignKeyViolation, _finish(a, s2, **_send(owner), xml_sha256="cd" * 32, **done)
    )
    refused(errors.ForeignKeyViolation, _finish(a, s2, **_send(owner_b), **done))
    # 3. a row following a finished 'ok' send, by the runner or by a person
    f3 = _insert(conn, "elster_transmission", _finish(a, s2, **_send(owner), **done))
    refused(
        errors.ForeignKeyViolation,
        _call(
            a,
            **_send(owner),
            phase="answered",
            follows_id=f3,
            follows_link="unknown",
            outcome="not_arrived",
            recorded_by=person,
        ),
    )
    refused(
        errors.ForeignKeyViolation, _finish(a, f3, **_send(owner), outcome="failed", eric_code=-1)
    )
    # 3b. unknown -> runner's 'failed': only a person answers an unknown outcome
    s4 = _insert(conn, "elster_transmission", _call(a, **_send(owner)))
    u4 = _insert(conn, "elster_transmission", _finish(a, s4, **_send(owner), outcome="unknown"))
    refused(
        errors.ForeignKeyViolation, _finish(a, u4, **_send(owner), outcome="failed", eric_code=-1)
    )
    refused(
        errors.CheckViolation,
        _finish(a, u4, **_send(owner), outcome="failed", eric_code=-1)
        | {"follows_link": "unknown"},
    )
    # 5. a started row carrying a result
    refused(errors.CheckViolation, _call(a, **_send(owner), transfer_ticket="x"))
    refused(errors.CheckViolation, _call(a, **_send(owner), eric_code=0))
    # a send that went through names its transfer ticket
    s5 = _insert(conn, "elster_transmission", _call(a, **_send(owner)))
    refused(errors.CheckViolation, _finish(a, s5, **_send(owner), outcome="ok", eric_code=0))
    # 7. a confirmation by nobody
    with pytest.raises(errors.NotNullViolation), conn.transaction():
        _insert(
            conn,
            "elster_confirmation",
            {"workspace_id": a, "tax_year": 2026, "role": "other_owner", "xml_sha256": HASH},
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {"phase": "finished"},  # no started row, no outcome
        {"outcome": "ok"},  # a started row with an outcome
        {"phase": "answered"},  # an answer to nothing, by nobody
        {"purpose": "fetch", "owner_id": "OWNER", "test_mark": False},  # a hash on a fetch
        {"purpose": "send", "test_mark": False},  # a real send without its owner
        {"owner_id": "OWNER"},  # a validation under a certificate
        {"purpose": "send", "owner_id": "OWNER"},  # a real send with the test mark
        {"purpose": "test_send", "owner_id": "OWNER", "test_mark": False},
        {"xml_sha256": None},  # a return's call without its hash
        {"xml_sha256": "AB" * 32},
        {"purpose": "upload"},
        {"eric_version": "45.2"},
        {"messages": "{}"},
        {"tax_year": 1999},
    ],
)
def test_a_call_row_is_consistent(scope, overrides):
    conn, a, owner = scope
    if overrides.get("owner_id") == "OWNER":
        overrides = overrides | {"owner_id": owner}
    with pytest.raises(errors.CheckViolation):
        _insert(conn, "elster_transmission", _call(a, **overrides))


def test_a_fetch_needs_no_xml_hash(scope):
    conn, a, owner = scope
    _insert(
        conn,
        "elster_transmission",
        _call(
            a,
            purpose="fetch",
            owner_id=owner,
            data_owner_id=owner,
            xml_sha256=None,
            test_mark=False,
        ),
    )


@pytest.mark.parametrize(
    "row",
    [
        {"role": "sender"},  # a confirmation without its XML
        {"role": "waiver", "xml_sha256": HASH},  # a waiver without its key
        {"role": "sender", "xml_sha256": HASH, "waiver_key": "riester"},
        {"role": "waiver", "waiver_key": "anything"},
        {"role": "witness", "xml_sha256": HASH},
    ],
)
def test_a_confirmation_or_waiver_is_consistent(scope, row):
    conn, a, _ = scope
    base = {"workspace_id": a, "tax_year": 2026, "recorded_by": _user(conn, a)}
    with pytest.raises(errors.CheckViolation):
        _insert(conn, "elster_confirmation", base | row)


def test_a_waiver_names_only_its_key(scope):
    conn, a, _ = scope
    _insert(
        conn,
        "elster_confirmation",
        {
            "workspace_id": a,
            "tax_year": 2026,
            "role": "waiver",
            "waiver_key": "extraordinary",
            "recorded_by": _user(conn, a),
        },
    )


def test_real_filing_is_off_by_default_and_the_new_names_are_allowed(scope):
    conn, a, _ = scope
    assert conn.execute("SELECT elster_live FROM workspace WHERE id = %s", (a,)).fetchone() == (
        False,
    )
    insert_event(conn, a, entity_type="elster", type="elster.validated")


def test_0077_downgrade_refuses_while_a_call_exists():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            _insert(conn, "elster_transmission", _call(ws))
        with pytest.raises(DBAPIError, match=f"downgrade of {HEAD} refused") as refused:
            alembic(name, "downgrade", PREVIOUS)
        assert isinstance(refused.value.orig, errors.RestrictViolation)
        with _admin(name) as conn:
            assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(HEAD,)]
    finally:
        drop_database(name)


def test_0077_downgrade_refuses_while_real_filing_is_allowed():
    """The workspace table's RLS is forced too: the guard must still see the switch."""
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            conn.execute("UPDATE workspace SET elster_live = true WHERE id = %s", (ws,))
        with pytest.raises(DBAPIError, match="a workspace allows real filing"):
            alembic(name, "downgrade", PREVIOUS)
    finally:
        drop_database(name)


def test_0077_runs_up_down_and_up_on_an_empty_database():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        alembic(name, "downgrade", PREVIOUS)
        alembic(name, "upgrade", HEAD)
    finally:
        drop_database(name)
