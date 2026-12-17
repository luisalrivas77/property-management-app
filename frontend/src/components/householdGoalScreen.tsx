"use client";

// Haushalt › Ziel in the redesign (phase 10 §7.14, §7.15 (g); mockup 33c version 17): the goal
// as the main card, „Euer Plan“ folded in as the second card with the month's checklist and
// „Diesen Plan übernehmen“ (which saves the plan with its budget in one write, §7.15 ruling 2),
// or „Erst das Ziel anpassen“ when no plan reaches the goal; then when the goal comes, the net
// worth against an adopted plan's path, the assumptions and the risks. „Andere Wege“ is scrapped
// (Luis, 4 Dec 2026). Every euro is the server's (GET /household-goal, /household-goal/plan,
// /household-goal/tracking, /household-budget/fixed; D269); the display decisions sit in
// goalView.ts and the side panels in householdGoalPanels.tsx.

import { type ReactNode } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import { useT } from "@/i18n";
import { goalText } from "@/i18n/goal";
import { eventsText } from "@/i18n/events";
import { goalScreenText } from "@/i18n/goalScreen";
import { planPageText } from "@/i18n/planPage";

import { type Resolutions } from "./budgetCollision";
import { type Detail } from "./DetailPanel";
import { negative, unsigned } from "./householdMonthCards";
import { hasGap, type PathView, usePathWord } from "./goalPathWord";
import { type GoalLiveProgressLike, markerPercent, progressTone, resolveLiveProgress } from "./goalProgressView";
import { actionOf, hasPlan, largestDelay, monthOf, monthsBetween, wordTone } from "./goalView";
import { Bar, Button, Card, CardHead, Chip, cx, FigureRow, FigureTiles, OneLine, RowList, type Tone, useKitFormat } from "./kit";
import type { HouseholdEvents } from "./householdEvents";
import { AboveReserveCard, EVENT_ZIEL_IDS, EventsTimeline } from "./householdEventsViews";
import { usePlanFormat } from "./planFormat";
import { barFill, isPositive } from "./reserveView";

import "./householdGoalScreen.css";

type HouseholdGoal = components["schemas"]["HouseholdGoal"];
type GoalWord = components["schemas"]["GoalWord"];
type GoalTracking = components["schemas"]["GoalTracking"];
type GoalPathRow = components["schemas"]["GoalPathRow"];
type PlanPage = components["schemas"]["PlanPage"];
type FixedBudgetView = components["schemas"]["FixedBudgetView"];
type GoalDetails = components["schemas"]["GoalDetails"];

/** The reads Ziel adds to the goal's own; each may be missing (a failed or refused read), and
 * the cards that need it are then left out. */
export interface GoalExtras {
  tracking: GoalTracking | null;
  plan: PlanPage | null;
  budget: FixedBudgetView | null;
  /** GET /household-goal/details: the panels' figures read off the goal answer by the server. */
  details: GoalDetails | null;
  /** GET /household-events (§7.25): the timeline, the preparation and the money above the reserve. */
  events: HouseholdEvents | null;
}

/** The tracking read; the screens show without it. */
export const loadPathTracking = (): Promise<GoalTracking | null> =>
  ok(api.GET("/api/household-goal/tracking")).catch(() => null);

/** POST /household-goal/path/adopt: the plan with its budget in one write (§7.15 ruling 2);
 * `resolutions` answer a collision with a budget saved since (budgetCollision.tsx). Its answer
 * carries the goal as the next GET answers it (§7.13 (d) 7). */
export async function adoptPath(resolutions?: Resolutions): Promise<HouseholdGoal> {
  return (await ok(api.POST("/api/household-goal/path/adopt", resolutions ? { body: { resolutions } } : {}))).goal;
}

/** Ziel's extra reads, each left out when it fails (the cards that need it then do not show). */
export async function loadGoalExtras(): Promise<GoalExtras> {
  const [tracking, plan, budget, details, events] = await Promise.all([
    loadPathTracking(),
    ok(api.GET("/api/household-goal/plan")).catch(() => null),
    ok(api.GET("/api/household-budget/fixed")).catch(() => null),
    ok(api.GET("/api/household-goal/details")).catch(() => null),
    ok(api.GET("/api/household-events")).catch(() => null),
  ]);
  return { tracking, plan, budget, details, events };
}

/** The panel ids of the redesign (detail kind `ziel`, `#d-ziel-<id>`). The goal's form
 * (`festlegen`), its words (`woerter`) and the split (`basis`) keep their ids. */
export const ZIEL_IDS = {
  plan: "plan",
  words: "woerter",
  form: "festlegen",
  basis: "basis",
  when: "wann",
  assumptions: "annahmen",
  risks: "risiken",
  returnNeeded: "rendite-noetig",
  todo: "tun",
  saved: "uebernommen",
  path: "pfad",
  oneOffs: "einmaliges",
  // §7.29 (c), D393: every reason the plan moved
  reasons: "gruende",
  // §7.25 (h): „So bereitet ihr euch vor“ and „Geld über der Reserve“
  prepare: EVENT_ZIEL_IDS.prepare,
  above: EVENT_ZIEL_IDS.above,
} as const;

export interface GoalScreenProps {
  goal: HouseholdGoal;
  extras: GoalExtras;
  detail: Detail;
  /** „Diesen Plan übernehmen“: the parent's write (with the collision dialog). */
  adopt: () => void;
  adopting: boolean;
  adoptError: ReactNode;
  /** Sets the goal to a reachable one („Später ans Ziel“, „Kleineres Ziel“). */
  setGoal: (change: { target?: string; due_month?: string }) => void;
  settingGoal: boolean;
  /** A failed „Später ans Ziel“ or „Kleineres Ziel“ write, shown on the card that started it. */
  goalError: ReactNode;
  /** The goal's issue („Noch nicht berechnet“ …) as the old tab drew it, its to-dos included. */
  issue: ReactNode;
}

/** "2031-04" → „Apr. 2031“ (33c writes every month with its year). */
export function useMonthYear(): (month: string | null | undefined) => string {
  const kf = useKitFormat();
  return (month) => (month ? `${kf.shortMonth(month)} ${month.slice(0, 4)}` : "–");
}

/** "2027-03-31" → „31. Mär. 2027“ (33c writes days with their short month and year). */
export function useDayYear(): (day: string | null | undefined) => string {
  const kf = useKitFormat();
  return (day) => (day ? `${kf.shortDay(day)} ${day.slice(0, 4)}` : "–");
}

/** The word's text: the path's when there is one (so both Machbar states read „Machbar“), else
 * the goal's. */
function useWordText(goal: HouseholdGoal): { word: GoalWord; text: string } {
  const g = useT(goalText);
  const path = usePathWord(goal);
  if (path) return { word: path.word, text: path.text };
  const texts: Partial<Record<GoalWord, string>> = { on_track: g.onTrack, feasible: g.feasible, ambitious: g.ambitious, hardly: g.hardly, none: g.noGoal };
  if (goal.word && texts[goal.word]) return { word: goal.word, text: texts[goal.word]! };
  return { word: "none", text: goal.issue ? g.issueWord(goal.issue) : "–" };
}

