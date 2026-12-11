"""GET /bank-connections (phase 10 §7.40, D557): every connection of the workspace grouped by
bank in one read, with the latest run's state and a refusal's reason; isolation between
workspaces. The runs and events are written directly (the FinTS run itself is covered in
tests/db/test_jobs_bank_sync.py). Synthetic values only."""

import time
from datetime import UTC, datetime

import pytest
from api_support import create, ok
from db.db_support import _admin

pytestmark = pytest.mark.db

FINTS_URL = "https://fints.example.org/fints"


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone(UTC)


def _iban(number: int) -> str:
    """A German IBAN with valid check digits for a made-up account number."""
    bban = f"10000000{number:010d}"
    check = 98 - int(bban + "131400") % 97  # DE = 1314, check digits 00
    return f"DE{check:02d}{bban}"


def _account(client, label: str, number: int, bank: str = "Musterbank") -> dict:
    iban = _iban(number)
    return create(
        client,
        "/api/accounts",
        {
            "label": label,
            "bank": bank,
            "iban": iban,
            "opening_balance": "0.00",
            "opening_balance_on": "2026-03-31",
        },
    )


def _connect(client, account: dict, bank_code: str) -> dict:
    return create(
        client,
        f"/api/accounts/{account['id']}/bank-connection",
        {
            "account_id": account["id"],
            "bank_code": bank_code,
            "fints_url": FINTS_URL,
            "login_name": "loginname-xyz",
        },
    )


def _run(
    dbname,
    account: dict,
    connection: dict,
    status: str,
    finished: str | None,
    error: str | None = None,
) -> str:
    with _admin(dbname) as conn:
        ws = conn.execute(
            "SELECT workspace_id FROM account WHERE id = %s", (account["id"],)
        ).fetchone()[0]
        (sync_id,) = conn.execute(
            "INSERT INTO bank_sync (workspace_id, account_id, connection_id, trigger, status,"
            " error_code, started_at, finished_at) VALUES (%s, %s, %s, 'scheduled', %s, %s,"
            " %s::timestamptz, %s::timestamptz) RETURNING id",
            (ws, account["id"], connection["id"], status, error, finished, finished),
        ).fetchone()
        if status in ("done", "nothing_new"):  # a successful run stamps its connection
            conn.execute(
                "UPDATE bank_connection SET last_sync_at = %s::timestamptz WHERE id = %s",
                (finished, connection["id"]),
            )
        return str(sync_id)


