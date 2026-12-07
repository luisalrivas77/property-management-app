"""The household plan's reads, kept for a data version (docs/phases/phase-10.md §7.10 (b)).

`POST /household-plan/preview` (the what-if) and `GET /household-plan` read the same rows on
every call, whatever levers they are given: the closed months (services.health's month
inputs), the savings-plan payments, the stored month-end and the net worth, the reserve's
account balances, the property projections, the accounts, the scenario rows and the
refund's return estimates. Only the pure rules (rules/plan/, rules/health/, rules/goal/)
depend on the levers. `PlanInputs` reads each of those once and keeps it while the
workspace's data version (migration 0050, phase 10 §7.4) and the day stay the same, so a
preview with new levers runs the rules only.

What is kept: rows and facts read from the database, never a figure computed with a call's
levers (no mean, no household month, no reserve, no plan; the exceptions, keyed so they never
meet other inputs, are below). The household month, the window, the codes' means and
everything after them are recomputed on each call from the kept inputs
(services.health.months_from_inputs), so a lever that reaches the household month (phase 10
§7.12's one-off switches, D307: `one_off_codes` below) never meets a stale figure.

When a part is kept, and for how long:
- the key is the workspace, its data version, the day the caller passes (`today`, Berlin)
  and the UTC day now, as §7.4's kept answers are keyed (api/kept_answers.py), so every
  committed write and a new day each start afresh;
- a part read in a call is kept only when the data version read again after it equals the
  one read before it (a commit meanwhile may have shown the read either side's rows);
- a transaction that has written to the workspace (its `app.data_version_queued` is set by
  migration 0050's marks) neither reads nor keeps a part: its own uncommitted rows are not
  the version's; nor does one without a version row or without `app.workspace_id`;
- one entry per workspace, data version and UTC day, the least recently used of
  MAX_WORKSPACES dropped first; an entry under another version or UTC day is replaced, never
  served; a part kept for a Berlin day carries that day in its key, so the reads of two days
  live side by side (§7.23 (a)), and at most MAX_PARTS parts of one kind are kept;
- the kept answers' checks (api/kept_answers.py `check`, `compare_all`) recompute with
  `bypass()` set, so a check compares with a computation from the database;
- one computation per key at a time (§7.22 (a) 2, D348): a call that needs a part or a
  computed answer another call is reading under the same key waits for it (`FLIGHTS`) and
  takes what it kept, else reads its own; a call that is itself reading one never waits, so
  no wait can close a circle; at most WAIT_SECONDS.

Kept objects are shared between requests and threads: no reader may change one. The pure
rules build new values; the accessors here hand out new containers where a caller appends.

Beside the rows, two kinds of computed values are kept under the same key (§7.21, D344, D345):
- a pure rule's answer (`computed`, the goal rule `household_goal`), keyed by the SHA-256 of
  its argument's `repr`, so it is shared only with a call whose argument reads the same in
  every field (a Decimal's exponent and a mapping's order included); being pure, its answer
  is right for that argument whatever the version, and the key only bounds how long it is
  kept; at most MAX_COMPUTED per kind and key, the least recently used dropped first; each
  caller gets its own deep copy;
- a read whose answer depends only on the workspace's rows and the day, a kept route's
  service (§7.4's audit), kept with `part` like a row: the default row's Budget, the
  investments' performance, an overview of the investments on a day.

Every page's shared reads (§7.23 (a), D350) use the same store through `keep`, with no day of
their own (a read that depends on the day names it in its key): the closed months' inputs
(services.health.read_month_inputs, one span sliced per caller), the open transfers, the
current links, the idle cards, the one-off reading, the net worth's balances and figures, the
investments' overview and performance, the crypto holdings, the tax draft's and checklist's
facts, and the matching context's line-independent reads (§7.23 (c), D352). Each keeps what
its service returns; a caller that changes its answer gets its own copy (the lists and sets
the services hand out are copies of the kept ones).

A part kept under the versions of its tables (§7.23 (f), D355): where migration 0062 counts the
writes per workspace and table (`workspace_table_version`), a part whose kind (its key's first
item) declares the tables it reads (services.read_tables) is kept under those tables' versions
and the versions of every part it read in turn (a nested part's tables join it, whether that
part was kept or read), so it survives a write to any other table; a kind that declares
nothing, or that read a part declaring nothing, is kept under the whole version, as before.
The stamp reads the whole version and every table's in one statement; a database without 0062
(`to_regclass`) keeps every part under the whole version. The computed answers and the kept
answers (api/kept_answers.py) keep the whole version.

The guard: a read about to be kept under its tables is measured by Postgres itself, its scan
counts (`pg_stat_xact_user_tables`) before and after, and the event types its statements
filter on; a table or an event type outside its tables (or a table without 0062's marks) keeps
it under the whole version and logs an error, so a missing declaration is never served stale
by what the read scanned. With `RECORD` set (tests: HAUSBUCH_RECORD_READS=1) every part's read
is measured and such a read raises UndeclaredRead instead. What neither sees: a value a caller
read from another part and handed to the read outside its key; such a kind names the kinds it
takes values from (read_tables.USES), and adds the tables of those parts its call read.
"""

