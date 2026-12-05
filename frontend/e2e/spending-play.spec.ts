// Spending in play and the plan beside the real month (docs/phases/phase-9.md D263, §7.6, §7.7;
// mockups 12d and 10b). The reads of phase 9 (GET /health, /health/months, /household-plan, its
// preview and its comparison) and the scenario writes are mocked, since a workspace with three
// closed months needs a full ledger; every other read is the real API of a fresh workspace.
// Synthetic figures only.
//
// - A typed amount on Haushalt › Durchspielen moves „Was das bewirkt“ through the preview
//   (phase 10 §7.10 (a), D299: the panel „Annahmen“ is gone), and nothing is stored (no POST to
//   /household-scenarios) until „Als Budget übernehmen“ (33e), which stores the change, as an amount or a
//   percent, beside the other levers; Budget then counts it and names the planned change.
// - The levers beside their figures (§7.10 (a) 7) save on their own and leave Durchspielen's
//   draft and the Budget's targets as they are.
// - Haushalt shows „Geplant“ and „Unterschied“ only for a code the saved plan names, „bisher“
//   while the month is open, and the lines that still wait in Zu prüfen.
import type { Page, Route } from "@playwright/test";

import type { components } from "../src/api/types";
import { expect, navigateTo, test } from "./support";

type Health = components["schemas"]["Health"];
type HealthMonthView = components["schemas"]["HealthMonthView"];
type HouseholdMonth = components["schemas"]["HouseholdMonth"];
type HouseholdPlan = components["schemas"]["HouseholdPlan"];
type HouseholdScenario = components["schemas"]["HouseholdScenario"];
type HouseholdScenarioCreate = components["schemas"]["HouseholdScenarioCreate"];
type HouseholdLevers = components["schemas"]["HouseholdLevers"];
type FixedBudgetView = components["schemas"]["FixedBudgetView"];
type SpendingComparison = components["schemas"]["SpendingComparison"];
type SpendingPlay = components["schemas"]["SpendingPlay"];

// The KI panel beside the plan (step 5) reads its explanation: served here as the app's template
// with no text, so these tests, which are not about it, never read a real explanation of a
// mocked plan (e2e/plan-explanation.spec.ts covers the panel).
test.beforeEach(async ({ page }) => {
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
});

const WORKSPACE = "00000000-0000-4000-8000-000000000a01";

/** YYYY-MM, `back` months before the current one (negative: after it). */
function monthsBack(back: number): string {
  const now = new Date();
  const day = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - back, 1));
  return day.toISOString().slice(0, 7);
}

const WINDOW = [monthsBack(4), monthsBack(3), monthsBack(2)];
const HORIZON = Array.from({ length: 12 }, (_, index) => monthsBack(1 - index));
const FIRST = HORIZON[0] ?? "";
const LAST = HORIZON[HORIZON.length - 1] ?? "";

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
    as_of: "2026-11-18",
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

const LEVERS: HouseholdLevers = {
  reserve_target_months: "6",
  buffer_percent: "10",
  horizon_months: 12,
  net_worth_years: 10,
  value_change: { depot: "0.05", crypto: null },
  spending_changes: [],
};

/** The play: „Essen gehen & bestellen“ with Restaurant (200 €) and its fallback (100 €), and
 * „Lebensmittel und Drogerie“ with Supermarkt; with a change, the rate and „Anlegbar“ of the
 * months it is in force. */
