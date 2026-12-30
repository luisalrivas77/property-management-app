"use client";

// Haushalt › Durchspielen (phase 10 §7.17, D328; mockup 33e version 24): a change tried before
// it is made. Every amount is a field on the page: the income a month, each category of
// Notwendiges and Wünsche (the fixed wants with „gekündigt“), the one-offs. While a member
// types, POST /household-play/preview answers what the draft does, 300 ms after the last
// keystroke, and stores nothing; the main card (the month the goal is reached) and „Was das
// bewirkt“ move with it. Only „Als Budget übernehmen“ writes (POST /household-play/save, after
// frame 13 asks once more); „Vorschlag der App“ fills every field with the proposal, unsaved;
// „Zurücksetzen“ goes back to what is saved. After a save every field stays changeable.
//
// The draft lives above the tabs (householdPlayDraft.tsx), so nothing on Monat, Ziel or Reserve
// moves before the save. Every figure is the server's (D269): the class totals, the goal's month
// today (the empty draft's preview) and with the changes, the effects; this file formats them
// and turns what a member typed into the draft. The panels are in householdPlayPanels.tsx.
import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import { useT } from "@/i18n";
import { goalText } from "@/i18n/goal";
import { lineLabel, planning } from "@/i18n/planning";
import { eventsText } from "@/i18n/events";
import { playText } from "@/i18n/play";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { type Resolutions, useBudgetWrite } from "./budgetCollision";
import { DetailLayout, type Detail, useDetail } from "./DetailPanel";
import { budgetLabelOf } from "./fixedBudget";
import { todayIso } from "./format";
import { fillLevers, type HouseholdPlan } from "./healthShared";
import { goalTargetText } from "./householdGoal";
import { type PlanReady, surplusRow, TooFewMonths, usePlan } from "./householdPlan";
import {
  atProposal,
  changedAmounts,
  draftCount,
  type OneOff,
  playBody,
  type PlayDraft,
  type PlayDraftBody,
  type PlayDraftState,
  type PlayStart,
  playStart,
  sameMoney,
  savedBody,
  stepMoney,
  usePlayDraft,
  withProposal,
} from "./householdPlayDraft";
import { EventEffectRows, EventsCard, type HouseholdEvents, useHouseholdEvents } from "./householdEvents";
import { PlayPanels } from "./householdPlayPanels";
import { decimalInput, toMoneyString } from "./input";
import { Button, Buttons, Card, CardHead, Chip, Dot, Footnotes, MainCard, SegSwitch, type Tone, Toggle, useKitFormat } from "./kit";
import { ALLOCATION_CATEGORY } from "./labels";
import { pathView } from "./goalPathWord";
import { usePlanFormat } from "./planFormat";
import { monthAfter, monthsBetween } from "./playDraft";
import { Loading } from "./ui";

import "./householdPlay.css";

type AllocationCategory = components["schemas"]["AllocationCategory"];
type FixedBudgetView = components["schemas"]["FixedBudgetView"];
type BudgetSide = components["schemas"]["BudgetSide"];
export type PlayAnswer = components["schemas"]["PlayPreview"];
export type PlayEffects = components["schemas"]["PlayEffects"];
type HouseholdScenarioBudget = components["schemas"]["HouseholdScenarioBudget"];

/** The kind of panel ids this tab opens (`#d-spiel-…`). */
export const PLAY_DETAIL = "spiel";

const DEBOUNCE_MS = 300; // §7.19 (b) 5, D338 (was 600 ms)
/** Rule 10 of „Chosen so far“: a list of more than 5 rows shows its first 4. */
export const FOLD_AT = 5;
const FOLD_SHOWN = 4;
const STEP_CATEGORY = 1000; // 10 € a press, in cents
const STEP_INCOME = 5000; // 50 € a press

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

// --- reading the server's figures ------------------------------------------------------------

export function segmentAt(plan: HouseholdPlan, month: string) {
  const rates = plan.spending_play?.rates ?? [];
  return rates.find((segment) => segment.from_month <= month && month <= segment.to_month) ?? rates.at(-1) ?? null;
}

export function reserveReached(plan: HouseholdPlan) {
  return (plan.paths ?? []).find((path) => path.key === "as_is")?.reached ?? null;
}

/** A year end's figure, or, when the walk stopped before it because the reserve ran out
 * (D301; `projection.used_up`), that month („Reserve leer März 2028“) instead of „–“. */
export function endFigure(
  plan: HouseholdPlan,
  point: { total: string } | null,
  euro: (value: string | null | undefined) => string,
  monthYear: (month: string | null | undefined) => string,
  usedUp: (month: string) => string,
): string {
  if (point) return euro(point.total);
  const month = plan.projection?.used_up ?? null;
  return month ? usedUp(monthYear(month)) : euro(null);
}

/** The projection's 31 December of `year`, else its last point. */
export function pointAt(plan: HouseholdPlan, year: string | null) {
  const points = plan.projection?.points ?? [];
  return (year ? points.find((point) => point.on.startsWith(year)) : undefined) ?? points.at(-1) ?? null;
}

export function categoryName(code: string): string {
  return ALLOCATION_CATEGORY[code as AllocationCategory] ?? code;
}

/** "2026-11-29T10:00:00Z" → the day in Berlin, "2026-11-29". */
export function berlinDay(moment: string): string {
  return new Date(moment).toLocaleDateString("sv-SE", { timeZone: "Europe/Berlin" });
}

