"use client";

// The rows of Steuern's cards (phase 10 §7.39; mockup 35e): a letter or number in a small
// square, the title with a grey line under it, a state on the right („3 offen“, „✓ fertig“) and
// „›“. A row that needs something wears the warning wash (mockup's `flag`), as Immobilien's
// rows do (§7.38). A row is a link: a route, or a panel's hash link (`linkProps`).
import Link from "next/link";
import type { ReactNode } from "react";

import type { CardLink, Tone } from "./kit";

import "./taxHead.css";

/** `stay`: the rows lead to the steps and forms of the same Steuern page, a hub that keeps no
 * back bar (phase 10 §7.58, „So lassen“). */
export function TaxRows({ label, stay, children }: { label?: string; stay?: boolean; children: ReactNode }) {
  return (
    <div className="k-rows tax-k-rows" aria-label={label} data-back={stay ? "none" : undefined}>
      {children}
    </div>
  );
}

export function TaxRow({
  href,
  link,
  letter,
  title,
  sub,
  state,
  figure,
  warn,
  current,
  plain,
  tone,
}: {
  href?: string;
  /** A panel's link props instead of a route. */
  link?: CardLink;
  letter?: ReactNode;
  title: ReactNode;
  sub?: ReactNode;
  /** A short word on the right (a count, „erledigt“). */
  state?: ReactNode;
  /** A figure on the right, bold. */
  figure?: ReactNode;
  warn?: boolean;
  /** The step that is due now (aria-current="step"). */
  current?: boolean;
  /** No link and no „›“: a row that only shows. */
  plain?: boolean;
  /** The square's colour (a kit tone). */
  tone?: Tone;
}) {
  const body = (
    <>
      {letter != null ? (
        <span className={`tax-k-ic${tone ? ` k-tone-${tone}` : ""}`} aria-hidden="true">
          {letter}
        </span>
      ) : null}
      <span className="tax-k-n">
        <span className="tax-k-t">{title}</span>
        {sub ? <span className="k-sub">{sub}</span> : null}
      </span>
      {figure != null ? <b className="tax-k-fig">{figure}</b> : null}
      {state != null ? <span className="tax-k-state">{state}</span> : null}
      {plain ? null : (
        <span className="k-more" aria-hidden="true">
          ›
        </span>
      )}
    </>
  );
  const className = `k-row tax-k-row${warn ? " tax-k-warn" : ""}${letter != null ? " tax-k-lead" : ""}${plain ? " tax-k-plain" : ""}`;
  if (plain || (!href && !link)) {
    return (
      <div className={className}>
        {body}
      </div>
    );
  }
  const target = link ?? { href: href ?? "#" };
  const { href: to, ...rest } = target;
  if (to.startsWith("#")) {
    return (
      <a href={to} {...rest} className={className} aria-current={current ? "step" : rest["aria-current"]}>
        {body}
      </a>
    );
  }
  return (
    <Link href={to} {...rest} className={className} aria-current={current ? "step" : undefined}>
      {body}
    </Link>
  );
}

/** A card's rows (`li`): the first five, the rest under „Alle N ▾“ (the cards rule). */
export function FoldList({
  items,
  more,
  fewer,
  todos,
}: {
  items: ReactNode[];
  more: (n: number) => string;
  fewer: string;
  /** To-do rows (the kit's `TodoRow`) instead of this file's rows. */
  todos?: boolean;
}) {
  const list = todos ? "k-todos" : "k-rows tax-k-rows tax-k-list";
  return (
    <>
      <ul className={list}>{items.slice(0, 5)}</ul>
      {items.length > 5 ? (
        <details className="k-fold">
          <summary className="k-fold-toggle">
            <span className="k-fold-o">{more(items.length)}</span>
            <span className="k-fold-c">{fewer}</span>
          </summary>
          <ul className={list}>{items.slice(5)}</ul>
        </details>
      ) : null}
    </>
  );
}
