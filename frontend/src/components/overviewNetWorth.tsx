"use client";

// Übersicht's net worth (phase 10 §7.14, mockups 33h v2 and 34): the main card „Nettovermögen“
// (34 B2b: the number, the last month-end's change and the change since the first month-end as
// two chips, the goal year's figure, the stand date), its panel in three steps (what you have,
// the month-ends so far, the years ahead toward the goal as rows with a bar, 34 A3) and a
// month-end's own panel (the month before + saved + the value change of the investments = the
// month-end, then where the value change came from per kind). Built from the card kit
// (components/kit). Every euro figure is the server's (D269): GET /net-worth/overview's total,
// GET /net-worth/parts' parts and per-kind changes, GET /health's month-end series and GET
// /household-goal's „So wie jetzt“ path and target; the browser only picks rows, formats them
// and divides two of them for a bar's width.
import { type ReactNode, useCallback, useState } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import {
  Button,
  Calc,
  type CalcLine,
  Chip,
  FigureRow,
  Fn,
  type Footnote,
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
  TodoList,
  TodoRow,
  type KitFormat,
  type ChartLabel,
  useKitFormat,
} from "@/components/kit";
import { type Detail, useChildLink } from "@/components/DetailPanel";
import type { Health, HouseholdPlan } from "@/components/healthShared";
import type { HouseholdGoal } from "@/components/householdGoal";
import { Loading } from "@/components/ui";
import { useLoad, type Loaded } from "@/components/useLoad";
import { useT } from "@/i18n";
import { overviewNetWorth as catalogue } from "@/i18n/overviewNetWorth";
import { HOUSEHOLD_PLAY } from "@/lib/planningRoutes";

type NetWorth = components["schemas"]["NetWorth"];
type ClosedMonth = components["schemas"]["ClosedMonth"];
type NetWorthParts = components["schemas"]["NetWorthParts"];
type NetWorthPoint = components["schemas"]["NetWorthPoint"];
type NetWorthMonthKinds = components["schemas"]["NetWorthMonthKinds"];
type GoalPoint = components["schemas"]["GoalPoint"];
type T = (typeof catalogue)["de"];

/** The tile id of the net worth card and its panel (Übersicht's detail kind „kachel“). */
export const NET_WORTH_ID = "nettovermoegen";

const MONTH_PREFIX = "monat-";
const MONTH_ID = /^monat-(\d{4}-\d{2}-\d{2})$/;

/** A month-end's panel id: „monat-2026-10-31“. */
export function netWorthMonthId(monthEnd: string): string {
  return `${MONTH_PREFIX}${monthEnd.slice(0, 10)}`;
}

/** A plain boolean, not a type guard: a month id is a string like any tile id, so a guard's
 * false branch would narrow a string to never. */
export function isNetWorthMonthId(id: string | null): boolean {
  return id !== null && MONTH_ID.test(id);
}

/** Today's net worth as its parts (GET /net-worth/parts); Übersicht's „Eure Anlagen“ reads its
 * `assets_total`. */
export const loadParts = (): Promise<NetWorthParts> => ok(api.GET("/api/net-worth/parts"));

/** The household plan's levers for the rates of step 3, read when the panel opens (Übersicht no
 * longer reads the plan on its load, §7.14). */
const loadPlan = (): Promise<HouseholdPlan> => ok(api.GET("/api/household-plan"));

/** The stored month-ends of GET /health's series (a gap has no total), oldest first. */
function monthEnds(health: Health | undefined): (NetWorthPoint & { total: string })[] {
  return (health?.series ?? [])
    .filter((p): p is NetWorthPoint & { total: string } => p.total != null)
    .slice()
    .sort((a, b) => (a.month_end < b.month_end ? -1 : a.month_end > b.month_end ? 1 : 0));
}

const negative = (value: string) => value.trim().startsWith("-");
const absolute = (value: string) => value.trim().replace(/^-/, "");
const isZero = (value: string) => /^-?0+(\.0+)?$/.test(value.trim());

