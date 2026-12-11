"""Business trips as Werbungskosten (docs/phases/phase-4b.md §16.3, D399, D400; fixture
tests/fixtures/phase4b/business_trips.yaml). Pure, no I/O, Decimal throughout.

Per trip, with `r` the year's `business_trip` rule data (§9 Abs. 4a EStG, read 7 Dec 2026):

- fares, hotel, other: the trip's costs by kind; `cut` = breakfasts × cents(share × full-day
  rate), 5.60 in 2026.
- meals: none while the days are missing or for a trip abroad (the foreign rates are not built,
  Q-O244); a one-day trip the day-trip rate when more than 8 hours, else 0; a trip over n ≥ 1
  nights 2 × the travel-day rate + (n − 1) × the full-day rate (S. 3 Nr. 1, 2).
- A breakfast in a hotel price the household paid is no Übernachtungskosten (§9 Abs. 1 S. 3
  Nr. 5a S. 2; the 20 % share: BMF-Schreiben vom 25.11.2020, Rz. 118): with a hotel cost,
  lodging = max(0, hotel − cut); with none the breakfast was provided and cuts the Pauschalen,
  meals = max(0, meals − cut) (S. 8 Nr. 1). A trip abroad keeps the domestic cut (§16.9).
- total = fares + lodging + other + meals; reimbursed = total (full), the amount as paid back
  (partial, not capped) or 0; deductible = max(0, total − reimbursed) per trip, never netted
  across trips (§3c Abs. 1, S. 11; §16.9).

Warnings: anlage_n.trip_days_missing (not paid back in full, no days), the to-do of D402;
anlage_n.trip_abroad_rate_missing (not paid back in full, abroad; `breakfast_cut` when a hotel
breakfast was cut at the domestic rate); anlage_n.trip_cost_other_year (a cost paid in another
year than the row's, counted with the trip, Q-O245); anlage_n.trip_over_reimbursed (partial,
paid back above the total: several trips, or a payment missing?); anlage_n.trip_booking_gone
(phase 10 §7.46 (2)): a booking the trip names is no „Dienstreisen“ line any more (`gone`, from
the service); a cost on it counts nothing.

trip_too_long: the write's bound of S. 6, a last day on or after the same date
`max_trip_months` calendar months after the first day (1 Feb → 30 Apr is the longest; §16.9).
"""

import calendar
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from uuid import UUID

from hausbuch.rules.tax._common import warning
from hausbuch.schemas.employment import (
    AnlageNRuleSet,
    BusinessTripFact,
    ReturnInputFact,
    TripDetail,
)
from hausbuch.schemas.tax import DraftWarning, SourceRef, WarningCode

from ._base import ZERO, cents

TRIP_TOO_LONG = "Eine Dienstreise dauert höchstens drei Monate (§9 Abs. 4a S. 6): bitte teilen"


def _months_later(day: date, months: int) -> date:
    """The same date `months` calendar months later, the month's last day when it has none."""
    index = day.month - 1 + months
    year, month = day.year + index // 12, index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def trip_too_long(fact: BusinessTripFact, rs: AnlageNRuleSet) -> bool:
    """S. 6 (§16.9): the last day on or after the same date max_trip_months months later."""
    if fact.first_day is None or fact.last_day is None:
        return False
    return fact.last_day >= _months_later(fact.first_day, rs.business_trip.max_trip_months)


@dataclass
class TripResult:
    detail: TripDetail
    warnings: list[DraftWarning] = field(default_factory=list)


def _sum(fact: BusinessTripFact, kind: str) -> Decimal:
    return sum((c.amount for c in fact.costs if c.kind == kind), ZERO)


