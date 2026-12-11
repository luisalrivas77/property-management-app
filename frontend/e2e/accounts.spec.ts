// Konten and the statement import (docs/phases/phase-2.md §7, §14 step 3): the anonymised
// Sparkasse samples (backend/tests/fixtures/phase2/bank_samples/) hold the same 22 bookings,
// from 0,00 on 31.03.2026 to -3.028,51 on 06.11.2026, as a camt.052 ZIP and as a CSV-CAMT.
import { readFile } from "node:fs/promises";
import path from "node:path";

import type { Page } from "@playwright/test";

import { apiCall, expect, navigateTo, test } from "./support";

const SAMPLES = path.resolve(import.meta.dirname, "..", "..", "backend", "tests", "fixtures", "phase2", "bank_samples");
const ZIP = path.join(SAMPLES, "camt052.zip");
const CSV = path.join(SAMPLES, "csv_camt.csv");
const SAMPLE_IBAN = "DE50100000000000000001";

async function createAccountViaApi(page: Page): Promise<string> {
  const account = await apiCall<{ id: string }>(page, "POST", "/api/accounts", {
    label: "Mietkonto",
    bank: "Sparkasse",
    iban: SAMPLE_IBAN,
    opening_balance: "0.00",
    opening_balance_on: "2026-03-31",
  });
  return account.id;
}

