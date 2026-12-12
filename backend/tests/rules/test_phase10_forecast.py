"""rules/budget/forecast: the running month's forecast (docs/phases/phase-10.md §7.14, D319).

A window of three closed months (March to May 2027) with a salary of 3,000, Kindergeld of 250,
the rent of the own home (Wohnen, a need) 1,000, groceries 400 (a need) and restaurants 200 (a
want); the flat's rent 800 in, its interest 100 and its repayment 300 out. June runs on
AS_OF."""

from datetime import date
from decimal import Decimal
from uuid import NAMESPACE_URL, uuid5

import fixture_models_phase10 as phase10
import pytest

from hausbuch.rules.budget import budget as B
from hausbuch.rules.budget.forecast import forecast, is_income
from hausbuch.rules.health.month import _role, rental_month
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.budget import BudgetForecastBasis as Basis
from hausbuch.schemas.budget import BudgetLineKey as L
from hausbuch.schemas.budget import BudgetRunning, BudgetTargets
from hausbuch.schemas.health import MonthLine
from hausbuch.schemas.household import HouseholdGroup as G

AS_OF = date(2027, 6, 10)
D = Decimal
WINDOW = ("2027-03", "2027-04", "2027-05")
FLAT = [
    phase10.Booking(category=C.RENT_COLD, amount=D("800.00")),
    phase10.Booking(category=C.LOAN_INTEREST, amount=D("-100.00")),
    phase10.Booking(category=C.LOAN_PRINCIPAL, amount=D("-300.00")),
]
USUAL = [
    phase10.Booking(category=C.HH_SALARY, amount=D("3000.00")),
    phase10.Booking(category=C.HH_CHILD_BENEFIT, amount=D("250.00")),
    phase10.Booking(category=C.HH_RENT, amount=D("-1000.00")),
    phase10.Booking(category=C.HH_GROCERIES, amount=D("-400.00")),
    phase10.Booking(category=C.HH_RESTAURANT, amount=D("-200.00")),
]


def _rental(month: str, rows: list[phase10.Booking]):
    lines = [
        MonthLine(
            allocation_id=uuid5(NAMESPACE_URL, f"forecast:{month}:rental:{i}"),
            category=row.category,
            amount=row.amount,
        )
        for i, row in enumerate(rows)
    ]
    return [rental_month(month, phase10.PROPERTY, lines)] if rows else []


def _case(
    now: list[tuple[C, str]],
    flat_now: list[phase10.Booking] | None = None,
    *,
    window=WINDOW,
    as_of=AS_OF,
    month="2027-06",
):
    built = [
        phase10.household(phase10.MonthInput(month=m, private=USUAL, rental=FLAT), "fc")
        for m in window
    ]
    view = B.budget(
        [b[0] for b in built],
        [b[1] for b in built],
        {},
        BudgetTargets(needs_max=D("50.0"), wants_max=D("30.0")),
        as_of=as_of,
    )
    flat_now = flat_now or []
    running = phase10.MonthInput(
        month=month,
        private=[phase10.Booking(category=c, amount=D(a)) for c, a in now],
        rental=flat_now,
    )
    h, lines = phase10.household(running, "fc")
    got = forecast(
        view,
        [b[0] for b in built],
        [b[1] for b in built],
        h,
        lines,
        _rental(month, flat_now),
        {},
    )
    return got, h, view


def _source(got, category):
    return next(s for s in got.sources if s.category is category)


def _group(got, key, group):
    return next(g for g in got.groups if g.key is key and g.group is group)


def test_income_codes_are_what_household_month_counts_as_income() -> None:
    for code in C:
        assert is_income(code) is (_role(code) == "income"), code


