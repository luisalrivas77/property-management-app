"""The running month's forecast (docs/phases/phase-10.md §7.14, D319; Luis 1 Dec 2026:
„Forecast“). Pure: no I/O, nothing stored, outside rules/health and rules/plan, so
services.health.rule_version() and every stored health_snapshot stay as they are.

Early in a month, before the salary arrives, the month so far shows an income near 0 and so a
strongly negative „frei“. While the month runs, Haushalt › Monat shows this forecast instead:

- **Income**, per source of the household month: each private income code (salary, wage
  replacement, Kindergeld, …) counts its window mean until a credit of it is booked in the
  month (`arrived`), then its real sum; a code with no mean in the window counts its real sum
  only. The rental accounts' result counts its window mean until a rent credit is booked on a
  rental account in the month (any property's RentalMonth.rent > 0), then its real figure; the
  loan's repayment follows the same decision, so the free cash's chain (income − spending −
  repayment) stays one decision per source.
- **Regular spending**, per spending group on Notwendiges, Wünsche and „Ohne Einordnung“: the
  higher of what was spent so far (placed as the Budget places it, one-offs left out) and the
  group's usual month (the window mean the Budget shows for it, BudgetGroup.monthly); a group
  with spending so far but none in the window counts what was spent.
- **One-offs** are never forecast: the month's as booked.
- `free` = income − (regular + one-offs) − repayment.

Means are the Budget's window (`view.window`, the closed months before the month): an income
code's and the flat's Σ ÷ the window's months, a month without it counting 0, to the cent
half-up (MonthFigures.income_sources' rounding); a group's the Budget's own apportioned means.
No forecast for a month other than the one running on `view.as_of`, nor below three closed
months (the view has no income then).
"""

from collections.abc import Collection, Mapping, Sequence
from decimal import Decimal
from uuid import UUID

from hausbuch.rules.budget.budget import (
    ZERO,
    _group,
    _mean,
    month_codes,
    placed,
)
from hausbuch.rules.health.month import cashflow_rows
from hausbuch.rules.household.taxonomy import ONE_OFF, TAXONOMY
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.budget import (
    BudgetForecast,
    BudgetForecastBasis,
    BudgetForecastGroup,
    BudgetForecastSource,
    BudgetLineKey,
    BudgetView,
)
from hausbuch.schemas.health import HouseholdMonth, MonthLine, RentalMonth, month_of
from hausbuch.schemas.household import BudgetClass, HouseholdGroup, Relevance

L = BudgetLineKey
_REGULAR = (L.NEED, L.WANT, L.UNCATEGORIZED)


def is_income(code: C) -> bool:
    """Whether month_cashflow counts a private row of `code` as income: an income code outside
    the Geldanlage group (rules.health.month's reading; pinned by a test)."""
    row = TAXONOMY.get(code)
    if row is None or row.group is HouseholdGroup.INVESTMENT:
        return False
    return row.relevance is Relevance.INCOME


def _income_codes(month: HouseholdMonth, rows: Sequence[MonthLine]) -> dict[C, Decimal]:
    """The month's private income per code (signed sums), checked against its private income."""
    codes: dict[C, Decimal] = {}
    for code, amount in cashflow_rows(rows):
        if is_income(code):
            codes[code] = codes.get(code, ZERO) + amount
    if sum(codes.values(), ZERO) != month.private_income:
        raise ValueError(f"{month.month}: the income codes do not add up to its private income")
    return codes


def _arrived(rows: Sequence[MonthLine]) -> set[C]:
    """The income codes with a credit booked in the month (a line, not the code's net)."""
    return {code for code, amount in cashflow_rows(rows) if is_income(code) and amount > 0}


def _source(
    category: C | None,
    actual: Decimal,
    mean: Decimal | None,
    arrived: bool,
    principal: tuple[Decimal, Decimal] | None = None,
) -> BudgetForecastSource:
    """One source; `principal` (actual, mean) for the flat only."""
    usual = not arrived and mean is not None
    flat = (
        {}
        if principal is None
        else {
            "principal_actual": principal[0],
            "principal_mean": principal[1],
            "principal": principal[1] if usual else principal[0],
        }
    )
    return BudgetForecastSource(
        category=category,
        actual=actual,
        mean=mean,
        arrived=arrived,
        basis=BudgetForecastBasis.USUAL if usual else BudgetForecastBasis.ACTUAL,
        amount=mean if usual and mean is not None else actual,
        **flat,
    )