function play(levers: HouseholdLevers): SpendingPlay {
  const change = (levers.spending_changes ?? [])[0];
  const planned = change ? (change.monthly ?? "180.00") : "200.00";
  const delta = change ? (change.monthly ? (Number(change.monthly) - 200).toFixed(2) : "-20.00") : "0.00";
  const regular = (3900 + Number(delta)).toFixed(2);
  const investable = ((5200 - Number(regular)) * 0.9).toFixed(2);
  const rate = ((5200 - Number(regular)) / 5200).toFixed(4);
  return {
    mean_regular_spending: "3900.00",
    rate_regular_now: "0.2500",
    rates: [{ from_month: FIRST, to_month: LAST, rate, regular_spending: regular, investable }],
    addable: ["hh_cafe"],
    groups: [
      {
        group: "dining",
        code: "hh_dining",
        mean: "300.00",
        planned_first: (300 + Number(delta)).toFixed(2),
        change_first: delta,
        rows: [
          {
            code: "hh_restaurant",
            mean: "200.00",
            planned_first: planned,
            change_first: delta,
            playable: true,
            changes: change ? [{ change, planned, delta }] : [],
          },
          { code: "hh_dining", mean: "100.00", planned_first: "100.00", change_first: "0.00", playable: false },
        ],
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

function plan(levers: HouseholdLevers, scenarioId: string | null): HouseholdPlan {
  const p = play(levers);
  const investable = p.rates?.[0]?.investable ?? "1170.00";
  return {
    as_of: "2026-11-18",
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
    months: HORIZON.map((month) => ({ month, flat: "0.00", free: "1300.00", investable, spending_delta: "0.00" })),
    paths: [{ key: "as_is", to_reserve_first_month: investable, reached: LAST, reserve_at_horizon: "20000.00" }],
    // One account at its target, so Reserve's main card opens the reserve's panel (33d v5 frame 1).
    reserve: {
      accounts: [{ account_id: "00000000-0000-4000-8000-0000000000e1", kind: "bank_savings", balance: "14400.00", as_of: "2026-11-18", origin: "default" }],
      amount: "14400.00",
      need: "2400.00",
      need_basis: "needs",
      months: "6.0",
      target_months: levers.reserve_target_months ?? "6",
      target: (2400 * Number(levers.reserve_target_months ?? "6")).toFixed(2),
      gap: "0.00",
      state: "reached",
      todos: [],
    },
    projection: { points: [], todos: [] },
    spending_play: p,
    todos: [],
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

/** The scenario history and its writes, and the plan that reads the newest one; `initial` is the
 * history before the test. `previewIds` is the scenario id each preview request named. */
async function planWithScenarios(
  page: Page,
  initial: HouseholdScenario[] = [],
): Promise<{
  posted: HouseholdScenarioCreate[];
  previews: HouseholdLevers[];
  previewIds: (string | null)[];
  rows: HouseholdScenario[];
  adopted: number[];
}> {
  const posted: HouseholdScenarioCreate[] = [];
  // The fixed budget (§7.15): none saved; „Als Budget übernehmen“ folds the kept changes in.
  const adopted: number[] = [];
  const noBudget: FixedBudgetView = { as_of: "2026-11-18", month: monthsBack(1), saved: null };
  await page.route(
    (url) => url.pathname === "/api/household-budget/fixed",
    (route: Route) => (route.request().method() === "GET" ? route.fulfill({ json: noBudget }) : route.fallback()),
  );
  await page.route(
    (url) => url.pathname === "/api/household-budget/fixed/adopt-changes",
    (route: Route) => {
      adopted.push(posted.length);
      return route.fulfill({ status: 201, json: noBudget });
    },
  );
  const previews: HouseholdLevers[] = [];
  const previewIds: (string | null)[] = [];
  const rows: HouseholdScenario[] = [...initial];
  await page.route(
    (url) => url.pathname === "/api/household-scenarios",
    async (route: Route) => {
      if (route.request().method() === "POST") {
        const body = route.request().postDataJSON() as HouseholdScenarioCreate;
        posted.push(body);
        // The server writes each change's mean_at_save from today's window (§7.6 (2)).
        const levers = body.levers && {
          ...body.levers,
          spending_changes: (body.levers.spending_changes ?? []).map((change) => ({ ...change, mean_at_save: "200.00" })),
        };
        const row: HouseholdScenario = {
          ...body,
          levers,
          id: `00000000-0000-4000-8000-000000000a1${posted.length}`,
          workspace_id: WORKSPACE,
          created_at: "2026-11-18T09:00:00Z",
          created_by: null,
        };
        rows.push(row);
        return route.fulfill({ status: 201, json: row });
      }
      return route.fulfill({ json: rows });
    },
  );
  await serve(page, "/api/household-plan", () => {
    const last = rows[rows.length - 1];
    return plan({ ...LEVERS, ...(last?.levers ?? {}) }, last?.id ?? null);
  });
  await page.route(
    (url) => url.pathname === "/api/household-plan/preview",
    (route: Route) => {
      const body = route.request().postDataJSON() as { levers: HouseholdLevers; scenario_id?: string | null };
      previews.push(body.levers);
      previewIds.push(body.scenario_id ?? null);
      return route.fulfill({ json: plan(body.levers, null) });
    },
  );
  // Durchspielen's read-only extras (budget after adopt, the reserve's dip, …): none here.
  await page.route(
    (url) => url.pathname === "/api/household-plan/play-effects",
    (route: Route) => route.fulfill({ json: { budget: null, reserve_dip: null, year_ends: [], budget_saved_at: null, kept_lines: [] } }),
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
  return { posted, previews, previewIds, rows, adopted };
}

/** „Eure Änderungen“ on Haushalt › Durchspielen (33e frame 1). */
const changesCard = (page: Page) => page.getByRole("region", { name: "Eure Änderungen" });

/** Opens Wünsche's panel on Durchspielen (33e frame 8): from „Was wollt ihr durchspielen?“ while
 * nothing is changed, else through „+ Etwas ändern“. */
async function openWants(page: Page) {
  await expect(page.locator(".play-main")).toBeVisible();
  const start = page.getByRole("region", { name: "Was wollt ihr durchspielen?" });
  if ((await start.count()) > 0) {
    await start.getByRole("link", { name: /^Wünsche/ }).click();
    return;
  }
  await page.getByRole("link", { name: /Etwas ändern/ }).click();
  await page.getByRole("complementary", { name: "Etwas ändern" }).getByRole("link", { name: /^Wünsche/ }).click();
}

/** „Als Budget übernehmen“ and its panel's „Übernehmen“ (33e frame 13). */
async function adopt(page: Page) {
  await page.getByRole("button", { name: "Als Budget übernehmen" }).click();
  await page.getByRole("complementary", { name: "Als Budget übernehmen" }).getByRole("button", { name: "Übernehmen" }).click();
}

test("a typed amount moves the savings rate and „Anlegbar“ through the preview, and nothing is stored until „Als Budget übernehmen“", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  const { posted, previews, previewIds, adopted } = await planWithScenarios(page);
  await serve(page, "/api/household-budget", () => budget({}));

  // Planung's old link to „Ausgaben durchspielen“ lands on Haushalt › Durchspielen (§7.10 (a)).
  await page.goto("/planning?section=anlegen#ausgaben-durchspielen");
  await expect(page).toHaveURL("/household?tab=durchspielen");
  const investable = page.locator('[data-effect="investable"]');
  const rate = page.locator('[data-effect="rate"]');
  // Today's saving, from the main card (33e frame 7; no goal set, so its saving).
  await page.locator(".play-main").click();
  await expect(page.getByTestId("saved-today")).toHaveText("1.170 €");
  // The fields start empty: the mean is shown beside them, never filled in.
  await openWants(page);
  const restaurant = page.getByLabel("Geplant pro Monat: Restaurant");
  await expect(restaurant).toHaveValue("");

  await restaurant.fill("100");
  await expect(investable.getByTestId("effect-with")).toHaveText("1.260 €");
  await expect(rate.getByTestId("effect-with")).toHaveText("26,9 %");
  await expect(page.getByText("100,00 € weniger als der Durchschnitt")).toBeVisible();
  await expect(changesCard(page).locator(".play-count")).toHaveText("1");
  // Today's column and Budget keep the saved plan's figures, and nothing was stored.
  await expect(investable.getByTestId("effect-today")).toHaveText("1.170 €");
  expect(previews.length).toBeGreaterThan(0);
  // No default is saved yet, so the preview names no scenario.
  expect(new Set(previewIds)).toEqual(new Set([null]));
  expect(posted).toHaveLength(0);
  expect(adopted).toHaveLength(0);

  await adopt(page);
  await expect.poll(() => posted.length).toBe(1);
  // A lasting change is folded into the fixed budget, after the scenario is stored.
  await expect.poll(() => adopted).toEqual([1]);
  const levers = posted[0]?.levers;
  expect(levers?.spending_changes).toEqual([
    { code: "hh_restaurant", monthly: "100.00", percent: null, from_month: FIRST, to_month: null, mean_at_save: null },
  ]);
  // The other levers are kept.
  expect(levers?.value_change?.depot).toBe("0.05");
  expect(levers?.reserve_target_months).toBe("6");
  // Kept: nothing is left in the draft, and today's figure is the stored plan.
  await expect(page.getByRole("button", { name: "Als Budget übernehmen" })).toHaveCount(0);
  await expect(investable).toHaveCount(0);
  await page.locator(".play-main").click();
  await expect(page.getByTestId("saved-today")).toHaveText("1.260 €");

  // „Was übrig bleibt“ now counts the planned change and says so, with the way back to
  // Durchspielen. FALLBACK, not a normal month: since Reserve was rebuilt as 33d v5 (1 Dec 2026)
  // the card renders only in the plan's own budget panel, shown when the month's budget has no
  // income figures, so the budget is served without them here (the later route wins).
  await serve(page, "/api/household-budget", () => ({ ...budget({}), income: null }));
  await page.goto("/household#d-monatsbudget-rest");
  const rest = page.getByRole("region", { name: "Was übrig bleibt · im Monat" });
  await expect(rest.getByTestId("rest-with-changes")).toContainText("1.260,00 €");
  const planned = page.getByTestId("planned-changes").first();
  await expect(planned).toContainText("mit 1 geplanten Änderung");
  await planned.getByRole("link", { name: /ansehen/ }).click();
  await expect(page).toHaveURL("/household?tab=durchspielen");
});

test("a change as a percent of the mean, for some months, is saved as a percent", async ({ page, signedIn }) => {
  void signedIn;
  const { posted, adopted } = await planWithScenarios(page);
  await serve(page, "/api/household-budget", () => budget({}));

  await page.goto("/planning?tab=haushalt#ausgaben-durchspielen");
  await expect(page).toHaveURL("/household?tab=durchspielen");
  await openWants(page);
  await page.getByLabel("Geplant pro Monat: Restaurant").fill("-10");
  await page.getByRole("group", { name: "Betrag oder Prozent: Restaurant" }).getByRole("button", { name: "%" }).click();
  await page.getByLabel("bis: Restaurant").selectOption(HORIZON[2] ?? "");
  await expect(page.locator('[data-effect="investable"]').getByTestId("effect-with")).toHaveText("1.188 €");
  // An entry the field cannot take keeps the draft's old change, so no save until it is fixed.
  const save = page.getByRole("button", { name: "Als Budget übernehmen" });
  const restaurant = page.getByLabel("Geplant pro Monat: Restaurant");
  await restaurant.fill("-10x");
  await expect(save).toBeDisabled();
  await restaurant.fill("-10");
  await expect(save).toBeEnabled();

  await save.click();
  await page.getByRole("complementary", { name: "Als Budget übernehmen" }).getByRole("button", { name: "Übernehmen" }).click();
  await expect.poll(() => posted.length).toBe(1);
  // A change with an end is kept, not folded into the budget (§7.15 ruling 2).
  expect(adopted).toHaveLength(0);
  const change = posted[0]?.levers?.spending_changes?.[0];
  expect(change?.code).toBe("hh_restaurant");
  expect(change?.monthly ?? null).toBeNull();
  expect(Number(change?.percent)).toBe(-0.1);
  expect(change?.from_month).toBe(FIRST);
  expect(change?.to_month).toBe(HORIZON[2]);
});

test("Haushalt shows „Geplant“ and „Unterschied“ only for the codes the saved plan names", async ({ page, signedIn }) => {
  void signedIn;
  await planWithScenarios(page);
  const month = monthsBack(0);
  const comparison: SpendingComparison = {
    month,
    final: false,
    open_lines: 2,
    scenario_id: "00000000-0000-4000-8000-000000000a11",
    scenario_created_at: "2026-11-18T09:00:00Z",
    rows: [
      {
        code: "hh_restaurant",
        group: "dining",
        planned: "100.00",
        actual: "40.00",
        difference: "-60.00",
        words: "less",
        text: "60,00 € weniger als geplant",
        sources: [],
      },
    ],
  };
  await serve(page, "/api/household-plan/comparison", () => comparison);

  // The month's spending by group comes from GET /household/differences' `figures` (§7.14).
  await serve(page, "/api/household/differences", (url) => ({
    month: url.searchParams.get("month") ?? month,
    final: false,
    enough: false,
    baseline: [],
    categories: [],
    figures: {
      income: "0.00",
      spending: "40.00",
      one_off: "0.00",
      one_off_year: "0.00",
      one_offs: [],
      groups: [{ group: "dining", amount: "40.00", codes: [{ category: "hh_restaurant", amount: "40.00" }] }],
    },
  }));

  // „Frei zum Anlegen“ reads the month's `free` and `invested` (§7.14); the stand-in's household
  // month frees nothing, so 0 € each.
  await serve(page, "/api/health/months", (url) => {
    const from = url.searchParams.get("from") ?? "";
    const to = url.searchParams.get("to") ?? "";
    return [...WINDOW, monthsBack(1), monthsBack(0)]
      .filter((each) => each >= from && each <= to)
      .map((each) => ({ ...monthView(each, WINDOW.includes(each)), free: "0.00", invested: "0.00", still_free: "0.00" }));
  });

  await page.goto(`/household?monat=${month}`);
  // The month's groups are rows of the budget card since 33a v12 (the card „Ausgaben … bisher“
  // before); the plan sits in the group's panel, beside each subcategory it names.
  const spending = page.getByRole("region", { name: /^Budget im / });
  await spending.getByRole("link", { name: /Essen gehen & bestellen/ }).click();
  await expect(page).toHaveURL(/#d-gruppe-dining$/);
  const panel = page.getByRole("complementary", { name: "Essen gehen & bestellen" });
  // 33a v12 frame 11: each subcategory opens to its payments, the largest open. The panel's
  // figures are whole euros, as every kit card's (§7.14); the difference is the server's text.
  const restaurant = panel.getByRole("button", { name: /^Restaurant/ });
  await expect(restaurant).toContainText("40 €");
  await expect(restaurant).toHaveAttribute("aria-expanded", "true");
  await expect(panel.getByText("Geplant 100 € · 60,00 € weniger als geplant")).toBeVisible();
  await expect(panel.getByText("Geplant laut eurem Szenario vom 18. November 2026.")).toBeVisible();
  await expect(panel.getByRole("link", { name: "2 Umsätze warten in Zu prüfen" })).toHaveAttribute("href", "/inbox");
  // „Gespart, nicht ausgegeben“ is no card (phase 10 §7.6). Since 33a v12 a closed month's
  // „Frei zum Anlegen“ card opens it from its row „Angelegt“; the running month has none.
  await expect(page.getByRole("region", { name: "Gespart, nicht ausgegeben" })).toHaveCount(0);
  await expect(page.locator(".household-month-free").getByRole("link", { name: /^Angelegt/ })).toHaveCount(0);
  const closed = WINDOW[WINDOW.length - 1] ?? "";
  await page.goto(`/household?monat=${closed}`);
  await page.locator(".household-month-free").getByRole("link", { name: /^Angelegt/ }).click();
  await expect(page).toHaveURL(/#d-angelegt-/);
  await expect(page.getByRole("complementary", { name: "Gespart, nicht ausgegeben" })).toBeVisible();
});

// --- Planung › Budget: the household's own targets (phase 10 D274) ------------------------------

type BudgetView = components["schemas"]["BudgetView"];
type BudgetTargets = components["schemas"]["BudgetTargets"];

/** The budget with Sonstige Lebensmittel (a need by default) and Restaurant (a want); a saved
 * class move in `overrides` serves the code in its new line, as the server does. */
function budget(targets: BudgetTargets, overrides: Record<string, "need" | "want"> = {}): BudgetView {
  const code = (category: "hh_groceries" | "hh_restaurant", defaultClass: "need" | "want", monthly: string) => ({
    category,
    group: category === "hh_groceries" ? ("groceries" as const) : ("dining" as const),
    budget_class: overrides[category] ?? defaultClass,
    default_class: defaultClass,
    overridden: category in overrides,
    monthly,
    total: (Number(monthly) * 3).toFixed(2),
  });
  const codes = [code("hh_groceries", "need", "2600.00"), code("hh_restaurant", "want", "1300.00")];
  const of = (cls: "need" | "want") => codes.filter((c) => c.budget_class === cls);
  const wants = targets.wants_max ?? null;
  return {
    as_of: "2026-11-18",
    scenario_id: null,
    window: { months: WINDOW, enough: true },
    months: [],
    income: { monthly: "5200.00", total: "15600.00", rental_monthly: "0.00", private_monthly: "5200.00" },
    lines: [
      { key: "need", monthly: "2600.00", total: "7800.00", share: "0.5000", codes: of("need") },
      {
        key: "want",
        monthly: "1300.00",
        total: "3900.00",
        share: "0.2500",
        codes: of("want"),
        target: wants,
        mark: wants
          ? {
              colour: "green",
              target: wants,
              gap_points: "-5.0",
              gap_monthly: "-260.00",
              at_target: "1560.00",
              text: "Wünsche liegen 5 Prozentpunkte unter eurem Ziel, rund 260 € im Monat.",
            }
          : null,
      },
      { key: "uncategorized", monthly: "0.00", total: "0.00", share: "0.0000", codes: [] },
      { key: "saving", monthly: "1300.00", total: "3900.00", share: "0.2500" },
    ],
    housing: null,
    targets,
    references: [],
    todos: [],
  };
}

test("a budget target and the reserve target, each saved in its place, keep Durchspielen's draft, and „Als Budget übernehmen“ keeps both", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  const { posted } = await planWithScenarios(page);
  await serve(page, "/api/household-budget", () => budget(posted[posted.length - 1]?.levers?.budget_targets ?? {}));
  const tabs = page.getByRole("navigation", { name: "Bereiche" });

  // An unsaved spending change in Durchspielen first.
  await page.goto("/household?tab=durchspielen");
  await openWants(page);
  await page.getByLabel("Geplant pro Monat: Restaurant").fill("150");
  await expect(changesCard(page).locator(".play-count")).toHaveText("1");

  // „Ziele ändern“ in „Euer Budget“ stores the targets alone, on the saved levers (33a v12
  // frame 16: a stepper per class; with no published split the first step starts at 0 %).
  await tabs.getByRole("link", { name: "Monat" }).click();
  await page.locator('a[href="#d-monatsbudget-offen"]').first().click();
  await page.getByRole("complementary", { name: "Euer Budget" }).getByRole("link", { name: "Ziele ändern ›" }).click();
  const more = page.getByRole("button", { name: "Wünsche: 1 Punkt mehr" });
  for (let i = 0; i <= 30; i += 1) await more.click();
  await page.getByRole("button", { name: "Speichern", exact: true }).click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0]?.levers?.budget_targets?.wants_max).toBe("30.0");
  expect(posted[0]?.levers?.spending_changes ?? []).toEqual([]);
  // „Euer Budget“ shows the target on its row, and the class's panel beside its share.
  const wants = page.locator('a[href="#d-budget-want"]').first();
  await expect(wants).toContainText("Ziel bis 30 %");
  await wants.click();
  const panel = page.getByRole("complementary", { name: "Wünsche" });
  await expect(panel).toContainText("Ziel ≤ 30 %");

  // The reserve target, changed beside its figure on Haushalt › Reserve (§7.10 (a) 7), stores
  // only itself over the stored default: the target stays and the spending draft stays a draft.
  await tabs.getByRole("link", { name: "Reserve", exact: true }).click();
  await expect(page).toHaveURL("/household?tab=reserve");
  // 33d v5: the main card opens the reserve's panel, whose button opens „Reserve-Ziel ändern“.
  await page.locator(".reserve-main").click();
  await page.getByRole("complementary", { name: "Eure Reserve" }).getByRole("link", { name: "Reserve-Ziel ändern" }).click();
  const lever = page.getByRole("form", { name: "Reserve-Ziel ändern" });
  await lever.getByRole("button", { name: "Reserveziel erhöhen" }).click();
  await lever.getByRole("button", { name: "Speichern" }).click();
  await expect.poll(() => posted.length).toBe(2);
  expect(posted[1]?.levers?.budget_targets?.wants_max).toBe("30.0");
  expect(posted[1]?.levers?.reserve_target_months).toBe("6.5");
  expect(posted[1]?.levers?.spending_changes ?? []).toEqual([]);
  expect(posted[1]?.supersedes_id).toBe("00000000-0000-4000-8000-000000000a11");
  // Saved, the form gives way to the reserve's panel with the new target.
  await expect(lever).toHaveCount(0);
  await expect(page.getByRole("complementary", { name: "Eure Reserve" })).toContainText(/15\.600\s€/);

  // Back in Durchspielen the draft is still there, and keeping it keeps both saved levers.
  await tabs.getByRole("link", { name: "Durchspielen" }).click();
  await expect(changesCard(page).locator(".play-count")).toHaveText("1");
  await adopt(page);
  await expect.poll(() => posted.length).toBe(3);
  expect(posted[2]?.levers?.budget_targets?.wants_max).toBe("30.0");
  expect(posted[2]?.levers?.reserve_target_months).toBe("6.5");
  expect(posted[2]?.levers?.spending_changes?.map((change) => change.code)).toEqual(["hh_restaurant"]);
  expect(posted[2]?.supersedes_id).toBe("00000000-0000-4000-8000-000000000a12");
});

// --- Class moves (D272) and a field left invalid in another section ----------------------------

const SAVED_ID = "00000000-0000-4000-8000-000000000a00";

/** A default saved before the test, with these extra levers. */
function savedDefault(levers: Partial<HouseholdLevers>): HouseholdScenario {
  return {
    name: "Standard",
    is_default: true,
    withdrawn: false,
    supersedes_id: null,
    levers: { ...LEVERS, ...levers },
    id: SAVED_ID,
    workspace_id: WORKSPACE,
    created_at: "2026-11-17T09:00:00Z",
    created_by: null,
  };
}

test("a saved class move set back to its default shows the default pressed, and the save drops the override", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  const { posted, previewIds, rows } = await planWithScenarios(page, [savedDefault({ budget_class_overrides: { hh_groceries: "want" } })]);
  await serve(page, "/api/household-budget", () => budget({}, rows[rows.length - 1]?.levers?.budget_class_overrides ?? {}));

  await page.goto("/planning?section=budget");
  // What was Haushalt › Budget is Monat's budget panel since §7.14 (mockup 33a).
  await expect(page).toHaveURL("/household#d-monatsbudget-offen");
  // „Kategorien verschieben“ (33a v12 frame 17): each group with its class, saved by „Speichern“
  // there (no draft: the move counts once saved).
  await page.getByRole("complementary", { name: "Euer Budget" }).getByRole("link", { name: "Kategorien verschieben" }).click();
  const switcher = page.getByRole("radiogroup", { name: "Lebensmittel und Drogerie: notwendig oder Wunsch" });
  await expect(switcher.getByRole("radio", { name: "Wunsch" })).toHaveAttribute("aria-checked", "true");
  const save = page.getByRole("button", { name: "Speichern", exact: true });
  await expect(save).toBeDisabled();

  await switcher.getByRole("radio", { name: "Notwendig" }).click();
  await expect(switcher.getByRole("radio", { name: "Notwendig" })).toHaveAttribute("aria-checked", "true");
  await expect(switcher.getByRole("radio", { name: "Wunsch" })).toHaveAttribute("aria-checked", "false");
  expect(posted).toHaveLength(0);
  void previewIds;

  // „Speichern“ stores the move back over the saved default.
  await save.click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0]?.supersedes_id).toBe(SAVED_ID);
  expect(posted[0]?.levers?.budget_class_overrides).toEqual({});
});

test("a new class move is saved as an override", async ({ page, signedIn }) => {
  void signedIn;
  const { posted, rows } = await planWithScenarios(page);
  await serve(page, "/api/household-budget", () => budget({}, rows[rows.length - 1]?.levers?.budget_class_overrides ?? {}));

  await page.goto("/planning?section=budget");
  // What was Haushalt › Budget is Monat's budget panel since §7.14 (mockup 33a).
  await expect(page).toHaveURL("/household#d-monatsbudget-offen");
  await page.locator('a[href="#d-budget-need"]').first().click();
  // A planned amount is typed on Durchspielen (§7.10 (a), D299): the panel has no field for one,
  // and leads there.
  const panel = page.getByRole("complementary", { name: "Notwendiges" });
  await expect(panel.getByRole("textbox")).toHaveCount(0);
  await expect(panel.getByRole("link", { name: "Durchspielen ›" })).toHaveAttribute("href", "/household?tab=durchspielen");
  // Its „Kategorien verschieben“ (33a v12 frame 17) moves a group and saves it there.
  await panel.getByRole("link", { name: "Kategorien verschieben" }).click();
  const switcher = page.getByRole("radiogroup", { name: "Lebensmittel und Drogerie: notwendig oder Wunsch" });
  await expect(switcher.getByRole("radio", { name: "Notwendig" })).toHaveAttribute("aria-checked", "true");
  await switcher.getByRole("radio", { name: "Wunsch" }).click();
  await expect(switcher.getByRole("radio", { name: "Wunsch" })).toHaveAttribute("aria-checked", "true");

  await page.getByRole("button", { name: "Speichern", exact: true }).click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0]?.levers?.budget_class_overrides).toEqual({ hh_groceries: "want" });
});

