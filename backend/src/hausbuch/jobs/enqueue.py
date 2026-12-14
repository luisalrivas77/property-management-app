"""Enqueue functions the request path calls (phase 2 spec §5.1).

Seam between the step 1 chunks: the worker chunk owns this file; the proposals chunk only
calls it. Keep the signature.

The job row is inserted on the caller's own connection, inside its transaction, so the job
exists if and only if the proposal row commits. Procrastinate's sync connector takes an
explicit psycopg connection for that (`connection=`); the app object used here is never
opened, since it only builds the insert.

Jobs carry `lock = doc:{document_id}`, so two jobs for one document never run at once. They
carry no queueing lock: Procrastinate enforces one with a unique index over waiting (todo)
jobs, and a retry turns a running job back into a waiting one, so a retry while a re-run's
job waits would violate that index, leaving the retried job stuck in `doing` and, through its
lock, blocking every later job of the document. A duplicate job is harmless instead: it
serves the document's newest pending proposal (jobs.document_read), finds none once the first
job is done, and sends nothing.
"""

from uuid import UUID

import procrastinate
from sqlalchemy import Connection, text

# Defined here, not in document_read: document_read imports services.proposals, which imports
# this module, so importing the name from document_read is a cycle that breaks whenever
# hausbuch.jobs.document_read is the first of the three to be imported.
TASK_NAME = "document_read"

# Never opened: defer() with `connection=` uses the given connection, not a pool.
_DEFER_APP = procrastinate.App(connector=procrastinate.SyncPsycopgConnector())


def document_lock(document_id: UUID) -> str:
    return f"doc:{document_id}"


def enqueue_document_read(
    conn: Connection, *, workspace_id: UUID, document_id: UUID, proposal_id: UUID
) -> None:
    """Queue `document_read` in the caller's transaction, so the job exists if and only if
    the proposal row commits. Locked by `doc:{document_id}`: never two running at once."""
    deferrer = _DEFER_APP.configure_task(
        TASK_NAME,
        allow_unknown=True,
        lock=document_lock(document_id),
        connection=conn.connection.driver_connection,
    )
    deferrer.defer(
        workspace_id=str(workspace_id),
        document_id=str(document_id),
        proposal_id=str(proposal_id),
    )


# --- Step 4: matching (§5.1) -------------------------------------------------------------
#
# Same pattern: inserted in the caller's transaction, a lock and no queueing lock. A
# duplicate job is harmless: a line that already has rows is not matched again
# (services.matching.Line.open_for).

MATCH_IMPORT_TASK = "match_import"
MATCH_TRANSACTION_TASK = "match_transaction"
REMATCH_TASK = "rematch_on_evidence"
REMATCH_WAITING_TASK = "rematch_waiting"


def import_lock(import_id: UUID) -> str:
    return f"import:{import_id}"


def transaction_lock(transaction_id: UUID) -> str:
    return f"tx:{transaction_id}"


def _defer(conn: Connection, task: str, lock: str, **kwargs: str) -> None:
    _DEFER_APP.configure_task(
        task, allow_unknown=True, lock=lock, connection=conn.connection.driver_connection
    ).defer(**kwargs)


def enqueue_match_import(conn: Connection, *, workspace_id: UUID, import_id: UUID) -> None:
    """Queue `match_import` for a reconciled import (it fans out one match_transaction per
    line). Locked by `import:{id}`, like statement_parse, so it never runs beside a parse."""
    _defer(
        conn,
        MATCH_IMPORT_TASK,
        import_lock(import_id),
        workspace_id=str(workspace_id),
        import_id=str(import_id),
    )


def enqueue_match_transaction(
    conn: Connection,
    *,
    workspace_id: UUID,
    transaction_id: UUID,
    reask: bool = False,
    resort: bool = False,
) -> None:
    """Queue `match_transaction` for one line. Locked by `tx:{id}`. `reask`: ask the model
    again for a line whose rows are all proposed (services.matching.reask_household).
    `resort`: re-sort a line booked in a group's fallback into the subcategories
    (services.household_resort)."""
    extra = {"reask": "1"} if reask else {}
    if resort:
        extra["resort"] = "1"
    _defer(
        conn,
        MATCH_TRANSACTION_TASK,
        transaction_lock(transaction_id),
        workspace_id=str(workspace_id),
        transaction_id=str(transaction_id),
        **extra,
    )


