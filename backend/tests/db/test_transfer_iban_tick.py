"""Phase 10 §7.42 (D590–D594) under hausbuch_app and RLS: the transfer panel's tick „Künftig
solche Überträge automatisch verknüpfen“. A bank line naming an IBAN no own account holds,
linked by hand to a leg of an own account without an IBAN, with the tick ticked, teaches that
account the IBAN, so the next transfer naming it is booked and linked by the matcher; never
without the tick, never an IBAN another own account holds or other payees use, never over an
IBAN the account holds; and the learned IBAN can be forgotten again (append-only events).
Invented names and IBANs only."""

from datetime import date
from decimal import Decimal

import pytest
from db.db_support import TEST_IBAN_KEY
from db.matching_support import World
from db.test_services_private_matching import NOW, PRIVATE_IBAN, Private
from db.test_services_transfer_named_leg import DEPOT_B_IBAN, DEPOT_IBAN
from db.test_services_transfers import FRIEND_IBAN
from sqlalchemy import select, update

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import allocation as allocation_table
from hausbuch.db.tables import event as event_table
from hausbuch.db.tables import transfer_link as link_table
from hausbuch.rules.errors import RuleError
from hausbuch.schemas.allocation import (
    AllocationCategory,
    AllocationDraft,
    AllocationMethod,
    AllocationSet,
)
from hausbuch.schemas.household import (
    OpenTransferCode,
    TransferIbanOutcome,
    TransferLinkKind,
    TransferLinkRequest,
    TransferMatchedBy,
)
from hausbuch.services import accounts, allocations, matching, review, statements, transfers
from hausbuch.services.errors import ConflictError, NotFoundError
from hausbuch.services.iban import protect_iban

pytestmark = pytest.mark.db

C = AllocationCategory
T = TransferIbanOutcome
TODAY = NOW.date()
MONDAY = date(2026, 10, 5)


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0], now=NOW)


@pytest.fixture
def bank(world) -> Private:
    return Private(world)


def _depot(world: World, label: str, scratch_iban: str) -> Private:
    """A depot of the household whose IBAN is not known yet (D156: none at creation)."""
    depot = Private.__new__(Private)
    depot.world = world
    with workspace_transaction(world.engine, world.ws) as conn:
        depot.account_id = world._account(conn, scratch_iban, owner=True)
        conn.execute(
            update(account_table)
            .where(account_table.c.id == depot.account_id)
            .values(kind="depot", label=label, iban_masked=None, iban_hmac=None)
        )
    depot.import_id = depot.add_import(world.now)
    return depot


def _book(world: World, tx, amount: str, category: C) -> None:
    """A person's own answer."""
    world.cmd(
        allocations.record_set,
        AllocationSet(
            transaction_id=tx,
            allocations=[AllocationDraft(amount=Decimal(amount), category=category)],
            method=AllocationMethod.USER,
            confidence=Decimal("1.000"),
        ),
        confirm=True,
        auto=False,
    )


def _open(world: World):
    return world.query(transfers.open_transfers, TODAY)


def _link(world: World, out_tx, in_tx, *, tick: bool) -> object:
    body = TransferLinkRequest(
        kind=TransferLinkKind.DEPOT_CASH,
        out_transaction_id=out_tx,
        in_transaction_id=in_tx,
        remember_iban=tick,
    )
    return world.cmd(transfers.link_by_hand, body, iban_key=TEST_IBAN_KEY)


def _iban(world: World, account_id) -> str | None:
    return world.query(
        lambda c: c.execute(
            select(account_table.c.iban_masked).where(account_table.c.id == account_id)
        ).scalar_one()
    )


def _events(world: World, type_: str):
    return world.query(
        lambda c: c.execute(
            select(event_table).where(event_table.c.type == type_).order_by(event_table.c.seq)
        ).all()
    )


def _ambiguous(world: World, bank: Private, *, iban: str | None = DEPOT_IBAN):
    """A bank debit of 500 € to the depots' bank and a 500 € credit on each of two depots
    without an IBAN, the same day: the debit's card asks which depot (transfer.ambiguous)."""
    a, b = _depot(world, "Depot A", DEPOT_IBAN), _depot(world, "Depot B", DEPOT_B_IBAN)
    out = bank.line(MONDAY, "-500.00", name="Depotbank", iban=iban, purpose="Sparplan")
    in_a = a.line(MONDAY, "500.00", purpose="Einzahlung")
    in_b = b.line(MONDAY, "500.00", purpose="Einzahlung")
    # The credits first: booked before the debit is, neither has a counterpart to link yet.
    _book(world, in_a, "500.00", C.INTERNAL_TRANSFER_IN)
    _book(world, in_b, "500.00", C.INTERNAL_TRANSFER_IN)
    _book(world, out, "-500.00", C.INTERNAL_TRANSFER_OUT)
    return a, b, out, in_a, in_b


