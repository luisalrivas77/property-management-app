"""§5.4 synthesize + project against projection.yaml (docs/phases/phase-4.md D86–D89, §10.3,
§10.4): the projected years exactly, and the sale block where the case has one."""

from datetime import date
from decimal import Decimal
from uuid import UUID

import pytest
from fixture_models_phase4 import ProjectionFixture, load
from test_perf_actuals import assert_year
from test_perf_sale import assert_sale

from hausbuch.rules.performance.projection import actual_year, actual_year_before_tax, project
from hausbuch.rules.performance.rest_of_year import (
    INCOME,
    LOAN,
    counted_rows,
    forecast_of,
    line_month,
    rest_in_months,
)
from hausbuch.rules.performance.synthesize import snap_cadence, synthesize
from hausbuch.rules.tax import registry
from hausbuch.rules.tax.tariff import total_tax
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.allocation import ServicePeriod
from hausbuch.schemas.enums import IncomeInputKind
from hausbuch.schemas.performance import IncomeInputFact
from hausbuch.schemas.tax import AllocationFact, TaxInputFact, TaxInputKind

PROJECTION = load("projection")
assert isinstance(PROJECTION, ProjectionFixture)


def run(case, scenario_id=None):
    return project(
        case.facts.resolve(),
        case.levers,
        case.owners,
        case.income_inputs,
        case.today,
        {loan.loan_id: loan.terms for loan in case.loans},
        scenario_id=scenario_id,
    )


@pytest.fixture(scope="module")
def results():
    return {case.id: run(case) for case in PROJECTION.cases}


@pytest.mark.rule
@pytest.mark.parametrize("case", PROJECTION.cases, ids=lambda c: c.id)
def test_projection_fixture(case, results):
    got = results[case.id]
    assert [y.year for y in got.years] == [y.year for y in case.expect.years], case.id
    for g, w in zip(got.years, case.expect.years, strict=True):
        assert_year(g, w, f"{case.id} {w.year}")
    if case.expect.sale is not None:
        assert_sale(got.sale, case.expect.sale, f"{case.id} sale")


def _case(case_id: str):
    return next(c for c in PROJECTION.cases if c.id == case_id)


def test_synthetic_rows_are_deterministic_and_trace_to_the_scenario():
    case = _case("baseline_no_growth_tax_free_sale")
    facts = case.facts.resolve()
    loans = {loan.loan_id: loan.terms for loan in case.loans}
    first = synthesize(facts, case.levers, loans, case.today)
    again = synthesize(facts, case.levers, loans, case.today)
    assert [r.allocation_id for r in first.all_rows()] == [
        r.allocation_id for r in again.all_rows()
    ]
    rows_2027 = first.rows[2027]
    # January's rent was received on 29 Dec 2026 (§11: 2027); it is not synthesized again.
    rent = [r for r in rows_2027 if r.category is C.RENT_COLD]
    assert [r.booking_date.month for r in rent] == list(range(2, 13))
    assert all(r.recurring and r.due_on == r.booking_date for r in rent)
    assert {first.refs[r.allocation_id].kind for r in rows_2027} == {"scenario", "schedule_entry"}
    loan_rows = [r for r in rows_2027 if r.category is C.LOAN_INTEREST]
    assert all(r.service_period.start.month == r.due_on.month for r in loan_rows)
    grundsteuer = [r.booking_date for r in rows_2027 if r.category is C.GRUNDSTEUER]
    assert grundsteuer == [
        date(2027, 2, 16),
        date(2027, 5, 16),
        date(2027, 8, 16),
        date(2027, 11, 16),
    ]


def test_upkeep_is_excluded_from_the_15pct_test():
    case = _case("upkeep_excluded_from_15pct")
    facts = case.facts.resolve()
    loans = {loan.loan_id: loan.terms for loan in case.loans}
    out = synthesize(facts, case.levers, loans, case.today)
    upkeep = [r for r in out.rows[2027] if r.category is C.REPAIRS]
    assert [(r.booking_date, r.amount) for r in upkeep] == [
        (date(2027, 6, 30), -case.levers.upkeep_per_year)
    ]
    (exclusion,) = [t for t in out.tax_inputs if t.allocation_id == upkeep[0].allocation_id]
    assert exclusion.kind is TaxInputKind.EXCLUDE_FROM_15PCT
    assert exclusion.value.reason == "annual_maintenance"


