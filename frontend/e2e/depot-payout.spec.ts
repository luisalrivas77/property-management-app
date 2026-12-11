// „Aus eigenem Depot ausgezahlt“ (phase 10 §7.48, D646): a bank credit naming an IBAN no account
// holds, on a private current account, while the household has depots. The panel shows the quiet
// button the server offers (depot_payout_offer); it opens „Aus welchem Depot?“ with the depots by
// provider; a tap books the line as a transfer in from that depot and teaches the IBAN to every
// depot of its provider. The account is a private one with the anonymised camt sample (as
// e2e/allocation-fold.spec.ts); the API runs without its worker, so every line waits as „Nicht
// zugeordnet“. Invented names only. With HAUSBUCH_SHOTS_DIR set, the button and the chooser are
// photographed there, phone and computer, light and dark.
import { readFileSync } from "node:fs";
import path from "node:path";

import type { Locator, Page } from "@playwright/test";

import type { components } from "../src/api/types";
import { apiCall, expect, test } from "./support";

type Transaction = components["schemas"]["Transaction"];
type Account = components["schemas"]["Account"];
type Allocations = components["schemas"]["TransactionAllocations"];

const SAMPLE_ZIP = path.resolve(import.meta.dirname, "..", "..", "backend", "tests", "fixtures", "phase2", "bank_samples", "camt052.zip");

/** A private account with the sample's lines and four depots; returns a credit naming an IBAN. */
async function household(page: Page): Promise<{ line: Transaction; depots: Record<string, string> }> {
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
  const depots: Record<string, string> = {};
  for (const [label, provider] of [
    ["Altersvorsorge", "Anbieter A"],
    ["Kinder", "Anbieter A"],
    ["Reisen", "Anbieter A"],
    ["Wertpapierdepot", "Anbieter B"],
  ] as const) {
    const depot = await apiCall<{ id: string }>(page, "POST", "/api/accounts", {
      label,
      bank: provider,
      kind: "depot",
      provider,
      purpose: "private",
      opening_balance: "0.00",
      opening_balance_on: "2026-03-31",
    });
    depots[label] = depot.id;
  }
  const lines = await apiCall<Transaction[]>(page, "GET", `/api/accounts/${account.id}/transactions`);
  const line = lines.find((t) => !t.amount.startsWith("-") && t.counterparty_iban_masked);
  if (!line) throw new Error("the sample has no credit naming an IBAN");
  return { line, depots };
}

/** The screen around `focus` after `open`, phone and computer, light and dark (no theme is
 * stored, so the page follows the emulated scheme). */
async function shots(page: Page, name: string, open: () => Promise<void>, focus: () => Locator) {
  const dir = process.env.HAUSBUCH_SHOTS_DIR;
  if (!dir) return;
  for (const [size, viewport] of [
    ["phone", { width: 390, height: 844 }],
    ["computer", { width: 1440, height: 900 }],
  ] as const) {
    await page.setViewportSize(viewport);
    for (const scheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      await open();
      await focus().scrollIntoViewIfNeeded();
      await page.screenshot({ path: path.join(dir, `${name}-${size}-${scheme}.png`) });
    }
  }
  await page.emulateMedia({ colorScheme: "light" });
  await page.setViewportSize({ width: 1280, height: 800 });
}

test("„Aus eigenem Depot ausgezahlt“ books the credit as a transfer from the chosen portfolio (§7.48)", async ({ page, signedIn }) => {
  void signedIn;
  const { line, depots } = await household(page);
  // The panel is a side panel on a computer and a dialog on a phone.
  const title = line.counterparty_name ?? line.booking_text ?? "";
  const panelOf = () => page.getByRole("complementary", { name: title }).or(page.getByRole("dialog", { name: title }));
  const openPanel = async () => {
    await page.goto(`/inbox?umsatz=${line.id}`);
    await expect(panelOf().getByRole("button", { name: "Aus eigenem Depot ausgezahlt" })).toBeVisible();
  };
  const openChooser = async () => {
    await openPanel();
    await panelOf().getByRole("button", { name: "Aus eigenem Depot ausgezahlt" }).click();
    await expect(panelOf().getByText("Aus welchem Depot?", { exact: true }).first()).toBeVisible();
  };

  await shots(page, "p748-button", openPanel, () => panelOf().getByRole("button", { name: "Aus eigenem Depot ausgezahlt" }));
  await shots(page, "p748-chooser", openChooser, () => panelOf().getByRole("button", { name: "Abbrechen" }));

  await openChooser();
  const panel = panelOf();
  // One short line; the explanation waits behind „Warum?“.
  await expect(panel.getByText("Wird als Übertrag vom gewählten Depot gebucht.")).toBeVisible();
  await expect(panel.getByText(/merkt sich die IBAN für alle Depots dieses Anbieters/)).toBeHidden();
  await expect(panel.getByText("Anbieter A", { exact: true })).toBeVisible();
  await expect(panel.getByText("Anbieter B", { exact: true })).toBeVisible();
  // „Abbrechen“ closes the chooser and the quiet button is back.
  await panel.getByRole("button", { name: "Abbrechen" }).click();
  await panel.getByRole("button", { name: "Aus eigenem Depot ausgezahlt" }).click();

  const posted = page.waitForResponse((r) => r.url().includes(`/api/transactions/${line.id}/paid-out-from-depot`));
  await panel.getByRole("button", { name: "Kinder", exact: true }).click();
  expect((await posted).status()).toBe(200);
  await expect(panel).toBeHidden(); // saved: the panel closes as after Bestätigen

  const view = await apiCall<Allocations>(page, "GET", `/api/transactions/${line.id}/allocations`);
  expect(view.allocations.map((a) => [a.category, a.status, a.method])).toEqual([["internal_transfer_in", "confirmed", "user"]]);
  expect(view.depot_payout_offer ?? null).toBeNull();
  for (const [label, id] of Object.entries(depots)) {
    const depot = await apiCall<Account>(page, "GET", `/api/accounts/${id}`);
    expect(depot.extra_ibans?.length ?? 0, label).toBe(label === "Wertpapierdepot" ? 0 : 1);
  }
});
