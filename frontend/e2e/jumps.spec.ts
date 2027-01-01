// No tap leaves its section without a way back (phase 10 §7.58, D664/D665;
// docs/design/jump-inventory.md). Everything runs against the real API of a fresh workspace: a
// private account with the anonymised Sparkasse sample (backend/tests/fixtures/phase2/
// bank_samples, 22 bookings Apr.–Nov. 2026) booked into the household, one payment marked as
// one-off. No answer is mocked. Invented names only.
//
// - A: Monat › „Einmaliges“ › a payment opens on top of the panel, „‹ Einmaliges“ brings the
//   panel back, ✕ closes both and leaves Monat.
// - B: a panel's link to another tab (Monat › Einmaliges › „Was das für euer Ziel heißt“ to Ziel)
//   shows „‹ Zurück zu Einmaliges“, which brings Monat back scrolled as it was, with the panel.
// - C: Konten › the account's panel › „Kontoauszüge“ switches to the account page's tab with
//   „‹ Zurück zu Girokonto A“, which brings Konten back with the panel open.
//   (The brief's B, Monat's budget panel „Was mit dem Rest passiert“ › „Reserve ›“, is the old
//   budget panel, shown only for a month whose budget has no income; a real booked world never
//   reaches it, so B takes the same shape from a Monat panel that real data shows.)
// - D: a link that lands on another tab with a panel open (Reserve › „Eure Reserve“ › the
//   categories, to Monat's „Notwendiges“ panel): on the phone the sheet covers the bar, so the
//   panel's own back button names the origin and leads back to it.
// - A to-do whose link the server sends gets the bar too; a menu tap clears it, a tab tap
//   offers none.
import { readFileSync } from "node:fs";
import path from "node:path";

import type { Page } from "@playwright/test";

import { apiCall, expect, navigateTo, test } from "./support";

const SAMPLE_ZIP = path.resolve(import.meta.dirname, "..", "..", "backend", "tests", "fixtures", "phase2", "bank_samples", "camt052.zip");
const SHOTS = process.env.HAUSBUCH_JUMP_SHOTS;

type Line = { id: string; amount: string; booking_date: string; counterparty_name: string | null };
type Allocations = { allocations: { id: string }[] };

/** A private account with the sample's bookings, every one booked into the household (debits as
 * groceries, credits as salary); the first November debit is marked as one-off. */
async function world(page: Page): Promise<{ accountId: string; oneOff: Line }> {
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
  const lines = await apiCall<Line[]>(page, "GET", `/api/accounts/${account.id}/transactions`);
  for (const line of lines) {
    if (line.amount === "0.00") continue;
    await apiCall(page, "PUT", `/api/transactions/${line.id}/allocations`, {
      allocation_set: {
        transaction_id: line.id,
        allocations: [{ amount: line.amount, category: line.amount.startsWith("-") ? "hh_groceries" : "hh_salary" }],
        method: "user",
        confidence: "1.000",
      },
      learn_rule: false,
    });
  }
  const oneOff = lines.find((line) => line.booking_date.startsWith("2026-11") && line.amount.startsWith("-"));
  if (!oneOff) throw new Error("the sample has no November payment");
  const view = await apiCall<Allocations>(page, "GET", `/api/transactions/${oneOff.id}/allocations`);
  const allocationId = view.allocations[0]?.id;
  if (!allocationId) throw new Error("the payment was not booked");
  await apiCall(page, "POST", "/api/household/one-off-marks", { allocation_id: allocationId, answer: "one_off" });
  return { accountId: account.id, oneOff };
}

/** A screenshot for the review (only when HAUSBUCH_JUMP_SHOTS names a folder), once the page
 * has loaded and the sheet has finished sliding in. */
async function shot(page: Page, name: string): Promise<void> {
  if (!SHOTS) return;
  await expect(page.getByText(/^Lädt/)).toHaveCount(0, { timeout: 8000 }).catch(() => undefined);
  await page.evaluate(() => Promise.all(document.getAnimations().map((animation) => animation.finished)));
  await page.screenshot({ path: path.join(SHOTS, `${name}.png`) });
}

// Each test books the whole sample through the API first (about 25 requests).
test.describe.configure({ timeout: 180_000 });

const PHONE = { width: 430, height: 932 };
const bar = (page: Page) => page.locator(".back-bar");
const panelTitle = (page: Page) => page.locator(".detail-title");
const einmaliges = (page: Page) => page.getByRole("link", { name: /Einmaliges im Nov\./ });

