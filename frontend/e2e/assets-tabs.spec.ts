// Anlagen in four tabs (docs/phases/phase-10.md §7.6, mockup 20d): Übersicht, ETF, Krypto and
// Immobilie, each portfolio with its gain since the start. The reads of the holdings and of the
// gain (GET /assets/overview, /assets/performance, /assets/etf, /holdings/crypto,
// /properties/payback, /health) are mocked, since a workspace with a depot, an exchange and a
// flat needs a full ledger; every other read is the real API of a fresh workspace. Invented
// figures and names only.
//
// - Übersicht: the total large with the split of the assets inside it, no card „Aufteilung des
//   Vermögens“, no fund or coin listed, a card per kind that opens its tab, the Immobilie card
//   with „X von Y eigenem Geld zurück“ (Luis, 23 Nov 2026).
// - At phone width (390 × 844) Anlagen has no sideways scroll; „Vermögen im Verlauf“ and the net
//   worth in some years left Übersicht (§7.16 (e), D327).
// - §7.16 (c), D327: the money-weighted percent beside every gain (the server's figure), and a
//   depot under a year of history says „Jahresrendite ab einem Jahr Verlauf“ (§7.16 (d)).
// - ETF: „ETF gesamt“, the gain since the start, a card per depot opening its payments; no
//   Sparer-Pauschbetrag or Vorabpauschale card.
// - Krypto: the total with the gain since the start, „Heute steuerfrei verkaufbar“ opening the
//   tax-free lots, a card per exchange, „Bestandsnachweis 31.12.“ as a button at the foot.
// - Planung's old Immobilie links land on Anlagen › Immobilie with their levers.
// - „Für euer Ziel“ (§7.9 (e) 3) sits after the gain card when the household follows a route
//   (GET /household-goal/tracking mocked), with no sideways scroll on a phone, light and dark.
import type { Page, Route } from "@playwright/test";

import type { components } from "../src/api/types";
import { expect, test } from "./support";

type AssetsOverview = components["schemas"]["AssetsOverview"];
type AssetsPerformance = components["schemas"]["AssetsPerformance"];
type PortfolioFigures = components["schemas"]["PortfolioFigures"];
type PropertiesPayback = components["schemas"]["PropertiesPayback"];
type EtfToday = components["schemas"]["EtfToday"];
type CryptoHoldings = components["schemas"]["CryptoHoldings"];
type NetWorthPoint = components["schemas"]["NetWorthPoint"];
type GoalTracking = components["schemas"]["GoalTracking"];
type SellPlan = components["schemas"]["SellPlan"];

const DEPOT = "00000000-0000-4000-8000-000000000a01";
const EXCHANGE = "00000000-0000-4000-8000-000000000a02";
const FUND = "00000000-0000-4000-8000-000000000a03";
const FLAT = "00000000-0000-4000-8000-000000000a04";
const ON = "2026-11-20";

function figures(
  value: string,
  paidIn: string,
  gain: string,
  ratio: string,
  yearly: string | null,
  start: string,
  weighted: string | null = null,
): PortfolioFigures {
  return {
    start,
    value_eur: value,
    paid_in_eur: paidIn,
    taken_out_eur: "0.00",
    gain_eur: gain,
    gain_ratio: ratio,
    yearly_return: yearly,
    no_rate: yearly == null ? "short_history" : null,
    unpriced_flows: 0,
    unvalued_positions: 0,
    money_weighted_percent: weighted,
    average_invested_eur: null,
    no_percent: weighted == null ? "not_invested" : null,
  };
}

const performance: AssetsPerformance = {
  as_of: ON,
  portfolios: [
    {
      account_id: DEPOT,
      label: "Depot Beispiel",
      kind: "depot",
      figures: figures("24000.00", "20000.00", "4000.00", "0.2", null, "2026-03-16", "21.4"),
      flows: [{ on: "2026-03-16", amount_eur: "20000.00", kind: "transfer", internal: true }],
      unbooked_lines: 0,
      waiting: false,
    },
    {
      account_id: EXCHANGE,
      label: "Börse Beispiel",
      kind: "exchange",
      figures: figures("5000.00", "4000.00", "1000.00", "0.25", "0.08", "2023-03-01", "26.3"),
      flows: [{ on: "2023-03-01", amount_eur: "4000.00", kind: "transfer", internal: true }],
      unbooked_lines: 0,
      waiting: false,
    },
  ],
  etf: figures("24000.00", "20000.00", "4000.00", "0.2", null, "2026-03-16", "21.4"),
  crypto: figures("5000.00", "4000.00", "1000.00", "0.25", "0.08", "2023-03-01", "26.3"),
  invested: figures("29000.00", "24000.00", "5000.00", "0.2083", null, "2023-03-01", "22.7"),
  property_estimate_eur: "300000.00",
  property_loans_eur: "200000.00",
  property_equity_eur: "100000.00",
  total_eur: "129000.00",
  // The legend's shares come from the server, whole percents adding up to 100 (largest remainder).
  kind_percents: { etf: 19, crypto: 4, property: 77 },
  distributions_year: 2026,
  distributions_eur: "120.00",
  distributions_tax_eur: "0.00",
};

