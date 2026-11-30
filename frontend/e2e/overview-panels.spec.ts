// Übersicht's panels (phase 10 §7.14): the panel „Nettovermögen“ (mockup 33h frame 2) with its
// parts, the month-ends so far and each month-end's own panel (33h frame 3: the month before,
// what was saved and the value change, then where the value change came from); and the panel
// „Grenzen“ (33k frame 8) saving the household's own limits and going back to the standard.
// The health panel's three calculations are in financial-health.spec.ts. GET /net-worth/overview,
// /net-worth/parts, /health and the scenario history are mocked; every other read is the real API
// of a fresh workspace. Synthetic figures only.
import type { Page, Route } from "@playwright/test";

import type { components } from "../src/api/types";
import { expect, test } from "./support";

type Health = components["schemas"]["Health"];
type NetWorth = components["schemas"]["NetWorth"];
type NetWorthParts = components["schemas"]["NetWorthParts"];
type HouseholdScenario = components["schemas"]["HouseholdScenario"];
type HouseholdScenarioCreate = components["schemas"]["HouseholdScenarioCreate"];
type Verdict = components["schemas"]["Verdict"];

const WORKSPACE = "00000000-0000-4000-8000-000000000001";

const TODAY: NetWorth = {
  on: "2026-11-20",
  total: "105000.00",
  by_class: { bank: "20000.00", depot: "60000.00", crypto: "5000.00", property: "250000.00", liabilities: "-230000.00" },
  by_owner: {},
  property_estimate: "250000.00",
  loan_balances: "230000.00",
  property_net: "20000.00",
  stale_positions: 0,
  unvalued_positions: 0,
  lines: [],
};

const PARTS: NetWorthParts = {
  on: "2026-11-20",
  total: "105000.00",
  investments: "85000.00",
  assets_total: "315000.00",
  reserve_depots: 0,
  reserve: "15000.00",
  other: "5000.00",
  months: [
    { month_end: "2026-08-31", value_change: null, kinds: null, rest: null, gap: null },
    { month_end: "2026-09-30", value_change: "500.00", kinds: null, rest: null, gap: "started" },
    {
      month_end: "2026-10-31",
      value_change: "700.00",
      kinds: [
        { kind: "depot", change: "400.00" },
        { kind: "crypto", change: "300.00" },
      ],
      rest: "0.00",
      gap: null,
    },
  ],
};

/** Three stored month-ends: October changes against September, September against August. */
function health(verdict: Verdict | null = null): Health {
  return {
    as_of: "2026-11-20",
    window: { months: ["2026-08", "2026-09", "2026-10"], enough: true },
    todos: [],
    verdict,
    series: [
      { month_end: "2026-08-31", total: "100000.00" },
      { month_end: "2026-09-30", total: "102000.00", change: "2000.00", saved: "1500.00", other: "500.00" },
      { month_end: "2026-10-31", total: "104500.00", change: "2500.00", saved: "1800.00", other: "700.00" },
    ],
  };
}

const VERDICT: Verdict = {
  word: "good",
  weakest: "reserve",
  line: "Am knappsten: die Reserve reicht für 3,1 von 6 Monaten.",
  parts: [
    {
      figure: "savings_rate",
      state: "good",
      value: "0.2500",
      good: "0.10",
      strained: "0",
      good_origin: "default",
      strained_origin: "default",
      origin: "default",
      no_loan: false,
      question: "Gebt ihr weniger aus, als ihr verdient?",
      headline: "Ja, ein Viertel bleibt übrig.",
      why: "Warum",
      reference: "Bezugspunkt",
    },
    {
      figure: "reserve",
      state: "ok",
      amount: "12000.00",
      months: "3.08",
      target: "23400.00",
      gap: "11400.00",
      target_months: "6",
      strained: "0.5",
      strained_amount: "11700.00",
      strained_origin: "default",
      origin: "default",
      no_loan: false,
      question: "Könnt ihr eine Überraschung auffangen?",
      headline: "Zum Teil: die Reserve liegt unter eurem Ziel.",
      why: "Warum",
      reference: "Bezugspunkt",
    },
    {
      figure: "debt_service_ratio",
      state: "good",
      no_loan: true,
      question: "Tragt ihr euren Kredit bequem?",
      headline: "Ihr habt keinen Kredit.",
      why: "Warum",
      reference: "Bezugspunkt",
    },
  ],
  todos: [],
};

