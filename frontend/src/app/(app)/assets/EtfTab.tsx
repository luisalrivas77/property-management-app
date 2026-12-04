"use client";

// Anlagen › ETF in the redesign (phase 10 §7.14, mockup 33g version 22): „ETF“ as the main card
// with its bar split by depot, „Wertentwicklung · ETF“ (the gain since the start and the yearly
// return, GET /assets/performance), one card per depot, this year's Ausschüttungen, the savings
// plans into a depot (GET /household-plan's detected plans) and the depots' documents. Every card
// that has more opens a side panel with „›“ (rule 7); the panels are cards too (rule 9) and a
// list over five rows folds (rule 10). Every euro is the server's (principle 1): nothing is summed
// here, and a „=“ row is drawn only when the server's parts add up (sumsTo).
//
// Since phase 10 D280 Anteile, Kurs and Wert are the Übersicht's (the net worth's valuation,
// D167): the newest stored daily price with its source and day; a fund whose report disagrees
// with the booked trades has no value (D165 (3)), and a fund no daily source prices shows „Kurs
// aus dem Bericht vom …“ with the badge „kein Tageskurs“ (D174 (4)). The report's own price and
// value appear only as the check in the fund's panel (D267).
//
// Panels (hash `#d-<kind>-<id>`): `depot` (a depot, by account id) and `fonds` (a fund,
// `<account>~<asset>`) as before the redesign; `etf-gesamt` the main card, `rendite-etf` the
// performance card (Übersicht's „Plan“ links here), `ausschuettungen-jahr`, `sparplaene-alle` and
// `depotdokumente-alle`.
import Link from "next/link";
import { useCallback } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import { DetailLayout, DetailPanel, useDetail } from "@/components/DetailPanel";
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
  LinkCard,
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
import { DOCUMENT_SUBTYPE } from "@/components/labels";
import { sumsTo } from "@/components/reserveView";
import { Loading } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { useFormat, useT, type Formatter, type Translation } from "@/i18n";
import { assets } from "@/i18n/assets";
import { etfText } from "@/i18n/etfTab";

import { type AssetsPerformance, loadPerformance, type PortfolioPerformance } from "./Performance";
import {
  type BarPart,
  depotClass,
  FoldedRows,
  PaymentRows,
  PerformanceCard,
  PerformancePanel,
  PerformanceSteps,
  SplitBar,
} from "./PerformanceParts";
import { priceText, readingLabel } from "./words";

import "./etf.css";

type T = Translation<(typeof assets)["de"]>;
type EtfOverview = components["schemas"]["EtfToday"];
type EtfAccount = components["schemas"]["EtfAccountToday"];
type EtfPosition = components["schemas"]["EtfPositionToday"];
type DepotDocumentStatus = components["schemas"]["DepotDocumentStatus"];
type DocumentSubtype = components["schemas"]["DocumentSubtype"];
type HouseholdPlan = components["schemas"]["HouseholdPlan"];

export function EtfTab() {
  const load = useCallback(async () => {
    const [etf, performance, plan] = await Promise.all([
      ok(api.GET("/api/assets/etf")),
      loadPerformance(),
      // „Sparpläne“ only; the tab shows without it (a plan needs three closed months).
      ok(api.GET("/api/household-plan")).catch(() => null),
    ]);
    return { etf, performance, plan };
  }, []);
  const state = useLoad(load);
  return <Loading state={state}>{(data) => <Etf {...data} />}</Loading>;
}

const fundKey = (accountId: string, assetId: string) => `${accountId}~${assetId}`;

/** A figure's sign as a tone: a loss is red, anything else green. */
function isLoss(value: string | null | undefined): boolean {
  return value != null && value.startsWith("-");
}

/** units × price = value to the cent, on decimal strings (never a JS number), so the panel's „=“
 * row is drawn only when it holds. */
function productHolds(units: string, price: string, total: string): boolean {
  const parse = (value: string): [bigint, number] | null => {
    const match = /^(-?)(\d+)(?:\.(\d+))?$/.exec(value);
    if (!match) return null;
    const frac = match[3] ?? "";
    const whole = BigInt(`${match[1]}${match[2]}${frac}`);
    return [whole, frac.length];
  };
  const a = parse(units);
  const b = parse(price);
  const c = parse(total);
  if (!a || !b || !c) return false;
  const scale = a[1] + b[1];
  const product = a[0] * b[0];
  // Compare to the cent: bring the product and the total to two decimals, rounding half up.
  const toCents = (value: bigint, decimals: number): bigint => {
    if (decimals <= 2) return value * 10n ** BigInt(2 - decimals);
    const divisor = 10n ** BigInt(decimals - 2);
    const half = divisor / 2n;
    return value >= 0n ? (value + half) / divisor : -((-value + half) / divisor);
  };
  return toCents(product, scale) === toCents(c[0], c[1]);
}