const overview: AssetsOverview = {
  on: ON,
  accounts: [
    {
      account_id: DEPOT,
      label: "Depot Beispiel",
      kind: "depot",
      counts_to_reserve: false,
      positions: [
        {
          asset_id: FUND,
          kind: "etf",
          name: "Testfonds Welt",
          units: "100",
          value_eur: "24000.00",
          stale: false,
          from_report: false,
        },
      ],
      value_eur: "24000.00",
      cash: [],
      total_eur: "24000.00",
    },
  ],
  // The invested value of GET /assets/performance: the overview's total, cash included.
  total_eur: "29000.00",
  by_kind: { etf: "24000.00", crypto: "4000.00", cash: "1000.00" },
  stale_positions: 0,
  unvalued_positions: 0,
  waiting: [],
};

// The sale today: its profit is the property's gain, and the money-weighted percent is the
// server's (§7.16 (b) 2, D327); the screen only shows them.
const saleToday = {
  year: 2026,
  value: "300000.00",
  selling_costs_rate: "0.05",
  selling_costs: "15000.00",
  taxable: true,
  sale_tax: "1000.00",
  tax_not_computed: false,
  loan_balance: "200000.00",
  net_proceeds: "84000.00",
  profit: "30000.00",
};

const payback: PropertiesPayback = {
  properties: [
    {
      property_id: FLAT,
      label: "Wohnung Beispiel",
      paid_in: "60000.00",
      cash_back: "6000.00",
      sale_today: saleToday,
      money_weighted_percent: "52.1",
      average_invested_eur: "57580.00",
      no_percent: null,
    },
  ],
  paid_in: "60000.00",
  cash_back: "6000.00",
  arrived: "6000.00",
  expected_tax_refund: "0.00",
  profit_today: "30000.00",
  money_weighted_percent: "52.1",
  average_invested_eur: "57580.00",
  no_percent: null,
};

const etf: EtfToday = {
  on: ON,
  accounts: [{ account_id: DEPOT, label: "Depot Beispiel", positions: [], value_eur: "24000.00", cash: [], total_eur: "24000.00" }],
  total_eur: "24000.00",
  documents: [],
  documents_total: 0,
  documents_unread: 0,
  documents_new: 0,
  // The server's own read of the depot's distributions, this year and last (since the ETF tab's
  // Ausschüttungen card reads it, phase 10 §7.14, mockup 33g).
  distributions: [
    {
      year: 2026,
      gross_eur: "120.00",
      tax_eur: "0.00",
      net_eur: "120.00",
      payments: [
        {
          on: "2026-03-16",
          account_id: DEPOT,
          account_label: "Depot Beispiel",
          asset_id: FUND,
          name: "Fonds Beispiel",
          gross_eur: "120.00",
          tax_eur: "0.00",
          net_eur: "120.00",
        },
      ],
    },
    { year: 2025, gross_eur: "0.00", tax_eur: "0.00", net_eur: "0.00", payments: [] },
  ],
};

const crypto: CryptoHoldings = {
  on: ON,
  total_eur: "5000.00",
  cash_eur: "0.00",
  total_with_cash_eur: "5000.00",
  unvalued_coins: 0,
  unrealized_eur: "1000.00",
  unrealized_excluded: 0,
  tax_free_today_eur: "0.00",
  tax_free_today_excluded: 0,
  next_tranche: null,
  accounts: [{ account_id: EXCHANGE, label: "Börse Beispiel", kind: "exchange", value_eur: "5000.00", cash_eur: "0.00", total_eur: "5000.00", unvalued_coins: 0, unrealized_excluded: 0 }],
  coins: [],
  unfilled_movements: 0,
  waiting: [],
};

/** Twelve month-ends of „Vermögen im Verlauf“, the longest list a phone has to fit. */
function series(): NetWorthPoint[] {
  return Array.from({ length: 12 }, (_, index) => {
    const month = new Date(Date.UTC(2025, 11 + index, 1));
    const end = new Date(Date.UTC(month.getUTCFullYear(), month.getUTCMonth() + 1, 0));
    return {
      month_end: end.toISOString().slice(0, 10),
      total: `${1120000 + index * 1300}.00`,
      change: "1300.00",
      saved: "1300.00",
      other: "0.00",
    };
  });
}

