// Unit tests of the bar „KI ist aus“ (aiOff.ts): `npm run test:unit`.
import assert from "node:assert/strict";
import { test } from "node:test";

import { aiOffReason } from "./aiOff.ts";

test("no answer or an AI that is on shows no bar", () => {
  assert.equal(aiOffReason(null), null);
  assert.equal(aiOffReason({ off: false, reason: null }), null);
  assert.equal(aiOffReason({ off: false, reason: "limit" }), null);
});

test("an AI that is off names its reason", () => {
  for (const reason of ["limit", "auth", "unreachable", "error"] as const) {
    assert.equal(aiOffReason({ off: true, reason }), reason);
  }
});

test("off without a reason reads as an error at the provider", () => {
  assert.equal(aiOffReason({ off: true, reason: null }), "error");
  assert.equal(aiOffReason({ off: true }), "error");
});
