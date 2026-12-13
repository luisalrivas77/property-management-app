"""Phase 10 §7.55 (D658), the review of slice 6b (decisions A and B, 13 Dec 2026), on the
database: a budget saved before D658 with one line for „Abos & Verträge“ (hh_subscriptions)
is written on its own keys by Durchspielen's preview and save and by „Als Budget übernehmen“,
never with today's Streaming and „Software & KI“ lines beside the old one (decision B); a pair
of spending changes D658 newly put in one group is refused on save, and a row stored with one
still loads (decision A). The world is tests/db/test_fixed_budget.py's (rows INVENTED, round
values) with streaming of 10, 12 and 14 € (the series rules find a fixed payment of 14 € a
month on it, so its variable part is 0) and software of 5, 6 and 7 € (variable, mean 6 €), at
different payees."""

from datetime import date
from decimal import Decimal

import pytest
from db.matching_support import World
from db.test_fixed_budget import (
    BAKERIES,
    _above_target_at_once,  # noqa: F401  (autouse fixture)
)
from db.test_goal_path import _save
from db.test_goal_tracking import _follow, _series
from db.test_household_goal import _goal
from db.test_plan_inputs import _projected
from db.test_services_health import _book
from db.test_services_health_snapshots import NOW, TODAY

from hausbuch.rules.errors import (
    HOUSEHOLD_SCENARIO_BUDGET_INVALID,
    HOUSEHOLD_SCENARIO_SPENDING_INVALID,
)
from hausbuch.rules.plan import spending as SP
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.household_play import PlayDraft, PlaySave
from hausbuch.schemas.plan import HouseholdScenarioCreate, SpendingChange
from hausbuch.services import fixed_budget as service
from hausbuch.services import household_play, household_scenarios, plan_inputs
from hausbuch.services.errors import RuleViolationError

pytestmark = pytest.mark.db

EUR = Decimal
STREAMING = ((1, "-10.00", "Stream A"), (2, "-12.00", "Stream B"), (3, "-14.00", "Stream C"))
SOFTWARE = ((1, "-5.00", "Soft A"), (2, "-6.00", "Soft B"), (3, "-7.00", "Soft C"))
LEGACY = {C.HH_GROCERIES: EUR("30.00"), C.HH_DINING: EUR("0.00"), C.HH_SUBSCRIPTIONS: EUR("6.00")}


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    """tests/db/test_fixed_budget.py's world with the streaming and the software."""
    w = World(app_engine, fresh_workspaces[0], now=NOW)
    _, private = _projected(w, groceries=True)
    for month, amount, name in BAKERIES:
        _book(w, private.line(date(2027, month, 12), amount, name=name), amount, C.HH_BAKERY)
    for month, amount, name in STREAMING:
        _book(w, private.line(date(2027, month, 14), amount, name=name), amount, C.HH_STREAMING)
    for month, amount, name in SOFTWARE:
        _book(w, private.line(date(2027, month, 15), amount, name=name), amount, C.HH_SOFTWARE)
    _series(w)
    _follow(w, None, goal=_goal("100000.00"))
    _legacy_budget(w)
    return w


def _legacy_budget(w: World) -> None:
    """The budget as a save before D658 wrote it: one hh_subscriptions line, no Streaming or
    „Software & KI“ line (written as services.fixed_budget writes a budget)."""
    plan_inputs.clear()
    row = w.query(household_scenarios.default_scenario)

    def write(ctx):
        inputs = plan_inputs.PlanInputs(ctx.conn, TODAY)
        r = service.budget_reads(ctx.conn, TODAY, row, inputs, goal=False)
        budget = service.saved_from(r, LEGACY, "2027-04")
        data = HouseholdScenarioCreate(
            name=row.name,
            is_default=True,
            supersedes_id=row.id,
            levers=row.levers.model_copy(update={"budget": budget}),
        )
        return household_scenarios.create_scenario(ctx, data, budget=True)

    saved = w.cmd(write).levers.budget
    assert C.HH_SUBSCRIPTIONS in saved.amounts
    assert not {C.HH_STREAMING, C.HH_SOFTWARE} & set(saved.amounts)
    plan_inputs.clear()


def _read(w: World):
    return w.query(service.fixed_budget, TODAY, None, None)


def _play_start(view) -> dict[C, Decimal]:
    """The body frontend/src/components/householdPlayDraft.tsx `playStart` builds: every
    proposal category but those the saved legacy line covers, at its saved amount or usual
    month, then every saved line the proposal does not list."""
    saved = view.saved
    amounts = {
        c.key: saved.amounts.get(c.key, c.usual)
        for c in view.proposal.categories
        if c.key not in saved.covered
    }
    for key, value in saved.amounts.items():
        amounts.setdefault(key, value)
    return amounts


def _draft(w: World, amounts) -> dict:
    row = w.query(household_scenarios.default_scenario)
    return {
        "amounts": amounts,
        "income_changes": row.levers.income_changes,
        "one_offs": row.levers.one_offs,
    }