// --- the previews ----------------------------------------------------------------------------

interface Answer {
  answer: PlayAnswer | null;
  pending: boolean;
  error: unknown;
  /** The body the answer is for (the save sends exactly it). */
  body: PlayDraftBody | null;
}

interface PreviewAsk {
  id: number;
  key: string;
  again: unknown;
  round: number;
}

/** POST /household-play/preview for `body`, `delay` ms after it last changed; an answer that
 * arrives after a newer request was sent is dropped, and the last good answer stays on screen
 * while the next one is computed („rechnet …“), within one `round` of the draft. Nothing is stored (§7.17 (b)).
 * §7.24 (b) 7 (D361): one request at a time; a draft typed meanwhile waits and only the newest
 * is sent when the running one answers (several at once each took seconds on the server). */
function usePreview(body: PlayDraftBody | null, delay: number, again: unknown, round = 0): Answer {
  const key = body ? JSON.stringify(body) : null;
  const [result, setResult] = useState<{ key: string; again: unknown; round: number; answer: PlayAnswer } | null>(null);
  const [failed, setFailed] = useState<{ key: string; error: unknown } | null>(null);
  const latest = useRef(0);
  const flight = useRef<{ busy: boolean; next: PreviewAsk | null }>({ busy: false, next: null });
  const send = useCallback(function sendAsk(ask: PreviewAsk) {
    flight.current.busy = true;
    ok(api.POST("/api/household-play/preview", { body: JSON.parse(ask.key) as PlayDraftBody }))
      .then(
        (answer) => {
          if (ask.id !== latest.current) return;
          setResult({ key: ask.key, again: ask.again, round: ask.round, answer });
          setFailed(null);
        },
        (error: unknown) => {
          if (ask.id === latest.current) setFailed({ key: ask.key, error });
        },
      )
      .finally(() => {
        flight.current.busy = false;
        const next = flight.current.next;
        flight.current.next = null;
        if (next) sendAsk(next);
      });
  }, []);
  useEffect(() => {
    if (key === null) return;
    const id = latest.current + 1;
    latest.current = id;
    const timer = window.setTimeout(() => {
      const ask = { id, key, again, round };
      if (flight.current.busy) flight.current.next = ask;
      else send(ask);
    }, delay);
    return () => window.clearTimeout(timer);
  }, [key, delay, again, round, send]);
  if (key === null) return { answer: null, pending: false, error: null, body: null };
  const error = failed?.key === key ? failed.error : null;
  const fresh = result?.key === key && result.again === again;
  return {
    // an answer for a draft replaced as a whole (a reset, the proposal) is not shown
    answer: result && result.round === round ? result.answer : null,
    pending: !fresh && error == null,
    error,
    body: fresh ? (JSON.parse(key) as PlayDraftBody) : null,
  };
}

// --- the model the cards and the panels share ------------------------------------------------

export interface PlayModel {
  ready: PlanReady;
  plan: HouseholdPlan;
  fixed: FixedBudgetView | null;
  start: PlayStart;
  draft: PlayDraft;
  play: PlayDraftState;
  count: number;
  meanIncome: string | null;
  firstMonth: string;
  futureMonths: string[];
  /** The empty draft's preview („heute“: the levers as saved). */
  base: Answer;
  /** The draft's preview; the base while nothing is changed. */
  shown: Answer;
  /** Today's plan and the one with the changes (the saved plan until the answers arrive). */
  today: HouseholdPlan;
  withChanges: HouseholdPlan;
  /** The month the effect rows read: the first coming month, or a typed income's first. */
  month: string;
  endYear: string | null;
  goalTarget: string | null;
  monthYear: (month: string | null | undefined) => string;
  /** A budget category's name, as Monat's budget names it. */
  nameOf: (key: string) => string;
  invalid: boolean;
  setInvalid: (field: string, invalid: boolean) => void;
  save: () => Promise<void>;
  saving: boolean;
  saveError: unknown;
  detail: Detail;
  /** GET /household-events as saved (the people, their net pay, the Kindergeld; §7.25). */
  events: HouseholdEvents | null;
  /** Whether the draft changes the planned events (§7.25: „In den Plan übernehmen“). */
  eventsChanged: boolean;
}