def enqueue_rematch_on_evidence(conn: Connection, *, workspace_id: UUID, document_id: UUID) -> None:
    """Queue `rematch_on_evidence` for a document whose new reading may change lines.
    Locked by `doc:{id}`, so it waits for a running read of the same document."""
    _defer(
        conn,
        REMATCH_TASK,
        document_lock(document_id),
        workspace_id=str(workspace_id),
        document_id=str(document_id),
    )


# --- rematch_waiting (§8.1: a repeat answer is never asked twice) -------------------------
#
# Something the deterministic order reads has changed, so lines already waiting in the inbox
# (no rows, or a proposed set) may now be booked: a learned rule, a loan (its account, lender
# or schedule terms), a tenant's IBAN, a tenancy's parties or rent rows, an owner account.
# The payload names the trigger as "<kind>:<entity id>", never an IBAN or its hash; the job
# reads the entity and narrows the lines from it (services.matching.waiting_lines).

TRIGGER_RULE = "rule"
TRIGGER_LOAN = "loan"
TRIGGER_TENANT = "tenant"
TRIGGER_TENANCY = "tenancy"
TRIGGER_ACCOUNT = "account"
# Every waiting line of one private account (`hausbuch rematch-waiting`, D160 amended (4)).
TRIGGER_PRIVATE_LINES = "private_lines"
TRIGGER_KINDS = frozenset(
    {
        TRIGGER_RULE,
        TRIGGER_LOAN,
        TRIGGER_TENANT,
        TRIGGER_TENANCY,
        TRIGGER_ACCOUNT,
        TRIGGER_PRIVATE_LINES,
    }
)


def waiting_trigger(kind: str, entity_id: UUID) -> str:
    if kind not in TRIGGER_KINDS:
        raise ValueError(f"unknown rematch trigger kind {kind!r}")
    return f"{kind}:{entity_id}"


def waiting_lock(trigger: str) -> str:
    return f"waiting:{trigger}"


def enqueue_rematch_waiting(
    conn: Connection, *, workspace_id: UUID, kind: str, entity_id: UUID
) -> None:
    """Queue `rematch_waiting` for this change, in the caller's transaction, unless a job for
    the same trigger is already waiting to run: that job reads the entity when it runs, so it
    covers this change too, and a burst of edits (a pre-fill applying a loan field by field,
    a tenancy with its rent rows) queues one job, not one per edit. A job already running
    may have read the old state, so a new one is queued behind it (same lock). The lookup
    holds the waiting job FOR KEY SHARE until the command commits: Procrastinate's fetch
    takes jobs FOR UPDATE SKIP LOCKED, so the worker cannot start that job between this
    lookup and the commit and read the entity as it was before this change (review F1,
    7 Nov 2026; the window is milliseconds and no test can reproduce it).

    The dedupe is a lookup, not Procrastinate's queueing_lock: that lock is a unique index
    over waiting jobs, so a duplicate defer raises inside the caller's transaction (aborting
    the command), and a retry of a running job while another waits violates it and leaves
    the retried job stuck (see this module's docstring). Two commands racing past the lookup
    queue two jobs; that is harmless, since a line booked by the first is no longer waiting.

    Locked by `waiting:<kind>:<id>`: two jobs for one trigger never run at once; jobs for
    different triggers may, each line serialised by match_line's row lock."""
    trigger = waiting_trigger(kind, entity_id)
    lock = waiting_lock(trigger)
    queued = conn.execute(
        text(
            "SELECT 1 FROM procrastinate_jobs WHERE lock = :lock AND status = 'todo'"
            " LIMIT 1 FOR KEY SHARE"
        ),
        {"lock": lock},
    ).first()
    if queued is not None:
        return
    _defer(conn, REMATCH_WAITING_TASK, lock, workspace_id=str(workspace_id), trigger=trigger)


