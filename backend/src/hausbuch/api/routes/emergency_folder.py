"""Emergency Folder (Notfallordner) endpoints: JSON summary, notes update and PDF export."""

from datetime import date, datetime

from fastapi import Response

from hausbuch.schemas.emergency_folder import EmergencyFolderNotesPatch, EmergencyFolderSummary
from hausbuch.services.documents import LOCAL_TIME_ZONE
from hausbuch.services.emergency_folder import (
    get_emergency_folder,
    render_emergency_folder_pdf,
    update_emergency_notes,
)

from ..deps import Cmd, domain_router

router = domain_router()


def _today() -> date:
    return datetime.now(LOCAL_TIME_ZONE).date()


@router.get("/emergency-folder")
def emergency_folder_get(cmd: Cmd) -> EmergencyFolderSummary:
    """Read the workspace's Emergency Folder summary (masked identifiers only)."""
    return cmd.read(get_emergency_folder, _today())


@router.patch("/emergency-folder/notes")
def emergency_folder_notes_patch(
    body: EmergencyFolderNotesPatch, cmd: Cmd
) -> EmergencyFolderSummary:
    """Update optional emergency contacts and storage-location notes; appends one audit event
    naming changed fields only when something actually changed."""
    return cmd.run(
        update_emergency_notes,
        _today(),
        emergency_contacts=body.emergency_contacts,
        emergency_notes=body.emergency_notes,
    )


@router.get(
    "/emergency-folder/pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}, "description": "Emergency folder PDF"}},
)
def emergency_folder_pdf(cmd: Cmd) -> Response:
    """Render and download the German A4 Notfallordner PDF."""
    today = _today()
    summary = cmd.read(get_emergency_folder, today)
    pdf_bytes = render_emergency_folder_pdf(summary)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="Notfallordner_{today.isoformat()}.pdf"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )
