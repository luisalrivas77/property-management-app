// Haushalt › Durchspielen (phase 10 §7.17, D328; mockup 33e version 24). The reads of the household
// plan (GET /household-plan, /health, /health/months, /household-budget, /household-budget/fixed,
// /household-goal), POST /household-play/preview and /save are mocked, since a workspace with three
// closed months needs a full ledger; every other read is the real API of a fresh workspace.
// Invented figures only.
//
// - Every amount is a field on the page (finding 6): a typed category, need or income moves the
//   goal's month and „Was das bewirkt“ through the preview; nothing but the preview is sent until
//   „Als Budget übernehmen“ (findings 1, 2); the draft survives a switch to Monat.
// - „Zurücksetzen“ stores nothing; „Vorschlag der App“ fills every field in one tap (finding 3).
// - After a save every field stays changeable (finding 7); a collision is asked before anything
//   is written; a one-off has a name and is paid from the reserve (finding 8).
//
// - „Aufteilung ändern“ in Haushalt › Ziel's „Womit gerechnet wird“: prefilled from the
//   purchases, one share filling the other, saved with every other lever, held while the levers'
//   draft is unsaved (§7.11 (i) item 10).
// - „Noch nicht angelegt“ on Anlagen › Übersicht, per kind and in generic mode (item 11).
import type { Page, Route } from "@playwright/test";

import type { components } from "../src/api/types";
import { effectPeriods, mergePeriods, NO_PLAY, type PlayChanges } from "../src/components/playDraft";
import { expect, test } from "./support";
import { berlinMonth } from "./berlin";

type BudgetView = components["schemas"]["BudgetView"];
type FixedBudgetView = components["schemas"]["FixedBudgetView"];
type Goal = components["schemas"]["Goal"];
type Health = components["schemas"]["Health"];
type HealthMonthView = components["schemas"]["HealthMonthView"];
type HouseholdGoal = components["schemas"]["HouseholdGoal"];
type HouseholdLevers = components["schemas"]["HouseholdLevers"];
type HouseholdMonth = components["schemas"]["HouseholdMonth"];
type HouseholdPlan = components["schemas"]["HouseholdPlan"];
type HouseholdScenario = components["schemas"]["HouseholdScenario"];
type HouseholdScenarioCreate = components["schemas"]["HouseholdScenarioCreate"];
type PlayEffects = components["schemas"]["PlayEffects"];
type ProjectionPoint = components["schemas"]["ProjectionPoint"];
type SpendingPlay = components["schemas"]["SpendingPlay"];

const WORKSPACE = "00000000-0000-4000-8000-000000000b01";
const SAVED_ID = "00000000-0000-4000-8000-000000000b02";

/** YYYY-MM, `back` months before the current one (negative: after it). */
function monthsBack(back: number): string {
  return berlinMonth(-back);
}

const WINDOW = [monthsBack(4), monthsBack(3), monthsBack(2)];
const HORIZON = Array.from({ length: 12 }, (_, index) => monthsBack(1 - index));
const FIRST = HORIZON[0] ?? "";
const LAST = HORIZON[HORIZON.length - 1] ?? "";
const GOAL: Goal = { kind: "net_worth", target: "300000.00", due_month: monthsBack(-36), set_on: "2026-11-20" };

const LEVERS: HouseholdLevers = {
  reserve_target_months: "6",
  buffer_percent: "10",
  horizon_months: 12,
  net_worth_years: 10,
  value_change: { depot: "0.05", crypto: null },
  spending_changes: [],
  income_changes: [],
  one_offs: [],
  goal: GOAL,
};

// The plan for some levers: income 5,200 € plus the income changes, spending 3,900 € with
// Restaurant at 200 € unless a change plans it; „Anlegbar“ is 90 % of what is left. With a
// month, only the changes in force in that month count (the stretches of „Was das bewirkt“).
function figures(levers: HouseholdLevers, month?: string) {
  const inForce = (change: { from_month: string; to_month?: string | null }) =>
    month === undefined || (change.from_month <= month && (change.to_month == null || month <= change.to_month));
  const income = 5200 + (levers.income_changes ?? []).filter(inForce).reduce((sum, change) => sum + Number(change.monthly_net), 0);
  const restaurant = (levers.spending_changes ?? []).find((change) => change.code === "hh_restaurant" && inForce(change));
  const regular = 3900 + (restaurant?.monthly ? Number(restaurant.monthly) - 200 : 0);
  const left = income - regular;
  return { income, regular, left, investable: (left * 0.9).toFixed(2), rate: (left / income).toFixed(4) };
}

/** The stretches of the horizon that share their figures, as the server joins them. */
function rates(levers: HouseholdLevers): SpendingPlay["rates"] {
  const out: NonNullable<SpendingPlay["rates"]> = [];
  for (const month of HORIZON) {
    const { regular, investable, rate } = figures(levers, month);
    const prev = out.at(-1);
    if (prev && prev.rate === rate && prev.investable === investable) prev.to_month = month;
    else out.push({ from_month: month, to_month: month, rate, regular_spending: regular.toFixed(2), investable });
  }
  return out;
}

function play(levers: HouseholdLevers): SpendingPlay {
  return {
    mean_regular_spending: "3900.00",
    rate_regular_now: "0.2500",
    rates: rates(levers),
    addable: [],
    groups: [
      {
        group: "dining",
        code: "hh_dining",
        mean: "200.00",
        planned_first: "200.00",
        change_first: "0.00",
        rows: [{ code: "hh_restaurant", mean: "200.00", planned_first: "200.00", change_first: "0.00", playable: true }],
      },
      {
        group: "groceries",
        code: "hh_groceries",
        mean: "650.00",
        planned_first: "650.00",
        change_first: "0.00",
        rows: [{ code: "hh_supermarket", mean: "650.00", planned_first: "650.00", change_first: "0.00", playable: true }],
      },
    ],
  };
}

/** The projection's last point, ten years on: only its total is read by the tab. */
function projectionPoint(total: string): ProjectionPoint {
  return {
    on: `${monthsBack(-120)}-01`,
    bank: "0.00",
    depot: "0.00",
    crypto: "0.00",
    property: "0.00",
    loans: "0.00",
    other_liabilities: "0.00",
    total,
  };
}

