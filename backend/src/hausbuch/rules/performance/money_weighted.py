"""The money-weighted gain in percent (docs/phases/phase-10.md §7.16 (a), D327): the gain ÷ the
average money invested over the holding, each payment weighted by the share of the period it was
in (Modified Dietz over the whole holding, not annualised). Pure, Decimal; the services pick the
flows and the gain (services/portfolio_performance.py, services/payback.py).

- A flow is + paid in, − taken out, in euros, on one day (`day`) or spread evenly over the days
  `day` to `until`, both counted. Its amount is None when its euros are unknown.
- The period runs from the first day of a flow that is not 0 to today: T = today − start, days.
- A flow on day d weighs (today − d) ÷ T; a spread flow weighs the mean of its days' weights,
  ((today − day) + (today − until)) ÷ 2 ÷ T; every flow weighs 1 when T = 0.
- average = Σ amount × weight, exact; percent = gain ÷ average × 100 half-up to one decimal (from
  the exact average); the average itself is served half-up to the cent.
- No percent, with the reason: the gain or a flow's euros unknown (`gain_open`), the average ≤ 0
  (`not_invested`: more was taken out than was in it on average), the money only passed through
  (`pass_through`: taken out ≥ 90 % of paid in and the average < 10 % of paid in), or a
  percent too large for the wire's `SignedPercent` (`out_of_range`, |percent| ≥ 10⁸, a tiny
  average).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from enum import StrEnum
from fractions import Fraction

from hausbuch.rules.tax.rounding import cents, one_decimal

HUNDRED = 100
LIMIT = Decimal(10) ** 8  # SignedPercent: nine digits, one of them a place
PASS_OUT = Fraction(9, 10)  # taken out at least 90 % of the money paid in …
PASS_AVERAGE = Fraction(1, 10)  # … and on average less than 10 % of it invested: passed through


class NoPercent(StrEnum):
    """Why a card shows no money-weighted percent."""

    GAIN_OPEN = "gain_open"  # the gain, or a flow's euros, unknown
    NOT_INVESTED = "not_invested"  # the average money invested is ≤ 0
    PASS_THROUGH = "pass_through"  # ≥ 90 % taken out again, the average < 10 % of paid in
    OUT_OF_RANGE = "out_of_range"  # |percent| ≥ 10⁸
    TAX_OPEN = "tax_open"  # a property's sale tax not computed (set by services/payback.py)


@dataclass(frozen=True, slots=True)
class Flow:
    day: date
    amount: Decimal | None  # + paid in, − taken out; None: euros unknown
    until: date | None = None  # spread evenly over day … until


@dataclass(frozen=True, slots=True)
class MoneyWeighted:
    percent: Decimal | None  # one decimal
    average: Decimal | None  # cents
    no_percent: NoPercent | None


def _days(today: date, flow: Flow) -> Fraction:
    if flow.until is None:
        return Fraction((today - flow.day).days)
    return Fraction((today - flow.day).days + (today - flow.until).days, 2)


def _decimal(value: Fraction) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 40
        return Decimal(value.numerator) / Decimal(value.denominator)


def money_weighted(flows: Sequence[Flow], gain: Decimal | None, today: date) -> MoneyWeighted:
    """The percent of `gain` on the average money the `flows` kept invested up to `today`."""
    if gain is None or any(f.amount is None for f in flows):
        return MoneyWeighted(None, None, NoPercent.GAIN_OPEN)
    moved = [f for f in flows if f.amount != 0]
    if not moved:
        return MoneyWeighted(None, cents(Decimal(0)), NoPercent.NOT_INVESTED)
    period = (today - min(f.day for f in moved)).days
    average = Fraction(0)
    for f in moved:
        weight = Fraction(1) if period == 0 else _days(today, f) / period
        average += Fraction(f.amount) * weight  # type: ignore[arg-type]
    served = cents(_decimal(average))
    if average <= 0:
        return MoneyWeighted(None, served, NoPercent.NOT_INVESTED)
    amounts = [Fraction(f.amount) for f in moved if f.amount is not None]
    paid_in = sum((a for a in amounts if a > 0), Fraction(0))
    taken_out = sum((-a for a in amounts if a < 0), Fraction(0))
    if taken_out >= PASS_OUT * paid_in and average < PASS_AVERAGE * paid_in:
        return MoneyWeighted(None, served, NoPercent.PASS_THROUGH)
    percent = one_decimal(_decimal(Fraction(gain) * HUNDRED / average))
    if abs(percent) >= LIMIT:
        return MoneyWeighted(None, served, NoPercent.OUT_OF_RANGE)
    return MoneyWeighted(percent + 0, served, None)


__all__ = ["Flow", "MoneyWeighted", "NoPercent", "money_weighted"]
