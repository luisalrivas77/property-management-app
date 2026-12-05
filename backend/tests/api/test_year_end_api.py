"""GET /tax/year-end (docs/phases/phase-3.md D329), through the API: a hand-typed invoice of a
property with no payment found is listed in December, one carried by a Nebenkosten row is not,
and one whose payment proof was uploaded stays listed (a proof records no cost, D329 amended);
an exchange purchase turning free of
§23 on 31 December is listed with its value; November lists nothing; another household sees
nothing. Invented names, amounts and coins only."""

from decimal import Decimal

import pytest
from api_support import create, new_property, ok, upload
from db.db_support import _admin, _insert
from db.test_phase6_migration import _asset, _movement, _price
from db.test_phase7_migration import _wallet

pytestmark = pytest.mark.db

DECEMBER = {"on": "2026-12-05"}


def _invoice(client, data: bytes, *, amount: str, issuer: str, day: str, property_id: str):
    doc = ok(upload(client, data, filename="rechnung.pdf"), 201)
    ok(
        client.put(
            f"/api/documents/{doc['id']}/typing",
            json={
                "typing": {"type": "invoice", "title": "Rechnung", "document_date": day},
                "fields": {"amount_total": amount, "counterparty": issuer},
                "shown_version": 0,
            },
        )
    )
    create(
        client,
        f"/api/documents/{doc['id']}/links",
        {"target_type": "property", "target_id": property_id},
    )
    return doc["id"]


@pytest.fixture
def coin(dbname, fresh_workspaces):
    """An exchange that bought 0.01 AAA for 600 € on 30 Dec 2025 (free from 31 Dec 2026),
    priced at 80,000 € on 5 Dec 2026."""
    ws = fresh_workspaces[0]
    with _admin(dbname) as conn:
        exchange = _wallet(conn, ws, label="Testbörse", kind="exchange", provider="Testbörse")
        aaa = _asset(conn, ws, symbol="AAA", name="Coin A")
        _insert(
            conn,
            "asset_movement",
            _movement(
                ws,
                exchange,
                aaa,
                quantity="0.01",
                eur_amount="-600.00",
                occurred_at="2025-12-30T12:00:00Z",
                status="confirmed",
            ),
        )
        _insert(conn, "price", _price(ws, aaa, on="2026-12-05", price_eur="80000.00000000"))
    return {"exchange": str(exchange), "aaa": str(aaa)}


def test_december_lists_the_open_invoice_and_the_coin(client_a, client_b, coin):
    prop = new_property(client_a)
    open_bill = _invoice(
        client_a,
        b"%PDF-1.7 Rechnung Bad D329",
        amount="1250.00",
        issuer="Muster Sanitär GmbH",
        day="2026-11-20",
        property_id=prop["id"],
    )
    recorded = _invoice(
        client_a,
        b"%PDF-1.7 Rechnung Notar D329",
        amount="900.00",
        issuer="Muster Notariat",
        day="2026-10-01",
        property_id=prop["id"],
    )
    create(
        client_a,
        "/api/acquisition-costs",
        {"property_id": prop["id"], "kind": "notary", "amount": "900.00", "document_id": recorded},
    )
    proved = _invoice(
        client_a,
        b"%PDF-1.7 Rechnung Dach D329",
        amount="380.50",
        issuer="Muster Dach KG",
        day="2026-09-15",
        property_id=prop["id"],
    )

    answer = ok(client_a.get("/api/tax/year-end", params=DECEMBER))
    assert (answer["tax_year"], answer["shown"], answer["deadline"]) == (2026, True, "2026-12-31")
    assert [b["document_id"] for b in answer["bills"]] == [proved, open_bill]

    # A payment proof linked to a bill (the D143 upload with proof_for) records no cost, so the
    # bill stays listed (D329 amended 5 Dec 2026).
    ok(upload(client_a, b"%PDF-1.7 Ueberweisung D329", proof_for=proved), 201)
    answer = ok(client_a.get("/api/tax/year-end", params=DECEMBER))
    assert [b["document_id"] for b in answer["bills"]] == [proved, open_bill]
    bill = answer["bills"][1]
    assert bill == {
        "document_id": open_bill,
        "property_id": prop["id"],
        "title": "Rechnung",
        "issuer": "Muster Sanitär GmbH",
        "issued_on": "2026-11-20",
        "amount": "1250.00",
    }
    [lot] = answer["lots"]
    assert (lot["coin_id"], lot["symbol"], lot["tax_free_from"]) == (
        coin["aaa"],
        "AAA",
        "2026-12-31",
    )
    assert (Decimal(lot["units"]), Decimal(lot["value_eur"])) == (
        Decimal("0.01"),
        Decimal("800.00"),
    )
    assert lot["account_ids"] == [coin["exchange"]]

    november = ok(client_a.get("/api/tax/year-end", params={"on": "2026-11-30"}))
    assert (november["shown"], november["bills"], november["lots"]) == (False, [], [])

    other = ok(client_b.get("/api/tax/year-end", params=DECEMBER))
    assert (other["shown"], other["bills"], other["lots"]) == (True, [], [])
