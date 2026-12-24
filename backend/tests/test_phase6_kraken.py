"""Phase 6, Kraken as the third exchange: the ledgers reader and its pure rule replay
kraken_csv.yaml (docs/phases/phase-6.md D178 amended (5), 4 Dec 2026)."""

import io
import zipfile
from decimal import Decimal

import fixture_models_phase6 as fixtures
import pytest

from hausbuch.rules import errors as E
from hausbuch.rules import exchange
from hausbuch.rules.errors import RuleError
from hausbuch.schemas.household import ExchangeMovement, MovementKind
from hausbuch.services.exchange import ExportKind, is_exchange_export, kraken_csv, read_export

KRAKEN = fixtures.load("kraken_csv")
REAL_WRAP = ["zip", "bom", "crlf"]
HEADER = (
    '"txid","refid","time","type","subtype","aclass","subclass","asset","wallet","amount",'
    '"fee","balance","amountusd","feeusd","balanceusd","feecurrency"\n'
)


def _wrapped(text: str, wrap: list[str]) -> bytes:
    if "crlf" in wrap:
        text = text.replace("\n", "\r\n")
    data = text.encode("utf-8")
    if "bom" in wrap:
        data = b"\xef\xbb\xbf" + data
    if "zip" in wrap:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("ledgers.csv", data)
        data = buffer.getvalue()
    return data


def _import(case, wrap: list[str]) -> tuple[list[ExchangeMovement], int, int]:
    """Replays what the import does: parse, rows to movements, dedup against an earlier
    export and within the file. Returns (new movements, total, skipped)."""
    movements = exchange.kraken_movements(kraken_csv.parse(_wrapped(case.ledgers, wrap)))
    stored: set[str] = set()
    if case.stored is not None:
        earlier = kraken_csv.parse(_wrapped(case.stored, wrap))
        stored = {m.movement_hash for m in exchange.kraken_movements(earlier)}
    new = []
    for m in movements:
        if m.movement_hash not in stored:
            stored.add(m.movement_hash)
            new.append(m)
    return new, len(movements), len(movements) - len(new)


@pytest.mark.parametrize("wrap", [[], REAL_WRAP], ids=["plain", "zip_bom_crlf"])
@pytest.mark.parametrize("case", KRAKEN.cases, ids=lambda c: c.id)
def test_kraken_import(case, wrap):
    if case.error is not None:
        with pytest.raises(RuleError) as caught:
            _import(case, wrap)
        assert caught.value.code == case.error
        return
    new, total, skipped = _import(case, wrap)
    expect = case.expect
    assert (total, len(new), skipped) == (expect.rows_total, expect.rows_new, expect.rows_skipped)
    for expected, movement in zip(expect.movements, new, strict=True):
        fields = expected.model_dump()
        assert movement.model_dump(include=set(fields)) == fields
        # The ledgers name neither a network nor a transaction hash (D178 amended (5) (3)).
        assert (movement.network, movement.tx_hash) == (None, None)
    assert exchange.trade_groups(new, exchange.KRAKEN) == expect.groups
    if case.typed is not None:
        legs = exchange.rounded_eur_legs(new, exchange.KRAKEN)
        checks = exchange.reconcile(exchange.positions(new), case.typed, eur_rounded_legs=legs)
        assert [(c.asset, c.reconciled, c.difference_units) for c in checks] == [
            (a.asset, a.reconciled, a.difference_units) for a in expect.assets
        ]
        assert all(c.reconciled for c in checks) is (expect.status.value == "reconciled")


def test_hashes_are_unique_and_stable():
    for case in KRAKEN.cases:
        if case.error is not None:
            continue
        first = [m.movement_hash for m in _import(case, [])[0]]
        again = [m.movement_hash for m in _import(case, REAL_WRAP)[0]]
        assert first == again
        assert len(set(first)) == len(first)


def test_a_trade_hash_is_its_refid_role_and_asset():
    case = next(c for c in KRAKEN.cases if c.id == "buy_fee_in_eur")
    [_, acquisition, fee] = _import(case, [])[0]
    ref = acquisition.external_ref
    assert acquisition.movement_hash == exchange.movement_hash(
        "kraken", ("trade", ref, "in", "BTC"), 0
    )
    assert fee.movement_hash == exchange.movement_hash("kraken", ("trade", ref, "fee", "EUR"), 0)


def test_a_withdrawal_arrives_as_quantity_less_its_fee():
    """D184 (1)(a): the wallet's deposit is the withdrawal's units less fee_quantity."""
    case = next(c for c in KRAKEN.cases if c.id == "coin_withdrawals_to_own_wallets")
    out = [m for m in _import(case, [])[0] if m.kind is MovementKind.INTERNAL_TRANSFER_OUT]
    rows = [r for r in kraken_csv.parse_text(case.ledgers) if r.type == "withdrawal"]
    for movement, row in zip(out, rows, strict=True):
        assert -movement.quantity - movement.fee_quantity == -row.amount


