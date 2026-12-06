"""Phase 10 §7.18 (b), (c), D330, D331: „Abos & Verträge“ counted as fixed and every cut listed
once, and „Behalten“ (keep) on any proposed cut. Fixture: tests/fixtures/phase10/budget_keep.yaml
(invented figures)."""

from decimal import Decimal

import fixture_models_phase10 as phase10
import pytest
from test_phase10_budget_proposal import _fixed

from hausbuch.rules.budget import fixed_budget as FB
from hausbuch.schemas.household import BudgetClass

KEEP = phase10.load("budget_keep")


def _cats(case, fixed):
    return FB.categories(case.means, fixed, {})


@pytest.mark.parametrize("case", KEEP.proposal_cases, ids=lambda c: c.id)
def test_proposal_with_keeps(case) -> None:
    fixed = _fixed(case.fixed)
    kept_cats, kept_fixed = frozenset(case.kept_categories), frozenset(case.kept_fixed)
    got = FB.propose(
        case.income,
        _cats(case, fixed),
        fixed,
        goal_need=case.goal_need,
        references={},
        cap_percent=Decimal("125"),
        kept_categories=kept_cats,
        kept_fixed=kept_fixed,
    )
    want = case.expect
    assert {c.key: c.amount for c in got.categories} == want.amounts
    assert (got.total, got.saving, got.missing) == (want.total, want.saving, want.missing)
    assert [f.key for f in got.fixed if f.cancelled] == want.cancelled
    cuts = [
        (c.key if c.fixed_key is None else None, c.fixed_key, c.before, c.after)
        for c in FB.cuts(got)
    ]
    assert cuts == [(c.key, c.fixed_key, c.before, c.after) for c in want.cuts]
    # a kept item is never cut, and is flagged
    assert not any(f.cancelled for f in got.fixed if f.key in kept_fixed)
    assert all(c.amount == c.usual for c in got.categories if c.key in kept_cats)
    assert {c.key for c in got.categories if c.kept} == kept_cats
    assert {f.key for f in got.fixed if f.kept} == kept_fixed


@pytest.mark.parametrize("case", KEEP.plan_cases, ids=lambda c: c.id)
def test_room_with_keeps(case) -> None:
    fixed = _fixed(case.fixed)
    regular = sum(case.means.values(), Decimal("0.00"))
    room = FB.plan_room(
        regular,
        _cats(case, fixed),
        fixed,
        case.buffer_percent,
        kept_categories=frozenset(case.kept_categories),
        kept_fixed=frozenset(case.kept_fixed),
    )
    assert room == case.expect.room
    assert FB.kept_missing(case.extra_needed, room) == case.expect.kept_missing
    # the basis carries the same keeps to the plan's cut (`plan_cut`, `basis_room`)
    basis = FB.Basis(
        fixed=tuple(fixed),
        kept_categories=frozenset(case.kept_categories),
        kept_fixed=frozenset(case.kept_fixed),
    )
    cats = basis.categories(case.means)
    assert FB.basis_room(regular, cats, basis, case.buffer_percent) == room
    cut = FB.plan_cut(case.income, regular, cats, basis, room, case.buffer_percent)
    assert cut is not None and cut.missing == 0
    assert not any(f.cancelled for f in cut.fixed if f.key in basis.kept_fixed)


@pytest.mark.parametrize("case", KEEP.answer_cases, ids=lambda c: c.id)
def test_the_newest_answer_counts(case) -> None:
    answers = [
        FB.KeepAnswer(
            keep=a.answer == "keep",
            category=a.category,
            series=None if a.series_key is None else (a.series_key, a.series_interval.value),
        )
        for a in case.answers
    ]
    cats, series = FB.keeps_in_force(answers)
    assert cats == frozenset(case.expect.categories)
    assert series == frozenset((k, i.value) for k, i in case.expect.series)


