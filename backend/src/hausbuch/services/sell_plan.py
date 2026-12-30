"""The „Verkaufsplan“ with a goal price per purchase, and its ready marks
(docs/phases/phase-10.md §7.26 (a), (b); D369–D373).

`sell_plan` is GET /holdings/crypto/sell-plan: the crypto holdings (the kept part every page
shares, phase 10 D350) and the household goal, each read once, handed to `rules.sell_plan`;
with „Nachkaufen senkt den Schnitt“ (phase 10 §7.33 (c), D422–D425, `rules.coin_average`) from
the same two: the adopted plan's monthly crypto amount and each coin's average. Read only.

`record_marks` appends a coin's `asset.sell_ready` / `asset.sell_unready` event when its state
changed since its last mark (D372). It writes, so never a GET: after the daily price fetch
(jobs.fetch_prices), after „Jetzt aktualisieren“ (jobs.refresh_crypto) and right after a plan
change (§7.47 3, D636: the adopt, a scenario write that changes the default's plan, a
withdraw; api.routes.household_plan). The reminder `crypto.sell_ready` is computed on read
from those marks (services.reminders.sell_ready_coins).
"""

from collections import defaultdict
from datetime import date

from sqlalchemy import Connection, func, select

from hausbuch.rules import coin_average as A
from hausbuch.rules import sell_plan as S
from hausbuch.schemas.chain import LotSource
from hausbuch.schemas.events import EventType, SellReadyMarked
from hausbuch.schemas.goal import HouseholdGoal
from hausbuch.schemas.holdings import CryptoHoldings
from hausbuch.schemas.plan import GoalKind, HouseholdScenario
from hausbuch.schemas.sell_plan import CoinRebuy, SellNoGoal, SellPlan, SellRebuy

from .context import CommandContext
from .events import append_event
from .goal import goal as household_goal
from .holdings import crypto_holdings
from .reminders import last_sell_marks


def sell_plan(conn: Connection, today: date, goal: HouseholdGoal | None = None) -> SellPlan:
    """GET /holdings/crypto/sell-plan on the Berlin day `today`, with „Nachkaufen senkt den
    Schnitt“ (phase 10 §7.33 (c)) from the same holdings and goal; `goal` one the caller has
    already computed on the same data (§7.47 3: the adopt's answer)."""
    holdings = crypto_holdings(conn, today, today=today)
    goal = goal if goal is not None else household_goal(conn, today)
    plan, reason, check = _plan_of(goal)
    answer = S.sell_plan(
        today, plan, _coins(holdings), holdings.total_eur, no_goal=reason, plan_check=check
    )
    return answer.model_copy(update={"rebuy": _rebuy(holdings, goal)})


def _rebuy(holdings: CryptoHoldings, answer: HouseholdGoal) -> SellRebuy:
    """Each coin with the chip (its average over all its accounts more than 10 % above today's
    price) with the rule of thumb and the plan's crypto money × 1, 2, 3, 6 months (D422–D425)."""
    path = answer.goal_path
    monthly, none = A.plan_amount(
        path is not None and path.adopted is not None, [] if path is None else path.actions
    )
    prices: dict = {}
    for coin in holdings.coins:  # the coin's price, from any account that has one (as `_coins`)
        key = coin.coin_id or coin.asset_id
        if prices.get(key) is None:
            prices[key] = coin.price_eur
    coins = []
    for row in holdings.by_asset:
        price = prices.get(row.asset_id)
        table = A.rebuy(row.average, price, monthly)
        if table is None or row.average is None or price is None:
            continue
        coins.append(
            CoinRebuy(
                coin_id=row.asset_id,
                symbol=row.symbol,
                name=row.name,
                price_eur=price,
                average=row.average,
                half_gap=table.half_gap,
                rows=table.rows,
            )
        )
    return SellRebuy(monthly_eur=monthly, none=none, coins=coins)


def plan_changed(old: HouseholdScenario | None, new: HouseholdScenario) -> bool:
    """Phase 10 §7.47 3 (D636): whether a household scenario write changes the plan the sell
    plan reads: a default row whose goal, adopted path or goal choice differs from the row it
    supersedes, or that withdraws or replaces another default."""
    if not new.is_default and (old is None or not old.is_default):
        return False
    if old is None or new.withdrawn or old.is_default != new.is_default:
        return True
    a, b = old.levers, new.levers
    return (a.goal, a.goal_path, a.goal_choice) != (b.goal, b.goal_path, b.goal_choice)


