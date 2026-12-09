"""„Letzte Mieten“ in a tenancy's panel (phase 10 §7.41 (d), D584): per month what came in for
the tenancy (its confirmed rent and Pauschale or prepayment allocations, never a line excluded as
a duplicate) against what its rent schedule asked. Three statements: the tenancy, its schedule,
the month sums. The figures are code's (principle 1); the screen only shows them."""

from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection, Date, cast, func, select

from hausbuch.db.tables import allocation as allocation_table
from hausbuch.db.tables import transaction as transaction_table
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
    month = cast(func.date_trunc("month", day), Date).label("month")
    sums = conn.execute(
        select(month, func.sum(a.c.amount))
        .select_from(a.join(t, t.c.id == a.c.transaction_id))
        .where(
            a.c.tenancy_id == tenancy_id,
            a.c.status == "confirmed",
            a.c.category.in_([c.value for c in RENT_CATEGORIES]),
            t.c.excluded_as_duplicate_of.is_(None),
            day >= first,
            day < _month_back(last, -1),
        )
        .group_by(month)
    ).all()
    received = {row[0]: Decimal(row[1]) for row in sums}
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