test("a rate left invalid on Anlagen does not block a save from Haushalt › Reserve, which keeps the old rate", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  const { posted } = await planWithScenarios(page);
  await serve(page, "/api/household-budget", () => budget({}));

  // Planung › Vermögen's „Annahme“ link opens the rates beside Anlagen's projection (§7.10 (a)).
  // A bookmark of the panel „Annahmen“ (`#d-annahmen-<group>`, before §7.10 (a)) opens the
  // group's new place: the reserve target's form on Reserve.
  await page.goto("/household#d-annahmen-reserve");
  await expect(page).toHaveURL(/\/household\?tab=reserve#d-reserve-ziel$/);
  await expect(page.getByRole("form", { name: "Reserve-Ziel ändern" })).toBeVisible();
  // On Anlagen too, from a tab that does not read the plan.
  await page.goto("/assets?tab=etf#d-annahmen-rendite");
  await expect(page).toHaveURL("/assets#rendite");
  await expect(page.getByRole("form", { name: "Rendite ändern" })).toBeVisible();

  await page.goto("/planning?section=vermoegen#annahme");
  await expect(page).toHaveURL("/assets#rendite");
  const rates = page.getByRole("form", { name: "Rendite ändern" });
  await rates.getByLabel("Fonds und Wertpapiere (% pro Jahr)").fill("80");
  await expect(rates.getByText("Zwischen −50 % und 50 % pro Jahr.")).toBeVisible();
  await expect(rates.getByRole("button", { name: "Speichern" })).toBeDisabled();

  // Each lever saves its own keys: the invalid rate left on Anlagen does not reach Reserve's.
  await navigateTo(page, "Haushalt");
  await page.getByRole("navigation", { name: "Bereiche" }).getByRole("link", { name: "Reserve", exact: true }).click();
  // 33d v5: the main card opens the reserve's panel, whose button opens „Reserve-Ziel ändern“.
  await page.locator(".reserve-main").click();
  await page.getByRole("complementary", { name: "Eure Reserve" }).getByRole("link", { name: "Reserve-Ziel ändern" }).click();
  const lever = page.getByRole("form", { name: "Reserve-Ziel ändern" });
  await lever.getByRole("button", { name: "Reserveziel erhöhen" }).click();
  const save = lever.getByRole("button", { name: "Speichern" });
  await expect(save).toBeEnabled();
  await save.click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0]?.levers?.reserve_target_months).toBe("6.5");
  expect(posted[0]?.levers?.value_change?.depot).toBe("0.05");
});

