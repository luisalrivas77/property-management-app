"""Phase 10 §7.43 (a), D600–D604: „Antwort zurücknehmen“ on an exchange movement. A person's
answer or a booking by code is taken back: a new proposed row of the kind the movement was last
proposed as, the answer kept in the history; code never books it again; a movement a transfer
link holds is refused; the lots follow on the next read. Invented exchange, coins, quantities
and prices only."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from db.test_services_holdings import _account, _price
from db.test_wallet_dust_and_swap import _coin, _group
from sqlalchemy import insert, select, update

from hausbuch.db.tables import asset_movement as movement_table
from hausbuch.db.tables import event as event_table
from hausbuch.db.tables import transfer_link as link_table
from hausbuch.rules.errors import RuleError
from hausbuch.schemas.enums import AccountKind
from hausbuch.schemas.household import AnswerMovementBody, MovementKind
from hausbuch.services import holdings, tiny_entries
from hausbuch.services.exchange import imports

pytestmark = pytest.mark.db

AT = datetime(2026, 11, 13, 8, tzinfo=UTC)
ON = date(2026, 11, 16)
HEADER = (
    "Transaction ID; Transaction type; Currency; Asset; Eur (amount); Asset (amount); "
    "Asset (market price); Fee; Date (UTC - Coordinated Universal Time)\n"
)
BUY = "tx-buy-0001; Buy; Eur; Btc; 250.00; 0.004; 62500.0000000000; 0; 2026-03-02 10:15:31\n"
DEPOSIT = "tx-dep-0002; Deposit; ; Btc; ; 0.001; ; 0.0000000000; 2026-03-10 07:00:00\n"
TINY = "tx-dep-0003; Deposit; ; Btc; ; 0.0000001; ; 0.0000000000; 2026-03-10 08:00:00\n"
WITHDRAW = "tx-out-0004; Withdrawal; ; Btc; ; 0.0005; ; 0.0000000000; 2026-03-11 09:00:00\n"


def _exchange(run, ws):
    from db.db_support import TEST_IBAN_KEY

    from hausbuch.schemas.bank import AccountCreate
    from hausbuch.services.accounts import create_account

    return run(
        ws,
        create_account,
        AccountCreate(
            label="Testbörse",
            bank="BISON",
            kind=AccountKind.EXCHANGE,
            provider="BISON",
            opening_balance=Decimal("0.00"),
            opening_balance_on=date(2026, 1, 1),
        ),
        iban_key=TEST_IBAN_KEY,
        now=AT,
    ).id


def _upload(run, ws, blob_store, account, text, n):
    return run(
        ws,
        imports.import_export,
        blob_store,
        account,
        (HEADER + text).encode(),
        media_type="text/csv",
        original_filename=f"export-{n}.csv",
        now=AT.replace(minute=n),
    )


def _moves(read, ws, account):
    return {m.id: m for m in read(ws, imports.exchange_movements, account)}


def _of_kind(read, ws, account, kind):
    return [m for m in read(ws, imports.exchange_movements, account) if m.kind.value == kind]


def _events(read, ws, entity_id):
    e = event_table.c
    return read(
        ws,
        lambda conn: conn.execute(
            select(e.type, e.payload).where(e.entity_id == entity_id).order_by(e.seq)
        ).all(),
    )


def _code(run, ws, *args):
    with pytest.raises(RuleError) as caught:
        run(ws, imports.undo_movement, *args)
    return caught.value.code


def test_an_answer_taken_back_is_asked_again_and_kept_in_the_history(
    run, read, blob_store, fresh_workspaces
):
    ws, other = fresh_workspaces
    account = _exchange(run, ws)
    _upload(run, ws, blob_store, account, BUY + DEPOSIT, 1)
    [deposit] = _of_kind(read, ws, account, "cashback_reward")
    assert (deposit.status.value, deposit.answered_by, deposit.undoable) == (
        "proposed",
        None,
        False,
    )
    answered_id = run(
        ws,
        imports.answer_movement,
        deposit.id,
        AnswerMovementBody(kind=MovementKind.INTERNAL_TRANSFER_IN),
    )
    answered = _moves(read, ws, account)[answered_id]
    assert (answered.kind.value, answered.answered_by, answered.undoable) == (
        "internal_transfer_in",
        "person",
        True,
    )

    new_id = run(ws, imports.undo_movement, answered_id)

    current = _moves(read, ws, account)
    assert answered_id not in current  # superseded, kept in the table
    again = current[new_id]
    assert (again.kind.value, again.status.value, again.quantity) == (
        "cashback_reward",
        "proposed",
        Decimal("0.001"),
    )
    assert again.question == "exchange.deposit_question"
    assert (again.answered_by, again.undoable) == (None, False)
    assert [t for t, _ in _events(read, ws, answered_id)][-1] == "movement.superseded"
    [proposed, undone] = _events(read, ws, new_id)
    assert proposed[0] == "movement.proposed"
    assert undone == (
        "movement.answer_undone",
        {
            "undone_movement_id": str(answered_id),
            "answered_kind": "internal_transfer_in",
            "proposed_kind": "cashback_reward",
            "by_app": False,
        },
    )
    # Asked in Zu prüfen again; answered again, it can be taken back again.
    assert any(i.kind.value == "exchange_movement" for i in read(ws, imports.exchange_inbox_items))
    run(ws, imports.confirm_movement, new_id)
    assert _moves(read, ws, account)[new_id].undoable is True
    # Another workspace cannot reach it.
    from hausbuch.services.errors import NotFoundError

    with pytest.raises(NotFoundError):
        run(other, imports.undo_movement, new_id)


def test_only_an_answer_can_be_taken_back(run, read, blob_store, fresh_workspaces):
    ws, _ = fresh_workspaces
    account = _exchange(run, ws)
    _upload(run, ws, blob_store, account, BUY + DEPOSIT, 1)
    moves = list(_moves(read, ws, account).values())
    [deposit] = [m for m in moves if m.kind.value == "cashback_reward"]
    # A trade's legs (code confirmed them, D166) and a still proposed movement hold no answer.
    for move in moves:
        assert (move.answered_by, move.undoable) == (None, False)
        assert _code(run, ws, move.id) == "exchange.undo_not_answered"
    run(ws, imports.confirm_movement, deposit.id)
    run(ws, imports.undo_movement, deposit.id)
    # The answered row is superseded now: a second click on a stale page.
    assert _code(run, ws, deposit.id) == "exchange.undo_stale"

    # A wallet's leg is no exchange movement (its own „Antwort zurücknehmen“ is the group's).
    def wallet_leg(ctx):
        wallet = _account(ctx, AccountKind.WALLET, "Eigene Wallet")
        btc = _coin(ctx, "BTC", "Bitcoin")
        group = _group(ctx, wallet, [(btc, "0.1", "internal_transfer_in")])
        m = movement_table.c
        return ctx.conn.execute(select(m.id).where(m.group_id == group)).scalar_one()

    leg = run(ws, wallet_leg)
    assert _code(run, ws, leg) == "exchange.not_an_exchange"


def test_a_bulk_answer_of_the_withdrawals_is_taken_back_one_by_one(
    run, read, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    account = _exchange(run, ws)
    upload = _upload(run, ws, blob_store, account, BUY + WITHDRAW, 1)
    run(ws, imports.confirm_withdrawals, upload.movement_import.id)
    [out] = _of_kind(read, ws, account, "internal_transfer_out")
    assert (out.status.value, out.answered_by, out.undoable) == ("confirmed", "person", True)
    new_id = run(ws, imports.undo_movement, out.id)
    again = _moves(read, ws, account)[new_id]
    assert (again.kind.value, again.status.value) == ("internal_transfer_out", "proposed")


def test_a_linked_movement_is_refused_until_its_link_ends(run, read, blob_store, fresh_workspaces):
    """D603: a movement a current transfer link holds (here a coin withdrawal paired with an
    own wallet's receipt) is refused with one reason; once the link no longer stands, allowed."""
    ws, _ = fresh_workspaces
    account = _exchange(run, ws)
    upload = _upload(run, ws, blob_store, account, BUY + WITHDRAW, 1)
    run(ws, imports.confirm_withdrawals, upload.movement_import.id)
    [out] = _of_kind(read, ws, account, "internal_transfer_out")

    wallets = []

    def link(ctx):
        wallet = _account(ctx, AccountKind.WALLET, "Eigene Wallet")
        wallets.append(wallet)
        btc = _coin(ctx, "BTC", "Bitcoin")
        group = _group(ctx, wallet, [(btc, "0.0005", "internal_transfer_in")])
        m = movement_table.c
        leg = ctx.conn.execute(select(m.id).where(m.group_id == group)).scalar_one()
        return ctx.conn.execute(
            insert(link_table)
            .values(
                workspace_id=ctx.workspace_id,
                kind="chain",
                out_movement_id=out.id,
                in_movement_id=leg,
                matched_by="user",
                created_at=ctx.now,
            )
            .returning(link_table.c.id)
        ).scalar_one()

    link_id = run(ws, link)
    shown = _moves(read, ws, account)[out.id]
    assert (shown.answered_by, shown.undoable) == ("person", False)
    # §7.46 (4), D631: a person's link is fixed here; the row names the wallet on its other side
    assert (shown.linked, shown.link_releasable) == (True, False)
    assert (shown.linked_account_id, shown.linked_account_name) == (wallets[0], "Eigene Wallet")
    assert _code(run, ws, out.id) == "exchange.undo_linked"

    def end(ctx):
        """The link replaced (as POST /transfers/{id}/unlink writes it): the wallet's receipt
        now paired with another own wallet's send, the exchange's withdrawal free."""
        m, k = movement_table.c, link_table.c
        leg = ctx.conn.execute(select(k.in_movement_id).where(k.id == link_id)).scalar_one()
        btc = ctx.conn.execute(select(m.asset_id).where(m.id == leg)).scalar_one()
        wallet = _account(ctx, AccountKind.WALLET, "Zweite Wallet")
        group = _group(ctx, wallet, [(btc, "-0.0005", "internal_transfer_out")])
        send = ctx.conn.execute(select(m.id).where(m.group_id == group)).scalar_one()
        new = ctx.conn.execute(
            insert(link_table)
            .values(
                workspace_id=ctx.workspace_id,
                kind="chain",
                out_movement_id=send,
                in_movement_id=leg,
                matched_by="user",
                created_at=ctx.now,
            )
            .returning(k.id)
        ).scalar_one()
        ctx.conn.execute(update(link_table).where(k.id == link_id).values(superseded_by=new))

    run(ws, end)
    assert _moves(read, ws, account)[out.id].undoable is True
    run(ws, imports.undo_movement, out.id)


def test_a_released_link_no_longer_holds_the_answer(dbname, run, read, fresh_workspaces):
    """D603 (a current link, §7.43 review fix A): „Stimmt“, then „An eigene Wallet“, then
    „Verknüpfung lösen“: the release ends the link without superseding its row, so only
    services.transfers._current_links tells it no longer holds the withdrawal. Refused while
    the pick's link stands; undoable and taken back once it is released; the matcher's next
    relink writes no new link for the row asked again (the pair is forgotten)."""
    from db.test_wallet_sync_bsc_deposits import Seed, _current, _own_wallet, _relink

    from hausbuch.schemas.events import EventType, MovementRecorded
    from hausbuch.schemas.household import MovementSource
    from hausbuch.services import transfers
    from hausbuch.services.events import append_event

    ws, _ = fresh_workspaces
    seed = Seed(dbname, ws)
    withdrawal = seed.withdrawal(
        "2.001", fee="0.001", tx_hash=None, network=None, status="proposed"
    )
    payload = MovementRecorded(
        account_id=seed.exchange,
        asset_id=seed.bnb,
        kind=MovementKind.INTERNAL_TRANSFER_OUT,
        source=MovementSource.CSV,
    )
    run(ws, lambda ctx: append_event(ctx, EventType.MOVEMENT_PROPOSED, withdrawal, payload))
    run(ws, imports.confirm_movement, withdrawal)
    [answered] = _of_kind(read, ws, seed.exchange, "internal_transfer_out")
    assert (answered.answered_by, answered.undoable) == ("person", True)

    link = run(ws, _own_wallet(answered.id, seed.address))
    [held] = _of_kind(read, ws, seed.exchange, "internal_transfer_out")
    assert (held.answered_by, held.undoable, held.linked) == ("person", False, True)
    # §7.46 (4), D631: an own-wallet pick on a balance-only chain can be released here
    assert held.link_releasable is True and held.linked_account_name is not None
    assert _code(run, ws, held.id) == "exchange.undo_linked"

    run(ws, lambda ctx: transfers.release(ctx, link.id))
    assert _current(read, ws) == []
    [freed] = _of_kind(read, ws, seed.exchange, "internal_transfer_out")
    assert (freed.answered_by, freed.undoable, freed.linked) == ("person", True, False)
    assert (freed.link_releasable, freed.linked_account_id) == (False, None)
    asked = run(ws, imports.undo_movement, freed.id)
    shown = _moves(read, ws, seed.exchange)[asked]
    assert (shown.status.value, shown.answered_by, shown.undoable) == ("proposed", None, False)

    assert run(ws, _relink).written == 0
    assert _current(read, ws) == []


def test_a_booking_by_code_taken_back_is_never_booked_again(
    run, read, blob_store, fresh_workspaces
):
    """D602: an entry under a cent the app booked (§7.42 (c)) is taken back as a person's
    answer is; the next booking by code leaves it to the person, also after a later step
    re-proposes it as a new row (the marker is looked for across the movement's chain)."""
    ws, _ = fresh_workspaces
    account = _exchange(run, ws)
    _upload(run, ws, blob_store, account, BUY, 1)
    [buy] = _of_kind(read, ws, account, "acquisition")
    run(ws, lambda ctx: _price(ctx, buy.asset_id, date(2026, 3, 10), "60000"))
    _upload(run, ws, blob_store, account, BUY + TINY, 2)
    [tiny] = _of_kind(read, ws, account, "cashback_reward")
    assert (tiny.status.value, tiny.answered_by, tiny.undoable) == ("confirmed", "app", True)

    new_id = run(ws, imports.undo_movement, tiny.id)

    assert _events(read, ws, new_id)[-1][1]["by_app"] is True
    assert read(ws, tiny_entries.plan).bookings == []
    assert run(ws, tiny_entries.book).bookings == []
    assert _moves(read, ws, account)[new_id].status.value == "proposed"
    # A later step writes a new proposed row (as a withdrawal history completes one).
    later = run(ws, lambda ctx: imports._supersede(ctx, new_id, {"network": "bitcoin"}))
    assert run(ws, tiny_entries.book).bookings == []
    assert _moves(read, ws, account)[later].status.value == "proposed"
    # The person answers it: that answer stands, and can be taken back again.
    run(ws, imports.confirm_movement, later)
    assert (_moves(read, ws, account)[later].answered_by) == "person"


def test_the_lots_follow_the_answer_taken_back(run, read, blob_store, fresh_workspaces):
    """D604: the lots and the holdings statement read confirmed movements only, so a bonus
    taken back leaves them on the next read; answered again, it is back."""
    ws, _ = fresh_workspaces
    account = _exchange(run, ws)
    _upload(run, ws, blob_store, account, BUY + DEPOSIT, 1)
    [buy] = _of_kind(read, ws, account, "acquisition")
    run(ws, lambda ctx: _price(ctx, buy.asset_id, date(2026, 3, 10), "60000"))
    [deposit] = _of_kind(read, ws, account, "cashback_reward")
    run(ws, imports.confirm_movement, deposit.id)

    def coin():
        tab = read(ws, holdings.crypto_holdings, ON)
        [found] = [c for c in tab.coins if c.asset_id == buy.asset_id]
        return found

    before = coin()
    assert before.units == Decimal("0.005")
    [bonus] = [lot for lot in before.lots if lot.movement_id == deposit.id]
    assert bonus.cost_eur == Decimal("60.00")
    statement = read(ws, holdings.statement, ON)
    assert any(deposit.id in a.movement_ids for a in statement.accounts)

    new_id = run(ws, imports.undo_movement, deposit.id)

    after = coin()
    assert after.units == Decimal("0.004")
    assert all(lot.movement_id not in (deposit.id, new_id) for lot in after.lots)
    statement = read(ws, holdings.statement, ON)
    assert not any({deposit.id, new_id} & set(a.movement_ids) for a in statement.accounts)

    run(ws, imports.confirm_movement, new_id)
    assert coin().units == Decimal("0.005")
