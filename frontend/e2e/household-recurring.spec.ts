// The recurring payments as the Budget's fixed payments inside Notwendiges and Wünsche (phase 10
// §7.10 (c), D300; mockup 19d frame 6, 19h frame 2), and „Einmalig im Zeitraum“ beside the Budget's
// split (§7.12 (c), D308). GET /household/recurring and its write are mocked, since a series needs
// months of bookings; Budget's reads of phases 9 and 10 (GET /health, /health/months,
// /household-plan, /household-budget) are mocked since they need a window of three closed months.
// Every other read is the real API of a fresh workspace. Invented payees and figures only.
//
// - A class panel lists its fixed payments with the server's monthly amount and price change,
//   „Schwankend“ and the sum line; a payment that may have ended asks, „Ja, beendet“ hides it and
//   „Wieder anzeigen“ brings it back, neither changing a figure. Haushalt › Monat has no card
//   „Regelmäßige Zahlungen“ any more (D300).
// - The Budget shows the window's one-offs beside its split, not in it, and opens their panel.
// - Nothing is shown when nothing is listed, never an error card.
// - Phone width, light and dark: no sideways scroll; a screenshot of each new panel.
import type { Page, Route } from "@playwright/test";

import type { components } from "../src/api/types";
import { expect, test } from "./support";
import { berlinMonth } from "./berlin";

type RecurringPayments = components["schemas"]["RecurringPayments"];
type RecurringSeries = components["schemas"]["RecurringSeries"];
type GroupPayment = components["schemas"]["GroupPayment"];
type AllocationCategory = components["schemas"]["AllocationCategory"];
type Health = components["schemas"]["Health"];
type HealthMonthView = components["schemas"]["HealthMonthView"];
type HouseholdMonth = components["schemas"]["HouseholdMonth"];
type HouseholdPlan = components["schemas"]["HouseholdPlan"];
type BudgetView = components["schemas"]["BudgetView"];
type BudgetFixedPayment = components["schemas"]["BudgetFixedPayment"];
type BudgetCode = components["schemas"]["BudgetCode"];
type FixedBudgetView = components["schemas"]["FixedBudgetView"];
type CategoryPayment = components["schemas"]["CategoryPayment"];
type BudgetJudgement = components["schemas"]["BudgetJudgement"];

// The KI panel beside the plan reads its explanation: served as the app's template with no text,
// so these tests never read a real explanation of a mocked plan.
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

const ACCOUNT = "00000000-0000-4000-8000-000000000c01";

/** Serve JSON for GET requests to exactly this API path; other methods go on to the real API. */
async function serve(page: Page, path: string, body: (url: URL) => unknown): Promise<void> {
  await page.route(
    (url) => url.pathname === path,
    (route: Route) =>
      route.request().method() === "GET" ? route.fulfill({ json: body(new URL(route.request().url())) }) : route.fallback(),
  );
}

/** A detail panel: the column beside the list on the computer, the sheet on the phone. */
function detail(page: Page, name: string) {
  return page.getByRole("complementary", { name }).or(page.getByRole("dialog", { name }));
}

let paymentSeq = 0;

function payment(day: string, amount: string, category: AllocationCategory, payee: string): GroupPayment {
  paymentSeq += 1;
  const n = String(paymentSeq).padStart(4, "0");
  return {
    allocation_id: `00000000-0000-4000-8000-00000000${n}`,
    transaction_id: `00000000-0000-4000-8000-00000001${n}`,
    account_id: ACCOUNT,
    account_label: "Girokonto Beispiel",
    booked_on: day,
    payee,
    purpose: "",
    category,
    amount,
  };
}

function series(
  label: string,
  interval: RecurringSeries["interval"],
  category: AllocationCategory,
  days: { day: string; amount: string }[],
  extra: Partial<RecurringSeries> = {},
): RecurringSeries {
  const lines = days.map((d) => payment(d.day, d.amount, category, label));
  const last = days[days.length - 1] ?? { day: "2026-01-01", amount: "0.00" };
  return {
    key: label.toLowerCase().replace(/\s+/g, "-"),
    label,
    interval,
    state: "active",
    last_amount: last.amount,
    last_on: last.day,
    yearly_total: "0.00",
    payments: lines.length,
    source: "code",
    sources: lines.map((l) => l.allocation_id),
    lines,
    ...extra,
  };
}

function monthly(from: number, to: number, amount: (month: number) => string): { day: string; amount: string }[] {
  return Array.from({ length: to - from + 1 }, (_, index) => {
    const m = from + index;
    return { day: `2026-${String(m).padStart(2, "0")}-03`, amount: amount(m) };
  });
}

/** Four series: a price rise, a plain monthly one, a quarterly one and one that may have ended. */
function recurringSeries(): RecurringSeries[] {
  return [
    series("Streamingdienst Beispiel", "monthly", "hh_streaming", monthly(1, 10, (m) => (m >= 3 ? "15.99" : "13.99")), {
      change: "2.00",
      since: "2026-03",
      yearly_total: "191.88",
    }),
    series("Fitnessstudio Muster", "monthly", "hh_sport", monthly(1, 10, () => "39.90"), { yearly_total: "478.80" }),
    series(
      "Versicherung Muster",
      "quarterly",
      "hh_ins_liability_contents",
      [
        { day: "2026-01-15", amount: "48.00" },
        { day: "2026-04-15", amount: "48.00" },
        { day: "2026-07-15", amount: "48.00" },
        { day: "2026-10-15", amount: "48.00" },
      ],
      { yearly_total: "192.00" },
    ),
    series("Zeitschrift Muster", "monthly", "hh_news", monthly(1, 8, () => "9.99"), { state: "maybe_ended", yearly_total: "0.00" }),
  ];
}

/** GET /household/recurring from the state the marks change, and the marks' writes. */
async function recurringApi(page: Page, initial: RecurringSeries[] = recurringSeries(), hiddenAtStart: RecurringSeries[] = []) {
  const state = { shown: initial.filter((s) => !hiddenAtStart.includes(s)), hidden: [...hiddenAtStart] };
  const posted: { key: string; interval: string; answer: string }[] = [];
  const view = (): RecurringPayments => ({
    as_of: "2026-11-24",
    history_start: "2026-01-02",
    yearly_detectable: false,
    count: state.shown.length,
    // The server's sum; the browser adds nothing up.
    yearly_total: state.shown.length === initial.length ? "862.68" : "670.80",
    series: state.shown,
    hidden: state.hidden,
  });
  await page.route(
    (url) => url.pathname === "/api/household/recurring",
    (route: Route) => route.fulfill({ json: view() }),
  );
  await page.route(
    (url) => url.pathname === "/api/household/recurring-marks",
    (route: Route) => {
      const body = route.request().postDataJSON() as { key: string; interval: string; answer: string };
      posted.push(body);
      const from = body.answer === "hidden" ? state.shown : state.hidden;
      const found = from.find((s) => s.key === body.key && s.interval === body.interval);
      if (found) {
        if (body.answer === "hidden") {
          state.shown = state.shown.filter((s) => s !== found);
          state.hidden = [...state.hidden, found];
        } else {
          state.hidden = state.hidden.filter((s) => s !== found);
          state.shown = [...initial.filter((s) => s === found || state.shown.includes(s))];
        }
      }
      return route.fulfill({ status: 201, json: { id: "00000000-0000-4000-8000-000000000c99", created_at: "2026-11-24T09:00:00Z" } });
    },
  );
  return { posted };
}

