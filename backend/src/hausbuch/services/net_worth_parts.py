"""GET /net-worth/parts (docs/phases/phase-10.md §7.14, mockup 33h): the net worth card's panel
on Übersicht. Today's net worth as the parts that add up to it (rules/net_worth_parts.py) and,
per stored month-end, where its value change came from per kind. Computed on read, never
stored; every figure it starts from is another answer's own: the net worth (GET /net-worth),
the Anlagen total and its portfolios' payments (GET /assets/performance), the reserve and the
month-end series (GET /health)."""

from collections import defaultdict
from datetime import date

from sqlalchemy import Connection

from hausbuch.rules import net_worth_parts as R
from hausbuch.rules.health.figures import series
from hausbuch.schemas.enums import AccountKind
from hausbuch.schemas.household import NetWorthClass
from hausbuch.schemas.net_worth import NetWorthParts
from hausbuch.schemas.portfolio import PortfolioFlowKind

from .goal import _reserve_depots, reserve_today
from .health import _newest_run_figures, _totals, _window, household_levers, levers_one_off_codes
from .plan import _net_worth
from .plan_inputs import PlanInputs
from .portfolio_performance import assets_performance

_KIND_CLASS = {
    AccountKind.DEPOT: NetWorthClass.DEPOT,
    AccountKind.EXCHANGE: NetWorthClass.CRYPTO,
    AccountKind.WALLET: NetWorthClass.CRYPTO,
}


def net_worth_parts(conn: Connection, today: date) -> NetWorthParts:
    """GET /net-worth/parts on `today` (Berlin)."""
    inputs = PlanInputs(conn, today)
    levers = household_levers(conn)
    reads = inputs.ended_reads(levers_one_off_codes(levers))
    now = _net_worth(inputs, today)
    reserve = None
    if _window(reads).enough:
        reserve = reserve_today(conn, today, levers, reads, inputs, now)
    in_reserve = _reserve_depots(reserve) if reserve is not None else frozenset()
    performance = assets_performance(conn, today)
    split = R.parts(
        now.total,
        performance.total_eur,
        (p.figures.value_eur for p in performance.portfolios if p.account_id in in_reserve),
        None if reserve is None else reserve.amount,
    )
    flows: dict[NetWorthClass, list[R.Flow]] = defaultdict(list)
    for portfolio in performance.portfolios:
        cls = _KIND_CLASS.get(portfolio.kind)
        if cls is None:
            continue
        for flow in portfolio.flows:
            start = flow.kind is PortfolioFlowKind.START
            flows[cls].append(R.Flow(on=flow.on, amount=flow.amount_eur, start=start))
    stored = _newest_run_figures(conn)
    points = series(_totals(stored), [r.household for r in reads.values() if r.closed.closed])
    months = []
    for before, after in zip(points, points[1:], strict=False):
        if after.change is None or before.month_end not in stored:
            continue
        months.append(
            R.month_kinds(
                stored[before.month_end][1], stored[after.month_end][1], flows, after.other
            )
        )
    return NetWorthParts(
        on=today,
        total=now.total,
        investments=split.investments,
        assets_total=performance.total_eur,
        reserve_depots=sum(1 for p in performance.portfolios if p.account_id in in_reserve),
        reserve=None if reserve is None else reserve.amount,
        other=split.other,
        months=months,
    )
