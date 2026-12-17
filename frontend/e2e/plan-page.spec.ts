// The plan on Haushalt › Ziel (phase 10 §7.11 (i), §7.14, D311; mockup 33c v17), and the old
// address of „Euer Plan“. The plan had a page of its own at /household/plan (§7.11 (h), D306)
// until 4 Dec 2026, when Luis folded it into Ziel and dropped its share view („Zum Teilen“): the
// address now leads to Ziel, the panel it had open kept where Ziel has the same one. GET
// /household-goal (its `goal_path` per state), /household-goal/tracking and POST
// /household-goal/path/adopt are mocked; every other read is the real API of a fresh
// workspace. Invented figures and names only.
import type { Page, Route } from "@playwright/test";

import type { components } from "../src/api/types";
import { expect, test } from "./support";
import { berlinMonth, berlinToday } from "./berlin";

type HouseholdGoal = components["schemas"]["HouseholdGoal"];

function monthsAhead(ahead: number): string {
  return berlinMonth(ahead);
}
const TODAY = berlinToday();
const RUNNING_MONTH = monthsAhead(0);

const SPENDING_CHANGES = [
  { code: "hh_restaurant" as const, monthly: "250.00", percent: null, from_month: monthsAhead(1), to_month: monthsAhead(60) },
];

function goalAnswer(): HouseholdGoal {
  return {
    word: "feasible",
    goal: { kind: "net_worth", target: "500000.00", due_month: monthsAhead(62), set_on: TODAY },
    choice: null,
    issue: null,
    target: "500000.00",
    value_today: "312400.00",
    percent: "62.5",
    months_left: 62,
    heute: "1840.00",
    noetig: "2340.00",
    projected: "468000.00",
    reached: null,
    reached_with_budget: null,
    used_up: null,
    scenarios: [],
    unreachable: null,
    todos: [],
    balanced: {
      cut: "250.00",
      saving_extra: "250.00",
      moved_to_saving: "250.00",
      saving: "2340.00",
      closes: true,
      budgets: [{ code: "hh_restaurant", budget_class: "want", mean: "400.00", budget: "250.00" }],
      spending_changes: SPENDING_CHANGES,
      reached: monthsAhead(60),
    },
  };
}

/** A detail panel: the column beside the list on the computer, the sheet on the phone. */
function detail(page: Page, name: string) {
  return page.getByRole("complementary", { name }).or(page.getByRole("dialog", { name }));
}

// The goal's path (phase 10 §7.11 (i), D311; mockup 19j): GET /household-goal carries
// `goal_path` per state, GET /household-goal/tracking the rows since the day adopted, and POST
// /household-goal/path/adopt is mocked by its answer. The figures are invented; the ceiling's
// rows add up to it as the server's identity says (5.200 + 300 − 2.600 − 870 − 180 − 270).
type GoalPath = components["schemas"]["GoalPath"];
type GoalTracking = components["schemas"]["GoalTracking"];
type GoalPathRow = components["schemas"]["GoalPathRow"];

const CEILING: GoalPath["ceiling"] = {
  income: "5200.00",
  rental_cash: "300.00",
  need: "2600.00",
  wants_kept: "870.00",
  other_spending: "180.00",
  suggested: true,
  buffer: "270.00",
  ceiling: "1580.00",
};

function stepOne(): GoalPath {
  return {
    state: "doable_rates",
    ceiling: CEILING,
    anlegbar: "1100.00",
    room: "480.00",
    extra: "250.00",
    monthly: "1350.00",
    typed_rate: "0.068",
    rate: "0.068",
    wants_budget: [{ code: "hh_restaurant", budget_class: "want", mean: "400.00", budget: "150.00" }],
    wants_budget_total: "1220.00",
    spending_changes: SPENDING_CHANGES,
    adoptable: true,
    why: null,
    today: { invested: "600.00", saved: "1840.00", saved_not_invested: "1240.00", plans: [] },
    adopted: null,
  };
}

function withPath(path: GoalPath, choice: HouseholdGoal["choice"] = null): HouseholdGoal {
  return { ...goalAnswer(), choice, goal_path: path };
}

const ADOPTED: NonNullable<GoalPath["adopted"]> = {
  adopted_on: TODAY,
  state: "doable_rates",
  monthly: "1350.00",
  extra: "250.00",
  rate: "0.068",
  wants_budget_total: "1220.00",
  moved: false,
};