def trip_result(
    row: ReturnInputFact,
    tax_year: int,
    rs: AnlageNRuleSet,
    gone: Collection[UUID] = frozenset(),
) -> TripResult:
    """One trip row's figures (module doc). `gone`: the bookings that are no „Dienstreisen“
    line any more; a cost on one counts nothing."""
    fact = row.value
    assert isinstance(fact, BusinessTripFact)
    r = rs.business_trip
    refs = [SourceRef(kind="return_input", id=row.id)]
    warnings: list[DraftWarning] = []
    if any(i in gone for i in fact.booking_ids()):
        warnings.append(warning(WarningCode.ANLAGE_N_TRIP_BOOKING_GONE, refs, label=fact.label))
        kept = [c for c in fact.costs if c.allocation_id is None or c.allocation_id not in gone]
        fact = fact.model_copy(update={"costs": kept})
    paid_back = fact.reimbursement == "full"
    fares, hotel, other = _sum(fact, "fare"), _sum(fact, "hotel"), _sum(fact, "other")
    cut = fact.breakfasts * cents(r.breakfast_share * r.meal_rate_full_day)
    nights = fact.nights
    full_days = travel_days = day_trip_days = 0
    if nights is None:
        if not paid_back:
            warnings.append(warning(WarningCode.ANLAGE_N_TRIP_DAYS_MISSING, refs, label=fact.label))
    elif fact.abroad:
        if not paid_back:
            # §16.9: a hotel breakfast is cut at the domestic rate; the note says so
            named = {"breakfast_cut": str(cut)} if cut > 0 and hotel > 0 else {}
            warnings.append(
                warning(
                    WarningCode.ANLAGE_N_TRIP_ABROAD_RATE_MISSING, refs, label=fact.label, **named
                )
            )
    elif nights == 0:
        day_trip_days = 1 if fact.away_over_8h else 0
    else:
        travel_days, full_days = 2, nights - 1
    meals = (
        day_trip_days * r.meal_rate_day_trip
        + travel_days * r.meal_rate_travel_day
        + full_days * r.meal_rate_full_day
    )
    if hotel > 0:
        lodging = max(ZERO, hotel - cut)
    else:
        lodging = ZERO
        meals = max(ZERO, meals - cut)
    if any(c.paid_on is not None and c.paid_on.year != tax_year for c in fact.costs):
        warnings.append(warning(WarningCode.ANLAGE_N_TRIP_COST_OTHER_YEAR, refs, label=fact.label))
    total = fares + lodging + other + meals
    if paid_back:
        reimbursed = total
    elif fact.reimbursement == "partial":
        reimbursed = fact.reimbursed  # as received (§16.9), the deduction floored below
        if reimbursed > total:
            warnings.append(
                warning(WarningCode.ANLAGE_N_TRIP_OVER_REIMBURSED, refs, label=fact.label)
            )
    else:
        reimbursed = ZERO
    detail = TripDetail(
        input_id=row.id,
        label=fact.label,
        reimbursement=fact.reimbursement,
        first_day=fact.first_day,
        last_day=fact.last_day,
        abroad=fact.abroad,
        fares=fares,
        hotel=hotel,
        breakfast_cut=cut,
        lodging=lodging,
        other=other,
        full_days=full_days,
        travel_days=travel_days,
        day_trip_days=day_trip_days,
        meals=meals,
        total=total,
        reimbursed=reimbursed,
        deductible=max(ZERO, total - reimbursed),
    )
    return TripResult(detail=detail, warnings=warnings)


@dataclass
class Trips:
    """The year's trips of one owner: their details, Σ deductible and the four line sums;
    `trips.reimbursed` is what was paid back, `trips.total` Σ deductible (§16.9)."""

    results: list[TripResult]

    @property
    def amount(self) -> Decimal:
        return sum((t.detail.deductible for t in self.results), ZERO)

    def lines(self) -> dict[str, Decimal]:
        """The trips.* lines over the trips not paid back in full (§16.3)."""
        counted = [t.detail for t in self.results if t.detail.reimbursement != "full"]
        return {
            "trips.costs": sum((d.fares + d.lodging + d.other for d in counted), ZERO),
            "trips.meals": sum((d.meals for d in counted), ZERO),
            "trips.reimbursed": sum((d.reimbursed for d in counted), ZERO),
            "trips.total": sum((d.deductible for d in counted), ZERO),
        }

    @property
    def warnings(self) -> list[DraftWarning]:
        return [w for t in self.results for w in t.warnings]


def trips_of(
    rows: list[ReturnInputFact],
    tax_year: int,
    rs: AnlageNRuleSet,
    gone: Collection[UUID] = frozenset(),
) -> Trips:
    """Every current business_trip row of the year, in the order given."""
    return Trips([trip_result(r, tax_year, rs, gone) for r in rows])
