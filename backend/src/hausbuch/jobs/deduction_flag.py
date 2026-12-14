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

The gate (D677, D168, D684 amended): `settings.ai_enabled`, a model client for the
workspace, services.workspace_settings.private_ai_allowed (the switch „Private Konten mit KI
zuordnen“ and its consent: every line here is on a private account) and a provider whose flag
eval is recorded (services.deductions.FLAG_EVALUATED_PROVIDERS, Claude until Gemini's eval is
recorded). Read at the start and again before each call; closed, nothing is sent, and the
read's `held_back` counts what waits with its `held_back_reason`.

Each call is the classify tier (ai/requests.flag_request, Haiku), no second tier, no retry.
What a line carries is D168's and nothing more (flag.request_line; the texts scrubbed of IBANs
and tenant names, services.deductions.flag_texts). Its ai_call row (job `flag_deductions`, no
document, no transaction) stores in `output` the year, the catalogue version and the counts,
never a bank text; its `raw_text` keeps the model's answer, as every ai_call does. Code keeps
an answer only when its kind is a model_flag kind, its quote is the line's own words and its
confidence reaches the catalogue's floor (flag.keep_flags); each kept one becomes an open
candidate found by the model (services.deductions.store_flags, event deduction.found), which
the decision rule then decides exactly as code's (the model never sets a figure, D676).

Marks (D684 amended, step 3 review: a line is never retired unread and never sent endlessly):
every line of an answered call is marked `read` in deduction_scan, found or not. A batch whose
answer is refused, malformed (flag.read_flags) or cut (a max_tokens stop: FLAG_MAX_TOKENS holds
a full batch, so it means a broken answer, not a long one), or whose call failed for good (a
400, 413 or 422: the request's own fault), is a bad batch: nothing is marked read, each of its
lines gets one attempt row (services.deductions.record_attempts), and a line's FLAG_ATTEMPTS-th
attempt marks it `unreadable`, never sent again for the catalogue version and counted apart. A
line with a failed attempt is sent alone from then on (flag.batches), so one line the model
cannot read never takes its batch neighbours to `unreadable` with it. The run goes on after a
bad batch and ends at its second. A call that failed for a passing reason (429, 5xx, a timeout)
or at the spend limit records no attempt and ends the run: those lines go with the next run; so
does any other failure (a wrong key, a missing permission, an unknown model), which is the
account's, not the lines'. No log line carries a bank value, a model answer or an exception
message: only counts and class names.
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
    batches,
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

from .document_read import JobDeps
from .enqueue import FLAG_TASK

FLAG_LIMIT = 1000  # lines a run sends at most; the rest go with the next run
BAD_BATCHES = 2  # a run ends at its second bad batch
# A failed call the request itself caused (its shape or size): it counts an attempt per line.
# Any other failure (a wrong key 401, no permission 403, an unknown model 404, a passing one,
# the spend limit) is the account's or the moment's: no attempt, the run ends, so a broken key
# never marks the backlog unreadable.
REQUEST_FAILURES = frozenset({400, 413, 422})
OUTPUT_INVALID = "ai.output_invalid"
_OK, _BAD, _STOP = "ok", "bad", "stop"  # what one batch's call came to
SYSTEM_ACTOR = Actor(ActorType.SYSTEM, FLAG_TASK)

logger = logging.getLogger("hausbuch.jobs.deduction_flag")


@dataclass
class FlagResult:
    sent: int = 0  # lines sent
    flagged: int = 0  # candidates stored
    refused: int = 0  # lines of refused, malformed or cut answers
    failed: int = 0  # lines of failed calls
    unreadable: int = 0  # lines marked unreadable by this run (their third attempt)
    bad_batches: int = 0
    stopped: bool = False
    held_back_reason: str | None = None  # why nothing was sent (the switch, the provider)


@dataclass(frozen=True)
class _Work:
    tax_year: int
    catalogue: DeductionCatalogue
    lines: list[DueLine]
    texts: dict[UUID, dict[str, str]]
    retried: frozenset[UUID]  # lines with a failed attempt: each is sent alone


def _allowed(deps: JobDeps, workspace_id: UUID) -> bool:
    with workspace_transaction(deps.engine, workspace_id) as conn:
        return deductions.flag_hold_reason(conn) is None


def run_flag(deps: JobDeps, *, workspace_id: UUID, limit: int = FLAG_LIMIT) -> FlagResult:
    """One run for one workspace (see the module); never raises for one batch's failure."""
    result = FlagResult()
    today = deps.clock().astimezone(LOCAL_TIME_ZONE).date()
    work: list[_Work] = []
    with workspace_transaction(deps.engine, workspace_id) as conn:
        deps = deps.with_client(conn)
        if not deps.settings.ai_enabled or deps.model_client is None:
            return result
        result.held_back_reason = deductions.flag_hold_reason(conn)
        if result.held_back_reason is not None:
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
                tried = deductions.attempted_lines(conn, year.catalogue.version)
                work.append(_Work(tax_year, year.catalogue, due, texts, frozenset(tried)))
    client = deps.model_client
    for item in work:
        for batch in batches(item.lines, item.retried, FLAG_BATCH):
            if result.sent and not _allowed(deps, workspace_id):
                result.stopped = True
                break
            outcome = _send(deps, client, workspace_id, item, batch, result)
            if outcome == _BAD:
                result.bad_batches += 1
            if outcome == _STOP or result.bad_batches >= BAD_BATCHES:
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
        "unreadable": result.unreadable,
        "bad_batches": result.bad_batches,
        "stopped": result.stopped,
    }
    logger.info("private lines flagged", extra={"fields": fields})
    return result


