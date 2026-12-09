// Phase 10 §7.39, third pass (D565): the yearly questions' plain answers, saved after the screen
// has moved on, are never lost. Before, each flow kept its own promise chain: leaving the page
// (a full navigation, a reload, a closed tab) before a save had landed dropped it, and a failed
// save was taken off the list while the later ones went on.
//
// - One queue for the whole app (it outlives the flow that answered), saved in the order given,
//   one POST after the other; the POST is sent with `keepalive`, so a save already on its way
//   lands even when the page closes right after.
// - A failed save stops the queue at that answer: the later ones wait behind it, nothing is
//   dropped or reordered, and „Erneut versuchen“ (retryAnswers) sends the same answer again.
//   Before a repeat the year's questions are read: an answer that landed although its reply was
//   lost counts as saved instead of being refused as a second answer, and the repeat replaces the
//   answer stored now (one given meanwhile elsewhere would make the old one be refused forever).
// - While an answer is not saved, leaving the page asks first (beforeunload), and a click on a
//   link of the app waits until the queue is saved, then follows the link (with a failed save it
//   goes at once: the layout's line keeps „Erneut versuchen“ on every page). If the page is left anyway, the answers not yet sent go out with `keepalive`
//   on `pagehide`, each one that no earlier answer of the queue still writes to the same question.
// - The questions are read once the queue has drained (GET /tax/questionnaire per year), not
//   after every answer; until then the screen shows the answers as saved.
import { getLocale } from "@/i18n/locale";

import { api, ok } from "./client";
import type { components } from "./types";

type Schemas = components["schemas"];
type AnswerBody = Schemas["QuestionnaireAnswerBody"];
type View = Schemas["QuestionnaireView"];

/** The id an answer carries on screen while it is not saved; an answer changed again before the
 * first one landed names it as `supersedes_id`, and the queue puts the stored id in its place. */
export const PENDING_ID = "pending:";

export interface SlotRef {
  key: string;
  owner_id: string | null;
  property_id: string | null;
}

export interface QueuedAnswer {
  readonly id: number;
  readonly slot: SlotRef;
  readonly body: AnswerBody;
  readonly recordedAt: string;
  /** The stored answer's id once its POST landed; the entry stays (shown as saved) until the
   * year's questions have been read again. */
  readonly storedId?: string;
}

export interface AnswerQueueState {
  readonly entries: readonly QueuedAnswer[];
  /** The error of the save the queue stopped at, or null. */
  readonly failed: unknown;
  /** The questions as read after the queue drained, per tax year, with the read's sequence. */
  readonly views: ReadonlyMap<number, { view: View; seq: number }>;
  /** How many flows show the saving line themselves (the page's line then stays hidden). */
  readonly flowNotes: number;
}

let state: AnswerQueueState = { entries: [], failed: null, views: new Map(), flowNotes: 0 };
let nextId = 1;
let seq = 0;
let running = false;
/** Entries whose POST may have reached the server (sent and failed, or sent on pagehide). */
const attempted = new Set<number>();
/** Entries whose POST is on its way. */
const inFlight = new Set<number>();
const listeners = new Set<() => void>();
let waitingHref: string | null = null;
let navigate: ((href: string) => void) | null = null;

function slotKey(slot: SlotRef): string {
  return `${slot.key}|${slot.owner_id ?? ""}|${slot.property_id ?? ""}`;
}

function unsaved(s: AnswerQueueState = state): boolean {
  return s.failed !== null || s.entries.some((e) => e.storedId === undefined);
}

function set(next: Partial<AnswerQueueState>): void {
  state = { ...state, ...next };
  arm(unsaved());
  for (const listener of listeners) listener();
}

export function answerQueueState(): AnswerQueueState {
  return state;
}

/** The sequence a read of the questions started at: a view in `views` with a higher one is newer. */
export function answerQueueSeq(): number {
  return seq;
}

