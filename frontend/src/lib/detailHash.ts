// The detail panel's state in the URL hash (phase 10 D267): `#d-<kind>-<id>`, so the browser's
// back button closes the panel, a link can open it, and a reload keeps it open. Only hashes that
// start with `#d-` are read or written here; the app's other hashes (an anchor on Einstellungen,
// an enrollment `#token=`) are left alone.
//
// Opening from the page pushes a history entry (or replaces it when another panel is already
// open, so switching rows never piles up entries). Since phase 10 §7.14 (Luis's test of
// Übersicht, 30 Nov 2026) panels stack: a panel opened from inside an open panel
// (openChildDetail) pushes its own entry, so „‹ <parent>“ and the browser's back button return
// to the parent panel, while ✕ and every other close (closeDetail) leave the whole stack and the
// page has no panel hash. Each entry this page view wrote carries the stack in history.state
// (STATE_KEY): the hashes from the first panel to this one, the parents' titles, and how many
// entries were pushed on top of the page without a panel, so close goes back by that many. An
// entry without it (a shared link, a hash typed by hand) is a stack of one that was not
// pushed: close replaces the URL without the hash, as before. pushState never fires hashchange,
// so every write here also notifies the subscribers itself. Next.js accepts a native
// pushState/replaceState and copies its own router state onto the object passed.
import { useSyncExternalStore } from "react";

const PREFIX = "#d-";
const KIND = /^[a-z][a-z0-9]*$/;
const CHANGED = "hausbuch:detail-hash";
const STATE_KEY = "hausbuchDetail";

/** What an entry written here keeps in history.state. `stack`: the hashes from the first panel
 * to this one; `titles`: each parent's title for „‹ …“ (one fewer than `stack`); `pushed`: the
 * entries pushed on top of the page's own entry. */
interface StackState {
  stack: string[];
  titles: string[];
  pushed: number;
}

function notify(): void {
  window.dispatchEvent(new Event(CHANGED));
}

function subscribe(listener: () => void): () => void {
  window.addEventListener("hashchange", listener);
  window.addEventListener("popstate", listener);
  window.addEventListener(CHANGED, listener);
  return () => {
    window.removeEventListener("hashchange", listener);
    window.removeEventListener("popstate", listener);
    window.removeEventListener(CHANGED, listener);
  };
}

function detailHash(): string {
  const hash = window.location.hash;
  return hash.startsWith(PREFIX) ? hash : "";
}

/** The stack of the current entry; a stack of one, not pushed, when the entry has none or it
 * does not end in the current hash (a hash changed by a plain link). */
function readStack(): StackState {
  const hash = detailHash();
  const raw: unknown = (window.history.state as Record<string, unknown> | null)?.[STATE_KEY];
  if (raw && typeof raw === "object") {
    const { stack, titles, pushed } = raw as Partial<StackState>;
    if (
      Array.isArray(stack) &&
      Array.isArray(titles) &&
      typeof pushed === "number" &&
      stack.length > 0 &&
      stack[stack.length - 1] === hash &&
      titles.length === stack.length - 1
    ) {
      return { stack, titles, pushed };
    }
  }
  return { stack: hash ? [hash] : [], titles: [], pushed: 0 };
}

function withStack(state: StackState): Record<string, unknown> {
  const current = (window.history.state as Record<string, unknown> | null) ?? {};
  return { ...current, [STATE_KEY]: state };
}

/** The hash of the open panel (`#d-…`), or "" when none is open. */
export function useDetailHash(): string {
  return useSyncExternalStore(subscribe, detailHash, () => "");
}

/** The open panel's place in its stack: how deep it is (1 for a panel opened from the page) and
 * its parent's title, null at depth 1 or when the parent had no plain-text title. */
export interface DetailDepth {
  depth: number;
  parentTitle: string | null;
}

/** A string snapshot, so useSyncExternalStore sees an unchanged stack as unchanged. */
function depthKey(): string {
  const { stack, titles, pushed } = readStack();
  return JSON.stringify([stack.length, titles[titles.length - 1] ?? null, stack.length === 1 && pushed === 0]);
}

