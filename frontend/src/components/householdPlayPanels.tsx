"use client";

// Haushalt › Durchspielen's side panels (phase 10 §7.17, mockup 33e version 24 frames 7–13):
// the goal with the draft (7, 7b), a row of „Was das bewirkt“ (9, 10), what a one-off and an
// income change do (11, 12: an explanation only, the fields are on the page, D328) and „Als
// Budget übernehmen“ (13). No panel changes an amount. Each step is a card (rule 9); every euro
// is the server's (D269), an "=" row drawn only when the server's parts add up to its total
// (reserveView.sumsTo), else the total is carried („↳“).
import type { ReactNode } from "react";

import type { components } from "@/api/types";
import { useT } from "@/i18n";
import { lineLabel, planning } from "@/i18n/planning";
import { eventsText } from "@/i18n/events";
import { playText } from "@/i18n/play";
import { ErrorNotice } from "@/lib/ErrorNotice";
import { HOUSEHOLD_GOAL } from "@/lib/planningRoutes";

import { DetailPanel } from "./DetailPanel";
import { EventPanelBody, useEventPanelTitle } from "./householdEvents";
import { unsigned } from "./householdPlan";
import { endFigure, FOLD_AT, type PlayModel, pointAt, reserveReached, segmentAt } from "./householdPlay";
import {
  Button,
  Buttons,
  Calc,
  type CalcLine,
  Card,
  CardHead,
  Chip,
  Dot,
  FigureRow,
  Fold,
  PanelBody,
  PanelHead,
  PanelNote,
  PanelStep,
  type Tone,
  useKitFormat,
  YearTable,
} from "./kit";
import { usePlanFormat } from "./planFormat";
import { incomeRowChange, monthsBetween, negated } from "./playDraft";
import { isNegative, isPositive, sumsTo } from "./reserveView";

type GoalPoint = components["schemas"]["GoalPoint"];

export function PlayPanels({ id, model }: { id: string; model: PlayModel }) {
  const t = useT(playText);
  const eventTitle = useEventPanelTitle()(id, model);
  const e = useT(eventsText);
  const hasGoal = model.goalTarget != null;
  if (eventTitle !== null) {
    // §7.25 (h): the picker and the four forms
    return (
      <DetailPanel title={eventTitle} backLabel={t.back} onClose={model.detail.close}>
        <EventPanelBody id={id} model={model} />
      </DetailPanel>
    );
  }
  let title: ReactNode;
  let body: ReactNode;
  switch (id) {
    case "ziel":
      title = hasGoal ? (model.count > 0 ? t.goalPanelTitle : t.goalPanelAsNow) : t.savedPanelTitle;
      body = hasGoal ? <GoalPanel model={model} /> : <SavedPanel model={model} />;
      break;
    case "gespart":
      title = t.savedPanelTitle;
      body = <SavedPanel model={model} />;
      break;
    case "quote":
      title = t.ratePanelTitle;
      body = <RatePanel model={model} />;
      break;
    case "reserve":
      title = t.reservePanelTitle;
      body = <ReservePanel model={model} />;
      break;
    case "vermoegen":
      title = t.netWorthPanelTitle;
      body = <NetWorthPanel model={model} />;
      break;
    case "einmalig":
      title = t.oneOffPanelTitle;
      body = <OneOffPanel model={model} />;
      break;
    case "einkommen":
      title = t.incomeHeadline;
      body = <IncomePanel model={model} />;
      break;
    case "uebernehmen":
      title = model.eventsChanged ? e.adoptPlan : t.adoptTitle;
      body = <AdoptPanel model={model} />;
      break;
    default:
      return null;
  }
  return (
    <DetailPanel title={title} backLabel={t.back} onClose={model.detail.close}>
      {body}
    </DetailPanel>
  );
}

// --- shared pieces ---------------------------------------------------------------------------

function opOf(value: string): "+" | "−" {
  return isNegative(value) ? "−" : "+";
}

/** A row of what is less with the changes (the server's `…_less`): „−“ the amount, „+“ when it
 * is more; none when it is 0. */