function Etf({ etf, performance, plan }: { etf: EtfOverview; performance: AssetsPerformance; plan: HouseholdPlan | null }) {
  const t = useT(assets);
  const e = useT(etfText);
  const depot = useDetail("depot");
  const fund = useDetail("fonds");
  const total = useDetail("etf");
  const perf = useDetail("rendite");
  const dist = useDetail("ausschuettungen");
  const plans = useDetail("sparplaene");
  const docs = useDetail("depotdokumente");
  const accounts = etf.accounts ?? [];
  // The depots, largest first (33g frame 4b); the colours follow this order.
  const portfolios = (performance.portfolios ?? [])
    .filter((portfolio) => portfolio.kind === "depot")
    .sort((a, b) => Number(b.figures.value_eur) - Number(a.figures.value_eur));
  const colourOf = (accountId: string) => depotClass(Math.max(0, portfolios.findIndex((p) => p.account_id === accountId)));
  const selectedFund = accounts
    .flatMap((account) => (account.positions ?? []).map((position) => ({ account, position })))
    .find(({ account, position }) => fundKey(account.account_id, position.asset_id) === fund.id);
  const selectedDepot = portfolios.find((portfolio) => portfolio.account_id === depot.id);
  const depotAccount = selectedDepot ? accounts.find((account) => account.account_id === selectedDepot.account_id) : undefined;
  const savingPlans = (plan?.plans ?? []).filter((row) => row.asset_class === "depot");
  const documents = etf.documents ?? [];
  let panel = null;
  if (selectedFund) {
    panel = (
      <DetailPanel
        title={selectedFund.position.name}
        backLabel={selectedFund.account.label}
        onClose={() => depot.open(selectedFund.account.account_id)}
      >
        <FundPanel account={selectedFund.account} position={selectedFund.position} />
      </DetailPanel>
    );
  } else if (selectedDepot) {
    panel = (
      <DetailPanel title={selectedDepot.label} backLabel={e.back} onClose={depot.close}>
        <DepotPanel
          portfolio={selectedDepot}
          account={depotAccount}
          fundLink={(assetId) => fund.linkProps(fundKey(selectedDepot.account_id, assetId))}
        />
      </DetailPanel>
    );
  } else if (total.id) {
    panel = (
      <DetailPanel title={e.title} backLabel={e.back} onClose={total.close}>
        <EtfPanel performance={performance} portfolios={portfolios} />
      </DetailPanel>
    );
  } else if (perf.id) {
    panel = (
      <DetailPanel title={e.perfTitle.split(" · ")[0] ?? e.perfTitle} backLabel={e.back} onClose={perf.close}>
        <PerformancePanel figures={performance.etf} portfolios={portfolios} eyebrow={e.eyebrow} />
      </DetailPanel>
    );
  } else if (dist.id) {
    panel = (
      <DetailPanel title={t.distributionsTitle(performance.distributions_year)} backLabel={e.back} onClose={dist.close}>
        <DistributionsPanel performance={performance} />
      </DetailPanel>
    );
  } else if (plans.id) {
    panel = (
      <DetailPanel title={t.savingsPlansTitle} backLabel={e.back} onClose={plans.close}>
        <PlansPanel plans={savingPlans} accounts={accounts} />
      </DetailPanel>
    );
  } else if (docs.id) {
    panel = (
      <DetailPanel title={e.docsTitle} backLabel={e.back} onClose={docs.close}>
        <DocumentsPanel documents={documents} />
      </DetailPanel>
    );
  }
  if (accounts.length === 0) {
    return (
      <DetailLayout panel={panel}>
        <CardStack>
          <NoDepot />
          <DocumentsCard documents={documents} link={docs.linkProps("alle")} />
        </CardStack>
      </DetailLayout>
    );
  }
  return (
    <DetailLayout panel={panel}>
      <div className="etf-cols">
        <CardStack>
          <MainCard performance={performance} portfolios={portfolios} link={total.linkProps("gesamt")} />
          <PerformanceCard
            title={e.perfTitle}
            icon="W"
            figures={performance.etf}
            portfolios={portfolios}
            link={perf.linkProps("etf")}
          />
        </CardStack>
        <CardStack label={t.positions}>
          {portfolios.map((portfolio) => (
            <DepotCard
              key={portfolio.account_id}
              portfolio={portfolio}
              account={accounts.find((account) => account.account_id === portfolio.account_id)}
              colour={colourOf(portfolio.account_id)}
              link={depot.linkProps(portfolio.account_id)}
            />
          ))}
          <DistributionsCard performance={performance} link={dist.linkProps("jahr")} />
          <PlansCard plans={savingPlans} link={plans.linkProps("alle")} />
          <DocumentsCard documents={documents} link={docs.linkProps("alle")} />
        </CardStack>
      </div>
    </DetailLayout>
  );
}