def _card(world: World, leg_id):
    return next(o for o in _open(world) if o.leg.id == leg_id)


def test_the_card_offers_the_tick_and_linking_with_it_teaches_the_depot_its_iban(world, bank):
    a, b, out, in_a, in_b = _ambiguous(world, bank)
    card = _card(world, out)
    assert card.code is OpenTransferCode.AMBIGUOUS
    assert {c.id: c.link_tick for c in card.candidates} == {in_a: T.LEARNED, in_b: T.LEARNED}
    assert card.leg.link_tick is None  # the waiting leg itself carries none

    link = _link(world, out, in_a, tick=True)
    assert link.iban_learned is T.LEARNED
    assert link.matched_by is TransferMatchedBy.USER
    assert _iban(world, a.account_id) is not None
    assert _iban(world, b.account_id) is None
    [learned] = _events(world, "account.iban_learned")
    assert learned.entity_id == a.account_id
    assert learned.payload["transaction_id"] == str(out)
    assert learned.payload["payment"] is False
    assert learned.payload["iban_masked"] == _iban(world, a.account_id)

    # The next transfer naming that IBAN is the depot's: booked by the IBAN and linked by
    # the matcher, with no card.
    later_in = a.line(date(2026, 11, 2), "300.00", purpose="Einzahlung")
    _book(world, later_in, "300.00", C.INTERNAL_TRANSFER_IN)
    later = bank.line(date(2026, 11, 2), "-300.00", name="Depotbank", iban=DEPOT_IBAN)
    world.cmd(matching.match_line, later, iban_key=TEST_IBAN_KEY, ai_available=False)
    rows = world.query(
        lambda c: c.execute(
            select(allocation_table.c.category, allocation_table.c.status).where(
                allocation_table.c.transaction_id == later,
                allocation_table.c.status != "superseded",
            )
        ).all()
    )
    assert [tuple(r) for r in rows] == [("internal_transfer_out", "confirmed")]
    links = world.query(
        lambda c: c.execute(
            select(link_table.c.in_transaction_id, link_table.c.matched_by).where(
                link_table.c.out_transaction_id == later
            )
        ).all()
    )
    assert [tuple(r) for r in links] == [(later_in, TransferMatchedBy.MATCHER.value)]
    assert all(o.leg.id not in (later, later_in) for o in _open(world))


def test_without_the_tick_nothing_is_learned(world, bank):
    a, _b, out, in_a, _in_b = _ambiguous(world, bank)
    link = _link(world, out, in_a, tick=False)
    assert link.iban_learned is None
    assert _iban(world, a.account_id) is None
    assert _events(world, "account.iban_learned") == []


def test_a_line_without_an_iban_greys_the_tick_out(world, bank):
    _a, _b, out, in_a, in_b = _ambiguous(world, bank, iban=None)
    card = _card(world, out)
    assert {c.link_tick for c in card.candidates} == {T.NO_IBAN}
    link = _link(world, out, in_a, tick=True)  # an old client's tick changes nothing
    assert link.iban_learned is T.NO_IBAN
    assert _events(world, "account.iban_learned") == []


def test_an_iban_other_payees_use_is_never_learned(world, bank):
    """A payment provider's IBAN: the private lines with it name two payees."""
    for name in ("Buchhandlung", "Gartencenter"):
        bank.line(date(2026, 9, 1), "-20.00", name=name, iban=FRIEND_IBAN)
    a, _b, out, in_a, _in_b = _ambiguous(world, bank, iban=FRIEND_IBAN)
    card = _card(world, out)
    assert {c.link_tick for c in card.candidates} == {T.SHARED_IBAN}
    link = _link(world, out, in_a, tick=True)
    assert link.iban_learned is T.SHARED_IBAN
    assert link.id is not None  # the link stands
    assert _iban(world, a.account_id) is None


