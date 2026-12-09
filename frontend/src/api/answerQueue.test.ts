// Unit tests of the yearly questions' save queue (answerQueueCore.ts, phase 10 §7.39 third pass,
// D565) against a stub server with the API's slot rules (services/questionnaire.py: one current
// answer per slot; a correction names the current one; a twin is refused): `npm run test:unit`.
import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

import {
  PENDING_ID,
  answerQueueState,
  answersSaved,
  clearAnswers,
  discardFailedAnswer,
  enqueueAnswer,
  failureKind,
  keepOtherAnswer,
  resetAnswerQueueForTests,
  retryAnswers,
  setAnswerNavigator,
  setAnswerTransport,
} from "./answerQueueCore.ts";
import type { components } from "./types";

type Body = components["schemas"]["QuestionnaireAnswerBody"];

// --- a browser just big enough for the queue's listeners ---------------------------------------

type Handler = (event: unknown) => void;
const handlers: Record<string, Set<Handler>> = {};
const on = (type: string, f: Handler) => (handlers[type] ??= new Set()).add(f);
const off = (type: string, f: Handler) => handlers[type]?.delete(f);
const g = globalThis as Record<string, unknown>;
const location = { href: "http://app/tax/2026?tab=angaben", origin: "http://app", pathname: "/tax/2026", search: "?tab=angaben" };
g.window = { addEventListener: on, removeEventListener: off, location };
g.document = { addEventListener: on, removeEventListener: off };
class FakeElement {
  closest() {
    return this;
  }
}
class FakeAnchor extends FakeElement {
  href: string;
  target = "";
  constructor(href: string) {
    super();
    this.href = href;
  }
  hasAttribute() {
    return false;
  }
}
g.Element = FakeElement;
g.HTMLAnchorElement = FakeAnchor;

const fire = (type: string, event: unknown = {}) => {
  for (const f of [...(handlers[type] ?? [])]) f(event);
};
const armed = (type: string) => (handlers[type]?.size ?? 0) > 0;
/** A left click on an app link; true when the queue held it. */
function click(href: string): boolean {
  let held = false;
  fire("click", { target: new FakeAnchor(href), button: 0, defaultPrevented: false, preventDefault: () => (held = true) });
  return held;
}
const settle = async (n = 40) => {
  for (let i = 0; i < n; i++) await new Promise((r) => setImmediate(r));
};
function hold() {
  let release!: () => void;
  const promise = new Promise<void>((r) => (release = r));
  return { promise, release };
}

// --- the stub server ---------------------------------------------------------------------------

interface Row {
  id: string;
  question_key: string;
  tax_year: number;
  answer: string;
  supersedes_id: string | null;
  withdrawn: boolean;
  by: string;
}
type Mode = "ok" | "neterr" | "lostreply" | "refuse" | { hold: Promise<void> };
const srv = { rows: [] as Row[], plan: [] as Mode[], n: 0, posts: [] as string[], readHold: null as Promise<void> | null, dead: false };

const slotOf = (a: { question_key: string; tax_year: number }) => `${a.question_key}|${a.tax_year}`;
function current(a: { question_key: string; tax_year: number }): Row[] {
  const replaced = new Set(srv.rows.map((r) => r.supersedes_id).filter(Boolean));
  return srv.rows.filter((r) => slotOf(r) === slotOf(a) && !r.withdrawn && !replaced.has(r.id));
}
function refused(status: number, code: string) {
  return Object.assign(new Error(code), { status, body: { error: "rule_violation", codes: [code] } });
}
function apply(body: Body, by: string): Row {
  const a = body.answer;
  const now = current(a);
  srv.posts.push(`${by} ${a.question_key}/${a.tax_year}=${a.answer}`);
  if (a.supersedes_id != null) {
    const old = srv.rows.find((r) => r.id === a.supersedes_id);
    if (!old) throw Object.assign(new Error("404"), { status: 404, body: { error: "not_found" } });
    if (slotOf(old) !== slotOf(a)) throw refused(422, "questionnaire.scope_invalid");
    if (!now.some((r) => r.id === old.id)) throw refused(422, "questionnaire.not_current");
  }
  if (now.some((r) => r.id !== a.supersedes_id)) throw refused(422, "questionnaire.not_current");
  const row: Row = {
    id: `id${++srv.n}`,
    question_key: a.question_key,
    tax_year: a.tax_year,
    answer: a.answer,
    supersedes_id: a.supersedes_id ?? null,
    withdrawn: Boolean(a.withdrawn),
    by,
  };
  srv.rows.push(row);
  return row;
}
const answerOf = (key: string, year = 2026) => current({ question_key: key, tax_year: year }).map((r) => `${r.answer} by ${r.by}`).join(",") || "none";

