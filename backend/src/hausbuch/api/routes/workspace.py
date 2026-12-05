"""The workspace's settings (docs/phases/phase-2.md D16, D26, D42; phase-5.md D123).

GET returns the three switches; PATCH sets the ones sent and appends one
workspace.settings_changed event when anything changed. Any signed-in member of the workspace
may change them. Both also say whether reminder emails can be sent at all
(`reminder_emails_available`: the Transactional Email settings are present), so the page can
say when the switch has no effect yet. Phase 6 D168: switching `ai_private_accounts` on
records the member's consent; POST /workspace/settings/ai-consent records the other member's.
"""

from sqlalchemy import Connection

from hausbuch.schemas.api import WorkspaceSettings, WorkspaceSettingsPatch
from hausbuch.services import mail
from hausbuch.services.workspace_settings import (
    get_settings,
    record_ai_consent,
    update_settings,
)
from hausbuch.settings import Settings

from ..commands import Commands
from ..deps import Cmd, SettingsDep, domain_router

router = domain_router()


@router.get("/workspace/settings")
def workspace_settings_get(cmd: Cmd, settings: SettingsDep) -> WorkspaceSettings:
    """The settings and the mail flag in one transaction (phase 10 §7.23 (b), D351)."""
    return cmd.read(_settings_with_availability, settings)


def _settings_with_availability(conn: Connection, settings: Settings) -> WorkspaceSettings:
    return _with_availability(get_settings(conn), mail.available(conn, settings))


@router.patch("/workspace/settings")
def workspace_settings_update(
    body: WorkspaceSettingsPatch, cmd: Cmd, settings: SettingsDep
) -> WorkspaceSettings:
    """Only the settings sent change; a patch that changes nothing writes no event."""
    return _with_availability(cmd.run(update_settings, **body.changes()), _available(cmd, settings))


@router.post("/workspace/settings/ai-consent")
def workspace_ai_consent(cmd: Cmd, settings: SettingsDep) -> WorkspaceSettings:
    """The signed-in member's own consent to `ai_private_accounts` (phase 6 D168); the switch
    takes effect once two members have consented since it was switched on."""
    return _with_availability(cmd.run(record_ai_consent), _available(cmd, settings))


def _with_availability(current: WorkspaceSettings, available: bool) -> WorkspaceSettings:
    return current.model_copy(update={"reminder_emails_available": available})


def _available(cmd: Commands, settings: Settings) -> bool:
    """The workspace's resolved Transactional Email settings (phase 6 D260)."""
    return cmd.read(mail.available, settings)
