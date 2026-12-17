"""DB + API tests for Build 1: Emergency Folder (Notfallordner).

Covers:
- Migration 0084_emergency_folder up/down/up and downgrade guard when notes exist.
- Masked accounts, active extra IBANs, active wallet addresses (strictly NO plaintext address).
- Active properties, units, loans, active non-erased tenants (excluding sold/ended/future/erased).
- Active non-cancelled fixed contracts from latest household_scenario (and empty fallback).
- PATCH /api/emergency-folder/notes trimming, clearing, 422 >4000 chars, audit events, no-op.
- GET /api/emergency-folder/pdf headers, ReportLab rendering with & < > and newlines, no plaintext.
- Workspace RLS isolation.
"""

import hashlib
import io
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from api.api_support import (
    GOOD_IBAN,
    TOKEN_A,
    TOKEN_B,
    FakeResolver,
    auth_for,
    client_for,
    create,
    make_settings,
    new_property,
    new_tenancy,
    new_tenant,
    new_unit,
    ok,
)
from db.db_support import _admin, alembic, create_database, drop_database
from pypdf import PdfReader
from sqlalchemy import insert, text

from hausbuch.api.app import create_app
from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import account_extra_iban as extra_iban_table
from hausbuch.db.tables import household_scenario as scenario_table
from hausbuch.db.tables import wallet_address as wallet_address_table
from hausbuch.rules.categories import CATEGORY_LABEL
from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.enums import AccountKind, AccountPurpose

pytestmark = pytest.mark.db

HEAD = "0084_emergency_folder"
PREVIOUS = "0083_elster_signed_copy"

PLAINTEXT_ETH_ADDRESS = "0x742d35cc6634c0532925a3b844bc454e4438f44e"
PLAINTEXT_RETIRED_ADDRESS = "0x1111111111111111111111111111111111111111"
MASKED_ETH_ADDRESS = "0x74…f44e"
MASKED_RETIRED_ADDRESS = "0x11…1111"


@pytest.fixture
def emergency_clients(app_engine, fresh_workspaces, tmp_path):
    ws_a, ws_b = fresh_workspaces
    sessions = {TOKEN_A: auth_for(ws_a), TOKEN_B: auth_for(ws_b)}
    app = create_app(
        make_settings(tmp_path),
        app_engine,
        blob_store=pytest.importorskip("hausbuch.storage").LocalBlobStore(tmp_path / "blobs"),
        session_resolver=FakeResolver(sessions),
        worker=None,
    )
    client_a = client_for(app, TOKEN_A)
    client_b = client_for(app, TOKEN_B)
    yield ws_a, ws_b, client_a, client_b
    client_a.close()
    client_b.close()


def test_0084_runs_up_down_and_up_and_refuses_when_notes_exist():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws_id = uuid4()
        with _admin(name) as conn:
            conn.execute(
                "INSERT INTO workspace (id, name, emergency_contacts) VALUES (%s, 'Test', 'Ada')",
                (ws_id,),
            )
        with pytest.raises(Exception) as exc_info:
            alembic(name, "downgrade", PREVIOUS)
        assert "emergency folder notes" in str(exc_info.value)

        with _admin(name) as conn:
            conn.execute("UPDATE workspace SET emergency_contacts = NULL WHERE id = %s", (ws_id,))
        alembic(name, "downgrade", PREVIOUS)
        with _admin(name) as conn:
            cols = {
                r[0]
                for r in conn.execute(
                    "SELECT column_name FROM information_schema.columns"
                    " WHERE table_name = 'workspace'"
                ).fetchall()
            }
            assert not {"emergency_contacts", "emergency_notes"} & cols
        alembic(name, "upgrade", HEAD)
    finally:
        drop_database(name)


def _h(tag: bytes) -> bytes:
    return hashlib.sha256(tag).digest()


def _seed_accounts_and_wallets(app_engine, ws_id: UUID) -> dict[str, UUID]:
    now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    ids = {
        "bank": uuid4(),
        "card": uuid4(),
        "card_pay": uuid4(),
        "depot": uuid4(),
        "exchange": uuid4(),
        "wallet": uuid4(),
    }
    rows = [
        {
            "id": ids["bank"],
            "workspace_id": ws_id,
            "label": "Mietkonto DKB",
            "bank": "DKB",
            "iban_masked": "DE89 **** 3000",
            "iban_hmac": _h(b"bank-iban"),
            "opening_balance": Decimal("1000.00"),
            "opening_balance_on": date(2026, 1, 1),
            "kind": AccountKind.BANK_CURRENT.value,
            "purpose": AccountPurpose.RENTAL.value,
            "created_at": now,
            "updated_at": now,
        },
        {
            "id": ids["card"],
            "workspace_id": ws_id,
            "label": "Visa Haushalt",
            "bank": "Barclays",
            "iban_masked": None,
            "iban_hmac": None,
            "external_ref_masked": "**** 4821",
            "external_ref_hmac": _h(b"card-ref"),
            "payment_iban_masked": "DE11 **** 9900",
            "payment_iban_hmac": _h(b"card-pay"),
            "opening_balance": Decimal("0.00"),
            "opening_balance_on": date(2026, 1, 1),
            "kind": AccountKind.CREDIT_CARD.value,
            "purpose": AccountPurpose.PRIVATE.value,
            "created_at": now,
            "updated_at": now,
        },
        {
            "id": ids["card_pay"],
            "workspace_id": ws_id,
            "label": "Mastercard Reise",
            "bank": "Advanzia",
            "iban_masked": None,
            "iban_hmac": None,
            "external_ref_masked": None,
            "external_ref_hmac": None,
            "payment_iban_masked": "DE55 **** 3456",
            "payment_iban_hmac": _h(b"card2-pay"),
            "opening_balance": Decimal("0.00"),
            "opening_balance_on": date(2026, 1, 1),
            "kind": AccountKind.CREDIT_CARD.value,
            "purpose": AccountPurpose.PRIVATE.value,
            "created_at": now,
            "updated_at": now,
        },
        {
            "id": ids["depot"],
            "workspace_id": ws_id,
            "label": "ETF Depot & Co",
            "bank": "ING",
            "iban_masked": None,
            "iban_hmac": None,
            "external_ref_masked": "**** 5500",
            "external_ref_hmac": _h(b"depot-ref"),
            "provider": "ING DiBa",
            "opening_balance": Decimal("0.00"),
            "opening_balance_on": date(2026, 1, 1),
            "kind": AccountKind.DEPOT.value,
            "purpose": AccountPurpose.PRIVATE.value,
            "created_at": now,
            "updated_at": now,
        },
        {
            "id": ids["exchange"],
            "workspace_id": ws_id,
            "label": "Kraken Pro",
            "bank": "Kraken",
            "iban_masked": None,
            "iban_hmac": None,
            "external_ref_masked": "**** 091A",
            "external_ref_hmac": _h(b"kraken-ref"),
            "provider": "Kraken",
            "opening_balance": Decimal("0.00"),
            "opening_balance_on": date(2026, 1, 1),
            "kind": AccountKind.EXCHANGE.value,
            "purpose": AccountPurpose.PRIVATE.value,
            "created_at": now,
            "updated_at": now,
        },
        {
            "id": ids["wallet"],
            "workspace_id": ws_id,
            "label": "Ledger Vault",
            "bank": "Self-custody",
            "iban_masked": None,
            "iban_hmac": None,
            "provider": "Ledger",
            "opening_balance": Decimal("0.00"),
            "opening_balance_on": date(2026, 1, 1),
            "kind": AccountKind.WALLET.value,
            "purpose": AccountPurpose.PRIVATE.value,
            "created_at": now,
            "updated_at": now,
        },
    ]
    with workspace_transaction(app_engine, ws_id) as conn:
        for row in rows:
            conn.execute(insert(account_table).values(**row))
        conn.execute(
            insert(extra_iban_table),
            [
                {
                    "id": uuid4(),
                    "workspace_id": ws_id,
                    "account_id": ids["depot"],
                    "iban_masked": "DE33 **** 7722",
                    "iban_hmac": _h(b"extra-active"),
                    "removed_at": None,
                    "created_at": now,
                },
                {
                    "id": uuid4(),
                    "workspace_id": ws_id,
                    "account_id": ids["depot"],
                    "iban_masked": "DE44 **** 8899",
                    "iban_hmac": _h(b"extra-removed"),
                    "removed_at": now,
                    "created_at": now,
                },
            ],
        )
        conn.execute(
            insert(wallet_address_table),
            [
                {
                    "id": uuid4(),
                    "workspace_id": ws_id,
                    "account_id": ids["wallet"],
                    "chain": "ethereum",
                    "address": PLAINTEXT_ETH_ADDRESS,
                    "address_masked": MASKED_ETH_ADDRESS,
                    "address_hmac": _h(b"w-active"),
                    "label": "Main ETH",
                    "active": True,
                    "created_at": now,
                },
                {
                    "id": uuid4(),
                    "workspace_id": ws_id,
                    "account_id": ids["wallet"],
                    "chain": "ethereum",
                    "address": PLAINTEXT_RETIRED_ADDRESS,
                    "address_masked": MASKED_RETIRED_ADDRESS,
                    "address_hmac": _h(b"w-inactive"),
                    "label": "Old ETH",
                    "active": False,
                    "created_at": now,
                },
            ],
        )
    return ids


