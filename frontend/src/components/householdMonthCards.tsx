// Haushalt › Monat's cards and their side panels in the redesign (phase 10 §7.14, mockup 33a):
// the month's income (the screen's main card), this month's budget, the spending by group, what
// is free to invest, what differs from the usual month and the year's one-offs. Every euro figure
// is the server's (D269): GET /health/months (HealthMonthView: the household month, `free`,
// `invested`, `still_free`, `plan`, `plan_difference`), GET /household/differences (its
// `figures`: the month against its mean, the groups, the year's one-offs) and GET
// /household-budget (`running`). Nothing here sums or subtracts money; a bar's width and the
// days left in the month are display arithmetic only.
"use client";

import Link from "next/link";
import { Fragment, useCallback, useEffect, useState, type ReactNode } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import { AccountSplitCardRow, AccountSplitStep } from "@/components/accountSplitView";
import { toCents } from "@/components/cashflow";
import { type DetailLinkProps } from "@/components/DetailPanel";
import {
  Badge,
  Bar,
  BigFigure,
  BudgetBar,
  BudgetBars,
  Button,
  Buttons,
  Calc,
  Card,
  CategoryBar,
  CategoryRow,
  ClosedCategoryRow,
  ClosedComparisonBar,
  CompareTable,
  Fold,
  OneLine,
  PlanBars,
  SectionLabel,
  SetupBox,
  CardHead,
  Chip,
  Fn,
  Footnotes,
  LinkRow,
  MainCard,
  NoteLine,
  PanelBody,
  PanelHead,
  PanelNote,
  PanelStep,
  PaymentRow,
  SubCategory,
  ThreeFigures,
  type ThreeFigure,
  type CalcLine,
  type CardLink,
  type Tone,
  useKitFormat,
} from "@/components/kit";
import { GOAL_BASIS_HREF } from "@/components/householdGoal";
import { ALLOCATION_CATEGORY, HOUSEHOLD_GROUP, HOUSEHOLD_SPENDING_GROUPS } from "@/components/labels";
import { loadMonthOneOffs, MonthOneOffsFound, OneOffRow, paymentName, useLineLink } from "@/components/monthOneOffs";
import { OneOffHow, SourceChip } from "@/components/oneOffSheet";
import { collapsedItems, COLLAPSED_SHOWN, offersOneOffMark } from "@/components/paymentLists";
import { Loading } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { usePlanFormat } from "@/components/planFormat";
import { barFill } from "@/components/reserveView";
import { useFormat, useT, type Formatter } from "@/i18n";
import { household } from "@/i18n/household";
import { monthText } from "@/i18n/householdMonth";
import { monthBudget } from "@/i18n/monthBudget";
import { forecastText } from "@/i18n/monthForecast";
import { ErrorNotice } from "@/lib/ErrorNotice";

type AllocationCategory = components["schemas"]["AllocationCategory"];
type HouseholdGroup = components["schemas"]["HouseholdGroup"];
type HealthMonthView = components["schemas"]["HealthMonthView"];
type InvestBudget = components["schemas"]["InvestBudget"];
type MoneyMove = components["schemas"]["MoneyMove"];
type CategoryDifferences = components["schemas"]["CategoryDifferences"];
type CategoryDifference = components["schemas"]["CategoryDifference"];
type MonthFigures = components["schemas"]["MonthFigures"];
type OneOffMonth = components["schemas"]["OneOffMonth"];
type OneOffPayment = components["schemas"]["OneOffPayment"];
type GroupMonth = components["schemas"]["GroupMonth"];
type BudgetRunning = components["schemas"]["BudgetRunning"];
type BudgetJudgement = components["schemas"]["BudgetJudgement"];
type BudgetJudgementGroup = components["schemas"]["BudgetJudgementGroup"];
type BudgetJudgementTotals = components["schemas"]["BudgetJudgementTotals"];
type CategoryLines = components["schemas"]["CategoryLines"];
type CategoryPayment = components["schemas"]["CategoryPayment"];

/** The panels' kinds in the URL hash (`#d-<kind>-<id>`). */
export const INCOME_DETAIL = "einkommen";
export const FREE_DETAIL = "frei";
export const ONE_OFF_DETAIL = "einmalig";

/** How many of „Größte Ausgaben“ show before „Alle <N> Kategorien ▾“ (33a v12 frame 1). */
const BIGGEST_SHOWN = 3;
/** How many rows a closed month's saved-budget comparison shows before „Alle <N> Kategorien ▾“. */
const CLOSED_SHOWN = 5;
/** The months „Frei zum Anlegen“'s chart draws, the chosen one last. */
const CHART_MONTHS = 6;

/** The groups that hold no spending (income, the tax lines, transfers, the depot, investing). */
type NonSpendingGroup = "income" | "tax" | "movements" | "depot" | "investment";

/** Every spending group's colour (the letter icons, the bars, the payment rows): 33a's nine, its
 * two of frame 17 (Telefon & Internet, Abos), and one each for the groups 33a draws none for, so
 * no category is grey (Luis's phone test of 1 Dec 2026). A Record over every spending group, so a
 * new group fails the type check until it has one. Grey only for no group at all. */
const GROUP_TONE: Record<Exclude<HouseholdGroup, NonSpendingGroup>, Tone> = {
  housing: "cwo",
  groceries: "cle",
  family_child: "cfa",
  mobility: "cmo",
  insurance: "cve",
  // phase 10 D658: the two groups that took „Abos“ keep its colour
  media: "cab",
  digital: "cab",
  leisure_travel: "cfr",
  health: "che",
  other: "cot",
  personal_care: "cdr",
  // phase 10 D671: Drogerie, a group of its own, in the mockups' Drogerie colour, which
  // Friseur & Körperpflege keeps too (as media and digital share cab)
  drugstore: "cdr",
  clothing: "ckl",
  dining: "ces",
  home: "cho",
  electronics: "cel",
  online_shopping: "con",
  fees: "cfe",
  gifts: "cge",
  family_transfers: "cft",
  telecom: "cha",
  work_education: "cwe",
  sport: "csp",
  travel: "cre",
  refund: "up",
};

export function groupLabel(group: string): string {
  return HOUSEHOLD_GROUP[group as HouseholdGroup] ?? group;
}

export function categoryLabel(category: string): string {
  return ALLOCATION_CATEGORY[category as AllocationCategory] ?? category;
}

export function negative(value: string | null | undefined): boolean {
  return value != null && toCents(value) < 0n;
}

export function nonZero(value: string | null | undefined): boolean {
  return value != null && toCents(value) !== 0n;
}

/** „8.5“ (the server's half months) → „8½“; „0.5“ → „½“; „8.0“ → „8“. */
export function halfMonths(value: string): string {
  const [whole = "0", part = "0"] = value.split(".");
  const half = part.startsWith("5");
  if (whole === "0" && half) return "½";
  return `${whole}${half ? "½" : ""}`;
}

/** What every card of the month reads. */
export interface MonthState {
  /** The chosen month, "YYYY-MM". */
  month: string;
  /** The month running today, marked „bisher“. */
  running: boolean;
  /** Today, "YYYY-MM-DD". */
  today: string;
  /** GET /health/months for the chosen month. */
  view: HealthMonthView | undefined;
  /** The months before it from GET /health/months, oldest first, the chosen one last. */
  months: HealthMonthView[];
  /** GET /household/differences for the chosen month, once read. */
  differences: CategoryDifferences | undefined;
  /** GET /household-budget's running month when it is the chosen month. */
  budget: BudgetRunning | null;
  /** Whether the household saved a target for Notwendiges or Wünsche (frame 5 when not). */
  targets: boolean;
  /** At least three closed months for the means (D231; frame 6 when not). */
  enough: boolean;
  /** How many closed months the means have („2 von 3“). */
  closedCount: number;
  /** A closed month's purchases per kind against the split's share of the plan (33f frames 7
   * and 11): GET /assets/performance's `etf_plan` / `crypto_plan`, the month's row of each;
   * none while not read, for the running month, or outside the plan's window. */
  kinds?: MonthKinds | null;
}

/** One kind's closed month against its share of the plan (the server's KindPlanMonth). */
export interface MonthKind {
  kind: "depot" | "crypto";
  planned: string;
  paid: string;
  difference: string;
}

export interface MonthKinds {
  /** The plan's monthly amount („Plan 1.500 €“). */
  monthly: string;
  /** The split's percents, as the server serves them („80.0“). */
  depotShare: string | null;
  cryptoShare: string | null;
  rows: MonthKind[];
}

export function useMonthWords(state: MonthState) {
  const kf = useKitFormat();
  const short = kf.shortMonth(state.month);
  const baseline = state.differences?.baseline ?? [];
  const first = baseline[0];
  const last = baseline[baseline.length - 1];
  const span = first && last ? (first === last ? kf.shortMonth(first) : `${kf.shortMonth(first)}–${kf.shortMonth(last)}`) : "";
  return { kf, short, span, longShort: `${short} ${state.month.slice(0, 4)}` };
}

// --- Einkommen (frames 1, 6, 8) ---

/** The month's income, the main card (33a v12 frame 1): „€“, „Einkommen im Nov. · bisher“, the
 * figure, its difference from the mean and the mean as chips, or why there is none. */
export function MonthIncomeCard({ state, link, className }: { state: MonthState; link: DetailLinkProps; className?: string }) {
  const m = useT(monthText);
  const f = useT(forecastText);
  const { kf, short, span } = useMonthWords(state);
  const figures = state.differences?.figures;
  const income = figures?.income ?? state.view?.household.income;
  // The running month with a forecast (D319): the forecast income, „Prognose“ and what is in so far.
  const forecast = state.running ? (state.budget?.forecast ?? null) : null;
  const chips: ReactNode[] = [];
  if (forecast) {
    chips.push(
      <Chip key="forecast" neutral>
        {f.chip}
      </Chip>,
      <Chip key="so-far" nb tone="up">
        {f.soFarChip(income != null ? kf.euro(income) : "–")}
      </Chip>,
    );
  } else if (figures?.income_mean != null && figures.income_difference != null) {
    chips.push(
      <Chip key="difference" tone={negative(figures.income_difference) ? "down" : "up"}>
        {m.againstMeanChip(kf.signedEuro(figures.income_difference))}
      </Chip>,
      <Chip key="mean" nb tone="up">
        {m.meanChip(span, kf.euro(figures.income_mean))}
      </Chip>,
    );
  } else if (state.differences) {
    chips.push(
      <Chip key="none" neutral>
        {m.meansFrom}
      </Chip>,
    );
  }
  return (
    <MainCard
      className={className}
      tone="up"
      icon="€"
      title={m.incomeCard(short)}
      suffix={state.running && !forecast ? m.soFarSuffix : undefined}
      link={link}
      number={forecast ? `≈ ${kf.euro(forecast.income)}` : income != null ? kf.euro(income) : "–"}
      chips={chips.length > 0 ? chips : undefined}
    />
  );
}

/** The income's panel (33a v12 frame 10): no head card, it opens on how the month's income adds
 * up by source, the rental account's net result as one of them, then the month against the usual
 * one. The rows are sorted by their amount for display only; every figure is the server's. */