async function serve(page: Page, path: string, body: () => unknown): Promise<void> {
  await page.route(
    (url) => url.pathname === path,
    (route: Route) => (route.request().method() === "GET" ? route.fulfill({ json: body() }) : route.fallback()),
  );
}

/** The scenario history and its writes: each POST becomes a row of the history, as the API keeps
 * it (append-only), so the default in force is the newest one nothing supersedes. */
async function scenarios(page: Page): Promise<HouseholdScenarioCreate[]> {
  const posted: HouseholdScenarioCreate[] = [];
  const rows: HouseholdScenario[] = [];
  await page.route(
    (url) => url.pathname === "/api/household-scenarios",
    async (route: Route) => {
      if (route.request().method() === "POST") {
        const body = route.request().postDataJSON() as HouseholdScenarioCreate;
        posted.push(body);
        const row: HouseholdScenario = {
          ...body,
          id: `00000000-0000-4000-8000-00000000092${posted.length}`,
          workspace_id: WORKSPACE,
          created_at: "2026-11-20T09:00:00Z",
          created_by: null,
        };
        rows.push(row);
        return route.fulfill({ status: 201, json: row });
      }
      return route.fulfill({ json: rows });
    },
  );
  return posted;
}

function panelNamed(page: Page, name: string) {
  return page.getByRole("dialog", { name }).or(page.getByRole("complementary", { name }));
}

