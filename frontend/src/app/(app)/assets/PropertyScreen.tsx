"use client";

// Anlagen › Immobilie's page and panels (phase 10 §7.14, mockup 33j version 11): the cards „Bei
// Verkauf“ (the profit of a sale in a chosen year, with year arrows; „Noch keine Annahmen“ before
// any is saved), „Eigenkapital“, „Geld zurück“, „Eure Annahmen“ and „<Jahr> bisher“, each opening
// a panel in the hash: the sale's calculation with its notes and the years (the full table and
// the rest of the old screen folded), the levers with − / + and a typed value, the saved result
// against the changed one, the scenarios with their results, the money put in and back, the
// equity with „Schätzung ändern“, and the year so far. Every figure is the server's: GET
// …/performance/actuals (with `paid_out`) and …/performance/projection (the levers stay query
// parameters of the URL, D87; with a typed lever the answer carries `compared`, the saved sale),
// GET …/scenarios, GET /properties/payback and GET /assets/performance; the screen formats, links
// and lays out. Writes: a scenario (SaveScenarioForm) and the estimate, which is the default
// scenario's „Wert heute“ (one POST that supersedes it).
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import {
  type FormEvent,
  Fragment,
  type ReactNode,
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";

import { api, ok } from "@/api/client";
import type { Levers, Projection, Property, Scenario, TaxSourceRef, YearFigures } from "@/api/schemas";
import type { components } from "@/api/types";
import { DetailLayout, DetailPanel, useChildLink, useDetail, type Detail } from "@/components/DetailPanel";
import { Field, FormBanner, Submit, useFormErrors } from "@/components/form";
import { toMoneyString, toRate, toYear } from "@/components/input";
import {
  Button,
  Buttons,
  Calc,
  type CalcLine,
  Card,
  CardHead,
  CardStack,
  Chip,
  FigureRow,
  Fn,
  Footnotes,
  LinkRow,
  OneLine,
  PanelBody,
  PanelHead,
  PanelNote,
  PanelStep,
  RowList,
  type Tone,
  useKitFormat,
} from "@/components/kit";
import {
  AssumptionsFooter,
  EquityBars,
  FlatRateCoverage,
  formatMoney,
  isNegative,
  isRefused,
  isZero,
  type LeverParams,
  NO_LEVERS,
  orRefused,
  percentText,
  planningHref,
  RefusalNotice,
  rateText,
  readParams,
  ratePercent,
  returnPercent,
  SaleBanner,
  SaveScenarioForm,
  shownYear,
  SourcesDialog,
  stepRate,
  useStickyLoad,
  YearTable as FullYearTable,
} from "@/components/planning";
import { todayIso } from "@/components/format";
import { ActionDialog, Loading, Notice } from "@/components/ui";
import { useLoad, type Loaded } from "@/components/useLoad";
import { useFormat, useT } from "@/i18n";
import { assets } from "@/i18n/assets";
import { assetsOverview } from "@/i18n/assetsOverview";
import { assetsProperty } from "@/i18n/assetsProperty";
import { common } from "@/i18n/common";
import { planPageText as planPage } from "@/i18n/planPage";
import { propertyPlanning } from "@/i18n/propertyPlanning";

import type { AssetsPerformance } from "./Performance";
import { WeightedCalc, WeightedChip, negate } from "./PerformanceParts";

import "./assetsParts.css";
import "./property.css";

type PropertyPayback = components["schemas"]["PropertyPayback"];
type Payback = Pick<PropertyPayback, "cash_back" | "paid_in"> & Partial<PropertyPayback>;
type SaleCompared = components["schemas"]["SaleCompared"];
type YearPaidOut = components["schemas"]["YearPaidOut"];
type RestOfYear = components["schemas"]["RestOfYear"];
type TaxRateResult = components["schemas"]["TaxRateResult"];

/** The panels' state in the URL hash, like every panel (D267). */
export const PROPERTY_DETAIL = "immobilie";
const SALE = "verkauf";
const ASSUMPTIONS = "annahmen";
const SCENARIOS = "szenario";
const MONEY = "geld";
const EQUITY = "eigenkapital";
const ESTIMATE = "schaetzung";
const YEAR = "jahr";

const abs = (value: string) => value.replace(/^-/, "");

/** "2035-06-13" → „06.2035“ */
function monthYear(day: string): string {
  return `${day.slice(5, 7)}.${day.slice(0, 4)}`;
}

/** "2035-06-13" → „13.06.2035“ */
function numericDay(day: string): string {
  return `${day.slice(8, 10)}.${day.slice(5, 7)}.${day.slice(0, 4)}`;
}

/** The profit's edge: amber while a sale is taxable, brown for a loss, green otherwise. */
function saleTone(profit: string, taxable: boolean): Tone {
  return taxable ? "warn" : isNegative(profit) ? "down" : "up";
}

/** Where the panel becomes a column beside the page (DetailPanel's own breakpoint, D267): the
 * sale's years show as the full table there (frame 6: „on the computer the full table“). */
const WIDE = "(min-width: 1100px)";
function subscribeWide(listener: () => void): () => void {
  const query = window.matchMedia(WIDE);
  query.addEventListener("change", listener);
  return () => query.removeEventListener("change", listener);
}
function useWide(): boolean {
  return useSyncExternalStore(
    subscribeWide,
    () => window.matchMedia(WIDE).matches,
    () => false,
  );
}

export function PropertyScreen({
  property,
  properties,
  performance,
  payback,
  perProperty,
  onEstimateSaved,
}: {
  property: Property;
  properties: Property[];
  performance: AssetsPerformance;
  /** The household's payback (one property) or this property's own row (several). */
  payback: Payback | null;
  perProperty: PropertyPayback[];
  /** After a new estimate: the page reads everything again (the net worth's figures too). */
  onEstimateSaved: () => void;
}) {
  const router = useRouter();
  const search = useSearchParams();
  const ids = useId();
  const t = useT(propertyPlanning);
  const a = useT(assets);
  const detail = useDetail(PROPERTY_DETAIL);
  const params = readParams(search);
  const { scenario: scenarioId, valueGrowth, rentGrowth, saleYear } = params;
  const overridden = valueGrowth !== null || rentGrowth !== null || saleYear !== null;
  const multi = properties.length > 1;
  const own = perProperty.find((row) => row.property_id === property.id) ?? null;
  const [saved, setSaved] = useState<string | null>(null);

  // A lever tap changes the query and keeps the open panel (the hash).
  const go = useCallback(
    (next: LeverParams) =>
      router.replace(`${planningHref(multi ? property.id : null, next)}${window.location.hash}`, { scroll: false }),
    [router, multi, property.id],
  );

  const loadActuals = useCallback(
    () =>
      orRefused(
        ok(api.GET("/api/properties/{property_id}/performance/actuals", { params: { path: { property_id: property.id } } })),
      ),
    [property.id],
  );
  const actuals = useLoad(loadActuals);
  const loadProjection = useCallback(
    () =>
      orRefused(
        ok(
          api.GET("/api/properties/{property_id}/performance/projection", {
            params: {
              path: { property_id: property.id },
              query: { scenario_id: scenarioId, value_growth: valueGrowth, rent_growth: rentGrowth, sale_year: saleYear },
            },
          }),
        ),
      ),
    [property.id, scenarioId, valueGrowth, rentGrowth, saleYear],
  );
  const projection = useStickyLoad(loadProjection);
  const loadScenarios = useCallback(
    () => ok(api.GET("/api/properties/{property_id}/scenarios", { params: { path: { property_id: property.id } } })),
    [property.id],
  );
  const scenarios = useLoad(loadScenarios);

  const actualsRefused = actuals.data !== undefined && isRefused(actuals.data);
  const actualData = actuals.data !== undefined && !isRefused(actuals.data) ? actuals.data : undefined;
  const actualYears = actualData?.years;
  const projected: Projection | undefined = projection.data !== undefined && !isRefused(projection.data) ? projection.data : undefined;
  const showEquity = !multi;
  // Frame 2: nothing saved and nothing typed yet, so the app shows no sale result of its own.
  const noAssumptions = scenarios.data !== undefined && scenarios.data.length === 0 && !overridden && scenarioId === null;
  // Until the scenarios are read it is not known which of the two cards to show (no flash of a
  // sale result that then gives way to „Noch keine Annahmen“); a failed read shows the sale.
  const scenariosPending = scenarios.data === undefined && scenarios.error == null && !overridden && scenarioId === null;

  const sharedPanel = {
    property,
    projection: projected,
    actualYears,
    restOfYear: actualData?.rest_of_year ?? null,
    scenarios,
    overridden,
    detail,
    onShow: (id: string) => {
      setSaved(null);
      go({ ...NO_LEVERS, scenario: id });
    },
    onSaved: (created: Scenario) => {
      setSaved(created.name);
      scenarios.reload();
      go({ ...NO_LEVERS, scenario: created.id });
    },
    onReset: () => go({ ...NO_LEVERS, scenario: scenarioId }),
    onLevers: (next: Partial<LeverParams>) => go({ ...params, ...next }),
    busy: projection.loading,
  };
  const back = a.tabProperty;
  const panel =
    detail.id === SALE && projected ? (
      <SalePanel
        {...sharedPanel}
        projection={projected}
        label={property.label}
        backLabel={back}
        equityToday={showEquity ? performance.property_equity_eur : null}
      />
    ) : detail.id === ASSUMPTIONS && projected ? (
      <AssumptionsPanel {...sharedPanel} projection={projected} label={property.label} backLabel={back} />
    ) : detail.id === SCENARIOS && projected ? (
      <ScenarioPanel {...sharedPanel} projection={projected} label={property.label} backLabel={back} />
    ) : detail.id === MONEY ? (
      <MoneyBackPanel payback={payback} own={own} label={property.label} backLabel={back} detail={detail} projection={projected} />
    ) : detail.id === EQUITY && showEquity ? (
      <EquityPanel performance={performance} scenarios={scenarios} label={property.label} backLabel={back} detail={detail} />
    ) : detail.id === ESTIMATE && showEquity ? (
      <EstimatePanel
        property={property}
        performance={performance}
        scenarios={scenarios}
        label={property.label}
        backLabel={back}
        detail={detail}
        onSaved={() => {
          scenarios.reload();
          projection.reload();
          onEstimateSaved();
        }}
      />
    ) : detail.id === YEAR && actualYears ? (
      <YearPanel
        years={actualYears}
        paidOut={actualData?.paid_out ?? []}
        restOfYear={actualData?.rest_of_year ?? null}
        property={property}
        label={property.label}
        backLabel={back}
        detail={detail}
      />
    ) : null;

  return (
    <DetailLayout panel={panel}>
      <CardStack>
        {multi ? (
          <>
            <div className="asset-cards">
              {properties.map((p) => {
                const row = perProperty.find((r) => r.property_id === p.id);
                return (
                  <Card
                    key={p.id}
                    variant="top"
                    tone="kp"
                    link={{ href: `/assets?tab=immobilie&immobilie=${p.id}`, "aria-current": p.id === property.id ? "true" : undefined }}
                  >
                    <CardHead icon="I" more>
                      {p.label}
                    </CardHead>
                    {row ? <MoneyBack payback={row} /> : null}
                  </Card>
                );
              })}
            </div>
            <label htmlFor={`${ids}-property`} className="inline asset-property-pick">
              {t.property}
              <select id={`${ids}-property`} value={property.id} onChange={(event) => router.push(planningHref(event.target.value, NO_LEVERS))}>
                {properties.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.label}
                  </option>
                ))}
              </select>
            </label>
          </>
        ) : null}
        {saved ? <Notice>{t.scenarioSaved(saved)}</Notice> : null}
        <Loading state={actuals}>
          {(data) => (isRefused(data) ? <RefusalNotice refusal={data.refused} /> : null)}
        </Loading>
        <div className="asset-cards prop-cards">
          {actualsRefused || scenariosPending ? null : noAssumptions ? (
            <NoAssumptionsCard detail={detail} />
          ) : (
            <Loading state={projection}>
              {(data) =>
                isRefused(data) ? (
                  <RefusalNotice refusal={data.refused} />
                ) : (
                  <SaleCard projection={data} busy={projection.loading} detail={detail} label={property.label} onLevers={(next) => go({ ...params, ...next })} />
                )
              }
            </Loading>
          )}
          {showEquity ? <EquityCard performance={performance} own={own} detail={detail} /> : null}
          <MoneyBackCard payback={payback} detail={detail} />
          {projected && !noAssumptions && !scenariosPending ? <AssumptionsCard projection={projected} scenarios={scenarios} detail={detail} /> : null}
          {actualYears ? <YearCard years={actualYears} detail={detail} /> : null}
        </div>
        {projection.data === undefined && projection.error != null && (overridden || scenarioId !== null) ? (
          <Buttons>
            <Button secondary onClick={() => go(NO_LEVERS)}>
              {t.resetAssumptions}
            </Button>
          </Buttons>
        ) : null}
        <p className="muted planning-footer">{t.disclaimer}</p>
      </CardStack>
    </DetailLayout>
  );
}