/** A calculation row adding a signed server figure: „+ 1.250 €“ or „− 300 €“. */
function added(label: CalcLine["label"], value: string, kf: KitFormat, key: string): CalcLine {
  return { op: negative(value) ? "−" : "+", label, value: kf.euro(absolute(value)), key };
}

/** „Oktober 2026“ */
function monthYear(kf: KitFormat, monthEnd: string): string {
  return `${kf.monthName(monthEnd)} ${monthEnd.slice(0, 4)}`;
}

/** The net worth's goal while it is a net worth goal, else null (no foot line, no step 3). */
function netWorthGoal(goal: HouseholdGoal | undefined): HouseholdGoal | null {
  return goal?.goal?.kind === "net_worth" ? goal : null;
}

/** Mockup 34's coins, the net worth card's icon. */
function CoinsIcon() {
  return (
    <svg
      width="16"
      height="16"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <ellipse cx="12" cy="6" rx="7" ry="3" />
      <path d="M5 6v6c0 1.7 3.1 3 7 3s7-1.3 7-3V6" />
      <path d="M5 12v6c0 1.7 3.1 3 7 3s7-1.3 7-3v-6" />
    </svg>
  );
}

/** „März“, or „Aug. 2025“ when the first month-end lies in an earlier year than the newest one
 * (the chip „seit …“ would be ambiguous without it). */
function sinceMonth(kf: KitFormat, from: string, to: string): string {
  const month = kf.shortMonth(from);
  return from.slice(0, 4) === to.slice(0, 4) ? month : `${month} ${from.slice(0, 4)}`;
}

/** The change chips of the main card and of the panel's head (rule 9): the last month's change
 * and the change since the first month-end, both served by GET /health. */
function changeChips(health: Loaded<Health>, t: T, kf: KitFormat): ReactNode[] {
  const last = monthEnds(health.data).at(-1);
  const change = last?.change ?? null;
  const since = health.data?.net_worth_since ?? null;
  const chips: ReactNode[] = [];
  if (change != null && last) {
    chips.push(
      <Chip key="month" wide tone={negative(change) ? "down" : "up"}>
        {t.changeIn(kf.signedEuro(change), kf.shortMonth(last.month_end))}
      </Chip>,
    );
  }
  if (since) {
    chips.push(
      <Chip key="since" wide tone={negative(since.change) ? "down" : "up"}>
        {t.changeSince(kf.signedEuro(since.change), sinceMonth(kf, since.from_month_end, since.to_month_end))}
      </Chip>,
    );
  }
  return chips;
}

/** The main card (mockup 34 B2b). While GET /net-worth/overview loads, „…“; on its error „–“. */
export function NetWorthCard({
  netWorth,
  health,
  goal,
  detail,
  className,
}: {
  netWorth: Loaded<NetWorth>;
  health: Loaded<Health>;
  goal: Loaded<HouseholdGoal>;
  detail: Detail;
  className?: string;
}) {
  const t = useT(catalogue);
  const kf = useKitFormat();
  const today = netWorth.data;
  const target = netWorthGoal(goal.data);
  // §7.24 (b) 1 (D356): with the adopted plan tracked, its value at the due month, never the
  // walk at the typed rates
  const tracked = target?.tracked ?? null;
  const projected = tracked ? (tracked.due_value ?? null) : (target?.projected ?? null);
  const year = target?.goal?.due_month.slice(0, 4) ?? null;
  const chips = changeChips(health, t, kf);
  return (
    <MainCard
      className={className}
      tone="up"
      icon={<CoinsIcon />}
      title={t.title}
      link={detail.linkProps(NET_WORTH_ID)}
      number={today ? kf.euro(today.total) : netWorth.error ? "–" : "…"}
      chips={chips.length > 0 ? chips : undefined}
      foot={projected != null && year ? (tracked ? t.footGoalPlan : t.footGoal)(year, kf.euro(projected)) : undefined}
      stand={today ? kf.asOf(kf.shortDay(today.on)) : undefined}
    />
  );
}