function usePlayModel(ready: PlanReady, detail: Detail): { model: PlayModel; dialog: ReactNode } {
  const t = useT(playText);
  const g = useT(goalText);
  const f = usePlanFormat();
  const kf = useKitFormat();
  const play = usePlayDraft();
  const plan = ready.data.plan;
  const saved = fillLevers(plan.levers);
  const meanIncome = surplusRow(plan, "mean_income")?.amount ?? null;
  const futureMonths = (plan.months ?? []).map((m) => m.month);
  const firstMonth = futureMonths[0] ?? (plan.newest_closed ? monthAfter(plan.newest_closed) : todayIso().slice(0, 7));

  // GET /household-budget/fixed: the categories, the fixed payments, the saved budget and the
  // proposal (D322), read again with the plan.
  const [fixed, setFixed] = useState<FixedBudgetView | null>(null);
  const [fixedFor, setFixedFor] = useState<HouseholdPlan | null>(null);
  useEffect(() => {
    let cancelled = false;
    ok(api.GET("/api/household-budget/fixed")).then(
      (view) => {
        if (cancelled) return;
        setFixed(view);
        setFixedFor(plan);
      },
      () => {
        if (cancelled) return;
        setFixed(null);
        setFixedFor(plan);
      },
    );
    return () => {
      cancelled = true;
    };
  }, [plan]);

  const start = playStart(fixed, saved.income_changes ?? [], saved.one_offs ?? [], saved.events ?? []);
  const events = useHouseholdEvents(plan);
  const loaded = fixedFor === plan;
  const count = loaded ? draftCount(play.draft, start, meanIncome) : 0;
  const base = usePreview(loaded ? savedBody(start) : null, 0, plan);
  const draftPreview = usePreview(loaded && count > 0 ? playBody(play.draft, start, meanIncome) : null, DEBOUNCE_MS, plan, play.round);
  const shown = count > 0 ? { ...draftPreview, answer: draftPreview.answer ?? base.answer } : base;
  const today = base.answer?.plan ?? plan;
  const withChanges = shown.answer?.plan ?? today;

  // A field whose text is no amount holds the save back; the fields read again on a reset or the
  // proposal (a new round), so the marks of an older round no longer count.
  const [invalidFields, setInvalidFields] = useState<{ round: number; fields: Record<string, boolean> }>({ round: 0, fields: {} });
  const setInvalid = (field: string, invalid: boolean) =>
    setInvalidFields((previous) => {
      const fields = previous.round === play.round ? previous.fields : {};
      return Boolean(fields[field]) === invalid && previous.round === play.round
        ? previous
        : { round: play.round, fields: { ...fields, [field]: invalid } };
    });
  const invalid = invalidFields.round === play.round && Object.values(invalidFields.fields).some(Boolean);

  const typedFrom = play.draft.incomeRow?.from;
  const month = typedFrom && typedFrom > firstMonth ? typedFrom : firstMonth;
  const goal = base.answer?.goal ?? null;
  const endYear = goal?.goal?.due_month?.slice(0, 4) ?? today.projection?.points?.at(-1)?.on.slice(0, 4) ?? null;
  const goalTarget = goal?.goal ? goalTargetText(g, f, goal.goal) : null;
  const monthYear = (m: string | null | undefined) => (m ? `${kf.shortMonth(m)} ${m.slice(0, 4)}` : t.notReached);

  // „Übernehmen“ (frame 13): the body of the preview on screen, in one write; a collision is
  // asked as on Monat's budget. Then the saved state is read back and the draft is cleared.
  const budgetWrite = useBudgetWrite<HouseholdScenarioBudget>();
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<unknown>(null);
  const save = async () => {
    const body = draftPreview.body;
    if (!body || saving) return;
    setSaving(true);
    setSaveError(null);
    try {
      const written = await budgetWrite.run((resolutions?: Resolutions) =>
        ok(api.POST("/api/household-play/save", { body: { ...body, ...(resolutions ? { resolutions } : {}) } })),
      );
      if (written === null) return;
      setFixed(written.budget_view);
      play.reset();
      detail.close();
      ready.onChanged();
    } catch (caught) {
      setSaveError(caught);
    } finally {
      setSaving(false);
    }
  };

  return {
    model: {
      ready,
      plan,
      fixed: loaded ? fixed : null,
      start,
      draft: play.draft,
      play,
      count,
      meanIncome,
      firstMonth,
      futureMonths,
      base,
      shown,
      today,
      withChanges,
      month,
      endYear,
      goalTarget,
      monthYear,
      nameOf: budgetLabelOf(loaded ? (fixed ?? undefined) : undefined),
      invalid,
      setInvalid,
      save,
      saving,
      saveError,
      detail,
      events,
      eventsChanged: play.draft.events != null && JSON.stringify(play.draft.events) !== JSON.stringify(start.savedEvents),
    },
    dialog: budgetWrite.dialog,
  };
}

// --- the tab ---------------------------------------------------------------------------------

function Play({ ready, planPanel }: { ready: PlanReady; planPanel: ReactNode }) {
  const detail = useDetail(PLAY_DETAIL);
  const { model, dialog } = usePlayModel(ready, detail);
  const panel = detail.id ? <PlayPanels id={detail.id} model={model} /> : null;
  return (
    <DetailLayout panel={panel ?? planPanel}>
      <div className="stack planning play">
        <PlayScreen model={model} />
      </div>
      {dialog}
    </DetailLayout>
  );
}

function PlayScreen({ model }: { model: PlayModel }) {
  if (!model.fixed && model.base.answer === null && model.base.error == null) {
    return <p role="status">{"…"}</p>;
  }
  // 33e frame 17: the goal across, the fields on the left, what they do and the save beside
  // them; on the phone one column in the order of frame 1 (the save bar last, in view).
  const key = String(model.play.round);
  return (
    <div className="play-cols">
      <div className="play-a-main">
        <GoalCard model={model} />
      </div>
      <div className="play-a-changes" key={key}>
        <EventsCard model={model} />
        <IncomeCard model={model} />
        <ClassCard model={model} cls="need" />
        <ClassCard model={model} cls="want" />
        <OneOffCard model={model} />
      </div>
      <div className="play-a-effects">
        {model.count > 0 ? <EffectsCard model={model} /> : null}
        <ProposalCard model={model} />
        {model.base.error != null ? <ErrorNotice error={model.base.error} /> : null}
      </div>
      {model.count > 0 ? (
        <div className="play-a-actions">
          <SaveBar model={model} />
        </div>
      ) : null}
    </div>
  );
}

