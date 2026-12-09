"""The Immobilien list's card (phase 10 §7.38, D535): per unit the tenancy in force today (else
the next to start) with its rent row, the cold rent and the Pauschalen or prepayments in force
today summed by code (principle 1), and each loan's Restschuld today. One answer for the card,
so the list no longer asks one rent read per tenancy; each table is read once.
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection, select

from hausbuch.db.tables import rent_schedule as rent_table
from hausbuch.db.tables import tenancy as tenancy_table
from hausbuch.rules.errors import RuleError
from hausbuch.rules.rent import rent_at
from hausbuch.schemas.enums import EntityType, OperatingCostsTerms
from hausbuch.schemas.property import CardLoan, CardTenancyRent, PropertyCardFigures, RentRowFigures
from hausbuch.schemas.tenancy import RentScheduleEntry

from .errors import NotFoundError
from .loans import balance_on, list_loans
from .properties import get_property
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
    for loan in list_loans(conn, property_id):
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
    )