def test_summary_accounts_wallets_properties_contracts_and_isolation(app_engine, emergency_clients):
    ws_a, ws_b, client_a, client_b = emergency_clients

    # Empty workspace returns zero counts and empty contracts cleanly.
    empty = ok(client_a.get("/api/emergency-folder"))
    assert empty["contracts"] == []
    assert empty["bank_accounts_count"] == 0
    assert empty["depots_count"] == 0
    assert empty["crypto_accounts_count"] == 0
    assert empty["properties_count"] == 0
    assert empty["loans_count"] == 0
    assert empty["contracts_count"] == 0
    assert empty["emergency_contacts"] == ""
    assert empty["emergency_notes"] == ""

    _seed_accounts_and_wallets(app_engine, ws_a)

    # Active property with special characters, units, loan, active/ended/future/erased tenants.
    prop = new_property(client_a, label="Haus A & B <West>")
    unit1 = new_unit(client_a, prop["id"], label="WE 1")
    unit2 = new_unit(client_a, prop["id"], label="WE 2")
    unit3 = new_unit(client_a, prop["id"], label="WE 3")
    unit4 = new_unit(client_a, prop["id"], label="WE 4")

    t_active = new_tenant(
        client_a, full_name="Anna & Max <Mieter>", email="anna@example.org", phone="+49 30 123456"
    )
    t_ended = new_tenant(client_a, full_name="Ausgezogen Alt")
    t_future = new_tenant(client_a, full_name="Zukuenftig Neu")
    t_erased = new_tenant(client_a, full_name="Geloescht Bald")

    new_tenancy(client_a, unit1["id"], t_active["id"], start_date="2024-01-01")
    new_tenancy(
        client_a, unit2["id"], t_ended["id"], start_date="2022-01-01", end_date="2023-12-31"
    )
    new_tenancy(client_a, unit3["id"], t_future["id"], start_date="2099-01-01")
    new_tenancy(client_a, unit4["id"], t_erased["id"], start_date="2024-01-01")

    with workspace_transaction(app_engine, ws_a) as conn:
        conn.execute(
            text("UPDATE tenant SET full_name = NULL, erased_at = now() WHERE id = :tid"),
            {"tid": t_erased["id"]},
        )

    create(
        client_a,
        "/api/loans",
        {
            "property_id": prop["id"],
            "lender": "Sparkasse & Co <Bank>",
            "contract_number": "DL-2024-001",
            "principal": "250000.00",
            "nominal_rate": "0.0365",
            "monthly_payment": "1150.00",
            "disbursed_on": "2024-04-30",
            "first_payment_on": "2024-05-30",
            "fixed_until": "2034-04-30",
            "account_iban": GOOD_IBAN,
        },
    )

    # Sold property must be excluded.
    sold_prop = new_property(client_a, label="Verkauft Alt")
    with workspace_transaction(app_engine, ws_a) as conn:
        conn.execute(
            text("UPDATE property SET ownership_ended_on = '2025-12-31' WHERE id = :pid"),
            {"pid": sold_prop["id"]},
        )

    # Household scenario with one active and one cancelled fixed payment.
    with workspace_transaction(app_engine, ws_a) as conn:
        conn.execute(
            insert(scenario_table).values(
                id=uuid4(),
                workspace_id=ws_a,
                name="Standard",
                is_default=True,
                levers={
                    "budget": {
                        "from_month": "2026-06",
                        "amounts": {},
                        "fixed": [
                            {
                                "key": str(uuid4()),
                                "category": AllocationCategory.HH_INS_LIABILITY_CONTENTS.value,
                                "label": "Allianz Haftpflicht & Hausrat",
                                "monthly": "24.50",
                                "cancelled": False,
                            },
                            {
                                "key": str(uuid4()),
                                "category": AllocationCategory.HH_STREAMING.value,
                                "label": "Gekündigtes Abo",
                                "monthly": "17.99",
                                "cancelled": True,
                            },
                        ],
                    }
                },
            )
        )

    resp = client_a.get("/api/emergency-folder")
    assert resp.status_code == 200
    raw_text = resp.text
    assert PLAINTEXT_ETH_ADDRESS not in raw_text
    assert PLAINTEXT_RETIRED_ADDRESS not in raw_text
    assert GOOD_IBAN.replace(" ", "") not in raw_text

    data = resp.json()
    assert data["bank_accounts_count"] == 3
    assert data["depots_count"] == 1
    assert data["crypto_accounts_count"] == 2
    assert data["properties_count"] == 1
    assert data["loans_count"] == 1
    assert data["contracts_count"] == 1

    by_label = {a["label"]: a for a in data["accounts"]}
    assert by_label["Mietkonto DKB"]["identifier_masked"] == "DE89 **** 3000"
    assert by_label["Visa Haushalt"]["identifier_masked"] == "**** 4821"
    assert by_label["Mastercard Reise"]["identifier_masked"] == "DE55 **** 3456"
    assert by_label["ETF Depot & Co"]["identifier_masked"] == "**** 5500"
    assert by_label["ETF Depot & Co"]["extra_ibans_masked"] == ["DE33 **** 7722"]
    assert by_label["Kraken Pro"]["identifier_masked"] == "**** 091A"

    assert len(data["wallets"]) == 1
    assert data["wallets"][0]["address_masked"] == MASKED_ETH_ADDRESS
    assert data["wallets"][0]["label"] == "Main ETH"

    assert len(data["properties"]) == 1
    p = data["properties"][0]
    assert p["label"] == "Haus A & B <West>"
    assert p["units"] == ["WE 1", "WE 2", "WE 3", "WE 4"]
    assert [t["full_name"] for t in p["active_tenants"]] == ["Anna & Max <Mieter>"]
    assert len(p["loans"]) == 1
    assert p["loans"][0]["lender"] == "Sparkasse & Co <Bank>"
    assert p["loans"][0]["contract_number"] == "DL-2024-001"
    assert p["loans"][0]["nominal_rate"] == "0.036500"

    assert data["contracts"] == [
        {
            "category": CATEGORY_LABEL[AllocationCategory.HH_INS_LIABILITY_CONTENTS],
            "label": "Allianz Haftpflicht & Hausrat",
            "monthly": "24.50",
        }
    ]

    # Workspace B sees none of workspace A's data.
    b_data = ok(client_b.get("/api/emergency-folder"))
    assert b_data["accounts"] == []
    assert b_data["wallets"] == []
    assert b_data["properties"] == []
    assert b_data["contracts"] == []


