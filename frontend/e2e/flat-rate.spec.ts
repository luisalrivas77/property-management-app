// The Nebenkostenpauschale rise test (docs/phases/phase-4.md D155): a flat_rate room whose
// Grundsteuer rose by 22 € a month since its Pauschale was set shows the card on Planung, the
// to-do „… kann steigen“ on Übersicht, a link that opens „Mietänderung“ pre-filled with the
// backend's new Pauschale, and the letter downloaded as a PDF; once that change is saved (from
// a later month), the to-do is gone and the card says the change is recorded. D155 (g): a
// Wirtschaftsplan decided for later whose passable part is unknown proposes nothing and asks for
// that one figure; typed, the rise starts with the plan. Synthetic data
// only.
import { execFile } from "node:child_process";
import path from "node:path";
import { promisify } from "node:util";

import type { Page } from "@playwright/test";

import { openTodo, overviewTodos } from "./overviewTodos";
import { apiCall, expect, test } from "./support";
import { berlinMonth } from "./berlin";

const run = promisify(execFile);

/** The Nebenkostenpauschalen panel of Immobilien (phase 10 §7.38, frame 11), loaded fresh (a goto
 * to the same URL with only a hash would not load it again), with its „Kosten und Quellen“ fold
 * opened: the full table of costs and rooms is in that fold. */
async function openFlatRates(page: Page, propertyId: string) {
  await page.goto(`/properties#d-area-${propertyId}.pauschalen`);
  await page.reload();
  const panel = page.getByRole("complementary", { name: /Nebenkostenpauschalen/ });
  await panel.getByText("Kosten und Quellen ▾").click();
  return panel;
}

/** The full table inside the panel's opened fold. */
function sourcesOf(page: Page) {
  return page.locator(".fr-sources").getByRole("region", { name: "Nebenkostenpauschalen" });
}

const address = { street: "Teststraße", house_number: "11", postal_code: "10115", city: "Berlin", country_code: "DE" };

function schedule(propertyId: string, documentId: string, year: number, quarter: string) {
  return {
    property_id: propertyId,
    kind: "grundsteuer_schedule",
    tax_year: year,
    document_id: documentId,
    value: {
      annual_amount: `${4 * Number(quarter)}.00`,
      instalments: ["02", "05", "08", "11"].map((month) => ({ due_on: `${year}-${month}-15`, amount: `${quarter}.00` })),
      rhythm: "quarterly",
    },
  };
}