def record_marks(ctx: CommandContext, today: date, goal: HouseholdGoal | None = None) -> int:
    """The ready marks that changed, appended (D372); returns how many. A household holding
    no tax-free purchase computes no goal (the goal is the costly read, and only a tax-free
    purchase can be ready).

    Phase 10 §7.47 3 (D636): also right after a plan change (api.routes.household_plan), with
    `goal` the adopt's own answer when it has one, so no second goal is computed.

    One recorder at a time per workspace (released at commit or rollback): the daily fetch and
    „Jetzt aktualisieren“ hold different job locks and may overlap, and two recorders reading
    the same last marks would both append the same change."""
    _lock(ctx)
    last = {coin: is_ready for coin, (is_ready, _) in last_sell_marks(ctx.conn).items()}
    held = crypto_holdings(ctx.conn, today, today=today).coins
    free = any(lot.tax_free and lot.units_open > 0 for coin in held for lot in coin.lots)
    ready = S.ready_coins(sell_plan(ctx.conn, today, goal)) if free else set()
    changes = S.marks(last, ready)
    for coin, is_ready in changes:
        append_event(
            ctx,
            EventType.ASSET_SELL_READY if is_ready else EventType.ASSET_SELL_UNREADY,
            coin,
            SellReadyMarked(on=today),
            effective_date=today,
        )
    return len(changes)


def _lock(ctx: CommandContext) -> None:
    """The workspace's ready-mark lock, a transaction-level advisory lock (services.transfers
    `_lock`'s pattern, its own key)."""
    key = func.hashtextextended(f"sell_marks:{ctx.workspace_id}", 0)
    ctx.conn.execute(select(func.pg_advisory_xact_lock(key)))


def _plan_of(answer: HouseholdGoal) -> tuple[S.Plan | None, SellNoGoal | None, bool]:
    """The tracked plan's figures, or why there are none and whether „Plan prüfen“ applies."""
    if answer.goal is None:
        return None, SellNoGoal.NO_GOAL, False
    if answer.goal.kind is not GoalKind.NET_WORTH:
        return None, SellNoGoal.RESERVE_GOAL, False
    tracked = answer.tracked
    if tracked is None:
        path = answer.goal_path
        moved = path is not None and path.adopted is not None and path.adopted.moved
        return None, SellNoGoal.NOT_TRACKED, moved
    if tracked.due_value is None or answer.target is None or not answer.months_left:
        return None, SellNoGoal.NO_WALK, False
    plan = S.Plan(
        rate=tracked.rate,
        due_month=answer.goal.year_end,
        months_left=answer.months_left,
        due_value=tracked.due_value,
        target=answer.target,
    )
    return plan, None, False


def _coins(holdings: CryptoHoldings) -> list[S.Coin]:
    """Each coin once over its accounts (`coin_id`, as „Alle Coins“), with every open lot."""
    names = {row.asset_id: row for row in holdings.by_asset}
    lots: dict = defaultdict(list)
    prices: dict = {}
    for coin in holdings.coins:
        key = coin.coin_id or coin.asset_id
        if prices.get(key) is None:  # the coin's price, from any account that has one
            prices[key] = coin.price_eur
        for lot in coin.lots:
            if lot.units_open <= 0:
                continue
            lots[key].append(
                S.Lot(
                    id=lot.id,
                    account_id=lot.account_id,
                    acquired_on=lot.acquired_on,
                    tax_free=lot.tax_free,
                    tax_free_from=lot.tax_free_from,
                    units=lot.units_open,
                    cost=lot.cost_eur,
                    value=lot.value_eur,
                    unknown_origin=lot.source is LotSource.UNKNOWN,
                )
            )
    out = []
    for key, price in prices.items():
        row = names.get(key)
        out.append(
            S.Coin(
                coin_id=key,
                price=price,
                symbol=None if row is None else row.symbol,
                name="" if row is None else row.name,
                lots=tuple(lots[key]),
            )
        )
    return out
