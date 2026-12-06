"use client";

// Haushalt › Reserve (phase 10 §7.14, mockup 33d version 5): the reserve against its target as
// the main card, the accounts that count, the monthly buffer, and either the ways to the target
// (below it) or one slim link to Ziel (above it). Every euro is the server's (D269); the display
// decisions sit in reserveView.ts. The side panels and both forms are in householdReservePanels.

import { useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";

import type { components } from "@/api/types";
import { useT } from "@/i18n";
import { planning } from "@/i18n/planning";
import { reserveText } from "@/i18n/reserve";
import { HOUSEHOLD_GOAL, RESERVE_DETAIL, reserveOldHashTarget } from "@/lib/planningRoutes";

import { DetailLayout, useDetail, type Detail } from "./DetailPanel";
import { useHouseholdEvents } from "./householdEvents";
import { EVENT_ZIEL_IDS, LeaveMonthCard, SetAsideCard, ToInvestCard } from "./householdEventsViews";
import { todayIso } from "./format";
import {
  DirtyNotice,
  type PlanData,
  PlannedChanges,
  planName,
  PlanTodos,
  type PlanReady,
  surplusRow,
  TooFewMonths,
  unsigned,
  usePlan,
} from "./householdPlan";
import { ReservePanels } from "./householdReservePanels";
import {
  Bar,
  Button,
  Card,
  CardHead,
  Chip,
  Column,
  Columns,
  Dot,
  FigureRow,
  Fold,
  LinkRow,
  OneLine,
  RowList,
  TodoList,
  TodoRow,
  type Tone,
  useKitFormat,
} from "./kit";
import { usePlanFormat } from "./planFormat";
import { barFill, foldRows, isNegative, isPositive, orderPaths, pausedKey, reserveLevel, type ReserveLevel, staleTodos, weeksOld } from "./reserveView";
import { Loading } from "./ui";

import "./householdReserve.css";

type Reserve = components["schemas"]["Reserve"];
type Path = components["schemas"]["Path"];

/** The main card's edge: green while the target is met or passed, amber when money is missing
 * or a counted balance is old, the app's green before any account is chosen (33d v5 frames 1–5). */
function edgeTone(level: ReserveLevel, stale: boolean): Tone {
  if (level === "none") return "accent";
  if (level === "below" || stale) return "warn";
  return "up";
}

/** "6.0" → de „6,0“, en "6.0": the reserve's months with their one decimal, as the mockup writes
 * them (the plan format's `short` drops a trailing ",0"). */
export function oneDecimal(value: string | null | undefined, locale: string): string {
  if (value == null || value === "") return "–";
  const [int = "0", frac = "0"] = value.split(".");
  const text = `${int}.${(frac + "0").slice(0, 1)}`;
  return locale === "de" ? text.replace(".", ",") : text;
}

export function HouseholdReserveTab() {
  const { state, ready, panel: planPanel } = usePlan();
  const detail = useDetail(RESERVE_DETAIL);
  const router = useRouter();

  // The anchors and card panels of the tab before 33d v5 (`#reserve-ziel`, `#puffer`,
  // `#d-reservekarte-…`) open the panel that holds them now.
  useEffect(() => {
    const follow = () => {
      const target = reserveOldHashTarget(window.location.hash);
      if (!target) return;
      const [path] = target.split("#", 1);
      if (path === window.location.pathname + window.location.search) {
        window.location.replace(target);
      } else {
        router.replace(target, { scroll: false });
      }
    };
    follow();
    window.addEventListener("hashchange", follow);
    return () => window.removeEventListener("hashchange", follow);
  }, [router]);

  const reservePanel = ready && detail.id ? <ReservePanels id={detail.id} ready={ready} detail={detail} /> : null;
  return (
    <DetailLayout panel={reservePanel ?? planPanel}>
      <Loading state={state}>
        {(loaded) =>
          ready ? (
            <div className="stack planning" key={ready.epoch}>
              <ReserveScreen ready={ready} detail={detail} />
            </div>
          ) : (
            <TooFewMonths data={loaded} onChanged={state.reload} />
          )
        }
      </Loading>
    </DetailLayout>
  );
}

function ReserveScreen({ ready, detail }: { ready: PlanReady; detail: Detail }) {
  const t = useT(planning);
  const { shown, onChanged } = ready;
  const plan = shown.plan;
  const reserve = plan.reserve ?? null;
  const todos = (plan.todos ?? []).filter((todo) => todo.code !== "rate_missing" && todo.code !== "balance_stale");
  const level: ReserveLevel = reserve ? reserveLevel(reserve, plan.above_target) : "none";
  // §7.25 (h), 33d v6 frame 14: the money set aside for the planned events lies beside the
  // reserve; the main card reads the reserve without it (GET /household-events, the server's)
  const events = useHouseholdEvents(ready.data.plan);
  const aside = events && Number(events.set_aside_now ?? "0") > 0 ? events : null;
  const toInvest = events?.above && Number(events.above.to_invest) > 0 && (events.events ?? []).length > 0 ? events : null;
  return (
    <>
      <PlannedChanges levers={ready.data.plan.levers} />
      <PlanTodos todos={todos} onChanged={onChanged} />
      <DirtyNotice text={t.dirtyNotice} />
      {/* 33d v5 frame 13: the reserve, the ways or the link to Ziel, and the buffer on the left,
          the accounts on the right; on the phone one column in the order of frames 1–4. Before
          any account (frame 5) the main card alone. */}
      <div className="reserve-cols">
        <Columns>
          <Column>
            <ReserveMainCard reserve={reserve} level={level} detail={detail} amount={aside?.reserve_without_set_aside ?? null} />
            {aside ? <SetAsideCard view={aside} link={{ href: `${HOUSEHOLD_GOAL}#d-ziel-${EVENT_ZIEL_IDS.prepare}` }} /> : null}
            {level === "below" ? <WaysCard data={shown} detail={detail} /> : null}
            {level === "above" ? toInvest ? <ToInvestCard view={toInvest} /> : <AboveCard above={plan.above_target} /> : null}
            {events ? <LeaveMonthCard view={events} /> : null}
            {level !== "none" ? <BufferCard data={shown} detail={detail} /> : null}
          </Column>
          {level !== "none" && reserve ? (
            <Column>
              <CountsCard data={shown} reserve={reserve} detail={detail} />
            </Column>
          ) : null}
        </Columns>
      </div>
    </>
  );
}

/** R, „Eure Reserve“ (frames 1–5): the reserve, its state against the target as chips, the bar,
 * its months of needs against the target's; before any account is chosen, the target and the
 * button that opens the accounts' panel. */
function ReserveMainCard({
  reserve,
  level,
  detail,
  amount,
}: {
  reserve: Reserve | null;
  level: ReserveLevel;
  detail: Detail;
  /** §7.25: the reserve without the money set aside for events (the server's), when any is. */
  amount?: string | null;
}) {
  const r = useT(reserveText);
  const f = usePlanFormat();
  const stale = reserve ? staleTodos(reserve).length > 0 : false;
  const tone = edgeTone(level, stale);
  if (!reserve || level === "none") {
    return (
      <Card variant="top" tone={tone} className="k-maincard reserve-main" label={r.reserveTitle}>
        <CardHead icon="R">{r.reserveTitle}</CardHead>
        <span className="k-big2">{r.noAccounts}</span>
        <OneLine>
          {r.noAccountsLine}
          <br />
          {r.noAccountsTarget(f.short(reserve?.target_months ?? "6"), f.euro(reserve?.target))}
        </OneLine>
        <div className="reserve-setup">
          <Button link={detail.linkProps("konten")}>{r.chooseAccounts}</Button>
        </div>
      </Card>
    );
  }
  let state: ReactNode;
  if (stale) state = <Chip tone="warn">{r.checkStand}</Chip>;
  else if (level === "below") state = <Chip tone="warn">{r.missing(f.euro(reserve.gap))}</Chip>;
  else if (level === "above") state = <Chip tone="up">{r.above}</Chip>;
  else state = <Chip tone="up">{r.reached}</Chip>;
  return (
    <Card variant="top" tone={tone} link={detail.linkProps("reserve")} className="k-maincard reserve-main">
      <CardHead icon="R" more>
        {r.reserveTitle}
      </CardHead>
      <span className="k-xl" data-testid="reserve-amount">
        {f.euro(amount ?? reserve.amount)}
      </span>
      <span className="k-chips k-main-chips">
        {state}
        <Chip nb>{r.ofTarget(f.euro(reserve.target))}</Chip>
      </span>
      <span className="reserve-bar">
        <Bar tone={tone} fill={barFill(reserve.amount, reserve.target)} />
      </span>
      <span className="k-foot">
        <span>{r.monthsOfNeeds(oneDecimal(reserve.months, f.locale))}</span>
        <span>{r.targetMonths(f.short(reserve.target_months))}</span>
      </span>
    </Card>
  );
}

/** A reserve account's name, from the accounts read with the plan. */
export function accountLabel(data: PlanData, id: string): string {
  return data.accounts.find((account) => account.id === id)?.label ?? id;
}

/** The accounts the reserve counts, largest balance first and a card's debt last, as 33d v5
 * lists them on the card and in the panel (the order only; every figure is the server's). */
export function countedAccounts(reserve: Reserve): NonNullable<Reserve["accounts"]> {
  return (reserve.accounts ?? [])
    .filter((account) => account.origin !== "removed")
    .sort((a, b) => Number(b.balance) - Number(a.balance));
}

/** A balance as 33d v5 writes it: a debt with the minus sign U+2212 („−480 €“, frames 1, 7),
 * anything else without a sign. Reserve's own: the shared formatter keeps its hyphen. */
export function balanceText(f: { euro: (v: string) => string }, value: string): string {
  return isNegative(value) ? f.euro(value).replace("-", "\u2212") : f.euro(value);
}

/** K, „Was zählt“ (frames 1, 3, 4): the counted accounts with their balances, the reserve's
 * interest at the typed rate, an old balance flagged with the statement that updates it (a
 * flagged row never folds), and whether a depot counts. The head opens the accounts' panel. */
function CountsCard({ data, reserve, detail }: { data: PlanData; reserve: Reserve; detail: Detail }) {
  const r = useT(reserveText);
  const f = usePlanFormat();
  const kf = useKitFormat();
  const plan = data.plan;
  const counted = countedAccounts(reserve);
  const stale = staleTodos(reserve);
  const staleIds = new Set(stale.map((todo) => todo.accountId));
  const { shown, folded } = foldRows(counted, (account) => staleIds.has(account.account_id));
  const rate = plan.levers.value_change?.reserve ?? null;
  const interest = plan.reserve_interest ?? null;
  const depotCounted = counted.some((account) => account.kind === "depot");
  const depotExists = depotCounted || (plan.reserve_candidates ?? []).some((account) => account.kind === "depot");
  const today = todayIso();
  // Money sent to an account after its newest statement (phase 6 D292 (3)): the row shows the
  // statement balance and the money on its way under it, as Konten does (Luis, 3 Dec 2026).
  const transit = new Map((plan.reserve_in_transit ?? []).map((part) => [part.account_id, part]));
  const row = (account: (typeof counted)[number]) => {
    const moving = transit.get(account.account_id);
    return (
      <FigureRow
        key={account.account_id}
        lead={<Dot tone={account.kind === "credit_card" ? "co" : "cs"} />}
        label={
          <>
            {accountLabel(data, account.account_id)}
            {staleIds.has(account.account_id) ? (
              <>
                {" "}
                <Chip tone="warn">{r.standChip(kf.shortDay(account.as_of))}</Chip>
              </>
            ) : null}
          </>
        }
        figure={balanceText(f, moving ? moving.statement : account.balance)}
        figureSub={moving ? r.inTransitSub(f.euro(moving.in_transit)) : undefined}
      />
    );
  };
  return (
    <Card variant="top" tone="cs" className="reserve-counts" label={r.countsTitle}>
      <CardHead icon="K" link={detail.linkProps("konten")}>
        {r.countsTitle}
      </CardHead>
      <span className="k-big2">{r.accountsCount(counted.length)}</span>
      <OneLine>
        {rate == null
          ? r.noInterestLine
          : interest != null
            ? r.interestLine(kf.rate(rate), f.euro(interest))
            : r.rateOnlyLine(kf.rate(rate))}
      </OneLine>
      <Fold
        openLabel={r.allAccounts(counted.length)}
        closeLabel={r.fewer}
        more={folded.length > 0 ? <RowList label={r.accountsList}>{folded.map(row)}</RowList> : undefined}
      >
        <RowList label={r.accountsList}>{shown.map(row)}</RowList>
      </Fold>
      {stale.length > 0 ? (
        <TodoList>
          {stale.map((todo) => {
            const account = counted.find((a) => a.account_id === todo.accountId);
            const name = todo.accountId ? accountLabel(data, todo.accountId) : "";
            return (
              <TodoRow
                key={todo.href}
                title={r.staleTitle(name, account ? weeksOld(account.as_of, today) : 0)}
                sub={r.staleSub}
                action={
                  <Button secondary link={{ href: todo.href }}>
                    {account?.kind === "credit_card" ? r.uploadCardStatement : r.uploadStatement}
                  </Button>
                }
              />
            );
          })}
        </TodoList>
      ) : null}
      {depotExists ? <p className="k-one reserve-depot">{depotCounted ? r.depotCounts : r.depotNot}</p> : null}
    </Card>
  );
}

/** P, „Puffer“ (frames 1, 3, 4): what is kept back each month before Monat counts anything as
 * free to invest, the server's figure; the card opens „Puffer ändern“. */
function BufferCard({ data, detail }: { data: PlanData; detail: Detail }) {
  const r = useT(reserveText);
  const f = usePlanFormat();
  const buffer = surplusRow(data.plan, "buffer")?.amount ?? null;
  return (
    <Card variant="top" tone="accent" link={detail.linkProps("puffer")} className="reserve-buffer">
      <CardHead icon="P" aside={r.bufferChange} more>
        {r.bufferTitle}
      </CardHead>
      <span className="k-big2" data-testid="reserve-buffer">
        {buffer != null ? f.euro(unsigned(buffer)) : "–"}
      </span>
      <OneLine>{r.bufferLine}</OneLine>
    </Card>
  );
}

/** ↗, above the target (frame 3): one slim card to Ziel, where the money above the target has
 * its one home; its title states the amount above the target as a fact (the server's
 * `above_target`), never as an amount to invest. */
function AboveCard({ above }: { above: string | null | undefined }) {
  const r = useT(reserveText);
  const f = usePlanFormat();
  return (
    <Card variant="top" tone="up" link={{ href: HOUSEHOLD_GOAL }} className="reserve-above">
      <CardHead icon="↗" aside={r.aboveGoal} more>
        {above != null ? r.aboveTitle(f.euro(above)) : r.aboveCardTitle}
      </CardHead>
      <OneLine>{r.aboveLine}</OneLine>
    </Card>
  );
}

/** A way's name (frame 2): carry on, one plan paused (named in `own_use` only, §10), or all. */
export function wayName(path: Path, data: PlanData, r: ReturnType<typeof useReserveText>, t: ReturnType<typeof usePlanningText>): string {
  if (path.key === "as_is") return r.wayAsIs;
  if (path.key === "reserve_first") return r.wayAll;
  const key = pausedKey(path.key);
  if (data.mode === "generic" || !key) return r.wayOnePaused;
  const plan = (data.plan.plans ?? []).find((p) => p.key === key);
  return r.wayPaused(planName(plan, data.accounts, t));
}

function useReserveText() {
  return useT(reserveText);
}

function usePlanningText() {
  return useT(planning);
}

/** "2027-09" → „Sep. 2027“, the way's month as the mockup writes it. */
export function useMonthYear(): (month: string) => string {
  const kf = useKitFormat();
  return (month) => `${kf.shortMonth(month)} ${month.slice(0, 4)}`;
}

/** When a way fills the reserve, or why it does not: the server's month, else used up or not
 * within the plan's horizon. */
export function wayWhen(path: Path, horizonMonths: number, r: ReturnType<typeof useReserveText>, monthYear: (m: string) => string): string {
  if (path.reached) return monthYear(path.reached);
  if (path.used_up) return r.wayUsedUp(monthYear(path.used_up));
  return r.wayNotIn(Math.max(1, Math.round(horizonMonths / 12)));
}

/** W, „Wege zum Reserve-Ziel“ (frame 2), only while money is missing: each way with the month
 * it is full and what it moves into the reserve each month; none marked better. */
function WaysCard({ data, detail }: { data: PlanData; detail: Detail }) {
  const r = useReserveText();
  const t = usePlanningText();
  const f = usePlanFormat();
  const monthYear = useMonthYear();
  const plan = data.plan;
  const paths = orderPaths(plan.paths ?? []);
  const horizon = plan.levers.horizon_months ?? 60;
  const { shown, folded } = foldRows(paths);
  const row = (path: Path) => (
    <LinkRow
      key={path.key}
      link={{ ...detail.linkProps("wege"), ...({ "data-path": path.key } as Record<string, string>) }}
      label={wayName(path, data, r, t)}
      sub={isPositive(path.to_reserve_first_month) ? r.wayPerMonth(f.euro(path.to_reserve_first_month)) : r.wayNothing}
      figure={wayWhen(path, horizon, r, monthYear)}
    />
  );
  return (
    <Card variant="top" tone="warn" className="reserve-ways" label={r.waysTitle}>
      <CardHead icon="W" link={detail.linkProps("wege")}>
        {r.waysTitle}
      </CardHead>
      <span className="k-big2">{r.waysCount(paths.length)}</span>
      <OneLine>{r.waysLine(f.euro(plan.reserve?.gap))}</OneLine>
      <Fold openLabel={r.allWays(paths.length)} closeLabel={r.fewer} more={folded.length > 0 ? <RowList>{folded.map(row)}</RowList> : undefined}>
        <RowList>{shown.map(row)}</RowList>
      </Fold>
    </Card>
  );
}
