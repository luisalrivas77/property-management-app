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
from hausbuch.rules.goal import path as PA
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.budget import (
    BudgetCheckKey,
    BudgetJudgementWord,
    BudgetMarkColour,
    BudgetTargets,
)
from hausbuch.schemas.household import BudgetClass
from hausbuch.schemas.plan import HouseholdLevers, OneOff, SavedBudget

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
    assert got[C.HH_GROCERIES].left == Decimal("140.00")  # 600 − 460
    assert got[C.HH_DINING].over == Decimal("180.00")  # 723 − 543
    assert got[C.HH_SUBSCRIPTIONS].spent == Decimal("0.00")
    assert got[C.HH_TAXI].budget == Decimal("0.00")  # spent without an amount: over by all
    assert got[C.HH_TAXI].over == Decimal("12.00")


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


@pytest.mark.parametrize("case", FIXED_WANTS.path_cases, ids=lambda c: c.id)
def test_the_path_counts_a_fixed_want_whole(case) -> None:
    """rules/goal/path.py item 5: the room keeps nothing of a fixed want; the cut cancels it
    whole after the variable rests, by the budget's own choice."""
    fixed = [
        PA.FixedWant(key=f.key, code=f.code, monthly=f.monthly, mean=f.mean) for f in case.fixed
    ]
    kept = PA.wants_kept(case.wants_net, case.wants, case.wants_net, None, fixed)
    assert kept == case.expect_kept
    cuts, cancelled = PA.whole_cuts(
        case.wants, PA.cuttable(case.wants_net, kept), case.extra, case.buffer_percent, fixed
    )
    assert cuts == case.expect_cuts
    assert cancelled == case.expect_cancelled
    assert (
        PA.wants_cuts(
            case.wants, PA.cuttable(case.wants_net, kept), case.extra, case.buffer_percent, fixed
        )
        == case.expect_cuts
    )


def test_a_gap_below_a_euro_from_whole_euros_is_met() -> None:
    """Review 3 Dec 2026 (C): step 2 of the goal's plan (its extra the whole room, cut in cents,
    half of a want's mean to the cent) against the proposal's whole euros (a want down to
    ⌈mean / 2⌉). Income 2,000, clothing 100.60, a subscription of 15.00 (a fixed want),
    groceries 400.40, rent 1,000 (a fixed need), buffer 10 %: the room is 58.77, the need
    549.31, the proposal (clothing 51, the subscription cancelled) saves 549, 0.31 short. Met,
    so adopting writes it (services.fixed_budget `path_budget`); 1 € short is not."""
    sub, rent = UUID(int=1), UUID(int=2)
    income, buffer = Decimal("2000.00"), Decimal("10")
    means = {
        C.HH_CLOTHING: Decimal("100.60"),
        C.HH_RESTAURANT: Decimal("15.00"),
        C.HH_GROCERIES: Decimal("400.40"),
        C.HH_RENT: Decimal("1000.00"),
    }
    classes = {c: FB.class_of(c, {}) for c in means}
    fixed = (
        FB.Fixed(sub, "Abo", C.HH_RESTAURANT, BudgetClass.WANT, means[C.HH_RESTAURANT]),
        FB.Fixed(rent, "Miete", C.HH_RENT, BudgetClass.NEED, means[C.HH_RENT]),
    )
    fixed = tuple(replace(f, mean=f.monthly) for f in fixed)
    regular = sum(means.values(), Decimal("0.00"))
    wants = {c: m for c, m in means.items() if classes[c] is BudgetClass.WANT}
    net = sum(wants.values(), Decimal("0.00"))
    fw = (
        PA.FixedWant(
            key=sub, code=C.HH_RESTAURANT, monthly=Decimal("15.00"), mean=Decimal("15.00")
        ),
    )
    ceiling = PA.ceiling_of(
        income, regular, Decimal("0.00"), Decimal("0.00"), wants, net, None, buffer, fw
    )
    room = PA.room_of(ceiling, PA.anlegbar_of(income, regular, Decimal("0.00"), buffer))
    assert room == Decimal("58.77")
    need = FB.saving_needed(income, regular, room, buffer)
    got = FB.propose(
        income,
        FB.categories(means, fixed, {}),
        fixed,
        goal_need=need,
        references={},
        cap_percent=Decimal("120"),
    )
    assert (need, got.saving, got.missing) == (
        Decimal("549.31"),
        Decimal("549.00"),
        Decimal("0.31"),
    )
    assert FB.meets(need, got.saving) and got.missing < FB.ROUNDING_GAP
    assert not FB.meets(need, got.saving - Decimal("0.69"))  # 1.00 short