def _event(dbname, account: dict, kind: str, payload_sql: str, params: tuple) -> None:
    with _admin(dbname) as conn:
        ws = conn.execute(
            "SELECT workspace_id FROM account WHERE id = %s", (account["id"],)
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO event (workspace_id, type, entity_type, entity_id, recorded_at,"
            " actor_type, actor_id, correlation_id, payload) VALUES (%s, %s, 'account', %s,"
            f" now(), 'system', 'system', gen_random_uuid(), {payload_sql})",
            (ws, kind, account["id"], *params),
        )


def test_two_banks_one_fetched_fine_one_refused_with_its_reason(client_a, client_b, dbname):
    assert ok(client_a.get("/api/bank-connections")) == {"banks": []}

    giro_a = _account(client_a, "Girokonto A", 1)
    spar_a = _account(client_a, "Sparkonto A", 2)
    giro_b = _account(client_a, "Girokonto B", 3, bank="Beispielbank")
    new_c = _account(client_a, "Girokonto C", 4, bank="Dritte Bank")
    conn_ga = _connect(client_a, giro_a, "10000000")
    conn_sa = _connect(client_a, spar_a, "10000000")
    conn_gb = _connect(client_a, giro_b, "20000000")
    _connect(client_a, new_c, "30000000")

    _run(dbname, giro_a, conn_ga, "done", "2026-12-07T02:00:00+00:00")
    _run(dbname, giro_a, conn_ga, "nothing_new", "2026-12-08T02:00:00+00:00")
    _run(dbname, spar_a, conn_sa, "done", "2026-12-08T02:00:05+00:00")
    _run(dbname, giro_b, conn_gb, "done", "2026-12-05T02:00:00+00:00")
    refused = _run(dbname, giro_b, conn_gb, "failed", "2026-12-06T02:00:00+00:00", "bank.refused")
    _event(
        dbname,
        giro_b,
        "account.sync_failed",
        "jsonb_build_object('sync_id', %s::text, 'error_code', 'bank.refused',"
        " 'response_code', '9078')",
        (refused,),
    )
    _event(
        dbname,
        giro_a,
        "account.bank_parameters_read",
        "jsonb_build_object('connection_id', %s::text, 'sync_id', gen_random_uuid()::text,"
        " 'bank_name', 'Muster Bank AG')",
        (conn_ga["id"],),
    )

    started = time.perf_counter()
    answer = ok(client_a.get("/api/bank-connections"))
    assert time.perf_counter() - started < 1.0

    banks = {b["bank_code"]: b for b in answer["banks"]}
    assert set(banks) == {"10000000", "20000000", "30000000"}

    fine = banks["10000000"]
    assert fine["bank_name"] == "Muster Bank AG"  # the bank's own name, once a run read it
    assert fine["state"] == "ok"
    assert _at(fine["last_fetch_at"]) == datetime(2026, 12, 8, 2, 0, 5, tzinfo=UTC)
    assert [a["account_name"] for a in fine["accounts"]] == ["Girokonto A", "Sparkonto A"]
    assert {a["state"] for a in fine["accounts"]} == {"ok"}
    assert all(a["reason"] is None and a["reason_text"] is None for a in fine["accounts"])

    broken = banks["20000000"]
    assert broken["bank_name"] == "Beispielbank"  # the account's own bank name until then
    assert broken["state"] == "refused"
    # §7.47 5 (D638): the last successful fetch, the refused latest run apart
    assert _at(broken["last_fetch_at"]) == datetime(2026, 12, 5, 2, 0, tzinfo=UTC)
    assert _at(broken["refused_at"]) == datetime(2026, 12, 6, 2, 0, tzinfo=UTC)
    assert fine["refused_at"] is None
    (account,) = broken["accounts"]
    assert _at(account["last_fetch_at"]) == datetime(2026, 12, 5, 2, 0, tzinfo=UTC)
    assert _at(account["refused_at"]) == datetime(2026, 12, 6, 2, 0, tzinfo=UTC)
    assert account["account_id"] == giro_b["id"]
    assert account["state"] == "refused" and account["reason"] == "product_not_registered"
    assert "Produkt-ID" in account["reason_text"]

    never = banks["30000000"]
    assert never["state"] == "never" and never["last_fetch_at"] is None

    # Nothing secret is in the answer: no login, PIN, product id or client state.
    assert "loginname" not in str(answer)
    keys = {k for b in answer["banks"] for a in b["accounts"] for k in a}
    assert not {k for k in keys if "login" in k or "pin" in k or "product" in k}

    # Another workspace sees none of it.
    assert ok(client_b.get("/api/bank-connections")) == {"banks": []}


def test_the_rollup_names_the_worst_state_and_a_run_in_progress_reads_as_running(client_a, dbname):
    one = _account(client_a, "Girokonto A", 1)
    two = _account(client_a, "Sparkonto A", 2)
    connection_one = _connect(client_a, one, "10000000")
    connection_two = _connect(client_a, two, "10000000")
    _run(dbname, one, connection_one, "done", "2026-12-08T02:00:00+00:00")
    _run(dbname, two, connection_two, "failed", "2026-12-08T02:01:00+00:00", "bank.unreachable")
    (bank,) = ok(client_a.get("/api/bank-connections"))["banks"]
    assert bank["state"] == "failed"
    failed = next(a for a in bank["accounts"] if a["account_id"] == two["id"])
    assert failed["state"] == "failed" and failed["reason"] == "unreachable"

    with _admin(dbname) as conn:
        conn.execute(
            "UPDATE bank_sync SET status = 'queued', error_code = NULL, finished_at = NULL"
            " WHERE account_id = %s",
            (two["id"],),
        )
    (bank,) = ok(client_a.get("/api/bank-connections"))["banks"]
    assert bank["state"] == "running"
    assert next(a for a in bank["accounts"] if a["account_id"] == two["id"])["state"] == "running"
