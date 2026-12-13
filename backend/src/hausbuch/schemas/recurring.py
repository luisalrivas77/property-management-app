"""Recurring payments and single payments marked one-off (docs/phases/phase-10.md §7.9 (b),
(c), (f); D296, D297).

Every figure is computed on read by rules/recurring from the confirmed private lines; only a
person's answers are stored, one insert-only `spending_mark` row each (migration 0056), the
newest answer per target counting. Amounts are what was paid, positive.
"""

from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, SerializerFunctionWrapHandler, model_serializer, model_validator

from .allocation import AllocationCategory
from .common import Money, NonNegativeMoney, Schema
from .health import GroupPayment, NameSource, PayeeNameText, YearMonth


class RecurringInterval(StrEnum):
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    YEARLY = "yearly"


class RecurringState(StrEnum):
    """`active`: at most one interval without a payment; `maybe_ended`: two („Vielleicht
    beendet“). Three or more: the series is left out of every list."""

    ACTIVE = "active"
    MAYBE_ENDED = "maybe_ended"


class SpendingMarkAnswer(StrEnum):
    """A person's answer (§7.9 (f)): `one_off` and `regular` on a single payment (an
    allocation, (c)); `hidden` („kein Abo“) and `shown` („Wieder anzeigen“) on a series (its
    payee key and interval, (b))."""

    ONE_OFF = "one_off"
    REGULAR = "regular"
    HIDDEN = "hidden"
    SHOWN = "shown"
    # Phase 10 §7.18 (g) (migration 0061; stored and read by part (ii), not yet taken by any
    # request): a payment back to the app's decision, and the answers on a payee (its key, no
    # interval).
    AUTO = "auto"
    PAYEE_REGULAR = "payee_regular"
    PAYEE_AUTO = "payee_auto"
    # Phase 10 §7.29 (b), D391, D392 (migration 0066), on a series: „Kein Abo“ on a series the
    # code found (`hidden` stays „Abo beendet“ there, and „Kein Abo“ on an AI series), and
    # „Läuft noch“ (the series runs; its missed payment asked no more until the next one)
    NOT_SUBSCRIPTION = "not_subscription"
    RUNNING = "running"
    # Phase 10 §7.35 (a), D456 (migration 0069): „Abo“ on a payment, on its payee (its key, no
    # interval, the amount when the payee is too broad, D457): every payment it covers counts as
    # the subscription, past and future; a newer payee answer in its scope ends it (D458).
    PAYEE_SUBSCRIPTION = "payee_subscription"


class SpendingJudgementKind(StrEnum):
    """spending_judgement.kind (phase 10 §7.18 (e), D333, migration 0061): what the AI says a
    household payment is."""

    ONE_OFF_PURCHASE = "one_off_purchase"
    SUBSCRIPTION = "subscription"
    RUNNING = "running"


class OneOffStep(StrEnum):
    """Which step of rules/health/one_offs.is_one_off decided a payment (phase 10 §7.18 (f) 1,
    D334), first match wins."""

    MARK = "mark"
    EVERYDAY = "everyday"
    SERIES = "series"
    PAYEE = "payee"
    CATEGORY = "category"  # amended 5 Dec 2026 (§7.18 (n) 2): a code that recurs by nature
    AI = "ai"
    SIZE = "size"
    NONE = "none"


# Phase 10 §7.18 (g): `auto` puts a payment back to the app's decision.
ALLOCATION_ANSWERS = frozenset(
    {SpendingMarkAnswer.ONE_OFF, SpendingMarkAnswer.REGULAR, SpendingMarkAnswer.AUTO}
)
PAYEE_ANSWERS = frozenset(
    {
        SpendingMarkAnswer.PAYEE_REGULAR,
        SpendingMarkAnswer.PAYEE_AUTO,
        SpendingMarkAnswer.PAYEE_SUBSCRIPTION,
    }
)
SERIES_ANSWERS = frozenset(
    {
        SpendingMarkAnswer.HIDDEN,
        SpendingMarkAnswer.SHOWN,
        SpendingMarkAnswer.NOT_SUBSCRIPTION,
        SpendingMarkAnswer.RUNNING,
    }
)
# §7.29 (b), D391: the answers that take a series off the lists and the Budget (under `hidden`)
HIDING_ANSWERS = frozenset({SpendingMarkAnswer.HIDDEN, SpendingMarkAnswer.NOT_SUBSCRIPTION})