/** G, the main card (frames 1, 2, 5, 5c): the month the goal is reached, as saved or with the
 * draft, both the server's `goal_reached` (finding 4); without a goal, the saving a month. */
function GoalCard({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const f = usePlanFormat();
  const { base, shown, count, fixed, detail, goalTarget, monthYear } = model;
  const savedBudget = fixed?.saved ?? null;
  const changed = count > 0;
  const proposalDraft = changed && changedAmounts(model.draft, model.start).length > 0 && atProposal(model.draft, model.start, fixed);
  const title = changed ? (proposalDraft ? t.mainProposal : t.mainWith) : savedBudget ? t.mainBudget : t.mainAsNow;
  const savedAt = base.answer?.effects?.budget_saved_at ?? null;
  const savedChip = !changed && savedBudget && savedAt ? <Chip tone="up">{t.savedOnChip(kf.shortDay(berlinDay(savedAt)))}</Chip> : null;
  const savedSide = fixed?.sides?.saved ?? null;
  const budgetSub = savedSide ? t.budgetSub(kf.euro(savedSide.total), kf.euro(savedSide.saving)) : null;
  const todayMonth = base.answer?.goal_reached ?? null;
  const withMonth = shown.answer?.goal_reached ?? null;
  // §7.19 (b) 3, 5 (D338): the month's return, the typed rates the walk reads; and, while Ziel's
  // plan counts on a higher return, that plan's month and return, so the two tabs never show a
  // month without its assumption
  const walkGoal = (changed ? shown : base).answer?.goal ?? null;
  const walkRate = walkGoal?.walk_rate ?? null;
  const walkMonthly = walkGoal?.walk_monthly ?? null;
  const plan = pathView(base.answer?.goal);
  const planRate =
    plan && plan.state === "doable_return" && plan.rate && plan.path.plan_reached && !(plan.adopted?.moved && plan.followed)
      ? t.planRate(f.ratio(plan.rate), monthYear(plan.path.plan_reached))
      : null;
  // what the walk invests a month (after the buffer, with the flat's cash), so the saving on
  // the card and Ziel's amount read as one figure seen twice
  const rateText = walkRate ? (walkMonthly ? t.investedAtRate(kf.euro(walkMonthly), f.ratio(walkRate)) : t.atRate(f.ratio(walkRate))) : null;
  const assumption = [rateText, planRate].filter((x): x is string => x != null).join(" · ");
  let number: string;
  let chip: ReactNode = savedChip;
  let sub: ReactNode;
  let later = false;
  if (goalTarget) {
    number = monthYear(changed ? withMonth : todayMonth);
    // §7.24 (b) 5 (D359): the goal's walk stops where the reserve is used up; the head names that
    // month instead of „nicht im Zeitraum“
    if (walkGoal?.issue === "used_up" && walkGoal.used_up) {
      number = t.usedUp(monthYear(walkGoal.used_up));
      later = changed;
    }
    if (changed) {
      if (todayMonth && withMonth) {
        const moved = monthsBetween(withMonth, todayMonth);
        later = moved < 0;
        chip = <Chip tone={moved < 0 ? "warn" : "up"}>{moved > 0 ? t.monthsEarlier(moved) : moved < 0 ? t.monthsLater(-moved) : t.sameMonth}</Chip>;
      }
      sub = savedBudget ? t.goalWithBudgetAt(goalTarget, monthYear(todayMonth)) : t.goalReachedTodayAt(goalTarget, monthYear(todayMonth));
    } else if (budgetSub) {
      sub = budgetSub;
    } else {
      sub = t.goalReachedWithToday(goalTarget, kf.euro(base.answer?.goal?.heute));
    }
    if (assumption) sub = `${sub} · ${assumption}`;
  } else {
    const todaySaving = kf.euro(segmentAt(model.today, model.month)?.investable);
    number = kf.euro(segmentAt(changed ? model.withChanges : model.today, model.month)?.investable);
    sub = !changed && budgetSub ? budgetSub : t.noGoalSub(todaySaving);
  }
  return (
    <MainCard
      icon="G"
      title={title}
      number={<span className={shown.pending && changed ? "play-pending" : undefined}>{number}</span>}
      chips={chip}
      sub={sub}
      tone={later ? "warn" : "accent"}
      link={detail.linkProps("ziel")}
      className="play-main"
    />
  );
}

// --- the fields (frames 1, 2, 8) -------------------------------------------------------------

/** A field's text: „520“ for 520.00, „520,50“ with cents (33e writes whole euros). */
function fieldText(value: string): string {
  return decimalInput(value).replace(/,00$/, "");
}

/** A money field with „−“ and „+“ (33e `.srow.ed`): the text as typed, the draft only when it
 * reads as an amount; `changed` frames it in the accent colour. */
function AmountField({
  id,
  value,
  label,
  lessLabel,
  moreLabel,
  step,
  changed,
  onChange,
  setInvalid,
}: {
  id: string;
  value: string;
  label: string;
  lessLabel: string;
  moreLabel: string;
  step: number;
  changed: boolean;
  onChange: (value: string) => void;
  setInvalid: (field: string, invalid: boolean) => void;
}) {
  const [text, setText] = useState(fieldText(value));
  const [error, setError] = useState(false);
  const typed = (next: string) => {
    setText(next);
    const parsed = toMoneyString(next.trim() === "" ? "0" : next);
    const bad = !parsed.ok || parsed.value.startsWith("-");
    setError(bad);
    setInvalid(id, bad);
    if (!bad && parsed.ok) onChange(parsed.value);
  };
  const stepped = (cents: number) => {
    const next = stepMoney(value, cents);
    setText(fieldText(next));
    setError(false);
    setInvalid(id, false);
    onChange(next);
  };
  return (
    <span className={`play-field${changed ? " play-mod" : ""}`}>
      <button type="button" className="play-step" aria-label={lessLabel} onClick={() => stepped(-step)}>
        −
      </button>
      <span className="play-input">
        <input
          type="text"
          inputMode="decimal"
          aria-label={label}
          aria-invalid={error || undefined}
          value={text}
          onChange={(event) => typed(event.target.value)}
          onBlur={() => !error && setText(fieldText(value))}
        />
        <span aria-hidden="true">€</span>
      </span>
      <button type="button" className="play-step" aria-label={moreLabel} onClick={() => stepped(step)}>
        +
      </button>
    </span>
  );
}

function FieldRow({ tone, name, sub, control }: { tone: Tone; name: ReactNode; sub?: ReactNode; control: ReactNode }) {
  return (
    <div className="play-row">
      <Dot tone={tone} />
      <span className="play-name">
        {name}
        {sub ? <span className="k-sub">{sub}</span> : null}
      </span>
      {control}
    </div>
  );
}

/** Rows folded past five (rule 10): the first four, then „Alle N anzeigen ▾“. */
function FoldRows({ rows }: { rows: ReactNode[] }) {
  const t = useT(playText);
  const [open, setOpen] = useState(false);
  if (rows.length <= FOLD_AT || open) return <div className="play-rows">{rows}</div>;
  return (
    <div className="play-rows">
      {rows.slice(0, FOLD_SHOWN)}
      <button type="button" className="play-fold" onClick={() => setOpen(true)}>
        {t.showAll(rows.length)}
      </button>
    </div>
  );
}

/** E, the income a month (frame 1, 12): today's mean, typed with its months; the saved income
 * changes listed under it, each removable. */
function IncomeCard({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const { draft, play, meanIncome, futureMonths, firstMonth, start, monthYear } = model;
  const row = draft.incomeRow;
  const value = row?.monthly ?? meanIncome ?? "0.00";
  const changed = row != null && !sameMoney(row.monthly, meanIncome);
  const kept = draft.income ?? start.savedIncome;
  const setRow = (patch: { monthly?: string; from?: string; to?: string | null }) =>
    play.set((previous) => {
      const was = previous.incomeRow ?? { monthly: meanIncome ?? "0.00", from: firstMonth, to: null };
      const next = { ...was, ...patch };
      if (next.to && next.to < next.from) next.to = null;
      return { ...previous, incomeRow: next };
    });
  const months = futureMonths.length > 0 ? futureMonths : [firstMonth];
  return (
    <Card variant="top" tone="up" label={t.startIncome}>
      {/* only the head opens the panel: the card holds fields, and a tap on them stays a tap */}
      <CardHead icon="E" link={model.detail.linkProps("einkommen")}>
        {t.startIncome}
      </CardHead>
      <div className="play-rows">
        <FieldRow
          tone="up"
          name={t.inMonth}
          sub={meanIncome ? t.meanFrom(kf.euro(meanIncome), monthYear(row?.from ?? firstMonth)) : undefined}
          control={
            <AmountField
              id="income"
              value={value}
              label={t.netIncome}
              lessLabel={t.stepLessIncome}
              moreLabel={t.stepMoreIncome}
              step={STEP_INCOME}
              changed={changed}
              onChange={(monthly) => setRow({ monthly })}
              setInvalid={model.setInvalid}
            />
          }
        />
        {changed && row ? (
          <div className="play-months">
            <label>
              {t.monthsFrom}{" "}
              <select value={row.from} onChange={(event) => setRow({ from: event.target.value })} aria-label={t.fromLabel(t.startIncome)}>
                {months.map((m) => (
                  <option key={m} value={m}>
                    {monthYear(m)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              {t.monthsTo}{" "}
              <select
                value={row.to ?? ""}
                onChange={(event) => setRow({ to: event.target.value || null })}
                aria-label={t.toLabel(t.startIncome)}
              >
                <option value="">{t.monthsOpen}</option>
                {months
                  .filter((m) => m >= row.from)
                  .map((m) => (
                    <option key={m} value={m}>
                      {monthYear(m)}
                    </option>
                  ))}
              </select>
            </label>
          </div>
        ) : null}
        {(model.shown.answer?.income_months ?? []).map((stretch) => {
          const months = stretch.to_month ? `${monthYear(stretch.from_month)}–${monthYear(stretch.to_month)}` : t.fromShort(monthYear(stretch.from_month));
          return (
            <div key={`months-${stretch.from_month}`} className="play-row play-income-months" data-testid="play-income-months">
              <span />
              <span className="play-name k-sub">
                {stretch.saving != null
                  ? t.incomeMonthsSaving(months, kf.euro(stretch.income), kf.euro(stretch.saving))
                  : t.incomeMonths(months, kf.euro(stretch.income))}
              </span>
              <span />
            </div>
          );
        })}
        {kept.map((change, index) => (
          <div key={`${change.from_month}-${index}`} className="play-row play-saved-income">
            <span />
            <span className="play-name k-sub">
              {t.incomeSavedRow(
                kf.signedEuro(change.monthly_net),
                change.to_month ? `${monthYear(change.from_month)}–${monthYear(change.to_month)}` : t.fromShort(monthYear(change.from_month)),
              )}
            </span>
            <button
              type="button"
              className="play-x"
              aria-label={t.incomeSavedRemove}
              onClick={() => play.set((previous) => ({ ...previous, income: (previous.income ?? start.savedIncome).filter((_, i) => i !== index) }))}
            >
              ✕
            </button>
          </div>
        ))}
      </div>
    </Card>
  );
}

/** The class totals: the draft budget's side while it differs, else the saved budget's, else
 * the usual month's (GET /household-budget/fixed's sides); all the server's. */
function classSides(model: PlayModel): { now: BudgetSide | null; before: BudgetSide | null } {
  const sides = model.fixed?.sides ?? null;
  const savedOrUsual = sides?.saved ?? sides?.usual ?? null;
  const answer = model.count > 0 ? model.shown.answer : null;
  if (answer?.budget) return { now: answer.budget, before: answer.budget_before ?? savedOrUsual };
  return { now: savedOrUsual, before: null };
}

/** N and W (frames 1, 2, 5, 5c, 8): each controllable category a field, the fixed needs listed,
 * the fixed wants with „gekündigt“; the class total the server's. */
function ClassCard({ model, cls }: { model: PlayModel; cls: "need" | "want" }) {
  const t = useT(playText);
  const p = useT(planning);
  const kf = useKitFormat();
  const { fixed, start, draft, play, count, monthYear } = model;
  const tone: Tone = cls === "need" ? "cn" : "cw";
  const { now, before } = classSides(model);
  const total = now ? (cls === "need" ? now.need : now.want) : null;
  const was = before ? (cls === "need" ? before.need : before.want) : null;
  const savedBudget = fixed?.saved ?? null;
  // D658 (§7.55, 6b's note): a budget saved on the retired „Abos & Verträge“ keeps that line and
  // sends none of the categories it covers; so those are no fields here, and the saved lines the
  // proposal no longer lists („Sonstige (alt)“) are fields of Wünsche, so no edit is dropped
  const covered = new Set<string>(savedBudget?.covered ?? []);
  const proposed = fixed?.proposal?.categories ?? [];
  const listed = new Set<string>(proposed.map((c) => c.key));
  const legacy: { key: string; usual: string }[] =
    cls === "want" ? Object.entries(start.amounts).flatMap(([key, amount]) => (listed.has(key) ? [] : [{ key, usual: amount }])) : [];
  const categories = [
    ...proposed.filter((c) => !covered.has(c.key) && (cls === "need" ? c.budget_class === "need" : c.budget_class !== "need")),
    ...legacy,
  ];
  const payments = (fixed?.proposal?.fixed ?? []).filter((p) => p.budget_class === cls);
  const rows: ReactNode[] = categories.map((category) => {
    const startValue = start.amounts[category.key] ?? category.usual;
    const value = draft.amounts[category.key] ?? startValue;
    const changed = !sameMoney(value, startValue);
    const name = listed.has(category.key) ? model.nameOf(category.key) : (ALLOCATION_CATEGORY[category.key as keyof typeof ALLOCATION_CATEGORY] ?? category.key);
    const sub = changed
      ? t.insteadShort(kf.euro(startValue))
      : count > 0 && savedBudget
        ? t.asInBudget
        : sameMoney(value, category.usual)
          ? t.meanOnly(kf.euro(category.usual))
          : t.insteadOf(kf.euro(category.usual));
    return (
      <FieldRow
        key={category.key}
        tone={tone}
        name={name}
        sub={sub}
        control={
          <AmountField
            id={`c-${category.key}`}
            value={value}
            label={t.amountOf(name)}
            lessLabel={t.stepLess(name)}
            moreLabel={t.stepMore(name)}
            step={STEP_CATEGORY}
            changed={changed}
            onChange={(amount) => play.set((previous) => ({ ...previous, amounts: { ...previous.amounts, [category.key]: amount } }))}
            setInvalid={model.setInvalid}
          />
        }
      />
    );
  });
  for (const payment of payments) {
    const title = payment.name || payment.label;
    if (cls === "need") {
      rows.push(
        <FieldRow
          key={payment.key}
          tone={tone}
          name={title}
          sub={t.fixedRuns}
          control={<b className="play-fixed">{kf.euro(payment.monthly)}</b>}
        />,
      );
      continue;
    }
    const on = draft.cancelled[payment.key] ?? start.cancelled[payment.key] ?? false;
    rows.push(
      <FieldRow
        key={payment.key}
        tone={tone}
        name={title}
        sub={on ? t.fixedCancelled : `${kf.euro(payment.monthly)} · ${t.fixedRuns}`}
        control={
          <Toggle
            on={on}
            tone={tone}
            label={t.fixedCancelLabel(title)}
            onChange={(next) => play.set((previous) => ({ ...previous, cancelled: { ...previous.cancelled, [payment.key]: next } }))}
          />
        }
      />,
    );
  }
  if (rows.length === 0) return null;
  const head = lineLabel(p, cls);
  const line =
    was != null && total != null && !sameMoney(was, total)
      ? savedBudget
        ? t.insteadInBudget(kf.euro(was))
        : t.insteadOf(kf.euro(was))
      : count === 0 && savedBudget && cls === "want"
        ? t.inBudgetSince(monthYear(savedBudget.from_month))
        : null;
  return (
    <Card variant="top" tone={tone} label={head}>
      <CardHead icon={cls === "need" ? "N" : "W"} aside={<b className={model.shown.pending && count > 0 ? "play-pending" : undefined}>{kf.euro(total)}</b>}>
        {head}
      </CardHead>
      {line ? <span className="k-one play-class-line">{line}</span> : null}
      <FoldRows rows={rows} />
    </Card>
  );
}

/** 1, Einmaliges (frames 3, 11): each one-off its name, amount, month and, for an expense, where
 * it is paid from (§7.17 (f), Q-O202: „Reserve | Anlagen“). An expense is typed as a positive
 * amount. */
function OneOffCard({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const { draft, play, start, futureMonths, firstMonth, monthYear } = model;
  const list = draft.oneOffs ?? start.savedOneOffs;
  const months = futureMonths.length > 0 ? futureMonths : [firstMonth];
  const setList = (update: (list: OneOff[]) => OneOff[]) =>
    play.set((previous) => ({ ...previous, oneOffs: update(previous.oneOffs ?? start.savedOneOffs) }));
  const typedOne = list.length === 1 && list[0] ? list[0].amount.replace(/^-/, "") : null;
  return (
    <Card variant="top" tone="co" label={t.startOneOff}>
      <CardHead icon="1" aside={<b>{typedOne ? kf.euro(typedOne) : list.length > 1 ? t.oneOffCount(list.length) : kf.euro("0")}</b>}>
        {t.startOneOff}
      </CardHead>
      {list.map((oneOff, index) => (
        <OneOffRow
          key={index}
          oneOff={oneOff}
          months={months.includes(oneOff.month) ? months : [oneOff.month, ...months]}
          monthYear={monthYear}
          onChange={(next) => setList((all) => all.map((o, i) => (i === index ? next : o)))}
          onRemove={() => setList((all) => all.filter((_, i) => i !== index))}
          setInvalid={(bad) => model.setInvalid(`o-${index}`, bad)}
        />
      ))}
      <div className="play-oo-foot">
        <button type="button" className="play-add" onClick={() => setList((all) => [...all, { month: firstMonth, amount: "", source: "typed", label: null }])}>
          {list.length > 0 ? t.oneOffAnother : t.oneOffAdd}
        </button>
        <a {...model.detail.linkProps("einmalig")} className="play-more-link" aria-label={t.oneOffPanelTitle}>
          ›
        </a>
      </div>
    </Card>
  );
}

function OneOffRow({
  oneOff,
  months,
  monthYear,
  onChange,
  onRemove,
  setInvalid,
}: {
  oneOff: OneOff;
  months: string[];
  monthYear: (month: string) => string;
  onChange: (oneOff: OneOff) => void;
  onRemove: () => void;
  setInvalid: (bad: boolean) => void;
}) {
  const t = useT(playText);
  const spend = oneOff.amount.startsWith("-") || oneOff.amount === "";
  const [text, setText] = useState(fieldText(oneOff.amount.replace(/^-/, "")));
  const [error, setError] = useState(false);
  const from = oneOff.paid_from === "investments" ? "investments" : "reserve";
  return (
    <>
      <div className="play-oo">
        <input
          type="text"
          aria-label={t.oneOffName}
          placeholder={t.oneOffName}
          maxLength={80}
          value={oneOff.label ?? ""}
          onChange={(event) => onChange({ ...oneOff, label: event.target.value.trim() === "" ? null : event.target.value })}
        />
        <span className="play-input">
          <input
            type="text"
            inputMode="decimal"
            aria-label={t.oneOffAmount}
            aria-invalid={error || undefined}
            value={text}
            onChange={(event) => {
              const next = event.target.value;
              setText(next);
              if (next.trim() === "") {
                setError(false);
                setInvalid(false);
                onChange({ ...oneOff, amount: "" });
                return;
              }
              const parsed = toMoneyString(next);
              const bad = !parsed.ok || parsed.value.startsWith("-");
              setError(bad);
              setInvalid(bad);
              if (parsed.ok && !bad) onChange({ ...oneOff, amount: spend ? `-${parsed.value}` : parsed.value });
            }}
          />
          <span aria-hidden="true">€</span>
        </span>
        <select aria-label={t.oneOffMonth} value={oneOff.month} onChange={(event) => onChange({ ...oneOff, month: event.target.value })}>
          {months.map((m) => (
            <option key={m} value={m}>
              {monthYear(m)}
            </option>
          ))}
        </select>
        <button type="button" className="play-x" aria-label={t.oneOffRemove} onClick={onRemove}>
          ✕
        </button>
      </div>
      {spend ? (
        <div className="play-oo-from">
          <span>{t.paidFrom}</span>
          <SegSwitch
            options={[
              { value: "reserve", label: t.paidReserve },
              { value: "investments", label: t.paidInvestments },
            ]}
            value={from}
            label={t.paidFromLabel(oneOff.label ?? t.oneOffNoName)}
            onChange={(next) => onChange({ ...oneOff, paid_from: next === "investments" ? "investments" : null })}
          />
        </div>
      ) : null}
    </>
  );
}

/** V, „Vorschlag der App“ (frames 2, 5, 5c; §7.17 (d)): one tap fills every field with the
 * proposal, unsaved. Always shown since §7.19 (b) 5 (D338): while every field already equals
 * the proposal it says so, without the button. */
function ProposalCard({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const { fixed, draft, start, play } = model;
  const proposal = fixed?.sides?.proposal ?? null;
  if (!fixed?.proposal || !proposal) return null;
  if (atProposal(draft, start, fixed)) {
    return (
      <Card variant="top" tone="accent" label={t.proposalTitle} className="play-proposal play-proposal-same">
        <CardHead icon="V">{t.proposalTitle}</CardHead>
        <span className="k-one" data-testid="play-proposal-same">
          {t.proposalSame} · {t.proposalSub(kf.euro(proposal.total), kf.euro(proposal.saving))}
        </span>
      </Card>
    );
  }
  const savedSide = fixed.sides?.saved ?? null;
  const sub =
    savedSide && !sameMoney(savedSide.total, proposal.total)
      ? t.proposalSubInstead(kf.euro(proposal.total), kf.euro(savedSide.total), kf.euro(proposal.saving))
      : t.proposalSub(kf.euro(proposal.total), kf.euro(proposal.saving));
  return (
    <Card variant="top" tone="accent" label={t.proposalTitle} className="play-proposal">
      <button
        type="button"
        className="play-proposal-button"
        aria-label={t.proposalUse}
        onClick={() => play.replace((previous) => withProposal(previous, fixed))}
      >
        <CardHead icon="V" more>
          {t.proposalTitle}
        </CardHead>
        <span className="k-one">{sub}</span>
      </button>
    </Card>
  );
}

/** „Was das bewirkt“ (frames 1, 3, 4): today against the draft, each row opening its panel. */
function EffectsCard({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const f = usePlanFormat();
  const { today, withChanges, shown, detail, endYear, month, monthYear } = model;
  const dip = shown.answer?.effects?.reserve_dip ?? null;
  const endToday = pointAt(today, endYear);
  const endWith = pointAt(withChanges, endYear);
  const rows: { key: string; panel: string; label: string; today: string; with: string }[] = [
    {
      key: "investable",
      panel: "gespart",
      label: t.effSaved,
      today: kf.euro(segmentAt(today, month)?.investable),
      with: kf.euro(segmentAt(withChanges, month)?.investable),
    },
    // The rate stretches count a saved or typed budget since §7.18 (m) 1, so the row shows always
    { key: "rate", panel: "quote", label: t.effRate, today: f.ratio(segmentAt(today, month)?.rate), with: f.ratio(segmentAt(withChanges, month)?.rate) },
    dip
      ? { key: "reserve", panel: "einmalig", label: `${t.effReserveNow}¹`, today: kf.euro(dip.start), with: kf.euro(dip.low) }
      : {
          key: "reserve",
          panel: "reserve",
          label: t.effReserve,
          today: kf.euro(today.reserve?.target),
          with: kf.euro(withChanges.reserve?.target),
        },
    {
      key: "net-worth",
      panel: "vermoegen",
      label: t.effEnd(endWith?.on.slice(0, 4) ?? endYear ?? ""),
      today: endFigure(today, endToday, kf.euro, monthYear, t.usedUp),
      with: endFigure(withChanges, endWith, kf.euro, monthYear, t.usedUp),
    },
  ];
  return (
    <Card variant="top" tone="go" label={t.effectsTitle} className="play-effects">
      <CardHead icon="→" aside={shown.pending ? <span role="status">{t.pendingNote}</span> : undefined}>
        {t.effectsTitle}
      </CardHead>
      <div className="k-rows" aria-busy={shown.pending}>
        {rows.map((item) => (
          <a key={item.key} {...detail.linkProps(item.panel)} className="k-row play-effect" data-effect={item.key}>
            <span className="k-label">
              <span>
                {item.label}
                <span className="k-sub">
                  {t.todayIs} <span data-testid="effect-today">{item.today}</span>
                </span>
              </span>
            </span>
            <span className={`k-fig${shown.pending ? " play-pending" : ""}`} data-testid="effect-with">
              {item.with}
            </span>
            <span className="k-more" aria-hidden="true">
              ›
            </span>
          </a>
        ))}
        <EventEffectRows model={model} />
      </div>
      {dip ? <Footnotes notes={[{ text: t.dipNote(monthYear(dip.month), monthYear(dip.full_again)) }]} /> : null}
      {shown.error != null ? <ErrorNotice error={shown.error} /> : null}
    </Card>
  );
}

/** The save bar (frame 1, §7.17 (c)): how many changes, „nicht gespeichert“, „Zurücksetzen“ and
 * „Als Budget übernehmen“, in view at the bottom while the draft holds a change. */
function SaveBar({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const e = useT(eventsText);
  // §7.25 (f): with the planned events changed the bar says how many and „In den Plan
  // übernehmen“; the same save (POST /household-play/save), through the same panel
  const events = model.eventsChanged ? (model.draft.events ?? []).length : null;
  return (
    <div className="play-savebar" role="region" aria-label={t.unsaved}>
      <span className="play-savebar-line">
        {events !== null ? (
          <>
            <b>{e.eventsCount(events)}</b> <Chip tone="warn">{e.notInPlan}</Chip>
          </>
        ) : (
          <>
            <b>{t.draftCount(model.count)}</b> <Chip tone="warn">{t.unsaved}</Chip>
          </>
        )}
      </span>
      <Buttons>
        <Button secondary disabled={model.saving} onClick={model.play.reset}>
          {t.reset}
        </Button>
        <Button onClick={() => model.detail.open("uebernehmen")} disabled={model.invalid || model.saving}>
          {events !== null ? e.adoptPlan : t.adopt}
        </Button>
      </Buttons>
    </div>
  );
}