/** The last month the tracking has, or null. */
export function lastRow(extras: GoalExtras): GoalPathRow | null {
  const rows = extras.tracking?.rows ?? [];
  return rows.length > 0 ? rows[rows.length - 1]! : null;
}

export function GoalScreen(props: GoalScreenProps) {
  const t = useT(goalScreenText);
  const { goal } = props;
  const word = usePathWord(goal);
  if (!goal.goal || goal.word === "none") return <NoGoalCard detail={props.detail} />;
  const view = word?.view ?? null;
  const plan = view && hasPlan(view.state);
  const followed = view?.adopted != null && view.followed && lastRow(props.extras)?.path_net_worth != null;
  const liveProgress = resolveLiveProgress({
    goalKind: goal.goal.kind,
    adopted: view?.adopted,
    followed: view?.followed ?? false,
    detailsLiveProgress: props.extras.details?.live_progress,
    trackingRows: props.extras.tracking?.rows,
    pathGaps: props.extras.details?.path_gaps,
  });
  return (
    <section className="zgoal" aria-label={t.goalTitle}>
      <div className="zgoal-cols">
        <div className="zgoal-col">
          {liveProgress && view ? (
            <GoalProgressMainCard goal={goal} lp={liveProgress} view={view} extras={props.extras} detail={props.detail} />
          ) : (
            <GoalMainCard goal={goal} view={view} detail={props.detail} events={props.extras.events} />
          )}
          {goal.issue != null ? (
            <Card variant="top" tone="warn" className="zgoal-issue">
              {props.issue}
            </Card>
          ) : view ? (
            plan ? (
              <PlanCard {...props} view={view} />
            ) : (
              <AdjustCard {...props} view={view} />
            )
          ) : (
            <NoPathCard goal={goal} />
          )}
          {!plan && props.extras.events ? <AboveReserveCard view={props.extras.events} link={props.detail.linkProps(ZIEL_IDS.above)} /> : null}
          {followed && view && !liveProgress ? (
            <div className="zgoal-o-path">
              <PathVsCard {...props} view={view} />
            </div>
          ) : null}
          {goal.issue == null && props.extras.plan?.risks ? (
            <div className="zgoal-o-risks">
              <RisksCard risks={props.extras.plan.risks} detail={props.detail} />
            </div>
          ) : null}
        </div>
        {goal.issue == null ? (
          <div className="zgoal-col">
            <div className="zgoal-o-when">
              <WhenCard goal={goal} view={view} detail={props.detail} />
            </div>
            {props.extras.details?.without_one_offs || (props.extras.details?.one_offs ?? []).length > 0 ? (
              <div className="zgoal-o-oneoffs">
                <OneOffsCard extras={props.extras} detail={props.detail} />
              </div>
            ) : null}
            <div className="zgoal-o-assumptions">
              <AssumptionsCard goal={goal} view={view} extras={props.extras} detail={props.detail} />
            </div>
          </div>
        ) : null}
      </div>
    </section>
  );
}

/** Frame 4: one card and one button; nothing else until a goal is set. */
function NoGoalCard({ detail }: { detail: Detail }) {
  const t = useT(goalScreenText);
  return (
    <section className="zgoal" aria-label={t.goalTitle}>
      <Card variant="top" tone="go" className="k-maincard zgoal-main">
        <CardHead icon="Z">{t.goalTitle}</CardHead>
        <span className="k-xl zgoal-xl">{t.noGoal}</span>
        <OneLine>{t.noGoalLine}</OneLine>
        <div className="zgoal-btn">
          <Button link={detail.linkProps(ZIEL_IDS.form)}>{t.setGoal}</Button>
        </div>
      </Card>
    </section>
  );
}

/** Z, „Euer Ziel · 2031“ (frames 1, 5–9): the target, its word, how far the net worth is. „ändern ›“
 * opens the form; the rest of the card the goal's panel (frame 13). */
function GoalMainCard({
  goal,
  view,
  detail,
  events,
}: {
  goal: HouseholdGoal;
  view: PathView | null;
  detail: Detail;
  events?: HouseholdEvents | null;
}) {
  const t = useT(goalScreenText);
  const g = useT(goalText);
  const p = usePlanFormat();
  const set = goal.goal!;
  const { word, text } = useWordText(goal);
  const tone = wordTone(goal.issue != null ? null : word);
  const target = set.kind === "reserve_months" ? g.headMonths(p.short(set.target)) : p.euro(goal.target ?? set.target);
  const draft = view?.adopted == null && view?.path.adoptable === true;
  return (
    <Card variant="top" tone={tone} className="k-maincard zgoal-main">
      <span className="k-head">
        <span className="k-title">
          <span className="k-ic" aria-hidden="true">
            Z
          </span>
          <span>
            {t.goalTitle}
            <span className="k-suffix"> · {set.due_month.slice(0, 4)}</span>
          </span>
        </span>
        <a {...detail.linkProps(ZIEL_IDS.form)} className="k-more zgoal-change" aria-label={t.changeAria}>
          {t.change} <span aria-hidden="true">›</span>
        </a>
      </span>
      <a {...detail.linkProps(ZIEL_IDS.words)} className="zgoal-main-body">
        <span className="k-xl zgoal-xl" data-testid="goal-target">
          {target}
        </span>
        <span className="k-chips k-main-chips">
          <Chip tone={tone}>{text}</Chip>
          {draft ? <Chip>{t.draftChip}</Chip> : null}
        </span>
        {goal.value_today != null && goal.target != null ? (
          <>
            <span className="zgoal-bar">
              <Bar tone={tone} fill={barFill(goal.value_today, goal.target)} />
            </span>
            <span className="k-foot">
              <span>{t.ofTarget(p.euro(goal.value_today), p.euro(goal.target))}</span>
              <span>{goal.percent != null ? p.percentValue(goal.percent) : ""}</span>
            </span>
          </>
        ) : null}
      </a>
      {events && (events.events ?? []).length > 0 ? (
        <EventsTimeline view={events} until={goal.reached ?? set.due_month} link={detail.linkProps(ZIEL_IDS.prepare)} />
      ) : null}
    </Card>
  );
}

/** ↗, „Ziel-Fortschritt · 500.000 € bis 2030“: live progress against the adopted plan's milestone,
 * replacing both GoalMainCard and the duplicate PathVsCard when confirmed. */