export function IncomePanel({ state, sources }: { state: MonthState; sources: Record<string, string> }) {
  const m = useT(monthText);
  const { kf, short, span, longShort } = useMonthWords(state);
  const h = state.view?.household;
  const figures = state.differences?.figures;
  if (!h) return null;
  const flat = "__flat__";
  // The server's sources with their means (MonthFigures.income_sources, its null category the
  // flat's net rental result); before that read, the month's own sources without means.
  const served = figures?.income_sources ?? null;
  const means = new Map<string, string | null>();
  let rows: [string, string][];
  if (served) {
    rows = served.filter((s) => nonZero(s.amount)).map((s) => [s.category ?? flat, s.amount]);
    for (const s of served) means.set(s.category ?? flat, s.mean ?? null);
  } else {
    rows = Object.entries(sources).filter(([, amount]) => nonZero(amount));
    if (nonZero(h.rental_result)) rows.push([flat, h.rental_result]);
  }
  const hasFlat = rows.some(([code]) => code === flat);
  rows.sort(([, a], [, b]) => {
    const diff = toCents(b) - toCents(a);
    return diff > 0n ? 1 : diff < 0n ? -1 : 0;
  });
  const label = (code: string): ReactNode =>
    code === flat ? (
      <>
        {m.flatNet}
        <Fn n={1} />
      </>
    ) : (
      categoryLabel(code)
    );
  const notes: { n?: number; text: ReactNode }[] = [];
  if (hasFlat) notes.push({ n: 1, text: m.flatNote });
  if (state.running) notes.push({ text: m.runningNote });
  const calc: { op: "" | "+" | "−" | "="; label: ReactNode; value: string }[] = rows.map(([code, amount], i) => ({
    op: i === 0 ? "" : negative(amount) ? "−" : "+",
    label: label(code),
    value: i === 0 ? kf.signedEuro(amount) : kf.euro(unsigned(amount)),
  }));
  calc.push({ op: "=", label: m.incomeOf(short), value: kf.euro(h.income) });
  return (
    <>
      <PanelHead eyebrow={m.eyebrow(longShort)} />
      <PanelBody>
        <PanelStep title={m.stepIncome}>
          {rows.length > 0 ? <Calc label={m.stepIncome} lines={calc} /> : <PanelNote>{m.noSources}</PanelNote>}
          {notes.length > 0 ? <Footnotes notes={notes} /> : null}
        </PanelStep>
        {served && rows.some(([code]) => means.get(code) != null) ? (
          <PanelStep title={m.stepMean}>
            <CompareTable
              head={[m.colSource, short, m.meanOver(span)]}
              rows={rows.map(([code, amount]) => {
                const mean = means.get(code);
                return {
                  label: code === flat ? m.flatNet : categoryLabel(code),
                  value: <b>{negative(amount) ? kf.signedEuro(amount) : kf.euro(amount)}</b>,
                  mean: mean != null ? (negative(mean) ? kf.signedEuro(mean) : kf.euro(mean)) : "–",
                };
              })}
            />
          </PanelStep>
        ) : null}
      </PanelBody>
    </>
  );
}

// --- Budget (frames 1, 3–6, 9, 24, 25) ---

/** Where the budget card's parts lead (33a v12): its head to the budget's panel, the bars to
 * Notwendiges and Wünsche, a group row to the group's panel, a one-off row to the one-offs' panel,
 * „Budget festlegen“ to the targets. The card itself is no link, since its parts are. */
export interface BudgetLinks {
  head: DetailLinkProps;
  need: DetailLinkProps;
  want: DetailLinkProps;
  group: (group: string) => DetailLinkProps;
  oneOff: DetailLinkProps;
  setup: DetailLinkProps;
}

/** The first letter of a label, for a row's coloured icon („W Wohnen“). */
export function letter(label: string): string {
  return label.charAt(0).toUpperCase();
}

/** A row's tone by its spending group (33a's colours); any other group is grey. */
export function groupTone(group: string): Tone {
  return Object.hasOwn(GROUP_TONE, group) ? GROUP_TONE[group as keyof typeof GROUP_TONE] : "muted";
}

/** „45 €“ of a negative server figure: its sign dropped for „45 € drüber“ (text, not arithmetic). */
export function unsigned(value: string): string {
  return value.startsWith("-") ? value.slice(1) : value;
}

/** Signed euros and cents: de „+208,05 €“, „−62,48 €“, „±0,00 €“ (en „+€208.05“, „−€62.48“,
 * „±€0.00“). Pure string formatting from the server's Decimal string (D269). */
export function signedMoney(f: Formatter, value: string): string {
  const cents = toCents(value);
  if (cents === 0n) return `±${f.money("0.00")}`;
  if (cents < 0n) return `−${f.money(unsigned(value))}`;
  return `+${f.money(value)}`;
}

function deltaStatus(value: string): "over" | "under" | "flat" {
  const cents = toCents(value);
  return cents > 0n ? "over" : cents < 0n ? "under" : "flat";
}

function judgementDifference(j: BudgetJudgement): string {
  if (j.difference != null) return j.difference;
  const leftCents = toCents(j.left);
  if (leftCents === 0n) return "0.00";
  return leftCents < 0n ? unsigned(j.left) : `-${j.left}`;
}

export interface ClosedBudgetComparison {
  totals: BudgetJudgementTotals;
  rows: BudgetJudgement[];
  label: (key: string) => string;
  priorToSaved: boolean;
}

/**
 * The month's budget (33a v12 frames 1, 3–6) for a running month, or the closed-month spending
 * and saved-budget comparison card for an ended month. For a running month: „B“, „Budget im Nov. ·
 * läuft“, what is left, and Needs/Wants bars. For an ended month: „Ausgaben im <Monat>“, actual
 * total spent, saved-budget comparison chips, Needs/Wants actual-vs-budget bars, and all
 * judgement rows (top 5 visible, rest folded). Without a saved euro budget on an ended month,
 * shows actual spending + usual average + spending per category (never the old % budget leftover).
 */
export function MonthBudgetCard({
  state,
  links,
  read,
  spendingRead,
  judgement,
  closedComparison,
  offer,
  className,
}: {
  state: MonthState;
  links: BudgetLinks;
  /** GET /household-budget's read: the running month's card says while it reads or when it
   * failed, and the other cards never wait for it. */
  read: "loading" | "failed" | "done";
  /** GET /household/differences' read for the month (the groups and the spending). */
  spendingRead: "loading" | "failed" | "done";
  /** The running month against a saved fixed budget (phase 10 §7.15 (g), 33a v16 frame 1): each
   * category's judgement (GET /household-budget/fixed) and its name; null without one. */
  judgement?: { rows: BudgetJudgement[]; label: (key: string) => string } | null;
  /** An ended month against a saved euro budget (GET /household-budget/fixed?month=). */
  closedComparison?: ClosedBudgetComparison | null;
  /** Frame 30: no saved budget yet, the proposal with „Budget übernehmen“ (fixedBudget.tsx);
   * given only for the running month when no saved budget applies and there is a proposal. */
  offer?: ReactNode;
  className?: string;
}) {
  const m = useT(monthText);
  const t = useT(household);
  const f = useFormat();
  const { kf, short } = useMonthWords(state);
  const figures = state.differences?.figures;
  const b = state.budget;
  const title = state.running ? m.budgetCard(short) : m.spendingCard(short);
  // §7.50 2 (D649): a month that has ended is „abgeschlossen“ only once D231 closes it (GET
  // /health/months' `closed`); until then „noch nicht abgeschlossen“ and its first to-do's action
  // as a link. While the month's health read is pending, no suffix rather than a guess.
  const open = !state.running && state.view != null && !state.view.closed.closed;
  const suffix = state.running
    ? m.runningSuffix
    : state.view == null
      ? undefined
      : open
        ? m.openSuffix
        : m.closedSuffix;
  const holding = open ? (state.view?.closed.todos?.[0] ?? null) : null;
  const spending = figures?.spending ?? state.view?.household.regular_spending;
  const spendingFigure = <BigFigure>{spending != null ? kf.euro(spending) : "–"}</BigFigure>;
  const usual =
    figures?.spending_mean != null && figures.spending_difference != null ? (
      <OneLine>
        {m.usualLine(kf.euro(figures.spending_mean))}
        <span className={negative(figures.spending_difference) ? undefined : "k-w"}>{kf.signedEuro(figures.spending_difference)}</span>
      </OneLine>
    ) : null;

  const fill = (spent: string, whole: string | null | undefined, left: string | null | undefined) => {
    if (negative(left)) return 1;
    if (whole == null || toCents(whole) <= 0n) return 0;
    return Number(spent) / Number(whole);
  };
  const ratioFill = (spent: string, whole: string, over: boolean) => {
    if (over) return 1;
    if (toCents(whole) <= 0n || toCents(spent) <= 0n) return 0;
    return Number(spent) / Number(whole);
  };
  const barFigure = (left: string | null | undefined) =>
    left == null ? (
      "–"
    ) : negative(left) ? (
      m.overBy(kf.euro(unsigned(left)))
    ) : (
      <>
        {m.barLeftBefore}
        <b>{kf.euro(left)}</b>
        {m.barLeftAfter}
      </>
    );
  function bars(b: BudgetRunning): ReactNode {
    // Frames 1, 24: the running month against its budget.
    const over = negative(b.left);
    return (
      <>
        <BigFigure over={over}>
          {over ? m.overBy(kf.euro(unsigned(b.left))) : m.stillLeft(kf.euro(b.left))}
        </BigFigure>
        <BudgetBars label={title}>
          <BudgetBar
            stacked
            label={m.needs}
            tone="cn"
            fill={fill(b.need, b.need_budget, b.need_left)}
            over={negative(b.need_left)}
            figure={barFigure(b.need_left)}
            link={links.need}
          />
          <BudgetBar
            stacked
            label={m.wants}
            tone="cw"
            fill={fill(b.want, b.want_budget, b.want_left)}
            over={negative(b.want_left)}
            figure={barFigure(b.want_left)}
            link={links.want}
          />
        </BudgetBars>
      </>
    );
  }

  const closedView = !state.running && state.enough && read === "done" ? (closedComparison ?? null) : null;

  let top: ReactNode;
  if (!state.enough) {
    // Frame 6: below three closed months there is no mean and no budget yet.
    top = (
      <>
        {spendingFigure}
        <OneLine>{m.budgetFromThree(state.closedCount)}</OneLine>
      </>
    );
  } else if (read !== "done") {
    // The targets are unknown while the budget is read or after its read failed: never „Noch
    // kein Budget“ then.
    const failed = read === "failed";
    top = (
      <>
        {spendingFigure}
        <p className="k-oneline" role={failed ? "alert" : undefined} aria-busy={failed ? undefined : true}>
          {failed ? t.budgetFailed : t.budgetReading}
        </p>
      </>
    );
  } else if (closedView) {
    const totals = closedView.totals;
    const totalStatus = deltaStatus(totals.difference);
    const needStatus = deltaStatus(totals.need_difference);
    const wantStatus = deltaStatus(totals.want_difference);
    top = (
      <>
        <BigFigure>{f.money(totals.spent)}</BigFigure>
        <div className="k-chips">
          <Chip nb>
            {closedView.priorToSaved
              ? m.currentBudgetChip(f.money(totals.budget))
              : m.budgetChip(f.money(totals.budget))}
          </Chip>
          {totalStatus === "over" ? (
            <Chip tone="warn">{m.overBudgetDelta(signedMoney(f, totals.difference))}</Chip>
          ) : totalStatus === "under" ? (
            <Chip tone="up">{m.underBudgetDelta(signedMoney(f, totals.difference))}</Chip>
          ) : (
            <Chip nb>{m.onBudget}</Chip>
          )}
        </div>
        <div className="k-cprows">
          <ClosedComparisonBar
            label={m.needs}
            tone="cn"
            spent={f.money(totals.need_spent)}
            budgetLabel={m.ofAmount(f.money(totals.need_budget))}
            delta={signedMoney(f, totals.need_difference)}
            status={needStatus}
            fill={ratioFill(totals.need_spent, totals.need_budget, needStatus === "over")}
            link={links.need}
          />
          <ClosedComparisonBar
            label={m.wants}
            tone="cw"
            spent={f.money(totals.want_spent)}
            budgetLabel={m.ofAmount(f.money(totals.want_budget))}
            delta={signedMoney(f, totals.want_difference)}
            status={wantStatus}
            fill={ratioFill(totals.want_spent, totals.want_budget, wantStatus === "over")}
            link={links.want}
          />
        </div>
      </>
    );
  } else if (state.running && b && (b.need_budget != null || b.want_budget != null)) {
    // The running month against its budget: the saved fixed budget, or before one is saved the
    // percent targets' (as before §7.15), then the proposal to adopt.
    top = (
      <>
        {bars(b)}
        {offer}
      </>
    );
  } else if (offer != null) {
    // 33a v16 frame 30: no saved budget, the month's spending against the usual month and the
    // proposal for the goal with „Budget übernehmen“ and „Vorschlag ›“.
    top = (
      <>
        {spendingFigure}
        {usual}
        {offer}
      </>
    );
  } else if (!state.targets) {
    // Frame 5: no targets saved.
    top = (
      <>
        {spendingFigure}
        {usual}
        <SetupBox action={<Button link={links.setup}>{m.setupButton}</Button>}>{m.setupText}</SetupBox>
      </>
    );
  } else {
    // Read, and no saved euro budget for an ended month (or no target for either class).
    top = (
      <>
        {spendingFigure}
        {usual}
      </>
    );
  }

  const groups = [...(figures?.groups ?? [])].filter((g) => nonZero(g.amount));
  // Display order only: the largest group first.
  groups.sort((a, z) => {
    const diff = toCents(z.amount) - toCents(a.amount);
    return diff > 0n ? 1 : diff < 0n ? -1 : 0;
  });
  const row = (g: GroupMonth) => (
    <CategoryRow
      key={g.group}
      icon={letter(groupLabel(g.group))}
      tone={groupTone(g.group)}
      label={groupLabel(g.group)}
      figure={kf.euro(g.amount)}
      link={links.group(g.group)}
    />
  );
  // 33a v16 frame 1: with a saved budget each category is a bar with what is left of its amount
  // or how much it is over (the server's `left`, `over`), the largest spending first.
  const judged = state.running && judgement && judgement.rows.length > 0 ? [...judgement.rows] : null;
  judged?.sort((a, z) => {
    const diff = toCents(z.spent) - toCents(a.spent);
    return diff > 0n ? 1 : diff < 0n ? -1 : 0;
  });
  const judgedRow = (j: BudgetJudgement) => (
    <CategoryBar
      key={j.key}
      icon={letter(judgement?.label(j.key) ?? groupLabel(j.group))}
      label={judgement?.label(j.key) ?? groupLabel(j.group)}
      tone={groupTone(j.group)}
      fill={fill(j.spent, j.budget, j.left)}
      over={negative(j.left)}
      figure={barFigure(j.left)}
      link={links.group(j.group)}
    />
  );
  const closedRows = closedView ? [...closedView.rows] : null;
  closedRows?.sort((a, z) => {
    const spentDiff = toCents(z.spent) - toCents(a.spent);
    if (spentDiff !== 0n) return spentDiff > 0n ? 1 : -1;
    const budgetDiff = toCents(z.budget) - toCents(a.budget);
    if (budgetDiff !== 0n) return budgetDiff > 0n ? 1 : -1;
    return (closedView?.label(a.key) ?? groupLabel(a.group)).localeCompare(
      closedView?.label(z.key) ?? groupLabel(z.group),
    );
  });
  const closedRow = (j: BudgetJudgement) => {
    const name = closedView?.label(j.key) ?? groupLabel(j.group);
    const diff = judgementDifference(j);
    const status = deltaStatus(diff);
    const emptySpend = toCents(j.spent) === 0n && toCents(j.budget) > 0n;
    const sub = emptySpend
      ? `${m.budgetChip(f.money(j.budget))} · ${m.nothingSpent}`
      : m.budgetChip(f.money(j.budget));
    return (
      <ClosedCategoryRow
        key={j.key}
        icon={letter(name)}
        tone={groupTone(j.group)}
        label={name}
        sub={sub}
        fill={ratioFill(j.spent, j.budget, status === "over")}
        spent={f.money(j.spent)}
        delta={signedMoney(f, diff)}
        status={status}
        link={links.group(j.group)}
      />
    );
  };
  let biggest: ReactNode;
  if (closedRows) {
    if (closedRows.length === 0) {
      biggest = <OneLine>{m.noSpending}</OneLine>;
    } else {
      const more = closedRows.slice(CLOSED_SHOWN);
      biggest = (
        <Fold
          openLabel={m.allCategories(closedRows.length)}
          closeLabel={m.fewer}
          more={more.length > 0 ? more.map(closedRow) : undefined}
        >
          {closedRows.slice(0, CLOSED_SHOWN).map(closedRow)}
        </Fold>
      );
    }
  } else if (judged) {
    // Frame 1 shows four rows before „Alle N Kategorien ▾“.
    const more = judged.slice(BIGGEST_SHOWN + 1);
    biggest = (
      <Fold openLabel={m.allCategories(judged.length)} closeLabel={m.fewer} more={more.length > 0 ? more.map(judgedRow) : undefined}>
        {judged.slice(0, BIGGEST_SHOWN + 1).map(judgedRow)}
      </Fold>
    );
  } else if (!figures) {
    biggest =
      spendingRead === "done" ? null : (
        <p className="k-oneline" role={spendingRead === "failed" ? "alert" : undefined} aria-busy={spendingRead === "loading" ? true : undefined}>
          {spendingRead === "failed" ? m.spendingFailed : m.spendingReading}
        </p>
      );
  } else if (groups.length === 0) {
    biggest = <OneLine>{m.noSpending}</OneLine>;
  } else {
    const more = groups.slice(BIGGEST_SHOWN);
    biggest = (
      <Fold
        openLabel={m.allCategories(groups.length)}
        closeLabel={m.fewer}
        more={more.length > 0 ? more.map(row) : undefined}
      >
        {groups.slice(0, BIGGEST_SHOWN).map(row)}
      </Fold>
    );
  }

  return (
    <Card variant="top" tone="cn" label={title} className={className}>
      <CardHead icon="B" suffix={suffix} link={links.head}>
        {title}
      </CardHead>
      {holding ? (
        <NoteLine link={{ href: holding.href }} linkLabel={`${holding.action} ›`}>
          {m.notCountedYet}
        </NoteLine>
      ) : null}
      {top}
      {/* 33a v16 frame 1: the month's one-offs are no rows here any more; „Einmaliges im <Monat>“
          (monthOneOffs.tsx) lists them payment by payment and opens the same one-offs' panel. */}
      {biggest ? (
        <>
          {closedRows && closedRows.length > 0 ? (
            <>
              <hr className="k-sep" />
              <div className="k-slab k-slab-split">
                <span>{m.spentVsBudget}</span>
                <span>{m.actualDiffHint}</span>
              </div>
            </>
          ) : (
            <SectionLabel>{m.biggest}</SectionLabel>
          )}
          {biggest}
        </>
      ) : null}
    </Card>
  );
}

