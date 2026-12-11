// A business trip's payment without a booking (phase 10 §7.39, D550; mockup 35e frame 24): on a
// saved trip, „Zahlung ohne Buchung hinzufügen“ opens a small form (Betrag, Datum, Art); the
// payment shows as one row „… bar · ohne Buchung“ at once, „Speichern“ saves the trip through
// POST /return-inputs as a new row, and after a reload the trip's served deductible amount
// includes it (the server's rule computes it; the screen only shows it). Removing it and saving
// takes it out again; a tap on the row opens its small form, whose „Speichern“ and „Entfernen“
// save the trip at once. Synthetic data only.
import path from "node:path";

import { apiCall, expect, test } from "./support";

const YEAR = 2026;
const ZIP = path.resolve(import.meta.dirname, "..", "..", "backend", "tests", "fixtures", "phase2", "bank_samples", "camt052.zip");

interface Trip {
  row: { id: string; value: { costs: { kind: string; amount: string; allocation_id: string | null }[] } };
  detail: { deductible: string; other: string };
}

/** "334.00" → "334,00 €", the way the screen formats money. */
function euro(value: string): string {
  const [int = "", frac = ""] = value.replace(/^-/, "").split(".");
  return `${int.replace(/\B(?=(\d{3})+(?!\d))/g, ".")},${frac.padEnd(2, "0")} €`;
}

test("a cash payment is added to a business trip, counted by the server and removed again", async ({ page, signedIn }) => {
  void signedIn;
  const owner = await apiCall<{ id: string }>(page, "POST", "/api/owners", { full_name: "A. Muster", church_tax: false });
  await apiCall(page, "POST", "/api/income-inputs", {
    kind: "expected_gross_pay",
    tax_year: YEAR,
    owner_id: owner.id,
    value: { amount: "48000.00" },
    supersedes_id: null,
    withdrawn: false,
  });
  await apiCall(page, "POST", "/api/return-inputs", {
    owner_id: owner.id,
    kind: "business_trip",
    tax_year: YEAR,
    value: {
      label: "Messe Hamburg",
      reimbursement: "none",
      first_day: "2026-09-11",
      last_day: "2026-09-12",
      costs: [{ kind: "fare", amount: "62.00", paid_on: "2026-09-11" }],
    },
  });
  const trips = async () =>
    (await apiCall<{ trips: Trip[] }>(page, "GET", `/api/business-trips?tax_year=${YEAR}`)).trips;
  const [before] = await trips();
  if (!before) throw new Error("the trip was not saved");

  await page.goto(`/tax/${YEAR}?tab=anlage-n&eigentuemer=${owner.id}`);
  await page.getByRole("link", { name: "Dienstreisen" }).click();
  await page.getByRole("link", { name: /Messe Hamburg/ }).click();
  const payments = page.getByRole("group", { name: "Zahlungen" });
  await expect(payments).toBeVisible();

  // The small form: amount, date, kind; „Hinzufügen“ puts the row in the list at once.
  await page.getByRole("button", { name: "+ Zahlung ohne Buchung hinzufügen" }).click();
  const form = page.getByRole("group", { name: "Zahlung ohne Buchung" });
  await form.getByLabel("Betrag").fill("24,00");
  await form.getByLabel("Datum").fill("2026-09-12");
  await form.getByRole("radio", { name: "Sonstiges" }).click();
  await form.getByRole("button", { name: "Hinzufügen" }).click();
  await expect(form).toBeHidden();
  await expect(payments).toContainText("Sonstiges · 12.09. · bar · ohne Buchung");
  // One compact row (frame 24): no field shown until the row is tapped.
  await expect(payments.getByRole("button", { name: "Sonstiges · 12.09. · bar · ohne Buchung 24,00 € ändern" })).toBeVisible();
  await expect(payments.getByRole("textbox")).toHaveCount(0);
  await expect(payments.locator("select")).toHaveCount(0);

  // „Speichern“ writes a new row; the server's figures include the payment.
  const saved = page.waitForResponse((r) => r.url().endsWith("/api/return-inputs") && r.request().method() === "POST");
  await page.getByRole("button", { name: "Speichern" }).click();
  expect((await saved).status()).toBe(201);
  await expect.poll(async () => (await trips())[0]?.row.id).not.toBe(before.row.id);
  const [after] = await trips();
  if (!after) throw new Error("the trip is gone");
  expect(after.row.value.costs).toHaveLength(2);
  expect(after.row.value.costs[1]).toMatchObject({ kind: "other", amount: "24.00", allocation_id: null });
  expect(Number(after.detail.other)).toBe(24);
  expect(Number(after.detail.deductible) - Number(before.detail.deductible)).toBeCloseTo(24, 2);

  // After a reload the trip shows the server's deductible amount and the cash row.
  await page.reload();
  await page.goto(`/tax/${YEAR}?tab=anlage-n&eigentuemer=${owner.id}`);
  await page.getByRole("link", { name: "Dienstreisen" }).click();
  await page.getByRole("link", { name: /Messe Hamburg/ }).click();
  const calc = page.getByRole("table", { name: "So gerechnet" });
  await expect(calc).toContainText(euro(after.detail.deductible));
  await expect(page.getByRole("group", { name: "Zahlungen" })).toContainText("bar · ohne Buchung");

  // A tap on the row opens its small form; its „Speichern“ saves the trip at once, a new row
  // version the server counts.
  const row = page.getByRole("button", { name: /^Sonstiges · 12\.09\. · bar · ohne Buchung .* ändern$/ });
  await row.click();
  const edit = page.getByRole("group", { name: "Sonstiges · 12.09. · bar · ohne Buchung" });
  await expect(edit.getByLabel("Betrag")).toHaveValue("24,00");
  await edit.getByLabel("Betrag").fill("30,00");
  const edited = page.waitForResponse((r) => r.url().endsWith("/api/return-inputs") && r.request().method() === "POST");
  await edit.getByRole("button", { name: "Speichern" }).click();
  expect((await edited).status()).toBe(201);
  await expect.poll(async () => Number((await trips())[0]?.detail.other)).toBe(30);

  // „Entfernen“ in the same form takes it out and saves the trip again.
  await page.getByRole("button", { name: /^Sonstiges · 12\.09\. · bar · ohne Buchung .* ändern$/ }).click();
  const again = page.waitForResponse((r) => r.url().endsWith("/api/return-inputs") && r.request().method() === "POST");
  await page.getByRole("group", { name: "Sonstiges · 12.09. · bar · ohne Buchung" }).getByRole("button", { name: "Entfernen" }).click();
  expect((await again).status()).toBe(201);
  await expect(page.getByRole("group", { name: "Zahlungen" })).not.toContainText("Sonstiges · 12.09.");
  await expect.poll(async () => Number((await trips())[0]?.detail.other)).toBe(0);
  expect(Number((await trips())[0]?.detail.deductible)).toBe(Number(before.detail.deductible));
});

