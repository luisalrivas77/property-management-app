"""The one-off reading of the household's payments and the AI's judgements on read (docs/phases/
phase-10.md §7.18 (e), (f), (g), (i); D333–D335).

- **Judgements**: the `spending_judgement` rows (migration 0061, append-only), the newest per
  allocation counting (`created_at`, then id). Written by jobs.judge only (`store`), each with
  its `ai_call` and the event `household.spending_judged` (the allocation, kind and
  confidence, never the reason: it may name what was bought).
- **The gate** (D168): while services.workspace_settings.private_ai_allowed is false (the
  switch ai_private_accounts off, or fewer than two members' consent) no judgement counts:
  step 5 of rules/health/one_offs is skipped and no AI series is listed („Without the AI
  gate, step 5 is skipped: marks, series and the size rule decide“, §7.18 (f) 2). The rows
  stay; switching on again counts them again.
- **The reading** (`one_off_reading`): rules/health/one_offs.is_one_off for every spending
  payment services.recurring.spending_lines reads (confirmed private lines from 1 Jan 2026 to
  `today`, counted as rules.recurring.series.counted counts them), with the newest answer on
  the payment, every series the code finds plus the AI's not answered „kein Abo“, the newest
  payee answer on its payee (a payee answer's key compared on its words, rules.matching.
  same_words, so a PayPal merchant and its card line are one), the newest judgement under the
  gate, and the code's median month (rules/health/one_offs.median_month over the same lines).
  Phase 10 §7.35 (a): the payee answers carry their scope (D457, D458), and the payments a
  person's „Abo“ covers are held by its `mark` series (rules.recurring.series.held_by), so step 3
  counts them regular; `abo` says which subscription series holds a payment.
  `one_off_ids` adds the payments a person marked `one_off` that are not counted (as before
  D334, a mark is passed on whatever the line), so the household month reads exactly the
  decided payments; no code counts as one-off (services.health.levers_one_off_codes is ∅).
- **GET /household/one-offs?month=** (`month_one_offs`, frame 14 and 19) and **GET
  /household/one-off-marks?transaction_id=** (`payment_one_offs`, the panel's reason and
  button) read the same reading.

Nothing here writes a stored figure; no month is recaptured (Q-O206).
"""

import calendar
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Row, func, insert, select

from hausbuch import i18n
from hausbuch.db.tables import ai_call as ai_call_table
from hausbuch.db.tables import spending_judgement as judgement_table
from hausbuch.jobs.enqueue import enqueue_judge_due, enqueue_names_due
from hausbuch.rules.budget.budget import is_spending
from hausbuch.rules.health.one_offs import (
    EVERYDAY_CODES,
    KindJudged,
    OneOffDecision,
    Question,
    below_minimum,
    code_months,
    counts,
    is_one_off,
    median_month,
    question,
)
from hausbuch.rules.household.taxonomy import CARD_CODES, DEPOT_CODES
from hausbuch.rules.matching import payee, same_words
from hausbuch.rules.recurring import SeriesMark
from hausbuch.rules.recurring.judgement import Judgement
from hausbuch.rules.recurring.series import (
    PayeeAnswer,
    PayeeAnswers,
    SeriesJudged,
    SpendingLine,
    counted,
    find,
    held_by,
    newest_series_marks,
)
from hausbuch.schemas.ai import AiJob
from hausbuch.schemas.allocation import Allocation, AllocationCategory
from hausbuch.schemas.api import InboxItem, InboxItemKind
from hausbuch.schemas.enums import AccountPurpose
from hausbuch.schemas.events import EventType, SpendingJudgedEvent
from hausbuch.schemas.judgement import (
    MonthOneOffs,
    OneOffPayment,
    OneOffSpan,
    PayeeRegularPayment,
    PaymentDecision,
    PaymentJudgement,
)
from hausbuch.schemas.recurring import (
    OneOffStep,
    PaymentOneOff,
    RecurringInterval,
    SeriesSource,
    SpendingJudgementKind,
    SpendingMarkAnswer,
)