/** A plan line of the saved scenario (D263) for a group (code null) or one of its codes. */
export type PlanFor = (group: string, code: string | null) => { planned: string; text: string } | undefined;

/** A tapped group: its amount and mean, then its codes, each opening its payments under it, with
 * the saved plan's line where it names one. */
export function GroupMonthPanel({
  state,
  group,
  planFor,
  plannedSince,
  waiting,
  closedBudget,
}: {
  state: MonthState;
  group: GroupMonth;
  planFor: PlanFor;
  /** The day the plan's scenario was saved, when one names a code of this group. */
  plannedSince: string | null;
  /** Beside a plan, while the month is not final: that its figures can still move, and the lines
   * still waiting in Zu prüfen. */
  waiting?: ReactNode;
  /** Saved-budget judgement for an ended month when this group maps to a single budget class. */
  closedBudget?: { judgement: BudgetJudgementGroup; priorToSaved: boolean } | null;
}) {
  const m = useT(monthText);
  const t = useT(household);
  const f = useFormat();
  const { kf, longShort } = useMonthWords(state);
  const codes = group.codes ?? [];
  const groupPlan = planFor(group.group, null);
  const chips: ReactNode[] = [];
  if (closedBudget) {
    const j = closedBudget.judgement;
    const leftCents = toCents(j.left);
    chips.push(
      <Chip key="budget" nb>
        {closedBudget.priorToSaved
          ? m.currentBudgetChip(f.money(j.budget))
          : m.budgetChip(f.money(j.budget))}
      </Chip>,
    );
    if (leftCents < 0n) {
      chips.push(
        <Chip key="budget-delta" tone="warn">
          {m.overShort(`+${f.money(unsigned(j.left))}`)}
        </Chip>,
      );
    } else if (leftCents > 0n) {
      chips.push(
        <Chip key="budget-delta" tone="up">
          {m.underShort(`−${f.money(j.left)}`)}
        </Chip>,
      );
    } else {
      chips.push(
        <Chip key="budget-delta" nb>
          {m.onBudget}
        </Chip>,
      );
    }
  }
  if (group.mean != null)
    chips.push(
      <Chip key="mean" nb>
        Ø {kf.euro(group.mean)}
      </Chip>,
    );
  if (!closedBudget && group.difference != null)
    chips.push(
      <Chip key="difference" nb>
        {kf.signedEuro(group.difference)}
      </Chip>,
    );
  return (
    <>
      <PanelHead
        eyebrow={m.spendingEyebrow(longShort)}
        number={closedBudget ? f.money(group.amount) : kf.euro(group.amount)}
        tone="accent"
        chips={chips.length > 0 ? chips : undefined}
        sub={groupPlan ? t.plannedLine(kf.euro(groupPlan.planned), groupPlan.text) : undefined}
      />
      <PanelBody>
        {codes.length === 0 ? (
          <PanelNote>{m.noSpendingThisMonth}</PanelNote>
        ) : (
          <PanelStep title={t.subcategories}>
            {codes.map((code, i) => {
              const plan = planFor(group.group, code.category);
              return (
                <SubCategory
                  key={code.category}
                  label={categoryLabel(code.category)}
                  figure={kf.euro(code.amount)}
                  count={code.mean != null ? `Ø ${kf.euro(code.mean)}` : undefined}
                  defaultOpen={i === 0}
                >
                  {plan ? <p className="k-one">{t.plannedLine(kf.euro(plan.planned), plan.text)}</p> : null}
                  <CategoryPayments month={state.month} category={code.category} tone={groupTone(group.group)} />
                </SubCategory>
              );
            })}
          </PanelStep>
        )}
        {plannedSince ? <PanelNote>{m.plannedSince(plannedSince)}</PanelNote> : null}
        {waiting ? <PanelNote>{waiting}</PanelNote> : null}
      </PanelBody>
    </>
  );
}

/** One category's payments in the month (phase 10 §7.21 (d), D347): its entry of GET
 * /household/month-lines, every category's payments in one read, which the client sends once for
 * the categories a panel opens together (identical requests in flight share one); none when the
 * category has no payment in the month. */
export async function loadLines(month: string, category: AllocationCategory): Promise<Pick<CategoryLines, "payments">> {
  const all = await ok(api.GET("/api/household/month-lines", { params: { query: { month } } }));
  return (all.lines ?? []).find((lines) => lines.category === category) ?? { payments: [] };
}

/** A list that shows its `COLLAPSED_SHOWN` largest items first (in the list's own order) and the
 * rest after „Alle N anzeigen ▾“, closed again by „Weniger ▴“ (Luis's phone test of 1 Dec 2026:
 * a month's groceries made the list long). A list no longer than that shows whole, no button. */
export function CollapsedList<T>({
  items,
  amountOf,
  children,
}: {
  items: readonly T[];
  amountOf: (item: T) => string;
  children: (item: T) => ReactNode;
}) {
  const m = useT(monthText);
  const [open, setOpen] = useState(false);
  const many = items.length > COLLAPSED_SHOWN;
  const shown = many && !open ? collapsedItems(items, amountOf) : items;
  return (
    <>
      {shown.map(children)}
      {many ? (
        <button type="button" className="k-showall" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
          {open ? m.fewer : m.showAll(items.length)}
        </button>
      ) : null}
    </>
  );
}

/** The payments counted under one category in the month (`loadLines`), oldest first,
 * as 33a's payment rows: the day, the payee and the amount, a payment marked one-off with
 * „Einmalig“ under its payee, each opening its bank line. `action` adds a control under a
 * payment's row (frame 22's per-row „Als einmalig markieren“); `collapse` shows the three largest
 * first; `oneOff` keeps the payments marked one-off when there are any (a one-off of the
 * one-offs' panel is a marked payment, or a one-off category whose payments all count). */
export function CategoryPayments({
  month,
  category,
  tone,
  action,
  collapse,
  oneOff,
}: {
  month: string;
  category: AllocationCategory;
  tone?: Tone;
  action?: (payment: CategoryPayment, reload: () => void) => ReactNode;
  collapse?: boolean;
  oneOff?: boolean;
}) {
  const t = useT(household);
  const f = useFormat();
  const kf = useKitFormat();
  const paymentLink = usePaymentLink();
  const load = useCallback(() => loadLines(month, category), [month, category]);
  const state = useLoad(load);
  return (
    <Loading state={state}>
      {(lines) => {
        const all = lines.payments ?? [];
        const marked = oneOff ? all.filter((p) => p.one_off) : [];
        const payments = marked.length > 0 ? marked : all;
        if (payments.length === 0) return <p className="k-one">{t.differenceNoPayments}</p>;
        const row = (p: CategoryPayment) => (
          <div key={p.allocation_id} className="household-pay">
            <PaymentRow
              day={kf.numDay(p.booked_on)}
              label={p.name || p.payee || p.purpose || categoryLabel(p.category)}
              sub={p.one_off ? t.oneOffBadge : undefined}
              tone={tone}
              figure={f.money(unsigned(p.amount))}
              link={paymentLink(p)}
            />
            {action ? action(p, state.reload) : null}
          </div>
        );
        return collapse ? (
          <CollapsedList items={payments} amountOf={(p) => p.amount}>
            {row}
          </CollapsedList>
        ) : (
          <>{payments.map(row)}</>
        );
      }}
    </Loading>
  );
}