setAnswerTransport({
  async post(body) {
    if (srv.dead) return new Promise(() => {}); // the page is gone: nothing new starts
    const mode = srv.plan.shift() ?? "ok";
    if (typeof mode === "object") await mode.hold;
    await null;
    if (mode === "neterr") throw new Error("network");
    if (mode === "refuse") throw refused(422, "questionnaire.scope_invalid");
    const row = apply(body, "queue");
    if (mode === "lostreply") throw new Error("reply lost");
    return row;
  },
  async read(year) {
    if (srv.dead) return new Promise(() => {});
    if (srv.readHold) await srv.readHold;
    const slots = new Map<string, Row>();
    for (const r of srv.rows) if (r.tax_year === year) slots.set(slotOf(r), r);
    return {
      slots: [...slots.values()].map((r) => ({ key: r.question_key, owner_id: null, property_id: null, current_answer: current(r)[0] ?? null })),
    } as never;
  },
  beacon(body) {
    try {
      apply(body, "pagehide");
    } catch {
      // refused: the page is gone, nobody reads it
    }
  },
});

const slot = (key: string) => ({ key, owner_id: null, property_id: null });
function body(key: string, answer: string, supersedes: string | null = null, year = 2026): Body {
  return {
    answer: { question_key: key, tax_year: year, owner_id: null, property_id: null, answer, choice: null, supersedes_id: supersedes, carried_from_id: null, withdrawn: false },
    return_inputs: [],
    tax_inputs: [],
  } as Body;
}

beforeEach(() => {
  resetAnswerQueueForTests();
  Object.assign(srv, { rows: [], plan: [], n: 0, posts: [], readHold: null, dead: false });
});

// --- the tests ---------------------------------------------------------------------------------

test("a failed save stops the queue: a later answer is not sent until „Erneut versuchen“, then both are stored", async () => {
  srv.plan = ["neterr"];
  enqueueAnswer(slot("Q1"), body("Q1", "no"));
  await settle();
  assert.equal(answerQueueState().failed?.kind, "retry");
  enqueueAnswer(slot("Q2"), body("Q2", "no"));
  await settle();
  assert.deepEqual(srv.posts, [], "nothing reached the server");
  assert.equal(answerOf("Q2"), "none");
  retryAnswers();
  await settle();
  assert.equal(answerQueueState().failed, null);
  assert.equal(answerOf("Q1"), "no by queue");
  assert.equal(answerOf("Q2"), "no by queue");
  assert.equal(answersSaved(), true);
  assert.equal(armed("beforeunload"), false);
});

test("a save whose reply was lost counts as saved on the repeat: one row, no twin", async () => {
  srv.plan = ["lostreply"];
  enqueueAnswer(slot("Q1"), body("Q1", "no"));
  await settle();
  assert.equal(answerQueueState().failed?.kind, "retry");
  retryAnswers();
  await settle();
  assert.equal(srv.rows.length, 1);
  assert.equal(answersSaved(), true);
});

