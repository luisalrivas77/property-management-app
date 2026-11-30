// Haushalt › Monat's cards and their side panels in the redesign (phase 10 §7.14, mockup 33a):
// the month's income (the screen's main card), this month's budget, the spending by group, what
// is free to invest, what differs from the usual month and the year's one-offs. Every euro figure
// is the server's (D269): GET /health/months (HealthMonthView: the household month, `free`,
// `invested`, `still_free`, `plan`, `plan_difference`), GET /household/differences (its
// `figures`: the month against its mean, the groups, the year's one-offs) and GET
// /household-budget (`running`). Nothing here sums or subtracts money; a bar's width and the
// days left in the month are display arithmetic only.
"use client";

import { useCallback, useState, type ReactNode } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import { toCents } from "@/components/cashflow";
import { type DetailLinkProps } from "@/components/DetailPanel";
import {
  Badge,
  BigFigure,
  BudgetBar,
  BudgetBars,
  Button,
  Buttons,
  Calc,
  Card,
  CategoryRow,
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
import { ALLOCATION_CATEGORY, HOUSEHOLD_GROUP } from "@/components/labels";
import { Loading } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { useFormat, useT } from "@/i18n";
import { household } from "@/i18n/household";
import { monthText } from "@/i18n/householdMonth";
import { monthBudget } from "@/i18n/monthBudget";
import { ErrorNotice } from "@/lib/ErrorNotice";

type AllocationCategory = components["schemas"]["AllocationCategory"];
type HouseholdGroup = components["schemas"]["HouseholdGroup"];
type HealthMonthView = components["schemas"]["HealthMonthView"];
type CategoryDifferences = components["schemas"]["CategoryDifferences"];
type CategoryDifference = components["schemas"]["CategoryDifference"];
type MonthFigures = components["schemas"]["MonthFigures"];
type GroupMonth = components["schemas"]["GroupMonth"];
type BudgetRunning = components["schemas"]["BudgetRunning"];
type CategoryLines = components["schemas"]["CategoryLines"];
type CategoryPayment = components["schemas"]["CategoryPayment"];

/** The panels' kinds in the URL hash (`#d-<kind>-<id>`). */
export const INCOME_DETAIL = "einkommen";
export const FREE_DETAIL = "frei";
export const ONE_OFF_DETAIL = "einmalig";

/** How many of „Größte Ausgaben“ show before „Alle <N> Kategorien ▾“ (33a v12 frame 1). */
const BIGGEST_SHOWN = 3;
/** The months „Frei zum Anlegen“'s chart draws, the chosen one last. */
const CHART_MONTHS = 6;

/** The spending groups' colours of 33a (the letter icons); any other group is grey. */
const GROUP_TONE: Partial<Record<HouseholdGroup, Tone>> = {
  housing: "cwo",
  groceries: "cle",
  dining: "ces",
  mobility: "cmo",
  travel: "cre",
  insurance: "cve",
  clothing: "ckl",
  leisure_travel: "cfr",
  personal_care: "cdr",
};

export function groupLabel(group: string): string {
  return HOUSEHOLD_GROUP[group as HouseholdGroup] ?? group;
}

export function categoryLabel(category: string): string {
  return ALLOCATION_CATEGORY[category as AllocationCategory] ?? category;
}

function negative(value: string | null | undefined): boolean {
  return value != null && toCents(value) < 0n;
}

function nonZero(value: string | null | undefined): boolean {
  return value != null && toCents(value) !== 0n;
}

/** „8.5“ (the server's half months) → „8½“; „0.5“ → „½“; „8.0“ → „8“. */
function halfMonths(value: string): string {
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
}

function useMonthWords(state: MonthState) {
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
  const { kf, short, span } = useMonthWords(state);
  const figures = state.differences?.figures;
  const income = figures?.income ?? state.view?.household.income;
  const chips: ReactNode[] = [];
  if (figures?.income_mean != null && figures.income_difference != null) {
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
      suffix={state.running ? m.soFarSuffix : undefined}
      link={link}
      number={income != null ? kf.euro(income) : "–"}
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
  const rows: [string, string][] = Object.entries(sources).filter(([, amount]) => nonZero(amount));
  if (nonZero(h.rental_result)) rows.push([flat, h.rental_result]);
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
  if (nonZero(h.rental_result)) notes.push({ n: 1, text: m.flatNote });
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
        {figures?.income_mean != null ? (
          <PanelStep title={m.stepMean}>
            {/* TODO(monat-v12-server): one row per source (Gehalt, Mietkonto, Kindergeld, …) with
                its own mean, from MonthFigures.income_sources once the server branch is merged;
                until then the month's income against its mean. */}
            <CompareTable
              head={[m.colSource, short, m.meanOver(span)]}
              rows={[{ label: m.incomeOf(short), value: <b>{kf.euro(figures.income)}</b>, mean: kf.euro(figures.income_mean) }]}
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
function letter(label: string): string {
  return label.charAt(0).toUpperCase();
}

/** A row's tone by its spending group (33a's colours); any other group is grey. */
function groupTone(group: string): Tone {
  return GROUP_TONE[group as HouseholdGroup] ?? "muted";
}

/** „45 €“ of a negative server figure: its sign dropped for „45 € drüber“ (text, not arithmetic). */
function unsigned(value: string): string {
  return value.startsWith("-") ? value.slice(1) : value;
}

/**
 * The month's budget (33a v12 frames 1, 3–6): „B“, „Budget im Nov. · läuft“ (or „· abgeschlossen“).
 * With targets the money left (amber „83 € drüber“ when over) and a bar each for Notwendiges and
 * Wünsche; without targets the month's spending, its mean and the setup box (frame 5); below three
 * closed months the spending and why there is no budget yet (frame 6). Then the month's one-offs
 * (frame 4) and the largest groups, three shown and the rest under „Alle N Kategorien ▾“.
 */
export function MonthBudgetCard({
  state,
  links,
  read,
  spendingRead,
  className,
}: {
  state: MonthState;
  links: BudgetLinks;
  /** GET /household-budget's read: the running month's card says while it reads or when it
   * failed, and the other cards never wait for it. */
  read: "loading" | "failed" | "done";
  /** GET /household/differences' read for the month (the groups and the spending). */
  spendingRead: "loading" | "failed" | "done";
  className?: string;
}) {
  const m = useT(monthText);
  const t = useT(household);
  const { kf, short } = useMonthWords(state);
  const figures = state.differences?.figures;
  const b = state.budget;
  const title = m.budgetCard(short);
  const spending = figures?.spending ?? state.view?.household.regular_spending;
  const spendingFigure = <BigFigure>{spending != null ? kf.euro(spending) : "–"}</BigFigure>;
  const usual =
    figures?.spending_mean != null && figures.spending_difference != null ? (
      <OneLine>
        {m.usualLine(kf.euro(figures.spending_mean))}
        <span className={negative(figures.spending_difference) ? undefined : "k-w"}>{kf.signedEuro(figures.spending_difference)}</span>
      </OneLine>
    ) : null;

  let top: ReactNode;
  if (!state.enough) {
    // Frame 6: below three closed months there is no mean and no budget yet.
    top = (
      <>
        {spendingFigure}
        <OneLine>{m.budgetFromThree(state.closedCount)}</OneLine>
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
  } else if (state.running && b && (b.need_budget != null || b.want_budget != null)) {
    // Frames 1, 24: the running month against its budget.
    const over = negative(b.left);
    const fill = (spent: string, whole: string | null | undefined, left: string | null | undefined) => {
      if (negative(left)) return 1;
      if (whole == null || toCents(whole) <= 0n) return 0;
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
    top = (
      <>
        <BigFigure over={over}>{over ? m.overBy(kf.euro(unsigned(b.left))) : m.stillLeft(kf.euro(b.left))}</BigFigure>
        <BudgetBars label={title}>
          <BudgetBar
            label={m.needs}
            tone="cn"
            fill={fill(b.need, b.need_budget, b.need_left)}
            over={negative(b.need_left)}
            figure={barFigure(b.need_left)}
            link={links.need}
          />
          <BudgetBar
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
  } else if (state.running && read !== "done") {
    const failed = read === "failed";
    top = (
      <>
        {spendingFigure}
        <p className="k-oneline" role={failed ? "alert" : undefined} aria-busy={failed ? undefined : true}>
          {failed ? t.budgetFailed : t.budgetReading}
        </p>
      </>
    );
  } else {
    // TODO(monat-v12-server): a closed month's budget (frames 3, 4, 9: „83 € drüber“ / „357 €
    // übrig“ and its two bars) comes from GET /household-budget?month=YYYY-MM on the server
    // branch; until it is merged a closed month shows its spending and its mean only.
    top = (
      <>
        {spendingFigure}
        {usual}
      </>
    );
  }

  const monthOneOffs = (figures?.one_offs ?? []).filter((o) => o.month.slice(0, 7) === state.month);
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
  let biggest: ReactNode;
  if (!figures) {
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
      <CardHead icon="B" suffix={state.running ? m.runningSuffix : m.closedSuffix} link={links.head}>
        {title}
      </CardHead>
      {top}
      {monthOneOffs.length > 0 ? (
        <>
          <SectionLabel>{m.oneOffSlab}</SectionLabel>
          <div>
            {monthOneOffs.map((o) => (
              <CategoryRow
                key={`${o.month}-${o.category}`}
                icon={letter(categoryLabel(o.category))}
                tone="co"
                label={categoryLabel(o.category)}
                figure={kf.euro(o.amount)}
                link={links.oneOff}
              />
            ))}
          </div>
        </>
      ) : null}
      {biggest ? (
        <>
          <SectionLabel>{m.biggest}</SectionLabel>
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
}: {
  state: MonthState;
  group: GroupMonth;
  planFor: PlanFor;
  /** The day the plan's scenario was saved, when one names a code of this group. */
  plannedSince: string | null;
  /** Beside a plan, while the month is not final: that its figures can still move, and the lines
   * still waiting in Zu prüfen. */
  waiting?: ReactNode;
}) {
  const m = useT(monthText);
  const t = useT(household);
  const { kf, longShort } = useMonthWords(state);
  const codes = group.codes ?? [];
  const groupPlan = planFor(group.group, null);
  const chips: ReactNode[] = [];
  if (group.mean != null)
    chips.push(
      <Chip key="mean" nb>
        Ø {kf.euro(group.mean)}
      </Chip>,
    );
  // TODO(monat-v12-server): the chip „+50 €“ (GroupMonth.difference) once the server branch is merged.
  return (
    <>
      <PanelHead
        eyebrow={m.spendingEyebrow(longShort)}
        number={kf.euro(group.amount)}
        tone="accent"
        chips={chips.length > 0 ? chips : undefined}
        sub={groupPlan ? t.plannedLine(kf.euro(groupPlan.planned), groupPlan.text) : undefined}
      />
      <PanelBody>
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
        {plannedSince ? <PanelNote>{m.plannedSince(plannedSince)}</PanelNote> : null}
        {waiting ? <PanelNote>{waiting}</PanelNote> : null}
      </PanelBody>
    </>
  );
}

function loadLines(month: string, category: AllocationCategory): Promise<CategoryLines> {
  return ok(api.GET("/api/household/lines", { params: { query: { month, category } } }));
}

/** The payments counted under one category in the month (GET /household/lines), oldest first,
 * as 33a's payment rows: the day, the payee and the amount, a payment marked one-off with
 * „Einmalig“ under its payee. `action` adds a control under a payment's row (frame 22's per-row
 * „Als einmalig markieren“). */
export function CategoryPayments({
  month,
  category,
  tone,
  action,
}: {
  month: string;
  category: AllocationCategory;
  tone?: Tone;
  action?: (payment: CategoryPayment, reload: () => void) => ReactNode;
}) {
  const t = useT(household);
  const f = useFormat();
  const kf = useKitFormat();
  const load = useCallback(() => loadLines(month, category), [month, category]);
  const state = useLoad(load);
  return (
    <Loading state={state}>
      {(lines) => {
        const payments = lines.payments ?? [];
        if (payments.length === 0) return <p className="k-one">{t.differenceNoPayments}</p>;
        return (
          <>
            {payments.map((p) => (
              <div key={p.allocation_id} className="household-pay">
                <PaymentRow
                  day={kf.numDay(p.booked_on)}
                  label={p.payee || p.purpose || categoryLabel(p.category)}
                  sub={p.one_off ? t.oneOffBadge : undefined}
                  tone={tone}
                  figure={f.money(unsigned(p.amount))}
                />
                {action ? action(p, state.reload) : null}
              </div>
            ))}
          </>
        );
      }}
    </Loading>
  );
}

// --- Frei zum Anlegen (frames 2, 7, 8, 26) ---

/** A bar's height of the chart: a display ratio of the server's figure to the chart's largest
 * (never money arithmetic; D269). */
function ratio(value: string | null | undefined, top: number): number {
  if (value == null || top <= 0) return 0;
  return Math.max(0, Number(value)) / top;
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
  reserveLink,
  className,
}: {
  state: MonthState;
  link: DetailLinkProps;
  /** „Angelegt ›“: the month's saved and invested money. */
  savedLink: DetailLinkProps;
  /** „X € anlegen ›“ under a closed month with money still free. */
  investLink: DetailLinkProps;
  /** „Als Reserve behalten“: the reserve. */
  reserveLink: CardLink;
  className?: string;
}) {
  const m = useT(monthText);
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
  if (state.running && b?.estimate != null) {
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
  const shownValue = state.running && b?.estimate != null ? b.estimate : v.free;

  // The usual month (without one-offs) of the last six months, the chosen one last; the running
  // month's bar is its estimate, dashed.
  const shown = state.months.filter((mv) => mv.month <= state.month).slice(-CHART_MONTHS);
  const value = (mv: HealthMonthView) =>
    state.running && mv.month === state.month && b?.estimate != null ? b.estimate : mv.household.free_cash;
  const top = Math.max(0, ...shown.map((mv) => Number(value(mv))), plan != null ? Number(plan) : 0);
  const bars = shown.map((mv) => {
    const val = value(mv);
    return {
      label: kf.shortMonth(mv.month),
      height: ratio(val, top),
      // Below the plan: a display comparison of two server figures.
      low: plan != null && toCents(val) < toCents(plan),
      estimate: state.running && mv.month === state.month && b?.estimate != null,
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
      {stillFree ? (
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
export function FreePanel({ state }: { state: MonthState }) {
  const m = useT(monthText);
  const f = useFormat();
  const { kf, short, longShort } = useMonthWords(state);
  const v = state.view;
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
          <PanelStep title={`1 · ${m.stepUsual}`}>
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
          <PanelStep title={`2 · ${m.stepWithOneOff}`}>
            <Calc label={m.stepWithOneOff} lines={withOne} />
          </PanelStep>
          {/* TODO(monat-v12-server): step 3 „Woher das Geld kam“, one row per account the money
              came from („Aus dem Tagesgeld 13.080 €“), from HealthMonthView.withdrawn_from once the
              server branch is merged; the plan's step is then 4. */}
          {v.plan != null && v.plan_difference != null ? (
            <PanelStep title={`3 · ${m.stepPlan}`}>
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
        {v.invested != null && v.still_free != null ? (
          <PanelStep title={next(m.stepInvested)}>
            {/* TODO(monat-v12-server): one line per account or Geldanlage code („Depot
                (Sparplan) 1.000 €“, „Tagesgeld 480 €“) from HealthMonthView.invested_to, and what
                is still free per kind against the household's investment split, once the server
                branch is merged; until then the month's invested total. */}
            <Calc
              label={m.stepInvested}
              lines={[
                { op: "carry", label: m.free, value: kf.euro(v.free) },
                { op: "−", label: m.invested, value: kf.euro(v.invested) },
                { op: "=", label: m.stillFree, value: kf.euro(v.still_free) },
              ]}
            />
          </PanelStep>
        ) : null}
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
                { op: "=", label: m.rateLine(short), value: f.percent(h.savings_rate) },
              ]}
            />
          </PanelStep>
        ) : null}
        <Footnotes notes={[{ n: 1, text: m.principalNote }]} />
      </PanelBody>
    </>
  );
}

// --- Anders als sonst (frames 1, 22) ---

/**
 * „Anders als sonst“ (33a v12 frame 1): „±“ in amber, „gegen Ø ›“ beside the title, then a row per
 * difference with its letter in its group's colour, the difference as a chip (amber more, green
 * less) and the month's amount; each opens its panel (frame 22). Below three closed months there
 * is no mean, so no card.
 */
export function MonthDifferencesCard({
  differences,
  link,
  className,
}: {
  differences: CategoryDifferences;
  link: (category: string) => DetailLinkProps;
  className?: string;
}) {
  const m = useT(monthText);
  const t = useT(household);
  const kf = useKitFormat();
  if (!differences.enough) return null;
  // TODO(monat-v12-server): frame 1 draws a row per spending GROUP („Lebensmittel +80 € 640 €“);
  // the server branch adds `GroupMonth.difference` / `named`. Until it is merged the rows are the
  // server's categories, each in its group's colour.
  const categories = differences.categories ?? [];
  const first = categories[0];
  return (
    <Card variant="top" tone="warn" label={m.differentTitle} className={className}>
      <CardHead icon="±" aside={m.againstMean} link={first ? link(first.category) : undefined}>
        {m.differentTitle}
      </CardHead>
      {categories.length === 0 ? (
        <OneLine>{differences.final ? t.differencesNone : t.differencesNoneSoFar}</OneLine>
      ) : (
        // Frame 1 draws every difference, no fold.
        <div>{categories.map((d) => differenceRow(d))}</div>
      )}
    </Card>
  );

  function differenceRow(d: CategoryDifference) {
    const label = categoryLabel(d.category);
    return (
      <CategoryRow
        key={d.category}
        icon={letter(groupLabel(d.group))}
        tone={groupTone(d.group)}
        label={label}
        chip={<Chip tone={negative(d.difference) ? "up" : "warn"}>{kf.signedEuro(d.difference)}</Chip>}
        figure={kf.euro(d.amount)}
        link={link(d.category)}
      />
    );
  }
}

/** A named category: the month against its mean, and the payments behind the month. */
export function DifferenceMonthPanel({
  differences,
  difference,
  onChanged,
}: {
  differences: CategoryDifferences;
  difference: CategoryDifference;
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
  const more = !negative(difference.difference);
  return (
    <>
      <PanelHead
        eyebrow={m.differentTitle}
        number={kf.signedEuro(difference.difference)}
        tone={more ? "warn" : "up"}
        chips={<Chip nb>{m.insteadOf(kf.euro(difference.amount), kf.euro(difference.mean))}</Chip>}
      />
      <PanelBody>
        <PanelStep title={m.stepDifference}>
          <Calc
            label={m.stepDifference}
            lines={[
              { op: "", label: m.categoryIn(categoryLabel(difference.category), short), value: kf.euro(difference.amount) },
              { op: "−", label: m.meanOver(span), value: kf.euro(difference.mean) },
              {
                op: "=",
                label: more ? m.moreThanUsual : m.lessThanUsual,
                value: kf.signedEuro(difference.difference),
              },
            ]}
          />
        </PanelStep>
        <PanelStep title={m.paymentsIn(short)}>
          <CategoryPayments
            month={differences.month}
            category={difference.category}
            tone="warn"
            action={(payment, reload) => (
              <MarkPayment
                payment={payment}
                onChanged={() => {
                  reload();
                  onChanged();
                }}
              />
            )}
          />
        </PanelStep>
      </PanelBody>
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

// --- Einmaliges (frames 2, 21) ---

/** The year's one-offs (33a v12 frame 2): „1×“ in the one-offs' colour, „Einmaliges 2026 ›“, their
 * sum, „≈ 8½ Monate Sparen“ and „nicht im Budget“, then a row per one-off with its month. The card
 * opens the one-offs' panel; its rows are no links of their own (the card is). */
export function OneOffCard({ figures, month, link, className }: { figures: MonthFigures; month: string; link: DetailLinkProps; className?: string }) {
  const m = useT(monthText);
  const kf = useKitFormat();
  if (!nonZero(figures.one_off_year)) return null;
  const title = m.oneOffTitle(month.slice(0, 4));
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
      <div>
        {(figures.one_offs ?? []).map((o) => (
          <OneOffRow key={`${o.month}-${o.category}`} category={o.category} month={kf.shortMonth(o.month)} amount={kf.euro(o.amount)} />
        ))}
      </div>
    </Card>
  );
}

/** One one-off in the card: its letter in the one-offs' colour, its name, its month and amount,
 * and the arrow of the card it opens (frame 2 draws it on each row). */
function OneOffRow({ category, month, amount }: { category: AllocationCategory; month: string; amount: string }) {
  const label = categoryLabel(category);
  return (
    <span className="k-crow k-tone-co">
      <span className="k-ic" aria-hidden="true">
        {letter(label)}
      </span>
      <span className="k-n">
        {label}
        <span className="k-m">{month}</span>
      </span>
      <span />
      <b>{amount}</b>
      <span className="k-c" aria-hidden="true">
        ›
      </span>
    </span>
  );
}

/** The one-offs' panel (33a v12 frame 21): the year's sum in the one-offs' colour with the two
 * largest items and the months of saving it is; each item and their sum; the months of saving;
 * the switches of what counts as one-off, with the link to the goal. */
export function OneOffPanel({
  figures,
  month,
  switches,
  switchesLink,
  goalLink,
}: {
  figures: MonthFigures;
  month: string;
  /** The switches as rows (the plan's), or null before the plan is read: then a link to them. */
  switches: ReactNode | null;
  switchesLink: DetailLinkProps;
  goalLink: string;
}) {
  const m = useT(monthText);
  const kf = useKitFormat();
  const year = month.slice(0, 4);
  const items = figures.one_offs ?? [];
  const sum: CalcLine[] = items.map((o, index) => ({
    key: `${o.month}-${o.category}`,
    op: index === 0 ? "" : "+",
    label: m.itemLabel(categoryLabel(o.category), kf.shortMonth(o.month)),
    value: kf.euro(o.amount),
  }));
  sum.push({ op: "=", label: m.oneOffTitle(year), value: kf.euro(figures.one_off_year) });
  // The head's three small figures: the two largest items (display order only) and the months of
  // saving, else the mean saving; none when three cannot be filled.
  const largest = [...items].sort((a, b) => (toCents(b.amount) > toCents(a.amount) ? 1 : toCents(b.amount) < toCents(a.amount) ? -1 : 0));
  const tiles: ThreeFigure[] = largest.slice(0, 2).map((o) => ({ label: categoryLabel(o.category), value: kf.euro(o.amount) }));
  if (figures.one_off_months != null) tiles.push({ label: m.monthsTile, value: `≈ ${halfMonths(figures.one_off_months)}` });
  if (tiles.length < 3 && figures.saved_mean != null) tiles.push({ label: m.savingMean, value: kf.euro(figures.saved_mean) });
  return (
    <>
      <PanelHead
        eyebrow={m.eyebrow(year)}
        number={kf.euro(figures.one_off_year)}
        tone="co"
        chips={<Chip nb>{m.notInBudgetChip}</Chip>}
      >
        {tiles[0] && tiles[1] && tiles[2] ? <ThreeFigures label={m.oneOffTitle(year)} figures={[tiles[0], tiles[1], tiles[2]]} /> : null}
      </PanelHead>
      <PanelBody>
        <PanelStep title={`1 · ${m.stepAmount}`}>
          <Calc label={m.stepAmount} lines={sum} />
        </PanelStep>
        <PanelStep title={`2 · ${m.stepMonths}`}>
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
        {/* TODO(monat-v12-server): step 3 „Sparquote Jun.–Okt.“ (33a v12 frame 21), the window's
            Gespart and Sparquote without and with the one-offs side by side, with its footnote on
            which one-offs fall in the window; GET /household/differences carries neither. The
            switches' step is then 4. */}
        <PanelStep title={`3 · ${m.switchesLink}`}>
          {switches ?? <LinkRow link={switchesLink} label={m.switchesLink} sub={m.switchesLinkSub} />}
          <LinkRow link={{ href: goalLink }} label={m.goalLink} />
          <Footnotes notes={[{ text: m.switchOnNote }]} />
        </PanelStep>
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