test("the net worth panel adds up its parts, lists the month-ends and opens each month-end's own panel", async ({ page, signedIn }) => {
  void signedIn;
  await serve(page, "/api/net-worth/overview", () => ({ today: TODAY }));
  await serve(page, "/api/net-worth/parts", () => PARTS);
  await serve(page, "/api/health", () => health());
  await serve(page, "/api/health/net-worth-series", () => []);

  await page.goto("/");
  const tiles = page.getByRole("region", { name: "Auf einen Blick" });
  // The green card (33k frame 1): today's total and the last month-end's change.
  const card = tiles.getByRole("link", { name: /^Nettovermögen/ });
  await expect(card).toContainText(/105\.000(,00)?\s€/);
  await expect(card).toContainText(/\+2\.500(,00)?\s€/);
  await card.click();
  await expect(page).toHaveURL(/#d-kachel-nettovermoegen$/);

  const panel = panelNamed(page, "Nettovermögen");
  // Step 1: the server's parts as one calculation.
  const have = panel.getByRole("table", { name: "1 · Was ihr habt" });
  await expect(have).toContainText("Eure Anlagen");
  await expect(have).toContainText(/85\.000(,00)?\s€/);
  await expect(have).toContainText("Reserve");
  await expect(have).toContainText(/15\.000(,00)?\s€/);
  await expect(have).toContainText("Übrige Konten und Schulden");
  await expect(have).toContainText(/5\.000(,00)?\s€/);
  await expect(have).toContainText(/105\.000(,00)?\s€/);

  // Step 2: the month-ends, newest first, each opening its own panel.
  await expect(panel.getByRole("heading", { name: "2 · Bisher · Monatsende" })).toBeVisible();
  const october = panel.getByRole("link", { name: /Oktober 2026/ });
  await expect(october).toContainText(/104\.500(,00)?\s€/);
  await expect(october).toContainText(/gespart \+1\.800(,00)?\s€/);
  await expect(panel.getByRole("link", { name: /September 2026/ })).toBeVisible();
  // Three month-ends fit, so there is nothing to expand (and no link out of the panel any more).
  await expect(panel.getByRole("button", { name: /Monate zeigen/ })).toHaveCount(0);
  await expect(panel.getByRole("link", { name: /Alle 3 Monate/ })).toHaveCount(0);

  await october.click();
  await expect(page).toHaveURL(/#d-kachel-monat-2026-10-31$/);
  const month = panelNamed(page, "Ende Oktober 2026");
  // The month before + saved + value change = the month-end, all the server's (33h frame 3).
  const changed = month.getByRole("table", { name: "1 · Was sich im Oktober geändert hat" });
  await expect(changed).toContainText("Ende September 2026");
  await expect(changed).toContainText(/102\.000(,00)?\s€/);
  await expect(changed).toContainText("Gespart");
  await expect(changed).toContainText(/1\.800(,00)?\s€/);
  await expect(changed).toContainText("Wert der Anlagen");
  await expect(changed).toContainText(/700(,00)?\s€/);
  await expect(changed).toContainText(/104\.500(,00)?\s€/);
  // Where the value change came from, per kind, with the total.
  await expect(month).toContainText("2 · Woher die Wertänderung kam");
  await expect(month).toContainText(/ETF\s*\+400(,00)?\s€/);
  await expect(month).toContainText(/Krypto\s*\+300(,00)?\s€/);
  await expect(month).toContainText(/Wertänderung gesamt\s*\+700(,00)?\s€/);
  await expect(month).not.toContainText("Übrige");
  await expect(month.getByRole("link", { name: /Oktober 2026 ansehen/ })).toHaveAttribute("href", "/household?monat=2026-10");

  // A month whose kinds cannot be told apart shows the total with its reason.
  await page.goto("/#d-kachel-monat-2026-09-30");
  const september = panelNamed(page, "Ende September 2026");
  await expect(september.getByRole("table", { name: "1 · Was sich im September geändert hat" })).toContainText("Ende August 2026");
  await expect(september).toContainText(/Wertänderung gesamt\s*\+500(,00)?\s€/);
  await expect(september).toContainText("Ein Depot oder eine Wallet beginnt in diesem Monat, daher nur die Summe.");

  // The first month-end has nothing before it to compare with.
  await page.goto("/#d-kachel-monat-2026-08-31");
  const august = panelNamed(page, "Ende August 2026");
  await expect(august).toContainText("Euer erstes Monatsende: davor gibt es nichts zu vergleichen.");
  await expect(august.getByRole("table")).toHaveCount(0);
});

/** The panel stack in history.state (lib/detailHash.ts): its hashes from the first panel on. */
async function stackOf(page: Page): Promise<string[] | null> {
  return page.evaluate(() => {
    const state = window.history.state as { hausbuchDetail?: { stack?: string[] } } | null;
    return state?.hausbuchDetail?.stack ?? null;
  });
}

for (const width of [1440, 390]) {
  test(`a panel opened from a panel stacks on it: „‹ parent“ and back return, ✕ closes them all (${width} px)`, async ({ page, signedIn }) => {
    void signedIn;
    await serve(page, "/api/net-worth/overview", () => ({ today: TODAY }));
    await serve(page, "/api/net-worth/parts", () => PARTS);
    await serve(page, "/api/health", () => health(VERDICT));
    await serve(page, "/api/health/net-worth-series", () => []);
    await scenarios(page);
    await page.setViewportSize({ width, height: 900 });

    await page.goto("/");
    const tiles = page.getByRole("region", { name: "Auf einen Blick" });
    const card = tiles.getByRole("link", { name: /^Nettovermögen/ });
    await card.click();
    await expect(page).toHaveURL(/\/#d-kachel-nettovermoegen$/);
    const netWorth = panelNamed(page, "Nettovermögen");

    // A month-end opened from the net worth's panel: its back button names the parent.
    await netWorth.getByRole("link", { name: /Oktober 2026/ }).click();
    await expect(page).toHaveURL(/#d-kachel-monat-2026-10-31$/);
    const month = panelNamed(page, "Ende Oktober 2026");
    await expect(month).toBeVisible();
    expect(await stackOf(page)).toEqual(["#d-kachel-nettovermoegen", "#d-kachel-monat-2026-10-31"]);
    await month.getByRole("button", { name: "Nettovermögen" }).click();
    await expect(page).toHaveURL(/#d-kachel-nettovermoegen$/);
    await expect(netWorth).toBeVisible();
    await expect(netWorth.getByRole("button", { name: "Übersicht" })).toHaveCount(width < 1100 ? 1 : 0);

    // The browser's back button does the same.
    await netWorth.getByRole("link", { name: /Oktober 2026/ }).click();
    await expect(month).toBeVisible();
    await page.goBack();
    await expect(page).toHaveURL(/#d-kachel-nettovermoegen$/);
    await expect(netWorth).toBeVisible();

    // ✕ closes the whole stack: no panel hash is left, and back leaves no panel behind.
    await netWorth.getByRole("link", { name: /Oktober 2026/ }).click();
    await expect(month).toBeVisible();
    await month.getByRole("button", { name: "Schließen" }).click();
    await expect(month).toHaveCount(0);
    await expect(netWorth).toHaveCount(0);
    await expect(page).toHaveURL(/\/$/);
    await expect(card).toBeFocused();

    // The limits opened from the health panel return to it the same way.
    await tiles.getByRole("link", { name: /Finanzielle Gesundheit/ }).click();
    const healthPanel = panelNamed(page, "Finanzielle Gesundheit");
    await healthPanel.getByRole("link", { name: /Grenzen ändern/ }).click();
    const limits = panelNamed(page, "Grenzen");
    await expect(limits).toBeVisible();
    await limits.getByRole("button", { name: "Finanzielle Gesundheit" }).click();
    await expect(healthPanel).toBeVisible();
    await expect(page).toHaveURL(/#d-kachel-gesundheit$/);

    // A shared link to a month-end opens it alone: its back button is the page's again, and ✕
    // leaves the page without a hash.
    await page.goto("/#d-kachel-monat-2026-10-31");
    await expect(month).toBeVisible();
    await expect(month.getByRole("button", { name: "Nettovermögen" })).toHaveCount(0);
    await month.getByRole("button", { name: "Schließen" }).click();
    await expect(month).toHaveCount(0);
    await expect(page).toHaveURL(/\/$/);
  });
}

/** `count` stored month-ends up to October 2026, each 1.000 € above the one before. */
function longSeries(count: number): Health {
  const series: Health["series"] = [];
  for (let i = 0; i < count; i += 1) {
    const index = 2026 * 12 + 9 - (count - 1 - i); // October 2026 is the newest
    const year = Math.floor(index / 12);
    const month = (index % 12) + 1;
    const day = new Date(Date.UTC(year, month, 0)).getUTCDate();
    const total = `${100000 + i * 1000}.00`;
    series.push(
      i === 0
        ? { month_end: `${year}-${String(month).padStart(2, "0")}-${day}`, total }
        : { month_end: `${year}-${String(month).padStart(2, "0")}-${day}`, total, change: "1000.00", saved: "600.00", other: "400.00" },
    );
  }
  return { ...health(VERDICT), series };
}

for (const [count, collapsed, expanded, button] of [
  [14, 3, 12, "Letzte 12 Monate zeigen"],
  [5, 3, 5, "Alle 5 Monate zeigen"],
] as const) {
  test(`„Bisher“ shows the last three of ${count} month-ends and expands in place to ${expanded}, newest first`, async ({ page, signedIn }) => {
    void signedIn;
    await serve(page, "/api/net-worth/overview", () => ({ today: TODAY }));
    await serve(page, "/api/net-worth/parts", () => ({ ...PARTS, months: [] }));
    await serve(page, "/api/health", () => longSeries(count));
    await serve(page, "/api/health/net-worth-series", () => []);
    await scenarios(page);
    await page.setViewportSize({ width: 390, height: 900 });

    // A fresh load first: the sign-in leaves the page on „/“, so going to „/#…“ alone only moves
    // the hash and keeps the answers read before these mocks.
    await page.goto("/");
    await page.goto("/#d-kachel-nettovermoegen");
    const panel = panelNamed(page, "Nettovermögen");
    const rows = panel.locator("a.k-row").filter({ hasText: /(Januar|Februar|März|April|Mai|Juni|Juli|August|September|Oktober|November|Dezember) \d{4}/ });
    await expect(rows.first()).toContainText("Oktober 2026");
    await expect(rows).toHaveCount(collapsed);
    const more = panel.getByRole("button", { name: button });
    await expect(more).toHaveAttribute("aria-expanded", "false");
    await more.click();
    await expect(rows).toHaveCount(expanded);
    await expect(rows.first()).toContainText("Oktober 2026");
    await expect(page).toHaveURL(/#d-kachel-nettovermoegen$/);
    const less = panel.getByRole("button", { name: "Weniger zeigen" });
    await expect(less).toHaveAttribute("aria-expanded", "true");
    await less.click();
    await expect(rows).toHaveCount(collapsed);
  });
}

test("a month-end whose month is not closed says why and what to do instead of „–“", async ({ page, signedIn }) => {
  void signedIn;
  const open = health(VERDICT);
  open.series = (open.series ?? []).map((point) =>
    point.month_end === "2026-10-31" ? { month_end: point.month_end, total: point.total, change: point.change } : point,
  );
  await serve(page, "/api/net-worth/overview", () => ({ today: TODAY }));
  await serve(page, "/api/net-worth/parts", () => ({
    ...PARTS,
    months: PARTS.months?.map((month) => (month.month_end === "2026-10-31" ? { ...month, value_change: null, kinds: null, rest: null } : month)),
  }));
  await serve(page, "/api/health", () => open);
  await serve(page, "/api/health/net-worth-series", () => []);
  await serve(page, "/api/health/months", () => [
    {
      month: "2026-10",
      closed: {
        month: "2026-10",
        closed: false,
        reasons: [{ code: "account_not_covered", account_id: "00000000-0000-4000-8000-0000000000a1" }],
        todos: [
          {
            code: "account_not_covered",
            text: "Für „Girokonto A“ fehlen Umsätze bis zum Ende von Oktober 2026; der Monat zählt erst mit, wenn sie da sind.",
            action: "Kontoauszug hochladen",
            href: "/accounts/00000000-0000-4000-8000-0000000000a1?tab=kontoauszuege",
          },
        ],
      },
    },
  ]);
  await scenarios(page);

  await page.goto("/");
  await page.goto("/#d-kachel-monat-2026-10-31");
  const month = panelNamed(page, "Ende Oktober 2026");
  const changed = month.getByRole("table", { name: "1 · Was sich im Oktober geändert hat" });
  await expect(changed).toContainText("Veränderung");
  await expect(month).toContainText("Der Monat ist noch nicht abgeschlossen");
  await expect(month).toContainText("Für „Girokonto A“ fehlen Umsätze bis zum Ende von Oktober 2026");
  await expect(month.getByRole("link", { name: "Kontoauszug hochladen" })).toHaveAttribute(
    "href",
    "/accounts/00000000-0000-4000-8000-0000000000a1?tab=kontoauszuege",
  );
  await expect(month.locator(".k-note").filter({ hasText: /^–$/ })).toHaveCount(0);
});

/** What sticks out of the open panel to the right, for the width check's message. */
async function sticksOut(page: Page): Promise<{ scroll: number; client: number; parts: string[] }> {
  return page.evaluate(() => {
    const inner = document.querySelector<HTMLElement>("dialog[open] .detail-sheet-inner");
    if (!inner) return { scroll: -1, client: -1, parts: ["no open panel"] };
    const edge = inner.getBoundingClientRect().right;
    const parts = [...inner.querySelectorAll<HTMLElement>("*")]
      .filter((element) => element.getBoundingClientRect().right > edge + 0.5)
      .map((element) => `${element.tagName.toLowerCase()}.${element.className} ${Math.round(element.getBoundingClientRect().right - edge)}px`);
    return { scroll: inner.scrollWidth, client: inner.clientWidth, parts };
  });
}

for (const width of [360, 390]) {
  test(`the panel „Grenzen“ fits a phone of ${width} px in German and English, its reserve row a link to Haushalt › Reserve`, async ({ page, signedIn }) => {
    void signedIn;
    await scenarios(page);
    await serve(page, "/api/health", () => health(VERDICT));
    await serve(page, "/api/health/net-worth-series", () => []);
    await page.setViewportSize({ width, height: 800 });
    for (const locale of ["de", "en"] as const) {
      await page.goto("/");
      await page.evaluate((value) => window.localStorage.setItem("hausbuch.locale", value), locale);
      await page.goto("/#d-kachel-grenzen");
      await page.reload(); // the hash alone does not load the page again in the new language
      const limits = page.getByRole("dialog", { name: locale === "de" ? "Grenzen" : "Limits" });
      await expect(limits.locator(".k-limit-input").first()).toBeVisible();
      const fit = await sticksOut(page);
      expect(fit.scroll, fit.parts.join("\n")).toBeLessThanOrEqual(fit.client);
      const reserve = limits.getByRole("link", { name: locale === "de" ? /Reserve · gut ab/ : /Reserve · good from/ });
      await expect(reserve).toHaveAttribute("href", "/household?tab=reserve");
      await expect(reserve).toContainText(locale === "de" ? "Ändern unter Haushalt › Reserve" : "Change it under Household › Reserve");
    }
    await page.evaluate(() => window.localStorage.removeItem("hausbuch.locale"));
  });
}

test("the panel „Grenzen“ stores the household's own limit, refuses a wrong number and goes back to the standard", async ({ page, signedIn }) => {
  void signedIn;
  const posted = await scenarios(page);
  await serve(page, "/api/health", () => health(VERDICT));
  await serve(page, "/api/health/net-worth-series", () => []);

  await page.goto("/#d-kachel-grenzen");
  const limits = panelNamed(page, "Grenzen");
  const form = limits.getByRole("form", { name: "Grenzen der drei Fragen" });
  // The head says whose limits are in force (the note under the form names the standard too).
  const head = limits.locator(".k-panel-main");
  const whose = limits.locator(".k-panel-sub");
  await expect(head).toHaveText("Standard");
  await expect(whose).toHaveText("Vorschläge von Hausbuch");
  const good = form.getByRole("textbox", { name: "Sparquote · gut ab" });
  await expect(good).toHaveValue("");
  await expect(good).toHaveAttribute("placeholder", "10,0");
  await expect(limits.getByRole("button", { name: "Auf Standard" })).toBeDisabled();

  // A number that is not one is refused on its field, and nothing is stored.
  await good.fill("viel");
  await form.getByRole("button", { name: "Speichern" }).click();
  await expect(good).toHaveAttribute("aria-invalid", "true");
  expect(posted).toHaveLength(0);

  // 30 % stored as the household's own limit; the other limits stay the standard ones.
  await good.fill("30");
  await form.getByRole("button", { name: "Speichern" }).click();
  await expect.poll(() => posted.length).toBe(1);
  expect(posted[0]?.is_default).toBe(true);
  expect(posted[0]?.supersedes_id ?? null).toBeNull();
  const stored = posted[0]?.levers?.bands ?? [];
  expect(stored.map((band) => [band.figure, band.green == null ? null : Number(band.green), band.red == null ? null : Number(band.red)])).toEqual([
    ["savings_rate", 0.3, null],
  ]);
  // The panel reads the stored scenario again: its head says „Eigene“ and the form starts from it.
  await expect(head).toHaveText("Eigene");
  await expect(whose).toHaveText("von euch festgelegt");
  await expect(good).toHaveValue(/^30(,0+)?$/);
  await expect(good).not.toHaveAttribute("aria-invalid", "true");

  // „Auf Standard“ supersedes it with no limits of the three questions.
  await limits.getByRole("button", { name: "Auf Standard" }).click();
  await expect.poll(() => posted.length).toBe(2);
  expect(posted[1]?.supersedes_id).toBe("00000000-0000-4000-8000-000000000921");
  expect(posted[1]?.levers?.bands ?? []).toEqual([]);
  await expect(head).toHaveText("Standard");
  await expect(whose).toHaveText("Vorschläge von Hausbuch");
  await expect(good).toHaveValue("");
  await expect(limits.getByRole("button", { name: "Auf Standard" })).toBeDisabled();
});

for (const [scheme, background, up] of [
  ["light", "rgb(255, 255, 255)", "rgb(13, 115, 73)"],
  ["dark", "rgba(0, 0, 0, 0)", "rgb(116, 242, 182)"],
] as const) {
  test(`the green card's change chip reads on the card in ${scheme} mode, the calculation's signs drawn and read out`, async ({ page, signedIn }) => {
    void signedIn;
    await page.emulateMedia({ colorScheme: scheme });
    await serve(page, "/api/net-worth/overview", () => ({ today: TODAY }));
    await serve(page, "/api/net-worth/parts", () => PARTS);
    await serve(page, "/api/health", () => health());
    await serve(page, "/api/health/net-worth-series", () => []);

    await page.goto("/");
    const chip = page.locator(".k-hero .k-chip").first();
    await expect(chip).toContainText(/\+2\.500/);
    await expect(chip).toHaveCSS("background-color", background);
    await expect(chip).toHaveCSS("color", up);

    await page.goto("/#d-kachel-monat-2026-10-31");
    const changed = panelNamed(page, "Ende Oktober 2026").getByRole("table", { name: "1 · Was sich im Oktober geändert hat" });
    await expect(changed.locator(".k-op svg")).toHaveCount(3);
    await expect(changed.getByRole("rowheader", { name: "plus Gespart" })).toBeVisible();
    await expect(changed.getByRole("rowheader", { name: "gleich Ende Oktober 2026" })).toBeVisible();
  });
}
