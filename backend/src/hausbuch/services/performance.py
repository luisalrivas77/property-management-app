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
from hausbuch.rules.performance import average_parts
from hausbuch.rules.performance import rest_of_year as R
from hausbuch.rules.performance.flat_rate import flat_rate_check
from hausbuch.rules.performance.projection import actual_year_before_tax, actual_years, project
from hausbuch.rules.performance.rest_of_year import LoanRate, loan_rate
from hausbuch.rules.tax import registry
from hausbuch.rules.tax._common import RunYears, of_year
from hausbuch.rules.tax.spekulation import tax_free_from
from hausbuch.schemas.allocation import AllocationCategory as C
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

from . import plan_inputs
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
    loans = {loan.id: loan.terms for loan in list_loans(conn, facts.property.id)}
    found = R.forecast_of(facts, loans, today)
    if found is None:
        return None
    got = found.rest
    kinds = {key: "tenancy" for key in found.tenancy_keys}
    kinds |= {key: "loan" for key in found.loan_keys}
    return RestOfYear(
        year=today.year,
        first_month=found.first_month,
        booked_from=found.booked_from,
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


def first_full_month(handover: date) -> date:
    """Phase 10 §7.46 (5), D632: the first whole calendar month a flat is held, as its 1st: the
    handover's month when the handover is on the 1st, else the month after."""
    if handover.day == 1:
        return handover
    if handover.month == 12:
        return date(handover.year + 1, 1, 1)
    return date(handover.year, handover.month + 1, 1)


def running_year_cash(
    facts: DraftFacts, loans: Mapping[Any, Any], today: date
) -> tuple[Decimal, int, int] | None:
    """running_year's (cash, first month, last month), the card's average without its parts."""
    got = running_year(facts, loans, today)
    return None if got is None else (got[0], got[1], got[2])


def running_year(
    facts: DraftFacts, loans: Mapping[Any, Any], today: date
) -> tuple[Decimal, int, int, list[average_parts.Part]] | None:
    """Phase 10 §7.43 (b), D607 (9 Dec 2026, amends D605): the running year's cash before the tax
    effect, on the basis of „Diesen Monat erwartet“ (rent and flat rates in, Hausgeld, the loan
    rate and the other costs out), and the months the flat is held in the year: the year so far
    (actual_year_before_tax's net_cash: GET …/performance/actuals' `net_cash` of the year plus
    its tax effect) plus the forecast of the months left (`rest_of_year.net_cash`); on
    31 December the year's figure alone. The months run from the handover's month (January
    before the purchase year) to December, or to the month of the end of ownership in its year:
    (cash, first month, last month). None when the flat is not held in today's year. From the
    card's own draft facts and loans' terms: no read. Raises RuleError for a loan whose terms
    never amortise.

    D608 (9 Dec 2026, amends D607): the cash and the months cover the same months: only the
    lines that belong to the months held (rest_of_year.line_month: a loan payment booked before
    the handover is left out) and the forecast's rows of those months. The lines before the
    handover still count everywhere else (the year's actuals, the payback, the sale).

    D632 (10 Dec 2026, §7.46 (5), amends D607 and D608): the months start with the first whole
    calendar month held (first_full_month), so a handover after the 1st leaves its own month's
    lines and forecast out of this average as well. None when that month is not in today's
    year (a handover after 1 December) or comes after the month the ownership ends.

    Phase 10 §7.47 8 (D641): also the parts of that cash (rules.performance.average_parts:
    rent, flat rates, other income, Hausgeld, other costs, the loan), each its booked lines of
    the months held and its share of the forecast; their year amounts add up to the cash."""
    prop = facts.property
    year = today.year
    ended = prop.ownership_ended_on
    if prop.purchase_date.year > year or (ended is not None and ended.year < year):
        return None
    full = first_full_month(prop.purchase_date)
    if full.year > year:
        return None
    first = full.month if full.year == year else 1
    last = ended.month if ended is not None and ended.year == year else 12
    if first > last:
        return None
    rows = R.counted_rows(facts, year)
    held = R.in_months(rows, year, first, last)
    current = actual_year_before_tax(facts, year, today, rows=held)
    found = R.forecast_of(facts, loans, today, rows=held)
    rest = R.rest_in_months(found.rest, first, last) if found is not None else Decimal(0)
    ahead = [r for r in found.rest.rows if first <= r.month <= last] if found is not None else []
    return current.net_cash + rest, first, last, average_parts.split(held, ahead)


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
    saved sale year that is no longer after today's year leaves it None.

    Phase 10 §7.32 (f), D417: without overrides, the projection of the scenario (named, else
    the property's default in force) is one of every page's shared reads, kept per data
    version and day (`property_projection`): the goal's flats (services.plan.flat_scenarios)
    and Immobilien's projection compute it once between writes to what it reads."""
    typed = {k: v for k, v in (overrides or {}).items() if v is not None}
    if not typed:
        if scenario_id is None:
            found = default_scenario(conn, property_id)
            scenario_id = None if found is None else found.id
        key = ("property_projection", property_id, scenario_id, today)
        shown = plan_inputs.keep(
            conn, key, lambda c: _projection(c, property_id, today, scenario_id)
        )
        if compare:  # the route's read (§7.28 (e))
            house_prices = value_growth_history(conn, shown.scenario, today)
            shown = shown.model_copy(update={"house_prices": house_prices})
        return shown
    facts = _facts(conn, property_id, today)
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


def _projection(
    conn: Connection, property_id: UUID, today: date, scenario_id: UUID | None
) -> Projection:
    """The projection of `scenario_id`'s levers (None: the defaults), nothing overridden."""
    facts = _facts(conn, property_id, today)
    levers, used_id = _levers(conn, facts, today, scenario_id, {})
    loans = {loan.id: loan.terms for loan in list_loans(conn, property_id)}
    owners, inputs, contexts = owner_profiles(conn), income_facts(conn), tax_contexts(conn)
    return project(
        facts, levers, owners, inputs, today, loans, scenario_id=used_id, contexts=contexts
    )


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
