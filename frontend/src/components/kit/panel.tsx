// The side panel's parts (phase 10 §7.14): PanelHead (eyebrow and the main number under the
// DetailPanel's own title and back), PanelBody, PanelStep („1 · …“, one heading size for every
// step), Calc (an operator column − + ÷ =, a ruled result row, a carried row „↳“), the footnote
// mark Fn and the legend Footnotes, PanelNote, and YearTable. Used by 33h (the net worth panel and
// a month's panel), 33k (the health panel, Zu prüfen, Jetzt dran) and every later panel (33a–33j).
// DetailPanel (components/DetailPanel.tsx) stays the one panel system: it renders the title, the
// back and close buttons; these parts fill its body.
import type { ReactNode } from "react";

import { useT } from "@/i18n";
import { kitText } from "@/i18n/kit";

import { cx } from "./tone";

import "./kit.css";

/** The eyebrow above the title and the main number under it (33h: „Übersicht“, then
 * „Nettovermögen“ from DetailPanel, then „77.800 €“ in green). `plain` shows the number in the
 * text colour. DetailPanel renders the title above the body, so the eyebrow comes right under
 * the title here (a deviation from 33h, which draws it above). */
export function PanelHead({ eyebrow, number, plain }: { eyebrow?: ReactNode; number?: ReactNode; plain?: boolean }) {
  return (
    <>
      {eyebrow ? <p className="k-eyebrow">{eyebrow}</p> : null}
      {number != null ? <p className={cx("k-panel-main", plain && "k-plain")}>{number}</p> : null}
    </>
  );
}

/** The panel's content under the head: a rule, then the steps. */
export function PanelBody({ children }: { children: ReactNode }) {
  return <div className="k-panel-body">{children}</div>;
}

/** One step: its heading („1 · Was ihr habt“) and what belongs to it. */
export function PanelStep({ title, children }: { title: ReactNode; children?: ReactNode }) {
  return (
    <section className="k-step-block">
      <h3 className="k-step">{title}</h3>
      {children}
    </section>
  );
}

/** The operator a calculation row starts with; none for the first row. `carry` („↳“) marks a
 * figure carried from the step before. */
export type CalcOp = "" | "+" | "−" | "×" | "÷" | "=" | "carry";

export interface CalcLine {
  op: CalcOp;
  label: ReactNode;
  /** The figure, already formatted: the server's figure (D269), never a sum made here. */
  value: ReactNode;
  /** The ruled result row. Defaults to true for op "=". */
  result?: boolean;
  key?: string;
}

/** The operators as drawn strokes in `--kit-op`, one weight and size for all five (Luis's test of
 * 30 Nov 2026: the font's „+“ and „÷“ read smaller than its „−“ and „=“). */
const OP_PATHS: Record<Exclude<CalcOp, "" | "carry">, ReactNode> = {
  "+": <path d="M3 8h10M8 3v10" />,
  "−": <path d="M3 8h10" />,
  "×": <path d="M4.5 4.5l7 7M11.5 4.5l-7 7" />,
  "÷": (
    <>
      <path d="M3 8h10" />
      <circle cx="8" cy="3.8" r="1.1" className="k-op-dot" />
      <circle cx="8" cy="12.2" r="1.1" className="k-op-dot" />
    </>
  ),
  "=": <path d="M3 5.5h10M3 10.5h10" />,
};

function OpMark({ op }: { op: CalcOp }) {
  if (op === "carry") return <>↳</>;
  if (op === "") return null;
  return (
    <svg className="k-op-svg" viewBox="0 0 16 16" width="14" height="14" focusable="false">
      {OP_PATHS[op]}
    </svg>
  );
}

export function Calc({ lines, label }: { lines: CalcLine[]; label?: string }) {
  const t = useT(kitText);
  const spoken: Record<CalcOp, string> = { "": "", "+": t.opPlus, "−": t.opMinus, "×": t.opTimes, "÷": t.opDivided, "=": t.opEquals, carry: "" };
  return (
    <div className="k-calc" role="table" aria-label={label}>
      {lines.map((line, index) => {
        const result = line.result ?? line.op === "=";
        return (
          <div key={line.key ?? index} className={cx("k-calc-row", result && "k-res")} role="row">
            <span className={cx("k-op", line.op === "carry" && "k-carry")} aria-hidden="true">
              <OpMark op={line.op} />
            </span>
            <span className="k-cl" role="rowheader">
              {spoken[line.op] ? <span className="visually-hidden">{spoken[line.op]} </span> : null}
              {line.label}
            </span>
            <b className="k-cv" role="cell">
              {line.value}
            </b>
          </div>
        );
      })}
    </div>
  );
}

/** The footnote mark after a label („Eure Anlagen¹“). */
export function Fn({ n }: { n: number | string }) {
  return <sup className="k-fn">{n}</sup>;
}

export interface Footnote {
  /** The mark it explains; none for a plain line of the legend. */
  n?: number | string;
  text: ReactNode;
}

/** The small print at the end of a panel: numbered notes first, then plain lines. */
export function Footnotes({ notes }: { notes: Footnote[] }) {
  if (notes.length === 0) return null;
  return (
    <ul className="k-legend">
      {notes.map((note, index) => (
        <li key={index}>
          {note.n != null ? <Fn n={note.n} /> : null}
          <span>{note.text}</span>
        </li>
      ))}
    </ul>
  );
}

/** One grey line inside a step. */
export function PanelNote({ children }: { children: ReactNode }) {
  return <p className="k-note">{children}</p>;
}

export interface YearRow {
  year: ReactNode;
  a: ReactNode;
  b: ReactNode;
  /** A sale year, tinted. */
  sale?: boolean;
  key?: string;
}

/** A table of years with two figures (33f's walk, 33h's years ahead in a later layout). */
export function YearTable({ head, rows, label }: { head: [ReactNode, ReactNode, ReactNode]; rows: YearRow[]; label?: string }) {
  return (
    <div className="k-years" role="table" aria-label={label}>
      <div className="k-year k-h" role="row">
        <span role="columnheader">{head[0]}</span>
        <b role="columnheader">{head[1]}</b>
        <b role="columnheader">{head[2]}</b>
      </div>
      {rows.map((row, index) => (
        <div key={row.key ?? index} className={cx("k-year", row.sale && "k-sale")} role="row">
          <span role="rowheader">{row.year}</span>
          <b role="cell">{row.a}</b>
          <b role="cell">{row.b}</b>
        </div>
      ))}
    </div>
  );
}
