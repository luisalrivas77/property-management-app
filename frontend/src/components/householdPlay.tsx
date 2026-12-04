"use client";

// Haushalt › Durchspielen (phase 10 §7.10 (a), D299; redesign §7.14, mockup 33e version 23; the
// fixed budget §7.15 (g), D326): a change tried before it is made. The main card is the month the
// goal is reached with the changes (and how much earlier or later than today); „Eure Änderungen“
// lists each change as its own row with its own months, each opening its panel; „Was das bewirkt“
// sets today against the changes (saved a month, savings rate, reserve target, net worth at a
// year end), each row opening its calculation; „Als Budget übernehmen“ keeps the changes and
// writes the fixed budget from them (§7.15 ruling 2: this is how a household sets its own
// budget). With nothing changed, four starting points; once a budget is kept, the main card says
// so and the kept lines stay listed, each one changed or taken back in its panel.
//
// The draft is held as changes on the saved levers (playDraft.ts) in the provider, so it survives
// a switch to another Haushalt tab. „Was das bewirkt“ reads POST /household-plan/preview and POST
// /household-goal/preview for the draft, asked 600 ms after the last keystroke. Every figure is
// the server's (D269); this file formats them and builds the levers from what a member typed. The
// panels are in householdPlayPanels.tsx.
import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import { useT } from "@/i18n";
import { goalText } from "@/i18n/goal";
import { lineLabel, planning } from "@/i18n/planning";
import { playText } from "@/i18n/play";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { type Resolutions, useBudgetWrite } from "./budgetCollision";
import { DetailLayout, type Detail, useDetail } from "./DetailPanel";
import { todayIso } from "./format";
import { fillLevers, type HouseholdLevers, type HouseholdPlan } from "./healthShared";
import { goalTargetText, type HouseholdGoal, loadGoal } from "./householdGoal";
import { type PlanReady, surplusRow, TooFewMonths, usePlan } from "./householdPlan";
import { PlayPanels } from "./householdPlayPanels";
import {
  Button,
  Buttons,
  Card,
  CardHead,
  Chip,
  Dot,
  Fold,
  Footnotes,
  LinkRow,
  MainCard,
  type Tone,
  useKitFormat,
} from "./kit";
import { ALLOCATION_CATEGORY } from "./labels";
import { usePlanFormat } from "./planFormat";
import {
  applyPlay,
  type EffectPeriod,
  effectPeriods,
  fromLevers,
  incomeRowChange,
  mergePeriods,
  moneyDifference,
  monthAfter,
  monthsBetween,
  type PlayChanges,
  playCount,
} from "./playDraft";
import { Loading } from "./ui";

import "./householdPlay.css";

type AllocationCategory = components["schemas"]["AllocationCategory"];
type BudgetLine = components["schemas"]["BudgetLine"];
type FixedBudgetView = components["schemas"]["FixedBudgetView"];
type SpendingChange = components["schemas"]["SpendingChange"];
type PlayedChange = components["schemas"]["PlayedChange"];
export type PlayEffects = components["schemas"]["PlayEffects"];

/** The kind of panel ids this tab opens (`#d-spiel-…`). */
export const PLAY_DETAIL = "spiel";

const DEBOUNCE_MS = 600;
/** Rule 10 of „Chosen so far“: a list of more than 5 rows shows its first 4. */
export const FOLD_AT = 5;
const FOLD_SHOWN = 4;

/** Haushalt › Durchspielen inside a `PlanProvider` that lays out no panel (page.tsx). */
export function HouseholdPlayTab() {
  const { state, ready, panel } = usePlan();
  if (ready) return <Play ready={ready} planPanel={panel} />;
  return (
    <DetailLayout panel={panel}>
      <Loading state={state}>{(loaded) => <TooFewMonths data={loaded} onChanged={state.reload} />}</Loading>
    </DetailLayout>
  );
}

// --- the preview -----------------------------------------------------------------------------

export interface PlayPreview {
  plan: HouseholdPlan;
  goal: HouseholdGoal | null;
  pending: boolean;
  error: unknown;
}

/** Both previews for the draft's levers, asked together a moment after the last keystroke; an
 * answer that arrives after a newer request was sent is dropped, and the last good answer stays
 * on screen while the next one is computed („rechnet …“). Nothing is stored. */
