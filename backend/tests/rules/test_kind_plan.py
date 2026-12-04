"""The Plan row of Anlagen's ETF and Krypto cards (rules/kind_plan.py; docs/phases/phase-10.md
§7.14, mockups 33f frames 1, 6–6c, 10c, 10d, 33g frames 1, 6, 6b, 33i frames 6, 6b). Invented
amounts only."""

from datetime import date
from decimal import Decimal

from hausbuch.rules.kind_plan import KindPlanInputs, first_month, kind_plan
from hausbuch.schemas.portfolio import PlanWord

D = Decimal


def _inputs(**changes) -> KindPlanInputs:
    base = {
        "yearly_return": D("0.081"),
        "rate": D("0.07"),
        "monthly": D("1500.00"),
        "share": D("80.0"),
        "since": date(2026, 5, 1),
        "closed": ["2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09", "2026-10"],
        "bought": {
            "2026-04": D("900.00"),  # before the plan: not counted
            "2026-05": D("1200.00"),
            "2026-06": D("1200.00"),
            "2026-07": D("1200.00"),
            "2026-08": D("1600.00"),
            "2026-09": D("1200.00"),
            "2026-10": D("1000.00"),
        },
    }
    return KindPlanInputs(**(base | changes))


def test_a_month_above_makes_up_for_one_below():
    """33g frame 6b: 6 × 1,200 € planned, August +400 €, October −200 €: complete."""
    plan = kind_plan(_inputs())
    assert plan is not None
    assert [m.month for m in plan.months] == [
        "2026-05",
        "2026-06",
        "2026-07",
        "2026-08",
        "2026-09",
        "2026-10",
    ]
    assert {m.planned for m in plan.months} == {D("1200.00")}
    assert (plan.planned, plan.paid, plan.over, plan.under) == (
        D("7200.00"),
        D("7400.00"),
        D("400.00"),
        D("200.00"),
    )
    assert plan.complete is True and plan.missing == []
    assert plan.rate_met is True and plan.word is PlanWord.ON_TRACK
    assert plan.first_month == "2026-05" and plan.total_months is None


def test_short_names_the_months_below_and_is_behind():
    """33i frame 6: October not paid in; the return also below the rate."""
    plan = kind_plan(
        _inputs(
            yearly_return=D("-0.062"),
            rate=D("0.10"),
            share=D("20.0"),
            bought={
                m: D("300.00") for m in ("2026-05", "2026-06", "2026-07", "2026-08", "2026-09")
            },
        )
    )
    assert plan is not None
    assert (plan.planned, plan.paid) == (D("1800.00"), D("1500.00"))
    assert plan.complete is False and plan.missing == ["2026-10"]
    assert plan.under == D("300.00") and plan.over == D("0.00")
    assert plan.word is PlanWord.BEHIND


def test_paid_short_is_behind_even_with_the_return_above_the_rate():
    plan = kind_plan(_inputs(bought={"2026-05": D("1200.00")}))
    assert plan is not None and plan.word is PlanWord.BEHIND
    assert plan.missing == ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10"]


def test_the_return_below_the_rate_is_behind_with_the_money_complete():
    plan = kind_plan(_inputs(yearly_return=D("0.05")))
    assert plan is not None and plan.complete is True and plan.rate_met is False
    assert plan.word is PlanWord.BEHIND


def test_an_unknown_return_is_open_unless_short():
    """33i frame 3: the gain and the yearly return read „offen“, and so does the plan word."""
    plan = kind_plan(_inputs(yearly_return=None))
    assert plan is not None and plan.rate_met is None and plan.word is PlanWord.OPEN
    short = kind_plan(_inputs(yearly_return=None, bought={}))
    assert short is not None and short.word is PlanWord.BEHIND


def test_the_window_is_the_last_12_closed_months_and_the_long_view_follows():
    """33f frames 6b, 10c: a plan older than a year counts its last 12 months on the card; the
    panel adds the view since the first month."""
    months = [f"{y}-{m:02d}" for y in (2026, 2027) for m in range(1, 13)]
    plan = kind_plan(
        _inputs(
            share=D("20.0"),
            since=date(2026, 3, 1),
            closed=months,
            bought={m: D("300.00") for m in months if m != "2027-10"},
        )
    )
    assert plan is not None
    assert len(plan.months) == 12 and plan.months[0].month == "2027-01"
    assert (plan.planned, plan.paid, plan.missing) == (D("3600.00"), D("3300.00"), ["2027-10"])
    assert plan.total_months == 22  # March 2026 to December 2027
    assert (plan.total_planned, plan.total_paid) == (D("6600.00"), D("6300.00"))


def test_the_plan_counts_from_the_month_after_a_day_other_than_the_first():
    assert first_month(date(2026, 5, 1)) == "2026-05"
    assert first_month(date(2026, 5, 2)) == "2026-06"
    assert first_month(date(2026, 12, 15)) == "2027-01"
    plan = kind_plan(_inputs(since=date(2026, 9, 15)))
    assert plan is not None and [m.month for m in plan.months] == ["2026-10"]


def test_no_closed_month_yet_asks_nothing():
    plan = kind_plan(_inputs(since=date(2026, 11, 20)))
    assert plan is not None
    assert plan.months == [] and plan.planned == D("0.00") and plan.complete is True
    assert plan.word is PlanWord.ON_TRACK


def test_without_a_path_only_the_rate_is_compared():
    plan = kind_plan(_inputs(monthly=None, since=None, share=None))
    assert plan is not None and plan.monthly is None and plan.months == []
    assert plan.planned is None and plan.complete is None
    assert plan.word is PlanWord.ON_TRACK


def test_nothing_to_compare_is_no_row():
    assert kind_plan(_inputs(rate=None, monthly=None, since=None, share=None)) is None
    no_rate = kind_plan(_inputs(rate=None))
    assert no_rate is not None and no_rate.rate_met is None
    assert no_rate.word is PlanWord.OPEN  # the money complete, the return not comparable


def test_the_kinds_monthly_plan_and_what_is_left_by_hand():
    """33g frame 10 step 2: 80 % of 1.500 € is 1.200 € for funds; with 1.000 € of savings
    plans, 200 € a month are left to pay in by hand; plans above the plan make it negative."""
    from hausbuch.rules.kind_plan import by_hand, kind_monthly

    assert kind_monthly(D("1500.00"), D("80.0")) == D("1200.00")
    assert kind_monthly(D("333.33"), D("33.3")) == D("111.00")  # 110.998… to the cent
    assert by_hand(D("1200.00"), D("1000.00")) == D("200.00")
    assert by_hand(D("300.00"), D("450.00")) == D("-150.00")
