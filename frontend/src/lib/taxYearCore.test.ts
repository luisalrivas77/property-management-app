import assert from "node:assert/strict";
import { test } from "node:test";

import { activeTaxYear } from "./taxYearCore.ts";

test("activeTaxYear picks the latest supported year at or before todayYear", () => {
  assert.equal(activeTaxYear(2026, [2025, 2026]), 2026);
  assert.equal(activeTaxYear(2027, [2026]), 2026);
  assert.equal(activeTaxYear(2035, [2025, 2026, 2027]), 2027);
  assert.equal(activeTaxYear(2027, [2026, 2027]), 2027);
});

test("activeTaxYear falls back to the latest supported year when todayYear precedes all files", () => {
  assert.equal(activeTaxYear(2024, [2026, 2027]), 2027);
});

test("activeTaxYear falls back to todayYear when supportedYears is empty", () => {
  assert.equal(activeTaxYear(2027, []), 2027);
});
