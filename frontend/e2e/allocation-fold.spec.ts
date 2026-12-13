// The compact „Zuordnung“ (phase 10 §7.35 „Left-outs“ 1, D485–D487; mockup 35a frames 4, 9, 18):
// a payment's row shows its category, the rest sits behind „Weitere Angaben“. Folding changes
// what is shown, never what is saved: the PUT's body with the fold closed is the body the panel
// sent before the fold existed, for the same line and the same answers (the literals below were
// captured from the panel as it was on main before the fold, 8 Dec 2026). The request is awaited
// with page.waitForRequest; its body is read from a fetch hook, because Chromium does not hand a
// fetch(Request) body to Playwright (postData() is null). The account is a private one with the
// anonymised camt sample (as e2e/one-off-marks.spec.ts); the API runs without its worker, so
// every line waits as „Nicht zugeordnet“. Invented figures only.
import { readFileSync } from "node:fs";
import path from "node:path";

import type { Page, Request } from "@playwright/test";

import { pickCategory } from "./paymentPanel";
import { apiCall, expect, test } from "./support";

const SAMPLE_ZIP = path.resolve(import.meta.dirname, "..", "..", "backend", "tests", "fixtures", "phase2", "bank_samples", "camt052.zip");

/** A private account with the sample's lines; returns its id. */
async function privateAccount(page: Page): Promise<string> {
  const origin = new URL(page.url()).origin;
  const owner = await apiCall<{ id: string }>(page, "POST", "/api/owners", { full_name: "A. Muster", church_tax: false });
  const account = await apiCall<{ id: string }>(page, "POST", "/api/accounts", {
    label: "Girokonto A",
    bank: "Testbank",
    iban: "DE50100000000000000001", // the sample file's own
    purpose: "private",
    opening_balance: "0.00",
    opening_balance_on: "2026-03-31",
  });
  await apiCall(page, "POST", `/api/accounts/${account.id}/ownership`, { shares: [{ owner_id: owner.id, share_numerator: 1, share_denominator: 1 }] }, 200);
  const imported = await page.request.post(`/api/accounts/${account.id}/imports`, {
    multipart: { file: { name: "umsaetze.zip", mimeType: "application/zip", buffer: readFileSync(SAMPLE_ZIP) } },
    headers: { Origin: origin },
  });
  expect(imported.status()).toBe(201);
  return account.id;
}

/** Every PUT …/allocations body the page sends, in order (window.__puts). */
async function hookPuts(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const original = window.fetch.bind(window);
    const seen: string[] = [];
    (window as unknown as { __puts: string[] }).__puts = seen;
    window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
      if (input instanceof Request && input.method === "PUT" && input.url.endsWith("/allocations")) seen.push(await input.clone().text());
      return original(input, init);
    };
  });
}

/** The body of the PUT `request` was, from the hook. */
async function sentBody(page: Page, request: Promise<Request>): Promise<unknown> {
  await request;
  return JSON.parse(await page.evaluate(() => (window as unknown as { __puts: string[] }).__puts.at(-1) ?? "null"));
}

/** Opens Zu prüfen and the payment of `payee` over `amount`; returns its panel and line id. */
async function openPayment(page: Page, payee: string, amount: string) {
  await page.goto("/inbox");
  const toggle = page.getByRole("region", { name: "Offene Punkte" }).getByRole("button", { name: /^Zahlungen zuordnen/ });
  if ((await toggle.getAttribute("aria-expanded")) !== "true") await toggle.click();
  await page.getByLabel("Suchen", { exact: true }).fill(payee);
  await page.getByRole("list", { name: "Zahlungen zuordnen" }).getByRole("button").filter({ hasText: amount }).click();
  const panel = page.getByRole("complementary", { name: payee });
  await expect(panel.getByRole("heading", { name: new RegExp(payee) })).toBeVisible();
  const transactionId = new URL(page.url()).hash.replace("#d-umsatz-", "");
  return { panel, transactionId };
}

function isPut(transactionId: string) {
  return (request: Request) => request.method() === "PUT" && request.url().endsWith(`/api/transactions/${transactionId}/allocations`);
}

