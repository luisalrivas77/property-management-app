// Unit tests of the updating line's state (updating.ts, phase 10 §7.34 (b)): `npm run test:unit`.
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  UPDATING_HEADER,
  answeredUpdating,
  clearUpdating,
  isUpdating,
  keepUnlessUpdating,
  noteAnswer,
  subscribeUpdating,
} from "./updating.ts";

test("a read answered with the last figures shows the line until the same read answers current", () => {
  clearUpdating();
  let calls = 0;
  const stop = subscribeUpdating(() => calls++);
  noteAnswer("/api/health", false);
  assert.equal(isUpdating(), false);
  noteAnswer("/api/health", true);
  noteAnswer("/api/household-goal", true);
  assert.equal(isUpdating(), true);
  noteAnswer("/api/health", false);
  assert.equal(isUpdating(), true); // the goal still shows its last figures
  noteAnswer("/api/household-goal", false);
  assert.equal(isUpdating(), false);
  assert.equal(calls, 4);
  stop();
});

test("a new page starts without the line", () => {
  noteAnswer("/api/inbox", true);
  assert.equal(isUpdating(), true);
  clearUpdating();
  assert.equal(isUpdating(), false);
});

test("an answer with the last figures is never kept for a later reuse", () => {
  const answer = (updating: boolean) => ({
    headers: new Headers(updating ? { [UPDATING_HEADER]: "1" } : {}),
  });
  assert.equal(answeredUpdating(answer(true)), true);
  assert.equal(answeredUpdating(answer(false)), false);
  assert.equal(keepUnlessUpdating(["a"], answer(true), 5), null);
  assert.deepEqual(keepUnlessUpdating(["a"], answer(false), 5), { items: ["a"], at: 5 });
});
