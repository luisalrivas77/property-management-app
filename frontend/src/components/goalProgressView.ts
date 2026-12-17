// Pure display helpers for Haushalt › Ziel's confirmed live-progress main card (D269).
// Every euro figure (`actual_net_worth`, `target_net_worth`, `gap`) and percentage comes from
// the backend; these helpers only resolve which card/tone to show and compute display bar ratios.
import type { Tone } from "./kit/tone.ts";
import { barFill, isNegative, isPositive } from "./reserveView.ts";

export interface GoalLiveProgressLike {
  as_of: string;
  milestone_month: string;
  actual_net_worth: string;
  target_net_worth: string;
  gap: string;
  percent?: string | null;
  is_first_month: boolean;
  closed_months: number;
  tracked_from?: string | null;
}

export interface TrackingRowLike {
  month_end: string;
  net_worth: string;
  path_net_worth?: string | null;
  net_worth_gap?: string | null;
}

export interface PathGapLike {
  month_end: string;
  gap: string;
}

export interface LiveProgressInput {
  goalKind: string | null | undefined;
  adopted: { moved: boolean } | null | undefined;
  followed: boolean;
  detailsLiveProgress: GoalLiveProgressLike | null | undefined;
  trackingRows: readonly TrackingRowLike[] | null | undefined;
  pathGaps: readonly PathGapLike[] | null | undefined;
}

/** Resolve live progress when a net-worth goal's adopted path is followed and unmoved, falling
 * back cleanly from the last closed tracking row + `path_gaps` when `details` is absent in a
 * mocked view without doing any client-side money subtraction. */
export function resolveLiveProgress(input: LiveProgressInput): GoalLiveProgressLike | null {
  const confirmed = input.adopted != null && input.followed && !input.adopted.moved && input.goalKind === "net_worth";
  if (!confirmed) return null;
  if (input.detailsLiveProgress != null) return input.detailsLiveProgress;
  const rows = input.trackingRows ?? [];
  const last = rows.length > 0 ? rows[rows.length - 1] : undefined;
  if (!last || last.path_net_worth == null) return null;
  const signed = (input.pathGaps ?? []).find((g) => g.month_end === last.month_end)?.gap ?? null;
  const behindGap = isPositive(last.net_worth_gap) ? `-${last.net_worth_gap}` : null;
  const exact = last.net_worth === last.path_net_worth ? "0.00" : null;
  const gap = signed ?? behindGap ?? exact;
  if (gap == null) return null;
  const closedMonths = rows.filter((r) => r.path_net_worth != null).length;
  return {
    as_of: last.month_end,
    milestone_month: last.month_end.slice(0, 7),
    actual_net_worth: last.net_worth,
    target_net_worth: last.path_net_worth,
    gap,
    percent: null,
    is_first_month: false,
    closed_months: closedMonths,
    tracked_from: null,
  };
}

/** Card & chip tone: month 1 is green (`up`) when >= 0 else blue (`go`); closed months are
 * green (`up`) when >= 0 else amber (`warn`). */
export function progressTone(lp: Pick<GoalLiveProgressLike, "gap" | "is_first_month">): Tone {
  const behind = isNegative(lp.gap);
  if (lp.is_first_month) return behind ? "go" : "up";
  return behind ? "warn" : "up";
}

/** Horizontal position (0–100) of the plan milestone tick along the goal progress bar. */
export function markerPercent(targetNetWorth: string, goalTarget: string): number {
  return Math.round(barFill(targetNetWorth, goalTarget) * 1000) / 10;
}
