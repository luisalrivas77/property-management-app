"""`GET /household-goal/details` (phase 10 §7.14, mockup 33c v17): the figures Ziel's side panels
show beside GET /household-goal, every one read off that answer, the inputs it was computed from
(services.goal.goal_inputs, the same kept reads) or the stored rows; the rule functions are
called, never changed or re-implemented. Read only: no row, no event. What no stored figure
holds is left out (schemas/goal_details.py says which and why)."""

import math
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

from sqlalchemy import Connection, select

from hausbuch.db.tables import account as account_table
from hausbuch.rules import investment_split as X
from hausbuch.rules.budget import fixed_budget as FB
from hausbuch.rules.budget.budget import class_of
from hausbuch.rules.budget.invest_budget import compute_goal_month_progress
from hausbuch.rules.goal import GoalInputs, current_month
from hausbuch.rules.goal import history as H
from hausbuch.rules.goal.goal import (
    need_walk,
    path_months,
    path_walk,
    percent,
    reached_in,
    real_months,
    room_ways_out,
    walked_path,
    without_one_offs,
)
from hausbuch.rules.plan import savings_plans as S
from hausbuch.rules.plan import spending as SP
from hausbuch.rules.plan.levers import add_months
from hausbuch.rules.plan.projection import walk
from hausbuch.schemas.allocation import TransferLegSource
from hausbuch.schemas.budget import FixedBudgetView
from hausbuch.schemas.enums import AccountKind, AccountPurpose
from hausbuch.schemas.goal import (
    GoalInvestment,
    GoalLiveProgress,
    GoalPathActionKind,
    GoalTracking,
    HouseholdGoal,
)
from hausbuch.schemas.goal_details import (
    GoalDetails,
    GoalKeptPlan,
    GoalMonthProgress,
    GoalNetWorthParts,
    GoalPathGap,
    GoalPlanFrom,
    GoalPlanWants,
    GoalRateHistory,
    GoalRatePart,
    GoalReserveAt,
    GoalReserveNeed,
    GoalWalkMonth,
    GoalWalkParts,
    GoalWindow,
    GoalWithoutOneOffs,
)
from hausbuch.schemas.household import BudgetClass, NetWorthClass
from hausbuch.schemas.net_worth import NetWorth
from hausbuch.schemas.plan import GoalKind, HouseholdLevers, PlanClass, SurplusKey

from .fixed_budget import BudgetReads, bridges, reads_and_view
from .goal import GoalReads, goal_inputs, goal_of, with_path
from .goal_tracking import goal_tracking
from .health import _window, key_figures, levers_one_off_codes, unlinked_investment_transfers
from .household import month_bounds
from .household_events import _above as _events_above
from .plan import LINK_MARGIN, _balances, _scenario, plan_lines
from .plan_inputs import PlanInputs
from .transfers import _current_links, list_links

ZERO = Decimal("0.00")
RATE_PLACES = Decimal("0.001")


def goal_details(conn: Connection, today: date) -> GoalDetails:
    inputs = PlanInputs(conn, today)
    row = _scenario(conn, None, inputs)
    if row is None or row.levers.goal is None:
        return GoalDetails()
    levers = row.levers
    reads = inputs.ended_reads(levers_one_off_codes(levers))
    built = goal_inputs(conn, today, row, levers, reads, inputs)
    if isinstance(built, HouseholdGoal):  # below three closed months
        return GoalDetails()
    answer = with_path(goal_of(built, inputs), built, levers)
    out: dict = {"one_offs": _planned(levers, built), "plans_monthly": _plans(answer)}
    if out["one_offs"]:
        out["one_offs_total"] = sum((o.amount for o in out["one_offs"]), ZERO)
    if answer.target is not None and answer.value_today is not None:
        out["missing"] = max(ZERO, answer.target - answer.value_today)
    if levers.goal.kind is GoalKind.NET_WORTH:
        out["parts"] = net_worth_parts(built.now)
    path = answer.goal_path
    if path is not None:
        plan_from = _plan_from(answer)
        need = answer.more_saving
        if plan_from is not None and need is not None:
            out["above_need"] = plan_from.extra - need.extra
        out["plan_from"] = plan_from
        out |= _walk(built, answer)
        out |= _rates(built, answer, levers)
        out |= _windows(built, answer)
    r, view = reads_and_view(conn, today, row, inputs)
    out |= _spent(view)
    out["plan_wants"] = plan_wants(view, answer)
    if path is not None and out.get("plan_from") is not None:
        out |= _bridges(r, answer, out["plan_from"], built)
        out["kept_plan"] = _kept_plan(r, answer, built)
    tracked = goal_tracking(conn, today)
    out |= _tracked(conn, today, levers, reads, inputs, tracked)
    out["reserve_need"] = reserve_need(built)
    out |= walks_in_parts(built.goal, answer)
    out["without_one_offs"] = _without(built, answer, reads, today)
    if path is not None:
        out["month_progress"] = _month_progress(conn, today, answer, built, view, r, levers, inputs)
    out["live_progress"] = _live_progress(today, answer, levers, tracked)
    return GoalDetails(**out)


