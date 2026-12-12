"""Phase 10 §7.42 (c), D594–D598: crypto entries worth under a cent are booked by code, an
exchange's movement or a wallet's transaction; coming in as a bonus, going out as a fee; the
guards; the lots and the holdings statement; „Antwort zurücknehmen“; the dry run. Invented
wallets, coins, quantities and prices only."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from db.test_services_holdings import _account, _movement, _price
from db.test_wallet_dust_and_swap import AT, DAY, _address, _coin, _group
from sqlalchemy import insert, select

from hausbuch.db.tables import asset_movement as movement_table
from hausbuch.db.tables import event as event_table
from hausbuch.db.tables import movement_group as group_table
from hausbuch.db.tables import transfer_link as link_table
from hausbuch.schemas.enums import AccountKind, ActorType
from hausbuch.services import holdings, tiny_entries
from hausbuch.services.chain.transfers import relink_after_sync
from hausbuch.services.context import Actor
from hausbuch.services.wallet_groups import (
    TINY_ENTRY,
    answered_groups,
    list_groups,
    undo_group,
)

pytestmark = pytest.mark.db

ON = date(2026, 11, 16)


def _exchange(ctx, units, kind, *, price="60000", eur=None, tx_hash=None, source="coingecko_daily"):
    """An exchange with a confirmed purchase of 1 BTC and one proposed movement of `units`."""
    account = _account(ctx, AccountKind.EXCHANGE, "Testbörse")
    btc = _coin(ctx, "BTC", "Bitcoin")
    _movement(ctx, account, btc, "1", AT.replace(hour=9), eur_amount=Decimal("-50000.00"))
    moved = _movement(
        ctx,
        account,
        btc,
        units,
        AT,
        kind=kind,
        status="proposed",
        source="csv",
        eur_amount=None if eur is None else Decimal(eur),
        tx_hash=tx_hash,
    )
    if price is not None:
        _price(ctx, btc, DAY, price, source=source)
    return account, btc, moved


def _row(conn, movement_id):
    m = movement_table.c
    row = conn.execute(select(movement_table).where(m.id == movement_id)).one()
    while row.superseded_by is not None:
        row = conn.execute(select(movement_table).where(m.id == row.superseded_by)).one()
    return row


def _current(read, ws, movement_id):
    row = read(ws, _row, movement_id)
    return row.kind, row.status


# --- an exchange's movement ----------------------------------------------------------------


def test_a_deposit_under_a_cent_is_booked_as_a_bonus(run, read, fresh_workspaces):
    ws, other = fresh_workspaces
    _, btc, deposit = run(ws, lambda ctx: _exchange(ctx, "0.0000001", "cashback_reward"))
    assert read(ws, tiny_entries.plan).counts() == {
        "exchange_in": 1,
        "exchange_out": 0,
        "wallet_in": 0,
        "wallet_out": 0,
    }
    assert read(other, tiny_entries.plan).counts()["exchange_in"] == 0  # its workspace only
    booked = run(ws, tiny_entries.book)
    assert [(b.wallet, b.entry_id, b.kind.value) for b in booked.bookings] == [
        (False, deposit, "cashback_reward")
    ]
    assert _current(read, ws, deposit) == ("cashback_reward", "confirmed")
    # The lot of the bonus: the day's price × units, 0.006 € to the cent.
    tab = read(ws, holdings.crypto_holdings, ON)
    [coin] = [c for c in tab.coins if c.asset_id == btc]
    assert coin.units == Decimal("1.0000001")
    [lot] = [lot for lot in coin.lots if lot.movement_id == deposit]
    assert lot.cost_eur == Decimal("0.01")
    # In the holdings statement's source list.
    statement = read(ws, holdings.statement, ON)
    assert any(deposit in a.movement_ids for a in statement.accounts)
    # The second pass finds nothing.
    assert run(ws, tiny_entries.book).bookings == []


def test_a_withdrawal_under_a_cent_is_booked_as_a_fee(run, read, fresh_workspaces):
    ws, _ = fresh_workspaces
    _, btc, out = run(ws, lambda ctx: _exchange(ctx, "-0.0000001", "internal_transfer_out"))
    run(ws, tiny_entries.book)
    assert _current(read, ws, out) == ("fee", "confirmed")
    tab = read(ws, holdings.crypto_holdings, ON)
    [coin] = [c for c in tab.coins if c.asset_id == btc]
    assert coin.units == Decimal("0.9999999")  # the fee consumed the purchase's lot


@pytest.mark.parametrize(
    "world",
    [
        {"price": None},  # no price: never guessed
        {"source": "spot"},  # a spot read never prices a lot (D291)
        {"price": "100000"},  # exactly one cent
        {"units": "1"},  # a real deposit
        {"eur": "0.02"},  # its own EUR amount says two cents
    ],
)
def test_asked_as_before(run, read, fresh_workspaces, world):
    ws, _ = fresh_workspaces
    units = world.pop("units", "0.0000001")
    _, _, deposit = run(ws, lambda ctx: _exchange(ctx, units, "cashback_reward", **world))
    assert run(ws, tiny_entries.book).bookings == []
    assert _current(read, ws, deposit) == ("cashback_reward", "proposed")


# --- §7.52, D655: an entry of today, before its day's closing price is fetched ---------------

TODAY_AT = datetime(2026, 12, 12, 10, 0, tzinfo=UTC)  # Berlin day 12 Dec 2026
TODAY = date(2026, 12, 12)


def _today(ctx, units, *, rows):
    """An exchange's proposed SOL credit of today; `rows`: (days before today, price, source)."""
    account = _account(ctx, AccountKind.EXCHANGE, "Testbörse")
    sol = _coin(ctx, "SOL", "Solana")
    moved = _movement(
        ctx, account, sol, units, TODAY_AT, kind="cashback_reward", status="proposed", source="csv"
    )
    for back, price, source in rows:
        _price(ctx, sol, date.fromordinal(TODAY.toordinal() - back), price, source=source)
    return moved


