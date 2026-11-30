"use client";

// Haushalt (phase 6 §13; phase 10 mockup 19): where the household's money went in one month,
// from the confirmed allocations of the private accounts only. Einnahmen, Ausgaben and
// Sparquote with their average, the lines still without a category (a link to Zu prüfen), the
// surplus per month over twelve months, the spending by taxonomy group, the income rows, and
// „Gespart, nicht ausgegeben“: transfers to own savings, depot or exchange accounts are saved,
// not spent (D162), listed from GET /transfers.
//
// Phase 9 (§14, D231, D232, D242): the month is ?monat=YYYY-MM, so Übersicht and Planung link to
// it; the „Ø“ figures are the means over the window's closed months (GET /health), headed with
// their real count, and stand back for a to-do below three; the flat's result R is an income row,
// so the month's rate is visibly the household's; a month whose stored closing differs from the
// month on read carries the chip „seit dem Abschluss geändert“, which opens both values in the
// detail panel (`#d-abschluss-<month>`).
//
// Phase 9 D263 (§7.7): for each code the default scenario in force on the month's last day names,
// „Geplant“ and „Unterschied“ beside the month's spending, from GET /household-plan/comparison;
// „bisher“ while the month is not closed, with the lines that still wait in Zu prüfen. No colour,
// no mark: the words are the server's.
//
// Phase 10 (D267, mockup 19): a group's name opens the detail panel (`#d-gruppe-<group>`) with its
// month, share and mean and its subcategories, each with its plan; the table still opens a group
// in place on the computer.
//
// Phase 10 §7.6 (Haushalt (1), (2)): „Gespart, nicht ausgegeben“ is no longer a card; the surplus
// card's line „Davon angelegt: <saved> ›“ opens it in the panel (`#d-angelegt-<month>`). On the
// phone the groups are rows (name and amount, a thin bar under it), the six largest first and
// „Alle <N> anzeigen“, with no table; the mean and the plan are in a tapped group's panel.
//
// Phase 10 §7.12 (a) (D309, mockup 19g): Monat opens with four tiles: Einnahmen and Ausgaben with
// their means (Ausgaben with the month's one-offs, „davon einmalig“), the chosen month's own
// Sparquote without a colour („der Schnitt mit Farbe steht unten“), and the Budget's „N von 3“
// with a dot per class (it replaced „Ohne Kategorie“ and the Budget line, §7.6 Haushalt (4)).
// Under the line on the averages, the card „Finanzielle Gesundheit“ (`/household#figures-title`,
// components/healthFigures.tsx): the verdict's word and the window's three figures (Sparquote,
// Reserve, Kreditraten) as small cards, each opening its side panel (`#d-kennzahl-<figure>`), and
// „Ampel-Grenzen festlegen“ (`/household#ampel-grenzen` opens it). They are the window's figures,
// not the chosen month's, read once beside the month's own read. Then „Überschuss je Monat“,
// „Ausgaben nach Kategorie“ and last „Was diesen Monat anders ist“; the income card went.
//
// Phase 10 §7.6 Haushalt (3), build decision (a): „Was diesen Monat anders ist“ (at the foot since
// §7.12 (a)), from
// GET /health's `differences`: the newest closed month (named, whichever month is chosen) against
// the mean of the closed months before it, at most three groups, each opening its payments in
// the panel (`#d-anders-<group>`). The server picks the groups and every figure; nothing is
// coloured and nothing is shown when it names none or has fewer than three months to compare.
//
// The Budget tile reads GET /household-budget: each of Notwendiges, Wünsche and Sparen with a
// target saved, with the dot of Haushalt › Budget (green met, amber missed, never red) and, when
// missed, the server's gap in euros; „noch keine Ziele“ before a target is saved. It is its own
// read, so Monat never waits for it (the Budget's read is the slowest of Haushalt's): the tile says
// „wird gelesen …“ until it answers and „nicht lesbar“ when it failed, and the rest of the month
// is already shown. It is read once, not per chosen month: the Budget is the closed months' mean.
//
// Phase 10 wave 3 (a) (§7.9 (a), D288; mockups 19b, 19c): Planung folded in. Haushalt has four
// tabs, ?tab=budget|ziel|reserve, and Monat (everything above) by default. Budget and Reserve are
// what Planung's sections were, with „Was übrig bleibt“ (Planung › Anlegen) at Budget's
// foot; since §7.10 (a) (D299) the reserve target is changed on Reserve and the buffer on Budget,
// each in place (components/householdPlan.tsx), and a fifth tab, Durchspielen, plays spending,
// income and one-offs through (components/householdPlay.tsx). Ziel (§7.9 (d), D289) is
// the household's goal with its spending scenarios (components/householdGoal.tsx).
import "./household.css";
import "@/components/planningSections.css";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useId, useState, type ReactNode } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import {
  fromCents,
  type HouseholdCashflow,
  loadCashflow,
  monthsUpTo,
  sumMoney,
  toCents,
} from "@/components/cashflow";
import { DetailLayout, DetailPanel, useDetail } from "@/components/DetailPanel";
import { todayIso } from "@/components/format";
import {
  FIGURE_DETAIL,
  HealthFigurePanel,
  HealthTodoList,
  type HouseholdHealthData,
  HouseholdHealthCard,
  useHouseholdHealth,
} from "@/components/healthFigures";
import { HouseholdGoalTab, HouseholdPlanTab, PlanProvider, usePlan, useStaleAssumptionsRedirect } from "@/components/householdPlan";
import {
  ChangedChip,
  DifferenceMonthPanel,
  FREE_DETAIL,
  FreePanel,
  GroupMonthPanel,
  INCOME_DETAIL,
  IncomePanel,
  MonthBudgetCard,
  MonthDifferencesCard,
  MonthFreeCard,
  MonthIncomeCard,
  MonthSpendingCard,
  type MonthState,
  ONE_OFF_DETAIL,
  OneOffCard,
  OneOffPanel,
} from "@/components/householdMonthCards";
import { HouseholdPlayTab } from "@/components/householdPlay";
import { Column, Columns } from "@/components/kit";
import { ONE_OFF_SHEET } from "@/components/planningBudget";
import { ALLOCATION_CATEGORY, HOUSEHOLD_GROUP, HOUSEHOLD_SPENDING_GROUPS } from "@/components/labels";
import { Loading } from "@/components/ui";
import { type Loaded, useLoad } from "@/components/useLoad";
import { useFormat, useT, type Formatter } from "@/i18n";
import { common } from "@/i18n/common";
import { household } from "@/i18n/household";
import { monthText } from "@/i18n/householdMonth";
import {
  HOUSEHOLD_GOAL,
  HOUSEHOLD_TABS,
  type HouseholdTab,
  MONTH_BUDGET,
  oldBudgetTabTarget,
} from "@/lib/planningRoutes";

