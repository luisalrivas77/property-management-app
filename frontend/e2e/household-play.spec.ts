// Haushalt › Durchspielen (phase 10 §7.10 (a), D299; mockup 33e v23). The reads of the household
// plan (GET /household-plan, /health, /health/months, /household-budget, /household-goal), both
// previews and the scenario writes are mocked, since a workspace with three closed months needs a
// full ledger; every other read is the real API of a fresh workspace. Invented figures only.
//
// - A typed income and a typed category (each in its panel, mockup 33e v23) move „Was das
//   bewirkt“ through both previews, „Eure Änderungen“ counts the changes, and nothing is stored
//   until „Als Budget übernehmen“, which stores the income as its difference to today's mean and
//   the category as a spending change, beside the other levers, then folds the lasting change
//   into the fixed budget (POST /household-budget/fixed/adopt-changes, §7.15 ruling 2).
// - „Für alle übernehmen“ sets one month on every changed row; „Zurücksetzen“ drops the draft
//   and stores nothing.
// - Phone width, light and dark: no sideways scroll; a screenshot of the tab.
// - „Aufteilung ändern“ in Haushalt › Ziel's „Womit gerechnet wird“: prefilled from the
//   purchases, one share filling the other, saved with every other lever, held while the levers'
//   draft is unsaved (§7.11 (i) item 10).
// - „Noch nicht angelegt“ on Anlagen › Übersicht, per kind and in generic mode (item 11).
import type { Page, Route } from "@playwright/test";

import type { components } from "../src/api/types";
import { effectPeriods, mergePeriods, NO_PLAY, type PlayChanges } from "../src/components/playDraft";
import { expect, test } from "./support";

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
  const now = new Date();
  const day = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - back, 1));
  return day.toISOString().slice(0, 7);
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
              changes: [{ key: "hh_restaurant", budget_class: "want", before: "200.00", after: "100.00", difference: "-100.00" }],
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

const effect = (page: Page, key: string) => page.locator(`[data-effect="${key}"]`);
/** A row's lines per stretch of months, in the panel its „Was das bewirkt“ row opens (33e frame 9). */
const effectLines = (page: Page, key: string) => page.locator(`[data-effect-lines="${key}"]`);
/** „Eure Änderungen“ (33e frame 1). */
const changesCard = (page: Page) => page.getByRole("region", { name: "Eure Änderungen" });

/** A Durchspielen panel: beside the page on a computer, a dialog on the phone. */
function playPanel(page: Page, name: string) {
  return page.getByRole("complementary", { name }).or(page.getByRole("dialog", { name }));
}

/** Closes the panel a phone shows over the page (a computer keeps the page beside it). */
async function closeSheet(page: Page) {
  const sheet = page.getByRole("dialog");
  if ((await sheet.count()) > 0) {
    await sheet.getByRole("button", { name: "Schließen" }).first().click();
    await expect(sheet).toHaveCount(0);
  }
}

/** Opens a starting point's panel (33e frame 2): from „Was wollt ihr durchspielen?“ while nothing
 * is changed, else through „+ Etwas ändern“. */
async function openChange(page: Page, name: "Einkommen" | "Wünsche" | "Notwendiges" | "Einmaliges") {
  await expect(page.locator(".play-main")).toBeVisible();
  await closeSheet(page);
  const start = page.getByRole("region", { name: "Was wollt ihr durchspielen?" });
  if ((await start.count()) > 0) {
    await start.getByRole("link", { name: new RegExp(`^${name}`) }).click();
    return;
  }
  await page.getByRole("link", { name: /Etwas ändern/ }).click();
  await playPanel(page, "Etwas ändern").getByRole("link", { name: new RegExp(`^${name}`) }).click();
}

/** Opens a row of „Was das bewirkt“ into its panel. */
async function openEffect(page: Page, key: string) {
  await closeSheet(page);
  await effect(page, key).click();
}

// The stretches „Anlegbar pro Monat“ and „Sparquote“ show (playDraft.ts), as plain functions.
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

