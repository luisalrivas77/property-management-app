"""API and DB integration tests for account min_buffer and GET /health/account-split."""

from datetime import datetime
from decimal import Decimal

import pytest
from api_support import create, ok

from hausbuch.services.documents import LOCAL_TIME_ZONE

pytestmark = pytest.mark.db


def _de_iban(number: int) -> str:
    bban = f"1000000000{number:08d}"
    remainder = int(f"{bban}131400") % 97
    return f"DE{98 - remainder:02d}{bban}"


def _create_account(
    client,
    *,
    label: str,
    iban: str | None,
    opening_balance: str,
    kind: str = "bank_current",
    purpose: str = "private",
    opening_balance_on: str | None = None,
) -> dict:
    today = datetime.now(LOCAL_TIME_ZONE).date()
    body: dict = {
        "label": label,
        "bank": "Test Bank",
        "opening_balance": opening_balance,
        "opening_balance_on": opening_balance_on or today.isoformat(),
        "kind": kind,
        "purpose": purpose,
        "is_owner_account": purpose == "private",
    }
    if iban is not None:
        body["iban"] = iban
    return create(client, "/api/accounts", body)


def test_account_min_buffer_persists_and_rejects_negative(client_a):
    acc = _create_account(
        client_a,
        label="DKB Giro",
        iban=_de_iban(11),
        opening_balance="10000.00",
    )
    assert acc["min_buffer"] == "0.00"

    patched = ok(client_a.patch(f"/api/accounts/{acc['id']}", json={"min_buffer": "1500.50"}))
    assert patched["min_buffer"] == "1500.50"

    fetched = ok(client_a.get(f"/api/accounts/{acc['id']}"))
    assert fetched["min_buffer"] == "1500.50"

    negative = client_a.patch(f"/api/accounts/{acc['id']}", json={"min_buffer": "-1.00"})
    assert negative.status_code == 422

    # Unrelated PATCH preserves min_buffer.
    renamed = ok(client_a.patch(f"/api/accounts/{acc['id']}", json={"label": "DKB Haupt"}))
    assert renamed["label"] == "DKB Haupt"
    assert renamed["min_buffer"] == "1500.50"


def test_health_months_and_account_split_endpoints(client_a):
    dkb = _create_account(
        client_a,
        label="DKB Giro",
        iban=_de_iban(21),
        opening_balance="11000.00",
    )
    c24 = _create_account(
        client_a,
        label="C24 Giro",
        iban=_de_iban(22),
        opening_balance="5000.00",
    )
    savings = _create_account(
        client_a,
        label="Tagesgeld",
        iban=_de_iban(23),
        opening_balance="20000.00",
        kind="bank_savings",
    )
    rental = _create_account(
        client_a,
        label="Mietkonto",
        iban=_de_iban(24),
        opening_balance="9999.00",
        purpose="rental",
    )
    card = _create_account(
        client_a,
        label="Kreditkarte",
        iban=None,
        opening_balance="-500.00",
        kind="credit_card",
    )

    ok(client_a.patch(f"/api/accounts/{dkb['id']}", json={"min_buffer": "1000.00"}))
    ok(client_a.patch(f"/api/accounts/{c24['id']}", json={"min_buffer": "1000.00"}))

    today = datetime.now(LOCAL_TIME_ZONE).date()
    current_month = today.isoformat()[:7]

    months = ok(
        client_a.get("/api/health/months", params={"from": current_month, "to": current_month})
    )
    assert len(months) == 1
    invest_budget = months[0]["invest_budget"]
    assert invest_budget is not None
    embedded_split = invest_budget["account_split"]
    assert embedded_split is not None

    ids = {r["account_id"] for r in embedded_split["accounts"]}
    assert ids == {dkb["id"], c24["id"], savings["id"]}
    assert rental["id"] not in ids
    assert card["id"] not in ids

    # Custom amount preview via GET /api/health/account-split?amount=5000.00
    preview = ok(client_a.get("/api/health/account-split", params={"amount": "5000.00"}))
    assert preview["custom_total"] == "5000.00"
    assert preview["target_amount"] == "5000.00"
    assert preview["allocated_total"] == "5000.00"
    assert preview["shortfall"] == "0.00"

    by_id = {r["account_id"]: r for r in preview["accounts"]}
    # DKB spare = 10000, C24 spare = 4000 => total 14000 => 5000 * 10/14 = 3571.43, 4/14 = 1428.57
    assert Decimal(by_id[dkb["id"]]["pull"]) == Decimal("3571.43")
    assert Decimal(by_id[c24["id"]]["pull"]) == Decimal("1428.57")
    assert Decimal(by_id[savings["id"]]["pull"]) == Decimal("0.00")
    assert by_id[savings["id"]]["tier"] == "reserve"

    assert client_a.get("/api/health/account-split", params={"amount": "-5.00"}).status_code == 422
    assert client_a.get("/api/health/account-split", params={"amount": "10.123"}).status_code == 422
    assert (
        client_a.patch(f"/api/accounts/{dkb['id']}", json={"min_buffer": None}).status_code == 422
    )

    # Credit card balance is included in reserve_total_before without becoming a pullable row.
    assert preview["reserve_card_balance"] == "-500.00"
    assert preview["reserve_total_before"] == "35500.00"
    assert card["id"] not in {r["account_id"] for r in preview["accounts"]}

    # Non-running months do not carry invest_budget / account_split.
    year, mon = map(int, current_month.split("-"))
    prev_month = f"{year - 1}-12" if mon == 1 else f"{year}-{mon - 1:02d}"
    two_months = ok(
        client_a.get("/api/health/months", params={"from": prev_month, "to": current_month})
    )
    assert len(two_months) == 2
    assert two_months[0]["month"] == prev_month
    assert two_months[0]["invest_budget"] is None
    assert two_months[1]["month"] == current_month
    assert two_months[1]["invest_budget"]["account_split"] is not None
