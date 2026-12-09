"""A tenant's IBAN taken from a matched rent payment (phase 10 §7.38 (e), D536–D538): GET
/tenants/{id}/iban-proposal and POST /tenants/{id}/iban-from-payment. The proposal appears only
for a bank line booked (confirmed) as the tenant's rent whose IBAN no tenant has; „Übernehmen“
stores it through the tenant update command (TENANT_UPDATED, mask and HMAC, never the full
IBAN); once stored, no payment from that IBAN proposes it again. Invented values only: the
lines are the sample CAMT zip's (tests/fixtures/phase2/camt.yaml)."""

from decimal import Decimal

import pytest
from api_support import (
    TEST_IBAN_KEY,
    TOKEN_A,
    TOKEN_B,
    auth_for,
    create,
    new_property,
    new_unit,
    ok,
)
from db.db_support import _admin
from test_bank_parsers import CAMT, build

from hausbuch.services.iban import protect_iban

pytestmark = pytest.mark.db

# The account and two incoming lines of the sample zip, each with its own counterparty IBAN.
ACCOUNT = {
    "label": "Mietkonto",
    "bank": "Sparkasse",
    "iban": "DE50100000000000000001",
    "opening_balance": "0.00",
    "opening_balance_on": "2026-03-31",
}
ZIP = build(next(c for c in CAMT.cases if c.id == "sparkasse_zip_of_daily_reports").input)
RENT_IBAN = "DE16100000000000001001"  # the 241.58 credit
OTHER_IBAN = "DE32100000000000001004"  # the 740.18 credit
# One more rent payment from RENT_IBAN, a month later, in the CSV-CAMT format (as csv_camt.yaml).
SECOND_PAYMENT = (
    '"Auftragskonto";"Buchungstag";"Valutadatum";"Buchungstext";"Verwendungszweck";"Glaeubiger ID";'
    '"Mandatsreferenz";"Kundenreferenz (End-to-End)";"Sammlerreferenz";'
    '"Lastschrift Ursprungsbetrag";'
    '"Auslagenersatz Ruecklastschrift";"Beguenstigter/Zahlungspflichtiger";"Kontonummer/IBAN";'
    '"BIC (SWIFT-Code)";"Betrag";"Waehrung";"Info"\n'
    '"DE50100000000000000001";"04.05.26";"04.05.26";"GUTSCHRIFT";"Miete 05/2026";"";"";'
    '"NOTPROVIDED";"";"";"";'
    f'"Erika Beispiel";"{RENT_IBAN}";"";"1400,00";"EUR";"Umsatz gebucht"\n'
).encode()

# A rent payment whose own line states no IBAN (as a DKB PDF line does); the IBAN is carried to it
# from its CSV twin (phase 6 §19, D436), which matching and the proposal read alike.
CARRIED_IBAN = "DE89370400440532013000"
NO_IBAN_PAYMENT = SECOND_PAYMENT.replace(f'"{RENT_IBAN}"'.encode(), b'""').replace(
    b'"1400,00"', b'"1250,00"'
)


@pytest.fixture
def sessions(fresh_workspaces, dbname):
    """Overrides tests/api/conftest.py's: the users exist, so a confirmation's confirmed_by (a
    foreign key to app_user) is real; the api clients take their sessions from this fixture."""
    a, b = fresh_workspaces
    auths = {TOKEN_A: auth_for(a), TOKEN_B: auth_for(b)}
    with _admin(dbname) as conn:
        for auth in auths.values():
            conn.execute(
                "INSERT INTO app_user (id, workspace_id, email, display_name)"
                " VALUES (%s, %s, %s, 'Test')",
                (auth.user_id, auth.workspace_id, f"{auth.user_id}@example.test"),
            )
    return auths


@pytest.fixture
def world(client_a):
    """A flat with one room let to two tenants without an IBAN, and the sample zip's lines."""
    pid = new_property(client_a)["id"]
    unit = new_unit(client_a, pid, label="Zimmer 1")
    first = create(client_a, "/api/tenants", {"full_name": "Mieterin Eins"})
    second = create(client_a, "/api/tenants", {"full_name": "Mieter Zwei"})
    tenancy = create(
        client_a,
        "/api/tenancies",
        {
            "unit_id": unit["id"],
            "parties": [
                {"tenant_id": first["id"], "role": "primary"},
                {"tenant_id": second["id"], "role": "co_tenant"},
            ],
            "start_date": "2024-07-01",
            "rent_model": "fixed",
        },
    )
    account = create(client_a, "/api/accounts", ACCOUNT)
    imported = client_a.post(
        f"/api/accounts/{account['id']}/imports",
        files={"file": ("umsaetze.zip", ZIP, "application/zip")},
    )
    assert ok(imported, 201)["status"] == "reconciled"
    lines = ok(client_a.get(f"/api/accounts/{account['id']}/transactions"))
    rent = next(line for line in lines if line["amount"] == "241.58")
    other = next(line for line in lines if line["amount"] == "740.18")
    return {
        "pid": pid,
        "unit": unit["id"],
        "tenancy": tenancy["id"],
        "first": first["id"],
        "second": second["id"],
        "account": account["id"],
        "rent": rent,
        "other": other,
    }


