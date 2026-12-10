"""Phase 4b §16 (D397–D403): „Dienstreisen“ bookings propose trips, a trip is saved through
POST /return-inputs, a booking belongs to one trip, and GET /business-trips shows the figures.
Synthetic statement lines only (tests/fixtures bank CAMT)."""

from decimal import Decimal
from uuid import uuid4

import pytest
from api_support import TOKEN_A, TOKEN_B, auth_for, create, ok
from db.db_support import _admin

pytestmark = pytest.mark.db


@pytest.fixture
def sessions(fresh_workspaces, dbname):
    """Sessions whose users exist, so a confirmed booking's and a row's user is real."""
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


def _book(client, line, category="hh_business_travel"):
    body = {
        "allocation_set": {
            "transaction_id": line["id"],
            "allocations": [{"amount": line["amount"], "category": category}],
            "method": "user",
            "confidence": "1.000",
        },
        "learn_rule": False,
    }
    ok(client.put(f"/api/transactions/{line['id']}/allocations", json=body))


def _trips(client, year=2026) -> dict:
    return ok(client.get("/api/business-trips", params={"tax_year": year}))


def _setup(client):
    from test_bank_parsers import CAMT, build

    case = next(c for c in CAMT.cases if c.id == "sparkasse_zip_of_daily_reports")
    owner = create(client, "/api/owners", {"full_name": "Person A"})["id"]
    account = create(
        client,
        "/api/accounts",
        {
            "label": "Girokonto",
            "bank": "Testbank",
            "iban": "DE50100000000000000001",  # the fixture file's own
            "purpose": "private",
            "opening_balance": "0.00",
            "opening_balance_on": "2026-03-31",
        },
    )
    files = {"file": ("umsaetze.zip", build(case.input), "application/zip")}
    ok(client.post(f"/api/accounts/{account['id']}/imports", files=files), 201)
    sole = {"shares": [{"owner_id": owner, "share_numerator": 1, "share_denominator": 1}]}
    ok(client.post(f"/api/accounts/{account['id']}/ownership", json=sole))
    lines = ok(client.get(f"/api/accounts/{account['id']}/transactions"))
    debits = [t for t in lines if t["amount"].startswith("-")]
    return owner, debits


def test_a_booking_proposes_a_trip_that_is_saved_once(client_a, client_b):
    owner, debits = _setup(client_a)
    assert debits, "the fixture statement has a payment"
    line = debits[0]
    assert _trips(client_a)["proposals"] == []
    _book(client_a, line)

    got = _trips(client_a)
    (proposal,) = got["proposals"]
    assert proposal["owner_id"] == owner
    assert [c["allocation_id"] for c in proposal["costs"]]
    assert proposal["needs"][-1] == "days"
    cost = proposal["costs"][0]
    assert cost["amount"] == line["amount"].lstrip("-")
    (payment,) = got["payments"]
    assert set(payment) == {"allocation_id", "booking_date", "amount", "payee"}  # no purpose
    assert _trips(client_b)["proposals"] == []  # another workspace sees nothing (RLS)

    trip = {
        "owner_id": owner,
        "kind": "business_trip",
        "tax_year": 2026,
        "value": {"label": "Dienstreise", "reimbursement": "none", "costs": [cost]},
    }
    row = create(client_a, "/api/return-inputs", trip)
    got = _trips(client_a)
    assert got["proposals"] == []
    (view,) = got["trips"]
    assert view["row"]["id"] == row["id"]
    assert view["detail"]["deductible"] == cost["amount"]
    assert Decimal(got["deductible"]) == Decimal(cost["amount"])
    assert [w["code"] for w in view["warnings"]] == ["anlage_n.trip_days_missing"]

    # the same booking in a second trip: 409, nothing written
    again = client_a.post("/api/return-inputs", json=trip)
    assert again.status_code == 409, again.text
    assert "return_input.trip_booking_taken" in again.text
    # a correction of the same trip may name it (supersedes_id), with the days typed
    fixed = trip | {
        "supersedes_id": row["id"],
        "value": trip["value"] | {"first_day": "2026-04-01", "last_day": "2026-04-02"},
    }
    create(client_a, "/api/return-inputs", fixed)
    (view,) = _trips(client_a)["trips"]
    assert view["detail"]["meals"] == "28.00" and view["warnings"] == []


def test_a_trip_names_only_dienstreisen_bookings(client_a):
    owner, debits = _setup(client_a)
    line = debits[0]
    _book(client_a, line, "hh_groceries")
    alloc = ok(client_a.get(f"/api/transactions/{line['id']}/allocations"))
    alloc_id = alloc["allocations"][0]["id"] if isinstance(alloc, dict) else alloc[0]["id"]
    body = {
        "owner_id": owner,
        "kind": "business_trip",
        "tax_year": 2026,
        "value": {
            "label": "Dienstreise",
            "reimbursement": "none",
            "costs": [
                {"kind": "fare", "amount": line["amount"].lstrip("-"), "allocation_id": alloc_id}
            ],
        },
    }
    refused = client_a.post("/api/return-inputs", json=body)
    assert refused.status_code == 422, refused.text
    assert "return_input.scope_invalid" in refused.text


