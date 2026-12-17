// The household's key figures and plan (docs/phases/phase-9.md §14, step 3; mockups 12, 12b,
// 12c, 13, 13b). The reads of phase 9 (GET /health, /health/months, /household-plan) and the
// scenario writes are mocked, since a workspace with three closed months needs a full ledger;
// every other read is the real API of a fresh workspace. Synthetic figures only.
//
// - Since phase 10 §7.6 (Finanzielle Gesundheit) Haushalt's Kennzahlen are its three figures,
//   each with its dot against the standard limits until the household stores its own with
//   „Grenzen ändern“; a band stored for a figure no longer shown is kept. (Until then no figure
//   had a colour before „Übernehmen“, phase 9 D250.)
// - The plan's rate fields start empty with no placeholder, and the projection of the net worth
//   appears only once a rate is saved (D247): the app proposes none.
// - Below three closed months both screens show what holds the next month open, as to-dos whose
//   buttons work (D231, 12c).
// - Every figure opens what it is made of: its months, each a link to that month on Haushalt.
// - Since phase 10 §7.6 the reserve, the limits and the Kennzahlen are on Haushalt, and the
//   month-end card, the split of the assets and „Vermögen im Verlauf“ on Anlagen › Übersicht; an
//   old link `/?month_end=…` is forwarded there.
//
// §15.2's worked example (the figures of health_worked.yaml on screen) is not here: it needs the
// fixture's ledger seeded through the API, and the backend test of that fixture covers the
// figures themselves.
import type { Page, Route } from "@playwright/test";

import type { components } from "../src/api/types";
import { expect, test } from "./support";
import { berlinMonth } from "./berlin";

type Health = components["schemas"]["Health"];
type HealthMonthView = components["schemas"]["HealthMonthView"];
type HealthTodo = components["schemas"]["HealthTodo"];
type HouseholdMonth = components["schemas"]["HouseholdMonth"];
type HouseholdPlan = components["schemas"]["HouseholdPlan"];
type HouseholdScenario = components["schemas"]["HouseholdScenario"];
type HouseholdScenarioCreate = components["schemas"]["HouseholdScenarioCreate"];
type SnapshotResult = components["schemas"]["SnapshotResult"];
type Verdict = components["schemas"]["Verdict"];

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

const WORKSPACE = "00000000-0000-4000-8000-000000000901";
const SAVINGS = "00000000-0000-4000-8000-000000000902";
const FLAT = "00000000-0000-4000-8000-000000000903";

/** YYYY-MM, `back` months before the current one. */
function monthsBack(back: number): string {
  return berlinMonth(-back);
}

function householdMonth(month: string, income = "5200.00", spending = "3900.00"): HouseholdMonth {
  const saved = (Number(income) - Number(spending)).toFixed(2);
  return {
    month,
    private_income: income,
    private_spending: spending,
    one_off_spending: "0.00",
    regular_spending: spending,
    rental_result: "0.00",
    rental_cash: "0.00",
    income,
    spending,
    saved,
    principal: "0.00",
    invested_property: "0.00",
    invested: "0.00",
    free_cash: saved,
    savings_rate: (Number(saved) / Number(income)).toFixed(4),
  };
}

function monthView(month: string, closed: boolean, todos: HealthTodo[] = []): HealthMonthView {
  return { month, household: householdMonth(month), closed: { month, closed, todos } };
}

const TOO_FEW: HealthTodo = {
  code: "too_few_months",
  text: "Erst 1 Monat ist abgeschlossen; die Durchschnitte brauchen 3.",
  action: "Zu prüfen öffnen",
  href: "/inbox",
};

const TEXTS = { question: "Frage", headline: "Kurzfassung", why: "Warum", reference: "Bezugspunkt" };

/** Finanzielle Gesundheit as rules/verdict states it for these figures: the savings rate of 25 %
 * good on the standard limits (ok once the household's own green of 30 % is stored), the reserve
 * between half its target and the target, the loans' 15,4 % good. Below three closed months every
 * figure is missing. */
function verdictOf(enough: boolean, ownSavingsGreen: boolean): Verdict {
  if (!enough) {
    return {
      word: "too_little_data",
      weakest: "savings_rate",
      line: "Noch zu wenig abgeschlossene Monate.",
      parts: [
        { figure: "savings_rate", state: "missing", no_loan: false, ...TEXTS },
        { figure: "reserve", state: "missing", no_loan: false, ...TEXTS },
        { figure: "debt_service_ratio", state: "missing", no_loan: false, ...TEXTS },
      ],
      todos: [TOO_FEW],
    };
  }
  return {
    word: "good",
    weakest: "reserve",
    line: "Am knappsten: die Reserve.",
    parts: [
      {
        figure: "savings_rate",
        state: ownSavingsGreen ? "ok" : "good",
        value: "0.2500",
        good: ownSavingsGreen ? "0.30" : "0.10",
        strained: "0",
        good_origin: ownSavingsGreen ? "household" : "default",
        strained_origin: "default",
        origin: ownSavingsGreen ? "household" : "default",
        no_loan: false,
        ...TEXTS,
      },
      {
        figure: "reserve",
        state: "ok",
        amount: "12000.00",
        months: "3.08",
        target: "23400.00",
        target_months: "6",
        strained: "0.5",
        strained_amount: "11700.00",
        strained_origin: "default",
        origin: "default",
        no_loan: false,
        ...TEXTS,
      },
      {
        figure: "debt_service_ratio",
        state: "good",
        value: "0.1538",
        good: "0.30",
        strained: "0.40",
        good_origin: "default",
        strained_origin: "default",
        origin: "default",
        no_loan: false,
        ...TEXTS,
      },
    ],
    todos: [],
  };
}

function health(window: string[], options: { coloured?: boolean } = {}): Health {
  const enough = window.length >= 3;
  return {
    as_of: "2026-11-18",
    window: { months: window, enough },
    savings_rate: enough
      ? {
          saved: "3900.00",
          income: "15600.00",
          one_off_spending: "0.00",
          principal: "0.00",
          rate: "0.2500",
          rate_regular: "0.2500",
          rate_without_principal: "0.2500",
          one_offs_left_out: true,
          months: window.map((month) => ({ month, rate: "0.2500" })),
        }
      : null,
    reserve: enough
      ? {
          accounts: [{ account_id: SAVINGS, kind: "bank_savings", balance: "12000.00", as_of: "2026-10-31", origin: "default" }],
          amount: "12000.00",
          need: "3900.00",
          need_basis: "needs",
          months: "3.08",
          target_months: "6",
          target: "23400.00",
          gap: "11400.00",
          state: "below",
        }
      : null,
    debt: enough
      ? {
          properties: [
            { property_id: FLAT, loan_balance: "200000.00", estimate: "300000.00", estimate_source: "purchase_price", ltv: "0.6667" },
          ],
          liabilities: "200000.00",
          gross_assets: "312000.00",
          debt_ratio: "0.6410",
          interest: "1500.00",
          principal: "900.00",
          debt_service_year: "9600.00",
          income_year: "62400.00",
          debt_service_ratio: "0.1538",
          debt_to_income: "3.2051",
          months: 3,
        }
      : null,
    marks: {
      savings_rate: {
        figure: "savings_rate",
        colour: options.coloured ? "green" : null,
        red: options.coloured ? "0" : null,
        origin: options.coloured ? "source" : null,
        texts: [],
      },
    },
    proposals: [{ figure: "savings_rate", direction: "higher", red: { value: "0", origin: "source" } }],
    todos: enough
      ? options.coloured
        ? []
        : [{ code: "bands_unconfirmed", text: "Eure Ampel-Grenzen fehlen.", action: "Grenzen festlegen", href: "/" }]
      : [TOO_FEW],
    verdict: verdictOf(enough, options.coloured ?? false),
  };
}

function scenario(id: string, body: HouseholdScenarioCreate): HouseholdScenario {
  return { ...body, id, workspace_id: WORKSPACE, created_at: "2026-11-18T09:00:00Z", created_by: null };
}

