"""rules/net_worth_parts.py: the net worth card's panel on Übersicht (phase 10 §7.14, mockup
33h). An invented household: a depot, a crypto exchange and „Wohnung A“."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from hausbuch.rules import net_worth_parts as R
from hausbuch.schemas.household import NetWorthClass as C
from hausbuch.schemas.net_worth import (
    NetWorth,
    NetWorthKindGap,
    NetWorthLine,
    NetWorthLineKind,
    NetWorthParts,
)

D = Decimal
FLAT = uuid4()
SEP, OCT = date(2026, 9, 30), date(2026, 10, 31)


def figure(on: date, *, depot: str, crypto: str, estimate: str | None, advance: str | None = None):
    lines = []
    if estimate is not None:
        lines.append(
            NetWorthLine(
                kind=NetWorthLineKind.PROPERTY,
                net_worth_class=C.PROPERTY,
                label="Wohnung A",
                property_id=FLAT,
                value_eur=D(estimate),
                estimate=True,
            )
        )
    if advance is not None:
        lines.append(
            NetWorthLine(
                kind=NetWorthLineKind.PROPERTY,
                net_worth_class=C.PROPERTY,
                label="Anzahlung Kaufpreis Wohnung A",
                property_id=FLAT,
                value_eur=D(advance),
            )
        )
    prop = D(estimate or advance or "0")
    by_class = {C.BANK: D("0.00"), C.DEPOT: D(depot), C.CRYPTO: D(crypto), C.PROPERTY: prop}
    by_class[C.LIABILITIES] = D("0.00")
    total = sum(by_class.values(), D("0.00"))
    return NetWorth(
        on=on,
        total=total,
        by_class=by_class,
        by_owner={},
        property_estimate=prop,
        loan_balances=D("0.00"),
        property_net=prop,
        lines=lines,
    )


def test_the_parts_add_up_to_the_net_worth_with_a_reserve_depot_taken_out():
    split = R.parts(D("77800.00"), D("66200.00"), [D("3000.00")], D("14600.00"))
    assert split.investments == D("63200.00")
    assert split.other == D("0.00")
    parts = NetWorthParts(
        on=OCT,
        total=D("77800.00"),
        investments=split.investments,
        assets_total=D("66200.00"),
        reserve=D("14600.00"),
        other=split.other,
    )
    assert parts.reserve_depots == 0


def test_without_a_reserve_the_rest_is_everything_but_the_investments():
    split = R.parts(D("10000.00"), D("8000.00"), [], None)
    assert (split.investments, split.other) == (D("8000.00"), D("2000.00"))


def test_parts_that_do_not_add_up_are_refused():
    with pytest.raises(ValueError, match="investments"):
        NetWorthParts(
            on=OCT, total=D("10.00"), investments=D("5.00"), assets_total=D("5.00"), other=D("4.00")
        )


def test_the_value_change_per_kind_less_the_money_moved_in():
    before = figure(SEP, depot="40000.00", crypto="5000.00", estimate="300000.00")
    after = figure(OCT, depot="42100.00", crypto="5400.00", estimate="300000.00")
    flows = {
        C.DEPOT: [R.Flow(date(2026, 10, 2), D("1000.00")), R.Flow(SEP, D("500.00"))],
        C.CRYPTO: [],
    }
    out = R.month_kinds(before, after, flows, D("1500.00"))
    assert out.gap is None
    assert [(k.kind, k.change) for k in out.kinds] == [
        (C.DEPOT, D("1100.00")),
        (C.CRYPTO, D("400.00")),
        (C.PROPERTY, D("0.00")),
    ]
    assert out.rest == D("0.00")


def test_two_own_portfolios_of_one_kind_net_out():
    before = figure(SEP, depot="0.00", crypto="5000.00", estimate=None)
    after = figure(OCT, depot="0.00", crypto="5200.00", estimate=None)
    day = date(2026, 10, 9)
    flows = {C.CRYPTO: [R.Flow(day, D("-800.00")), R.Flow(day, D("800.00"))]}
    out = R.month_kinds(before, after, flows, D("200.00"))
    assert [(k.kind, k.change) for k in out.kinds] == [(C.CRYPTO, D("200.00"))]
    assert out.rest == D("0.00")


def test_what_the_kinds_do_not_explain_is_the_rest():
    before = figure(SEP, depot="1000.00", crypto="0.00", estimate=None)
    after = figure(OCT, depot="1050.00", crypto="0.00", estimate=None)
    out = R.month_kinds(before, after, {}, D("62.40"))
    assert [(k.kind, k.change) for k in out.kinds] == [(C.DEPOT, D("50.00"))]
    assert out.rest == D("12.40")


@pytest.mark.parametrize(
    ("flow", "gap"),
    [
        (R.Flow(date(2026, 10, 5), None), NetWorthKindGap.UNPRICED),
        (R.Flow(date(2026, 10, 5), D("900.00"), start=True), NetWorthKindGap.STARTED),
    ],
)
def test_a_payment_without_euros_or_a_start_inside_the_month_shows_the_total_only(flow, gap):
    before = figure(SEP, depot="1000.00", crypto="0.00", estimate=None)
    after = figure(OCT, depot="2000.00", crypto="0.00", estimate=None)
    out = R.month_kinds(before, after, {C.DEPOT: [flow]}, D("100.00"))
    assert (out.kinds, out.rest, out.gap) == (None, None, gap)
    assert out.value_change == D("100.00")


def test_the_handover_month_shows_the_total_only():
    before = figure(SEP, depot="0.00", crypto="0.00", estimate=None, advance="30000.00")
    after = figure(OCT, depot="0.00", crypto="0.00", estimate="300000.00")
    out = R.month_kinds(before, after, {}, D("0.00"))
    assert out.gap is NetWorthKindGap.HANDOVER


def test_the_price_paid_before_the_handover_is_no_value_change():
    before = figure(SEP, depot="0.00", crypto="0.00", estimate=None, advance="30000.00")
    after = figure(OCT, depot="0.00", crypto="0.00", estimate=None, advance="60000.00")
    out = R.month_kinds(before, after, {}, D("0.00"))
    assert [(k.kind, k.change) for k in out.kinds] == [(C.PROPERTY, D("0.00"))]


def test_a_month_without_a_saved_figure_is_not_split():
    before = figure(SEP, depot="1000.00", crypto="0.00", estimate=None)
    after = figure(OCT, depot="1200.00", crypto="0.00", estimate=None)
    out = R.month_kinds(before, after, {}, None)
    assert (out.value_change, out.kinds, out.rest, out.gap) == (None, None, None, None)
