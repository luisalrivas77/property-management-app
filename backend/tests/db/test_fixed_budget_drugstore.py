"""Phase 10 §7.60 (D671, 14 Dec 2026), on the database: Drogerie leaves Lebensmittel for a group
of its own, so a budget saved before D671 holds one Lebensmittel line (hh_groceries) sized with
the drugstore's spending and no Drogerie line. Luis's decision of the same day: split it once
(services.budget_split, `hausbuch budget-split-drugstore`), Drogerie = min(the drugstore's usual
month, the Lebensmittel amount) taken out of the Lebensmittel line, a new row superseding the
old one, total and planned saving unchanged. After the split the plan, the goal and
Durchspielen count the drugstore once; a budget without a Drogerie line is one with the
drugstore unlined, counted at its usual month as any category (review 3 Dec 2026). The world is
tests/db/test_fixed_budget.py's (rows INVENTED, round values) with a drugstore of 20, 30 and
40 € (mean 30 €, variable)."""

import re
from datetime import date
from decimal import Decimal

import pytest
from db.matching_support import World
from db.test_cli_evals_report import _owner_url
from db.test_fixed_budget import (
    BAKERIES,
    _above_target_at_once,  # noqa: F401  (autouse fixture)
)
from db.test_goal_path import _answer
from db.test_goal_tracking import _follow, _series
from db.test_household_goal import _goal
from db.test_plan_inputs import _projected
from db.test_services_health import _book
from db.test_services_health_snapshots import NOW, TODAY, _April

from hausbuch import cli
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.household_play import PlaySave
from hausbuch.schemas.plan import FixedBudgetSave, HouseholdScenarioCreate, SavedBudget
from hausbuch.services import fixed_budget as service
from hausbuch.services import household_play, household_scenarios, plan_inputs
from hausbuch.services import plan as plan_service
from hausbuch.services.budget_split import split_drugstore

pytestmark = pytest.mark.db

EUR = Decimal
DRUGSTORE = ((1, "-20.00", "Drogerie A"), (2, "-30.00", "Drogerie B"), (3, "-40.00", "Drogerie C"))
CLOTHES = ((1, "-30.00", "Mode A"), (2, "-40.00", "Mode B"), (3, "-50.00", "Mode C"))
# Before D671 Lebensmittel was one line for groceries, bakery and drugstore
LEGACY = {C.HH_GROCERIES: EUR("160.00"), C.HH_DINING: EUR("300.00")}


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    """tests/db/test_fixed_budget.py's world with the drugstore, clothing and a goal; no
    budget yet."""
    w = World(app_engine, fresh_workspaces[0], now=NOW)
    _, private = _projected(w, groceries=True)
    for month, amount, name in BAKERIES:
        _book(w, private.line(date(2027, month, 12), amount, name=name), amount, C.HH_BAKERY)
    for month, amount, name in DRUGSTORE:
        _book(w, private.line(date(2027, month, 16), amount, name=name), amount, C.HH_DRUGSTORE)
    for month, amount, name in CLOTHES:
        _book(w, private.line(date(2027, month, 20), amount, name=name), amount, C.HH_CLOTHING)
    _series(w)
    _follow(w, None, goal=_goal("100000.00"))
    plan_inputs.clear()
    return w


def _write_budget(w: World, budget: SavedBudget) -> None:
    """A budget row as a save writes it (services.household_scenarios as a budget writer)."""
    row = w.query(household_scenarios.default_scenario)
    data = HouseholdScenarioCreate(
        name=row.name,
        is_default=True,
        supersedes_id=row.id,
        levers=row.levers.model_copy(update={"budget": budget}),
    )
    w.cmd(household_scenarios.create_scenario, data, budget=True)
    plan_inputs.clear()


def _legacy_budget(w: World) -> SavedBudget:
    """The budget as a save before D671 wrote it: a Lebensmittel line, no Drogerie line.
    Today's saved_from adds the Drogerie line at its usual month, so it is taken out again."""
    row = w.query(household_scenarios.default_scenario)

    def written(conn):
        r = service.budget_reads(conn, TODAY, row, plan_inputs.PlanInputs(conn, TODAY), goal=False)
        budget = service.saved_from(r, LEGACY, "2027-04")
        amounts = {k: v for k, v in budget.amounts.items() if k is not C.HH_DRUGSTORE}
        budget = budget.model_copy(update={"amounts": amounts})
        return budget.model_copy(update={"saving_at_save": r.income - budget.total})

    budget = w.query(written)
    _write_budget(w, budget)
    return budget


def _saved(w: World) -> SavedBudget:
    return w.query(household_scenarios.default_scenario).levers.budget


def _rows(w: World) -> int:
    return len(w.query(lambda c: household_scenarios.list_scenarios(c, include_history=True)))


def _planned(w: World) -> Decimal:
    """The plan's regular spending in the budget's first month (GET /household-plan's rates:
    the saved budget's total plus every category with spending and no line, D321)."""
    plan_inputs.clear()
    rates = w.query(plan_service.household_plan, TODAY).spending_play.rates
    (segment,) = [s for s in rates if s.from_month <= "2027-04" <= s.to_month]
    return segment.regular_spending