function plan(levers: HouseholdLevers, scenarioId: string | null): HouseholdPlan {
  const { left, investable } = figures(levers);
  // The reserve is reached a month earlier for every 100 € more left over, never before FIRST.
  const earlier = Math.max(0, Math.min(11, Math.round((left - 1300) / 100)));
  return {
    as_of: "2026-11-20",
    scenario_id: scenarioId,
    levers,
    newest_closed: WINDOW[WINDOW.length - 1] ?? null,
    surplus: {
      rows: [
        { key: "mean_income", amount: "5200.00" },
        { key: "mean_regular_spending", amount: "-3900.00" },
        { key: "free_cash", amount: "1300.00" },
        { key: "buffer", amount: "130.00" },
        { key: "investable", amount: "1170.00" },
      ],
    },
    months: HORIZON.map((month) => ({ month, flat: "0.00", free: left.toFixed(2), investable, spending_delta: "0.00" })),
    paths: [{ key: "as_is", to_reserve_first_month: investable, reached: HORIZON[11 - earlier] ?? LAST, reserve_at_horizon: "20000.00" }],
    projection: { points: [projectionPoint((200000 + left * 120).toFixed(2))], todos: [] },
    spending_play: play(levers),
    todos: [],
  };
}

function goalFor(levers: HouseholdLevers): HouseholdGoal {
  const { left } = figures(levers);
  const reached = monthsBack(-(30 - Math.round((left - 1300) / 100)));
  return {
    word: "on_track",
    goal: levers.goal ?? GOAL,
    choice: levers.goal_choice ?? null,
    issue: null,
    target: "300000.00",
    value_today: "150000.00",
    percent: "50.0",
    months_left: 36,
    heute: "1300.00",
    noetig: "1200.00",
    projected: "310000.00",
    reached,
    reached_with_budget: levers.goal_choice?.spending ? reached : null,
    used_up: null,
    scenarios: [],
    unreachable: null,
    todos: [],
  };
}

function householdMonth(month: string): HouseholdMonth {
  return {
    month,
    private_income: "5200.00",
    private_spending: "3900.00",
    one_off_spending: "0.00",
    regular_spending: "3900.00",
    rental_result: "0.00",
    rental_cash: "0.00",
    income: "5200.00",
    spending: "3900.00",
    saved: "1300.00",
    principal: "0.00",
    invested_property: "0.00",
    invested: "0.00",
    free_cash: "1300.00",
    savings_rate: "0.2500",
  };
}

function monthView(month: string, closed: boolean): HealthMonthView {
  return { month, household: householdMonth(month), closed: { month, closed, todos: [] } };
}

function health(): Health {
  return {
    as_of: "2026-11-20",
    window: { months: WINDOW, enough: true },
    savings_rate: {
      saved: "3900.00",
      income: "15600.00",
      one_off_spending: "0.00",
      principal: "0.00",
      rate: "0.2500",
      rate_regular: "0.2500",
      rate_without_principal: "0.2500",
      one_offs_left_out: true,
      months: WINDOW.map((month) => ({ month, rate: "0.2500" })),
    },
    reserve: null,
    debt: null,
    marks: {},
    proposals: [],
    todos: [],
  };
}

function budget(): BudgetView {
  const code = (category: "hh_supermarket" | "hh_restaurant", cls: "need" | "want", monthly: string) => ({
    category,
    group: category === "hh_supermarket" ? ("groceries" as const) : ("dining" as const),
    budget_class: cls,
    default_class: cls,
    overridden: false,
    monthly,
    total: (Number(monthly) * 3).toFixed(2),
  });
  return {
    as_of: "2026-11-20",
    scenario_id: null,
    window: { months: WINDOW, enough: true },
    months: [],
    income: { monthly: "5200.00", total: "15600.00", rental_monthly: "0.00", private_monthly: "5200.00" },
    lines: [
      { key: "need", monthly: "2600.00", total: "7800.00", share: "0.5000", codes: [code("hh_supermarket", "need", "2600.00")] },
      { key: "want", monthly: "1300.00", total: "3900.00", share: "0.2500", codes: [code("hh_restaurant", "want", "1300.00")] },
      { key: "uncategorized", monthly: "0.00", total: "0.00", share: "0.0000", codes: [] },
      { key: "saving", monthly: "1300.00", total: "3900.00", share: "0.2500" },
    ],
    housing: null,
    targets: {},
    references: [],
    todos: [],
  };
}

function savedDefault(levers: HouseholdLevers): HouseholdScenario {
  return {
    name: "Standard",
    is_default: true,
    withdrawn: false,
    supersedes_id: null,
    levers,
    id: SAVED_ID,
    workspace_id: WORKSPACE,
    created_at: "2026-11-17T09:00:00Z",
    created_by: null,
  };
}

/** Serve JSON for GET requests to exactly this API path; other methods go on to the real API. */
async function serve(page: Page, path: string, body: (url: URL) => unknown): Promise<void> {
  await page.route(
    (url) => url.pathname === path,
    (route: Route) =>
      route.request().method() === "GET" ? route.fulfill({ json: body(new URL(route.request().url())) }) : route.fallback(),
  );
}

/** Every read the tab makes, the two previews and the scenario writes; the saved default holds
 * LEVERS with a goal. */
