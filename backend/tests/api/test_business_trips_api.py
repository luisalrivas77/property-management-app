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
    # a year before the first Anlage N rule set reads no trips: no point, said unavailable
    # (review of PR #1043), as GET /business-trips refuses that year
    early = ok(client_a.get("/api/tax/2025/guide"))
    assert "trips:tax.no_rule_set" in early["unavailable"]
    assert "anlage_n.trips_unassigned" not in {p["code"] for p in early["points"]}
    assert client_a.get("/api/business-trips", params={"tax_year": 2025}).status_code == 422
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


def _split(client, line, parts: list[tuple[str, str]]) -> None:
    body = {
        "allocation_set": {
            "transaction_id": line["id"],
            "allocations": [{"amount": a, "category": c} for a, c in parts],
            "method": "user",
            "confidence": "1.000",
        },
        "learn_rule": False,
    }
    ok(client.put(f"/api/transactions/{line['id']}/allocations", json=body))


def _trip_costs(client, owner) -> Decimal:
    got = ok(client.get(f"/api/owners/{owner}/anlage-n", params={"tax_year": 2026}))
    found = [x["amount"] for x in got["lines"] if x["key"] == "trips.costs"]
    return Decimal(found[0]) if found else Decimal("0.00")  # a line of 0 is left out


def test_a_trip_follows_its_booking_when_the_line_is_split(client_a):
    """Phase 10 §7.46 (2), review of PR #1043: a changed answer supersedes a line's rows with
    new ids. A trip saved before the line was split into a „Dienstreisen“ part and a private
    part stands for the Dienstreisen part: no to-do, no second proposal, its cost the part's
    amount on the trips panel and in Anlage N, and it saves unchanged; a second trip may not
    take the part (409). Booked away entirely, the cost counts nothing and the trip says so."""
    from test_anlage_n_exports import _pay

    owner, debits = _setup(client_a)
    line = next(d for d in debits if Decimal(d["amount"]) <= Decimal("-6.00"))
    whole = -Decimal(line["amount"])
    _pay(client_a, owner, "40000.00")
    _book(client_a, line)
    (proposal,) = _trips(client_a)["proposals"]
    trip = {
        "owner_id": owner,
        "kind": "business_trip",
        "tax_year": 2026,
        "value": {"label": "Dienstreise", "reimbursement": "none", "costs": proposal["costs"]},
    }
    row = create(client_a, "/api/return-inputs", trip)
    assert _trip_costs(client_a, owner) == whole

    private = Decimal("5.00")
    part = whole - private
    _split(client_a, line, [(str(-part), "hh_business_travel"), (str(-private), "hh_other")])

    assert _trip_points(client_a) == []
    got = _trips(client_a)
    assert got["proposals"] == []
    (view,) = got["trips"]
    assert Decimal(view["detail"]["deductible"]) == part
    assert [w["code"] for w in view["warnings"]] == ["anlage_n.trip_days_missing"]
    (cost,) = view["row"]["value"]["costs"]
    assert cost["allocation_id"] != proposal["costs"][0]["allocation_id"]  # the current row
    assert Decimal(cost["amount"]) == part
    assert cost["allocation_id"] in {p["allocation_id"] for p in got["payments"]}
    assert _trip_costs(client_a, owner) == part

    # saved unchanged (the old booking, the whole amount): accepted, still the part counted
    saved = create(client_a, "/api/return-inputs", trip | {"supersedes_id": row["id"]})
    assert _trip_costs(client_a, owner) == part
    # the part belongs to the trip: a second trip naming it is refused
    second = trip | {"value": trip["value"] | {"costs": [cost]}}
    taken = client_a.post("/api/return-inputs", json=second)
    assert taken.status_code == 409, taken.text

    # booked away entirely: the cost counts nothing, visibly, and cannot be saved again
    _split(client_a, line, [(line["amount"], "hh_other")])
    (view,) = _trips(client_a)["trips"]
    assert "anlage_n.trip_booking_gone" in [w["code"] for w in view["warnings"]]
    assert Decimal(view["detail"]["deductible"]) == Decimal("0.00")
    assert _trip_costs(client_a, owner) == Decimal("0.00")
    guide = ok(client_a.get("/api/tax/2026/guide"))
    assert "anlage_n.trip_booking_gone" in {p["code"] for p in guide["points"]}
    again = client_a.post("/api/return-inputs", json=trip | {"supersedes_id": saved["id"]})
    assert again.status_code == 422, again.text
    assert "return_input.trip_booking_gone" in again.text  # the form's „Bitte abwählen“
    (view,) = _trips(client_a)["trips"]
    assert view["gone_booking_ids"] == [proposal["costs"][0]["allocation_id"]]


