"""Phase 10 §7.23 (f) (D355): a kept part under the versions of the tables it reads.

A part whose kind declares its tables (services.read_tables) is served again after a committed
write to another table and read again after a write to one of its own; a part read inside it
adds its tables to the outer part, whether it was kept or read; an undeclared kind, or one that
read an undeclared part, is kept under the whole version; a database without migration 0062
keeps every part under the whole version; with RECORD set a read that scans a table or reads an
event type outside its declaration raises UndeclaredRead, and without it (production) the guard
keeps such a read under the whole version and logs an error."""

import uuid

import pytest
from db.db_support import _admin, alembic, create_database, drop_database, make_engine
from sqlalchemy import func, select, text

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import event as event_table
from hausbuch.services import plan_inputs, read_tables

pytestmark = pytest.mark.db


@pytest.fixture
def ws(app_engine, fresh_workspaces):
    plan_inputs.clear()
    yield fresh_workspaces[0]
    plan_inputs.clear()


@pytest.fixture
def declare(monkeypatch):
    def _declare(**kinds: tuple[str, ...]) -> None:
        tables = dict(read_tables.TABLES)
        tables.update({k: frozenset(v) for k, v in kinds.items()})
        monkeypatch.setattr(read_tables, "TABLES", tables)

    return _declare


def _owners(conn) -> int:
    return conn.execute(text("SELECT count(*) FROM owner")).scalar_one()


def _properties(conn) -> int:
    return conn.execute(text("SELECT count(*) FROM property")).scalar_one()


class _Counter:
    def __init__(self):
        self.reads: list[str] = []

    def owners(self, conn) -> int:
        self.reads.append("owners")
        return _owners(conn)

    def properties(self, conn) -> int:
        self.reads.append("properties")
        return _properties(conn)

    def both(self, conn) -> tuple[int, int]:
        self.reads.append("both")
        inner = plan_inputs.keep(conn, ("t_properties",), self.properties)
        return _owners(conn), inner


def _keep(engine, ws, key, read):
    with workspace_transaction(engine, ws) as conn:
        return plan_inputs.keep(conn, key, read)


def _write(engine, ws, table: str) -> None:
    with workspace_transaction(engine, ws) as conn:
        if table == "owner":
            conn.execute(
                text("INSERT INTO owner (workspace_id, full_name) VALUES (:ws, 'A')"), {"ws": ws}
            )
        elif table == "property":
            conn.execute(
                text(
                    "INSERT INTO property (workspace_id, label, kind, street, house_number,"
                    " postal_code, city, build_year, notarized_on, purchase_date, purchase_price)"
                    " VALUES (:ws, 'W', 'etw', 'Weg', '1', '10115', 'Berlin', 1994,"
                    " '2024-03-15', '2024-05-01', 289000)"
                ),
                {"ws": ws},
            )
        else:
            conn.execute(
                text("INSERT INTO tenant (workspace_id, full_name) VALUES (:ws, 'T')"),
                {"ws": ws},
            )


def test_a_declared_part_survives_a_write_to_another_table(app_engine, ws, declare):
    declare(t_owners=("owner",))
    seen = _Counter()
    assert _keep(app_engine, ws, ("t_owners",), seen.owners) == 0
    _write(app_engine, ws, "tenant")
    assert _keep(app_engine, ws, ("t_owners",), seen.owners) == 0
    assert seen.reads == ["owners"]
    _write(app_engine, ws, "owner")
    assert _keep(app_engine, ws, ("t_owners",), seen.owners) == 1
    assert seen.reads == ["owners", "owners"]


def test_an_undeclared_part_is_read_again_after_any_write(app_engine, ws):
    seen = _Counter()
    _keep(app_engine, ws, ("t_undeclared",), seen.owners)
    _keep(app_engine, ws, ("t_undeclared",), seen.owners)
    assert seen.reads == ["owners"]
    _write(app_engine, ws, "tenant")
    _keep(app_engine, ws, ("t_undeclared",), seen.owners)
    assert seen.reads == ["owners", "owners"]


