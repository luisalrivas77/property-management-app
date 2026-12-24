"use client";

// Anlagen › ETF in the redesign (phase 10 §7.14, mockup 33g version 22): „ETF“ as the main card
// with its bar split by depot (the legend's shares the server's), „Wertentwicklung · ETF“ (the
// gain since the start, the yearly return and the Plan row, GET /assets/performance), one card
// per depot, this year's Ausschüttungen, the savings plans into a depot (GET /household-plan's
// detected plans with their monthly sum and last payment day) and the depots' documents (their
// counts over all of them, GET /assets/etf). Every card that has more opens a side panel with „›“
// (rule 7); the panels are cards too (rule 9) and a list over five rows folds (rule 10). Every
// euro is the server's (principle 1): nothing is summed here, and a „=“ row is drawn only when
// the server's parts add up (sumsTo).
//
// Since phase 10 D280 Anteile, Kurs and Wert are the Übersicht's (the net worth's valuation,
// D167): the newest stored daily price with its source and day; a fund whose report disagrees
// with the booked trades has no value (D165 (3)), and a fund no daily source prices counts at
// the report's price, „Kurs fehlt“ (D174 (4)), with the box to type today's price (PriceBox).
// The report's own price and value appear only as the check in the fund's panel (D267).
//
// Panels (hash `#d-<kind>-<id>`): `depot` (a depot, by account id) and `fonds` (a fund,
// `<account>~<asset>`); `etf-gesamt` the main card, `rendite-etf` the performance card
// (Übersicht's „Plan“ links here) and `rendite-paid` its „Eingezahlt“ panel,
// `ausschuettungen-<year>` (this year's and, from its last line, the year before),
// `sparplaene-alle` and `depotdokumente-alle`.
import { useCallback, useId, useState } from "react";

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
import type { CardLink } from "@/components/kit/cards";
import { DOCUMENT_SUBTYPE } from "@/components/labels";
import { sumsTo } from "@/components/reserveView";
import { Loading, Notice } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { useFormat, useT, type Formatter, type Translation } from "@/i18n";
import { assets } from "@/i18n/assets";
import { etfText } from "@/i18n/etfTab";
import { kindPlanText } from "@/i18n/kindPlan";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { type AssetsPerformance, loadPerformance, type PortfolioPerformance } from "./Performance";
import {
  type BarPart,
  depotClass,
  FoldedRows,
  NoRateChip,
  PaidInPanel,
  PaymentRows,
  PerformanceCard,
  PerformancePanel,
  PerformanceSteps,
  productHolds,
  SplitBar,
  WeightedChip,
} from "./PerformanceParts";
import { PriceBoxOr, usePriceBox } from "./PriceBox";
import { priceText, readingLabel, sourceLabel } from "./words";
import { InPlaceUpload } from "@/components/inPlaceUpload";
import { DOCUMENT, useRecordLink } from "@/components/RecordPanels";

import "./etf.css";

type T = Translation<(typeof assets)["de"]>;
type E = Translation<(typeof etfText)["de"]>;
type EtfOverview = components["schemas"]["EtfToday"];
type EtfAccount = components["schemas"]["EtfAccountToday"];
type EtfPosition = components["schemas"]["EtfPositionToday"];
type DistributionYear = components["schemas"]["EtfDistributionYear"];
type DepotDocumentStatus = components["schemas"]["DepotDocumentStatus"];
type SourceOffer = components["schemas"]["FundSourceOffer"];
type DocumentSubtype = components["schemas"]["DocumentSubtype"];
type HouseholdPlan = components["schemas"]["HouseholdPlan"];
type SavingsPlan = components["schemas"]["SavingsPlan"];
type PlanByHand = components["schemas"]["PlanByHand"];
type LinkProps = ReturnType<ReturnType<typeof useDetail>["linkProps"]>;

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
  return <Loading state={state}>{(data) => <Etf {...data} reload={state.reload} />}</Loading>;
}

const fundKey = (accountId: string, assetId: string) => `${accountId}~${assetId}`;

/** A figure's sign as a tone: a loss is red, anything else green. */
function isLoss(value: string | null | undefined): boolean {
  return value != null && value.startsWith("-");
}

/** Units without the stored trailing zeros („42.0000000000“ → „42“), then formatted. */
function unitsText(f: Formatter, value: string | null | undefined, minFraction = 0): string {
  const trimmed = (value ?? "0").includes(".") ? (value ?? "0").replace(/0+$/, "").replace(/\.$/, "") : (value ?? "0");
  return f.decimal(trimmed, minFraction);
}

/** A price without the stored trailing zeros past the cents („122.97000000“ → „122,97 €“). */
function priceMoney(f: Formatter, value: string): string {
  return f.money(value.replace(/(\.\d\d\d*?)0+$/, "$1"));
}

/** A server ratio („0.570000“) as a whole percent for display („57 %“). */
function sharePercent(f: Formatter, ratio: string | null | undefined): string | undefined {
  if (ratio == null) return undefined;
  return f.percent((Math.round(Number(ratio) * 100) / 100).toFixed(2));
}