test("an income change with an end shows its months and the months after it in „Was das bewirkt“", async ({ page, signedIn }) => {
  void signedIn;
  await mockPlan(page);
  await page.goto("/household?tab=durchspielen");
  const end = HORIZON[2] ?? "";
  const after = HORIZON[3] ?? "";
  await openChange(page, "Einkommen");
  await page.getByLabel("Netto im Monat: angenommen").fill("5500");
  await page.getByLabel("Netto im Monat: bis").selectOption(end);
  await openChange(page, "Wünsche");
  await page.getByLabel("Geplant pro Monat: Restaurant").fill("100");

  // FIRST … end: (5,500 − 3,800) × 0.9 = 1,530 €; from the month after: (5,200 − 3,800) × 0.9 = 1,260 €.
  // „Gespart/Monat“ opens its lines per stretch of months (33e frame 9).
  await openEffect(page, "investable");
  const lines = effectLines(page, "investable").getByRole("row");
  await expect(lines).toHaveCount(2);
  await expect(lines.nth(0).getByRole("cell")).toHaveText(["1.170 €", "1.530 €"]);
  await expect(lines.nth(1).getByRole("cell")).toHaveText(["1.170 €", "1.260 €"]);
  await expect(effectLines(page, "investable")).toHaveAccessibleName(/^Gespart im Monat/);
  await expect(lines.nth(0).getByRole("rowheader")).toContainText(" bis ");
  await expect(lines.nth(1).getByRole("rowheader")).toHaveText(new RegExp(`^ab .*${after.slice(0, 4)}$`));
  // The savings rate too: 1,700 ÷ 5,500 = 30.9 %, then 1,400 ÷ 5,200 = 26.9 %.
  await openEffect(page, "rate");
  const rate = effectLines(page, "rate").getByRole("row");
  await expect(rate).toHaveCount(2);
  await expect(rate.nth(0).getByRole("cell").nth(1)).toHaveText("30,9 %");
  await expect(rate.nth(1).getByRole("cell").nth(1)).toHaveText("26,9 %");
  // The other rows keep one line.
  await expect(effect(page, "reserve").getByTestId("effect-with")).toHaveCount(1);
  await openEffect(page, "reserve");
  await expect(playPanel(page, "Reserve-Ziel")).toBeVisible();
  await expect(effectLines(page, "reserve")).toHaveCount(0);
});

test("a typed income and category move „Was das bewirkt“, and only „Als Budget übernehmen“ stores them", async ({ page, signedIn }) => {
  void signedIn;
  const { posted, planPreviews, goalPreviews, adopted } = await mockPlan(page);

  await page.goto("/household?tab=durchspielen");
  const tabs = page.getByRole("navigation", { name: "Bereiche" });
  await expect(tabs.getByRole("link", { name: "Durchspielen" })).toHaveAttribute("aria-current", "page");
  await expect(page.locator(".play-main")).toContainText("So wie jetzt");
  await expect(page.getByRole("region", { name: "Was wollt ihr durchspielen?" })).toBeVisible();
  // Today's figures before anything is typed: the main card opens today's saving.
  await page.locator(".play-main").click();
  await expect(page.getByTestId("saved-today")).toHaveText("1.170 €");
  await closeSheet(page);
  await expect(page.locator(".play-main")).toBeVisible();

  // The income row: an absolute amount against today's mean.
  await openChange(page, "Einkommen");
  await page.getByLabel("Netto im Monat: angenommen").fill("5500");
  // Wünsche opens into its categories; Restaurant to 100 €.
  await openChange(page, "Wünsche");
  await page.getByLabel("Geplant pro Monat: Restaurant").fill("100");

  // (5,500 − 3,800) × 0.9 = 1,530 € with the changes; today's column keeps 1,170 €.
  await expect(effect(page, "investable").getByTestId("effect-with")).toHaveText("1.530 €");
  await expect(effect(page, "investable").getByTestId("effect-today")).toHaveText("1.170 €");
  await expect(changesCard(page).locator(".play-count")).toHaveText("2");
  await expect(changesCard(page).getByRole("link", { name: /^(Einkommen|Restaurant)/ })).toHaveCount(2);
  // The goal is asked for the same levers, its spending counted as the household's own choice.
  await expect.poll(() => goalPreviews.length).toBeGreaterThan(0);
  expect(goalPreviews.at(-1)?.goal_choice?.spending).toBe("own");
  expect(planPreviews.at(-1)?.income_changes).toEqual([{ monthly_net: "300.00", from_month: FIRST, to_month: null, note_code: "other" }]);
  expect(posted).toHaveLength(0);
  expect(adopted).toHaveLength(0);

  // Another tab: Reserve (33d v5) opens with its main card. „Was mit dem Rest passiert“, whose
  // „Anlegbar“ this step read, left Reserve with the rebuild (1 Dec 2026); in a normal month it
  // has no place any more, so only the tab switch itself is checked here.
  await closeSheet(page);
  await tabs.getByRole("link", { name: "Reserve" }).click();
  await expect(tabs.getByRole("link", { name: "Reserve" })).toHaveAttribute("aria-current", "page");
  await expect(page.locator(".reserve-main")).toBeVisible();
  // The draft is still there on return: it lives in the provider the Haushalt tabs share.
  await tabs.getByRole("link", { name: "Durchspielen" }).click();
  await expect(changesCard(page).locator(".play-count")).toHaveText("2");
  await changesCard(page).getByRole("link", { name: /^Einkommen/ }).click();
  await expect(page.getByLabel("Netto im Monat: angenommen")).toHaveValue("5500,00");

  // „Als Budget übernehmen“ (§7.15 ruling 2): the changes kept, then folded into the budget.
  await closeSheet(page);
  await page.getByRole("button", { name: "Als Budget übernehmen" }).click();
  // 33e frame 13: the budget before → after, as the server previews the adopt
  const budgetCard = playPanel(page, "Als Budget übernehmen").getByRole("region", { name: "Haushalt › Monat › Budget" });
  await expect(budgetCard.getByText("Budget im Monat")).toBeVisible();
  await expect(budgetCard.getByText("Plan = Geplant gespart")).toBeVisible();
  await expect(budgetCard.getByText("Wünsche", { exact: true })).toBeVisible();
  await expect(budgetCard.getByText("Notwendiges", { exact: true })).toHaveCount(0); // it does not move
  await playPanel(page, "Als Budget übernehmen").getByRole("button", { name: "Übernehmen" }).click();
  await expect.poll(() => posted.length).toBe(1);
  await expect.poll(() => adopted.length).toBe(1);
  // The budget is written after the scenario is stored, from the stored scenario.
  expect(adopted[0]).toBe(1);
  const levers = posted[0]?.levers;
  expect(levers?.income_changes).toEqual([{ monthly_net: "300.00", from_month: FIRST, to_month: null, note_code: "other" }]);
  expect(levers?.spending_changes).toEqual([
    { code: "hh_restaurant", monthly: "100.00", percent: null, from_month: FIRST, to_month: null, mean_at_save: null },
  ]);
  // The other levers are kept as stored.
  expect(levers?.value_change?.depot).toBe("0.05");
  expect(levers?.reserve_target_months).toBe("6");
  expect(levers?.goal).toEqual(GOAL);
  // Kept: nothing is left in the draft, and today's figure is the new plan.
  await expect(page.getByRole("button", { name: "Als Budget übernehmen" })).toHaveCount(0);
  await expect(effect(page, "investable")).toHaveCount(0);
  await page.locator(".play-main").click();
  await expect(page.getByTestId("saved-today")).toHaveText("1.530 €");
});

