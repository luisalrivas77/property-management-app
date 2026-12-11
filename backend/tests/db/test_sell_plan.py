"""Phase 10 §7.26 (a), (b), D369–D373, on the database: the Verkaufsplan over the stored lots
(GET /holdings/crypto/sell-plan's service), the ready marks the jobs append (append-only, only
on a change) and the reminder „<Coin> ist bereit zum Verkauf“ with its acknowledgement on the
coin's scope (migration 0063). The arithmetic is tests/fixtures/phase10/sell_plan.yaml
(tests/rules/test_phase10_sell_plan.py); the tracked plan's own figures are D356's
(tests/db/test_goal_path.py), so the goal is given here as GET /household-goal answers it.
One exchange with two invented Bitcoin purchases: one tax-free on the day, one not yet."""

import threading
from decimal import Decimal

import pytest
from db.db_support import _admin, _insert
from db.matching_support import World
from db.test_phase6_migration import _asset, _movement, _price
from db.test_phase7_migration import _wallet
from db.test_services_health_snapshots import TODAY
from sqlalchemy import select

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import event as event_table
from hausbuch.schemas.goal import GoalTracked, GoalWord, HouseholdGoal
from hausbuch.schemas.plan import Goal, GoalKind, GoalPathState
from hausbuch.schemas.reminders import ReminderAckAction, ReminderAckCreate, ReminderKind
from hausbuch.schemas.sell_plan import SellNoGoal, SellState
from hausbuch.services import reminders, sell_plan

pytestmark = pytest.mark.db


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    from db.test_services_health_snapshots import NOW

    return World(app_engine, fresh_workspaces[0], now=NOW)


def _coins(world: World, dbname: str):
    """An exchange: 1 000 € in, 0.01 BTC for 300 € on 5 Apr 2026 (tax-free from 6 Apr 2027)
    and 0.005 BTC for 400 € on 1 Feb 2027 (tax-free from 2 Feb 2028); BTC at 80 000 €."""
    with _admin(dbname) as conn:
        exchange = _wallet(conn, world.ws, label="Börse", kind="exchange", provider="Testbörse")
        euro = _asset(conn, world.ws, kind="cash", symbol="EUR", name="Euro", currency="EUR")
        btc = _asset(conn, world.ws, symbol="BTC", name="Bitcoin")
        for row in (
            _movement(
                world.ws,
                exchange,
                euro,
                kind="internal_transfer_in",
                quantity="1000",
                eur_amount=None,
                occurred_at="2026-04-02T12:00:00Z",
                status="confirmed",
            ),
            _movement(
                world.ws,
                exchange,
                btc,
                quantity="0.01",
                eur_amount="-300.00",
                occurred_at="2026-04-05T12:00:00Z",
                status="confirmed",
            ),
            _movement(
                world.ws,
                exchange,
                btc,
                quantity="0.005",
                eur_amount="-400.00",
                occurred_at="2027-02-01T12:00:00Z",
                status="confirmed",
            ),
        ):
            _insert(conn, "asset_movement", row)
        for day, eur in (("2026-04-05", "30000"), ("2026-12-31", "70000"), ("2027-04-09", "80000")):
            _insert(conn, "price", _price(world.ws, btc, on=day, price_eur=f"{eur}.00000000"))
    return btc


def _marks(world: World) -> list[tuple[str, object]]:
    with workspace_transaction(world.engine, world.ws) as conn:
        e = event_table.c
        rows = conn.execute(
            select(e.type, e.entity_id, e.effective_date)
            .where(e.type.in_(reminders.SELL_MARKS))
            .order_by(e.seq)
        ).all()
    return [(r.type, r.entity_id, r.effective_date) for r in rows]


def _sell_reminders(world: World):
    got = world.query(reminders.list_reminders, TODAY)
    return [r for r in got if r.kind is ReminderKind.SELL_READY]


TARGET = Decimal("250000.00")