type HouseholdGroup = components["schemas"]["HouseholdGroup"];
type AllocationCategory = components["schemas"]["AllocationCategory"];
type TransferLinkView = components["schemas"]["TransferLinkView"];
type HealthMonthView = components["schemas"]["HealthMonthView"];
type Health = components["schemas"]["Health"];
type HealthTodo = components["schemas"]["HealthTodo"];
type HouseholdMonthFigures = components["schemas"]["HouseholdMonth"];
type SpendingComparison = components["schemas"]["SpendingComparison"];
type SpendingComparisonRow = components["schemas"]["SpendingComparisonRow"];
type CategoryDifferences = components["schemas"]["CategoryDifferences"];
type BudgetView = components["schemas"]["BudgetView"];
const MONTHS_SHOWN = 12;
const MONTHS_OFFERED = 24;

interface Year {
  /** The chosen month as the private accounts count it: its income by category (the income's
   * panel) and what it saved (the saved panel). */
  month: HouseholdCashflow;
  transfers: TransferLinkView[];
  /** The twelve months ending at the chosen one as the household counts them (phase 9 D232,
   * D235), oldest first: the chosen month's figures, the chart of „Frei zum Anlegen“ and what
   * holds the month after the window open. */
  health: HealthMonthView[];
  /** GET /health: the window of closed months (D231) and its to-dos. */
  overall: Health;
  /** The chosen month beside the saved plan (D263 (d)); no rows when no scenario names a code. */
  comparison: SpendingComparison;
}

