"""The rest of the running year as a forecast, and the months of „bisher“ (docs/phases/phase-10.md
§7.28 (f), (g), D388, D389; fixture tests/fixtures/phase10/rest_of_year.yaml). Pure, Decimal.

The regular payments of a month are each tenancy's cold rent while it is let that month and each
loan's schedule entries due that month. `through_month` is the latest month up to today's whose
regular payments are all booked (a confirmed recurring line of the category and tenancy or loan
covers it), from `first_month` on; a month without a regular payment counts as booked once it is
over, today's month only when it has one and all are booked; None when none qualifies. The
forecast months run from the month after it (or `first_month`) to December.

A forecast month's rows: each let tenancy's cold rent and Nebenkosten prepayment (none when the
costs are included) from the rent row in force on the month's first day (or its start), each
loan entry due that month (interest and principal), unless a real recurring line already covers
that category, tenancy or loan and month; each cost line's amount on the dates last + k × cadence
months that fall in a forecast month. No vacancy, upkeep or tax effect (Q-O233, Q-O234). The
forecast is never booked. Amended 7 Dec 2026 (§7.29 (f), D395, Q-O235 answered „count it“): its
net cash fills the running year's gap in the sale's cash flows and in the payback's running sum
(rules/performance/projection, payback), never in a year's own figures; the goal's walk counts
those months at the measured mean already and is not changed.

`forecast_of` builds the inputs from a property's draft facts and loans (the one place, read by
GET …/performance/actuals and by project()).
"""

import calendar
from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from hausbuch.rules.loan_schedule import build_schedule
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.enums import OperatingCostsTerms
from hausbuch.schemas.loan import LoanTerms
from hausbuch.schemas.tax import DraftFacts

from .synthesize import _covered as covered_months
from .synthesize import cost_templates

ZERO = Decimal("0.00")
INCOME = frozenset({C.RENT_COLD, C.OPERATING_COSTS_PREPAYMENT})
LOAN = frozenset({C.LOAN_INTEREST, C.LOAN_PRINCIPAL})

# (category, the tenancy's or loan's key) -> the months of the year a real recurring line covers
Booked = Mapping[tuple[C, Hashable], set[int]]


@dataclass(frozen=True)
class RentRow:
    effective_from: date
    cold: Decimal
    nk: Decimal


@dataclass(frozen=True)
class Tenancy:
    key: Hashable
    start: date
    end: date | None
    rents: Sequence[RentRow]
    included: bool = False  # operating costs included in the rent: no NK row


@dataclass(frozen=True)
class Entry:
    due_on: date
    interest: Decimal
    principal: Decimal


@dataclass(frozen=True)
class CostLine:
    category: C
    last: date  # the latest booking of the category on or before today
    amount: Decimal  # signed, as booked (a cost −)
    cadence: int  # months
    key: Hashable = None  # the line's allocation, the row's basis


@dataclass(frozen=True)
class Row:
    month: int
    category: C
    amount: Decimal  # signed: income +, costs −
    basis: Hashable  # the tenancy's or loan's key, or the cost line's


@dataclass(frozen=True)
class RestOfYear:
    through_month: int | None
    months: tuple[int, ...]
    rows: tuple[Row, ...] = field(default_factory=tuple)

    def _sum(self, categories: Iterable[C] | None, sign: int) -> Decimal:
        wanted = None if categories is None else frozenset(categories)
        return sum(
            (
                sign * r.amount
                for r in self.rows
                if (r.category in wanted if wanted is not None else r.category not in INCOME | LOAN)
            ),
            ZERO,
        )

    @property
    def rent_in(self) -> Decimal:
        return self._sum({C.RENT_COLD}, 1)

    @property
    def umlagen_in(self) -> Decimal:
        return self._sum({C.OPERATING_COSTS_PREPAYMENT}, 1)

    @property
    def loan_payments(self) -> Decimal:
        return self._sum(LOAN, -1)

    @property
    def other_costs(self) -> Decimal:
        return self._sum(None, -1)

    @property
    def net_cash(self) -> Decimal:
        return self.rent_in + self.umlagen_in - self.loan_payments - self.other_costs


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _add_months(base: date, months: int) -> date:
    index = base.year * 12 + base.month - 1 + months
    year, month = index // 12, index % 12 + 1
    return date(year, month, min(base.day, calendar.monthrange(year, month)[1]))


def _let(t: Tenancy, year: int, month: int) -> bool:
    return t.start <= _month_end(year, month) and (t.end is None or t.end >= date(year, month, 1))


def _rent(t: Tenancy, year: int, month: int) -> RentRow | None:
    anchor = max(date(year, month, 1), t.start)
    rows = [r for r in t.rents if r.effective_from <= anchor]
    return max(rows, key=lambda r: r.effective_from) if rows else None