# --- Phase 3 step 3: tax exports (§10, §12, D65) ------------------------------------------
#
# Same pattern: inserted in the request's transaction, a lock and no queueing lock. The export
# row does not exist until the job writes it (tax_export is immutable and needs the file), so
# the job's arguments carry what to build; GET /tax-exports/{id} reads the job's status by its
# lock while no row exists. A duplicate job finds the row and writes nothing.

TAX_EXPORT_TASK = "tax_export"


def export_lock(export_id: UUID) -> str:
    return f"export:{export_id}"


def enqueue_tax_export(
    conn: Connection,
    *,
    workspace_id: UUID,
    export_id: UUID,
    property_id: UUID | None = None,
    owner_id: UUID | None = None,
    tax_year: int,
    kind: str,
    created_by: UUID | None,
) -> None:
    """Queue `tax_export` for one export, in the caller's transaction. Locked by
    `export:{id}`. created_by is "" for an export no person asked for. An Anlage N sheet
    names its owner and every other kind its property (phase 4b D104); the other one is ""."""
    _defer(
        conn,
        TAX_EXPORT_TASK,
        export_lock(export_id),
        workspace_id=str(workspace_id),
        export_id=str(export_id),
        property_id="" if property_id is None else str(property_id),
        owner_id="" if owner_id is None else str(owner_id),
        tax_year=str(tax_year),
        kind=kind,
        created_by="" if created_by is None else str(created_by),
    )


# --- Phase 5 step 1: the FinTS sync (docs/phases/phase-5.md §4.3) ---------------------------
#
# Locked by `account:{id}`: one dialog per account at a time, also when a person restarts a
# run whose old job is still polling (that job sees the new token and stops). Ids only: the
# PIN and the product id come from Settings inside the job, never through the queue (D119).

BANK_SYNC_TASK = "bank_sync"


def account_lock(account_id: UUID) -> str:
    return f"account:{account_id}"


def enqueue_bank_sync(
    conn: Connection, *, workspace_id: UUID, account_id: UUID, sync_id: UUID
) -> None:
    """Queue `bank_sync` for one run, in the caller's transaction."""
    _defer(
        conn,
        BANK_SYNC_TASK,
        account_lock(account_id),
        workspace_id=str(workspace_id),
        sync_id=str(sync_id),
    )


# --- Statements follow their account (phase 6 D165 (a), D176 (3) amended 14 Nov 2026) -----
#
# Once after the deploy, from `hausbuch follow-accounts`: the worker holds the object store the
# operator's computer does not, so the CLI only queues. Locked per workspace: one run at a time.

FOLLOW_ACCOUNTS_TASK = "follow_accounts"


def follow_lock(workspace_id: UUID) -> str:
    return f"follow:{workspace_id}"


def enqueue_follow_accounts(conn: Connection, *, workspace_id: UUID) -> None:
    """Queue `follow_accounts` for the workspace, in the caller's transaction."""
    _defer(conn, FOLLOW_ACCOUNTS_TASK, follow_lock(workspace_id), workspace_id=str(workspace_id))


# --- The kept answers warmed now (phase 10 §7.20 (c), D342) ---------------------------------
#
# From `hausbuch warm-kept`: the kept answers live in the API's memory, so the CLI only queues
# and the API's in-process worker warms. The morning warm's lock (jobs.kept_answers.WARM_LOCK,
# not imported: that module imports the api package, which imports this one), so the two never
# run at once.

WARM_NOW_TASK = "kept_answers_warm_now"
WARM_NOW_LOCK = "kept_answers:warm"


def enqueue_kept_warm(conn: Connection, *, workspace_id: UUID) -> None:
    """Queue `kept_answers_warm_now` for the workspace, in the caller's transaction."""
    _defer(conn, WARM_NOW_TASK, WARM_NOW_LOCK, workspace_id=str(workspace_id))


# --- Lamports sent to an own token account, read again (phase 7 D186 (2) amended 18 Nov 2026) -
#
# Once after the deploy, from `hausbuch repair-solana-lamports`: reading the stored chain
# originals needs the object store the operator's computer does not hold, so the CLI only
# queues. Locked per workspace: one run at a time.