// --- The cards ---------------------------------------------------------------------------------

/** „Bei Verkauf ‹ 2036 ›“ (frames 1 and 1b): the profit of selling in the year, its yearly return
 * and when a sale is tax-free, or the amber „Gewinn wird steuerpflichtig“. The arrows move the
 * year (the lever `verkauf`); „So rechnen wir ›“ opens the sale's panel, kept apart so that a
 * change of year never opens it. */
function SaleCard({
  projection,
  busy,
  detail,
  label,
  onLevers,
}: {
  projection: Projection;
  busy: boolean;
  detail: Detail;
  label: string;
  onLevers: (next: Partial<LeverParams>) => void;
}) {
  const o = useT(assetsProperty);
  const t = useT(propertyPlanning);
  const kf = useKitFormat();
  const sale = projection.sale;
  const year = projection.scenario.sale_year;
  const thisYear = Number(todayIso().slice(0, 4));
  const taxable = sale.tax_free_from != null && sale.taxable;
  return (
    <Card variant="top" tone={saleTone(sale.profit, taxable)} label={`${o.atSale} ${year}`} className="k-maincard prop-sale">
      <CardHead
        icon="I"
        aside={
          <span className="prop-years" role="group" aria-label={o.atSaleArrows}>
            <button type="button" aria-label={t.sellEarlier} disabled={busy || year - 1 <= thisYear} onClick={() => onLevers({ saleYear: year - 1 })}>
              ‹
            </button>
            <span data-testid="sale-year">{year}</span>
            <button type="button" aria-label={t.sellLater} disabled={busy || year + 1 > 2100} onClick={() => onLevers({ saleYear: year + 1 })}>
              ›
            </button>
          </span>
        }
      >
        {o.atSale}
      </CardHead>
      <span className="k-xl" data-testid="sale-profit">
        {kf.signedEuro(sale.profit)}
      </span>
      <span className="k-chips k-main-chips">
        {/* Frame 1b: a taxable sale shows the amber chip alone; its return is in the panel. */}
        {sale.cagr != null && !taxable ? (
          <Chip tone={isNegative(sale.cagr) ? "down" : "up"}>{o.perYear(returnPercent(sale.cagr))}</Chip>
        ) : null}
        {taxable ? (
          <Chip tone="warn">{o.becomesTaxable}</Chip>
        ) : sale.tax_free_from != null ? (
          <Chip nb>{o.taxFreeFrom(monthYear(sale.tax_free_from))}</Chip>
        ) : null}
      </span>
      <RowList>
        <LinkRow link={{ ...detail.linkProps(SALE), "aria-label": `${o.howWeCalculate}: ${label}` }} label={o.howWeCalculate} />
      </RowList>
    </Card>
  );
}

/** „Noch keine Annahmen“ (frame 2): before any scenario is saved or a lever typed the app shows
 * no sale result; the button opens the assumptions' panel. */
function NoAssumptionsCard({ detail }: { detail: Detail }) {
  const o = useT(assetsProperty);
  return (
    <Card variant="top" tone="up" label={o.atSale} className="k-maincard prop-sale">
      <CardHead icon="I">{o.atSale}</CardHead>
      <span className="k-big2 prop-noassumptions">{o.noAssumptions}</span>
      <OneLine>{o.noAssumptionsLine}</OneLine>
      <div className="asset-empty-action">
        <a className="k-btn" {...detail.linkProps(ASSUMPTIONS)}>
          {o.enterAssumptions}
        </a>
      </div>
    </Card>
  );
}

/** „Eigenkapital“ (frame 1): the estimate less the loans, the net worth's own figures; with the
 * gain if sold today and its money-weighted percent as chips (§7.16 (c), D327). */
function EquityCard({ performance, own, detail }: { performance: AssetsPerformance; own: PropertyPayback | null; detail: Detail }) {
  const o = useT(assetsProperty);
  const ov = useT(assetsOverview);
  const kf = useKitFormat();
  const sold = own?.reason == null ? own?.sale_today : null;
  const taxOpen = own?.no_percent === "tax_open";
  return (
    <Card variant="top" tone="kf" link={detail.linkProps(EQUITY)} className="prop-equity">
      <CardHead icon="E" more>
        {o.equity}
      </CardHead>
      <span className="k-big2" data-testid="property-equity">
        {kf.euro(performance.property_equity_eur)}
      </span>
      {sold ? (
        <span className="k-chips">
          <Chip tone={taxOpen ? "warn" : isNegative(sold.profit) ? "down" : "up"}>
            {ov.atSaleToday(kf.signedEuro(sold.profit))}
            {taxOpen ? ` (${ov.beforeTax})` : null}
          </Chip>
          <WeightedChip percent={own?.money_weighted_percent} />
        </span>
      ) : null}
      <RowList>
        <FigureRow label={o.equityValue} figure={kf.euro(performance.property_estimate_eur)} />
        <FigureRow label={o.equityLoan} figure={kf.euro(performance.property_loans_eur)} />
      </RowList>
    </Card>
  );
}

/** The payback's percent as a chip's text: de „3 %“, en „3%“. */
function usePercent(): (value: string | null | undefined) => string | null {
  const f = useFormat();
  return (value) => (value == null ? null : f.locale === "de" ? `${f.decimal(value)} %` : `${f.decimal(value)}%`);
}

