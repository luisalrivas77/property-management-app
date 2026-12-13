// A payment's one-off part in its detail panel on Konten › Umsätze (phase 10 §7.12 (b), §7.18
// (f), (g), (i)): since §7.55 4 (D661, mockup 33a v17 frame 17.6k) the card „So zählt die Zahlung“
// as in Zu prüfen, in place of the plain block of 33a v16 frames 15–18. The account and its lines
// are the real API of a fresh workspace (a private account with the sample camt file); GET
// /household/one-off-marks and the writes are mocked, since the server's decision depends on
// months of spending and the AI's judgements. Invented figures only.
//
// - „Einmalig“ marks a part; „Normal“ (`regular`) and „Wieder automatisch erkennen“ (`auto`) undo
//   it; a part the AI made one-off: „Normal“ writes `payee_regular`, the undo `payee_auto`.
// - „Abo oder Vertrag“ marks the payee (`payee_subscription`), what „Ja, ein Abo“ did.
// - The payee's name: the AI's „Übernehmen“, „Name ändern“ (§7.55 3, D660).
// - Several parts, each its card; a payment not booked yet holds its answer; phone width, light and dark.
// - Zu prüfen's card as before.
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
        return { ...part, marked: false, decision: { ...part.decision, one_off: false, step: "payee", payee_regular: true } };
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

/** The payment panel on Konten › Umsätze, the side column at this width. */
function linePanel(page: Page) {
  return page.getByRole("complementary");
}

