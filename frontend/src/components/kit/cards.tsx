// The cards (phase 10 §7.14, „Cards, not text“): Card is the frame, MainCard the frame with a
// title, one main number, a chip line, a sub-line and a foot. Used by 33h and 34 B2b (the net
// worth card, the pattern of every section's main card), 33k (Finanzielle Gesundheit, Eure Bereiche, Zu prüfen, Jetzt dran, Nächste Termine)
// and the later sections 33a–33j. A card with a panel is a link (`link`: an <a>'s props, e.g.
// Detail.linkProps(id)), its title ending in „›“.
import Link from "next/link";
import type { AnchorHTMLAttributes, ReactNode } from "react";

import { cx, type Tone, toneClass } from "./tone";

import "./kit.css";

/** plain: the white card; main: a green border; top: a coloured top edge and a light wash
 * (33k's section cards, and every section's main card since mockup 34 B2b); tint: a wash and a
 * coloured left edge (33b's class cards); edge: a thin left stripe (a tile); goal, surplus,
 * diff: the tinted cards of 33c and 33d. (33h's dark green „hero“ card was replaced by B2b on
 * 30 Nov 2026.) */
export type CardVariant = "plain" | "main" | "top" | "tint" | "edge" | "goal" | "surplus" | "diff";

/** A card's or row's link. `data-back="none"` keeps a jump without the back bar (phase 10
 * §7.58: the few places that stay as they are, such as Übersicht's entry cards). */
export type CardLink = AnchorHTMLAttributes<HTMLAnchorElement> & { href: string; "data-back"?: "none" };

export function Card({
  variant = "plain",
  tone,
  link,
  label,
  id,
  className,
  "data-testid": testId,
  children,
}: {
  variant?: CardVariant;
  tone?: Tone;
  /** The card as a link: a panel's linkProps or a route. An in-page hash stays a plain <a>. */
  link?: CardLink;
  /** An accessible name for a card that is a region (not a link). */
  label?: string;
  /** An anchor for a „scroll to“ link on the same page; not used when the card is a link. */
  id?: string;
  className?: string;
  "data-testid"?: string;
  children: ReactNode;
}) {
  const classes = cx("k-card", variant !== "plain" && `k-${variant}`, toneClass(tone), className);
  if (link) {
    const { href, ...rest } = link;
    if (href.startsWith("#")) {
      return (
        <a href={href} data-testid={testId} {...rest} className={classes}>
          {children}
        </a>
      );
    }
    return (
      <Link href={href} data-testid={testId} {...rest} className={classes}>
        {children}
      </Link>
    );
  }
  return (
    <section id={id} className={classes} aria-label={label} data-testid={testId}>
      {children}
    </section>
  );
}

/** A card's head line: an optional icon badge, the title with a grey `suffix` („· läuft“), and
 * „›“ when the card opens a panel; `aside` is a grey word before it („gegen Ø ›“, 33a's „Anders
 * als sonst“). With `link` the head alone is the link to the card's panel (33a v12's budget card,
 * whose bars and rows open panels of their own, so the card itself cannot be one link). */
export function CardHead({
  icon,
  more,
  aside,
  suffix,
  link,
  children,
}: {
  icon?: ReactNode;
  more?: boolean;
  aside?: ReactNode;
  suffix?: ReactNode;
  link?: CardLink;
  children: ReactNode;
}) {
  const arrow = more || link !== undefined;
  const content = (
    <>
      <span className="k-title">
        {icon ? (
          <span className="k-ic" aria-hidden="true">
            {icon}
          </span>
        ) : null}
        {suffix ? (
          <span>
            {children}
            <span className="k-suffix"> {suffix}</span>
          </span>
        ) : (
          children
        )}
      </span>
      {arrow || aside ? (
        <span className="k-more">
          {aside ? <span className="k-aside">{aside} </span> : null}
          {arrow ? <span aria-hidden="true">›</span> : null}
        </span>
      ) : null}
    </>
  );
  if (link) {
    const { href, ...rest } = link;
    if (href.startsWith("#")) {
      return (
        <a href={href} {...rest} className="k-head k-head-link">
          {content}
        </a>
      );
    }
    return (
      <Link href={href} {...rest} className="k-head k-head-link">
        {content}
      </Link>
    );
  }
  return <span className="k-head">{content}</span>;
}

/**
 * The main card: title (with „›“ when it has a panel), the big number, chips under it, a sub-line
 * and a foot line (left: a figure such as „2031: 283.900 €“, right: a stand date).
 *
 * Its default is mockup 34 B2b, chosen 30 Nov 2026 for every section's main card: the white card
 * with its tone's top edge and wash (`top`), an icon in a small square beside the title, the
 * number in `xl` and the chips on one line that is never wrapped or cut (`.k-main-chips`).
 */
export function MainCard({
  title,
  suffix,
  icon,
  number,
  chips,
  sub,
  foot,
  stand,
  variant = "top",
  tone,
  link,
  size = "xl",
  className,
}: {
  title: ReactNode;
  /** A grey word after the title („· bisher“). */
  suffix?: ReactNode;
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
  /** xl: 38px (B2b, the default, shrinking on a narrow phone); big: 24px; big2: 26px. */
  size?: "xl" | "big" | "big2";
  /** A page's own class for its grid placement; the kit adds no layout of a page. */
  className?: string;
}) {
  return (
    <Card variant={variant} tone={tone} link={link} className={cx("k-maincard", className)}>
      <CardHead icon={icon} suffix={suffix} more={link !== undefined}>
        {title}
      </CardHead>
      <span className={size === "xl" ? "k-xl" : size === "big" ? "k-big" : "k-big2"}>{number}</span>
      {chips ? <span className="k-chips k-main-chips">{chips}</span> : null}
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
