// Immobilien's flat panel and the tenant's IBAN list (phase 10 §7.41 (b), (c); mockup 35d frames 2,
// 2c, 19). Invented names, IBANs and figures only.
//
// - „Bearbeiten“ saves the changed facts as one PATCH and a changed date as its correction: the
//   panel shows the new name and the date with „korrigiert, ursprünglich …“.
// - The tenant form lists every IBAN in force with its own „Entfernen“ and adds another; removing
//   one keeps the form open.
import { apiCall, expect, test } from "./support";

const address = { street: "Musterstraße", house_number: "12", postal_code: "12345", city: "Musterstadt", country_code: "DE" };

test("Bearbeiten saves the facts and corrects a date on the record", async ({ page, signedIn }) => {
  void signedIn;
  const property = await apiCall<{ id: string }>(page, "POST", "/api/properties", {
    label: "Wohnung Edit",
    kind: "etw",
    address,
    build_year: 1994,
    notarized_on: "2024-03-15",
    purchase_date: "2024-05-01",
    purchase_price: "289000.00",
  });
  await page.goto(`/properties#d-property-${property.id}`);
  const flat = page.getByRole("complementary", { name: "Wohnung Edit" });
  await expect(flat).toContainText("Überschuss im Monat");
  await flat.getByRole("link", { name: "Bearbeiten" }).click();

  const edit = page.getByRole("complementary", { name: "Bearbeiten" });
  await edit.getByLabel("Name", { exact: true }).fill("Wohnung Neu");
  await edit.getByLabel("Wohnfläche (m²)").fill("64");
  await edit.getByLabel("Übergang (Besitz, Nutzen, Lasten)").fill("2024-05-15");
  await edit.getByRole("button", { name: "Speichern" }).click();

  const saved = page.getByRole("complementary", { name: "Wohnung Neu" });
  await expect(saved).toContainText("64,00 m²");
  await expect(saved).toContainText("15.05.2024");
  await expect(saved).toContainText("korrigiert, ursprünglich 01.05.2024");
});

