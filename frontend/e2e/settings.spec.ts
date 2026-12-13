// Einstellungen in the card style (phase 10 §7.40, mockup 35f).
// - The KI switches (docs/phases/phase-2.md D42): both start off; switching one on is saved (it
//   survives a reload) and recorded as one workspace.settings_changed event naming only that
//   setting; the other switch is untouched.
// - The reminder switch (docs/phases/phase-5.md D123), the first page's state on the right of each
//   row, the bank connections card with a refused connection (D557), the access keys (a key typed
//   in the app is never shown again, D561), the members and the invitation link (D558) and the
//   appearance choice (D562). „Hinweis-Modus“ is no longer on the screen (D556).
import { execFile } from "node:child_process";
import path from "node:path";
import { promisify } from "node:util";

import type { Page } from "@playwright/test";

import { acceptNextConfirm, apiCall, expect, navigateTo, test } from "./support";

const run = promisify(execFile);
const repoScripts = path.resolve(import.meta.dirname, "..", "..", "scripts");

test("switching on Mieterdokumente is saved and recorded as one event", async ({ page, signedIn }) => {
  void signedIn;
  await navigateTo(page, "Einstellungen");
  // Each group is a row that opens its forms in the panel (phase 10 mockup 24).
  await page.getByRole("link", { name: /^KI-Schalter/ }).click();
  await expect(page).toHaveURL(/\/settings#d-setting-ai$/);
  await expect(page.getByRole("heading", { name: "KI-Schalter", level: 2 })).toBeVisible();

  const tenantDocuments = page.getByRole("switch", { name: "Mieterdokumente von der KI lesen lassen" });
  const autoAccept = page.getByRole("switch", { name: "KI-Zuordnungen automatisch bestätigen" });
  await expect(tenantDocuments).not.toBeChecked();
  await expect(autoAccept).not.toBeChecked();
  await expect(page.getByText("kein Training, Löschung binnen 30 Tagen")).toBeVisible();

  const saved = page.waitForResponse((r) => r.url().endsWith("/api/workspace/settings") && r.request().method() === "PATCH");
  // The switch shows the saved state: it flips once the PATCH has answered (nothing in the
  // app updates optimistically), so click and wait instead of check(), which expects the
  // state to change with the click itself.
  await tenantDocuments.click();
  expect((await saved).status()).toBe(200);
  await expect(tenantDocuments).toBeChecked();

  await page.reload();
  await expect(page.getByRole("switch", { name: "Mieterdokumente von der KI lesen lassen" })).toBeChecked();
  await expect(page.getByRole("switch", { name: "KI-Zuordnungen automatisch bestätigen" })).not.toBeChecked();

  const settings = await apiCall<{
    advice_mode: string;
    ai_private_accounts: boolean;
    ai_private_accounts_active: boolean;
    ai_private_accounts_consented_by: string[];
    ai_provider: string;
    ai_tenant_documents: boolean;
    auto_accept_llm: boolean;
    reminder_emails: boolean;
    reminder_emails_available: boolean;
  }>(page, "GET", "/api/workspace/settings");
  // reminder_emails_available: the e2e server has no Transactional Email settings.
  // advice_mode: phase 9 D251, `own_use` by default.
  expect(settings).toEqual({
    advice_mode: "own_use",
    ai_private_accounts: false,
    ai_private_accounts_active: false,
    ai_private_accounts_consented_by: [],
    ai_provider: "anthropic",
    ai_tenant_documents: true,
    auto_accept_llm: false,
    reminder_emails: false,
    reminder_emails_available: false,
  });
  const events = await apiCall<{ type: string; payload: unknown }[]>(page, "GET", "/api/events?entity_type=workspace");
  expect(events.filter((e) => e.type === "workspace.settings_changed").map((e) => e.payload)).toEqual([
    { changes: { ai_tenant_documents: true }, consented_by: null },
  ]);
});

// Erinnerungen (docs/phases/phase-5.md D123): the reminder email switch is saved like the KI
// switches; without Transactional Email settings the page says sending is not set up yet.
test("the reminder email switch is saved and says when sending is not set up", async ({ page, signedIn }) => {
  void signedIn;
  await navigateTo(page, "Einstellungen");
  await page.getByRole("link", { name: /^Erinnerungen per E-Mail/ }).click();
  await expect(page.getByRole("heading", { name: "Erinnerungen per E-Mail", level: 2 })).toBeVisible();

  const reminders = page.getByRole("switch", { name: "Erinnerungen per E-Mail" });
  await expect(reminders).not.toBeChecked();
  await expect(page.getByTestId("reminder-emails-unavailable")).toContainText("noch nicht eingerichtet");

  const saved = page.waitForResponse((r) => r.url().endsWith("/api/workspace/settings") && r.request().method() === "PATCH");
  await reminders.click();
  expect((await saved).status()).toBe(200);
  await expect(reminders).toBeChecked();

  await page.reload();
  await expect(page.getByRole("switch", { name: "Erinnerungen per E-Mail" })).toBeChecked();
  const events = await apiCall<{ type: string; payload: unknown }[]>(page, "GET", "/api/events?entity_type=workspace");
  expect(events.filter((e) => e.type === "workspace.settings_changed").map((e) => e.payload)).toEqual([
    { changes: { reminder_emails: true }, consented_by: null },
  ]);
});

// Hinweis-Modus (phase 10 §7.40, D556, Luis 8 Dec 2026): its row and panel are gone from the
// screen; the stored setting and its route stay, so the plan's explanation still follows the mode.
test("the Hinweis-Modus is no longer on the screen, its stored setting stays", async ({ page, signedIn }) => {
  void signedIn;
  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "Einstellungen", level: 1 })).toBeVisible();
  await expect(page.getByRole("link", { name: /^KI-Schalter/ })).toBeVisible();
  await expect(page.getByText("Hinweis-Modus")).toHaveCount(0);
  // An old link to the panel opens nothing.
  await page.goto("/settings#d-setting-advice");
  await expect(page.getByRole("complementary")).toHaveCount(0);
  const settings = await apiCall<{ advice_mode: string }>(page, "GET", "/api/workspace/settings");
  expect(settings.advice_mode).toBe("own_use");
  await apiCall(page, "PATCH", "/api/workspace/settings", { advice_mode: "generic" });
  expect((await apiCall<{ advice_mode: string }>(page, "GET", "/api/workspace/settings")).advice_mode).toBe("generic");
});