test("behind the collision dialog the adopt panel keeps its cards; the answer writes the budget", async ({ page, signedIn }) => {
  void signedIn;
  const { posted, adopted } = await mockPlan(page, { collide: true });
  await page.goto("/household?tab=durchspielen");
  await openChange(page, "Wünsche");
  await page.getByLabel("Geplant pro Monat: Restaurant").fill("100");
  await closeSheet(page);
  await page.getByRole("button", { name: "Als Budget übernehmen" }).click();
  const panel = playPanel(page, "Als Budget übernehmen");
  await expect(panel.getByText("Budget im Monat")).toBeVisible();
  await panel.getByRole("button", { name: "Übernehmen" }).click();
  const ask = page.getByRole("dialog", { name: /Welcher Betrag gilt/ });
  await expect(ask).toBeVisible();
  expect(posted).toHaveLength(1);
  // The draft is kept by now; the panel behind still shows what it showed.
  // (the dialog is modal, so the panel is inert behind it: found by its classes, not its role)
  await expect(page.locator(".play-where")).toHaveCount(3);
  await expect(page.locator(".play-where").filter({ hasText: "Budget im Monat" })).toHaveCount(1);
  await ask.getByLabel(/Änderung/).check();
  await ask.getByRole("button", { name: "Speichern" }).click();
  await expect.poll(() => adopted.length).toBe(2);
});

