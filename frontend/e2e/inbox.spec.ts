// The review page (Zu prüfen) and the allocation panel (docs/phases/phase-2.md §8.1, §8.3, step 4). The
// anonymised Sparkasse camt sample (backend/tests/fixtures/phase2/bank_samples/) imports
// reconciled. The e2e API runs without its job worker (playwright.config.ts), so nothing is
// matched and its 22 lines wait in the inbox as "Nicht zugeordnet": the state a line is in when
// no rule, matcher or Beleg fits.
import path from "node:path";

import type { Page, Route } from "@playwright/test";

import { apiCall, expect, mainNav, navigateTo, test } from "./support";

const ZIP = path.resolve(import.meta.dirname, "..", "..", "backend", "tests", "fixtures", "phase2", "bank_samples", "camt052.zip");
const CSV = path.resolve(import.meta.dirname, "..", "..", "backend", "tests", "fixtures", "phase2", "bank_samples", "csv_camt.csv");
// A real 40×30 PNG, so the browser can decode it (the same as e2e/capture.spec.ts).
const PHOTO = {
  name: "beleg.png",
  mimeType: "image/png",
  buffer: Buffer.from(
    "iVBORw0KGgoAAAANSUhEUgAAACgAAAAeCAIAAADRv8uKAAAAK0lEQVR4nO3NMQ0AAAgDsMmZfxXIQgYcTfo3056IWCwWi8VisVgsFov/xguJMCDM2TzTeAAAAABJRU5ErkJggg==",
    "base64",
  ),
};

/** A rental account with the camt sample imported through Konten; returns the account id. */
async function importSample(page: Page): Promise<string> {
  const account = await apiCall<{ id: string }>(page, "POST", "/api/accounts", {
    label: "Mietkonto",
    bank: "Sparkasse",
    iban: "DE50100000000000000001",
    opening_balance: "0.00",
    opening_balance_on: "2026-03-31",
  });
  await page.goto(`/accounts/${account.id}`);
  await page.getByLabel("Kontoauszug hochladen").setInputFiles(ZIP);
  await expect(page.getByRole("status").filter({ hasText: "Importiert: camt052.zip" })).toContainText("22 neue Umsätze · abgestimmt");
  return account.id;
}

async function openInbox(page: Page): Promise<void> {
  await navigateTo(page, "Zu prüfen");
  await expect(page.getByRole("heading", { name: "Zu prüfen", exact: true, level: 1 })).toBeVisible();
  await openSection(page, "Zahlungen zuordnen");
}

/** A section of Zu prüfen folds from its heading row; opens it when it is folded. */
async function openSection(page: Page, title: string): Promise<void> {
  const toggle = sectionToggle(page, title);
  if ((await toggle.getAttribute("aria-expanded")) !== "true") await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
}

function sectionToggle(page: Page, title: string) {
  return page.getByRole("region", { name: "Offene Punkte" }).getByRole("button", { name: new RegExp(`^${title}`) });
}

