// The December checklist on Übersicht (docs/phases/phase-3.md D329): from 1 to 31 December,
// „Jetzt dran“ lists an invoice of a property with no payment found and a crypto purchase that
// turns free of §23 by 31 January, each with its panel and buttons; a linked proof of payment
// alone does not end the invoice's to-do (it records no cost). The world is seeded through the real API (a hand-typed
// invoice, an invented BISON export, a typed price); the browser's clock is pinned to 5 Dec
// 2026, and the page asks GET /tax/year-end for that day. Invented names, amounts and coins.
//
// HAUSBUCH_SHOTS_DIR set: each to-do and its panel at 390 px is saved there (01-… to 04-…).
import { mkdirSync } from "node:fs";
import path from "node:path";

import type { Page } from "@playwright/test";

import { openTodo, overviewTodos } from "./overviewTodos";
import { apiCall, expect, test } from "./support";

const DAY = new Date("2026-12-05T10:00:00+01:00");
const BILL_TITLE = "Rechnung über 1.250,00 €: keine Zahlung gefunden";
const COIN_TITLE = "AAA: steuerfrei verkaufbar ab 31.12.2026";
// One Buy of 0.01 AAA for 600 € on 30 Dec 2025 (free from 31 Dec 2026), after a deposit.
const BISON_EXPORT =
  "Transaction ID; Transaction type; Currency; Asset; Eur (amount); Asset (amount); Asset (market price); Fee; Date (UTC - Coordinated Universal Time)\n" +
  "6a1f2c3d-0000-4000-8000-000000000329; Deposit; Eur; ; 1000.00; ; ; 0.0000000000; 2025-12-29 09:00:00\n" +
  "6a1f2c3d-0000-4000-8000-00000000032a; Buy; Eur; Aaa; 600.00; 0.01000000; 60000.0000000000; 0; 2025-12-30 10:00:00\n";

async function shot(page: Page, name: string): Promise<void> {
  const dir = process.env.HAUSBUCH_SHOTS_DIR;
  if (!dir) return;
  mkdirSync(dir, { recursive: true });
  await page.screenshot({ path: path.join(dir, `${name}.png`) });
}

async function seed(page: Page): Promise<{ bill: string }> {
  const origin = new URL(page.url()).origin;
  const property = await apiCall<{ id: string }>(page, "POST", "/api/properties", {
    label: "Wohnung Musterstraße",
    kind: "etw",
    address: { street: "Musterstraße", house_number: "7", postal_code: "10115", city: "Berlin", country_code: "DE" },
    build_year: 1994,
    notarized_on: "2024-03-15",
    purchase_date: "2024-05-01",
    purchase_price: "289000.00",
  });
  const upload = await page.request.post("/api/documents", {
    multipart: { file: { name: "Rechnung.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4\n% Rechnung Bad D329\n%%EOF\n") } },
    headers: { Origin: origin },
  });
  expect(upload.status()).toBe(201);
  const bill = ((await upload.json()) as { id: string }).id;
  await apiCall(page, "PUT", `/api/documents/${bill}/typing`, {
    typing: { type: "invoice", title: "Rechnung Badreparatur", document_date: "2026-11-20" },
    fields: { amount_total: "1250.00", counterparty: "Muster Sanitär GmbH" },
    shown_version: 0,
  });
  await apiCall(page, "POST", `/api/documents/${bill}/links`, { target_type: "property", target_id: property.id });

  const exchange = await apiCall<{ id: string }>(page, "POST", "/api/accounts", {
    label: "Testbörse",
    bank: "BISON",
    kind: "exchange",
    provider: "BISON",
    opening_balance: "0.00",
    opening_balance_on: "2025-12-01",
  });
  const imported = await page.request.post(`/api/accounts/${exchange.id}/movement-imports`, {
    multipart: { file: { name: "export.csv", mimeType: "text/csv", buffer: Buffer.from(BISON_EXPORT) } },
    headers: { Origin: origin },
  });
  expect(imported.status()).toBe(201);
  const tab = await apiCall<{ by_asset: { asset_id: string; symbol: string | null }[] }>(page, "GET", "/api/holdings/crypto?on=2026-12-05");
  const aaa = tab.by_asset.find((row) => row.symbol === "AAA");
  expect(aaa).toBeTruthy();
  await apiCall(page, "POST", `/api/assets/${aaa?.asset_id}/prices`, { on: "2026-12-05", price_eur: "80000.00" });
  return { bill };
}

