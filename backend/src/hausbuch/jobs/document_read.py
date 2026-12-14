"""The document_read job: privacy gate, classify, extract, hand the result over (§5.1-§5.5).

Plain synchronous code over the engine, independent of Procrastinate (jobs/tasks.py wraps it),
so it is tested with a fake model client and no queue.

Transactions. No transaction is held open across a model call (a call can take minutes):

1. read: the proposal's state, the workspace setting, the original (verified against its
   SHA-256); gates 1 and 2 end the job here;
2. after each model call, its ai_call row is written and committed at once (failed calls
   included), so provenance exists before the result is used and survives a later failure.
   That transaction first reads the proposal row FOR SHARE: a proposal superseded or
   scrubbed meanwhile (a tenant erasure holds the rows FOR UPDATE while it supersedes and
   scrubs them) gets a row without output or raw text, so a read still in flight cannot
   write content back after the erasure (D42 (3)); see _send;
3. the outcome: services.proposals.record_read_result or record_read_failure, in a
   transaction of its own (D20: every one is a workspace_transaction as the app role).

Retries (§5.1). run_document_read never lets a model or database error escape: it raises
RetryLater (the Procrastinate retry strategy turns it into a scheduled retry, 10 s, 60 s,
5 min) while attempts remain, and records the failure on the last attempt. A 4xx from the API
(other than 429/529) is not retried. Inside one attempt, a refusal or max_tokens stop and an
unparsable answer get one immediate retry each (§5.3).

Nothing here writes a domain table (D14), and no log line carries a document value, a model
answer, an exception message or the API key: only ids, codes and exception class names.
"""

import dataclasses
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Engine, select, update

from hausbuch.ai import documents
from hausbuch.ai.client import (
    ANTHROPIC,
    ModelCallError,
    ModelClient,
    ModelRequest,
    ModelResponse,
    Tier,
    tier_model,
)
from hausbuch.ai.per_workspace import WorkspaceModelClients
from hausbuch.ai.provenance import record_ai_call
from hausbuch.ai.requests import (
    CLASSIFY_PAGES,
    classify_request,
    extract_request,
    extract_retry_request,
    parse_classification,
)
from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import document as document_table
from hausbuch.db.tables import property_ as property_table
from hausbuch.db.tables import proposal as proposal_table
from hausbuch.db.tables import workspace as workspace_table
from hausbuch.rules import depot as depot_rules
from hausbuch.rules import depot_explain
from hausbuch.rules.errors import AI_BLOCKED_PRIVATE_DATA
from hausbuch.rules.extraction_parse import (
    GENERAL_SCRUBBED_KINDS,
    PRIVATE_SUBTYPES,
    SCRUBBED_KINDS,
    TENANT_SUBTYPES,
    PropertyAddress,
    derive_fields,
    extraction_kind,
    parse_lines,
    scrub_general_answer,
    scrubber,
)
from hausbuch.schemas.ai import AiJob, ClassifyOutput, ExtractedValue
from hausbuch.schemas.document import DocumentTyping
from hausbuch.schemas.enums import (
    ActorType,
    DocumentSubtype,
    DocumentType,
    ExtractionKind,
    ProposalStatus,
)
from hausbuch.schemas.extraction import EXTRACTION_MODELS, asked_fields
from hausbuch.services import documents as document_service
from hausbuch.services import proposals
from hausbuch.services import statements as statement_service
from hausbuch.services.bank import (
    card_pdf,
    depot_pdf,
    dkb_pdf,
    is_bank_export,
    is_card_statement,
)
from hausbuch.services.context import Actor, new_command
from hausbuch.services.exchange import is_exchange_export
from hausbuch.services.exchange.stored import import_onto_only_exchange
from hausbuch.services.workspace_settings import private_ai_allowed
from hausbuch.settings import Settings
from hausbuch.storage import BlobStore

from .enqueue import TASK_NAME

