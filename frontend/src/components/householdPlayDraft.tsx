"use client";

// Haushalt › Durchspielen's draft (phase 10 §7.17 (a), D328; mockup 33e version 24): what a
// member typed on the page, held above the tabs (page.tsx), so it survives a switch to Monat,
// Ziel or Reserve and back, and nothing on any other tab moves before „Als Budget übernehmen“.
// The draft holds only what was typed: each category field, each fixed want's „gekündigt“, the
// income row, the saved income changes kept and the one-offs. `playBody` turns it, with the
// starting values (the saved budget, else the usual month), into the body of POST
// /household-play/preview and /save; the server builds the levers and computes every figure.
import { createContext, type ReactNode, useContext, useMemo, useState } from "react";

import type { components } from "@/api/types";

import { incomeRowChange, type IncomeRow, moneyDifference, withTypedIncome } from "./playDraft";

type FixedBudgetView = components["schemas"]["FixedBudgetView"];
export type PlayDraftBody = components["schemas"]["PlayDraft"];
export type IncomeChange = components["schemas"]["IncomeChange"];
export type OneOff = components["schemas"]["OneOff"];
export type PlannedEvent = components["schemas"]["PlannedEvent"];

export interface PlayDraft {
  /** A category's field as typed (its key → "520.00"); a key absent is at its start. */
  amounts: Record<string, string>;
  /** A fixed want's „gekündigt“ as switched (its key → on); absent: as at the start. */
  cancelled: Record<string, boolean>;
  /** The income a month as typed, with its months; absent: today's mean. */
  incomeRow?: IncomeRow;
  /** The saved income changes still kept; null: all of them. */
  income: IncomeChange[] | null;
  /** The one-offs; null: as saved. */
  oneOffs: OneOff[] | null;
  /** The planned events (phase 10 §7.25); null: as saved. */
  events?: PlannedEvent[] | null;
}

export const NO_DRAFT: PlayDraft = { amounts: {}, cancelled: {}, income: null, oneOffs: null, events: null };

export interface PlayDraftState {
  draft: PlayDraft;
  set: (update: (previous: PlayDraft) => PlayDraft) => void;
  reset: () => void;
  /** Replaces the draft as a whole (the proposal): every field reads its value again. */
  replace: (update: (previous: PlayDraft) => PlayDraft) => void;
  /** Moves when the draft is replaced as a whole (reset, the proposal, a save), so every field
   * reads its value again. */
  round: number;
}

const Context = createContext<PlayDraftState | null>(null);