const FOLLOWED: HouseholdGoal["choice"] = { spending: null, spending_chosen_on: null, investment: "path", investment_chosen_on: TODAY };

function tracking(rows: GoalPathRow[]): GoalTracking {
  return { shown: true, route: "path", chosen_on: TODAY, rate: "0.068", reserve_depots: 0, rows, points: [] };
}

const ROW: GoalPathRow = {
  month_end: `${monthsAhead(0)}-01`,
  word: "behind",
  planned: "1350.00",
  invested: "1100.00",
  waiting: "0.00",
  invested_gap: "250.00",
  wants: "1180.00",
  wants_budget: "1220.00",
  wants_gap: "0.00",
  net_worth: "314000.00",
  path_net_worth: "315000.00",
  net_worth_gap: "1000.00",
  value_change: "900.00",
  implied_change: "800.00",
  actual_percent: "0.6",
  needed_percent: "0.5",
  value_behind: false,
};

/** GET /household-goal and /tracking from `state`; POST …/path/adopt answered by `adopt`. */
async function pathApi(page: Page, state: { goal: HouseholdGoal; tracking: GoalTracking }, adopt: () => { status: number; json: unknown }) {
  const posts: number[] = [];
  await page.route(
    (url) => url.pathname === "/api/household-goal",
    (route: Route) => (route.request().method() === "GET" ? route.fulfill({ json: state.goal }) : route.fallback()),
  );
  await page.route(
    (url) => url.pathname === "/api/household-goal/tracking",
    (route: Route) => route.fulfill({ json: state.tracking }),
  );
  await page.route(
    (url) => url.pathname === "/api/household-goal/path/adopt",
    (route: Route) => {
      if (route.request().method() !== "POST") return route.fallback();
      posts.push(posts.length + 1);
      const answer = adopt();
      return route.fulfill({ status: answer.status, json: answer.json });
    },
  );
  return posts;
}