def _book(client, world, line, category="rent_cold"):
    """Confirm the whole line as the tenancy's rent (what an answer in Zu prüfen does)."""
    month = line["booking_date"][:7]
    body = {
        "allocation_set": {
            "transaction_id": line["id"],
            "allocations": [
                {
                    "amount": line["amount"],
                    "category": category,
                    "property_id": world["pid"],
                    "unit_id": world["unit"],
                    "tenancy_id": world["tenancy"],
                    "service_period_start": f"{month}-01",
                    "service_period_end": f"{month}-28",
                }
            ],
            "method": "user",
            "confidence": "1.000",
        },
        "learn_rule": False,
    }
    return ok(client.put(f"/api/transactions/{line['id']}/allocations", json=body))


def _proposal(client, tenant_id):
    return ok(client.get(f"/api/tenants/{tenant_id}/iban-proposal"))


def test_only_a_confirmed_rent_payment_with_an_unknown_iban_is_proposed(client_a, world):
    # Imported but not booked as rent: nothing to propose.
    assert _proposal(client_a, world["first"]) is None
    # Booked, but not as rent: still nothing.
    _book(client_a, world, world["other"], category="other_income")
    assert _proposal(client_a, world["first"]) is None

    _book(client_a, world, world["rent"])
    proposal = _proposal(client_a, world["first"])
    assert proposal["transaction_id"] == world["rent"]["id"]
    assert proposal["booking_date"] == world["rent"]["booking_date"]
    assert proposal["amount"] == "241.58"
    # Only the mask is served, never the IBAN itself.
    assert proposal["iban_masked"] == world["rent"]["counterparty_iban_masked"]
    assert RENT_IBAN not in str(proposal) and RENT_IBAN[4:] not in str(proposal)
    # Every party without an IBAN gets it (D538).
    assert _proposal(client_a, world["second"])["transaction_id"] == world["rent"]["id"]


def test_uebernehmen_stores_the_iban_through_the_tenant_update(client_a, world):
    _book(client_a, world, world["rent"])
    tenant = ok(
        client_a.post(
            f"/api/tenants/{world['first']}/iban-from-payment",
            json={"transaction_id": world["rent"]["id"]},
        )
    )
    assert tenant["iban_masked"] == world["rent"]["counterparty_iban_masked"]
    assert RENT_IBAN not in str(tenant)
    events = ok(client_a.get(f"/api/events?entity_id={world['first']}"))
    updated = [e for e in events if e["type"] == "tenant.updated"]
    assert [e["payload"]["changed_fields"] for e in updated] == [["iban"]]
    assert RENT_IBAN not in str(events)
    # The stored hash is the one the tenant form stores for that IBAN (D537): typing it again
    # changes nothing, so no second event.
    ok(client_a.patch(f"/api/tenants/{world['first']}", json={"iban": RENT_IBAN}))
    events = ok(client_a.get(f"/api/events?entity_id={world['first']}"))
    assert len([e for e in events if e["type"] == "tenant.updated"]) == 1

    # The same IBAN is never proposed again: not to the tenant, not to the other party.
    assert _proposal(client_a, world["first"]) is None
    assert _proposal(client_a, world["second"]) is None


def test_a_second_payment_from_the_stored_iban_proposes_nothing(client_a, world):
    _book(client_a, world, world["rent"])
    ok(
        client_a.post(
            f"/api/tenants/{world['first']}/iban-from-payment",
            json={"transaction_id": world["rent"]["id"]},
        )
    )
    # A later rent payment from the same account, imported as a CSV statement and booked as rent.
    later = client_a.post(
        f"/api/accounts/{world['account']}/imports",
        files={"file": ("umsaetze.csv", SECOND_PAYMENT, "text/csv")},
    )
    assert later.status_code == 201, later.text
    # A CSV states no balance: the one read in online banking reconciles it (as Konten asks).
    closing = str(Decimal(later.json()["computed_opening"]) + Decimal("1400.00"))
    declared = client_a.post(
        f"/api/imports/{later.json()['id']}/balances", json={"closing_balance": closing}
    )
    assert ok(declared)["status"] == "reconciled"
    lines = ok(client_a.get(f"/api/accounts/{world['account']}/transactions"))
    second = next(line for line in lines if line["amount"] == "1400.00")
    assert second["counterparty_iban_masked"] == world["rent"]["counterparty_iban_masked"]
    _book(client_a, world, second)
    assert _proposal(client_a, world["first"]) is None
    assert _proposal(client_a, world["second"]) is None


