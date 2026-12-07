"""Shape of tests/fixtures/phase10/coin_average.yaml (phase 10 §7.33, D420–D425), registered in
fixture_models_phase10.MODELS. tests/rules/test_phase10_coin_average.py replays
rules/coin_average on every case."""

from __future__ import annotations

from decimal import Decimal

from pydantic import Field, model_validator

from hausbuch.schemas.common import Money, NonNegativeMoney, Schema


class LotIn(Schema):
    units: Decimal = Field(gt=0)  # the lot's open units
    cost: NonNegativeMoney | None  # the open part's cost; None: no purchase price


class RowOut(Schema):
    months: int | None = None  # None: the rule of thumb's purchase
    amount: NonNegativeMoney
    units: Decimal  # bought
    units_after: Decimal
    paid_after: NonNegativeMoney
    average: Decimal


class RebuyOut(Schema):
    half_gap: RowOut
    rows: list[RowOut]

    @model_validator(mode="after")
    def _months(self) -> RebuyOut:
        if self.half_gap.months is not None:
            raise ValueError("the rule of thumb's row has no months")
        if self.rows and [r.months for r in self.rows] != [1, 2, 3, 6]:
            raise ValueError("the rows are 1, 2, 3 and 6 months")
        return self


class Expect(Schema):
    cost: Money | None
    units: Decimal
    average: Decimal | None
    versus: Decimal | None  # price × units ÷ cost − 1, 6 places
    below: bool
    rebuy: RebuyOut | None

    @model_validator(mode="after")
    def _chip(self) -> Expect:
        if (self.rebuy is not None) != self.below:
            raise ValueError("the table exists exactly when the chip does")
        if self.below and (self.versus is None or self.versus >= Decimal("-0.1")):
            raise ValueError("the chip needs a price more than 10 % below")
        return self


class Case(Schema):
    name: str
    lots: list[LotIn] = Field(min_length=1)
    price: Decimal | None = Field(gt=0)
    monthly: NonNegativeMoney | None
    expect: Expect

    @model_validator(mode="after")
    def _rows(self) -> Case:
        rebuy = self.expect.rebuy
        if rebuy is not None and bool(rebuy.rows) != bool(self.monthly):
            raise ValueError("rows exactly when the plan gives an amount above 0")
        return self


class CoinAverageFixture(Schema):
    cases: list[Case]
