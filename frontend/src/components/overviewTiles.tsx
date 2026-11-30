"use client";

// Übersicht's tiles (mockup 15-B2, phase 10 D268): the net worth with the month's cash flow under
// it, one tile per kind of asset (property, ETF depot, crypto, bank) with its colour as an edge
// stripe, „Finanzielle Gesundheit“ beside the net worth (phase 10 §7.6, Luis 23 Nov 2026: one
// word, Sehr gut, Gut or Angespannt, with a dot in its colour and the weakest point; its three
// questions in the panel; it replaced the tiles Sparquote, Reserve and Verschuldungsgrad), „Euer
// Ziel“ under it with the same weight (§7.9 (d), D289; Luis: „highlighted similarly as the
// financial health part“: the goal's word, its target and its progress, or „Ziel festlegen“
// without one), and Zu prüfen. Each tile is a name, one number and at
// most one line (phase 10 §7.6 rule (1)): the Immobilie tile's break-even year, profit at a sale
// today, value less loans and the properties left out, the net worth's split and its to-dos and
// the credit card's balance are in their panels only. A tapped tile opens its summary in the
// detail panel with one button into its section. Every euro figure and every share is the
// server's (/net-worth/overview, /health, /household/cashflow, /household-goal, /inbox,
// /properties/equity, /properties/payback; /health/months only when /health's last ended month is not the tile's);
// the browser only counts rows and formats. Since the redesign (phase 10 §7.14, mockup 33h) the
// net worth is the kit's green card with its three-step panel and a month-end's panel
// (components/overviewNetWorth.tsx); the month-end capture and the crypto refresh stay on
// Anlagen and Haushalt.
import Link from "next/link";
import type { ReactNode } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import { CashflowCard, lastFullMonth, loadCashflow, type HouseholdCashflow } from "@/components/cashflow";
import { DetailPanel, type Detail } from "@/components/DetailPanel";
import { HealthTodoList } from "@/components/healthFigures";
import { type GoalTracking, PathTileRows } from "@/components/goalPathCards";
import { GOAL_FORM_HREF, GOAL_PAGE, GoalTileBody, type HouseholdGoal } from "@/components/householdGoal";
import type { Health, HouseholdPlan } from "@/components/healthShared";
import { isNetWorthMonthId, NetWorthCard, NetWorthMonthPanel, NetWorthPanel, netWorthMonthTitle } from "@/components/overviewNetWorth";
import { payInputsHref } from "@/components/taxYear";
import { useKitFormat } from "@/components/kit";
import { Loading } from "@/components/ui";
import { VerdictCards, VerdictWordLine, WORD_MARK, wordText } from "@/components/verdict";
import type { Loaded } from "@/components/useLoad";
import { useFormat, useT, type Formatter } from "@/i18n";
import { goalText } from "@/i18n/goal";
import { overviewNetWorth } from "@/i18n/overviewNetWorth";
import { overview as catalogue } from "@/i18n/overview";
import { verdictText } from "@/i18n/verdict";
import { Icon } from "@/lib/icons";
import { recentInbox } from "@/lib/inboxCount";
import { HOUSEHOLD_PLAN_PAGE, HOUSEHOLD_RESERVE, propertyPlanningHref } from "@/lib/planningRoutes";

import "./overviewTiles.css";

type NetWorth = components["schemas"]["NetWorth"];
type NetWorthLine = components["schemas"]["NetWorthLine"];
type InboxItem = components["schemas"]["InboxItem"];
type PropertiesPaidIn = components["schemas"]["PropertiesPaidIn"];
type PropertyPaidIn = components["schemas"]["PropertyPaidIn"];
type PropertiesPayback = components["schemas"]["PropertiesPayback"];
type PropertyPayback = components["schemas"]["PropertyPayback"];
type T = (typeof catalogue)["de"];

export type TileId = "nettovermoegen" | "gesundheit" | "anlegbar" | "cashflow" | "immobilie" | "depot" | "krypto" | "bank" | "pruefen";

export interface MonthCashflow {
  month: string;
  cashflow: HouseholdCashflow;
  householdRate: string | null;
}

/** Last full month's private cash flow and the household's savings rate of that month, as the
 * Cashflow card reads them (phase 9 D235). */
export async function loadMonthCashflow(): Promise<MonthCashflow> {
  const month = lastFullMonth();
  const [cashflow, householdRate] = await Promise.all([loadCashflow(month), householdRateOf(month)]);
  return { month, cashflow, householdRate };
}