/** „Geld zurück“ (frame 1): what has come back and its share of the own money put in. */
function MoneyBackCard({ payback, detail }: { payback: Payback | null; detail: Detail }) {
  const o = useT(assetsProperty);
  const a = useT(assets);
  const kf = useKitFormat();
  const percentOf = usePercent();
  if (!payback || payback.cash_back == null || payback.paid_in == null) {
    return (
      <Card variant="top" tone="kc" label={o.moneyBack} className="prop-money">
        <CardHead icon="G">{o.moneyBack}</CardHead>
        <OneLine>{a.moneyBackNone}</OneLine>
      </Card>
    );
  }
  const percent = percentOf(payback.percent);
  return (
    <Card variant="top" tone="kc" link={detail.linkProps(MONEY)} className="prop-money">
      <CardHead icon="G" more>
        {o.moneyBack}
      </CardHead>
      <span className="k-big2" data-testid="property-money-back">
        {kf.euro(payback.cash_back)}
      </span>
      <span className="prop-moneyline">
        {percent != null ? <Chip nb>{percent}</Chip> : null}
        <OneLine>{o.moneyBackOf(kf.euro(payback.paid_in))}</OneLine>
      </span>
    </Card>
  );
}

/** The levers the screen shows that differ from the saved ones (`compared`). */
function changedLevers(projection: Projection): { growth: boolean; rent: boolean; year: boolean } {
  const before = projection.compared?.levers;
  const now = projection.scenario;
  return {
    growth: before != null && before.value_growth !== now.value_growth,
    rent: before != null && before.rent_growth !== now.rent_growth,
    year: before != null && before.sale_year !== now.sale_year,
  };
}

/** „Eure Annahmen“ (frames 1, 13): the three levers, a typed one marked „geändert“ under its
 * name, and the scenario they come from. */
/** §7.28 (e), D387: the value growth no run of as many years of German house prices ever reached
 * (the goal's history check, D316); a mark, never a block, and none on too few runs. */
function neverReached(projection: Projection): boolean {
  const history = projection.house_prices;
  return history != null && history.never && !history.thin;
}

function AssumptionsCard({ projection, scenarios, detail }: { projection: Projection; scenarios: Loaded<Scenario[]>; detail: Detail }) {
  const o = useT(assetsProperty);
  const t = useT(propertyPlanning);
  const p = useT(planPage);
  const levers = projection.scenario;
  const changed = changedLevers(projection);
  const shown = scenarios.data?.find((s) => s.id === projection.scenario_id);
  const mark = (on: boolean) => (on ? <Chip tone="warn">{o.assumptionsChanged}</Chip> : undefined);
  const never = neverReached(projection);
  return (
    <Card variant="top" tone="kb" link={detail.linkProps(ASSUMPTIONS)} className="prop-assumptions">
      <CardHead icon="A" more>
        {o.assumptions}
      </CardHead>
      <RowList>
        <FigureRow
          label={t.valueGrowth}
          sub={
            never || changed.growth ? (
              <>
                {mark(changed.growth)}
                {never ? <Chip tone="warn">{p.neverReached}</Chip> : null}
              </>
            ) : undefined
          }
          figure={ratePercent(levers.value_growth, 1)}
        />
        <FigureRow label={t.rentGrowth} sub={mark(changed.rent)} figure={ratePercent(levers.rent_growth, 1)} />
        <FigureRow label={o.sale} sub={mark(changed.year)} figure={levers.sale_year} />
      </RowList>
      {shown ? (
        <span className="prop-moneyline">
          <Chip tone="up">{shown.name}</Chip>
          <OneLine>{o.scenarioWord}</OneLine>
        </span>
      ) : null}
    </Card>
  );
}

/** „2026 bisher“ (frame 1): the cash the flat left this year and the part of the payments that
 * paid the loan down. */
function YearCard({ years, detail }: { years: YearFigures[]; detail: Detail }) {
  const o = useT(assetsProperty);
  const t = useT(propertyPlanning);
  const kf = useKitFormat();
  const year = shownYear(years);
  if (!year) {
    return (
      <Card variant="top" tone="up" label={t.actual} className="prop-year">
        <CardHead icon="B">{t.actual}</CardHead>
        <OneLine>{t.noActuals}</OneLine>
      </Card>
    );
  }
  const soFar = (year.flags ?? []).includes("so_far");
  return (
    <Card variant="top" tone="up" link={detail.linkProps(YEAR)} className="prop-year">
      <CardHead icon="B" more>
        {soFar ? o.sofar(year.year) : o.year(year.year)}
      </CardHead>
      <span className="prop-pair">
        <span>
          <b>{kf.signedEuro(year.net_cash)}</b>
          <span>{o.netCash}</span>
        </span>
        <span>
          <b>{kf.euro(year.principal_repaid)}</b>
          <span>{o.repaid}</span>
        </span>
      </span>
    </Card>
  );
}

// --- The panels --------------------------------------------------------------------------------

interface PanelProps {
  property: Property;
  projection: Projection;
  actualYears: YearFigures[] | undefined;
  restOfYear: RestOfYear | null;
  scenarios: Loaded<Scenario[]>;
  overridden: boolean;
  detail: Detail;
  busy: boolean;
  label: string;
  backLabel: string;
  onShow: (id: string) => void;
  onSaved: (created: Scenario) => void;
  onReset: () => void;
  onLevers: (next: Partial<LeverParams>) => void;
}

/** The bridge row's name (the projection's words). */
function useBridgeName(): (key: string, taxable: boolean) => string {
  const t = useT(propertyPlanning);
  return (key, taxable) =>
    key === "appreciation"
      ? t.bridgeAppreciation
      : key === "loan_paid_down"
        ? t.bridgeLoanPaidDown
        : key === "cash_flow"
          ? t.bridgeCashFlow
          : key === "buying_costs"
            ? t.bridgeBuyingCosts
            : key === "selling_costs"
              ? t.bridgeSellingCosts
              : `${t.bridgeSaleTax}${!taxable ? t.taxFreeAfterTen : ""}`;
}

/** The bridge rows that take money away (shown with „−“ even when they are 0 €). */
const MINUS_ROWS = new Set(["buying_costs", "selling_costs", "sale_tax"]);

/** The sale's panel (frame 6): where the profit comes from as one calculation with a note per
 * row, the years as short rows (Jahr, Netto-Cash, Eigenkapital; the full table on the computer
 * and in a fold on the phone), and folded under it what the old screen showed besides: the sale
 * day and its tax, the sale in figures, the equity year by year. */
function SalePanel({
  property,
  projection,
  actualYears,
  detail,
  label,
  backLabel,
  equityToday,
}: PanelProps & { equityToday: string | null }) {
  const o = useT(assetsProperty);
  const t = useT(propertyPlanning);
  const kf = useKitFormat();
  const bridgeName = useBridgeName();
  const wide = useWide();
  const sale = projection.sale;
  const levers = projection.scenario;
  const taxable = sale.tax_free_from != null && sale.taxable;
  const notes: Record<string, string> = {
    appreciation: o.fnSaleGrowth(
      kf.euro(property.purchase_price),
      kf.euro(sale.value),
      levers.sale_year,
      ratePercent(levers.value_growth, 1),
      levers.today_value != null ? kf.euro(levers.today_value) : null,
    ),
    cash_flow: o.fnSaleCashFlow,
    selling_costs: o.fnSaleSellingCosts(ratePercent(levers.selling_costs_rate)),
  };
  if (sale.tax_free_from != null) {
    notes.sale_tax = taxable ? o.fnSaleTaxable(numericDay(sale.tax_free_from)) : o.fnSaleTaxFree(numericDay(sale.tax_free_from));
  }
  const marks: Record<string, number> = {};
  for (const row of sale.bridge ?? []) if (notes[row.key]) marks[row.key] = Object.keys(marks).length + 1;
  const lines: CalcLine[] = (sale.bridge ?? []).map((row, index) => {
    // Footnote 4 says when the sale is tax-free; the row keeps its plain name then.
    const name = row.key === "sale_tax" && notes.sale_tax ? t.bridgeSaleTax : bridgeName(row.key, sale.taxable);
    // A cost or the tax is a minus row even at 0 € (the mockup's „− Steuer beim Verkauf 0 €“).
    const negative = isNegative(row.amount) || (isZero(row.amount) && MINUS_ROWS.has(row.key));
    return {
      op: index === 0 ? "" : negative ? "−" : "+",
      label: (
        <>
          {name}
          {marks[row.key] ? <Fn n={marks[row.key] ?? ""} /> : null}
        </>
      ),
      value: (
        <SourcesDialog
          label={index === 0 ? kf.euro(row.amount) : kf.euro(abs(row.amount))}
          title={name}
          refs={row.sources ?? []}
          propertyId={property.id}
          buttonClass="link prop-src"
        />
      ),
      key: row.key,
    };
  });
  lines.push({ op: "=", label: t.profitTotal, value: kf.signedEuro(sale.profit), key: "profit" });
  const cashFlow = (sale.bridge ?? []).find((row) => row.key === "cash_flow");
  return (
    <DetailPanel title={o.saleProfit} backLabel={backLabel} onClose={detail.close}>
      <PanelHead
        eyebrow={o.saleEyebrow(label, levers.sale_year)}
        tone={saleTone(sale.profit, taxable)}
        number={kf.signedEuro(sale.profit)}
        sub={sale.cagr != null ? o.onEquity(returnPercent(sale.cagr)) : undefined}
      />
      <PanelBody>
        <PanelStep title={t.bridgeTitle}>
          <Calc lines={lines} label={t.bridgeTitle} />
          <Footnotes
            notes={(sale.bridge ?? []).flatMap((row) => (marks[row.key] ? [{ n: marks[row.key], text: notes[row.key] }] : []))}
          />
        </PanelStep>
        <PanelStep title={o.yearByYear}>
          {wide ? (
            <FullYearTable actualYears={actualYears ?? []} projection={projection} propertyId={property.id} />
          ) : (
            <>
              <SaleYears actualYears={actualYears ?? []} projection={projection} equityToday={equityToday} />
              <details className="prop-fold">
                <summary>{o.allColumns}</summary>
                <FullYearTable actualYears={actualYears ?? []} projection={projection} propertyId={property.id} />
              </details>
            </>
          )}
        </PanelStep>
        <details className="prop-fold prop-fold-card">
          <summary>{o.moreAboutSale}</summary>
          <PanelStep title={o.saleTaxAndDay}>
            <SaleBanner sale={sale} propertyId={property.id} />
          </PanelStep>
          <PanelStep title={o.saleInNumbers}>
            <RowList>
              <FigureRow label={t.salePrice(levers.sale_year)} sub={t.purchasePrice(kf.euro(property.purchase_price))} figure={kf.euro(sale.value)} />
              <FigureRow label={t.cashAfterTax} sub={t.allYears} figure={kf.signedEuro(cashFlow?.amount)} />
              <FigureRow label={t.proceeds} sub={t.proceedsSub(kf.euro(sale.sale_tax), kf.euro(sale.loan_balance))} figure={kf.signedEuro(sale.net_proceeds)} />
              <FigureRow label={o.returnLabel} sub={o.onInitialEquity(kf.euro(sale.initial_equity))} figure={returnPercent(sale.cagr)} />
              {sale.irr != null ? <FigureRow label={o.irrLabel} figure={returnPercent(sale.irr)} /> : null}
            </RowList>
          </PanelStep>
          <PanelStep title={o.equity}>
            <EquityBars years={projection.years} />
          </PanelStep>
        </details>
      </PanelBody>
    </DetailPanel>
  );
}

