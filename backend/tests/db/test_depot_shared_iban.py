"""Phase 10 §7.47 12 (D645, Luis 11 Dec 2026: „Remember it for all Quirion portfolios“): one
clearing IBAN that several depots of one provider share. The tick on a payout adds it to every
depot of the provider; a debit naming it may pay any of them; a payout naming it asks once which
portfolio, and the answer decides the depot for net worth and for the matcher. Invented IBANs
and names only."""

from datetime import date

import pytest
from db.db_support import TEST_IBAN_KEY
from db.matching_support import World
from db.test_services_private_matching import NOW, Private
from db.test_transfer_iban_tick import _account, _book, _events, _link, _linked_to, _open
from sqlalchemy import select, update

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import account as account_table
from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.household import OpenTransferCode, TransferIbanOutcome
from hausbuch.services import accounts, matching
from hausbuch.services.iban import protect_iban

pytestmark = pytest.mark.db

C = AllocationCategory
T = TransferIbanOutcome
MONDAY = date(2026, 10, 5)


def _iban(account_number: int, bank_code: str = "10000000") -> str:
    """A valid German IBAN on the Bundesbank's test bank code (invented)."""
    bban = f"{bank_code}{account_number:010d}"
    check = 98 - int(f"{bban}131400") % 97
    return f"DE{check:02d}{bban}"


CLEARING = _iban(4711)


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0], now=NOW)


@pytest.fixture
def bank(world) -> Private:
    return Private(world)


def _depot(world: World, label: str, number: int, provider: str | None) -> Private:
    """A depot holding its own IBAN, of `provider`."""
    depot = Private.__new__(Private)
    depot.world = world
    with workspace_transaction(world.engine, world.ws) as conn:
        depot.account_id = world._account(conn, _iban(number), owner=True)
        conn.execute(
            update(account_table)
            .where(account_table.c.id == depot.account_id)
            .values(kind="depot", label=label, provider=provider)
        )
    depot.import_id = depot.add_import(world.now)
    return depot


@pytest.fixture
def portfolios(world) -> list[Private]:
    """Three quirion portfolios and one depot of another provider."""
    return [
        _depot(world, "Portfolio Rente", 501, "quirion"),
        _depot(world, "Portfolio Kinder", 502, " Quirion "),
        _depot(world, "Portfolio Reise", 503, "quirion"),
        _depot(world, "Anderes Depot", 504, "Andere Bank"),
    ]


def _extras(world: World, depot: Private) -> list[str]:
    return [x.iban_masked for x in _account(world, depot.account_id).extra_ibans]


def _payout_ticked(world: World, bank: Private, depot: Private, amount: str = "500.00"):
    """A payout of `amount` from `depot` to the bank naming the clearing IBAN, linked by hand
    to the depot's cash-out with the tick."""
    cash_out = depot.line(MONDAY, f"-{amount}", purpose="Auszahlung")
    credit = bank.line(MONDAY, amount, name="quirion", iban=CLEARING, purpose="Auszahlung")
    _book(world, cash_out, f"-{amount}", C.INTERNAL_TRANSFER_OUT)
    _book(world, credit, amount, C.INTERNAL_TRANSFER_IN)
    return _link(world, cash_out, credit, tick=True), cash_out, credit


def test_a_payouts_tick_adds_the_iban_to_every_depot_of_the_provider(world, bank, portfolios):
    rente, kinder, reise, other = portfolios
    link, _, _ = _payout_ticked(world, bank, rente)
    assert link.iban_learned is T.LEARNED
    held = [_extras(world, d) for d in portfolios]
    assert held[0] == held[1] == held[2] == [protect_iban(CLEARING, TEST_IBAN_KEY).masked]
    assert held[3] == []  # another provider's depot
    added = _events(world, "account.iban_added")
    assert sorted(e.entity_id for e in added) == sorted(
        d.account_id for d in (rente, kinder, reise)
    )
    # each depot's own IBAN stays its own
    for depot, number in ((rente, 501), (kinder, 502), (reise, 503)):
        own = world.query(
            lambda c, d=depot: c.execute(
                select(account_table.c.iban_masked).where(account_table.c.id == d.account_id)
            ).scalar_one()
        )
        assert own is not None and own.endswith(_iban(number)[-4:])