@pytest.mark.parametrize("dienst_first", [True, False], ids=["dienst_first", "private_first"])
def test_a_trip_keeps_its_part_when_the_line_is_reordered_or_merged_back(
    client_a, monkeypatch, dienst_first
):
    """Phase 4b §16.10 (second review of PR #1043): the chain is positional (a new set's row i
    names old row i), so a split re-saved in another order, or merged back to one row, may
    link the trip's booking to the private part or to nothing. The booking then takes the
    Dienstreisen row of its transaction no trip takes: the trip keeps its saved 250-like part
    (capped by its saved cost), no to-do, no second proposal, nothing gone; both orders of the
    old rows. A trip naming the superseded part and its successor is refused (counts twice)."""
    from test_anlage_n_exports import _pay

    from hausbuch.services import allocations as service

    real = service.current_allocations

    def ordered(conn, transaction_id):
        rows = real(conn, transaction_id)
        return sorted(rows, key=lambda a: (a.category == "hh_business_travel") != dienst_first)

    monkeypatch.setattr(service, "current_allocations", ordered)
    owner, debits = _setup(client_a)
    line = next(d for d in debits if Decimal(d["amount"]) <= Decimal("-6.00"))
    whole = -Decimal(line["amount"])
    private = Decimal("5.00")
    part = whole - private
    _pay(client_a, owner, "40000.00")
    _split(client_a, line, [(str(-part), "hh_business_travel"), (str(-private), "hh_other")])
    (proposal,) = _trips(client_a)["proposals"]
    trip = {
        "owner_id": owner,
        "kind": "business_trip",
        "tax_year": 2026,
        "value": {"label": "Dienstreise", "reimbursement": "none", "costs": proposal["costs"]},
    }
    create(client_a, "/api/return-inputs", trip)
    named = proposal["costs"][0]["allocation_id"]

    def unchanged(cost: Decimal) -> dict:
        got = _trips(client_a)
        assert got["proposals"] == []
        (view,) = got["trips"]
        assert view["gone_booking_ids"] == []
        assert Decimal(view["detail"]["deductible"]) == cost
        codes = {p["code"] for p in ok(client_a.get("/api/tax/2026/guide"))["points"]}
        assert not codes & {"anlage_n.trips_unassigned", "anlage_n.trip_booking_gone"}
        assert _trip_costs(client_a, owner) == cost
        return view

    # the split re-saved with its rows the other way round (finding 6's shape)
    _split(client_a, line, [(str(-private), "hh_other"), (str(-part), "hh_business_travel")])
    unchanged(part)
    # merged back to one Dienstreisen row: the trip keeps its saved cost, the row is taken
    _split(client_a, line, [(line["amount"], "hh_business_travel")])
    view = unchanged(part)
    (cost,) = view["row"]["value"]["costs"]
    assert cost["allocation_id"] != named and Decimal(cost["amount"]) == part

    twice = trip | {
        "supersedes_id": view["row"]["id"],
        "value": trip["value"] | {"costs": [proposal["costs"][0], cost]},
    }
    refused = client_a.post("/api/return-inputs", json=twice)
    assert refused.status_code == 422, refused.text
    assert "return_input.trip_booking_twice" in refused.text


