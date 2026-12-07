"""An exchange import that adds a coin withdrawal newer than the last reading of an active own
wallet address queues the refresh_crypto job „Jetzt aktualisieren“ queues (phase 6 §19 (c),
D435), so the arrivals link the same evening; nothing is queued when the wallets were read after
it, when the address is inactive, or when the import adds no coin withdrawal. Invented files
only (tests/fixtures/phase6/bison_csv.yaml)."""

import hashlib
import uuid
from datetime import UTC, datetime

import pytest
from db.test_exchange_export_not_read import BISON_TEXT
from db.test_services_exchange_import import _exchange, _upload
from sqlalchemy import insert, text

from hausbuch.db.tables import wallet_address as address_table
from hausbuch.db.tables import wallet_sync as sync_table
from hausbuch.jobs.refresh_crypto import REFRESH_CRYPTO_TASK

pytestmark = pytest.mark.db

WITHDRAWN_AT = datetime(2026, 3, 20, 18, 42, 7, tzinfo=UTC)  # the fixture's Withdraw
NO_WITHDRAWAL = "\n".join(line for line in BISON_TEXT.splitlines() if "Withdraw" not in line)


@pytest.fixture(autouse=True)
def _no_jobs_left(app_engine):
    yield
    with app_engine.begin() as conn:
        conn.execute(
            text("DELETE FROM procrastinate_jobs WHERE task_name = :t"), {"t": REFRESH_CRYPTO_TASK}
        )


def _wallet_address(run, ws, *, active=True, read_at: datetime | None = None) -> uuid.UUID:
    wallet = _exchange(run, ws, provider="Tangem", kind="wallet", label="Tangem")

    def write(ctx):
        seed = uuid.uuid4().bytes
        address_id = ctx.conn.execute(
            insert(address_table)
            .values(
                workspace_id=ctx.workspace_id,
                account_id=wallet.id,
                chain="solana",
                address="So1" + hashlib.sha256(seed).hexdigest()[:40].replace("0", "z"),
                address_masked="So1x…xxxx",
                address_hmac=hashlib.sha256(seed).digest(),
                active=active,
            )
            .returning(address_table.c.id)
        ).scalar_one()
        if read_at is not None:
            ctx.conn.execute(
                insert(sync_table).values(
                    workspace_id=ctx.workspace_id,
                    account_id=wallet.id,
                    address_id=address_id,
                    started_at=read_at,
                    finished_at=read_at,
                    status="succeeded",
                    source_host="rpc.example.org",
                )
            )
        return address_id

    return run(ws, write)


def _queued(app_engine, ws) -> int:
    with app_engine.begin() as conn:
        return conn.execute(
            text(
                "SELECT count(*) FROM procrastinate_jobs WHERE task_name = :t"
                " AND args->>'workspace_id' = :w"
            ),
            {"t": REFRESH_CRYPTO_TASK, "w": str(ws)},
        ).scalar_one()


def test_a_new_withdrawal_after_the_last_reading_queues_one_refresh(
    run, app_engine, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    _wallet_address(run, ws, read_at=datetime(2026, 3, 20, 6, 30, tzinfo=UTC))
    account = _exchange(run, ws)
    _upload(run, blob_store, ws, account.id, BISON_TEXT.encode())
    assert _queued(app_engine, ws) == 1
    # A longer export uploaded while that run waits: no second job (one at a time).
    _upload(run, blob_store, ws, account.id, (BISON_TEXT + "\n").encode(), n=1)
    assert _queued(app_engine, ws) == 1


def test_an_address_never_read_counts_as_older(run, app_engine, blob_store, fresh_workspaces):
    ws, _ = fresh_workspaces
    _wallet_address(run, ws)
    account = _exchange(run, ws)
    _upload(run, blob_store, ws, account.id, BISON_TEXT.encode())
    assert _queued(app_engine, ws) == 1


@pytest.mark.parametrize(
    ("active", "read_at", "export"),
    [
        (True, datetime(2026, 3, 21, 6, 30, tzinfo=UTC), BISON_TEXT),  # read after it
        (False, None, BISON_TEXT),  # the only address is switched off
        (True, None, NO_WITHDRAWAL),  # no coin withdrawal in the import
    ],
    ids=["read_after", "inactive", "no_withdrawal"],
)
def test_nothing_is_queued(active, read_at, export, run, app_engine, blob_store, fresh_workspaces):
    ws, _ = fresh_workspaces
    _wallet_address(run, ws, active=active, read_at=read_at)
    account = _exchange(run, ws)
    _upload(run, blob_store, ws, account.id, export.encode())
    assert _queued(app_engine, ws) == 0
    assert read_at is None or read_at > WITHDRAWN_AT