from . import plan_inputs
from .context import CommandContext
from .events import append_event
from .household import first_private_month
from .matching import household_categorize_input, load_line
from .recurring import spending_lines
from .spending_marks import (
    HISTORY_START,
    allocation_answers,
    payee_key,
    payee_marks,
    series_marks,
    too_broad,
)
from .workspace_settings import private_ai_allowed

ZERO = Decimal("0.00")

# --- Judgements --------------------------------------------------------------------------


def newest_judgements(conn: Connection, as_of: datetime | None = None) -> dict[UUID, Judgement]:
    """The newest judgement per allocation (`as_of`: only rows stored by then)."""
    j = judgement_table.c
    query = select(j.allocation_id, j.kind, j.interval, j.confidence, j.reason).order_by(
        j.created_at, j.id
    )
    if as_of is not None:
        query = query.where(j.created_at <= as_of)
    out: dict[UUID, Judgement] = {}
    for r in conn.execute(query):
        out[r.allocation_id] = Judgement(
            SpendingJudgementKind(r.kind),
            None if r.interval is None else RecurringInterval(r.interval),
            Decimal(r.confidence),
            r.reason,
        )
    return out


def series_judged(judgements: Mapping[UUID, Judgement]) -> dict[UUID, SeriesJudged]:
    return {
        i: SeriesJudged(j.kind, j.confidence, j.interval, j.reason) for i, j in judgements.items()
    }


def counted_judgements(conn: Connection) -> dict[UUID, Judgement]:
    """The judgements under the gate (see the module): none while it is closed."""
    return newest_judgements(conn) if private_ai_allowed(conn) else {}


def store(ctx: CommandContext, allocation_id: UUID, judgement: Judgement, ai_call_id: UUID) -> UUID:
    """One spending_judgement row and its event, in the caller's transaction (jobs.judge)."""
    row_id = ctx.conn.execute(
        insert(judgement_table)
        .values(
            workspace_id=ctx.workspace_id,
            allocation_id=allocation_id,
            kind=judgement.kind.value,
            interval=None if judgement.interval is None else judgement.interval.value,
            confidence=judgement.confidence,
            reason=judgement.reason,
            ai_call_id=ai_call_id,
            created_at=func.clock_timestamp(),
        )
        .returning(judgement_table.c.id)
    ).scalar_one()
    append_event(
        ctx,
        EventType.HOUSEHOLD_SPENDING_JUDGED,
        row_id,
        SpendingJudgedEvent(
            allocation_id=allocation_id, kind=judgement.kind, confidence=judgement.confidence
        ),
    )
    return row_id


# --- The reading -------------------------------------------------------------------------


@dataclass(frozen=True)
class Decided:
    """One spending payment's reading: the decision, the app's own decision without the
    person's answers on the payment and its payee (what „wieder automatisch erkennen“ returns
    to), its newest judgement under the gate and whether its payee was set to normal."""

    line: SpendingLine
    decision: OneOffDecision
    auto: OneOffDecision
    judgement: Judgement | None
    payee_regular: bool
    size_checked: bool = True  # False: too little history for the size rule's median
    abo: SeriesSource | None = None  # §7.35 (a): the subscription series holding it (mark, ai)


@dataclass(frozen=True)
class OneOffReading:
    decided: Mapping[UUID, Decided]
    one_off_ids: frozenset[UUID]


def _payee_words(line: SpendingLine) -> tuple[str, ...]:
    return payee(line.payee, line.purpose).words


def _payee_regular(lines: Sequence[SpendingLine], marks: Sequence[PayeeAnswer]) -> set[UUID]:
    """The payments whose counting payee answer (§7.35 (a), D458: the newest on their payee in
    whose scope they are) is payee_regular."""
    read = PayeeAnswers(marks)
    if not read:
        return set()
    out: set[UUID] = set()
    for line in lines:
        answer = read.counting(line)
        if answer is not None and answer.answer is SpendingMarkAnswer.PAYEE_REGULAR:
            out.add(line.allocation_id)
    return out