function plan(window: string[], scenarioId: string | null, depot: string | null): HouseholdPlan {
  const last = window[window.length - 1] ?? null;
  return {
    as_of: "2026-11-18",
    scenario_id: scenarioId,
    levers: {
      reserve_target_months: "6",
      buffer_percent: "10",
      horizon_months: 60,
      net_worth_years: 10,
      value_change: { depot, crypto: null },
    },
    newest_closed: last,
    surplus: {
      rows: [
        { key: "mean_income", amount: "5200.00" },
        { key: "mean_regular_spending", amount: "-3900.00" },
        { key: "free_cash", amount: "1300.00" },
        { key: "buffer", amount: "130.00" },
        { key: "investable", amount: "1170.00" },
      ],
    },
    months: [],
    projection:
      depot === null
        ? { points: [], todos: [] }
        : {
            start: total(`${last}-28`, "20000.00"),
            points: [total("2027-09-30", "35000.00"), total("2028-09-30", "51000.00")],
            assumptions: [{ kind: "depot_rate", value: depot, scenario_id: scenarioId ?? "", created_at: "2026-11-18T09:00:00Z" }],
            todos: [],
          },
    todos:
      depot === null
        ? [
            {
              code: "rate_missing",
              text: "Für die Rechnung zu eurem Vermögen fehlt eure Annahme zur Wertänderung.",
              action: "Annahme eintragen",
              href: "/planning?tab=haushalt",
            },
          ]
        : [],
  };
}