async function phoneScreens(page: Page, name: string, open: () => Promise<void>) {
  await page.setViewportSize({ width: 390, height: 844 });
  const backgrounds: string[] = [];
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    // A fresh load each time, so the panel opens from its link as a person would land on it.
    await page.goto("about:blank");
    await open();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    // No theme is stored, so the page follows the emulated scheme: the page's own background.
    backgrounds.push(await page.evaluate(() => getComputedStyle(document.body).backgroundColor));
    await page.screenshot({ path: test.info().outputPath(`${name}-${scheme}.png`) });
  }
  // The dark screenshot is dark, not a second light one.
  expect(backgrounds[0]).not.toEqual(backgrounds[1]);
}

// --- „Einmalig im Zeitraum“ beside the Budget's split (§7.12 (c), D308) ---------------------------
// The one-off check of §7.9 (c) is gone (D307): a category is one-off by default or by its switch.
// The Budget shows the window's one-offs beside need + want + saving = income, never in it.

/** YYYY-MM, `back` months before the current one. */
function monthsBack(back: number): string {
  return berlinMonth(-back);
}

const WINDOW = [monthsBack(4), monthsBack(3), monthsBack(2)];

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
    as_of: "2026-11-24",
    window: { months: WINDOW, enough: true },
    savings_rate: {
      saved: "4380.00",
      income: "15600.00",
      one_off_spending: "480.00",
      principal: "0.00",
      rate: "0.2808",
      rate_regular: "0.2808",
      rate_without_principal: "0.2808",
      months: WINDOW.map((month) => ({ month, rate: "0.2808" })),
      one_offs_left_out: true,
    },
    reserve: null,
    debt: null,
    marks: {},
    proposals: [],
    todos: [],
  };
}

function plan(): HouseholdPlan {
  return {
    as_of: "2026-11-24",
    scenario_id: null,
    levers: {
      reserve_target_months: "6",
      buffer_percent: "10",
      horizon_months: 12,
      net_worth_years: 10,
      value_change: { depot: null, crypto: null },
      spending_changes: [],
    },
    newest_closed: WINDOW[WINDOW.length - 1] ?? null,
    surplus: {
      rows: [
        { key: "mean_income", amount: "5200.00" },
        { key: "mean_regular_spending", amount: "-3740.00" },
        { key: "free_cash", amount: "1460.00" },
        { key: "buffer", amount: "146.00" },
        { key: "investable", amount: "1314.00" },
      ],
    },
    months: [],
    paths: [],
    projection: { points: [], todos: [] },
    todos: [],
  };
}

/** Wünsche's fixed payments as the server derives them from `recurringSeries()` (key = the
 * series' oldest payment); Notwendiges has its insurance only. */
function fixedOf(all: RecurringSeries[]) {
  const row = (label: string, monthly: string, extra: Partial<BudgetFixedPayment> = {}): BudgetFixedPayment => {
    const one = all.find((x) => x.label === label);
    if (!one) throw new Error(label);
    return {
      key: one.sources?.[0] ?? "",
      label,
      category: one.lines?.[0]?.category ?? "hh_streaming",
      interval: one.interval,
      state: one.state,
      monthly,
      mean: monthly,
      ...extra,
    };
  };
  return {
    need: [row("Versicherung Muster", "16.00")],
    want: [
      row("Streamingdienst Beispiel", "15.99", { change: "2.00", since: "2026-03" }),
      row("Fitnessstudio Muster", "39.90"),
      row("Zeitschrift Muster", "9.99"),
    ],
  };
}

function budget(withOneOff: boolean, fixed: ReturnType<typeof fixedOf> | null = null): BudgetView {
  const code = (category: AllocationCategory, budgetClass: "need" | "want", monthly: string): BudgetCode => ({
    category,
    group: "media",
    budget_class: budgetClass,
    default_class: budgetClass,
    overridden: false,
    monthly,
    total: (Number(monthly) * 3).toFixed(2),
  });
  return {
    as_of: "2026-11-24",
    scenario_id: null,
    window: { months: WINDOW, enough: true },
    months: [],
    income: { monthly: "5200.00", total: "15600.00", rental_monthly: "0.00", private_monthly: "5200.00" },
    // need + want + uncategorized + saving = income; the one-offs beside them (D308).
    lines: [
      fixed
        ? {
            key: "need",
            monthly: "2440.00",
            total: "7320.00",
            share: "0.4692",
            codes: [code("hh_ins_liability_contents", "need", "16.00")],
            fixed: fixed.need,
            fixed_monthly: "16.00",
            fixed_now: "16.00",
            fixed_now_shown: "16.00",
            variable: "2424.00",
          }
        : { key: "need", monthly: "2440.00", total: "7320.00", share: "0.4692", codes: [] },
      fixed
        ? {
            key: "want",
            monthly: "1300.00",
            total: "3900.00",
            share: "0.2500",
            codes: [code("hh_streaming", "want", "15.99"), code("hh_sport", "want", "39.90"), code("hh_news", "want", "9.99")],
            fixed: fixed.want,
            fixed_monthly: "65.88",
            fixed_now: "65.88",
            fixed_now_shown: "65.88",
            variable: "1234.12",
          }
        : { key: "want", monthly: "1300.00", total: "3900.00", share: "0.2500", codes: [] },
      { key: "uncategorized", monthly: "0.00", total: "0.00", share: "0.0000", codes: [] },
      { key: "saving", monthly: "1460.00", total: "4380.00", share: "0.2808" },
    ],
    one_off: withOneOff ? { key: "one_off", monthly: "160.00", total: "480.00", share: "0.0308", codes: [] } : null,
    housing: null,
    targets: {},
    references: [],
    todos: [],
  };
}

/** Budget's mocked reads of phases 9 and 10. */
async function budgetApi(page: Page, withOneOff: boolean, fixed: ReturnType<typeof fixedOf> | null = null) {
  await serve(page, "/api/health", () => health());
  await serve(page, "/api/health/net-worth-series", () => []);
  await serve(page, "/api/health/months", (url) => {
    const from = url.searchParams.get("from") ?? "";
    const to = url.searchParams.get("to") ?? "";
    return [...WINDOW, monthsBack(1), monthsBack(0)]
      .filter((month) => month >= from && month <= to)
      .map((month) => monthView(month, WINDOW.includes(month)));
  });
  await serve(page, "/api/household-plan", () => plan());
  await serve(page, "/api/household-budget", () => budget(withOneOff, fixed));
}

/** GET /household/differences with the year's one-offs the budget's panel names (33a v12 frame 12). */
async function differencesApi(page: Page, oneOffYear: string) {
  await serve(page, "/api/household/differences", (url) => ({
    month: url.searchParams.get("month") ?? monthsBack(0),
    final: false,
    enough: true,
    baseline: WINDOW,
    categories: [],
    figures: {
      income: "5200.00",
      income_mean: "5200.00",
      income_difference: "0.00",
      spending: "3740.00",
      spending_mean: "3740.00",
      spending_difference: "0.00",
      one_off: "0.00",
      one_off_year: oneOffYear,
      one_off_months: "0.3",
      one_offs: [],
      groups: [],
    },
  }));
}

