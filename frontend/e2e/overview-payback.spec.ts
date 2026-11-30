// Übersicht's property panel (docs/phases/phase-10.md §7.6 (d)): „Zurück bisher“ is the money that
// has arrived, and the tax of the years without their Einkommensteuerbescheid stands beside it as
// the expected refund (or back-payment). Since §7.14 (mockup 33k) the property tile is gone from
// Übersicht: its panel stays at `#d-kachel-immobilie` for an old link, and the tile's own value and
// line („650,00 €“, „+ 700,00 € erwartete Steuererstattung · 13,5 % mit Erstattung“) have no
// screen any more; the same figures are asserted as the panel's rows. /api/properties/payback is
// answered by the browser-side mock below; the figures are invented sample data.
import type { Page } from "@playwright/test";

import type { components } from "../src/api/types";
import { expect, test } from "./support";

type PropertiesPayback = components["schemas"]["PropertiesPayback"];
type PaybackYear = components["schemas"]["PaybackYear"];

const PROPERTY_ID = "00000000-0000-4000-8000-0000000000d1";

/** 2025 with its Bescheid: 150.00 before tax + 500.00 refund, arrived. 2026 so far: 0.00 before
 * tax and the expected tax (700.00 refund, or 200.00 back-payment). */
function payback(expected: string): PropertiesPayback {
  const later = Number(expected);
  const cashBack = (650 + later).toFixed(2);
  const percent = ((650 + later) / 100).toFixed(1);
  const years: PaybackYear[] = [
    { year: 2025, kind: "actual", net_cash: "650.00", cumulative: "650.00", cash_before_tax: "150.00", tax_refund: "500.00", tax_assessed: true },
    { year: 2026, kind: "actual_partial", net_cash: expected, cumulative: cashBack, cash_before_tax: "0.00", tax_refund: expected, tax_assessed: false },
  ];
  return {
    properties: [
      {
        property_id: PROPERTY_ID,
        label: "Wohnung A",
        paid_in: "10000.00",
        cash_back: cashBack,
        arrived: "650.00",
        expected_tax_refund: expected,
        percent,
        years,
        break_even_year: null,
        sale_year: 2040,
        tax_estimated_years: [2026],
        income_missing_years: [],
        sale_today: {
          value: "300000.00",
          selling_costs_rate: "0.0357",
          selling_costs: "10710.00",
          taxable: false,
          sale_tax: "0.00",
          tax_not_computed: false,
          loan_balance: "250000.00",
          net_proceeds: "39290.00",
          profit: (39290 + 650 + later - 10000).toFixed(2),
        },
      },
    ],
    paid_in: "10000.00",
    cash_back: cashBack,
    arrived: "650.00",
    expected_tax_refund: expected,
    percent,
    profit_today: (39290 + 650 + later - 10000).toFixed(2),
    break_even_year: null,
    sale_year: 2040,
    tax_estimated_years: [2026],
    income_missing_years: [],
  };
}

async function mockPayback(page: Page, body: PropertiesPayback): Promise<void> {
  await page.route("**/api/properties/payback", (route) =>
    route.request().method() === "GET" ? route.fulfill({ json: body }) : route.fallback(),
  );
}

function propertyPanel(page: Page) {
  const panel = page.getByRole("dialog", { name: "Immobilie" }).or(page.getByRole("complementary", { name: "Immobilie" }));
  const row = (label: string) => panel.locator(".tile-panel-rows > div").filter({ has: page.getByText(label, { exact: true }) }).first();
  return { panel, row };
}

test("the property panel: the money arrived, and the expected refund", async ({ page, signedIn }) => {
  void signedIn;
  await mockPayback(page, payback("700.00"));
  await page.goto("/#d-kachel-immobilie");
  const { panel, row } = propertyPanel(page);
  await expect(row("Zurück bisher").locator("dd")).toHaveText("650,00 €");
  await expect(row("+ erwartete Steuererstattung").locator("dd")).toHaveText("700,00 €");
  await expect(row("= mit erwarteter Erstattung").locator("dd")).toHaveText("1.350,00 €");
  await expect(row("2025").locator("dd")).toHaveText("150,00 € vor Steuern · Steuer +500,00 €");
  await expect(row("2026 (bis heute)").locator("dd")).toHaveText("0,00 € vor Steuern · Steuer +700,00 € erwartet");
  await expect(row("+ Zurück bisher, mit erwarteter Steuer").locator("dd")).toHaveText("1.350,00 €");
  await expect(panel).toContainText("Der Prozentsatz und „Eigenkapital zurück“ rechnen die erwartete Steuer mit.");
});

test("the property panel: an expected back-payment is named as one", async ({ page, signedIn }) => {
  void signedIn;
  await mockPayback(page, payback("-200.00"));
  await page.goto("/#d-kachel-immobilie");
  const { row } = propertyPanel(page);
  await expect(row("Zurück bisher").locator("dd")).toHaveText("650,00 €");
  await expect(row("− erwartete Nachzahlung").locator("dd")).toHaveText("200,00 €");
  await expect(row("= mit erwarteter Nachzahlung").locator("dd")).toHaveText("450,00 €");
});

test("the property panel: nothing expected shows the money arrived alone", async ({ page, signedIn }) => {
  void signedIn;
  await mockPayback(page, payback("0.00"));
  await page.goto("/#d-kachel-immobilie");
  const { panel, row } = propertyPanel(page);
  await expect(row("Zurück bisher").locator("dd")).toHaveText("650,00 €");
  await expect(panel.getByText("+ erwartete Steuererstattung", { exact: true })).toHaveCount(0);
});
