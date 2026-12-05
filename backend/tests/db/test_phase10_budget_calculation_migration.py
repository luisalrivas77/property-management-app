"""Migration 0061 (docs/phases/phase-10.md §7.18 (h), D331, D333, D334): the append-only tables
`budget_keep` and `spending_judgement`, the widened answers of `spending_mark`, the job `judge`
of `ai_call`, the grants, workspace isolation and the downgrade guard.

RLS, workspace_id and the table list are covered for every table by test_migration.py, the
round trip there too, the three data-version triggers by test_data_version.py and the value
lists against the enums by test_schema_consistency.py. Invented values only."""

import hashlib
import uuid

import pytest
from db.db_support import APP, OWNER, _admin, _insert, alembic, create_database, drop_database
from db.test_phase10_spending_mark_migration import _allocation
from psycopg import errors
from sqlalchemy.exc import DBAPIError

HEAD = "0061_budget_calculation"
PREVIOUS = "0060_hyperevm"
TABLES = ("budget_keep", "spending_judgement")
PRIVILEGES = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")


def _ai_call(conn, ws, job="judge") -> uuid.UUID:
    return _insert(
        conn,
        "ai_call",
        {
            "workspace_id": ws,
            "job": job,
            "model": "claude-test",
            "prompt_version": "0123456789abcdef",
            "input_sha256": hashlib.sha256(uuid.uuid4().bytes).digest(),
        },
    )


def _keep(ws, answer="keep", **overrides) -> dict:
    return {"workspace_id": ws, "category": "hh_dining", "answer": answer} | overrides


def _series_keep(ws, answer="keep", **overrides) -> dict:
    return {
        "workspace_id": ws,
        "series_key": "STREAMDIENST MUSTER",
        "series_interval": "monthly",
        "answer": answer,
    } | overrides


def _judgement(ws, allocation, call, **overrides) -> dict:
    return {
        "workspace_id": ws,
        "allocation_id": allocation,
        "kind": "subscription",
        "interval": "monthly",
        "confidence": "0.90",
        "reason": "Streamingdienst, Monatsbetrag",
        "ai_call_id": call,
    } | overrides


@pytest.fixture
def app_conn(connect, workspaces):
    a, _ = workspaces
    with connect(APP, a) as conn:
        yield conn, a


@pytest.mark.parametrize("table", TABLES)
def test_app_role_may_only_read_and_insert(connect, table):
    with connect(OWNER) as conn:
        granted = {
            p
            for p in PRIVILEGES
            if conn.execute("SELECT has_table_privilege(%s, %s, %s)", (APP, table, p)).fetchone()[0]
        }
    assert granted == {"SELECT", "INSERT"}


def test_a_category_and_a_series_are_kept_and_released(app_conn):
    conn, a = app_conn
    for answer in ("keep", "release"):
        _insert(conn, "budget_keep", _keep(a, answer))
        _insert(conn, "budget_keep", _series_keep(a, answer))
    for interval in ("quarterly", "yearly"):
        _insert(conn, "budget_keep", _series_keep(a, series_interval=interval))
    assert conn.execute("SELECT count(*) FROM budget_keep").fetchone() == (6,)


@pytest.mark.parametrize(
    "row",
    [
        lambda a: _keep(a, series_key="X", series_interval="monthly"),  # both targets
        lambda a: {"workspace_id": a, "answer": "keep"},  # none
        lambda a: _series_keep(a, series_interval=None),
        lambda a: _series_keep(a, series_key=None),
        lambda a: _series_keep(a, series_key=""),
        lambda a: _keep(a, category=""),
        lambda a: _series_keep(a, series_interval="weekly"),
        lambda a: _keep(a, answer="maybe"),
    ],
)
def test_a_keep_names_one_target_and_an_answer_it_takes(app_conn, row):
    conn, a = app_conn
    with pytest.raises(errors.CheckViolation), conn.transaction():
        _insert(conn, "budget_keep", row(a))


def test_a_judgement_of_each_kind(app_conn):
    conn, a = app_conn
    allocation, call = _allocation(conn, a), _ai_call(conn, a)
    _insert(conn, "spending_judgement", _judgement(a, allocation, call))
    for kind, interval in (("one_off_purchase", None), ("running", "yearly"), ("running", None)):
        row = _judgement(a, allocation, call, kind=kind, interval=interval, confidence="0.60")
        _insert(conn, "spending_judgement", row)
    assert conn.execute("SELECT count(*) FROM spending_judgement").fetchone() == (4,)


@pytest.mark.parametrize(
    "overrides",
    [
        {"interval": None},  # a subscription needs its interval
        {"kind": "abo"},
        {"interval": "weekly"},
        {"confidence": "0.95"},
        {"reason": ""},
        {"reason": "x" * 201},
    ],
)
def test_a_judgement_takes_only_its_values(app_conn, overrides):
    conn, a = app_conn
    allocation, call = _allocation(conn, a), _ai_call(conn, a)
    with pytest.raises(errors.CheckViolation), conn.transaction():
        _insert(conn, "spending_judgement", _judgement(a, allocation, call, **overrides))


def test_a_judgement_names_an_allocation_and_a_call_of_its_workspace(connect, workspaces):
    a, b = workspaces
    with connect(APP, b) as other:
        foreign_allocation, foreign_call = _allocation(other, b), _ai_call(other, b)
        other.commit()
    with connect(APP, a) as conn:
        allocation, call = _allocation(conn, a), _ai_call(conn, a)
        for row in (
            _judgement(a, foreign_allocation, call),
            _judgement(a, allocation, foreign_call),
            _judgement(a, uuid.uuid4(), call),
        ):
            with pytest.raises(errors.ForeignKeyViolation), conn.transaction():
                _insert(conn, "spending_judgement", row)