def test_the_split_takes_the_drugstore_out_of_the_lebensmittel_line(world):
    old = _legacy_budget(world)
    old_id = world.query(household_scenarios.default_scenario).id
    rows = _rows(world)
    (got,) = world.cmd(split_drugstore)
    assert (got.groceries_before, got.groceries_after, got.drugstore) == (
        EUR("160.00"),
        EUR("130.00"),
        EUR("30.00"),
    )
    new = _saved(world)
    assert new.amounts == {
        **old.amounts,
        C.HH_GROCERIES: EUR("130.00"),
        C.HH_DRUGSTORE: EUR("30.00"),
    }
    assert (new.total, new.saving_at_save, new.income_at_save) == (
        old.total,
        old.saving_at_save,
        old.income_at_save,
    )
    assert (new.fixed, new.from_month, new.dismissed) == (old.fixed, old.from_month, old.dismissed)
    # append-only: one new row superseding the old one, which stays in the history
    assert _rows(world) == rows + 1
    current = world.query(household_scenarios.default_scenario)
    assert (current.id, current.supersedes_id) == (got.written_id, old_id)
    kept = world.query(lambda c: household_scenarios.get_scenario(c, old_id))
    assert kept.levers.budget == old


def test_the_split_is_never_more_than_the_lebensmittel_line(world):
    budget = _legacy_budget(world)
    _write_budget(
        world,
        budget.model_copy(update={"amounts": {**budget.amounts, C.HH_GROCERIES: EUR("12.00")}}),
    )
    (got,) = world.cmd(split_drugstore)
    assert (got.groceries_after, got.drugstore) == (EUR("0.00"), EUR("12.00"))


def test_a_second_run_writes_nothing(world):
    _legacy_budget(world)
    world.cmd(split_drugstore)
    rows, saved = _rows(world), _saved(world)
    assert world.cmd(split_drugstore) == []
    assert (_rows(world), _saved(world)) == (rows, saved)


def test_a_budget_on_todays_keys_is_left_alone(world):
    view = world.query(service.fixed_budget, TODAY, None, None)
    proposal = {c.key: c.amount for c in view.proposal.categories}
    assert C.HH_DRUGSTORE in proposal
    world.cmd(service.save_budget, FixedBudgetSave(amounts=proposal))
    rows, saved = _rows(world), _saved(world)
    assert world.cmd(split_drugstore) == []
    assert (_rows(world), _saved(world)) == (rows, saved)


def test_the_plan_and_the_goal_count_the_drugstore_once_after_the_split(world):
    """Before the split the old budget's Lebensmittel line holds the drugstore and the plan
    counts it once more at its usual month (30 €) as a category without a line; after it, the
    plan's spending is the budget's total, and the goal's steady month invests 30 € more."""
    old = _legacy_budget(world)
    before, goal_before = _planned(world), _answer(world)
    world.cmd(split_drugstore)
    after, goal_after = _planned(world), _answer(world)
    assert before == after + EUR("30.00")
    assert after == old.total
    assert goal_after.walk_monthly == goal_before.walk_monthly + EUR("30.00")


def test_a_budget_without_a_drogerie_line_counts_new_drugstore_spending(world):
    """The review's case: a budget on today's keys {Lebensmittel 400, Essen 100} with no
    Drogerie or Kleidung line (saved in a window without either); the drugstore (mean 30 €) and
    clothing (mean 40 €) count at their usual months: 500 + 30 + 40."""
    _write_budget(
        world,
        SavedBudget(
            amounts={C.HH_GROCERIES: EUR("400.00"), C.HH_DINING: EUR("100.00")},
            fixed=[],
            from_month="2027-04",
        ),
    )
    assert _planned(world) == EUR("570.00")


def test_vorschlag_der_app_in_durchspielen_stores_what_budget_pruefen_stores(world):
    """On a split budget, Durchspielen's „Vorschlag der App“ (householdPlayDraft.tsx
    `withProposal`: every proposal category at the proposal's amount, `saved.covered` empty)
    saves the same total as „Budget prüfen“ (the proposal whole)."""
    _legacy_budget(world)
    world.cmd(split_drugstore)
    view = world.query(service.fixed_budget, TODAY, None, None)
    assert view.saved.covered == []
    proposal = {c.key: c.amount for c in view.proposal.categories}
    body = {**view.saved.amounts, **proposal}  # playBody: the saved keys, the proposal's values
    row = world.query(household_scenarios.default_scenario)
    draft = {
        "amounts": body,
        "income_changes": row.levers.income_changes,
        "one_offs": row.levers.one_offs,
    }
    played = world.cmd(household_play.save, PlaySave(**draft)).levers.budget
    checked = world.cmd(service.save_budget, FixedBudgetSave(amounts=proposal)).levers.budget
    assert played.total == checked.total
    assert played.amounts == checked.amounts


def test_the_cli_prints_the_split_and_dry_run_writes_nothing(world, dbname, monkeypatch, capsys):
    _legacy_budget(world)
    monkeypatch.setattr(cli, "datetime", _April)
    environ = {"HAUSBUCH_ADMIN_DATABASE_URL": _owner_url(dbname)}
    rows = _rows(world)
    argv = ["budget-split-drugstore", "--workspace", str(world.ws)]
    assert cli.main([*argv, "--dry-run"], environ) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert re.search(r"would split hh_groceries 160\.00 -> 130\.00, hh_drugstore -> 30\.00", out)
    assert _rows(world) == rows
    assert cli.main(argv, environ) == cli.EXIT_OK
    assert "split hh_groceries 160.00 -> 130.00" in capsys.readouterr().out
    assert _rows(world) == rows + 1
    assert cli.main(argv, environ) == cli.EXIT_OK
    assert "nothing to split" in capsys.readouterr().out