function GoalProgressMainCard({
  goal,
  lp,
  view,
  extras,
  detail,
}: {
  goal: HouseholdGoal;
  lp: GoalLiveProgressLike;
  view: PathView;
  extras: GoalExtras;
  detail: Detail;
}) {
  const t = useT(goalScreenText);
  const p = usePlanFormat();
  const kf = useKitFormat();
  const set = goal.goal!;
  const year = set.due_month.slice(0, 4);
  const target = p.euro(goal.target ?? set.target);
  const behind = negative(lp.gap);
  const ahead = isPositive(lp.gap);
  const tone = progressTone(lp);
  const heroColorClass = !behind ? "zgoal-xl-up" : lp.is_first_month ? "" : "zgoal-xl-warn";
  const gapText = ahead ? `+${p.euro(lp.gap)}` : behind ? `−${p.euro(unsigned(lp.gap))}` : t.onPlan;
  const hasHistory = lastRow(extras)?.path_net_worth != null;
  const bodyLinkId = hasHistory ? ZIEL_IDS.path : ZIEL_IDS.words;
  const markerPct = goal.target != null ? markerPercent(lp.target_net_worth, goal.target) : null;
  const actualFill = goal.target != null ? barFill(lp.actual_net_worth, goal.target) : 0;
  const displayPercent = lp.percent ?? (lp.is_first_month ? goal.percent : null);
  const secondChip = lp.is_first_month
    ? lp.tracked_from
      ? t.trackedFromChip(kf.shortDay(lp.tracked_from))
      : view.adopted?.adopted_on
        ? t.adoptedSinceChip(kf.shortDay(view.adopted.adopted_on))
        : null
    : kf.asOf(kf.shortDay(lp.as_of));

  return (
    <Card variant="top" tone={tone} className="k-maincard zgoal-main zgoal-progress" data-testid="goal-progress-card">
      <span className="k-head">
        <span className="k-title">
          <span className="k-ic" aria-hidden="true">
            ↗
          </span>
          <span>
            {t.progressTitle}
            <span className="k-suffix">
              {" · "}
              <span data-testid="goal-target">{target}</span> {t.untilYear(year)}
            </span>
          </span>
        </span>
        <a {...detail.linkProps(ZIEL_IDS.form)} className="k-more zgoal-change" aria-label={t.changeAria}>
          {t.change} <span aria-hidden="true">›</span>
        </a>
      </span>
      <a {...detail.linkProps(bodyLinkId)} className="zgoal-main-body">
        <span className={cx("k-xl zgoal-xl", heroColorClass)} data-testid="goal-progress-gap">
          {gapText}
        </span>
        <span className="k-chips k-main-chips">
          <Chip tone={tone}>{lp.is_first_month ? t.firstMonthChip : behind ? t.behindPlanChip : t.onTrackChip}</Chip>
          {secondChip ? <Chip>{secondChip}</Chip> : null}
        </span>
        {goal.target != null ? (
          <>
            <span className="zgoal-prog-bar">
              {markerPct != null ? (
                <span
                  className="zgoal-prog-marker-label"
                  style={{ left: `${markerPct}%`, transform: `translateX(-${markerPct}%)` }}
                >
                  {t.planMilestone(kf.shortMonth(lp.milestone_month))}
                </span>
              ) : null}
              <span className="zgoal-prog-track">
                <Bar tone={tone} fill={actualFill} />
                {markerPct != null ? (
                  <i
                    className="zgoal-prog-marker"
                    style={{ left: `clamp(2px, ${markerPct}%, calc(100% - 2px))` }}
                    aria-hidden="true"
                  />
                ) : null}
              </span>
            </span>
            <span className="k-foot">
              <span>{t.ofTarget(p.euro(lp.actual_net_worth), p.euro(goal.target))}</span>
              <span>{displayPercent != null ? p.percentValue(displayPercent) : ""}</span>
            </span>
          </>
        ) : null}
        <span className="zgoal-prog-tiles">
          <span className="zgoal-prog-tile">
            <b>{p.euro(lp.actual_net_worth)}</b>
            <span>{lp.is_first_month ? t.netWorthToday : t.netWorth}</span>
          </span>
          <span className="zgoal-prog-tile">
            <b>{p.euro(lp.target_net_worth)}</b>
            <span>{t.targetPathMonth(kf.shortMonth(lp.milestone_month))}</span>
          </span>
        </span>
      </a>
      {!lp.is_first_month && hasHistory ? (
        <span className="zgoal-prog-foot">
          <a {...detail.linkProps(ZIEL_IDS.path)} className="zgoal-prog-history">
            {t.historyLink} <span aria-hidden="true">›</span>
          </a>
        </span>
      ) : null}
      {extras.events && (extras.events.events ?? []).length > 0 ? (
        <EventsTimeline view={extras.events} until={goal.reached ?? set.due_month} link={detail.linkProps(ZIEL_IDS.prepare)} />
      ) : null}
    </Card>
  );
}

type CheckState = "done" | "partial" | "open" | "warn";

/** A checklist row of the plan card: status box, step label, optional progress sub/bar, amount. */
function CheckRow({
  label,
  value,
  done,
  state,
  sub,
  progress,
  link,
  testId,
}: {
  label: ReactNode;
  value: ReactNode;
  done?: boolean;
  state?: CheckState;
  sub?: ReactNode;
  progress?: number;
  link?: ReturnType<Detail["linkProps"]>;
  testId?: string;
}) {
  const resolved: CheckState = state ?? (done === true ? "done" : "open");
  const inner = (
    <>
      <i aria-hidden="true">{resolved === "done" ? "✓" : resolved === "warn" ? "!" : ""}</i>
      <span className="zgoal-ck-body">
        <span className="zgoal-ck-title">{label}</span>
        {sub ? <span className={resolved === "warn" ? "k-sub zgoal-ck-warn" : "k-sub"}>{sub}</span> : null}
        {resolved === "partial" && progress != null ? (
          <span className="zgoal-ck-bar">
            <Bar tone="up" fill={progress} />
          </span>
        ) : null}
      </span>
      <b>{value}</b>
      {link ? (
        <span className="zgoal-ck-ar" aria-hidden="true">
          ›
        </span>
      ) : null}
    </>
  );
  return (
    <li
      className="zgoal-ck"
      data-done={resolved === "done" ? "true" : undefined}
      data-state={resolved}
      data-testid={testId}
    >
      {link ? (
        <a {...link} className="zgoal-ck-link">
          {inner}
        </a>
      ) : (
        inner
      )}
    </li>
  );
}

/** P, „Euer Plan · im Monat anlegen“ (frames 1, 1b, 5, 8, 9): the plan's monthly amount and what
 * the goal needs beside it, „Heute einmal“ when the reserve holds more than its target, the
 * checklist and the button. Adopted and followed, the checklist ticks off the last month; when
 * what it was computed from moved, „Neuer Plan“ with „Plan prüfen“. */
