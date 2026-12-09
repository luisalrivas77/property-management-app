"""The Immobilien list's card (phase 10 §7.38, D535): per unit the tenancy in force today (else
the next to start) with its rent row, the cold rent and the Pauschalen or prepayments in force
today summed by code (principle 1), and each loan's Restschuld today. One answer for the card,
so the list no longer asks one rent read per tenancy; each table is read once.

The flat's „Überschuss im Monat“ (phase 10 §7.41 (b), D579): today's month as the running
year's forecast expects it (rules/performance/rest_of_year.month_plan), from the same kept
draft facts GET …/performance/actuals reads (services.tax.draft_facts with today's year and
day), so with nothing of the month paid yet it equals that forecast's rows of the month.

Since §7.43 (b) (D605, amending D579) the card's main figure is `month_average`: the running
year's net cash as GET …/performance/actuals serves it (services.performance
.running_year_net_cash) ÷ 12; `month_plan` stays on the card as the detail „Diesen Monat
erwartet“. The household's tax inputs it needs (the owners, the income inputs, the return
inputs) are workspace-wide: GET /properties/page reads them once for every flat (`TaxInputs`).
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection, select

from hausbuch.db.tables import rent_schedule as rent_table
from hausbuch.db.tables import tenancy as tenancy_table
from hausbuch.rules.errors import RuleError
from hausbuch.rules.performance.rest_of_year import month_plan_of
from hausbuch.rules.rent import rent_at
from hausbuch.rules.tax.rounding import cents
from hausbuch.schemas.enums import EntityType, OperatingCostsTerms
from hausbuch.schemas.loan import Loan
from hausbuch.schemas.property import (
    CardLoan,
    CardMonthPlan,
    CardTenancyRent,
    CardYearAverage,
    PropertyCardFigures,
    RentRowFigures,
)
from hausbuch.schemas.tenancy import RentScheduleEntry

from .errors import NotFoundError
from .income_inputs import income_facts, owner_profiles
from .loans import balance_on, list_loans
from .performance import running_year_net_cash
from .properties import get_property
from .return_inputs import tax_contexts
from .tax import draft_facts
from .units import list_units

ZERO = Decimal("0.00")


@dataclass(frozen=True)
class TaxInputs:
    """The household's inputs of the year's tax effect (as performance_actuals reads them),
    read once per request and handed to every flat's card."""

    owners: list
    inputs: list
    contexts: object


def tax_inputs(conn: Connection) -> TaxInputs:
    return TaxInputs(owner_profiles(conn), income_facts(conn), tax_contexts(conn))


def property_card(
    conn: Connection,
    property_id: UUID,
    *,
    today: date,
    household: TaxInputs | None = None,
) -> PropertyCardFigures:
    """NotFoundError for an unknown property (or one of another workspace). `household`: the
    tax inputs read once by the caller (GET /properties/page), else read here."""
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
        **_month_figures(conn, property_id, stored, today, household),
    )


def _month_figures(
    conn: Connection,
    property_id: UUID,
    stored: list[Loan],
    today: date,
    household: TaxInputs | None,
) -> dict:
    """D579: today's month of the forecast's bases; None when there is none (before the
    handover, after the sale) or a loan's terms never amortise (the loan page says why).
    D605: the running year's monthly average, None where the month plan is None or the year's
    figure cannot be counted (no rule set or tariff file for the year)."""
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
    inputs = household if household is not None else tax_inputs(conn)
    try:
        year = running_year_net_cash(
            facts, terms, today, inputs.owners, inputs.inputs, inputs.contexts
        )
    except RuleError:
        return {"month_plan": plan, "month_average": None}
    average = CardYearAverage(year=today.year, year_net_cash=year, per_month=cents(year / 12))
    return {"month_plan": plan, "month_average": average}
