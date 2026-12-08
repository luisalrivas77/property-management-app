"""A person's answers about the household's spending (docs/phases/phase-10.md §7.9 (b), (c),
(f); D295 (2), D296, D297): the insert-only `spending_mark` rows (migration 0056).

- **Reads**: the answers in the order stored (`created_at`, then id); the newest per target
  counts (rules/recurring). `one_off_marked` is what services.health.read_months passes to the
  household month, so every reader of the household month (the key figures, the plan, the
  Budget, Haushalt's differences, the daily step, `health-check`) sees the same marks.
- **Writes**: POST /household/one-off-marks answers `one_off` or `regular` on a payment's
  detail panel (phase 10 §7.12 (b), D307: „Als einmalig markieren“, „Doch normal zählen“;
  the candidate search of D297 went): a confirmed private payment booked from HISTORY_START
  to the same day that the household month counts as spending (rules.recurring.series.
  counted: money out, D234's recode applied, `hh_cash` left out). Anything else is a 404,
  as an id of another workspace is: a payment dated after today, a proposed, rejected or
  superseded allocation, a rental line, money in, a cash withdrawal, a privately paid
  purchase cost (D234). A payment in a code one-off in force may be marked; the mark counts
  only while a switch makes the code regular.
  POST /household/recurring-marks answers a series by its payee key and interval `hidden`
  or `shown`; it is not checked against today's series: an answer naming no series is
  stored and ignored by the rule, as one whose payee's recognition changed later is (D296
  (4)). Each answer writes one row and the event `household.mark_recorded` in the same
  transaction; the event carries the allocation id or the interval and the answer, never the
  series key, which is the payee's words.
  POST /household/one-off-marks also takes `auto` (phase 10 §7.18 (g): the payment back to
  the app's decision). POST /household/payee-marks (§7.18 (g)) answers a payment's payee:
  `payee_regular` („Doch normal zählen“ on a payment the AI or the size rule marked) writes,
  in one transaction, `regular` on the allocation and `payee_regular` on its payee key;
  `payee_auto` („wieder automatisch erkennen“) writes `payee_auto` on the key and `auto` on
  the allocation. The key is the line's payee words (rules.matching.payee), read here from
  the allocation, never sent by the client and never written into an event; a payment that
  names no payee gets its allocation answer alone. `payee_auto` also queues the judge job for
  the payment (asked again, D333) while the AI gate is open.
  POST /household/subscription-marks (§7.18 (f) 3, amended 5 Dec 2026) is „Ja, ein Abo“ on
  a payment: `shown` on its payee key and the interval its newest judgement names, the key and
  interval read here, never sent; 404 as above, and for a payment that names no payee or whose
  newest judgement is not a `subscription` (the rule would not read the answer, and an
  append-only row stays).
  POST /household/payee-marks also takes `payee_subscription` („Abo“ in Zu prüfen's card „So
  zählt die Zahlung“, phase 10 §7.35 (a), D455–D457): `auto` on the allocation (so the payee's
  answer decides it) and `payee_subscription` on its payee key, narrowed to what was paid
  (`series_amount`, migration 0069) when the payee is too broad (`too_broad`: the test of
  rule.too_broad, rules.matching.name_hits on the payment's line, two or more categories),
  decided at the write and stored, so a scope never moves later. `payee_regular` and
  `payee_auto` take the scope of the payee answer that counts for the payment (D458) when that
  one is narrowed, so „Normal“ and „Wieder automatisch erkennen“ on a narrowed „Abo“ end it in
  its scope and nowhere else; else no amount, as before.
- **Payee answers** (0061) have a key and no interval: `series_marks` reads only the answers
  with an interval, `payee_marks` the others, so a payee answer never reaches a series.
- `created_at` is the database's clock at the insert (`clock_timestamp()`), so two answers
  are ordered as given even inside one transaction.

Nothing here changes a stored figure: no month is rewritten (§7.9 (c) 3).
"""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection, func, insert, select

from hausbuch.db.tables import spending_judgement as judgement_table
from hausbuch.db.tables import spending_mark as mark_table
from hausbuch.jobs.enqueue import enqueue_judge
from hausbuch.rules.matching import name_hits, payee
from hausbuch.rules.recurring import SeriesMark, newest_allocation_marks, one_off_ids
from hausbuch.rules.recurring.series import PayeeAnswer, PayeeAnswers, SpendingLine, counted
from hausbuch.schemas.enums import AllocationStatus
from hausbuch.schemas.events import EventType, SpendingMarkRecordedEvent
from hausbuch.schemas.judgement import PayeeMarkRequest, SubscriptionMarkRequest
from hausbuch.schemas.recurring import (
    OneOffMarkRequest,
    RecurringInterval,
    SeriesMarkRequest,
    SpendingJudgementKind,
    SpendingMarkAnswer,
    SpendingMarkRecorded,
)