def _month_progress(
    conn: Connection,
    today: date,
    answer: HouseholdGoal,
    built: GoalReads,
    view: FixedBudgetView,
    r: BudgetReads,
    levers: HouseholdLevers,
    inputs: PlanInputs,
) -> GoalMonthProgress | None:
    path = answer.goal_path
    if path is None:
        return None
    adopted = path.adopted
    followed = answer.choice is not None and answer.choice.investment == GoalInvestment.PATH
    current = adopted is not None and followed and not adopted.moved
    effective_monthly = (
        adopted.monthly
        if current and adopted is not None and adopted.monthly is not None
        else path.monthly
    )
    if effective_monthly is None:
        return None
    month = current_month(today)
    start, end = month_bounds(month)

    save = next((a for a in path.actions if a.kind is GoalPathActionKind.SAVE_MONTHLY), None)
    keep = next((a for a in path.actions if a.kind is GoalPathActionKind.KEEP_RESERVE), None)

    if save is not None and save.amount_depot is not None and save.amount_crypto is not None:
        depot_target: Decimal | None = save.amount_depot
        crypto_target: Decimal | None = save.amount_crypto
        total_target = depot_target + crypto_target
    else:
        depot_target = None
        crypto_target = None
        if current and adopted is not None and adopted.monthly is not None:
            total_target = adopted.monthly
        elif save is not None and save.amount is not None:
            total_target = save.amount
        else:
            total_target = effective_monthly

    acc = account_table.c
    acct_info = {
        row.id: (AccountKind(row.kind), AccountPurpose(row.purpose))
        for row in conn.execute(select(acc.id, acc.kind, acc.purpose))
    }

    live_reserve = built.plan.reserve or built.parts.reserve
    reserve_accounts = live_reserve.accounts
    reserve_depots = {
        a.account_id for a in reserve_accounts if a.kind is AccountKind.DEPOT and a.counted
    } | {
        aid
        for aid in levers.reserve_accounts.added
        if aid not in levers.reserve_accounts.removed
        and acct_info.get(aid, (None, None))[0] is AccountKind.DEPOT
    }
    reserve_savings = {
        a.account_id for a in reserve_accounts if a.kind is AccountKind.BANK_SAVINGS and a.counted
    }

    lines = list(plan_lines(conn, [month]))
    direct_depot = ZERO
    direct_crypto = ZERO
    for link in list_links(conn, start=start - LINK_MARGIN, end=end + LINK_MARGIN):
        out_leg, in_leg = link.out_leg, link.in_leg
        if (
            out_leg.source is not TransferLegSource.TRANSACTION
            or out_leg.amount is None
            or out_leg.amount >= 0
            or not start <= out_leg.booked_on <= end
        ):
            continue
        out_meta = acct_info.get(out_leg.account_id)
        in_meta = acct_info.get(in_leg.account_id)
        out_kind = out_leg.account_kind or (out_meta[0] if out_meta else None)
        out_purpose = out_meta[1] if out_meta else None
        into_kind = in_leg.account_kind or (in_meta[0] if in_meta else None)
        if in_leg.account_id in reserve_depots or into_kind is None:
            continue
        if out_leg.account_id in reserve_savings and into_kind in X.PURCHASE_KINDS:
            if X.PURCHASE_KINDS[into_kind] is PlanClass.DEPOT:
                direct_depot += -out_leg.amount
            else:
                direct_crypto += -out_leg.amount
        elif (
            out_purpose is AccountPurpose.PRIVATE
            and out_kind
            not in (
                AccountKind.BANK_SAVINGS,
                AccountKind.DEPOT,
                AccountKind.EXCHANGE,
                AccountKind.WALLET,
            )
            and into_kind is AccountKind.WALLET
        ):
            lines.append(
                S.PlanLine(out_leg.booked_on, out_leg.amount, in_leg.account_id, into_kind)
            )

    linked_out_ids = {
        r.out_transaction_id for r in _current_links(conn) if r.out_transaction_id is not None
    }
    unlinked_sources = {
        aid
        for aid, (kind, purpose) in acct_info.items()
        if purpose is AccountPurpose.PRIVATE
        and kind in (AccountKind.BANK_CURRENT, AccountKind.BANK_SAVINGS)
    }
    for (
        _tx_id,
        src_id,
        booked_on,
        signed_amount,
        target_id,
        target_kind,
        _target_label,
    ) in unlinked_investment_transfers(conn, start, end, unlinked_sources, linked_out_ids):
        if target_id in reserve_depots or target_kind not in X.PURCHASE_KINDS:
            continue
        if src_id in reserve_savings:
            if X.PURCHASE_KINDS[target_kind] is PlanClass.DEPOT:
                direct_depot += -signed_amount
            else:
                direct_crypto += -signed_amount
        elif acct_info[src_id][0] is AccountKind.BANK_CURRENT:
            lines.append(S.PlanLine(booked_on, signed_amount, target_id, target_kind))

    buys = X.bought(lines, [month], reserve_depots)

    prepared = built.parts.prepared
    set_aside_now = sum(
        (p.from_above for p in (prepared.events if prepared is not None else ())), ZERO
    )
    above = _events_above(built.plan, built.parts, levers, set_aside_now)
    if above.to_invest > 0 and above.per_month > 0:
        reserve_slice_target: Decimal | None = above.per_month
        reserve_above_total: Decimal | None = above.to_invest
        reserve_spread_months: int | None = above.months
    else:
        reserve_slice_target = None
        reserve_above_total = None
        reserve_spread_months = None

    if keep is not None:
        reserve_current: Decimal | None = live_reserve.amount
        reserve_target: Decimal | None = live_reserve.target
    else:
        reserve_current = None
        reserve_target = None

    pw = plan_wants(view, answer)
    if pw is not None:
        wants_budget: Decimal | None = pw.planned
    else:
        view_wants = (
            adopted.wants_budget_total
            if current and adopted is not None
            else path.wants_budget_total
        )
        cut = next((a for a in path.actions if a.kind is GoalPathActionKind.WANTS_CUT), None)
        wants_none = next(
            (a for a in path.actions if a.kind is GoalPathActionKind.WANTS_NONE), None
        )
        wants_budget = (
            view_wants
            if cut is not None
            else (
                wants_none.amount
                if wants_none is not None and wants_none.amount is not None
                else view_wants
            )
        )

    if wants_budget is not None:
        if view.judgement is not None:
            wants_spent: Decimal | None = sum(
                (j.spent for j in view.judgement if j.budget_class is BudgetClass.WANT), ZERO
            )
        else:
            now_read = inputs.reads([month], r.codes)[month]
            codes = SP.month_spending(
                now_read.private.cashflow,
                now_read.private.lines,
                now_read.one_off_ids,
                now_read.one_off_codes,
            )
            wants_spent = sum(
                (
                    v
                    for c, v in codes.items()
                    if class_of(c, levers.budget_class_overrides, r.codes) is BudgetClass.WANT
                ),
                ZERO,
            )
    else:
        wants_spent = None

    return compute_goal_month_progress(
        month=month,
        depot_target=depot_target,
        crypto_target=crypto_target,
        total_target=total_target,
        non_reserve_buys_depot=buys.get(PlanClass.DEPOT, ZERO),
        non_reserve_buys_crypto=buys.get(PlanClass.CRYPTO, ZERO),
        direct_savings_reserve_depot=direct_depot,
        direct_savings_reserve_crypto=direct_crypto,
        reserve_slice_target=reserve_slice_target,
        reserve_above_total=reserve_above_total,
        reserve_spread_months=reserve_spread_months,
        reserve_current=reserve_current,
        reserve_target=reserve_target,
        wants_spent=wants_spent,
        wants_budget=wants_budget,
    )


