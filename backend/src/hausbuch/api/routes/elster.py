"""Phase 12 step 3 (docs/phases/phase-12.md §12): filing the joint return through ELSTER.

- GET /elster/status: ERiC on this machine (its release, a beta or not), the form years and
  their mapping's status, the stored certificates (owner, valid until, readable), Person A,
  the notices this member saw, `elster_live`, whether a call runs now.
- PUT /elster/certificate (multipart: `file`, `owner_id`, `pin`): checked once by ERiC with
  the PIN, stored encrypted, the PIN dropped (D691). 422 elster.pin_wrong, pin_locked,
  certificate_invalid, certificate_kind, certificate_expired, certificate_too_large; 409
  elster.unavailable. DELETE /elster/certificate/{owner_id}: 204, 404 when none is stored.
- GET | PUT /elster/identity/{subject}: masked on read (the last three characters of an
  identification number, a tax number or an IBAN), written whole.
- POST /elster/notices/seen; PUT /elster/live (the switch „Echte Abgabe erlauben“); PUT
  /elster/sender (Person A, Q-O433 (a)). The last two are not in §12's list; the screen of
  step 5 needs them.
- GET /tax/{year}/elster/return: the fields by form with their sources, the blockers and
  warnings, the hash, the confirmations, the state. GET …/preview?xml_sha256=: ERiC's preview
  PDF of the newest validation of that XML (beside §12's list, §10 (2) opens it).
- POST …/validate, …/confirm {xml_sha256, role}, …/waive {key}, …/send {xml_sha256, pin,
  test}, …/resolve-unknown {arrived}; GET …/transmissions.

Step 4, the Belegabruf (§11, §12, D698; services/elster_belege): POST
/tax/{year}/elster/belege/permission {owner_id, pin, test, test_email}, …/unlock {owner_id,
code, pin, test}, …/fetch {owner_id, pin, test}, and, beside §12's list, …/permission-list
{owner_id, pin, test} (reads ELSTER's state of the applications: how she approves, whether she
did) and …/decide {beleg_id, decision, return_input_id, benefit} („übernehmen“, „Meinen Wert
behalten“, the master data into the identity); GET …/belege (the permissions, the fetched
certificates, the comparison). No route returns a PIN, the letter's code, a certificate's
bytes or an identification number.

Refusals are 409 with `code` (elster.preview_stale, elster.call_in_flight,
elster.outcome_unknown, elster.already_sent, every blocker in `codes`, …). No route returns
the certificate, a PIN, the Hersteller-ID or an unmasked identification number. The send
route is a plain `def`: it runs in the threadpool to its end even when the browser goes away,
so the finished row is written (§10 (4)).
"""

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import File, Form, Query, Response, UploadFile
from pydantic import SecretStr

from hausbuch.schemas.common import TaxYear
from hausbuch.schemas.elster import (
    ElsterCertificateInfo,
    ElsterConfirmBody,
    ElsterIdentityPut,
    ElsterLivePut,
    ElsterNotice,
    ElsterNoticesBody,
    ElsterResolveBody,
    ElsterReturnView,
    ElsterSendBody,
    ElsterSenderPut,
    ElsterSendResult,
    ElsterStatus,
    ElsterTransmission,
    ElsterWaiveBody,
    FilerIdentityRow,
    IdentitySubject,
)
from hausbuch.schemas.elster_belege import (
    ElsterBelegDecisionBody,
    ElsterBelegeResult,
    ElsterBelegeView,
    ElsterFetchBody,
    ElsterPermissionBody,
    ElsterUnlockBody,
)
from hausbuch.services import elster, elster_belege
from hausbuch.services.documents import LOCAL_TIME_ZONE

from ..commands import Commands
from ..deps import Cmd, SettingsDep, StoreDep, domain_router
from ..limits import too_large
from .documents import INLINE_MEDIA_TYPES, upload_media_type

router = domain_router()


def _today() -> date:
    return datetime.now(LOCAL_TIME_ZONE).date()


def _session(cmd: Commands) -> elster.Session:
    return elster.Session(cmd.engine, cmd.auth.workspace_id, cmd.actor, cmd.request_id)


def _status(cmd: Commands, settings) -> ElsterStatus:
    return cmd.read(elster.status, settings, member=cmd.auth.user_id, today=_today())


# --- Einstellungen › ELSTER ----------------------------------------------------------------


