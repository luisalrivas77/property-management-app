"""Business trips (docs/phases/phase-4b.md §16, D397–D403): the year's „Dienstreisen“ bookings,
the trips proposed from them and the current trip rows with their figures, for
GET /business-trips. Writes go through services/return_inputs.create_input (kind
`business_trip`), which also refuses a booking another trip names.

One read per table: the year's Dienstreisen lines with their accounts' owners (two queries),
the current business_trip rows (one query), and the bookings a row names outside the year (one
query, only when there are any). The figures are rules/tax/anlage_n/trips.py's, the proposals
rules/tax/business_trips.py's.
"""

from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection, select

from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import account_ownership as ownership_table
from hausbuch.db.tables import allocation as allocation_table
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.rules.tax.anlage_n._base import rules_for
from hausbuch.rules.tax.anlage_n.trips import trip_result
from hausbuch.rules.tax.business_trips import trip_proposals
from hausbuch.schemas.allocation import AllocationCategory, AllocationStatus
from hausbuch.schemas.business_trips import (
    BusinessTrips,
    BusinessTripView,
    TripLine,
    TripPayment,
    TripProposal,
)
from hausbuch.schemas.employment import BusinessTripFact, ReturnInputFact
from hausbuch.schemas.enums import AccountPurpose, ReturnInputKind

from .return_inputs import list_return_inputs

CODE = AllocationCategory.HH_BUSINESS_TRAVEL


def _lines_query():
    a, t, acc = allocation_table.c, transaction_table.c, account_table.c
    return (
        select(a.id, a.amount, t.booking_date, t.counterparty_name, t.purpose, t.account_id)
        .join(transaction_table, t.id == a.transaction_id)
        .join(account_table, acc.id == t.account_id)
        .where(
            a.category == CODE.value,
            a.status == AllocationStatus.CONFIRMED.value,
            acc.purpose == AccountPurpose.PRIVATE.value,
            t.excluded_as_duplicate_of.is_(None),
        )
    )


def trip_lines(
    conn: Connection, *, tax_year: int | None = None, ids: set[UUID] | None = None
) -> list[TripLine]:
    """The confirmed Dienstreisen allocations on private accounts, of a booking year or by id,
    with their accounts' current owners; a duplicate line is left out."""
    t, a = transaction_table.c, allocation_table.c
    query = _lines_query()
    if tax_year is not None:
        query = query.where(
            t.booking_date >= date(tax_year, 1, 1), t.booking_date <= date(tax_year, 12, 31)
        )
    if ids is not None:
        query = query.where(a.id.in_(sorted(ids, key=str)))
    rows = conn.execute(query.order_by(t.booking_date, a.id)).all()
    if not rows:
        return []
    o = ownership_table.c
    owners: dict[UUID, list[UUID]] = {}
    for account_id, owner_id in conn.execute(
        select(o.account_id, o.owner_id).where(
            o.account_id.in_({r.account_id for r in rows}), o.superseded_by.is_(None)
        )
    ):
        owners.setdefault(account_id, []).append(owner_id)
    return [
        TripLine(
            allocation_id=r.id,
            booking_date=r.booking_date,
            amount=r.amount,
            payee=r.counterparty_name,
            purpose=r.purpose,
            owner_ids=sorted(owners.get(r.account_id, []), key=str),
        )
        for r in rows
    ]


def _payment(line: TripLine) -> TripPayment:
    return TripPayment(
        allocation_id=line.allocation_id,
        booking_date=line.booking_date,
        amount=line.amount,
        payee=line.payee,
    )


def unassigned_trips(conn: Connection, tax_year: int) -> list[TripProposal]:
    """Phase 10 §7.46 (2), D629: the trips proposed from the year's „Dienstreisen“ bookings that
    no current trip names (any year's trip may name a line), for the guide's to-do. The same
    two reads as GET /business-trips' proposals, without the trips' figures."""
    every = list_return_inputs(conn, kind=ReturnInputKind.BUSINESS_TRIP)
    taken = {
        i for r in every if isinstance(r.value, BusinessTripFact) for i in r.value.booking_ids()
    }
    return trip_proposals(trip_lines(conn, tax_year=tax_year), taken).proposals


def business_trips(conn: Connection, tax_year: int) -> BusinessTrips:
    """GET /business-trips: the year's current trips of every owner with the rule's figures,
    the trips proposed from the open bookings, the paybacks no trip took, and every booking
    they name (date, amount, payee; never the purpose). RuleError tax.no_rule_set before the
    first Anlage N rule set."""
    rs = rules_for(tax_year)
    every = list_return_inputs(conn, kind=ReturnInputKind.BUSINESS_TRIP)
    taken = {
        i for r in every if isinstance(r.value, BusinessTripFact) for i in r.value.booking_ids()
    }
    rows = [r for r in every if r.tax_year == tax_year]
    lines = trip_lines(conn, tax_year=tax_year)
    proposed = trip_proposals(lines, taken)
    views = []
    for row in rows:
        fact = ReturnInputFact.model_validate(
            row.model_dump(exclude={"workspace_id", "recorded_at", "recorded_by"})
        )
        result = trip_result(fact, tax_year, rs)
        views.append(BusinessTripView(row=row, detail=result.detail, warnings=result.warnings))
    named = {i for r in rows for i in r.value.booking_ids()}  # type: ignore[union-attr]
    by_id = {x.allocation_id: x for x in lines}
    missing = named - set(by_id)
    if missing:
        by_id |= {x.allocation_id: x for x in trip_lines(conn, ids=missing)}
    shown = named | {c.allocation_id for p in proposed.proposals for c in p.costs}
    shown |= {i for p in proposed.proposals for i in p.reimbursement_allocation_ids}
    shown |= set(proposed.unpaired_credits)
    payments = sorted(
        (_payment(by_id[i]) for i in shown if i in by_id and i is not None),
        key=lambda p: (p.booking_date, str(p.allocation_id)),
    )
    return BusinessTrips(
        tax_year=tax_year,
        trips=views,
        proposals=proposed.proposals,
        unpaired_credits=proposed.unpaired_credits,
        payments=payments,
        deductible=sum((v.detail.deductible for v in views), Decimal("0.00")),
    )
