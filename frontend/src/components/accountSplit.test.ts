import assert from "node:assert/strict";
import { test } from "node:test";

import {
  changedBufferPatches,
  formatEuroInput,
  parseNonNegativeEuro,
  shareBarPercent,
  splitSummaryMode,
} from "./accountSplit.ts";

test("parseNonNegativeEuro accepts German comma and dot decimals and rejects negatives", () => {
  assert.equal(parseNonNegativeEuro("1000"), "1000.00");
  assert.equal(parseNonNegativeEuro("1.400,50"), "1400.50");
  assert.equal(parseNonNegativeEuro("1400.50"), "1400.50");
  assert.equal(parseNonNegativeEuro("0,00"), "0.00");
  assert.equal(parseNonNegativeEuro("  250,5 "), "250.50");
  assert.equal(parseNonNegativeEuro("-10,00"), null);
  assert.equal(parseNonNegativeEuro(""), null);
  assert.equal(parseNonNegativeEuro("abc"), null);
  assert.equal(parseNonNegativeEuro("12,345"), null);
});

test("formatEuroInput converts canonical server string to comma decimal", () => {
  assert.equal(formatEuroInput("1000.00"), "1000,00");
  assert.equal(formatEuroInput("1500.5"), "1500,50");
  assert.equal(formatEuroInput("0.00"), "0,00");
});

test("changedBufferPatches emits only modified accounts and reports invalid ids", () => {
  const rows = [
    { account_id: "a1", min_buffer: "1000.00" },
    { account_id: "a2", min_buffer: "2000.00" },
  ];
  assert.deepEqual(
    changedBufferPatches(rows, { a1: "1000,00", a2: "2.500,00" }),
    { ok: true, patches: [{ account_id: "a2", min_buffer: "2500.00" }] },
  );
  assert.deepEqual(
    changedBufferPatches(rows, { a1: "-5", a2: "2000,00" }),
    { ok: false, invalidId: "a1" },
  );
  assert.deepEqual(
    changedBufferPatches(rows, { a1: "1000.00", a2: "2000,00" }),
    { ok: true, patches: [] },
  );
});

test("shareBarPercent and splitSummaryMode handle edge states", () => {
  assert.equal(shareBarPercent("0.0"), 0);
  assert.equal(shareBarPercent("-5"), 0);
  assert.equal(shareBarPercent("77.1"), 77.1);
  assert.equal(shareBarPercent("120"), 100);
  assert.equal(splitSummaryMode({ combined_remaining: "0.00", custom_total: null }), "done");
  assert.equal(splitSummaryMode({ combined_remaining: "0.00", custom_total: "500.00" }), "custom");
  assert.equal(splitSummaryMode({ combined_remaining: "10176.83", custom_total: null }), "combined");
});