test("an everyday payment confirmed with the fold closed sends today's body", async ({ page, signedIn }) => {
  void signedIn;
  await hookPuts(page);
  await privateAccount(page);
  const { panel, transactionId } = await openPayment(page, "Partei E", "724,70");
  const row = panel.getByRole("group", { name: "Zeile 1" });
  // Frames 4, 18: the category alone; the amount and the other fields are folded.
  await expect(row.getByLabel("Kategorie")).toBeVisible();
  await expect(row.getByLabel("Betrag (€)")).toBeHidden();
  await expect(row.getByLabel("Immobilie", { exact: true })).toBeHidden();
  await expect(row.getByLabel("Leistungszeitraum von")).toBeHidden();
  await expect(row.getByLabel("Beleg")).toBeHidden();
  const fold = panel.getByRole("button", { name: "Weitere Angaben" });
  await expect(fold).toHaveAttribute("aria-expanded", "false");
  await expect(panel.getByText("Rest: 0,00 €")).toBeVisible();

  await pickCategory(row, "Sonstige Lebensmittel");
  await expect(fold).toHaveAttribute("aria-expanded", "false");
  const sent = page.waitForRequest(isPut(transactionId));
  await panel.getByRole("button", { name: "Bestätigen" }).click();
  expect(await sentBody(page, sent)).toEqual({
    allocation_set: {
      transaction_id: transactionId,
      allocations: [
        {
          amount: "-724.70",
          category: "hh_groceries",
          property_id: null,
          unit_id: null,
          tenancy_id: null,
          loan_id: null,
          service_period_start: null,
          service_period_end: null,
          recurring: false,
          document_id: null,
        },
      ],
      method: "user",
      confidence: "1",
    },
    learn_rule: true,
    purpose_pattern: null,
    same_amount_only: false,
    rebook_earlier: false,
    learn_deposit_iban: false,
  });
  await expect(page.getByRole("status").filter({ hasText: "Zuordnung bestätigt." })).toBeVisible();
});

test("a property cost opens the fold, and its property is sent as before", async ({ page, signedIn }) => {
  void signedIn;
  await hookPuts(page);
  const property = await apiCall<{ id: string }>(page, "POST", "/api/properties", {
    label: "Wohnung Muster",
    kind: "etw",
    address: { street: "Teststraße", house_number: "5", postal_code: "10115", city: "Berlin", country_code: "DE" },
    build_year: 1994,
    notarized_on: "2024-03-15",
    purchase_date: "2024-05-01",
    purchase_price: "289000.00",
  });
  await privateAccount(page);
  const { panel, transactionId } = await openPayment(page, "Partei H", "820,47");
  const row = panel.getByRole("group", { name: "Zeile 1" });
  const fold = panel.getByRole("button", { name: "Weitere Angaben" });
  await expect(fold).toHaveAttribute("aria-expanded", "false");

  // D486 (c): „Kosten der Immobilie, privat bezahlt“ needs its property, so the fold opens by
  // itself and has no toggle while it must stay open.
  await pickCategory(row, "Kosten der Immobilie, privat bezahlt");
  const propertyRow = row.getByRole("button", { name: /^Immobilie/ });
  await expect(propertyRow).toBeVisible();
  await expect(fold).toHaveCount(0);
  // §7.57 4 (D663): Immobilie › opens its sheet on top, „Keine (privat)“ first
  await propertyRow.click();
  const sheet = page.getByRole("dialog", { name: "Immobilie" });
  await expect(sheet.getByRole("radio").first()).toHaveAccessibleName(/Keine \(privat\)/);
  await sheet.getByRole("radio", { name: /Wohnung Muster/ }).click();
  await expect(sheet).toHaveCount(0);
  await expect(propertyRow).toContainText("Wohnung Muster");
  await expect(row.getByLabel("Betrag (€)")).toHaveValue("-820,47");

  const sent = page.waitForRequest(isPut(transactionId));
  await panel.getByRole("button", { name: "Bestätigen" }).click();
  expect(await sentBody(page, sent)).toEqual({
    allocation_set: {
      transaction_id: transactionId,
      allocations: [
        {
          amount: "-820.47",
          category: "hh_property_cost",
          property_id: property.id,
          unit_id: null,
          tenancy_id: null,
          loan_id: null,
          service_period_start: null,
          service_period_end: null,
          recurring: false,
          document_id: null,
        },
      ],
      method: "user",
      confidence: "1",
    },
    learn_rule: false,
    purpose_pattern: null,
    same_amount_only: false,
    rebook_earlier: false,
    learn_deposit_iban: false,
  });
  await expect(page.getByRole("status").filter({ hasText: "Zuordnung bestätigt." })).toBeVisible();
});

