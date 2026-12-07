"""The Krypto tab's figures (docs/phases/phase-7.md D188 (5); step 6): pure functions over the
open lots of `rules.lots` and the day's price.

- `coin(...)`: one coin on one account: its value (units × price), its cost (Σ of its lots,
  None when one has no cost: never a total containing an unpriced lot, D188 (4)), the
  unrealized result (value − cost, only when both are known), the units and value free of
  the §23 holding period today (lots with `tax_free_from ≤ on`) and the next day a lot of it
  becomes free.
- `summary(...)`: the four cards: Krypto gesamt (Σ valued coins), Unrealisiert (Σ over the
  coins whose value and cost are known, with how many were left out), heute steuerfrei
  verkaufbar (Σ value of the free lots of priced coins, with how many free coins have no
  price) and nächste Tranche steuerfrei (the earliest future `tax_free_from` over all lots).
  Phase 10 §7.14 (mockup 33i) adds, read-only: each coin once over its accounts (`by_asset`,
  Σ of the per-account figures), an exchange's euros as the Anlagen overview counts them
  (`cash`, passed in) with each account's total and its part of the tab's total, and per
  coin the gain as a fraction of its cost.

Every amount is rounded to the cent half up once, where it is written. Informational until
phase 8: no figure here is a tax figure.
"""

from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from hausbuch.schemas.chain import Lot, LotSource, PriceNeed
from hausbuch.schemas.holdings import (
    CryptoAccount,
    CryptoAssetSum,
    CryptoCoin,
    CryptoHoldings,
    CryptoLot,
    LotPriceNeed,
    NextTranche,
    TranchePart,
)
from hausbuch.schemas.prices import PricePoint, PriceSourceKind

from .coin_average import HeldLot
from .coin_average import average as coin_average
from .lots import cost_total, exact

CENT = Decimal("0.01")
RATIO = Decimal("0.000001")


def _cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, ROUND_HALF_UP)


def _value(units: Decimal, price: PricePoint | None) -> Decimal | None:
    return None if price is None else _cents(units * price.price_eur)


@exact
def coin(
    *,
    account_id: UUID,
    asset_id: UUID,
    symbol: str | None,
    name: str,
    units: Decimal,
    lots: Sequence[Lot],
    price: PricePoint | None,
    needs: Mapping[UUID, Sequence[PriceNeed]],
    symbols: Mapping[UUID, str | None],
    on: date,
    reconciled: bool = True,
    chain: str | None = None,
    hideable: bool = False,
    coin_id: UUID | None = None,
) -> CryptoCoin:
    """`lots`: the coin's open lots on this account in FIFO order; `needs`: per creating
    movement id, the prices that would price its lot (`rules.lots.LotBook.price_needs`).
    A lot whose origin no movement explains (`source` unknown) has no known acquisition day,
    so it is never counted free of the holding period nor as a coming tranche: its
    `tax_free_from` is the day it arrived, which the screen and the statement do not show
    (they say „Herkunft offen“). Units are summed with `rules.lots`' precision."""
    shown: list[CryptoLot] = []
    for lot in lots:
        known = lot.source is not LotSource.UNKNOWN
        lot_needs = (
            []
            if lot.cost_eur is not None or lot.source is LotSource.UNKNOWN
            else [
                LotPriceNeed(asset_id=n.asset_id, symbol=symbols.get(n.asset_id), on=n.on)
                for n in needs.get(lot.movement_id, [])
            ]
        )
        shown.append(
            CryptoLot(
                **lot.model_dump(),
                tax_free=known and lot.tax_free_from <= on,
                value_eur=_value(lot.units_open, price),
                price_needs=lot_needs,
            )
        )
    cost = cost_total(lots)
    value = _value(units, price)
    unrealized = None if value is None or cost.eur is None else value - cost.eur
    free = [lot for lot in shown if lot.tax_free]
    free_units = sum((lot.units_open for lot in free), Decimal(0))
    waiting = [lot for lot in shown if not lot.tax_free and lot.source is not LotSource.UNKNOWN]
    next_on = min((lot.tax_free_from for lot in waiting), default=None)
    next_units = (
        None
        if next_on is None
        else sum((lot.units_open for lot in waiting if lot.tax_free_from == next_on), Decimal(0))
    )
    return CryptoCoin(
        account_id=account_id,
        asset_id=asset_id,
        symbol=symbol,
        name=name,
        units=units,
        price_eur=None if price is None else price.price_eur,
        price_on=None if price is None else price.on,
        price_source=None if price is None else price.source,
        price_read_at=(
            price.fetched_at if price is not None and price.source is PriceSourceKind.SPOT else None
        ),
        value_eur=value,
        cost_eur=cost.eur,
        cost_priced_eur=cost.priced_eur,
        unpriced_lots=cost.unpriced,
        unrealized_eur=unrealized,
        unrealized_ratio=(
            None
            if unrealized is None or cost.eur is None or cost.eur <= 0
            else (unrealized / cost.eur).quantize(RATIO, ROUND_HALF_UP)
        ),
        chain=chain,
        hideable=hideable,
        coin_id=coin_id or asset_id,
        # phase 10 §7.33 (a), D420
        average=coin_average(
            (HeldLot(lot.units_open, lot.cost_eur) for lot in lots),
            None if price is None else price.price_eur,
        ),
        tax_free_units=free_units,
        tax_free_value_eur=_value(free_units, price),
        next_tax_free_from=next_on,
        next_tax_free_units=next_units,
        reconciled=reconciled,
        lots=shown,
    )


