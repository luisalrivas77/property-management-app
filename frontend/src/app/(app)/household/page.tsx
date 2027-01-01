"use client";

// Haushalt (phase 6 §13; phase 10 §7.14, mockup 33a): where the household's money went in one
// month. Four tabs: Monat (the default), ?tab=ziel|reserve|durchspielen; an old ?tab=budget link
// opens Monat with the budget card's panel (lib/planningRoutes oldBudgetTabTarget).
//
// Monat is six cards from components/householdMonthCards.tsx, every euro figure from the server
// (D269): „Einkommen“ and „Ausgaben“ with their means from GET /household/differences' `figures`,
// the month's budget from GET /household-budget's `running` (the month running only; a slow or
// failed read says so on its card and never holds the others back), „Frei zum Anlegen“ and the
// chart of the last twelve months from GET /health/months, „Was diesen Monat anders ist“ from
// GET /household/differences' `categories` for the chosen month, and the year's one-offs. Each
// card opens its explanation in the side panel; on the phone the two columns become one in the
// mockup's order (household.css). Below fewer than three closed months the page says what holds
// the next month open (GET /health's to-dos), and the financial-health card stays at its foot.
// Ziel, Reserve and Durchspielen are components/householdGoal.tsx, householdPlan.tsx and
// householdPlay.tsx.
import "./household.css";
import "@/components/planningSections.css";

import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  Suspense,
  useCallback,
  useEffect,
  useId,
  useState,
  type ReactNode,
} from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import {
  type HouseholdCashflow,
  loadCashflow,
  monthsUpTo,
  toCents,
} from "@/components/cashflow";
import { DetailLayout, DetailPanel, useDetail } from "@/components/DetailPanel";
import { todayIso } from "@/components/format";
import { FIGURE_DETAIL, HealthTodoList } from "@/components/healthFigures";
import {
  HouseholdGoalTab,
  PlanProvider,
  usePlan,
  useStaleAssumptionsRedirect,
} from "@/components/householdPlan";
import {
  ChangedChip,
  DifferenceMonthPanel,
  FREE_DETAIL,
  FREE_INVEST_SUFFIX,
  FREE_SPLIT_SUFFIX,
  FreePanel,
  GroupMonthPanel,
  INCOME_DETAIL,
  IncomePanel,
  MonthBudgetCard,
  ChangedPanel,
  MonthDifferencesCard,
  shownDifferences,
  MonthFreeCard,
  MonthIncomeCard,
  monthKinds,
  type MonthState,
  ONE_OFF_DETAIL,
  ONE_OFF_YEAR_SUFFIX,
  OneOffCard,
  OneOffPanel,
  OneOffYearPanel,
} from "@/components/householdMonthCards";
import { useHouseholdEvents } from "@/components/householdEvents";
import { EventPlanMonth } from "@/components/householdEventsViews";
import { HouseholdReserveTab } from "@/components/householdReserve";
import { MonthOneOffCard } from "@/components/monthOneOffs";
import {
  BudgetCheckCard,
  BudgetProposalBox,
  budgetLabelOf,
  FIXED_DETAIL,
  FixedBudgetPanel,
  fixedPanelId,
  fixedPanelTitle,
  loadFixedBudget,
  offersProposal,
  savedApplies,
} from "@/components/fixedBudget";
import { HouseholdPlayTab } from "@/components/householdPlay";
import { PlayDraftProvider } from "@/components/householdPlayDraft";
import { HouseholdPurchaseTab } from "@/components/householdPurchase";
import { ForecastFreePanel, ForecastIncomePanel, monthForecast } from "@/components/monthForecast";
import {
  budgetPanelKind,
  MonthBudgetPanels,
} from "@/components/monthBudgetPanels";
import {
  CategoryRow,
  Column,
  Columns,
  PanelBody,
  PanelHead,
  PanelNote,
  PanelStep,
  RowList,
  useKitFormat,
} from "@/components/kit";
import {
  ALLOCATION_CATEGORY,
  HOUSEHOLD_GROUP,
  HOUSEHOLD_SPENDING_GROUPS,
} from "@/components/labels";
import { Loading } from "@/components/ui";
import { type Loaded, useLoad } from "@/components/useLoad";
import { useFormat, useT, type Formatter } from "@/i18n";
import { common } from "@/i18n/common";
import { eventsText } from "@/i18n/events";
import { household } from "@/i18n/household";
import { fixedBudget } from "@/i18n/fixedBudget";
import { monthText } from "@/i18n/householdMonth";
import {
  HOUSEHOLD_BUFFER,
  HOUSEHOLD_GOAL,
  HOUSEHOLD_RESERVE,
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
    ok(
      api.GET("/api/health/months", {
        params: { query: { from: shown[0] ?? month, to: month } },
      }),
    ),
    ok(api.GET("/api/health")),
    ok(
      api.GET("/api/household-plan/comparison", {
        params: { query: { month } },
      }),
    ),
  ]);
  return { month: cashflow, transfers, health, overall, comparison };
}

