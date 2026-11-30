"use client";

// Übersicht's card „Finanzielle Gesundheit“ and its two panels (phase 10 §7.14, mockup 33k):
// - the card (frames 1, 2, 2b, 2c): the verdict's word with its dot, the server's line, and the
//   three figures as small tiles, each with its state's dot; below three closed months the word
//   „Noch zu wenig Daten“ smaller and the month of the first verdict (`first_verdict`);
// - the panel (frames 5, 6, 7, `#d-kachel-gesundheit`): one step per question with its short
//   calculation from the read-only lines of GET /health's verdict (VerdictPart's `income_mean` …
//   `income_year`, never the stored key figures), the server's headline and the limits used, a
//   link to Haushalt › Reserve and to the panel „Grenzen“; below three months why there is no
//   verdict yet and what keeps the months open (the verdict's to-dos with their buttons);
// - the panel „Grenzen“ (frame 8, `#d-kachel-grenzen`): the limits of the three questions, edited
//   through the same draft and save as Haushalt's sheet „Ampel-Grenzen festlegen“
//   (limitsEditor.ts), „Speichern“ and „Auf Standard“.
// Every figure is the server's; this file only formats and picks (D269).
import { type FormEvent, type ReactNode, useCallback, useId } from "react";

import { useT } from "@/i18n";
import { overviewHealth as catalogue } from "@/i18n/overviewHealth";
import { verdictText } from "@/i18n/verdict";
import { ErrorNotice } from "@/lib/ErrorNotice";
import { HOUSEHOLD_RESERVE } from "@/lib/planningRoutes";

import { type Detail, useChildLink } from "./DetailPanel";
import { currentDefault, formatOneDecimal, type Health, type HealthTodo, loadScenarioHistory, type MarkedFigure } from "./healthShared";
import { HealthTodoList } from "./healthFigures";
import {
  Button,
  Buttons,
  Calc,
  type CalcLine,
  Card,
  CardHead,
  FigureRow,
  type FigureTile,
  FigureTiles,
  Fn,
  type Footnote,
  Footnotes,
  LimitLine,
  LinkCard,
  LinkRow,
  PanelBody,
  PanelHead,
  PanelNote,
  PanelStep,
  RowList,
  type Status,
  StatusWord,
  type Tone,
  useKitFormat,
} from "./kit";
import { type LimitDraft, type LimitsEditor, useLimitsEditor, VERDICT_FIGURES } from "./limitsEditor";
import { type PlanFormat, usePlanFormat } from "./planFormat";
import { Loading } from "./ui";
import { type Loaded, useLoad } from "./useLoad";
import { limitsShown, type Verdict, type VerdictPart, wordText } from "./verdict";

type T = (typeof catalogue)["de"];

/** The panel ids this file opens on Übersicht. */
export const HEALTH_ID = "gesundheit";
export const LIMITS_ID = "grenzen";

const WORD_STATUS: Record<Verdict["word"], Status> = {
  very_good: "good",
  good: "ok",
  strained: "strained",
  too_little_data: "none",
};

const WORD_TONE: Record<Verdict["word"], Tone> = {
  very_good: "up",
  good: "warn",
  strained: "down",
  too_little_data: "muted",
};

export function partStatus(part: VerdictPart): Status {
  switch (part.state) {
    case "good":
      return "good";
    case "ok":
      return "ok";
    case "strained":
      return "strained";
    default:
      return "none";
  }
}

const ICON = (
  <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    <path d="M3 12h4l2.5-6 4 12 2.5-6H21" />
  </svg>
);

function partOf(verdict: Verdict, figure: MarkedFigure): VerdictPart | undefined {
  return (verdict.parts ?? []).find((part) => part.figure === figure);
}

/** A part's figure on its tile: the reserve in months („6,0 Mon.“), the others a whole percent. */
function tileValue(t: T, p: PlanFormat, part: VerdictPart | undefined): string {
  if (!part) return "–";
  if (part.figure === "reserve") return part.months != null ? t.monthsShort(formatOneDecimal(part.months)) : "–";
  if (part.no_loan) return "–";
  return part.value != null ? p.wholePercent(part.value) : "–";
}

const TILES: { figure: MarkedFigure; label: (t: T) => string }[] = [
  { figure: "savings_rate", label: (t) => t.tileSavings },
  { figure: "reserve", label: (t) => t.tileReserve },
  { figure: "debt_service_ratio", label: (t) => t.tileDebt },
];