def net_worth_parts(now: NetWorth) -> GoalNetWorthParts:
    """Frame 13 step 1 from today's net worth (GET /net-worth): its classes, the rest `other`."""
    by = now.by_class
    invested = by.get(NetWorthClass.DEPOT, ZERO) + by.get(NetWorthClass.CRYPTO, ZERO)
    accounts = by.get(NetWorthClass.BANK, ZERO)
    known = invested + accounts + now.property_estimate - now.loan_balances
    return GoalNetWorthParts(
        on=now.on,
        invested=invested,
        accounts=accounts,
        property_estimate=now.property_estimate,
        loan_balances=now.loan_balances,
        other=now.total - known,
        total=now.total,
    )


def _plan_from(answer: HouseholdGoal) -> GoalPlanFrom | None:
    """The plan card's amount and how it comes about: the adopted path's while followed and
    not moved, else the path's (the screen's pathView); None without a monthly amount."""
    path = answer.goal_path
    assert path is not None
    adopted = path.adopted
    followed = answer.choice is not None and answer.choice.investment == GoalInvestment.PATH
    if adopted is not None and followed and not adopted.moved:
        monthly, extra = adopted.monthly, adopted.extra
        if monthly is None or extra is None:
            return None
        return GoalPlanFrom(anlegbar=monthly - extra, extra=extra, monthly=monthly)
    if path.monthly is None or path.extra is None:
        return None
    return GoalPlanFrom(anlegbar=path.anlegbar, extra=path.extra, monthly=path.monthly)