const MONTH = /^\d{4}-(0[1-9]|1[0-2])$/;

/** The months the picker offers, oldest first: the last MONTHS_OFFERED up to the running one,
 * from GET /health's `first_month` on when it is known (§7.13 follow-up: no month before the
 * household's first booked private line, which would show nothing); all of them while it is not
 * (still reading, or no such line yet). */
function monthsOffered(
  current: string,
  first: string | null | undefined,
): string[] {
  const months = monthsUpTo(current, MONTHS_OFFERED);
  if (!first || first > current) return months;
  return months.filter((m) => m >= first);
}

/** ?monat=YYYY-MM when it is one of the months offered, else the month running today (phase 10
 * §7.13 (b) 1, D314), marked „bisher“ while it runs. */
function chosenMonth(
  raw: string | null,
  current: string,
  offered: readonly string[],
): string {
  if (raw && MONTH.test(raw) && offered.includes(raw)) return raw;
  return current;
}

/** GET /health's first month for the picker; the month's own parts ask GET /health in the same
 * commit, so the client shares the one request (api/client.ts fetchShared). */
function loadFirstMonth(): Promise<string | null> {
  return ok(api.GET("/api/health")).then(
    (health) => health.first_month ?? null,
  );
}

/** Outside Monat the picker is not shown, so nothing is read for it. */
function noFirstMonth(): Promise<string | null> {
  return Promise.resolve(null);
}

/** §7.50 2 (D649): whether each offered month is closed by D231, as the budget card reads it
 * (GET /health/months' `closed`), for the picker's labels; one read from the oldest month offered
 * to the month running today. */
function loadPickerMonths(from: string, to: string): Promise<Map<string, boolean>> {
  return ok(api.GET("/api/health/months", { params: { query: { from, to } } })).then(
    (views) => new Map(views.map((v) => [v.month, v.closed.closed])),
  );
}

function noPickerMonths(): Promise<Map<string, boolean>> {
  return Promise.resolve(new Map());
}

/** The picker's closed months from `from` to `to`; nothing is read while `from` is null. */
function usePickerClosed(from: string | null, to: string): Map<string, boolean> | undefined {
  const load = useCallback(
    () => (from === null ? noPickerMonths() : loadPickerMonths(from, to)),
    [from, to],
  );
  return useLoad(load).data;
}

/** A closed month's budget (GET /household-budget?month=, against today's targets); the month
 * running today is the plan's read, so nothing is read for it here. */
async function loadMonthBudget(
  month: string,
  running: boolean,
): Promise<{ month: string; view: BudgetView } | null> {
  if (running || month === "") return null;
  const view = await ok(
    api.GET("/api/household-budget", { params: { query: { month } } }),
  );
  return { month, view };
}

