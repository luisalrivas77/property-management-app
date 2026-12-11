"""The household plan and its scenarios (docs/phases/phase-9.md §13, D248; phase 9 step 2).

Scenarios are append-only (D248): a correction or a withdrawal is a new row naming the row it
replaces (supersedes_id); services/household_scenarios.py holds the checks.

- GET /household-scenarios?include_history=: the scenarios in force, oldest first.
- POST /household-scenarios: one new row (201); 422 household_scenario.not_current (the
  superseded row is not in force, or another default is), .account_invalid (a reserve account
  of another kind), .one_off_outside (a one-off after the horizon's end) or .withdrawal_invalid;
  404 for an unknown superseded row or account.
- POST /household-scenarios/{id}/withdraw: a withdrawal row (201); 404, or 422
  household_scenario.not_current when the row is no longer in force.
- GET /household-plan?scenario=: the plan on read for today (Berlin time), with the levers
  of the scenario named (any row, a withdrawn one too), else of the default in force, else
  the defaults; 404 for an unknown scenario. Missing inputs are to-dos, never a 422.
- POST /household-plan/play-effects {levers, scenario_id?} (phase 10 §7.14, mockup 33e): what
  Durchspielen shows beside the previews, read only (services.play_effects): the budget before
  and after „Als Budget übernehmen“, the reserve's low point, the year ends' difference split,
  when the saved budget was written and its lines' months over plan. Writes nothing.
- POST /household-plan/preview {levers, scenario_id?} (D263 (c)): the plan for typed levers
  on the row named (else the default in force), checked as a new scenario row superseding it
  is (422 household_scenario.account_invalid, .one_off_outside, .spending_invalid,
  .budget_class_invalid; 404 for an unknown account or scenario); stores nothing and writes
  no event, so it runs as a read.
- POST /household-play/preview {amounts?, cancelled?, income_changes, one_offs} (phase 10
  §7.17, D328): Durchspielen's draft, the levers built as the save writes them (the budget
  through services.fixed_budget.saved_from from the running month); the plan, the goal, the
  effects, the draft budget's side and the goal's month for them (services.household_play).
  Read only: nothing is stored. 422 as the save refuses.
- GET /household-events, POST /household-events/alone {event} and POST
  /household-events/invest-months {months} (phase 10 §7.25 (g), D368): the planned events with
  their preparation, the money above the reserve over months and the plan's months inside an
  event; „Dieses Ereignis allein“; the spread saved alone (and the followed plan adopted again).
- POST /household-play/save (the same body and `resolutions`; „Als Budget übernehmen“): 201,
  in one transaction the income changes and one-offs into a row superseding the default, then
  with `amounts` the budget as POST /household-budget/fixed saves it; a refusal or an open
  collision (422 household_scenario.budget_collision) writes neither. Answers as the budget
  writes do (`budget_view`).
- GET /household-plan/comparison?month=YYYY-MM (D263 (d), §7.7): the month's spending beside
  the default scenario in force on its last day, today for the running month.
- GET /household-plan/explanation?scenario= (§8.6, D257; step 4): the newest stored
  explanation of the workspace's advice mode for the scenario (else the default in force),
  rendered from its own stored facts, with `stale`; with none stored, the template text
  rendered on read (`id` null; reason `consent_off` while ai_private_accounts is off); a
  stored model text the current validator rejects is shown as its template (`rejected`). 404
  for an unknown, superseded or withdrawn scenario. Never asks the model.
- GET /household-budget?scenario_id= (phase 10 §6, D272–D277): the Budget over today's window
  of closed months with the targets and class overrides of the scenario named, else of the
  default in force, else none; 404 for an unknown scenario. Phase 10 names the parameter
  `scenario_id` (the plan's endpoints call it `scenario`).
- GET /household-budget/fixed?scenario_id=&month= (phase 10 §7.15, D320–D326): the fixed
  budget in euros (services.fixed_budget): the saved one, the proposal, the identity, the
  targets as a check, the month's judgement (`month`, the running one by default) and
  „Budget prüfen“. Read only.
- POST /household-budget/fixed {amounts, from_month?} (§7.15 (g)): 201, the budget saved into
  one row superseding the default (the server adds the fixed payments, `income_at_save` and
  `saving_at_save`); POST /household-budget/fixed/dismiss {fingerprint} („Nicht jetzt“, D325)
  and POST /household-budget/fixed/adopt-changes („Als Budget übernehmen“ in Durchspielen,
  no body) the same way. 422 household_scenario.budget_invalid as the service says; 409
  household_scenario.budget_proposal_changed when the save's `proposal_fingerprint` is not
  today's proposal's (§7.18 (c), D349: a stale proposal is never stored). Each
  answer carries `budget_view`, GET /household-budget/fixed's answer read after the write.
  POST /household-scenarios carries the superseded row's budget and refuses another one.
- POST /household-budget/keep {kind, key, answer, resolutions?} (phase 10 §7.18 (c), (i),
  D331): „Behalten“ or „Nicht mehr behalten“ on a proposed cut; 201 with the keeps in force.
  404 for a fixed key no listed fixed payment has, 422 budget_keep.target_invalid for a code
  that is no budget category; a keep on an item the plan's written budget cuts adopts the plan
  again, a collision refused household_scenario.budget_collision (409) as on adopting.
- GET /household-goal (phase 10 §7.9 (d), D289, D298): the goal of the default scenario in
  force with its figures, word and spending scenarios on read for today (Berlin time); word
  `none` without a default scenario or a goal. A goal is saved, and a spending scenario
  adopted („Als Budget übernehmen“: its `spending_changes` and `goal_choice`), through
  POST /household-scenarios superseding the default (422 household_scenario.goal_invalid for
  a new or altered goal not due after the current month).
- GET /household-goal/plan (phase 10 §7.11 (h), D306): the goal's cards from its one walk, on
  read for today, which Haushalt › Ziel reads beside the goal. Word `none` without a default
  scenario or a goal. The share view („Zum Teilen“) and its page were removed on 4 Dec 2026
  (Luis: „No we decide to remove the share feature“).
- GET /household-goal/tracking (phase 10 §7.9 (e), D298 (5)–(7)): „Für euer Ziel“ on Anlagen ›
  Übersicht, the return followed against the money put in and the value change since the day
  chosen (services.goal_tracking); `shown` false in `generic` mode, without a goal or without
  a return followed.
- GET /household-goal/details (phase 10 §7.14, mockup 33c v17): the figures Ziel's side panels
  show beside GET /household-goal (services.goal_details), read off that answer, its inputs and
  the stored rows; every field empty without a goal.
- POST /household-goal/preview {levers, scenario_id?} (phase 10 §7.10 (a), D299): the goal
  for typed levers, checked and run on the same row as POST /household-plan/preview (same
  422s and 404s); word `none` when the levers hold no goal; stores nothing, so it runs as a
  read („Durchspielen“ shows the goal with the changes beside the saved one).
- POST /household-goal/path/adopt (phase 10 §7.11 (i) 5, D311, „Diesen Plan übernehmen“):
  201 with the new default scenario: the server computes the goal again and writes its path
  (step 1 or step 2) into one row superseding the default (services.goal.adopt_path). No
  body: the browser sends no figure. 422 household_scenario.path_invalid without a goal or a
  path that can be adopted; the same path adopted again with its inputs unmoved returns the
  row in force and writes nothing. The answer carries `goal`, GET /household-goal's answer
  read after the write committed (§7.13 (d) 7), so the button shows the new goal at once.
- POST /household-goal/reference-returns/refresh (phase 10 §7.11 (c) 3, point 8): 202; queues
  one refresh_reference_returns job, which downloads route 3's funds series again, due or
  not; `queued` false and the open job's id while one waits or runs. Writes nothing else:
  the download's insert moves the data version, so the goal is computed again.
- POST /household-plan/explanation {scenario} („Neu erklären“): 202 with `queued`; queues one
  explain_plan job, nothing while ai_private_accounts is off (D253); 404 and nothing queued
  for an unknown, superseded or withdrawn scenario.
"""