import asyncio
import hashlib
import logging
import os
import re
import threading
import weakref
from collections import OrderedDict
from collections.abc import Callable, Hashable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from sqlalchemy import Connection, Engine, Pool, Transaction, text
from sqlalchemy import event as sa_event

from hausbuch.schemas.allocation import AllocationCategory

from . import read_tables

if TYPE_CHECKING:  # services.health and the shared reads (§7.23 (a)) import this module
    from .health import MonthInputs, MonthRead

T = TypeVar("T")
logger = logging.getLogger("hausbuch.services.plan_inputs")

MAX_WORKSPACES = 4
WAIT_SECONDS = 120.0  # §7.22 (a) 3: above the slowest computation the server log saw
MAX_COMPUTED = 16  # per kind and key: the previews' changing levers never grow it further
MAX_PARTS = 32  # per kind (a key's first item) and key: a day in a query never grows it further
# a default repr names the object's address, which a later object may reuse: never a key
_ADDRESS = re.compile(r" at 0x[0-9a-fA-F]+>")

_WHOLE = (
    "SELECT current_setting('app.workspace_id', true) AS workspace,"
    " coalesce(current_setting('app.data_version_queued', true), '') AS queued,"
    " (SELECT v.version FROM workspace_data_version v"
    "  WHERE v.workspace_id::text = current_setting('app.workspace_id', true)) AS version"
)
_NO_TABLES = ", NULL::json AS tables"
# §7.23 (f): the tables' versions in the same statement, so they and the whole version are read
# from one snapshot; a table without a row is version 0
_TABLES = (
    ", (SELECT coalesce(json_object_agg(t.table_name, t.version), '{}'::json)"
    " FROM workspace_table_version t"
    " WHERE t.workspace_id::text = current_setting('app.workspace_id', true)) AS tables"
)
# §7.30 (a), D404: the guard's scan counts in the stamp's own statement, so a part read costs
# one round trip after it instead of two (the counters' own scans are never compared, _COUNTERS)
_WITH_SCANS = (
    ", (SELECT coalesce(json_object_agg(s.relname, s.seq_scan + coalesce(s.idx_scan, 0)),"
    " '{}'::json) FROM pg_stat_xact_user_tables s) AS scans"
)
_STAMPS = {
    (per_table, scans): text(
        _WHOLE + (_TABLES if per_table else _NO_TABLES) + (_WITH_SCANS if scans else "")
    )
    for per_table in (False, True)
    for scans in (False, True)
}
_HAS_TABLES = text("SELECT to_regclass('workspace_table_version') IS NOT NULL")
# the engines whose database has migration 0062 (only a positive answer is kept, so a database
# migrated while the process runs is used once seen, never the other way round)
_PER_TABLE: "weakref.WeakSet[Engine]" = weakref.WeakSet()
# the counters themselves: read by every stamp, never declared
_COUNTERS = frozenset(
    {
        "workspace_data_version",
        "workspace_data_version_pending",
        "workspace_table_version",
        "workspace_table_version_pending",
    }
)
# §7.23 (f): tests check every part's read against pg_stat_xact_user_tables (module doc)
RECORD = os.environ.get("HAUSBUCH_RECORD_READS") == "1"
_SCANS = text(
    "SELECT relname, seq_scan + coalesce(idx_scan, 0) AS scans FROM pg_stat_xact_user_tables"
)
_MARKED = text(
    "SELECT DISTINCT c.relname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid"
    " WHERE t.tgfoid = to_regproc('mark_workspace_table_version')"
)