function total(on: string, amount: string): components["schemas"]["ProjectionPoint"] {
  return {
    on,
    bank: amount,
    depot: "0.00",
    crypto: "0.00",
    property: "0.00",
    loans: "0.00",
    other_liabilities: "0.00",
    total: amount,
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

/** The scenario history and its writes: each POST becomes the default in force; `initial` is the
 * history before the test. */
async function scenarios(page: Page, initial: HouseholdScenario[] = []): Promise<HouseholdScenarioCreate[]> {
  const posted: HouseholdScenarioCreate[] = [];
  const rows: HouseholdScenario[] = [...initial];
  await page.route(
    (url) => url.pathname === "/api/household-scenarios",
    async (route: Route) => {
      if (route.request().method() === "POST") {
        const body = route.request().postDataJSON() as HouseholdScenarioCreate;
        posted.push(body);
        const row = scenario(`00000000-0000-4000-8000-00000000091${posted.length}`, body);
        rows.push(row);
        return route.fulfill({ status: 201, json: row });
      }
      return route.fulfill({ json: rows });
    },
  );
  return posted;
}

async function monthsOf(page: Page, views: (from: string, to: string) => HealthMonthView[]): Promise<void> {
  await serve(page, "/api/health/months", (url) =>
    views(url.searchParams.get("from") ?? "", url.searchParams.get("to") ?? ""),
  );
}

test("„Finanzielle Gesundheit“ is Übersicht's: Monat shows none, and an old link to a figure or its limits lands there", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  // 33a v12 (Luis, 30 Nov 2026): „the financial health card should be removed from monat“. The
  // dots, the limits and their form are Übersicht's (33k), tested in overview-panels.spec.ts.
  const window = [monthsBack(4), monthsBack(3), monthsBack(2)];
  await scenarios(page);
  await serve(page, "/api/health", () => health(window));
  await serve(page, "/api/health/net-worth-series", () => []);
  await monthsOf(page, (from, to) => window.filter((month) => month >= from && month <= to).map((month) => monthView(month, true)));
  await page.goto("/household");
  await expect(page.getByRole("link", { name: /^Einkommen im/ })).toBeVisible();
  await expect(page.getByRole("region", { name: "Finanzielle Gesundheit" })).toHaveCount(0);
  await expect(page.locator("a.health-mini")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Grenzen ändern" })).toHaveCount(0);

  // An old link arrives by a cold load, not a hash change on the open page.
  await page.goto("about:blank");
  await page.goto("/household#d-kennzahl-savings_rate");
  await expect(page).toHaveURL(/\/#d-kachel-gesundheit$/);
  await page.goto("about:blank");
  await page.goto("/household#ampel-grenzen");
  await expect(page).toHaveURL(/\/#d-kachel-grenzen$/);
});

test("Übersicht's „Grenzen“ keeps the default's budget targets and class moves", async ({ page, signedIn }) => {
  void signedIn;
  // The limits' form left Monat for Übersicht (33a v12, 33k); a save there writes a new default
  // that must keep every other lever, the budget's targets and class moves among them.
  const window = [monthsBack(4), monthsBack(3), monthsBack(2)];
  const saved = scenario("00000000-0000-4000-8000-000000000900", {
    name: "Standard",
    is_default: true,
    withdrawn: false,
    supersedes_id: null,
    levers: {
      reserve_target_months: "6",
      buffer_percent: "10",
      horizon_months: 60,
      net_worth_years: 10,
      value_change: { depot: null, crypto: null },
      budget_targets: { needs_max: "0.50", wants_max: "0.30", saving_min: "0.20", housing_max: null },
      budget_class_overrides: { hh_groceries: "want" },
    },
  });
  const posted = await scenarios(page, [saved]);
  await serve(page, "/api/health", () => health(window, { coloured: posted.length > 0 }));
  await serve(page, "/api/health/net-worth-series", () => []);

  await page.goto("/#d-kachel-grenzen");
  const limits = page.getByRole("complementary", { name: "Grenzen" });
  const form = limits.getByRole("form", { name: "Grenzen der drei Fragen" });
  await form.getByRole("textbox", { name: "Sparquote · gut ab" }).fill("30");
  await form.getByRole("button", { name: "Speichern" }).click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0]?.supersedes_id).toBe(saved.id);
  expect(posted[0]?.levers?.budget_targets).toEqual({ needs_max: "0.50", wants_max: "0.30", saving_min: "0.20", housing_max: null });
  expect(posted[0]?.levers?.budget_class_overrides).toEqual({ hh_groceries: "want" });
});

test("the rate fields start empty, and the rate shows once it is saved", async ({ page, signedIn }) => {
  void signedIn;
  const window = [monthsBack(4), monthsBack(3), monthsBack(2)];
  const posted = await scenarios(page);
  await serve(page, "/api/health", () => health(window));
  await monthsOf(page, () => window.map((month) => monthView(month, true)));
  await serve(page, "/api/household-plan", () => {
    const last = posted[posted.length - 1];
    return plan(window, last ? `scenario-${posted.length}` : null, last?.levers?.value_change?.depot ?? null);
  });

  // Planung › Vermögen's old link lands on the rates card on Anlagen › Übersicht (phase 10
  // §7.9 (a); the net worth in some years left the tab, §7.16 (e), D327).
  await page.goto("/planning?section=vermoegen");
  await expect(page).toHaveURL("/assets#annahme");
  const card = page.getByRole("region", { name: "Eure Renditeannahmen" });
  await expect(card.getByText("Annahme fehlt")).toBeVisible();
  // The server's to-do href (`/planning?tab=haushalt`, rules/plan) opens the rates beside the
  // card itself (§7.10 (a) 7, D299: the panel „Annahmen“ is gone).
  const enter = card.getByRole("link", { name: "Annahme eintragen" });
  await expect(enter).toHaveAttribute("href", "#rendite");
  await expect(card.getByText(/nach eurer Annahme:/)).toHaveCount(0);
  await enter.click();

  const form = card.getByRole("form", { name: "Rendite ändern" });
  await expect(form).toBeVisible();
  const depot = form.getByLabel("Fonds und Wertpapiere (% pro Jahr)");
  const crypto = form.getByLabel("Krypto (% pro Jahr)");
  for (const field of [depot, crypto]) {
    await expect(field).toHaveValue("");
    await expect(field).not.toHaveAttribute("placeholder");
  }
  // Nothing typed yet: nothing to save.
  await expect(form.getByRole("button", { name: "Speichern" })).toBeDisabled();

  // An entry the field cannot take: no save until it is fixed (review C).
  await depot.fill("60");
  await expect(form.getByText("Zwischen −50 % und 50 % pro Jahr.")).toBeVisible();
  await expect(form.getByRole("button", { name: "Speichern" })).toBeDisabled();
  expect(posted).toHaveLength(0);
  await depot.fill("5");
  await form.getByRole("button", { name: "Speichern" }).click();
  await expect.poll(() => posted.length).toBe(1);
  expect(Number(posted[0]?.levers?.value_change?.depot)).toBe(0.05);
  expect(posted[0]?.levers?.value_change?.crypto ?? null).toBeNull();
  // Saved: the form closes and says where the old version went.
  await expect(form).toHaveCount(0);
  await expect(card.getByText(/Gespeichert als neue Fassung eures Plans/)).toBeVisible();

  await expect(card.getByText(/^Fonds und Wertpapiere: 5(,0)? % pro Jahr, eingetragen/)).toBeVisible();
  await expect(card.getByText("Annahme fehlt")).toHaveCount(0);
});

test("below three closed months both screens show what holds the next month open, with working buttons", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  const window = [monthsBack(3)];
  const shown = monthsBack(2);
  const monthEnd: HealthTodo = {
    code: "month_end_missing",
    text: "Der Monatsabschluss fehlt.",
    action: "Monatsabschluss festhalten",
    href: "/?month_end=2026-10-31",
  };
  const snapshots: unknown[] = [];
  await page.route(
    (url) => url.pathname === "/api/net-worth/snapshots",
    (route: Route) => {
      snapshots.push(route.request().postDataJSON());
      const result: SnapshotResult = { outcome: "written", as_of: "2026-10-31", unvalued_positions: 0 };
      return route.fulfill({ status: 201, json: result });
    },
  );
  await scenarios(page);
  await serve(page, "/api/health", () => health(window));
  await monthsOf(page, (from, to) =>
    [...new Set([...window, shown])]
      .filter((month) => month >= from && month <= to)
      .map((month) =>
        // GET /health/months writes the month-end to-do's link to Anlagen (phase 10 §7.6); the
        // plan's (rules/plan) keeps `/?month_end=`. Both are the button.
        month === shown ? monthView(month, false, [{ ...monthEnd, href: "/assets?month_end=2026-10-31" }]) : monthView(month, true),
      ),
  );
  await serve(page, "/api/household-plan", () => ({ ...plan(window, null, null), surplus: null, todos: [TOO_FEW, monthEnd] }));
  // GET /household-budget below three closed months: no income, no lines, the to-do instead.
  await serve(page, "/api/household-budget", () => ({
    as_of: "2026-11-30",
    window: { months: window, enough: false },
    income: null,
    lines: [],
    todos: [TOO_FEW],
  }));

  await serve(page, "/api/household/differences", (url) => ({
    month: url.searchParams.get("month") ?? "",
    final: true,
    enough: false,
    baseline: [],
    categories: [],
    figures: { income: "0.00", spending: "0.00", one_off: "0.00", one_off_year: "0.00", one_offs: [], groups: [] },
  }));
  // The budget (12c; Planung › Haushalt until phase 10 §7.9 (a), Haushalt › Budget until §7.14,
  // whose old links land in Monat's budget panel): no figure, the to-dos instead.
  await page.goto("/planning?tab=haushalt");
  await expect(page).toHaveURL("/household#d-monatsbudget-offen");
  const card = page.getByRole("region", { name: "Noch zu wenige abgeschlossene Monate" });
  await expect(card).toContainText("1 von 3 Monaten");
  await expect(page.getByText("Anlegbar pro Monat")).toHaveCount(0);
  await card.getByRole("button", { name: "Monatsabschluss festhalten" }).click();
  await expect.poll(() => snapshots).toEqual([{ as_of: "2026-10-31" }]);

  // Haushalt: the month from ?monat=, no averages, the to-dos of the month after the window.
  await page.goto(`/household?monat=${shown}`);
  await expect(page.getByRole("combobox", { name: "Monat" })).toHaveValue(shown);
  const averages = page.getByRole("region", { name: "Noch keine Durchschnitte" });
  await expect(averages.getByRole("button", { name: "Monatsabschluss festhalten" })).toBeVisible();
  // The income card (§7.14, mockup 33a) says from when there is a mean; the server's
  // GET /household/differences has none below three closed months (served below).
  await expect(page.getByRole("link", { name: /^Einkommen im/ })).toContainText("Schnitt ab 3 abgeschlossenen Monaten");
  await averages.getByRole("link", { name: "Zu prüfen öffnen" }).click();
  await expect(page).toHaveURL("/inbox");
});

test("„Was übrig bleibt“ (in the plan's budget panel, a fallback since 33d v5) opens what it is made of, and a month opens Haushalt with its averages, the flat and its closing", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  const window = [monthsBack(4), monthsBack(3), monthsBack(2)];
  const first = window[0] ?? "";
  await scenarios(page);
  await serve(page, "/api/health", () => health(window));
  await serve(page, "/api/health/net-worth-series", () => []);
  // The first month: the flat lost 250 € on the rental account, and its stored closing differs.
  await monthsOf(page, (from, to) =>
    window
      .filter((month) => month >= from && month <= to)
      .map((month) => {
        const view = monthView(month, true);
        if (month !== first) return view;
        return {
          ...view,
          household: { ...view.household, rental_result: "-250.00" },
          snapshot_id: "00000000-0000-4000-8000-000000000904",
          stored: householdMonth(month, "5000.00", "3900.00"),
        };
      }),
  );
  await serve(page, "/api/household-plan", () => plan(window, null, null));
  // The month's figures against the mean over the 3 closed months come from
  // GET /household/differences since §7.14 (D269), no longer from the browser.
  await serve(page, "/api/household/differences", (url) => ({
    month: url.searchParams.get("month") ?? first,
    final: true,
    enough: true,
    baseline: window,
    categories: [],
    figures: {
      income: "5200.00",
      income_mean: "5200.00",
      income_difference: "0.00",
      spending: "0.00",
      spending_mean: "0.00",
      spending_difference: "0.00",
      one_off: "0.00",
      one_off_year: "0.00",
      one_offs: [],
      groups: [],
    },
  }));

  // FALLBACK, not a normal month: since Reserve was rebuilt as 33d v5 (1 Dec 2026), „Was übrig
  // bleibt“ renders only in the plan's own budget panel, which the page shows when the month's
  // budget has no income figures (a month with them opens 33a v12's „Euer Budget“, without it).
  // The month's budget is served without its income to keep the card's sources under test.
  await page.route(
    (url) => url.pathname === "/api/household-budget",
    async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      // A request still in flight when the test ends is disposed with the context: not a failure.
      try {
        const response = await route.fetch();
        return await route.fulfill({ response, json: { ...((await response.json()) as object), income: null } });
      } catch (error) {
        if (page.isClosed() || String(error).includes("disposed") || String(error).includes("Test ended")) return;
        throw error;
      }
    },
  );

  // The figures' panels left Monat with „Finanzielle Gesundheit“ (33a v12): Übersicht's now.
  // An old Planung link lands on Monat's budget panel (frame 12).
  await page.goto("/planning?section=anlegen");
  await expect(page).toHaveURL("/household#d-monatsbudget-rest");
  await expect(page.getByRole("complementary", { name: "Euer Budget" })).toBeVisible();
  const rest = page.getByRole("region", { name: "Was übrig bleibt · im Monat" });
  await rest.getByRole("button", { name: "Wie gerechnet ›" }).click();
  const made = rest.getByRole("region", { name: "So entsteht die Zahl" });
  const rows = made.locator("details");
  await expect(rows).toHaveCount(3); // mean income, mean regular spending, free cash; the buffer and the result have none
  for (const row of await rows.all()) {
    await row.locator("summary").click();
    for (const month of window) {
      await expect(row.locator(`a[href="/household?monat=${month}"]`)).toBeVisible();
    }
  }
  // A month opens Haushalt on that month: the mean over the 3 closed months on the income card
  // (its months are the card's span since §7.14, mockup 33a), and the chip of a month changed
  // since its closing.
  await rows.first().locator(`a[href="/household?monat=${first}"]`).click();
  await expect(page).toHaveURL(`/household?monat=${first}`);
  await expect(page.getByRole("combobox", { name: "Monat" })).toHaveValue(first);
  await expect(page.getByRole("link", { name: /^Einkommen im/ })).toContainText(/Ø \S+–\S+ 5\.200 €/);
  await expect(page.getByRole("link", { name: /^Einkommen im/ })).not.toContainText("Schnitt ab 3 abgeschlossenen Monaten");
  await expect(page.getByRole("region", { name: "Noch keine Durchschnitte" })).toHaveCount(0);
  // The chip „Geändert seit dem Abschluss“ opens the stored figures beside today's (33a v12:
  // why, then a table of „Gespeichert“ and „Heute“).
  await page.getByRole("link", { name: /^Geändert seit dem Abschluss/ }).click();
  const chip = page.getByRole("complementary", { name: "Geändert seit dem Abschluss" });
  await expect(chip.getByRole("table")).toContainText(/Einkommen\s*5\.000 €\s*5\.200 €/);
});