function lessLine(key: string, label: string, value: string, euro: (value: string) => string): CalcLine[] {
  if (!isPositive(value) && !isNegative(value)) return [];
  return [{ key, op: isNegative(value) ? "+" : "−", label, value: euro(unsigned(value)) }];
}

/** „statt …“ under a figure, only when the draft moves it. */
function insteadSub(today: string, withChanges: string, t: { insteadShort: (value: string) => string }): string | undefined {
  return today === withChanges ? undefined : t.insteadShort(today);
}

function insteadChip(today: string, withChanges: string, t: { insteadShort: (value: string) => string }): ReactNode {
  return today === withChanges ? null : <Chip neutral>{t.insteadShort(today)}</Chip>;
}

/** Frame 7, step 1: today's saving, each budget line the draft moves with what it saves (the
 * server's `changes`, the sign turned), a typed income, and the saving with the draft; the "="
 * row only when the parts add up to it. */
function useSavingLines(model: PlayModel): CalcLine[] {
  const t = useT(playText);
  const kf = useKitFormat();
  const { today, withChanges, month, count, shown, draft, meanIncome } = model;
  const savedToday = segmentAt(today, month)?.investable ?? null;
  const savedWith = segmentAt(withChanges, month)?.investable ?? null;
  const lines: CalcLine[] = [{ key: "today", op: "", label: t.savedToday, value: <span data-testid="saved-today">{kf.euro(savedToday)}</span> }];
  if (count === 0) return lines;
  const parts: string[] = [];
  for (const change of shown.answer?.changes ?? []) {
    const part = negated(change.difference);
    parts.push(part);
    lines.push({
      key: `c-${change.fixed_key ?? change.key}`,
      op: opOf(part),
      label: (
        <>
          {change.name ?? change.label ?? model.nameOf(change.key)}
          <span className="k-sub">{t.arrow(kf.euro(change.before), kf.euro(change.after))}</span>
        </>
      ),
      value: kf.euro(unsigned(part)),
    });
  }
  const typed = incomeRowChange(draft.incomeRow, meanIncome);
  if (typed && draft.incomeRow && typed.from_month <= month && (!typed.to_month || month <= typed.to_month)) {
    parts.push(typed.monthly_net);
    lines.push({
      key: "income",
      op: opOf(typed.monthly_net),
      label: t.incomeTyped(kf.euro(draft.incomeRow.monthly), kf.euro(meanIncome)),
      value: kf.euro(unsigned(typed.monthly_net)),
    });
  }
  const adds = sumsTo([savedToday, ...parts], savedWith);
  lines.push({ key: "with", op: adds ? "=" : "carry", label: adds ? t.savedWith : t.savedAfterBuffer, value: kf.euro(savedWith), result: true });
  return lines;
}

// --- the goal (frames 7, 7b, 16) -------------------------------------------------------------

