"use client";

// The limits of the three verdict figures as a draft that is saved into the default scenario
// (phase 9 D250, phase 10 §7.6): moved here unchanged from healthFigures.tsx's sheet „Ampel-Grenzen
// festlegen“ so Übersicht's panel „Grenzen“ (phase 10 §7.14, mockup 33k frame 8) edits the same
// draft with the same parsing and the same save. An empty side is the standard limit
// (rules/verdict); „Auf Standard“ removes the household's own limits of the three figures and
// keeps every other figure's band. Nothing is computed here: a limit is the typed number as a
// decimal string, the server decides every state.
import { useState } from "react";

import { ApiError, ruleCodes } from "@/api/errors";

import {
  type BandLimits,
  type BandProposal,
  type Health,
  type HouseholdScenario,
  leversOf,
  type MarkedFigure,
  saveDefaultScenario,
  toSignedRate,
} from "./healthShared";
import { percentInput } from "./input";
import type { VerdictPart } from "./verdict";

export const VERDICT_FIGURES: MarkedFigure[] = ["savings_rate", "reserve", "debt_service_ratio"];

export interface LimitDraft {
  green: string;
  red: string;
}

/** A limit from the API as typed text: a ratio in percent ("0.3" → "30,0"), the reserve's red as
 * a percent of the target. */
export function limitInput(value: string | null | undefined): string {
  if (value == null) return "";
  const percent = percentInput(value);
  return percent.includes(",") ? percent : `${percent},0`;
}

export function parseLimit(raw: string): { ok: true; value: string | null } | { ok: false; message: string } {
  if (raw.trim() === "") return { ok: true, value: null };
  return toSignedRate(raw, 4);
}

/** The sheet starts from the sides the household stored; an empty side is the standard limit
 * (rules/verdict), so saving the sheet unchanged stores nothing new. */
function draftsFrom(bands: BandLimits[]): Record<MarkedFigure, LimitDraft> {
  const out = {} as Record<MarkedFigure, LimitDraft>;
  for (const figure of VERDICT_FIGURES) {
    const band = bands.find((b) => b.figure === figure);
    out[figure] = { green: limitInput(band?.green), red: limitInput(band?.red) };
  }
  return out;
}

/** The standard limit of one side, shown beside an empty field: the verdict's own limit while
 * that side is the standard one, else the proposal of rules/health/bands. */
export function standardLimit(
  figure: MarkedFigure,
  side: keyof LimitDraft,
  part: VerdictPart | undefined,
  proposals: BandProposal[],
): string | null {
  if (part) {
    const value = side === "green" ? part.good : part.strained;
    const origin = side === "green" ? part.good_origin : part.strained_origin;
    if (value != null && origin === "default") return value;
  }
  const proposal = proposals.find((p) => p.figure === figure);
  return (side === "green" ? proposal?.green?.value : proposal?.red?.value) ?? null;
}

/** A refusal of the default scenario the limits are saved in (`household_scenario.*`, PR #434
 * review D): the fix is on Planung › Haushalt, where the scenario's other levers are. */
export function scenarioRefused(error: unknown): boolean {
  return error instanceof ApiError && error.body !== null && ruleCodes(error.body).some((code) => code.startsWith("household_scenario."));
}

/** a × b for two decimal strings, exact (the reserve's red limit in euros, for display). */
export function multiply(a: string, b: string): string {
  const parse = (value: string): [bigint, number] => {
    const negative = value.startsWith("-");
    const [int = "0", frac = ""] = value.replace(/^-/, "").split(".");
    const digits = BigInt(int + frac);
    return [negative ? -digits : digits, frac.length];
  };
  const [x, xs] = parse(a);
  const [y, ys] = parse(b);
  const product = x * y;
  const scale = xs + ys;
  const negative = product < 0n;
  const text = (negative ? -product : product).toString().padStart(scale + 1, "0");
  const whole = scale > 0 ? text.slice(0, -scale) : text;
  const fraction = scale > 0 ? text.slice(-scale) : "";
  return `${negative ? "-" : ""}${whole}${fraction ? `.${fraction}` : ""}`;
}

/** Whether the household set its own limit for any of the three figures. */
export function ownLimits(current: HouseholdScenario | null): boolean {
  return (current?.levers?.bands ?? []).some((band) => VERDICT_FIGURES.includes(band.figure));
}

export interface LimitsEditor {
  drafts: Record<MarkedFigure, LimitDraft>;
  set(figure: MarkedFigure, side: keyof LimitDraft, value: string): void;
  /** A side's parse error by `${figure}.${side}`. */
  messages: Partial<Record<string, string>>;
  busy: boolean;
  error: unknown;
  /** Parses every side and saves them; false when a side was refused or the save failed. */
  submit(): Promise<boolean>;
  /** Removes the household's own limits of the three figures, so the standard ones apply. */
  toStandard(): Promise<boolean>;
  /** The standard limit of an empty side as typed text („10,0“), or null. */
  standardOf(figure: MarkedFigure, side: keyof LimitDraft): string | null;
}

export function useLimitsEditor(health: Health, current: HouseholdScenario | null, onSaved: () => void): LimitsEditor {
  const stored = current?.levers?.bands ?? [];
  const [drafts, setDrafts] = useState(() => draftsFrom(stored));
  const [messages, setMessages] = useState<Partial<Record<string, string>>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const proposals = health.proposals ?? [];
  const parts = health.verdict?.parts ?? [];

  function set(figure: MarkedFigure, side: keyof LimitDraft, value: string) {
    setDrafts((previous) => ({ ...previous, [figure]: { ...previous[figure], [side]: value } }));
  }

  // A figure the screens no longer show (LTV, Verschuldungsgrad, Schulden zu Jahreseinkommen)
  // keeps the band the household stored for it, untouched.
  const kept = () => stored.filter((band) => !VERDICT_FIGURES.includes(band.figure));

  async function save(bands: BandLimits[]): Promise<boolean> {
    setBusy(true);
    setError(null);
    try {
      await saveDefaultScenario({ ...leversOf(current), bands }, current);
      onSaved();
      return true;
    } catch (caught) {
      setError(caught);
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function submit(): Promise<boolean> {
    const found: Partial<Record<string, string>> = {};
    const bands: BandLimits[] = [];
    for (const figure of VERDICT_FIGURES) {
      const draft = drafts[figure];
      const green = figure === "reserve" ? ({ ok: true, value: null } as const) : parseLimit(draft.green);
      const red = parseLimit(draft.red);
      if (!green.ok) found[`${figure}.green`] = green.message;
      if (!red.ok) found[`${figure}.red`] = red.message;
      if (green.ok && red.ok && (green.value !== null || red.value !== null)) {
        bands.push({ figure, green: green.value, red: red.value });
      }
    }
    setMessages(found);
    if (Object.keys(found).length > 0) return false;
    return save([...bands, ...kept()]);
  }

  async function toStandard(): Promise<boolean> {
    setMessages({});
    const done = await save(kept());
    if (done) setDrafts(draftsFrom([]));
    return done;
  }

  function standardOf(figure: MarkedFigure, side: keyof LimitDraft): string | null {
    const standard = standardLimit(figure, side, parts.find((part) => part.figure === figure), proposals);
    return standard != null ? limitInput(standard) : null;
  }

  return { drafts, set, messages, busy, error, submit, toStandard, standardOf };
}
