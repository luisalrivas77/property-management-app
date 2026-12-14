"""The deduction flag job: the model points out private lines that may be deductible (docs/
phases/phase-11.md §6.2, §7, D676, D677, D684).

One run per workspace looks at every year with a deduction catalogue up to today's: the
private-account debits code skipped for none of its reasons and found nothing in, that no live
decision names and that `deduction_scan` does not list for the year's catalogue version
(services.deductions.flag_due, rules/tax/deductions/flag.due), at most FLAG_LIMIT a run, in
batches of FLAG_BATCH lines per call:

- **After each import** (services.deductions.after_confirmed: a private debit is confirmed,
  which is how the matching job books an import's lines) and **on the button** „Absetzbares
  suchen“ (POST /tax/{year}/deductions/scan): one run for the workspace, queued once while one
  waits (jobs.enqueue.enqueue_flag). Every run takes FLAG_LOCK, so one runs at a time. A run
  sends only lines not yet sent, so after the first run it sends an import's new lines.

The gate (D677, D168): `settings.ai_enabled`, a model client for the workspace, and
services.workspace_settings.private_ai_allowed (the switch „Private Konten mit KI zuordnen“
and its consent): every line here is on a private account. Read at the start and again before
each call; closed, nothing is sent, and the read's `held_back` counts what waits.

Each call is the classify tier (ai/requests.flag_request, Haiku), no second tier, no retry.
What a line carries is D168's and nothing more (flag.request_line; the texts scrubbed of IBANs
and tenant names, services.deductions.flag_texts). Its ai_call row (job `flag_deductions`, no
document, no transaction) stores in `output` the year, the catalogue version and the counts,
never a bank text; its `raw_text` keeps the model's answer, as every ai_call does. Code keeps
an answer only when its kind is a model_flag kind, its quote is the line's own words and its
confidence reaches the catalogue's floor (flag.keep_flags); each kept one becomes an open
candidate found by the model (services.deductions.store_flags, event deduction.found), which
the decision rule then decides exactly as code's (the model never sets a figure, D676).

Marks: every line of an answered call is marked in deduction_scan, found or not, and so is
every line of a refused or unparsable answer and of a failure that is not retryable: a line is
sent once per catalogue version. A retryable failure (429, 5xx, a timeout), the spend limit and
a max_tokens stop (FLAG_MAX_TOKENS holds a full batch, so it means a broken answer, not a long
one) mark nothing and end the run: those lines go with the next run. No log line carries a bank
value, a model answer or an exception message: only counts and class names.
"""

import logging
from dataclasses import dataclass
from uuid import UUID

from hausbuch.ai.client import ModelCallError
from hausbuch.ai.provenance import record_ai_call
from hausbuch.ai.requests import flag_request
from hausbuch.db.session import workspace_transaction
from hausbuch.rules.errors import RuleError
from hausbuch.rules.tax.deductions.flag import (
    FLAG_BATCH,
    DueLine,
    KeptFlag,
    flag_data,
    keep_flags,
    read_flags,
    request_line,
)
from hausbuch.schemas.deductions import DeductionCatalogue
from hausbuch.schemas.enums import ActorType
from hausbuch.services import deductions
from hausbuch.services.context import Actor, new_command
from hausbuch.services.documents import LOCAL_TIME_ZONE
from hausbuch.services.workspace_settings import private_ai_allowed

from .document_read import JobDeps
from .enqueue import FLAG_TASK

FLAG_LIMIT = 1000  # lines a run sends at most; the rest go with the next run
OUTPUT_INVALID = "ai.output_invalid"
SYSTEM_ACTOR = Actor(ActorType.SYSTEM, FLAG_TASK)

logger = logging.getLogger("hausbuch.jobs.deduction_flag")


@dataclass
class FlagResult:
    sent: int = 0  # lines sent
    flagged: int = 0  # candidates stored
    refused: int = 0  # lines of refused or unparsable answers
    failed: int = 0  # lines of failed calls
    stopped: bool = False


@dataclass(frozen=True)
class _Work:
    tax_year: int
    catalogue: DeductionCatalogue
    lines: list[DueLine]
    texts: dict[UUID, dict[str, str]]


