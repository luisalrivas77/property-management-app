"""The workspace's AI health (phase 10 §7.59 4, D668): one `ai_health` row, moved by every
model call's outcome, and read for the bar „KI ist aus“.

`record_outcome` is called from one place, ai.provenance.record_ai_call, which every job runs
for every model request it sent (success or failure), in the transaction that stores the
call's ai_call row. It is one upsert (atomic against a concurrent job of the same workspace:
the streak is counted in SQL, never read and written back) inside its own savepoint, and it
never raises: a health write that fails is rolled back to the savepoint and logged by its
exception class only, and the AI job goes on as if the bar did not exist.

`reset` clears the streak when the workspace's AI key is saved or deleted (the route of
phase 6 D260, services.app_secrets); `ai_off_now` reads the row and applies
rules.ai_health.ai_off.
"""

import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import Connection, func, select, update
from sqlalchemy.dialects.postgresql import insert

from hausbuch.db.tables import ai_health
from hausbuch.rules.ai_health import AiFailureReason, AiHealthState, AiOff, ai_off, failure_reason

if TYPE_CHECKING:  # services.app_secrets imports this module: no SDK import for it
    from hausbuch.ai.client import ModelCallError

logger = logging.getLogger(__name__)


def record_outcome(
    conn: Connection,
    workspace_id: UUID,
    *,
    failure: "ModelCallError | None" = None,
    now: datetime | None = None,
) -> None:
    """A success (`failure` None) or a failed call. `now`
    defaults to the database's clock; tests pass one to build a streak."""
    at = now if now is not None else func.clock_timestamp()
    t = ai_health
    if failure is None:
        values: dict[str, Any] = {
            "workspace_id": workspace_id,
            "last_success_at": at,
            "failures_in_row": 0,
            "failure_reason": None,
            "failing_since": None,
            "updated_at": at,
        }
        stmt = insert(t).values(values)
        stmt = stmt.on_conflict_do_update(
            index_elements=[t.c.workspace_id],
            set_={
                "last_success_at": stmt.excluded.last_success_at,
                "failures_in_row": 0,
                "failure_reason": None,
                "failing_since": None,
                "updated_at": stmt.excluded.updated_at,
            },
        )
    else:
        reason = failure_reason(
            limit=failure.limit, status=failure.status, retryable=failure.retryable
        )
        # Only a terminal failure counts toward the three in a row (D668); a retryable one
        # starts the streak's clock (failing_since) and names the reason, nothing more.
        terminal = 0 if failure.retryable else 1
        values = {
            "workspace_id": workspace_id,
            "last_failure_at": at,
            "failure_reason": reason.value,
            "failures_in_row": terminal,
            "failing_since": at,
            "updated_at": at,
        }
        stmt = insert(t).values(values)
        stmt = stmt.on_conflict_do_update(
            index_elements=[t.c.workspace_id],
            set_={
                "last_failure_at": stmt.excluded.last_failure_at,
                "failure_reason": stmt.excluded.failure_reason,
                "failures_in_row": t.c.failures_in_row + terminal,
                "failing_since": func.coalesce(t.c.failing_since, stmt.excluded.failing_since),
                "updated_at": stmt.excluded.updated_at,
            },
        )
    try:
        with conn.begin_nested():
            conn.execute(stmt)
    except Exception as exc:  # noqa: BLE001 - the bar never breaks a job; class name only
        fields = {"event": "ai_health_write_failed", "exc_type": type(exc).__name__}
        logger.warning("the AI health could not be written", extra={"fields": fields})


def reset(conn: Connection) -> None:
    """Clear the streak of `conn`'s workspace (row-level security): its AI key was saved or
    deleted (services.app_secrets), so the bar goes at once instead of at the next call that
    succeeds. The times of the last success and failure stay. A change of provider (D666,
    Einstellungen › KI › „Anbieter“, with Gemini) is to reset here too."""
    t = ai_health
    conn.execute(
        update(t)
        .where(t.c.failing_since.is_not(None))
        .values(
            failures_in_row=0,
            failure_reason=None,
            failing_since=None,
            updated_at=func.clock_timestamp(),
        )
    )


def read_state(conn: Connection) -> AiHealthState | None:
    """The row of `conn`'s workspace (row-level security), None before the first call."""
    t = ai_health
    row = conn.execute(
        select(t.c.failures_in_row, t.c.failure_reason, t.c.failing_since, t.c.last_failure_at)
    ).first()
    if row is None:
        return None
    return AiHealthState(
        failures_in_row=row.failures_in_row,
        failure_reason=AiFailureReason(row.failure_reason) if row.failure_reason else None,
        failing_since=row.failing_since,
        last_failure_at=row.last_failure_at,
    )


def ai_off_now(conn: Connection) -> AiOff:
    return ai_off(read_state(conn))
