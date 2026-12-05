"""Phase 10 §7.23 (e) (D354, Q-O213): the walk's stretch from running sums is the stretch, the
same fraction to the last digit, for any value, rate and year of payments (the draws' negative
payments, a rate below 0, an empty year and a twelfth month included)."""

import random
from fractions import Fraction

from hausbuch.rules.plan.projection import _grown, _Paid, stretch


def _fraction(rng: random.Random) -> Fraction:
    return Fraction(rng.randint(-(10**9), 10**9), rng.choice([1, 3, 7, 12, 100, 10**6 + 3]))


def test_the_running_sums_give_the_same_fraction_as_the_stretch():
    rng = random.Random(20261205)
    for _ in range(500):
        value, rate = _fraction(rng), Fraction(rng.randint(-200, 900), 10_000)
        payments = [_fraction(rng) for _ in range(rng.randint(0, 12))]
        paid = _Paid()
        for j, payment in enumerate(payments, start=1):
            paid = paid.plus(payment)
            got = _grown(value, rate, paid)
            want = stretch(value, rate, payments[:j], j)
            assert (got.numerator, got.denominator) == (want.numerator, want.denominator)
        assert _grown(value, rate, paid) == stretch(value, rate, payments, len(payments))


def test_an_empty_year_is_the_value_itself():
    assert _grown(Fraction(123, 7), Fraction(5, 100), _Paid()) == Fraction(123, 7)
