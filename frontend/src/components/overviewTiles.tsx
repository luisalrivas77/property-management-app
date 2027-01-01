"use client";

// Übersicht's top cards and its panels (phase 10 §7.14, mockup 33k v3, approved 29 Nov 2026):
// the net worth as the kit's green card with its three-step panel and a month-end's panel
// (components/overviewNetWorth.tsx, mockup 33h), „Finanzielle Gesundheit“ with its three figures,
// its panel and the panel „Grenzen“ (components/overviewHealth.tsx), and „Eure Bereiche“, one row
// per section jumping to its tab (components/overviewAreas.tsx). The tiles of mockup 15-B2
// (Anlegbar, Cashflow, Immobilie, Depot, Krypto, Bank and the separate goal tile) left the page
// with §7.14: their figures are on Haushalt › Ziel and › Monat, the Anlagen tabs and Konten, and
// their sum in the row „Eure Anlagen“. The property's money back (`#d-kachel-immobilie`) keeps its
// panel for an old link, reading GET /properties/payback and /properties/equity only when it
// opens. Every euro figure and every share is the server's; the browser only counts rows and
// formats.
import Link from "next/link";
import type { ReactNode } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import { DetailPanel, type Detail } from "@/components/DetailPanel";
import type { HouseholdGoal } from "@/components/householdGoal";
import type { Health } from "@/components/healthShared";
import { AreasCard, ReviewCard } from "@/components/overviewAreas";
import { HEALTH_ID, HealthCard, HealthPanel, LIMITS_ID, LimitsPanel } from "@/components/overviewHealth";
import { isNetWorthMonthId, NET_WORTH_ID, NetWorthCard, NetWorthMonthPanel, NetWorthPanel, netWorthMonthTitle } from "@/components/overviewNetWorth";
import { payInputsHref } from "@/components/taxYear";
import { CardStack, Column, Columns, useKitFormat } from "@/components/kit";
import { DatesCard, NowCard } from "@/components/overviewNow";
import type { OverviewTodosState } from "@/components/overviewTodos";
import type { Reminder } from "@/components/reminders";
import { Loading } from "@/components/ui";
import { useLoad, type Loaded } from "@/components/useLoad";
import { useFormat, useT, type Formatter } from "@/i18n";
import { overviewHealth } from "@/i18n/overviewHealth";
import { overviewNetWorth } from "@/i18n/overviewNetWorth";
import { overview as catalogue } from "@/i18n/overview";
import { Icon } from "@/lib/icons";
import { recentInbox } from "@/lib/inboxCount";
import { propertyPlanningHref } from "@/lib/planningRoutes";

import "./overviewTiles.css";
import { areaHref, flatHref } from "./propertyAreas";

type NetWorth = components["schemas"]["NetWorth"];
type InboxItem = components["schemas"]["InboxItem"];
type PropertiesPaidIn = components["schemas"]["PropertiesPaidIn"];
type PropertyPaidIn = components["schemas"]["PropertyPaidIn"];
type PropertiesPayback = components["schemas"]["PropertiesPayback"];
type PropertyPayback = components["schemas"]["PropertyPayback"];
type NetWorthParts = components["schemas"]["NetWorthParts"];
type BudgetView = components["schemas"]["BudgetView"];
type T = (typeof catalogue)["de"];

/** The panels Übersicht opens by id (its detail kind „kachel“): the net worth, health, the
 * property's money back (kept for an old link) and Zu prüfen. */
// Zu prüfen's card opens the page /inbox and has no panel (Luis's test of 30 Nov 2026), so an old
// link to „#d-kachel-pruefen“ opens nothing.
export type TileId = "nettovermoegen" | "gesundheit" | "immobilie";

export const loadNetWorthToday = async (): Promise<NetWorth> => (await ok(api.GET("/api/net-worth/overview"))).today;
export const loadHealthOnly = (): Promise<Health> => ok(api.GET("/api/health"));
/** The list the menu's count last read (lib/inboxCount.ts), so one Übersicht load computes GET
 * /inbox once; a kept list at most TILE_REUSE_MS old (lib/inboxCount.ts). */
export const loadInbox = (): Promise<InboxItem[]> => recentInbox();
/** The Budget with the running month („Monatsbudget … übrig“, phase 10 §7.14). */
export const loadBudget = (): Promise<BudgetView> => ok(api.GET("/api/household-budget"));
/** The own money put into each property and its total, summed by the server (Luis, 21 Nov 2026). */
const loadPaidIn = (): Promise<PropertiesPaidIn> => ok(api.GET("/api/properties/equity"));
/** The cash back against the own money put in, the break-even year and a sale today, per property
 * and in total, all computed by the server (Luis, 21 Nov 2026: „Both“). */
