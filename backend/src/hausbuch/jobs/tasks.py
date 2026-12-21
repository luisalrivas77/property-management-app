"""Procrastinate task registration (phase-2.md §5.1).

Tasks are registered on an App by register_tasks, so the worker's app (async connector, opened)
knows them; enqueueing goes through configure_task by name (jobs/enqueue.py) and needs no
registration. Task arguments are JSON: ids travel as strings.

The task gets the process's JobDeps from the worker's additional_context, and the attempt
number from its job (0 on the first run). Retrying is decided by run_document_read, which
raises RetryLater; the strategy below only turns that into Procrastinate's retry.
"""

import functools
import inspect
from collections.abc import Callable
from typing import Any
from uuid import UUID

import procrastinate
from procrastinate.job_context import JobContext
from procrastinate.jobs import Job
from procrastinate.retry import BaseRetryStrategy, RetryDecision

from hausbuch.schemas.tax import TaxExportKind

from .bank_sync_schedule import SCHEDULE_CRON, SCHEDULE_LOCK, SCHEDULE_TASK
from .deduction_flag import run_flag
from .document_read import TASK_NAME, JobDeps, RetryLater, run_document_read
from .enqueue import (
    BANK_SYNC_TASK,
    EXPLAIN_PLAN_TASK,
    FILL_STATEMENT_PERIODS_TASK,
    FLAG_LOCK,
    FLAG_TASK,
    FOLLOW_ACCOUNTS_TASK,
    JUDGE_DUE_TASK,
    JUDGE_LOCK,
    JUDGE_TASK,
    MATCH_IMPORT_TASK,
    MATCH_TRANSACTION_TASK,
    NAME_LOCK,
    NAME_TASK,
    REMATCH_TASK,
    REMATCH_WAITING_TASK,
    REPAIR_SOLANA_LAMPORTS_TASK,
    TAX_EXPORT_TASK,
    WARM_NOW_TASK,
)
from .explain_plan import run_explain_plan
from .fetch_mortgage_rates import (
    FETCH_MORTGAGE_RATES_CRON,
    FETCH_MORTGAGE_RATES_TASK,
    MORTGAGE_RATES_LOCK,
    run_fetch_mortgage_rates,
)
from .fetch_prices import FETCH_PRICES_CRON, FETCH_PRICES_LOCK, FETCH_PRICES_TASK
from .fetch_reference_returns import (
    FETCH_REFERENCE_CRON,
    FETCH_REFERENCE_TASK,
    REFERENCE_LOCK,
    REFRESH_REFERENCE_TASK,
    run_fetch_reference_returns,
    run_refresh_reference_returns,
)
from .follow_accounts import run_follow_accounts
from .health_daily import HEALTH_DAILY_CRON, HEALTH_DAILY_LOCK, HEALTH_DAILY_TASK
from .inbound_mail import POLL_CRON, POLL_LOCK, POLL_TASK, run_poll_inbox
from .judge import JUDGE_DAILY_CRON, JUDGE_DAILY_TASK, run_judge, run_judge_daily
from .kept_answers import (
    CHECK_CRON,
    CHECK_LOCK,
    CHECK_TASK,
    WARM_CRON,
    WARM_LOCK,
    WARM_TASK,
    run_check,
    run_warm_now,
)
from .lamports_repair import run_repair_solana_lamports
from .matching import (
    run_match_import,
    run_match_transaction,
    run_rematch_on_evidence,
    run_rematch_waiting,
)
from .month_end import MONTH_END_CRON, MONTH_END_LOCK, MONTH_END_TASK
from .morning import (
    GATE_LOCK,
    GATE_TASK,
    run_bank_sync_step,
    run_gate,
    run_health_step,
    run_month_end_step,
    run_prices_step,
    run_schedule_step,
    run_wallet_retry_step,
    run_wallets_step,
    run_warm_step,
)
from .notify import NOTIFY_CRON, NOTIFY_LOCK, NOTIFY_TASK, run_send_reminders
from .payee_names import NAME_DAILY_CRON, NAME_DAILY_TASK, run_names, run_names_daily
from .push_dispatch import (
    PUSH_DISPATCH_CRON,
    PUSH_DISPATCH_LOCK,
    PUSH_DISPATCH_TASK,
    run_push_dispatch,
)
from .refresh_crypto import REFRESH_CRYPTO_LOCK, REFRESH_CRYPTO_TASK, run_refresh_crypto
from .scrub import SCRUB_CRON, SCRUB_TASK, run_scrub_proposals
from .statement_periods import run_fill_statement_periods
from .sync_wallets import (
    SYNC_WALLET_TASK,
    SYNC_WALLETS_CRON,
    SYNC_WALLETS_FOLLOW_TASK,
    SYNC_WALLETS_LOCK,
    SYNC_WALLETS_RETRY_TASK,
    SYNC_WALLETS_TASK,
    run_sync_wallet,
    run_sync_wallets_follow,
)
from .tax_export import run_tax_export

