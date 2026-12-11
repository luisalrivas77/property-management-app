"""„Letzte Mieten“ in a tenancy's panel (phase 10 §7.41 (d), D584): per month what came in for
the tenancy (its confirmed rent and Pauschale or prepayment allocations, never a line excluded as
a duplicate) against what its rent schedule asked. Three statements: the tenancy, its schedule,
the month sums. The figures are code's (principle 1); the screen only shows them."""

import calendar
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection, func, select

from hausbuch.db.tables import allocation as allocation_table
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.rules.periods import service_period
from hausbuch.rules.rent import rent_at
from hausbuch.schemas.enums import EntityType, OperatingCostsTerms
from hausbuch.schemas.tenancy import RecentRent, TenancyRecentRents
from hausbuch.services.errors import NotFoundError
from hausbuch.services.tenancies import get_tenancy, list_rent_schedule
from hausbuch.services.tenant_iban import RENT_CATEGORIES

ZERO = Decimal("0.00")


def _month_back(month: date, n: int) -> date:
    index = month.year * 12 + month.month - 1 - n
    return date(index // 12, index % 12 + 1, 1)


LATE_DAYS = 5  # §7.47 6 (D639): a rent booked in a month's last 5 calendar days


def _late(on: date) -> bool:
    return on.day > calendar.monthrange(on.year, on.month)[1] - LATE_DAYS


def _named(row) -> date | None:
    """The service month a rent stands for unless it names none: a rent's period defaults to
    its booking month (rules.periods.service_period, recurring), so a period that is the
    booking month while the text names no month is none (D639)."""
    start = row.service_period_start
    if start is None:
        return None
    if start == row.booking_date.replace(day=1) and (
        service_period(row.purpose or "", row.booking_date, False) is None
    ):
        return None
    return start


def rent_months(rows: list[tuple[Decimal, date | None, date]]) -> dict[date, Decimal]:
    """Phase 10 §7.47 6 (D639, Luis: „Late in the month = next month“): per month (its 1st)
    the rents received, from (amount, service month start or None, booking day). A rent with a
    service month counts for it; one without, booked in the last 5 calendar days of a month,
    counts for the next month when that month has no rent of its own (one with that service
    month, or booked in it outside its last 5 days); every other rent for its booking month.
    „Letzte Mieten“ only: Anlage V, the rent-due reminders and the forecast keep their months."""
    own: set[date] = set()
    for _, service, booked in rows:
        if service is not None:
            own.add(service.replace(day=1))
        elif not _late(booked):
            own.add(booked.replace(day=1))
    out: dict[date, Decimal] = {}
    for amount, service, booked in rows:
        month = (service or booked).replace(day=1)
        if service is None and _late(booked):
            following = _month_back(month, -1)
            if following not in own:
                month = following
        out[month] = out.get(month, ZERO) + amount
    return out


def tenancy_recent_rents(
    conn: Connection, tenancy_id: UUID, *, today: date, months: int = 3
) -> TenancyRecentRents:
    tenancy = get_tenancy(conn, tenancy_id)
    if tenancy is None:
        raise NotFoundError(EntityType.TENANCY, tenancy_id)
    last = today.replace(day=1)
    if tenancy.end_date is not None and tenancy.end_date < last:
        last = tenancy.end_date.replace(day=1)
    first = max(_month_back(last, months - 1), tenancy.start_date.replace(day=1))
    if first > last:
        return TenancyRecentRents(rows=[])
    schedule = list_rent_schedule(conn, tenancy_id)
    a, t = allocation_table, transaction_table
    day = func.coalesce(a.c.service_period_start, t.c.booking_date)
    # one read: a month before the first shown (its late rent may be the first's) and one
    # after the last (whether it has a rent of its own)
    found = conn.execute(
        select(a.c.amount, a.c.service_period_start, t.c.booking_date, t.c.purpose)
        .select_from(a.join(t, t.c.id == a.c.transaction_id))
        .where(
            a.c.tenancy_id == tenancy_id,
            a.c.status == "confirmed",
            a.c.category.in_([c.value for c in RENT_CATEGORIES]),
            t.c.excluded_as_duplicate_of.is_(None),
            day >= _month_back(first, 1),
            day < _month_back(last, -2),
        )
    ).all()
    received = rent_months([(Decimal(r.amount), _named(r), r.booking_date) for r in found])
    included = tenancy.operating_costs_terms is OperatingCostsTerms.INCLUDED
    rows = []
    current = last
    while current >= first:
        # The move-in month asks the row in force from the move-in day (a lease starting mid-month).
        entry = rent_at(schedule, max(current, tenancy.start_date))
        due = (
            None
            if entry is None
            else entry.cold_rent + (ZERO if included else entry.operating_costs_prepayment)
        )
        got = received.get(current, ZERO).quantize(Decimal("0.01"))
        rows.append(
            RecentRent(
                month=current,
                received=got,
                due=due,
                paid_in_full=due is not None and due > 0 and got >= due,
            )
        )
        current = _month_back(current, 1)
    return TenancyRecentRents(rows=rows)