function Etf({
  etf,
  performance,
  plan,
  reload,
}: {
  etf: EtfOverview;
  performance: AssetsPerformance;
  plan: HouseholdPlan | null;
  reload: () => void;
}) {
  const t = useT(assets);
  const e = useT(etfText);
  const p = useT(kindPlanText);
  const depot = useDetail("depot");
  const fund = useDetail("fonds");
  const total = useDetail("etf");
  const perf = useDetail("rendite");
  const dist = useDetail("ausschuettungen");
  const plans = useDetail("sparplaene");
  const docs = useDetail("depotdokumente");
  const source = useDetail("kursquelle");
  const accounts = etf.accounts ?? [];
  // The depots, largest first (33g frame 4b); the colours follow this order.
  const portfolios = (performance.portfolios ?? [])
    .filter((portfolio) => portfolio.kind === "depot")
    .sort((a, b) => Number(b.figures.value_eur) - Number(a.figures.value_eur));
  const colourOf = (accountId: string) => depotClass(Math.max(0, portfolios.findIndex((p) => p.account_id === accountId)));
  const funds = accounts.flatMap((account) => (account.positions ?? []).map((position) => ({ account, position })));
  const selectedFund = funds.find(({ account, position }) => fundKey(account.account_id, position.asset_id) === fund.id);
  // §7.28 (a): the fund's source picker, opened from its panel („Kursquelle wählen ›“).
  const sourceFund = funds.find(({ account, position }) => fundKey(account.account_id, position.asset_id) === source.id);
  const selectedDepot = portfolios.find((portfolio) => portfolio.account_id === depot.id);
  const depotAccount = selectedDepot ? accounts.find((account) => account.account_id === selectedDepot.account_id) : undefined;
  const savingPlans = (plan?.plans ?? []).filter((row) => row.asset_class === "depot");
  const plansMonthly = plan?.plans_monthly?.depot ?? null;
  const byHand = plan?.plans_by_hand?.depot ?? null;
  const lastPaid = plan?.plans_last_paid ?? {};
  const years = etf.distributions ?? [];
  const selectedYear = years.find((year) => String(year.year) === dist.id);
  const perfTitle = e.perfTitle.split(" · ")[0] ?? e.perfTitle;
  let panel = null;
  if (sourceFund) {
    const key = fundKey(sourceFund.account.account_id, sourceFund.position.asset_id);
    panel = (
      <DetailPanel title={e.sourceTitle(sourceFund.position.name)} backLabel={sourceFund.position.name} onClose={() => fund.open(key)}>
        <SourcePanel key={source.id} position={sourceFund.position} onSaved={reload} />
      </DetailPanel>
    );
  } else if (selectedFund) {
    const { account, position } = selectedFund;
    const title =
      position.not_valued_reason === "valuation.not_valued"
        ? e.fundTitleDisagrees(position.name)
        : needsPrice(position)
          ? e.fundTitleDepot(position.name, account.label)
          : position.name;
    panel = (
      <DetailPanel title={title} backLabel={account.label} onClose={() => depot.open(account.account_id)}>
        <FundPanel
          key={fund.id}
          account={account}
          position={position}
          day={etf.on}
          sourceLink={source.linkProps(fundKey(account.account_id, position.asset_id))}
          onSaved={reload}
        />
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
        <EtfPanel
          performance={performance}
          portfolios={portfolios}
          accounts={accounts}
          cashTotal={etf.cash_total_eur ?? null}
          colourOf={colourOf}
        />
      </DetailPanel>
    );
  } else if (perf.id === "paid" && performance.etf_plan) {
    panel = (
      <DetailPanel title={p.title((performance.etf_plan.months ?? []).length)} backLabel={e.back} onClose={perf.close}>
        <PaidInPanel plan={performance.etf_plan} kind={e.title} />
      </DetailPanel>
    );
  } else if (perf.id) {
    panel = (
      <DetailPanel title={perfTitle} backLabel={e.back} onClose={perf.close}>
        <PerformancePanel
          figures={performance.etf}
          portfolios={portfolios}
          eyebrow={e.eyebrow}
          plan={performance.etf_plan}
          paidLink={perf.childLinkProps("paid", perfTitle)}
        />
      </DetailPanel>
    );
  } else if (selectedYear) {
    const prior = years.find((year) => year.year === selectedYear.year - 1);
    panel = (
      <DetailPanel title={t.distributionsTitle(selectedYear.year)} backLabel={e.back} onClose={dist.close}>
        <DistributionsPanel
          year={selectedYear}
          prior={prior}
          priorLink={prior ? dist.childLinkProps(String(prior.year), t.distributionsTitle(selectedYear.year)) : undefined}
          accounts={accounts}
        />
      </DetailPanel>
    );
  } else if (plans.id) {
    panel = (
      <DetailPanel title={t.savingsPlansTitle} backLabel={e.back} onClose={plans.close}>
        <PlansPanel plans={savingPlans} monthly={plansMonthly} lastPaid={lastPaid} accounts={accounts} byHand={byHand} />
      </DetailPanel>
    );
  } else if (docs.id) {
    panel = (
      <DetailPanel title={e.docsTitle} backLabel={e.back} onClose={docs.close}>
        <DocumentsPanel etf={etf} />
      </DetailPanel>
    );
  }
  if (accounts.length === 0) {
    return (
      <DetailLayout panel={panel}>
        <CardStack>
          <NoDepot />
          {etf.documents_total > 0 ? <DocumentsCard etf={etf} link={docs.linkProps("alle")} /> : null}
        </CardStack>
      </DetailLayout>
    );
  }
  const thisYear = years.find((year) => year.year === performance.distributions_year) ?? years[0];
  return (
    <DetailLayout panel={panel}>
      <div className="etf-cols etf-order">
        <CardStack>
          <MainCard etf={etf} performance={performance} portfolios={portfolios} link={total.linkProps("gesamt")} />
          <PerformanceCard
            title={e.perfTitle}
            icon="W"
            figures={performance.etf}
            portfolios={portfolios}
            link={perf.linkProps("etf")}
            plan={performance.etf_plan}
            paidLink={perf.linkProps("paid")}
          />
          {thisYear ? <DistributionsCard year={thisYear} link={dist.linkProps(String(thisYear.year))} /> : null}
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
          <PlansCard plans={savingPlans} monthly={plansMonthly} lastPaid={lastPaid} link={plans.linkProps("alle")} />
          <DocumentsCard etf={etf} link={docs.linkProps("alle")} />
        </CardStack>
      </div>
    </DetailLayout>
  );
}

/** A card that leads somewhere else, with its letter icon and where it leads (33g frames 4, 7,
 * 8: „Oder ein Depot von Hand anlegen · Konten › Depot“, „Alle Umsätze von Depot A“). */
function IconLinkCard({ icon, tone, link, label, sub }: { icon: string; tone?: Tone; link: CardLink; label: string; sub: string }) {
  return (
    <Card variant="top" tone={tone} link={{ ...link, "aria-label": label }} className="etf-linkcard">
      <CardHead icon={icon} more>
        {label}
      </CardHead>
      <OneLine>{sub}</OneLine>
    </Card>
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
        {/* Phase 10 §7.58 (Luis, 13 Dec 2026): the statement is uploaded right here. */}
        <div className="etf-fullbtn">
          <InPlaceUpload label={e.uploadStatement} />
        </div>
      </Card>
      <IconLinkCard icon="D" tone="accent" link={{ href: "/accounts", "data-back": "none" }} label={e.createDepotByHand} sub={e.createDepotWhere} />
    </>
  );
}

