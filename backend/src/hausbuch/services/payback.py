"""The way back to the own money put into each property, for Übersicht's property tile (Luis,
21 Nov 2026: „Both“). Read only, inside the caller's workspace transaction; nothing stored.

Per property it composes what exists, re-deriving nothing:

- the own money put in: services.property_equity (rules.property_equity.paid_in);
- the actual years: phase 4's actual_years over the same facts, owners, income inputs and
  tax contexts as GET /properties/{id}/performance/actuals;
- the projected years: phase 4's project() with the levers GET /properties/{id}/performance/
  projection uses without a scenario id (the default scenario, else the defaults), so the
  break-even year reads the same years as Planung;
- today's value and loan balance: the net worth's own lines for the property on today
  (services.net_worth._from_handover: estimate_on_day's estimate, each loan by its schedule
  with the default scenario's follow-up rate), so the value equals NetWorth.property_estimate
  and the balance NetWorth.loan_balances for one property on the same day;
- the sale today: rules.performance.projection.sale_today, phase 4's sale() on those figures.

A property is left out of the totals, with a reason, when it has no paid_in (no price, sold),
is not handed over yet (phase 4 has no actual year and the net worth no estimate for it), has
a loan whose schedule cannot be computed, or when its actual years or the sale raise a rule
error (no rule set or tariff for a year): one such property must not blank the tile for every
property.

The projection is read on its own: when it raises (a default scenario whose sale year is not
after today's, which happens to every scenario once its sale year arrives, or no rule set for
a projected year), only the projected years, the break-even year and the sale year are
missing, under projection_error_code; the cash back, its percent and the sale today stay. The
sale today's selling-cost rate is the default scenario's lever read without the projection's
sale-year check (Planung's own check is not relaxed).
"""

from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection

from hausbuch.rules.errors import RuleError
from hausbuch.rules.performance import money_weighted as MW
from hausbuch.rules.performance import payback as rules
from hausbuch.rules.performance.projection import project, sale_today
from hausbuch.schemas.net_worth import NetWorthLineKind as L
from hausbuch.schemas.performance import (
    Levers,
    NoPercentReason,
    PropertiesPayback,
    PropertyPayback,
    YearKind,
)
from hausbuch.schemas.tax import DraftFacts

from .income_inputs import income_facts, owner_profiles
from .loans import list_loans
from .net_worth import _from_handover as net_worth_lines
from .performance import _levers, default_sale_year
from .properties import list_properties
from .property_equity import paid_in_with_facts
from .return_inputs import tax_contexts
from .scenarios import default_scenario


def _selling_costs_rate(conn: Connection, facts: DraftFacts, today: date) -> Decimal:
    """The default scenario's selling-cost rate (else the lever's default), as _levers reads
    it but without its check that the sale year is after today's: a stale scenario still
    prices a sale today."""
    scenario = default_scenario(conn, facts.property.id)
    if scenario is not None:
        return scenario.levers.selling_costs_rate
    return Levers.model_validate({"sale_year": default_sale_year(facts, today)}).selling_costs_rate


