// The sidebar's count of open items on the review page ("Zu prüfen"). The page announces
// each fresh load of its list with this window event, so the count follows an answer at
// once instead of at the next poll; its detail is the number of items the page now shows.
// Without a number the sidebar fetches GET /inbox itself.
//
// The menu's count and Übersicht's Zu prüfen tile read the same list (21 Nov 2026): GET /inbox
// is the API's most expensive read, and the tile's own fetch started only after the menu's had
// finished, so fetchShared could not share them and one Übersicht load computed the list twice.
// The menu's fetch now keeps its answer here; the tile shares the menu's fetch while it runs,
// else takes its answer while it is younger than TILE_REUSE_MS (the few seconds one page load
// takes, so a list kept from before a change the app does not announce is not shown later), and
// fetches on its own otherwise or when the menu's fetch failed. Any INBOX_CHANGED forgets the
// kept list, and so does a new sign-in or a sign-out (resetInbox), so one session's list never
// reaches the next.
import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import { answeredUpdating, keepUnlessUpdating } from "@/api/updating";

type InboxItem = components["schemas"]["InboxItem"];

export const INBOX_CHANGED = "hausbuch:inbox-changed";

/** How old a kept list may be when another part of the page reads it; also the age after which
 * the menu refetches its count on a route change. */
export const INBOX_REUSE_MS = 30_000;

/** How old the menu's list may be for Übersicht's tile: long enough for one page load. */
export const TILE_REUSE_MS = 5_000;

let kept: { items: InboxItem[]; at: number } | null = null;
let running: Promise<InboxItem[]> | null = null;
// Phase 10 §7.23 (d): the „Budget prüfen“ card is its own read (GET /inbox/budget), so GET /inbox,
// this count, never waits for the fixed budget; kept and shared like the list.
let keptBudget: { items: InboxItem[]; at: number } | null = null;
let runningBudget: Promise<InboxItem[]> | null = null;
// Phase 10 §7.34: an answer with the last figures (X-Hausbuch-Updating) is never kept, so it is
// never reused after a page change without „Wird aktualisiert …“; the menu asks again instead.
let listUpdating = false;
let budgetUpdating = false;
let generation = 0; // bumped by every change; a request sent after it keeps its answer (a GET
// shared in flight by fetchShared may still be the one sent before)

/** GET /inbox, its answer kept for recentInbox. A slower, older request never replaces the
 * answer of a newer one. */
export function fetchInbox(): Promise<InboxItem[]> {
  const mine = generation;
  const call = api.GET("/api/inbox");
  const request = ok(call);
  running = request;
  call.then(
    ({ data, response }) => {
      if (running === request) {
        running = null;
        listUpdating = answeredUpdating(response);
        if (mine === generation) kept = keepUnlessUpdating(data as InboxItem[], response, Date.now());
      }
    },
    () => {
      if (running === request) running = null;
    },
  );
  return request;
}

/** GET /inbox/budget, the „Budget prüfen“ card (none or one), kept like fetchInbox's list. */
export function fetchBudgetCards(): Promise<InboxItem[]> {
  const mine = generation;
  const call = api.GET("/api/inbox/budget");
  const request = ok(call);
  runningBudget = request;
  call.then(
    ({ data, response }) => {
      if (runningBudget === request) {
        runningBudget = null;
        budgetUpdating = answeredUpdating(response);
        if (mine === generation) {
          keptBudget = keepUnlessUpdating(data as InboxItem[], response, Date.now());
        }
      }
    },
    () => {
      if (runningBudget === request) runningBudget = null;
    },
  );
  return request;
}

/** The list with each budget card put where GET /inbox, newest first, listed it before (after
 * every card at least as new), the list's own order unchanged. */
export function withBudgetCards(items: InboxItem[], budget: InboxItem[]): InboxItem[] {
  const out = [...items];
  for (const card of budget) {
    const at = Date.parse(card.created_at);
    const index = out.findIndex((item) => Date.parse(item.created_at) < at);
    out.splice(index < 0 ? out.length : index, 0, card);
  }
  return out;
}

/** The menu's running request (falling back to an own request when it fails), else the list as
 * the menu last read it when that is younger than maxAgeMs, else a new request; with the budget
 * card read the same way (none when its read fails). */
export async function recentInbox(maxAgeMs: number = TILE_REUSE_MS): Promise<InboxItem[]> {
  const fresh = (at: number) => Date.now() - at < maxAgeMs;
  const items = running
    ? running.catch(() => fetchInbox())
    : kept && fresh(kept.at)
      ? Promise.resolve(kept.items)
      : fetchInbox();
  const budget = (
    runningBudget
      ? runningBudget
      : keptBudget && fresh(keptBudget.at)
        ? Promise.resolve(keptBudget.items)
        : fetchBudgetCards()
  ).catch(() => [] as InboxItem[]);
  const [list, cards] = await Promise.all([items, budget]);
  return withBudgetCards(list, cards);
}

/** Whether the menu's last list or budget card carried the last figures: then it asks again on
 * the next page instead of waiting INBOX_REUSE_MS (§7.34). */
export function inboxWasUpdating(): boolean {
  return listUpdating || budgetUpdating;
}

/** Forgets the kept list and any running request without announcing a change: at a sign-in and
 * a sign-out, so a list read for one session is never shown in the next. */
export function resetInbox(): void {
  generation += 1;
  kept = null;
  running = null;
  keptBudget = null;
  runningBudget = null;
  listUpdating = false;
  budgetUpdating = false;
}

export function notifyInboxChanged(count?: number): void {
  resetInbox();
  window.dispatchEvent(new CustomEvent(INBOX_CHANGED, { detail: count }));
}