test("A: a payment opens on top of Einmaliges, and „‹ Einmaliges“ brings the panel back", async ({ page, signedIn }) => {
  void signedIn;
  await page.setViewportSize(PHONE);
  const { oneOff } = await world(page);
  await page.goto("/household?monat=2026-11");
  await einmaliges(page).click();
  await expect(page).toHaveURL(/#d-einmalig-2026-11$/);
  await expect(panelTitle(page)).toHaveText("Einmaliges");

  await page.locator("dialog").getByRole("link", { name: /Partei H/ }).first().click();
  // On top: the payment's own panel; the page stays Monat, so no back bar.
  await expect(page).toHaveURL(new RegExp(`/household\\?monat=2026-11#d-zahlung-${oneOff.id}$`));
  // The panel takes the tapped row's name as its title.
  await expect(panelTitle(page)).toHaveText("Partei H");
  const euros = oneOff.amount.replace("-", "").split(".")[0] ?? "";
  await expect(page.locator("dialog").getByText(new RegExp(`${euros},`)).first()).toBeVisible();
  await expect(bar(page)).toHaveCount(0);
  await shot(page, "A-payment-on-top");

  await page.locator("dialog").getByRole("button", { name: "Einmaliges", exact: true }).click();
  await expect(page).toHaveURL(/#d-einmalig-2026-11$/);
  await expect(panelTitle(page)).toHaveText("Einmaliges");
  await shot(page, "A-back-to-einmaliges");
  await page.locator("dialog").getByRole("button", { name: "Schließen" }).click();
  await expect(page).toHaveURL(/\/household\?monat=2026-11$/);
});

test("B: a Monat panel's link to another tab gets the bar, which brings Monat back with the panel and the scroll", async ({ page, signedIn }) => {
  void signedIn;
  await page.setViewportSize(PHONE);
  await world(page);
  await page.goto("/household?monat=2026-11");
  await expect(einmaliges(page)).toBeVisible();
  await page.evaluate(() => window.scrollTo(0, 400));
  await einmaliges(page).click();
  await expect(panelTitle(page)).toHaveText("Einmaliges");
  const scrolled = await page.evaluate(() => window.scrollY);

  await page.locator("dialog").getByRole("link", { name: /Was das für euer Ziel heißt/ }).click();
  await expect(page).toHaveURL(/\/household\?tab=ziel$/);
  await expect(bar(page)).toHaveText(/Zurück zu Einmaliges/);
  await shot(page, "B-ziel-with-bar");

  await bar(page).click();
  await expect(page).toHaveURL(/\/household\?monat=2026-11#d-einmalig-2026-11$/);
  await expect(panelTitle(page)).toHaveText("Einmaliges");
  await expect(bar(page)).toHaveCount(0);
  await expect.poll(() => page.evaluate(() => window.scrollY)).toBe(scrolled);
  await shot(page, "B-back-with-panel");
  // The restored panel closes onto Monat, not onto Ziel.
  await page.locator("dialog").getByRole("button", { name: "Schließen" }).click();
  await expect(page).toHaveURL(/\/household\?monat=2026-11$/);
});

test("C: Konten › the account's panel › „Kontoauszüge“ switches tab with the bar back to the panel", async ({ page, signedIn }) => {
  void signedIn;
  await page.setViewportSize(PHONE);
  const { accountId } = await world(page);
  await page.goto("/accounts");
  await page.getByRole("link", { name: /Girokonto A/ }).click();
  await expect(page).toHaveURL(new RegExp(`#d-konto-${accountId}$`));
  await expect(panelTitle(page)).toHaveText("Girokonto A");

  await page.locator("dialog").getByRole("link", { name: /Kontoauszüge/ }).click();
  await expect(page).toHaveURL(new RegExp(`/accounts/${accountId}\\?tab=kontoauszuege$`));
  await expect(bar(page)).toHaveText(/Zurück zu Girokonto A/);
  await shot(page, "C-statements-with-bar");

  await bar(page).click();
  await expect(page).toHaveURL(new RegExp(`/accounts#d-konto-${accountId}$`));
  await expect(panelTitle(page)).toHaveText("Girokonto A");
  await shot(page, "C-back-with-panel");
});

test("a to-do whose link the server sends gets the bar; a tab or menu tap does not", async ({ page, signedIn }) => {
  void signedIn;
  await page.setViewportSize(PHONE);
  await world(page);
  const { active_year: activeYear } = await apiCall<{ years: number[]; active_year: number }>(
    page,
    "GET",
    "/api/tax/anlage-n/years",
  );
  await page.goto("/");
  // „Jetzt dran“: the wage to-do's button and its href are the server's.
  await page.getByRole("link", { name: "Bruttogehalt eintragen" }).click();
  await expect(page).toHaveURL(new RegExp(`/tax/${activeYear}\\?tab=angaben`));
  await expect(bar(page)).toHaveText(/Zurück zu Übersicht/);
  await shot(page, "todo-with-bar");
  await bar(page).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole("heading", { name: "Übersicht" })).toBeVisible();
  await expect(bar(page)).toHaveCount(0);

  // A menu tap while the bar shows starts afresh: no bar in the next section.
  await page.getByRole("link", { name: "Bruttogehalt eintragen" }).click();
  await expect(bar(page)).toHaveText(/Zurück zu Übersicht/);
  await navigateTo(page, "Konten");
  await expect(page).toHaveURL(/\/accounts/);
  await expect(bar(page)).toHaveCount(0);

  // The page's own tabs are not a jump.
  await page.goto("/household?monat=2026-11");
  await page.getByRole("link", { name: "Reserve", exact: true }).click();
  await expect(page).toHaveURL(/tab=reserve/);
  await expect(bar(page)).toHaveCount(0);
});

test("D: a jump that lands with a panel open leads back from the panel's own back button", async ({ page, signedIn }) => {
  void signedIn;
  await page.setViewportSize(PHONE);
  await world(page);
  await page.goto("/household?tab=reserve");
  await page.getByRole("link", { name: /Eure Reserve/ }).click();
  await expect(page).toHaveURL(/\/household\?tab=reserve#d-reserve-reserve$/);
  await expect(panelTitle(page)).toHaveText("Eure Reserve");

  await page.locator("dialog").getByRole("link", { name: /Die Kategorien und ihre Umsätze/ }).click();
  await expect(page).toHaveURL(/\/household#d-budget-need$/);
  const back = page.locator("dialog .detail-back");
  await expect(back).toHaveText(/Eure Reserve/);
  await shot(page, "D-landed-panel-back");
  await back.click();
  await expect(page).toHaveURL(/\/household\?tab=reserve#d-reserve-reserve$/);
  await expect(panelTitle(page)).toHaveText("Eure Reserve");
});

