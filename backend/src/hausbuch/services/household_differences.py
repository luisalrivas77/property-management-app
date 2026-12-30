"""Haushalt › Monat per category (docs/phases/phase-10.md §7.13 (b) 2, 3, D314).

- `month_category_differences(conn, month, today)`: GET /household/differences?month=, the
  chosen month's spending codes against their mean over the closed months before it, by
  rules.budget.differences.category_differences. The month may be any month from January
  2026 to the one running today; the month in progress names only what is already above its
  mean. GET /health's `differences` (the newest closed month by group, phase 10 §7.6) is
  unchanged.
- `category_lines(conn, month, category, today)`: GET /household/lines?month=&category=,
  the payments behind one code's month, so a row of „Was diesen Monat anders ist“ and a
  subcategory in the spending card's panel open their bank lines; the server sums them.

Both read the private accounts' month the Haushalt screen reads (services.household's
private_months, D234's recode in rules.health.month.cashflow_rows) and the payments marked
one-off (services.spending_marks); nothing is stored.
"""

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from sqlalchemy import Connection, select

from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import allocation as allocation_table
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.rules.budget.differences import (
    MIN_BASELINE,
    category_differences,
    compared_by_category,
    compared_rows,
    spending_group,
)
from hausbuch.rules.budget.differences import _code_mean as code_mean
from hausbuch.rules.errors import HEALTH_RANGE_INVALID
from hausbuch.rules.health.month import _counted_as, _marked, _role, cashflow_rows
from hausbuch.rules.health.window import window
from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.health import (
    CategoryDifferences,
    CategoryLines,
    CategoryPayment,
    CodeMonth,
    GroupMonth,
    IncomeSource,
    MonthFigures,
    MonthLines,
    OneOffMonth,
    WindowSaving,
    month_of,
    ratio,
)
from hausbuch.schemas.household import HouseholdGroup

from .errors import RuleViolationError
from .health import FIRST_MONTH, MonthRead, household_levers, levers_one_off_codes, read_months
from .household import month_bounds, months_between, private_months

_ZERO = Decimal("0.00")
_CENT = Decimal("0.01")


def _check_month(month: str, today: date) -> None:
    """A month from January 2026 to the one running `today` (Berlin)."""
    if month < FIRST_MONTH or month > month_of(today):
        raise RuleViolationError(
            [HEALTH_RANGE_INVALID], f"{month}: a month from {FIRST_MONTH} to {month_of(today)}"
        )


def _previous(month: str) -> str:
    return month_of(month_bounds(month)[0] - timedelta(days=1))


def month_category_differences(conn: Connection, month: str, today: date) -> CategoryDifferences:
    """GET /household/differences?month=: `month` against the unbroken run of closed months
    ending before it (cut to 12, as `window` takes it), the codes counted as one-off by the
    default household scenario in force (phase 10 D307) left out as GET /health leaves them."""
    _check_month(month, today)
    codes = levers_one_off_codes(household_levers(conn))
    reads = read_months(conn, months_between(FIRST_MONTH, month), today, codes)
    before = _previous(month)
    baseline = window({m: r.closed.closed for m, r in reads.items() if m <= before}).months
    spending = {
        m: compared_by_category(
            compared_rows(reads[m].private.lines, reads[m].one_off_ids), reads[m].one_off_codes
        )
        for m in [*baseline, month]
    }
    final = reads[month].closed.closed
    named = category_differences(spending[month], [spending[m] for m in baseline], final=final)
    return CategoryDifferences(
        month=month,
        final=final,
        enough=named is not None,
        baseline=baseline,
        categories=named or [],
        figures=_figures(reads, month, baseline, {c.group for c in named or []}),
    )


def _mean(values: list[Decimal]) -> Decimal | None:
    """Σ ÷ count to the cent half-up, None below three months (MIN_BASELINE)."""
    if len(values) < MIN_BASELINE:
        return None
    return (sum(values, _ZERO) / Decimal(len(values))).quantize(_CENT, ROUND_HALF_UP)


def _regular_by_code(read: MonthRead) -> dict[AllocationCategory, Decimal]:
    """One month's regular spending per code: month_cashflow's spending codes (refunds
    included, so they lower it) less the one-off codes in force and the payments marked
    one-off; adds up to HouseholdMonth.regular_spending."""
    out: dict[AllocationCategory, Decimal] = {}
    for category, amount in compared_rows(read.private.lines, read.one_off_ids):
        if spending_group(category) is None or category in read.one_off_codes:
            continue
        out[category] = out.get(category, _ZERO) - amount
    return out