import logging
from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import Query

from hausbuch.schemas.advice import (
    PlanExplanation,
    PlanExplanationQueued,
    PlanExplanationRequest,
)
from hausbuch.schemas.budget import BudgetKept, BudgetView, FixedBudgetView
from hausbuch.schemas.goal import (
    GoalTracking,
    HouseholdGoal,
    HouseholdScenarioAdopted,
    ReferenceRefreshQueued,
)
from hausbuch.schemas.goal_details import GoalDetails
from hausbuch.schemas.household_events import (
    EventAlone,
    EventAloneBody,
    HouseholdEvents,
    InvestMonthsBody,
)
from hausbuch.schemas.household_play import PlayDraft, PlayPreview, PlaySave
from hausbuch.schemas.plan import (
    BudgetKeepRequest,
    FixedBudgetDismiss,
    FixedBudgetSave,
    GoalPathAdopt,
    HouseholdPlan,
    HouseholdPlanPreview,
    HouseholdScenario,
    HouseholdScenarioBudget,
    HouseholdScenarioCreate,
    SpendingComparison,
)
from hausbuch.schemas.plan_page import PlanPage
from hausbuch.schemas.play_effects import PlayEffects
from hausbuch.services import advice as advice_service
from hausbuch.services import budget as budget_service
from hausbuch.services import budget_keep as budget_keep_service
from hausbuch.services import fixed_budget as fixed_budget_service
from hausbuch.services import goal as goal_service
from hausbuch.services import goal_details, goal_tracking, household_play, reference_returns
from hausbuch.services import household_events as events_service
from hausbuch.services import household_scenarios as scenarios
from hausbuch.services import plan as plan_service
from hausbuch.services import plan_page as plan_page_service
from hausbuch.services import play_effects as play_effects_service
from hausbuch.services import sell_plan as sell_plan_service
from hausbuch.services.documents import LOCAL_TIME_ZONE
from hausbuch.services.todo_texts import english