def test_an_entry_of_today_is_booked_at_yesterdays_close(run, read, fresh_workspaces):
    """Today only a spot row (never read, at a price that would ask) and yesterday's close:
    0.0000003 × 120 € × 10 is below a cent, booked at once."""
    ws, _ = fresh_workspaces
    rows = [(0, "1000000", "spot"), (1, "120", "kraken_daily")]
    deposit = run(ws, lambda ctx: _today(ctx, "0.0000003", rows=rows))
    booked = run(ws, tiny_entries.book)
    assert [(b.entry_id, b.kind.value) for b in booked.bookings] == [(deposit, "cashback_reward")]
    assert _current(read, ws, deposit) == ("cashback_reward", "confirmed")


@pytest.mark.parametrize(
    "units, rows",
    [
        # Worth 0.002 € at yesterday's close: × 10 is two cents, asked until today's close.
        ("0.00002", [(0, "100", "spot"), (1, "100", "kraken_daily")]),
        # Yesterday's row is a spot read too: never read, no price at all.
        ("0.0000003", [(0, "120", "spot"), (1, "120", "spot")]),
        # The last close is eight days old: outside the week.
        ("0.0000003", [(0, "120", "spot"), (8, "120", "kraken_daily")]),
        # Today's close is there: it wins over yesterday's, and says two cents.
        ("0.0001", [(0, "200", "kraken_daily"), (1, "1", "kraken_daily")]),
    ],
)
def test_an_entry_of_today_asked(run, read, fresh_workspaces, units, rows):
    ws, _ = fresh_workspaces
    deposit = run(ws, lambda ctx: _today(ctx, units, rows=rows))
    assert run(ws, tiny_entries.book).bookings == []
    assert _current(read, ws, deposit) == ("cashback_reward", "proposed")


def test_a_withdrawal_an_own_wallet_received_is_left_to_the_matcher(run, read, fresh_workspaces):
    ws, _ = fresh_workspaces

    def setup(ctx):
        account, btc, out = _exchange(ctx, "-0.0000001", "internal_transfer_out", tx_hash="ab" * 32)
        wallet = _account(ctx, AccountKind.WALLET, "Eigene Wallet")
        _group(ctx, wallet, [(btc, "0.0000001", "internal_transfer_in")], tx_hash="ab" * 32)
        return out

    out = run(ws, setup)
    assert run(ws, tiny_entries.book).bookings == []
    assert _current(read, ws, out) == ("internal_transfer_out", "proposed")


