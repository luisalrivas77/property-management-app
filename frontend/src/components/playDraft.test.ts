// Unit tests of Durchspielen's draft rules (playDraft.ts): `npm run test:unit`.
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { type IncomeChange, withTypedIncome } from "./playDraft.ts";

const change = (monthly_net: string, from_month: string, to_month: string | null = null): IncomeChange => ({
  monthly_net,
  from_month,
  to_month,
  note_code: "other",
});

describe("withTypedIncome (phase 10 §7.19 (b) 5)", () => {
  it("cuts a saved change out of the typed months instead of stacking on it", () => {
    const saved = [change("-2000.00", "2027-01", "2027-11")];
    const typed = change("-8000.00", "2027-01");
    assert.deepEqual(withTypedIncome(saved, typed), [typed]);
  });

  it("keeps the saved change's months before and after a typed stretch", () => {
    const saved = [change("-250.00", "2027-03", "2027-12")];
    const typed = change("-500.00", "2027-06", "2027-08");
    assert.deepEqual(withTypedIncome(saved, typed), [change("-250.00", "2027-03", "2027-05"), change("-250.00", "2027-09", "2027-12"), typed]);
  });

  it("leaves changes outside the typed months whole, and everything without a typed row", () => {
    const saved = [change("100.00", "2026-01", "2026-06"), change("-50.00", "2028-01")];
    const typed = change("-500.00", "2027-01", "2027-12");
    assert.deepEqual(withTypedIncome(saved, typed), [...saved, typed]);
    assert.deepEqual(withTypedIncome(saved, null), saved);
  });
});
