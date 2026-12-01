// Chips, dots and the verdict word (phase 10 §7.14). Used by 33h (the month's change on the
// net worth card, „Rate fehlt“), 33k (the health word and its three dots, „Auf Kurs“ in Eure
// Bereiche) and the later sections' states (33a–33j).
import type { ReactNode } from "react";

import { cx, type Status, statusClass, type Tone, toneClass } from "./tone";

import "./kit.css";

/** A small coloured state: `wide` is the larger chip under a main number (33h „+3.400 € im
 * Okt.“); `neutral` the dashed one for something not yet set; `nb` a neutral fact tinted by the
 * card's colour (33a `.chip.nb`, „Ø Jun.–Okt. 5.310 €“), in its own `tone` when given. */
export function Chip({
  tone,
  wide,
  neutral,
  nb,
  children,
}: {
  tone?: Tone;
  wide?: boolean;
  neutral?: boolean;
  nb?: boolean;
  children: ReactNode;
}) {
  return <span className={cx("k-chip", wide && "k-wide", neutral && "k-neutral", nb && "k-nb", toneClass(tone))}>{children}</span>;
}

/** A dot before a name: a status or a tone (a category's colour). Decorative: the word beside it
 * carries the meaning. */
export function Dot({ status, tone }: { status?: Status; tone?: Tone }) {
  return <span className={cx("k-dot", status && statusClass(status), toneClass(tone))} aria-hidden="true" />;
}

/** The big word with its dot (33k „● Sehr gut“); `children` is the word in the page's language. */
export function StatusWord({ status, small, children }: { status: Status; small?: boolean; children: ReactNode }) {
  return (
    <span className={cx("k-word", "k-big2", small && "k-small", statusClass(status))}>
      <Dot status={status} />
      {children}
    </span>
  );
}

/** A count badge after a title (33k „Zu prüfen 7“). */
export function Count({ children }: { children: ReactNode }) {
  return <span className="k-count">{children}</span>;
}
