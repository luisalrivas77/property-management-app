// Übersicht's „Jetzt dran“ shows its first three to-dos and „Alle N ansehen“, which opens the panel
// with every one (phase 10 §7.14, mockup 33k frames 1, 10; „Was noch fehlt“ with five and „Alle N
// anzeigen“ until then). A test that looks for one to-do there opens the whole list first, once it
// has loaded; one to-do's explanation is in its own panel (frame 9), opened by its row.
import { expect, type Locator, type Page } from "@playwright/test";

const LOADING = /^(Lädt …|Loading …)$/;

/** A side panel by its title: the aside on the computer, the sheet on the phone. */
export function overviewPanel(page: Page, title: string | RegExp): Locator {
  return page.getByRole("complementary", { name: title }).or(page.getByRole("dialog", { name: title }));
}

/** Every to-do on Übersicht, once loaded: the card when it holds them all, else the panel „Jetzt
 * dran“ opened by „Alle N ansehen“; `page` is on Übersicht. The list's own entries come before the
 * reminders', so a reminder read that arrives later never hides one of them. */
export async function overviewTodos(page: Page): Promise<Locator> {
  const card = page.getByRole("region", { name: /^(Jetzt dran|Up next)$/ });
  await expect(card).toBeVisible();
  await expect(card.getByText(LOADING)).toHaveCount(0);
  const more = card.getByRole("link", { name: /^(Alle \d+ ansehen|See all \d+)$/ });
  if ((await more.count()) === 0) return card;
  await more.click();
  const panel = overviewPanel(page, /^(Jetzt dran|Up next)$/);
  await expect(panel).toBeVisible();
  await expect(panel.getByText(LOADING)).toHaveCount(0);
  return panel;
}

/** Opens one to-do's panel from its row (`entry`, a list item of overviewTodos) by its title. */
export async function openTodo(page: Page, entry: Locator, title: string): Promise<Locator> {
  const escaped = title.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  await entry.getByRole("link", { name: new RegExp(`^${escaped}`) }).click();
  const panel = overviewPanel(page, title);
  await expect(panel).toBeVisible();
  return panel;
}
