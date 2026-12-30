"""Pending until hausbuch.rules.rent exists; then these must pass unchanged."""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID

import pytest
from fixture_models import RentFixture, load

from hausbuch.schemas.enums import RentChangeReason
from hausbuch.schemas.tenancy import RentScheduleEntry

rules = pytest.importorskip("hausbuch.rules.rent", reason="phase 1 rule not implemented")
FX = load("rent_at")
assert isinstance(FX, RentFixture)


@pytest.mark.rule
@pytest.mark.parametrize(
    ("rows", "case"),
    [(FX.rows, c) for c in FX.cases] + [(FX.tie_break.rows, c) for c in FX.tie_break.cases],
    ids=lambda v: getattr(v, "id", ""),
)
def test_rent_at(rows, case):
    row = rules.rent_at(FX.entries(rows), case.at)
    assert (row.id if row else None) == case.expect


def _entry(
    n: int,
    effective_from: date,
    cold_rent: str,
    *,
    reason: RentChangeReason = RentChangeReason.RENT_INCREASE,
    supersedes: int | None = None,
    costs: str = "100.00",
    recorded_hour: int = 12,
) -> RentScheduleEntry:
    return RentScheduleEntry(
        id=UUID(int=n),
        workspace_id=UUID(int=999),
        tenancy_id=UUID(int=888),
        effective_from=effective_from,
        cold_rent=Decimal(cold_rent),
        operating_costs_prepayment=Decimal(costs),
        reason=reason,
        supersedes_id=UUID(int=supersedes) if supersedes is not None else None,
        recorded_at=datetime(2025, 1, 1, recorded_hour, 0, tzinfo=UTC),
    )


@pytest.mark.rule
def test_active_rent_rows_and_rent_at_drop_superseded_and_withdrawn():
    initial = _entry(1, date(2025, 1, 1), "900.00", reason=RentChangeReason.INITIAL)
    middle = _entry(2, date(2025, 7, 1), "950.00", reason=RentChangeReason.RENT_INCREASE)
    future = _entry(3, date(2026, 1, 1), "1050.00", reason=RentChangeReason.STAFFEL_STEP)
    future_corr = _entry(
        4,
        date(2026, 1, 1),
        "1070.00",
        reason=RentChangeReason.CORRECTION,
        supersedes=3,
        recorded_hour=13,
    )
    withdraw_middle = _entry(
        5,
        date(2025, 7, 1),
        "950.00",
        reason=RentChangeReason.WITHDRAWN,
        supersedes=2,
        recorded_hour=14,
    )
    withdraw_future = _entry(
        6,
        date(2026, 1, 1),
        "1070.00",
        reason=RentChangeReason.WITHDRAWN,
        supersedes=4,
        recorded_hour=15,
    )

    rows = [initial, middle, future, future_corr, withdraw_middle, withdraw_future]
    assert rules.active_rent_rows(rows) == [initial]
    assert rules.rent_at(rows, date(2025, 7, 1)) == initial
    assert rules.rent_at(rows, date(2026, 2, 1)) == initial

    # Only withdrawing the future increase leaves the middle row in force.
    without_future = [initial, middle, future, future_corr, withdraw_future]
    assert rules.active_rent_rows(without_future) == [initial, middle]
    assert rules.rent_at(without_future, date(2025, 7, 1)) == middle
    assert rules.rent_at(without_future, date(2026, 2, 1)) == middle

    # Only withdrawing the middle row leaves the initial and corrected future rows.
    without_middle = [initial, middle, future, future_corr, withdraw_middle]
    assert rules.active_rent_rows(without_middle) == [initial, future_corr]
    assert rules.rent_at(without_middle, date(2025, 7, 1)) == initial
    assert rules.rent_at(without_middle, date(2026, 2, 1)) == future_corr
