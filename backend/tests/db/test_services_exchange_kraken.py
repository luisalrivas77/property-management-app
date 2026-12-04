"""Phase 6, Kraken as the third exchange (docs/phases/phase-6.md D178 amended (5)) under
hausbuch_app and RLS: a Kraken account and its ledgers export imported, deduplicated, grouped,
reconciled, its EUR deposit linked to the bank leg and its coin withdrawals left for the
wallets. The texts are kraken_csv.yaml's invented ones; the pure half is
tests/test_phase6_kraken.py."""

from datetime import date, timedelta
from decimal import Decimal

import fixture_models_phase6 as fixtures
import pytest
from db.db_support import TEST_IBAN_KEY, _admin
from db.matching_support import World
from db.test_phase7_migration import _address, _wallet
from db.test_services_exchange_import import T0, _cards, _exchange, _upload, _zip
from db.test_services_private_matching import Private
from db.test_services_transfers import _book
from sqlalchemy import select

from hausbuch.db.tables import asset_movement as movement_table
from hausbuch.db.tables import movement_group as group_table
from hausbuch.db.tables import transfer_link as link_table
from hausbuch.rules.errors import EXCHANGE_ACCOUNT_MISMATCH, RuleError
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.api import InboxItemKind
from hausbuch.schemas.bank import AccountCreate
from hausbuch.schemas.enums import AccountKind
from hausbuch.schemas.household import (
    DeclareHoldingsBody,
    MovementImportFormat,
    MovementKind,
    OpenTransferCode,
    TransferLinkKind,
)
from hausbuch.services import transfers
from hausbuch.services.accounts import create_account
from hausbuch.services.exchange import imports

pytestmark = pytest.mark.db

KRAKEN = fixtures.load("kraken_csv")


def _case(case_id: str):
    return next(c for c in KRAKEN.cases if c.id == case_id)


def _current(read, ws, account_id):
    m = movement_table.c
    return read(
        ws,
        lambda conn: conn.execute(
            select(movement_table)
            .where(m.account_id == account_id, m.superseded_by.is_(None))
            .order_by(m.occurred_at, m.created_at)
        ).all(),
    )


def test_a_kraken_account_imports_its_ledgers(run, read, blob_store, fresh_workspaces):
    ws, _ = fresh_workspaces
    account = _exchange(run, ws, provider="Kraken")
    assert account.provider == "Kraken"
    case = _case("coin_withdrawals_to_own_wallets")
    data = _zip(case.ledgers)
    imported = _upload(run, blob_store, ws, account.id, data).movement_import
    assert imported.format is MovementImportFormat.KRAKEN_CSV
    assert (imported.rows_total, imported.rows_new, imported.rows_skipped) == (6, 6, 0)
    rows = _current(read, ws, account.id)
    # Rows of one time are stored in one statement, so compared as a set per row.
    assert sorted((r.occurred_at, r.kind, r.status, r.quantity, r.external_ref) for r in rows) == (
        sorted(
            (m.occurred_at, m.kind.value, m.status.value, m.quantity, m.external_ref)
            for m in case.expect.movements
        )
    )
    # Each trade is one movement group by its refid (D178 amended (3)); a withdrawal none.
    groups = {}
    for r in rows:
        if r.group_id is not None:
            groups.setdefault(r.group_id, []).append(r.external_ref)
    assert sorted(set(refs) == {refs[0]} and len(refs) for refs in groups.values()) == [2, 2]
    assert all(
        r.group_id is None for r in rows if r.kind == MovementKind.INTERNAL_TRANSFER_OUT.value
    )
    assert read(ws, lambda c: c.execute(select(group_table.c.kind)).scalars().all()) == [
        "swap",
        "swap",
    ]
    # The two coin withdrawals wait for one answer (D178 (4)); there is no history to-do.
    [card] = _cards(read, ws, InboxItemKind.EXCHANGE_WITHDRAWALS)
    assert card.reasoning.startswith("2 Auszahlungen von Coins")
    assert run(ws, imports.confirm_withdrawals, imported.id).confirmed == 2

    # The same file again writes nothing; a longer export only its new rows.
    again = _upload(run, blob_store, ws, account.id, data, n=1).movement_import
    assert again.id == imported.id
    longer = case.ledgers + (
        '"LOOOOO-OOOOO-OOOOO7","FOOOOOO-OOOOOOOOOOOOOOOOOOOOOO3","2026-03-16 09:00:00",'
        '"deposit","","currency","fiat","EUR","spot / main","50.0000","0.0000","889.3600",'
        '"","","",""\n'
    )
    more = _upload(run, blob_store, ws, account.id, _zip(longer), n=2).movement_import
    assert (more.rows_total, more.rows_new, more.rows_skipped) == (7, 1, 6)


