"""The Plan row on GET /assets/performance (docs/phases/phase-10.md §7.14; mockups 33f frames 1,
6–6c, 10c, 10d, 33g frames 1, 6, 6b, 33i frames 6, 6b): ETF and Krypto each against the
household's plan; also Übersicht's legend percents (rules/kind_shares.py). The arithmetic
and the word are rules/kind_plan.py; this module reads:

- the default household scenario's levers (services.health.household_levers): the rates typed
  per kind (`value_change`), the adopted path (`goal_path`: its monthly amount and its day
  adopted) and the saved split (`investment_split`, else the split the path stored that day);
- which ended months are closed (D231, services.health.closed_month_facts), from the plan's
  first month on;
- the history of adopted paths (services.adopted_paths, §7.27 (b), D379): the paths before
  the one in force, whose months the paid-in long view splits at each change;
- the purchases per kind in those months (services.plan.plan_lines,
  rules/investment_split.bought), a reserve account left out as GET /household-plan's
  „noch nicht angelegt“ leaves it out.

Read only, nothing stored; `rule_version()` (rules/health, rules/plan) is untouched.
"""

from datetime import date
from decimal import Decimal

from sqlalchemy import Connection

from hausbuch.rules import investment_split as X
from hausbuch.rules import kind_plan as K
from hausbuch.rules.health.figures import reserve_set
from hausbuch.rules.health.window import closed
from hausbuch.rules.kind_shares import whole_percents
from hausbuch.schemas.plan import HouseholdLevers, InvestmentSplit, PlanClass
from hausbuch.schemas.portfolio import AssetsPerformance, KindPlan

from .adopted_paths import AdoptedPath, adopted_paths
from .health import closed_month_facts, ended_months, household_levers
from .plan import account_kinds, plan_lines, rental_account_ids
from .portfolio_performance import assets_performance


def assets_performance_with_plans(conn: Connection, today: date) -> AssetsPerformance:
    """GET /assets/performance: the figures (services/portfolio_performance.py) and the Plan
    rows. Only this read carries them; the other readers of the figures do not need them."""
    return with_plans(conn, today, assets_performance(conn, today))


def with_plans(conn: Connection, today: date, performance: AssetsPerformance) -> AssetsPerformance:
    """`performance` with its `etf_plan` and `crypto_plan` set, and Übersicht's legend
    percents (rules/kind_shares.py)."""
    levers = household_levers(conn)
    plans = kind_plans(conn, today, levers, performance)
    percents = whole_percents(
        {
            "etf": performance.etf.value_eur,
            "crypto": performance.crypto.value_eur,
            "property": performance.property_equity_eur,
        }
    )
    return performance.model_copy(
        update={
            "etf_plan": plans[PlanClass.DEPOT],
            "crypto_plan": plans[PlanClass.CRYPTO],
            "kind_percents": percents,
        }
    )


def kind_plans(
    conn: Connection, today: date, levers: HouseholdLevers, performance: AssetsPerformance
) -> dict[PlanClass, KindPlan | None]:
    path = levers.goal_path
    split: InvestmentSplit | None = levers.investment_split or (
        None if path is None else path.investment_split
    )
    rates = levers.value_change
    returns = {
        PlanClass.DEPOT: performance.etf.yearly_return,
        PlanClass.CRYPTO: performance.crypto.yearly_return,
    }
    closed_months: list[str] = []
    bought: dict[str, dict[PlanClass, Decimal]] = {}
    earlier: list[AdoptedPath] = []
    if path is not None and split is not None:
        # §7.27 (b), D379: the paths adopted before this one, for the long view's parts
        history = adopted_paths(conn)
        if history and history[-1].same(path):
            earlier = history[:-1]
        start = K.first_month(earlier[0].adopted_on if earlier else path.adopted_on)
        months = [m for m in ended_months(today) if m >= start]
        facts = closed_month_facts(conn, months, today) if months else {}
        closed_months = [m for m in months if closed(facts[m]).closed]
        if closed_months:
            rental = rental_account_ids(conn)
            reserve = reserve_set(
                ((a, k, a in rental) for a, k in account_kinds(conn).items()),
                levers.reserve_accounts,
            )
            lines = plan_lines(conn, closed_months)
            bought = {m: X.bought(lines, [m], reserve) for m in closed_months}
    out: dict[PlanClass, KindPlan | None] = {}
    for kind in (PlanClass.DEPOT, PlanClass.CRYPTO):
        share = None if split is None else _share(split, kind)
        out[kind] = K.kind_plan(
            K.KindPlanInputs(
                yearly_return=returns[kind],
                rate=rates.depot if kind is PlanClass.DEPOT else rates.crypto,
                monthly=None if path is None or split is None else path.monthly,
                share=share,
                since=None if path is None or split is None else path.adopted_on,
                closed=closed_months,
                bought={m: b.get(kind, Decimal("0.00")) for m, b in bought.items()},
                earlier=tuple(
                    K.EarlierPlan(
                        since=e.adopted_on,
                        monthly=e.monthly,
                        share=None if e.split is None else _share(e.split, kind),
                    )
                    for e in earlier
                ),
            )
        )
    return out


def _share(split: InvestmentSplit, kind: PlanClass) -> Decimal:
    return split.depot if kind is PlanClass.DEPOT else split.crypto
