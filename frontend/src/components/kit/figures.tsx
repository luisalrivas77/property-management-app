// The budget card's and its panels' parts of 33a v12 (phase 10 §7.14, rule 9): a big figure, a
// grey line, a rule with a small label, three figures side by side, the budget bars, a category
// row, the fold „Alle N Kategorien ▾ / Weniger ▴“, a sub-category that opens its payments in
// place, a payment, a comparison of three columns, the months' bars with the plan's line, a
// dashed setup box and a badge. Generic: a screen passes its own words and the server's figures,
// already formatted; nothing here adds or subtracts money (D269). A bar's width is a display
// ratio the screen hands over.
"use client";

import Link from "next/link";
import { type ReactNode, useState } from "react";

import type { CardLink } from "./cards";
import { cx, type Tone, toneClass } from "./tone";

import "./kit.css";

function Linked({ link, className, children }: { link?: CardLink; className: string; children: ReactNode }) {
  if (!link) return <div className={className}>{children}</div>;
  const { href, ...rest } = link;
  if (href.startsWith("#")) {
    return (
      <a href={href} {...rest} className={className}>
        {children}
      </a>
    );
  }
  return (
    <Link href={href} {...rest} className={className}>
      {children}
    </Link>
  );
}

/** A big figure inside a card (33a `.big3`, „noch 357 €“): amber with `over`, green with `pos`,
 * or in a tone's colour (33a frame 8's car month, „−13.080 €“ in the one-offs' colour). */
export function BigFigure({ over, pos, tone, children }: { over?: boolean; pos?: boolean; tone?: Tone; children: ReactNode }) {
  return <p className={cx("k-big3", over && "k-over", pos && "k-pos", tone && "k-toned", toneClass(tone))}>{children}</p>;
}

/** One line of grey-dark text in a card (33a `.oneline`). */
export function OneLine({ children }: { children: ReactNode }) {
  return <p className="k-oneline">{children}</p>;
}

/** A rule inside a card with an optional small upper-case label under it (`.sep`, `.slab`). */
export function SectionLabel({ children }: { children?: ReactNode }) {
  return (
    <>
      <hr className="k-sep" />
      {children ? <p className="k-slab">{children}</p> : null}
    </>
  );
}

export interface ThreeFigure {
  label: ReactNode;
  value: ReactNode;
}

/** Three figures side by side (33a `.three`): the labels on top, the figures on one bottom line,
 * each column `minmax(0, 1fr)` so the row fits a 320 px phone. */
export function ThreeFigures({ figures, label }: { figures: [ThreeFigure, ThreeFigure, ThreeFigure]; label?: string }) {
  return (
    <div className="k-three" role="list" aria-label={label}>
      {figures.map((f, i) => (
        <div key={i} role="listitem">
          <span className="k-tk">{f.label}</span>
          <span className="k-tv">{f.value}</span>
        </div>
      ))}
    </div>
  );
}

/** Bars one under the other (33a `.prows`). */
export function BudgetBars({ label, children }: { label?: string; children: ReactNode }) {
  return (
    <div className="k-prows" role={label ? "list" : undefined} aria-label={label}>
      {children}
    </div>
  );
}

/**
 * A budget bar (33a `.prow`): the class's name, the bar in its tone filled to `fill` (0–1, a
 * display ratio), its figure („noch 220 €“, or amber „45 € drüber“ with `over`) and „›“ when it
 * opens a panel.
 */
export function BudgetBar({
  label,
  tone,
  fill,
  figure,
  over,
  link,
  stacked,
}: {
  label: ReactNode;
  tone?: Tone;
  fill: number;
  figure: ReactNode;
  over?: boolean;
  link?: CardLink;
  /** The name and the figure on one line, the bar under them full width (33a v16 frame 1). */
  stacked?: boolean;
}) {
  const width = `${Math.round(Math.max(0, Math.min(1, fill)) * 100)}%`;
  return (
    <Linked link={link} className={cx("k-prow", stacked && "k-stack", over && "k-over", toneClass(tone))}>
      <span>{label}</span>
      <span className="k-pbar" aria-hidden="true">
        <i style={{ width }} />
      </span>
      <span className="k-pv">
        {figure}
        {link ? (
          <span className="k-ar" aria-hidden="true">
            ›
          </span>
        ) : null}
      </span>
    </Linked>
  );
}

