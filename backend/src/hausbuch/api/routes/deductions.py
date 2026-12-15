"""Absetzbares finden (docs/phases/phase-11.md §11): the year's deduction candidates and the
person's decisions on them. The candidates are found and decided by code on every read
(services/deductions.py); only a decision is stored (deduction_candidate, append-only). A
fact is taken over through POST /return-inputs or POST /properties/{id}/tax-inputs with
`from_candidate`, never here.
"""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import Path

from hausbuch.schemas.deductions import (
    CandidateCard,
    DeductionCandidate,
    DeductionOverview,
    DismissBody,
    DismissBookedBody,
    LinkBody,
    ManualCandidateBody,
    PreviewBody,
    ScanAnswer,
)
from hausbuch.services.deductions import (
    create_manual_candidate,
    deduction_overview,
    dismiss_booked,
    dismiss_candidate,
    link_candidate,
    preview_candidate,
    reopen_candidate,
    scan,
    undo_candidate,
)
from hausbuch.services.documents import LOCAL_TIME_ZONE

from ..deps import Cmd, domain_router

router = domain_router()

_YEAR = Path(ge=2000, le=2100)


@router.get("/tax/{tax_year}/deductions")
def deductions_get(cmd: Cmd, tax_year: Annotated[int, _YEAR]) -> DeductionOverview:
    """The year's candidates by group with their state (maybe_covered, not_deductible,
    needs_input, ready), the confirmed, linked and dismissed ones apart, the counts per state
    and whether the model may look at private lines (`ai_private_active`, `held_back`). Each
    card carries the create body „Übernehmen“ posts, the room left under its cap and, when
    ready, the estimate's change (`effect`). 422 tax.no_rule_set before the first catalogue."""
    today = datetime.now(LOCAL_TIME_ZONE).date()
    return cmd.read(deduction_overview, tax_year, today=today)


@router.post("/tax/{tax_year}/deductions/scan", status_code=202)
def deductions_scan(cmd: Cmd, tax_year: Annotated[int, _YEAR]) -> ScanAnswer:
    """Asks the model to look at the private lines not yet seen (§6.2, the button „Absetzbares
    suchen“): with the switch „Private Konten mit KI zuordnen“ on, the flag job is queued once
    for the workspace and `queued` counts the year's lines it will send; with it off nothing is
    queued and `held_back` counts them."""
    return cmd.run(scan, tax_year)


@router.post("/tax/{tax_year}/deductions/{key}/preview")
def deductions_preview(
    cmd: Cmd, tax_year: Annotated[int, _YEAR], key: UUID, body: PreviewBody
) -> CandidateCard:
    """One open card with what the person typed so far (the form of „Übernehmen“), decided
    as the read decides it: once nothing is missing it carries the amount, the room left and
    the effect on the estimate. A read: nothing is written. 409 deduction.candidate_stale
    when the card is not open in this year now."""
    today = datetime.now(LOCAL_TIME_ZONE).date()
    return cmd.read(preview_candidate, tax_year, key, body, today=today)


@router.post("/tax/{tax_year}/deductions/dismiss-booked", status_code=201)
def deductions_dismiss_booked(
    cmd: Cmd, tax_year: Annotated[int, _YEAR], body: DismissBookedBody
) -> DeductionCandidate:
    """A proposal from the bookings (phase 10 D293) dismissed at the difference its card
    showed: it returns only with the part above it. 409 deduction.candidate_stale when no
    current proposal has this group, payee and difference."""
    return cmd.run(dismiss_booked, tax_year, body)


@router.post("/deduction-candidates/{key}/link")
def deduction_link(cmd: Cmd, key: UUID, body: LinkBody) -> CandidateCard:
    """„Ja, ist schon drin“: the candidate is the named current fact; nothing else is
    written. 409 deduction.candidate_stale (not open, or the fact is of another kind or
    year); 404 for an unknown fact."""
    return cmd.run(link_candidate, key, body)


@router.post("/deduction-candidates/{key}/dismiss")
def deduction_dismiss(cmd: Cmd, key: UUID, body: DismissBody) -> CandidateCard:
    """„Nicht absetzbar“ with its reason; the candidate does not come back on its own. 409
    deduction.candidate_stale when it is not open."""
    return cmd.run(dismiss_candidate, key, body)


@router.post("/deduction-candidates/{key}/reopen")
def deduction_reopen(cmd: Cmd, key: UUID) -> DeductionCandidate:
    """A dismissed or linked candidate open again. 409 deduction.candidate_stale otherwise."""
    return cmd.run(reopen_candidate, key)


@router.post("/deduction-candidates/{key}/undo")
def deduction_undo(cmd: Cmd, key: UUID) -> DeductionCandidate:
    """Withdraw the tax_input or return_input row created from a confirmed candidate and
    reopen the candidate in one transaction. 409 deduction.candidate_stale otherwise."""
    return cmd.run(undo_candidate, key)


@router.post("/deduction-candidates/manual", status_code=201)
def deduction_manual(cmd: Cmd, body: ManualCandidateBody) -> CandidateCard:
    """Manually mark a private bank or card debit as a deduction candidate so it appears in
    Absetzbares finden even if automatic matchers and AI flagging missed it."""
    return cmd.run(create_manual_candidate, body)