function loadDifferences(month: string): Promise<CategoryDifferences> {
  return ok(
    api.GET("/api/household/differences", { params: { query: { month } } }),
  );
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

/** „18. November 2026“ / „18 November 2026“: the day a scenario was saved. */
function longDay(f: Formatter, iso: string): string {
  const day = Number(iso.slice(8, 10));
  return f.locale === "de"
    ? `${day}. ${f.month(iso)}`
    : `${day} ${f.month(iso)}`;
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
  const e = useT(eventsText);
  const kf = useKitFormat();
  const ids = useId();
  const search = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  useStaleAssumptionsRedirect(pathname);
  // Budget is no longer a tab (§7.14, mockup 33a): an old ?tab=budget link opens Monat with the
  // budget card's panel, at the part its hash named.
  const oldBudget = search.get("tab") === "budget";
  useEffect(() => {
    if (oldBudget)
      router.replace(oldBudgetTabTarget(window.location.hash), {
        scroll: false,
      });
  }, [oldBudget, router]);
  // The buffer's form moved to Reserve (§7.14, 33a v12): an old `#d-monatsbudget-puffer` opens it.
  const monthBudgetId = useDetail(MONTH_BUDGET).id;
  useEffect(() => {
    if (monthBudgetId === "puffer" && !oldBudget)
      router.replace(HOUSEHOLD_BUFFER, { scroll: false });
  }, [monthBudgetId, oldBudget, router]);
  // „Finanzielle Gesundheit“ left Monat (33a v12, Luis 30 Nov 2026): an old link to one of its
  // figures (`#d-kennzahl-…`) or to its limits (`#ampel-grenzen`) opens Übersicht's panel.
  useEffect(() => {
    const hash = window.location.hash;
    if (hash.startsWith(`#d-${FIGURE_DETAIL}-`))
      router.replace("/#d-kachel-gesundheit", { scroll: false });
    else if (hash === "#ampel-grenzen")
      router.replace("/#d-kachel-grenzen", { scroll: false });
  }, [router]);
  const current = todayIso().slice(0, 7);
  const tab = householdTab(search.get("tab"));
  const first = useLoad(tab === "monat" ? loadFirstMonth : noFirstMonth);
  const offered = monthsOffered(current, first.data);
  // §7.50 2 (D649): the picker's „· abgeschlossen“ only for a month D231 closed, „· noch nicht
  // abgeschlossen“ for one that ended but is not closed yet; read once the first month is known
  // (so the range is read once), and while it reads no suffix rather than a guess.
  const pickerFrom = tab === "monat" && !first.loading ? (offered[0] ?? null) : null;
  const pickerClosed = usePickerClosed(pickerFrom, current);
  const pickerSuffix = (m: string) => {
    if (m === current) return t.running;
    const closed = pickerClosed?.get(m);
    return closed === undefined ? "" : closed ? t.closedMonth : t.openMonth;
  };
  // §7.25 (h), 33d v6 frame 15: the months inside a planned event, offered as „<Monat> · Plan“
  const events = useHouseholdEvents(tab, tab === "monat");
  const planMonths = [...new Set((events?.months ?? []).map((m) => m.month))].filter((m) => m > current);
  const month = chosenMonth(search.get("monat"), current, [...offered, ...planMonths]);
  const planMonth = planMonths.includes(month) ? (events?.months ?? []).find((m) => m.month === month) : undefined;
  const setMonth = (next: string) =>
    router.replace(`${pathname}?monat=${next}`, { scroll: false });
  const tabs: { key: HouseholdTab; label: string }[] = [
    { key: "monat", label: t.tabMonth },
    { key: "ziel", label: t.tabGoal },
    { key: "reserve", label: t.tabReserve },
    { key: "durchspielen", label: t.tabPlay },
    { key: "hauskauf", label: t.tabPurchase },
  ];
  // Monat keeps the chosen month; the other tabs run over the closed months, so a link back to
  // Monat lands on the month that was shown.
  const tabHref = (key: HouseholdTab) =>
    key === "monat" ? `${pathname}?monat=${month}` : `${pathname}?tab=${key}`;

  return (
    <section>
      {/* 33a v12's head: the title, the month as a chip („Nov. 2026 · läuft ▾“) and the four
          tabs as one segmented bar that fits a 320 px phone; from 800 px the tabs and the chip
          share one row, the tabs left. */}
      <div className="page-head planning-head">
        <h1>{t.title}</h1>
      </div>
      <div className="household-bar">
        {tab === "monat" ? (
          <div className="household-picker">
            <label htmlFor={`${ids}-month`} className="visually-hidden">
              {t.month}
            </label>
            <select id={`${ids}-month`} value={month} onChange={(event) => setMonth(event.target.value)}>
              {[...planMonths].reverse().map((m) => (
                <option key={m} value={m}>
                  {e.planMonth(`${kf.shortMonth(m)} ${m.slice(0, 4)}`)}
                </option>
              ))}
              {[...offered].reverse().map((m) => (
                <option key={m} value={m}>
                  {`${kf.shortMonth(m)} ${m.slice(0, 4)}`}
                  {pickerSuffix(m)}
                </option>
              ))}
            </select>
          </div>
        ) : null}
        <nav className="planning-chips household-tabs" aria-label={t.tabs}>
          {tabs.map((item) => (
            <Link
              key={item.key}
              href={tabHref(item.key)}
              aria-current={item.key === tab ? "page" : undefined}
              scroll={false}
            >
              {item.label}
            </Link>
          ))}
        </nav>
      </div>
      {/* Every tab shares one plan and one draft (one element in one place), so an unsaved change
          survives a switch between them (§7.9 (a), §7.10 (a)); Ziel reads the goal too. Monat lays
          out its own panels, the budget card's among them (§7.14), so the provider adds no layout
          there. */}
      <PlanProvider
        page={tab === "monat" ? pathname : `${pathname}?tab=${tab}`}
        backLabel={t.title}
        goal={tab === "ziel"}
        layout={tab === "ziel"}
      >
        {/* Durchspielen's draft (§7.17 (a)) lives here too, so it survives a tab switch and no
            other tab sees it before „Als Budget übernehmen“. */}
        <PlayDraftProvider>
          {tab === "monat" ? (
            planMonth && events ? (
              <EventPlanMonth view={events} month={planMonth} />
            ) : (
              <HouseholdYear month={month} />
            )
          ) : tab === "ziel" ? (
            <HouseholdGoalTab />
          ) : tab === "durchspielen" ? (
            <HouseholdPlayTab />
          ) : tab === "hauskauf" ? (
            <HouseholdPurchaseTab />
          ) : (
            <HouseholdReserveTab />
          )}
        </PlayDraftProvider>
      </PlanProvider>
    </section>
  );
}

/** ?tab=ziel|reserve|durchspielen|hauskauf, else Monat (D288, D299; ?tab=budget redirects, §7.14). */
function householdTab(raw: string | null): HouseholdTab {
  return raw !== null && (HOUSEHOLD_TABS as readonly string[]).includes(raw)
    ? (raw as HouseholdTab)
    : "monat";
}

function HouseholdYear({ month }: { month: string }) {
  const load = useCallback(() => loadYear(month), [month]);
  const year = useLoad(load);
  // The budget is the plan's read (GET /household-budget in PlanProvider): a slow or failed one
  // never holds the month back.
  const { state: plan, panel: planPanel } = usePlan();
  // The new budget panels need the month; the plan's old panel for their ids never shows meanwhile.
  const budgetIds = {
    budget: useDetail(MONTH_BUDGET).id,
    budgetClass: useDetail("budget").id,
    goals: useDetail("goals").id,
  };
  const budgetKind = budgetPanelKind(budgetIds);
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
  }, [reload, reloadPlan]);
  if (year.data === undefined) {
    // The budget card's panel opens while the month is still read.
    return (
      <DetailLayout panel={budgetKind ? null : planPanel}>
        <Loading state={year}>{() => null}</Loading>
      </DetailLayout>
    );
  }
  return (
    <Loading state={year}>
      {(data) => (
        <HouseholdMonth
          year={data}
          budget={budget}
          planPanel={planPanel}
          onChanged={changed}
        />
      )}
    </Loading>
  );
}

