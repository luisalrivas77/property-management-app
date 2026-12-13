"""The name job: the AI suggests a short name for each payee of the household (docs/phases/
phase-10.md §7.55 3, D660).

One run per workspace asks the model about the joined payee groups (D652) of the household's
spending lines that have no name in force (no person's, no AI's) and were not asked before,
NAME_BATCH groups per call, at most NAME_LIMIT a run, in the groups' order:

- **The daily catch-up** (NAME_DAILY_CRON, every provisioned workspace): the payees already
  imported before D660 get their names over the first days (`hausbuch payee-names` queues one
  run now), a new payee by the next morning at the latest.
- **Right after confirmation** (services.judgements.after_confirmed, with the judge job): one
  run for the workspace, queued once per workspace while it waits (jobs.enqueue
  .enqueue_names_due). All name runs share NAME_LOCK, so one runs at a time.

The gate is the judge job's (D168, D253): `settings.ai_enabled`, a model client for the workspace,
and services.workspace_settings.private_ai_allowed (the switch ai_private_accounts and two members'
consent): every household spending line is on a private account. Read at the start and again before
each call; closed, nothing is sent. Each call is Haiku (ai/requests.name_request), no second tier,
no retry. Its ai_call row (job `name`, no document, no transaction) stores in `output` the groups
asked as SHA-256 prefixes of their keys (never the payee's words) and how many were named; its
`raw_text` keeps the model's answer, as every ai_call does: the suggested names, never the request's
bank texts. A group is asked once per prompt: an answered call, a refused one (refusal or
max_tokens stop, unparsable) and a failure that is not retryable all count as asked; a retryable
failure or the spend limit ends the run and its groups are asked again by the next run. Asked
means asked with the current name prompt (the call's `prompt_version`, D670): a changed prompt
asks the groups without a name again once, and `hausbuch payee-names --rename-ai` queues a run
that also asks the groups whose name in force is the AI's (`rename_ai`); their new name is a new
row, the newest AI row counts, a person's name still wins, and a group the model now answers
null for keeps its AI name. The names' purpose is written in the app language set or switched
to last by a member (`name_language`, German by default); a call keeps that language in `output`,
and a group asked in the other language counts as not asked (D670).
Each name the model gives (1 to 60 characters once trimmed; the prompt asks for at most 40,
„Marke · Zweck“, D670) is stored as a payee_name row with source `ai` and the call
(services.payee_names.store_ai), with the event household.payee_named, in the call's transaction. A
person's name always wins on read (rules.recurring.names), so a suggestion never replaces it. No log
line carries a bank value, a model answer or an exception message: only counts and class names.
"""

import hashlib
import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import Connection, select

from hausbuch import i18n
from hausbuch.ai.client import ModelCallError
from hausbuch.ai.provenance import record_ai_call
from hausbuch.ai.requests import load_prompt, name_request
from hausbuch.auth.lookup import provisioned_workspace_ids
from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import ai_call as ai_call_table
from hausbuch.db.tables import member_locale as locale_table
from hausbuch.rules.recurring.names import Names
from hausbuch.rules.recurring.series import PayeeGroup, payee_group_list
from hausbuch.schemas.ai import AiJob
from hausbuch.schemas.enums import ActorType
from hausbuch.schemas.judgement import PayeeNamesOutput
from hausbuch.services import payee_names
from hausbuch.services.context import Actor, new_command
from hausbuch.services.documents import LOCAL_TIME_ZONE
from hausbuch.services.recurring import spending_lines
from hausbuch.services.workspace_settings import private_ai_allowed

from .document_read import JobDeps
from .enqueue import NAME_TASK

NAME_DAILY_TASK = "name_payees_daily"
NAME_DAILY_CRON = "50 8 * * *"  # after judge_spending_daily (08:45), the worker's clock (UTC)
NAME_BATCH = 25
NAME_LIMIT = 200
NAME_MAX = 60
PURPOSE_SHOWN = 140  # a purpose text is cut to this many characters: the brand is in front
OUTPUT_INVALID = "ai.output_invalid"
_STOPS = ("refusal", "max_tokens")
SYSTEM_ACTOR = Actor(ActorType.SYSTEM, NAME_TASK)

logger = logging.getLogger("hausbuch.jobs.payee_names")


@dataclass
class NameResult:
    asked: int = 0
    named: int = 0
    refused: int = 0
    failed: int = 0
    stopped: bool = False


def asked_mark(key: str) -> str:
    """How an asked group is kept on its ai_call row: a SHA-256 prefix of its key."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def name_prompt_version() -> str:
    """The name prompt's version (its SHA-256 prefix), as every name call records it."""
    return load_prompt("name_payees").version


def name_language(conn: Connection) -> i18n.Locale:
    """The language the names are written in (D670): the member_locale row (migration 0058)
    changed last, German without one. A row is written when a member is first seen and when
    they switch language, not on every request, so this is the language set or switched to
    most recently, which is the last used one unless two members keep different ones."""
    c = locale_table.c
    query = select(c.locale).order_by(c.updated_at.desc()).limit(1)
    locale = conn.execute(query).scalar()
    return i18n.EN if locale == i18n.EN else i18n.DE


def _asked(conn: Connection, language: str) -> set[str]:
    """The groups asked with the current name prompt in `language` (D670): a call of an
    earlier prompt version, or in the other language, no longer counts, so a changed prompt
    or language asks its groups again once. A call recorded before D670 names no language:
    German."""
    c = ai_call_table.c
    out: set[str] = set()
    query = select(c.output).where(
        c.job == AiJob.NAME.value, c.prompt_version == name_prompt_version()
    )
    for (output,) in conn.execute(query):
        if isinstance(output, dict) and output.get("language", i18n.DE) == language:
            out.update(str(m) for m in output.get("asked", ()))
    return out