/** The card „Finanzielle Gesundheit ›“ (33k frames 1, 2, 2b, 2c). */
export function HealthCard({ health, detail, className }: { health: Loaded<Health>; detail: Detail; className?: string }) {
  const t = useT(catalogue);
  const tv = useT(verdictText);
  const p = usePlanFormat();
  const kf = useKitFormat();
  const verdict = health.data?.verdict ?? null;
  const tone = verdict ? WORD_TONE[verdict.word] : "muted";
  let body: ReactNode = <span className="k-one">{health.data === undefined && !health.error ? "…" : "–"}</span>;
  if (verdict) {
    const few = verdict.word === "too_little_data";
    body = (
      <>
        <StatusWord status={WORD_STATUS[verdict.word]} small={few}>
          {wordText(tv, verdict.word)}
        </StatusWord>
        <span className="k-one">{few && verdict.first_verdict ? t.firstVerdict(kf.monthName(verdict.first_verdict)) : verdict.line}</span>
        {few ? null : (
          <FigureTiles
            label={t.figuresLabel}
            tiles={TILES.map(({ figure, label }): FigureTile => {
              const part = partOf(verdict, figure);
              return { key: figure, value: tileValue(t, p, part), label: label(t), status: part ? partStatus(part) : "none" };
            })}
          />
        )}
      </>
    );
  }
  return (
    <Card variant="top" tone={tone} link={detail.linkProps(HEALTH_ID)} className={className}>
      <CardHead icon={ICON} more>
        {tv.title}
      </CardHead>
      {body}
    </Card>
  );
}

/** The step's grey line: the state's dot, the server's headline and the limits used. */
function Limits({ part }: { part: VerdictPart }) {
  const tv = useT(verdictText);
  const p = usePlanFormat();
  const limits = part.no_loan ? [] : limitsShown(tv, p, part).map((limit) => limit.text);
  return <LimitLine status={partStatus(part)}>{[part.headline, ...limits].join(" · ")}</LimitLine>;
}

function money(p: PlanFormat, value: string | null | undefined): string {
  return value != null ? p.euro(value) : "–";
}

function SavingsStep({ part, n, range, t, p }: { part: VerdictPart; n: number; range: string; t: T; p: PlanFormat }) {
  const lines: CalcLine[] = [];
  if (part.income_mean != null) {
    lines.push(
      { op: "", label: range ? t.income(range) : t.incomeShort, value: money(p, part.income_mean), key: "income" },
      { op: "−", label: t.spending, value: money(p, part.spending_mean), key: "spending" },
    );
    if (part.principal_mean != null && part.principal_mean !== "0" && part.principal_mean !== "0.00") {
      lines.push({
        op: "+",
        label: (
          <>
            {t.principal}
            <Fn n={1} />
          </>
        ),
        value: money(p, part.principal_mean),
        key: "principal",
      });
    }
    lines.push(
      { op: "=", label: t.saved, value: money(p, part.saved_mean), result: false, key: "saved" },
      { op: "÷", label: t.incomeShort, value: money(p, part.income_mean), key: "divisor" },
    );
  }
  lines.push({ op: lines.length > 0 ? "=" : "", label: t.savingsRate, value: part.value != null ? p.wholePercent(part.value) : "–", result: true, key: "rate" });
  return (
    <PanelStep title={t.step(n, part.question)}>
      <Calc lines={lines} label={t.savingsRate} />
      <Limits part={part} />
    </PanelStep>
  );
}

function ReserveStep({ part, n, t, p }: { part: VerdictPart; n: number; t: T; p: PlanFormat }) {
  const lines: CalcLine[] = [{ op: "", label: t.reserve, value: money(p, part.amount), key: "amount" }];
  if (part.need != null) lines.push({ op: "÷", label: t.need, value: money(p, part.need), key: "need" });
  lines.push({
    op: "=",
    label: t.reserve,
    value: part.months != null ? t.months(formatOneDecimal(part.months)) : "–",
    result: true,
    key: "months",
  });
  const gap = part.gap != null && Number(part.gap) > 0 ? part.gap : null;
  return (
    <PanelStep title={t.step(n, part.question)}>
      <Calc lines={lines} label={t.reserve} />
      <Limits part={part} />
      <LinkCard link={{ href: HOUSEHOLD_RESERVE }} label={gap ? t.toTarget(p.euro(gap)) : t.toReserve} sub={t.reservePlace} />
    </PanelStep>
  );
}

