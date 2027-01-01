// The Steuer-Checkliste section („Unterlagen“ until phase 10 §7.6; docs/phases/phase-1.md,
// spec amendment 3): a property with only its
// Kaufvertrag linked shows that row as present, with a link to the document, and the
// Grundsteuerbescheid as missing, with a link to where it is fixed.
import path from "node:path";

import { berlinToday, berlinYear } from "./berlin";
import { apiCall, expect, test } from "./support";

const SAMPLE = path.resolve(import.meta.dirname, "..", "..", "backend", "tests", "fixtures", "phase2", "bank_samples", "camt052.zip");

test("the Unterlagen tab shows a present and a missing item", async ({ page, signedIn }) => {
  void signedIn;
  const origin = new URL(page.url()).origin;
  // Setup through the API: a flat bought on 1 May 2024 and its Kaufvertrag, typed and linked.
  const property = await apiCall<{ id: string }>(page, "POST", "/api/properties", {
    label: "Wohnung Unterlagen",
    kind: "etw",
    address: { street: "Teststraße", house_number: "3", postal_code: "10115", city: "Berlin", country_code: "DE" },
    build_year: 1994,
    notarized_on: "2024-03-15",
    purchase_date: "2024-05-01",
    purchase_price: "289000.00",
  });
  const upload = await page.request.post("/api/documents", {
    multipart: { file: { name: "Kaufvertrag.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4\n% Kaufvertrag\n%%EOF\n") } },
    headers: { Origin: origin },
  });
  expect(upload.status()).toBe(201);
  const document = (await upload.json()) as { id: string };
  const typed = await page.request.fetch(`/api/documents/${document.id}/typing`, {
    method: "PUT",
    data: { typing: { type: "contract", subtype: "purchase_contract", document_date: "2024-03-15" } },
    headers: { Origin: origin },
  });
  expect(typed.status()).toBe(200);
  await apiCall(page, "POST", `/api/documents/${document.id}/links`, { target_type: "property", target_id: property.id });

  // The old property page opens the flat's panel on Immobilien (§7.38, D524); its row
  // „Steuer-Checkliste“ opens the checklist as a panel on top of it.
  await page.goto(`/properties/${property.id}`);
  await expect(page).toHaveURL(`/properties#d-property-${property.id}`);
  await page.getByRole("complementary", { name: "Wohnung Unterlagen" }).getByRole("link", { name: /^Steuer-Checkliste/ }).click();
  await expect(page).toHaveURL(`/properties#d-area-${property.id}.checkliste`);
  await expect(page.getByRole("heading", { name: "Unterlagen für die Steuererklärung" })).toBeVisible();

  const contract = page.getByRole("listitem").filter({ hasText: "Grundlage für AfA und Spekulationsfrist" });
  await expect(contract).toContainText("Kaufvertrag: vorhanden");
  await expect(contract.getByRole("link", { name: "Kaufvertrag · 15.03.2024" })).toHaveAttribute("href", `#d-dokument-${document.id}`);

  const grundsteuer = page.getByRole("listitem").filter({ hasText: "Grundsteuerbescheid" });
  const yearSelect = page.getByLabel("Steuerjahr");
  const selectedYear = await yearSelect.inputValue();
  // On Jan 1-15 of the active year (once that year's rule set exists), Grundsteuerbescheid is
  // due on Jan 15 so it is "noch nicht fällig"; checking the previous year verifies "fehlt".
  if (Number(selectedYear) === berlinYear() && berlinToday().slice(5) <= "01-15") {
    await expect(grundsteuer).toContainText("Grundsteuerbescheid: noch nicht fällig");
    await yearSelect.selectOption(String(berlinYear() - 1));
  }
  await expect(grundsteuer).toContainText("Grundsteuerbescheid: fehlt");
  await expect(grundsteuer.getByRole("link", { name: "Unter Dokumente verknüpfen" })).toHaveAttribute(
    "href",
    `/properties#d-area-${property.id}.dokumente`,
  );

  // The purchase year is offered too, and the Kaufvertrag counts there as well.
  await yearSelect.selectOption("2024");
  await expect(page.getByRole("heading", { name: "Unterlagen für die Steuererklärung" })).toBeVisible();
  await expect(contract).toContainText("Kaufvertrag: vorhanden");
  await expect(page.getByText("Planungshilfe, keine Steuerberatung.")).toBeVisible();
});

