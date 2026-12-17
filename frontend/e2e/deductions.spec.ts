// Absetzbares (phase 11 step 4, docs/phases/phase-11.md §12; mockup 35e frames 30–36, 35a frame
// 20): the card on Eure Angaben, its panel on top, one proposal with its pre-filled form and the
// rule's figures from the server, taking one over (and the 409 when it went stale), „Nicht
// absetzbar“ with a reason chip and „Zurückholen“, „Ist das derselbe Eintrag?“, the sentence
// while „Private Konten mit KI zuordnen“ is off, and Zu prüfen's card opening the same panel on
// top. Everything is seeded through the API: a private account with an owner, a CSV import and
// each line booked by hand (the API runs without its worker, so no model is asked). Invented
// payees and amounts only.
import type { Page } from "@playwright/test";

import { apiCall, expect, test } from "./support";

const YEAR = 2026;
const HEADER =
  '"Auftragskonto";"Buchungstag";"Valutadatum";"Buchungstext";"Verwendungszweck";"Glaeubiger ID";"Mandatsreferenz";"Kundenreferenz (End-to-End)";"Sammlerreferenz";"Lastschrift Ursprungsbetrag";"Auslagenersatz Ruecklastschrift";"Beguenstigter/Zahlungspflichtiger";"Kontonummer/IBAN";"BIC (SWIFT-Code)";"Betrag";"Waehrung";"Info"';

interface SeedLine {
  day: string; // "04.03.26"
  payee: string;
  amount: string; // "-1299,00"
  category: string;
}

/** The lines every test here starts from: four the finder proposes, one to file away. */
const LINES: SeedLine[] = [
  { day: "04.03.26", payee: "Elektro Birke", amount: "-1299,00", category: "hh_electronics" },
  { day: "15.01.26", payee: "Gewerkschaft Muster", amount: "-216,00", category: "hh_memberships" },
  { day: "02.05.26", payee: "Malerbetrieb Hahn", amount: "-1200,00", category: "hh_housing" },
  { day: "20.06.26", payee: "Bezirksschornsteinfeger Muster", amount: "-128,00", category: "hh_housing" },
  { day: "11.04.26", payee: "Elektronikmarkt Muster", amount: "-149,00", category: "hh_electronics" },
];

const INSURER: SeedLine = { day: "01.02.26", payee: "Muster-Versicherung Haftpflicht", amount: "-186,40", category: "hh_ins_liability_contents" };

async function patchSettings(page: Page, body: Record<string, unknown>): Promise<void> {
  const origin = new URL(page.url()).origin;
  const response = await page.request.fetch("/api/workspace/settings", { method: "PATCH", data: body, headers: { Origin: origin } });
  expect(response.status()).toBe(200);
}

async function importAndBook(
  page: Page,
  accountId: string,
  lines: SeedLine[],
  priorCents = 0,
): Promise<{ ids: Map<string, string>; totalCents: number }> {
  const origin = new URL(page.url()).origin;
  const rows = lines.map(
    (l, i) =>
      `"DE50100000000000000001";"${l.day}";"${l.day}";"FOLGELASTSCHRIFT";"Rechnung ${i + 1}";"";"";"";"";"";"";"${l.payee}";"DE2110000000000000100${i}";"TSTEDEFFXXX";"${l.amount}";"EUR";"Umsatz gebucht"`,
  );
  const imported = await page.request.post(`/api/accounts/${accountId}/imports`, {
    multipart: { file: { name: "umsaetze.csv", mimeType: "text/csv", buffer: Buffer.from([HEADER, ...rows].join("\n"), "latin1") } },
    headers: { Origin: origin },
  });
  expect(imported.status(), await imported.text()).toBe(201);
  // A CSV states no balance: the one online banking would show reconciles it (opening 0).
  const importId = ((await imported.json()) as { id: string }).id;
  const addedCents = lines.reduce((sum, l) => sum + Math.round(Number(l.amount.replace(",", ".")) * 100), 0);
  const totalCents = priorCents + addedCents;
  await apiCall(page, "POST", `/api/imports/${importId}/balances`, { closing_balance: (totalCents / 100).toFixed(2) }, 200);
  const booked = await apiCall<{ id: string; amount: string; counterparty_name: string | null }[]>(page, "GET", `/api/accounts/${accountId}/transactions`);
  const ids = new Map<string, string>();
  const used = new Set<string>();
  for (const line of lines) {
    const amount = line.amount.replace(",", ".");
    const tx = booked.find((b) => !used.has(b.id) && b.counterparty_name === line.payee && b.amount === amount);
    if (!tx) throw new Error(`no line for ${line.payee}`);
    used.add(tx.id);
    ids.set(line.payee, tx.id);
    const put = await page.request.fetch(`/api/transactions/${tx.id}/allocations`, {
      method: "PUT",
      data: {
        allocation_set: { transaction_id: tx.id, allocations: [{ amount, category: line.category }], method: "user", confidence: "1.000" },
        learn_rule: false,
      },
      headers: { Origin: origin },
    });
    expect(put.status(), await put.text()).toBe(200);
  }
  return { ids, totalCents };
}

