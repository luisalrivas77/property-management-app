"""Phase 12 step 3 (docs/phases/phase-12.md §4, §8-§10, §12): checking, previewing,
confirming and sending the joint return through ERiC, the certificate and the log.

**The certificate** (§4, D691): checked once by ERiC with the typed PIN (`cert_check`), its
holder kind and expiry read, the file stored with AES-256-GCM under a key derived by HKDF from
the session key with its own label; the AAD binds workspace, owner and purpose. The PIN is
never stored: it lives in the one request, goes to the child process on stdin and is gone
when it ends. After a rotation of the session key the file must be uploaded again.

**The hash** names the canonical XML: the return as built without the test mark. A test send
transmits the same XML with the test mark in its header (§10: „the same path“); its rows name
the canonical hash, the stored XML document holds the bytes sent.

**A send** (§10 (4), D695) holds one workspace lock for the whole call: a separate session
takes `pg_try_advisory_xact_lock` (a second call is refused, `elster.call_in_flight`, never
queued). Under it: one transaction re-reads the year, re-checks (rules/tax/elster/send_state),
prechecks what can fail without a code (ERiC installed, the certificate opens, the request is
well formed) and commits the `started` row with the XML as sent; then the child process runs
outside any transaction; then one transaction stores the originals and writes the `finished`
row. A process that dies in between leaves the started row: an unknown outcome, never retried,
answered once by a person (`resolve_unknown`, under the same lock). The lock ends with its
session, so a dead API frees it: a started row without a lock holder is unknown, with one it
is in flight.

**Secrets** never leave: no route returns the certificate, a PIN, the Hersteller-ID or an
unmasked identification number; ERiC's message texts are redacted before they are stored or
returned (`redact`).
"""

from __future__ import annotations

import base64
import hashlib
import logging
import os
import re
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import Connection, Engine, exists, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from hausbuch import i18n
from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import document as document_table
from hausbuch.db.tables import document_file as file_table
from hausbuch.db.tables import elster_certificate as certificate_table
from hausbuch.db.tables import elster_confirmation as confirmation_table
from hausbuch.db.tables import elster_transmission as transmission_table
from hausbuch.db.tables import event as event_table
from hausbuch.db.tables import filer_identity as identity_table
from hausbuch.db.tables import return_input as return_input_table
from hausbuch.db.tables import workspace as workspace_table
from hausbuch.elster import builder, process, render, runner
from hausbuch.rules.errors import RuleError
from hausbuch.rules.tax import registry
from hausbuch.rules.tax.elster import blockers, offices, send_state
from hausbuch.rules.tax.elster.send_state import Call, Confirmation
from hausbuch.schemas.api import InboxItem, InboxItemKind
from hausbuch.schemas.app_secrets import AppSecretName
from hausbuch.schemas.document import DocumentTyping
from hausbuch.schemas.elster import (
    IDENTITY_MODELS,
    AnyWaiverKey,
    ElsterBuild,
    ElsterBuildInputs,
    ElsterCertificateChanged,
    ElsterCertificateInfo,
    ElsterCertificateState,
    ElsterCheckInputs,
    ElsterConfirmation,
    ElsterConfirmed,
    ElsterFormYear,
    ElsterIdentityRecorded,
    ElsterIdentitySubject,
    ElsterLiveChanged,
    ElsterMapping,
    ElsterMessage,
    ElsterNotice,
    ElsterNoticesSeen,
    ElsterPreviewField,
    ElsterReturnView,
    ElsterSenderChanged,
    ElsterSendResult,
    ElsterStatus,
    ElsterTransmission,
    ElsterTransmitted,
    ElsterValidation,
    FilerIdentityRow,
    HolderKind,
    IdentitySubject,
    SupportedPersonIdentity,
)
from hausbuch.schemas.enums import DocumentSource, DocumentSubtype, DocumentType, ReturnInputKind
from hausbuch.schemas.events import EventType
from hausbuch.settings import Settings
from hausbuch.storage import BlobStore, blob_key

from .allocations import user_id
from .bank_credentials import NONCE_BYTES, _aad, derive_key
from .context import CommandContext
from .documents import ProofReadPendingError, _read_pending, type_document, upload_document
from .elster_build import KEY_VERSION as IDENTITY_KEY_VERSION
from .elster_build import build_inputs, current_identities, identity_aad, identity_key, person_a
from .elster_check import year_facts
from .errors import ConflictError, ElsterRefusedError, NotFoundError, RuleViolationError
from .events import append_event
from .owners import get_owner
from .return_inputs import chain_roots, list_return_inputs

logger = logging.getLogger("hausbuch.services.elster")

# The child process, swapped for elster.fake.FakeRunner in tests (process.run's signature).
RUN: Callable[..., process.RunResult] = process.run
AVAILABLE: Callable[[], bool] = process.available
INSTALLED: Callable[[], str | None] = process.installed_version
TIMEOUT_S = 180.0  # a send with print: seconds on the VM (§3a); a hung ERiC is killed
CALL_GRACE_S = 30.0  # after TIMEOUT_S: the kill and the child's exit
CHECK_TIMEOUT_S = 60.0

CERTIFICATE_INFO = b"hausbuch/elster-certificate/v1"
CERTIFICATE_KEY_VERSION = 1
MAX_CERTIFICATE_BYTES = 65_536 - 16  # the column's CHECK holds the ciphertext with its tag
NOTICES: tuple[ElsterNotice, ...] = ("data_protection", "os_data", "log_files")
UNKNOWN_VERSION = "0.0.0.0"  # a row's eric_version when neither ERiC nor its MANIFEST says
_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+")
_SENDS = ("test_send", "send")

# Error codes (stable; the screen words them, step 5).
UNAVAILABLE = "elster.unavailable"  # ERiC is not installed on this machine
MEMORY_DIR_MISSING = process.MEMORY_DIR_MISSING  # no /dev/shm for the certificate (§4)
CALL_IN_FLIGHT = "elster.call_in_flight"
PREVIEW_STALE = "elster.preview_stale"
NOTHING_TO_ANSWER = "elster.nothing_to_answer"
# A started row with no finished row may belong to a child process still running (the API
# process went away, its ERiC call did not): an answer waits until the call's time is over.
CALL_MAY_STILL_RUN = "elster.call_may_still_run"
CERTIFICATE_UNREADABLE = "elster.certificate_unreadable"
PIN_WRONG = "elster.pin_wrong"
PIN_LOCKED = "elster.pin_locked"
CERTIFICATE_INVALID = "elster.certificate_invalid"  # ERiC cannot open or read the file
CERTIFICATE_KIND = "elster.certificate_kind"  # not a holder kind the app knows
CERTIFICATE_EXPIRED = "elster.certificate_expired"
CERTIFICATE_TOO_LARGE = "elster.certificate_too_large"
HERSTELLER_ID_MISSING = "elster.hersteller_id_missing"
NOT_BUILT = "elster.not_built"  # the year forms no XML yet (the gaps say why)
# A test send is a test case (rules/tax/elster/offices.py): table 6-5 lists none for the
# owners' marital status and religions, so the app sends no test.
TEST_CASE_UNAVAILABLE = "elster.test_case_unavailable"
RENDER_FAILED = "elster.render_failed"
BAD_REQUEST = "elster.bad_request"
NEEDS_MEMBER = "elster.needs_member"  # an act that names the member (a confirmation, …)
IDENTITY_INVALID = "elster.identity_invalid"
NO_OWNER = "elster.no_owner"
NOT_FILED = "elster.not_filed"
SIGNED_COPY_UNSIGNED = "elster.signed_copy_unsigned"
SIGNED_COPY_OTHER_DOCUMENT = "elster.signed_copy_other_document"


# --- Secrets -------------------------------------------------------------------------------


def certificate_key(settings: Settings) -> bytes:
    return derive_key(settings.session_key, CERTIFICATE_INFO)


def certificate_aad(workspace_id: UUID, owner_id: UUID) -> bytes:
    return _aad("elster-certificate", str(workspace_id), str(owner_id), "sign")


def seal_certificate(
    settings: Settings, workspace_id: UUID, owner_id: UUID, data: bytes
) -> tuple[bytes, bytes]:
    nonce = os.urandom(NONCE_BYTES)
    sealed = AESGCM(certificate_key(settings)).encrypt(
        nonce, data, certificate_aad(workspace_id, owner_id)
    )
    return nonce, sealed