test("on the phone, Haushalt › Monat's cards and the income's side panel fit, light and dark", async ({ page, signedIn }) => {
  void signedIn;
  const window = [monthsBack(4), monthsBack(3), monthsBack(2)];
  await scenarios(page);
  await serve(page, "/api/health", () => health(window));
  await serve(page, "/api/health/net-worth-series", () => []);
  await monthsOf(page, (from, to) => window.filter((month) => month >= from && month <= to).map((month) => monthView(month, true)));
  await page.setViewportSize({ width: 390, height: 844 });
  const backgrounds: string[] = [];
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto("about:blank");
    await page.goto(`/household?monat=${monthsBack(2)}`);
    // The income card leads Monat since §7.14 (mockup 33a).
    await expect(page.getByRole("link", { name: /^Einkommen im/ })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await page.screenshot({ path: test.info().outputPath(`monat-${scheme}.png`), fullPage: true });

    // The income card's panel slides in as a dialog and fits too.
    await page.getByRole("link", { name: /^Einkommen im/ }).click();
    const sheet = page.getByRole("dialog");
    await expect(sheet).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    backgrounds.push(await page.evaluate(() => getComputedStyle(document.body).backgroundColor));
    await page.screenshot({ path: test.info().outputPath(`monat-income-${scheme}.png`) });
  }
  expect(backgrounds[0]).not.toEqual(backgrounds[1]);
});

test("the month-end card, the split and the net worth over time are on Anlagen, and an old link lands there", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  const window = [monthsBack(4), monthsBack(3), monthsBack(2)];
  const snapshots: unknown[] = [];
  await page.route(
    (url) => url.pathname === "/api/net-worth/snapshots",
    (route: Route) => {
      if (route.request().method() !== "POST") return route.fallback();
      snapshots.push(route.request().postDataJSON());
      const result: SnapshotResult = { outcome: "written", as_of: "2026-10-31", unvalued_positions: 0 };
      return route.fulfill({ status: 201, json: result });
    },
  );
  await scenarios(page);
  await serve(page, "/api/health", () => ({
    ...health(window),
    split: { property: "0.9615", bank: "0.0385" },
    series: [{ month_end: "2026-09-30", total: "112000.00", change: "1300.00", saved: "1300.00", other: "0.00" }],
  }));

  // A month-end to-do's old link on Übersicht opens the card on Anlagen › Übersicht.
  await page.goto("/?month_end=2026-10-31");
  await expect(page).toHaveURL("/assets?month_end=2026-10-31");
  const card = page.getByRole("region", { name: /^Monatsabschluss zum / });
  await card.getByRole("button", { name: "Monatsabschluss festhalten" }).click();
  await expect.poll(() => snapshots).toEqual([{ as_of: "2026-10-31" }]);

  // „Vermögen im Verlauf“ left Übersicht (§7.6) and Anlagen › Übersicht (§7.16 (e), D327); the
  // start page's net-worth card shows the month-ends.
  await page.goto("/assets");
  await expect(page.getByRole("region", { name: /^Monatsabschluss zum / })).toHaveCount(0);
  await expect(page.getByRole("region", { name: "Vermögen im Verlauf" })).toHaveCount(0);
  await page.goto("/");
  await expect(page.getByRole("region", { name: "Vermögen im Verlauf" })).toHaveCount(0);
  await expect(page.getByRole("region", { name: "Liquiditätsreserve" })).toHaveCount(0);
});

test("„Anders als sonst“ follows the chosen month, names each group's difference and opens its payments", async ({ page, signedIn }) => {
  void signedIn;
  // Phase 10 §7.13 (b) 2, D314: GET /household/differences?month= per chosen month, a row per
  // category („Supermarkt +84,00 €“), each opening its payments (GET /household/month-lines?month=, §7.21 (d)).
  const window = [monthsBack(5), monthsBack(4), monthsBack(3), monthsBack(2)];
  const newest = window[window.length - 1] ?? "";
  const asked: string[] = [];
  const payment = (id: string, day: string, payee: string, amount: string, oneOff = false): components["schemas"]["CategoryPayment"] => ({
    allocation_id: `00000000-0000-4000-8000-00000000092${id}`,
    transaction_id: `00000000-0000-4000-8000-00000000093${id}`,
    account_id: SAVINGS,
    account_label: "Girokonto A",
    booked_on: `${newest}-${day}`,
    payee,
    purpose: "",
    category: "hh_restaurant",
    amount,
    one_off: oneOff,
  });
  const differenceOf = (month: string): components["schemas"]["CategoryDifferences"] => ({
    month,
    final: month !== monthsBack(0),
    enough: true,
    baseline: window.slice(0, 3),
    categories:
      month === newest
        ? [
            { category: "hh_restaurant", group: "dining", amount: "180.00", mean: "25.00", difference: "155.00", words: "more" },
            { category: "hh_fuel", group: "mobility", amount: "20.00", mean: "100.00", difference: "-80.00", words: "less" },
            { category: "hh_supermarket", group: "groceries", amount: "384.00", mean: "300.00", difference: "84.00", words: "more" },
            { category: "hh_streaming", group: "media", amount: "40.00", mean: "15.00", difference: "25.00", words: "more" },
          ]
        : [],
    // 33a v12 frame 1: the card's rows are the spending groups that hold a named difference.
    figures: {
      income: "5200.00",
      spending: "624.00",
      one_off: "0.00",
      one_off_year: "0.00",
      one_offs: [],
      groups:
        month === newest
          ? [
              { group: "dining", amount: "180.00", mean: "25.00", difference: "155.00", named: true },
              { group: "mobility", amount: "20.00", mean: "100.00", difference: "-80.00", named: true },
              { group: "groceries", amount: "384.00", mean: "300.00", difference: "84.00", named: true },
              { group: "media", amount: "40.00", mean: "15.00", difference: "25.00", named: true },
            ]
          : [],
    },
  });
  await scenarios(page);
  await serve(page, "/api/health", () => health(window));
  await serve(page, "/api/health/net-worth-series", () => []);
  await monthsOf(page, (from, to) => window.filter((month) => month >= from && month <= to).map((month) => monthView(month, true)));
  await serve(page, "/api/household-plan", () => plan(window, null, null));
  await serve(page, "/api/household/differences", (url) => {
    const month = url.searchParams.get("month") ?? "";
    asked.push(month);
    return differenceOf(month);
  });
  // §7.21 (d), D347: the month's categories in one read
  await serve(page, "/api/household/month-lines", (url) => ({
    month: url.searchParams.get("month"),
    lines: [
      {
        month: url.searchParams.get("month"),
        category: "hh_restaurant",
        group: "dining",
        total: "180.00",
        regular: "60.00",
        payments: [payment("1", "10", "Pizzeria Beispiel", "120.00", true), payment("2", "11", "Café Muster", "60.00")],
      },
    ],
  }));

  // Monat opens on the month running today; nothing differs yet, so the card says so (§7.13
  // follow-up: it had disappeared).
  await page.goto("/household");
  await expect(page.getByRole("link", { name: /^Einkommen im/ })).toBeVisible();
  await expect.poll(() => asked).toContain(monthsBack(0));
  const running = page.getByRole("region", { name: "Anders als sonst" });
  await expect(running).toContainText("Bisher nichts Auffälliges");
  await expect(running.locator("a.k-crow")).toHaveCount(0);

  // The chosen month's own differences (33a v12 frame 1): a row per group, the month's amount
  // largest first, every one shown (no fold), the difference as a chip.
  await page.goto(`/household?monat=${newest}`);
  const card = page.getByRole("region", { name: "Anders als sonst" });
  await expect(card).toContainText("gegen Ø");
  const rows = card.locator("a.k-crow");
  await expect(rows).toHaveCount(4);
  await expect(rows.nth(0)).toContainText("+84 €");
  await expect(rows.nth(1)).toContainText("+155 €");
  await expect(rows.nth(1)).toContainText("180 €");
  await expect(rows.nth(3)).toContainText("-80 €");
  await expect(card.getByRole("button", { name: /^Alle \d+ anzeigen$/ })).toHaveCount(0);
  // „gegen Ø ›“ opens the largest difference, the dining group's.
  await expect(card.getByRole("link", { name: /gegen Ø/ })).toHaveAttribute("href", "#d-anders-dining");

  // A group with one named category opens that category: its month, its mean and its payments
  // with the server's sums.
  await rows.nth(1).click();
  const panel = page.getByRole("complementary", { name: "Restaurant" });
  // The panel as a calculation (mockup 33a frame 20): the month, the mean over the 3 months
  // before it, and the difference.
  await expect(panel).toContainText("180 € statt üblich 25 €");
  await expect(panel).toContainText(/Ø \S+–\S+/);
  await expect(panel).toContainText("Mehr als üblich");
  await expect(panel).toContainText("+155 €");
  // Frame 22: the month's payments as rows of a day, a payee and an amount, each with its mark.
  await expect(panel).toContainText(/Pizzeria Beispiel\s*Einmalig\s*120,00 €/);
  await expect(panel).toContainText(/Café Muster\s*60,00 €/);
  await expect(panel.getByRole("button", { name: "Doch normal zählen" })).toHaveCount(1);
  await expect(panel.getByRole("button", { name: "Als einmalig markieren" })).toHaveCount(1);
});

