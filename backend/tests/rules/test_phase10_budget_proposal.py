"""The fixed budget in euros (docs/phases/phase-10.md §7.15, D320–D326), pinned by
tests/fixtures/phase10/budget_proposal.yaml (the proposal, D322) and budget_identity.yaml (the
identity and „Budget prüfen“, D321, D325), the reference table (D324), the targets as a check
(D323) and the judgement of a month (D326)."""

from dataclasses import replace
from decimal import Decimal
from uuid import UUID

import fixture_models_phase10 as phase10
import pytest
from test_phase10_goal import _route_inputs

from hausbuch.rules.budget import fixed_budget as FB
from hausbuch.rules.budget.household_reference import (
    TypedReference,
    household_type,
    table,
)
from hausbuch.rules.goal import household_goal
from hausbuch.rules.plan import projection as N_SPREAD
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.budget import (
    BudgetCheckKey,
    BudgetJudgementWord,
    BudgetMarkColour,
    BudgetTargets,
)
from hausbuch.schemas.household import BudgetClass
from hausbuch.schemas.plan import HouseholdLevers, OneOff, SavedBudget


@pytest.fixture(autouse=True)
def _above_target_at_once(monkeypatch):
    """Phase 10 §7.25 (b), D363: this file's fixtures were worked for the walk that invests the
    money above the reserve target in the first month (D301 (a) 3); the default is now 12
    months, so they run with the at-once spread (the lever's value 1), which D363 keeps."""
    monkeypatch.setattr(N_SPREAD, "ABOVE_TARGET_MONTHS", 1)


PROPOSAL = phase10.load("budget_proposal")
IDENTITY = phase10.load("budget_identity")
FIXED_WANTS = phase10.load("budget_fixed_wants")
PATH = {c.id: c for c in phase10.load("goal_path").cases}


def _fixed(rows) -> list[FB.Fixed]:
    return [
        FB.Fixed(
            key=f.key,
            label=f.label,
            category=f.category,
            budget_class=f.budget_class,
            monthly=f.monthly,
            mean=f.mean,
        )
        for f in rows
    ]


@pytest.mark.parametrize("case", PROPOSAL.cases + FIXED_WANTS.proposal_cases, ids=lambda c: c.id)
def test_proposal(case) -> None:
    fixed = _fixed(case.fixed)
    cats = FB.categories(case.means, fixed, {})
    refs = {
        k: TypedReference(key=k, codes=frozenset(r.codes), usable=r.usable, monthly=r.monthly)
        for k, r in case.references.items()
    }
    got = FB.propose(
        case.income,
        cats,
        fixed,
        goal_need=case.goal_need,
        references=refs,
        cap_percent=PROPOSAL.cap_percent,
    )
    want = case.expect
    assert {c.key: c.amount for c in got.categories} == want.amounts
    floors = {c.key: c.floor for c in got.categories}
    for key, floor in want.floors.items():
        assert floors[key] == floor, key
    caps = {c.key: c.cap for c in got.categories}
    for key, cap in want.caps.items():
        assert caps[key] == cap, key
    assert (got.total, got.saving, got.missing) == (want.total, want.saving, want.missing)
    assert [f.key for f in got.fixed if f.cancelled] == want.cancelled
    # a fixed need is never cancelled (D322 amended)
    assert not any(f.cancelled and f.budget_class is BudgetClass.NEED for f in got.fixed)
    assert all(c.amount == c.amount.to_integral_value() for c in got.categories)
    assert got.saving == got.income - got.total  # the identity, the cents in the saving


def _budget(raw) -> SavedBudget:
    return SavedBudget.model_validate(raw)


@pytest.mark.parametrize("case", IDENTITY.cases, ids=lambda c: c.id)
def test_identity_and_triggers(case) -> None:
    budget = _budget(case.budget)
    one_offs = [OneOff.model_validate(o) for o in case.one_offs]
    for m in case.expect_months:
        got = FB.identity(case.income, budget, one_offs, m.month)
        assert (got.one_offs, got.saving) == (m.one_offs, m.saving), m.month
    found = FB.triggers(budget, _fixed(case.listed_fixed), case.income, case.goal_need)
    names = [t.kind.value if t.key is None else f"{t.kind.value}:{t.key}" for t in found]
    assert sorted(names) == sorted(case.expect_triggers)
    assert (FB.fingerprint(found) is None) == (not found)