/** „Jahr für Jahr“ on the phone (frame 6): one short row per year, Jahr · Netto-Cash ·
 * Eigenkapital, the sale year marked. The actual years first (this one „bisher“, with today's
 * equity, the figure of the Eigenkapital card), then the projected ones. Over five rows the
 * middle folds behind „Alle N Jahre“; the first years and the sale year stay (rule 10). */
function SaleYears({
  actualYears,
  projection,
  equityToday,
}: {
  actualYears: YearFigures[];
  projection: Projection;
  equityToday: string | null;
}) {
  const o = useT(assetsProperty);
  const kf = useKitFormat();
  const [all, setAll] = useState(false);
  const saleYear = projection.scenario.sale_year;
  const thisYear = Number(todayIso().slice(0, 4));
  // Past years are in „Geld zurück“; here the year so far and the years to the sale.
  // §7.29 (f) 3: the running year is the year so far plus the forecast the sale counts (the
  // figure of Übersicht's „Rest 2026 (Prognose)“), its months named, its parts below it.
  const split = projection.rest_of_year_split ?? null;
  const rows = [
    ...actualYears.filter((y) => y.year === thisYear),
    ...projection.years,
  ].map((y) => {
    const soFar = (y.flags ?? []).includes("so_far");
    const equity = y.kind === "projected" ? y.equity : soFar ? equityToday : null;
    const rest = soFar && split && split.year === y.year ? split : null;
    return { y, soFar, rest, net: rest ? rest.year_net_cash : y.net_cash, equity, sale: y.kind === "projected" && y.year === saleYear };
  });
  const monthsLabel = (r: NonNullable<typeof split>) => {
    const from = kf.shortMonth(monthIso(r.year, r.from_month));
    return r.from_month === 12 ? from : `${from}–${kf.shortMonth(monthIso(r.year, 12))}`;
  };
  const folds = rows.length > 5;
  const shown = all || !folds ? rows : [...rows.slice(0, 2), ...rows.filter((r) => r.sale)];
  return (
    <div className="prop-yrows" role="table" aria-label={o.yearByYear}>
      <div className="prop-yrow prop-yhead" role="row">
        <span role="columnheader">{o.colYear}</span>
        <span role="columnheader">{o.colNetCash}</span>
        <span role="columnheader">{o.colEquity}</span>
      </div>
      {shown.map((r, index) => (
        <Fragment key={`${r.y.kind}-${r.y.year}`}>
          {folds && !all && r.sale && index > 0 ? (
            <span className="prop-ygap" aria-hidden="true">
              …
            </span>
          ) : null}
          <div className={r.sale ? "prop-yrow prop-ysale" : "prop-yrow"} role="row">
            <span role="rowheader">{r.y.year}</span>
            <b role="cell">
              {kf.signedEuro(r.net)}
              {r.rest ? <small>{o.soFarPlusForecast}</small> : r.soFar ? <small>{o.soFarShort}</small> : null}
            </b>
            <b role="cell">{r.equity != null ? kf.euro(r.equity) : "–"}</b>
          </div>
          {r.rest ? (
            <div className="prop-yforecast" role="rowgroup" data-testid="prop-year-forecast">
              <div className="prop-yrow prop-ysub" role="row">
                <span role="rowheader">{o.forecastRow(monthsLabel(r.rest))}</span>
                <b role="cell">{kf.signedEuro(r.rest.forecast)}</b>
                <span aria-hidden="true" />
              </div>
              {(
                [
                  [o.forecastCash, r.rest.cash],
                  [o.forecastUpkeep, negate(r.rest.upkeep)],
                  [o.forecastTax, negate(r.rest.tax)],
                ] as const
              ).map(([label, value]) => (
                <div key={label} className="prop-yrow prop-ypart" role="row">
                  <span role="rowheader">{label}</span>
                  <span role="cell">{kf.signedEuro(value)}</span>
                  <span aria-hidden="true" />
                </div>
              ))}
            </div>
          ) : null}
        </Fragment>
      ))}
      {folds ? (
        <button type="button" className="k-fold-toggle prop-yall" aria-expanded={all} onClick={() => setAll(!all)}>
          {all ? o.fewerYears : o.allYears(rows.length)}
        </button>
      ) : null}
    </div>
  );
}

/** One lever (frames 5, 5b, 5c): its name, then − value + (the kit's stepper, amber while it
 * differs from the saved value). A tap moves a rate by 0,5 percentage points or the sale by a
 * year; tapping the value itself opens an input (the phone's number keyboard) whose value is
 * sent as it is typed, once it is a valid lever. Every change is a query parameter; the server
 * computes the result. */
function Lever({
  group,
  name,
  value,
  edit,
  parse,
  lowerLabel,
  raiseLabel,
  lowerDisabled,
  raiseDisabled,
  onLower,
  onRaise,
  onTyped,
  changed,
  note,
}: {
  group: string;
  name: string;
  value: string;
  /** The value as it is typed: „3,25“ for 3,25 %, „2036“. */
  edit: string;
  parse: (raw: string) => string | null;
  lowerLabel: string;
  raiseLabel: string;
  lowerDisabled: boolean;
  raiseDisabled: boolean;
  onLower: () => void;
  onRaise: () => void;
  onTyped: (parsed: string) => void;
  changed: boolean;
  note?: ReactNode;
}) {
  const o = useT(assetsProperty);
  const [typing, setTyping] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (typing !== null) input.current?.focus();
  }, [typing !== null]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => {
    if (timer.current) clearTimeout(timer.current);
  }, []);
  const type = (raw: string) => {
    setTyping(raw);
    if (timer.current) clearTimeout(timer.current);
    const parsed = parse(raw);
    if (parsed !== null) timer.current = setTimeout(() => onTyped(parsed), 350);
  };
  const close = () => {
    if (timer.current) clearTimeout(timer.current);
    const parsed = typing !== null ? parse(typing) : null;
    if (parsed !== null) onTyped(parsed);
    setTyping(null);
  };
  return (
    <div className="prop-lever2" role="group" aria-label={group}>
      <span className="prop-lever2-name">{name}</span>
      <span className="prop-lever2-control">
        <span className={changed ? "k-stepper k-chg" : "k-stepper"}>
          <button type="button" aria-label={lowerLabel} disabled={lowerDisabled || typing !== null} onClick={onLower}>
            −
          </button>
          {typing !== null ? (
            <input
              ref={input}
              className="prop-lever2-input"
              inputMode="decimal"
              aria-label={o.typeValue(name)}
              value={typing}
              onChange={(event) => type(event.target.value)}
              onBlur={close}
              onKeyDown={(event) => {
                if (event.key === "Enter") close();
                if (event.key === "Escape") setTyping(null);
              }}
            />
          ) : (
            <button type="button" className="prop-lever2-value" aria-label={o.typeValue(name)} onClick={() => setTyping(edit)}>
              <b aria-live="polite">{value}</b>
            </button>
          )}
          <button type="button" aria-label={raiseLabel} disabled={raiseDisabled || typing !== null} onClick={onRaise}>
            +
          </button>
        </span>
        {note ? <span className="prop-lever2-note">{note}</span> : null}
      </span>
    </div>
  );
}

/** A rate lever typed in percent („3,25“) → the fraction the API takes („0.0325“), within the
 * steppers' 0 … 20 %; null while it is not one. */