test("the budget card on Haushalt › Monat: what is left of the month's budget, Notwendiges and Wünsche under it, and no budget before a target", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  // Since §7.14 (mockup 33a frame 1) the Budget tile („N von 3“ with a dot per class) is the
  // budget card of the running month, from GET /household-budget's `running`; the dot per class,
  // coloured by the server's mark, is in the budget's panel and checked there below.
  const window = [monthsBack(4), monthsBack(3), monthsBack(2)];
  type BudgetView = components["schemas"]["BudgetView"];
  const mark = (colour: "green" | "amber", target: string, gapPoints: string, gapMonthly: string, atTarget: string) => ({
    colour,
    target,
    gap_points: gapPoints,
    gap_monthly: gapMonthly,
    at_target: atTarget,
    text: "",
  });
  let targets = true;
  const budget = (): BudgetView => ({
    as_of: "2026-11-18",
    scenario_id: null,
    window: { months: window, enough: true },
    months: [],
    income: { monthly: "5200.00", total: "15600.00", rental_monthly: "0.00", private_monthly: "5200.00" },
    lines: [
      {
        key: "need",
        monthly: "2860.00",
        total: "8580.00",
        share: "0.5500",
        codes: [],
        target: targets ? "50.0" : null,
        mark: targets ? mark("amber", "50.0", "5.0", "260.00", "2600.00") : null,
      },
      {
        key: "want",
        monthly: "780.00",
        total: "2340.00",
        share: "0.1500",
        codes: [],
        target: targets ? "20.0" : null,
        mark: targets ? mark("green", "20.0", "-5.0", "-260.00", "1040.00") : null,
      },
      {
        key: "saving",
        monthly: "1560.00",
        total: "4680.00",
        share: "0.3000",
        target: targets ? "20.0" : null,
        mark: targets ? mark("green", "20.0", "10.0", "520.00", "1040.00") : null,
      },
    ],
    housing: null,
    targets: targets ? { needs_max: "50.0", wants_max: "20.0", saving_min: "20.0" } : {},
    references: [],
    todos: [],
    running: targets
      ? {
          month: monthsBack(0),
          budget: "3640.00",
          need: "1500.00",
          want: "1700.00",
          left: "440.00",
          need_budget: "2600.00",
          want_budget: "1040.00",
          need_left: "1100.00",
          want_left: "-660.00",
        }
      : null,
  });
  await scenarios(page);
  await serve(page, "/api/health", () => health(window));
  await serve(page, "/api/health/net-worth-series", () => []);
  await monthsOf(page, (from, to) => window.filter((month) => month >= from && month <= to).map((month) => monthView(month, true)));
  await serve(page, "/api/household-plan", () => plan(window, null, null));
  await serve(page, "/api/household-budget", budget);

  await page.goto("/household");
  // 33a v12 frame 1: „Budget im <Monat> · läuft“, what is left as its number, a bar each for
  // Notwendiges and Wünsche with what is left or over; the card is no link, its parts are.
  const card = page.getByRole("region", { name: /^Budget im / });
  await expect(card).toContainText("· läuft");
  await expect(card).toContainText("noch 440 €");
  const bars = card.locator("a.k-prow");
  await expect(bars).toHaveCount(2);
  await expect(bars.nth(0)).toContainText("Notwendiges");
  await expect(bars.nth(0)).toContainText("noch 1.100 €");
  await expect(bars.nth(0)).toHaveAttribute("href", "#d-budget-need");
  await expect(bars.nth(1)).toContainText("Wünsche");
  await expect(bars.nth(1)).toContainText("660 € drüber");
  await expect(bars.nth(1)).toHaveAttribute("href", "#d-budget-want");
  await card.locator('a[href="#d-monatsbudget-offen"]').first().click();
  await expect(page).toHaveURL(/#d-monatsbudget-offen$/);
  const panel = page.getByRole("complementary", { name: "Euer Budget" });
  await expect(panel).toBeVisible();
  // A dot per class, coloured by the server's mark (frame 12): Notwendiges misses its target,
  // Wünsche and Sparen meet theirs, and there is no red (D274).
  await expect(panel.locator(".k-dot.k-status-ok")).toHaveCount(1);
  await expect(panel.locator(".k-dot.k-status-good")).toHaveCount(2);
  await expect(panel.locator(".k-dot.k-status-bad")).toHaveCount(0);
  // „Ohne Kategorie“ is no row while it holds nothing.
  await expect(panel.getByRole("link", { name: /^Ohne Kategorie/ })).toHaveCount(0);
  // §7.51 4 (D654): the head is the budget, its rows its two parts (2.600 + 1.040 = 3.640), each
  // with the mean spent beside it; Sparen stands outside that sum and says so.
  await expect(panel).toContainText(/3\.640\s€/);
  const need = panel.getByRole("link", { name: /^Notwendiges/ });
  await expect(need).toContainText(/2\.600\s€/);
  await expect(need).toContainText(/Ø 2\.860\s€ · 55\s?% · Ziel bis 50\s?%/);
  const want = panel.getByRole("link", { name: /^Wünsche/ });
  await expect(want).toContainText(/1\.040\s€/);
  await expect(want).toContainText(/Ø 780\s€ · 15\s?% · Ziel bis 20\s?%/);
  const saving = panel.getByRole("link", { name: /^Sparen/ });
  await expect(saving).toContainText(/1\.560\s€/);
  await expect(saving).toContainText("nicht im Budget");

  // Before a target is saved the card says so and still leads to the budget.
  targets = false;
  await page.goto("about:blank");
  await page.goto("/household");
  // Frame 5: the month's spending and the setup box with „Budget festlegen“.
  const empty = page.getByRole("region", { name: /^Budget im / });
  await expect(empty).toContainText("Noch kein Budget. Legt eure Ziele fest, dann steht hier, was übrig ist.");
  await expect(empty.getByRole("link", { name: "Budget festlegen" })).toBeVisible();
  await expect(empty.locator("a.k-prow")).toHaveCount(0);
});

test("Monat does not wait for the Budget's read: its tiles and cards are there while the Budget tile reads, and a failed read says so", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  const window = [monthsBack(4), monthsBack(3), monthsBack(2)];
  await scenarios(page);
  await serve(page, "/api/health", () => health(window));
  await serve(page, "/api/health/net-worth-series", () => []);
  await monthsOf(page, (from, to) => window.filter((month) => month >= from && month <= to).map((month) => monthView(month, true)));
  type BudgetView = components["schemas"]["BudgetView"];
  const noTargets: BudgetView = {
    as_of: "2026-11-18",
    scenario_id: null,
    window: { months: window, enough: true },
    months: [],
    income: { monthly: "5200.00", total: "15600.00", rental_monthly: "0.00", private_monthly: "5200.00" },
    lines: [],
    housing: null,
    targets: {},
    references: [],
    todos: [],
  };
  // GET /household-budget is held open until the test releases it (the real read computes the
  // household plan and is the slowest of Haushalt's reads); in the second part it fails.
  let fail = false;
  let release: () => void = () => undefined;
  const released = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(
    (url) => url.pathname === "/api/household-budget",
    async (route: Route) => {
      if (fail) return route.fulfill({ status: 500, json: { detail: "kaputt" } });
      await released;
      return route.fulfill({ json: noTargets });
    },
  );

  // The budget card is the running month's (§7.14, mockup 33a), so the running month is shown.
  await page.goto("/household");
  // The month is shown while the Budget's read is still open.
  await expect(page.getByRole("link", { name: /^Einkommen im/ })).toBeVisible();
  const card = page.getByRole("region", { name: /^Budget im / });
  await expect(card).toContainText("wird gelesen …");
  await expect(card.locator('a[href="#d-monatsbudget-offen"]')).toHaveCount(1);
  release();
  await expect(card).toContainText("Noch kein Budget");
  await expect(card).not.toContainText("wird gelesen …");

  // A failed read is named on the card, never shown as „Noch kein Budget“; the month stays.
  fail = true;
  await page.goto("about:blank");
  await page.goto("/household");
  await expect(page.getByRole("link", { name: /^Einkommen im/ })).toBeVisible();
  const failed = page.getByRole("region", { name: /^Budget im / });
  await expect(failed.getByRole("alert")).toContainText("nicht lesbar");
  await expect(failed).not.toContainText("Noch kein Budget");
});

