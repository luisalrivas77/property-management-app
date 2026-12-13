"""The judge job: the AI says what kind each household payment is (docs/phases/phase-10.md
§7.18 (e), D333).

One run per workspace asks the model about the household's spending payments not asked yet
(services.judgements.due_payments: confirmed private lines from 1 Jan 2026, money out outside
the everyday codes and the depot's and card's own codes; no judgement, no judge call on the
line since the allocation was written), oldest booking first, at most CATCH_UP_LIMIT a run:

- **The daily catch-up** (JUDGE_DAILY_CRON, every provisioned workspace): a payment confirmed
  by a person, a rule or auto-accept alike gets its kind by the next morning at the latest,
  and the history back to January 2026 is judged at most CATCH_UP_LIMIT a run, oldest first
  (so while a backlog lasts, a just-confirmed line waits behind older ones). A refused or
  failed answer is not asked again by the catch-up (it would ask the same oldest payments every
  day); a re-booked payment (a new allocation) is.
- **Right after confirmation** (services.judgements.after_confirmed, from services.allocations
  when a set is confirmed): one run for the workspace's payments not asked yet, queued once
  per workspace while it waits (jobs.enqueue.enqueue_judge_due); the daily run stays the
  backstop. All judge jobs share JUDGE_LOCK, so one runs at a time.
- **„wieder automatisch erkennen“** (services.spending_marks.record_payee with `payee_auto`)
  queues one run for that payment, asked again whatever was asked before (`again`).

The gate is the household categorize call's exactly (D168): `settings.ai_enabled`, a model
client for the workspace, and services.workspace_settings.private_ai_allowed (the switch
ai_private_accounts and two members' consent), read at the start and again before each call;
closed, nothing is sent. Each call is Haiku (ai/requests.judge_request), no second tier, no
retry: its ai_call row (job `judge`, the line's transaction_id, never a document_id: ai_call
rows of a document go with it, and spending_judgement.ai_call_id is a NOT NULL foreign key of
an append-only table; its `output` names the allocation asked about, with the parsed
answer when there is one, so a payment is asked once) and, for an answer rules/recurring/
judgement accepts, its spending_judgement row with the event household.spending_judged, in
one transaction. A refused answer (refusal or max_tokens stop, unparsable, over-long, a
subscription without an interval) stores the call with error code ai.output_invalid and no
judgement. A failed call stores its failure; the workspace's spend limit or a retryable
error ends the run (the next day's run continues), any other failure goes on with the next
payment. No log line carries a bank value, a model answer or an exception message: only ids,
counts and class names.
"""

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

from hausbuch.ai.client import ModelCallError
from hausbuch.ai.provenance import record_ai_call
from hausbuch.ai.requests import judge_request
from hausbuch.auth.lookup import provisioned_workspace_ids
from hausbuch.db.session import workspace_transaction
from hausbuch.rules.recurring.judgement import read_output
from hausbuch.schemas.enums import ActorType
from hausbuch.services import judgements
from hausbuch.services.context import Actor, new_command
from hausbuch.services.documents import LOCAL_TIME_ZONE
from hausbuch.services.recurring import spending_lines
from hausbuch.services.workspace_settings import private_ai_allowed

from .document_read import JobDeps
from .enqueue import JUDGE_TASK

JUDGE_DAILY_TASK = "judge_spending_daily"
JUDGE_DAILY_CRON = "45 8 * * *"  # after health_daily (08:30), the worker's clock (UTC)
CATCH_UP_LIMIT = 200
OUTPUT_INVALID = "ai.output_invalid"
_STOPS = ("refusal", "max_tokens")
SYSTEM_ACTOR = Actor(ActorType.SYSTEM, JUDGE_TASK)

logger = logging.getLogger("hausbuch.jobs.judge")


@dataclass
class JudgeResult:
    asked: int = 0
    judged: int = 0
    refused: int = 0
    failed: int = 0
    stopped: bool = False


def _allowed(deps: JobDeps, workspace_id: UUID) -> bool:
    with workspace_transaction(deps.engine, workspace_id) as conn:
        return private_ai_allowed(conn)


def run_judge(
    deps: JobDeps,
    *,
    workspace_id: UUID,
    only: Iterable[UUID] | None = None,
    again: bool = False,
    limit: int = CATCH_UP_LIMIT,
) -> JudgeResult:
    """One run for one workspace (see the module); never raises for one payment's failure."""
    result = JudgeResult()
    now = deps.clock()
    today = now.astimezone(LOCAL_TIME_ZONE).date()
    with workspace_transaction(deps.engine, workspace_id) as conn:
        deps = deps.with_client(conn)
        if not deps.settings.ai_enabled or deps.model_client is None:
            return result
        if not private_ai_allowed(conn):
            return result
        lines = spending_lines(conn, today)
        due = judgements.due_payments(conn, lines, only=only, again=again, limit=limit)
        asks = [(line, judgements.judge_input(conn, line, lines, today)) for line in due]
    client = deps.model_client
    for line, data in asks:
        if result.asked and not _allowed(deps, workspace_id):
            result.stopped = True
            break
        # As the workspace's provider is sent it (D666): its model, its body's hash.
        request = client.prepare(judge_request(deps.settings, data))
        result.asked += 1
        try:
            response = client.send(request)
        except ModelCallError as failure:
            with workspace_transaction(deps.engine, workspace_id) as conn:
                record_ai_call(
                    conn,
                    workspace_id=workspace_id,
                    request=request,
                    transaction_id=line.transaction_id,
                    failure=failure,
                    output={"allocation_id": str(line.allocation_id)},
                )
            result.failed += 1
            if failure.limit or failure.retryable:
                result.stopped = True
                break
            continue
        output: dict = {"allocation_id": str(line.allocation_id)}
        judgement = None
        if response.stop_reason not in _STOPS:
            try:
                parsed, judgement = read_output(response.text)
                output.update(parsed.model_dump(mode="json"))
            except ValueError:
                judgement = None
        with workspace_transaction(deps.engine, workspace_id) as conn:
            call_id = record_ai_call(
                conn,
                workspace_id=workspace_id,
                request=request,
                transaction_id=line.transaction_id,
                response=response,
                output=output,
                error_code=None if judgement is not None else OUTPUT_INVALID,
            )
            if judgement is not None:
                ctx = new_command(conn, workspace_id, SYSTEM_ACTOR, now=deps.clock())
                judgements.store(ctx, line.allocation_id, judgement, call_id)
        if judgement is None:
            result.refused += 1
        else:
            result.judged += 1
    fields = {
        "event": "spending_judged",
        "asked": result.asked,
        "judged": result.judged,
        "refused": result.refused,
        "failed": result.failed,
        "stopped": result.stopped,
    }
    logger.info("household payments judged", extra={"fields": fields})
    return result


def run_judge_daily(deps: JobDeps, *, workspace_ids: Iterable[UUID] | None = None) -> int:
    """The daily catch-up over every provisioned workspace; returns the payments judged. A
    failed workspace is logged by its exception class; the next day's run asks again."""
    ids = provisioned_workspace_ids(deps.engine) if workspace_ids is None else workspace_ids
    judged = 0
    for ws in sorted(set(ids)):
        try:
            judged += run_judge(deps, workspace_id=ws).judged
        except Exception as exc:  # noqa: BLE001 - class name only: a message can quote data
            fields = {"event": "judge_workspace_failed", "exc_type": type(exc).__name__}
            logger.error("a workspace's payments were not judged", extra={"fields": fields})
    return judged
