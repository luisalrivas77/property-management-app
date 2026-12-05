"""GET /tax/year-end (docs/phases/phase-3.md D329): the December checklist's facts for
Übersicht's „Jetzt dran“. `on` is the day asked for (the frontend sends its own), else the
Berlin day; outside December the answer lists nothing and reads nothing. Not a kept answer
(api/kept_answers.py): it is read in December only, and its lots read the day's prices."""

from datetime import date, datetime

from hausbuch.schemas.year_end import YearEndChecklist
from hausbuch.services.documents import LOCAL_TIME_ZONE
from hausbuch.services.year_end import year_end_checklist

from ..deps import Cmd, domain_router

router = domain_router()


@router.get("/tax/year-end")
def tax_year_end(cmd: Cmd, on: date | None = None) -> YearEndChecklist:
    """From 1 to 31 December: the invoices of a property with no payment found (§11 Abs. 2
    EStG) and the crypto purchases turning free of §23 by 31 January, as facts; empty lists in
    every other month."""
    return cmd.read(year_end_checklist, on or datetime.now(LOCAL_TIME_ZONE).date())
