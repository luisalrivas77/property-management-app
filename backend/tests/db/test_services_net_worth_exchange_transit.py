"""Money in transit to an own exchange (phase 6 D708, 15 Dec 2026; amends D292 (3)).

A booked transfer from the current account to an exchange whose exports reach only up to
before the payment counts as „Unterwegs zu „<Exchange>““ on the exchange, in its class, until
an export reaching the day is in (or a confirmed movement of the exchange on or after the
day), or until the debit is linked to the exchange's deposit. The Anlagen overview, the
Krypto tab and the portfolio's money in read the same line. Invented IBANs and amounts only."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from db.db_support import TEST_IBAN_KEY
from db.test_services_net_worth import NOW, ON, _account, _document, _import, _snapshot_rows
from db.test_services_net_worth_transit import CURRENT_IBAN, _book, _line
from sqlalchemy import insert, update

from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import asset as asset_table
from hausbuch.db.tables import asset_movement as movement_table
from hausbuch.db.tables import movement_import as movement_import_table
from hausbuch.db.tables import transfer_link as link_table
from hausbuch.schemas.allocation import (
    AllocationCategory,
    AllocationDraft,
    AllocationMethod,
    AllocationSet,
)
from hausbuch.schemas.enums import AccountKind
from hausbuch.schemas.household import NetWorthClass, TransferLinkKind, TransferMatchedBy
from hausbuch.schemas.net_worth import AccountTab, NetWorthLineKind, SnapshotOutcome
from hausbuch.schemas.portfolio import PortfolioFlowKind
from hausbuch.services import (
    allocations,
    health,
    holdings,
    net_worth,
    portfolio_performance,
    transfers,
)
from hausbuch.services.iban import protect_iban
from hausbuch.services.prices import overview

pytestmark = pytest.mark.db

C = AllocationCategory
EXCHANGE_IBAN = "DE89370400440532013000"  # the exchange's learned deposit IBAN
PAID_ON = date(2026, 10, 29)


def _exchange(run, ws, label="Börse K", iban=EXCHANGE_IBAN):
    exchange = _account(run, ws, label, AccountKind.EXCHANGE)
    learned = protect_iban(iban, TEST_IBAN_KEY)

    def learn(ctx):
        ctx.conn.execute(
            update(account_table)
            .where(account_table.c.id == exchange)
            .values(iban_masked=learned.masked, iban_hmac=learned.hmac)
        )

    run(ws, learn, now=NOW)
    return exchange


def _euro(ctx):
    return ctx.conn.execute(
        insert(asset_table)
        .values(
            workspace_id=ctx.workspace_id,
            kind="cash",
            symbol="EUR",
            name="Euro",
            currency="EUR",
            created_at=ctx.now,
            updated_at=ctx.now,
        )
        .returning(asset_table.c.id)
    ).scalar_one()


def _deposit(ctx, exchange, euro, at, amount, status="confirmed"):
    return ctx.conn.execute(
        insert(movement_table)
        .values(
            workspace_id=ctx.workspace_id,
            account_id=exchange,
            asset_id=euro,
            kind="internal_transfer_in",
            quantity=Decimal(amount),
            eur_amount=Decimal(amount),
            occurred_at=at,
            source="user",
            status=status,
            created_at=ctx.now,
        )
        .returning(movement_table.c.id)
    ).scalar_one()


def _export(ctx, exchange, last_at, status="reconciled"):
    ctx.conn.execute(
        insert(movement_import_table).values(
            workspace_id=ctx.workspace_id,
            account_id=exchange,
            document_id=_document(ctx),
            format="kraken_csv",
            first_at=datetime(2026, 7, 1, 9, 0, tzinfo=UTC),
            last_at=last_at,
            status=status,
            error_code="exchange.unreconciled" if status == "unreconciled" else None,
            created_at=ctx.now,
            updated_at=ctx.now,
        )
    )


def _world(run, ws, *, fee=False):
    """A current account of 1,000 € (30 Jun), reconciled to 31 Oct, that sent 500 € to the
    exchange on 29 Oct; the exchange holds 200 € from a deposit of 2 Oct and its reconciled
    export reaches 20 Oct. With `fee`, the bank took 2.50 € of the debit as a fee (D162
    amended's deposit split): 497.50 € went to the exchange."""
    current = _account(
        run, ws, "Girokonto", AccountKind.BANK_CURRENT, iban=CURRENT_IBAN, opening="1000.00"
    )
    exchange = _exchange(run, ws)

    def stored(ctx):
        statement = _import(ctx, current, date(2026, 7, 1), ON)
        debit = _line(ctx, current, statement, PAID_ON, "-500.00", iban=EXCHANGE_IBAN)
        euro = _euro(ctx)
        _deposit(ctx, exchange, euro, datetime(2026, 10, 2, 9, 0, tzinfo=UTC), "200.00")
        _export(ctx, exchange, datetime(2026, 10, 20, 18, 0, tzinfo=UTC))
        return debit, euro

    debit, euro = run(ws, stored, now=NOW)
    if fee:
        run(
            ws,
            allocations.record_set,
            AllocationSet(
                transaction_id=debit,
                allocations=[
                    AllocationDraft(amount=Decimal("-497.50"), category=C.INTERNAL_TRANSFER_OUT),
                    AllocationDraft(amount=Decimal("-2.50"), category=C.BANK_FEES),
                ],
                method=AllocationMethod.USER,
                confidence=Decimal("1.000"),
            ),
            confirm=True,
            auto=False,
            now=NOW,
        )
    else:
        _book(run, ws, debit, "-500.00", C.INTERNAL_TRANSFER_OUT)
    return current, exchange, debit, euro


def _moving(figure):
    return [line for line in figure.lines if line.in_transit]


def test_money_sent_to_an_exchange_whose_export_lags_counts_once(run, read, fresh_workspaces):
    ws, _ = fresh_workspaces
    current, exchange, debit, euro = _world(run, ws)

    seen = read(ws, net_worth.net_worth, ON)
    [moving] = _moving(seen)
    assert (moving.account_id, moving.value_eur, moving.as_of) == (
        exchange,
        Decimal("500.00"),
        None,
    )
    assert moving.kind is NetWorthLineKind.ACCOUNT
    assert moving.asset_id == euro  # the EUR asset its euros will sit in
    assert moving.account_kind is AccountKind.EXCHANGE
    assert moving.net_worth_class is NetWorthClass.CRYPTO  # the exchange's, as its positions
    assert moving.label == "Unterwegs zu „Börse K“"
    assert "29.10.2026" in moving.note and "Girokonto" in moving.note
    assert "Export dieser Börse" in moving.note
    assert seen.total == Decimal("1200.00")  # 500 on the bank, 200 + 500 on the exchange
    assert seen.by_account_tab == {
        AccountTab.BANK: Decimal("500.00"),
        AccountTab.EXCHANGE: Decimal("700.00"),
    }
    # Before the payment day nothing is in transit.
    assert _moving(read(ws, net_worth.net_worth, date(2026, 10, 28))) == []

    # Anlagen: the overview's exchange shows its euros and the money on its way, their
    # total equal to the net worth's lines of the exchange; the Krypto tab's cash agrees.
    exchange_lines = sum(
        (line.value_eur for line in seen.lines if line.account_id == exchange), Decimal(0)
    )
    over = read(ws, overview.assets_overview, ON)
    [row] = [a for a in over.accounts if a.account_id == exchange]
    assert [(line.in_transit, line.value_eur) for line in row.cash] == [(True, Decimal("500.00"))]
    assert row.value_eur == Decimal("200.00")
    assert row.total_eur == exchange_lines == Decimal("700.00")
    assert over.total_eur == sum(over.by_kind.values(), Decimal(0))
    crypto = read(ws, holdings.crypto_holdings, ON)
    assert crypto.cash_eur == Decimal("700.00")
    # The money on its way is paid in on the exchange's portfolio, never a gain.
    performance = read(ws, portfolio_performance.assets_performance, ON)
    [portfolio] = [p for p in performance.portfolios if p.account_id == exchange]
    transit = [f for f in portfolio.flows if f.kind is PortfolioFlowKind.IN_TRANSIT]
    assert [(f.on, f.amount_eur, f.transaction_id) for f in transit] == [
        (PAID_ON, Decimal("500.00"), debit)
    ]
    assert portfolio.figures.value_eur == Decimal("700.00")

    # The reserve never counts an exchange, money in transit to it included.
    reserve = read(ws, lambda conn: health._reserve_balances(conn, seen))
    assert {r.account_id for r in reserve} == {current}

    # The stored month-end folds the money into the exchange's EUR position (Luis, 15 Dec
    # 2026), the row its euros sit in once the export is in; the stored total is the live one.
    merged = net_worth.merge_transit(seen.lines)
    assert not any(line.in_transit for line in merged)
    assert [
        (line.kind, line.asset_id, line.units, line.value_eur)
        for line in merged
        if line.account_id == exchange
    ] == [(NetWorthLineKind.POSITION, euro, Decimal("700"), Decimal("700.00"))]
    first = run(ws, net_worth.capture_month_end, ON, now=NOW)
    assert first.outcome is SnapshotOutcome.WRITTEN
    rows = {(r.account_id, r.asset_id): r.value_eur for r in _snapshot_rows(read, ws)}
    assert rows[(exchange, euro)] == Decimal("700.00")
    assert (exchange, None) not in rows
    assert read(ws, net_worth.latest_month_end).total == Decimal("1200.00")


def test_an_export_reaching_the_day_drops_the_line(run, read, fresh_workspaces):
    """The next export holds the deposit (30 Oct) and reaches past the payment day: the
    exchange's own euros count the money, the line drops, the total stays."""
    ws, _ = fresh_workspaces
    _, exchange, _, euro = _world(run, ws)
    assert len(_moving(read(ws, net_worth.net_worth, ON))) == 1

    def export(ctx):
        _deposit(ctx, exchange, euro, datetime(2026, 10, 30, 10, 0, tzinfo=UTC), "500.00")
        _export(ctx, exchange, datetime(2026, 10, 30, 10, 0, tzinfo=UTC))

    run(ws, export, now=NOW)
    seen = read(ws, net_worth.net_worth, ON)
    assert _moving(seen) == []
    assert seen.total == Decimal("1200.00")


def test_an_export_reaching_the_day_without_the_deposit_drops_it_too(run, read, fresh_workspaces):
    """D708: the history end is the day the export reaches, whatever it holds; an export
    reaching past the payment day without the deposit says it has not arrived."""
    ws, _ = fresh_workspaces
    _, exchange, _, _ = _world(run, ws)

    run(ws, lambda ctx: _export(ctx, exchange, datetime(2026, 10, 29, 20, 0, tzinfo=UTC)))
    assert _moving(read(ws, net_worth.net_worth, ON)) == []


def test_a_deposit_of_an_unchecked_export_is_not_counted_twice(run, read, fresh_workspaces):
    """A newer export whose balances are not reconciled yet already put the deposit on the
    exchange (a confirmed movement, which the positions count): the exchange's latest
    confirmed movement reaches the day, so the money is not counted a second time in transit,
    linked or not."""
    ws, _ = fresh_workspaces
    _, exchange, _, euro = _world(run, ws)

    def export(ctx):
        _deposit(ctx, exchange, euro, datetime(2026, 10, 29, 23, 30, tzinfo=UTC), "500.00")
        _export(ctx, exchange, datetime(2026, 10, 29, 23, 30, tzinfo=UTC), status="unreconciled")

    run(ws, export, now=NOW)
    seen = read(ws, net_worth.net_worth, ON)
    assert _moving(seen) == []
    assert seen.total == Decimal("1200.00")


def test_a_proposed_deposit_linked_by_relink_counts_once_confirmed(run, read, fresh_workspaces):
    """The real flow after an export (transfers.relink): the matcher links the debit to the
    deposit while the deposit still waits for a person (proposed). The linked debit is no
    longer in transit and a proposed movement counts nowhere, so until the deposit is
    confirmed the money is in neither place (as on main, where it was never counted); once
    confirmed it counts once, on the exchange. Pinned as built, D708 review 15 Dec 2026."""
    ws, _ = fresh_workspaces
    _, exchange, debit, euro = _world(run, ws)

    def export(ctx):
        deposit = _deposit(
            ctx, exchange, euro, datetime(2026, 10, 30, 9, 0, tzinfo=UTC), "500.00", "proposed"
        )
        _export(ctx, exchange, datetime(2026, 10, 30, 9, 0, tzinfo=UTC), status="imported")
        return deposit

    deposit = run(ws, export, now=NOW)
    assert [line.value_eur for line in _moving(read(ws, net_worth.net_worth, ON))] == [
        Decimal("500.00")
    ]  # before the relink the debit is in transit
    assert run(ws, transfers.relink, exchange, now=NOW) == 1
    assert [
        (link.out_transaction_id, link.in_movement_id)
        for link in read(ws, transfers._current_links)
    ] == [(debit, deposit)]
    seen = read(ws, net_worth.net_worth, ON)
    assert _moving(seen) == []
    assert seen.total == Decimal("700.00")  # the 500 € wait for the deposit's confirmation

    def confirm(ctx):
        ctx.conn.execute(
            update(movement_table).where(movement_table.c.id == deposit).values(status="confirmed")
        )

    run(ws, confirm, now=NOW)
    seen = read(ws, net_worth.net_worth, ON)
    assert _moving(seen) == []
    assert seen.total == Decimal("1200.00")


def test_a_debit_linked_to_the_exchanges_deposit_is_never_in_transit(run, read, fresh_workspaces):
    """The debit linked to the exchange's deposit (an exchange_eur link, its in leg a
    movement): the deposit counts on the exchange, the debit is not in transit."""
    ws, _ = fresh_workspaces
    _, exchange, debit, euro = _world(run, ws)

    def linked(ctx):
        # the deposit booked by the exchange a day before the bank's booking day (D162)
        deposit = _deposit(ctx, exchange, euro, datetime(2026, 10, 28, 9, 0, tzinfo=UTC), "500")
        ctx.conn.execute(
            insert(link_table).values(
                workspace_id=ctx.workspace_id,
                kind=TransferLinkKind.EXCHANGE_EUR.value,
                out_transaction_id=debit,
                in_movement_id=deposit,
                matched_by=TransferMatchedBy.USER.value,
                created_at=ctx.now,
            )
        )

    run(ws, linked, now=NOW)
    seen = read(ws, net_worth.net_worth, ON)
    assert _moving(seen) == []
    assert seen.total == Decimal("1200.00")


def test_two_exchanges_sharing_an_iban_name_no_receiver(run, read, fresh_workspaces):
    """The deposit IBAN is one exchange's own and the other's extra IBAN (§7.47 2): the
    debit may have gone to either, so no line, as for two cards sharing a payment IBAN."""
    from hausbuch.db.tables import account_extra_iban as extra_table

    ws, _ = fresh_workspaces
    _world(run, ws)
    other = _account(run, ws, "Börse L", AccountKind.EXCHANGE)

    def shared(ctx):
        protected = protect_iban(EXCHANGE_IBAN, TEST_IBAN_KEY)
        ctx.conn.execute(
            insert(extra_table).values(
                workspace_id=ctx.workspace_id,
                account_id=other,
                iban_hmac=protected.hmac,
                iban_masked=protected.masked,
                created_at=ctx.now,
            )
        )
        _export(ctx, other, datetime(2026, 10, 20, 18, 0, tzinfo=UTC))

    run(ws, shared, now=NOW)
    seen = read(ws, net_worth.net_worth, ON)
    assert _moving(seen) == []
    assert seen.total == Decimal("700.00")  # as before D708: the money counts nowhere


def test_an_exchange_without_any_history_receives_nothing(run, read, fresh_workspaces):
    """An exchange with no export and no confirmed movement: nothing says the money reached
    an account the app follows (as for a depot without statements)."""
    ws, _ = fresh_workspaces
    current = _account(
        run, ws, "Girokonto", AccountKind.BANK_CURRENT, iban=CURRENT_IBAN, opening="1000.00"
    )
    _exchange(run, ws)

    def stored(ctx):
        statement = _import(ctx, current, date(2026, 7, 1), ON)
        return _line(ctx, current, statement, PAID_ON, "-500.00", iban=EXCHANGE_IBAN)

    debit = run(ws, stored, now=NOW)
    _book(run, ws, debit, "-500.00", C.INTERNAL_TRANSFER_OUT)
    seen = read(ws, net_worth.net_worth, ON)
    assert _moving(seen) == [] and seen.total == Decimal("500.00")


def test_a_deposit_split_with_a_bank_fee_counts_what_reached_the_exchange(
    run, read, fresh_workspaces
):
    ws, _ = fresh_workspaces
    _, exchange, _, _ = _world(run, ws, fee=True)
    seen = read(ws, net_worth.net_worth, ON)
    [moving] = _moving(seen)
    assert (moving.account_id, moving.value_eur) == (exchange, Decimal("497.50"))
    assert seen.total == Decimal("1197.50")  # the fee is gone, the rest on its way


def test_the_learned_iban_as_an_extra_iban_names_the_exchange(run, read, fresh_workspaces):
    """The exchange's deposit IBAN kept as an extra IBAN (§7.47 2) names it too."""
    from hausbuch.db.tables import account_extra_iban as extra_table

    ws, _ = fresh_workspaces
    _, exchange, _, _ = _world(run, ws)

    def extra(ctx):
        ctx.conn.execute(
            update(account_table)
            .where(account_table.c.id == exchange)
            .values(iban_masked=None, iban_hmac=None)
        )
        protected = protect_iban(EXCHANGE_IBAN, TEST_IBAN_KEY)
        ctx.conn.execute(
            insert(extra_table).values(
                workspace_id=ctx.workspace_id,
                account_id=exchange,
                iban_hmac=protected.hmac,
                iban_masked=protected.masked,
                created_at=ctx.now,
            )
        )

    run(ws, extra, now=NOW)
    [moving] = _moving(read(ws, net_worth.net_worth, ON))
    assert moving.account_id == exchange


def _stays_after_the_export(run, read, ws, exchange, euro):
    """Capture while in transit, import the export bringing the deposit, capture again."""
    first = run(ws, net_worth.capture_month_end, ON, now=NOW)
    assert first.outcome is SnapshotOutcome.WRITTEN
    before = sorted(map(tuple, _snapshot_rows(read, ws)), key=str)

    def export(ctx):
        _deposit(ctx, exchange, euro, datetime(2026, 10, 30, 10, 0, tzinfo=UTC), "500.00")
        _export(ctx, exchange, datetime(2026, 10, 30, 10, 0, tzinfo=UTC))

    run(ws, export, now=NOW)
    stored = read(ws, net_worth.latest_month_end)
    seen = read(ws, net_worth.net_worth, ON)
    assert _moving(seen) == []
    assert stored.total == seen.total
    checks = health._input_checks("2026-10", stored, seen)
    assert checks and all(c.agrees for c in checks)
    again = run(ws, net_worth.capture_month_end, ON, now=NOW.replace(hour=9))
    assert again.outcome is SnapshotOutcome.UNCHANGED
    assert again.run == first.run
    assert sorted(map(tuple, _snapshot_rows(read, ws)), key=str) == before
    return stored


def test_a_month_end_stored_in_transit_stays_once_the_export_is_in(run, read, fresh_workspaces):
    """D708 (Luis, 15 Dec 2026: fold it): a month-end captured while the money is in transit
    stores it in the exchange's EUR position row; the export that brings the deposit leaves
    that row as it was, so a new capture stores nothing new and health-check agrees."""
    ws, _ = fresh_workspaces
    _, exchange, _, euro = _world(run, ws)
    stored = _stays_after_the_export(run, read, ws, exchange, euro)
    assert stored.total == Decimal("1200.00")


def test_a_month_end_stored_in_transit_drops_it_when_credited_after_the_day(
    run, read, fresh_workspaces
):
    """D708 as D292 (3) for a depot (the inherited limit, accepted 15 Dec 2026): sent on
    29 Oct, captured on 31 Oct in transit, credited by the exchange on 2 Nov. The export and
    the relink that follows it (the matcher links the debit to the deposit) end the transit,
    and the deposit is after the month-end day, so a recomputed 31 Oct no longer holds the
    money: health-check names the difference and the next capture stores a second run."""
    ws, _ = fresh_workspaces
    _, exchange, debit, euro = _world(run, ws)
    first = run(ws, net_worth.capture_month_end, ON, now=NOW)
    assert first.outcome is SnapshotOutcome.WRITTEN
    stored = read(ws, net_worth.latest_month_end)
    assert stored.total == Decimal("1200.00")
    later = datetime(2026, 11, 5, 9, 0, tzinfo=UTC)

    def export(ctx):
        deposit = _deposit(ctx, exchange, euro, datetime(2026, 11, 2, 10, 0, tzinfo=UTC), "500")
        _export(ctx, exchange, datetime(2026, 11, 2, 10, 0, tzinfo=UTC))
        return deposit

    deposit = run(ws, export, now=later)
    assert run(ws, transfers.relink, exchange, now=later) == 1
    assert [
        (link.out_transaction_id, link.in_movement_id)
        for link in read(ws, transfers._current_links)
    ] == [(debit, deposit)]
    seen = read(ws, net_worth.net_worth, ON)
    assert _moving(seen) == []
    assert seen.total == Decimal("700.00")  # the money is on the exchange only from 2 Nov
    checks = health._input_checks("2026-10", stored, seen)
    assert [c.agrees for c in checks if c.account_id == exchange] == [False]
    again = run(ws, net_worth.capture_month_end, ON, now=later)
    assert again.outcome is SnapshotOutcome.RECAPTURED
    assert read(ws, net_worth.latest_month_end).total == Decimal("700.00")


def test_a_month_end_creates_the_eur_position_an_exchange_lacks(run, read, fresh_workspaces):
    """An exchange holding no euros on the month-end (its export has no EUR row yet, the EUR
    asset exists): the money in transit becomes its EUR position row, 500 units at 500 €."""
    ws, _ = fresh_workspaces
    current = _account(
        run, ws, "Girokonto", AccountKind.BANK_CURRENT, iban=CURRENT_IBAN, opening="1000.00"
    )
    exchange = _exchange(run, ws)

    def stored(ctx):
        statement = _import(ctx, current, date(2026, 7, 1), ON)
        debit = _line(ctx, current, statement, PAID_ON, "-500.00", iban=EXCHANGE_IBAN)
        euro = _euro(ctx)
        _export(ctx, exchange, datetime(2026, 10, 20, 18, 0, tzinfo=UTC))
        return debit, euro

    debit, euro = run(ws, stored, now=NOW)
    _book(run, ws, debit, "-500.00", C.INTERNAL_TRANSFER_OUT)
    seen = read(ws, net_worth.net_worth, ON)
    assert [line.value_eur for line in _moving(seen)] == [Decimal("500.00")]
    assert [
        (line.kind, line.asset_id, line.units, line.value_eur)
        for line in net_worth.merge_transit(seen.lines)
        if line.account_id == exchange
    ] == [(NetWorthLineKind.POSITION, euro, Decimal("500.00"), Decimal("500.00"))]
    stored_figure = _stays_after_the_export(run, read, ws, exchange, euro)
    assert stored_figure.total == Decimal("1000.00")
    [row] = [line for line in stored_figure.lines if line.account_id == exchange]
    assert (row.kind, row.asset_id, row.value_eur) == (
        NetWorthLineKind.POSITION,
        euro,
        Decimal("500.00"),
    )