test("an unmatched line is split by hand into two rows; Bestätigen waits until Rest is 0", async ({ page, signedIn }) => {
  void signedIn;
  const accountId = await importSample(page);
  await openInbox(page);

  const queue = page.getByRole("list", { name: "Zahlungen zuordnen" });
  await expect(queue.getByRole("button")).toHaveCount(22);
  // The menu counts the same items the page lists.
  const navEntry = mainNav(page).getByRole("link", { name: "Zu prüfen" });
  await expect(navEntry).toHaveAccessibleName(/22 offen/);
  await expect(page.getByRole("heading", { name: /^Zahlungen zuordnen/ })).toContainText("22");
  // The section folds from its heading row and opens again on a click; the only section here
  // is the first, so it starts open, and „Alle aufklappen“ is not offered for one section.
  const lines = sectionToggle(page, "Zahlungen zuordnen");
  await expect(page.getByRole("button", { name: "Alle aufklappen" })).toHaveCount(0);
  await lines.click();
  await expect(lines).toHaveAttribute("aria-expanded", "false");
  await expect(queue).toBeHidden();
  await lines.click();
  await expect(lines).toHaveAttribute("aria-expanded", "true");
  await expect(queue.getByRole("button")).toHaveCount(22);
  // „Suchen“ narrows the lines by payee, booking text or purpose, case ignored, and
  // says so; clearing it shows them all again.
  const search = page.getByLabel("Suchen", { exact: true });
  await search.fill("verwendungszweck 22");
  await expect(queue.getByRole("button")).toHaveCount(1);
  await expect(page.getByText("1 von 22", { exact: true })).toBeVisible();
  await search.fill("Partei D");
  await expect(queue.getByRole("button")).toHaveCount(1);
  await expect(queue.getByRole("button")).toContainText("Partei D");
  await search.fill("Niemand Beispiel");
  await expect(page.getByText("Keine Zahlung passt zu „Niemand Beispiel“.")).toBeVisible();
  await expect(queue).toHaveCount(0);
  await search.fill("");
  await expect(queue.getByRole("button")).toHaveCount(22);
  // D50: unmatched lines can be sent to the model again; this API runs with the AI layer off,
  // so the request is refused with that reason.
  const queueCard = page.getByRole("region", { name: "Offene Punkte" });
  await queueCard.getByRole("button", { name: "KI-Vorschläge holen" }).click();
  await expect(queueCard.getByRole("alert")).toContainText("Die KI ist nicht eingerichtet");
  await expect(queue.getByRole("button")).toHaveCount(22);
  const line = queue.getByRole("button").filter({ hasText: "Partei D" });
  await expect(line).toContainText("Nicht zugeordnet");
  await expect(line).toContainText("+740,18 €");
  await line.click();
  await expect(line).toHaveAttribute("aria-pressed", "true");
  // The line opens in the detail panel (phase 10 D267), its id in the hash.
  await expect(page).toHaveURL(/\/inbox#d-umsatz-/);
  const transactionId = new URL(page.url()).hash.replace("#d-umsatz-", "");

  const panel = page.getByRole("complementary", { name: "Partei D" });
  await expect(panel.getByRole("heading", { name: /Partei D/ })).toBeVisible();
  await expect(panel.getByText("Wofür war diese Buchung?")).toBeVisible();
  const confirm = panel.getByRole("button", { name: "Bestätigen" });

  // One row over the whole amount to start with; making it smaller opens a Rest.
  const first = panel.getByRole("group", { name: "Zeile 1" });
  await expect(first.getByLabel("Betrag (€)")).toHaveValue("740,18");
  await first.getByLabel("Betrag (€)").fill("600,00");
  await first.getByLabel("Kategorie").selectOption({ label: "Kaltmiete" });
  await expect(panel.getByText("Rest: 140,18 €")).toBeVisible();
  await expect(confirm).toBeDisabled();

  // A new row starts with the Rest; a cent off keeps Bestätigen disabled.
  await panel.getByRole("button", { name: "Zeile hinzufügen" }).click();
  const second = panel.getByRole("group", { name: "Zeile 2" });
  await expect(second.getByLabel("Betrag (€)")).toHaveValue("140,18");
  await second.getByLabel("Betrag (€)").fill("140,17");
  await second.getByLabel("Kategorie").selectOption({ label: "Nebenkostenvorauszahlung" });
  await expect(panel.getByText("Rest: 0,01 €")).toBeVisible();
  await expect(confirm).toBeDisabled();
  await second.getByLabel("Betrag (€)").fill("140,18");
  await expect(panel.getByText("Rest: 0,00 €")).toBeVisible();
  await expect(confirm).toBeEnabled();

  // Partei D has an IBAN, so the rule box is offered; a rent split without a tenancy cannot
  // become a rule, so it stays off.
  const learn = panel.getByLabel("Künftig immer so zuordnen");
  await expect(learn).toBeVisible();
  await learn.uncheck();

  const saved = page.waitForResponse((r) => r.url().endsWith(`/api/transactions/${transactionId}/allocations`) && r.request().method() === "PUT");
  await confirm.click();
  expect((await saved).status()).toBe(200);
  await expect(page.getByRole("status").filter({ hasText: "Zuordnung bestätigt." })).toBeVisible();
  await expect(queue.getByRole("button")).toHaveCount(21);
  await expect(queue.getByRole("button").filter({ hasText: "Partei D" })).toHaveCount(0);
  await expect(navEntry).toHaveAccessibleName(/21 offen/);

  const stored = await apiCall<{ allocations: { amount: string; category: string; status: string }[] }>(
    page,
    "GET",
    `/api/transactions/${transactionId}/allocations`,
  );
  expect(stored.allocations.map((a) => [a.amount, a.category, a.status]).sort()).toEqual([
    ["140.18", "operating_costs_prepayment", "confirmed"],
    ["600.00", "rent_cold", "confirmed"],
  ]);

  // Konten › Umsätze (phase 10 D269) says what the line was booked as (the larger amount
  // first), the other lines are still open, and a tap opens the line in the detail panel beside
  // the list, with the same allocation editor, ready for a correction. The range lists every
  // line of the sample (April to November) instead of one month.
  await page.goto(`/accounts/${accountId}?tab=umsaetze&von=2026-04-01&bis=2026-11-30`);
  // Four rows show and the rest folds: the search finds the booked line among the 22.
  await page.getByRole("searchbox", { name: "Suchen" }).fill("Partei D");
  const booked = page.getByRole("link").filter({ hasText: "Partei D" });
  await expect(booked).toContainText("Kaltmiete + Nebenkostenvorauszahlung");
  await expect(page.getByRole("button", { name: "zugeordnet 1" })).toBeVisible();
  await page.getByRole("button", { name: "offen 21" }).click();
  await expect(page.getByRole("link").filter({ hasText: "Partei D" })).toHaveCount(0);
  await page.getByRole("button", { name: "Alle 22" }).click();
  await booked.click();
  await expect(page).toHaveURL(new RegExp(`#d-umsatz-${transactionId}$`));
  const linePanel = page.getByRole("complementary", { name: "Partei D" });
  await expect(linePanel.getByText(/^Bestätigt am/)).toBeVisible();
  await expect(linePanel.getByRole("group", { name: "Zeile 2" })).toBeVisible();
  await expect(linePanel.getByText("Rest: 0,00 €")).toBeVisible();
});

test("a line without an IBAN offers no rule box, only a purpose pattern", async ({ page, signedIn }) => {
  void signedIn;
  await importSample(page);
  await openInbox(page);

  // The Rechnungsabschluss lines name no counterparty and no IBAN in camt; such a line is
  // labelled by its booking text instead of „Ohne Gegenseite“. The list shows no purpose any
  // more (phase 10 §7.6, it is in the detail panel), so the line is found by the search, which
  // still matches the purpose.
  const queue = page.getByRole("list", { name: "Zahlungen zuordnen" });
  await page.getByLabel("Suchen", { exact: true }).fill("Verwendungszweck 5");
  const line = queue.getByRole("button");
  await expect(line).toHaveCount(1);
  await expect(line).toContainText("ABSCHLUSS");
  await line.click();

  const panel = page.getByRole("complementary", { name: "ABSCHLUSS" });
  await expect(panel.getByRole("heading", { name: /ABSCHLUSS/ })).toBeVisible();
  // §7.35 (b) 1, D463: the rule card stays, greyed out with its reason; the typed pattern is
  // one tap further, „Anderen Anfang eintragen …“.
  await expect(panel.getByLabel("Künftig immer so zuordnen")).toBeDisabled();
  // §7.46 (3), D630: a category picked for a line with no row asks the server for that
  // category's starts (GET …/purpose-starts, one read per change) and offers them to tick; while
  // the answer loads the card names no reason. The sample's purposes all start with the same
  // word, so no start of theirs is safe (tests/db/test_review_rule_card.py checks the server's
  // answer); the one for „Kontoführung und Bankgebühren“ is a shape for the screen, answered
  // late, and every other category gets the server's own answer.
  const asked: string[] = [];
  await page.route(
    (url) => url.pathname.endsWith("/purpose-starts"),
    async (route: Route) => {
      const category = new URL(route.request().url()).searchParams.get("category") ?? "";
      asked.push(category);
      if (category !== "bank_fees") return route.fallback();
      await new Promise((resolve) => setTimeout(resolve, 1500));
      return route.fulfill({
        json: { category, starts: [{ pattern: "^Verwendungszweck", text: "Verwendungszweck", waiting: 0 }], rule_refusal: null },
      });
    },
  );
  const category = panel.getByRole("group", { name: "Zeile 1" }).getByLabel("Kategorie");
  const reason = panel.getByText("Die Zahlung nennt keinen Empfänger", { exact: false });
  await expect(reason).toBeVisible();
  await category.selectOption({ label: "Kontoführung und Bankgebühren" });
  await expect(reason).toHaveCount(0);
  await expect(panel.locator(".zp-starts")).toContainText("„Verwendungszweck …“");
  await expect(panel.getByLabel("Künftig immer so zuordnen")).toBeEnabled();
  await category.selectOption({ label: "Sonstige Einnahme" });
  await expect(panel.locator(".zp-starts")).toHaveCount(0);
  await expect(panel.getByLabel("Künftig immer so zuordnen")).toBeDisabled();
  await expect(reason).toBeVisible();
  expect(asked).toEqual(["bank_fees", "other_income"]);
  await panel.getByRole("button", { name: "Anderen Anfang eintragen …" }).click();
  const pattern = panel.getByLabel("Muster im Verwendungszweck (optional)");
  await expect(pattern).toBeVisible();

  await panel.getByRole("group", { name: "Zeile 1" }).getByLabel("Kategorie").selectOption({ label: "Sonstige Einnahme" });
  await expect(panel.getByText("Rest: 0,00 €")).toBeVisible();

  // A pattern that does not compile is refused, and nothing is written.
  await pattern.fill("Abschluss (");
  await panel.getByRole("button", { name: "Bestätigen" }).click();
  await expect(panel.getByText("Das Muster ist kein gültiger Suchausdruck", { exact: false })).toBeVisible();
  await expect(queue.getByRole("button")).toHaveCount(1);

  await pattern.fill("Verwendungszweck 5");
  await panel.getByRole("button", { name: "Bestätigen" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Zuordnung bestätigt." })).toContainText("Regel gespeichert");
  // The booked line leaves the list, so the search finds nothing.
  await expect(queue).toHaveCount(0);
});

test("the rule box follows the category until it is touched: on for bank fees, off for repairs", async ({ page, signedIn }) => {
  void signedIn;
  await importSample(page);
  await openInbox(page);

  // Partei H has an IBAN and no matcher owns it (no tenant, loan or owner account here).
  await page.getByRole("list", { name: "Zahlungen zuordnen" }).getByRole("button").filter({ hasText: "Partei H" }).click();
  const panel = page.getByRole("complementary", { name: "Partei H" });
  await expect(panel.getByRole("heading", { name: /Partei H/ })).toBeVisible();
  const learn = panel.getByLabel("Künftig immer so zuordnen");
  const category = panel.getByRole("group", { name: "Zeile 1" }).getByLabel("Kategorie");

  await expect(learn).toBeChecked();
  await category.selectOption({ label: "Kontoführung und Bankgebühren" });
  await expect(learn).toBeChecked();
  // Repairs never auto-confirm, so one answer must not silently become a standing rule.
  await category.selectOption({ label: "Erhaltungsaufwand (Reparatur)" });
  await expect(learn).not.toBeChecked();

  // Once ticked by hand, the choice sticks whatever the category.
  await learn.check();
  await category.selectOption({ label: "Kontoführung und Bankgebühren" });
  await category.selectOption({ label: "Erhaltungsaufwand (Reparatur)" });
  await expect(learn).toBeChecked();
});

test("a payer with other waiting amounts picks the rule's amount or the whole payee (D49, §7.35 frame 5)", async ({ page, signedIn }) => {
  void signedIn;
  await importSample(page);
  await openInbox(page);

  // Partei C debits four times from one IBAN: 1.073,89 € twice, 862,15 € and 573,79 €.
  const queue = page.getByRole("list", { name: "Zahlungen zuordnen" });
  await queue.getByRole("button").filter({ hasText: "Partei C" }).filter({ hasText: "573,79" }).click();
  const panel = page.getByRole("complementary", { name: "Partei C" });
  await expect(panel.getByRole("heading", { name: /Partei C/ })).toBeVisible();
  const transactionId = new URL(page.url()).hash.replace("#d-umsatz-", "");
  const confirm = panel.getByRole("button", { name: "Bestätigen" });
  const learn = panel.getByLabel("Künftig immer so zuordnen");

  await panel.getByRole("group", { name: "Zeile 1" }).getByLabel("Kategorie").selectOption({ label: "Kontoführung und Bankgebühren" });
  await expect(learn).toBeChecked();
  // §7.35 frame 5: the rule's two ticks, the amount one „empfohlen“, the whole payee's naming
  // the other amounts that wait.
  const only = panel.getByRole("radio", { name: /^Partei C über 573,79 €/ });
  const all = panel.getByRole("radio", { name: /^Jede Zahlung an Partei C/ });
  await expect(only).toHaveAccessibleName(/Name und genauer Betrag.*empfohlen/);
  await expect(all).toHaveAccessibleName(/auch Zahlungen mit anderem Betrag 3 warten: 1\.073,89 € \(2×\), 862,15 €$/);
  // No answer is preselected, and Bestätigen waits for one (D49).
  await expect(all).not.toBeChecked();
  await expect(only).not.toBeChecked();
  await expect(confirm).toBeDisabled();

  // Without the rule there is nothing to ask.
  await learn.uncheck();
  await expect(all).toBeDisabled();
  await expect(confirm).toBeEnabled();
  await learn.check();
  await expect(confirm).toBeDisabled();

  // Each tick says how many waiting payments its rule covers; none waits at 573,79 €.
  await all.check();
  await expect(panel.getByText("Die Regel gilt dann auch für 3 wartende Zahlungen.")).toBeVisible();
  await only.check();
  await expect(panel.getByText(/Die Regel gilt dann auch/)).toHaveCount(0);
  await expect(confirm).toBeEnabled();
  const saved = page.waitForResponse((r) => r.url().endsWith(`/api/transactions/${transactionId}/allocations`) && r.request().method() === "PUT");
  await confirm.click();
  const response = await saved;
  expect(response.status()).toBe(200);
  const body = (await response.json()) as { rule: { same_amount_only: boolean } | null };
  expect(body.rule?.same_amount_only).toBe(true);
  await expect(page.getByRole("status").filter({ hasText: "Zuordnung bestätigt." })).toContainText("Regel gespeichert");
});

test("a folded section opens on a click of its heading, and the choice is remembered", async ({ page, signedIn }) => {
  void signedIn;
  // The same payments as CSV and camt: the imports wait under Kontoauszüge and the 19 pairs
  // under Mögliche Doppelbuchungen, which is not the first section, so it starts folded.
  const account = await apiCall<{ id: string }>(page, "POST", "/api/accounts", {
    label: "Mietkonto",
    bank: "Sparkasse",
    iban: "DE50100000000000000001",
    opening_balance: "0.00",
    opening_balance_on: "2026-03-31",
  });
  await page.goto(`/accounts/${account.id}`);
  await page.getByLabel("Kontoauszug hochladen").setInputFiles(CSV);
  await expect(page.locator("a.k-row").filter({ hasText: "csv_camt.csv" })).toBeVisible();
  await page.getByLabel("Kontoauszug hochladen").setInputFiles(ZIP);
  await expect(page.locator("a.k-row").filter({ hasText: "camt052.zip" }).getByText("nicht abgestimmt", { exact: true })).toBeVisible();
  await navigateTo(page, "Zu prüfen");

  const duplicates = sectionToggle(page, "Mögliche Doppelbuchungen");
  const pairs = page.getByRole("list", { name: "Mögliche Doppelbuchungen" });
  await expect(duplicates).toHaveAttribute("aria-expanded", "false");
  await expect(pairs).toBeHidden();
  await duplicates.click();
  await expect(duplicates).toHaveAttribute("aria-expanded", "true");
  await expect(pairs.getByRole("listitem").first()).toBeVisible();

  // Remembered in this browser across a reload; „Alle zuklappen“ folds every section.
  await page.reload();
  await expect(duplicates).toHaveAttribute("aria-expanded", "true");
  await page.getByRole("button", { name: "Alle zuklappen" }).click();
  await expect(duplicates).toHaveAttribute("aria-expanded", "false");
  await expect(sectionToggle(page, "Kontoauszüge")).toHaveAttribute("aria-expanded", "false");
  await page.getByRole("button", { name: "Alle aufklappen" }).click();
  await expect(pairs.getByRole("listitem").first()).toBeVisible();
});

// Phase 6 D260 amended (9): a key typed under Zugangsschlüssel that no longer decrypts. The e2e
// API cannot rotate its session key mid-run, so GET /inbox answers with the card as the API
// builds it (backend tests/db/test_app_secrets.py checks its text).
test("an unreadable typed key shows its card under Automatisch, linking to Zugangsschlüssel", async ({ page, signedIn }) => {
  void signedIn;
  const card = {
    kind: "app_secret_unreadable",
    created_at: "2026-11-16T09:00:00Z",
    reasoning:
      "In der App gespeicherte Zugangsschlüssel lassen sich nicht mehr lesen, meist weil der Sitzungsschlüssel des Servers gewechselt wurde. Betroffen – Bank: FinTS-Produkt-ID. Der Bankabruf läuft nicht, weder täglich noch mit „Jetzt abrufen“. Hausbuch nimmt dafür nicht den Wert aus der Server-Konfiguration.",
    question: "Unter Einstellungen › Zugangsschlüssel neu eintragen oder löschen.",
  };
  await page.route("**/api/inbox", (route) => (route.request().method() === "GET" ? route.fulfill({ json: [card] }) : route.fallback()));
  await page.goto("/inbox");
  await expect(sectionToggle(page, "Automatisch")).toHaveAttribute("aria-expanded", "true");
  const queue = page.getByRole("region", { name: "Offene Punkte" });
  await expect(queue.getByText("Gespeicherte Zugangsschlüssel lassen sich nicht mehr lesen", { exact: true })).toBeVisible();
  await expect(queue.getByText("Schlüssel unlesbar", { exact: true })).toBeVisible();
  await expect(queue).toContainText("Der Bankabruf läuft nicht");
  await queue.getByRole("link", { name: "Zugangsschlüssel öffnen" }).click();
  await expect(page).toHaveURL(/\/settings#zugangsschluessel$/);
  await expect(page.getByRole("heading", { name: "Zugangsschlüssel (API keys)" })).toBeInViewport();
});

// Phase 10 §7.3 (5): Zu prüfen reads its cards' lines and imports from GET /inbox/lines, not
// every account's. When that answer lacks a card's line (the inbox changed between the two
// reads), the page reads every account's lines once instead of showing a blank card (the blank
// card of PR #252).
test("the cards' lines come from /inbox/lines, and a card it lacks falls back to the accounts", async ({ page, signedIn }) => {
  void signedIn;
  await importSample(page);
  // Leave the account page first, so none of its own reads is counted.
  await page.goto("about:blank");
  const perAccount: string[] = [];
  page.on("request", (request) => {
    if (/\/api\/accounts\/[^/]+\/transactions/.test(request.url())) perAccount.push(request.url());
  });
  await page.goto("/inbox");
  await openSection(page, "Zahlungen zuordnen");
  const queue = page.getByRole("list", { name: "Zahlungen zuordnen" });
  const line = queue.getByRole("button").filter({ hasText: "Partei D" });
  await expect(line).toContainText("+740,18 €");
  expect(perAccount).toHaveLength(0);

  await page.route("**/api/inbox/lines", (route) => route.fulfill({ json: { transactions: [], imports: [] } }));
  await page.reload();
  await openSection(page, "Zahlungen zuordnen");
  await expect(queue.getByRole("button")).toHaveCount(22);
  await expect(line).toContainText("+740,18 €");
  expect(perAccount.length).toBeGreaterThan(0);
});

// Phase 10 §7.6: the page head holds „Hochladen“ and „Foto“. „Foto“ is the label of the camera
// input itself, so one tap opens the camera; the photos open the page strip in the detail panel,
// which keeps them when it is closed, and „Als ein Dokument hochladen“ stores them as one PDF.
test("Foto opens the camera and the page strip in the panel; Hochladen stores a document", async ({ page, signedIn }) => {
  void signedIn;
  await page.goto("/inbox");
  await expect(page.getByRole("heading", { name: "Zu prüfen", exact: true, level: 1 })).toBeVisible();

  const camera = page.getByLabel("Foto", { exact: true });
  await expect(camera).toHaveAttribute("capture", "environment");
  await expect(camera).toHaveAttribute("type", "file");
  await camera.setInputFiles(PHOTO);

  const panel = page.getByRole("complementary", { name: "Fotos" });
  const strip = panel.getByRole("list", { name: "Seiten" });
  await expect(strip.getByRole("listitem")).toHaveCount(1);
  await panel.getByLabel("Seite hinzufügen").setInputFiles({ ...PHOTO, name: "zweite.png" });
  await expect(strip.getByRole("listitem")).toHaveCount(2);

  // Closing the panel keeps the photos; „Fotos (2)“ opens it again.
  await panel.getByRole("button", { name: "Schließen" }).click();
  await expect(panel).toHaveCount(0);
  await page.getByRole("button", { name: "Fotos (2)" }).click();
  await expect(strip.getByRole("listitem")).toHaveCount(2);

  const uploaded = page.waitForResponse((r) => r.url().endsWith("/api/documents") && r.request().method() === "POST");
  await panel.getByRole("button", { name: "Als ein Dokument hochladen" }).click();
  expect((await uploaded).status()).toBe(201);
  await expect(panel).toHaveCount(0);
  await expect(page.getByRole("status").filter({ hasText: "Hochgeladen:" })).toBeVisible();

  // „Hochladen“ stores any file as a document; the old upload box and its sentence are gone.
  await expect(page.getByText("Kontoauszüge werden beim jeweiligen Konto importiert", { exact: false })).toHaveCount(0);
  const stored = page.waitForResponse((r) => r.url().endsWith("/api/documents") && r.request().method() === "POST");
  await page.getByLabel("Hochladen", { exact: true }).setInputFiles({ ...PHOTO, name: "brief.png" });
  expect((await stored).status()).toBe(201);
  await expect(page.getByRole("status").filter({ hasText: "brief.png" })).toBeVisible();
});

// Phase 10 §7.6 (5): ten waiting bank lines fit a phone screen. Each line is two rows (date,
// payee, amount; then the kind or „Vorschlag: …“ and the question cut to one line), so ten of
// them take well under the 844 px of a 390 px wide phone, its bottom menu included.
test("ten waiting bank lines fit a phone screen", async ({ page, signedIn }) => {
  void signedIn;
  await importSample(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/inbox");
  await openSection(page, "Zahlungen zuordnen");
  const lines = page.getByRole("list", { name: "Zahlungen zuordnen" }).getByRole("button");
  await expect(lines).toHaveCount(22);
  const first = await lines.nth(0).boundingBox();
  const tenth = await lines.nth(9).boundingBox();
  expect(first).not.toBeNull();
  expect(tenth).not.toBeNull();
  if (!first || !tenth) return;
  expect(tenth.y + tenth.height - first.y).toBeLessThanOrEqual(700);
  for (let i = 0; i < 10; i++) expect((await lines.nth(i).boundingBox())?.height ?? 0).toBeLessThanOrEqual(70);
});