_bypass: ContextVar[bool] = ContextVar("hausbuch_plan_inputs_bypass", default=False)


@contextmanager
def bypass() -> Iterator[None]:
    """Inside it, PlanInputs reads every part from the database and keeps nothing."""
    token = _bypass.set(True)
    try:
        yield
    finally:
        _bypass.reset(token)


class UndeclaredRead(RuntimeError):
    """RECORD: a part's read scanned a table its kind does not declare (services.read_tables)."""


@dataclass(frozen=True)
class Stamp:
    workspace_id: UUID
    version: int
    today: date | None  # None: a shared read's (keep), whose key names a day it depends on
    utc_day: date
    # §7.23 (f): each written table's version, sorted; None without migration 0062
    tables: tuple[tuple[str, int], ...] | None = None

    def table_version(self, table: str) -> int:
        return dict(self.tables or ()).get(table, 0)


# What a part is kept under (§7.23 (f)): ("*", whole version), or its tables with their versions
_Sig = tuple[tuple[str, int], ...]


def _sig(stamp: Stamp, tables: frozenset[str] | None) -> _Sig:
    if tables is None or stamp.tables is None:
        return (("*", stamp.version),)
    versions = dict(stamp.tables)
    return tuple((t, versions.get(t, 0)) for t in sorted(tables))


def _sig_tables(sig: _Sig) -> frozenset[str] | None:
    return None if sig and sig[0][0] == "*" else frozenset(t for t, _ in sig)


def _holds(stamp: Stamp, sig: _Sig) -> bool:
    """A part kept under `sig` is still right under `stamp`."""
    if sig and sig[0][0] == "*":
        return sig[0][1] == stamp.version
    if stamp.tables is None:
        return False
    versions = dict(stamp.tables)
    return all(versions.get(t, 0) == v for t, v in sig)


@dataclass
class _Entry:
    """One workspace's kept parts and answers under one UTC day. A part or an answer kept for a
    day (`today`) carries that day in its key (_keyed), so the reads of several days, and the
    shared reads, which have no day of their own, live side by side. Each part carries the
    versions it was kept under (§7.23 (f)); the computed answers hold for `version` only."""

    version: int
    utc_day: date
    parts: dict[Hashable, tuple[_Sig, Any]] = field(default_factory=dict)
    computed: OrderedDict[Hashable, Any] = field(default_factory=OrderedDict)


def _keyed(stamp: Stamp, key: Hashable) -> Hashable:
    """`key` as kept for `stamp`: with the stamp's day last, its kind (first item) first."""
    if stamp.today is None:
        return key
    return (*key, ("day", stamp.today)) if isinstance(key, tuple) else (key, ("day", stamp.today))