/** Serve JSON for GET requests to exactly this API path; other methods go on to the real API. */
async function serve(page: Page, path: string, body: () => unknown): Promise<void> {
  await page.route(
    (url) => url.pathname === path,
    (route: Route) => (route.request().method() === "GET" ? route.fulfill({ json: body() }) : route.fallback()),
  );
}

async function holdings(page: Page): Promise<void> {
  await serve(page, "/api/assets/overview", () => overview);
  await serve(page, "/api/assets/performance", () => performance);
  await serve(page, "/api/properties/payback", () => payback);
  await serve(page, "/api/assets/etf", () => etf);
  await serve(page, "/api/holdings/crypto", () => crypto);
  await serve(page, "/api/health", () => ({ series: series() }));
}

test("Übersicht shows the total with its split, a card per kind and no fund", async ({ page, signedIn }) => {
  void signedIn;
  await holdings(page);
  await page.goto("/assets");

  // The main card „Eure Anlagen“ (mockup 33f): the total in whole euros, the gain since the start
  // as its chip and the split of ETF, Krypto and Immobilie as a bar with each kind's share.
  const total = page.getByRole("link", { name: "Eure Anlagen öffnen" });
  await expect(total).toContainText("129.000 €");
  await expect(total).toContainText("+5.000 € seit Start");
  await expect(total).toContainText("+22,7 %");
  await expect(total.getByRole("img", { name: "Aufteilung der Anlagen" })).toBeVisible();
  await expect(total).toContainText("Immobilie 77 %");
  await expect(page.getByRole("region", { name: "Aufteilung des Vermögens" })).toHaveCount(0);
  // §7.16 (e): no net-worth card on the tab.
  await expect(page.getByRole("region", { name: "Vermögen im Verlauf" })).toHaveCount(0);
  await expect(page.getByRole("region", { name: "Vermögen in einigen Jahren: eure Annahme" })).toHaveCount(0);
  // No fund and no coin is listed on Übersicht.
  await expect(page.getByText("Testfonds Welt")).toHaveCount(0);

  // One card per kind: the value and its gain; the Immobilie card names the flat's equity.
  await expect(page.getByRole("link", { name: "ETF öffnen" })).toContainText("24.000 €");
  await expect(page.getByRole("link", { name: "Krypto öffnen" })).toContainText("+1.000 € seit Start");
  await expect(page.getByRole("link", { name: "Krypto öffnen" })).toContainText("+26,3 %");
  await expect(page.getByRole("link", { name: "ETF öffnen" })).toContainText("+21,4 %");
  await expect(page.getByRole("link", { name: "Immobilie öffnen" })).toContainText("100.000 €");
  await expect(page.getByRole("link", { name: "Immobilie öffnen" })).toContainText("Eigenkapital · Wohnung Beispiel");
  // §7.16 (c): the property's gain if sold today with its money-weighted percent.
  await expect(page.getByRole("link", { name: "Immobilie öffnen" })).toContainText("+30.000 € bei Verkauf heute");
  await expect(page.getByRole("link", { name: "Immobilie öffnen" })).toContainText("+52,1 %");

  // The main card's panel: what the household has, then the gain since the start, with the money
  // back from the property among its footnotes (the old Immobilie card's line).
  await total.click();
  const panel = page.getByRole("complementary", { name: "Eure Anlagen" });
  await expect(panel).toContainText("1 · Was ihr habt");
  await expect(panel).toContainText("Immobilie · Eigenkapital");
  await expect(panel).toContainText("Gewinn seit Start");
  await expect(panel).toContainText("+5.000 €");
  await expect(panel).toContainText("6.000 € von 60.000 € eigenem Geld sind aus der Immobilie zurück.");
  await page.goto("/assets");
  await page.getByRole("link", { name: "ETF öffnen" }).click();
  await expect(page).toHaveURL("/assets?tab=etf");
});

