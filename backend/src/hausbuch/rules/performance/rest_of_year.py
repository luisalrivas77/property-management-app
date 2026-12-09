"""The rest of the running year as a forecast, and the months of „bisher“ (docs/phases/phase-10.md
§7.28 (f), (g), D388, D389, amended by §7.29 (f) 1, D395; fixture
tests/fixtures/phase10/rest_of_year.yaml). Pure, Decimal.

The forecast is counted per basis: a tenancy's cold rent, its Nebenkosten prepayment (none when
the costs are included), a loan's interest, its principal, and each cost line. Each basis expects
months from `booked_from` (else `first_month`) to December: a tenancy's the months it is let
(never before `first_month`) with a rent row whose part is not 0, a loan's the months its
schedule has an entry due with that part not 0, a cost line's the months on its cadence counted
from its latest booking, from its first booking on. It is paid by every line the running year
counts (§11, as the year's figures), flagged recurring or not, one payment per distinct `payment`
key, of the basis's sign only (a refund or a reversal is none; a loan line only from the loan's
first expected month on: interest before the first rate is no rate; a rent or NK line only from
the handover's month or `booked_from`, the later: one before is the seller's month, never one of
the window's; a first rent paid the month before its tenancy starts does pay; a lump paying
several months or tenancies in one line is one payment). A line naming no tenancy
or loan goes to the one basis of its category with expected months, or with several to the one
whose amount in force is nearest; a rent line equal to the cold rent + Nebenkosten in force is
the warm rent booked whole and pays both. Only today's month to December is forecast (a past
month's shortfall is arrears or a data gap, never forecast; the coordinator, 7 Dec 2026): per
basis `remaining` (its expected months from today's on) less `prepaid` (the larger of its
payments whose month is today's or later and its payments beyond its past months), never below
0, on its last remaining months, at the amount in force that month: a payment booked is never
forecast again.

`through_month` is shown only („Was geflossen ist, … bis …“): the latest month from `first_month`
to today's whose regular bases (the tenancies' rents, the loans' interest and principal) are paid
at least as often as they expect months up to it; today's month only when one of them expects it;
None when none qualifies. No vacancy, upkeep or tax effect here: the sale and the payback add the
upkeep and the tax difference of the months left (rules/performance/projection, §7.29 (f) 2).
The forecast is never booked.

`forecast_of` builds the inputs from a property's draft facts and loans (the one place, read by
GET …/performance/actuals and by project()).
"""

import calendar
from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from hausbuch.rules.loan_schedule import build_schedule
from hausbuch.rules.tax import registry
from hausbuch.rules.tax._common import RunYears, of_year
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.enums import OperatingCostsTerms
from hausbuch.schemas.loan import LoanTerms
from hausbuch.schemas.tax import AllocationFact, DraftFacts

from .synthesize import COST_CATEGORIES, cost_templates

ZERO = Decimal("0.00")
INCOME = frozenset({C.RENT_COLD, C.OPERATING_COSTS_PREPAYMENT})
LOAN = frozenset({C.LOAN_INTEREST, C.LOAN_PRINCIPAL})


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
    first: date | None = None  # the category's first booking; None: before the year


@dataclass(frozen=True)
class Paid:
    """A line the running year counts: its category, the tenancy or loan it names (None: none),
    its signed amount, its month in the year (to find the amount in force) and its payment key
    (lines of one key pay a basis once)."""

    category: C
    of: Hashable | None
    amount: Decimal
    month: int
    payment: Hashable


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


@dataclass
class _Basis:
    category: C
    key: Hashable
    slots: list[tuple[int, Decimal]]  # the expected months and their signed amounts, ascending
    regular: bool  # a tenancy's rent or a loan's part: decides through_month
    paid: dict[Hashable, int] = field(default_factory=dict)  # payment -> its month

    def amount_near(self, month: int) -> Decimal:
        """The amount in force at the expected month nearest `month` (the earlier on a tie)."""
        return min(self.slots, key=lambda s: abs(s[0] - month))[1]

    def pays(self, amount: Decimal) -> bool:
        return amount > 0 if self.category in INCOME else amount < 0


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _let(t: Tenancy, year: int, month: int) -> bool:
    return t.start <= _month_end(year, month) and (t.end is None or t.end >= date(year, month, 1))


