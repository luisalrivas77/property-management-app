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

from pydantic import Field, model_validator

from .allocation import AllocationCategory
from .common import Money, NonNegativeMoney, Schema
from .health import GroupPayment, YearMonth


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
    AI = "ai"
    SIZE = "size"
    NONE = "none"


# Phase 10 §7.18 (g): `auto` puts a payment back to the app's decision.
ALLOCATION_ANSWERS = frozenset(
    {SpendingMarkAnswer.ONE_OFF, SpendingMarkAnswer.REGULAR, SpendingMarkAnswer.AUTO}
)
PAYEE_ANSWERS = frozenset({SpendingMarkAnswer.PAYEE_REGULAR, SpendingMarkAnswer.PAYEE_AUTO})
SERIES_ANSWERS = frozenset({SpendingMarkAnswer.HIDDEN, SpendingMarkAnswer.SHOWN})

# A series' payee key (rules.matching.payee_key): upper-case words, never empty.
SeriesKey = Annotated[str, Field(min_length=1, max_length=500)]


class SeriesSource(StrEnum):
    """Who found a series (phase 10 §7.18 (f) 3, D335): `code` D296's detection, `ai` a
    subscription the AI recognised on a payee the code finds no series for („KI: Abo“)."""

    CODE = "code"
    AI = "ai"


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
    payments: int = Field(ge=1)
    sources: list[UUID] = Field(default_factory=list)
    lines: list[GroupPayment] = Field(default_factory=list)
    # Phase 10 §7.18 (f) 3, D335: an AI series has `source` ai, the AI's reason, and may hold a
    # single payment („erst 1 Zahlung“); a code series at least two.
    source: SeriesSource = SeriesSource.CODE
    reason: str | None = None

    @model_validator(mode="after")
    def _change(self) -> Self:
        if (self.change is None) != (self.since is None):
            raise ValueError("a price change carries its month, and only a change does")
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
    """POST /household/recurring-marks: „kein Abo“ (`hidden`) or „Wieder anzeigen“
    (`shown`) on a series, by its payee key and interval."""

    key: SeriesKey
    interval: RecurringInterval
    answer: SpendingMarkAnswer

    @model_validator(mode="after")
    def _answer(self) -> Self:
        if self.answer not in SERIES_ANSWERS:
            raise ValueError("a series is answered hidden or shown")
        return self


class SpendingMarkRecorded(Schema):
    """The answer as stored: the row's id and when."""

    id: UUID
    answer: SpendingMarkAnswer
    created_at: datetime


class PaymentOneOff(Schema):
    """GET /household/one-off-marks?transaction_id= (phase 10 §7.12 (b), D307): one part of a
    private payment that „Als einmalig markieren“ may mark, as of today (the parts POST
    /household/one-off-marks accepts; a payment with none gets no button). `marked`: its newest
    answer is `one_off`; `category_one_off`: its code counts as one-off under the default
    scenario's switches, so it counts as one-off whatever its own answer and the panel shows
    no button. What was paid, positive."""

    allocation_id: UUID
    category: AllocationCategory
    amount: NonNegativeMoney
    marked: bool
    category_one_off: bool


class OneOffCode(Schema):
    """One row of „Was als einmalig zählt“ (GET /household/one-off-codes, phase 10 §7.12 (a),
    D307): a code the household may switch, whether the taxonomy counts it as one-off
    (`default`) and whether it does under the default scenario's switches (`one_off`), and what
    was paid in it in the calendar year `year` up to today (the confirmed private lines of
    money out, the household month's codes), positive."""

    category: AllocationCategory
    default: bool
    one_off: bool
    year_total: NonNegativeMoney


class OneOffCodes(Schema):
    """GET /household/one-off-codes: the one-off codes first (each listed, also at 0), then
    every other switchable code with a payment this year, the largest sum first."""

    year: int
    codes: list[OneOffCode] = Field(default_factory=list)
