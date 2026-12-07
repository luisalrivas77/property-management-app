"""A property's performance on read (docs/phases/phase-4.md §5.3–§5.5, §8, D85–D89).

Nothing here is stored (D59, D86): every call reads the property's draft facts (the same
services/tax.draft_facts the Anlage V uses, so the rent on the Planung screen equals the
Anlage V rent line), the household's income inputs and owner profiles (step 1), the loans'
terms and, for a projection, the levers of a saved scenario, and runs the pure rules in
hausbuch.rules.performance.

Projection levers: the scenario named by `scenario_id` (a row of this property, in force or
not, so a past scenario can be looked at), else the property's default scenario in force, else
the Levers defaults with the sale year = the first year whose 31 December is on or after the
§23 date (2036 for a contract of March 2026), never before next year; without a contract date
the sale year is today's year + the rule set's speculation years. Each scalar lever can be
overridden per request (D87: the screen's ± buttons) without writing anything; the per-loan
follow-up rate comes from the scenario only. A sale year not after today's year is refused
(`scenario.sale_year_before_today`).
"""

from collections.abc import Callable, Mapping
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Connection

from hausbuch.rules.errors import SCENARIO_SALE_YEAR_BEFORE_TODAY
from hausbuch.rules.goal import risks
from hausbuch.rules.goal.series import house_price_series
from hausbuch.rules.loan_schedule import build_schedule
from hausbuch.rules.performance import rest_of_year as R
from hausbuch.rules.performance.flat_rate import flat_rate_check
from hausbuch.rules.performance.projection import actual_years, project
from hausbuch.rules.performance.rest_of_year import LoanRate, loan_rate
from hausbuch.rules.performance.synthesize import _covered as covered_months
from hausbuch.rules.performance.synthesize import cost_templates
from hausbuch.rules.tax import registry
from hausbuch.rules.tax._common import RunYears, of_year
from hausbuch.rules.tax.spekulation import tax_free_from
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.enums import OperatingCostsTerms
from hausbuch.schemas.performance import (
    Actuals,
    BridgeChange,
    FlatRateCheck,
    ForecastRow,
    Levers,
    Projection,
    RestOfYear,
    SaleCompared,
    ValueGrowthHistory,
    YearFigures,
    YearKind,
    YearPaidOut,
)
from hausbuch.schemas.tax import DraftFacts

from .errors import NotFoundError, RuleViolationError
from .flat_rate_plans import property_plans
from .income_inputs import income_facts, owner_profiles
from .loans import list_loans
from .return_inputs import tax_contexts
from .scenarios import SCENARIO, default_scenario, get_scenario
from .tax import draft_facts

LOAN_CATEGORIES = frozenset({C.LOAN_INTEREST, C.LOAN_PRINCIPAL})


def _facts(conn: Connection, property_id: UUID, today: date) -> DraftFacts:
    """The property's draft facts (NotFoundError for an unknown property)."""
    return draft_facts(conn, property_id, tax_year=today.year, today=today)


def performance_actuals(conn: Connection, property_id: UUID, *, today: date) -> Actuals:
    """GET /properties/{id}/performance/actuals: every owned year from the purchase year through
    today's, the last one partial before 31 Dec. Every owned year is needed (the projection's
    §23 add-back and profit sum them all), so none is skipped: a purchase year before the
    first rule set raises RuleError projection.no_rule_set, one before the first tariff file
    tariff.no_file (§8 error codes); the projection raises the same."""
    facts = _facts(conn, property_id, today)
    years = actual_years(
        facts, today, owner_profiles(conn), income_facts(conn), contexts=tax_contexts(conn)
    )
    rates = _loan_rates(facts, [y.year for y in years])
    current = years[-1] if years else None
    rest = None
    if current is not None and current.kind is YearKind.ACTUAL_PARTIAL:
        rest = forecast_rest_of_year(conn, facts, today, current.net_cash)
        if rest is not None:
            rest = rest.model_copy(update={"booked_from": _booked_from(facts, current.year)})
    return Actuals(
        property_id=property_id,
        years=years,
        paid_out=[paid_out(y, rates.get(y.year)) for y in years],
        rest_of_year=rest,
    )


def paid_out(year: YearFigures, rate: LoanRate | None = None) -> YearPaidOut:
    """Phase 10 §7.14 (mockup 33j frame 7): the year's cash paid out as the loan's rate
    (interest + principal) and the other costs (running costs + Umlagen paid out); the two
    add to cash_out exactly (rules/performance/year_figures sums the same four). §7.28 (g):
    the months with a loan payment and the one monthly rate, when `rate` is given and its
    months × rate is the year's loan payments."""
    loan_payments = year.interest + year.principal_repaid
    one = None
    if rate is not None and rate.rate is not None and rate.rate * rate.months == loan_payments:
        one = rate.rate
    return YearPaidOut(
        year=year.year,
        loan_payments=loan_payments,
        other_costs=year.running_costs + year.umlagen_out,
        loan_months=rate.months if rate is not None else 0,
        loan_rate=one,
    )