DEPS_KEY = "hausbuch_deps"


class RetryWhenAsked(BaseRetryStrategy):
    """Retry exactly when the task raised RetryLater, after its wait."""

    def get_retry_decision(self, *, exception: BaseException, job: Job) -> RetryDecision | None:
        if isinstance(exception, RetryLater):
            return RetryDecision(retry_in={"seconds": exception.wait_s})
        return None


def document_read(
    context: JobContext,
    *,
    workspace_id: str,
    document_id: str,
    proposal_id: str,
) -> None:
    deps: JobDeps = context.additional_context[DEPS_KEY]
    assert context.job is not None
    run_document_read(
        deps,
        workspace_id=UUID(workspace_id),
        document_id=UUID(document_id),
        proposal_id=UUID(proposal_id),
        attempt=context.job.attempts,
    )


def match_import(context: JobContext, *, workspace_id: str, import_id: str) -> None:
    deps: JobDeps = context.additional_context[DEPS_KEY]
    assert context.job is not None
    run_match_import(
        deps,
        workspace_id=UUID(workspace_id),
        import_id=UUID(import_id),
        attempt=context.job.attempts,
    )


def match_transaction(
    context: JobContext,
    *,
    workspace_id: str,
    transaction_id: str,
    reask: str = "",
    resort: str = "",
) -> None:
    """`reask` ("1"): the one-off re-ask of a proposed private line (reask_household); a job
    queued before it existed carries none. `resort` ("1"): the one-off re-sort of a line in a
    group's fallback into the subcategories (services.household_resort)."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    assert context.job is not None
    run_match_transaction(
        deps,
        workspace_id=UUID(workspace_id),
        transaction_id=UUID(transaction_id),
        attempt=context.job.attempts,
        reask=reask == "1",
        resort=resort == "1",
    )


def rematch_on_evidence(context: JobContext, *, workspace_id: str, document_id: str) -> None:
    deps: JobDeps = context.additional_context[DEPS_KEY]
    assert context.job is not None
    run_rematch_on_evidence(
        deps,
        workspace_id=UUID(workspace_id),
        document_id=UUID(document_id),
        attempt=context.job.attempts,
    )


def rematch_waiting(context: JobContext, *, workspace_id: str, trigger: str) -> None:
    deps: JobDeps = context.additional_context[DEPS_KEY]
    assert context.job is not None
    run_rematch_waiting(
        deps,
        workspace_id=UUID(workspace_id),
        trigger=trigger,
        attempt=context.job.attempts,
    )


def follow_accounts(context: JobContext, *, workspace_id: str) -> None:
    """Once after the deploy of 14 Nov 2026 (`hausbuch follow-accounts`); no retry."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_follow_accounts(deps, workspace_id=UUID(workspace_id))


def explain_plan(
    context: JobContext, *, workspace_id: str, scenario_id: str, requested_by: str
) -> None:
    """The household plan's explanation (phase 9 D257); no retry: every outcome is stored."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_explain_plan(
        deps,
        workspace_id=UUID(workspace_id),
        scenario_id=UUID(scenario_id) if scenario_id else None,
        requested_by=UUID(requested_by) if requested_by else None,
    )


def repair_solana_lamports(context: JobContext, *, workspace_id: str, dry_run: str) -> None:
    """Once after the deploy of 18 Nov 2026 (`hausbuch repair-solana-lamports`); no retry."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_repair_solana_lamports(deps, workspace_id=UUID(workspace_id), dry_run=dry_run == "yes")


