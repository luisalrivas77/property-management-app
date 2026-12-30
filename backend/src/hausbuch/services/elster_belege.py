"""Phase 12 step 4 (docs/phases/phase-12.md §11, §12, D698): the Belegabruf. The certificates
ELSTER holds about the household fetched through ERiC and compared with the app's rows.

**Whose certificate signs.** Every call is signed with a certificate registered with an
identification number (handbook 9.9: send-Auth, an organisation's or a tax-number certificate
cannot fetch). For an owner's data the app uses that owner's own certificate when one is
stored, else Person A's (the sender, Q-O433 (a)); the PIN typed is that certificate's. Which
one signed is in the transmission row (`owner_id`) and the permission (`fetcher_owner_id`).

**The permission** (§11 „Who can fetch what“, D698, Q-O417 (b)). The certificate holder's own
data: a SpezRechtTeilnahme, approved at once. Another owner's: a SpezRechtAntrag with her
identification number and birth date, unlimited in time and years. ELSTER then asks her: in her
own Mein ELSTER when her account is registered with her identification number (the
„vollelektronisch“ route; nothing to type here), else by a letter with a code that she gives to
the app (Ersatzverfahren: `unlock`, SpezRechtFreischaltung). Which route ELSTER took is read
from the permission list (`Verfahren` while the application is open); the list also shows when
she approved it in Mein ELSTER. Under the test mark (370000001) ELSTER e-mails the code to the
address given instead of a letter (9.9.8), so a test application needs one; it is never
stored. A permission or unlock whose outcome is unknown is settled by reading the list, never
by applying or typing the code again (one application per person and day; five wrong codes
lock it). The letter's code is never stored, logged or returned.

**The fetch** (9.2.4.2): one call asks which certificates ELSTER holds for the owner and year
(up to four years back), fetches and decrypts each; the runner hands them over as files. Each
is stored as an immutable original (a document of subtype `elster_beleg`; a wage certificate is
typed Lohnsteuerbescheinigung so a row can name it) and an `elster_beleg` row for the fetch,
assigned to the owner whose identification number it carries, else to the fetch's owner. The
newest successful fetch of an owner and year holds the current certificates: one that ELSTER no
longer lists is no longer compared. A fetch may be repeated at will; an unknown or failed one
changes nothing.

**The comparison** (`belege_view`, rules/tax/elster/belege.compare): the four cases per wage
certificate, benefits per kind against the typed rows (the bookings' sum beside them),
insurance and pension certificates shown, master data proposed. Certificates are named across
fetches by their original (the same bytes are the same document), so a decision survives a
fetch that brings the same certificate again.

**The decisions** (`decide`): „Aus ELSTER übernehmen“ / „ELSTER-Wert übernehmen“ write a new
return_input row (or one superseding the app's row, never an overwrite) through the usual
create path, naming the certificate as its document; „Meinen Wert behalten“ records the app's
row as kept: while both stay current the return sends that value in the e-Daten fields
(`kept_edaten`, D693) and the check warns (`elster.beleg_differs_kept`); the master data go
into the identity (source `elster_stammdaten`). Each decision is an `elster_beleg_decision` row
and an event.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import re
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from pydantic import SecretStr, ValidationError
from sqlalchemy import Connection, select

from hausbuch.db.tables import elster_beleg as beleg_table
from hausbuch.db.tables import elster_beleg_decision as decision_table
from hausbuch.db.tables import elster_certificate as certificate_table
from hausbuch.db.tables import elster_permission as permission_table
from hausbuch.db.tables import elster_transmission as transmission_table
from hausbuch.elster import brm, process, runner
from hausbuch.rules.errors import RuleError
from hausbuch.rules.tax.elster import belege, send_state
from hausbuch.schemas.document import DocumentTyping
from hausbuch.schemas.elster import ElsterTransmitted, HouseholdIdentity, KeptEdaten, OwnerIdentity
from hausbuch.schemas.elster_belege import (
    HOUSEHOLD_MASTER_FIELDS,
    OWNER_MASTER_FIELDS,
    AppBenefitRow,
    AppWageRow,
    BelegCompareInputs,
    BelegItem,
    BookedBenefitSum,
    ElsterBelegDecided,
    ElsterBelegeResult,
    ElsterBelegeView,
    ElsterBelegRow,
    ElsterPermission,
    FetchedBeleg,
    MasterFields,
    ParsedBeleg,
    WageFields,
)
from hausbuch.schemas.employment import (
    CERTIFICATE_AMOUNTS,
    ReplacementFact,
    ReturnInputCreate,
    WageCertificate,
)
from hausbuch.schemas.enums import (
    DocumentSource,
    DocumentSubtype,
    DocumentType,
    ReturnInputKind,
)
from hausbuch.schemas.events import EventType
from hausbuch.settings import Settings
from hausbuch.storage import BlobStore

from . import elster as svc
from .context import CommandContext
from .documents import read_original, type_document, upload_document
from .elster_build import current_identities, person_a
from .errors import ElsterRefusedError, NotFoundError
from .events import append_event
from .owners import get_owner
from .return_inputs import (
    _lock_workspace,
    booked_input_proposals,
    create_input,
    list_return_inputs,
)

logger = logging.getLogger("hausbuch.services.elster_belege")

# The Hersteller-ID, swapped in tests (services.elster._hersteller_id's signature).
HERSTELLER_ID: Callable[[Connection, Settings], str] = svc._hersteller_id

FETCH_YEARS_BACK = 4  # handbook 9.2.4.2: a fetch reaches four years back
SUPPLIER = "Hausbuch"

# Refusals (409, `code`); nothing was written, nothing was sent.
CERTIFICATE_NOT_IDNR = "elster.certificate_not_idnr"  # no certificate registered with an IdNr
IDENTITY_MISSING = "elster.identity_missing"  # the owner's IdNr (or birth date) is not stored
TEST_EMAIL_NEEDED = "elster.test_email_needed"  # a test application gets its code by e-mail
PERMISSION_MISSING = "elster.permission_missing"  # no approved permission for the owner
PERMISSION_EXISTS = "elster.permission_exists"  # an application is open or approved already
PERMISSION_UNSETTLED = "elster.permission_unsettled"  # the last call's outcome: read the list
NO_OPEN_APPLICATION = "elster.no_open_application"  # nothing to unlock
YEAR_OUT_OF_RANGE = "elster.year_out_of_range"
BELEG_NOT_CURRENT = "elster.beleg_not_current"  # not among the newest fetch's certificates
DECISION_NOT_APPLICABLE = "elster.beleg_decision_not_applicable"
BELEG_NEGATIVE = "elster.beleg_negative"  # a negative amount cannot be a row
BELEG_INCOMPLETE = "elster.beleg_incomplete"  # no tax class or period to write a row from
BELEG_AMBIGUOUS = "elster.beleg_ambiguous"  # several rows of a benefit kind: change by hand

# ELSTER's application status → whether it lets a fetch go (handbook table 9-25).
APPROVED = "genehmigt"
OPEN = "offen"
ROUTES = {"ERSATZVERFAHREN": "letter", "STANDARDVERFAHREN": "mein_elster"}
# Match migration 0082's ASCII CHECK constraints exactly (Python .isalnum() admits Unicode).
_ASCII_ID = re.compile(r"^[A-Za-z0-9]{1,64}$")
_SCHEMA_VERSION = re.compile(r"^[0-9A-Za-z.]{1,16}$")

# §11, D693: the mapping's e-Daten keys a kept wage field or benefit sends (2026.yaml).
WAGE_EDATEN_KEYS: dict[str, tuple[str, ...]] = {
    "tax_class": ("header.tax_class",),
    "gross": ("pay.gross", "pay.gross_class_6"),
    "income_tax": ("pay.income_tax", "pay.income_tax_class_6"),
    "soli": ("pay.soli", "pay.soli_class_6"),
    "church_tax": ("pay.church_tax", "pay.church_tax_class_6"),
    "church_tax_spouse": ("pay.church_tax_spouse", "pay.church_tax_spouse_class_6"),
    "replacement_benefits": ("pay.replacement_benefits",),
    "short_time_allowance": ("pay.replacement_benefits",),
    "employer_commute_tax_free": ("commute.employer_tax_free",),
    "employer_commute_flat_taxed": ("commute.employer_flat_taxed",),
}
BENEFIT_EDATEN_KEYS = ("est1a.replacement",)


# --- Reading the state ---------------------------------------------------------------------


def _latest_permissions(conn: Connection) -> dict[tuple[UUID, UUID], Any]:
    """The newest permission reading per (data_owner_id, fetcher_owner_id)."""
    p = permission_table.c
    rows = conn.execute(select(permission_table).order_by(p.recorded_at, p.id)).all()
    out: dict[tuple[UUID, UUID], Any] = {}
    for r in rows:
        out[(r.data_owner_id, r.fetcher_owner_id)] = r
    return out


def _effective_permissions(conn: Connection) -> list[Any]:
    """One permission per data owner for the view: the one matching that owner's current
    signing certificate when one is stored, else the newest reading overall for that owner."""
    by_pair = _latest_permissions(conn)
    if not by_pair:
        return []
    c = certificate_table.c
    kinds = dict(conn.execute(select(c.owner_id, c.holder_kind)).all())
    fallback_sender = person_a(conn) if kinds else None
    by_owner: dict[UUID, Any] = {}
    for (data_owner_id, _), row in by_pair.items():
        by_owner[data_owner_id] = row
    out: list[Any] = []
    for data_owner_id, fallback in by_owner.items():
        fetcher = None
        for candidate in (data_owner_id, fallback_sender):
            if candidate is not None and kinds.get(candidate) == "personal_idnr":
                fetcher = candidate
                break
        if fetcher is not None:
            matched = by_pair.get((data_owner_id, fetcher))
            if matched is not None:
                out.append(matched)
        else:
            out.append(fallback)
    return out


def _as_permission(row: Any) -> ElsterPermission:
    return ElsterPermission(
        data_owner_id=row.data_owner_id,
        fetcher_owner_id=row.fetcher_owner_id,
        antrag_id=row.antrag_id,
        status=row.status,
        route=row.route,
        approve_by=row.approve_by,
        recorded_at=row.recorded_at,
    )


def _current_fetches(conn: Connection, tax_year: int) -> dict[UUID, Any]:
    """The newest successful fetch's finished row per owner for the year."""
    t = transmission_table.c
    rows = conn.execute(
        select(t.id, t.data_owner_id, t.recorded_at)
        .where(
            t.tax_year == tax_year,
            t.purpose == "fetch",
            t.phase == "finished",
            t.outcome == "ok",
        )
        .order_by(t.recorded_at, t.id)
    ).all()
    out: dict[UUID, Any] = {}
    for r in rows:
        out[r.data_owner_id] = r
    return out


