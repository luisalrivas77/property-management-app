// The cards (phase 10 §7.14, „Cards, not text“): Card is the frame, MainCard the frame with a
// title, one main number, a chip line, a sub-line and a foot. Used by 33h (the green net worth
// card), 33k (Finanzielle Gesundheit, Eure Bereiche, Zu prüfen, Jetzt dran, Nächste Termine)
// and the later sections 33a–33j. A card with a panel is a link (`link`: an <a>'s props, e.g.
// Detail.linkProps(id)), its title ending in „›“.
import Link from "next/link";
import type { AnchorHTMLAttributes, ReactNode } from "react";

import { cx, type Tone, toneClass } from "./tone";

import "./kit.css";

/** plain: the white card; main: a green border; top: a coloured top edge and a light wash
 * (33k's section cards); tint: a wash and a coloured left edge (33b's class cards); edge: a thin
 * left stripe (a tile); hero: the dark green main card (33h); goal, surplus, diff: the tinted
 * cards of 33c and 33d. */
export type CardVariant = "plain" | "main" | "top" | "tint" | "edge" | "hero" | "goal" | "surplus" | "diff";

export type CardLink = AnchorHTMLAttributes<HTMLAnchorElement> & { href: string };

export function Card({
  variant = "plain",
  tone,
  link,
  label,
  className,
  children,
}: {
  variant?: CardVariant;
  tone?: Tone;
  /** The card as a link: a panel's linkProps or a route. An in-page hash stays a plain <a>. */
  link?: CardLink;
  /** An accessible name for a card that is a region (not a link). */
  label?: string;
  className?: string;
  children: ReactNode;
}) {
  const classes = cx("k-card", variant !== "plain" && `k-${variant}`, toneClass(tone), className);
  if (link) {
    const { href, ...rest } = link;
    if (href.startsWith("#")) {
      return (
        <a href={href} {...rest} className={classes}>
          {children}
        </a>
      );
    }
    return (
      <Link href={href} {...rest} className={classes}>
        {children}
      </Link>
    );
  }
  return (
    <section className={classes} aria-label={label}>
      {children}
    </section>
  );
}

/** A card's head line: an optional icon badge, the title, and „›“ when the card opens a panel. */
export function CardHead({ icon, more, children }: { icon?: ReactNode; more?: boolean; children: ReactNode }) {
  return (
    <span className="k-head">
      <span className="k-title">
        {icon ? (
          <span className="k-ic" aria-hidden="true">
            {icon}
          </span>
        ) : null}
        {children}
      </span>
      {more ? (
        <span className="k-more" aria-hidden="true">
          ›
        </span>
      ) : null}
    </span>
  );
}

/**
 * The main card: title (with „›“ when it has a panel), the big number, chips under it, a sub-line
 * and a foot line (left: a figure such as „2031: 283.900 €“, right: a stand date).
 */
export function MainCard({
  title,
  icon,
  number,
  chips,
  sub,
  foot,
  stand,
  variant = "main",
  tone,
  link,
  size = "big2",
  className,
}: {
  title: ReactNode;
  icon?: ReactNode;
  /** The main number, already formatted (the server's figure). */
  number: ReactNode;
  chips?: ReactNode;
  sub?: ReactNode;
  foot?: ReactNode;
  /** „Stand 29. Nov.“ on the foot's right. */
  stand?: ReactNode;
  variant?: CardVariant;
  tone?: Tone;
  link?: CardLink;
  size?: "big" | "big2";
  /** A page's own class for its grid placement; the kit adds no layout of a page. */
  className?: string;
}) {
  return (
    <Card variant={variant} tone={tone} link={link} className={className}>
      <CardHead icon={icon} more={link !== undefined}>
        {title}
      </CardHead>
      <span className={size === "big" ? "k-big" : "k-big2"}>{number}</span>
      {chips ? <span className="k-chips">{chips}</span> : null}
      {sub ? <span className="k-one">{sub}</span> : null}
      {foot || stand ? (
        <span className="k-foot">
          <span>{foot}</span>
          <span>{stand}</span>
        </span>
      ) : null}
    </Card>
  );
}

/** A stack of cards with the kit's gap. */
export function CardStack({ label, children }: { label?: string; children: ReactNode }) {
  return (
    <div className="k-stack" role={label ? "region" : undefined} aria-label={label}>
      {children}
    </div>
  );
}