test("„Zeile hinzufügen“ opens the fold and shows the amounts", async ({ page, signedIn }) => {
  void signedIn;
  await hookPuts(page);
  await privateAccount(page);
  const { panel } = await openPayment(page, "Partei E", "724,70");
  await panel.getByRole("button", { name: "Zeile hinzufügen" }).click();
  await expect(panel.getByRole("group", { name: "Zeile 1" }).getByLabel("Betrag (€)")).toHaveValue("-724,70");
  await expect(panel.getByRole("group", { name: "Zeile 2" }).getByLabel("Betrag (€)")).toBeVisible();
  await expect(panel.getByRole("button", { name: "Weitere Angaben" })).toHaveCount(0);
  // Back to one row: the fold may close again, the amount is the line's.
  await panel.getByRole("group", { name: "Zeile 2" }).getByRole("button", { name: "Zeile entfernen" }).click();
  const fold = panel.getByRole("button", { name: /Angaben/ });
  await expect(fold).toHaveAttribute("aria-expanded", "true");
  await fold.click();
  await expect(panel.getByRole("group", { name: "Zeile 1" }).getByLabel("Betrag (€)")).toBeHidden();
});

// --- §7.57 (D663): the payment panel's fields as rows and their sheets (33a v17 17.6z–17.8) ---

test("§7.57: one line has no „Zeile 1“; the category picker and the period sheet keep the panel's answers (17.6z, 17.7, 17.8b)", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  await hookPuts(page);
  await privateAccount(page);
  const { panel, transactionId } = await openPayment(page, "Partei E", "724,70");
  const row = panel.getByRole("group", { name: "Zeile 1" });
  await expect(row.locator("legend")).toHaveClass(/visually-hidden/);
  await expect(panel.getByRole("button", { name: "Zeile entfernen" })).toHaveCount(0);

  // 17.7: the picker on top: search, suggestions, the groups as cards; the retired code is never
  // offered for a new booking
  const field = row.getByRole("button", { name: /^Kategorie\b/ });
  await field.click();
  const picker = page.getByRole("dialog", { name: "Kategorie wählen" });
  await expect(picker.getByRole("button", { name: /Kategorien/ }).first()).toBeVisible();
  await picker.getByRole("button", { name: /Essen gehen & bestellen/ }).click();
  await expect(picker.getByRole("region", { name: "Essen gehen & bestellen" }).getByRole("button", { name: "Restaurant", exact: true })).toBeVisible();
  // an opened group folds again with a tap on its head (Luis 14 Dec 2026), and opens again
  await picker.getByRole("region", { name: "Essen gehen & bestellen" }).getByRole("button", { expanded: true }).click();
  await expect(picker.getByRole("region", { name: "Essen gehen & bestellen" })).toHaveCount(0);
  await picker.getByRole("button", { name: /Essen gehen & bestellen/ }).click();
  await expect(picker.getByRole("region", { name: "Essen gehen & bestellen" }).getByRole("button", { name: "Restaurant", exact: true })).toBeVisible();
  await picker.getByRole("searchbox", { name: "Kategorie suchen" }).fill("alt");
  await expect(picker.getByRole("button", { name: "Sonstige (alt)" })).toHaveCount(0);
  await picker.getByRole("button", { name: "Schließen" }).click();
  await expect(picker).toHaveCount(0);
  await pickCategory(row, "Restaurant");
  await expect(field).toContainText("Restaurant");
  await expect(field).toContainText("Essen gehen & bestellen");

  // the rows of „Weitere Angaben“ and the period sheet with „‹ Zahlung“ and „×“
  await panel.getByRole("button", { name: "Weitere Angaben" }).click();
  await expect(row.getByLabel("Betrag (€)")).toHaveValue("-724,70");
  await row.getByRole("button", { name: /^Zeitraum/ }).click();
  let sheet = page.getByRole("dialog", { name: "Leistungszeitraum" });
  await sheet.getByRole("button", { name: "Ganzes Jahr" }).click();
  await sheet.getByRole("button", { name: "Zahlung" }).click(); // back: nothing taken over
  await expect(sheet).toHaveCount(0);
  await expect(row.getByRole("button", { name: /^Zeitraum/ })).toContainText("—");
  await row.getByRole("button", { name: /^Zeitraum/ }).click();
  sheet = page.getByRole("dialog", { name: "Leistungszeitraum" });
  await sheet.getByRole("button", { name: "Ganzer Monat" }).click();
  await expect(sheet.getByRole("button", { name: "Ganzer Monat" })).toHaveAttribute("aria-pressed", "true");
  await sheet.getByRole("button", { name: "Übernehmen" }).click();
  await expect(sheet).toHaveCount(0);
  await expect(row.getByRole("button", { name: /^Zeitraum/ })).toContainText(/01\.\d\d\.\d{4} – \d\d\.\d\d\.\d{4}/);
  const recurring = row.getByRole("switch", { name: "Wiederkehrend" });
  await recurring.click();
  await expect(recurring).toHaveAttribute("aria-checked", "true");
  await expect(field).toContainText("Restaurant"); // still the answer picked before the sheets

  const sent = page.waitForRequest(isPut(transactionId));
  await panel.getByRole("button", { name: "Bestätigen" }).click();
  const body = (await sentBody(page, sent)) as { allocation_set: { allocations: Record<string, unknown>[] } };
  const [part] = body.allocation_set.allocations;
  expect(part?.category).toBe("hh_restaurant");
  expect(part?.recurring).toBe(true);
  expect(String(part?.service_period_start)).toMatch(/^\d{4}-\d{2}-01$/);
  expect(String(part?.service_period_end).slice(0, 7)).toBe(String(part?.service_period_start).slice(0, 7));
});

