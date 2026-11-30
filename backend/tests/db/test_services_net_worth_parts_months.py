"""GET /net-worth/parts' months over stored runs (docs/phases/phase-10.md §7.14, mockup 33h frame
3): each stored month-end with the month-end directly before it stored too gets its value change
split per kind; one without is left out. Invented data (a flat, its rental account, an exchange
with 2 coins); the arithmetic is held by tests/rules/test_net_worth_parts.py."""

from datetime import date
from decimal import Decimal

import pytest
from db.matching_support import World
from db.test_services_health import _account
from db.test_services_health_snapshots import NOW, TODAY, _closed_history
from db.test_services_net_worth import _asset, _held, _price

from hausbuch.schemas.enums import AccountKind
from hausbuch.schemas.household import NetWorthClass
from hausbuch.services import net_worth
from hausbuch.services.net_worth_parts import net_worth_parts

pytestmark = pytest.mark.db


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0], now=NOW)


def test_a_stored_month_end_splits_its_value_change_per_kind(world):
    _closed_history(world)
    exchange = _account(world, "Börse", AccountKind.EXCHANGE)

    def coins(ctx):
        coin = _asset(ctx, kind="crypto", symbol="BTC", name="Bitcoin")
        _held(ctx, exchange, coin, "2")
        _price(ctx, coin, date(2027, 1, 31), "48000.00", "user")
        _price(ctx, coin, date(2027, 2, 28), "50000.00", "user")
        _price(ctx, coin, date(2027, 3, 31), "55000.00", "user")

    world.cmd(coins)
    for day in (date(2027, 1, 31), date(2027, 3, 31)):  # February not stored
        world.cmd(net_worth.capture_month_end, day)
    assert world.query(net_worth_parts, TODAY).months == []  # no pair of month-ends in a row

    world.cmd(net_worth.capture_month_end, date(2027, 2, 28))
    parts = world.query(net_worth_parts, TODAY)
    assert [m.month_end for m in parts.months] == [date(2027, 2, 28), date(2027, 3, 31)]
    for month, change in zip(parts.months, ("4000.00", "10000.00"), strict=True):
        assert month.gap is None and month.kinds is not None
        assert month.value_change is not None and month.rest is not None
        kinds = {k.kind: k.change for k in month.kinds}
        assert kinds[NetWorthClass.CRYPTO] == Decimal(change)  # 2 coins, no money moved in
        assert NetWorthClass.DEPOT not in kinds  # the household holds no fund
        assert sum(kinds.values(), month.rest) == month.value_change
    assert parts.assets_total == parts.investments  # no depot in the reserve