@pytest.mark.parametrize("first_big", [True, False], ids=["big_first", "small_first"])
@pytest.mark.parametrize("merged_private", ["0.00", "2.00"], ids=["row_whole", "row_smaller"])
def test_a_trip_naming_both_parts_follows_the_line_merged_back(
    client_a, monkeypatch, first_big, merged_private
):
    """Phase 10 §7.47 10 (D643 amended, Luis: „What you had chosen“): one trip naming two
    Dienstreisen parts of a split line (and leaving its private part out) keeps its costs as
    saved, each its own amount and kind, on the merged row after the line is merged back, their
    sum capped at the row's amount, never the row's full amount; nothing gone, no to-do; both
    orders of the old rows; the trip as served saves again, still capped."""
    from test_anlage_n_exports import _pay

    from hausbuch.services import allocations as service

    real = service.current_allocations

    def ordered(conn, transaction_id):
        rows = real(conn, transaction_id)
        return sorted(rows, key=lambda a: (abs(a.amount) > 5) != first_big)

    monkeypatch.setattr(service, "current_allocations", ordered)
    owner, debits = _setup(client_a)
    line = next(d for d in debits if Decimal(d["amount"]) <= Decimal("-8.00"))
    whole = -Decimal(line["amount"])
    small, private = Decimal("2.00"), Decimal("1.00")
    big = whole - small - private
    _pay(client_a, owner, "40000.00")
    _split(
        client_a,
        line,
        [
            (str(-big), "hh_business_travel"),
            (str(-small), "hh_business_travel"),
            (str(-private), "hh_other"),
        ],
    )
    got = _trips(client_a)
    costs = [c for p in got["proposals"] for c in p["costs"]]
    assert sorted(Decimal(c["amount"]) for c in costs) == sorted([big, small])
    kinds = {Decimal("2.00"): "fare"}
    costs = [c | {"kind": kinds.get(Decimal(c["amount"]), "hotel")} for c in costs]
    costs.sort(key=lambda c: -Decimal(c["amount"]))  # the hotel (big) saved first
    trip = {
        "owner_id": owner,
        "kind": "business_trip",
        "tax_year": 2026,
        "value": {"label": "Dienstreise", "reimbursement": "none", "costs": costs},
    }
    create(client_a, "/api/return-inputs", trip)
    assert _trip_costs(client_a, owner) == big + small

    # merged back: one Dienstreisen row of the whole line, or of all but 2.00 (then private)
    rest = Decimal(merged_private)
    row = whole - rest
    _split(
        client_a,
        line,
        [(str(-row), "hh_business_travel")] + ([(str(-rest), "hh_other")] if rest else []),
    )
    counted = min(big + small, row)
    got = _trips(client_a)
    assert got["proposals"] == []
    (view,) = got["trips"]
    assert view["gone_booking_ids"] == []
    assert Decimal(view["detail"]["deductible"]) == counted
    served = view["row"]["value"]["costs"]
    assert {c["allocation_id"] for c in served} - {c["allocation_id"] for c in costs}
    assert len({c["allocation_id"] for c in served}) == 1  # both on the merged row
    by_kind = {c["kind"]: Decimal(c["amount"]) for c in served}
    assert sum(by_kind.values()) == counted
    assert by_kind["hotel"] == min(big, row)  # the saved amounts, the earlier cost first
    codes = {p["code"] for p in ok(client_a.get("/api/tax/2026/guide"))["points"]}
    assert not codes & {"anlage_n.trips_unassigned", "anlage_n.trip_booking_gone"}
    assert _trip_costs(client_a, owner) == counted
    # the trip as the form shows it saves again, still capped at the row
    again = trip | {"supersedes_id": view["row"]["id"], "value": view["row"]["value"]}
    create(client_a, "/api/return-inputs", again)
    assert _trip_costs(client_a, owner) == counted
