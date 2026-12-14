// Steuern as one guided path of four steps (phase 10 §7.6, D290, mockup 22b; four since the
// Jahresfragen folded into „Eure Angaben“, §7.8 (b), D294). For a household with one flat: the
// start page with its progress, deadline, „Jetzt dran“, the four steps and
// the forms line; the Immobilie step's rows with their ⓘ; an old bookmark to one of those
// inputs opening the step; Prüfen und abgeben with its points opened one at a time in the panel
// („Später“) and the ELSTER button greyed with its reason; the Anlage V view
// keeping its field sheet and archive; and the start page in English. Synthetic data only.
import type { Page } from "@playwright/test";

import { apiCall, expect, test } from "./support";

const YEAR = 2026;
const LABEL = "Wohnung Leitfaden";
const address = { street: "Teststraße", house_number: "21", postal_code: "10115", city: "Berlin", country_code: "DE" };

function pointPanel(page: Page, name: string | RegExp) {
  return page.getByRole("complementary", { name }).or(page.getByRole("dialog", { name }));
}

test("Steuern leads through four steps, one point at a time", async ({ page, signedIn }) => {
  void signedIn;
  const property = await apiCall<{ id: string }>(page, "POST", "/api/properties", {
    label: LABEL,
    kind: "etw",
    address,
    build_year: 1994,
    notarized_on: "2024-03-15",
    purchase_date: "2024-05-01",
    purchase_price: "289000.00",
  });

  // The start page.
  await page.goto(`/tax/${YEAR}`);
  // Überblick (phase 10 §7.39, D540, D542): the head „Steuern“ with the year chips and the tabs,
  // then the result card, „Jetzt dran“, the four steps and the forms.
  await expect(page.getByRole("heading", { level: 1, name: "Steuern" })).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Formulare" }).getByRole("link", { name: "Überblick" })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await expect(page.getByText(/abgeben bis \d.* von 4 Schritten erledigt$/)).toBeVisible();
  const now = page.getByRole("region", { name: "Jetzt dran" });
  const steps = page.getByRole("region", { name: "Schritte", exact: true }).getByRole("link");
  await expect(steps).toHaveCount(4);
  await expect(steps.nth(0)).toContainText("Eure Angaben");
  await expect(steps.nth(1)).toContainText(`Immobilie: ${LABEL}`);
  await expect(steps.nth(2)).toContainText("Belege");
  await expect(steps.nth(3)).toContainText("Prüfen und abgeben");
  // The household's yearly questions are open in „Eure Angaben“, so it comes first; the
  // property's yearly questions (trips, privately paid costs, and since phase 12 step 2 the
  // holiday flat and short-term letting, proposed „Nein“ until a person confirms, and „an
  // Angehörige vermietet“, D705 (16)) count in its step.
  await expect(steps.nth(1)).toContainText("6 offen");
  // Eure Angaben's topics are open, so „Jetzt dran“ names them and walks them in order.
  await expect(now).toContainText(/Eure Angaben: \d+ Themen? offen/);
  await expect(now.getByRole("link", { name: "Der Reihe nach prüfen" })).toHaveAttribute(
    "href",
    new RegExp(`^/tax/${YEAR}\\?tab=angaben&thema=`),
  );
  await expect(steps.nth(0)).toHaveAttribute("href", `/tax/${YEAR}?tab=angaben`);
  const forms = page.getByRole("region", { name: "Formulare ansehen" });
  await expect(forms.getByRole("link", { name: new RegExp(`^Anlage V · ${LABEL}`) })).toHaveAttribute(
    "href",
    `/tax/${YEAR}?tab=anlage-v&immobilie=${property.id}`,
  );
  await expect(forms).toContainText("KAP und SO folgen später");
  await expect(page.getByText("KAP und SO · später")).toBeVisible();

  // The Immobilie step: the property's inputs as short rows, each explained behind its ⓘ.
  await steps.nth(1).click();
  await expect(page).toHaveURL(`/tax/${YEAR}?schritt=immobilie&immobilie=${property.id}`);
  await expect(page.getByRole("heading", { level: 1 })).toContainText(LABEL);
  const inputs = page.getByRole("region", { name: "Angaben zur Immobilie" });
  await expect(inputs).toContainText("Nutzungsdauer des Gebäudes");
  // Each input is a row that opens its panel (phase 10 §7.39 third pass): the form and „Warum?“.
  await inputs.getByRole("link", { name: /Nutzungsdauer des Gebäudes/ }).click();
  const usefulLife = pointPanel(page, "Nutzungsdauer des Gebäudes");
  await expect(usefulLife.getByText(/Wie viele Jahre das Gebäude abgeschrieben wird/)).toBeVisible();
  await usefulLife.getByRole("button", { name: "Schließen" }).click();

  // A bookmark to one of these inputs from before D290 (on the Anlage V page) opens the step at
  // it: its panel since the third pass of §7.39 (the old anchor names the panel, D553).
  await page.goto(`/tax/${YEAR}?immobilie=${property.id}#tax-useful-life`);
  await expect(page).toHaveURL(`/tax/${YEAR}?schritt=immobilie&immobilie=${property.id}#d-nutzung-${property.id}`);
  await expect(pointPanel(page, "Nutzungsdauer des Gebäudes")).toBeVisible();

  // Prüfen und abgeben: every open point in one list, each opened alone in the panel.
  await page.goto(`/tax/${YEAR}?schritt=pruefen`);
  const points = page.getByRole("region", { name: /Punkte? noch zu klären$/ }).getByRole("link");
  await expect(points.first()).toBeVisible();
  const total = await points.count();
  const elster = page.getByRole("button", { name: "ELSTER-Ausfüllhilfe erstellen" });
  await expect(elster).toBeDisabled();
  await expect(elster).toHaveAccessibleDescription(/^Geht, sobald/);

  const firstTitle = ((await points.first().locator(".detail-row-title").textContent()) ?? "").trim();
  await points.first().click();
  const first = pointPanel(page, firstTitle);
  await expect(first).toContainText(`Punkt 1 von ${total}`);
  // Frame 16 (§7.44 (a)): „Was zu tun ist“ holds the instruction above its button.
  await expect(first.getByText("Was zu tun ist")).toBeVisible();
  // „Später“ closes the panel; nothing is cleared.
  await first.getByRole("button", { name: "Später" }).click();
  await expect(first).toBeHidden();
  await expect(points).toHaveCount(total);
  // („Nächster Punkt“: tax-todos.spec.ts, Einnahme ohne Zuordnung.)

  // A year with every point cleared (the guide mocked as ready, since a whole finished year is
  // out of reach here): three numbered steps, „fertig“ on the form card, the result final and
  // no greyed button.
  await page.route(`**/api/tax/${YEAR}/guide`, async (route) => {
    const response = await route.fetch();
    const guide = await response.json();
    guide.ready = true;
    guide.points = [];
    guide.next_step = guide.steps.length - 1;
    guide.steps = guide.steps.map((s: Record<string, unknown>) => ({ ...s, state: "done", open: 0, waiting_from: null }));
    guide.steps_done = guide.steps.length;
    guide.documents = (guide.documents ?? []).map((d: Record<string, unknown>) => ({ ...d, status: "present" }));
    guide.forms = (guide.forms ?? []).map((f: Record<string, unknown>) => ({ ...f, open: 0 }));
    await route.fulfill({ response, json: guide });
  });
  await page.reload();
  const ready = page.getByRole("region", { name: "Bereit zum Abgeben" });
  // Three numbered rows (mockup 35e frame 17, §7.39 third pass; an ordered list until then).
  await expect(ready.locator(".tax-k-row")).toHaveCount(3);
  await expect(ready).toContainText("ELSTER-Ausfüllhilfe öffnen");
  await expect(ready).toContainText("In „Mein ELSTER“ übertragen");
  await expect(ready).toContainText("Archiv speichern");
  await expect(page.getByRole("region", { name: "Formulare" })).toContainText("fertig");
  await expect(page.getByText("Alle Punkte sind geklärt.")).toBeVisible();
  await expect(page.getByRole("button", { name: "ELSTER-Ausfüllhilfe erstellen" })).toHaveCount(0);
  await page.unrouteAll({ behavior: "ignoreErrors" });

  // The Anlage V view is a view: its field sheet and archive stay, and „Alle Schritte“ leads back.
  await page.goto(`/tax/${YEAR}?tab=anlage-v&immobilie=${property.id}`);
  await expect(page.getByText("Ausfüllhilfe PDF").first()).toBeVisible();
  await expect(page.getByText("Archiv ZIP").first()).toBeVisible();
  await page.getByRole("link", { name: "Alle Schritte", exact: true }).click();
  await expect(page).toHaveURL(`/tax/${YEAR}`);

  // In English (phase 10 D284).
  await page.evaluate(() => window.localStorage.setItem("hausbuch.locale", "en"));
  await page.reload();
  await expect(page.getByText(/of 4 steps done$/)).toBeVisible();
  await expect(page.getByRole("region", { name: "Next up" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Steps", exact: true }).getByRole("link").nth(3)).toContainText("Check and file");
  await page.goto(`/tax/${YEAR}?schritt=pruefen`);
  await expect(page.getByRole("button", { name: "Make the ELSTER filling aid" })).toBeDisabled();
});

// §7.45 4: on the phone the cards of a step page never touch. Before, the Immobilie step's cards
// sat in the detail layout's main column with no gap, and on Belege and Prüfen the step page's
// `.card { margin: 0 }` beat the stack's spacing for „Alle Unterlagen“ and the ELSTER card.
test("a step page's cards keep a gap between them on the phone", async ({ page, signedIn }) => {
  void signedIn;
  const property = await apiCall<{ id: string }>(page, "POST", "/api/properties", {
    label: LABEL,
    kind: "etw",
    address,
    build_year: 1994,
    notarized_on: "2024-03-15",
    purchase_date: "2024-05-01",
    purchase_price: "289000.00",
  });
  await page.setViewportSize({ width: 390, height: 844 });
  for (const step of [`immobilie&immobilie=${property.id}`, "belege", "pruefen"]) {
    await page.goto(`/tax/${YEAR}?schritt=${step}`);
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    const cards = page.locator(".tax-k-steppage :is(.card, .k-card):not(:is(.card, .k-card) *)");
    await expect(cards.nth(1)).toBeVisible();
    const boxes = await cards.evaluateAll((all) =>
      all
        .filter((c) => (c as HTMLElement).offsetParent !== null)
        .map((c) => {
          const r = c.getBoundingClientRect();
          return { top: r.top, bottom: r.bottom };
        }),
    );
    expect(boxes.length, step).toBeGreaterThan(1);
    for (let i = 1; i < boxes.length; i += 1) {
      const gap = boxes[i]!.top - boxes[i - 1]!.bottom;
      expect(gap, `${step}: card ${i} below card ${i - 1}`).toBeGreaterThanOrEqual(8);
    }
  }
});
