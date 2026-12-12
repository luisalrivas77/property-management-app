"""The wallet sync jobs (docs/phases/phase-7.md D182 (1)).

`sync_wallets` runs daily at 06:30 UTC, beside the bank schedule (neither depends on the
other; 06:45 until 23 Nov 2026): every active address of every provisioned workspace, the one
synced longest ago first, each in its own run with its own `wallet_sync` row
(services.chain.sync). The request budget of each source kind is shared by the whole run, so
a long history continues the next day (`wallet.sync_deferred`). It starts the morning chain
(jobs.morning): when it ends, the price fetch is queued, or first the one retry below.

The one retry (23 Nov 2026): an address whose morning run ended `failed` with
`wallet.source_failed` (a provider that did not answer, often only for a moment) is read
once more about ten minutes later by `sync_wallets_retry` (run_retry_wallets), with a fresh
request budget; that job queues the price fetch and never another retry. „Jetzt abrufen“
(`sync_wallet`) retries nothing.

`sync_wallet` is „Jetzt abrufen“ on a wallet's page: the addresses of one wallet, queued by
POST /wallets/{id}/sync in the caller's transaction.

All of them (and the follow-up below) take one lock, so two runs never read the same address at
once (a second writer of the same movement hash would fail its row). The retry job waits at a
lower priority, so while it waits its ten minutes it never holds back a press of „Jetzt
abrufen“ (Procrastinate holds a job back behind a waiting job of the same lock only at an
equal or higher priority, whether or not its scheduled time has come).
Otherwise no retry: a failed address is read again the next day from the same cursor.
Logged per address by services.chain.sync (chain, outcome, counts, exception class), never an
address, cursor, hash, URL or key; one line per run here.

After a workspace's addresses ran, its coin transfers are relinked once
(services.chain.transfers.relink_after_sync, phase 7 step 5, D184): in its own transaction,
so the linker never fails a sync, a failure logged by its class name only.

The follow-up (phase 10 §7.53, D656): after an exchange import's command and after every wallet
sync's relink (the morning run, its retry, „Jetzt abrufen“, „Jetzt aktualisieren“ and the
follow-up itself), an open withdrawal (open_withdrawals: an exchange's coin withdrawal,
proposed, not superseded, without a live transfer link, under 6 hours old) queues
`sync_wallets_follow` 30 minutes later, once per workspace (a follow-up already waiting is not
queued again; a lookup, not Procrastinate's queueing_lock, enqueue_follow says why). It reads
every active address of the workspace as „Jetzt abrufen“ does, with its own request budget,
then relinks and asks again, so it repeats while a withdrawal stays open, at most 12 times.
It waits below the retry's priority, so it holds back neither „Jetzt abrufen“ nor the
morning's retry. One log line per run (addresses read, open withdrawals left, queued again or
not), never an address or a hash.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from uuid import UUID

import procrastinate
from sqlalchemy import Connection, Engine, exists, func, select, text

from hausbuch.auth.lookup import provisioned_workspace_ids
from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import asset as asset_table
from hausbuch.db.tables import asset_movement as movement_table
from hausbuch.db.tables import transfer_link as link_table
from hausbuch.rules.errors import WALLET_SOURCE_FAILED
from hausbuch.schemas.chain import WalletSyncStatus
from hausbuch.schemas.enums import AccountKind, ActorType
from hausbuch.schemas.household import AssetKind, MovementKind, MovementStatus
from hausbuch.services.chain.sync import SyncOutcome, sync_wallets
from hausbuch.services.chain.transfers import relink_after_sync
from hausbuch.services.context import Actor

from .document_read import JobDeps

SYNC_WALLETS_TASK = "sync_wallets"
SYNC_WALLETS_CRON = "30 6 * * *"  # D182 (1): 06:30, the worker's clock (UTC in the container)
SYNC_WALLET_TASK = "sync_wallet"
SYNC_WALLETS_RETRY_TASK = "sync_wallets_retry"
RETRY_DELAY_S = 600  # the one retry, about ten minutes after the morning run
RETRY_PRIORITY = -1  # below „Jetzt abrufen“ (0): a waiting retry never holds it back
SYNC_WALLETS_LOCK = "wallets:sync"
# Phase 10 §7.53, D656: the follow-up while an exchange withdrawal waits on its wallet
SYNC_WALLETS_FOLLOW_TASK = "sync_wallets_follow"
FOLLOW_DELAY_S = 1800  # read again 30 minutes later
FOLLOW_WINDOW = timedelta(hours=6)  # a withdrawal older than this is no longer followed
# Review of D656: a withdrawal dated later than this after now (a file read with a wrong zone or
# year) is not followed, so the 30-minute repeats stay bounded by FOLLOW_WINDOW.
FOLLOW_AHEAD = timedelta(hours=1)
# Below the retry too: Procrastinate holds a job back behind any waiting job of its lock at an
# equal or higher priority, scheduled or not, so a follow-up waiting its 30 minutes at -1
# would hold back the morning's retry (and the price fetch it queues).
FOLLOW_PRIORITY = -2
SYSTEM_ACTOR = Actor(ActorType.SYSTEM, SYNC_WALLETS_TASK)

logger = logging.getLogger("hausbuch.jobs.sync_wallets")

# Never opened: defer() with `connection=` uses the given connection (jobs.enqueue's pattern).
_DEFER_APP = procrastinate.App(connector=procrastinate.SyncPsycopgConnector())


@dataclass
class WalletRunResult:
    addresses: int = 0
    failed_workspaces: int = 0
    statuses: dict[str, int] = field(default_factory=dict)
    movements_new: int = 0
    deferred: int = 0
    # (workspace, address) whose run failed with wallet.source_failed: the one retry's list
    retry: list[tuple[UUID, UUID]] = field(default_factory=list)


def _retry_targets(workspace_id: UUID, outcomes: list[SyncOutcome]) -> list[tuple[UUID, UUID]]:
    return [
        (workspace_id, o.address_id)
        for o in outcomes
        if o.status is WalletSyncStatus.FAILED and o.error_code == WALLET_SOURCE_FAILED
    ]


def _count(result: WalletRunResult, outcomes: list[SyncOutcome]) -> None:
    for o in outcomes:
        result.addresses += 1
        key = o.error_code or (o.status.value if o.status else "none")
        result.statuses[key] = result.statuses.get(key, 0) + 1
        result.movements_new += o.movements_new
        result.deferred += int(o.deferred)


def _log(result: WalletRunResult, task: str, **extra: object) -> None:
    fields = {
        "event": task,
        "addresses": result.addresses,
        "failed_workspaces": result.failed_workspaces,
        "statuses": result.statuses,
        "movements_new": result.movements_new,
        "deferred": result.deferred,
        **extra,
    }
    level = logging.WARNING if result.failed_workspaces else logging.INFO
    logger.log(level, "wallet sync run", extra={"fields": fields})


def run_sync_wallets(deps: JobDeps, *, workspace_ids=None) -> WalletRunResult:
    """The daily run. Never raises for one workspace's failure (logged by class name)."""
    result = WalletRunResult()
    budgets: dict = {}  # one per source kind, for the whole run (D182 (1))
    ids = provisioned_workspace_ids(deps.engine) if workspace_ids is None else workspace_ids
    for ws in sorted(set(ids)):
        try:
            outcomes = sync_wallets(
                deps.engine,
                ws,
                settings=deps.settings,
                store=deps.blob_store,
                actor=SYSTEM_ACTOR,
                clock=deps.clock,
                budgets=budgets,
            )
        except Exception as exc:  # noqa: BLE001 - class name only: a message can quote data
            result.failed_workspaces += 1
            fields = {"event": "wallet_sync_workspace_failed", "exc_type": type(exc).__name__}
            logger.error("a workspace's wallets were not read", extra={"fields": fields})
            continue
        _count(result, outcomes)
        result.retry.extend(_retry_targets(ws, outcomes))
        relink_after_sync(deps.engine, ws, actor=SYSTEM_ACTOR, clock=deps.clock)
        follow_after_sync(deps.engine, ws, deps.clock())
    _log(result, SYNC_WALLETS_TASK)
    return result


