"""Phase 10 §7.26 (a), (b), D369–D373: the Verkaufsplan's goal prices, its states, the ready
marks and the reminder (sell_plan.yaml)."""

from datetime import UTC, datetime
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
from hausbuch.schemas.sell_plan import SellNoGoal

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