function PlanCard({ goal, extras, detail, view, adopt, adopting, adoptError }: GoalScreenProps & { view: PathView }) {
  const t = useT(goalScreenText);
  const p = usePlanFormat();
  const kf = useKitFormat();
  const dayYear = useDayYear();
  const path = view.path;
  const adopted = view.adopted;
  const moved = adopted != null && view.followed && adopted.moved;
  const row = view.current ? lastRow(extras) : null;
  const save = actionOf(path, "save_monthly");
  const keep = actionOf(path, "keep_reserve");
  const now = actionOf(path, "invest_now");
  const cut = actionOf(path, "wants_cut");
  const wantsNone = actionOf(path, "wants_none");
  const usualWants = extras.budget?.sides?.usual.want ?? null;
  const nowAmount = now?.amount ?? path.above_target ?? null;

  let line: ReactNode = null;
  let chip: ReactNode = null;
  if (view.current && adopted) {
    line = t.adoptedOn(dayYear(adopted.adopted_on));
    if (row) chip = <Chip tone={row.word === "behind" ? "warn" : "up"}>{row.word === "behind" ? t.behindPath : t.onPath}</Chip>;
  } else if (moved && adopted) {
    line = t.adoptedWas(p.euro(adopted.monthly), dayYear(adopted.adopted_on));
    chip = <Chip tone="warn">{t.checkPlan}</Chip>;
  } else if (view.state === "doable_rates" && hasGap(view.extra)) {
    line = t.moreThanToday(p.euro(view.extra), p.euro(path.anlegbar));
  } else if (goal.noetig != null) {
    line = t.needs(p.euro(goal.noetig));
  }
  if (view.state === "doable_return" && view.rate != null) chip = <Chip tone="go">{t.returnChip(kf.rate(view.rate))}</Chip>;

  const head = row ? t.doneIn(kf.monthName(monthOf(row.month_end))) : moved ? t.newEveryMonth : t.everyMonth;
  const investDone = row ? row.invested_gap == null : undefined;
  const wantsDone = row ? row.wants_gap == null : undefined;
  const reserveAt = extras.details?.reserve_at ?? null;
  const reserveDone = row && reserveAt?.month_end === row.month_end ? reserveAt.full : undefined;
  const wantsValue = cut ? view.wants_budget_total : (wantsNone?.amount ?? view.wants_budget_total);
  // 33c frame 5: where the plan asks for more saving, the wants of the plan's budget against the
  // usual month's (GET /household-goal/details, the fixed budget's proposal)
  const planWants = extras.details?.plan_wants ?? null;
  const mp = extras.details?.month_progress ?? null;
  const aboveFallback =
    extras.events?.above && isPositive(extras.events.above.to_invest) && isPositive(extras.events.above.per_month)
      ? extras.events.above
      : null;
  const reserveChip: ReactNode =
    mp?.reserve_slice_target != null ? (
      <a
        {...detail.linkProps(ZIEL_IDS.above)}
        className={mp.reserve_slice_done ? "k-chip k-tone-up zgoal-chip-link" : "k-chip k-tone-accent zgoal-chip-link"}
      >
        {mp.reserve_slice_done
          ? t.reserveSliceDoneChip(p.euro(mp.reserve_slice_target))
          : t.reserveSliceChip(p.euro(mp.reserve_slice_target), kf.shortMonth(mp.month))}
      </a>
    ) : !mp && aboveFallback != null && aboveFallback.first_month ? (
      <a {...detail.linkProps(ZIEL_IDS.above)} className="k-chip k-tone-accent zgoal-chip-link">
        {t.reserveSliceChip(p.euro(aboveFallback.per_month), kf.shortMonth(aboveFallback.first_month))}
      </a>
    ) : null;

  const checkState = (isDone: boolean, invested: string): CheckState =>
    isDone ? "done" : isPositive(invested) ? "partial" : "open";
  const wantsLabel = planWants
    ? t.wantsInstead(p.euro(planWants.usual))
    : cut && usualWants != null
      ? t.wantsInstead(p.euro(usualWants))
      : t.wantsMost;

  return (
    <Card variant="top" tone={moved ? "warn" : "go"} className="zgoal-plan">
      <div data-testid="goal-path-summary" data-state={view.state} className="zgoal-plan-in">
        <CardHead icon="P" suffix={t.planSuffix} link={detail.linkProps(ZIEL_IDS.plan)}>
          {moved ? t.newPlanTitle : t.planTitle}
        </CardHead>
        <span className="k-big" data-testid="goal-plan-monthly">
          {p.euro(view.monthly)}
        </span>
        {line ? <OneLine>{line}</OneLine> : null}
        {chip || reserveChip ? (
          <span className="k-chips zgoal-chips">
            {chip}
            {reserveChip}
          </span>
        ) : null}
        {mp == null && aboveFallback == null && hasGap(nowAmount) ? (
          <>
            <a {...detail.linkProps(ZIEL_IDS.todo)} className="zgoal-ckh">
              <span>{t.todayOnce}</span>
              <span aria-hidden="true">›</span>
            </a>
            <ul className="zgoal-cks" data-testid="path-invest-now">
              <CheckRow label={t.fromReserve} value={p.euro(nowAmount)} />
            </ul>
          </>
        ) : null}
        {mp ? (
          <>
            <a {...detail.linkProps(ZIEL_IDS.todo)} className="zgoal-ckh">
              <span>{t.inMonth(kf.monthName(mp.month))}</span>
              <span>{`${t.doneOfTotal(mp.done_count, mp.total_count)} ›`}</span>
            </a>
            <ul className="zgoal-cks" aria-label={t.stepsList}>
              {mp.depot_target != null && mp.crypto_target != null ? (
                <>
                  <CheckRow
                    label={t.intoFunds}
                    value={p.euro(mp.depot_target)}
                    state={checkState(mp.depot_done, mp.depot_invested)}
                    progress={barFill(mp.depot_invested, mp.depot_target)}
                    sub={t.investProgress(
                      p.euro(mp.depot_invested),
                      p.euro(mp.depot_target),
                      mp.depot_done ? "" : p.euro(mp.depot_remaining),
                    )}
                  />
                  <CheckRow
                    label={t.intoCrypto}
                    value={p.euro(mp.crypto_target)}
                    state={checkState(mp.crypto_done, mp.crypto_invested)}
                    progress={barFill(mp.crypto_invested, mp.crypto_target)}
                    sub={t.investProgress(
                      p.euro(mp.crypto_invested),
                      p.euro(mp.crypto_target),
                      mp.crypto_done ? "" : p.euro(mp.crypto_remaining),
                    )}
                  />
                </>
              ) : (
                <CheckRow
                  label={t.invest}
                  value={p.euro(mp.total_target)}
                  state={checkState(mp.total_done, mp.total_invested)}
                  progress={barFill(mp.total_invested, mp.total_target)}
                  sub={t.investProgress(
                    p.euro(mp.total_invested),
                    p.euro(mp.total_target),
                    mp.total_done ? "" : p.euro(mp.total_remaining),
                  )}
                />
              )}
              {mp.reserve_slice_target != null ? (
                <CheckRow
                  testId="path-invest-now"
                  label={t.fromReserve}
                  value={p.euro(mp.reserve_slice_target)}
                  state={checkState(mp.reserve_slice_done, mp.reserve_slice_invested)}
                  progress={barFill(mp.reserve_slice_invested, mp.reserve_slice_target)}
                  sub={
                    mp.reserve_spread_months != null && mp.reserve_above_total != null
                      ? t.reserveSliceSub(mp.reserve_spread_months, p.euro(mp.reserve_above_total), mp.reserve_slice_done)
                      : undefined
                  }
                  link={detail.linkProps(ZIEL_IDS.above)}
                />
              ) : null}
              {mp.reserve_target != null && mp.reserve_current != null ? (
                <CheckRow
                  label={keep?.within_target === false || !mp.reserve_done ? t.fillReserve : t.keepReserve}
                  value={p.euro(mp.reserve_target)}
                  state={mp.reserve_done ? "done" : "open"}
                  sub={
                    mp.reserve_done
                      ? t.reserveLiveDone(p.euro(mp.reserve_current))
                      : t.reserveLiveOpen(p.euro(mp.reserve_current), p.euro(mp.reserve_missing))
                  }
                />
              ) : null}
              {mp.wants_budget != null && mp.wants_spent != null ? (
                <CheckRow
                  label={wantsLabel}
                  value={p.euro(mp.wants_budget)}
                  state={mp.wants_done ? "done" : "warn"}
                  sub={
                    mp.wants_done
                      ? t.wantsInFrame(p.euro(mp.wants_spent), p.euro(mp.wants_budget))
                      : t.wantsOver(p.euro(mp.wants_spent), p.euro(mp.wants_budget), p.euro(mp.wants_over))
                  }
                />
              ) : null}
            </ul>
          </>
        ) : (
          <>
            <a {...detail.linkProps(ZIEL_IDS.todo)} className="zgoal-ckh">
              <span>{head}</span>
              <span aria-hidden="true">›</span>
            </a>
            <ul className="zgoal-cks" aria-label={t.stepsList}>
              {save?.amount_depot != null && save.amount_crypto != null ? (
                <>
                  <CheckRow label={t.intoFunds} value={p.euro(save.amount_depot)} done={investDone} />
                  <CheckRow label={t.intoCrypto} value={p.euro(save.amount_crypto)} done={investDone} />
                </>
              ) : (
                <CheckRow label={t.invest} value={p.euro(save?.amount ?? view.monthly)} done={investDone} />
              )}
              {aboveFallback != null ? (
                <CheckRow
                  testId="path-invest-now"
                  label={t.fromReserve}
                  value={p.euro(aboveFallback.per_month)}
                  sub={t.reserveSliceSub(aboveFallback.months, p.euro(aboveFallback.to_invest), false)}
                  link={detail.linkProps(ZIEL_IDS.above)}
                />
              ) : null}
              {keep?.amount != null ? (
                <CheckRow label={keep.within_target === false ? t.fillReserve : t.keepReserve} value={p.euro(keep.amount)} done={reserveDone} />
              ) : null}
              {wantsValue != null ? (
                <CheckRow
                  label={wantsLabel}
                  value={p.euro(planWants ? planWants.planned : wantsValue)}
                  done={wantsDone}
                />
              ) : null}
            </ul>
          </>
        )}
        {moved && adopted ? <ReasonLine reasons={adopted.reasons ?? []} more={detail.linkProps(ZIEL_IDS.reasons)} /> : null}
        {path.adoptable && !view.current ? (
          <div className="zgoal-btn">
            <Button onClick={adopt} disabled={adopting}>
              {adopting ? t.adopting : moved || adopted ? t.adoptNew : t.adopt}
            </Button>
          </div>
        ) : null}
        {adoptError}
      </div>
    </Card>
  );
}