// §7.45 3: Enter in the small forms runs their own button, never the trip's „Speichern“. Before,
// Enter in „Betrag“ submitted the whole trip without the typed payment.
test("Enter in a cash payment's fields adds or saves that payment, never the trip", async ({ page, signedIn }) => {
  void signedIn;
  const owner = await apiCall<{ id: string }>(page, "POST", "/api/owners", { full_name: "B. Muster", church_tax: false });
  await apiCall(page, "POST", "/api/income-inputs", {
    kind: "expected_gross_pay",
    tax_year: YEAR,
    owner_id: owner.id,
    value: { amount: "48000.00" },
    supersedes_id: null,
    withdrawn: false,
  });
  await apiCall(page, "POST", "/api/return-inputs", {
    owner_id: owner.id,
    kind: "business_trip",
    tax_year: YEAR,
    value: {
      label: "Kundentermin Bremen",
      reimbursement: "none",
      first_day: "2026-10-05",
      last_day: "2026-10-05",
      costs: [{ kind: "fare", amount: "40.00", paid_on: "2026-10-05" }],
    },
  });
  let posts = 0;
  page.on("request", (request) => {
    if (request.url().endsWith("/api/return-inputs") && request.method() === "POST") posts += 1;
  });
  const trips = async () =>
    (await apiCall<{ trips: Trip[] }>(page, "GET", `/api/business-trips?tax_year=${YEAR}`)).trips;

  await page.goto(`/tax/${YEAR}?tab=anlage-n&eigentuemer=${owner.id}`);
  await page.getByRole("link", { name: "Dienstreisen" }).click();
  await page.getByRole("link", { name: /Kundentermin Bremen/ }).click();
  const payments = page.getByRole("group", { name: "Zahlungen" });
  await expect(payments).toBeVisible();

  // Enter in „Betrag“ adds the payment to the list; nothing is posted, and the row says it counts
  // once the trip is saved.
  await page.getByRole("button", { name: "+ Zahlung ohne Buchung hinzufügen" }).click();
  const form = page.getByRole("group", { name: "Zahlung ohne Buchung" });
  await form.getByLabel("Betrag").fill("18,50");
  await form.getByLabel("Betrag").press("Enter");
  await expect(form).toBeHidden();
  const added = payments.getByRole("button", { name: /bar · ohne Buchung 18,50 € ändern$/ });
  await expect(added).toBeVisible();
  await expect(payments.getByText("Bar bezahlt oder nie über ein Konto: zählt nach dem Speichern mit.")).toBeVisible();
  await page.waitForTimeout(500);
  expect(posts).toBe(0);

  // Enter in the row's own „Betrag“ saves that change (a saved trip saves with it at once).
  await added.click();
  const edit = payments.getByRole("group").filter({ has: page.getByLabel("Betrag") });
  await edit.getByLabel("Betrag").fill("19,00");
  const saved = page.waitForResponse((r) => r.url().endsWith("/api/return-inputs") && r.request().method() === "POST");
  await edit.getByLabel("Betrag").press("Enter");
  expect((await saved).status()).toBe(201);
  expect(posts).toBe(1);
  await expect.poll(async () => (await trips())[0]?.row.value.costs.map((c) => c.amount)).toEqual(["40.00", "19.00"]);
  // Stored now: the note is gone.
  await expect(payments.getByText("Bar bezahlt oder nie über ein Konto: zählt nach dem Speichern mit.")).toHaveCount(0);
});