/** Holds Durchspielen's draft for the tabs below it (page.tsx). */
export function PlayDraftProvider({ children }: { children: ReactNode }) {
  const [draft, setDraft] = useState<PlayDraft>(NO_DRAFT);
  const [round, setRound] = useState(0);
  const value = useMemo<PlayDraftState>(
    () => ({
      draft,
      set: setDraft,
      reset: () => {
        setDraft(NO_DRAFT);
        setRound((n) => n + 1);
      },
      replace: (update) => {
        setDraft(update);
        setRound((n) => n + 1);
      },
      round,
    }),
    [draft, round],
  );
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

/** The draft; a page without the provider gets one of its own (it then lives with the tab). */
export function usePlayDraft(): PlayDraftState {
  const shared = useContext(Context);
  const [draft, setDraft] = useState<PlayDraft>(NO_DRAFT);
  const [round, setRound] = useState(0);
  if (shared) return shared;
  return {
    draft,
    set: setDraft,
    reset: () => {
      setDraft(NO_DRAFT);
      setRound((n) => n + 1);
    },
    replace: (update) => {
      setDraft(update);
      setRound((n) => n + 1);
    },
    round,
  };
}

/** Where the fields start: each category at the saved budget's amount (a category it holds no
 * line for at its usual month, as the server counts it), else at its usual month; the fixed
 * wants as the saved budget cancels them. */
export interface PlayStart {
  amounts: Record<string, string>;
  cancelled: Record<string, boolean>;
  savedIncome: IncomeChange[];
  savedOneOffs: OneOff[];
  savedEvents: PlannedEvent[];
}

export function playStart(
  fixed: FixedBudgetView | null,
  savedIncome: IncomeChange[],
  savedOneOffs: OneOff[],
  savedEvents: PlannedEvent[] = [],
): PlayStart {
  const saved = fixed?.saved ?? null;
  const amounts: Record<string, string> = {};
  // D658: a budget saved on the retired „Abos & Verträge“ keeps that line; the categories it
  // covers (`covered`) are not sent beside it
  const covered = new Set<string>(saved?.covered ?? []);
  for (const category of fixed?.proposal?.categories ?? []) {
    if (covered.has(category.key)) continue;
    amounts[category.key] = saved?.amounts?.[category.key] ?? category.usual;
  }
  // a saved line the proposal no longer lists stays in the budget a save writes
  for (const [key, value] of Object.entries(saved?.amounts ?? {})) if (!(key in amounts)) amounts[key] = value;
  const cancelled: Record<string, boolean> = {};
  for (const payment of saved?.fixed ?? []) if (payment.cancelled) cancelled[payment.key] = true;
  return { amounts, cancelled, savedIncome, savedOneOffs, savedEvents };
}

export function sameMoney(a: string | null | undefined, b: string | null | undefined): boolean {
  if (a == null || b == null) return a == null && b == null;
  return moneyDifference(a, b) === "0.00";
}

/** The category fields that differ from their start. */
export function changedAmounts(draft: PlayDraft, start: PlayStart): string[] {
  return Object.entries(draft.amounts)
    .filter(([key, value]) => key in start.amounts && !sameMoney(value, start.amounts[key]))
    .map(([key]) => key);
}

/** The fixed wants switched away from their start. */
export function changedCancelled(draft: PlayDraft, start: PlayStart): string[] {
  return Object.entries(draft.cancelled)
    .filter(([key, on]) => on !== (start.cancelled[key] ?? false))
    .map(([key]) => key);
}

/** An event as its fields, unset ones left out (the server's own dump leaves them out too). */
export const eventKey = (e: PlannedEvent) =>
  JSON.stringify(
    Object.entries(e)
      .filter((entry) => entry[1] !== null && entry[1] !== undefined)
      .sort((x, y) => x[0].localeCompare(y[0])),
  );

const oneOffKey = (o: OneOff) => JSON.stringify([o.month, o.amount, o.label ?? null, o.paid_from ?? null, o.source ?? null]);

/** A one-off still being typed (no amount yet) is not sent. */
function complete(oneOff: OneOff): boolean {
  return /^-?\d+(\.\d{1,2})?$/.test(oneOff.amount) && !/^-?0+(\.0+)?$/.test(oneOff.amount);
}

/** How many changes the draft holds: each category field, each fixed want, the income row, each
 * saved income change removed, each one-off added, changed or removed. */
export function draftCount(draft: PlayDraft, start: PlayStart, meanIncome: string | null): number {
  let count = changedAmounts(draft, start).length + changedCancelled(draft, start).length;
  if (incomeRowChange(draft.incomeRow, meanIncome)) count += 1;
  if (draft.income) count += start.savedIncome.length - draft.income.length;
  if (draft.oneOffs) {
    // a one-off still being typed (no amount) is no change yet: it is not sent either
    const was = start.savedOneOffs.map(oneOffKey);
    const now = draft.oneOffs.filter(complete).map(oneOffKey);
    count += now.filter((key) => !was.includes(key)).length + was.filter((key) => !now.includes(key)).length;
  }
  if (draft.events) {
    // §7.25: each event added, changed or removed
    const was = start.savedEvents.map(eventKey);
    const now = draft.events.map(eventKey);
    count += now.filter((key) => !was.includes(key)).length + was.filter((key) => !now.includes(key)).length;
  }
  return count;
}

/** POST /household-play/preview's (and /save's) body for the draft: `amounts` only when a
 * category or a fixed want differs from its start (then every category, the whole budget). */
export function playBody(draft: PlayDraft, start: PlayStart, meanIncome: string | null): PlayDraftBody {
  const budgetMoved = changedAmounts(draft, start).length > 0 || changedCancelled(draft, start).length > 0;
  const typed = incomeRowChange(draft.incomeRow, meanIncome);
  const body: PlayDraftBody = {
    income_changes: withTypedIncome(draft.income ?? start.savedIncome, typed),
    one_offs: (draft.oneOffs ?? start.savedOneOffs).filter(complete),
  };
  if (draft.events) body.events = draft.events;
  if (budgetMoved) {
    const amounts: Record<string, string> = {};
    for (const [key, value] of Object.entries(start.amounts)) amounts[key] = draft.amounts[key] ?? value;
    const cancelled = { ...start.cancelled, ...draft.cancelled };
    body.amounts = amounts as PlayDraftBody["amounts"];
    body.cancelled = Object.entries(cancelled)
      .filter(([, on]) => on)
      .map(([key]) => key);
  }
  return body;
}

/** The empty draft's body: the levers as saved („heute“). */
export function savedBody(start: PlayStart): PlayDraftBody {
  return { income_changes: start.savedIncome, one_offs: start.savedOneOffs };
}

/** The draft with every category field and fixed want at the proposal (D322, §7.17 (d)). */
export function withProposal(draft: PlayDraft, fixed: FixedBudgetView | null): PlayDraft {
  // D658: on a budget saved on the retired „Abos & Verträge“ the categories its line covers stay
  // with that line (they are not in the budget a save writes), so the proposal skips them
  const covered = new Set<string>(fixed?.saved?.covered ?? []);
  const amounts: Record<string, string> = {};
  for (const category of fixed?.proposal?.categories ?? []) if (!covered.has(category.key)) amounts[category.key] = category.amount;
  const cancelled: Record<string, boolean> = {};
  for (const payment of fixed?.proposal?.fixed ?? []) if (payment.budget_class === "want") cancelled[payment.key] = payment.cancelled ?? false;
  return { ...draft, amounts, cancelled };
}

/** Whether every field is at the proposal. */
export function atProposal(draft: PlayDraft, start: PlayStart, fixed: FixedBudgetView | null): boolean {
  const proposal = fixed?.proposal;
  if (!proposal) return true;
  const covered = new Set<string>(fixed?.saved?.covered ?? []);
  const amountsMatch = (proposal.categories ?? [])
    .filter((c) => !covered.has(c.key))
    .every((c) => sameMoney(draft.amounts[c.key] ?? start.amounts[c.key], c.amount));
  const fixedMatch = (proposal.fixed ?? [])
    .filter((f) => f.budget_class === "want")
    .every((f) => (draft.cancelled[f.key] ?? start.cancelled[f.key] ?? false) === (f.cancelled ?? false));
  return amountsMatch && fixedMatch;
}

/** `value` moved by `cents` (a stepper's press), never below 0; input, not a figure. */
export function stepMoney(value: string, cents: number): string {
  const match = /^(\d+)(?:\.(\d{1,2}))?$/.exec(value.trim());
  if (!match) return value;
  const now = Number(match[1]) * 100 + Number((match[2] ?? "").padEnd(2, "0"));
  const next = Math.max(0, now + cents);
  return `${Math.floor(next / 100)}.${String(next % 100).padStart(2, "0")}`;
}