test("Anlagen has no sideways scroll on a phone", async ({ page, signedIn }) => {
  void signedIn;
  await holdings(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/assets");
  await expect(page.getByRole("link", { name: "Eure Anlagen öffnen" })).toContainText("129.000 €");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);

  for (const tab of ["etf", "krypto"]) {
    await page.goto(`/assets?tab=${tab}`);
    await expect(page.getByRole("link", { name: tab === "etf" ? "Depot Beispiel" : "Börse Beispiel" })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  }
});

test("ETF shows its total, the gain since the start and a card per depot", async ({ page, signedIn }) => {
  void signedIn;
  await holdings(page);
  await page.goto("/assets?tab=etf");

  // 33g: the cards show whole euros; the main card, the performance card and the distributions
  // card are cards of the kit (the first and the last open a panel).
  await expect(page.getByRole("link", { name: "ETF gesamt" })).toContainText("24.000 €");
  const performanceCard = page.getByRole("region", { name: "Wertentwicklung · ETF" });
  await expect(performanceCard).toContainText("+4.000 €");
  // §7.16 (c): the money-weighted percent replaces the simple one; (d) under a year, the note.
  await expect(performanceCard).toContainText("+21,4 %");
  await expect(performanceCard).not.toContainText("+20,0 %");
  await expect(performanceCard).toContainText("Jahresrendite ab einem Jahr Verlauf");
  const depot = page.getByRole("link", { name: "Depot Beispiel" });
  await expect(depot).toContainText("+21,4 %");
  await expect(depot).toContainText("Jahresrendite ab einem Jahr Verlauf");
  await expect(page.getByRole("link", { name: "Ausschüttungen 2026" })).toContainText("120 €");
  await expect(page.getByText("Sparer-Pauschbetrag")).toHaveCount(0);
  await expect(page.getByText("Vorabpauschale")).toHaveCount(0);

  await page.getByRole("link", { name: "Depot Beispiel" }).click();
  const panel = page.getByRole("complementary", { name: "Depot Beispiel" });
  await expect(panel.getByRole("heading", { name: "Ein- und Auszahlungen" })).toBeVisible();
  await expect(panel).toContainText("20.000,00 €");
});

test("Krypto keeps its cards, opens the tax-free lots and has the holdings statement in its main panel", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  await holdings(page);
  await page.goto("/assets?tab=krypto");

  // 33i: the main card and „Wertentwicklung · Krypto“ are kit cards; the euros are whole.
  const total = page.getByRole("region", { name: "Krypto gesamt" });
  await expect(total).toContainText("5.000 €");
  await expect(page.getByRole("region", { name: "Wertentwicklung · Krypto" })).toContainText("+1.000 €");
  await expect(page.getByRole("region", { name: "Wertentwicklung · Krypto" })).toContainText("+26,3 %");
  await expect(page.getByRole("region", { name: "Börse Beispiel" })).toContainText("+26,3 %");

  // 33i frame 1: the tax-free lots open in „Verkaufsplan“ (the old hash #d-steuerfrei-… too);
  // the year-end statement moved into the main card's panel.
  await page.getByRole("link", { name: "Verkaufsplan" }).click();
  await expect(page.getByRole("complementary", { name: "Verkaufsplan" })).toBeVisible();

  await page.goto("/assets?tab=krypto#d-krypto-gesamt");
  await page.getByRole("complementary", { name: "Krypto" }).getByRole("link", { name: /Bestandsnachweis 31\.12\./ }).click();
  await expect(page.getByRole("complementary", { name: "Bestandsnachweis zum Jahresende" })).toBeVisible();

  await page.getByRole("link", { name: "Börse Beispiel" }).click();
  await expect(page.getByRole("complementary", { name: "Börse Beispiel" })).toBeVisible();
});

/** Phase 10 §7.26 (a): GET /holdings/crypto/sell-plan under a tracked plan (the DB test's
 * figures, tests/db/test_sell_plan.py): one Bitcoin purchase tax-free above its goal price, one
 * not yet tax-free. */