def test_the_outcome_read_from_the_tables(world, bank):
    """accounts.transfer_iban_outcome: an account's own IBAN is never overwritten, another own
    account's IBAN is never learned, a rental line never teaches."""
    a = _depot(world, "Depot A", DEPOT_IBAN)
    out = bank.line(MONDAY, "-500.00", name="Depotbank", iban=DEPOT_IBAN)
    assert world.query(accounts.transfer_iban_outcome, a.account_id, out) is T.LEARNED
    # A line naming the paying account's own IBAN: another own account holds it.
    own = bank.line(MONDAY, "-1.00", name="Selbst", iban=PRIVATE_IBAN)
    assert world.query(accounts.transfer_iban_outcome, a.account_id, own) is T.OWN_ACCOUNT
    # The depot holds another IBAN: never replaced; §7.47 2 (D635): the line's is learned as an
    # extra (clearing) IBAN; the same one is known.
    other = protect_iban(FRIEND_IBAN, TEST_IBAN_KEY)
    _set_iban(world, a.account_id, other.masked, other.hmac)
    assert world.query(accounts.transfer_iban_outcome, a.account_id, out) is T.LEARNED
    same = protect_iban(DEPOT_IBAN, TEST_IBAN_KEY)
    _set_iban(world, a.account_id, same.masked, same.hmac)
    assert world.query(accounts.transfer_iban_outcome, a.account_id, out) is T.KNOWN
    b = _depot(world, "Depot B", DEPOT_B_IBAN)
    rental = world.line(MONDAY, "-500.00", iban=DEPOT_B_IBAN)
    assert world.query(accounts.transfer_iban_outcome, b.account_id, rental) is T.NOT_PRIVATE


def _set_iban(world: World, account_id, masked, hmac) -> None:
    with workspace_transaction(world.engine, world.ws) as conn:
        conn.execute(
            update(account_table)
            .where(account_table.c.id == account_id)
            .values(iban_masked=masked, iban_hmac=hmac)
        )


def _account(world: World, account_id):
    listed = world.query(lambda c: accounts.with_learned_iban(c, accounts.list_accounts(c)))
    return next(x for x in listed if x.id == account_id)


def test_a_learned_iban_can_be_forgotten(world, bank):
    a, _b, out, in_a, _in_b = _ambiguous(world, bank)
    _link(world, out, in_a, tick=True)
    assert _account(world, a.account_id).iban_learned is True
    assert _account(world, bank.account_id).iban_learned is False
    after = world.cmd(accounts.forget_learned_iban, a.account_id)
    assert (after.iban_learned, after.iban_masked) == (False, None)
    assert _account(world, a.account_id).iban_learned is False
    assert len(_events(world, "account.iban_forgotten")) == 1
    assert len(_events(world, "account.iban_learned")) == 1  # append-only: both stay
    with pytest.raises(ConflictError):
        world.cmd(accounts.forget_learned_iban, a.account_id)
    # The bank account's own IBAN was never learned: nothing to forget.
    with pytest.raises(ConflictError):
        world.cmd(accounts.forget_learned_iban, bank.account_id)
    # Forgotten, the next transfer naming it waits for a person again.
    _in = a.line(date(2026, 11, 2), "300.00", purpose="Einzahlung")
    later = bank.line(date(2026, 11, 2), "-300.00", name="Depotbank", iban=DEPOT_IBAN)
    world.cmd(matching.match_line, later, iban_key=TEST_IBAN_KEY, ai_available=False)
    assert (
        world.query(
            lambda c: c.execute(
                select(link_table.c.id).where(link_table.c.out_transaction_id == later)
            ).all()
        )
        == []
    )


# --- After review (D590–D593 amended) --------------------------------------------------------


def _candidate_tick(world: World, leg_id, candidate_id):
    """The tick the card of either leg shows on the other as its candidate."""
    for card in _open(world):
        for mine, theirs in ((leg_id, candidate_id), (candidate_id, leg_id)):
            if card.leg.id == mine:
                for c in card.candidates:
                    if c.id == theirs:
                        return c.link_tick
    raise AssertionError("no card holds the pair")


