// Phase 10 §7.39, third pass (D565): the yearly questions' plain answers, saved after the screen
// has moved on, are never lost. Before, each flow kept its own promise chain: leaving the page
// (a full navigation, a reload, a closed tab) before a save had landed dropped it, and a failed
// save was taken off the list while the later ones went on.
//
// - One queue for the whole app (it outlives the flow that answered), saved in the order given,
//   one POST after the other; the POST is sent with `keepalive`, so a save already on its way
//   lands even when the page closes right after.
// - A failed save stops the queue at that answer: the later ones wait behind it, nothing is sent,
//   dropped or reordered until the line under the questions is answered (D565 (b)–(d)):
//   - the server could not be reached or refused for a passing reason: „Erneut versuchen“
//     (retryAnswers) sends the same answer again;
//   - the question was answered meanwhile elsewhere: „Meine Antwort übernehmen“ (retryAnswers,
//     the repeat replaces the answer stored now) or „Andere behalten“ (keepOtherAnswer: this
//     answer and the later ones to the same question are dropped). Never replaced silently;
//   - a refusal no repeat can cure (unknown question, wrong scope, a replaced answer that does not
//     exist, a field the server rejects): „Antwort verwerfen“ (discardFailedAnswer) drops that one
//     answer and the queue goes on.
//   Before a repeat the year's questions are read: an answer that landed although its reply was
//   lost counts as saved instead of being refused as a second answer, and the repeat names the
//   answer stored now as the one it replaces.
// - While an answer is not saved, leaving the page asks first (beforeunload), and a click on a
//   link of the app waits until every answer is stored, then follows the link (before the
//   questions are read again); a held link is forgotten when the page moves another way (back,
//   a button's navigation). With a failed save a link goes at once: the layout's line keeps the
//   failure's buttons on every page.
// - If the page is left anyway, on `pagehide` every answer not stored leaves with keepalive: one
//   on its way again (it may still sit in the client's deploy retry; a twin is refused by the
//   server under the workspace lock), the others with the replaced answer's stored id, unless an
//   earlier answer to the same question is still unsaved (known limit, D565 (e): that later
//   answer is then covered only by the warning).
// - An explicit sign-out clears the queue (after a warning if something is unsaved); a 401 keeps
//   it, for „Erneut versuchen“ after signing in again.
// - The questions are read once the queue has drained (GET /tax/questionnaire per year), not
//   after every answer; until then the screen shows the answers as saved.
//
// This file holds the queue without the app's client (unit-tested with a stub server,
// answerQueue.test.ts); answerQueue.ts gives it the client and is what the app imports.
import type { components } from "./types";

type Schemas = components["schemas"];
type AnswerBody = Schemas["QuestionnaireAnswerBody"];
type View = Schemas["QuestionnaireView"];

/** How the queue reaches the server. */
export interface AnswerTransport {
  /** POST /api/tax/questionnaire/answers with keepalive; resolves to the stored answer. */
  post(body: AnswerBody): Promise<{ id: string }>;
  /** GET /api/tax/questionnaire for one tax year. */
  read(year: number): Promise<View>;
  /** The page goes: send this body with keepalive and forget it. */
  beacon(body: AnswerBody): void;
}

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
  /** The question as shown, for the failure line. */
  readonly label?: string;
  /** The stored answer's id once its POST landed; the entry stays (shown as saved) until the
   * year's questions have been read again. */
  readonly storedId?: string;
}

/** Why the queue stopped: `retry` a passing failure, `conflict` the question was answered
 * elsewhere meanwhile, `final` a refusal no repeat can cure. */
export type FailureKind = "retry" | "conflict" | "final";

export interface QueueFailure {
  readonly error: unknown;
  readonly kind: FailureKind;
  readonly entryId: number;
  readonly label: string | null;
}

export interface AnswerQueueState {
  readonly entries: readonly QueuedAnswer[];
  /** The save the queue stopped at, or null. */
  readonly failed: QueueFailure | null;
  /** The questions as read after the queue drained, per tax year, with the read's sequence. */
  readonly views: ReadonlyMap<number, { view: View; seq: number }>;
  /** How many flows show the saving line themselves (the page's line then stays hidden). */
  readonly flowNotes: number;
}

const EMPTY: AnswerQueueState = { entries: [], failed: null, views: new Map(), flowNotes: 0 };

let transport: AnswerTransport | null = null;
let state: AnswerQueueState = EMPTY;
let nextId = 1;
let seq = 0;
let running = false;
/** Bumped by clearAnswers: a run started before stops touching the state. */
let epoch = 0;
/** Entries whose POST may have reached the server (sent and failed, or sent on pagehide). */
const attempted = new Set<number>();
/** Entries whose POST is on its way, with the body sent. */
const inFlight = new Map<number, AnswerBody>();
const listeners = new Set<() => void>();
let held: { href: string; from: string } | null = null;
let navigate: ((href: string) => void) | null = null;