/** The panel „Nettovermögen“ (33h frames 2, 4, 5). */
export function NetWorthPanel({
  netWorth,
  health,
  goal,
  detail,
}: {
  netWorth: Loaded<NetWorth>;
  health: Loaded<Health>;
  goal: Loaded<HouseholdGoal>;
  detail: Detail;
}) {
  const t = useT(catalogue);
  const kf = useKitFormat();
  const parts = useLoad(loadParts);
  const plan = useLoad(loadPlan);
  const months = monthEnds(health.data);
  const target = netWorthGoal(goal.data);
  const notes: Footnote[] = [];
  const reserveDepots = parts.data?.reserve_depots ?? 0;
  notes.push({ n: 1, text: reserveDepots > 0 ? `${t.noteInvestments} ${t.noteReserveDepots(reserveDepots)}` : t.noteInvestments });
  const ahead = target && (target.path ?? []).length > 1 ? target : null;
  const rates = plan.data?.levers.value_change ?? null;
  const depotRate = rates?.depot ?? null;
  const cryptoRate = rates?.crypto ?? null;
  if (ahead) {
    const sale = (ahead.sales ?? [])[0]?.year ?? null;
    notes.push({ n: 2, text: t.noteGoal(ahead.heute != null ? kf.euro(ahead.heute) : null, sale) });
    if (plan.data) {
      if (depotRate == null && cryptoRate == null) notes.push({ text: t.noteNoRates });
      else if (depotRate == null) notes.push({ text: t.noteNoRate(t.funds) });
      else if (cryptoRate == null) notes.push({ text: t.noteNoRate(t.crypto) });
    }
  }
  if (health.data && months.length === 0) notes.push({ text: t.noteFirstMonthEnd });
  const headChips = changeChips(health, t, kf);

  return (
    <>
      <PanelHead
        eyebrow={t.eyebrow}
        tone="up"
        icon={<CoinsIcon />}
        label={t.title}
        number={netWorth.data ? kf.euro(netWorth.data.total) : undefined}
        chips={headChips.length > 0 ? headChips : undefined}
      />
      <PanelBody>
        <PanelStep title={t.stepHave}>
          <Loading state={parts}>{(p) => <HaveCalc parts={p} t={t} kf={kf} />}</Loading>
        </PanelStep>
        <Loading state={health}>{() => <SoFar months={months} detail={detail} t={t} kf={kf} />}</Loading>
        {ahead ? (
          <PanelStep
            title={
              <>
                {ahead.target != null ? t.stepAheadGoal(kf.euro(ahead.target)) : t.stepAhead}
                <Fn n={2} />
              </>
            }
          >
            <Ahead points={ahead.path ?? []} target={ahead.target ?? null} t={t} kf={kf} />
            {plan.data ? (
              <NoteLine link={{ href: HOUSEHOLD_PLAY }} linkLabel={depotRate == null && cryptoRate == null ? t.enterRates : t.changeRates}>
                <Rates depot={depotRate} crypto={cryptoRate} t={t} kf={kf} />
              </NoteLine>
            ) : null}
          </PanelStep>
        ) : null}
        <Footnotes notes={notes} />
      </PanelBody>
    </>
  );
}

/** Step 1: the parts that add up to the number, all the server's (GET /net-worth/parts). */
function HaveCalc({ parts, t, kf }: { parts: NetWorthParts; t: T; kf: KitFormat }) {
  const lines: CalcLine[] = [
    {
      op: "",
      label: (
        <>
          {t.investments}
          <Fn n={1} />
        </>
      ),
      value: kf.euro(parts.investments),
      key: "investments",
    },
  ];
  if (parts.reserve != null) lines.push(added(t.reserve, parts.reserve, kf, "reserve"));
  if (!isZero(parts.other)) lines.push(added(t.other, parts.other, kf, "other"));
  lines.push({ op: "=", label: t.total, value: kf.euro(parts.total), key: "total" });
  return <Calc lines={lines} label={t.stepHave} />;
}

