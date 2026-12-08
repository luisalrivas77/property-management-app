"""Shape of tests/fixtures/phase10/payee_subscription.yaml (phase 10 §7.35 (a), D455–D461),
registered in fixture_models_phase10.MODELS. tests/rules/test_phase10_payee_subscription.py
replays rules/recurring/series (held_by, recurring) on every case."""

from __future__ import annotations

from datetime import date
from typing import Literal

from fixture_models import Lenient
from pydantic import Field, model_validator

from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.common import NonNegativeMoney, Schema
from hausbuch.schemas.recurring import RecurringInterval

PayeeAnswerName = Literal["payee_regular", "payee_auto", "payee_subscription"]
SeriesAnswerName = Literal["hidden", "shown", "not_subscription", "running"]


class Payment(Schema):
    payee: str
    purpose: str | None = None
    date: date
    amount: NonNegativeMoney  # what was paid
    category: AllocationCategory = AllocationCategory.HH_GAMING


class Judged(Schema):
    kind: Literal["subscription", "one_off_purchase", "running"]
    confidence: Literal["high", "medium", "low"]
    interval: RecurringInterval | None = None


class Answer(Schema):
    """A payee answer (`answer` of PayeeAnswerName, optional `amount`) or a series answer
    (`interval` and `answer` of SeriesAnswerName), in the order stored."""

    key: str
    answer: PayeeAnswerName | SeriesAnswerName
    amount: NonNegativeMoney | None = None
    interval: RecurringInterval | None = None

    @model_validator(mode="after")
    def _shape(self) -> Answer:
        payee = self.answer.startswith("payee_")
        if payee and self.interval is not None:
            raise ValueError("a payee answer has no interval")
        if not payee and (self.interval is None or self.amount is not None):
            raise ValueError("a series answer has an interval and no amount")
        return self


class Listed(Schema):
    key: str
    interval: RecurringInterval
    source: Literal["mark", "code", "ai"]
    payments: int
    last_amount: NonNegativeMoney
    yearly_total: NonNegativeMoney


class Expect(Schema):
    held: dict[int, Literal["mark", "ai", "code"]]
    shown: list[Listed]
    hidden: list[Listed] = Field(default_factory=list)
    regular: list[int] = Field(default_factory=list)
    one_off: list[int] = Field(default_factory=list)


class Case(Lenient):
    payments: list[Payment]
    judgements: dict[int, Judged] = Field(default_factory=dict)
    answers: list[Answer]
    one_off_marks: list[int] = Field(default_factory=list)
    today: date
    expect: Expect


class PayeeSubscriptionFixture(Schema):
    cases: list[Case]