def test_a_withdrawal_shows_no_tick_and_learns_nothing(world, bank, blob_store):
    """D590 amended: a payout IBAN is never an exchange's deposit IBAN."""
    from db.test_services_exchange_deposit_fee import PAYOUT_IBAN, _exchange, _export, _movements

    exchange = _exchange(world)
    _export(world, blob_store, exchange.id, "2026-09-01 08:00:00,Withdraw,-500")
    withdrawal = _movements(world, exchange.id)[Decimal("-500.00")]
    credit = bank.line(date(2026, 9, 2), "500.00", name="Binance", iban=PAYOUT_IBAN)
    assert _candidate_tick(world, withdrawal, credit) is None
    body = TransferLinkRequest(
        kind=TransferLinkKind.EXCHANGE_EUR,
        out_movement_id=withdrawal,
        in_transaction_id=credit,
        remember_iban=True,
    )
    link = world.cmd(transfers.link_by_hand, body, iban_key=TEST_IBAN_KEY)
    assert link.iban_learned is None
    assert _iban(world, exchange.id) is None
    assert _events(world, "account.iban_learned") == []


def test_a_card_and_its_write_agree_on_an_exchange_holding_an_iban(world, bank, blob_store):
    """D591 amended: the card reads the account's held IBAN as the write does."""
    from db.test_services_exchange_deposit_fee import DEPOSIT_IBAN, _export, _first_link, _movements

    _, exchange, _, _ = _first_link(world, bank, blob_store)  # it holds its deposit IBAN now
    out = bank.line(date(2026, 10, 12), "-400.00", name="Binance", iban=FRIEND_IBAN)
    _export(world, blob_store, exchange.id, "2026-10-13 08:00:00,Deposit,400")
    deposit = _movements(world, exchange.id)[Decimal("400.00")]
    shown = _candidate_tick(world, deposit, out)
    assert shown is T.HAS_IBAN
    body = TransferLinkRequest(
        kind=TransferLinkKind.EXCHANGE_EUR,
        out_transaction_id=out,
        in_movement_id=deposit,
        remember_iban=True,
    )
    assert world.cmd(transfers.link_by_hand, body, iban_key=TEST_IBAN_KEY).iban_learned is shown
    assert DEPOSIT_IBAN.endswith(_iban(world, exchange.id)[-4:])


def test_a_deposit_with_the_tick_learns_the_deposit_iban_and_the_next_links(
    world, bank, blob_store
):
    from db.test_services_exchange_deposit_fee import (
        DEPOSIT_IBAN,
        _exchange,
        _export,
        _movements,
        _propose,
    )

    exchange = _exchange(world)
    out = bank.line(date(2026, 9, 7), "-900.00", name="Binance", iban=DEPOSIT_IBAN)
    _propose(world, out, "-900.00")  # the model's guess: D162 (8)'s own box does not apply
    _export(world, blob_store, exchange.id, "2026-09-08 08:00:00,Deposit,900")
    deposit = _movements(world, exchange.id)[Decimal("900.00")]
    assert not any(r.in_movement_id == deposit for r in _links(world))
    assert _candidate_tick(world, deposit, out) is T.LEARNED
    body = TransferLinkRequest(
        kind=TransferLinkKind.EXCHANGE_EUR,
        out_transaction_id=out,
        in_movement_id=deposit,
        remember_iban=True,
    )
    link = world.cmd(transfers.link_by_hand, body, iban_key=TEST_IBAN_KEY)
    assert link.iban_learned is T.LEARNED
    assert _iban(world, exchange.id) is not None
    nxt = bank.line(date(2026, 9, 20), "-300.00", name="Binance", iban=DEPOSIT_IBAN)
    world.cmd(matching.match_line, nxt, iban_key=TEST_IBAN_KEY, ai_available=False)
    _export(world, blob_store, exchange.id, "2026-09-21 08:00:00,Deposit,300")
    second = _movements(world, exchange.id)[Decimal("300.00")]
    assert any(
        r.out_transaction_id == nxt and r.in_movement_id == second and r.superseded_by is None
        for r in _links(world)
    )


def _links(world: World):
    return world.query(lambda c: c.execute(select(link_table)).all())


def test_a_card_refund_learns_nothing(world, bank):
    """D590 amended: a card learns only from the bank debit paying it."""
    card = Private.__new__(Private)
    card.world = world
    with workspace_transaction(world.engine, world.ws) as conn:
        card.account_id = world._account(conn, DEPOT_B_IBAN, owner=True)
        conn.execute(
            update(account_table)
            .where(account_table.c.id == card.account_id)
            .values(kind="credit_card", label="Karte", iban_masked=None, iban_hmac=None)
        )
    refund = bank.line(MONDAY, "40.00", name="Kartenbank", iban=DEPOT_IBAN, purpose="Erstattung")
    out = world.query(accounts.transfer_iban_outcome, card.account_id, refund)
    assert out is None