@pytest.mark.parametrize(
    "text",
    [HEADER, HEADER.replace(',"feecurrency"', "").replace("subclass", "x")],
    ids=["current", "short"],
)
def test_recognised_by_header(text):
    assert read_export(_wrapped(text, REAL_WRAP)).kind is ExportKind.KRAKEN
    assert is_exchange_export(_wrapped(text, []))


def test_older_layout_recognised():
    text = '"txid","refid","time","type","subtype","aclass","asset","amount","fee","balance"\n'
    assert read_export(text.encode()).kind is ExportKind.KRAKEN


def test_trades_export_is_not_the_ledgers():
    """Kraken's trades export starts with txid and ordertxid; it is no ledgers export."""
    text = '"txid","ordertxid","pair","time","type","ordertype","price","cost","fee","vol"\n'
    with pytest.raises(RuleError) as caught:
        read_export(text.encode())
    assert caught.value.code == E.EXCHANGE_UNREADABLE


def _row(**cells: str) -> str:
    base = {
        "txid": "LXXXXX-XXXXX-XXXXX1",
        "refid": "TXXXXX-XXXXX-XXXXX1",
        "time": "2026-03-01 10:00:00",
        "type": "trade",
        "asset": "EUR",
        "amount": "-10.0000",
        "fee": "0.0000",
        "feecurrency": "",
    } | cells
    order = [
        "txid", "refid", "time", "type", "subtype", "aclass", "subclass", "asset", "wallet",
        "amount", "fee", "balance", "amountusd", "feeusd", "balanceusd", "feecurrency",
    ]  # fmt: skip
    return ",".join(f'"{base.get(name, "")}"' for name in order) + "\n"


@pytest.mark.parametrize(
    ("rows", "where"),
    [
        ([_row(amount="ten")], "row 1"),
        ([_row(fee="-0.1")], "row 1"),
        ([_row(time="03/01/2026 10:00")], "row 1"),
        ([_row(), _row(txid="L2", asset="")], "row 2"),
        ([_row(), '"too","few"\n'], "row 2"),
    ],
    ids=["amount", "negative_fee", "time", "no_asset", "short_row"],
)
def test_an_unreadable_row_is_named_by_number_never_by_cell(rows, where):
    with pytest.raises(RuleError) as caught:
        kraken_csv.parse_text(HEADER + "".join(rows))
    assert caught.value.code == E.EXCHANGE_UNREADABLE
    assert where in str(caught.value)
    assert "ten" not in str(caught.value) and "03/01" not in str(caught.value)


@pytest.mark.parametrize(
    "rows",
    [
        # three rows under one refid
        [
            _row(txid="L1", amount="-10.0000"),
            _row(txid="L2", asset="BTC", amount="0.0001000000"),
            _row(txid="L3", asset="ETH", amount="0.0010000000"),
        ],
        # one asset on both sides
        [_row(txid="L1", amount="-10.0000"), _row(txid="L2", amount="10.0000")],
    ],
    ids=["three_rows", "one_asset_both_sides"],
)
def test_a_trade_code_cannot_read_is_refused(rows):
    with pytest.raises(RuleError) as caught:
        exchange.kraken_movements(kraken_csv.parse_text(HEADER + "".join(rows)))
    assert caught.value.code == E.EXCHANGE_UNREADABLE


def test_spend_and_receive_are_a_trade():
    """Kraken's „Buy Crypto“ writes its two rows as spend and receive under one refid."""
    text = (
        HEADER
        + _row(txid="L1", type="spend", amount="-25.0000")
        + _row(txid="L2", type="receive", asset="SOL", amount="0.1000000000")
    )
    [acquisition] = exchange.kraken_movements(kraken_csv.parse_text(text))
    assert (acquisition.kind, acquisition.asset, str(acquisition.eur_amount)) == (
        MovementKind.ACQUISITION,
        "SOL",
        "-25.00",
    )


def test_an_export_without_rows_is_no_movement():
    assert exchange.kraken_movements(kraken_csv.parse_text(HEADER)) == []


def test_parse_refuses_another_exchange():
    text = "User ID,Time,Account,Operation,Coin,Change,Remark\n"
    with pytest.raises(RuleError) as caught:
        kraken_csv.parse(text.encode())
    assert caught.value.code == E.EXCHANGE_UNREADABLE