def test_a_linked_leg_is_never_booked(run, read, fresh_workspaces):
    ws, _ = fresh_workspaces

    def setup(ctx):
        _, btc, out = _exchange(ctx, "-0.0000001", "internal_transfer_out")
        wallet = _account(ctx, AccountKind.WALLET, "Eigene Wallet")
        group = _group(ctx, wallet, [(btc, "0.0000001", "internal_transfer_in")])
        [leg] = ctx.conn.execute(
            select(movement_table.c.id).where(movement_table.c.group_id == group)
        ).scalars()
        ctx.conn.execute(
            insert(link_table).values(
                workspace_id=ctx.workspace_id,
                kind="chain",
                out_movement_id=out,
                in_movement_id=leg,
                matched_by="user",
                created_at=ctx.now,
            )
        )
        return out, group

    out, group = run(ws, setup)
    assert run(ws, tiny_entries.book).bookings == []
    assert _current(read, ws, out) == ("internal_transfer_out", "proposed")


# --- a wallet's transaction ----------------------------------------------------------------


def _dust(ctx, *, units="0.00002", price="150", kind="internal_transfer_in"):
    """A wallet with a real receipt of 3 SOL and a receipt of `units` SOL read as `kind`
    (uncategorized: a stranger's receipt D262 flags as dust)."""
    account = _account(ctx, AccountKind.WALLET, "Staubwallet")
    sol = _coin(ctx, "SOL", "Solana")
    address = _address(ctx, account)
    _group(ctx, account, [(sol, "3", "internal_transfer_in")], status="confirmed", address=address)
    dust = _group(ctx, account, [(sol, units, kind)], at=AT.replace(minute=1), address=address)
    _price(ctx, sol, DAY, price)
    return account, sol, dust


def _by_app(conn, account):
    return answered_groups(conn, account, by_app=True)


def _legs(conn, group_id):
    m = movement_table.c
    return [
        tuple(r)
        for r in conn.execute(
            select(m.kind, m.status, m.quantity)
            .where(m.group_id == group_id, m.superseded_by.is_(None))
            .order_by(m.quantity)
        ).all()
    ]


def test_a_strangers_dust_keeps_its_warning_card(run, read, fresh_workspaces):
    """D597 amended: a receipt D262 flags as address-poisoning dust is never booked by code."""
    ws, _ = fresh_workspaces
    account, _, dust = run(ws, lambda ctx: _dust(ctx, kind="uncategorized"))
    assert run(ws, tiny_entries.book).bookings == []
    [card] = read(ws, list_groups, account)
    assert card.id == dust and "Adress-Spam" in card.text


def test_a_receipt_under_a_cent_is_booked_as_a_bonus(run, read, fresh_workspaces):
    ws, _ = fresh_workspaces
    account, sol, dust = run(ws, _dust)
    booked = run(ws, tiny_entries.book)
    assert [(b.wallet, b.entry_id, b.kind.value) for b in booked.bookings] == [
        (True, dust, "cashback_reward")
    ]
    assert read(ws, list_groups, account) == []
    assert read(ws, answered_groups, account) == []  # a person's answers only (D598 amended)
    [group] = read(ws, _by_app, account)
    assert read(ws, _legs, group.id) == [("cashback_reward", "confirmed", Decimal("0.00002"))]

    def reason(conn):
        e = event_table.c
        return conn.execute(
            select(e.payload["reason"].astext, e.actor_type).where(e.entity_id == group.id)
        ).one()

    assert tuple(read(ws, reason)) == (TINY_ENTRY, "system")  # D596 amended
    kind = read(
        ws,
        lambda conn: conn.execute(
            select(group_table.c.kind).where(group_table.c.id == group.id)
        ).scalar_one(),
    )
    assert kind == "reward"
    tab = read(ws, holdings.crypto_holdings, ON)
    [coin] = [c for c in tab.coins if c.asset_id == sol]
    assert coin.units == Decimal("3.00002")
    [lot] = [lot for lot in coin.lots if lot.units == Decimal("0.00002")]
    assert lot.cost_eur == Decimal("0.00")  # 0.003 € to the cent

    # „Antwort zurücknehmen“: the card again, and code never books it again (D598).
    again = run(ws, undo_group, group.id)
    assert [c.id for c in read(ws, list_groups, account)] == [again]
    assert run(ws, tiny_entries.book).bookings == []
    assert [c.id for c in read(ws, list_groups, account)] == [again]


