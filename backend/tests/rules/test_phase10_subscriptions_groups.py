"""Phase 10 §7.55 1, 2 (D658, D659, 13 Dec 2026): „Abos & Verträge“ is no group any more, its
catch-all `hh_subscriptions` is retired, and what a saved lever named before still reads the same.
Invented figures, worked by hand."""

from decimal import Decimal

import pytest

from hausbuch.ai.requests import HOUSEHOLD_MODEL_CODES
from hausbuch.rules.budget import fixed_budget as FB
from hausbuch.rules.household.taxonomy import (
    CATCH_ALL,
    FALLBACK,
    FORMER_MEMBERS,
    HOUSEHOLD_SPENDING,
    RETIRED,
    TAXONOMY,
    fallback_of,
    resort_targets,
)
from hausbuch.rules.plan import spending as SP
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.household import BudgetClass
from hausbuch.schemas.household import HouseholdGroup as G
from hausbuch.schemas.plan import SavedBudget, SpendingChange

D = Decimal
MEDIA = {C.HH_STREAMING, C.HH_PAY_TV, C.HH_MUSIC_AUDIO, C.HH_GAMING, C.HH_NEWS}
DIGITAL = {C.HH_SOFTWARE, C.HH_CLOUD, C.HH_SUBSCRIPTIONS}


def test_the_groups() -> None:
    assert {c for c, row in TAXONOMY.items() if row.group is G.MEDIA} == MEDIA
    assert {c for c, row in TAXONOMY.items() if row.group is G.DIGITAL} == DIGITAL
    assert TAXONOMY[C.HH_MEMBERSHIPS].group is G.LEISURE_TRAVEL
    assert all(TAXONOMY[c].budget_class is BudgetClass.WANT for c in MEDIA | DIGITAL)
    assert "subscriptions" not in {g.value for g in G}
    assert (FALLBACK[G.MEDIA], FALLBACK[G.DIGITAL]) == (C.HH_STREAMING, C.HH_SOFTWARE)
    assert fallback_of(C.HH_GAMING) is C.HH_STREAMING
    assert fallback_of(C.HH_SUBSCRIPTIONS) is C.HH_SOFTWARE


def test_the_retired_code_is_re_sorted_and_no_longer_offered() -> None:
    assert {C.HH_SUBSCRIPTIONS} == RETIRED
    assert C.HH_SUBSCRIPTIONS in CATCH_ALL
    # Streaming and „Software & KI“ stand for their groups but are no catch-all
    assert not {C.HH_STREAMING, C.HH_SOFTWARE} & CATCH_ALL
    assert resort_targets(C.HH_STREAMING) == frozenset()
    targets = resort_targets(C.HH_SUBSCRIPTIONS)
    assert C.HH_SUBSCRIPTIONS not in targets and C.HH_SUBSCRIPTIONS not in HOUSEHOLD_SPENDING
    assert {C.HH_STREAMING, C.HH_SOFTWARE, C.HH_MEMBERSHIPS} <= targets
    assert C.HH_SUBSCRIPTIONS not in resort_targets(C.HH_OTHER)
    assert C.HH_SUBSCRIPTIONS not in HOUSEHOLD_MODEL_CODES
    assert C.HH_SUBSCRIPTIONS not in SP.addable({}, [], set())


def test_budget_categories_follow_the_new_groups() -> None:
    o = {}
    assert FB.category_of(C.HH_GAMING, o) is C.HH_STREAMING
    assert FB.category_of(C.HH_CLOUD, o) is C.HH_SOFTWARE
    assert FB.category_of(C.HH_SUBSCRIPTIONS, o) is C.HH_SOFTWARE
    assert FB.category_of(C.HH_MEMBERSHIPS, o) is C.HH_LEISURE_TRAVEL
    # a saved budget's retired line still stands for every code it stood for
    for code in FORMER_MEMBERS[C.HH_SUBSCRIPTIONS]:
        assert FB.category_of(code, o, retired=RETIRED) is C.HH_SUBSCRIPTIONS
    # a code moved to the other class kept its own line before D658, and still does
    moved = {C.HH_SOFTWARE: BudgetClass.NEED}
    assert FB.category_of(C.HH_SOFTWARE, moved, retired=RETIRED) is C.HH_SOFTWARE