def due_groups(
    conn: Connection,
    today: date,
    limit: int = NAME_LIMIT,
    *,
    rename_ai: bool = False,
    language: str | None = None,
) -> list[PayeeGroup]:
    """The payee groups without a name in force (with `rename_ai` also those whose name in
    force is the AI's, D670) and not asked with the current prompt in the names' language
    (`name_language` unless given), at most `limit`."""
    groups = payee_group_list(spending_lines(conn, today))
    asked = _asked(conn, name_language(conn) if language is None else language)
    names = Names(groups, payee_names.name_rows(conn))
    due = names.unnamed(ai_too=rename_ai)
    return [g for g in due if asked_mark(g.key) not in asked][:limit]


def name_input(groups: Sequence[PayeeGroup], language: str = i18n.DE) -> dict:
    """The data one call sends: the language the names' purpose is written in (D670), and
    each group numbered from 1, its texts and its code."""
    return {
        "language": language,
        "payees": [
            {
                "id": i,
                "category": g.category.value,
                "texts": [
                    {"counterparty_name": name, "purpose": (purpose or "")[:PURPOSE_SHOWN]}
                    for name, purpose in g.texts
                ],
            }
            for i, g in enumerate(groups, start=1)
        ],
    }


def read_names(text: str, count: int) -> dict[int, str]:
    """The names of the model's answer by the number asked (1 to `count`), each trimmed and
    1 to NAME_MAX characters; ValueError for an answer that does not parse."""
    try:
        parsed = PayeeNamesOutput.model_validate_json(text)
    except ValidationError as exc:
        raise ValueError("unparsable") from exc
    out: dict[int, str] = {}
    for answer in parsed.names:
        name = (answer.name or "").strip()
        if 1 <= answer.id <= count and 1 <= len(name) <= NAME_MAX and answer.id not in out:
            out[answer.id] = name
    return out


def _allowed(deps: JobDeps, workspace_id: UUID) -> bool:
    with workspace_transaction(deps.engine, workspace_id) as conn:
        return private_ai_allowed(conn)


def run_names(
    deps: JobDeps, *, workspace_id: UUID, limit: int = NAME_LIMIT, rename_ai: bool = False
) -> NameResult:
    """One run for one workspace (see the module); never raises for one batch's failure.
    `rename_ai` asks the AI-named groups again too (D670, `hausbuch payee-names --rename-ai`)."""
    result = NameResult()
    today = deps.clock().astimezone(LOCAL_TIME_ZONE).date()
    with workspace_transaction(deps.engine, workspace_id) as conn:
        deps = deps.with_client(conn)
        if not deps.settings.ai_enabled or deps.model_client is None:
            return result
        if not private_ai_allowed(conn):
            return result
        language = name_language(conn)
        due = due_groups(conn, today, limit, rename_ai=rename_ai, language=language)
    client = deps.model_client
    for start in range(0, len(due), NAME_BATCH):
        batch = due[start : start + NAME_BATCH]
        if result.asked and not _allowed(deps, workspace_id):
            result.stopped = True
            break
        # prepared once: the provider's model and body, sent and recorded (D667)
        request = client.prepare(name_request(deps.settings, name_input(batch, language)))
        result.asked += len(batch)
        asked = {"asked": [asked_mark(g.key) for g in batch], "language": language}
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
                    # a retryable failure's groups are asked again by the next run
                    output={"asked": [], "language": language} if retry else asked,
                )
            result.failed += len(batch)
            if retry:
                result.stopped = True
                break
            continue
        names: dict[int, str] | None = None
        if response.stop_reason not in _STOPS:
            try:
                names = read_names(response.text, len(batch))
            except ValueError:
                names = None
        with workspace_transaction(deps.engine, workspace_id) as conn:
            call_id = record_ai_call(
                conn,
                workspace_id=workspace_id,
                request=request,
                response=response,
                output={**asked, "named": 0 if names is None else len(names)},
                error_code=None if names is not None else OUTPUT_INVALID,
            )
            if names:
                ctx = new_command(conn, workspace_id, SYSTEM_ACTOR, now=deps.clock())
                for i, name in sorted(names.items()):
                    payee_names.store_ai(ctx, batch[i - 1].key, name, call_id)
        if names is None:
            result.refused += len(batch)
        else:
            result.named += len(names)
    fields = {
        "event": "payees_named",
        "asked": result.asked,
        "named": result.named,
        "refused": result.refused,
        "failed": result.failed,
        "stopped": result.stopped,
    }
    logger.info("household payees named", extra={"fields": fields})
    return result


def run_names_daily(deps: JobDeps, *, workspace_ids: Iterable[UUID] | None = None) -> int:
    """The daily catch-up over every provisioned workspace; returns the payees named. A failed
    workspace is logged by its exception class; the next day's run asks again."""
    ids = provisioned_workspace_ids(deps.engine) if workspace_ids is None else workspace_ids
    named = 0
    for ws in sorted(set(ids)):
        try:
            named += run_names(deps, workspace_id=ws).named
        except Exception as exc:  # noqa: BLE001 - class name only: a message can quote data
            fields = {"event": "names_workspace_failed", "exc_type": type(exc).__name__}
            logger.error("a workspace's payees were not named", extra={"fields": fields})
    return named