REPAIR_SOLANA_LAMPORTS_TASK = "repair_solana_lamports"


def lamports_repair_lock(workspace_id: UUID) -> str:
    return f"lamports-repair:{workspace_id}"


def enqueue_repair_solana_lamports(conn: Connection, *, workspace_id: UUID, dry_run: bool) -> None:
    """Queue `repair_solana_lamports` for the workspace, in the caller's transaction."""
    _defer(
        conn,
        REPAIR_SOLANA_LAMPORTS_TASK,
        lamports_repair_lock(workspace_id),
        workspace_id=str(workspace_id),
        dry_run="yes" if dry_run else "no",
    )


# --- A card statement's stated period, read again (phase 10 §7.50 3, D650) -------------------
#
# Once after the deploy of 0072, from `hausbuch fill-statement-periods`: reading the stored
# originals needs the object store the operator's computer does not hold, so the CLI only
# queues. Locked per workspace: one run at a time.

FILL_STATEMENT_PERIODS_TASK = "fill_statement_periods"


def statement_periods_lock(workspace_id: UUID) -> str:
    return f"statement-periods:{workspace_id}"


def enqueue_fill_statement_periods(conn: Connection, *, workspace_id: UUID, dry_run: bool) -> None:
    """Queue `fill_statement_periods` for the workspace, in the caller's transaction."""
    _defer(
        conn,
        FILL_STATEMENT_PERIODS_TASK,
        statement_periods_lock(workspace_id),
        workspace_id=str(workspace_id),
        dry_run="yes" if dry_run else "no",
    )


# --- The household plan's explanation (phase 9 step 4, D257, §11.5) -------------------------
#
# From „Neu erklären“ (services.advice.request) and once by health_daily after a month's key
# figures were stored, in the caller's transaction. Locked per workspace: one explanation at a
# time. A duplicate job is harmless: it writes one more row, and the screen shows the newest.

EXPLAIN_PLAN_TASK = "explain_plan"


def explain_lock(workspace_id: UUID) -> str:
    return f"explain:{workspace_id}"


def enqueue_explain_plan(
    conn: Connection,
    *,
    workspace_id: UUID,
    scenario_id: UUID | None,
    requested_by: UUID | None,
) -> None:
    """Queue `explain_plan` for the resolved scenario ("" for the defaults); `requested_by`
    is the member who pressed „Neu erklären“ ("" for the daily task). Ids only: the job
    rebuilds the facts itself, so no figure or label is ever a job argument."""
    _defer(
        conn,
        EXPLAIN_PLAN_TASK,
        explain_lock(workspace_id),
        workspace_id=str(workspace_id),
        scenario_id="" if scenario_id is None else str(scenario_id),
        requested_by="" if requested_by is None else str(requested_by),
    )


# --- The judge job (phase 10 §7.18 (e), D333) -------------------------------------------------
#
# „wieder automatisch erkennen“ (services.spending_marks.record_payee) asks the model about that
# payment again, and a confirmed household spending line (services.judgements.after_confirmed)
# queues the workspace's payments not asked yet, both in the caller's transaction, so the job
# is seen only once the command commits. One lock with the daily catch-up (jobs.judge): one
# judge run at a time, so no payment is asked twice at once. Ids only: the job reads the lines.

JUDGE_TASK = "judge_spending"
JUDGE_DUE_TASK = "judge_spending_due"
JUDGE_LOCK = "judge:spending"


def enqueue_judge(conn: Connection, *, workspace_id: UUID, allocation_id: UUID) -> None:
    """Queue `judge_spending` for one payment, asked again whatever was asked before."""
    _defer(
        conn,
        JUDGE_TASK,
        JUDGE_LOCK,
        workspace_id=str(workspace_id),
        allocation_id=str(allocation_id),
    )