def run_retry_wallets(deps: JobDeps, targets: list[tuple[UUID, UUID]]) -> WalletRunResult:
    """The morning run's one retry: each listed address that is still active is read once
    more (services.chain.sync.sync_wallets with address_ids, so the addresses of one account
    and chain still run one after another), with a fresh request budget per source kind for
    this run. Never raises for one workspace's failure; `retry` stays empty, since nothing
    is ever retried twice."""
    result = WalletRunResult()
    budgets: dict = {}
    by_workspace: dict[UUID, list[UUID]] = {}
    for ws, address_id in targets:
        by_workspace.setdefault(ws, []).append(address_id)
    for ws in sorted(by_workspace):
        try:
            outcomes = sync_wallets(
                deps.engine,
                ws,
                settings=deps.settings,
                store=deps.blob_store,
                actor=SYSTEM_ACTOR,
                clock=deps.clock,
                budgets=budgets,
                address_ids=by_workspace[ws],
            )
        except Exception as exc:  # noqa: BLE001 - class name only: a message can quote data
            result.failed_workspaces += 1
            fields = {"event": "wallet_sync_workspace_failed", "exc_type": type(exc).__name__}
            logger.error("a workspace's wallets were not read", extra={"fields": fields})
            continue
        _count(result, outcomes)
        relink_after_sync(deps.engine, ws, actor=SYSTEM_ACTOR, clock=deps.clock)
        follow_after_sync(deps.engine, ws, deps.clock())
    _log(result, SYNC_WALLETS_RETRY_TASK)
    return result