def _send(deps, client, workspace_id: UUID, item: _Work, batch, result: FlagResult) -> str:
    """One call for `batch`: _OK (answered, every line marked read), _BAD (a bad batch: one
    attempt per line) or _STOP (a passing failure or the spend limit: nothing recorded on
    the lines, the run ends)."""
    sent = [
        request_line(i, line, item.texts[line.transaction_id])
        for i, line in enumerate(batch, start=1)
    ]
    # prepared once: the provider's model and body, sent and recorded (D667)
    request = client.prepare(flag_request(deps.settings, flag_data(item.catalogue, sent)))
    version = item.catalogue.version
    txs = [x.transaction_id for x in batch]
    output = {"tax_year": item.tax_year, "catalogue_version": version, "lines": len(batch)}
    result.sent += len(batch)
    try:
        response = client.send(request)
    except ModelCallError as failure:
        passing = failure.limit or failure.retryable or failure.status not in REQUEST_FAILURES
        with workspace_transaction(deps.engine, workspace_id) as conn:
            call_id = record_ai_call(
                conn,
                workspace_id=workspace_id,
                request=request,
                failure=failure,
                output=output | {"flagged": 0, "marked": None if passing else "attempt"},
            )
            if not passing:
                ctx = new_command(conn, workspace_id, SYSTEM_ACTOR, now=deps.clock())
                spent = deductions.record_attempts(ctx, version, txs, "call_failed", call_id)
                result.unreadable += len(spent)
        result.failed += len(batch)
        return _STOP if passing else _BAD
    kept: list[KeptFlag] | None = None
    reason = {"refusal": "refused", "max_tokens": "max_tokens"}.get(response.stop_reason or "")
    if reason is None:
        try:
            kept = keep_flags(read_flags(response.text), sent, item.catalogue)
        except ValueError:
            reason = "output_invalid"
    with workspace_transaction(deps.engine, workspace_id) as conn:
        call_id = record_ai_call(
            conn,
            workspace_id=workspace_id,
            request=request,
            response=response,
            output=output
            | {"flagged": len(kept or ()), "marked": "read" if kept is not None else "attempt"},
            error_code=None if kept is not None else OUTPUT_INVALID,
        )
        ctx = new_command(conn, workspace_id, SYSTEM_ACTOR, now=deps.clock())
        if kept is None:
            assert reason is not None
            spent = deductions.record_attempts(ctx, version, txs, reason, call_id)
            result.unreadable += len(spent)
            result.refused += len(batch)
            return _BAD
        result.flagged += deductions.store_flags(
            ctx,
            tax_year=item.tax_year,
            catalogue_version=version,
            sent=batch,
            kept=kept,
            call_id=call_id,
        )
    return _OK