type GoalPathReason = components["schemas"]["GoalPathReason"];

/** Frame 9 (§7.27 (a), D377): what moved the plan, one line: the first of the server's reasons
 * (GET /household-goal's `goal_path.adopted.reasons`) and „+ N weitere ›“, which opens the panel
 * listing them all (§7.29 (c), D393). */
function ReasonLine({ reasons, more: link }: { reasons: readonly GoalPathReason[]; more: ReturnType<Detail["linkProps"]> }) {
  const t = useT(goalScreenText);
  const text = useReasonText();
  const [first] = reasons;
  if (!first) return null;
  const more = reasons.length - 1;
  return (
    <p className="k-oneline zgoal-reason" data-testid="goal-plan-reason">
      {text(first)}
      {more > 0 ? (
        <>
          {" · "}
          <a {...link} data-testid="goal-plan-reasons-more">
            {t.moreReasons(more)} ›
          </a>
        </>
      ) : null}
    </p>
  );
}

/** One reason in words (§7.27 (a) 6): every figure is the server's; a one-off's sign only picks
 * its word (Ausgabe or Einnahme) and is dropped. */
export function useReasonText(): (reason: GoalPathReason) => string {
  const t = useT(goalScreenText);
  const e = useT(eventsText);
  const kf = useKitFormat();
  const monthYear = useMonthYear();
  return (first) => {
    const month = monthYear(first.month);
    const item = (): string => {
      const amount = first.amount ?? null;
      if (first.item === "one_off") {
        const label = first.label || (amount && negative(amount) ? t.reasonOneOff : t.reasonRefund);
        return amount ? t.reasonOnce(label, kf.euro(unsigned(amount)), month) : t.reasonFrom(label, month);
      }
      if (first.item === "income_change") return t.reasonMonthly(t.reasonIncome, kf.signedEuro(amount ?? "0"), month);
      const kind = first.event_kind;
      const label =
        first.label ||
        (kind === "parental_leave" ? e.leave : kind === "purchase" ? e.purchase : kind === "pay_change" ? e.payChange : e.newCost);
      if (amount == null) return t.reasonFrom(label, month);
      if (kind === "purchase") return t.reasonOnce(label, kf.euro(amount), month);
      return t.reasonMonthly(label, kind === "pay_change" ? kf.signedEuro(amount) : kf.euro(amount), month);
    };
    let text: string;
    switch (first.kind) {
      case "goal":
        text = t.reasonGoal(kf.euro(first.amount), month);
        break;
      case "rates":
        text = t.reasonRates;
        break;
      case "split":
        text = t.reasonSplit;
        break;
      case "added":
        text = t.reasonAdded(item());
        break;
      case "removed":
        text = t.reasonRemoved(item());
        break;
      case "anlegbar":
        text = t.reasonAnlegbar(kf.euro(first.now_amount), kf.euro(first.then_amount));
        break;
      default:
        text =
          first.now_rate != null && first.then_rate != null && first.now_state === first.then_state
            ? t.reasonReturn(kf.rate(first.now_rate), kf.rate(first.then_rate))
            : t.reasonNeeds;
    }
    return text;
  };
}

/** !, „Erst das Ziel anpassen“ (frames 6, 7): no plan reaches the goal at the household's rates,
 * so the card says the most reached by the goal's year and the ways to a reachable goal: later,
 * smaller, and (Ehrgeizig) the return that would close it. Picking later or smaller sets that
 * goal; „Mehr Rendite“ opens its panel (frame 20). */