@pytest.mark.parametrize("case", IDENTITY.goal_cases, ids=lambda c: c.id)
def test_the_goal_reads_the_budget(case) -> None:
    base = PATH[case.path_case]
    budget = _budget(case.budget)
    levers = base.levers.model_copy(update={"budget": budget})
    inputs, projection, _ = _route_inputs(base.model_copy(update={"levers": levers}))
    assert projection is not None
    basis = replace(projection.basis, planned_spending=budget.total, planned_from=budget.from_month)
    inputs = replace(inputs, projection=replace(projection, basis=basis, levers=levers))
    got = household_goal(inputs)
    assert got.word.value == case.expect_word
    path = got.goal_path
    assert (path.anlegbar, path.ceiling.ceiling, path.room) == (
        case.expect_anlegbar,
        case.expect_ceiling,
        case.expect_room,
    )


def test_without_a_budget_the_goal_is_unchanged() -> None:
    """D321: without a saved budget every figure reads the measured means as before."""
    base = PATH["doable_rates_suggested_wants"]
    got = household_goal(_route_inputs(base)[0])
    assert (got.word.value, got.goal_path.anlegbar, got.goal_path.extra) == (
        "feasible",
        Decimal("2000.00"),
        Decimal("85.00"),
    )


# --- the reference table (D324) ------------------------------------------------------------


def test_reference_table_uprates_on_read() -> None:
    t = table()
    assert (t.year, t.index_base, t.index_latest, t.cap_percent) == (
        2023,
        Decimal("116.7"),
        Decimal("126.5"),
        Decimal("125"),
    )
    refs = t.for_type("couple_1")
    assert refs["food_and_personal_care"].monthly == Decimal("765.29")  # 706 × 126.5 / 116.7
    assert {k for k, r in refs.items() if not r.usable} == {"housing", "health", "travel"}


def test_household_type() -> None:
    assert household_type(2, 0) == "couple_0"
    assert household_type(2, 2) == "couple_2"
    assert household_type(2, 5) == "couple_3plus"
    assert household_type(1, 0) is None  # no row for a single adult: no reference
    assert household_type(3, 0) is None


def test_the_reference_table_is_outside_the_rule_version() -> None:
    from pathlib import Path

    from hausbuch.rules.budget import household_reference

    assert Path(household_reference.__file__).parent.name == "budget"


# --- categories ----------------------------------------------------------------------------


def test_categories_as_monat_lists_them() -> None:
    assert FB.category_of(C.HH_SUPERMARKET, {}) is C.HH_GROCERIES
    assert FB.category_of(C.HH_TAXI, {}) is C.HH_TAXI  # a want inside the needs' Mobilität
    assert FB.category_of(C.HH_FUEL, {}) is C.HH_MOBILITY
    assert FB.category_of(C.HH_ELECTRONICS, {}) is None  # one-off: never in a budget
    assert FB.category_of(C.UNCATEGORIZED, {}) is C.UNCATEGORIZED
    assert FB.category_of(C.HH_SALARY, {}) is None
    # a code moved to the other class leaves its group's amount
    moved = {C.HH_BAKERY: BudgetClass.WANT}
    assert FB.category_of(C.HH_BAKERY, moved) is C.HH_BAKERY


# --- the targets as a check (D323) and the judgement (D326) --------------------------------


def _saved() -> SavedBudget:
    return _budget(IDENTITY.cases[0].budget)