def _current_belege(conn: Connection, fetches: dict[UUID, Any]) -> list[Any]:
    if not fetches:
        return []
    b = beleg_table.c
    return conn.execute(
        select(beleg_table)
        .where(b.transmission_id.in_([f.id for f in fetches.values()]))
        .order_by(b.recorded_at, b.id)
    ).all()


def _parsed(row: Any, conn: Connection, store: BlobStore | None) -> ParsedBeleg:
    """A stored certificate as the comparison reads it: its fields, or (the master data,
    kept out of the table) read again from its original; unparsed when neither is there."""
    if row.fields is not None:
        try:
            return ParsedBeleg.model_validate(row.fields)
        except ValidationError:
            pass
    elif store is not None:
        try:
            return belege.parse(row.beleg_type, read_original(conn, store, row.document_id))
        except Exception:  # noqa: BLE001 - an original that no longer reads is unparsed
            logger.warning("elster.beleg_unreadable", extra={"beleg_id": str(row.id)})
    return ParsedBeleg(type=row.beleg_type, kind="unparsed")


def _wage_fields(value: WageCertificate) -> WageFields:
    return WageFields(
        employer=value.employer,
        period_from=value.period_from,
        period_to=value.period_to,
        tax_class=value.tax_class,
        tax_class_factor=value.tax_class_factor,
        church_tax_marked=value.church_tax_marked,
        **{name: getattr(value, name) for name in CERTIFICATE_AMOUNTS},
    )


