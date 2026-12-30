"""The AI's kind of one household payment (docs/phases/phase-10.md §7.18 (e), D333): the judge
job's structured output and the stored judgement (`spending_judgement`, migration 0061).

Household-only: the categorize schemas (LlmMatchOutput and the rental one) are untouched, so no
recorded request hash changes. The model proposes a kind with a reason; code decides what
counts (rules/health/one_offs, rules/recurring/series.ai_series).
"""

from datetime import date, datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import Field

from .allocation import AllocationCategory
from .common import Confidence, Money, Schema
from .health import NameSource
from .recurring import (  # noqa: F401 - PaymentDecision and PaymentJudgement re-exported
    PaymentDecision,
    PaymentJudgement,
    RecurringInterval,
    SpendingJudgementKind,
    SpendingMarkAnswer,
)

REASON_MAX = 80  # characters, the household's one short German phrase (§7.18 (e) 3)


class SpendingJudgementOutput(Schema):
    """The judge job's structured output (Haiku). `interval` for a subscription (required) or
    a running cost; `reason` one short German phrase, at most REASON_MAX characters (checked by
    rules.recurring.judgement, not by the schema the model sees)."""

    kind: SpendingJudgementKind
    interval: RecurringInterval | None
    confidence: Literal["high", "medium", "low"]
    reason: str


class PayeeNameAnswer(Schema):
    """One payee's suggested name (phase 10 §7.55 3, D660): `id` the number the request gave
    the payee, `name` the short brand or merchant name, null when the texts name none."""

    id: int
    name: str | None


class PayeeNamesOutput(Schema):
    """The name job's structured output (Haiku): one answer per payee asked."""

    names: list[PayeeNameAnswer]


class StoredJudgement(Schema):
    """One stored answer of the model on one allocation; the newest per allocation counts."""

    id: UUID
    allocation_id: UUID
    kind: SpendingJudgementKind
    interval: RecurringInterval | None
    confidence: Confidence
    reason: str
    ai_call_id: UUID
    created_at: datetime


OneOffSource = Literal["mark", "ai", "size"]


class OneOffPayment(Schema):
    """One row of Monat's „Einmaliges“ (GET /household/one-offs?month=, frame 14): a payment
    the month counts as one-off, what was paid (positive), why (`source`: a person's mark, the
    AI's kind or the size rule; `reason`: the AI's phrase, else None and the screen words the
    rule) and how it is undone (`undo`: `regular` „Doch normal zählen“ writes regular on the
    payment and payee_regular on its payee; a mark is undone by `regular` alone)."""

    allocation_id: UUID
    transaction_id: UUID
    payee: str | None
    booked_on: date
    category: AllocationCategory
    amount: Money
    source: OneOffSource
    reason: str | None = None
    # Phase 10 §7.55 3, D660: saved payee name for display only; None falls back to `payee`.
    name: str | None = None
    name_source: NameSource | None = None


class PayeeRegularPayment(Schema):
    """A payment of the month a person set back to normal on its payee („Von euch auf normal
    gesetzt“, frame 19): „wieder automatisch erkennen“ undoes it."""

    allocation_id: UUID
    transaction_id: UUID
    payee: str | None
    booked_on: date
    category: AllocationCategory
    amount: Money
    # Phase 10 §7.55 3, D660: saved payee name for display only; None falls back to `payee`.
    name: str | None = None
    name_source: NameSource | None = None


class OneOffSpan(StrEnum):
    """GET /household/one-offs' `span` (§7.18 (n) 7): the month alone, or its year through it."""

    MONTH = "month"
    YEAR = "year"


class MonthOneOffs(Schema):
    """GET /household/one-offs?month=&span= (§7.18 (i), frame 14; (n) 7): the one-off payments
    from `first_month` through `month` (the month alone, or January of its year with `span`
    `year`, the months Monat's `one_off_year` sums), newest first, their total, and the payments
    a person set back to normal (frame 19)."""

    month: str
    first_month: str
    total: Money
    payments: list[OneOffPayment] = Field(default_factory=list)
    set_regular: list[PayeeRegularPayment] = Field(default_factory=list)


class SubscriptionMarkRequest(Schema):
    """POST /household/subscription-marks (§7.18 (f) 3, amended 5 Dec 2026): „Ja, ein Abo“ on
    a payment; the server reads the payee key and the judgement's interval from the
    allocation, the client sends neither."""

    allocation_id: UUID


class PayeeMarkRequest(Schema):
    """POST /household/payee-marks (§7.18 (g)): „Doch normal zählen“ (`payee_regular`) or
    „wieder automatisch erkennen“ (`payee_auto`) on a payment, or „Abo“ (`payee_subscription`,
    §7.35 (a), D456); the server reads the payee key and the scope (D457, D458) from the
    allocation, the client never sends them."""

    allocation_id: UUID
    answer: Literal[
        SpendingMarkAnswer.PAYEE_REGULAR,
        SpendingMarkAnswer.PAYEE_AUTO,
        SpendingMarkAnswer.PAYEE_SUBSCRIPTION,
    ]
