"use client";

// Haushalt › Durchspielen's side panels (phase 10 §7.14, mockup 33e version 23 frames 7–13b):
// the goal with the changes (7, 7b), a row of „Was das bewirkt“ (9, 10), the editors of the four
// starting points (8 Wünsche and Notwendiges, 11 a one-off, 12 an income change), „Etwas
// ändern“, „Als Budget übernehmen“ (13, 13b) and the kept lines (5), each changed or taken back.
// Each step is a card (rule 9); every euro is the server's (D269), an "=" row drawn only when
// the server's parts add up to its total (reserveView.sumsTo), else the total is carried („↳“).
import { type ReactNode, useId, useState } from "react";

import type { components } from "@/api/types";
import { useT } from "@/i18n";
import { lineLabel, planning } from "@/i18n/planning";
import { playText } from "@/i18n/play";
import { reserveText } from "@/i18n/reserve";
import { ErrorNotice } from "@/lib/ErrorNotice";
import { HOUSEHOLD_GOAL } from "@/lib/planningRoutes";

import { DetailPanel, useChildLink } from "./DetailPanel";
import type { HouseholdLevers, HouseholdPlan } from "./healthShared";
import { OneOffs, planName, unsigned } from "./householdPlan";
import {
  type ChangeRow,
  ChangeRows,
  categoryName,
  FOLD_AT,
  goalReached,
  playedOf,
  type PlayModel,
  pointAt,
  reserveReached,
  segmentAt,
  StartRows,
} from "./householdPlay";
import { decimalInput, toMoneyString } from "./input";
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
  Footnotes,
  LinkCard,
  PanelBody,
  PanelHead,
  PanelNote,
  PanelStep,
  type Tone,
  useKitFormat,
  YearTable,
} from "./kit";
import { ALLOCATION_CATEGORY } from "./labels";
import { usePlanFormat } from "./planFormat";
import { fromMonthForAll, incomeRowChange, inForce, type IncomeRow, monthsBetween, negated, type PlayChanges, withIncome } from "./playDraft";
import { isNegative, isPositive, sumsTo } from "./reserveView";
import { SpendingPlaySection, type PlanPreview } from "./spendingPlay";

type AllocationCategory = components["schemas"]["AllocationCategory"];
type GoalPoint = components["schemas"]["GoalPoint"];

export function PlayPanels({ id, model }: { id: string; model: PlayModel }) {
  const t = useT(playText);
  const p = useT(planning);
  let title: ReactNode;
  let body: ReactNode;
  if (id.startsWith("zeile-")) {
    const key = id.slice("zeile-".length);
    title = t.linePanelTitle(categoryName(key));
    body = <LinePanel key={key} code={key} model={model} />;
  } else {
    switch (id) {
      case "ziel":
        title = model.savedGoal?.goal ? (model.count > 0 ? t.goalPanelTitle : t.goalPanelAsNow) : t.savedPanelTitle;
        body = model.savedGoal?.goal ? <GoalPanel model={model} /> : <SavedPanel model={model} />;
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
      case "need":
      case "want":
        title = t.classPanelTitle(lineLabel(p, id));
        body = <ClassPanel cls={id} model={model} />;
        break;
      case "einkommen":
        title = t.incomePanelTitle;
        body = <IncomePanel model={model} />;
        break;
      case "einmalig":
        title = t.oneOffPanelTitle;
        body = <OneOffPanel model={model} />;
        break;
      case "etwas":
        title = t.chooserTitle;
        body = <ChooserPanel model={model} />;
        break;
      case "uebernehmen":
        title = t.adoptTitle;
        body = <AdoptPanel model={model} />;
        break;
      case "gespeichert":
        title = t.savedTitle(model.keptRows.length);
        body = <KeptPanel model={model} />;
        break;
      default:
        return null;
    }
  }
  return (
    <DetailPanel title={title} backLabel={t.back} onClose={model.detail.close}>
      {body}
    </DetailPanel>
  );
}

// --- shared pieces ---------------------------------------------------------------------------

/** „Jun.–Okt.“: the closed months the means run over. */
function useSpan(model: PlayModel): string {
  const kf = useKitFormat();
  const months = model.windowMonths;
  const first = months[0];
  const last = months[months.length - 1];
  if (!first || !last) return "";
  return first === last ? kf.shortMonth(first) : `${kf.shortMonth(first)}–${kf.shortMonth(last)}`;
}

/** The month the saving's calculation reads: the first stretch of „Was das bewirkt“. */
function calcMonth(model: PlayModel): string {
  return model.periods[0]?.from ?? model.month;
}

function opOf(value: string): "+" | "−" {
  return isNegative(value) ? "−" : "+";
}

/** A row of what is less with the changes (the server's `…_less`): „−“ the amount, „+“ when it
 * is more; none when it is 0. */
function lessLine(key: string, label: string, value: string, euro: (value: string) => string): CalcLine[] {
  if (!isPositive(value) && !isNegative(value)) return [];
  return [{ key, op: isNegative(value) ? "+" : "−", label, value: euro(unsigned(value)) }];
}

