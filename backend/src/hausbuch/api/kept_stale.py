"""Stale while updating (phase 10 §7.34 (b), D442–D447): while the household's background jobs
write, a person's page shows the last figures, marked as updating, instead of waiting for a
computation that competes with the jobs and is discarded by their next commit.

The kept answers (api/kept_answers.py) are keyed by the workspace's data version, which every
commit moves. On 7 Dec 2026 a 42-line import's matching jobs moved it every one or two seconds
for two minutes, so every page computed from scratch (5–28 s on the quarter vCPU) and 26 of the
29 answers computed in that time were discarded because a job committed meanwhile.

This module holds, apart from the store, the newest answer per kept key less its version (a
"slot": path, query, workspace, member, both days, language, app and rule version) of the
routes in STALE_ROUTES, and decides whether a person's request that missed the store may be
served it. Nothing here ever enters the store: `get`, `join`, the refresh's `is_kept` and the
checks never see a held answer.

An answer is held (`offer`), one per slot (the newest), at most MAX_HELD_BYTES (the least
recently served or held dropped first; the bytes are mostly the store's own), when a request
computed it with status 200, complete, without a cookie, the store not bypassed, and no
person's write request ended or ran while it computed (the write generation the same at its
start and end); also when a job's commit moved the version meanwhile (D445), as long as both
days stayed the same: such an answer is exactly what the person was sent today, and it is only
ever served flagged, never as current. A store hit is held too (D453): it is the current
answer at the request's stamp, so a page the person opened before an upload is there to be
shown after it.

A person's write that starts a batch (D453, STARTER_WRITES: a statement import, an exchange
export import, „Jetzt aktualisieren“, a wallet's refresh) does not block serving that batch's
held answers on the routes of FIRST_VISIT_ROUTES: its new data is not worked in until the
batch's jobs ran, so an answer computed now is no more correct than the one held before it.
Its write ends by opening the batch (`write_ended(starter)`) at the data version and time read
before the write ran, so an answer held just before the upload counts as the batch's start.
It is such a write only when it answered 2xx and the very job it queues (STARTER_WRITES names
the task, and the import, wallet or job it must be for) is in the queue, newer than the
queue's newest job before the write, waiting or picked up; otherwise it is an ordinary write
and blocks (an upload or a typed balance that leaves the import unreconciled, an exchange
export import, which queues no job). Residual: a job of the same task for the same import,
wallet or job queued by someone else during the write counts as the write's own (two
„Jetzt aktualisieren“ at once; a wallet's morning sync). Every other person's write blocks
as before (D444), and on STRICT_ROUTES (the lists a person reads line by line) a starter
blocks too.

A held answer is served (`serve`) only when all of these hold:
1. the route is in STALE_ROUTES (tax figures, exports and pages polled for a job's progress
   never are, NEVER_STALE says why for every other kept route);
2. the request is a person's (never the warm's, the refresh's or a check's), and no person's
   write request is running anywhere;
3. a batch of background jobs is running for its workspace (`Batches`): a job of it runs in
   this process, or the last one ended less than WAITING_GRACE ago while another job of the
   workspace waited in the queue;
4. the held answer was computed at or after the batch's start (its data version at least the
   version read when the batch's first job started, or before the write that started it),
   and after the last person's write (its write generation the current one; on the routes
   of FIRST_VISIT_ROUTES, after the last person's write other than a batch's starter);
5. it is not expired (`keep_until`, the inbox's cards), and it has been out of date for at
   most STALE_FOR (3 minutes): from its computation's start, or from the batch's start for an
   answer computed before the batch;
6. the request's own key is newer (a held answer is never the current one).

Batches live in this process only: the jobs run in the API's in-process worker, which calls
`job_started` and `job_ended` around every task that names a workspace (jobs/tasks.py). A job
run by any other process opens no batch, so its writes are never served stale. Nothing is
stored in the database.
"""