async function loadYear(month: string): Promise<Year> {
  const shown = monthsUpTo(month, MONTHS_SHOWN);
  const [cashflow, transfers, health, overall, comparison] = await Promise.all([
    loadCashflow(month),
    ok(api.GET("/api/transfers", { params: { query: { month } } })),
    ok(api.GET("/api/health/months", { params: { query: { from: shown[0] ?? month, to: month } } })),
    ok(api.GET("/api/health")),
    ok(api.GET("/api/household-plan/comparison", { params: { query: { month } } })),
  ]);
  return { month: cashflow, transfers, health, overall, comparison };
}

const MONTH = /^\d{4}-(0[1-9]|1[0-2])$/;

/** The months the picker offers, oldest first: the last MONTHS_OFFERED up to the running one,
 * from GET /health's `first_month` on when it is known (§7.13 follow-up: no month before the
 * household's first booked private line, which would show nothing); all of them while it is not
 * (still reading, or no such line yet). */
function monthsOffered(current: string, first: string | null | undefined): string[] {
  const months = monthsUpTo(current, MONTHS_OFFERED);
  if (!first || first > current) return months;
  return months.filter((m) => m >= first);
}

/** ?monat=YYYY-MM when it is one of the months offered, else the month running today (phase 10
 * §7.13 (b) 1, D314), marked „bisher“ while it runs. */
function chosenMonth(raw: string | null, current: string, offered: readonly string[]): string {
  if (raw && MONTH.test(raw) && offered.includes(raw)) return raw;
  return current;
}

/** GET /health's first month for the picker; the month's own parts ask GET /health in the same
 * commit, so the client shares the one request (api/client.ts fetchShared). */
function loadFirstMonth(): Promise<string | null> {
  return ok(api.GET("/api/health")).then((health) => health.first_month ?? null);
}

/** Outside Monat the picker is not shown, so nothing is read for it. */
function noFirstMonth(): Promise<string | null> {
  return Promise.resolve(null);
}

function loadDifferences(month: string): Promise<CategoryDifferences> {
  return ok(api.GET("/api/household/differences", { params: { query: { month } } }));
}