def _regular(
    year: int,
    month: int,
    tenancies: Sequence[Tenancy],
    loans: Mapping[Hashable, Sequence[Entry]],
) -> list[tuple[C, Hashable]]:
    """The month's regular payments as (category, key): each let tenancy's cold rent, each
    loan's interest and principal of the entries due in the month (the parts not 0)."""
    out: list[tuple[C, Hashable]] = []
    for t in tenancies:
        rent = _rent(t, year, month)
        if _let(t, year, month) and rent is not None and rent.cold != 0:
            out.append((C.RENT_COLD, t.key))
    for key, entries in loans.items():
        for e in entries:
            if (e.due_on.year, e.due_on.month) != (year, month):
                continue
            if e.interest != 0:
                out.append((C.LOAN_INTEREST, key))
            if e.principal != 0:
                out.append((C.LOAN_PRINCIPAL, key))
    return out


def through_month(
    today: date,
    first_month: int,
    tenancies: Sequence[Tenancy],
    loans: Mapping[Hashable, Sequence[Entry]],
    booked: Booked,
) -> int | None:
    found = None
    for month in range(first_month, today.month + 1):
        due = _regular(today.year, month, tenancies, loans)
        if month == today.month and not due:
            continue  # today's month counts only with a regular payment, all booked
        if all(month in booked.get(item, set()) for item in due):
            found = month
    return found


def rest_of_year(
    today: date,
    first_month: int,
    tenancies: Sequence[Tenancy],
    loans: Mapping[Hashable, Sequence[Entry]],
    booked: Booked,
    costs: Sequence[CostLine],
) -> RestOfYear:
    """The forecast of the months after `through_month` (see the module doc)."""
    year = today.year
    through = through_month(today, first_month, tenancies, loans, booked)
    start = max(first_month, (through or 0) + 1)
    months = tuple(range(start, 13))
    rows: list[Row] = []
    for month in months:
        for t in tenancies:
            rent = _rent(t, year, month)
            if not _let(t, year, month) or rent is None:
                continue
            parts = [(C.RENT_COLD, rent.cold)]
            if not t.included:
                parts.append((C.OPERATING_COSTS_PREPAYMENT, rent.nk))
            for category, amount in parts:
                if amount != 0 and month not in booked.get((category, t.key), set()):
                    rows.append(Row(month, category, amount, t.key))
        for key, entries in loans.items():
            for e in entries:
                if (e.due_on.year, e.due_on.month) != (year, month):
                    continue
                for category, amount in (
                    (C.LOAN_INTEREST, e.interest),
                    (C.LOAN_PRINCIPAL, e.principal),
                ):
                    if amount != 0 and month not in booked.get((category, key), set()):
                        rows.append(Row(month, category, -amount, key))
        for line in costs:
            if line.amount == 0:
                continue
            k = 1
            while (on := _add_months(line.last, k * line.cadence)).year <= year:
                if on.year == year and on.month == month:
                    rows.append(Row(month, line.category, line.amount, line.key))
                k += 1
    return RestOfYear(through_month=through, months=months, rows=tuple(rows))


@dataclass(frozen=True)
class LoanRate:
    months: int
    rate: Decimal | None  # the one monthly magnitude, when every month's is the same


def loan_rate(payments: Iterable[tuple[int, Decimal]]) -> LoanRate:
    """(month, signed amount) of the year's loan payments: the months with one, and the one
    monthly rate when every month's Σ is the same (§7.28 (g))."""
    per: dict[int, Decimal] = {}
    for month, amount in payments:
        per[month] = per.get(month, ZERO) + amount
    sums = {-v for v in per.values()}
    return LoanRate(months=len(per), rate=next(iter(sums)) if len(sums) == 1 else None)


def forecast_of(
    facts: DraftFacts, loans: Mapping[Hashable, LoanTerms | None], today: date
) -> tuple[int, RestOfYear, frozenset[Hashable], frozenset[Hashable]] | None:
    """The running year's forecast of a property from its draft facts and its loans' own terms:
    (first_month, the forecast, the tenancies' keys, the loans' keys), or None when the year is
    over (today is 31 Dec) or the handover is in a later year. A loan without terms has no
    schedule and is left out, as GET …/performance/actuals leaves it out."""
    prop = facts.property
    year = today.year
    if today >= date(year, 12, 31) or prop.purchase_date.year > year:
        return None
    first = prop.purchase_date.month if prop.purchase_date.year == year else 1
    tenancies = [
        Tenancy(
            key=t.id,
            start=t.start_date,
            end=t.end_date,
            included=t.operating_costs_terms is OperatingCostsTerms.INCLUDED,
            rents=[
                RentRow(r.effective_from, r.cold_rent, r.operating_costs_prepayment)
                for r in t.rents
            ],
        )
        for t in facts.tenancies
    ]
    entries = {
        key: [
            Entry(e.due_on, e.interest, e.principal)
            for e in build_schedule(terms).entries
            if e.due_on.year == year
        ]
        for key, terms in loans.items()
        if terms is not None
    }
    booked = {key: months for key, (months, _) in covered_months(facts.allocations, year).items()}
    costs = [
        CostLine(t.category, t.line.booking_date, t.line.amount, t.cadence, t.line.allocation_id)
        for t in cost_templates(facts.allocations, today)
    ]
    got = rest_of_year(today, first, tenancies, entries, booked, costs)
    return first, got, frozenset(t.key for t in tenancies), frozenset(entries)
