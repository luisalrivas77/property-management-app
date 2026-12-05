"""Phase 10 §7.18 (e)–(g), D333–D335 under hausbuch_app and RLS: the judge job (its gate, its
ai_call and judgement rows, a refused answer asked once), the one-off reading per payment
(ImmoScout in a series is regular and a fixed payment), the AI's subscriptions, the answers on
a payee, and a payee answer never reaching the series reads. Invented payees and amounts."""

import dataclasses
import json
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from db.matching_support import World
from db.test_services_private_matching import OWNER_A, OWNER_B, Private
from db.test_services_private_matching import _deps as _matching_deps
from sqlalchemy import insert, select, text, update

from hausbuch.ai.fake import FakeModelClient, text_response
from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import ai_call as ai_call_table
from hausbuch.db.tables import event as event_table
from hausbuch.db.tables import health_snapshot as health_snapshot_table
from hausbuch.db.tables import spending_judgement as judgement_table
from hausbuch.db.tables import spending_mark as mark_table
from hausbuch.db.tables import statement_import as import_table
from hausbuch.jobs.enqueue import JUDGE_TASK
from hausbuch.jobs.health_daily import run_health_daily
from hausbuch.jobs.judge import run_judge
from hausbuch.schemas.allocation import (
    AllocationCategory,
    AllocationDraft,
    AllocationMethod,
    AllocationSet,
)
from hausbuch.schemas.api import InboxItemKind
from hausbuch.schemas.judgement import PayeeMarkRequest
from hausbuch.schemas.recurring import (
    OneOffMarkRequest,
    OneOffStep,
    SeriesSource,
    SpendingMarkAnswer,
)
from hausbuch.services import (
    allocations,
    health,
    judgements,
    net_worth,
    recurring,
    review,
    spending_marks,
    workspace_settings,
)
from hausbuch.services.budget import household_budget

pytestmark = pytest.mark.db

C = AllocationCategory
A = SpendingMarkAnswer
NOW = datetime(2027, 4, 10, 8, 0, tzinfo=UTC)
TODAY = date(2027, 4, 10)


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    w = World(app_engine, fresh_workspaces[0], now=NOW)
    with workspace_transaction(w.engine, w.ws) as conn:
        conn.execute(
            update(import_table)
            .where(import_table.c.id == w.import_id)
            .values(first_booking_on=date(2026, 1, 1), last_booking_on=date(2027, 3, 31))
        )
    return w


@pytest.fixture
def private(world) -> Private:
    private = Private(world)
    with workspace_transaction(world.engine, world.ws) as conn:
        conn.execute(
            update(import_table)
            .where(import_table.c.id == private.import_id)
            .values(first_booking_on=date(2026, 1, 1), last_booking_on=date(2027, 3, 31))
        )
    return private


@pytest.fixture(autouse=True)
def _no_jobs_left(app_engine):
    yield
    with app_engine.begin() as conn:
        conn.execute(text("DELETE FROM procrastinate_jobs WHERE task_name = :t"), {"t": JUDGE_TASK})


def _booked(world: World, tx, amount: str, category: C):
    (row,) = world.cmd(
        allocations.record_set,
        AllocationSet(
            transaction_id=tx,
            allocations=[AllocationDraft(amount=Decimal(amount), category=category)],
            method=AllocationMethod.USER,
            confidence=Decimal("1.000"),
        ),
        confirm=True,
        auto=False,
    )
    return row.id


def _line(world: World, private: Private, day: date, amount: str, name: str, code: C):
    tx = private.line(day, amount, name=name)
    return tx, _booked(world, tx, amount, code)


def _base(world: World, private: Private) -> None:
    """A year from April 2026 to March 2027: the flat's rent on the rental account, salary and
    groceries on the private account."""
    for year, month in [(2026, m) for m in range(4, 13)] + [(2027, m) for m in range(1, 4)]:
        _booked(world, world.line(date(year, month, 3), "950.00"), "950.00", C.RENT_COLD)
        _line(world, private, date(year, month, 27), "3100.00", "Arbeitgeber", C.HH_SALARY)
        _line(world, private, date(year, month, 9), "-180.00", "Markt Beispiel", C.HH_GROCERIES)


def _deps(app_engine, tmp_path, client):
    return dataclasses.replace(_matching_deps(app_engine, tmp_path, client), clock=lambda: NOW)