test("§7.57 5: a receipt uploads in the row with its progress, „×“ cancels; then „Öffnen“ previews it on top (17.8 c–f)", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  await hookPuts(page);
  await privateAccount(page);
  const { panel, transactionId } = await openPayment(page, "Partei E", "724,70");
  await panel.getByRole("button", { name: "Weitere Angaben" }).click();
  const row = panel.getByRole("group", { name: "Zeile 1" });
  const name = "Rechnung_Beispielhaendler_Bestellung_2026-04-06_Kundennummer_884120_Bestaetigung.pdf";
  const file = { name, mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4\n% Rechnung\n%%EOF\n") };

  // the first upload is held at the network edge, so its row shows; „×“ cancels it
  let hold = true;
  await page.route(
    (url) => url.pathname === "/api/documents",
    async (route) => {
      if (route.request().method() === "POST" && hold) await new Promise((resolve) => setTimeout(resolve, 3000));
      await route.continue().catch(() => undefined);
    },
  );
  let chooser = page.waitForEvent("filechooser");
  await row.getByRole("button", { name: "+ Beleg hochladen" }).click(); // the picker opens at once
  await (await chooser).setFiles(file);
  const running = row.getByRole("group", { name: "Beleg" });
  await expect(running.getByRole("progressbar")).toBeVisible();
  await expect(running).toContainText("wird hochgeladen");
  await expect(running.locator(".mt")).toHaveAttribute("title", name);
  await running.getByRole("button", { name: "Hochladen abbrechen" }).click();
  await expect(row.getByRole("button", { name: "+ Beleg hochladen" })).toBeVisible();

  hold = false;
  const answered = page.waitForResponse((response) => response.url().endsWith("/api/documents") && response.request().method() === "POST");
  chooser = page.waitForEvent("filechooser");
  await row.getByRole("button", { name: "+ Beleg hochladen" }).click();
  await (await chooser).setFiles(file);
  const uploaded = (await (await answered).json()) as { id?: string; document?: { id: string } };
  const documentId = uploaded.document?.id ?? uploaded.id ?? "";
  const receipt = row.getByRole("group", { name: "Beleg" });
  await expect(receipt.getByRole("button", { name: "Öffnen" })).toBeVisible();
  await expect(receipt.getByRole("button", { name: "Entfernen" })).toBeVisible();
  // one line, cut in the middle: the end of the name always shows
  await expect(receipt.locator(".mt-e")).toHaveText("Bestaetigung.pdf");

  await receipt.getByRole("button", { name: "Öffnen" }).click();
  const preview = page.getByRole("dialog", { name: name });
  await expect(preview.getByRole("link", { name: "Herunterladen" })).toBeVisible();
  // the PDF opens inline in the sheet: the frame asks the original inline and the API serves it so
  // (headless Chromium has no PDF viewer, so the frame itself shows blank here)
  const src = (await preview.locator("iframe").getAttribute("src")) ?? "";
  expect(src).toMatch(/\/original\?disposition=inline$/);
  const original = await page.request.get(src);
  expect(original.status()).toBe(200);
  expect(original.headers()["content-disposition"]).toMatch(/^inline/);
  await preview.getByRole("button", { name: "Zahlung" }).click();
  await expect(preview).toHaveCount(0);
  await expect(panel).toBeVisible(); // never a page change

  const sent = page.waitForRequest(isPut(transactionId));
  await pickCategory(row, "Restaurant");
  await panel.getByRole("button", { name: "Bestätigen" }).click();
  const body = (await sentBody(page, sent)) as { allocation_set: { allocations: Record<string, unknown>[] } };
  expect(body.allocation_set.allocations[0]?.document_id).toBe(documentId);
});