def _allowed(deps: JobDeps, workspace_id: UUID) -> bool:
    with workspace_transaction(deps.engine, workspace_id) as conn:
        return private_ai_allowed(conn)


def run_flag(deps: JobDeps, *, workspace_id: UUID, limit: int = FLAG_LIMIT) -> FlagResult:
    """One run for one workspace (see the module); never raises for one batch's failure."""
    result = FlagResult()
    today = deps.clock().astimezone(LOCAL_TIME_ZONE).date()
    work: list[_Work] = []
    with workspace_transaction(deps.engine, workspace_id) as conn:
        deps = deps.with_client(conn)
        if not deps.settings.ai_enabled or deps.model_client is None:
            return result
        if not private_ai_allowed(conn):
            return result
        left = limit
        for tax_year in deductions.flag_years(today):
            if left <= 0:
                break
            try:
                year, due = deductions.flag_due(conn, tax_year)
            except RuleError:
                continue
            due = due[:left]
            left -= len(due)
            if due:
                texts = deductions.flag_texts(conn, due)
                work.append(_Work(tax_year, year.catalogue, due, texts))
    client = deps.model_client
    for item in work:
        for start in range(0, len(item.lines), FLAG_BATCH):
            batch = item.lines[start : start + FLAG_BATCH]
            if result.sent and not _allowed(deps, workspace_id):
                result.stopped = True
                break
            if not _send(deps, client, workspace_id, item, batch, result):
                result.stopped = True
                break
        if result.stopped:
            break
    fields = {
        "event": "deductions_flagged",
        "sent": result.sent,
        "flagged": result.flagged,
        "refused": result.refused,
        "failed": result.failed,
        "stopped": result.stopped,
    }
    logger.info("private lines flagged", extra={"fields": fields})
    return result


def _send(deps, client, workspace_id: UUID, item: _Work, batch, result: FlagResult) -> bool:
    """One call for `batch`; False when the run must stop (retryable failure, spend limit,
    max_tokens stop)."""
    sent = [
        request_line(i, line, item.texts[line.transaction_id])
        for i, line in enumerate(batch, start=1)
    ]
    # prepared once: the provider's model and body, sent and recorded (D667)
    request = client.prepare(flag_request(deps.settings, flag_data(item.catalogue, sent)))
    version = item.catalogue.version
    output = {"tax_year": item.tax_year, "catalogue_version": version, "lines": len(batch)}
    result.sent += len(batch)
    try:
        response = client.send(request)
    except ModelCallError as failure:
        retry = failure.limit or failure.retryable
        with workspace_transaction(deps.engine, workspace_id) as conn:
            record_ai_call(
                conn,
                workspace_id=workspace_id,
                request=request,
                failure=failure,
                output=output | {"flagged": 0, "marked": not retry},
            )
            if not retry:
                ctx = new_command(conn, workspace_id, SYSTEM_ACTOR, now=deps.clock())
                deductions.mark_scanned(ctx, version, [x.transaction_id for x in batch])
        result.failed += len(batch)
        return not retry
    kept: list[KeptFlag] | None = None
    if response.stop_reason not in ("refusal", "max_tokens"):
        try:
            kept = keep_flags(read_flags(response.text), sent, item.catalogue)
        except ValueError:
            kept = None
    cut = response.stop_reason == "max_tokens"
    with workspace_transaction(deps.engine, workspace_id) as conn:
        call_id = record_ai_call(
            conn,
            workspace_id=workspace_id,
            request=request,
            response=response,
            output=output | {"flagged": len(kept or ()), "marked": not cut},
            error_code=None if kept is not None else OUTPUT_INVALID,
        )
        ctx = new_command(conn, workspace_id, SYSTEM_ACTOR, now=deps.clock())
        stored = deductions.store_flags(
            ctx,
            tax_year=item.tax_year,
            catalogue_version=version,
            sent=batch,
            kept=kept or [],
            call_id=call_id,
            mark=not cut,
        )
    if kept is None:
        result.refused += len(batch)
    result.flagged += stored
    return not cut