def _rent(t: Tenancy, year: int, month: int) -> RentRow | None:
    anchor = max(date(year, month, 1), t.start)
    rows = [r for r in t.rents if r.effective_from <= anchor]
    return max(rows, key=lambda r: r.effective_from) if rows else None


def _index(on: date) -> int:
    return on.year * 12 + on.month - 1


def _bases(
    year: int,
    start: int,
    first_month: int,
    tenancies: Sequence[Tenancy],
    loans: Mapping[Hashable, Sequence[Entry]],
    costs: Sequence[CostLine],
) -> list[_Basis]:
    """Every basis with its expected months, in the rows' order: tenancies (rent, NK), loans
    (interest, principal), cost lines."""
    out: list[_Basis] = []
    for t in tenancies:
        rent_slots: list[tuple[int, Decimal]] = []
        nk_slots: list[tuple[int, Decimal]] = []
        for month in range(max(start, first_month), 13):
            rent = _rent(t, year, month)
            if not _let(t, year, month) or rent is None:
                continue
            if rent.cold != 0:
                rent_slots.append((month, rent.cold))
            if not t.included and rent.nk != 0:
                nk_slots.append((month, rent.nk))
        out.append(_Basis(C.RENT_COLD, t.key, rent_slots, regular=True))
        if not t.included:
            out.append(_Basis(C.OPERATING_COSTS_PREPAYMENT, t.key, nk_slots, regular=False))
    for key, entries in loans.items():
        due = sorted(
            (e for e in entries if e.due_on.year == year and e.due_on.month >= start),
            key=lambda e: e.due_on,
        )
        for category, part in ((C.LOAN_INTEREST, "interest"), (C.LOAN_PRINCIPAL, "principal")):
            slots = [(e.due_on.month, -getattr(e, part)) for e in due if getattr(e, part) != 0]
            out.append(_Basis(category, key, slots, regular=True))
    for line in costs:
        if line.amount == 0:
            continue
        low = start
        if line.first is not None:
            if line.first.year > year:
                continue
            if line.first.year == year:
                low = max(low, line.first.month)
        last = _index(line.last)
        slots = [
            (month, line.amount)
            for month in range(low, 13)
            if (year * 12 + month - 1 - last) % line.cadence == 0
        ]
        out.append(_Basis(line.category, line.key, slots, regular=False))
    return out


def _attribute(bases: Sequence[_Basis], paid: Iterable[Paid], rent_from: int) -> None:
    """Each counted line's payment onto its basis (see the module doc); `rent_from` is the
    first month a rent or NK line can pay (the handover's, or `booked_from`, the later)."""
    named = {(b.category, b.key): b for b in bases if b.category in INCOME | LOAN}
    lines = {b.category: b for b in bases if b.category not in INCOME | LOAN}
    for p in paid:
        if p.category in INCOME and p.month < rent_from:
            continue  # a month before the handover is the seller's
        if p.category in INCOME | LOAN:
            basis = named.get((p.category, p.of)) if p.of is not None else None
            if basis is None:
                candidates = [b for b in bases if b.category is p.category and b.slots]
                if not candidates:
                    continue
                basis = min(
                    candidates, key=lambda b: abs(abs(p.amount) - abs(b.amount_near(p.month)))
                )
        elif p.category in COST_CATEGORIES:
            basis = lines.get(p.category)
            if basis is None:
                continue
        else:
            continue
        if not basis.pays(p.amount):
            continue
        if basis.category in LOAN and basis.slots and p.month < basis.slots[0][0]:
            continue  # interest before the first rate is no rate
        basis.paid.setdefault(p.payment, p.month)
        if basis.category is C.RENT_COLD and basis.slots:
            nk = named.get((C.OPERATING_COSTS_PREPAYMENT, basis.key))
            if nk is not None and nk.slots:
                warm = basis.amount_near(p.month) + nk.amount_near(p.month)
                if p.amount == warm:
                    nk.paid.setdefault(p.payment, p.month)