test("the budget's panel names the year's one-offs as „Einmaliges“, outside the budget, and opens their panel", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  await budgetApi(page, true);
  await differencesApi(page, "480.00");
  await page.goto("/household#d-monatsbudget-offen");
  const panel = detail(page, "Euer Budget");
  const oneOff = panel.getByRole("link", { name: /^Einmaliges/ });
  await expect(oneOff).toContainText("480 €");
  await expect(oneOff).toContainText("zählt nicht ins Budget");
  await expect(oneOff).toHaveCount(1);
  await oneOff.click();
  await expect(page).toHaveURL(/#d-einmalig-/);
});

test("no one-off row while the year holds none", async ({ page, signedIn }) => {
  void signedIn;
  await budgetApi(page, false);
  await differencesApi(page, "0.00");
  await page.goto("/household#d-monatsbudget-offen");
  const panel = detail(page, "Euer Budget");
  await expect(panel.getByRole("link", { name: /^Notwendiges/ })).toBeVisible();
  await expect(panel.getByRole("link", { name: /^Einmaliges/ })).toHaveCount(0);
});

test("the one-off panel at phone width, light and dark", async ({ page, signedIn }) => {
  void signedIn;
  await budgetApi(page, true);
  await phoneScreens(page, "one-off", async () => {
    await page.goto("/household?tab=budget#d-budget-one_off");
    const sheet = page.getByRole("dialog", { name: "Einmalig im Zeitraum" });
    await expect(sheet).toBeVisible();
    await expect(sheet).toContainText("stehen neben der Aufteilung");
  });
});

// --- „Was als einmalig zählt“ without switches (§7.18 (f) 2, D334; mockup 33a v16 frame 14) -------

test("„Was als einmalig zählt“ explains how the app finds one-offs and has no switches any more", async ({ page, signedIn }) => {
  void signedIn;
  await budgetApi(page, false);
  let asked = 0;
  await page.route(
    (url) => url.pathname === "/api/household/one-off-codes",
    (route: Route) => {
      asked += 1;
      return route.fulfill({ status: 404, json: {} });
    },
  );
  await phoneScreens(page, "one-off-how", async () => {
    await page.goto("/household?tab=budget#d-goals-einmalig");
    const sheet = page.getByRole("dialog", { name: "Was als einmalig zählt" });
    await expect(sheet).toContainText("So erkennt die App Einmaliges");
    await expect(sheet).toContainText("Die KI gewinnt gegen die Größe, in beide Richtungen.");
    await expect(sheet.getByRole("switch")).toHaveCount(0);
  });
  expect(asked).toBe(0);
});

// --- the fixed payments inside Notwendiges and Wünsche (§7.10 (c), D300) ---------------------------

test("Wünsche asks about a fixed payment that may have ended: „Läuft weiter“ is stored, „Ja, beendet“ hides it", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  // 33a v12 frame 13: the class panel lists the month's categories and asks about a fixed
  // payment the recurring read thinks may have ended; the list of every fixed payment is gone.
  const all = recurringSeries();
  const { posted } = await recurringApi(page, all);
  const fixed = fixedOf(all);
  await budgetApi(page, false, fixed);
  await page.goto("/household#d-budget-want");
  const panel = detail(page, "Wünsche");
  await expect(panel.getByText("Zeitschrift Muster beendet?")).toBeVisible();
  // One question: the streaming service and the gym run on.
  await expect(panel.getByText(/beendet\?$/)).toHaveCount(1);
  // §7.45 7 (D626): „Läuft weiter“ posts `running` once, as the payment panel's „Läuft noch“ does.
  await panel.getByRole("button", { name: "Läuft weiter" }).click();
  await expect(panel.getByText("Zeitschrift Muster beendet?")).toHaveCount(0);
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0]).toEqual({ key: "zeitschrift-muster", interval: "monthly", answer: "running" });

  // The server keeps the answer (the series is active again), so a fresh load asks nothing.
  const asked = (state: "active" | "maybe_ended") => {
    fixed.want = fixed.want.map((row) => (row.label === "Zeitschrift Muster" ? { ...row, state } : row));
  };
  asked("active");
  await page.reload();
  await expect(panel.getByRole("link", { name: /Streamingdienst Beispiel/ }).first()).toBeVisible();
  await expect(panel.getByText(/beendet\?$/)).toHaveCount(0);
  expect(posted).toHaveLength(1);

  // A month later still without a debit it asks again; „Ja, beendet“ posts `hidden`.
  asked("maybe_ended");
  await page.reload();
  await expect(panel.getByText("Zeitschrift Muster beendet?")).toBeVisible();
  await panel.getByRole("button", { name: "Ja, beendet" }).click();
  await expect.poll(() => posted.length).toBe(2);
  expect(posted[1]).toEqual({ key: "zeitschrift-muster", interval: "monthly", answer: "hidden" });

  // Notwendiges asks nothing: its insurance runs on.
  await page.goto("/household#d-budget-need");
  const need = detail(page, "Notwendiges");
  await expect(need).toBeVisible();
  await expect(need.getByText(/beendet\?$/)).toHaveCount(0);
});

test("§7.27 (c): a fixed payment the code found opens its own panel: amount, rhythm, debits, the price before and after", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  // 33a v16 frames 8, 9: every fixed payment on the class panel is a link to its own panel;
  // the price card reads GET /household/recurring's `before` (D380).
  const all = recurringSeries().map((s) => (s.label === "Streamingdienst Beispiel" ? { ...s, before: "13.99" } : s));
  await recurringApi(page, all);
  await budgetApi(page, false, fixedOf(all));
  await page.goto("/household#d-budget-want");
  await detail(page, "Wünsche").getByRole("link", { name: /Streamingdienst Beispiel/ }).first().click();
  const panel = detail(page, "Streamingdienst Beispiel");
  await expect(panel.getByText("Als Abo gezählt")).toBeVisible();
  await expect(panel.getByText("Kommt jeden Monat (10 Zahlungen)")).toBeVisible();
  await expect(panel.getByText("Letzte Abbuchungen")).toBeVisible();
  await expect(panel).toContainText(/Ab März 2026\s*15,99\s€/);
  await expect(panel).toContainText(/Bis Februar 2026\s*13,99\s€/);
  await expect(panel.getByRole("button", { name: "Abo beendet" })).toBeVisible();

  // The one that may have ended asks first; „Läuft noch“ only closes the question.
  await page.goto("about:blank");
  await page.goto(`/household#d-budget-abo-${all[3]?.sources?.[0] ?? ""}`);
  const ended = detail(page, "Zeitschrift Muster");
  await expect(ended.getByText("Läuft das noch?")).toBeVisible();
  await ended.getByRole("button", { name: "Läuft noch" }).click();
  await expect(ended.getByText("Läuft das noch?")).toHaveCount(0);
});

