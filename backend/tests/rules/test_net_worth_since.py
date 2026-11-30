"""Phase 10 §7.14 (mockup 34 B2b): the net worth card's chip „seit <Monat>“, GET /health's
`net_worth_since`, from the month-end series: the newest total less the first, from three
month-ends with a total on; a gap in between does not count as one."""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from hausbuch.rules.health.figures import series
from hausbuch.schemas.health import RunTotals
from hausbuch.services.health import net_worth_since


def _run(month_end: date, total: str) -> RunTotals:
    return RunTotals(
        net_worth_run_id=uuid4(),
        month_end=month_end,
        created_at=datetime(2026, 11, 1, tzinfo=UTC),
        total=Decimal(total),
    )


def test_three_month_ends_give_the_change_since_the_first():
    points = series(
        [
            _run(date(2026, 3, 31), "58400.00"),
            _run(date(2026, 4, 30), "60100.00"),
            _run(date(2026, 5, 31), "77800.00"),
        ],
        [],
    )
    got = net_worth_since(points)
    assert got is not None
    assert (got.from_month_end, got.to_month_end) == (date(2026, 3, 31), date(2026, 5, 31))
    assert got.change == Decimal("19400.00")


def test_two_month_ends_give_none_and_a_gap_does_not_count():
    two = series([_run(date(2026, 3, 31), "1.00"), _run(date(2026, 4, 30), "2.00")], [])
    assert net_worth_since(two) is None
    # March and May stored, April a gap point without a total: two totals, so still None.
    gap = series([_run(date(2026, 3, 31), "1.00"), _run(date(2026, 5, 31), "2.00")], [])
    assert len(gap) == 3 and net_worth_since(gap) is None
    assert net_worth_since([]) is None


def test_a_loss_since_the_first_is_negative():
    points = series(
        [
            _run(date(2026, 3, 31), "80000.00"),
            _run(date(2026, 5, 31), "79000.00"),
            _run(date(2026, 6, 30), "70000.50"),
        ],
        [],
    )
    got = net_worth_since(points)
    assert got is not None and got.change == Decimal("-9999.50")
    assert got.from_month_end == date(2026, 3, 31)
