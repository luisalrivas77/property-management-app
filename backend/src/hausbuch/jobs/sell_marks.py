"""The Verkaufsplan's ready marks, recorded after prices land (docs/phases/phase-10.md §7.26 (b),
D372): at the end of the daily price fetch (jobs.fetch_prices, every workspace) and of each
„Jetzt aktualisieren“ run (jobs.refresh_crypto). services.sell_plan.record_marks appends a
coin's `asset.sell_ready` or `asset.sell_unready` event only when its state changed, so a run
that changes nothing writes nothing.

In its own transaction per workspace, after the prices are committed: a failure here never
undoes a price, and is logged by its exception class only (a message can quote data); the next
run records the change.
"""

import logging
from datetime import datetime
from uuid import UUID

from sqlalchemy import Engine

from hausbuch.db.session import workspace_transaction
from hausbuch.services.context import Actor, new_command
from hausbuch.services.documents import LOCAL_TIME_ZONE
from hausbuch.services.sell_plan import record_marks

logger = logging.getLogger("hausbuch.jobs.sell_marks")


def record_sell_marks(
    engine: Engine, workspace_id: UUID, actor: Actor, now: datetime
) -> int | None:
    """The marks that changed in `workspace_id` on the Berlin day of `now`; None on a failure."""
    try:
        with workspace_transaction(engine, workspace_id) as conn:
            ctx = new_command(conn, workspace_id, actor, now=now)
            return record_marks(ctx, now.astimezone(LOCAL_TIME_ZONE).date())
    except Exception as exc:  # noqa: BLE001 - class name only: a message can quote data
        fields = {"event": "sell_marks_failed", "exc_type": type(exc).__name__}
        logger.error("the sell plan's ready marks were not recorded", extra={"fields": fields})
        return None