test("Konten's payment panel has „So zählt die Zahlung“: „Einmalig“ marks the part, „Normal“ and „Wieder automatisch erkennen“ undo it (§7.55 4, frame 17.6k)", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  const { accountId, line } = await privateLine(page);
  const state = await marks(page, line, [part(PART_A, "hh_restaurant", "84.20")]);

  await page.goto(linePath(accountId, line));
  const card = linePanel(page).getByRole("region", { name: "So zählt die Zahlung" });
  await expect(card.getByRole("button", { name: "Normal", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(card.getByRole("button", { name: "Abo oder Vertrag", exact: true })).toBeVisible();
  // frame 17.6: three separate buttons, no line under them
  await expect(card.locator("p.zp-line")).toHaveCount(0);
  await card.getByRole("button", { name: "Einmalig", exact: true }).click();
  await expect(card.getByRole("button", { name: "Einmalig", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(card).toContainText("von euch markiert");
  await card.getByRole("button", { name: "Normal", exact: true }).click();
  await expect(card.getByRole("button", { name: "Normal", exact: true })).toHaveAttribute("aria-pressed", "true");
  await card.getByRole("button", { name: "Wieder automatisch erkennen", exact: true }).click();
  await expect.poll(() => state.posted).toEqual([
    { allocation_id: PART_A, answer: "one_off" },
    { allocation_id: PART_A, answer: "regular" },
    { allocation_id: PART_A, answer: "auto" },
  ]);
  // the plain one-off block of before is gone
  await expect(linePanel(page).getByRole("button", { name: /einmalig markieren/ })).toHaveCount(0);
});

test("a part the AI made one-off: „Normal“ sets its payee to normal, „Wieder automatisch erkennen“ ends that", async ({ page, signedIn }) => {
  void signedIn;
  const { accountId, line } = await privateLine(page);
  const judgement = { kind: "one_off_purchase", interval: null, reason: "einmalige Anschaffung (Konzertkarten)", counts: true, below_minimum: false } as const;
  const state = await marks(page, line, [part(PART_A, "hh_outings", "180.00", { one_off: true, step: "ai", auto_one_off: true }, { judgement })]);

  await page.goto(linePath(accountId, line));
  const card = linePanel(page).getByRole("region", { name: "So zählt die Zahlung" });
  await expect(card.getByRole("button", { name: "Einmalig", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(card).toContainText("automatisch erkannt");
  // why the app counts it so stays readable on the buttons (their group's title)
  await expect(card.locator(".zp-kind-seg")).toHaveAttribute("title", "einmalige Anschaffung (Konzertkarten)");
  await card.getByRole("button", { name: "Normal", exact: true }).click();
  await expect.poll(() => state.posted).toEqual([{ allocation_id: PART_A, answer: "payee_regular" }]);
  await card.getByRole("button", { name: "Wieder automatisch erkennen", exact: true }).click();
  await expect.poll(() => state.posted[1]).toEqual({ allocation_id: PART_A, answer: "payee_auto" });
});

test("an unsure subscription on Konten: „Abo oder Vertrag“ marks its payee (what „Ja, ein Abo“ did)", async ({ page, signedIn }) => {
  void signedIn;
  const { accountId, line } = await privateLine(page);
  const judgement = { kind: "subscription", interval: "monthly", reason: "Streamingdienst, Monatsbetrag", counts: false, below_minimum: false } as const;
  const state = await marks(page, line, [part(PART_A, "hh_streaming", "8.99", {}, { judgement, payee: "Videodienst Beispiel" })]);

  await page.goto(linePath(accountId, line));
  const card = linePanel(page).getByRole("region", { name: "So zählt die Zahlung" });
  await expect(card).toContainText("noch offen");
  await card.getByRole("button", { name: "Abo oder Vertrag", exact: true }).click();
  await expect(card.getByRole("button", { name: "Abo oder Vertrag", exact: true })).toHaveAttribute("aria-pressed", "true");
  expect(state.posted).toEqual([{ allocation_id: PART_A, answer: "payee_subscription" }]);
});

test("the payment panel names its payee: the AI's name „Übernehmen“, „Name ändern“ (§7.55 3, D660)", async ({ page, signedIn }) => {
  void signedIn;
  const { accountId, line } = await privateLine(page);
  await marks(page, line, [part(PART_A, "hh_gaming", "59.99", {}, { payee: "MICROSOFT*XBOX STORE", name: "Xbox Store", name_source: "ai" })]);
  const names: unknown[] = [];
  await page.route(
    (url) => url.pathname === "/api/household/payee-names",
    (route: Route) => {
      names.push(route.request().postDataJSON());
      return route.fulfill({ status: 201, json: { key: "k", name: "Xbox", name_source: "person" } });
    },
  );

  await page.goto(linePath(accountId, line));
  const card = linePanel(page).getByRole("region", { name: "Name" });
  await expect(card.getByTestId("payee-name")).toHaveText("Vorschlag: Xbox Store");
  await expect(card.getByText("Auf dem Kontoauszug: MICROSOFT*XBOX STORE")).toBeVisible();
  await card.getByRole("button", { name: "Übernehmen" }).click();
  await expect.poll(() => names).toEqual([{ allocation_id: PART_A, name: "Xbox Store" }]);
  await card.getByRole("button", { name: "Name ändern" }).click();
  await card.getByRole("textbox", { name: "Name" }).fill("Xbox");
  await card.getByRole("button", { name: "Speichern" }).click();
  await expect.poll(() => names.length).toBe(2);
  expect(names[1]).toEqual({ allocation_id: PART_A, name: "Xbox" });
});

test("several parts each get their card; a payment not booked yet holds its answer; phone width, light and dark", async ({ page, signedIn }) => {
  void signedIn;
  const { accountId, line } = await privateLine(page);
  const two = [part(PART_A, "hh_restaurant", "40.00"), part(PART_B, "hh_clothing", "60.00", { one_off: true, step: "mark" }, { marked: true })];
  const state = await marks(page, line, two);

  await page.goto(linePath(accountId, line));
  const panel = linePanel(page);
  const cards = panel.getByRole("region", { name: "So zählt die Zahlung" });
  await expect(cards).toHaveCount(2);
  await expect(cards.nth(0)).toContainText("Restaurant");
  await expect(cards.nth(1)).toContainText("Kleidung & Schuhe");
  await cards.nth(0).getByRole("button", { name: "Einmalig", exact: true }).click();
  await expect.poll(() => state.posted).toEqual([{ allocation_id: PART_A, answer: "one_off" }]);

  // No part yet (the payment is not booked): one card holds the answer until „Bestätigen“, as
  // in Zu prüfen, and writes nothing.
  state.parts = [];
  await page.reload();
  await expect(panel.getByRole("heading").first()).toBeVisible();
  await expect(panel.getByRole("region", { name: "So zählt die Zahlung" })).toHaveCount(1);
  await panel.getByRole("region", { name: "So zählt die Zahlung" }).getByRole("button", { name: "Einmalig", exact: true }).click();
  expect(state.posted).toEqual([{ allocation_id: PART_A, answer: "one_off" }]);

  // Phone width, light and dark: the panel fits without a sideways scroll.
  state.parts = two;
  await page.setViewportSize({ width: 390, height: 844 });
  const backgrounds: string[] = [];
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await page.goto("about:blank");
    await page.goto(linePath(accountId, line));
    const shown = page.getByRole("region", { name: /So zählt die Zahlung/ }).last();
    await expect(shown).toBeVisible();
    await shown.scrollIntoViewIfNeeded();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    backgrounds.push(await page.evaluate(() => getComputedStyle(document.body).backgroundColor));
    await page.screenshot({ path: test.info().outputPath(`payment-kind-konten-${scheme}.png`) });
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
  await card.getByRole("button", { name: "Abo oder Vertrag", exact: true }).click();
  await expect(card.getByRole("button", { name: "Abo oder Vertrag", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(card).toContainText("von euch markiert");
  // §7.55 4 (D661): no line under the buttons; the Abo's scope stays on them as their title
  await expect(card.locator(".zp-kind-seg")).toHaveAttribute("title", "gilt für alle Zahlungen an Spielwelt GmbH");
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