async function mockPlan(page: Page, options: { collide?: boolean } = {}) {
  const posted: HouseholdScenarioCreate[] = [];
  const planPreviews: HouseholdLevers[] = [];
  const goalPreviews: HouseholdLevers[] = [];
  const rows: HouseholdScenario[] = [savedDefault(LEVERS)];
  await page.route(
    (url) => url.pathname === "/api/household-scenarios",
    async (route: Route) => {
      if (route.request().method() === "POST") {
        const body = route.request().postDataJSON() as HouseholdScenarioCreate;
        posted.push(body);
        const row: HouseholdScenario = {
          ...body,
          id: `00000000-0000-4000-8000-000000000b1${posted.length}`,
          workspace_id: WORKSPACE,
          created_at: "2026-11-20T09:00:00Z",
          created_by: null,
        };
        rows.push(row);
        return route.fulfill({ status: 201, json: row });
      }
      return route.fulfill({ json: rows });
    },
  );
  const newest = () => rows[rows.length - 1];
  await serve(page, "/api/household-plan", () => plan({ ...LEVERS, ...(newest()?.levers ?? {}) }, newest()?.id ?? null));
  await serve(page, "/api/household-goal", () => goalFor({ ...LEVERS, ...(newest()?.levers ?? {}) }));
  await page.route(
    (url) => url.pathname === "/api/household-plan/preview",
    (route: Route) => {
      const body = route.request().postDataJSON() as { levers: HouseholdLevers };
      planPreviews.push(body.levers);
      return route.fulfill({ json: plan(body.levers, null) });
    },
  );
  await page.route(
    (url) => url.pathname === "/api/household-goal/preview",
    (route: Route) => {
      const body = route.request().postDataJSON() as { levers: HouseholdLevers };
      goalPreviews.push(body.levers);
      return route.fulfill({ json: goalFor(body.levers) });
    },
  );
  // Durchspielen's read-only extras (POST /household-plan/play-effects): with a lasting spending
  // change, the budget before and after „Als Budget übernehmen“ (invented sample figures).
  await page.route(
    (url) => url.pathname === "/api/household-plan/play-effects",
    (route: Route) => {
      const body = route.request().postDataJSON() as { levers: HouseholdLevers };
      const lasting = (body.levers.spending_changes ?? []).some((change) => change.to_month == null);
      const side = (want: string, total: string, saving: string) => ({ need: "1800.00", want, need_fixed: "0.00", want_fixed: "0.00", total, saving });
      const effects: PlayEffects = {
        budget: lasting
          ? {
              before: side("900.00", "2700.00", "1100.00"),
              after: side("800.00", "2600.00", "1200.00"),
              changes: [{ key: "hh_restaurant", budget_class: "want", before: "200.00", after: "100.00", difference: "-100.00", kept: false }],
            }
          : null,
        reserve_dip: null,
        year_ends: [],
        budget_saved_at: null,
        kept_lines: [],
      };
      return route.fulfill({ json: effects });
    },
  );
  await serve(page, "/api/household-budget", () => budget());
  // The fixed budget (§7.15): none saved; „Als Budget übernehmen“ folds the kept changes in.
  const adopted: number[] = [];
  await serve(page, "/api/household-budget/fixed", () => ({ as_of: "2026-11-20", month: FIRST, saved: null }) satisfies FixedBudgetView);
  await page.route(
    (url) => url.pathname === "/api/household-budget/fixed/adopt-changes",
    (route: Route) => {
      adopted.push(posted.length);
      if (options.collide && adopted.length === 1) {
        // §7.15 (g): the change collides with a budget line; the dialog asks which amount holds
        return route.fulfill({
          status: 422,
          json: {
            error: "rule_violation",
            message: "collision",
            code: "household_scenario.budget_collision",
            codes: ["household_scenario.budget_collision"],
            collisions: [{ key: "hh_restaurant", budget: "200.00", change: "100.00" }],
          },
        });
      }
      return route.fulfill({ status: 201, json: { as_of: "2026-11-20", month: FIRST, saved: null } satisfies FixedBudgetView });
    },
  );
  await serve(page, "/api/health", () => health());
  await serve(page, "/api/health/net-worth-series", () => []);
  await serve(page, "/api/health/months", (url) => {
    const from = url.searchParams.get("from") ?? "";
    const to = url.searchParams.get("to") ?? "";
    return [...WINDOW, monthsBack(1), monthsBack(0)]
      .filter((month) => month >= from && month <= to)
      .map((month) => monthView(month, WINDOW.includes(month)));
  });
  await serve(page, "/api/household-plan/explanation", () => ({
    id: null,
    scenario_id: null,
    mode: "own_use",
    status: "template",
    reason: null,
    paragraphs: [],
    created_at: null,
    stale: false,
  }));
  return { posted, planPreviews, goalPreviews, adopted };
}

// --- Durchspielen since §7.17 (D328, 33e version 24) ----------------------------------------

type PlayDraftBody = components["schemas"]["PlayDraft"];
type PlayPreview = components["schemas"]["PlayPreview"];
type BudgetSide = components["schemas"]["BudgetSide"];

const SAVED_AMOUNTS = { hh_groceries: "650.00", hh_dining: "120.00" };
const side = (need: string, want: string, total: string, saving: string): BudgetSide => ({
  need,
  want,
  need_fixed: "1150.00",
  want_fixed: "15.00",
  total,
  saving,
});

/** GET /household-budget/fixed (invented): groceries a need, eating out a want, the rent a fixed
 * need and a streaming plan a fixed want the proposal cancels; `saved` a budget saved from the
 * goal's plan. */
function fixedView(saved: boolean): FixedBudgetView {
  return {
    as_of: "2026-11-20",
    month: FIRST,
    income: "5200.00",
    proposal: {
      income: "5200.00",
      categories: [
        { key: "hh_groceries", group: "groceries", budget_class: "need", usual: "650.00", amount: "600.00", kept: false },
        { key: "hh_dining", group: "dining", budget_class: "want", usual: "200.00", amount: "100.00", kept: false },
      ],
      fixed: [
        { key: "00000000-0000-4000-8000-000000000c01", category: "hh_housing", label: "Miete Muster", budget_class: "need", monthly: "1150.00", cancelled: false, kept: false },
        {
          key: "00000000-0000-4000-8000-000000000c02",
          category: "hh_streaming",
          label: "Streaming Muster",
          budget_class: "want",
          monthly: "15.00",
          cancelled: true,
          kept: false,
        },
      ],
      total: "1850.00",
      saving: "3350.00",
    },
    saved: saved
      ? {
          amounts: SAVED_AMOUNTS,
          fixed: [],
          from_month: FIRST,
          income_at_save: "5200.00",
          saving_at_save: "3265.00",
          total: "1935.00",
        }
      : null,
    sides: {
      usual: side("1800.00", "215.00", "2015.00", "3185.00"),
      proposal: side("1750.00", "100.00", "1850.00", "3350.00"),
      saved: saved ? side("1800.00", "135.00", "1935.00", "3265.00") : null,
      proposal_less_usual: side("-50.00", "-115.00", "-165.00", "165.00"),
      proposal_less_saved: null,
      proposal_changes: [],
      saved_changes: [],
    },
  };
}

/** The levers the mocked plan reads for a draft: eating out as the plan's restaurant (figures()
 * moves the saving by it), the income changes and one-offs as sent. */
function draftLevers(body: PlayDraftBody, saved: boolean): HouseholdLevers {
  const dining = body.amounts?.hh_dining ?? (saved ? SAVED_AMOUNTS.hh_dining : null);
  return {
    ...LEVERS,
    income_changes: body.income_changes ?? [],
    one_offs: body.one_offs ?? [],
    spending_changes: dining ? [{ code: "hh_restaurant", monthly: dining, percent: null, from_month: FIRST, to_month: null, mean_at_save: null }] : [],
  };
}

/** Every read of the tab, POST /household-play/preview (an answer built from the draft) and POST
 * /household-play/save; `requests` lists every write the page sends, `previews` each preview's
 * body and `saves` each save's. */
/** A budget saved on the retired „Abos & Verträge“ (phase 10 D658, 6b): its line
 * hh_subscriptions („Sonstige (alt)“) holds the streaming the proposal now lists on its own, so
 * GET /household-budget/fixed names hh_streaming in `saved.covered`. */