def fill_statement_periods(context: JobContext, *, workspace_id: str, dry_run: str) -> None:
    """Once after the deploy of 0072 (`hausbuch fill-statement-periods`, phase 10 D650); no
    retry."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_fill_statement_periods(deps, workspace_id=UUID(workspace_id), dry_run=dry_run == "yes")


def tax_export(
    context: JobContext,
    *,
    workspace_id: str,
    export_id: str,
    property_id: str,
    tax_year: str,
    kind: str,
    created_by: str,
    owner_id: str = "",
) -> None:
    """`owner_id` defaults to "" for a job queued before phase 4b, which named a property."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    assert context.job is not None
    run_tax_export(
        deps,
        workspace_id=UUID(workspace_id),
        export_id=UUID(export_id),
        property_id=UUID(property_id) if property_id else None,
        owner_id=UUID(owner_id) if owner_id else None,
        tax_year=int(tax_year),
        kind=TaxExportKind(kind),
        created_by=UUID(created_by) if created_by else None,
        attempt=context.job.attempts,
    )


def _job_id(context: JobContext) -> int | None:
    return None if context.job is None else context.job.id


def bank_sync(context: JobContext, *, workspace_id: str, sync_id: str) -> None:
    """Phase 5 §4.3: one FinTS run. Retried (RetryLater) only for bank.unreachable. Once its
    row has ended it queues the morning gate (jobs.morning)."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    assert context.job is not None
    run_bank_sync_step(
        deps,
        workspace_id=UUID(workspace_id),
        sync_id=UUID(sync_id),
        attempt=context.job.attempts,
    )


def scrub_proposals(context: JobContext, *, timestamp: int) -> None:
    """D19/D41, daily. `timestamp` is the scheduled time Procrastinate's periodic deferrer
    passes; the cutoff uses the process clock (deps.clock) instead."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_scrub_proposals(deps)


def poll_inbox(context: JobContext, *, timestamp: int) -> None:
    """D121, every ten minutes: email-in from the household's Gmail label. Off (returns at
    once) until the four HAUSBUCH_INBOX_* values are set."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_poll_inbox(deps)


def send_reminders(context: JobContext, *, timestamp: int) -> None:
    """D123, daily at 06:00: the reminder digest to each member of a workspace whose
    reminder_emails switch is on. Off (one log line) until the HAUSBUCH_TEM_* values are set."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_send_reminders(deps)


def bank_sync_scheduled(context: JobContext, *, timestamp: int) -> None:
    """D120, daily at 06:30: one scheduled bank_sync per account whose connection has
    auto_sync on. Off (one log line) until the FinTS PIN and product id are set. Then the
    morning gate (jobs.morning)."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_schedule_step(deps, job_id=_job_id(context))


def fetch_prices(context: JobContext, *, timestamp: int) -> None:
    """D167 (3): the ECB rates, then the held coins' and ETFs' prices for every workspace.
    CoinGecko only with HAUSBUCH_COINGECKO_KEY; Kraken and the rest without. Queued after
    the morning wallet run (jobs.morning), 07:30 the clock's fallback; once a day."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_prices_step(deps, job_id=_job_id(context))


def morning_gate(context: JobContext, *, timestamp: int, finished: str = "") -> None:
    """jobs.morning: queue today's month_end once the prices and the morning's bank runs
    have ended. `finished`: the job id of the finisher that queued it."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_gate(deps, finished=int(finished) if finished else None)


def month_end(context: JobContext, *, timestamp: int) -> None:
    """D167 (5): the previous month-end's net worth stored once per workspace (a month-end
    that has a run already is left alone), on the 1st only. Queued by the morning gate;
    08:00 on the 1st the clock's fallback. Then health_daily."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_month_end_step(deps, job_id=_job_id(context))


def judge_spending(context: JobContext, *, workspace_id: str, allocation_id: str) -> None:
    """Phase 10 §7.18 (e): „wieder automatisch erkennen“ asks the model about one payment
    again (jobs.judge)."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_judge(deps, workspace_id=UUID(workspace_id), only=[UUID(allocation_id)], again=True)


def judge_spending_due(context: JobContext, *, workspace_id: str) -> None:
    """Phase 10 §7.18 (e) 1: queued when a household spending line is confirmed; the
    workspace's payments not asked yet, at most 200, oldest first (jobs.judge)."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_judge(deps, workspace_id=UUID(workspace_id))