# Proposal error codes this job produces (phase-2.md §12 names the first six; the last
# three are new here and reported to the spec).
AI_DISABLED = "ai.disabled"
BLOCKED_TENANT_DATA = "ai.blocked_tenant_data"
UNPARSABLE = "ai.unparsable"
REFUSED = "ai.refused"
TOO_MANY_PAGES = documents.TOO_MANY_PAGES
UNSUPPORTED_MEDIA_TYPE = documents.UNSUPPORTED_MEDIA_TYPE
UNREADABLE = documents.UNREADABLE
ADOBE_FORM = documents.ADOBE_FORM  # D43, not retried
INTERNAL_ERROR = "ai.internal_error"  # not a model error: a bug or the database, retried out
# Phase 6 D176 (3): a credit card statement uploaded as a document (Dokumente, the capture)
# has no import yet, so request_read's check cannot see it; it is never sent to the model and
# is imported on its card account instead. Not retried. Since 13 Nov 2026 a bank's own export
# (camt ZIP or XML, Sparkasse CSV, DKB CSV) is stopped with the same code.
CARD_STATEMENT = proposals.PROPOSAL_BANK_FILE_NOT_READ
# Phase 6 D166, step 5a: an exchange's export (BISON's, or one of Binance's three) uploaded
# through Dokumente, recognised by its header before anything else; never classified or sent
# to the model (it holds Binance's User ID and addresses). Not retried.
EXCHANGE_EXPORT = proposals.PROPOSAL_EXCHANGE_EXPORT_NOT_READ
# Phase 6 step 4 (D168): a depot document while ai_private_accounts is off, stopped before the
# model sees it when its text layer names the depot, else right after the classifier typed it.
# Not retried: „Erneut auslesen“ once the switch is on.
BLOCKED_PRIVATE_DATA = AI_BLOCKED_PRIVATE_DATA
# ai.api_error and ai.unavailable come from hausbuch.ai.client.

RETRY_WAITS_S = (10, 60, 300)  # §5.1: three retries
MAX_RETRIES = len(RETRY_WAITS_S)
_RETRY_STOPS = frozenset({"refusal", "max_tokens"})
_PENDING = (ProposalStatus.QUEUED.value, ProposalStatus.RUNNING.value)
SYSTEM_ACTOR = Actor(ActorType.SYSTEM, TASK_NAME)

logger = logging.getLogger("hausbuch.jobs.document_read")


class RetryLater(Exception):
    """Raised to Procrastinate: run this job again in `wait_s` seconds."""

    def __init__(self, wait_s: int) -> None:
        super().__init__(f"retry in {wait_s} s")
        self.wait_s = wait_s


@dataclass(frozen=True)
class JobDeps:
    """What a job needs from the process; built once by jobs.worker.build_worker."""

    engine: Engine
    settings: Settings
    blob_store: BlobStore
    model_client: ModelClient | None  # None when the AI layer is off (gate 1 needs no client)
    clock: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))
    # Phase 6 D260: the production worker resolves each workspace's Anthropic key when a job
    # runs (with_client / for_workspace); a client handed in (tests, evals) wins and is kept.
    model_clients: WorkspaceModelClients | None = None
    # Phase 10 §7.4: the API's store of kept answers (api.kept_answers.KeptAnswers) for the
    # warm step and the daily check; None in a process that serves no requests.
    kept_answers: Any = None

    def with_client(self, conn: Connection) -> "JobDeps":
        """These deps with the model client of `conn`'s workspace (None: no key, or a typed
        key that cannot be read); unchanged when a client was handed in."""
        if self.model_clients is None:
            return self
        client = self.model_clients.client(conn, self.settings)
        return dataclasses.replace(self, model_client=client)

    def for_workspace(self, workspace_id: UUID) -> "JobDeps":
        """with_client in a transaction of its own."""
        if self.model_clients is None:
            return self
        with workspace_transaction(self.engine, workspace_id) as conn:
            return self.with_client(conn)