@router.get("/elster/status")
def elster_status(cmd: Cmd, settings: SettingsDep) -> ElsterStatus:
    return _status(cmd, settings)


@router.put("/elster/certificate")
async def elster_certificate_put(
    file: Annotated[UploadFile, File()],
    owner_id: Annotated[UUID, Form()],
    pin: Annotated[SecretStr, Form(min_length=1, max_length=128)],
    cmd: Cmd,
    settings: SettingsDep,
) -> ElsterCertificateInfo:
    from starlette.concurrency import run_in_threadpool

    data = await file.read(elster.MAX_CERTIFICATE_BYTES + 1)

    def work() -> ElsterCertificateInfo:
        checked = elster.check_certificate(data, pin.get_secret_value(), today=_today())
        return cmd.run(elster.store_certificate, owner_id, data, checked, settings=settings)

    return await run_in_threadpool(work)


@router.delete("/elster/certificate/{owner_id}", status_code=204)
def elster_certificate_delete(owner_id: UUID, cmd: Cmd) -> Response:
    cmd.run(elster.delete_certificate, owner_id)
    return Response(status_code=204)


@router.get("/elster/identity/{subject}")
def elster_identity_get(
    subject: IdentitySubject, cmd: Cmd, settings: SettingsDep
) -> list[FilerIdentityRow]:
    return cmd.read(elster.identities, settings, subject)


@router.put("/elster/identity/{subject}")
def elster_identity_put(
    subject: IdentitySubject, body: ElsterIdentityPut, cmd: Cmd, settings: SettingsDep
) -> FilerIdentityRow:
    return cmd.run(
        elster.put_identity,
        subject,
        body.subject_id,
        body.values,
        settings=settings,
        contributors=body.contributors,
    )


@router.post("/elster/notices/seen")
def elster_notices_seen(body: ElsterNoticesBody, cmd: Cmd) -> list[ElsterNotice]:
    return cmd.run(elster.notices_seen, body.notices)


@router.put("/elster/live")
def elster_live_put(body: ElsterLivePut, cmd: Cmd, settings: SettingsDep) -> ElsterStatus:
    cmd.run(elster.set_live, body.enabled)
    return _status(cmd, settings)


@router.put("/elster/sender")
def elster_sender_put(body: ElsterSenderPut, cmd: Cmd, settings: SettingsDep) -> ElsterStatus:
    cmd.run(elster.set_sender, body.owner_id)
    return _status(cmd, settings)


# --- Steuern › Prüfen und abgeben ----------------------------------------------------------


@router.get("/tax/{tax_year}/elster/return")
def elster_return(tax_year: TaxYear, cmd: Cmd, settings: SettingsDep) -> ElsterReturnView:
    return cmd.read(elster.return_view, settings, tax_year, today=_today(), member=cmd.auth.user_id)


