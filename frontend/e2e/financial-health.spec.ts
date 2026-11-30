// Finanzielle Gesundheit (docs/phases/phase-10.md §7.6, Luis 23 Nov 2026: „something that simply
// says financial health -> excellent, good, or bad … Then in a side panel the value can be
// explained“), redesigned in §7.14 (mockup 33k): Übersicht's card shows one word with its dot,
// the weakest point and the three figures; its panel answers the three questions as short
// calculations and „Grenzen ändern“ opens the panel „Grenzen“; Haushalt keeps its own sheet. GET
// /health is mocked with a verdict as rules/verdict states it; every other read is the real API
// of a fresh workspace. Synthetic figures only.
import type { Page, Route } from "@playwright/test";

import type { components } from "../src/api/types";
import { expect, test } from "./support";

type Health = components["schemas"]["Health"];
type Verdict = components["schemas"]["Verdict"];

const TEXTS = { why: "Warum", reference: "Bezugspunkt" };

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
      ...TEXTS,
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
      ...TEXTS,
    },
    {
      figure: "debt_service_ratio",
      state: "good",
      no_loan: true,
      question: "Tragt ihr euren Kredit bequem?",
      headline: "Ihr habt keinen Kredit.",
      ...TEXTS,
    },
  ],
  todos: [],
};

/** YYYY-MM, `back` months before the current one. */
function monthsBack(back: number): string {
  const now = new Date();
  const day = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - back, 1));
  return day.toISOString().slice(0, 7);
}

function health(): Health {
  return {
    as_of: "2026-11-18",
    window: { months: [monthsBack(4), monthsBack(3), monthsBack(2)], enough: true },
    todos: [],
    verdict: VERDICT,
  };
}

async function serve(page: Page, path: string, body: () => unknown): Promise<void> {
  await page.route(
    (url) => url.pathname === path,
    (route: Route) => (route.request().method() === "GET" ? route.fulfill({ json: body() }) : route.fallback()),
  );
}

test("Übersicht shows one word with its dot and three figures, the panel answers the three questions and leads to the limits", async ({
  page,
  signedIn,
}) => {
  void signedIn;
  await serve(page, "/api/health", health);
  await serve(page, "/api/health/net-worth-series", () => []);

  await page.goto("/");
  const tiles = page.getByRole("region", { name: "Auf einen Blick" });
  const card = tiles.getByRole("link", { name: /Finanzielle Gesundheit/ });
  // The card (phase 10 §7.14, mockup 33k frame 2): the word with its amber dot, the server's
  // line, and the three figures as small tiles, each with its state.
  await expect(card.locator(".k-word")).toHaveClass(/k-status-ok/);
  await expect(card).toContainText("Gut");
  await expect(card).toContainText(VERDICT.line);
  const figures = card.getByRole("list", { name: "Die drei Fragen" });
  await expect(figures.getByRole("listitem")).toHaveText([/25\s%\s*Sparquote/, /3,1 Mon\.\s*Reserve/, /–\s*Kredit/]);
  await expect(figures.getByRole("listitem").nth(1)).toHaveClass(/k-status-ok/);
  // The key figures' own tiles are gone; the one card stands for them.
  for (const gone of [/^Sparquote/, /^Liquiditätsreserve/, /^Verschuldung/]) {
    await expect(tiles.getByRole("link", { name: gone })).toHaveCount(0);
  }

  await card.click();
  await expect(page).toHaveURL(/#d-kachel-gesundheit$/);
  const panel = page
    .getByRole("dialog", { name: "Finanzielle Gesundheit" })
    .or(page.getByRole("complementary", { name: "Finanzielle Gesundheit" }));
  // One step per question, in the server's words (33k frame 5).
  const questions = [
    "1 · Gebt ihr weniger aus, als ihr verdient?",
    "2 · Könnt ihr eine Überraschung auffangen?",
    "3 · Tragt ihr euren Kredit bequem?",
  ];
  await expect(panel.getByRole("heading", { level: 3 })).toHaveText(questions);
  const step = (question: string) => panel.locator(".k-step-block").filter({ has: page.getByRole("heading", { name: question }) });

  const rate = step(questions[0]!);
  await expect(rate.getByRole("table", { name: "Sparquote" })).toContainText(/25\s%/);
  await expect(rate.locator(".k-limit")).toContainText("Ja, ein Viertel bleibt übrig.");
  await expect(rate.locator(".k-limit")).toContainText(/gut ab 10/);

  const reserve = step(questions[1]!);
  await expect(reserve.getByRole("table", { name: "Reserve" })).toContainText(/12\.000\s€/);
  await expect(reserve.getByRole("table", { name: "Reserve" })).toContainText("3,1 Monate");
  await expect(reserve.getByRole("link", { name: /11\.400\s€ bis zum Ziel/ })).toHaveAttribute("href", "/household?tab=reserve");

  const loans = step(questions[2]!);
  await expect(loans.locator(".k-limit")).toHaveText("Ihr habt keinen Kredit.");
  await expect(loans.getByRole("table")).toHaveCount(0);

  // „Grenzen ändern“ opens the panel „Grenzen“ on Übersicht (33k frame 8).
  const change = panel.getByRole("link", { name: /Grenzen ändern/ });
  await expect(change).toContainText("Standard: Vorschläge von Hausbuch");
  await change.click();
  await expect(page).toHaveURL(/#d-kachel-grenzen$/);
  const limits = page.getByRole("dialog", { name: "Grenzen" }).or(page.getByRole("complementary", { name: "Grenzen" }));
  await expect(limits.getByRole("form", { name: "Grenzen der drei Fragen" })).toBeVisible();
  await expect(limits.getByRole("textbox", { name: "Sparquote · gut ab" })).toHaveAttribute("placeholder", "10,0");
  await expect(limits.getByRole("button", { name: "Auf Standard" })).toBeDisabled();

  // Haushalt's own sheet stays where it was (reached before through the old panel's link).
  await page.goto("/household#ampel-grenzen");
  const bands = page.getByRole("region", { name: "Ampel-Grenzen festlegen" });
  await expect(bands).toBeVisible();
  await expect(bands.getByRole("group", { name: "Sparquote" })).toBeVisible();
  await expect(bands.getByRole("group", { name: "Beleihungsauslauf" })).toHaveCount(0);

  await bands.getByRole("button", { name: "Abbrechen" }).click();
  await expect(bands).toHaveCount(0);
  await expect(page).toHaveURL(/\/household$/);
  // The figures' cards stay on Haushalt.
  await expect(page.getByRole("region", { name: "Finanzielle Gesundheit" })).toBeVisible();
  await expect(bands).toHaveCount(0);
});