class _Store:
    def __init__(self) -> None:
        self._entries: OrderedDict[UUID, _Entry] = OrderedDict()
        self._lock = threading.Lock()
        self.enabled = True

    def _entry(self, stamp: Stamp) -> _Entry | None:
        entry = self._entries.get(stamp.workspace_id)
        if entry is None or entry.utc_day != stamp.utc_day:
            return None
        return entry

    def _entry_to_keep(self, stamp: Stamp) -> _Entry:
        """The stamp's entry; an entry of another UTC day is replaced; under a newer version
        its computed answers go, its parts stay (each checked against its own versions)."""
        entry = self._entry(stamp)
        if entry is None:
            entry = _Entry(stamp.version, stamp.utc_day)
            self._entries[stamp.workspace_id] = entry
        elif entry.version != stamp.version:
            entry.computed.clear()
            entry.version = stamp.version
        self._entries.move_to_end(stamp.workspace_id)
        while len(self._entries) > MAX_WORKSPACES:
            self._entries.popitem(last=False)
        return entry

    def get(self, stamp: Stamp, key: Hashable) -> tuple[bool, Any]:
        found, _, value = self.get_part(stamp, key)
        return found, value

    def get_part(self, stamp: Stamp, key: Hashable) -> tuple[bool, frozenset[str] | None, Any]:
        """(found, the tables it was kept under (None: the whole version), the value)."""
        key = _keyed(stamp, key)
        with self._lock:
            entry = self._entry(stamp)
            kept = None if entry is None else entry.parts.get(key)
            if kept is None or not _holds(stamp, kept[0]):
                return False, None, None
            self._entries.move_to_end(stamp.workspace_id)
            return True, _sig_tables(kept[0]), kept[1]

    def put(
        self, stamp: Stamp, key: Hashable, value: Any, tables: frozenset[str] | None = None
    ) -> None:
        """Keep `value` under the versions of `tables` (None: the whole version)."""
        key = _keyed(stamp, key)
        with self._lock:
            entry = self._entry_to_keep(stamp)
            entry.parts.pop(key, None)
            # the newest last: the least recently kept dropped first
            entry.parts[key] = (_sig(stamp, tables), value)
            kind = _kind(key)
            if kind is not None:
                same = [k for k in entry.parts if _kind(k) == kind]
                for old in same[: max(0, len(same) - MAX_PARTS)]:
                    del entry.parts[old]

    def get_computed(self, stamp: Stamp, key: tuple[str, str]) -> tuple[bool, Any]:
        keyed = _keyed(stamp, key)
        with self._lock:
            entry = self._entry(stamp)
            if entry is None or entry.version != stamp.version or keyed not in entry.computed:
                return False, None
            entry.computed.move_to_end(keyed)
            self._entries.move_to_end(stamp.workspace_id)
            return True, entry.computed[keyed]

    def put_computed(self, stamp: Stamp, key: tuple[str, str], value: Any) -> None:
        keyed = _keyed(stamp, key)
        with self._lock:
            entry = self._entry_to_keep(stamp)
            entry.computed[keyed] = value
            entry.computed.move_to_end(keyed)
            kind = key[0]
            same = [k for k in entry.computed if k[0] == kind]
            for old in same[: max(0, len(same) - MAX_COMPUTED)]:
                del entry.computed[old]

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)


STORE = _Store()


def _kind(key: Hashable) -> str | None:
    return key[0] if isinstance(key, tuple) and key and isinstance(key[0], str) else None


class _Flights:
    """The keys being read or computed now, one leader each (§7.22 (a) 2, D348)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: dict[Hashable, threading.Event] = {}
        self._mine = threading.local()  # how many keys this thread leads now

    def leads(self) -> int:
        return getattr(self._mine, "count", 0)

    def lead(self, flight: Hashable) -> threading.Event | None:
        """None: the caller leads `flight` now (end it with `end`); else the leader's event."""
        with self._lock:
            event = self._events.get(flight)
            if event is not None:
                return event
            self._events[flight] = threading.Event()
        self._mine.count = self.leads() + 1
        return None

    def end(self, flight: Hashable) -> None:
        with self._lock:
            event = self._events.pop(flight)
        self._mine.count = self.leads() - 1
        event.set()

    def __len__(self) -> int:
        return len(self._events)


FLIGHTS = _Flights()


