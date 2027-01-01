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

import { berlinYear } from "./berlin";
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
  belegeBody: Record<string, unknown> = { tax_year: YEAR, permissions: [], fetched: {}, belege: [], items: [] };
  sent: { url: string; body: Record<string, unknown> }[] = [];
  handlers = new Map<string, (request: Request) => string>();
  rawHandlers = new Map<string, (request: Request) => { status: number; body: unknown }>();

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
    const raw = this.rawHandlers.get(key);
    if (raw) {
      const served = raw(request);
      await route.fulfill({ status: served.status, contentType: "application/json", body: JSON.stringify(served.body) });
      return;
    }
    const handler = this.handlers.get(key);
    let name: string;
    if (handler) name = handler(request);
    else if (key === `GET /api/tax/${YEAR}/elster/return`) name = this.view;
    else if (key === "GET /api/elster/status") name = this.status;
    else if (key === "GET /api/elster/identity/owner") name = "identity_owner";
    else if (key === "GET /api/elster/identity/household") name = "identity_household";
    else if (key === "GET /api/elster/identity/child" || key === "GET /api/elster/identity/supported_person") {
      await route.fulfill({ status: 200, contentType: "application/json", body: "[]" });
      return;
    } else if (key === `GET /api/tax/${YEAR}/elster/belege`) {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(this.belegeBody) });
      return;
    } else if (key === `GET /api/tax/${YEAR}/elster/transmissions`) name = "transmissions_test";
    else return route.fulfill({ status: 500, body: `no replay for ${key}` });
    const served = answer(name, this.ids);
    await route.fulfill({ status: served.status, contentType: "application/json", body: served.body });
  }

  on(method: string, path: string, handler: (request: Request) => string): void {
    this.handlers.set(`${method} ${path}`, handler);
  }

  onJson(method: string, path: string, handler: (request: Request) => { status: number; body: unknown }): void {
    this.rawHandlers.set(`${method} ${path}`, handler);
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
  await expect(steps.getByRole("link", { name: /Daten von ELSTER.*nicht abgerufen/ })).toBeVisible();
  await expect(steps.getByRole("link", { name: /Senden/ })).toContainText("gesperrt");

  await steps.getByRole("link", { name: /Was noch fehlt/ }).click();
  const missing = panel(page, "Was noch fehlt");
  await expect(missing.getByText("Es ist kein gültiges Zertifikat hochgeladen.")).toBeVisible();
  const preYearNotice = missing.getByText(/ELSTER nimmt die Erklärung 2026 erst ab dem 1\. Januar 2027 an\./);
  if (berlinYear() <= YEAR) {
    await expect(preYearNotice).toBeVisible();
  } else {
    await expect(preYearNotice).toHaveCount(0);
  }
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

  // „Daten von ELSTER“ is wired; without ERiC on this machine it shows the unavailable notice and no fetch button.
  await page.goBack();
  await panel(page, "Über ELSTER abgeben").getByRole("link", { name: /Daten von ELSTER/ }).click();
  await expect(page.getByTestId("elster-belege-unavailable")).toContainText("ELSTER ist auf diesem Server nicht eingerichtet");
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
  let signedUploaded = false;
  const signedDocId = "00000000-0000-0000-0000-000000000777";
  replay.onJson("POST", `/api/tax/${YEAR}/elster/signed-copy`, () => {
    signedUploaded = true;
    const filed = JSON.parse(answer("return_filed", ids).body) as Record<string, unknown>;
    return { status: 200, body: { ...filed, signed_copy_document_id: signedDocId } };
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
  const filedPanel = panel(page, /^Abgegeben am /);
  await expect(filedPanel.getByTestId("elster-ticket")).toBeVisible();
  // Frame 43: post-send signed Freizeichnungsdokument scan to-do with download + upload
  await expect(filedPanel.getByTestId("elster-signed-todo")).toBeVisible();
  await expect(filedPanel.getByTestId("elster-signed-download")).toHaveAttribute(
    "href",
    /\/api\/documents\/[^/]+\/original\?disposition=attachment$/,
  );
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await filedPanel.getByTestId("elster-signed-file").setInputFiles({
    name: "Freizeichnung_unterschrieben.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.from("%PDF-1.4 signed scan"),
  });
  await expect(filedPanel.getByRole("link", { name: /Unterschriebenes Freizeichnungsdokument/ })).toBeVisible();
  await expect(filedPanel.getByTestId("elster-signed-todo")).toHaveCount(0);
  expect(signedUploaded).toBe(true);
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

test("Daten von ELSTER: fetch, compare, take over differing value, and clear PIN (replayed)", async ({ page, signedIn }) => {
  void signedIn;
  const ids = await owners(page);
  const [ada, bo] = ids;
  const replay = new Replay(ids);
  replay.status = "status_live";
  replay.view = "return_ready";
  const belegId = "00000000-0000-0000-0000-000000000701";
  const appId = "00000000-0000-0000-0000-000000000801";
  const initialBelege = {
    tax_year: YEAR,
    permissions: [
      { data_owner_id: ada, fetcher_owner_id: ada, status: "genehmigt", route: "own", recorded_at: "2026-12-15T10:00:00Z" },
      { data_owner_id: bo, fetcher_owner_id: ada, status: "offen", route: "mein_elster", recorded_at: "2026-12-15T10:00:00Z" },
    ],
    fetched: {},
    belege: [],
    items: [],
  };
  const afterFetchBelege = {
    ...initialBelege,
    fetched: { [ada]: "2026-12-15T11:00:00Z" },
    belege: [
      {
        id: belegId,
        owner_id: ada,
        tax_year: YEAR,
        beleg_type: "VaSt_LStB",
        document_id: "00000000-0000-0000-0000-000000000901",
        recorded_at: "2026-12-15T11:00:00Z",
      },
    ],
    items: [
      {
        kind: "wage",
        outcome: "differs",
        owner: ada,
        fetched_ids: [belegId],
        app_ids: [appId],
        label: "Muster Logistik AG",
        differences: [{ field: "income_tax", app: "4812.00", elster: "4821.00" }],
        kept: false,
        identity_fields: [],
        values: {},
        negative: false,
      },
    ],
  };
  const afterDecideBelege = {
    ...afterFetchBelege,
    items: [
      {
        ...afterFetchBelege.items[0],
        outcome: "confirmed",
        differences: [],
      },
    ],
  };
  replay.belegeBody = initialBelege;
  replay.onJson("POST", `/api/tax/${YEAR}/elster/belege/fetch`, () => {
    replay.belegeBody = afterFetchBelege;
    return {
      status: 200,
      body: {
        transmission_id: "00000000-0000-0000-0000-000000000601",
        outcome: "ok",
        fetched: 1,
        view: afterFetchBelege,
      },
    };
  });
  replay.onJson("POST", `/api/tax/${YEAR}/elster/belege/decide`, () => {
    replay.belegeBody = afterDecideBelege;
    return { status: 200, body: afterDecideBelege };
  });
  await replay.install(page);

  await page.goto(`/tax/${YEAR}?schritt=pruefen`);
  await page.getByRole("link", { name: /Über ELSTER abgeben/ }).click();
  await panel(page, "Über ELSTER abgeben").getByRole("link", { name: /Daten von ELSTER/ }).click();
  const dataPanel = panel(page, "Daten von ELSTER");
  await expect(dataPanel.getByTestId("elster-belege-body")).toBeVisible();
  await expect(dataPanel.getByText("Wartet auf Freigabe von Bo Muster")).toBeVisible();

  await dataPanel.getByTestId("elster-belege-pin").fill(PIN);
  await dataPanel.getByTestId("elster-belege-fetch").click();
  await expect(dataPanel.getByTestId("elster-belege-pin")).toHaveValue("");
  await pinGone(page);
  await expect(dataPanel.getByTestId("elster-beleg-differs")).toContainText("Muster Logistik AG");
  await expect(dataPanel.getByTestId("elster-beleg-differs")).toContainText("4.812,00");
  await expect(dataPanel.getByTestId("elster-beleg-differs")).toContainText("4.821,00");

  await dataPanel.getByTestId("elster-beleg-take-over").click();
  await expect(dataPanel.getByTestId("elster-beleg-confirmed")).toContainText("von ELSTER bestätigt");
  expect(replay.sent.at(-1)?.body).toMatchObject({ beleg_id: belegId, decision: "take_over", return_input_id: appId });
});

test("Einstellungen › ELSTER: child and supported-person identity forms save masked values and contributors", async ({ page, signedIn }) => {
  void signedIn;
  await owners(page);
  await apiCall(page, "POST", "/api/return-inputs", {
    kind: "child",
    tax_year: YEAR,
    owner_id: null,
    value: { born_on: "2026-03-14" },
  });
  await apiCall(page, "POST", "/api/return-inputs", {
    kind: "supported_person",
    tax_year: YEAR,
    owner_id: null,
    value: { relationship: "Mutter", household_size: 1 },
  });

  await page.goto("/settings");
  await page.getByRole("link", { name: /^ELSTER\b/ }).click();
  const settings = panel(page, "ELSTER");
  await expect(settings.getByRole("link", { name: /1\. Kind/ })).toBeVisible();
  await expect(settings.getByRole("link", { name: /1\. unterstützte Person/ })).toBeVisible();

  // Fill child identity
  await settings.getByRole("link", { name: /1\. Kind/ }).click();
  const childForm = panel(page, /Angaben: 1\. Kind/);
  await childForm.getByTestId("elster-id-first_name").fill("Cleo");
  await childForm.getByTestId("elster-id-idnr").fill("01234567890");
  await childForm.getByTestId("elster-id-familienkasse").fill("Familienkasse Musterstadt");
  await childForm.getByTestId("elster-id-relation_a").selectOption("1");
  await childForm.getByTestId("elster-id-relation_b").selectOption("1");
  await childForm.getByRole("button", { name: "Speichern" }).click();
  await expect(panel(page, "ELSTER").getByRole("link", { name: /Cleo/ })).toBeVisible();

  // Fill supported-person identity + 2026 contributor
  await panel(page, "ELSTER").getByRole("link", { name: /1\. unterstützte Person/ }).click();
  const spForm = panel(page, /Unterstützte Person:/);
  await spForm.getByTestId("elster-id-name").fill("Muster, Erika");
  await spForm.getByTestId("elster-id-idnr").fill("02234567890");
  await spForm.getByTestId("elster-id-birth_date").fill("1955-05-10");
  await spForm.getByTestId("elster-id-address").fill("Hauptstr. 1, 10115 Berlin");
  await spForm.getByTestId("elster-add-contributor").click();
  await spForm.getByTestId("elster-contributor-0").fill("Max Muster, Nebenstr. 2, 10115 Berlin");
  await spForm.getByRole("button", { name: "Speichern" }).click();
  await expect(panel(page, "ELSTER").getByRole("link", { name: /Muster, Erika/ })).toBeVisible();

  const savedSp = await apiCall<{ masked: Record<string, string>; contributors: Record<string, string[]> }[]>(
    page,
    "GET",
    "/api/elster/identity/supported_person",
  );
  expect(savedSp[0]?.masked.idnr).toBe("…890");
  expect(savedSp[0]?.masked.name).toBe("Muster, Erika");
  expect(savedSp[0]?.contributors[String(YEAR)]).toEqual(["Max Muster, Nebenstr. 2, 10115 Berlin"]);
});