function DebtStep({ part, n, t, p, children }: { part: VerdictPart; n: number; t: T; p: PlanFormat; children: ReactNode }) {
  const lines: CalcLine[] = [];
  if (!part.no_loan) {
    if (part.service_year != null) {
      lines.push(
        { op: "", label: t.serviceYear, value: money(p, part.service_year), key: "service" },
        { op: "÷", label: t.incomeYear, value: money(p, part.income_year), key: "income" },
      );
    }
    lines.push({ op: lines.length > 0 ? "=" : "", label: t.debtRate, value: part.value != null ? p.wholePercent(part.value) : "–", result: true, key: "rate" });
  }
  return (
    <PanelStep title={t.step(n, part.question)}>
      {lines.length > 0 ? <Calc lines={lines} label={t.debtRate} /> : null}
      <Limits part={part} />
      {children}
    </PanelStep>
  );
}

/** The panel „Finanzielle Gesundheit“ (33k frames 5, 6, 7). */
export function HealthPanel({ health, onChanged, detail }: { health: Health; onChanged: () => void; detail: Detail }) {
  const t = useT(catalogue);
  const tv = useT(verdictText);
  const p = usePlanFormat();
  const kf = useKitFormat();
  // „Grenzen ändern“ opens the limits on top of this panel, so „‹ Finanzielle Gesundheit“ returns.
  const childLink = useChildLink(detail);
  const verdict = health.verdict;
  if (!verdict) return <p className="muted">–</p>;
  const closed = health.window?.months ?? [];

  if (verdict.word === "too_little_data") {
    const todos: HealthTodo[] = verdict.todos ?? [];
    return (
      <>
        <PanelHead eyebrow={t.eyebrow} tone={WORD_TONE[verdict.word]} icon={ICON} label={tv.title} number={wordText(tv, verdict.word)} sub={verdict.line} />
        <PanelBody>
          <PanelStep title={t.stepWhy}>
            <RowList>
              <FigureRow label={t.closedMonths} figure={t.closedOf(closed.length)} />
              {verdict.first_verdict ? <FigureRow label={t.firstVerdictRow} figure={t.firstVerdictAt(kf.monthName(verdict.first_verdict))} /> : null}
            </RowList>
          </PanelStep>
          {todos.length > 0 ? (
            <PanelStep title={t.stepOpen}>
              <HealthTodoList todos={todos} onChanged={onChanged} />
            </PanelStep>
          ) : null}
          <PanelNote>{t.noteMonthCounts}</PanelNote>
        </PanelBody>
      </>
    );
  }

  const range = closed.length > 0 ? `${kf.shortMonth(closed[0]!)}–${kf.shortMonth(closed[closed.length - 1]!)}` : "";
  const own = (verdict.parts ?? []).some((part) => part.origin === "household");
  const savings = partOf(verdict, "savings_rate");
  const reserve = partOf(verdict, "reserve");
  const debt = partOf(verdict, "debt_service_ratio");
  const notes: Footnote[] = [];
  if (savings?.principal_mean != null && Number(savings.principal_mean) !== 0) notes.push({ n: 1, text: t.notePrincipal });
  if (savings?.one_off_mean != null && Number(savings.one_off_mean) !== 0) notes.push({ text: t.noteOneOff(p.euro(savings.one_off_mean)) });
  notes.push({ text: t.noteWords }, { text: t.noteReference });
  const limits = <LinkCard link={childLink(LIMITS_ID)} label={t.changeLimits} sub={own ? t.limitsOwn : t.limitsStandard} />;
  let n = 0;
  return (
    <>
      <PanelHead eyebrow={t.eyebrow} tone={WORD_TONE[verdict.word]} icon={ICON} label={tv.title} number={wordText(tv, verdict.word)} sub={verdict.line} />
      <PanelBody>
        {savings ? <SavingsStep part={savings} n={++n} range={range} t={t} p={p} /> : null}
        {reserve ? <ReserveStep part={reserve} n={++n} t={t} p={p} /> : null}
        {debt ? (
          <DebtStep part={debt} n={++n} t={t} p={p}>
            {limits}
          </DebtStep>
        ) : (
          limits
        )}
        <Footnotes notes={notes} />
      </PanelBody>
    </>
  );
}

