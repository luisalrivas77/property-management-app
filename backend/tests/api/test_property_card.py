"""The Immobilien list's card (phase 10 §7.38, D535): GET /properties/{id}/card. Per unit the
tenancy in force today (else the next to start) with its rent row, the cold rent and the
Pauschalen or prepayments in force today summed by code, each loan's Restschuld today as GET
/loans/{id}/summary serves it. Invented values only."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from api_support import create, loan_body, new_property, new_tenancy, new_tenant, new_unit, ok

from hausbuch.services.documents import LOCAL_TIME_ZONE

pytestmark = pytest.mark.db


def _card(client, property_id: str) -> dict:
    return ok(client.get(f"/api/properties/{property_id}/card"))


def test_the_card_sums_the_rent_in_force_today_and_names_each_tenancy(client_a):
    today = datetime.now(LOCAL_TIME_ZONE).date()
    pid = new_property(client_a)["id"]
    room1 = new_unit(client_a, pid, label="Zimmer 1")
    room2 = new_unit(client_a, pid, label="Zimmer 2")
    room3 = new_unit(client_a, pid, label="Zimmer 3")
    new_unit(client_a, pid, label="Stellplatz")  # vacant: not on the card
    tenant = new_tenant(client_a)
    first = new_tenancy(
        client_a,
        room1["id"],
        tenant["id"],
        operating_costs_terms="flat_rate",
        initial_rent={"cold_rent": "520.00", "operating_costs_prepayment": "110.00"},
    )
    included = new_tenancy(
        client_a,
        room2["id"],
        tenant["id"],
        operating_costs_terms="included",
        initial_rent={"cold_rent": "480.00", "operating_costs_prepayment": "0.00"},
    )
    later = (today + timedelta(days=45)).isoformat()
    upcoming = new_tenancy(
        client_a,
        room3["id"],
        tenant["id"],
        start_date=later,
        initial_rent={"cold_rent": "700.00", "operating_costs_prepayment": "90.00"},
    )

    card = _card(client_a, pid)

    assert card["as_of"] == today.isoformat()
    by_id = {t["tenancy_id"]: t for t in card["tenancies"]}
    assert set(by_id) == {first["id"], included["id"], upcoming["id"]}
    assert by_id[first["id"]] == {
        "tenancy_id": first["id"],
        "unit_id": room1["id"],
        "upcoming": False,
        "rent": {"cold_rent": "520.00", "operating_costs_prepayment": "110.00"},
    }
    assert by_id[upcoming["id"]]["upcoming"] is True
    assert by_id[upcoming["id"]]["rent"]["cold_rent"] == "700.00"
    # 520 + 480 in force today; the upcoming 700 is not; an included lease adds no Pauschale.
    assert card["cold_rent_today"] == "1000.00"
    assert card["operating_costs_today"] == "110.00"
    assert card["loans"] == []


def test_a_rent_change_counts_from_its_day_and_an_ended_tenancy_gives_way(client_a):
    today = datetime.now(LOCAL_TIME_ZONE).date()
    pid = new_property(client_a)["id"]
    unit = new_unit(client_a, pid)
    tenant = new_tenant(client_a)
    ended = new_tenancy(
        client_a,
        unit["id"],
        tenant["id"],
        start_date="2023-01-01",
        end_date="2023-12-31",
        initial_rent={"cold_rent": "300.00"},
    )
    running = new_tenancy(
        client_a,
        unit["id"],
        tenant["id"],
        start_date="2024-01-01",
        initial_rent={"cold_rent": "400.00", "operating_costs_prepayment": "50.00"},
    )
    create(
        client_a,
        "/api/rent-schedule",
        {
            "tenancy_id": running["id"],
            "effective_from": (today - timedelta(days=1)).isoformat(),
            "cold_rent": "420.00",
            "operating_costs_prepayment": "55.00",
            "reason": "rent_increase",
        },
    )
    create(
        client_a,
        "/api/rent-schedule",
        {
            "tenancy_id": running["id"],
            "effective_from": (today + timedelta(days=30)).isoformat(),
            "cold_rent": "999.00",
            "operating_costs_prepayment": "99.00",
            "reason": "rent_increase",
        },
    )

    card = _card(client_a, pid)

    assert [t["tenancy_id"] for t in card["tenancies"]] == [running["id"]]
    assert ended["id"] not in {t["tenancy_id"] for t in card["tenancies"]}
    assert card["tenancies"][0]["rent"] == {
        "cold_rent": "420.00",
        "operating_costs_prepayment": "55.00",
    }
    assert (card["cold_rent_today"], card["operating_costs_today"]) == ("420.00", "55.00")


def test_each_loan_carries_the_balance_the_loan_summary_serves(client_a):
    pid = new_property(client_a)["id"]
    first = create(client_a, "/api/loans", loan_body(pid))
    today = datetime.now(LOCAL_TIME_ZONE).date()
    payout = today + timedelta(days=40)
    later = create(
        client_a,
        "/api/loans",
        loan_body(
            pid,
            lender="Musterbank",
            disbursed_on=payout.isoformat(),
            first_payment_on=(payout + timedelta(days=31)).isoformat(),
            fixed_until=None,
        ),
    )

    card = _card(client_a, pid)

    loans = {loan["loan_id"]: loan for loan in card["loans"]}
    summary = ok(client_a.get(f"/api/loans/{first['id']}/summary"))
    assert loans[first["id"]] == {
        "loan_id": first["id"],
        "lender": "Sparkasse Musterstadt",
        "balance_today": summary["balance_today"],
        "fixed_until": "2034-04-30",
    }
    assert loans[later["id"]]["balance_today"] is None  # before the payout


def test_the_card_of_an_unknown_or_foreign_property_is_404(client_a, client_b):
    pid = new_property(client_a)["id"]
    for client, property_id in ((client_a, str(uuid4())), (client_b, pid)):
        response = client.get(f"/api/properties/{property_id}/card")
        assert (response.status_code, response.json()["entity_type"]) == (404, "property")


def test_the_month_plan_is_the_forecasts_month_while_nothing_of_it_is_paid(client_a):
    """§7.41 (b), D579: „Überschuss im Monat“ is today's month as the running year's forecast
    (GET …/performance/actuals) expects it; with nothing booked, that forecast's rows of the
    month sum to it."""
    today = datetime.now(LOCAL_TIME_ZONE).date()
    # A purchase year with a rule set, so the actuals read answers.
    pid = new_property(client_a, notarized_on="2026-03-10", purchase_date="2026-07-01")["id"]
    room = new_unit(client_a, pid, label="Zimmer 1")
    tenant = new_tenant(client_a)
    new_tenancy(
        client_a,
        room["id"],
        tenant["id"],
        operating_costs_terms="flat_rate",
        initial_rent={"cold_rent": "520.00", "operating_costs_prepayment": "110.00"},
    )
    create(client_a, "/api/loans", loan_body(pid))

    plan = _card(client_a, pid)["month_plan"]

    assert plan["month"] == today.replace(day=1).isoformat()
    assert (plan["rent_in"], plan["umlagen_in"], plan["other_costs"]) == (
        "520.00",
        "110.00",
        "0.00",
    )
    rest = ok(client_a.get(f"/api/properties/{pid}/performance/actuals"))["rest_of_year"]
    if rest is not None:  # on 31 December the forecast is over; the plan is still served
        rows = [r for r in rest["rows"] if r["month"] == today.month]
        assert sum(Decimal(r["amount"]) for r in rows) == Decimal(plan["net_cash"])
        loan = -sum(Decimal(r["amount"]) for r in rows if r["basis"] == "loan")
        assert Decimal(plan["loan_payments"]) == loan


def test_no_month_plan_before_the_handover(client_a):
    later = datetime.now(LOCAL_TIME_ZONE).date() + timedelta(days=60)
    pid = new_property(client_a, notarized_on=later.isoformat(), purchase_date=later.isoformat())[
        "id"
    ]
    card = _card(client_a, pid)
    assert (card["month_plan"], card["month_average"]) == (None, None)


def test_the_main_figure_is_the_running_years_cash_before_tax_per_month_held(client_a):
    """§7.43 (b), D605 and D607 (amend D579): „Überschuss im Monat (Ø <year>)“ is the running
    year's cash before the tax effect (GET …/performance/actuals' `rest_of_year.year_net_cash`
    plus the year's tax effect; on 31 December the year's `net_cash` plus it) ÷ the months the
    flat is held in the year (from the handover's month in the purchase year), half-up to the
    cent (no line before the handover here, so D608 changes nothing); GET /properties/page
    serves the same card."""
    today = datetime.now(LOCAL_TIME_ZONE).date()
    handover = date(today.year, 7, 1) if today.month >= 7 else date(today.year, 1, 1)
    pid = new_property(
        client_a,
        notarized_on=(handover - timedelta(days=100)).isoformat(),
        purchase_date=handover.isoformat(),
    )["id"]
    room = new_unit(client_a, pid, label="Zimmer 1")
    new_tenancy(
        client_a,
        room["id"],
        new_tenant(client_a)["id"],
        start_date=handover.isoformat(),
        operating_costs_terms="flat_rate",
        initial_rent={"cold_rent": "520.00", "operating_costs_prepayment": "110.00"},
    )
    create(
        client_a,
        "/api/loans",
        loan_body(
            pid,
            disbursed_on=(handover - timedelta(days=1)).isoformat(),
            first_payment_on=(handover + timedelta(days=29)).isoformat(),
            fixed_until=handover.replace(year=handover.year + 10).isoformat(),
        ),
    )

    card = _card(client_a, pid)
    average = card["month_average"]
    actuals = ok(client_a.get(f"/api/properties/{pid}/performance/actuals"))
    (current,) = [y for y in actuals["years"] if y["year"] == today.year]
    rest = actuals["rest_of_year"]
    after_tax = Decimal(rest["year_net_cash"] if rest is not None else current["net_cash"])
    effect = Decimal(current["tax_effect"]["effect"]) if current["tax_effect"] else Decimal(0)

    assert average["year"] == today.year
    assert Decimal(average["year_net_cash"]) == after_tax + effect
    months = 13 - handover.month
    assert (average["from_month"], average["through_month"]) == (handover.month, 12)
    assert average["months"] == months
    assert average["handover"] == handover.isoformat() and average["ownership_end"] is None
    share = (after_tax + effect) / months
    assert Decimal(average["per_month"]) == share.quantize(Decimal("0.01"), "ROUND_HALF_UP")
    assert card["month_plan"] is not None  # „Diesen Monat erwartet“ stays on the card
    # §7.47 8 (D641): the rows behind it add up exactly, the year and the month
    parts = average["parts"]
    assert [p["key"] for p in parts][:2] == ["rent_in", "umlagen_in"] and parts[-1]["key"] == "loan"
    assert sum(Decimal(p["year_amount"]) for p in parts) == Decimal(average["year_net_cash"])
    assert sum(Decimal(p["per_month"]) for p in parts) == Decimal(average["per_month"])
    page = ok(client_a.get("/api/properties/page"))
    served = next(f["card"] for f in page["flats"] if f["property"]["id"] == pid)
    assert served["month_average"] == average


def _flat_with_rent(client, handover: date) -> str:
    pid = new_property(
        client,
        notarized_on=(handover - timedelta(days=100)).isoformat(),
        purchase_date=handover.isoformat(),
    )["id"]
    room = new_unit(client, pid, label="Zimmer 1")
    new_tenancy(
        client,
        room["id"],
        new_tenant(client)["id"],
        start_date=handover.isoformat(),
        operating_costs_terms="flat_rate",
        initial_rent={"cold_rent": "520.00", "operating_costs_prepayment": "110.00"},
    )
    return pid


def test_the_average_starts_with_the_first_whole_month_held(client_a):
    """§7.46 (5), D632 (amends D607, D608): a handover after the 1st leaves its own month out of
    the average; it runs from the month after (`from_month`), the handover still named."""
    today = datetime.now(LOCAL_TIME_ZONE).date()
    if today.month < 3:
        pytest.skip("needs two whole months of the running year before this one")
    handover = date(today.year, today.month - 2, 15)
    pid = _flat_with_rent(client_a, handover)
    card = _card(client_a, pid)
    average = card["month_average"]
    assert average is not None and card["average_starts"] is None
    assert (average["from_month"], average["through_month"]) == (handover.month + 1, 12)
    assert average["months"] == 12 - handover.month
    assert average["handover"] == handover.isoformat()
    share = Decimal(average["year_net_cash"]) / average["months"]
    assert Decimal(average["per_month"]) == share.quantize(Decimal("0.01"), "ROUND_HALF_UP")


def test_before_the_first_whole_month_the_card_says_when_the_average_starts(client_a):
    """§7.46 (5), D632: handed over today (after the 1st), no whole month is held yet: no
    average, `average_starts` names the next month's 1st, „Diesen Monat erwartet“ is served."""
    today = datetime.now(LOCAL_TIME_ZONE).date()
    if today.day == 1:
        pytest.skip("a handover on the 1st holds its month whole")
    pid = _flat_with_rent(client_a, today)
    card = _card(client_a, pid)
    nxt = date(today.year + 1, 1, 1) if today.month == 12 else date(today.year, today.month + 1, 1)
    assert card["month_average"] is None
    assert card["average_starts"] == nxt.isoformat()
    assert card["month_plan"] is not None