def _on_event_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def _shared[R](
    flight: Hashable | None, look: Callable[[], tuple[bool, Any]], make: Callable[[], R]
) -> R:
    """`look()`'s kept value, else `make()`'s (which keeps it where it may), computed once at a
    time per `flight` (§7.22 (a) 2): a caller leading no key waits for the leader of `flight`
    and looks again; a caller already leading one, on the event loop, or without a flight
    (nothing may be kept) never waits."""
    found, value = look()
    if found:
        return value
    if flight is None:
        return make()
    event = FLIGHTS.lead(flight)
    if event is None:
        try:
            return make()
        finally:
            FLIGHTS.end(flight)
    if FLIGHTS.leads() or _on_event_loop():
        return make()
    event.wait(WAIT_SECONDS)
    found, value = look()
    return value if found else make()


def keep[R](conn: Connection, key: Hashable, read: Callable[[Connection], R]) -> R:
    """`read(conn)` as one of every page's shared reads (§7.23 (a), D350): a kept part under
    the workspace's data version and UTC day, as `PlanInputs.part` keeps it, but with no day
    of its own: `key` names the read and every argument it takes besides the connection, the
    day included when the read depends on it."""
    return PlanInputs(conn, None).part(key, read)


def clear() -> None:
    """Forget every kept part (tests)."""
    STORE.clear()


def _per_table(conn: Connection) -> bool:
    """The database counts the writes per table (migration 0062, §7.23 (f))."""
    engine = conn.engine
    if engine not in _PER_TABLE and conn.execute(_HAS_TABLES).scalar_one():
        _PER_TABLE.add(engine)
    return engine in _PER_TABLE


def _stamp(conn: Connection, today: date | None) -> Stamp | None:
    """The key this transaction may keep under, or None: no workspace set, no version row,
    or the transaction has written to a workspace (its rows are not the version's).

    §7.30 (a), D404: the stamp the connection's last statement read, while it has run no
    other statement since (the same versions a statement now would read but for a commit
    elsewhere meanwhile, which the part's check after its read sees as before); else read
    now, where a part's read may be measured (the guard) with the scan counts in the same
    statement, which the first part read right after it takes as its `before`."""
    last = _last_read(conn)
    if last is not None:
        return _stamped(last.base, today)
    per_table = _per_table(conn)
    stamp, _ = _stamp_scans(conn, today, RECORD or per_table, per_table)
    return stamp


_Base = tuple[UUID, int, tuple[tuple[str, int], ...] | None]


@dataclass(frozen=True)
class _LastRead:
    """What the connection's last statement read of the stamp and the scan counts, and the
    transaction that statement ran in (weakly: the entry never keeps it alive)."""

    base: _Base | None  # None: nothing may be kept (see `_stamp`)
    counts: dict[str, int] | None
    transaction: "weakref.ref[Transaction]"


def _stamped(base: _Base | None, today: date | None) -> Stamp | None:
    if base is None:
        return None
    workspace_id, version, tables = base
    return Stamp(workspace_id, version, today, datetime.now(UTC).date(), tables)


def _stamp_scans(
    conn: Connection, today: date | None, scans: bool, per_table: bool | None = None
) -> tuple[Stamp | None, dict[str, int] | None]:
    """The stamp (as `_stamp`, always read now) and, with `scans`, the transaction's scan
    counts (as `_scans`) from one statement; both are kept on the connection until its next
    statement (`_stamp`, `_scans_now`)."""
    per_table = _per_table(conn) if per_table is None else per_table
    row = conn.execute(_STAMPS[(per_table, scans)]).one()
    counts = {name: int(n) for name, n in row.scans.items()} if scans else None
    base: _Base | None = None
    if row.workspace and row.version is not None and not row.queued:
        tables = None if row.tables is None else tuple(sorted(row.tables.items()))
        base = (UUID(row.workspace), row.version, tables)
    _keep_last(conn, base, counts)
    return _stamped(base, today), counts


@dataclass
class _Frame:
    """A part being read: the tables of the parts read inside it (§7.23 (f)); `whole` once
    one of them is kept under the whole version."""

    tables: set[str] = field(default_factory=set)
    whole: bool = False
    # RECORD: what its statements read of the event log, `event:<type>` per type filtered on,
    # `event` for a read of every type
    events: set[str] = field(default_factory=set)