/** A bar alone (33a frame 13's „Ausgegeben im Nov.“ card): its tone, filled to `fill`. */
export function Bar({ tone, fill, over }: { tone?: Tone; fill: number; over?: boolean }) {
  const width = `${Math.round(Math.max(0, Math.min(1, fill)) * 100)}%`;
  return (
    <span className={cx("k-pbar", toneClass(over ? "warn" : tone))} aria-hidden="true">
      <i style={{ width }} />
    </span>
  );
}

/** A closed-month Needs/Wants comparison box: label left, actual spent + budget + signed delta
 * right (wrapping cleanly on narrow phones), and a full-width bar underneath. */
export function ClosedComparisonBar({
  label,
  tone,
  spent,
  budgetLabel,
  delta,
  status,
  fill,
  link,
}: {
  label: ReactNode;
  tone?: Tone;
  spent: ReactNode;
  budgetLabel: ReactNode;
  delta: ReactNode;
  status: "over" | "under" | "flat";
  fill: number;
  link?: CardLink;
}) {
  const width = `${Math.round(Math.max(0, Math.min(1, fill)) * 100)}%`;
  return (
    <Linked
      link={link}
      className={cx("k-cprow", status === "over" && "k-over", status === "under" && "k-under", toneClass(tone))}
    >
      <span className="k-cprow-top">
        <span className="k-cprow-label">{label}</span>
        <span className="k-cprow-figs">
          <span className="k-cprow-spent">{spent}</span>
          <span className="k-cprow-of">{budgetLabel}</span>
          <span className="k-cprow-delta">{delta}</span>
        </span>
      </span>
      <span className="k-cprow-track" aria-hidden="true">
        <i style={{ width }} />
      </span>
    </Linked>
  );
}

/** A closed-month category comparison row: tinted letter icon, name + budget sub-line + thin bar
 * in the middle, and a two-line right-aligned stack with bold actual spent and signed delta. */
export function ClosedCategoryRow({
  icon,
  tone,
  label,
  sub,
  fill,
  spent,
  delta,
  status,
  link,
}: {
  icon?: ReactNode;
  tone?: Tone;
  label: ReactNode;
  sub?: ReactNode;
  fill: number;
  spent: ReactNode;
  delta: ReactNode;
  status: "over" | "under" | "flat";
  link?: CardLink;
}) {
  const width = `${Math.round(Math.max(0, Math.min(1, fill)) * 100)}%`;
  return (
    <Linked
      link={link}
      className={cx("k-ccat", status === "over" && "k-over", status === "under" && "k-under", toneClass(tone))}
    >
      <span className="k-ic" aria-hidden="true">
        {icon}
      </span>
      <span className="k-ccat-mid">
        <span className="k-ccat-name">{label}</span>
        {sub ? <span className="k-ccat-sub">{sub}</span> : null}
        <span className="k-ccat-track" aria-hidden="true">
          <i style={{ width }} />
        </span>
      </span>
      <span className="k-ccat-right">
        <span className="k-ccat-spent">{spent}</span>
        <span className="k-ccat-delta">{delta}</span>
      </span>
    </Linked>
  );
}

/**
 * A category row (33a `.crow2`): its coloured icon, the name with an optional grey line, a chip,
 * the figure and „›“ when it opens something.
 */
export function CategoryRow({
  icon,
  tone,
  label,
  sub,
  chip,
  figure,
  link,
  bare,
}: {
  icon?: ReactNode;
  tone?: Tone;
  label: ReactNode;
  sub?: ReactNode;
  chip?: ReactNode;
  figure: ReactNode;
  link?: CardLink;
  /** No icon box (33a v16 frames 43, 45: a figure row of a comparison). */
  bare?: boolean;
}) {
  return (
    <Linked link={link} className={cx("k-crow", bare && "k-bare", toneClass(tone))}>
      {bare ? null : (
        <span className="k-ic" aria-hidden="true">
          {icon}
        </span>
      )}
      <span className="k-n">
        {label}
        {sub ? <span className="k-m">{sub}</span> : null}
      </span>
      {chip ?? <span />}
      <b>{figure}</b>
      {link ? (
        <span className="k-c" aria-hidden="true">
          ›
        </span>
      ) : (
        <span />
      )}
    </Linked>
  );
}

