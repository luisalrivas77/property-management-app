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
  Calc,
  Card,
  CardHead,
  Chip,
  FigureRow,
  FigureTiles,
  Fn,
  Footnotes,
  LinkCard,
  LinkRow,
  MainCard,
  MiniChart,
  NoteLine,
  PanelBody,
  PanelHead,
  PanelNote,
  PanelStep,
  ProgressRow,
  RowList,
  type CalcLine,
  type FigureTile,
  type Tone,
  useKitFormat,
} from "@/components/kit";
import { ALLOCATION_CATEGORY, HOUSEHOLD_GROUP } from "@/components/labels";
import { Loading } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { useFormat, useT } from "@/i18n";
import { household } from "@/i18n/household";
import { monthText } from "@/i18n/householdMonth";

type AllocationCategory = components["schemas"]["AllocationCategory"];
type HouseholdGroup = components["schemas"]["HouseholdGroup"];
type HealthMonthView = components["schemas"]["HealthMonthView"];
type CategoryDifferences = components["schemas"]["CategoryDifferences"];
type CategoryDifference = components["schemas"]["CategoryDifference"];
type MonthFigures = components["schemas"]["MonthFigures"];
type GroupMonth = components["schemas"]["GroupMonth"];
type BudgetRunning = components["schemas"]["BudgetRunning"];
type CategoryLines = components["schemas"]["CategoryLines"];

/** The panels' kinds in the URL hash (`#d-<kind>-<id>`). */
export const INCOME_DETAIL = "einkommen";
export const FREE_DETAIL = "frei";
export const ONE_OFF_DETAIL = "einmalig";

/** How many of „Was diesen Monat anders ist“ show before „Alle <N> anzeigen“. */
const DIFFERENCES_SHOWN = 3;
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

/** The group's letter in its colour (33a „W Wohnen“). */
function GroupIcon({ group }: { group: string }) {
  const tone = GROUP_TONE[group as HouseholdGroup] ?? "muted";
  return (
    <span className={`k-ic k-tone-${tone} household-month-ic`} aria-hidden="true">
      {groupLabel(group).charAt(0).toUpperCase()}
    </span>
  );
}

/** „8.5“ (the server's half months) → „8½“; „0.5“ → „½“; „8.0“ → „8“. */
function halfMonths(value: string): string {
  const [whole = "0", part = "0"] = value.split(".");
  const half = part.startsWith("5");
  if (whole === "0" && half) return "½";
  return `${whole}${half ? "½" : ""}`;
}