/** An owner with an expected gross pay (the estimate needs one), a private account of theirs with
 * `lines` imported and each booked by hand. Returns the owner's id, account id and the lines' ids. */
async function seed(page: Page, lines: SeedLine[] = LINES): Promise<{ ownerId: string; accountId: string; totalCents: number; ids: Map<string, string> }> {
  const owner = await apiCall<{ id: string }>(page, "POST", "/api/owners", { full_name: "Person A", church_tax: false });
  await apiCall(page, "POST", "/api/income-inputs", {
    kind: "expected_gross_pay",
    tax_year: YEAR,
    owner_id: owner.id,
    value: { amount: "54000.00" },
    supersedes_id: null,
    withdrawn: false,
  });
  const account = await apiCall<{ id: string }>(page, "POST", "/api/accounts", {
    label: "Girokonto A",
    bank: "Testbank",
    iban: "DE50100000000000000001",
    purpose: "private",
    opening_balance: "0.00",
    opening_balance_on: "2025-12-31",
  });
  await apiCall(page, "POST", `/api/accounts/${account.id}/ownership`, { shares: [{ owner_id: owner.id, share_numerator: 1, share_denominator: 1 }] }, 200);
  const { ids, totalCents } = await importAndBook(page, account.id, lines);
  return { ownerId: owner.id, accountId: account.id, totalCents, ids };
}

/** The panel „Absetzbares 2026“ opened from the card on Eure Angaben. */
async function openPanel(page: Page) {
  await page.goto(`/tax/${YEAR}?tab=angaben`);
  const card = page.locator("a.deductions-card");
  await expect(card).toBeVisible();
  await card.click();
  const panel = page.locator(".detail-panel, .detail-sheet").filter({ has: page.getByRole("heading", { name: `Absetzbares ${YEAR}` }) });
  await expect(panel.getByTestId("deductions-open")).toBeVisible();
  return panel;
}

function panelTitled(page: Page, title: string | RegExp) {
  return page.locator(".detail-panel, .detail-sheet").filter({ has: page.getByRole("heading", { name: title }) });
}

test("the card, the panel and a proposal: the form asks only what is missing, the server's figures, „Übernehmen“", async ({ page, signedIn }) => {
  void signedIn;
  test.setTimeout(90_000);
  await page.goto("/");
  await patchSettings(page, { ai_private_accounts: true });
  await seed(page);

  await page.goto(`/tax/${YEAR}?tab=angaben`);
  await expect(page.getByTestId("deductions-count")).toHaveText("5");
  const panel = await openPanel(page);
  await expect(panel.getByTestId("deductions-open")).toHaveText("5 Vorschläge");
  await expect(panel.getByRole("button", { name: "Absetzbares suchen" })).toBeVisible();
  const arbeit = panel.locator('[data-group="arbeit"]');
  await expect(arbeit).toContainText("Gewerkschaft Muster");
  await expect(arbeit).toContainText("zählt als Gewerkschaft und Berufsverband");
  await expect(arbeit).toContainText("Hast du das beruflich oder für eine vermietete Immobilie genutzt? Zu welchem Anteil?");

  // A proposal on top: the share and the kind are asked; the figures come from the server once
  // both are there.
  // The figures while typing come from POST …/preview (the server's rule).
  const previews: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && /\/deductions\/[0-9a-f-]+\/preview$/.test(r.url())) previews.push(r.url());
  });
  await arbeit.getByRole("link", { name: /Elektro Birke/ }).click();
  const card = panelTitled(page, "Elektro Birke");
  await expect(card.getByText("1.299,00 €").first()).toBeVisible();
  await expect(card.getByText("Girokonto A")).toBeVisible();
  await expect(card.getByTestId("deductions-effect")).toHaveCount(0);
  await expect(card.getByRole("button", { name: "Übernehmen" })).toBeDisabled();
  await card.getByLabel("Anteil beruflich").fill("60");
  await card.getByLabel("Art", { exact: true }).selectOption({ label: "Computer, Laptop, Tablet" });
  // 60 % of it stays under the allowance for work costs: the server says so, with its figures.
  const effect = card.getByTestId("deductions-effect");
  await expect(effect).toContainText("Zählt erst, wenn die Werbungskosten zusammen über 1.230,00 € liegen; bisher 779,40 €.");
  // Read by the server's preview (Chromium hands no fetch body to Playwright; the saved value
  // below shows what was sent).
  expect(previews.length).toBeGreaterThan(0);
  // All of it goes over it: the figures follow what is typed.
  await card.getByLabel("Anteil beruflich").fill("100");
  await expect(effect).toContainText("senkt eure Steuer um etwa");
  await card.getByRole("button", { name: "Übernehmen" }).click();

  // Back on the list: one fewer, the card under „Übernommen“.
  const list = panelTitled(page, `Absetzbares ${YEAR}`);
  await expect(list.getByTestId("deductions-open")).toHaveText("4 Vorschläge");
  const taken = list.locator(".deductions-decided").filter({ hasText: "Übernommen" });
  await taken.locator("summary").click();
  await expect(taken).toContainText("Elektro Birke");
  const inputs = await apiCall<{ kind: string; value: Record<string, unknown> }[]>(page, "GET", `/api/return-inputs?tax_year=${YEAR}&kind=work_equipment`);
  expect(inputs).toHaveLength(1);
  expect(inputs[0]?.value.professional_share).toEqual({ numerator: 100, denominator: 100 });
});