from .allocations import user_id
from .context import CommandContext
from .documents import LOCAL_TIME_ZONE
from .errors import NotFoundError
from .events import append_event
from .workspace_settings import private_ai_allowed

HISTORY_START = date(2026, 1, 1)  # the household's bank history (§7.9 (b) 1)

# --- Reads -------------------------------------------------------------------------------


def _ordered(as_of: datetime | None = None):  # noqa: ANN202
    """The answers in the order stored; `as_of`: only those given by then (health-check)."""
    m = mark_table.c
    query = select(
        m.allocation_id, m.series_key, m.series_interval, m.series_amount, m.answer, m.created_at
    ).order_by(m.created_at, m.id)
    return query if as_of is None else query.where(m.created_at <= as_of)


def allocation_answers(
    conn: Connection, as_of: datetime | None = None
) -> dict[UUID, SpendingMarkAnswer]:
    """The newest answer per answered allocation."""
    m = mark_table.c
    return newest_allocation_marks(
        (r.allocation_id, SpendingMarkAnswer(r.answer))
        for r in conn.execute(_ordered(as_of).where(m.allocation_id.is_not(None)))
    )


def one_off_marked(conn: Connection) -> frozenset[UUID]:
    """The allocations whose newest answer is `one_off` (§7.9 (c) 2)."""
    return one_off_ids(allocation_answers(conn))


def series_marks(conn: Connection, as_of: datetime | None = None) -> list[SeriesMark]:
    """The answers on series (a key and an interval), in the order stored. A payee answer
    (a key, no interval, §7.18 (g)) is none."""
    m = mark_table.c
    return [
        SeriesMark(
            r.series_key,
            RecurringInterval(r.series_interval),
            SpendingMarkAnswer(r.answer),
            r.created_at.astimezone(LOCAL_TIME_ZONE).date(),  # „Läuft noch“'s day (§7.29 (b))
            r.created_at,  # a `mark` series reads the answers after its „Abo“ (§7.35, D461)
        )
        for r in conn.execute(
            _ordered(as_of).where(m.series_key.is_not(None), m.series_interval.is_not(None))
        )
    ]


def payee_marks(conn: Connection, as_of: datetime | None = None) -> list[PayeeAnswer]:
    """The answers on payees (a key, no interval), in the order stored, with the amount a
    narrowed one covers (§7.35 (a), D457) and when it was stored."""
    m = mark_table.c
    return [
        PayeeAnswer(
            r.series_key,
            SpendingMarkAnswer(r.answer),
            None if r.series_amount is None else Decimal(r.series_amount),
            r.created_at,
        )
        for r in conn.execute(
            _ordered(as_of).where(m.series_key.is_not(None), m.series_interval.is_(None))
        )
    ]


def payee_key(name: str | None, purpose: str | None) -> str | None:
    """A payee answer's key: the line's payee words (rules.matching.payee), None for none."""
    words = payee(name, purpose).words
    return " ".join(words) if words else None


# --- Writes ------------------------------------------------------------------------------


def _markable_line(conn: Connection, today: date, allocation_id: UUID):  # noqa: ANN202
    """The line of `allocation_id` when it is a payment that may be marked as of `today`
    (see the module), else None."""
    from .recurring import spending_lines  # it imports this module's reads

    for line in spending_lines(conn, today):
        if line.allocation_id == allocation_id and counted(line):
            return line
    return None


def _markable(conn: Connection, today: date, allocation_id: UUID) -> bool:
    return _markable_line(conn, today, allocation_id) is not None


def _insert(ctx: CommandContext, **values: object) -> SpendingMarkRecorded:
    row = ctx.conn.execute(
        insert(mark_table)
        .values(
            workspace_id=ctx.workspace_id,
            created_by=user_id(ctx),
            created_at=func.clock_timestamp(),
            **values,
        )
        .returning(mark_table.c.id, mark_table.c.answer, mark_table.c.created_at)
    ).one()
    return SpendingMarkRecorded(
        id=row.id, answer=SpendingMarkAnswer(row.answer), created_at=row.created_at
    )


def record_one_off(
    ctx: CommandContext, data: OneOffMarkRequest, today: date
) -> SpendingMarkRecorded:
    """POST /household/one-off-marks (see the module); `today` the Berlin day the GET reads."""
    if not _markable(ctx.conn, today, data.allocation_id):
        raise NotFoundError("allocation", data.allocation_id)
    recorded = _insert(ctx, allocation_id=data.allocation_id, answer=data.answer.value)
    append_event(
        ctx,
        EventType.HOUSEHOLD_MARK_RECORDED,
        recorded.id,
        SpendingMarkRecordedEvent(allocation_id=data.allocation_id, answer=data.answer),
    )
    return recorded