// Phase 10 §7.46 (2), D629: a „Dienstreisen“ booking no trip names is a to-do of Eure Angaben's
// Werbungskosten topic („1 Dienstreise aus euren Buchungen zuordnen“), beside the other trip to-dos; its button lands on the trips card
// of the Anlage N tab, which is there even with no trip, and „+ Dienstreise“ opens an empty
// trip form. The owner has no pay source, so there is no Anlage N draft: the card is there too.
test("a booking no trip names is a to-do whose button lands on the trips card", async ({ page, signedIn }) => {
  void signedIn;
  const owner = await apiCall<{ id: string }>(page, "POST", "/api/owners", { full_name: "A. Muster", church_tax: false });
  const account = await apiCall<{ id: string }>(page, "POST", "/api/accounts", {
    label: "Girokonto",
    bank: "Sparkasse",
    iban: "DE50100000000000000001",
    purpose: "private",
    opening_balance: "0.00",
    opening_balance_on: "2026-03-31",
  });
  await apiCall(page, "POST", `/api/accounts/${account.id}/ownership`, {
    shares: [{ owner_id: owner.id, share_numerator: 1, share_denominator: 1 }],
  }, 200);
  await page.goto(`/accounts/${account.id}`);
  await page.getByLabel("Kontoauszug hochladen").setInputFiles(ZIP);
  await expect(page.getByRole("status").filter({ hasText: "Importiert: camt052.zip" })).toContainText("abgestimmt");
  const lines = await apiCall<{ id: string; amount: string }[]>(page, "GET", `/api/accounts/${account.id}/transactions`);
  const debit = lines.find((line) => line.amount.startsWith("-"));
  if (!debit) throw new Error("the sample has no payment");
  await apiCall(page, "PUT", `/api/transactions/${debit.id}/allocations`, {
    allocation_set: {
      transaction_id: debit.id,
      allocations: [{ amount: debit.amount, category: "hh_business_travel" }],
      method: "user",
      confidence: "1.000",
    },
    learn_rule: false,
  });

  await page.goto(`/tax/${YEAR}?tab=angaben&thema=work_costs`);
  const todo = page.getByText("1 Dienstreise aus euren Buchungen zuordnen");
  await expect(todo.first()).toBeVisible();
  const button = page.getByRole("link", { name: "Dienstreisen zuordnen" }).first();
  await expect(button).toHaveAttribute("href", new RegExp(`tab=anlage-n.*#tax-n-trips$`));
  // A short window, so the card starts below the fold and only the landing brings it in view.
  await page.setViewportSize({ width: 1280, height: 360 });
  await button.click();
  const card = page.locator("#tax-n-trips");
  await expect(card).toBeInViewport();
  await expect(card).toContainText("1 Reise aus den Buchungen zuzuordnen");

  // „+ Dienstreise“: an empty form; a trip paid only in cash is saved (no Anlage N draft: the
  // panel shows no sum).
  await page.setViewportSize({ width: 1280, height: 900 });
  await card.getByRole("link", { name: "+ Dienstreise" }).click();
  await page.getByLabel("Bezeichnung").fill("Kundentermin bar");
  await page.getByRole("radio", { name: "Nein" }).click();
  await page.getByRole("button", { name: "+ Zahlung ohne Buchung hinzufügen" }).click();
  const cash = page.getByRole("group", { name: "Zahlung ohne Buchung" });
  await cash.getByLabel("Betrag").fill("38,00");
  await cash.getByLabel("Datum").fill("2026-10-07");
  await cash.getByRole("button", { name: "Hinzufügen" }).click();
  const saved = page.waitForResponse((r) => r.url().endsWith("/api/return-inputs") && r.request().method() === "POST");
  await page.getByRole("button", { name: "Speichern" }).click();
  expect((await saved).status()).toBe(201);
  const trips = await apiCall<{ trips: Trip[] }>(page, "GET", `/api/business-trips?tax_year=${YEAR}`);
  expect(trips.trips).toHaveLength(1);
  expect(trips.trips[0]?.row.value.costs[0]).toMatchObject({ kind: "fare", amount: "38.00", allocation_id: null });
});


