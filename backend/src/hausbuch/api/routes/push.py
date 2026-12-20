"""Native Web Push API routes (`Einstellungen › Handy-Push`)."""

from typing import Annotated
from uuid import UUID

from fastapi import Depends, Path, Request, Response

from hausbuch.schemas.api import ErrorKind
from hausbuch.schemas.push import (
    PushConfigResponse,
    PushPreferencesPatch,
    PushPreferencesView,
    PushSubscriptionCreate,
    PushSubscriptionView,
    PushTestResult,
)
from hausbuch.services import push
from hausbuch.services.context import CommandContext
from hausbuch.services.errors import NotFoundError

from ..auth_context import AuthContext, current_auth
from ..deps import Cmd, SettingsDep, domain_router
from ..errors import ApiError

router = domain_router()
PUSH_NOT_CONFIGURED = "push.not_configured"
PUSH_INVALID_SUBSCRIPTION = "push.invalid_subscription"


def _register_cmd(
    ctx: CommandContext, user_id: UUID, body: PushSubscriptionCreate
) -> PushSubscriptionView:
    try:
        return push.register_subscription(ctx.conn, ctx.workspace_id, user_id, body, now=ctx.now)
    except ValueError as exc:
        raise ApiError(
            422,
            ErrorKind.INVALID,
            str(exc),
            code=PUSH_INVALID_SUBSCRIPTION,
            codes=[PUSH_INVALID_SUBSCRIPTION],
        ) from None


def _revoke_cmd(ctx: CommandContext, user_id: UUID, subscription_id: UUID) -> None:
    removed = push.revoke_subscription(ctx.conn, user_id, subscription_id, now=ctx.now)
    if not removed:
        raise NotFoundError("push_subscription", subscription_id)


def _update_preferences_cmd(
    ctx: CommandContext, user_id: UUID, patch: PushPreferencesPatch
) -> PushPreferencesView:
    return push.update_preferences(ctx.conn, ctx.workspace_id, user_id, patch, now=ctx.now)


@router.get("/push/config")
def push_config_get(cmd: Cmd, settings: SettingsDep) -> PushConfigResponse:
    """Return VAPID availability, public key, user's active devices, and preferences."""
    return cmd.read(push.get_push_config, cmd.auth.user_id, settings)


@router.post("/push/subscriptions", status_code=201)
def push_subscription_create(body: PushSubscriptionCreate, cmd: Cmd) -> PushSubscriptionView:
    """Register or refresh the current user's Web Push subscription for this device."""
    return cmd.run(_register_cmd, cmd.auth.user_id, body)


@router.delete("/push/subscriptions/{subscription_id}", status_code=204)
def push_subscription_delete(
    subscription_id: Annotated[UUID, Path()],
    cmd: Cmd,
) -> Response:
    """Revoke one Web Push subscription owned by the current user (404 otherwise)."""
    cmd.run(_revoke_cmd, cmd.auth.user_id, subscription_id)
    return Response(status_code=204)


@router.patch("/push/preferences")
def push_preferences_patch(body: PushPreferencesPatch, cmd: Cmd) -> PushPreferencesView:
    """Update privacy, quiet-hours, or event-category toggles for the current user."""
    return cmd.run(_update_preferences_cmd, cmd.auth.user_id, body)


@router.post("/push/test")
def push_test_send(
    request: Request,
    auth: Annotated[AuthContext, Depends(current_auth)],
    settings: SettingsDep,
) -> PushTestResult:
    """Send an immediate test push outside any DB transaction (503 if VAPID is unset)."""
    if not push.vapid_configured(settings):
        raise ApiError(
            503,
            ErrorKind.INVALID,
            "Push-Benachrichtigungen sind auf diesem Server nicht eingerichtet.",
            code=PUSH_NOT_CONFIGURED,
            codes=[PUSH_NOT_CONFIGURED],
        )
    return push.send_test_push_outside_tx(
        request.app.state.engine,
        auth.workspace_id,
        auth.user_id,
        settings,
    )