import json
import logging
import re
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

logger = logging.getLogger("hausbuch.api.kept_stale")

UPDATING_HEADER = b"x-hausbuch-updating"
STALE_FOR = timedelta(minutes=3)
# After a batch's last running job ended with another job of the workspace waiting (due now or
# within this long), the batch stays open this long for the worker to start it.
WAITING_GRACE = timedelta(seconds=30)
MAX_HELD_BYTES = 16 * 1024 * 1024

# The kept routes whose answer may be served while updating: the household's pages measured
# slow during the import of 7 Dec 2026 and their siblings on the same pages. None computes a tax
# figure (a tax, a refund, a taxable or tax-free amount or status) or is an export or a page
# polled for a job's progress; a tax already booked on a payment (the bank's withheld tax on a
# distribution) and a tax estimate used as one input of the plan or the goal may be shown
# (D446; tests/api/test_kept_stale.py reads their answers' schemas for tax fields).
STALE_ROUTES: frozenset[str] = frozenset(
    {
        # Übersicht and Zu prüfen
        "/api/inbox",
        "/api/inbox/lines",
        "/api/inbox/budget",
        "/api/net-worth",
        "/api/net-worth/overview",
        "/api/net-worth/parts",
        "/api/health",
        "/api/health/months",
        "/api/health/net-worth-series",
        "/api/household/cashflow",
        "/api/properties",
        "/api/properties/equity",
        "/api/owners",
        # Konten
        "/api/accounts",
        "/api/accounts/{account_id}/transactions",
        "/api/accounts/{account_id}/movements",
        "/api/accounts/{account_id}/month",
        # Anlagen
        "/api/assets",
        "/api/assets/overview",
        "/api/assets/performance",
        "/api/assets/etf",
        # Haushalt: Monat, Ziel, Euer Plan, Durchspielen
        "/api/household-scenarios",
        "/api/household-plan",
        "/api/household-plan/comparison",
        "/api/household-budget",
        "/api/household-budget/fixed",
        "/api/household-goal",
        "/api/household-goal/plan",
        "/api/household-goal/tracking",
        "/api/household-goal/details",
        "/api/household/recurring",
        "/api/household/differences",
        "/api/household/lines",
        "/api/household/month-lines",
        "/api/household/one-offs",
        "/api/household-events",
    }
)

# D453: the routes of STALE_ROUTES a person's batch-starting write (an import's upload, a refresh)
# does not block: computed figures and summaries, which the batch's jobs work the new data into.
# The rest of STALE_ROUTES, STRICT_ROUTES, are lists a person reads line by line right after
# an upload (the new bank lines, Zu prüfen); there a starter blocks like any write.
_LINES = "the account's bank lines: the uploaded lines are shown at once"
_ZU_PRUEFEN = "Zu prüfen's lists and cards: what the upload asks is shown at once"
_LINE_LIST = "a list of single lines (Monat's lines): the uploaded lines are shown at once"
STRICT_ROUTES: dict[str, str] = {
    "/api/inbox": _ZU_PRUEFEN,
    "/api/inbox/lines": _ZU_PRUEFEN,
    "/api/inbox/budget": _ZU_PRUEFEN,
    "/api/accounts/{account_id}/transactions": _LINES,
    "/api/accounts/{account_id}/movements": _LINES,
    "/api/accounts/{account_id}/month": _LINES,
    "/api/household/lines": _LINE_LIST,
    "/api/household/month-lines": _LINE_LIST,
}
FIRST_VISIT_ROUTES: frozenset[str] = frozenset(
    {
        "/api/net-worth",
        "/api/net-worth/overview",
        "/api/net-worth/parts",
        "/api/health",
        "/api/health/months",
        "/api/health/net-worth-series",
        "/api/household/cashflow",
        "/api/properties",
        "/api/properties/equity",
        "/api/owners",
        "/api/accounts",
        "/api/assets",
        "/api/assets/overview",
        "/api/assets/performance",
        "/api/assets/etf",
        "/api/household-scenarios",
        "/api/household-plan",
        "/api/household-plan/comparison",
        "/api/household-budget",
        "/api/household-budget/fixed",
        "/api/household-goal",
        "/api/household-goal/plan",
        "/api/household-goal/tracking",
        "/api/household-goal/details",
        "/api/household/recurring",
        "/api/household/differences",
        "/api/household/one-offs",
        "/api/household-events",
    }
)