function legacyView(): FixedBudgetView {
  const view = fixedView(true);
  if (view.proposal) {
    view.proposal.categories = [
      ...(view.proposal.categories ?? []),
      { key: "hh_streaming", group: "media", budget_class: "want", usual: "30.00", amount: "25.00", kept: false },
    ];
  }
  if (view.saved) view.saved = { ...view.saved, amounts: { ...SAVED_AMOUNTS, hh_subscriptions: "45.00" }, covered: ["hh_streaming"] };
  return view;
}

async function mockPlay(page: Page, options: { saved?: boolean; collide?: boolean; emergency?: boolean; legacy?: boolean } = {}) {
  const mocks = await mockPlan(page);
  let saved = options.saved ?? false;
  const previews: PlayDraftBody[] = [];
  const saves: (PlayDraftBody & { resolutions?: Record<string, string> })[] = [];
  const requests: string[] = [];
  page.on("request", (request) => {
    if (request.method() !== "GET" && new URL(request.url()).pathname.startsWith("/api/")) requests.push(new URL(request.url()).pathname);
  });
  await serve(page, "/api/household-budget/fixed", () => (options.legacy ? legacyView() : fixedView(saved)));
  const answer = (body: PlayDraftBody): PlayPreview => {
    const levers = draftLevers(body, saved);
    const goal = goalFor(levers);
    const budget = body.amounts
      ? side(body.amounts.hh_groceries === "650.00" ? "1800.00" : "1700.00", (15 + Number(body.amounts.hh_dining ?? 0)).toFixed(2), "1900.00", "3300.00")
      : null;
    const walk = plan(levers, null);
    // §7.24 D359: a draft whose income falls short runs months in „Notfallmodus“ without using the
    // reserve up (invented: two months, 300 € of wants and 1.170 € of plans paused)
    const short = options.emergency === true && (body.income_changes?.length ?? 0) > 0;
    if (short && walk.projection) {
      walk.projection.emergency = [
        { month: HORIZON[1] ?? FIRST, paused_wants: "300.00", paused_plans: "1170.00" },
        { month: HORIZON[2] ?? FIRST, paused_wants: "300.00", paused_plans: "1170.00" },
      ];
    }
    return {
      plan: walk,
      goal,
      effects: { budget: null, reserve_dip: null, year_ends: [], budget_saved_at: saved ? "2026-11-29T10:00:00Z" : null, kept_lines: [] },
      budget,
      budget_before: budget ? (saved ? side("1800.00", "135.00", "1935.00", "3265.00") : side("1800.00", "215.00", "2015.00", "3185.00")) : null,
      changes: body.amounts?.hh_dining
        ? [{ key: "hh_dining", budget_class: "want", before: saved ? "120.00" : "200.00", after: body.amounts.hh_dining, difference: "0.00", kept: false }]
        : [],
      goal_reached: goal.reached,
    };
  };
  await page.route(
    (url) => url.pathname === "/api/household-play/preview",
    (route: Route) => {
      const body = route.request().postDataJSON() as PlayDraftBody;
      previews.push(body);
      return route.fulfill({ json: answer(body) });
    },
  );
  await page.route(
    (url) => url.pathname === "/api/household-play/save",
    (route: Route) => {
      const body = route.request().postDataJSON() as PlayDraftBody & { resolutions?: Record<string, string> };
      saves.push(body);
      if (options.collide && saves.length === 1) {
        return route.fulfill({
          status: 422,
          json: {
            error: "rule_violation",
            message: "collision",
            code: "household_scenario.budget_collision",
            codes: ["household_scenario.budget_collision"],
            collisions: [{ key: "hh_dining", budget: "120.00", change: "100.00" }],
          },
        });
      }
      saved = true;
      return route.fulfill({ status: 201, json: { ...savedDefault(LEVERS), budget_view: fixedView(true) } });
    },
  );
  return { ...mocks, previews, saves, requests };
}

const effect = (page: Page, key: string) => page.locator(`[data-effect="${key}"]`);
const mainCard = (page: Page) => page.locator(".play-main");
const saveBar = (page: Page) => page.getByRole("region", { name: "nicht gespeichert" });
const dining = (page: Page) => page.getByLabel("Essen gehen & bestellen: Betrag im Monat");

/** A Durchspielen panel: beside the page on a computer, a dialog on the phone. */
function playPanel(page: Page, name: string) {
  return page.getByRole("complementary", { name }).or(page.getByRole("dialog", { name }));
}

/** „Mai 2029“ as the cards write a month. */
function monthYear(month: string): string {
  const names = ["Jan.", "Feb.", "März", "Apr.", "Mai", "Juni", "Juli", "Aug.", "Sep.", "Okt.", "Nov.", "Dez."];
  return `${names[Number(month.slice(5, 7)) - 1]} ${month.slice(0, 4)}`;
}

test("a typed category moves the goal and „Was das bewirkt“, and nothing but the preview is sent until „Als Budget übernehmen“", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  const { previews, saves, requests } = await mockPlay(page);
  await page.goto("/household?tab=durchspielen");
  await expect(mainCard(page)).toContainText("So wie jetzt");
  const today = goalFor(draftLevers({ income_changes: [], one_offs: [] }, false)).reached ?? "";
  await expect(mainCard(page)).toContainText(monthYear(today));
  await expect(saveBar(page)).toHaveCount(0);

  // finding 6: the amount is typed on the page, no panel opens; the effect follows the preview
  await dining(page).fill("100");
  await expect(effect(page, "investable").getByTestId("effect-with")).toHaveText("1.260 €");
  await expect(effect(page, "investable").getByTestId("effect-today")).toHaveText("1.170 €");
  const withChanges = goalFor(draftLevers({ amounts: { ...SAVED_AMOUNTS, hh_dining: "100.00" }, income_changes: [], one_offs: [] }, false)).reached ?? "";
  await expect(mainCard(page)).toContainText(monthYear(withChanges));
  await expect(mainCard(page)).toContainText("Mit euren Änderungen");
  await expect(saveBar(page)).toContainText("1 Änderung");
  expect(previews.at(-1)?.amounts).toEqual({ hh_groceries: "650.00", hh_dining: "100.00" });
  expect(previews.at(-1)?.cancelled).toEqual([]);

  // a tap on a stepper changes the amount and opens nothing (finding 6)
  await page.getByRole("button", { name: "Essen gehen & bestellen: 10 € mehr" }).click();
  await expect(dining(page)).toHaveValue("110");
  await page.getByRole("button", { name: "Einkommen: 50 € mehr" }).click();
  await expect(page.getByLabel("Netto im Monat")).toHaveValue("5250");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await dining(page).fill("100");

  // finding 5: needs and income are fields too
  await page.getByLabel("Lebensmittel und Drogerie: Betrag im Monat").fill("600");
  await page.getByLabel("Netto im Monat").fill("5500");
  await expect(saveBar(page)).toContainText("3 Änderungen");
  await expect.poll(() => previews.at(-1)?.income_changes?.[0]?.monthly_net).toBe("300.00");

  // finding 2: the draft survives a switch to Monat, which shows nothing of it
  await page.getByRole("link", { name: "Monat" }).first().click();
  await page.getByRole("link", { name: "Durchspielen" }).first().click();
  await expect(dining(page)).toHaveValue("100");
  expect(requests.filter((path) => path !== "/api/household-play/preview")).toEqual([]);
  expect(saves).toHaveLength(0);

  // finding 1: the button is in the bar at the bottom; frame 13 asks once more
  await saveBar(page).getByRole("button", { name: "Als Budget übernehmen" }).click();
  const panel = playPanel(page, "Als Budget übernehmen");
  await expect(panel).toContainText("3 Änderungen");
  await panel.getByRole("button", { name: "Übernehmen" }).click();
  await expect(saveBar(page)).toHaveCount(0);
  expect(saves).toHaveLength(1);
  expect(saves[0]?.amounts).toEqual({ hh_groceries: "600.00", hh_dining: "100.00" });
  expect(saves[0]?.income_changes?.[0]?.monthly_net).toBe("300.00");
  expect(requests.filter((path) => path !== "/api/household-play/preview")).toEqual(["/api/household-play/save"]);
});

