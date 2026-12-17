"""Daily job to refresh Deutsche Bundesbank MFI mortgage rates for due workspaces.

Runs daily at 06:20 UTC (after fetch_reference_returns at 06:15). Downloads the 3 Bundesbank
CSVs once per run outside any DB transaction and upserts them into each due workspace.
"""

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

from hausbuch.auth.lookup import provisioned_workspace_ids
from hausbuch.db.session import workspace_transaction
from hausbuch.services import property_purchase as P
from hausbuch.services.documents import LOCAL_TIME_ZONE
from hausbuch.services.prices.http import Fetch, SourceError, urllib_fetch

from .document_read import JobDeps

FETCH_MORTGAGE_RATES_TASK = P.FETCH_TASK
MORTGAGE_RATES_LOCK = P.LOCK
FETCH_MORTGAGE_RATES_CRON = "20 6 * * *"

logger = logging.getLogger("hausbuch.jobs.fetch_mortgage_rates")


@dataclass
class MortgageRatesJobResult:
    due: int = 0
    stored: int = 0
    failed_workspaces: int = 0
    error: str | None = None
    status: int | None = None


def run_fetch_mortgage_rates(
    deps: JobDeps, *, fetch: Fetch = urllib_fetch, workspace_ids: Iterable[UUID] | None = None
) -> MortgageRatesJobResult:
    """Fetch Deutsche Bundesbank rates once and store into due workspaces; never crashes worker."""
    now = deps.clock()
    today = now.astimezone(LOCAL_TIME_ZONE).date()
    result = MortgageRatesJobResult()
    ids = provisioned_workspace_ids(deps.engine) if workspace_ids is None else workspace_ids
    due: list[UUID] = []
    for ws in sorted(set(ids)):
        try:
            with workspace_transaction(deps.engine, ws) as conn:
                if P.mortgage_rates_due(conn, today, now=now):
                    due.append(ws)
        except Exception as exc:  # noqa: BLE001 - one workspace never stops the others
            result.failed_workspaces += 1
            logger.warning("%s: a workspace failed (%s)", P.FETCH_TASK, type(exc).__name__)
    result.due = len(due)
    if due:
        try:
            parsed = P.download_mortgage_rates(fetch=fetch)
        except SourceError as exc:
            result.error, result.status = exc.kind, exc.status
            logger.warning(
                "%s: download failed (%s, status %s)", P.FETCH_TASK, exc.kind, exc.status
            )
            due = []
    for ws in due:
        try:
            with workspace_transaction(deps.engine, ws) as conn:
                P.store_mortgage_rates(conn, ws, parsed, now=now)
            result.stored += 1
        except Exception as exc:  # noqa: BLE001 - one workspace never stops the others
            result.failed_workspaces += 1
            logger.warning("%s: a workspace failed (%s)", P.FETCH_TASK, type(exc).__name__)
    logger.info(
        "%s: %d due, %d stored, %d failed",
        P.FETCH_TASK,
        result.due,
        result.stored,
        result.failed_workspaces,
    )
    return result