/** Frame 4: no depot yet: one card and one button, the depot is made from its statement. */
function NoDepot() {
  const e = useT(etfText);
  return (
    <>
      <Card variant="top" tone="kf" label={e.title}>
        <CardHead icon="E">{e.title}</CardHead>
        <span className="k-big2">{e.noDepotTitle}</span>
        <OneLine>{e.noDepotLine}</OneLine>
        <Buttons>
          <Button link={{ href: "/documents" }}>{e.uploadStatement}</Button>
        </Buttons>
      </Card>
      <LinkCard link={{ href: "/accounts" }} label={e.createDepotByHand} sub={e.createDepotWhere} />
    </>
  );
}

// --- the main card (frame 1, 4b, 4c) --------------------------------------------------------

/** „ETF“: the total, its bar split by depot (the two largest, the rest in grey), the stand. */
function MainCard({
  performance,
  portfolios,
  link,
}: {
  performance: AssetsPerformance;
  portfolios: PortfolioPerformance[];
  link: ReturnType<ReturnType<typeof useDetail>["linkProps"]>;
}) {
  const t = useT(assets);
  const e = useT(etfText);
  const kf = useKitFormat();
  const keep = portfolios.length > 3 ? 2 : portfolios.length;
  const parts: BarPart[] = portfolios.slice(0, keep).map((portfolio, index) => ({
    key: portfolio.account_id,
    label: portfolio.label,
    value: portfolio.figures.value_eur,
    figure: kf.euro(portfolio.figures.value_eur),
    colour: depotClass(index),
  }));
  const rest = portfolios.slice(keep);
  if (rest.length > 0) {
    parts.push({
      key: "rest",
      label: e.moreDepots(rest.length),
      value: String(rest.reduce((sum, portfolio) => sum + Math.max(0, Number(portfolio.figures.value_eur)), 0)),
    });
  }
  return (
    <Card variant="top" tone="kf" link={{ ...link, "aria-label": t.etfTotal }} className="k-maincard">
      <CardHead icon="E" more>
        {e.title}
      </CardHead>
      <span className="k-xl" data-testid="etf-total">
        {kf.euro(performance.etf.value_eur)}
      </span>
      <SplitBar parts={parts} label={t.depotsCount(portfolios.length)} />
      <span className="k-foot">
        <span>{t.depotsCount(portfolios.length)}</span>
        <span>{kf.asOf(kf.shortDay(performance.as_of))}</span>
      </span>
    </Card>
  );
}

/** Frame 5: the depots add up to the main number; the cash they hold and the price sources are
 * the footnotes. The gain is not repeated here, it has one place, the Wertentwicklung panel. */
function EtfPanel({ performance, portfolios }: { performance: AssetsPerformance; portfolios: PortfolioPerformance[] }) {
  const t = useT(assets);
  const e = useT(etfText);
  const kf = useKitFormat();
  const lines: CalcLine[] = portfolios.map((portfolio, index) => ({
    key: portfolio.account_id,
    op: index === 0 ? "" : "+",
    label: portfolio.label,
    value: kf.euro(portfolio.figures.value_eur),
  }));
  if (sumsTo(portfolios.map((portfolio) => portfolio.figures.value_eur), performance.etf.value_eur)) {
    lines.push({ key: "sum", op: "=", label: e.title, value: kf.euro(performance.etf.value_eur) });
  }
  return (
    <>
      <PanelHead eyebrow={e.eyebrow} number={kf.euro(performance.etf.value_eur)} tone="kf" />
      <PanelBody>
        <PanelStep title={`1 · ${e.etfStep1}`}>
          <Calc lines={lines} label={e.etfStep1} />
          <Footnotes notes={[{ text: e.etfNoteCash }, { text: t.dailyHint }]} />
        </PanelStep>
      </PanelBody>
    </>
  );
}