def test_projected_sources_name_the_saved_scenario(results):
    case = _case("baseline_no_growth_tax_free_sale")
    scenario_id = case.facts.resolve().property.id  # any id stands in for a saved row
    got = run(case, scenario_id=scenario_id)
    kinds = {s.kind for s in got.years[0].sources}
    assert {"scenario", "schedule_entry", "allocation", "tariff", "income_input"} <= kinds
    assert any(s.kind == "scenario" and s.id == scenario_id for s in got.years[0].sources)
    assert {a.code for a in got.assumptions} >= {"sale.on_31_december", "draft.form_provisional"}


def test_a_sale_year_not_after_today_is_refused():
    case = _case("baseline_no_growth_tax_free_sale")
    levers = case.levers.model_copy(update={"sale_year": 2026})
    with pytest.raises(ValueError):
        project(
            case.facts.resolve(),
            levers,
            case.owners,
            case.income_inputs,
            case.today,
            {loan.loan_id: loan.terms for loan in case.loans},
        )


def _with_hausgeld_paid_early(booked: date):
    """Baseline case A plus a Hausgeld (umlagefähig) line for January 2027 paid in December."""
    case = _case("baseline_no_growth_tax_free_sale")
    facts = case.facts.resolve()
    early = AllocationFact(
        allocation_id=UUID("000000f2-0000-4000-8000-000000000001"),
        booking_date=booked,
        amount=Decimal("-180.00"),
        category=C.HAUSGELD_UMLAGEFAEHIG,
        property_id=facts.property.id,
        recurring=True,
        service_period=ServicePeriod(start=date(2027, 1, 1), end=date(2027, 1, 31)),
        due_on=date(2027, 1, 1),
    )
    facts = facts.model_copy(update={"allocations": [*facts.allocations, early]})
    loans = {loan.loan_id: loan.terms for loan in case.loans}
    synthetic = synthesize(facts, case.levers, loans, case.today).rows[2027]
    rows = [r for r in synthetic if r.category is C.HAUSGELD_UMLAGEFAEHIG]
    got = project(facts, case.levers, case.owners, case.income_inputs, case.today, loans)
    return rows, got.years[0]


def test_a_cost_paid_early_but_counted_in_its_paid_year_leaves_no_gap():
    """Review F2: paid 15 Dec 2026, outside the ten days, so §11 books it in 2026. The
    synthetic Hausgeld rows are dated by the booking pattern (the 15th), not by the service
    month, so January 2027 must still get its row: 12 rows, 2,160.00 + 240.00 Grundsteuer."""
    rows, y2027 = _with_hausgeld_paid_early(date(2026, 12, 15))
    assert len(rows) == 12
    assert y2027.year == 2027 and y2027.umlagen_out == Decimal("2400.00")


def test_a_cost_paid_early_and_counted_in_the_next_year_replaces_one_row():
    """Paid 28 Dec 2026 and due 1 Jan 2027: inside the ten days, so §11 books it in 2027 and
    the year's earliest synthetic row is left out: 11 rows + the real one, still 2,400.00."""
    rows, y2027 = _with_hausgeld_paid_early(date(2026, 12, 28))
    assert len(rows) == 11
    assert min(r.booking_date for r in rows) == date(2027, 2, 28)
    assert y2027.umlagen_out == Decimal("2400.00")


@pytest.mark.parametrize("bescheid_year", [2025, 2024])
def test_a_bescheid_of_a_year_before_the_purchase_is_carried_forward(bescheid_year):
    """A Bescheid of a year before the purchase (the flat was bought in 2026) contains nothing
    of the property, so its zvE is the base as it stands: nothing is drafted for that year
    (for 2024 no rule set reaches back, so drafting it raised projection.no_rule_set).
    2026 and the projected years carry it forward."""
    case = _case("baseline_no_growth_tax_free_sale")
    bescheid = IncomeInputFact(
        id=UUID("000000f3-0000-4000-8000-000000000001"),
        kind=IncomeInputKind.BESCHEID_ZVE,
        tax_year=bescheid_year,
        document_id=UUID("000000f3-0000-4000-8000-000000000002"),
        value={"amount": "80000.00"},
    )
    facts = case.facts.resolve()
    loans = {loan.loan_id: loan.terms for loan in case.loans}
    actual = actual_year(facts, 2026, case.today, case.owners, [bescheid])
    got = project(facts, case.levers, case.owners, [bescheid], case.today, loans)
    for year in (actual, *got.years):
        effect = year.tax_effect
        assert effect is not None, year.year
        assert effect.carried_forward and effect.source == "bescheid"
        # T(zvE_base) is the tax on 80,000.00 itself: nothing subtracted for 2025.
        base_tax = total_tax(Decimal("80000.00"), registry.tariff(year.year), case.owners)
        assert effect.breakdown_without == base_tax, year.year
    assert got.sale is not None