test("§7.51 D651: „Feste Zahlungen“ shows what its rows cost a month now, the window's mean as one chip", async ({ page, signedIn }) => {
  void signedIn;
  const all = recurringSeries();
  await recurringApi(page, all);
  // the gym started late in the window: its mean is below its monthly amount, so the window's
  // mean of the fixed payments (44,28 €) is below what the rows cost now (70,88 €)
  const fixed = fixedOf(all);
  fixed.want = fixed.want.map((row) => (row.label === "Fitnessstudio Muster" ? { ...row, mean: "13.30" } : row));
  const view = budget(false, fixed);
  view.lines = (view.lines ?? []).map((line) =>
    line.key === "want"
      ? {
          ...line,
          fixed_monthly: "39.28",
          variable: "1260.72",
          fixed_rest: "5.00",
          fixed_shown: "44.28",
          variable_shown: "1255.72",
          fixed_now: "65.88",
          fixed_now_shown: "70.88",
        }
      : line,
  );
  await budgetApi(page, false, fixed);
  await serve(page, "/api/household-budget", () => view);
  await page.goto("/household#d-budget-want");
  const panel = detail(page, "Wünsche");
  await expect(panel.getByTestId("fixed-total")).toHaveText(/^70,88\s€$/);
  await expect(panel.getByTestId("fixed-mean")).toHaveText(/^Ø .+ 44,28\s€$/);
  // §7.55 2 (D659): no generic „Weitere Abos & Verträge“ row any more, whatever `fixed_rest` says
  await expect(panel.getByText("Weitere Abos & Verträge")).toHaveCount(0);
});

test("no question without the server's split, and no recurring card on Haushalt › Monat", async ({ page, signedIn }) => {
  void signedIn;
  await recurringApi(page);
  await budgetApi(page, false);
  await page.goto("/household#d-budget-want");
  const panel = detail(page, "Wünsche");
  await expect(panel).toBeVisible();
  await expect(panel.getByText(/beendet\?$/)).toHaveCount(0);

  await page.goto("/household");
  await expect(page.getByRole("link", { name: /^Einkommen im/ })).toBeVisible();
  await expect(page.getByRole("region", { name: "Regelmäßige Zahlungen" })).toHaveCount(0);
});

test("the question about an ended payment at phone width, light and dark", async ({ page, signedIn }) => {
  void signedIn;
  const all = recurringSeries();
  await recurringApi(page, all);
  await budgetApi(page, false, fixedOf(all));
  await phoneScreens(page, "fixed-payments", async () => {
    await page.goto("/household#d-budget-want");
    const sheet = page.getByRole("dialog", { name: "Wünsche" });
    const ask = sheet.getByText("Zeitschrift Muster beendet?");
    await expect(ask).toBeVisible();
    await ask.scrollIntoViewIfNeeded();
  });
});

test("the AI's subscription: „KI: Abo“ in Wünsche, its panel, „Kein Abo“ and „Doch ein Abo“ (33a v16 frames 7, 11, 12)", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  const code = recurringSeries();
  const ai = series("Videodienst Beispiel", "monthly", "hh_streaming", [{ day: "2026-11-03", amount: "8.99" }], {
    source: "ai",
    reason: "Streamingdienst, Monatsbetrag",
    yearly_total: "107.88",
  });
  const all = [...code, ai];
  const { posted } = await recurringApi(page, all);
  await budgetApi(page, false);
  // The server's Budget drops a hidden series from the fixed rows; this mock follows the marks.
  await serve(page, "/api/household-budget", () => {
    const fixed = fixedOf(code);
    const hidden = posted[posted.length - 1]?.answer === "hidden";
    const aiRow: BudgetFixedPayment = {
      key: ai.sources?.[0] ?? "",
      label: ai.label,
      category: "hh_streaming",
      interval: "monthly",
      state: "active",
      monthly: "8.99",
      mean: "8.99",
    };
    return budget(false, hidden ? fixed : { ...fixed, want: [...fixed.want, aiRow] });
  });

  // frame 7: the AI's series carries „erst 1 Zahlung“ and „KI: Abo“; since §7.56 (D662) the card
  // shows its three biggest rows, so the fourth sits behind „Alle 4 Zahlungen ▾“
  await page.goto("/household#d-budget-want");
  const panel = detail(page, "Wünsche");
  await panel.getByText("Alle 4 Zahlungen ▾").click();
  const row = panel.getByRole("link", { name: /Videodienst Beispiel/ });
  await expect(row).toContainText("erst 1 Zahlung");
  await expect(row).toContainText("KI: Abo");

  // frame 11: its panel with the AI's reason and „Kein Abo“
  await row.click();
  const abo = detail(page, "Videodienst Beispiel");
  await expect(abo.getByText("Von der KI als Abo erkannt")).toBeVisible();
  await expect(abo.getByText("Streamingdienst, Monatsbetrag")).toBeVisible();
  await abo.getByRole("button", { name: "Kein Abo oder Vertrag", exact: true }).click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0]).toEqual({ key: "videodienst-beispiel", interval: "monthly", answer: "hidden" });
  // the panel steps back by itself once the mark is written (onDone, a history step): wait for
  // it, or that step lands after the navigation below and undoes it (CI run of 6 Dec 2026)
  await expect(abo).toBeHidden();

  // frame 12: under „Kein Abo (1)“, „Doch ein Abo“ posts `shown`
  await page.goto("/household#d-budget-want");
  const fold = panel.getByTestId("not-subscriptions");
  await expect(fold).toBeVisible();
  await expect(panel.getByRole("link", { name: /Videodienst Beispiel/ })).toHaveCount(0);
  await fold.locator("summary").click();
  await fold.getByRole("button", { name: "Doch ein Abo: Videodienst Beispiel" }).click();
  await expect.poll(() => posted.length).toBe(2);
  expect(posted[1]).toEqual({ key: "videodienst-beispiel", interval: "monthly", answer: "shown" });
  await expect(panel.getByTestId("not-subscriptions")).toHaveCount(0);
  await panel.getByText("Alle 4 Zahlungen ▾").click();
  await expect(panel.getByRole("link", { name: /Videodienst Beispiel/ })).toContainText("KI: Abo");
});

// --- §7.56 (D662) and §7.55 3 (D660): three rows per card, names, Variabel by group ------------

/** Wünsche with five fixed payments under four names (the extra DAZN charge joins its row), the
 * AI's name on the smallest (folded), Variabel by group and the month against a saved budget. */