def encode_targets(targets: list[tuple[UUID, UUID]]) -> list[str]:
    """The retry job's argument: "<workspace>:<address>", ids only."""
    return [f"{ws}:{address_id}" for ws, address_id in targets]


def decode_targets(values: list[str]) -> list[tuple[UUID, UUID]]:
    pairs = [value.split(":", 1) for value in values]
    return [(UUID(ws), UUID(address_id)) for ws, address_id in pairs]


def run_sync_wallet(deps: JobDeps, *, workspace_id: UUID, account_id: UUID) -> WalletRunResult:
    """„Jetzt abrufen“: one wallet's addresses."""
    result = WalletRunResult()
    _count(
        result,
        sync_wallets(
            deps.engine,
            workspace_id,
            settings=deps.settings,
            store=deps.blob_store,
            actor=SYSTEM_ACTOR,
            clock=deps.clock,
            account_id=account_id,
        ),
    )
    relink_after_sync(deps.engine, workspace_id, actor=SYSTEM_ACTOR, clock=deps.clock)
    follow_after_sync(deps.engine, workspace_id, deps.clock())
    _log(result, SYNC_WALLET_TASK)
    return result


def enqueue_sync_wallet(
    conn: Connection, *, workspace_id: UUID, account_id: UUID, once: bool = False
) -> bool:
    """Queue `sync_wallet` for one wallet, in the caller's transaction. Whether it queued.

    once (the deposit lookups of D181 (c) amended 16 Nov 2026, queued by every exchange
    import, answer and relink): not when a `sync_wallet` of the same wallet already waits to
    run, since that run reads the chain when it starts and covers this cause too. The lookup
    is jobs.enqueue's (enqueue_rematch_waiting): a plain SELECT holding the waiting job FOR
    KEY SHARE until the caller commits, so the worker cannot start it in between, and never
    Procrastinate's queueing_lock, whose unique index would raise inside the caller's
    transaction. Two commands racing past the lookup queue two runs; that is harmless (one
    lock, the second finds nothing new). „Jetzt abrufen“ and the daily run do not pass it."""
    if once:
        waiting = conn.execute(
            text(
                "SELECT 1 FROM procrastinate_jobs WHERE task_name = :task AND status = 'todo'"
                " AND args->>'workspace_id' = :ws AND args->>'account_id' = :account"
                " LIMIT 1 FOR KEY SHARE"
            ),
            {"task": SYNC_WALLET_TASK, "ws": str(workspace_id), "account": str(account_id)},
        ).first()
        if waiting is not None:
            return False
    _defer(conn, SYNC_WALLET_TASK, workspace_id=str(workspace_id), account_id=str(account_id))
    return True


def _defer(conn: Connection, task: str, *, options: dict | None = None, **kwargs: str) -> None:
    """One wallet job deferred under the wallets' lock, in the caller's transaction (the one
    driver-connection site of this module, tests/db/test_shared_reads.py)."""
    _DEFER_APP.configure_task(
        task,
        allow_unknown=True,
        lock=SYNC_WALLETS_LOCK,
        connection=conn.connection.driver_connection,
        **(options or {}),
    ).defer(**kwargs)


# --- The follow-up while a withdrawal waits on its wallet (phase 10 §7.53, D656) ------------


@dataclass(frozen=True)
class Follow:
    """What enqueue_follow found: the open withdrawals, and whether it queued a follow-up."""

    open: int
    queued: bool


def open_withdrawals(conn: Connection, now: datetime) -> int:
    """The workspace's open withdrawals (row-level security scopes it): an exchange account's
    coin `internal_transfer_out`, proposed, not superseded, with no live transfer link,
    occurred within FOLLOW_WINDOW before `now` and at most FOLLOW_AHEAD after it. Coins
    only, a safeguard: an exchange's EUR payout is an `internal_transfer_out` too and waits
    on the bank statement, never on a wallet read (code confirms it at import, D166, so
    `proposed` already leaves it out)."""
    m, acc, a, t = movement_table.c, account_table.c, asset_table.c, link_table.c
    linked = exists().where(t.out_movement_id == m.id, t.superseded_by.is_(None))
    return conn.execute(
        select(func.count())
        .select_from(
            movement_table.join(account_table, acc.id == m.account_id).join(
                asset_table, a.id == m.asset_id
            )
        )
        .where(
            acc.kind == AccountKind.EXCHANGE.value,
            a.kind == AssetKind.CRYPTO.value,
            m.kind == MovementKind.INTERNAL_TRANSFER_OUT.value,
            m.status == MovementStatus.PROPOSED.value,
            m.superseded_by.is_(None),
            m.occurred_at > now - FOLLOW_WINDOW,
            m.occurred_at <= now + FOLLOW_AHEAD,
            ~linked,
        )
    ).scalar_one()