/**
 * A category against its budget (33a v16 frame 1): its coloured icon, its name, its figure („noch
 * 40 €“, or amber „30 € drüber“ with `over`) and „›“ on one line, the bar in its tone filled to
 * `fill` (0–1, a display ratio) under them.
 */
export function CategoryBar({
  icon,
  tone,
  label,
  fill,
  figure,
  over,
  link,
}: {
  icon?: ReactNode;
  tone?: Tone;
  label: ReactNode;
  fill: number;
  figure: ReactNode;
  over?: boolean;
  link?: CardLink;
}) {
  const width = `${Math.round(Math.max(0, Math.min(1, fill)) * 100)}%`;
  return (
    <Linked link={link} className={cx("k-cbar", over && "k-over", toneClass(tone))}>
      <span className="k-ic" aria-hidden="true">
        {icon}
      </span>
      <span className="k-n">{label}</span>
      <span className="k-pv">
        {figure}
        {link ? (
          <span className="k-ar" aria-hidden="true">
            ›
          </span>
        ) : null}
      </span>
      <span className="k-pbar" aria-hidden="true">
        <i style={{ width }} />
      </span>
    </Linked>
  );
}

/**
 * The fold (33a `details.more`): `children` are the rows shown first, `more` the rest, opened
 * under them by „Alle N Kategorien ▾“ and closed by „Weniger ▴“ (the screen passes both words).
 */
export function Fold({
  children,
  more,
  openLabel,
  closeLabel,
}: {
  children: ReactNode;
  more?: ReactNode;
  openLabel: ReactNode;
  closeLabel: ReactNode;
}) {
  return (
    <div className="k-fold-wrap">
      {children}
      {more ? (
        <details className="k-fold">
          <summary className="k-fold-toggle">
            <span className="k-fold-o">{openLabel}</span>
            <span className="k-fold-c">{closeLabel}</span>
          </summary>
          {more}
        </details>
      ) : null}
    </div>
  );
}

/**
 * A sub-category that opens its payments in place (33a `.sub`): ▸/▾, its name, the sum, then a
 * grey note (its mean, or a count); `children` are its payment rows, shown while it is open.
 */
export function SubCategory({
  label,
  count,
  figure,
  defaultOpen,
  children,
}: {
  label: ReactNode;
  count?: ReactNode;
  figure: ReactNode;
  defaultOpen?: boolean;
  children?: ReactNode;
}) {
  const [open, setOpen] = useState(Boolean(defaultOpen));
  return (
    <div className={cx("k-subc", open && "k-on")}>
      <button type="button" className="k-subh" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <span className="k-ar" aria-hidden="true">
          {open ? "▾" : "›"}
        </span>
        <span className="k-n">{label}</span>
        <b>{figure}</b>
        <span className="k-cn">{count}</span>
      </button>
      {open ? <div className="k-subl">{children}</div> : null}
    </div>
  );
}

/** A payment (33a `.pay`): the day, the payee with a coloured line under it, the amount. With a
 * `link` the whole row opens it, with „›“ at its end (Luis's phone test of 1 Dec 2026: a payment
 * opens its line in Zu prüfen). */
export function PaymentRow({
  day,
  label,
  sub,
  tone,
  figure,
  link,
}: {
  day: ReactNode;
  label: ReactNode;
  sub?: ReactNode;
  tone?: Tone;
  figure: ReactNode;
  link?: CardLink;
}) {
  return (
    <Linked link={link} className={cx("k-pay", link && "k-pay-link", toneClass(tone))}>
      <span className="k-d">{day}</span>
      <span>
        {label}
        {sub ? <span className="k-t">{sub}</span> : null}
      </span>
      <b>{figure}</b>
      {link ? (
        <span className="k-ar" aria-hidden="true">
          ›
        </span>
      ) : null}
    </Linked>
  );
}