// --- a depot (frames 1, 2, 7) ---------------------------------------------------------------

/** What a depot's funds need: how many have no price, how many have a report that disagrees. */
function fundAttention(account: EtfAccount | undefined): { noPrice: number; check: number } {
  const positions = account?.positions ?? [];
  return {
    noPrice: positions.filter((position) => position.not_valued_reason === "price.no_source").length,
    check: positions.filter((position) => position.not_valued_reason === "valuation.not_valued").length,
  };
}

/** The cash line of a depot's card: its one cash balance, when it has exactly one. */
function singleCash(account: EtfAccount | undefined): string | null {
  const cash = (account?.cash ?? []).filter((line) => line.value_eur != null && !line.in_transit);
  return cash.length === 1 ? (cash[0]?.value_eur ?? null) : null;
}

function initial(label: string): string {
  const word = label.trim().split(/\s+/).pop() ?? label;
  return (word[0] ?? "D").toUpperCase();
}

function DepotCard({
  portfolio,
  account,
  colour,
  link,
}: {
  portfolio: PortfolioPerformance;
  account: EtfAccount | undefined;
  colour: string;
  link: ReturnType<ReturnType<typeof useDetail>["linkProps"]>;
}) {
  const t = useT(assets);
  const e = useT(etfText);
  const f = useFormat();
  const kf = useKitFormat();
  const figures = portfolio.figures;
  const gain = figures.gain_eur;
  const cash = singleCash(account);
  const funds = (account?.positions ?? []).length;
  const attention = fundAttention(account);
  const unpriced = (portfolio.flows ?? []).filter((flow) => flow.amount_eur == null && flow.asset_id).length;
  const todo = portfolio.waiting
    ? t.gainWaiting
    : portfolio.unbooked_lines > 0
      ? t.unbookedLines(portfolio.unbooked_lines)
      : unpriced > 0
        ? t.gainUnpriced(unpriced)
        : figures.unvalued_positions > 0
          ? t.gainUnvalued(figures.unvalued_positions)
          : null;
  const warns = [
    attention.noPrice > 0 ? e.fundsPriceMissing(attention.noPrice) : null,
    attention.check > 0 ? e.fundsCheck(attention.check) : null,
    todo,
  ].filter((line): line is string => line != null);
  return (
    <Card variant="top" className={colour} link={{ ...link, "aria-label": portfolio.label }}>
      <CardHead icon={initial(portfolio.label)} more>
        {portfolio.label}
      </CardHead>
      <span className="k-big">{kf.euro(figures.value_eur)}</span>
      <span className="k-chips">
        {gain != null ? (
          <>
            <Chip tone={isLoss(gain) ? "down" : "up"}>{e.gainChip(kf.signedEuro(gain))}</Chip>
            {figures.yearly_return != null ? <Chip nb>{`${percent(f, figures.yearly_return)} ${e.perYear}`}</Chip> : null}
          </>
        ) : (
          <Chip tone="warn">{e.gainOpenChip}</Chip>
        )}
      </span>
      <OneLine>{[e.fundsCount(funds), cash != null ? e.cashPart(kf.euro(cash)) : null].filter(Boolean).join(" · ")}</OneLine>
      {warns.map((line) => (
        <span key={line} className="etf-warn">
          {line}
        </span>
      ))}
    </Card>
  );
}

function percent(f: Formatter, ratio: string): string {
  return f.percent((Math.round(Number(ratio) * 1000) / 1000).toFixed(3));
}

/** A fund's value for a row: the value today, „nicht bewertet“ with a server reason, else „–“. */
function valueText(t: T, f: Formatter, position: EtfPosition): string {
  if (position.value_today_eur != null) return f.money(position.value_today_eur);
  return position.not_valued_reason ? t.notValued : "–";
}

/**
 * Why a fund shows no value, as a plain to-do (principle 7), by the server's reason only; "" when
 * it has a value or no reason (a fund sold in full).
 */