JOB_ID = "job id"  # StarterJob.arg naming the job's own id, not one of its arguments


@dataclass(frozen=True)
class StarterJob:
    """The job a STARTER_WRITES write queues (D453): its task, and how to tell it is the
    write's own: the job argument `arg` (or its id, JOB_ID) equal to the path's parameter of
    the same name (`from_path`) or to the answer's JSON key `from_answer`."""

    task: str | None  # None: the write queues no job, so it never starts a batch
    arg: str | None = None
    from_path: bool = False
    from_answer: str | None = None


_MATCH_IMPORT_FROM_ANSWER = StarterJob("match_import", "import_id", from_answer="id")
_MATCH_IMPORT_FROM_PATH = StarterJob("match_import", "import_id", from_path=True)

# D453: a person's write on one of these routes may start a batch of background jobs (it queues
# them in its own transaction): the statement imports (an upload, a stored document) and the
# typed balances that reconcile an import queue the import's matching when the import is
# reconciled (Q-O299); „Jetzt aktualisieren“ queues the crypto refresh, a wallet's refresh its
# sync. The exchange export imports write their movements at once and queue nothing: listed so
# the choice is visible, they always block. Templates of POST.
STARTER_WRITES: dict[str, StarterJob] = {
    "/api/accounts/{account_id}/imports": _MATCH_IMPORT_FROM_ANSWER,
    "/api/documents/{document_id}/import-statement": _MATCH_IMPORT_FROM_ANSWER,
    "/api/imports/{import_id}/balances": _MATCH_IMPORT_FROM_PATH,
    "/api/imports/{import_id}/opening-from-closing": _MATCH_IMPORT_FROM_PATH,
    "/api/accounts/{account_id}/movement-imports": StarterJob(None),
    "/api/documents/{document_id}/import-exchange": StarterJob(None),
    "/api/crypto/refresh": StarterJob("refresh_crypto", JOB_ID, from_answer="job_id"),
    "/api/wallets/{account_id}/sync": StarterJob("sync_wallet", "account_id", from_path=True),
}
_STARTER_PATTERNS = [
    (re.compile("^" + re.sub(r"\{([a-z_]+)\}", r"(?P<\1>[^/]+)", template) + "$"), template)
    for template in sorted(STARTER_WRITES)
]


def starter_route(method: str, path: str) -> str | None:
    """The STARTER_WRITES template a POST to `path` matches whose write queues a job, if
    any (an exchange import's queues none)."""
    if method != "POST":
        return None
    for pattern, template in _STARTER_PATTERNS:
        if pattern.match(path):
            return template if STARTER_WRITES[template].task is not None else None
    return None


def starter_job(template: str, path: str, answer: bytes) -> tuple[str, str, str] | None:
    """The (task, argument or JOB_ID, value) of the job a STARTER_WRITES write must have
    queued, read from its path or its answer; None when the answer does not name it."""
    spec = STARTER_WRITES[template]
    if spec.task is None or spec.arg is None:
        return None
    if spec.from_path:
        match = next(p.match(path) for p, t in _STARTER_PATTERNS if t == template)
        value = match.group(spec.arg) if match else None
    else:
        try:
            value = json.loads(answer).get(spec.from_answer)
        except (ValueError, AttributeError):
            return None
    if value is None:
        return None
    return spec.task, spec.arg, str(value)