test("in December „Jetzt dran“ lists the unpaid invoice and the coin turning tax-free", async ({ page, signedIn }) => {
  void signedIn;
  await page.clock.setFixedTime(DAY);
  const { bill } = await seed(page);
  await page.setViewportSize({ width: 390, height: 844 });

  await page.goto("/");
  // The page runs on the pinned day (so the case holds in any month), not on the box's clock.
  expect(await page.evaluate(() => Date.now())).toBe(DAY.getTime());
  // The card itself: the December items come first among its three rows.
  const card = page.getByRole("region", { name: "Jetzt dran" });
  await expect(card.getByRole("listitem").first()).toContainText(BILL_TITLE);
  await expect(card.getByRole("listitem").nth(1)).toContainText(COIN_TITLE);
  if (process.env.HAUSBUCH_SHOTS_DIR) await card.screenshot({ path: path.join(process.env.HAUSBUCH_SHOTS_DIR, "00-karte.png") });
  const todos = await overviewTodos(page);
  const billRow = todos.getByRole("listitem").filter({ hasText: BILL_TITLE });
  await expect(billRow).toContainText("Wohnung Musterstraße");
  const coinRow = todos.getByRole("listitem").filter({ hasText: COIN_TITLE });
  await expect(coinRow).toContainText("0,01 AAA · heute 800,00 €");
  await shot(page, "01-jetzt-dran");

  const billPanel = await openTodo(page, billRow, BILL_TITLE);
  await expect(billPanel).toContainText("Zur Rechnung von Muster Sanitär GmbH vom 20.11.2026 findet das Hausbuch keine Zahlung.");
  await expect(billPanel).toContainText("bis 31.12.2026 gebucht, zählt sie für 2026, später für 2027");
  await expect(billPanel.getByRole("link", { name: "Rechnung öffnen" })).toHaveAttribute("href", `#d-dokument-${bill}`);
  await expect(billPanel.getByRole("link", { name: "Zu prüfen öffnen" })).toHaveAttribute("href", "/inbox");
  await shot(page, "02-rechnung-panel");

  await page.goto("/");
  const again = await overviewTodos(page);
  const coinPanel = await openTodo(page, again.getByRole("listitem").filter({ hasText: COIN_TITLE }), COIN_TITLE);
  await expect(coinPanel).toContainText("0,01 AAA, gekauft am 30.12.2025, sind ab 31.12.2026 länger als ein Jahr gehalten.");
  await expect(coinPanel).toContainText("§ 23 Abs. 1 S. 1 Nr. 2 EStG");
  await expect(coinPanel.getByRole("link", { name: "Krypto öffnen" })).toHaveAttribute("href", /\/assets\?tab=krypto#d-coin-all~/);
  await shot(page, "03-krypto-panel");

  // A payment proof linked to the invoice records no cost, so the to-do stays (D329 amended
  // 5 Dec 2026); the panel offers no proof upload and names the invoice's own way instead.
  const proof = await page.request.post("/api/documents", {
    multipart: {
      file: { name: "Ueberweisung.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4\n% Ueberweisung D329\n%%EOF\n") },
      proof_for: bill,
    },
    headers: { Origin: new URL(page.url()).origin },
  });
  expect(proof.status()).toBe(201);
  await page.goto("/");
  const after = await overviewTodos(page);
  const still = await openTodo(page, after.getByRole("listitem").filter({ hasText: BILL_TITLE }), BILL_TITLE);
  await expect(still).toContainText("im Vorschlag „Von einem anderen Konto bezahlt“ mit „Übernehmen“ speichern");
  await expect(still.getByRole("button", { name: "Zahlungsnachweis hochladen" })).toHaveCount(0);
  await shot(page, "04-nach-nachweis");
});
