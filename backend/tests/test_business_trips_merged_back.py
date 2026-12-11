"""Phase 10 §7.47 10, D643 amended (Luis, 11 Dec 2026: „What you had chosen“): when a trip's
parts are merged back into one Dienstreisen row, the trip keeps its costs as saved (each its own
amount and kind), now on the merged row, their sum capped at the row's amount; never the row's
full amount. services.business_trips.current_trip on hand-built bookings (no database)."""

from decimal import Decimal
from uuid import uuid4

import pytest

from hausbuch.schemas.employment import BusinessTripFact
from hausbuch.services.business_trips import current_trip


def _trip(first, second) -> BusinessTripFact:
    return BusinessTripFact.model_validate(
        {
            "label": "Dienstreise Mai 2026",
            "reimbursement": "none",
            "costs": [
                {"kind": "hotel", "amount": "150.00", "allocation_id": first},
                {"kind": "fare", "amount": "100.00", "allocation_id": second},
            ],
        }
    )


@pytest.mark.parametrize(
    ("merged", "counted"),
    [("300.00", ["150.00", "100.00"]), ("200.00", ["150.00", "50.00"])],
    ids=["row_above_the_sum", "row_below_the_sum"],
)
def test_a_trip_keeps_its_saved_costs_on_the_row_merged_back(merged, counted):
    first, second, row = uuid4(), uuid4(), uuid4()
    # both saved bookings are superseded; each now stands for the merged row (resolve_bookings)
    now = {first: [(row, -Decimal(merged))], second: [(row, -Decimal(merged))]}
    resolved, gone = current_trip(_trip(first, second), now)
    assert gone == set()
    assert [(c.kind, c.amount, c.allocation_id) for c in resolved.costs] == [
        ("hotel", Decimal(counted[0]), row),
        ("fare", Decimal(counted[1]), row),
    ]


def test_the_trip_as_served_saves_again_and_stays_capped():
    """The trip as served names the merged row twice: the schema takes it (a payback is still
    named once), and the sum stays capped at the row."""
    row = uuid4()
    served = _trip(row, row)
    resolved, gone = current_trip(served, {row: [(row, -Decimal("200.00"))]})
    assert gone == set()
    assert [c.amount for c in resolved.costs] == [Decimal("150.00"), Decimal("50.00")]
    with pytest.raises(ValueError, match="named once"):
        BusinessTripFact.model_validate(
            {
                "label": "x",
                "reimbursement": "full",
                "costs": [{"kind": "fare", "amount": "1.00", "allocation_id": row}],
                "reimbursement_allocation_ids": [row],
            }
        )
