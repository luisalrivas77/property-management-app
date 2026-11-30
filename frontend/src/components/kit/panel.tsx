// The side panel's parts (phase 10 §7.14, rule 9 since 33a v12): PanelHead (the eyebrow and the
// main card under the DetailPanel's own title and back), PanelBody, PanelStep (a card with its
// title, „1 · …“), Calc (an operator column − + ÷ =, a ruled result row, a carried row „↳“), the footnote
// mark Fn and the legend Footnotes, PanelNote, and YearTable. Used by 33h (the net worth panel and
// a month's panel), 33k (the health panel, Zu prüfen, Jetzt dran) and every later panel (33a–33j).
// DetailPanel (components/DetailPanel.tsx) stays the one panel system: it renders the title, the
// back and close buttons; these parts fill its body.
import { type ReactNode, useContext } from "react";
import { createPortal } from "react-dom";

import { useT } from "@/i18n";
import { kitText } from "@/i18n/kit";

import { PanelEyebrowSlot } from "@/components/DetailPanel";

import { CardHead } from "./cards";
import { cx, type Tone, toneClass } from "./tone";

import "./kit.css";

/**
 * The panel's head (rule 9 of mockups/README „Chosen so far“, 33a v12): the eyebrow under the
 * DetailPanel's title, then the highlighted figure in a main card of rule 8's style: white, a
 * top edge and a light wash in the card's `tone` (the colour carries the meaning), an optional
 * icon and label, the number in the text colour, its line as chips (neutral, tinted by the
 * card's colour; they may wrap in a panel), an optional grey line `sub`, and `children` under
 * them (a bar, three figures, rows). Without `number` and `label` only the eyebrow is drawn (a
 * panel that opens straight on its calculation, 33a frame 10). DetailPanel renders the title
 * above the body, so the eyebrow comes right under the title here (a deviation from 33a/33h,
 * which draw it above). The classes `k-panel-main` (the number) and `k-panel-sub` (the line) are
 * what e2e reads.
 */
export function PanelHead({
  eyebrow,
  number,
  tone = "up",
  icon,
  label,
  chips,
  sub,
  children,
}: {
  eyebrow?: ReactNode;
  number?: ReactNode;
  tone?: Tone;
  icon?: ReactNode;
  label?: ReactNode;
  chips?: ReactNode;
  sub?: ReactNode;
  children?: ReactNode;
}) {
  const card = number != null || label != null;
  const slot = useContext(PanelEyebrowSlot);
  const eyebrowLine = eyebrow ? <p className="k-eyebrow">{eyebrow}</p> : null;
  return (
    <>
      {eyebrowLine && slot ? createPortal(eyebrowLine, slot) : slot === undefined ? eyebrowLine : null}
      {card ? (
        <section className={cx("k-card", "k-top", "k-panel-head", toneClass(tone))}>
          {label != null ? <CardHead icon={icon}>{label}</CardHead> : null}
          {number != null ? <p className="k-panel-main">{number}</p> : null}
          {chips ? <span className="k-chips k-panel-chips">{chips}</span> : null}
          {sub ? <p className="k-panel-sub">{sub}</p> : null}
          {children}
        </section>
      ) : null}
    </>
  );
}

/** The panel's content under the head: its cards, one under the other, and the buttons under
 * them (rule 9). */
export function PanelBody({ children }: { children: ReactNode }) {
  return <div className="k-panel-body">{children}</div>;
}

/** One section of a panel as a card (rule 9): its card title („1 · Was ihr habt“), an optional
 * grey word on the title's right (`aside`, „gegen Ø“) and what belongs to it. */
export function PanelStep({ title, aside, id, children }: { title: ReactNode; aside?: ReactNode; id?: string; children?: ReactNode }) {
  return (
    <section className="k-card k-step-block" id={id}>
      <div className="k-step-head">
        <h3 className="k-step">{title}</h3>
        {aside ? <span className="k-step-aside">{aside}</span> : null}
      </div>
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
