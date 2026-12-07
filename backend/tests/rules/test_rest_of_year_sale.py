"""The running year's forecast in the sale and the payback (phase 10 §7.29 (f), D395) against
tests/fixtures/phase10/rest_of_year_sale.yaml: rules/performance/payback.series, break_even and
projection.year_cash_flows."""

import uuid
from datetime import date
from decimal import Decimal

import fixture_models_phase10 as phase10
import pytest

from hausbuch.rules.performance import payback as rules
from hausbuch.rules.performance.projection import (
    months_left,
    running_cash,
    running_forecast,
    year_cash_flows,
)
from hausbuch.schemas.performance import YearFigures, YearKind

FIXTURE = phase10.load("rest_of_year_sale")
ZERO = Decimal("0.00")


def _year(year: int, kind: str, net_cash: Decimal) -> YearFigures:
    return YearFigures(
        year=year,
        kind=YearKind(kind),
        flags=[],
        rent_in=ZERO,
        other_income=ZERO,
        umlagen_in=ZERO,
        umlagen_out=ZERO,
        umlagen_net=ZERO,
        interest=ZERO,
        principal_repaid=ZERO,
        running_costs=ZERO,
        cash_out=ZERO,
        taxable_result=None,
        afa=None,
        tax_effect=None,
        net_cash=net_cash,
    )


@pytest.mark.rule
@pytest.mark.parametrize("case", FIXTURE.cases, ids=[c.id for c in FIXTURE.cases])
def test_fixture(case):
    years = [_year(y.year, y.kind, y.net_cash) for y in case.years]
    actual = [y for y in years if y.kind is not YearKind.PROJECTED]
    projected = [y for y in years if y.kind is YearKind.PROJECTED]
    got = rules.series(actual, projected, case.forecast)
    assert [(y.year, y.cumulative, y.forecast) for y in got] == [
        (w.year, w.cumulative, w.forecast) for w in case.expect.years
    ]
    assert [y.net_cash for y in got] == [y.net_cash for y in years]  # the year's own figure
    assert rules.break_even(got, case.paid_in) == case.expect.break_even_year
    running = [y.year for y in actual if y.kind is YearKind.ACTUAL_PARTIAL]
    forecast = {running[0]: case.forecast} if running and case.forecast is not None else None
    flows = year_cash_flows(years, uuid.uuid4(), forecast)
    assert [f.amount for f in flows] == case.expect.cash_flows
    assert [f.on for f in flows] == [date(y.year, 12, 31) for y in years]
    assert sum((y.net_cash for y in actual), ZERO) == case.expect.cash_back


def test_running_forecast_needs_the_running_year_still_running():
    """No forecast without an actual year of today's still running."""
    closed = [_year(2025, "actual", Decimal("1.00"))]
    assert running_forecast(None, {}, date(2026, 6, 1), closed) is None  # type: ignore[arg-type]
    assert running_forecast(None, {}, date(2026, 6, 1), []) is None  # type: ignore[arg-type]


@pytest.mark.rule
@pytest.mark.parametrize("case", FIXTURE.running_cash, ids=[c.id for c in FIXTURE.running_cash])
def test_running_cash(case):
    """§7.29 (f) 2: the forecast as the sale counts it; on 1 Jan the year so far plus it is the
    year the projection had on 31 Dec."""
    months = months_left(case.today, case.first_month)
    upkeep, tax, total = running_cash(
        case.cash, case.upkeep_per_year, months, case.effect_with, case.effect_actual
    )
    want = case.expect
    assert (months, upkeep, tax, total) == (want.months, want.upkeep, want.tax, want.running_cash)
    if case.actual_net_cash is not None and case.projected_net_cash is not None:
        assert abs(case.actual_net_cash + total - case.projected_net_cash) <= Decimal("0.01")
