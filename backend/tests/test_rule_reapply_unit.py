"""rematch_waiting's pure parts (phase-2.md §5.1, §8.1): which lines count as waiting, the
matcher test that picks them, and the task's registration. The job itself is in
tests/db/test_jobs_matching.py."""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import procrastinate
import pytest

from hausbuch.jobs import enqueue, tasks
from hausbuch.jobs.enqueue import REMATCH_WAITING_TASK, waiting_lock, waiting_trigger
from hausbuch.rules.matching import rule_hits
from hausbuch.schemas.allocation import (
    Allocation,
    AllocationCategory,
    AllocationMethod,
    MatchTransaction,
    RuleMatcher,
)
from hausbuch.schemas.enums import AllocationStatus, ImportStatus
from hausbuch.services.matching import Line

NOW = datetime(2026, 11, 7, 8, 0, tzinfo=UTC)
TX = uuid4()
HMAC = "ab" * 32


def _row(status: AllocationStatus, method: AllocationMethod) -> Allocation:
    return Allocation(
        id=uuid4(),
        workspace_id=uuid4(),
        created_at=NOW,
        transaction_id=TX,
        amount=Decimal("-80.00"),
        category=AllocationCategory.INSURANCE,
        property_id=None,
        unit_id=None,
        tenancy_id=None,
        loan_id=None,
        service_period_start=None,
        service_period_end=None,
        recurring=True,
        method=method,
        confidence=Decimal("1.000"),
        status=status,
        supersedes_id=None,
        rule_id=None,
        ai_call_id=None,
        document_id=None,
        reasoning=None,
        question=None,
        recorded_at=NOW,
        confirmed_at=None,
        confirmed_by=None,
    )


def _line(*rows: Allocation) -> Line:
    return Line(
        tx=MatchTransaction(id=TX, booking_date=date(2026, 3, 2), amount="-80.00"),
        import_status=ImportStatus.RECONCILED,
        excluded=False,
        awaiting_duplicate=False,
        current=list(rows),
        auto_accept_llm=False,
    )


def test_a_line_waits_with_no_rows_or_only_a_proposed_set():
    assert _line().waiting
    assert _line(_row(AllocationStatus.PROPOSED, AllocationMethod.LLM)).waiting
    assert _line(_row(AllocationStatus.PROPOSED, AllocationMethod.MATCHER_RENT)).waiting


def test_a_line_with_confirmed_rows_does_not_wait_even_when_a_rematch_could_take_it():
    by_rule = _line(_row(AllocationStatus.CONFIRMED, AllocationMethod.RULE))
    assert by_rule.open_for(rematch=True)  # rematch_on_evidence may re-split it
    assert not by_rule.waiting  # rematch_waiting leaves it alone
    for method in (AllocationMethod.USER, AllocationMethod.MATCHER_LOAN):
        assert not _line(_row(AllocationStatus.CONFIRMED, method)).waiting


def test_rule_hits_checks_the_iban_hash_the_sign_and_the_patterns():
    matcher = RuleMatcher(
        counterparty_iban_hmac=HMAC, amount_sign="debit", purpose_pattern="abschlag"
    )

    def tx(
        amount: str, hmac: str | None = HMAC, purpose: str = "Abschlag März"
    ) -> MatchTransaction:
        return MatchTransaction(
            id=uuid4(),
            booking_date=date(2026, 3, 2),
            amount=amount,
            counterparty_iban_hmac=hmac,
            purpose=purpose,
        )

    assert rule_hits(matcher, tx("-80.00"))
    assert not rule_hits(matcher, tx("80.00"))  # the other sign
    assert not rule_hits(matcher, tx("-80.00", hmac="cd" * 32))  # another payer
    assert not rule_hits(matcher, tx("-80.00", purpose="Nachzahlung"))  # pattern misses


def test_follow_accounts_is_registered():
    """`hausbuch follow-accounts` queues it by name (phase 6, 14 Nov 2026)."""
    from hausbuch.jobs.enqueue import FOLLOW_ACCOUNTS_TASK

    app = tasks.register_tasks(procrastinate.App(connector=procrastinate.SyncPsycopgConnector()))
    assert FOLLOW_ACCOUNTS_TASK == "follow_accounts" and FOLLOW_ACCOUNTS_TASK in app.tasks


def test_repair_solana_lamports_is_registered():
    """`hausbuch repair-solana-lamports` queues it by name (phase 7 D186 (2), 18 Nov 2026)."""
    from hausbuch.cli import _parser
    from hausbuch.jobs.enqueue import REPAIR_SOLANA_LAMPORTS_TASK

    app = tasks.register_tasks(procrastinate.App(connector=procrastinate.SyncPsycopgConnector()))
    assert REPAIR_SOLANA_LAMPORTS_TASK in app.tasks
    args = _parser().parse_args(
        ["repair-solana-lamports", "--workspace", str(uuid4()), "--dry-run"]
    )
    assert (args.command_name, args.dry_run) == ("repair-solana-lamports", True)


def test_fill_statement_periods_is_registered():
    """`hausbuch fill-statement-periods` queues it by name (phase 10 D650, 12 Dec 2026)."""
    from hausbuch.cli import _parser
    from hausbuch.jobs.enqueue import FILL_STATEMENT_PERIODS_TASK

    app = tasks.register_tasks(procrastinate.App(connector=procrastinate.SyncPsycopgConnector()))
    assert FILL_STATEMENT_PERIODS_TASK in app.tasks
    args = _parser().parse_args(
        ["fill-statement-periods", "--workspace", str(uuid4()), "--dry-run"]
    )
    assert (args.command_name, args.dry_run) == ("fill-statement-periods", True)


def test_explain_plan_is_registered_without_retry():
    """The household plan's explanation (phase 9 D257): every outcome is stored, so no retry."""
    from hausbuch.jobs.enqueue import EXPLAIN_PLAN_TASK, explain_lock

    app = tasks.register_tasks(procrastinate.App(connector=procrastinate.SyncPsycopgConnector()))
    task = app.tasks[EXPLAIN_PLAN_TASK]
    assert EXPLAIN_PLAN_TASK == "explain_plan" and task.retry_strategy is None
    ws = uuid4()
    assert explain_lock(ws) == f"explain:{ws}"


def test_rematch_waiting_is_registered_and_locked_per_trigger():
    app = tasks.register_tasks(procrastinate.App(connector=procrastinate.SyncPsycopgConnector()))
    assert REMATCH_WAITING_TASK == "rematch_waiting" and REMATCH_WAITING_TASK in app.tasks
    entity_id = uuid4()
    for kind in ("rule", "loan", "tenant", "tenancy", "account", "private_lines"):
        trigger = waiting_trigger(kind, entity_id)
        assert trigger == f"{kind}:{entity_id}"
        assert waiting_lock(trigger) == f"waiting:{kind}:{entity_id}"
    assert {
        "rule",
        "loan",
        "tenant",
        "tenancy",
        "account",
        "private_lines",
    } == enqueue.TRIGGER_KINDS
    with pytest.raises(ValueError):
        waiting_trigger("iban", entity_id)  # no trigger names an IBAN


def test_an_unreadable_trigger_rematches_nothing_and_is_not_retried():
    from hausbuch.jobs.matching import run_rematch_waiting

    # Returns before touching the database: no deps needed.
    assert run_rematch_waiting(None, workspace_id=uuid4(), trigger="loan:x", attempt=0) == []  # type: ignore[arg-type]
