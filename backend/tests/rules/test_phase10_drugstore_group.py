"""Phase 10 §7.60 (D671, 14 Dec 2026): Drogerie leaves Lebensmittel for a group of its own,
„Drogerie“ (`drugstore`), one code like the groups of migration 0029, so no fallback and no
catch-all; Friseur & Körperpflege stays as it is. A budget saved before is split once
(services.budget_split, tests/db/test_fixed_budget_drugstore.py); after that a budget without a
Drogerie line is one with the drugstore unlined, nothing more."""

from decimal import Decimal

from hausbuch.rules.budget import fixed_budget as FB
from hausbuch.rules.health.one_offs import EVERYDAY_CODES
from hausbuch.rules.household.taxonomy import (
    BULK_CONFIRMABLE,
    CATCH_ALL,
    FALLBACK,
    HOUSEHOLD_SPENDING,
    TAXONOMY,
    fallback_of,
)
from hausbuch.rules.plan import spending as SP
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.household import BudgetClass
from hausbuch.schemas.household import HouseholdGroup as G
from hausbuch.schemas.plan import SavedBudget, SpendingChange

D = Decimal


def _codes(group: G) -> set[C]:
    return {c for c, row in TAXONOMY.items() if row.group is group}


def test_the_groups() -> None:
    assert _codes(G.DRUGSTORE) == {C.HH_DRUGSTORE}
    assert _codes(G.GROCERIES) == {C.HH_SUPERMARKET, C.HH_BAKERY, C.HH_GROCERIES}
    assert _codes(G.PERSONAL_CARE) == {C.HH_PERSONAL_CARE}  # unchanged
    assert G.DRUGSTORE.value == "drugstore"  # the screens name a one-code group by its code
    row = TAXONOMY[C.HH_DRUGSTORE]
    assert row.budget_class is BudgetClass.NEED and not row.one_off


def test_a_group_of_one_code_has_no_fallback_and_no_catch_all() -> None:
    assert G.DRUGSTORE not in FALLBACK and FALLBACK[G.GROCERIES] is C.HH_GROCERIES
    assert fallback_of(C.HH_DRUGSTORE) is None
    assert C.HH_DRUGSTORE not in CATCH_ALL
    assert C.HH_DRUGSTORE in HOUSEHOLD_SPENDING  # a catch-all's line may be re-sorted into it
    assert C.HH_DRUGSTORE in BULK_CONFIRMABLE and C.HH_DRUGSTORE in EVERYDAY_CODES
    assert SP.group_code(G.DRUGSTORE) is C.HH_DRUGSTORE


def test_lebensmittel_no_longer_stands_for_the_drugstore() -> None:
    assert C.HH_DRUGSTORE not in SP.members(C.HH_GROCERIES, frozenset())
    assert SP.members(C.HH_DRUGSTORE, frozenset()) == {C.HH_DRUGSTORE}
    groceries = SpendingChange(code=C.HH_GROCERIES, monthly=D("100.00"), from_month="2027-04")
    drugstore = SpendingChange(code=C.HH_DRUGSTORE, monthly=D("30.00"), from_month="2027-04")
    assert SP.refused_together([groceries, drugstore]) is None
    means = {C.HH_SUPERMARKET: D("90.00"), C.HH_DRUGSTORE: D("30.00")}
    assert SP.mean_of(C.HH_GROCERIES, means) == D("90.00")


def test_budget_categories() -> None:
    o: dict = {}
    assert FB.category_of(C.HH_DRUGSTORE, o) is C.HH_DRUGSTORE
    assert FB.category_of(C.HH_SUPERMARKET, o) is C.HH_GROCERIES
    assert FB.category_of(C.HH_PERSONAL_CARE, o) is C.HH_PERSONAL_CARE


def test_a_budget_without_a_drogerie_line_counts_the_drugstore_at_its_usual_month() -> None:
    """The review's case (D671): a budget on today's keys holding no Drogerie line (saved in a
    window without drugstore spending); later the drugstore and clothing spend 40 € a month
    each. Both are categories with spending and no line, counted at their usual month (review
    3 Dec 2026), so the plan's spending is 400 + 100 + 40 + 40 = 580."""
    budget = SavedBudget(
        amounts={C.HH_GROCERIES: D("400.00"), C.HH_DINING: D("100.00")},
        fixed=[],
        from_month="2027-04",
    )
    means = {
        C.HH_SUPERMARKET: D("400.00"),
        C.HH_RESTAURANT: D("100.00"),
        C.HH_DRUGSTORE: D("40.00"),
        C.HH_CLOTHING: D("40.00"),
    }
    unlined = FB.unlined(budget, means, {})
    assert unlined == {C.HH_DRUGSTORE: D("40.00"), C.HH_CLOTHING: D("40.00")}
    assert budget.total + sum(unlined.values()) == D("580.00")
    assert FB.retired_in(budget.amounts) == frozenset()  # no legacy reading (D671 as built)