def test_another_exchanges_file_is_refused_on_a_kraken_account(run, blob_store, fresh_workspaces):
    ws, _ = fresh_workspaces
    account = _exchange(run, ws, provider="BISON")
    with pytest.raises(RuleError) as caught:
        _upload(run, blob_store, ws, account.id, _case("eur_deposit").ledgers.encode())
    assert caught.value.code == EXCHANGE_ACCOUNT_MISMATCH


@pytest.mark.parametrize("case", [c for c in KRAKEN.cases if c.typed], ids=lambda c: c.id)
def test_typed_balances_reconcile_within_the_eur_rounding(
    case, run, read, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    account = _exchange(run, ws, provider="Kraken")
    imported = _upload(run, blob_store, ws, account.id, _zip(case.ledgers)).movement_import
    ids = {p.symbol: p.asset_id for p in read(ws, imports.exchange_overview, account.id).positions}
    checked = run(
        ws,
        imports.declare_holdings,
        imported.id,
        DeclareHoldingsBody(
            balances=[{"asset_id": ids[a], "units": u} for a, u in case.typed.items()]
        ),
        now=T0 + timedelta(minutes=5),
    )
    assert checked.status is case.expect.status
    by_symbol = {b.symbol: b for b in checked.balances}
    assert [
        (a.asset, by_symbol[a.asset].reconciled, by_symbol[a.asset].difference_units)
        for a in case.expect.assets
    ] == [(a.asset, a.reconciled, a.difference_units) for a in case.expect.assets]


def test_an_eur_deposit_is_linked_to_its_bank_leg(app_engine, fresh_workspaces, blob_store):
    """D162: the private account's transfer out and Kraken's EUR deposit the next day are one
    transfer (kind exchange_eur), linked by the import."""
    world = World(app_engine, fresh_workspaces[0], now=T0)
    out = Private(world).line(date(2026, 3, 10), "-750.00", purpose="Kraken Einzahlung")
    _book(world, out, "-750.00", C.INTERNAL_TRANSFER_OUT)
    account = world.cmd(
        create_account,
        AccountCreate(
            label="Kraken",
            bank="Kraken",
            kind=AccountKind.EXCHANGE,
            provider="Kraken",
            opening_balance=Decimal("0.00"),
            opening_balance_on=date(2026, 1, 1),
        ),
        iban_key=TEST_IBAN_KEY,
    )
    world.cmd(
        imports.import_export,
        blob_store,
        account.id,
        _case("eur_deposit").ledgers.encode(),
        media_type="text/csv",
    )
    [link] = world.query(lambda c: c.execute(select(link_table)).all())
    deposit = world.query(
        lambda c: c.execute(
            select(movement_table.c.id).where(
                movement_table.c.kind == MovementKind.INTERNAL_TRANSFER_IN.value
            )
        ).scalar_one()
    )
    assert (link.out_transaction_id, link.in_movement_id) == (out, deposit)
    assert link.kind == TransferLinkKind.EXCHANGE_EUR.value


def test_a_hype_withdrawal_waits_as_an_open_leg_once_a_wallet_exists(
    dbname, run, read, blob_store, fresh_workspaces
):
    """D178 amended (5) (3): the ledgers name no network, so a coin withdrawal is matched by
    asset, units and 48 hours. With only an Ethereum address, no wallet deposit can come for
    HYPE (its chain is HyperEVM, balance-only since phase 7 D180/D181 amended (e)): once a
    wallet address exists and its 48 hours are past, the withdrawal is an open leg on the card
    transfer.unmatched_leg, with no candidate."""
    ws, _ = fresh_workspaces
    account = _exchange(run, ws, provider="Kraken")
    case = _case("coin_withdrawals_to_own_wallets")
    imported = _upload(run, blob_store, ws, account.id, _zip(case.ledgers)).movement_import
    run(ws, imports.confirm_withdrawals, imported.id)
    later = date(2026, 3, 20)
    assert read(ws, transfers.open_transfers, later) == []  # no wallet: nowhere it could be
    with _admin(dbname) as conn:
        _address(conn, ws, _wallet(conn, ws, label="Tangem"))  # an Ethereum address
    cards = read(ws, transfers.open_transfers, later)
    by_symbol = {}
    for card in cards:
        symbol = read(
            ws,
            lambda c, i=card.leg.id: c.execute(
                select(movement_table.c.external_ref).where(movement_table.c.id == i)
            ).scalar_one(),
        )
        by_symbol[symbol] = card
    hype = next(m for m in case.expect.movements if m.asset == "HYPE" and m.quantity < 0)
    card = by_symbol[hype.external_ref]
    assert (card.code, card.candidates) == (OpenTransferCode.UNMATCHED_LEG, [])
    assert card.leg.quantity == Decimal("-2.5")
    # Inside its 48 hours: no card yet.
    assert read(ws, transfers.open_transfers, date(2026, 3, 15)) == []