// --- Haushalt › Monat as redesigned (phase 10 §7.14, mockup 33a) ---
//
// Four tabs, Budget folded into Monat's budget panel; each card opens its side panel and shows
// „›“; on the phone one column in the mockup's order with the income card's chips on one line,
// in light and dark, German and English; a closed month; and a failed spending read. Every
// figure is the server's (mocked here).

const MONAT_WINDOW = [monthsBack(3), monthsBack(2), monthsBack(1)];
const RUNNING = monthsBack(0);

function monatDifferences(month: string): components["schemas"]["CategoryDifferences"] {
  return {
    month,
    final: month !== RUNNING,
    enough: true,
    baseline: MONAT_WINDOW,
    categories: [{ category: "hh_restaurant", group: "dining", amount: "300.00", mean: "250.00", difference: "50.00", words: "more" }],
    figures: {
      income: "5200.00",
      income_mean: "5000.00",
      income_difference: "200.00",
      spending: "3000.00",
      spending_mean: "3400.00",
      spending_difference: "-400.00",
      one_off: "0.00",
      one_off_year: "1200.00",
      one_off_months: "1.0",
      one_offs: [{ month: MONAT_WINDOW[0] ?? "", category: "hh_restaurant", amount: "1200.00" }],
      groups: [{ group: "dining", amount: "300.00", mean: "250.00", difference: "50.00", named: true, codes: [] }],
    },
  };
}

function monatBudget(): components["schemas"]["BudgetView"] {
  return {
    as_of: "2026-11-18",
    scenario_id: null,
    window: { months: MONAT_WINDOW, enough: true },
    months: [],
    income: { monthly: "5200.00", total: "15600.00", rental_monthly: "0.00", private_monthly: "5200.00" },
    lines: [],
    housing: null,
    targets: { needs_max: "50.0", wants_max: "20.0", saving_min: "20.0" },
    references: [],
    todos: [],
    running: {
      month: RUNNING,
      budget: "3640.00",
      need: "1500.00",
      want: "700.00",
      left: "1440.00",
      need_budget: "2600.00",
      want_budget: "1040.00",
      need_left: "1100.00",
      want_left: "340.00",
      free: "2200.00",
      estimate: "760.00",
      plan: null,
      plan_difference: null,
    },
  };
}

async function mockMonat(page: Page, options: { failDifferences?: boolean } = {}): Promise<void> {
  await scenarios(page);
  await serve(page, "/api/health", () => health(MONAT_WINDOW));
  await serve(page, "/api/health/net-worth-series", () => []);
  await monthsOf(page, (from, to) =>
    [...MONAT_WINDOW, RUNNING]
      .filter((month) => month >= from && month <= to)
      .map((month) => ({ ...monthView(month, month !== RUNNING), free: "1300.00", invested: "500.00", still_free: "800.00" })),
  );
  await serve(page, "/api/household-plan", () => plan(MONAT_WINDOW, null, null));
  await serve(page, "/api/household-budget", monatBudget);
  if (options.failDifferences) {
    await page.route(
      (url) => url.pathname === "/api/household/differences",
      (route: Route) => route.fulfill({ status: 500, json: { detail: "kaputt" } }),
    );
  } else {
    await serve(page, "/api/household/differences", (url) => monatDifferences(url.searchParams.get("month") ?? RUNNING));
  }
}

test("Monat (§7.14, mockup 33a): four tabs, an old Budget link opens the budget's panel, and each card opens its panel with „›“", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  await mockMonat(page);

  await page.goto("/household");
  await expect(page.getByRole("navigation", { name: "Bereiche" }).getByRole("link")).toHaveText([
    "Monat",
    "Ziel",
    "Reserve",
    "Durchspielen",
    "Hauskauf",
  ]);

  // Each card opens its own panel, and each shows „›“.
  for (const href of [
    `#d-einkommen-${RUNNING}`,
    "#d-monatsbudget-offen",
    `#d-frei-${RUNNING}`,
    "#d-gruppe-dining",
    "#d-anders-dining",
    `#d-einmalig-${RUNNING}.jahr`, // the year's card opens the year's panel (§7.18 (n) 7)
  ]) {
    const link = page.locator(`.household-month-cols a[href="${href}"]`).first();
    await expect(link).toContainText("›");
    await link.click();
    await expect(page).toHaveURL(new RegExp(`${href}$`));
    await expect(page.getByRole("complementary")).toBeVisible();
  }

  // An old link to Haushalt › Budget opens Monat with the budget's panel.
  await page.goto("/household?tab=budget");
  await expect(page).toHaveURL("/household#d-monatsbudget-offen");
  await expect(page.getByRole("complementary")).toBeVisible();

  // A closed month: no „bisher“, its own figures, and the budget still one tap away.
  const closed = MONAT_WINDOW[2] ?? "";
  await page.goto(`/household?monat=${closed}`);
  const income = page.getByRole("link", { name: /^Einkommen im/ });
  await expect(income).toContainText("5.200 €");
  await expect(income).not.toContainText("bisher");
  await expect(page.locator(`a[href="#d-frei-${closed}"]`)).toContainText("Frei zum Anlegen ·");
  await page.locator('.household-month-cols a[href="#d-monatsbudget-offen"]').click();
  await expect(page).toHaveURL(/#d-monatsbudget-offen$/);
  await expect(page.getByRole("complementary")).toBeVisible();
});

// „Budget übernehmen“ against a stale proposal (phase 10 §7.18 (c), D349; the bug of 5 Dec 2026:
// pressed while the reload after „Behalten“ still ran, it saved the proposal from before the
// keep). One want, cut from 250 € to 150 € and kept at 250 €; invented figures.
function fixedProposal(kept: boolean): components["schemas"]["FixedBudgetView"] {
  const amount = kept ? "250.00" : "150.00";
  const saving = kept ? "4950.00" : "5050.00";
  const side = (want: string, total: string, left: string) => ({
    need: "0.00",
    want,
    need_fixed: "0.00",
    want_fixed: "0.00",
    total,
    saving: left,
  });
  const usual = side("250.00", "250.00", "4950.00");
  return {
    as_of: "2026-11-18",
    month: RUNNING,
    saved: null,
    income: "5200.00",
    proposal: {
      income: "5200.00",
      fixed: [],
      categories: [{ key: "hh_dining", group: "dining", budget_class: "want", usual: "250.00", amount, kept }],
      total: amount,
      saving,
    },
    proposal_identity: { month: RUNNING, income: "5200.00", fixed: "0.00", amounts: amount, one_offs: "0.00", saving },
    sides: {
      usual,
      proposal: side(amount, amount, saving),
      proposal_less_usual: kept ? side("0.00", "0.00", "0.00") : side("-100.00", "-100.00", "100.00"),
      proposal_changes: [
        { key: "hh_dining", budget_class: "want", before: "250.00", after: amount, difference: kept ? "0.00" : "-100.00", kept },
      ],
    },
    kept: kept ? [{ kind: "category", key: "hh_dining", amount: "250.00", kept_on: "2026-11-18", covered_by: [{ key: "hh_clothing", fixed_key: null, label: null, more: "40.00" }] }] : [],
    proposal_fingerprint: kept ? "b".repeat(32) : "a".repeat(32),
  };
}