from ..deps import Cmd, domain_router

router = domain_router()
logger = logging.getLogger("hausbuch.api.household_plan")


@router.get("/household-scenarios")
def household_scenarios_list(cmd: Cmd, include_history: bool = False) -> list[HouseholdScenario]:
    return cmd.read(scenarios.list_scenarios, include_history=include_history)


@router.post("/household-scenarios", status_code=201)
def household_scenario_create(body: HouseholdScenarioCreate, cmd: Cmd) -> HouseholdScenario:
    old = (
        None if body.supersedes_id is None else cmd.read(scenarios.get_scenario, body.supersedes_id)
    )
    row = cmd.run(scenarios.create_scenario, body)
    if sell_plan_service.plan_changed(old, row):
        _sell_marks(cmd)
    return row


@router.post("/household-scenarios/{scenario_id}/withdraw", status_code=201)
def household_scenario_withdraw(scenario_id: UUID, cmd: Cmd) -> HouseholdScenario:
    row = cmd.run(scenarios.withdraw_scenario, scenario_id)
    if row.is_default:
        _sell_marks(cmd)
    return row


def _sell_marks(cmd: Cmd, goal: HouseholdGoal | None = None) -> None:
    """Phase 10 §7.47 3 (D636): the sell plan's ready marks right after a plan change, in their
    own transaction after the plan's write committed (services.sell_plan.record_marks; `goal`
    the answer the route already computed). A failure is logged by its class name and never
    undoes the plan write; the next price run records the change."""
    try:
        cmd.run(sell_plan_service.record_marks, _today(), goal)
    except Exception as exc:  # noqa: BLE001 - class name only: a message can quote data
        fields = {"event": "sell_marks_failed", "exc_type": type(exc).__name__}
        logger.error("the sell plan's ready marks were not recorded", extra={"fields": fields})


def _today() -> date:
    return datetime.now(LOCAL_TIME_ZONE).date()


@router.get("/household-plan")
def household_plan_get(cmd: Cmd, scenario: UUID | None = None) -> HouseholdPlan:
    return english(cmd.read(plan_service.household_plan, _today(), scenario))


@router.post("/household-plan/preview")
def household_plan_preview(body: HouseholdPlanPreview, cmd: Cmd) -> HouseholdPlan:
    return english(cmd.read(plan_service.preview_plan, _today(), body.levers, body.scenario_id))


@router.post("/household-plan/play-effects")
def household_plan_play_effects(body: HouseholdPlanPreview, cmd: Cmd) -> PlayEffects:
    return english(
        cmd.read(play_effects_service.play_effects, _today(), body.levers, body.scenario_id)
    )


