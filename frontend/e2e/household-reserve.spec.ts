// Haushalt › Reserve (phase 10 §7.14, mockup 33d version 5). The household plan's reads
// (GET /household-plan, /health, /health/months, /household-budget, /household-goal, /accounts),
// the plan's preview and the scenario writes are mocked, since a reserve needs a full ledger;
// every other read is the real API of a fresh workspace. Invented figures only.
//
// - The main card in its five states: reached (frame 1), below with the ways (2), above with the
//   slim card to Ziel and no amount (3), an old balance (4), no account yet (5).
// - The reserve's panel (6), the accounts' panel saving one switch at once (7), the ways' panel
//   (8), „Reserve-Ziel ändern“ (9) and „Puffer ändern“ (9b), each saving only its own levers.
// - The old anchors and card panels open the new panels.
// - Generic mode names no savings plan.
import type { Page, Route } from "@playwright/test";

import type { components } from "../src/api/types";
import { expect, test } from "./support";

type Account = components["schemas"]["Account"];
type BudgetView = components["schemas"]["BudgetView"];
type Health = components["schemas"]["Health"];
type HouseholdLevers = components["schemas"]["HouseholdLevers"];
type HouseholdPlan = components["schemas"]["HouseholdPlan"];
type HouseholdScenario = components["schemas"]["HouseholdScenario"];
type HouseholdScenarioCreate = components["schemas"]["HouseholdScenarioCreate"];
type Reserve = components["schemas"]["Reserve"];

const WORKSPACE = "00000000-0000-4000-8000-000000000c01";
const SAVED_ID = "00000000-0000-4000-8000-000000000c02";
const GIRO = "00000000-0000-4000-8000-000000000c11";
const TAGESGELD = "00000000-0000-4000-8000-000000000c12";
const CARD = "00000000-0000-4000-8000-000000000c13";
const DEPOT = "00000000-0000-4000-8000-000000000c14";
// The state "many" (a long list that folds): three more current accounts, the smallest stale.
const GIRO_B = "00000000-0000-4000-8000-000000000c15";
const GIRO_C = "00000000-0000-4000-8000-000000000c16";
const GIRO_D = "00000000-0000-4000-8000-000000000c17";

function monthsBack(back: number): string {
  const now = new Date();
  const day = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - back, 1));
  return day.toISOString().slice(0, 7);
}

const WINDOW = [monthsBack(4), monthsBack(3), monthsBack(2)];
const TODAY = new Date().toISOString().slice(0, 10);

const LEVERS: HouseholdLevers = {
  reserve_target_months: "6",
  buffer_percent: "10",
  horizon_months: 60,
  net_worth_years: 10,
  value_change: { depot: "0.05", crypto: null, reserve: "0.02" },
  spending_changes: [],
  income_changes: [],
  one_offs: [],
};

const ACCOUNTS = [
  { id: GIRO, label: "Girokonto A", kind: "bank_current", purpose: "private" },
  { id: TAGESGELD, label: "Tagesgeld", kind: "bank_savings", purpose: "private" },
  { id: CARD, label: "Kreditkarte", kind: "credit_card", purpose: "private" },
  { id: DEPOT, label: "Depot", kind: "depot", purpose: "private" },
] as unknown as Account[];

const MORE_ACCOUNTS = [
  { id: GIRO_B, label: "Girokonto B", kind: "bank_current", purpose: "private" },
  { id: GIRO_C, label: "Girokonto C", kind: "bank_current", purpose: "private" },
  { id: GIRO_D, label: "Girokonto D", kind: "bank_current", purpose: "private" },
] as unknown as Account[];

type State = "reached" | "below" | "above" | "stale" | "none" | "many";