test("„Für alle übernehmen“ sets one month on every changed row, and „Zurücksetzen“ stores nothing", async ({ page, signedIn }) => {
  void signedIn;
  const { posted, planPreviews, adopted } = await mockPlan(page);
  await page.goto("/household?tab=durchspielen");
  await openChange(page, "Einkommen");
  await page.getByLabel("Netto im Monat: angenommen").fill("5400");
  await openChange(page, "Wünsche");
  await page.getByLabel("Geplant pro Monat: Restaurant").fill("150");
  await expect(changesCard(page).locator(".play-count")).toHaveText("2");
  // A one-off keeps its own month: „Für alle übernehmen“ moves only the changed rows.
  const oneOffMonth = HORIZON[1] ?? "";
  await openChange(page, "Einmaliges");
  await page.getByRole("button", { name: "Betrag eintragen" }).click();
  const oneOff = page.getByRole("form", { name: "Einmaliger Betrag" });
  await oneOff.getByLabel("Monat").selectOption(oneOffMonth);
  await oneOff.getByLabel("Betrag (+ Einnahme, − Ausgabe)").fill("-2400");
  await oneOff.getByRole("button", { name: "Hinzufügen" }).click();
  await expect(changesCard(page).locator(".play-count")).toHaveText("3");

  const month = HORIZON[3] ?? "";
  await openChange(page, "Wünsche");
  await page.getByLabel("Ab wann gilt das?").selectOption(month);
  await page.getByRole("button", { name: "Für alle übernehmen" }).click();
  await openChange(page, "Einkommen");
  await expect(page.getByLabel("Netto im Monat: ab")).toHaveValue(month);
  await expect.poll(() => planPreviews.at(-1)?.income_changes?.[0]?.from_month).toBe(month);
  expect(planPreviews.at(-1)?.spending_changes?.[0]?.from_month).toBe(month);
  expect(planPreviews.at(-1)?.one_offs?.[0]?.month).toBe(oneOffMonth);
  // The effect rows read the month the changes start.
  await expect(effect(page, "investable")).toContainText("ab");

  // A row typed back to today's figure is no change (§7.10 (a) 3).
  await openChange(page, "Wünsche");
  await page.getByLabel("Geplant pro Monat: Restaurant").fill("200");
  await expect(changesCard(page).locator(".play-count")).toHaveText("2");
  await openChange(page, "Einkommen");
  await page.getByLabel("Netto im Monat: angenommen").fill("5200");
  await expect(changesCard(page).locator(".play-count")).toHaveText("1");
  // Each panel is its own step now, so a preview can be asked between the two rows: wait for the
  // one with both rows back.
  await expect.poll(() => planPreviews.at(-1)?.income_changes ?? []).toEqual([]);
  expect(planPreviews.at(-1)?.spending_changes ?? []).toEqual([]);

  await closeSheet(page);
  await page.getByRole("button", { name: "Zurücksetzen" }).click();
  await expect(page.getByRole("region", { name: "Was wollt ihr durchspielen?" })).toBeVisible();
  await openChange(page, "Einkommen");
  await expect(page.getByLabel("Netto im Monat: angenommen")).toHaveValue("");
  expect(posted).toHaveLength(0);
  expect(adopted).toHaveLength(0);
});

test("on the phone, Durchspielen scrolls no page sideways, light and dark", async ({ page, signedIn }) => {
  void signedIn;
  await mockPlan(page);
  await page.setViewportSize({ width: 390, height: 844 });
  const pageWidth = () => page.evaluate(() => document.documentElement.scrollWidth);
  const fitsTheWidth = async (field: ReturnType<Page["getByLabel"]>) => {
    await field.scrollIntoViewIfNeeded();
    const box = await field.boundingBox();
    expect(box).not.toBeNull();
    expect((box?.x ?? 0) + (box?.width ?? 999)).toBeLessThanOrEqual(390);
  };
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto("/household?tab=durchspielen");
    await openChange(page, "Einkommen");
    await page.getByLabel("Netto im Monat: angenommen").fill("5500");
    // An end on the income, so „Gespart/Monat“ shows two lines on the phone too.
    await page.getByLabel("Netto im Monat: bis").selectOption(HORIZON[2] ?? "");
    await fitsTheWidth(page.getByLabel("Netto im Monat: angenommen"));
    await openChange(page, "Wünsche");
    await page.getByLabel("Geplant pro Monat: Restaurant").fill("100");
    await fitsTheWidth(page.getByLabel("Geplant pro Monat: Restaurant"));
    await closeSheet(page);
    await expect(effect(page, "investable").getByTestId("effect-with")).toHaveText("1.530 €");
    await openEffect(page, "investable");
    await expect(effectLines(page, "investable").getByRole("row")).toHaveCount(2);
    expect(await page.evaluate(() => window.scrollX)).toBe(0);
    expect(await pageWidth()).toBeLessThanOrEqual(390);
    await closeSheet(page);
    expect(await pageWidth()).toBeLessThanOrEqual(390);
    await page.screenshot({ path: test.info().outputPath(`durchspielen-${scheme}.png`), fullPage: true });
  }
  // The computer width, once, for the record.
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/household?tab=durchspielen");
  await expect(page.locator(".play-main")).toBeVisible();
  expect(await pageWidth()).toBeLessThanOrEqual(1280);
  await page.screenshot({ path: test.info().outputPath("durchspielen-desktop.png"), fullPage: true });
});

// „Aufteilung ändern“ in „Womit gerechnet wird“ on Haushalt › Ziel (phase 10 §7.11 (i) item 10,
// (a) 2): GET /household-plan carries the effective split and the prefill from the purchases;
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
  await expect(page.getByRole("heading", { name: "Positionen" })).toBeVisible();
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