def _planned(levers: HouseholdLevers, built: GoalReads) -> list:
    """The levers' one-offs after the newest closed month (the plan ignores the others)."""
    months = built.parts.months
    newest = months[-1].month if months else current_month(built.goal.today)
    return sorted((o for o in levers.one_offs if o.month > newest), key=lambda o: o.month)


def _plans(answer: HouseholdGoal) -> Decimal | None:
    path = answer.goal_path
    if path is None or path.today is None or not path.today.plans:
        return None
    return sum((p.monthly for p in path.today.plans), ZERO)


def _walk(built: GoalReads, answer: HouseholdGoal) -> dict:
    """Frame 15 step 2: the walk GoalPath.plan_reached is read from, to the due month. Only for a
    net-worth goal: the walk's months carry the net worth, which another goal is not measured
    by (a reserve goal walks the reserve row)."""
    assert answer.goal_path is not None and answer.target is not None
    if built.goal.goal.kind is not GoalKind.NET_WORTH:
        return {}
    months = path_months(built.goal, walked_path(answer))  # §7.24 (b) 1, D356
    if not months:
        return {}
    crossing = next((m for m, v in months if v >= answer.target), None)
    return {
        "walk": [GoalWalkMonth(month=m, net_worth=v) for m, v in months],
        "crossing": crossing,
        "due_value": months[-1][1],
    }


def _rates(built: GoalReads, answer: HouseholdGoal, levers: HouseholdLevers) -> dict:
    """Frame 17: each class's typed rate × its share of the split (with a split), and how often
    each reference series reached the class's typed rate (the funds when a funds rate is typed,
    each coin held today when a crypto rate is)."""
    p = built.goal.projection
    path = answer.goal_path
    assert path is not None
    vc = levers.value_change
    out: dict = {}
    if p is not None and p.split is not None and path.typed_rate is not None:
        depot = vc.depot if vc.depot is not None else ZERO
        funds_part = (p.split.depot * depot / 100).quantize(RATE_PLACES, ROUND_HALF_UP)
        out["rate_parts"] = [
            GoalRatePart(asset_class="depot", rate=depot, share=p.split.depot, part=funds_part),
            GoalRatePart(
                asset_class="crypto",
                rate=vc.crypto if vc.crypto is not None else ZERO,
                share=p.split.crypto,
                part=path.typed_rate - funds_part,
            ),
        ]
    if answer.months_left is None:
        return out
    years = H.window_years(answer.months_left)
    history = built.goal.history
    series = []
    if history.funds is not None and vc.depot is not None:
        series.append((history.funds, vc.depot))
    if vc.crypto is not None:
        held = built.goal.invested.coins
        series += [(s, vc.crypto) for k, s in sorted(history.coins.items()) if held.get(k, 0) > 0]
    rows = []
    for s, rate in series:
        products = H.window_products(s.returns, years)
        if products:
            rows.append(
                GoalRateHistory(
                    key=s.key,
                    rate=rate,
                    windows=len(products),
                    reached=H.reached(rate, products, years),
                    first_year=min(s.returns),
                    last_year=max(s.returns),
                )
            )
    return out | {"rate_history": rows, "window_years": years}


