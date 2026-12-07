"""Phase 10 §7.33 (c), D422–D425, on the database: „Nachkaufen senkt den Schnitt“ in GET
/holdings/crypto/sell-plan's service, from the stored lots and the adopted plan's monthly crypto
amount (the goal given as GET /household-goal answers it). The arithmetic is
tests/fixtures/phase10/coin_average.yaml (tests/rules/test_phase10_coin_average.py).

The exchange of tests/db/test_sell_plan.py: 0.015 BTC bought for 700 € (Ø 46 666,67 €); today
Bitcoin at 40 000 €, 14.3 % below the average, so the coin has the chip."""

from decimal import Decimal

import pytest
from db.db_support import _admin, _insert
from db.test_phase6_migration import _price
from db.test_sell_plan import _coins, world  # noqa: F401 (the fixture)
from db.test_services_health_snapshots import TODAY

from hausbuch.schemas.goal import (
    GoalPath,
    GoalPathAction,
    GoalPathActionKind,
    GoalPathAdopted,
    HouseholdGoal,
)
from hausbuch.schemas.sell_plan import RebuyNone
from hausbuch.services import sell_plan
from hausbuch.services.holdings import crypto_holdings

pytestmark = pytest.mark.db


def _goal(adopted: bool, crypto: Decimal | None, full: bool = True) -> HouseholdGoal:
    """Only what the table reads: whether a path is adopted and „Was ihr tun müsst“."""
    actions = [
        GoalPathAction(
            kind=GoalPathActionKind.SAVE_MONTHLY,
            amount=Decimal("600.00"),
            amount_depot=None if crypto is None else Decimal("600.00") - crypto,
            amount_crypto=crypto,
        ),
        GoalPathAction(
            kind=GoalPathActionKind.KEEP_RESERVE, amount=Decimal("9000.00"), within_target=full
        ),
    ]
    path = GoalPath.model_construct(
        actions=actions,
        adopted=GoalPathAdopted.model_construct(adopted_on=TODAY) if adopted else None,
    )
    return HouseholdGoal(word=None, goal_path=path)


def test_the_table_from_the_lots_and_the_plans_crypto_money(world, dbname, monkeypatch):  # noqa: F811
    btc = _coins(world, dbname)
    answer = {"goal": _goal(True, Decimal("150.00"))}
    monkeypatch.setattr(sell_plan, "household_goal", lambda conn, today: answer["goal"])
    # Yesterday's 80 000 € lies above the average: no chip, no table, the amount still read.
    rebuy = world.query(sell_plan.sell_plan, TODAY).rebuy
    assert rebuy is not None and rebuy.coins == [] and rebuy.monthly_eur == Decimal("150.00")

    with _admin(dbname) as conn:
        _insert(conn, "price", _price(world.ws, btc, on="2027-04-10", price_eur="40000.00000000"))

    held = world.query(crypto_holdings, TODAY, TODAY)
    [row] = held.by_asset
    assert row.average is not None
    assert (row.average.cost_eur, row.average.units) == (Decimal("700.00"), Decimal("0.015"))
    assert row.average.average_eur == Decimal("46666.66666667")
    assert row.average.versus == Decimal("-0.142857") and row.average.below

    rebuy = world.query(sell_plan.sell_plan, TODAY).rebuy
    assert rebuy is not None
    assert (rebuy.monthly_eur, rebuy.none) == (Decimal("150.00"), None)
    [coin] = rebuy.coins
    assert coin.coin_id == btc and coin.price_eur == Decimal("40000")
    assert coin.average == row.average
    h = coin.half_gap
    assert (h.months, h.amount_eur, h.units, h.units_after, h.paid_after_eur, h.average_eur) == (
        None,
        Decimal("600.00"),
        Decimal("0.015"),
        Decimal("0.03"),
        Decimal("1300.00"),
        Decimal("43333.33333333"),
    )
    assert [(r.months, r.amount_eur, r.units, r.average_eur) for r in coin.rows] == [
        (1, Decimal("150.00"), Decimal("0.00375"), Decimal("45333.33333333")),
        (2, Decimal("300.00"), Decimal("0.0075"), Decimal("44444.44444444")),
        (3, Decimal("450.00"), Decimal("0.01125"), Decimal("43809.52380952")),
        (6, Decimal("900.00"), Decimal("0.0225"), Decimal("42666.66666667")),
    ]

    # No amount: the coin keeps its rule of thumb, no rows, and the reason (D425).
    for goal, reason in (
        (_goal(False, Decimal("150.00")), RebuyNone.NO_PLAN),
        (_goal(True, None, full=False), RebuyNone.RESERVE_FIRST),
        (_goal(True, Decimal("0.00")), RebuyNone.NO_CRYPTO),
    ):
        answer["goal"] = goal
        rebuy = world.query(sell_plan.sell_plan, TODAY).rebuy
        assert rebuy is not None
        assert (rebuy.monthly_eur, rebuy.none) == (None, reason)
        [coin] = rebuy.coins
        assert coin.rows == [] and coin.half_gap.amount_eur == Decimal("600.00")