def judge_spending_daily(context: JobContext, *, timestamp: int) -> None:
    """Phase 10 §7.18 (e), daily at 08:45: the payments not asked yet, at most 200 per
    workspace, oldest first (jobs.judge)."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_judge_daily(deps)


def name_payees(context: JobContext, *, workspace_id: str, rename_ai: str = "false") -> None:
    """Phase 10 §7.55 3, D660: queued when a household spending line is confirmed, or by
    `hausbuch payee-names`; the workspace's payees without a name (jobs.payee_names).
    `rename_ai` "true" (D670, `--rename-ai`) asks the AI-named payees again too."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_names(deps, workspace_id=UUID(workspace_id), rename_ai=rename_ai == "true")


def flag_deductions(context: JobContext, *, workspace_id: str) -> None:
    """Phase 11 §6.2, D684: queued when a private debit is confirmed (after each import) or by
    the button „Absetzbares suchen“; the private lines not yet seen go to the model
    (jobs.deduction_flag)."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_flag(deps, workspace_id=UUID(workspace_id))


def name_payees_daily(context: JobContext, *, timestamp: int) -> None:
    """Phase 10 §7.55 3, D660, daily at 08:50: the payees without a name, at most 200 per
    workspace (jobs.payee_names)."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_names_daily(deps)


def health_daily(context: JobContext, *, timestamp: int) -> None:
    """Phase 9 §11.5: a health_snapshot for every closed month with a month-end run and no
    snapshot yet, per workspace. Queued after month_end; 08:30 the clock's fallback."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_health_step(deps, job_id=_job_id(context))


async def warm_kept_answers(context: JobContext, *, timestamp: int) -> None:
    """Phase 10 §7.4: the kept routes of Übersicht and Zu prüfen asked once per enrolled
    member, on the API's event loop. Queued after health_daily; 09:00 the clock's fallback."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    await run_warm_step(deps, job_id=_job_id(context))


async def warm_kept_answers_now(context: JobContext, *, workspace_id: str) -> None:
    """Phase 10 §7.20 (c): `hausbuch warm-kept`, the workspace's whole warm now; no retry."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    await run_warm_now(deps, UUID(workspace_id))


async def check_kept_answers(context: JobContext, *, timestamp: int) -> None:
    """Phase 10 §7.4, daily at 15:00: one kept answer recomputed and compared."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    await run_check(deps)


def sync_wallets(context: JobContext, *, timestamp: int) -> None:
    """Phase 7 D182 (1), daily at 06:30: every active wallet address, oldest sync first;
    then the one retry or the price fetch (jobs.morning)."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_wallets_step(deps)


def sync_wallets_retry(context: JobContext, *, timestamp: int, addresses: list[str]) -> None:
    """The morning run's one retry of the addresses that failed with wallet.source_failed;
    then the price fetch."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_wallet_retry_step(deps, addresses)


def sync_wallet(context: JobContext, *, workspace_id: str, account_id: str) -> None:
    """„Jetzt abrufen“ on a wallet's page: that wallet's addresses."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_sync_wallet(deps, workspace_id=UUID(workspace_id), account_id=UUID(account_id))


def sync_wallets_follow(context: JobContext, *, workspace_id: str) -> None:
    """Phase 10 §7.53, D656: the workspace's wallets read again 30 minutes after an exchange
    withdrawal was still open; queued again while one stays open and under 6 hours old."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_sync_wallets_follow(deps, workspace_id=UUID(workspace_id))


def refresh_crypto(context: JobContext, *, workspace_id: str) -> None:
    """Phase 10 D291, „Jetzt aktualisieren“: the household's wallets read again, then a
    current price for every held coin."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    assert context.job is not None
    run_refresh_crypto(deps, workspace_id=UUID(workspace_id), job_id=context.job.id)


def fetch_reference_returns(context: JobContext, *, timestamp: int) -> None:
    """Phase 10 §7.11 (c) 3, daily at 06:15: the funds series downloaded for every workspace
    whose newest download is due (services.reference_returns.due)."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_fetch_reference_returns(deps)