_frames: ContextVar[tuple[_Frame, ...]] = ContextVar("hausbuch_plan_inputs_frames", default=())


def _joins(tables: frozenset[str] | None) -> None:
    """A part with `tables` was read: every part being read around it depends on them too."""
    for frame in _frames.get():
        if tables is None:
            frame.whole = True
        else:
            frame.tables.update(tables)


_marked: "weakref.WeakKeyDictionary[Engine, frozenset[str]]" = weakref.WeakKeyDictionary()


def _scans(conn: Connection) -> dict[str, int]:
    return {r.relname: r.scans for r in conn.execute(_SCANS)}


# §7.30 (a), D404: the stamp and the scan counts the connection's last statement read, until it
# runs another statement or begins a transaction (the counts are the transaction's): a part read
# right after a stamp or another part's check takes them instead of asking again.
# Review of 7 Dec 2026: `conn.info` belongs to the pooled connection, so it outlives the
# transaction (a commit, a rollback, the pool's reset on return, the next checkout). An entry
# counts only inside the root transaction that wrote it, while that transaction is active
# (`_last_read`); it is also dropped when the connection goes back to the pool or is taken out.
_LAST_READ = "hausbuch_plan_inputs_last_read"
_forgetting = False


def _forget_last(conn: Connection, *_args: Any) -> None:
    conn.info.pop(_LAST_READ, None)


def _forget_pooled(_dbapi_connection: Any, record: Any, *_args: Any) -> None:
    if record is not None:
        record.info.pop(_LAST_READ, None)


def _keep_last(conn: Connection, base: _Base | None, counts: dict[str, int] | None) -> None:
    global _forgetting
    if not _forgetting:
        sa_event.listen(Engine, "before_cursor_execute", _forget_last)
        sa_event.listen(Engine, "begin", _forget_last)
        sa_event.listen(Pool, "checkin", _forget_pooled)
        sa_event.listen(Pool, "checkout", _forget_pooled)
        _forgetting = True
    transaction = conn.get_transaction()
    if transaction is None:  # a statement ran outside a transaction: nothing to bind it to
        conn.info.pop(_LAST_READ, None)
        return
    conn.info[_LAST_READ] = _LastRead(base, counts, weakref.ref(transaction))


def _last_read(conn: Connection) -> _LastRead | None:
    """The entry `_keep_last` wrote, while the root transaction it was written in is the
    connection's active one; else None (and the stale entry is dropped)."""
    last = conn.info.get(_LAST_READ)
    if last is None:
        return None
    transaction = conn.get_transaction()
    if transaction is None or not transaction.is_active or last.transaction() is not transaction:
        conn.info.pop(_LAST_READ, None)
        return None
    return last


def _scans_now(conn: Connection) -> dict[str, int]:
    """The transaction's scan counts now: those its last statement read, else read now."""
    last = _last_read(conn)
    return _scans(conn) if last is None or last.counts is None else last.counts


_EVENT_READ = re.compile(r"\b(?:FROM|JOIN)\s+event\b")
_TYPE_FILTER = re.compile(r"\.type\s*(?:IN\b|=)")
_TYPE_VALUE = re.compile(r"^[a-z_]+\.[a-z_]+$")
_listening = False


def _strings(params: Any) -> Iterator[str]:
    if isinstance(params, dict):
        for value in params.values():
            yield from _strings(value)
    elif isinstance(params, list | tuple):
        for value in params:
            yield from _strings(value)
    elif isinstance(params, str):
        yield params


def _event_reads(conn, cursor, statement, params, context, executemany) -> None:  # noqa: ANN001
    """RECORD: a statement of a part's read that reads the event log records, in every part
    being read, the event types it filters on (`event:<type>`), or `event` without a filter."""
    frames = _frames.get()
    if not frames or not _EVENT_READ.search(statement):
        return
    types = {v for v in _strings(params) if _TYPE_VALUE.match(v)}
    read = {f"event:{t}" for t in types} if types and _TYPE_FILTER.search(statement) else {"event"}
    for frame in frames:
        frame.events.update(read)