@dataclass
class _Year:
    """What the comparison of a year reads, once."""

    fetches: dict[UUID, Any]
    rows: list[Any]  # the current elster_beleg rows
    inputs: BelegCompareInputs
    rows_by_doc: dict[str, Any] = field(default_factory=dict)
    app_rows: dict[str, Any] = field(default_factory=dict)  # return_input id → row


def _keeps(conn: Connection) -> list[tuple[UUID, UUID]]:
    d, b = decision_table.c, beleg_table.c
    return [
        (r.document_id, r.return_input_id)
        for r in conn.execute(
            select(b.document_id, d.return_input_id)
            .join(beleg_table, b.id == d.beleg_id)
            .where(d.decision == "keep")
        ).all()
    ]


def _read_year(
    conn: Connection,
    tax_year: int,
    *,
    store: BlobStore | None = None,
    settings: Settings | None = None,
    booked: bool = False,
) -> _Year:
    """The year's current certificates and the app's rows as the comparison's inputs. With a
    store the master data are read from their originals (and with settings the identities
    beside them); with `booked` the bookings' benefit sums."""
    fetches = _current_fetches(conn, tax_year)
    rows = _current_belege(conn, fetches)
    fetched = [
        FetchedBeleg(id=str(r.document_id), owner=str(r.owner_id), parsed=_parsed(r, conn, store))
        for r in rows
    ]
    year_rows = list_return_inputs(conn, tax_year=tax_year)
    wage_rows, benefit_rows, app = [], [], {}
    for r in year_rows:
        if r.owner_id is None:
            continue
        if r.kind is ReturnInputKind.WAGE_CERTIFICATE:
            assert isinstance(r.value, WageCertificate)
            wage_rows.append(
                AppWageRow(id=str(r.id), owner=str(r.owner_id), fields=_wage_fields(r.value))
            )
            app[str(r.id)] = r
        elif r.kind is ReturnInputKind.REPLACEMENT_INCOME:
            assert isinstance(r.value, ReplacementFact)
            benefit_rows.append(
                AppBenefitRow(
                    id=str(r.id), owner=str(r.owner_id), benefit=r.value.benefit,
                    amount=r.value.amount,
                )
            )  # fmt: skip
            app[str(r.id)] = r
    sums = []
    if booked and any(f.parsed.benefits for f in fetched):
        sums = [
            BookedBenefitSum(owner=str(p.owner_id), benefit=p.benefit, booked=p.booked)
            for p in booked_input_proposals(conn, tax_year, include_payee_names=False)
            if p.group == "benefit" and p.owner_id is not None and p.benefit is not None
        ]
    identities: dict[str, MasterFields] = {}
    if settings is not None and any(f.parsed.kind == "master" for f in fetched):
        opened = current_identities(conn, settings)
        household = opened.get(("household", None))
        address = household[1] if household else HouseholdIdentity()
        for (subject, subject_id), (_, identity) in opened.items():
            if subject != "owner" or not isinstance(identity, OwnerIdentity):
                continue
            identities[str(subject_id)] = MasterFields(
                **{n: getattr(identity, n) for n in OWNER_MASTER_FIELDS},
                **{n: getattr(address, n) for n in HOUSEHOLD_MASTER_FIELDS},
            )
    kept = [(str(doc), str(row)) for doc, row in _keeps(conn)] if wage_rows or benefit_rows else []
    inputs = BelegCompareInputs(
        fetched=fetched,
        wage_rows=wage_rows,
        benefit_rows=benefit_rows,
        booked=sums,
        identities=identities,
        fetched_owners=[str(o) for o in fetches],
        kept=kept,
    )
    return _Year(
        fetches=fetches,
        rows=rows,
        inputs=inputs,
        rows_by_doc={str(r.document_id): r for r in rows},
        app_rows=app,
    )


def _items(year: _Year) -> list[BelegItem]:
    """The comparison with the certificates named by their elster_beleg row (the API's id)."""
    items = belege.compare(year.inputs)
    return [
        i.model_copy(update={"fetched_ids": [str(year.rows_by_doc[d].id) for d in i.fetched_ids]})
        for i in items
    ]


def belege_view(
    conn: Connection, settings: Settings, store: BlobStore, tax_year: int
) -> ElsterBelegeView:
    """GET /tax/{year}/elster/belege: the permissions, the newest fetch per owner, the
    year's current certificates and the comparison. No identification number, no value of
    the master data (the fields that differ are named), no code."""
    year = _read_year(conn, tax_year, store=store, settings=settings, booked=True)
    return ElsterBelegeView(
        tax_year=tax_year,
        permissions=[_as_permission(r) for r in _effective_permissions(conn)],
        fetched={str(o): f.recorded_at for o, f in year.fetches.items()},
        belege=[
            ElsterBelegRow(
                id=r.id,
                owner_id=r.owner_id,
                tax_year=r.tax_year,
                beleg_type=r.beleg_type,
                schema_version=r.schema_version,
                document_id=r.document_id,
                recorded_at=r.recorded_at,
            )
            for r in year.rows
        ],
        items=_items(year),
    )


