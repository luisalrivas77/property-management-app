"""The named conversions of the ELSTER mapping (docs/phases/phase-12.md §7, D702, Q-O424):
what a `derived:` source turns a draft's figure into before it is placed. Pure; the roundings
are the tax rules' own (rules/tax/rounding.py, phase 3 D60).

- `afa_percent`: AfaLine.rate is a fraction (0.02); the form wants the percent (2.00).
- `living_area_whole`: the form's living area is whole square metres, half up.
- `rows_sum`: every sum on every form is the sum of its rows, each rounded to whole euros by
  its field's rule (costs up, income down); the draft's own figure goes beside it.
- `placed_total`: the Anlage V's totals and surplus add (and subtract) the placed sums.
- `placed_shares`: the owners' shares of the placed surplus, split by largest remainder (ties
  to the first owner, phase 3 D60), so they add up to the surplus (ERiC rule 2619).
"""

from collections.abc import Sequence
from decimal import Decimal

from hausbuch.rules.tax.rounding import (
    ONE,
    cents,
    split_largest_remainder,
    whole_euros,
    whole_half_up,
)
from hausbuch.schemas.common import Fraction
from hausbuch.schemas.tax import Rounding


def afa_percent(rate: Decimal) -> Decimal:
    """0.02 → 2.00."""
    return cents(rate * 100)


def living_area_whole(area_m2: Decimal) -> int:
    """68.40 → 68, 68.50 → 69."""
    return whole_half_up(area_m2)


def rows_sum(amounts: Sequence[Decimal], rounding: Rounding) -> int:
    """The sum of the rows as placed: each rounded first (449.50 + 79.50 up → 530)."""
    return sum(whole_euros(a, rounding) for a in amounts)


def placed_total(adds: Sequence[int], subtracts: Sequence[int] = ()) -> int:
    return sum(adds) - sum(subtracts)


def placed_shares(surplus: int, shares: Sequence[Fraction]) -> list[int]:
    """The owners' parts of the placed surplus, adding up to it exactly."""
    return [int(p) for p in split_largest_remainder(Decimal(surplus), shares, ONE)]