def _one_offs(read: MonthRead, month: str) -> list[OneOffMonth]:
    """One month's one-off spending per code, as rules.health.month.household_month counts
    it (a one-off code's spending lines, a payment marked one-off): adds up to
    HouseholdMonth.one_off_spending."""
    out: dict[AllocationCategory, Decimal] = {}
    for line in read.private.lines:
        category = _counted_as(line)
        if _role(category) != "spending":
            continue
        if category in read.one_off_codes or _marked(line, read.one_off_ids, read.one_off_codes):
            out[category] = out.get(category, _ZERO) - line.amount
    return [OneOffMonth(month=month, category=c, amount=a) for c, a in out.items() if a != 0]


def _figures(
    reads: dict[str, MonthRead],
    month: str,
    baseline: list[str],
    named: set[HouseholdGroup] | None = None,
) -> MonthFigures:
    """Haushalt › Monat's „Einkommen“ and „Ausgaben“ (phase 10 §7.14, mockup 33a): the month's
    income and regular spending against their means over `baseline`, the spending by group and
    code. A code's mean is the one „Was diesen Monat anders ist“ shows (from the first earlier
    month with any of it); a group's and the totals' run over the whole baseline."""
    h = reads[month].household
    before = [reads[m] for m in baseline]
    now = _regular_by_code(reads[month])
    earlier = [_regular_by_code(r) for r in before]
    enough = len(before) >= MIN_BASELINE
    groups: dict[HouseholdGroup, list[CodeMonth]] = {}
    for category, amount in now.items():
        group = spending_group(category)
        assert group is not None  # _regular_by_code keeps spending codes only
        mean = code_mean([m.get(category, _ZERO) for m in earlier]) if enough else None
        groups.setdefault(group, []).append(CodeMonth(category=category, amount=amount, mean=mean))
    rows: list[GroupMonth] = []
    for group, codes in groups.items():
        codes.sort(key=lambda c: -c.amount)
        totals = [
            sum((v for c, v in m.items() if spending_group(c) is group), _ZERO) for m in earlier
        ]
        amount = sum((c.amount for c in codes), _ZERO)
        mean = _mean(totals)
        rows.append(
            GroupMonth(
                group=group,
                amount=amount,
                mean=mean,
                codes=codes,
                difference=None if mean is None else amount - mean,
                named=None if named is None else group in named,
                income_share=ratio(amount, h.income),
            )
        )
    rows.sort(key=lambda g: -g.amount)
    year = [m for m in reads if m[:4] == month[:4] and m <= month]
    one_offs = sorted(
        (o for m in year for o in _one_offs(reads[m], m)), key=lambda o: (-o.amount, o.month)
    )
    one_off_year = sum((o.amount for o in one_offs), _ZERO)
    saved_mean = _mean([r.household.saved for r in before])
    income_mean = _mean([r.household.income for r in before])
    spending_mean = _mean([r.household.regular_spending for r in before])
    return MonthFigures(
        income=h.income,
        income_mean=income_mean,
        income_difference=None if income_mean is None else h.income - income_mean,
        spending=h.regular_spending,
        spending_mean=spending_mean,
        spending_difference=None if spending_mean is None else h.regular_spending - spending_mean,
        one_off=h.one_off_spending,
        groups=rows,
        one_offs=one_offs,
        one_off_year=one_off_year,
        saved_mean=saved_mean,
        one_off_months=_half_months(one_off_year, saved_mean),
        income_sources=_income_sources(reads[month], before),
        window_saving=_window_saving(baseline, before),
    )


def _income_sources(now: MonthRead, before: list[MonthRead]) -> list[IncomeSource]:
    """MonthFigures.income_sources: the month's private income by code and the rental
    account's result, each with its mean over the baseline (a month without it counting 0); a
    source that is 0 in the month and in every baseline month left out. Adds up to
    HouseholdMonth.income."""

    def by_code(read: MonthRead) -> dict[AllocationCategory | None, Decimal]:
        out: dict[AllocationCategory | None, Decimal] = dict(
            read.private.cashflow.income_by_category
        )
        out[None] = read.household.rental_result
        return out

    current = by_code(now)
    earlier = [by_code(r) for r in before]
    keys = set(current) | {k for m in earlier for k in m}
    rows = []
    for key in keys:
        amount = current.get(key, _ZERO)
        values = [m.get(key, _ZERO) for m in earlier]
        if amount == 0 and not any(values):
            continue
        mean = _mean(values)
        rows.append(
            IncomeSource(
                category=key,
                amount=amount,
                mean=mean,
                difference=None if mean is None else amount - mean,
            )
        )
    rows.sort(key=lambda r: (-r.amount, r.category or ""))
    return rows