def properties_payback(conn: Connection, *, today: date) -> PropertiesPayback:
    """Every property of the workspace (by label) with its payback, and the totals."""
    # The draft facts read once per property for the request: properties_paid_in's read is
    # performance._facts' (the same arguments), and nothing is written in between.
    paid, read = paid_in_with_facts(conn, today=today)
    props = {p.id: p for p in list_properties(conn)}
    owners = owner_profiles(conn)
    inputs = income_facts(conn)
    contexts = tax_contexts(conn)
    out = []
    for row in paid.properties:
        prop = props[row.property_id]
        if row.paid_in is None:
            out.append(rules.left_out(row, row.reason or "no_purchase_price"))
            continue
        if prop.purchase_date > today:
            out.append(rules.left_out(row, "before_handover"))
            continue
        lines = net_worth_lines(conn, prop, today, [])
        failing = [line for line in lines if line.kind is L.LOAN and line.value_eur is None]
        if failing:
            out.append(rules.left_out(row, "loan_not_valued", loan_id=failing[0].loan_id))
            continue
        value = sum((line.value_eur for line in lines if line.kind is L.PROPERTY), rules.ZERO)
        balance = -sum((line.value_eur for line in lines if line.kind is L.LOAN), rules.ZERO)
        try:
            facts = read[prop.id]
            loans = {loan.id: loan.terms for loan in list_loans(conn, prop.id)}
            rate = _selling_costs_rate(conn, facts, today)
            sold, actual, assumptions = sale_today(
                facts,
                owners,
                inputs,
                today,
                loans,
                value=value,
                loan_balance=balance,
                selling_costs_rate=rate,
                contexts=contexts,
            )
        except RuleError as exc:  # RuleViolationError is one too
            out.append(rules.left_out(row, "not_computable", exc.code))
            continue
        projected, sale_year, projection_error, forecast = [], None, None, None
        try:
            levers, scenario_id = _levers(conn, facts, today, None, {})
            projection = project(
                facts,
                levers,
                owners,
                inputs,
                today,
                loans,
                scenario_id=scenario_id,
                contexts=contexts,
            )
            projected, sale_year = projection.years, levers.sale_year
            forecast = projection.rest_of_year_cash  # §7.29 (f), D395
        except RuleError as exc:
            projection_error = exc.code
        out.append(
            rules.payback(
                row,
                actual,
                projected,
                sale_year,
                sold,
                rate,
                sale_assumptions=assumptions,
                projection_error_code=projection_error,
                forecast=forecast,
            )
        )
    dates = {row.property_id: props[row.property_id].purchase_date for row in paid.properties}
    return _with_percent(rules.total([_one_percent(p, dates, today) for p in out]), dates, today)


_ACTUAL = (YearKind.ACTUAL, YearKind.ACTUAL_PARTIAL)


def _flows(p: PropertyPayback, bought: date, today: date) -> list[MW.Flow]:
    """Phase 10 §7.16 (b) 2: the own money put in on the purchase date, then each actual year's
    net cash with its sign turned (cash back is money out), spread over the part of that year
    the property was held up to today."""
    flows = [MW.Flow(day=bought, amount=p.paid_in)]
    for y in p.years:
        if y.kind not in _ACTUAL:
            continue
        first = max(bought, date(y.year, 1, 1))
        last = min(date(y.year, 12, 31), today)
        if last < first:  # cannot happen for an actual year; a guard, never a negative span
            last = first
        flows.append(MW.Flow(day=first, until=last, amount=-y.net_cash))
    return flows


def _fields(weighted: MW.MoneyWeighted, tax_open: bool) -> dict[str, object]:
    if tax_open:
        return {"no_percent": NoPercentReason.TAX_OPEN, "average_invested_eur": weighted.average}
    return {
        "money_weighted_percent": weighted.percent,
        "average_invested_eur": weighted.average,
        "no_percent": None if weighted.no_percent is None else NoPercentReason(weighted.no_percent),
    }


def _one_percent(p: PropertyPayback, dates: dict[UUID, date], today: date) -> PropertyPayback:
    """„Gewinn bei Verkauf heute“ ÷ the average money invested (D327); none with a reason."""
    if p.reason is not None or p.paid_in is None or p.sale_today is None:
        return p
    weighted = MW.money_weighted(_flows(p, dates[p.property_id], today), p.sale_today.profit, today)
    return p.model_copy(update=_fields(weighted, p.sale_today.tax_not_computed))


def _with_percent(
    total: PropertiesPayback, dates: dict[UUID, date], today: date
) -> PropertiesPayback:
    """profit_today ÷ the counted properties' average money invested, their flows together."""
    counted = [
        p for p in total.properties if p.reason is None and p.paid_in is not None and p.sale_today
    ]
    if not counted:
        return total
    flows = [f for p in counted for f in _flows(p, dates[p.property_id], today)]
    weighted = MW.money_weighted(flows, total.profit_today, today)
    tax_open = any(p.sale_today is not None and p.sale_today.tax_not_computed for p in counted)
    return total.model_copy(update=_fields(weighted, tax_open))