test("„Zurücksetzen“ stores nothing; „Vorschlag der App“ fills every field in one tap, still unsaved", async ({ page, signedIn }) => {
  void signedIn;
  const { saves, requests } = await mockPlay(page, { saved: true });
  await page.goto("/household?tab=durchspielen");
  // a saved budget: the main card says so, every field starts at the saved amount
  await expect(mainCard(page)).toContainText("Euer Budget");
  await expect(dining(page)).toHaveValue("120");
  await dining(page).fill("90");
  await expect(saveBar(page)).toContainText("1 Änderung");
  await saveBar(page).getByRole("button", { name: "Zurücksetzen" }).click();
  await expect(saveBar(page)).toHaveCount(0);
  await expect(dining(page)).toHaveValue("120");

  // finding 3: back to the proposal in one tap, nothing written
  await page.getByRole("button", { name: "Vorschlag übernehmen" }).click();
  await expect(dining(page)).toHaveValue("100");
  await expect(page.getByRole("switch", { name: "Streaming Muster: gekündigt" })).toHaveAttribute("aria-checked", "true");
  await expect(mainCard(page)).toContainText("Mit dem Vorschlag");
  await expect(saveBar(page)).toContainText("3 Änderungen");
  await expect(page.getByRole("button", { name: "Vorschlag übernehmen" })).toHaveCount(0);
  expect(saves).toHaveLength(0);
  expect(requests.filter((path) => path !== "/api/household-play/preview")).toEqual([]);
});

test("a budget saved on „Abos & Verträge“: its line „Sonstige (alt)“ is a field, the categories it covers are none, and the proposal leaves it (D658)", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  const { saves } = await mockPlay(page, { saved: true, legacy: true });
  await page.goto("/household?tab=durchspielen");
  const legacy = page.getByLabel("Sonstige (alt): Betrag im Monat");
  await expect(legacy).toHaveValue("45");
  await expect(page.getByLabel(/^(Streaming|Medien & Unterhaltung): Betrag im Monat/)).toHaveCount(0);

  // „Vorschlag übernehmen“ moves the proposal's own fields and leaves the old line as saved
  await page.getByRole("button", { name: "Vorschlag übernehmen" }).click();
  await expect(dining(page)).toHaveValue("100");
  await expect(legacy).toHaveValue("45");
  await expect(page.getByRole("button", { name: "Vorschlag übernehmen" })).toHaveCount(0);
  await saveBar(page).getByRole("button", { name: "Zurücksetzen" }).click();

  // an edit of the old line is sent, and nothing it covers beside it
  await legacy.fill("30");
  await expect(saveBar(page)).toContainText("1 Änderung");
  await saveBar(page).getByRole("button", { name: "Als Budget übernehmen" }).click();
  await playPanel(page, "Als Budget übernehmen").getByRole("button", { name: "Übernehmen" }).click();
  await expect.poll(() => saves.length).toBe(1);
  expect(saves[0]?.amounts).toEqual({ hh_groceries: "650.00", hh_dining: "120.00", hh_subscriptions: "30.00" });
});

test("after a save every field stays changeable, and a collision is asked before anything is written", async ({ page, signedIn }) => {
  void signedIn;
  const { saves } = await mockPlay(page, { collide: true });
  await page.goto("/household?tab=durchspielen");
  await dining(page).fill("100");
  await expect(saveBar(page)).toContainText("1 Änderung");
  await expect(effect(page, "investable").getByTestId("effect-with")).toHaveText("1.260 €");
  await saveBar(page).getByRole("button", { name: "Als Budget übernehmen" }).click();
  await playPanel(page, "Als Budget übernehmen").getByRole("button", { name: "Übernehmen" }).click();
  const dialog = page.getByRole("dialog", { name: /Welcher Betrag gilt/ });
  await expect(dialog).toBeVisible();
  expect(saves).toHaveLength(1);
  await dialog.getByRole("radio").first().check();
  await dialog.getByRole("button", { name: "Speichern" }).click();
  await expect(saveBar(page)).toHaveCount(0);
  expect(saves).toHaveLength(2);
  expect(saves[1]?.resolutions).toBeTruthy();

  // finding 7: the income, the needs and the one-offs are still fields
  await expect(page.getByLabel("Netto im Monat")).toBeEditable();
  await expect(page.getByLabel("Lebensmittel und Drogerie: Betrag im Monat")).toBeEditable();
  await page.getByRole("button", { name: "+ Einmalige Ausgabe" }).click();
  await page.getByLabel("Wofür").fill("Küche");
  await page.getByLabel("Betrag", { exact: true }).fill("8000");
  // §7.17 (f), Q-O202: where the expense is paid from, the reserve unless chosen otherwise
  const paidFrom = page.getByRole("radiogroup", { name: "Küche: bezahlt aus" });
  await expect(paidFrom.getByRole("radio", { name: "Reserve" })).toHaveAttribute("aria-checked", "true");
  await paidFrom.getByRole("radio", { name: "Anlagen" }).click();
  await expect(paidFrom.getByRole("radio", { name: "Anlagen" })).toHaveAttribute("aria-checked", "true");
  await expect(saveBar(page)).toContainText("1 Änderung");
});

