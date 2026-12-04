"use client";

// Anlagen › Immobilie's page and panels (phase 10 §7.14, mockup 33j version 11): the cards „Bei
// Verkauf“ (the profit of a sale in a chosen year, with year arrows), „Eigenkapital“, „Geld
// zurück“, „Eure Annahmen“ and „<Jahr> bisher“, each opening a panel in the hash with what the
// old screen showed there (the bridge, the year table, the levers, the scenarios, the actual
// year). Every figure is the server's: GET …/performance/actuals and …/performance/projection
// (the levers stay query parameters of the URL, D87; nothing is written until a scenario is
// saved), GET …/scenarios, GET /properties/payback and GET /assets/performance; the screen
// formats, links and lays out. „Bisher / Neu“ in the assumptions' panel is two projection reads,
// the saved one and the one with the changed levers, side by side.
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useId, useState, type ReactNode } from "react";

import { api, ok } from "@/api/client";
import type { Projection, Property, Scenario, TaxSourceRef, YearFigures } from "@/api/schemas";
import type { components } from "@/api/types";
import { DetailLayout, DetailPanel, useDetail, type Detail } from "@/components/DetailPanel";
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
  formatDateTime,
  formatMoney,
  isNegative,
  isRefused,
  isZero,
  type LeverParams,
  NO_LEVERS,
  orRefused,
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
  TaxLever,
  useStickyLoad,
  YearTable as FullYearTable,
} from "@/components/planning";
import { todayIso } from "@/components/format";
import { ActionDialog, Loading, Notice } from "@/components/ui";
import { useLoad, type Loaded } from "@/components/useLoad";
import { useFormat, useT } from "@/i18n";
import { assets } from "@/i18n/assets";
import { assetsProperty } from "@/i18n/assetsProperty";
import { common } from "@/i18n/common";
import { propertyPlanning } from "@/i18n/propertyPlanning";

import type { AssetsPerformance } from "./Performance";

import "./assetsParts.css";

type PropertyPayback = components["schemas"]["PropertyPayback"];
type Payback = Pick<PropertyPayback, "cash_back" | "paid_in"> & Partial<PropertyPayback>;

/** The panels' state in the URL hash, like every panel (D267). */
export const PROPERTY_DETAIL = "immobilie";
const SALE = "verkauf";
const ASSUMPTIONS = "annahmen";
const SCENARIOS = "szenario";
const MONEY = "geld";
const EQUITY = "eigenkapital";
const YEAR = "jahr";

const abs = (value: string) => value.replace(/^-/, "");

/** "2035-06-13" → „06.2035“ */
function monthYear(day: string): string {
  return `${day.slice(5, 7)}.${day.slice(0, 4)}`;
}

/** The profit's edge: amber while a sale is taxable, brown for a loss, green otherwise. */
function saleTone(profit: string, taxable: boolean): Tone {
  return taxable ? "warn" : isNegative(profit) ? "down" : "up";
}