function GoalPanel({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const { base, shown, count, goalTarget, monthYear, month } = model;
  const goal = base.answer?.goal ?? null;
  const todayMonth = base.answer?.goal_reached ?? null;
  const withMonth = count > 0 ? (shown.answer?.goal_reached ?? null) : todayMonth;
  const savingLines = useSavingLines(model);
  const todayPath = goal?.path ?? [];
  const withPath = count > 0 ? (shown.answer?.goal?.path ?? todayPath) : todayPath;
  return (
    <>
      <PanelHead eyebrow={t.eyebrow} number={monthYear(withMonth)} tone="up" chips={goalTarget ? <Chip tone="up">{t.goalReached(goalTarget)}</Chip> : null} />
      <PanelBody>
        <PanelStep title={t.step1Saving}>
          <Calc lines={savingLines} label={t.step1Saving} />
        </PanelStep>
        <PanelStep title={t.step2Years(goalTarget ?? "")}>
          <PanelNote>{t.startValue(kf.euro(goal?.value_today))}</PanelNote>
          <TwoLineChart today={todayPath} withChanges={withPath} target={goal?.target ?? null} targetLabel={goalTarget ?? ""} label={t.chartLabel} />
          <p className="play-legend">
            <span>
              <Dot tone="up" /> {t.legendWith(kf.euro(segmentAt(model.withChanges, month)?.investable))}
            </span>
            <span>
              <Dot tone="go" /> {t.legendToday(kf.euro(segmentAt(model.today, month)?.investable))}
            </span>
          </p>
          <YearRows today={todayPath} withChanges={withPath} reached={[monthYear(todayMonth), monthYear(withMonth)]} />
          <PanelNote>
            {t.ratesNote} <a href={`${HOUSEHOLD_GOAL}#d-ziel-basis`}>{t.ratesLink} ›</a>
          </PanelNote>
        </PanelStep>
      </PanelBody>
    </>
  );
}

/** Frame 7's table: each 31 December on the way, today and with the draft, folded past five
 * rows (7b), then the row where the goal is reached. */
function YearRows({ today, withChanges, reached }: { today: GoalPoint[]; withChanges: GoalPoint[]; reached: [string, string] }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const byMonth = new Map<string, { a?: string; b?: string }>();
  for (const point of today) if (point.month.endsWith("-12")) byMonth.set(point.month, { ...byMonth.get(point.month), a: point.as_is });
  for (const point of withChanges) if (point.month.endsWith("-12")) byMonth.set(point.month, { ...byMonth.get(point.month), b: point.as_is });
  const months = [...byMonth.keys()].sort();
  const row = (month: string) => {
    const values = byMonth.get(month) ?? {};
    return (
      <div key={month} className="k-year" role="row">
        <span role="rowheader">{`${kf.shortMonth(month)} ${month.slice(0, 4)}`}</span>
        <b role="cell">{values.a ? kf.euro(values.a) : "–"}</b>
        <b role="cell">{values.b ? kf.euro(values.b) : "–"}</b>
      </div>
    );
  };
  const folded = months.length > FOLD_AT;
  const shown = folded ? months.slice(0, 4) : months;
  const more = folded ? months.slice(4) : [];
  return (
    <div className="k-years play-years" role="table" aria-label={t.colYearEnd}>
      <div className="k-year k-h" role="row">
        <span role="columnheader">{t.colYearEnd}</span>
        <b role="columnheader">{t.colHeute}</b>
        <b role="columnheader">{t.colWith}</b>
      </div>
      <Fold openLabel={t.allYears(months.length)} closeLabel={t.fewer} more={more.length > 0 ? more.map(row) : undefined}>
        {shown.map(row)}
      </Fold>
      <div className="k-year play-reached" role="row">
        <span role="rowheader">{t.goalReachedRow}</span>
        <b role="cell">{reached[0]}</b>
        <b role="cell">{reached[1]}</b>
      </div>
    </div>
  );
}

const CHART_W = 300;
const CHART_H = 130;

/** Frame 7's chart: the way with the draft (solid) and today's (dashed) up to the goal, its
 * line dashed across. Only places the server's points; computes no figure. */
function TwoLineChart({
  today,
  withChanges,
  target,
  targetLabel,
  label,
}: {
  today: GoalPoint[];
  withChanges: GoalPoint[];
  target: string | null;
  targetLabel: string;
  label: string;
}) {
  const all = [...today, ...withChanges];
  if (all.length === 0) return null;
  const first = all.map((p) => p.month).sort()[0] ?? "";
  const xOf = (month: string) => monthsBetween(first, month);
  const xs = all.map((p) => xOf(p.month));
  const ys = [...all.map((p) => Number(p.as_is)), ...(target ? [Number(target)] : [])];
  const [x0, x1] = [Math.min(...xs), Math.max(...xs)];
  const [y0, y1] = [Math.min(...ys), Math.max(...ys)];
  const sx = (x: number) => (x1 === x0 ? CHART_W / 2 : 10 + ((x - x0) / (x1 - x0)) * (CHART_W - 20));
  const sy = (y: number) => (y1 === y0 ? 55 : 100 - ((y - y0) / (y1 - y0)) * 85);
  const line = (points: GoalPoint[]) => points.map((p) => `${sx(xOf(p.month)).toFixed(1)},${sy(Number(p.as_is)).toFixed(1)}`).join(" ");
  const years = [...new Set(all.map((p) => p.month.slice(0, 4)))].sort();
  const ticks = years.length <= 3 ? years : [years[0] ?? "", years[Math.floor(years.length / 2)] ?? "", years[years.length - 1] ?? ""];
  return (
    <svg className="k-chart play-chart" viewBox={`0 0 ${CHART_W} ${CHART_H}`} role="img" aria-label={label}>
      {target ? (
        <>
          <line x1={10} x2={CHART_W - 10} y1={sy(Number(target))} y2={sy(Number(target))} className="play-chart-goal" />
          <text x={12} y={sy(Number(target)) - 4} className="k-tick">
            {targetLabel}
          </text>
        </>
      ) : null}
      <polyline points={line(today)} className="play-chart-today" />
      <polyline points={line(withChanges)} className="play-chart-with" />
      {ticks.map((year, index) => (
        <text
          key={year}
          x={sx(xOf(`${year}-12`)).toFixed(1)}
          y={CHART_H - 4}
          className="k-tick"
          textAnchor={index === 0 ? "start" : index === ticks.length - 1 ? "end" : "middle"}
        >
          {year}
        </text>
      ))}
    </svg>
  );
}

// --- a row of „Was das bewirkt“ (frames 9, 10) ------------------------------------------------

function SavedPanel({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const lines = useSavingLines(model);
  const today = kf.euro(segmentAt(model.today, model.month)?.investable);
  const withChanges = kf.euro(segmentAt(model.withChanges, model.month)?.investable);
  return (
    <>
      <PanelHead eyebrow={t.eyebrow} number={withChanges} tone="up" chips={insteadChip(today, withChanges, t)} />
      <PanelBody>
        <PanelStep title={model.count > 0 ? t.stepWith : t.savedPanelTitle}>
          <Calc lines={lines} label={t.savedPanelTitle} />
        </PanelStep>
      </PanelBody>
    </>
  );
}

function RatePanel({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const f = usePlanFormat();
  const today = f.ratio(segmentAt(model.today, model.month)?.rate);
  const withChanges = f.ratio(segmentAt(model.withChanges, model.month)?.rate);
  return (
    <>
      <PanelHead eyebrow={t.eyebrow} number={withChanges} tone="up" chips={insteadChip(today, withChanges, t)} />
      <PanelBody>
        <PanelStep title={t.ratePanelTitle}>
          <FigureRow label={t.colHeute} figure={today} />
          <FigureRow label={t.rateWith} figure={withChanges} />
          <PanelNote>{t.rateNote}</PanelNote>
        </PanelStep>
      </PanelBody>
    </>
  );
}

/** Frame 10: the reserve target as Reserve's panel computes it, with the draft; a wishes change
 * leaves it as it is, and the panel says so. */
function ReservePanel({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const f = usePlanFormat();
  const shown = model.withChanges;
  const reserve = shown.reserve ?? null;
  const today = kf.euro(model.today.reserve?.target);
  const withChanges = kf.euro(reserve?.target);
  const parts = shown.reserve_need_parts ?? null;
  const needLines: CalcLine[] = parts
    ? [
        { key: "fixed", op: "", label: t.needFixed, value: kf.euro(parts.fixed) },
        { key: "variable", op: opOf(parts.variable), label: t.needVariable, value: kf.euro(unsigned(parts.variable)) },
        ...(isPositive(parts.flat_gap) ? [{ key: "flat", op: "+" as const, label: t.needFlat, value: kf.euro(parts.flat_gap) }] : []),
        ...(sumsTo([parts.fixed, parts.variable, parts.flat_gap], reserve?.need)
          ? [{ key: "need", op: "=" as const, label: t.needMonthly, value: kf.euro(reserve?.need) }]
          : [{ key: "need", op: "carry" as const, label: t.needMonthly, value: kf.euro(reserve?.need), result: true }]),
      ]
    : [{ key: "need", op: "", label: t.needMonthly, value: kf.euro(reserve?.need), result: true }];
  return (
    <>
      <PanelHead eyebrow={t.eyebrow} number={withChanges} tone="up" chips={<Chip neutral>{today === withChanges ? t.reserveStays : t.insteadShort(today)}</Chip>} />
      <PanelBody>
        <PanelStep title={t.step1Need}>
          <Calc lines={needLines} label={t.step1Need} />
        </PanelStep>
        <PanelStep title={t.step2Target}>
          <Calc
            label={t.step2Target}
            lines={[
              { key: "need", op: "carry", label: t.needMonthly, value: kf.euro(reserve?.need) },
              { key: "months", op: "×", label: t.months, value: f.short(reserve?.target_months) },
              { key: "target", op: "=", label: t.reservePanelTitle, value: withChanges },
            ]}
          />
          <FigureRow
            label={t.reserveFull}
            figure={model.monthYear(reserveReached(shown))}
            figureSub={insteadSub(model.monthYear(reserveReached(model.today)), model.monthYear(reserveReached(shown)), t)}
          />
          <PanelNote>{t.wantsNote}</PanelNote>
        </PanelStep>
        <EmergencyStep model={model} />
        <RunoutStep model={model} />
      </PanelBody>
    </>
  );
}

/** §7.24 (b) 5, D359: whenever a month of the draft's walk runs in „Notfallmodus“ (the server's
 * `projection.emergency`), from which month, in how many, and what its first such month pauses;
 * not only when the reserve is used up. A run-out month in „Notfallmodus“ without such a list
 * keeps §7.19 (c)'s sentence from the run-out's own figures. */
function EmergencyStep({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const months = model.withChanges.projection?.emergency ?? [];
  const first = months[0];
  const out = model.shown.answer?.reserve_runout ?? null;
  if (!first && !out?.emergency) return null;
  return (
    <PanelStep title={t.emergencyTitle}>
      <PanelNote>
        <span data-testid="play-emergency">
          {first
            ? t.emergencyMonths(model.monthYear(first.month), months.length, kf.euro(first.paused_wants), kf.euro(first.paused_plans))
            : t.emergencyNote(kf.euro(out?.paused_wants), kf.euro(out?.paused_plans))}
        </span>
      </PanelNote>
    </PanelStep>
  );
}

/** §7.19 (b) 5, D338, Q-O208: why the walk uses the reserve up earlier than its target's months
 * of needs: the month's flows as the server counts them (`reserve_runout`), formatted only. */
function RunoutStep({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const f = usePlanFormat();
  const out = model.shown.answer?.reserve_runout ?? null;
  if (!out) return null;
  const lines: CalcLine[] = [
    { key: "income", op: "", label: t.runoutIncome, value: kf.euro(out.income) },
    { key: "spending", op: "−", label: t.runoutSpending, value: kf.euro(out.spending) },
    ...(isPositive(out.flat) || isNegative(out.flat) ? [{ key: "flat", op: opOf(out.flat), label: t.runoutFlat, value: kf.euro(unsigned(out.flat)) }] : []),
    ...(isNegative(out.one_offs) || isPositive(out.one_offs)
      ? [{ key: "oneoffs", op: opOf(out.one_offs), label: t.runoutOneOffs, value: kf.euro(unsigned(out.one_offs)) }]
      : []),
    { key: "free", op: "=", label: t.runoutFree, value: kf.euro(out.free) },
    // §7.19 (c), D339: in „Notfallmodus“ the wants pause (they come back to the month)
    ...(isPositive(out.paused_wants) ? [{ key: "wants", op: "+" as const, label: t.runoutWantsPaused, value: kf.euro(out.paused_wants) }] : []),
    ...(isPositive(out.buffer) ? [{ key: "buffer", op: "−" as const, label: t.runoutBuffer, value: kf.euro(out.buffer) }] : []),
    { key: "plans", op: "−", label: out.emergency ? t.runoutPlansAll : t.runoutPlans, value: kf.euro(out.plans) },
    ...(isPositive(out.paused_plans) ? [{ key: "paused", op: "+" as const, label: t.runoutPlansPaused, value: kf.euro(out.paused_plans) }] : []),
    { key: "loss", op: "=", label: t.runoutLoss, value: kf.euro(negated(out.loss)), result: true },
  ];
  return (
    <PanelStep title={t.runoutStep(model.monthYear(out.month))}>
      <Calc lines={lines} label={t.runoutStep(model.monthYear(out.month))} />
      <PanelNote>{t.runoutNote(kf.euro(out.target), f.short(out.target_months), kf.euro(out.need))}</PanelNote>
    </PanelStep>
  );
}

function NetWorthPanel({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const today = model.today.projection?.points ?? [];
  const withChanges = model.withChanges.projection?.points ?? [];
  const end = pointAt(model.withChanges, model.endYear);
  const endToday = pointAt(model.today, model.endYear);
  const rows = withChanges.map((point) => ({
    key: point.on,
    year: `${kf.shortMonth(point.on)} ${point.on.slice(0, 4)}`,
    a: kf.euro(today.find((p) => p.on === point.on)?.total),
    b: kf.euro(point.total),
  }));
  return (
    <>
      <PanelHead
        eyebrow={t.eyebrow}
        number={endFigure(model.withChanges, end, kf.euro, model.monthYear, t.usedUp)}
        tone="up"
        chips={insteadChip(
          endFigure(model.today, endToday, kf.euro, model.monthYear, t.usedUp),
          endFigure(model.withChanges, end, kf.euro, model.monthYear, t.usedUp),
          t,
        )}
      />
      <PanelBody>
        <PanelStep title={t.netWorthStep}>
          <YearTable head={[t.colYearEnd, t.colHeute, t.colWith]} rows={rows} label={t.netWorthStep} />
          <PanelNote>
            {t.netWorthNote} <a href={`${HOUSEHOLD_GOAL}#d-ziel-basis`}>{t.ratesLink} ›</a>
          </PanelNote>
        </PanelStep>
      </PanelBody>
    </>
  );
}

// --- what a one-off and an income change do (frames 11, 12) ----------------------------------

/** The goal's month with the draft as a panel's head, else the saving. */
function DraftHead({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const { base, shown, count, goalTarget, monthYear } = model;
  if (goalTarget) {
    const today = monthYear(base.answer?.goal_reached);
    const withChanges = count > 0 ? monthYear(shown.answer?.goal_reached) : today;
    return <PanelHead eyebrow={t.eyebrow} number={withChanges} tone="up" chips={insteadChip(today, withChanges, t)} />;
  }
  const today = kf.euro(segmentAt(model.today, model.month)?.investable);
  const withChanges = kf.euro(segmentAt(model.withChanges, model.month)?.investable);
  return <PanelHead eyebrow={t.eyebrow} number={withChanges} tone="up" chips={insteadChip(today, withChanges, t)} />;
}

/** The year end today and with the draft, split as the projection's change is (the server's
 * `year_ends`), the "=" only when it adds up. */
function EndStep({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  if (model.count === 0) return null;
  const today = pointAt(model.today, model.endYear);
  const withChanges = pointAt(model.withChanges, model.endYear);
  const title = t.endStep(withChanges?.on.slice(0, 4) ?? model.endYear ?? "");
  const split = today ? ((model.shown.answer?.effects?.year_ends ?? []).find((y) => y.on === today.on) ?? null) : null;
  const parts = split
    ? [
        ...lessLine("paid", t.endPaidIn, split.paid_in_less, kf.euro),
        ...lessLine("accounts", t.endOnAccounts, split.on_accounts_less, kf.euro),
        ...lessLine("return", t.endReturn, split.return_less, kf.euro),
        ...lessLine("other", t.endOther, split.other_less, kf.euro),
      ]
    : [];
  const adds =
    split && today && withChanges
      ? sumsTo([today.total, ...[split.paid_in_less, split.on_accounts_less, split.return_less, split.other_less].map(negated)], withChanges.total)
      : false;
  return (
    <PanelStep title={title}>
      {split && parts.length > 0 ? (
        <Calc
          label={title}
          lines={[
            { key: "today", op: "", label: t.endExpected, value: kf.euro(today?.total) },
            ...parts,
            adds
              ? { key: "with", op: "=", label: t.endWith, value: kf.euro(withChanges?.total) }
              : { key: "with", op: "carry", label: t.endWith, value: kf.euro(withChanges?.total), result: true },
          ]}
        />
      ) : (
        <>
          <FigureRow label={t.endExpected} figure={kf.euro(today?.total)} />
          <FigureRow label={t.endWith} figure={kf.euro(withChanges?.total)} />
        </>
      )}
    </PanelStep>
  );
}

/** Frame 11: what the one-offs do to the reserve (the server's dip) and the year end. */
function OneOffPanel({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const dip = model.count > 0 ? (model.shown.answer?.effects?.reserve_dip ?? null) : null;
  const list = model.draft.oneOffs ?? model.start.savedOneOffs;
  const expenses = list.filter((o) => o.amount.startsWith("-") && model.futureMonths.includes(o.month)).sort((a, b) => a.month.localeCompare(b.month));
  // §7.17 (f), Q-O202: one paid from the investments leaves the reserve as it is (no dip)
  const first = expenses.find((o) => o.paid_from !== "investments") ?? null;
  const fromInvestments = expenses.filter((o) => o.paid_from === "investments");
  const dipLines: CalcLine[] =
    dip && first
      ? [
          { key: "today", op: "", label: t.dipToday, value: kf.euro(dip.start) },
          {
            key: "one-off",
            op: opOf(first.amount),
            label: t.oneOffLine(first.label ?? t.oneOffNoName, model.monthYear(first.month)),
            value: kf.euro(unsigned(first.amount)),
          },
          dip.month === first.month && sumsTo([dip.start, first.amount], dip.low)
            ? { key: "low", op: "=", label: t.dipIn(model.monthYear(dip.month)), value: kf.euro(dip.low) }
            : { key: "low", op: "carry", label: t.dipLowest(model.monthYear(dip.month)), value: kf.euro(dip.low), result: true },
        ]
      : [];
  return (
    <>
      <DraftHead model={model} />
      <PanelBody>
        <PanelStep title={t.oneOffReserveStep}>
          {dipLines.length > 0 && dip ? (
            <>
              <Calc lines={dipLines} label={t.oneOffReserveStep} />
              <FigureRow label={`↳ ${t.dipFull}`} figure={model.monthYear(dip.full_again)} />
            </>
          ) : null}
          {fromInvestments.map((o) => (
            <FigureRow
              key={`${o.month}-${o.amount}-${o.label ?? ""}`}
              label={t.fromInvestmentsLine(o.label ?? t.oneOffNoName, model.monthYear(o.month))}
              figure={kf.euro(unsigned(o.amount))}
            />
          ))}
          {fromInvestments.length > 0 ? <PanelNote>{t.fromInvestmentsNote}</PanelNote> : null}
          <FigureRow
            label={t.reserveFullMonth}
            figure={model.monthYear(reserveReached(model.withChanges))}
            figureSub={insteadSub(model.monthYear(reserveReached(model.today)), model.monthYear(reserveReached(model.withChanges)), t)}
          />
          <PanelNote>{t.oneOffNote}</PanelNote>
        </PanelStep>
        <EndStep model={model} />
      </PanelBody>
    </>
  );
}

/** Frame 12: what a typed income does, month by month of its stretch, and the year end. */
function IncomePanel({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const row = model.draft.incomeRow;
  const months = row ? model.futureMonths.filter((m) => m >= row.from && (!row.to || m <= row.to)) : [];
  const from = months[0];
  const savedThen = from ? segmentAt(model.withChanges, from)?.investable : null;
  const savedToday = from ? segmentAt(model.today, from)?.investable : null;
  return (
    <>
      <DraftHead model={model} />
      <PanelBody>
        <PanelStep title={t.incomeInMonths}>
          <FigureRow label={t.incomeAssume} figure={kf.euro(row?.monthly ?? model.meanIncome)} figureSub={row ? t.insteadOf(kf.euro(model.meanIncome)) : undefined} />
          {from ? (
            <FigureRow
              label={t.incomeSavedThen(months.length > 1 ? `${model.monthYear(from)}–${model.monthYear(months.at(-1))}` : model.monthYear(from))}
              figure={kf.euro(savedThen)}
              figureSub={insteadSub(kf.euro(savedToday), kf.euro(savedThen), t)}
            />
          ) : null}
          <PanelNote>{t.incomeNote}</PanelNote>
        </PanelStep>
        <EndStep model={model} />
      </PanelBody>
    </>
  );
}

// --- „Als Budget übernehmen“ (frame 13) -------------------------------------------------------

function WhereCard({ icon, tone, title, children }: { icon: string; tone: Tone; title: string; children: ReactNode }) {
  return (
    <Card variant="top" tone={tone} label={title}>
      <CardHead icon={icon}>{title}</CardHead>
      {children}
    </Card>
  );
}

/** Frame 13: what the save changes and where, from the preview on screen; „Übernehmen“ sends
 * exactly that draft (POST /household-play/save), only once the preview has answered it. */
function AdoptPanel({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const p = useT(planning);
  const kf = useKitFormat();
  const { count, shown, today, withChanges, month, monthYear, fixed, base } = model;
  const answer = shown.answer;
  const ready = count > 0 && shown.body != null && !model.invalid;
  const arrow = (a: string, b: string) => t.arrow(a, b);
  const budget = answer?.budget ?? null;
  const before = answer?.budget_before ?? null;
  const classRows: { key: "need" | "want"; was: string; now: string }[] =
    budget && before
      ? (["need", "want"] as const).flatMap((key) => (budget[key] === before[key] ? [] : [{ key, was: before[key], now: budget[key] }]))
      : [];
  const from = fixed?.month ?? month;
  return (
    <>
      <PanelHead eyebrow={t.eyebrow} number={t.adoptCount(count)} tone="accent" chips={<Chip neutral>{t.adoptFrom(monthYear(from))}</Chip>} />
      <PanelBody>
        <h3 className="play-where-title">{t.adoptStep}</h3>
        <WhereCard icon="R" tone="up" title={t.whereReserve}>
          <FigureRow label={t.effReserve} figure={arrow(kf.euro(today.reserve?.target), kf.euro(withChanges.reserve?.target))} />
          <FigureRow label={t.reserveFull} figure={arrow(monthYear(reserveReached(today)), monthYear(reserveReached(withChanges)))} />
        </WhereCard>
        <WhereCard icon="Z" tone="up" title={t.whereGoal}>
          <FigureRow
            label={t.planFrom(kf.shortMonth(month))}
            figure={arrow(kf.euro(segmentAt(today, month)?.investable), kf.euro(segmentAt(withChanges, month)?.investable))}
          />
          {model.goalTarget ? (
            <FigureRow label={t.goalReachedRow} figure={arrow(monthYear(base.answer?.goal_reached), monthYear(answer?.goal_reached))} />
          ) : null}
        </WhereCard>
        {budget && before ? (
          <WhereCard icon="M" tone="cmo" title={t.whereBudget}>
            {classRows.map((row) => (
              <FigureRow key={row.key} label={lineLabel(p, row.key)} figure={arrow(kf.euro(row.was), kf.euro(row.now))} />
            ))}
            <FigureRow label={t.budgetTotal} figure={arrow(kf.euro(before.total), kf.euro(budget.total))} />
            <FigureRow label={t.budgetSaving} figure={arrow(kf.euro(before.saving), kf.euro(budget.saving))} />
          </WhereCard>
        ) : null}
        {(answer?.income_months ?? []).length > 0 && (answer?.changes ?? []).length === 0 ? (
          <WhereCard icon="E" tone="up" title={t.startIncome}>
            {(answer?.income_months ?? []).map((stretch) => (
              <FigureRow
                key={stretch.from_month}
                label={stretch.to_month ? `${monthYear(stretch.from_month)}–${monthYear(stretch.to_month)}` : t.fromShort(monthYear(stretch.from_month))}
                figure={kf.euro(stretch.income)}
                figureSub={stretch.saving != null ? t.plannedSaving(kf.euro(stretch.saving)) : undefined}
              />
            ))}
            <PanelNote>{t.budgetStays}</PanelNote>
          </WhereCard>
        ) : null}
        {!ready && count > 0 ? <PanelNote>{t.saveWait}</PanelNote> : null}
        {count === 0 ? <PanelNote>{t.saveNothing}</PanelNote> : null}
        {model.saveError != null ? <ErrorNotice error={model.saveError} /> : null}
        <Buttons>
          <Button onClick={() => void model.save()} disabled={!ready || model.saving}>
            {model.saving ? t.confirmBusy : t.confirm}
          </Button>
          <Button secondary onClick={model.detail.close} disabled={model.saving}>
            {t.cancel}
          </Button>
        </Buttons>
      </PanelBody>
    </>
  );
}

