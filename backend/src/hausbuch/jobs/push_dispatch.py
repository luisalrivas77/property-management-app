"""Periodic background job dispatching native Web Push notifications every 15 minutes."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

from hausbuch.auth.lookup import provisioned_workspace_ids
from hausbuch.db.session import workspace_transaction
from hausbuch.services.documents import LOCAL_TIME_ZONE
from hausbuch.services.prices.http import Fetch, urllib_fetch
from hausbuch.services.push import vapid_configured
from hausbuch.services.push_events import deliver_due_pushes, queue_candidates_for_workspace

from .document_read import JobDeps

PUSH_DISPATCH_TASK = "push_dispatch"
PUSH_DISPATCH_CRON = "*/15 * * * *"
PUSH_DISPATCH_LOCK = "push:dispatch"

logger = logging.getLogger("hausbuch.jobs.push_dispatch")


@dataclass
class PushDispatchJobResult:
    status: str
    workspaces: int = 0
    queued: int = 0
    sent: int = 0
    failed: int = 0
    skipped: int = 0
    revoked: int = 0
    failed_workspaces: int = 0


def run_push_dispatch(
    deps: JobDeps,
    *,
    fetch: Fetch = urllib_fetch,
    workspace_ids: Iterable[UUID] | None = None,
) -> PushDispatchJobResult:
    """Queue due push events and deliver pending pushes outside DB transactions."""
    if not vapid_configured(deps.settings):
        return PushDispatchJobResult(status="not_configured")

    now = deps.clock()
    today = now.astimezone(LOCAL_TIME_ZONE).date()
    ids = provisioned_workspace_ids(deps.engine) if workspace_ids is None else list(workspace_ids)
    result = PushDispatchJobResult(status="done")

    active_ws: list[UUID] = []
    for ws_id in sorted(set(ids)):
        try:
            with workspace_transaction(deps.engine, ws_id) as conn:
                queued = queue_candidates_for_workspace(conn, ws_id, today, now)
            result.workspaces += 1
            result.queued += queued
            active_ws.append(ws_id)
        except Exception as exc:  # noqa: BLE001 - one workspace never stops the others
            result.failed_workspaces += 1
            logger.warning("%s: queue failed (%s)", PUSH_DISPATCH_TASK, type(exc).__name__)

    if active_ws:
        dispatch = deliver_due_pushes(
            deps.engine,
            deps.settings,
            now=now,
            workspace_ids=active_ws,
            fetch=fetch,
        )
        result.sent = dispatch.sent
        result.failed = dispatch.failed
        result.skipped = dispatch.skipped
        result.revoked = dispatch.revoked

    logger.info(
        "%s: %d ws, %d queued, %d sent, %d failed, %d skipped, %d revoked, %d err",
        PUSH_DISPATCH_TASK,
        result.workspaces,
        result.queued,
        result.sent,
        result.failed,
        result.skipped,
        result.revoked,
        result.failed_workspaces,
    )
    return result