def enqueue_judge_due(conn: Connection, *, workspace_id: UUID) -> None:
    """Queue `judge_spending_due` for the workspace unless one is already waiting to run
    (phase 10 §7.18 (e) 1, judged right after confirmation): the waiting job reads the lines
    when it runs, so it covers every line confirmed before it starts, and a statement import
    confirming many lines queues one job. The lookup and its FOR KEY SHARE as
    enqueue_rematch_waiting's (the worker cannot start the waiting job before this command
    commits); filtered on the task, since „wieder automatisch erkennen“ waits on the same
    lock."""
    queued = conn.execute(
        text(
            "SELECT 1 FROM procrastinate_jobs WHERE lock = :lock AND task_name = :task"
            " AND status = 'todo' AND args->>'workspace_id' = :workspace_id"
            " LIMIT 1 FOR KEY SHARE"
        ),
        {"lock": JUDGE_LOCK, "task": JUDGE_DUE_TASK, "workspace_id": str(workspace_id)},
    ).first()
    if queued is not None:
        return
    _defer(conn, JUDGE_DUE_TASK, JUDGE_LOCK, workspace_id=str(workspace_id))


# --- The name job (phase 10 §7.55 3, D660) ------------------------------------------------------
#
# A confirmed household spending line (services.judgements.after_confirmed) queues one run for
# the workspace's payees without a name, in the caller's transaction, once per workspace while
# it waits; `hausbuch payee-names` queues one now. One lock with the daily catch-up
# (jobs.payee_names): one run at a time, so no payee is asked twice at once. Ids only.

NAME_TASK = "name_payees"
NAME_LOCK = "name:payees"


def enqueue_names_due(conn: Connection, *, workspace_id: UUID, rename_ai: bool = False) -> bool:
    """Queue `name_payees` for the workspace unless one of the same kind is already waiting to
    run (as enqueue_judge_due); True when one was queued. `rename_ai` (D670, `hausbuch
    payee-names --rename-ai`) asks the AI-named payees again too; a waiting plain run does not
    stand in for it."""
    kind = "rename_ai" if rename_ai else "plain"
    queued = conn.execute(
        text(
            "SELECT 1 FROM procrastinate_jobs WHERE lock = :lock AND task_name = :task"
            " AND status = 'todo' AND args->>'workspace_id' = :workspace_id"
            " AND (CASE WHEN args->>'rename_ai' = 'true' THEN 'rename_ai' ELSE 'plain' END)"
            " = :kind"
            " LIMIT 1 FOR KEY SHARE"
        ),
        {"lock": NAME_LOCK, "task": NAME_TASK, "workspace_id": str(workspace_id), "kind": kind},
    ).first()
    if queued is not None:
        return False
    if rename_ai:
        _defer(conn, NAME_TASK, NAME_LOCK, workspace_id=str(workspace_id), rename_ai="true")
    else:
        _defer(conn, NAME_TASK, NAME_LOCK, workspace_id=str(workspace_id))
    return True


# --- The deduction flag (phase 11 §6.2, D684) ----------------------------------------------------
#
# A confirmed private debit (services.deductions.after_confirmed, so after each import) and the
# button „Absetzbares suchen“ (services.deductions.scan) queue one run for the workspace, in the
# caller's transaction, once per workspace while it waits. One lock for every run
# (jobs.deduction_flag): one at a time, so no line is sent twice at once. Ids only.

FLAG_TASK = "flag_deductions"
FLAG_LOCK = "flag:deductions"


def enqueue_flag(conn: Connection, *, workspace_id: UUID) -> bool:
    """Queue `flag_deductions` for the workspace unless one is already waiting to run (as
    enqueue_judge_due: the waiting run reads the lines when it starts, so it covers every line
    confirmed before); True when one was queued."""
    queued = conn.execute(
        text(
            "SELECT 1 FROM procrastinate_jobs WHERE lock = :lock AND task_name = :task"
            " AND status = 'todo' AND args->>'workspace_id' = :workspace_id"
            " LIMIT 1 FOR KEY SHARE"
        ),
        {"lock": FLAG_LOCK, "task": FLAG_TASK, "workspace_id": str(workspace_id)},
    ).first()
    if queued is not None:
        return False
    _defer(conn, FLAG_TASK, FLAG_LOCK, workspace_id=str(workspace_id))
    return True