def test_a_kitchen_s_afa_is_added_back_at_the_sale():
    """D94 through project(): C's sale inside ten years with a kitchen (D80) of 8,000.00 in
    the price. The sale adds back the kitchen's AfA of every year owned, the actual 2026
    included, next to the building's, and the gain takes both."""
    case = _case("useful_life_and_sale_inside_ten_years")
    facts = case.facts.resolve()
    kitchen = TaxInputFact.model_validate(
        {
            "id": UUID("000000f4-0000-4000-8000-000000000001"),
            "property_id": facts.property.id,
            "kind": "movable_asset",
            "tax_year": 2026,
            "value": {"label": "einbaukueche", "amount": "8000.00"},
        }
    )
    facts = facts.model_copy(update={"tax_inputs": [*facts.tax_inputs, kitchen]})
    loans = {loan.loan_id: loan.terms for loan in case.loans}
    actual = actual_year(facts, 2026, case.today, case.owners, case.income_inputs)
    got = project(facts, case.levers, case.owners, case.income_inputs, case.today, loans)
    owned = [actual, *got.years]
    s = got.sale
    assert s is not None and s.taxable
    movable = sum((y.afa_movable or Decimal("0") for y in owned), Decimal("0"))
    assert movable > 0
    assert s.afa_claimed_movable == movable
    assert s.afa_claimed_building == sum((y.afa or Decimal("0") for y in owned), Decimal("0"))
    assert s.afa_claimed == s.afa_claimed_building + s.afa_claimed_movable
    cost_rows = sum((c.amount for c in facts.cost_rows), Decimal("0"))
    basis = facts.property.purchase_price + cost_rows - s.afa_claimed
    assert s.gain == s.value - s.selling_costs - basis


@pytest.mark.parametrize(
    ("months", "cadence"),
    [("1", 1), ("2.5", 2), ("3", 3), ("4", 3), ("4.5", 3), ("5", 6), ("9", 6), ("11", 12)],
)
def test_snap_cadence(months, cadence):
    assert snap_cadence(Decimal(months)) == cadence


def _booked_through(facts, today: date):
    """Case A's facts as on `today`: the lines booked after it are not in yet."""
    return facts.model_copy(
        update={"allocations": [a for a in facts.allocations if a.booking_date <= today]}
    )


def test_the_running_year_s_forecast_months_count_in_the_sale():
    """Phase 10 §7.29 (f), D395: on 20 Nov 2026 case A's 2026 is still running (its lines up to
    that day, so none is booked twice); its forecast (rest_of_year, counted per basis) less the
    upkeep of the two months left and the tax difference joins 2026's cash flow in the sale, the
    actual year's own figures stay. No forecast row repeats a counted line of its basis and
    month. On 31 Dec nothing is forecast (the cases above)."""
    case = _case("baseline_no_growth_tax_free_sale")
    loans = {loan.loan_id: loan.terms for loan in case.loans}
    today = date(2026, 11, 20)
    facts = _booked_through(case.facts.resolve(), today)
    got = project(facts, case.levers, case.owners, case.income_inputs, today, loans)
    found = forecast_of(facts, loans, today)
    assert found is not None
    cash = found.rest.net_cash
    assert cash != 0 and got.rest_of_year_cash is not None
    # December's rent, NK, rate and Hausgeld; November's and December's bank fees
    assert found.rest.months == (11, 12)
    counted = {
        (a.category, a.tenancy_id or a.loan_id or a.category, a.booking_date.month)
        for a in counted_rows(facts, 2026)
    }
    for row in found.rest.rows:
        basis = row.basis if row.category in INCOME | LOAN else row.category
        assert (row.category, basis, row.month) not in counted
    upkeep = Decimal("100.00")  # 600.00 × 2 ÷ 12
    tax = cash - upkeep - got.rest_of_year_cash
    assert tax != 0  # the forecast's rows and the upkeep move the year's tax
    split = got.rest_of_year_split  # §7.29 (f) 3: the parts the flat's „Jahr für Jahr“ shows
    assert split is not None
    assert (split.year, split.from_month) == (2026, 11)
    assert (split.cash, split.upkeep, split.tax) == (cash, upkeep, tax)
    actual = actual_year(facts, 2026, today, case.owners, case.income_inputs)
    flows = {f.on: f.amount for f in got.sale.flows if f.kind == "cash_flow"}
    assert flows[date(2026, 12, 31)] == actual.net_cash + got.rest_of_year_cash
    assert split.forecast == got.rest_of_year_cash
    assert split.year_net_cash == flows[date(2026, 12, 31)]
    assert flows[date(2027, 12, 31)] == got.years[0].net_cash
    on_31_december = project(
        facts, case.levers, case.owners, case.income_inputs, date(2026, 12, 31), loans
    )
    assert on_31_december.rest_of_year_cash is None
    assert on_31_december.rest_of_year_split is None


