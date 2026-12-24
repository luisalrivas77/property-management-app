"""Unit tests for household_events._above cent-exact split allocation."""

from decimal import Decimal
from types import SimpleNamespace

from hausbuch.schemas.plan import InvestmentSplit, PlanClass
from hausbuch.services.household_events import _above


def _above_with(to_invest: str, months: int, depot: str, crypto: str):
    plan = SimpleNamespace(
        newest_closed="2026-10",
        investment_split=SimpleNamespace(
            shares=InvestmentSplit(depot=Decimal(depot), crypto=Decimal(crypto))
        ),
    )
    parts = SimpleNamespace(
        reserve=SimpleNamespace(
            amount=Decimal(to_invest) + Decimal("10000.00"), target=Decimal("10000.00")
        )
    )
    levers = SimpleNamespace(above_target_months=months)
    return _above(plan, parts, levers, Decimal("0.00"))


def test_fifty_fifty_odd_cent_split_sums_to_per_month():
    got = _above_with("6176.83", 1, "50", "50")
    assert got.per_month == Decimal("6176.83")
    assert got.by_class == {
        PlanClass.DEPOT: Decimal("3088.42"),
        PlanClass.CRYPTO: Decimal("3088.41"),
    }
    assert sum(got.by_class.values(), Decimal("0.00")) == got.per_month


def test_single_class_gets_exact_per_month():
    got = _above_with("1000.01", 3, "100", "0")
    assert got.per_month == Decimal("333.34")
    assert got.by_class == {PlanClass.DEPOT: Decimal("333.34")}
