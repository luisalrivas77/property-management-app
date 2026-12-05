"""The AI's kind of one household payment (docs/phases/phase-10.md §7.18 (e), D333): the judge
job's structured output and the stored judgement (`spending_judgement`, migration 0061).

Household-only: the categorize schemas (LlmMatchOutput and the rental one) are untouched, so no
recorded request hash changes. The model proposes a kind with a reason; code decides what
counts (rules/health/one_offs, rules/recurring/series.ai_series).
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import Field

from .allocation import AllocationCategory
from .common import Money, Schema
from .recurring import OneOffStep, RecurringInterval, SpendingJudgementKind, SpendingMarkAnswer

REASON_MAX = 80  # characters, the household's one short German phrase (§7.18 (e) 3)


class SpendingJudgementOutput(Schema):
    """The judge job's structured output (Haiku). `interval` for a subscription (required) or
    a running cost; `reason` one short German phrase, at most REASON_MAX characters (checked by
    rules.recurring.judgement, not by the schema the model sees)."""

    kind: SpendingJudgementKind
    interval: RecurringInterval | None
    confidence: Literal["high", "medium", "low"]
    reason: str


class StoredJudgement(Schema):
    """One stored answer of the model on one allocation; the newest per allocation counts."""

    id: UUID
    allocation_id: UUID
    kind: SpendingJudgementKind
    interval: RecurringInterval | None
    confidence: Decimal
    reason: str
    ai_call_id: UUID
    created_at: datetime


class PaymentJudgement(Schema):
    """The AI's newest kind of a payment as a panel shows it: `counts` is whether it is at its
    threshold (Q-O204: high only)."""

    kind: SpendingJudgementKind
    interval: RecurringInterval | None
    reason: str
    counts: bool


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


class PayeeRegularPayment(Schema):
    """A payment of the month a person set back to normal on its payee („Von euch auf normal
    gesetzt“, frame 19): „wieder automatisch erkennen“ undoes it."""

    allocation_id: UUID
    transaction_id: UUID
    payee: str | None
    booked_on: date
    category: AllocationCategory
    amount: Money


class MonthOneOffs(Schema):
    """GET /household/one-offs?month= (§7.18 (i), frame 14): the month's one-off payments,
    newest first, their total, and the payments a person set back to normal (frame 19)."""

    month: str
    total: Money
    payments: list[OneOffPayment] = Field(default_factory=list)
    set_regular: list[PayeeRegularPayment] = Field(default_factory=list)


class PayeeMarkRequest(Schema):
    """POST /household/payee-marks (§7.18 (g)): „Doch normal zählen“ (`payee_regular`) or
    „wieder automatisch erkennen“ (`payee_auto`) on a payment; the server reads the payee key
    from the allocation, the client never sends it."""

    allocation_id: UUID
    answer: Literal[SpendingMarkAnswer.PAYEE_REGULAR, SpendingMarkAnswer.PAYEE_AUTO]


class PaymentDecision(Schema):
    """Why a payment counts as it does (GET /household/one-off-marks, §7.18 (i)): the step of
    rules/health/one_offs that decided and whether it is one-off; `payee_regular` whether a
    person set its payee to normal."""

    one_off: bool
    step: OneOffStep
    payee_regular: bool = False
