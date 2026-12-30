"""The „Verkaufsplan“'s goal price per purchase and its ready marks (docs/phases/phase-10.md
§7.26 (a), (b); D369–D373). Pure, Decimal and Fraction; pinned by
tests/fixtures/phase10/sell_plan.yaml.

1. The lead at the due month (the plan's value then less the target, 0 when not above) is
   counted back to today at the plan's return as the walk grows money (rules/plan/projection
   `stretch`: a whole year × (1 + r), the months over the last whole year simple).
2. „Krypto heute“ = „Alle Coins“ less the value of the purchases without a purchase price;
   less the lead today it is what the goal needs from crypto (never below 0).
3. The need is shared between the priced coins by the money paid into each, then between a
   coin's purchases by their cost, each to the cent by the largest remainder (the parts add
   up to the whole).
4. „ab“ = a purchase's need ÷ its open units, rounded up to the cent (8 places below 1 €), so
   that a price at or above the „ab“ shown is ready; bereit = tax-free and price ≥ „ab“.

Only while the plan is ahead (§7.29 (a), D390, amending D369/D370): a plan whose value at the
due month is not above the target has no lead, and then no purchase has a goal price and none
is „bereit“ (`no_goal` `no_lead`), so no coin is marked ready and no reminder fires.

`marks` says which coins' ready marks change (§7.26 (b) 1).
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from uuid import UUID

from hausbuch.rules.tax.rounding import split_cents
from hausbuch.schemas.sell_plan import (
    SellDayKind,
    SellNoGoal,
    SellPlan,
    SellPlanCoin,
    SellPlanDay,
    SellPlanDayItem,
    SellPlanGoal,
    SellPlanLot,
    SellState,
)

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
PLACES_8 = Decimal("0.00000001")
MIN_SELL_PLAN_EUR = Decimal("1.00")
REAL_ACCOUNT_EUR = Decimal("0.01")


@dataclass(frozen=True)
class Plan:
    """The tracked plan's figures the sell plan reads (HouseholdGoal.tracked, D356)."""

    rate: Decimal | None
    due_month: str
    months_left: int
    due_value: Decimal
    target: Decimal


@dataclass(frozen=True)
class Lot:
    id: UUID
    account_id: UUID
    acquired_on: date
    tax_free: bool
    tax_free_from: date
    units: Decimal
    cost: Decimal | None
    value: Decimal | None
    unknown_origin: bool = False
    account_ids: tuple[UUID, ...] = ()
    lot_count: int = 1


@dataclass(frozen=True)
class Coin:
    coin_id: UUID
    price: Decimal | None
    symbol: str | None = None
    name: str = ""
    lots: Sequence[Lot] = field(default_factory=tuple)