/** A payment's row opens its bank line (Luis's phone test of 1 Dec 2026), where it can be seen
 * and re-booked: Zu prüfen's payment panel on top of the month's panel since phase 10 §7.58
 * (D664), with „‹ <panel>“ back; the mark under the row stays a button of its own. */
export function usePaymentLink(): (payment: CategoryPayment) => DetailLinkProps {
  const lineLink = useLineLink();
  return (payment) => lineLink(payment.transaction_id, payment.name || payment.payee || payment.purpose || undefined);
}

// --- Frei zum Anlegen (frames 2, 7, 8, 26) ---

/** A bar's height of the chart: a display ratio of the server's figure to the chart's largest
 * (never money arithmetic; D269). */
function ratio(value: string | null | undefined, top: number): number {
  if (value == null || top <= 0) return 0;
  return Math.max(0, Number(value)) / top;
}

function nextMonth(month: string): string {
  const year = Number(month.slice(0, 4));
  const number = Number(month.slice(5, 7));
  return number === 12 ? `${year + 1}-01` : `${year}-${String(number + 1).padStart(2, "0")}`;
}

type MonthMessages = typeof monthText.de;

function investBudgetBreakdown(ib: InvestBudget, kf: ReturnType<typeof useKitFormat>, m: MonthMessages): string {
  const parts: string[] = [];
  if (nonZero(ib.invested_depot)) parts.push(m.depotShort(kf.euro(ib.invested_depot)));
  if (nonZero(ib.invested_crypto)) parts.push(m.cryptoShort(kf.euro(ib.invested_crypto)));
  if (nonZero(ib.invested_other)) parts.push(m.otherShort(kf.euro(ib.invested_other)));
  return parts.length > 0 ? parts.join(" · ") : m.investedNoneSub;
}

function investBudgetChips(
  ib: InvestBudget,
  prevShort: string,
  plan: string | null | undefined,
  kf: ReturnType<typeof useKitFormat>,
  m: MonthMessages,
  inPanel = false,
): ReactNode[] {
  const chips: ReactNode[] = [];
  const hasOver = nonZero(ib.over_budget);
  const allInvested = !nonZero(ib.remaining) && nonZero(ib.investable);
  if (hasOver) {
    chips.push(
      <Chip key="over" tone="warn" nb={inPanel}>
        {m.overBudgetChip(kf.euro(ib.over_budget))}
      </Chip>,
    );
    chips.push(
      <Chip key="budget" tone="up" nb={inPanel}>
        {m.investBudgetChip(prevShort, kf.euro(ib.investable))}
      </Chip>,
    );
    return chips;
  }
  if (allInvested) {
    chips.push(
      <Chip key="all" tone="up" nb={inPanel}>
        {m.allInvestedChip}
      </Chip>,
    );
    chips.push(
      <Chip key="budget" tone="up" nb={inPanel}>
        {m.investBudgetChip(prevShort, kf.euro(ib.investable))}
      </Chip>,
    );
    return chips;
  }
  chips.push(
    <Chip key="budget" tone="up" nb={inPanel}>
      {m.investBudgetChip(prevShort, kf.euro(ib.investable))}
    </Chip>,
  );
  if (ib.status === "card_settled" && (ib.card_settlements ?? []).length > 0) {
    const first = ib.card_settlements![0]!;
    chips.push(
      <Chip key="card" tone="warn" nb={inPanel}>
        {m.cardOpenChip(first.account_label)}
      </Chip>,
    );
  } else if (ib.status === "preliminary") {
    chips.push(
      <Chip key="prelim" tone="warn" nb={inPanel}>
        {m.prevIncompleteChip(prevShort)}
      </Chip>,
    );
  } else if (plan != null) {
    chips.push(
      <Chip key="plan" tone="up" nb>
        {m.planChip(kf.euro(plan))}
      </Chip>,
    );
  }
  return chips;
}

function investBudgetCallout(
  ib: InvestBudget,
  kf: ReturnType<typeof useKitFormat>,
  m: MonthMessages,
  className?: string,
): ReactNode {
  if (ib.status === "card_settled" && (ib.card_settlements ?? []).length > 0) {
    const first = ib.card_settlements![0]!;
    return (
      <div className={cx("household-month-callout", className)}>
        <span>{m.cardSettledCallout(first.account_label, kf.euro(first.payment_amount), kf.shortDay(first.booked_on))}</span>
        <Link href={first.upload_href} className="household-month-callout-link">
          {m.uploadStatementLink}
        </Link>
      </div>
    );
  }
  if (ib.status === "preliminary" && (ib.missing_todos ?? []).length > 0) {
    const first = ib.missing_todos![0]!;
    return (
      <div className={cx("household-month-callout", className)}>
        <span>{first.text}</span>
        <Link href={first.href} className="household-month-callout-link">
          {`${first.action} ›`}
        </Link>
      </div>
    );
  }
  return null;
}

function cx(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}

/**
 * What is free to invest (33a v12): „↗“ and the figure in green. The running month (frame 2) is
 * the estimate with „Schätzung“ and the plan as chips; a closed month (frame 7) its figure against
 * the plan, what is invested and what is still free with „X € anlegen ›“ and „Als Reserve
 * behalten“; a month with a one-off (frame 8) in the one-offs' colour, the one-off as an amber
 * chip and the usual month without it beside the plan. Under the first two, the last six months'
 * usual free money (without one-offs) against the plan's line, the running month dashed.
 */
export function MonthFreeCard({
  state,
  link,
  savedLink,
  investLink,
  splitLink,
  reserveLink,
  className,
}: {
  state: MonthState;
  link: DetailLinkProps;
  /** „Angelegt ›“: the month's saved and invested money. */
  savedLink: DetailLinkProps;
  /** „X € anlegen ›“ under a closed month with money still free. */
  investLink: DetailLinkProps;
  /** „Woher nehmen“ row: opens FreePanel straight at the proportional split step. */
  splitLink?: DetailLinkProps;
  /** „Als Reserve behalten“: the reserve. */
  reserveLink: CardLink;
  className?: string;
}) {
  const m = useT(monthText);
  const f = useT(forecastText);
  const { kf, short } = useMonthWords(state);
  const v = state.view;
  if (!v || v.free == null) return null;
  const h = v.household;
  const oneOff = !state.running && nonZero(h.one_off_spending);
  const b = state.budget;

  if (oneOff) {
    // Frame 8: the car month.
    const items = (state.differences?.figures?.one_offs ?? []).filter((o) => o.month.slice(0, 7) === state.month);
    const only = items.length === 1 ? items[0] : undefined;
    return (
      <Card variant="top" tone="co" link={link} label={m.freeTitle(short)} className={className}>
        <CardHead icon="↗" more>
          {m.freeTitle(short)}
        </CardHead>
        <BigFigure tone="co">{kf.euro(v.free)}</BigFigure>
        <span className="k-chips k-main-chips">
          <Chip tone="warn">
            {only ? m.oneOffInMonth(categoryLabel(only.category), kf.euro(only.amount)) : m.oneOffsChip(kf.euro(h.one_off_spending))}
          </Chip>
        </span>
        <div>
          <CategoryRow icon="Ø" tone="up" label={m.withoutOneOff} figure={kf.euro(h.free_cash)} />
          {v.plan != null ? <CategoryRow icon="P" tone="up" label={m.planTile} figure={kf.euro(v.plan)} /> : null}
        </div>
      </Card>
    );
  }

  const chips: ReactNode[] = [];
  let title: string;
  let number: string;
  const plan = state.running ? (b?.plan ?? v.plan) : v.plan;
  if (state.running && v.invest_budget != null) {
    const ib = v.invest_budget;
    const prevShort = kf.shortMonth(ib.basis_month);
    const hasOver = nonZero(ib.over_budget);
    const isPrelim = ib.status === "preliminary";
    const statusChips = investBudgetChips(ib, prevShort, plan, kf, m);
    const callout = investBudgetCallout(ib, kf, m);
    const showBar = toCents(ib.investable) > 0n;
    const investSub = investBudgetBreakdown(ib, kf, m);
    return (
      <Card variant="top" tone="up" label={m.free} className={className}>
        <CardHead icon="↗" link={link}>
          {m.free}
        </CardHead>
        <BigFigure pos>{isPrelim ? `≈ ${kf.euro(ib.remaining)}` : kf.euro(ib.remaining)}</BigFigure>
        {statusChips.length > 0 ? <span className="k-chips">{statusChips}</span> : null}
        {callout}
        {showBar ? (
          <div className="household-month-free-bar">
            <Bar tone={hasOver ? "warn" : "up"} over={hasOver} fill={barFill(ib.invested_total, ib.investable)} />
          </div>
        ) : null}
        <div>
          <CategoryRow icon="A" tone="up" label={m.investedInMonth(short)} sub={investSub} figure={kf.euro(ib.invested_total)} link={investLink} />
          <CategoryRow
            icon="F"
            tone={hasOver ? "warn" : "up"}
            label={m.remainingFree}
            sub={hasOver ? m.overBudgetSub(kf.euro(ib.over_budget)) : undefined}
            figure={<span className={hasOver ? "household-month-over" : "k-fig-up"}>{kf.euro(ib.remaining)}</span>}
          />
        </div>
        {ib.account_split != null && (ib.account_split.accounts ?? []).length > 0 && splitLink ? (
          <AccountSplitCardRow split={ib.account_split} monthName={kf.monthName(state.month)} link={splitLink} />
        ) : null}
      </Card>
    );
  }
  // The running month's forecast (D319) stands in for the estimate when the server sent one.
  const forecast = state.running ? (b?.forecast ?? null) : null;
  const likely = forecast ? forecast.free : state.running ? (b?.estimate ?? null) : null;
  if (forecast) {
    title = m.freeTitleRunning;
    number = `≈ ${kf.euro(forecast.free)}`;
    chips.push(
      <Chip key="forecast" neutral>
        {f.chip}
      </Chip>,
    );
    const d = forecast.plan_difference;
    if (d != null)
      chips.push(
        <Chip key="difference" tone={negative(d) ? "warn" : "up"}>
          {!nonZero(d) ? m.onPlan : negative(d) ? m.underPlan(kf.signedEuro(d)) : m.overPlan(kf.signedEuro(d))}
        </Chip>,
      );
  } else if (state.running && b?.estimate != null) {
    title = m.freeTitleRunning;
    number = `≈ ${kf.euro(b.estimate)}`;
    chips.push(
      <Chip key="estimate" neutral>
        {m.estimate}
      </Chip>,
    );
  } else if (state.running) {
    title = m.freeTitleSoFar;
    number = kf.euro(v.free);
  } else {
    title = m.freeTitle(short);
    number = kf.euro(v.free);
    if (v.plan_difference != null) {
      const d = v.plan_difference;
      chips.push(
        <Chip key="difference" tone={negative(d) ? "warn" : "up"}>
          {!nonZero(d) ? m.onPlan : negative(d) ? m.underPlan(kf.signedEuro(d)) : m.overPlan(kf.signedEuro(d))}
        </Chip>,
      );
    }
  }
  if (plan != null) {
    chips.push(
      <Chip key="plan" nb tone="up">
        {m.planChip(kf.euro(plan))}
      </Chip>,
    );
  }
  const shownValue = likely ?? v.free;

  // The usual month (without one-offs) of the last six months, the chosen one last; the running
  // month's bar is its forecast (or its estimate), dashed.
  const shown = state.months.filter((mv) => mv.month <= state.month).slice(-CHART_MONTHS);
  const value = (mv: HealthMonthView) =>
    state.running && mv.month === state.month && likely != null ? likely : mv.household.free_cash;
  const top = Math.max(0, ...shown.map((mv) => Number(value(mv))), plan != null ? Number(plan) : 0);
  const bars = shown.map((mv) => {
    const val = value(mv);
    return {
      label: kf.shortMonth(mv.month),
      height: ratio(val, top),
      // Below the plan: a display comparison of two server figures.
      low: plan != null && toCents(val) < toCents(plan),
      estimate: state.running && mv.month === state.month && likely != null,
      current: mv.month === state.month,
    };
  });
  const stillFree = !state.running && v.still_free != null && toCents(v.still_free) > 0n ? v.still_free : null;

  return (
    // The card is no link, since its rows and buttons are: its head opens the panel.
    <Card variant="top" tone="up" label={title} className={className}>
      <CardHead icon="↗" link={link}>
        {title}
      </CardHead>
      <BigFigure pos={!negative(shownValue)} over={negative(shownValue)}>
        {number}
      </BigFigure>
      {chips.length > 0 ? <span className="k-chips k-main-chips">{chips}</span> : null}
      {bars.length > 1 ? (
        <PlanBars
          bars={bars}
          planAt={plan != null ? ratio(plan, top) : undefined}
          planLabel={plan != null ? m.planChip(kf.euro(plan)) : undefined}
          label={m.freeChartLabel}
        />
      ) : null}
      {!state.running && (v.invested != null || v.still_free != null) ? (
        <div>
          {v.invested != null ? <CategoryRow icon="A" tone="up" label={m.invested} figure={kf.euro(v.invested)} link={savedLink} /> : null}
          {v.still_free != null ? (
            <CategoryRow icon="F" tone="up" label={m.stillFree} figure={<span className="k-fig-up">{kf.euro(v.still_free)}</span>} />
          ) : null}
        </div>
      ) : null}
      {stillFree && state.kinds ? (
        // 33f frame 7: the app cannot invest, so „X € anlegen ›“ gives way to what the split
        // still asks of each kind this month; each row opens the panel at what is invested.
        <>
          {shortKinds(state.kinds).length > 0 ? (
            <div>
              <SectionLabel>{m.missingBySplit}</SectionLabel>
              {shortKinds(state.kinds).map((row) => (
                <CategoryRow
                  key={row.kind}
                  icon={row.kind === "depot" ? "F" : "K"}
                  tone={row.kind === "depot" ? "kf" : "kc"}
                  label={row.kind === "depot" ? m.kindFunds : m.kindCrypto}
                  sub={m.ofPlanned(kf.euro(row.paid), kf.euro(row.planned))}
                  figure={kf.euro(unsigned(row.difference))}
                  link={investLink}
                />
              ))}
            </div>
          ) : null}
          <Buttons>
            <Button secondary link={reserveLink}>
              {m.keepAsReserve}
            </Button>
          </Buttons>
        </>
      ) : stillFree ? (
        <Buttons>
          <Button link={investLink}>{m.investButton(kf.euro(stillFree))}</Button>
          <Button secondary link={reserveLink}>
            {m.keepAsReserve}
          </Button>
        </Buttons>
      ) : null}
    </Card>
  );
}