def _booked_from(facts: DraftFacts, year: int) -> int | None:
    """§7.28 (g): the first month a line counted in `year` belongs to (its service month,
    else its booking month; January for a line of an earlier year counted in this one)."""
    rule_set = registry.rule_set_or_latest(year)
    rows = of_year(facts.allocations, year, rule_set, RunYears(facts.allocations)(rule_set))
    months = []
    for a in rows:
        day = a.service_period.start if a.service_period else a.booking_date
        months.append(day.month if day.year == year else (1 if day.year < year else 12))
    return min(months, default=None)


def _loan_rates(facts: DraftFacts, years: list[int]) -> dict[int, LoanRate]:
    """§7.28 (g): per year the loan payments §5.1 counts in it (as the year's figures do), by
    their service month, else their booking month."""
    run_years = RunYears(facts.allocations)
    out = {}
    for year in years:
        rule_set = registry.rule_set_or_latest(year)
        rows = of_year(facts.allocations, year, rule_set, run_years(rule_set))
        out[year] = loan_rate(
            (
                (a.service_period.start.month if a.service_period else a.booking_date.month),
                a.amount,
            )
            for a in rows
            if a.category in LOAN_CATEGORIES
        )
    return out


def forecast_rest_of_year(
    conn: Connection, facts: DraftFacts, today: date, so_far: Decimal
) -> RestOfYear | None:
    """§7.28 (f), D388: the running year's forecast (rules/performance/rest_of_year) from the
    tenancies' rent rows, the loans' schedules (their own terms) and the cost lines; `so_far`
    is the actual year's net cash. None when the year is over or the handover is after it."""
    prop = facts.property
    year = today.year
    if today >= date(year, 12, 31) or prop.purchase_date.year > year:
        return None
    first = prop.purchase_date.month if prop.purchase_date.year == year else 1
    tenancies = [
        R.Tenancy(
            key=t.id,
            start=t.start_date,
            end=t.end_date,
            included=t.operating_costs_terms is OperatingCostsTerms.INCLUDED,
            rents=[
                R.RentRow(r.effective_from, r.cold_rent, r.operating_costs_prepayment)
                for r in t.rents
            ],
        )
        for t in facts.tenancies
    ]
    loans = {
        loan.id: [
            R.Entry(e.due_on, e.interest, e.principal)
            for e in build_schedule(loan.terms).entries
            if e.due_on.year == year
        ]
        for loan in list_loans(conn, prop.id)
        if loan.terms is not None
    }
    booked = {key: months for key, (months, _) in covered_months(facts.allocations, year).items()}
    costs = [
        R.CostLine(t.category, t.line.booking_date, t.line.amount, t.cadence, t.line.allocation_id)
        for t in cost_templates(facts.allocations, today)
    ]
    got = R.rest_of_year(today, first, tenancies, loans, booked, costs)
    kinds = {t.key: "tenancy" for t in tenancies} | {key: "loan" for key in loans}
    return RestOfYear(
        year=year,
        first_month=first,
        through_month=got.through_month,
        months=list(got.months),
        rows=[
            ForecastRow(
                month=r.month,
                category=r.category,
                amount=r.amount,
                basis=kinds.get(r.basis, "allocation"),
                basis_id=r.basis,
            )
            for r in got.rows
        ],
        rent_in=got.rent_in,
        umlagen_in=got.umlagen_in,
        loan_payments=got.loan_payments,
        other_costs=got.other_costs,
        net_cash=got.net_cash,
        year_net_cash=so_far + got.net_cash,
    )


def compare_sales(before: Projection, after: Projection) -> SaleCompared:
    """Phase 10 §7.14 (mockup 33j frames 5, 5c): the sale of `before` (the scenario's own
    levers) against `after` (with the request's overrides): its figures, the profit's change
    and every bridge row's change, so that the changes sum to the profit's change."""
    old = {row.key: row.amount for row in before.sale.bridge}
    new = {row.key: row.amount for row in after.sale.bridge}
    keys = [row.key for row in after.sale.bridge] + [k for k in old if k not in new]
    zero = Decimal("0.00")
    return SaleCompared(
        levers=before.scenario,
        value=before.sale.value,
        profit=before.sale.profit,
        cagr=before.sale.cagr,
        sale_tax=before.sale.sale_tax,
        profit_change=after.sale.profit - before.sale.profit,
        bridge=[
            BridgeChange(
                key=key,
                before=old.get(key, zero),
                after=new.get(key, zero),
                change=new.get(key, zero) - old.get(key, zero),
            )
            for key in keys
        ],
    )


def default_sale_year(facts: DraftFacts, today: date) -> int:
    """The first year whose 31 Dec is on or after the §23 date, never before next year."""
    prop = facts.property
    rule_set = registry.rule_set_or_latest(today.year)
    if prop.notarized_on is not None:
        year = tax_free_from(prop.notarized_on, rule_set).year
    else:
        year = today.year + rule_set.speculation_years
    return max(year, today.year + 1)


