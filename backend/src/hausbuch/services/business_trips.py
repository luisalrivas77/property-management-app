"""Business trips (docs/phases/phase-4b.md §16, D397–D403): the year's „Dienstreisen“ bookings,
the trips proposed from them and the current trip rows with their figures, for
GET /business-trips. Writes go through services/return_inputs.create_input (kind
`business_trip`), which also refuses a booking another trip names.

One read per table: the year's Dienstreisen lines with their accounts' owners (two queries),
the current business_trip rows (one query), the rows of the lines the trips name (one query,
`resolve_bookings`, only when a trip names one), and the bookings a row names outside the year
(one query, only when there are any). The figures are rules/tax/anlage_n/trips.py's, the
proposals rules/tax/business_trips.py's.

A trip follows its bookings (phase 10 §7.46 (2), review of PR #1043): a changed answer on a
line supersedes its rows with new ids (services/allocations.record_set, each new row naming an
old one in `supersedes_id`), so a booking a trip names stands for the current „Dienstreisen“
rows its chain leads to on the same transaction: itself while it is one, its successors that
are one after a change, none when the line was booked away (gone: the cost counts nothing, the
trip says so with anlage_n.trip_booking_gone). The chain is positional (row i of a new set
names old row i, extra rows the last old one), so a booking whose chain reaches no Dienstreisen
row falls back to the Dienstreisen rows of its transaction no trip takes (by name or by chain,
earlier trips first): a split line merged back, or re-saved in another order, stays the trip's.
A cost on a superseded booking moves to those rows, at most their amount and never above the
cost as saved (`current_trip`), so a split of 300 into 250 Dienstreisen and 50 private counts
250, and so does the trip after the line is merged back to 300 (the difference is the user's to
adjust; the row is taken, no second proposal). The taken set, the figures, the write's checks
and its 409 all read it.
"""

from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection, and_, select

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
from hausbuch.schemas.employment import BusinessTripFact, ReturnInput, ReturnInputFact
from hausbuch.schemas.enums import AccountPurpose, ReturnInputKind

from .return_inputs import list_return_inputs

CODE = AllocationCategory.HH_BUSINESS_TRAVEL

# A booking id → the current „Dienstreisen“ rows it stands for now: (id, signed amount).
Bookings = Mapping[UUID, Sequence[tuple[UUID, Decimal]]]


def _is_trip_line():
    """A confirmed Dienstreisen allocation on a private account, its line no duplicate."""
    a, t, acc = allocation_table.c, transaction_table.c, account_table.c
    return and_(
        a.category == CODE.value,
        a.status == AllocationStatus.CONFIRMED.value,
        acc.purpose == AccountPurpose.PRIVATE.value,
        t.excluded_as_duplicate_of.is_(None),
    )


def _joined(query):
    a, t, acc = allocation_table.c, transaction_table.c, account_table.c
    return query.join(transaction_table, t.id == a.transaction_id).join(
        account_table, acc.id == t.account_id
    )


def _lines_query():
    a, t = allocation_table.c, transaction_table.c
    return _joined(
        select(a.id, a.amount, t.booking_date, t.counterparty_name, t.purpose, t.account_id)
    ).where(_is_trip_line())


class Resolved(dict[UUID, list[tuple[UUID, Decimal]]]):
    """resolve_bookings' answer; `superseded`: the named bookings a changed answer replaced
    (a gone one of these is „keine Dienstreise mehr“: return_input.trip_booking_gone);
    `transaction_of`: every row read → its transaction (the write's twice check)."""

    superseded: frozenset[UUID] = frozenset()
    transaction_of: Mapping[UUID, UUID] = {}