@pytest.mark.parametrize("inner_kept_first", [False, True])
def test_a_part_read_inside_adds_its_tables(app_engine, ws, declare, inner_kept_first):
    """The outer part declares only owner; the properties it read inside (kept before or read
    now) make a property write read it again too."""
    declare(t_both=("owner",), t_properties=("property",))
    seen = _Counter()
    if inner_kept_first:
        _keep(app_engine, ws, ("t_properties",), seen.properties)
    assert _keep(app_engine, ws, ("t_both",), seen.both) == (0, 0)
    _write(app_engine, ws, "tenant")
    assert _keep(app_engine, ws, ("t_both",), seen.both) == (0, 0)
    assert seen.reads == ["properties", "both"] if inner_kept_first else ["both", "properties"]
    _write(app_engine, ws, "property")
    assert _keep(app_engine, ws, ("t_both",), seen.both) == (0, 1)
    assert seen.reads[-2:] == ["both", "properties"]


def test_a_part_read_inside_without_a_declaration_keeps_the_outer_by_the_whole_version(
    app_engine, ws, declare
):
    declare(t_both=("owner",))  # t_properties undeclared
    seen = _Counter()
    _keep(app_engine, ws, ("t_both",), seen.both)
    _write(app_engine, ws, "tenant")
    _keep(app_engine, ws, ("t_both",), seen.both)
    assert seen.reads == ["both", "properties", "both", "properties"]


def test_with_record_a_table_outside_the_declaration_raises(app_engine, ws, declare, monkeypatch):
    declare(t_owners=("owner",))
    monkeypatch.setattr(plan_inputs, "RECORD", True)
    _keep(app_engine, ws, ("t_owners",), _owners)
    with pytest.raises(plan_inputs.UndeclaredRead, match="property"):
        _keep(app_engine, ws, ("t_owners", "wrong"), _properties)


def test_without_0062_every_part_is_kept_by_the_whole_version(declare):
    """A database at 0061 (the image deployed before its migration): the stamp reads the whole
    version only, a declared part is kept and read again after any write."""
    declare(t_owners=("owner",))
    name = create_database()
    engine = None
    try:
        alembic(name, "upgrade", "0061_budget_calculation")
        engine = make_engine(name)
        ws = uuid.uuid4()
        with _admin(name) as conn:
            conn.execute("INSERT INTO workspace (id, name) VALUES (%s, 'A')", (ws,))
        plan_inputs.clear()
        seen = _Counter()
        _keep(engine, ws, ("t_owners",), seen.owners)
        _keep(engine, ws, ("t_owners",), seen.owners)
        assert seen.reads == ["owners"]
        _write(engine, ws, "tenant")
        _keep(engine, ws, ("t_owners",), seen.owners)
        assert seen.reads == ["owners", "owners"]
    finally:
        plan_inputs.clear()
        if engine is not None:
            engine.dispose()
        drop_database(name)


def _created(conn) -> int:
    e = event_table.c
    query = select(func.count()).where(e.type.in_(["property.created"]))
    return conn.execute(query).scalar_one()


def _all_events(conn) -> int:
    return conn.execute(select(func.count()).select_from(event_table)).scalar_one()


def _append(engine, ws, type_: str) -> None:
    with workspace_transaction(engine, ws) as conn:
        conn.execute(
            event_table.insert().values(
                workspace_id=ws,
                type=type_,
                entity_type="property",
                entity_id=uuid.uuid4(),
                actor_type="user",
                actor_id="user:test",
                correlation_id=uuid.uuid4(),
                payload={},
            )
        )


def test_a_read_of_one_event_type_survives_other_events(app_engine, ws, declare):
    declare(t_created=("event:property.created",))
    seen = []

    def read(conn):
        seen.append(1)
        return _created(conn)

    assert _keep(app_engine, ws, ("t_created",), read) == 0
    _append(app_engine, ws, "property.updated")
    assert _keep(app_engine, ws, ("t_created",), read) == 0
    assert len(seen) == 1
    _append(app_engine, ws, "property.created")
    assert _keep(app_engine, ws, ("t_created",), read) == 1
    assert len(seen) == 2


