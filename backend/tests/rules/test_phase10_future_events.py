"""Phase 10 §7.25, D362–D366: planned events in the walk (future_events.yaml) and the family
benefits the app proposes (family_benefits.yaml)."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from hausbuch.rules.plan import benefits as B
from hausbuch.rules.plan import events as E
from hausbuch.rules.plan import levers as L
from hausbuch.rules.plan import projection as N
from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.plan import (
    HouseholdLevers,
    IncomeChange,
    InvestmentSplit,
    OneOff,
    PlanClass,
    PlannedEvent,
    ValueChange,
)

FIXTURES = Path(__file__).parent.parent / "fixtures" / "phase10"
EVENTS = yaml.safe_load((FIXTURES / "future_events.yaml").read_text("utf-8"))
BENEFITS = yaml.safe_load((FIXTURES / "family_benefits.yaml").read_text("utf-8"))
NEEDS = {AllocationCategory.HH_CHILDCARE}


def _d(value) -> Decimal | None:
    return None if value is None else Decimal(str(value))


class _Plan:
    def __init__(self, key, asset_class, monthly):
        self.key = key
        self.asset_class = asset_class
        self.monthly = monthly


def _projection(case: dict) -> tuple[N.Projection, E.Preparation | None]:
    basis = L.MonthBasis(
        newest_closed=case["newest_closed"],
        mean_income=_d(case["mean_income"]),
        mean_regular_spending=_d(case["mean_regular_spending"]),
        mean_rental_cash=Decimal("0.00"),
        buffer_percent=Decimal("0"),
    )
    plans = [_Plan(c, PlanClass(c), _d(m)) for c, m in case["plans"].items()]
    levers = HouseholdLevers(
        value_change=ValueChange(depot=Decimal("0.00")),
        above_target_months=case.get("above_target_months"),
        events=[PlannedEvent.model_validate(e) for e in case.get("events", [])],
    )
    reserve = _d(case["reserve_start"])
    target = _d(case["target"])
    walked, prepared = E.walked_levers(
        levers,
        basis,
        None,
        sum((p.monthly for p in plans), Decimal("0.00")),
        max(Decimal("0.00"), reserve - target),
        min(reserve, target),
        lambda code: code in NEEDS,
    )
    start = N.ProjectionStart(
        month_end=date(2026, 11, 30),
        bank=reserve,
        depot=Decimal("0.00"),
        crypto=Decimal("0.00"),
        property=Decimal("0.00"),
        loans=Decimal("0.00"),
        other_liabilities=Decimal("0.00"),
    )
    p = N.Projection(
        basis=basis,
        start=start,
        reserve_start=reserve,
        plans=plans,
        flats={},
        levers=walked,
        target=target,
        split=InvestmentSplit(depot=Decimal("100"), crypto=Decimal("0")),
        prepared=prepared,
    )
    return p, prepared


CASES = EVENTS["cases"]


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_the_walk_with_events(case):
    p, prepared = _projection(case)
    got = N.walk(p, until=case["until"])
    expect = case["expect"]
    assert got.used_up == expect["used_up"]
    for month, figures in expect["at"].items():
        m = got.at(month)
        assert m is not None, month
        for key, value in figures.items():
            have = getattr(m, key)
            assert have == (value if isinstance(value, bool) else _d(value)), (month, key)
    if "invested" in expect:
        assert got.invested == _d(expect["invested"])
    if "prepared" in expect:
        assert prepared is not None
        assert [
            {
                "index": e.index,
                "start": e.start,
                "need": e.need,
                "saves": [[m, a] for m, a in e.saves],
                "from_above": e.from_above,
                "from_reserve": e.from_reserve,
                "missing": e.missing,
            }
            for e in prepared.events
        ] == [
            {
                **e,
                "need": _d(e["need"]),
                "saves": [[m, _d(a)] for m, a in e["saves"]],
                "from_above": _d(e["from_above"]),
                "from_reserve": _d(e["from_reserve"]),
                "missing": _d(e["missing"]),
            }
            for e in expect["prepared"]
        ]


EXPANSIONS = EVENTS["expansions"]


@pytest.mark.parametrize("case", EXPANSIONS, ids=[c["id"] for c in EXPANSIONS])
def test_expand(case):
    events = [PlannedEvent.model_validate(e) for e in case["events"]]
    newest = case["newest_closed"]
    covered = {int(i): _d(a) for i, a in case["covered"].items()}
    got = E.expand(events, newest, covered, lambda code: code in NEEDS, Decimal("6.0"))
    assert list(got.income_changes) == [
        IncomeChange.model_validate(c) for c in case["income_changes"]
    ]
    assert list(got.one_offs) == [OneOff.model_validate(o) for o in case["one_offs"]]
    totals = {
        i: sum((a for _, a in E.gaps(e, newest)), Decimal("0.00"))
        for i, e in enumerate(events)
        if E.prepared(e)
    }
    assert totals == {int(i): _d(a) for i, a in case["gap_total"].items()}


def test_no_event_leaves_the_levers_as_they_are():
    levers = HouseholdLevers()
    basis = L.MonthBasis(
        newest_closed="2026-11",
        mean_income=Decimal("5000.00"),
        mean_regular_spending=Decimal("3000.00"),
        mean_rental_cash=Decimal("0.00"),
        buffer_percent=Decimal("0"),
    )
    got, prepared = E.walked_levers(
        levers, basis, None, Decimal("0"), Decimal("0"), Decimal("0"), lambda _: False
    )
    assert got is levers and prepared is None
    # a stored row without events or the spread keeps its dump byte for byte
    assert "events" not in levers.model_dump(mode="json")
    assert "above_target_months" not in levers.model_dump(mode="json")


ELTERNGELD = BENEFITS["elterngeld"]


@pytest.mark.parametrize("case", ELTERNGELD, ids=[c["id"] for c in ELTERNGELD])
def test_elterngeld(case):
    income = _d(case["income"])
    assert B.elterngeld(income, case["year"]) == _d(case["amount"])
    rate = B.elterngeld_rate(income, case["year"])
    assert (rate is None and case["rate"] is None) or rate == _d(case["rate"])


KINDERGELD = BENEFITS["kindergeld"]


@pytest.mark.parametrize("case", KINDERGELD, ids=[c["id"] for c in KINDERGELD])
def test_kindergeld(case):
    assert B.kindergeld(case["year"]) == _d(case["monthly"])


def test_benefit_periods():
    assert B.kindergeld_months() == BENEFITS["kindergeld_months"]
    assert B.elterngeld_months(2026) == BENEFITS["elterngeld_months"]
    assert all(
        s.url.startswith("https://www.gesetze-im-internet.de/") for s in B.benefit_rules().sources
    )


@pytest.mark.parametrize(
    "event",
    [
        {"kind": "purchase", "from_month": "2027-01"},  # no amount
        {"kind": "parental_leave", "from_month": "2027-01", "lost_net": "1.00"},  # no end
        {"kind": "new_cost", "from_month": "2027-01", "amount": "1.00"},  # no code
        {"kind": "pay_change", "from_month": "2027-01", "monthly_net": "1", "amount": "2.00"},
        {
            "kind": "parental_leave",
            "from_month": "2027-03",
            "to_month": "2027-01",
            "lost_net": "1.00",
        },
        {
            "kind": "parental_leave",
            "from_month": "2027-01",
            "to_month": "2027-03",
            "lost_net": "1.00",
            "kindergeld": "259.00",
        },
    ],
)
def test_an_event_is_refused(event):
    with pytest.raises(ValueError, match="household_scenario.event_invalid"):
        PlannedEvent.model_validate(event)
