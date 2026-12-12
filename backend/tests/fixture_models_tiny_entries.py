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
    # Phase 10 §7.52, D655: both or neither. The latest closing price of up to `fallback_days`
    # days before the entry's day, when its day has none; booked only if worth × margin < limit.
    fallback_days: int | None = Field(default=None, ge=1)
    fallback_margin: Decimal | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _fallback_pair(self) -> VersionIn:
        if (self.fallback_days is None) != (self.fallback_margin is None):
            raise ValueError("fallback_days and fallback_margin come together")
        return self


class RuleIn(Schema):
    versions: list[VersionIn] = Field(min_length=1)

    @model_validator(mode="after")
    def _ordered(self) -> RuleIn:
        days = [v.from_ for v in self.versions]
        if days != sorted(set(days)):
            raise ValueError("versions are listed by their day, each day once")
        return self


class FallbackIn(Schema):
    """Phase 10 §7.52, D655: the latest closing price before the entry's day (never spot)."""

    price: Decimal = Field(ge=0)  # EUR per unit
    day: date  # the price's day (`on` is a boolean in YAML 1.1)


class LegIn(Schema):
    units: Decimal  # signed: positive in, negative out
    price: Decimal | None = Field(default=None, ge=0)  # EUR per unit on the day; None: none
    eur: Decimal | None = None  # the movement's own EUR amount (signed); wins over the price
    fallback: FallbackIn | None = None  # D655: read only when the day has no price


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
