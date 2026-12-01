import { describe, expect, it } from "vitest";

import {
  barFill,
  divisionHolds,
  foldRows,
  isNegative,
  isPositive,
  orderPaths,
  pausedKey,
  reserveLevel,
  staleAccountId,
  staleTodos,
  weeksOld,
  windowSpan,
} from "./reserveView";

const ID = "0f6b3a1e-1111-4222-8333-944455556666";

describe("reserveLevel", () => {
  const counted = [{ origin: "default" }];
  it("is none without a counted account", () => {
    expect(reserveLevel({ accounts: [], gap: "14600.00" }, null)).toBe("none");
    expect(reserveLevel({ accounts: [{ origin: "removed" }], gap: "100.00" }, null)).toBe("none");
  });
  it("is below while a gap is left", () => {
    expect(reserveLevel({ accounts: counted, gap: "4800.00" }, "0.00")).toBe("below");
  });
  it("is above when the server says so, else reached", () => {
    expect(reserveLevel({ accounts: counted, gap: "0.00" }, "5400.00")).toBe("above");
    expect(reserveLevel({ accounts: counted, gap: "0.00" }, "0.00")).toBe("reached");
    expect(reserveLevel({ accounts: counted, gap: "0" }, null)).toBe("reached");
  });
});

describe("stale balances", () => {
  it("reads the account from the server's link", () => {
    expect(staleAccountId(`/accounts/${ID}?tab=kontoauszuege`)).toBe(ID);
    expect(staleAccountId("/household")).toBeNull();
  });
  it("keeps only the stale-balance to-dos", () => {
    const todos = [
      { code: "balance_stale", href: `/accounts/${ID}?tab=kontoauszuege` },
      { code: "window_short", href: "/household" },
    ];
    expect(staleTodos({ todos }).map((t) => t.accountId)).toEqual([ID]);
  });
  it("counts whole weeks", () => {
    expect(weeksOld("2026-10-12", "2026-12-01")).toBe(7);
    expect(weeksOld("2026-11-24", "2026-12-01")).toBe(1);
    expect(weeksOld("2026-12-01", "2026-11-01")).toBe(0);
  });
});

describe("barFill", () => {
  it("is the share of the target, capped", () => {
    expect(barFill("9800.00", "14600.00")).toBeCloseTo(0.671, 3);
    expect(barFill("20000.00", "14600.00")).toBe(1);
    expect(barFill("-50.00", "14600.00")).toBe(0);
    expect(barFill("10.00", "0.00")).toBe(1);
    expect(barFill("0.00", "0.00")).toBe(0);
  });
});

describe("ways", () => {
  it("orders as is, the pauses, then everything", () => {
    const keys = orderPaths([{ key: "reserve_first" }, { key: "pause:b" }, { key: "as_is" }, { key: "pause:a" }]).map((p) => p.key);
    expect(keys).toEqual(["as_is", "pause:b", "pause:a", "reserve_first"]);
    expect(pausedKey("pause:depot")).toBe("depot");
    expect(pausedKey("as_is")).toBeNull();
  });
  it("shows the division only when it gives the server's months", () => {
    // 4.800 € ÷ 480 € = 10 months; ÷ 1.480 € = 3,24 → 4; ÷ 1.960 € = 2,45 → 3.
    expect(divisionHolds("4800.00", "480.00", 10)).toBe(true);
    expect(divisionHolds("4800.00", "1480.00", 4)).toBe(true);
    expect(divisionHolds("4800.00", "1960.00", 3)).toBe(true);
    expect(divisionHolds("4800.00", "480.00", 12)).toBe(false);
    expect(divisionHolds("4800.00", "0.00", 3)).toBe(false);
    expect(divisionHolds("4800.00", "480.00", null)).toBe(false);
  });
});

describe("foldRows", () => {
  it("shows five rows or fewer whole", () => {
    expect(foldRows([1, 2, 3, 4, 5])).toEqual({ shown: [1, 2, 3, 4, 5], folded: [] });
  });
  it("shows four of more than five, and never folds a flagged row", () => {
    expect(foldRows([1, 2, 3, 4, 5, 6])).toEqual({ shown: [1, 2, 3, 4], folded: [5, 6] });
    expect(foldRows([1, 2, 3, 4, 5, 6, 7], (n) => n === 6)).toEqual({ shown: [1, 2, 3, 4, 6], folded: [5, 7] });
  });
});

describe("small readers", () => {
  it("spans the window", () => {
    expect(windowSpan("2026-06", "2026-10")).toEqual(["2026-06", "2026-10"]);
    expect(windowSpan(null, "2026-10")).toEqual(["2026-10"]);
    expect(windowSpan(null, null)).toEqual([]);
  });
  it("reads signs", () => {
    expect(isNegative("-480.00")).toBe(true);
    expect(isNegative("0.00")).toBe(false);
    expect(isPositive("0.01")).toBe(true);
    expect(isPositive(null)).toBe(false);
  });
});