/** Step 2: the stored month-ends as a chart and the last three rows (each opens its month's
 * panel), with a button that shows the last twelve in place (Luis's test of 30 Nov 2026: the link
 * into Anlagen's history left the panel); frame 5 without a month-end. */
function SoFar({ months, detail, t, kf }: { months: (NetWorthPoint & { total: string })[]; detail: Detail; t: T; kf: KitFormat }) {
  // A month's panel opens on top of the net worth's, so „‹ Nettovermögen“ returns to it.
  const childLink = useChildLink(detail);
  const [expanded, setExpanded] = useState(false);
  if (months.length === 0) {
    return (
      <PanelStep title={t.stepSoFarEmpty}>
        <PanelNote>{t.noMonthEnd}</PanelNote>
      </PanelStep>
    );
  }
  const first = months[0];
  const lastIndex = months.length - 1;
  const labels: ChartLabel[] = [];
  if (first) labels.push({ x: 0, text: kf.shortMonth(first.month_end) });
  const middle = months[Math.floor(lastIndex / 2)];
  if (lastIndex >= 2 && middle) labels.push({ x: Math.floor(lastIndex / 2), text: kf.shortMonth(middle.month_end) });
  const lastPoint = months[lastIndex];
  if (lastIndex >= 1 && lastPoint) labels.push({ x: lastIndex, text: kf.shortMonth(lastPoint.month_end) });
  const recent = months.slice(expanded ? -MONTHS_EXPANDED : -MONTHS_COLLAPSED).reverse();
  const expandable = months.length > MONTHS_COLLAPSED;
  return (
    <PanelStep title={t.stepSoFar}>
      {months.length > 1 ? <MiniChart points={months.map((p, i) => ({ x: i, value: p.total }))} labels={labels} label={t.chartPast} /> : null}
      <RowList>
        {recent.map((point) => (
          <LinkRow
            key={point.month_end}
            link={childLink(netWorthMonthId(point.month_end))}
            label={monthYear(kf, point.month_end)}
            sub={point.saved != null ? t.saved(kf.signedEuro(point.saved)) : undefined}
            figure={kf.euro(point.total)}
            figureSub={point.change != null ? kf.signedEuro(point.change) : undefined}
          />
        ))}
      </RowList>
      {expandable ? (
        <button type="button" className="k-link k-expand" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
          <span>{expanded ? t.showLess : months.length >= MONTHS_EXPANDED ? t.showLast(MONTHS_EXPANDED) : t.showAllMonths(months.length)}</span>
          <span aria-hidden="true">{expanded ? "▴" : "▾"}</span>
        </button>
      ) : null}
    </PanelStep>
  );
}

/** The month-ends „Bisher“ lists: three, or at most twelve once expanded. */
const MONTHS_COLLAPSED = 3;
const MONTHS_EXPANDED = 12;

/** The share of the goal a point reaches, for its bar only: the server's `as_is` over the
 * server's target; null without a positive target (no bar). */
function shareOf(value: string, target: string | null): number | null {
  const goal = target === null ? NaN : Number(target);
  return Number.isFinite(goal) && goal > 0 ? Number(value) / goal : null;
}

/** Step 3 (mockup 34 A3, no chart): the goal's „So wie jetzt“ path (GET /household-goal `path`,
 * the same numbers as Haushalt › Ziel), a row per year-end with its bar toward the goal, the
 * last row „Ziel“. */
function Ahead({ points, target, t, kf }: { points: GoalPoint[]; target: string | null; t: T; kf: KitFormat }) {
  const first = points[0];
  if (!first) return null;
  const firstYear = Number(first.month.slice(0, 4));
  const rest = points.slice(1);
  const lastPoint = rest.at(-1);
  return (
    <RowList>
      {rest.map((point) => {
        const year = Number(point.month.slice(0, 4));
        const inYears = kf.inYears(year - firstYear);
        return (
          <ProgressRow
            key={point.month}
            label={point === lastPoint ? t.goal : t.yearEnd(String(year))}
            sub={inYears}
            fraction={shareOf(point.as_is, target)}
            figure={kf.euro(point.as_is)}
          />
        );
      })}
    </RowList>
  );
}