test("a proposal decided elsewhere meanwhile answers 409: nothing is written, the list reloads", async ({ page, signedIn }) => {
  void signedIn;
  test.setTimeout(90_000);
  await page.goto("/");
  await seed(page);
  const panel = await openPanel(page);
  await panel.locator('[data-group="arbeit"]').getByRole("link", { name: /Gewerkschaft Muster/ }).click();
  const card = panelTitled(page, "Gewerkschaft Muster");
  await expect(card.getByRole("button", { name: "Übernehmen" })).toBeEnabled();
  // Dismissed in another tab while this one is open.
  const overview = await apiCall<{ groups: { cards: { key: string; payee: string }[] }[] }>(page, "GET", `/api/tax/${YEAR}/deductions`);
  const key = overview.groups.flatMap((g) => g.cards).find((c) => c.payee === "Gewerkschaft Muster")?.key ?? "";
  await apiCall(page, "POST", `/api/deduction-candidates/${key}/dismiss`, { reason: "other" }, 200);
  const answer = page.waitForResponse((r) => r.url().endsWith("/api/return-inputs") && r.request().method() === "POST");
  await card.getByRole("button", { name: "Übernehmen" }).click();
  expect((await answer).status()).toBe(409);
  await expect(card.getByText("Der Vorschlag hat sich inzwischen geändert.")).toBeVisible();
  expect(await apiCall<unknown[]>(page, "GET", `/api/return-inputs?tax_year=${YEAR}&kind=professional_association`)).toHaveLength(0);
});

test("„Nicht absetzbar“ files a proposal with one reason chip; „Zurückholen“ brings it back", async ({ page, signedIn }) => {
  void signedIn;
  test.setTimeout(90_000);
  await page.goto("/");
  await seed(page);
  const panel = await openPanel(page);
  await panel.locator('[data-group="arbeit"]').getByRole("link", { name: /Elektronikmarkt Muster/ }).click();
  const card = panelTitled(page, "Elektronikmarkt Muster");
  await card.getByRole("button", { name: "Nicht absetzbar" }).click();
  await expect(card.getByText("Warum ist das nicht absetzbar?").first()).toBeVisible();
  for (const chip of ["Privat", "Vom Arbeitgeber erstattet", "Schon eingetragen", "Gehört nicht uns", "Anderes"]) {
    await expect(card.getByRole("button", { name: chip, exact: true })).toBeVisible();
  }
  await expect(card.getByRole("button", { name: "Übernehmen" })).toHaveCount(0);
  await card.getByRole("button", { name: "Privat", exact: true }).click();

  const list = panelTitled(page, `Absetzbares ${YEAR}`);
  await expect(list.getByTestId("deductions-open")).toHaveText("4 Vorschläge");
  const filed = list.locator(".deductions-decided").filter({ hasText: "Nicht absetzbar" });
  await filed.locator("summary").click();
  await expect(filed).toContainText("Elektronikmarkt Muster");
  await expect(filed).toContainText("Privat");
  await filed.getByRole("button", { name: "Zurückholen" }).click();
  await expect(list.getByTestId("deductions-open")).toHaveText("5 Vorschläge");
  await expect(list.locator('[data-group="arbeit"]')).toContainText("Elektronikmarkt Muster");
});