function reserveFor(state: State, levers: HouseholdLevers): Reserve {
  const months = levers.reserve_target_months ?? "6";
  const target = (2400 * Number(months)).toFixed(2);
  const amount = state === "below" ? "12600.00" : state === "above" ? "20000.00" : state === "none" ? "0.00" : target;
  const gap = state === "below" ? (Number(target) - 12600).toFixed(2) : "0.00";
  const accounts: Reserve["accounts"] =
    state === "none"
      ? []
      : [
          { account_id: GIRO, kind: "bank_current", balance: "3000.00", as_of: TODAY, origin: "default" },
          {
            account_id: TAGESGELD,
            kind: "bank_savings",
            balance: (Number(amount) - 3000 + 480).toFixed(2),
            as_of: state === "stale" ? "2026-01-05" : TODAY,
            origin: "default",
          },
          { account_id: CARD, kind: "credit_card", balance: "-480.00", as_of: TODAY, origin: "default" },
        ];
  if (state === "many") {
    // Six counted accounts: largest first, Girokonto D (the smallest positive one, 5th) is stale.
    const tagesgeld = accounts.find((a) => a.account_id === TAGESGELD);
    if (tagesgeld) tagesgeld.balance = (Number(tagesgeld.balance) - 1800).toFixed(2);
    accounts.push(
      { account_id: GIRO_B, kind: "bank_current", balance: "900.00", as_of: TODAY, origin: "default" },
      { account_id: GIRO_C, kind: "bank_current", balance: "600.00", as_of: TODAY, origin: "default" },
      { account_id: GIRO_D, kind: "bank_current", balance: "300.00", as_of: "2026-01-05", origin: "default" },
    );
  }
  return {
    accounts,
    amount,
    need: "2400.00",
    need_basis: "needs",
    months: state === "none" ? null : (Number(amount) / 2400).toFixed(1),
    target_months: months,
    target,
    gap,
    state: state === "below" ? "below" : "reached",
    todos:
      state === "stale"
        ? [{ code: "balance_stale", text: "Tagesgeld ist alt", action: "Auszug hochladen", href: `/accounts/${TAGESGELD}?tab=kontoauszuege` }]
        : state === "many"
          ? [{ code: "balance_stale", text: "Girokonto D ist alt", action: "Auszug hochladen", href: `/accounts/${GIRO_D}?tab=kontoauszuege` }]
          : [],
  } as Reserve;
}

function plan(state: State, levers: HouseholdLevers, scenarioId: string | null): HouseholdPlan {
  const buffer = ((1300 * Number(levers.buffer_percent ?? "10")) / 100).toFixed(2);
  const reserve = reserveFor(state, levers);
  const above = state === "above" ? (Number(reserve.amount) - Number(reserve.target)).toFixed(2) : "0.00";
  return {
    as_of: TODAY,
    scenario_id: scenarioId,
    levers,
    newest_closed: WINDOW[WINDOW.length - 1] ?? null,
    window_from: WINDOW[0] ?? null,
    surplus: {
      rows: [
        { key: "mean_income", amount: "5200.00" },
        { key: "mean_regular_spending", amount: "-3900.00" },
        { key: "free_cash", amount: "1300.00" },
        { key: "buffer", amount: `-${buffer}` },
        { key: "investable", amount: "1170.00" },
      ],
    },
    plans: [
      {
        key: "tagesgeld",
        destination_account_id: TAGESGELD,
        destination_payee: null,
        asset_class: "depot",
        monthly: "480.00",
        months: WINDOW,
        overridden: false,
      },
      {
        key: "depot",
        destination_account_id: DEPOT,
        destination_payee: null,
        asset_class: "depot",
        monthly: "500.00",
        months: WINDOW,
        overridden: false,
      },
    ],
    already_invested: "980.00",
    investable_left: "190.00",
    reserve,
    above_target: above,
    reserve_interest: "24.33",
    reserve_need_parts: { fixed: "1600.00", variable: "600.00", flat_gap: "200.00" },
    reserve_candidates: [{ account_id: DEPOT, kind: "depot", rental: false, balance: "31200.00", as_of: TODAY }],
    // Girokonto A's 3.000 € is 1.000 € on its statement and 2.000 € sent to it since.
    reserve_in_transit: (reserve.accounts ?? []).some((a) => a.account_id === GIRO)
      ? [{ account_id: GIRO, statement: "1000.00", in_transit: "2000.00" }]
      : [],
    paths:
      state === "below"
        ? [
            { key: "as_is", paused: [], to_reserve_first_month: "190.00", reached: monthsBack(-11), months_needed: 11, reserve_at_horizon: "20000.00" },
            { key: "pause:depot", paused: ["depot"], to_reserve_first_month: "690.00", reached: monthsBack(-3), months_needed: 3, reserve_at_horizon: "20000.00" },
            { key: "reserve_first", paused: ["tagesgeld", "depot"], to_reserve_first_month: "1170.00", reached: monthsBack(-2), months_needed: 2, reserve_at_horizon: "20000.00" },
          ]
        : [],
    months: [],
    todos: [],
  };
}