def _windows(built: GoalReads, answer: HouseholdGoal) -> dict:
    """Frame 20 step 3: step 2's mix (rules/goal/goal._step_2's own calls) run by run."""
    path = answer.goal_path
    i = built.goal
    assert path is not None
    if (
        path.return_needed is None
        or i.projection is None
        or answer.months_left is None
        or i.goal.kind is not GoalKind.NET_WORTH
    ):
        return {}
    p = real_months(i.projection)
    years = H.window_years(answer.months_left)
    first = add_months(current_month(i.today), 1)
    coming = walk(p, until=i.goal.year_end, extra=path.room, extra_from=first).invested
    mix = H.mix_of(i.invested, p.split, i.history, years, future=coming)
    if isinstance(mix, H.NoCount):
        return {}
    wanted = (1 + Fraction(path.return_needed)) ** years
    ys = sorted(mix.returns)
    runs = []
    for k in range(len(ys) - years + 1):
        run = ys[k : k + years]
        if run[-1] - run[0] != years - 1:
            continue
        product = math.prod((1 + mix.returns[y] for y in run), start=Fraction(1))
        runs.append(
            GoalWindow(
                first_year=run[0],
                last_year=run[-1],
                yearly_return=H.annualised(product, years),
                reached=product >= wanted,
            )
        )
    return {"windows": runs, "window_years": years}


def _spent(view: FixedBudgetView) -> dict:
    """Frame 21: the running month's regular spending on the saved budget's categories so far
    (GET /household-budget/fixed's `judgement`), only with a saved budget."""
    if view.judgement is None:
        return {}
    return {"spent_month": view.month, "spent_so_far": sum((j.spent for j in view.judgement), ZERO)}


def _tracked(
    conn: Connection,
    today: date,
    levers: HouseholdLevers,
    reads: dict,
    inputs: PlanInputs,
    tracked: GoalTracking,
) -> dict:
    """Frames 8, 22: the signed gap to the path per tracked month-end; frame 8: the reserve at
    the newest of them, from that month-end's stored run."""
    rows = tracked.rows
    gaps = [
        GoalPathGap(month_end=r.month_end, gap=r.net_worth - r.path_net_worth)
        for r in rows
        if r.path_net_worth is not None
    ]
    out: dict = {"path_gaps": gaps}
    if not rows:
        return out
    newest = max(r.month_end for r in rows)
    run, balances, balance_rows = _balances(inputs, newest)
    if run is None:
        return out
    reserve = key_figures(
        conn,
        reads,
        _window(reads),
        levers,
        balances=balances,
        debt_figure=None,
        today=today,
        balance_rows=balance_rows,
    ).reserve
    if reserve is not None:
        out["reserve_at"] = GoalReserveAt(
            month_end=newest,
            amount=reserve.amount,
            target=reserve.target,
            full=reserve.amount >= reserve.target,
        )
    return out


