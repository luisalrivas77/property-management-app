// The property, loan, unit, tenancy and tenant pages as drawn in mockup 25 (phase 10 step 4b):
// a wide table's row keeps its label and amount and opens the rest in the detail panel, an edit
// form slides in from the right and sends the same body as before, and the pages read in English.
// Invented owners and tenants only (the repo is public).
import type { Page } from "@playwright/test";

import { apiCall, expect, test } from "./support";

async function propertyWithLoan(page: Page) {
  const property = await apiCall<{ id: string }>(page, "POST", "/api/properties", {
    label: "Wohnung Seitenansicht",
    kind: "etw",
    address: { street: "Teststraße", house_number: "7", postal_code: "10115", city: "Berlin", country_code: "DE" },
    build_year: 1994,
    notarized_on: "2026-03-15",
    purchase_date: "2026-05-01",
    purchase_price: "300000.00",
  });
  const loan = await apiCall<{ id: string }>(page, "POST", "/api/loans", {
    property_id: property.id,
    lender: "Sparkasse Musterstadt",
    principal: "240000.00",
    nominal_rate: "0.0365",
    monthly_payment: "1130.00",
    disbursed_on: "2026-06-15",
    first_payment_on: "2026-07-30",
    fixed_until: "2034-04-30",
  });
  return { property, loan };
}

test("a loan's instalment opens its interest and repayment in the panel, on a phone with no sideways scroll", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  const { loan } = await propertyWithLoan(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/loans/${loan.id}`);
  await expect(page.getByRole("heading", { level: 1, name: "Darlehen · Sparkasse Musterstadt" })).toBeVisible();

  // Phase 10 §7.38 (D534): every instalment sits behind „Alle Raten ▾“ under the periods.
  await page.getByText("Alle Raten ▾").click();
  const rates = page.getByRole("list", { name: "Tilgungsplan", exact: true });
  const first = rates.getByRole("link").first();
  // The row keeps the due date and the payment only.
  await expect(first).toContainText("30.07.2026");
  await expect(first).toContainText("1.130,00 €");
  await expect(first).not.toContainText("Zinsen");
  await first.click();

  const panel = page.getByRole("dialog", { name: /^Tilgungsplan · Rate 1 von \d+$/ });
  await expect(panel).toBeVisible();
  // Frame 15 (§7.44 (c)): „Aufteilung“ as a sum, „Restschuld“ before and after.
  for (const label of ["Aufteilung", "Zinsen", "Restschuld", "vorher", "nachher", "Zinssatz · Zinstage"]) {
    await expect(panel.getByText(label, { exact: true })).toBeVisible();
  }
  await expect(panel.getByRole("rowheader", { name: /Tilgung$/ })).toBeVisible();
  await expect(panel.getByText("240.000,00 €", { exact: true })).toBeVisible(); // the balance before the first instalment
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);

  await panel.getByRole("button", { name: "Schließen" }).click();
  await expect(panel).toHaveCount(0);
});

test("„Bearbeiten“ slides the loan form in and saves the same PATCH body as the edit page did", async ({ page, signedIn }) => {
  void signedIn;
  const { loan } = await propertyWithLoan(page);
  await page.goto(`/loans/${loan.id}`);
  await page.getByRole("button", { name: "Bearbeiten", exact: true }).click();
  const sheet = page.getByRole("dialog", { name: "Darlehen bearbeiten" });
  await expect(sheet).toBeVisible();
  await sheet.getByLabel("Nominalzins (% p. a.)").fill("3,65");
  await sheet.getByLabel("Rate (€ / Monat)").fill("1.200");

  // The body is read where the request is intercepted: on the request event Chromium had no
  // postData for this PATCH (openapi-fetch sends a Request object), so waitForRequest matched it
  // with a null body.
  const bodies: string[] = [];
  await page.route(`**/api/loans/${loan.id}`, async (route) => {
    if (route.request().method() === "PATCH") bodies.push(route.request().postDataBuffer()?.toString("utf8") ?? "");
    await route.continue();
  });
  await sheet.getByRole("button", { name: "Speichern" }).click();
  await expect(sheet).toHaveCount(0);
  // LoanForm's edit body, in its own key order, unchanged by phase 10.
  expect(bodies).toEqual([
    JSON.stringify({
      lender: "Sparkasse Musterstadt",
      contract_number: null,
      first_payment_on: "2026-07-30",
      fixed_until: "2034-04-30",
      interest_only_before_first_payment: false,
      nominal_rate: "0.0365",
      monthly_payment: "1200.00",
      follow_up_rate: null,
    }),
  ]);
  // The page reloads the loan: the new instalment shows without leaving it.
  await expect(page).toHaveURL(new RegExp(`/loans/${loan.id}$`));
  const terms = page.getByRole("list", { name: "Konditionen" });
  await expect(terms.locator(".k-row").filter({ hasText: "Rate im Monat" })).toContainText("1.200,00 €");
});

test("the tenant page reads in English: contact facts, the tenancy as a row and its panel, the edit sheet", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  const { property } = await propertyWithLoan(page);
  const unit = await apiCall<{ id: string }>(page, "POST", "/api/units", { property_id: property.id, label: "Zimmer 2", floor_area_m2: "14.00" });
  const tenant = await apiCall<{ id: string }>(page, "POST", "/api/tenants", { full_name: "Mieterin B", email: "b@example.org" });
  const tenancy = await apiCall<{ id: string }>(page, "POST", "/api/tenancies", {
    unit_id: unit.id,
    parties: [{ tenant_id: tenant.id, role: "primary" }],
    start_date: "2026-05-01",
    rent_model: "fixed",
    operating_costs_terms: "flat_rate",
  });

  await page.goto("/settings#d-setting-language");
  await page.getByRole("radio", { name: "English" }).check();
  await expect(page.locator("html")).toHaveAttribute("lang", "en");

  await page.goto(`/tenants/${tenant.id}`);
  await expect(page.getByRole("heading", { level: 1, name: "Mieterin B" })).toBeVisible();
  await expect(page.getByText("Email", { exact: true })).toBeVisible();
  await expect(page.getByText("b@example.org")).toBeVisible();
  // Frame 32 (§7.38): the cards Contact, Tenancies, Documents and Erase data.
  await expect(page.getByRole("region", { name: "Contact" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Tenancies" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Erase data" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Contact" })).toContainText("not entered yet"); // no IBAN

  const row = page.getByRole("list", { name: "Tenancies" }).getByRole("link").filter({ hasText: "Zimmer 2" });
  await expect(row).toContainText("Wohnung Seitenansicht");
  await expect(row).toContainText(" · moved in ");
  await row.click();
  const panel = page.getByRole("complementary", { name: "Zimmer 2" });
  await expect(panel.getByText("Move-in", { exact: true })).toBeVisible();
  await expect(panel.getByRole("link", { name: "Wohnung Seitenansicht" })).toHaveAttribute("href", `/properties#d-property-${property.id}`);
  await expect(panel.locator(`a[href="/tenancies/${tenancy.id}"]`)).toBeVisible();

  await page.getByRole("button", { name: "Edit", exact: true }).click();
  const sheet = page.getByRole("dialog", { name: "Edit tenant" });
  await expect(sheet.getByLabel("Email (optional)")).toHaveValue("b@example.org");
  await expect(sheet.getByRole("button", { name: "Save" })).toBeVisible();
});