def resolve_bookings(conn: Connection, trips: Iterable[BusinessTripFact]) -> Resolved:
    """Every booking the trips name → the current Dienstreisen rows it stands for (module doc),
    in the order they were written: one query over every allocation row of the transactions
    holding the bookings, the chain walked here. A booking whose chain reaches no row of its
    sign (a payment for a cost, a credit for a payback) takes the rows of that sign on its
    transaction that no trip takes, in the trips' order (earlier trips first); with none, or
    unknown, it maps to [] (gone)."""
    trips = list(trips)
    costs = [c.allocation_id for t in trips for c in t.costs if c.allocation_id is not None]
    paybacks = [i for t in trips for i in t.reimbursement_allocation_ids]
    wanted = sorted({*costs, *paybacks}, key=str)
    if not wanted:
        return Resolved()
    a = allocation_table.c
    held = select(a.transaction_id).where(a.id.in_(wanted))
    rows = conn.execute(
        _joined(
            select(
                a.id,
                a.transaction_id,
                a.supersedes_id,
                a.status,
                a.amount,
                _is_trip_line().label("trip_line"),
            )
        )
        .where(a.transaction_id.in_(held))
        .order_by(a.recorded_at, a.id)
    ).all()
    by_id = {r.id: r for r in rows}
    after: dict[UUID, list[UUID]] = {}
    for r in rows:
        if r.supersedes_id is not None:
            after.setdefault(r.supersedes_id, []).append(r.id)

    def chain(i: UUID) -> list[tuple[UUID, Decimal]]:
        r = by_id.get(i)
        if r is None:
            return []
        if r.status != AllocationStatus.SUPERSEDED.value:
            return [(r.id, r.amount)] if r.trip_line else []
        return [x for s in after.get(i, []) for x in chain(s)]

    now = Resolved((i, chain(i)) for i in wanted)
    now.superseded = frozenset(
        i for i in wanted if i in by_id and by_id[i].status == AllocationStatus.SUPERSEDED.value
    )
    now.transaction_of = {r.id: r.transaction_id for r in rows}
    taken = {*wanted, *(x for found in now.values() for x, _ in found)}
    credit = set(paybacks)
    # §7.47 10 (D643): which trips take each row, by name or by chain, so a split merged back
    # into one row only one trip takes resolves every booking of that trip to it
    takers: dict[UUID, set[int]] = {}
    for n, t in enumerate(trips):
        for i in t.booking_ids():
            for x in {i, *(x for x, _ in now.get(i, []))}:
                takers.setdefault(x, set()).add(n)
    trip_of: dict[UUID, set[int]] = {}
    for n, t in enumerate(trips):
        for i in t.booking_ids():
            trip_of.setdefault(i, set()).add(n)
    # the trips' order, each booking once; only a superseded booking falls back (a current row
    # that is no Dienstreisen line is gone: the line itself was never a trip's)
    for i in dict.fromkeys(i for t in trips for i in t.booking_ids()):

        def fits(amount: Decimal, i: UUID = i) -> bool:
            return amount > 0 if i in credit else amount < 0

        known = by_id.get(i)
        if known is None or known.status != AllocationStatus.SUPERSEDED.value:
            continue
        if any(fits(amount) for _, amount in now[i]):
            continue
        tx = known.transaction_id
        free = [
            (r.id, r.amount)
            for r in rows
            if r.transaction_id == tx
            and r.trip_line
            and r.status != AllocationStatus.SUPERSEDED.value
            and r.id not in taken
            and fits(r.amount)
        ]
        if not free and len(trip_of.get(i, set())) == 1:
            # D643: the line merged back into a row another booking of this trip already
            # stands for, and no other trip takes: the trip follows it (current_trip keeps each
            # cost as saved on it, their sum capped at the row's amount, D643 amended)
            mine = trip_of[i]
            free = [
                (r.id, r.amount)
                for r in rows
                if r.transaction_id == tx
                and r.trip_line
                and r.status != AllocationStatus.SUPERSEDED.value
                and takers.get(r.id) == mine
                and fits(r.amount)
            ]
        now[i] = free
        taken |= {x for x, _ in free}
        # D643: a row a booking fell back to is its trip's too, so a later booking of the same
        # trip on that line follows it (the merged row's chain may name a part no trip took)
        for x, _ in free:
            takers.setdefault(x, set()).update(trip_of.get(i, set()))
    return now


def current_trip(fact: BusinessTripFact, now: Bookings) -> tuple[BusinessTripFact, set[UUID]]:
    """The trip on the current rows (module doc) and the bookings it names that are gone. A
    cost on a current Dienstreisen line stays as saved; on a superseded one it moves to the
    successors that are payments, at most their amount (300 on a line split 250 + 50 private:
    250); with none it stays, named, and is gone. A payback moves to the successors that are
    credits, or is gone."""
    gone: set[UUID] = set()
    costs = []
    for cost in fact.costs:
        rows = now.get(cost.allocation_id, []) if cost.allocation_id is not None else []
        if cost.allocation_id is None or any(i == cost.allocation_id for i, _ in rows):
            costs.append(cost)
            continue
        paid = [(i, -amount) for i, amount in rows if amount < 0]
        if not paid:
            gone.add(cost.allocation_id)
            costs.append(cost)
            continue
        left = cost.amount
        for i, most in paid:
            part = min(left, most)
            if part > 0:
                costs.append(cost.model_copy(update={"allocation_id": i, "amount": part}))
            left -= part
            if left <= 0:
                break
    costs = _merged_back(fact, costs, now)
    paybacks = []
    for i in fact.reimbursement_allocation_ids:
        rows = now.get(i, [])
        if any(x == i for x, _ in rows):
            paybacks.append(i)
            continue
        credits = [x for x, amount in rows if amount > 0]
        if not credits:
            gone.add(i)
            credits = [i]
        paybacks += [x for x in credits if x not in paybacks]
    resolved = fact.model_copy(update={"costs": costs, "reimbursement_allocation_ids": paybacks})
    return resolved, gone