const BTC = "00000000-0000-4000-8000-000000000b01";
const sellPlan: SellPlan = {
  on: ON,
  goal: {
    rate: "0.060",
    due_month: "2029-12",
    months_left: 32,
    due_value: "250600.00",
    target: "250000.00",
    lead_due_eur: "600.00",
    lead_today_eur: "513.46",
    total_eur: "1200.00",
    uncounted_eur: "0.00",
    counted_eur: "1200.00",
    need_eur: "686.54",
  },
  no_goal: null,
  plan_check: false,
  ready_eur: "800.00",
  coins: [
    {
      coin_id: BTC,
      symbol: "BTC",
      name: "Bitcoin",
      price_eur: "80000.00000000",
      paid_in_eur: "700.00",
      need_eur: "686.54",
      ready_units: "0.0100000000",
      ready_eur: "800.00",
      ready_lots: 1,
      lots: [
        {
          lot_id: "00000000-0000-4000-8000-000000000c01",
          account_id: EXCHANGE,
          account_ids: [EXCHANGE],
          lot_count: 1,
          acquired_on: "2025-04-05",
          tax_free: true,
          tax_free_from: "2026-04-06",
          unknown_origin: false,
          units: "0.0100000000",
          cost_eur: "300.00",
          value_eur: "800.00",
          need_eur: "294.23",
          goal_price: "29423.00",
          state: "ready",
        },
        {
          lot_id: "00000000-0000-4000-8000-000000000c02",
          account_id: EXCHANGE,
          account_ids: [EXCHANGE],
          lot_count: 1,
          acquired_on: "2026-02-01",
          tax_free: false,
          tax_free_from: "2027-02-02",
          unknown_origin: false,
          units: "0.0050000000",
          cost_eur: "400.00",
          value_eur: "400.00",
          need_eur: "392.31",
          goal_price: "78462.00",
          state: "not_tax_free",
        },
      ],
    },
  ],
  days: [
    {
      kind: "tax_free_today",
      day: null,
      tax_free_today: true,
      total_eur: "800.00",
      ready_eur: "800.00",
      coin_count: 1,
      items: [
        {
          coin_id: BTC,
          symbol: "BTC",
          name: "Bitcoin",
          price_eur: "80000.00000000",
          lot_id: "00000000-0000-4000-8000-000000000c01",
          account_id: EXCHANGE,
          account_ids: [EXCHANGE],
          lot_count: 1,
          acquired_on: "2025-04-05",
          tax_free: true,
          tax_free_from: "2026-04-06",
          unknown_origin: false,
          units: "0.0100000000",
          cost_eur: "300.00",
          value_eur: "800.00",
          need_eur: "294.23",
          goal_price: "29423.00",
          state: "ready",
        },
      ],
    },
    {
      kind: "date",
      day: "2027-02-02",
      tax_free_today: false,
      total_eur: "400.00",
      ready_eur: "0.00",
      coin_count: 1,
      items: [
        {
          coin_id: BTC,
          symbol: "BTC",
          name: "Bitcoin",
          price_eur: "80000.00000000",
          lot_id: "00000000-0000-4000-8000-000000000c02",
          account_id: EXCHANGE,
          account_ids: [EXCHANGE],
          lot_count: 1,
          acquired_on: "2026-02-01",
          tax_free: false,
          tax_free_from: "2027-02-02",
          unknown_origin: false,
          units: "0.0050000000",
          cost_eur: "400.00",
          value_eur: "400.00",
          need_eur: "392.31",
          goal_price: "78462.00",
          state: "not_tax_free",
        },
      ],
    },
  ],
};

test("Krypto's sell plan with goal prices: the ready euros on the card, each purchase's state and „So rechnen wir“", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  await holdings(page);
  await serve(page, "/api/holdings/crypto/sell-plan", () => sellPlan);
  await page.goto("/assets?tab=krypto");

  const card = page.getByRole("link", { name: "Verkaufsplan" });
  await expect(card).toContainText("800 €");
  await expect(card).toContainText("bereit zum Verkauf");
  await expect(card).toContainText("Bitcoin");

  await card.click();
  const panel = page.getByRole("complementary", { name: "Verkaufsplan" });
  await expect(panel).toContainText(/bei 6(,0)? % im Jahr/);
  await expect(panel).toContainText("Heute steuerfrei");
  await expect(panel).toContainText("bereit");
  await expect(panel).toContainText("ab 29.423 € · jetzt 80.000 €");
  await expect(panel).toContainText("02.02.2027");
  await panel.getByRole("button", { name: /02\.02\.2027/ }).click();
  await expect(panel).toContainText("noch nicht steuerfrei");
  await panel.getByRole("radio", { name: "Nach Coin" }).click();
  await expect(panel).toContainText("ab 29.423 € · jetzt 80.000 €");
  await panel.getByText("So rechnen wir ›").click();
  await expect(panel).toContainText("Vorsprung eures Ziels, auf heute gerechnet");
  await expect(panel).toContainText("687 €");
});