function AdjustCard({ goal, detail, view, setGoal, settingGoal, goalError }: GoalScreenProps & { view: PathView }) {
  const t = useT(goalScreenText);
  const p = usePlanFormat();
  const kf = useKitFormat();
  const monthYear = useMonthYear();
  const path = view.path;
  const set = goal.goal!;
  const year = set.due_month.slice(0, 4);
  const why = path.why ?? null;
  const ceiling = p.euro(path.ceiling.ceiling);
  const target = p.euro(goal.target ?? set.target);
  // 33c frames 6, 7: the card is amber in both states; the goal's card carries the word's red.
  const tone: Tone = "warn";
  const now = actionOf(path, "invest_now")?.amount ?? path.above_target ?? null;
  const reserveGoal = set.kind === "reserve_months";
  // the smaller goal: a net-worth goal's value at the due month; a reserve goal's in months
  // (the server's `smaller_months`, served only when it is half a month or more and below)
  const smallerTarget = !why ? null : reserveGoal ? (why.smaller_months ?? null) : why.due_value;
  const moreReturn = view.state === "ambitious" && path.return_needed != null;
  const anyWay = why?.reached != null || smallerTarget != null || moreReturn;
  return (
    <Card variant="top" tone={tone} className="zgoal-adjust">
      <div data-testid="goal-path-summary" data-state={view.state} className="zgoal-plan-in">
        <CardHead icon="!" link={detail.linkProps(view.state === "ambitious" && path.return_needed ? ZIEL_IDS.returnNeeded : ZIEL_IDS.words)}>
          {t.adjustTitle}
        </CardHead>
        <span className="k-big">{why ? p.euro(why.due_value) : ceiling}</span>
        <OneLine>{t.atMost(year, ceiling)}</OneLine>
        {anyWay ? <p className="zgoal-ckh zgoal-ckh-plain">{t.pickWay}</p> : <p className="zgoal-ckh zgoal-ckh-plain">{t.noWay}</p>}
        {anyWay ? null : (
          <div className="zgoal-btn" data-testid="goal-no-way">
            <Button link={detail.linkProps(ZIEL_IDS.form)}>{t.changeGoal}</Button>
          </div>
        )}
        <div className="k-rows zgoal-ways" role="list" aria-label={t.ways} hidden={!anyWay}>
          {why?.reached ? (
            <button
              type="button"
              role="listitem"
              className="k-row k-two zgoal-way"
              disabled={settingGoal}
              onClick={() => setGoal({ due_month: `${why.reached!.slice(0, 4)}-12` })}
            >
              <span className="k-label">
                <span>
                  {t.later}
                  <span className="k-sub">{t.laterSub(target, ceiling)}</span>
                </span>
              </span>
              <span className="k-fig">{monthYear(why.reached)}</span>
              <span className="zgoal-go" aria-hidden="true">
                ›
              </span>
            </button>
          ) : null}
          {smallerTarget != null ? (
            <button
              type="button"
              role="listitem"
              className="k-row k-two zgoal-way"
              disabled={settingGoal}
              onClick={() => setGoal({ target: smallerTarget })}
            >
              <span className="k-label">
                <span>
                  {t.smaller}
                  <span className="k-sub">{t.smallerSub(year, ceiling)}</span>
                </span>
              </span>
              <span className="k-fig">{reserveGoal ? t.smallerMonths(p.short(smallerTarget)) : p.euro(smallerTarget)}</span>
              <span className="zgoal-go" aria-hidden="true">
                ›
              </span>
            </button>
          ) : null}
          {moreReturn ? (
            <a {...detail.linkProps(ZIEL_IDS.returnNeeded)} role="listitem" className="k-row k-two zgoal-way">
              <span className="k-label">
                <span>
                  {t.moreReturn}
                  <span className="k-sub">
                    {view.windows != null && view.reached_windows != null
                      ? t.moreReturnSub(target, year, view.reached_windows, view.windows)
                      : t.moreReturnPlain(target, year)}
                  </span>
                </span>
              </span>
              <span className="k-fig">{kf.rate(path.return_needed)}</span>
              <span className="zgoal-go" aria-hidden="true">
                ›
              </span>
            </a>
          ) : null}
        </div>
        {goalError}
        {hasGap(now) ? (
          <>
            <a {...detail.linkProps(ZIEL_IDS.todo)} className="zgoal-ckh">
              <span>{t.todayOnce}</span>
              <span aria-hidden="true">›</span>
            </a>
            <ul className="zgoal-cks" data-testid="path-invest-now">
              <CheckRow label={t.fromReserve} value={p.euro(now)} />
            </ul>
          </>
        ) : null}
      </div>
    </Card>
  );
}

/** A goal without a path yet (the server sends none, e.g. a saved sum or before the walk): the
 * word's card as the tab drew it before 33c, „Ihr seid auf Kurs“ with what keeps it there, or
 * the month the goal comes without change. */
function NoPathCard({ goal }: { goal: HouseholdGoal }) {
  const g = useT(goalText);
  const p = usePlanFormat();
  const saved = goal.heute;
  const keeps = goal.word === "on_track" && saved != null && hasGap(saved);
  const chosen = goal.choice?.spending ?? null;
  const name = chosen === "wants_only" ? g.wantsOnly : chosen === "all_equal" ? g.allEqual : g.own;
  return (
    <Card variant="top" tone={wordTone(goal.word)} className="zgoal-nopath">
      <CardHead icon="P">{goal.word === "on_track" ? g.onTrackTitle : g.asIsTitle}</CardHead>
      <FigureTiles
        tiles={[
          { key: "today", value: p.euro(goal.value_today), label: g.reserveToday },
          { key: "reached", value: goal.reached ? p.month(goal.reached) : "–", label: g.atGoal },
        ]}
      />
      {keeps ? <OneLine>{g.keepOnTrack(p.euro(saved))}</OneLine> : null}
      {!keeps && chosen ? (
        <OneLine>{goal.reached_with_budget ? g.reachedWithBudget(name, p.month(goal.reached_with_budget)) : g.notReachedWithBudget(name)}</OneLine>
      ) : null}
    </Card>
  );
}

/** ≈, „Wann ihr am Ziel seid“ (frame 1) with a plan that reaches the goal, else „So wie jetzt“
 * (frames 5, 9): the month at the plan or at today's saving, against the goal's month, and the
 * chart of the server's points. */
function WhenCard({ goal, view, detail }: { goal: HouseholdGoal; view: PathView | null; detail: Detail }) {
  const t = useT(goalScreenText);
  const p = usePlanFormat();
  const monthYear = useMonthYear();
  const set = goal.goal!;
  const due = set.due_month;
  const year = due.slice(0, 4);
  const moved = view?.adopted != null && view.followed && view.adopted.moved;
  // §7.24 (b) 1 (D356): the adopted plan, followed and not moved, is what is tracked: its month,
  // monthly amount and return (the server's `tracked`), and nothing at the typed rates
  const tracked = goal.tracked ?? null;
  const withPlan = tracked == null && view != null && !moved && (view.state === "on_track" || view.state === "doable_return" || view.current) && view.path.plan_reached != null;
  // §7.19 (b) 3, 4 (D338): every month names its assumptions. The walk without change counts a
  // saved budget (D321), so with one it is „Mit eurem Budget“; its monthly amount and return are
  // the server's `walk_monthly` and `walk_rate`.
  const budget = goal.choice?.spending != null || goal.reached_with_budget != null;
  const walkMonthly = p.euro(goal.walk_monthly ?? view?.path.anlegbar ?? goal.heute);
  const walkRate = goal.walk_rate != null ? t.atRateShort(p.ratio(goal.walk_rate)) : null;
  const withRate = (text: string) => (walkRate ? `${text} · ${walkRate}` : text);
  let title: string;
  let big: string;
  let line: string;
  let budgetLine: string | null = null;
  if (tracked) {
    title = t.whenTitle;
    big = tracked.month ? monthYear(tracked.month) : t.notWithin;
    if (tracked.month) {
      const n = monthsBetween(tracked.month, due);
      line = n > 0 ? t.withPlanBefore(n, monthYear(due)) : n < 0 ? t.withPlanAfter(-n, monthYear(due)) : t.withPlanAt(monthYear(due));
      line += ` · ${t.trackedAt(p.euro(tracked.monthly))}`;
    } else {
      line = t.trackedAt(p.euro(tracked.monthly));
    }
    if (tracked.rate != null) line += ` · ${t.atRateShort(p.ratio(tracked.rate))}`;
  } else if (withPlan) {
    const reached = view.path.plan_reached!;
    const n = monthsBetween(reached, due);
    title = t.whenTitle;
    big = monthYear(reached);
    line = n > 0 ? t.withPlanBefore(n, monthYear(due)) : n < 0 ? t.withPlanAfter(-n, monthYear(due)) : t.withPlanAt(monthYear(due));
    // the plan's return: the one it needs (step 2, D311) or the typed rates
    const planRate = view.state === "doable_return" && view.rate != null ? view.rate : goal.walk_rate;
    if (planRate != null) line += ` · ${t.atRateShort(p.ratio(planRate))}`;
    // finding 1 of Luis's test (5 Dec 2026): with a saved budget, always its month at the typed
    // rates and what it invests a month, even when it is the plan's month
    if (budget) {
      budgetLine = goal.reached_with_budget
        ? withRate(t.withBudgetAt(monthYear(goal.reached_with_budget), walkMonthly))
        : withRate(t.withBudgetNot(walkMonthly));
    }
  } else if (moved && goal.reached) {
    title = budget ? t.withBudgetTitle : t.asNowTitle;
    big = monthYear(goal.reached);
    line = withRate(t.asNowMoved(walkMonthly, Math.max(0, monthsBetween(due, goal.reached))));
  } else {
    title = budget ? t.withBudgetTitle : t.asNowTitle;
    big = p.euro(goal.projected);
    line = t.asNowLine(year, walkMonthly);
    if (goal.reached && monthsBetween(due, goal.reached) > 0 && goal.target != null) line += ` · ${t.asNowLate(p.euro(goal.target), monthYear(goal.reached))}`;
    line = withRate(line);
  }
  const short = goal.short_at_due;
  return (
    <Card variant="top" tone="up" link={detail.linkProps(ZIEL_IDS.when)} className="zgoal-when">
      <CardHead icon="≈" more>
        {title}
      </CardHead>
      <span className="k-big" data-testid="goal-when">
        {big}
      </span>
      <OneLine>{line}</OneLine>
      {budgetLine ? (
        <span className="k-one zgoal-budget-line" data-testid="goal-when-budget">
          {budgetLine}
        </span>
      ) : null}
      <GoalChart goal={goal} />
      {!tracked && !withPlan && !moved && short != null ? (
        <FigureTiles
          tiles={[
            { key: "short", value: p.euro(short), label: t.missingAt(year) },
            { key: "reached", value: goal.reached ? monthYear(goal.reached) : t.notWithin, label: t.atGoal },
          ]}
        />
      ) : null}
    </Card>
  );
}