// Phase 4b §16.10 (review of PR #1043): a payment whose booking was booked away from
// „Dienstreisen“ counts nothing; the trip's form marks it „Zählt nicht mehr …“, a save that keeps
// it is refused with that same sentence (not „Speichern fehlgeschlagen.“), and unticking it saves.
test("a payment booked away from Dienstreisen is marked in the trip form and must be unticked", async ({ page, signedIn }) => {
  void signedIn;
  const gone = "Zählt nicht mehr – diese Zahlung ist keine Dienstreise mehr. Bitte abwählen.";
  const owner = await apiCall<{ id: string }>(page, "POST", "/api/owners", { full_name: "A. Muster", church_tax: false });
  await apiCall(page, "POST", "/api/income-inputs", {
    kind: "expected_gross_pay",
    tax_year: YEAR,
    owner_id: owner.id,
    value: { amount: "48000.00" },
    supersedes_id: null,
    withdrawn: false,
  });
  const account = await apiCall<{ id: string }>(page, "POST", "/api/accounts", {
    label: "Girokonto",
    bank: "Sparkasse",
    iban: "DE50100000000000000001",
    purpose: "private",
    opening_balance: "0.00",
    opening_balance_on: "2026-03-31",
  });
  await apiCall(page, "POST", `/api/accounts/${account.id}/ownership`, {
    shares: [{ owner_id: owner.id, share_numerator: 1, share_denominator: 1 }],
  }, 200);
  await page.goto(`/accounts/${account.id}`);
  await page.getByLabel("Kontoauszug hochladen").setInputFiles(ZIP);
  await expect(page.getByRole("status").filter({ hasText: "Importiert: camt052.zip" })).toContainText("abgestimmt");
  const lines = await apiCall<{ id: string; amount: string }[]>(page, "GET", `/api/accounts/${account.id}/transactions`);
  const debit = lines.find((line) => line.amount.startsWith("-"));
  if (!debit) throw new Error("the sample has no payment");
  const book = (category: string) =>
    apiCall(page, "PUT", `/api/transactions/${debit.id}/allocations`, {
      allocation_set: {
        transaction_id: debit.id,
        allocations: [{ amount: debit.amount, category }],
        method: "user",
        confidence: "1.000",
      },
      learn_rule: false,
    });
  await book("hh_business_travel");
  const { proposals } = await apiCall<{ proposals: { costs: unknown[] }[] }>(page, "GET", `/api/business-trips?tax_year=${YEAR}`);
  await apiCall(page, "POST", "/api/return-inputs", {
    owner_id: owner.id,
    kind: "business_trip",
    tax_year: YEAR,
    value: { label: "Kundentermin Bahn", reimbursement: "none", costs: proposals[0]?.costs ?? [] },
  });
  await book("hh_other"); // booked away: the trip's payment counts nothing now

  await page.goto(`/tax/${YEAR}?tab=anlage-n&eigentuemer=${owner.id}`);
  await page.getByRole("link", { name: "Dienstreisen", exact: true }).click();
  await page.getByRole("link", { name: /^Kundentermin Bahn/ }).click();
  const payments = page.getByRole("group", { name: "Zahlungen" });
  await expect(payments).toContainText(gone);

  const refused = page.waitForResponse((r) => r.url().endsWith("/api/return-inputs") && r.request().method() === "POST");
  await page.getByRole("button", { name: "Speichern" }).click();
  expect((await refused).status()).toBe(422);
  await expect(page.locator(".notice-error").filter({ hasText: gone })).toBeVisible();
  await expect(page.getByText("Speichern fehlgeschlagen.")).toHaveCount(0);

  await payments.getByRole("checkbox").first().uncheck();
  const saved = page.waitForResponse((r) => r.url().endsWith("/api/return-inputs") && r.request().method() === "POST");
  await page.getByRole("button", { name: "Speichern" }).click();
  expect((await saved).status()).toBe(201);
});