/** The rates the goal's walk used, on one line: „Bei 6 % Fonds · 10 % Krypto“, a missing one as
 * „Krypto [Rate fehlt]“ (33h frame 4's rows, mockup 34 A3's line). */
function Rates({ depot, crypto, t, kf }: { depot: string | null; crypto: string | null; t: T; kf: KitFormat }) {
  const part = (rate: string | null, named: (rate: string) => string, kind: string) =>
    rate != null ? (
      named(kf.rate(rate))
    ) : (
      <>
        {kind} <Chip tone="warn">{t.rateMissing}</Chip>
      </>
    );
  return (
    <>
      {t.ratesAt} {part(depot, t.fundsAt, t.funds)} · {part(crypto, t.cryptoAt, t.crypto)}
    </>
  );
}

/** A month-end's panel title: „Ende Oktober 2026“ (DetailPanel's title). */
export function netWorthMonthTitle(t: T, kf: KitFormat, id: string): string {
  const day = MONTH_ID.exec(id)?.[1] ?? id;
  return t.monthTitle(monthYear(kf, day));
}

/** Whether a month is closed, with the server's reasons and to-dos (GET /health/months, D231). */
const loadClosed = async (month: string): Promise<ClosedMonth | null> =>
  (await ok(api.GET("/api/health/months", { params: { query: { from: month, to: month } } })))[0]?.closed ?? null;

/** Why a month has no split into saved and value change: the month is not closed yet, and each
 * of the server's to-dos says what is missing with its button (Luis's test of 30 Nov 2026: the
 * panel showed only „–“). Nothing while the month is closed or the read has not answered. */
function NotClosed({ closed, t }: { closed: Loaded<ClosedMonth | null>; t: T }) {
  const todos = closed.data && !closed.data.closed ? (closed.data.todos ?? []) : [];
  if (todos.length === 0) return null;
  return (
    <>
      <PanelNote>{t.notClosedKinds}</PanelNote>
      <TodoList label={t.notClosedTodos}>
        {todos.map((todo, index) => (
          <TodoRow
            key={`${todo.code}-${index}`}
            title={todo.text}
            action={
              <Button secondary link={{ href: todo.href }}>
                {todo.action}
              </Button>
            }
          />
        ))}
      </TodoList>
    </>
  );
}

/** A month-end's panel (33h frame 3): month before + saved + value change = month-end, then the
 * value change per kind from GET /net-worth/parts' `months`. */