def test_the_flat_s_running_year_before_tax_and_its_months():
    """Phase 10 §7.43 (b), D607: the card's year is the year so far before the tax
    effect (actual_year's net_cash + its tax effect) plus the forecast's net_cash, on the basis
    of „Diesen Monat erwartet“; it is held from the handover's month in the purchase year (else
    January) to the month the ownership ends in its year (else December)."""
    from hausbuch.services.performance import running_year_cash

    case = _case("baseline_no_growth_tax_free_sale")
    loans = {loan.loan_id: loan.terms for loan in case.loans}
    today = date(2026, 11, 20)
    facts = _booked_through(case.facts.resolve(), today)
    after_tax = actual_year(facts, 2026, today, case.owners, case.income_inputs)
    before_tax = actual_year_before_tax(facts, 2026, today)
    assert after_tax.tax_effect is not None and after_tax.tax_effect.effect != 0
    assert before_tax.tax_effect is None
    assert before_tax.net_cash == after_tax.net_cash + after_tax.tax_effect.effect
    found = forecast_of(facts, loans, today)
    assert found is not None
    handover = facts.property.purchase_date
    first = handover.month if handover.year == 2026 else 1
    # D608: only the lines of the months held (case A is handed over in its purchase year)
    held_rows = [a for a in counted_rows(facts, 2026) if line_month(a, 2026) >= first]
    cash = actual_year_before_tax(facts, 2026, today, rows=held_rows).net_cash
    assert running_year_cash(facts, loans, today) == (cash + found.rest.net_cash, first, 12)

    def held(update):
        prop = facts.property.model_copy(update=update)
        return running_year_cash(facts.model_copy(update={"property": prop}), loans, today)

    assert held({"ownership_ended_on": date(2026, 11, 30)})[1:] == (first, 11)
    # §7.46 (5), D632: the average starts with the first whole month held (a handover on the
    # 1st: that month; else the month after); none in the year when that is past December or
    # after the month the ownership ends
    assert held({"purchase_date": date(2026, 10, 2)})[1:] == (11, 12)
    assert held({"purchase_date": date(2026, 10, 1)})[1:] == (10, 12)
    assert held({"purchase_date": date(2026, 12, 15)}) is None
    sold = {"purchase_date": date(2026, 11, 2), "ownership_ended_on": date(2026, 11, 30)}
    assert held(sold) is None
    assert held({"purchase_date": date(2025, 12, 15)})[1:] == (1, 12)
    assert held({"purchase_date": date(2027, 1, 5)}) is None
    assert held({"ownership_ended_on": date(2025, 6, 30)}) is None
    whole = case.facts.resolve()
    on_31_december = running_year_cash(whole, loans, date(2026, 12, 31))
    assert on_31_december is not None
    year_rows = [a for a in counted_rows(whole, 2026) if line_month(a, 2026) >= first]
    assert (
        on_31_december[0]
        == actual_year_before_tax(whole, 2026, date(2026, 12, 31), rows=year_rows).net_cash
    )