_TAX = "a tax figure, a tax draft's input or an export: never stale (D446)"
_TAX_IN_ANSWER = "its answer computes a tax figure (a refund, a sale's tax, the tax-free status)"
_POLLED = "polled for a job's progress (a document read, the plan's explanation): never stale"
_ACTED_ON = "a list the person acts on item by item; computed at once"
_RECORD = "one record's page, opened rarely and computed in well under a second"
# Every other kept route, with why it is never served stale; a test fails for a kept route in
# neither or both.
NEVER_STALE: dict[str, str] = {
    "/api/properties/{property_id}/checklist": _TAX,
    "/api/properties/page": _TAX,
    "/api/properties/{property_id}/flat-rate-check": _TAX,
    "/api/properties/{property_id}/anlage-v": _TAX,
    "/api/properties/{property_id}/anlage-v/sources": _TAX,
    "/api/properties/{property_id}/anlage-v/exports": _TAX,
    "/api/properties/{property_id}/tax-inputs": _TAX,
    "/api/owners/{owner_id}/anlage-n": _TAX,
    "/api/owners/{owner_id}/anlage-n/exports": _TAX,
    "/api/tax/return-estimate": _TAX,
    "/api/properties/payback": _TAX_IN_ANSWER,
    "/api/holdings/crypto": _TAX_IN_ANSWER,
    "/api/holdings/crypto/sell-plan": _TAX_IN_ANSWER,
    "/api/wallets/holdings": _TAX_IN_ANSWER,
    "/api/tax/anlage-n/years": _TAX,
    "/api/tax/questionnaire": _TAX,
    "/api/tax/{tax_year}/guide": _TAX,
    "/api/tax/{tax_year}/deductions": _TAX,
    "/api/income-inputs": _TAX,
    "/api/tax-rate": _TAX,
    "/api/return-inputs": _TAX,
    "/api/return-inputs/{return_input_id}/evidence": _TAX,
    "/api/documents/{document_id}/proposals": _POLLED,
    "/api/proposals/{proposal_id}": _POLLED,
    "/api/household-plan/explanation": _POLLED,
    "/api/documents": _POLLED,
    "/api/possible-duplicates": _ACTED_ON,
    "/api/reminders": _ACTED_ON,
    "/api/transfers/open": _ACTED_ON,
    "/api/imports/{import_id}": _POLLED,
    "/api/accounts/{account_id}/imports": _POLLED,
    "/api/transactions/{transaction_id}/allocations": _ACTED_ON,
    "/api/wallets/{account_id}/groups": _ACTED_ON,
    "/api/wallets/{account_id}/answered": _ACTED_ON,
    "/api/wallets/{account_id}/hidden-tokens": _ACTED_ON,
    "/api/properties/{property_id}/units": _RECORD,
    "/api/properties/{property_id}/loans": _RECORD,
    "/api/units/{unit_id}/tenancies": _RECORD,
    "/api/tenants": _RECORD,
    "/api/accounts/auto-rate": _RECORD,
    "/api/accounts/{account_id}": _RECORD,
    "/api/accounts/{account_id}/ownership": _RECORD,
    "/api/accounts/{account_id}/bank-statements": _RECORD,
    "/api/accounts/{account_id}/exchange": _RECORD,
    "/api/transfers": _RECORD,
    "/api/net-worth/snapshots": _RECORD,
    "/api/net-worth/snapshots/{run_id}": _RECORD,
    "/api/wallets/{account_id}": _RECORD,
    "/api/wallets/{account_id}/lots": _RECORD,
    "/api/owners/{owner_id}": _RECORD,
    "/api/properties/{property_id}/ownership": _RECORD,
    "/api/properties/{property_id}/acquisition-costs": _RECORD,
    "/api/properties/{property_id}/price-splits": _RECORD,
    "/api/properties/{property_id}/purchase-summary": _RECORD,
    "/api/properties/{property_id}/card": _RECORD,
    "/api/properties/{property_id}/documents": _RECORD,
    "/api/properties/{property_id}/performance/actuals": _RECORD,
    "/api/properties/{property_id}/performance/projection": _RECORD,
    "/api/properties/{property_id}/scenarios": _RECORD,
    "/api/units/{unit_id}": _RECORD,
    "/api/units/{unit_id}/documents": _RECORD,
    "/api/tenants/{tenant_id}/documents": _RECORD,
    "/api/tenants/{tenant_id}/tenancies": _RECORD,
    "/api/tenancies/{tenancy_id}": _RECORD,
    "/api/tenancies/{tenancy_id}/deposits": _RECORD,
    "/api/tenancies/{tenancy_id}/rent-schedule": _RECORD,
    "/api/tenancies/{tenancy_id}/rent": _RECORD,
    "/api/tenancies/{tenancy_id}/documents": _RECORD,
    "/api/loans/{loan_id}": _RECORD,
    "/api/loans/{loan_id}/schedule": _RECORD,
    "/api/loans/{loan_id}/summary": _RECORD,
    "/api/loans/{loan_id}/documents": _RECORD,
    "/api/documents/{document_id}/links": _RECORD,
    "/api/documents/{document_id}/retention": _RECORD,
}

