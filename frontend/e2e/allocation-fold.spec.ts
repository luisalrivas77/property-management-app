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

  await row.getByLabel("Kategorie").selectOption({ label: "Sonstige Lebensmittel" });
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
  await row.getByLabel("Kategorie").selectOption({ label: "Kosten der Immobilie, privat bezahlt" });
  await expect(row.getByLabel("Immobilie", { exact: true })).toBeVisible();
  await expect(fold).toHaveCount(0);
  await row.getByLabel("Immobilie", { exact: true }).selectOption({ label: "Wohnung Muster" });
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