const CH = { left: 8, right: 312, top: 16, bottom: 92 };

/** The chart: the target as a dashed line, the walk without change and, while it closes, the
 * route's walk (the server's points `path`), the first, a middle and the last year under it.
 * Coordinates only: every value drawn is the server's. */
function GoalChart({ goal }: { goal: HouseholdGoal }) {
  const t = useT(goalScreenText);
  const p = usePlanFormat();
  // §7.24 (b) 1 (D356): with the adopted plan tracked, its walk only, no line at the typed rates
  const tracked = goal.tracked ?? null;
  const points: { month: string; as_is: string; balanced?: string | null }[] = tracked
    ? (tracked.points ?? []).map((point) => ({ month: point.month, as_is: point.value }))
    : (goal.path ?? []);
  if (points.length < 2 || goal.target == null) return null;
  const target = Number(goal.target);
  const values = points.flatMap((point) => [Number(point.as_is), ...(point.balanced != null ? [Number(point.balanced)] : [])]);
  const low = Math.min(...values);
  const high = Math.max(target, ...values);
  const span = high - low || 1;
  const x = (i: number) => CH.left + (i * (CH.right - CH.left)) / (points.length - 1);
  const y = (value: number) => CH.bottom - ((value - low) / span) * (CH.bottom - CH.top);
  const line = (pick: (i: number) => string | null | undefined) =>
    points
      .map((_, i) => {
        const v = pick(i);
        return v != null ? `${x(i).toFixed(1)},${y(Number(v)).toFixed(1)}` : null;
      })
      .filter((s): s is string => s !== null)
      .join(" ");
  const asIs = line((i) => points[i]!.as_is);
  const route = line((i) => points[i]!.balanced);
  const last = points.length - 1;
  const mid = Math.floor(last / 2);
  const year = (i: number) => points[i]!.month.slice(0, 4);
  return (
    <figure className="zgoal-chart">
      <svg viewBox="0 0 320 112" role="img" aria-label={t.chartLabel(goal.goal?.due_month.slice(0, 4) ?? "")}>
        <line x1={CH.left} y1={y(target)} x2={CH.right} y2={y(target)} className="zgoal-ch-target" />
        <text x={CH.left + 2} y={Math.max(10, y(target) - 5)} className="zgoal-ch-label">
          {t.chartGoal(p.euro(goal.target))}
        </text>
        <polyline points={asIs} className="zgoal-ch-asis" />
        {route.split(" ").length >= 2 ? <polyline points={route} className="zgoal-ch-route" /> : null}
        <circle cx={x(last)} cy={y(Number(points[last]!.as_is))} r="3.5" className="zgoal-ch-dot" />
        <text x={CH.left} y={108} className="zgoal-ch-year">
          {year(0)}
        </text>
        {mid > 0 && mid < last ? (
          <text x={x(mid)} y={108} className="zgoal-ch-year" textAnchor="middle">
            {year(mid)}
          </text>
        ) : null}
        <text x={CH.right} y={108} className="zgoal-ch-year" textAnchor="end">
          {year(last)}
        </text>
      </svg>
      <figcaption className="zgoal-legend">
        <span>
          <i className="zgoal-lg-asis" aria-hidden="true" />
          {tracked ? t.legendRoute : t.legendAsNowPlain}
        </span>
        {route.split(" ").length >= 2 ? (
          <span>
            <i className="zgoal-lg-route" aria-hidden="true" />
            {t.legendRoute}
          </span>
        ) : null}
      </figcaption>
    </figure>
  );
}

/** ↗, „Vermögen gegen den Pfad“ (frame 8): the last month-end's net worth against the plan's
 * path, behind it by the server's gap. */
function PathVsCard({ extras, detail }: GoalScreenProps & { view: PathView }) {
  const t = useT(goalScreenText);
  const p = usePlanFormat();
  const dayYear = useDayYear();
  const row = lastRow(extras);
  if (!row || row.path_net_worth == null) return null;
  const gap = row.net_worth_gap;
  const behind = hasGap(gap);
  // GET /household-goal/details signs the gap, so the card can say „+346 € über dem Pfad“
  const signed = (extras.details?.path_gaps ?? []).find((g) => g.month_end === row.month_end)?.gap ?? null;
  const above = !behind && signed != null && isPositive(signed);
  return (
    <Card variant="top" tone={behind ? "warn" : "up"} link={detail.linkProps(ZIEL_IDS.path)} className="zgoal-pathvs">
      <CardHead icon="↗" more>
        {t.pathTitle}
      </CardHead>
      <span className="k-big">{behind ? `−${p.euro(gap)}` : above ? `+${p.euro(signed)}` : t.onPathWord}</span>
      <OneLine>{t.atDay(behind ? t.belowPath : above ? t.abovePath : t.onPath, dayYear(row.month_end))}</OneLine>
      <FigureTiles
        tiles={[
          { key: "nw", value: p.euro(row.net_worth), label: t.yourNetWorth },
          { key: "path", value: p.euro(row.path_net_worth), label: t.pathOfPlan },
        ]}
      />
    </Card>
  );
}