test("the reserve's own rate is typed in „Reserve-Ziel ändern“: out of range blocks the save, a rate and an empty field are saved with the depot's rate kept (D304)", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  const { posted } = await planWithScenarios(page);
  await serve(page, "/api/household-budget", () => budget({}));

  await page.goto("/household?tab=reserve#d-reserve-ziel");
  let lever = page.getByRole("form", { name: "Reserve-Ziel ändern" });
  let rate = lever.getByLabel("Zins der Reserve im Jahr");
  await expect(rate).toHaveValue("");
  await rate.fill("80");
  await expect(lever.getByText("Bitte einen Zins zwischen −1 und 10 % eintragen.")).toBeVisible();
  await expect(lever.getByRole("button", { name: "Speichern" })).toBeDisabled();
  expect(posted).toHaveLength(0);

  await rate.fill("2");
  await expect(lever.getByText("Bitte einen Zins zwischen −1 und 10 % eintragen.")).toHaveCount(0);
  await lever.getByRole("button", { name: "Speichern" }).click();
  await expect.poll(() => posted.length).toBe(1);
  expect(typeof posted[0]?.levers?.value_change?.reserve).toBe("string");
  expect(Number(posted[0]?.levers?.value_change?.reserve)).toBe(0.02);
  // The form changes the reserve's rate only.
  expect(posted[0]?.levers?.value_change?.depot).toBe("0.05");
  expect(posted[0]?.levers?.value_change?.crypto ?? null).toBeNull();
  // „Was zählt“ shows the saved rate (33d v5 frame 1).
  await expect(page.locator(".reserve-counts")).toContainText(/Zins 2\s?%/);

  // Emptied, the reserve has no rate again (it does not grow in the goal's walk).
  await page.goto("/household?tab=reserve#d-reserve-ziel");
  lever = page.getByRole("form", { name: "Reserve-Ziel ändern" });
  rate = lever.getByLabel("Zins der Reserve im Jahr");
  await expect(rate).toHaveValue("2");
  await rate.fill("");
  await lever.getByRole("button", { name: "Speichern" }).click();
  await expect.poll(() => posted.length).toBe(2);
  expect(posted[1]?.levers?.value_change?.reserve ?? null).toBeNull();
  expect(posted[1]?.levers?.value_change?.depot).toBe("0.05");
});