/** Frames 7 and 9, step 1: today's saving, each change in force with what it saves (the
 * server's delta, its sign turned), and the saving with the changes. The "=" row only when the
 * parts add up to it; with a buffer they do not, and the result is carried. */
function useSavingLines(model: PlayModel, carried = false): CalcLine[] {
  const t = useT(playText);
  const kf = useKitFormat();
  const span = useSpan(model);
  const { plan, preview, ready, meanIncome } = model;
  const month = calcMonth(model);
  const savedToday = segmentAt(plan, month)?.investable ?? null;
  const withChanges = segmentAt(preview.plan, month)?.investable ?? null;
  const lines: CalcLine[] = [
    {
      key: "today",
      op: carried ? "carry" : "",
      label: carried ? t.savedToday : model.count > 0 ? t.savedToday : t.savedAvg(span),
      value: <span data-testid="saved-today">{kf.euro(savedToday)}</span>,
    },
  ];
  if (model.count === 0) return lines;
  const parts: string[] = [];
  const play: PlayChanges = ready.play.changes;
  for (const [code, change] of Object.entries(play.spending)) {
    if (change !== null && !inForce(month, change.from_month, change.to_month)) continue;
    const played = change === null ? playedOf(plan, code) : playedOf(preview.plan, code);
    if (!played) continue;
    const part = change === null ? played.delta : negated(played.delta);
    parts.push(part);
    lines.push({
      key: `s-${code}`,
      op: opOf(part),
      label: (
        <>
          {categoryName(code)}
          <span className="k-sub">
            {change === null ? t.backToMean : t.meanToPlanned(kf.euro(model.meanOf(code)).replace(/\s?€$/, ""), kf.euro(played.planned))}
          </span>
        </>
      ),
      value: kf.euro(unsigned(part)),
    });
  }
  const row = play.incomeRow;
  const typed = incomeRowChange(row, meanIncome);
  if (row && typed && inForce(month, typed.from_month, typed.to_month)) {
    parts.push(typed.monthly_net);
    lines.push({
      key: "income",
      op: opOf(typed.monthly_net),
      label: t.incomeTyped(kf.euro(row.monthly), kf.euro(meanIncome)),
      value: kf.euro(unsigned(typed.monthly_net)),
    });
  }
  const adds = sumsTo([savedToday, ...parts], withChanges);
  lines.push({
    key: "with",
    op: adds ? "=" : "carry",
    label: adds ? t.savedWith : t.savedAfterBuffer,
    value: kf.euro(withChanges),
    result: true,
  });
  return lines;
}

/** The lines of a figure per stretch of months (frame 9's „Je Zeitraum“): a table whose rows
 * e2e reads, today and with the changes. */
function PeriodTable({ effect, label, model, read }: { effect: string; label: string; model: PlayModel; read: (plan: HouseholdPlan, month: string) => string }) {
  const t = useT(playText);
  const lines = model.linesOf(read);
  if (lines.length < 2) return null;
  return (
    <PanelStep title={t.stepPeriods}>
      <div className="k-years play-periods" role="table" aria-label={t.periodsLabel(label)} data-effect-lines={effect}>
        <div className="k-year k-h" aria-hidden="true">
          <span>{t.colPeriod}</span>
          <b>{t.colHeute}</b>
          <b>{t.colWith}</b>
        </div>
        {lines.map((line, index) => (
          <div key={index} className="k-year" role="row">
            <span role="rowheader">{line.period}</span>
            <b role="cell">{line.today}</b>
            <b role="cell">{line.with}</b>
          </div>
        ))}
      </div>
    </PanelStep>
  );
}

/** „statt …“ under a figure, only when the changes move it. */
function insteadSub(today: string, withChanges: string, t: { insteadShort: (value: string) => string }): string | undefined {
  return today === withChanges ? undefined : t.insteadShort(today);
}

/** Today → with the changes, as the chips under a panel's number. */
function insteadChip(today: string, withChanges: string, t: { insteadShort: (value: string) => string }): ReactNode {
  return today === withChanges ? null : <Chip neutral>{t.insteadShort(today)}</Chip>;
}

// --- the goal (frames 7, 7b, 16) -------------------------------------------------------------