class _Stop(Exception):
    """The job ends with record_read_failure(code, ai_call_id)."""

    def __init__(self, code: str, ai_call_id: UUID | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.ai_call_id = ai_call_id


class _CallFailed(Exception):
    """A model call raised; its ai_call row is written."""

    def __init__(self, error: ModelCallError, ai_call_id: UUID) -> None:
        super().__init__(error.error_code)
        self.error = error
        self.ai_call_id = ai_call_id


@dataclass(frozen=True)
class _Original:
    proposal_id: UUID
    media_type: str
    data: bytes
    tenant_documents_allowed: bool
    contains_tenant_data: bool  # gate 2: the row's flag (uploader or an earlier classify)
    # The workspace's property addresses: the only addresses a general reading keeps
    # (PR #135 review, F2), loaded here and never taken from the model's answer.
    properties: tuple[PropertyAddress, ...] = ()
    # Phase 3 D143: a document code typed (a payment proof uploaded from its bill's to-do) is
    # read as that kind without a classify call (pretyped_classification).
    pretyped: ClassifyOutput | None = None
    # Phase 6 D168: whether the depot's documents may reach the model (the switch is on and
    # its consent recorded), read with the proposal; re-read before the extraction.
    private_allowed: bool = False


def run_document_read(
    deps: JobDeps,
    *,
    workspace_id: UUID,
    document_id: UUID,
    proposal_id: UUID,
    attempt: int,
) -> None:
    """One attempt (0 is the first run; Procrastinate's job.attempts). Returns when the
    proposal has its outcome (or there was nothing to do); raises RetryLater otherwise.

    The retry and the failure are raised and recorded outside the except blocks, so no
    exception (whose text could quote SQL parameters or a response) is chained to them."""
    log = {"event": "document_read", "document_id": str(document_id), "attempt": attempt}
    target = proposal_id
    failure: tuple[str, UUID | None] | None = None
    retryable = False
    try:
        deps = deps.for_workspace(workspace_id)  # D260: the workspace's key, resolved now
        original = _load(deps, workspace_id, document_id, proposal_id)
        if original is None:
            logger.info("nothing to read", extra={"fields": log | {"outcome": "skipped"}})
            return
        target = original.proposal_id
        log["proposal_id"] = str(target)
        _read(deps, workspace_id, document_id, original)
    except _Stop as stop:
        failure = (stop.code, stop.ai_call_id)
    except _CallFailed as failed:
        error = failed.error
        log |= {"status": error.status, "request_id": error.request_id}
        failure, retryable = (error.error_code, failed.ai_call_id), error.retryable
    except Exception as exc:  # a bug, the database, the blob store: class name only
        log["exc_type"] = type(exc).__name__
        failure, retryable = (INTERNAL_ERROR, None), True

    if failure is None:
        logger.info("document read", extra={"fields": log | {"outcome": "ready"}})
        return
    code, ai_call_id = failure
    log["error_code"] = code
    if retryable and attempt < MAX_RETRIES:
        wait_s = RETRY_WAITS_S[attempt]
        logger.warning("document read retried", extra={"fields": log | {"retry_in_s": wait_s}})
        raise RetryLater(wait_s)
    _fail(deps, workspace_id, target, code, ai_call_id, attempt + 1, log, document_id=document_id)


def _fail(
    deps: JobDeps,
    workspace_id: UUID,
    proposal_id: UUID,
    code: str,
    ai_call_id: UUID | None,
    attempts: int,
    fields: dict,
    *,
    document_id: UUID | None = None,
) -> None:
    """record_read_failure; `attempts` counts the runs so far (the first one included).

    A statement file (CARD_STATEMENT) whose IBAN or number an account already holds is then
    imported onto it in the same transaction (phase 6, 14 Nov 2026: a later upload needs no
    click), which supersedes the failure just recorded; a refused import rolls back to its
    savepoint and the offer waits on the document page."""
    try:
        with workspace_transaction(deps.engine, workspace_id) as conn:
            ctx = new_command(conn, workspace_id, SYSTEM_ACTOR, now=deps.clock())
            proposals.record_read_failure(
                ctx, proposal_id, error_code=code, ai_call_id=ai_call_id, attempts=attempts
            )
            if code == CARD_STATEMENT and document_id is not None:
                fields = fields | _follow_account(ctx, deps, document_id)
            elif code == EXCHANGE_EXPORT and document_id is not None:
                fields = fields | _follow_exchange(ctx, deps, document_id)
    except Exception as exc:
        fields = fields | {"record_exc_type": type(exc).__name__}
        logger.error("document read failure not recorded", extra={"fields": fields})
        failed = True
    else:
        failed = False
    if failed:  # outside the except block: nothing chained
        raise JobFailed()
    logger.warning("document not read", extra={"fields": fields})


def _follow_account(ctx, deps: JobDeps, document_id: UUID) -> dict:
    """statements.import_onto_holding_account under a savepoint; the log fields it adds
    (the outcome only, never a number or an amount)."""
    try:
        with ctx.conn.begin_nested():
            imported = statement_service.import_onto_holding_account(
                ctx, deps.blob_store, document_id, iban_key=deps.settings.iban_hmac_key
            )
    except Exception as exc:  # noqa: BLE001 - the offer waits; the failure stays recorded
        return {"follow": "refused", "follow_exc_type": type(exc).__name__}
    return {"follow": "imported" if imported is not None else "waiting"}


def _follow_exchange(ctx, deps: JobDeps, document_id: UUID) -> dict:
    """Phase 6 §19 (D429): an exchange's export read at once onto the one account of its
    exchange (services.exchange.stored.import_onto_only_exchange) under a savepoint; the log
    fields it adds (the outcome only)."""
    try:
        with ctx.conn.begin_nested():
            upload = import_onto_only_exchange(ctx, deps.blob_store, document_id)
    except Exception as exc:  # noqa: BLE001 - the offer waits; the stop stays recorded
        return {"follow": "refused", "follow_exc_type": type(exc).__name__}
    return {"follow": "imported" if upload is not None else "waiting"}


class JobFailed(Exception):
    """The failure could not be recorded either; Procrastinate marks the job failed and the
    proposal stays pending (logged above with class names only)."""

    def __init__(self) -> None:
        super().__init__("document_read could not record its outcome")


# --- 1. read ------------------------------------------------------------------------


def _load(
    deps: JobDeps, workspace_id: UUID, document_id: UUID, proposal_id: UUID
) -> _Original | None:
    with workspace_transaction(deps.engine, workspace_id) as conn:
        found = _target_proposal(conn, document_id, proposal_id)
        if found is None:
            return None
        target, tenant = found
        allowed = conn.execute(
            select(workspace_table.c.ai_tenant_documents).where(
                workspace_table.c.id == workspace_id
            )
        ).scalar_one()
        if not deps.settings.ai_enabled or deps.model_client is None:
            # Gate 1 needs neither the original nor the model; _read raises _Stop for it.
            return _Original(target, "", b"", allowed, tenant)
        media_type = document_service.document_media_type(conn, document_id)
        data = document_service.read_original(conn, deps.blob_store, document_id)
        properties = property_addresses(conn)
        document = document_service.get_document(conn, document_id)
        private_allowed = private_ai_allowed(conn)
    pretyped = pretyped_classification(None if document is None else document.typing)
    return _Original(
        target, media_type or "", data, allowed, tenant, properties, pretyped, private_allowed
    )


def pretyped_classification(typing: DocumentTyping | None) -> ClassifyOutput | None:
    """Phase 3 D143: a payment proof is typed by code at its upload (the classifier never
    answers the subtype, CODE_ONLY_SUBTYPES), so its reading starts at the extraction, with
    this classification in place of a classify call. None for every other document."""
    if typing is None or typing.subtype is not DocumentSubtype.PAYMENT_PROOF:
        return None
    return ClassifyOutput(
        type=typing.type,
        subtype=typing.subtype,
        contains_tenant_data=False,
        language="de",
        confidence="high",
    )


def depot_classification(text: str) -> ClassifyOutput | None:
    """Phase 6 step 4: a depot document whose text layer names its kind
    (rules.depot.document_subtype) is typed by code, with this classification in place of a
    classify call. None for every other text."""
    subtype = depot_rules.document_subtype(text)
    if subtype is None:
        return None
    return ClassifyOutput(
        type=depot_rules.DOCUMENT_TYPES[subtype],
        subtype=subtype,
        contains_tenant_data=False,
        language="de",
        confidence="high",
    )


def property_addresses(conn) -> tuple[PropertyAddress, ...]:
    """Street, house number and postal code of every property of the workspace (row-level
    security limits the rows to it), sold ones included: a document may still concern one."""
    rows = conn.execute(
        select(
            property_table.c.street, property_table.c.house_number, property_table.c.postal_code
        ).order_by(property_table.c.id)
    ).all()
    return tuple(PropertyAddress(r.street, r.house_number, r.postal_code) for r in rows)


def _private_allowed(deps: JobDeps, workspace_id: UUID) -> bool:
    """D168 as it is now (read again before the extraction, like gate 3)."""
    with workspace_transaction(deps.engine, workspace_id) as conn:
        return private_ai_allowed(conn)


def _tenant_documents_allowed(deps: JobDeps, workspace_id: UUID) -> bool:
    """The workspace's D16 setting as it is now (gate 3 re-reads it before extraction)."""
    with workspace_transaction(deps.engine, workspace_id) as conn:
        return conn.execute(
            select(workspace_table.c.ai_tenant_documents).where(
                workspace_table.c.id == workspace_id
            )
        ).scalar_one()


def _target_proposal(conn, document_id: UUID, proposal_id: UUID) -> tuple[UUID, bool] | None:
    """The proposal this run serves, with its tenant-data flag (D16 gate 2, read from the
    row and never from the job's arguments): the given one while it is pending; otherwise the
    document's newest pending one, so a job whose proposal a re-run superseded reads for the
    newer proposal, and the re-run's own job (or any duplicate) then finds nothing pending."""
    columns = (proposal_table.c.id, proposal_table.c.contains_tenant_data)
    row = conn.execute(
        select(*columns).where(
            proposal_table.c.id == proposal_id,
            proposal_table.c.document_id == document_id,
            proposal_table.c.status.in_(_PENDING),
        )
    ).first()
    if row is None:
        row = conn.execute(
            select(*columns)
            .where(
                proposal_table.c.document_id == document_id,
                proposal_table.c.status.in_(_PENDING),
            )
            .order_by(proposal_table.c.created_at.desc(), proposal_table.c.id.desc())
            .limit(1)
        ).first()
    return None if row is None else (row.id, row.contains_tenant_data)


# --- 2. classify and extract ---------------------------------------------------------


def _text_pages(original: _Original) -> list[str]:
    """The PDF's text layer per page; empty for an image or a PDF without one."""
    if original.media_type != documents.PDF:
        return []
    return card_pdf.pdf_pages(original.data) or []


def _is_card_statement(pages: list[str]) -> bool:
    """A card statement (services.bank.card_pdf, consors_pdf) or, since phase 6 step 4, a
    depot's cash statement (services.bank.depot_pdf) by its printed layout: both are read by
    code on their account only."""
    return bool(pages) and (
        is_card_statement(pages) or depot_pdf.looks_like(pages) or dkb_pdf.looks_like(pages)
    )


def _is_exchange_export(original: _Original) -> bool:
    """An exchange export by its header line (services.exchange.is_exchange_export); a PDF
    or an image never is one, so it is not decoded as text."""
    if original.media_type == documents.PDF or original.media_type in documents.IMAGE_TYPES:
        return False
    return is_exchange_export(original.data)


def _is_bank_export(original: _Original) -> bool:
    """A bank's export that parse_statement reads (camt, Sparkasse CSV, DKB CSV; phase 6,
    D176 (3) amended 13 Nov 2026); a PDF or an image never is one."""
    if original.media_type == documents.PDF or original.media_type in documents.IMAGE_TYPES:
        return False
    return is_bank_export(original.data, original.media_type)


def _type_statement(
    deps: JobDeps, workspace_id: UUID, document_id: UUID, subtype: DocumentSubtype | None
) -> None:
    """A statement read by code on its account (a bank export, a card statement, a depot's
    cash statement) is typed by code when it is stopped before the model, so Dokumente shows
    what it is before it is imported (Luis, 14 Nov 2026: „The type of the depot document is
    not suggested“). Only an untyped document: a person's typing stays, as import_statement
    does. A failure is logged and never changes the stop: the import types it later."""
    try:
        with workspace_transaction(deps.engine, workspace_id) as conn:
            current = document_service.get_document(conn, document_id)
            if current is None or current.typing is not None:
                return
            ctx = new_command(conn, workspace_id, SYSTEM_ACTOR, now=deps.clock())
            document_service.type_document(
                ctx, document_id, DocumentTyping(type=DocumentType.STATEMENT, subtype=subtype)
            )
    except Exception as exc:  # the class name only, never a value
        logger.warning("statement not typed", extra={"fields": {"exc_type": type(exc).__name__}})


def _note_depot_kind(deps: JobDeps, workspace_id: UUID, document_id: UUID, text: str) -> None:
    """Phase 6 D177: a depot document uploaded before its kind was recorded at upload
    (services.documents.depot_kind_of) gets it at its next reading; code only, before the
    D168 gate, so a document the switch keeps from the model is explained too."""
    kind = depot_explain.document_kind(text)
    if kind is None:
        return
    d = document_table.c
    with workspace_transaction(deps.engine, workspace_id) as conn:
        conn.execute(
            update(document_table)
            .where(d.id == document_id, d.depot_kind.is_(None))
            .values(depot_kind=kind.value)
        )


def _read(
    deps: JobDeps,
    workspace_id: UUID,
    document_id: UUID,
    original: _Original,
) -> None:
    settings = deps.settings
    if not settings.ai_enabled or deps.model_client is None:
        raise _Stop(AI_DISABLED)  # gate 1
    if original.contains_tenant_data and not original.tenant_documents_allowed:
        raise _Stop(BLOCKED_TENANT_DATA)  # gate 2
    try:
        if _is_exchange_export(original):
            raise _Stop(EXCHANGE_EXPORT)  # D166: read by code on its exchange account only
        if _is_bank_export(original):
            _type_statement(deps, workspace_id, document_id, None)
            raise _Stop(CARD_STATEMENT)  # a bank export: imported on its account, by code only
        documents.check_media_type(original.media_type)
        pages = documents.page_count(original.data) if original.media_type == documents.PDF else 1
        if original.media_type == documents.PDF and documents.is_adobe_only_form(original.data):
            raise _Stop(ADOBE_FORM)  # D43: the model would see only Adobe's placeholder page
        text_pages = _text_pages(original)
        _note_depot_kind(deps, workspace_id, document_id, "\n".join(text_pages))
        if _is_card_statement(text_pages):
            depot = depot_pdf.looks_like(text_pages)
            _type_statement(
                deps, workspace_id, document_id, DocumentSubtype.DEPOT_STATEMENT if depot else None
            )
            raise _Stop(CARD_STATEMENT)  # D176 (3), step 4: read by code on its account only
        text = "\n".join(text_pages)
        # D168, step 4: a depot document never reaches the model, not even the classifier,
        # while the switch is off; one whose text names its kind is typed by code.
        if not original.private_allowed and depot_rules.is_depot_document(text):
            raise _Stop(BLOCKED_PRIVATE_DATA)
        first = (
            documents.pdf_pages(original.data, 0, min(CLASSIFY_PAGES, pages))
            if original.media_type == documents.PDF
            else original.data
        )
    except documents.DocumentInputError as exc:
        raise _Stop(exc.code) from None

    classify_id: UUID | None = None
    pretyped = original.pretyped or depot_classification(text)
    if pretyped is not None:
        classification = pretyped  # D143, step 4: no classify call
    else:
        block = documents.document_block(first, original.media_type, citations=False)
        classification, classify_id = _classify(
            deps,
            workspace_id,
            document_id,
            original.proposal_id,
            classify_request(settings, block, original.properties),
        )

    # D168: a depot document the text layer did not show (a photo, a scan) is stopped once the
    # classifier has typed it, and the switch is read again before the extraction.
    if classification.subtype in PRIVATE_SUBTYPES and (
        not original.private_allowed or not _private_allowed(deps, workspace_id)
    ):
        raise _Stop(BLOCKED_PRIVATE_DATA, classify_id)
    tenant = classification.contains_tenant_data or classification.subtype in TENANT_SUBTYPES
    if tenant and not original.tenant_documents_allowed:  # gate 3
        _finish(deps, workspace_id, original.proposal_id, classification, classify_id)
        return
    # The setting was read before the classify call, which can take minutes: read it again,
    # so a workspace that has just turned tenant documents off sends none to extraction.
    if (tenant or original.contains_tenant_data) and not _tenant_documents_allowed(
        deps, workspace_id
    ):
        _finish(deps, workspace_id, original.proposal_id, classification, classify_id)
        return
    # Every document gets a reading since D130: a type without its own reader gets the general
    # one (title and date, plus its subtype group's link fields).
    kind = extraction_kind(classification.type, classification.subtype)
    values, extract_id = _extract(
        deps, workspace_id, document_id, original, pages, kind, classification.subtype
    )
    if classification.subtype is DocumentSubtype.OWN_HOME_COSTS_STATEMENT and _at_a_property(
        values
    ):
        # Phase 11 D681 (S1, review of 14 Dec 2026): the classifier called it the own home's,
        # but its address is a let property's, so it is the rental statement and tenant data.
        # With tenant documents off the reading is not handed over (gate 3, as for an
        # operating_costs_statement); with them on it is read again as the rental one.
        classification = classification.model_copy(
            update={
                "subtype": DocumentSubtype.OPERATING_COSTS_STATEMENT,
                "contains_tenant_data": True,
            }
        )
        if not _tenant_documents_allowed(deps, workspace_id):
            _finish(deps, workspace_id, original.proposal_id, classification, classify_id)
            return
        kind = extraction_kind(classification.type, classification.subtype)
        values, extract_id = _extract(
            deps, workspace_id, document_id, original, pages, kind, classification.subtype
        )
    _finish(
        deps,
        workspace_id,
        original.proposal_id,
        classification,
        classify_id,
        ok=True,
        values=values,
        extract_id=extract_id,
        model=_model(deps, "extract"),
    )


def _at_a_property(values: dict[str, ExtractedValue]) -> bool:
    """A general reading keeps an address only when it is a property's (D96, D131)."""
    return any(
        (v := values.get(name)) is not None and v.value is not None
        for name in ("street", "house_number", "postal_code")
    )


def _classify(
    deps: JobDeps,
    workspace_id: UUID,
    document_id: UUID,
    proposal_id: UUID,
    request: ModelRequest,
) -> tuple[ClassifyOutput, UUID]:
    def parsed(response: ModelResponse) -> _Parsed:
        try:
            classification = parse_classification(response.text)
        except ValueError:
            return _Parsed(None, None, UNPARSABLE)
        return _Parsed(classification, classification.model_dump(mode="json"), None)

    return _with_one_retry(deps, workspace_id, document_id, proposal_id, request, parsed)


def _extract(
    deps: JobDeps,
    workspace_id: UUID,
    document_id: UUID,
    original: _Original,
    pages: int,
    kind: ExtractionKind,
    subtype: DocumentSubtype | None = None,
) -> tuple[dict[str, ExtractedValue], UUID]:
    """All fields of `kind`, merged over the chunks of a long PDF. The first chunk's
    ai_call id is the one handed over (record_read_result takes one; the others are in
    ai_call under the same document). Only the fields the request asked for keep a value
    (asked_fields: the general reading asks its subtype group's fields only, D131); any
    other field is missing, even when the model wrote a line for it."""
    is_pdf = original.media_type == documents.PDF
    ranges = documents.chunks(pages, deps.settings.ai_max_pages) if is_pdf else [(0, 1)]
    merged: dict[str, ExtractedValue] = {}
    first_id: UUID | None = None
    for start, stop in ranges:
        try:
            data = documents.pdf_pages(original.data, start, stop) if is_pdf else original.data
        except documents.DocumentInputError as exc:
            raise _Stop(exc.code, first_id) from None
        block = documents.document_block(data, original.media_type, citations=True)
        request = extract_request(deps.settings, kind, block, subtype=subtype)
        values, call_id = _extract_chunk(
            deps,
            workspace_id,
            document_id,
            original.proposal_id,
            request,
            kind,
            start,
            subtype,
            original.properties,
        )
        first_id = first_id or call_id
        merge_values(merged, values)
    assert first_id is not None
    fields = EXTRACTION_MODELS[kind].model_fields
    asked = asked_fields(kind, subtype)
    values = {
        name: merged.get(name, ExtractedValue.missing())
        if name in asked
        else ExtractedValue.missing()
        for name in fields
    }
    return derive_fields(kind, values), first_id


def _extract_chunk(
    deps: JobDeps,
    workspace_id: UUID,
    document_id: UUID,
    proposal_id: UUID,
    request: ModelRequest,
    kind: ExtractionKind,
    page_offset: int,
    subtype: DocumentSubtype | None = None,
    properties: tuple[PropertyAddress, ...] = (),
) -> tuple[dict[str, ExtractedValue], UUID]:
    # The birth-date rule of the scrub counts back from the job clock's year (D103).
    year = deps.clock().year

    def parsed(response: ModelResponse) -> _Parsed:
        values = parse_lines(
            response.blocks,
            kind,
            page_offset=page_offset,
            reference_year=year,
            subtype=subtype,
            properties=properties,
        )
        if not values:  # no line keyed by a field of this kind
            return _Parsed(None, None, UNPARSABLE)
        output = {key: value.model_dump(mode="json") for key, value in values.items()}
        return _Parsed(values, output, None)

    # The pay documents' and the Einkommensteuerbescheid's raw answer is scrubbed like their
    # values and quotes (D103, D129): no identifier reaches ai_call.raw_text either. So is the
    # general reading's and a Verwaltervertrag's, keeping only a property's own address and a
    # contract number that is no identifier (D131; PR #135 review).
    scrub: Callable[[str], str] | None = None
    if kind in SCRUBBED_KINDS:
        scrub = scrubber(kind, reference_year=year)
    elif kind in GENERAL_SCRUBBED_KINDS:
        scrub = partial(
            scrub_general_answer,
            asked=frozenset(asked_fields(kind, subtype)),
            properties=properties,
        )
    return _with_one_retry(
        deps, workspace_id, document_id, proposal_id, request, parsed, scrub=scrub
    )


_RANK = {"low": 0, "medium": 1, "high": 2}


def merge_values(merged: dict[str, ExtractedValue], values: dict[str, ExtractedValue]) -> None:
    """A stated value replaces a missing one; a later chunk's value replaces an earlier
    stated one only with strictly higher confidence (the first statement wins ties). A cited
    line without a value (a general reading's address that is no property's) counts as
    stated against a missing one, so a later chunk that read nothing never hides it."""
    for key, value in values.items():
        current = merged.get(key)
        first_statement = current is None or (
            current.value is None and (value.value is not None or current.source is None)
        )
        better = (
            current is not None
            and value.value is not None
            and _RANK[value.confidence] > _RANK[current.confidence]
        )
        if first_statement or better:
            merged[key] = value


@dataclass(frozen=True)
class _Parsed:
    result: Any  # what the job uses, None when the answer is unusable
    output: Any  # ai_call.output (JSON)
    error_code: str | None
    # The answer stopped at max_tokens: an extract is then sent again with more room
    # (requests.extract_retry_request), not the same request that ran out.
    cut_off: bool = False


def _with_one_retry(
    deps: JobDeps,
    workspace_id: UUID,
    document_id: UUID,
    proposal_id: UUID,
    request: ModelRequest,
    parse: Callable[[ModelResponse], _Parsed],
    *,
    scrub: Callable[[str], str] | None = None,
) -> tuple[Any, UUID]:
    """Send, record, parse; a refusal / max_tokens stop or an unparsable answer is sent once
    more (§5.3), and a second one ends the job with its code. `scrub` is applied to the raw
    text ai_call stores."""
    parsed = _Parsed(None, None, UNPARSABLE)
    call_id: UUID | None = None
    for _ in range(2):
        parsed, call_id = _send(
            deps, workspace_id, document_id, proposal_id, request, parse, scrub=scrub
        )
        if parsed.error_code is None:
            return parsed.result, call_id
        if parsed.cut_off and request.job is AiJob.EXTRACT:
            request = extract_retry_request(request)
    assert parsed.error_code is not None
    raise _Stop(parsed.error_code, call_id)


def _send(
    deps: JobDeps,
    workspace_id: UUID,
    document_id: UUID,
    proposal_id: UUID,
    request: ModelRequest,
    parse: Callable[[ModelResponse], _Parsed],
    *,
    scrub: Callable[[str], str] | None = None,
) -> tuple[_Parsed, UUID]:
    """One model call and its ai_call row, committed before the response is used.

    The row's transaction reads the proposal FOR SHARE first. A tenant erasure locks the
    document's proposals FOR UPDATE, supersedes and scrubs them and nulls the content of
    their documents' ai_call rows in one transaction, so the two serialise: either this row
    commits first and the erasure's UPDATE (a later statement, read committed) nulls it, or
    the erasure commits first and this row is stored without output and raw text (model,
    tokens and hashes stay: provenance without content). A proposal superseded by a re-run
    is treated the same way; its result is not used (record_read_result is a no-op)."""
    assert deps.model_client is not None
    # As the workspace's provider is sent it (D666): its model, its body's hash, and on
    # Gemini the extract asked with pages and quotes (D667).
    request = deps.model_client.prepare(request)
    try:
        response = deps.model_client.send(request)
    except ModelCallError as error:
        with workspace_transaction(deps.engine, workspace_id) as conn:
            call_id = record_ai_call(
                conn,
                workspace_id=workspace_id,
                request=request,
                document_id=document_id,
                failure=error,
            )
        raise _CallFailed(error, call_id) from None
    if response.stop_reason in _RETRY_STOPS:
        parsed = _Parsed(None, None, REFUSED, cut_off=response.stop_reason == "max_tokens")
    else:
        parsed = parse(response)
    with workspace_transaction(deps.engine, workspace_id) as conn:
        keep_content = _still_served(conn, proposal_id)
        call_id = record_ai_call(
            conn,
            workspace_id=workspace_id,
            request=request,
            document_id=document_id,
            response=response,
            output=parsed.output if keep_content else None,
            error_code=parsed.error_code,
            keep_raw_text=keep_content,
            scrub=scrub,
        )
    return parsed, call_id


def _still_served(conn, proposal_id: UUID) -> bool:
    """False when the proposal is superseded or scrubbed (or gone); locks it FOR SHARE."""
    p = proposal_table
    row = conn.execute(
        select(p.c.status, p.c.scrubbed_at).where(p.c.id == proposal_id).with_for_update(read=True)
    ).first()
    return (
        row is not None
        and row.status != ProposalStatus.SUPERSEDED.value
        and row.scrubbed_at is None
    )


# --- 3. the outcome --------------------------------------------------------------------


def _model(deps: JobDeps, tier: Tier) -> str:
    """The model the workspace's provider reads with, as the proposal's events name their
    actor (`gemini_vertex/…` on Gemini, D666)."""
    provider = deps.model_client.provider if deps.model_client is not None else ANTHROPIC
    return tier_model(provider, deps.settings, tier)


def _finish(
    deps: JobDeps,
    workspace_id: UUID,
    proposal_id: UUID,
    classification: ClassifyOutput,
    classify_id: UUID | None,
    *,
    ok: bool = False,
    values: dict[str, ExtractedValue] | None = None,
    extract_id: UUID | None = None,
    model: str | None = None,
) -> None:
    """record_read_result: `ok` False is the gate 3 stop (blocked_tenant_data)."""
    actor = Actor(ActorType.AI, model or _model(deps, "classify"))
    with workspace_transaction(deps.engine, workspace_id) as conn:
        ctx = new_command(conn, workspace_id, actor, now=deps.clock())
        proposals.record_read_result(
            ctx,
            proposal_id,
            classification=classification,
            classify_call_id=classify_id,
            values=values,
            extract_call_id=extract_id,
            blocked_tenant_data=not ok,
            iban_key=deps.settings.iban_hmac_key,
            store=deps.blob_store,
        )