# A series' payee key (rules.matching.payee_key): upper-case words, never empty.
SeriesKey = Annotated[str, Field(min_length=1, max_length=500)]


class SeriesSource(StrEnum):
    """Who found a series (phase 10 §7.18 (f) 3, D335): `code` D296's detection, `ai` a
    subscription the AI recognised on a payee the code finds no series for („KI: Abo“)."""

    CODE = "code"
    AI = "ai"
    # Phase 10 §7.35 (a), D459: the payments a person's „Abo“ on their payee covers
    MARK = "mark"


class RecurringSeries(Schema):
    """One payee paid at one interval (D296). `change` is the newest amount less the one the
    series held before, with `since` the month of the first payment at the new amount; both
    None without a price change. `sources` are the allocations behind it, oldest first;
    `lines` the same payments for the panel (filled by the service)."""

    key: SeriesKey
    label: str
    interval: RecurringInterval
    state: RecurringState
    last_amount: NonNegativeMoney
    last_on: date
    yearly_total: NonNegativeMoney
    change: Money | None = None
    since: YearMonth | None = None
    # Phase 10 §7.27 (c), D380: the amount before the change (the panel's „Bis <Monat>“), set
    # exactly with `change`; left out of the answer when None
    before: NonNegativeMoney | None = None
    payments: int = Field(ge=1)
    sources: list[UUID] = Field(default_factory=list)
    lines: list[GroupPayment] = Field(default_factory=list)
    # Phase 10 §7.18 (f) 3, D335: an AI series has `source` ai, the AI's reason, and may hold a
    # single payment („erst 1 Zahlung“); a code series at least two.
    source: SeriesSource = SeriesSource.CODE
    reason: str | None = None
    # Phase 10 §7.29 (b), D391: True on a hidden series answered „Kein Abo“
    # (`not_subscription`), not „Abo beendet“; left out of the answer otherwise
    not_subscription: bool | None = None
    # Phase 10 §7.55 3, D660: the payee group's name, a member's (`person`) or the AI's (`ai`);
    # None while it has none (the screen shows `label`, as before)
    name: PayeeNameText | None = None
    name_source: NameSource | None = None

    @model_serializer(mode="wrap")
    def _without_no_before(self, handler: SerializerFunctionWrapHandler):
        # No return annotation: pydantic then keeps the fields' JSON schema for the answer.
        data = handler(self)
        if isinstance(data, dict):
            if data.get("before") is None:
                data.pop("before", None)
            if not data.get("not_subscription"):
                data.pop("not_subscription", None)
        return data

    @model_validator(mode="after")
    def _change(self) -> Self:
        if (self.change is None) != (self.since is None):
            raise ValueError("a price change carries its month, and only a change does")
        if self.before is not None and self.change is None:
            raise ValueError("the amount before a change comes only with a change")
        if self.source is SeriesSource.CODE and self.payments < 2:
            raise ValueError("a series the code found holds at least two payments")
        return self


class RecurringPayments(Schema):
    """GET /household/recurring (§7.9 (b) 5). `series`: the shown ones, price changes first;
    `hidden`: the ones a person marked „kein Abo“. `count` and `yearly_total` are over the
    shown active series (a series that may have ended is not counted). `yearly_detectable`
    is false while the history is shorter than 350 days: no yearly series can be found yet."""

    as_of: date
    history_start: date | None = None
    yearly_detectable: bool
    count: int = Field(ge=0)
    yearly_total: NonNegativeMoney
    series: list[RecurringSeries] = Field(default_factory=list)
    hidden: list[RecurringSeries] = Field(default_factory=list)


class PayeeNameSet(Schema):
    """POST /household/payee-names (phase 10 §7.55 3, D660): a member names a payee group, or
    confirms the AI's name by sending it. The group by `key` (a series' key, or a payment's
    payee key: any payee key of the group) or by `allocation_id` (one of its payments),
    exactly one of them."""

    key: SeriesKey | None = None
    allocation_id: UUID | None = None
    name: PayeeNameText

    @model_validator(mode="after")
    def _one(self) -> Self:
        if (self.key is None) == (self.allocation_id is None):
            raise ValueError("a payee by its key or by one of its payments, exactly one")
        if not self.name.strip():
            raise ValueError("a name is not empty")
        return self


