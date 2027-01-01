// Was noch fehlt (docs/phases/phase-3.md D136): every gap is a plain to-do with an action. Since
// phase 10 D290 Steuern is one guided path: a flat without a Kaufpreisaufteilung shows the gap
// in its Immobilie step with what to do and the upload, the missing Grundsteuerbescheid under
// Belege › Fehlt noch, and the Anlage V view names the gap and opens it as a point on Prüfen
// und abgeben; Übersicht lists it with the property's name. With one Kaufvertrag split recorded
// but not selected (a state that exists only from before phase 2 D133, so it is mocked here)
// the button selects it through the existing command; a real split, recorded through the API,
// closes the to-do. Synthetic data only.
import path from "node:path";

import type { Locator, Page } from "@playwright/test";

import { openTodo, overviewTodos } from "./overviewTodos";
import { apiCall, expect, test } from "./support";

const YEAR = 2026;
const address = { street: "Teststraße", house_number: "9", postal_code: "10115", city: "Berlin", country_code: "DE" };
const GAP = "Gebäudeanteil am Kaufpreis fehlt";

/** The point panel of Prüfen und abgeben: beside the list on the computer, a sheet on the phone. */
/** A card's rows past five fold under „Alle N ▾“ (phase 10 §7.39): open it before looking for one. */
async function unfold(card: Locator): Promise<void> {
  await expect(card).toBeVisible();
  const more = card.locator(".k-fold-o");
  if ((await more.count()) > 0 && (await more.first().isVisible())) await more.first().click();
}

function pointPanel(page: Page, name: string | RegExp) {
  return page.getByRole("complementary", { name }).or(page.getByRole("dialog", { name }));
}