test("on the phone, Durchspielen scrolls no page sideways, light and dark", async ({ page, signedIn }) => {
  void signedIn;
  await mockPlay(page);
  await page.setViewportSize({ width: 390, height: 844 });
  const pageWidth = () => page.evaluate(() => document.documentElement.scrollWidth);
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto("/household?tab=durchspielen");
    await dining(page).fill("100");
    await page.getByLabel("Netto im Monat").fill("5500");
    await expect(saveBar(page)).toContainText("2 Änderungen");
    await page.getByRole("button", { name: "+ Einmalige Ausgabe" }).click();
    await page.getByLabel("Wofür").fill("Küche");
    expect(await page.evaluate(() => window.scrollX)).toBe(0);
    expect(await pageWidth()).toBeLessThanOrEqual(390);
    await page.screenshot({ path: test.info().outputPath(`durchspielen-${scheme}.png`), fullPage: true });
  }
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/household?tab=durchspielen");
  await expect(mainCard(page)).toBeVisible();
  expect(await pageWidth()).toBeLessThanOrEqual(1280);
});

const change = (from: string, to: string | null = null) => ({
  code: "hh_restaurant" as const,
  monthly: "100.00",
  percent: null,
  from_month: from,
  to_month: to,
  mean_at_save: null,
});

test("effectPeriods: a line where a row starts and one after it ends, from the earliest change", () => {
  // Income Jan–Nov 2027 and a spending change from Jan 2027: Jan–Nov, then from Dec.
  const both: PlayChanges = {
    spending: { hh_restaurant: change("2027-01") },
    incomeRow: { monthly: "5500", from: "2027-01", to: "2027-11" },
  };
  expect(effectPeriods(both, "2026-12", "2031-11")).toEqual([
    { from: "2027-01", to: "2027-11" },
    { from: "2027-12", to: null },
  ]);
  // No ends: one open period; nothing before the earliest change.
  expect(effectPeriods({ spending: { hh_restaurant: change("2027-03") } }, "2026-12")).toEqual([{ from: "2027-03", to: null }]);
  // A row that started before the first month counts from it; one that ended before it marks nothing.
  expect(effectPeriods({ spending: { hh_restaurant: change("2026-06") } }, "2026-12")).toEqual([{ from: "2026-12", to: null }]);
  expect(effectPeriods({ spending: { hh_restaurant: change("2026-06", "2026-08") } }, "2026-12")).toEqual([]);
  // The month after an end past the horizon's last month marks nothing.
  expect(effectPeriods({ spending: { hh_restaurant: change("2027-01", "2027-11") } }, "2026-12", "2027-11")).toEqual([
    { from: "2027-01", to: null },
  ]);
  // No rows, or only a dropped saved change: no periods (the card shows one line).
  expect(effectPeriods(NO_PLAY, "2026-12")).toEqual([]);
  expect(effectPeriods({ spending: { hh_restaurant: null } }, "2026-12")).toEqual([]);
  // The server's own stretch starts split a line only from the earliest change on.
  expect(effectPeriods({ spending: { hh_restaurant: change("2027-03") } }, "2026-12", null, ["2026-12", "2027-01", "2027-06"])).toEqual([
    { from: "2027-03", to: "2027-05" },
    { from: "2027-06", to: null },
  ]);
  // Five rows with ends: every start and every month after an end, sorted.
  const many: PlayChanges = {
    spending: {
      a: change("2027-01", "2027-02"),
      b: change("2027-04", "2027-05"),
      c: change("2027-07"),
    },
  };
  expect(effectPeriods(many, "2026-12").map((period) => period.from)).toEqual(["2027-01", "2027-03", "2027-04", "2027-06", "2027-07"]);
});

test("mergePeriods: consecutive equal lines become one, an open end stays open", () => {
  const periods = [
    { from: "2027-01", to: "2027-02" },
    { from: "2027-03", to: "2027-05" },
    { from: "2027-06", to: "2027-06" },
    { from: "2027-07", to: null },
  ];
  const values: Record<string, string> = { "2027-01": "a", "2027-03": "a", "2027-06": "b", "2027-07": "b" };
  expect(mergePeriods(periods, (period) => ({ today: "x", with: values[period.from] }))).toEqual([
    { period: { from: "2027-01", to: "2027-05" }, value: { today: "x", with: "a" } },
    { period: { from: "2027-06", to: null }, value: { today: "x", with: "b" } },
  ]);
});

// the effective split follows the saved lever once one is stored (invented figures).
const PREFILL = { depot: "80.0", crypto: "20.0" };
async function mockSplit(page: Page) {
  const mocks = await mockPlan(page);
  await serve(page, "/api/household-plan", () => {
    const levers = { ...LEVERS, ...(mocks.posted.at(-1)?.levers ?? {}) };
    const saved = levers.investment_split ?? null;
    const id = mocks.posted.length ? `00000000-0000-4000-8000-000000000b1${mocks.posted.length}` : SAVED_ID;
    return {
      ...plan(levers, id),
      investment_split: saved
        ? { source: "saved", shares: saved, left_out: [], todos: [] }
        : { source: "savings_plans", shares: PREFILL, left_out: [], todos: [] },
      investment_split_prefill: { from_month: WINDOW[0] ?? "", to_month: WINDOW[2] ?? "", bought: { depot: "2400.00", crypto: "600.00" }, split: PREFILL },
    } satisfies HouseholdPlan;
  });
  return mocks;
}

function sidePanel(page: Page, name: string) {
  return page.getByRole("complementary", { name }).or(page.getByRole("dialog", { name }));
}