def kept_edaten(conn: Connection, tax_year: int, persons: dict[UUID, str]) -> list[KeptEdaten]:
    """§11, D693: the e-Daten fields the return sends because a person kept the app's value
    against a fetched certificate that says otherwise (both still current)."""
    keeps = _keeps(conn)
    if not keeps:
        return []
    year = _read_year(conn, tax_year)
    out: set[tuple[str, str]] = set()
    for item in belege.compare(year.inputs):
        if not item.kept:
            continue
        person = persons.get(UUID(item.owner))
        if person is None:
            continue
        if item.kind == "wage":
            for d in item.differences:
                out.update((person, k) for k in WAGE_EDATEN_KEYS.get(d.field, ()))
        elif item.kind == "benefit":
            out.update((person, k) for k in BENEFIT_EDATEN_KEYS)
    return [KeptEdaten(person=p, key=k) for p, k in sorted(out)]  # type: ignore[arg-type]


def has_kept_difference(conn: Connection, tax_year: int) -> bool:
    """§11: True when any current fetched certificate differs from an app row that a person
    kept („Meinen Wert behalten“), including social-security/subsidy lines outside e-Daten."""
    if not _keeps(conn):
        return False
    year = _read_year(conn, tax_year)
    return any(item.kept for item in belege.compare(year.inputs))


def pension_certificates(conn: Connection, tax_year: int) -> list[str]:
    """§11: the pension kinds a current fetched certificate of the year claims (riester,
    ruerup), for the check of §9."""
    rows = [
        r
        for r in _current_belege(conn, _current_fetches(conn, tax_year))
        if r.beleg_type in ("VaSt_RIE", "VaSt_RUE")
    ]
    if not rows:
        return []
    items = belege.compare(
        BelegCompareInputs(
            fetched=[
                FetchedBeleg(id=str(r.id), owner=str(r.owner_id), parsed=_parsed(r, conn, None))
                for r in rows
            ]
        )
    )
    return sorted(belege.pension_certificates(items))


# --- The calls -----------------------------------------------------------------------------


def _fetcher(conn: Connection, data_owner_id: UUID) -> UUID:
    """The owner whose certificate signs a call about `data_owner_id`'s data (module doc)."""
    c = certificate_table.c
    kinds = dict(conn.execute(select(c.owner_id, c.holder_kind)).all())
    if not kinds:
        raise ElsterRefusedError(svc.CERTIFICATE_UNREADABLE)
    for candidate in (data_owner_id, person_a(conn)):
        if kinds.get(candidate) == "personal_idnr":
            return candidate
    raise ElsterRefusedError(CERTIFICATE_NOT_IDNR)


def _identity(conn: Connection, settings: Settings, owner_id: UUID) -> OwnerIdentity:
    found = current_identities(conn, settings).get(("owner", owner_id))
    return found[1] if found and isinstance(found[1], OwnerIdentity) else OwnerIdentity()


def _unsettled_permission(
    conn: Connection, data_owner_id: UUID, fetcher: UUID, *, test: bool
) -> bool:
    """True when the newest permission or unlock call about the owner by this fetcher in this
    environment (`test`) has an unknown outcome (or never finished) and no successful
    permission_list call by that fetcher in the same environment has settled it since."""
    t = transmission_table.c
    rows = conn.execute(
        select(t.id, t.phase, t.follows_id, t.outcome, t.owner_id, t.test_mark, t.recorded_at)
        .where(
            t.purpose.in_(("permission", "unlock")),
            t.data_owner_id == data_owner_id,
            t.owner_id == fetcher,
            t.test_mark == test,
        )
        .order_by(t.recorded_at, t.id)
    ).all()
    started = [r for r in rows if r.phase == "started"]
    if not started:
        return False
    last = started[-1]
    finished = next((r for r in rows if r.follows_id == last.id), None)
    outcome = finished.outcome if finished is not None else "unknown"
    if outcome != "unknown":
        return False
    settled = conn.scalar(
        select(t.id)
        .where(
            t.purpose == "permission_list",
            t.phase == "finished",
            t.outcome == "ok",
            t.owner_id == last.owner_id,
            t.test_mark == last.test_mark,
            t.recorded_at > last.recorded_at,
        )
        .limit(1)
    )
    return settled is None


@dataclass
class _Prepared:
    started: Any
    request: dict
    secrets: tuple[str, ...]
    purpose: str
    data_type: str
    fetcher: UUID
    data_owner: UUID | None
    target_owner: UUID  # always the owner the caller asked about (for permission_list too)
    idnr_owners: dict[str, UUID]  # in process only: whose number is whose