export interface CompareRow {
  label: ReactNode;
  value: ReactNode;
  mean: ReactNode;
  /** The value in its tone (a group over its mean in amber). */
  tone?: Tone;
  /** The third figure in its tone, bold (frame 21: „Mit Einmaligem“ in the one-offs' colour). */
  meanTone?: Tone;
}

/** Three columns: a name, this month, the mean (33a `.cmp3`), with an upper-case header line.
 * `muted` says which figure column is grey: the third (the mean, by default) or the second (frame
 * 23: the stored figure beside today's). */
export function CompareTable({
  head,
  rows,
  muted = "mean",
}: {
  head: [ReactNode, ReactNode, ReactNode];
  rows: CompareRow[];
  muted?: "value" | "mean";
}) {
  return (
    <div className="k-cmp3" role="table">
      <span className="k-h" role="columnheader">
        {head[0]}
      </span>
      <span className="k-h k-r" role="columnheader">
        {head[1]}
      </span>
      <span className="k-h k-r" role="columnheader">
        {head[2]}
      </span>
      {rows.map((r, i) => (
        <CompareCells key={i} row={r} muted={muted} />
      ))}
    </div>
  );
}

function CompareCells({ row, muted }: { row: CompareRow; muted: "value" | "mean" }) {
  return (
    <>
      <span role="cell">{row.label}</span>
      <span role="cell" className={cx("k-r", muted === "value" && "k-m", row.tone && "k-hi", toneClass(row.tone))}>
        {row.value}
      </span>
      <span role="cell" className={cx("k-r", muted === "mean" && !row.meanTone && "k-m", row.meanTone && "k-hi", toneClass(row.meanTone))}>
        {row.mean}
      </span>
    </>
  );
}

export interface PlanBar {
  /** The month's short name under the bar. */
  label: string;
  /** The bar's height, 0–1 (a display ratio the screen computed from the server's figures). */
  height: number;
  /** A month below the plan (amber). */
  low?: boolean;
  /** The running month, an estimate (dashed). */
  estimate?: boolean;
  /** The month the panel is about (its label dark). */
  current?: boolean;
}

/** The months' bars with the plan's dashed line (33a `.bp`): `planAt` is the line's height, 0–1. */
export function PlanBars({ bars, planAt, planLabel, label }: { bars: PlanBar[]; planAt?: number; planLabel?: ReactNode; label?: string }) {
  return (
    <div className="k-bp" role="img" aria-label={label}>
      <div className="k-bb">
        {bars.map((b, i) => (
          <i
            key={i}
            className={cx(b.low && "k-lo", b.estimate && "k-est")}
            style={{ height: `${Math.round(Math.max(0.04, Math.min(1, b.height)) * 100)}%` }}
          />
        ))}
      </div>
      {planAt != null ? (
        <span className="k-pl" style={{ bottom: `calc(${Math.round(Math.max(0, Math.min(1, planAt)) * 78)}px + 17px)` }}>
          {planLabel ? <span>{planLabel}</span> : null}
        </span>
      ) : null}
      <div className="k-bl" aria-hidden="true">
        {bars.map((b, i) => (
          <span key={i} className={cx(b.current && "k-on")}>
            {b.label}
          </span>
        ))}
      </div>
    </div>
  );
}

/** A dashed box asking for a first setting (33a `.setup`): its words and its button. */
export function SetupBox({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <div className="k-setup">
      <span>{children}</span>
      {action}
    </div>
  );
}

/** A small amber badge (33a `.badge`, „Später gebucht“). */
export function Badge({ children }: { children: ReactNode }) {
  return <span className="k-badge">{children}</span>;
}

/** A card's foot of a grey line on the left and a link on the right (33a `.foot2`). */
export function CardFoot({ children, action }: { children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="k-foot2">
      <span>{children}</span>
      {action}
    </div>
  );
}
