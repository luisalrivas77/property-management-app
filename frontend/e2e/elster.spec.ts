// Über ELSTER abgeben and Einstellungen › ELSTER (phase 12 step 5, docs/phases/phase-12.md §10,
// §13; mockups 35e frames 37–44, 35f frames 17a–c).
//
// Two kinds of test here:
// - Against the real API the e2e setup starts: the card's state from the real return view, the
//   panel's four steps, an identity gap filled on top of „Was noch fehlt“, Einstellungen › ELSTER
//   (the notices, the live switch with its confirm step) and a certificate upload, which this
//   machine refuses because ERiC is not installed (elster.unavailable).
// - Replayed at the network layer (page.route), because no e2e machine has ERiC and the API has
//   no switch to its fake runner: validate, the preview, the confirmations, a test send, a real
//   send, a wrong PIN on upload and on send, and the unclear outcome. The answers are the real
//   routes' answers with the fake runner (fixtures/elster-answers.json, captured from
//   backend/tests/api's ELSTER setup on 15 Dec 2026), served with this test's own owner ids.
// The PIN is a fake one; after each request its field is empty and it is in no URL and no storage.
import { readFileSync } from "node:fs";
import path from "node:path";

import type { Page, Request, Route } from "@playwright/test";

import { apiCall, expect, test } from "./support";

const YEAR = 2026;
const PIN = "e2e-pin-0000";

interface Captured {
  owners: string[];
  unknown_owner_a: string;
  fields: unknown[];
  answers: Record<string, { status: number; body: unknown }>;
}

const CAPTURED = JSON.parse(readFileSync(path.join(import.meta.dirname, "fixtures", "elster-answers.json"), "utf8")) as Captured;

async function owners(page: Page): Promise<[string, string]> {
  const a = await apiCall<{ id: string }>(page, "POST", "/api/owners", { full_name: "Ada Muster", church_tax: false });
  const b = await apiCall<{ id: string }>(page, "POST", "/api/owners", { full_name: "Bo Muster", church_tax: false });
  return [a.id, b.id];
}

/** A captured answer with this test's owner ids in place of the captured ones. */
function answer(name: string, ids: [string, string]): { status: number; body: string } {
  const found = CAPTURED.answers[name];
  if (!found) throw new Error(`no captured answer ${name}`);
  let text = JSON.stringify(found.body).replace('"@fields"', JSON.stringify(CAPTURED.fields));
  const [a, b] = CAPTURED.owners;
  text = text.replaceAll(a ?? "-", ids[0]).replaceAll(b ?? "-", ids[1]).replaceAll(CAPTURED.unknown_owner_a, ids[0]);
  return { status: found.status, body: text };
}

/** Serves the ELSTER routes from captured answers; `state` names the return view and status. */
class Replay {
  view = "return_live_off";
  status = "status_setup";
  sent: { url: string; body: Record<string, unknown> }[] = [];
  handlers = new Map<string, (request: Request) => string>();

  constructor(private readonly ids: [string, string]) {}

