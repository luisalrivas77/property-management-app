"""Shape of tests/fixtures/phase10/money_weighted.yaml (phase 10 §7.16 (a), D327), registered in
fixture_models_phase10.MODELS. tests/rules/test_money_weighted.py replays
rules/performance/money_weighted on every case."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import model_validator

from hausbuch.schemas.common import Money, Schema


class FlowIn(Schema):
    day: date
    until: date | None = None  # spread evenly over day … until
    amount: Money | None  # + paid in, − taken out; None: euros unknown

    @model_validator(mode="after")
    def _span(self) -> FlowIn:
        if self.until is not None and self.until < self.day:
            raise ValueError("until before day")
        return self


class Expect(Schema):
    percent: str | None  # one decimal, signed, as the wire carries it
    average: Money | None
    no_percent: Literal["gain_open", "not_invested", "pass_through", "out_of_range"] | None


class Case(Schema):
    id: str
    today: date
    gain: Money | None
    flows: list[FlowIn]
    expect: Expect

    @model_validator(mode="after")
    def _through_today(self) -> Case:
        if any((f.until or f.day) > self.today for f in self.flows):
            raise ValueError("a flow after today")
        if (self.expect.percent is None) != (self.expect.no_percent is not None):
            raise ValueError("a percent or a reason, never both or neither")
        return self


class MoneyWeightedFixture(Schema):
    cases: list[Case]