test("a Grundsteuer rise shows the card, the to-do, the pre-filled change and the letter", async ({ page, signedIn }) => {
  void signedIn;
  const origin = new URL(page.url()).origin;
  const property = await apiCall<{ id: string }>(page, "POST", "/api/properties", {
    label: "Wohnung Pauschale",
    kind: "etw",
    address,
    build_year: 1994,
    notarized_on: "2024-03-15",
    purchase_date: "2024-05-01",
    purchase_price: "289000.00",
  });
  const unit = await apiCall<{ id: string }>(page, "POST", "/api/units", { property_id: property.id, label: "Zimmer 1", floor_area_m2: "14.00" });
  const tenant = await apiCall<{ id: string }>(page, "POST", "/api/tenants", { full_name: "Mieterin Beispiel" });
  const tenancy = await apiCall<{ id: string }>(page, "POST", "/api/tenancies", {
    unit_id: unit.id,
    parties: [{ tenant_id: tenant.id, role: "primary" }],
    start_date: "2024-07-01",
    rent_model: "fixed",
    operating_costs_terms: "flat_rate",
  });
  await apiCall(page, "POST", "/api/rent-schedule", {
    tenancy_id: tenancy.id,
    effective_from: "2024-07-01",
    cold_rent: "400.00",
    operating_costs_prepayment: "100.00",
    reason: "initial",
  });
  const upload = await page.request.post("/api/documents", {
    multipart: { file: { name: "Grundsteuer.pdf", mimeType: "application/pdf", buffer: Buffer.from("%PDF-1.4\n% Grundsteuer\n%%EOF\n") } },
    headers: { Origin: origin },
  });
  expect(upload.status()).toBe(201);
  const document = (await upload.json()) as { id: string };
  const inputs = `/api/properties/${property.id}/tax-inputs`;
  await apiCall(page, "POST", inputs, schedule(property.id, document.id, 2024, "120")); // 40,00 € a month
  await apiCall(page, "POST", inputs, schedule(property.id, document.id, 2025, "186")); // 62,00 € a month

  // The Nebenkostenpauschalen panel on Immobilien (phase 10 §7.6, §7.38): the card, with the room's verdict.
  const panel = await openFlatRates(page, property.id);
  // Frame 11: the flat's rise once at the top, one „Pro Zimmer“ card with the new Pauschale.
  await expect(panel.locator(".k-panel-head")).toContainText("+22,00 €");
  await expect(panel.locator(".k-panel-head")).toContainText("kann steigen");
  const roomCard = panel.getByRole("region", { name: "Zimmer 1", exact: true });
  await expect(roomCard).toContainText("122,00 €");
  await expect(roomCard).toContainText("bisher 100,00 € · +22,00 €");
  const card = sourcesOf(page);
  await expect(card).toBeVisible();
  await expect(card.getByRole("row").filter({ hasText: "Grundsteuer" }).first()).toContainText("+22,00 €");
  await expect(card.getByRole("row").filter({ hasText: "Zimmer 1" })).toContainText("kann steigen");

  // Übersicht: the to-do with its link to the pre-filled „Mietänderung“.
  await page.goto("/");
  const todos = await overviewTodos(page);
  const todo = todos.getByRole("listitem").filter({ hasText: "Nebenkostenpauschale Zimmer 1 kann steigen" });
  // The to-do's explanation is in its own panel (phase 10 §7.14), its buttons on the row and there.
  const why = await openTodo(page, todo, "Nebenkostenpauschale Zimmer 1 kann steigen");
  await expect(why).toContainText("+22,00 € pro Monat");
  await why.getByRole("link", { name: "Mietänderung" }).click();
  await expect(page).toHaveURL(`/tenancies/${tenancy.id}?mietaenderung=pauschale`);
  const change = page.getByRole("dialog", { name: "Mietänderung erfassen" });
  await expect(change.getByLabel("Nebenkostenpauschale (€ / Monat)")).toHaveValue("122,00");
  await expect(change.getByLabel("Kaltmiete (€ / Monat)")).toHaveValue("400,00");
  await expect(change.getByLabel("Gültig ab")).not.toHaveValue("");
  await change.getByRole("button", { name: "Schließen" }).click();

  // The letter: the preview names the new Pauschale, the PDF is downloaded.
  await page.getByRole("button", { name: "Schreiben erstellen" }).click();
  const letter = page.getByRole("dialog", { name: "Schreiben an den Mieter" });
  await expect(letter).toContainText("100,00 € → 122,00 €");
  await letter.getByLabel("Absender", { exact: true }).fill("Eigentümer A");
  await letter.getByLabel("Anschrift des Absenders").fill("Musterallee 1\n12345 Musterstadt");
  const download = page.waitForEvent("download");
  await letter.getByRole("button", { name: "PDF erstellen" }).click();
  expect((await download).suggestedFilename()).toMatch(/\.pdf$/);

  // Saving the pre-filled change records it from a later month: from then on the room has no
  // to-do and no letter, and the card names the recorded change.
  await page.goto(`/tenancies/${tenancy.id}?mietaenderung=pauschale`);
  const save = page.getByRole("dialog", { name: "Mietänderung erfassen" });
  await expect(save.getByLabel("Nebenkostenpauschale (€ / Monat)")).toHaveValue("122,00");
  await save.getByRole("button", { name: "Speichern" }).click();
  await expect(save).toBeHidden(); // closed once the row is saved

  await openFlatRates(page, property.id);
  const room = card.getByRole("row").filter({ hasText: "Zimmer 1" });
  await expect(room).toContainText(/Änderung ab \d{2}\.\d{2}\.\d{4} erfasst \(122,00 €\)/);
  await expect(room).not.toContainText("kann steigen");

  await page.goto("/");
  const overview = await overviewTodos(page);
  // The list is loaded once the property's other to-dos are in (it loads all at once).
  await expect(
    overview.getByRole("listitem").filter({ hasText: "Gebäudeanteil am Kaufpreis fehlt" }).filter({ hasText: "Wohnung Pauschale" }),
  ).toBeVisible();
  await expect(overview.getByRole("listitem").filter({ hasText: "Nebenkostenpauschale Zimmer 1 kann steigen" })).toHaveCount(0);
});