def _consent(world: World) -> None:
    world.cmd(workspace_settings.update_settings, ai_private_accounts=True, actor=OWNER_A)
    world.cmd(workspace_settings.record_ai_consent, actor=OWNER_B)


def _answer(kind: str, confidence: str, reason: str, interval: str | None = None):
    body = {"kind": kind, "interval": interval, "confidence": confidence, "reason": reason}
    return text_response(json.dumps(body))


def test_a_flat_portal_in_a_series_is_regular_and_a_fixed_payment(world, private):
    """§7.18 (a) 1, (f) 4: ImmoScout's monthly plan on hh_flat_search (one of D307's one-off
    codes) was one-off by its code alone. Now its monthly payments form a series of the code
    (step 3): regular in the month, a fixed payment of the Budget, never an Einmaliges row."""
    _base(world, private)
    for year, month in [(2026, m) for m in range(10, 13)] + [(2027, m) for m in range(1, 4)]:
        _line(
            world, private, date(year, month, 2), "-29.99", "Wohnportal Beispiel", C.HH_FLAT_SEARCH
        )
    march = world.query(health.read_months, ["2027-03"], TODAY)["2027-03"].household
    assert march.one_off_spending == 0
    assert world.query(judgements.month_one_offs, "2027-03", TODAY).payments == []
    budget = world.query(household_budget, TODAY)
    fixed = [f for line in budget.lines for f in (line.fixed or [])]
    assert (C.HH_FLAT_SEARCH, Decimal("29.99")) in {(f.category, f.monthly) for f in fixed}
    assert health.levers_one_off_codes(world.query(health.household_levers)) == frozenset()


def test_a_payee_answer_never_reaches_the_series_reads(world, private):
    """Must-do of the migration's review: a payee answer has a key and no interval; the series
    reads skip it, so the recurring payments and the Budget read as before."""
    _base(world, private)
    for year, month in [(2026, m) for m in range(10, 13)] + [(2027, m) for m in range(1, 4)]:
        _line(world, private, date(year, month, 5), "-12.99", "Streamdienst Muster", C.HH_STREAMING)
    _, bill = _line(
        world, private, date(2027, 3, 18), "-870.00", "Werkstatt Beispiel", C.HH_CAR_SERVICE
    )
    before = world.query(recurring.recurring_payments, TODAY)
    budget_before = world.query(household_budget, TODAY)
    world.cmd(
        spending_marks.record_payee,
        PayeeMarkRequest(allocation_id=bill, answer=A.PAYEE_REGULAR),
        TODAY,
    )
    assert world.query(spending_marks.payee_marks) == [("WERKSTATT BEISPIEL", A.PAYEE_REGULAR)]
    assert world.query(spending_marks.series_marks) == []
    assert world.query(recurring.recurring_payments, TODAY) == before
    budget_after = world.query(household_budget, TODAY)
    assert [li.fixed for li in budget_after.lines] == [li.fixed for li in budget_before.lines]
    with workspace_transaction(world.engine, world.ws) as conn:
        payloads = [
            r.payload
            for r in conn.execute(
                select(event_table.c.payload).where(event_table.c.type == "household.mark_recorded")
            )
        ]
    assert {p["answer"] for p in payloads} == {"regular", "payee_regular"}
    assert all("WERKSTATT" not in json.dumps(p).upper() for p in payloads)