/** The free money's panel (33a v12 frames 18–20). The running month (frame 18): what is likely
 * to be free (income and spending so far, the loan's repayment, what the budget still allows),
 * then against the plan. A closed month (frame 19): what was left, what of it is invested, against
 * the plan, the savings rate. A month with a one-off (frame 20): the usual month, the one-off
 * taken off, where the money came from, the usual month against the plan. The repayment stays a
 * visible line, so every chain adds up to the server's figure. */
/** The free money's panel id suffix that opens it at „Davon angelegt“ (`#d-frei-<month>.anlegen`). */
export const FREE_INVEST_SUFFIX = ".anlegen";
export const FREE_SPLIT_SUFFIX = ".woher";
const FREE_INVESTED_STEP = "frei-angelegt";
const FREE_SPLIT_STEP = "frei-woher";

export function FreePanel({
  state,
  focus,
  onChanged,
}: {
  state: MonthState;
  focus?: "invested" | "split";
  onChanged?: () => void;
}) {
  const m = useT(monthText);
  const f = useT(forecastText);
  const p = usePlanFormat();
  const { kf, short, longShort } = useMonthWords(state);
  const v = state.view;
  // „X € anlegen ›“ on the card opens this panel at „Davon angelegt“; „Woher nehmen“ opens it
  // at Step 1; the panel puts its body at the top when it opens, so a frame later.
  useEffect(() => {
    const targetId = focus === "invested" ? FREE_INVESTED_STEP : focus === "split" ? FREE_SPLIT_STEP : null;
    if (!targetId) return;
    const frame = window.requestAnimationFrame(() => document.getElementById(targetId)?.scrollIntoView?.({ block: "start" }));
    return () => window.cancelAnimationFrame(frame);
  }, [focus]);
  if (!v || v.free == null) return null;
  const h = v.household;
  const b = state.budget;
  const principal = (n: number): CalcLine => ({
    op: "−",
    label: (
      <>
        {m.principal}
        <Fn n={n} />
      </>
    ),
    value: kf.euro(h.principal),
  });
  const planCalc = (carryLabel: string, carryValue: string, plan: string, difference: string, running: boolean): CalcLine[] => [
    { op: "carry", label: carryLabel, value: carryValue },
    { op: "−", label: m.planLine, value: kf.euro(plan) },
    {
      op: "=",
      label: running
        ? negative(difference)
          ? m.underPlanLineSoon
          : m.overPlanLineSoon
        : negative(difference)
          ? m.underPlanLine
          : m.overPlanLine,
      value: `${running ? "≈ " : ""}${kf.signedEuro(difference)}`,
    },
  ];

  // „Was davon schon angelegt ist“ (frames 19 and 20): the month's free money, less what went to
  // each account or Geldanlage code (HealthMonthView.invested_to, summing to `invested`; the
  // month's total when the server names none), is what is still free. Both are the server's
  // figures for the closed month, with a one-off or without.
  const investedTo = (v.invested_to ?? []).filter((to) => nonZero(to.amount));
  const investedStep = (next: (title: string) => string): ReactNode =>
    v.invested != null && v.still_free != null ? (
      <PanelStep title={next(m.stepInvested)} id={FREE_INVESTED_STEP}>
        <Calc
          label={m.stepInvested}
          lines={[
            { op: "carry", label: m.free, value: kf.euro(v.free) },
            ...(investedTo.length > 0
              ? investedTo.map(
                  (to, i): CalcLine => ({ op: "−", label: moveLabel(to), value: kf.euro(to.amount), key: `${to.account_id ?? to.category ?? "other"}-${i}` }),
                )
              : [{ op: "−", label: m.invested, value: kf.euro(v.invested) } satisfies CalcLine]),
            { op: "=", label: m.stillFree, value: kf.euro(v.still_free) },
          ]}
        />
      </PanelStep>
    ) : null;

  if (state.running && v.invest_budget != null) {
    const ib = v.invest_budget;
    const prevShort = kf.shortMonth(ib.basis_month);
    const prevLongShort = `${prevShort} ${ib.basis_month.slice(0, 4)}`;
    const plan = b?.plan ?? v.plan;
    const hasOver = nonZero(ib.over_budget);
    const isPrelim = ib.status === "preliminary";
    const statusChips = investBudgetChips(ib, prevShort, plan, kf, m, true);
    const callout = investBudgetCallout(ib, kf, m, "household-panel-callout");
    const basisLines: CalcLine[] = [
      { op: "", label: m.salariesLine(prevShort), value: kf.euro(ib.salaries) },
      { op: "−", label: m.otherSpendingLine(prevShort), value: kf.euro(ib.spending_other) },
      ...(ib.card_settlements ?? []).map((s, idx): CalcLine => ({
        op: "−",
        key: `card-${s.account_id}-${idx}`,
        label: s.already_in_spending
          ? `${m.cardSettlementLine(s.account_label, kf.shortDay(s.booked_on))} (${m.cardAlreadyInSpending})`
          : s.payment_amount !== s.added_spending
            ? `${m.cardSettlementLine(s.account_label, kf.shortDay(s.booked_on))} (${m.cardPartialDeduction(kf.euro(s.payment_amount))})`
            : m.cardSettlementLine(s.account_label, kf.shortDay(s.booked_on)),
        value: kf.euro(s.added_spending),
      })),
    ];
    if (nonZero(ib.rental_shortfall)) {
      basisLines.push({ op: "−", label: m.rentalShortfallLine(prevShort), value: kf.euro(ib.rental_shortfall) });
    }
    basisLines.push(
      { op: "=", label: m.surplusLine(prevShort), value: kf.euro(ib.surplus), result: false },
      { op: "−", label: m.bufferLine(p.percentValue(ib.buffer_percent)), value: kf.euro(ib.buffer_amount) },
      { op: "=", label: m.investableInMonth(short), value: kf.euro(ib.investable) },
    );

    const investedLines: CalcLine[] = [
      { op: "carry", label: m.availableToInvest(short), value: kf.euro(ib.investable) },
      ...(ib.invested_items ?? []).map((item, idx): CalcLine => ({
        op: "−",
        key: `${item.account_id ?? item.category ?? "inv"}-${idx}`,
        label: `${item.label} (${kf.numDay(item.booked_on)})`,
        value: kf.euro(item.amount),
      })),
      { op: "=", label: m.remainingFree, value: kf.euro(ib.remaining) },
    ];

    const forecast = b?.forecast ?? null;
    const estimate = b?.estimate ?? null;
    const nextMonthName = kf.monthName(nextMonth(state.month));
    const currentMonthName = kf.monthName(state.month);
    const outlookLines: CalcLine[] = forecast
      ? [
          { op: "", label: f.incomeLine, value: `≈ ${kf.euro(forecast.income)}` },
          { op: "−", label: f.spendingLine, value: `≈ ${kf.euro(forecast.spending)}` },
          ...(nonZero(forecast.principal) ? [{ op: "−", label: m.principal, value: kf.euro(forecast.principal) } satisfies CalcLine] : []),
          { op: "=", label: m.outlookExpectedFree, value: `≈ ${kf.euro(forecast.free)}` },
        ]
      : estimate != null
        ? [{ op: "=", label: m.outlookExpectedFree, value: `≈ ${kf.euro(estimate)}` }]
        : [];

    const hasSplit = ib.account_split != null && (ib.account_split.accounts ?? []).length > 0;
    const basisTitle = hasSplit ? m.splitStepNumbered(2, m.splitBasisLabel(prevLongShort)) : m.basisStepTitle(prevLongShort);
    const investedTitle = hasSplit ? m.splitStepNumbered(3, m.splitInvestedLabel(short)) : m.investedStepTitle(short);
    const outlookTitle = hasSplit ? m.splitStepNumbered(4, m.splitOutlookLabel(nextMonthName)) : m.outlookStepTitle(nextMonthName);

    return (
      <>
        <PanelHead
          eyebrow={m.eyebrow(longShort)}
          number={isPrelim ? `≈ ${kf.euro(ib.remaining)}` : kf.euro(ib.remaining)}
          tone={hasOver ? "warn" : "up"}
          chips={statusChips.length > 0 ? statusChips : undefined}
          sub={m.investBudgetHeroSub(prevLongShort, kf.euro(ib.invested_total), kf.euro(ib.remaining), hasOver ? kf.euro(ib.over_budget) : "")}
        />
        <PanelBody>
          {hasSplit && ib.account_split ? (
            <AccountSplitStep
              key={state.month}
              initialSplit={ib.account_split}
              monthName={currentMonthName}
              stepId={FREE_SPLIT_STEP}
              onBuffersSaved={onChanged}
            />
          ) : null}
          <PanelStep title={basisTitle}>
            <Calc label={basisTitle} lines={basisLines} />
            {callout}
          </PanelStep>
          <PanelStep title={investedTitle} id={FREE_INVESTED_STEP}>
            <Calc label={investedTitle} lines={investedLines} />
            {hasOver ? <PanelNote>{m.overBudgetSub(kf.euro(ib.over_budget))}</PanelNote> : null}
            <Footnotes notes={[{ text: m.investExclusionsNote }]} />
          </PanelStep>
          {outlookLines.length > 0 ? (
            <PanelStep title={outlookTitle}>
              <Calc label={outlookTitle} lines={outlookLines} />
              <Footnotes notes={[{ text: m.outlookForecastNote(currentMonthName) }]} />
            </PanelStep>
          ) : null}
        </PanelBody>
      </>
    );
  }

  if (state.running) {
    // Frame 18.
    const estimate = b?.estimate ?? null;
    const plan = b?.plan ?? v.plan;
    const chips: ReactNode[] = [];
    if (estimate != null)
      chips.push(
        <Chip key="estimate" nb>
          {m.estimate}
        </Chip>,
      );
    if (plan != null)
      chips.push(
        <Chip key="plan" nb>
          {m.planChip(kf.euro(plan))}
        </Chip>,
      );
    const lines: CalcLine[] = [
      { op: "", label: m.incomeSoFar, value: kf.euro(h.income) },
      { op: "−", label: m.spendingSoFar, value: kf.euro(h.spending) },
      principal(1),
    ];
    const budgetLine = estimate != null && b != null && nonZero(b.left) && !negative(b.left);
    if (budgetLine && b)
      lines.push({
        op: "−",
        label: (
          <>
            {m.budgetLeftLine}
            <Fn n={2} />
          </>
        ),
        value: kf.euro(b.left),
      });
    lines.push(
      estimate != null
        ? { op: "=", label: m.estimateLine, value: `≈ ${kf.euro(estimate)}` }
        : { op: "=", label: m.freeSoFar, value: kf.euro(v.free) },
    );
    const notes: { n?: number; text: ReactNode }[] = [{ n: 1, text: m.principalNote }];
    if (budgetLine) notes.push({ n: 2, text: m.budgetNote });
    if (estimate == null) notes.push({ text: m.noBudgetNote });
    notes.push({ text: m.finalNote });
    return (
      <>
        <PanelHead
          eyebrow={m.eyebrow(longShort)}
          number={estimate != null ? `≈ ${kf.euro(estimate)}` : kf.euro(v.free)}
          tone="up"
          chips={chips.length > 0 ? chips : undefined}
        />
        <PanelBody>
          <PanelStep title={`1 · ${estimate != null ? m.stepEstimate : m.stepLeftSoFar}`}>
            <Calc label={m.stepEstimate} lines={lines} />
          </PanelStep>
          {estimate != null && b?.plan != null && b.plan_difference != null ? (
            <PanelStep title={`2 · ${m.stepPlan}`}>
              <Calc label={m.stepPlan} lines={planCalc(m.estimateLine, `≈ ${kf.euro(estimate)}`, b.plan, b.plan_difference, true)} />
              <Footnotes notes={notes} />
            </PanelStep>
          ) : (
            <Footnotes notes={notes} />
          )}
        </PanelBody>
      </>
    );
  }

  const oneOff = nonZero(h.one_off_spending);
  if (oneOff) {
    // Frame 20: the one-offs of the month, each its own line.
    const items = (state.differences?.figures?.one_offs ?? []).filter((o) => o.month.slice(0, 7) === state.month);
    const only = items.length === 1 ? items[0] : undefined;
    const withOne: CalcLine[] = [{ op: "carry", label: m.freeBefore, value: kf.euro(h.free_cash) }];
    if (items.length > 0) {
      for (const item of items) withOne.push({ op: "−", label: categoryLabel(item.category), value: kf.euro(item.amount), key: item.category });
    } else {
      withOne.push({ op: "−", label: m.oneOffs, value: kf.euro(h.one_off_spending) });
    }
    withOne.push({ op: "=", label: m.free, value: kf.euro(v.free) });
    const withdrawn = (v.withdrawn_from ?? []).filter((w) => nonZero(w.amount));
    let step = 1;
    const next = (title: string) => `${step++} · ${title}`;
    return (
      <>
        <PanelHead
          eyebrow={m.eyebrow(longShort)}
          number={kf.euro(v.free)}
          tone="co"
          chips={[
            <Chip key="one-off" nb>
              {only ? m.oneOffInMonth(categoryLabel(only.category), kf.euro(only.amount)) : m.oneOffsChip(kf.euro(h.one_off_spending))}
            </Chip>,
            <Chip key="without" nb>
              {m.withoutChip(kf.euro(h.free_cash))}
            </Chip>,
          ]}
        >
          <ThreeFigures
            label={m.free}
            figures={[
              { label: m.withoutOneOff, value: kf.euro(h.free_cash) },
              { label: m.oneOffs, value: kf.euro(h.one_off_spending) },
              { label: m.planTile, value: v.plan != null ? kf.euro(v.plan) : "–" },
            ]}
          />
        </PanelHead>
        <PanelBody>
          <PanelStep title={next(m.stepUsual)}>
            <Calc
              label={m.stepUsual}
              lines={[
                { op: "", label: m.income, value: kf.euro(h.income) },
                { op: "−", label: m.regular, value: kf.euro(h.regular_spending) },
                principal(1),
                { op: "=", label: m.freeBefore, value: kf.euro(h.free_cash) },
              ]}
            />
            <Footnotes notes={[{ n: 1, text: m.principalNote }]} />
          </PanelStep>
          <PanelStep title={next(m.stepWithOneOff)}>
            <Calc label={m.stepWithOneOff} lines={withOne} />
          </PanelStep>
          {investedStep(next)}
          {withdrawn.length > 0 ? (
            // Money moved back to a current account in the month (HealthMonthView.withdrawn_from):
            // a move, never what paid for the one-off.
            <PanelStep title={next(m.stepFrom)}>
              <div>
                {withdrawn.map((w, i) => {
                  const label = moveLabel(w);
                  return (
                    <CategoryRow
                      key={`${w.account_id ?? w.category ?? "other"}-${i}`}
                      icon={letter(label)}
                      tone="cs"
                      label={m.fromAccount(label)}
                      figure={kf.euro(unsigned(w.amount))}
                    />
                  );
                })}
              </div>
            </PanelStep>
          ) : null}
          {v.plan != null && v.plan_difference != null ? (
            <PanelStep title={next(m.stepPlan)}>
              <Calc label={m.stepPlan} lines={planCalc(m.freeBefore, kf.euro(h.free_cash), v.plan, v.plan_difference, false)} />
              <Footnotes notes={[{ text: m.planNoteGoal }]} />
            </PanelStep>
          ) : null}
        </PanelBody>
      </>
    );
  }

  // Frame 19.
  let step = 1;
  const next = (title: string) => `${step++} · ${title}`;
  const d = v.plan_difference;
  return (
    <>
      <PanelHead
        eyebrow={m.eyebrow(longShort)}
        number={kf.euro(v.free)}
        tone="up"
        chips={
          d != null ? (
            <Chip nb>{!nonZero(d) ? m.onPlan : negative(d) ? m.underPlan(kf.signedEuro(d)) : m.overPlan(kf.signedEuro(d))}</Chip>
          ) : undefined
        }
      />
      <PanelBody>
        <PanelStep title={next(m.stepLeft)}>
          <Calc
            label={m.stepLeft}
            lines={[
              { op: "", label: m.income, value: kf.euro(h.income) },
              { op: "−", label: m.spending, value: kf.euro(h.spending) },
              principal(1),
              { op: "=", label: m.free, value: kf.euro(v.free) },
            ]}
          />
        </PanelStep>
        {investedStep(next)}
        {state.kinds ? <SplitStep kinds={state.kinds} title={next(m.stepSplit(kf.euro(state.kinds.monthly)))} /> : null}
        {v.plan != null && d != null ? (
          <PanelStep title={next(m.stepPlan)}>
            <Calc label={m.stepPlan} lines={planCalc(m.free, kf.euro(v.free), v.plan, d, false)} />
          </PanelStep>
        ) : null}
        {h.savings_rate != null ? (
          <PanelStep title={next(m.stepRate)}>
            <Calc
              label={m.stepRate}
              lines={[
                { op: "carry", label: m.free, value: kf.euro(v.free) },
                { ...principal(1), op: "+" },
                { op: "=", label: m.savedLine, value: kf.euro(h.saved), result: false },
                { op: "÷", label: m.income, value: kf.euro(h.income) },
                { op: "=", label: m.rateLine(short), value: p.wholePercent(h.savings_rate) },
              ]}
            />
          </PanelStep>
        ) : null}
        <Footnotes notes={[{ n: 1, text: m.principalNote }]} />
      </PanelBody>
    </>
  );
}