// --- D155 (g): a Wirtschaftsplan counts from its start, and only a known passable part ------

const repoScripts = path.resolve(import.meta.dirname, "..", "..", "scripts");

/** The owner's database URL of the e2e database, as psql takes it. */
async function ownerUrl(): Promise<string> {
  const { stdout } = await run(path.join(repoScripts, "e2e-db.sh"), ["env"], { encoding: "utf8" });
  const line = stdout.split("\n").find((entry) => entry.startsWith("HAUSBUCH_ADMIN_DATABASE_URL="));
  if (!line) throw new Error("e2e-db.sh env printed no owner URL");
  return line.slice(line.indexOf("=") + 1).replace("postgresql+psycopg://", "postgresql://");
}

/** A Wirtschaftsplan's stored reading, as the model's reading would be stored. The API cannot
 * write one (only the worker's AI reading or a hand correction of an existing one can), so the
 * test writes it as the schema owner, inside the test's own workspace (row-level security). */
async function storeReading(workspaceId: string, documentId: string, fields: Record<string, string | string[]>): Promise<void> {
  const stored = Object.fromEntries(
    Object.entries(fields).map(([name, value]) => [name, { value, confidence: "high", checks: ["validates"] }]),
  );
  const sql =
    `SELECT set_config('app.workspace_id', '${workspaceId}', false); ` +
    `INSERT INTO document_extraction (workspace_id, document_id, version, source, kind, fields) ` +
    `VALUES ('${workspaceId}', '${documentId}', 1, 'manual', 'wirtschaftsplan', $json$${JSON.stringify(stored)}$json$::jsonb);`;
  await run("psql", [await ownerUrl(), "-X", "-q", "-v", "ON_ERROR_STOP=1", "-c", sql]);
}

/** The first day of the month `months` after today's, as YYYY-MM-DD and as the app prints it. */
function firstOfMonth(months: number): { iso: string; shown: string } {
  const iso = `${berlinMonth(months)}-01`;
  const [year, month] = iso.split("-");
  return { iso, shown: `01.${month}.${year}` };
}

async function uploadPlan(page: Page, propertyId: string, workspaceId: string, title: string, fields: Record<string, string | string[]>) {
  const origin = new URL(page.url()).origin;
  const upload = await page.request.post("/api/documents", {
    multipart: { file: { name: `${title}.pdf`, mimeType: "application/pdf", buffer: Buffer.from(`%PDF-1.4\n% ${title}\n%%EOF\n`) } },
    headers: { Origin: origin },
  });
  expect(upload.status()).toBe(201);
  const document = (await upload.json()) as { id: string };
  await apiCall(page, "PUT", `/api/documents/${document.id}/typing`, {
    typing: { type: "wirtschaftsplan", title, document_date: "2024-01-10" },
  });
  await storeReading(workspaceId, document.id, fields);
  await apiCall(page, "POST", `/api/documents/${document.id}/links`, { target_type: "property", target_id: propertyId });
  return document.id;
}