def test_the_judge_job_its_gate_rows_and_what_the_month_reads(world, private, app_engine, tmp_path):
    _base(world, private)
    stream_tx, stream = _line(
        world, private, date(2027, 3, 3), "-8.99", "Streamdienst Vier", C.HH_STREAMING
    )
    _, laptop = _line(
        world, private, date(2027, 3, 10), "-899.00", "Technikmarkt Beispiel", C.HH_ELECTRONICS
    )
    _, concert = _line(
        world, private, date(2027, 3, 15), "-180.00", "Konzertkasse Beispiel", C.HH_OUTINGS
    )
    _, odd = _line(world, private, date(2027, 3, 20), "-45.00", "Ticketshop Beispiel", C.HH_OUTINGS)

    # the gate closed: nothing is sent, nothing counts
    closed = FakeModelClient()
    assert run_judge(_deps(app_engine, tmp_path, closed), workspace_id=world.ws).asked == 0
    assert closed.requests == []
    assert world.query(judgements.month_one_offs, "2027-03", TODAY).payments[0].source == "size"

    _consent(world)
    client = FakeModelClient(
        [
            _answer("subscription", "high", "Streamingdienst, Monatsbetrag", "monthly"),
            _answer("one_off_purchase", "high", "einmalige Anschaffung (Laptop)"),
            _answer("one_off_purchase", "high", "einmalige Anschaffung (Konzertkarten)"),
            _answer("subscription", "high", "Abo", None),  # refused: no interval
        ]
    )
    result = run_judge(_deps(app_engine, tmp_path, client), workspace_id=world.ws)
    assert (result.asked, result.judged, result.refused) == (4, 3, 1)
    # the groceries (an everyday code) and the salary are never sent
    sent = [
        json.loads(r.content[0]["text"].split("\n", 1)[1].rsplit("\n", 1)[0])
        for r in client.requests
    ]
    assert [s["category"] for s in sent] == [
        "hh_streaming",
        "hh_electronics",
        "hh_outings",
        "hh_outings",
    ]
    assert sent[0]["other_payments"] == [] and sent[0]["series"] is None
    assert all("transaction_id" not in s and "allocation_id" not in s for s in sent)
    with workspace_transaction(world.engine, world.ws) as conn:
        calls = conn.execute(select(ai_call_table).where(ai_call_table.c.job == "judge")).all()
        rows = conn.execute(select(judgement_table)).all()
        events = conn.execute(
            select(event_table.c.payload).where(event_table.c.type == "household.spending_judged")
        ).all()
    assert len(calls) == 4 and all(c.document_id is None and c.transaction_id for c in calls)
    assert stream_tx in {c.transaction_id for c in calls}
    assert sum(c.error_code == "ai.output_invalid" for c in calls) == 1
    assert {r.allocation_id for r in rows} == {stream, laptop, concert}
    assert len(events) == 3 and all("reason" not in e.payload for e in events)

    # asked once: the refused one is not asked again by the next run
    again = FakeModelClient()
    assert run_judge(_deps(app_engine, tmp_path, again), workspace_id=world.ws).asked == 0

    month = world.query(judgements.month_one_offs, "2027-03", TODAY)
    by = {p.allocation_id: p for p in month.payments}
    assert set(by) == {laptop, concert}
    assert (by[concert].source, by[concert].reason) == (
        "ai",
        "einmalige Anschaffung (Konzertkarten)",
    )
    assert month.total == Decimal("1079.00")
    assert odd not in by
    household = world.query(health.read_months, ["2027-03"], TODAY)["2027-03"].household
    assert household.one_off_spending == Decimal("1079.00")

    # the AI's subscription after one debit: a series of source ai and a fixed payment
    got = world.query(recurring.recurring_payments, TODAY)
    (ai,) = [s for s in got.series if s.source is SeriesSource.AI]
    assert (ai.payments, ai.last_amount, ai.reason) == (
        1,
        Decimal("8.99"),
        "Streamingdienst, Monatsbetrag",
    )
    fixed = [f for li in world.query(household_budget, TODAY).lines for f in (li.fixed or [])]
    assert (C.HH_STREAMING, Decimal("8.99")) in {(f.category, f.monthly) for f in fixed}

    # „Doch normal zählen“ on the concert: regular, its payee too; listed as set to normal
    world.cmd(
        spending_marks.record_payee,
        PayeeMarkRequest(allocation_id=concert, answer=A.PAYEE_REGULAR),
        TODAY,
    )
    month = world.query(judgements.month_one_offs, "2027-03", TODAY)
    assert concert not in {p.allocation_id for p in month.payments}
    assert [p.allocation_id for p in month.set_regular] == [concert]
    tx_of = {
        d.line.allocation_id: d.line.transaction_id
        for d in world.query(judgements.one_off_reading, TODAY).decided.values()
    }
    (part,) = world.query(judgements.payment_one_offs, TODAY, tx_of[concert])
    assert (part.decision.step, part.decision.auto_one_off, part.decision.payee_regular) == (
        OneOffStep.MARK,
        True,
        True,
    )
    assert part.judgement is not None and part.judgement.counts

    # „wieder automatisch erkennen“: the app decides again, and the model is asked again
    world.cmd(
        spending_marks.record_payee,
        PayeeMarkRequest(allocation_id=concert, answer=A.PAYEE_AUTO),
        TODAY,
    )
    assert concert in {
        p.allocation_id for p in world.query(judgements.month_one_offs, "2027-03", TODAY).payments
    }
    with app_engine.begin() as conn:
        queued = (
            conn.execute(
                text("SELECT args FROM procrastinate_jobs WHERE task_name = :t"), {"t": JUDGE_TASK}
            )
            .scalars()
            .all()
        )
    assert queued == [{"workspace_id": str(world.ws), "allocation_id": str(concert)}]

    # the gate closed again: the judgements stay stored and count for nothing
    world.cmd(workspace_settings.update_settings, ai_private_accounts=False, actor=OWNER_A)
    month = world.query(judgements.month_one_offs, "2027-03", TODAY)
    assert {p.source for p in month.payments} == {"size"}  # the laptop by its size alone
    got = world.query(recurring.recurring_payments, TODAY)
    assert [s for s in got.series if s.source is SeriesSource.AI] == []