function health(): Health {
  return {
    as_of: TODAY,
    window: { months: WINDOW, enough: true },
    savings_rate: null,
    reserve: null,
    debt: null,
    marks: {},
    proposals: [],
    todos: [],
  } as unknown as Health;
}

function budget(): BudgetView {
  return {
    as_of: TODAY,
    scenario_id: null,
    window: { months: WINDOW, enough: true },
    months: [],
    income: { monthly: "5200.00", total: "15600.00", rental_monthly: "0.00", private_monthly: "5200.00" },
    lines: [],
    housing: null,
    targets: {},
    references: [],
    todos: [],
  } as unknown as BudgetView;
}

async function serve(page: Page, path: string, body: (url: URL) => unknown): Promise<void> {
  await page.route(
    (url) => url.pathname === path,
    (route: Route) =>
      route.request().method() === "GET" ? route.fulfill({ json: body(new URL(route.request().url())) }) : route.fallback(),
  );
}

async function mockReserve(page: Page, state: State, mode: "own_use" | "generic" = "own_use") {
  const posted: HouseholdScenarioCreate[] = [];
  const previews: HouseholdLevers[] = [];
  const rows: HouseholdScenario[] = [
    {
      name: "Standard",
      is_default: true,
      withdrawn: false,
      supersedes_id: null,
      levers: LEVERS,
      id: SAVED_ID,
      workspace_id: WORKSPACE,
      created_at: "2026-11-17T09:00:00Z",
      created_by: null,
    },
  ];
  await page.route(
    (url) => url.pathname === "/api/household-scenarios",
    async (route: Route) => {
      if (route.request().method() === "POST") {
        const body = route.request().postDataJSON() as HouseholdScenarioCreate;
        posted.push(body);
        const row: HouseholdScenario = {
          ...body,
          id: `00000000-0000-4000-8000-000000000d1${posted.length}`,
          workspace_id: WORKSPACE,
          created_at: "2026-11-20T09:00:00Z",
          created_by: null,
        } as HouseholdScenario;
        rows.push(row);
        return route.fulfill({ status: 201, json: row });
      }
      return route.fulfill({ json: rows });
    },
  );
  const newest = () => rows[rows.length - 1];
  await serve(page, "/api/household-plan", () => plan(state, { ...LEVERS, ...(newest()?.levers ?? {}) }, newest()?.id ?? null));
  await page.route(
    (url) => url.pathname === "/api/household-plan/preview",
    (route: Route) => {
      const body = route.request().postDataJSON() as { levers: HouseholdLevers };
      previews.push(body.levers);
      return route.fulfill({ json: plan(state, body.levers, null) });
    },
  );
  await serve(page, "/api/accounts", () => (state === "many" ? [...ACCOUNTS, ...MORE_ACCOUNTS] : ACCOUNTS));
  await serve(page, "/api/household-budget", () => budget());
  await serve(page, "/api/health", () => health());
  await serve(page, "/api/health/months", () => []);
  await serve(page, "/api/health/net-worth-series", () => []);
  await page.route(
    (url) => url.pathname === "/api/workspace/settings",
    async (route: Route) => {
      if (route.request().method() !== "GET") return route.fallback();
      const response = await route.fetch();
      const json = (await response.json()) as Record<string, unknown>;
      return route.fulfill({ response, json: { ...json, advice_mode: mode } });
    },
  );
  return { posted, previews };
}

function sidePanel(page: Page, name: string) {
  return page.getByRole("complementary", { name }).or(page.getByRole("dialog", { name }));
}

const mainCard = (page: Page) => page.locator(".reserve-main");

// The settings route passes through to the API; a save refetches it, and the test may end while
// that request is in flight. Drop the routes first so it cannot fail a passed test.
test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