def _live_progress(
    today: date,
    answer: HouseholdGoal,
    levers: HouseholdLevers,
    tracked: GoalTracking,
) -> GoalLiveProgress | None:
    """Live goal progress for an adopted, followed net-worth plan against its next or last
    closed milestone."""
    if (
        answer.goal is None
        or answer.goal.kind is not GoalKind.NET_WORTH
        or answer.goal_path is None
        or answer.goal_path.adopted is None
        or answer.choice is None
        or answer.choice.investment != GoalInvestment.PATH
        or levers.goal_path is None
    ):
        return None
    closed_rows = [r for r in tracked.rows if r.path_net_worth is not None]
    if closed_rows:
        last = closed_rows[-1]
        assert last.path_net_worth is not None
        actual_nw = last.net_worth
        target_nw = last.path_net_worth
        return GoalLiveProgress(
            as_of=last.month_end,
            milestone_month=last.month_end.strftime("%Y-%m"),
            actual_net_worth=actual_nw,
            target_net_worth=target_nw,
            gap=actual_nw - target_nw,
            percent=percent(actual_nw, answer.target) if answer.target is not None else None,
            is_first_month=False,
            closed_months=len(closed_rows),
            tracked_from=None,
        )
    months = levers.goal_path.months
    if not months or answer.value_today is None:
        return None
    curr_m = current_month(today)
    match = next((p for p in months if p.month == curr_m), None)
    if match is None:
        match = next((p for p in months if p.month >= curr_m), None)
    if match is None:
        match = months[-1]
    actual_nw = answer.value_today
    target_nw = match.net_worth
    return GoalLiveProgress(
        as_of=today,
        milestone_month=match.month,
        actual_net_worth=actual_nw,
        target_net_worth=target_nw,
        gap=actual_nw - target_nw,
        percent=percent(actual_nw, answer.target) if answer.target is not None else None,
        is_first_month=True,
        closed_months=0,
        tracked_from=tracked.tracked_from,
    )


__all__ = ["goal_details", "net_worth_parts"]


def reserve_need(built: GoalReads) -> GoalReserveNeed | None:
    """Frame 12 step 2: the reserve's target months and its need, split into the need-class
    means and the flat's shortfall (the reserve the goal read, GET /health's)."""
    r = built.parts.reserve
    if not r.need_codes:  # no need-class spending: the need names no parts
        return GoalReserveNeed(target_months=r.target_months, need=r.need)
    needs = sum(r.need_codes.values(), ZERO)
    return GoalReserveNeed(
        target_months=r.target_months, need=r.need, needs=needs, flat_shortfall=r.need - needs
    )


def walk_parts(newest_closed: str, walk) -> GoalWalkParts | None:
    """The walk's parts as the panels show them: with a sale in the walk (proceeds not 0) the
    flat's growth, the loans repaid and the proceeds are one row, „Verkauf der Wohnung“."""
    parts = None if walk is None else walk.parts
    if parts is None:
        return None
    flat = {"property_growth": parts.property_growth, "repaid": parts.repaid, "sale": ZERO}
    if parts.proceeds != 0:
        flat = {
            "property_growth": ZERO,
            "repaid": ZERO,
            "sale": parts.property_growth + parts.repaid + parts.proceeds,
        }
    return GoalWalkParts(
        start_month=newest_closed,
        month=parts.month,
        start=parts.start,
        paid_in=parts.paid_in,
        interest=parts.interest,
        invested_growth=parts.invested_growth,
        net_worth=parts.net_worth,
        **flat,
    )


def walks_in_parts(i: GoalInputs, answer: HouseholdGoal) -> dict:
    """Frames 12 and 15: the need's walk and the plan's walk in parts, a net-worth goal only
    (the parts are the net worth's). The need's walk is left out when its due month lies below
    the target: a goal reached earlier in its year needs no extra, and its walk may dip by
    December (phase 10 §7.14, 4 Dec 2026), so it would show a sum ending under the goal."""
    if i.goal.kind is not GoalKind.NET_WORTH or i.projection is None or answer.target is None:
        return {}
    newest = i.projection.basis.newest_closed
    out: dict = {}
    more = answer.more_saving
    if answer.noetig is not None and more is not None and more.extra is not None:
        parts = walk_parts(newest, need_walk(i, more.extra))
        due = i.goal.year_end
        if parts is not None and parts.month == due and parts.net_worth >= answer.target:
            out["need_parts"] = parts
            out["need_over"] = parts.net_worth - answer.target
    walked = walked_path(answer)  # §7.24 (b) 1, D356: the adopted plan while tracked
    if walked is not None:
        parts = walk_parts(newest, path_walk(i, walked))
        if parts is not None and parts.month == i.goal.year_end:
            out["plan_parts"] = parts
    return out


