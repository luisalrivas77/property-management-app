// Unit tests of Haushalt › Reserve's display rules (reserveView.ts): `npm run test:unit`.
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  barFill,
  divisionHolds,
  foldRows,
  isNegative,
  isPositive,
  orderPaths,
  pausedKey,
  reserveLevel,
  roundingDiffers,
  staleAccountId,
  staleTodos,
  sumsTo,
  weeksOld,
  windowSpan,
} from "./reserveView.ts";

const ID = "0f6b3a1e-1111-4222-8333-944455556666";

describe("reserveLevel", () => {
  const counted = [{ origin: "default" }];
  it("is none without a counted account", () => {
    assert.equal(reserveLevel({ accounts: [], gap: "14600.00" }, null), "none");
    assert.equal(reserveLevel({ accounts: [{ origin: "removed" }], gap: "100.00" }, null), "none");
  });
  it("is below while a gap is left", () => {
    assert.equal(reserveLevel({ accounts: counted, gap: "4800.00" }, "0.00"), "below");
  });
  it("is above when the server says so, else reached", () => {
    assert.equal(reserveLevel({ accounts: counted, gap: "0.00" }, "5400.00"), "above");
    assert.equal(reserveLevel({ accounts: counted, gap: "0.00" }, "0.00"), "reached");
    assert.equal(reserveLevel({ accounts: counted, gap: "0" }, null), "reached");
  });
});

describe("stale balances", () => {
  it("reads the account from the server's link", () => {
    assert.equal(staleAccountId(`/accounts/${ID}?tab=kontoauszuege`), ID);
    assert.equal(staleAccountId("/household"), null);
  });
  it("keeps only the stale-balance to-dos", () => {
    const todos = [
      { code: "balance_stale", href: `/accounts/${ID}?tab=kontoauszuege` },
      { code: "window_short", href: "/household" },
    ];
    assert.deepEqual(staleTodos({ todos }).map((t) => t.accountId), [ID]);
  });
  it("counts whole weeks", () => {
    assert.equal(weeksOld("2026-10-12", "2026-12-01"), 7);
    assert.equal(weeksOld("2026-11-24", "2026-12-01"), 1);
    assert.equal(weeksOld("2026-12-01", "2026-11-01"), 0);
  });
});

describe("barFill", () => {
  it("is the share of the target, capped", () => {
    assert.ok(Math.abs(barFill("9800.00", "14600.00") - 0.671) < 0.0005);
    assert.equal(barFill("20000.00", "14600.00"), 1);
    assert.equal(barFill("-50.00", "14600.00"), 0);
    assert.equal(barFill("10.00", "0.00"), 1);
    assert.equal(barFill("0.00", "0.00"), 0);
  });
});

describe("ways", () => {
  it("orders as is, the pauses, then everything", () => {
    const keys = orderPaths([{ key: "reserve_first" }, { key: "pause:b" }, { key: "as_is" }, { key: "pause:a" }]).map((p) => p.key);
    assert.deepEqual(keys, ["as_is", "pause:b", "pause:a", "reserve_first"]);
    assert.equal(pausedKey("pause:depot"), "depot");
    assert.equal(pausedKey("as_is"), null);
  });
  it("shows the division only when it gives the server's months", () => {
    // 4.800 € ÷ 480 € = 10 months; ÷ 1.480 € = 3,24 → 4; ÷ 1.960 € = 2,45 → 3.
    assert.equal(divisionHolds("4800.00", "480.00", 10), true);
    assert.equal(divisionHolds("4800.00", "1480.00", 4), true);
    assert.equal(divisionHolds("4800.00", "1960.00", 3), true);
    assert.equal(divisionHolds("4800.00", "480.00", 12), false);
    assert.equal(divisionHolds("4800.00", "0.00", 3), false);
    assert.equal(divisionHolds("4800.00", "480.00", null), false);
  });
});

describe("foldRows", () => {
  it("shows five rows or fewer whole", () => {
    assert.deepEqual(foldRows([1, 2, 3, 4, 5]), { shown: [1, 2, 3, 4, 5], folded: [] });
  });
  it("shows four of more than five, and never folds a flagged row", () => {
    assert.deepEqual(foldRows([1, 2, 3, 4, 5, 6]), { shown: [1, 2, 3, 4], folded: [5, 6] });
    assert.deepEqual(foldRows([1, 2, 3, 4, 5, 6, 7], (n) => n === 6), { shown: [1, 2, 3, 4, 6], folded: [5, 7] });
  });
});

describe("small readers", () => {
  it("spans the window", () => {
    assert.deepEqual(windowSpan("2026-06", "2026-10"), ["2026-06", "2026-10"]);
    assert.deepEqual(windowSpan(null, "2026-10"), ["2026-10"]);
    assert.deepEqual(windowSpan(null, null), []);
  });
  it("reads signs", () => {
    assert.equal(isNegative("-480.00"), true);
    assert.equal(isNegative("0.00"), false);
    assert.equal(isPositive("0.01"), true);
    assert.equal(isPositive(null), false);
  });
});

describe("sumsTo", () => {
  it("holds when the parts add up to the cent", () => {
    assert.equal(sumsTo(["9200.00", "3800.00", "2080.00", "-480.00"], "14600.00"), true);
  });
  it("fails on a cent off, a missing part or a missing total", () => {
    assert.equal(sumsTo(["9200.00", "5400.01"], "14600.00"), false);
    assert.equal(sumsTo(["9200.00", null], "14600.00"), false);
    assert.equal(sumsTo(["9200.00"], null), false);
  });
});

describe("roundingDiffers", () => {
  it("is false when months × the shown need equals the shown target", () => {
    assert.equal(roundingDiffers("2400.00", "6.0", "14400.00"), false);
  });
  it("is true when the whole euros shown do not multiply to the target (33d v5 frame 6)", () => {
    assert.equal(roundingDiffers("2433.33", "6.0", "14600.00"), true);
  });
  it("takes half months", () => {
    assert.equal(roundingDiffers("2000.00", "6.5", "13000.00"), false);
  });
});