function namedApi() {
  const all = [
    ...recurringSeries(),
    series("G0A3LMSE ANTHROPIC CLAUDE SUB", "monthly", "hh_software", monthly(1, 10, () => "5.00"), {
      name: "Claude",
      name_source: "ai",
      yearly_total: "60.00",
    }),
    series("DAZN EXTRA", "monthly", "hh_streaming", monthly(9, 10, () => "4.99"), { yearly_total: "59.88" }),
  ];
  const fixed = fixedOf(all);
  const keyOf = (label: string) => all.find((x) => x.label === label)?.sources?.[0] ?? "";
  const extra = (label: string, monthlyAmount: string, category: AllocationCategory, more: Partial<BudgetFixedPayment> = {}): BudgetFixedPayment => ({
    key: keyOf(label),
    label,
    category,
    interval: "monthly",
    state: "active",
    monthly: monthlyAmount,
    mean: monthlyAmount,
    ...more,
  });
  fixed.want = [
    ...fixed.want.map((row) => (row.label === "Streamingdienst Beispiel" ? { ...row, name: "DAZN", name_source: "person" as const } : row)),
    extra("G0A3LMSE ANTHROPIC CLAUDE SUB", "5.00", "hh_software", { name: "Claude", name_source: "ai" }),
    extra("DAZN EXTRA", "4.99", "hh_streaming", { name: "DAZN", name_source: "person" }),
  ];
  const view = withRunning(budget(false, fixed));
  view.lines = (view.lines ?? []).map((line) =>
    line.key === "want"
      ? {
          ...line,
          codes: [...(line.codes ?? []), { category: "hh_software", group: "digital", budget_class: "want", default_class: "want", overridden: false, monthly: "0.00", total: "0.00" }],
          fixed_monthly: "75.87",
          fixed_now: "75.87",
          fixed_now_shown: "75.87",
          variable: "1224.13",
          variable_shown: "1224.13",
          fixed_named: [
            { name: "Fitnessstudio Muster", name_source: null, keys: [keyOf("Fitnessstudio Muster")], monthly: "39.90", mean: "39.90" },
            { name: "DAZN", name_source: "person", keys: [keyOf("Streamingdienst Beispiel"), keyOf("DAZN EXTRA")], monthly: "20.98", mean: "20.98" },
            { name: "Zeitschrift Muster", name_source: null, keys: [keyOf("Zeitschrift Muster")], monthly: "9.99", mean: "9.99" },
            { name: "Claude", name_source: "ai", keys: [keyOf("G0A3LMSE ANTHROPIC CLAUDE SUB")], monthly: "5.00", mean: "5.00" },
          ],
          variable_groups: [
            { group: "dining", monthly: "600.00" },
            { group: "online_shopping", monthly: "300.00" },
            { group: "travel", monthly: "200.00" },
            { group: "media", monthly: "124.13" },
          ],
        }
      : line,
  );
  const month = monthsBack(0);
  view.running = {
    ...(view.running ?? { month, budget: "0.00", need: "0.00", want: "0.00", left: "0.00" }),
    month_groups: [...(view.running?.month_groups ?? []), { key: "want", group: "dining", amount: "64.40", mean: "600.00", difference: "-535.60" }],
    month_codes: [...(view.running?.month_codes ?? []), { key: "want", group: "dining", category: "hh_restaurant", amount: "64.40" }],
  };
  const judged = (key: AllocationCategory, group: BudgetJudgement["group"], budgetAmount: string, spent: string, left: string): BudgetJudgement => ({
    key,
    group,
    budget_class: "want",
    budget: budgetAmount,
    spent,
    left,
    word: left.startsWith("-") ? "over" : "on_or_under",
  });
  const saved = savedFixed();
  saved.judgement = [
    judged("hh_online_shopping", "online_shopping", "160.00", "184.30", "-24.30"),
    judged("hh_restaurant", "dining", "150.00", "64.40", "85.60"),
    judged("hh_streaming", "media", "40.00", "65.00", "-25.00"),
    judged("hh_travel", "travel", "355.00", "142.00", "213.00"),
    judged("hh_software", "digital", "10.00", "26.00", "-16.00"),
  ];
  return { all, view, saved };
}

async function namedPanelApi(page: Page) {
  const { all, view, saved } = namedApi();
  const { posted } = await recurringApi(page, all);
  await budgetApi(page, false);
  await serve(page, "/api/household-budget", () => view);
  await serve(page, "/api/household-budget/fixed", () => saved);
  await serve(page, "/api/household/month-lines", (url) => ({
    month: url.searchParams.get("month") ?? monthsBack(0),
    lines: [
      {
        month: monthsBack(0),
        category: "hh_restaurant",
        group: "dining",
        total: "-64.40",
        regular: "-64.40",
        payments: [
          { ...monthPayment("hh_restaurant", "02", "CAFE LINDENHOF SAGT DANKE", "-14.20"), name: "Café Lindenhof", name_source: "ai" },
          monthPayment("hh_restaurant", "11", "Pizzeria Da Marco", "-38.50"),
          monthPayment("hh_restaurant", "07", "Burgerhaus Mitte", "-11.70"),
        ],
      },
    ],
  }));
  const names: unknown[] = [];
  await page.route(
    (url) => url.pathname === "/api/household/payee-names",
    (route: Route) => {
      const body = route.request().postDataJSON() as { key?: string; name: string };
      names.push(body);
      return route.fulfill({ status: 201, json: { key: body.key ?? "", name: body.name, name_source: "person" } });
    },
  );
  return { posted, names, all };
}

test("§7.56: each card shows its three biggest rows, the rest folded with a chip for what needs a look (33a v17 frame 17.1)", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  await namedPanelApi(page);
  await page.goto("/household#d-budget-want");
  const panel = detail(page, "Wünsche");

  // Feste Zahlungen: one row per name (DAZN with its extra), the three biggest; the AI-named
  // Claude folded, counted by „1 KI-Name“
  const fixedCard = panel.getByRole("region", { name: "Feste Zahlungen" });
  await expect(fixedCard.getByRole("link")).toHaveCount(3);
  await expect(fixedCard.getByRole("link").nth(0)).toContainText("Fitnessstudio Muster");
  await expect(fixedCard.getByRole("link").nth(0)).toContainText("Name?");
  const dazn = fixedCard.getByRole("link", { name: /DAZN/ });
  await expect(dazn).toContainText("1 Extra");
  await expect(dazn).toContainText(/20,98\s€/);
  await expect(fixedCard.getByText("1 KI-Name")).toBeVisible();
  await expect(fixedCard.getByRole("link", { name: /Claude/ })).toHaveCount(0);
  await fixedCard.getByText("Alle 4 Zahlungen ▾").click();
  await expect(fixedCard.getByRole("link", { name: /Claude/ })).toContainText("KI-Name");

  // Variabel: its groups (the server's variable means), three shown, the fourth folded
  const variable = panel.getByRole("region", { name: "Variabel" });
  await expect(variable.getByText("4 Gruppen", { exact: true })).toBeVisible();
  await expect(variable.getByRole("link")).toHaveCount(3);
  await expect(variable.getByRole("link").nth(0)).toContainText(/Essen gehen.*600,00\s€/s);
  await expect(variable.getByText("Alle 4 Gruppen ▾")).toBeVisible();

  // Diesen Monat gegen Budget: a card of its own with its chips, three bars, „3 drüber“
  const judged = panel.getByRole("region", { name: "Diesen Monat gegen Budget" });
  await expect(judged.getByText("alle Ausgaben, fest und variabel")).toBeVisible();
  await expect(judged.getByText("3 drüber")).toBeVisible();
  await expect(judged.getByRole("link")).toHaveCount(3);
  await judged.getByText("Alle 5 Kategorien ▾").click();
  await expect(judged.getByRole("link")).toHaveCount(5);
  await expect(panel.getByText("Weitere Abos & Verträge")).toHaveCount(0);
});