def rest_of_year(
    today: date,
    first_month: int,
    tenancies: Sequence[Tenancy],
    loans: Mapping[Hashable, Sequence[Entry]],
    paid: Iterable[Paid],
    costs: Sequence[CostLine],
    booked_from: int | None = None,
) -> RestOfYear:
    """The running year's forecast, counted per basis (see the module doc)."""
    year = today.year
    start = booked_from if booked_from is not None else first_month
    bases = _bases(year, start, first_month, tenancies, loans, costs)
    _attribute(bases, paid, max(start, first_month))

    regular = [b for b in bases if b.regular]
    through = None
    for month in range(first_month, today.month + 1):
        if month == today.month and not any(s[0] == month for b in regular for s in b.slots):
            continue  # today's month counts only with a regular payment
        if all(len(b.paid) >= sum(1 for s in b.slots if s[0] <= month) for b in regular):
            through = month

    placed: list[tuple[int, int, Row]] = []
    for order, b in enumerate(bases):
        remaining = [s for s in b.slots if s[0] >= today.month]
        past = len(b.slots) - len(remaining)
        ahead = sum(1 for month in b.paid.values() if month >= today.month)
        prepaid = max(ahead, len(b.paid) - past, 0)
        n = max(0, len(remaining) - prepaid)
        for month, amount in remaining[len(remaining) - n :]:
            placed.append((month, order, Row(month, b.category, amount, b.key)))
    rows = tuple(row for _, _, row in sorted(placed, key=lambda p: (p[0], p[1])))
    return RestOfYear(
        through_month=through,
        months=tuple(sorted({r.month for r in rows})),
        rows=rows,
    )


def month_plan(
    today: date,
    first_month: int,
    tenancies: Sequence[Tenancy],
    loans: Mapping[Hashable, Sequence[Entry]],
    costs: Sequence[CostLine],
) -> RestOfYear:
    """Today's month as the forecast's bases expect it (phase 10 §7.41 (b), D579): every basis's
    amount in force in today's month, paid or not; a cost line only in a month on its cadence (a
    quarterly cost falls in its quarter's month, never averaged). With nothing of today's month
    paid yet it is exactly the forecast's rows of today's month (rest_of_year). The result's
    `net_cash` is the flat's „Überschuss im Monat“; its months are today's alone (empty when
    nothing is expected in it)."""
    bases = _bases(today.year, today.month, first_month, tenancies, loans, costs)
    rows = tuple(
        Row(month, b.category, amount, b.key)
        for b in bases
        for month, amount in b.slots
        if month == today.month
    )
    return RestOfYear(through_month=None, months=(today.month,) if rows else (), rows=rows)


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


def counted_rows(facts: DraftFacts, year: int) -> list[AllocationFact]:
    """The lines `year`'s figures count (§11), as rules/performance/projection.actual_year
    reads them."""
    rule_set = registry.rule_set_or_latest(year)
    return of_year(facts.allocations, year, rule_set, RunYears(facts.allocations)(rule_set))


def _in_year(day: date, year: int) -> int:
    return day.month if day.year == year else (1 if day.year < year else 12)


def line_month(a: AllocationFact, year: int) -> int:
    """The month of `year` a counted line belongs to: its service month, else its booking
    month; January for a line of an earlier year counted in this one (§7.28 (g))."""
    return _in_year(a.service_period.start if a.service_period else a.booking_date, year)


def in_months(
    rows: Iterable[AllocationFact], year: int, first: int, last: int
) -> list[AllocationFact]:
    """The counted lines of `year` that belong to the months `first`..`last` (line_month)."""
    return [a for a in rows if first <= line_month(a, year) <= last]


def rest_in_months(rest: RestOfYear, first: int, last: int) -> Decimal:
    """The forecast's net cash of the months `first`..`last` only."""
    rows = tuple(row for row in rest.rows if first <= row.month <= last)
    return RestOfYear(through_month=rest.through_month, months=(), rows=rows).net_cash


def first_booked_month(rows: Iterable[AllocationFact], year: int) -> int | None:
    """§7.28 (g): the first month a line counted in `year` belongs to (its service month, else
    its booking month; January for a line of an earlier year counted in this one)."""
    months = [
        _in_year(a.service_period.start if a.service_period else a.booking_date, year) for a in rows
    ]
    return min(months, default=None)