def _prepare(
    ctx: CommandContext,
    settings: Settings,
    tax_year: int,
    purpose: str,
    data_owner_id: UUID,
    pin: str,
    *,
    test: bool,
    today: date,
    code: str | None = None,
    test_email: str | None = None,
) -> _Prepared:
    """Under the lock, in one transaction: the checks, the document, the PIN checked by ERiC
    and the started row (committed before the child process starts)."""
    member = svc._member(ctx)
    conn = ctx.conn
    if get_owner(conn, data_owner_id) is None:
        raise NotFoundError("owner", data_owner_id)
    fetcher = _fetcher(conn, data_owner_id)
    own = fetcher == data_owner_id
    identities = {
        owner_id: identity
        for (subject, owner_id), (_, identity) in current_identities(conn, settings).items()
        if subject == "owner" and isinstance(identity, OwnerIdentity)
    }
    data_identity = identities.get(data_owner_id, OwnerIdentity())
    idnr_owners = {i.idnr: o for o, i in identities.items() if i.idnr and o is not None}
    latest = _latest_permissions(conn).get((data_owner_id, fetcher))
    if purpose == "permission":
        if _unsettled_permission(conn, data_owner_id, fetcher, test=test):
            raise ElsterRefusedError(PERMISSION_UNSETTLED)
        if latest is not None and latest.status in (OPEN, APPROVED):
            raise ElsterRefusedError(PERMISSION_EXISTS)
        if not own:
            if data_identity.idnr is None or data_identity.birth_date is None:
                raise ElsterRefusedError(IDENTITY_MISSING)
            if test and not test_email:
                raise ElsterRefusedError(TEST_EMAIL_NEEDED)
    elif purpose == "unlock":
        if _unsettled_permission(conn, data_owner_id, fetcher, test=test):
            raise ElsterRefusedError(PERMISSION_UNSETTLED)
        if latest is None or latest.status != OPEN or latest.antrag_id is None:
            raise ElsterRefusedError(NO_OPEN_APPLICATION)
    elif purpose == "fetch":
        if not today.year - FETCH_YEARS_BACK <= tax_year <= today.year:
            raise ElsterRefusedError(YEAR_OUT_OF_RANGE)
        if data_identity.idnr is None:
            raise ElsterRefusedError(IDENTITY_MISSING)
        if latest is None or latest.status != APPROVED:
            raise ElsterRefusedError(PERMISSION_MISSING)
    if not svc.AVAILABLE():
        raise ElsterRefusedError(svc.UNAVAILABLE)
    pfx = svc.open_certificate(conn, settings, fetcher)
    if pfx is None:
        raise ElsterRefusedError(svc.CERTIFICATE_UNREADABLE)
    try:
        svc.check_certificate(pfx, pin, today=today)
    except RuleError as err:
        raise ElsterRefusedError(err.code) from None
    hersteller_id = HERSTELLER_ID(conn, settings)

    reference = None  # DateninhaberOrdnungsbegriff: none (it would name a person)
    if purpose == "permission" and own:
        data_type, payload = "SpezRechtTeilnahme", brm.teilnahme(email=test_email, reference=None)
    elif purpose == "permission":
        assert data_identity.idnr is not None and data_identity.birth_date is not None
        data_type = "SpezRechtAntrag"
        payload = brm.antrag(
            idnr=data_identity.idnr,
            birth_date=data_identity.birth_date,
            email=test_email,
            reference=reference,
        )
    elif purpose == "unlock":
        assert latest is not None and code is not None
        data_type = "SpezRechtFreischaltung"
        payload = brm.freischaltung(antrag_id=latest.antrag_id, code=code)
    elif purpose == "permission_list":
        data_type, payload = "SpezRechtListe", brm.liste()
    else:
        assert data_identity.idnr is not None
        data_type = "ElsterVaStDaten"
        payload = brm.anfrage(idnr=data_identity.idnr, tax_year=tax_year)
    xml = brm.document(
        data_type, payload, hersteller_id=hersteller_id, supplier=SUPPLIER, test=test
    )
    request = {
        "kind": purpose,
        "data_type_version": brm.data_type_version(data_type),
        "xml": xml,
        "certificate": {"pfx_b64": base64.b64encode(pfx).decode("ascii")},
        "pin": pin,
        "live": not test,
    }
    with tempfile.TemporaryDirectory(prefix="hausbuch-eric-check-") as work_dir:
        try:
            runner.parse_request({"v": runner.CONTRACT_VERSION, **request, "work_dir": work_dir})
        except runner.BadRequest:
            raise ElsterRefusedError(svc.BAD_REQUEST) from None
    secrets = tuple(s for s in (hersteller_id, pin, code, test_email, *idnr_owners) if s)
    started = svc._insert_call(
        ctx,
        tax_year=tax_year,
        purpose=purpose,
        phase="started",
        eric_version=svc.library_version() or svc.UNKNOWN_VERSION,
        test_mark=test,
        owner_id=fetcher,
        data_owner_id=None if purpose == "permission_list" else data_owner_id,
        recorded_by=member,
    )
    return _Prepared(
        started=started,
        request=request,
        secrets=secrets,
        purpose=purpose,
        data_type=data_type,
        fetcher=fetcher,
        data_owner=None if purpose == "permission_list" else data_owner_id,
        target_owner=data_owner_id,
        idnr_owners=idnr_owners,
    )


def _finished(
    ctx: CommandContext, prepared: _Prepared, answer: dict, outcome: str, code: int | None
) -> Any:
    started = prepared.started
    server_code = next(
        (
            str(s.get("code"))[:40]
            for s in answer.get("server_codes") or []
            if str(s.get("code") or "") not in ("", "0")
        ),
        None,
    )
    ticket = answer.get("transfer_ticket") if outcome == "ok" else None
    return svc._insert_call(
        ctx,
        tax_year=started.tax_year,
        purpose=prepared.purpose,
        phase="finished",
        follows_id=started.id,
        follows_link="started",
        outcome=outcome,
        eric_code=code,
        server_code=server_code if outcome != "unknown" else None,
        transfer_ticket=ticket[:100] if isinstance(ticket, str) and ticket else None,
        messages=svc._messages(answer, prepared.secrets),
        eric_version=svc._version(answer.get("eric_version")) or started.eric_version,
        test_mark=started.test_mark,
        owner_id=started.owner_id,
        data_owner_id=started.data_owner_id,
        recorded_by=started.recorded_by,
    )


def _event(ctx: CommandContext, kind: EventType, row: Any, documents: int = 0) -> None:
    append_event(
        ctx,
        kind,
        row.id,
        ElsterTransmitted(
            tax_year=row.tax_year,
            purpose=row.purpose,
            outcome=row.outcome,
            eric_code=row.eric_code,
            test_mark=row.test_mark,
            owner_id=row.owner_id,
            documents=documents,
        ),
    )