def growth(rate: Decimal | None, months: int) -> Fraction:
    """What 1 € grows to over `months` at `rate` as the walk grows it."""
    r = Fraction(rate or 0)
    return (1 + r) ** (months // 12) * (1 + r * Fraction(months % 12, 12))


def leads(plan: Plan) -> tuple[Decimal, Decimal]:
    """(the lead at the due month, the lead counted back to today), each to the cent."""
    lead_due = max(ZERO, plan.due_value - plan.target)
    today = Fraction(lead_due) / growth(plan.rate, plan.months_left)
    return lead_due, _half_up(today)


def goal_price(need: Decimal, units: Decimal) -> Decimal:
    """„ab“: need ÷ units rounded up, to the cent from 1 € on, else to 8 places."""
    exact = Fraction(need) / Fraction(units)
    if exact >= 1:
        return _ceiling(exact, CENT)
    return _ceiling(exact, PLACES_8)


def sell_plan(
    on: date,
    plan: Plan | None,
    coins: Sequence[Coin],
    total: Decimal,
    *,
    no_goal: SellNoGoal | None = None,
    plan_check: bool = False,
) -> SellPlan:
    """The sell plan on `on`. `plan` None, or a plan without a lead (D390): no goal prices
    (`no_goal` says why); `total` is „Alle Coins“ (the valued coins' sum the tab shows)."""
    if plan is not None and plan.due_value <= plan.target:
        # §7.29 (a), D390 (Luis, 7 Dec 2026, „Only while ahead“): without a lead the plan
        # needs all of crypto, so nothing is ready, whichever coin did better than the rest
        plan, no_goal, plan_check = None, SellNoGoal.NO_LEAD, False
    kept_coins, adjusted_total = _consolidate_and_filter(coins, total)
    goal = None
    coin_need: dict[UUID, Decimal] = {}
    lot_need: dict[UUID, Decimal] = {}
    if plan is not None:
        uncounted = sum(
            (lot.value for c in kept_coins for lot in c.lots if lot.cost is None and lot.value),
            ZERO,
        )
        counted = adjusted_total - uncounted
        lead_due, lead_today = leads(plan)
        need = max(ZERO, counted - lead_today)
        goal = SellPlanGoal(
            rate=plan.rate,
            due_month=plan.due_month,
            months_left=plan.months_left,
            due_value=plan.due_value,
            target=plan.target,
            lead_due_eur=lead_due,
            lead_today_eur=lead_today,
            total_eur=adjusted_total,
            uncounted_eur=uncounted,
            counted_eur=counted,
            need_eur=need,
        )
        priced = [c for c in kept_coins if c.price is not None]
        coin_need = _shared(need, {c.coin_id: _paid(c.lots) for c in priced})
        for c in priced:
            costs = {lot.id: lot.cost for lot in c.lots if lot.cost is not None}
            lot_need |= _shared(coin_need[c.coin_id], costs)
    out = [_coin(c, coin_need.get(c.coin_id), lot_need, plan is not None) for c in kept_coins]
    out.sort(key=lambda c: (-c.ready_eur, -_value(c), c.symbol or "", str(c.coin_id)))
    return SellPlan(
        on=on,
        goal=goal,
        no_goal=None if plan is not None else no_goal,
        plan_check=plan is None and plan_check,
        ready_eur=sum((c.ready_eur for c in out), ZERO),
        coins=out,
        days=_days(out),
    )


def ready_coins(plan: SellPlan) -> set[UUID]:
    """The coins with at least one purchase „bereit“."""
    return {c.coin_id for c in plan.coins if c.ready_lots > 0}


def marks(last: Mapping[UUID, bool], ready: Iterable[UUID]) -> list[tuple[UUID, bool]]:
    """The ready marks to append (§7.26 (b) 1): (coin, True) for a coin ready now whose last
    mark is not ready (or none), (coin, False) for a coin whose last mark is ready and that is
    not ready now (or no longer held). Nothing for a coin that did not change."""
    now = set(ready)
    entered = [(c, True) for c in now if not last.get(c, False)]
    left = [(c, False) for c, was in last.items() if was and c not in now]
    return sorted(entered + left, key=lambda m: (not m[1], str(m[0])))


# --- helpers ----------------------------------------------------------------------------------


def _consolidate_and_filter(coins: Sequence[Coin], total: Decimal) -> tuple[list[Coin], Decimal]:
    """Merge same-day fills per coin, then drop unsellable dust (< 1,00 € in both value and cost).
    When any dust lot is dropped, derive `total` from the surviving priced lots so per-coin vs
    per-lot rounding can never drift or push `counted_eur` below zero; otherwise keep `total`."""
    filtered_any = False
    kept: list[Coin] = []
    for c in coins:
        surviving: list[Lot] = []
        for lot in _merge_lots(c.lots):
            if _is_dust(lot):
                filtered_any = True
            else:
                surviving.append(lot)
        if surviving:
            kept.append(
                Coin(
                    coin_id=c.coin_id,
                    price=c.price,
                    symbol=c.symbol,
                    name=c.name,
                    lots=tuple(surviving),
                )
            )
    if filtered_any:
        adjusted_total = sum(
            (lot.value for c in kept for lot in c.lots if lot.value is not None),
            ZERO,
        )
        return kept, adjusted_total
    return kept, total


def _merge_lots(lots: Sequence[Lot]) -> list[Lot]:
    """Merge same-day fills sharing (acquired_on, tax_free_from, tax_free, cost is not None,
    unknown_origin, value is not None). Largest value/units lot and account win."""
    groups: dict[tuple[date, date, bool, bool, bool, bool], list[Lot]] = defaultdict(list)
    for lot in lots:
        key = (
            lot.acquired_on,
            lot.tax_free_from,
            lot.tax_free,
            lot.cost is not None,
            lot.unknown_origin,
            lot.value is not None,
        )
        groups[key].append(lot)
    merged: list[Lot] = []
    for group in groups.values():
        if len(group) == 1:
            only = group[0]
            merged.append(
                Lot(
                    id=only.id,
                    account_id=only.account_id,
                    acquired_on=only.acquired_on,
                    tax_free=only.tax_free,
                    tax_free_from=only.tax_free_from,
                    units=only.units,
                    cost=only.cost,
                    value=only.value,
                    unknown_origin=only.unknown_origin,
                    account_ids=only.account_ids or (only.account_id,),
                    lot_count=only.lot_count,
                )
            )
            continue
        primary = min(group, key=lambda x: (-(x.value or ZERO), -x.units, str(x.id)))
        acct_value: dict[UUID, Decimal] = defaultdict(lambda: ZERO)
        acct_units: dict[UUID, Decimal] = defaultdict(Decimal)
        for lot in group:
            acct_value[lot.account_id] += lot.value or ZERO
            acct_units[lot.account_id] += lot.units
        ranked_accounts = sorted(
            acct_value,
            key=lambda aid: (-acct_value[aid], -acct_units[aid], str(aid)),
        )
        real_accounts = tuple(aid for aid in ranked_accounts if acct_value[aid] >= REAL_ACCOUNT_EUR)
        value = (
            sum((lot.value for lot in group if lot.value is not None), ZERO)
            if all(lot.value is not None for lot in group)
            else None
        )
        cost = (
            sum((lot.cost for lot in group if lot.cost is not None), ZERO)
            if primary.cost is not None
            else None
        )
        merged.append(
            Lot(
                id=primary.id,
                account_id=ranked_accounts[0],
                acquired_on=primary.acquired_on,
                tax_free=primary.tax_free,
                tax_free_from=primary.tax_free_from,
                units=sum((lot.units for lot in group), Decimal(0)),
                cost=cost,
                value=value,
                unknown_origin=primary.unknown_origin,
                account_ids=real_accounts or tuple(ranked_accounts),
                lot_count=sum(lot.lot_count for lot in group),
            )
        )
    return merged


def _is_dust(lot: Lot) -> bool:
    return (
        lot.value is not None
        and lot.value < MIN_SELL_PLAN_EUR
        and (lot.cost is None or lot.cost < MIN_SELL_PLAN_EUR)
    )


def _days(coins: Sequence[SellPlanCoin]) -> list[SellPlanDay]:
    """Cross-coin daily schedule: tax-free today first, future dates ascending, unknown origin
    last."""
    today_items: list[SellPlanDayItem] = []
    by_date: dict[date, list[SellPlanDayItem]] = defaultdict(list)
    unknown_items: list[SellPlanDayItem] = []
    for coin in coins:
        for lot in coin.lots:
            item = SellPlanDayItem(
                coin_id=coin.coin_id,
                symbol=coin.symbol,
                name=coin.name,
                price_eur=coin.price_eur,
                lot_id=lot.lot_id,
                account_id=lot.account_id,
                account_ids=list(lot.account_ids or [lot.account_id]),
                lot_count=lot.lot_count,
                acquired_on=lot.acquired_on,
                tax_free=lot.tax_free,
                tax_free_from=lot.tax_free_from,
                unknown_origin=lot.unknown_origin,
                units=lot.units,
                cost_eur=lot.cost_eur,
                value_eur=lot.value_eur,
                need_eur=lot.need_eur,
                goal_price=lot.goal_price,
                state=lot.state,
            )
            if lot.unknown_origin:
                unknown_items.append(item)
            elif lot.tax_free:
                today_items.append(item)
            else:
                by_date[lot.tax_free_from].append(item)
    days: list[SellPlanDay] = []
    if today_items:
        today_items.sort(
            key=lambda x: (
                x.state is not SellState.READY,
                -(x.value_eur or ZERO),
                x.acquired_on,
                x.symbol or "",
                str(x.coin_id),
                str(x.lot_id),
            )
        )
        days.append(_make_day(SellDayKind.TAX_FREE_TODAY, None, today_items))
    for day in sorted(by_date):
        items = sorted(
            by_date[day],
            key=lambda x: (-(x.value_eur or ZERO), x.symbol or "", str(x.coin_id), str(x.lot_id)),
        )
        days.append(_make_day(SellDayKind.DATE, day, items))
    if unknown_items:
        unknown_items.sort(
            key=lambda x: (-(x.value_eur or ZERO), x.symbol or "", str(x.coin_id), str(x.lot_id))
        )
        days.append(_make_day(SellDayKind.UNKNOWN_ORIGIN, None, unknown_items))
    return days


def _make_day(kind: SellDayKind, day: date | None, items: list[SellPlanDayItem]) -> SellPlanDay:
    return SellPlanDay(
        kind=kind,
        day=day,
        tax_free_today=kind is SellDayKind.TAX_FREE_TODAY,
        total_eur=sum((x.value_eur or ZERO for x in items), ZERO),
        ready_eur=sum((x.value_eur or ZERO for x in items if x.state is SellState.READY), ZERO),
        coin_count=len({x.coin_id for x in items}),
        items=items,
    )


def _coin(
    c: Coin, need: Decimal | None, lot_need: Mapping[UUID, Decimal], tracked: bool
) -> SellPlanCoin:
    lots = []
    ready_units = Decimal(0)
    ready_eur = ZERO
    for lot in sorted(c.lots, key=lambda x: (x.acquired_on, str(x.id))):
        n = lot_need.get(lot.id)
        price = None if n is None or lot.units <= 0 else goal_price(n, lot.units)
        state = _state(c, lot, price, tracked)
        if state is SellState.READY:
            ready_units += lot.units
            ready_eur += lot.value or ZERO
        lots.append(
            SellPlanLot(
                lot_id=lot.id,
                account_id=lot.account_id,
                account_ids=list(lot.account_ids or (lot.account_id,)),
                lot_count=lot.lot_count,
                acquired_on=lot.acquired_on,
                tax_free=lot.tax_free,
                tax_free_from=lot.tax_free_from,
                unknown_origin=lot.unknown_origin,
                units=lot.units,
                cost_eur=lot.cost,
                value_eur=lot.value,
                need_eur=n,
                goal_price=price,
                state=state,
            )
        )
    return SellPlanCoin(
        coin_id=c.coin_id,
        symbol=c.symbol,
        name=c.name,
        price_eur=c.price,
        paid_in_eur=_paid(c.lots),
        need_eur=need,
        ready_units=ready_units,
        ready_eur=ready_eur,
        ready_lots=sum(1 for lot in lots if lot.state is SellState.READY),
        lots=lots,
    )


def _state(c: Coin, lot: Lot, price: Decimal | None, tracked: bool) -> SellState:
    if c.price is None:
        return SellState.NO_PRICE
    if lot.cost is None:
        return SellState.NO_COST
    if not lot.tax_free:
        return SellState.NOT_TAX_FREE
    if not tracked or price is None:
        return SellState.TAX_FREE
    return SellState.READY if c.price >= price else SellState.PRICE_LOW


def _paid(lots: Iterable[Lot]) -> Decimal:
    return sum((lot.cost for lot in lots if lot.cost is not None), ZERO)


def _shared[K](total: Decimal, weights: Mapping[K, Decimal]) -> dict[K, Decimal]:
    """`total` shared by `weights` to the cent, the parts adding up to it; all 0 when the
    weights are."""
    keys = list(weights)
    whole = sum(weights.values(), ZERO)
    if not keys:
        return {}
    if whole <= 0:
        return dict.fromkeys(keys, ZERO)
    shares = [Fraction(weights[k]) / Fraction(whole) for k in keys]
    return dict(zip(keys, split_cents(total, shares), strict=True))


def _value(c: SellPlanCoin) -> Decimal:
    return sum((lot.value_eur or ZERO for lot in c.lots), ZERO)


def _half_up(x: Fraction) -> Decimal:
    return (Decimal(x.numerator) / Decimal(x.denominator)).quantize(CENT, ROUND_HALF_UP)


def _ceiling(x: Fraction, step: Decimal) -> Decimal:
    """x rounded up to a multiple of `step`, exactly (no float, no Decimal context loss)."""
    q = Fraction(step)
    n = -((-x) // q)  # ceil(x / q)
    return (Decimal(n) * step).quantize(step)