def _listen() -> None:
    global _listening
    if not _listening:
        sa_event.listen(Engine, "before_cursor_execute", _event_reads)
        _listening = True


def _outside(
    conn: Connection,
    before: dict[str, int],
    after: dict[str, int],
    tables: frozenset[str],
    events: set[str],
) -> tuple[list[str], list[str]]:
    """What the read scanned outside `tables` (each scanned table among them, a read of the
    event log declaring `event` or each type it filters on as `event:<type>`), and the tables
    it scanned without 0062's marks (never written to a version: only the whole version may
    keep a read of one)."""
    scanned = {t for t, n in after.items() if n != before.get(t, 0)} - _COUNTERS
    if conn.engine not in _marked:
        _marked[conn.engine] = frozenset(r.relname for r in conn.execute(_MARKED))
    marked = _marked[conn.engine]
    covered = set(tables)
    if "event" in tables:
        covered |= events  # every type
    elif "event" in scanned and events and events <= tables:
        covered.add("event")  # each type it filters on is declared
    outside = sorted((scanned - covered) | (events - covered))
    unmarked = sorted(scanned - marked) if marked else []
    return outside, unmarked


class PlanInputs:
    """The lever-independent reads of one call on `today`, each read once per call and,
    while the data version holds, once per version (the module doc)."""

    def __init__(self, conn: Connection, today: date | None) -> None:
        self.conn = conn
        self.today = today  # None: only `part` and `computed` (keep), never the plan's parts
        self._stamp = None if _bypass.get() or not STORE.enabled else _stamp(conn, today)
        self._local: dict[Hashable, Any] = {}

    @property
    def keeps(self) -> bool:
        return self._stamp is not None

    def part(self, key: Hashable, read: Callable[[Connection], T]) -> T:
        """`read(conn)`'s value under `key`: from this call, else kept, else read now (and
        kept when no version moved meanwhile), under the versions of the tables its kind
        declares and of the parts read inside it (§7.23 (f)). An exception of `read`
        propagates and nothing is kept."""
        if key not in self._local:
            self._local[key] = self._part(key, read)
        tables, value = self._local[key]
        _joins(tables)
        return value

    def _part(
        self, key: Hashable, read: Callable[[Connection], T]
    ) -> tuple[frozenset[str] | None, T]:
        stamp = self._stamp
        kind = _kind(key)
        declared = read_tables.declared(kind)
        uses = read_tables.USES.get(kind) if isinstance(kind, str) else None

        def look() -> tuple[bool, Any]:
            if stamp is None:
                return False, None
            found, tables, value = STORE.get_part(stamp, key)
            return found, (tables, value)

        def make() -> tuple[frozenset[str] | None, T]:
            # the guard (§7.23 (f)): a read that may be kept under its tables is measured
            guard = RECORD or (
                declared is not None and stamp is not None and stamp.tables is not None
            )
            frame = _Frame()
            token = _frames.set((*_frames.get(), frame))
            try:
                if guard:
                    _listen()
                before = _scans_now(self.conn) if guard else None
                value = read(self.conn)
            finally:
                _frames.reset(token)
            tables = None if declared is None or frame.whole else declared | frozenset(frame.tables)
            if tables is not None and uses:
                # a value its read took as an argument (read_tables.USES): the tables of the
                # parts of this call it came from, read before it or inside it
                used = [v[0] for k, v in self._local.items() if _kind(k) in uses]
                tables = None if not used or None in used else tables.union(*used)
            measured = before is not None and tables is not None
            # the check: the version again and, when measured, the scan counts, one statement
            now, after = (
                _stamp_scans(self.conn, self.today, measured or guard)
                if measured or stamp is not None
                else (None, None)
            )
            if measured:
                assert before is not None and after is not None and tables is not None
                outside, unmarked = _outside(self.conn, before, after, tables, frame.events)
                if outside or unmarked:
                    message = (
                        f"part {kind or key!r} read {outside} outside its declared tables"
                        f" (services/read_tables.py); not counted per table: {unmarked}"
                    )
                    if RECORD:
                        raise UndeclaredRead(message)
                    logger.error("%s; kept under the whole version", message)
                    tables = None
            if stamp is not None and now == stamp:
                STORE.put(stamp, key, value, tables)
            return tables, value

        return _shared(None if stamp is None else (stamp, "part", key), look, make)

    def once(self, key: Hashable, compute: Callable[[], T]) -> T:
        """`compute()`'s value under `key` for this call only, never kept across calls (phase 10
        §7.19 (b) 7: a figure that depends on levers, read by two parts of one preview)."""
        local = ("once", key)
        if local not in self._local:
            self._local[local] = compute()
        return self._local[local]

    def computed(self, kind: str, argument: object, compute: Callable[[], T]) -> T:
        """`compute()`, a pure rule's answer for `argument` alone (phase 10 §7.21 (a), D344):
        from this call, else kept under this call's key, else computed now and kept (the module
        doc). Each call gets a deep copy, so no reader changes the kept answer. An argument
        whose repr names an object's address is computed and never kept."""
        text_ = repr(argument)
        if _ADDRESS.search(text_):
            return compute()
        key = (kind, hashlib.sha256(text_.encode()).hexdigest())
        local = ("computed", key)
        if local not in self._local:
            stamp = self._stamp

            def look() -> tuple[bool, Any]:
                return (False, None) if stamp is None else STORE.get_computed(stamp, key)

            def make() -> T:
                value = compute()
                if stamp is not None:
                    STORE.put_computed(stamp, key, value)
                return value

            flight = None if stamp is None else (stamp, "computed", key)
            self._local[local] = _shared(flight, look, make)
        return deepcopy(self._local[local])

    def computed_if_kept(self, kind: str, argument: object) -> tuple[bool, Any]:
        """(True, a deep copy of `computed(kind, argument)`'s answer) when this call or the
        store already holds it, else (False, None); never computes (phase 10 §7.31 (a))."""
        text_ = repr(argument)
        if _ADDRESS.search(text_):
            return False, None
        key = (kind, hashlib.sha256(text_.encode()).hexdigest())
        local = ("computed", key)
        if local in self._local:
            return True, deepcopy(self._local[local])
        if self._stamp is None:
            return False, None
        found, value = STORE.get_computed(self._stamp, key)
        return (True, deepcopy(value)) if found else (False, None)

    # --- The parts the plan reads ---------------------------------------------------------

    def month_inputs(self, months: Sequence[str]) -> "MonthInputs | None":
        from .health import read_month_inputs

        if not months:
            return None
        return self.part(
            ("months", tuple(months)),
            lambda c: read_month_inputs(c, months, self.today, inputs=self),
        )

    def reads(
        self, months: Sequence[str], one_off_codes: frozenset[AllocationCategory]
    ) -> "dict[str, MonthRead]":
        """services.health.read_months(conn, months, today, one_off_codes), its rules run on
        every call: the codes counted as one-off (phase 10 D307, the levers' switches) are
        applied by the rules here, never kept."""
        from .health import months_from_inputs

        inputs = self.month_inputs(months)
        if inputs is None:
            return {}
        # phase 10 §7.24 (b) 7, D361: the rules once per call for the same months and codes (a
        # preview asked them six times); a new dict each time, the reads themselves shared
        key = ("reads", tuple(months), frozenset(one_off_codes))
        return dict(self.once(key, lambda: months_from_inputs(months, inputs, one_off_codes)))

    def ended_reads(self, one_off_codes: frozenset[AllocationCategory]) -> "dict[str, MonthRead]":
        from .health import ended_months

        return self.reads(ended_months(self.today), one_off_codes)