def test_a_salary_not_yet_arrived_counts_its_mean() -> None:
    """June 3: nothing booked but the rent of the own home. Every income source counts its
    usual month; the flat (no rent yet) its result 700 (rent 800 less interest 100) and its
    repayment 300."""
    got, h, _ = _case([(C.HH_RENT, "-1000.00")])
    assert got is not None
    salary = _source(got, C.HH_SALARY)
    assert (salary.actual, salary.mean, salary.arrived, salary.basis, salary.amount) == (
        D("0.00"),
        D("3000.00"),
        False,
        Basis.USUAL,
        D("3000.00"),
    )
    flat = _source(got, None)
    assert (flat.basis, flat.amount, flat.principal) == (Basis.USUAL, D("700.00"), D("300.00"))
    assert got.income == D("3950.00")  # 3,000 + 250 + 700
    assert got.principal == D("300.00")
    # Spending: rent 1,000 real (= its mean); groceries and restaurants their means.
    assert got.regular == D("1600.00")
    assert got.free == D("2050.00")  # 3,950 − 1,600 − 300
    assert h.free_cash < 0  # the month so far, what the forecast replaces


def test_an_arrived_salary_counts_its_real_amount() -> None:
    got, _, _ = _case([(C.HH_SALARY, "3200.00"), (C.HH_RENT, "-1000.00")])
    assert got is not None
    salary = _source(got, C.HH_SALARY)
    assert (salary.arrived, salary.basis, salary.amount) == (True, Basis.ACTUAL, D("3200.00"))
    # Kindergeld still its mean
    assert _source(got, C.HH_CHILD_BENEFIT).amount == D("250.00")


def test_a_lower_salary_once_arrived_counts_what_arrived() -> None:
    got, _, _ = _case([(C.HH_SALARY, "1500.00")])
    assert got is not None and _source(got, C.HH_SALARY).amount == D("1500.00")


def test_an_income_code_without_a_mean_counts_its_real_amount() -> None:
    got, _, _ = _case([(C.HH_WAGE_REPLACEMENT, "600.00")])
    assert got is not None
    benefit = _source(got, C.HH_WAGE_REPLACEMENT)
    assert (benefit.mean, benefit.basis, benefit.amount) == (None, Basis.ACTUAL, D("600.00"))


def test_the_flat_counts_its_real_figures_once_the_rent_arrived() -> None:
    got, _, _ = _case(
        [],
        [phase10.Booking(category=C.RENT_COLD, amount=D("800.00"))],
    )
    assert got is not None
    flat = _source(got, None)
    assert (flat.arrived, flat.basis, flat.amount, flat.principal) == (
        True,
        Basis.ACTUAL,
        D("800.00"),
        D("0.00"),
    )
    assert got.principal == D("0.00")


def test_the_flat_counts_its_mean_while_only_its_costs_are_booked() -> None:
    got, _, _ = _case(
        [],
        [
            phase10.Booking(category=C.LOAN_INTEREST, amount=D("-100.00")),
            phase10.Booking(category=C.LOAN_PRINCIPAL, amount=D("-300.00")),
        ],
    )
    assert got is not None
    flat = _source(got, None)
    assert (flat.actual, flat.principal_actual) == (D("-100.00"), D("300.00"))
    assert (flat.basis, flat.amount, flat.principal) == (Basis.USUAL, D("700.00"), D("300.00"))


def test_a_group_spent_above_its_mean_counts_what_was_spent() -> None:
    got, _, _ = _case([(C.HH_RESTAURANT, "-350.00")])
    assert got is not None
    dining = _group(got, L.WANT, G.DINING)
    assert (dining.actual, dining.mean, dining.basis, dining.amount) == (
        D("350.00"),
        D("200.00"),
        Basis.ACTUAL,
        D("350.00"),
    )


def test_a_group_spent_below_its_mean_counts_its_mean() -> None:
    got, _, _ = _case([(C.HH_GROCERIES, "-120.00")])
    assert got is not None
    groceries = _group(got, L.NEED, G.GROCERIES)
    assert (groceries.basis, groceries.amount) == (Basis.USUAL, D("400.00"))


def test_a_group_with_nothing_spent_yet_counts_its_mean() -> None:
    got, _, _ = _case([])
    assert got is not None
    assert {(g.key, g.group): g.amount for g in got.groups} == {
        (L.NEED, G.HOUSING): D("1000.00"),
        (L.NEED, G.GROCERIES): D("400.00"),
        (L.WANT, G.DINING): D("200.00"),
    }