/** The days still to come in the running month after today (display only). */
function daysLeft(today: string): number {
  const year = Number(today.slice(0, 4));
  const month = Number(today.slice(5, 7));
  const day = Number(today.slice(8, 10));
  return new Date(year, month, 0).getDate() - day;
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

/** The month's income, the main card: its mean and difference as chips, or why there is none. */
export function MonthIncomeCard({ state, link, className }: { state: MonthState; link: DetailLinkProps; className?: string }) {
  const m = useT(monthText);
  const { kf, short, span } = useMonthWords(state);
  const figures = state.differences?.figures;
  const income = figures?.income ?? state.view?.household.income;
  const chips: ReactNode[] = [];
  if (figures?.income_mean != null && figures.income_difference != null) {
    chips.push(
      <Chip key="mean" neutral>
        {m.meanChip(span, kf.euro(figures.income_mean))}
      </Chip>,
      <Chip key="difference" tone={negative(figures.income_difference) ? "down" : "up"}>
        {kf.signedEuro(figures.income_difference)}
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
      tone="accent"
      title={m.incomeTitle(short, state.running)}
      link={link}
      number={income != null ? kf.euro(income) : "–"}
      chips={chips.length > 0 ? chips : undefined}
    />
  );
}

/** The income's panel: how it adds up (the accounts' income plus the flat's result) and where
 * the accounts' income came from. */
export function IncomePanel({ state, sources }: { state: MonthState; sources: Record<string, string> }) {
  const m = useT(monthText);
  const { kf, span, longShort } = useMonthWords(state);
  const h = state.view?.household;
  const figures = state.differences?.figures;
  if (!h) return null;
  const rows = Object.entries(sources).filter(([, amount]) => nonZero(amount));
  rows.sort(([, a], [, b]) => {
    const diff = toCents(b) - toCents(a);
    return diff > 0n ? 1 : diff < 0n ? -1 : 0;
  });
  return (
    <>
      <PanelHead
        eyebrow={m.eyebrow(longShort)}
        number={kf.euro(h.income)}
        tone="muted"
      />
      {figures?.income_mean != null ? <p className="k-one">{m.soFarMean(state.running, kf.euro(figures.income_mean))}</p> : null}
      <PanelBody>
        <PanelStep title={`1 · ${m.stepIncome}`}>
          <Calc
            label={m.stepIncome}
            lines={[
              { op: "", label: m.privateIncome, value: kf.euro(h.private_income) },
              {
                op: "+",
                label: (
                  <>
                    {m.flatResult}
                    <Fn n={1} />
                  </>
                ),
                value: kf.signedEuro(h.rental_result),
              },
              { op: "=", label: m.incomeOf(longShort), value: kf.euro(h.income) },
            ]}
          />
          {state.running ? <PanelNote>{m.runningNote}</PanelNote> : null}
        </PanelStep>
        <PanelStep title={`2 · ${m.stepSources}`}>
          {rows.length > 0 ? (
            <RowList label={m.stepSources}>
              {rows.map(([code, amount]) => (
                <FigureRow key={code} label={categoryLabel(code)} figure={kf.euro(amount)} />
              ))}
            </RowList>
          ) : (
            <PanelNote>{m.noSources}</PanelNote>
          )}
        </PanelStep>
        {figures?.income_mean != null && figures.income_difference != null ? (
          <PanelStep title={`3 · ${m.stepMean}`}>
            <Calc
              label={m.stepMean}
              lines={[
                { op: "", label: m.incomeOf(longShort), value: kf.euro(figures.income) },
                { op: "−", label: m.meanOver(span), value: kf.euro(figures.income_mean) },
                {
                  op: "=",
                  label: negative(figures.income_difference) ? m.lessThanUsual : m.moreThanUsual,
                  value: kf.signedEuro(figures.income_difference),
                },
              ]}
            />
          </PanelStep>
        ) : null}
        <Footnotes notes={[{ n: 1, text: m.flatNote }]} />
      </PanelBody>
    </>
  );
}

// --- Monatsbudget (frame 1) ---

/** This month's budget: what is left, and Notwendiges and Wünsche each against their part. Only
 * for the running month with targets; otherwise a link to the budget's panel. */
export function MonthBudgetCard({
  state,
  link,
  read,
  className,
}: {
  state: MonthState;
  link: DetailLinkProps;
  /** GET /household-budget's read: the running month's card says while it reads or when it
   * failed, and the other cards never wait for it. */
  read: "loading" | "failed" | "done";
  className?: string;
}) {
  const m = useT(monthText);
  const t = useT(household);
  const { kf, short } = useMonthWords(state);
  const b = state.budget;
  if (!b && state.running && read !== "done") {
    const failed = read === "failed";
    return (
      <div className={className}>
        <LinkCard
          link={{
            ...link,
            "aria-label": failed ? t.budgetFailedAria : t.budgetReadingAria,
            "aria-busy": failed ? undefined : true,
          }}
          label={m.budgetTitle(short)}
          sub={failed ? t.budgetFailed : t.budgetReading}
        />
      </div>
    );
  }
  if (!b) {
    return (
      <div className={className}>
        <LinkCard
          link={link}
          label={state.running ? m.noBudget : m.budgetLink}
          sub={state.running ? m.noBudgetSub : m.budgetLinkSub}
        />
      </div>
    );
  }
  const over = negative(b.left);
  const part = (spent: string, whole: string | null | undefined) => {
    if (whole == null || toCents(whole) <= 0n) return null;
    return Number(spent) / Number(whole);
  };
  const leftWords = (value: string | null | undefined) =>
    value == null ? "–" : negative(value) ? m.overBy(kf.euro(value.replace("-", ""))) : m.stillLeft(kf.euro(value));
  return (
    <Card link={link} className={className}>
      <CardHead more>{m.budgetTitle(short)}</CardHead>
      <span className={`k-big2${over ? " household-month-over" : ""}`}>
        {over ? m.budgetOver(kf.euro(b.left.replace("-", ""))) : m.budgetLeft(kf.euro(b.left))}
      </span>
      <span className="k-one">{m.budgetOf(kf.euro(b.budget), daysLeft(state.today))}</span>
      <span className="household-month-bars">
        <ProgressRow
          label={m.needs}
          fraction={part(b.need, b.need_budget)}
          figure={leftWords(b.need_left)}
          tone={negative(b.need_left) ? "down" : "accent"}
        />
        <ProgressRow
          label={m.wants}
          fraction={part(b.want, b.want_budget)}
          figure={leftWords(b.want_left)}
          tone={negative(b.want_left) ? "down" : "go"}
        />
      </span>
    </Card>
  );
}

// --- Ausgaben (frames 1, 6, 9) ---

/** The month's regular spending by group, each group opening its panel. */
export function MonthSpendingCard({
  state,
  groupLink,
  read,
  className,
}: {
  state: MonthState;
  groupLink: (group: string) => DetailLinkProps;
  /** GET /household/differences' read for the month: the card says while it reads or when it
   * failed, so the column is never silently empty. */
  read: "loading" | "failed" | "done";
  className?: string;
}) {
  const m = useT(monthText);
  const { kf, short, span } = useMonthWords(state);
  const figures = state.differences?.figures;
  if (!figures) {
    if (read === "done") return null;
    return (
      <Card label={m.spendingTitle(short, state.running)} className={className}>
        <CardHead>{m.spendingTitle(short, state.running)}</CardHead>
        <p className="k-one" role={read === "failed" ? "alert" : undefined} aria-busy={read === "loading" ? true : undefined}>
          {read === "failed" ? m.spendingFailed : m.spendingReading}
        </p>
      </Card>
    );
  }
  const groups = (figures.groups ?? []).filter((g) => nonZero(g.amount));
  return (
    <Card label={m.spendingTitle(short, state.running)} className={className}>
      <CardHead>{m.spendingTitle(short, state.running)}</CardHead>
      <span className="k-big2">{kf.euro(figures.spending)}</span>
      <span className="k-one">
        {figures.spending_mean != null && figures.spending_difference != null
          ? m.meanLine(span, kf.euro(figures.spending_mean), kf.signedEuro(figures.spending_difference))
          : m.meansFrom}
      </span>
      {groups.length > 0 ? (
        <RowList label={m.spendingTitle(short, state.running)}>
          {groups.map((g) => (
            <LinkRow key={g.group} link={groupLink(g.group)} lead={<GroupIcon group={g.group} />} label={groupLabel(g.group)} figure={kf.euro(g.amount)} />
          ))}
        </RowList>
      ) : (
        <p className="k-one">{m.noSpending}</p>
      )}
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
  budgetLink,
  waiting,
}: {
  state: MonthState;
  group: GroupMonth;
  planFor: PlanFor;
  /** The day the plan's scenario was saved, when one names a code of this group. */
  plannedSince: string | null;
  budgetLink: DetailLinkProps;
  /** Beside a plan, while the month is not final: that its figures can still move, and the lines
   * still waiting in Zu prüfen. */
  waiting?: ReactNode;
}) {
  const m = useT(monthText);
  const t = useT(household);
  const { kf, longShort } = useMonthWords(state);
  const codes = group.codes ?? [];
  const [openCode, setOpenCode] = useState<string | null>(codes[0]?.category ?? null);
  const groupPlan = planFor(group.group, null);
  return (
    <>
      <PanelHead eyebrow={m.spendingEyebrow(longShort)} number={kf.euro(group.amount)} tone="muted" />
      <p className="k-one">{group.mean != null ? m.soFarMean(state.running, kf.euro(group.mean)) : m.meansFrom}</p>
      {groupPlan ? <p className="k-one">{t.plannedLine(kf.euro(groupPlan.planned), groupPlan.text)}</p> : null}
      <PanelBody>
        <PanelStep title={t.subcategories}>
          <ul className="detail-rows household-panel-rows">
            {codes.map((code) => {
              const plan = planFor(group.group, code.category);
              const expanded = openCode === code.category;
              return (
                <li key={code.category}>
                  <button
                    type="button"
                    className="detail-row household-code-row"
                    aria-expanded={expanded}
                    aria-label={t.codePayments(categoryLabel(code.category))}
                    onClick={() => setOpenCode(expanded ? null : code.category)}
                  >
                    <span className="detail-row-text">
                      <span className="detail-row-title">{categoryLabel(code.category)}</span>
                      {code.mean != null ? <span className="detail-row-sub">Ø {kf.euro(code.mean)}</span> : null}
                      {plan ? <span className="detail-row-sub">{t.plannedLine(kf.euro(plan.planned), plan.text)}</span> : null}
                    </span>
                    <strong className="money">{kf.euro(code.amount)}</strong>
                    <span aria-hidden="true">{expanded ? "▾" : "▸"}</span>
                  </button>
                  {expanded ? <CategoryPayments month={state.month} category={code.category} /> : null}
                </li>
              );
            })}
          </ul>
        </PanelStep>
        {plannedSince ? <PanelNote>{m.plannedSince(plannedSince)}</PanelNote> : null}
        {waiting ? <PanelNote>{waiting}</PanelNote> : null}
        <LinkCard link={budgetLink} label={m.budgetLink} sub={m.budgetLinkSub} />
      </PanelBody>
    </>
  );
}

function loadLines(month: string, category: AllocationCategory): Promise<CategoryLines> {
  return ok(api.GET("/api/household/lines", { params: { query: { month, category } } }));
}

/** The payments counted under one category in the month (GET /household/lines), oldest first,
 * each with its payee, day and account, a payment marked one-off with its badge; the server's
 * sum under them, and the sum without the one-offs when they differ. */
export function CategoryPayments({ month, category }: { month: string; category: AllocationCategory }) {
  const t = useT(household);
  const f = useFormat();
  const load = useCallback(() => loadLines(month, category), [month, category]);
  const state = useLoad(load);
  return (
    <Loading state={state}>
      {(lines) => {
        const payments = lines.payments ?? [];
        if (payments.length === 0) return <p className="muted">{t.differenceNoPayments}</p>;
        return (
          <ul className="household-rows household-lines">
            {payments.map((p) => (
              <li key={p.allocation_id}>
                <span>
                  {p.payee || p.purpose || categoryLabel(p.category)}
                  {p.one_off ? (
                    <>
                      {" "}
                      <span className="badge badge-muted">{t.oneOffBadge}</span>
                    </>
                  ) : null}
                  <br />
                  <span className="muted">
                    {f.date(p.booked_on)} · {p.account_label}
                  </span>
                </span>
                <span className="money">{f.money(p.amount)}</span>
              </li>
            ))}
            <li className="household-lines-sum">
              <strong>{t.sum}</strong>
              <strong className="money">{f.money(lines.total)}</strong>
            </li>
            {lines.regular !== lines.total ? (
              <li>
                <span className="muted">{t.withoutOneOffs}</span>
                <span className="money muted">{f.money(lines.regular)}</span>
              </li>
            ) : null}
          </ul>
        );
      }}
    </Loading>
  );
}

// --- Frei zum Anlegen (frames 2, 4, 5, 16–18) ---

/** What is free to invest: for the running month the estimate with what the budget still allows,
 * for a closed month the final figure against the plan, what is invested and what is still free;
 * a month with a one-off says so, with the usual month beside it. */
export function MonthFreeCard({
  state,
  link,
  investLink,
  className,
}: {
  state: MonthState;
  link: DetailLinkProps;
  /** „Anlegen ›“ under a closed month with money still free: where the rest goes. */
  investLink: DetailLinkProps;
  className?: string;
}) {
  const m = useT(monthText);
  const { kf, short } = useMonthWords(state);
  const v = state.view;
  if (!v || v.free == null) return null;
  const h = v.household;
  const oneOff = nonZero(h.one_off_spending);
  const b = state.budget;
  const chips: ReactNode[] = [];
  const tiles: FigureTile[] = [];
  let title: string;
  let number: string;
  if (state.running) {
    if (b?.estimate != null) {
      title = m.freeTitleRunning;
      number = `≈ ${kf.euro(b.estimate)}`;
      chips.push(
        <Chip key="estimate" neutral>
          {m.estimate}
        </Chip>,
      );
    } else {
      title = m.freeTitleSoFar;
      number = kf.euro(v.free);
    }
    const plan = b?.plan ?? v.plan;
    chips.push(
      <Chip key="plan">{plan != null ? m.planRunning(kf.euro(plan), short) : m.running(short)}</Chip>,
    );
  } else {
    title = m.freeTitle(short);
    number = kf.euro(v.free);
    if (oneOff) {
      chips.push(
        <Chip key="oneoff" tone="down">
          {m.oneOffsChip(kf.euro(h.one_off_spending))}
        </Chip>,
      );
      tiles.push({ key: "usual", value: kf.euro(h.free_cash), label: m.withoutOneOff });
      tiles.push({ key: "oneoff", value: kf.euro(h.one_off_spending), label: m.oneOffTile });
      if (v.plan != null) tiles.push({ key: "plan", value: kf.euro(v.plan), label: m.planTile });
    } else {
      if (v.plan != null && v.plan_difference != null) {
        const d = v.plan_difference;
        chips.push(
          <Chip key="difference" tone={negative(d) ? "warn" : "up"}>
            {!nonZero(d) ? m.onPlan : negative(d) ? m.underPlan(kf.signedEuro(d)) : m.overPlan(kf.signedEuro(d))}
          </Chip>,
          <Chip key="plan" neutral>
            {m.planChip(kf.euro(v.plan))}
          </Chip>,
        );
      }
      if (v.invested != null) tiles.push({ key: "invested", value: kf.euro(v.invested), label: m.invested });
      if (v.still_free != null) tiles.push({ key: "free", value: kf.euro(v.still_free), label: m.stillFree });
    }
  }
  // The usual month (without one-offs) of the last months, the chosen one last.
  const shown = state.months.filter((h) => h.month <= state.month).slice(-CHART_MONTHS);
  const points = shown.map((h, x) => ({ x, value: h.household.free_cash }));
  const labels = shown.map((h, x) => ({ x, text: kf.shortMonth(h.month) }));
  return (
    <div className={`k-stack ${className ?? ""}`}>
      <Card link={link}>
        <CardHead more>{title}</CardHead>
        <span className={`k-big2${negative(state.running && b?.estimate != null ? b.estimate : v.free) ? " household-month-over" : ""}`}>
          {number}
        </span>
        {chips.length > 0 ? <span className="k-chips k-main-chips">{chips}</span> : null}
        {points.length > 1 ? <MiniChart points={points} labels={labels} label={m.chartLabel} /> : null}
        {tiles.length > 0 ? <FigureTiles tiles={tiles} /> : null}
      </Card>
      {!state.running && !oneOff && v.still_free != null && toCents(v.still_free) > 0n ? (
        <NoteLine link={investLink} linkLabel={m.investLink}>
          {m.stillFreeNote(kf.euro(v.still_free))}
        </NoteLine>
      ) : null}
    </div>
  );
}

/** The free money's panel: what was left (income less spending, one-offs and the loan's
 * repayment), then for the running month what the budget still allows, for a closed month what
 * is invested; against the plan; for a closed month the savings rate. */
export function FreePanel({ state, savedLink }: { state: MonthState; savedLink: DetailLinkProps }) {
  const m = useT(monthText);
  const f = useFormat();
  const { kf, longShort } = useMonthWords(state);
  const v = state.view;
  if (!v || v.free == null) return null;
  const h = v.household;
  const b = state.budget;
  const oneOff = nonZero(h.one_off_spending);
  const left: CalcLine[] = [
    { op: "", label: state.running ? m.incomeSoFar : m.income, value: kf.euro(h.income) },
    { op: "−", label: m.regular, value: kf.euro(h.regular_spending) },
  ];
  if (oneOff) left.push({ op: "−", label: m.oneOffs, value: kf.euro(h.one_off_spending) });
  left.push(
    {
      op: "−",
      label: (
        <>
          {m.principal}
          <Fn n={1} />
        </>
      ),
      value: kf.euro(h.principal),
    },
    { op: "=", label: state.running ? m.freeSoFar : m.free, value: kf.euro(v.free) },
  );
  const notes = [{ n: 1, text: m.principalNote }];
  let step = 1;
  const next = (title: string) => `${step++} · ${title}`;
  const estimate = state.running ? b?.estimate : null;
  return (
    <>
      <PanelHead eyebrow={m.eyebrow(longShort)} number={estimate != null ? `≈ ${kf.euro(estimate)}` : kf.euro(v.free)} tone="muted" />
      <PanelBody>
        <PanelStep title={next(state.running ? m.stepLeftSoFar : m.stepLeft)}>
          <Calc label={state.running ? m.stepLeftSoFar : m.stepLeft} lines={left} />
        </PanelStep>
        {state.running ? (
          b?.estimate != null ? (
            <PanelStep title={next(m.stepEstimate)}>
              <Calc
                label={m.stepEstimate}
                lines={[
                  { op: "carry", label: m.freeSoFar, value: kf.euro(v.free) },
                  ...(negative(b.left) || !nonZero(b.left)
                    ? []
                    : [{ op: "−" as const, label: m.budgetLeftLine, value: kf.euro(b.left) }]),
                  { op: "=", label: m.estimateLine, value: `≈ ${kf.euro(b.estimate)}` },
                ]}
              />
              <PanelNote>{m.budgetNote}</PanelNote>
            </PanelStep>
          ) : (
            <PanelNote>{m.noBudgetNote}</PanelNote>
          )
        ) : null}
        {/* What the running month already saved stays one tap away (it was „Davon angelegt“). */}
        {state.running ? <LinkCard link={savedLink} label={m.savedLink} sub={m.savedLinkSub} /> : null}
        {state.running ? null : v.invested != null && v.still_free != null ? (
          <PanelStep title={next(m.stepInvested)}>
            <Calc
              label={m.stepInvested}
              lines={[
                { op: "carry", label: m.free, value: kf.euro(v.free) },
                { op: "−", label: m.invested, value: kf.euro(v.invested) },
                { op: "=", label: m.stillFree, value: kf.euro(v.still_free) },
              ]}
            />
            <LinkCard link={savedLink} label={m.savedLink} sub={m.savedLinkSub} />
          </PanelStep>
        ) : null}
        {state.running && b?.plan != null && b.plan_difference != null ? (
          <PanelStep title={next(m.stepPlan)}>
            <RowList label={m.stepPlan}>
              <FigureRow label={m.planLine} figure={kf.euro(b.plan)} />
              <FigureRow label={negative(b.plan_difference) ? m.underPlanLine : m.overPlanLine} figure={kf.signedEuro(b.plan_difference)} />
            </RowList>
            <PanelNote>{m.planNote}</PanelNote>
          </PanelStep>
        ) : null}
        {!state.running && v.plan != null && v.plan_difference != null ? (
          <PanelStep title={next(m.stepPlan)}>
            <Calc
              label={m.stepPlan}
              lines={[
                { op: "", label: m.freeUsual, value: kf.euro(h.free_cash) },
                { op: "−", label: m.planLine, value: kf.euro(v.plan) },
                {
                  op: "=",
                  label: negative(v.plan_difference) ? m.underPlanLine : m.overPlanLine,
                  value: kf.signedEuro(v.plan_difference),
                },
              ]}
            />
            {oneOff ? <PanelNote>{m.planNote}</PanelNote> : null}
          </PanelStep>
        ) : null}
        {!state.running && h.savings_rate != null ? (
          <PanelStep title={next(m.stepRate)}>
            <Calc
              label={m.stepRate}
              lines={[
                { op: "carry", label: m.free, value: kf.euro(v.free) },
                {
                  op: "+",
                  label: (
                    <>
                      {m.principal}
                      <Fn n={1} />
                    </>
                  ),
                  value: kf.euro(h.principal),
                },
                { op: "=", label: m.savedLine, value: kf.euro(h.saved) },
                { op: "÷", label: m.income, value: kf.euro(h.income) },
                { op: "=", label: m.rateLine(longShort), value: f.percent(h.savings_rate) },
              ]}
            />
          </PanelStep>
        ) : null}
        {state.running ? <PanelNote>{m.finalNote}</PanelNote> : null}
        <Footnotes notes={notes} />
      </PanelBody>
    </>
  );
}

// --- Was diesen Monat anders ist (frames 3, 20) ---

/** The month's categories that differ from their mean, the largest three first. */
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
  const [all, setAll] = useState(false);
  // Below three closed months there is no mean to compare with.
  if (!differences.enough) return null;
  const categories = differences.categories ?? [];
  const shown = all ? categories : categories.slice(0, DIFFERENCES_SHOWN);
  return (
    <Card label={m.differencesTitle} className={className}>
      <CardHead>
        {m.differencesTitle} <span className="household-month-against">{m.againstMean}</span>
      </CardHead>
      {categories.length === 0 ? (
        <p className="k-one">{differences.final ? t.differencesNone : t.differencesNoneSoFar}</p>
      ) : (
        <RowList label={m.differencesTitle}>
          {shown.map((d) => (
            <LinkRow
              key={d.category}
              link={link(d.category)}
              lead={<GroupIcon group={d.group} />}
              label={categoryLabel(d.category)}
              figure={kf.signedEuro(d.difference)}
            />
          ))}
        </RowList>
      )}
      {categories.length > DIFFERENCES_SHOWN ? (
        <button type="button" className="k-link k-expand" aria-expanded={all} onClick={() => setAll((on) => !on)}>
          <span>{all ? t.showLess : t.showAllGroups(categories.length)}</span>
        </button>
      ) : null}
    </Card>
  );
}

/** A named category: the month against its mean, and the payments behind the month. */
export function DifferenceMonthPanel({ differences, difference }: { differences: CategoryDifferences; difference: CategoryDifference }) {
  const m = useT(monthText);
  const kf = useKitFormat();
  const short = kf.shortMonth(differences.month);
  const baseline = differences.baseline;
  const first = baseline[0];
  const last = baseline[baseline.length - 1];
  const span = first && last ? (first === last ? kf.shortMonth(first) : `${kf.shortMonth(first)}–${kf.shortMonth(last)}`) : "";
  return (
    <>
      <PanelHead eyebrow={m.differenceEyebrow} number={kf.signedEuro(difference.difference)} tone="muted" />
      <p className="k-one">{m.insteadOf(kf.euro(difference.amount), kf.euro(difference.mean))}</p>
      <PanelBody>
        <PanelStep title={`1 · ${m.stepDifference}`}>
          <Calc
            label={m.stepDifference}
            lines={[
              { op: "", label: m.categoryIn(categoryLabel(difference.category), short), value: kf.euro(difference.amount) },
              { op: "−", label: m.meanOver(span), value: kf.euro(difference.mean) },
              {
                op: "=",
                label: negative(difference.difference) ? m.lessThanUsual : m.moreThanUsual,
                value: kf.signedEuro(difference.difference),
              },
            ]}
          />
        </PanelStep>
        <PanelStep title={`2 · ${m.paymentsIn(short)}`}>
          <CategoryPayments month={differences.month} category={difference.category} />
        </PanelStep>
      </PanelBody>
    </>
  );
}

// --- Einmaliges (frames 3, 19) ---

/** The year's one-offs: how much, how many months of the usual saving, the largest items. */
export function OneOffCard({ figures, month, link, className }: { figures: MonthFigures; month: string; link: DetailLinkProps; className?: string }) {
  const m = useT(monthText);
  const kf = useKitFormat();
  if (!nonZero(figures.one_off_year)) return null;
  const items = (figures.one_offs ?? []).slice(0, 3);
  return (
    <Card variant="tint" tone="down" link={link} className={className}>
      <CardHead more>{m.oneOffTitle(month.slice(0, 4))}</CardHead>
      <span className="k-big2">{kf.euro(figures.one_off_year)}</span>
      <span className="k-one">{figures.one_off_months != null ? m.oneOffSub(halfMonths(figures.one_off_months)) : m.notInBudget}</span>
      <FigureTiles
        tiles={items.map((o) => ({
          key: `${o.month}-${o.category}`,
          value: kf.euro(o.amount),
          label: m.itemLabel(categoryLabel(o.category), kf.shortMonth(o.month)),
        }))}
      />
    </Card>
  );
}

/** The one-offs' panel: each item and their sum, the months of saving they are, and where to
 * switch what counts as a one-off. */
export function OneOffPanel({
  figures,
  month,
  switchesLink,
  goalLink,
}: {
  figures: MonthFigures;
  month: string;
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
  return (
    <>
      <PanelHead eyebrow={m.notInBudget} number={kf.euro(figures.one_off_year)} tone="muted" />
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
        <PanelNote>{m.oneOffNote}</PanelNote>
        <LinkCard link={switchesLink} label={m.switchesLink} sub={m.switchesLinkSub} />
        <LinkCard link={{ href: goalLink }} label={m.goalLink} sub={m.goalLinkSub} />
      </PanelBody>
    </>
  );
}

// --- Geändert seit dem Abschluss (frame 7) ---

/** The amber chip of a closed month whose figures changed since its closing. */
export function ChangedChip({ link }: { link: DetailLinkProps }) {
  const m = useT(monthText);
  return (
    <p className="household-month-changed">
      <a {...link}>
        <Chip tone="warn" wide>
          {m.changed} ›
        </Chip>
      </a>
    </p>
  );
}