def reading_from(
    lines: Iterable[SpendingLine],
    answers: Mapping[UUID, SpendingMarkAnswer],
    marks: Iterable[SeriesMark],
    payee_answers: Sequence[PayeeAnswer],
    judgements: Mapping[UUID, Judgement],
    today: date,
    first_month: tuple[int, int] | None,
) -> OneOffReading:
    """The reading over the rows read (see the module); `judgements` already under the gate;
    `first_month`: the household's first month with private data (`history_start`)."""
    lines = list(lines)
    spent = [li for li in lines if counted(li)]
    held = held_by(lines, list(marks), series_judged(judgements), today, payee_answers)
    per_code = code_months(
        (li.booked_on, li.category, li.amount)
        for li in lines
        if is_spending(li.category) and li.category is not AllocationCategory.HH_CASH
    )
    set_regular = _payee_regular(spent, payee_answers)
    decided: dict[UUID, Decided] = {}
    for line in spent:
        j = judgements.get(line.allocation_id)
        median = median_month(per_code.get(line.category, {}), line.booked_on, first_month)
        common = {
            "amount": -line.amount,
            "code": line.category,
            "in_series": line.allocation_id in held,
            "judgement": None if j is None else KindJudged(j.kind, j.confidence),
            "median_month": median,
        }
        payee_regular = line.allocation_id in set_regular
        mark = answers.get(line.allocation_id)
        decided[line.allocation_id] = Decided(
            line=line,
            decision=is_one_off(mark=mark, payee_regular=payee_regular, **common),
            auto=is_one_off(mark=None, payee_regular=False, **common),
            judgement=j,
            payee_regular=payee_regular,
            size_checked=median is not None,
            abo=held.get(line.allocation_id),
        )
    one_off = {i for i, d in decided.items() if d.decision.one_off}
    one_off |= {
        i for i, a in answers.items() if a is SpendingMarkAnswer.ONE_OFF and i not in decided
    }
    return OneOffReading(decided=decided, one_off_ids=frozenset(one_off))


def one_off_reading(
    conn: Connection,
    today: date,
    lines: Sequence[SpendingLine] | None = None,
    *,
    answers_as_of: datetime | None = None,
) -> OneOffReading:
    """The reading as of `today` (see the module). `lines`: services.recurring.spending_lines
    already read for `today`. `answers_as_of`: only the answers and judgements stored by then
    (health-check's reading of a stored month; the lines are today's). Without `lines` and
    `answers_as_of`, one of every page's shared reads (phase 10 §7.23 (a) 2, D350): kept per
    data version and day."""
    if lines is None and answers_as_of is None:
        return plan_inputs.keep(
            conn, ("one_off_reading", today), lambda c: _one_off_reading(c, today, None, None)
        )
    return _one_off_reading(conn, today, lines, answers_as_of)


def _one_off_reading(
    conn: Connection,
    today: date,
    lines: Sequence[SpendingLine] | None,
    answers_as_of: datetime | None,
) -> OneOffReading:
    judged = newest_judgements(conn, answers_as_of) if private_ai_allowed(conn) else {}
    return reading_from(
        kept_spending_lines(conn, today) if lines is None else lines,
        allocation_answers(conn, answers_as_of),
        series_marks(conn, answers_as_of),
        payee_marks(conn, answers_as_of),
        judged,
        today,
        history_start(conn),
    )


def kept_spending_lines(conn: Connection, today: date) -> list[SpendingLine]:
    """services.recurring.spending_lines(conn, today), read once through the end of `today`'s
    month and kept under its tables (phase 10 §7.30 (d), D407): the household month reads the
    one-off reading for today and for the month's end, which read the same lines but for the
    days after today. The lines through a day are exactly those booked on or before it, in the
    same order (booking day first), so each call takes them from the kept month."""
    end = date(today.year, today.month, calendar.monthrange(today.year, today.month)[1])
    lines = plan_inputs.keep(conn, ("spending_lines", end), lambda c: spending_lines(c, end))
    return [line for line in lines if line.booked_on <= today]


