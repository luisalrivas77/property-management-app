"""The month function under the scenario's levers (docs/phases/phase-9.md §7.1, §7.3, D247,
D248). Fixture: tests/fixtures/phase9/plan_levers.yaml.

For the k-th month after the newest closed one:

1. flat(k) = the window's mean C while the month is in the newest closed month's calendar year;
   otherwise Σ over the properties of (net_cash + tax effect) ÷ 12, each to the cent, of that
   projected year of each property's default scenario (phase 4), for the years every property
   projects; a year not every property projects keeps the measured mean (the reading of
   fixture_models_phase9.flat_by_year: the window gives one household mean, not one per
   property, so a year is replaced only as a whole). A year whose tax effect is None takes its
   net_cash as it is.
2. free(k) = mean income − regular(k) − Δ(k) + flat(k) + the income changes active in k + the
   one-offs dated in k. regular(k) is the mean regular spending, or, from the month a saved
   fixed budget applies (phase 10 §7.15 (b), D321: `planned_spending` from `planned_from`),
   the budget's Σ fixed + Σ amounts, so the planned saving is income − budget − one-offs.
   A one-off in the levers counts: a proposed one (phase 4b's refund or back-payment) is in
   the levers only once a member accepted it (D247); an expense paid from the investments
   (phase 10 §7.17 (f), Q-O202) is not in free(k): the walk takes it out of the funds and
   crypto (rules.plan.projection). Δ(k) is the spending changes' planned
   amounts less their codes' means (§7.6 (3), rules.plan.spending), 0 without a change.
3. investable(k) = free(k) − free(k) × buffer ÷ 100 (to the cent, half-up) when free(k) > 0,
   else free(k).

Pure: no I/O, no tax computed (the flat's tax effect is phase 4's, read as it is).
"""

from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.plan import IncomeChange, OneOff, OneOffPaidFrom, PlanMonth, SpendingChange

from .spending import delta
from .surplus import ZERO, buffer_of, cent


@dataclass(frozen=True)
class MonthBasis:
    """The window's measured means (§6.1) and the buffer the month function starts from;
    the spending changes of the levers with the codes' means they change (§7.6)."""

    newest_closed: str  # YYYY-MM
    mean_income: Decimal
    mean_regular_spending: Decimal
    mean_rental_cash: Decimal
    buffer_percent: Decimal
    spending_changes: tuple[SpendingChange, ...] = ()
    code_means: Mapping[AllocationCategory, Decimal] = field(default_factory=dict)
    # Phase 10 §7.15 (b), D321: the saved budget's monthly total and its first month (YYYY-MM);
    # None without a saved budget, so every walk is the measured one as before.
    planned_spending: Decimal | None = None
    planned_from: str | None = None
    # Phase 10 §7.19 (c), D339: the saved budget's need part (fixed needs included) within
    # `planned_spending`; None without a saved budget (no want part, only the plans pause)
    planned_needs: Decimal | None = None

    def wants(self, month: str) -> Decimal:
        """The want part of month `month`'s regular spending: the saved budget's total less its
        needs from its first month on, else 0 (the window's mean has no want part)."""
        planned = self.planned(month)
        if planned is None or self.planned_needs is None:
            return ZERO
        return max(ZERO, planned - self.planned_needs)

    def planned(self, month: str) -> Decimal | None:
        """The saved budget's total in month `month`, from its first month on; None before it
        and without a saved budget."""
        if self.planned_spending is not None and (
            self.planned_from is None or self.planned_from <= month
        ):
            return self.planned_spending
        return None

    def regular(self, month: str) -> Decimal:
        """The regular spending month `month` counts: the saved budget's total from its first
        month on, else the window's mean."""
        planned = self.planned(month)
        return self.mean_regular_spending if planned is None else planned


@dataclass(frozen=True)
class FlatYear:
    """One projected year of a property's default scenario (phase 4's YearFigures)."""

    net_cash: Decimal
    tax_effect: Decimal | None  # YearFigures.tax_effect.effect, None when phase 4 has none
    value: Decimal | None = None
    loan_balance: Decimal | None = None


def add_months(month: str, k: int) -> str:
    index = int(month[:4]) * 12 + int(month[5:]) - 1 + k
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def months_after(first: str, last: str) -> int:
    """How many months `last` lies after `first` (YYYY-MM each)."""
    return (int(last[:4]) - int(first[:4])) * 12 + int(last[5:]) - int(first[5:])


def flat_by_year(flats: Mapping[Hashable, Mapping[int, FlatYear]]) -> dict[int, Decimal]:
    """Σ over the properties of cent((net_cash + tax effect) ÷ 12) for each year every
    property's scenario projects; {} without a property."""
    if not flats:
        return {}
    years = set.intersection(*(set(by_year) for by_year in flats.values()))
    return {
        year: sum(
            (cent((f[year].net_cash + (f[year].tax_effect or ZERO)) / 12) for f in flats.values()),
            ZERO,
        )
        for year in sorted(years)
    }


def from_investments(one_off: OneOff) -> bool:
    """Phase 10 §7.17 (f), Q-O202: an expense paid from the investments, which the walk takes
    out of the funds and crypto instead of the month's free cash. A refund is never one."""
    return one_off.paid_from is OneOffPaidFrom.INVESTMENTS and one_off.amount < 0


def month_at(
    basis: MonthBasis,
    k: int,
    flat_years: Mapping[int, Decimal] | None,
    income_changes: Sequence[IncomeChange] = (),
    one_offs: Sequence[OneOff] = (),
) -> PlanMonth:
    """§7.1 for the k-th month after the newest closed month (k ≥ 1)."""
    ym = add_months(basis.newest_closed, k)
    year = int(ym[:4])
    flat = basis.mean_rental_cash
    if flat_years and year != int(basis.newest_closed[:4]) and year in flat_years:
        flat = flat_years[year]
    spent = delta(basis.spending_changes, basis.code_means, ym)
    free = basis.mean_income - basis.regular(ym) - spent + flat
    for change in income_changes:
        if change.from_month <= ym and (change.to_month is None or ym <= change.to_month):
            free += change.monthly_net
    for one_off in one_offs:
        if one_off.month == ym and not from_investments(one_off):
            free += one_off.amount
    investable = free - buffer_of(free, basis.buffer_percent) if free > 0 else free
    return PlanMonth(month=ym, flat=flat, free=free, investable=investable, spending_delta=spent)


def months(
    basis: MonthBasis,
    horizon_months: int,
    flat_years: Mapping[int, Decimal] | None,
    income_changes: Sequence[IncomeChange] = (),
    one_offs: Sequence[OneOff] = (),
) -> list[PlanMonth]:
    """flat(k), free(k) and investable(k) for each month k = 1 … horizon_months."""
    return [
        month_at(basis, k, flat_years, income_changes, one_offs)
        for k in range(1, horizon_months + 1)
    ]


def one_offs_outside(
    one_offs: Sequence[OneOff], newest_closed: str, horizon_months: int
) -> list[OneOff]:
    """§7.3 amended (PR #434 review D): the one-offs after the horizon's end, the month
    `horizon` after the newest closed month. A one-off at or before the newest closed month
    may stay (its month is measured, so `month_at` never counts it); refusing it blocked
    every later save of a scenario that held a refund already received."""
    last = add_months(newest_closed, horizon_months)
    return [o for o in one_offs if o.month > last]