test("Krypto's sell plan without a lead uses filtered days, coin sums, and next tax-free date", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  await holdings(page);
  const noLeadPlan: SellPlan = {
    on: ON,
    goal: null,
    no_goal: "no_lead",
    plan_check: false,
    ready_eur: "0.00",
    coins: [
      {
        coin_id: BTC,
        symbol: "BTC",
        name: "Bitcoin",
        price_eur: "80000.00000000",
        paid_in_eur: "700.00",
        need_eur: null,
        ready_units: "0",
        ready_eur: "0.00",
        ready_lots: 0,
        lots: [
          {
            lot_id: "00000000-0000-4000-8000-000000000d01",
            account_id: EXCHANGE,
            account_ids: [EXCHANGE],
            lot_count: 1,
            acquired_on: "2025-04-05",
            tax_free: true,
            tax_free_from: "2026-04-06",
            unknown_origin: false,
            units: "0.0100000000",
            cost_eur: "300.00",
            value_eur: "800.00",
            need_eur: null,
            goal_price: null,
            state: "tax_free",
          },
          {
            lot_id: "00000000-0000-4000-8000-000000000d02",
            account_id: EXCHANGE,
            account_ids: [EXCHANGE],
            lot_count: 1,
            acquired_on: "2026-02-01",
            tax_free: false,
            tax_free_from: "2027-02-02",
            unknown_origin: false,
            units: "0.0050000000",
            cost_eur: "400.00",
            value_eur: "400.00",
            need_eur: null,
            goal_price: null,
            state: "not_tax_free",
          },
        ],
      },
    ],
    days: [
      {
        kind: "tax_free_today",
        day: null,
        tax_free_today: true,
        total_eur: "800.00",
        ready_eur: "0.00",
        coin_count: 1,
        items: [
          {
            coin_id: BTC,
            symbol: "BTC",
            name: "Bitcoin",
            price_eur: "80000.00000000",
            lot_id: "00000000-0000-4000-8000-000000000d01",
            account_id: EXCHANGE,
            account_ids: [EXCHANGE],
            lot_count: 1,
            acquired_on: "2025-04-05",
            tax_free: true,
            tax_free_from: "2026-04-06",
            unknown_origin: false,
            units: "0.0100000000",
            cost_eur: "300.00",
            value_eur: "800.00",
            need_eur: null,
            goal_price: null,
            state: "tax_free",
          },
        ],
      },
      {
        kind: "date",
        day: "2027-02-02",
        tax_free_today: false,
        total_eur: "400.00",
        ready_eur: "0.00",
        coin_count: 1,
        items: [
          {
            coin_id: BTC,
            symbol: "BTC",
            name: "Bitcoin",
            price_eur: "80000.00000000",
            lot_id: "00000000-0000-4000-8000-000000000d02",
            account_id: EXCHANGE,
            account_ids: [EXCHANGE],
            lot_count: 1,
            acquired_on: "2026-02-01",
            tax_free: false,
            tax_free_from: "2027-02-02",
            unknown_origin: false,
            units: "0.0050000000",
            cost_eur: "400.00",
            value_eur: "400.00",
            need_eur: null,
            goal_price: null,
            state: "not_tax_free",
          },
        ],
      },
    ],
  };
  await serve(page, "/api/holdings/crypto/sell-plan", () => noLeadPlan);
  await page.goto("/assets?tab=krypto");

  const card = page.getByRole("link", { name: "Verkaufsplan" });
  await card.click();
  const panel = page.getByRole("complementary", { name: "Verkaufsplan" });
  await expect(panel).toContainText("800 €");
  await expect(panel).toContainText("heute steuerfrei verkaufbar");
  await expect(panel).toContainText("Heute steuerfrei");
  await expect(panel).toContainText("Als Nächstes steuerfrei");
  await expect(panel).toContainText("Bitcoin · 0,005 BTC");
  await expect(panel).toContainText("02.02.2027");
  await panel.getByRole("radio", { name: "Nach Coin" }).click();
  await expect(panel).toContainText("0,01 BTC steuerfrei");
});

test("Planung's old links land where their part is now, Immobilie with its levers", async ({ page, signedIn }) => {
  void signedIn;
  await page.goto("/planning?section=immobilie&wertsteigerung=0.02&verkauf=2036");
  await expect(page).toHaveURL("/assets?tab=immobilie&wertsteigerung=0.02&verkauf=2036");
  await expect(page.getByRole("link", { name: "Immobilie", exact: true })).toHaveAttribute("aria-current", "page");

  await page.goto(`/planning?immobilie=${FLAT}`);
  await expect(page).toHaveURL(`/assets?tab=immobilie&immobilie=${FLAT}`);

  // Wave 3 (a) (D288): the rest of Planung lives on Haushalt's tabs and Anlagen › Übersicht.
  await page.goto("/planning?section=vermoegen");
  await expect(page).toHaveURL("/assets#annahme");
  await page.goto("/planning?section=reserve");
  await expect(page).toHaveURL("/household?tab=reserve");
  // Haushalt › Budget is Monat's budget panel since §7.14 (mockup 33a): its parts are the panel's.
  await page.goto("/planning?section=anlegen");
  await expect(page).toHaveURL("/household#d-monatsbudget-rest");
  await page.goto("/planning?section=budget");
  await expect(page).toHaveURL("/household#d-monatsbudget-offen");
  // Since §7.10 (a) (D299) the spending play is Haushalt › Durchspielen, and the rates sit on
  // Anlagen › Übersicht (`#rendite`), their own card since §7.16 (e).
  await page.goto("/planning?tab=haushalt#ausgaben-durchspielen");
  await expect(page).toHaveURL("/household?tab=durchspielen");
  await page.goto("/planning?section=vermoegen#annahme");
  await expect(page).toHaveURL("/assets#rendite");
});