function HouseholdMonth({
  year,
  budget,
  planPanel,
  onChanged,
}: {
  year: Year;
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
  const budgetClassDetail = useDetail("budget");
  const fixedDetail = useDetail(FIXED_DETAIL);
  const fb = useT(fixedBudget);
  const planReady = usePlan().ready;
  const { month, transfers, health, overall, comparison } = year;
  const chosen = month?.month ?? "";
  // „Was diesen Monat anders ist“ for the chosen month, its own read (§7.13 (b) 2): a slow or
  // failed one never holds the month back.
  const loadChosen = useCallback(() => loadDifferences(chosen), [chosen]);
  const differences = useLoad(loadChosen);
  const chosenRunning = chosen === todayIso().slice(0, 7);
  const loadClosedBudget = useCallback(
    () => loadMonthBudget(chosen, chosenRunning),
    [chosen, chosenRunning],
  );
  const closedBudget = useLoad(loadClosedBudget);
  // A closed month's purchases per kind against the split (33f frames 7 and 11): the plan rows
  // of GET /assets/performance, read once for closed months; a failed read leaves them out.
  const loadKinds = useCallback(
    () =>
      chosenRunning
        ? Promise.resolve(null)
        : ok(api.GET("/api/assets/performance")).catch(() => null),
    [chosenRunning],
  );
  const kindsRead = useLoad(loadKinds);
  // The fixed budget in euros (phase 10 §7.15 (g)): its judgement of the month running today,
  // the proposal and „Budget prüfen“ (GET /household-budget/fixed).
  const loadFixed = useCallback(() => loadFixedBudget(todayIso().slice(0, 7)), []);
  const fixed = useLoad(loadFixed);
  // For an ended month, also read its own saved-budget judgement (avoid double-fetching when running).
  const loadFixedMonth = useCallback(
    () =>
      chosenRunning || chosen === ""
        ? Promise.resolve(null)
        : loadFixedBudget(chosen),
    [chosen, chosenRunning],
  );
  const fixedMonth = useLoad(loadFixedMonth);
  // §7.18 (c), D349: while a keep („Behalten“) or the reload after it runs, the proposal on screen
  // may be the one before it, so „Budget übernehmen“ waits (5 Dec 2026, a stale proposal saved)
  const [keeping, setKeeping] = useState(false);
  const held = keeping || fixed.loading;
  if (!month) return null;
  const fixedChanged = () => {
    onChanged();
    fixed.reload();
    if (!chosenRunning && chosen !== "") fixedMonth.reload();
  };
  const fixedSaved = () => {
    fixedChanged();
    fixedDetail.open("gespeichert");
  };
  // The month running today reads „bisher“ (§7.13 (b) 1).
  const running = month.month === todayIso().slice(0, 7);
  // A closed month's own budget, once read for it (a month change reads again).
  const closedRead =
    !running &&
    !closedBudget.loading &&
    closedBudget.data?.month === month.month
      ? closedBudget.data.view
      : undefined;
  // A closed month whose own window has fewer than three closed months has no lines and no
  // budget (frame 6); „N von 3“ is that window's count.
  const earlyClosed =
    closedRead != null &&
    closedRead.running == null &&
    !closedRead.window.enough;
  const earlyCount = closedRead?.window.months?.length ?? 0;
  const fixedForMonth =
    !running && fixedMonth.data?.month === month.month
      ? fixedMonth.data
      : undefined;
  const fixedMonthFailed =
    !running && !earlyClosed && fixedMonth.error != null && !fixedMonth.loading;
  const closedFixedReady =
    running || fixedForMonth !== undefined || fixedMonthFailed;
  const closedComparison =
    !running &&
    !earlyClosed &&
    fixedForMonth?.saved != null &&
    fixedForMonth.judgement_totals != null &&
    fixedForMonth.judgement != null
      ? {
          totals: fixedForMonth.judgement_totals,
          rows: fixedForMonth.judgement,
          label: budgetLabelOf(fixedForMonth),
          priorToSaved: month.month < fixedForMonth.saved.from_month,
        }
      : null;
  const view = health.find((h) => h.month === month.month);
  const closed = overall.window.months ?? [];
  const enough = overall.window.enough;
  const last = closed[closed.length - 1];
  // What holds the month after the window open (its own closing to-dos), when it is loaded.
  const after = health.find(
    (h) => (last === undefined || h.month > last) && !h.closed.closed,
  );
  const tooFew = (overall.todos ?? []).filter(
    (todo) => todo.code === "too_few_months",
  );
  // What holds the next month open: the months shown and GET /health's own (the same month's,
  // unless the chosen month is before it or no month is closed yet), each once; the Kennzahlen
  // below no longer repeat them (phase 10 §7.6 (f)).
  const holding = uniqueTodos([
    ...(after?.closed.todos ?? []),
    ...(overall.todos ?? []).filter(
      (todo) =>
        todo.code !== "too_few_months" && todo.code !== "bands_unconfirmed",
    ),
  ]);

  const shownDifference = differences.data
    ? shownDifferences(differences.data, differenceDetail.id)
    : null;
  // The differences' read for this month (a month change reads again; the old answer never shows).
  const chosenDifferences =
    differences.data?.month === month.month ? differences.data : undefined;
  const monthFigures = chosenDifferences?.figures ?? undefined;
  const shownGroup = (monthFigures?.groups ?? []).find(
    (g) => g.group === groupDetail.id,
  );
  // Synthesize a 0-amount group entry when tapping a zero-spent budgeted category on an ended month.
  const syntheticGroup: components["schemas"]["GroupMonth"] | undefined =
    !shownGroup &&
    closedComparison &&
    groupDetail.id &&
    closedComparison.rows.some((j) => j.group === groupDetail.id)
      ? {
          group: groupDetail.id as HouseholdGroup,
          amount: "0.00",
          codes: [],
        }
      : undefined;
  const activeGroup = shownGroup ?? syntheticGroup;
  const groupJudgements = groupDetail.id
    ? (fixedForMonth?.judgement_groups ?? []).filter((g) => g.group === groupDetail.id)
    : [];
  const hasUnclassedInGroup =
    groupDetail.id != null &&
    (closedComparison?.rows.some(
      (r) => r.group === groupDetail.id && r.budget_class == null,
    ) ??
      false);
  const hasLegacySubscriptions =
    closedComparison?.rows.some((r) => r.key === "hh_subscriptions") ?? false;
  const foldsLegacySubscriptions =
    hasLegacySubscriptions &&
    (groupDetail.id === "digital" || groupDetail.id === "media");
  const closedGroupBudget =
    closedComparison &&
    activeGroup != null &&
    groupJudgements.length === 1 &&
    groupJudgements[0] &&
    toCents(groupJudgements[0].spent) === toCents(activeGroup.amount) &&
    !hasUnclassedInGroup &&
    !foldsLegacySubscriptions
      ? { judgement: groupJudgements[0], priorToSaved: closedComparison.priorToSaved }
      : null;
  const budgetRunning = budget.data?.running;
  const monthRead: "loading" | "failed" | "done" = running
    ? budget.data !== undefined
      ? "done"
      : budget.error != null && !budget.loading
        ? "failed"
        : "loading"
    : closedRead !== undefined
      ? earlyClosed
        ? "done"
        : fixedMonthFailed
          ? "failed"
          : closedFixedReady
            ? "done"
            : "loading"
      : closedBudget.error != null && !closedBudget.loading
        ? "failed"
        : "loading";
  const state: MonthState = {
    month: month.month,
    running,
    today: todayIso(),
    view,
    months: health,
    differences: chosenDifferences,
    budget: running
      ? budgetRunning && budgetRunning.month === month.month
        ? budgetRunning
        : null
      : (closedRead?.running ?? null),
    // The targets of the read the card shows (the running month's, or the closed month's own).
    targets:
      (running ? budget.data : closedRead)?.targets?.needs_max != null ||
      (running ? budget.data : closedRead)?.targets?.wants_max != null,
    enough: enough && !earlyClosed,
    closedCount: earlyClosed ? earlyCount : closed.length,
    kinds: running ? null : monthKinds(kindsRead.data, month.month),
  };
  // The running month's forecast (phase 10 §7.14, D319): its panels replace the month so far's.
  const forecast = monthForecast(state);
  const budgetKind = budgetPanelKind({
    budget: budgetDetail.id,
    budgetClass: budgetClassDetail.id,
    goals: goalsDetail.id,
  });
  const planned = comparison.rows ?? [];
  const anyPlan = activeGroup
    ? planned.some((row) => row.group === activeGroup.group)
    : false;

  let panel = null;
  if (differences.data && shownDifference) {
    const only =
      shownDifference.items.length === 1 ? shownDifference.items[0] : undefined;
    panel = (
      <DetailPanel
        title={
          only
            ? categoryLabel(only.category)
            : groupLabel(shownDifference.group?.group ?? "")
        }
        backLabel={t.title}
        onClose={differenceDetail.close}
      >
        <DifferenceMonthPanel
          key={`${chosen}-${differenceDetail.id}`}
          differences={differences.data}
          group={shownDifference.group}
          items={shownDifference.items}
          onChanged={() => {
            onChanged();
            differences.reload();
          }}
        />
      </DetailPanel>
    );
  } else if (incomeDetail.id === month.month && view) {
    panel = (
      <DetailPanel
        title={m.income}
        backLabel={t.title}
        onClose={incomeDetail.close}
      >
        {forecast ? (
          <ForecastIncomePanel state={state} forecast={forecast} />
        ) : (
          <IncomePanel state={state} sources={month.income_by_category ?? {}} />
        )}
      </DetailPanel>
    );
  } else if (
    (freeDetail.id === month.month ||
      freeDetail.id === `${month.month}${FREE_INVEST_SUFFIX}` ||
      freeDetail.id === `${month.month}${FREE_SPLIT_SUFFIX}`) &&
    view?.free != null
  ) {
    const showForecastPanel = Boolean(forecast && !view.invest_budget);
    const freeFocus =
      freeDetail.id === `${month.month}${FREE_INVEST_SUFFIX}`
        ? "invested"
        : freeDetail.id === `${month.month}${FREE_SPLIT_SUFFIX}`
          ? "split"
          : undefined;
    panel = (
      <DetailPanel
        title={running && showForecastPanel ? m.estimateLine : m.free}
        backLabel={t.title}
        onClose={freeDetail.close}
      >
        {showForecastPanel && forecast ? (
          <ForecastFreePanel state={state} forecast={forecast} />
        ) : (
          <FreePanel state={state} focus={freeFocus} onChanged={onChanged} />
        )}
      </DetailPanel>
    );
  } else if (oneOffDetail.id === month.month && monthFigures) {
    panel = (
      <DetailPanel
        title={m.oneOffs}
        backLabel={t.title}
        onClose={oneOffDetail.close}
      >
        <OneOffPanel
          figures={monthFigures}
          month={month.month}
          goalLink={HOUSEHOLD_GOAL}
          yearLink={oneOffDetail.linkProps(`${month.month}${ONE_OFF_YEAR_SUFFIX}`)}
        />
      </DetailPanel>
    );
  } else if (oneOffDetail.id === `${month.month}${ONE_OFF_YEAR_SUFFIX}` && monthFigures) {
    // §7.18 (n) 7: the year's card opens the year's payments, each opening its own panel
    panel = (
      <DetailPanel
        title={m.oneOffTitle(month.month.slice(0, 4))}
        backLabel={t.title}
        onClose={oneOffDetail.close}
      >
        <OneOffYearPanel figures={monthFigures} month={month.month} goalLink={HOUSEHOLD_GOAL} />
      </DetailPanel>
    );
  } else if (view?.stored && closingDetail.id === month.month) {
    panel = (
      <DetailPanel
        title={m.changed}
        backLabel={t.title}
        onClose={closingDetail.close}
      >
        <ChangedPanel view={view} />
      </DetailPanel>
    );
  } else if (savedDetail.id === month.month) {
    panel = (
      <DetailPanel
        title={t.savedTitle}
        backLabel={t.title}
        onClose={savedDetail.close}
      >
        <SavedPanel month={month} transfers={transfers} />
      </DetailPanel>
    );
  } else if (groupDetail.id && activeGroup) {
    panel = (
      <DetailPanel
        title={groupLabel(groupDetail.id)}
        backLabel={t.title}
        onClose={groupDetail.close}
      >
        <GroupMonthPanel
          key={`${chosen}-${groupDetail.id}`}
          state={state}
          group={activeGroup}
          closedBudget={closedGroupBudget}
          planFor={(group, code) => plannedFor(planned, group, code)}
          plannedSince={
            anyPlan && comparison.scenario_created_at
              ? longDay(f, comparison.scenario_created_at)
              : null
          }
          waiting={
            anyPlan && !comparison.final ? (
              <>
                {t.notFinal}
                {(comparison.open_lines ?? 0) > 0 ? (
                  <>
                    {" "}
                    <Link href="/inbox">
                      {t.waiting(
                        t.openLines(comparison.open_lines ?? 0),
                        comparison.open_lines ?? 0,
                      )}
                    </Link>
                  </>
                ) : null}
              </>
            ) : null
          }
        />
      </DetailPanel>
    );
  } else if (budgetKind) {
    const budgetView = running ? budget.data : closedRead;
    // A window too short for a budget leaves the plan's own panel to say why.
    if (budgetView === undefined || budgetView.income != null) {
      panel = (
        <MonthBudgetPanels
          key={`${chosen}-${budgetKind.frame}`}
          kind={budgetKind}
          view={budgetView}
          state={state}
          ready={planReady}
          fixed={fixed.data}
          details={{
            budget: budgetDetail,
            budgetClass: budgetClassDetail,
            goals: goalsDetail,
            oneOff: oneOffDetail,
            free: freeDetail,
          }}
          onChanged={() => {
            fixedChanged();
            if (!running) closedBudget.reload();
          }}
        />
      );
    }
  }
  const fixedId = fixedPanelId(fixedDetail.id);
  if (panel === null && fixedId) {
    panel = (
      <DetailPanel title={fixedPanelTitle(fb, fixedId)} backLabel={t.title} onClose={fixedDetail.close}>
        <FixedBudgetPanel
          id={fixedId}
          fixed={fixed.data}
          month={todayIso().slice(0, 7)}
          detail={fixedDetail}
          onSaved={fixedSaved}
          onDismissed={fixedChanged}
          held={held}
          onKeeping={setKeeping}
        />
      </DetailPanel>
    );
  }
  const fixedRunning = running && fixed.data ? fixed.data : undefined;

  return (
    <DetailLayout panel={panel ?? planPanel}>
      <div className="stack planning">
        {view?.stored ? (
          <ChangedChip link={closingDetail.linkProps(month.month)} />
        ) : null}
        {fixedRunning ? (
          <BudgetCheckCard fixed={fixedRunning} link={fixedDetail.linkProps("pruefen")} />
        ) : null}
        <div className="household-month-cols">
          <Columns>
            <Column>
              <MonthIncomeCard
                className="household-month-income"
                state={state}
                link={incomeDetail.linkProps(month.month)}
              />
              <MonthFreeCard
                className="household-month-free"
                state={state}
                link={freeDetail.linkProps(month.month)}
                savedLink={savedDetail.linkProps(month.month)}
                investLink={freeDetail.linkProps(`${month.month}${FREE_INVEST_SUFFIX}`)}
                splitLink={freeDetail.linkProps(`${month.month}${FREE_SPLIT_SUFFIX}`)}
                reserveLink={{ href: HOUSEHOLD_RESERVE }}
              />
              {monthFigures ? (
                <MonthOneOffCard
                  className="household-month-oneoff-month"
                  figures={monthFigures}
                  month={month.month}
                  link={oneOffDetail.linkProps(month.month)}
                />
              ) : null}
            </Column>
            <Column>
              <MonthBudgetCard
                className="household-month-budget"
                state={state}
                links={{
                  head: budgetDetail.linkProps("offen"),
                  need: budgetClassDetail.linkProps("need"),
                  want: budgetClassDetail.linkProps("want"),
                  group: groupDetail.linkProps,
                  oneOff: oneOffDetail.linkProps(month.month),
                  setup: goalsDetail.linkProps("eigene"),
                }}
                read={monthRead}
                judgement={
                  fixedRunning?.judgement && savedApplies(fixedRunning, month.month)
                    ? { rows: fixedRunning.judgement, label: budgetLabelOf(fixedRunning) }
                    : null
                }
                closedComparison={closedComparison}
                offer={
                  fixedRunning && offersProposal(fixedRunning, month.month) ? (
                    <BudgetProposalBox
                      fixed={fixedRunning}
                      proposalLink={fixedDetail.linkProps("vorschlag")}
                      onSaved={fixedSaved}
                      onChanged={fixedChanged}
                      held={held}
                    />
                  ) : undefined
                }
                spendingRead={
                  chosenDifferences
                    ? "done"
                    : differences.error != null && !differences.loading
                      ? "failed"
                      : "loading"
                }
              />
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
                  link={oneOffDetail.linkProps(`${month.month}${ONE_OFF_YEAR_SUFFIX}`)}
                />
              ) : null}
            </Column>
          </Columns>
        </div>
        {enough ? null : (
          <section className="card stack" aria-labelledby="window-title">
            <h2 id="window-title">{t.noMeansTitle}</h2>
            <p className="muted">{t.noMeansText(closed.length)}</p>
            <HealthTodoList
              todos={[...tooFew, ...holding]}
              onChanged={onChanged}
            />
          </section>
        )}
      </div>
    </DetailLayout>
  );
}