@router.get("/household-plan/comparison")
def household_plan_comparison(
    cmd: Cmd, month: Annotated[str, Query(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]
) -> SpendingComparison:
    return english(cmd.read(plan_service.spending_comparison, _today(), month))


@router.get("/household-plan/explanation")
def household_plan_explanation(cmd: Cmd, scenario: UUID | None = None) -> PlanExplanation:
    return cmd.read(advice_service.explanation, _today(), scenario)


@router.post("/household-plan/explanation", status_code=202)
def household_plan_explain(body: PlanExplanationRequest, cmd: Cmd) -> PlanExplanationQueued:
    return cmd.run(advice_service.request, body.scenario)


@router.get("/household-budget")
def household_budget_get(
    cmd: Cmd,
    scenario_id: UUID | None = None,
    month: Annotated[str | None, Query(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")] = None,
) -> BudgetView:
    """?month= (phase 10 §7.14, mockup 33a v12): that month's Budget against the closed run
    before it, from January 2026 to the month running today (services.budget)."""
    return english(cmd.read(budget_service.household_budget, _today(), scenario_id, month))


@router.get("/household-budget/fixed")
def household_budget_fixed_get(
    cmd: Cmd,
    scenario_id: UUID | None = None,
    month: Annotated[str | None, Query(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")] = None,
) -> FixedBudgetView:
    return english(cmd.read(fixed_budget_service.fixed_budget, _today(), scenario_id, month))


def _budget_written(cmd: Cmd, row: HouseholdScenario) -> HouseholdScenarioBudget:
    # read after the write committed, as GET /household-budget/fixed reads it (§7.13 (d) 7)
    view = english(cmd.read(fixed_budget_service.fixed_budget, _today()))
    return HouseholdScenarioBudget(**dict(row), budget_view=view)


@router.post("/household-budget/fixed", status_code=201)
def household_budget_fixed_save(cmd: Cmd, body: FixedBudgetSave) -> HouseholdScenarioBudget:
    return _budget_written(cmd, cmd.run(fixed_budget_service.save_budget, body))


@router.post("/household-budget/fixed/dismiss", status_code=201)
def household_budget_fixed_dismiss(cmd: Cmd, body: FixedBudgetDismiss) -> HouseholdScenarioBudget:
    return _budget_written(cmd, cmd.run(fixed_budget_service.dismiss_check, body))


@router.post("/household-budget/fixed/adopt-changes", status_code=201)
def household_budget_fixed_adopt_changes(cmd: Cmd) -> HouseholdScenarioBudget:
    return _budget_written(cmd, cmd.run(fixed_budget_service.adopt_changes))


@router.post("/household-budget/keep", status_code=201)
def household_budget_keep(cmd: Cmd, body: BudgetKeepRequest) -> list[BudgetKept]:
    return cmd.run(budget_keep_service.record_keep, body)


@router.post("/household-play/preview")
def household_play_preview(body: PlayDraft, cmd: Cmd) -> PlayPreview:
    return english(cmd.read(household_play.preview, _today(), body))


@router.post("/household-play/save", status_code=201)
def household_play_save(body: PlaySave, cmd: Cmd) -> HouseholdScenarioBudget:
    return _budget_written(cmd, cmd.run(household_play.save, body))


@router.get("/household-events")
def household_events_get(cmd: Cmd) -> HouseholdEvents:
    return cmd.read(events_service.household_events, _today())


@router.post("/household-events/alone")
def household_events_alone(body: EventAloneBody, cmd: Cmd) -> EventAlone:
    return cmd.read(events_service.alone, _today(), body.event)


@router.post("/household-events/invest-months", status_code=201)
def household_events_invest_months(body: InvestMonthsBody, cmd: Cmd) -> HouseholdScenario:
    return cmd.run(events_service.save_months, body.months)


@router.get("/household-goal")
def household_goal_get(cmd: Cmd) -> HouseholdGoal:
    return english(cmd.read(goal_service.goal, _today()))


@router.get("/household-goal/tracking")
def household_goal_tracking(cmd: Cmd) -> GoalTracking:
    return cmd.read(goal_tracking.goal_tracking, _today())


@router.get("/household-goal/details")
def household_goal_details(cmd: Cmd) -> GoalDetails:
    return cmd.read(goal_details.goal_details, _today())


@router.get("/household-goal/plan")
def household_goal_plan(cmd: Cmd) -> PlanPage:
    return english(cmd.read(plan_page_service.plan_page, _today()))


@router.post("/household-goal/preview")
def household_goal_preview(body: HouseholdPlanPreview, cmd: Cmd) -> HouseholdGoal:
    return english(cmd.read(goal_service.preview_goal, _today(), body.levers, body.scenario_id))


@router.post("/household-goal/path/adopt", status_code=201)
def household_goal_path_adopt(
    cmd: Cmd, body: GoalPathAdopt | None = None
) -> HouseholdScenarioAdopted:
    row = cmd.run(goal_service.adopt_path, body or GoalPathAdopt())
    # The goal built exactly as GET /household-goal builds it, in its own read after the write
    # committed, so the answer equals the next GET (phase 10 §7.13 (d) 7).
    goal = english(cmd.read(goal_service.goal, _today()))
    _sell_marks(cmd, goal)  # §7.47 3 (D636): from this answer, no second goal
    return HouseholdScenarioAdopted(**dict(row), goal=goal)


@router.post("/household-goal/reference-returns/refresh", status_code=202)
def household_goal_reference_refresh(cmd: Cmd) -> ReferenceRefreshQueued:
    job_id, queued = cmd.run(reference_returns.queue_refresh)
    return ReferenceRefreshQueued(job_id=job_id, queued=queued)