function parseRate(raw: string): string | null {
  const parsed = toRate(raw, 6);
  if (!parsed.ok) return null;
  const points = Number(parsed.value);
  return points >= 0 && points <= 0.2 ? parsed.value : null;
}

/** „3,0 %“ → „3,0“ for the input (the number without its sign). */
function editRate(text: string): string {
  return text.replace(/\s?%$/, "");
}

/** „Eure Annahmen“ (frames 5 to 5c, 12): the head's number follows every change, its chip the
 * change against the saved result; the three levers, „Was sich beim Verkauf ändert“ (the saved
 * sale against this one, both the server's) with „So rechnen wir“ folded under it (the bridge's
 * changes), „Speichern“ / „Zurücksetzen“, and what else is counted: the tax rate, the scenario,
 * the stated assumptions. Nothing is saved until „Speichern“. */
function AssumptionsPanel({
  property,
  projection,
  scenarios,
  overridden,
  detail,
  busy,
  label,
  backLabel,
  onSaved,
  onReset,
  onLevers,
}: PanelProps) {
  const o = useT(assetsProperty);
  const t = useT(propertyPlanning);
  const p = useT(planPage);
  const kf = useKitFormat();
  const childLink = useChildLink(detail);
  const levers = projection.scenario;
  const sale = projection.sale;
  const compared = projection.compared ?? null;
  const taxable = sale.tax_free_from != null && sale.taxable;
  const thisYear = Number(todayIso().slice(0, 4));
  const currentDefault = scenarios.data?.find((s) => s.is_default);
  const changed = changedLevers(projection);
  const lowerGrowth = stepRate(levers.value_growth, -1);
  const higherGrowth = stepRate(levers.value_growth, 1);
  const lowerRent = stepRate(levers.rent_growth, -1);
  const higherRent = stepRate(levers.rent_growth, 1);
  const parseYear = (raw: string) => {
    const parsed = toYear(raw);
    return parsed.ok && parsed.value > thisYear && parsed.value <= 2100 ? String(parsed.value) : null;
  };
  const change = compared ? compared.profit_change : null;
  return (
    <DetailPanel title={o.saleTitle(levers.sale_year)} backLabel={backLabel} onClose={detail.close}>
      <PanelHead
        eyebrow={o.assumptionsEyebrow(label)}
        tone={saleTone(sale.profit, taxable)}
        number={kf.signedEuro(sale.profit)}
        chips={
          change != null && !isZero(change) ? (
            <Chip tone={isNegative(change) ? "down" : "up"}>{kf.signedEuro(change)}</Chip>
          ) : sale.cagr != null ? (
            <Chip>{o.perYear(returnPercent(sale.cagr))}</Chip>
          ) : undefined
        }
      />
      <PanelBody>
        <PanelStep title={o.leversTitleUnchanged} aside={overridden ? <Chip tone="warn">{o.assumptionsChanged}</Chip> : undefined}>
          <div className="prop-levers">
            <Lever
              group={t.valueGrowthLabel}
              name={t.valueGrowth}
              value={ratePercent(levers.value_growth, 1)}
              edit={editRate(ratePercent(levers.value_growth, 1))}
              parse={parseRate}
              lowerLabel={t.lowerLever(t.valueGrowth)}
              raiseLabel={t.raiseLever(t.valueGrowth)}
              lowerDisabled={busy || lowerGrowth === null}
              raiseDisabled={busy || higherGrowth === null}
              onLower={() => lowerGrowth && onLevers({ valueGrowth: lowerGrowth })}
              onRaise={() => higherGrowth && onLevers({ valueGrowth: higherGrowth })}
              onTyped={(rate) => onLevers({ valueGrowth: rate })}
              changed={changed.growth}
              note={
                projection.house_prices && !projection.house_prices.thin ? (
                  <>
                    {projection.house_prices.never ? <Chip tone="warn">{p.neverReached}</Chip> : null}{" "}
                    {p.housePricesReached(projection.house_prices.reached, projection.house_prices.windows, projection.house_prices.window_years)}
                  </>
                ) : null
              }
            />
            <Lever
              group={t.rentGrowthLabel}
              name={t.rentGrowth}
              value={ratePercent(levers.rent_growth, 1)}
              edit={editRate(ratePercent(levers.rent_growth, 1))}
              parse={parseRate}
              lowerLabel={t.lowerLever(t.rentGrowth)}
              raiseLabel={t.raiseLever(t.rentGrowth)}
              lowerDisabled={busy || lowerRent === null}
              raiseDisabled={busy || higherRent === null}
              onLower={() => lowerRent && onLevers({ rentGrowth: lowerRent })}
              onRaise={() => higherRent && onLevers({ rentGrowth: higherRent })}
              onTyped={(rate) => onLevers({ rentGrowth: rate })}
              changed={changed.rent}
            />
            <Lever
              group={t.saleAfter}
              name={o.sale}
              value={String(levers.sale_year)}
              edit={String(levers.sale_year)}
              parse={parseYear}
              lowerLabel={t.sellEarlier}
              raiseLabel={t.sellLater}
              lowerDisabled={busy || levers.sale_year - 1 <= thisYear}
              raiseDisabled={busy || levers.sale_year + 1 > 2100}
              onLower={() => onLevers({ saleYear: levers.sale_year - 1 })}
              onRaise={() => onLevers({ saleYear: levers.sale_year + 1 })}
              onTyped={(year) => onLevers({ saleYear: Number(year) })}
              changed={changed.year}
              note={taxable ? <Chip tone="warn">{o.becomesTaxable}</Chip> : null}
            />
          </div>
        </PanelStep>
        {compared ? <WhatChanges projection={projection} compared={compared} property={property} /> : null}
        <div className="k-btns">
          <ActionDialog label={t.saveScenario} title={t.saveScenario} buttonClass="k-btn">
            {(close) => (
              <SaveScenarioForm
                propertyId={property.id}
                levers={levers}
                currentDefault={currentDefault}
                onSaved={(created) => {
                  close();
                  onSaved(created);
                }}
              />
            )}
          </ActionDialog>
          {overridden ? (
            <Button secondary onClick={onReset}>
              {t.reset}
            </Button>
          ) : null}
        </div>
        {overridden ? <PanelNote>{t.changedUnsaved}</PanelNote> : null}
        <PanelStep title={o.alsoCounted}>
          <RowList>
            <TaxRateRow year={projection.years[0]} propertyId={property.id} />
            <LinkRow
              link={childLink(SCENARIOS)}
              label={o.scenarioRow}
              sub={scenarios.data ? o.scenariosSaved(scenarios.data.length) : undefined}
              figure={currentDefault?.name ?? o.noScenarioDefault}
            />
          </RowList>
          <details className="prop-fold">
            <summary>{o.allAssumptions}</summary>
            <AssumptionsFooter projection={projection} />
          </details>
        </PanelStep>
      </PanelBody>
    </DetailPanel>
  );
}

/** „Was sich beim Verkauf ändert“ (frames 5, 5c): the saved sale („Bisher“) against this one
 * („Neu“), both the server's (`compared`), and folded under it „So rechnen wir“: the saved profit,
 * each bridge row's change with a note, the new profit. */
function WhatChanges({ projection, compared, property }: { projection: Projection; compared: SaleCompared; property: Property }) {
  const o = useT(assetsProperty);
  const kf = useKitFormat();
  const sale = projection.sale;
  const now = projection.scenario;
  const before: Levers = compared.levers;
  const thisYear = Number(todayIso().slice(0, 4));
  const rows: [string, string, string][] = [
    [o.rowPrice, kf.euro(compared.value), kf.euro(sale.value)],
    [o.rowProfit, kf.signedEuro(compared.profit), kf.signedEuro(sale.profit)],
    [o.rowReturn, returnPercent(compared.cagr), returnPercent(sale.cagr)],
    [o.rowTax, kf.euro(compared.sale_tax), kf.euro(sale.sale_tax)],
  ];
  const moved = (compared.bridge ?? []).filter((row) => !isZero(row.change));
  const noteOf = (key: string): string | null => {
    if (key === "appreciation" && before.value_growth !== now.value_growth) {
      const base = now.today_value ?? property.purchase_price;
      return o.fnGrowthChange(ratePercent(now.value_growth, 1), ratePercent(before.value_growth, 1), now.sale_year - thisYear, kf.euro(base), now.today_value != null);
    }
    if (key === "cash_flow" && before.rent_growth !== now.rent_growth) return o.fnRentChange(ratePercent(now.rent_growth, 1), ratePercent(before.rent_growth, 1));
    if (key === "selling_costs") return o.fnSellingCostsChange(ratePercent(now.selling_costs_rate));
    if (key === "sale_tax") return o.fnSaleTaxChange;
    return null;
  };
  const notes: { n: number; text: string }[] = [];
  const lines: CalcLine[] = [{ op: "", label: o.profitBefore, value: kf.signedEuro(compared.profit), key: "before" }];
  for (const row of moved) {
    const text = noteOf(row.key);
    if (text) notes.push({ n: notes.length + 1, text });
    lines.push({
      op: isNegative(row.change) ? "−" : "+",
      label: (
        <>
          {o.changeRow(row.key, !isNegative(row.change))}
          {text ? <Fn n={notes.length} /> : null}
        </>
      ),
      value: kf.euro(abs(row.change)),
      key: row.key,
    });
  }
  lines.push({ op: "=", label: o.profitNew, value: kf.signedEuro(sale.profit), key: "after" });
  const legend = [
    ...notes,
    ...(before.sale_year !== now.sale_year ? [{ text: o.fnSaleYearChange(now.sale_year, before.sale_year) }] : []),
    { text: o.fnRestSame },
  ];
  return (
    <PanelStep title={o.whatChanges}>
      <div className="prop-compare2" role="table" aria-label={o.whatChanges}>
        <div role="row" className="prop-compare2-head">
          <span role="columnheader" />
          <span role="columnheader">{o.before}</span>
          <span role="columnheader">{o.after}</span>
        </div>
        {rows.map(([name, old, next]) => (
          <div role="row" key={name}>
            <span role="rowheader">{name}</span>
            <span role="cell" className="prop-old">
              {old}
            </span>
            <b role="cell">{next}</b>
          </div>
        ))}
      </div>
      <details className="prop-howc">
        <summary>{o.howWeCalculate} ›</summary>
        <Calc lines={lines} label={o.howWeCalculate} />
        <Footnotes notes={legend} />
      </details>
    </PanelStep>
  );
}