// --- the main card (frames 1, 4b, 4c) --------------------------------------------------------

/** „ETF“: the total, its bar split by depot (the two largest, the rest in grey) with each part's
 * share from the server, the stand. */
function MainCard({
  etf,
  performance,
  portfolios,
  link,
}: {
  etf: EtfOverview;
  performance: AssetsPerformance;
  portfolios: PortfolioPerformance[];
  link: LinkProps;
}) {
  const t = useT(assets);
  const e = useT(etfText);
  const f = useFormat();
  const kf = useKitFormat();
  const shareOf = (accountId: string) => etf.accounts?.find((account) => account.account_id === accountId)?.share;
  const keep = portfolios.length > 3 ? 2 : portfolios.length;
  const parts: BarPart[] = portfolios.slice(0, keep).map((portfolio, index) => ({
    key: portfolio.account_id,
    label: portfolio.label,
    value: portfolio.figures.value_eur,
    share: sharePercent(f, shareOf(portfolio.account_id)),
    colour: depotClass(index),
  }));
  const rest = portfolios.slice(keep);
  if (rest.length > 0) {
    parts.push({
      key: "rest",
      label: e.moreDepots(rest.length),
      // the grey part's width only (a drawing); its share is the server's
      value: String(rest.reduce((sum, portfolio) => sum + Math.max(0, Number(portfolio.figures.value_eur)), 0)),
      share: sharePercent(f, etf.others_share),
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
      <span className="k-foot etf-foot">
        <span>{kf.asOf(kf.shortDay(performance.as_of))}</span>
      </span>
    </Card>
  );
}

/** Frames 5 and 5b: the depots add up to the main number, then (with more than three, where
 * the card folds them into „+ N weitere“) each depot's share of it, largest first; the cash they hold and the price sources are the footnotes. The gain is not
 * repeated here, it has one place, the Wertentwicklung panel. */
function EtfPanel({
  performance,
  portfolios,
  accounts,
  cashTotal,
  colourOf,
}: {
  performance: AssetsPerformance;
  portfolios: PortfolioPerformance[];
  accounts: EtfAccount[];
  cashTotal: string | null;
  colourOf: (accountId: string) => string;
}) {
  const t = useT(assets);
  const e = useT(etfText);
  const f = useFormat();
  const kf = useKitFormat();
  const dot = (accountId: string) => <i className={`etf-dot ${colourOf(accountId)}`} aria-hidden="true" />;
  const lines: CalcLine[] = portfolios.map((portfolio, index) => ({
    key: portfolio.account_id,
    op: index === 0 ? "" : "+",
    label: (
      <>
        {dot(portfolio.account_id)}
        {portfolio.label}
      </>
    ),
    value: kf.euro(portfolio.figures.value_eur),
  }));
  if (sumsTo(portfolios.map((portfolio) => portfolio.figures.value_eur), performance.etf.value_eur)) {
    lines.push({ key: "sum", op: "=", label: e.title, value: kf.euro(performance.etf.value_eur) });
  }
  const cash = accounts.flatMap((account) => (account.cash ?? []).filter((line) => line.value_eur != null && !line.in_transit && !line.paid_out));
  const shares = portfolios
    .map((portfolio) => ({ portfolio, share: accounts.find((account) => account.account_id === portfolio.account_id)?.share }))
    .filter((row): row is { portfolio: PortfolioPerformance; share: string } => row.share != null);
  return (
    <>
      <PanelHead eyebrow={e.eyebrow} number={kf.euro(performance.etf.value_eur)} tone="kf" />
      <PanelBody>
        <PanelStep title={`1 · ${e.etfStep1}`}>
          <Calc lines={lines} label={e.etfStep1} />
          <Footnotes
            notes={[
              ...(cash.length > 0 ? [{ text: cashTotal != null ? e.etfNoteCashSum(kf.euro(cashTotal)) : e.etfNoteCash }] : []),
              { text: t.dailyHint },
            ]}
          />
        </PanelStep>
        {portfolios.length > 3 && shares.length > 0 ? (
          <PanelStep title={`2 · ${e.etfShareStep}`}>
            <RowList label={e.etfShareStep}>
              {shares.map(({ portfolio, share }) => (
                <FigureRow
                  key={portfolio.account_id}
                  label={
                    <>
                      {dot(portfolio.account_id)}
                      {portfolio.label}
                    </>
                  }
                  figure={sharePercent(f, share)}
                />
              ))}
            </RowList>
            <PanelNote>{e.etfShareNote}</PanelNote>
          </PanelStep>
        ) : null}
      </PanelBody>
    </>
  );
}

// --- a depot (frames 1, 2, 2b, 3, 7, 7b) -----------------------------------------------------

/** A fund the app has no daily price for: none at all, or only the depot report's (D174 (4)). */
function needsPrice(position: EtfPosition): boolean {
  return position.not_valued_reason === "price.no_source" || (position.from_report ?? false);
}

/** What a depot's funds need: how many have no daily price, how many a report that disagrees. */
function fundAttention(account: EtfAccount | undefined): { noPrice: number; check: number } {
  const positions = account?.positions ?? [];
  return {
    noPrice: positions.filter(needsPrice).length,
    check: positions.filter((position) => position.not_valued_reason === "valuation.not_valued").length,
  };
}

/** The cash line of a depot's card: its one cash balance, when it has exactly one. */
function singleCash(account: EtfAccount | undefined): string | null {
  const cash = (account?.cash ?? []).filter((line) => line.value_eur != null && !line.in_transit && !line.paid_out);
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
  link: LinkProps;
}) {
  const t = useT(assets);
  const e = useT(etfText);
  const f = useFormat();
  const kf = useKitFormat();
  const figures = portfolio.figures;
  const gain = figures.gain_eur;
  const cash = singleCash(account);
  const funds = (account?.positions ?? []).filter((position) => Number(position.units) !== 0).length;
  const attention = fundAttention(account);
  const unpriced = (portfolio.flows ?? []).filter((flow) => flow.amount_eur == null && flow.asset_id).length;
  // Frame 3: what keeps the gain open, as a to-do with its button under a rule.
  const todo = portfolio.waiting
    ? t.gainWaiting
    : portfolio.unbooked_lines > 0
      ? t.unbookedLines(portfolio.unbooked_lines)
      : unpriced > 0
        ? t.gainUnpriced(unpriced)
        : figures.unvalued_positions > 0 && attention.check === 0 && attention.noPrice === 0
          ? t.gainUnvalued(figures.unvalued_positions)
          : gain == null && attention.check === 0
            ? e.noGainTitle
            : null;
  const chips = [
    attention.noPrice > 0 ? e.fundsPriceMissing(attention.noPrice) : null,
    attention.check > 0 ? e.fundsCheck(attention.check) : null,
  ].filter((line): line is string => line != null);
  const body = (
    <>
      <span className="k-big">{kf.euro(figures.value_eur)}</span>
      <span className="k-chips">
        {gain != null ? (
          <>
            <Chip tone={isLoss(gain) ? "down" : "up"}>{e.gainChip(kf.signedEuro(gain))}</Chip>
            <WeightedChip percent={figures.money_weighted_percent} noPercent={figures.no_percent} />
            {figures.yearly_return != null ? <Chip nb>{`${percent(f, figures.yearly_return)} ${e.perYear}`}</Chip> : <NoRateChip figures={figures} />}
          </>
        ) : (
          <>
            <Chip tone="warn">{e.openSinceStart}</Chip>
            <Chip tone="warn">{e.openPerYear}</Chip>
          </>
        )}
      </span>
      <OneLine>{[e.fundsCount(funds), cash != null ? e.cashPart(kf.euro(cash)) : null].filter(Boolean).join(" · ")}</OneLine>
      {chips.length > 0 ? (
        <span className="k-chips">
          {chips.map((line) => (
            <Chip key={line} tone="warn">
              {`${line} ›`}
            </Chip>
          ))}
        </span>
      ) : null}
    </>
  );
  if (todo != null) {
    // The card holds a button of its own, so only its head opens the panel (never a link in a link).
    return (
      <Card variant="top" className={`${colour} etf-o1`} label={portfolio.label}>
        <CardHead icon={initial(portfolio.label)} link={{ ...link, "aria-label": portfolio.label }}>
          {portfolio.label}
        </CardHead>
        {body}
        <span className="etf-todo">
          <b>{todo}</b>
          <span>{e.gainFollows}</span>
          <Buttons>
            <Button secondary link={{ href: "/documents#d-hochladen-neu" }}>
              {e.upload}
            </Button>
          </Buttons>
        </span>
      </Card>
    );
  }
  return (
    <Card variant="top" className={`${colour} etf-o1`} link={{ ...link, "aria-label": portfolio.label }}>
      <CardHead icon={initial(portfolio.label)} more>
        {portfolio.label}
      </CardHead>
      {body}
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

/** The funds that need attention first, then by value (frame 7b). */
function flagged(position: EtfPosition): boolean {
  return position.not_valued_reason != null || needsPrice(position);
}

function orderFunds(positions: EtfPosition[]): EtfPosition[] {
  const rank = (position: EtfPosition) => (flagged(position) ? 0 : 1);
  return [...positions].sort((a, b) => rank(a) - rank(b) || Number(b.value_today_eur ?? 0) - Number(a.value_today_eur ?? 0));
}

/** A depot's panel (frames 7, 7b): its funds with its cash (adding up to the main number), then
 * its own gain since the start, the yearly return it means and its payments in and out. */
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
  // A fund sold in full keeps no row here; its payments are in step 4.
  const positions = orderFunds((account?.positions ?? []).filter((position) => Number(position.units) !== 0 || position.not_valued_reason));
  const cash = (account?.cash ?? []).filter((line) => line.value_eur != null);
  const parts = [...positions.map((position) => position.value_today_eur), ...cash.map((line) => line.value_eur)];
  const adds = account != null && sumsTo(parts, account.total_eur);
  const row = (position: EtfPosition) => {
    const chip =
      position.not_valued_reason === "valuation.not_valued"
        ? e.fundCheckChip
        : needsPrice(position)
          ? e.fundPriceMissingChip
          : position.not_valued_reason
            ? e.fundNotValuedChip
            : position.stale
              ? e.fundStaleChip
              : null;
    const sub = needsPrice(position) && position.price ? e.priceFromDay(kf.shortDay(position.price.on)) : t.unitsOf(unitsText(f, position.units));
    return (
      <LinkRow
        key={position.asset_id}
        link={fundLink(position.asset_id)}
        label={
          <>
            {position.name}
            {chip ? (
              <>
                {" "}
                <Chip tone="warn">{chip}</Chip>
              </>
            ) : null}
          </>
        }
        sub={sub}
        figure={position.value_today_eur != null ? kf.euro(position.value_today_eur) : valueText(t, f, position)}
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
            flagged={flagged}
            render={row}
            openLabel={e.allFundsOf(positions.length)}
            closeLabel={e.less}
            label={t.positionsOf(portfolio.label)}
          />
          {cash.length > 0 ? (
            <RowList>
              {cash.map((line, index) => (
                <FigureRow
                  key={`${line.in_transit ? "transit" : line.paid_out ? "paid-out" : "cash"}-${index}`}
                  label={line.in_transit ? t.partTransit : line.paid_out ? t.partPaidOut : e.cashLine}
                  sub={(line.in_transit || line.paid_out) && line.note ? line.note : line.as_of ? t.partCash(f.date(line.as_of)) : undefined}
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
        <IconLinkCard
          icon="U"
          tone="kf"
          link={{ href: `/accounts/${portfolio.account_id}` }}
          label={e.allBookings(portfolio.label)}
          sub={e.allBookingsWhere(portfolio.label)}
        />
      </PanelBody>
    </>
  );
}

// --- a fund (frames 8, 8b, 8c, 8d) ----------------------------------------------------------

/** The units against the last depot report as calculation rows: the report, + what was bought
 * since, = what the app should hold today (frame 8), or the app's units less those (frame 8b). */
function reportLines(e: E, f: Formatter, kfShortDay: (day: string) => string, position: EtfPosition, disagrees: boolean): CalcLine[] {
  const day = kfShortDay(position.report_on ?? "");
  const units = (value: string | null | undefined) => e.reportUnits(unitsText(f, value, 1));
  const since = position.units_since_report ?? "0";
  if (disagrees) {
    const difference = position.report_difference_units ?? "0";
    return [
      { key: "app", op: "", label: e.inApp, value: units(position.units) },
      { key: "report", op: "−", label: e.reportRow(day), value: units(position.report_units) },
      { key: "since", op: since.startsWith("-") ? "+" : "−", label: e.sinceBought, value: units(since.replace(/^-/, "")) },
      {
        key: "difference",
        op: "=",
        label: difference.startsWith("-") ? e.lessInApp : e.moreInApp,
        value: units(difference.replace(/^-/, "")),
      },
    ];
  }
  return [
    { key: "report", op: "", label: e.reportRow(day), value: units(position.report_units) },
    { key: "since", op: since.startsWith("-") ? "−" : "+", label: e.sinceBought, value: units(since.replace(/^-/, "")) },
    { key: "expected", op: "=", label: e.expectedToday, value: units(position.expected_units) },
  ];
}

/** The fund's panel: today's figures as calculations, then the depot report as a check only
 * (D280); a fund without a daily price says why, how it counts meanwhile and takes today's
 * price (PriceBox); a fund whose report disagrees says by how much and what fixes it. */
function FundPanel({
  account,
  position,
  day,
  sourceLink,
  onSaved,
}: {
  account: EtfAccount;
  position: EtfPosition;
  day: string;
  sourceLink: CardLink;
  onSaved: () => void;
}) {
  const t = useT(assets);
  const e = useT(etfText);
  const f = useFormat();
  const kf = useKitFormat();
  const valued = position.value_today_eur != null;
  const disagrees = position.not_valued_reason === "valuation.not_valued";
  const missing = !disagrees && needsPrice(position);
  const price = position.price ?? null;
  const priceLine = price ? priceText(t, f, price, position.from_report ?? false) : null;
  const box = usePriceBox({
    assetId: position.asset_id,
    day,
    dayLabel: kf.shortDay(day),
    unitsText: t.unitsOf(unitsText(f, position.units)),
    example: price?.price_eur ?? null,
    previewUnits: position.units,
    onSaved,
  });
  const chosen = (position.price_sources ?? []).find((offer) => offer.key === position.price_source);
  const eyebrow = `${e.eyebrow.split(" · ")[0]} · ${account.label}`;
  const valueLines = (label: string, priceLabel: string): CalcLine[] => {
    const lines: CalcLine[] = [{ key: "units", op: "", label: t.units, value: unitsText(f, position.units) }];
    if (price) {
      lines.push({ key: "price", op: "×", label: priceLabel, value: priceMoney(f, price.price_eur) });
      if (valued && productHolds(position.units, price.price_eur, position.value_today_eur ?? "")) {
        lines.push({ key: "value", op: "=", label, value: kf.euro(position.value_today_eur) });
      }
    }
    return lines;
  };
  const allPurchases = (
    <IconLinkCard
      icon="K"
      tone="kf"
      link={{ href: `/accounts/${account.account_id}` }}
      label={e.allPurchases(position.name)}
      sub={e.allBookingsWhere(account.label)}
    />
  );

  if (disagrees) {
    // Frame 8b: the difference is the main number; the fund counts nowhere until it agrees.
    const difference = position.report_difference_units;
    return (
      <>
        <PanelHead
          eyebrow={eyebrow}
          number={difference != null ? e.reportUnits(unitsText(f, difference.replace(/^-/, ""), 1)) : t.notValued}
          tone="warn"
        />
        <PanelBody>
          <PanelStep title={`1 · ${e.fundStep3}`}>
            {position.report_on ? <Calc lines={reportLines(e, f, kf.shortDay, position, true)} label={e.fundStep3} /> : null}
            <PanelNote>{e.disagreeNote(position.name)}</PanelNote>
          </PanelStep>
          <PanelStep title={`2 · ${e.causesStep}`}>
            <RowList label={e.causesStep}>
              <FigureRow label={e.causeTrade} />
              <FigureRow label={e.causeReport} />
            </RowList>
          </PanelStep>
          <PanelStep title={`3 · ${e.fundHowFix}`}>
            <RowList label={e.fundHowFix}>
              <LinkRow
                link={{ href: `/accounts/${account.account_id}` }}
                label={position.report_on ? e.fixCheckTrades(kf.shortDay(position.report_on)) : e.reportCheckAction}
                sub={e.allBookingsWhere(account.label)}
              />
              <LinkRow link={{ href: "/inbox" }} label={e.fixBookReport} sub={e.fixBookReportSub} />
            </RowList>
          </PanelStep>
        </PanelBody>
      </>
    );
  }

  if (missing) {
    // Frames 8c, 8d: why the price is missing, how the fund counts meanwhile, and the box.
    return (
      <>
        <PanelHead eyebrow={eyebrow} number={valued ? kf.euro(position.value_today_eur) : t.notValued} tone="warn" />
        <PanelBody>
          <PanelStep title={`1 · ${e.fundWhyNoPrice}`}>
            <RowList label={e.fundWhyNoPrice}>
              <FigureRow label={e.lastPrice} figure={price ? kf.shortDay(price.on) : "–"} />
              <FigureRow label={e.priceFrom} figure={price ? sourceLabel(t, price.source) : "–"} />
              <FigureRow label={e.dailySource} figure={chosen ? chosen.name : e.dailySourceNone} />
            </RowList>
          </PanelStep>
          {valued && price ? (
            <PanelStep title={`2 · ${e.countsNow}`}>
              <Calc lines={valueLines(e.valueForNow, e.priceFromDay(kf.shortDay(price.on)))} label={e.countsNow} />
            </PanelStep>
          ) : null}
          <PanelStep title={`${valued && price ? 3 : 2} · ${e.fundHowFix}`}>
            {(position.price_sources ?? []).length > 0 ? (
              <>
                <RowList label={e.fundHowFix}>
                  <LinkRow link={sourceLink} label={t.chooseSource} sub={e.sourceDaily} />
                </RowList>
                <PriceBoxOr />
              </>
            ) : null}
            {box.field}
          </PanelStep>
          {box.button}
        </PanelBody>
      </>
    );
  }

  // Frame 8: the value, its gain since it was bought, the check against the last report.
  const gain = position.gain_today_eur;
  const costLines: CalcLine[] =
    valued && position.cost_eur != null
      ? [
          { key: "value", op: "carry", label: e.valueToday, value: kf.euro(position.value_today_eur) },
          { key: "cost", op: "−", label: e.boughtFor, value: kf.euro(position.cost_eur) },
        ]
      : [];
  if (costLines.length > 0 && gain != null && sumsTo([position.value_today_eur, negated(position.cost_eur)], gain)) {
    costLines.push({ key: "gain", op: "=", label: e.gainRowFund, value: kf.signedEuro(gain) });
  }
  // Report + bought since = the app's units: it agrees, also after a purchase since the report.
  const agrees = position.reconciled === true && Number(position.report_difference_units ?? "1") === 0;
  const verdict = !position.report_on ? null : agrees ? e.verdictAgrees : e.verdictMoved;
  return (
    <>
      <PanelHead
        eyebrow={eyebrow}
        number={valued ? kf.euro(position.value_today_eur) : t.notValued}
        tone={valued ? "kf" : "warn"}
        chips={
          <>
            {position.isin ? <Chip nb>{position.isin}</Chip> : null}
            {position.stale ? <Chip tone="warn">{t.stale}</Chip> : null}
          </>
        }
      />
      <PanelBody>
        <PanelStep title={`1 · ${e.fundStep1}`}>
          <Calc lines={valueLines(position.name, price ? e.priceNowRow(kf.shortDay(price.on)) : "")} label={e.fundStep1} />
          <Footnotes notes={[{ text: priceLine ?? t.dailyHint }]} />
        </PanelStep>
        <PanelStep title={`2 · ${e.fundStep2}`}>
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
        <PanelStep title={`3 · ${e.fundStep3}`}>
          {position.report_on ? (
            <>
              <Calc lines={reportLines(e, f, kf.shortDay, position, false)} label={e.fundStep3} />
              <RowList>
                <FigureRow
                  label={e.inApp}
                  sub={verdict ? <Chip tone={agrees ? "up" : "muted"}>{verdict}</Chip> : undefined}
                  figure={e.reportUnits(unitsText(f, position.units, 1))}
                />
              </RowList>
              {position.report_price_eur && position.report_value_eur ? (
                <PanelNote>{e.reportCheckNote(f.money(position.report_price_eur), f.money(position.report_value_eur))}</PanelNote>
              ) : null}
            </>
          ) : (
            <PanelNote>{t.checkNoReport}</PanelNote>
          )}
        </PanelStep>
        {allPurchases}
      </PanelBody>
    </>
  );
}

// --- a fund's price source (§7.28 (a), D383, Q-O232; no mockup draws it) --------------------

/** The sources the app can read for the fund, the proposal first and marked, the rest folded,
 * „Automatisch“ last; „Kursquelle speichern“ stores the choice (PATCH /assets/{id}), and the
 * next morning's run asks only that source. Nothing is asked while choosing. */
function SourcePanel({ position, onSaved }: { position: EtfPosition; onSaved: () => void }) {
  const t = useT(assets);
  const e = useT(etfText);
  const name = useId();
  const offers = position.price_sources ?? [];
  const [picked, setPicked] = useState<string | null>(position.price_source ?? null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);
  const changed = picked !== (position.price_source ?? null);
  const current = offers.find((offer) => offer.key === position.price_source)?.name ?? e.sourceAuto;

  async function save() {
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      await ok(api.PATCH("/api/assets/{asset_id}", { params: { path: { asset_id: position.asset_id } }, body: { price_source: picked } }));
      setSaved(true);
      onSaved();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  const row = (key: string | null, label: string, sub?: string, chip?: string) => (
    <label key={key ?? "auto"} className="k-row k-two etf-pick">
      <span className="k-label">
        <input type="radio" name={name} checked={picked === key} disabled={busy} onChange={() => setPicked(key)} />
        <span>
          {label}
          {sub ? <span className="k-sub">{sub}</span> : null}
        </span>
      </span>
      <span className="k-fig">{chip ? <Chip tone="up">{chip}</Chip> : null}</span>
    </label>
  );
  const offerRow = (offer: SourceOffer) =>
    row(offer.key, offer.name, offer.key === "ls_tc" ? e.sourceExchangeSub : e.sourceIssuerSub, offer.proposed ? e.sourceProposed : undefined);
  return (
    <>
      <PanelHead eyebrow={e.dailySource} number={current} tone="kf" />
      <PanelBody>
        <PanelStep title={`1 · ${e.sourceStep}`}>
          <FoldedRows
            rows={offers}
            flagged={(offer) => offer.proposed || offer.key === picked}
            render={offerRow}
            openLabel={e.sourceAll(offers.length)}
            closeLabel={e.less}
            label={e.sourceStep}
          />
          <RowList label={e.sourceAuto}>{row(null, e.sourceAuto, e.sourceAutoSub)}</RowList>
          <PanelNote>{e.sourceNote}</PanelNote>
        </PanelStep>
        {saved ? <Notice>{t.sourceSaved}</Notice> : null}
        <ErrorNotice error={error} />
        <Buttons>
          <Button disabled={busy || !changed} onClick={() => void save()}>
            {busy ? t.saving : t.saveSource}
          </Button>
        </Buttons>
      </PanelBody>
    </>
  );
}

/** A cost with its sign turned, so value − cost reads as the sum value + (−cost). */
function negated(cost: string | null | undefined): string | null {
  if (cost == null) return null;
  return cost.startsWith("-") ? cost.slice(1) : `-${cost}`;
}

// --- Ausschüttungen, Sparpläne, Dokumente (frames 9, 10, 11) --------------------------------

function DistributionsCard({ year, link }: { year: DistributionYear; link: LinkProps }) {
  const t = useT(assets);
  const e = useT(etfText);
  const kf = useKitFormat();
  const title = t.distributionsTitle(year.year);
  const n = (year.payments ?? []).length;
  return (
    <Card variant="top" tone="kc" className="etf-o2" link={{ ...link, "aria-label": title }}>
      <CardHead icon="€" more>
        {title}
      </CardHead>
      <span className="k-big">{kf.euro(year.net_eur)}</span>
      {n > 0 ? (
        <span className="k-chips">
          <Chip nb>{e.paymentsChip(n)}</Chip>
        </span>
      ) : null}
      <OneLine>{n > 0 ? e.distTaxLine(kf.euro(year.tax_eur)) : e.distNone}</OneLine>
    </Card>
  );
}

/** Frame 9: paid out less the tax the bank kept ends on the main number; each payment with its
 * fund and depot; the funds that paid nothing; last year as one line that opens its own panel. */
function DistributionsPanel({
  year,
  prior,
  priorLink,
  accounts,
}: {
  year: DistributionYear;
  prior: DistributionYear | undefined;
  priorLink: LinkProps | undefined;
  accounts: EtfAccount[];
}) {
  const e = useT(etfText);
  const f = useFormat();
  const kf = useKitFormat();
  const payments = year.payments ?? [];
  const lines: CalcLine[] = [
    { key: "gross", op: "", label: e.distPaid, value: kf.euro(year.gross_eur) },
    {
      key: "tax",
      op: "−",
      label: (
        <>
          {e.distTaxRow} <Fn n={1} />
        </>
      ),
      value: kf.euro(year.tax_eur),
    },
  ];
  if (sumsTo([year.gross_eur, negated(year.tax_eur)], year.net_eur)) {
    lines.push({ key: "net", op: "=", label: e.distCredited, value: kf.euro(year.net_eur) });
  }
  // The funds held today that paid nothing this year (a name list, nothing summed).
  const paid = new Set(payments.map((payment) => payment.asset_id));
  const silent = [
    ...new Set(
      accounts
        .flatMap((account) => account.positions ?? [])
        .filter((position) => Number(position.units) !== 0 && !paid.has(position.asset_id))
        .map((position) => position.name),
    ),
  ];
  const names = silent.length > 1 ? `${silent.slice(0, -1).join(", ")} ${e.and} ${silent[silent.length - 1]}` : (silent[0] ?? "");
  return (
    <>
      <PanelHead eyebrow={e.eyebrow} number={kf.euro(year.net_eur)} tone="kc" />
      <PanelBody>
        <PanelStep title={`1 · ${e.distStep1(year.year)}`}>
          <Calc lines={lines} label={e.distStep1(year.year)} />
          <Footnotes notes={[{ text: e.distNote }]} />
        </PanelStep>
        <PanelStep title={`2 · ${e.distStep2}`}>
          {payments.length === 0 ? (
            <PanelNote>{e.distNone}</PanelNote>
          ) : (
            <FoldedRows
              rows={payments}
              render={(payment) => (
                <FigureRow
                  key={`${payment.on}-${payment.asset_id}-${payment.account_id}-${payment.gross_eur}`}
                  label={`${kf.shortDay(payment.on)} · ${payment.name}`}
                  sub={payment.account_label}
                  figure={kf.euro(payment.gross_eur)}
                />
              )}
              openLabel={e.allPayments(payments.length)}
              closeLabel={e.less}
              label={e.distStep2}
            />
          )}
          {silent.length > 0 && payments.length > 0 ? <PanelNote>{e.distNoPayout(names, year.year)}</PanelNote> : null}
          {prior && priorLink ? (
            <a {...priorLink} className="etf-prior">
              {`${e.distPrior(prior.year, f.money(prior.net_eur).replace(/,00(?=\s?€)/, ""))} ›`}
            </a>
          ) : null}
        </PanelStep>
      </PanelBody>
    </>
  );
}

function planName(plan: SavingsPlan, accounts: EtfAccount[]): string {
  return plan.destination_payee ?? accounts.find((account) => account.account_id === plan.destination_account_id)?.label ?? "";
}

function PlansCard({
  plans,
  monthly,
  lastPaid,
  link,
}: {
  plans: SavingsPlan[];
  monthly: string | null;
  lastPaid: Record<string, string>;
  link: LinkProps;
}) {
  const t = useT(assets);
  const e = useT(etfText);
  const kf = useKitFormat();
  if (plans.length === 0) {
    return (
      <Card variant="top" tone="kb" className="etf-o2" label={t.savingsPlansTitle}>
        <CardHead icon="S">{t.savingsPlansTitle}</CardHead>
        <OneLine>{t.noSavingsPlans}</OneLine>
      </Card>
    );
  }
  const last = plans
    .map((plan) => lastPaid[plan.key])
    .filter((day): day is string => day != null)
    .sort()
    .pop();
  return (
    <Card variant="top" tone="kb" className="etf-o2" link={{ ...link, "aria-label": t.savingsPlansTitle }}>
      <CardHead icon="S" more>
        {t.savingsPlansTitle}
      </CardHead>
      {monthly != null ? (
        <span className="k-big etf-monthly">
          {kf.euro(monthly)} <small>{e.plansMonthly}</small>
        </span>
      ) : null}
      <span className="k-chips">
        <Chip nb>{e.plansCount(plans.length)}</Chip>
      </span>
      {last ? <OneLine>{e.plansLast(kf.shortDay(last))}</OneLine> : null}
    </Card>
  );
}

/** Frame 10: the plans add up to the main number. Step 2 („Gegen euren Plan“) waits for a
 * served „per Hand“ figure (it subtracts across two answers). */
function PlansPanel({
  plans,
  monthly,
  lastPaid,
  accounts,
  byHand,
}: {
  plans: SavingsPlan[];
  monthly: string | null;
  lastPaid: Record<string, string>;
  accounts: EtfAccount[];
  byHand: PlanByHand | null;
}) {
  const e = useT(etfText);
  const kf = useKitFormat();
  const f = useFormat();
  const label = (plan: SavingsPlan) => {
    const day = lastPaid[plan.key];
    return day ? e.planRow(planName(plan, accounts), String(Number(day.slice(8, 10)))) : planName(plan, accounts);
  };
  const lines: CalcLine[] = plans.map((plan, index) => ({
    key: plan.key,
    op: index === 0 ? "" : "+",
    label: label(plan),
    value: kf.euro(plan.monthly),
  }));
  if (monthly != null && sumsTo(plans.map((plan) => plan.monthly), monthly)) {
    lines.push({ key: "sum", op: "=", label: e.plansSum, value: kf.euro(monthly) });
  }
  return (
    <>
      <PanelHead
        eyebrow={e.eyebrow}
        number={
          monthly != null ? (
            <>
              {kf.euro(monthly)} <small className="etf-unit">{e.plansMonthly}</small>
            </>
          ) : (
            e.plansCount(plans.length)
          )
        }
        tone="kb"
      />
      <PanelBody>
        <PanelStep title={`1 · ${e.plansStep1}`}>
          {plans.length > 5 ? (
            <FoldedRows
              rows={plans}
              render={(plan) => <FigureRow key={plan.key} label={label(plan)} figure={kf.euro(plan.monthly)} />}
              openLabel={e.allPayments(plans.length)}
              closeLabel={e.less}
              label={e.plansStep1}
            />
          ) : (
            <Calc lines={lines} label={e.plansStep1} />
          )}
          <Footnotes notes={[{ text: e.plansNote }]} />
        </PanelStep>
        {byHand ? (
          // 33g frame 10 step 2: the plan for funds less the savings plans, all three the
          // server's figures (GET /household-plan `plans_by_hand`).
          <PanelStep title={`2 · ${e.byHandStep}`}>
            <Calc
              label={e.byHandStep}
              lines={[
                {
                  key: "plan",
                  op: "",
                  label: (
                    <>
                      {e.byHandPlan} <Fn n={1} />
                    </>
                  ),
                  value: kf.euro(byHand.planned),
                },
                { key: "plans", op: "−", label: e.byHandPlans, value: kf.euro(byHand.plans) },
                { key: "hand", op: "=", label: e.byHandResult, value: kf.euro(byHand.by_hand) },
              ]}
            />
            <Footnotes
              notes={[{ n: 1, text: e.byHandNote(f.decimal(byHand.share.replace(/\.0+$/, "")), kf.euro(byHand.monthly)) }]}
            />
          </PanelStep>
        ) : null}
      </PanelBody>
    </>
  );
}

function readingTone(document: DepotDocumentStatus): Tone {
  if (document.reading === "applied") return "up";
  if (document.reading === "failed" || document.reading === "blocked_tenant_data") return "warn";
  return "muted";
}

function subtypeText(t: T, subtype: string | null | undefined): string {
  // Document kinds stay in German until the Dokumente screen's catalogue carries them.
  return subtype ? (DOCUMENT_SUBTYPE[subtype as DocumentSubtype] ?? subtype) : t.document;
}

function DocumentsCard({ etf, link }: { etf: EtfOverview; link: LinkProps }) {
  const e = useT(etfText);
  const kf = useKitFormat();
  const total = etf.documents_total;
  const since = etf.documents_new_since;
  return (
    <Card variant="top" tone="kp" className="etf-o2" link={{ ...link, "aria-label": e.docsTitle }}>
      <CardHead icon="D" more>
        {e.docsTitle}
      </CardHead>
      <span className="k-big">{total}</span>
      {etf.documents_new > 0 && since ? (
        <span className="k-chips">
          <Chip nb>{e.docsNewChip(etf.documents_new, kf.shortMonth(since))}</Chip>
        </span>
      ) : null}
      <OneLine>{total === 0 ? e.docsNone : etf.documents_unread > 0 ? e.docsUnread(etf.documents_unread) : e.docsAllRead}</OneLine>
    </Card>
  );
}

/** Frame 11: the newest documents (stored since the month before) with whether they were read,
 * then all of them by kind, and the upload. A row opens the document in Dokumente. */
function DocumentsPanel({ etf }: { etf: EtfOverview }) {
  const t = useT(assets);
  const e = useT(etfText);
  const kf = useKitFormat();
  const since = etf.documents_new_since ?? null;
  const recent = (etf.documents ?? []).filter((document) => since != null && document.created_at.slice(0, 10) >= since);
  const kinds = etf.documents_by_kind ?? [];
  const record = useRecordLink();
  const docRow = (document: DepotDocumentStatus) => (
    <LinkRow
      key={document.document_id}
      link={record(DOCUMENT, document.document_id, document.title ?? undefined)}
      label={document.title ?? [subtypeText(t, document.subtype), document.document_date ? kf.shortDay(document.document_date) : null].filter(Boolean).join(" ")}
      sub={
        // §7.28 (c), frame 11: the depot the document was read onto as the second line.
        // An untitled document's label already names its kind and day.
        document.account_label ??
        (document.title
          ? [document.document_date ? kf.shortDay(document.document_date) : null, subtypeText(t, document.subtype)].filter(Boolean).join(" · ")
          : undefined)
      }
      figure={<Chip tone={readingTone(document)}>{readingLabel(t, document.reading)}</Chip>}
    />
  );
  return (
    <>
      <PanelHead eyebrow={e.eyebrow} number={String(etf.documents_total)} tone="kp" />
      <PanelBody>
        {since ? (
          <PanelStep title={`1 · ${e.docsNewStep(kf.monthName(since))}`}>
            {recent.length === 0 ? (
              <PanelNote>{e.docsNoneNew}</PanelNote>
            ) : (
              <FoldedRows
                rows={recent}
                flagged={(document) => readingTone(document) === "warn"}
                render={docRow}
                openLabel={e.allDocuments(recent.length)}
                closeLabel={e.less}
                label={t.documents}
              />
            )}
          </PanelStep>
        ) : null}
        <PanelStep title={`${since ? 2 : 1} · ${e.docsAllStep}`}>
          {kinds.length === 0 ? (
            <PanelNote>{e.docsNone}</PanelNote>
          ) : (
            <RowList label={e.docsAllStep}>
              {kinds.map((kind) => (
                <LinkRow
                  key={kind.subtype}
                  link={{ href: "/documents?bereich=anlagen" }}
                  label={subtypeText(t, kind.subtype)}
                  figure={String(kind.count)}
                />
              ))}
            </RowList>
          )}
          <PanelNote>{e.docsNote}</PanelNote>
        </PanelStep>
        <Buttons>
          <Button link={{ href: "/documents#d-hochladen-neu" }}>{e.docsUpload}</Button>
        </Buttons>
      </PanelBody>
    </>
  );
}