/** Each to-do once, by its code, link and text, in the order first given. */
function uniqueTodos(todos: readonly HealthTodo[]): HealthTodo[] {
  const seen = new Set<string>();
  return todos.filter((todo) => {
    const key = `${todo.code}\n${todo.href}\n${todo.text}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

/** The Geldanlage group's fallback („Sonstige Geldanlage“), listed last when the group opens. */
const INVESTMENT_FALLBACK: AllocationCategory = "hh_investment";

function groupLabel(group: string): string {
  return HOUSEHOLD_GROUP[group as HouseholdGroup] ?? group;
}

function categoryLabel(category: string): string {
  return ALLOCATION_CATEGORY[category as AllocationCategory] ?? category;
}

/** A signed amount: „+1.350,00 €“, „-200,00 €“. */
function signed(f: Formatter, value: string): string {
  return `${toCents(value) > 0n ? "+" : ""}${f.money(value)}`;
}

/** „18. November 2026“ / „18 November 2026“: the day a scenario was saved. */
function longDay(f: Formatter, iso: string): string {
  const day = Number(iso.slice(8, 10));
  return f.locale === "de" ? `${day}. ${f.month(iso)}` : `${day} ${f.month(iso)}`;
}

export default function HouseholdPage() {
  return (
    <Suspense fallback={<Fallback />}>
      <Household />
    </Suspense>
  );
}

function Fallback() {
  const c = useT(common);
  return <p className="muted">{c.loading}</p>;
}

function Household() {
  const t = useT(household);
  const f = useFormat();
  const ids = useId();
  const search = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  useStaleAssumptionsRedirect(pathname);
  // Budget is no longer a tab (§7.14, mockup 33a): an old ?tab=budget link opens Monat with the
  // budget card's panel, at the part its hash named.
  const oldBudget = search.get("tab") === "budget";
  useEffect(() => {
    if (oldBudget) router.replace(oldBudgetTabTarget(window.location.hash), { scroll: false });
  }, [oldBudget, router]);
  const current = todayIso().slice(0, 7);
  const tab = householdTab(search.get("tab"));
  const first = useLoad(tab === "monat" ? loadFirstMonth : noFirstMonth);
  const offered = monthsOffered(current, first.data);
  const month = chosenMonth(search.get("monat"), current, offered);
  const setMonth = (next: string) => router.replace(`${pathname}?monat=${next}`, { scroll: false });
  // A month-end captured in „Noch keine Durchschnitte“ reads the reserve and the Kennzahlen below
  // again (phase 10 §7.6 (f)).
  const [healthRefresh, setHealthRefresh] = useState(0);
  const healthChanged = useCallback(() => setHealthRefresh((n) => n + 1), []);
  const tabs: { key: HouseholdTab; label: string }[] = [
    { key: "monat", label: t.tabMonth },
    { key: "ziel", label: t.tabGoal },
    { key: "reserve", label: t.tabReserve },
    { key: "durchspielen", label: t.tabPlay },
  ];
  // Monat keeps the chosen month; the other tabs run over the closed months, so a link back to
  // Monat lands on the month that was shown.
  const tabHref = (key: HouseholdTab) => (key === "monat" ? `${pathname}?monat=${month}` : `${pathname}?tab=${key}`);

  return (
    <section>
      <div className="page-head planning-head">
        <div>
          <h1>{t.title}</h1>
          <p className="household-sub">{t.subtitle}</p>
        </div>
        <span className="spacer" />
        {tab === "monat" ? (
          <label htmlFor={`${ids}-month`} className="inline">
            {t.month}
            <select id={`${ids}-month`} value={month} onChange={(event) => setMonth(event.target.value)}>
              {[...offered]
                .reverse()
                .map((m) => (
                  <option key={m} value={m}>
                    {f.month(m)}
                    {m === current ? t.running : ""}
                  </option>
                ))}
            </select>
          </label>
        ) : null}
      </div>
      <nav className="planning-chips" aria-label={t.tabs}>
        {tabs.map((item) => (
          <Link key={item.key} href={tabHref(item.key)} aria-current={item.key === tab ? "page" : undefined} scroll={false}>
            {item.label}
          </Link>
        ))}
      </nav>
      {/* Every tab shares one plan and one draft (one element in one place), so an unsaved change
          survives a switch between them (§7.9 (a), §7.10 (a)); Ziel reads the goal too. Monat lays
          out its own panels, the budget card's among them (§7.14), so the provider adds no layout
          there. */}
      <PlanProvider
        page={tab === "monat" ? pathname : `${pathname}?tab=${tab}`}
        backLabel={t.title}
        goal={tab === "ziel"}
        layout={tab !== "monat"}
      >
        {tab === "monat" ? (
          <HouseholdYear month={month} healthRefresh={healthRefresh} onHealthChanged={healthChanged} />
        ) : tab === "ziel" ? (
          <HouseholdGoalTab />
        ) : tab === "durchspielen" ? (
          <HouseholdPlayTab />
        ) : (
          <HouseholdPlanTab />
        )}
      </PlanProvider>
    </section>
  );
}

/** ?tab=ziel|reserve|durchspielen, else Monat (D288, D299; ?tab=budget redirects, §7.14). */
function householdTab(raw: string | null): HouseholdTab {
  return raw !== null && (HOUSEHOLD_TABS as readonly string[]).includes(raw) ? (raw as HouseholdTab) : "monat";
}

function HouseholdYear({
  month,
  healthRefresh,
  onHealthChanged,
}: {
  month: string;
  healthRefresh: number;
  onHealthChanged: () => void;
}) {
  const load = useCallback(() => loadYear(month), [month]);
  const year = useLoad(load);
  const health = useHouseholdHealth(healthRefresh);
  // The budget is the plan's read (GET /household-budget in PlanProvider): a slow or failed one
  // never holds the month back.
  const { state: plan, panel: planPanel } = usePlan();
  const budget: Loaded<BudgetView> = {
    data: plan.data?.budget,
    error: plan.error,
    loading: plan.loading,
    reload: plan.reload,
  };
  const { reload } = year;
  const { reload: reloadPlan } = plan;
  const changed = useCallback(() => {
    reload();
    reloadPlan();
    onHealthChanged();
  }, [reload, reloadPlan, onHealthChanged]);
  if (year.data === undefined) {
    // The budget card's panel opens while the month is still read.
    return (
      <DetailLayout panel={planPanel}>
        <Loading state={year}>{() => null}</Loading>
      </DetailLayout>
    );
  }
  return (
    <Loading state={year}>
      {(data) => <HouseholdMonth year={data} health={health} budget={budget} planPanel={planPanel} onChanged={changed} />}
    </Loading>
  );
}

function HouseholdMonth({
  year,
  health: figures,
  budget,
  planPanel,
  onChanged,
}: {
  year: Year;
  health: Loaded<HouseholdHealthData>;
  budget: Loaded<BudgetView>;
  /** The plan's open panel (the budget card's, its targets and lines), laid out here. */
  planPanel: ReactNode;
  onChanged: () => void;
}) {
  const t = useT(household);
  const m = useT(monthText);
  const f = useFormat();
  const groupDetail = useDetail("gruppe");
  const incomeDetail = useDetail(INCOME_DETAIL);
  const freeDetail = useDetail(FREE_DETAIL);
  const oneOffDetail = useDetail(ONE_OFF_DETAIL);
  const budgetDetail = useDetail(MONTH_BUDGET);
  const goalsDetail = useDetail("goals");
  const closingDetail = useDetail("abschluss");
  const savedDetail = useDetail("angelegt");
  const differenceDetail = useDetail("anders");
  const figureDetail = useDetail(FIGURE_DETAIL);
  const { month, transfers, health, overall, comparison } = year;
  const chosen = month?.month ?? "";
  // „Was diesen Monat anders ist“ for the chosen month, its own read (§7.13 (b) 2): a slow or
  // failed one never holds the month back.
  const loadChosen = useCallback(() => loadDifferences(chosen), [chosen]);
  const differences = useLoad(loadChosen);
  if (!month) return null;
  // The month running today reads „bisher“ (§7.13 (b) 1).
  const running = month.month === todayIso().slice(0, 7);
  const view = health.find((h) => h.month === month.month);
  const householdNow = view?.household;
  const closed = overall.window.months ?? [];
  const enough = overall.window.enough;
  const last = closed[closed.length - 1];
  // What holds the month after the window open (its own closing to-dos), when it is loaded.
  const after = health.find((h) => (last === undefined || h.month > last) && !h.closed.closed);
  const tooFew = (overall.todos ?? []).filter((todo) => todo.code === "too_few_months");
  // What holds the next month open: the months shown and GET /health's own (the same month's,
  // unless the chosen month is before it or no month is closed yet), each once; the Kennzahlen
  // below no longer repeat them (phase 10 §7.6 (f)).
  const holding = uniqueTodos([
    ...(after?.closed.todos ?? []),
    ...(overall.todos ?? []).filter((todo) => todo.code !== "too_few_months" && todo.code !== "bands_unconfirmed"),
  ]);

  const shownDifference = (differences.data?.categories ?? []).find((d) => d.category === differenceDetail.id);
  // The differences' read for this month (a month change reads again; the old answer never shows).
  const chosenDifferences = differences.data?.month === month.month ? differences.data : undefined;
  const monthFigures = chosenDifferences?.figures ?? undefined;
  const shownGroup = (monthFigures?.groups ?? []).find((g) => g.group === groupDetail.id);
  const budgetRunning = budget.data?.running;
  const state: MonthState = {
    month: month.month,
    running,
    today: todayIso(),
    view,
    months: health,
    differences: chosenDifferences,
    budget: running && budgetRunning && budgetRunning.month === month.month ? budgetRunning : null,
  };
  const planned = comparison.rows ?? [];
  const anyPlan = shownGroup ? planned.some((row) => row.group === shownGroup.group) : false;

  let panel = null;
  if (figureDetail.id && figures.data) {
    panel = (
      <HealthFigurePanel
        key={figureDetail.id}
        data={figures.data}
        figure={figureDetail.id}
        monthRate={{ month: month.month, rate: householdNow?.savings_rate ?? null }}
        backLabel={t.title}
        onClose={figureDetail.close}
        onChanged={figures.reload}
      />
    );
  } else if (differences.data && shownDifference) {
    panel = (
      <DetailPanel title={categoryLabel(shownDifference.category)} backLabel={t.title} onClose={differenceDetail.close}>
        <DifferenceMonthPanel key={`${chosen}-${shownDifference.category}`} differences={differences.data} difference={shownDifference} />
      </DetailPanel>
    );
  } else if (incomeDetail.id === month.month && view) {
    panel = (
      <DetailPanel title={m.incomeTitle(f.month(month.month), running)} backLabel={t.title} onClose={incomeDetail.close}>
        <IncomePanel state={state} sources={month.income_by_category ?? {}} />
      </DetailPanel>
    );
  } else if (freeDetail.id === month.month && view?.free != null) {
    panel = (
      <DetailPanel
        title={running ? m.freeTitleRunning : m.freeTitle(f.month(month.month))}
        backLabel={t.title}
        onClose={freeDetail.close}
      >
        <FreePanel state={state} savedLink={savedDetail.linkProps(month.month)} />
      </DetailPanel>
    );
  } else if (oneOffDetail.id === month.month && monthFigures) {
    panel = (
      <DetailPanel title={m.oneOffTitle(month.month.slice(0, 4))} backLabel={t.title} onClose={oneOffDetail.close}>
        <OneOffPanel
          figures={monthFigures}
          month={month.month}
          switchesLink={goalsDetail.linkProps(ONE_OFF_SHEET)}
          goalLink={HOUSEHOLD_GOAL}
        />
      </DetailPanel>
    );
  } else if (view?.stored && closingDetail.id === month.month) {
    panel = (
      <DetailPanel title={t.changedTitle} backLabel={t.title} onClose={closingDetail.close}>
        <ChangedSinceClosing month={month.month} now={view.household} stored={view.stored} />
      </DetailPanel>
    );
  } else if (savedDetail.id === month.month) {
    panel = (
      <DetailPanel title={t.savedTitle} backLabel={t.title} onClose={savedDetail.close}>
        <SavedPanel month={month} transfers={transfers} />
      </DetailPanel>
    );
  } else if (groupDetail.id && shownGroup) {
    panel = (
      <DetailPanel title={groupLabel(groupDetail.id)} backLabel={t.title} onClose={groupDetail.close}>
        <GroupMonthPanel
          key={`${chosen}-${groupDetail.id}`}
          state={state}
          group={shownGroup}
          planFor={(group, code) => plannedFor(planned, group, code)}
          plannedSince={anyPlan && comparison.scenario_created_at ? longDay(f, comparison.scenario_created_at) : null}
          budgetLink={budgetDetail.linkProps("offen")}
        />
      </DetailPanel>
    );
  }

  return (
    <DetailLayout panel={panel ?? planPanel}>
      <div className="stack planning">
        {view?.stored ? <ChangedChip link={closingDetail.linkProps(month.month)} /> : null}
        <div className="household-month-cols">
          <Columns>
            <Column>
              <MonthIncomeCard className="household-month-income" state={state} link={incomeDetail.linkProps(month.month)} />
              <MonthBudgetCard
                className="household-month-budget"
                state={state}
                link={budgetDetail.linkProps("offen")}
                loading={budget.loading && budget.data === undefined}
              />
              <MonthFreeCard
                className="household-month-free"
                state={state}
                link={freeDetail.linkProps(month.month)}
                investLink={budgetDetail.linkProps("rest")}
              />
            </Column>
            <Column>
              <MonthSpendingCard className="household-month-spending" state={state} groupLink={groupDetail.linkProps} />
              {chosenDifferences ? (
                <MonthDifferencesCard
                  className="household-month-differences"
                  differences={chosenDifferences}
                  link={differenceDetail.linkProps}
                />
              ) : null}
              {monthFigures ? (
                <OneOffCard
                  className="household-month-oneoff"
                  figures={monthFigures}
                  month={month.month}
                  link={oneOffDetail.linkProps(month.month)}
                />
              ) : null}
            </Column>
          </Columns>
        </div>
        {enough ? null : (
          <section className="card stack" aria-labelledby="window-title">
            <h2 id="window-title">{t.noMeansTitle}</h2>
            <p className="muted">{t.noMeansText(closed.length)}</p>
            <HealthTodoList todos={[...tooFew, ...holding]} onChanged={onChanged} />
          </section>
        )}
        <Loading state={figures}>{(data) => <HouseholdHealthCard data={data} onChanged={figures.reload} />}</Loading>
      </div>
    </DetailLayout>
  );
}

function plannedFor(planned: SpendingComparisonRow[], group: string, code: string | null): SpendingComparisonRow | undefined {
  return planned.find((row) => row.group === group && (code === null ? onGroupRow(row) : row.code === code && !onGroupRow(row)));
}

/** A planned code shown on its group's row: the group's fallback, which stands for the whole
 * group (§7.6 (1)), or the only code of a group without subcategories. */
function onGroupRow(row: SpendingComparisonRow): boolean {
  const fallback = fallbackOf(row.group);
  return fallback === null || fallback === row.code;
}

/** The group's fallback code (the last of its codes in HOUSEHOLD_SPENDING_GROUPS), or null for
 * a group without subcategories. */
function fallbackOf(group: string): string | null {
  const categories = HOUSEHOLD_SPENDING_GROUPS.find((entry) => entry.group === group)?.categories;
  return categories ? (categories[categories.length - 1] ?? null) : null;
}

/** „seit dem Abschluss geändert“ (D242): the month's stored closing beside the month on read. */
function ChangedSinceClosing({ month, now, stored }: { month: string; now: HouseholdMonthFigures; stored: HouseholdMonthFigures }) {
  const t = useT(household);
  const f = useFormat();
  const rows: [keyof HouseholdMonthFigures, string][] = [
    ["income", t.incomeWithFlat],
    ["spending", t.spending],
    ["saved", t.saved],
  ];
  return (
    <div className="stack">
      <p className="muted">{f.month(month)}</p>
      <p>{t.changedText(f.month(month))}</p>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">{t.figure}</th>
              <th scope="col" className="num">
                {t.atClosing}
              </th>
              <th scope="col" className="num">
                {t.today}
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map(([key, label]) => (
              <tr key={key}>
                <th scope="row">{label}</th>
                <td className="num">{f.money(stored[key] as string)}</td>
                <td className="num">{f.money(now[key] as string)}</td>
              </tr>
            ))}
            <tr>
              <th scope="row">{t.savingsRate}</th>
              <td className="num">{stored.savings_rate != null ? f.percent(stored.savings_rate) : "–"}</td>
              <td className="num">{now.savings_rate != null ? f.percent(now.savings_rate) : "–"}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** „Gespart, nicht ausgegeben“ (D162): what went to own savings, depot or exchange accounts,
 * from the transfer links, plus payments booked „Geldanlage“ to an investment the app holds no
 * account of (D159 amended 13 Nov 2026, in `saved` from the API), and what of the surplus
 * stayed on the current accounts. Since D159 amended (6) (migration 0036) the Geldanlage part
 * is its own row that opens to its subcategories (Immobilien, Wertpapiere & ETF, Krypto,
 * Sparen & Tagesgeld, „Sonstige Geldanlage“ last), as a spending group opens in the table;
 * only codes with an amount this month are listed. Since phase 10 §7.6 (Haushalt (1)) no longer a
 * card on the page: the surplus card's line „Davon angelegt“ opens it in the detail panel, whose
 * title is the card's former heading. */
function SavedPanel({ month, transfers }: { month: HouseholdCashflow; transfers: TransferLinkView[] }) {
  const t = useT(household);
  const f = useFormat();
  const [open, setOpen] = useState(false);
  const stayed = fromCents(toCents(month.surplus) - toCents(month.saved));
  const invested = Object.entries(month.invested_by_category ?? {}).filter(([, amount]) => toCents(amount) !== 0n);
  invested.sort(([a, x], [b, y]) => {
    if (a === INVESTMENT_FALLBACK || b === INVESTMENT_FALLBACK) return a === INVESTMENT_FALLBACK ? 1 : -1;
    const diff = toCents(y) - toCents(x);
    return diff > 0n ? 1 : diff < 0n ? -1 : categoryLabel(a).localeCompare(categoryLabel(b));
  });
  const investedTotal = sumMoney(invested.map(([, amount]) => amount));
  // As groupCodes: the row opens when its codes say more than the row does.
  const opens = invested.length > 1 || (invested.length === 1 && invested[0]?.[0] !== INVESTMENT_FALLBACK);
  const rowId = "saved-investment";
  return (
    <div className="stack">
      <p className="muted">{f.month(month.month)}</p>
      <p>
        {t.savedText}
        {toCents(month.saved) > 0n ? t.savedAmount(f.money(month.saved)) : ""}
      </p>
      {invested.length > 0 || transfers.length > 0 ? (
        <ul className="household-rows">
          {invested.length > 0 ? (
            <li>
              {opens ? (
                <button
                  type="button"
                  className="household-toggle"
                  aria-expanded={open}
                  aria-controls={invested.map(([code]) => `${rowId}-${code}`).join(" ")}
                  onClick={() => setOpen((current) => !current)}
                >
                  <span aria-hidden="true">{open ? "▾" : "▸"}</span> {HOUSEHOLD_GROUP.investment}
                </button>
              ) : (
                <span>{HOUSEHOLD_GROUP.investment}</span>
              )}
              <span>{f.money(investedTotal)}</span>
            </li>
          ) : null}
          {opens && open
            ? invested.map(([code, amount]) => (
                <li key={code} id={`${rowId}-${code}`} className="household-subitem">
                  <span>{categoryLabel(code)}</span>
                  <span>{f.money(amount)}</span>
                </li>
              ))
            : null}
          {transfers.map((link) => (
            <li key={link.id}>
              <span>
                {link.out_leg.account_label} → {link.in_leg.account_label}
              </span>
              <span>{link.in_leg.amount != null ? f.money(link.in_leg.amount) : null}</span>
            </li>
          ))}
        </ul>
      ) : null}
      {toCents(month.saved) > 0n ? (
        <p>
          {toCents(stayed) >= 0n
            ? t.stayed(signed(f, month.surplus), f.money(stayed))
            : t.overInvested(f.money(stayed.replace(/^-/, "")))}
        </p>
      ) : null}
    </div>
  );
}
