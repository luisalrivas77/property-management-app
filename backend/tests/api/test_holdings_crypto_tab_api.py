"""GET /holdings/crypto, the read-only fields of the redesigned Krypto tab through the API
(phase 10 §7.14, mockup 33i): an exchange's euros as the Anlagen overview counts them, each
account's total and share, each coin once over its accounts, and which coin „Nie gekauft,
ausblenden“ applies to. Invented accounts, coins and prices only."""

from decimal import Decimal

import pytest
from api_support import ok
from db.db_support import _admin, _insert
from db.test_phase6_migration import _asset, _movement, _price
from db.test_phase7_migration import _address, _chain_movement, _wallet

pytestmark = pytest.mark.db

ON = {"on": "2026-11-30"}


@pytest.fixture
def held(dbname, fresh_workspaces):
    """An exchange that took 1,000 € and bought 0.01 BTC for 600 € (400 € left), a wallet
    holding 0.02 BTC and a chain token with a contract (no price), all confirmed. The wallet's
    Bitcoin is the real shape of a chain-read wallet: its own asset row on chain bitcoin,
    priced as the exchange's BTC (`priced_as_asset_id`, D187)."""
    ws = fresh_workspaces[0]
    with _admin(dbname) as conn:
        exchange = _wallet(conn, ws, label="Börse", kind="exchange", provider="Testbörse")
        wallet = _wallet(conn, ws, label="Wallet")
        address = _address(conn, ws, wallet)
        euro = _asset(conn, ws, kind="cash", symbol="EUR", name="Euro", currency="EUR")
        btc = _asset(conn, ws, symbol="BTC", name="Bitcoin")
        btc_chain = _asset(
            conn, ws, symbol="BTC", name="Bitcoin", chain="bitcoin", priced_as_asset_id=btc
        )
        token = _asset(
            conn,
            ws,
            symbol="ZZZ",
            name="Token Z",
            chain="ethereum",
            contract_address="0x" + "ab" * 20,
        )
        rows = [
            _movement(
                ws,
                exchange,
                euro,
                kind="internal_transfer_in",
                quantity="1000",
                eur_amount=None,
                occurred_at="2026-01-05T12:00:00Z",
                status="confirmed",
            ),
            _movement(
                ws,
                exchange,
                btc,
                quantity="0.01",
                eur_amount="-600.00",
                occurred_at="2026-01-06T12:00:00Z",
                status="confirmed",
            ),
            _movement(
                ws,
                wallet,
                btc_chain,
                quantity="0.02",
                eur_amount="-1000.00",
                occurred_at="2024-03-14T12:00:00Z",
                status="confirmed",
            ),
            _chain_movement(
                ws,
                wallet,
                token,
                address,
                quantity="120",
                occurred_at="2026-11-02T12:00:00Z",
                status="confirmed",
            ),
        ]
        for row in rows:
            _insert(conn, "asset_movement", row)
        _insert(conn, "price", _price(ws, btc, on="2026-11-29", price_eur="80000.00000000"))
    return {
        "exchange": str(exchange),
        "wallet": str(wallet),
        "btc": str(btc),
        "btc_chain": str(btc_chain),
        "token": str(token),
    }


def test_the_tab_counts_the_exchanges_euros_and_each_coin_once(client_a, client_b, held):
    tab = ok(client_a.get("/api/holdings/crypto", params=ON))
    accounts = {a["account_id"]: a for a in tab["accounts"]}
    exchange, wallet = accounts[held["exchange"]], accounts[held["wallet"]]
    assert Decimal(tab["total_eur"]) == Decimal("2400.00")  # the coins only, as before
    assert Decimal(tab["cash_eur"]) == Decimal("400.00")
    assert Decimal(tab["total_with_cash_eur"]) == Decimal("2800.00")
    assert [Decimal(exchange[k]) for k in ("value_eur", "cash_eur", "total_eur")] == [
        Decimal("800.00"),
        Decimal("400.00"),
        Decimal("1200.00"),
    ]
    assert Decimal(wallet["total_eur"]) == Decimal("1600.00")
    assert Decimal(exchange["share"]) + Decimal(wallet["share"]) == 1
    # The tab and the Übersicht count the exchange's euros alike.
    overview = ok(client_a.get("/api/assets/overview", params=ON))
    [seen] = [a for a in overview["accounts"] if a["account_id"] == held["exchange"]]
    assert Decimal(seen["value_eur"]) == Decimal(exchange["total_eur"])

    # Bitcoin on both accounts (the wallet's chain asset priced as the exchange's BTC) is one
    # row keyed on BTC, the wallet's (larger) first; the token last.
    btc, token = tab["by_asset"]
    assert btc["asset_id"] == held["btc"]
    assert btc["account_ids"] == [held["wallet"], held["exchange"]]
    assert (Decimal(btc["units"]), Decimal(btc["value_eur"])) == (
        Decimal("0.03"),
        Decimal("2400.00"),
    )
    assert Decimal(btc["tax_free_value_eur"]) == Decimal("1600.00")  # the 2024 purchase
    assert (btc["tax_free_lots"], btc["lots"]) == (1, 2)
    assert token["asset_id"] == held["token"] and token["value_eur"] is None

    coins = {(c["account_id"], c["asset_id"]): c for c in tab["coins"]}
    z = coins[(held["wallet"], held["token"])]
    assert (z["chain"], z["hideable"]) == ("ethereum", True)
    bought = coins[(held["wallet"], held["btc_chain"])]
    assert (bought["chain"], bought["hideable"]) == ("bitcoin", False)
    assert bought["coin_id"] == held["btc"]
    assert coins[(held["exchange"], held["btc"])]["coin_id"] == held["btc"]
    assert Decimal(bought["unrealized_ratio"]) == Decimal("0.6")  # 600 ÷ 1000

    # Phase 10 §7.33 (a), (b), D420, D421, D424: „Ø Kaufpreis“ per position and per coin over
    # its accounts (1 600 € ÷ 0.03 BTC), as strings; the price above it, so no chip. The token
    # has no purchase price, so no average.
    assert Decimal(bought["average"].pop("units")) == Decimal("0.02")
    assert Decimal(btc["average"].pop("units")) == Decimal("0.03")
    assert bought["average"] == {
        "cost_eur": "1000.00",
        "average_eur": "50000.00000000",
        "versus": "0.600000",
        "below": False,
    }
    assert btc["average"] == {
        "cost_eur": "1600.00",
        "average_eur": "53333.33333333",
        "versus": "0.500000",
        "below": False,
    }
    assert token["average"] is None and z["average"] is None

    # Another household sees nothing of it.
    other = ok(client_b.get("/api/holdings/crypto", params=ON))
    assert other["by_asset"] == [] and Decimal(other["total_with_cash_eur"]) == 0