test("a camt ZIP imports reconciled, a second upload adds nothing, Umsätze by month", async ({ page, signedIn }) => {
  void signedIn;
  await navigateTo(page, "Konten");
  await expect(page.getByRole("heading", { name: "Konten" })).toBeVisible();
  await page.getByRole("link", { name: "Konto anlegen" }).click();
  // The kind first (Girokonto is chosen), then the details (phase 10 §7.36, frames 24–25).
  await page.getByRole("button", { name: "Weiter" }).click();
  await page.getByLabel("Bezeichnung").fill("Mietkonto");
  await page.getByLabel("Bank", { exact: true }).fill("Sparkasse");
  await page.getByLabel("IBAN").fill(SAMPLE_IBAN);
  await page.getByLabel("Anfangssaldo (€)").fill("0,00");
  await page.getByLabel("Anfangssaldo am").fill("2026-03-31");
  await page.getByRole("button", { name: "Konto anlegen" }).click();
  await expect(page.getByRole("heading", { name: "Mietkonto" })).toBeVisible();
  // Masked: the API never returns the full IBAN.
  await expect(page.getByText("DE50 **** 0001").first()).toBeVisible();
  await expect(page.getByText(SAMPLE_IBAN)).toHaveCount(0);

  await page.getByLabel("Kontoauszug hochladen").setInputFiles(ZIP);
  await expect(page.getByRole("status").filter({ hasText: "Importiert: camt052.zip" })).toContainText("22 neue Umsätze · abgestimmt");
  // The statement is a row of the card „Importierte Kontoauszüge“ (phase 10 §7.36, frame 10).
  const row = page.locator(".k-row").filter({ hasText: "camt052.zip" });
  await expect(row).toContainText("01.04.2026 – 06.11.2026");
  await expect(row).toContainText("-3.028,51 €");
  await expect(row.getByText("abgestimmt", { exact: true })).toBeVisible();
  await row.click();
  // Balances come from the file: its panel offers no closing balance to enter.
  await expect(page.getByRole("complementary", { name: "Kontoauszug" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Abstimmen" })).toHaveCount(0);

  // The same bytes again: 200 with the existing import.
  await page.getByLabel("Kontoauszug hochladen").setInputFiles(ZIP);
  await expect(page.getByRole("status").filter({ hasText: "Bereits importiert: camt052.zip" })).toBeVisible();
  await expect(page.locator("a.k-row").filter({ hasText: "camt052.zip" })).toHaveCount(1);

  // Konten › Umsätze (phase 10 D269) opens on the newest month with lines: November's five,
  // grouped by day, under the month card the server computes.
  await page.getByRole("navigation", { name: "Bereiche" }).getByRole("link", { name: "Umsätze" }).click();
  await expect(page.getByRole("heading", { name: "Mietkonto", level: 1 })).toBeVisible();
  await expect(page.getByRole("button", { name: "Alle 5" })).toBeVisible();
  const card = page.getByRole("region", { name: "November 2026" });
  await expect(card).toContainText("-257,33 €"); // the month's net, computed by the API
  await expect(card).toContainText("+1.287,84 € rein · -1.545,17 € raus");
  await expect(card).toContainText("-3.028,51 €"); // the balance at the end of the month
  // Another month by the month field; October holds six lines.
  await page.getByLabel("Monat").selectOption("2026-10");
  await expect(page).toHaveURL(/monat=2026-10/);
  await expect(page.getByRole("button", { name: "Alle 6" })).toBeVisible();
  // A booking-date range (Planung's links) lists every line in it, without the month card.
  const linesPath = new URL(page.url()).pathname;
  await page.goto(`${linesPath}?tab=umsaetze&von=2026-04-01&bis=2026-11-30`);
  await expect(page.getByText(/^Nur die Umsätze vom 01\.04\.2026 bis 30\.11\.2026\./)).toBeVisible();
  await expect(page.getByRole("button", { name: "Alle 22" })).toBeVisible();
  await page.getByRole("link", { name: "Alle Umsätze anzeigen" }).click();
  await expect(page.getByRole("button", { name: "Alle 5" })).toBeVisible();
  // A future month is never shown; typed into the address it falls back to the newest month.
  await page.goto(`${linesPath}?tab=umsaetze&monat=2099-01`);
  await expect(page.getByRole("button", { name: "Alle 5" })).toBeVisible();

  // Konten (phase 10 D279) lists one kind of account at a time: the one bank account under
  // „Bank“, its stored closing balance, and a tap opens it in the detail panel.
  await page.goto("/accounts");
  const kinds = page.getByRole("navigation", { name: "Kontoarten" });
  await expect(kinds.getByRole("link", { name: "Bank 1" })).toHaveAttribute("aria-current", "page");
  await expect(kinds.getByRole("link")).toHaveCount(1); // no other kind is held
  // The tab's total as the net worth sums it today (§7.6 Konten (2)), its count under it.
  await expect(page.locator(".kind-total")).toHaveText("-3.028,51 €");
  await expect(page.getByText("1 Konto · heute", { exact: true })).toBeVisible();
  const account = page.getByRole("link").filter({ hasText: "Mietkonto" });
  await expect(account).toContainText("-3.028,51 €");
  await account.click();
  const accountPanel = page.getByRole("complementary", { name: "Mietkonto" });
  await expect(accountPanel.getByRole("link", { name: /^Umsätze/ })).toHaveAttribute("href", `${linesPath}?tab=umsaetze`);
  await expect(accountPanel.getByRole("link", { name: "Eigentümer", exact: true })).toBeVisible();
});

test("a CSV labelled as Excel (Windows) imports, waits for its balance, then reconciles", async ({ page, signedIn }) => {
  void signedIn;
  const accountId = await createAccountViaApi(page);
  await page.goto(`/accounts/${accountId}`);

  const uploaded = page.waitForResponse((r) => r.url().endsWith(`/api/accounts/${accountId}/imports`) && r.request().method() === "POST");
  await page.getByLabel("Kontoauszug hochladen").setInputFiles({
    name: "Umsaetze.csv",
    mimeType: "application/vnd.ms-excel",
    buffer: await readFile(CSV),
  });
  expect((await uploaded).status()).toBe(201);
  const row = page.locator(".k-row").filter({ hasText: "Umsaetze.csv" });
  await expect(row.getByText("Saldo fehlt", { exact: true })).toBeVisible();

  // The closing balance is entered in the statement's panel (frame 13): its form is the first card.
  await row.click();
  const panel = page.getByRole("complementary", { name: "Kontoauszug" });
  await panel.getByLabel("Endsaldo laut Online-Banking (€)").fill("-3.028,50");
  await panel.getByRole("button", { name: "Abstimmen" }).click();
  await expect(row.getByText("nicht abgestimmt", { exact: true })).toBeVisible();
  await expect(panel).toContainText("Endsaldo laut Bank");
  await expect(panel).toContainText("-3.028,50 €");
  await expect(panel).toContainText("-3.028,51 €");

  await panel.getByLabel("Endsaldo laut Online-Banking (€)").fill("-3.028,51");
  await panel.getByRole("button", { name: "Abstimmen" }).click();
  await expect(row.getByText("abgestimmt", { exact: true })).toBeVisible();
});

test("the same payments in CSV and camt become possible duplicates to merge", async ({ page, signedIn }) => {
  void signedIn;
  const accountId = await createAccountViaApi(page);
  await page.goto(`/accounts/${accountId}`);
  await page.getByLabel("Kontoauszug hochladen").setInputFiles(CSV);
  await expect(page.locator(".k-row").filter({ hasText: "csv_camt.csv" })).toBeVisible();
  await page.getByLabel("Kontoauszug hochladen").setInputFiles(ZIP);
  await expect(page.locator(".k-row").filter({ hasText: "camt052.zip" }).getByText("nicht abgestimmt", { exact: true })).toBeVisible();

  // 19 of the 22 lines pair across formats; the 3 Rechnungsabschluss lines name no counterparty in camt.
  const tab = page.getByRole("navigation", { name: "Bereiche" }).getByRole("link", { name: /Doppelbuchungen/ });
  await expect(tab).toHaveText("Doppelbuchungen (19)");
  await tab.click();
  const merge = page.getByRole("button", { name: "Zusammenführen" });
  await expect(merge).toHaveCount(19);
  await merge.first().click();
  await expect(tab).toHaveText("Doppelbuchungen (18)");
  await expect(page.getByText("1 bereits entschieden")).toBeVisible();

  // Every line of both files, April to November, by a booking-date range.
  await page.goto(`${new URL(page.url()).pathname}?tab=umsaetze&von=2026-04-01&bis=2026-11-30`);
  await expect(page.getByRole("button", { name: "Alle 44" })).toBeVisible();
  await expect(page.getByText("Doppelbuchung, zählt nicht")).toHaveCount(1);
});

test("a depot's form shows „Anbieter“ and saves it (§7.49)", async ({ page, signedIn }) => {
  void signedIn;
  // A depot created without a provider, as the one portfolio the payout chooser listed under
  // „Kein Anbieter“. Invented names only.
  const depot = await apiCall<{ id: string; provider: string | null }>(page, "POST", "/api/accounts", {
    label: "Portfolio Beispiel",
    bank: "Depotbank",
    kind: "depot",
    opening_balance: "0.00",
    opening_balance_on: "2026-03-31",
  });
  expect(depot.provider).toBeNull();
  await page.goto(`/accounts/${depot.id}/edit`);
  const field = page.getByLabel("Anbieter", { exact: true });
  await expect(field).toBeVisible();
  await expect(field).toHaveValue("");
  await expect(page.getByText("Optional, z. B. Quirion.")).toBeVisible();
  await field.fill("Beispielanbieter ");
  // With HAUSBUCH_SHOTS_DIR set, the form is photographed there, phone and computer.
  const dir = process.env.HAUSBUCH_SHOTS_DIR;
  if (dir) {
    for (const [size, viewport] of [
      ["phone", { width: 390, height: 844 }],
      ["computer", { width: 1440, height: 900 }],
    ] as const) {
      await page.setViewportSize(viewport);
      await field.scrollIntoViewIfNeeded();
      await page.screenshot({ path: path.join(dir, `depot-provider-${size}.png`), fullPage: true });
    }
    await page.setViewportSize({ width: 1280, height: 800 });
  }
  await page.getByRole("button", { name: "Speichern" }).click();
  await expect(page).toHaveURL(new RegExp(`/accounts/${depot.id}$`));
  const saved = await apiCall<{ provider: string | null }>(page, "GET", `/api/accounts/${depot.id}`);
  expect(saved.provider).toBe("Beispielanbieter");
  // Opened again, the field shows it.
  await page.goto(`/accounts/${depot.id}/edit`);
  await expect(page.getByLabel("Anbieter", { exact: true })).toHaveValue("Beispielanbieter");
});