def test_the_view_says_which_categories_the_legacy_line_covers(world):
    view = _read(world)
    assert view.saved.covered == [C.HH_SOFTWARE, C.HH_STREAMING]
    keys = {c.key for c in view.proposal.categories}
    assert {C.HH_STREAMING, C.HH_SOFTWARE} <= keys  # today's proposal, on today's keys


def test_durchspielen_previews_and_saves_a_moved_amount_on_the_legacy_keys(world):
    view = _read(world)
    before = view.saved
    amounts = _play_start(view)
    amounts[C.HH_GROCERIES] = EUR("20.00")  # one amount moved
    got = world.query(household_play.preview, TODAY, PlayDraft(**_draft(world, amounts)))
    assert got.budget is not None and got.budget_before is not None
    assert got.budget.total == got.budget_before.total - EUR("10.00")
    assert [(c.key, c.difference) for c in got.changes] == [(C.HH_GROCERIES, EUR("-10.00"))]
    row = world.cmd(household_play.save, PlaySave(**_draft(world, amounts)))
    saved = row.levers.budget
    assert saved.amounts[C.HH_SUBSCRIPTIONS] == EUR("6.00")
    assert not {C.HH_STREAMING, C.HH_SOFTWARE} & set(saved.amounts)
    assert saved.total == before.total - EUR("10.00")


def test_durchspielen_moves_the_legacy_line_itself(world):
    view = _read(world)
    amounts = _play_start(view)
    amounts[C.HH_SUBSCRIPTIONS] = EUR("9.00")  # the legacy line, 6 → 9
    got = world.query(household_play.preview, TODAY, PlayDraft(**_draft(world, amounts)))
    assert got.budget.total == got.budget_before.total + EUR("3.00")
    assert [(c.key, c.difference) for c in got.changes] == [(C.HH_SUBSCRIPTIONS, EUR("3.00"))]


def test_a_draft_with_todays_keys_beside_the_legacy_line_is_refused(world):
    view = _read(world)
    amounts = _play_start(view)
    amounts[C.HH_STREAMING] = EUR("12.00")  # the old screen sent every proposal key
    with pytest.raises(RuleViolationError) as refused:
        world.query(household_play.preview, TODAY, PlayDraft(**_draft(world, amounts)))
    assert list(refused.value.codes) == [HOUSEHOLD_SCENARIO_BUDGET_INVALID]
    assert "hh_streaming" in str(refused.value)


def test_als_budget_uebernehmen_keeps_the_legacy_line_and_folds_only_the_change(world):
    """The total is the saved total + the folded change only: a lasting gaming change of 4 €
    lands on the legacy line, which becomes the change's implied month (gaming's 4 + the
    streaming payment's 14 the budget keeps + software's 6 = 24) less that kept payment: 10
    (it was 6, its usual month). No other line moves, no line of today's keys is added."""
    before = _read(world).saved
    gaming = SpendingChange(code=C.HH_GAMING, monthly=EUR("4.00"), from_month="2027-04")
    _save(world, spending_changes=[gaming])
    row = world.cmd(service.adopt_changes)
    budget = row.levers.budget
    assert budget.amounts == {**before.amounts, C.HH_SUBSCRIPTIONS: EUR("10.00")}
    assert [(f.key, f.monthly, f.cancelled) for f in budget.fixed] == [
        (f.key, f.monthly, f.cancelled) for f in before.fixed
    ]
    assert budget.total == before.total + EUR("4.00")  # the folded change, nothing else
    assert row.levers.spending_changes == []


def test_a_pair_d658_put_in_one_group_is_refused_on_save_and_a_stored_one_loads(world, monkeypatch):
    """Decision A: Streaming beside Gaming is refused on save (household_scenario
    .spending_invalid); a row stored with the pair (written here as before D658, the check
    switched off) loads, and a save carrying it unaltered is not refused."""
    streaming = SpendingChange(code=C.HH_STREAMING, monthly=EUR("10.00"), from_month="2027-04")
    gaming = SpendingChange(code=C.HH_GAMING, monthly=EUR("2.00"), from_month="2027-04")
    with pytest.raises(RuleViolationError) as refused:
        _save(world, spending_changes=[streaming, gaming])
    assert list(refused.value.codes) == [HOUSEHOLD_SCENARIO_SPENDING_INVALID]
    with monkeypatch.context() as m:
        m.setattr(SP, "refused_together", lambda *a, **k: None)
        _save(world, spending_changes=[streaming, gaming])
    row = world.query(household_scenarios.default_scenario)  # loads
    assert [c.code for c in row.levers.spending_changes] == [C.HH_STREAMING, C.HH_GAMING]
    row = _save(world, buffer_percent=row.levers.buffer_percent + 1)
    assert [c.code for c in row.levers.spending_changes] == [C.HH_STREAMING, C.HH_GAMING]