test("„Ist das derselbe Eintrag?“: an insurer beside a typed total, „Ja, schon drin“ links it", async ({ page, signedIn }) => {
  void signedIn;
  test.setTimeout(90_000);
  await page.goto("/");
  const { ownerId } = await seed(page, [INSURER]);
  await apiCall(page, "POST", "/api/return-inputs", { owner_id: ownerId, kind: "other_insurance", tax_year: YEAR, value: { amount: "420.00" } });
  const panel = await openPanel(page);
  await panel.getByRole("link", { name: /Muster-Versicherung Haftpflicht/ }).click();
  const card = panelTitled(page, "Muster-Versicherung Haftpflicht");
  await expect(card.getByTestId("deductions-same-entry")).toContainText("Ist das derselbe Eintrag?");
  await expect(card.getByTestId("deductions-same-entry")).toContainText("Ist dieser Beitrag in den schon eingetragenen 420,00 € enthalten?");
  await card.getByRole("button", { name: "Ja, schon drin" }).click();
  const list = panelTitled(page, `Absetzbares ${YEAR}`);
  await expect(list.getByTestId("deductions-open")).toHaveText("0 Vorschläge");
  const taken = list.locator(".deductions-decided").filter({ hasText: "Übernommen" });
  await taken.locator("summary").click();
  await expect(taken).toContainText("war schon eingetragen");
  // Linked, not written: still the one typed row.
  expect(await apiCall<unknown[]>(page, "GET", `/api/return-inputs?tax_year=${YEAR}&kind=other_insurance`)).toHaveLength(1);
});

test("while the AI switch for private accounts is off: the sentence, and the switch on top", async ({ page, signedIn }) => {
  void signedIn;
  test.setTimeout(90_000);
  await page.goto("/");
  await seed(page);
  const panel = await openPanel(page);
  const off = panel.getByTestId("deductions-consent-off");
  await expect(off).toContainText("KI für private Konten ist aus. Die App findet dann nur, was sie an der Kategorie oder am Namen erkennt.");
  await expect(panel.getByRole("button", { name: "Absetzbares suchen" })).toHaveCount(0);
  await expect(panel.getByText("an Kategorie oder Name erkannt")).toBeVisible();
  await off.getByRole("link", { name: "Einstellung öffnen" }).click();
  const ai = panelTitled(page, "KI");
  await expect(ai.getByRole("switch", { name: "Private Konten mit KI zuordnen" })).toBeVisible();
  await expect(page).toHaveURL(new RegExp(`/tax/${YEAR}\\?tab=angaben#d-kischalter-1$`));
  await ai.getByRole("button", { name: `Absetzbares ${YEAR}` }).click();
  await expect(panelTitled(page, `Absetzbares ${YEAR}`).getByTestId("deductions-consent-off")).toBeVisible();
});

test("Zu prüfen: one card per tax year opens the same panel on top, nothing leaves Zu prüfen", async ({ page, signedIn }) => {
  void signedIn;
  test.setTimeout(90_000);
  await page.goto("/");
  await seed(page);
  await page.goto("/inbox");
  const section = page.getByRole("button", { name: /^Steuer/ });
  if ((await section.getAttribute("aria-expanded")) !== "true") await section.click();
  const row = page.locator(".inbox-entry").filter({ hasText: `Absetzbares ${YEAR}: 5 Vorschläge` });
  await expect(row).toContainText("Möchtest du die Vorschläge jetzt durchgehen?");
  await row.getByRole("link", { name: "Vorschläge öffnen" }).click();
  const panel = panelTitled(page, `Absetzbares ${YEAR}`);
  await expect(panel.getByTestId("deductions-open")).toHaveText("5 Vorschläge");
  await expect(page).toHaveURL(new RegExp(`/inbox#d-absetzbar-${YEAR}$`));
  // Dismissing one there counts it once less in Zu prüfen's card.
  await panel.locator('[data-group="arbeit"]').getByRole("link", { name: /Elektronikmarkt Muster/ }).click();
  const card = panelTitled(page, "Elektronikmarkt Muster");
  await card.getByRole("button", { name: "Nicht absetzbar" }).click();
  await card.getByRole("button", { name: "Anderes", exact: true }).click();
  await expect(panel.getByTestId("deductions-open")).toHaveText("4 Vorschläge");
  await page.keyboard.press("Escape");
  await expect(page.locator(".inbox-entry").filter({ hasText: `Absetzbares ${YEAR}: 4 Vorschläge` })).toBeVisible();
  await expect(page).toHaveURL(/\/inbox/);
});