def refresh_reference_returns(context: JobContext, *, workspace_id: str) -> None:
    """POST /household-goal/reference-returns/refresh: the funds series downloaded again for
    one workspace, due or not."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_refresh_reference_returns(deps, workspace_id=UUID(workspace_id))


def fetch_mortgage_rates(context: JobContext, *, timestamp: int) -> None:
    """Build 2, daily at 06:20 UTC: Deutsche Bundesbank mortgage rates for due workspaces."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_fetch_mortgage_rates(deps)


def push_dispatch(context: JobContext, *, timestamp: int) -> None:
    """Every 15 min: queue and send due native Web Push notifications (no-op without VAPID)."""
    deps: JobDeps = context.additional_context[DEPS_KEY]
    run_push_dispatch(deps)


def register_tasks(app: procrastinate.App) -> procrastinate.App:
    """The queued tasks, plus scrub_proposals as a periodic task: the worker's periodic
    deferrer queues it at SCRUB_CRON. Procrastinate skips a schedule missed by more than
    10 minutes (a worker that was down at 03:15), so that day's scrub moves to the next day;
    the API container runs at min-scale 1, so that is rare and only delays a scrub."""
    retry = RetryWhenAsked()
    app.task(name=TASK_NAME, pass_context=True, retry=retry)(document_read)
    app.task(name=MATCH_IMPORT_TASK, pass_context=True, retry=retry)(match_import)
    app.task(name=MATCH_TRANSACTION_TASK, pass_context=True, retry=retry)(match_transaction)
    app.task(name=REMATCH_TASK, pass_context=True, retry=retry)(rematch_on_evidence)
    app.task(name=REMATCH_WAITING_TASK, pass_context=True, retry=retry)(rematch_waiting)
    app.task(name=TAX_EXPORT_TASK, pass_context=True, retry=retry)(tax_export)
    app.task(name=BANK_SYNC_TASK, pass_context=True, retry=retry)(bank_sync)
    # No retry: `hausbuch follow-accounts` can be run again; what it did no longer waits.
    app.task(name=FOLLOW_ACCOUNTS_TASK, pass_context=True)(follow_accounts)
    # No retry: `hausbuch repair-solana-lamports` can be run again; a corrected group stays.
    app.task(name=REPAIR_SOLANA_LAMPORTS_TASK, pass_context=True)(repair_solana_lamports)
    # No retry: `hausbuch fill-statement-periods` can be run again; a filled import is not read.
    app.task(name=FILL_STATEMENT_PERIODS_TASK, pass_context=True)(fill_statement_periods)
    # No retry: a failed or refused call ends in the template row (D257); „Neu erklären“ asks
    # again. Procrastinate's lock (enqueue.explain_lock) runs one explanation at a time.
    app.task(name=EXPLAIN_PLAN_TASK, pass_context=True)(explain_plan)
    # No retry: a failed scrub runs again the next day. No queueing lock (jobs/enqueue.py
    # says why); Procrastinate's periodic_defers table already defers one job per schedule
    # however many instances run a deferrer, and a duplicate run would scrub nothing.
    scrub = app.task(name=SCRUB_TASK, pass_context=True)(scrub_proposals)
    app.periodic(cron=SCRUB_CRON, periodic_id=SCRUB_TASK)(scrub)
    # No retry: the next poll is ten minutes away. The lock keeps one poll at a time when a
    # slow one is still running at the next tick.
    poll = app.task(name=POLL_TASK, pass_context=True, lock=POLL_LOCK)(poll_inbox)
    app.periodic(cron=POLL_CRON, periodic_id=POLL_TASK)(poll)
    # No retry: a failed mail is retried by the next day's run (D123, up to three attempts).
    # lock= is Procrastinate's lock (one running send_reminders job at a time, a second waits),
    # not a queueing lock; each workspace is also sent under an advisory lock (jobs/notify.py),
    # so not even a run outside the worker can send a digest twice.
    notify = app.task(name=NOTIFY_TASK, pass_context=True, lock=NOTIFY_LOCK)(send_reminders)
    app.periodic(cron=NOTIFY_CRON, periodic_id=NOTIFY_TASK)(notify)
    # No retry: the runs it queues are bank_sync jobs with their own retry, and a missed day
    # is the next day's. lock= keeps one running job at a time; each account is queued under
    # its account row's lock, and a live run is never queued twice (services.bank_sync).
    schedule = app.task(name=SCHEDULE_TASK, pass_context=True, lock=SCHEDULE_LOCK)(
        bank_sync_scheduled
    )
    app.periodic(cron=SCHEDULE_CRON, periodic_id=SCHEDULE_TASK)(schedule)
    # No retry: a failed source asks again the next day (D174's card after seven days).
    # lock= keeps one run at a time; a price row is unique per asset, day and source.
    prices = app.task(name=FETCH_PRICES_TASK, pass_context=True, lock=FETCH_PRICES_LOCK)(
        fetch_prices
    )
    app.periodic(cron=FETCH_PRICES_CRON, periodic_id=FETCH_PRICES_TASK)(prices)
    # No retry: „Monatsabschluss festhalten“ stores a month-end by hand. lock= keeps one run at
    # a time; each capture takes its workspace's advisory lock and writes only a missing one.
    worth = app.task(name=MONTH_END_TASK, pass_context=True, lock=MONTH_END_LOCK)(month_end)
    app.periodic(cron=MONTH_END_CRON, periodic_id=MONTH_END_TASK)(worth)
    # No retry: a month not stored today is stored by the next day's run. lock= keeps one run
    # at a time; each workspace's writes take its advisory lock and store only a missing month.
    figures = app.task(name=HEALTH_DAILY_TASK, pass_context=True, lock=HEALTH_DAILY_LOCK)(
        health_daily
    )
    app.periodic(cron=HEALTH_DAILY_CRON, periodic_id=HEALTH_DAILY_TASK)(figures)
    # No retry for either: a payment not judged today is asked by the next day's run; „wieder
    # automatisch erkennen“ can be pressed again. One lock, so no payment is asked twice at once.
    judge = app.task(name=JUDGE_DAILY_TASK, pass_context=True, lock=JUDGE_LOCK)(
        judge_spending_daily
    )
    app.periodic(cron=JUDGE_DAILY_CRON, periodic_id=JUDGE_DAILY_TASK)(judge)
    app.task(name=JUDGE_TASK, pass_context=True, lock=JUDGE_LOCK)(judge_spending)
    app.task(name=JUDGE_DUE_TASK, pass_context=True, lock=JUDGE_LOCK)(judge_spending_due)
    # D660, the same way: a payee not named today is asked by the next day's run
    names = app.task(name=NAME_DAILY_TASK, pass_context=True, lock=NAME_LOCK)(name_payees_daily)
    app.periodic(cron=NAME_DAILY_CRON, periodic_id=NAME_DAILY_TASK)(names)
    app.task(name=NAME_TASK, pass_context=True, lock=NAME_LOCK)(name_payees)
    app.task(name=FLAG_TASK, pass_context=True, lock=FLAG_LOCK)(flag_deductions)
    warm = app.task(name=WARM_TASK, pass_context=True, lock=WARM_LOCK)(warm_kept_answers)
    app.periodic(cron=WARM_CRON, periodic_id=WARM_TASK)(warm)
    app.task(name=WARM_NOW_TASK, pass_context=True, lock=WARM_LOCK)(warm_kept_answers_now)
    check = app.task(name=CHECK_TASK, pass_context=True, lock=CHECK_LOCK)(check_kept_answers)
    app.periodic(cron=CHECK_CRON, periodic_id=CHECK_TASK)(check)
    # No retry here: the morning run queues its own one retry (sync_wallets_retry). One lock
    # for the daily run, its retry and „Jetzt abrufen“, so no address is read twice at once.
    wallets = app.task(name=SYNC_WALLETS_TASK, pass_context=True, lock=SYNC_WALLETS_LOCK)(
        sync_wallets
    )
    app.periodic(cron=SYNC_WALLETS_CRON, periodic_id=SYNC_WALLETS_TASK)(wallets)
    app.task(name=SYNC_WALLET_TASK, pass_context=True, lock=SYNC_WALLETS_LOCK)(sync_wallet)
    # No retry: the next sync's relink or import asks again. No queueing lock (enqueue_follow
    # says why: the stalled-job sweep's retry could stick on it). The wallets' lock, below the
    # retry's priority (FOLLOW_PRIORITY), so a waiting follow-up holds back no other wallet job.
    app.task(name=SYNC_WALLETS_FOLLOW_TASK, pass_context=True, lock=SYNC_WALLETS_LOCK)(
        sync_wallets_follow
    )
    # No retry: the household presses again. The wallet syncs' lock (D291).
    app.task(name=REFRESH_CRYPTO_TASK, pass_context=True, lock=REFRESH_CRYPTO_LOCK)(refresh_crypto)
    # No retry for either: a failed download stores nothing and the next day's run asks again
    # (a refresh: the household presses again). One lock, so the two never write at once.
    reference = app.task(name=FETCH_REFERENCE_TASK, pass_context=True, lock=REFERENCE_LOCK)(
        fetch_reference_returns
    )
    app.periodic(cron=FETCH_REFERENCE_CRON, periodic_id=FETCH_REFERENCE_TASK)(reference)
    app.task(name=REFRESH_REFERENCE_TASK, pass_context=True, lock=REFERENCE_LOCK)(
        refresh_reference_returns
    )
    # Build 2: Deutsche Bundesbank mortgage rates, daily at 06:20 UTC (no retry: next day retries).
    mortgage_rates = app.task(
        name=FETCH_MORTGAGE_RATES_TASK, pass_context=True, lock=MORTGAGE_RATES_LOCK
    )(fetch_mortgage_rates)
    app.periodic(cron=FETCH_MORTGAGE_RATES_CRON, periodic_id=FETCH_MORTGAGE_RATES_TASK)(
        mortgage_rates
    )
    # Native Web Push dispatch every 15 min (no retry: next tick handles retries up to 3 attempts).
    push_job = app.task(name=PUSH_DISPATCH_TASK, pass_context=True, lock=PUSH_DISPATCH_LOCK)(
        push_dispatch
    )
    app.periodic(cron=PUSH_DISPATCH_CRON, periodic_id=PUSH_DISPATCH_TASK)(push_job)
    # The morning chain (jobs.morning). No retry for either: the clock's fallback runs are the
    # backstop. The retry shares the wallets' lock; the gates run one at a time.
    app.task(name=SYNC_WALLETS_RETRY_TASK, pass_context=True, lock=SYNC_WALLETS_LOCK)(
        sync_wallets_retry
    )
    app.task(name=GATE_TASK, pass_context=True, lock=GATE_LOCK)(morning_gate)
    for name, task in app.tasks.items():  # phase 10 §7.34 (b), D443
        if not inspect.iscoroutinefunction(task.func):
            task.func = in_batch(name, task.func)
    return app