test("answered elsewhere meanwhile: nothing replaced until „Meine Antwort übernehmen“, the later answers wait", async () => {
  apply(body("Q1", "yes"), "partner");
  enqueueAnswer(slot("Q1"), body("Q1", "no"), "Frage eins?");
  await settle();
  const failed = answerQueueState().failed;
  assert.equal(failed?.kind, "conflict");
  assert.equal(failed?.label, "Frage eins?");
  enqueueAnswer(slot("Q2"), body("Q2", "no"));
  await settle();
  assert.equal(answerOf("Q1"), "yes by partner");
  assert.equal(answerOf("Q2"), "none");
  retryAnswers(); // „Meine Antwort übernehmen“
  await settle();
  assert.equal(answerOf("Q1"), "no by queue");
  assert.equal(answerOf("Q2"), "no by queue");
  assert.equal(answerQueueState().failed, null);
});

test("answered elsewhere meanwhile: „Andere behalten“ drops this answer and the later ones to the same question", async () => {
  apply(body("Q1", "yes"), "partner");
  enqueueAnswer(slot("Q1"), body("Q1", "no"));
  enqueueAnswer(slot("Q2"), body("Q2", "no"));
  enqueueAnswer(slot("Q1"), body("Q1", "maybe", `${PENDING_ID}Q1`));
  await settle();
  assert.equal(answerQueueState().failed?.kind, "conflict");
  keepOtherAnswer();
  await settle();
  assert.equal(answerOf("Q1"), "yes by partner");
  assert.equal(answerOf("Q2"), "no by queue");
  assert.equal(answersSaved(), true);
});

test("a refusal no repeat cures: „Erneut versuchen“ does nothing, „Antwort verwerfen“ drops it and the queue goes on", async () => {
  srv.plan = ["refuse"];
  enqueueAnswer(slot("Q1"), body("Q1", "no"));
  enqueueAnswer(slot("Q2"), body("Q2", "no"));
  await settle();
  assert.equal(answerQueueState().failed?.kind, "final");
  retryAnswers();
  await settle();
  assert.equal(answerQueueState().failed?.kind, "final");
  assert.deepEqual(srv.posts, []);
  discardFailedAnswer();
  await settle();
  assert.equal(answerOf("Q1"), "none");
  assert.equal(answerOf("Q2"), "no by queue");
  assert.equal(answersSaved(), true);
});

test("the kind of a failure follows the API's answer", () => {
  assert.equal(failureKind(new Error("network")), "retry");
  assert.equal(failureKind({ status: 401, body: null }), "retry");
  assert.equal(failureKind({ status: 503, body: null }), "retry");
  assert.equal(failureKind({ status: 409, body: { codes: [] } }), "conflict");
  assert.equal(failureKind({ status: 422, body: { codes: ["questionnaire.not_current"] } }), "conflict");
  assert.equal(failureKind({ status: 422, body: { codes: ["questionnaire.unknown_key"] } }), "final");
  assert.equal(failureKind({ status: 404, body: null }), "final");
  assert.equal(failureKind({ status: 422, body: { error: "validation" } }), "final");
});

test("pagehide: an answer changed again after the first one was stored leaves with the stored id", async () => {
  const h = hold();
  srv.plan = ["ok", { hold: h.promise }];
  enqueueAnswer(slot("Q1"), body("Q1", "yes"));
  enqueueAnswer(slot("Q2"), body("Q2", "no"));
  enqueueAnswer(slot("Q1"), body("Q1", "no", `${PENDING_ID}Q1`));
  await settle();
  fire("pagehide");
  srv.dead = true;
  h.release();
  await settle();
  assert.equal(answerOf("Q1"), "no by pagehide");
  assert.equal(answerOf("Q2"), "no by pagehide", "the one on its way went again; its twin was refused");
  assert.equal(srv.rows.filter((r) => r.question_key === "Q2").length, 1);
});