test("§7.56 2: a Variabel group opens on top its payments of the month by name, newest first (33a v17 frame 17.2)", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  await namedPanelApi(page);
  const month = monthsBack(0);
  await page.goto("/household#d-budget-want");
  await detail(page, "Wünsche").getByRole("region", { name: "Variabel" }).getByRole("link", { name: /Essen gehen/ }).click();
  const group = detail(page, "Essen gehen & bestellen");
  await expect(group.getByText(`Variabel · ${shortOf(month)} ${month.slice(0, 4)}`)).toBeVisible();
  const list = group.getByRole("region", { name: `Zahlungen · ${shortOf(month)}` });
  await expect(list.getByRole("link")).toHaveCount(3);
  await expect(list.getByRole("link").nth(0)).toContainText("Pizzeria Da Marco");
  await expect(list.getByRole("link").nth(2)).toContainText("Café Lindenhof"); // the name, not the bank text
  // earlier ones below: the window's mean with its subcategories
  await expect(group.getByText(`Ø ${shortOf(WINDOW[0] ?? "")}–${shortOf(WINDOW[2] ?? "")}`)).toBeVisible();
  // back to Wünsche
  await group.getByRole("button", { name: /Wünsche/ }).first().click();
  await expect(detail(page, "Wünsche")).toBeVisible();
});

test("§7.55 3: a fixed payment's panel takes the AI's name or a new one, and lists its extra charges (33a v17 frames 17.3–17.5)", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  const { names, all } = await namedPanelApi(page);
  const claude = all.find((x) => x.label.startsWith("G0A3LMSE"))?.sources?.[0] ?? "";
  await page.goto(`/household#d-budget-abo-${claude}`);
  const abo = detail(page, "Claude");
  const card = abo.getByRole("region", { name: "Name" });
  await expect(card.getByTestId("payee-name")).toHaveText("Vorschlag: Claude");
  await expect(card.getByText("KI-Vorschlag")).toBeVisible();
  await expect(card.getByText("Auf dem Kontoauszug: G0A3LMSE ANTHROPIC CLAUDE SUB")).toBeVisible();
  await card.getByRole("button", { name: "Übernehmen" }).click();
  await expect.poll(() => names.length).toBe(1);
  expect(names[0]).toEqual({ key: "g0a3lmse-anthropic-claude-sub", name: "Claude" });
  await card.getByRole("button", { name: "Name ändern" }).click();
  await card.getByRole("textbox", { name: "Name" }).fill("Anthropic");
  await card.getByRole("button", { name: "Speichern" }).click();
  await expect.poll(() => names.length).toBe(2);
  expect(names[1]).toEqual({ key: "g0a3lmse-anthropic-claude-sub", name: "Anthropic" });
  await expect(abo.getByRole("button", { name: "Kein Abo oder Vertrag" })).toBeVisible();

  // DAZN's row holds its extra charge: „Weitere Zahlungen“ in the first payment's panel
  const dazn = all.find((x) => x.label === "Streamingdienst Beispiel")?.sources?.[0] ?? "";
  await page.goto("about:blank");
  await page.goto(`/household#d-budget-abo-${dazn}`);
  const daznPanel = detail(page, "DAZN");
  const more = daznPanel.getByRole("region", { name: "Weitere Zahlungen" });
  await expect(more).toContainText("DAZN EXTRA");
  await expect(more).toContainText(/4,99\s€/);
});

// --- §7.50 (D648, D649): a category's panel on the month shown; a past month not closed yet --------

const SHORT_MONTHS = ["Jan.", "Feb.", "März", "Apr.", "Mai", "Juni", "Juli", "Aug.", "Sep.", "Okt.", "Nov.", "Dez."];

/** „Dez.“ for "2026-12", as the kit's format writes a month. */
function shortOf(month: string): string {
  return SHORT_MONTHS[Number(month.slice(5, 7)) - 1] ?? month;
}

/** The running month's block as the server serves it with §7.50's `month_codes`: Abos und
 * Verträge spent 60 € (streaming 20 €, sport 40 €), Essen gehen nothing. */
function withRunning(view: BudgetView): BudgetView {
  const month = monthsBack(0);
  return {
    ...view,
    targets: { needs_max: "50.0", wants_max: "30.0" },
    running: {
      month,
      budget: "4160.00",
      need: "0.00",
      want: "60.00",
      left: "4100.00",
      month_groups: [{ key: "want", group: "media", amount: "60.00", mean: "65.88", difference: "-5.88" }],
      month_codes: [
        { key: "want", group: "media", category: "hh_sport", amount: "40.00" },
        { key: "want", group: "media", category: "hh_streaming", amount: "20.00" },
      ],
    },
  };
}

/** GET /household-budget/fixed with a saved budget for the running month: the group's judgement
 * summed by the server (`judgement_groups`). */
function savedFixed(): FixedBudgetView {
  const month = monthsBack(0);
  return {
    as_of: `${month}-05`,
    month,
    saved: { amounts: {}, fixed: [], from_month: month, total: "3000.00" },
    judgement: [],
    judgement_groups: [{ budget_class: "want", group: "media", budget: "75.00", spent: "60.00", left: "15.00" }],
  };
}

function monthPayment(category: AllocationCategory, day: string, payee: string, amount: string): CategoryPayment {
  paymentSeq += 1;
  const id = `00000000-0000-4000-8000-${String(paymentSeq).padStart(12, "0")}`;
  return {
    allocation_id: id,
    transaction_id: id,
    account_id: ACCOUNT,
    account_label: "Girokonto",
    booked_on: `${monthsBack(0)}-${day}`,
    payee,
    purpose: "",
    category,
    amount,
    one_off: false,
  };
}

async function monthPanelApi(page: Page) {
  const all = recurringSeries();
  await recurringApi(page, all);
  await budgetApi(page, false, fixedOf(all));
  await serve(page, "/api/household-budget", () => withRunning(budget(false, fixedOf(all))));
  await serve(page, "/api/household-budget/fixed", () => savedFixed());
  await serve(page, "/api/household/month-lines", (url) => ({
    month: url.searchParams.get("month") ?? monthsBack(0),
    lines: [
      {
        month: monthsBack(0),
        category: "hh_sport",
        group: "media",
        total: "-40.00",
        regular: "-40.00",
        payments: [monthPayment("hh_sport", "03", "Fitnessstudio Muster", "-40.00")],
      },
    ],
  }));
}

test("§7.50 D648: a category of Wünsche opens on the month: what was spent, the budget's chips, the month's subcategories, then the mean", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  await monthPanelApi(page);
  const month = monthsBack(0);
  await page.goto("/household#d-budget-want.media");
  const panel = detail(page, "Medien & Unterhaltung");
  await expect(panel.getByText(`Wünsche · ${shortOf(month)} ${month.slice(0, 4)}`)).toBeVisible();
  await expect(panel.getByText(`Ausgegeben im ${shortOf(month)}`)).toBeVisible();
  await expect(panel.getByText("60 €", { exact: true }).first()).toBeVisible();
  await expect(panel.getByText("von 75 €")).toBeVisible();
  await expect(panel.getByText("15 € übrig")).toBeVisible();
  // the month's subcategories with the server's amounts, the first open with its payment
  const sport = panel.getByRole("button", { name: /Sport/ });
  await expect(sport).toContainText("40 €");
  await expect(sport).toHaveAttribute("aria-expanded", "true");
  await expect(panel.getByText("Fitnessstudio Muster")).toBeVisible();
  await expect(panel.getByRole("button", { name: /Streaming/ })).toContainText("20 €");
  // below, the mean over the window, its subcategories folded
  await expect(panel.getByText(`Ø ${shortOf(WINDOW[0] ?? "")}–${shortOf(WINDOW[2] ?? "")}`)).toBeVisible();
  await expect(panel.getByText("Unterkategorien (3) ▾")).toBeVisible();
});