test("„Für euer Ziel“ sits after the gain card, with no sideways scroll on a phone", async ({ page, signedIn }) => {
  void signedIn;
  await holdings(page);
  const tracking: GoalTracking = {
    shown: true,
    reason: null,
    route: "more_return",
    chosen_on: "2026-06-01",
    days: 178,
    rate: "0.061",
    planned_per_year: "6000.00",
    planned_by_now: "2926.03",
    paid_in: "3000.00",
    value_then: "20000.00",
    value_now: "23900.00",
    value_change: "900.00",
    implied_change: "620.00",
    yearly_return: null,
    no_rate: "short_history",
    word: "on_path",
    short: [],
    reserve_depots: 0,
  };
  await serve(page, "/api/household-goal/tracking", () => tracking);
  await page.setViewportSize({ width: 390, height: 844 });
  const backgrounds: string[] = [];
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto("/assets");
    const card = page.getByTestId("goal-tracking");
    await expect(card).toContainText("Auf dem Pfad");
    await expect(card).toContainText("3.000,00 € von 2.926,03 € eingezahlt");
    // After the gain card, in the same row of cards.
    const gain = page.getByRole("link", { name: "Immobilie öffnen" });
    const after = await gain.evaluate((node, other) => Boolean(node.compareDocumentPosition(other!) & Node.DOCUMENT_POSITION_FOLLOWING), await card.elementHandle());
    expect(after).toBe(true);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    backgrounds.push(await page.evaluate(() => getComputedStyle(document.body).backgroundColor));
    await card.evaluate((node) => node.scrollIntoView({ block: "center" }));
    await page.screenshot({ path: test.info().outputPath(`goal-track-held-${scheme}.png`) });
  }
  expect(backgrounds[0]).not.toEqual(backgrounds[1]);
});

test("following the adopted path, „Für euer Ziel“ draws the growth against the growth needed, on the card and in its panel", async ({ page, signedIn }) => {
  void signedIn;
  await holdings(page);
  // The path's tracking (§7.11 (i), D311, mockup 19j frame 8): `points` per closed month-end,
  // the growth so far and the growth needed in percent points; invented figures.
  const tracking: GoalTracking = {
    shown: true,
    reason: null,
    route: "path",
    chosen_on: "2026-08-03",
    rate: "0.068",
    word: "behind",
    short: ["value"],
    reserve_depots: 0,
    rows: [],
    points: [
      { month_end: "2026-08-31", needed: "0.5", actual: "0.9", behind: false },
      { month_end: "2026-09-30", needed: "1.1", actual: "0.7", behind: true },
      { month_end: "2026-10-31", needed: "1.6", actual: "1.2", behind: true },
    ],
  };
  await serve(page, "/api/household-goal/tracking", () => tracking);
  await page.setViewportSize({ width: 390, height: 844 });
  const backgrounds: string[] = [];
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto("/assets");
    const card = page.getByTestId("goal-tracking");
    await expect(card).toContainText("Dahinter");
    await expect(card).toContainText("Euer Plan");
    await expect(card.getByTestId("path-chart")).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    backgrounds.push(await page.evaluate(() => getComputedStyle(document.body).backgroundColor));
    await card.evaluate((node) => node.scrollIntoView({ block: "center" }));
    await page.screenshot({ path: test.info().outputPath(`goal-track-path-${scheme}.png`) });
  }
  expect(backgrounds[0]).not.toEqual(backgrounds[1]);
  await page.getByTestId("goal-tracking").click();
  const panel = page.getByTestId("goal-tracking-panel");
  await expect(panel.getByTestId("path-chart")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  await page.screenshot({ path: test.info().outputPath("goal-track-path-panel.png") });
});

test("the path on the day adopted: the card shows without a chart of one point; a failed read is a card", async ({ page, signedIn }) => {
  void signedIn;
  await holdings(page);
  // §7.13 (d) 3: on the day adopted no month-end has closed, so there is no row yet; the server's
  // first point is the day adopted at 0 %. §7.24 (b) 3 (D357, Luis's screenshot of 6 Dec 2026):
  // a chart of one point is no chart, so the card shows its line instead. Invented figures.
  const tracking: GoalTracking = {
    shown: true,
    reason: null,
    route: "path",
    chosen_on: "2026-11-28",
    rate: "0.068",
    word: "on_path",
    short: [],
    reserve_depots: 0,
    rows: [],
    points: [{ month_end: "2026-11-28", needed: "0.00", actual: "0.00", behind: false }],
  };
  let fail = false;
  await page.route(
    (url) => url.pathname === "/api/household-goal/tracking",
    (route: Route) =>
      route.request().method() !== "GET"
        ? route.fallback()
        : fail
          ? route.fulfill({ status: 500, json: { error: "internal" } })
          : route.fulfill({ json: tracking }),
  );
  await page.goto("/assets");
  const card = page.getByTestId("goal-tracking");
  await expect(card).toContainText("Auf dem Pfad");
  await expect(card.getByTestId("path-chart")).toHaveCount(0);
  await expect(card.getByTestId("goal-tracking-line")).toBeVisible();
  await expect(page.getByTestId("goal-tracking-failed")).toHaveCount(0);

  fail = true;
  await page.reload();
  const failed = page.getByTestId("goal-tracking-failed");
  await expect(failed).toContainText("Für euer Ziel");
  await expect(failed).toContainText("Nicht geladen");
  await expect(page.getByTestId("goal-tracking")).toHaveCount(0);
  fail = false;
  await failed.getByRole("button", { name: "Erneut laden" }).click();
  await expect(page.getByTestId("goal-tracking")).toContainText("Auf dem Pfad");
});

