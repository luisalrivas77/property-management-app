// Small controls of 33a v12 (phase 10 §7.14, rule 9): the segmented switch „Notwendig | Wunsch“,
// the stepper „− 50 % +“ for a target and an on/off switch. Generic: the screen passes its words,
// the value shown and what a press does; a stepper never computes money, it asks the screen for
// the next value.
"use client";

import type { ReactNode } from "react";

import { cx, type Tone, toneClass } from "./tone";

import "./kit.css";

export interface SegOption<V extends string> {
  value: V;
  label: ReactNode;
}

/** Two or more words side by side, one chosen (33a `.seg`); a word never breaks inside itself.
 * `tone` colours the chosen word; `label` names the choice for a screen reader. */
export function SegSwitch<V extends string>({
  options,
  value,
  onChange,
  label,
  tone,
  disabled,
}: {
  options: SegOption<V>[];
  value: V | null;
  onChange: (value: V) => void;
  label: string;
  tone?: Tone;
  disabled?: boolean;
}) {
  return (
    <span className={cx("k-seg", toneClass(tone))} role="radiogroup" aria-label={label}>
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          role="radio"
          aria-checked={o.value === value}
          disabled={disabled}
          onClick={() => {
            if (o.value !== value) onChange(o.value);
          }}
        >
          {o.label}
        </button>
      ))}
    </span>
  );
}

/** „− value +“ (33a `.step`): the value as the screen formats it; amber with `changed`. */
export function Stepper({
  value,
  onLess,
  onMore,
  lessLabel,
  moreLabel,
  changed,
  disabled,
}: {
  value: ReactNode;
  onLess?: () => void;
  onMore?: () => void;
  lessLabel: string;
  moreLabel: string;
  changed?: boolean;
  disabled?: boolean;
}) {
  return (
    <span className={cx("k-stepper", changed && "k-chg")}>
      <button type="button" aria-label={lessLabel} disabled={disabled || !onLess} onClick={onLess}>
        −
      </button>
      <b aria-live="polite">{value}</b>
      <button type="button" aria-label={moreLabel} disabled={disabled || !onMore} onClick={onMore}>
        +
      </button>
    </span>
  );
}

/** An on/off switch (33a `.tg`), on in `tone`. */
export function Toggle({
  on,
  onChange,
  label,
  tone,
  disabled,
}: {
  on: boolean;
  onChange: (on: boolean) => void;
  label: string;
  tone?: Tone;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      disabled={disabled}
      className={cx("k-toggle", toneClass(tone))}
      onClick={() => onChange(!on)}
    />
  );
}

/** A row with a control on its right (33a `.orow` / `.trow`): a coloured icon, a name with a grey
 * line, the control. `mv` is the narrower row inside a card. */
export function ControlRow({
  icon,
  tone,
  label,
  sub,
  control,
  mv,
}: {
  icon?: ReactNode;
  tone?: Tone;
  label: ReactNode;
  sub?: ReactNode;
  control: ReactNode;
  mv?: boolean;
}) {
  return (
    <div className={cx("k-orow", mv && "k-mv", toneClass(tone))}>
      {icon != null ? (
        <span className="k-ic" aria-hidden="true">
          {icon}
        </span>
      ) : (
        <span />
      )}
      <span className="k-n">
        {label}
        {sub ? <span className="k-m">{sub}</span> : null}
      </span>
      {control}
    </div>
  );
}