def test_a_new_group_counts_what_was_spent() -> None:
    got, _, _ = _case([(C.UNCATEGORIZED, "-80.00")])
    assert got is not None
    other = _group(got, L.UNCATEGORIZED, G.OTHER)
    assert (other.mean, other.basis, other.amount) == (None, Basis.ACTUAL, D("80.00"))


def test_one_offs_count_as_booked_and_are_added() -> None:
    got, h, _ = _case([(C.HH_CAR_PURCHASE, "-9000.00")])
    assert got is not None
    assert got.one_off == h.one_off_spending == D("9000.00")
    assert got.regular == D("1600.00")  # the car is no group's spending
    assert got.spending == D("10600.00")
    assert got.free == got.income - D("10600.00") - got.principal


def test_with_everything_arrived_the_forecast_is_the_month_so_far() -> None:
    got, h, _ = _case(
        [(c.category, str(c.amount)) for c in USUAL],
        FLAT,
    )
    assert got is not None
    assert got.income == h.income
    assert got.free == h.free_cash - h.one_off_spending
    assert all(s.basis is Basis.ACTUAL for s in got.sources)


def test_a_closed_month_has_no_forecast() -> None:
    """A month other than the one running on as_of (the view's day): its real figures only."""
    got, _, _ = _case([(C.HH_RENT, "-1000.00")], as_of=date(2027, 7, 2))
    assert got is None


def test_no_forecast_below_three_closed_months() -> None:
    got, _, view = _case([(C.HH_RENT, "-1000.00")], window=("2027-04", "2027-05"))
    assert view.income is None and got is None


def test_the_forecast_rides_on_the_running_month() -> None:
    """BudgetRunning.forecast: its groups so far must be the month's need and want, its plan
    difference free + one-offs − plan."""
    now = [(C.HH_RENT, "-1000.00"), (C.HH_RESTAURANT, "-50.00")]
    got, h, view = _case(now)
    assert got is not None
    _, lines = phase10.household(
        phase10.MonthInput(
            month="2027-06", private=[phase10.Booking(category=c, amount=D(a)) for c, a in now]
        ),
        "fc",
    )
    running = B.running_month(view, h, lines, {})
    assert running is not None
    base = running.model_dump()
    assert BudgetRunning.model_validate({**base, "forecast": got}).forecast == got
    wrong = got.model_copy(update={"groups": [g for g in got.groups if g.key is not L.WANT]})
    with pytest.raises(ValueError):
        BudgetRunning.model_validate({**base, "forecast": wrong.model_dump()})
    estimate = h.free_cash - h.one_off_spending - max(running.left, D("0.00"))
    planned = {"free": estimate + max(running.left, D("0.00")), "estimate": estimate}
    plan = D("500.00")
    with_plan = {
        **base,
        **planned,
        "plan": plan,
        "plan_difference": estimate + h.one_off_spending - plan,
    }
    fine = got.model_copy(update={"plan_difference": got.free + got.one_off - plan})
    assert BudgetRunning.model_validate({**with_plan, "forecast": fine.model_dump()})
    with pytest.raises(ValueError):  # a plan without the forecast's difference
        BudgetRunning.model_validate({**with_plan, "forecast": got.model_dump()})