def _goal(due_value: str | None, *, kind: GoalKind = GoalKind.NET_WORTH) -> HouseholdGoal:
    """GET /household-goal's answer with a tracked plan at 6 % reaching `due_value` in
    December 2029 (32 months after 10 Apr 2027), or none tracked."""
    goal = Goal(kind=kind, target=TARGET, due_month="2029-12", set_on=TODAY)
    tracked = None
    if due_value is not None:
        tracked = GoalTracked(
            adopted_on=TODAY,
            state=GoalPathState.DOABLE_RATES,
            monthly=Decimal("500.00"),
            rate=Decimal("0.060"),
            month="2029-10",
            due_value=Decimal(due_value),
        )
    return HouseholdGoal(
        word=GoalWord.ON_TRACK, goal=goal, target=TARGET, months_left=32, tracked=tracked
    )


def test_goal_prices_marks_and_the_reminder(world, dbname, monkeypatch):
    btc = _coins(world, dbname)
    answer = {"goal": _goal(None)}
    monkeypatch.setattr(sell_plan, "household_goal", lambda conn, today: answer["goal"])

    # No tracked plan: no goal price, the reason, nothing ready, nothing marked.
    plan = world.query(sell_plan.sell_plan, TODAY)
    assert plan.goal is None and plan.no_goal is SellNoGoal.NOT_TRACKED
    assert plan.ready_eur == Decimal("0.00")
    [coin] = plan.coins
    assert [lot.state for lot in coin.lots] == [SellState.TAX_FREE, SellState.NOT_TAX_FREE]
    assert world.cmd(sell_plan.record_marks, TODAY) == 0 and _marks(world) == []

    # Tracked, the plan 600 € above the target at the due month: 600 € counted back over 32
    # months at 6 % (1,06² × (1 + 0,06 × 8/12) = 1,168544) is 513,46 € today; the coins are
    # worth 1 200 €, so the goal needs 686,54 € from them: 294,23 € from the 300 € purchase
    # (÷ 0,01 BTC = 29 423 €, under today's 80 000 €: bereit) and 392,31 € from the other.
    answer["goal"] = _goal("250600.00")
    plan = world.query(sell_plan.sell_plan, TODAY)
    g = plan.goal
    assert g is not None and plan.no_goal is None
    assert (g.lead_due_eur, g.lead_today_eur) == (Decimal("600.00"), Decimal("513.46"))
    assert (g.total_eur, g.uncounted_eur, g.need_eur) == (
        Decimal("1200.00"),
        Decimal("0.00"),
        Decimal("686.54"),
    )
    [coin] = plan.coins
    assert coin.coin_id == btc and coin.paid_in_eur == Decimal("700.00")
    first, second = coin.lots
    assert (first.need_eur, first.goal_price, first.state) == (
        Decimal("294.23"),
        Decimal("29423.00"),
        SellState.READY,
    )
    assert (second.need_eur, second.state) == (Decimal("392.31"), SellState.NOT_TAX_FREE)
    assert plan.ready_eur == first.value_eur == Decimal("800.00")
    assert coin.ready_units == Decimal("0.01") and coin.ready_lots == 1

    # The first recording marks the coin once; a second one writes nothing.
    assert world.cmd(sell_plan.record_marks, TODAY) == 1
    assert _marks(world) == [("asset.sell_ready", btc, TODAY)]
    assert world.cmd(sell_plan.record_marks, TODAY) == 0
    [card] = _sell_reminders(world)
    assert (card.scope.value, card.scope_id, card.due_on) == ("asset", btc, TODAY)
    assert card.label_args == {"coin": "BTC"} and card.severity == "action"
    inbox = world.query(reminders.reminder_inbox_items, TODAY)
    assert card.id in {item.reminder_id for item in inbox}

    # „Erledigt“ on the coin's scope (migration 0063) hides this entry.
    world.cmd(reminders.acknowledge, card.id, ReminderAckCreate(action=ReminderAckAction.DONE))
    assert _sell_reminders(world) == []

    # A saved-sum goal does not count crypto: no goal price, so the coin leaves „bereit“.
    answer["goal"] = _goal("250600.00", kind=GoalKind.SAVED_SUM)
    assert world.query(sell_plan.sell_plan, TODAY).no_goal is SellNoGoal.RESERVE_GOAL
    assert world.cmd(sell_plan.record_marks, TODAY) == 1
    assert _marks(world)[-1] == ("asset.sell_unready", btc, TODAY)
    assert _sell_reminders(world) == []