test("reached: the green card, its accounts, the buffer, no ways; the reserve's panel shows its four steps", async ({ page, signedIn }) => {
  void signedIn;
  await mockReserve(page, "reached");
  await page.goto("/household?tab=reserve");
  await expect(mainCard(page)).toHaveClass(/k-tone-up/);
  await expect(mainCard(page)).toContainText("erreicht");
  await expect(mainCard(page)).toContainText(/von 14\.400\s€/);
  await expect(page.getByTestId("reserve-amount")).toHaveText(/14\.400\s€/);
  await expect(page.locator(".reserve-counts")).toContainText("3 Konten");
  // A debt with the minus sign U+2212, as 33d v5 writes it.
  await expect(page.locator(".reserve-counts")).toContainText(/\u2212480\s€/);
  // Money on its way shows apart, as Konten does: the statement balance, then „+ … unterwegs“.
  const giro = page.locator(".reserve-counts .k-row", { hasText: "Girokonto A" });
  await expect(giro).toContainText(/1\.000\s€/);
  await expect(giro).toContainText(/\+ 2\.000\s€ unterwegs/);
  await expect(page.locator(".reserve-buffer")).toContainText(/130\s€/);
  await expect(page.locator(".reserve-ways")).toHaveCount(0);
  await expect(page.locator(".reserve-above")).toHaveCount(0);

  await mainCard(page).click();
  const panel = sidePanel(page, "Eure Reserve");
  await expect(panel).toContainText("1 · Eure Konten heute");
  await expect(panel).toContainText("Kreditkarte, noch offen");
  await expect(panel).toContainText("Girokonto A, unterwegs (noch auf keinem Auszug)");
  await expect(panel).toContainText("Reserve heute");
  await expect(panel).toContainText("Notwendiges · Fest");
  await expect(panel).toContainText("Wohnung · Lücke");
  await expect(panel).toContainText(/Reicht für\s*6,0 Monate/);
  await expect(panel).toContainText("Darüber");
  await expect(panel).toContainText("Wünsche und Einmaliges zählen nicht");
});

test("„Reserve-Ziel ändern“ previews the new target and saves only the target and the rate", async ({ page, signedIn }) => {
  void signedIn;
  const { posted, previews } = await mockReserve(page, "reached");
  await page.goto("/household?tab=reserve#d-reserve-ziel");
  const form = sidePanel(page, "Reserve-Ziel ändern");
  await expect(form.getByRole("button", { name: "Speichern" })).toBeDisabled();
  // Frame 9: two square buttons with the months between them.
  const more = form.getByRole("button", { name: "Reserveziel erhöhen" });
  const box = await more.boundingBox();
  expect(box && Math.abs(box.width - box.height)).toBeLessThan(1);
  await more.click();
  await expect(form.getByTestId("reserve-new-target")).toHaveText(/15\.600\s€/);
  expect(previews.at(-1)?.reserve_target_months).toBe("6.5");
  // A savings rate: −1 % to 10 % (Luis, 3 Dec 2026).
  await form.getByLabel("Zins der Reserve im Jahr").fill("12");
  await expect(form).toContainText("Bitte einen Zins zwischen −1 und 10 % eintragen.");
  await expect(form.getByRole("button", { name: "Speichern" })).toBeDisabled();
  await form.getByLabel("Zins der Reserve im Jahr").fill("-0,5");
  await expect(form).not.toContainText("Bitte einen Zins zwischen");
  // A tap anywhere in the box types into the field, not only on the value at its left.
  await form.getByRole("button", { name: "Reserveziel erhöhen" }).focus();
  const rateBox = form.locator(".reserve-rate-box");
  const boxSize = await rateBox.boundingBox();
  await rateBox.click({ position: { x: (boxSize?.width ?? 40) - 8, y: (boxSize?.height ?? 20) / 2 } });
  await expect(form.getByLabel("Zins der Reserve im Jahr")).toBeFocused();
  await form.getByLabel("Zins der Reserve im Jahr").fill("3");
  // Frame 9: the rate as one box with its unit, no hint under it.
  await expect(form.locator(".reserve-rate-box input")).toHaveValue("3");
  await expect(form.locator(".reserve-rate-box")).toHaveText("%");
  await expect(form).not.toContainText("leer lassen");
  await form.getByRole("button", { name: "Speichern" }).click();
  await expect.poll(() => posted.length).toBe(1);
  const levers = posted[0]?.levers;
  expect(levers?.reserve_target_months).toBe("6.5");
  expect(levers?.value_change?.reserve).toBe("0.03");
  expect(levers?.buffer_percent).toBe("10");
  // Saved, the reserve's panel is open again with the new target.
  await expect(sidePanel(page, "Eure Reserve")).toContainText(/15\.600\s€/);
});