def test_notes_patch_events_validation_and_pdf_export(app_engine, emergency_clients):
    ws_a, _, client_a, client_b = emergency_clients
    _seed_accounts_and_wallets(app_engine, ws_a)

    # Validation: > 4000 chars fails with 422.
    too_long = client_a.patch(
        "/api/emergency-folder/notes", json={"emergency_contacts": "x" * 4001}
    )
    assert too_long.status_code == 422
    assert too_long.json()["error"] == "validation"

    # Trim and save both fields -> appends 1 event naming changed fields only.
    updated = ok(
        client_a.patch(
            "/api/emergency-folder/notes",
            json={
                "emergency_contacts": "  Steuerberater & Co <Kanzlei>\nTel: 030-1234  ",
                "emergency_notes": "  Ordner im Regal 2 & Safe\nKein Passwort hier!  ",
            },
        )
    )
    assert updated["emergency_contacts"] == "Steuerberater & Co <Kanzlei>\nTel: 030-1234"
    assert updated["emergency_notes"] == "Ordner im Regal 2 & Safe\nKein Passwort hier!"

    events = [
        e
        for e in ok(client_a.get("/api/events?entity_type=workspace"))
        if e["type"] == "workspace.emergency_folder_updated"
    ]
    assert len(events) == 1
    assert events[0]["payload"] == {"fields": ["emergency_contacts", "emergency_notes"]}
    assert "Steuerberater" not in str(events[0]["payload"])
    assert "Regal" not in str(events[0]["payload"])

    # No-op patch (same stripped text) writes zero events.
    ok(
        client_a.patch(
            "/api/emergency-folder/notes",
            json={"emergency_contacts": "   Steuerberater & Co <Kanzlei>\nTel: 030-1234   "},
        )
    )
    events = [
        e
        for e in ok(client_a.get("/api/events?entity_type=workspace"))
        if e["type"] == "workspace.emergency_folder_updated"
    ]
    assert len(events) == 1

    # PDF export renders cleanly even with & < > and newlines, and never contains plaintext address.
    pdf_resp = client_a.get("/api/emergency-folder/pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"] == "application/pdf"
    assert pdf_resp.headers["cache-control"] == "no-store"
    assert pdf_resp.headers["content-disposition"].startswith(
        'attachment; filename="Notfallordner_'
    )
    assert pdf_resp.content.startswith(b"%PDF-")
    assert PLAINTEXT_ETH_ADDRESS.encode() not in pdf_resp.content
    assert PLAINTEXT_RETIRED_ADDRESS.encode() not in pdf_resp.content

    reader = PdfReader(io.BytesIO(pdf_resp.content))
    extracted = "\n".join(page.extract_text() for page in reader.pages)
    assert "Notfallordner" in extracted
    assert "1. Bankkonten & Kreditkarten" in extracted
    assert "2. Depots, Börsen & Krypto-Wallets" in extracted
    assert "Seed separat" in extracted
    assert MASKED_ETH_ADDRESS in extracted
    assert PLAINTEXT_ETH_ADDRESS not in extracted
    assert "5. Notfallkontakte & Ablageorte" in extracted
    assert "Steuerberater & Co <Kanzlei>" in extracted
    assert "Ordner im Regal 2 & Safe" in extracted

    # Empty string clears field to NULL in DB and records 1 event for that field.
    cleared = ok(client_a.patch("/api/emergency-folder/notes", json={"emergency_contacts": "   "}))
    assert cleared["emergency_contacts"] == ""
    assert cleared["emergency_notes"] == "Ordner im Regal 2 & Safe\nKein Passwort hier!"

    events = [
        e
        for e in ok(client_a.get("/api/events?entity_type=workspace"))
        if e["type"] == "workspace.emergency_folder_updated"
    ]
    assert len(events) == 2
    assert events[1]["payload"] == {"fields": ["emergency_contacts"]}

    # Workspace B's notes remain untouched.
    assert ok(client_b.get("/api/emergency-folder"))["emergency_notes"] == ""
