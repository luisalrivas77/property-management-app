"""„Letzte Mieten“ (phase 10 §7.41 (d), D584): services/tenancy_rents.tenancy_recent_rents, per
month what came in for the tenancy against what its rent schedule asked. Invented tenancy,
IBANs and amounts (the World of tests/db/matching_support.py)."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from db.db_support import TEST_IBAN_KEY
from db.matching_support import TENANT_IBAN, World

from hausbuch.schemas.tenancy import RecentRent
from hausbuch.services import matching
from hausbuch.services.errors import NotFoundError
from hausbuch.services.tenancy_rents import rent_months, tenancy_recent_rents

pytestmark = pytest.mark.db


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0])


def _paid(world: World, on: date, amount: str = "1280.00") -> None:
    tx = world.line(on, amount, iban=TENANT_IBAN, purpose="Miete")
    world.cmd(matching.match_line, tx, iban_key=TEST_IBAN_KEY, ai_available=False)


def test_the_last_months_newest_first_with_what_came_in_and_what_was_due(world):
    tenancy = world.tenancy(start=date(2024, 1, 1))  # 1.050 € cold + 230 € prepayment
    for on in (date(2024, 1, 3), date(2024, 3, 4)):
        _paid(world, on)

    got = world.query(tenancy_recent_rents, tenancy, today=date(2024, 4, 20), months=3)

    due = Decimal("1280.00")
    assert got.rows == [
        RecentRent(month=date(2024, 4, 1), received=Decimal("0.00"), due=due, paid_in_full=False),
        RecentRent(month=date(2024, 3, 1), received=due, due=due, paid_in_full=True),
        RecentRent(month=date(2024, 2, 1), received=Decimal("0.00"), due=due, paid_in_full=False),
    ]


def test_no_month_before_the_move_in_and_404_for_an_unknown_tenancy(world):
    tenancy = world.tenancy(start=date(2024, 3, 15))
    got = world.query(tenancy_recent_rents, tenancy, today=date(2024, 4, 2), months=6)
    assert [row.month for row in got.rows] == [date(2024, 4, 1), date(2024, 3, 1)]
    # The move-in month asks the rent in force from the move-in day.
    assert got.rows[1].due == Decimal("1280.00")
    before = world.query(tenancy_recent_rents, tenancy, today=date(2024, 2, 2), months=3)
    assert before.rows == []
    with pytest.raises(NotFoundError):
        world.query(tenancy_recent_rents, uuid4(), today=date(2024, 4, 2))


def test_a_rent_paid_late_in_the_month_counts_for_the_next(world):
    """Phase 10 §7.47 6 (D639, Luis: „Late in the month = next month“): a rent naming no month,
    booked in a month's last 5 calendar days, counts for the next month when that month has no
    rent of its own; the current month's late rent so leaves the current row."""
    tenancy = world.tenancy(start=date(2024, 1, 1))
    for on in (date(2024, 1, 29), date(2024, 2, 27), date(2024, 3, 28)):
        _paid(world, on)

    got = world.query(tenancy_recent_rents, tenancy, today=date(2024, 3, 30), months=3)

    due = Decimal("1280.00")
    assert [(r.month, r.received) for r in got.rows] == [
        (date(2024, 3, 1), due),  # the 27 Feb rent; the 28 Mar one is April's
        (date(2024, 2, 1), due),  # the 29 Jan rent
        (date(2024, 1, 1), Decimal("0.00")),
    ]


def test_a_late_rent_stays_when_the_next_month_has_its_own():
    """D639: the next month's own rent (booked in it outside its last 5 days, or naming it)
    keeps a late rent in its booking month."""
    late, early = date(2024, 2, 27), date(2024, 3, 3)
    amount = Decimal("1280.00")
    assert rent_months([(amount, None, late), (amount, None, early)]) == {
        date(2024, 2, 1): amount,
        date(2024, 3, 1): amount,
    }
    named = [(amount, None, late), (amount, date(2024, 3, 1), date(2024, 2, 20))]
    assert rent_months(named) == {date(2024, 2, 1): amount, date(2024, 3, 1): amount}
    # naming its month, a rent booked late keeps it
    assert rent_months([(amount, date(2024, 2, 1), late)]) == {date(2024, 2, 1): amount}
    # a 30-day month's last 5 days start on the 26th
    assert rent_months([(amount, None, date(2024, 4, 25))]) == {date(2024, 4, 1): amount}
    assert rent_months([(amount, None, date(2024, 4, 26))]) == {date(2024, 5, 1): amount}