/** The chosen closed month's row of each kind's plan (GET /assets/performance's `etf_plan` and
 * `crypto_plan`, rules/kind_plan.py): none when neither plan counts the month. */
export function monthKinds(performance: components["schemas"]["AssetsPerformance"] | null | undefined, month: string): MonthKinds | null {
  const etf = performance?.etf_plan;
  const crypto = performance?.crypto_plan;
  const rows: MonthKind[] = [];
  for (const [kind, plan] of [
    ["depot", etf],
    ["crypto", crypto],
  ] as const) {
    const row = (plan?.months ?? []).find((m) => m.month === month);
    if (row) rows.push({ kind, planned: row.planned, paid: row.paid, difference: row.difference });
  }
  const monthly = etf?.monthly ?? crypto?.monthly;
  if (rows.length === 0 || monthly == null) return null;
  return { monthly, depotShare: etf?.share ?? null, cryptoShare: crypto?.share ?? null, rows };
}

/** The kinds the month fell short in, the largest shortfall first (33f frame 7). */
function shortKinds(kinds: MonthKinds): MonthKind[] {
  return kinds.rows
    .filter((row) => negative(row.difference))
    .sort((a, b) => (toCents(a.difference) < toCents(b.difference) ? -1 : toCents(a.difference) > toCents(b.difference) ? 1 : 0));
}

/** „Nach eurer Aufteilung · Plan 1.500 €“ (33f frame 11): each kind's month against its share of
 * the plan, then the split with „Ändern ›“ to Ziel's plan, where „Aufteilung ändern“ is. */
function SplitStep({ kinds, title }: { kinds: MonthKinds; title: string }) {
  const m = useT(monthText);
  const kf = useKitFormat();
  const p = useFormat();
  // „80 / 20“: the server's percents as written, without their decimals when they are whole
  const percent = (share: string | null) => (share == null ? "–" : p.decimal(share.replace(/\.0+$/, "")));
  return (
    <PanelStep title={title}>
      <div>
        {kinds.rows.map((row) => (
          <CategoryRow
            key={row.kind}
            icon={row.kind === "depot" ? "F" : "K"}
            tone={row.kind === "depot" ? "kf" : "kc"}
            label={row.kind === "depot" ? m.kindFunds : m.kindCrypto}
            sub={m.ofPlanned(kf.euro(row.paid), kf.euro(row.planned))}
            chip={
              negative(row.difference) ? (
                <Chip tone="warn">{m.missingChip}</Chip>
              ) : nonZero(row.difference) ? (
                <Chip tone="up">{m.overChip}</Chip>
              ) : undefined
            }
            figure={nonZero(row.difference) ? kf.euro(unsigned(row.difference)) : kf.euro(row.paid)}
          />
        ))}
        <CategoryRow
          icon="%"
          tone="up"
          label={m.splitRow(percent(kinds.depotShare), percent(kinds.cryptoShare))}
          sub={m.splitWhere}
          figure={m.splitChange}
          link={{ href: GOAL_BASIS_HREF }}
        />
      </div>
      <Footnotes notes={[{ text: m.splitNote }]} />
    </PanelStep>
  );
}

// --- Anders als sonst (frames 1, 22) ---

/**
 * „Anders als sonst“ (33a v12 frame 1): „±“ in amber, „gegen Ø ›“ beside the title (the largest
 * difference's panel), then a row per spending group that holds a named difference
 * (`GroupMonth.named`), its letter in its colour, the group's difference as a chip (amber more,
 * green less) and the month's amount; each opens its panel (frame 22). Below three closed months
 * there is no mean, so no card.
 */
export function MonthDifferencesCard({
  differences,
  link,
  className,
}: {
  differences: CategoryDifferences;
  link: (id: string) => DetailLinkProps;
  className?: string;
}) {
  const m = useT(monthText);
  const t = useT(household);
  const kf = useKitFormat();
  if (!differences.enough) return null;
  const groups = differences.figures?.groups ?? [];
  // Display order (frames 1, 3): the month's amount, the largest first.
  const rows = groups
    .filter((g) => g.named === true && g.difference != null)
    .sort((a, z) => {
      const diff = toCents(z.amount) - toCents(a.amount);
      return diff > 0n ? 1 : diff < 0n ? -1 : 0;
    });
  // „gegen Ø ›“ opens the largest difference, more or less (a display comparison).
  const size = (g: GroupMonth) => {
    const cents = toCents(g.difference ?? "0");
    return cents < 0n ? -cents : cents;
  };
  const first = rows.reduce<GroupMonth | undefined>((best, g) => (best === undefined || size(g) > size(best) ? g : best), undefined);
  return (
    <Card variant="top" tone="warn" label={m.differentTitle} className={className}>
      <CardHead icon="±" aside={m.againstMean} link={first ? link(first.group) : undefined}>
        {m.differentTitle}
      </CardHead>
      {rows.length === 0 ? (
        <OneLine>{differences.final ? t.differencesNone : t.differencesNoneSoFar}</OneLine>
      ) : (
        // Frame 1 draws every difference, no fold.
        <div>
          {rows.map((g) => (
            <CategoryRow
              key={g.group}
              icon={letter(groupLabel(g.group))}
              tone={groupTone(g.group)}
              label={groupLabel(g.group)}
              chip={<Chip tone={negative(g.difference) ? "up" : "warn"}>{kf.signedEuro(g.difference ?? "0")}</Chip>}
              figure={kf.euro(g.amount)}
              link={link(g.group)}
            />
          ))}
        </div>
      )}
    </Card>
  );
}

