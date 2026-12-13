"""The AI health for the bar „KI ist aus“ (docs/phases/phase-10.md §7.59 4, D668).

GET /ai/health reads the workspace's one `ai_health` row and answers whether the AI is off,
why and since when (rules.ai_health). Never a kept answer (api/kept_answers.py): the row is
outside the data version (migration 0073), so a kept answer would outlive the next call.
"""

from sqlalchemy import Connection

from hausbuch.schemas.api import AiHealthView
from hausbuch.services.ai_health import ai_off_now

from ..deps import Cmd, domain_router

router = domain_router()


@router.get("/ai/health")
def ai_health_get(cmd: Cmd) -> AiHealthView:
    """One row, one primary-key read."""
    return cmd.read(_view)


def _view(conn: Connection) -> AiHealthView:
    state = ai_off_now(conn)
    return AiHealthView(
        off=state.off,
        reason=state.reason.value if state.reason is not None else None,
        since=state.since,
    )