const loadPayback = (): Promise<PropertiesPayback> => ok(api.GET("/api/properties/payback"));

export interface TileData {
  netWorth: Loaded<NetWorth>;
  health: Loaded<Health>;
  goal: Loaded<HouseholdGoal>;
  inbox: Loaded<InboxItem[]>;
  budget: Loaded<BudgetView>;
  parts: Loaded<NetWorthParts>;
}

/** The server's percent points with one decimal ("-0.3") as de „-0,3 %“, en „-0.3%“; unlike
 * f.percent, which takes a fraction. */
function points(f: Formatter, value: string): string {
  return f.locale === "de" ? `${f.decimal(value)} %` : `${f.decimal(value)}%`;
}

/** The break-even line: the year, or the sale year it is not reached by; null when neither, and
 * null when the server sends no percent (paid_in ≤ 0: nothing put in, nothing to earn back, so
 * „nicht zurück“ would be false). */
function breakEvenText(
  t: T,
  back: { break_even_year?: number | null; sale_year?: number | null; percent?: string | null },
): string | null {
  if (back.percent == null) return null;
  if (back.break_even_year != null) return t.breakEven(back.break_even_year);
  if (back.sale_year != null) return t.breakEvenNot(back.sale_year);
  return null;
}

/** The profit today misses a tax: a counted property's sale is taxable with a gain but no income
 * is entered (the server's tax_not_computed). */
function profitIncomplete(back: PropertiesPayback): boolean {
  return back.properties.some((p) => p.reason == null && p.sale_today?.tax_not_computed);
}

/** "1200.00" → "-1200.00", "-5" → "5": a sign flip on the string, for the loan shown as a debt. */
function negated(value: string): string {
  return value.startsWith("-") ? value.slice(1) : /^0+(\.0+)?$/.test(value) ? value : `-${value}`;
}

/** Phase 10 §7.6 (d): the server's parts of the money back. expected_tax_refund is signed (a
 * refund positive, a back-payment negative). */
interface BackParts {
  cash_back?: string | null;
  arrived?: string | null;
  expected_tax_refund?: string | null;
  percent?: string | null;
}

function hasExpected(back: BackParts): boolean {
  const value = back.expected_tax_refund;
  return value != null && !/^-?0+(\.0+)?$/.test(value);
}

/** „Zurück bisher“ (the money arrived) and, when tax is still expected, that tax and the sum of
 * both, which is what the percent and the break-even year measure. */
function backRows(t: T, f: Formatter, back: BackParts): [ReactNode, ReactNode][] {
  const total = back.cash_back ?? "0.00";
  const rows: [ReactNode, ReactNode][] = [[t.backSoFar, f.money(back.arrived ?? total)]];
  if (hasExpected(back) && back.expected_tax_refund != null) {
    const value = back.expected_tax_refund;
    const payment = value.startsWith("-");
    rows.push([payment ? t.expectedPayment : t.expectedRefund, f.money(payment ? value.slice(1) : value)]);
    rows.push([payment ? t.backWithPayment : t.backWithRefund, f.money(total)]);
  }
  return rows;
}

function signed(f: Formatter, value: string): string {
  return `${value.startsWith("-") || /^0+(\.0+)?$/.test(value) ? "" : "+"}${f.money(value)}`;
}

/** Übersicht's cards (33k frames 1 and 14): on the computer two columns, the net worth, health
 * and „Eure Bereiche“ on the left, Zu prüfen, „Jetzt dran“ and „Nächste Termine“ on the right; on
 * the phone one column in that order. */
export function OverviewTiles({
  data,
  detail,
  todos,
  reminders,
}: {
  data: TileData;
  detail: Detail;
  todos: OverviewTodosState;
  reminders: Loaded<Reminder[]>;
}) {
  const t = useT(catalogue);
  const { netWorth, health, goal } = data;
  return (
    <CardStack label={t.tilesLabel}>
      <Columns>
        <Column>
          <NetWorthCard netWorth={netWorth} health={health} goal={goal} detail={detail} />
          <HealthCard health={health} detail={detail} />
          <AreasCard data={data} />
        </Column>
        <Column>
          <ReviewCard inbox={data.inbox} />
          <NowCard todos={todos} detail={detail} />
          <DatesCard reminders={reminders} detail={detail} />
        </Column>
      </Columns>
    </CardStack>
  );
}

// --- the panels ---------------------------------------------------------------------------

