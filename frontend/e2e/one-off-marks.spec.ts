// A payment's one-off part in its detail panel on Konten › Umsätze (phase 10 §7.12 (b), §7.18
// (f), (g), (i); mockup 33a v16 frames 15–18). The account and its lines are the real API of a
// fresh workspace (a private account with the sample camt file); GET /household/one-off-marks and
// the writes are mocked, since the server's decision depends on months of spending and the AI's
// judgements. Invented figures only.
//
// - A part the app counts normally says why and offers „Als einmalig markieren“; a person's mark
//   is undone by „Doch normal zählen“ (`regular`) and „Wieder automatisch erkennen“ (`auto`).
// - A part the AI made one-off shows „automatisch erkannt“ and its reason; „Doch normal zählen“
//   writes `payee_regular` and says the payee is no longer marked; „Wieder …“ `payee_auto`.
// - The size rule's words; an everyday purchase offers nothing; several parts are named.
// - A payment with no part (income, a transfer, a rental line) shows nothing.
// - Phone width, light and dark: no sideways scroll.
import { readFileSync } from "node:fs";
import path from "node:path";

import type { Page, Route } from "@playwright/test";

import type { components } from "../src/api/types";
import { apiCall, expect, test } from "./support";

type PaymentOneOff = components["schemas"]["PaymentOneOff"];
type Posted = {
  allocation_id: string;
  answer: "one_off" | "regular" | "auto" | "payee_regular" | "payee_auto" | "subscription" | "payee_subscription";
};
type Transaction = { id: string; amount: string; booking_date: string; counterparty_name: string | null; booking_text: string | null };

const SAMPLE_ZIP = path.resolve(import.meta.dirname, "..", "..", "backend", "tests", "fixtures", "phase2", "bank_samples", "camt052.zip");
const PART_A = "00000000-0000-4000-8000-0000000000a1";
const PART_B = "00000000-0000-4000-8000-0000000000b2";

/** A private account with the sample's lines; returns its id and one debit of the sample. */
async function privateLine(page: Page): Promise<{ accountId: string; line: Transaction }> {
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
  const lines = await apiCall<Transaction[]>(page, "GET", `/api/accounts/${account.id}/transactions`);
  const line = lines.find((t) => t.amount.startsWith("-"));
  if (!line) throw new Error("the sample has no debit");
  return { accountId: account.id, line };
}

/** The parts GET serves for `line`; each POST changes the part's decision as the server would. */
async function marks(page: Page, line: Transaction, initial: PaymentOneOff[]): Promise<{ parts: PaymentOneOff[]; posted: Posted[] }> {
  const state = { parts: initial, posted: [] as Posted[] };
  const decide = (part: PaymentOneOff, answer: Posted["answer"]): PaymentOneOff => {
    const auto = part.decision.auto_one_off ?? false;
    switch (answer) {
      case "one_off":
        return { ...part, marked: true, decision: { ...part.decision, one_off: true, step: "mark" } };
      case "regular":
        return { ...part, marked: false, decision: { ...part.decision, one_off: false, step: "mark" } };
      case "payee_regular":
        return { ...part, marked: false, decision: { ...part.decision, one_off: false, step: "mark", payee_regular: true } };
      case "payee_subscription": // §7.35 (a): „Abo“, the person's series holds it now
        return { ...part, decision: { ...part.decision, one_off: false, step: "series", abo: "mark" } };
      case "subscription": // „Ja, ein Abo“: the AI's series holds it now
        return { ...part, decision: { ...part.decision, one_off: false, step: "series" } };
      default: // auto, payee_auto: back to the app's own decision
        return { ...part, marked: false, decision: { ...part.decision, one_off: auto, step: auto ? "size" : "none", payee_regular: false, abo: null } };
    }
  };
  for (const path of ["/api/household/one-off-marks", "/api/household/payee-marks", "/api/household/subscription-marks"]) {
    await page.route(
      (url) => url.pathname === path,
      async (route: Route) => {
        const request = route.request();
        if (request.method() === "GET") {
          const asked = new URL(request.url()).searchParams.get("transaction_id");
          return route.fulfill({ json: asked === line.id ? state.parts : [] });
        }
        const sent = request.postDataJSON() as Posted;
        const body = path.endsWith("subscription-marks") ? { ...sent, answer: "subscription" as const } : sent;
        state.posted.push(body);
        state.parts = state.parts.map((part) => (part.allocation_id === body.allocation_id ? decide(part, body.answer) : part));
        return route.fulfill({ status: 201, json: { allocation_id: body.allocation_id, answer: body.answer } });
      },
    );
  }
  return state;
}