def test_checks_only_against_saved_targets() -> None:
    budget = _saved()
    assert FB.checks(Decimal("5000.00"), budget, BudgetTargets(), {}) == []
    targets = BudgetTargets(
        needs_max=Decimal("50"),
        wants_max=Decimal("10"),
        saving_min=Decimal("40"),
        housing_max=Decimal("30"),
    )
    got = {c.key: c for c in FB.checks(Decimal("5000.00"), budget, targets, {})}
    # needs 1,500 + 600 = 2,100 (42 %), wants 815 (16.3 %), saving 2,085 (41.7 %), housing 1,500
    assert got[BudgetCheckKey.NEEDS].monthly == Decimal("2100.00")
    assert got[BudgetCheckKey.NEEDS].mark.colour is BudgetMarkColour.GREEN
    assert got[BudgetCheckKey.WANTS].monthly == Decimal("815.00")
    assert got[BudgetCheckKey.WANTS].mark.colour is BudgetMarkColour.AMBER
    assert got[BudgetCheckKey.SAVING].monthly == Decimal("2085.00")
    assert got[BudgetCheckKey.SAVING].mark.colour is BudgetMarkColour.GREEN
    assert got[BudgetCheckKey.HOUSING].monthly == Decimal("1500.00")
    assert got[BudgetCheckKey.HOUSING].mark.colour is BudgetMarkColour.GREEN


def test_judgement_on_under_or_over() -> None:
    budget = _saved()
    spent = {
        C.HH_RENT: Decimal("1500.00"),
        C.HH_SUPERMARKET: Decimal("420.00"),
        C.HH_BAKERY: Decimal("40.00"),
        C.HH_RESTAURANT: Decimal("723.00"),
        C.HH_TAXI: Decimal("12.00"),
    }
    got = {j.key: j for j in FB.judge(budget, spent, {})}
    assert got[C.HH_HOUSING].word is BudgetJudgementWord.ON_OR_UNDER  # the rent, fixed
    assert got[C.HH_HOUSING].left == Decimal("0.00")
    assert got[C.HH_HOUSING].difference == Decimal("0.00")
    assert got[C.HH_GROCERIES].left == Decimal("140.00")  # 600 − 460
    assert got[C.HH_GROCERIES].difference == Decimal("-140.00")
    assert got[C.HH_DINING].over == Decimal("180.00")  # 723 − 543
    assert got[C.HH_DINING].difference == Decimal("180.00")
    assert got[C.HH_LEISURE_TRAVEL].spent == Decimal("0.00")
    assert got[C.HH_LEISURE_TRAVEL].difference == -got[C.HH_LEISURE_TRAVEL].budget
    assert got[C.HH_TAXI].budget == Decimal("0.00")  # spent without an amount: over by all
    assert got[C.HH_TAXI].over == Decimal("12.00")
    assert got[C.HH_TAXI].difference == Decimal("12.00")


def test_judge_totals_sums_all_needs_and_wants() -> None:
    """Overall totals include every row (including uncategorized spending and zero-spent
    budgeted categories), while Needs and Wants sum only rows of their class."""
    budget = _saved()
    spent = {
        C.HH_RENT: Decimal("1500.00"),  # exact: 1500 / 1500
        C.HH_SUPERMARKET: Decimal("420.00"),  # under: 460 / 600 (-140)
        C.HH_BAKERY: Decimal("40.00"),
        C.HH_RESTAURANT: Decimal("723.00"),  # over: 723 / 543 (+180)
        C.HH_TAXI: Decimal("12.00"),  # unbudgeted want: 12 / 0 (+12)
        C.UNCATEGORIZED: Decimal("25.50"),  # no class: included in overall only
    }
    rows = FB.judge(budget, spent, {})
    totals = FB.judge_totals(rows)
    assert totals.need_spent == Decimal("1960.00")
    assert totals.need_budget == Decimal("2100.00")
    assert totals.need_difference == Decimal("-140.00")
    assert totals.want_spent == Decimal("735.00")
    assert totals.want_budget == Decimal("815.00")
    assert totals.want_difference == Decimal("-80.00")
    assert totals.spent == Decimal("2720.50")  # 1960 + 735 + 25.50 uncategorized
    assert totals.budget == Decimal("2915.00")  # includes zero-spent leisure/travel (272.00)
    assert totals.difference == Decimal("-194.50")

    # Over-budget case: spending exceeds total budget
    over_rows = FB.judge(
        budget,
        {
            **spent,
            C.HH_RESTAURANT: Decimal("1000.00"),
        },
        {},
    )
    over_totals = FB.judge_totals(over_rows)
    assert over_totals.spent == Decimal("2997.50")
    assert over_totals.budget == Decimal("2915.00")
    assert over_totals.difference == Decimal("82.50")
    assert over_totals.want_difference == Decimal("197.00")

    # All judgement rows include difference == spent - budget == -left
    for row in over_rows:
        assert row.difference == row.spent - row.budget == -row.left