test("below: the ways card, and the ways' panel divides what is missing by each way", async ({ page, signedIn }) => {
  void signedIn;
  await mockReserve(page, "below");
  await page.goto("/household?tab=reserve");
  await expect(mainCard(page)).toHaveClass(/k-tone-warn/);
  await expect(mainCard(page)).toContainText(/1\.800\s€ fehlen/);
  const ways = page.locator(".reserve-ways");
  await expect(ways).toContainText("3 Wege");
  await expect(ways.locator("[data-path]")).toHaveCount(3);
  await expect(ways.locator('[data-path="as_is"]')).toContainText("Weiter wie bisher");
  await expect(ways.locator('[data-path="pause:depot"]')).toContainText("Depot-Sparplan pausiert");
  await expect(ways.locator('[data-path="reserve_first"]')).toContainText("Alles in die Reserve");
  await ways.locator('[data-path="as_is"]').click();
  const panel = sidePanel(page, "Wege zum Reserve-Ziel");
  await expect(panel).toContainText("1 · Was fehlt");
  await expect(panel).toContainText("Sparplan Tagesgeld");
  await expect(panel).toContainText("Gespart im Monat");
  await expect(panel).toContainText("Rest und Sparplan Depot");
  await expect(panel).toContainText("Alles Gesparte");
  // Frame 8: the note closes the last way's card, and only „Voll im“ is the tinted result row.
  const lastWay = panel.locator(".reserve-way-step").last();
  await expect(lastWay).toContainText("Keiner der Wege ist besser; ihr wählt.");
  await expect(lastWay.locator(".k-calc-row.k-res")).toHaveCount(1);
  await expect(lastWay.locator(".k-calc-row.k-res")).toContainText("Voll im");
  await expect(panel.getByRole("link", { name: "In Durchspielen ansehen" })).toBeVisible();
});

test("above: a slim card to Ziel naming the amount above the target", async ({ page, signedIn }) => {
  void signedIn;
  await mockReserve(page, "above");
  await page.goto("/household?tab=reserve");
  await expect(mainCard(page)).toContainText("über dem Ziel");
  const above = page.locator(".reserve-above");
  await expect(above).toContainText(/Über dem Ziel: 5\.600\s€/);
  await expect(above).toContainText("Ziel ›");
  await expect(above).toContainText("anlegen oder liegen lassen entscheidet ihr im Ziel-Plan");
  await expect(above).toHaveAttribute("href", /tab=ziel/);
});

test("a long list folds: six accounts show four, a stale one never folds", async ({ page, signedIn }) => {
  void signedIn;
  await mockReserve(page, "many");
  await page.goto("/household?tab=reserve");
  const counts = page.locator(".reserve-counts");
  const row = (name: string) => counts.locator(".k-row", { hasText: name });
  await expect(counts).toContainText("6 Konten");
  // Shown: the four largest and the stale Girokonto D (5th); the card's debt (6th) folds.
  for (const name of ["Tagesgeld", "Girokonto A", "Girokonto B", "Girokonto C", "Girokonto D"]) {
    await expect(row(name)).toBeVisible();
  }
  await expect(row("Girokonto D")).toContainText("Stand");
  await expect(row("Kreditkarte")).toBeHidden();
  const toggle = counts.locator("summary.k-fold-toggle");
  await expect(toggle).toContainText("Alle 6 Konten");
  await toggle.click();
  await expect(row("Kreditkarte")).toBeVisible();
  await toggle.click();
  await expect(row("Kreditkarte")).toBeHidden();
  await expect(row("Girokonto D")).toBeVisible();
});

test("an old balance: „Stand prüfen“ and the upload to-do on its account", async ({ page, signedIn }) => {
  void signedIn;
  await mockReserve(page, "stale");
  await page.goto("/household?tab=reserve");
  await expect(mainCard(page)).toHaveClass(/k-tone-warn/);
  await expect(mainCard(page)).toContainText("Stand prüfen");
  const counts = page.locator(".reserve-counts");
  await expect(counts).toContainText(/Tagesgeld ist \d+ Wochen alt/);
  await expect(counts.getByRole("link", { name: "Auszug hochladen" })).toHaveAttribute("href", `/accounts/${TAGESGELD}?tab=kontoauszuege`);
});