  async install(page: Page): Promise<void> {
    await page.route(/\/api\/(elster|tax\/\d{4}\/elster)\//, (route) => this.handle(route));
  }

  private async handle(route: Route): Promise<void> {
    const request = route.request();
    const url = new URL(request.url());
    const method = request.method();
    const key = `${method} ${url.pathname}`;
    if (method !== "GET") {
      const json = (request.headers()["content-type"] ?? "").includes("application/json");
      this.sent.push({ url: url.toString(), body: json ? ((request.postDataJSON() as Record<string, unknown> | null) ?? {}) : {} });
    }
    const handler = this.handlers.get(key);
    let name: string;
    if (handler) name = handler(request);
    else if (key === `GET /api/tax/${YEAR}/elster/return`) name = this.view;
    else if (key === "GET /api/elster/status") name = this.status;
    else if (key === "GET /api/elster/identity/owner") name = "identity_owner";
    else if (key === "GET /api/elster/identity/household") name = "identity_household";
    else if (key === `GET /api/tax/${YEAR}/elster/transmissions`) name = "transmissions_test";
    else return route.fulfill({ status: 500, body: `no replay for ${key}` });
    const served = answer(name, this.ids);
    await route.fulfill({ status: served.status, contentType: "application/json", body: served.body });
  }

  on(method: string, path: string, handler: (request: Request) => string): void {
    this.handlers.set(`${method} ${path}`, handler);
  }
}

function panel(page: Page, title: string | RegExp) {
  return page.locator(".detail-panel, .detail-sheet").filter({ has: page.getByRole("heading", { name: title }) });
}

async function pinGone(page: Page): Promise<void> {
  expect(page.url()).not.toContain(PIN);
  const stored = await page.evaluate(() => JSON.stringify({ ...window.localStorage }) + JSON.stringify({ ...window.sessionStorage }));
  expect(stored).not.toContain(PIN);
}

test("the card and its panel read the real return view; a gap is filled on top", async ({ page, signedIn }) => {
  void signedIn;
  const [ada] = await owners(page);
  await apiCall(page, "PUT", "/api/app-secrets/elster_hersteller_id", { value: "40404" });
  await page.goto(`/tax/${YEAR}?schritt=pruefen`);
  const card = page.getByRole("link", { name: /Über ELSTER abgeben/ });
  await expect(card).toBeVisible();
  // A fresh household: no certificate, notices unread, real filing off, the year not over.
  await expect(page.getByTestId("elster-card-state")).toHaveText(/\d+ Punkte fehlen noch/);
  await card.click();
  const steps = panel(page, "Über ELSTER abgeben");
  await expect(steps.getByText("Vier Schritte")).toBeVisible();
  await expect(steps.getByRole("link", { name: /Daten von ELSTER.*noch nicht verfügbar/ })).toBeVisible();
  await expect(steps.getByRole("link", { name: /Senden/ })).toContainText("gesperrt");

  await steps.getByRole("link", { name: /Was noch fehlt/ }).click();
  const missing = panel(page, "Was noch fehlt");
  await expect(missing.getByText("Es ist kein gültiges Zertifikat hochgeladen.")).toBeVisible();
  await expect(missing.getByText(/ELSTER nimmt die Erklärung 2026 erst ab dem 1\. Januar 2027 an\./)).toBeVisible();
  const gap = missing.getByTestId("elster-gap").filter({ hasText: "Die Steuer-ID von Ada Muster fehlt" });
  await expect(gap).toBeVisible();
  await gap.getByRole("link", { name: "Angaben ergänzen" }).click();
  const form = panel(page, "Angaben von Ada Muster");
  await form.getByLabel("Steuer-ID (11 Ziffern)").fill("01234567890");
  await form.getByLabel("Vorname").fill("Ada");
  await form.getByRole("button", { name: "Speichern" }).click();
  // Back on „Was noch fehlt“, the gap is gone; the id is shown masked in Einstellungen.
  await expect(panel(page, "Was noch fehlt")).toBeVisible();
  await expect(panel(page, "Was noch fehlt").getByText("Die Steuer-ID von Ada Muster fehlt")).toHaveCount(0);
  const ids = await apiCall<{ owner_id: string; masked: Record<string, string> }[]>(page, "GET", "/api/elster/identity/owner");
  expect(ids.find((r) => r.owner_id === ada)?.masked.idnr).toBe("…890");

  // „Daten von ELSTER“ waits for step 4: one line, no fetch button.
  await page.goBack();
  await panel(page, "Über ELSTER abgeben").getByRole("link", { name: /Daten von ELSTER/ }).click();
  await expect(page.getByTestId("elster-belege-unavailable")).toHaveText("Noch nicht verfügbar");
  await expect(page.getByRole("button", { name: "Daten von ELSTER abrufen" })).toHaveCount(0);
});

test("Einstellungen › ELSTER: notices, the live switch's confirm, and an upload this machine refuses", async ({ page, signedIn }) => {
  void signedIn;
  await owners(page);
  await page.goto("/settings");
  await page.getByRole("link", { name: /^ELSTER\b/ }).click();
  const settings = panel(page, "ELSTER");
  await expect(settings.getByTestId("elster-unavailable")).toBeVisible();
  await expect(settings.getByText("Nicht hochgeladen")).toBeVisible();
  await expect(settings.getByText("Steuer-ID fehlt")).toHaveCount(2);

  // The notices, read on top.
  await settings.getByRole("link", { name: "Hinweise lesen" }).click();
  const notices = panel(page, "Hinweise zu ELSTER");
  await notices.getByRole("button", { name: "Gelesen" }).click();
  await expect(notices.getByTestId("elster-notices-seen")).toBeVisible();
  await page.goBack();

  // The switch asks first; „Abbrechen“ leaves it off, „Einschalten“ turns it on.
  const toggle = panel(page, "ELSTER").getByRole("switch", { name: "Echte Abgabe erlauben" });
  await expect(toggle).toHaveAttribute("aria-checked", "false");
  await toggle.click();
  await expect(page.getByTestId("elster-live-confirm")).toBeVisible();
  await page.getByTestId("elster-live-confirm").getByRole("button", { name: "Abbrechen" }).click();
  await expect(toggle).toHaveAttribute("aria-checked", "false");
  await toggle.click();
  await page.getByTestId("elster-live-confirm").getByRole("button", { name: "Einschalten" }).click();
  await expect(toggle).toHaveAttribute("aria-checked", "true");
  expect((await apiCall<{ live: boolean }>(page, "GET", "/api/elster/status")).live).toBe(true);
  await toggle.click(); // off again needs no confirm
  await expect(toggle).toHaveAttribute("aria-checked", "false");

  // The upload: ERiC is not installed here, so the server refuses before any PIN check.
  await panel(page, "ELSTER").getByRole("link", { name: "Zertifikatsdatei hochladen" }).click();
  const upload = panel(page, "Zertifikat hochladen");
  await upload.getByTestId("elster-cert-file").setInputFiles({ name: "Zertifikat.pfx", mimeType: "application/x-pkcs12", buffer: Buffer.from("not a real certificate") });
  await upload.getByTestId("elster-pin").fill(PIN);
  await upload.getByRole("button", { name: "Zertifikat speichern" }).click();
  await expect(upload.getByText(/ELSTER ist auf diesem Server nicht eingerichtet/)).toBeVisible();
  await expect(upload.getByTestId("elster-pin")).toHaveValue("");
  await pinGone(page);
});

test("a wrong PIN on upload is said in plain words and the PIN is gone (replayed)", async ({ page, signedIn }) => {
  void signedIn;
  const ids = await owners(page);
  const replay = new Replay(ids);
  replay.status = "status_live";
  replay.on("PUT", "/api/elster/certificate", () => "cert_pin_wrong");
  await replay.install(page);
  await page.goto("/settings#d-elsterzert-neu");
  const upload = panel(page, "Zertifikat hochladen");
  await upload.getByTestId("elster-cert-file").setInputFiles({ name: "Zertifikat.pfx", mimeType: "application/x-pkcs12", buffer: Buffer.from("fake") });
  await upload.getByTestId("elster-pin").fill(PIN);
  await upload.getByRole("button", { name: "Zertifikat speichern" }).click();
  await expect(upload.getByText("Die PIN passt nicht zum Zertifikat. Nichts wurde gesendet.")).toBeVisible();
  await expect(upload.getByTestId("elster-pin")).toHaveValue("");
  await pinGone(page);
});

test("validate, preview, a test send, both ticks and the real send (replayed)", async ({ page, signedIn }) => {
  void signedIn;
  const ids = await owners(page);
  const replay = new Replay(ids);
  replay.on("POST", `/api/tax/${YEAR}/elster/validate`, () => {
    replay.view = replay.view === "return_live_off" ? "return_validated_live_off" : "return_validated";
    return replay.view;
  });
  let sends = 0;
  replay.on("POST", `/api/tax/${YEAR}/elster/send`, (request) => {
    const body = request.postDataJSON() as { test: boolean; pin: string };
    sends += 1;
    if (body.test) return "send_test";
    if (body.pin !== PIN) return "send_pin_wrong";
    replay.view = "return_filed";
    return "send_real";
  });
  replay.on("POST", `/api/tax/${YEAR}/elster/confirm`, (request) => {
    const body = request.postDataJSON() as { role: string };
    replay.view = body.role === "other_owner" ? "return_confirmed_other" : "return_confirmed";
    return replay.view;
  });
  await replay.install(page);

  await page.goto(`/tax/${YEAR}?schritt=pruefen`);
  // Real filing off: one point (the switch) is missing, a test send is open.
  await expect(page.getByTestId("elster-card-state")).toHaveText("1 Punkt fehlt noch");
  await page.goto(`/tax/${YEAR}?schritt=pruefen#d-elsterteil-${YEAR}.vorschau`);
  const preview = panel(page, "Vorschau");
  await preview.getByRole("button", { name: "Prüfen" }).click();
  await expect(preview.getByTestId("elster-draft-note")).toContainText("Gesendet wird genau diese Fassung");
  const pdf = preview.getByRole("link", { name: "Vorschau ansehen" });
  await expect(pdf).toHaveAttribute("href", /\/api\/tax\/2026\/elster\/preview\?xml_sha256=[0-9a-f]{64}$/);
  await expect(preview.getByRole("region", { name: "ESt 1 A · Hauptvordruck" })).toBeVisible();
  // „Woher?“ on top: the interest row of the flat comes from its loan (past the five-row fold).
  const anlageV = preview.getByRole("region", { name: /^Anlage V/ });
  await anlageV.getByText(/^Alle \d+ Felder/).click();
  const interest = anlageV.getByTestId("elster-field").filter({ hasText: "Bank A" });
  await interest.getByRole("link", { name: "Woher? ›" }).click();
  const whence = panel(page, "Bank A");
  await expect(whence.getByTestId("elster-field-value")).toHaveText("7.300,40 €");
  await expect(whence.getByText("Darlehen")).toBeVisible();
  await page.goBack();
  await page.goBack();

  // The test send: the same path with the test mark.
  await page.goto(`/tax/${YEAR}?schritt=pruefen#d-elsterteil-${YEAR}.senden`);
  const send = panel(page, "Senden");
  await send.getByTestId("elster-pin").fill(PIN);
  await send.getByRole("button", { name: "Testübertragung senden" }).click();
  await expect(send.getByTestId("elster-test-result")).toHaveText("Testübertragung bestanden");
  await expect(send.getByTestId("elster-pin")).toHaveValue("");
  const test = replay.sent.find((s) => s.url.endsWith("/send"));
  expect(test?.body).toMatchObject({ test: true, pin: PIN });
  await pinGone(page);

  // Real filing switched on in Einstellungen; the year is checked again.
  replay.status = "status_live";
  replay.view = "return_ready";
  await page.goto(`/tax/${YEAR}?schritt=pruefen#d-elsterteil-${YEAR}.vorschau`);
  await panel(page, "Vorschau").getByRole("button", { name: "Prüfen" }).click();
  await expect(panel(page, "Vorschau").getByTestId("elster-draft-note")).toBeVisible();
  await page.goto(`/tax/${YEAR}?schritt=pruefen#d-elsterteil-${YEAR}.senden`);
  const real = panel(page, "Senden");
  await expect(real.getByRole("button", { name: "Testübertragung senden" })).toHaveCount(0);
  const sendButton = real.getByRole("button", { name: "Verbindlich senden" });
  await expect(sendButton).toBeDisabled();
  await expect(real.getByText("Erst die Bestätigung von Bo Muster.")).toBeVisible();
  await real.getByTestId("elster-other-tick").click();
  await expect(real.getByTestId("elster-other-tick")).toBeChecked();
  await expect(real.getByTestId("elster-other-tick")).toBeDisabled();
  await expect(real.getByText(/Ada Muster hakt das ab, festgehalten am/)).toBeVisible();
  await real.getByTestId("elster-checked-all").check();
  // A wrong PIN: refused before anything leaves, said in plain words.
  await real.getByTestId("elster-pin").fill("falsch-0000");
  await sendButton.click();
  await expect(real.getByText("Die PIN passt nicht zum Zertifikat. Nichts wurde gesendet.")).toBeVisible();
  await expect(real.getByTestId("elster-pin")).toHaveValue("");
  await real.getByTestId("elster-pin").fill(PIN);
  await sendButton.click();
  await expect(panel(page, "Senden").getByTestId("elster-sent")).toHaveText("Die Erklärung ist bei ELSTER angekommen.");
  const bodies = replay.sent.filter((s) => s.url.endsWith("/send")).map((s) => s.body.test);
  expect(bodies).toEqual([true, false, false]);
  expect(sends).toBe(3);
  await pinGone(page);

  // The card on the page says filed, with the ticket; no sideways scroll on a 390 px phone.
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/tax/${YEAR}?schritt=pruefen`);
  await expect(page.getByTestId("elster-card-state")).toHaveText(/^Abgegeben am \d{2}\.\d{2}\.\d{4}$/);
  await expect(page.getByText(/^Transferticket fake/)).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.getByRole("link", { name: /Über ELSTER abgeben/ }).click();
  await expect(panel(page, /^Abgegeben am /).getByTestId("elster-ticket")).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});

test("an unclear outcome asks the tax office and takes one answer (replayed)", async ({ page, signedIn }) => {
  void signedIn;
  const ids = await owners(page);
  const replay = new Replay(ids);
  replay.status = "status_live";
  replay.view = "return_unknown";
  replay.on("POST", `/api/tax/${YEAR}/elster/resolve-unknown`, () => {
    replay.view = "resolve_not_arrived";
    return "resolve_not_arrived";
  });
  await replay.install(page);
  await page.goto(`/tax/${YEAR}?schritt=pruefen`);
  await expect(page.getByTestId("elster-card-state")).toHaveText("Unklar, ob angekommen");
  await page.getByRole("link", { name: /Über ELSTER abgeben/ }).click();
  const unknown = panel(page, "Wurde die Erklärung angenommen?");
  // D709 (5): the server's to-do names the tax office and the day; never Mein ELSTER.
  await expect(unknown.getByTestId("elster-unknown-todo")).toContainText("Bitte beim Finanzamt");
  await expect(unknown.getByText(/Mein ELSTER/)).toHaveCount(0);
  await unknown.getByRole("button", { name: "Ist nicht angekommen" }).click();
  expect(replay.sent.at(-1)?.body).toEqual({ arrived: false });
  await expect(panel(page, "Über ELSTER abgeben").getByText("Vier Schritte")).toBeVisible();
});
