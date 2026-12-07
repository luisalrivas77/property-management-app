"""Shape of tests/fixtures/phase10/goal_moved.yaml (phase 10 §7.27 (a), D376) and
kind_plan_parts.yaml (§7.27 (b), D379), registered in fixture_models_phase10.MODELS.
tests/rules/test_goal_moved.py replays rules/goal/path.py `moved_reasons` and
rules/kind_plan.py `kind_plan` on every case."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import Field, model_validator

from hausbuch.schemas.common import Money, NonNegativeMoney, Schema
from hausbuch.schemas.health import YearMonth
from hausbuch.schemas.plan import (
    Goal,
    GoalPathState,
    IncomeChange,
    InvestmentSplit,
    OneOff,
    PathRate,
    PlannedEvent,
    PlannedEventKind,
    ValueChange,
)

# --- goal_moved.yaml -------------------------------------------------------------------------


class Adopted(Schema):
    """The stored path's fields `moved` reads (GoalPathLever's)."""

    state: GoalPathState
    monthly: NonNegativeMoney
    extra: NonNegativeMoney
    anlegbar: Money
    room: NonNegativeMoney
    rate: PathRate | None = None
    return_needed: PathRate | None = None


class MovedBase(Schema):
    adopted: Adopted
    goal: Goal
    value_change: ValueChange
    investment_split: InvestmentSplit | None


class Today(Schema):
    """What a case changes against the base today; unset: as adopted."""

    goal: Goal | None = None
    value_change: ValueChange | None = None
    investment_split: InvestmentSplit | None = None
    anlegbar: Money | None = None
    state: GoalPathState | None = None
    return_needed: PathRate | None = None


class Items(Schema):
    one_offs: list[OneOff] = Field(default_factory=list)
    events: list[PlannedEvent] = Field(default_factory=list)
    income_changes: list[IncomeChange] = Field(default_factory=list)


class ReasonExpect(Schema):
    kind: Literal["goal", "rates", "split", "added", "removed", "anlegbar", "needs"]
    item: Literal["one_off", "event", "income_change"] | None = None
    event_kind: PlannedEventKind | None = None
    label: str | None = None
    amount: Money | None = None
    month: YearMonth | None = None
    then_amount: Money | None = None
    now_amount: Money | None = None
    then_state: GoalPathState | None = None
    now_state: GoalPathState | None = None
    then_rate: PathRate | None = None
    now_rate: PathRate | None = None


class MovedExpect(Schema):
    moved: bool
    reasons: list[ReasonExpect]

    @model_validator(mode="after")
    def _empty_exactly_when_unmoved(self) -> MovedExpect:
        if self.moved != bool(self.reasons):
            raise ValueError("the reasons are empty exactly when the plan has not moved")
        return self


class MovedCase(Schema):
    id: str
    adopted: Adopted | None = None  # replaces the base's
    today: Today = Field(default_factory=Today)
    then_items: Items | None = Field(default_factory=Items)
    now_items: Items = Field(default_factory=Items)
    expect: MovedExpect


class GoalMovedFixture(Schema):
    base: MovedBase
    cases: list[MovedCase]


# --- kind_plan_parts.yaml --------------------------------------------------------------------


class PlanIn(Schema):
    since: date
    monthly: NonNegativeMoney
    share: Decimal | None


class WindowExpect(Schema):
    months: int = Field(ge=0)
    planned: NonNegativeMoney
    paid: NonNegativeMoney
    missing: list[YearMonth]


class PartExpect(Schema):
    since: date
    first_month: YearMonth
    months: int = Field(ge=1)
    monthly: NonNegativeMoney
    planned: NonNegativeMoney
    paid: NonNegativeMoney


class PartsExpect(Schema):
    window: WindowExpect
    started: date | None
    parts: list[PartExpect] | None
    total_months: int | None
    total_planned: NonNegativeMoney | None
    total_paid: NonNegativeMoney | None

    @model_validator(mode="after")
    def _totals_add_up(self) -> PartsExpect:
        if self.parts is None:
            if self.started is not None:
                raise ValueError("`started` comes with the parts")
            return self
        if len(self.parts) < 2 or self.started != self.parts[0].since:
            raise ValueError("parts: at least two, `started` the first's day")
        if (
            sum(p.months for p in self.parts) != self.total_months
            or sum(p.planned for p in self.parts) != self.total_planned
            or sum(p.paid for p in self.parts) != self.total_paid
        ):
            raise ValueError("the totals are the parts' sums")
        for p in self.parts:
            if p.monthly * p.months != p.planned:
                raise ValueError(f"{p.since}: planned = monthly × months")
        return self


class PartsCase(Schema):
    id: str
    plans: list[PlanIn] = Field(min_length=1)
    closed_from: YearMonth
    closed_to: YearMonth
    else_planned: bool
    bought: dict[YearMonth, NonNegativeMoney]
    expect: PartsExpect

    @model_validator(mode="after")
    def _in_order(self) -> PartsCase:
        days = [p.since for p in self.plans]
        if days != sorted(days):
            raise ValueError("the plans oldest first")
        return self


class KindPlanPartsFixture(Schema):
    cases: list[PartsCase]
