// Buttons, to-do rows, small figure tiles, a limit line and a two-column layout of the redesign
// (phase 10 §7.14, mockup 33k: `.btn`/`.btn.sec`/`.btns`, `.td`, `.hf`, `.hl1`, `.d2`/`.dcol`).
// Generic: a screen passes its own words and the server's figures, already formatted.
import Link from "next/link";
import type { ButtonHTMLAttributes, ReactNode } from "react";

import type { CardLink } from "./cards";
import { Dot } from "./marks";
import { cx, type Status } from "./tone";

import "./kit.css";

/** A button (33k „Speichern“) or, secondary, an outlined one („Auf Standard“, „Prüfen“). With
 * `link` it is a link styled as a button. */
export function Button({
  secondary,
  link,
  className,
  children,
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { secondary?: boolean; link?: CardLink; children: ReactNode }) {
  const classes = cx("k-btn", secondary && "k-sec", className);
  if (link) {
    const { href, ...linkRest } = link;
    if (href.startsWith("#")) {
      return (
        <a href={href} {...linkRest} className={classes}>
          {children}
        </a>
      );
    }
    return (
      <Link href={href} {...linkRest} className={classes}>
        {children}
      </Link>
    );
  }
  return (
    <button type="button" {...rest} className={classes}>
      {children}
    </button>
  );
}

/** Buttons side by side, wrapping on a phone. */
export function Buttons({ children }: { children: ReactNode }) {
  return <div className="k-btns">{children}</div>;
}

/**
 * A to-do row (33k „Jetzt dran“): its title and a grey line under it, its action (a button or
 * link), and „›“ when the row's title opens its own panel through `link`. One list item.
 */
export function TodoRow({
  link,
  title,
  sub,
  action,
  warn,
}: {
  link?: CardLink;
  title: ReactNode;
  sub?: ReactNode;
  action?: ReactNode;
  /** A gap that belongs to the card it sits in: washed in the warning tint (Steuern frame 8). */
  warn?: boolean;
}) {
  const text = (
    <>
      <span className="k-todo-title">{title}</span>
      {sub ? <span className="k-sub">{sub}</span> : null}
    </>
  );
  let head: ReactNode = <span className="k-todo-text">{text}</span>;
  if (link) {
    const { href, ...rest } = link;
    head = href.startsWith("#") ? (
      <a href={href} {...rest} className="k-todo-text">
        {text}
      </a>
    ) : (
      <Link href={href} {...rest} className="k-todo-text">
        {text}
      </Link>
    );
  }
  return (
    <li className={warn ? "k-todo k-todo-warn" : "k-todo"}>
      {head}
      <span className="k-todo-action">{action}</span>
      <span className="k-more" aria-hidden="true">
        {link ? "›" : ""}
      </span>
    </li>
  );
}

/** A list of to-do rows. */
export function TodoList({ label, children }: { label?: string; children: ReactNode }) {
  return (
    <ul className="k-todos" aria-label={label}>
      {children}
    </ul>
  );
}

export interface FigureTile {
  /** The figure, already formatted („43 %“, „6,0 Mon.“). */
  value: ReactNode;
  label: ReactNode;
  status?: Status;
  key?: string;
}

/** Small figure tiles in a row (33k health card: „43 % · ● Sparquote“). */
export function FigureTiles({ tiles, label }: { tiles: FigureTile[]; label?: string }) {
  return (
    <span className="k-tiles" role="list" aria-label={label}>
      {tiles.map((tile, index) => (
        <span key={tile.key ?? index} className={cx("k-tile", tile.status && `k-status-${tile.status}`)} role="listitem">
          <b>{tile.value}</b>
          <span>
            {tile.status ? <Dot status={tile.status} /> : null}
            {tile.label}
          </span>
        </span>
      ))}
    </span>
  );
}

/** A grey line under a calculation: a status dot and what the figure means against its limits
 * (33k „● Ihr spart genug · gut ab 10 %“). */
export function LimitLine({ status, children }: { status?: Status; children: ReactNode }) {
  return (
    <p className="k-limit">
      {status ? <Dot status={status} /> : null}
      <span>{children}</span>
    </p>
  );
}

/** Two columns on the computer, one on the phone (33k frame 14); each child a column. */
export function Columns({ children }: { children: ReactNode }) {
  return <div className="k-cols">{children}</div>;
}

/** One column of `Columns`: its cards stacked. */
export function Column({ children }: { children: ReactNode }) {
  return <div className="k-col">{children}</div>;
}