@pytest.mark.parametrize(
    ("declared", "read", "refused"),
    [
        (("event:property.created",), _created, False),
        (("event",), _created, False),
        (("event",), _all_events, False),
        (("event:property.updated",), _created, True),
        (("event:property.created",), _all_events, True),
    ],
    ids=["its-type", "any-type", "all-events", "another-type", "untyped-read"],
)
def test_with_record_an_event_read_declares_its_types(
    app_engine, ws, declare, monkeypatch, declared, read, refused
):
    declare(t_events=declared)
    monkeypatch.setattr(plan_inputs, "RECORD", True)
    if refused:
        with pytest.raises(plan_inputs.UndeclaredRead, match="event"):
            _keep(app_engine, ws, ("t_events",), read)
    else:
        _keep(app_engine, ws, ("t_events",), read)


def test_the_guard_keeps_an_undeclared_read_under_the_whole_version(
    app_engine, ws, declare, caplog, monkeypatch
):
    """Without RECORD (production): a declared kind whose read scans a table outside its
    declaration is kept under the whole version, never under its tables, and logs an error."""
    monkeypatch.setattr(plan_inputs, "RECORD", False)  # CI runs with HAUSBUCH_RECORD_READS=1
    declare(t_wrong=("owner",))
    seen = _Counter()
    with caplog.at_level("ERROR", logger="hausbuch.services.plan_inputs"):
        _keep(app_engine, ws, ("t_wrong",), seen.properties)
    assert "outside its declared tables" in caplog.text and "property" in caplog.text
    _keep(app_engine, ws, ("t_wrong",), seen.properties)
    assert seen.reads == ["properties"]
    _write(app_engine, ws, "tenant")  # not its table, but kept under the whole version
    _keep(app_engine, ws, ("t_wrong",), seen.properties)
    assert seen.reads == ["properties", "properties"]


@pytest.fixture
def uses(monkeypatch):
    def _uses(**kinds: tuple[str, ...]) -> None:
        monkeypatch.setattr(read_tables, "USES", {k: frozenset(v) for k, v in kinds.items()})

    return _uses


def _derived(engine, ws, seen: _Counter, *, with_source: bool = True) -> tuple[int, int]:
    """A part that takes another part's value as an argument outside its key (the reserve's
    rows from the net worth): t_derived reads owner, its argument came from t_source (property)."""
    with workspace_transaction(engine, ws) as conn:
        inputs = plan_inputs.PlanInputs(conn, None)
        source = inputs.part(("t_source",), seen.properties) if with_source else 0
        return inputs.part(("t_derived",), lambda c: (seen.owners(c), source))


def test_a_part_taking_another_parts_value_adds_its_tables(app_engine, ws, declare, uses):
    """read_tables.USES: a write to the source's table reads the derived part again (it would
    otherwise keep the source's old value), a write to neither table does not; a derived part
    read in a call that read no source is kept under the whole version."""
    declare(t_source=("property",), t_derived=("owner",))
    uses(t_derived=("t_source",))
    seen = _Counter()
    assert _derived(app_engine, ws, seen) == (0, 0)
    _write(app_engine, ws, "tenant")
    assert _derived(app_engine, ws, seen) == (0, 0)
    _write(app_engine, ws, "property")
    assert _derived(app_engine, ws, seen) == (0, 1)
    assert seen.reads == ["properties", "owners", "properties", "owners"]

    plan_inputs.clear()
    seen = _Counter()
    _derived(app_engine, ws, seen, with_source=False)
    _derived(app_engine, ws, seen, with_source=False)
    _write(app_engine, ws, "tenant")
    _derived(app_engine, ws, seen, with_source=False)
    assert seen.reads == ["owners", "owners"]  # kept, then read again: the whole version