/** What a row of „Anders als sonst“ opens: a group with its named categories, or (an old
 * `#d-anders-<category>` link) one category. */
export function shownDifferences(
  differences: CategoryDifferences,
  id: string | null,
): { group: GroupMonth | null; items: CategoryDifference[] } | null {
  if (id === null) return null;
  const categories = differences.categories ?? [];
  const group = (differences.figures?.groups ?? []).find((g) => g.group === id) ?? null;
  if (group) {
    const items = categories.filter((d) => d.group === group.group);
    return items.length > 0 ? { group, items } : null;
  }
  const one = categories.find((d) => d.category === id);
  return one ? { group: null, items: [one] } : null;
}

/** A difference's panel (33a v12 frame 22). A group whose difference is one category's (as in
 * the mockup, Essen gehen & bestellen all Restaurant) opens on that category; a group with several
 * named categories names the group in its head, with one block per category. Each block: how the
 * difference comes about, then the month's payments, each with its own one-off mark. */
export function DifferenceMonthPanel({
  differences,
  group,
  items,
  onChanged,
}: {
  differences: CategoryDifferences;
  group: GroupMonth | null;
  items: CategoryDifference[];
  /** After a payment was marked one-off or counted as usual again: the month's figures read
   * again. */
  onChanged: () => void;
}) {
  const m = useT(monthText);
  const kf = useKitFormat();
  const short = kf.shortMonth(differences.month);
  const baseline = differences.baseline;
  const first = baseline[0];
  const last = baseline[baseline.length - 1];
  const span = first && last ? (first === last ? kf.shortMonth(first) : `${kf.shortMonth(first)}–${kf.shortMonth(last)}`) : "";
  const single = items.length === 1 ? items[0] : undefined;
  const block = (d: CategoryDifference, numbered: boolean) => {
    const more = !negative(d.difference);
    const label = categoryLabel(d.category);
    return (
      <Fragment key={d.category}>
        <PanelStep title={numbered ? label : m.stepDifference}>
          <Calc
            label={m.stepDifference}
            lines={[
              { op: "", label: m.categoryIn(label, short), value: kf.euro(d.amount) },
              { op: "−", label: m.meanOver(span), value: kf.euro(d.mean) },
              { op: "=", label: more ? m.moreThanUsual : m.lessThanUsual, value: kf.euro(unsigned(d.difference)) },
            ]}
          />
        </PanelStep>
        <PanelStep title={m.paymentsIn(numbered ? `${label} · ${short}` : short)}>
          <CategoryPayments
            month={differences.month}
            category={d.category}
            tone="warn"
            collapse
            action={(payment, reload) =>
              offersOneOffMark(payment.category, payment.one_off) ? (
                <MarkPayment
                  payment={payment}
                  onChanged={() => {
                    reload();
                    onChanged();
                  }}
                />
              ) : null
            }
          />
        </PanelStep>
      </Fragment>
    );
  };
  const headDifference = single ? single.difference : (group?.difference ?? null);
  const headAmount = single ? single.amount : group?.amount;
  const headMean = single ? single.mean : (group?.mean ?? null);
  const more = headDifference != null && !negative(headDifference);
  return (
    <>
      <PanelHead
        eyebrow={m.differentTitle}
        number={headDifference != null ? kf.signedEuro(headDifference) : "–"}
        tone={more ? "warn" : "up"}
        chips={headAmount != null && headMean != null ? <Chip nb>{m.insteadOf(kf.euro(headAmount), kf.euro(headMean))}</Chip> : undefined}
      />
      <PanelBody>{single ? block(single, false) : items.map((d) => block(d, true))}</PanelBody>
    </>
  );
}

/** Frame 22 (option (a)): a payment row's own „Als einmalig markieren“, and once marked, that it
 * is and „Doch normal zählen“ (POST /household/one-off-marks, phase 10 D307). The server decides
 * what a mark changes; the browser only sends the answer. */