/** The household's savings rate of `month` from GET /health's `last_ended` (the key figures'
 * tile's own read, one request for both, fetchShared; phase 10 §7.3) when that is the month;
 * else, or when GET /health failed, from GET /health/months for the month, as before. Both are
 * the server's same household month. */
async function householdRateOf(month: string): Promise<string | null> {
  const health = await loadHealthOnly().catch(() => null);
  const last = health?.last_ended;
  if (last != null && last.month === month) return last.savings_rate ?? null;
  const months = await ok(api.GET("/api/health/months", { params: { query: { from: month, to: month } } }));
  return months[0]?.household.savings_rate ?? null;
}

export const loadNetWorthToday = async (): Promise<NetWorth> => (await ok(api.GET("/api/net-worth/overview"))).today;
export const loadHealthOnly = (): Promise<Health> => ok(api.GET("/api/health"));
/** The list the menu's count last read (lib/inboxCount.ts), so one Übersicht load computes GET
 * /inbox once; a kept list at most TILE_REUSE_MS old (lib/inboxCount.ts). */
export const loadInbox = (): Promise<InboxItem[]> => recentInbox();
/** The own money put into each property and its total, summed by the server (Luis, 21 Nov 2026). */
export const loadPaidIn = (): Promise<PropertiesPaidIn> => ok(api.GET("/api/properties/equity"));
/** The cash back against the own money put in, the break-even year and a sale today, per property
 * and in total, all computed by the server (Luis, 21 Nov 2026: „Both“). */
export const loadPayback = (): Promise<PropertiesPayback> => ok(api.GET("/api/properties/payback"));
/** „Anlegbar jetzt“ (phase 10 §7.11 (d), D301): the plan's money above the reserve target. */
export const loadPlanToday = (): Promise<HouseholdPlan> => ok(api.GET("/api/household-plan"));

/** The money above the reserve target while it is above 0, else null (the tile is not shown). */
function aboveTarget(plan: Loaded<HouseholdPlan> | undefined): string | null {
  const value = plan?.data?.above_target;
  return value != null && Number(value) > 0 ? value : null;
}

