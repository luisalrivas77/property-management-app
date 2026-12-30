"""Phase 10 §7.26 (a), (b), D369–D373: the Verkaufsplan's goal prices, its states, the ready
marks and the reminder (sell_plan.yaml)."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import NAMESPACE_URL, UUID, uuid5

import pytest
from fixture_models_phase10 import load

from hausbuch.rules import sell_plan as S
from hausbuch.rules.reminders import build_reminders, reminder_id
from hausbuch.schemas.reminders import (
    ReminderAck,
    ReminderAckAction,
    ReminderFacts,
    ReminderKind,
    ReminderScope,
    ReminderSellReady,
)
from hausbuch.schemas.sell_plan import SellDayKind, SellNoGoal, SellState

FIXTURE = load("sell_plan")


def _id(name: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"hausbuch:fixture:phase10:sell_plan:{name}")


def _dec(value: Decimal | None) -> Decimal | None:
    return None if value is None else Decimal(value)


@pytest.mark.parametrize("case", FIXTURE.cases, ids=lambda c: c.name)
def test_sell_plan(case):
    plan = None
    if case.plan is not None:
        p = case.plan
        plan = S.Plan(
            rate=_dec(p.rate),
            due_month=p.due_month,
            months_left=p.months_left,
            due_value=p.due_value,
            target=p.target,
        )
    coins = [
        S.Coin(
            coin_id=_id(c.coin),
            price=_dec(c.price),
            symbol=c.coin,
            lots=tuple(
                S.Lot(
                    id=_id(lot.id),
                    account_id=_id(lot.account),
                    acquired_on=lot.acquired_on,
                    tax_free=lot.tax_free,
                    tax_free_from=lot.tax_free_from,
                    units=Decimal(lot.units),
                    cost=lot.cost,
                    value=lot.value,
                )
                for lot in c.lots
            ),
        )
        for c in case.coins
    ]
    got = S.sell_plan(
        case.day,
        plan,
        coins,
        case.total,
        no_goal=None if case.no_goal is None else SellNoGoal(case.no_goal),
        plan_check=case.plan_check,
    )
    e = case.expect
    assert got.ready_eur == e.ready
    assert [c.symbol for c in got.coins] == e.order
    reason = e.no_goal or case.no_goal
    if reason is not None:  # no tracked plan, or one without a lead (§7.29 (a), D390)
        assert got.goal is None
        assert got.no_goal == SellNoGoal(reason)
        assert got.plan_check == case.plan_check
        assert all(c.need_eur is None for c in got.coins)
    else:
        g = got.goal
        assert g is not None
        assert (g.lead_due_eur, g.lead_today_eur) == (e.lead_due, e.lead_today)
        assert (g.uncounted_eur, g.counted_eur, g.need_eur) == (e.uncounted, e.counted, e.need)
        assert g.total_eur - g.uncounted_eur == g.counted_eur  # the lines add up
        priced = [c.need_eur for c in got.coins if c.need_eur is not None]
        assert sum(priced, Decimal("0.00")) == g.need_eur  # the coins add up to the need
    lot_names = {_id(lot.id): lot.id for c in case.coins for lot in c.lots}
    for coin in got.coins:
        want = e.coins[coin.symbol]
        assert coin.paid_in_eur == want.paid_in
        assert coin.need_eur == want.need
        assert coin.ready_eur == want.ready_eur
        assert coin.ready_units == Decimal(want.ready_units)
        assert coin.ready_lots == want.ready_lots
        needs = [lot.need_eur for lot in coin.lots if lot.need_eur is not None]
        if coin.need_eur is not None and needs:
            assert sum(needs, Decimal("0.00")) == coin.need_eur  # the purchases add up
        for lot in coin.lots:
            w = e.lots[lot_names[lot.lot_id]]
            assert lot.need_eur == w.need, lot_names[lot.lot_id]
            assert lot.goal_price == _dec(w.goal_price), lot_names[lot.lot_id]
            assert lot.state.value == w.state, lot_names[lot.lot_id]


@pytest.mark.parametrize("case", FIXTURE.marks, ids=lambda c: c.name)
def test_marks(case):
    got = S.marks({_id(k): v for k, v in case.last.items()}, [_id(c) for c in case.ready])
    assert sorted(got, key=str) == sorted(((_id(c), r) for c, r in case.expect), key=str)


@pytest.mark.parametrize("case", FIXTURE.reminders, ids=lambda c: c.name)
def test_reminders(case):
    acks = [
        ReminderAck(
            reminder_key=ReminderKind.SELL_READY,
            scope_type=ReminderScope.ASSET,
            scope_id=_id(d.coin),
            due_on=d.due_on,
            action=ReminderAckAction.DONE,
            recorded_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
        for d in case.done
    ]
    facts = ReminderFacts(
        sell_ready=[
            ReminderSellReady(coin_id=_id(r.coin), symbol=r.symbol, since=r.since)
            for r in case.ready
        ],
        acks=acks,
    )
    got = [r for r in build_reminders(facts, case.today) if r.kind is ReminderKind.SELL_READY]
    assert [r.id for r in got] == [
        reminder_id(ReminderKind.SELL_READY, _id(x.coin), x.due_on) for x in case.expect
    ]
    symbols = {_id(x.coin): x.symbol for x in case.ready}
    for r in got:
        assert r.severity == "action" and r.email_leads == [0] and r.visible_from == r.due_on
        assert r.label_args == {"coin": symbols[r.scope_id]}


def test_goal_price_rounds_up():
    # 100 € ÷ 3 units = 33,333… → 33,34 (up, never down); below 1 €: 8 places, up
    assert S.goal_price(Decimal("100.00"), Decimal("3")) == Decimal("33.34")
    assert S.goal_price(Decimal("1.00"), Decimal("3")) == Decimal("0.33333334")


def test_merge_dust_filter_and_goal_accounting():
    """Same-day fills merge before dust filtering; < 1 € dust (value and cost) drops cleanly
    while keeping goal accounting exact to the cent; 1E-8 exchange dust never hijacks the
    primary wallet or splits account_ids."""
    tangem = _id("tangem")
    kraken = _id("kraken")
    day = date(2026, 12, 30)
    plan = S.Plan(
        rate=Decimal("0.050"),
        due_month="2027-12",
        months_left=12,
        due_value=Decimal("100105.00"),
        target=Decimal("100000.00"),
    )
    btc = S.Coin(
        coin_id=_id("BTC"),
        price=Decimal("45895"),
        symbol="BTC",
        name="Bitcoin",
        lots=(
            # Same-day 0.85 € + 566.14 € -> merges into 566.99 € (not dropped!)
            S.Lot(
                id=_id("btc-tiny"),
                account_id=kraken,
                acquired_on=date(2026, 3, 27),
                tax_free=False,
                tax_free_from=date(2027, 3, 28),
                units=Decimal("0.00001852"),
                cost=Decimal("0.85"),
                value=Decimal("0.85"),
            ),
            S.Lot(
                id=_id("btc-main"),
                account_id=tangem,
                acquired_on=date(2026, 3, 27),
                tax_free=False,
                tax_free_from=date(2027, 3, 28),
                units=Decimal("0.01233577"),
                cost=Decimal("500.00"),
                value=Decimal("566.14"),
            ),
            # 1E-8 Kraken dust merged into 1519 € Tangem BTC purchase
            S.Lot(
                id=_id("btc-kraken-dust"),
                account_id=kraken,
                acquired_on=date(2026, 5, 1),
                tax_free=False,
                tax_free_from=date(2027, 5, 2),
                units=Decimal("0.00000001"),
                cost=Decimal("0.00"),
                value=Decimal("0.00"),
            ),
            S.Lot(
                id=_id("btc-tangem-big"),
                account_id=tangem,
                acquired_on=date(2026, 5, 1),
                tax_free=False,
                tax_free_from=date(2027, 5, 2),
                units=Decimal("0.03309729"),
                cost=Decimal("1400.00"),
                value=Decimal("1519.00"),
            ),
            # Standalone 0.00 € dust on another day -> dropped
            S.Lot(
                id=_id("btc-solo-dust"),
                account_id=kraken,
                acquired_on=date(2025, 1, 1),
                tax_free=True,
                tax_free_from=date(2026, 1, 2),
                units=Decimal("0.00000001"),
                cost=Decimal("0.00"),
                value=Decimal("0.00"),
            ),
        ),
    )
    # 6 BNB fills on Dec 7 (including 2E-8 dust) merge into 1 row; Dec 19 dust drops
    bnb = S.Coin(
        coin_id=_id("BNB"),
        price=Decimal("600"),
        symbol="BNB",
        name="BNB",
        lots=(
            S.Lot(
                id=_id("bnb-1"),
                account_id=kraken,
                acquired_on=date(2025, 12, 7),
                tax_free=True,
                tax_free_from=date(2026, 12, 8),
                units=Decimal("0.1"),
                cost=Decimal("50.00"),
                value=Decimal("60.00"),
            ),
            S.Lot(
                id=_id("bnb-2"),
                account_id=kraken,
                acquired_on=date(2025, 12, 7),
                tax_free=True,
                tax_free_from=date(2026, 12, 8),
                units=Decimal("0.05"),
                cost=Decimal("25.00"),
                value=Decimal("30.00"),
            ),
            S.Lot(
                id=_id("bnb-3"),
                account_id=kraken,
                acquired_on=date(2025, 12, 7),
                tax_free=True,
                tax_free_from=date(2026, 12, 8),
                units=Decimal("0.02"),
                cost=Decimal("10.00"),
                value=Decimal("12.00"),
            ),
            S.Lot(
                id=_id("bnb-4"),
                account_id=kraken,
                acquired_on=date(2025, 12, 7),
                tax_free=True,
                tax_free_from=date(2026, 12, 8),
                units=Decimal("0.02"),
                cost=Decimal("10.00"),
                value=Decimal("12.00"),
            ),
            S.Lot(
                id=_id("bnb-5"),
                account_id=kraken,
                acquired_on=date(2025, 12, 7),
                tax_free=True,
                tax_free_from=date(2026, 12, 8),
                units=Decimal("0.01"),
                cost=Decimal("5.00"),
                value=Decimal("6.00"),
            ),
            S.Lot(
                id=_id("bnb-6-dust"),
                account_id=kraken,
                acquired_on=date(2025, 12, 7),
                tax_free=True,
                tax_free_from=date(2026, 12, 8),
                units=Decimal("0.00000002"),
                cost=Decimal("0.00"),
                value=Decimal("0.00"),
            ),
            S.Lot(
                id=_id("bnb-dec19-dust"),
                account_id=kraken,
                acquired_on=date(2025, 12, 19),
                tax_free=True,
                tax_free_from=date(2026, 12, 20),
                units=Decimal("0.00000001"),
                cost=Decimal("0.00"),
                value=Decimal("0.00"),
            ),
        ),
    )
    # 0.20 € USDC coin (cost=None) -> disappears completely and adjusted from total
    usdc = S.Coin(
        coin_id=_id("USDC"),
        price=Decimal("0.92"),
        symbol="USDC",
        name="USD Coin",
        lots=(
            S.Lot(
                id=_id("usdc-dust"),
                account_id=tangem,
                acquired_on=date(2025, 8, 10),
                tax_free=True,
                tax_free_from=date(2026, 8, 11),
                units=Decimal("0.21739130"),
                cost=None,
                value=Decimal("0.20"),
            ),
        ),
    )
    # Standalone SOL dust on Aug 10 -> disappears completely
    sol = S.Coin(
        coin_id=_id("SOL"),
        price=Decimal("150"),
        symbol="SOL",
        name="Solana",
        lots=(
            S.Lot(
                id=_id("sol-dust"),
                account_id=tangem,
                acquired_on=date(2025, 8, 10),
                tax_free=True,
                tax_free_from=date(2026, 8, 11),
                units=Decimal("0.00000100"),
                cost=Decimal("0.00"),
                value=Decimal("0.00"),
            ),
        ),
    )
    # Total includes the 0.20 € USDC dust: 566.99 + 1519.00 + 120.00 + 0.20 = 2206.19
    got = S.sell_plan(day, plan, [btc, bnb, usdc, sol], Decimal("2206.19"))

    # BNB is tax-free and ready (120 € > 0 €), so BNB sorts before BTC
    assert [c.symbol for c in got.coins] == ["BNB", "BTC"]
    g = got.goal
    assert g is not None
    assert g.total_eur == Decimal("2205.99")
    assert g.uncounted_eur == Decimal("0.00")
    assert g.counted_eur == Decimal("2205.99")
    assert g.lead_today_eur == Decimal("100.00")
    assert g.need_eur == Decimal("2105.99")
    assert g.total_eur - g.uncounted_eur == g.counted_eur
    assert g.counted_eur - g.lead_today_eur == g.need_eur
    assert sum((c.need_eur for c in got.coins if c.need_eur is not None), Decimal("0.00")) == (
        g.need_eur
    )

    by_symbol = {c.symbol: c for c in got.coins}
    btc_lots = by_symbol["BTC"].lots
    assert len(btc_lots) == 2
    assert btc_lots[0].value_eur == Decimal("566.99")
    assert btc_lots[0].cost_eur == Decimal("500.85")
    assert btc_lots[0].lot_count == 2
    # Both Tangem (566.14 €) and Kraken (0.85 €) are >= 0.01 €, Tangem leads
    assert btc_lots[0].account_id == tangem
    assert btc_lots[0].account_ids == [tangem, kraken]
    # 1E-8 Kraken dust (0.00 €) does NOT split account_ids or hijack Tangem
    assert btc_lots[1].lot_id == _id("btc-tangem-big")
    assert btc_lots[1].account_id == tangem
    assert btc_lots[1].account_ids == [tangem]
    assert btc_lots[1].lot_count == 2

    bnb_lots = by_symbol["BNB"].lots
    assert len(bnb_lots) == 1
    assert bnb_lots[0].lot_count == 6
    assert bnb_lots[0].value_eur == Decimal("120.00")
    assert bnb_lots[0].cost_eur == Decimal("100.00")

    for coin in got.coins:
        assert sum(
            (lot.need_eur for lot in coin.lots if lot.need_eur is not None), Decimal("0")
        ) == (coin.need_eur)


def test_cross_coin_days_grouping_and_unknown_origin():
    """28.03.2027 groups BTC + ETH + BNB + SOL with exact 716,00 € total; already-tax-free lots
    come first in tax_free_today; unknown-origin >= 1 € stays separate at the end and never merges
    with known-cost lots on the same day."""
    wallet = _id("wallet")
    day = date(2026, 12, 30)
    # Smaller lead (50 € today) keeps BTC READY (cost 100 €, value 229,48 €) while ETH is PRICE_LOW
    # (cost 400 €, value 300 €) so sorting proves READY precedes higher-value PRICE_LOW!
    plan = S.Plan(
        rate=Decimal("0.050"),
        due_month="2027-12",
        months_left=12,
        due_value=Decimal("100052.50"),
        target=Decimal("100000.00"),
    )
    coins = [
        S.Coin(
            coin_id=_id("BTC"),
            price=Decimal("45895"),
            symbol="BTC",
            name="Bitcoin",
            lots=(
                S.Lot(
                    id=_id("btc-free"),
                    account_id=wallet,
                    acquired_on=date(2025, 1, 10),
                    tax_free=True,
                    tax_free_from=date(2026, 1, 11),
                    units=Decimal("0.005"),
                    cost=Decimal("100.00"),
                    value=Decimal("229.48"),
                ),
                S.Lot(
                    id=_id("btc-mar28"),
                    account_id=wallet,
                    acquired_on=date(2026, 3, 27),
                    tax_free=False,
                    tax_free_from=date(2027, 3, 28),
                    units=Decimal("0.0091"),
                    cost=Decimal("400.00"),
                    value=Decimal("417.02"),
                ),
                # Same day, unknown origin, >= 1 € -> must NOT merge with known lot above
                S.Lot(
                    id=_id("btc-unk"),
                    account_id=wallet,
                    acquired_on=date(2026, 3, 27),
                    tax_free=False,
                    tax_free_from=date(2027, 3, 28),
                    units=Decimal("0.001"),
                    cost=None,
                    value=Decimal("45.90"),
                    unknown_origin=True,
                ),
                # Standalone unknown-origin dust on another day -> dropped
                S.Lot(
                    id=_id("btc-unk-dust"),
                    account_id=wallet,
                    acquired_on=date(2026, 3, 26),
                    tax_free=False,
                    tax_free_from=date(2027, 3, 27),
                    units=Decimal("0.00001"),
                    cost=None,
                    value=Decimal("0.46"),
                    unknown_origin=True,
                ),
            ),
        ),
        S.Coin(
            coin_id=_id("ETH"),
            price=Decimal("3000"),
            symbol="ETH",
            name="Ether",
            lots=(
                S.Lot(
                    id=_id("eth-mar28"),
                    account_id=wallet,
                    acquired_on=date(2026, 3, 27),
                    tax_free=False,
                    tax_free_from=date(2027, 3, 28),
                    units=Decimal("0.05"),
                    cost=Decimal("140.00"),
                    value=Decimal("150.00"),
                ),
                S.Lot(
                    id=_id("eth-free-low"),
                    account_id=wallet,
                    acquired_on=date(2025, 2, 1),
                    tax_free=True,
                    tax_free_from=date(2026, 2, 2),
                    units=Decimal("0.1"),
                    cost=Decimal("400.00"),
                    value=Decimal("300.00"),
                ),
            ),
        ),
        S.Coin(
            coin_id=_id("BNB"),
            price=Decimal("600"),
            symbol="BNB",
            name="BNB",
            lots=(
                S.Lot(
                    id=_id("bnb-mar28"),
                    account_id=wallet,
                    acquired_on=date(2026, 3, 27),
                    tax_free=False,
                    tax_free_from=date(2027, 3, 28),
                    units=Decimal("0.15"),
                    cost=Decimal("80.00"),
                    value=Decimal("90.00"),
                ),
            ),
        ),
        S.Coin(
            coin_id=_id("SOL"),
            price=Decimal("150"),
            symbol="SOL",
            name="Solana",
            lots=(
                S.Lot(
                    id=_id("sol-mar28"),
                    account_id=wallet,
                    acquired_on=date(2026, 3, 27),
                    tax_free=False,
                    tax_free_from=date(2027, 3, 28),
                    units=Decimal("0.3932"),
                    cost=Decimal("50.00"),
                    value=Decimal("58.98"),
                ),
                S.Lot(
                    id=_id("sol-later"),
                    account_id=wallet,
                    acquired_on=date(2026, 6, 1),
                    tax_free=False,
                    tax_free_from=date(2027, 6, 2),
                    units=Decimal("1"),
                    cost=Decimal("140.00"),
                    value=Decimal("150.00"),
                ),
            ),
        ),
    ]
    total = Decimal("229.48") + Decimal("417.02") + Decimal("45.90") + Decimal("0.46")
    total += Decimal("150.00") + Decimal("300.00") + Decimal("90.00") + Decimal("58.98")
    total += Decimal("150.00")
    got = S.sell_plan(day, plan, coins, total)

    assert [d.kind for d in got.days] == [
        SellDayKind.TAX_FREE_TODAY,
        SellDayKind.DATE,
        SellDayKind.DATE,
        SellDayKind.UNKNOWN_ORIGIN,
    ]
    today_group, mar28, jun02, unk = got.days
    assert today_group.day is None and today_group.tax_free_today is True
    assert today_group.coin_count == 2
    assert today_group.total_eur == Decimal("529.48")
    assert today_group.items[0].state is SellState.READY
    assert today_group.items[0].symbol == "BTC"
    assert today_group.ready_eur == Decimal("229.48")

    assert mar28.day == date(2027, 3, 28) and mar28.tax_free_today is False
    assert mar28.coin_count == 4
    assert mar28.total_eur == Decimal("716.00")
    assert [item.symbol for item in mar28.items] == ["BTC", "ETH", "BNB", "SOL"]

    assert jun02.day == date(2027, 6, 2)
    assert jun02.coin_count == 1
    assert jun02.total_eur == Decimal("150.00")

    assert unk.day is None and unk.tax_free_today is False
    assert unk.coin_count == 1
    assert unk.total_eur == Decimal("45.90")
    assert [item.lot_id for item in unk.items] == [_id("btc-unk")]
    assert unk.items[0].unknown_origin is True

    g = got.goal
    assert g is not None
    assert g.uncounted_eur == Decimal("45.90")
    assert g.total_eur == total - Decimal("0.46")
    assert g.total_eur - g.uncounted_eur == g.counted_eur


def test_dust_never_triggers_ready_and_crashed_or_unpriced_lots_survive():
    """A 0,00 € tax-free dust lot never fires ready_coins; a crashed lot (cost 50 €, value 0,50 €),
    merged small fills summing to >= 1 €, and an unpriced lot all survive."""
    wallet = _id("wallet")
    plan = S.Plan(
        rate=Decimal("0.050"),
        due_month="2027-12",
        months_left=12,
        due_value=Decimal("105250.00"),
        target=Decimal("100000.00"),
    )
    dust_only = S.Coin(
        coin_id=_id("DUST"),
        price=Decimal("1"),
        symbol="DUST",
        lots=(
            S.Lot(
                id=_id("dust-free"),
                account_id=wallet,
                acquired_on=date(2024, 1, 1),
                tax_free=True,
                tax_free_from=date(2025, 1, 2),
                units=Decimal("0.00000001"),
                cost=Decimal("0.00"),
                value=Decimal("0.00"),
            ),
        ),
    )
    crashed = S.Coin(
        coin_id=_id("CRASH"),
        price=Decimal("0.05"),
        symbol="CRASH",
        lots=(
            S.Lot(
                id=_id("crash-lot"),
                account_id=wallet,
                acquired_on=date(2024, 2, 1),
                tax_free=True,
                tax_free_from=date(2025, 2, 2),
                units=Decimal("10"),
                cost=Decimal("50.00"),
                value=Decimal("0.50"),
            ),
        ),
    )
    merged_over_one = S.Coin(
        coin_id=_id("SMALL"),
        price=Decimal("1"),
        symbol="SMALL",
        lots=(
            S.Lot(
                id=_id("sm-1"),
                account_id=wallet,
                acquired_on=date(2026, 4, 1),
                tax_free=False,
                tax_free_from=date(2027, 4, 2),
                units=Decimal("0.60"),
                cost=Decimal("0.60"),
                value=Decimal("0.60"),
            ),
            S.Lot(
                id=_id("sm-2"),
                account_id=wallet,
                acquired_on=date(2026, 4, 1),
                tax_free=False,
                tax_free_from=date(2027, 4, 2),
                units=Decimal("0.50"),
                cost=Decimal("0.50"),
                value=Decimal("0.50"),
            ),
        ),
    )
    unpriced = S.Coin(
        coin_id=_id("UNP"),
        price=None,
        symbol="UNP",
        lots=(
            S.Lot(
                id=_id("unp-1"),
                account_id=wallet,
                acquired_on=date(2025, 1, 1),
                tax_free=True,
                tax_free_from=date(2026, 1, 2),
                units=Decimal("1"),
                cost=Decimal("0.00"),
                value=None,
            ),
        ),
    )
    got = S.sell_plan(
        date(2026, 12, 30),
        plan,
        [dust_only, crashed, merged_over_one, unpriced],
        Decimal("1.60"),
    )
    assert "DUST" not in [c.symbol for c in got.coins]
    assert _id("DUST") not in S.ready_coins(got)
    assert {c.symbol for c in got.coins} == {"CRASH", "SMALL", "UNP"}
    assert _id("CRASH") in S.ready_coins(got)


def test_multi_account_ranking_uses_total_value_per_account():
    """Primary account_id is the account holding the largest aggregated value in the merged
    group, even when another account has the single largest individual fill."""
    acc_a = _id("acc-a")
    acc_b = _id("acc-b")
    coin = S.Coin(
        coin_id=_id("ETH"),
        price=Decimal("2000"),
        symbol="ETH",
        lots=(
            S.Lot(
                id=_id("a1"),
                account_id=acc_a,
                acquired_on=date(2026, 4, 1),
                tax_free=False,
                tax_free_from=date(2027, 4, 2),
                units=Decimal("0.2"),
                cost=Decimal("350.00"),
                value=Decimal("400.00"),
            ),
            S.Lot(
                id=_id("a2"),
                account_id=acc_a,
                acquired_on=date(2026, 4, 1),
                tax_free=False,
                tax_free_from=date(2027, 4, 2),
                units=Decimal("0.2"),
                cost=Decimal("350.00"),
                value=Decimal("400.00"),
            ),
            S.Lot(
                id=_id("b1"),
                account_id=acc_b,
                acquired_on=date(2026, 4, 1),
                tax_free=False,
                tax_free_from=date(2027, 4, 2),
                units=Decimal("0.25"),
                cost=Decimal("450.00"),
                value=Decimal("500.00"),
            ),
        ),
    )
    got = S.sell_plan(
        date(2026, 12, 30), None, [coin], Decimal("1300.00"), no_goal=SellNoGoal.NO_GOAL
    )
    [lot] = got.coins[0].lots
    assert lot.lot_id == _id("b1")
    assert lot.account_id == acc_a
    assert lot.account_ids == [acc_a, acc_b]
    assert lot.lot_count == 3


def test_filtered_total_uses_surviving_lots_without_rounding_drift():
    """When any dust lot is dropped, goal.total_eur sums surviving priced lots directly instead
    of subtracting rounded per-lot dust from caller's per-coin rounded total."""
    wallet = _id("wallet")
    day = date(2026, 12, 30)
    plan = S.Plan(
        rate=Decimal("0.050"),
        due_month="2027-12",
        months_left=12,
        due_value=Decimal("100000.01"),
        target=Decimal("100000.00"),
    )

    # Case A: 1 surviving cost=None lot (10.00 €) + 50 dust lots (0.01 € each, caller total=10.26 €)
    dust_a = tuple(
        S.Lot(
            id=_id(f"dust-a-{i}"),
            account_id=wallet,
            acquired_on=date(2025, 1, 1) + timedelta(days=i),
            tax_free=True,
            tax_free_from=date(2026, 1, 2) + timedelta(days=i),
            units=Decimal("0.01"),
            cost=Decimal("0.00"),
            value=Decimal("0.01"),
        )
        for i in range(50)
    )
    coin_a = S.Coin(
        coin_id=_id("CA"),
        price=Decimal("1"),
        symbol="CA",
        lots=(
            S.Lot(
                id=_id("ca-main"),
                account_id=wallet,
                acquired_on=date(2024, 1, 1),
                tax_free=True,
                tax_free_from=date(2025, 1, 2),
                units=Decimal("10"),
                cost=None,
                value=Decimal("10.00"),
            ),
            *dust_a,
        ),
    )
    got_a = S.sell_plan(day, plan, [coin_a], Decimal("10.26"))
    assert got_a.goal is not None
    assert got_a.goal.total_eur == Decimal("10.00")
    assert got_a.goal.uncounted_eur == Decimal("10.00")
    assert got_a.goal.counted_eur == Decimal("0.00")
    assert got_a.goal.need_eur == Decimal("0.00")

    # Case B: 1 surviving lot (500.00 €, cost=400.00) + 100 dust lots (0.01 € each, total=500.51 €)
    dust_b = tuple(
        S.Lot(
            id=_id(f"dust-b-{i}"),
            account_id=wallet,
            acquired_on=date(2025, 1, 1) + timedelta(days=i),
            tax_free=True,
            tax_free_from=date(2026, 1, 2) + timedelta(days=i),
            units=Decimal("0.01"),
            cost=Decimal("0.00"),
            value=Decimal("0.01"),
        )
        for i in range(100)
    )
    coin_b = S.Coin(
        coin_id=_id("CB"),
        price=Decimal("1"),
        symbol="CB",
        lots=(
            S.Lot(
                id=_id("cb-main"),
                account_id=wallet,
                acquired_on=date(2024, 1, 1),
                tax_free=True,
                tax_free_from=date(2025, 1, 2),
                units=Decimal("500"),
                cost=Decimal("400.00"),
                value=Decimal("500.00"),
            ),
            *dust_b,
        ),
    )
    got_b = S.sell_plan(day, plan, [coin_b], Decimal("500.51"))
    assert got_b.goal is not None
    assert got_b.goal.total_eur == Decimal("500.00")
    assert got_b.goal.uncounted_eur == Decimal("0.00")
    assert got_b.goal.counted_eur == Decimal("500.00")

    # Case C: All-dust portfolio (50 dust lots of 0.00 € lot value, caller total=0.25 €)
    dust_c = tuple(
        S.Lot(
            id=_id(f"dust-c-{i}"),
            account_id=wallet,
            acquired_on=date(2025, 1, 1) + timedelta(days=i),
            tax_free=True,
            tax_free_from=date(2026, 1, 2) + timedelta(days=i),
            units=Decimal("0.0001"),
            cost=Decimal("0.00"),
            value=Decimal("0.00"),
        )
        for i in range(50)
    )
    coin_c = S.Coin(coin_id=_id("CC"), price=Decimal("1"), symbol="CC", lots=dust_c)
    got_c = S.sell_plan(day, plan, [coin_c], Decimal("0.25"))
    assert got_c.coins == []
    assert got_c.days == []
    assert got_c.goal is not None
    assert got_c.goal.total_eur == Decimal("0.00")
    assert got_c.goal.need_eur == Decimal("0.00")