def test_another_providers_depot_cannot_take_the_shared_iban(world, bank, portfolios):
    rente, _kinder, _reise, other = portfolios
    _payout_ticked(world, bank, rente)
    later = bank.line(date(2026, 11, 2), "200.00", name="quirion", iban=CLEARING)
    assert world.query(accounts.transfer_iban_outcome, other.account_id, later) is T.OWN_ACCOUNT
    # a depot of the provider holding it already: known
    assert world.query(accounts.transfer_iban_outcome, rente.account_id, later) is T.KNOWN


def test_a_debit_naming_the_shared_iban_asks_which_portfolio_it_paid(world, bank, portfolios):
    """A debit to the clearing IBAN keeps today's behaviour: its counterpart may be on any
    depot holding it; two fitting cash lines ask (transfer.ambiguous), one is linked."""
    rente, kinder, reise, _ = portfolios
    _payout_ticked(world, bank, rente)
    day = date(2026, 11, 9)
    in_kinder = kinder.line(day, "300.00", purpose="Einzahlung")
    in_reise = reise.line(day, "300.00", purpose="Einzahlung")
    for tx in (in_kinder, in_reise):
        _book(world, tx, "300.00", C.INTERNAL_TRANSFER_IN)
    debit = bank.line(day, "-300.00", name="quirion", iban=CLEARING, purpose="Sparplan")
    world.cmd(matching.match_line, debit, iban_key=TEST_IBAN_KEY, ai_available=False)
    assert _linked_to(world, debit) == []
    [card] = [c for c in _open(world) if c.leg.id == debit]
    assert card.code is OpenTransferCode.AMBIGUOUS
    assert {c.id for c in card.candidates} == {in_kinder, in_reise}

    single = date(2026, 11, 23)
    in_one = reise.line(single, "150.00", purpose="Einzahlung")
    _book(world, in_one, "150.00", C.INTERNAL_TRANSFER_IN)
    paid = bank.line(single, "-150.00", name="quirion", iban=CLEARING, purpose="Sparplan")
    world.cmd(matching.match_line, paid, iban_key=TEST_IBAN_KEY, ai_available=False)
    assert _linked_to(world, paid) == [in_one]


def test_vergessen_on_one_portfolio_keeps_the_others_and_their_rules_off(
    world, bank, portfolios, monkeypatch
):
    """„Vergessen“ removes the IBAN from that depot only; the rules its learning switched off
    stay off until no depot holds it any more."""
    from db.test_services_private_matching import _answer_line

    from hausbuch.db.tables import matching_rule as rule_table

    monkeypatch.setattr(accounts, "has_payee_answers", lambda conn, named: False)
    earlier = bank.line(date(2026, 9, 1), "-80.00", name="quirion", iban=CLEARING, purpose="x")
    _answer_line(world, earlier, "-80.00", "hh_investment", learn=True)
    rules = lambda: world.query(  # noqa: E731
        lambda c: c.execute(select(rule_table.c.enabled)).scalars().all()
    )
    assert rules() == [True]
    rente, kinder, reise, _ = portfolios
    _payout_ticked(world, bank, rente)
    assert rules() == [False]
    for depot in (rente, kinder):
        [extra] = _account(world, depot.account_id).extra_ibans
        world.cmd(accounts.forget_extra_iban, depot.account_id, extra.id)
        assert rules() == [False]
    assert _extras(world, rente) == _extras(world, kinder) == []
    assert len(_extras(world, reise)) == 1
    [extra] = _account(world, reise.account_id).extra_ibans
    world.cmd(accounts.forget_extra_iban, reise.account_id, extra.id)
    assert rules() == [True]
    removed = _events(world, "account.iban_removed")
    assert [len(e.payload["rules_switched_on"]) for e in removed] == [0, 0, 1]


