// The back bar's list of places (phase 10 §7.58, D664), without the browser: what a jump keeps,
// when a place is reached again and which one the bar offers. lib/backTrail.ts keeps the list in
// sessionStorage and reads the DOM; this part is pure so node --test checks it.

/** Where a jump left from: the page's path and query, the open panels (their hashes and the
 * parents' titles, lib/detailHash.ts), the scroll and the name the bar shows. */
export interface Origin {
  /** pathname + search, e.g. "/household?monat=2026-11". */
  url: string;
  stack: string[];
  titles: string[];
  scrollY: number;
  label: string;
  /** When the jump happened (ms), so a trail from a past session does not come back. */
  at: number;
}

/** A chain of jumps deeper than this keeps only its newest places. */
export const MAX_ORIGINS = 10;
/** A place older than this is forgotten (the installed app reopened the next day). */
export const ORIGIN_TTL_MS = 12 * 60 * 60 * 1000;

/** The trail after a jump from `origin`. */
export function pushOrigin(list: readonly Origin[], origin: Origin): Origin[] {
  return [...list, origin].slice(-MAX_ORIGINS);
}

/** The trail once `url` is shown: a place reached again (the bar, the browser's back, a tab
 * back to where the jump left) is dropped with every jump made after it; old places go too. */
export function settle(list: readonly Origin[], url: string, now: number): Origin[] {
  const fresh = list.filter((origin) => now - origin.at < ORIGIN_TTL_MS);
  for (let index = fresh.length - 1; index >= 0; index -= 1) {
    if (fresh[index]?.url === url) return fresh.slice(0, index);
  }
  return fresh.length === list.length ? (list as Origin[]) : fresh;
}

/** The place the bar leads back to while `url` is shown, or null (no jump, or back at it). */
export function barOrigin(list: readonly Origin[], url: string): Origin | null {
  const top = list[list.length - 1];
  return top && top.url !== url ? top : null;
}

/** Whether a tap on a link to `target` leaves the place `current` shows: another page, or the
 * same page with another query (another tab). A hash on the same page (a panel, an anchor) and
 * links outside the app (another origin, the API's files) are not jumps. */
export function isJump(current: { origin: string; pathname: string; search: string }, target: URL): boolean {
  if (target.origin !== current.origin) return false;
  if (target.pathname.startsWith("/api/")) return false;
  return target.pathname !== current.pathname || target.search !== current.search;
}