test("a missing price split is a to-do with its button, and recording one closes it", async ({ page, signedIn }) => {
  void signedIn;
  const property = await apiCall<{ id: string }>(page, "POST", "/api/properties", {
    label: "Wohnung To-do",
    kind: "etw",
    address,
    build_year: 1994,
    notarized_on: "2024-03-15",
    purchase_date: "2024-05-01",
    purchase_price: "289000.00",
  });
  const step = `/tax/${YEAR}?schritt=immobilie&immobilie=${property.id}`;

  await page.goto(step);
  const todos = page.getByRole("main");
  const split = todos.getByRole("listitem").filter({ hasText: GAP });
  // No „Warum?“ fold in the row (§7.44 (a)): the sentence is in the row's own panel on Prüfen.
  await expect(split.getByText("Warum?")).toHaveCount(0);
  await expect(split.getByRole("button", { name: "Kaufvertrag hochladen" })).toBeVisible();
  await expect(split.getByRole("link", { name: "Aufteilung selbst eintragen" })).toHaveAttribute(
    "href",
    `/properties#d-area-${property.id}.kauf`,
  );
  // One gap, one entry: the checklist's Kaufpreisaufteilung is not listed beside the draft's gap.
  await expect(todos.getByRole("listitem").filter({ hasText: "Kaufpreisaufteilung" })).toHaveCount(0);

  // The flat has no Grundsteuerbescheid: a Beleg, so it is under Belege › Fehlt noch with who
  // sends it; the price split is a value, not a Beleg, so it is not listed there.
  await page.goto(`/tax/${YEAR}?schritt=belege`);
  const missing = page.getByRole("region", { name: "Fehlt noch" });
  await unfold(missing);
  await expect(missing.getByRole("listitem").filter({ hasText: "Grundsteuerbescheid" })).toContainText("von der Gemeinde");
  await expect(missing.getByRole("listitem").filter({ hasText: "Kaufpreisaufteilung" })).toHaveCount(0);

  // The Anlage V view names the gap with what to do and opens it as a point on Prüfen und
  // abgeben, alone in the panel with its button.
  await page.goto(`/tax/${YEAR}?tab=anlage-v&immobilie=${property.id}`);
  const open = page.getByRole("region", { name: "Offene Punkte" });
  await unfold(open);
  // A point is one short row (phase 10 §7.39); its „Was tun“ and its link sit in its panel.
  await open.getByRole("listitem").filter({ hasText: "Gebäudeanteil" }).first().getByRole("link").click();
  const named = pointPanel(page, "Offener Punkt");
  await expect(named).toContainText("Was tun:");
  await named.getByRole("link", { name: "Im Schritt klären" }).click();
  await expect(page).toHaveURL(new RegExp(`/tax/${YEAR}\\?schritt=pruefen#d-punkt-`));
  const panel = pointPanel(page, GAP);
  await expect(panel.getByRole("button", { name: "Kaufvertrag hochladen" })).toBeVisible();
  // Frame 16 (§7.44 (a)): the instruction above the button, in „Was zu tun ist“.
  await expect(panel.getByRole("region", { name: "Was zu tun ist" })).toContainText("er steht meist im Kaufvertrag");
  // „Warum?“ is its own card with what the rule found (Q-O400 answered).
  await expect(panel.getByRole("region", { name: "Warum?" })).toContainText("ohne Gebäudeanteil");
  // The form as a chip and the property as the line under it (frame 16, §7.39 third pass).
  await expect(panel.locator(".k-panel-chips")).toContainText("Anlage V");
  await expect(panel.locator(".k-panel-sub")).toHaveText("Wohnung To-do");

  // Übersicht gathers the household's to-dos, each with its property and the same action.
  await page.goto("/");
  const overview = await overviewTodos(page);
  const entry = overview.getByRole("listitem").filter({ hasText: GAP });
  await expect(entry).toContainText("Wohnung To-do");
  await expect(entry.getByRole("button", { name: "Kaufvertrag hochladen" })).toBeVisible();

  // A recorded Kaufvertrag split that is not selected: the button selects exactly that one.
  const SPLIT_ID = "00000000-0000-4000-8000-000000000136";
  const selected: string[] = [];
  await page.route(`**/api/properties/${property.id}/price-splits`, (route) =>
    route.request().method() === "GET"
      ? route.fulfill({
          json: [{ id: SPLIT_ID, property_id: property.id, source: "purchase_contract", building_share: "0.8", workspace_id: SPLIT_ID }],
        })
      : route.fallback(),
  );
  await page.route(`**/api/properties/${property.id}/price-splits/*/select`, (route) => {
    selected.push(new URL(route.request().url()).pathname);
    return route.fulfill({ json: {} });
  });
  await page.goto(step);
  await todos
    .getByRole("listitem")
    .filter({ hasText: GAP })
    .getByRole("button", { name: /^Gebäudeanteil .* aus dem Kaufvertrag übernehmen$/ })
    .click();
  await expect.poll(() => selected).toEqual([`/api/properties/${property.id}/price-splits/${SPLIT_ID}/select`]);
  await page.unrouteAll({ behavior: "ignoreErrors" });

  // A real split, recorded through the API (selected on record, D133): the to-do is gone. The
  // step's list renders only from the loaded guide, so the check is not vacuous.
  await apiCall(page, "POST", "/api/price-splits", {
    property_id: property.id,
    source: "purchase_contract",
    building_share: "0.8",
  });
  await page.reload();
  await expect(page.getByRole("region", { name: "Angaben zur Immobilie" })).toBeVisible();
  await expect(todos).toBeVisible();
  await expect(todos.getByRole("listitem").filter({ hasText: GAP })).toHaveCount(0);
});