def test_the_month_codes_add_up_to_their_groups() -> None:
    """§7.50 1 (D648): BudgetRunning.month_codes per (key, group) add up to the group's
    month_groups amount; a code naming a group the month does not hold is refused."""
    now = [(C.HH_RENT, "-1000.00"), (C.HH_RESTAURANT, "-50.00")]
    _, h, view = _case(now)
    _, lines = phase10.household(
        phase10.MonthInput(
            month="2027-06", private=[phase10.Booking(category=c, amount=D(a)) for c, a in now]
        ),
        "fc",
    )
    running = B.running_month(view, h, lines, {})
    assert running is not None
    base = running.model_dump()
    groups = [
        {"key": "need", "group": "housing", "amount": "1000.00", "mean": "0.00",
         "difference": "1000.00"},
        {"key": "want", "group": "dining", "amount": "50.00", "mean": "0.00",
         "difference": "50.00"},
    ]  # fmt: skip
    codes = [
        {"key": "need", "group": "housing", "category": "hh_rent", "amount": "1000.00"},
        {"key": "want", "group": "dining", "category": "hh_restaurant", "amount": "50.00"},
    ]
    ok = BudgetRunning.model_validate({**base, "month_groups": groups, "month_codes": codes})
    assert ok.month_codes is not None and len(ok.month_codes) == 2
    short = [codes[0], {**codes[1], "amount": "40.00"}]
    with pytest.raises(ValueError):
        BudgetRunning.model_validate({**base, "month_groups": groups, "month_codes": short})
    stray = [*codes, {"key": "want", "group": "health", "category": "hh_pharmacy",
                      "amount": "0.00"}]  # fmt: skip
    with pytest.raises(ValueError):
        BudgetRunning.model_validate({**base, "month_groups": groups, "month_codes": stray})
    with pytest.raises(ValueError):  # codes without their groups
        BudgetRunning.model_validate({**base, "month_codes": codes})


BUDGET_FILES = ("budget_partition", "budget_overrides", "budget_marks", "one_off_switches")
FIXTURE_RUNS = [
    (n, c, i)
    for n in BUDGET_FILES
    for c in phase10.load(n).cases
    if len(c.months) >= 3
    for i in range(len(c.months))
]


def _next_month(month: str) -> str:
    year, m = (int(p) for p in month.split("-"))
    return f"{year + m // 12}-{m % 12 + 1:02d}"


@pytest.mark.parametrize(
    ("name", "case", "index"),
    FIXTURE_RUNS,
    ids=[f"{n}:{c.id}:{i}" for n, c, i in FIXTURE_RUNS],
)
def test_the_forecast_holds_on_every_budget_fixture_month(name: str, case, index: int) -> None:
    """Every month of the phase 10 budget fixtures (refunds, returns, marked one-offs,
    overrides, switches, groups netting to zero) replayed as the month running after the
    case's own window: forecast() raises nothing, its identities hold and BudgetRunning takes
    it (its groups so far are the month's need and want). The fixtures are read, never
    changed."""
    codes = case.codes()
    built = [phase10.household(m, case.id, codes) for m in case.months]
    marked = frozenset(
        b[1][i].allocation_id for m, b in zip(case.months, built, strict=True) for i in m.marked
    )
    source = case.months[index]
    month = _next_month(case.months[-1].month)
    now, now_lines = phase10.household(
        source.model_copy(update={"month": month}), f"{case.id}:run", codes
    )
    now_marked = frozenset(now_lines[i].allocation_id for i in source.marked)
    targets = case.targets
    if targets.needs_max is None or targets.wants_max is None:
        targets = BudgetTargets(needs_max=D("50.0"), wants_max=D("30.0"))
    year, m = (int(p) for p in month.split("-"))
    view = B.budget(
        [b[0] for b in built],
        [b[1] for b in built],
        case.overrides,
        targets,
        as_of=date(year, m, 15),
        one_off_ids=marked,
        one_off_codes=codes,
    )
    got = forecast(
        view,
        [b[0] for b in built],
        [b[1] for b in built],
        now,
        now_lines,
        _rental(month, source.rental),
        case.overrides,
        one_off_ids=now_marked,
        one_off_codes=codes,
    )
    running = B.running_month(
        view, now, now_lines, case.overrides, one_off_ids=now_marked, one_off_codes=codes
    )
    if view.income is None:  # a window whose income is not positive: no Budget, no forecast
        assert got is None and running is None
        return
    assert got is not None and running is not None
    assert got.free == got.income - got.spending - got.principal
    assert got.spending == got.regular + got.one_off
    assert got.one_off == now.one_off_spending
    assert BudgetRunning.model_validate({**running.model_dump(), "forecast": got}).forecast == got