// The first page: the household card on top, one card per group, the state on the right of each
// row (frame 1); nothing is on but the household's own passkey.
test("the first page shows each row's state on the right", async ({ page, signedIn }) => {
  void signedIn;
  await page.goto("/settings");
  const row = (name: RegExp) => page.getByRole("link", { name });
  await expect(page.getByRole("link", { name: /^Euer Haushalt/ })).toContainText("1 Mitglied");
  await expect(page.getByRole("link", { name: /^Euer Haushalt/ })).toContainText("1 Passkey");
  await expect(row(/^Passkeys und Mitglieder/)).toContainText("1 · 1");
  await expect(row(/^KI-Schalter/)).toContainText("0 von 3 an");
  await expect(row(/^Erinnerungen per E-Mail/)).toContainText("aus");
  await expect(row(/^Posteingang per Mail/)).toContainText("aus");
  await expect(row(/^Darstellung/)).toContainText("Wie das Gerät");
  await expect(row(/^Sprache/)).toContainText("Deutsch");
  // No connection yet: the card says so in one line.
  await expect(page.getByText("Noch keine Bankverbindung")).toBeVisible();
  // No sideways scroll on a phone.
  await page.setViewportSize({ width: 320, height: 800 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);

  await page.setViewportSize({ width: 1280, height: 900 });
  await row(/^KI-Schalter/).click();
  await page.getByRole("switch", { name: "Mieterdokumente von der KI lesen lassen" }).click();
  await expect(page.getByRole("switch", { name: "Mieterdokumente von der KI lesen lassen" })).toBeChecked();
  // The state on the page follows the saved switch at once, without a reload.
  await expect(row(/^KI-Schalter/)).toContainText("1 von 3 an");
});

// Darstellung (frame 2): the choice applies at once and the row's state follows it.
test("the appearance choice applies at once and is the row's state", async ({ page, signedIn }) => {
  void signedIn;
  await page.goto("/settings");
  await page.getByRole("link", { name: /^Darstellung/ }).click();
  await page.getByRole("radio", { name: "Dunkel" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await expect(page.getByRole("link", { name: /^Darstellung/ })).toContainText("Dunkel");
  await page.getByRole("radio", { name: "Wie das Gerät" }).click();
  await expect(page.locator("html")).not.toHaveAttribute("data-theme", /.+/);
});

/** A German IBAN with valid check digits for a made-up account number. */
function iban(number: number): string {
  const bban = `10000000${String(number).padStart(10, "0")}`;
  const check = 98 - Number(BigInt(`${bban}131400`) % 97n);
  return `DE${String(check).padStart(2, "0")}${bban}`;
}

/** The owner's database URL of the e2e database, as psql takes it. */
async function ownerUrl(): Promise<string> {
  const { stdout } = await run(path.join(repoScripts, "e2e-db.sh"), ["env"], { encoding: "utf8" });
  const line = stdout.split("\n").find((entry) => entry.startsWith("HAUSBUCH_ADMIN_DATABASE_URL="));
  if (!line) throw new Error("e2e-db.sh env printed no owner URL");
  return line.slice(line.indexOf("=") + 1).replace("postgresql+psycopg://", "postgresql://");
}

/** An account with a bank connection, both through the API; returns the account's id and the
 * connection's. */
async function connectedAccount(page: Page, label: string, bank: string, number: number, bankCode: string) {
  const account = await apiCall<{ id: string }>(page, "POST", "/api/accounts", {
    label,
    bank,
    iban: iban(number),
    opening_balance: "0.00",
    opening_balance_on: "2026-03-31",
  });
  const connection = await apiCall<{ id: string }>(page, "POST", `/api/accounts/${account.id}/bank-connection`, {
    account_id: account.id,
    bank_code: bankCode,
    fints_url: "https://fints.example.org/fints",
    login_name: "loginname-xyz",
  });
  return { account: account.id, connection: connection.id };
}

/** A finished run the worker would have written (the API only starts one): as the schema owner, inside the
 * test's own workspace (row-level security). A refusal also carries the bank's code on its event. */
async function storeRun(
  workspaceId: string,
  ids: { account: string; connection: string },
  status: "done" | "failed",
  finished: string,
  refusal?: string,
): Promise<void> {
  const failed = status === "failed";
  const sql =
    `SELECT set_config('app.workspace_id', '${workspaceId}', false); ` +
    `INSERT INTO bank_sync (workspace_id, account_id, connection_id, trigger, status, error_code, started_at, finished_at) ` +
    `VALUES ('${workspaceId}', '${ids.account}', '${ids.connection}', 'scheduled', '${status}', ${failed ? "'bank.refused'" : "NULL"}, '${finished}', '${finished}'); ` +
    // a successful run stamps its connection, as the worker does
    (failed ? "" : `UPDATE bank_connection SET last_sync_at = '${finished}' WHERE id = '${ids.connection}'; `) +
    (failed
      ? `INSERT INTO event (workspace_id, type, entity_type, entity_id, recorded_at, actor_type, actor_id, correlation_id, payload) ` +
        `VALUES ('${workspaceId}', 'account.sync_failed', 'account', '${ids.account}', '${finished}', 'system', 'system', gen_random_uuid(), ` +
        `jsonb_build_object('sync_id', (SELECT id::text FROM bank_sync WHERE account_id = '${ids.account}' ORDER BY created_at DESC LIMIT 1), ` +
        `'error_code', 'bank.refused', 'response_code', '${refusal}'));`
      : "");
  await run("psql", [await ownerUrl(), "-X", "-q", "-v", "ON_ERROR_STOP=1", "-c", sql]);
}

// Bankverbindungen (D557, frames 1 and 9): GET /bank-connections, one read for every bank; a
// refused one shows „Abruf abgelehnt“ and a way to its account, its reason in the panel.
test("the bank connections show each bank, and a refused one with its reason and a way to its account", async ({ page, signedIn }) => {
  void signedIn;
  await page.goto("/settings");
  const me = await apiCall<{ workspace: { id: string } }>(page, "GET", "/api/auth/me");
  const fine = await connectedAccount(page, "Girokonto A", "Musterbank", 1, "10000000");
  const broken = await connectedAccount(page, "Girokonto B", "Beispielbank", 2, "20000000");
  await storeRun(me.workspace.id, fine, "done", "2026-12-08T02:00:00+00:00");
  await storeRun(me.workspace.id, broken, "failed", "2026-12-06T02:00:00+00:00", "9078");

  const read = page.waitForResponse((r) => r.url().endsWith("/api/bank-connections"));
  await page.reload();
  expect((await read).status()).toBe(200);
  const card = page.getByRole("region", { name: /^Bankverbindungen/ }).or(page.locator("section.k-card", { hasText: "Bankverbindungen" }));
  await expect(card.getByText("Musterbank")).toBeVisible();
  await expect(card.getByText("in Ordnung")).toBeVisible();
  await expect(card.getByText("Beispielbank")).toBeVisible();
  await expect(card.getByText("Abruf abgelehnt")).toBeVisible();
  await expect(card.getByRole("link", { name: "Zum Konto" })).toHaveAttribute("href", `/accounts/${broken.account}`);
  // §7.47 5 (D638): the last successful fetch, a refused latest run apart
  await expect(card.getByText(/^Zuletzt abgerufen /)).toHaveCount(1);
  await expect(card.getByText("Noch kein Abruf")).toBeVisible();
  await expect(card.getByText(/^Abgelehnt am /)).toBeVisible();

  // The card's head opens the panel: the count, the accounts and the refusal's reason.
  await page.getByRole("link", { name: /^Bankverbindungen/ }).click();
  const panel = page.getByRole("complementary", { name: "Bankverbindungen" });
  await expect(panel).toContainText("2 Banken");
  await expect(panel).toContainText("1 in Ordnung");
  await expect(panel).toContainText("1 abgelehnt");
  await expect(panel.getByText("Abruf abgelehnt · Produkt nicht registriert")).toBeVisible();
  await expect(panel.getByText("Abgelehnt am")).toBeVisible();
  await expect(panel.getByText("Die Produkt-ID steht unter Zugangsschlüssel.")).toBeVisible();
  await expect(panel.getByRole("link", { name: "Zum Konto Girokonto B" })).toHaveAttribute("href", `/accounts/${broken.account}`);
  // Never a login, PIN or key in the page.
  await expect(page.locator("body")).not.toContainText("loginname-xyz");
});

// §7.45 6: when GET /bank-connections fails, the card stays and says the read failed (before, it
// vanished without a word).
test("the bank connections card stays and says so when its read fails", async ({ page, signedIn }) => {
  void signedIn;
  await page.route(
    (url) => url.pathname === "/api/bank-connections",
    (route) => route.fulfill({ status: 500, json: { error: "internal" } }),
  );
  await page.goto("/settings");
  const card = page.locator("section.k-card", { hasText: "Bankverbindungen" });
  await expect(card).toBeVisible();
  await expect(card.getByRole("alert")).toBeVisible();
});

// Zugangsschlüssel (D561, frames 10 and 12): „Eintragen“ opens the key's panel with a password
// field; the value goes to the server once and is never shown again; „Löschen“ takes it back.
test("a key typed in the app is stored, never shown again, and can be deleted", async ({ page, signedIn }) => {
  void signedIn;
  await page.goto("/settings");
  await page.getByRole("link", { name: /^Zugangsschlüssel/ }).click();
  const key = page.getByTestId(/^app-secret-/).filter({ hasText: "Etherscan" });
  await expect(key).toContainText("Nicht gesetzt");
  await key.getByRole("link", { name: "Eintragen" }).click();
  const field = page.getByRole("textbox", { name: "Etherscan", exact: true });
  await expect(field).toHaveAttribute("type", "password");
  await expect(page.getByText("nie wieder angezeigt")).toBeVisible();
  await field.fill("typed-once-4711");
  await page.getByRole("button", { name: "Speichern" }).click();
  // Back on the list: the place of the value changed and the value is nowhere on the page.
  const saved = page.getByTestId(/^app-secret-/).filter({ hasText: "Etherscan" });
  await expect(saved).toContainText("In der App gespeichert");
  await expect(page.locator("body")).not.toContainText("typed-once-4711");
  await expect(saved.getByRole("link", { name: "Ändern" })).toBeVisible();

  acceptNextConfirm(page);
  await saved.getByRole("button", { name: "Löschen" }).click();
  await expect(page.getByTestId(/^app-secret-/).filter({ hasText: "Etherscan" })).toContainText("Nicht gesetzt");
});

// Mitglieder (D558, frames 4 and 5): inviting shows the link once in its own panel; the invitation
// is listed and can be withdrawn.
test("inviting a member shows the link once, and the open invitation can be withdrawn", async ({ page, signedIn }) => {
  void signedIn;
  await page.goto("/settings");
  await page.getByRole("link", { name: /^Passkeys und Mitglieder/ }).click();
  await page.getByRole("button", { name: "Mitglied einladen" }).click();
  const panel = page.getByRole("complementary", { name: "Mitglieder" });
  await panel.getByLabel("Name", { exact: true }).fill("Person B");
  await panel.getByLabel("E-Mail (Anmeldename)").fill(`b-${Date.now()}@example.org`);
  await panel.getByRole("button", { name: "Einladen" }).click();

  const link = page.getByRole("complementary", { name: "Einladung" });
  await expect(link).toContainText("Link bereit");
  await expect(link).toContainText("für Person B");
  await expect(link.getByTestId("enrollment-url")).toContainText("/enroll");
  await link.getByRole("button", { name: "Ausblenden" }).click();

  // Back on the members: the invitation is listed without its link, the first page counts it.
  await expect(page.getByRole("complementary", { name: "Mitglieder" })).toContainText("Offene Einladungen");
  await expect(page.getByTestId("enrollment-url")).toHaveCount(0);
  await expect(page.getByRole("link", { name: /^Euer Haushalt/ })).toContainText("1 Einladung offen");
  acceptNextConfirm(page);
  await page.getByRole("button", { name: "Zurückziehen" }).click();
  await expect(page.getByText("Offene Einladungen")).toHaveCount(0);
});
