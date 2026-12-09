"use client";

// The pieces Einstellungen' cards and panels share (phase 10 §7.40, mockup 35f): the letter
// square before a row, a row of the first page with its state on the right, a card with a top
// edge and its head, and the cards a status line sits in. Colours are the kit's tones.
import type { ReactNode } from "react";

import { Card, CardHead, LinkRow, type CardLink, type Tone } from "@/components/kit";
import { cx, toneClass } from "@/components/kit/tone";

import "./settings.css";

/** The letter square before a row's title (the mockup's „S“, „R“, …), in the group's tone. */
export function Letter({ tone, warn, children }: { tone: Tone; warn?: boolean; children: ReactNode }) {
  return (
    <span className={cx("k-ic", "st-letter", toneClass(warn ? "warn" : tone))} aria-hidden="true">
      {children}
    </span>
  );
}

/** One row of the first page: letter, name with its grey line, the state on the right, „›“. A
 * row that needs something wears the warning edge. */
export function StateRow({
  link,
  tone,
  letter,
  title,
  hint,
  state,
  warn,
}: {
  link: CardLink;
  tone: Tone;
  letter: string;
  title: ReactNode;
  hint?: ReactNode;
  state?: ReactNode;
  warn?: boolean;
}) {
  return (
    <div className={cx("st-row", warn && "st-warn")}>
      <LinkRow link={link} lead={<Letter tone={tone} warn={warn}>{letter}</Letter>} label={title} sub={hint} figure={state} />
    </div>
  );
}

/** A card with a top edge in the group's tone and a head: the letter, the title and, when the
 * card opens a panel, „›“ (`link`) or a grey `aside` on the right (a count). */
export function Panel({
  tone,
  letter,
  title,
  aside,
  link,
  className,
  children,
}: {
  tone: Tone;
  letter: ReactNode;
  title: ReactNode;
  aside?: ReactNode;
  link?: CardLink;
  className?: string;
  children?: ReactNode;
}) {
  return (
    <Card variant="top" tone={tone} className={className}>
      <CardHead icon={letter} link={link} aside={aside}>
        {title}
      </CardHead>
      {children}
    </Card>
  );
}

/** A plain white card (no top edge) for a form or a short note. */
export function PlainCard({ title, children, className }: { title?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <Card className={className}>
      {title ? <h3 className="st-plain-title">{title}</h3> : null}
      {children}
    </Card>
  );
}
