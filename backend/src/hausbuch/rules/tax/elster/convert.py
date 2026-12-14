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

import re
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


def cents_sum(amounts: Sequence[Decimal], rounding: Rounding) -> int:
    """D705 (10): a sum over rows in cents (Anlage SA line 4) as ERiC's rule 1073 checks it:
    the cents added, then rounded once by the sum's rule (649.37 + 300.49 = 949.86, up → 950,
    where rounding each row first would give 650 + 301 = 951)."""
    return whole_euros(sum(amounts, Decimal(0)), rounding)


def placed_total(adds: Sequence[int], subtracts: Sequence[int] = ()) -> int:
    return sum(adds) - sum(subtracts)


def placed_shares(surplus: int, shares: Sequence[Fraction]) -> list[int]:
    """The owners' parts of the placed surplus, adding up to it exactly."""
    return [int(p) for p in split_largest_remainder(Decimal(surplus), shares, ONE)]


# ELSTER's character set Standard_E_V2 (the E10 schema's StringZUBaseCType): printable ASCII,
# most of Latin-1, Œœ Šš Ÿ Žž and €. Typographic punctuation the app's own labels use is written
# as its ASCII twin; any other character is not guessed at (the builder's gap).
_ELSTER_CHARS = re.compile(
    "^[\x20-\x7e\xa1-\xa3\xa5\xa7\xaa-\xac\xae-\xb3\xb5\xb9-\xbb\xbf-\xff"
    "\u0152\u0153\u0160\u0161\u0178\u017d\u017e\u20ac]*$"
)
_TYPOGRAPHIC = str.maketrans(
    {
        "\u2013": "-",  # en dash
        "\u2014": "-",  # em dash
        "\u2011": "-",  # non-breaking hyphen
        "\u201e": '"',  # „
        "\u201c": '"',  # “
        "\u201d": '"',  # ”
        "\u201a": "'",  # ‚
        "\u2018": "'",  # ‘
        "\u2019": "'",  # ’
        "\u2026": "...",  # …
        "\u00a0": " ",  # no-break space
        "\u202f": " ",  # narrow no-break space
    }
)


def elster_text(text: str) -> str | None:
    """A describing text as ELSTER's character set takes it (D705, found by the coverage
    test: phase 3's line labels carry an en dash); None when a character is left that the set
    has no twin for."""
    out = " ".join(text.translate(_TYPOGRAPHIC).split())
    return out if _ELSTER_CHARS.match(out) else None