function part(
  allocationId: string,
  category: PaymentOneOff["category"],
  amount: string,
  decision: Partial<PaymentOneOff["decision"]> = {},
  extra: Partial<PaymentOneOff> = {},
): PaymentOneOff {
  return {
    allocation_id: allocationId,
    category,
    amount,
    marked: false,
    decision: { one_off: false, step: "none", payee_regular: false, auto_one_off: false, size_checked: true, ...decision },
    judgement: null,
    ...extra,
  };
}

function linePath(accountId: string, line: Transaction): string {
  return `/accounts/${accountId}?tab=umsaetze&monat=${line.booking_date.slice(0, 7)}#d-umsatz-${line.id}`;
}

test("„Als einmalig markieren“ marks the payment's part, „Doch normal zählen“ and „Wieder automatisch erkennen“ undo it", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  const { accountId, line } = await privateLine(page);
  const state = await marks(page, line, [part(PART_A, "hh_restaurant", "84.20")]);

  await page.goto(linePath(accountId, line));
  const panel = page.getByRole("complementary");
  await expect(panel).toContainText("Warum nicht einmalig");
  await expect(panel).toContainText("zählt normal");
  const mark = panel.getByRole("button", { name: "Als einmalig markieren", exact: true });
  await mark.click();
  await expect(panel).toContainText("Warum einmalig");
  await expect(panel).toContainText("von euch markiert");
  expect(state.posted).toEqual([{ allocation_id: PART_A, answer: "one_off" }]);

  await panel.getByRole("button", { name: "Doch normal zählen", exact: true }).click();
  await expect(panel).toContainText("von euch auf normal gesetzt");
  await panel.getByRole("button", { name: "Wieder automatisch erkennen", exact: true }).click();
  await expect(panel).toContainText("zählt normal");
  expect(state.posted).toEqual([
    { allocation_id: PART_A, answer: "one_off" },
    { allocation_id: PART_A, answer: "regular" },
    { allocation_id: PART_A, answer: "auto" },
  ]);
});

test("a part the AI made one-off shows its reason; „Doch normal zählen“ sets its payee to normal", async ({ page, signedIn }) => {
  void signedIn;
  const { accountId, line } = await privateLine(page);
  const judgement = { kind: "one_off_purchase", interval: null, reason: "einmalige Anschaffung (Konzertkarten)", counts: true, below_minimum: false } as const;
  const state = await marks(page, line, [part(PART_A, "hh_outings", "180.00", { one_off: true, step: "ai", auto_one_off: true }, { judgement })]);

  await page.goto(linePath(accountId, line));
  const panel = page.getByRole("complementary");
  await expect(panel).toContainText("automatisch erkannt");
  await expect(panel).toContainText("Warum einmalig");
  await expect(panel).toContainText("einmalige Anschaffung (Konzertkarten)");
  await panel.getByRole("button", { name: "Doch normal zählen", exact: true }).click();
  await expect(panel.getByRole("status").filter({ hasText: "Für diesen Empfänger" })).toContainText("Für diesen Empfänger markiert die App nichts mehr automatisch.");
  expect(state.posted).toEqual([{ allocation_id: PART_A, answer: "payee_regular" }]);
  await panel.getByRole("button", { name: "Wieder automatisch erkennen", exact: true }).click();
  expect(state.posted[1]).toEqual({ allocation_id: PART_A, answer: "payee_auto" });
});

