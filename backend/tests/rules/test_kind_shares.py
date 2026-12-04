"""Übersicht's legend percents (rules/kind_shares.py; docs/phases/phase-10.md §7.14, mockup 33f
frame 1). Invented amounts only."""

from decimal import Decimal

from hausbuch.rules.kind_shares import whole_percents

D = Decimal


def test_the_mockups_split_adds_up_to_100():
    """33f frame 1: 24,700 €, 6,500 € and 32,000 € read 39 %, 10 %, 51 %."""
    got = whole_percents({"etf": D("24700"), "crypto": D("6500"), "property": D("32000")})
    assert got == {"etf": 39, "crypto": 10, "property": 51}


def test_the_leftover_points_go_to_the_largest_remainders():
    # Thirds round down to 33 each; the one point left goes to the first on a tie.
    assert whole_percents({"a": D("1"), "b": D("1"), "c": D("1")}) == {"a": 34, "b": 33, "c": 33}
    got = whole_percents({"a": D("0.4"), "b": D("99.6")})
    assert got == {"a": 0, "b": 100}
    assert sum(whole_percents({"a": D("1"), "b": D("2"), "c": D("4")}).values()) == 100


def test_a_negative_part_counts_as_zero_and_nothing_positive_is_none():
    got = whole_percents({"etf": D("100"), "crypto": D("0"), "property": D("-5000")})
    assert got == {"etf": 100, "crypto": 0, "property": 0}
    assert whole_percents({"etf": D("0"), "property": D("-1")}) is None