def test_the_flat_s_average_leaves_out_the_lines_before_the_handover():
    """Phase 10 §7.43 (b), D608 (amends D607): the average's cash and its months cover the same
    months. Case A handed over on 1 Jun 2026: its lines of January to May (rent, loan, costs)
    are left out of the average, though the year's actuals still count them; a sale on
    30 Nov 2026 leaves out December's forecast too."""
    from hausbuch.services.performance import running_year_cash

    case = _case("baseline_no_growth_tax_free_sale")
    loans = {loan.loan_id: loan.terms for loan in case.loans}
    today = date(2026, 11, 20)
    booked = _booked_through(case.facts.resolve(), today)

    def with_property(**update):
        prop = booked.property.model_copy(update=update)
        return booked.model_copy(update={"property": prop})

    facts = with_property(purchase_date=date(2026, 6, 1))
    rows = counted_rows(facts, 2026)
    before = [a for a in rows if line_month(a, 2026) < 6]
    assert before and sum((a.amount for a in before), Decimal(0)) != 0
    held = [a for a in rows if line_month(a, 2026) >= 6]
    found = forecast_of(facts, loans, today)
    assert found is not None and min(found.rest.months) >= 6
    expected = actual_year_before_tax(facts, 2026, today, rows=held).net_cash
    expected += found.rest.net_cash
    assert running_year_cash(facts, loans, today) == (expected, 6, 12)
    whole = actual_year_before_tax(facts, 2026, today).net_cash + found.rest.net_cash
    assert expected != whole  # the actuals' year still counts January to May

    sold = with_property(ownership_ended_on=date(2026, 11, 30))
    found = forecast_of(sold, loans, today)
    assert found is not None and 12 in found.rest.months
    rows = counted_rows(sold, 2026)
    first = sold.property.purchase_date.month if sold.property.purchase_date.year == 2026 else 1
    kept = [a for a in rows if first <= line_month(a, 2026) <= 11]
    expected = actual_year_before_tax(sold, 2026, today, rows=kept).net_cash
    expected += rest_in_months(found.rest, first, 11)
    assert rest_in_months(found.rest, 12, 12) != 0  # December's forecast is left out
    assert running_year_cash(sold, loans, today) == (expected, first, 11)


def test_the_flat_s_average_leaves_out_the_handover_month_after_its_first():
    """Phase 10 §7.46 (5), D632 (amends D607, D608): a handover after the 1st leaves its month
    out of the average, as D608 leaves out the months before: case A handed over on
    15 Jun 2026 averages July to December, its June lines and forecast left out; the year's
    actuals still count them."""
    from hausbuch.services.performance import running_year_cash

    case = _case("baseline_no_growth_tax_free_sale")
    loans = {loan.loan_id: loan.terms for loan in case.loans}
    today = date(2026, 11, 20)
    booked = _booked_through(case.facts.resolve(), today)
    prop = booked.property.model_copy(update={"purchase_date": date(2026, 6, 15)})
    facts = booked.model_copy(update={"property": prop})
    rows = counted_rows(facts, 2026)
    june = [a for a in rows if line_month(a, 2026) == 6]
    assert june and sum((a.amount for a in june), Decimal(0)) != 0
    held = [a for a in rows if line_month(a, 2026) >= 7]
    found = forecast_of(facts, loans, today)
    assert found is not None
    expected = actual_year_before_tax(facts, 2026, today, rows=held).net_cash
    expected += rest_in_months(found.rest, 7, 12)
    assert running_year_cash(facts, loans, today) == (expected, 7, 12)
    with_june = actual_year_before_tax(facts, 2026, today, rows=held + june).net_cash
    assert with_june != actual_year_before_tax(facts, 2026, today, rows=held).net_cash


def test_a_first_rent_paid_before_the_first_full_month_is_still_forecast():
    """Phase 10 §7.46 (5), D632 (review of PR #1043): the forecast reads the same months as the
    actuals. Handed over on 15 Oct 2026, let from 1 Nov at 850.00 + 180.00; the first rent
    was paid on 28 Oct with no month in its text, so it counts in October, which the average
    leaves out. On 20 Nov the average is November and December at 1,030.00 each; the forecast
    of every row (October's payment taken as paid) had left November out (515.00 a month)."""
    from hausbuch.services.performance import running_year_cash

    whole = _case("baseline_no_growth_tax_free_sale").facts.resolve()
    tenancy = whole.tenancies[0]
    rent = tenancy.rents[0].model_copy(update={"effective_from": date(2026, 11, 1)})
    tenancy = tenancy.model_copy(update={"start_date": date(2026, 11, 1), "rents": [rent]})
    paid = [
        a.model_copy(update={"booking_date": date(2026, 10, 28), "value_date": None})
        for a in whole.allocations
        if a.booking_date == date(2026, 7, 2)
        and a.category in {C.RENT_COLD, C.OPERATING_COSTS_PREPAYMENT}
    ]
    assert sum((a.amount for a in paid), Decimal(0)) == Decimal("1030.00")
    prop = whole.property.model_copy(update={"purchase_date": date(2026, 10, 15)})
    facts = whole.model_copy(
        update={"property": prop, "tenancies": [tenancy], "allocations": paid, "loans": []}
    )
    assert running_year_cash(facts, {}, date(2026, 11, 20)) == (Decimal("2060.00"), 11, 12)