function plannedFor(
  planned: SpendingComparisonRow[],
  group: string,
  code: string | null,
): SpendingComparisonRow | undefined {
  return planned.find(
    (row) =>
      row.group === group &&
      (code === null ? onGroupRow(row) : row.code === code && !onGroupRow(row)),
  );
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
  const categories = HOUSEHOLD_SPENDING_GROUPS.find(
    (entry) => entry.group === group,
  )?.categories;
  return categories ? (categories[categories.length - 1] ?? null) : null;
}

/** „Gespart, nicht ausgegeben“ (D162): what went to own savings, depot or exchange accounts,
 * from the transfer links, plus payments booked „Geldanlage“ to an investment the app holds no
 * account of (D159 amended 13 Nov 2026, in `saved` from the API), and what of the surplus
 * stayed on the current accounts. Since D159 amended (6) (migration 0036) the Geldanlage part
 * is its own row that opens to its subcategories (Immobilien, Wertpapiere & ETF, Krypto,
 * Sparen & Tagesgeld, „Sonstige Geldanlage“ last); only codes with an amount this month are
 * listed. Since 33a v12 in the kit's panel style: `saved` at the top, one row per code and per
 * transfer, no group total and no „stayed on the current accounts“ line, since the server sends
 * neither figure (D269). Since phase 10 §7.6 (Haushalt (1)) no longer a
 * card on the page: the surplus card's line „Davon angelegt“ opens it in the detail panel, whose
 * title is the card's former heading. */