def test_no_lead_unmarks_and_clears_the_reminder(world, dbname, monkeypatch):
    """§7.29 (a), D390 (Luis, 7 Dec 2026, „Only while ahead“): a coin marked ready leaves
    „bereit“ once the plan has no lead at its due month (on the target or behind), and its
    reminder goes; ahead again, it is marked anew."""
    btc = _coins(world, dbname)
    answer = {"goal": _goal("250600.00")}
    monkeypatch.setattr(sell_plan, "household_goal", lambda conn, today: answer["goal"])
    assert world.cmd(sell_plan.record_marks, TODAY) == 1
    assert len(_sell_reminders(world)) == 1

    for due_value in ("250000.00", "240000.00"):  # on the target, then behind
        answer["goal"] = _goal(due_value)
        plan = world.query(sell_plan.sell_plan, TODAY)
        assert plan.goal is None and plan.no_goal is SellNoGoal.NO_LEAD
        assert plan.ready_eur == Decimal("0.00") and not plan.plan_check
        [coin] = plan.coins
        assert [lot.state for lot in coin.lots] == [SellState.TAX_FREE, SellState.NOT_TAX_FREE]
        assert all(lot.goal_price is None for lot in coin.lots)
    assert world.cmd(sell_plan.record_marks, TODAY) == 1
    assert _marks(world)[-1] == ("asset.sell_unready", btc, TODAY)
    assert _sell_reminders(world) == []

    answer["goal"] = _goal("250600.00")
    assert world.cmd(sell_plan.record_marks, TODAY) == 1
    assert _marks(world)[-1] == ("asset.sell_ready", btc, TODAY)


def test_one_recorder_at_a_time(world, dbname, monkeypatch):
    """§7.26 (b): the daily fetch and „Jetzt aktualisieren“ may record at once; the second waits
    on the workspace's ready-mark lock and then reads the first one's mark, so the change is
    appended once. No barrier: with the lock held, a barrier would never fill."""
    _coins(world, dbname)
    entered, release = threading.Event(), threading.Event()
    calls: list[int] = []

    def blocking_goal(conn, today):
        calls.append(1)
        if len(calls) == 1:
            entered.set()
            assert release.wait(30)
        return _goal("250600.00")

    monkeypatch.setattr(sell_plan, "household_goal", blocking_goal)
    results: list[int] = []

    def record() -> None:
        results.append(world.cmd(sell_plan.record_marks, TODAY))

    first = threading.Thread(target=record)
    first.start()
    assert entered.wait(30)
    second = threading.Thread(target=record)
    second.start()
    second.join(1.5)
    # Still waiting on the lock, before its own goal read.
    assert second.is_alive() and len(calls) == 1
    release.set()
    first.join(30)
    second.join(30)
    assert not first.is_alive() and not second.is_alive()
    assert sorted(results) == [0, 1]
    assert [mark[0] for mark in _marks(world)] == ["asset.sell_ready"]


def test_the_marks_after_a_plan_change_reuse_the_goal_given(world, dbname, monkeypatch):
    """§7.47 3 (D636): right after the adopt the marks read the goal its answer already holds;
    no second goal is computed."""
    btc = _coins(world, dbname)

    def computed(conn, today):
        raise AssertionError("a second goal")

    monkeypatch.setattr(sell_plan, "household_goal", computed)
    assert world.cmd(sell_plan.record_marks, TODAY, _goal("250600.00")) == 1
    assert _marks(world) == [("asset.sell_ready", btc, TODAY)]
    assert world.cmd(sell_plan.record_marks, TODAY, _goal(None)) == 1
    assert _marks(world)[-1] == ("asset.sell_unready", btc, TODAY)