# D444, Q-O298: the sign-in and sign-out routes write a session, never a figure a page shows, so
# they are not a person's write for these rules (Q-O298). Every other write still is.
NO_FIGURE_WRITES: frozenset[str] = frozenset(
    {
        "/api/auth/login/options",
        "/api/auth/login/verify",
        "/api/auth/logout",
        "/api/auth/logout-all",
    }
)


def writes_figures(method: str, path: str) -> bool:
    """Whether a request is a person's write for stale serving (D444): any method but GET,
    HEAD and OPTIONS, except a POST to the sign-in and sign-out routes (D444, Q-O298)."""
    if method in ("GET", "HEAD", "OPTIONS"):
        return False
    return not (method == "POST" and path in NO_FIGURE_WRITES)


# Tasks that never open a batch: they write nothing a page reads (the warm and the check run
# as async tasks and are not wrapped anyway).
NO_BATCH_TASKS: frozenset[str] = frozenset({"kept_answers_warm_now", "kept_answers_check"})


def slot_of(key: Any) -> tuple:
    """A kept key less its data version (api.kept_answers.Key)."""
    return (
        key.path,
        key.query,
        key.workspace_id,
        key.user_id,
        key.stamp.berlin_day,
        key.stamp.utc_day,
        key.locale,
        key.app_version,
        key.rule_version,
    )


@dataclass(frozen=True)
class Held:
    """One answer held for serving while updating."""

    entry: Any  # api.kept_answers.Entry: the bytes and headers as the route sent them
    version: int  # the data version read before it was computed
    computed_at: datetime  # the store's clock when its computation started
    generation: int  # the person-write generation when its computation started
    blocking: int  # the same, counting no batch-starting write (D453)


@dataclass(frozen=True)
class Starter:
    """A person's write that started a batch (D453), read before it ran."""

    workspace_id: UUID
    version: int  # the workspace's data version before the write
    began_at: datetime


@dataclass
class Batch:
    """Background jobs of one workspace running now (§7.34 (b), D443)."""

    start_version: int  # the data version when its first job started
    opened_at: datetime
    running: int = 0
    waiting_until: datetime | None = None  # after the last ended, while jobs wait in the queue
    paused_s: float = 0.0  # D454: how long its jobs waited for people's requests in all
    # D443: its last running job ended and the queue is being read: a job starting meanwhile
    # joins it (its start version and pause budget stay) instead of opening a new one
    closing: bool = False

    def active(self, now: datetime) -> bool:
        if self.running > 0 or self.closing:
            return True
        return self.waiting_until is not None and now < self.waiting_until


@dataclass(frozen=True)
class Decision:
    """Why a held answer was or was not served; `held` set only when served."""

    reason: str
    held: Held | None = None