test("§7.57 4: the Beleg sheet lists five documents, „Alle Dokumente (N)“ the rest, and searches them (17.8c)", async ({ page, signedIn }) => {
  void signedIn;
  const origin = new URL(page.url()).origin;
  for (const index of [1, 2, 3, 4, 5, 6, 7]) {
    const stored = await page.request.post("/api/documents", {
      multipart: { file: { name: `Beleg_${index}.pdf`, mimeType: "application/pdf", buffer: Buffer.from(`%PDF-1.4\n% Beleg ${index}\n%%EOF\n`) }, ai: "false" },
      headers: { Origin: origin },
    });
    expect(stored.status()).toBe(201);
  }
  await privateAccount(page);
  const { panel } = await openPayment(page, "Partei E", "724,70");
  await panel.getByRole("button", { name: "Weitere Angaben" }).click();
  const row = panel.getByRole("group", { name: "Zeile 1" });
  await row.getByRole("button", { name: /^Beleg/ }).click();
  const sheet = page.getByRole("dialog", { name: "Beleg" });
  await expect(sheet.getByRole("button", { name: /Datei wählen oder Foto aufnehmen/ })).toBeVisible();
  await expect(sheet.locator("button.dr")).toHaveCount(5);
  // the seven receipts and the statement file the account was imported from
  await sheet.getByRole("button", { name: /Alle Dokumente \(8\)/ }).click();
  await expect(sheet.locator("button.dr")).toHaveCount(8);
  await sheet.getByRole("searchbox", { name: "Dokumente suchen" }).fill("Beleg_3");
  await expect(sheet.locator("button.dr")).toHaveCount(1);
  await sheet.locator("button.dr").click();
  await expect(sheet).toHaveCount(0);
  await expect(row.getByRole("group", { name: "Beleg" }).locator(".mt")).toHaveAttribute("title", "Beleg_3.pdf");
});

test("§7.57 1: on a phone the fields sit in one column; a split payment names „Zeile N“ inside its box", async ({ page, signedIn }) => {
  void signedIn;
  await privateAccount(page);
  await page.setViewportSize({ width: 430, height: 932 });
  await page.goto("/inbox");
  const toggle = page.getByRole("region", { name: "Offene Punkte" }).getByRole("button", { name: /^Zahlungen zuordnen/ });
  if ((await toggle.getAttribute("aria-expanded")) !== "true") await toggle.click();
  await page.getByLabel("Suchen", { exact: true }).fill("Partei E");
  await page.getByRole("list", { name: "Zahlungen zuordnen" }).getByRole("button").filter({ hasText: "724,70" }).click();
  const panel = page.getByRole("dialog", { name: "Partei E" });
  await panel.getByRole("button", { name: "Zeile hinzufügen" }).click();
  const second = panel.getByRole("group", { name: "Zeile 2" });
  await expect(second.locator("legend")).toBeVisible();
  await expect(second.locator("legend")).toHaveText("Zeile 2");
  await expect(panel.getByRole("button", { name: "Zeile entfernen" })).toHaveCount(2);
  const columns = await panel.locator(".allocation-fields").first().evaluate((element) => getComputedStyle(element).gridTemplateColumns.split(" ").length);
  expect(columns).toBe(1);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(430);
});