def _levers(
    conn: Connection,
    facts: DraftFacts,
    today: date,
    scenario_id: UUID | None,
    overrides: Mapping[str, Any],
) -> tuple[Levers, UUID | None]:
    property_id = facts.property.id
    if scenario_id is not None:
        scenario = get_scenario(conn, scenario_id)
        if scenario is None or scenario.property_id != property_id:
            raise NotFoundError(SCENARIO, scenario_id)
    else:
        scenario = default_scenario(conn, property_id)
    if scenario is not None:
        base = scenario.levers.model_dump(mode="json")
    else:
        base = {"sale_year": default_sale_year(facts, today)}
    # A lever out of bounds raises pydantic's ValidationError: a 422 validation error.
    levers = Levers.model_validate(base | {k: v for k, v in overrides.items() if v is not None})
    if levers.sale_year <= today.year:
        raise RuleViolationError(
            [SCENARIO_SALE_YEAR_BEFORE_TODAY],
            f"the sale year {levers.sale_year} is not after {today.year}: the projection"
            " starts next January",
        )
    return levers, scenario.id if scenario is not None else None


def performance_projection(
    conn: Connection,
    property_id: UUID,
    *,
    today: date,
    scenario_id: UUID | None = None,
    overrides: Mapping[str, Any] | None = None,
    compare: bool = False,
) -> Projection:
    """GET /properties/{id}/performance/projection (see the module doc for the levers).
    NotFoundError for an unknown property or a scenario of another property; RuleViolation
    scenario.sale_year_before_today. With `compare` (the route) and any lever overridden,
    `compared` holds the sale without the overrides against this one (compare_sales); a
    saved sale year that is no longer after today's year leaves it None."""
    facts = _facts(conn, property_id, today)
    typed = {k: v for k, v in (overrides or {}).items() if v is not None}
    levers, used_id = _levers(conn, facts, today, scenario_id, typed)
    loans = {loan.id: loan.terms for loan in list_loans(conn, property_id)}
    owners, inputs, contexts = owner_profiles(conn), income_facts(conn), tax_contexts(conn)

    def run(chosen: Levers) -> Projection:
        return project(
            facts, chosen, owners, inputs, today, loans, scenario_id=used_id, contexts=contexts
        )

    shown = run(levers)
    if compare:  # the route's read (§7.28 (e)); the other callers want the figures only
        shown = shown.model_copy(update={"house_prices": value_growth_history(conn, levers, today)})
    if not (compare and typed):
        return shown
    try:
        saved, _ = _levers(conn, facts, today, scenario_id, {})
    except RuleViolationError:
        return shown
    if saved == levers:
        return shown
    return shown.model_copy(update={"compared": compare_sales(run(saved), shown)})


def value_growth_history(
    conn: Connection, levers: Levers, today: date
) -> ValueGrowthHistory | None:
    """§7.28 (e), D387: D316's check of the value growth against the German house price index,
    over the years from today's month to the sale's 31 Dec (at least 1)."""
    from .plan import advice_mode  # services.plan reads this module

    months_left = (levers.sale_year - today.year) * 12 + 12 - today.month
    found = risks.house_prices(
        levers.value_growth, house_price_series(), months_left, advice_mode(conn)
    )
    if found is None:
        return None
    return ValueGrowthHistory(
        window_years=found.window_years,
        windows=found.windows,
        reached=found.reached,
        never=found.never,
        thin=found.thin,
    )


def growth_projector(
    conn: Connection, property_id: UUID, *, today: date, scenario_id: UUID
) -> tuple[Levers, Decimal, Callable[[Decimal], Projection]]:
    """Phase 10 §7.9 (e) items 1, 2 (the goal's property scenario): the saved scenario's
    levers, the value its growth compounds from (its value today, else the price, as
    rules/performance/projection's `_value`), and its projection with only the yearly value
    growth replaced. The growth is not validated, so a fall in value (down to −50 %) can be
    projected; the scenario's own bounds still hold for what a person saves. The facts are read
    once and each growth projected once."""
    facts = _facts(conn, property_id, today)
    levers, used_id = _levers(conn, facts, today, scenario_id, {})
    loans = {loan.id: loan.terms for loan in list_loans(conn, property_id)}
    owners, inputs, contexts = owner_profiles(conn), income_facts(conn), tax_contexts(conn)
    base = levers.today_value if levers.today_value is not None else facts.property.purchase_price
    done: dict[Decimal, Projection] = {}

    def at(growth: Decimal) -> Projection:
        if growth not in done:
            done[growth] = project(
                facts,
                levers.model_copy(update={"value_growth": growth}),
                owners,
                inputs,
                today,
                loans,
                scenario_id=used_id,
                contexts=contexts,
            )
        return done[growth]

    return levers, base, at


def property_flat_rate_check(conn: Connection, property_id: UUID, *, today: date) -> FlatRateCheck:
    """GET /properties/{id}/flat-rate-check (D155): the Pauschale rise test from the same draft
    facts as the Anlage V (confirmed allocations, tax inputs in force, tenancies with their rent
    rows in force). It needs no rule set and no tariff, so a property the actuals refuse is
    still checked. NotFoundError for an unknown property. D155 (g): with the property's
    Wirtschaftspläne (services/flat_rate_plans.py)."""
    facts = _facts(conn, property_id, today)
    return flat_rate_check(facts, today, plans=property_plans(conn, property_id))