// Mockup 25's four figures, each served by the server (GET /properties/{id}/purchase-summary,
// GET /loans/{id}/summary): the Nebenkosten's Summe, the AfA line of the selected split (or a
// to-do naming the buttons, never 0 €), Restschuld heute and the anfängliche Tilgung.
test("the property pages show the Summe, the AfA line, Restschuld heute and the anfängliche Tilgung", async ({ page, signedIn }) => {
  void signedIn;
  const { property, loan } = await propertyWithLoan(page);
  await apiCall(page, "POST", "/api/acquisition-costs", { property_id: property.id, kind: "real_estate_transfer_tax", amount: "17500.00" });
  await apiCall(page, "POST", "/api/acquisition-costs", { property_id: property.id, kind: "notary", amount: "3500.00" });

  // An old ?tab= key (a bookmark, a stored link; D266) opens the area's panel on Immobilien
  // (phase 10 §7.38, D524): Kauf & Nebenkosten, with the Nebenkosten's Summe on its card.
  await page.goto(`/properties/${property.id}?tab=nebenkosten`);
  await expect(page).toHaveURL(`/properties#d-area-${property.id}.kauf`);
  const kauf = page.getByRole("complementary", { name: "Kauf & Nebenkosten" });
  await expect(kauf.getByRole("region", { name: "Nebenkosten" })).toContainText("21.000,00 €");
  await expect(kauf.locator(".k-maincard")).toContainText("plus 21.000,00 € Nebenkosten");
  await expect(kauf.getByRole("region", { name: "Kaufpreisaufteilung" })).toBeVisible();

  // No split yet: a to-do with the buttons' own names, no amount. The split sits beside the
  // Nebenkosten in the same panel, so the old link lands on the same panel.
  await page.goto(`/properties/${property.id}?tab=kauf#card-aufteilung`);
  await expect(page).toHaveURL(`/properties#d-area-${property.id}.kauf`);
  await expect(page.getByText(/^Noch keine AfA-Basis\..*„Aufteilung hinzufügen“.*„als AfA-Basis wählen“/)).toBeVisible();
  await expect(page.locator(".page-figs")).toHaveCount(0);

  // A recorded split becomes the basis (D133): (300.000 + 21.000) × 75 % = 240.750 €, 2 % from the handover.
  await apiCall(page, "POST", "/api/price-splits", { property_id: property.id, source: "purchase_contract", building_share: "0.75" });
  await page.reload();
  const figures = page.locator(".page-figs");
  await expect(figures).toContainText("AfA-Basis");
  await expect(figures).toContainText("240.750,00 €");
  await expect(figures).toContainText("2 % ab Mai 2026");

  // The old Darlehen section goes to the loan's own page when the flat has one loan (D524):
  // Restschuld heute and the anfängliche Tilgung.
  await page.goto(`/properties/${property.id}?tab=darlehen`);
  await expect(page).toHaveURL(`/loans/${loan.id}`);
  // Phase 10 §7.38 (D534): Restschuld heute is the main card's number, the anfängliche Tilgung its chip.
  const main = page.locator(".k-maincard");
  await expect(main.locator(".k-xl")).toHaveText(/^[\d.]+,\d\d €$/);
  await expect(main).toContainText("Restschuld heute");
  // 1.130 € × 12 ÷ 240.000 € − 3,65 % = 2 %
  await expect(main).toContainText("2 % Tilgung");

  // A loan not yet paid out has no Restschuld.
  const payout = new Date(Date.now() + 60 * 86_400_000);
  const firstPayment = new Date(Date.now() + 100 * 86_400_000);
  const later = await apiCall<{ id: string }>(page, "POST", "/api/loans", {
    property_id: property.id,
    lender: "Bank Später",
    principal: "50000.00",
    nominal_rate: "0.03",
    monthly_payment: "300.00",
    disbursed_on: payout.toISOString().slice(0, 10),
    first_payment_on: firstPayment.toISOString().slice(0, 10),
  });
  await page.goto(`/loans/${later.id}`);
  await expect(page.locator(".k-maincard .k-xl")).toHaveText("noch nicht ausgezahlt");
});