def test_no_step_at_new_year():
    """§7.29 (f) 2 (the review measured +330.00 here): on 31 Dec 2026 case A's 2027 is a
    projected year; on 1 Jan 2027 it is the year so far (January's rent, paid on 29 Dec) plus
    its forecast less the upkeep and the tax difference of the 12 months left. The sale's 2027
    cash flow, its profit and its IRR are the same on both days (no growth in case A)."""
    case = _case("baseline_no_growth_tax_free_sale")
    facts = case.facts.resolve()
    loans = {loan.loan_id: loan.terms for loan in case.loans}

    def on(today: date):
        return project(facts, case.levers, case.owners, case.income_inputs, today, loans)

    before, after = on(date(2026, 12, 31)), on(date(2027, 1, 1))
    assert before.rest_of_year_cash is None and after.rest_of_year_cash is not None

    def flow_2027(p) -> Decimal:
        (amount,) = [f.amount for f in p.sale.flows if f.kind == "cash_flow" and f.on.year == 2027]
        return amount

    assert abs(flow_2027(after) - flow_2027(before)) <= Decimal("0.01")
    assert abs(after.sale.profit - before.sale.profit) <= Decimal("0.01")
    assert after.sale.irr == before.sale.irr


def test_the_flat_s_average_splits_into_rows_that_add_up_exactly():
    """Phase 10 §7.47 8 (D641): the parts of the running year's cash (rent, flat rates, other
    income, Hausgeld, other costs, the loan) add up exactly to it, each its booked lines of
    the months held plus its share of the forecast, and their monthly averages add up exactly
    to the card's per_month (largest remainder). On the fixture's booked case and on the same
    flat handed over in June (lines before it left out), for every day of the year's second
    half (so every split of booked and forecast)."""
    from hausbuch.rules.performance import average_parts
    from hausbuch.rules.tax.rounding import cents
    from hausbuch.services.performance import running_year

    case = _case("baseline_no_growth_tax_free_sale")
    loans = {loan.loan_id: loan.terms for loan in case.loans}
    whole = case.facts.resolve()
    for day in range(1, 32, 3):
        for month in (7, 9, 11, 12):
            try:
                today = date(2026, month, day)
            except ValueError:
                continue
            booked = _booked_through(whole, today)
            for facts in (
                booked,
                booked.model_copy(
                    update={
                        "property": booked.property.model_copy(
                            update={"purchase_date": date(2026, 6, 1)}
                        )
                    }
                ),
            ):
                got = running_year(facts, loans, today)
                assert got is not None
                year, first, last, parts = got
                assert sum((p.year_amount for p in parts), Decimal(0)) == year
                keys = [p.key for p in parts]
                assert keys == [k for k in average_parts.PARTS if k in keys]
                assert {"rent_in", "loan"} <= set(keys)
                for part in parts:
                    assert sum((a.amount for a in part.lines), Decimal(0)) == part.booked
                    assert all(
                        average_parts.booked_part(a.category) == part.key for a in part.lines
                    )
                months = last - first + 1
                average = cents(year / months)
                monthly = average_parts.per_month([p.year_amount for p in parts], months, average)
                assert sum(monthly, Decimal(0)) == average
                for part, each in zip(parts, monthly, strict=True):
                    assert abs(each - part.year_amount / months) < Decimal("0.01")


def test_monthly_averages_round_by_the_largest_remainder():
    from hausbuch.rules.performance.average_parts import per_month

    d = Decimal
    # 100/3 = 33.333…, 200/3 = 66.666…, -50/3 = -16.666…: Σ = 250/3 = 83.33 half-up
    assert per_month([d("100"), d("200"), d("-50")], 3, d("83.33")) == [
        d("33.33"),
        d("66.67"),
        d("-16.67"),
    ]
    # ties go to the parts' order: 0.005 each, one cent left
    assert per_month([d("0.01"), d("0.01")], 2, d("0.01")) == [d("0.01"), d("0.00")]
    assert per_month([d("12.00")], 4, d("3.00")) == [d("3.00")]
