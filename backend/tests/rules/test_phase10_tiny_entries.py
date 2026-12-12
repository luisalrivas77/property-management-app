"""Phase 10 §7.42 (c), D594: crypto entries worth less than a cent, booked by code
(tiny_entries.yaml replayed on rules/tiny_entries), and the shipped rule data."""

from datetime import date
from decimal import Decimal

import pytest
from fixture_models_phase10 import load

from hausbuch.rules import tiny_entries as T
from hausbuch.schemas.household import MovementKind

FIXTURE = load("tiny_entries")


@pytest.mark.parametrize("case", FIXTURE.cases, ids=lambda c: c.name)
def test_tiny_entries_fixture(case):
    rule = None
    if case.rule is not None:
        rule = T.TinyRule.model_validate(case.rule.model_dump(by_alias=True))
    legs = [
        T.TinyLeg(
            units=leg.units,
            price=leg.price,
            eur=leg.eur,
            fallback_price=None if leg.fallback is None else leg.fallback.price,
            fallback_on=None if leg.fallback is None else leg.fallback.day,
        )
        for leg in case.legs
    ]
    assert T.booked_as(legs, case.day, rule) == case.expect


def test_the_shipped_rule():
    rule = T.tiny_rule()
    version = rule.on(date(2026, 12, 9))
    assert version is not None
    assert version.below_eur == Decimal("0.01")
    assert (version.incoming, version.outgoing) == (
        MovementKind.CASHBACK_REWARD,
        MovementKind.FEE,
    )
    assert (version.fallback_days, version.fallback_margin) == (None, None)
    assert rule.on(date(2009, 1, 2)) is None
    # §7.52, D655: from 12 Dec 2026 the same limit and kinds, plus the fallback.
    today = rule.on(date(2026, 12, 12))
    assert today is not None
    assert (today.below_eur, today.incoming, today.outgoing) == (
        version.below_eur,
        version.incoming,
        version.outgoing,
    )
    assert (today.fallback_days, today.fallback_margin) == (7, Decimal("10"))


@pytest.mark.parametrize(
    "extra",
    [
        "fallback_days: 7",
        "fallback_margin: '10'",
        "fallback_days: 0, fallback_margin: '10'",
        "fallback_days: 7, fallback_margin: '0.5'",
    ],
)
def test_the_fallback_comes_as_a_pair(extra):
    with pytest.raises(ValueError):
        T.parse(
            "versions:\n  - {from: '2026-12-12', below_eur: '0.01', incoming: cashback_reward,"
            f" outgoing: fee, {extra}}}\n"
        )


def test_versions_are_ordered():
    line = "  - {{from: '{}', below_eur: '0.01', incoming: cashback_reward, outgoing: fee}}\n"
    with pytest.raises(ValueError, match="by their day"):
        T.parse("versions:\n" + line.format("2020-01-01") + line.format("2019-01-01"))