// Review of §7.38: an unlink in the Dokumente panel's table reloads the page's answer, so the
// head's count and the rows above change without a page load.
test("unlinking a document in the Dokumente panel updates its count and rows in place", async ({ page, signedIn }) => {
  void signedIn;
  const origin = new URL(page.url()).origin;
  const { property } = await propertyWithLoan(page);
  for (const name of ["Notarrechnung", "Grundbuchauszug"]) {
    const upload = await page.request.post("/api/documents", {
      multipart: { file: { name: `${name}.pdf`, mimeType: "application/pdf", buffer: Buffer.from(`%PDF-1.4\n% ${name}\n%%EOF\n`) } },
      headers: { Origin: origin },
    });
    expect(upload.status()).toBe(201);
    const document = (await upload.json()) as { id: string };
    await apiCall(page, "POST", `/api/documents/${document.id}/links`, { target_type: "property", target_id: property.id });
  }
  await page.goto(`/properties#d-area-${property.id}.dokumente`);
  const panel = page.getByRole("complementary", { name: "Dokumente" });
  const head = panel.locator(".k-panel-head .k-panel-main");
  const rows = panel.getByRole("list", { name: "Dokumente" }).getByRole("link");
  await expect(head).toHaveText("2");
  await expect(rows).toHaveCount(2);
  await panel.getByText("Verknüpfen und lösen ▾").click();
  page.once("dialog", (dialog) => void dialog.accept());
  await panel.getByRole("button", { name: "Verknüpfung entfernen" }).first().click();
  // No page.reload(): the head and the rows read the documents again.
  await expect(head).toHaveText("1");
  await expect(rows).toHaveCount(1);
});
