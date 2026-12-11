"""Phase 10 §7.47 1 (D634, Luis 11 Dec 2026: „Pair them by date order“): n equal transfers to
one IBAN and n equal counterparts inside one window are linked by date order, the k-th earliest
with the k-th earliest, whichever leg the matcher sees first; a count that differs still asks
(transfer.ambiguous), and the late arrival that evens it pairs the block."""

from datetime import date

import pytest
from db.matching_support import ACCOUNT_IBAN, World
from db.test_services_private_matching import NOW, PRIVATE_IBAN, Private
from db.test_services_transfers import MONDAY, _links, _match, _open

from hausbuch.schemas.household import OpenTransferCode
from hausbuch.services import transfers

pytestmark = pytest.mark.db

TUESDAY, WEDNESDAY = date(2026, 10, 6), date(2026, 10, 7)


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0], now=NOW)


@pytest.fixture
def private(world) -> Private:
    return Private(world)


def _pairs(world) -> set[tuple]:
    return {(link.out_transaction_id, link.in_transaction_id) for link in _links(world)}


def _block(world, private):
    """Two equal debits on the rental account to the private account and two equal credits
    there, each naming the other's IBAN."""
    outs = [
        world.line(day, "-300.00", iban=PRIVATE_IBAN, purpose="Umbuchung")
        for day in (MONDAY, TUESDAY)
    ]
    ins = [
        private.line(day, "300.00", iban=ACCOUNT_IBAN, purpose="Umbuchung")
        for day in (TUESDAY, WEDNESDAY)
    ]
    return outs, ins


@pytest.mark.parametrize("order", ["outs_first", "ins_first", "mixed", "interleaved"])
def test_equal_twins_are_paired_by_date_whichever_leg_comes_first(world, private, order):
    """The lines' own jobs alone pair the block, in any order: the link a job writes tries the
    block's other legs in the same command (transfers._complete_twins), so no relink is needed
    (a bank import's relink runs before its lines' jobs, so it links nothing here)."""
    outs, ins = _block(world, private)
    seq = {
        "outs_first": [*outs, *ins],
        "ins_first": [*reversed(ins), *reversed(outs)],
        "mixed": [ins[1], outs[0], ins[0], outs[1]],
        "interleaved": [outs[0], ins[0], outs[1], ins[1]],
    }[order]
    for tx in seq:
        _match(world, tx)
    assert _pairs(world) == {(outs[0], ins[0]), (outs[1], ins[1])}
    assert _open(world) == []
    for tx in seq:  # a re-run writes nothing new
        _match(world, tx)
    assert world.cmd(transfers.relink, private.account_id) == 0
    assert len(_links(world)) == 2


def test_a_count_that_differs_asks_until_the_late_leg_evens_it(world, private):
    outs = [
        world.line(day, "-300.00", iban=PRIVATE_IBAN, purpose="Umbuchung")
        for day in (MONDAY, TUESDAY)
    ]
    first = private.line(TUESDAY, "300.00", iban=ACCOUNT_IBAN, purpose="Umbuchung")
    for tx in (*outs, first):
        _match(world, tx)
    assert _links(world) == []
    assert {c.code for c in _open(world)} == {OpenTransferCode.AMBIGUOUS}
    second = private.line(WEDNESDAY, "300.00", iban=ACCOUNT_IBAN, purpose="Umbuchung")
    _match(world, second)
    world.cmd(transfers.relink, private.account_id)
    assert _pairs(world) == {(outs[0], first), (outs[1], second)}
    assert _open(world) == []


@pytest.mark.parametrize("state", ["none", "proposed"])
def test_twins_to_a_depot_whose_cash_lines_are_unbooked_still_ask(world, private, state):
    """D634 review (11 Dec 2026): two equal debits to a depot whose two cash lines nobody has
    booked as transfers yet (no rows, or the model's proposal): the date-order pair is not
    confirmed by its counterpart, so each debit's card asks which (transfer.ambiguous) with
    both candidates, as before D634, instead of showing nothing."""
    from db.test_services_transfer_named_leg import DEPOT_IBAN, _depot, _propose

    bank = private
    depot = _depot(world)
    friday, thursday, wednesday = date(2026, 8, 7), date(2026, 8, 6), date(2026, 8, 5)
    outs = [
        bank.line(day, "-600.00", iban=DEPOT_IBAN, name="Beispiel Depot")
        for day in (wednesday, thursday)
    ]
    for tx in outs:
        _match(world, tx)
    ins = [depot.line(day, "600.00", purpose="Lastschrift Einzug") for day in (thursday, friday)]
    if state == "proposed":
        for tx in ins:
            _propose(world, tx, "600.00")
    world.cmd(transfers.relink, depot.account_id)
    assert _links(world) == []
    cards = {c.leg.id: c for c in _open(world)}
    for tx in outs:
        assert cards[tx].code is OpenTransferCode.AMBIGUOUS
        assert {c.id for c in cards[tx].candidates} == set(ins)