test("the tenant form lists the IBANs, adds one and removes one", async ({ page, signedIn }) => {
  void signedIn;
  const tenant = await apiCall<{ id: string }>(page, "POST", "/api/tenants", {
    full_name: "Mieterin Beispiel",
    iban: "DE89 3704 0044 0532 0130 00",
  });
  await page.goto(`/tenants/${tenant.id}`);
  await page.getByRole("button", { name: "Bearbeiten" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("list", { name: "IBANs" }).getByRole("listitem")).toHaveCount(1);
  await dialog.getByLabel("Weitere IBAN hinzufügen (optional)").fill("AT61 1904 3002 3457 3201");
  await dialog.getByRole("button", { name: "Speichern" }).click();
  await expect(dialog).toBeHidden();

  await page.getByRole("button", { name: "Bearbeiten" }).click();
  const again = page.getByRole("dialog");
  const rows = again.getByRole("list", { name: "IBANs" }).getByRole("listitem");
  await expect(rows).toHaveCount(2);
  await again.getByRole("button", { name: "IBAN DE89 **** 3000 entfernen" }).click();
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toContainText("AT61 **** 3201");
  await expect(again).toBeVisible(); // removing one keeps the form open
});

// §7.45 1: a tenant who has an IBAN is still asked about a rent paid from a second account
// (before, the card was asked only while the tenant had none); „Übernehmen“ adds it.
test("a rent from a tenant's second account is offered and taken as a second IBAN", async ({ page, signedIn }) => {
  void signedIn;
  const property = await apiCall<{ id: string }>(page, "POST", "/api/properties", {
    label: "Wohnung Zweitkonto",
    kind: "etw",
    address,
    build_year: 1994,
    notarized_on: "2024-03-15",
    purchase_date: "2024-05-01",
    purchase_price: "289000.00",
  });
  const unit = await apiCall<{ id: string }>(page, "POST", "/api/units", {
    property_id: property.id,
    label: "Wohnung",
    floor_area_m2: "60.00",
    rooms: null,
    mea: null,
  });
  const tenant = await apiCall<{ id: string }>(page, "POST", "/api/tenants", {
    full_name: "Mieterin Zweitkonto",
    iban: "DE89 3704 0044 0532 0130 00",
  });
  const tenancy = await apiCall<{ id: string }>(page, "POST", "/api/tenancies", {
    unit_id: unit.id,
    parties: [{ tenant_id: tenant.id, role: "primary" }],
    signed_on: null,
    start_date: "2026-01-01",
    end_date: null,
    fixed_term_until: null,
    rent_model: "fixed",
    deposit_amount: "200.00",
    deposit_form: "cash_account",
    deposit_bank: null,
    deposit_iban: null,
    initial_rent: { cold_rent: "500.00", operating_costs_prepayment: "0.00", effective_from: null, document_id: null },
  });
  const account = await apiCall<{ id: string }>(page, "POST", "/api/accounts", {
    label: "Mietkonto Zweitkonto",
    bank: "Sparkasse",
    iban: "DE50100000000000000001",
    opening_balance: "0.00",
    opening_balance_on: "2026-03-31",
  });
  // One rent credit from the tenant's other account (a test IBAN).
  const csv = [
    '"Auftragskonto";"Buchungstag";"Valutadatum";"Buchungstext";"Verwendungszweck";"Glaeubiger ID";"Mandatsreferenz";"Kundenreferenz (End-to-End)";"Sammlerreferenz";"Lastschrift Ursprungsbetrag";"Auslagenersatz Ruecklastschrift";"Beguenstigter/Zahlungspflichtiger";"Kontonummer/IBAN";"BIC (SWIFT-Code)";"Betrag";"Waehrung";"Info"',
    '"DE50100000000000000001";"02.11.26";"02.11.26";"GUTSCHRIFT UEBERWEISUNG";"Miete November";"";"";"";"";"";"";"Mieterin Zweitkonto";"DE91100000000000001009";"TSTHDEFFXXX";"500,00";"EUR";"Umsatz gebucht"',
  ].join("\n");
  await page.goto(`/accounts/${account.id}`);
  const uploaded = page.waitForResponse((r) => r.url().endsWith(`/api/accounts/${account.id}/imports`) && r.request().method() === "POST");
  await page.getByLabel("Kontoauszug hochladen").setInputFiles({ name: "Miete.csv", mimeType: "text/csv", buffer: Buffer.from(csv, "latin1") });
  expect((await uploaded).status()).toBe(201);
  // A CSV states no balance: the closing balance is typed, so the import reconciles.
  const row = page.locator(".k-row").filter({ hasText: "Miete.csv" });
  await row.click();
  const statement = page.getByRole("complementary", { name: "Kontoauszug" });
  await statement.getByLabel("Endsaldo laut Online-Banking (€)").fill("500,00");
  await statement.getByRole("button", { name: "Abstimmen" }).click();
  await expect(row.getByText("abgestimmt", { exact: true })).toBeVisible();
  const lines = await apiCall<{ id: string; amount: string }[]>(page, "GET", `/api/accounts/${account.id}/transactions`);
  const line = lines.find((l) => l.amount === "500.00");
  expect(line, "the rent credit").toBeDefined();
  const transactionId = line?.id ?? "";
  const put = await page.request.fetch(`/api/transactions/${transactionId}/allocations`, {
    method: "PUT",
    data: {
      allocation_set: {
        transaction_id: transactionId,
        allocations: [{ amount: "500.00", category: "rent_cold", property_id: property.id, unit_id: unit.id, tenancy_id: tenancy.id, recurring: false }],
        method: "user",
        confidence: "1",
      },
      learn_rule: false,
      same_amount_only: false,
    },
    headers: { Origin: new URL(page.url()).origin },
  });
  expect(put.status(), await put.text()).toBe(200);

  await page.goto(`/tenants/${tenant.id}`);
  const card = page.getByRole("region", { name: /^IBAN aus der Mietzahlung/ }).or(page.locator("section.k-card", { hasText: "IBAN aus der Mietzahlung" }));
  await expect(card).toContainText("DE91 **** 1009");
  await card.getByRole("button", { name: "Übernehmen" }).click();
  await expect(card).toHaveCount(0);
  await page.getByRole("button", { name: "Bearbeiten" }).click();
  const ibans = page.getByRole("dialog").getByRole("list", { name: "IBANs" }).getByRole("listitem");
  await expect(ibans).toHaveCount(2);
  await expect(page.getByRole("dialog")).toContainText("DE91 **** 1009");
  await expect(page.getByRole("dialog")).toContainText("DE89 **** 3000");
});
