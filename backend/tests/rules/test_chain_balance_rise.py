"""rules/chain/balance_rise against tests/fixtures/phase7/balance_rise.yaml (phase 7
D180/D181 amended (e) (2) and (f)): each case replayed through the rule as the relink calls
it, with the path (the link's reason) each pair was made by."""

from datetime import timedelta
from decimal import Decimal

import pytest
from fixture_models_phase7 import load

from hausbuch.rules.chain import balance_rise as rule
from hausbuch.rules.chain.registry import registry

RISE = load("balance_rise")


def _replay(case) -> dict[str, tuple[str, str]]:
    decimals = registry().chain(case.chain).native_decimals
    withdrawals = []
    for w in case.withdrawals:
        if not rule.candidate(case.chain, w.symbol, w.network, w.tx_hash):
            continue
        units = rule.base_units(-w.quantity, w.fee, decimals)
        if units is not None:
            withdrawals.append(rule.RiseWithdrawal(w.name, units, w.at, w.released))
    addresses = [
        rule.RiseAddress(
            a.name,
            a.ledger,
            tuple(rule.Reading(r.started_at, r.finished_at, r.units, r.tokens) for r in a.readings),
            a.token_ledger,
        )
        for a in case.addresses
    ]
    return rule.pair(addresses, withdrawals)


@pytest.mark.parametrize("case", RISE.cases, ids=lambda c: c.id)
def test_balance_rise_case(case):
    assert case.pending is None
    pairs = _replay(case)
    assert {w: a for w, (a, _) in pairs.items()} == case.expect.links
    first = set(case.expect.first_reading)
    assert {w: p for w, (_, p) in pairs.items()} == {
        w: rule.FIRST_READING if w in first else rule.RISE for w in case.expect.links
    }


def test_the_rise_cases_of_e_still_pair_by_the_rise():
    """(f) adds a path; every case (e) (2) linked still links the same way, reason
    balance_rise (the first-reading path is taken only where no reading lacked the coins)."""
    rises = {
        "rise_read_next_day_paired_later",
        "one_unit_off_linked",
        "two_withdrawals_one_fits",
        "hyperevm_hype",
    }
    for case in RISE.cases:
        if case.id in rises:
            assert set(_replay(case).values()) == {
                (a, rule.RISE) for a in case.expect.links.values()
            }


def test_base_units_refuse_a_fraction_of_a_unit_and_nothing_left():
    assert rule.base_units(Decimal("-0.5"), Decimal("0.0005"), 18) == 499_500_000_000_000_000
    assert rule.base_units(Decimal("-0.000000001"), None, 8) is None  # below one satoshi
    assert rule.base_units(Decimal("-0.5"), Decimal("0.5"), 18) is None


def test_an_address_not_read_since_the_withdrawal_holds_the_pairing_back():
    """Two own addresses on the chain: the first rose by the units, the second was last read
    before the withdrawal was sent, so it may have received it too; its next reading decides."""
    case = next(c for c in RISE.cases if c.id == "rise_read_next_day_paired_later")
    tangem = rule.RiseAddress(
        "tangem",
        case.addresses[0].ledger,
        tuple(
            rule.Reading(r.started_at, r.finished_at, r.units) for r in case.addresses[0].readings
        ),
    )
    w = case.withdrawals[0]
    withdrawal = rule.RiseWithdrawal(w.name, rule.base_units(-w.quantity, w.fee, 18), w.at)
    early = case.addresses[0].readings[0]  # finished before the withdrawal was sent
    stale = rule.RiseAddress("second", 0, (rule.Reading(early.started_at, early.finished_at, 0),))
    assert rule.pair_rises([tangem, stale], [withdrawal]) == {}
    late = case.addresses[0].readings[-1]
    read = rule.RiseAddress("second", 0, (rule.Reading(late.started_at, late.finished_at, 0),))
    assert rule.pair_rises([tangem, read], [withdrawal]) == {"kraken_out": "tangem"}


def test_an_address_without_readings_pairs_nothing():
    w = rule.RiseWithdrawal("w", 5, RISE.cases[0].withdrawals[0].at)
    assert rule.pair_rises([rule.RiseAddress("a", 0, ())], [w]) == {}


# --- The first-reading path, D180/D181 amended (f) -----------------------------------------

FIRST = next(c for c in RISE.cases if c.id == "first_reading_holds_the_coins")
U = 499_500_000_000_000_000  # the case's units


def _first_reading(*units: int, ledger: int = 0) -> rule.RiseAddress:
    """The case's address read once a day from its first reading on, the balances given."""
    start = FIRST.addresses[0].readings[0]
    return rule.RiseAddress(
        "tangem",
        ledger,
        tuple(
            rule.Reading(
                start.started_at + timedelta(days=d), start.finished_at + timedelta(days=d), u
            )
            for d, u in enumerate(units)
        ),
    )


def _sent_before(ref: str = "w", *, released: bool = False) -> rule.RiseWithdrawal:
    return rule.RiseWithdrawal(ref, U, FIRST.withdrawals[0].at, released)


def test_a_reading_between_that_held_part_of_the_coins_pairs_nothing():
    """Earliest and newest hold the units; one in between held half (not low enough to be a
    reading without them): every reading must hold the units, so nothing is paired."""
    assert rule.pair([_first_reading(U, U // 2, U)], [_sent_before()]) == {}


def test_an_earliest_reading_holding_more_pairs_nothing():
    """The earliest reading held five units more than the newest: not exactly the units."""
    assert rule.pair([_first_reading(U + 5, U)], [_sent_before()]) == {}


def test_the_first_reading_is_judged_above_the_ledger():
    """Coins booked before (the ledger) plus exactly the withdrawal's units: paired."""
    ledger = 2 * 10**18
    address = _first_reading(ledger + U, ledger + U, ledger=ledger)
    assert rule.pair([address], [_sent_before()]) == {"w": ("tangem", rule.FIRST_READING)}


def test_a_released_withdrawal_is_no_rival():
    """A released withdrawal of the same units never fits, so the open one pairs."""
    pairs = rule.pair(
        [_first_reading(U)], [_sent_before("old", released=True), _sent_before("new")]
    )
    assert pairs == {"new": ("tangem", rule.FIRST_READING)}
