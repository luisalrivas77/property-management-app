// A small line chart in SVG (phase 10 §7.14): a solid line for what happened, a dashed one for
// a projection, a dot on each point or only at the ends and the labelled points (`dots`,
// larger at the ends) and a few labels under it. Used
// by 33h (the month-ends so far, the years ahead) and later by 33f and 33i. The chart only places
// the server's figures; it computes none. Values are decimal strings; the scale is display
// arithmetic on Number, which is fine for a picture and never shown as a figure.
import "./kit.css";

export interface ChartPoint {
  /** Where on the x axis, in any unit that grows with time (a month index). */
  x: number;
  /** The figure as a decimal string ("77800.00"). */
  value: string;
}

export interface ChartLabel {
  x: number;
  text: string;
}

const WIDTH = 300;
const HEIGHT = 120;
const LEFT = 10;
const RIGHT = 290;
const TOP = 10;
const BOTTOM = 100;

export function MiniChart({
  points,
  dashed,
  labels,
  label,
  dots = "all",
}: {
  points: ChartPoint[];
  /** A projection: dashed, in the up colour. */
  dashed?: boolean;
  /** A few labels (33h draws three or four): the first is anchored at the start, the last at the end. */
  labels: ChartLabel[];
  /** "all": a dot on every point; "labelled": at the two ends and the labelled points only
   * (33h's years ahead, where the line passes through every month). */
  dots?: "all" | "labelled";
  /** The chart's accessible name. */
  label: string;
}) {
  if (points.length === 0) return null;
  const xs = points.map((p) => p.x);
  const ys = points.map((p) => Number(p.value));
  const xMin = Math.min(...xs);
  const xMax = Math.max(...xs);
  const yMin = Math.min(...ys);
  const yMax = Math.max(...ys);
  const sx = (x: number) => (xMax === xMin ? (LEFT + RIGHT) / 2 : LEFT + ((x - xMin) / (xMax - xMin)) * (RIGHT - LEFT));
  const sy = (y: number) => (yMax === yMin ? (TOP + BOTTOM) / 2 : BOTTOM - ((y - yMin) / (yMax - yMin)) * (BOTTOM - TOP));
  const placed = points.map((p, i) => ({ cx: sx(p.x), cy: sy(ys[i] ?? 0) }));
  const line = placed.map((p) => `${p.cx.toFixed(1)},${p.cy.toFixed(1)}`).join(" ");
  const last = placed.length - 1;
  const labelled = new Set(labels.map((l) => l.x));
  const dotted = (i: number) => dots === "all" || i === 0 || i === last || labelled.has(points[i]?.x ?? Number.NaN);
  return (
    <svg className="k-chart" viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label={label}>
      <polyline points={line} className={dashed ? "k-proj" : "k-past"} />
      {placed.map((p, i) =>
        dotted(i) ? (
          <circle key={i} cx={p.cx.toFixed(1)} cy={p.cy.toFixed(1)} r={i === 0 || i === last ? 4 : 3} className={dashed ? "k-proj-dot" : "k-past-dot"} />
        ) : null,
      )}
      {labels.map((l, i) => {
        const anchor = i === 0 && sx(l.x) <= LEFT + 1 ? "start" : sx(l.x) >= RIGHT - 1 ? "end" : "middle";
        return (
          <text key={i} x={sx(l.x).toFixed(1)} y={HEIGHT - 2} className="k-tick" textAnchor={anchor}>
            {l.text}
          </text>
        );
      })}
    </svg>
  );
}