// One gap, one entry: a let flat without a Mietspiegel value is shown by the draft's warning
// ("Ortsübliche Miete fehlt", with its button) in its Immobilie step, and the checklist's
// Ortsübliche Miete is listed neither beside it, nor under Belege (a value, not a Beleg), nor
// twice on Übersicht.
test("a missing market rent is one to-do, not two", async ({ page, signedIn }) => {
  void signedIn;
  const label = "Wohnung Mietspiegel";
  const property = await apiCall<{ id: string }>(page, "POST", "/api/properties", {
    label,
    kind: "etw",
    address: { ...address, house_number: "11" },
    build_year: 1994,
    notarized_on: "2024-03-15",
    purchase_date: "2024-05-01",
    purchase_price: "289000.00",
  });
  const unit = await apiCall<{ id: string }>(page, "POST", "/api/units", {
    property_id: property.id,
    label: "WE 1",
    floor_area_m2: "60.00",
    rooms: null,
    mea: null,
  });
  const tenant = await apiCall<{ id: string }>(page, "POST", "/api/tenants", {
    full_name: "Erika Muster",
    email: null,
    phone: null,
    iban: null,
  });
  await apiCall(page, "POST", "/api/tenancies", {
    unit_id: unit.id,
    parties: [{ tenant_id: tenant.id, role: "primary" }],
    signed_on: null,
    start_date: "2024-07-01",
    end_date: null,
    fixed_term_until: null,
    rent_model: "fixed",
    deposit_amount: "0.00",
    deposit_form: "none",
    deposit_bank: null,
    deposit_iban: null,
    initial_rent: { cold_rent: "950.00", operating_costs_prepayment: "220.00", effective_from: null, document_id: null },
  });

  await page.goto(`/tax/${YEAR}?schritt=immobilie&immobilie=${property.id}`);
  const todos = page.getByRole("main");
  const gap = todos.getByRole("listitem").filter({ hasText: "Ortsübliche Miete fehlt" });
  await expect(gap).toHaveCount(1);
  await expect(gap.getByRole("link", { name: "Mietspiegel-Wert eintragen" })).toBeVisible();
  await expect(todos.getByRole("listitem").filter({ hasText: "Ortsübliche Miete: fehlt" })).toHaveCount(0);

  await page.goto(`/tax/${YEAR}?schritt=belege`);
  const missing = page.getByRole("region", { name: "Fehlt noch" });
  await unfold(missing);
  await expect(missing.getByRole("listitem").filter({ hasText: "Grundsteuerbescheid" })).toBeVisible();
  await expect(missing.getByRole("listitem").filter({ hasText: "Ortsübliche Miete" })).toHaveCount(0);

  await page.goto("/");
  const overview = await overviewTodos(page);
  const mine = overview.getByRole("listitem").filter({ hasText: label });
  await expect(mine.filter({ hasText: "Ortsübliche Miete fehlt" })).toHaveCount(1);
  await expect(mine.filter({ hasText: "Ortsübliche Miete" })).toHaveCount(1);
});

// D140: an Einnahme ohne Zuordnung (other_income) after the handover is a to-do with "Als Miete
// buchen": the dialog names the payment's date and amount, and confirming re-books it as
// Kaltmiete through the inbox's answer command. The camt sample's "Partei D" credit (28 Sep
// 2026) is split into two other_income parts through the same command first: re-booking one
// supersedes every row of the line, and the other part's to-do, which now cites a new row, still
// offers the button without a page reload (the cited payments reload with the draft).
const SAMPLE = path.resolve(import.meta.dirname, "..", "..", "backend", "tests", "fixtures", "phase2", "bank_samples", "camt052.zip");