export function NetWorthMonthPanel({ id, health }: { id: string; health: Loaded<Health> }) {
  const t = useT(catalogue);
  const kf = useKitFormat();
  const parts = useLoad(loadParts);
  const day = MONTH_ID.exec(id)?.[1] ?? "";
  const closed = useLoad(useCallback(() => loadClosed(day.slice(0, 7)), [day]));
  return (
    <Loading state={health}>
      {(data) => {
        const months = monthEnds(data);
        const index = months.findIndex((p) => p.month_end.slice(0, 10) === day);
        const point = months[index];
        if (!point) return <PanelNote>{t.noMonthEnd}</PanelNote>;
        // The server measures `change` only against the month-end directly before (GET /health's
        // series); across a month-end without a stored run it is None, and so is this calc, so
        // its three lines always add up to the cent.
        const before = index > 0 && point.change != null ? months[index - 1] : undefined;
        const name = monthYear(kf, point.month_end);
        const lines: CalcLine[] = [];
        if (before) {
          lines.push({ op: "", label: t.monthTitle(monthYear(kf, before.month_end)), value: kf.euro(before.total), key: "before" });
          if (point.saved != null && point.other != null) {
            lines.push(added(t.savedLine, point.saved, kf, "saved"));
            lines.push(added(t.valueLine, point.other, kf, "value"));
          } else if (point.change != null) {
            lines.push(added(t.changeLine, point.change, kf, "change"));
          }
          lines.push({ op: "=", label: t.monthTitle(name), value: kf.euro(point.total), key: "total" });
        }
        return (
          <>
            <PanelHead
              eyebrow={t.monthEyebrow}
              tone={point.change != null && negative(point.change) ? "down" : "up"}
              icon={<CoinsIcon />}
              label={t.title}
              number={kf.euro(point.total)}
              chips={
                point.change != null ? (
                  <Chip wide tone={negative(point.change) ? "down" : "up"}>
                    {t.changeIn(kf.signedEuro(point.change), kf.shortMonth(point.month_end))}
                  </Chip>
                ) : undefined
              }
            />
            <PanelBody>
              {before ? (
                <PanelStep title={t.stepChanged(kf.monthName(point.month_end))}>
                  <Calc lines={lines} label={t.stepChanged(kf.monthName(point.month_end))} />
                  {point.saved == null && closed.data && !closed.data.closed ? <PanelNote>{t.notClosed}</PanelNote> : null}
                </PanelStep>
              ) : (
                <PanelNote>{index > 0 ? t.noMonthBefore : t.firstMonthEnd}</PanelNote>
              )}
              {before ? (
                <PanelStep title={t.stepWhere}>
                  <Loading state={parts}>
                    {(p) => (
                      <Kinds
                        month={(p.months ?? []).find((m) => m.month_end.slice(0, 10) === day)}
                        reason={closed.data && !closed.data.closed && (closed.data.todos ?? []).length > 0 ? <NotClosed closed={closed} t={t} /> : undefined}
                        t={t}
                        kf={kf}
                      />
                    )}
                  </Loading>
                </PanelStep>
              ) : null}
              <LinkCard link={{ href: `/household?monat=${day.slice(0, 7)}` }} label={t.seeMonth(name)} sub={t.toMonth} />
              <Footnotes notes={[{ text: t.noteMonth }]} />
            </PanelBody>
          </>
        );
      }}
    </Loading>
  );
}

const KIND_LABEL: Record<string, (t: T) => string> = {
  depot: (t) => t.kindDepot,
  crypto: (t) => t.kindCrypto,
  property: (t) => t.kindProperty,
};

const GAP_NOTE: Record<string, (t: T) => string> = {
  unpriced: (t) => t.gapUnpriced,
  started: (t) => t.gapStarted,
  handover: (t) => t.gapHandover,
};

/** Step 2 of a month's panel: each kind's change, „Übrige“ when the kinds do not add up, the
 * total; or the total only with the reason (`gap`). Without a value change: why (`reason`, the
 * month is not closed yet, its to-dos in step 1), else „–“. */
function Kinds({ month, reason, t, kf }: { month: NetWorthMonthKinds | undefined; reason?: ReactNode; t: T; kf: KitFormat }) {
  if (!month || month.value_change == null) return reason ?? <PanelNote>–</PanelNote>;
  const kinds = month.kinds ?? null;
  return (
    <>
      <RowList>
        {(kinds ?? []).map((kind) => (
          <FigureRow key={kind.kind} label={(KIND_LABEL[kind.kind] ?? (() => kind.kind))(t)} figure={kf.signedEuro(kind.change)} />
        ))}
        {kinds && month.rest != null && !isZero(month.rest) ? <FigureRow label={t.kindRest} figure={kf.signedEuro(month.rest)} /> : null}
        <FigureRow label={<b>{t.valueTotal}</b>} figure={<b>{kf.signedEuro(month.value_change)}</b>} />
      </RowList>
      {month.gap ? <PanelNote>{(GAP_NOTE[month.gap] ?? (() => ""))(t)}</PanelNote> : null}
    </>
  );
}