test("§7.50 D648: a category with nothing spent in the month says so", async ({ page, signedIn }) => {
  void signedIn;
  await monthPanelApi(page);
  const month = monthsBack(0);
  await page.goto("/household#d-budget-want.dining");
  const panel = detail(page, "Essen gehen & bestellen");
  await expect(panel.getByText(`Ausgegeben im ${shortOf(month)}`)).toBeVisible();
  await expect(panel.getByText(`Im ${shortOf(month)} nichts in dieser Kategorie ausgegeben.`)).toBeVisible();
  await expect(panel.getByText("übrig")).toHaveCount(0); // no judgement for the group: no chips
});

test("§7.50 D649: a past month not closed yet says so and links its first to-do; a closed month stays „abgeschlossen“", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  await budgetApi(page, false);
  const open = monthsBack(1);
  await serve(page, "/api/health/months", (url) => {
    const from = url.searchParams.get("from") ?? "";
    const to = url.searchParams.get("to") ?? "";
    return [...WINDOW, open, monthsBack(0)]
      .filter((month) => month >= from && month <= to)
      .map((month): HealthMonthView =>
        month === open
          ? {
              month,
              household: householdMonth(month),
              closed: {
                month,
                closed: false,
                reasons: [{ code: "account_not_covered", account_id: ACCOUNT }],
                todos: [
                  {
                    code: "account_not_covered",
                    text: "Die Abrechnung der Kreditkarte reicht bis zum 18.",
                    action: "Kreditkartenabrechnung hochladen",
                    href: "/accounts",
                  },
                ],
              },
            }
          : monthView(month, WINDOW.includes(month)),
      );
  });
  await page.goto(`/household?monat=${open}`);
  const card = page.getByRole("region", { name: `Ausgaben im ${shortOf(open)}` });
  await expect(card).toContainText("· noch nicht abgeschlossen");
  await expect(card).toContainText("Zählt noch nicht in den Schnitt.");
  await expect(card.getByRole("link", { name: "Kreditkartenabrechnung hochladen ›" })).toHaveAttribute("href", "/accounts");
  // the month picker says the same as the card, from the same read (GET /health/months' `closed`)
  const picker = page.getByLabel("Monat", { exact: true });
  const option = (month: string) => picker.locator(`option[value="${month}"]`);
  await expect(option(open)).toHaveText(`${shortOf(open)} ${open.slice(0, 4)} · noch nicht abgeschlossen`);
  await expect(option(WINDOW[2] ?? "")).toHaveText(`${shortOf(WINDOW[2] ?? "")} ${(WINDOW[2] ?? "").slice(0, 4)} · abgeschlossen`);
  await expect(option(monthsBack(0))).toHaveText(`${shortOf(monthsBack(0))} ${monthsBack(0).slice(0, 4)} · läuft`);

  const closed = WINDOW[2] ?? "";
  await page.goto(`/household?monat=${closed}`);
  const before = page.getByRole("region", { name: `Ausgaben im ${shortOf(closed)}` });
  await expect(before).toContainText("· abgeschlossen");
  await expect(before).not.toContainText("noch nicht abgeschlossen");
});

test("closed-month spending card compares actual vs. saved euro budget, handles prior months and zero-spent categories", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  const closed = WINDOW[2] ?? "";
  const prior = WINDOW[1] ?? "";
  await budgetApi(page, false);
  await serve(page, "/api/health/months", (url) => {
    const from = url.searchParams.get("from") ?? "";
    const to = url.searchParams.get("to") ?? "";
    return [...WINDOW, monthsBack(0)]
      .filter((month) => month >= from && month <= to)
      .map((month) => monthView(month, month !== monthsBack(0)));
  });
  await serve(page, "/api/household/differences", (url) => ({
    month: url.searchParams.get("month") ?? closed,
    final: true,
    enough: true,
    baseline: WINDOW,
    categories: [],
    figures: {
      income: "5200.00",
      income_mean: "5200.00",
      income_difference: "0.00",
      spending: "3729.29",
      spending_mean: "3500.00",
      spending_difference: "229.29",
      one_off: "0.00",
      one_off_year: "0.00",
      one_off_months: "0.0",
      one_offs: [],
      groups: [
        {
          group: "housing",
          amount: "2005.55",
          mean: "1210.00",
          difference: "795.55",
          codes: [{ category: "hh_rent", amount: "2005.55" }],
        },
      ],
    },
  }));
  let hasSaved = true;
  await serve(page, "/api/household-budget/fixed", (url): FixedBudgetView => {
    const reqMonth = url.searchParams.get("month") ?? closed;
    if (!hasSaved) {
      return { as_of: `${reqMonth}-05`, month: reqMonth, saved: null, judgement: null, judgement_totals: null };
    }
    return {
      as_of: `${reqMonth}-05`,
      month: reqMonth,
      saved: { amounts: {}, fixed: [], from_month: closed, total: "3521.24" },
      judgement: [
        { key: "hh_housing", group: "housing", budget_class: "need", budget: "1267.36", spent: "2005.55", left: "-738.19", difference: "738.19", word: "over", over: "738.19" },
        { key: "hh_groceries", group: "groceries", budget_class: "need", budget: "506.00", spent: "506.22", left: "-0.22", difference: "0.22", word: "over", over: "0.22" },
        { key: "hh_online_shopping", group: "online_shopping", budget_class: "want", budget: "117.00", spent: "291.68", left: "-174.68", difference: "174.68", word: "over", over: "174.68" },
        { key: "hh_clothing", group: "clothing", budget_class: "want", budget: "69.00", spent: "271.89", left: "-202.89", difference: "202.89", word: "over", over: "202.89" },
        { key: "hh_dining", group: "dining", budget_class: "want", budget: "180.00", spent: "82.40", left: "97.60", difference: "-97.60", word: "on_or_under", over: null },
        { key: "hh_travel", group: "travel", budget_class: "want", budget: "140.00", spent: "0.00", left: "140.00", difference: "-140.00", word: "on_or_under", over: null },
      ],
      judgement_groups: [
        { budget_class: "need", group: "housing", budget: "1267.36", spent: "2005.55", left: "-738.19" },
        { budget_class: "want", group: "travel", budget: "140.00", spent: "0.00", left: "140.00" },
      ],
      judgement_totals: {
        spent: "3729.29",
        budget: "3521.24",
        difference: "208.05",
        need_spent: "2930.53",
        need_budget: "2660.00",
        need_difference: "270.53",
        want_spent: "798.76",
        want_budget: "861.24",
        want_difference: "-62.48",
      },
    };
  });

  // Closed month with saved budget active (from_month === closed)
  await page.goto(`/household?monat=${closed}`);
  const card = page.getByRole("region", { name: `Ausgaben im ${shortOf(closed)}` });
  await expect(card).toContainText("3.729,29 €");
  await expect(card).toContainText("Budget 3.521,24 €");
  await expect(card).toContainText("+208,05 € über Budget");
  await expect(card).toContainText("2.930,53 €");
  await expect(card).toContainText("von 2.660,00 €");
  await expect(card).toContainText("+270,53 €");
  await expect(card).toContainText("−62,48 €");
  await expect(card).toContainText("Ausgegeben vs. Budget");
  await expect(card).toContainText("+0,22 €");
  // Fold shows top 5, then expanding reveals zero-spent Travel category
  await card.getByText("Alle 6 Kategorien ▾").click();
  await expect(card).toContainText("nichts ausgegeben");
  await card.getByRole("link", { name: /Reisen/ }).click();
  const panel = detail(page, "Reisen");
  await expect(panel).toContainText("0,00 €");
  await expect(panel).toContainText("Budget 140,00 €");
  await expect(panel).toContainText("−140,00 € drunter");
  await expect(panel).toContainText("Keine Ausgaben in diesem Monat.");

  // Earlier month before saved.from_month shows „Aktuelles Budget …“
  await page.goto(`/household?monat=${prior}`);
  const priorCard = page.getByRole("region", { name: `Ausgaben im ${shortOf(prior)}` });
  await expect(priorCard).toContainText("Aktuelles Budget 3.521,24 €");

  // Ended month without saved euro budget never shows the old percentage leftover („X € übrig“)
  hasSaved = false;
  await page.goto("about:blank");
  await page.goto(`/household?monat=${closed}`);
  const noSavedCard = page.getByRole("region", { name: `Ausgaben im ${shortOf(closed)}` });
  await expect(noSavedCard).toContainText("sonst Ø 3.500 €");
  await expect(noSavedCard).not.toContainText(/€\s*übrig/);
});

