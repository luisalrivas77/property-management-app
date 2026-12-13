// The back bar (phase 10 §7.58, D664): a tap that leaves its place for another page or another
// tab keeps where it left from, so the new place shows „‹ Zurück zu <Ort>“ under the header and
// the bar brings back the page, its tab and query, its scroll and the open panels. The app runs
// installed on an iPhone without a browser back button, so the bar never relies on history: the
// places live in sessionStorage (they survive a reload) and the way back is a navigation forward
// to the kept URL, after which the panels are opened again (lib/detailHash.ts
// restoreDetailStack) and the page is scrolled to where it was.
//
// The jumps are noticed in one place, a click listener on the document (components/BackBar.tsx):
// every in-app link that changes the page or its query is one, except the menu (which starts
// fresh), the page's own tabs, filters and breadcrumbs (inside a <nav>), and the few places that
// stay as they are (inside `[data-back="none"]`). A jump made in code (router.push after a save)
// calls rememberOrigin() itself.
import { useSyncExternalStore } from "react";

import { barOrigin, isJump, pushOrigin, settle, type Origin } from "./backTrailCore";
import { currentDetailStack, restoreDetailStack } from "./detailHash";

export type { Origin } from "./backTrailCore";

const KEY = "hausbuch:back-trail";
const CHANGED = "hausbuch:back-trail";

function read(): Origin[] {
  try {
    const raw = window.sessionStorage.getItem(KEY);
    const list: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(list) ? (list as Origin[]) : [];
  } catch {
    return [];
  }
}

function write(list: Origin[]): void {
  try {
    if (list.length === 0) window.sessionStorage.removeItem(KEY);
    else window.sessionStorage.setItem(KEY, JSON.stringify(list));
  } catch {
    // storage full or off: the bar is a convenience, the page works without it
  }
  window.dispatchEvent(new Event(CHANGED));
}

function here(): string {
  return window.location.pathname + window.location.search;
}

/** The name of the place a tap leaves: the panel it was tapped in (or the open one), else the
 * page's current tab, else its title. */
function placeLabel(from: Element | null): string {
  const panel = from?.closest(".detail-panel, .detail-sheet") ?? document.querySelector(".detail-sheet[open], .detail-panel");
  const title = panel?.querySelector(".detail-title")?.textContent?.trim();
  if (title) return title;
  const tab = document.querySelector("main nav.tabs [aria-current='page'], main nav.household-tabs [aria-current='page'], main nav.asset-chips [aria-current='page'], main nav.tax-k-tabs [aria-current='page']");
  const tabName = tab?.textContent?.trim();
  if (tabName) return tabName;
  return document.querySelector("main h1")?.textContent?.trim() ?? "";
}

/** Keep the current place as the one to come back to, before a jump; `from` is the tapped
 * element (its panel names the place). */
export function rememberOrigin(from: Element | null = null): void {
  const { stack, titles } = currentDetailStack();
  const scroller = document.scrollingElement ?? document.documentElement;
  const origin: Origin = { url: here(), stack, titles, scrollY: Math.round(scroller.scrollTop), label: placeLabel(from), at: Date.now() };
  write(pushOrigin(settle(read(), "\u0000", origin.at), origin));
}

const noted = new WeakSet<Event>();

/** The click listener noted this click as a jump (so code that turns the same click into a
 * navigation of its own does not keep the place twice). */
export function markJump(event: Event): void {
  noted.add(event);
}

export function rememberedJump(event: Event): boolean {
  return noted.has(event);
}

/** The menu starts fresh: no way back to offer after it. */
export function clearTrail(): void {
  if (read().length > 0) write([]);
}

/** Called on every shown URL (`url`, pathname + search; the address bar's by default): a place
 * reached again leaves the trail. */
export function settleTrail(url: string = here()): void {
  const list = read();
  const next = settle(list, url, Date.now());
  if (next !== list) write(next);
}

/** Whether a click on `anchor` is a jump to remember; null when it is not one. */
export function jumpOf(anchor: HTMLAnchorElement): URL | null {
  if (anchor.target && anchor.target !== "_self") return null;
  if (anchor.hasAttribute("download")) return null;
  let target: URL;
  try {
    target = new URL(anchor.href, window.location.href);
  } catch {
    return null;
  }
  return isJump(window.location, target) ? target : null;
}

/** The kept place a link to `target` leads back to (a link to where the bar would go, such as a
 * form's „Abbrechen“), or null. A link with an anchor names its own spot on that page (a block,
 * a panel), so it is followed as written. */
export function originAt(target: URL): Origin | null {
  if (target.hash) return null;
  const top = barOrigin(read(), here());
  return top && top.url === target.pathname + target.search ? top : null;
}

function snapshotAt(url: string): string {
  const top = barOrigin(read(), url);
  return top ? JSON.stringify(top) : "";
}

function subscribe(listener: () => void): () => void {
  window.addEventListener(CHANGED, listener);
  window.addEventListener("popstate", listener);
  return () => {
    window.removeEventListener(CHANGED, listener);
    window.removeEventListener("popstate", listener);
  };
}

/** The place the bar leads back to while `url` (pathname + search) is shown, or null. The bar
 * passes the router's URL: on a client navigation the new page renders before the address bar
 * changes, so window.location there still names the place just left. */
export function useBackOrigin(url?: string): Origin | null {
  const raw = useSyncExternalStore(subscribe, () => snapshotAt(url ?? here()), () => "");
  return raw ? (JSON.parse(raw) as Origin) : null;
}

let pending: Origin | null = null;

/** The bar: drop the place (and every jump after it) and go to it; the panels and the scroll
 * follow once the page is shown (finishReturn). `go` is the router's push. */
export function returnTo(origin: Origin, go: (url: string) => void): void {
  const list = read();
  const index = list.findIndex((entry) => entry.at === origin.at && entry.url === origin.url);
  write(index >= 0 ? list.slice(0, index) : list.slice(0, -1));
  pending = origin;
  if (here() === origin.url) finishReturn();
  else go(origin.url);
}

/** After a return's navigation: open the kept panels again and scroll to the kept place once
 * the page has grown tall enough (its data loads after the navigation), for up to 4 s. */
export function finishReturn(url: string = here()): void {
  const origin = pending;
  if (!origin || url !== origin.url) return;
  pending = null;
  restoreDetailStack(origin.stack, origin.titles);
  if (origin.scrollY <= 0) return;
  const started = Date.now();
  const scroller = document.scrollingElement ?? document.documentElement;
  const step = () => {
    scroller.scrollTop = origin.scrollY;
    if (Math.abs(scroller.scrollTop - origin.scrollY) <= 2 || Date.now() - started > 4000) return;
    window.setTimeout(step, 100);
  };
  step();
}
