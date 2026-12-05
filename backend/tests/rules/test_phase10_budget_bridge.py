"""Phase 10 §7.18 (d), D332 (Q-O203 „A“, Luis 5 Dec 2026): the budget's saving and the goal
plan's monthly amount as one figure, two chains of server figures that close to the cent.
Fixture: tests/fixtures/phase10/budget_bridge.yaml (invented figures)."""

from decimal import Decimal

import fixture_models_phase10 as phase10
import pytest
from test_phase10_budget_proposal import _fixed

from hausbuch.rules.budget import fixed_budget as FB
from hausbuch.rules.goal import path as PA

BRIDGE = phase10.load("budget_bridge")


@pytest.mark.parametrize("case", BRIDGE.cases, ids=lambda c: c.id)
def test_both_chains_close(case) -> None:
    fixed = _fixed(case.fixed)
    cats = FB.categories(case.means, fixed, {})
    regular = sum(case.means.values(), Decimal("0.00"))
    need = FB.saving_needed(case.income, regular, case.extra, case.buffer_percent)
    want = case.expect
    assert need == want.need
    proposal = FB.propose(
        case.income, cats, fixed, goal_need=need, references={}, cap_percent=Decimal("125")
    )
    assert {c.key: c.amount for c in proposal.categories} == want.amounts
    assert [f.key for f in proposal.fixed if f.cancelled] == want.cancelled
    assert proposal.total == want.total
    anlegbar = PA.anlegbar_of(case.income, regular, case.rental_cash, case.buffer_percent)
    one = FB.budget_bridge(
        proposal.saving, case.rental_cash, case.buffer_percent, anlegbar, case.extra, "proposal"
    )
    assert one.model_dump(exclude={"source"}) == want.budget_bridge.model_dump()
    # X ≥ 0 for the proposal: its saving is at least the need (§7.18 (d) 1)
    assert one.extra_saving >= 0
    two = FB.cuts_bridge(proposal, cats, fixed, regular, case.extra, case.buffer_percent)
    assert two is not None
    assert two.model_dump() == want.cuts_bridge.model_dump()
    # the cuts are Σ of the cuts list (§7.18 (b))
    assert two.cuts == sum((c.before - c.after for c in FB.cuts(proposal)), Decimal("0.00"))


def test_without_a_need_no_cuts_bridge() -> None:
    case = BRIDGE.cases[0]
    fixed = _fixed(case.fixed)
    cats = FB.categories(case.means, fixed, {})
    regular = sum(case.means.values(), Decimal("0.00"))
    proposal = FB.propose(
        case.income, cats, fixed, goal_need=None, references={}, cap_percent=Decimal("125")
    )
    assert FB.cuts_bridge(proposal, cats, fixed, regular, Decimal("0"), Decimal("10")) is None
    # a regular spending that is not the means' Σ cannot be named in parts: no bridge
    need = FB.saving_needed(case.income, regular, case.extra, case.buffer_percent)
    cut = FB.propose(
        case.income, cats, fixed, goal_need=need, references={}, cap_percent=Decimal("125")
    )
    off = regular + Decimal("0.01")
    assert FB.cuts_bridge(cut, cats, fixed, off, case.extra, case.buffer_percent) is None