def _paid(rows: Iterable[AllocationFact], year: int) -> list[Paid]:
    """The counted lines as payments: one per line and service month (a rent, NK or loan line
    whose service period spans k months pays k of them); the lines of one bank line and month
    are one payment."""
    out: list[Paid] = []
    for a in rows:
        if a.amount == 0 or (a.category not in INCOME | LOAN and a.category not in COST_CATEGORIES):
            continue
        line = a.transaction_id or a.allocation_id
        of = a.tenancy_id if a.category in INCOME else a.loan_id if a.category in LOAN else None
        p = a.service_period
        if p is None or a.category not in INCOME | LOAN:
            month = _in_year(p.start if p else a.booking_date, year)
            out.append(Paid(a.category, of, a.amount, month, (line, None)))
            continue
        first, last = _index(p.start), _index(p.end)
        share = a.amount / (last - first + 1)
        for index in range(first, last + 1):
            month = _in_year(date(index // 12, index % 12 + 1, 1), year)
            out.append(Paid(a.category, of, share, month, (line, index)))
    return out


@dataclass(frozen=True)
class Forecast:
    first_month: int
    booked_from: int | None
    rest: RestOfYear
    tenancy_keys: frozenset[Hashable]
    loan_keys: frozenset[Hashable]


@dataclass(frozen=True)
class _Inputs:
    first_month: int
    tenancies: list[Tenancy]
    entries: dict[Hashable, list[Entry]]
    costs: list[CostLine]


def _inputs_of(
    facts: DraftFacts, loans: Mapping[Hashable, LoanTerms | None], today: date
) -> _Inputs:
    """The bases' inputs of a property in today's year: its tenancies' rent rows, its loans'
    schedule entries due in the year (a loan without terms is left out) and its cost lines."""
    prop = facts.property
    year = today.year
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
    firsts: dict[C, date] = {}
    for a in facts.allocations:
        if a.category in COST_CATEGORIES and a.amount != 0 and a.booking_date <= today:
            seen = firsts.get(a.category)
            firsts[a.category] = a.booking_date if seen is None else min(seen, a.booking_date)
    costs = [
        CostLine(
            t.category,
            t.line.booking_date,
            t.line.amount,
            t.cadence,
            t.line.allocation_id,
            first=firsts.get(t.category),
        )
        for t in cost_templates(facts.allocations, today)
    ]
    return _Inputs(first, tenancies, entries, costs)


def forecast_of(
    facts: DraftFacts,
    loans: Mapping[Hashable, LoanTerms | None],
    today: date,
    *,
    rows: Sequence[AllocationFact] | None = None,
) -> Forecast | None:
    """The running year's forecast of a property from its draft facts and its loans' own terms,
    or None when the year is over (today is 31 Dec) or the handover is in a later year. A loan
    without terms has no schedule and is left out, as GET …/performance/actuals leaves it out."""
    prop = facts.property
    year = today.year
    if today >= date(year, 12, 31) or prop.purchase_date.year > year:
        return None
    got_in = _inputs_of(facts, loans, today)
    first, tenancies, entries = got_in.first_month, got_in.tenancies, got_in.entries
    if rows is None:
        rows = counted_rows(facts, year)
    booked_from = first_booked_month(rows, year)
    got = rest_of_year(
        today, first, tenancies, entries, _paid(rows, year), got_in.costs, booked_from
    )
    return Forecast(
        first_month=first,
        booked_from=booked_from,
        rest=got,
        tenancy_keys=frozenset(t.key for t in tenancies),
        loan_keys=frozenset(entries),
    )


def month_plan_of(
    facts: DraftFacts, loans: Mapping[Hashable, LoanTerms | None], today: date
) -> RestOfYear | None:
    """The flat's „Überschuss im Monat“ (phase 10 §7.41 (b), D579): today's month as the
    forecast's bases expect it (month_plan), from the same inputs as forecast_of; on 31 December
    too. None before the handover's month and after the ownership ended. Raises RuleError like
    build_schedule for a loan whose terms never amortise."""
    prop = facts.property
    if prop.purchase_date > today or (
        prop.ownership_ended_on is not None and prop.ownership_ended_on < today
    ):
        return None
    got = _inputs_of(facts, loans, today)
    if today.year == prop.purchase_date.year and today.month < got.first_month:
        return None
    return month_plan(today, got.first_month, got.tenancies, got.entries, got.costs)