class StaleWhileUpdating:
    """The held answers, the batches and the person-write generation. Thread-safe: the job
    hooks run in the worker's threads, the rest on the event loop."""

    def __init__(self, clock: Callable[[], datetime], *, max_bytes: int = MAX_HELD_BYTES) -> None:
        self.clock = clock
        self.max_bytes = max_bytes
        self._lock = threading.Lock()
        self._held: OrderedDict[tuple, Held] = OrderedDict()
        self._bytes = 0
        self._batches: dict[UUID, Batch] = {}
        # D444: moves when a person's write request (any method but GET, HEAD, OPTIONS) ends;
        # while one runs, `writes_running` is above 0 and nothing is served stale.
        self.generation = 0
        self.writes_running = 0
        # D453: moves like `generation`, except for a write that started a batch
        self.blocking = 0

    # --- A person's writes (the middleware) -----------------------------------------------

    def write_began(self) -> None:
        with self._lock:
            self.writes_running += 1

    def generations(self) -> tuple[int, int]:
        """`generation` and `blocking`, read together (at a request's start)."""
        with self._lock:
            return self.generation, self.blocking

    def write_ended(self, starter: Starter | None = None) -> None:
        """The generation moves before the count drops, so no request between the two finds
        nothing running and an old generation. A write that started a batch (D453) opens it,
        or moves an open one's start back to before the write, and leaves `blocking` as is."""
        now = self.clock()
        with self._lock:
            self.generation += 1
            if starter is None:
                self.blocking += 1
            else:
                batch = self._batches.get(starter.workspace_id)
                if batch is not None and batch.active(now):
                    batch.start_version = min(batch.start_version, starter.version)
                    batch.opened_at = min(batch.opened_at, starter.began_at)
                    if batch.running == 0:
                        batch.waiting_until = max(batch.waiting_until or now, now + WAITING_GRACE)
                else:
                    self._batches[starter.workspace_id] = Batch(
                        starter.version, starter.began_at, waiting_until=now + WAITING_GRACE
                    )
            self.writes_running -= 1

    # --- Batches (the job hooks, jobs/tasks.py) ------------------------------------------

    def job_started(self, workspace_id: UUID, read_version: Callable[[], int | None]) -> None:
        """A job of the workspace starts: it joins the running (or closing) batch, or opens one
        at the data version read now (before the job's first write)."""
        now = self.clock()
        with self._lock:
            if self._join(workspace_id, now):
                return
        version = read_version()  # outside the lock: one short transaction
        if version is None:
            return
        with self._lock:
            if self._join(workspace_id, now):  # another job opened it meanwhile
                return
            self._batches[workspace_id] = Batch(version, now, running=1)

    def _join(self, workspace_id: UUID, now: datetime) -> bool:
        batch = self._batches.get(workspace_id)
        if batch is None or not batch.active(now):
            return False
        batch.running += 1
        batch.waiting_until = None
        batch.closing = False
        return True

    def job_ended(self, workspace_id: UUID, jobs_waiting: Callable[[], bool]) -> None:
        """A job of the workspace ended; when it was the batch's last running one, the batch
        stays open for WAITING_GRACE only if another job of the workspace waits in the queue.
        While the queue is read the batch is closing, so a job starting then joins it."""
        with self._lock:
            batch = self._batches.get(workspace_id)
            if batch is None or batch.running == 0:
                return
            batch.running -= 1
            if batch.running > 0:
                return
            batch.closing = True
        waiting = False
        try:
            waiting = jobs_waiting()
        except Exception as exc:  # noqa: BLE001 - the batch then simply closes
            logger.warning("queue not read", extra={"fields": {"exc_type": type(exc).__name__}})
        with self._lock:
            if self._batches.get(workspace_id) is not batch:
                return
            batch.closing = False
            if batch.running > 0:  # a job joined while the queue was read
                return
            if waiting:
                batch.waiting_until = self.clock() + WAITING_GRACE
            else:
                del self._batches[workspace_id]

    def batch(self, workspace_id: UUID) -> Batch | None:
        """The workspace's running batch, if any (a copy)."""
        now = self.clock()
        with self._lock:
            batch = self._batches.get(workspace_id)
            if batch is None:
                return None
            if not batch.active(now):
                del self._batches[workspace_id]
                return None
            return Batch(
                batch.start_version,
                batch.opened_at,
                batch.running,
                batch.waiting_until,
                batch.paused_s,
                batch.closing,
            )

    def pause_left(self, workspace_id: UUID, per_batch: float) -> float:
        """D454: how long the workspace's batch's jobs may still wait for people's requests,
        of `per_batch` in all (all of it without a batch)."""
        with self._lock:
            batch = self._batches.get(workspace_id)
            return per_batch if batch is None else max(0.0, per_batch - batch.paused_s)

    def paused(self, workspace_id: UUID, seconds: float) -> None:
        """D454: a job of the workspace's batch waited `seconds` for people's requests."""
        with self._lock:
            batch = self._batches.get(workspace_id)
            if batch is not None:
                batch.paused_s += seconds

    # --- Held answers ---------------------------------------------------------------------

    def offer(
        self,
        key: Any,
        entry: Any,
        *,
        before: Any,
        after: Any,
        computed_at: datetime,
        generations: tuple[int, int],
    ) -> bool:
        """Hold the answer computed under `key` (its `before` stamp) when the rules of the
        module docstring allow; True when held."""
        if entry.template not in STALE_ROUTES:
            return False
        if before.berlin_day != after.berlin_day or before.utc_day != after.utc_day:
            return False
        if entry.expired(self.clock()):
            return False
        size = entry.size
        generation, blocking = generations
        with self._lock:
            if generation != self.generation or self.writes_running:
                return False  # a person's write ran meanwhile: its data may be half in
            if size > self.max_bytes // 4:
                return False
            slot = slot_of(key)
            previous = self._held.get(slot)
            if previous is not None and (previous.version, previous.computed_at) > (
                before.version,
                computed_at,
            ):
                return False  # a newer answer is held already
            if previous is not None:
                self._bytes -= previous.entry.size
                del self._held[slot]
            self._held[slot] = Held(entry, before.version, computed_at, generation, blocking)
            self._bytes += size
            while self._bytes > self.max_bytes:
                _, dropped = self._held.popitem(last=False)
                self._bytes -= dropped.entry.size
        return True

    def serve(self, key: Any, template: str) -> Decision:
        """Whether a person's request for `key` (a miss of the store) is served a held answer:
        the rules 1 and 3–6 of the module docstring (rule 2's who-asks is the caller's)."""
        if template not in STALE_ROUTES:
            return Decision("route")
        now = self.clock()
        batch = self.batch(key.workspace_id)
        with self._lock:
            if self.writes_running:
                return Decision("write_running")
            if batch is None:
                return Decision("no_batch")
            held = self._held.get(slot_of(key))
            if held is None:
                return Decision("none_held")
            if held.version >= key.stamp.version:
                return Decision("not_older")
            if held.version < batch.start_version:
                return Decision("before_batch")
            if template in FIRST_VISIT_ROUTES:
                if held.blocking != self.blocking:
                    return Decision("person_wrote")
            elif held.generation != self.generation:
                return Decision("person_wrote")
            if held.entry.expired(now):
                return Decision("expired")
            if now - max(held.computed_at, batch.opened_at) > STALE_FOR:
                return Decision("too_old")
            self._held.move_to_end(slot_of(key))
            return Decision("served", held)

    def clear(self) -> None:
        with self._lock:
            self._held.clear()
            self._bytes = 0

    @property
    def held_bytes(self) -> int:
        return self._bytes

    def __len__(self) -> int:
        return len(self._held)