def _route(entry: dict, data_owner: UUID, fetcher: UUID, previous: Any | None) -> str | None:
    if data_owner == fetcher:
        return "own"
    found = ROUTES.get(str(entry.get("procedure") or "").upper())
    if found is not None:
        return found
    return previous.route if previous is not None else None


def _day(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


_STATUS_ORDER = {APPROVED: 0, OPEN: 1}


def _record_permissions(
    ctx: CommandContext, prepared: _Prepared, finished: Any, entries: list[dict]
) -> list[Any]:
    """Each application the answer names, as one reading per data owner (the best status
    first: approved, then open, then the rest), matched by its id or the owner's number."""
    latest = _latest_permissions(ctx.conn)
    by_antrag = {
        r.antrag_id: r.data_owner_id
        for (_, fetcher_id), r in latest.items()
        if r.antrag_id and fetcher_id == prepared.fetcher
    }
    p = permission_table.c
    for r in ctx.conn.execute(
        select(p.antrag_id, p.data_owner_id).where(p.fetcher_owner_id == prepared.fetcher)
    ).all():
        if r.antrag_id:
            by_antrag.setdefault(r.antrag_id, r.data_owner_id)
    chosen: dict[UUID, dict] = {}
    for entry in entries:
        if entry.get("role") == "data_owner":
            continue  # an application made for this certificate's data by someone else
        status = entry.get("status")
        if status not in (
            "offen", "genehmigt", "abgelehnt", "abgelaufen", "widerrufen", "ignoriert", "veraltet"
        ):  # fmt: skip
            continue
        owner = prepared.data_owner
        if prepared.purpose == "permission_list":
            owner = by_antrag.get(entry.get("antrag_id")) or prepared.idnr_owners.get(
                entry.get("idnr") or ""
            )
        if owner is None:
            continue
        best = chosen.get(owner)
        if best is None or _STATUS_ORDER.get(status, 9) < _STATUS_ORDER.get(best["status"], 9):
            chosen[owner] = entry
    out = []
    for owner, entry in sorted(chosen.items(), key=lambda e: str(e[0])):
        antrag_id = entry.get("antrag_id")
        if antrag_id is not None and not (
            isinstance(antrag_id, str) and _ASCII_ID.fullmatch(antrag_id)
        ):
            antrag_id = None
        previous = latest.get((owner, prepared.fetcher))
        if antrag_id is None and previous is not None and prepared.purpose == "unlock":
            antrag_id = previous.antrag_id
        out.append(
            ctx.conn.execute(
                permission_table.insert()
                .values(
                    id=uuid4(),
                    workspace_id=ctx.workspace_id,
                    data_owner_id=owner,
                    fetcher_owner_id=prepared.fetcher,
                    antrag_id=antrag_id,
                    status=entry["status"],
                    route=_route(entry, owner, prepared.fetcher, previous),
                    approve_by=_day(entry.get("approve_by")),
                    transmission_id=finished.id,
                    recorded_at=ctx.now,
                    recorded_by=prepared.started.recorded_by,
                )
                .returning(permission_table)
            ).one()
        )
    return out


def _store_beleg(
    ctx: CommandContext,
    store: BlobStore,
    prepared: _Prepared,
    finished: Any,
    item: dict,
    data: bytes,
) -> None:
    """One fetched certificate: its original (deduplicated by its bytes) and its row."""
    beleg_type = str(item.get("type") or "")
    parsed = belege.parse(beleg_type, data)
    owner = prepared.data_owner
    if parsed.idnr is not None:
        owner = prepared.idnr_owners.get(parsed.idnr.get_secret_value(), owner)
    assert owner is not None
    tax_year = finished.tax_year
    doc = upload_document(
        ctx,
        store,
        data,
        media_type="application/xml",
        source=DocumentSource.UPLOAD,
        original_filename=f"{parsed.type}_{tax_year}.xml",
    )
    if doc.typing is None:
        label = {
            "wage": "Lohnsteuerbescheinigung",
            "benefit": "Lohnersatzleistungen",
            "insurance": "Kranken- und Pflegeversicherung",
            "riester": "Riester-Beiträge",
            "ruerup": "Rürup-Beiträge",
            "master": "Stammdaten",
        }.get(parsed.kind, parsed.type)
        type_document(
            ctx,
            doc.id,
            DocumentTyping(
                type=DocumentType.LOHNSTEUERBESCHEINIGUNG
                if parsed.kind == "wage"
                else DocumentType.OTHER,
                subtype=DocumentSubtype.ELSTER_BELEG,
                title=f"{label} {tax_year} (ELSTER)",
                document_date=ctx.now.date(),
                tax_year=tax_year,
            ),
        )
    elster_id = str(item.get("id") or "")
    if not _ASCII_ID.fullmatch(elster_id):
        elster_id = hashlib.sha256(data).hexdigest()[:32]
    version = item.get("schema_version")
    version = version if isinstance(version, str) and _SCHEMA_VERSION.fullmatch(version) else None
    fields = None if parsed.kind == "master" else parsed.model_dump(mode="json")
    ctx.conn.execute(
        beleg_table.insert().values(
            id=uuid4(),
            workspace_id=ctx.workspace_id,
            owner_id=owner,
            tax_year=tax_year,
            beleg_type=parsed.type,
            elster_id=elster_id,
            schema_version=version,
            document_id=doc.id,
            transmission_id=finished.id,
            fields=fields,
            recorded_at=ctx.now,
        )
    )


def _finish(
    ctx: CommandContext, store: BlobStore, prepared: _Prepared, result: process.RunResult
) -> ElsterBelegeResult:
    answer = result.answer or {}
    outcome, code = send_state.outcome_of(prepared.purpose, answer)
    finished = _finished(ctx, prepared, answer, outcome, code)
    permission = None
    fetched = 0
    if outcome == "ok" and prepared.purpose in ("permission", "unlock", "permission_list"):
        written = _record_permissions(ctx, prepared, finished, answer.get("permissions") or [])
        mine = [r for r in written if r.data_owner_id == prepared.target_owner]
        permission = _as_permission(mine[0]) if mine else None
    if outcome == "ok" and prepared.purpose == "fetch":
        for item in answer.get("belege") or []:
            data = result.files.get(str(item.get("file") or ""))
            if data:
                _store_beleg(ctx, store, prepared, finished, item, data)
                fetched += 1
    kind = {
        "permission": EventType.ELSTER_PERMISSION_REQUESTED,
        "unlock": EventType.ELSTER_PERMISSION_UNLOCKED,
        "permission_list": EventType.ELSTER_PERMISSIONS_LISTED,
        "fetch": EventType.ELSTER_BELEGE_FETCHED,
    }[prepared.purpose]
    _event(ctx, kind, finished, fetched)
    return ElsterBelegeResult(
        transmission_id=finished.id,
        outcome=outcome,
        eric_code=code,
        server_code=finished.server_code,
        permission=permission,
        fetched=fetched,
        view=ElsterBelegeView(tax_year=finished.tax_year),  # filled by the caller
    )


def _finish_unknown(ctx: CommandContext, prepared: _Prepared) -> ElsterBelegeResult:
    """When the finished row with what came back cannot be written (an original not stored):
    the call's outcome is unknown, never ok. A fetch can be repeated."""
    finished = _finished(ctx, prepared, {}, "unknown", None)
    kind = {
        "permission": EventType.ELSTER_PERMISSION_REQUESTED,
        "unlock": EventType.ELSTER_PERMISSION_UNLOCKED,
        "permission_list": EventType.ELSTER_PERMISSIONS_LISTED,
        "fetch": EventType.ELSTER_BELEGE_FETCHED,
    }[prepared.purpose]
    _event(ctx, kind, finished)
    return ElsterBelegeResult(
        transmission_id=finished.id,
        outcome="unknown",
        view=ElsterBelegeView(tax_year=finished.tax_year),
    )


def call(
    session: svc.Session,
    settings: Settings,
    store: BlobStore,
    tax_year: int,
    purpose: str,
    data_owner_id: UUID,
    pin: SecretStr,
    *,
    test: bool,
    today: date,
    code: SecretStr | None = None,
    test_email: str | None = None,
) -> ElsterBelegeResult:
    """One Belegabruf call (permission, unlock, permission_list or fetch) under the
    workspace's ELSTER lock: the started row committed, the child process, the finished row
    with what came back. The PIN and the code live in this call only."""
    with svc.held(session.engine, session.workspace_id):
        prepared = session.run(
            _prepare,
            settings,
            tax_year,
            purpose,
            data_owner_id,
            pin.get_secret_value(),
            test=test,
            today=today,
            code=code.get_secret_value() if code is not None else None,
            test_email=test_email,
        )
        try:
            result = svc.RUN(prepared.request, timeout_s=svc.TIMEOUT_S)
        finally:
            prepared.request["pin"] = ""
            prepared.request["certificate"] = {}
            prepared.request["xml"] = ""
        try:
            done = session.run(_finish, store, prepared, result)
        except Exception as exc:  # noqa: BLE001 - logged by type only, never a value
            logger.error(
                "elster.belege_not_stored",
                extra={"transmission_id": str(prepared.started.id), "error": type(exc).__name__},
            )
            done = session.run(_finish_unknown, prepared)
    view = session.read(belege_view, settings, store, tax_year)
    return done.model_copy(update={"view": view})


# --- The decisions -------------------------------------------------------------------------


def _decision(
    ctx: CommandContext,
    beleg_id: UUID,
    decision: str,
    *,
    return_input_id: UUID | None = None,
    filer_identity_id: UUID | None = None,
) -> None:
    row_id = uuid4()
    ctx.conn.execute(
        decision_table.insert().values(
            id=row_id,
            workspace_id=ctx.workspace_id,
            beleg_id=beleg_id,
            decision=decision,
            return_input_id=return_input_id,
            filer_identity_id=filer_identity_id,
            recorded_at=ctx.now,
            recorded_by=svc._member(ctx),
        )
    )
    append_event(
        ctx,
        EventType.ELSTER_BELEG_DECIDED,
        row_id,
        ElsterBelegDecided(
            beleg_id=beleg_id,
            decision=decision,  # type: ignore[arg-type]
            return_input_id=return_input_id,
            filer_identity_id=filer_identity_id,
        ),
    )


def _wage_value(parsed: WageFields, base: WageCertificate | None) -> WageCertificate:
    """The certificate's values as a row: ELSTER's where it states them, the app row's
    otherwise (the child allowances, a line ELSTER leaves out)."""
    values: dict[str, Any] = base.model_dump() if base is not None else {"unread": []}
    for name in ("employer", "period_from", "period_to", "tax_class", "tax_class_factor"):
        if getattr(parsed, name) is not None:
            values[name] = getattr(parsed, name)
    if parsed.church_tax_marked is not None:
        values["church_tax_marked"] = parsed.church_tax_marked
    for name in CERTIFICATE_AMOUNTS:
        amount = getattr(parsed, name)
        if amount is not None:
            values[name] = amount
    values["unread"] = [n for n in values.get("unread", []) if getattr(parsed, n) is None]
    if values.get("tax_class") is None or values.get("period_from") is None:
        raise ElsterRefusedError(BELEG_INCOMPLETE)
    if values.get("tax_class_factor") and values.get("tax_class") != 4:
        values["tax_class_factor"] = False
    try:
        return WageCertificate.model_validate(values)
    except ValidationError:
        raise ElsterRefusedError(BELEG_INCOMPLETE) from None


def decide(
    ctx: CommandContext,
    settings: Settings,
    store: BlobStore,
    tax_year: int,
    beleg_id: UUID,
    decision: str,
    *,
    return_input_id: UUID | None = None,
    benefit: str | None = None,
) -> None:
    """„Aus ELSTER übernehmen“, „ELSTER-Wert übernehmen“, „Meinen Wert behalten“ or the master
    data taken into the identity, for one current certificate (module docstring). Refused
    when the comparison does not offer that act for it now."""
    svc._member(ctx)
    _lock_workspace(ctx.conn, ctx.workspace_id)
    year = _read_year(ctx.conn, tax_year, store=store, settings=settings)
    row = next((r for r in year.rows if r.id == beleg_id), None)
    if row is None:
        raise ElsterRefusedError(BELEG_NOT_CURRENT)
    doc = str(row.document_id)
    items = [i for i in belege.compare(year.inputs) if doc in i.fetched_ids]
    if benefit is not None:
        items = [i for i in items if i.kind != "benefit" or i.values.get("benefit") == benefit]
    if decision == "identity":
        item = next((i for i in items if i.outcome == "identity_proposed"), None)
        if item is None:
            raise ElsterRefusedError(DECISION_NOT_APPLICABLE)
        _take_identity(ctx, settings, store, row, item)
        return
    wanted = ("differs",) if decision == "keep" else ("differs", "proposed")
    candidates = [
        i
        for i in items
        if i.kind in ("wage", "benefit")
        and i.outcome in wanted
        and (return_input_id is None or str(return_input_id) in i.app_ids)
    ]
    if len(candidates) != 1:
        raise ElsterRefusedError(DECISION_NOT_APPLICABLE)
    item = candidates[0]
    if decision == "keep":
        targets = [UUID(i) for i in item.app_ids]
        if return_input_id is not None:
            targets = [return_input_id]
        beleg_ids = [year.rows_by_doc[d].id for d in item.fetched_ids]
        d = decision_table.c
        existing = {
            (r.beleg_id, r.return_input_id)
            for r in ctx.conn.execute(
                select(d.beleg_id, d.return_input_id).where(
                    d.decision == "keep",
                    d.beleg_id.in_(beleg_ids),
                    d.return_input_id.in_(targets),
                )
            ).all()
        }
        for bid in beleg_ids:
            for target in targets:
                if (bid, target) not in existing:
                    _decision(ctx, bid, "keep", return_input_id=target)
        return
    if item.negative:
        raise ElsterRefusedError(BELEG_NEGATIVE)
    owner = UUID(item.owner)
    parsed = next(f.parsed for f in year.inputs.fetched if f.id == doc)
    if item.kind == "wage":
        assert parsed.wage is not None
        old = year.app_rows.get(item.app_ids[0]) if item.app_ids else None
        value = _wage_value(parsed.wage, old.value if old is not None else None)
        body = ReturnInputCreate(
            owner_id=owner,
            kind=ReturnInputKind.WAGE_CERTIFICATE,
            tax_year=tax_year,
            document_id=row.document_id,
            value=value,
            supersedes_id=old.id if old is not None else None,
        )
    else:
        if len(item.app_ids) > 1:
            raise ElsterRefusedError(BELEG_AMBIGUOUS)
        kind = item.values.get("benefit")
        lines = [
            b
            for f in year.inputs.fetched
            if f.owner == item.owner
            for b in f.parsed.benefits
            if b.benefit == kind
        ]
        starts = [b.period_from for b in lines if b.period_from]
        ends = [b.period_to for b in lines if b.period_to]
        old = year.app_rows.get(item.app_ids[0]) if item.app_ids else None
        body = ReturnInputCreate(
            owner_id=owner,
            kind=ReturnInputKind.REPLACEMENT_INCOME,
            tax_year=tax_year,
            document_id=row.document_id,
            value=ReplacementFact(
                benefit=kind,  # type: ignore[arg-type]
                amount=sum((b.amount for b in lines), start=Decimal("0.00")),
                period_from=min(starts) if starts else None,
                period_to=max(ends) if ends else None,
            ),
            supersedes_id=old.id if old is not None else None,
        )
    created = create_input(ctx, body)
    _decision(ctx, beleg_id, "take_over", return_input_id=created.id)


def _take_identity(
    ctx: CommandContext, settings: Settings, store: BlobStore, row: Any, item: BelegItem
) -> None:
    """The master data's differing fields into the owner's identity and the household's
    address (each a new filer_identity row, source elster_stammdaten, naming the original)."""
    parsed = belege.parse(row.beleg_type, read_original(ctx.conn, store, row.document_id))
    master = parsed.master
    if master is None:
        raise ElsterRefusedError(DECISION_NOT_APPLICABLE)
    opened = current_identities(ctx.conn, settings)
    owner_fields = [f for f in item.identity_fields if f in OWNER_MASTER_FIELDS]
    household_fields = [f for f in item.identity_fields if f in HOUSEHOLD_MASTER_FIELDS]
    for subject, subject_id, names in (
        ("owner", row.owner_id, owner_fields),
        ("household", None, household_fields),
    ):
        if not names:
            continue
        found = opened.get((subject, subject_id))
        current = found[1].model_dump(mode="json") if found else {}
        values = {**current, **{n: _plain(getattr(master, n)) for n in names}}
        written = svc.put_identity(
            ctx,
            subject,  # type: ignore[arg-type]
            subject_id,
            values,
            settings=settings,
            source="elster_stammdaten",
            document_id=row.document_id,
        )
        _decision(ctx, row.id, "identity", filer_identity_id=written.id)


def _plain(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    return str(value)