function valueNote(t: T, f: Formatter, position: EtfPosition): string {
  if (position.value_today_eur != null) return "";
  if (position.not_valued_reason === "valuation.not_valued") {
    return position.report_on ? t.noteReportMismatch(f.date(position.report_on)) : t.noteReportMismatchUndated;
  }
  if (position.not_valued_reason === "price.no_source") return t.noteNoPrice;
  return "";
}

/** The funds that need attention first, then by value (frame 7b). */
function orderFunds(positions: EtfPosition[]): EtfPosition[] {
  const flagged = (position: EtfPosition) => (position.not_valued_reason ? 0 : 1);
  return [...positions].sort(
    (a, b) => flagged(a) - flagged(b) || Number(b.value_today_eur ?? 0) - Number(a.value_today_eur ?? 0),
  );
}

type LinkProps = ReturnType<ReturnType<typeof useDetail>["linkProps"]>;

/** A depot's panel (frame 7): its funds with its cash (adding up to the main number), then its
 * own gain since the start, the yearly return it means and its payments in and out. */
function DepotPanel({
  portfolio,
  account,
  fundLink,
}: {
  portfolio: PortfolioPerformance;
  account: EtfAccount | undefined;
  fundLink: (assetId: string) => LinkProps;
}) {
  const t = useT(assets);
  const e = useT(etfText);
  const f = useFormat();
  const kf = useKitFormat();
  const figures = portfolio.figures;
  const positions = orderFunds(account?.positions ?? []);
  const cash = (account?.cash ?? []).filter((line) => line.value_eur != null);
  const parts = [...positions.map((position) => position.value_today_eur), ...cash.map((line) => line.value_eur)];
  const adds = account != null && sumsTo(parts, account.total_eur);
  const row = (position: EtfPosition) => {
    const price = position.price ? priceText(t, f, position.price, position.from_report ?? false) : null;
    return (
      <LinkRow
        key={position.asset_id}
        link={fundLink(position.asset_id)}
        label={
          <>
            {position.name}
            {position.not_valued_reason === "price.no_source" ? (
              <>
                {" "}
                <Chip tone="warn">{e.fundPriceMissingChip}</Chip>
              </>
            ) : position.not_valued_reason ? (
              <>
                {" "}
                <Chip tone="warn">{position.not_valued_reason === "valuation.not_valued" ? e.fundCheckChip : e.fundNotValuedChip}</Chip>
              </>
            ) : position.from_report ? (
              <>
                {" "}
                <Chip tone="warn">{t.noDailyPrice}</Chip>
              </>
            ) : position.stale ? (
              <>
                {" "}
                <Chip tone="warn">{e.fundStaleChip}</Chip>
              </>
            ) : null}
          </>
        }
        sub={[t.unitsOf(f.decimal(position.units)), position.isin, price].filter(Boolean).join(" · ")}
        figure={valueText(t, f, position)}
      />
    );
  };
  const gain = figures.gain_eur;
  const payments = gain != null ? 4 : 3;
  return (
    <>
      <PanelHead eyebrow={e.eyebrow} number={kf.euro(figures.value_eur)} tone="kf" />
      <PanelBody>
        <PanelStep title={`1 · ${e.depotStep1}`}>
          <FoldedRows
            rows={positions}
            flagged={(position) => position.not_valued_reason != null}
            render={row}
            openLabel={e.allFundsOf(positions.length)}
            closeLabel={e.less}
            label={t.positionsOf(portfolio.label)}
          />
          {cash.length > 0 ? (
            <RowList>
              {cash.map((line, index) => (
                <FigureRow
                  key={`${line.in_transit ? "transit" : "cash"}-${index}`}
                  label={line.in_transit ? t.partTransit : line.as_of ? t.partCash(f.date(line.as_of)) : e.cashLine}
                  sub={line.in_transit && line.note ? line.note : undefined}
                  figure={kf.euro(line.value_eur)}
                />
              ))}
            </RowList>
          ) : null}
          {adds && account ? <Calc lines={[{ key: "sum", op: "=", label: portfolio.label, value: kf.euro(account.total_eur) }]} /> : null}
          <PanelNote>{e.depotNote}</PanelNote>
        </PanelStep>
        <PerformanceSteps figures={figures} portfolios={[portfolio]} first={2} note={e.depotYearNote} />
        <PanelStep title={`${payments} · ${e.depotStep4}`}>
          <PaymentRows portfolio={portfolio} label={t.paymentsTitle} />
        </PanelStep>
        <LinkCard
          link={{ href: `/accounts/${portfolio.account_id}` }}
          label={e.allBookings(portfolio.label)}
          sub={e.allBookingsWhere(portfolio.label)}
        />
      </PanelBody>
    </>
  );
}