def in_batch(name: str, func: Callable[..., Any]) -> Callable[..., Any]:
    """Phase 10 §7.34 (b), D443: a sync task naming a workspace runs inside that workspace's
    batch of background jobs (api.kept_answers.KeptAnswers.background_job), so while it runs
    a person's page may be served its last figures, flagged as updating. A task without a
    workspace, or a process without the store, runs as before.

    D454 (Q-O296): before its work starts, every sync task waits while a person's request
    runs (KeptAnswers.yield_to_people, at most 2 s per job and 30 s per batch in all),
    inside its batch so the batch stays open meanwhile; a job already working is never
    interrupted."""

    @functools.wraps(func)
    def run(*args: Any, **kwargs: Any) -> Any:
        workspace_id = kwargs.get("workspace_id")
        context = args[0] if args else None
        extra = getattr(context, "additional_context", None) or {}
        kept = getattr(extra.get(DEPS_KEY), "kept_answers", None)
        if kept is None:
            return func(*args, **kwargs)
        if not workspace_id:
            kept.yield_to_people()
            return func(*args, **kwargs)
        workspace = UUID(str(workspace_id))
        job_id = getattr(getattr(context, "job", None), "id", None)  # still `doing` as it ends
        with kept.background_job(workspace, name, job_id):
            kept.yield_to_people(workspace)
            return func(*args, **kwargs)

    return run