function MarkPayment({ payment, onChanged }: { payment: CategoryPayment; onChanged: () => void }) {
  const b = useT(monthBudget);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function mark(answer: "one_off" | "regular") {
    setBusy(true);
    setError(null);
    try {
      await ok(api.POST("/api/household/one-off-marks", { body: { allocation_id: payment.allocation_id, answer } }));
      onChanged();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="household-pay-action">
      {error != null ? <ErrorNotice error={error} /> : null}
      {payment.one_off ? <span className="k-one">{b.markedShort}</span> : null}
      <button type="button" className="k-btn k-sec" disabled={busy} aria-busy={busy} onClick={() => void mark(payment.one_off ? "regular" : "one_off")}>
        {payment.one_off ? b.markRegular : b.markOneOff}
      </button>
    </div>
  );
}

// --- Einmaliges (frames 2, 14, 21; §7.18 (n) 7) ---

/** The year's panel: the year's card (and the budget panels' row „Einmaliges 2026“) open
 * `<month>.jahr`, the year's one-offs through that month; the month's card opens `<month>`. */
export const ONE_OFF_YEAR_SUFFIX = ".jahr";
const YEAR_CARD_SHOWN = 3;

/** A display order only: the largest first, then the oldest. */
function largestFirst(list: readonly OneOffPayment[]): OneOffPayment[] {
  return [...list].sort((a, z) => {
    const diff = toCents(z.amount) - toCents(a.amount);
    return diff > 0n ? 1 : diff < 0n ? -1 : a.booked_on < z.booked_on ? -1 : a.booked_on > z.booked_on ? 1 : 0;
  });
}

/** A display order only: by booking day, oldest first. */
function oldestFirst(list: readonly OneOffPayment[]): OneOffPayment[] {
  return [...list].sort((a, z) => (a.booked_on < z.booked_on ? -1 : a.booked_on > z.booked_on ? 1 : 0));
}

/** How a one-off was decided, as its chip: „KI“, „Regel“ (the size rule) or „von euch markiert“. */
function SourceOf({ payment }: { payment: OneOffPayment }) {
  return <SourceChip source={payment.source === "size" ? "rule" : payment.source} />;
}

/** The year's one-offs (33a v12 frame 2; §7.18 (n) 7): „1×“ in the one-offs' colour,
 * „Einmaliges 2026 ›“, their sum, „≈ 8½ Monate Sparen“ and „nicht im Budget“, then the year's
 * largest payments, each with its day and how it was decided. The whole card opens the year's
 * panel, where every payment opens its own; its rows are no links of their own (the card is). */
export function OneOffCard({ figures, month, link, className }: { figures: MonthFigures; month: string; link: DetailLinkProps; className?: string }) {
  const m = useT(monthText);
  const kf = useKitFormat();
  const load = useCallback(() => loadMonthOneOffs(month, "year"), [month]);
  const rows = useLoad(load);
  if (!nonZero(figures.one_off_year)) return null;
  const title = m.oneOffTitle(month.slice(0, 4));
  const payments = largestFirst(rows.data?.payments ?? []);
  return (
    <Card variant="top" tone="co" link={link} label={title} className={className}>
      <CardHead icon="1×" more>
        {title}
      </CardHead>
      <BigFigure>{kf.euro(figures.one_off_year)}</BigFigure>
      <span className="k-chips k-main-chips">
        {figures.one_off_months != null ? (
          <Chip nb>{m.oneOffMonthsChip(halfMonths(figures.one_off_months))}</Chip>
        ) : null}
        <Chip nb>{m.notInBudget}</Chip>
      </span>
      <div data-testid="year-one-offs">
        {payments.slice(0, YEAR_CARD_SHOWN).map((payment) => (
          <YearOneOffRow key={payment.allocation_id} payment={payment} />
        ))}
      </div>
      {payments.length > YEAR_CARD_SHOWN ? <span className="k-showall">{m.yearPayments(payments.length)} ›</span> : null}
    </Card>
  );
}

/** One one-off in the year's card: its letter in the one-offs' colour, its payee, its day and
 * source chip, its amount, and the arrow of the card it opens (frame 2 draws it on each row). */
function YearOneOffRow({ payment }: { payment: OneOffPayment }) {
  const kf = useKitFormat();
  const name = paymentName(payment);
  return (
    <span className="k-crow k-tone-co">
      <span className="k-ic" aria-hidden="true">
        {letter(name)}
      </span>
      <span className="k-n">
        {name}
        <span className="k-m">
          {kf.numDay(payment.booked_on)} · <SourceOf payment={payment} />
        </span>
      </span>
      <span />
      <b>{kf.euro(payment.amount)}</b>
      <span className="k-c" aria-hidden="true">
        ›
      </span>
    </span>
  );
}

/** Step 1 of the one-offs' panel: the year's one-offs and their sum (the server's total). A long
 * list shows its three largest and a line „N weitere“ until „Alle N anzeigen ▾“ (Luis's phone
 * test of 1 Dec 2026); the total is always the server's, never a sum of the lines shown. */
function OneOffSum({ items, total, year }: { items: OneOffMonth[]; total: string; year: string }) {
  const m = useT(monthText);
  const kf = useKitFormat();
  const [open, setOpen] = useState(false);
  const many = items.length > COLLAPSED_SHOWN;
  const shown = many && !open ? collapsedItems(items, (o) => o.amount) : items;
  const sum: CalcLine[] = shown.map((o, index) => ({
    key: `${o.month}-${o.category}`,
    op: index === 0 ? "" : "+",
    label: m.itemLabel(categoryLabel(o.category), kf.shortMonth(o.month)),
    value: kf.euro(o.amount),
  }));
  if (shown.length < items.length) sum.push({ key: "more", op: "+", label: m.moreItems(items.length - shown.length), value: "…" });
  sum.push({ op: "=", label: m.oneOffTitle(year), value: total });
  return (
    <>
      <Calc label={m.stepAmount} lines={sum} />
      {many ? (
        <button type="button" className="k-showall" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
          {open ? m.fewer : m.showAll(items.length)}
        </button>
      ) : null}
    </>
  );
}

/** The one-offs' panel (33a v16 frame 14, v12 frame 21): the chosen month's one-offs with why
 * each counts and the payees set back to normal (frame 19); then the year's one-offs, their sum,
 * their payments and the months of saving they are; the window's saving with and without them;
 * how the app finds them (D334: no switches any more) and the link to the goal. */
export function OneOffPanel({
  figures,
  month,
  goalLink,
  yearLink,
}: {
  figures: MonthFigures;
  month: string;
  goalLink: string;
  yearLink: DetailLinkProps;
}) {
  const m = useT(monthText);
  const kf = useKitFormat();
  const loadFound = useCallback(() => loadMonthOneOffs(month), [month]);
  const found = useLoad(loadFound);
  const count = found.data?.payments?.length ?? 0;
  const loadYear = useCallback(() => loadMonthOneOffs(month, "year"), [month]);
  const yearCount = useLoad(loadYear).data?.payments?.length;
  const year = month.slice(0, 4);
  const items = figures.one_offs ?? [];
  const p = usePlanFormat();
  const money = (value: string) => (negative(value) ? kf.signedEuro(value) : kf.euro(value));
  const ws = figures.window_saving ?? null;
  const wsFirst = ws?.months[0];
  const wsLast = ws?.months[ws.months.length - 1];
  const wsSpan = wsFirst && wsLast ? (wsFirst === wsLast ? kf.shortMonth(wsFirst) : `${kf.shortMonth(wsFirst)}–${kf.shortMonth(wsLast)}`) : "";
  // Which of the year's one-offs fall in the window (a display comparison of their months).
  const inWindow = ws ? items.filter((o) => ws.months.includes(o.month.slice(0, 7))) : [];
  const outside = ws ? items.filter((o) => !ws.months.includes(o.month.slice(0, 7))) : [];
  const named = (list: typeof items) => list.map((o) => `${categoryLabel(o.category)} (${kf.shortMonth(o.month)})`).join(", ");
  const windowNote = ws && items.length > 0 ? m.windowNote(named(inWindow), named(outside)) : null;
  // The head's three small figures: the two largest items (display order only) and the months of
  // saving, else the mean saving; none when three cannot be filled.
  const largest = [...items].sort((a, b) => (toCents(b.amount) > toCents(a.amount) ? 1 : toCents(b.amount) < toCents(a.amount) ? -1 : 0));
  const tiles: ThreeFigure[] = largest.slice(0, 2).map((o) => ({ label: categoryLabel(o.category), value: kf.euro(o.amount) }));
  if (figures.one_off_months != null) tiles.push({ label: m.monthsTile, value: `≈ ${halfMonths(figures.one_off_months)}` });
  if (tiles.length < 3 && figures.saved_mean != null) tiles.push({ label: m.savingMean, value: kf.euro(figures.saved_mean) });
  return (
    <>
      <PanelHead
        eyebrow={m.eyebrow(kf.shortMonth(month))}
        number={kf.euro(figures.one_off)}
        tone="co"
        chips={
          <>
            {found.data ? <Chip nb>{m.oneOffPayments(count)}</Chip> : null}
            <Chip nb>{m.notInBudget}</Chip>
          </>
        }
      />
      <PanelBody>
        {found.error != null ? <ErrorNotice error={found.error} /> : null}
        <MonthOneOffsFound data={found.data ?? null} onChanged={found.reload} />
        <PanelStep title={`1 · ${m.yearTitle(year)}`}>
          {tiles[0] && tiles[1] && tiles[2] ? <ThreeFigures label={m.oneOffTitle(year)} figures={[tiles[0], tiles[1], tiles[2]]} /> : null}
          <OneOffSum items={items} total={kf.euro(figures.one_off_year)} year={year} />
          {/* §7.18 (n) 7: every payment of the year, with how it was decided */}
          <LinkRow link={yearLink} label={yearCount != null ? m.yearPayments(yearCount) : m.oneOffTitle(year)} />
        </PanelStep>
        {items.length > 0 ? (
          // Each one-off opens its payments, each payment its bank line (Luis's phone test of
          // 1 Dec 2026: „I should be able to go to the bank line for the one off purchase“).
          <PanelStep title={`2 · ${m.stepPayments}`}>
            <CollapsedList items={items} amountOf={(o) => o.amount}>
              {(o) => (
                <SubCategory
                  key={`${o.month}-${o.category}`}
                  label={m.itemLabel(categoryLabel(o.category), kf.shortMonth(o.month))}
                  figure={kf.euro(o.amount)}
                >
                  <CategoryPayments month={o.month.slice(0, 7)} category={o.category} tone="co" oneOff collapse />
                </SubCategory>
              )}
            </CollapsedList>
          </PanelStep>
        ) : null}
        <PanelStep title={`${items.length > 0 ? 3 : 2} · ${m.stepMonths}`}>
          {figures.saved_mean != null && figures.one_off_months != null ? (
            <Calc
              label={m.stepMonths}
              lines={[
                { op: "carry", label: m.oneOffTitle(year), value: kf.euro(figures.one_off_year) },
                { op: "÷", label: m.savingMean, value: kf.euro(figures.saved_mean) },
                { op: "=", label: m.monthsLine, value: `≈ ${halfMonths(figures.one_off_months)}` },
              ]}
            />
          ) : (
            <PanelNote>{m.monthsNone}</PanelNote>
          )}
        </PanelStep>
        {ws && wsSpan ? (
          // The window's saving without and with the one-offs (MonthFigures.window_saving).
          <PanelStep
            title={
              <>
                {`${items.length > 0 ? 4 : 3} · ${m.rateOver(wsSpan)}`}
                {windowNote ? <Fn n={1} /> : null}
              </>
            }
          >
            <CompareTable
              head={[m.colFigure, m.colWithout, m.colWith]}
              rows={[
                { label: m.savedRow, value: money(ws.saved_regular), mean: money(ws.saved), meanTone: "co" },
                {
                  label: m.rateRow,
                  value: ws.rate_regular != null ? p.wholePercent(ws.rate_regular) : "–",
                  mean: ws.rate != null ? p.wholePercent(ws.rate) : "–",
                  meanTone: "co",
                },
              ]}
            />
          </PanelStep>
        ) : null}
        <OneOffHow />
        <LinkRow link={{ href: goalLink }} label={m.goalLink} />
        {windowNote ? <Footnotes notes={[{ n: 1, text: windowNote }]} /> : null}
      </PanelBody>
    </>
  );
}

/** The year's one-offs' panel (33a v12 frame 21; §7.18 (n) 7, Luis 5 Dec 2026: „I'm not able to
 * see the payments themselves“): the year's total, every one-off payment of the year through the
 * chosen month with how it was decided, each opening its own panel (its bank line with the
 * one-off answers, frames 15–19), folded past COLLAPSED_SHOWN; the payees set back to normal;
 * the months of saving they are; the window's saving with and without them; how the app finds
 * them and the link to the goal. The total is the server's (`one_off_year`), never a sum here. */
export function OneOffYearPanel({ figures, month, goalLink }: { figures: MonthFigures; month: string; goalLink: string }) {
  const m = useT(monthText);
  const kf = useKitFormat();
  const loadFound = useCallback(() => loadMonthOneOffs(month, "year"), [month]);
  const found = useLoad(loadFound);
  const count = found.data?.payments?.length ?? 0;
  const year = month.slice(0, 4);
  const items = figures.one_offs ?? [];
  const p = usePlanFormat();
  const money = (value: string) => (negative(value) ? kf.signedEuro(value) : kf.euro(value));
  const ws = figures.window_saving ?? null;
  const wsFirst = ws?.months[0];
  const wsLast = ws?.months[ws.months.length - 1];
  const wsSpan = wsFirst && wsLast ? (wsFirst === wsLast ? kf.shortMonth(wsFirst) : `${kf.shortMonth(wsFirst)}–${kf.shortMonth(wsLast)}`) : "";
  // Which of the year's one-offs fall in the window (a display comparison of their months).
  const inWindow = ws ? items.filter((o) => ws.months.includes(o.month.slice(0, 7))) : [];
  const outside = ws ? items.filter((o) => !ws.months.includes(o.month.slice(0, 7))) : [];
  const named = (list: typeof items) => list.map((o) => `${categoryLabel(o.category)} (${kf.shortMonth(o.month)})`).join(", ");
  const windowNote = ws && items.length > 0 ? m.windowNote(named(inWindow), named(outside)) : null;
  return (
    <>
      <PanelHead
        eyebrow={m.eyebrow(year)}
        number={kf.euro(figures.one_off_year)}
        tone="co"
        chips={
          <>
            {found.data ? <Chip nb>{m.oneOffPayments(count)}</Chip> : null}
            <Chip nb>{m.notInBudget}</Chip>
          </>
        }
      />
      <PanelBody>
        {found.error != null ? <ErrorNotice error={found.error} /> : null}
        <MonthOneOffsFound
          data={found.data ?? null}
          onChanged={found.reload}
          title={m.oneOffTitle(year)}
          list={(payments) => (
            <CollapsedList items={oldestFirst(payments)} amountOf={(o) => o.amount}>
              {(o) => <OneOffRow key={o.allocation_id} payment={o} />}
            </CollapsedList>
          )}
        />
        <PanelStep title={`1 · ${m.stepMonths}`}>
          {figures.saved_mean != null && figures.one_off_months != null ? (
            <Calc
              label={m.stepMonths}
              lines={[
                { op: "carry", label: m.oneOffTitle(year), value: kf.euro(figures.one_off_year) },
                { op: "÷", label: m.savingMean, value: kf.euro(figures.saved_mean) },
                { op: "=", label: m.monthsLine, value: `≈ ${halfMonths(figures.one_off_months)}` },
              ]}
            />
          ) : (
            <PanelNote>{m.monthsNone}</PanelNote>
          )}
        </PanelStep>
        {ws && wsSpan ? (
          // The window's saving without and with the one-offs (MonthFigures.window_saving).
          <PanelStep
            title={
              <>
                {`2 · ${m.rateOver(wsSpan)}`}
                {windowNote ? <Fn n={1} /> : null}
              </>
            }
          >
            <CompareTable
              head={[m.colFigure, m.colWithout, m.colWith]}
              rows={[
                { label: m.savedRow, value: money(ws.saved_regular), mean: money(ws.saved), meanTone: "co" },
                {
                  label: m.rateRow,
                  value: ws.rate_regular != null ? p.wholePercent(ws.rate_regular) : "–",
                  mean: ws.rate != null ? p.wholePercent(ws.rate) : "–",
                  meanTone: "co",
                },
              ]}
            />
          </PanelStep>
        ) : null}
        <OneOffHow />
        <LinkRow link={{ href: goalLink }} label={m.goalLink} />
        {windowNote ? <Footnotes notes={[{ n: 1, text: windowNote }]} /> : null}
      </PanelBody>
    </>
  );
}

// --- Geändert seit dem Abschluss (frame 9) ---

/** The amber badge above a closed month whose figures changed since its closing; it opens what
 * changed (frame 23). */
export function ChangedChip({ link }: { link: DetailLinkProps }) {
  const m = useT(monthText);
  return (
    <p className="household-month-changed">
      <a {...link} className="household-month-changed-link">
        <Badge>{m.changed} ›</Badge>
      </a>
    </p>
  );
}

/** A money move's line (HealthMonthView.invested_to / withdrawn_from): the account's label, else
 * the Geldanlage code's. */
function moveLabel(move: MoneyMove): string {
  if (move.account_label) return move.account_label;
  if (move.category) return categoryLabel(move.category);
  return "–";
}

/**
 * „Geändert seit dem Abschluss“ (33a v12 frame 23, D242): what was booked onto the closed month
 * after it was stored (HealthMonthView.late_bookings), then the stored figures beside today's.
 * One late booking is the head's figure; several are counted, never summed here; none means a
 * setting changed the month.
 */
export function ChangedPanel({ view }: { view: HealthMonthView }) {
  const m = useT(monthText);
  const p = usePlanFormat();
  const kf = useKitFormat();
  const stored = view.stored;
  if (!stored) return null;
  const now = view.household;
  const short = kf.shortMonth(view.month);
  const late = view.late_bookings ?? [];
  const only = late.length === 1 ? late[0] : undefined;
  // The rows whose figure moved (a display comparison), else all of them; the savings rate last.
  const all: { key: "income" | "spending" | "saved"; label: string }[] = [
    { key: "income", label: m.income },
    { key: "spending", label: m.spending },
    { key: "saved", label: m.savedRow },
  ];
  const moved = all.filter((row) => toCents(stored[row.key]) !== toCents(now[row.key]));
  const rows = (moved.length > 0 ? moved : all).map((row) => ({
    label: row.label,
    value: money(stored[row.key]),
    mean: <b>{money(now[row.key])}</b>,
  }));
  rows.push({
    label: m.rateRow,
    value: stored.savings_rate != null ? p.wholePercent(stored.savings_rate) : "–",
    mean: <b>{now.savings_rate != null ? p.wholePercent(now.savings_rate) : "–"}</b>,
  });
  return (
    <>
      <PanelHead
        eyebrow={m.eyebrow(`${short} ${view.month.slice(0, 4)}`)}
        number={only ? kf.signedEuro(unsigned(only.amount)) : late.length > 1 ? m.lateCount(late.length) : m.settingChanged}
        tone="warn"
        chips={only ? <Chip nb>{negative(only.amount) ? m.spending : m.income}</Chip> : undefined}
      />
      <PanelBody>
        {late.length > 0 ? (
          <PanelStep title={m.lateBooked}>
            {late.map((b) => (
              <PaymentRow
                key={b.allocation_id}
                day={kf.numDay(b.confirmed_at.slice(0, 10))}
                label={b.name || b.payee || categoryLabel(b.category)}
                sub={m.bookedOnto(categoryLabel(b.category), short)}
                tone={groupTone(groupOfCode(b.category))}
                figure={kf.euro(unsigned(b.amount))}
              />
            ))}
          </PanelStep>
        ) : (
          <PanelNote>{m.settingChangedText(short)}</PanelNote>
        )}
        <PanelStep title={m.storedVsToday}>
          <CompareTable head={[m.colFigure, m.colStored, m.colToday]} rows={rows} muted="value" />
        </PanelStep>
      </PanelBody>
    </>
  );

  function money(value: string) {
    return negative(value) ? kf.signedEuro(value) : kf.euro(value);
  }
}

/** The spending group a household code sits in (HOUSEHOLD_SPENDING_GROUPS), for its colour. */
function groupOfCode(code: string): string {
  const withSubcategories = HOUSEHOLD_SPENDING_GROUPS.find((entry) => (entry.categories as string[]).includes(code))?.group;
  if (withSubcategories) return withSubcategories;
  // A group of one code is named by it (hh_clothing → clothing, rules/household/taxonomy.py).
  const own = code.startsWith("hh_") ? code.slice(3) : "";
  return Object.hasOwn(HOUSEHOLD_GROUP, own) ? own : "";
}