def _open_certificate_row(row: Any, settings: Settings) -> bytes | None:
    if row.key_version != CERTIFICATE_KEY_VERSION:
        return None
    try:
        return AESGCM(certificate_key(settings)).decrypt(
            bytes(row.nonce), bytes(row.ciphertext), certificate_aad(row.workspace_id, row.owner_id)
        )
    except (InvalidTag, ValueError):
        return None


_LONG_NUMBER = re.compile(r"(?<![0-9])[0-9]{9,}(?![0-9])")
_TAX_NUMBER_SLASHED = re.compile(r"(?<![0-9])[0-9]{2,3}/[0-9]{3,4}/[0-9]{4,5}(?![0-9])")
_IBAN = re.compile(r"\b[A-Z]{2}[0-9]{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b")


def redact(value: str, secrets: tuple[str, ...] = ()) -> str:
    """ERiC's or the server's text without what may identify the household: the Hersteller-ID
    and the given values, every run of nine or more digits (an identification or tax number),
    a tax number with slashes, an IBAN."""
    for secret in secrets:
        if secret:
            value = value.replace(secret, "…")
    value = _LONG_NUMBER.sub("…", value)
    value = _TAX_NUMBER_SLASHED.sub("…", value)
    return _IBAN.sub("…", value)


def mask(value: str) -> str:
    """The last three characters (§12)."""
    return "…" + value[-3:] if len(value) > 3 else "…"


_MASKED_FIELDS = frozenset({"idnr", "tax_number", "iban"})


# --- The lock ------------------------------------------------------------------------------


def _lock_key(workspace_id: UUID):
    return func.hashtextextended(f"elster:{workspace_id}", 0)


def try_lock(conn: Connection, workspace_id: UUID) -> bool:
    """The workspace's ELSTER lock for this transaction, without waiting."""
    return bool(
        conn.execute(select(func.pg_try_advisory_xact_lock(_lock_key(workspace_id)))).scalar()
    )


def in_flight(conn: Connection, workspace_id: UUID) -> bool:
    """Whether a session holds the workspace's ELSTER lock now (a call runs), read from
    pg_locks without taking it (a bigint key is classid = high, objid = low 32 bits)."""
    key = conn.execute(select(_lock_key(workspace_id))).scalar_one()
    unsigned = key & 0xFFFFFFFFFFFFFFFF
    return bool(
        conn.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory'"
                " AND classid = :hi AND objid = :lo AND objsubid = 1 AND granted)"
            ),
            {"hi": unsigned >> 32, "lo": unsigned & 0xFFFFFFFF},
        ).scalar()
    )


@contextmanager
def held(engine: Engine, workspace_id: UUID) -> Iterator[None]:
    """The workspace's ELSTER lock for the block, on a session of its own; refused, never
    waited for, while another call holds it."""
    with engine.connect() as conn, conn.begin() as tx:
        if not try_lock(conn, workspace_id):
            raise ElsterRefusedError(CALL_IN_FLIGHT)
        try:
            yield
        finally:
            tx.rollback()  # the lock ends with the transaction; nothing was written on it


