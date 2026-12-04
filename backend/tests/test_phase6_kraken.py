"""Phase 6, Kraken as the third exchange: the ledgers reader and its pure rule replay
kraken_csv.yaml (docs/phases/phase-6.md D178 amended (5), 4 Dec 2026)."""

import io
import zipfile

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