function GoalPanel({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const { savedGoal, preview, count, goalTarget, monthYear } = model;
  const today = goalReached(savedGoal);
  const withChanges = count > 0 ? goalReached(preview.goal) : today;
  const savingLines = useSavingLines(model);
  const month = calcMonth(model);
  const todayPath = savedGoal?.path ?? [];
  const withPath = count > 0 ? (preview.goal?.path ?? []) : todayPath;
  const savedSaving = segmentAt(model.plan, month)?.investable;
  const withSaving = segmentAt(preview.plan, month)?.investable;
  return (
    <>
      <PanelHead
        eyebrow={t.eyebrow}
        number={monthYear(withChanges)}
        tone="up"
        chips={goalTarget ? <Chip tone="up">{t.goalReached(goalTarget)}</Chip> : null}
      />
      <PanelBody>
        <PanelStep title={t.step1Saving}>
          <Calc lines={savingLines} label={t.step1Saving} />
        </PanelStep>
        <PanelStep title={t.step2Years(goalTarget ?? "")}>
          <PanelNote>{t.startValue(kf.euro(savedGoal?.value_today))}</PanelNote>
          <TwoLineChart
            today={todayPath}
            withChanges={withPath}
            target={savedGoal?.target ?? null}
            targetLabel={goalTarget ?? ""}
            label={t.chartLabel}
          />
          <p className="play-legend">
            <span>
              <Dot tone="up" /> {t.legendWith(kf.euro(withSaving))}
            </span>
            <span>
              <Dot tone="go" /> {t.legendToday(kf.euro(savedSaving))}
            </span>
          </p>
          <YearRows today={todayPath} withChanges={withPath} reached={[monthYear(today), monthYear(withChanges)]} />
          <PanelNote>
            {t.ratesNote} <a href={`${HOUSEHOLD_GOAL}#d-ziel-basis`}>{t.ratesLink} ›</a>
          </PanelNote>
        </PanelStep>
      </PanelBody>
    </>
  );
}

/** Frame 7's table: each 31 December on the way (the goal's path, today and with the changes),
 * folded past five rows (7b's „Alle Jahre zeigen“), then the row where the goal is reached. */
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

/** Frame 7's chart: the way with the changes (solid) and today's (dashed) up to the goal, its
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
  const p = useT(planning);
  const span = useSpan(model);
  const lines = useSavingLines(model, true);
  const month = calcMonth(model);
  const today = kf.euro(segmentAt(model.plan, month)?.investable);
  const withChanges = kf.euro(segmentAt(model.preview.plan, month)?.investable);
  // Frame 9, step 1: today's saving as Reserve's panel splits it, each savings plan and the rest
  // on the accounts (approved section 3), "=" only when the server's parts add up to it.
  const r = useT(reserveText);
  const data = model.ready.data;
  const plans = model.plan.plans ?? [];
  const generic = data.mode === "generic";
  const rest = model.plan.investable_left ?? null;
  const todayLines: CalcLine[] = generic
    ? plans.length > 0
      ? [{ key: "plans", op: "", label: r.plansTogether, value: kf.euro(model.plan.already_invested) }]
      : []
    : plans.map((plan, index) => ({
        key: plan.key,
        op: index === 0 ? "" : "+",
        label: r.planRow(planName(plan, data.accounts, p)),
        value: kf.euro(plan.monthly),
      }));
  if (rest != null) {
    todayLines.push({
      key: "rest",
      op: todayLines.length === 0 ? (isNegative(rest) ? "−" : "") : isNegative(rest) ? "−" : "+",
      label: r.restRow,
      value: kf.euro(unsigned(rest)),
    });
  }
  const parts = generic ? [plans.length > 0 ? model.plan.already_invested : "0", rest] : [...plans.map((plan) => plan.monthly), rest];
  const savedToday = segmentAt(model.plan, month)?.investable ?? null;
  const shownToday = model.count === 0 ? <span data-testid="saved-today">{today}</span> : today;
  todayLines.push(
    todayLines.length > 0 && sumsTo(parts, savedToday)
      ? { key: "saved", op: "=", label: t.savedToday, value: shownToday }
      : { key: "saved", op: todayLines.length > 0 ? "carry" : "", label: t.savedToday, value: shownToday, result: true },
  );
  return (
    <>
      <PanelHead eyebrow={t.eyebrow} number={withChanges} tone="up" chips={insteadChip(today, withChanges, t)} />
      <PanelBody>
        <PanelStep title={t.stepToday(span)}>
          <Calc lines={todayLines} label={t.stepToday(span)} />
        </PanelStep>
        {model.count > 0 ? (
          <PanelStep title={t.stepWith}>
            <Calc lines={lines} label={t.stepWith} />
          </PanelStep>
        ) : null}
        <PeriodTable effect="investable" label={t.savedPanelTitle} model={model} read={(plan, m) => kf.euro(segmentAt(plan, m)?.investable)} />
      </PanelBody>
    </>
  );
}

function RatePanel({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const f = usePlanFormat();
  const month = calcMonth(model);
  const today = f.ratio(segmentAt(model.plan, month)?.rate);
  const withChanges = f.ratio(segmentAt(model.preview.plan, month)?.rate);
  return (
    <>
      <PanelHead eyebrow={t.eyebrow} number={withChanges} tone="up" chips={insteadChip(today, withChanges, t)} />
      <PanelBody>
        <PanelStep title={t.ratePanelTitle}>
          <FigureRow label={t.colHeute} figure={today} />
          <FigureRow label={t.rateWith} figure={withChanges} />
          <PanelNote>{t.rateNote}</PanelNote>
        </PanelStep>
        <PeriodTable effect="rate" label={t.ratePanelTitle} model={model} read={(plan, m) => f.ratio(segmentAt(plan, m)?.rate)} />
      </PanelBody>
    </>
  );
}

/** Frame 10: the reserve target as Reserve's panel computes it (approved section 3), with the
 * changes; a wishes change leaves it as it is, and the panel says so. */
function ReservePanel({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const f = usePlanFormat();
  const shown = model.preview.plan;
  const reserve = shown.reserve ?? null;
  const today = kf.euro(model.plan.reserve?.target);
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
      <PanelHead
        eyebrow={t.eyebrow}
        number={withChanges}
        tone="up"
        chips={<Chip neutral>{today === withChanges ? t.reserveStays : t.insteadShort(today)}</Chip>}
      />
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
            figureSub={insteadSub(model.monthYear(reserveReached(model.plan)), model.monthYear(reserveReached(model.preview.plan)), t)}
          />
          <PanelNote>{t.wantsNote}</PanelNote>
        </PanelStep>
      </PanelBody>
    </>
  );
}

function NetWorthPanel({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const today = model.plan.projection?.points ?? [];
  const withChanges = model.preview.plan.projection?.points ?? [];
  const end = pointAt(model.preview.plan, model.endYear);
  const endToday = pointAt(model.plan, model.endYear);
  const rows = withChanges.map((point) => ({
    key: point.on,
    year: `${kf.shortMonth(point.on)} ${point.on.slice(0, 4)}`,
    a: kf.euro(today.find((p) => p.on === point.on)?.total),
    b: kf.euro(point.total),
  }));
  return (
    <>
      <PanelHead eyebrow={t.eyebrow} number={kf.euro(end?.total)} tone="up" chips={insteadChip(kf.euro(endToday?.total), kf.euro(end?.total), t)} />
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

// --- the editors (frames 8, 11, 12) ----------------------------------------------------------

/** The goal's month with the draft as a panel's head (frames 11, 12), else the saving. */
function DraftHead({ model, label }: { model: PlayModel; label: string }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const { savedGoal, preview, monthYear } = model;
  if (savedGoal?.goal) {
    const today = goalReached(savedGoal);
    const withChanges = model.count > 0 ? goalReached(preview.goal) : today;
    const moved = today && withChanges ? monthsBetween(withChanges, today) : 0;
    const word = moved > 0 ? t.monthsEarlier(moved) : moved < 0 ? t.monthsLater(-moved) : t.sameMonth;
    return <PanelHead eyebrow={t.eyebrow} number={monthYear(withChanges)} tone={moved < 0 ? "warn" : "up"} chips={<Chip neutral>{`${label} · ${word}`}</Chip>} />;
  }
  const month = calcMonth(model);
  return (
    <PanelHead
      eyebrow={t.eyebrow}
      number={kf.euro(segmentAt(preview.plan, month)?.investable)}
      tone="up"
      chips={<Chip neutral>{t.savedWith}</Chip>}
    />
  );
}

/** Frame 8: a class's categories with their means, the fields to assume an amount (each with its
 * own months, Q-O184, and „Für alle übernehmen“), and what changes. */
function ClassPanel({ cls, model }: { cls: "need" | "want"; model: PlayModel }) {
  const t = useT(playText);
  const p = useT(planning);
  const kf = useKitFormat();
  const f = usePlanFormat();
  const ids = useId();
  const { plan, ready, levers, preview } = model;
  const line = model.lineOf(cls);
  const span = useSpan(model);
  const name = lineLabel(p, cls);
  const codes = line?.codes ?? [];
  const inClass = new Set<string>(codes.map((code) => code.category));
  const inPlay = new Set<string>(
    (plan.spending_play?.groups ?? []).flatMap((group) => group.rows.filter((row) => inClass.has(row.code)).map((row) => row.code)),
  );
  const readOnly = codes.filter((code) => !inPlay.has(code.category));
  const changed = (levers.spending_changes ?? []).filter((change) => model.classOf(change.code) === cls);
  const [allFrom, setAllFrom] = useState(model.firstMonth);
  const spendingPreview: PlanPreview = { withChanges: preview.plan, error: preview.error, pending: preview.pending };
  const tone: Tone = cls === "need" ? "cn" : "cw";
  // The class in the budget before and after „Als Budget übernehmen“ (POST
  // /household-plan/play-effects): the lines the lasting changes move, then the new total.
  const budget = model.count > 0 ? (model.effects?.budget ?? null) : null;
  const before = budget ? (cls === "need" ? budget.before.need : budget.before.want) : null;
  const after = budget ? (cls === "need" ? budget.after.need : budget.after.want) : null;
  const moved = (budget?.changes ?? []).filter((line) => line.fixed_key == null && line.budget_class === cls);
  const classMoved = before != null && after != null && moved.length > 0;
  const budgetLines: CalcLine[] = classMoved
    ? [
        { key: "before", op: "", label: t.classInBudget(name), value: kf.euro(before) },
        ...moved.map((line) => ({ key: line.key, op: opOf(line.difference), label: categoryName(line.key), value: kf.euro(unsigned(line.difference)) })),
        sumsTo([before, ...moved.map((line) => line.difference)], after)
          ? { key: "after", op: "=" as const, label: t.classMonthly(name), value: kf.euro(after) }
          : { key: "after", op: "carry" as const, label: t.classMonthly(name), value: kf.euro(after), result: true },
      ]
    : [];
  const whatIfs = classMoved ? changed.filter((change) => change.to_month != null) : changed;
  const todayRows = codes.map((code) => (
    <FigureRow key={code.category} lead={<Dot tone={tone} />} label={categoryName(code.category)} figure={kf.euro(code.monthly)} />
  ));
  return (
    <>
      <PanelHead
        eyebrow={t.eyebrow}
        number={classMoved ? kf.euro(after) : kf.euro(line?.monthly)}
        tone={tone}
        chips={
          <Chip neutral>
            {classMoved ? t.insteadShort(kf.euro(before)) : changed.length > 0 ? t.classChanged(changed.length) : t.classMean(kf.euro(line?.monthly))}
          </Chip>
        }
      />
      <PanelBody>
        <PanelStep title={t.classToday(name, span)}>
          <Fold
            openLabel={t.allCategories(todayRows.length)}
            closeLabel={t.fewer}
            more={todayRows.length > FOLD_AT ? todayRows.slice(4) : undefined}
          >
            {todayRows.length > FOLD_AT ? todayRows.slice(0, 4) : todayRows}
          </Fold>
        </PanelStep>
        <PanelStep title={t.classAssume}>
          <SpendingPlaySection
            saved={plan}
            windowMonths={model.windowMonths}
            preview={spendingPreview}
            draft={levers}
            setDraft={model.setLevers}
            onValidity={model.setInvalid}
            only={inPlay}
          />
          {readOnly.length > 0 ? (
            <ul className="play-list">
              {readOnly.map((code) => (
                <li key={code.category}>
                  <span>{ALLOCATION_CATEGORY[code.category as AllocationCategory] ?? code.category}</span>
                  <span className="num">{f.money(code.monthly)}</span>
                  <span className="muted">{t.notPlayable}</span>
                </li>
              ))}
            </ul>
          ) : null}
          <div className="play-from">
            <label htmlFor={`${ids}-from`}>{t.fromAll}</label>
            <select id={`${ids}-from`} value={allFrom} onChange={(event) => setAllFrom(event.target.value)}>
              {model.futureMonths.map((m) => (
                <option key={m} value={m}>
                  {f.month(m)}
                </option>
              ))}
            </select>
            <Button
              secondary
              disabled={model.count === 0}
              onClick={() => {
                ready.play.set((previous) => fromMonthForAll(previous, allFrom));
                ready.play.bump();
              }}
            >
              {t.applyAll}
            </Button>
            <span className="muted play-hint">{t.applyAllHint}</span>
          </div>
        </PanelStep>
        {changed.length > 0 ? (
          <PanelStep title={t.classWith(name)}>
            {classMoved ? <Calc lines={budgetLines} label={t.classWith(name)} /> : null}
            {whatIfs.map((change) => {
              const played = playedOf(preview.plan, change.code) ?? playedOf(plan, change.code);
              return (
                <FigureRow
                  key={change.code}
                  lead={<Dot tone={tone} />}
                  label={categoryName(change.code)}
                  sub={played ? t.meanToPlanned(kf.euro(model.meanOf(change.code)), kf.euro(played.planned)) : undefined}
                  figure={played ? kf.signedEuro(played.delta) : "–"}
                />
              );
            })}
          </PanelStep>
        ) : null}
        <LinkCard link={{ href: `/household#d-budget-${cls}` }} label={t.categoriesSpending} sub={`${t.monat} ${t.categoriesWhere(name)}`} />
      </PanelBody>
    </>
  );
}

/** Frame 12: more or less income a month, from and until a month. */
function IncomePanel({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const { ready, plan, preview, saved, meanIncome, endYear } = model;
  const row = ready.play.changes.incomeRow;
  const from = row?.from ?? model.firstMonth;
  const period = row ? (row.to ? `${kf.shortMonth(row.from)}–${kf.shortMonth(row.to)} ${row.to.slice(0, 4)}` : t.fromShort(model.monthYear(row.from))) : "";
  return (
    <>
      <DraftHead model={model} label={t.incomeHead} />
      <PanelBody>
        <PanelStep title={t.incomeAssume}>
          <IncomeRowField
            saved={saved}
            changes={ready.play.changes}
            meanIncome={meanIncome}
            months={model.futureMonths}
            first={model.firstMonth}
            onChange={(update) => ready.play.set(update)}
          />
        </PanelStep>
        {row && incomeRowChange(row, meanIncome) ? (
          <PanelStep title={t.incomeInMonths}>
            <FigureRow label={t.savedToday} figure={kf.euro(segmentAt(plan, from)?.investable)} />
            <FigureRow label={t.incomeSavedThen(period)} figure={kf.euro(segmentAt(preview.plan, from)?.investable)} />
          </PanelStep>
        ) : null}
        <EndStep model={model} year={endYear} />
      </PanelBody>
    </>
  );
}

function EndStep({ model, year }: { model: PlayModel; year: string | null }) {
  const t = useT(playText);
  const kf = useKitFormat();
  if (model.count === 0) return null;
  const today = pointAt(model.plan, year);
  const withChanges = pointAt(model.preview.plan, year);
  const title = t.endStep(withChanges?.on.slice(0, 4) ?? year ?? "");
  // POST /household-plan/play-effects: the year end today less with the changes, split as the
  // projection's change is (paid in, on the accounts, the return on it, the flat and loans)
  const split = today ? ((model.effects?.year_ends ?? []).find((y) => y.on === today.on) ?? null) : null;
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
      {model.savedGoal?.goal ? (
        <FigureRow label={t.goalReachedRow} figure={model.monthYear(goalReached(model.preview.goal))} figureSub={insteadSub(model.monthYear(goalReached(model.savedGoal)), model.monthYear(goalReached(model.preview.goal)), t)} />
      ) : null}
    </PanelStep>
  );
}

/** Frame 11: a one-off, its month and amount; the reserve and the net worth with it. */
function OneOffPanel({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const dip = model.count > 0 ? (model.effects?.reserve_dip ?? null) : null;
  // the one-off the server's dip starts at: the first expense in the coming months
  const first =
    (model.levers.one_offs ?? [])
      .filter((o) => o.amount.startsWith("-") && model.futureMonths.includes(o.month))
      .sort((a, b) => a.month.localeCompare(b.month))[0] ?? null;
  const dipLines: CalcLine[] =
    dip && first
      ? [
          { key: "today", op: "", label: t.dipToday, value: kf.euro(dip.start) },
          { key: "one-off", op: opOf(first.amount), label: t.dipOneOff(model.monthYear(first.month)), value: kf.euro(unsigned(first.amount)) },
          dip.month === first.month && sumsTo([dip.start, first.amount], dip.low)
            ? { key: "low", op: "=", label: t.dipIn(model.monthYear(dip.month)), value: kf.euro(dip.low) }
            : { key: "low", op: "carry", label: t.dipLowest(model.monthYear(dip.month)), value: kf.euro(dip.low), result: true },
        ]
      : [];
  return (
    <>
      <DraftHead model={model} label={t.oneOffHead} />
      <PanelBody>
        <PanelStep title={t.oneOffStep}>
          <OneOffs data={model.ready.data} draft={model.levers} setDraft={model.setLevers} />
        </PanelStep>
        {model.count > 0 ? (
          <PanelStep title={t.oneOffReserveStep}>
            {dipLines.length > 0 && dip ? (
              <>
                <Calc lines={dipLines} label={t.oneOffReserveStep} />
                <FigureRow label={`↳ ${t.dipFull}`} figure={model.monthYear(dip.full_again)} />
              </>
            ) : null}
            <FigureRow
              label={t.reserveFullMonth}
              figure={model.monthYear(reserveReached(model.preview.plan))}
              figureSub={insteadSub(model.monthYear(reserveReached(model.plan)), model.monthYear(reserveReached(model.preview.plan)), t)}
            />
          </PanelStep>
        ) : null}
        <EndStep model={model} year={model.endYear} />
      </PanelBody>
    </>
  );
}

function ChooserPanel({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const link = useChildLink(model.detail);
  return (
    <>
      <PanelHead eyebrow={t.eyebrow} />
      <PanelBody>
        <PanelStep title={t.chooserStep}>
          <StartRows model={model} link={link} />
        </PanelStep>
      </PanelBody>
    </>
  );
}

function KeptPanel({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const link = useChildLink(model.detail);
  return (
    <>
      <PanelHead eyebrow={t.eyebrow} number={String(model.keptRows.length)} tone="accent" chips={<Chip neutral>{t.savedSub}</Chip>} />
      <PanelBody>
        <PanelStep title={t.savedPanelList}>
          <ChangeRows rows={model.keptRows} link={link} />
          <PanelNote>{t.savedPanelNote}</PanelNote>
        </PanelStep>
      </PanelBody>
    </>
  );
}

// --- „Als Budget übernehmen“ (frames 13, 13b) ------------------------------------------------

function WhereCard({ icon, tone, title, children }: { icon: string; tone: Tone; title: string; children: ReactNode }) {
  return (
    <Card variant="top" tone={tone} label={title} className="play-where">
      <CardHead icon={icon}>{title}</CardHead>
      <div className="k-rows">{children}</div>
    </Card>
  );
}

function AdoptPanel({ model }: { model: PlayModel }) {
  const t = useT(playText);
  const p = useT(planning);
  const kf = useKitFormat();
  const { adopt, monthYear } = model;
  // Behind the collision dialog and after a failed budget write the draft is already kept, so
  // the panel shows on what it showed when „Übernehmen“ was pressed.
  const view = (model.count === 0 ? adopt.shown : null) ?? {
    count: model.count,
    plan: model.plan,
    savedGoal: model.savedGoal,
    levers: model.levers,
    preview: model.preview,
    effects: model.effects,
    changes: model.ready.play.changes,
    month: calcMonth(model),
  };
  const { plan, preview, savedGoal, count, levers, effects, changes } = view;
  const { month } = view;
  const starts = [
    ...Object.values(changes.spending).flatMap((change) => (change ? [change.from_month] : [])),
    ...(changes.incomeRow ? [changes.incomeRow.from] : []),
  ].sort();
  const from = starts[0] ?? model.firstMonth;
  const arrow = (a: string, b: string) => t.arrow(a, b);
  const lasting = (levers.spending_changes ?? []).filter((change) => change.to_month == null);
  const buttons = (
    <Buttons>
      <Button onClick={() => void adopt.confirm()} disabled={adopt.busy || (count === 0 && !adopt.pending) || model.invalid}>
        {adopt.busy ? t.confirmBusy : adopt.pending ? t.adoptRetry : t.confirm}
      </Button>
      <Button secondary onClick={model.detail.close} disabled={adopt.busy}>
        {t.cancel}
      </Button>
    </Buttons>
  );
  if (count === 0) {
    return (
      <>
        <PanelHead eyebrow={t.eyebrow} />
        <PanelBody>
          {adopt.pending ? <PanelNote>{t.adoptFailed}</PanelNote> : null}
          {adopt.error != null ? <ErrorNotice error={adopt.error} /> : null}
          {buttons}
        </PanelBody>
      </>
    );
  }
  const reserveToday = plan.reserve?.target;
  const reserveWith = preview.plan.reserve?.target;
  // a row with no figure on either side is left out (never „– → –“)
  const planToday = segmentAt(plan, month)?.investable;
  const planWith = segmentAt(preview.plan, month)?.investable;
  // 33e frames 13 and 13b: the budget before and after, as adopt-changes would write it (POST
  // /household-plan/play-effects); each class only when it moves.
  const budget = effects?.budget ?? null;
  const classRows = budget
    ? (["need", "want"] as const).flatMap((cls) => {
        const was = cls === "need" ? budget.before.need : budget.before.want;
        const now = cls === "need" ? budget.after.need : budget.after.want;
        return was === now ? [] : [<FigureRow key={cls} label={lineLabel(p, cls)} figure={arrow(kf.euro(was), kf.euro(now))} />];
      })
    : [];
  return (
    <>
      <PanelHead eyebrow={t.eyebrow} number={t.adoptCount(count)} tone="accent" chips={<Chip neutral>{t.adoptFrom(monthYear(from))}</Chip>} />
      <PanelBody>
        <h3 className="play-where-title">{t.adoptStep}</h3>
        <WhereCard icon="R" tone="up" title={t.whereReserve}>
          {reserveToday == null && reserveWith == null ? null : (
            <FigureRow label={t.effReserve} figure={arrow(kf.euro(reserveToday), kf.euro(reserveWith))} />
          )}
          <FigureRow label={t.reserveFull} figure={arrow(monthYear(reserveReached(plan)), monthYear(reserveReached(preview.plan)))} />
        </WhereCard>
        <WhereCard icon="Z" tone="up" title={t.whereGoal}>
          {planToday == null && planWith == null ? null : (
            <FigureRow label={t.planFrom(kf.shortMonth(month))} figure={arrow(kf.euro(planToday), kf.euro(planWith))} />
          )}
          {savedGoal?.goal ? (
            <FigureRow label={t.goalReachedRow} figure={arrow(monthYear(goalReached(savedGoal)), monthYear(goalReached(preview.goal)))} />
          ) : null}
        </WhereCard>
        <WhereCard icon="M" tone="cmo" title={adopt.folds ? t.whereBudget : t.whereOnlyHere}>
          {adopt.folds && budget ? (
            <>
              {classRows}
              <FigureRow label={t.budgetTotal} figure={arrow(kf.euro(budget.before.total), kf.euro(budget.after.total))} />
              <FigureRow label={t.budgetSaving} figure={arrow(kf.euro(budget.before.saving), kf.euro(budget.after.saving))} />
            </>
          ) : adopt.folds ? (
            lasting.map((change) => {
              const played = playedOf(preview.plan, change.code) ?? playedOf(plan, change.code);
              return (
                <FigureRow
                  key={change.code}
                  label={`${categoryName(change.code)} · ${lineLabel(p, model.classOf(change.code))}`}
                  figure={arrow(kf.euro(model.meanOf(change.code)), kf.euro(played?.planned ?? change.monthly))}
                />
              );
            })
          ) : (
            <PanelNote>{t.budgetNothing}</PanelNote>
          )}
        </WhereCard>
        <Footnotes notes={[{ text: t.budgetNote }]} />
        {adopt.pending ? <PanelNote>{t.adoptFailed}</PanelNote> : null}
        {adopt.error != null ? <ErrorNotice error={adopt.error} /> : null}
        {buttons}
      </PanelBody>
    </>
  );
}

// --- a kept budget line (frame 5) ------------------------------------------------------------

function LinePanel({ code, model }: { code: string; model: PlayModel }) {
  const t = useT(playText);
  const kf = useKitFormat();
  const ids = useId();
  const budget = model.fixed?.saved ?? null;
  const usual = (model.fixed?.proposal?.categories ?? []).find((c) => c.key === code)?.usual ?? null;
  const amount = budget?.amounts?.[code as AllocationCategory] ?? null;
  const [text, setText] = useState(amount ? decimalInput(amount) : "");
  const [error, setError] = useState<string | null>(null);
  if (!budget || amount == null) return null;
  const save = (value: string) =>
    void model.saveLine(code, value).then((saved) => {
      if (saved) model.detail.close();
    });
  return (
    <>
      <PanelHead
        eyebrow={t.eyebrow}
        number={kf.euro(amount)}
        tone={model.classOf(code) === "need" ? "cn" : "cw"}
        chips={
          <>
            {usual ? <Chip neutral>{t.insteadOf(kf.euro(usual))}</Chip> : null}
            <Chip neutral>{t.lineInBudget(model.monthYear(budget.from_month))}</Chip>
          </>
        }
      />
      <PanelBody>
        <PanelStep title={t.lineSaved}>
          <FigureRow label={t.lineUsual} figure={kf.euro(usual)} />
          <FigureRow label={t.lineSaved} figure={kf.euro(amount)} />
        </PanelStep>
        <PanelStep title={t.lineNew}>
          <form
            className="play-line-form"
            aria-label={t.lineNew}
            onSubmit={(event) => {
              event.preventDefault();
              const parsed = toMoneyString(text);
              if (!parsed.ok) {
                setError(parsed.message);
                return;
              }
              setError(null);
              save(parsed.value);
            }}
          >
            <span className="spending-play-input">
              <input
                id={`${ids}-amount`}
                type="text"
                inputMode="decimal"
                aria-label={t.lineNew}
                aria-invalid={error ? true : undefined}
                value={text}
                onChange={(event) => setText(event.target.value)}
              />
              <span aria-hidden="true">€</span>
            </span>
            {error ? <span className="field-errors">{error}</span> : null}
            <Buttons>
              <Button type="submit" disabled={model.lineBusy}>
                {t.lineSave}
              </Button>
              {usual ? (
                <Button secondary disabled={model.lineBusy} onClick={() => save(usual)}>
                  {t.lineTakeBack}
                </Button>
              ) : null}
            </Buttons>
          </form>
          <PanelNote>{t.lineNote}</PanelNote>
          {model.lineError != null ? <ErrorNotice error={model.lineError} /> : null}
        </PanelStep>
      </PanelBody>
    </>
  );
}

// --- the income field (§7.10 (a) 3) ----------------------------------------------------------

function IncomeRowField({
  saved,
  changes,
  meanIncome,
  months,
  first,
  onChange,
}: {
  saved: HouseholdLevers;
  changes: PlayChanges;
  meanIncome: string | null;
  months: string[];
  first: string;
  onChange: (update: (previous: PlayChanges) => PlayChanges) => void;
}) {
  const t = useT(playText);
  const p = useT(planning);
  const f = usePlanFormat();
  const ids = useId();
  const row = changes.incomeRow;
  const [text, setText] = useState(row ? decimalInput(row.monthly) : "");
  const [error, setError] = useState<string | null>(null);
  const kept = changes.income ?? saved.income_changes ?? [];

  const set = (patch: Partial<IncomeRow> & { text?: string }) => {
    const nextText = patch.text ?? text;
    setText(nextText);
    if (nextText.trim() === "") {
      setError(null);
      onChange((previous) => {
        const next = { ...previous };
        delete next.incomeRow;
        return next;
      });
      return;
    }
    const parsed = toMoneyString(nextText);
    if (!parsed.ok) {
      setError(parsed.message);
      return;
    }
    setError(null);
    onChange((previous) => {
      const base = previous.incomeRow ?? { monthly: parsed.value, from: first, to: null };
      const from = patch.from ?? base.from;
      const to = patch.to !== undefined ? patch.to : base.to;
      return { ...previous, incomeRow: { monthly: parsed.value, from, to: to && to < from ? null : to } };
    });
  };

  const label = t.netIncome;
  return (
    <div className="play-income">
      <FigureRow label={t.colHeute} figure={f.money(meanIncome)} />
      <span className="spending-play-input">
        <input
          id={`${ids}-income`}
          type="text"
          inputMode="decimal"
          aria-label={t.assumedLabel(label)}
          aria-invalid={error ? true : undefined}
          placeholder={t.asToday}
          value={text}
          onChange={(event) => set({ text: event.target.value })}
        />
        <span aria-hidden="true">€</span>
      </span>
      {error ? <span className="field-errors">{error}</span> : null}
      {row ? (
        <span className="play-months">
          <label className="inline">
            {t.rowFrom}
            <select aria-label={t.fromLabel(label)} value={row.from} onChange={(event) => set({ from: event.target.value })}>
              {months.map((m) => (
                <option key={m} value={m}>
                  {f.month(m)}
                </option>
              ))}
            </select>
          </label>
          <label className="inline">
            {t.rowTo}
            <select aria-label={t.toLabel(label)} value={row.to ?? ""} onChange={(event) => set({ to: event.target.value || null })}>
              <option value="">{t.rowToOpen}</option>
              {months
                .filter((m) => m >= row.from)
                .map((m) => (
                  <option key={m} value={m}>
                    {f.month(m)}
                  </option>
                ))}
            </select>
          </label>
        </span>
      ) : null}
      {kept.length > 0 ? (
        <div className="play-saved-income">
          <p className="muted">{t.savedIncome}</p>
          <ul className="play-list">
            {kept.map((change, index) => (
              <li key={`${change.from_month}-${index}`}>
                <span>
                  {f.signedEuro(change.monthly_net)} · {p.incomeSpan(f.month(change.from_month), change.to_month ? f.month(change.to_month) : null)}
                </span>{" "}
                <button
                  type="button"
                  className="link"
                  onClick={() => onChange((previous) => withIncome(saved, previous, kept.filter((_, i) => i !== index)))}
                >
                  {t.remove}
                </button>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}

export type { ChangeRow };