def _next_tranche(coins: Iterable[CryptoCoin]) -> NextTranche | None:
    coins = [c for c in coins if c.next_tax_free_from is not None]
    if not coins:
        return None
    on = min(c.next_tax_free_from for c in coins if c.next_tax_free_from is not None)
    parts = []
    for c in coins:
        if c.next_tax_free_from != on or c.next_tax_free_units is None:
            continue
        price = c.price_eur
        parts.append(
            TranchePart(
                account_id=c.account_id,
                asset_id=c.asset_id,
                symbol=c.symbol,
                units=c.next_tax_free_units,
                value_eur=None if price is None else _cents(c.next_tax_free_units * price),
            )
        )
    values = [p.value_eur for p in parts]
    total = None if any(v is None for v in values) else sum(values, Decimal("0.00"))
    return NextTranche(on=on, parts=parts, value_eur=total)


def _sum_or_none(values: Iterable[Decimal | None]) -> Decimal | None:
    values = list(values)
    if any(v is None for v in values):
        return None
    return sum((v for v in values if v is not None), Decimal("0.00"))


def by_asset(coins: Iterable[CryptoCoin]) -> list[CryptoAssetSum]:
    """Each coin once over the accounts and chains holding it, merged on `coin_id` (a chain
    token's priced-as asset, else its own; phase 10 §7.14, 4 Dec 2026): Σ of its positions'
    units and figures; `lots` counts the purchases of known origin, `tax_free_lots` those free
    today, each purchase once however many accounts its parts moved to (distinct
    `movement_id`). Largest value first, the unpriced last, then by symbol."""
    grouped: dict[UUID, list[CryptoCoin]] = {}
    for c in coins:
        grouped.setdefault(c.coin_id or c.asset_id, []).append(c)
    out = []
    for asset_id, held in grouped.items():
        ordered = sorted(held, key=lambda c: (-(c.value_eur or Decimal(0)), str(c.account_id)))
        first = ordered[0]
        out.append(
            CryptoAssetSum(
                asset_id=asset_id,
                symbol=first.symbol,
                name=first.name,
                units=sum((c.units for c in held), Decimal(0)),
                value_eur=_sum_or_none(c.value_eur for c in held),
                account_ids=list(dict.fromkeys(c.account_id for c in ordered)),
                tax_free_units=sum((c.tax_free_units for c in held), Decimal(0)),
                tax_free_value_eur=_sum_or_none(c.tax_free_value_eur for c in held),
                tax_free_lots=len(
                    {lot.movement_id for c in held for lot in c.lots if lot.tax_free}
                ),
                lots=len(
                    {
                        lot.movement_id
                        for c in held
                        for lot in c.lots
                        if lot.source is not LotSource.UNKNOWN
                    }
                ),
                # phase 10 §7.33 (a), (b), D420, D421: over all its accounts' open lots
                average=coin_average(
                    (HeldLot(lot.units_open, lot.cost_eur) for c in held for lot in c.lots),
                    next((c.price_eur for c in ordered if c.price_eur is not None), None),
                ),
            )
        )
    return sorted(
        out,
        key=lambda a: (a.value_eur is None, -(a.value_eur or Decimal(0)), a.symbol or ""),
    )