export function setAnswerTransport(next: AnswerTransport | null): void {
  transport = next;
}

function slotKey(entry: QueuedAnswer): string {
  const s = entry.slot;
  return `${entry.body.answer.tax_year}|${s.key}|${s.owner_id ?? ""}|${s.property_id ?? ""}`;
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
export function enqueueAnswer(slot: SlotRef, body: AnswerBody, label?: string): void {
  const entry: QueuedAnswer = { id: nextId++, slot, body, recordedAt: new Date().toISOString(), label };
  set({ entries: [...state.entries, entry] });
  void run();
}

/** „Erneut versuchen“ and „Meine Antwort übernehmen“: the failed answer is sent again (replacing
 * the answer stored now), then the ones behind it. */
export function retryAnswers(): void {
  if (state.failed === null || state.failed.kind === "final") return;
  set({ failed: null });
  void run();
}

/** „Andere behalten“: the answer given elsewhere stays; this one and the later ones to the same
 * question are dropped, the queue goes on. */
export function keepOtherAnswer(): void {
  const failed = state.failed;
  if (failed === null || failed.kind !== "conflict") return;
  const entry = state.entries.find((e) => e.id === failed.entryId);
  const key = entry ? slotKey(entry) : null;
  const at = state.entries.findIndex((e) => e.id === failed.entryId);
  set({
    failed: null,
    entries: state.entries.filter((e, i) => !(e.id === failed.entryId || (i > at && e.storedId === undefined && slotKey(e) === key))),
  });
  void run();
}

/** „Antwort verwerfen“: a refusal no repeat cures; that one answer is dropped, the queue goes on. */
export function discardFailedAnswer(): void {
  const failed = state.failed;
  if (failed === null || failed.kind !== "final") return;
  set({ failed: null, entries: state.entries.filter((e) => e.id !== failed.entryId) });
  void run();
}

/** An explicit sign-out: everything queued is forgotten. */
export function clearAnswers(): void {
  epoch += 1;
  attempted.clear();
  inFlight.clear();
  held = null;
  running = false;
  set({ entries: [], failed: null, views: new Map() });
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

/** The kind of a failed save, from the API's error (status, rule codes). */
export function failureKind(error: unknown): FailureKind {
  const e = error as { status?: unknown; body?: { codes?: string[] | null; code?: string | null } | null } | null;
  const status = typeof e?.status === "number" ? e.status : null;
  const codes = [...(e?.body?.codes ?? []), ...(e?.body?.code ? [e.body.code] : [])];
  if (status === 409 || codes.includes("questionnaire.not_current")) return "conflict";
  if (status === 400 || status === 404 || status === 422) return "final";
  return "retry"; // no answer (network), 401 (signed out), 403, 429, 5xx
}

// --- sending ----------------------------------------------------------------------------------

function storedIdOf(entry: QueuedAnswer): string | null {
  const key = slotKey(entry);
  let id: string | null = null;
  for (const e of state.entries) if (e.storedId !== undefined && slotKey(e) === key) id = e.storedId;
  return id;
}

/** The body as sent: a `supersedes_id` naming an answer not yet saved names the stored one. */
function resolved(entry: QueuedAnswer): AnswerBody {
  const answer = entry.body.answer;
  if (!answer.supersedes_id?.startsWith(PENDING_ID)) return entry.body;
  return { ...entry.body, answer: { ...answer, supersedes_id: storedIdOf(entry) } };
}

function replace(entry: QueuedAnswer, storedId: string): void {
  set({ entries: state.entries.map((e) => (e.id === entry.id ? { ...e, storedId } : e)) });
}

/** Before a repeat: the slot's current answer as stored now. `landed` when it is this answer (same
 * value, choice and withdrawal, and not the one it replaces: its reply was lost); `current` is
 * what a repeat must name as replaced. */
async function storedNow(t: AnswerTransport, entry: QueuedAnswer, body: AnswerBody): Promise<{ landed: string | null; current: string | null }> {
  const view = await t.read(body.answer.tax_year);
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

async function send(t: AnswerTransport, entry: QueuedAnswer): Promise<string> {
  let body = resolved(entry);
  if (attempted.has(entry.id)) {
    const now = await storedNow(t, entry, body);
    if (now.landed !== null) return now.landed;
    body = { ...body, answer: { ...body.answer, supersedes_id: now.current } };
  }
  attempted.add(entry.id);
  inFlight.set(entry.id, body);
  try {
    return (await t.post(body)).id;
  } finally {
    inFlight.delete(entry.id);
  }
}

/** Read the questions again for each year with saved answers on screen; the entries saved
 * before the read are then shown from it. */
async function refresh(t: AnswerTransport, at: number): Promise<void> {
  const years = new Set(state.entries.filter((e) => e.storedId !== undefined).map((e) => e.body.answer.tax_year));
  for (const year of years) {
    if (state.entries.some((e) => e.storedId === undefined && e.body.answer.tax_year === year)) continue;
    const saved = new Set(state.entries.filter((e) => e.storedId !== undefined && e.body.answer.tax_year === year).map((e) => e.id));
    seq += 1;
    const readAt = seq;
    let view: View;
    try {
      view = await t.read(year);
    } catch {
      continue; // the saved answers stay shown as saved; the next drain reads again
    }
    if (at !== epoch) return;
    const views = new Map(state.views);
    views.set(year, { view, seq: readAt });
    set({ views, entries: state.entries.filter((e) => !saved.has(e.id)) });
  }
}

async function run(): Promise<void> {
  const t = transport;
  if (running || t === null || state.failed !== null) return;
  running = true;
  const at = epoch;
  try {
    for (;;) {
      if (at !== epoch || state.failed !== null) return;
      const next = state.entries.find((e) => e.storedId === undefined);
      if (next === undefined) {
        followHeldLink(); // every answer is stored: the link goes now, not after the re-read
        await refresh(t, at);
        if (at !== epoch) return;
        if (state.entries.some((e) => e.storedId === undefined)) continue;
        return;
      }
      let storedId: string;
      try {
        storedId = await send(t, next);
      } catch (error) {
        if (at !== epoch) return;
        set({ failed: { error, kind: failureKind(error), entryId: next.id, label: next.label ?? null } });
        held = null;
        return;
      }
      if (at !== epoch) return;
      replace(next, storedId);
    }
  } finally {
    if (at === epoch) running = false;
  }
}

function here(): string {
  return window.location.pathname + window.location.search;
}

function followHeldLink(): void {
  if (held === null) return;
  const { href, from } = held;
  held = null;
  if (typeof window !== "undefined" && here() !== from) return; // the page went elsewhere meanwhile
  navigate?.(href); // the layout's line gives the router; it is on every signed-in page
}

// --- leaving the page -------------------------------------------------------------------------

let armed = false;

function arm(on: boolean): void {
  if (typeof window === "undefined" || on === armed) return;
  armed = on;
  if (on) {
    window.addEventListener("beforeunload", onBeforeUnload);
    window.addEventListener("pagehide", onPageHide);
    window.addEventListener("popstate", onPopState);
    document.addEventListener("click", onClick, true);
  } else {
    window.removeEventListener("beforeunload", onBeforeUnload);
    window.removeEventListener("pagehide", onPageHide);
    window.removeEventListener("popstate", onPopState);
    document.removeEventListener("click", onClick, true);
  }
}

function onBeforeUnload(event: BeforeUnloadEvent): void {
  event.preventDefault();
  event.returnValue = "";
}

function onPopState(): void {
  held = null; // back or forward: the held link is not where the user wants to go any more
}

/** The page goes: each answer not stored leaves now with keepalive. One on its way goes again with
 * the body it was sent with (it may still wait in the client's deploy retry; if the first one
 * lands, the server refuses the twin). The others go with the replaced answer's stored id, unless
 * an earlier answer to the same question is still unsaved (it would have to name that one's id). */
function onPageHide(): void {
  const t = transport;
  if (t === null) return;
  const ahead = new Set<string>();
  for (const entry of state.entries) {
    if (entry.storedId !== undefined) continue;
    const key = slotKey(entry);
    const sending = inFlight.get(entry.id);
    const body = sending ?? resolved(entry);
    const free = sending !== undefined || (!ahead.has(key) && !body.answer.supersedes_id?.startsWith(PENDING_ID));
    ahead.add(key);
    if (!free) continue;
    attempted.add(entry.id);
    t.beacon(body);
  }
}

/** A click on a link of the app while an answer is unsaved: follow it once every answer is stored. */
function onClick(event: MouseEvent): void {
  if (navigate === null || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const target = event.target instanceof Element ? event.target.closest("a[href]") : null;
  if (!(target instanceof HTMLAnchorElement)) return;
  if ((target.target && target.target !== "_self") || target.hasAttribute("download")) return;
  const url = new URL(target.href, window.location.href);
  if (url.origin !== window.location.origin) return;
  if (url.pathname === window.location.pathname && url.search === window.location.search) return; // a panel by hash
  // A failed save does not hold the page: the queue outlives it, and the layout's line keeps the
  // failure's buttons on every page.
  if (state.failed !== null) return;
  event.preventDefault();
  held = { href: url.pathname + url.search + url.hash, from: here() };
  void run();
}

/** For the unit tests: back to an empty queue with no listeners. */
export function resetAnswerQueueForTests(): void {
  clearAnswers();
  arm(false);
  listeners.clear();
  navigate = null;
  state = EMPTY;
}