export interface TileData {
  netWorth: Loaded<NetWorth>;
  health: Loaded<Health>;
  goal: Loaded<HouseholdGoal>;
  cashflow: Loaded<MonthCashflow>;
  inbox: Loaded<InboxItem[]>;
  paidIn: Loaded<PropertiesPaidIn>;
  payback: Loaded<PropertiesPayback>;
  /** Read after the tiles (Übersicht's gate); only „Anlegbar jetzt“ reads it. */
  plan?: Loaded<HouseholdPlan>;
  /** The adopted path's tracking, read after the tiles while the path is followed. */
  tracking?: Loaded<GoalTracking | null>;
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

/** The tile's line under „Zurück bisher“ when tax is still expected: the amount and the percent
 * with it (the server's percent counts both parts); null when none is expected. */
function expectedTileLine(t: T, f: Formatter, back: BackParts): string | null {
  if (!hasExpected(back) || back.expected_tax_refund == null) return null;
  const value = back.expected_tax_refund;
  const percent = back.percent != null ? points(f, back.percent) : null;
  return value.startsWith("-") ? t.backTilePayment(f.money(value.slice(1)), percent) : t.backTileRefund(f.money(value), percent);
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

const ASSET_LINE_KINDS = new Set<NetWorthLine["account_kind"]>(["bank_current", "bank_savings"]);

function bankAccounts(lines: NetWorthLine[]): number {
  return new Set(lines.filter((l) => l.account_kind && ASSET_LINE_KINDS.has(l.account_kind)).map((l) => l.account_id)).size;
}

function cardLines(lines: NetWorthLine[]): NetWorthLine[] {
  return lines.filter((l) => l.account_kind === "credit_card" && !l.in_transit);
}

function positions(lines: NetWorthLine[], cls: NetWorthLine["net_worth_class"]): number {
  return lines.filter((l) => l.net_worth_class === cls && l.kind === "position").length;
}

function Tile({
  id,
  detail,
  stripe,
  className,
  name,
  children,
}: {
  id: TileId;
  detail: Detail;
  stripe?: "property" | "funds" | "crypto" | "cash";
  className?: string;
  name: ReactNode;
  children: ReactNode;
}) {
  return (
    <a {...detail.linkProps(id)} className={`tile ${className ?? ""}`} data-stripe={stripe}>
      <span className="tile-name">{name}</span>
      {children}
    </a>
  );
}

function Wait<D>({ state, children }: { state: Loaded<D>; children: (data: D) => ReactNode }) {
  if (state.data !== undefined) return <>{children(state.data)}</>;
  return <span className="tile-sub">{state.error ? "–" : "…"}</span>;
}

export function OverviewTiles({ data, detail }: { data: TileData; detail: Detail }) {
  const t = useT(catalogue);
  const f = useFormat();
  const { netWorth, health, goal, cashflow, inbox, payback, tracking } = data;
  const lines = netWorth.data?.lines ?? [];
  const cards = cardLines(lines);
  const tv = useT(verdictText);
  const tg = useT(goalText);
  const noGoal = goal.data !== undefined && (goal.data.word === "none" || !goal.data.goal);
  const items = inbox.data ?? [];
  const excess = aboveTarget(data.plan);

  return (
    <section className="tiles" aria-label={t.tilesLabel}>
      <div className="tiles-money">
        <NetWorthCard className="tiles-nw" netWorth={netWorth} health={health} goal={goal} detail={detail} />
        <Tile id="gesundheit" detail={detail} className="tile-wide tile-health" name={tv.title}>
          <Wait state={health}>
            {({ verdict }) =>
              verdict ? (
                <>
                  <span className="tile-value tile-value-big tile-verdict">
                    <span className="tile-dot" data-mark={WORD_MARK[verdict.word]} aria-hidden="true" />
                    {wordText(tv, verdict.word)}
                  </span>
                  <span className="tile-sub">{verdict.line}</span>
                </>
              ) : (
                <span className="tile-sub">–</span>
              )
            }
          </Wait>
        </Tile>
        {noGoal ? (
          // No goal yet: the tile leads straight to the form on Haushalt › Ziel; nothing proposed.
          <Link href={GOAL_FORM_HREF} className="tile tile-wide tile-goal tile-goal-empty">
            <span className="tile-name">{tg.title}</span>
            <span className="tile-value">{tg.setGoal}</span>
            <span className="tile-sub">{tg.noGoal}</span>
          </Link>
        ) : (
          // The card goes straight to Haushalt › Ziel, no side panel (phase 10 §7.13 (d) 6, D316);
          // „Euer Plan ›“ and the path's rows are their own links beside it, never inside it.
          <div className="tile tile-wide tile-goal">
            <Link href={GOAL_PAGE} className="tile-goal-open">
              <span className="tile-name">{tg.title}</span>
              <Wait state={goal}>{(value) => <GoalTileBody goal={value} />}</Wait>
            </Link>
            {goal.data && tracking?.data ? <PathTileRows goal={goal.data} tracking={tracking.data} /> : null}
            <span className="tile-goal-links">
              <Link href={HOUSEHOLD_PLAN_PAGE} className="tile-goal-go">
                {tg.toPlan} ›
              </Link>
            </span>
          </div>
        )}
        {excess != null ? (
          <Tile id="anlegbar" detail={detail} className="tile-wide tile-excess" name={tg.aboveTarget}>
            <span className="tile-value">{f.money(excess)}</span>
            <span className="tile-sub">{tg.aboveTargetLine}</span>
          </Tile>
        ) : null}
        <Tile id="cashflow" detail={detail} className="tile-wide tile-cashflow" name={t.cashflow(f.month(cashflow.data?.month ?? lastFullMonth()))}>
          <Wait state={cashflow}>
            {({ cashflow: month, householdRate }) =>
              month.income === "0.00" && Object.keys(month.spending_by_group).length === 0 ? (
                <span className="tile-sub">{t.cashflowEmpty}</span>
              ) : (
                <>
                  <span className="tile-value">{signed(f, month.surplus)}</span>
                  <span className="tile-sub">
                    {t.cashflowIn} {f.money(month.income)}
                    {householdRate != null ? ` · ${t.cashflowLeft(f.percent(householdRate))}` : ""}
                  </span>
                </>
              )
            }
          </Wait>
        </Tile>
      </div>

      <div className="tiles-grid">
        <Tile id="immobilie" detail={detail} stripe="property" name={t.property}>
          <Wait state={payback}>
            {(back) =>
              back.properties.some((p) => p.reason == null) ? (
                <>
                  <span className="tile-value">{f.money(back.arrived)}</span>
                  <span className="tile-sub">
                    {expectedTileLine(t, f, back) ?? t.backTileLine(f.money(back.paid_in), back.percent != null ? points(f, back.percent) : null)}
                  </span>
                </>
              ) : (
                <>
                  <span className="tile-value">–</span>
                  <span className="tile-sub">{t.backNone}</span>
                </>
              )
            }
          </Wait>
        </Tile>
        <Tile id="depot" detail={detail} stripe="funds" name={t.depot}>
          <Wait state={netWorth}>
            {(today) => (
              <>
                <span className="tile-value">{f.money(today.by_class.depot ?? "0.00")}</span>
                <span className="tile-sub">{t.positions(positions(today.lines ?? [], "depot"))}</span>
              </>
            )}
          </Wait>
        </Tile>
        <Tile id="krypto" detail={detail} stripe="crypto" name={t.crypto}>
          <Wait state={netWorth}>
            {(today) => (
              <>
                <span className="tile-value">{f.money(today.by_class.crypto ?? "0.00")}</span>
                <span className="tile-sub">{t.positions(positions(today.lines ?? [], "crypto"))}</span>
              </>
            )}
          </Wait>
        </Tile>
        <Tile id="bank" detail={detail} stripe="cash" name={t.bank}>
          <Wait state={netWorth}>
            {(today) => (
              <>
                <span className="tile-value">{f.money(today.by_class.bank ?? "0.00")}</span>
                <span className="tile-sub">
                  {t.bankAccounts(bankAccounts(lines))}
                  {cards.length > 0 ? `, ${t.cards(cards.length)}` : ""}
                </span>
              </>
            )}
          </Wait>
        </Tile>
      </div>

      <div className="tiles-grid tiles-review">
        <Tile id="pruefen" detail={detail} className="tile-review" name={t.review}>
          <Wait state={inbox}>
            {() => (
              <>
                <span className="tile-value">{f.count(items.length)}</span>
                <span className="tile-sub">{items.length === 0 ? t.reviewNothing : reviewText(items, t)}</span>
              </>
            )}
          </Wait>
        </Tile>
      </div>
      <p className="muted tiles-foot">{t.footnote}</p>
    </section>
  );
}

function reviewText(items: InboxItem[], t: T): string {
  const lines = items.filter((item) => item.transaction_id).length;
  const documents = items.filter((item) => !item.transaction_id && (item.document_id || item.proposal_id)).length;
  const other = items.length - lines - documents;
  return [lines ? t.reviewLines(lines) : null, documents ? t.reviewDocuments(documents) : null, other ? t.reviewOther(other) : null]
    .filter(Boolean)
    .join(" · ");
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
      return { href: `/properties/${p.property_id}`, action: t.enterPrice };
    case "loan_not_valued":
      return { href: p.loan_id ? `/loans/${p.loan_id}` : `/properties/${p.property_id}`, action: t.openLoan };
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
          <Rows rows={actual.map((y) => [y.kind === "actual_partial" ? t.yearSoFar(y.year) : String(y.year), value(y)] as [ReactNode, ReactNode])} />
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
  const thisYear = new Date().getFullYear();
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
        {sold.tax_not_computed ? <Gap text={t.taxNotComputedWhy} href={payInputsHref(thisYear)} action={t.enterIncome} /> : null}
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
      {missing.length ? <Gap text={t.incomeMissing(years(missing))} href={payInputsHref(missing[0] ?? thisYear)} action={t.enterIncome} /> : null}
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
  nettovermoegen: (t) => t.netWorth,
  gesundheit: (t) => t.health,
  anlegbar: () => "",
  cashflow: (t) => t.cashflow(""),
  immobilie: (t) => t.property,
  depot: (t) => t.depot,
  krypto: (t) => t.crypto,
  bank: (t) => t.bank,
  pruefen: (t) => t.review,
};

export function isTileId(id: string | null): id is TileId {
  return id !== null && id in TITLES;
}

/** The ids Übersicht's detail panel opens: a tile, or a month-end of the net worth panel. */
export function isOverviewPanelId(id: string | null): id is string {
  return isTileId(id) || isNetWorthMonthId(id);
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
  const f = useFormat();
  const { netWorth, health, cashflow, inbox, paidIn, payback } = data;
  const tv = useT(verdictText);
  const tg = useT(goalText);
  const tn = useT(overviewNetWorth);
  const kf = useKitFormat();
  // 33h: a month-end's panel goes back to Übersicht like every tile's.
  if (isNetWorthMonthId(id)) {
    return (
      <DetailPanel title={netWorthMonthTitle(tn, kf, id)} backLabel={t.title} onClose={detail.close}>
        <div className="stack">
          <NetWorthMonthPanel id={id} health={health} />
        </div>
      </DetailPanel>
    );
  }
  if (!isTileId(id)) return null;
  const title =
    id === "cashflow" ? t.cashflow(f.month(cashflow.data?.month ?? lastFullMonth())) : id === "anlegbar" ? tg.aboveTarget : TITLES[id](t);
  const single = properties.length === 1 ? properties[0] : undefined;

  let body: ReactNode;
  switch (id) {
    case "nettovermoegen":
      body = <NetWorthPanel netWorth={netWorth} health={health} goal={data.goal} plan={data.plan} detail={detail} />;
      break;
    case "gesundheit":
      body = (
        <Loading state={health}>
          {({ verdict }) =>
            verdict ? (
              <>
                <VerdictWordLine verdict={verdict} big />
                {(verdict.todos ?? []).length > 0 ? (
                  <>
                    <p className="tile-panel-kicker">{tv.waiting}</p>
                    <HealthTodoList todos={verdict.todos ?? []} onChanged={health.reload} />
                  </>
                ) : null}
                <VerdictCards parts={verdict.parts ?? []} />
                <Go href="/household#ampel-grenzen">{tv.changeLimits}</Go>
                <Go href="/household#figures-title">{tv.toHousehold}</Go>
              </>
            ) : (
              <p className="muted">–</p>
            )
          }
        </Loading>
      );
      break;
    case "anlegbar": {
      const excess = aboveTarget(data.plan);
      body = (
        <>
          <p className="tile-value tile-value-big">{excess != null ? f.money(excess) : "–"}</p>
          <p className="muted">{tg.aboveTargetText}</p>
          <Go href={HOUSEHOLD_RESERVE}>{tg.toReserve}</Go>
        </>
      );
      break;
    }
    case "cashflow": {
      const month = cashflow.data?.month ?? lastFullMonth();
      body = (
        <>
          <CashflowCard />
          <Go href={`/household?monat=${month}`}>{t.toHousehold(f.month(month))}</Go>
        </>
      );
      break;
    }
    case "immobilie":
      body = (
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
              {single ? <Go href={`/properties/${single.id}`}>{t.toProperty}</Go> : <Go href="/properties">{t.toProperties}</Go>}
              <Go href={single ? planningHref(single.id) : propertyPlanningHref()}>{t.toPlanning}</Go>
            </>
          )}
        </Loading>
      );
      break;
    case "depot":
    case "krypto":
    case "bank": {
      const cls = id === "depot" ? "depot" : id === "krypto" ? "crypto" : "bank";
      body = (
        <Loading state={netWorth}>
          {(today) => (
            <>
              <Rows
                rows={(today.lines ?? [])
                  .filter((line) => line.net_worth_class === cls || (id === "bank" && line.account_kind === "credit_card"))
                  .map((line) => [line.label, line.value_eur != null ? f.money(line.value_eur) : t.notValued] as [ReactNode, ReactNode])}
              />
              <p className="muted">{t.balanceOn(f.date(today.on))}</p>
              {id === "depot" ? <Go href="/assets?tab=etf">{t.toEtf}</Go> : id === "krypto" ? <Go href="/assets?tab=krypto">{t.toCrypto}</Go> : <Go href="/accounts?art=bank">{t.toBank}</Go>}
            </>
          )}
        </Loading>
      );
      break;
    }
    case "pruefen":
      body = (
        <Loading state={inbox}>
          {(items) => (
            <>
              <p>{items.length === 0 ? t.reviewNothing : reviewText(items, t)}</p>
              <Go href="/inbox">{t.toReview}</Go>
            </>
          )}
        </Loading>
      );
      break;
  }

  return (
    <DetailPanel title={title} backLabel={t.title} onClose={detail.close}>
      <div className="stack">
        {/* The redesigned panels (33h) carry their own head; the others keep „Zusammenfassung“. */}
        {id === "nettovermoegen" ? null : <p className="tile-panel-kicker">{t.summary}</p>}
        {body}
      </div>
    </DetailPanel>
  );
}
