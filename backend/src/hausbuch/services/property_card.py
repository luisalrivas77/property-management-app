"""The Immobilien list's card (phase 10 §7.38, D535): per unit the tenancy in force today (else
the next to start) with its rent row, the cold rent and the Pauschalen or prepayments in force
today summed by code (principle 1), and each loan's Restschuld today. One answer for the card,
so the list no longer asks one rent read per tenancy; each table is read once.

The flat's „Überschuss im Monat“ (phase 10 §7.41 (b), D579): today's month as the running
year's forecast expects it (rules/performance/rest_of_year.month_plan), from the same kept
draft facts GET …/performance/actuals reads (services.tax.draft_facts with today's year and
day), so with nothing of the month paid yet it equals that forecast's rows of the month.

Since §7.43 (b) (D605 and D607, amending D579) the card's main figure is `month_average`: the
running year's cash before the tax effect (services.performance.running_year_cash, on the
basis of `month_plan`) ÷ the months the flat is held in the year; `month_plan` stays on the
card as the detail „Diesen Monat erwartet“. Both come from the same draft facts and loans the
card already reads: no read of their own.

§7.46 (5), D632: the average's months start with the first whole month held; until that month
has begun the card serves `average_starts` instead of an average.
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection, select

from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import rent_schedule as rent_table
from hausbuch.db.tables import tenancy as tenancy_table
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.rules.errors import RuleError
from hausbuch.rules.performance import average_parts
from hausbuch.rules.performance.rest_of_year import month_plan_of
from hausbuch.rules.rent import rent_at
from hausbuch.rules.tax.rounding import cents
from hausbuch.schemas.enums import EntityType, OperatingCostsTerms
from hausbuch.schemas.loan import Loan
from hausbuch.schemas.property import (
    AverageBooking,
    AveragePart,
    AveragePartKey,
    CardLoan,
    CardMonthPlan,
    CardTenancyRent,
    CardYearAverage,
    PropertyCardFigures,
    RentRowFigures,
)
from hausbuch.schemas.tenancy import RentScheduleEntry

from .errors import NotFoundError
from .loans import balance_on, list_loans
from .performance import first_full_month, running_year
from .properties import get_property
from .tax import draft_facts
from .units import list_units

ZERO = Decimal("0.00")


def property_card(conn: Connection, property_id: UUID, *, today: date) -> PropertyCardFigures:
    """NotFoundError for an unknown property (or one of another workspace)."""
    if get_property(conn, property_id) is None:
        raise NotFoundError(EntityType.PROPERTY, property_id)
    units = list_units(conn, property_id)
    unit_ids = [u.id for u in units]
    tenancies = (
        conn.execute(
            select(
                tenancy_table.c.id,
                tenancy_table.c.unit_id,
                tenancy_table.c.start_date,
                tenancy_table.c.end_date,
                tenancy_table.c.operating_costs_terms,
            )
            .where(tenancy_table.c.unit_id.in_(unit_ids))
            .order_by(tenancy_table.c.start_date, tenancy_table.c.id)
        ).all()
        if unit_ids
        else []
    )
    shown = []  # (tenancy row, upcoming), in unit order
    for unit in units:
        mine = [t for t in tenancies if t.unit_id == unit.id]
        running = next(
            (
                t
                for t in mine
                if t.start_date <= today and (t.end_date is None or t.end_date >= today)
            ),
            None,
        )
        if running is not None:
            shown.append((running, False))
            continue
        upcoming = next((t for t in mine if t.start_date > today), None)
        if upcoming is not None:
            shown.append((upcoming, True))

    rows: dict[UUID, list[RentScheduleEntry]] = defaultdict(list)
    if shown:
        for r in conn.execute(
            select(rent_table).where(rent_table.c.tenancy_id.in_([t.id for t, _ in shown]))
        ):
            rows[r.tenancy_id].append(RentScheduleEntry.model_validate(dict(r._mapping)))

    cards: list[CardTenancyRent] = []
    cold = ZERO
    costs = ZERO
    for tenancy, upcoming in shown:
        entry = rent_at(rows[tenancy.id], tenancy.start_date if upcoming else today)
        figures = (
            None
            if entry is None
            else RentRowFigures(
                cold_rent=entry.cold_rent,
                operating_costs_prepayment=entry.operating_costs_prepayment,
            )
        )
        cards.append(
            CardTenancyRent(
                tenancy_id=tenancy.id, unit_id=tenancy.unit_id, upcoming=upcoming, rent=figures
            )
        )
        if upcoming or figures is None:
            continue
        cold += figures.cold_rent
        if tenancy.operating_costs_terms != OperatingCostsTerms.INCLUDED.value:
            costs += figures.operating_costs_prepayment

    loans = []
    stored = list_loans(conn, property_id)
    for loan in stored:
        try:
            balance = balance_on(loan.terms, today)
        except RuleError:  # terms that never amortise: the loan page says why
            balance = None
        loans.append(
            CardLoan(
                loan_id=loan.id,
                lender=loan.lender,
                balance_today=balance,
                fixed_until=loan.terms.fixed_until,
            )
        )
    return PropertyCardFigures(
        property_id=property_id,
        as_of=today,
        tenancies=cards,
        cold_rent_today=cold,
        operating_costs_today=costs,
        loans=loans,
        **_month_figures(conn, property_id, stored, today),
    )


def _month_figures(
    conn: Connection,
    property_id: UUID,
    stored: list[Loan],
    today: date,
) -> dict:
    """D579: today's month of the forecast's bases; None when there is none (before the
    handover, after the sale) or a loan's terms never amortise (the loan page says why).
    D607: the running year's monthly average before tax, over the months held, None
    where the month plan is None. D632: from the first whole month held; before it has begun,
    `average_starts` (its 1st) and no average."""
    facts = draft_facts(conn, property_id, tax_year=today.year, today=today)
    terms = {loan.id: loan.terms for loan in stored}
    try:
        got = month_plan_of(facts, terms, today)
    except RuleError:
        return {"month_plan": None, "month_average": None}
    if got is None:
        return {"month_plan": None, "month_average": None}
    plan = CardMonthPlan(
        month=today.replace(day=1),
        rent_in=got.rent_in,
        umlagen_in=got.umlagen_in,
        loan_payments=got.loan_payments,
        other_costs=got.other_costs,
        net_cash=got.net_cash,
    )
    prop = facts.property
    starts = first_full_month(prop.purchase_date)
    if starts > today:
        return {"month_plan": plan, "month_average": None, "average_starts": starts}
    try:
        got_year = running_year(facts, terms, today)
    except RuleError:
        return {"month_plan": plan, "month_average": None}
    if got_year is None:
        return {"month_plan": plan, "month_average": None}
    year, first, last, parts = got_year
    ended = prop.ownership_ended_on
    months = last - first + 1
    average = cents(year / months)
    average_card = CardYearAverage(
        year=today.year,
        year_net_cash=year,
        from_month=first,
        through_month=last,
        months=months,
        per_month=average,
        handover=prop.purchase_date if prop.purchase_date.year == today.year else None,
        ownership_end=ended if ended is not None and ended.year == today.year else None,
        parts=_parts(conn, parts, months, average),
    )
    return {"month_plan": plan, "month_average": average_card}


def _parts(
    conn: Connection, parts: list[average_parts.Part], months: int, average: Decimal
) -> list[AveragePart]:
    """§7.47 8 (D641): the rows behind the average, each with its booked rows, their bank
    lines' account and counterparty read in one query."""
    ids = sorted({a.transaction_id for p in parts for a in p.lines if a.transaction_id}, key=str)
    lines = {}
    if ids:
        t, acc = transaction_table.c, account_table.c
        lines = {
            r.id: r
            for r in conn.execute(
                select(t.id, t.account_id, acc.label, t.counterparty_name)
                .join(account_table, acc.id == t.account_id)
                .where(t.id.in_(ids))
            )
        }
    monthly = average_parts.per_month([p.year_amount for p in parts], months, average)
    out = []
    for part, each in zip(parts, monthly, strict=True):
        bookings = []
        for a in sorted(part.lines, key=lambda a: (a.booking_date, str(a.allocation_id))):
            line = lines.get(a.transaction_id) if a.transaction_id else None
            bookings.append(
                AverageBooking(
                    allocation_id=a.allocation_id,
                    transaction_id=a.transaction_id,
                    account_id=line.account_id if line else None,
                    account_label=line.label if line else None,
                    booking_date=a.booking_date,
                    counterparty=line.counterparty_name if line else None,
                    category=a.category,
                    amount=a.amount,
                )
            )
        out.append(
            AveragePart(
                key=AveragePartKey(part.key),
                year_amount=part.year_amount,
                booked=part.booked,
                forecast=part.forecast,
                per_month=each,
                bookings=bookings,
            )
        )
    return out