// --- Phone width, light and dark (phase 10 §7.9 (a)) -------------------------------------------

// One test per colour scheme, so each stays inside the test timeout.
for (const scheme of ["light", "dark"] as const) {
  test(`on the phone (${scheme}), Haushalt › Budget with a planned change, Durchspielen, Reserve, Anlagen and each lever's form scroll no page sideways`, async ({
    page,
    signedIn,
  }) => {
    void signedIn;
    const change = { code: "hh_restaurant" as const, monthly: "100.00", percent: null, from_month: FIRST, to_month: null, mean_at_save: "200.00" };
    await planWithScenarios(page, [savedDefault({ spending_changes: [change] })]);
    await serve(page, "/api/household-budget", () => budget({}));
    await page.setViewportSize({ width: 390, height: 844 });
    const pageWidth = () => page.evaluate(() => document.documentElement.scrollWidth);

    await page.emulateMedia({ colorScheme: scheme });
    // „Was übrig bleibt“: FALLBACK, not a normal month. Since Reserve was rebuilt as 33d v5
    // (1 Dec 2026) it renders only in the plan's own budget panel, shown when the month's budget
    // has no income figures, so the budget is served without them for this step only.
    await serve(page, "/api/household-budget", () => ({ ...budget({}), income: null }));
    await page.goto("/household#d-monatsbudget-rest");
    const rest = page.getByRole("region", { name: "Was übrig bleibt · im Monat" });
    // The saved plan's change shows its stretch of the coming months in the rest card.
    await expect(rest.getByTestId("rest-with-changes")).toContainText("1.260,00 €");
    await expect(page.getByTestId("planned-changes").first()).toContainText("mit 1 geplanten Änderung");
    await rest.getByRole("button", { name: "Wie gerechnet ›" }).click();
    await expect(rest.getByRole("region", { name: "So entsteht die Zahl" })).toBeVisible();
    expect(await pageWidth()).toBeLessThanOrEqual(390);
    await serve(page, "/api/household-budget", () => budget({}));

    // Durchspielen with the saved change's class open: each category is a stacked row on the
    // phone, and the planned Restaurant's field, its unit and its month are inside the screen
    // without a sideways scroll (Luis, 18 Nov 2026).
    await page.goto("/household?tab=durchspielen");
    // The saved change is a row of „Eure Änderungen“ (33e frame 5) and opens Wünsche's panel.
    await changesCard(page).getByRole("link", { name: /^Restaurant/ }).click();
    const wants = page.getByRole("dialog", { name: "Wünsche durchspielen" });
    await expect(wants).toBeVisible();
    for (const field of [
      page.getByLabel("Geplant pro Monat: Restaurant"),
      page.getByRole("group", { name: "Betrag oder Prozent: Restaurant" }),
      page.getByLabel("von: Restaurant"),
    ]) {
      await field.scrollIntoViewIfNeeded();
      const box = await field.boundingBox();
      expect(box).not.toBeNull();
      expect(box?.x ?? -1).toBeGreaterThanOrEqual(0);
      expect((box?.x ?? 0) + (box?.width ?? 999)).toBeLessThanOrEqual(390);
    }
    expect(await page.evaluate(() => window.scrollX)).toBe(0);
    expect(await pageWidth()).toBeLessThanOrEqual(390);
    await page.screenshot({ path: test.info().outputPath(`durchspielen-planned-${scheme}.png`) });

    await page.goto("/household?tab=reserve");
    // 33d v5: the reserve's panel from its main card; an old card panel's link opens it too.
    await page.locator(".reserve-main").click();
    await expect(page.getByRole("dialog", { name: "Eure Reserve" })).toContainText("Bedarf im Monat");
    expect(await pageWidth()).toBeLessThanOrEqual(390);
    await page.goto("/household?tab=reserve#d-reservekarte-bedarf");
    await expect(page.getByRole("dialog", { name: "Eure Reserve" })).toBeVisible();
    // The saved plan's change is named on Reserve, Ziel and Anlagen too (§7.10 (a) 6).
    await expect(page.getByTestId("planned-changes").first()).toContainText("mit 1 geplanten Änderung");
    expect(await pageWidth()).toBeLessThanOrEqual(390);

    await page.goto("/household?tab=ziel");
    await expect(page.getByTestId("planned-changes").first()).toContainText("mit 1 geplanten Änderung");
    expect(await pageWidth()).toBeLessThanOrEqual(390);

    await page.goto("/assets");
    // §7.16 (e), D327: the net worth in some years (which named the change) left Anlagen; the
    // rates stay as their own card.
    await expect(page.getByRole("region", { name: "Eure Renditeannahmen" })).toBeVisible();
    expect(await pageWidth()).toBeLessThanOrEqual(390);

    // Each lever's own form, opened by a cold load of its link (§7.10 (a) 7).
    for (const [url, name] of [
      ["/household?tab=reserve#reserve-ziel", "Reserve-Ziel ändern"],
      ["/household?tab=budget#puffer", "Puffer ändern"],
      ["/assets#rendite", "Rendite ändern"],
    ] as const) {
      await page.goto(url);
      const form = page.getByRole("form", { name });
      await expect(form).toBeVisible();
      // Since Reserve's rebuild (33d v5) „Reserve-Ziel ändern“ and „Puffer ändern“ open in the
      // detail panel, which slides in from the right for 0.22 s: measure once it has settled,
      // not mid-slide (a slow runner caught it at x + width = 516). The limit stays the screen.
      await expect
        .poll(async () => {
          const settled = await form.boundingBox();
          return settled == null ? 999 : settled.x + settled.width;
        })
        .toBeLessThanOrEqual(390);
      const box = await form.boundingBox();
      expect(box).not.toBeNull();
      expect(box?.x ?? -1).toBeGreaterThanOrEqual(0);
      expect((box?.x ?? 0) + (box?.width ?? 999)).toBeLessThanOrEqual(390);
      expect(await page.evaluate(() => window.scrollX)).toBe(0);
      expect(await pageWidth()).toBeLessThanOrEqual(390);
      await page.screenshot({ path: test.info().outputPath(`lever-${url.split("#")[1]}-${scheme}.png`) });
    }
  });
}