test("„Ein Abo?“: an unsure subscription offers „Ja, ein Abo“, which makes it a fixed payment", async ({ page, signedIn }) => {
  void signedIn;
  const { accountId, line } = await privateLine(page);
  const judgement = { kind: "subscription", interval: "monthly", reason: "Streamingdienst, Monatsbetrag", counts: false, below_minimum: false } as const;
  const state = await marks(page, line, [part(PART_A, "hh_streaming", "8.99", {}, { judgement })]);

  await page.goto(linePath(accountId, line));
  const panel = page.getByRole("complementary");
  await expect(panel).toContainText("Streamingdienst, Monatsbetrag");
  await panel.getByRole("button", { name: "Ja, ein Abo", exact: true }).click();
  await expect(panel).toContainText("feste Zahlung");
  await expect(panel.getByRole("button", { name: "Ja, ein Abo", exact: true })).toHaveCount(0);
  expect(state.posted).toEqual([{ allocation_id: PART_A, answer: "subscription" }]);
});

test("„Ein Abo?“ on a payment its category decided also offers „Doch normal zählen“, which ends the question", async ({ page, signedIn }) => {
  void signedIn;
  const { accountId, line } = await privateLine(page);
  const judgement = { kind: "subscription", interval: "monthly", reason: "Mobilfunkvertrag, monatlich", counts: false, below_minimum: false } as const;
  const state = await marks(page, line, [part(PART_A, "hh_mobile_phone", "15.00", { step: "category" }, { judgement })]);

  await page.goto(linePath(accountId, line));
  const panel = page.getByRole("complementary");
  await expect(panel.getByRole("button", { name: "Ja, ein Abo", exact: true })).toBeVisible();
  await panel.getByRole("button", { name: "Doch normal zählen", exact: true }).click();
  await expect.poll(() => state.posted).toEqual([{ allocation_id: PART_A, answer: "regular" }]);
});

test("a payment the size rule could not compare yet says so", async ({ page, signedIn }) => {
  void signedIn;
  const { accountId, line } = await privateLine(page);
  await marks(page, line, [part(PART_A, "hh_electronics", "400.00", { size_checked: false })]);

  await page.goto(linePath(accountId, line));
  const panel = page.getByRole("complementary");
  await expect(panel).toContainText("noch zu wenige Monate für den Größenvergleich");
  await expect(panel).not.toContainText("nicht groß genug");
});

test("the size rule, an everyday purchase and several parts; no part shows nothing", async ({ page, signedIn }) => {
  void signedIn;
  const { accountId, line } = await privateLine(page);
  const state = await marks(page, line, [part(PART_A, "hh_dental_optical", "300.00", { one_off: true, step: "size", auto_one_off: true })]);

  await page.goto(linePath(accountId, line));
  const panel = page.getByRole("complementary");
  await expect(panel).toContainText("einzelne Rechnung über 250 €, keine feste Reihe");
  await expect(panel.getByRole("button", { name: "Doch normal zählen", exact: true })).toBeVisible();

  // An everyday purchase is never one-off: it says why and offers nothing.
  state.parts = [part(PART_A, "hh_supermarket", "98.70", { step: "everyday" })];
  await page.reload();
  await expect(panel).toContainText("Alltagseinkauf, zählt nie als einmalig");
  await expect(panel.getByRole("button", { name: /einmalig markieren|normal zählen/ })).toHaveCount(0);

  // Two parts: each button names its part, and only that part is written.
  state.parts = [part(PART_A, "hh_restaurant", "40.00"), part(PART_B, "hh_clothing", "60.00", { one_off: true, step: "mark" }, { marked: true })];
  await page.reload();
  const first = panel.getByRole("button", { name: "Als einmalig markieren: Restaurant" });
  await expect(first).toBeVisible();
  await expect(panel.getByRole("button", { name: "Doch normal zählen: Kleidung & Schuhe" })).toBeVisible();
  await first.click();
  await expect(panel.getByRole("button", { name: "Doch normal zählen: Restaurant" })).toBeVisible();
  expect(state.posted).toEqual([{ allocation_id: PART_A, answer: "one_off" }]);

  // Nothing to decide: no button and no note.
  state.parts = [];
  await page.reload();
  await expect(panel.getByRole("heading").first()).toBeVisible();
  await expect(panel.getByRole("button", { name: /einmalig markieren|normal zählen/ })).toHaveCount(0);

  // Phone width, light and dark: the panel fits without a sideways scroll.
  state.parts = [part(PART_A, "hh_restaurant", "40.00"), part(PART_B, "hh_clothing", "60.00", { one_off: true, step: "mark" }, { marked: true })];
  await page.setViewportSize({ width: 390, height: 844 });
  const backgrounds: string[] = [];
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto("about:blank");
    await page.goto(linePath(accountId, line));
    const shown = page.getByRole("button", { name: "Doch normal zählen: Kleidung & Schuhe" });
    await expect(shown).toBeVisible();
    await shown.scrollIntoViewIfNeeded();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    backgrounds.push(await page.evaluate(() => getComputedStyle(document.body).backgroundColor));
    await page.screenshot({ path: test.info().outputPath(`one-off-mark-${scheme}.png`) });
  }
  expect(backgrounds[0]).not.toEqual(backgrounds[1]);
});