export function subscribeAnswerQueue(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Whether every answer given is saved (none waiting, none failed). */
export function answersSaved(): boolean {
  return !unsaved();
}

/** Queue a plain answer (no rows to write); it is saved after the ones queued before it. */
export function enqueueAnswer(slot: SlotRef, body: AnswerBody): void {
  const entry: QueuedAnswer = { id: nextId++, slot, body, recordedAt: new Date().toISOString() };
  set({ entries: [...state.entries, entry] });
  void run();
}

/** „Erneut versuchen“: the failed answer is sent again, then the ones behind it. */
export function retryAnswers(): void {
  if (state.failed === null) return;
  set({ failed: null });
  void run();
}

/** The flow's saving line counts itself in, so the page's own line stays hidden meanwhile. */
export function countFlowNote(): () => void {
  set({ flowNotes: state.flowNotes + 1 });
  return () => set({ flowNotes: state.flowNotes - 1 });
}

/** The app's router, for following a link once the answers are saved. */
export function setAnswerNavigator(fn: ((href: string) => void) | null): void {
  navigate = fn;
}

// --- sending ----------------------------------------------------------------------------------

function storedIdOf(slot: SlotRef): string | null {
  const key = slotKey(slot);
  let id: string | null = null;
  for (const e of state.entries) if (e.storedId !== undefined && slotKey(e.slot) === key) id = e.storedId;
  return id;
}

/** The body as sent: a `supersedes_id` naming an answer not yet saved names the stored one. */
function resolved(entry: QueuedAnswer): AnswerBody {
  const answer = entry.body.answer;
  if (!answer.supersedes_id?.startsWith(PENDING_ID)) return entry.body;
  return { ...entry.body, answer: { ...answer, supersedes_id: storedIdOf(entry.slot) } };
}

function replace(entry: QueuedAnswer, storedId: string): void {
  set({ entries: state.entries.map((e) => (e.id === entry.id ? { ...e, storedId } : e)) });
}

/** Before a repeat: the slot's current answer as stored now. `landed` when it is this answer (same
 * value, choice and withdrawal, and not the one it replaces: its reply was lost); `current` is
 * what a repeat must name as replaced (the slot may have been answered elsewhere meanwhile, and
 * the old `supersedes_id` would then be refused every time). */
async function storedNow(entry: QueuedAnswer, body: AnswerBody): Promise<{ landed: string | null; current: string | null }> {
  const year = body.answer.tax_year;
  const view = await ok(api.GET("/api/tax/questionnaire", { params: { query: { tax_year: year } } }));
  const slot = view.slots.find(
    (s) => s.key === entry.slot.key && (s.owner_id ?? null) === entry.slot.owner_id && (s.property_id ?? null) === entry.slot.property_id,
  );
  const current = slot?.current_answer;
  if (!current) return { landed: null, current: null };
  const same =
    current.id !== (body.answer.supersedes_id ?? null) &&
    current.answer === body.answer.answer &&
    (current.choice ?? null) === (body.answer.choice ?? null) &&
    Boolean(current.withdrawn) === Boolean(body.answer.withdrawn);
  return { landed: same ? current.id : null, current: current.id };
}

async function send(entry: QueuedAnswer): Promise<string> {
  let body = resolved(entry);
  if (attempted.has(entry.id)) {
    const now = await storedNow(entry, body);
    if (now.landed !== null) return now.landed;
    body = { ...body, answer: { ...body.answer, supersedes_id: now.current } };
  }
  attempted.add(entry.id);
  inFlight.add(entry.id);
  try {
    const created = await ok(api.POST("/api/tax/questionnaire/answers", { body, keepalive: true }));
    return created.id;
  } finally {
    inFlight.delete(entry.id);
  }
}

/** Read the questions again for each year with saved answers on screen; the entries saved
 * before the read are then shown from it. */
async function refresh(): Promise<void> {
  const years = new Set(state.entries.filter((e) => e.storedId !== undefined).map((e) => e.body.answer.tax_year));
  for (const year of years) {
    if (state.entries.some((e) => e.storedId === undefined && e.body.answer.tax_year === year)) continue;
    const saved = new Set(state.entries.filter((e) => e.storedId !== undefined && e.body.answer.tax_year === year).map((e) => e.id));
    seq += 1;
    const at = seq;
    let view: View;
    try {
      view = await ok(api.GET("/api/tax/questionnaire", { params: { query: { tax_year: year } } }));
    } catch {
      continue; // the saved answers stay shown as saved; the next drain reads again
    }
    const views = new Map(state.views);
    views.set(year, { view, seq: at });
    set({ views, entries: state.entries.filter((e) => !saved.has(e.id)) });
  }
}

async function run(): Promise<void> {
  if (running) return;
  running = true;
  try {
    for (;;) {
      const next = state.entries.find((e) => e.storedId === undefined);
      if (next === undefined) {
        await refresh();
        if (state.entries.some((e) => e.storedId === undefined)) continue;
        break;
      }
      try {
        replace(next, await send(next));
      } catch (error) {
        set({ failed: error });
        waitingHref = null;
        return;
      }
    }
  } finally {
    running = false;
  }
  if (waitingHref !== null && answersSaved()) {
    const href = waitingHref;
    waitingHref = null;
    navigate?.(href); // the layout's line gives the router; it is on every signed-in page
  }
}

// --- leaving the page -------------------------------------------------------------------------

let armed = false;

function arm(on: boolean): void {
  if (typeof window === "undefined" || on === armed) return;
  armed = on;
  if (on) {
    window.addEventListener("beforeunload", onBeforeUnload);
    window.addEventListener("pagehide", onPageHide);
    document.addEventListener("click", onClick, true);
  } else {
    window.removeEventListener("beforeunload", onBeforeUnload);
    window.removeEventListener("pagehide", onPageHide);
    document.removeEventListener("click", onClick, true);
  }
}

function onBeforeUnload(event: BeforeUnloadEvent): void {
  event.preventDefault();
  event.returnValue = "";
}

/** The page goes: each answer not yet sent leaves now with keepalive, unless an earlier answer of
 * the queue (still unsaved) is for the same question, whose stored id it would have to name. */
function onPageHide(): void {
  const ahead = new Set<string>();
  for (const entry of state.entries) {
    if (entry.storedId !== undefined) continue;
    const key = slotKey(entry.slot);
    const free = !ahead.has(key) && !inFlight.has(entry.id) && !entry.body.answer.supersedes_id?.startsWith(PENDING_ID);
    ahead.add(key);
    if (!free) continue;
    attempted.add(entry.id);
    void fetch("/api/tax/questionnaire/answers", {
      method: "POST",
      keepalive: true,
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-Request-Id": crypto.randomUUID(), "Accept-Language": getLocale() },
      body: JSON.stringify(entry.body),
    }).catch(() => undefined);
  }
}

/** A click on a link of the app while an answer is unsaved: follow it once the queue is saved. */
function onClick(event: MouseEvent): void {
  if (navigate === null || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const target = event.target instanceof Element ? event.target.closest("a[href]") : null;
  if (!(target instanceof HTMLAnchorElement)) return;
  if ((target.target && target.target !== "_self") || target.hasAttribute("download")) return;
  const url = new URL(target.href, window.location.href);
  if (url.origin !== window.location.origin) return;
  if (url.pathname === window.location.pathname && url.search === window.location.search) return; // a panel by hash
  // A failed save does not hold the page: the queue outlives it, and the layout's line keeps
  // „Erneut versuchen“ on every page.
  if (state.failed !== null) return;
  event.preventDefault();
  waitingHref = url.pathname + url.search + url.hash;
  void run();
}
