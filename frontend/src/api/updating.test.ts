// Unit tests of the updating line's state (updating.ts, phase 10 §7.34 (b)): `npm run test:unit`.
import assert from "node:assert/strict";
import { test } from "node:test";

import { clearUpdating, isUpdating, noteAnswer, subscribeUpdating } from "./updating.ts";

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