test("„Budget übernehmen“ waits while a keep and its reload run, and a stale proposal is read again and said in one line", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  await mockMonat(page);
  let kept = false;
  let reads = 0;
  const posted: Record<string, unknown>[] = [];
  // the keep and the read after it each wait until the test lets them through
  let keepDone = () => {};
  const keepHeld = new Promise<void>((done) => (keepDone = done));
  let readDone = () => {};
  const readHeld = new Promise<void>((done) => (readDone = done));
  await page.route(
    (url) => url.pathname === "/api/household-budget/fixed",
    async (route: Route) => {
      if (route.request().method() === "POST") {
        posted.push(route.request().postDataJSON() as Record<string, unknown>);
        const code = "household_scenario.budget_proposal_changed";
        return route.fulfill({ status: 409, json: { error: "conflict", message: "changed", code, codes: [code] } });
      }
      reads += 1;
      if (kept) await readHeld;
      return route.fulfill({ json: fixedProposal(kept) });
    },
  );
  await page.route(
    (url) => url.pathname === "/api/household-budget/keep",
    async (route: Route) => {
      await keepHeld;
      kept = true;
      return route.fulfill({ status: 201, json: [] });
    },
  );

  await page.goto("/household#d-festbudget-vorschlag");
  const panel = page.getByRole("complementary");
  const adopt = panel.getByRole("button", { name: "Budget übernehmen" });
  const offer = page.getByTestId("budget-offer").getByRole("button", { name: "Budget übernehmen" });
  await expect(adopt).toBeEnabled();
  await expect(offer).toBeEnabled();

  // „Behalten“ in flight: both buttons wait, busy
  await panel.getByTestId("budget-keep").click();
  await expect(adopt).toBeDisabled();
  await expect(adopt).toHaveAttribute("aria-busy", "true");
  await expect(offer).toBeDisabled();
  // the keep answered, the read after it still runs: they still wait
  keepDone();
  await expect.poll(() => reads).toBeGreaterThan(1);
  await expect(adopt).toBeDisabled();
  await expect(offer).toBeDisabled();
  readDone();
  await expect(panel.getByTestId("budget-kept")).toBeVisible();
  // §7.24 D358: where the money comes from instead (invented: 40 € more cut at clothing)
  await expect(panel.getByTestId("budget-kept-covered")).toContainText(/Dafür: \+40\s€ bei /);
  await expect(adopt).toBeEnabled();
  await expect(offer).toBeEnabled();

  // the save sends the fingerprint shown; refused as stale, the panel reads again and says so
  const before = reads;
  await adopt.click();
  await expect(panel.getByTestId("budget-proposal-changed")).toHaveText(
    "Der Vorschlag hat sich inzwischen geändert. Prüft ihn und übernehmt ihn dann noch einmal.",
  );
  expect(posted).toHaveLength(1);
  expect(posted[0]?.proposal_fingerprint).toBe("b".repeat(32));
  await expect.poll(() => reads).toBeGreaterThan(before);
  await expect(adopt).toBeEnabled();
  await expect(panel.getByRole("alert")).toHaveCount(0);
});

// „Budget prüfen“ with a saved fixed payment that was a duplicate (phase 10 §7.54, D657): the
// saved budget held Microsoft twice in two texts, which are one payee now (D652). The trigger
// and the changes row name the listed payment's label, never the old bank text, and never say it
// ended. Invented figures, shaped as GET /household-budget/fixed answers it (tests/db/
// test_budget_merged.py).
const MERGED_KEY = "00000000-0000-4000-8000-000000000d02";

function mergedCheck(): components["schemas"]["FixedBudgetView"] {
  const side = (want: string, total: string, saving: string) => ({
    need: "0.00",
    want,
    need_fixed: "0.00",
    want_fixed: want,
    total,
    saving,
  });
  return {
    as_of: "2026-12-12",
    month: RUNNING,
    income: "5200.00",
    saved: {
      amounts: {},
      fixed: [
        { key: "00000000-0000-4000-8000-000000000d01", category: "hh_gaming", label: "Microsoft Payments", monthly: "14.99", cancelled: false, budget_class: "want", kept: false },
        { key: MERGED_KEY, category: "hh_gaming", label: "Microso ft Payments 1054916531649 5ZYJ225B9W7VW", monthly: "14.99", cancelled: false, budget_class: "want", kept: false },
      ],
      from_month: RUNNING,
      total: "29.98",
    },
    triggers: [{ kind: "fixed_merged", key: MERGED_KEY, label: "Microsoft Payments", saved: "14.99", difference: "-14.99" }],
    fingerprint: "c".repeat(32),
    todos: [{ code: "budget_check", text: "Seit ihr das Budget gespeichert habt, hat sich etwas geändert.", action: "Budget prüfen", href: "/household" }],
    sides: {
      usual: side("14.99", "14.99", "5185.01"),
      proposal: side("14.99", "14.99", "5185.01"),
      saved: side("29.98", "29.98", "5170.02"),
      proposal_less_usual: side("0.00", "0.00", "0.00"),
      proposal_less_saved: side("-14.99", "-14.99", "14.99"),
      proposal_changes: [],
      saved_changes: [
        {
          key: "hh_gaming",
          fixed_key: MERGED_KEY,
          label: "Microso ft Payments 1054916531649 5ZYJ225B9W7VW",
          budget_class: "want",
          before: "14.99",
          after: "0.00",
          difference: "-14.99",
          kept: false,
          merged_into: "Microsoft Payments",
        },
      ],
    },
  };
}

test("§7.54 D657: „Budget prüfen“ shows a payee saved twice as counted twice, by the listed label", async ({ page, signedIn }) => {
  void signedIn;
  await mockMonat(page);
  await serve(page, "/api/household-budget/fixed", () => mergedCheck());

  await page.goto("/household#d-festbudget-pruefen");
  const panel = page.getByRole("complementary");
  await expect(panel).toContainText("Doppelt gezählt");
  await expect(panel).toContainText("weniger im Monat: „Microsoft Payments“ war doppelt im Budget");
  await expect(panel).toContainText("Microsoft Payments · doppelt gezählt");
  await expect(panel).not.toContainText("läuft nicht mehr");
  await expect(panel).not.toContainText("beendet");
  await expect(panel).not.toContainText("1054916531649");
});

// A closed month against the split (phase 10 §7.14, mockup 33f frames 7 and 11): GET
// /assets/performance's plan rows for the month replace „X € anlegen ›“ with what each kind is
// short of, and the panel adds the step „Nach eurer Aufteilung“ (invented figures).
function kindPlan(month: string, planned: string, paid: string, share: string) {
  const difference = (Number(paid) - Number(planned)).toFixed(2);
  return { word: "behind", monthly: "1500.00", share, months: [{ month, planned, paid, difference }] };
}

test("a closed month lists what the split still asks of each kind, on the card and in its panel", async ({ page, signedIn }) => {
  void signedIn;
  await mockMonat(page);
  const closed = MONAT_WINDOW[2] ?? "";
  await serve(page, "/api/assets/performance", () => ({
    etf_plan: kindPlan(closed, "1200.00", "1000.00", "80.0"),
    crypto_plan: kindPlan(closed, "300.00", "0.00", "20.0"),
  }));
  await page.goto(`/household?monat=${closed}`);
  const card = page.getByRole("region", { name: /^Frei zum Anlegen/ });
  await expect(card).toContainText("Fehlt nach eurer Aufteilung");
  await expect(card).toContainText(/Krypto\s*0\s€ von 300\s€\s*300\s€/);
  await expect(card).toContainText(/1\.000\s€ von 1\.200\s€/);
  await expect(card).not.toContainText("anlegen ›");
  await expect(card.getByRole("link", { name: "Als Reserve behalten" })).toBeVisible();

  await page.locator(`a[href="#d-frei-${closed}"]`).first().click();
  const panel = page.getByRole("complementary");
  await expect(panel).toContainText("Nach eurer Aufteilung · Plan 1.500 €");
  await expect(panel).toContainText(/Fonds\s*1\.000\s€ von 1\.200\s€\s*fehlen\s*200\s€/);
  await expect(panel).toContainText("Aufteilung 80 / 20");
  await expect(panel.getByRole("link", { name: /Ändern/ })).toBeVisible();
});

