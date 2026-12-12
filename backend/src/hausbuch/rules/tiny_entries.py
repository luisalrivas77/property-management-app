"""Crypto entries worth less than a cent, read from `tiny_entries.yaml` (docs/phases/phase-10.md
§7.42 (c), D594).

An entry a person would be asked about (one exchange movement, or a wallet transaction's
proposed legs other than its fee) is booked by code when its worth is below the limit of the
rule version in force on its day: coming in as `incoming`, going out as `outgoing`. Pure: the
caller (services.tiny_entries) picks the entries and finds each leg's price of its Berlin day
the way the lots do (rules.lots: that day's stored row, never a spot read).

§7.52, D655: a version with `fallback_days` and `fallback_margin` also values a leg whose day
has no price at the latest closing price before it (the caller's `fallback`, never spot), if
that price is 1 to `fallback_days` days old; an entry with such a leg is booked only when its
worth × `fallback_margin` is below the limit. The day's own price always wins.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from functools import cache
from importlib.resources import files

import yaml
from pydantic import Field, model_validator

from hausbuch.schemas.common import Schema
from hausbuch.schemas.household import MovementKind

# numeric(38,18) units times a price: exact, never rounded before the comparison.
_PRECISION = 60


class TinyVersion(Schema):
    from_: date = Field(alias="from")
    below_eur: Decimal = Field(gt=0)
    incoming: MovementKind
    outgoing: MovementKind
    # §7.52, D655: both or neither; a version without them has no fallback.
    fallback_days: int | None = Field(default=None, ge=1)
    fallback_margin: Decimal | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _fallback_pair(self) -> "TinyVersion":
        if (self.fallback_days is None) != (self.fallback_margin is None):
            raise ValueError("fallback_days and fallback_margin come together")
        return self


class TinyRule(Schema):
    versions: list[TinyVersion] = Field(min_length=1)

    @model_validator(mode="after")
    def _ordered(self) -> "TinyRule":
        days = [v.from_ for v in self.versions]
        if days != sorted(set(days)):
            raise ValueError("versions are listed by their day, each day once")
        return self

    def on(self, day: date) -> TinyVersion | None:
        """The version in force on `day`: the latest whose `from` is not after it."""
        found = None
        for version in self.versions:
            if version.from_ <= day:
                found = version
        return found


@dataclass(frozen=True)
class TinyLeg:
    """One leg as the rule reads it: signed units (in > 0), the EUR price of one unit on the
    movement's Berlin day (None: no stored price of that day) and the EUR amount the movement
    carries (None: none; it wins over the price, as the lots' cost does). `fallback_price` and
    `fallback_on` (D655): the latest closing price before the day and its day (None: none),
    read only when the leg has neither of the others and the version in force allows it."""

    units: Decimal
    price: Decimal | None = None
    eur: Decimal | None = None
    fallback_price: Decimal | None = None
    fallback_on: date | None = None


def parse(text: str) -> TinyRule:
    return TinyRule.model_validate(yaml.safe_load(text))


@cache
def tiny_rule() -> TinyRule:
    """The validated rule. Cached: the file is immutable at runtime."""
    return parse((files("hausbuch.rules") / "tiny_entries.yaml").read_text(encoding="utf-8"))


def _fallback(leg: TinyLeg, day: date, version: TinyVersion) -> Decimal | None:
    """D655: the leg's fallback price when the version allows one and it is 1 to
    `fallback_days` days before `day`; else None."""
    if version.fallback_days is None or leg.fallback_price is None or leg.fallback_on is None:
        return None
    if not 1 <= (day - leg.fallback_on).days <= version.fallback_days:
        return None
    return leg.fallback_price


def _worth(leg: TinyLeg, day: date, version: TinyVersion) -> tuple[Decimal, bool] | None:
    """(the leg's worth, whether it needed the fallback), or None when it has none."""
    if leg.eur is not None:
        return abs(leg.eur), False
    if leg.price is not None:
        return (abs(leg.units) * leg.price, False) if leg.price >= 0 else None
    price = _fallback(leg, day, version)
    if price is None or price < 0:
        return None
    return abs(leg.units) * price, True


def booked_as(
    legs: Sequence[TinyLeg], day: date, rule: TinyRule | None = None
) -> MovementKind | None:
    """The kind code books the entry as, or None when a person is asked: no leg, a leg
    without its worth, legs going both ways, a zero leg, no version in force, or a worth not
    below the limit (D655: times `fallback_margin` when a leg needed the fallback)."""
    version = (rule or tiny_rule()).on(day)
    if version is None or not legs:
        return None
    if all(leg.units > 0 for leg in legs):
        kind = version.incoming
    elif all(leg.units < 0 for leg in legs):
        kind = version.outgoing
    else:
        return None
    with localcontext() as exact:
        exact.prec = _PRECISION
        total = Decimal(0)
        fallback = False
        for leg in legs:
            found = _worth(leg, day, version)
            if found is None:
                return None
            total += found[0]
            fallback = fallback or found[1]
        if fallback:
            if version.fallback_margin is None:  # never: the pair is validated together
                return None
            total *= version.fallback_margin
        return kind if total < version.below_eur else None


__all__ = ["TinyLeg", "TinyRule", "TinyVersion", "booked_as", "parse", "tiny_rule"]