export function useDetailDepth(): DetailDepth & { landed: boolean } {
  const key = useSyncExternalStore(subscribe, depthKey, () => "[0,null,false]");
  const [depth, parentTitle, landed] = JSON.parse(key) as [number, string | null, boolean];
  // `landed`: the panel came with the page's URL (a jump from another place, a shared link, a
  // reload), not from a tap on this page, so closing it does not go back in history (§7.58).
  return { depth, parentTitle, landed };
}

/** The open panels of this entry, from the first to the one on top, with the parents' titles:
 * what a jump to another place keeps so its back bar can open them again (phase 10 §7.58). */
export function currentDetailStack(): { stack: string[]; titles: string[] } {
  const { stack, titles } = readStack();
  return { stack, titles };
}

/** Open a kept stack again over the page (the back bar, §7.58): one pushed entry per panel, as
 * when they were first opened, so „‹ parent“ returns to the parent and ✕ to the page. */
export function restoreDetailStack(stack: string[], titles: string[]): void {
  const base = window.location.pathname + window.location.search;
  const valid = stack.filter((hash) => hash.startsWith(PREFIX));
  if (valid.length === 0) return;
  valid.forEach((hash, index) => {
    const parents = Array.from({ length: index }, (_, at) => titles[at] ?? "");
    const state = { stack: valid.slice(0, index + 1), titles: parents, pushed: index + 1 };
    window.history.pushState(withStack(state), "", base + hash);
  });
  notify();
}

export function detailHref(kind: string, id: string): string {
  if (!KIND.test(kind)) throw new Error(`detail kind must be lower-case letters and digits: ${kind}`);
  return `${PREFIX}${kind}-${encodeURIComponent(id)}`;
}

/** The id the hash holds for this kind, or null. */
export function detailIdOf(hash: string, kind: string): string | null {
  const head = `${PREFIX}${kind}-`;
  if (!hash.startsWith(head)) return null;
  try {
    return decodeURIComponent(hash.slice(head.length)) || null;
  } catch {
    return null;
  }
}

/** Open a panel from the page: a new stack of one. While a panel is open the entry is replaced
 * (switching rows piles up no entries) and keeps its count of pushed entries, so a later close
 * still goes back to the page. */
export function openDetail(kind: string, id: string): void {
  const target = detailHref(kind, id);
  if (window.location.hash === target) return;
  if (detailHash() !== "") {
    const { pushed } = readStack();
    window.history.replaceState(withStack({ stack: [target], titles: [], pushed }), "", target);
  } else {
    window.history.pushState(withStack({ stack: [target], titles: [], pushed: 1 }), "", target);
  }
  notify();
}

/** An old anchor of the page (`#tax-grundsteuer`) now names a panel: the URL is replaced by the
 * panel's hash, a stack of one that was not pushed (close then drops the hash). */
export function replaceWithDetail(kind: string, id: string): void {
  const target = detailHref(kind, id);
  window.history.replaceState(withStack({ stack: [target], titles: [], pushed: 0 }), "", window.location.pathname + window.location.search + target);
  notify();
}

/** Open a panel from inside the open panel, whose title is `parentTitle`: a new entry on its
 * stack, so „‹ <parentTitle>“ and the browser's back button return to it. Without an open panel
 * it is openDetail. */
export function openChildDetail(kind: string, id: string, parentTitle: string | null): void {
  const target = detailHref(kind, id);
  if (window.location.hash === target) return;
  if (detailHash() === "") {
    openDetail(kind, id);
    return;
  }
  const { stack, titles, pushed } = readStack();
  const state = { stack: [...stack, target], titles: [...titles, parentTitle ?? ""], pushed: pushed + 1 };
  window.history.pushState(withStack(state), "", target);
  notify();
}

/** „‹ …“: back to the parent panel when this one was opened from it; otherwise close. */
export function backDetail(): void {
  // A stack of two or more was pushed by openChildDetail, so the entry before is the parent.
  if (readStack().stack.length > 1) {
    window.history.back(); // popstate notifies
    return;
  }
  closeDetail();
}

/** ✕, a tap beside the sheet, a swipe, Escape: close the whole stack. */
export function closeDetail(): void {
  if (detailHash() === "") return;
  const { pushed } = readStack();
  if (pushed > 0) {
    window.history.go(-pushed); // popstate notifies
    return;
  }
  window.history.replaceState(withStack({ stack: [], titles: [], pushed: 0 }), "", window.location.pathname + window.location.search);
  notify();
}