test("the old address of „Euer Plan“ leads to Haushalt › Ziel, its open panel kept where Ziel has it", async ({ page, signedIn }) => {
  void signedIn;
  const state = { goal: withPath(stepOne()), tracking: tracking([]) };
  await pathApi(page, state, () => ({ status: 201, json: {} }));
  // the old page's route panel („weg“) is Ziel's plan panel
  await page.goto("/household/plan#d-plan-weg");
  await expect(page).toHaveURL(/\/household\?tab=ziel#d-ziel-plan$/);
  await expect(detail(page, "Euer Plan")).toBeVisible();
  // a panel Ziel does not have (the share view's „teilen“): Ziel without a panel
  await page.goto("/household/plan?ansicht=teilen#d-plan-teilen");
  await expect(page).toHaveURL(/\/household\?tab=ziel$/);
  await expect(page.getByTestId("goal-path-summary")).toBeVisible();
});

test("the path at step 1 on Ziel: „Diesen Plan übernehmen“ posts once, then the plan is the adopted one", async ({ page, signedIn }) => {
  void signedIn;
  const state = { goal: withPath(stepOne()), tracking: tracking([]) };
  const posts = await pathApi(page, state, () => {
    state.goal = withPath({ ...stepOne(), adopted: ADOPTED }, FOLLOWED);
    state.tracking = tracking([ROW]);
    return { status: 201, json: { goal: state.goal } };
  });
  await page.goto("/household?tab=ziel");
  const summary = page.getByTestId("goal-path-summary");
  await expect(summary).toHaveAttribute("data-state", "doable_rates");
  await expect(summary.getByTestId("goal-plan-monthly")).toContainText(/1\.350\s€/);
  await summary.getByRole("button", { name: "Diesen Plan übernehmen" }).click();
  await expect.poll(() => posts.length).toBe(1);
  await expect(detail(page, "Plan übernommen")).toBeVisible();
  await expect(summary).toContainText(/Plan übernommen am/);
  await expect(summary.getByRole("button", { name: "Diesen Plan übernehmen" })).toHaveCount(0);
});

test("a refused adopt on Ziel (the path moved) shows the server's reason, and nothing is adopted", async ({ page, signedIn }) => {
  void signedIn;
  const state = { goal: withPath(stepOne()), tracking: tracking([]) };
  await pathApi(page, state, () => ({
    status: 422,
    json: { error: "household_scenario.path_invalid", message: "path invalid" },
  }));
  await page.goto("/household?tab=ziel");
  const summary = page.getByTestId("goal-path-summary");
  await summary.getByRole("button", { name: "Diesen Plan übernehmen" }).click();
  await expect(page.locator(".notice-error[role=alert]")).toContainText("household_scenario.path_invalid");
  await expect(summary).not.toContainText("Plan übernommen am");
  await expect(summary.getByRole("button", { name: "Diesen Plan übernehmen" })).toBeEnabled();
});

test("„Aus der Reserve anlegen“ on Ziel's plan card: monthly reserve slice in checklist, none without reserve above target", async ({ page, signedIn }) => {
  void signedIn;
  const actions: GoalPath["actions"] = [
    { kind: "save_monthly", amount: "1350.00", amount_depot: "810.00", amount_crypto: "540.00" },
    { kind: "invest_now", amount: "12000.00", amount_depot: "7200.00", amount_crypto: "4800.00" },
    { kind: "keep_reserve", amount: "16000.00", within_target: true },
  ];
  const above = { above_target: "12000.00", above_target_depot: "7200.00", above_target_crypto: "4800.00" };
  const state = { goal: withPath({ ...stepOne(), ...above, actions }), tracking: tracking([]) };
  let monthProgress: components["schemas"]["GoalDetails"]["month_progress"] = {
    month: RUNNING_MONTH,
    depot_target: "810.00",
    depot_invested: "500.00",
    depot_remaining: "310.00",
    depot_done: false,
    crypto_target: "540.00",
    crypto_invested: "540.00",
    crypto_remaining: "0.00",
    crypto_done: true,
    total_target: "1350.00",
    total_invested: "1040.00",
    total_remaining: "310.00",
    total_done: false,
    reserve_slice_target: "1000.00",
    reserve_slice_invested: "0.00",
    reserve_slice_remaining: "1000.00",
    reserve_slice_done: false,
    reserve_above_total: "12000.00",
    reserve_spread_months: 12,
    reserve_current: "28000.00",
    reserve_target: "16000.00",
    reserve_missing: "0.00",
    reserve_done: true,
    wants_spent: "420.00",
    wants_budget: "850.00",
    wants_over: "0.00",
    wants_done: true,
    done_count: 3,
    total_count: 5,
  };
  await pathApi(page, state, () => ({ status: 201, json: {} }));
  await page.route(
    (url) => url.pathname === "/api/household-goal/details",
    (route: Route) => route.fulfill({ json: { month_progress: monthProgress } }),
  );
  await page.route(
    (url) => url.pathname === "/api/household-events",
    (route: Route) =>
      route.fulfill({
        json: {
          newest_closed: monthsAhead(-1),
          events: [],
          legacy: [],
          people: [],
          above: {
            reserve: "28000.00",
            target: "16000.00",
            amount: "12000.00",
            set_aside: "0.00",
            to_invest: "12000.00",
            months: 12,
            per_month: "1000.00",
            first_month: monthsAhead(1),
            last_month: monthsAhead(12),
            by_class: {},
            shares: {},
          },
          reserve_without_set_aside: "28000.00",
          set_aside_now: "0.00",
          months: [],
          saving_now: null,
          saving_after: null,
          kindergeld: null,
          sources: [],
        },
      }),
  );
  await page.goto("/household?tab=ziel");
  const summary = page.getByTestId("goal-path-summary");
  // Reserve slice chip and checklist row (never the old lump-sum „Heute einmal“ row, no standalone AboveReserveCard).
  await expect(summary).toContainText(/\+\s*1\.000\s€ aus Reserve/);
  await expect(summary).toContainText(/3 von 5 erledigt/);
  await expect(summary.getByTestId("path-invest-now")).toContainText(/Aus der Reserve anlegen/);
  await expect(summary.getByTestId("path-invest-now")).toContainText(/1\.000\s€/);
  await expect(summary.getByTestId("path-invest-now")).toContainText(/über 12 Monate · noch 12\.000\s€ über Reserve/);
  await expect(summary).not.toContainText("Heute einmal");
  await expect(page.locator(".ev-above")).toHaveCount(0);

  // When nothing lies above reserve target, neither reserve slice chip nor checklist row appears.
  const kept: GoalPath["actions"] = [
    { kind: "save_monthly", amount: "1350.00", amount_depot: null, amount_crypto: null },
    { kind: "keep_reserve", amount: "16000.00", within_target: false },
  ];
  state.goal = withPath({ ...stepOne(), above_target: "0.00", above_target_depot: null, above_target_crypto: null, actions: kept });
  monthProgress = {
    ...monthProgress!,
    reserve_slice_target: null,
    reserve_slice_invested: "0.00",
    reserve_slice_remaining: "0.00",
    reserve_slice_done: false,
    reserve_above_total: null,
    reserve_spread_months: null,
    reserve_current: "14000.00",
    reserve_missing: "2000.00",
    reserve_done: false,
    done_count: 2,
    total_count: 4,
  };
  await page.reload();
  await expect(summary).toBeVisible();
  await expect(summary.getByTestId("path-invest-now")).toHaveCount(0);
});

test("the adopted path on Haushalt › Ziel", async ({ page, signedIn }) => {
  void signedIn;
  const state = { goal: withPath({ ...stepOne(), adopted: ADOPTED }, FOLLOWED), tracking: tracking([ROW]) };
  await pathApi(page, state, () => ({ status: 201, json: {} }));
  // Übersicht's three path rows under the goal tile (19j frame 7) left with the tile (§7.14, mockup
  // 33k).
  await page.goto("/");
  await expect(page.getByRole("region", { name: "Eure Bereiche" })).toBeVisible();
  await expect(page.getByTestId("goal-tile-path")).toHaveCount(0);

  await page.goto("/household?tab=ziel");
  const summary = page.getByTestId("goal-path-summary");
  await expect(summary).toContainText(/1\.350\s€/);
  await expect(summary).toContainText(/Plan übernommen am/);
  // 33c v17: the plan card's head opens the plan's panel; the plan has no page of its own any
  // more (4 Dec 2026), so nothing links one.
  await summary.getByRole("link", { name: /Euer Plan/ }).click();
  const panel = detail(page, "Euer Plan");
  await expect(panel).toBeVisible();
  await expect(page.locator('a[href^="/household/plan"]')).toHaveCount(0);
});

test("§7.27 (a): a moved plan says in one line what moved it, the first reason and „+ N weitere“", async ({ page, signedIn }) => {
  void signedIn;
  // 33c frame 9: the server's reasons (D376, D377); the card shows the first one (Q-O231).
  const adopted: NonNullable<GoalPath["adopted"]> = {
    ...ADOPTED,
    moved: true,
    reasons: [
      { kind: "added", item: "one_off", label: "Dachsanierung", amount: "-3000.00", month: "2028-06" },
      { kind: "rates" },
    ],
  };
  const state = { goal: withPath({ ...stepOne(), adopted }, FOLLOWED), tracking: tracking([ROW]) };
  await pathApi(page, state, () => ({ status: 201, json: {} }));
  await page.goto("/household?tab=ziel");
  await expect(page.getByTestId("goal-plan-reason")).toHaveText(/^Neu geplant: Dachsanierung 3\.000\s€ im Juni 2028 · \+ 1 weitere ›$/);

  // Not moved: no line.
  state.goal = withPath({ ...stepOne(), adopted: ADOPTED }, FOLLOWED);
  await page.reload();
  await expect(page.getByTestId("goal-path-summary")).toBeVisible();
  await expect(page.getByTestId("goal-plan-reason")).toHaveCount(0);
});

test("a reserve goal that cannot be reached: the adjust card always offers an action", async ({ page, signedIn }) => {
  void signedIn;
  // The review of PR #907: a reserve goal, hardly, never reached at the due month (why.reached
  // null). „Kleineres Ziel“ reads the server's months; without them the card offers „Ziel
  // ändern“ instead of „Wählt einen Weg“ over an empty list.
  const reserveGoal = (smaller: string | null): HouseholdGoal => ({
    ...goalAnswer(),
    word: "hardly",
    goal: { kind: "reserve_months", target: "24.0", due_month: monthsAhead(13), set_on: TODAY },
    target: "50400.00",
    value_today: "30000.00",
    goal_path: {
      ...stepOne(),
      state: "hardly",
      extra: null,
      monthly: null,
      rate: null,
      return_needed: null,
      windows: null,
      reached_windows: null,
      adoptable: false,
      why: { due_value: "28600.00", reached: null, smaller_months: smaller },
    },
  });
  const state = { goal: reserveGoal("13.5"), tracking: tracking([]) };
  await pathApi(page, state, () => ({ status: 201, json: {} }));
  await page.goto("/household?tab=ziel");
  const summary = page.getByTestId("goal-path-summary");
  await expect(summary).toContainText("Wählt einen Weg");
  await expect(summary.getByRole("listitem")).toHaveCount(1);
  await expect(summary.getByRole("listitem")).toContainText("Kleineres Ziel");
  await expect(summary.getByRole("listitem")).toContainText("13,5 Monate");

  state.goal = reserveGoal(null);
  await page.reload();
  await expect(summary).not.toContainText("Wählt einen Weg");
  await expect(summary.getByRole("listitem")).toHaveCount(0);
  await summary.getByTestId("goal-no-way").getByRole("link", { name: "Ziel ändern" }).click();
  await expect(detail(page, "Ziel ändern")).toBeVisible();
});

test("§7.24 D356: the adopted plan is what Ziel tracks: its month, amount and return, no second month at the typed rate", async ({ page, signedIn }) => {
  void signedIn;
  // The adopted plan reaches the goal two months before its due month at the return it needs
  // (invented: 1.350 € a month at 8,2 %); the typed rate (6,8 %) would reach it later, and the
  // budget's walk says so in `reached_with_budget`. Neither may show while the plan is tracked.
  const goal: HouseholdGoal = {
    ...withPath({ ...stepOne(), adopted: { ...ADOPTED, state: "doable_return", rate: "0.082" } }, FOLLOWED),
    reached: monthsAhead(70),
    reached_with_budget: monthsAhead(68),
    tracked: {
      adopted_on: TODAY,
      state: "doable_return",
      monthly: "1350.00",
      rate: "0.082",
      month: monthsAhead(60),
      due_value: "503100.00",
      points: [
        { month: monthsAhead(0), value: "312400.00" },
        { month: monthsAhead(62), value: "503100.00" },
      ],
    },
  };
  await pathApi(page, { goal, tracking: tracking([]) }, () => ({ status: 201, json: {} }));
  await page.goto("/household?tab=ziel");
  const when = page.locator(".zgoal-when");
  await expect(when).toContainText("Wann ihr am Ziel seid");
  await expect(when).toContainText("2 Monate vor");
  await expect(when).toContainText(/1\.350\s€ im Monat/);
  await expect(when).toContainText("8,2 %");
  await expect(when).not.toContainText("6,8 %");
  await expect(page.getByTestId("goal-when-budget")).toHaveCount(0);
  await expect(page.getByText("So wie jetzt")).toHaveCount(0);
});

test("unconfirmed goal main card shows feasibility chip and Entwurf chip without redundant prose", async ({ page, signedIn }) => {
  void signedIn;
  const state = { goal: withPath(stepOne()), tracking: tracking([]) };
  await pathApi(page, state, () => ({ status: 201, json: {} }));
  await page.goto("/household?tab=ziel");
  const main = page.locator(".zgoal-main");
  await expect(main).toContainText("Euer Ziel");
  await expect(main.getByTestId("goal-target")).toContainText(/500\.000\s€/);
  await expect(main).toContainText("Machbar");
  await expect(main).toContainText("Entwurf");
  await expect(main).not.toContainText("Bestätige den Plan");
  await expect(main).not.toContainText("Plan noch nicht bestätigt");
  await expect(page.getByTestId("goal-progress-card")).toHaveCount(0);
  await expect(page.getByTestId("goal-path-summary").getByRole("button", { name: "Diesen Plan übernehmen" })).toBeVisible();
});

test("confirmed net-worth goal in month 1 shows streamlined Ziel-Fortschritt card without duplicate PathVsCard", async ({ page, signedIn }) => {
  void signedIn;
  const state = { goal: withPath({ ...stepOne(), adopted: ADOPTED }, FOLLOWED), tracking: tracking([]) };
  await pathApi(page, state, () => ({ status: 201, json: {} }));
  const liveProgress: components["schemas"]["GoalDetails"]["live_progress"] = {
    as_of: TODAY,
    milestone_month: "2026-12",
    actual_net_worth: "144489.00",
    target_net_worth: "153421.00",
    gap: "-8932.00",
    percent: "28.9",
    is_first_month: true,
    closed_months: 0,
    tracked_from: "2027-01-01",
  };
  await page.route(
    (url) => url.pathname === "/api/household-goal/details",
    (route: Route) => route.fulfill({ json: { live_progress: liveProgress } }),
  );
  await page.goto("/household?tab=ziel");
  const card = page.getByTestId("goal-progress-card");
  await expect(card).toBeVisible();
  await expect(card).toContainText("Ziel-Fortschritt");
  await expect(card.getByTestId("goal-target")).toContainText(/500\.000\s€/);
  await expect(card.getByTestId("goal-progress-gap")).toHaveText(/−8\.932\s€/);
  await expect(card).toContainText("Erster Monat");
  await expect(card).toContainText("Ab 1. Jan.");
  await expect(card).toContainText("Plan Dez.");
  await expect(card).toContainText(/144\.489\s€ von 500\.000\s€/);
  await expect(card).toContainText("28,9 %");
  await expect(card).toContainText("Vermögen heute");
  await expect(card).toContainText("Zielpfad Dez.");
  await expect(card).not.toContainText("Erreicht laut Plan");
  await expect(card).not.toContainText("Verlauf");
  await expect(card).not.toContainText("Meilenstein");
  await expect(page.locator(".zgoal-pathvs")).toHaveCount(0);

  // Clicking the card body in month 1 opens the goal words panel cleanly (not an empty path panel).
  await card.locator(".zgoal-main-body").click();
  await expect(detail(page, "Euer Ziel")).toBeVisible();
});

test("confirmed net-worth goal with closed months shows Auf Kurs / Hinter dem Plan, history link, and no overflow on phone", async ({ page, signedIn }) => {
  void signedIn;
  const closedRow: GoalPathRow = {
    ...ROW,
    month_end: "2027-01-31",
    word: "on_path",
    net_worth: "160150.00",
    path_net_worth: "157310.00",
    net_worth_gap: null,
  };
  let liveProgress: NonNullable<components["schemas"]["GoalDetails"]["live_progress"]> = {
    as_of: "2027-01-31",
    milestone_month: "2027-01",
    actual_net_worth: "160150.00",
    target_net_worth: "157310.00",
    gap: "2840.00",
    percent: "32.0",
    is_first_month: false,
    closed_months: 1,
    tracked_from: null,
  };
  const state = { goal: withPath({ ...stepOne(), adopted: ADOPTED }, FOLLOWED), tracking: tracking([closedRow]) };
  await pathApi(page, state, () => ({ status: 201, json: {} }));
  await page.route(
    (url) => url.pathname === "/api/household-goal/details",
    (route: Route) => route.fulfill({ json: { live_progress: liveProgress, path_gaps: [{ month_end: liveProgress.as_of, gap: liveProgress.gap }] } }),
  );

  // On track (ahead of plan)
  await page.goto("/household?tab=ziel");
  const card = page.getByTestId("goal-progress-card");
  await expect(card).toContainText("Ziel-Fortschritt");
  await expect(card.getByTestId("goal-progress-gap")).toHaveText(/\+2\.840\s€/);
  await expect(card).toContainText("Auf Kurs");
  await expect(card).toContainText("Stand 31. Jan.");
  await expect(card).toContainText("Plan Jan.");
  await expect(card).toContainText("32 %");
  await expect(card).toContainText("Vermögen");
  await expect(card).toContainText("Zielpfad Jan.");
  await expect(card).toContainText("Verlauf");
  await expect(page.locator(".zgoal-pathvs")).toHaveCount(0);

  await card.getByRole("link", { name: /Verlauf/ }).click();
  await expect(detail(page, "Vermögen gegen den Pfad")).toBeVisible();

  // Behind plan on phone width in dark mode: no horizontal overflow even near 100%
  liveProgress = {
    as_of: "2027-02-28",
    milestone_month: "2027-02",
    actual_net_worth: "491000.00",
    target_net_worth: "495620.00",
    gap: "-4620.00",
    percent: "98.2",
    is_first_month: false,
    closed_months: 2,
    tracked_from: null,
  };
  state.tracking = tracking([
    closedRow,
    { ...ROW, month_end: "2027-02-28", word: "behind", net_worth: "491000.00", path_net_worth: "495620.00", net_worth_gap: "4620.00" },
  ]);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto("/household?tab=ziel");
  await expect(card.getByTestId("goal-progress-gap")).toHaveText(/−4\.620\s€/);
  await expect(card).toContainText("Hinter dem Plan");
  await expect(card).toContainText("Stand 28. Feb.");
  await expect(card).toContainText("Zielpfad Feb.");
  await expect(page.locator(".zgoal-pathvs")).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});