def _gain(by_account: Mapping[UUID, Sequence[CryptoCoin]], account: CryptoAccount) -> dict:
    """§7.29 (e), D394: an account's „Gewinn seit Kauf“ over its coins whose gain is known
    (value − cost per coin, rules above), so value − cost = gain exactly."""
    coins = by_account.get(account.account_id, [])
    known = [c for c in coins if c.unrealized_eur is not None]
    if not known:
        return {"unrealized_excluded": len(coins)}
    zero = Decimal("0.00")
    return {
        "bought_value_eur": sum((c.value_eur or zero for c in known), zero),
        "bought_eur": sum((c.cost_eur or zero for c in known), zero),
        "unrealized_eur": sum((c.unrealized_eur or zero for c in known), zero),
        "unrealized_excluded": len(coins) - len(known),
    }


def summary(
    on: date,
    coins: Sequence[CryptoCoin],
    accounts: Sequence[CryptoAccount],
    unfilled_movements: int = 0,
    unfilled_account_ids: Sequence[UUID] = (),
    cash: Mapping[UUID, Decimal] | None = None,
) -> CryptoHoldings:
    """The tab: `accounts` carry their label, kind and owners; their value and unvalued count
    are summed here from `coins`. `cash`: per exchange account its euros (already rounded to
    the cent), added to the account's total and to the tab's total with cash."""
    cash = cash or {}
    by_account: dict[UUID, list[CryptoCoin]] = {}
    for c in coins:
        by_account.setdefault(c.account_id, []).append(c)
    valued = [
        a.model_copy(
            update={
                "value_eur": sum(
                    (c.value_eur for c in by_account.get(a.account_id, []) if c.value_eur),
                    Decimal("0.00"),
                ),
                "unvalued_coins": sum(
                    1 for c in by_account.get(a.account_id, []) if c.value_eur is None
                ),
                "cash_eur": cash.get(a.account_id, Decimal("0.00")),
            }
        )
        for a in accounts
    ]
    valued = [
        a.model_copy(update={"total_eur": a.value_eur + a.cash_eur} | _gain(by_account, a))
        for a in valued
    ]
    total = sum((c.value_eur for c in coins if c.value_eur is not None), Decimal("0.00"))
    cash_total = sum((a.cash_eur for a in valued), Decimal("0.00"))
    with_cash = total + cash_total
    shown_accounts = [
        a.model_copy(
            update={
                "share": (
                    (a.total_eur / with_cash).quantize(RATIO, ROUND_HALF_UP)
                    if with_cash > 0
                    else None
                )
            }
        )
        for a in valued
    ]
    known = [c for c in coins if c.unrealized_eur is not None]
    free = [c for c in coins if c.tax_free_units > 0]
    return CryptoHoldings(
        on=on,
        total_eur=total,
        by_asset=by_asset(coins),
        cash_eur=cash_total,
        total_with_cash_eur=with_cash,
        unvalued_coins=sum(1 for c in coins if c.value_eur is None),
        unrealized_eur=sum(
            (c.unrealized_eur for c in known if c.unrealized_eur is not None), Decimal("0.00")
        ),
        unrealized_excluded=len(coins) - len(known),
        tax_free_today_eur=sum(
            (c.tax_free_value_eur for c in free if c.tax_free_value_eur is not None),
            Decimal("0.00"),
        ),
        tax_free_today_excluded=sum(1 for c in free if c.tax_free_value_eur is None),
        next_tranche=_next_tranche(coins),
        accounts=shown_accounts,
        coins=list(coins),
        unfilled_movements=unfilled_movements,
        unfilled_account_ids=list(unfilled_account_ids),
    )