def history_start(conn: Connection) -> tuple[int, int] | None:
    """The household's first month with private data, as Health's `first_month` reads it (the
    earliest confirmed private line, not before HISTORY_START), for the size rule's median
    (§7.18 (f) 1 step 6, amended 5 Dec 2026); None while there is none."""
    first = first_private_month(conn)
    if first is None:
        return None
    year, month = (int(p) for p in first.split("-"))
    return max((year, month), (HISTORY_START.year, HISTORY_START.month))


def one_off_ids(conn: Connection, today: date) -> frozenset[UUID]:
    """The payments the household month counts as one-off as of `today` (services.health)."""
    return one_off_reading(conn, today).one_off_ids


# --- Reads for the screens ---------------------------------------------------------------


def _month(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def _source(step: OneOffStep) -> str:
    return {OneOffStep.MARK: "mark", OneOffStep.AI: "ai"}.get(step, "size")


def month_one_offs(
    conn: Connection, month: str, today: date, span: OneOffSpan = OneOffSpan.MONTH
) -> MonthOneOffs:
    """GET /household/one-offs?month=&span= (see the module): the month's one-off payments,
    newest first, and those a person set back to normal although the app would mark them.
    `span` `year` (§7.18 (n) 7): those of the month's year through the month, the months Monat's
    `one_off_year` sums (services.household_differences), so `total` is that figure."""
    first = f"{month[:4]}-01" if span is OneOffSpan.YEAR else month
    reading = one_off_reading(conn, today)
    rows: list[OneOffPayment] = []
    back: list[PayeeRegularPayment] = []
    purposes: dict[UUID, str | None] = {}
    for d in reading.decided.values():
        line = d.line
        if not first <= _month(line.booked_on) <= month:
            continue
        if d.decision.one_off:
            ai = d.decision.step is OneOffStep.AI and d.judgement is not None
            purposes[line.allocation_id] = line.purpose
            rows.append(
                OneOffPayment(
                    allocation_id=line.allocation_id,
                    transaction_id=line.transaction_id,
                    payee=line.payee,
                    booked_on=line.booked_on,
                    category=line.category,
                    amount=-line.amount,
                    source=_source(d.decision.step),  # type: ignore[arg-type]
                    reason=d.judgement.reason if ai and d.judgement else None,
                )
            )
        elif d.auto.one_off and d.decision.step in (OneOffStep.MARK, OneOffStep.PAYEE):
            purposes[line.allocation_id] = line.purpose
            back.append(
                PayeeRegularPayment(
                    allocation_id=line.allocation_id,
                    transaction_id=line.transaction_id,
                    payee=line.payee,
                    booked_on=line.booked_on,
                    category=line.category,
                    amount=-line.amount,
                )
            )
    if rows or back:
        names = _names(conn, today)
        if names:
            rows = [
                r
                if (found := names.of_text(r.payee, purposes.get(r.allocation_id))) is None
                else r.model_copy(update={"name": found.name, "name_source": found.source})
                for r in rows
            ]
            back = [
                r
                if (found := names.of_text(r.payee, purposes.get(r.allocation_id))) is None
                else r.model_copy(update={"name": found.name, "name_source": found.source})
                for r in back
            ]
    order = lambda r: (r.booked_on, str(r.allocation_id))  # noqa: E731
    rows.sort(key=order, reverse=True)
    back.sort(key=order, reverse=True)
    return MonthOneOffs(
        month=month,
        first_month=first,
        total=sum((r.amount for r in rows), ZERO),
        payments=rows,
        set_regular=back,
    )


def payment_one_offs(conn: Connection, today: date, transaction_id: UUID) -> list[PaymentOneOff]:
    """GET /household/one-off-marks?transaction_id= (§7.12 (b), §7.18 (i)): the payment's
    parts that services.spending_marks.record_one_off accepts as of `today`, in booking order,
    each with its newest answer, its judgement and the step that decided it."""
    lines = spending_lines(conn, today)
    if not any(li.transaction_id == transaction_id and counted(li) for li in lines):
        return []
    reading = one_off_reading(conn, today, lines)
    answers = allocation_answers(conn)
    payees = PayeeAnswers(payee_marks(conn))
    broad: bool | None = None  # §7.35 (a), D457: read once, when a part names a payee
    names = None  # §7.55 3, D660: the payee names, read once, when a part names a payee
    out = []
    for line in lines:
        d = reading.decided.get(line.allocation_id)
        if line.transaction_id != transaction_id or d is None:
            continue
        label = _payee_label(line)
        abo_amount = None
        if label is not None:
            counting = payees.counting(line)
            if counting is not None and counting.answer is SpendingMarkAnswer.PAYEE_SUBSCRIPTION:
                # D457 amended: the counting „Abo“'s stored scope as it is (None: every payment)
                abo_amount = counting.amount
            else:
                # no „Abo“ counts: what the POST would write
                if broad is None:
                    broad = too_broad(conn, transaction_id)
                abo_amount = -line.amount if broad else None
        j = d.judgement
        named = None
        if label is not None:
            if names is None:
                names = _names(conn, today)
            named = names.of_text(line.payee, line.purpose)
        out.append(
            PaymentOneOff(
                allocation_id=line.allocation_id,
                category=line.category,
                amount=-line.amount,
                marked=answers.get(line.allocation_id) is SpendingMarkAnswer.ONE_OFF,
                decision=PaymentDecision(
                    one_off=d.decision.one_off,
                    step=d.decision.step,
                    payee_regular=d.payee_regular,
                    auto_one_off=d.auto.one_off,
                    size_checked=d.size_checked,
                    abo=d.abo if d.abo is not SeriesSource.CODE else None,
                ),
                payee=label,
                abo_amount=abo_amount,
                name=None if named is None else named.name,
                name_source=None if named is None else named.source,
                judgement=None
                if j is None
                else PaymentJudgement(
                    kind=j.kind,
                    interval=j.interval,
                    reason=j.reason,
                    counts=counts(KindJudged(j.kind, j.confidence)),
                    below_minimum=below_minimum(KindJudged(j.kind, j.confidence), -line.amount),
                ),
            )
        )
    return out


def _names(conn: Connection, today: date):  # noqa: ANN202  (rules.recurring.names.Names)
    """The payee names in force (services.payee_names, kept per the tables' versions)."""
    from .payee_names import (
        display_payee_names,  # it reads services.recurring, which reads this module
    )
    from .plan_inputs import PlanInputs

    return display_payee_names(PlanInputs(conn, today), today)


def _payee_label(line: SpendingLine) -> str | None:
    """The payee as the card names it (the fixed payments' label, rules.recurring.series), None
    when the line names no payee (no „Abo“ then, §7.35 (a))."""
    if payee_key(line.payee, line.purpose) is None:
        return None
    found = payee(line.payee, line.purpose)
    return found.merchant or (line.payee or "").strip() or " ".join(found.words)


def payment_payee_key(conn: Connection, today: date, allocation_id: UUID) -> str | None:
    """The payee key a payee answer on `allocation_id` stores (its line's words), or None when
    it is no payment that may be marked or names no payee."""
    for line in spending_lines(conn, today):
        if line.allocation_id == allocation_id and counted(line):
            return payee_key(line.payee, line.purpose)
    return None


# --- What the judge job asks (§7.18 (e) 1, 2) ---------------------------------------------

OTHER_PAYMENTS_DAYS = 365  # the same payee's payments of the 12 months before


def judgeable(line: SpendingLine) -> bool:
    """Whether the judge job may ask about a payment: household spending money out (counted:
    no income, transfer, Geldanlage, refund or cash), from HISTORY_START, outside the everyday
    codes and the depot's and card's own codes (§7.18 (e) 1)."""
    return (
        counted(line)
        and line.booked_on >= HISTORY_START
        and line.category not in EVERYDAY_CODES
        and line.category not in DEPOT_CODES
        and line.category not in CARD_CODES
    )


def after_confirmed(ctx: CommandContext, tx: Row, rows: Sequence[Allocation]) -> None:
    """Called by services.allocations when a set is confirmed (by a person, a rule or
    auto-accept): when a part may be judged and the AI gate is open, the judge job for the
    workspace's payments not asked yet is queued in this transaction (once per workspace while
    it waits, jobs.enqueue.enqueue_judge_due). Cheap checks first, from the rows alone; the job
    reads the lines and asks only the payments due (`due_payments`), so queueing for a part the
    household month recodes is harmless."""
    if tx.booking_date < HISTORY_START or not any(_may_judge(a) for a in rows):
        return
    from .allocations import account_purpose  # it calls this function

    if account_purpose(ctx.conn, tx.account_id) is not AccountPurpose.PRIVATE:
        return
    if not private_ai_allowed(ctx.conn):
        return
    enqueue_judge_due(ctx.conn, workspace_id=ctx.workspace_id)
    # Phase 10 §7.55 3, D660: a new payee gets the AI's name (jobs.payee_names), same gate
    enqueue_names_due(ctx.conn, workspace_id=ctx.workspace_id)


def _may_judge(a: Allocation) -> bool:
    """`judgeable` read from a confirmed row: money out on a spending code, not cash, the
    everyday codes or the depot's and card's own codes."""
    return (
        a.amount < 0
        and is_spending(a.category)
        and a.category is not AllocationCategory.HH_CASH
        and a.category not in EVERYDAY_CODES
        and a.category not in DEPOT_CODES
        and a.category not in CARD_CODES
    )


def due_payments(
    conn: Connection,
    lines: Sequence[SpendingLine],
    *,
    only: Iterable[UUID] | None = None,
    again: bool = False,
    limit: int | None = None,
) -> list[SpendingLine]:
    """The judgeable payments not asked yet, oldest booking first, at most `limit`: no
    judgement stored and no judge call naming the allocation (jobs.judge writes its id into
    every judge call's `output`: a refused or failed answer is not asked again by the
    catch-up; a re-booked payment, a new allocation, is). `only`: these allocations; `again`:
    asked again whatever was asked before („wieder automatisch erkennen“)."""
    wanted = None if only is None else set(only)
    candidates = [
        li for li in lines if judgeable(li) and (wanted is None or li.allocation_id in wanted)
    ]
    if candidates and not again:
        ids = [li.allocation_id for li in candidates]
        judged = set(
            conn.execute(
                select(judgement_table.c.allocation_id).where(
                    judgement_table.c.allocation_id.in_(ids)
                )
            ).scalars()
        )
        c = ai_call_table.c
        named = c.output["allocation_id"].astext
        asked = {
            UUID(r)
            for r in conn.execute(
                select(named).where(c.job == AiJob.JUDGE.value, named.in_([str(i) for i in ids]))
            ).scalars()
        }
        candidates = [li for li in candidates if li.allocation_id not in judged | asked]
    candidates.sort(key=lambda li: (li.booked_on, str(li.allocation_id)))
    return candidates if limit is None else candidates[:limit]


def judge_input(
    conn: Connection, line: SpendingLine, lines: Sequence[SpendingLine], today: date
) -> dict[str, Any]:
    """The request's data for one payment (§7.18 (e) 2), minimised as services.matching's
    household input (payee and purpose scrubbed of IBANs and tenant names, the IBAN's last four
    characters, the account's kind) plus the allocation's own amount and confirmed code, the
    same payee's other payments of the 12 months before (date and amount only) and whether a
    series of the code holds it (its interval). Nothing else: no id, label or owner."""
    loaded = load_line(conn, line.transaction_id)
    if loaded is None:  # unreachable: the line was read in the same transaction
        raise LookupError("line")
    base = household_categorize_input(conn, loaded)
    words = _payee_words(line)
    since = line.booked_on - timedelta(days=OTHER_PAYMENTS_DAYS)
    others = [
        {"date": li.booked_on.isoformat(), "amount": str(li.amount)}
        for li in lines
        if words
        and li.allocation_id != line.allocation_id
        and counted(li)
        and since <= li.booked_on <= line.booked_on
        and same_words(_payee_words(li), words)
    ]
    interval = None
    for found in find(lines, today):
        if any(li.allocation_id == line.allocation_id for li in found.lines):
            interval = found.rhythm.interval.value
            break
    return {
        "counterparty_name": base.counterparty_name,
        "purpose": base.purpose,
        "iban_last4": base.iban_last4,
        "amount": str(line.amount),
        "booking_date": line.booked_on.isoformat(),
        "account_kind": base.account_kind,
        "category": line.category.value,
        "other_payments": others,
        "series": None if interval is None else {"interval": interval},
    }


# --- Zu prüfen (§7.18 (e) 5, Q-O204) --------------------------------------------------------

TEXTS = i18n.Texts(
    "judgements",
    {
        "one_off_question": ("Einmalig?", "One-off?"),
        "subscription_question": ("Ein Abo?", "A subscription?"),
        "one_off_reasoning": (
            "Die KI hält diese Zahlung für eine einmalige Ausgabe, ist sich aber nicht sicher: "
            "„{reason}“. Zählt sie als einmalig?",
            "The AI thinks this payment is a one-off, but it is not sure: “{reason}”. Does it "
            "count as one-off?",
        ),
        "subscription_reasoning": (
            "Die KI hält diese Zahlung für ein Abo, ist sich aber nicht sicher: „{reason}“. "
            "Ist es ein Abo oder ein Vertrag?",
            "The AI thinks this payment is a subscription, but it is not sure: “{reason}”. Is "
            "it a subscription or a contract?",
        ),
    },
)


def _series_answered(d: Decided, answered: set[tuple[str, RecurringInterval]]) -> bool:
    """Whether a person answered the subscription a „Ein Abo?“ would ask about."""
    j = d.judgement
    if j is None or j.kind is not SpendingJudgementKind.SUBSCRIPTION or j.interval is None:
        return False
    key = payee_key(d.line.payee, d.line.purpose)
    return key is not None and (key[:500], j.interval) in answered


def _question(d: Decided) -> Question | None:
    j = d.judgement
    judged = None if j is None else KindJudged(j.kind, j.confidence)
    return question(d.decision, judged, -d.line.amount)


def spending_kind_items(conn: Connection, today: date) -> list[InboxItem]:
    """Zu prüfen's „Einmalig?“ and „Ein Abo?“ (§7.18 (e) 5, amended by (n) 4): one item per
    payment rules/health/one_offs.question asks about: its newest judgement under the gate is
    `one_off_purchase` below its threshold on a payment of at least AI_ONE_OFF_MIN that the
    size rule or nothing decides (so never a code that recurs by nature, an everyday code, a
    series or an answered payment), or `subscription` below its threshold that the size rule,
    nothing or its category decides. Dated by the judgement; answered on the payment's panel
    (`transaction_id`) with the buttons of (g), which end the item. A `running` judgement is
    never asked. „Ein Abo?“ also ends for good once the payee key and interval carry any answer
    (`shown` or `hidden`): „Kein Abo“ after „Ja, ein Abo“ does not ask again (§7.18 (e) 5
    amended)."""
    if not private_ai_allowed(conn):
        return []
    reading = one_off_reading(conn, today)
    answered = set(newest_series_marks(series_marks(conn)))
    asked = {
        i: d
        for i, d in reading.decided.items()
        if _question(d) is not None and not _series_answered(d, answered)
    }
    if not asked:
        return []
    j = judgement_table.c
    dated: dict[UUID, datetime] = {}
    for r in conn.execute(
        select(j.allocation_id, j.created_at)
        .where(j.allocation_id.in_(list(asked)))
        .order_by(j.created_at, j.id)
    ):
        dated[r.allocation_id] = r.created_at
    items = []
    for i, d in asked.items():
        assert d.judgement is not None
        one_off = d.judgement.kind is SpendingJudgementKind.ONE_OFF_PURCHASE
        kind = "one_off" if one_off else "subscription"
        items.append(
            InboxItem(
                kind=InboxItemKind.SPENDING_KIND,
                created_at=dated[i],
                reasoning=TEXTS(f"{kind}_reasoning", reason=d.judgement.reason),
                question=TEXTS(f"{kind}_question"),
                transaction_id=d.line.transaction_id,
            )
        )
    return items