test("a decided Wirtschaftsplan without its passable part asks for it, then the rise starts with the plan", async ({ page, signedIn }) => {
  void signedIn;
  const me = await apiCall<{ workspace: { id: string } }>(page, "GET", "/api/auth/me");
  const property = await apiCall<{ id: string }>(page, "POST", "/api/properties", {
    label: "Wohnung Plan",
    kind: "etw",
    address,
    build_year: 1994,
    notarized_on: "2024-03-15",
    purchase_date: "2024-05-01",
    purchase_price: "289000.00",
  });
  const unit = await apiCall<{ id: string }>(page, "POST", "/api/units", { property_id: property.id, label: "Zimmer 1", floor_area_m2: "14.00" });
  const tenant = await apiCall<{ id: string }>(page, "POST", "/api/tenants", { full_name: "Mieterin Beispiel" });
  const tenancy = await apiCall<{ id: string }>(page, "POST", "/api/tenancies", {
    unit_id: unit.id,
    parties: [{ tenant_id: tenant.id, role: "primary" }],
    start_date: "2024-07-01",
    rent_model: "fixed",
    operating_costs_terms: "flat_rate",
  });
  await apiCall(page, "POST", "/api/rent-schedule", {
    tenancy_id: tenancy.id,
    effective_from: "2024-07-01",
    cold_rent: "400.00",
    operating_costs_prepayment: "100.00",
    reason: "initial",
  });
  // The plan in force when the Pauschale was set: its passable part typed by hand (150 €).
  await uploadPlan(page, property.id, me.workspace.id, "Wirtschaftsplan 2024", {
    tax_year: "2024",
    valid_from: "2024-01-01",
    hausgeld_total_monthly: "250.00",
    hausgeld_ruecklage_monthly: "40.00",
    hausgeld_umlagefaehig_monthly: "150.00",
  });
  // A plan decided for three months from now: a higher advance, its passable part not read.
  const start = firstOfMonth(3);
  await uploadPlan(page, property.id, me.workspace.id, "Wirtschaftsplan neu", {
    tax_year: start.iso.slice(0, 4),
    valid_from: start.iso,
    hausgeld_total_monthly: "300.00",
    hausgeld_ruecklage_monthly: "40.00",
  });

  // The card says the part is missing and proposes nothing; the whole advance never counts.
  const panel = await openFlatRates(page, property.id);
  // Frame 12a: „Anteil prüfen“ opens the plan's share on top; it is missing, so it offers the hand entry.
  await panel.getByRole("link", { name: "Anteil prüfen" }).click();
  const share = page.getByRole("complementary", { name: /Umlagefähiger Anteil/ });
  await expect(share).toContainText("fehlt");
  await expect(share.getByRole("button", { name: "Anteil von Hand eintragen" })).toBeVisible();
  await openFlatRates(page, property.id);
  const card = sourcesOf(page);
  await expect(card).toContainText("Für Wirtschaftsplan neu fehlt der umlagefähige Anteil des Hausgelds");
  await expect(card.getByRole("row").filter({ hasText: "Zimmer 1" })).toContainText("offen: der umlagefähige Anteil des Hausgelds fehlt");
  await expect(card.getByRole("row").filter({ hasText: "Zimmer 1" })).not.toContainText("kann steigen");

  // Übersicht: the to-do asks for the one figure, with the button that takes it.
  await page.goto("/");
  let todos = await overviewTodos(page);
  const ask = todos.getByRole("listitem").filter({ hasText: "Umlagefähigen Anteil im Wirtschaftsplan neu eintragen" });
  await expect(ask).toBeVisible();
  await expect(todos.getByRole("listitem").filter({ hasText: "Nebenkostenpauschale Zimmer 1 kann steigen" })).toHaveCount(0);
  await ask.getByRole("button", { name: "Anteil eintragen" }).click();
  const dialog = page.getByRole("dialog", { name: "Umlagefähiger Anteil: Wirtschaftsplan neu" });
  await expect(dialog).toContainText("Hausgeld 300,00 € pro Monat");
  const field = dialog.getByLabel("Umlagefähiger Anteil (€ pro Monat)");
  await field.fill("300,00"); // more than the advance without the Rücklage (260 €): refused
  await dialog.getByRole("button", { name: "Speichern" }).click();
  await expect(dialog).toContainText("nicht höher sein als das Hausgeld ohne Rücklage");
  await field.fill("180,00");
  // The save reloads the page; wait for that reload before navigating, or the two navigations race.
  const reloaded = page.waitForEvent("load");
  await dialog.getByRole("button", { name: "Speichern" }).click();
  await reloaded;

  // Saved (the page reloaded): the rise of 30 € starts with the plan, not two months from now.
  await expect(dialog).toBeHidden();
  await page.goto("/");
  todos = await overviewTodos(page);
  await expect(todos.getByRole("listitem").filter({ hasText: "Umlagefähigen Anteil im Wirtschaftsplan neu eintragen" })).toHaveCount(0);
  const rise = todos.getByRole("listitem").filter({ hasText: "Nebenkostenpauschale Zimmer 1 kann steigen" });
  const why = await openTodo(page, rise, "Nebenkostenpauschale Zimmer 1 kann steigen");
  await expect(why).toContainText("+30,00 € pro Monat");
  await expect(why).toContainText(`frühester Beginn ist der ${start.shown}`);
  await expect(why).toContainText(`laut Wirtschaftsplan ab dem ${start.shown}`);
  await expect(why).toContainText("noch nicht fällige Erhöhung schon jetzt erklärt werden darf, entscheidet § 560 BGB");

  // The letter: from the plan's start, the reason from the plan, the PDF downloaded.
  await why.getByRole("button", { name: "Schreiben erstellen" }).click();
  const letter = page.getByRole("dialog", { name: "Schreiben an den Mieter" });
  await expect(letter).toContainText(`100,00 € → 130,00 € pro Monat, ab dem ${start.shown}`);
  await expect(letter).toContainText("beschlossen, aber noch nicht fällig");
  await letter.getByLabel("Absender", { exact: true }).fill("Eigentümer A");
  await letter.getByLabel("Anschrift des Absenders").fill("Musterallee 1\n12345 Musterstadt");
  const download = page.waitForEvent("download");
  await letter.getByRole("button", { name: "PDF erstellen" }).click();
  expect((await download).suggestedFilename()).toMatch(/\.pdf$/);
  await letter.getByRole("button", { name: "Schließen" }).click();

  // Frame 12a again: the share typed by hand says so, with „Ändern“ for a correction.
  await page.goto(`/properties#d-plananteil-${property.id}`);
  await page.reload();
  const typed = page.getByRole("complementary", { name: /Umlagefähiger Anteil/ });
  await expect(typed).toContainText("von Hand eingetragen");
  await expect(typed).toContainText("180,00 €");
  await expect(typed.getByRole("button", { name: "Ändern" })).toBeVisible();
  await openFlatRates(page, property.id);
  await expect(card.getByRole("row").filter({ hasText: "Zimmer 1" })).toContainText(`kann steigen, frühestens ab ${start.shown}`);
  await expect(card).toContainText(`gilt ab ${start.shown}`);

  // A second plan of the same start gives another part (190 €): the check does not choose,
  // one to-do names both, and the part typed there goes into both plans.
  await uploadPlan(page, property.id, me.workspace.id, "Wirtschaftsplan Neufassung", {
    tax_year: start.iso.slice(0, 4),
    valid_from: start.iso,
    hausgeld_total_monthly: "300.00",
    hausgeld_ruecklage_monthly: "40.00",
    hausgeld_umlagefaehig_monthly: "190.00",
  });
  await openFlatRates(page, property.id);
  await expect(card).toContainText("nennen aber verschiedene umlagefähige Anteile");
  await expect(card.getByRole("row").filter({ hasText: "Zimmer 1" })).toContainText("offen");
  await page.goto("/");
  todos = await overviewTodos(page);
  const settle = todos.getByRole("listitem").filter({ hasText: "Umlagefähigen Anteil klären" });
  await expect(settle).toContainText("Wirtschaftsplan neu");
  await expect(settle).toContainText("Wirtschaftsplan Neufassung");
  const settleWhy = await openTodo(page, settle, "Umlagefähigen Anteil klären");
  await expect(settleWhy).toContainText("Wirtschaftsplan Neufassung: 190,00 €");
  await expect(settleWhy).toContainText("Wirtschaftsplan neu: 180,00 €");
  await settleWhy.getByRole("button", { name: "Anteil eintragen" }).click();
  const both = page.getByRole("dialog", { name: /^Umlagefähiger Anteil: Wirtschaftsplan/ });
  await expect(both).toContainText("in jeden dieser Wirtschaftspläne eingetragen");
  await both.getByLabel("Umlagefähiger Anteil (€ pro Monat)").fill("185,00");
  const reloadedBoth = page.waitForEvent("load");
  await both.getByRole("button", { name: "Speichern" }).click();
  await reloadedBoth;
  await expect(both).toBeHidden();
  await openFlatRates(page, property.id);
  await expect(card).not.toContainText("verschiedene umlagefähige Anteile");
  await expect(card.getByRole("row").filter({ hasText: "Zimmer 1" })).toContainText(`kann steigen, frühestens ab ${start.shown}`);
});

