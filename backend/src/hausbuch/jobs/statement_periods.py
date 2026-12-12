"""`fill_statement_periods`: once after the deploy of migration 0072 (phase 10 §7.50 3, D650),
queued by `hausbuch fill-statement-periods`. Every card statement import stored without a
period end gets the one its stored original states (services.statement_periods), so coverage
reads a reconciled statement to the end of its period. It runs in the worker because the stored
originals need the object store, which the operator's computer does not hold. One transaction;
no retry (the command can be run again: a filled import is not read again). A dry run writes
nothing and logs the same counts. Never the model; the log holds counts only.

The kept answers need no warm of their own: the update moves the workspace's data version
(statement_import's row triggers, 0050 and 0062), and the refresh (api/kept_refresh.py) asks
the recorded paths again 30 s after a worker's write, as after any job."""

import logging
from uuid import UUID

from hausbuch.db.session import workspace_transaction
from hausbuch.schemas.enums import ActorType
from hausbuch.services.context import Actor, new_command
from hausbuch.services.statement_periods import PeriodsFilled, fill_statement_periods

from .document_read import JobDeps
from .enqueue import FILL_STATEMENT_PERIODS_TASK

logger = logging.getLogger("hausbuch.jobs.statement_periods")

SYSTEM_ACTOR = Actor(ActorType.SYSTEM, FILL_STATEMENT_PERIODS_TASK)


class _DryRun(Exception):
    """Raised inside the transaction so a dry run rolls back whatever it touched."""


def run_fill_statement_periods(
    deps: JobDeps, *, workspace_id: UUID, dry_run: bool = False
) -> PeriodsFilled:
    result = PeriodsFilled()
    try:
        with workspace_transaction(deps.engine, workspace_id) as conn:
            ctx = new_command(conn, workspace_id, SYSTEM_ACTOR, now=deps.clock())
            result = fill_statement_periods(ctx, deps.blob_store, dry_run=dry_run)
            if dry_run:
                raise _DryRun
    except _DryRun:
        pass
    logger.info(
        "statement periods filled",
        extra={
            "fields": {
                "event": FILL_STATEMENT_PERIODS_TASK,
                "dry_run": dry_run,
                "imports": result.imports,
                "filled": result.filled,
                "no_period": result.no_period,
                "unreadable": result.unreadable,
            }
        },
    )
    return result
