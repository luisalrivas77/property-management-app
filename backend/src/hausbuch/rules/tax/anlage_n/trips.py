"""Business trips as Werbungskosten (docs/phases/phase-4b.md §16.3, D399, D400; fixture
tests/fixtures/phase4b/business_trips.yaml). Pure, no I/O, Decimal throughout.

Per trip, with `r` the year's `business_trip` rule data (§9 Abs. 4a EStG, read 7 Dec 2026):

- fares, hotel, other: the trip's costs by kind; `cut` = breakfasts × cents(share × full-day
  rate), 5.60 in 2026.
- meals: none while the days are missing or for a trip abroad (the foreign rates are not built,
  Q-O244); a one-day trip the day-trip rate when more than 8 hours, else 0; a trip over n ≥ 1
  nights 2 × the travel-day rate + (n − 1) × the full-day rate (S. 3 Nr. 1, 2).
- A breakfast in a hotel price the household paid is no Übernachtungskosten (§9 Abs. 1 S. 3
  Nr. 5a S. 2): with a hotel cost, lodging = max(0, hotel − cut); with none the breakfast was
  provided and cuts the Pauschalen, meals = max(0, meals − cut) (S. 8 Nr. 1).
- total = fares + lodging + other + meals; reimbursed = total (full), min(the amount, total)
  (partial) or 0; deductible = total − reimbursed (§3c Abs. 1, S. 11).

Warnings: anlage_n.trip_days_missing (not paid back in full, no days), the to-do of D402;
anlage_n.trip_abroad_rate_missing (not paid back in full, abroad); anlage_n.trip_cost_other_year
(a cost paid in another year than the row's, counted with the trip, Q-O245).
"""

from dataclasses import dataclass, field
from decimal import Decimal

from hausbuch.rules.tax._common import warning
from hausbuch.schemas.employment import (
    AnlageNRuleSet,
    BusinessTripFact,
    ReturnInputFact,
    TripDetail,
)
from hausbuch.schemas.tax import DraftWarning, SourceRef, WarningCode

from ._base import ZERO, cents


@dataclass
class TripResult:
    detail: TripDetail
    warnings: list[DraftWarning] = field(default_factory=list)


def _sum(fact: BusinessTripFact, kind: str) -> Decimal:
    return sum((c.amount for c in fact.costs if c.kind == kind), ZERO)


def trip_result(row: ReturnInputFact, tax_year: int, rs: AnlageNRuleSet) -> TripResult:
    """One trip row's figures (module doc)."""
    fact = row.value
    assert isinstance(fact, BusinessTripFact)
    r = rs.business_trip
    refs = [SourceRef(kind="return_input", id=row.id)]
    warnings: list[DraftWarning] = []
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
            warnings.append(
                warning(WarningCode.ANLAGE_N_TRIP_ABROAD_RATE_MISSING, refs, label=fact.label)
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
        reimbursed = min(fact.reimbursed, total)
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
        deductible=total - reimbursed,
    )
    return TripResult(detail=detail, warnings=warnings)


@dataclass
class Trips:
    """The year's trips of one owner: their details, Σ deductible and the four line sums."""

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


def trips_of(rows: list[ReturnInputFact], tax_year: int, rs: AnlageNRuleSet) -> Trips:
    """Every current business_trip row of the year, in the order given."""
    return Trips([trip_result(r, tax_year, rs) for r in rows])