def _without(
    built: GoalReads, answer: HouseholdGoal, reads: dict, today: date
) -> GoalWithoutOneOffs | None:
    """Frame 16: this year's closed months' one-off spending added back to today's net worth
    (the bank row the walk starts from), walked without the planned one-offs; a net-worth goal
    only (a reserve goal's walk starts from the reserve, which the bank row does not move);
    None without a figure to compare or without one-off spending this year."""
    i = built.goal
    if i.goal.kind is not GoalKind.NET_WORTH:
        return None
    if i.projection is None or answer.target is None or answer.value_today is None:
        return None
    year = f"{today.year:04d}"
    closed = [r for m, r in reads.items() if m.startswith(year) and r.closed.closed]
    added = sum((r.household.one_off_spending for r in closed), ZERO)
    if added <= 0:
        return None
    other = without_one_offs(i, added)
    path = walked_path(answer)  # §7.24 (b) 1, D356: the adopted plan while tracked
    on_plan = path is not None and (answer.tracked is not None or path.plan_reached is not None)
    if on_plan:
        assert path is not None
        with_walk, without_walk = path_walk(i, path), path_walk(other, path)
    else:
        assert other.projection is not None
        with_walk, without_walk = walk(i.projection), walk(other.projection)
    if with_walk is None or without_walk is None:
        return None
    return GoalWithoutOneOffs(
        year=today.year,
        added_back=added,
        value_today=answer.value_today,
        value_without=answer.value_today + added,
        on_plan=on_plan,
        reached=reached_in(i.goal, with_walk, answer.target),
        reached_without=reached_in(i.goal, without_walk, answer.target),
    )


def _bridges(r, answer: HouseholdGoal, plan_from: GoalPlanFrom, built: GoalReads) -> dict:  # noqa: ANN001
    """§7.18 (d), D332: the two chains (services.fixed_budget `bridges`); the saved budget
    while the adopted plan is followed and not moved (as `_plan_from` reads its amount)."""
    path = answer.goal_path
    assert path is not None
    adopted = path.adopted
    followed = answer.choice is not None and answer.choice.investment == GoalInvestment.PATH
    saved = adopted is not None and followed and not adopted.moved
    rental = built.plan.surplus.amount(SurplusKey.MEAN_RENTAL_CASH)
    one, two = bridges(r, plan_from.anlegbar, plan_from.extra, rental, saved=saved)
    return {"budget_bridge": one, "cuts_bridge": two}


def _kept_plan(r, answer: HouseholdGoal, built: GoalReads) -> GoalKeptPlan | None:  # noqa: ANN001
    """§7.18 (c) 4, D331: with a keep in force, the extra the goal needs at the typed rates
    (route 2's `more_saving`) less the room under the keeps, with the two ways out; None
    without a keep, without that extra or when nothing is missing."""
    path = answer.goal_path
    if not (r.keeps.categories or r.keeps.fixed) or path is None or answer.more_saving is None:
        return None
    missing = FB.kept_missing(answer.more_saving.extra, path.room)
    if missing <= 0:
        return None
    ways = room_ways_out(built.goal, path.room)
    if ways is None:
        return GoalKeptPlan(missing=missing, room=path.room)
    later, due_value, months = ways
    return GoalKeptPlan(
        missing=missing, room=path.room, later=later, smaller=due_value, smaller_months=months
    )


def plan_wants(view: FixedBudgetView, answer: HouseholdGoal) -> GoalPlanWants | None:
    """Frames 5, 12, 21: when the plan asks for more saving than today (`extra` above 0) and
    its budget lowers the wants, the wants of the usual month, of the plan's budget and the
    lines it lowers, read off GET /household-budget/fixed's proposal (the plan's cut is that
    proposal, §7.15 „The plan reads the proposal“); None when the plan cuts nothing."""
    path = answer.goal_path
    sides = view.sides
    if path is None or path.extra is None or path.extra <= 0 or sides is None:
        return None
    cuts = [
        c for c in sides.proposal_changes if c.budget_class is BudgetClass.WANT and c.difference < 0
    ]
    if not cuts:
        return None
    return GoalPlanWants(
        usual=sides.usual.want, planned=sides.proposal.want, cuts=cuts, kept=view.kept
    )