function usePlayPreview(saved: HouseholdPlan, savedGoal: HouseholdGoal | null, levers: HouseholdLevers, idle: boolean): PlayPreview {
  const key = JSON.stringify(levers);
  const withGoal = levers.goal != null;
  const [result, setResult] = useState<{ key: string; plan: HouseholdPlan; goal: HouseholdGoal | null } | null>(null);
  const [error, setError] = useState<{ key: string; error: unknown } | null>(null);
  const latest = useRef(0);

  useEffect(() => {
    if (idle) return;
    const body = { levers: JSON.parse(key) as HouseholdLevers, scenario_id: saved.scenario_id ?? null };
    const id = latest.current + 1;
    latest.current = id;
    const timer = window.setTimeout(() => {
      Promise.all([
        ok(api.POST("/api/household-plan/preview", { body })),
        withGoal ? ok(api.POST("/api/household-goal/preview", { body })) : Promise.resolve(null),
      ]).then(
        ([plan, goal]) => {
          if (id !== latest.current) return;
          setResult({ key, plan, goal });
          setError(null);
        },
        (caught: unknown) => {
          if (id === latest.current) setError({ key, error: caught });
        },
      );
    }, DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [key, idle, saved, withGoal]);

  if (idle) return { plan: saved, goal: savedGoal, pending: false, error: null };
  const failed = error?.key === key ? error.error : null;
  return {
    plan: result?.plan ?? saved,
    goal: result ? result.goal : savedGoal,
    pending: result?.key !== key && failed == null,
    error: failed,
  };
}

/** POST /household-plan/play-effects for the draft (the saved levers with nothing changed): the
 * budget after „Als Budget übernehmen“, the reserve's dip, the year ends' split, the save date
 * and the kept lines' months, all the server's (D269). Asked with the previews; while the next
 * answer is computed only the save date and the kept lines stay; a failure shows nothing extra
 * (the previews say it). */
function usePlayEffects(saved: HouseholdPlan, levers: HouseholdLevers): PlayEffects | null {
  const key = JSON.stringify(levers);
  const [result, setResult] = useState<{ key: string; saved: HouseholdPlan; effects: PlayEffects } | null>(null);
  const latest = useRef(0);
  useEffect(() => {
    const body = { levers: JSON.parse(key) as HouseholdLevers, scenario_id: saved.scenario_id ?? null };
    const id = latest.current + 1;
    latest.current = id;
    const timer = window.setTimeout(() => {
      ok(api.POST("/api/household-plan/play-effects", { body })).then(
        (effects) => id === latest.current && setResult({ key, saved, effects }),
        () => id === latest.current && setResult(null),
      );
    }, DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [key, saved]);
  if (result?.saved !== saved) return null;
  if (result.key === key) return result.effects;
  // An answer for another draft: the save date and the kept lines hold, the rest waits.
  return { ...result.effects, budget: null, reserve_dip: null, year_ends: [] };
}

/** "2026-11-29T10:00:00Z" → the day in Berlin, "2026-11-29". */
export function berlinDay(moment: string): string {
  return new Date(moment).toLocaleDateString("sv-SE", { timeZone: "Europe/Berlin" });
}

// --- reading the server's figures ------------------------------------------------------------

export function segmentAt(plan: HouseholdPlan, month: string) {
  const rates = plan.spending_play?.rates ?? [];
  return rates.find((segment) => segment.from_month <= month && month <= segment.to_month) ?? rates.at(-1) ?? null;
}

function segmentStarts(plan: HouseholdPlan): string[] {
  return (plan.spending_play?.rates ?? []).map((segment) => segment.from_month);
}

export function reserveReached(plan: HouseholdPlan) {
  return (plan.paths ?? []).find((path) => path.key === "as_is")?.reached ?? null;
}

export function goalReached(goal: HouseholdGoal | null) {
  if (!goal?.goal) return null;
  return goal.choice?.spending ? (goal.reached_with_budget ?? null) : (goal.reached ?? null);
}

/** The projection's 31 December of `year`, else its last point. */
export function pointAt(plan: HouseholdPlan, year: string | null) {
  const points = plan.projection?.points ?? [];
  return (year ? points.find((point) => point.on.startsWith(year)) : undefined) ?? points.at(-1) ?? null;
}

/** The change the play holds for a code (a group's own code on the group row). */
export function playedOf(plan: HouseholdPlan, code: string): PlayedChange | undefined {
  for (const group of plan.spending_play?.groups ?? []) {
    if (group.code === code && group.changes?.length) return group.changes[0];
    for (const row of group.rows) if (row.code === code && row.changes?.length) return row.changes[0];
  }
  return undefined;
}

export function categoryName(code: string): string {
  return ALLOCATION_CATEGORY[code as AllocationCategory] ?? code;
}

/** The effect month when the draft holds no row with months: the latest start among the draft's
 * rows, else the first month after the newest closed one. */
function effectMonth(changes: PlayChanges, first: string): string {
  const starts = [
    ...Object.values(changes.spending).flatMap((change) => (change ? [change.from_month] : [])),
    ...(changes.incomeRow ? [changes.incomeRow.from] : []),
  ];
  return starts.reduce((latest, month) => (month > latest ? month : latest), first);
}

// --- the model the cards and the panels share ------------------------------------------------

/** One row of „Eure Änderungen“ (or of the kept lines): its label, its figure, a grey line and
 * the panel it opens. */
export interface ChangeRow {
  key: string;
  label: string;
  figure: string;
  sub: string;
  panel: string;
  tone?: Tone;
  /** A flag (over plan): never folded (rule 10). */
  flagged?: boolean;
}

/** One line of an effect: its months (none for a single figure), today's figure and the one
 * with the changes. */
export interface EffectLine {
  period: string | null;
  today: string;
  with: string;
}

export interface PlayModel {
  ready: PlanReady;
  /** The saved plan and its levers; `levers` the saved ones with the draft applied. */
  plan: HouseholdPlan;
  saved: HouseholdLevers;
  levers: HouseholdLevers;
  meanIncome: string | null;
  count: number;
  firstMonth: string;
  futureMonths: string[];
  windowMonths: string[];
  preview: PlayPreview;
  /** POST /household-plan/play-effects for the draft; null until it answers. */
  effects: PlayEffects | null;
  savedGoal: HouseholdGoal | null;
  fixed: FixedBudgetView | null;
  /** The month the effect rows read and the stretches they split into. */
  month: string;
  periods: EffectPeriod[];
  draftRows: ChangeRow[];
  keptRows: ChangeRow[];
  setLevers: (update: (previous: HouseholdLevers) => HouseholdLevers) => void;
  invalid: boolean;
  setInvalid: (invalid: boolean) => void;
  lineOf: (key: string) => BudgetLine | null;
  classOf: (code: string) => "need" | "want";
  meanOf: (code: string) => string | null;
  /** The year „Ende …“ reads: the goal's due year, else the projection's last. */
  endYear: string | null;
  /** „Gespart/Monat“ and „Sparquote“ per stretch of months (one line without stretches). */
  linesOf: (read: (plan: HouseholdPlan, month: string) => string) => EffectLine[];
  /** „Apr. 2031“; „nicht im Zeitraum“ without a month. */
  monthYear: (month: string | null | undefined) => string;
  goalTarget: string | null;
  adopt: AdoptState;
  saveLine: (key: string, amount: string) => Promise<boolean>;
  lineError: unknown;
  lineBusy: boolean;
  detail: Detail;
}

export interface AdoptState {
  confirm: () => Promise<void>;
  busy: boolean;
  error: unknown;
  /** The changes are kept, the budget not yet written (a failed adopt): „Übernehmen“ retries the
   * budget only. */
  pending: boolean;
  /** The kept levers hold a lasting spending change, so the budget is written. */
  folds: boolean;
  /** What the panel showed when „Übernehmen“ was pressed, shown on behind the collision dialog
   * and after a failed budget write (the kept draft is no longer a draft by then). */
  shown: AdoptView | null;
}

export interface AdoptView {
  count: number;
  plan: HouseholdPlan;
  savedGoal: HouseholdGoal | null;
  levers: HouseholdLevers;
  preview: PlayPreview;
  effects: PlayEffects | null;
  changes: PlayChanges;
  /** The month „Plan ab …“ reads. */
  month: string;
}

/** A category's mean from the saved plan's play. */
function meansOf(plan: HouseholdPlan): Map<string, string> {
  const means = new Map<string, string>();
  for (const group of plan.spending_play?.groups ?? []) {
    if (group.code) means.set(group.code, group.mean);
    for (const row of group.rows) means.set(row.code, row.mean);
  }
  return means;
}

function usePlayModel(ready: PlanReady, detail: Detail): { model: PlayModel; dialog: ReactNode } {
  const t = useT(playText);
  const g = useT(goalText);
  const f = usePlanFormat();
  const kf = useKitFormat();
  const { data, play } = ready;
  const plan = data.plan;
  const saved = fillLevers(plan.levers);
  const meanIncome = surplusRow(plan, "mean_income")?.amount ?? null;
  const levers = applyPlay(saved, play.changes, meanIncome);
  const count = playCount(saved, play.changes, meanIncome);
  const futureMonths = (plan.months ?? []).map((m) => m.month);
  const firstMonth = futureMonths[0] ?? (plan.newest_closed ? monthAfter(plan.newest_closed) : todayIso().slice(0, 7));
  const windowMonths = data.health.window.months ?? [];
  const [invalid, setInvalid] = useState(false);

  // The saved goal (GET /household-goal) and the fixed budget (GET /household-budget/fixed),
  // read again with the plan.
  const [savedGoal, setSavedGoal] = useState<HouseholdGoal | null>(null);
  const [fixed, setFixed] = useState<FixedBudgetView | null>(null);
  useEffect(() => {
    let cancelled = false;
    loadGoal().then(
      (goal) => !cancelled && setSavedGoal(goal),
      () => !cancelled && setSavedGoal(null),
    );
    ok(api.GET("/api/household-budget/fixed")).then(
      (view) => !cancelled && setFixed(view),
      () => !cancelled && setFixed(null),
    );
    return () => {
      cancelled = true;
    };
  }, [plan]);

  // The goal counts spending changes only with a spending choice (§7.9 (d)); the draft's own
  // spending is the household's own choice, as keeping it stores it.
  const spendingMoved = Object.keys(play.changes.spending).length > 0;
  const choice = saved.goal_choice ?? null;
  const previewLevers: HouseholdLevers =
    spendingMoved && choice?.spending !== "own"
      ? { ...levers, goal_choice: { ...(choice ?? {}), spending: "own", spending_chosen_on: todayIso() } }
      : levers;
  const preview = usePlayPreview(plan, savedGoal, previewLevers, count === 0);
  const effects = usePlayEffects(plan, count === 0 ? saved : previewLevers);

  const setLevers = (update: (previous: HouseholdLevers) => HouseholdLevers) =>
    play.set((previous) => {
      const after = update(applyPlay(saved, previous, meanIncome));
      return fromLevers(saved, previous, { ...after, spending_changes: backToToday(after.spending_changes ?? [], plan) });
    });

  const lineOf = (key: string) => (data.budget.lines ?? []).find((line) => line.key === key) ?? null;
  const classOf = (code: string): "need" | "want" =>
    (lineOf("need")?.codes ?? []).some((c) => c.category === code) ? "need" : "want";
  const means = meansOf(plan);
  const meanOf = (code: string) => means.get(code) ?? null;
  const monthYear = (month: string | null | undefined) => (month ? `${kf.shortMonth(month)} ${month.slice(0, 4)}` : t.notReached);
  const goalTarget = savedGoal?.goal ? goalTargetText(g, f, savedGoal.goal) : null;
  const endYear = savedGoal?.goal?.due_month?.slice(0, 4) ?? plan.projection?.points?.at(-1)?.on.slice(0, 4) ?? null;

  // „Gespart/Monat“ and „Sparquote“ per stretch of months: a line wherever a changed row starts
  // or ends (or a figure of the server's stretches moves), each read at its first month.
  const periods = effectPeriods(play.changes, firstMonth, plan.spending_play?.rates?.at(-1)?.to_month ?? null, [
    ...segmentStarts(plan),
    ...segmentStarts(preview.plan),
  ]);
  const month = effectMonth(play.changes, firstMonth);
  const periodText = (period: EffectPeriod) =>
    period.to === null
      ? t.effectPeriodFrom(f.month(period.from))
      : period.from === period.to
        ? f.month(period.from)
        : f.monthRange([period.from, period.to]);
  const linesOf = (read: (p: HouseholdPlan, m: string) => string): EffectLine[] => {
    if (periods.length === 0) return [{ period: null, today: read(plan, month), with: read(preview.plan, month) }];
    return mergePeriods(periods, (period) => ({ today: read(plan, period.from), with: read(preview.plan, period.from) })).map(
      ({ period, value }) => ({ period: periodText(period), ...value }),
    );
  };

  // The draft's rows (Eure Änderungen).
  const changeSub = (change: SpendingChange) => {
    const mean = meanOf(change.code);
    const months = [t.fromShort(kf.shortMonth(change.from_month)), ...(change.to_month ? [t.untilShort(monthYear(change.to_month))] : [])];
    return [...(mean ? [t.insteadOf(kf.euro(mean))] : []), ...months].join(" · ");
  };
  const changeFigure = (change: SpendingChange) =>
    change.monthly != null ? kf.euro(change.monthly) : t.percentOfMean(f.percentValue(String(Number(change.percent ?? 0) * 100)));
  const draftRows: ChangeRow[] = [];
  for (const [code, change] of Object.entries(play.changes.spending)) {
    const tone: Tone = classOf(code) === "need" ? "cn" : "cw";
    if (change === null) {
      draftRows.push({ key: `s-${code}`, label: categoryName(code), figure: kf.euro(meanOf(code)), sub: t.backToMean, panel: classOf(code), tone });
    } else {
      draftRows.push({ key: `s-${code}`, label: categoryName(code), figure: changeFigure(change), sub: changeSub(change), panel: classOf(code), tone });
    }
  }
  const row = play.changes.incomeRow;
  if (row && incomeRowChange(row, meanIncome)) {
    const months = [t.fromShort(kf.shortMonth(row.from)), ...(row.to ? [t.untilShort(monthYear(row.to))] : [])];
    draftRows.push({
      key: "income",
      label: t.incomeLabel,
      figure: kf.euro(row.monthly),
      sub: [...(meanIncome ? [t.insteadOf(kf.euro(meanIncome))] : []), ...months].join(" · "),
      panel: "einkommen",
      tone: "up",
    });
  }
  if (play.changes.income) {
    draftRows.push({ key: "income-removed", label: t.incomeLabel, figure: "–", sub: t.incomeRemoved, panel: "einkommen", tone: "up" });
  }
  if (play.changes.oneOffs) {
    const was = (saved.one_offs ?? []).map((o) => JSON.stringify(o));
    const now = play.changes.oneOffs.map((o) => JSON.stringify(o));
    play.changes.oneOffs.forEach((oneOff, index) => {
      if (was.includes(now[index] ?? "")) return;
      draftRows.push({
        key: `o-${index}`,
        label: oneOff.amount.startsWith("-") ? t.oneOffSpend : t.oneOffIncome,
        figure: kf.euro(oneOff.amount.replace(/^-/, "")),
        sub: monthYear(oneOff.month),
        panel: "einmalig",
        tone: "co",
      });
    });
    if (was.some((o) => !now.includes(o))) {
      draftRows.push({ key: "o-removed", label: t.oneOffRemoved, figure: "–", sub: t.incomeRemoved, panel: "einmalig", tone: "co" });
    }
  }

  // The kept rows: the saved budget's lines that differ from the usual month (§7.15 (g)) and
  // the saved what-ifs (spending changes, income changes, one-offs).
  const keptRows: ChangeRow[] = [];
  const budget = fixed?.saved ?? null;
  if (budget) {
    const usual = new Map((fixed?.proposal?.categories ?? []).map((c) => [c.key as string, c.usual]));
    const held = new Map((effects?.kept_lines ?? []).map((line) => [line.key as string, line]));
    for (const [key, amount] of Object.entries(budget.amounts ?? {})) {
      const before = usual.get(key);
      if (before === undefined || moneyDifference(amount, before) === "0.00") continue;
      // 33e frame 5b: once months have closed since the budget's first month, how often it held
      const months = held.get(key);
      const over = months != null && months.months > 0 && months.over > 0;
      keptRows.push({
        key: `b-${key}`,
        label: categoryName(key),
        figure: kf.euro(amount),
        sub:
          months != null && months.months > 0
            ? over
              ? t.lineOver(months.over, months.months)
              : t.lineHeld(months.months, months.months)
            : [t.insteadOf(kf.euro(before)), t.sinceShort(kf.shortMonth(budget.from_month))].join(" · "),
        panel: `zeile-${key}`,
        tone: over ? "warn" : classOf(key) === "need" ? "cn" : "cw",
        flagged: over,
      });
    }
  }
  for (const change of saved.spending_changes ?? []) {
    keptRows.push({
      key: `ks-${change.code}`,
      label: categoryName(change.code),
      figure: changeFigure(change),
      sub: changeSub(change),
      panel: classOf(change.code),
      tone: classOf(change.code) === "need" ? "cn" : "cw",
    });
  }
  (saved.income_changes ?? []).forEach((change, index) => {
    keptRows.push({
      key: `ki-${index}`,
      label: t.incomeLabel,
      figure: kf.signedEuro(change.monthly_net),
      sub: [t.fromShort(kf.shortMonth(change.from_month)), ...(change.to_month ? [t.untilShort(monthYear(change.to_month))] : [])].join(" · "),
      panel: "einkommen",
      tone: "up",
    });
  });
  (saved.one_offs ?? []).forEach((oneOff, index) => {
    keptRows.push({
      key: `ko-${index}`,
      label: oneOff.amount.startsWith("-") ? t.oneOffSpend : t.oneOffIncome,
      figure: kf.euro(oneOff.amount.replace(/^-/, "")),
      sub: monthYear(oneOff.month),
      panel: "einmalig",
      tone: "co",
    });
  });

  // „Als Budget übernehmen“ (§7.15 (g), ruling 2): the draft kept as the new default scenario
  // (POST /household-scenarios), then its lasting spending changes folded into the fixed budget
  // (POST /household-budget/fixed/adopt-changes). A draft with no lasting spending change (a
  // one-off, an income change, a change with an end) is kept only: the server has nothing to
  // fold. A collision asks „Welcher Betrag gilt?“ and sends the write again with its answers.
  const budgetWrite = useBudgetWrite<unknown>();
  const [adoptBusy, setAdoptBusy] = useState(false);
  const [adoptError, setAdoptError] = useState<unknown>(null);
  const [adoptPending, setAdoptPending] = useState(false);
  const [adoptShown, setAdoptShown] = useState<AdoptView | null>(null);
  const folds = adoptPending || (levers.spending_changes ?? []).some((change) => change.to_month == null);
  const reload = ready.onChanged;
  const confirm = useCallback(async () => {
    setAdoptBusy(true);
    setAdoptError(null);
    if (!adoptPending) setAdoptShown({ count, plan, savedGoal, levers, preview, effects, changes: play.changes, month: periods[0]?.from ?? month });
    try {
      if (!adoptPending) {
        const kept = await play.keep();
        if (!kept) {
          setAdoptShown(null);
          return;
        }
      }
      if (!folds) {
        setAdoptShown(null);
        detail.close();
        return;
      }
      const write = (resolutions?: Resolutions) =>
        ok(
          api.POST(
            "/api/household-budget/fixed/adopt-changes",
            // The route takes no body today; the answers ride along should it ever ask.
            (resolutions ? { body: { resolutions } } : {}) as never,
          ),
        );
      try {
        const answer = await budgetWrite.run(write);
        if (answer === null) {
          setAdoptPending(true);
          return;
        }
        setAdoptPending(false);
        setAdoptShown(null);
        reload();
        detail.close();
      } catch (caught) {
        setAdoptPending(true);
        setAdoptError(caught);
      }
    } finally {
      setAdoptBusy(false);
    }
  }, [adoptPending, folds, play, budgetWrite, reload, detail, count, plan, savedGoal, levers, preview, effects, periods, month]);

  // A kept budget line changed or taken back in its panel: POST /household-budget/fixed with the
  // saved amounts and this one line changed, from the running month (the server's default).
  const [lineBusy, setLineBusy] = useState(false);
  const [lineError, setLineError] = useState<unknown>(null);
  const saveLine = async (key: string, amount: string): Promise<boolean> => {
    if (!budget) return false;
    setLineBusy(true);
    setLineError(null);
    const amounts = { ...(budget.amounts ?? {}), [key]: amount } as Record<AllocationCategory, string>;
    const cancelled = (budget.fixed ?? []).filter((payment) => payment.cancelled).map((payment) => payment.key);
    try {
      const answer = await budgetWrite.run((resolutions) =>
        ok(api.POST("/api/household-budget/fixed", { body: { amounts, cancelled, ...(resolutions ? { resolutions } : {}) } })),
      );
      if (answer === null) return false;
      reload();
      return true;
    } catch (caught) {
      setLineError(caught);
      return false;
    } finally {
      setLineBusy(false);
    }
  };

  return {
    model: {
      ready,
      plan,
      saved,
      levers,
      meanIncome,
      count,
      firstMonth,
      futureMonths,
      windowMonths,
      preview,
      effects,
      savedGoal,
      fixed,
      month,
      periods,
      draftRows,
      keptRows,
      setLevers,
      invalid,
      setInvalid,
      lineOf,
      classOf,
      meanOf,
      endYear,
      linesOf,
      monthYear,
      goalTarget,
      adopt: { confirm, busy: adoptBusy || play.busy, error: adoptError ?? play.error, pending: adoptPending, folds, shown: adoptShown },
      saveLine,
      lineError,
      lineBusy,
      detail,
    },
    dialog: budgetWrite.dialog,
  };
}

/** A code typed back to its mean, in euros and with no end, is no change (§7.10 (a) 3). */
function backToToday(changes: SpendingChange[], plan: HouseholdPlan) {
  const means = meansOf(plan);
  return changes.filter((change) => {
    const mean = means.get(change.code);
    if (mean === undefined || change.monthly == null || change.to_month) return true;
    return moneyDifference(change.monthly, mean) !== "0.00";
  });
}

// --- the tab ---------------------------------------------------------------------------------

function Play({ ready, planPanel }: { ready: PlanReady; planPanel: ReactNode }) {
  const detail = useDetail(PLAY_DETAIL);
  const { model, dialog } = usePlayModel(ready, detail);
  const panel = detail.id ? <PlayPanels key={`${ready.epoch}-${ready.play.round}`} id={detail.id} model={model} /> : null;
  return (
    <DetailLayout panel={panel ?? planPanel}>
      <div className="stack planning play" key={`${ready.epoch}-${ready.play.round}`}>
        <PlayScreen model={model} />
      </div>
      {dialog}
    </DetailLayout>
  );
}

function PlayScreen({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const { count, draftRows, keptRows, detail, ready } = model;
  const kept = count === 0 && keptRows.length > 0;
  const rows = count > 0 ? draftRows : keptRows;
  // 33e frame 17: the goal across, the changes and the buttons on the left, what they do beside
  // them; on the phone one column in the order of frame 1 (the buttons last).
  return (
    <div className="play-cols">
      <div className="play-a-main">
        <GoalCard model={model} />
      </div>
      <div className="play-a-changes">
        {count === 0 && !kept ? <StartCard model={model} /> : <ChangesCard model={model} rows={rows} />}
        {kept ? (
          <Card variant="top" tone="accent" link={detail.linkProps("gespeichert")} className="play-saved">
            <CardHead icon="S" more>
              {t.savedTitle(keptRows.length)}
            </CardHead>
            <span className="k-one">{t.savedSub}</span>
          </Card>
        ) : null}
      </div>
      {count > 0 ? (
        <div className="play-a-effects">
          <EffectsCard model={model} />
        </div>
      ) : null}
      {count > 0 ? (
        <div className="play-a-actions">
          <Buttons>
            <Button secondary disabled={ready.play.busy} onClick={ready.play.reset}>
              {t.reset}
            </Button>
            <Button onClick={() => detail.open("uebernehmen")} disabled={model.invalid}>
              {t.adopt}
            </Button>
          </Buttons>
        </div>
      ) : null}
      {ready.play.error != null && detail.id !== "uebernehmen" ? <ErrorNotice error={ready.play.error} /> : null}
    </div>
  );
}

/** G, the main card (frames 1–5): the month the goal is reached, today or with the changes;
 * once a budget is kept, since when and its total and planned saving. */
function GoalCard({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const { savedGoal, preview, count, fixed, detail, goalTarget, monthYear, effects } = model;
  const today = goalReached(savedGoal);
  const withChanges = goalReached(preview.goal);
  const budget = fixed?.saved ?? null;
  const kept = count === 0 && budget != null;
  const changed = count > 0 || kept;
  // 33e frame 5: „am 29. Nov.“ the day it was saved, „seit 29. Nov.“ once a month has closed
  // since (frame 5b); the budget's first month while the date is not read
  const savedOn = effects?.budget_saved_at ? kf.shortDay(berlinDay(effects.budget_saved_at)) : null;
  const closed = (effects?.kept_lines ?? []).some((line) => line.months > 0);
  const when = savedOn ? (closed ? t.sinceShort(savedOn) : t.onDay(savedOn)) : budget ? t.sinceShort(monthYear(budget.from_month)) : "";
  let chip: ReactNode = null;
  let later = false;
  let sub: ReactNode;
  let number: string;
  if (savedGoal?.goal && goalTarget) {
    number = monthYear(count > 0 ? withChanges : today);
    if (count > 0) {
      if (today && withChanges) {
        const moved = monthsBetween(withChanges, today);
        later = moved < 0;
        chip = (
          <Chip tone={moved < 0 ? "warn" : "up"}>{moved > 0 ? t.monthsEarlier(moved) : moved < 0 ? t.monthsLater(-moved) : t.sameMonth}</Chip>
        );
      }
      sub = t.goalReachedTodayAt(goalTarget, monthYear(today));
    } else if (kept) {
      chip = <Chip tone="up">{t.adopted}</Chip>;
      sub = t.adoptedSub(when, kf.euro(fixed?.sides?.saved?.total ?? budget.total), kf.euro(fixed?.sides?.saved?.saving ?? budget.saving_at_save));
    } else {
      sub = t.goalReachedWithToday(goalTarget, kf.euro(savedGoal.heute));
    }
  } else {
    const first = model.linesOf((plan, month) => kf.euro(segmentAt(plan, month)?.investable))[0];
    number = count > 0 ? (first?.with ?? "–") : (first?.today ?? "–");
    sub = kept
      ? t.adoptedSub(when, kf.euro(fixed?.sides?.saved?.total ?? budget.total), kf.euro(fixed?.sides?.saved?.saving ?? budget.saving_at_save))
      : t.noGoalSub(first?.today ?? "–");
    if (kept) chip = <Chip tone="up">{t.adopted}</Chip>;
  }
  return (
    <MainCard
      icon="G"
      title={changed ? t.mainWith : t.mainAsNow}
      number={number}
      chips={chip}
      sub={sub}
      tone={later ? "warn" : "accent"}
      link={detail.linkProps("ziel")}
      className="play-main"
    />
  );
}

/** The four starting points (frame 2), on the page with nothing changed and in „Etwas ändern“. */
export function StartRows({ model, link }: { model: PlayModel; link: (id: string) => { href: string } }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const p = useT(planning);
  const oneOffs = (model.saved.one_offs ?? []).length;
  return (
    <div className="k-rows">
      <LinkRow link={link("einkommen")} lead={<Dot tone="up" />} label={t.startIncome} sub={t.startIncomeSub} figure={kf.euro(model.meanIncome)} />
      <LinkRow link={link("need")} lead={<Dot tone="cn" />} label={lineLabel(p, "need")} sub={t.startClassSub} figure={kf.euro(model.lineOf("need")?.monthly)} />
      <LinkRow link={link("want")} lead={<Dot tone="cw" />} label={lineLabel(p, "want")} sub={t.startClassSub} figure={kf.euro(model.lineOf("want")?.monthly)} />
      <LinkRow
        link={link("einmalig")}
        lead={<Dot tone="co" />}
        label={t.startOneOff}
        sub={t.startOneOffSub}
        figure={oneOffs > 0 ? t.oneOffCount(oneOffs) : kf.euro("0")}
      />
    </div>
  );
}

function StartCard({ model }: { model: PlayModel }) {
  const t = useT(playText);
  return (
    <Card variant="top" tone="accent" label={t.startTitle}>
      <CardHead icon="?">{t.startTitle}</CardHead>
      <StartRows model={model} link={model.detail.linkProps} />
    </Card>
  );
}

/** Rows of „Eure Änderungen“, folded past five (rule 10); flagged rows never fold. */
export function ChangeRows({ rows, link }: { rows: ChangeRow[]; link: (id: string) => { href: string } }) {
  const t = useT(playText);
  const row = (item: ChangeRow) => (
    <LinkRow key={item.key} link={link(item.panel)} lead={<Dot tone={item.tone} />} label={item.label} sub={item.sub} figure={item.figure} />
  );
  if (rows.length <= FOLD_AT) return <div className="k-rows">{rows.map(row)}</div>;
  const flagged = rows.filter((item) => item.flagged);
  const plain = rows.filter((item) => !item.flagged);
  const shown = Math.max(0, FOLD_SHOWN - flagged.length);
  return (
    <div className="k-rows">
      <Fold openLabel={t.allChanges(rows.length)} closeLabel={t.fewer} more={plain.slice(shown).map(row)}>
        {[...flagged, ...plain.slice(0, shown)].map(row)}
      </Fold>
    </div>
  );
}

/** Ä, „Eure Änderungen“ (frames 1, 3, 4, 5): each change as its own row, „+ Etwas ändern“. */
function ChangesCard({ model, rows }: { model: PlayModel; rows: ChangeRow[] }) {
  const t = useT(playText);
  const { detail, count } = model;
  return (
    <Card variant="top" tone="accent" label={t.changesTitle} className="play-changes">
      <CardHead icon="Ä" aside={<span className="play-count">{count > 0 ? count : rows.length}</span>}>
        {t.changesTitle}
      </CardHead>
      <ChangeRows rows={rows} link={detail.linkProps} />
      {count > 0 ? (
        <a {...detail.linkProps("etwas")} className="k-row play-more">
          <span className="k-label">
            <span>{t.somethingElse}</span>
          </span>
          <span className="k-more" aria-hidden="true">
            ›
          </span>
        </a>
      ) : null}
    </Card>
  );
}

/** W, „Was das bewirkt“ (frame 1): today against the changes, each row opening its panel. */
function EffectsCard({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const f = usePlanFormat();
  const { plan, preview, detail, endYear, effects } = model;
  const dip = effects?.reserve_dip ?? null;
  const saving = model.linesOf((p, m) => kf.euro(segmentAt(p, m)?.investable))[0];
  const rate = model.linesOf((p, m) => f.ratio(segmentAt(p, m)?.rate))[0];
  const endToday = pointAt(plan, endYear);
  // The months only when the changes start later than the coming month or end (frame 1 names none).
  const first = model.periods[0];
  const showPeriod = first != null && (first.from !== model.firstMonth || first.to != null);
  const endWith = pointAt(preview.plan, endYear);
  const rows: { key: string; panel: string; label: string; line: EffectLine | undefined }[] = [
    { key: "investable", panel: "gespart", label: t.effSaved, line: saving },
    { key: "rate", panel: "quote", label: t.effRate, line: rate },
    // 33e frame 3: with a one-off, how low the reserve goes (¹ when, and when it is full again)
    dip
      ? {
          key: "reserve",
          panel: "einmalig",
          label: `${t.effReserveNow}¹`,
          line: { period: null, today: kf.euro(dip.start), with: kf.euro(dip.low) },
        }
      : {
          key: "reserve",
          panel: "reserve",
          label: t.effReserve,
          line: { period: null, today: kf.euro(plan.reserve?.target), with: kf.euro(preview.plan.reserve?.target) },
        },
    {
      key: "net-worth",
      panel: "vermoegen",
      label: t.effEnd(endWith?.on.slice(0, 4) ?? endYear ?? ""),
      line: { period: null, today: kf.euro(endToday?.total), with: kf.euro(endWith?.total) },
    },
  ];
  return (
    <Card variant="top" tone="go" label={t.effectsTitle} className="play-effects">
      <CardHead icon="W" aside={preview.pending ? <span role="status">{t.pendingNote}</span> : undefined}>
        {t.effectsTitle}
      </CardHead>
      <div className="k-rows" aria-busy={preview.pending}>
        {rows.map((item) => (
          <a key={item.key} {...detail.linkProps(item.panel)} className="k-row play-effect" data-effect={item.key}>
            <span className="k-label">
              <span>
                {item.label}
                <span className="k-sub">
                  {t.todayIs} <span data-testid="effect-today">{item.line?.today ?? "–"}</span>
                  {item.line?.period && showPeriod ? <span className="play-period"> · {item.line.period}</span> : null}
                </span>
              </span>
            </span>
            <span className={`k-fig${preview.pending ? " play-pending" : ""}`} data-testid="effect-with">
              {item.line?.with ?? "–"}
            </span>
            <span className="k-more" aria-hidden="true">
              ›
            </span>
          </a>
        ))}
      </div>
      {dip ? <Footnotes notes={[{ text: t.dipNote(model.monthYear(dip.month), model.monthYear(dip.full_again)) }]} /> : null}
      {preview.error != null ? <ErrorNotice error={preview.error} /> : null}
    </Card>
  );
}

