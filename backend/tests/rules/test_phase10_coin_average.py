"""Phase 10 §7.33, D420–D425: a coin's average purchase price, the chip and „Nachkaufen senkt den
Schnitt“ (coin_average.yaml), the plan's monthly crypto amount, and the averages on the Krypto
tab's coins (rules/holdings)."""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import NAMESPACE_URL, uuid5

import pytest
from fixture_models_phase10 import load

from hausbuch.rules import coin_average as A
from hausbuch.rules import holdings as H
from hausbuch.schemas.chain import Lot, LotSource
from hausbuch.schemas.goal import GoalPathAction, GoalPathActionKind
from hausbuch.schemas.prices import PricePoint, PriceSourceKind
from hausbuch.schemas.sell_plan import RebuyNone

FIXTURE = load("coin_average")


def _row(row):
    return {
        "months": row.months,
        "amount": row.amount_eur,
        "units": row.units,
        "units_after": row.units_after,
        "paid_after": row.paid_after_eur,
        "average": row.average_eur,
    }


def _expected_row(row):
    return {
        "months": row.months,
        "amount": row.amount,
        "units": row.units,
        "units_after": row.units_after,
        "paid_after": row.paid_after,
        "average": row.average,
    }


@pytest.mark.parametrize("case", FIXTURE.cases, ids=lambda c: c.name)
def test_coin_average(case):
    avg = A.average((A.HeldLot(lot.units, lot.cost) for lot in case.lots), case.price)
    e = case.expect
    if e.average is None:
        assert avg is None
    else:
        assert avg is not None
        assert avg.cost_eur == e.cost
        assert avg.units == e.units
        assert avg.average_eur == e.average
        assert avg.versus == e.versus
        assert avg.below is e.below
    table = A.rebuy(avg, case.price, case.monthly)
    if e.rebuy is None:
        assert table is None
        return
    assert table is not None
    assert _row(table.half_gap) == _expected_row(e.rebuy.half_gap)
    assert [_row(r) for r in table.rows] == [_expected_row(r) for r in e.rebuy.rows]


def _save(crypto):
    return GoalPathAction(
        kind=GoalPathActionKind.SAVE_MONTHLY,
        amount=Decimal("500.00"),
        amount_depot=None if crypto is None else Decimal("500.00") - crypto,
        amount_crypto=crypto,
    )


def _keep(full):
    return GoalPathAction(
        kind=GoalPathActionKind.KEEP_RESERVE, amount=Decimal("9000.00"), within_target=full
    )


@pytest.mark.parametrize(
    ("adopted", "actions", "expect"),
    [
        (True, [_save(Decimal("120.00")), _keep(True)], (Decimal("120.00"), None)),
        (False, [_save(Decimal("120.00")), _keep(True)], (None, RebuyNone.NO_PLAN)),
        (True, [_save(None), _keep(False)], (None, RebuyNone.RESERVE_FIRST)),
        (True, [_save(Decimal("0.00")), _keep(True)], (None, RebuyNone.NO_CRYPTO)),
        (True, [_save(None)], (None, RebuyNone.NO_CRYPTO)),  # no split: nothing moves
        (True, [_keep(True)], (None, RebuyNone.NO_CRYPTO)),  # no saving a month
    ],
    ids=["amount", "not_adopted", "reserve_first", "zero", "no_split", "no_save"],
)
def test_plan_amount(adopted, actions, expect):
    assert A.plan_amount(adopted, actions) == expect


def _lot(account, asset, units, cost, n):
    return Lot(
        id=uuid5(NAMESPACE_URL, f"hausbuch:test:coin_average:lot:{n}"),
        movement_id=uuid5(NAMESPACE_URL, f"hausbuch:test:coin_average:mv:{n}"),
        acquired_at=datetime(2025, 1, n, tzinfo=UTC),
        account_id=account,
        asset_id=asset,
        acquired_on=date(2025, 1, n),
        units=Decimal(units),
        units_open=Decimal(units),
        cost_eur=None if cost is None else Decimal(cost),
        source=LotSource.ACQUISITION,
        tax_free_from=date(2026, 1, n + 1),
    )


def test_holdings_average_per_position_and_per_coin():
    """D420, D424: each position's average from its own lots; the coin's over all its accounts,
    with the chip decided on the coin's figures."""
    wallet = uuid5(NAMESPACE_URL, "hausbuch:test:coin_average:wallet")
    exchange = uuid5(NAMESPACE_URL, "hausbuch:test:coin_average:exchange")
    asset = uuid5(NAMESPACE_URL, "hausbuch:test:coin_average:asset")
    price = PricePoint(
        asset_id=asset,
        on=date(2026, 12, 1),
        price_eur=Decimal("50"),
        source=PriceSourceKind.USER,
        fetched_at=datetime(2026, 12, 1, tzinfo=UTC),
    )

    def coin(account, lots):
        return H.coin(
            account_id=account,
            asset_id=asset,
            symbol="XYZ",
            name="Xyz",
            units=sum((lot.units_open for lot in lots), Decimal(0)),
            lots=lots,
            price=price,
            needs={},
            symbols={},
            on=date(2026, 12, 1),
        )

    a = coin(wallet, [_lot(wallet, asset, "2", "100.00", 1)])  # Ø 50: at the price
    b = coin(exchange, [_lot(exchange, asset, "1", "160.00", 2)])  # Ø 160
    assert a.average is not None and a.average.average_eur == Decimal("50.00000000")
    assert not a.average.below
    assert b.average is not None and b.average.below
    (row,) = H.by_asset([a, b])
    assert row.average is not None
    assert row.average.cost_eur == Decimal("260.00")
    assert row.average.units == Decimal("3")
    assert row.average.average_eur == Decimal("86.66666667")
    assert row.average.versus == Decimal("-0.423077")  # 150 ÷ 260 − 1
    assert row.average.below
    # a purchase price missing on one account: the coin has no average, the other position has
    c = coin(exchange, [_lot(exchange, asset, "1", None, 3)])
    (row,) = H.by_asset([a, c])
    assert row.average is None
    assert c.average is None