// --- a fund (frames 8, 8b, 8c) --------------------------------------------------------------

/** The fund's panel: today's figures as calculations, then the depot report as a check only
 * (D280); a fund with no value says why and where to fix it. */
function FundPanel({ account, position }: { account: EtfAccount; position: EtfPosition }) {
  const t = useT(assets);
  const e = useT(etfText);
  const f = useFormat();
  const kf = useKitFormat();
  const note = valueNote(t, f, position);
  const valued = position.value_today_eur != null;
  const gain = position.gain_today_eur;
  const price = position.price ?? null;
  const priceLine = price ? priceText(t, f, price, position.from_report ?? false) : null;
  const valueLines: CalcLine[] = [{ key: "units", op: "", label: t.units, value: f.decimal(position.units) }];
  if (price) {
    valueLines.push({ key: "price", op: "×", label: e.priceNowRow(f.date(price.on)), value: f.money(price.price_eur) });
    if (valued && productHolds(position.units, price.price_eur, position.value_today_eur ?? "")) {
      valueLines.push({ key: "value", op: "=", label: position.name, value: kf.euro(position.value_today_eur) });
    }
  }
  const costLines: CalcLine[] =
    valued && position.cost_eur != null
      ? [
          { key: "value", op: "", label: e.valueToday, value: kf.euro(position.value_today_eur) },
          { key: "cost", op: "−", label: e.boughtFor, value: kf.euro(position.cost_eur) },
        ]
      : [];
  if (costLines.length > 0 && gain != null && sumsTo([position.value_today_eur, isLossString(position.cost_eur)], gain)) {
    costLines.push({ key: "gain", op: "=", label: e.gainRowFund, value: kf.signedEuro(gain) });
  }
  const verdict = !position.report_on ? null : !position.reconciled ? e.verdictDisagrees : position.moved_since_report ? e.verdictMoved : e.verdictAgrees;
  const sources: { text: string }[] = [];
  if (priceLine) sources.push({ text: priceLine });
  sources.push({ text: t.dailyHint });
  // The steps are numbered as they are drawn: a fund with no value has its reason, the check and
  // the fix; one with a value has its value, its gain and the check.
  const num = (title: string, index: number) => `${index} · ${title}`;
  return (
    <>
      <PanelHead
        eyebrow={`${e.eyebrow.split(" · ")[0]} · ${account.label}`}
        number={valued ? kf.euro(position.value_today_eur) : t.notValued}
        tone={valued ? "kf" : "warn"}
        chips={
          <>
            {position.isin ? <Chip nb>{position.isin}</Chip> : null}
            {position.from_report ? <Chip tone="warn">{t.noDailyPrice}</Chip> : null}
            {position.stale && !position.from_report ? <Chip tone="warn">{t.stale}</Chip> : null}
          </>
        }
      />
      <PanelBody>
        {!valued ? (
          <PanelStep title={num(e.fundWhyNoPrice, 1)}>
            <RowList>
              <FigureRow label={e.lastPrice} figure={price ? f.date(price.on) : "–"} />
              <FigureRow label={e.priceFrom} figure={priceLine ?? e.noDailySource} />
            </RowList>
            {note ? <PanelNote>{note}</PanelNote> : null}
          </PanelStep>
        ) : null}
        {valued ? (
          <PanelStep title={num(e.fundStep1, 1)}>
            <Calc lines={valueLines} label={e.fundStep1} />
          </PanelStep>
        ) : null}
        {valued ? (
          <PanelStep title={num(e.fundStep2, 2)}>
            {costLines.length > 0 ? (
              <Calc lines={costLines} label={e.fundStep2} />
            ) : (
              <>
                <RowList>
                  <FigureRow label={e.boughtFor} figure="–" />
                  <FigureRow label={e.gainRowFund} figure={gain != null ? kf.signedEuro(gain) : "–"} />
                </RowList>
                <PanelNote>{t.costAfterSale}</PanelNote>
              </>
            )}
          </PanelStep>
        ) : null}
        <PanelStep title={num(e.fundStep3, valued ? 3 : 2)}>
          {position.report_on ? (
            <Calc
              label={e.fundStep3}
              lines={[
                { key: "report", op: "", label: e.reportRow(f.date(position.report_on)), value: e.reportUnits(f.decimal(position.report_units ?? "0")) },
                { key: "app", op: "", label: e.inApp, value: e.reportUnits(f.decimal(position.units)) },
              ]}
            />
          ) : null}
          <p className="k-note">
            {position.report_on ? t.checkReport(f.date(position.report_on), f.money(position.report_price_eur ?? "0"), f.money(position.report_value_eur ?? "0")) : t.checkNoReport}
          </p>
          {verdict ? (
            <p className="k-note">
              <Chip tone={position.reconciled ? "up" : "warn"}>{verdict}</Chip>{" "}
              {!position.reconciled ? t.checkDisagrees : position.moved_since_report ? t.checkMovedSince : t.checkAgrees}
            </p>
          ) : null}
        </PanelStep>
        {!valued ? (
          <PanelStep title={num(e.fundHowFix, 3)}>
            <RowList>
              {position.not_valued_reason === "valuation.not_valued" ? (
                <LinkRow link={{ href: "/inbox" }} label={t.actionInbox} sub={e.reportCheckAction} />
              ) : (
                <LinkRow
                  link={{ href: `/assets?kurs=${encodeURIComponent(position.asset_id)}` }}
                  label={e.typePrice}
                  sub={e.typePriceWhere}
                />
              )}
            </RowList>
          </PanelStep>
        ) : null}
        <Footnotes notes={sources} />
        <LinkCard
          link={{ href: `/accounts/${account.account_id}` }}
          label={e.allBookings(position.name)}
          sub={e.allBookingsWhere(account.label)}
        />
      </PanelBody>
    </>
  );
}