function Rows({ rows }: { rows: [ReactNode, ReactNode][] }) {
  return (
    <dl className="tile-panel-rows">
      {rows.map(([label, value], index) => (
        <div key={index}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** „Eigenkapital eingesetzt“ traced to its parts, per property as the server computed it; with
 * several properties each gets its own block and the server's total follows. */
function PaidInRows({ state, t, f }: { state: Loaded<PropertiesPaidIn>; t: T; f: Formatter }) {
  if (state.data === undefined) return <p className="muted">{state.error ? "–" : "…"}</p>;
  const { properties, total_paid_in } = state.data;
  if (properties.length === 0) return null;
  const several = properties.length > 1;
  const block = (p: PropertyPaidIn) => {
    const rows: [ReactNode, ReactNode][] = [];
    if (p.purchase_price != null) rows.push([t.paidInPrice, f.money(p.purchase_price)]);
    rows.push([t.paidInCosts, f.money(p.acquisition_costs)], [t.paidInLoanCosts, f.money(p.own_loan_costs)], [t.paidInLoans, f.money(negated(p.loan_principal))]);
    rows.push([t.paidInTotal, p.paid_in != null ? f.money(p.paid_in) : p.reason === "ownership_ended" ? t.paidInEnded : t.paidInNoPrice]);
    return (
      <div key={p.property_id}>
        {several ? <p className="tile-panel-kicker">{p.label}</p> : null}
        <Rows rows={rows} />
      </div>
    );
  };
  return (
    <>
      {properties.map(block)}
      {several ? <Rows rows={[[t.paidInAll, f.money(total_paid_in)]]} /> : null}
    </>
  );
}

/** Anlagen › Immobilie of one property, where its default scenario is changed (Planung › Immobilie
 * until phase 10 §7.6). */
const planningHref = (propertyId: string) => propertyPlanningHref(new URLSearchParams({ immobilie: propertyId }));

/** A gap and the link that resolves it (principle 7): an inline line under the figure. */
function Gap({ text, href, action }: { text: ReactNode; href?: string | null; action?: string }) {
  return (
    <p className="muted">
      {text}
      {href && action ? (
        <>
          {" "}
          <Link href={href}>{action} ›</Link>
        </>
      ) : null}
    </p>
  );
}

/** Why a property is left out, with the page that fixes it where one exists. */
function leftOutGap(p: PropertyPayback, t: T): { href: string | null; action?: string } {
  switch (p.reason) {
    case "no_purchase_price":
      return { href: areaHref(p.property_id, "stammdaten"), action: t.enterPrice };
    case "loan_not_valued":
      return { href: p.loan_id ? `/loans/${p.loan_id}` : flatHref(p.property_id), action: t.openLoan };
    case "not_computable":
      return { href: planningHref(p.property_id), action: t.toPropertyPlanning };
    default:
      return { href: null };
  }
}

/** The years behind „Zurück bisher“ and the expected tax (the actual ones, which sum to both
 * together), each as its cash before tax and its tax, „erwartet“ without its Bescheid (phase 10
 * §7.6 (d)), and behind the break-even year (the plan's), as the server sent them: no sum is
 * made here. */
function YearRows({ p, t, f }: { p: PropertyPayback; t: T; f: Formatter }) {
  const years = p.years ?? [];
  const missing = new Set(p.income_missing_years ?? []);
  const actual = years.filter((y) => y.kind !== "projected");
  const planned = years.filter((y) => y.kind === "projected");
  const value = (y: (typeof years)[number]) => {
    if (y.cash_before_tax == null || y.tax_refund == null) {
      const money = f.money(y.net_cash);
      return missing.has(y.year) ? t.yearNoTax(money) : money;
    }
    return t.yearSplit(f.money(y.cash_before_tax), signed(f, y.tax_refund), !y.tax_assessed);
  };
  return (
    <>
      {actual.length > 0 ? (
        <>
          <p className="tile-panel-kicker">{t.yearsKicker}</p>
          <Rows
            rows={actual.flatMap((y) => {
              const row = [y.kind === "actual_partial" ? t.yearSoFar(y.year) : String(y.year), value(y)] as [ReactNode, ReactNode];
              // §7.29 (f), D395: the forecast months the running sum below counts, named on their own
              return y.forecast != null ? [row, [t.yearRest(y.year), signed(f, y.forecast)] as [ReactNode, ReactNode]] : [row];
            })}
          />
        </>
      ) : null}
      {planned.length > 0 ? (
        <details>
          <summary className="muted">{t.plannedYears}</summary>
          <Rows rows={planned.map((y) => [String(y.year), t.plannedYear(f.money(y.net_cash), f.money(y.cumulative))] as [ReactNode, ReactNode])} />
        </details>
      ) : null}
    </>
  );
}

/** „Zurück bisher“ against „Eigenkapital eingesetzt“ and the sale today traced to its parts, per
 * property as the server computed them; with several properties each gets its own block and the
 * server's totals follow. A property the server left out says why, and every gap links to the
 * page that resolves it (principle 7). */
function PaybackRows({ state, t, f }: { state: Loaded<PropertiesPayback>; t: T; f: Formatter }) {
  if (state.data === undefined) return <p className="muted">{state.error ? "–" : "…"}</p>;
  const back = state.data;
  if (back.properties.length === 0) return null;
  const several = back.properties.length > 1;
  const block = (p: PropertyPayback) => {
    const kicker = several ? <p className="tile-panel-kicker">{p.label}</p> : null;
    if (p.reason != null || p.cash_back == null || p.paid_in == null || p.sale_today == null) {
      const gap = leftOutGap(p, t);
      return (
        <div key={p.property_id}>
          {kicker}
          <Gap text={p.reason != null ? t.backLeftOut(p.reason) : t.backNone} href={gap.href} action={gap.action} />
        </div>
      );
    }
    const sold = p.sale_today;
    const line = breakEvenText(t, p);
    const rows = backRows(t, f, p);
    if (p.percent != null) rows.push([t.backOf(f.money(p.paid_in), null), points(f, p.percent)]);
    if (line) rows.push([line, ""]);
    const tax: [ReactNode, ReactNode] = sold.tax_not_computed
      ? [t.saleTaxNotComputed, "–"]
      : [sold.taxable ? t.saleTax : t.saleTaxNone, f.money(negated(sold.sale_tax))];
    const sale: [ReactNode, ReactNode][] = [
      [t.saleValue, f.money(sold.value)],
      [t.saleCosts(f.percent(sold.selling_costs_rate)), f.money(negated(sold.selling_costs))],
      tax,
      [t.saleLoan, f.money(negated(sold.loan_balance))],
      [hasExpected(p) ? t.saleBackExpected : t.saleBack, f.money(p.cash_back)],
      [t.salePaidIn, f.money(negated(p.paid_in))],
      [sold.tax_not_computed ? `${t.saleProfit} (${t.profitNoTax})` : t.saleProfit, f.money(sold.profit)],
    ];
    return (
      <div key={p.property_id}>
        {kicker}
        <Rows rows={rows} />
        {p.projection_error_code ? (
          <Gap
            text={t.projectionMissing(p.projection_error_code)}
            href={planningHref(p.property_id)}
            action={p.projection_error_code === "scenario.sale_year_before_today" ? t.fixPlanning : t.toPropertyPlanning}
          />
        ) : null}
        <YearRows p={p} t={t} f={f} />
        <p className="tile-panel-kicker">{t.profitToday}</p>
        <Rows rows={sale} />
        {sold.tax_not_computed ? <Gap text={t.taxNotComputedWhy} href="/tax?tab=angaben#arbeitslohn" action={t.enterIncome} /> : null}
        {sold.taxable && sold.tax_free_from ? <p className="muted">{t.saleTaxFree(f.date(sold.tax_free_from))}</p> : null}
      </div>
    );
  };
  const totalLine = breakEvenText(t, back);
  const totals = backRows(t, f, back);
  totals.push([t.backOf(f.money(back.paid_in), null), back.percent != null ? points(f, back.percent) : "–"]);
  if (totalLine) totals.push([totalLine, ""]);
  totals.push([profitIncomplete(back) ? `${t.profitToday} (${t.profitNoTax})` : t.profitToday, f.money(back.profit_today)]);
  const years = (list: number[] | undefined) => (list ?? []).join(", ");
  const missing = back.income_missing_years ?? [];
  return (
    <>
      {back.properties.map(block)}
      {several ? (
        <>
          <p className="tile-panel-kicker">{t.backAll}</p>
          <Rows rows={totals} />
        </>
      ) : null}
      {back.tax_estimated_years?.length ? <p className="muted">{t.taxEstimated(years(back.tax_estimated_years))}</p> : null}
      {missing.length ? <Gap text={t.incomeMissing(years(missing))} href={missing[0] != null ? payInputsHref(missing[0]) : "/tax?tab=angaben#arbeitslohn"} action={t.enterIncome} /> : null}
      <p className="muted">{t.backYears}</p>
      {hasExpected(back) || back.properties.some(hasExpected) ? <p className="muted">{t.backExpectedNote}</p> : null}
      <p className="muted">{t.backTilgung}</p>
      <p className="muted">{t.backBreakEven}</p>
      <p className="muted">{t.saleNote}</p>
    </>
  );
}

function Go({ href, children }: { href: string; children: ReactNode }) {
  // A section of this page: a plain anchor, so the browser's hashchange closes the panel (its
  // state is the hash) and scrolls to the section.
  if (href.startsWith("#"))
    return (
      <a href={href} className="button-link tile-panel-go">
        {children}
        <Icon name="chevronRight" size={18} />
      </a>
    );
  return (
    <Link href={href} className="button-link tile-panel-go">
      {children}
      <Icon name="chevronRight" size={18} />
    </Link>
  );
}

const TITLES: Record<TileId, (t: T) => string> = {
  [NET_WORTH_ID]: (t) => t.netWorth,
  [HEALTH_ID]: (t) => t.health,
  immobilie: (t) => t.property,
};

export function isTileId(id: string | null): id is TileId {
  return id !== null && Object.prototype.hasOwnProperty.call(TITLES, id);
}

/** The ids Übersicht's detail panel opens: a card's panel, the limits of the health panel, or a
 * month-end of the net worth panel. */
export function isOverviewPanelId(id: string | null): id is string {
  return isTileId(id) || id === LIMITS_ID || isNetWorthMonthId(id);
}

/** The property's money back and the own money put in, read when the panel opens. */
function PropertyPanel({ netWorth, properties }: { netWorth: Loaded<NetWorth>; properties: { id: string; label: string }[] }) {
  const t = useT(catalogue);
  const f = useFormat();
  const payback = useLoad(loadPayback);
  const paidIn = useLoad(loadPaidIn);
  const single = properties.length === 1 ? properties[0] : undefined;
  return (
    <Loading state={netWorth}>
      {(today) => (
        <>
          <PaybackRows state={payback} t={t} f={f} />
          <p className="tile-panel-kicker">{t.paidIn}</p>
          <PaidInRows state={paidIn} t={t} f={f} />
          <Rows
            rows={[
              [t.propertyNet, f.money(today.property_net)],
              [t.propertyValue, f.money(today.property_estimate)],
              [t.propertyLoan, f.money(negated(today.loan_balances))],
            ]}
          />
          {single ? <Go href={flatHref(single.id)}>{t.toProperty}</Go> : <Go href="/properties">{t.toProperties}</Go>}
          <Go href={single ? planningHref(single.id) : propertyPlanningHref()}>{t.toPlanning}</Go>
        </>
      )}
    </Loading>
  );
}

export function TilePanel({
  id,
  data,
  detail,
  properties,
}: {
  id: string;
  data: TileData;
  detail: Detail;
  properties: { id: string; label: string }[];
}) {
  const t = useT(catalogue);
  const { netWorth, health } = data;
  const tn = useT(overviewNetWorth);
  const th = useT(overviewHealth);
  const kf = useKitFormat();
  // 33h: a month-end's panel goes back to Übersicht like every card's.
  if (isNetWorthMonthId(id)) {
    return (
      <DetailPanel title={netWorthMonthTitle(tn, kf, id)} backLabel={t.title} onClose={detail.close}>
        <div className="stack">
          <NetWorthMonthPanel id={id} health={health} />
        </div>
      </DetailPanel>
    );
  }
  if (id === LIMITS_ID) {
    return (
      <DetailPanel title={th.limitsTitle} backLabel={t.title} onClose={detail.close}>
        <div className="stack">
          <Loading state={health}>{(value) => <LimitsPanel health={value} onSaved={health.reload} />}</Loading>
        </div>
      </DetailPanel>
    );
  }
  if (!isTileId(id)) return null;

  let body: ReactNode;
  switch (id) {
    case "nettovermoegen":
      body = <NetWorthPanel netWorth={netWorth} health={health} goal={data.goal} detail={detail} />;
      break;
    case "gesundheit":
      body = <Loading state={health}>{(value) => <HealthPanel health={value} onChanged={health.reload} detail={detail} />}</Loading>;
      break;
    case "immobilie":
      body = <PropertyPanel netWorth={netWorth} properties={properties} />;
      break;
  }

  return (
    <DetailPanel title={TITLES[id](t)} backLabel={t.title} onClose={detail.close}>
      <div className="stack">
        {/* The redesigned panels (33h, 33k) carry their own head; the others keep „Zusammenfassung“. */}
        {id === "nettovermoegen" || id === "gesundheit" ? null : <p className="tile-panel-kicker">{t.summary}</p>}
        {body}
      </div>
    </DetailPanel>
  );
}
