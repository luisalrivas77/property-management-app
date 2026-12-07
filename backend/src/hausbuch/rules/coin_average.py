"""A coin's average purchase price and what buying more would make of it (docs/phases/phase-10.md
§7.33, D420–D425; mockup 33i version 19 frames 14–20).

- `average(lots, price)`: „Ø Kaufpreis“, the cost of the units still held (Σ of the open lots'
  cost, the open part's cost as rules/lots counts it, fees included) ÷ those units (Σ of the
  open lots' `units_open`), to 8 places half up; None when a lot has no purchase price, the cost
  is 0 or nothing is held (D420). With today's price: `versus` = price × units ÷ cost − 1 to 6
  places half up, and `below` when the price is more than 10 % below the average, decided on
  the unrounded figures: price × units < 0.9 × cost (D421).
- `rebuy(avg, monthly)`: only for a coin with the chip. The rule of thumb's purchase (as many
  units as held, at today's price: it closes half the gap) and, when the plan gives a monthly
  crypto amount above 0, one row for 1, 2, 3 and 6 months of it: units bought = amount ÷ price
  (8 places half up), the new average = (cost + amount) ÷ (units + units bought), 8 places half
  up. The new purchase's fee is not counted: it is not known before buying (D423).
- `plan_amount(adopted, actions)`: the plan's monthly crypto amount, or why there is none (D422,
  D425).

Pure, exact (60 digits) until each figure is written. Informational: no tax figure; a purchase
starts its own one-year clock and FIFO sells the oldest first, so a lower average lowers no
taxable gain.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, localcontext

from hausbuch.schemas.goal import GoalPathAction, GoalPathActionKind
from hausbuch.schemas.holdings import CoinAverage
from hausbuch.schemas.sell_plan import RebuyNone, RebuyRow

CENT = Decimal("0.01")
PRICE = Decimal("0.00000001")  # 8 places: an average or a coin's units bought
RATIO = Decimal("0.000001")
# More than this far below the average: the chip and the table (D421)
THRESHOLD = Decimal("0.10")
MONTHS = (1, 2, 3, 6)
PRECISION = 60


@dataclass(frozen=True)
class HeldLot:
    """An open lot: its open units and the open part's cost (None: no purchase price)."""

    units: Decimal
    cost: Decimal | None


def average(lots: Iterable[HeldLot], price: Decimal | None) -> CoinAverage | None:
    """„Ø Kaufpreis“ of the lots still held, and how today's `price` lies against it."""
    lots = list(lots)
    with localcontext() as ctx:
        ctx.prec = PRECISION
        units = sum((lot.units for lot in lots if lot.units > 0), Decimal(0))
        if units <= 0 or any(lot.cost is None for lot in lots if lot.units > 0):
            return None
        cost = sum((lot.cost for lot in lots if lot.units > 0 and lot.cost is not None), CENT * 0)
        if cost <= 0:
            return None
        avg = (cost / units).quantize(PRICE, ROUND_HALF_UP)
        if avg <= 0:  # below 8 places: nothing to show
            return None
        versus = None
        below = False
        if price is not None and price > 0:
            versus = (price * units / cost - 1).quantize(RATIO, ROUND_HALF_UP)
            below = price * units < (1 - THRESHOLD) * cost
        return CoinAverage(
            cost_eur=cost.quantize(CENT, ROUND_HALF_UP),
            units=units,
            average_eur=avg,
            versus=versus,
            below=below,
        )


@dataclass(frozen=True)
class Rebuy:
    half_gap: RebuyRow
    rows: list[RebuyRow]


def rebuy(avg: CoinAverage | None, price: Decimal | None, monthly: Decimal | None) -> Rebuy | None:
    """The table of „Nachkaufen senkt den Schnitt“, only for a coin with the chip (None
    otherwise); `rows` empty when `monthly` is None or 0."""
    if avg is None or not avg.below or price is None or price <= 0:
        return None
    with localcontext() as ctx:
        ctx.prec = PRECISION
        half = (avg.units * price).quantize(CENT, ROUND_HALF_UP)
        half_gap = _row(avg, None, half, avg.units)
        rows = []
        if monthly is not None and monthly > 0:
            for months in MONTHS:
                amount = (monthly * months).quantize(CENT, ROUND_HALF_UP)
                bought = (amount / price).quantize(PRICE, ROUND_HALF_UP)
                rows.append(_row(avg, months, amount, bought))
        return Rebuy(half_gap=half_gap, rows=rows)


def _row(avg: CoinAverage, months: int | None, amount: Decimal, bought: Decimal) -> RebuyRow:
    paid = avg.cost_eur + amount
    after = avg.units + bought
    return RebuyRow(
        months=months,
        amount_eur=amount,
        units=bought,
        units_after=after,
        paid_after_eur=paid,
        average_eur=(paid / after).quantize(PRICE, ROUND_HALF_UP),
    )


def plan_amount(
    adopted: bool, actions: Sequence[GoalPathAction]
) -> tuple[Decimal | None, RebuyNone | None]:
    """The adopted plan's monthly crypto amount (`amount_crypto` of „Was ihr tun müsst“'s save
    step, the crypto line of Ziel's checklist), or why there is none: no adopted plan; the plan
    fills the reserve first (the save step has no crypto part while „keep_reserve“ is not
    within its target); no crypto saving (no save step, no split, or 0 €)."""
    if not adopted:
        return None, RebuyNone.NO_PLAN
    save = next((a for a in actions if a.kind is GoalPathActionKind.SAVE_MONTHLY), None)
    if save is not None and save.amount_crypto is not None and save.amount_crypto > 0:
        return save.amount_crypto, None
    keep = next((a for a in actions if a.kind is GoalPathActionKind.KEEP_RESERVE), None)
    filling = keep is not None and not keep.within_target
    if save is not None and save.amount_crypto is None and filling:
        return None, RebuyNone.RESERVE_FIRST
    return None, RebuyNone.NO_CRYPTO