export function PropertyScreen({
  property,
  properties,
  performance,
  payback,
  perProperty,
}: {
  property: Property;
  properties: Property[];
  performance: AssetsPerformance;
  /** The household's payback (one property) or this property's own row (several). */
  payback: Payback | null;
  perProperty: PropertyPayback[];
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
  // „Bisher“: the projection without the typed levers, read only while some are typed.
  const loadBase = useCallback(
    () =>
      overridden
        ? orRefused(
            ok(
              api.GET("/api/properties/{property_id}/performance/projection", {
                params: { path: { property_id: property.id }, query: { scenario_id: scenarioId } },
              }),
            ),
          )
        : Promise.resolve(null),
    [property.id, scenarioId, overridden],
  );
  const base = useLoad(loadBase);
  const loadScenarios = useCallback(
    () => ok(api.GET("/api/properties/{property_id}/scenarios", { params: { path: { property_id: property.id } } })),
    [property.id],
  );
  const scenarios = useLoad(loadScenarios);

  const actualsRefused = actuals.data !== undefined && isRefused(actuals.data);
  const actualYears = actuals.data !== undefined && !isRefused(actuals.data) ? actuals.data.years : undefined;
  const projected: Projection | undefined = projection.data !== undefined && !isRefused(projection.data) ? projection.data : undefined;
  const baseline: Projection | null = base.data != null && !isRefused(base.data) ? base.data : null;
  const showEquity = !multi;

  const sharedPanel = {
    property,
    projection: projected,
    actualYears,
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
      <SalePanel {...sharedPanel} projection={projected} label={property.label} backLabel={back} />
    ) : detail.id === ASSUMPTIONS && projected ? (
      <AssumptionsPanel {...sharedPanel} projection={projected} baseline={baseline} label={property.label} backLabel={back} />
    ) : detail.id === SCENARIOS && projected ? (
      <ScenarioPanel {...sharedPanel} projection={projected} label={property.label} backLabel={back} />
    ) : detail.id === MONEY ? (
      <MoneyBackPanel payback={payback} label={property.label} backLabel={back} detail={detail} projection={projected} />
    ) : detail.id === EQUITY && showEquity ? (
      <EquityPanel performance={performance} label={property.label} backLabel={back} detail={detail} />
    ) : detail.id === YEAR && actualYears ? (
      <YearPanel years={actualYears} property={property} label={property.label} backLabel={back} detail={detail} />
    ) : null;

  return (
    <DetailLayout panel={panel}>
      <CardStack>
        {multi ? (
          <>
            <div className="asset-cards">
              {properties.map((p) => {
                const own = perProperty.find((row) => row.property_id === p.id);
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
                    {own ? <MoneyBack payback={own} /> : null}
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
          {actualsRefused ? null : (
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
          {showEquity ? <EquityCard performance={performance} detail={detail} /> : null}
          <MoneyBackCard payback={payback} detail={detail} />
          {projected ? <AssumptionsCard projection={projected} scenarios={scenarios} overridden={overridden} detail={detail} /> : null}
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
        {sale.cagr != null ? <Chip tone={isNegative(sale.cagr) ? "down" : "up"}>{o.perYear(returnPercent(sale.cagr))}</Chip> : null}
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

/** „Eigenkapital“ (frame 1): the estimate less the loans, the net worth's own figures. */
function EquityCard({ performance, detail }: { performance: AssetsPerformance; detail: Detail }) {
  const o = useT(assetsProperty);
  const kf = useKitFormat();
  return (
    <Card variant="top" tone="kf" link={detail.linkProps(EQUITY)} className="prop-equity">
      <CardHead icon="E" more>
        {o.equity}
      </CardHead>
      <span className="k-big2" data-testid="property-equity">
        {kf.euro(performance.property_equity_eur)}
      </span>
      <RowList>
        <FigureRow label={o.equityValue} figure={kf.euro(performance.property_estimate_eur)} />
        <FigureRow label={o.equityLoan} figure={kf.euro(performance.property_loans_eur)} />
      </RowList>
    </Card>
  );
}

/** „Geld zurück“ (frame 1): what has come back and its share of the own money put in. */
function MoneyBackCard({ payback, detail }: { payback: Payback | null; detail: Detail }) {
  const o = useT(assetsProperty);
  const a = useT(assets);
  const kf = useKitFormat();
  const f = useFormat();
  if (!payback || payback.cash_back == null || payback.paid_in == null) {
    return (
      <Card variant="top" tone="kc" label={o.moneyBack} className="prop-money">
        <CardHead icon="G">{o.moneyBack}</CardHead>
        <OneLine>{a.moneyBackNone}</OneLine>
      </Card>
    );
  }
  const percent = payback.percent != null ? (f.locale === "de" ? `${f.decimal(payback.percent)} %` : `${f.decimal(payback.percent)}%`) : null;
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

/** „Eure Annahmen“ (frame 1): the three levers and which scenario they come from. */
function AssumptionsCard({
  projection,
  scenarios,
  overridden,
  detail,
}: {
  projection: Projection;
  scenarios: Loaded<Scenario[]>;
  overridden: boolean;
  detail: Detail;
}) {
  const o = useT(assetsProperty);
  const t = useT(propertyPlanning);
  const levers = projection.scenario;
  const standard = scenarios.data?.find((s) => s.is_default);
  return (
    <Card variant="top" tone="kb" link={detail.linkProps(ASSUMPTIONS)} className="prop-assumptions">
      <CardHead icon="A" more>
        {o.assumptions}
      </CardHead>
      <RowList>
        <FigureRow label={t.valueGrowth} figure={ratePercent(levers.value_growth, 1)} />
        <FigureRow label={t.rentGrowth} figure={ratePercent(levers.rent_growth, 1)} />
        <FigureRow label={o.sale} figure={levers.sale_year} />
      </RowList>
      <span className="prop-moneyline">
        {overridden ? <Chip tone="warn">{o.assumptionsChanged}</Chip> : null}
        {standard ? <Chip tone="up">{o.standard}</Chip> : null}
        {standard ? <OneLine>{o.scenarioWord}</OneLine> : null}
      </span>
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

/** The sale's panel (frame 6): where the profit comes from as one calculation, the tax of the
 * sale, the sale in figures, the equity year by year and the full year table. */
function SalePanel({ property, projection, actualYears, detail, label, backLabel }: PanelProps) {
  const o = useT(assetsProperty);
  const t = useT(propertyPlanning);
  const kf = useKitFormat();
  const sale = projection.sale;
  const taxable = sale.tax_free_from != null && sale.taxable;
  const lines: CalcLine[] = (sale.bridge ?? []).map((row, index) => {
    const name =
      row.key === "appreciation"
        ? t.bridgeAppreciation
        : row.key === "loan_paid_down"
          ? t.bridgeLoanPaidDown
          : row.key === "cash_flow"
            ? t.bridgeCashFlow
            : row.key === "buying_costs"
              ? t.bridgeBuyingCosts
              : row.key === "selling_costs"
                ? t.bridgeSellingCosts
                : `${t.bridgeSaleTax}${!sale.taxable ? t.taxFreeAfterTen : ""}`;
    const negative = isNegative(row.amount);
    return {
      op: index === 0 ? "" : negative ? "−" : "+",
      label: name,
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
        eyebrow={o.saleEyebrow(label, projection.scenario.sale_year)}
        tone={saleTone(sale.profit, taxable)}
        number={kf.signedEuro(sale.profit)}
        sub={sale.cagr != null ? o.onEquity(returnPercent(sale.cagr)) : undefined}
      />
      <PanelBody>
        <PanelStep title={t.bridgeTitle}>
          <Calc lines={lines} label={t.bridgeTitle} />
        </PanelStep>
        <PanelStep title={o.saleTaxAndDay}>
          <SaleBanner sale={sale} propertyId={property.id} />
        </PanelStep>
        <PanelStep title={o.saleInNumbers}>
          <RowList>
            <FigureRow label={t.salePrice(projection.scenario.sale_year)} sub={t.purchasePrice(kf.euro(property.purchase_price))} figure={kf.euro(sale.value)} />
            <FigureRow label={t.cashAfterTax} sub={t.allYears} figure={kf.signedEuro(cashFlow?.amount)} />
            <FigureRow label={t.proceeds} sub={t.proceedsSub(kf.euro(sale.sale_tax), kf.euro(sale.loan_balance))} figure={kf.signedEuro(sale.net_proceeds)} />
            <FigureRow label={o.returnLabel} sub={o.onInitialEquity(kf.euro(sale.initial_equity))} figure={returnPercent(sale.cagr)} />
            {sale.irr != null ? <FigureRow label={o.irrLabel} figure={returnPercent(sale.irr)} /> : null}
          </RowList>
        </PanelStep>
        <PanelStep title={o.equity}>
          <EquityBars years={projection.years} />
        </PanelStep>
        <PanelStep title={o.yearByYear}>
          <FullYearTable actualYears={actualYears ?? []} projection={projection} propertyId={property.id} />
        </PanelStep>
      </PanelBody>
    </DetailPanel>
  );
}

/** One lever as „name − value +“ (frame 5): a tap moves a rate by 0,5 percentage points or the
 * sale by a year, in the URL; the screen refetches. */
function Lever({
  group,
  name,
  value,
  lowerLabel,
  raiseLabel,
  lowerDisabled,
  raiseDisabled,
  onLower,
  onRaise,
  note,
}: {
  group: string;
  name: string;
  value: ReactNode;
  lowerLabel: string;
  raiseLabel: string;
  lowerDisabled: boolean;
  raiseDisabled: boolean;
  onLower: () => void;
  onRaise: () => void;
  note?: ReactNode;
}) {
  return (
    <div className="prop-lever" role="group" aria-label={group}>
      <span className="prop-lever-name">
        {name}
        {note ? <span className="prop-lever-note">{note}</span> : null}
      </span>
      <span className="prop-lever-control">
        <button type="button" aria-label={lowerLabel} disabled={lowerDisabled} onClick={onLower}>
          −
        </button>
        <b>{value}</b>
        <button type="button" aria-label={raiseLabel} disabled={raiseDisabled} onClick={onRaise}>
          +
        </button>
      </span>
    </div>
  );
}

/** „Eure Annahmen“ (frames 5 to 5c): the three levers with − and +, the result under them (the
 * main number follows every tap), the saved result against the changed one, the tax rate and
 * the scenarios. Nothing is saved until „Szenario speichern“. */
function AssumptionsPanel({
  property,
  projection,
  baseline,
  scenarios,
  overridden,
  detail,
  busy,
  label,
  backLabel,
  onSaved,
  onReset,
  onLevers,
}: PanelProps & { baseline: Projection | null }) {
  const o = useT(assetsProperty);
  const t = useT(propertyPlanning);
  const c = useT(common);
  const kf = useKitFormat();
  const levers = projection.scenario;
  const sale = projection.sale;
  const taxable = sale.tax_free_from != null && sale.taxable;
  const thisYear = Number(todayIso().slice(0, 4));
  const purchaseYear = property.purchase_date ? Number(property.purchase_date.slice(0, 4)) : null;
  const currentDefault = scenarios.data?.find((s) => s.is_default);
  const lowerGrowth = stepRate(levers.value_growth, -1);
  const higherGrowth = stepRate(levers.value_growth, 1);
  const lowerRent = stepRate(levers.rent_growth, -1);
  const higherRent = stepRate(levers.rent_growth, 1);
  const compare = baseline ? [baseline.sale, sale] : null;
  return (
    <DetailPanel title={o.saleTitle(levers.sale_year)} backLabel={backLabel} onClose={detail.close}>
      <PanelHead
        eyebrow={o.assumptionsEyebrow(label)}
        tone={saleTone(sale.profit, taxable)}
        number={kf.signedEuro(sale.profit)}
        chips={sale.cagr != null ? <Chip>{o.perYear(returnPercent(sale.cagr))}</Chip> : undefined}
      />
      <PanelBody>
        <PanelStep title={o.leversTitleUnchanged}>
          <div className="prop-levers">
            <Lever
              group={t.valueGrowthLabel}
              name={t.valueGrowth}
              value={ratePercent(levers.value_growth, 1)}
              lowerLabel={t.lowerLever(t.valueGrowth)}
              raiseLabel={t.raiseLever(t.valueGrowth)}
              lowerDisabled={busy || lowerGrowth === null}
              raiseDisabled={busy || higherGrowth === null}
              onLower={() => lowerGrowth && onLevers({ valueGrowth: lowerGrowth })}
              onRaise={() => higherGrowth && onLevers({ valueGrowth: higherGrowth })}
            />
            <Lever
              group={t.rentGrowthLabel}
              name={t.rentGrowth}
              value={ratePercent(levers.rent_growth, 1)}
              lowerLabel={t.lowerLever(t.rentGrowth)}
              raiseLabel={t.raiseLever(t.rentGrowth)}
              lowerDisabled={busy || lowerRent === null}
              raiseDisabled={busy || higherRent === null}
              onLower={() => lowerRent && onLevers({ rentGrowth: lowerRent })}
              onRaise={() => higherRent && onLevers({ rentGrowth: higherRent })}
            />
            <Lever
              group={t.saleAfter}
              name={o.sale}
              value={levers.sale_year}
              lowerLabel={t.sellEarlier}
              raiseLabel={t.sellLater}
              lowerDisabled={busy || levers.sale_year - 1 <= thisYear}
              raiseDisabled={busy || levers.sale_year + 1 > 2100}
              onLower={() => onLevers({ saleYear: levers.sale_year - 1 })}
              onRaise={() => onLevers({ saleYear: levers.sale_year + 1 })}
              note={taxable ? <Chip tone="warn">{o.becomesTaxable}</Chip> : purchaseYear !== null ? t.saleOn(kf.shortDay(sale.sale_date)) : undefined}
            />
          </div>
          {overridden ? <PanelNote>{t.changedUnsaved}</PanelNote> : null}
        </PanelStep>
        {compare ? (
          <PanelStep title={o.whatChanges}>
            <div className="prop-compare" role="table" aria-label={o.whatChanges}>
              <div role="row" className="prop-compare-head">
                <span role="columnheader" />
                <b role="columnheader">{o.before}</b>
                <b role="columnheader">{o.after}</b>
              </div>
              {(
                [
                  [o.rowPrice, kf.euro(compare[0]?.value), kf.euro(compare[1]?.value)],
                  [o.rowProfit, kf.signedEuro(compare[0]?.profit), kf.signedEuro(compare[1]?.profit)],
                  [o.rowReturn, returnPercent(compare[0]?.cagr), returnPercent(compare[1]?.cagr)],
                  [o.rowTax, kf.euro(compare[0]?.sale_tax), kf.euro(compare[1]?.sale_tax)],
                ] as const
              ).map(([name, before, after]) => (
                <div role="row" key={name}>
                  <span role="rowheader">{name}</span>
                  <b role="cell">{before}</b>
                  <b role="cell">{after}</b>
                </div>
              ))}
            </div>
            <RowList>
              <LinkRow link={detail.linkProps(SALE)} label={o.howWeCalculate} />
            </RowList>
          </PanelStep>
        ) : null}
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
        <PanelStep title={o.alsoCounted}>
          <TaxLever year={projection.years[0]} propertyId={property.id} />
          <RowList>
            <LinkRow
              link={detail.linkProps(SCENARIOS)}
              label={o.scenarioRow}
              figure={currentDefault?.name ?? o.noScenarioDefault}
              figureSub={scenarios.data ? o.scenariosSaved(scenarios.data.length) : undefined}
            />
          </RowList>
          <AssumptionsFooter projection={projection} />
        </PanelStep>
        <span className="visually-hidden">{c.save}</span>
      </PanelBody>
    </DetailPanel>
  );
}

/** „Szenario“ (frame 10): each saved scenario with its three levers; the one that is the default
 * counts in the goal and the plan. Tapping „Anzeigen“ shows a scenario on this page. */
function ScenarioPanel({ property, projection, scenarios, overridden, detail, backLabel, label, onShow, onSaved }: PanelProps) {
  const o = useT(assetsProperty);
  const t = useT(propertyPlanning);
  const currentDefault = scenarios.data?.find((s) => s.is_default);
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
                <ul className="prop-scenarios" aria-label={o.savedList}>
                  {list.map((scenario) => {
                    const shown = projection.scenario_id === scenario.id;
                    return (
                      <li key={scenario.id}>
                        <span className="prop-scenario-name">
                          <b>{scenario.name}</b>
                          {scenario.is_default ? <span className="badge">{t.badgeDefault}</span> : null}
                          {shown ? <span className="badge badge-muted">{overridden ? t.shownChanged : t.shown}</span> : null}
                          <span className="muted">
                            {ratePercent(scenario.levers.value_growth, 1)} · {ratePercent(scenario.levers.rent_growth, 1)} · {scenario.levers.sale_year} ·{" "}
                            {formatDateTime(scenario.recorded_at)}
                          </span>
                        </span>
                        <button type="button" className="link" onClick={() => onShow(scenario.id)} disabled={shown && !overridden}>
                          {t.show}
                        </button>
                      </li>
                    );
                  })}
                </ul>
              )
            }
          </Loading>
          <Footnotes notes={[{ text: o.scenarioNote }]} />
        </PanelStep>
        <PanelStep title={t.saveScenario}>
          <ActionDialog label={t.saveScenario} title={t.saveScenario} buttonClass="k-btn">
            {(close) => (
              <SaveScenarioForm
                propertyId={property.id}
                levers={projection.scenario}
                currentDefault={currentDefault}
                onSaved={(created) => {
                  close();
                  onSaved(created);
                }}
              />
            )}
          </ActionDialog>
        </PanelStep>
      </PanelBody>
    </DetailPanel>
  );
}

/** „Geld zurück“ (frames 8 and 8b): what was put in, what has come back and when all of it is
 * back: the year the cash alone repays it, or the sale year when only the sale does. */
function MoneyBackPanel({
  payback,
  label,
  backLabel,
  detail,
  projection,
}: {
  payback: Payback | null;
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
  const years = (payback.years ?? []).filter((year) => year.kind !== "projected");
  const came: CalcLine[] = years.map((year, index) => ({
    op: index === 0 ? "" : isNegative(year.net_cash) ? "−" : "+",
    label: o.netCashYear(year.year, year.kind === "actual_partial"),
    value: index === 0 ? kf.signedEuro(year.net_cash) : kf.euro(abs(year.net_cash)),
    key: String(year.year),
  }));
  const expected = payback.expected_tax_refund != null && !isZero(payback.expected_tax_refund) ? payback.expected_tax_refund : null;
  if (expected != null) {
    came.push({ op: "=", label: o.backSoFar, value: kf.euro(payback.arrived ?? payback.cash_back), key: "arrived" });
    came.push({ op: isNegative(expected) ? "−" : "+", label: isNegative(expected) ? o.expectedPayment : o.expectedRefund, value: kf.euro(abs(expected)), key: "expected" });
    came.push({ op: "=", label: o.backTotal, value: kf.euro(payback.cash_back), key: "total" });
  } else {
    came.push({ op: "=", label: o.backTotal, value: kf.euro(payback.cash_back), key: "total" });
  }
  const saleYear = payback.sale_year ?? projection?.scenario.sale_year ?? null;
  return (
    <DetailPanel title={o.moneyBack} backLabel={backLabel} onClose={detail.close}>
      <PanelHead eyebrow={label} tone="kc" number={kf.euro(payback.cash_back)} sub={o.moneyBackOf(kf.euro(payback.paid_in))} />
      <PanelBody>
        <PanelStep title={o.stepPutIn}>
          <Calc lines={[{ op: "=", label: o.yourMoney, value: kf.euro(payback.paid_in), key: "paid" }]} label={o.stepPutIn} />
        </PanelStep>
        <PanelStep title={o.stepCameBack}>
          <Calc lines={came} label={o.stepCameBack} />
        </PanelStep>
        <PanelStep title={o.stepWhenBack}>
          <RowList>
            {payback.break_even_year != null ? (
              <FigureRow label={`${o.withoutSale} · ${payback.break_even_year}`} sub={o.backAtAssumptions} />
            ) : saleYear != null ? (
              <FigureRow label={`${o.withSale} · ${saleYear}`} sub={o.backAtAssumptions} />
            ) : null}
            {payback.sale_today ? (
              <FigureRow label={o.saleToday} sub={o.saleTodayBrings(kf.euro(payback.sale_today.net_proceeds))} figure={kf.signedEuro(payback.sale_today.profit)} />
            ) : null}
          </RowList>
        </PanelStep>
      </PanelBody>
    </DetailPanel>
  );
}

/** „Eigenkapital“ (frame 9): the estimate less the loans today, the net worth's own figure. */
function EquityPanel({ performance, label, backLabel, detail }: { performance: AssetsPerformance; label: string; backLabel: string; detail: Detail }) {
  const o = useT(assetsProperty);
  const kf = useKitFormat();
  const lines: CalcLine[] = [
    {
      op: "",
      label: (
        <>
          {o.yourEstimate}
          <sup className="k-fn">1</sup>
        </>
      ),
      value: kf.euro(performance.property_estimate_eur),
      key: "estimate",
    },
    { op: "−", label: o.loanToday, value: kf.euro(performance.property_loans_eur), key: "loans" },
    { op: "=", label: o.equity, value: kf.euro(performance.property_equity_eur), key: "equity" },
  ];
  return (
    <DetailPanel title={o.equity} backLabel={backLabel} onClose={detail.close}>
      <PanelHead eyebrow={label} tone="kf" number={kf.euro(performance.property_equity_eur)} sub={o.equityToday} />
      <PanelBody>
        <PanelStep title={o.stepEquityToday}>
          <Calc lines={lines} label={o.stepEquityToday} />
          <Footnotes notes={[{ n: 1, text: o.fnEstimate }]} />
        </PanelStep>
      </PanelBody>
    </DetailPanel>
  );
}

/** „<Jahr> bisher“ (frame 11): the rent in, the spending out and the tax effect give the cash the
 * flat left this year; step 2 is the part of the payments that paid the loan down. */
function YearPanel({
  years,
  property,
  label,
  backLabel,
  detail,
}: {
  years: YearFigures[];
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
  const flowed: CalcLine[] = [
    { op: "", label: t.rent, value: kf.euro(year.rent_in), key: "rent" },
    { op: "−", label: t.spending, value: kf.euro(year.cash_out), key: "out" },
  ];
  if (effect) {
    flowed.push({
      op: isNegative(effect.effect) ? "+" : "−",
      label: estimated ? t.taxEffectEstimated : t.taxEffect,
      value: kf.euro(abs(effect.effect)),
      key: "tax",
    });
  }
  flowed.push({ op: "=", label: t.netCash, value: kf.signedEuro(year.net_cash), key: "net" });
  const notes = [
    { text: `${t.spending}: ${t.spendingSub}` },
    ...(effect
      ? [{ text: [isZero(effect.effect) ? null : isNegative(effect.effect) ? t.lessTax : t.moreTax, year.taxable_result != null ? t.result(kf.signedEuro(year.taxable_result)) : null, rateText(t, effect)].filter(Boolean).join(" · ") }]
      : []),
    { text: t.umlagen(formatMoney(year.umlagen_in), formatMoney(year.umlagen_out), formatMoney(year.umlagen_net)) + (isZero(year.other_income) ? "" : t.otherIncome(formatMoney(year.other_income))) },
  ];
  const sources: TaxSourceRef[] = year.sources ?? [];
  return (
    <DetailPanel title={title} backLabel={backLabel} onClose={detail.close}>
      <PanelHead eyebrow={o.yearEyebrow(label, year.year)} tone="up" number={kf.signedEuro(year.net_cash)} sub={o.netCashLine(kf.euro(year.principal_repaid))} />
      <PanelBody>
        <PanelStep title={o.stepFlowedPlain}>
          <Calc lines={flowed} label={o.stepFlowedPlain} />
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
          <Calc lines={[{ op: "=", label: o.repaidInPayment, value: kf.euro(year.principal_repaid), key: "principal" }]} label={o.stepBelongs} />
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