def test_a_line_that_is_no_longer_the_proposal_is_refused_409(client_a, world):
    _book(client_a, world, world["rent"])
    _book(client_a, world, world["other"], category="other_income")
    stale = client_a.post(
        f"/api/tenants/{world['first']}/iban-from-payment",
        json={"transaction_id": world["other"]["id"]},
    )
    assert stale.status_code == 409
    assert stale.json()["code"] == "tenant.iban_proposal_stale"
    assert ok(client_a.get(f"/api/tenants/{world['first']}"))["iban_masked"] is None

    # Phase 10 §7.41 (a), D575 (Luis: „Yes, several IBANs“): until then a tenant who had an
    # IBAN was never proposed one; now rent from a second account is proposed and „Übernehmen“
    # adds it to the list, keeping the first.
    ok(client_a.patch(f"/api/tenants/{world['second']}", json={"iban": OTHER_IBAN}))
    assert _proposal(client_a, world["second"])["transaction_id"] == world["rent"]["id"]
    taken = ok(
        client_a.post(
            f"/api/tenants/{world['second']}/iban-from-payment",
            json={"transaction_id": world["rent"]["id"]},
        )
    )
    assert [i["iban_masked"] for i in taken["ibans"]] == [
        protect_iban(OTHER_IBAN, TEST_IBAN_KEY).masked,
        protect_iban(RENT_IBAN, TEST_IBAN_KEY).masked,
    ]
    assert _proposal(client_a, world["second"]) is None


def test_another_workspace_gets_404(client_a, client_b, world):
    _book(client_a, world, world["rent"])
    assert client_b.get(f"/api/tenants/{world['first']}/iban-proposal").status_code == 404
    taken = client_b.post(
        f"/api/tenants/{world['first']}/iban-from-payment",
        json={"transaction_id": world["rent"]["id"]},
    )
    assert taken.status_code == 404
    assert ok(client_a.get(f"/api/tenants/{world['first']}"))["iban_masked"] is None


def test_a_carried_iban_is_proposed_taken_and_stored_like_an_own_one(
    client_a, world, sessions, dbname
):
    """A rent line with only a carried IBAN (no own one): proposed with the carried mask, taken,
    stored under the same hash the tenant form stores, and not proposed again."""
    later = client_a.post(
        f"/api/accounts/{world['account']}/imports",
        files={"file": ("umsaetze.csv", NO_IBAN_PAYMENT, "text/csv")},
    )
    assert later.status_code == 201, later.text
    closing = str(Decimal(later.json()["computed_opening"]) + Decimal("1250.00"))
    declared = client_a.post(
        f"/api/imports/{later.json()['id']}/balances", json={"closing_balance": closing}
    )
    assert ok(declared)["status"] == "reconciled"
    lines = ok(client_a.get(f"/api/accounts/{world['account']}/transactions"))
    line = next(entry for entry in lines if entry["amount"] == "1250.00")
    assert line["counterparty_iban_masked"] is None
    carried = protect_iban(CARRIED_IBAN, TEST_IBAN_KEY)
    with _admin(dbname) as conn:
        conn.execute(
            "INSERT INTO carried_counterparty"
            " (workspace_id, transaction_id, source_import_id, iban_hmac, iban_masked)"
            " VALUES (%s, %s, %s, %s, %s)",
            (
                sessions[TOKEN_A].workspace_id,
                line["id"],
                later.json()["id"],
                carried.hmac,
                carried.masked,
            ),
        )
    _book(client_a, world, line)

    proposal = _proposal(client_a, world["first"])
    assert proposal["transaction_id"] == line["id"]
    assert proposal["iban_masked"] == carried.masked
    assert CARRIED_IBAN not in str(proposal)

    tenant = ok(
        client_a.post(
            f"/api/tenants/{world['first']}/iban-from-payment",
            json={"transaction_id": line["id"]},
        )
    )
    assert tenant["iban_masked"] == carried.masked
    # Stored under the hash the tenant form stores for that IBAN: typing it adds no event.
    ok(client_a.patch(f"/api/tenants/{world['first']}", json={"iban": CARRIED_IBAN}))
    events = ok(client_a.get(f"/api/events?entity_id={world['first']}"))
    assert len([e for e in events if e["type"] == "tenant.updated"]) == 1
    assert _proposal(client_a, world["first"]) is None
    assert _proposal(client_a, world["second"]) is None