/** A cost with its sign turned, so value − cost reads as the sum value + (−cost). */
function isLossString(cost: string | null | undefined): string | null {
  if (cost == null) return null;
  return cost.startsWith("-") ? cost.slice(1) : `-${cost}`;
}

// --- Ausschüttungen, Sparpläne, Dokumente (frames 9, 10, 11) --------------------------------

function DistributionsCard({ performance, link }: { performance: AssetsPerformance; link: LinkProps }) {
  const t = useT(assets);
  const e = useT(etfText);
  const kf = useKitFormat();
  const title = t.distributionsTitle(performance.distributions_year);
  return (
    <Card variant="top" tone="kc" link={{ ...link, "aria-label": title }}>
      <CardHead icon="€" more>
        {title}
      </CardHead>
      <span className="k-big">{kf.euro(performance.distributions_eur)}</span>
      <span className="k-chips">
        <Chip nb>{e.distBeforeTax}</Chip>
      </span>
      <OneLine>{e.distTax(kf.euro(performance.distributions_tax_eur))}</OneLine>
    </Card>
  );
}

function DistributionsPanel({ performance }: { performance: AssetsPerformance }) {
  const e = useT(etfText);
  const kf = useKitFormat();
  return (
    <>
      <PanelHead eyebrow={e.eyebrow} number={kf.euro(performance.distributions_eur)} tone="kc" chips={<Chip nb>{e.distBeforeTax}</Chip>} />
      <PanelBody>
        <PanelStep title={`1 · ${e.distStep1(performance.distributions_year)}`}>
          <RowList>
            <FigureRow label={e.distGross} figure={kf.euro(performance.distributions_eur)} />
            <FigureRow label={e.distTaxRow} figure={kf.euro(performance.distributions_tax_eur)} />
          </RowList>
          <Footnotes notes={[{ text: e.distNote }]} />
        </PanelStep>
      </PanelBody>
    </>
  );
}

type SavingsPlan = components["schemas"]["SavingsPlan"];

function planName(plan: SavingsPlan, accounts: EtfAccount[]): string {
  return plan.destination_payee ?? accounts.find((account) => account.account_id === plan.destination_account_id)?.label ?? "";
}

