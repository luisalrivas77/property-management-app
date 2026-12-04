"use client";

// The chart of „Für euer Ziel“ on Anlagen (phase 10 §7.11 (i), D311; mockup 19j): the
// investments' growth against the growth needed, from GET /household-goal/tracking's `points`.
// Every figure is the server's; the browser formats, sums nothing and decides nothing. The
// path's cards and panels of „Euer Plan“ lived here too until its page was folded into
// Haushalt › Ziel (4 Dec 2026).
import type { components } from "@/api/types";
import { useT } from "@/i18n";
import { goalPathText } from "@/i18n/goalPath";

import { type PlanFormat, usePlanFormat } from "./planFormat";

import "./goalPath.css";

export type GoalTracking = components["schemas"]["GoalTracking"];
type GoalPathPoint = components["schemas"]["GoalPathPoint"];

function signedPercent(p: PlanFormat, value: string | null | undefined): string {
  if (value == null || value === "") return "–";
  return value.startsWith("-") ? p.percentValue(value) : `+${p.percentValue(value)}`;
}

// --- Anlagen's chart -------------------------------------------------------------------------

const CHART = { width: 340, height: 120, left: 34, right: 330, top: 10, bottom: 96 };

/** A display position only (Number for drawing, never for a figure shown). */
function num(value: string | null | undefined): number | null {
  if (value == null || value === "") return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

/** The investments' growth against the growth needed, per closed month-end since the day
 * adopted (19j frame 8): a line each, a dot where the investments are behind, the axis from the
 * lowest value (0 at least) to the highest. `compact` draws the lines only, for the card. */
export function PathGrowthChart({ points, rate, compact = false }: { points: GoalPathPoint[]; rate: string | null; compact?: boolean }) {
  const t = useT(goalPathText);
  const p = usePlanFormat();
  if (points.length === 0) return <p className="goal-one">{t.noPointsYet}</p>;
  const values = points.flatMap((point) => [num(point.actual), num(point.needed)]).filter((v): v is number => v != null);
  const low = Math.min(0, ...values);
  const high = Math.max(0, ...values);
  const span = high - low || 1;
  const x = (i: number) => (points.length === 1 ? (CHART.left + CHART.right) / 2 : CHART.left + ((CHART.right - CHART.left) * i) / (points.length - 1));
  const y = (v: number) => CHART.bottom - ((v - low) / span) * (CHART.bottom - CHART.top);
  const line = (key: "actual" | "needed") =>
    points
      .map((point, i) => {
        const v = num(point[key]);
        return v == null ? null : `${x(i).toFixed(1)},${y(v).toFixed(1)}`;
      })
      .filter((s): s is string => s != null);
  const actual = line("actual");
  const needed = line("needed");
  const first = points[0]!;
  const last = points[points.length - 1]!;
  return (
    <figure className={compact ? "goal-path-chart goal-path-chart-compact" : "goal-path-chart"} data-testid="path-chart">
      <svg viewBox={`0 0 ${CHART.width} ${CHART.height}`} role="img" aria-label={t.chartLabel}>
        <line x1={CHART.left} x2={CHART.right} y1={y(0)} y2={y(0)} stroke="var(--border)" strokeWidth={1} />
        {!compact ? (
          <>
            <text x={CHART.left - 4} y={y(high) + 4} textAnchor="end" fontSize="10" fill="var(--muted)">
              {signedPercent(p, String(high))}
            </text>
            <text x={CHART.left - 4} y={y(low) + 4} textAnchor="end" fontSize="10" fill="var(--muted)">
              {signedPercent(p, String(low))}
            </text>
            <text x={x(0)} y={CHART.height - 6} textAnchor={points.length === 1 ? "middle" : "start"} fontSize="10" fill="var(--muted)">
              {p.month(first.month_end)}
            </text>
            {points.length > 1 ? (
              <text x={x(points.length - 1)} y={CHART.height - 6} textAnchor="end" fontSize="10" fill="var(--muted)">
                {p.month(last.month_end)}
              </text>
            ) : null}
          </>
        ) : null}
        {needed.length > 1 ? <polyline points={needed.join(" ")} fill="none" stroke="var(--muted)" strokeWidth={2} strokeDasharray="5 4" /> : null}
        {actual.length > 1 ? <polyline points={actual.join(" ")} fill="none" stroke="var(--accent)" strokeWidth={2.5} /> : null}
        {points.map((point, i) => {
          const v = num(point.actual);
          if (v == null) return null;
          return <circle key={point.month_end} cx={x(i)} cy={y(v)} r={point.behind ? 4 : 2.5} fill={point.behind ? "var(--warn)" : "var(--accent)"} />;
        })}
      </svg>
      {!compact ? (
        <figcaption className="goal-path-legend">
          <span className="goal-path-key goal-path-key-actual">{t.legendActual}</span>
          <span className="goal-path-key goal-path-key-needed">{rate ? t.legendNeeded(p.ratio(rate)) : t.legendNeededPlain}</span>
          {points.some((point) => point.behind) ? <span className="goal-path-key goal-path-key-behind">{t.legendBehind}</span> : null}
        </figcaption>
      ) : null}
    </figure>
  );
}

/** The chart's last point in words: „Bis Juli +6,9 % (nötig +6,2 %)“, by its month-end. */
export function PathChartLast({ points }: { points: GoalPathPoint[] }) {
  const t = useT(goalPathText);
  const p = usePlanFormat();
  const last = points[points.length - 1];
  if (!last) return null;
  return <p className="goal-one">{t.lastLine(p.month(last.month_end), signedPercent(p, last.actual), signedPercent(p, last.needed))}</p>;
}