test("Krypto: after a finished run the refresh button stays beside its status; only a running read hides it", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  await holdings(page);
  let status: "succeeded" | "running" = "succeeded";
  await page.route(
    (url) => url.pathname === "/api/crypto/refresh",
    (route: Route) =>
      route.request().method() !== "GET"
        ? route.fallback()
        : route.fulfill({
            json: {
              job_id: 7,
              status,
              queued: false,
              finished_at: status === "succeeded" ? new Date().toISOString() : null,
              spot_read_at: new Date().toISOString(),
              prices_done: false,
            } satisfies components["schemas"]["CryptoRefreshState"],
          }),
  );
  await page.goto("/assets?tab=krypto");
  const total = page.getByRole("region", { name: "Krypto gesamt" });
  await expect(total.getByRole("status")).toContainText("Kurse aktualisiert um");
  await expect(total.getByRole("button", { name: "Jetzt aktualisieren" })).toBeVisible();

  status = "running";
  await page.reload();
  await expect(total.getByRole("status")).toBeVisible();
  await expect(total.getByRole("button", { name: "Jetzt aktualisieren" })).toBeHidden();
});

test("§7.24 D357: before the first month-end after adopting, „Für euer Ziel“ has no word and no chart, only when tracking starts", async ({ page, signedIn }) => {
  void signedIn;
  await holdings(page);
  // The day after adopting (invented figures): the server's reason `too_early` and the day the
  // comparison starts; one point only (the day adopted), so no chart.
  const tracking: GoalTracking = {
    shown: true,
    reason: "too_early",
    route: "path",
    chosen_on: "2026-12-05",
    tracked_from: "2027-01-01",
    rate: "0.068",
    word: null,
    short: [],
    reserve_depots: 0,
    rows: [],
    points: [{ month_end: "2026-12-05", needed: "0.0", actual: "0.0", behind: false }],
  };
  await serve(page, "/api/household-goal/tracking", () => tracking);
  await page.goto("/assets");
  const card = page.getByTestId("goal-tracking");
  await expect(card).toContainText("Noch zu früh");
  await expect(card).not.toContainText("Dahinter");
  await expect(card.getByTestId("path-chart")).toHaveCount(0);
  await expect(card.getByTestId("goal-tracking-line")).toContainText("Der Vergleich beginnt am");
});

test("§7.27 (b): the paid-in panel splits the long view at the plan change, with what each plan expected", async ({ page, signedIn }) => {
  void signedIn;
  // 33f frame 10c's figures (invented): 20 months of 300 € under the first plan, 22 of 350 € since.
  const months = [{ month: "2029-10", planned: "350.00", paid: "0.00", difference: "-350.00" }];
  const plan = {
    word: "behind",
    monthly: "1750.00",
    share: "20.0",
    since: "2028-01-01",
    first_month: "2028-01",
    months,
    planned: "350.00",
    paid: "0.00",
    under: "350.00",
    complete: false,
    missing: ["2029-10"],
    total_months: 42,
    total_planned: "13700.00",
    total_paid: "13050.00",
    started: "2026-05-01",
    parts: [
      { since: "2026-05-01", first_month: "2026-05", months: 20, monthly: "300.00", planned: "6000.00", paid: "5700.00" },
      { since: "2028-01-01", first_month: "2028-01", months: 22, monthly: "350.00", planned: "7700.00", paid: "7350.00" },
    ],
  } as AssetsPerformance["crypto_plan"];
  await holdings(page);
  await serve(page, "/api/assets/performance", () => ({ ...performance, crypto_plan: plan }));
  await page.goto("/assets?tab=krypto#d-rendite-paid");
  const panel = page.getByRole("complementary").or(page.getByRole("dialog"));
  await expect(panel).toContainText("Seit Planstart am 1. Mai 2026");
  await expect(panel).toContainText(/Bis Planänderung\s*20 × 300\s€\s*5\.700\s€ von 6\.000\s€/);
  await expect(panel).toContainText(/Seit 1\. Jan\. 2028\s*22 × 350\s€\s*7\.350\s€ von 7\.700\s€/);
  await expect(panel).toContainText(/Zusammen\s*13\.050\s€ von 13\.700\s€/);
  await expect(panel).toContainText("Nach einer Planänderung zählt die Karte nur die Monate seitdem.");
});