test("„Aufteilung ändern“: prefilled from the purchases, one share fills the other, saved with every other lever", async ({ page, signedIn }) => {
  void signedIn;
  const { posted } = await mockSplit(page);

  await page.goto("/household?tab=ziel#d-ziel-basis");
  const split = sidePanel(page, "Womit gerechnet wird").getByTestId("investment-split");
  await expect(split).toContainText(/80\s?% in Fonds, 20\s?% in Krypto/);
  await expect(split).toContainText("Bis ihr eine Aufteilung speichert, rechnet der Plan mit dem Mix eurer Sparpläne.");

  await split.getByRole("button", { name: "Aufteilung ändern" }).click();
  const funds = split.getByLabel("Fonds (%)");
  const crypto = split.getByLabel("Krypto (%)");
  await expect(funds).toHaveValue("80");
  await expect(crypto).toHaveValue("20");
  await expect(split).toContainText("Vorausgefüllt aus dem, was ihr von");

  // Typing one share fills the other; a decimal comma is kept.
  await crypto.fill("35");
  await expect(funds).toHaveValue("65");
  await funds.fill("62,5");
  await expect(crypto).toHaveValue("37,5");
  // A share above 100 is refused in the form, nothing posted.
  await funds.fill("120");
  await split.getByRole("button", { name: "Aufteilung speichern" }).click();
  await expect(split.getByText("Bitte eine Zahl von 0 bis 100 mit höchstens einer Nachkommastelle.").first()).toBeVisible();
  expect(posted).toHaveLength(0);

  await crypto.fill("35");
  await expect(funds).toHaveValue("65");
  await split.getByRole("button", { name: "Aufteilung speichern" }).click();
  await expect.poll(() => posted.length).toBe(1);
  const body = posted[0];
  expect(body?.supersedes_id).toBe(SAVED_ID);
  expect(body?.levers?.investment_split).toEqual({ depot: "65.0", crypto: "35.0" });
  // Every other lever as stored.
  expect(body?.levers?.goal).toEqual(GOAL);
  expect(body?.levers?.value_change?.depot).toBe("0.05");
  expect(body?.levers?.reserve_target_months).toBe("6");

  // The plan is read again: the panel names the saved split.
  await expect(split).toContainText(/65\s?% in Fonds, 35\s?% in Krypto/);
  await expect(split).toContainText("Eure gespeicherte Aufteilung.");
  await expect(split.getByLabel("Fonds (%)")).toHaveCount(0);
  // Opened again, the form starts from the saved split and names what was bought.
  await split.getByRole("button", { name: "Aufteilung ändern" }).click();
  await expect(split.getByLabel("Fonds (%)")).toHaveValue("65");
  await expect(split).toContainText(/Gekauft von .* 80\s?% Fonds, 20\s?% Krypto\./);
});

// FIXME (33a v12, 30 Nov 2026): no screen of Haushalt writes the shared levers' draft any more:
// the old Budget class panel did; „Kategorien verschieben“ (frame 17) saves at once, Durchspielen
// keeps its own draft and Reserve's „Puffer ändern“ its own form. The guard stays in the code;
// this test waits for the orchestrator's call whether a place to hold such a draft comes back.
test.fixme("„Aufteilung ändern“ waits while the levers' draft holds unsaved changes", async ({ page, signedIn }) => {
  void signedIn;
  const { posted } = await mockSplit(page);
  // An unsaved buffer in Reserve's „Puffer ändern“: saving that draft posts every lever of the
  // draft, the old split too. (33a v12's „Kategorien verschieben“ saves at once and leaves no
  // draft; the buffer's form is on Reserve since then.)
  await page.goto("/household?tab=reserve#puffer");
  await page.getByRole("form", { name: "Puffer ändern" }).getByRole("button", { name: "Puffer erhöhen" }).click();
  // Within the page (a reload would drop the draft): the Ziel tab, then its card.
  await page.getByRole("navigation", { name: "Bereiche" }).getByRole("link", { name: "Ziel" }).click();
  await page.getByRole("link", { name: /Womit gerechnet wird/ }).first().click();
  const split = sidePanel(page, "Womit gerechnet wird").getByTestId("investment-split");
  await split.getByRole("button", { name: "Aufteilung ändern" }).click();
  await expect(split.getByRole("button", { name: "Aufteilung speichern" })).toBeDisabled();
  await expect(split).toContainText("Ihr habt ungespeicherte Änderungen im Budget.");
  expect(posted).toHaveLength(0);
});

// „Noch nicht angelegt“ on Anlagen › Übersicht (phase 10 §7.11 (i) item 11, (a) 6): one row per
// kind from GET /household-plan's `not_invested`, the kinds left out in generic mode; how the
// amount is computed in the side panel. No card without it (invented figures).
type NotInvested = components["schemas"]["NotInvested"];
async function mockNotInvested(page: Page, value: NotInvested | null) {
  await mockPlan(page);
  await serve(page, "/api/household-plan", () => ({ ...plan(LEVERS, SAVED_ID), not_invested: value }) satisfies HouseholdPlan);
}

