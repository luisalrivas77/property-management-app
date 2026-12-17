// Unit tests for goalProgressView.ts (`npm run test:unit`).
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { markerPercent, progressTone, resolveLiveProgress } from "./goalProgressView.ts";

describe("resolveLiveProgress", () => {
  const serverLp = {
    as_of: "2027-01-31",
    milestone_month: "2027-01",
    actual_net_worth: "160150.00",
    target_net_worth: "157310.00",
    gap: "2840.00",
    percent: "32.0",
    is_first_month: false,
    closed_months: 1,
    tracked_from: null,
  };

  it("returns null unless adopted, followed, unmoved, and net_worth", () => {
    assert.equal(
      resolveLiveProgress({
        goalKind: "reserve_months",
        adopted: { moved: false },
        followed: true,
        detailsLiveProgress: serverLp,
        trackingRows: [],
        pathGaps: [],
      }),
      null,
    );
    assert.equal(
      resolveLiveProgress({
        goalKind: "net_worth",
        adopted: { moved: true },
        followed: true,
        detailsLiveProgress: serverLp,
        trackingRows: [],
        pathGaps: [],
      }),
      null,
    );
    assert.equal(
      resolveLiveProgress({
        goalKind: "net_worth",
        adopted: { moved: false },
        followed: false,
        detailsLiveProgress: serverLp,
        trackingRows: [],
        pathGaps: [],
      }),
      null,
    );
    assert.equal(
      resolveLiveProgress({
        goalKind: "net_worth",
        adopted: null,
        followed: false,
        detailsLiveProgress: serverLp,
        trackingRows: [],
        pathGaps: [],
      }),
      null,
    );
  });

  it("prefers server details.live_progress when present", () => {
    assert.equal(
      resolveLiveProgress({
        goalKind: "net_worth",
        adopted: { moved: false },
        followed: true,
        detailsLiveProgress: serverLp,
        trackingRows: [],
        pathGaps: [],
      }),
      serverLp,
    );
  });

  it("falls back from tracking row + net_worth_gap without client subtraction", () => {
    const got = resolveLiveProgress({
      goalKind: "net_worth",
      adopted: { moved: false },
      followed: true,
      detailsLiveProgress: null,
      trackingRows: [{ month_end: "2027-02-28", net_worth: "314000.00", path_net_worth: "315000.00", net_worth_gap: "1000.00" }],
      pathGaps: [],
    });
    assert.deepEqual(got, {
      as_of: "2027-02-28",
      milestone_month: "2027-02",
      actual_net_worth: "314000.00",
      target_net_worth: "315000.00",
      gap: "-1000.00",
      percent: null,
      is_first_month: false,
      closed_months: 1,
      tracked_from: null,
    });
  });

  it("falls back to path_gaps when ahead without details.live_progress, else null", () => {
    const ahead = resolveLiveProgress({
      goalKind: "net_worth",
      adopted: { moved: false },
      followed: true,
      detailsLiveProgress: null,
      trackingRows: [{ month_end: "2027-02-28", net_worth: "318000.00", path_net_worth: "315000.00", net_worth_gap: null }],
      pathGaps: [{ month_end: "2027-02-28", gap: "3000.00" }],
    });
    assert.equal(ahead?.gap, "3000.00");

    const unknownPositive = resolveLiveProgress({
      goalKind: "net_worth",
      adopted: { moved: false },
      followed: true,
      detailsLiveProgress: null,
      trackingRows: [{ month_end: "2027-02-28", net_worth: "318000.00", path_net_worth: "315000.00", net_worth_gap: null }],
      pathGaps: [],
    });
    assert.equal(unknownPositive, null);
  });
});

describe("progressTone", () => {
  it("picks go/up in month 1 and warn/up when closed", () => {
    assert.equal(progressTone({ gap: "-8932.00", is_first_month: true }), "go");
    assert.equal(progressTone({ gap: "0.00", is_first_month: true }), "up");
    assert.equal(progressTone({ gap: "500.00", is_first_month: true }), "up");
    assert.equal(progressTone({ gap: "-4620.00", is_first_month: false }), "warn");
    assert.equal(progressTone({ gap: "0.00", is_first_month: false }), "up");
    assert.equal(progressTone({ gap: "2840.00", is_first_month: false }), "up");
  });
});

describe("markerPercent", () => {
  it("computes clamped bar percentage with 0.1 resolution", () => {
    assert.equal(markerPercent("153421.00", "500000.00"), 30.6);
    assert.equal(markerPercent("600000.00", "500000.00"), 100);
    assert.equal(markerPercent("-1000.00", "500000.00"), 0);
  });
});