test("closed-month spending card edge cases: zero-budget spending, refunds, uncategorized chip guard, early closed month, and failed read", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  const closed = WINDOW[2] ?? "";
  let early = false;
  let failFixed = false;
  await serve(page, "/api/health/months", (url) => {
    const from = url.searchParams.get("from") ?? "";
    const to = url.searchParams.get("to") ?? "";
    return [...WINDOW, monthsBack(0)]
      .filter((month) => month >= from && month <= to)
      .map((month) => monthView(month, month !== monthsBack(0)));
  });
  await serve(page, "/api/household-budget", () => {
    const base = budget(false);
    return early ? { ...base, window: { months: [closed], enough: false }, running: null } : base;
  });
  await serve(page, "/api/household/differences", (url) => ({
    month: url.searchParams.get("month") ?? closed,
    final: true,
    enough: true,
    baseline: WINDOW,
    categories: [],
    figures: {
      income: "5200.00",
      income_mean: "5200.00",
      income_difference: "0.00",
      spending: "120.00",
      spending_mean: "200.00",
      spending_difference: "-80.00",
      one_off: "0.00",
      one_off_year: "0.00",
      one_off_months: "0.0",
      one_offs: [],
      groups: [
        {
          group: "other",
          amount: "125.00",
          mean: "100.00",
          difference: "25.00",
          codes: [
            { category: "hh_other", amount: "100.00" },
            { category: "uncategorized", amount: "25.00" },
          ],
        },
        {
          group: "housing",
          amount: "1000.00",
          mean: "1000.00",
          difference: "0.00",
          codes: [{ category: "hh_rent", amount: "1000.00" }],
        },
      ],
    },
  }));
  await page.route(
    (url) => url.pathname === "/api/household-budget/fixed",
    (route) => {
      const reqMonth = new URL(route.request().url()).searchParams.get("month") ?? closed;
      if (failFixed && reqMonth === closed) {
        return route.fulfill({ status: 500, json: { detail: "kaputt" } });
      }
      const view: FixedBudgetView = {
        as_of: `${reqMonth}-05`,
        month: reqMonth,
        saved: { amounts: {}, fixed: [], from_month: closed, total: "1080.00" },
        judgement: [
          { key: "hh_housing", group: "housing", budget_class: "need", budget: "1000.00", spent: "1000.00", left: "0.00", difference: "0.00", word: "on_or_under", over: null },
          { key: "hh_other", group: "other", budget_class: "want", budget: "80.00", spent: "100.00", left: "-20.00", difference: "20.00", word: "over", over: "20.00" },
          { key: "uncategorized", group: "other", budget_class: null, budget: "0.00", spent: "25.00", left: "-25.00", difference: "25.00", word: "over", over: "25.00" },
          { key: "hh_fees", group: "fees", budget_class: "need", budget: "0.00", spent: "45.00", left: "-45.00", difference: "45.00", word: "over", over: "45.00" },
          { key: "hh_refund", group: "refund", budget_class: "want", budget: "0.00", spent: "-50.00", left: "50.00", difference: "-50.00", word: "on_or_under", over: null },
        ],
        judgement_groups: [
          { budget_class: "need", group: "housing", budget: "1000.00", spent: "1000.00", left: "0.00" },
          { budget_class: "want", group: "other", budget: "80.00", spent: "100.00", left: "-20.00" },
        ],
        judgement_totals: {
          spent: "1120.00",
          budget: "1080.00",
          difference: "40.00",
          need_spent: "1045.00",
          need_budget: "1000.00",
          need_difference: "45.00",
          want_spent: "50.00",
          want_budget: "80.00",
          want_difference: "-30.00",
        },
      };
      return route.fulfill({ json: view });
    },
  );

  // Zero-budget spending (+45,00 €), negative refund (−50,00 €), and `other` with uncategorized hides contradictory chip
  await page.goto(`/household?monat=${closed}`);
  const card = page.getByRole("region", { name: `Ausgaben im ${shortOf(closed)}` });
  await expect(card).toContainText("+45,00 €");
  await expect(card).toContainText("−50,00 €");
  await card.getByRole("link", { name: /Sonstiges/ }).first().click();
  const otherPanel = detail(page, "Sonstiges");
  await expect(otherPanel).toContainText("125 €");
  await expect(otherPanel).not.toContainText("Budget 80,00 €");

  // earlyClosed suppresses closedComparison and hides budget chips in GroupMonthPanel
  early = true;
  await page.goto("about:blank");
  await page.goto(`/household?monat=${closed}#d-gruppe-housing`);
  const earlyCard = page.getByRole("region", { name: `Ausgaben im ${shortOf(closed)}` });
  await expect(earlyCard).toContainText("Budget ab 3 abgeschlossenen Monaten (1 von 3)");
  const housingPanel = detail(page, "Wohnen");
  await expect(housingPanel).not.toContainText("Budget 1.000,00 €");

  // Failed GET /household-budget/fixed?month= surfaces role="alert"
  early = false;
  failFixed = true;
  await page.goto("about:blank");
  await page.goto(`/household?monat=${closed}`);
  const failedCard = page.getByRole("region", { name: `Ausgaben im ${shortOf(closed)}` });
  await expect(failedCard.getByRole("alert")).toContainText("nicht lesbar");
});