/** „Euer Steuersatz“ (frame 5, „Auch eingerechnet“): the first projected year's rate (effective,
 * else the tariff's slope) and where the income comes from, opening Steuern › Eure Angaben where
 * it is set; the old lever's detail (the zvE and its year) is the row's sub-line. */
function TaxRateRow({ year, propertyId }: { year: YearFigures | undefined; propertyId: string }) {
  const o = useT(assetsProperty);
  const t = useT(propertyPlanning);
  const effect = year?.tax_effect ?? null;
  const taxYear = year?.year ?? null;
  const result = year?.taxable_result ?? null;
  const loadRate = useCallback(
    (): Promise<TaxRateResult | null> =>
      taxYear === null || result === null
        ? Promise.resolve(null)
        : ok(api.GET("/api/tax-rate", { params: { query: { tax_year: taxYear, result, property_id: propertyId } } })).catch(() => null),
    [taxYear, result, propertyId],
  );
  const rate = useLoad(loadRate);
  const zve = rate.data?.zve ?? null;
  const value = effect ? (effect.effective_rate ? percentText(effect.effective_rate) : effect.slope ? percentText(effect.slope) : "—") : "—";
  const sourceOf = (s: string) => (s === "bescheid" ? t.sourceBescheid : s === "override" ? t.sourceOverride : t.sourceEstimate);
  // The old lever's details (TaxLever): the rate's kind, its source, the zvE and its year, and
  // „fortgeschrieben“ when an earlier year's figure is carried forward.
  const kind = effect ? (effect.effective_rate ? t.effectiveSuffix : effect.slope ? t.marginalSuffix : "") : "";
  const source = zve
    ? `${sourceOf(zve.source)} ${zve.tax_year}${zve.amount != null ? t.chipZve(formatMoney(zve.amount)) : ""}${zve.carried_forward ? t.carriedForward : ""}`
    : effect
      ? sourceOf(effect.source)
      : null;
  const sub = effect ? [`${o.fromInputs}${kind}`, source].filter(Boolean).join(" · ") : o.noIncome;
  return (
    <LinkRow
      link={{ href: payInputsLink(taxYear ?? Number(todayIso().slice(0, 4))), "aria-label": `${o.taxRate}: ${value}` }}
      label={o.taxRate}
      sub={sub}
      figure={value}
    />
  );
}

/** „Szenario“ (frame 10): each saved scenario with its three levers and its result (the server's
 * projection of that scenario); the one that is the default is „aktiv“ and counts in the goal and
 * the plan. Tapping another shows it on this page; making it the default is a correction of two
 * rows (the old default and the new one), done through „Als Standard“ when saving. */
function ScenarioPanel({ property, projection, scenarios, overridden, detail, backLabel, label, onShow, onSaved }: PanelProps) {
  const o = useT(assetsProperty);
  const t = useT(propertyPlanning);
  const currentDefault = scenarios.data?.find((s) => s.is_default);
  const [saving, setSaving] = useState(false);
  return (
    <DetailPanel title={o.scenarioTitle} backLabel={backLabel} onClose={detail.close}>
      <PanelHead
        eyebrow={o.scenarioEyebrow(label)}
        tone="kb"
        number={currentDefault?.name ?? "–"}
        sub={scenarios.data ? o.scenariosSaved(scenarios.data.length) : undefined}
      />
      <PanelBody>
        <PanelStep title={o.savedList}>
          <Loading state={scenarios}>
            {(list) =>
              list.length === 0 ? (
                <PanelNote>{t.noScenario}</PanelNote>
              ) : (
                <ul className="prop-scenarios2" aria-label={o.savedList}>
                  {list.map((scenario) => (
                    <ScenarioRow
                      key={scenario.id}
                      scenario={scenario}
                      propertyId={property.id}
                      shown={projection.scenario_id === scenario.id}
                      overridden={overridden}
                      shownProfit={projection.scenario_id === scenario.id && !overridden ? projection.sale.profit : null}
                      onShow={() => onShow(scenario.id)}
                    />
                  ))}
                </ul>
              )
            }
          </Loading>
          <Footnotes notes={[{ text: o.activeNote }]} />
        </PanelStep>
        <section className="k-card k-top k-tone-kb prop-newscen">
          <button type="button" className="k-head k-head-link prop-newscen-head" aria-expanded={saving} onClick={() => setSaving(!saving)}>
            <span className="k-title">
              <span className="k-ic" aria-hidden="true">
                N
              </span>
              {o.newScenario}
            </span>
            <span className="k-more" aria-hidden="true">
              ›
            </span>
          </button>
          {saving ? (
            <SaveScenarioForm
              propertyId={property.id}
              levers={projection.scenario}
              currentDefault={currentDefault}
              onSaved={(created) => {
                setSaving(false);
                onSaved(created);
              }}
            />
          ) : (
            <OneLine>{o.newScenarioSub}</OneLine>
          )}
        </section>
      </PanelBody>
    </DetailPanel>
  );
}

/** One saved scenario: its name (with „aktiv“ for the default, „angezeigt“ for the one on the
 * page), its levers, its result; a row not on the page shows it on tap. */
function ScenarioRow({
  scenario,
  propertyId,
  shown,
  overridden,
  shownProfit,
  onShow,
}: {
  scenario: Scenario;
  propertyId: string;
  shown: boolean;
  overridden: boolean;
  /** The page's own result when this scenario is the one shown unchanged: no second read. */
  shownProfit: string | null;
  onShow: () => void;
}) {
  const o = useT(assetsProperty);
  const t = useT(propertyPlanning);
  const kf = useKitFormat();
  const load = useCallback(
    () =>
      shownProfit !== null
        ? Promise.resolve(null)
        : orRefused(
            ok(
              api.GET("/api/properties/{property_id}/performance/projection", {
                params: { path: { property_id: propertyId }, query: { scenario_id: scenario.id } },
              }),
            ),
          ),
    [propertyId, scenario.id, shownProfit],
  );
  const result = useLoad(load);
  const read = result.data != null && !isRefused(result.data) ? result.data.sale.profit : null;
  const profit = shownProfit ?? read;
  const body = (
    <>
      <span className="prop-scenario2-name">
        <b>{scenario.name}</b>
        {scenario.is_default ? <Chip tone="up">{o.active}</Chip> : null}
        {shown ? <span className="badge badge-muted">{overridden ? t.shownChanged : o.shownNow}</span> : null}
      </span>
      <span className="prop-scenario2-levers">
        {ratePercent(scenario.levers.value_growth, 1)} · {ratePercent(scenario.levers.rent_growth, 1)} · {scenario.levers.sale_year}
      </span>
      <b className="prop-scenario2-result">{profit != null ? kf.signedEuro(profit) : result.error != null || (result.data != null && isRefused(result.data)) ? "–" : "…"}</b>
    </>
  );
  const current = shown && !overridden;
  return (
    <li>
      {current ? (
        <div className="prop-scenario2">{body}</div>
      ) : (
        <button type="button" className="prop-scenario2 prop-scenario2-link" aria-label={o.showScenario(scenario.name)} onClick={onShow}>
          {body}
          <span className="k-more" aria-hidden="true">
            ›
          </span>
        </button>
      )}
    </li>
  );
}

/** „Geld zurück“ (frames 8 and 8b): what was put in (price and costs less the loan), what has
 * come back, and when all of it is back: the year the cash alone repays it, or the sale year
 * with a note of what rent and tax savings bring by then. */