class PayeeNameRead(Schema):
    """The name stored: the payee group's key, the name and its source (`person`)."""

    key: SeriesKey
    name: PayeeNameText
    name_source: NameSource


class OneOffMarkRequest(Schema):
    """POST /household/one-off-marks: a person's answer on one confirmed private payment."""

    allocation_id: UUID
    answer: SpendingMarkAnswer

    @model_validator(mode="after")
    def _answer(self) -> Self:
        if self.answer not in ALLOCATION_ANSWERS:
            raise ValueError("a payment is answered one_off, regular or auto")
        return self


class SeriesMarkRequest(Schema):
    """POST /household/recurring-marks: „Abo beendet“ / „kein Abo“ (`hidden`), „Wieder
    anzeigen“ (`shown`), „Kein Abo“ on a series the code found (`not_subscription`) or „Läuft
    noch“ (`running`, §7.29 (b)) on a series, by its payee key and interval."""

    key: SeriesKey
    interval: RecurringInterval
    answer: SpendingMarkAnswer

    @model_validator(mode="after")
    def _answer(self) -> Self:
        if self.answer not in SERIES_ANSWERS:
            raise ValueError("a series is answered hidden, shown, not_subscription or running")
        return self


class SpendingMarkRecorded(Schema):
    """The answer as stored: the row's id and when."""

    id: UUID
    answer: SpendingMarkAnswer
    created_at: datetime


class PaymentJudgement(Schema):
    """The AI's newest kind of a payment as a panel shows it: `counts` is whether it is at its
    threshold (Q-O204: high only)."""

    kind: SpendingJudgementKind
    interval: RecurringInterval | None
    reason: str
    counts: bool
    # §7.18 (n) 3 (amended 5 Dec 2026): a one-off purchase on a payment below AI_ONE_OFF_MIN,
    # which the AI's one-off never makes one-off whatever its confidence
    below_minimum: bool = False


class PaymentDecision(Schema):
    """Why a payment counts as it does (GET /household/one-off-marks, §7.18 (i)): the step of
    rules/health/one_offs that decided and whether it is one-off; `payee_regular` whether a
    person set its payee to normal."""

    one_off: bool
    step: OneOffStep
    payee_regular: bool = False
    # What the app decides without the person's answers (on the payment and its payee): the
    # panel offers „Doch normal zählen“ when it is one-off, „wieder automatisch erkennen“ when
    # a person's answer overrides it.
    auto_one_off: bool = False
    # False when the size rule could not compare the payment (fewer than three months of
    # history, §7.18 (f) 1 step 6 amended): the panel says so instead of „nicht groß genug“.
    size_checked: bool = True
    # Phase 10 §7.35 (a), D455: the subscription series that holds the payment, `mark` (a
    # person's „Abo“ on its payee, D459) or `ai` (D335); None for none and for a series of the
    # code („feste Zahlung“, which „So zählt die Zahlung“ shows as Normal).
    abo: SeriesSource | None = None


class PaymentOneOff(Schema):
    """GET /household/one-off-marks?transaction_id= (phase 10 §7.12 (b), D307; §7.18 (i)): one
    part of a private payment that may be marked, as of today (the parts POST
    /household/one-off-marks accepts; a payment with none gets no button). `marked`: its
    newest answer is `one_off`; `decision`: whether it counts as one-off and the step of
    rules/health/one_offs that decided it; `judgement`: the AI's newest kind under the gate.
    What was paid, positive."""

    allocation_id: UUID
    category: AllocationCategory
    amount: NonNegativeMoney
    marked: bool
    decision: PaymentDecision
    judgement: PaymentJudgement | None = None
    # Phase 10 §7.35 (a), D455–D457: „Abo“ is offered when the part names a payee (`payee`, as
    # the fixed payments list names it); `abo_amount` is the amount its „Abo“ covers when the
    # payee is too broad (D457: the payee's earlier lines were confirmed under two or more
    # categories), or the amount of the scoped „Abo“ in force; None: every payment to the payee.
    payee: str | None = None
    abo_amount: NonNegativeMoney | None = None
    # Phase 10 §7.55 3, D660 (the payment panel's „Name ändern“, §7.56): the payee group's name
    # in force (a person's, else the AI's), as GET /household/recurring names its payments;
    # None without a payee or a name.
    name: str | None = None
    name_source: NameSource | None = None