test("Anlagen › Übersicht names what is not yet invested by the saved split, per kind, its reckoning in the panel", async ({ page, signedIn }) => {
  void signedIn;
  await mockNotInvested(page, null);
  await page.goto("/assets");
  await expect(page.getByText("Noch keine Anlagen")).toBeVisible();
  await expect(page.getByTestId("not-invested")).toHaveCount(0);

  await page.unrouteAll({ behavior: "ignoreErrors" });
  await mockNotInvested(page, {
    from_month: WINDOW[0] ?? "",
    to_month: WINDOW[2] ?? "",
    invested: "13200.00",
    amount: "2400.00",
    lines: [{ asset_class: "crypto", target_percent: "25.0", actual_percent: "18.0", amount: "2400.00" }],
  });
  await page.goto("/assets");
  const card = page.getByTestId("not-invested");
  await expect(card).toContainText("Noch nicht angelegt");
  await expect(card).toContainText(/Krypto: 18\s?% statt 25\s?% · 2\.400\s€ noch nicht angelegt/);
  await expect(card).not.toContainText("Fonds");
  await card.click();
  await expect(page).toHaveURL(/#d-fuerziel-nochnicht$/);
  const panel = sidePanel(page, "Noch nicht angelegt").getByTestId("not-invested-panel");
  await expect(panel).toContainText(/13\.200\s€/);
  await expect(panel).toContainText("Hausbuch vergleicht eure Käufe von Fonds und Krypto");
  await expect(panel.getByRole("link", { name: /Aufteilung ändern/ })).toHaveAttribute("href", "/household?tab=ziel#d-ziel-basis");
  // A fact, no button.
  await expect(panel.getByRole("button")).toHaveCount(0);

  // Generic mode: the server sends no kind, the card names the amount only.
  await page.unrouteAll({ behavior: "ignoreErrors" });
  await mockNotInvested(page, { from_month: WINDOW[0] ?? "", to_month: WINDOW[2] ?? "", invested: "13200.00", amount: "2400.00", lines: [] });
  await page.goto("/assets");
  const generic = page.getByTestId("not-invested");
  await expect(generic).toContainText(/Nach eurer Aufteilung noch nicht angelegt: 2\.400\s€/);
  await expect(generic).not.toContainText("Krypto");
});

test("§7.24 D359: a draft with months in „Notfallmodus“ explains it in the reserve panel, though the reserve never runs out", async ({ page, signedIn }) => {
  void signedIn;
  await mockPlay(page, { emergency: true });
  await page.goto("/household?tab=durchspielen");
  await expect(mainCard(page)).toContainText("So wie jetzt");
  await page.getByLabel("Netto im Monat").fill("1000");
  await expect(saveBar(page)).toContainText("1 Änderung");
  await effect(page, "reserve").click();
  const note = page.getByTestId("play-emergency");
  await expect(note).toContainText(`Ab ${monthYear(HORIZON[1] ?? FIRST)}`);
  await expect(note).toContainText("in 2 Monaten");
  await expect(note).toContainText(/300\s€ Wünsche und 1\.170\s€ Sparpläne pausiert/);
});

// Phase 10 §7.25 (h), mockup 33e v25 frames 19–25: a planned event typed in its form joins the
// draft, its own effect read from POST /household-events/alone, and „In den Plan übernehmen“ is
// the same save with the events in its body. The answers below are shapes for the screen, never
// figures it checks (the server computes them, tests/api/test_household_events_api.py).
test("§7.25: a planned event is typed in its form, previewed with the draft and taken into the plan", async ({ page, signedIn }) => {
  void signedIn;
  const mocks = await mockPlay(page);
  const alone: { event: Record<string, unknown> }[] = [];
  await serve(page, "/api/household-events", () => ({
    newest_closed: monthsBack(1),
    events: [],
    legacy: [],
    people: [{ owner_id: "00000000-0000-4000-8000-0000000000a1", name: "Person A" }],
    months: [],
    set_aside_now: "0.00",
    kindergeld: "259.00",
    sources: [],
  }));
  await page.route(
    (url) => url.pathname === "/api/household-events/alone",
    (route: Route) => {
      const body = route.request().postDataJSON() as { event: Record<string, unknown> };
      alone.push(body);
      const month = String(body.event.from_month);
      return route.fulfill({
        json: {
          month: "2031-06",
          without: "2031-04",
          months_later: 2,
          row: {
            index: 0,
            event: body.event,
            once: "-8000.00",
            preparation: {
              start: month,
              need: "8000.00",
              saves: [{ month: FIRST, amount: "1600.00" }],
              saved: "8000.00",
              monthly: "1600.00",
              from_above: "0.00",
              from_reserve: "0.00",
              missing: "0.00",
            },
          },
        },
      });
    },
  );
  await page.goto("/household?tab=durchspielen");
  await page.getByRole("link", { name: /Ereignis hinzufügen/ }).click();
  await playPanel(page, "Ereignis hinzufügen").getByRole("link", { name: /Große Anschaffung/ }).click();
  const form = playPanel(page, "Große Anschaffung");
  await form.getByLabel("Name", { exact: true }).fill("Küche");
  await form.getByLabel("Betrag", { exact: true }).fill("8000");
  await expect(form.getByTestId("alone-month")).toHaveText(monthYear("2031-06"));
  await expect(form.getByText("2 Monate später")).toBeVisible();
  expect(alone.at(-1)?.event).toMatchObject({ kind: "purchase", label: "Küche", amount: "8000.00", paid_from: "prepare" });
  await form.getByRole("button", { name: "Ereignis speichern" }).click();
  await expect(page.getByTestId("event-row")).toContainText("Küche");
  await expect(saveBar(page)).toContainText("1 Ereignis");
  await expect.poll(() => mocks.previews.at(-1)?.events?.[0]?.amount).toBe("8000.00");
  expect(mocks.saves).toHaveLength(0);
  await saveBar(page).getByRole("button", { name: "In den Plan übernehmen" }).click();
  await playPanel(page, "In den Plan übernehmen").getByRole("button", { name: "Übernehmen" }).click();
  await expect.poll(() => mocks.saves.length).toBe(1);
  expect(mocks.saves[0]?.events?.[0]).toMatchObject({ kind: "purchase", label: "Küche", amount: "8000.00" });
});

// Phase 10 §7.46 (1), D628: „Als Elternzeit planen“ on a saved income change noted as a parental
// leave starts the form from the person's real net pay and the app's Elterngeld proposal, never
// from the change's amount (which has the Elterngeld netted in), and shows the old row's figure
// beside the leave's new monthly effect. The answers are shapes for the screen (the server
// computes them).
test("§7.46 D628: a saved parental-leave income change opens the leave form from the real net pay", async ({ page, signedIn }) => {
  void signedIn;
  await mockPlay(page);
  const from = HORIZON[2] ?? FIRST;
  const to = HORIZON[5] ?? LAST;
  const levers: HouseholdLevers = {
    ...LEVERS,
    income_changes: [{ monthly_net: "-1500.00", from_month: from, to_month: to, note_code: "parental_leave" }],
  };
  await page.route(
    (url) => url.pathname === "/api/household-scenarios",
    (route: Route) => (route.request().method() === "GET" ? route.fulfill({ json: [savedDefault(levers)] }) : route.fallback()),
  );
  await serve(page, "/api/household-plan", () => plan(levers, SAVED_ID));
  await serve(page, "/api/household-events", () => ({
    newest_closed: monthsBack(1),
    events: [],
    legacy: [],
    people: [
      {
        owner_id: "00000000-0000-4000-8000-0000000000a1",
        name: "Person A",
        net_monthly: "2800.00",
        net_source: "payslip",
        net_month: monthsBack(1),
        elterngeld: "1800.00",
      },
    ],
    months: [],
    set_aside_now: "0.00",
    kindergeld: "259.00",
    sources: [],
  }));
  const alone: { event: Record<string, unknown> }[] = [];
  await page.route(
    (url) => url.pathname === "/api/household-events/alone",
    (route: Route) => {
      const body = route.request().postDataJSON() as { event: Record<string, unknown> };
      alone.push(body);
      return route.fulfill({
        json: {
          month: "2031-06",
          without: "2031-04",
          months_later: 2,
          row: {
            index: 0,
            event: body.event,
            monthly: "-1000.00",
            months: 4,
            last_month: to,
            proposals: { lost_net: "2800.00", elterngeld: "1800.00", kindergeld: "259.00" },
          },
        },
      });
    },
  );
  await page.goto("/household?tab=durchspielen");
  await page.getByTestId("legacy-row").filter({ hasText: "Elternzeit" }).click();
  await expect(page).toHaveURL(/ereignis-aus-0/);
  const form = playPanel(page, "Elternzeit");
  await expect(form.getByLabel("Nettogehalt fällt weg", { exact: true })).toHaveValue(/2\.?800/);
  await expect(form.getByLabel("Elterngeld im Monat", { exact: true })).toHaveValue(/1\.?800/);
  await expect.poll(() => alone.at(-1)?.event).toMatchObject({ kind: "parental_leave", lost_net: "2800.00", elterngeld: "1800.00" });
  const compare = form.getByTestId("leave-compare");
  await expect(compare).toContainText(/Neu: [-−]1\.000\s€ im Monat/);
  await expect(compare).toContainText(/bisher: [-−]1\.500\s€ im Monat/);
  // the monthly effect is never positive: the leave costs net pay
  await expect(compare).not.toContainText(/Neu: \+/);
});