def too_broad(conn: Connection, transaction_id: UUID) -> bool:
    """§7.35 (a), D457 (amended after the review of 8 Dec 2026): whether a payee answer on the
    line would be too broad: the line's own confirmed categories (every part of a split)
    together with those of the confirmed lines a name rule learned from it would hit
    (rules.matching.name_hits over services.matching.name_history, every private account, the
    line's sign) are two or more. The line counts too, so one earlier line in another category
    (the rule card's rule.conflicts) is enough. One line read, one name read."""
    from .matching import load_line, name_history  # services.matching reads the household

    line = load_line(conn, transaction_id)
    if line is None or not line.private:
        return False
    own = {a.category for a in line.current if a.status is AllocationStatus.CONFIRMED}
    hits = {h.category for h in name_hits(line.tx, name_history(conn, line.tx))}
    return len(own | hits) >= 2


def answer_scope(conn: Connection, line: SpendingLine) -> Decimal | None:
    """The amount of the payee answer that counts for `line` when it is narrowed (D458), else
    None: the scope „Normal“ and „Wieder automatisch erkennen“ write in."""
    counting = PayeeAnswers(payee_marks(conn)).counting(line)
    return None if counting is None else counting.amount


def record_payee(ctx: CommandContext, data: PayeeMarkRequest, today: date) -> SpendingMarkRecorded:
    """POST /household/payee-marks (see the module): the allocation's answer and its payee's,
    one transaction; returns the payee's row (the allocation's when the line names no
    payee). Each row has its event; the payee's carries only its answer. „Abo“
    (`payee_subscription`) on a payment that names no payee is a 404: it has no key."""
    line = _markable_line(ctx.conn, today, data.allocation_id)
    if line is None:
        raise NotFoundError("allocation", data.allocation_id)
    key = payee_key(line.payee, line.purpose)
    subscription = data.answer is SpendingMarkAnswer.PAYEE_SUBSCRIPTION
    if subscription and key is None:
        raise NotFoundError("allocation", data.allocation_id)
    # D457, D458 (amended after the review of 8 Dec 2026): every payee answer on a too-broad
    # payee covers the paid amount only; else „Abo“ the payee, the others the counting scope.
    if key is None:
        scope = None
    elif too_broad(ctx.conn, line.transaction_id):
        scope = -line.amount
    elif subscription:
        scope = None
    else:
        scope = answer_scope(ctx.conn, line)
    on_payment = (
        SpendingMarkAnswer.REGULAR
        if data.answer is SpendingMarkAnswer.PAYEE_REGULAR
        else SpendingMarkAnswer.AUTO
    )
    recorded = _insert(ctx, allocation_id=data.allocation_id, answer=on_payment.value)
    append_event(
        ctx,
        EventType.HOUSEHOLD_MARK_RECORDED,
        recorded.id,
        SpendingMarkRecordedEvent(allocation_id=data.allocation_id, answer=on_payment),
    )
    if data.answer is SpendingMarkAnswer.PAYEE_AUTO and private_ai_allowed(ctx.conn):
        # „wieder automatisch erkennen“ asks the model about the payment again (jobs.judge)
        enqueue_judge(ctx.conn, workspace_id=ctx.workspace_id, allocation_id=data.allocation_id)
    if key is None:
        return recorded
    recorded = _insert(ctx, series_key=key[:500], series_amount=scope, answer=data.answer.value)
    append_event(
        ctx,
        EventType.HOUSEHOLD_MARK_RECORDED,
        recorded.id,
        SpendingMarkRecordedEvent(answer=data.answer),
    )
    return recorded


def record_subscription(
    ctx: CommandContext, data: SubscriptionMarkRequest, today: date
) -> SpendingMarkRecorded:
    """POST /household/subscription-marks (see the module)."""
    line = _markable_line(ctx.conn, today, data.allocation_id)
    key = None if line is None else payee_key(line.payee, line.purpose)
    if key is None:
        raise NotFoundError("allocation", data.allocation_id)
    j = judgement_table.c
    newest = ctx.conn.execute(
        select(j.kind, j.interval)
        .where(j.allocation_id == data.allocation_id)
        .order_by(j.created_at.desc(), j.id.desc())
        .limit(1)
    ).first()
    if (
        newest is None
        or newest.kind != SpendingJudgementKind.SUBSCRIPTION.value
        or newest.interval is None
    ):
        raise NotFoundError("allocation", data.allocation_id)
    interval = RecurringInterval(newest.interval)
    return record_series(
        ctx, SeriesMarkRequest(key=key[:500], interval=interval, answer=SpendingMarkAnswer.SHOWN)
    )


def record_series(ctx: CommandContext, data: SeriesMarkRequest) -> SpendingMarkRecorded:
    """POST /household/recurring-marks (see the module)."""
    recorded = _insert(
        ctx, series_key=data.key, series_interval=data.interval.value, answer=data.answer.value
    )
    append_event(
        ctx,
        EventType.HOUSEHOLD_MARK_RECORDED,
        recorded.id,
        SpendingMarkRecordedEvent(interval=data.interval, answer=data.answer),
    )
    return recorded
