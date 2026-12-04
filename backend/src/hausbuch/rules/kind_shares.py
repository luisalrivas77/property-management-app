"""Whole percents that add up to 100 (docs/phases/phase-10.md §7.14; mockup 33f frame 1, the
legend of Anlagen › Übersicht's bar: „ETF 39 % Krypto 10 % Immobilie 51 %“).

Each part's share of the positive parts, a part below zero counted as zero, rounded down to a
whole percent; the points left over go to the parts with the largest remainders (the earlier
part on a tie), so the legend never reads 99 % or 101 %. Pure.
"""

from collections.abc import Mapping
from decimal import Decimal

HUNDRED = Decimal("100")


def whole_percents(values: Mapping[str, Decimal]) -> dict[str, int] | None:
    """None when no part is positive."""
    parts = {key: max(value, Decimal(0)) for key, value in values.items()}
    total = sum(parts.values(), Decimal(0))
    if total <= 0:
        return None
    raw = {key: value * HUNDRED / total for key, value in parts.items()}
    out = {key: int(share) for key, share in raw.items()}  # int() rounds a positive down
    left = 100 - sum(out.values())
    order = sorted(raw, key=lambda key: (-(raw[key] - out[key]), list(raw).index(key)))
    for key in order[:left]:
        out[key] += 1
    return out