def forecast(
    view: BudgetView,
    window: Sequence[HouseholdMonth],
    window_lines: Sequence[Sequence[MonthLine]],
    month: HouseholdMonth,
    rows: Sequence[MonthLine],
    rental: Sequence[RentalMonth],
    overrides: Mapping[C, BudgetClass],
    *,
    one_off_ids: Collection[UUID] = frozenset(),
    one_off_codes: Collection[C] = ONE_OFF,
) -> BudgetForecast | None:
    """The forecast of `month` (its private lines `rows`, its rental blocks `rental`) over the
    Budget `view` of its window (`window`, `window_lines`: the same closed months the view was
    built from); see the module. None when `month` is not the month running on `view.as_of`,
    or below three closed months."""
    if view.income is None or month.month != month_of(view.as_of):
        return None
    if [m.month for m in window] != view.window.months or len(window_lines) != len(window):
        raise ValueError("the window is the view's")
    n = len(window)

    # Income: each private code, then the flat.
    now = _income_codes(month, rows)
    earlier = [_income_codes(m, lines) for m, lines in zip(window, window_lines, strict=True)]
    arrived = _arrived(rows)
    sources: list[BudgetForecastSource] = []
    for code in sorted(set(now) | {c for m in earlier for c in m}, key=lambda c: c.value):
        actual = now.get(code, ZERO)
        values = [m.get(code, ZERO) for m in earlier]
        if actual == 0 and not any(values):
            continue
        mean = _mean(sum(values, ZERO), n) if any(values) else None
        sources.append(_source(code, actual, mean, code in arrived))
    results = [m.rental_result for m in window]
    principals = [m.principal for m in window]
    if any(results) or any(principals) or month.rental_result or month.principal or rental:
        has_mean = any(results) or any(principals)
        sources.append(
            _source(
                None,
                month.rental_result,
                _mean(sum(results, ZERO), n) if has_mean else None,
                any(block.rent > 0 for block in rental),
                (month.principal, _mean(sum(principals, ZERO), n)),
            )
        )
    principal = next((s.principal for s in sources if s.category is None), None) or ZERO

    # Regular spending: per line and group, the higher of so far and the usual month.
    so_far: dict[tuple[BudgetLineKey, HouseholdGroup], Decimal] = {}
    one_off = ZERO
    for (key, code), amount in placed(
        month_codes(month, rows), rows, overrides, one_off_ids, one_off_codes
    ).items():
        if key is L.ONE_OFF:
            one_off += amount
        else:
            so_far[(key, _group(code))] = so_far.get((key, _group(code)), ZERO) + amount
    if one_off != month.one_off_spending:
        raise ValueError(f"{month.month}: the one-offs do not match the month's (D308)")
    means: dict[tuple[BudgetLineKey, HouseholdGroup], Decimal] = {}
    for line in view.lines:
        if line.key in _REGULAR:
            for row in line.codes:
                means[(line.key, row.group)] = means.get((line.key, row.group), ZERO) + row.monthly
    groups: list[BudgetForecastGroup] = []
    for key, group in set(so_far) | set(means):
        actual = so_far.get((key, group), ZERO)
        mean = means.get((key, group))
        usual = mean is not None and mean > actual
        groups.append(
            BudgetForecastGroup(
                key=key,
                group=group,
                actual=actual,
                mean=mean,
                basis=BudgetForecastBasis.USUAL if usual else BudgetForecastBasis.ACTUAL,
                amount=mean if usual and mean is not None else actual,
            )
        )
    groups.sort(key=lambda g: (_REGULAR.index(g.key), -g.amount, g.group.value))

    income = sum((s.amount for s in sources), ZERO)
    regular = sum((g.amount for g in groups), ZERO)
    spending = regular + one_off
    return BudgetForecast(
        sources=sources,
        income=income,
        principal=principal,
        groups=groups,
        regular=regular,
        one_off=one_off,
        spending=spending,
        free=income - spending - principal,
    )


__all__ = ["forecast", "is_income"]