def test_business_trips_are_out_of_the_household_month(client_a):
    """D397: a Dienstreisen payment is neither spending nor income in the month."""
    _, debits = _setup(client_a)
    line = debits[0]
    month = line["booking_date"][:7]
    _book(client_a, line, "hh_lodging")
    spent = ok(client_a.get("/api/household/cashflow", params={"month": month}))
    assert spent["spending_by_group"].get("travel") == line["amount"].lstrip("-")
    _book(client_a, line)
    after = ok(client_a.get("/api/household/cashflow", params={"month": month}))
    assert "travel" not in after["spending_by_group"]
    assert after["income"] == spent["income"]


def test_the_write_refuses_long_cross_year_and_released_paybacks(client_a):
    """§16.9: three calendar months, a trip across 31 Dec and „Nein“ naming a payback are
    refused at write; nothing is stored."""
    owner = create(client_a, "/api/owners", {"full_name": "Person A"})["id"]

    def post(value: dict):
        body = {"owner_id": owner, "kind": "business_trip", "tax_year": 2026}
        base = {"label": "Dienstreise", "reimbursement": "none", "costs": []}
        return client_a.post("/api/return-inputs", json=body | {"value": base | value})

    long = post({"first_day": "2026-02-01", "last_day": "2026-05-01"})
    assert long.status_code == 422, long.text
    assert "return_input.scope_invalid" in long.text and "drei Monate" in long.text
    longest = post({"first_day": "2026-02-01", "last_day": "2026-04-30"})
    assert longest.status_code == 201, longest.text
    across = post({"first_day": "2026-12-30", "last_day": "2027-01-02"})
    assert across.status_code == 422 and "31.12." in across.text, across.text
    released = post({"reimbursement_allocation_ids": [str(uuid4())]})
    assert released.status_code == 422, released.text
    assert len(_trips(client_a)["trips"]) == 1


def test_a_cost_paid_without_a_booking_counts_and_goes_with_a_correction(client_a):
    """Phase 10 D552 (mockup 35e frame 24): a cost paid in cash or never on a bank account is a
    TripCost without `allocation_id`, saved through POST /return-inputs like any trip; the
    server's rule counts it in the trip's figures, and a correction without it removes it."""
    owner = create(client_a, "/api/owners", {"full_name": "Person A"})["id"]
    cash = {"kind": "other", "amount": "24.00", "paid_on": "2026-09-12"}
    value = {
        "label": "Messe Hamburg",
        "reimbursement": "none",
        "first_day": "2026-09-11",
        "last_day": "2026-09-12",
        "costs": [{"kind": "fare", "amount": "62.00", "paid_on": "2026-09-11"}, cash],
    }
    body = {"owner_id": owner, "kind": "business_trip", "tax_year": 2026, "value": value}
    row = ok(client_a.post("/api/return-inputs", json=body), 201)
    (trip,) = _trips(client_a)["trips"]
    assert trip["row"]["value"]["costs"][1] == cash | {"allocation_id": None}
    detail = trip["detail"]
    assert Decimal(detail["fares"]) == Decimal("62.00")
    assert Decimal(detail["other"]) == Decimal("24.00")
    with_cash = Decimal(detail["deductible"])
    assert with_cash == Decimal("62.00") + Decimal("24.00") + Decimal(detail["meals"])

    fixed = body | {"value": value | {"costs": value["costs"][:1]}, "supersedes_id": row["id"]}
    ok(client_a.post("/api/return-inputs", json=fixed), 201)
    (trip,) = _trips(client_a)["trips"]
    assert len(trip["row"]["value"]["costs"]) == 1
    assert Decimal(trip["detail"]["other"]) == Decimal("0.00")
    assert Decimal(trip["detail"]["deductible"]) == with_cash - Decimal("24.00")


def _trip_points(client, year=2026) -> list[dict]:
    guide = ok(client.get(f"/api/tax/{year}/guide"))
    return [p for p in guide["points"] if p["code"] == "anlage_n.trips_unassigned"]


def test_a_booking_no_trip_names_is_a_to_do_of_eure_angaben(client_a, client_b):
    """Phase 10 §7.46 (2), D629: „Dienstreisen“ bookings no trip names raise one point of Eure
    Angaben on GET /tax/{year}/guide (the to-do „N Dienstreisen aus euren Buchungen
    zuordnen“), with the proposed trips' count and their owner; saved as a trip, it goes."""
    owner, debits = _setup(client_a)
    assert _trip_points(client_a) == []
    line = debits[0]
    _book(client_a, line)

    (point,) = _trip_points(client_a)
    assert (point["step"], point["form"], point["owner_id"], point["blocking"]) == (
        "angaben",
        "anlage_n",
        owner,
        True,
    )
    assert point["warning"]["params"] == {"count": "1"}
    assert _trip_points(client_b) == []  # another workspace sees nothing (RLS)

    (proposal,) = _trips(client_a)["proposals"]
    trip = {
        "owner_id": owner,
        "kind": "business_trip",
        "tax_year": 2026,
        "value": {"label": "Dienstreise", "reimbursement": "none", "costs": proposal["costs"]},
    }
    create(client_a, "/api/return-inputs", trip)
    assert _trip_points(client_a) == []