def _window_saving(baseline: list[str], before: list[MonthRead]) -> WindowSaving | None:
    """MonthFigures.window_saving: the baseline's Σ income, one-offs and saved, with the
    savings rate with and without its one-offs; None below three months."""
    if len(before) < MIN_BASELINE:
        return None
    income = sum((r.household.income for r in before), _ZERO)
    one_off = sum((r.household.one_off_spending for r in before), _ZERO)
    saved = sum((r.household.saved for r in before), _ZERO)
    return WindowSaving(
        months=baseline,
        income=income,
        one_off=one_off,
        saved=saved,
        saved_regular=saved + one_off,
        rate=ratio(saved, income),
        rate_regular=ratio(saved + one_off, income),
    )


def _half_months(amount: Decimal, mean: Decimal | None) -> Decimal | None:
    """`amount` in months of `mean` to the nearest half (half-up); None without a mean above
    0 or without an amount above 0."""
    if mean is None or mean <= 0 or amount <= 0:
        return None
    halves = (amount * 2 / mean).quantize(Decimal("1"), ROUND_HALF_UP)
    return (halves / 2).quantize(Decimal("0.1"))


def category_lines(
    conn: Connection, month: str, category: AllocationCategory, today: date
) -> CategoryLines:
    """GET /household/lines?month=&category=: the month's confirmed private allocations
    counted under `category` as spending, each signed as spending, with their sum and the sum
    less the payments marked one-off. A code that is no spending has no lines here."""
    _check_month(month, today)
    payments = _payments(conn, month, today, category).get(category, [])
    return _category_lines(month, category, payments)


def month_lines(conn: Connection, month: str, today: date) -> MonthLines:
    """GET /household/month-lines?month= (phase 10 §7.21 (d), D347): `category_lines` for
    every spending code with a payment in the month, from one read of the month's lines, one
    of the one-off marks and one of the payments, in the codes' order."""
    _check_month(month, today)
    payments = _payments(conn, month, today, None)
    return MonthLines(
        month=month,
        lines=[_category_lines(month, c, payments[c]) for c in AllocationCategory if c in payments],
    )


def _category_lines(
    month: str, category: AllocationCategory, payments: list[CategoryPayment]
) -> CategoryLines:
    return CategoryLines(
        month=month,
        category=category,
        group=spending_group(category),
        total=sum((p.amount for p in payments), _ZERO),
        regular=sum((p.amount for p in payments if not p.one_off), _ZERO),
        payments=payments,
    )


def _payments(
    conn: Connection, month: str, today: date, only: AllocationCategory | None
) -> dict[AllocationCategory, list[CategoryPayment]]:
    """The month's confirmed private allocations counted as spending (under `only` when
    named), per code, oldest booking first, each signed as spending."""
    lines = private_months(conn, month, month)[month].lines
    from .judgements import one_off_ids  # phase 10 D334: the payments counted as one-off

    marked = one_off_ids(conn, today)
    wanted: dict[UUID, tuple[AllocationCategory, Decimal, bool]] = {}
    for line, (counted, amount) in zip(lines, cashflow_rows(lines), strict=True):
        if counted is None or spending_group(counted) is None:
            continue
        if only is None or counted is only:
            one_off = line.allocation_id in marked and amount < 0
            wanted[line.allocation_id] = (counted, -amount, one_off)
    payments: dict[AllocationCategory, list[CategoryPayment]] = {}
    if wanted:
        a, t, acc = allocation_table.c, transaction_table.c, account_table.c
        for r in conn.execute(
            select(
                a.id,
                t.id.label("transaction_id"),
                acc.id.label("account_id"),
                acc.label,
                t.booking_date,
                t.counterparty_name,
                t.purpose,
            )
            .join(transaction_table, t.id == a.transaction_id)
            .join(account_table, acc.id == t.account_id)
            .where(a.id.in_(list(wanted)))
            .order_by(t.booking_date, t.id, a.id)
        ):
            category, amount, one_off = wanted[r.id]
            payments.setdefault(category, []).append(
                CategoryPayment(
                    allocation_id=r.id,
                    transaction_id=r.transaction_id,
                    account_id=r.account_id,
                    account_label=r.label,
                    booked_on=r.booking_date,
                    payee=r.counterparty_name,
                    purpose=r.purpose or "",
                    category=category,
                    amount=amount,
                    one_off=one_off,
                )
            )
    if payments:
        # Phase 10 §7.55 3, D660: each payment's payee name, display only
        from .payee_names import display_payee_names, named_payment
        from .plan_inputs import PlanInputs

        names = display_payee_names(PlanInputs(conn, today), today)
        payments = {c: [named_payment(p, names) for p in ps] for c, ps in payments.items()}
    return payments
