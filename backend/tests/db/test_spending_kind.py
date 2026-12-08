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
from hausbuch.jobs.enqueue import JUDGE_DUE_TASK, JUDGE_LOCK, JUDGE_TASK
from hausbuch.jobs.health_daily import run_health_daily
from hausbuch.jobs.judge import run_judge
from hausbuch.schemas.allocation import (
    AllocationCategory,
    AllocationDraft,
    AllocationMethod,
    AllocationSet,
)
from hausbuch.schemas.api import InboxItemKind
from hausbuch.schemas.judgement import PayeeMarkRequest, SubscriptionMarkRequest
from hausbuch.schemas.recurring import (
    OneOffMarkRequest,
    OneOffStep,
    RecurringInterval,
    SeriesMarkRequest,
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
from hausbuch.services.errors import NotFoundError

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
    """The queue is session-wide and every judge job takes one lock: none before, none after."""

    def clear():
        with app_engine.begin() as conn:
            conn.execute(
                text("DELETE FROM procrastinate_jobs WHERE task_name IN (:t, :d)"),
                {"t": JUDGE_TASK, "d": JUDGE_DUE_TASK},
            )

    clear()
    yield
    clear()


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
    assert [(m.key, m.answer, m.amount) for m in world.query(spending_marks.payee_marks)] == [
        ("WERKSTATT BEISPIEL", A.PAYEE_REGULAR, None)  # §7.35 (a): a payee answer has its scope
    ]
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


def test_luis_test_eating_out_and_small_purchases_are_never_one_off(
    world, private, app_engine, tmp_path
):
    """§7.18 (n) 2–4 (Luis's test of 5 Dec 2026): the AI's sure one-off on fast food and on a
    purchase under 150 € counts nothing; Zu prüfen asks „Einmalig?“ only for the unsure laptop,
    not for the unsure restaurant bill or the unsure 54 € order. The judgements stay stored."""
    _base(world, private)
    _, burger = _line(world, private, date(2027, 3, 6), "-14.49", "Burgerhaus", C.HH_FAST_FOOD)
    _, cable = _line(world, private, date(2027, 3, 7), "-109.49", "Technikladen", C.HH_ELECTRONICS)
    _, dinner = _line(world, private, date(2027, 3, 8), "-186.00", "Trattoria", C.HH_RESTAURANT)
    _, order = _line(world, private, date(2027, 3, 9), "-54.04", "Versand", C.HH_ONLINE_SHOPPING)
    _, laptop = _line(world, private, date(2027, 3, 10), "-899.00", "Technik", C.HH_ELECTRONICS)
    _consent(world)
    client = FakeModelClient(
        [
            _answer("one_off_purchase", "high", "Burger"),
            _answer("one_off_purchase", "high", "Kabel"),
            _answer("one_off_purchase", "medium", "Abendessen"),
            _answer("one_off_purchase", "medium", "Bestellung"),
            _answer("one_off_purchase", "medium", "Laptop"),
        ]
    )
    assert run_judge(_deps(app_engine, tmp_path, client), workspace_id=world.ws).judged == 5
    assert len(world.query(lambda c: c.execute(select(judgement_table.c.id)).all())) == 5
    reading = world.query(judgements.one_off_reading, TODAY)
    steps = {
        i: (reading.decided[i].decision.one_off, reading.decided[i].decision.step)
        for i in (burger, cable, dinner, order, laptop)
    }
    assert steps[burger] == (False, OneOffStep.CATEGORY)
    assert steps[cable] == (False, OneOffStep.NONE)
    assert steps[dinner] == (False, OneOffStep.CATEGORY)
    assert steps[order] == (False, OneOffStep.NONE)
    # the laptop is one-off by size (899 € against a month of 0) and still asked about
    assert steps[laptop] == (True, OneOffStep.SIZE)
    month = world.query(judgements.month_one_offs, "2027-03", TODAY)
    assert [p.allocation_id for p in month.payments] == [laptop]
    (item,) = world.query(judgements.spending_kind_items, TODAY)
    assert item.question == "Einmalig?"
    assert item.transaction_id == reading.decided[laptop].line.transaction_id
    # the panel says why the small one does not count
    tx = reading.decided[cable].line.transaction_id
    (part,) = world.query(judgements.payment_one_offs, TODAY, tx)
    assert part.judgement is not None and part.judgement.below_minimum and part.judgement.counts


def test_no_stored_month_is_rewritten(world, private, app_engine, tmp_path):
    """Q-O206: a month stored before stays as stored, and the daily task stores no new row
    for it although its one-offs read differently now; health-check names the payment. (A
    furniture bill the size rule marks; until Q-O209 (a) this was a car service, which now
    recurs by nature and is never one-off by size.)"""
    _base(world, private)
    _, bill = _line(world, private, date(2027, 3, 18), "-870.00", "Moebelhaus Beispiel", C.HH_HOME)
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


def _due_jobs(world: World) -> list[str]:
    """The waiting judge_spending_due jobs of this workspace (the queue is shared)."""
    return world.query(
        lambda c: (
            c.execute(
                text(
                    "SELECT lock FROM procrastinate_jobs WHERE task_name = :t AND status = 'todo'"
                    " AND args->>'workspace_id' = :ws"
                ),
                {"t": JUDGE_DUE_TASK, "ws": str(world.ws)},
            )
            .scalars()
            .all()
        )
    )


def test_the_size_rule_reads_only_months_of_history(world, private):
    """§7.18 (f) 1 step 6 amended: the household's history starts in April 2026 (_base), so a
    400 € purchase in May 2026 has one month of history before it and no size step, while the
    same purchase in March 2027 (eleven months, a median of 0) is one-off by size."""
    _base(world, private)
    _, may = _line(world, private, date(2026, 5, 20), "-400.00", "Technikladen", C.HH_ELECTRONICS)
    _, march = _line(world, private, date(2027, 3, 20), "-400.00", "Technikladen", C.HH_ELECTRONICS)
    reading = world.query(judgements.one_off_reading, TODAY)
    assert world.query(judgements.history_start) == (2026, 4)
    assert reading.decided[may].decision.step is OneOffStep.NONE
    assert not reading.decided[may].decision.one_off
    assert not reading.decided[may].size_checked and reading.decided[march].size_checked
    (part,) = world.query(
        judgements.payment_one_offs, TODAY, reading.decided[may].line.transaction_id
    )
    assert part.decision.size_checked is False
    assert reading.decided[march].decision.step is OneOffStep.SIZE
    assert reading.decided[march].decision.one_off
    assert world.query(judgements.one_off_ids, TODAY) == {march}


def test_a_confirmed_spending_line_queues_one_judge_run(world, private):
    """§7.18 (e) 1: judged right after confirmation, one waiting job per workspace; never
    while the gate is closed, and never for a line the job would not ask about."""
    _line(world, private, date(2027, 3, 2), "-49.00", "Technikladen", C.HH_ELECTRONICS)
    assert _due_jobs(world) == []  # the gate is closed
    _consent(world)
    _line(world, private, date(2027, 3, 3), "-180.00", "Markt Beispiel", C.HH_GROCERIES)
    _line(world, private, date(2027, 3, 4), "3100.00", "Arbeitgeber", C.HH_SALARY)
    _line(world, private, date(2025, 12, 4), "-80.00", "Technikladen", C.HH_ELECTRONICS)
    assert _due_jobs(world) == []  # everyday, income, before the history
    _line(world, private, date(2027, 3, 5), "-59.00", "Technikladen", C.HH_ELECTRONICS)
    assert _due_jobs(world) == [JUDGE_LOCK]
    # a second confirmation while the job waits adds none; a proposed set confirmed later
    # (allocations.confirm_proposed) reaches the same hook
    tx = private.line(date(2027, 3, 6), "-25.00", name="Sportverein Beispiel")
    world.cmd(
        allocations.record_set,
        AllocationSet(
            transaction_id=tx,
            allocations=[AllocationDraft(amount=Decimal("-25.00"), category=C.HH_SPORT)],
            method=AllocationMethod.USER,
            confidence=Decimal("1.000"),
        ),
        confirm=False,
        auto=False,
    )
    world.cmd(allocations.confirm_proposed, tx)
    assert _due_jobs(world) == [JUDGE_LOCK]
    world.query(
        lambda c: c.execute(
            text(
                "UPDATE procrastinate_jobs SET status = 'doing'"
                " WHERE task_name = :t AND args->>'workspace_id' = :ws"
            ),
            {"t": JUDGE_DUE_TASK, "ws": str(world.ws)},
        )
    )
    tx2 = private.line(date(2027, 3, 7), "-25.00", name="Sportverein Beispiel")
    _booked(world, tx2, "-25.00", C.HH_SPORT)
    assert _due_jobs(world) == [JUDGE_LOCK]  # a running job may have read the lines before


def test_ja_ein_abo_makes_an_unsure_subscription_a_fixed_payment(
    world, private, app_engine, tmp_path
):
    """§7.18 (f) 3 amended: „Ein Abo?“ answered „Ja, ein Abo“ records `shown` on the payee key
    and the judgement's interval; the payment joins the AI's series and the question ends.
    „Kein Abo“ afterwards takes it out again."""
    _base(world, private)
    _, debit = _line(world, private, date(2027, 3, 3), "-8.99", "Streamdienst Vier", C.HH_STREAMING)
    _consent(world)
    client = FakeModelClient([_answer("subscription", "medium", "vielleicht ein Abo", "monthly")])
    assert run_judge(_deps(app_engine, tmp_path, client), workspace_id=world.ws).judged == 1
    (item,) = world.query(judgements.spending_kind_items, TODAY)
    assert item.question == "Ein Abo?"
    assert not [
        s
        for s in world.query(recurring.recurring_payments, TODAY).series
        if s.source is SeriesSource.AI
    ]

    stored = world.cmd(
        spending_marks.record_subscription, SubscriptionMarkRequest(allocation_id=debit), TODAY
    )
    assert stored.answer is A.SHOWN
    key, interval = world.query(
        lambda c: c.execute(
            select(mark_table.c.series_key, mark_table.c.series_interval).where(
                mark_table.c.id == stored.id
            )
        ).one()
    )
    assert (key, interval) == ("STREAMDIENST VIER", "monthly")
    reading = world.query(judgements.one_off_reading, TODAY)
    assert reading.decided[debit].decision.step is OneOffStep.SERIES
    (series,) = [
        s
        for s in world.query(recurring.recurring_payments, TODAY).series
        if s.source is SeriesSource.AI
    ]
    assert series.key == key and series.interval is RecurringInterval.MONTHLY
    assert world.query(judgements.spending_kind_items, TODAY) == []

    world.cmd(
        spending_marks.record_series,
        SeriesMarkRequest(key=key, interval=RecurringInterval.MONTHLY, answer=A.HIDDEN),
    )
    reading = world.query(judgements.one_off_reading, TODAY)
    # §7.18 (n) 2: streaming recurs by nature, so without the series its step is `category`
    assert reading.decided[debit].decision.step is OneOffStep.CATEGORY
    # a person's answer is final: „Ein Abo?“ is not asked again (§7.18 (e) 5 amended)
    assert world.query(judgements.spending_kind_items, TODAY) == []


def test_ja_ein_abo_on_a_line_that_cannot_be_marked_is_404(world, private, app_engine, tmp_path):
    """Income, and a payment whose judgement is not a subscription: nothing stored."""
    tx = private.line(date(2027, 3, 3), "3100.00", name="Arbeitgeber")
    income = _booked(world, tx, "3100.00", C.HH_SALARY)
    _, laptop = _line(world, private, date(2027, 3, 4), "-899.00", "Technikladen", C.HH_ELECTRONICS)
    _consent(world)
    client = FakeModelClient([_answer("one_off_purchase", "medium", "vielleicht einmalig")])
    assert run_judge(_deps(app_engine, tmp_path, client), workspace_id=world.ws).judged == 1
    for allocation in (income, laptop):
        with pytest.raises(NotFoundError):
            world.cmd(
                spending_marks.record_subscription,
                SubscriptionMarkRequest(allocation_id=allocation),
                TODAY,
            )
    assert world.query(lambda c: c.execute(select(mark_table.c.id)).all()) == []
