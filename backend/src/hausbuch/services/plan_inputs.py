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
"""

import asyncio
import hashlib
import re
import threading
from collections import OrderedDict
from collections.abc import Callable, Hashable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import UUID

from sqlalchemy import Connection, text

from hausbuch.schemas.allocation import AllocationCategory

if TYPE_CHECKING:  # services.health and the shared reads (§7.23 (a)) import this module
    from .health import MonthInputs, MonthRead

T = TypeVar("T")

MAX_WORKSPACES = 4
WAIT_SECONDS = 120.0  # §7.22 (a) 3: above the slowest computation the server log saw
MAX_COMPUTED = 16  # per kind and key: the previews' changing levers never grow it further
MAX_PARTS = 32  # per kind (a key's first item) and key: a day in a query never grows it further
# a default repr names the object's address, which a later object may reuse: never a key
_ADDRESS = re.compile(r" at 0x[0-9a-fA-F]+>")

_STAMP = text(
    "SELECT current_setting('app.workspace_id', true) AS workspace,"
    " coalesce(current_setting('app.data_version_queued', true), '') AS queued,"
    " (SELECT v.version FROM workspace_data_version v"
    "  WHERE v.workspace_id::text = current_setting('app.workspace_id', true)) AS version"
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


@dataclass(frozen=True)
class Stamp:
    workspace_id: UUID
    version: int
    today: date | None  # None: a shared read's (keep), whose key names a day it depends on
    utc_day: date


@dataclass
class _Entry:
    """One workspace's kept parts and answers under one data version and UTC day. A part or
    an answer kept for a day (`today`) carries that day in its key (_keyed), so the reads of
    several days, and the shared reads, which have no day of their own, live side by side."""

    version: int
    utc_day: date
    parts: dict[Hashable, Any] = field(default_factory=dict)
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
        if entry is None or (entry.version, entry.utc_day) != (stamp.version, stamp.utc_day):
            return None
        return entry

    def _entry_to_keep(self, stamp: Stamp) -> _Entry:
        """The stamp's entry; an entry under another version or UTC day is replaced."""
        entry = self._entry(stamp)
        if entry is None:
            entry = _Entry(stamp.version, stamp.utc_day)
            self._entries[stamp.workspace_id] = entry
        self._entries.move_to_end(stamp.workspace_id)
        while len(self._entries) > MAX_WORKSPACES:
            self._entries.popitem(last=False)
        return entry

    def get(self, stamp: Stamp, key: Hashable) -> tuple[bool, Any]:
        key = _keyed(stamp, key)
        with self._lock:
            entry = self._entry(stamp)
            if entry is None or key not in entry.parts:
                return False, None
            self._entries.move_to_end(stamp.workspace_id)
            return True, entry.parts[key]

    def put(self, stamp: Stamp, key: Hashable, value: Any) -> None:
        key = _keyed(stamp, key)
        with self._lock:
            entry = self._entry_to_keep(stamp)
            entry.parts.pop(key, None)
            entry.parts[key] = value  # the newest last: the least recently kept dropped first
            kind = _kind(key)
            if kind is not None:
                same = [k for k in entry.parts if _kind(k) == kind]
                for old in same[: max(0, len(same) - MAX_PARTS)]:
                    del entry.parts[old]

    def get_computed(self, stamp: Stamp, key: tuple[str, str]) -> tuple[bool, Any]:
        keyed = _keyed(stamp, key)
        with self._lock:
            entry = self._entry(stamp)
            if entry is None or keyed not in entry.computed:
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


def _stamp(conn: Connection, today: date | None) -> Stamp | None:
    """The key this transaction may keep under, or None: no workspace set, no version row,
    or the transaction has written to a workspace (its rows are not the version's)."""
    row = conn.execute(_STAMP).one()
    if not row.workspace or row.version is None or row.queued:
        return None
    return Stamp(UUID(row.workspace), row.version, today, datetime.now(UTC).date())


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
        kept when the version did not move meanwhile). An exception of `read` propagates and
        nothing is kept."""
        if key in self._local:
            return self._local[key]
        stamp = self._stamp

        def look() -> tuple[bool, Any]:
            return (False, None) if stamp is None else STORE.get(stamp, key)

        def make() -> T:
            value = read(self.conn)
            if stamp is not None and _stamp(self.conn, self.today) == stamp:
                STORE.put(stamp, key, value)
            return value

        value = _shared(None if stamp is None else (stamp, "part", key), look, make)
        self._local[key] = value
        return value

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
        return {} if inputs is None else months_from_inputs(months, inputs, one_off_codes)

    def ended_reads(self, one_off_codes: frozenset[AllocationCategory]) -> "dict[str, MonthRead]":
        from .health import ended_months

        return self.reads(ended_months(self.today), one_off_codes)