def test_an_iban_with_a_rule_is_greyed_and_never_learned(world, bank):
    """D592 amended: a payee's IBAN (an enabled learned rule) never becomes an own account's."""
    from db.test_services_private_matching import _answer_line

    first = bank.line(date(2026, 9, 1), "-500.00", name="Muster", iban=FRIEND_IBAN, purpose="Miete")
    _answer_line(world, first, "-500.00", "hh_rent", learn=True)
    a = _depot(world, "Depot A", DEPOT_IBAN)
    rent = bank.line(MONDAY, "-500.00", name="Muster", iban=FRIEND_IBAN, purpose="Miete")
    in_a = a.line(MONDAY, "500.00", purpose="Einzahlung")
    _book(world, in_a, "500.00", C.INTERNAL_TRANSFER_IN)
    assert world.query(accounts.transfer_iban_outcome, a.account_id, rent) is T.PAYEE
    link = _link(world, rent, in_a, tick=True)
    assert link.iban_learned is T.PAYEE
    assert _iban(world, a.account_id) is None


def test_forgetting_switches_back_on_the_rules_learning_switched_off(world, bank, monkeypatch):
    """D593 amended: the learn event lists the rules it switched off; forget restores them.
    D592 amended greys the tick while such a rule is on, so only a rule appearing between the
    check and the write is switched off: the check is stubbed here to let one through."""
    from db.test_services_private_matching import _answer_line

    from hausbuch.db.tables import matching_rule as rule_table

    monkeypatch.setattr(accounts, "has_payee_answers", lambda conn, named: False)
    earlier = bank.line(
        date(2026, 9, 1), "-500.00", name="Depotbank", iban=DEPOT_IBAN, purpose="Sparplan"
    )
    _answer_line(world, earlier, "-500.00", "hh_investment", learn=True)
    a, _, out, in_a, _ = _ambiguous(world, bank)
    rules = lambda: world.query(  # noqa: E731
        lambda c: c.execute(select(rule_table.c.id, rule_table.c.enabled)).all()
    )
    [(rule_id, on)] = rules()
    assert on is True
    link = _link(world, out, in_a, tick=True)
    assert link.iban_learned is T.LEARNED
    assert rules() == [(rule_id, False)]
    [learned] = _events(world, "account.iban_learned")
    assert learned.payload["rules_switched_off"] == [str(rule_id)]
    world.cmd(accounts.forget_learned_iban, a.account_id)
    assert rules() == [(rule_id, True)]
    [forgot] = _events(world, "account.iban_forgotten")
    assert forgot.payload["rules_switched_on"] == [str(rule_id)]
    assert [e.entity_id for e in _events(world, "rule.enabled")] == [rule_id]


# --- §7.45 (D625): a depot whose own statements print another IBAN ----------------------------


def _statement(world: World, blob_store, account_id, printed: str | None, *, salt: str = ""):
    """A depot cash statement (tests/test_depot_pdf.py) printing `printed` as its IBAN, or none."""
    from test_card_pdf import draw
    from test_depot_pdf import IBAN as PRINTED
    from test_depot_pdf import page

    text = page()
    if printed is None:
        text = text.replace(f"{PRINTED}IBAN\n", "")
    else:
        text = text.replace(f"{PRINTED}IBAN", f"{printed}IBAN")
    return world.cmd(
        statements.import_statement,
        blob_store,
        account_id,
        draw([text], salt=salt),
        media_type="application/pdf",
        iban_key=TEST_IBAN_KEY,
        original_filename="kontoauszug.pdf",
    )


@pytest.fixture
def quiet_imports(monkeypatch) -> None:
    """No matching job queued for a reconciled import (as tests/db/test_services_depot_import)."""
    monkeypatch.setattr(statements, "_on_reconciled", lambda ctx, import_id: None)


