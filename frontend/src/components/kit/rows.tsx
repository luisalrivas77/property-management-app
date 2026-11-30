// Rows inside a card or a panel (phase 10 §7.14): a label with a grey sub-line on the left, a
// figure (and its own sub-line) on the right, „›“ when the row opens something. The figure never
// wraps, so a seven-digit euro amount stays on one line at 360 px; the label wraps instead.
// Used by 33h (the month-ends, the years ahead, the rates, per-kind changes), 33k (Eure Bereiche,
// Jetzt dran, Nächste Termine) and every later section's lists (33a–33j). LinkCard is the
// stand-alone link card under a step („Alle 8 Monate seit März ›“, „Raten ändern“).
import Link from "next/link";
import type { ReactNode } from "react";

import type { CardLink } from "./cards";
import { cx } from "./tone";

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