def test_the_new_mark_answers_and_their_shapes(app_conn):
    conn, a = app_conn
    allocation = _allocation(conn, a)
    _insert(
        conn, "spending_mark", {"workspace_id": a, "allocation_id": allocation, "answer": "auto"}
    )
    for answer in ("payee_regular", "payee_auto"):
        _insert(
            conn, "spending_mark", {"workspace_id": a, "series_key": "KONZERT", "answer": answer}
        )
    bad = [
        {"allocation_id": allocation, "answer": "payee_regular"},  # a payee answer on a payment
        {"series_key": "KONZERT", "answer": "auto"},  # a payment answer on a payee
        {"series_key": "KONZERT", "series_interval": "monthly", "answer": "payee_auto"},
        {"series_key": "KONZERT", "answer": "hidden"},  # a series answer needs its interval
        {"allocation_id": allocation, "answer": "payee"},
    ]
    for row in bad:
        with pytest.raises(errors.CheckViolation), conn.transaction():
            _insert(conn, "spending_mark", {"workspace_id": a} | row)


def test_ai_call_takes_the_job_judge(app_conn):
    conn, a = app_conn
    _ai_call(conn, a)
    with pytest.raises(errors.CheckViolation), conn.transaction():
        _ai_call(conn, a, job="guess")


@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize(
    "statement", ["UPDATE {t} SET id = id WHERE id = %s", "DELETE FROM {t} WHERE id = %s"]
)
def test_rows_are_append_only_even_for_the_owner(connect, workspaces, table, statement):
    a, _ = workspaces
    with connect(OWNER, a) as conn:
        if table == "budget_keep":
            row = _insert(conn, table, _keep(a))
        else:
            row = _insert(conn, table, _judgement(a, _allocation(conn, a), _ai_call(conn, a)))
        with pytest.raises(errors.RestrictViolation, match="append-only"):
            conn.execute(statement.format(t=table), (row,))


@pytest.mark.parametrize("table", TABLES)
def test_the_tables_cannot_be_truncated(connect, workspaces, table):
    with connect(OWNER, workspaces[0]) as conn, pytest.raises(errors.RestrictViolation):
        conn.execute(f"TRUNCATE {table}")


def test_a_keep_is_invisible_to_another_workspace(connect, workspaces):
    a, b = workspaces
    with connect(APP, a) as conn:
        _insert(conn, "budget_keep", _keep(a))
        assert conn.execute("SELECT count(*) FROM budget_keep").fetchone() == (1,)
        conn.execute("SELECT set_config('app.workspace_id', %s, false)", (str(b),))
        assert conn.execute("SELECT count(*) FROM budget_keep").fetchone() == (0,)
        with pytest.raises(errors.InsufficientPrivilege), conn.transaction():
            _insert(conn, "budget_keep", _keep(a))


# --- the downgrade -------------------------------------------------------------------------


def _new_workspace(name) -> uuid.UUID:
    ws = uuid.uuid4()
    with _admin(name) as conn:
        conn.execute("INSERT INTO workspace (id, name) VALUES (%s, 'A')", (ws,))
    return ws


def _as_owner(conn, ws) -> None:
    conn.execute(f"SET ROLE {OWNER}")
    conn.execute("SELECT set_config('app.workspace_id', %s, false)", (str(ws),))


def _refused(name, reason) -> None:
    with pytest.raises(DBAPIError, match=f"downgrade of {HEAD} refused: {reason}") as refused:
        alembic(name, "downgrade", PREVIOUS)
    assert isinstance(refused.value.orig, errors.RestrictViolation)
    with _admin(name) as conn:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(HEAD,)]
        for table in (*TABLES, "spending_mark", "ai_call"):
            forced = conn.execute(
                "SELECT relforcerowsecurity FROM pg_class WHERE oid = %s::regclass", (table,)
            ).fetchone()
            assert forced == (True,), table  # the refused downgrade's NO FORCE was rolled back


@pytest.mark.parametrize(
    ("store", "reason"),
    [
        (lambda c, ws: _insert(c, "budget_keep", _keep(ws)), "a new table holds rows"),
        (
            lambda c, ws: _insert(
                c, "spending_mark", {"workspace_id": ws, "series_key": "K", "answer": "payee_auto"}
            ),
            "a spending mark uses a new answer",
        ),
        (lambda c, ws: _ai_call(c, ws), "an ai_call row is of the job judge"),
    ],
)
def test_0061_downgrade_refuses_while_data_needs_it(store, reason):
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            store(conn, ws)
        _refused(name, reason)
    finally:
        drop_database(name)


def test_0061_downgrade_without_data_restores_the_old_checks():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        alembic(name, "downgrade", PREVIOUS)
        with _admin(name) as conn:
            for table in TABLES:
                assert conn.execute(
                    "SELECT count(*) FROM pg_tables WHERE tablename = %s", (table,)
                ).fetchone() == (0,)
            _as_owner(conn, ws)
            with pytest.raises(errors.CheckViolation), conn.transaction():
                _ai_call(conn, ws)
            with pytest.raises(errors.CheckViolation), conn.transaction():
                _insert(
                    conn,
                    "spending_mark",
                    {"workspace_id": ws, "series_key": "K", "answer": "payee_auto"},
                )
        alembic(name, "upgrade", HEAD)
    finally:
        drop_database(name)