test("an Einnahme ohne Zuordnung is booked as rent from its to-do", async ({ page, signedIn }) => {
  void signedIn;
  const property = await apiCall<{ id: string }>(page, "POST", "/api/properties", {
    label: "Wohnung Verkäufermiete",
    kind: "etw",
    address: { ...address, house_number: "13" },
    build_year: 1994,
    notarized_on: "2024-03-15",
    purchase_date: "2024-05-01",
    purchase_price: "289000.00",
  });
  // A room, so the flat's Z13 row has an area (Σ the rooms' m² while the Wohnfläche is missing).
  await apiCall(page, "POST", "/api/units", {
    property_id: property.id,
    label: "Zimmer 1",
    floor_area_m2: "18.00",
    rooms: null,
    mea: null,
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
  const transactionId = line?.id ?? "";
  const allocationsPath = `/api/transactions/${transactionId}/allocations`;
  const put = await page.request.fetch(allocationsPath, {
    method: "PUT",
    data: {
      allocation_set: {
        transaction_id: transactionId,
        allocations: [
          { amount: "700.00", category: "other_income", property_id: property.id, recurring: false },
          { amount: "40.18", category: "other_income", property_id: property.id, recurring: false },
        ],
        method: "user",
        confidence: "1",
      },
      learn_rule: false,
      same_amount_only: false,
    },
    headers: { Origin: new URL(page.url()).origin },
  });
  expect(put.status()).toBe(200);

  // A review point of Prüfen und abgeben (phase 10 D290): the two parts are two points (equal
  // codes, different payments), each opened alone in the panel with its action.
  await page.goto(`/tax/${YEAR}?schritt=pruefen`);
  const points = page.getByRole("region", { name: /noch zu klären$/ });
  const rows = points.getByRole("link").filter({ hasText: "Einnahme ohne Zuordnung" });
  await expect(rows).toHaveCount(2);
  await expect(rows.first()).toContainText("Anlage V · Wohnung Verkäufermiete");
  // The Prüfen head counts the list it shows, whichever step clears a point.
  const listed = await page.getByRole("region", { name: /noch zu klären$/ }).getByRole("link").count();
  await expect(page.locator(".tax-k-stephead .badge")).toHaveText(`${listed} offen`);
  await rows.first().click();
  const panel = pointPanel(page, "Einnahme ohne Zuordnung");
  await expect(panel).toContainText(/Punkt \d+ von \d+/);
  const [, at, of] = /Punkt (\d+) von (\d+)/.exec((await panel.textContent()) ?? "") ?? [];
  // „Nächster Punkt“ from an open point opens the one after it: the second part, its own point.
  await panel.getByRole("button", { name: "Nächster Punkt ›" }).click();
  await expect(panel).toContainText(`Punkt ${Number(at) + 1} von ${of}`);
  await rows.first().click();
  await expect(panel).toContainText(`Punkt ${at} von ${of}`);
  await expect(panel.getByRole("link", { name: "Zahlung öffnen" })).toHaveAttribute("href", `#d-zahlung-${transactionId}`);
  await panel.getByRole("button", { name: "Als Miete buchen" }).click();
  const dialog = page.getByRole("dialog", { name: "Einnahme als Miete buchen" });
  await expect(dialog).toContainText("28.09.2026");
  await expect(dialog).toContainText(/(700,00|40,18) €/);
  await expect(dialog).toContainText("als Kaltmiete gebucht");
  const saved = page.waitForResponse((r) => r.url().endsWith(allocationsPath) && r.request().method() === "PUT");
  await dialog.getByRole("button", { name: "Ja, als Miete buchen" }).click();
  expect((await saved).status()).toBe(200);
  // No page.reload(): the point is cleared, the panel says so and „Nächster Punkt“ opens the
  // remaining part, whose button still works (it cites a new row of the same line).
  await expect(rows).toHaveCount(1);
  const cleared = pointPanel(page, "Dieser Punkt ist erledigt.");
  await cleared.getByRole("button", { name: "Nächster Punkt ›" }).click();
  await expect(panel.getByRole("button", { name: "Als Miete buchen" })).toBeVisible();
  // „Später“ closes the panel and leaves the point open.
  await panel.getByRole("button", { name: "Später" }).click();
  await expect(panel).toBeHidden();
  await expect(rows).toHaveCount(1);

  const stored = await apiCall<{ allocations: { amount: string; category: string; status: string }[] }>(page, "GET", allocationsPath);
  expect(stored.allocations.map((a) => a.status)).toEqual(["confirmed", "confirmed"]);
  expect(stored.allocations.map((a) => a.category).sort()).toEqual(["other_income", "rent_cold"]);

  // In English (phase 10 D284) the remaining point's dialog reads from i18n/todos.ts
  // (todoActions), its date and amount in English format; cancelling changes nothing.
  await page.evaluate(() => window.localStorage.setItem("hausbuch.locale", "en"));
  await page.reload();
  await page
    .getByRole("region", { name: /still to clear$/ })
    .getByRole("link")
    .filter({ hasText: "Income without a category" })
    .click();
  await pointPanel(page, "Income without a category").getByRole("button", { name: "Book as rent" }).click();
  const english = page.getByRole("dialog", { name: "Book income as rent" });
  await expect(english).toContainText("28 Sep 2026");
  await expect(english).toContainText(/€(700\.00|40\.18)/);
  await expect(english).toContainText("is booked as base rent");
  await english.getByRole("button", { name: "Cancel" }).click();
  await expect(english).toBeHidden();
  await page.evaluate(() => window.localStorage.removeItem("hausbuch.locale"));
});

// D142: a deposit paid into the account proves it. The camt sample's "Partei D" credit (28 Sep
// 2026) is booked as 600,00 € Kaution erhalten without a tenancy plus the rest as rent; three
// rooms, each with a 200,00 € cash deposit, get a Kautionsnachweis to-do with „Kaution aus
// Bankumsatz zuordnen“ (on Übersicht too). The deposits sum to the line exactly, so one click
// splits it to all three through the inbox's answer command; the rent part is sent back as it
// was, the three to-dos close without a reload, and Unterlagen lists the bank line as proof.
test("one deposit line is split to three tenancies from the to-do", async ({ page, signedIn }) => {
  void signedIn;
  const label = "Wohnung Kautionen";
  const property = await apiCall<{ id: string }>(page, "POST", "/api/properties", {
    label,
    kind: "etw",
    address: { ...address, house_number: "15" },
    build_year: 1994,
    notarized_on: "2024-03-15",
    purchase_date: "2024-05-01",
    purchase_price: "289000.00",
  });
  const rooms: { tenancy: string; unit: string }[] = [];
  for (const [index, start] of ["2024-07-01", "2024-08-01", "2024-09-01"].entries()) {
    const unit = await apiCall<{ id: string }>(page, "POST", "/api/units", {
      property_id: property.id,
      label: `Zimmer ${index + 1}`,
      floor_area_m2: "18.00",
      rooms: null,
      mea: null,
    });
    const tenant = await apiCall<{ id: string }>(page, "POST", "/api/tenants", {
      full_name: `Mieterin ${index + 1}`,
      email: null,
      phone: null,
      iban: null,
    });
    const tenancy = await apiCall<{ id: string }>(page, "POST", "/api/tenancies", {
      unit_id: unit.id,
      parties: [{ tenant_id: tenant.id, role: "primary" }],
      signed_on: null,
      start_date: start,
      end_date: null,
      fixed_term_until: null,
      rent_model: "fixed",
      deposit_amount: "200.00",
      deposit_form: "cash_account",
      deposit_bank: null,
      deposit_iban: null,
      initial_rent: { cold_rent: "400.00", operating_costs_prepayment: "80.00", effective_from: null, document_id: null },
    });
    rooms.push({ tenancy: tenancy.id, unit: unit.id });
  }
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
  const transactionId = line?.id ?? "";
  const allocationsPath = `/api/transactions/${transactionId}/allocations`;
  const put = await page.request.fetch(allocationsPath, {
    method: "PUT",
    data: {
      allocation_set: {
        transaction_id: transactionId,
        allocations: [
          { amount: "600.00", category: "deposit_in", property_id: property.id, recurring: false },
          { amount: "140.18", category: "rent_cold", property_id: property.id, recurring: false },
        ],
        method: "user",
        confidence: "1",
      },
      learn_rule: false,
      same_amount_only: false,
    },
    headers: { Origin: new URL(page.url()).origin },
  });
  expect(put.status()).toBe(200);

  // Übersicht offers the same button beside the property's name.
  await page.goto("/");
  const overview = await overviewTodos(page);
  const first = overview.getByRole("listitem").filter({ hasText: "Kautionsnachweis · Zimmer 1, ab 01.07.2024: fehlt" });
  await expect(first).toContainText(label);
  await expect(first.getByRole("button", { name: "Kaution aus Bankumsatz zuordnen" })).toBeVisible();

  // A deposit record is a Beleg (phase 10 D290): under Belege › Fehlt noch, with the same button.
  await page.goto(`/tax/${YEAR}?schritt=belege`);
  const missing = page.getByRole("region", { name: "Fehlt noch" });
  await unfold(missing);
  const deposits = missing.getByRole("listitem").filter({ hasText: "Kautionsnachweis" });
  await expect(deposits).toHaveCount(3);
  // A row opens its panel (frame 14) with the document's button.
  await deposits.first().getByRole("link").click();
  await page.getByRole("button", { name: "Kaution aus Bankumsatz zuordnen" }).click();
  const dialog = page.getByRole("dialog", { name: "Kaution zuordnen" });
  await expect(dialog).toContainText(
    "Die Zahlung vom 28.09.2026 (Kaution erhalten, 600,00 €) auf 3 Mietverhältnisse aufteilen: je 200,00 €?",
  );
  await expect(dialog).toContainText("Zimmer 3, ab 01.09.2024 · 200,00 €");
  const saved = page.waitForResponse((r) => r.url().endsWith(allocationsPath) && r.request().method() === "PUT");
  await dialog.getByRole("button", { name: "Übernehmen" }).click();
  const response = await saved;
  expect(response.status()).toBe(200);
  // The reply holds what was stored (Playwright cannot read the body of a request the API
  // client sends as a Request object, so the stored rows are checked instead) and no rule.
  const reply = (await response.json()) as {
    allocations: { amount: string; category: string; tenancy_id: string | null; unit_id: string | null }[];
    rule: unknown;
  };
  expect(reply.rule).toBeNull();
  const rows = reply.allocations.map((a) => [a.amount, a.category, a.tenancy_id ?? null, a.unit_id ?? null].join(" "));
  expect(rows.sort()).toEqual(
    [...rooms.map(({ tenancy, unit }) => `200.00 deposit_in ${tenancy} ${unit}`), "140.18 rent_cold  "].sort(),
  );

  // No page.reload(): the three move to Schon da, and the property's full checklist (behind „Alle
  // Unterlagen“) names the bank line as the proof.
  await expect(deposits).toHaveCount(0);
  await unfold(page.getByRole("region", { name: "Schon da" }));
  await expect(page.getByRole("region", { name: "Schon da" }).getByRole("listitem").filter({ hasText: "Kautionsnachweis" })).toHaveCount(3);
  await page.getByText(`Alle Unterlagen: ${label}`).click();
  const unterlagen = page.getByRole("region", { name: "Unterlagen für die Steuererklärung" });
  const proven = unterlagen.getByRole("listitem").filter({ hasText: "Kautionsnachweis · Zimmer 2" });
  await expect(proven).toContainText("Nachgewiesen durch die Zahlung auf dem Konto");
  await expect(proven.getByRole("link", { name: "Bankumsatz vom 28.09.2026 · 200,00 €" })).toHaveAttribute(
    "href",
    `#d-zahlung-${transactionId}`,
  );

  const stored = await apiCall<{ allocations: { category: string; tenancy_id: string | null; status: string }[] }>(
    page,
    "GET",
    allocationsPath,
  );
  expect(stored.allocations.map((a) => a.status)).toEqual(["confirmed", "confirmed", "confirmed", "confirmed"]);
  expect(stored.allocations.filter((a) => a.category === "deposit_in").map((a) => a.tenancy_id).sort()).toEqual(
    rooms.map(({ tenancy }) => tenancy).sort(),
  );
});

// Phase 3 D143: a bill the draft counts without a bank line that paid it is a to-do
// „Zahlungsnachweis fehlt“; the file uploaded from its button is typed as the payment proof by
// the server and linked to the bill and the property, and the to-do closes. The e2e API runs
// without AI, so the proof stays unread and counts as seen.
test("a bill without a bank line asks for its payment proof, and the upload closes it", async ({ page, signedIn }) => {
  void signedIn;
  const origin = new URL(page.url()).origin;
  const property = await apiCall<{ id: string }>(page, "POST", "/api/properties", {
    label: "Wohnung Nachweis",
    kind: "etw",
    address: { ...address, house_number: "11" },
    build_year: 1994,
    notarized_on: "2026-03-10",
    purchase_date: "2026-07-01",
    purchase_price: "250000.00",
  });
  const bill = await page.request.post("/api/documents", {
    multipart: {
      file: { name: "Notarrechnung.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4\n% Notarrechnung D143\n%%EOF\n") },
    },
    headers: { Origin: origin },
  });
  expect(bill.status()).toBe(201);
  const billId = ((await bill.json()) as { id: string }).id;
  await apiCall(page, "POST", "/api/acquisition-costs", {
    property_id: property.id,
    kind: "notary",
    amount: "1785.00",
    document_id: billId,
  });

  // A review point that is a Beleg too (phase 10 D290): on Prüfen und abgeben, and uploaded under
  // Belege.
  await page.goto(`/tax/${YEAR}?schritt=pruefen`);
  await expect(
    page.getByRole("region", { name: /noch zu klären$/ }).getByRole("link").filter({ hasText: "Zahlungsnachweis fehlt" }),
  ).toHaveCount(1);
  await page.goto(`/tax/${YEAR}?schritt=belege`);
  const todos = page.getByRole("region", { name: "Was noch fehlt" });
  const proof = todos.getByRole("listitem").filter({ hasText: "Zahlungsnachweis fehlt: Die Rechnung Notar" });
  await expect(proof).toContainText("Überweisungsbeleg");
  await proof.getByRole("button", { name: "Zahlungsnachweis hochladen" }).click();
  const uploaded = page.waitForResponse((r) => r.url().endsWith("/api/documents") && r.request().method() === "POST");
  await proof.getByLabel("Zahlungsnachweis hochladen").setInputFiles({
    name: "Ueberweisung.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.from("%PDF-1.4\n% Ueberweisung Notar D143\n%%EOF\n"),
  });
  const response = await uploaded;
  expect(response.status()).toBe(201);
  // The stored document, not the request body (an API-client request's body is not readable).
  const proofId = ((await response.json()) as { id: string }).id;
  const detail = await apiCall<{
    document: { typing: { type: string; subtype: string | null } | null };
    links: { target_type: string; target_id: string }[];
  }>(page, "GET", `/api/documents/${proofId}`);
  expect(detail.document.typing).toMatchObject({ type: "other", subtype: "payment_proof" });
  expect(detail.links.map((l) => `${l.target_type} ${l.target_id}`).sort()).toEqual(
    [`document ${billId}`, `property ${property.id}`].sort(),
  );

  // The proof is in: the bill keeps counting and its to-do is gone.
  await expect(todos.getByRole("listitem").filter({ hasText: "Zahlungsnachweis fehlt" })).toHaveCount(0);
});

test("an owner without any pay this year is a to-do, and an expected gross pay closes it", async ({ page, signedIn }) => {
  void signedIn;
  const { active_year: year } = await apiCall<{ years: number[]; active_year: number }>(
    page,
    "GET",
    "/api/tax/anlage-n/years",
  ); // Übersicht's to-dos target the active supported tax year
  const owner = await apiCall<{ id: string }>(page, "POST", "/api/owners", { full_name: "A. Lohnlos", church_tax: false });

  // On a phone (Luis's test of 30 Nov 2026: this to-do's three buttons sat at three heights).
  await page.setViewportSize({ width: 390, height: 900 });
  await page.goto("/");
  const overview = await overviewTodos(page);
  const entry = overview.getByRole("listitem").filter({ hasText: `Arbeitslohn ${year} fehlt` });
  await expect(entry).toContainText("A. Lohnlos");
  await expect(entry.getByRole("button", { name: "Gehaltsabrechnung hochladen" })).toBeVisible();
  await expect(entry.getByRole("link", { name: "Bruttogehalt eintragen" })).toHaveAttribute(
    "href",
    `/tax/${year}?tab=angaben&eigentuemer=${owner.id}#arbeitslohn`,
  );
  // Its buttons share one height, each on one line, and none sticks out of the row.
  const controls = entry.locator(".k-todo-action").locator("a, button");
  await expect(controls).toHaveCount(3);
  const boxes = await controls.evaluateAll((els) =>
    els.map((el) => {
      const box = el.getBoundingClientRect();
      return { height: Math.round(box.height), right: box.right };
    }),
  );
  const rowRight = await entry.evaluate((el) => el.getBoundingClientRect().right);
  expect(new Set(boxes.map((box) => box.height)).size, JSON.stringify(boxes)).toBe(1);
  for (const box of boxes) expect(box.right, JSON.stringify(boxes)).toBeLessThanOrEqual(rowRight + 0.5);
  // Its explanation (behind „Warum?“ until phase 10 §7.14) is in the to-do's own panel.
  const why = await openTodo(page, entry, `Arbeitslohn ${year} fehlt`);
  await expect(why).toContainText("letzte Gehaltsabrechnung hochladen");

  // Typing the expected pay by hand waives the payslip.
  await apiCall(page, "POST", "/api/income-inputs", {
    kind: "expected_gross_pay",
    tax_year: year,
    owner_id: owner.id,
    value: { amount: "45000.00" },
    supersedes_id: null,
    withdrawn: false,
  });
  await page.goto("/");
  const after = await overviewTodos(page); // loaded and opened in full, so the next check is not vacuous
  await expect(after.getByRole("listitem").filter({ hasText: `Arbeitslohn ${year} fehlt` })).toHaveCount(0);
});
