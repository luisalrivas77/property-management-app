// Übersicht as mockup 33k (docs/phases/phase-10.md §7.14; mockup 15-B2's tiles until then): the
// top cards, „Finanzielle Gesundheit“ before any data, „Eure Bereiche“ with a row per section
// jumping straight to its tab, and Zu prüfen's card opening its panel. The account and its balance
// are invented sample data.
import { apiCall, expect, test } from "./support";

test("Übersicht: the top cards, Finanzielle Gesundheit before any data, a section's row and Zu prüfen's panel", async ({ page, signedIn }) => {
  void signedIn;
  await apiCall(page, "POST", "/api/accounts", {
    label: "Girokonto A",
    bank: "Sparkasse",
    iban: "DE50100000000000000001",
    opening_balance: "1200.00",
    opening_balance_on: "2026-03-31",
  });

  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Übersicht", level: 1 })).toBeVisible();
  const tiles = page.getByRole("region", { name: "Auf einen Blick" });
  // „Eure Bereiche“ (33k frame 1): the bank accounts as one row with their count and balance, in
  // place of the Bank tile (its „1 Konto“ is the row's „Bankkonten · 1“).
  const bank = tiles.getByRole("region", { name: "Eure Bereiche" }).getByRole("link", { name: /^Bankkonten · 1/ });
  await expect(bank).toContainText("1.200 €");
  await expect(bank).toHaveAttribute("href", "/accounts?art=bank");

  // Finanzielle Gesundheit (phase 10 §7.6, card of §7.14 / mockup 33k frame 2c) before any
  // closed month: the word smaller with an empty dot, no figures, no colour word, and the key
  // figures' old tiles gone.
  const health = tiles.getByRole("link", { name: /Finanzielle Gesundheit/ });
  await expect(health.locator(".k-word")).toHaveClass(/k-status-none/);
  await expect(health.locator(".k-word")).toHaveClass(/k-small/);
  await expect(health).toContainText("Noch zu wenig Daten");
  await expect(health.getByRole("list", { name: "Die drei Fragen" })).toHaveCount(0);
  await expect(tiles.getByRole("link", { name: /^Sparquote/ })).toHaveCount(0);
  await expect(tiles.getByText(/^(Grün|Gelb|Rot)$/)).toHaveCount(0);

  // A section's row jumps straight to its tab, with no panel of its own (Luis, 29 Nov 2026); the
  // bank tile's panel listed the account, which Konten › Bank shows.
  await bank.click();
  await expect(page).toHaveURL(/\/accounts\?art=bank/);
  await expect(page.getByText("Girokonto A").first()).toBeVisible();

  // Zu prüfen's card (33k frame 1b) opens its panel; the panel closes back to the page.
  await page.goto("/");
  const reviewCard = tiles.getByRole("link", { name: /^Zu prüfen/ });
  await expect(reviewCard).toContainText("0 offen");
  await expect(reviewCard).toHaveAttribute("href", "#d-kachel-pruefen");
  await page.goto("/#d-kachel-pruefen");
  const review = page.getByRole("dialog", { name: "Zu prüfen" }).or(page.getByRole("complementary", { name: "Zu prüfen" }));
  await expect(review.getByRole("link", { name: "Zu prüfen öffnen" })).toHaveAttribute("href", "/inbox");
  await review.getByRole("button", { name: /Übersicht|Schließen/ }).first().click();
  await expect(review).toHaveCount(0);
});