def test_judge_totals_empty_and_zero_spent_category() -> None:
    empty = FB.judge_totals([])
    assert (
        empty.spent,
        empty.budget,
        empty.difference,
        empty.need_spent,
        empty.need_budget,
        empty.need_difference,
        empty.want_spent,
        empty.want_budget,
        empty.want_difference,
    ) == (Decimal("0.00"),) * 9

    budget = _saved()
    rows = FB.judge(budget, {}, {})
    totals = FB.judge_totals(rows)
    assert totals.spent == Decimal("0.00")
    assert totals.budget == Decimal("2915.00")
    assert totals.difference == Decimal("-2915.00")


def test_judge_and_totals_with_negative_spending_and_refund() -> None:
    """A refund exceeding spending in a budgeted category and an unbudgeted hh_refund both
    reduce spent and difference cleanly in judge() and judge_totals()."""
    budget = _saved()
    spent = {
        C.HH_GROCERIES: Decimal("-30.00"),  # refund > spending: budgeted 600.00 (need)
        C.HH_REFUND: Decimal("-45.50"),  # unbudgeted hh_refund (want, budget 0.00)
    }
    rows = FB.judge(budget, spent, {})
    by_key = {r.key: r for r in rows}
    groceries = by_key[C.HH_GROCERIES]
    assert (groceries.spent, groceries.budget, groceries.left, groceries.difference) == (
        Decimal("-30.00"),
        Decimal("600.00"),
        Decimal("630.00"),
        Decimal("-630.00"),
    )
    assert groceries.word is BudgetJudgementWord.ON_OR_UNDER
    assert groceries.over is None

    refund = by_key[C.HH_REFUND]
    assert refund.budget_class is BudgetClass.WANT
    assert (refund.spent, refund.budget, refund.left, refund.difference) == (
        Decimal("-45.50"),
        Decimal("0.00"),
        Decimal("45.50"),
        Decimal("-45.50"),
    )
    assert refund.word is BudgetJudgementWord.ON_OR_UNDER
    assert refund.over is None

    totals = FB.judge_totals(rows)
    assert totals.need_spent == Decimal("-30.00")
    assert totals.need_budget == Decimal("2100.00")
    assert totals.need_difference == Decimal("-2130.00")
    assert totals.want_spent == Decimal("-45.50")
    assert totals.want_budget == Decimal("815.00")
    assert totals.want_difference == Decimal("-860.50")
    assert totals.spent == Decimal("-75.50")
    assert totals.budget == Decimal("2915.00")
    assert totals.difference == Decimal("-2990.50")


def test_judgement_groups_sum_the_rows_per_class_and_group() -> None:
    """§7.50 1 (D648): the category panel's chips are the server's sums of the judgement rows
    of one class and group; a row without a class (Ohne Kategorie) is in no group."""
    from hausbuch.schemas.budget import BudgetJudgement
    from hausbuch.schemas.household import HouseholdGroup as G

    def row(key, group, cls, budget, spent):
        left = Decimal(budget) - Decimal(spent)
        return BudgetJudgement(
            key=key,
            group=group,
            budget_class=cls,
            budget=Decimal(budget),
            spent=Decimal(spent),
            left=left,
            word=BudgetJudgementWord.OVER if left < 0 else BudgetJudgementWord.ON_OR_UNDER,
            over=-left if left < 0 else None,
        )

    rows = [
        row(C.HH_TAXI, G.MOBILITY, BudgetClass.WANT, "20.00", "12.00"),
        row(C.HH_FUEL, G.MOBILITY, BudgetClass.WANT, "50.00", "90.00"),
        row(C.HH_PUBLIC_TRANSPORT, G.MOBILITY, BudgetClass.NEED, "49.00", "49.00"),
        row(C.UNCATEGORIZED, G.OTHER, None, "0.00", "7.00"),
    ]
    got = {(g.budget_class, g.group): g for g in FB.judge_groups(rows)}
    assert set(got) == {(BudgetClass.NEED, G.MOBILITY), (BudgetClass.WANT, G.MOBILITY)}
    want = got[(BudgetClass.WANT, G.MOBILITY)]
    assert (want.budget, want.spent, want.left) == (
        Decimal("70.00"),
        Decimal("102.00"),
        Decimal("-32.00"),
    )
    assert got[(BudgetClass.NEED, G.MOBILITY)].left == Decimal("0.00")