def test_a_depot_whose_statements_print_another_iban_learns_it_as_an_extra_iban(
    world, bank, blob_store, quiet_imports
):
    """§7.47 2 (D635, replacing §7.45's refusal): the bank line names DEPOT_IBAN, depot A's
    imported statement prints another IBAN. The tick adds DEPOT_IBAN as A's extra (clearing)
    IBAN, never as A's own, so the next statement still imports; the next payment naming it
    is linked by the matcher."""
    from test_depot_pdf import IBAN as PRINTED

    a, _b, out, in_a, in_b = _ambiguous(world, bank)
    _statement(world, blob_store, a.account_id, PRINTED)
    card = _card(world, out)
    assert {c.id: c.link_tick for c in card.candidates} == {in_a: T.LEARNED, in_b: T.LEARNED}
    link = _link(world, out, in_a, tick=True)
    assert link.iban_learned is T.LEARNED
    assert _iban(world, a.account_id) is None  # the depot's own IBAN stays its statements'
    [added] = _events(world, "account.iban_added")
    assert added.entity_id == a.account_id and added.payload["transaction_id"] == str(out)
    assert [x.iban_masked for x in _account(world, a.account_id).extra_ibans] == [
        protect_iban(DEPOT_IBAN, TEST_IBAN_KEY).masked
    ]
    nxt = _statement(world, blob_store, a.account_id, PRINTED, salt="next")
    assert nxt.account_id == a.account_id
    later_in = a.line(date(2026, 11, 2), "300.00", purpose="Einzahlung")
    _book(world, later_in, "300.00", C.INTERNAL_TRANSFER_IN)
    later = bank.line(date(2026, 11, 2), "-300.00", name="Depotbank", iban=DEPOT_IBAN)
    world.cmd(matching.match_line, later, iban_key=TEST_IBAN_KEY, ai_available=False)
    assert _linked_to(world, later) == [later_in]


def _linked_to(world: World, out_tx) -> list:
    return world.query(
        lambda c: list(
            c.execute(
                select(link_table.c.in_transaction_id).where(
                    link_table.c.out_transaction_id == out_tx, link_table.c.superseded_by.is_(None)
                )
            ).scalars()
        )
    )


def test_a_depot_holding_an_iban_learns_a_second_and_forgets_it(world, bank):
    """§7.47 2 (D635): a depot that holds its own IBAN learns the clearing IBAN a payment names
    as an extra IBAN (the tick no longer says has_iban); the next payment naming it is linked
    by the matcher; „Vergessen“ removes it (account.iban_removed) and the next payment naming
    it waits for a person again."""
    a, _b, out, in_a, _in_b = _ambiguous(world, bank)
    own = protect_iban(FRIEND_IBAN, TEST_IBAN_KEY)
    _set_iban(world, a.account_id, own.masked, own.hmac)
    assert _candidate_tick(world, out, in_a) is T.LEARNED
    assert _link(world, out, in_a, tick=True).iban_learned is T.LEARNED
    assert _iban(world, a.account_id) == own.masked  # never replaced
    [extra] = _account(world, a.account_id).extra_ibans
    assert extra.iban_masked == protect_iban(DEPOT_IBAN, TEST_IBAN_KEY).masked
    # the same IBAN again is known
    again = bank.line(date(2026, 10, 20), "-1.00", name="Depotbank", iban=DEPOT_IBAN)
    assert world.query(accounts.transfer_iban_outcome, a.account_id, again) is T.KNOWN
    later_in = a.line(date(2026, 11, 2), "300.00", purpose="Einzahlung")
    _book(world, later_in, "300.00", C.INTERNAL_TRANSFER_IN)
    later = bank.line(date(2026, 11, 2), "-300.00", name="Depotbank", iban=DEPOT_IBAN)
    world.cmd(matching.match_line, later, iban_key=TEST_IBAN_KEY, ai_available=False)
    assert _linked_to(world, later) == [later_in]

    shown = world.cmd(accounts.forget_extra_iban, a.account_id, extra.id)
    assert shown.extra_ibans == [] and shown.iban_masked == own.masked
    [removed] = _events(world, "account.iban_removed")
    assert removed.payload["extra_iban_id"] == str(extra.id)
    with pytest.raises(NotFoundError):
        world.cmd(accounts.forget_extra_iban, a.account_id, extra.id)
    last_in = a.line(date(2026, 12, 1), "200.00", purpose="Einzahlung")
    _book(world, last_in, "200.00", C.INTERNAL_TRANSFER_IN)
    last = bank.line(date(2026, 12, 1), "-200.00", name="Depotbank", iban=DEPOT_IBAN)
    world.cmd(matching.match_line, last, iban_key=TEST_IBAN_KEY, ai_available=False)
    assert _linked_to(world, last) == []


