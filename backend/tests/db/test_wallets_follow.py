"""The wallets read again while an exchange withdrawal waits on its wallet (phase 10 §7.53,
D656): an exchange import, or any wallet sync's relink, that finds a coin withdrawal without
a transfer link and under 6 hours old queues `sync_wallets_follow` 30 minutes later, once per
workspace; the follow-up reads every active address with one request budget, relinks and asks
again. Invented files only (tests/fixtures/phase6/bison_csv.yaml)."""

import hashlib
import logging
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from db.test_exchange_export_not_read import BISON_TEXT
from db.test_jobs_refresh_crypto import _deps
from db.test_services_exchange_import import _exchange
from sqlalchemy import insert, select, text

from hausbuch.db.tables import asset_movement as movement_table
from hausbuch.db.tables import movement_import as import_table
from hausbuch.db.tables import transfer_link as link_table
from hausbuch.db.tables import wallet_address as address_table
from hausbuch.jobs import sync_wallets as job
from hausbuch.jobs.refresh_crypto import REFRESH_CRYPTO_TASK
from hausbuch.schemas.chain import Chain, WalletSyncStatus
from hausbuch.services.chain import sync as chain_sync
from hausbuch.services.chain.sync import SyncOutcome
from hausbuch.services.exchange import imports

pytestmark = pytest.mark.db

WITHDRAWN_AT = datetime(2026, 3, 20, 18, 42, 7, tzinfo=UTC)  # the fixture's BTC Withdraw
HEADER = BISON_TEXT.splitlines()[0]
EUR_PAYOUT = "\n".join(
    [
        HEADER,
        "0d4b7e21-9c3a-4f85-a6e0-5b1c8d2f7a46; Deposit; Eur; ; 500.00; ; ; 0.0000000000;"
        " 2026-03-01 09:00:12",
        "9a1c2b3d-4e5f-4061-8a7b-9c0d1e2f3a4b; Withdraw; Eur; ; 250.00; ; ; 0.0000000000;"
        " 2026-03-20 18:42:07",
    ]
)


@pytest.fixture(autouse=True)
def _no_jobs_left(app_engine):
    yield
    with app_engine.begin() as conn:
        conn.execute(
            text("DELETE FROM procrastinate_jobs WHERE task_name = ANY(:t)"),
            {"t": [job.SYNC_WALLETS_FOLLOW_TASK, REFRESH_CRYPTO_TASK, job.SYNC_WALLET_TASK]},
        )


def _import(run, blob_store, ws, account_id, data: str, now: datetime):
    return run(
        ws,
        imports.import_export,
        blob_store,
        account_id,
        data.encode(),
        media_type="text/csv",
        original_filename="export.csv",
        now=now,
    )


def _follow_jobs(app_engine, ws) -> list:
    with app_engine.begin() as conn:
        return conn.execute(
            text(
                "SELECT lock, queueing_lock, priority, scheduled_at FROM procrastinate_jobs"
                " WHERE task_name = :t AND status = 'todo' AND args->>'workspace_id' = :w"
            ),
            {"t": job.SYNC_WALLETS_FOLLOW_TASK, "w": str(ws)},
        ).all()


def _clear_follow(app_engine) -> None:
    """No follow-up waits any more. The import's refresh_crypto (an address never read) goes
    too, so it holds back no job of the wallets' lock."""
    with app_engine.begin() as conn:
        conn.execute(
            text("DELETE FROM procrastinate_jobs WHERE task_name = ANY(:t)"),
            {"t": [job.SYNC_WALLETS_FOLLOW_TASK, REFRESH_CRYPTO_TASK]},
        )


def _start_follow(app_engine) -> None:
    """The waiting follow-up starts, as the worker starts it (`doing`): the direct call below
    stands for that run, which queues its successor beside itself. The run before has ended
    (one `doing` job per lock)."""
    with app_engine.begin() as conn:
        conn.execute(
            text("DELETE FROM procrastinate_jobs WHERE task_name = :f AND status = 'doing'"),
            {"f": job.SYNC_WALLETS_FOLLOW_TASK},
        )
        conn.execute(
            text(
                "UPDATE procrastinate_jobs SET status = 'doing'"
                " WHERE task_name = :f AND status = 'todo'"
            ),
            {"f": job.SYNC_WALLETS_FOLLOW_TASK},
        )
        conn.execute(
            text("DELETE FROM procrastinate_jobs WHERE task_name = :r"),
            {"r": REFRESH_CRYPTO_TASK},
        )