/** 1×, the one-offs planned in Durchspielen (frame 2's card, its planned part): their sum and
 * how many; the panel lists them. */
function OneOffsCard({ extras, detail }: { extras: GoalExtras; detail: Detail }) {
  const t = useT(goalScreenText);
  const p = usePlanFormat();
  const d = extras.details;
  const n = (d?.one_offs ?? []).length;
  const w = d?.without_one_offs ?? null;
  if (w) {
    // 33c frame 2: how much later this year's one-offs bring the goal
    const later = w.reached && w.reached_without ? monthsBetween(w.reached_without, w.reached) : null;
    return (
      <Card variant="top" tone="co" link={detail.linkProps(ZIEL_IDS.oneOffs)} className="zgoal-oneoffs">
        <CardHead icon="1×" more>
          {t.oneOffsGoalTitle}
        </CardHead>
        <span className="k-big">{t.oneOffsLater(later, w.reached_without != null)}</span>
        <OneLine>{t.oneOffsYear(w.year, p.euro(w.added_back))}</OneLine>
      </Card>
    );
  }
  if (!d || n === 0 || d.one_offs_total == null) return null;
  return (
    <Card variant="top" tone="co" link={detail.linkProps(ZIEL_IDS.oneOffs)} className="zgoal-oneoffs">
      <CardHead icon="1×" more>
        {t.oneOffsTitle}
      </CardHead>
      <span className="k-big">{p.euro(d.one_offs_total)}</span>
      <OneLine>{t.oneOffsCount(n)}</OneLine>
    </Card>
  );
}

/** %, „Eure Annahmen“ (frames 2, 10): the typed mix's return, each rate as a chip, and a property
 * without a scenario with the button that creates one. */
function AssumptionsCard({ goal, view, extras, detail }: { goal: HouseholdGoal; view: PathView | null; extras: GoalExtras; detail: Detail }) {
  const t = useT(goalScreenText);
  const pp = useT(planPageText);
  const kf = useKitFormat();
  const a = extras.plan?.assumptions ?? null;
  const typed = view?.path.typed_rate ?? null;
  const missing = goal.assumptions ?? [];
  if (!a && typed == null && missing.length === 0) return null;
  const chips: { key: string; text: string; tone: Tone }[] = [];
  if (a?.rates.depot != null) chips.push({ key: "depot", text: `${t.funds} ${kf.rate(a.rates.depot)}`, tone: "kf" });
  if (a?.rates.crypto != null) chips.push({ key: "crypto", text: `${t.crypto} ${kf.rate(a.rates.crypto)}`, tone: "cw" });
  if (a?.rates.reserve != null) chips.push({ key: "reserve", text: `${t.reserve} ${kf.rate(a.rates.reserve)}`, tone: "up" });
  for (const property of a?.properties ?? [])
    if (property.value_change != null) {
      const rate = kf.rate(property.value_change);
      chips.push({ key: property.key, text: `${pp.propertyKind(property.kind)} ${rate.startsWith("-") ? rate : `+${rate}`}`, tone: "cmo" });
    }
  return (
    <Card variant="top" tone="accent" className="zgoal-assumptions" label={t.assumptionsTitle}>
      <CardHead icon="%" link={detail.linkProps(ZIEL_IDS.assumptions)}>
        {t.assumptionsTitle}
      </CardHead>
      <span className="k-big">{typed != null ? t.perYear(kf.rate(typed)) : t.noRates}</span>
      {typed != null ? <OneLine>{t.assumptionsLine}</OneLine> : null}
      {chips.length > 0 ? (
        <span className="k-chips zgoal-rate-chips">
          {chips.map((chip) => (
            <Chip key={chip.key} tone={chip.tone}>
              {chip.text}
            </Chip>
          ))}
        </span>
      ) : null}
      {missing.map((item) => (
        <div key={item.href} className="zgoal-missing">
          <p className="zgoal-missing-line">
            <span>{item.text}</span> <Chip tone="warn">{t.assumption}</Chip>
          </p>
          <Button secondary link={{ href: item.href }}>
            {item.action}
          </Button>
        </div>
      ))}
    </Card>
  );
}

/** One risk's delay as the card and the panel write it: „+6 Mon.“, „erst Mai 2034“ or nothing. */
export function useDelayText(): (risk: { available: boolean; delay_months?: number | null; not_until?: string | null }) => string {
  const t = useT(goalScreenText);
  const monthYear = useMonthYear();
  return (risk) => {
    if (!risk.available) return t.unavailable;
    if (risk.not_until) return t.notUntil(monthYear(risk.not_until));
    if (risk.delay_months != null) return t.plusMonths(risk.delay_months);
    return t.unavailable;
  };
}

/** ↘, „Wenn es schlechter läuft“ (frame 2): three risks, each as how much later the goal comes. */
function RisksCard({ risks, detail }: { risks: NonNullable<PlanPage["risks"]>; detail: Detail }) {
  const t = useT(goalScreenText);
  const kf = useKitFormat();
  const delay = useDelayText();
  const most = largestDelay(risks);
  const weak = risks.weak_markets;
  const weakRate = weak.rates?.depot ?? weak.rates?.crypto ?? null;
  return (
    <Card variant="top" tone="warn" link={detail.linkProps(ZIEL_IDS.risks)} className="zgoal-risks">
      <CardHead icon="↘" more>
        {t.risksTitle}
      </CardHead>
      <span className="k-big">{most != null && most > 0 ? t.upTo(most) : t.noDelay}</span>
      <RowList>
        {weak.available ? <FigureRow label={weakRate != null ? t.weak(kf.rate(weakRate)) : t.weakPlain} figure={delay(weak)} /> : null}
        {risks.income_gap.available ? <FigureRow label={t.incomeGap(risks.income_gap.months)} figure={delay(risks.income_gap)} /> : null}
        <FigureRow label={risks.repair.available && risks.repair.amount ? t.repair(kf.euro(risks.repair.amount)) : t.repairPlain} figure={delay(risks.repair)} />
      </RowList>
    </Card>
  );
}

/** The form's one info line (frame 14): what the goal's year reaches at today's saving and, when
 * the server sends it, the most that fits; so a goal is set knowing both. */
export function GoalFormInfo({ goal, view }: { goal: HouseholdGoal; view: PathView | null }) {
  const t = useT(goalScreenText);
  const p = usePlanFormat();
  const monthYear = useMonthYear();
  const due = goal.goal?.due_month ?? null;
  // §7.24 (b) 1 (D356): with the adopted plan tracked, its amount and its value at the due month
  const tracked = goal.tracked ?? null;
  if (due && tracked?.due_value != null) return <>{t.orientPlan(p.euro(tracked.monthly), monthYear(due), p.euro(tracked.due_value))}</>;
  if (!due || tracked || goal.heute == null || goal.projected == null) return null;
  const why = view?.path.why ?? null;
  return (
    <>
      {t.orient(p.euro(goal.heute), monthYear(due), p.euro(goal.projected))}
      {why && view ? t.orientMost(p.euro(view.path.ceiling.ceiling), p.euro(why.due_value)) : null}
    </>
  );
}