def test_a_depot_whose_statements_print_the_named_iban_learns_it(
    world, bank, blob_store, quiet_imports
):
    a, _b, out, in_a, _in_b = _ambiguous(world, bank)
    _statement(world, blob_store, a.account_id, DEPOT_IBAN)
    assert _candidate_tick(world, out, in_a) is T.LEARNED
    assert _link(world, out, in_a, tick=True).iban_learned is T.LEARNED
    assert _iban(world, a.account_id) == protect_iban(DEPOT_IBAN, TEST_IBAN_KEY).masked
    # The statement's own IBAN is the learned one: the next statement imports.
    nxt = _statement(world, blob_store, a.account_id, DEPOT_IBAN, salt="next")
    assert nxt.account_id == a.account_id


def test_a_depot_whose_statements_print_no_iban_learns_it(world, bank, blob_store, quiet_imports):
    a, _b, out, in_a, _in_b = _ambiguous(world, bank)
    _statement(world, blob_store, a.account_id, None)
    assert world.query(accounts.depot_printed_ibans) == {}
    assert _candidate_tick(world, out, in_a) is T.LEARNED
    assert _link(world, out, in_a, tick=True).iban_learned is T.LEARNED
    assert _iban(world, a.account_id) is not None


# --- §7.47 9 (D642): a tick on a depot without statements, checked by its first statement -----


def _learned_then_statement(world, bank, blob_store, printed):
    """Depot A has no statement; the tick teaches it DEPOT_IBAN as its own; then its first
    statement, printing `printed`, is imported."""
    a, _b, out, in_a, _in_b = _ambiguous(world, bank)
    assert _link(world, out, in_a, tick=True).iban_learned is T.LEARNED
    _statement(world, blob_store, a.account_id, printed)
    return a, out


def _depot_cards(world: World):
    return world.query(accounts.depot_iban_items)


def test_a_first_statement_printing_another_iban_imports_and_asks(
    world, bank, blob_store, quiet_imports
):
    from test_depot_pdf import IBAN as PRINTED

    a, out = _learned_then_statement(world, bank, blob_store, PRINTED)  # no account_mismatch
    [card] = _depot_cards(world)
    assert card.account_id == a.account_id and card.kind == "depot_iban_check"
    assert [i for i in world.query(review.inbox, TODAY) if i.kind == "depot_iban_check"] == [card]
    assert "IBAN" in card.question and "DE" not in card.reasoning  # quotes no IBAN

    shown = world.cmd(
        accounts.keep_learned_as_clearing, blob_store, a.account_id, iban_key=TEST_IBAN_KEY
    )
    assert shown.iban_masked == protect_iban(PRINTED, TEST_IBAN_KEY).masked
    assert [x.iban_masked for x in shown.extra_ibans] == [
        protect_iban(DEPOT_IBAN, TEST_IBAN_KEY).masked
    ]
    assert shown.iban_learned is False
    assert _depot_cards(world) == []
    [added] = _events(world, "account.iban_added")
    assert added.payload["transaction_id"] == str(out)
    with pytest.raises(ConflictError):  # nothing to decide any more
        world.cmd(
            accounts.keep_learned_as_clearing, blob_store, a.account_id, iban_key=TEST_IBAN_KEY
        )
    # the next statement imports by its own IBAN; a payment naming the clearing IBAN is A's
    nxt = _statement(world, blob_store, a.account_id, PRINTED, salt="next")
    assert nxt.account_id == a.account_id
    later_in = a.line(date(2026, 11, 2), "300.00", purpose="Einzahlung")
    _book(world, later_in, "300.00", C.INTERNAL_TRANSFER_IN)
    later = bank.line(date(2026, 11, 2), "-300.00", name="Depotbank", iban=DEPOT_IBAN)
    world.cmd(matching.match_line, later, iban_key=TEST_IBAN_KEY, ai_available=False)
    assert _linked_to(world, later) == [later_in]


def test_forgetting_the_learned_iban_ends_the_card(world, bank, blob_store, quiet_imports):
    from test_depot_pdf import IBAN as PRINTED

    a, _out = _learned_then_statement(world, bank, blob_store, PRINTED)
    assert len(_depot_cards(world)) == 1
    world.cmd(accounts.forget_learned_iban, a.account_id)
    assert _iban(world, a.account_id) is None
    assert _depot_cards(world) == []