def test_a_medium_judgement_counts_for_nothing(world, private, app_engine, tmp_path):
    """Q-O204: only `high` counts; the size rule then decides (the concert under 250 €)."""
    _base(world, private)
    _, concert = _line(
        world, private, date(2027, 3, 15), "-180.00", "Konzertkasse Beispiel", C.HH_OUTINGS
    )
    _consent(world)
    client = FakeModelClient([_answer("one_off_purchase", "medium", "vielleicht einmalig")])
    assert run_judge(_deps(app_engine, tmp_path, client), workspace_id=world.ws).judged == 1
    assert world.query(judgements.month_one_offs, "2027-03", TODAY).payments == []
    reading = world.query(judgements.one_off_reading, TODAY)
    assert reading.decided[concert].decision.step is OneOffStep.NONE
    # Zu prüfen asks „Einmalig?“ with the AI's reason, until a person answers on the payment
    (item,) = world.query(judgements.spending_kind_items, TODAY)
    assert item.kind is InboxItemKind.SPENDING_KIND and item.question == "Einmalig?"
    assert "vielleicht einmalig" in (item.reasoning or "")
    assert item.transaction_id == reading.decided[concert].line.transaction_id
    assert item in world.query(review.inbox, TODAY)
    world.cmd(
        spending_marks.record_one_off,
        OneOffMarkRequest(allocation_id=concert, answer=A.ONE_OFF),
        TODAY,
    )
    assert world.query(judgements.spending_kind_items, TODAY) == []


def test_no_stored_month_is_rewritten(world, private, app_engine, tmp_path):
    """Q-O206: a month stored before stays as stored, and the daily task stores no new row
    for it although its one-offs read differently now; health-check names the payment."""
    _base(world, private)
    _, bill = _line(
        world, private, date(2027, 3, 18), "-870.00", "Werkstatt Beispiel", C.HH_CAR_SERVICE
    )
    world.cmd(net_worth.capture_month_end, date(2027, 3, 31))
    world.cmd(health.store_snapshot, "2027-03")
    march = health_snapshot_table.c.month_end == date(2027, 3, 31)
    with workspace_transaction(world.engine, world.ws) as conn:
        stored = conn.execute(select(health_snapshot_table).where(march)).all()
    # „Doch normal zählen“ a day after the month was stored (the row as the route writes it,
    # dated by hand: the test's clock is ahead of the database's)
    with workspace_transaction(world.engine, world.ws) as conn:
        conn.execute(
            insert(mark_table).values(
                workspace_id=world.ws,
                allocation_id=bill,
                answer="regular",
                created_at=datetime(2027, 4, 11, 8, 0, tzinfo=UTC),
            )
        )
    deps = _deps(app_engine, tmp_path, None)
    run_health_daily(deps, workspace_ids=[world.ws])  # it may store the months before
    with workspace_transaction(world.engine, world.ws) as conn:
        assert conn.execute(select(health_snapshot_table).where(march)).all() == stored
    check = world.query(health.health_check, "2027-03", "2027-03", TODAY)
    assert [(c.allocation_id, c.stored, c.now, c.step) for c in check.one_offs] == [
        (bill, True, False, "mark")
    ]