def _budget(amounts: dict[C, str]) -> SavedBudget:
    return SavedBudget(amounts={k: D(v) for k, v in amounts.items()}, from_month="2027-01")


MEANS = {
    C.HH_RESTAURANT: D("100.00"),
    C.HH_STREAMING: D("20.00"),
    C.HH_GAMING: D("8.00"),
    C.HH_SOFTWARE: D("10.00"),
    C.HH_SUBSCRIPTIONS: D("4.00"),
    C.HH_MEMBERSHIPS: D("5.00"),
    C.HH_OUTINGS: D("30.00"),
}


def test_a_budget_saved_with_abos_counts_as_it_did() -> None:
    """D658: a budget saved with one line for „Abos & Verträge“ covers streaming, gaming,
    software, the old catch-all and the memberships as before; Freizeit, which it holds no
    line for, counts at its usual month without the memberships (30, as before D658), so the
    walk's planned spending (Σ + the unlined) does not move."""
    old = _budget({"hh_dining": "100.00", "hh_subscriptions": "40.00"})
    assert FB.unlined(old, MEANS, {}) == {C.HH_LEISURE_TRAVEL: D("30.00")}
    assert FB.saved_line_keys(old, {}) == {C.HH_DINING, C.HH_SUBSCRIPTIONS}
    gaming = SpendingChange(code=C.HH_GAMING, monthly=D("0.00"), from_month="2027-02")
    keys = FB.saved_line_keys(old, {})
    assert FB.on_line(gaming, keys, "2027-01", {}) is C.HH_SUBSCRIPTIONS
    # a budget saved after D658 has the new lines; the memberships count with Freizeit
    new = _budget({"hh_dining": "100.00", "hh_streaming": "28.00", "hh_software": "14.00"})
    assert FB.unlined(new, MEANS, {}) == {C.HH_LEISURE_TRAVEL: D("35.00")}
    assert FB.on_line(gaming, FB.saved_line_keys(new, {}), "2027-01", {}) is C.HH_STREAMING


def test_a_change_of_the_retired_code_plans_what_it_planned() -> None:
    assert SP.members(C.HH_SUBSCRIPTIONS) == FORMER_MEMBERS[C.HH_SUBSCRIPTIONS]
    assert SP.members(C.HH_STREAMING) == MEDIA
    assert SP.members(C.HH_SOFTWARE) == DIGITAL
    old = SpendingChange(code=C.HH_SUBSCRIPTIONS, monthly=D("10.00"), from_month="2027-01")
    beside = SpendingChange(code=C.HH_GAMING, monthly=D("5.00"), from_month="2027-01")
    assert SP.refused_together([old, beside]) is not None  # as before D658


@pytest.mark.parametrize("code", sorted(MEDIA | {C.HH_SOFTWARE, C.HH_CLOUD}, key=str))
def test_the_former_subscriptions_are_wants_cut_like_any_other(code) -> None:
    """D659: a category of the former Abos & Verträge gives down to ⌈its mean ÷ 2⌉."""
    key = FB.category_of(code, {})
    (cat,) = FB.categories({code: D("12.00")}, (), {})
    assert cat.key is key
    assert (cat.usual, FB._want_floor(cat)) == (12, 6)


def test_a_budget_saved_on_the_retired_code_judges_the_former_group_against_it() -> None:
    """A saved budget's monthly judgement (D326): the month's streaming, software and
    membership spending counts against the old „Abos & Verträge“ amount, not against 0 in
    their new groups, until the budget is saved again; a new budget judges each on its own."""
    spent = {C.HH_STREAMING: D("12"), C.HH_SOFTWARE: D("10"), C.HH_MEMBERSHIPS: D("5")}
    old = FB.judge(_budget({C.HH_SUBSCRIPTIONS: "30", C.HH_GROCERIES: "300"}), spent, {})
    assert [(r.key, r.budget, r.spent) for r in old] == [
        (C.HH_GROCERIES, D("300"), D("0")),
        (C.HH_SUBSCRIPTIONS, D("30"), D("27")),
    ]
    new = FB.judge(_budget({C.HH_STREAMING: "12", C.HH_GROCERIES: "300"}), spent, {})
    assert {r.key for r in new} == {
        C.HH_GROCERIES,
        C.HH_STREAMING,
        C.HH_SOFTWARE,
        C.HH_LEISURE_TRAVEL,
    }