def test_mixed_priced_and_unpriced_same_day_lots_do_not_merge():
    """A priced ready lot and an unpriced lot on the same day stay separate so the priced lot
    never loses its value_eur or ready_eur."""
    wallet = _id("wallet")
    plan = S.Plan(
        rate=Decimal("0.050"),
        due_month="2027-12",
        months_left=12,
        due_value=Decimal("100315.00"),
        target=Decimal("100000.00"),
    )
    eth = S.Coin(
        coin_id=_id("ETH"),
        price=Decimal("3000"),
        symbol="ETH",
        name="Ether",
        lots=(
            S.Lot(
                id=_id("eth-priced"),
                account_id=wallet,
                acquired_on=date(2025, 1, 10),
                tax_free=True,
                tax_free_from=date(2026, 1, 11),
                units=Decimal("0.1"),
                cost=Decimal("100.00"),
                value=Decimal("300.00"),
            ),
            S.Lot(
                id=_id("eth-unpriced"),
                account_id=wallet,
                acquired_on=date(2025, 1, 10),
                tax_free=True,
                tax_free_from=date(2026, 1, 11),
                units=Decimal("0.1"),
                cost=Decimal("100.00"),
                value=None,
            ),
        ),
    )
    got = S.sell_plan(date(2026, 12, 30), plan, [eth], Decimal("300.00"))
    [coin] = got.coins
    assert len(coin.lots) == 2
    by_id = {lot.lot_id: lot for lot in coin.lots}
    assert by_id[_id("eth-priced")].value_eur == Decimal("300.00")
    assert by_id[_id("eth-priced")].state is SellState.READY
    assert by_id[_id("eth-unpriced")].value_eur is None
    assert coin.ready_eur == Decimal("300.00")
    assert got.ready_eur == Decimal("300.00")
    assert got.days[0].total_eur == Decimal("300.00")