@dataclass(frozen=True)
class Session:
    """What a multi-transaction call needs: the engine, the workspace and who acts."""

    engine: Engine
    workspace_id: UUID
    actor: Any
    correlation_id: UUID | None = None

    def run(self, command: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        with workspace_transaction(self.engine, self.workspace_id) as conn:
            ctx = CommandContext(
                conn=conn,
                workspace_id=self.workspace_id,
                actor=self.actor,
                correlation_id=self.correlation_id or uuid4(),
                now=datetime.now(UTC),
            )
            return command(ctx, *args, **kwargs)

    def read(self, query: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        with workspace_transaction(self.engine, self.workspace_id) as conn:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            return query(conn, *args, **kwargs)


def _member(ctx: CommandContext) -> UUID:
    member = user_id(ctx)
    if member is None:
        raise ElsterRefusedError(NEEDS_MEMBER)
    return member


# --- Status, notices, the switch, Person A -------------------------------------------------


def _version(value: object) -> str | None:
    found = _VERSION.search(value) if isinstance(value, str) else None
    return found.group(0) if found else None


def library_version() -> str | None:
    return _version(INSTALLED())


def library_beta(version: str | None) -> bool:
    """§3a: the 45.2 line is productive, 45.1 was a beta. An unknown release counts as a beta
    for a real send (the safe choice)."""
    if version is None:
        return True
    major, minor = (int(p) for p in version.split(".")[:2])
    return (major, minor) < (45, 2)


def _workspace(conn: Connection) -> Any:
    w = workspace_table.c
    return conn.execute(select(w.elster_live, w.elster_sender_owner_id)).one()


def seen_notices(conn: Connection, member: UUID | None) -> list[ElsterNotice]:
    """The notices this member confirmed having seen (D699: each member, before first use)."""
    if member is None:
        return []
    e = event_table.c
    rows = conn.execute(
        select(e.payload).where(
            e.type == EventType.WORKSPACE_ELSTER_NOTICES_SEEN.value,
            e.payload["seen_by"].astext == str(member),
        )
    ).scalars()
    seen = {n for payload in rows for n in payload.get("notices", [])}
    return [n for n in NOTICES if n in seen]


def certificates(conn: Connection, settings: Settings, today: date) -> list[ElsterCertificateState]:
    rows = conn.execute(select(certificate_table)).all()
    return [
        ElsterCertificateState(
            owner_id=r.owner_id,
            valid_until=r.valid_until,
            holder_kind=r.holder_kind,
            uploaded_at=r.uploaded_at,
            uploaded_by=r.uploaded_by,
            readable=_open_certificate_row(r, settings) is not None,
            expired=r.valid_until < today,
        )
        for r in rows
    ]


def _identity_subjects(
    conn: Connection,
) -> tuple[list[ElsterIdentitySubject], list[ElsterIdentitySubject]]:
    """Current children and supported persons keyed by their return_input chain root (matching
    `elster_build`), for Einstellungen › ELSTER and identity-gap navigation."""
    child_rows = list_return_inputs(conn, kind=ReturnInputKind.CHILD)
    child_roots = chain_roots(conn, ReturnInputKind.CHILD) if child_rows else {}
    children_by_root: dict[UUID, Any] = {}
    for r in child_rows:
        if r.withdrawn:
            continue
        root = child_roots.get(r.id, r.id)
        children_by_root[root] = r
    children = [
        ElsterIdentitySubject(
            subject_id=root,
            label=str(r.value.born_on),
            tax_year=r.tax_year,
        )
        for root, r in sorted(
            children_by_root.items(), key=lambda kv: (kv[1].recorded_at, str(kv[1].id))
        )
    ]

    person_rows = list_return_inputs(conn, kind=ReturnInputKind.SUPPORTED_PERSON)
    person_roots = chain_roots(conn, ReturnInputKind.SUPPORTED_PERSON) if person_rows else {}
    persons_by_root: dict[UUID, list[Any]] = {}
    for r in person_rows:
        if r.withdrawn:
            continue
        root = person_roots.get(r.id, r.id)
        persons_by_root.setdefault(root, []).append(r)
    person_entries = [
        (root, group, max(group, key=lambda r: (r.tax_year, r.recorded_at, str(r.id))))
        for root, group in persons_by_root.items()
    ]
    persons: list[ElsterIdentitySubject] = []
    for root, group, latest in sorted(
        person_entries, key=lambda item: (item[2].recorded_at, str(item[2].id))
    ):
        rel = latest.value.relationship or latest.value.country or ""
        contrib = {r.tax_year: len(r.value.contributions) for r in group if r.value.contributions}
        persons.append(
            ElsterIdentitySubject(
                subject_id=root,
                label=str(rel),
                tax_year=latest.tax_year,
                contributions_by_year=contrib,
            )
        )
    return children, persons


def status(
    conn: Connection, settings: Settings, *, member: UUID | None, today: date
) -> ElsterStatus:
    version = library_version()
    ws = _workspace(conn)
    years = []
    for year in registry.elster_years():
        years.append(ElsterFormYear(tax_year=year, status=registry.elster_mapping(year).status))
    children, supported_persons = _identity_subjects(conn)
    return ElsterStatus(
        available=AVAILABLE(),
        eric_version=version,
        library_beta=library_beta(version),
        form_years=years,
        certificates=certificates(conn, settings, today),
        sender_owner_id=ws.elster_sender_owner_id,
        person_a=person_a(conn),
        notices_seen=seen_notices(conn, member),
        notices=list(NOTICES),
        live=ws.elster_live,
        test_send_offered=not ws.elster_live,
        call_in_flight=in_flight(conn, _workspace_id(conn)),
        children=children,
        supported_persons=supported_persons,
    )


def _workspace_id(conn: Connection) -> UUID:
    return conn.execute(select(workspace_table.c.id)).scalar_one()


def notices_seen(ctx: CommandContext, notices: list[ElsterNotice]) -> list[ElsterNotice]:
    member = _member(ctx)
    append_event(
        ctx,
        EventType.WORKSPACE_ELSTER_NOTICES_SEEN,
        ctx.workspace_id,
        ElsterNoticesSeen(notices=sorted(set(notices)), seen_by=member),
    )
    return seen_notices(ctx.conn, member)


def set_live(ctx: CommandContext, enabled: bool) -> bool:
    """„Echte Abgabe erlauben“ (D689)."""
    _member(ctx)
    current = _workspace(ctx.conn).elster_live
    if current != enabled:
        ctx.conn.execute(update(workspace_table).values(elster_live=enabled))
        append_event(
            ctx,
            EventType.WORKSPACE_ELSTER_LIVE_CHANGED,
            ctx.workspace_id,
            ElsterLiveChanged(enabled=enabled),
        )
    return enabled


def set_sender(ctx: CommandContext, owner_id: UUID | None) -> UUID | None:
    """Person A, the owner who sends (Q-O433 (a)); None: back to the default. Changing it
    moves A and B in the return, so the drafts' waivers keyed by A or B name the other
    person afterwards and the preview's hash changes."""
    _member(ctx)
    if owner_id is not None and get_owner(ctx.conn, owner_id) is None:
        raise NotFoundError("owner", owner_id)
    if _workspace(ctx.conn).elster_sender_owner_id != owner_id:
        ctx.conn.execute(update(workspace_table).values(elster_sender_owner_id=owner_id))
        append_event(
            ctx,
            EventType.WORKSPACE_ELSTER_SENDER_CHANGED,
            ctx.workspace_id,
            ElsterSenderChanged(owner_id=owner_id),
        )
    return person_a(ctx.conn)


# --- The certificate -----------------------------------------------------------------------


@dataclass(frozen=True)
class CheckedCertificate:
    valid_until: date
    holder_kind: HolderKind


def _holder_kind(props: dict) -> HolderKind:
    if props.get("registrant") == "Organisation":
        return "organisation"
    kind = props.get("id_kind")
    if kind == "Identifikationsnummer":
        return "personal_idnr"
    if kind == "Steuernummer":
        return "personal_tax_number"
    raise RuleError(CERTIFICATE_KIND)


def check_certificate(data: bytes, pin: str, *, today: date) -> CheckedCertificate:
    """ERiC's own check of the file with the typed PIN (one `cert_check`, no transmission);
    its holder kind and expiry. The PIN is used here only and never returned or kept."""
    if not data:
        raise RuleError(CERTIFICATE_INVALID)
    if len(data) > MAX_CERTIFICATE_BYTES:
        raise RuleError(CERTIFICATE_TOO_LARGE)
    if not AVAILABLE():
        raise ElsterRefusedError(UNAVAILABLE)
    request = {
        "kind": "cert_check",
        "certificate": {"pfx_b64": base64.b64encode(data).decode("ascii")},
        "pin": pin,
    }
    result = RUN(request, timeout_s=CHECK_TIMEOUT_S)
    answer = result.answer or {}
    if not answer.get("ok"):
        code = answer.get("code")
        if code == runner.ERIC_CRYPT_E_PIN_WRONG:
            raise RuleError(PIN_WRONG)
        if code == runner.ERIC_CRYPT_E_PIN_LOCKED:
            raise RuleError(PIN_LOCKED)
        if result.error == process.UNAVAILABLE:
            raise ElsterRefusedError(UNAVAILABLE)
        if process.MEMORY_DIR_MISSING in (result.error, answer.get("error")):
            raise ElsterRefusedError(MEMORY_DIR_MISSING)
        raise RuleError(CERTIFICATE_INVALID)
    props = answer.get("certificate") or {}
    try:
        valid_until = date.fromisoformat(str(props.get("valid_until")))
    except ValueError:
        raise RuleError(CERTIFICATE_INVALID) from None
    if valid_until < today:
        raise RuleError(CERTIFICATE_EXPIRED)
    return CheckedCertificate(valid_until=valid_until, holder_kind=_holder_kind(props))


def store_certificate(
    ctx: CommandContext,
    owner_id: UUID,
    data: bytes,
    checked: CheckedCertificate,
    *,
    settings: Settings,
) -> ElsterCertificateInfo:
    """The checked file, encrypted, as the owner's certificate (replacing an earlier one)."""
    if get_owner(ctx.conn, owner_id) is None:
        raise NotFoundError("owner", owner_id)
    nonce, sealed = seal_certificate(settings, ctx.workspace_id, owner_id, data)
    c = certificate_table.c
    values = {
        "nonce": nonce,
        "ciphertext": sealed,
        "key_version": CERTIFICATE_KEY_VERSION,
        "valid_until": checked.valid_until,
        "holder_kind": checked.holder_kind,
        "uploaded_at": ctx.now,
        "uploaded_by": user_id(ctx),
    }
    row = ctx.conn.execute(
        pg_insert(certificate_table)
        .values(id=uuid4(), workspace_id=ctx.workspace_id, owner_id=owner_id, **values)
        .on_conflict_do_update(index_elements=[c.workspace_id, c.owner_id], set_=values)
        .returning(c.id, c.owner_id, c.valid_until, c.holder_kind, c.uploaded_at, c.uploaded_by)
    ).one()
    append_event(
        ctx,
        EventType.ELSTER_CERTIFICATE_STORED,
        row.id,
        ElsterCertificateChanged(
            owner_id=owner_id, valid_until=row.valid_until, holder_kind=row.holder_kind
        ),
    )
    return ElsterCertificateInfo.model_validate(
        {k: v for k, v in row._mapping.items() if k != "id"}
    )


def delete_certificate(ctx: CommandContext, owner_id: UUID) -> None:
    c = certificate_table.c
    row_id = ctx.conn.execute(
        certificate_table.delete().where(c.owner_id == owner_id).returning(c.id)
    ).scalar_one_or_none()
    if row_id is None:
        raise NotFoundError("elster_certificate", owner_id)
    append_event(
        ctx,
        EventType.ELSTER_CERTIFICATE_REMOVED,
        row_id,
        ElsterCertificateChanged(owner_id=owner_id),
    )


def open_certificate(conn: Connection, settings: Settings, owner_id: UUID) -> bytes | None:
    """The owner's certificate file, in process only (None: none stored, or it no longer
    opens)."""
    row = conn.execute(
        select(certificate_table).where(certificate_table.c.owner_id == owner_id)
    ).one_or_none()
    return None if row is None else _open_certificate_row(row, settings)


# --- Identity (D692) -----------------------------------------------------------------------


def _subject_id(row: Any) -> UUID | None:
    return row.owner_id if row.subject == "owner" else row.child_input_id


def identities(
    conn: Connection, settings: Settings, subject: IdentitySubject
) -> list[FilerIdentityRow]:
    """The subject's current rows, masked: an identification number, a tax number or an IBAN
    to its last three characters (§12); a row that does not open shows no values."""
    rows = conn.execute(select(identity_table).where(identity_table.c.subject == subject)).all()
    superseded = {r.supersedes_id for r in rows if r.supersedes_id is not None}
    opened = current_identities(conn, settings)
    out = []
    for r in rows:
        if r.id in superseded:
            continue
        found = opened.get((r.subject, _subject_id(r)))
        values = found[1].model_dump(exclude_none=True, mode="json") if found else {}
        masked = {
            k: (mask(str(v)) if k in _MASKED_FIELDS else str(v))
            for k, v in values.items()
            if k != "contributors"
        }
        contributors = (
            dict(found[1].contributors)
            if found and isinstance(found[1], SupportedPersonIdentity)
            else {}
        )
        out.append(
            FilerIdentityRow(
                id=r.id,
                subject=r.subject,
                owner_id=r.owner_id,
                child_input_id=r.child_input_id,
                source=r.source,
                document_id=r.document_id,
                masked=masked,
                contributors=contributors,
                recorded_at=r.recorded_at,
                recorded_by=r.recorded_by,
            )
        )
    return sorted(out, key=lambda r: (str(r.owner_id or r.child_input_id or ""), r.recorded_at))


def put_identity(
    ctx: CommandContext,
    subject: IdentitySubject,
    subject_id: UUID | None,
    values: dict[str, str | None],
    *,
    settings: Settings,
    source: Literal["typed", "elster_stammdaten"] = "typed",
    document_id: UUID | None = None,
    contributors: dict[int, list[str]] | None = None,
) -> FilerIdentityRow:
    """The subject's values, written whole as a new row superseding the current one. A
    refusal names the fields only, never a value. `source` elster_stammdaten (step 4, §11):
    master data fetched from ELSTER and confirmed, naming their original (`document_id`).
    For `child` and `supported_person`, `subject_id` is resolved to its return_input chain
    root; for `supported_person`, `contributors` is merged per tax year so editing one year
    never drops another year's stored names (D707)."""
    if (source == "elster_stammdaten") != (document_id is not None):
        raise RuleViolationError([IDENTITY_INVALID], "fetched master data name their original")
    if contributors is not None and subject != "supported_person":
        raise RuleViolationError([IDENTITY_INVALID], "contributors apply only to supported_person")
    if subject == "household":
        if subject_id is not None:
            raise RuleViolationError([IDENTITY_INVALID], "the household names no subject")
    elif subject_id is None:
        raise RuleViolationError([IDENTITY_INVALID], f"a {subject} names its row")
    elif subject == "owner":
        if get_owner(ctx.conn, subject_id) is None:
            raise NotFoundError("owner", subject_id)
    else:
        ri = ctx.conn.execute(
            select(return_input_table.c.id, return_input_table.c.kind).where(
                return_input_table.c.id == subject_id
            )
        ).one_or_none()
        if ri is None:
            raise NotFoundError("return_input", subject_id)
        if ri.kind != subject:
            raise RuleViolationError(
                [IDENTITY_INVALID], f"return_input is {ri.kind}, not {subject}"
            )
        roots = chain_roots(ctx.conn, ReturnInputKind(subject))
        subject_id = roots.get(subject_id, subject_id)

    payload: dict[str, Any] = {k: v for k, v in values.items() if v not in (None, "")}
    if subject == "supported_person":
        existing_row = current_identities(ctx.conn, settings).get(("supported_person", subject_id))
        merged: dict[int, list[str]] = (
            dict(existing_row[1].contributors)
            if existing_row and isinstance(existing_row[1], SupportedPersonIdentity)
            else {}
        )
        if contributors is not None:
            for yr, names in contributors.items():
                cleaned = [n.strip() for n in names if n.strip()]
                if cleaned:
                    merged[yr] = cleaned
                else:
                    merged.pop(yr, None)
        payload["contributors"] = merged

    model = IDENTITY_MODELS[subject]
    try:
        identity = model.model_validate(payload)
    except ValidationError as err:
        fields = sorted({".".join(str(p) for p in e["loc"]) for e in err.errors()})
        raise RuleViolationError([IDENTITY_INVALID], f"invalid: {', '.join(fields)}") from None
    i = identity_table.c
    column = i.owner_id if subject == "owner" else i.child_input_id
    rows = ctx.conn.execute(
        select(i.id, i.supersedes_id).where(
            i.subject == subject, column == subject_id if subject_id else column.is_(None)
        )
    ).all()
    superseded = {r.supersedes_id for r in rows}
    current = [r.id for r in rows if r.id not in superseded]
    plaintext = identity.model_dump_json(exclude_none=True)
    nonce = os.urandom(NONCE_BYTES)
    sealed = AESGCM(identity_key(settings)).encrypt(
        nonce, plaintext.encode(), identity_aad(ctx.workspace_id, subject, subject_id)
    )
    row_id = uuid4()
    supersedes = current[0] if current else None
    ctx.conn.execute(
        identity_table.insert().values(
            id=row_id,
            workspace_id=ctx.workspace_id,
            subject=subject,
            owner_id=subject_id if subject == "owner" else None,
            child_input_id=subject_id if subject in ("child", "supported_person") else None,
            nonce=nonce,
            ciphertext=sealed,
            key_version=IDENTITY_KEY_VERSION,
            source=source,
            document_id=document_id,
            supersedes_id=supersedes,
            recorded_at=ctx.now,
            recorded_by=user_id(ctx),
        )
    )
    append_event(
        ctx,
        EventType.ELSTER_IDENTITY_RECORDED,
        row_id,
        ElsterIdentityRecorded(
            subject=subject, subject_id=subject_id, source=source, supersedes_id=supersedes
        ),
    )
    return next(r for r in identities(ctx.conn, settings, subject) if r.id == row_id)


# --- The year: the return as built, the log, the check -------------------------------------


@dataclass
class Year:
    """The year's return as the builder makes it now, and the facts the check reads."""

    inputs: ElsterBuildInputs
    built: ElsterBuild
    mapping: ElsterMapping
    xml: str | None  # the canonical XML (no test mark); None: the year forms none yet
    facts: dict

    @property
    def xml_sha256(self) -> str | None:
        return None if self.xml is None else hashlib.sha256(self.xml.encode()).hexdigest()

    @property
    def test_case(self) -> tuple[str, str] | None:
        """(test office, test tax number) a test send uses; None: no test send (offices.py)."""
        owners = sorted(self.inputs.owners, key=lambda o: o.person)
        return offices.elster_test_case(tuple(o.identity.religion for o in owners))

    def xml_for(self, test: bool) -> str:
        """The XML a call transmits: the canonical one; for a test a test case (review of
        15 Dec 2026, handbook §6.5.4/§6.5.5): the same return with the test mark, sent to
        Bavaria's test office 9198 under table 6-5's test tax number (state BY, whatever the
        household's own). The identification numbers stay."""
        if self.built.values is None or self.xml is None:
            raise ElsterRefusedError(NOT_BUILT)
        if not test:
            return self.xml
        hh = self.inputs.household
        case = self.test_case
        if case is None:
            raise ElsterRefusedError(TEST_CASE_UNAVAILABLE)
        office, number = case
        identity = hh.identity.model_copy(update={"tax_office": office, "tax_number": number})
        household = hh.model_copy(update={"identity": identity, "state": offices.state_of(office)})
        inputs = self.inputs.model_copy(update={"test": True, "household": household})
        built = builder.build(inputs, self.mapping)
        if built.values is None:
            raise ElsterRefusedError(NOT_BUILT)
        return render.render(built.values, self.mapping)

    def secrets(self) -> tuple[str, ...]:
        found = [self.inputs.hersteller_id]
        found += [o.identity.idnr or "" for o in self.inputs.owners]
        found.append(self.inputs.household.identity.tax_number or "")
        found.append(self.inputs.household.identity.iban or "")
        return tuple(s for s in found if s)


def _hersteller_id(conn: Connection, settings: Settings) -> str:
    from .app_secrets import resolve

    value = resolve(conn, settings, AppSecretName.ELSTER_HERSTELLER_ID)
    if value is None:
        raise ElsterRefusedError(HERSTELLER_ID_MISSING)
    return value.get_secret_value()


def read_year(conn: Connection, settings: Settings, tax_year: int, *, today: date) -> Year:
    """The year's return built from the workspace (services.elster_build, the builder, the
    renderer) and the check's facts (services.elster_check). Tests swap this seam."""
    inputs = build_inputs(
        conn,
        settings,
        tax_year,
        today=today,
        hersteller_id=_hersteller_id(conn, settings),
        test=False,
    )
    mapping = registry.elster_mapping(tax_year)
    built = builder.build(inputs, mapping)
    xml = None
    if built.values is not None:
        try:
            xml = render.render(built.values, mapping)
        except Exception:  # noqa: BLE001 - its text may quote a value: the code only
            raise RuleError(RENDER_FAILED) from None
    return Year(inputs, built, mapping, xml, year_facts(conn, tax_year, inputs, built))


READ_YEAR: Callable[..., Year] = read_year


def _calls(conn: Connection, tax_year: int, purposes=_SENDS) -> list[Any]:
    t = transmission_table.c
    return conn.execute(
        select(transmission_table)
        .where(t.tax_year == tax_year, t.purpose.in_(purposes))
        .order_by(t.recorded_at, t.id)
    ).all()


def _confirmations(conn: Connection, tax_year: int) -> list[Any]:
    c = confirmation_table.c
    return conn.execute(
        select(confirmation_table).where(c.tax_year == tax_year).order_by(c.recorded_at, c.id)
    ).all()


def _as_calls(rows: list[Any]) -> list[Call]:
    return [
        Call(
            id=r.id,
            purpose=r.purpose,
            phase=r.phase,
            test_mark=r.test_mark,
            at=r.recorded_at,
            xml_sha256=r.xml_sha256,
            follows_id=r.follows_id,
            outcome=r.outcome,
        )
        for r in rows
    ]


def _as_confirmations(rows: list[Any]) -> list[Confirmation]:
    return [Confirmation(r.role, r.recorded_at, r.xml_sha256, r.waiver_key) for r in rows]


def _certificate_valid(conn: Connection, sender: UUID | None, today: date) -> bool:
    if sender is None:
        return False
    found = conn.execute(
        select(certificate_table.c.valid_until).where(certificate_table.c.owner_id == sender)
    ).scalar_one_or_none()
    return found is not None and found >= today


@dataclass
class State:
    log: send_state.SendLog
    calls: list[Any]
    confirmations: list[Any]
    sender: UUID | None
    live: bool

    def issues(self, conn: Connection, year: Year, *, test: bool, today: date, member: UUID | None):
        inputs = ElsterCheckInputs.model_validate(
            {
                **year.facts,
                "today": today,
                "purpose": "test_send" if test else "send",
                "waivers": list(self.log.waivers),
                "live": self.live,
                "library_beta": library_beta(library_version()),
                "certificate_valid": _certificate_valid(conn, self.sender, today),
                "notices_seen": set(seen_notices(conn, member)) >= set(NOTICES),
                "other_owner_confirmed": self.log.other_owner_confirmed,
                "already_sent": self.log.filed,
                "outcome_unknown": bool(self.log.unknown),
            }
        )
        return blockers.check(inputs, registry.rule_set(year.inputs.tax_year))


def read_state(conn: Connection, tax_year: int, xml_sha256: str | None) -> State:
    calls = _calls(conn, tax_year)
    confirmations = _confirmations(conn, tax_year)
    return State(
        log=send_state.read_log(_as_calls(calls), _as_confirmations(confirmations), xml_sha256),
        calls=calls,
        confirmations=confirmations,
        sender=person_a(conn),
        live=_workspace(conn).elster_live,
    )


def _transmission(row: Any) -> ElsterTransmission:
    return ElsterTransmission.model_validate(
        {k: v for k, v in row._mapping.items() if k in ElsterTransmission.model_fields}
    )


def _fields(year: Year) -> list[ElsterPreviewField]:
    values = year.built.values
    if values is None:
        return []
    out = []
    for v in values.values:
        try:
            field = year.mapping.find(v.key, v.part, v.row_field, v.person)
        except KeyError:  # a header value (the tax office, the tax class): not a form field
            continue
        value = v.value
        if isinstance(value, str) and (field.type in _MASKED_FIELDS or v.key.endswith(".iban")):
            value = mask(value)
        out.append(
            ElsterPreviewField(
                form=field.form,
                line=field.line,
                feldkennung=field.feldkennung,
                key=v.key,
                part=v.part,
                row_field=v.row_field,
                person=v.person,
                instance=v.instance,
                row=v.row,
                value=value,
                edaten=bool(getattr(field, "edaten", False)),
                send_edaten=v.send_edaten,
                sources=v.sources,
            )
        )
    return out


def _validation(conn: Connection, tax_year: int, xml_sha256: str | None) -> ElsterValidation | None:
    if xml_sha256 is None:
        return None
    t = transmission_table.c
    row = conn.execute(
        select(transmission_table)
        .where(
            t.tax_year == tax_year,
            t.purpose == "validate",
            t.phase == "finished",
            t.xml_sha256 == xml_sha256,
        )
        .order_by(t.recorded_at.desc(), t.id.desc())
        .limit(1)
    ).one_or_none()
    if row is None:
        return None
    return ElsterValidation(
        transmission_id=row.id,
        outcome=row.outcome,
        eric_code=row.eric_code,
        messages=row.messages,
        preview_pdf=row.preview_file_sha256 is not None,
        recorded_at=row.recorded_at,
    )


LOCAL_TIME_ZONE = ZoneInfo("Europe/Berlin")

# The to-do of an unknown outcome (review of 15 Dec 2026): Mein ELSTER lists only what was
# filed through Mein ELSTER itself, never a return sent by other software, so the person asks
# the tax office. Finanzamtsdaten.ods has no phone numbers, so the text names none.
UNKNOWN_TODO = i18n.Texts(
    "elster_unknown",
    {
        "ask_office": (
            "Es ist unklar, ob die Erklärung angekommen ist. Bitte beim Finanzamt {office}"
            " nachfragen, ob am {date} eine Einkommensteuererklärung {year} elektronisch"
            " eingegangen ist.",
            "It is unclear whether the return arrived. Please ask the tax office {office}"
            " whether an income tax return for {year} arrived electronically on {date}.",
        ),
    },
)


def unknown_todo(year: Year, row: Any) -> str:
    """The unknown outcome's to-do for the call `row` (its started or finished row), in the
    request's language: the household's tax office by name (its number when the list lacks
    it), the day the call began, the tax year."""
    office = year.inputs.household.identity.tax_office
    name = offices.office_name(office) or office or "?"
    began = row.recorded_at.astimezone(LOCAL_TIME_ZONE).date()
    return UNKNOWN_TODO("ask_office", office=name, date=i18n.day(began), year=year.inputs.tax_year)


def return_view(
    conn: Connection,
    settings: Settings,
    tax_year: int,
    *,
    today: date,
    member: UUID | None,
    year: Year | None = None,
) -> ElsterReturnView:
    """GET /tax/{year}/elster/return: one read of the year (one build, one log read; a
    caller that built the year already passes it)."""
    if year is None:
        year = READ_YEAR(conn, settings, tax_year, today=today)
    sha = year.xml_sha256
    state = read_state(conn, tax_year, sha)
    real = state.issues(conn, year, test=False, today=today, member=member)
    test = state.issues(conn, year, test=True, today=today, member=member)
    since = send_state.boundary(_as_calls(state.calls))
    confirmations = [
        ElsterConfirmation.model_validate(
            {k: v for k, v in r._mapping.items() if k in ElsterConfirmation.model_fields}
        )
        for r in state.confirmations
        if r.role == "waiver" or since is None or r.recorded_at > since
    ]
    by_id = {r.id: r for r in state.calls}
    filed = next(
        (
            r
            for r in state.calls
            if r.purpose == "send" and r.phase in ("finished", "answered") and r.outcome == "ok"
        ),
        None,
    )
    signed_copy_document_id = (
        next(
            (
                r.document_id
                for r in reversed(state.confirmations)
                if r.role == "signed_copy"
                and r.xml_sha256 == filed.xml_sha256
                and r.document_id is not None
            ),
            None,
        )
        if filed is not None
        else None
    )
    unknown = state.log.unknown[-1] if state.log.unknown else None
    child_roots = chain_roots(conn, ReturnInputKind.CHILD) if year.inputs.children else {}
    child_ids = [child_roots.get(c.child_input_id, c.child_input_id) for c in year.inputs.children]
    supported_person_ids = [p.person_input_id for p in year.inputs.supported_persons]
    return ElsterReturnView(
        tax_year=tax_year,
        status=state.log.status,
        xml_sha256=sha,
        person_a=state.sender,
        fields=_fields(year),
        blockers=[i for i in real if i.severity == "blocker"],
        warnings=[i for i in real if i.severity == "warning"],
        test_blockers=[i for i in test if i.severity == "blocker"],
        confirmations=confirmations,
        sender_confirmed=state.log.sender_confirmed,
        other_owner_confirmed=state.log.other_owner_confirmed,
        validation=_validation(conn, tax_year, sha),
        filed=_transmission(filed) if filed is not None else None,
        unknown=_transmission(by_id[unknown.id]) if unknown is not None else None,
        unknown_todo=unknown_todo(year, by_id[unknown.id]) if unknown is not None else None,
        call_in_flight=in_flight(conn, _workspace_id(conn)),
        # never offered when it would be refused: no test case for the household (offices.py)
        test_send_offered=not state.live and year.test_case is not None,
        child_ids=child_ids,
        supported_person_ids=supported_person_ids,
        signed_copy_document_id=signed_copy_document_id,
    )


def transmissions(conn: Connection, tax_year: int) -> list[ElsterTransmission]:
    t = transmission_table.c
    rows = conn.execute(
        select(transmission_table).where(t.tax_year == tax_year).order_by(t.recorded_at, t.id)
    ).all()
    return [_transmission(r) for r in rows]


# --- Writing a call's rows ----------------------------------------------------------------


def _messages(answer: dict, secrets: tuple[str, ...]) -> list[dict]:
    out = []
    for m in answer.get("messages") or []:
        field = m.get("field")
        rule = str(m.get("id") or "")
        body = redact(str(m.get("text") or ""), secrets)[:2000] or "—"
        message = ElsterMessage(
            kind="hint" if m.get("kind") == "hint" else "error",
            field_id=field if isinstance(field, str) and _field_id(field) else None,
            rule_code=rule if re.fullmatch(r"[0-9]{6,12}", rule) else None,
            text=body,
        )
        out.append(message.model_dump(mode="json", exclude_none=True))
    return out


def _field_id(value: str) -> bool:
    from hausbuch.schemas.elster import FIELD_ID

    return FIELD_ID.fullmatch(value) is not None


def _store_blob(ctx: CommandContext, store: BlobStore, data: bytes, media_type: str) -> bytes:
    """A file kept as a blob only (the preview PDF, §10 (1)): blob first, then its row."""
    digest = hashlib.sha256(data)
    key = blob_key(ctx.workspace_id, digest.hexdigest())
    store.put(key, data, media_type)
    ctx.conn.execute(
        pg_insert(file_table)
        .values(
            workspace_id=ctx.workspace_id,
            sha256=digest.digest(),
            size_bytes=len(data),
            media_type=media_type,
            storage_key=key,
            created_at=ctx.now,
        )
        .on_conflict_do_nothing(index_elements=["workspace_id", "sha256"])
    )
    return digest.digest()


def _store_original(
    ctx: CommandContext,
    store: BlobStore,
    data: bytes,
    *,
    media_type: str,
    filename: str,
    title: str,
    tax_year: int,
) -> UUID:
    """An original of a send (the XML as sent, ELSTER's answer, the PDF) as an immutable
    document typed Steuererklärung (tax_return_copy, principle 6)."""
    doc = upload_document(
        ctx,
        store,
        data,
        media_type=media_type,
        source=DocumentSource.UPLOAD,
        original_filename=filename,
    )
    type_document(
        ctx,
        doc.id,
        DocumentTyping(
            type=DocumentType.OTHER,
            subtype=DocumentSubtype.TAX_RETURN_COPY,
            title=title,
            document_date=ctx.now.date(),
            tax_year=tax_year,
        ),
    )
    return doc.id


def _insert_call(ctx: CommandContext, **values: Any) -> Any:
    return ctx.conn.execute(
        transmission_table.insert()
        .values(id=uuid4(), workspace_id=ctx.workspace_id, recorded_at=ctx.now, **values)
        .returning(transmission_table)
    ).one()


def _eric_version(answer: dict) -> str:
    return _version(answer.get("eric_version")) or library_version() or UNKNOWN_VERSION


# --- Prüfen (§10 (1)) ----------------------------------------------------------------------


def validate(
    session: Session, settings: Settings, store: BlobStore, tax_year: int, *, today: date
) -> ElsterReturnView:
    """Build the XML, run ERiC's validation with its preview PDF (no certificate), keep the
    PDF, log the call (validate: started and finished, written together after the local run:
    nothing leaves the machine). Refused while another call runs."""
    with held(session.engine, session.workspace_id):
        year = session.read(READ_YEAR, settings, tax_year, today=today)
        if year.xml is None:
            raise ElsterRefusedError(NOT_BUILT, [i.code for i in year.built.issues] or None)
        if not AVAILABLE():
            raise ElsterRefusedError(UNAVAILABLE)
        request = {
            "kind": "validate",
            "data_type_version": year.mapping.datenart_version,
            "xml": year.xml,
            "print": True,
        }
        result = RUN(request, timeout_s=TIMEOUT_S)
        answer = result.answer or {}
        outcome, code = send_state.outcome_of("validate", answer)  # unknown: ERiC never answered
        pdf = next(iter(result.pdfs.values()), None)

        def write(ctx: CommandContext) -> None:
            version = _eric_version(answer)
            started = _insert_call(
                ctx,
                tax_year=tax_year,
                purpose="validate",
                phase="started",
                xml_sha256=year.xml_sha256,
                eric_version=version,
                test_mark=False,
                recorded_by=user_id(ctx),
            )
            preview = _store_blob(ctx, store, pdf, "application/pdf") if pdf else None
            finished = _insert_call(
                ctx,
                tax_year=tax_year,
                purpose="validate",
                phase="finished",
                follows_id=started.id,
                follows_link="started",
                xml_sha256=year.xml_sha256,
                outcome=outcome,
                eric_code=code,
                messages=_messages(answer, year.secrets()),
                eric_version=version,
                test_mark=False,
                preview_file_sha256=preview,
                recorded_by=user_id(ctx),
            )
            append_event(
                ctx,
                EventType.ELSTER_VALIDATED,
                finished.id,
                ElsterTransmitted(
                    tax_year=tax_year,
                    purpose="validate",
                    outcome=finished.outcome,
                    xml_sha256=year.xml_sha256,
                    eric_code=finished.eric_code,
                    test_mark=False,
                ),
            )

        session.run(write)
    return session.read(
        return_view, settings, tax_year, today=today, member=_session_member(session), year=year
    )


def _session_member(session: Session) -> UUID | None:
    actor_id = getattr(session.actor, "actor_id", "")
    try:
        return UUID(actor_id.removeprefix("user:")) if actor_id.startswith("user:") else None
    except ValueError:
        return None


def preview_pdf(conn: Connection, store: BlobStore, tax_year: int, xml_sha256: str) -> bytes:
    """ERiC's preview PDF of the newest validation of the XML `xml_sha256` names (§10 (2):
    the return view's hash; no build here)."""
    t = transmission_table.c
    sha = conn.execute(
        select(t.preview_file_sha256)
        .where(
            t.tax_year == tax_year,
            t.purpose == "validate",
            t.phase == "finished",
            t.xml_sha256 == xml_sha256,
            t.preview_file_sha256.is_not(None),
        )
        .order_by(t.recorded_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    if sha is None:
        raise NotFoundError("elster_preview", UUID(int=tax_year))
    key = conn.execute(
        select(file_table.c.storage_key).where(file_table.c.sha256 == sha)
    ).scalar_one()
    data = store.get(key)
    if hashlib.sha256(data).digest() != bytes(sha):
        raise ConflictError("the preview does not match its SHA-256")
    return data


# --- Confirmations and waivers (§10 (3), D694, D700) ---------------------------------------


def confirm(
    ctx: CommandContext,
    tax_year: int,
    xml_sha256: str,
    role: Literal["sender", "other_owner"],
    note: str | None = None,
    *,
    settings: Settings,
    today: date,
) -> ElsterReturnView:
    """A member confirms the previewed XML: as the sender, or for the other owner (Q-O416 (a):
    she confirms herself, or the sender ticks that she reviewed it). Only the current XML,
    and only one ERiC has validated."""
    member = _member(ctx)
    year = READ_YEAR(ctx.conn, settings, tax_year, today=today)
    if year.xml_sha256 is None or xml_sha256 != year.xml_sha256:
        raise ElsterRefusedError(PREVIEW_STALE)
    validation = _validation(ctx.conn, tax_year, xml_sha256)
    if validation is None or validation.outcome != "ok":
        raise ElsterRefusedError(PREVIEW_STALE)
    row = ctx.conn.execute(
        confirmation_table.insert()
        .values(
            id=uuid4(),
            workspace_id=ctx.workspace_id,
            tax_year=tax_year,
            xml_sha256=xml_sha256,
            role=role,
            note=note,
            recorded_at=ctx.now,
            recorded_by=member,
        )
        .returning(confirmation_table.c.id)
    ).scalar_one()
    append_event(
        ctx,
        EventType.ELSTER_CONFIRMED,
        row,
        ElsterConfirmed(tax_year=tax_year, role=role, xml_sha256=xml_sha256),
    )
    return return_view(ctx.conn, settings, tax_year, today=today, member=member, year=year)


_WAIVER = TypeAdapter(AnyWaiverKey)


def waive(
    ctx: CommandContext, tax_year: int, key: str, *, settings: Settings, today: date
) -> ElsterReturnView:
    """„Dieses Jahr ohne diese Kosten abgeben“ (D700): the claim given up for the year, once."""
    member = _member(ctx)
    key = _WAIVER.validate_python(key)
    c = confirmation_table.c
    exists = ctx.conn.execute(
        select(c.id).where(c.tax_year == tax_year, c.role == "waiver", c.waiver_key == key)
    ).first()
    if exists is None:
        row = ctx.conn.execute(
            confirmation_table.insert()
            .values(
                id=uuid4(),
                workspace_id=ctx.workspace_id,
                tax_year=tax_year,
                role="waiver",
                waiver_key=key,
                recorded_at=ctx.now,
                recorded_by=member,
            )
            .returning(c.id)
        ).scalar_one()
        append_event(
            ctx,
            EventType.ELSTER_WAIVED,
            row,
            ElsterConfirmed(tax_year=tax_year, role="waiver", waiver_key=key),
        )
    return return_view(ctx.conn, settings, tax_year, today=today, member=member)


_SIGNED_COPY_EXT = {
    "application/pdf": ".pdf",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}


def upload_signed_copy(
    ctx: CommandContext,
    store: BlobStore,
    tax_year: int,
    *,
    data: bytes,
    media_type: str,
    filename: str | None,
    settings: Settings,
    today: date,
) -> ElsterReturnView:
    """§10 (3), Q-O416, frame 43: upload the signed Freizeichnungsdokument scan for a filed
    return, closing the post-send to-do. Stored as an immutable original (`tax_return_copy`)
    and linked append-only via `elster_confirmation` (role `signed_copy`)."""
    member = _member(ctx)
    calls = _calls(ctx.conn, tax_year)
    filed = next(
        (
            r
            for r in calls
            if r.purpose == "send" and r.phase in ("finished", "answered") and r.outcome == "ok"
        ),
        None,
    )
    if filed is None or not filed.xml_sha256:
        raise ElsterRefusedError(NOT_FILED)
    if data:
        digest = hashlib.sha256(data).digest()
        existing = ctx.conn.execute(
            select(
                document_table.c.id,
                document_table.c.type,
                document_table.c.subtype,
                document_table.c.tax_year,
            ).where(document_table.c.file_sha256 == digest)
        ).first()
        if existing is not None:
            t = transmission_table.c
            is_unsigned_elster = bool(
                ctx.conn.scalar(
                    select(
                        exists().where(
                            or_(
                                t.xml_document_id == existing.id,
                                t.receipt_document_id == existing.id,
                                t.answer_document_id == existing.id,
                            )
                        )
                    )
                )
            )
            if is_unsigned_elster:
                raise ElsterRefusedError(SIGNED_COPY_UNSIGNED)
            c = confirmation_table.c
            used_other_year = bool(
                ctx.conn.scalar(
                    select(
                        exists().where(
                            c.role == "signed_copy",
                            c.document_id == existing.id,
                            c.tax_year != tax_year,
                        )
                    )
                )
            )
            if used_other_year:
                raise ElsterRefusedError(SIGNED_COPY_OTHER_DOCUMENT)
            if existing.type is not None:
                if existing.subtype != DocumentSubtype.TAX_RETURN_COPY.value or (
                    existing.tax_year is not None and existing.tax_year != tax_year
                ):
                    raise ElsterRefusedError(SIGNED_COPY_OTHER_DOCUMENT)
            elif _read_pending(ctx.conn, existing.id):
                raise ProofReadPendingError(existing.id)
    ext = _SIGNED_COPY_EXT.get(media_type, ".pdf")
    doc = upload_document(
        ctx,
        store,
        data,
        media_type=media_type,
        source=DocumentSource.UPLOAD,
        original_filename=filename or f"ESt_{tax_year}_Freizeichnung_unterschrieben{ext}",
    )
    if doc.typing is None:
        type_document(
            ctx,
            doc.id,
            DocumentTyping(
                type=DocumentType.OTHER,
                subtype=DocumentSubtype.TAX_RETURN_COPY,
                title=f"ELSTER {tax_year} Freizeichnungsdokument (unterschrieben)",
                document_date=ctx.now.date(),
                tax_year=tax_year,
            ),
        )
    elif doc.typing.subtype is not DocumentSubtype.TAX_RETURN_COPY or (
        doc.typing.tax_year is not None and doc.typing.tax_year != tax_year
    ):
        raise ElsterRefusedError(SIGNED_COPY_OTHER_DOCUMENT)
    row_id = ctx.conn.execute(
        confirmation_table.insert()
        .values(
            id=uuid4(),
            workspace_id=ctx.workspace_id,
            tax_year=tax_year,
            xml_sha256=filed.xml_sha256,
            role="signed_copy",
            document_id=doc.id,
            recorded_at=ctx.now,
            recorded_by=member,
        )
        .returning(confirmation_table.c.id)
    ).scalar_one()
    append_event(
        ctx,
        EventType.ELSTER_CONFIRMED,
        row_id,
        ElsterConfirmed(
            tax_year=tax_year,
            role="signed_copy",
            xml_sha256=filed.xml_sha256,
            document_id=doc.id,
        ),
    )
    return return_view(ctx.conn, settings, tax_year, today=today, member=member)


# --- Senden (§10 (4)) ----------------------------------------------------------------------


@dataclass
class _Prepared:
    started: Any
    request: dict
    secrets: tuple[str, ...]
    purpose: str
    sha: str


def _prepare(
    ctx: CommandContext,
    settings: Settings,
    store: BlobStore,
    tax_year: int,
    xml_sha256: str,
    pin: str,
    test: bool,
    today: date,
) -> _Prepared:
    """Under the lock, in one transaction: the year read again, the check, the prechecks, and
    the started row with the XML as sent (committed before the child process starts)."""
    member = _member(ctx)
    year = READ_YEAR(ctx.conn, settings, tax_year, today=today)
    sha = year.xml_sha256
    state = read_state(ctx.conn, tax_year, xml_sha256)
    issues = state.issues(ctx.conn, year, test=test, today=today, member=member)
    refused = send_state.refusal(
        state.log,
        test=test,
        request_hash=xml_sha256,
        current_hash=sha,
        in_flight=False,  # the lock is ours
        issues=issues,
    )
    if refused is not None:
        raise ElsterRefusedError(
            refused, [i.code for i in issues if i.severity == "blocker"] or None
        )
    if not AVAILABLE():
        raise ElsterRefusedError(UNAVAILABLE)
    xml = year.xml_for(test)  # a test without a test case is refused here
    # The rows and the stored copy name the XML as sent: for a test the test case's (the
    # request's hash, checked above, is the previewed canonical one).
    sent_sha = hashlib.sha256(xml.encode()).hexdigest()
    sender = state.sender
    pfx = open_certificate(ctx.conn, settings, sender) if sender else None
    if pfx is None:
        raise ElsterRefusedError(CERTIFICATE_UNREADABLE)
    # The PIN is checked by ERiC before the started row (review, 15 Dec 2026): a wrong or
    # locked PIN writes no transmission row and so closes no confirmation.
    try:
        check_certificate(pfx, pin, today=today)
    except RuleError as err:
        raise ElsterRefusedError(err.code) from None
    purpose = "test_send" if test else "send"
    request = {
        "kind": "send",
        "data_type_version": year.mapping.datenart_version,
        "xml": xml,
        "print": True,
        "certificate": {"pfx_b64": base64.b64encode(pfx).decode("ascii")},
        "pin": pin,
        "live": not test,
    }
    with tempfile.TemporaryDirectory(prefix="hausbuch-eric-check-") as work_dir:
        try:
            runner.parse_request({"v": runner.CONTRACT_VERSION, **request, "work_dir": work_dir})
        except runner.BadRequest:
            raise ElsterRefusedError(BAD_REQUEST) from None
    xml_doc = _store_original(
        ctx,
        store,
        xml.encode("utf-8"),
        media_type="application/xml",
        filename=f"ESt_{tax_year}{'_Test' if test else ''}.xml",
        title=f"{'Testübertragung' if test else 'Einkommensteuererklärung'} {tax_year} (ELSTER)",
        tax_year=tax_year,
    )
    started = _insert_call(
        ctx,
        tax_year=tax_year,
        purpose=purpose,
        phase="started",
        xml_sha256=sent_sha,
        xml_document_id=xml_doc,
        eric_version=library_version() or UNKNOWN_VERSION,
        test_mark=test,
        owner_id=sender,
        recorded_by=member,
    )
    return _Prepared(started, request, year.secrets(), purpose, sent_sha)


@dataclass
class _Originals:
    receipt: UUID | None = None
    answer: UUID | None = None


def _store_originals(
    ctx: CommandContext,
    store: BlobStore,
    tax_year: int,
    test: bool,
    result: process.RunResult,
) -> _Originals:
    """ERiC's PDF and ELSTER's answer as documents (D696), in a transaction of their own."""
    out = _Originals()
    label = "Testübertragung" if test else "Einkommensteuererklärung"
    pdf = next(iter(result.pdfs.values()), None)
    if pdf:
        out.receipt = _store_original(
            ctx,
            store,
            pdf,
            media_type="application/pdf",
            filename=f"ESt_{tax_year}_Protokoll.pdf",
            title=f"{label} {tax_year}: Übertragungsprotokoll",
            tax_year=tax_year,
        )
    server_answer = result.files.get(runner.SERVER_ANSWER_FILE)
    if server_answer:
        out.answer = _store_original(
            ctx,
            store,
            server_answer,
            media_type="application/xml",
            filename=f"ESt_{tax_year}_Antwort.xml",
            title=f"{label} {tax_year}: Antwort von ELSTER",
            tax_year=tax_year,
        )
    return out


def _finish(
    ctx: CommandContext,
    tax_year: int,
    prepared: _Prepared,
    result: process.RunResult,
    originals: _Originals,
) -> ElsterSendResult:
    """After the child process: the finished row (§10 (4)). An unknown outcome keeps what
    came back (the PDF, ELSTER's answer, the server's code) as evidence; only ERiC's code and
    the ticket stay empty, as migration 0077's CHECK wants."""
    answer = result.answer or {}
    outcome, code = send_state.outcome_of(prepared.purpose, answer)
    started = prepared.started
    test = started.test_mark
    ticket = answer.get("transfer_ticket") if outcome == "ok" else None
    server_codes = answer.get("server_codes") or []
    server_code = next(
        (
            str(s.get("code"))[:40]
            for s in server_codes
            if str(s.get("code") or "") not in ("", "0")
        ),
        None,
    )
    receipt, answer_doc = originals.receipt, originals.answer
    finished = _insert_call(
        ctx,
        tax_year=tax_year,
        purpose=prepared.purpose,
        phase="finished",
        follows_id=started.id,
        follows_link="started",
        xml_sha256=started.xml_sha256,
        outcome=outcome,
        eric_code=code,
        server_code=server_code,
        transfer_ticket=ticket,
        messages=_messages(answer, prepared.secrets),
        xml_document_id=started.xml_document_id,
        receipt_document_id=receipt,
        answer_document_id=answer_doc,
        eric_version=_version(answer.get("eric_version")) or started.eric_version,
        test_mark=test,
        owner_id=started.owner_id,
        recorded_by=started.recorded_by,
    )
    kind = (
        EventType.ELSTER_TEST_SENT
        if test
        else EventType.ELSTER_SEND_UNKNOWN
        if outcome == "unknown"
        else EventType.ELSTER_SENT
    )
    append_event(
        ctx,
        kind,
        finished.id,
        ElsterTransmitted(
            tax_year=tax_year,
            purpose=prepared.purpose,
            outcome=outcome,
            xml_sha256=started.xml_sha256,
            eric_code=code,
            test_mark=test,
            owner_id=started.owner_id,
        ),
    )
    return ElsterSendResult(
        transmission_id=finished.id,
        outcome=outcome,
        test_mark=test,
        eric_code=code,
        transfer_ticket=ticket,
        messages=finished.messages,
        xml_document_id=started.xml_document_id,
        receipt_document_id=receipt,
        answer_document_id=answer_doc,
    )


def send(
    session: Session,
    settings: Settings,
    store: BlobStore,
    tax_year: int,
    *,
    xml_sha256: str,
    pin: str,
    test: bool,
    today: date,
) -> ElsterSendResult:
    """„Verbindlich senden“ or „Testübertragung senden“ (module docstring). The PIN lives in
    this call only. Whatever happens after the started row is committed, the app never sends
    again on its own: a finished row of outcome unknown, or none, asks a person."""
    with held(session.engine, session.workspace_id):
        prepared = session.run(_prepare, settings, store, tax_year, xml_sha256, pin, test, today)
        try:
            result = RUN(prepared.request, timeout_s=TIMEOUT_S)
        finally:
            prepared.request["pin"] = ""
            prepared.request["certificate"] = {}
        # The originals first, in their own transaction: a storage failure must not cost the
        # finished row (its outcome and ticket), which is written without the links then.
        try:
            originals = session.run(
                _store_originals, store, tax_year, prepared.started.test_mark, result
            )
        except Exception as exc:  # noqa: BLE001 - logged by type only, never a value
            logger.error(
                "elster.originals_not_stored",
                extra={"transmission_id": str(prepared.started.id), "error": type(exc).__name__},
            )
            originals = _Originals()
        return session.run(_finish, tax_year, prepared, result, originals)


# --- Ausgang unbekannt (§10 (5), D695 as amended) -----------------------------------------


def resolve_unknown(
    ctx: CommandContext, tax_year: int, arrived: bool, *, settings: Settings, today: date
) -> ElsterReturnView:
    """A person's answer (asked of the tax office, `unknown_todo`) to the open unknown outcome:
    once, under the
    workspace lock, refused while a call is in flight. A started row without its finished row
    is answered only once the call's time (TIMEOUT_S and the kill's grace) is over since the
    row was recorded; a finished unknown row at once."""
    member = _member(ctx)
    held_now = try_lock(ctx.conn, ctx.workspace_id)
    rows = _calls(ctx.conn, tax_year)
    target, refused = send_state.answer_target(_as_calls(rows), in_flight=not held_now)
    if refused is not None:
        raise ElsterRefusedError(refused)
    row = next(r for r in rows if r.id == target.id)
    if row.phase == "started":
        ends = row.recorded_at + timedelta(seconds=TIMEOUT_S + CALL_GRACE_S)
        if ctx.conn.scalar(select(func.clock_timestamp())) < ends:
            raise ElsterRefusedError(CALL_MAY_STILL_RUN)
    answered = _insert_call(
        ctx,
        tax_year=tax_year,
        purpose=row.purpose,
        phase="answered",
        follows_id=row.id,
        follows_link=row.link,
        xml_sha256=row.xml_sha256,
        outcome="ok" if arrived else "not_arrived",
        xml_document_id=row.xml_document_id,
        eric_version=row.eric_version,
        test_mark=row.test_mark,
        owner_id=row.owner_id,
        recorded_by=member,
    )
    append_event(
        ctx,
        EventType.ELSTER_SEND_RESOLVED,
        answered.id,
        ElsterTransmitted(
            tax_year=tax_year,
            purpose=row.purpose,
            outcome=answered.outcome,
            xml_sha256=row.xml_sha256,
            test_mark=row.test_mark,
            owner_id=row.owner_id,
        ),
    )
    return return_view(ctx.conn, settings, tax_year, today=today, member=member)


# --- The certificate's expiry and an unreadable one ---------------------------------------


def expiring_certificates(conn: Connection, today: date, days: int = 60) -> list[Any]:
    """Certificates that expire within `days` (phase 5's reminder, §4)."""
    c = certificate_table.c
    return conn.execute(
        select(c.owner_id, c.valid_until).where(
            c.valid_until <= date.fromordinal(today.toordinal() + days)
        )
    ).all()


def unreadable_owner_ids(conn: Connection, settings: Settings) -> list[UUID]:
    """Owners whose stored certificate no longer opens (a rotated session key)."""
    rows = conn.execute(select(certificate_table)).all()
    return [r.owner_id for r in rows if _open_certificate_row(r, settings) is None]


CARD = i18n.Texts(
    "elster_certificate",
    {
        "unreadable": (
            "Das gespeicherte ELSTER-Zertifikat lässt sich nicht mehr lesen, meist weil der"
            " Sitzungsschlüssel des Servers gewechselt wurde. Bis dahin kann die App nicht"
            " an ELSTER senden.",
            "The stored ELSTER certificate can no longer be read, usually because the"
            " server's session key was changed. Until then the app cannot send to ELSTER.",
        ),
        "question": (
            "Unter Einstellungen › ELSTER die Zertifikatsdatei neu hochladen oder entfernen.",
            "Upload the certificate file again or remove it under Settings › ELSTER.",
        ),
    },
)


def unreadable_inbox_items(conn: Connection, settings: Settings) -> list[InboxItem]:
    """One Zu prüfen card while a stored certificate does not open (§4: after a rotation of
    the session key it must be uploaded again, as the bank PINs must). Gone once it is
    uploaded again or removed. The kind of the typed secrets' card (app_secret_unreadable),
    so the screens need no new kind."""
    rows = [
        r
        for r in conn.execute(select(certificate_table)).all()
        if _open_certificate_row(r, settings) is None
    ]
    if not rows:
        return []
    return [
        InboxItem(
            kind=InboxItemKind.APP_SECRET_UNREADABLE,
            created_at=max(r.uploaded_at for r in rows),
            reasoning=CARD("unreadable"),
            question=CARD("question"),
        )
    ]