test("the running month's forecast (§7.14, D319): „Prognose“ on income and free, each source and group „bisher“ or „üblich“ in the panel", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  await mockMonat(page);
  const base = monatBudget();
  // The salary not yet in (its mean), Kindergeld in; housing above its mean, dining below.
  await serve(page, "/api/household-budget", () => ({
    ...base,
    running: base.running && {
      ...base.running,
      forecast: {
        sources: [
          { category: "hh_child_benefit", actual: "250.00", mean: "250.00", arrived: true, basis: "actual", amount: "250.00" },
          { category: "hh_salary", actual: "0.00", mean: "5200.00", arrived: false, basis: "usual", amount: "5200.00" },
        ],
        income: "5450.00",
        principal: "0.00",
        groups: [
          { key: "need", group: "housing", actual: "1500.00", mean: "1400.00", basis: "actual", amount: "1500.00" },
          { key: "want", group: "dining", actual: "300.00", mean: "400.00", basis: "usual", amount: "400.00" },
        ],
        regular: "1900.00",
        one_off: "0.00",
        spending: "1900.00",
        free: "3550.00",
        plan_difference: null,
      },
    },
  }));

  await page.goto("/household");
  const income = page.getByRole("link", { name: /^Einkommen im/ });
  await expect(income).toContainText("≈ 5.450 €");
  await expect(income).toContainText("Prognose");
  await expect(income).toContainText("bisher 5.200 €"); // the month so far beside it
  const free = page.locator(`a[href="#d-frei-${RUNNING}"]`).first();
  await expect(page.locator(".household-month-free")).toContainText("≈ 3.550 €");
  await expect(page.locator(".household-month-free")).toContainText("Prognose");

  await free.click();
  const panel = page.getByRole("complementary");
  await expect(panel).toContainText("üblich 5.200 €"); // the salary
  await expect(panel).toContainText("bisher 250 €"); // Kindergeld
  await expect(panel).toContainText("bisher 1.500 €"); // housing, above its mean
  await expect(panel).toContainText("üblich 400 €"); // dining, below its mean
  await expect(panel).toContainText("≈ 3.550 €");

  await page.locator(`.household-month-cols a[href="#d-einkommen-${RUNNING}"]`).first().click();
  await expect(panel).toContainText("üblich 5.200 €");
  await expect(panel).toContainText("Prognose");
});

for (const [width, scheme, locale] of [
  [320, "light", "de"],
  [320, "dark", "en"],
  [360, "dark", "de"],
  [360, "light", "en"],
] as const) {
  test(`on a ${width} px phone (${scheme}, ${locale}) Monat is one column in the mockup's order, the income chips on one line`, async ({
    page,
    signedIn,
  }) => {
    void signedIn;
    await mockMonat(page);
    await page.setViewportSize({ width, height: 900 });
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto("/household");
    await page.evaluate((value) => window.localStorage.setItem("hausbuch.locale", value), locale);
    await page.goto("/household");

    const income = page.locator(".household-month-income");
    await expect(income).toContainText(locale === "de" ? "Einkommen im" : "Income in");
    await expect(page.locator(".household-month-oneoff")).toBeVisible();
    await expect(page.locator(".household-month-differences")).toBeVisible();
    await expect(income.locator(".k-main-chips > *")).toHaveCount(2);
    const geometry = await page.evaluate(() => {
      const top = (selector: string) => document.querySelector(selector)?.getBoundingClientRect().top ?? -1;
      const row = document.querySelector(".household-month-income .k-main-chips") as HTMLElement;
      return {
        order: [
          ".household-month-income",
          ".household-month-budget",
          ".household-month-differences",
          ".household-month-free",
          ".household-month-oneoff",
        ].map(top),
        chipTops: Array.from(row.children).map((chip) => (chip as HTMLElement).getBoundingClientRect().top),
        rowScroll: row.scrollWidth,
        rowClient: row.clientWidth,
        pageScroll: document.documentElement.scrollWidth,
        viewport: window.innerWidth,
      };
    });
    for (let index = 1; index < geometry.order.length; index += 1) {
      expect(geometry.order[index] ?? -1).toBeGreaterThan(geometry.order[index - 1] ?? 0);
    }
    expect(Math.abs((geometry.chipTops[0] ?? 0) - (geometry.chipTops[1] ?? 99))).toBeLessThanOrEqual(2);
    expect(geometry.rowScroll).toBeLessThanOrEqual(geometry.rowClient);
    expect(geometry.pageScroll).toBeLessThanOrEqual(geometry.viewport);

    // The budget's panel fits the phone too (on the phone the panel slides in as a dialog).
    await page.locator('a[href="#d-monatsbudget-offen"]').first().click();
    await expect(page.getByRole("dialog")).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
    await page.evaluate(() => window.localStorage.removeItem("hausbuch.locale"));
  });
}

test("a failed spending read is said on the budget card, and the month's other cards stay", async ({ page, signedIn }) => {
  void signedIn;
  await mockMonat(page, { failDifferences: true });
  await page.goto("/household");
  // 33a v12: the month's spending groups are the budget card's rows, so the failure is said there.
  const budget = page.locator(".household-month-budget");
  await expect(budget.getByRole("alert")).toContainText("Die Ausgaben des Monats konnten nicht gelesen werden.");
  await expect(budget).toContainText("noch 1.440 €");
  await expect(page.getByRole("navigation", { name: "Bereiche" })).toBeVisible();
});

test("Monat running month with invest_budget (card_settled): card hides buffer chip, shows callout and opens 3-step panel", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  await mockMonat(page);
  const prev = MONAT_WINDOW[2] ?? monthsBack(1);
  const cardId = "00000000-0000-4000-8000-000000000099";
  await monthsOf(page, (from, to) =>
    [...MONAT_WINDOW, RUNNING]
      .filter((month) => month >= from && month <= to)
      .map((month) =>
        month === RUNNING
          ? {
              ...monthView(month, false),
              free: "500.00",
              invested: "0.00",
              still_free: "500.00",
              invest_budget: {
                basis_month: prev,
                status: "card_settled",
                salaries: "8200.00",
                private_spending: "3350.00",
                spending_other: "3350.00",
                card_settlements: [
                  {
                    account_id: cardId,
                    account_label: "Barclays",
                    booked_on: `${RUNNING}-02`,
                    payment_amount: "850.00",
                    added_spending: "850.00",
                    already_in_spending: false,
                    upload_href: `/accounts/${cardId}?tab=kontoauszuege`,
                  },
                ],
                rental_shortfall: "0.00",
                surplus: "4000.00",
                buffer_percent: "10.0",
                buffer_amount: "400.00",
                investable: "3600.00",
                invested_depot: "1500.00",
                invested_crypto: "500.00",
                invested_other: "0.00",
                invested_total: "2000.00",
                invested_items: [
                  {
                    account_id: "00000000-0000-4000-8000-000000000101",
                    category: null,
                    label: "Trade Republic",
                    booked_on: `${RUNNING}-03`,
                    asset_class: "depot",
                    amount: "1500.00",
                  },
                  {
                    account_id: "00000000-0000-4000-8000-000000000102",
                    category: null,
                    label: "Kraken",
                    booked_on: `${RUNNING}-04`,
                    asset_class: "crypto",
                    amount: "500.00",
                  },
                ],
                remaining: "1600.00",
                over_budget: "0.00",
                missing_todos: [],
              },
            }
          : { ...monthView(month, true), free: "1300.00", invested: "500.00", still_free: "800.00" },
      ),
  );
  await page.goto("/household");
  const card = page.locator(".household-month-free");
  await expect(card).toContainText(/1\.600\s€/);
  await expect(card).toContainText(/3\.600\s€/);
  await expect(card).toContainText("Barclays-Abrechnung offen");
  await expect(card).not.toContainText("Sicherheitspuffer");
  await expect(card.getByRole("link", { name: /Abrechnung hochladen/ })).toHaveAttribute("href", `/accounts/${cardId}?tab=kontoauszuege`);
  await expect(card).toContainText(/2\.000\s€/);

  await card.locator(`a[href="#d-frei-${RUNNING}"]`).first().click();
  const panel = page.getByRole("complementary");
  await expect(panel).toContainText("Sicherheitspuffer (10 %)");
  await expect(panel).toContainText(/400\s€/);
  await expect(panel).toContainText("Trade Republic");
  await expect(panel).toContainText("Ausblick für");
});