def test_a_send_under_a_cent_and_its_fee_are_fees(run, read, fresh_workspaces):
    ws, _ = fresh_workspaces

    def setup(ctx):
        account, sol, _ = _dust(ctx, units="5")  # a real receipt, not booked
        send = _group(
            ctx,
            account,
            [(sol, "-0.00001", "internal_transfer_out"), (sol, "-0.000005", "fee")],
            at=AT.replace(minute=2),
        )
        return account, send

    account, send = run(ws, setup)
    booked = run(ws, tiny_entries.book)
    assert [(b.entry_id, b.kind.value, b.incoming) for b in booked.bookings] == [
        (send, "fee", False)
    ]
    [group] = read(ws, _by_app, account)
    assert read(ws, _legs, group.id) == [
        ("fee", "confirmed", Decimal("-0.00001")),
        ("fee", "confirmed", Decimal("-0.000005")),
    ]


def test_legs_going_both_ways_are_asked(run, read, fresh_workspaces):
    ws, _ = fresh_workspaces

    def setup(ctx):
        account, sol, _ = _dust(ctx, units="5")
        usd = _coin(ctx, "USDT", "Tether", contract="UsdtTestMintXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX")
        _price(ctx, usd, DAY, "0.9")
        return _group(
            ctx,
            account,
            [(sol, "-0.00001", "disposal"), (usd, "0.001", "acquisition")],
            kind="swap",
            at=AT.replace(minute=3),
        )

    run(ws, setup)
    assert run(ws, tiny_entries.book).bookings == []


# --- when it runs ------------------------------------------------------------------------


def test_the_hook_after_a_wallet_sync_books_them(run, read, fresh_workspaces, app_engine):
    ws, _ = fresh_workspaces
    account, _, dust = run(ws, _dust)
    relink_after_sync(
        app_engine,
        ws,
        actor=Actor(ActorType.SYSTEM, "test"),
        clock=lambda: datetime(2026, 12, 9, 8, tzinfo=UTC),
    )
    assert read(ws, list_groups, account) == []
    assert read(ws, tiny_entries.plan).bookings == []
    [group] = read(ws, _by_app, account)
    assert group.id != dust  # a new group supersedes the sync's

    def actor(conn):
        e = event_table.c
        return conn.execute(
            select(e.actor_type, e.actor_id).where(
                e.entity_id == group.id, e.type == "movement_group.confirmed"
            )
        ).one()

    assert tuple(read(ws, actor)) == ("system", "test")


BISON_HEADER = (
    "Transaction ID; Transaction type; Currency; Asset; Eur (amount); Asset (amount); "
    "Asset (market price); Fee; Date (UTC - Coordinated Universal Time)\n"
)
BUY = "tx-buy-0001; Buy; Eur; Btc; 250.00; 0.004; 62500.0000000000; 0; 2026-03-02 10:15:31\n"
DEPOSIT = "tx-dep-0002; Deposit; ; Btc; ; 0.0000001; ; 0.0000000000; 2026-03-10 07:00:00\n"


