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
from hausbuch.db.tables import event as event_table
from hausbuch.db.tables import holding_statement as holding_table
from hausbuch.db.tables import movement_group as group_table
from hausbuch.db.tables import transfer_link as link_table
from hausbuch.rules.errors import EXCHANGE_ACCOUNT_MISMATCH, RuleError
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.api import InboxItemKind
from hausbuch.schemas.bank import AccountCreate
from hausbuch.schemas.enums import AccountKind, ImportStatus
from hausbuch.schemas.events import EventType
from hausbuch.schemas.household import (
    DeclareHoldingsBody,
    HoldingSource,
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


KRAKEN_HEADER = (
    '"txid","refid","time","type","subtype","aclass","subclass","asset","wallet","amount",'
    '"fee","balance","amountusd","feeusd","balanceusd","feecurrency"\n'
)


def _holding_rows(read, ws, import_id):
    h = holding_table.c
    return read(
        ws,
        lambda c: c.execute(
            select(holding_table).where(h.import_id == import_id).order_by(h.created_at, h.id)
        ).all(),
    )


def test_full_kraken_export_auto_reconciles_within_eur_rounding(
    run, read, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    account = _exchange(run, ws, provider="Kraken")
    case = _case("typed_balance_matches")
    uploaded = _upload(run, blob_store, ws, account.id, _zip(case.ledgers)).movement_import
    assert uploaded.status is ImportStatus.RECONCILED
    assert uploaded.error_code is None
    assert _cards(read, ws, InboxItemKind.EXCHANGE_PENDING_BALANCE) == []

    rows = _holding_rows(read, ws, uploaded.id)
    assert len(rows) == 2
    assert all(
        r.source == HoldingSource.EXPORT.value and r.document_id is None and r.reconciled is True
        for r in rows
    )
    overview = read(ws, imports.exchange_overview, account.id)
    assert overview.reconciled is True
    by_sym = {p.symbol: p for p in overview.positions}
    assert by_sym["EUR"].typed_units == Decimal("49.3936")
    assert by_sym["EUR"].difference_units == Decimal("0.0036")
    assert by_sym["ETH"].typed_units == Decimal("0.06")
    assert by_sym["ETH"].difference_units == Decimal("0")

    events = read(
        ws,
        lambda c: (
            c.execute(
                select(event_table.c.type).where(
                    event_table.c.entity_id == account.id,
                    event_table.c.type == EventType.ACCOUNT_MOVEMENTS_RECONCILED.value,
                )
            )
            .scalars()
            .all()
        ),
    )
    assert events == [EventType.ACCOUNT_MOVEMENTS_RECONCILED.value]


def test_partial_kraken_export_stays_imported(run, read, blob_store, fresh_workspaces):
    ws, _ = fresh_workspaces
    account = _exchange(run, ws, provider="Kraken")
    case = _case("coin_withdrawals_to_own_wallets")
    uploaded = _upload(run, blob_store, ws, account.id, _zip(case.ledgers)).movement_import
    assert uploaded.status is ImportStatus.IMPORTED
    assert uploaded.error_code is None
    assert _holding_rows(read, ws, uploaded.id) == []
    assert len(_cards(read, ws, InboxItemKind.EXCHANGE_PENDING_BALANCE)) == 1


def test_incremental_kraken_export_auto_reconciles_and_upgrades_on_reupload(
    run, read, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    account = _exchange(run, ws, provider="Kraken")
    # Import 1: partial starting balance for EUR + BTC (stays IMPORTED until reconciled).
    csv_1 = (
        KRAKEN_HEADER + '"L1","F1","2026-03-01 10:00:00","deposit","","currency","fiat","EUR",'
        '"spot / main","100.0000","0.0000","150.0000","","","",""\n'
        + '"L2","T1","2026-03-01 10:05:00","trade","tradespot","currency","fiat","EUR",'
        '"spot / main","-50.0000","0.0000","100.0000","","","",""\n'
        + '"L3","T1","2026-03-01 10:05:00","trade","tradespot","currency","crypto","BTC",'
        '"spot / main","0.0010000000","0.0000000000","0.0010000000","","","",""\n'
    )
    imp1 = _upload(run, blob_store, ws, account.id, _zip(csv_1), n=1).movement_import
    assert imp1.status is ImportStatus.IMPORTED

    # Import 2: incremental export touching only EUR and SOL (BTC untouched).
    # Because BTC has no prior reconciled balance yet, Import 2 stays IMPORTED.
    csv_2 = (
        KRAKEN_HEADER
        + '"L4","T2","2026-03-02 10:05:00","trade","tradespot","currency","fiat","EUR",'
        '"spot / main","-40.0000","0.0000","10.0000","","","",""\n'
        + '"L5","T2","2026-03-02 10:05:00","trade","tradespot","currency","crypto","SOL",'
        '"spot / main","0.2500000000","0.0000000000","0.2500000000","","","",""\n'
    )
    zip_2 = _zip(csv_2)
    imp2 = _upload(run, blob_store, ws, account.id, zip_2, n=2).movement_import
    assert imp2.status is ImportStatus.IMPORTED

    # Reconcile Import 1 manually (declaring its actual held balances from 0).
    ids1 = {p.symbol: p.asset_id for p in read(ws, imports.exchange_overview, account.id).positions}
    checked1 = run(
        ws,
        imports.declare_holdings,
        imp1.id,
        DeclareHoldingsBody(
            balances=[
                {"asset_id": ids1["EUR"], "units": "50"},
                {"asset_id": ids1["BTC"], "units": "0.001"},
            ]
        ),
        now=T0 + timedelta(minutes=5),
    )
    assert checked1.status is ImportStatus.RECONCILED

    # Re-uploading the exact same IMPORTED Import 2 now finds BTC's prior reconciled balance with
    # no intervening movement and auto-reconciles it!
    reup = _upload(run, blob_store, ws, account.id, zip_2, n=2).movement_import
    assert reup.id == imp2.id
    assert reup.status is ImportStatus.RECONCILED
    rows = _holding_rows(read, ws, imp2.id)
    assert len(rows) == 3
    assert all(r.source == HoldingSource.EXPORT.value and r.reconciled is True for r in rows)


def test_declare_holdings_supersedes_export_rows_with_user_rows(
    run, read, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    account = _exchange(run, ws, provider="Kraken")
    case = _case("typed_balance_matches")
    uploaded = _upload(run, blob_store, ws, account.id, _zip(case.ledgers)).movement_import
    assert uploaded.status is ImportStatus.RECONCILED
    export_rows = _holding_rows(read, ws, uploaded.id)
    assert all(r.source == HoldingSource.EXPORT.value for r in export_rows)

    ids = {p.symbol: p.asset_id for p in read(ws, imports.exchange_overview, account.id).positions}
    checked = run(
        ws,
        imports.declare_holdings,
        uploaded.id,
        DeclareHoldingsBody(
            balances=[
                {"asset_id": ids["EUR"], "units": "49.40"},
                {"asset_id": ids["ETH"], "units": "0.06"},
            ]
        ),
        now=T0 + timedelta(minutes=5),
    )
    assert checked.status is ImportStatus.RECONCILED
    all_rows = _holding_rows(read, ws, uploaded.id)
    assert len(all_rows) == 4
    old = [r for r in all_rows if r.source == HoldingSource.EXPORT.value]
    new = [r for r in all_rows if r.source == HoldingSource.USER.value]
    assert all(r.superseded_by is not None for r in old)
    assert {r.id for r in new} == {r.superseded_by for r in old}
    assert all(r.superseded_by is None for r in new)
    by_sym = {p.symbol: p for p in read(ws, imports.exchange_overview, account.id).positions}
    assert by_sym["EUR"].typed_units == Decimal("49.40")
    assert by_sym["EUR"].difference_units == Decimal("0.01")


@pytest.mark.parametrize(
    "second_balance",
    ["-0.0050000000", ""],
    ids=["negative_balance", "missing_balance"],
)
def test_kraken_omitted_csv_asset_never_fabricates_zero(
    second_balance, run, read, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    account = _exchange(run, ws, provider="Kraken")
    csv_text = (
        KRAKEN_HEADER + '"L1","F1","2026-03-01 10:00:00","deposit","","currency","fiat","EUR",'
        '"spot / main","100.0000","0.0000","100.0000","","","",""\n'
        + '"L2","F2","2026-03-01 10:01:00","deposit","","currency","crypto","BTC",'
        '"spot / main","0.0100000000","0.0000000000","0.0100000000","","","",""\n'
        + '"L3","F3","2026-03-01 10:02:00","withdrawal","","currency","crypto","BTC",'
        f'"spot / main","-0.0100000000","0.0000000000","{second_balance}","","","",""\n'
    )
    uploaded = _upload(run, blob_store, ws, account.id, _zip(csv_text)).movement_import
    assert uploaded.status is ImportStatus.IMPORTED
    assert _holding_rows(read, ws, uploaded.id) == []


def test_kraken_third_asset_fee_zeroing_held_stays_imported(
    run, read, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    account = _exchange(run, ws, provider="Kraken")
    csv_text = (
        KRAKEN_HEADER + '"L1","F1","2026-03-01 10:00:00","deposit","","currency","fiat","EUR",'
        '"spot / main","100.0000","0.0000","100.0000","","","",""\n'
        + '"L2","F2","2026-03-01 10:01:00","deposit","","currency","crypto","BTC",'
        '"spot / main","0.0001000000","0.0000000000","0.0001000000","","","",""\n'
        + '"L3","T1","2026-03-01 10:05:00","trade","tradespot","currency","fiat","EUR",'
        '"spot / main","-50.0000","0.0000","50.0000","","","",""\n'
        + '"L4","T1","2026-03-01 10:05:00","trade","tradespot","currency","crypto","ETH",'
        '"spot / main","0.0200000000","0.0001000000","0.0200000000","","","","BTC"\n'
    )
    uploaded = _upload(run, blob_store, ws, account.id, _zip(csv_text)).movement_import
    assert uploaded.status is ImportStatus.IMPORTED
    assert _holding_rows(read, ws, uploaded.id) == []


def test_incremental_kraken_does_not_skip_newer_unreconciled_nonzero_holding(
    run, read, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    account = _exchange(run, ws, provider="Kraken")
    csv_1 = (
        KRAKEN_HEADER + '"L1","F1","2026-03-01 10:00:00","deposit","","currency","fiat","EUR",'
        '"spot / main","100.0000","0.0000","100.0000","","","",""\n'
        + '"L2","F2","2026-03-01 10:01:00","deposit","","currency","crypto","BTC",'
        '"spot / main","0.0500000000","0.0000000000","0.0500000000","","","",""\n'
    )
    imp1 = _upload(run, blob_store, ws, account.id, _zip(csv_1), n=1).movement_import
    assert imp1.status is ImportStatus.RECONCILED

    csv_2 = (
        KRAKEN_HEADER + '"L3","F3","2026-03-02 10:00:00","deposit","","currency","fiat","EUR",'
        '"spot / main","20.0000","0.0000","120.0000","","","",""\n'
    )
    imp2 = _upload(run, blob_store, ws, account.id, _zip(csv_2), n=2).movement_import
    assert imp2.status is ImportStatus.RECONCILED
    ids = {p.symbol: p.asset_id for p in read(ws, imports.exchange_overview, account.id).positions}
    checked2 = run(
        ws,
        imports.declare_holdings,
        imp2.id,
        DeclareHoldingsBody(
            balances=[
                {"asset_id": ids["EUR"], "units": "120"},
                {"asset_id": ids["BTC"], "units": "0.06"},
            ]
        ),
        now=T0 + timedelta(minutes=5),
    )
    assert checked2.status is ImportStatus.UNRECONCILED

    csv_3 = (
        KRAKEN_HEADER + '"L4","T1","2026-03-03 10:00:00","trade","tradespot","currency","fiat",'
        '"EUR","spot / main","-40.0000","0.0000","80.0000","","","",""\n'
        + '"L5","T1","2026-03-03 10:00:00","trade","tradespot","currency","crypto","SOL",'
        '"spot / main","0.2500000000","0.0000000000","0.2500000000","","","",""\n'
    )
    imp3 = _upload(run, blob_store, ws, account.id, _zip(csv_3), n=3).movement_import
    assert imp3.status is ImportStatus.IMPORTED
    assert _holding_rows(read, ws, imp3.id) == []


def test_incremental_kraken_does_not_skip_newer_unreconciled_zero_held_holding(
    run, read, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    account = _exchange(run, ws, provider="Kraken")
    csv_1 = (
        KRAKEN_HEADER + '"L1","F1","2026-03-01 10:00:00","deposit","","currency","fiat","EUR",'
        '"spot / main","100.0000","0.0000","100.0000","","","",""\n'
        + '"L2","F2","2026-03-01 10:01:00","deposit","","currency","crypto","BTC",'
        '"spot / main","0.0100000000","0.0000000000","0.0100000000","","","",""\n'
        + '"L3","F3","2026-03-01 10:02:00","withdrawal","","currency","crypto","BTC",'
        '"spot / main","-0.0100000000","0.0000000000","0.0000000000","","","",""\n'
    )
    imp1 = _upload(run, blob_store, ws, account.id, _zip(csv_1), n=1).movement_import
    assert imp1.status is ImportStatus.RECONCILED
    ids = {p.symbol: p.asset_id for p in read(ws, imports.exchange_overview, account.id).positions}
    checked1 = run(
        ws,
        imports.declare_holdings,
        imp1.id,
        DeclareHoldingsBody(
            balances=[
                {"asset_id": ids["EUR"], "units": "100"},
                {"asset_id": ids["BTC"], "units": "0.02"},
            ]
        ),
        now=T0 + timedelta(minutes=5),
    )
    assert checked1.status is ImportStatus.UNRECONCILED

    csv_2 = (
        KRAKEN_HEADER + '"L4","F4","2026-03-02 10:00:00","deposit","","currency","fiat","EUR",'
        '"spot / main","50.0000","0.0000","150.0000","","","",""\n'
    )
    imp2 = _upload(run, blob_store, ws, account.id, _zip(csv_2), n=2).movement_import
    assert imp2.status is ImportStatus.IMPORTED
    assert _holding_rows(read, ws, imp2.id) == []


def test_reupload_does_not_overwrite_unreconciled_user_holding(
    run, read, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    account = _exchange(run, ws, provider="Kraken")
    zip_data = _zip(_case("typed_balance_matches").ledgers)
    imp = _upload(run, blob_store, ws, account.id, zip_data).movement_import
    assert imp.status is ImportStatus.RECONCILED

    ids = {p.symbol: p.asset_id for p in read(ws, imports.exchange_overview, account.id).positions}
    checked = run(
        ws,
        imports.declare_holdings,
        imp.id,
        DeclareHoldingsBody(
            balances=[
                {"asset_id": ids["EUR"], "units": "49.39"},
                {"asset_id": ids["ETH"], "units": "0.0598"},
            ]
        ),
        now=T0 + timedelta(minutes=5),
    )
    assert checked.status is ImportStatus.UNRECONCILED
    before = _holding_rows(read, ws, imp.id)

    reup = _upload(run, blob_store, ws, account.id, zip_data).movement_import
    assert reup.id == imp.id
    assert reup.status is ImportStatus.UNRECONCILED
    assert _holding_rows(read, ws, imp.id) == before


def test_older_kraken_export_skips_auto_reconcile_when_newer_exists(
    run, read, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    account = _exchange(run, ws, provider="Kraken")
    newer_csv = (
        KRAKEN_HEADER + '"L2","F2","2026-03-10 18:00:00","deposit","","currency","crypto","BTC",'
        '"spot / main","0.0500000000","0.0000000000","0.0500000000","","","",""\n'
    )
    newer = _upload(run, blob_store, ws, account.id, _zip(newer_csv), n=1).movement_import
    assert newer.status is ImportStatus.RECONCILED

    older_csv = (
        KRAKEN_HEADER + '"L1","F1","2026-03-10 10:00:00","deposit","","currency","crypto","BTC",'
        '"spot / main","0.0100000000","0.0000000000","0.0100000000","","","",""\n'
    )
    older = _upload(run, blob_store, ws, account.id, _zip(older_csv), n=2).movement_import
    assert older.status is ImportStatus.IMPORTED
    assert _holding_rows(read, ws, older.id) == []
    by_sym = {p.symbol: p for p in read(ws, imports.exchange_overview, account.id).positions}
    assert by_sym["BTC"].typed_units == Decimal("0.05")