function SavedPanel({
  month,
  transfers,
}: {
  month: HouseholdCashflow;
  transfers: TransferLinkView[];
}) {
  const t = useT(household);
  const f = useFormat();
  const kf = useKitFormat();
  // The order of the rows only (D269): each figure is the server's, none summed here.
  const invested = Object.entries(month.invested_by_category ?? {}).filter(
    ([, amount]) => toCents(amount) !== 0n,
  );
  invested.sort(([a, x], [b, y]) => {
    if (a === INVESTMENT_FALLBACK || b === INVESTMENT_FALLBACK)
      return a === INVESTMENT_FALLBACK ? 1 : -1;
    const diff = toCents(y) - toCents(x);
    return diff > 0n
      ? 1
      : diff < 0n
        ? -1
        : categoryLabel(a).localeCompare(categoryLabel(b));
  });
  return (
    <>
      <PanelHead
        eyebrow={t.savedEyebrow(f.month(month.month))}
        number={kf.euro(month.saved)}
        tone="up"
      />
      <PanelBody>
        {invested.length > 0 ? (
          <PanelStep title={HOUSEHOLD_GROUP.investment}>
            <RowList label={HOUSEHOLD_GROUP.investment}>
              {invested.map(([code, amount]) => (
                <CategoryRow
                  key={code}
                  icon="A"
                  tone="up"
                  label={categoryLabel(code)}
                  figure={kf.euro(amount)}
                />
              ))}
            </RowList>
          </PanelStep>
        ) : null}
        {transfers.length > 0 ? (
          <PanelStep title={t.savedTransfers}>
            <RowList label={t.savedTransfers}>
              {transfers.map((link) => (
                <CategoryRow
                  key={link.id}
                  icon="→"
                  tone="up"
                  label={link.in_leg.account_label}
                  sub={link.out_leg.account_label}
                  figure={
                    link.in_leg.amount != null
                      ? kf.euro(link.in_leg.amount)
                      : null
                  }
                />
              ))}
            </RowList>
          </PanelStep>
        ) : null}
        <PanelNote>{t.savedText}</PanelNote>
      </PanelBody>
    </>
  );
}