def test_a_debits_tick_teaches_one_depot_only(world, bank, portfolios):
    """D635 unchanged on a debit: only the ticked depot learns the IBAN."""
    rente, kinder, reise, _ = portfolios
    deposit = bank.line(MONDAY, "-250.00", name="quirion", iban=CLEARING, purpose="Sparplan")
    cash_in = kinder.line(MONDAY, "250.00", purpose="Einzahlung")
    _book(world, cash_in, "250.00", C.INTERNAL_TRANSFER_IN)
    _book(world, deposit, "-250.00", C.INTERNAL_TRANSFER_OUT)
    assert _link(world, deposit, cash_in, tick=True).iban_learned is T.LEARNED
    assert [len(_extras(world, d)) for d in (rente, kinder, reise)] == [0, 1, 0]


def _pairs(world: World) -> set[tuple]:
    from hausbuch.db.tables import transfer_link as link_table

    k = link_table.c
    return set(
        world.query(
            lambda c: (
                c.execute(
                    select(k.out_transaction_id, k.in_transaction_id).where(
                        k.superseded_by.is_(None)
                    )
                )
                .tuples()
                .all()
            )
        )
    )


def test_two_equal_payouts_from_two_portfolios_link_after_both_answers(world, bank, portfolios):
    """Review of 11 Dec 2026: two payouts of 500 € a day apart, from two portfolios whose
    cash-outs are booked. After both answers both pairs are linked, whichever answer settles
    which (the answer tries the transfer legs near the payout on the depots holding the IBAN)
    and no transfer card is left."""
    from datetime import timedelta

    from hausbuch.schemas.api import PortfolioChosenBody
    from hausbuch.services import transfers

    rente, kinder, _reise, _ = portfolios
    _payout_ticked(world, bank, rente, amount="77.00")
    before = _pairs(world)
    day = date(2026, 11, 9)
    out_rente = rente.line(day, "-500.00", purpose="Auszahlung")
    out_kinder = kinder.line(day, "-500.00", purpose="Auszahlung")
    for tx in (out_rente, out_kinder):
        _book(world, tx, "-500.00", C.INTERNAL_TRANSFER_OUT)
    first = bank.line(day, "500.00", name="quirion", iban=CLEARING, purpose="Auszahlung")
    second = bank.line(day + timedelta(days=1), "500.00", name="quirion", iban=CLEARING)
    for tx in (first, second):
        _book(world, tx, "500.00", C.INTERNAL_TRANSFER_IN)
    assert _pairs(world) == before
    world.cmd(accounts.choose_portfolio, first, PortfolioChosenBody(account_id=rente.account_id))
    world.cmd(accounts.choose_portfolio, second, PortfolioChosenBody(account_id=kinder.account_id))
    assert _pairs(world) - before == {(out_rente, first), (out_kinder, second)}
    assert world.query(transfers.open_transfers, date(2027, 1, 15)) == []
    assert world.query(accounts.portfolio_items) == []


def test_an_answered_payout_books_the_chosen_depots_unbooked_cash_out(world, bank, portfolios):
    """Review of 11 Dec 2026: the answered payout names the chosen depot as its own IBAN would,
    so that depot's cash-out, not booked yet, is booked as the transfer's leg and linked when
    the depot's statement is imported (relink)."""
    from db.test_services_transfer_named_leg import _booked

    from hausbuch.schemas.api import PortfolioChosenBody
    from hausbuch.services import transfers

    rente, kinder, _reise, _ = portfolios
    _payout_ticked(world, bank, rente, amount="77.00")
    day = date(2026, 11, 9)
    payout = bank.line(day, "640.00", name="quirion", iban=CLEARING, purpose="Auszahlung")
    _book(world, payout, "640.00", C.INTERNAL_TRANSFER_IN)
    chosen = world.cmd(
        accounts.choose_portfolio, payout, PortfolioChosenBody(account_id=kinder.account_id)
    )
    assert chosen.linked is False
    cash_out = kinder.line(day, "-640.00", purpose="Auszahlung")  # no rows yet
    assert world.cmd(transfers.relink, kinder.account_id) == 1
    assert _linked_to(world, cash_out) == [payout]
    assert [b[0] for b in _booked(world, cash_out)] == ["internal_transfer_out"]