def test_parse_reads_balance_and_wallet_and_handles_missing_optional_columns():
    text = (
        HEADER
        + _row(txid="L1", asset="EUR", amount="100.0000", balance="100.0000", wallet="spot / main")
        + _row(txid="L2", asset="BTC", amount="0.01", balance="", wallet="")
    )
    rows = kraken_csv.parse_text(text)
    assert (rows[0].balance, rows[0].wallet) == (Decimal("100.0000"), "spot / main")
    assert (rows[1].balance, rows[1].wallet) == (None, None)

    legacy = '"txid","refid","time","type","subtype","aclass","asset","amount","fee","balance"\n'
    legacy += '"L1","F1","2021-05-03 10:00:00","deposit","","currency","ZEUR","50.00","0","50.00"\n'
    [legacy_row] = kraken_csv.parse_text(legacy)
    assert (legacy_row.balance, legacy_row.wallet) == (Decimal("50.00"), None)


def test_closing_balances_single_wallet_and_duplicate_txid():
    text = (
        HEADER
        + _row(
            txid="L1",
            time="2026-03-01 10:00:00",
            asset="EUR",
            amount="200.0000",
            balance="200.0000",
            wallet="spot / main",
        )
        + _row(
            txid="L2",
            time="2026-03-01 11:00:00",
            asset="BTC",
            amount="0.0100",
            balance="0.0100",
            wallet="spot / main",
        )
        # Duplicate txid with a stale balance: first occurrence is kept.
        + _row(
            txid="L2",
            time="2026-03-01 12:00:00",
            asset="BTC",
            amount="0.0100",
            balance="9.9999",
            wallet="spot / main",
        )
        # Out-of-order earlier row must not overwrite the later closing balance.
        + _row(
            txid="L0",
            time="2026-03-01 09:00:00",
            asset="EUR",
            amount="50.0000",
            balance="50.0000",
            wallet="spot / main",
        )
    )
    assert exchange.kraken_closing_balances(kraken_csv.parse_text(text)) == {
        "EUR": Decimal("200.0000"),
        "BTC": Decimal("0.0100"),
    }


def test_closing_balances_returns_none_for_multi_wallet_or_empty():
    assert exchange.kraken_closing_balances([]) is None
    text = (
        HEADER
        + _row(txid="L1", asset="EUR", amount="100.0000", balance="100.0000", wallet="spot / main")
        + _row(txid="L2", asset="SOL", amount="1.0000", balance="1.0000", wallet="earn / flex")
    )
    assert exchange.kraken_closing_balances(kraken_csv.parse_text(text)) is None


def test_closing_balances_omits_negative_and_missing_balances():
    text = (
        HEADER
        + _row(txid="L1", time="2026-03-01 10:00:00", asset="EUR", balance="100.0000")
        + _row(txid="L2", time="2026-03-01 10:00:00", asset="ETH", balance="0.5000")
        + _row(txid="L3", time="2026-03-01 11:00:00", asset="ETH", balance="-0.1000")
        + _row(txid="L4", time="2026-03-01 10:00:00", asset="SOL", balance="2.0000")
        + _row(txid="L5", time="2026-03-01 11:00:00", asset="SOL", balance="")
    )
    assert exchange.kraken_closing_balances(kraken_csv.parse_text(text)) == {
        "EUR": Decimal("100.0000")
    }


def test_closing_balances_invalidates_third_asset_fee_until_strictly_later_row():
    text = (
        HEADER
        + _row(txid="L1", time="2026-03-01 10:00:00", asset="BTC", balance="0.0100")
        + _row(
            txid="L2",
            time="2026-03-01 10:05:00",
            asset="ETH",
            amount="0.0250",
            fee="0.00001",
            feecurrency="BTC",
            balance="0.1250",
        )
        # Same timestamp as the fee row: stays invalidated (conservative).
        + _row(txid="L3", time="2026-03-01 10:05:00", asset="BTC", balance="0.00999")
    )
    assert exchange.kraken_closing_balances(kraken_csv.parse_text(text)) == {
        "ETH": Decimal("0.1250")
    }

    recovered = text + _row(txid="L4", time="2026-03-01 10:05:01", asset="BTC", balance="0.00999")
    assert exchange.kraken_closing_balances(kraken_csv.parse_text(recovered)) == {
        "ETH": Decimal("0.1250"),
        "BTC": Decimal("0.00999"),
    }


@pytest.mark.parametrize(
    "raw_balance",
    ["1e-8", "bad", "100.0000000000000000001", "100000000000000000000"],
    ids=["sci_notation", "malformed", "too_many_frac_digits", "too_many_int_digits"],
)
def test_parse_treats_invalid_or_out_of_range_balance_as_none(raw_balance):
    text = HEADER + _row(txid="L1", asset="BTC", amount="0.01", balance=raw_balance)
    [row] = kraken_csv.parse_text(text)
    assert row.balance is None
    assert exchange.kraken_closing_balances([row]) is None