const loadCurrent = async () => currentDefault(await loadScenarioHistory());

/** The panel „Grenzen“ (33k frame 8): its own read of the default scenario, only while open. A
 * save reads it again, so the head says „Eigene“ at once and the form starts from what is stored
 * (the new scenario's id remounts it). */
export function LimitsPanel({ health, onSaved }: { health: Health; onSaved: () => void }) {
  const current = useLoad(loadCurrent);
  const reloadCurrent = current.reload;
  const saved = useCallback(() => {
    reloadCurrent();
    onSaved();
  }, [reloadCurrent, onSaved]);
  return (
    <Loading state={current}>
      {(scenario) => <LimitsForm key={scenario?.id ?? "none"} health={health} scenario={scenario} onSaved={saved} />}
    </Loading>
  );
}

function LimitsForm({
  health,
  scenario,
  onSaved,
}: {
  health: Health;
  scenario: Awaited<ReturnType<typeof loadCurrent>>;
  onSaved: () => void;
}) {
  const t = useT(catalogue);
  const ids = useId();
  const editor = useLimitsEditor(health, scenario, onSaved);
  const own = (scenario?.levers?.bands ?? []).some((band) => VERDICT_FIGURES.includes(band.figure));

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void editor.submit();
  }

  return (
    <>
      <PanelHead
        eyebrow={t.limitsEyebrow}
        tone="muted"
        number={own ? t.limitsMainOwn : t.limitsMainStandard}
        sub={own ? t.limitsSubOwn : t.limitsSubStandard}
      />
      <PanelBody>
        <form onSubmit={submit} aria-label={t.limitsForm}>
          <PanelStep title={t.stepLimits}>
            <div className="k-rows">
              <LimitInput id={`${ids}-sg`} editor={editor} figure="savings_rate" side="green" label={t.savingsGood} unit={t.unitPercent} />
              <LimitInput id={`${ids}-sr`} editor={editor} figure="savings_rate" side="red" label={t.savingsStrained} unit={t.unitPercent} />
              {/* The reserve's good limit is its target, set on Haushalt › Reserve (Luis's test of 30 Nov 2026). */}
              <LinkRow link={{ href: HOUSEHOLD_RESERVE }} label={t.reserveGood} sub={t.reserveGoodWhere} figure={t.reserveGoodValue} />
              <LimitInput id={`${ids}-rr`} editor={editor} figure="reserve" side="red" label={t.reserveStrained} unit={t.unitOfTarget} />
              <LimitInput id={`${ids}-dg`} editor={editor} figure="debt_service_ratio" side="green" label={t.debtGood} unit={t.unitPercent} />
              <LimitInput id={`${ids}-dr`} editor={editor} figure="debt_service_ratio" side="red" label={t.debtStrained} unit={t.unitPercent} />
            </div>
            <p className="k-sub">{t.limitsHint}</p>
          </PanelStep>
          {editor.error != null ? <ErrorNotice error={editor.error} /> : null}
          <Buttons>
            <Button type="submit" disabled={editor.busy}>
              {t.save}
            </Button>
            <Button secondary disabled={editor.busy || !own} onClick={() => void editor.toStandard()}>
              {t.toStandard}
            </Button>
          </Buttons>
        </form>
        <PanelNote>{t.limitsNote}</PanelNote>
      </PanelBody>
    </>
  );
}

function LimitInput({
  id,
  editor,
  figure,
  side,
  label,
  unit,
}: {
  id: string;
  editor: LimitsEditor;
  figure: MarkedFigure;
  side: keyof LimitDraft;
  label: string;
  unit: string;
}) {
  const message = editor.messages[`${figure}.${side}`];
  const standard = editor.standardOf(figure, side);
  return (
    <div className="k-row k-two k-limit-row">
      <label className="k-label" htmlFor={id}>
        <span>
          {label}
          {message ? (
            <span className="k-sub k-error" id={`${id}-error`}>
              {message}
            </span>
          ) : null}
        </span>
      </label>
      <span className="k-fig">
        <input
          id={id}
          type="text"
          inputMode="decimal"
          className="k-limit-input"
          value={editor.drafts[figure][side]}
          placeholder={standard ?? ""}
          aria-invalid={message ? true : undefined}
          aria-describedby={message ? `${id}-error` : undefined}
          onChange={(event) => editor.set(figure, side, event.target.value)}
        />{" "}
        {unit}
      </span>
    </div>
  );
}
