"""rules/performance/money_weighted against tests/fixtures/phase10/money_weighted.yaml (phase 10
§7.16 (a), D327)."""

from datetime import date
from decimal import Decimal

import fixture_models_phase10 as phase10
import pytest

from hausbuch.rules.performance.money_weighted import Flow, NoPercent, money_weighted
from hausbuch.schemas.performance import PropertyPayback

CASES = phase10.load("money_weighted").cases


@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_fixture(case):
    flows = [Flow(day=f.day, amount=f.amount, until=f.until) for f in case.flows]
    got = money_weighted(flows, case.gain, case.today)
    assert (None if got.percent is None else str(got.percent)) == case.expect.percent
    assert got.average == case.expect.average
    assert (None if got.no_percent is None else got.no_percent.value) == case.expect.no_percent


def test_percent_travels_as_one_decimal_string():
    """The percent is a SignedPercent on the wire: a one-place decimal string, never a number."""
    got = money_weighted(
        [Flow(date(2026, 1, 1), Decimal("1000.00"))], Decimal("-0.01"), date(2026, 6, 1)
    )
    assert str(got.percent) == "0.0"  # half-up of −0.001 %, never „-0.0“
    dumped = PropertyPayback.model_validate(
        {
            "property_id": "00000000-0000-0000-0000-000000000001",
            "label": "A",
            "paid_in": "1.00",
            "money_weighted_percent": got.percent,
        }
    ).model_dump(mode="json")
    assert dumped["money_weighted_percent"] == "0.0"


def test_too_large_a_percent_is_left_out():
    got = money_weighted(
        [Flow(date(2026, 1, 1), Decimal("0.01"))], Decimal("10000000.00"), date(2026, 6, 1)
    )
    assert got.percent is None and got.no_percent is NoPercent.OUT_OF_RANGE


def test_no_flows_is_not_invested():
    got = money_weighted([], Decimal("0.00"), date(2026, 6, 1))
    assert got.percent is None and got.no_percent is NoPercent.NOT_INVESTED