def _withdrawal_id(read, ws) -> uuid.UUID:
    m = movement_table.c
    return read(
        ws,
        lambda conn: conn.execute(
            select(m.id).where(m.kind == "internal_transfer_out", m.superseded_by.is_(None))
        ).scalar_one(),
    )


def _wallet(run, ws, label: str) -> tuple[uuid.UUID, uuid.UUID]:
    wallet = _exchange(run, ws, provider=label, kind="wallet", label=label)

    def write(ctx):
        seed = uuid.uuid4().bytes
        return ctx.conn.execute(
            insert(address_table)
            .values(
                workspace_id=ctx.workspace_id,
                account_id=wallet.id,
                chain="solana",
                address="So1" + hashlib.sha256(seed).hexdigest()[:40].replace("0", "z"),
                address_masked="So1x…xxxx",
                address_hmac=hashlib.sha256(seed).digest(),
                active=True,
            )
            .returning(address_table.c.id)
        ).scalar_one()

    return wallet.id, run(ws, write)


def _link(run, ws, out_id: uuid.UUID, wallet_id: uuid.UUID) -> None:
    """The withdrawal's arrival on the wallet, linked (as the relink would after a read)."""

    def write(ctx):
        m = movement_table.c
        out = ctx.conn.execute(select(movement_table).where(m.id == out_id)).one()
        in_id = ctx.conn.execute(
            insert(movement_table)
            .values(
                workspace_id=ctx.workspace_id,
                account_id=wallet_id,
                asset_id=out.asset_id,
                kind="internal_transfer_in",
                quantity=abs(out.quantity),
                occurred_at=out.occurred_at + timedelta(minutes=40),
                source="user",  # a chain row needs its group and address; the link is the point
                status="confirmed",
                created_at=ctx.now,
            )
            .returning(m.id)
        ).scalar_one()
        ctx.conn.execute(
            insert(link_table).values(
                workspace_id=ctx.workspace_id,
                kind="chain",
                out_movement_id=out_id,
                in_movement_id=in_id,
                matched_by="user",
            )
        )

    run(ws, write)


def test_an_import_with_an_open_withdrawal_queues_one_follow_up_half_an_hour_later(
    run, read, app_engine, blob_store, fresh_workspaces
):
    ws, other = fresh_workspaces
    account = _exchange(run, ws)
    before = datetime.now(UTC)
    _import(run, blob_store, ws, account.id, BISON_TEXT, WITHDRAWN_AT + timedelta(minutes=10))
    [queued] = _follow_jobs(app_engine, ws)
    assert queued.lock == job.SYNC_WALLETS_LOCK
    assert queued.queueing_lock is None  # enqueue_follow says why
    assert queued.priority == job.FOLLOW_PRIORITY < job.RETRY_PRIORITY < 0
    delay = (queued.scheduled_at - before).total_seconds()
    assert job.FOLLOW_DELAY_S - 5 < delay < job.FOLLOW_DELAY_S + 60
    assert _follow_jobs(app_engine, other) == []

    # A longer export while that follow-up waits: no second one, and the import still stands.
    _import(
        run, blob_store, ws, account.id, BISON_TEXT + "\n", WITHDRAWN_AT + timedelta(minutes=20)
    )
    assert len(_follow_jobs(app_engine, ws)) == 1
    imported = read(
        ws,
        lambda conn: conn.execute(
            select(import_table.c.id).where(import_table.c.account_id == account.id)
        ).all(),
    )
    assert len(imported) == 2


@pytest.mark.parametrize(
    ("data", "after"),
    [
        (BISON_TEXT, timedelta(hours=6, minutes=1)),  # the withdrawal is over 6 hours old
        # an EUR payout waits on the bank, not a wallet (confirmed by code, D166, and no coin)
        (EUR_PAYOUT, timedelta(minutes=10)),
        # dated over an hour after the clock (a wrong zone or year): never followed
        (BISON_TEXT, -timedelta(hours=1, minutes=1)),
    ],
    ids=["older_than_6h", "eur_payout", "dated_ahead"],
)
def test_nothing_is_queued(data, after, run, app_engine, blob_store, fresh_workspaces):
    ws, _ = fresh_workspaces
    account = _exchange(run, ws)
    _import(run, blob_store, ws, account.id, data, WITHDRAWN_AT + after)
    assert _follow_jobs(app_engine, ws) == []