def test_a_kept_cut_in_a_saved_budget_raises_budget_pruefen() -> None:
    """§7.18 (c) 5: a saved own budget that cuts a kept item fires „Budget prüfen“ (`kept_cut`);
    an item it does not cut raises nothing."""
    case = KEEP.proposal_cases[1]  # Drei cancelled, dining and clothing cut
    fixed = _fixed(case.fixed)
    got = FB.propose(
        case.income,
        _cats(case, fixed),
        fixed,
        goal_need=case.goal_need,
        references={},
        cap_percent=Decimal("125"),
    )
    saved = FB.as_saved(got, "2027-01", case.income)
    drei = case.expect.cancelled[0]
    usual = {c.key: c.usual for c in got.categories}
    kinds = FB.triggers(
        saved,
        fixed,
        case.income,
        None,
        kept_categories={k: usual[k] for k in usual if k.value == "hh_clothing"},
        kept_fixed={drei},
    )
    assert [(t.kind.value, t.key, t.code and t.code.value) for t in kinds] == [
        ("kept_cut", None, "hh_clothing"),
        ("kept_cut", drei, None),
    ]
    assert FB.fingerprint(kinds) != FB.fingerprint(kinds[:1])
    untouched = FB.triggers(
        saved,
        fixed,
        case.income,
        None,
        kept_categories={k: usual[k] for k in usual if k.value == "hh_subscriptions"},
    )
    assert untouched == []
    # the subscriptions' variable rest is never cut (D330)
    assert all(
        c.amount == c.usual
        for c in got.categories
        if c.budget_class is BudgetClass.WANT and c.key.value == "hh_subscriptions"
    )


def test_the_subscriptions_rest_counts_as_fixed() -> None:
    """§7.18 (b): the group's spending that is no series moves to the fixed part, at least 0
    and at most the variable rest; another group's spending stays variable (invented)."""
    from types import SimpleNamespace as N

    from hausbuch.rules.budget.fixed import fixed_rest
    from hausbuch.schemas.allocation import AllocationCategory as C
    from hausbuch.schemas.household import HouseholdGroup as G

    codes = [
        N(group=G.SUBSCRIPTIONS, monthly=Decimal("50.00")),
        N(group=G.LEISURE_TRAVEL, monthly=Decimal("200.00")),
    ]
    fixed = [N(category=C.HH_SUBSCRIPTIONS, mean=Decimal("30.00"))]
    assert fixed_rest(codes, fixed, Decimal("220.00")) == Decimal("20.00")
    assert fixed_rest(codes, fixed, Decimal("10.00")) == Decimal("10.00")  # at most the rest
    over = [N(category=C.HH_SUBSCRIPTIONS, mean=Decimal("60.00"))]
    assert fixed_rest(codes, over, Decimal("220.00")) == Decimal("0.00")  # at least 0


def _proposal(case, kept_categories=frozenset(), kept_fixed=frozenset()):
    fixed = _fixed(case.fixed)
    return FB.propose(
        case.income,
        _cats(case, fixed),
        fixed,
        goal_need=case.goal_need,
        references={},
        cap_percent=Decimal("125"),
        kept_categories=kept_categories,
        kept_fixed=kept_fixed,
    )


def test_a_keep_names_the_cuts_that_pay_for_it() -> None:
    """Phase 10 §7.24 (b) 4, D358: the proposal with a keep against the one without it. Drei
    kept: Eins (25) and Zwei (15) cancelled instead; clothing kept: dining 145 → 118."""
    cases = {c.id: c for c in KEEP.proposal_cases}
    case = cases["a_kept_subscription_is_found_in_the_others"]
    drei = frozenset(case.kept_fixed)
    covers = FB.keep_covers(_proposal(case, kept_fixed=drei), _proposal(case))
    assert [(str(c.fixed_key)[-1], c.more) for c in covers] == [
        ("2", Decimal("25.00")),
        ("3", Decimal("15.00")),
    ]
    case = cases["a_kept_category_is_found_in_the_other_wants"]
    kept = frozenset(case.kept_categories)
    covers = FB.keep_covers(_proposal(case, kept_categories=kept), _proposal(case))
    assert [(c.key.value, c.fixed_key, c.more) for c in covers] == [
        ("hh_dining", None, Decimal("27.00"))
    ]