// Review of §7.38: the share typed in its own panel (frame 12a) reloads the page's reads, so the
// list's „Nebenkostenpauschalen“ row drops its open job without a page load.
test("the share typed in its panel clears the flat-rate row's open job in place", async ({ page, signedIn }) => {
  void signedIn;
  const me = await apiCall<{ workspace: { id: string } }>(page, "GET", "/api/auth/me");
  const property = await apiCall<{ id: string }>(page, "POST", "/api/properties", {
    label: "Wohnung Anteil",
    kind: "etw",
    address,
    build_year: 1994,
    notarized_on: "2024-03-15",
    purchase_date: "2024-05-01",
    purchase_price: "289000.00",
  });
  const unit = await apiCall<{ id: string }>(page, "POST", "/api/units", { property_id: property.id, label: "Zimmer 1", floor_area_m2: "14.00" });
  const tenant = await apiCall<{ id: string }>(page, "POST", "/api/tenants", { full_name: "Mieterin Beispiel" });
  const tenancy = await apiCall<{ id: string }>(page, "POST", "/api/tenancies", {
    unit_id: unit.id,
    parties: [{ tenant_id: tenant.id, role: "primary" }],
    start_date: "2024-07-01",
    rent_model: "fixed",
    operating_costs_terms: "flat_rate",
  });
  await apiCall(page, "POST", "/api/rent-schedule", {
    tenancy_id: tenancy.id,
    effective_from: "2024-07-01",
    cold_rent: "400.00",
    operating_costs_prepayment: "100.00",
    reason: "initial",
  });
  await uploadPlan(page, property.id, me.workspace.id, "Wirtschaftsplan 2024", {
    tax_year: "2024",
    valid_from: "2024-01-01",
    hausgeld_total_monthly: "250.00",
    hausgeld_ruecklage_monthly: "40.00",
    hausgeld_umlagefaehig_monthly: "150.00",
  });
  const start = firstOfMonth(3);
  await uploadPlan(page, property.id, me.workspace.id, "Wirtschaftsplan neu", {
    tax_year: start.iso.slice(0, 4),
    valid_from: start.iso,
    hausgeld_total_monthly: "250.00",
    hausgeld_ruecklage_monthly: "40.00",
  });

  await page.goto(`/properties#d-property-${property.id}`);
  await page.getByText("Alle 10 Bereiche ▾").click();
  const row = page.getByRole("link").filter({ hasText: "Nebenkostenpauschalen" });
  await expect(row).toContainText("1 Pauschale offen");
  await row.click();
  await page.getByRole("complementary", { name: /Nebenkostenpauschalen/ }).getByRole("link", { name: "Anteil prüfen" }).click();
  const share = page.getByRole("complementary", { name: /Umlagefähiger Anteil/ });
  await share.getByRole("button", { name: "Anteil von Hand eintragen" }).click();
  const dialog = page.getByRole("dialog", { name: "Umlagefähiger Anteil: Wirtschaftsplan neu" });
  await dialog.getByLabel("Umlagefähiger Anteil (€ pro Monat)").fill("150,00"); // as before: nothing rises
  await dialog.getByRole("button", { name: "Speichern" }).click();
  await expect(dialog).toBeHidden();
  await expect(share).toContainText("von Hand eingetragen");
  // Back to the flat's panel without a page load (§7.41 (b): „Zur Wohnung“ is inside it): the row
  // no longer counts an open job.
  await page.evaluate((id) => {
    window.location.hash = `d-property-${id}`;
  }, property.id);
  await page.getByText("Alle 10 Bereiche ▾").click();
  await expect(row).toBeVisible();
  await expect(row).not.toContainText("offen");
});