test("no account yet: „Konten wählen“ opens the accounts, and one switch saves only the reserve's accounts", async ({ page, signedIn }) => {
  void signedIn;
  const { posted } = await mockReserve(page, "none");
  await page.goto("/household?tab=reserve");
  await expect(mainCard(page)).toContainText("Noch keine Konten");
  await expect(page.locator(".reserve-counts")).toHaveCount(0);
  await page.getByRole("link", { name: "Konten wählen" }).click();
  const panel = sidePanel(page, "Was zählt");
  await expect(panel).toContainText("Depot nicht");
  const depot = panel.getByRole("switch", { name: "Depot zählt zur Reserve" });
  await expect(depot).toHaveAttribute("aria-checked", "false");
  await depot.click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0]?.levers?.reserve_accounts).toEqual({ added: [DEPOT], removed: [] });
  expect(posted[0]?.levers?.reserve_target_months).toBe("6");
});

test("„Puffer ändern“: the amount follows the preview, saved with the buffer's keys only", async ({ page, signedIn }) => {
  void signedIn;
  const { posted } = await mockReserve(page, "reached");
  await page.goto("/household?tab=reserve");
  await page.locator(".reserve-buffer").click();
  const form = sidePanel(page, "Puffer ändern");
  await expect(form.getByTestId("reserve-buffer-amount")).toHaveText(/130\s€/);
  // The setting stays a percent; beside the stepper, what it means in euros (frame 9b, Luis 1 Dec 2026).
  await expect(form.locator(".k-stepper b")).toHaveText(/^10\s%$/);
  await expect(form.getByTestId("reserve-buffer-euro")).toHaveText(/etwa 130\s€ im Monat/);
  await form.getByRole("button", { name: "Puffer erhöhen" }).click();
  await expect(form.getByTestId("reserve-buffer-amount")).toHaveText(/195\s€/);
  await expect(form.locator(".k-stepper b")).toHaveText(/^15\s%$/);
  await expect(form.getByTestId("reserve-buffer-euro")).toHaveText(/etwa 195\s€ im Monat/);
  await form.getByRole("button", { name: "Speichern" }).click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0]?.levers?.buffer_percent).toBe("15");
  expect(posted[0]?.levers?.reserve_target_months).toBe("6");
  // Saved from its own card, the form closes back to the page, not onto the reserve's panel.
  await expect(sidePanel(page, "Puffer ändern")).toBeHidden();
  await expect(sidePanel(page, "Eure Reserve")).toBeHidden();
});

test("the old anchors and card panels open the new panels", async ({ page, signedIn }) => {
  void signedIn;
  await mockReserve(page, "reached");
  await page.goto("/household?tab=reserve#puffer");
  await expect(sidePanel(page, "Puffer ändern")).toBeVisible();
  await expect(page).toHaveURL(/#d-reserve-puffer$/);
  await page.goto("/household?tab=reserve#reserve-ziel");
  await expect(sidePanel(page, "Reserve-Ziel ändern")).toBeVisible();
  await page.goto("/household?tab=reserve#d-reservekarte-bedarf");
  await expect(sidePanel(page, "Eure Reserve")).toBeVisible();
  await page.goto("/household#d-monatsbudget-puffer");
  await expect(sidePanel(page, "Puffer ändern")).toBeVisible();
  await expect(page).toHaveURL(/tab=reserve#d-reserve-puffer$/);
});

test("generic mode names no savings plan on the ways", async ({ page, signedIn }) => {
  void signedIn;
  await mockReserve(page, "below", "generic");
  await page.goto("/household?tab=reserve");
  const ways = page.locator(".reserve-ways");
  await expect(ways.locator('[data-path="pause:depot"]')).toContainText("Ein Sparplan pausiert");
  await expect(ways).not.toContainText("Depot");
  await ways.locator('[data-path="as_is"]').click();
  const panel = sidePanel(page, "Wege zum Reserve-Ziel");
  await expect(panel).toContainText("Sparpläne zusammen");
  await expect(panel).toContainText("Rest und ein Sparplan");
  await expect(panel).not.toContainText("Sparplan Tagesgeld");
  await expect(panel).not.toContainText("Sparplan Depot");
});
