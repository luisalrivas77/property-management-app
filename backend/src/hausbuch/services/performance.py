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
from hausbuch.rules.performance.flat_rate import flat_rate_check
from hausbuch.rules.performance.projection import actual_years, project
from hausbuch.rules.tax import registry
from hausbuch.rules.tax.spekulation import tax_free_from
from hausbuch.schemas.performance import (
    Actuals,
    BridgeChange,
    FlatRateCheck,
    Levers,
    Projection,
    SaleCompared,
    YearFigures,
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
    return Actuals(property_id=property_id, years=years, paid_out=[paid_out(y) for y in years])


def paid_out(year: YearFigures) -> YearPaidOut:
    """Phase 10 §7.14 (mockup 33j frame 7): the year's cash paid out as the loan's rate
    (interest + principal) and the other costs (running costs + Umlagen paid out); the two
    add to cash_out exactly (rules/performance/year_figures sums the same four)."""
    return YearPaidOut(
        year=year.year,
        loan_payments=year.interest + year.principal_repaid,
        other_costs=year.running_costs + year.umlagen_out,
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
    if not (compare and typed):
        return shown
    try:
        saved, _ = _levers(conn, facts, today, scenario_id, {})
    except RuleViolationError:
        return shown
    if saved == levers:
        return shown
    return shown.model_copy(update={"compared": compare_sales(run(saved), shown)})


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
