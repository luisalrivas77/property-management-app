"""Phase 10 §7.28 (e), (f), (g) under hausbuch_app and RLS: the running year's forecast and the
loan's months on GET …/performance/actuals, and „Noch nie erreicht“ on the projection, read from
the stored tenancy, loan and bookings. Every figure is invented."""

import uuid
from datetime import date
from decimal import Decimal

import pytest
from db.matching_support import World

from hausbuch.schemas.allocation import (
    AllocationCategory,
    AllocationDraft,
    AllocationMethod,
    AllocationSet,
)
from hausbuch.schemas.property import Address, PropertyCreate, UnitCreate
from hausbuch.services import allocations
from hausbuch.services.payback import properties_payback
from hausbuch.services.performance import performance_actuals, performance_projection
from hausbuch.services.properties import create_property
from hausbuch.services.units import create_unit

pytestmark = pytest.mark.db
C = AllocationCategory
TODAY = date(2026, 11, 7)


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0])


def _flat(
    world: World, *, principal: str = "200000.00", rate: str = "0.030", flagged: bool = True
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """A flat handed over on 1 Jul 2026, let from then, with an annuity loan of 800 € a month
    due on the 30th from July; July to October booked (`flagged`: recurring, with a service
    period; else plain lines)."""
    pid = world.cmd(
        create_property,
        PropertyCreate(
            label="Wohnung Ring",
            kind="etw",
            address=Address(street="Ring", house_number="7", postal_code="10115", city="Berlin"),
            build_year=2001,
            notarized_on=date(2026, 3, 10),
            purchase_date=date(2026, 7, 1),
            purchase_price=Decimal("300000.00"),
        ),
    ).id
    unit = world.cmd(
        create_unit, UnitCreate(property_id=pid, label="WE 1", floor_area_m2=Decimal("60.00"))
    ).id
    tenancy = world.tenancy(
        start=date(2026, 7, 1), cold="900.00", prepayment="150.00", unit_id=unit
    )
    loan = world.loan(
        property_id=pid,
        principal=Decimal(principal),
        nominal_rate=Decimal(rate),
        monthly_payment=Decimal("800.00"),
        disbursed_on=date(2026, 6, 15),
        first_payment_on=date(2026, 7, 30),
        fixed_until=date(2036, 6, 30),
    )
    for month in (7, 8, 9, 10):
        period = {
            "service_period_start": date(2026, month, 1),
            "service_period_end": date(2026, month, 28),
            "recurring": True,
            "property_id": pid,
        }
        if not flagged:
            period = {"property_id": pid}
        _book(
            world,
            world.line(date(2026, month, 3), "1050.00"),
            dict(
                period,
                amount=Decimal("900.00"),
                category=C.RENT_COLD,
                unit_id=unit,
                tenancy_id=tenancy,
            ),
            dict(
                period,
                amount=Decimal("150.00"),
                category=C.OPERATING_COSTS_PREPAYMENT,
                unit_id=unit,
                tenancy_id=tenancy,
            ),
        )
        interest = Decimal("500.00") - month
        _book(
            world,
            world.line(date(2026, month, 28), "-800.00"),
            dict(period, amount=-interest, category=C.LOAN_INTEREST, loan_id=loan),
            dict(
                period, amount=interest - Decimal("800.00"), category=C.LOAN_PRINCIPAL, loan_id=loan
            ),
        )
    return pid, tenancy, loan


def _book(world: World, tx_id, *parts: dict) -> None:
    answer = AllocationSet(
        transaction_id=tx_id,
        allocations=[AllocationDraft(**p) for p in parts],
        method=AllocationMethod.USER,
        confidence=Decimal("1.000"),
    )
    world.cmd(allocations.record_set, answer, confirm=True, auto=False)


def test_the_rest_of_the_year_is_forecast_from_the_rent_and_the_schedule(world):
    pid, tenancy, loan = _flat(world)
    got = world.query(performance_actuals, pid, today=TODAY)
    (year,) = got.years
    rest = got.rest_of_year
    assert rest is not None
    # July to October booked; November's rent and rate are not yet in.
    assert (rest.first_month, rest.through_month, rest.months) == (7, 10, [11, 12])
    assert rest.booked_from == 7
    assert rest.rent_in == Decimal("1800.00")
    assert rest.umlagen_in == Decimal("300.00")
    assert rest.loan_payments == Decimal("1600.00")  # two annuity entries of 800
    assert rest.other_costs == Decimal("0.00")
    assert rest.net_cash == Decimal("500.00")
    assert rest.year_net_cash == year.net_cash + Decimal("500.00")
    assert {(r.basis, r.basis_id) for r in rest.rows} == {("tenancy", tenancy), ("loan", loan)}
    # Display only: the actual year is unchanged by the forecast.
    assert year.rent_in == Decimal("3600.00")
    (paid,) = got.paid_out
    assert (paid.loan_months, paid.loan_rate) == (4, Decimal("800.00"))
    assert paid.loan_payments == Decimal("3200.00")


def test_the_months_so_far_start_with_a_loan_paid_before_the_handover(world):
    """§7.28 (g): interest paid in June for a flat handed over in July is in the year's
    figures, so „Was geflossen ist“ starts in June (`booked_from`), the handover's month
    stays `first_month`."""
    pid, _, loan = _flat(world)
    period = {
        "service_period_start": date(2026, 6, 15),
        "service_period_end": date(2026, 6, 30),
        "recurring": False,
        "property_id": pid,
    }
    _book(
        world,
        world.line(date(2026, 6, 30), "-250.00"),
        dict(period, amount=Decimal("-250.00"), category=C.LOAN_INTEREST, loan_id=loan),
    )
    rest = world.query(performance_actuals, pid, today=TODAY).rest_of_year
    assert rest is not None
    assert (rest.first_month, rest.booked_from, rest.through_month) == (7, 6, 10)


def test_no_forecast_once_the_year_is_over(world):
    pid, _, _ = _flat(world)
    got = world.query(performance_actuals, pid, today=date(2026, 12, 31))
    assert got.rest_of_year is None


def test_the_projection_marks_a_value_growth_never_reached(world):
    pid, _, _ = _flat(world)
    plain = world.query(performance_projection, pid, today=TODAY, compare=True)
    assert plain.house_prices is not None
    assert plain.house_prices.window_years >= 1
    assert plain.house_prices.never is False  # 2 % a year has been reached
    steep = world.query(
        performance_projection,
        pid,
        today=TODAY,
        overrides={"value_growth": Decimal("0.25")},
        compare=True,
    )
    assert steep.house_prices is not None and steep.house_prices.never is True
    # Without `compare` (the goal's and the warm's other callers) nothing is added.
    assert world.query(performance_projection, pid, today=TODAY).house_prices is None


@pytest.mark.parametrize("flagged", [True, False])
def test_a_line_counts_flagged_or_not(world, flagged):
    """§7.29 (f) 1 (the review's probe of 7 Dec 2026): the same lines without the recurring
    flag and the service period, which the actual year counts all the same, leave the same
    forecast: rent 2 × 1,050.00 − rates 2 × 800.00 = 500.00 (before, unflagged lines left the
    forecast at July–December, 4,700.00, counting four months twice). The sale counts 500.00
    less the upkeep of the two months left, 600.00 × 2 ÷ 12 = 100.00 (no income entered: no
    tax difference)."""
    pid, _, _ = _flat(world, flagged=flagged)
    rest = world.query(performance_actuals, pid, today=TODAY).rest_of_year
    assert rest is not None
    assert (rest.through_month, rest.months, rest.net_cash) == (10, [11, 12], Decimal("500.00"))
    projection = world.query(performance_projection, pid, today=TODAY)
    assert projection.rest_of_year_cash == Decimal("400.00")


def test_the_money_is_back_inside_the_running_year(world):
    """§7.29 (f) 3 on a cleanly booked flat: paid in 300,000.00 − 298,800.00 = 1,200.00; July to
    October bring 4 × (1,050.00 − 800.00) = 1,000.00, short of it; the forecast adds 400.00
    (500.00 less 100.00 upkeep), so the running sum is 1,400.00 on 2026 and the money is back
    in 2026. The cash back stays the 1,000.00 that arrived."""
    pid, _, _ = _flat(world, principal="298800.00", rate="0.010")
    result = world.query(properties_payback, today=TODAY)
    (row,) = [p for p in result.properties if p.property_id == pid]
    assert (row.paid_in, row.cash_back) == (Decimal("1200.00"), Decimal("1000.00"))
    running = row.years[0]
    assert (running.year, running.net_cash, running.forecast, running.cumulative) == (
        2026,
        Decimal("1000.00"),
        Decimal("400.00"),
        Decimal("1400.00"),
    )
    assert row.break_even_year == 2026