def test_saved_budget_reads_back_and_stays_out_of_an_old_dump() -> None:
    assert "budget" not in HouseholdLevers().model_dump(mode="json")
    levers = HouseholdLevers.model_validate({"budget": IDENTITY.cases[0].budget})
    again = HouseholdLevers.model_validate(levers.model_dump(mode="json"))
    assert again.budget == levers.budget
    assert again.budget.total == Decimal("2915.00")


@pytest.mark.parametrize("case", FIXED_WANTS.choice_cases, ids=lambda c: c.id)
def test_whole_cancels(case) -> None:
    """D322 amended 3 Dec 2026: a fixed want is cancelled whole or kept."""
    assert FB.whole_cancels(case.fixed, case.short) == case.expect


def test_the_plans_cut_meets_its_need_exactly() -> None:
    """§7.15 „The plan reads the proposal“ (4 Dec 2026; replaces review 3 Dec 2026 (C), where
    the plan's room of 58.77 in cents left the proposal 0.31 short, met within 1 €): income
    2,000, clothing 100.60, a subscription of 15.00 (a fixed want on the restaurant), groceries
    400.40, rent 1,000 (a fixed need), buffer 10 %. U = 1,000 + 15 + 101 + 400 = 1,516, the
    regular spending 1,516.00; clothing gives 101 − ⌈50.30⌉ = 50 and the subscription 15:
    regular − M = 65, the room 58 (g(58) = 64.46, g(59) = 65.57). Every whole extra up to it
    is met exactly by the proposal, without a tolerance and without cutting a need, and the
    budget it saves raises no „Budget prüfen“ for the need."""
    sub, rent = UUID(int=1), UUID(int=2)
    income, buffer = Decimal("2000.00"), Decimal("10")
    means = {
        C.HH_CLOTHING: Decimal("100.60"),
        C.HH_RESTAURANT: Decimal("15.00"),
        C.HH_GROCERIES: Decimal("400.40"),
        C.HH_RENT: Decimal("1000.00"),
    }
    fixed = (
        FB.Fixed(sub, "Abo", C.HH_RESTAURANT, BudgetClass.WANT, Decimal("15.00")),
        FB.Fixed(rent, "Miete", C.HH_RENT, BudgetClass.NEED, Decimal("1000.00")),
    )
    fixed = tuple(replace(f, mean=f.monthly) for f in fixed)
    basis = FB.Basis(fixed=fixed)
    regular = sum(means.values(), Decimal("0.00"))
    cats = basis.categories(means)
    room = FB.plan_room(regular, cats, fixed, buffer)
    assert room == Decimal("58.00")
    for e in range(1, int(room) + 1):
        got = FB.plan_cut(income, regular, cats, basis, Decimal(e), buffer)
        assert got is not None and got.goal_need is not None
        assert got.missing == 0 and got.saving >= got.goal_need, e
        assert all(
            c.amount == c.usual for c in got.categories if c.budget_class is BudgetClass.NEED
        )
        saved = FB.as_saved(got, "2026-12", income)
        assert FB.triggers(saved, fixed, income, got.goal_need) == [], e
    at_room = FB.plan_cut(income, regular, cats, basis, room, buffer)
    assert at_room is not None
    assert (at_room.goal_need, at_room.saving) == (Decimal("548.46"), Decimal("549.00"))
    assert [f.key for f in at_room.fixed if f.cancelled] == [sub]
    assert FB.plan_cut(income, regular, cats, basis, Decimal("0"), buffer) is None
    # „Budget prüfen“ compares in the budget's whole euros (review of PR #899): a need above
    # the saving by cents raises nothing, by a euro or more it does
    saved = FB.as_saved(at_room, "2026-12", income)
    assert FB.triggers(saved, fixed, income, at_room.saving + Decimal("0.99")) == []
    assert FB.triggers(saved, fixed, income, at_room.saving + Decimal("1.00")) != []