function PlansCard({ plans, link }: { plans: SavingsPlan[]; link: LinkProps }) {
  const t = useT(assets);
  const e = useT(etfText);
  const kf = useKitFormat();
  if (plans.length === 0) {
    return (
      <Card variant="top" tone="kb" label={t.savingsPlansTitle}>
        <CardHead icon="S">{t.savingsPlansTitle}</CardHead>
        <OneLine>{t.noSavingsPlans}</OneLine>
      </Card>
    );
  }
  const last = plans
    .map((plan) => plan.months[plan.months.length - 1])
    .filter((month): month is string => month != null)
    .sort()
    .pop();
  return (
    <Card variant="top" tone="kb" link={{ ...link, "aria-label": t.savingsPlansTitle }}>
      <CardHead icon="S" more>
        {t.savingsPlansTitle}
      </CardHead>
      <span className="k-big">{e.plansCount(plans.length)}</span>
      {last ? <OneLine>{e.plansLast(kf.shortMonth(last))}</OneLine> : null}
    </Card>
  );
}

function PlansPanel({ plans, accounts }: { plans: SavingsPlan[]; accounts: EtfAccount[] }) {
  const t = useT(assets);
  const e = useT(etfText);
  const kf = useKitFormat();
  return (
    <>
      <PanelHead eyebrow={e.eyebrow} number={e.plansCount(plans.length)} tone="kb" />
      <PanelBody>
        <PanelStep title={`1 · ${e.plansStep1}`}>
          <FoldedRows
            rows={plans}
            render={(plan) => (
              <FigureRow
                key={plan.key}
                label={planName(plan, accounts)}
                sub={plan.months.length > 0 ? t.savingsPlansSub(kf.shortMonth(plan.months[plan.months.length - 1] ?? "")) : undefined}
                figure={kf.euro(plan.monthly)}
                figureSub={e.plansPerMonth}
              />
            )}
            openLabel={e.allPayments(plans.length)}
            closeLabel={e.less}
            label={t.savingsPlansTitle}
          />
          <Footnotes notes={[{ text: e.plansNote }]} />
        </PanelStep>
      </PanelBody>
    </>
  );
}

function readingTone(document: DepotDocumentStatus): Tone {
  if (document.reading === "applied") return "up";
  if (document.reading === "failed" || document.reading === "blocked_tenant_data") return "warn";
  return "muted";
}

function subtypeText(t: T, document: DepotDocumentStatus): string {
  // Document kinds stay in German until the Dokumente screen's catalogue carries them.
  return document.subtype ? (DOCUMENT_SUBTYPE[document.subtype as DocumentSubtype] ?? document.subtype) : t.document;
}

function DocumentsCard({ documents, link }: { documents: DepotDocumentStatus[]; link: LinkProps }) {
  const e = useT(etfText);
  const unread = documents.filter((document) => document.reading !== "applied").length;
  return (
    <Card variant="top" tone="kp" link={{ ...link, "aria-label": e.docsTitle }}>
      <CardHead icon="D" more>
        {e.docsTitle}
      </CardHead>
      <span className="k-big">{documents.length}</span>
      <OneLine>{documents.length === 0 ? e.docsNone : unread > 0 ? e.docsUnread(unread) : e.docsAllRead}</OneLine>
    </Card>
  );
}

function DocumentsPanel({ documents }: { documents: DepotDocumentStatus[] }) {
  const t = useT(assets);
  const e = useT(etfText);
  const f = useFormat();
  return (
    <>
      <PanelHead eyebrow={e.eyebrow} number={String(documents.length)} tone="kp" />
      <PanelBody>
        <PanelStep title={`1 · ${e.docsStep1}`}>
          {documents.length === 0 ? (
            <PanelNote>{e.docsNone}</PanelNote>
          ) : (
            <FoldedRows
              rows={documents}
              flagged={(document) => readingTone(document) === "warn"}
              render={(document) => (
                <LinkRow
                  key={document.document_id}
                  link={{ href: `/documents/${document.document_id}` }}
                  label={document.title ?? subtypeText(t, document)}
                  sub={[f.date(document.document_date ?? document.created_at.slice(0, 10)), document.title ? subtypeText(t, document) : null]
                    .filter(Boolean)
                    .join(" · ")}
                  figure={<Chip tone={readingTone(document)}>{readingLabel(t, document.reading)}</Chip>}
                />
              )}
              openLabel={e.allDocuments(documents.length)}
              closeLabel={e.less}
              label={t.documents}
            />
          )}
          <PanelNote>{e.docsNote}</PanelNote>
        </PanelStep>
        <Buttons>
          <Button link={{ href: "/documents" }}>{e.docsUpload}</Button>
        </Buttons>
        <p className="muted">
          <Link href="/documents">{t.openDocuments}</Link>
        </p>
      </PanelBody>
    </>
  );
}