// Review of §7.38: an action inside the checklist panel (the deposit linked to its bank line,
// D142) reloads the page's answer too, so the panel head's count drops without a page load.
test("the checklist panel's count drops after the deposit is linked in place", async ({ page, signedIn }) => {
  void signedIn;
  const property = await apiCall<{ id: string }>(page, "POST", "/api/properties", {
    label: "Wohnung Kaution",
    kind: "etw",
    address: { street: "Teststraße", house_number: "4", postal_code: "10115", city: "Berlin", country_code: "DE" },
    build_year: 1994,
    notarized_on: "2024-03-15",
    purchase_date: "2024-05-01",
    purchase_price: "289000.00",
  });
  const unit = await apiCall<{ id: string }>(page, "POST", "/api/units", {
    property_id: property.id,
    label: "Zimmer 1",
    floor_area_m2: "18.00",
    rooms: null,
    mea: null,
  });
  const tenant = await apiCall<{ id: string }>(page, "POST", "/api/tenants", { full_name: "Mieterin Kaution", email: null, phone: null, iban: null });
  await apiCall(page, "POST", "/api/tenancies", {
    unit_id: unit.id,
    parties: [{ tenant_id: tenant.id, role: "primary" }],
    signed_on: null,
    start_date: "2024-07-01",
    end_date: null,
    fixed_term_until: null,
    rent_model: "fixed",
    deposit_amount: "740.18",
    deposit_form: "cash_account",
    deposit_bank: null,
    deposit_iban: null,
    initial_rent: { cold_rent: "400.00", operating_costs_prepayment: "80.00", effective_from: null, document_id: null },
  });
  const account = await apiCall<{ id: string }>(page, "POST", "/api/accounts", {
    label: "Mietkonto",
    bank: "Sparkasse",
    iban: "DE50100000000000000001",
    opening_balance: "0.00",
    opening_balance_on: "2026-03-31",
  });
  await page.goto(`/accounts/${account.id}`);
  await page.getByLabel("Kontoauszug hochladen").setInputFiles(SAMPLE);
  await expect(page.getByRole("status").filter({ hasText: "Importiert: camt052.zip" })).toContainText("abgestimmt");
  const lines = await apiCall<{ id: string; amount: string }[]>(page, "GET", `/api/accounts/${account.id}/transactions`);
  const line = lines.find((l) => l.amount === "740.18");
  expect(line, "the sample's Partei D credit").toBeDefined();
  const put = await page.request.fetch(`/api/transactions/${line?.id ?? ""}/allocations`, {
    method: "PUT",
    data: {
      allocation_set: {
        transaction_id: line?.id ?? "",
        allocations: [{ amount: "740.18", category: "deposit_in", property_id: property.id, recurring: false }],
        method: "user",
        confidence: "1",
      },
      learn_rule: false,
      same_amount_only: false,
    },
    headers: { Origin: new URL(page.url()).origin },
  });
  expect(put.status()).toBe(200);

  await page.goto(`/properties#d-area-${property.id}.checkliste`);
  const head = page.locator(".k-panel-head").first();
  await expect(head).toContainText("fehlt");
  const before = Number((await head.locator(".k-panel-main").innerText()).match(/\d+/)?.[0] ?? "0");
  expect(before).toBeGreaterThan(0);
  const deposit = page.getByRole("listitem").filter({ hasText: "Kautionsnachweis" });
  await deposit.getByRole("button", { name: "Kaution aus Bankumsatz zuordnen" }).click();
  await page.getByRole("dialog", { name: "Kaution zuordnen" }).getByRole("button", { name: "Übernehmen" }).click();
  // No page.reload(): the head reads the page's answer again.
  await expect(head).toContainText(before - 1 === 0 ? "Alles da" : `${before - 1} fehlt`);
  await expect(deposit).toContainText("Nachgewiesen durch die Zahlung auf dem Konto");
});
