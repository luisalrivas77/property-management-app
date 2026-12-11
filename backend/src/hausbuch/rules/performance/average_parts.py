"""Phase 10 §7.47 8 (D641): the rows behind the flat's „Überschuss im Monat“.

The running year's monthly average (services.performance.running_year_cash, D607) sums the
year's booked lines of the months held and the forecast of the months left. This module splits
that sum into the rows of its basis, the four of „Diesen Monat erwartet“ plus the year's other
income when there is any:

    rent_in       Kaltmiete (rent_cold)
    umlagen_in    Nebenkosten-Vorauszahlungen and -abrechnungen of the tenants
    other_income  other income booked to the flat
    hausgeld      the Hausgeld rows (umlagefähig, Verwaltung, Rücklage)
    other_costs   every other cost the year's cash counts (Grundsteuer, insurance, repairs …)
    loan          the loan's interest and principal

Each part's year amount is signed (income +, costs −) and the parts add up exactly to the
year's cash, since they take the same lines (year_figures' blocks) and the same forecast rows
(RestOfYear's sums). The monthly averages are rounded by the largest remainder, so they add
up exactly to the card's `per_month` (cents(year ÷ months), half-up).
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import ROUND_FLOOR, Decimal

from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.tax import AllocationFact

from .rest_of_year import INCOME, LOAN, Row
from .year_figures import INTEREST, OTHER_INCOME, PRINCIPAL, RENT, RUNNING, UMLAGEN_IN, UMLAGEN_OUT

ZERO = Decimal("0")
CENT = Decimal("0.01")

PARTS = ("rent_in", "umlagen_in", "other_income", "hausgeld", "other_costs", "loan")
_HAUSGELD = frozenset({C.HAUSGELD_UMLAGEFAEHIG, C.HAUSGELD_VERWALTUNG, C.HAUSGELD_RUECKLAGE})


def booked_part(category: C) -> str | None:
    """The part a booked line counts in, None for a line the year's cash leaves out (the
    purchase price, a private line's category): year_figures' net_cash blocks."""
    if category in RENT:
        return "rent_in"
    if category in UMLAGEN_IN:
        return "umlagen_in"
    if category in OTHER_INCOME:
        return "other_income"
    if category in INTEREST | PRINCIPAL:
        return "loan"
    if category in _HAUSGELD:
        return "hausgeld"
    if category in UMLAGEN_OUT | RUNNING:
        return "other_costs"
    return None


def forecast_part(category: C) -> str | None:
    """The part a forecast row counts in: RestOfYear's sums (rent_in, umlagen_in, loan, the
    rest as costs)."""
    if category == C.RENT_COLD:
        return "rent_in"
    if category == C.OPERATING_COSTS_PREPAYMENT:
        return "umlagen_in"
    if category in INCOME:
        return None
    if category in LOAN:
        return "loan"
    return "hausgeld" if category in _HAUSGELD else "other_costs"


@dataclass
class Part:
    key: str
    booked: Decimal = ZERO
    forecast: Decimal = ZERO
    lines: list[AllocationFact] = field(default_factory=list)

    @property
    def year_amount(self) -> Decimal:
        return self.booked + self.forecast


def split(held: Iterable[AllocationFact], forecast: Iterable[Row]) -> list[Part]:
    """The parts of a running year: the booked lines of the months held and the forecast rows
    of the months left, each by its part, in PARTS' order; a part with no line, no forecast
    and no amount is left out. Zero lines are ignored (D70)."""
    parts = {key: Part(key) for key in PARTS}
    for a in held:
        key = booked_part(a.category)
        if key is None or a.amount == 0:
            continue
        parts[key].booked += a.amount
        parts[key].lines.append(a)
    for row in forecast:
        key = forecast_part(row.category)
        if key is not None:
            parts[key].forecast += row.amount
    return [p for p in parts.values() if p.lines or p.forecast != 0]


def per_month(amounts: Sequence[Decimal], months: int, total: Decimal) -> list[Decimal]:
    """Each amount ÷ months to the cent, so the results add up exactly to `total` (the card's
    per_month, cents(Σ amounts ÷ months) half-up): each floored to the cent, then one cent more
    to the largest remainders, ties in the amounts' order."""
    exact = [a / months for a in amounts]
    floors = [e.quantize(CENT, rounding=ROUND_FLOOR) for e in exact]
    extra = int(((total - sum(floors, ZERO)) / CENT).to_integral_value())
    if not 0 <= extra <= len(amounts):
        raise ValueError("the total is not the half-up average of the amounts")
    order = sorted(range(len(amounts)), key=lambda i: (-(exact[i] - floors[i]), i))
    for i in order[:extra]:
        floors[i] += CENT
    return floors


__all__ = ["PARTS", "Part", "booked_part", "forecast_part", "per_month", "split"]