test("pagehide: the same question in two tax years are two questions", async () => {
  const h = hold();
  srv.plan = [{ hold: h.promise }];
  enqueueAnswer(slot("Q1"), body("Q1", "yes", null, 2026));
  enqueueAnswer(slot("Q1"), body("Q1", "no", null, 2025));
  await settle();
  fire("pagehide");
  srv.dead = true;
  h.release();
  await settle();
  assert.equal(answerOf("Q1", 2026), "yes by pagehide");
  assert.equal(answerOf("Q1", 2025), "no by pagehide");
});

test("pagehide: an answer waiting in the client's retry goes again, and the late first one is refused as a twin", async () => {
  const h = hold();
  srv.plan = [{ hold: h.promise }];
  enqueueAnswer(slot("Q1"), body("Q1", "yes"));
  await settle();
  fire("pagehide");
  h.release(); // the retry's POST arrives after the page's keepalive one
  await settle();
  assert.deepEqual(
    srv.rows.map((r) => `${r.answer} by ${r.by}`),
    ["yes by pagehide"],
  );
});

test("pagehide: a later answer to a question whose first answer is still unsaved is not sent (known limit, the warning covers it)", async () => {
  const h = hold();
  srv.plan = [{ hold: h.promise }];
  enqueueAnswer(slot("Q1"), body("Q1", "yes"));
  enqueueAnswer(slot("Q1"), body("Q1", "no", `${PENDING_ID}Q1`));
  await settle();
  assert.equal(armed("beforeunload"), true);
  fire("pagehide");
  srv.dead = true;
  h.release();
  await settle();
  assert.equal(answerOf("Q1"), "yes by pagehide");
});

test("a held link is followed once every answer is stored, before the re-read; a second click then goes by itself", async () => {
  const went: string[] = [];
  setAnswerNavigator((href) => went.push(href));
  const post = hold();
  const read = hold();
  srv.plan = [{ hold: post.promise }];
  srv.readHold = read.promise;
  enqueueAnswer(slot("Q1"), body("Q1", "no"));
  await settle();
  assert.equal(click("http://app/documents"), true);
  post.release();
  await settle();
  assert.deepEqual(went, ["/documents"], "followed before the questions are read again");
  assert.equal(click("http://app/accounts"), false, "nothing unsaved: the browser follows it");
  read.release();
  await settle();
  assert.deepEqual(went, ["/documents"], "exactly one push");
});

test("a held link is forgotten when the user goes back meanwhile", async () => {
  const went: string[] = [];
  setAnswerNavigator((href) => went.push(href));
  const post = hold();
  srv.plan = [{ hold: post.promise }];
  enqueueAnswer(slot("Q1"), body("Q1", "no"));
  await settle();
  assert.equal(click("http://app/documents"), true);
  fire("popstate");
  post.release();
  await settle();
  assert.deepEqual(went, []);
});

test("a held link is forgotten when the page moved another way meanwhile", async () => {
  const went: string[] = [];
  setAnswerNavigator((href) => went.push(href));
  const post = hold();
  srv.plan = [{ hold: post.promise }];
  enqueueAnswer(slot("Q1"), body("Q1", "no"));
  await settle();
  assert.equal(click("http://app/documents"), true);
  location.pathname = "/accounts"; // a button's router.push
  post.release();
  await settle();
  location.pathname = "/tax/2026";
  assert.deepEqual(went, []);
});

test("signing out clears the queue; a save still on its way changes nothing after", async () => {
  const post = hold();
  srv.plan = [{ hold: post.promise }, "neterr"];
  enqueueAnswer(slot("Q1"), body("Q1", "no"));
  enqueueAnswer(slot("Q2"), body("Q2", "no"));
  await settle();
  clearAnswers();
  assert.equal(answersSaved(), true);
  assert.equal(armed("beforeunload"), false);
  post.release();
  await settle();
  assert.equal(answerQueueState().entries.length, 0);
  assert.equal(answerQueueState().failed, null);
  assert.equal(answerOf("Q2"), "none");
});
