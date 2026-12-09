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
from hausbuch.services.tenancy_rents import tenancy_recent_rents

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
