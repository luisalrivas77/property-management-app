"""The rent in force on a date (tests/fixtures/phase1/rent_at.yaml).

Rent rows are append-only; a wrong row is superseded by a correction or withdrawn row,
never edited (D12).
"""

from collections.abc import Sequence
from datetime import date

from hausbuch.schemas.enums import RentChangeReason
from hausbuch.schemas.tenancy import RentScheduleEntry


def active_rent_rows(rows: Sequence[RentScheduleEntry]) -> list[RentScheduleEntry]:
    """The rent rows still in force: neither superseded nor withdrawn, in input order."""
    superseded = {r.supersedes_id for r in rows if r.supersedes_id is not None}
    return [
        r for r in rows if r.id not in superseded and r.reason is not RentChangeReason.WITHDRAWN
    ]


def rent_at(rows: Sequence[RentScheduleEntry], at: date) -> RentScheduleEntry | None:
    """The row of one tenancy's schedule that applies on `at`, or None before the first row.

    Superseded and withdrawn rows are dropped. Of the rest, the latest effective_from <= at
    wins; on a tie, the latest recorded_at (then the id, so the result never depends on input
    order). Tenancy bounds are not checked here (validation.check_rent_row).
    """
    candidates = [r for r in active_rent_rows(rows) if r.effective_from <= at]
    if not candidates:
        return None
    return max(candidates, key=lambda r: (r.effective_from, r.recorded_at, r.id))
