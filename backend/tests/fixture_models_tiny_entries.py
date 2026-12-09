"""Shape of tests/fixtures/phase10/tiny_entries.yaml (phase 10 §7.42 (c), D594), registered in
fixture_models_phase10.MODELS. tests/rules/test_phase10_tiny_entries.py replays
rules/tiny_entries on every case."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import Field, model_validator

from hausbuch.schemas.common import Schema
from hausbuch.schemas.household import MovementKind


class VersionIn(Schema):
    """One version of the rule data, as src/hausbuch/rules/tiny_entries.yaml writes it."""

    from_: date = Field(alias="from")
    below_eur: Decimal = Field(gt=0)
    incoming: MovementKind
    outgoing: MovementKind


class RuleIn(Schema):
    versions: list[VersionIn] = Field(min_length=1)

    @model_validator(mode="after")
    def _ordered(self) -> RuleIn:
        days = [v.from_ for v in self.versions]
        if days != sorted(set(days)):
            raise ValueError("versions are listed by their day, each day once")
        return self


class LegIn(Schema):
    units: Decimal  # signed: positive in, negative out
    price: Decimal | None = Field(default=None, ge=0)  # EUR per unit on the day; None: none
    eur: Decimal | None = None  # the movement's own EUR amount (signed); wins over the price


class TinyCase(Schema):
    name: str
    day: date
    legs: list[LegIn]
    rule: RuleIn | None = None  # None: the shipped rule data
    expect: MovementKind | None


class TinyEntriesFixture(Schema):
    cases: list[TinyCase] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique(self) -> TinyEntriesFixture:
        names = [c.name for c in self.cases]
        if len(names) != len(set(names)):
            raise ValueError("case names are unique")
        return self