def enqueue_follow(conn: Connection, workspace_id: UUID, now: datetime) -> Follow:
    """Queue `sync_wallets_follow` FOLLOW_DELAY_S from now when a withdrawal is open, in the
    caller's transaction; once per workspace: not when a follow-up of the workspace already
    waits (`todo`), since that run reads the wallets when it starts. The running follow-up is
    `doing`, so it queues its successor.

    The once-only is enqueue_sync_wallet's lookup (a plain SELECT holding the waiting job FOR
    KEY SHARE until the caller commits), not Procrastinate's queueing_lock: the worker's
    stalled-job sweep (jobs.worker) puts a dead worker's `doing` job back to `todo`, and with
    a successor already waiting under the same queueing lock that retry violates its unique
    index, so the dead follow-up would stay `doing` and hold the wallets' lock (and the sweep)
    for good (jobs.enqueue's docstring names the same case). Two commands racing past the
    lookup queue two; that is harmless and converges: the second finds the first waiting."""
    count = open_withdrawals(conn, now)
    if not count:
        return Follow(0, False)
    waiting = conn.execute(
        text(
            "SELECT 1 FROM procrastinate_jobs WHERE task_name = :task AND status = 'todo'"
            " AND args->>'workspace_id' = :ws LIMIT 1 FOR KEY SHARE"
        ),
        {"task": SYNC_WALLETS_FOLLOW_TASK, "ws": str(workspace_id)},
    ).first()
    if waiting is not None:
        return Follow(count, False)  # a follow-up already waits: it reads the wallets then
    _defer(
        conn,
        SYNC_WALLETS_FOLLOW_TASK,
        options={"priority": FOLLOW_PRIORITY, "schedule_in": {"seconds": FOLLOW_DELAY_S}},
        workspace_id=str(workspace_id),
    )
    return Follow(count, True)


def follow_after_sync(engine: Engine, workspace_id: UUID, now: datetime) -> Follow | None:
    """After a wallet sync's relink: enqueue_follow in its own short transaction, so it never
    fails the sync; a failure is logged by its class name only (None)."""
    try:
        with workspace_transaction(engine, workspace_id) as conn:
            return enqueue_follow(conn, workspace_id, now)
    except Exception as exc:  # noqa: BLE001 - class name only: a message can quote data
        fields = {"event": "wallet_follow_failed", "exc_type": type(exc).__name__}
        logger.error("the wallet follow-up was not queued", extra={"fields": fields})
        return None


def run_sync_wallets_follow(deps: JobDeps, *, workspace_id: UUID) -> WalletRunResult:
    """The follow-up: every active address of the workspace read the way „Jetzt abrufen“
    reads one wallet's (services.chain.sync.sync_wallets: oldest first, the addresses of one
    account and chain one after another), with a fresh request budget per source kind for
    this run; then the relink (the tiny-entry booking in it) and enqueue_follow again. A
    failed read is logged by its class name and still relinks and asks again."""
    result = WalletRunResult()
    try:
        outcomes = sync_wallets(
            deps.engine,
            workspace_id,
            settings=deps.settings,
            store=deps.blob_store,
            actor=SYSTEM_ACTOR,
            clock=deps.clock,
            budgets={},
        )
    except Exception as exc:  # noqa: BLE001 - class name only: a message can quote data
        result.failed_workspaces += 1
        fields = {"event": "wallet_sync_workspace_failed", "exc_type": type(exc).__name__}
        logger.error("a workspace's wallets were not read", extra={"fields": fields})
    else:
        _count(result, outcomes)
    relink_after_sync(deps.engine, workspace_id, actor=SYSTEM_ACTOR, clock=deps.clock)
    follow = follow_after_sync(deps.engine, workspace_id, deps.clock())
    _log(
        result,
        SYNC_WALLETS_FOLLOW_TASK,
        open_withdrawals=None if follow is None else follow.open,
        queued_again=bool(follow and follow.queued),
    )
    return result
