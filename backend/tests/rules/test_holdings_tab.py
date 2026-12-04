"""rules/holdings.py, the read-only figures the redesigned Krypto tab adds (phase 10 §7.14,
mockup 33i): each coin once over its accounts (`by_asset`, „Alle Coins“ and the
„Verkaufsplan“), an exchange's euros in each account's total and its part of the tab's total,
and a coin's gain as a fraction of its cost. Invented coins and prices."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from hausbuch.rules import holdings as H
from hausbuch.rules.lots import tax_free_from
from hausbuch.schemas.chain import Lot, LotSource
from hausbuch.schemas.holdings import CryptoAccount
from hausbuch.schemas.prices import PricePoint, PriceSourceKind

WALLET, EXCHANGE = uuid.uuid4(), uuid.uuid4()
BTC, SOL, TOKEN = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
# A chain-read wallet's Bitcoin is its own asset row, priced as the exchange's BTC (D187).
BTC_CHAIN = uuid.uuid4()
ON = date(2026, 12, 4)


def _lot(
    account, asset, units, cost, acquired: date, source=LotSource.ACQUISITION, movement=None
) -> Lot:
    return Lot(
        id=uuid.uuid4(),
        movement_id=movement or uuid.uuid4(),
        acquired_at=datetime(acquired.year, acquired.month, acquired.day, 12, tzinfo=UTC),
        account_id=account,
        asset_id=asset,
        acquired_on=acquired,
        units=Decimal(units),
        units_open=Decimal(units),
        cost_eur=None if cost is None else Decimal(cost),
        source=source,
        tax_free_from=tax_free_from(acquired),
    )


def _price(asset, price) -> PricePoint:
    return PricePoint(
        asset_id=asset,
        on=ON,
        price_eur=Decimal(price),
        source=PriceSourceKind.COINGECKO_DAILY,
        fetched_at=datetime(2026, 12, 4, 6, tzinfo=UTC),
    )


def _coin(account, asset, symbol, lots, price, coin_id=None):
    return H.coin(
        coin_id=coin_id,
        account_id=account,
        asset_id=asset,
        symbol=symbol,
        name=symbol,
        units=sum((lot.units_open for lot in lots), Decimal(0)),
        lots=lots,
        price=price,
        needs={},
        symbols={},
        on=ON,
    )


def _account(account_id, label, kind):
    return CryptoAccount(account_id=account_id, label=label, kind=kind, value_eur=Decimal(0))


def test_the_gain_as_a_fraction_of_the_cost():
    coin = _coin(
        WALLET, BTC, "BTC", [_lot(WALLET, BTC, "0.0412", "2700.00", date(2024, 3, 14))], None
    )
    assert coin.unrealized_ratio is None  # no price, no value, no gain
    coin = _coin(
        WALLET,
        BTC,
        "BTC",
        [_lot(WALLET, BTC, "0.0412", "2700.00", date(2024, 3, 14))],
        _price(BTC, "82500"),
    )
    assert coin.value_eur == Decimal("3399.00") and coin.unrealized_eur == Decimal("699.00")
    assert coin.unrealized_ratio == Decimal("0.258889")  # 699 ÷ 2700, half up to 6 places
    free = _coin(
        WALLET, SOL, "SOL", [_lot(WALLET, SOL, "1", "0.00", date(2024, 1, 1))], _price(SOL, "5")
    )
    assert free.unrealized_eur == Decimal("5.00") and free.unrealized_ratio is None  # cost 0


def test_each_coin_once_over_its_accounts_adds_up_to_the_cards():
    """Bitcoin on the hardware wallet (a chain asset priced as BTC) and on the exchange (BTC
    itself) is one row, keyed on BTC: its units, value, tax-free units and value are the Σ of
    the two accounts' (rounded) figures, so the rows add up to the tab's
    total and to „heute steuerfrei verkaufbar“; bought 15.12.2025 is tax-free from 16.12.2026,
    so it is held but not free on 4.12.2026. A coin without a price is last, without euros."""
    btc_wallet = _coin(
        WALLET,
        BTC_CHAIN,
        "BTC",
        [
            _lot(WALLET, BTC_CHAIN, "0.0200", "800.00", date(2024, 3, 14)),
            _lot(WALLET, BTC_CHAIN, "0.0092", "580.00", date(2025, 12, 15)),
        ],
        _price(BTC, "82500"),
        coin_id=BTC,
    )
    btc_exchange = _coin(
        EXCHANGE,
        BTC,
        "BTC",
        [_lot(EXCHANGE, BTC, "0.0120", "820.00", date(2025, 6, 20))],
        _price(BTC, "82500"),
    )
    sol = _coin(
        WALLET,
        SOL,
        "SOL",
        [
            _lot(WALLET, SOL, "4.29", "600.00", date(2026, 2, 1)),
            _lot(WALLET, SOL, "2.14", None, date(2026, 11, 12), source=LotSource.UNKNOWN),
        ],
        _price(SOL, "140"),
    )
    token = _coin(WALLET, TOKEN, "Z", [_lot(WALLET, TOKEN, "120", None, date(2026, 11, 2))], None)
    assert btc_wallet.lots[1].tax_free_from == date(2026, 12, 16)
    assert (btc_wallet.coin_id, btc_exchange.coin_id, sol.coin_id) == (BTC, BTC, SOL)
    tab = H.summary(
        ON,
        [btc_wallet, btc_exchange, sol, token],
        [_account(WALLET, "Wallet", "wallet"), _account(EXCHANGE, "Börse", "exchange")],
    )
    [btc, solana, z] = tab.by_asset
    assert btc.asset_id == BTC and btc.account_ids == [WALLET, EXCHANGE]
    assert btc.units == Decimal("0.0412")
    assert btc.value_eur == btc_wallet.value_eur + btc_exchange.value_eur == Decimal("3399.00")
    assert btc.tax_free_units == Decimal("0.0320")
    assert btc.tax_free_value_eur == Decimal("2640.00")
    assert (btc.tax_free_lots, btc.lots) == (2, 3)
    # Solana: nothing free yet, its open-origin lot is not a purchase.
    assert (solana.tax_free_value_eur, solana.tax_free_lots, solana.lots) == (Decimal("0.00"), 0, 1)
    assert z.asset_id == TOKEN and z.value_eur is None and z.tax_free_value_eur is None
    assert sum((a.value_eur for a in tab.by_asset if a.value_eur), Decimal(0)) == tab.total_eur
    assert (
        sum((a.tax_free_value_eur for a in tab.by_asset if a.tax_free_value_eur), Decimal(0))
        == tab.tax_free_today_eur
    )


def test_an_exchanges_euros_count_in_its_total_and_the_share():
    sol = _coin(
        WALLET,
        SOL,
        "SOL",
        [_lot(WALLET, SOL, "30", "3000.00", date(2025, 1, 1))],
        _price(SOL, "140"),
    )
    btc = _coin(
        EXCHANGE,
        BTC,
        "BTC",
        [_lot(EXCHANGE, BTC, "0.02", "1500.00", date(2025, 1, 1))],
        _price(BTC, "100000"),
    )
    tab = H.summary(
        ON,
        [sol, btc],
        [_account(WALLET, "Wallet", "wallet"), _account(EXCHANGE, "Börse", "exchange")],
        cash={EXCHANGE: Decimal("200.00")},
    )
    wallet, exchange = tab.accounts
    assert tab.total_eur == Decimal("6200.00")  # the coins only, as before
    assert (tab.cash_eur, tab.total_with_cash_eur) == (Decimal("200.00"), Decimal("6400.00"))
    assert (wallet.cash_eur, wallet.total_eur) == (Decimal("0.00"), Decimal("4200.00"))
    assert (exchange.value_eur, exchange.cash_eur, exchange.total_eur) == (
        Decimal("2000.00"),
        Decimal("200.00"),
        Decimal("2200.00"),
    )
    assert (wallet.share, exchange.share) == (Decimal("0.656250"), Decimal("0.343750"))
    empty = H.summary(ON, [], [_account(WALLET, "Wallet", "wallet")])
    assert empty.accounts[0].share is None and empty.total_with_cash_eur == Decimal("0.00")


def test_a_purchase_split_over_two_accounts_counts_once():
    """A purchase whose coins partly moved to the wallet sits on both accounts as two lot
    parts with one movement: „1 Kauf“, not 2 (review of 4 Dec 2026), free or not."""
    bought = uuid.uuid4()
    later = uuid.uuid4()
    exchange_part = _coin(
        EXCHANGE,
        BTC,
        "BTC",
        [_lot(EXCHANGE, BTC, "0.0100", "400.00", date(2024, 3, 14), movement=bought)],
        _price(BTC, "82500"),
    )
    wallet_part = _coin(
        WALLET,
        BTC_CHAIN,
        "BTC",
        [
            _lot(WALLET, BTC_CHAIN, "0.0100", "400.00", date(2024, 3, 14), movement=bought),
            _lot(WALLET, BTC_CHAIN, "0.0050", "300.00", date(2026, 6, 1), movement=later),
        ],
        _price(BTC, "82500"),
        coin_id=BTC,
    )
    [btc] = H.summary(
        ON,
        [exchange_part, wallet_part],
        [_account(WALLET, "Wallet", "wallet"), _account(EXCHANGE, "Börse", "exchange")],
    ).by_asset
    assert btc.units == Decimal("0.0250")
    assert (btc.tax_free_lots, btc.lots) == (1, 2)
    assert set(btc.account_ids) == {WALLET, EXCHANGE}