function MoneyBackPanel({
  payback,
  own,
  label,
  backLabel,
  detail,
  projection,
}: {
  payback: Payback | null;
  own: PropertyPayback | null;
  label: string;
  backLabel: string;
  detail: Detail;
  projection: Projection | undefined;
}) {
  const o = useT(assetsProperty);
  const a = useT(assets);
  const kf = useKitFormat();
  if (!payback || payback.cash_back == null || payback.paid_in == null) {
    return (
      <DetailPanel title={o.moneyBack} backLabel={backLabel} onClose={detail.close}>
        <PanelHead eyebrow={label} />
        <PanelBody>
          <PanelNote>{a.moneyBackNone}</PanelNote>
        </PanelBody>
      </DetailPanel>
    );
  }
  // The household total (one property) has no years and no sale today: the property's own row
  // has them.
  const row: Payback = own ?? payback;
  const years = (row.years ?? []).filter((year) => year.kind !== "projected");
  const expected = payback.expected_tax_refund != null && !isZero(payback.expected_tax_refund) ? payback.expected_tax_refund : null;
  // With a tax effect still expected, a year whose effect is not the Bescheid's has so far
  // brought its cash before tax; the expected part follows as its own line (the server's
  // `arrived` adds them the same way, rules/performance/payback).
  const cameIn = (year: (typeof years)[number]) =>
    expected != null && !year.tax_assessed && year.cash_before_tax != null ? year.cash_before_tax : year.net_cash;
  const came: CalcLine[] = years.map((year, index) => ({
    op: index === 0 ? "" : isNegative(cameIn(year)) ? "−" : "+",
    label:
      cameIn(year) === year.net_cash
        ? o.netCashYear(year.year, year.kind === "actual_partial")
        : o.cashBeforeTaxYear(year.year, year.kind === "actual_partial"),
    value: index === 0 ? kf.signedEuro(cameIn(year)) : kf.euro(abs(cameIn(year))),
    key: String(year.year),
  }));
  if (expected != null) {
    came.push({ op: "=", label: o.backSoFar, value: kf.euro(payback.arrived ?? payback.cash_back), key: "arrived" });
    came.push({ op: isNegative(expected) ? "−" : "+", label: isNegative(expected) ? o.expectedPayment : o.expectedRefund, value: kf.euro(abs(expected)), key: "expected" });
  }
  came.push({ op: "=", label: o.backTotal, value: kf.euro(payback.cash_back), key: "total" });
  const parts = own ?? payback;
  const putIn: CalcLine[] =
    parts.price_and_costs != null && parts.loan_principal != null
      ? [
          {
            op: "",
            label: (
              <>
                {o.priceAndCosts}
                {parts.own_loan_costs != null && !isZero(parts.own_loan_costs) ? <Fn n={1} /> : null}
              </>
            ),
            value: kf.euro(parts.price_and_costs),
            key: "price",
          },
          { op: "−", label: o.loanPrincipal, value: kf.euro(parts.loan_principal), key: "loan" },
          { op: "=", label: o.yourMoney, value: kf.euro(payback.paid_in), key: "paid" },
        ]
      : [{ op: "=", label: o.yourMoney, value: kf.euro(payback.paid_in), key: "paid" }];
  const saleYear = row.sale_year ?? payback.sale_year ?? projection?.scenario.sale_year ?? null;
  const bySale = saleYear != null ? (row.years ?? []).find((y) => y.year === saleYear) : undefined;
  const sold = row.sale_today;
  return (
    <DetailPanel title={o.moneyBack} backLabel={backLabel} onClose={detail.close}>
      <PanelHead eyebrow={label} tone="kc" number={kf.euro(payback.cash_back)} sub={o.moneyBackOfYour(kf.euro(payback.paid_in))} />
      <PanelBody>
        <PanelStep title={o.stepPutIn}>
          <Calc lines={putIn} label={o.stepPutIn} />
          {parts.own_loan_costs != null && !isZero(parts.own_loan_costs) ? (
            <Footnotes notes={[{ n: 1, text: o.fnOwnLoanCosts(kf.euro(parts.own_loan_costs)) }]} />
          ) : null}
        </PanelStep>
        <PanelStep title={o.stepCameBack}>
          <Calc lines={came} label={o.stepCameBack} />
        </PanelStep>
        <PanelStep title={o.stepWhenBack}>
          <div className="prop-back">
            {payback.break_even_year != null || saleYear != null ? (
              <div className="prop-back-row">
                <span>
                  <b>{payback.break_even_year != null ? o.withoutSale : o.withSale}</b>
                  <small>{o.backAtAssumptions}</small>
                </span>
                <span className="prop-back-fig">
                  <Chip tone="up">{o.backChip}</Chip>
                  <b>{payback.break_even_year ?? saleYear}</b>
                </span>
              </div>
            ) : null}
            {sold ? (
              <div className="prop-back-row">
                <span>
                  <b>{o.saleToday}</b>
                  <small>{o.saleTodayBrings(kf.euro(sold.net_proceeds))}</small>
                </span>
                <span className="prop-back-fig">
                  <Chip tone={isNegative(sold.profit) ? "warn" : "up"}>{kf.signedEuro(sold.profit)}</Chip>
                  <WeightedChip percent={row.money_weighted_percent} lossTone="warn" />
                </span>
              </div>
            ) : null}
          </div>
          {/* §7.16 (a), (b) 2: the gain if sold today ÷ the own money on average. */}
          {sold ? (
            <WeightedCalc
              gainLabel={o.saleProfitToday}
              gain={sold.profit}
              average={row.average_invested_eur}
              percent={row.money_weighted_percent}
              noPercent={row.no_percent}
            />
          ) : null}
          {payback.break_even_year == null && saleYear != null && bySale && !isNegative(bySale.cumulative) && !isZero(bySale.cumulative) ? (
            <PanelNote>{o.rentBringsBy(saleYear, kf.euro(bySale.cumulative))}</PanelNote>
          ) : null}
        </PanelStep>
      </PanelBody>
    </DetailPanel>
  );
}

/** The default scenario carries the estimate („Wert heute“): its save time is when the estimate
 * as it stands was saved. */
function estimateScenario(scenarios: Loaded<Scenario[]>): Scenario | undefined {
  const standard = scenarios.data?.find((s) => s.is_default);
  return standard?.levers.today_value != null ? standard : undefined;
}

/** „Eigenkapital“ (frame 9): the estimate less the loans today, the net worth's own figure, and
 * „Schätzung ändern“ with the day the estimate was last saved. */
function EquityPanel({
  performance,
  scenarios,
  label,
  backLabel,
  detail,
}: {
  performance: AssetsPerformance;
  scenarios: Loaded<Scenario[]>;
  label: string;
  backLabel: string;
  detail: Detail;
}) {
  const o = useT(assetsProperty);
  const kf = useKitFormat();
  const childLink = useChildLink(detail);
  const lines: CalcLine[] = [
    {
      op: "",
      label: (
        <>
          {o.yourEstimate}
          <Fn n={1} />
        </>
      ),
      value: kf.euro(performance.property_estimate_eur),
      key: "estimate",
    },
    { op: "−", label: o.loanToday, value: kf.euro(performance.property_loans_eur), key: "loans" },
    { op: "=", label: o.equity, value: kf.euro(performance.property_equity_eur), key: "equity" },
  ];
  const source = estimateScenario(scenarios);
  return (
    <DetailPanel title={o.equity} backLabel={backLabel} onClose={detail.close}>
      <PanelHead eyebrow={label} tone="kf" number={kf.euro(performance.property_equity_eur)} sub={o.equityToday} />
      <PanelBody>
        <PanelStep title={o.stepEquityToday}>
          <Calc lines={lines} label={o.stepEquityToday} />
          <Footnotes notes={[{ n: 1, text: o.fnEstimate }]} />
        </PanelStep>
        <Card variant="top" tone="kc" link={childLink(ESTIMATE)} className="prop-estimate">
          <CardHead icon="S" more>
            {o.changeEstimate}
          </CardHead>
          <OneLine>{source ? o.lastChanged(kf.shortDay(source.recorded_at.slice(0, 10)) + ` ${source.recorded_at.slice(0, 4)}`) : o.noEstimateYet}</OneLine>
        </Card>
      </PanelBody>
    </DetailPanel>
  );
}

/** „Schätzung ändern“ (frame 9's card): the value today, typed. Saving supersedes the default
 * scenario with the same levers and the new „Wert heute“ (one POST); without a default it records
 * one, „Standard“, from the app's own default levers (the projection read without any lever),
 * never from what-if levers in the URL or a scenario only being viewed (review of 4 Dec 2026).
 * Save waits for those levers; a sale year not after this year is refused by the server
 * (scenario.sale_year_before_today), so the panel says so first and links to „Eure Annahmen“. */