def _merged_back(fact: BusinessTripFact, costs: list, now: Bookings) -> list:
    """§7.47 10 (D643 amended, Luis 11 Dec 2026: „What you had chosen“): costs that stand for
    one current Dienstreisen row (a split merged back, or the trip as served saved again) keep
    their own saved amounts and kinds, their sum capped at the row's amount, the earlier cost
    first (150 + 100 on a row of 300: 250; on a row of 200: 150 + 50); a cost the cap leaves
    nothing is dropped. Never the row's full amount."""
    full = {x: -amount for i in fact.booking_ids() for x, amount in now.get(i, []) if amount < 0}
    named: dict[UUID, int] = {}
    for cost in costs:
        if cost.allocation_id is not None:
            named[cost.allocation_id] = named.get(cost.allocation_id, 0) + 1
    left = {x: full[x] for x, n in named.items() if n > 1 and x in full}
    if not left:
        return costs
    out = []
    for cost in costs:
        if cost.allocation_id not in left:
            out.append(cost)
            continue
        part = min(cost.amount, left[cost.allocation_id])
        left[cost.allocation_id] -= part
        if part == cost.amount:
            out.append(cost)
        elif part > 0:
            out.append(cost.model_copy(update={"amount": part}))
    return out


def named_now(fact: BusinessTripFact, now: Bookings) -> set[UUID]:
    """Every booking a trip takes: the ids it names and the current rows they stand for."""
    ids = fact.booking_ids()
    return {*ids, *(x for i in ids for x, _ in now.get(i, []))}


def current_trips[Row: ReturnInputFact](
    conn: Connection, rows: Sequence[Row]
) -> tuple[list[Row], set[UUID]]:
    """`rows` with every business trip on the current rows (`current_trip`) and the bookings
    gone; one read (`resolve_bookings`), none when no trip names a booking."""
    now = resolve_bookings(conn, (r.value for r in rows if isinstance(r.value, BusinessTripFact)))
    if not now:
        return list(rows), set()
    gone: set[UUID] = set()
    out = []
    for r in rows:
        if isinstance(r.value, BusinessTripFact):
            value, lost = current_trip(r.value, now)
            gone |= lost
            r = r.model_copy(update={"value": value})
        out.append(r)
    return out, gone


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
    two reads as GET /business-trips' proposals, without the trips' figures. RuleError
    tax.no_rule_set before the first Anlage N rule set, as GET /business-trips."""
    rules_for(tax_year)
    every = list_return_inputs(conn, kind=ReturnInputKind.BUSINESS_TRIP)
    return trip_proposals(trip_lines(conn, tax_year=tax_year), _taken(conn, every)).proposals


def _taken(conn: Connection, every: Sequence[ReturnInput]) -> set[UUID]:
    """The bookings the current trips take, on the current rows (`named_now`)."""
    trips = [r.value for r in every if isinstance(r.value, BusinessTripFact)]
    now = resolve_bookings(conn, trips)
    return {i for t in trips for i in named_now(t, now)}


def business_trips(conn: Connection, tax_year: int) -> BusinessTrips:
    """GET /business-trips: the year's current trips of every owner with the rule's figures,
    the trips proposed from the open bookings, the paybacks no trip took, and every booking
    they name (date, amount, payee; never the purpose). RuleError tax.no_rule_set before the
    first Anlage N rule set."""
    rs = rules_for(tax_year)
    every = list_return_inputs(conn, kind=ReturnInputKind.BUSINESS_TRIP)
    trips = [r.value for r in every if isinstance(r.value, BusinessTripFact)]
    now = resolve_bookings(conn, trips)
    taken = {i for t in trips for i in named_now(t, now)}
    lines = trip_lines(conn, tax_year=tax_year)
    proposed = trip_proposals(lines, taken)
    views = []
    rows = []
    for row in every:
        if row.tax_year != tax_year or not isinstance(row.value, BusinessTripFact):
            continue
        value, gone = current_trip(row.value, now)
        row = row.model_copy(update={"value": value})  # the trip on the current rows
        rows.append(row)
        fact = ReturnInputFact.model_validate(
            row.model_dump(exclude={"workspace_id", "recorded_at", "recorded_by"})
        )
        result = trip_result(fact, tax_year, rs, gone)
        views.append(
            BusinessTripView(
                row=row,
                detail=result.detail,
                warnings=result.warnings,
                gone_booking_ids=sorted(gone, key=str),
            )
        )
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
