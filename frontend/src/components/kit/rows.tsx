// Rows inside a card or a panel (phase 10 §7.14): a label with a grey sub-line on the left, a
// figure (and its own sub-line) on the right, „›“ when the row opens something. The figure never
// wraps, so a seven-digit euro amount stays on one line at 360 px; the label wraps instead.
// Used by 33h (the month-ends, the years ahead, the rates, per-kind changes), 33k (Eure Bereiche,
// Jetzt dran, Nächste Termine) and every later section's lists (33a–33j). LinkCard is the
// stand-alone link card under a step („Alle 8 Monate seit März ›“). ProgressRow is a year on its
// way to a goal with a bar (mockup 34 A3); NoteLine a short note with a link on one line under a
// list („Bei 6 % Fonds · 10 % Krypto … Raten ändern ›“).
import Link from "next/link";
import type { ReactNode } from "react";

import type { CardLink } from "./cards";
import { cx, type Tone, toneClass } from "./tone";

import "./kit.css";

export function RowList({ label, children }: { label?: string; children: ReactNode }) {
  return (
    <div className="k-rows" role={label ? "list" : undefined} aria-label={label}>
      {children}
    </div>
  );
}

function Label({ lead, label, sub }: { lead?: ReactNode; label: ReactNode; sub?: ReactNode }) {
  return (
    <span className="k-label">
      {lead}
      <span>
        {label}
        {sub ? <span className="k-sub">{sub}</span> : null}
      </span>
    </span>
  );
}

function Figure({ figure, figureSub }: { figure?: ReactNode; figureSub?: ReactNode }) {
  return (
    <span className="k-fig">
      {figure}
      {figureSub ? <span className="k-sub">{figureSub}</span> : null}
    </span>
  );
}

/** A row with no link: label (and sub-line) left, figure right. `lead` is a dot or icon before
 * the label. */
export function FigureRow({
  lead,
  label,
  sub,
  figure,
  figureSub,
}: {
  lead?: ReactNode;
  label: ReactNode;
  sub?: ReactNode;
  figure?: ReactNode;
  figureSub?: ReactNode;
}) {
  return (
    <div className="k-row k-two">
      <Label lead={lead} label={label} sub={sub} />
      <Figure figure={figure} figureSub={figureSub} />
    </div>
  );
}

/** A row that opens a panel or a page, with „›“. `link` is a panel's linkProps or a route. */
export function LinkRow({
  link,
  lead,
  label,
  sub,
  figure,
  figureSub,
}: {
  link: CardLink;
  lead?: ReactNode;
  label: ReactNode;
  sub?: ReactNode;
  figure?: ReactNode;
  figureSub?: ReactNode;
}) {
  const body = (
    <>
      <Label lead={lead} label={label} sub={sub} />
      <Figure figure={figure} figureSub={figureSub} />
      <span className="k-more" aria-hidden="true">
        ›
      </span>
    </>
  );
  const { href, ...rest } = link;
  if (href.startsWith("#")) {
    return (
      <a href={href} {...rest} className="k-row">
        {body}
      </a>
    );
  }
  return (
    <Link href={href} {...rest} className="k-row">
      {body}
    </Link>
  );
}

/** A link card on its own (33h „Raten ändern · Haushalt › Durchspielen ›“): the label, a grey
 * sub-line naming where it leads, „›“ on the right. */
export function LinkCard({ link, label, sub, className }: { link: CardLink; label: ReactNode; sub?: ReactNode; className?: string }) {
  const body = (
    <>
      <span>
        {label}
        {sub ? <span className="k-sub">{sub}</span> : null}
      </span>
      <span aria-hidden="true">›</span>
    </>
  );
  const { href, ...rest } = link;
  if (href.startsWith("#")) {
    return (
      <a href={href} {...rest} className={cx("k-link", className)}>
        {body}
      </a>
    );
  }
  return (
    <Link href={href} {...rest} className={cx("k-link", className)}>
      {body}
    </Link>
  );
}

/** A row on its way to a goal (mockup 34 A3): label (and sub-line) left, a bar filled by
 * `fraction` (0 to 1, clamped: a negative figure shows an empty bar, one above the goal a full
 * one; null: no bar), the figure right. `fraction` is two server figures divided for the bar's
 * width only; the kit computes no figure. */
export function ProgressRow({
  label,
  sub,
  fraction,
  figure,
  tone = "up",
}: {
  label: ReactNode;
  sub?: ReactNode;
  fraction: number | null;
  figure: ReactNode;
  tone?: Tone;
}) {
  const width = fraction === null || !Number.isFinite(fraction) ? null : Math.min(1, Math.max(0, fraction));
  return (
    <div className={cx("k-progress", toneClass(tone))}>
      <span className="k-label">
        {label}
        {sub ? <span className="k-sub">{sub}</span> : null}
      </span>
      {width === null ? (
        <span aria-hidden="true" />
      ) : (
        <span className="k-bar" aria-hidden="true">
          <i style={{ width: `${(width * 100).toFixed(1)}%` }} />
        </span>
      )}
      <span className="k-fig">{figure}</span>
    </div>
  );
}

/** A short note and a link on one line under a list (mockup 34 A3's rates line): the note may
 * wrap, the link never does. */
export function NoteLine({ link, linkLabel, children }: { link: CardLink; linkLabel: ReactNode; children: ReactNode }) {
  const { href, ...rest } = link;
  return (
    <p className="k-noteline">
      <span>{children}</span>
      {href.startsWith("#") ? (
        <a href={href} {...rest}>
          {linkLabel}
        </a>
      ) : (
        <Link href={href} {...rest}>
          {linkLabel}
        </Link>
      )}
    </p>
  );
}