function EstimatePanel({
  property,
  performance,
  scenarios,
  label,
  backLabel,
  detail,
  onSaved,
}: {
  property: Property;
  performance: AssetsPerformance;
  scenarios: Loaded<Scenario[]>;
  label: string;
  backLabel: string;
  detail: Detail;
  onSaved: () => void;
}) {
  const o = useT(assetsProperty);
  const c = useT(common);
  const kf = useKitFormat();
  const ids = useId();
  const form = useFormErrors(["levers", "name", "is_default"]);
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const standard = scenarios.data?.find((s) => s.is_default);
  const listed = scenarios.data !== undefined;
  // Without a default scenario: the app's own default levers, read once without any lever.
  const loadDefaults = useCallback(
    () =>
      !listed || standard
        ? Promise.resolve(null)
        : orRefused(
            ok(
              api.GET("/api/properties/{property_id}/performance/projection", {
                params: { path: { property_id: property.id } },
              }),
            ),
          ),
    [listed, standard, property.id],
  );
  const defaults = useLoad(loadDefaults);
  const fromDefaults = defaults.data != null && !isRefused(defaults.data) ? defaults.data.scenario : undefined;
  const base: Levers | undefined = standard?.levers ?? fromDefaults;
  const waiting = !listed || (!standard && defaults.data === undefined && !defaults.error);
  const thisYear = Number(todayIso().slice(0, 4));
  // Why Save is off, in words, with the way to fix it.
  const blocked = waiting
    ? null
    : !base
      ? o.estimateNoLevers
      : base.sale_year <= thisYear
        ? o.estimateSaleYearPast(base.sale_year)
        : null;
  const source = estimateScenario(scenarios);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const parsed = toMoneyString(value);
    if (!parsed.ok) return form.invalid({ levers: [parsed.message] });
    if (!base || blocked) return;
    setBusy(true);
    form.clear();
    try {
      await ok(
        api.POST("/api/properties/{property_id}/scenarios", {
          params: { path: { property_id: property.id } },
          body: {
            property_id: property.id,
            name: standard?.name ?? o.standard,
            is_default: true,
            levers: { ...base, today_value: parsed.value },
            supersedes_id: standard?.id ?? null,
            withdrawn: false,
          },
        }),
      );
      setDone(true);
      onSaved();
    } catch (error) {
      form.fail(error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <DetailPanel title={o.changeEstimate} backLabel={backLabel} onClose={detail.close}>
      <PanelHead
        eyebrow={label}
        tone="kc"
        number={kf.euro(performance.property_estimate_eur)}
        sub={source ? o.lastChanged(kf.shortDay(source.recorded_at.slice(0, 10)) + ` ${source.recorded_at.slice(0, 4)}`) : o.estimatePrice}
      />
      <PanelBody>
        <section className="k-card">
          {done ? <Notice>{o.estimateSaved}</Notice> : null}
          <form className="stack" onSubmit={submit} noValidate>
            <p className="muted">{o.estimateIntro}</p>
            <Field id={`${ids}-value`} label={o.estimateLabel} errors={form.of("levers")}>
              <input type="text" inputMode="decimal" autoComplete="off" value={value} onChange={(e) => setValue(e.target.value)} placeholder={kf.euro(performance.property_estimate_eur)} />
            </Field>
            {base ? <p className="muted hint">{standard ? o.estimateSavesIn(standard.name) : o.estimateNewDefault(base.sale_year)}</p> : null}
            {blocked ? (
              <div role="alert" className="prop-estimate-blocked">
                <p>{blocked}</p>
                <RowList>
                  <LinkRow link={detail.linkProps(ASSUMPTIONS)} label={o.assumptions} sub={o.estimateFixAssumptions} />
                </RowList>
              </div>
            ) : null}
            <div className="row">
              <Submit busy={busy} disabled={waiting || blocked != null}>
                {c.save}
              </Submit>
            </div>
            <FormBanner errors={form.errors} />
          </form>
        </section>
      </PanelBody>
    </DetailPanel>
  );
}

/** „<Jahr> bisher“ (frame 7): the rent and what else came in, the loan's rate and the other costs
 * out (`paid_out`, the server's two parts of the cash paid out) and the tax effect give the cash
 * the flat left this year; step 2 is the part of the payments that paid the loan down. */
function YearPanel({
  years,
  paidOut,
  restOfYear,
  property,
  label,
  backLabel,
  detail,
}: {
  years: YearFigures[];
  paidOut: YearPaidOut[];
  restOfYear: RestOfYear | null;
  property: Property;
  label: string;
  backLabel: string;
  detail: Detail;
}) {
  const o = useT(assetsProperty);
  const t = useT(propertyPlanning);
  const kf = useKitFormat();
  const year = shownYear(years);
  if (!year) return null;
  const soFar = (year.flags ?? []).includes("so_far");
  const estimated = (year.flags ?? []).includes("tax_estimated");
  const effect = year.tax_effect;
  const title = soFar ? o.sofar(year.year) : o.year(year.year);
  const parts = paidOut.find((p) => p.year === year.year);
  const flowed: CalcLine[] = [{ op: "", label: t.rent, value: kf.euro(year.rent_in), key: "rent" }];
  if (!isZero(year.umlagen_in)) flowed.push({ op: isNegative(year.umlagen_in) ? "−" : "+", label: o.umlagenIn, value: kf.euro(abs(year.umlagen_in)), key: "umlagen" });
  if (!isZero(year.other_income)) flowed.push({ op: isNegative(year.other_income) ? "−" : "+", label: o.otherIncome, value: kf.euro(abs(year.other_income)), key: "other" });
  let mark = 0;
  const costsMark = parts ? ++mark : 0;
  if (parts) {
    flowed.push({
      op: "−",
      label: parts.loan_rate != null && parts.loan_months > 0 ? o.loanRateTimes(parts.loan_months, kf.euro(parts.loan_rate)) : o.loanRate,
      value: kf.euro(parts.loan_payments),
      key: "rate",
    });
    flowed.push({
      op: "−",
      label: (
        <>
          {o.costsPaid}
          <Fn n={costsMark} />
        </>
      ),
      value: kf.euro(parts.other_costs),
      key: "costs",
    });
  } else {
    flowed.push({ op: "−", label: t.spending, value: kf.euro(year.cash_out), key: "out" });
  }
  const taxMark = effect ? ++mark : 0;
  if (effect) {
    flowed.push({
      op: isNegative(effect.effect) ? "+" : "−",
      label: (
        <>
          {estimated ? t.taxEffectEstimated : t.taxEffect}
          <Fn n={taxMark} />
        </>
      ),
      value: kf.euro(abs(effect.effect)),
      key: "tax",
    });
  }
  flowed.push({ op: "=", label: t.netCash, value: kf.signedEuro(year.net_cash), key: "net" });
  const notes = [
    ...(parts ? [{ n: costsMark, text: o.fnCostsPaid }] : [{ text: `${t.spending}: ${t.spendingSub}` }]),
    ...(effect
      ? [
          {
            n: taxMark,
            text: [isZero(effect.effect) ? null : isNegative(effect.effect) ? t.lessTax : t.moreTax, year.taxable_result != null ? t.result(kf.signedEuro(year.taxable_result)) : null, rateText(t, effect)]
              .filter(Boolean)
              .join(" · "),
          },
        ]
      : []),
    { text: t.umlagen(formatMoney(year.umlagen_in), formatMoney(year.umlagen_out), formatMoney(year.umlagen_net)) + (isZero(year.other_income) ? "" : t.otherIncome(formatMoney(year.other_income))) },
  ];
  const sources: TaxSourceRef[] = year.sources ?? [];
  // §7.28 (g): the months „bisher“ covers, the year's first to its last fully booked one.
  const covered = soFar && restOfYear && restOfYear.year === year.year && restOfYear.through_month != null ? restOfYear : null;
  // The range starts at the first month a counted line belongs to, so a loan paid before the
  // handover is inside it (§7.28 (g), `booked_from`).
  const fromMonth = covered ? Math.min(covered.first_month, covered.booked_from ?? covered.first_month) : 1;
  const flowedTitle = covered
    ? o.stepFlowedMonths(kf.shortMonth(monthIso(year.year, fromMonth)), kf.shortMonth(monthIso(year.year, covered.through_month ?? 12)))
    : o.stepFlowedPlain;
  const loanMonths = parts?.loan_months ?? 0;
  return (
    <DetailPanel title={title} backLabel={backLabel} onClose={detail.close}>
      <PanelHead eyebrow={o.yearEyebrow(label, year.year)} tone="up" number={kf.signedEuro(year.net_cash)} sub={o.netCashLine(kf.euro(year.principal_repaid))} />
      <PanelBody>
        <PanelStep title={flowedTitle}>
          <Calc lines={flowed} label={flowedTitle} />
          {!effect ? (
            <PanelNote>
              <Link href={payInputsLink(year.year)}>{t.enterIncome}</Link>
            </PanelNote>
          ) : null}
          <Footnotes notes={notes} />
          {year.flat_rate_gap_monthly != null && year.flat_rate_months != null ? (
            <FlatRateCoverage year={year} gap={year.flat_rate_gap_monthly} months={year.flat_rate_months} propertyId={property.id} />
          ) : null}
        </PanelStep>
        <PanelStep title={o.stepBelongs}>
          <Calc
            lines={[
              {
                op: "=",
                label: loanMonths > 0 ? o.repaidInMonths(loanMonths) : o.repaidInPayment,
                value: kf.euro(year.principal_repaid),
                key: "principal",
              },
            ]}
            label={o.stepBelongs}
          />
          <Footnotes notes={[{ text: t.principalSub }]} />
        </PanelStep>
        {sources.length > 0 ? (
          <div className="k-btns">
            <SourcesDialog label={t.sources} title={title} refs={sources} propertyId={property.id} buttonClass="k-btn k-sec" />
          </div>
        ) : null}
      </PanelBody>
    </DetailPanel>
  );
}

/** „2026-11“ for kf.shortMonth. */
function monthIso(year: number, month: number): string {
  return `${year}-${String(month).padStart(2, "0")}`;
}

function payInputsLink(year: number): string {
  return `/tax/${year}?tab=angaben#arbeitslohn`;
}

/** „X € von Y € eigenem Geld zurück“: the payback read's own figures, nothing summed here. */
function MoneyBack({ payback }: { payback: Payback }) {
  const t = useT(assets);
  const kf = useKitFormat();
  if (payback.cash_back == null || payback.paid_in == null) return <OneLine>{t.moneyBackNone}</OneLine>;
  return <OneLine>{t.moneyBackOf(kf.euro(payback.cash_back), kf.euro(payback.paid_in))}</OneLine>;
}