@router.get(
    "/tax/{tax_year}/elster/preview",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}, "description": "ERiC's preview"}},
)
def elster_preview(
    tax_year: TaxYear,
    xml_sha256: Annotated[str, Query(pattern=r"^[0-9a-f]{64}$")],
    cmd: Cmd,
    store: StoreDep,
) -> Response:
    data = cmd.read(elster.preview_pdf, store, tax_year, xml_sha256)
    return Response(
        content=data,
        headers={
            "Content-Type": "application/pdf",
            "Content-Disposition": f'inline; filename="ESt_{tax_year}_Vorschau.pdf"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/tax/{tax_year}/elster/validate")
def elster_validate(
    tax_year: TaxYear, cmd: Cmd, settings: SettingsDep, store: StoreDep
) -> ElsterReturnView:
    return elster.validate(_session(cmd), settings, store, tax_year, today=_today())


@router.post("/tax/{tax_year}/elster/confirm")
def elster_confirm(
    tax_year: TaxYear, body: ElsterConfirmBody, cmd: Cmd, settings: SettingsDep
) -> ElsterReturnView:
    return cmd.run(
        elster.confirm,
        tax_year,
        body.xml_sha256,
        body.role,
        body.note,
        settings=settings,
        today=_today(),
    )


@router.post("/tax/{tax_year}/elster/waive")
def elster_waive(
    tax_year: TaxYear, body: ElsterWaiveBody, cmd: Cmd, settings: SettingsDep
) -> ElsterReturnView:
    return cmd.run(elster.waive, tax_year, body.key, settings=settings, today=_today())


@router.post("/tax/{tax_year}/elster/send")
def elster_send(
    tax_year: TaxYear, body: ElsterSendBody, cmd: Cmd, settings: SettingsDep, store: StoreDep
) -> ElsterSendResult:
    return elster.send(
        _session(cmd),
        settings,
        store,
        tax_year,
        xml_sha256=body.xml_sha256,
        pin=body.pin.get_secret_value(),
        test=body.test,
        today=_today(),
    )


@router.post("/tax/{tax_year}/elster/resolve-unknown")
def elster_resolve_unknown(
    tax_year: TaxYear, body: ElsterResolveBody, cmd: Cmd, settings: SettingsDep
) -> ElsterReturnView:
    return cmd.run(
        elster.resolve_unknown, tax_year, body.arrived, settings=settings, today=_today()
    )


@router.post("/tax/{tax_year}/elster/signed-copy")
async def elster_signed_copy(
    tax_year: TaxYear,
    file: Annotated[UploadFile, File()],
    cmd: Cmd,
    settings: SettingsDep,
    store: StoreDep,
) -> ElsterReturnView:
    from starlette.concurrency import run_in_threadpool

    media_type = upload_media_type(file.content_type, INLINE_MEDIA_TYPES)
    data = await file.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise too_large()
    return await run_in_threadpool(
        cmd.run,
        elster.upload_signed_copy,
        store,
        tax_year,
        data=data,
        media_type=media_type,
        filename=file.filename or None,
        settings=settings,
        today=_today(),
    )


@router.get("/tax/{tax_year}/elster/transmissions")
def elster_transmissions(tax_year: TaxYear, cmd: Cmd) -> list[ElsterTransmission]:
    return cmd.read(elster.transmissions, tax_year)


# --- The Belegabruf (step 4, §11) ------------------------------------------------------------


def _belege_call(cmd: Commands, settings, store, tax_year: int, purpose: str, body, **extra):
    return elster_belege.call(
        _session(cmd),
        settings,
        store,
        tax_year,
        purpose,
        body.owner_id,
        body.pin,
        test=body.test,
        today=_today(),
        **extra,
    )


@router.get("/tax/{tax_year}/elster/belege")
def elster_belege_view(
    tax_year: TaxYear, cmd: Cmd, settings: SettingsDep, store: StoreDep
) -> ElsterBelegeView:
    return cmd.read(elster_belege.belege_view, settings, store, tax_year)


@router.post("/tax/{tax_year}/elster/belege/permission")
def elster_belege_permission(
    tax_year: TaxYear,
    body: ElsterPermissionBody,
    cmd: Cmd,
    settings: SettingsDep,
    store: StoreDep,
) -> ElsterBelegeResult:
    return _belege_call(
        cmd, settings, store, tax_year, "permission", body, test_email=body.test_email
    )


@router.post("/tax/{tax_year}/elster/belege/unlock")
def elster_belege_unlock(
    tax_year: TaxYear, body: ElsterUnlockBody, cmd: Cmd, settings: SettingsDep, store: StoreDep
) -> ElsterBelegeResult:
    return _belege_call(cmd, settings, store, tax_year, "unlock", body, code=body.code)


@router.post("/tax/{tax_year}/elster/belege/permission-list")
def elster_belege_permission_list(
    tax_year: TaxYear, body: ElsterFetchBody, cmd: Cmd, settings: SettingsDep, store: StoreDep
) -> ElsterBelegeResult:
    return _belege_call(cmd, settings, store, tax_year, "permission_list", body)


@router.post("/tax/{tax_year}/elster/belege/fetch")
def elster_belege_fetch(
    tax_year: TaxYear, body: ElsterFetchBody, cmd: Cmd, settings: SettingsDep, store: StoreDep
) -> ElsterBelegeResult:
    return _belege_call(cmd, settings, store, tax_year, "fetch", body)


@router.post("/tax/{tax_year}/elster/belege/decide")
def elster_belege_decide(
    tax_year: TaxYear,
    body: ElsterBelegDecisionBody,
    cmd: Cmd,
    settings: SettingsDep,
    store: StoreDep,
) -> ElsterBelegeView:
    cmd.run(
        elster_belege.decide,
        settings,
        store,
        tax_year,
        body.beleg_id,
        body.decision,
        return_input_id=body.return_input_id,
        benefit=body.benefit,
    )
    return cmd.read(elster_belege.belege_view, settings, store, tax_year)