def test_an_exchange_import_books_its_own_entries(
    run, read, blob_store, fresh_workspaces, monkeypatch
):
    from db.db_support import TEST_IBAN_KEY

    from hausbuch.schemas.bank import AccountCreate
    from hausbuch.services.accounts import create_account
    from hausbuch.services.exchange import imports

    ws, _ = fresh_workspaces
    at = datetime(2026, 11, 13, 8, tzinfo=UTC)
    account = run(
        ws,
        create_account,
        AccountCreate(
            label="BISON-Konto",
            bank="BISON",
            kind=AccountKind.EXCHANGE,
            provider="BISON",
            opening_balance=Decimal("0.00"),
            opening_balance_on=date(2026, 1, 1),
        ),
        iban_key=TEST_IBAN_KEY,
        now=at,
    ).id

    def upload(text, n):
        return run(
            ws,
            imports.import_export,
            blob_store,
            account,
            (BISON_HEADER + text).encode(),
            media_type="text/csv",
            original_filename=f"export-{n}.csv",
            now=at.replace(minute=n),
        )

    upload(BUY, 1)
    [buy] = read(ws, imports.exchange_movements, account)
    run(ws, lambda ctx: _price(ctx, buy.asset_id, date(2026, 3, 10), "60000"))
    upload(BUY + DEPOSIT, 2)
    [deposit] = [m for m in read(ws, imports.exchange_movements, account) if m.id != buy.id]
    assert (deposit.kind.value, deposit.status.value) == ("cashback_reward", "confirmed")

    # A failure while booking never fails the upload (a savepoint): the entry stays asked.
    def boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(tiny_entries, "book", boom)
    later = DEPOSIT.replace("tx-dep-0002", "tx-dep-0003").replace("03-10", "03-11")
    upload(BUY + DEPOSIT + later, 3)
    [new] = [
        m for m in read(ws, imports.exchange_movements, account) if m.id not in (buy.id, deposit.id)
    ]
    assert new.status.value == "proposed"


# --- After review (D594–D598 amended) --------------------------------------------------------


def test_a_persons_answer_between_plan_and_booking_stands(
    run, read, fresh_workspaces, app_engine, monkeypatch
):
    """D596 amended: a person's answer committed after the plan was read is never replaced."""
    from hausbuch.db.session import workspace_transaction
    from hausbuch.services.context import new_command
    from hausbuch.services.exchange import imports

    ws, _ = fresh_workspaces
    _, _, out = run(ws, lambda ctx: _exchange(ctx, "-0.0000001", "internal_transfer_out"))
    real_plan = tiny_entries._plan

    def plan_then_person_answers(conn, ids):
        found = real_plan(conn, ids)
        with workspace_transaction(app_engine, ws) as other:
            person = Actor(ActorType.USER, "user:person")
            imports.confirm_movement(new_command(other, ws, person), out)
        return found

    monkeypatch.setattr(tiny_entries, "_plan", plan_then_person_answers)
    assert run(ws, tiny_entries.book).bookings == []  # skipped, out of the counts
    assert _current(read, ws, out) == ("internal_transfer_out", "confirmed")


def test_taken_back_stays_taken_back_across_the_chain(run, read, fresh_workspaces):
    """D598 amended: undo, then spam and „Kein Spam“ re-propose it: never booked again."""
    from hausbuch.services.wallet_groups import demote_token, promote_token

    ws, _ = fresh_workspaces

    def setup(ctx):
        account = _account(ctx, AccountKind.WALLET, "Tokenwallet")
        usdc = _coin(
            ctx, "USDC", "USD Coin", contract="UsdcTestMintXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX"
        )
        _group(
            ctx, account, [(usdc, "0.002", "internal_transfer_in")], address=_address(ctx, account)
        )
        _price(ctx, usdc, DAY, "0.9")
        return account, usdc

    account, usdc = run(ws, setup)
    assert len(run(ws, tiny_entries.book).bookings) == 1
    [group] = read(ws, _by_app, account)
    run(ws, undo_group, group.id)
    assert run(ws, tiny_entries.book).bookings == []
    run(ws, demote_token, usdc)
    run(ws, promote_token, usdc)
    assert read(ws, list_groups, account) != []  # a card again
    assert run(ws, tiny_entries.book).bookings == []


def test_code_bookings_never_crowd_a_persons_answers(run, read, fresh_workspaces):
    """D598 amended: the answered list holds a person's answers; code's have their own."""
    from hausbuch.services.wallet_groups import confirm_group

    ws, _ = fresh_workspaces
    account, sol, mine = run(ws, lambda ctx: _dust(ctx, units="5"))
    mine_booked = run(ws, confirm_group, mine)

    def more(ctx):
        address = _address(ctx, account)
        for n in range(3):
            _group(
                ctx,
                account,
                [(sol, "0.00002", "internal_transfer_in")],
                at=AT.replace(hour=3, minute=n),
                address=address,
            )

    run(ws, more)
    assert len(run(ws, tiny_entries.book).bookings) == 3
    assert [g.id for g in read(ws, answered_groups, account)] == [mine_booked]
    assert len(read(ws, _by_app, account)) == 3
