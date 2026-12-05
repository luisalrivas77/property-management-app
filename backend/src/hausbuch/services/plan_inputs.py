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
- one entry per workspace, the least recently used of MAX_WORKSPACES dropped first; an
  entry under an older version or day is replaced, never served;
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
from typing import Any, TypeVar
from uuid import UUID

from sqlalchemy import Connection, text

from hausbuch.schemas.allocation import AllocationCategory

from .health import MonthInputs, MonthRead, months_from_inputs, read_month_inputs

T = TypeVar("T")

MAX_WORKSPACES = 4
WAIT_SECONDS = 120.0  # §7.22 (a) 3: above the slowest computation the server log saw
MAX_COMPUTED = 16  # per kind and key: the previews' changing levers never grow it further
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
    today: date
    utc_day: date


@dataclass
class _Entry:
    stamp: Stamp
    parts: dict[Hashable, Any] = field(default_factory=dict)
    computed: OrderedDict[tuple[str, str], Any] = field(default_factory=OrderedDict)


class _Store:
    def __init__(self) -> None:
        self._entries: OrderedDict[UUID, _Entry] = OrderedDict()
        self._lock = threading.Lock()
        self.enabled = True

    def get(self, stamp: Stamp, key: Hashable) -> tuple[bool, Any]:
        with self._lock:
            entry = self._entries.get(stamp.workspace_id)
            if entry is None or entry.stamp != stamp or key not in entry.parts:
                return False, None
            self._entries.move_to_end(stamp.workspace_id)
            return True, entry.parts[key]

    def put(self, stamp: Stamp, key: Hashable, value: Any) -> None:
        with self._lock:
            entry = self._entries.get(stamp.workspace_id)
            if entry is None or entry.stamp != stamp:
                entry = _Entry(stamp)
                self._entries[stamp.workspace_id] = entry
            entry.parts[key] = value
            self._entries.move_to_end(stamp.workspace_id)
            while len(self._entries) > MAX_WORKSPACES:
                self._entries.popitem(last=False)

    def get_computed(self, stamp: Stamp, key: tuple[str, str]) -> tuple[bool, Any]:
        with self._lock:
            entry = self._entries.get(stamp.workspace_id)
            if entry is None or entry.stamp != stamp or key not in entry.computed:
                return False, None
            entry.computed.move_to_end(key)
            self._entries.move_to_end(stamp.workspace_id)
            return True, entry.computed[key]

    def put_computed(self, stamp: Stamp, key: tuple[str, str], value: Any) -> None:
        with self._lock:
            entry = self._entries.get(stamp.workspace_id)
            if entry is None or entry.stamp != stamp:
                entry = _Entry(stamp)
                self._entries[stamp.workspace_id] = entry
            entry.computed[key] = value
            entry.computed.move_to_end(key)
            kind = key[0]
            same = [k for k in entry.computed if k[0] == kind]
            for old in same[: max(0, len(same) - MAX_COMPUTED)]:
                del entry.computed[old]
            self._entries.move_to_end(stamp.workspace_id)
            while len(self._entries) > MAX_WORKSPACES:
                self._entries.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)


STORE = _Store()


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


def clear() -> None:
    """Forget every kept part (tests)."""
    STORE.clear()


def _stamp(conn: Connection, today: date) -> Stamp | None:
    """The key this transaction may keep under, or None: no workspace set, no version row,
    or the transaction has written to a workspace (its rows are not the version's)."""
    row = conn.execute(_STAMP).one()
    if not row.workspace or row.version is None or row.queued:
        return None
    return Stamp(UUID(row.workspace), row.version, today, datetime.now(UTC).date())


class PlanInputs:
    """The lever-independent reads of one call on `today`, each read once per call and,
    while the data version holds, once per version (the module doc)."""

    def __init__(self, conn: Connection, today: date) -> None:
        self.conn = conn
        self.today = today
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

    def month_inputs(self, months: Sequence[str]) -> MonthInputs | None:
        if not months:
            return None
        return self.part(
            ("months", tuple(months)), lambda c: read_month_inputs(c, months, self.today)
        )

    def reads(
        self, months: Sequence[str], one_off_codes: frozenset[AllocationCategory]
    ) -> dict[str, MonthRead]:
        """services.health.read_months(conn, months, today, one_off_codes), its rules run on
        every call: the codes counted as one-off (phase 10 D307, the levers' switches) are
        applied by the rules here, never kept."""
        inputs = self.month_inputs(months)
        return {} if inputs is None else months_from_inputs(months, inputs, one_off_codes)

    def ended_reads(self, one_off_codes: frozenset[AllocationCategory]) -> dict[str, MonthRead]:
        from .health import ended_months

        return self.reads(ended_months(self.today), one_off_codes)