test("Zu prüfen's „So zählt die Zahlung“: „Abo“ marks the payee, „Wieder automatisch erkennen“ ends it (§7.35 (a))", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  const { line } = await privateLine(page);
  const state = await marks(page, line, [part(PART_A, "hh_gaming", "12.99", {}, { payee: "Spielwelt GmbH", abo_amount: null })]);

  await page.goto(`/inbox?umsatz=${line.id}`);
  // §7.35 (c) 4: the panel is titled with the payee.
  const panel = page.getByRole("complementary", { name: line.counterparty_name ?? line.booking_text ?? "" });
  const card = panel.getByRole("region", { name: "So zählt die Zahlung" });
  await expect(card.getByRole("button", { name: "Normal", exact: true })).toHaveAttribute("aria-pressed", "true");
  await card.getByRole("button", { name: "Abo", exact: true }).click();
  await expect(card.getByRole("button", { name: "Abo", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(card).toContainText("von euch markiert");
  await expect(card).toContainText("gilt für alle Zahlungen an Spielwelt GmbH");
  await card.getByRole("button", { name: "Wieder automatisch erkennen", exact: true }).click();
  await expect(card.getByRole("button", { name: "Normal", exact: true })).toHaveAttribute("aria-pressed", "true");
  expect(state.posted).toEqual([
    { allocation_id: PART_A, answer: "payee_subscription" },
    { allocation_id: PART_A, answer: "payee_auto" },
  ]);
});

test("Zu prüfen's card: „Normal“ and the undo on a part marked Einmalig under an Abo end the part's mark, never the payee's Abo", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  const { line } = await privateLine(page);
  const marked = part(PART_A, "hh_gaming", "12.99", { one_off: true, step: "mark", abo: "mark" }, { payee: "Spielwelt GmbH", marked: true });
  const state = await marks(page, line, [marked]);

  await page.goto(`/inbox?umsatz=${line.id}`);
  const card = page.getByRole("region", { name: "So zählt die Zahlung" });
  await expect(card.getByRole("button", { name: "Einmalig", exact: true })).toHaveAttribute("aria-pressed", "true");
  await card.getByRole("button", { name: "Normal", exact: true }).click();
  await expect.poll(() => state.posted).toEqual([{ allocation_id: PART_A, answer: "regular" }]);
  await card.getByRole("button", { name: "Wieder automatisch erkennen", exact: true }).click();
  await expect.poll(() => state.posted).toEqual([
    { allocation_id: PART_A, answer: "regular" },
    { allocation_id: PART_A, answer: "auto" },
  ]);
});