def test_a_first_statement_printing_the_learned_iban_asks_nothing(
    world, bank, blob_store, quiet_imports
):
    _learned_then_statement(world, bank, blob_store, DEPOT_IBAN)
    assert _depot_cards(world) == []


def test_a_confirmed_iban_still_refuses_another_statement(world, bank, blob_store, quiet_imports):
    """The import is relaxed only while the depot's IBAN is the tick's."""
    from test_depot_pdf import IBAN as PRINTED

    a, _b, _out, _in_a, _in_b = _ambiguous(world, bank)
    own = protect_iban(FRIEND_IBAN, TEST_IBAN_KEY)
    _set_iban(world, a.account_id, own.masked, own.hmac)
    with pytest.raises(RuleError):
        _statement(world, blob_store, a.account_id, PRINTED)


def _keep(world: World, blob_store, depot: Private):
    return world.cmd(
        accounts.keep_learned_as_clearing, blob_store, depot.account_id, iban_key=TEST_IBAN_KEY
    )


def test_forgetting_an_extra_iban_switches_back_on_the_rules_its_learning_switched_off(
    world, bank, monkeypatch
):
    """§7.47 2 (D635): the account.iban_added event lists the rules the learning switched off;
    „Vergessen“ on the extra IBAN switches them on again (rule.enabled)."""
    from db.test_services_private_matching import _answer_line

    from hausbuch.db.tables import matching_rule as rule_table

    monkeypatch.setattr(accounts, "has_payee_answers", lambda conn, named: False)
    earlier = bank.line(
        date(2026, 9, 1), "-500.00", name="Depotbank", iban=DEPOT_IBAN, purpose="Sparplan"
    )
    _answer_line(world, earlier, "-500.00", "hh_investment", learn=True)
    a, _, out, in_a, _ = _ambiguous(world, bank)
    own = protect_iban(FRIEND_IBAN, TEST_IBAN_KEY)
    _set_iban(world, a.account_id, own.masked, own.hmac)
    rules = lambda: world.query(  # noqa: E731
        lambda c: c.execute(select(rule_table.c.id, rule_table.c.enabled)).all()
    )
    [(rule_id, on)] = rules()
    assert on is True
    assert _link(world, out, in_a, tick=True).iban_learned is T.LEARNED
    assert rules() == [(rule_id, False)]
    [added] = _events(world, "account.iban_added")
    assert added.payload["rules_switched_off"] == [str(rule_id)]
    [extra] = _account(world, a.account_id).extra_ibans
    world.cmd(accounts.forget_extra_iban, a.account_id, extra.id)
    assert rules() == [(rule_id, True)]
    [removed] = _events(world, "account.iban_removed")
    assert removed.payload["rules_switched_on"] == [str(rule_id)]


def test_forgetting_the_learned_iban_matches_its_waiting_lines_again(world, bank):
    """§7.47 9 (D642), and every D593 forget: the lines naming the forgotten IBAN that wait in
    Zu prüfen are matched again. The account trigger reads the IBAN from the learned event's
    line (the job names the account, never an IBAN), so it still finds them once the account
    holds none; linked and booked lines stay as they are."""
    from sqlalchemy import text

    from hausbuch.jobs import enqueue

    a, _b, out, in_a, _in_b = _ambiguous(world, bank)
    _link(world, out, in_a, tick=True)
    waiting = bank.line(date(2026, 11, 3), "-120.00", name="Depotbank", iban=DEPOT_IBAN)
    world.query(lambda c: c.execute(text("DELETE FROM procrastinate_jobs")))
    world.cmd(accounts.forget_learned_iban, a.account_id)
    assert _iban(world, a.account_id) is None
    found = world.query(matching.waiting_lines, enqueue.TRIGGER_ACCOUNT, a.account_id)
    assert found == [waiting]
    queued = world.query(
        lambda c: list(
            c.execute(
                text(
                    "SELECT args->>'trigger' FROM procrastinate_jobs"
                    " WHERE task_name = 'rematch_waiting' AND status = 'todo'"
                )
            ).scalars()
        )
    )
    assert queued == [enqueue.waiting_trigger(enqueue.TRIGGER_ACCOUNT, a.account_id)]