def test_the_follow_up_reads_every_wallet_and_stops_once_the_withdrawal_is_linked(
    run, read, app_engine, blob_store, fresh_workspaces, monkeypatch, caplog
):
    ws, _ = fresh_workspaces
    account = _exchange(run, ws)
    tangem, first = _wallet(run, ws, "Tangem")
    _, second = _wallet(run, ws, "Ledger")
    _import(run, blob_store, ws, account.id, BISON_TEXT, WITHDRAWN_AT + timedelta(minutes=10))
    _start_follow(app_engine)

    calls: list[tuple[uuid.UUID, int]] = []

    def fake_source(engine, workspace_id, address_id, *, budgets, **kwargs):
        calls.append((address_id, id(budgets)))
        return SyncOutcome(address_id, Chain.SOLANA, uuid.uuid4(), WalletSyncStatus.SUCCEEDED)

    monkeypatch.setattr(chain_sync, "sync_address", fake_source)
    deps = _deps(app_engine, blob_store)
    deps = replace(deps, clock=lambda: WITHDRAWN_AT + timedelta(minutes=40))

    with caplog.at_level(logging.INFO, logger="hausbuch.jobs.sync_wallets"):
        result = job.run_sync_wallets_follow(deps, workspace_id=ws)
    assert result.addresses == 2
    assert {a for a, _ in calls} == {first, second}
    assert len({b for _, b in calls}) == 1  # one request budget for the run
    assert len(_follow_jobs(app_engine, ws)) == 1  # still open: queued beside the running one
    [line] = [
        r
        for r in caplog.records
        if getattr(r, "fields", {}).get("event") == job.SYNC_WALLETS_FOLLOW_TASK
    ]
    assert line.fields["open_withdrawals"] == 1 and line.fields["queued_again"] is True
    assert "So1" not in caplog.text

    # The arrival read and linked: the next run queues nothing more.
    _start_follow(app_engine)
    _link(run, ws, _withdrawal_id(read, ws), tangem)
    caplog.clear()
    deps = replace(deps, clock=lambda: WITHDRAWN_AT + timedelta(minutes=70))
    with caplog.at_level(logging.INFO, logger="hausbuch.jobs.sync_wallets"):
        job.run_sync_wallets_follow(deps, workspace_id=ws)
    assert _follow_jobs(app_engine, ws) == []
    [line] = [
        r
        for r in caplog.records
        if getattr(r, "fields", {}).get("event") == job.SYNC_WALLETS_FOLLOW_TASK
    ]
    assert line.fields["open_withdrawals"] == 0 and line.fields["queued_again"] is False


def test_jetzt_abrufen_also_asks_and_a_waiting_follow_up_never_holds_it_back(
    run, app_engine, blob_store, fresh_workspaces, monkeypatch
):
    ws, _ = fresh_workspaces
    account = _exchange(run, ws)
    wallet, _ = _wallet(run, ws, "Tangem")
    _import(run, blob_store, ws, account.id, BISON_TEXT, WITHDRAWN_AT + timedelta(minutes=10))
    _clear_follow(app_engine)

    monkeypatch.setattr(
        chain_sync,
        "sync_address",
        lambda *a, **k: SyncOutcome(a[2], Chain.SOLANA, None, WalletSyncStatus.SUCCEEDED),
    )
    deps = _deps(app_engine, blob_store)
    deps = replace(deps, clock=lambda: WITHDRAWN_AT + timedelta(minutes=50))
    job.run_sync_wallet(deps, workspace_id=ws, account_id=wallet)
    assert len(_follow_jobs(app_engine, ws)) == 1  # „Jetzt abrufen“'s relink asked too

    # A press of „Jetzt abrufen“ while the follow-up waits is fetched first: Procrastinate holds
    # a job back only behind a waiting job of its lock at an equal or higher priority.
    # Both moved to a queue of their own, so no other test's job is fetched instead (the lock
    # rule does not look at queues); the follow-up made due, so it would block if it could.
    with app_engine.begin() as conn:
        job.enqueue_sync_wallet(conn, workspace_id=ws, account_id=wallet)
        conn.execute(
            text(
                "UPDATE procrastinate_jobs SET queue_name = 'follow_test',"
                " scheduled_at = CASE WHEN task_name = :f THEN now() - interval '1 second'"
                " ELSE scheduled_at END"
                " WHERE task_name IN (:f, :s) AND args->>'workspace_id' = :w"
            ),
            {"f": job.SYNC_WALLETS_FOLLOW_TASK, "s": job.SYNC_WALLET_TASK, "w": str(ws)},
        )
    with app_engine.connect() as conn:
        fetched = conn.execute(
            text("SELECT task_name FROM procrastinate_fetch_job_v2(ARRAY['follow_test'], NULL)")
        ).scalar_one()
        conn.rollback()
    assert fetched == job.SYNC_WALLET_TASK