test("recurring subscriptions group with included payments list while retail stays separate; Gemini works without re-consent", async ({ page, signedIn }) => {
  void signedIn;
  test.setTimeout(90_000);
  await page.goto("/");
  await patchSettings(page, { ai_private_accounts: true, ai_provider: "gemini_vertex" });
  const { accountId, totalCents } = await seed(page, [
    { day: "10.01.26", payee: "Claude.AI", amount: "-20,00", category: "hh_software" },
    { day: "10.02.26", payee: "Claude.AI", amount: "-20,00", category: "hh_software" },
    { day: "10.03.26", payee: "Claude.AI", amount: "-20,00", category: "hh_software" },
    { day: "15.01.26", payee: "Amazon EU", amount: "-160,00", category: "hh_online_shopping" },
    { day: "15.02.26", payee: "Amazon EU", amount: "-180,00", category: "hh_online_shopping" },
  ]);

  const panel = await openPanel(page);
  // Fix 2: Gemini provider is active without "Suche mit KI noch nicht freigegeben"
  await expect(panel.getByRole("button", { name: "Absetzbares suchen" })).toBeVisible();
  await expect(panel.getByText("Suche mit KI noch nicht freigegeben")).toHaveCount(0);

  // 1 grouped Claude card (60.00 €) + 2 separate Amazon cards = 3 proposals
  await expect(panel.getByTestId("deductions-open")).toHaveText("3 Vorschläge");
  const arbeit = panel.locator('[data-group="arbeit"]');
  await expect(arbeit.getByRole("link", { name: /Claude\.AI/ })).toHaveCount(1);
  await expect(arbeit).toContainText("3 Zahlungen");
  await expect(arbeit).toContainText("60,00 €");
  await expect(arbeit.getByRole("link", { name: /Amazon EU/ })).toHaveCount(2);

  // Detail view shows all 3 included payments and lets the user take it over
  await arbeit.getByRole("link", { name: /Claude\.AI/ }).click();
  const card = panelTitled(page, "Claude.AI");
  const sources = card.getByTestId("deductions-sources");
  await expect(sources).toBeVisible();
  await expect(sources).toContainText("Enthaltene Zahlungen");
  await expect(sources.locator(".tax-k-row")).toHaveCount(3);
  await card.getByLabel("Anteil beruflich").fill("100");
  await card.getByLabel("Art", { exact: true }).selectOption({ label: "Abo (z. B. Software, Fachzeitschrift)" });
  await card.getByRole("button", { name: "Übernehmen" }).click();

  const list = panelTitled(page, `Absetzbares ${YEAR}`);
  await expect(list.getByTestId("deductions-open")).toHaveText("2 Vorschläge");

  // Import a 4th Claude payment -> appears as "Summe geändert: bitte aktualisieren", updates to 80.00 €
  await importAndBook(
    page,
    accountId,
    [{ day: "10.04.26", payee: "Claude.AI", amount: "-20,00", category: "hh_software" }],
    totalCents,
  );
  const updatedPanel = await openPanel(page);
  await expect(updatedPanel.getByTestId("deductions-open")).toHaveText("3 Vorschläge");
  const updatedArbeit = updatedPanel.locator('[data-group="arbeit"]');
  await expect(updatedArbeit).toContainText("4 Zahlungen · Summe geändert: bitte aktualisieren");
  await expect(updatedArbeit).toContainText("80,00 €");
  await updatedArbeit.getByRole("link", { name: /Claude\.AI/ }).click();
  const updateCard = panelTitled(page, "Claude.AI");
  await expect(updateCard.getByTestId("deductions-sources").locator(".tax-k-row")).toHaveCount(4);
  await updateCard.getByRole("button", { name: "Summe aktualisieren" }).click();

  await expect(panelTitled(page, `Absetzbares ${YEAR}`).getByTestId("deductions-open")).toHaveText("2 Vorschläge");
  const inputs = await apiCall<{ value: { gross?: string } }[]>(page, "GET", `/api/return-inputs?tax_year=${YEAR}&kind=work_equipment`);
  expect(inputs).toHaveLength(1);
  expect(inputs[0]?.value.gross).toBe("80.00");
});
