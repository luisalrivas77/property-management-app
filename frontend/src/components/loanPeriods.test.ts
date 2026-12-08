// Unit tests of the Tilgungsplan's periods (loanPeriods.ts, phase 10 D534): `npm run test:unit`.
import assert from "node:assert/strict";
import { test } from "node:test";

import { loanPeriods, monthYear, type PeriodEntry } from "./loanPeriods.ts";

function entry(number: number, payment: string, rate = "0.036000", follow_up_days = 0): PeriodEntry {
  const month = String(((number - 1) % 12) + 1).padStart(2, "0");
  const year = 2026 + Math.floor((number - 1) / 12);
  return { number, due_on: `${year}-${month}-30`, rate, payment, follow_up_days };
}

test("equal instalments collapse into one period with their count", () => {
  const entries = [1, 2, 3, 4, 5].map((n) => entry(n, "1082.00"));
  const periods = loanPeriods(entries);
  assert.equal(periods.length, 1);
  assert.equal(periods[0]!.months, 5);
  assert.equal(periods[0]!.first.number, 1);
  assert.equal(periods[0]!.last.number, 5);
  assert.equal(periods[0]!.payment, "1082.00");
  assert.equal(periods[0]!.final, false);
});

test("a special repayment starts a new period, and the rate after it another", () => {
  const entries = [entry(1, "1082.00"), entry(2, "1082.00"), entry(3, "6082.00"), entry(4, "1082.00"), entry(5, "1082.00")];
  const periods = loanPeriods(entries);
  assert.deepEqual(
    periods.map((p) => [p.first.number, p.months, p.payment]),
    [
      [1, 2, "1082.00"],
      [3, 1, "6082.00"],
      [4, 2, "1082.00"],
    ],
  );
  assert.equal(periods[1]!.final, false);
});

test("the end of the Zinsbindung starts a new period even at the same rate and payment", () => {
  const entries = [entry(1, "1082.00"), entry(2, "1082.00"), entry(3, "1082.00", "0.036000", 30), entry(4, "1082.00", "0.036000", 30)];
  const periods = loanPeriods(entries);
  assert.deepEqual(
    periods.map((p) => [p.first.number, p.months, p.afterFixed]),
    [
      [1, 2, false],
      [3, 2, true],
    ],
  );
});

test("a change of the interest rate starts a new period", () => {
  const entries = [entry(1, "1082.00", "0.036000"), entry(2, "1082.00", "0.041000", 30), entry(3, "1082.00", "0.041000", 30)];
  assert.deepEqual(
    loanPeriods(entries).map((p) => [p.rate, p.months]),
    [
      ["0.036000", 1],
      ["0.041000", 2],
    ],
  );
});

test("the last, smaller instalment is its own final period", () => {
  const entries = [entry(1, "1082.00"), entry(2, "1082.00"), entry(3, "412.17")];
  const periods = loanPeriods(entries);
  assert.equal(periods.length, 2);
  assert.equal(periods[1]!.final, true);
  assert.equal(periods[1]!.payment, "412.17");
  assert.equal(periods[0]!.final, false);
});

test("no instalments give no periods; the month reads MM.YYYY", () => {
  assert.deepEqual(loanPeriods([]), []);
  assert.equal(monthYear("2026-11-30"), "11.2026");
});
