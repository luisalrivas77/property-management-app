// Unit tests of the Dokumente list's display rules (documentRows.ts): `npm run test:unit`.
import assert from "node:assert/strict";
import { test } from "node:test";

import { isFlagged, newestFirst, rowDay, shownRows, startsOpen, stateCounts, stateOf, type RowFacts } from "./documentRows.ts";

const typed = { document_date: null as string | null };
const row = (id: string, extra: Partial<RowFacts> = {}): RowFacts => ({
  id,
  received_at: "2026-12-01T10:00:00Z",
  typing: typed,
  ...extra,
});

test("a row's state is the first that holds", () => {
  assert.equal(stateOf(row("a", { proposal_status: "ready", waits_for_import: true })), "ready");
  assert.equal(stateOf(row("a", { proposal_status: "failed" })), "unreadable");
  assert.equal(stateOf(row("a", { proposal_status: "blocked_tenant_data" })), "blocked");
  // §7.46 (6), D633: a file waiting for „Auf Konto importieren“ is never „Nicht lesbar“
  assert.equal(stateOf(row("a", { waits_for_import: true, proposal_status: "failed" })), "import");
  assert.equal(stateOf(row("a", { waits_for_import: true })), "import");
  assert.equal(stateOf(row("a", { proposal_status: "running" })), "reading");
  assert.equal(stateOf(row("a", { proposal_status: "applied" })), null);
  assert.equal(stateOf(row("a")), null);
});

test("a row in flight is not flagged, an untyped one is", () => {
  assert.equal(isFlagged(row("a", { proposal_status: "queued" })), false);
  assert.equal(isFlagged(row("a", { proposal_status: "ready" })), true);
  assert.equal(isFlagged(row("a", { typing: null })), true);
  assert.equal(isFlagged(row("a")), false);
});

test("the day is the document's own date, else the received day in Berlin", () => {
  assert.equal(rowDay(row("a", { typing: { document_date: "2024-03-01" } })), "2024-03-01");
  assert.equal(rowDay(row("a", { received_at: "2026-11-30T23:30:00Z" })), "2026-12-01");
  assert.equal(rowDay(row("a", { typing: null, received_at: "2026-11-30T12:00:00Z" })), "2026-11-30");
});

test("newest first by the shown day, then by the moment received, then by id", () => {
  const rows = [
    row("old", { typing: { document_date: "2025-03-20" } }),
    row("new", { typing: { document_date: "2026-12-02" } }),
    row("b", { received_at: "2026-11-04T09:00:00Z" }),
    row("a", { received_at: "2026-11-04T09:00:00Z" }),
    row("later", { received_at: "2026-11-04T15:00:00Z" }),
  ];
  assert.deepEqual(
    newestFirst(rows).map((r) => r.id),
    ["new", "later", "b", "a", "old"],
  );
});

test("up to five rows show whole, more show four and every flagged row", () => {
  const five = ["a", "b", "c", "d", "e"].map((id) => row(id));
  assert.equal(shownRows(five).length, 5);
  const many = ["a", "b", "c", "d", "e", "f", "g"].map((id) => row(id, id === "f" ? { proposal_status: "ready" } : {}));
  assert.deepEqual(
    shownRows(many).map((r) => r.id),
    ["a", "b", "c", "d", "f"],
  );
  assert.deepEqual(
    shownRows(["a", "b", "c", "d", "e", "f"].map((id) => row(id, id === "b" ? { proposal_status: "ready" } : {}))).map((r) => r.id),
    ["a", "b", "c", "d"],
  );
});

test("the counts never count a document twice", () => {
  const counts = stateCounts([
    row("a", { proposal_status: "ready" }),
    row("b", { proposal_status: "ready" }),
    row("c", { proposal_status: "failed", typing: null }),
    row("d", { typing: null }),
    row("e"),
    row("f", { proposal_status: "failed", waits_for_import: true, typing: null }),
    row("g", { waits_for_import: true }),
  ]);
  assert.deepEqual(counts, { ready: 2, unreadable: 1, toImport: 2, open: 1 });
});

test("a card starts open when something waits in it", () => {
  assert.equal(startsOpen([row("a"), row("b")]), false);
  assert.equal(startsOpen([row("a"), row("b", { waits_for_import: true })]), true);
  assert.equal(startsOpen([]), false);
});
