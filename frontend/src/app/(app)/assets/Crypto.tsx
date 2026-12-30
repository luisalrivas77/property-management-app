"use client";

// Anlagen › Krypto (phase 7 step 6, docs/phases/phase-7.md D188 (5), D190, §14), in the redesign
// of phase 10 §7.14 (mockup 33i version 17): „Krypto“ as the main card with its bar split by
// wallet and exchange and „Jetzt aktualisieren“ in its foot, „Wertentwicklung · Krypto“, one card
// per wallet and exchange (what needs a person as a line that opens its panel, a receipt without
// a purchase price with „Eintragen“), „Alle Coins“ and the „Verkaufsplan“: the euros sellable
// tax-free today and one row per coin that has such a purchase; with a plan the goal tracks
// (phase 10 §7.26 (a), GET /holdings/crypto/sell-plan) the euros ready to sell instead: each
// purchase with its goal price („ab … €“), „bereit“ (tax-free and at or above it), „Kurs zu
// tief“ or „noch nicht steuerfrei“, and „So rechnen wir“. Without such a plan, the tax-free part
// and one line why.
// Every euro figure is the backend's (principle 1, GET /holdings/crypto and /assets/performance):
// nothing is summed here, and a „=“ row is drawn only when the server's parts add up (sumsTo).
//
// Every card with more opens a side panel with „›“ (rule 7); panels are cards (rule 9) and a list
// over five rows folds (rule 10). Panels (hash `#d-<kind>-<id>`): `krypto-<account>` an account
// (what waits, its coins, its gain and payments, the check against the blockchain per address),
// `krypto-gesamt` the main card (with the link to D190's year-end statement, `nachweis-jahr`),
// `krypto-coins` all coins, `coin-<account>~<asset>` one coin with its purchases (D267), or, for a
// coin no source prices, why and the two ways out (a typed price, „Nie gekauft, ausblenden“),
// `coin-all~<asset>` a coin held on several accounts, `verkauf-plan` the sell plan and
// `rendite-krypto` the performance. A wallet whose read movements wait for a person is counted
// nowhere above: its card says so and its panel links „Transaktionen prüfen“.
import Link from "next/link";
import { useCallback, useContext, useState, type ReactNode } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import { CryptoRefresh } from "@/components/cryptoRefresh";
import {
  type Detail,
  DetailLayout,
  DetailPanel,
  useChildLink,
  useDetail,
} from "@/components/DetailPanel";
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
  LinkCard,
  LinkRow,
  OneLine,
  PanelBody,
  PanelHead,
  PanelNote,
  PanelStep,
  RowList,
  SegSwitch,
  useKitFormat,
} from "@/components/kit";
import { CHAIN } from "@/components/labels";
import { isNegative, sumsTo } from "@/components/reserveView";
import { sumDecimals } from "@/components/walletHoldings";
import { Loading } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { useFormat, useT, type Formatter, type Translation } from "@/i18n";
import { assets } from "@/i18n/assets";
import { cryptoText } from "@/i18n/cryptoTab";
import { ErrorNotice } from "@/lib/ErrorNotice";

import {
  type AssetsPerformance,
  InfoNote,
  loadPerformance,
  type PortfolioPerformance,
} from "./Performance";
import {
  type BarPart,
  depotClass,
  FoldedRows,
  negate,
  NoRateChip,
  PaidInPanel,
  usePaidInTitle,
  PaymentRows,
  PerformanceCard,
  PerformancePanel,
  PerformanceSteps,
  productHolds,
  SplitBar,
  WeightedChip,
} from "./PerformanceParts";
import { AverageChip, AverageStep, RebuyCard, RebuyPanel, SellPlanFailed, SellPlanUnavailable, useAverageShort } from "./CoinAverage";
import { coinLabel, price, units, wholePercent } from "./cryptoFormat";
import { InPlaceUpload } from "@/components/inPlaceUpload";

import { PriceBox, PriceBoxOr } from "./PriceBox";
import { accountKindLabel, ownerLabel } from "./words";

import "./crypto.css";

type T = Translation<(typeof assets)["de"]>;
type CryptoHoldings = components["schemas"]["CryptoHoldings"];
type CryptoAccount = components["schemas"]["CryptoAccount"];
type CryptoCoin = components["schemas"]["CryptoCoin"];
type CryptoLot = components["schemas"]["CryptoLot"];
type CryptoAssetSum = components["schemas"]["CryptoAssetSum"];
type SellPlan = components["schemas"]["SellPlan"];
type SellRebuy = components["schemas"]["SellRebuy"];
type SellPlanCoin = components["schemas"]["SellPlanCoin"];
type SellPlanDay = components["schemas"]["SellPlanDay"];
type SellPlanDayItem = components["schemas"]["SellPlanDayItem"];
type SellPlanLot = components["schemas"]["SellPlanLot"];
type HoldingsExport = components["schemas"]["HoldingsExport"];
type WalletAddress = components["schemas"]["WalletAddress"];
type WalletWaiting = components["schemas"]["WalletWaiting"];
type Chain = components["schemas"]["Chain"];
type Owner = components["schemas"]["Owner"];
type LinkProps = ReturnType<Detail["linkProps"]>;

export function CryptoTab() {
  const load = useCallback(async () => {
    const [holdings, owners, performance, sell] = await Promise.all([
      ok(api.GET("/api/holdings/crypto")),
      ok(api.GET("/api/owners")),
      // The gain since the start; the tab shows its coins without it.
      loadPerformance().catch(() => null),
      // §7.26 (a): the goal prices; §7.47 4 (D637): a failed read is said, never a fallback.
      ok(api.GET("/api/holdings/crypto/sell-plan")).catch(() => "failed" as const),
    ]);
    return { holdings, owners, performance, sell };
  }, []);
  const state = useLoad(load);
  return (
    <Loading state={state}>
      {({ holdings, owners, performance, sell }) => (
        <SellPlanFailed.Provider value={sell === "failed" ? state.reload : null}>
          <Crypto
            data={holdings}
            owners={owners}
            performance={performance}
            sell={sell === "failed" ? null : sell}
            onRefreshed={state.reload}
          />
        </SellPlanFailed.Provider>
      )}
    </Loading>
  );
}

const coinKey = (coin: CryptoCoin) => `${coin.account_id}~${coin.asset_id}`;
/** Whether a position belongs to a by_asset row: the server merges a chain token with the
 * coin it is priced as (`coin_id`), so BTC on the hardware wallet and on the exchange, or ETH on
 * Ethereum and Arbitrum, are one row (phase 10 §7.14, 4 Dec 2026). */
const inRow = (coin: CryptoCoin, row: CryptoAssetSum) =>
  (coin.coin_id ?? coin.asset_id) === row.asset_id;
/** The day before an ISO day, as an ISO day. */
function dayBefore(day: string): string {
  const d = new Date(`${day}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() - 1);
  return d.toISOString().slice(0, 10);
}

/** A server fraction as „+25,9 %“ (display rounding only). */
function signedPercent(f: Formatter, ratio: string): string {
  const text = f.percent((Math.round(Number(ratio) * 1000) / 1000).toFixed(3));
  return Number(ratio) > 0 ? `+${text}` : text;
}

/** Where a coin's price stands (D291): „Stand 14:32“ for a price read on demand today; once one
 * was read today, a coin still at a daily price says so: „Kurs von gestern“ for the last close
 * (yesterday's, or a feed's row of today, which is its midnight snapshot), else its day. */
function priceMoment(
  t: T,
  f: Formatter,
  coin: CryptoCoin,
  data: CryptoHoldings,
): string | null {
  if (coin.price_source === "spot" && coin.price_read_at)
    return t.spotAt(f.time(coin.price_read_at));
  if (!data.spot_read_at || !coin.price_on) return null;
  if (
    coin.price_source !== "coingecko_daily" &&
    coin.price_source !== "kraken_daily"
  )
    return null;
  return coin.price_on >= dayBefore(data.on)
    ? t.yesterdaysPrice
    : t.asOf(f.date(coin.price_on));
}

/** „steuerfrei“, „ab <Datum>“ or „k von n steuerfrei“ over the coin's open lots. */
function holdingText(t: T, f: Formatter, coin: CryptoCoin): string {
  const lots = coin.lots ?? [];
  const free = lots.filter((lot) => lot.tax_free).length;
  if (lots.length > 0 && free === lots.length) return t.taxFree;
  if (free === 0)
    return coin.next_tax_free_from
      ? t.taxFreeFrom(f.date(coin.next_tax_free_from))
      : "–";
  return t.taxFreeOf(free, lots.length);
}

function initial(label: string): string {
  const word = label.trim().split(/\s+/)[0] ?? label;
  return (word[0] ?? "K").toUpperCase();
}

/** A lot no person has priced: its origin is open, or a price for its day is missing. */
const lacksCost = (lot: CryptoLot) =>
  lot.cost_eur == null &&
  (lot.source === "unknown" || (lot.price_needs ?? []).length > 0);

/** Where „Eintragen“ leads for a lot without a cost: the receipt in Zu prüfen for an open origin,
 * the typed price of the coin and day for a missing price (principle 7). */
function costHref(lot: CryptoLot): string {
  const need = (lot.price_needs ?? [])[0];
  if (lot.source !== "unknown" && need)
    return `/assets?kurs=${encodeURIComponent(need.asset_id)}&tag=${encodeURIComponent(need.on)}`;
  return "/inbox";
}

function Dot({ index }: { index: number }) {
  return <i className={`krypto-dot ${depotClass(index)}`} aria-hidden="true" />;
}

function Crypto({
  data,
  owners,
  performance,
  sell,
  onRefreshed,
}: {
  data: CryptoHoldings;
  owners: Owner[];
  performance: AssetsPerformance | null;
  sell: SellPlan | null;
  onRefreshed: () => void;
}) {
  const t = useT(assets);
  const c = useT(cryptoText);
  const sellFailed = useContext(SellPlanFailed);
  const coinDetail = useDetail("coin");
  const accountDetail = useDetail("krypto");
  const sellDetail = useDetail("verkauf");
  // The sell cards' old hash (`#d-steuerfrei-heute`) opens the sell plan too.
  const oldTaxFreeDetail = useDetail("steuerfrei");
  const statementDetail = useDetail("nachweis");
  const perfDetail = useDetail("rendite");
  const paidTitle = usePaidInTitle(performance?.crypto_plan);
  const f = useFormat();
  const coins = data.coins ?? [];
  const byAsset = data.by_asset ?? [];
  // The wallets first, then the exchanges, each largest first (mockup 33i: „Wallet · Börse“);
  // the colours follow this order.
  const accounts = [...(data.accounts ?? [])].sort(
    (a, b) =>
      Number(a.kind !== "wallet") - Number(b.kind !== "wallet") ||
      Number(b.total_eur ?? b.value_eur) - Number(a.total_eur ?? a.value_eur),
  );
  const colourOf = (id: string) =>
    depotClass(
      Math.max(
        0,
        accounts.findIndex((a) => a.account_id === id),
      ),
    );
  const portfolios = (performance?.portfolios ?? []).filter(
    (portfolio) => portfolio.kind !== "depot",
  );
  const accountOf = (id: string) => accounts.find((a) => a.account_id === id);
  const owner = (account: CryptoAccount | undefined) =>
    account && (account.ownership ?? []).length > 0
      ? ownerLabel(t, f, account.ownership ?? [], owners)
      : null;
  const selectedCoin =
    coins.find((coin) => coinKey(coin) === coinDetail.id) ?? null;
  const selectedAsset = coinDetail.id?.startsWith("all~")
    ? (byAsset.find((row) => `all~${row.asset_id}` === coinDetail.id) ?? null)
    : null;
  const selectedAccount =
    accounts.find((account) => account.account_id === accountDetail.id) ?? null;
  // §7.33 (c): „Nachkaufen senkt den Schnitt“, one per coin (`coin-nachkauf~<coin>`)
  const rebuy = sell?.rebuy ?? null;
  const selectedRebuy = coinDetail.id?.startsWith("nachkauf~")
    ? ((rebuy?.coins ?? []).find((row) => `nachkauf~${row.coin_id}` === coinDetail.id) ?? null)
    : null;
  const rowOf = (coin: CryptoCoin) => byAsset.find((row) => inRow(coin, row));
  let panel = null;
  if (selectedRebuy && rebuy) {
    panel = (
      <DetailPanel
        title={c.rebuyTitle}
        backLabel={coinLabel(selectedRebuy)}
        onClose={coinDetail.close}
      >
        <RebuyPanel coin={selectedRebuy} plan={rebuy} />
      </DetailPanel>
    );
  } else if (selectedCoin && selectedCoin.value_eur == null) {
    panel = (
      <DetailPanel
        title={c.noPriceTitle(coinLabel(selectedCoin))}
        backLabel={c.back}
        onClose={coinDetail.close}
      >
        <NoPricePanel
          coin={selectedCoin}
          account={accountOf(selectedCoin.account_id)}
          data={data}
          onChanged={onRefreshed}
          onHidden={coinDetail.close}
        />
      </DetailPanel>
    );
  } else if (selectedCoin) {
    panel = (
      <DetailPanel
        title={coinLabel(selectedCoin)}
        backLabel={c.back}
        onClose={coinDetail.close}
      >
        <LotsPanel
          coin={selectedCoin}
          account={accountOf(selectedCoin.account_id)}
          owner={owner(accountOf(selectedCoin.account_id))}
          data={data}
          row={rowOf(selectedCoin)}
          rebuy={rebuy}
          coinDetail={coinDetail}
        />
      </DetailPanel>
    );
  } else if (selectedAsset) {
    panel = (
      <DetailPanel
        title={coinLabel(selectedAsset)}
        backLabel={c.back}
        onClose={coinDetail.close}
      >
        <AssetPanel
          row={selectedAsset}
          coins={coins}
          accounts={accounts}
          data={data}
          coinDetail={coinDetail}
          rebuy={rebuy}
        />
      </DetailPanel>
    );
  } else if (selectedAccount) {
    panel = (
      <DetailPanel
        title={selectedAccount.label}
        backLabel={c.back}
        onClose={accountDetail.close}
      >
        <AccountPanel
          account={selectedAccount}
          owner={owner(selectedAccount)}
          coins={coins.filter(
            (coin) => coin.account_id === selectedAccount.account_id,
          )}
          portfolio={
            portfolios.find(
              (portfolio) =>
                portfolio.account_id === selectedAccount.account_id,
            ) ?? null
          }
          data={data}
          coinDetail={coinDetail}
        />
      </DetailPanel>
    );
  } else if (accountDetail.id === "gesamt") {
    panel = (
      <DetailPanel
        title={c.title}
        backLabel={c.back}
        onClose={accountDetail.close}
      >
        <TotalPanel
          data={data}
          accounts={accounts}
          statementDetail={statementDetail}
        />
      </DetailPanel>
    );
  } else if (accountDetail.id === "coins") {
    panel = (
      <DetailPanel
        title={c.allCoinsTitle}
        backLabel={c.back}
        onClose={accountDetail.close}
      >
        <AllCoinsPanel
          data={data}
          rows={byAsset}
          coins={coins}
          accounts={accounts}
          coinDetail={coinDetail}
        />
      </DetailPanel>
    );
  } else if (sellDetail.id || oldTaxFreeDetail.id) {
    panel = (
      <DetailPanel
        title={c.sellTitle}
        backLabel={c.back}
        onClose={sellDetail.id ? sellDetail.close : oldTaxFreeDetail.close}
      >
        {sellFailed ? (
          <SellPlanUnavailable onReload={sellFailed} />
        ) : sell?.goal ? (
          <GoalSellPanel plan={sell} all={byAsset} accounts={accounts} />
        ) : (
          <SellPlanPanel
            data={data}
            rows={byAsset}
            coins={coins}
            accounts={accounts}
            sell={sell}
          />
        )}
      </DetailPanel>
    );
  } else if (perfDetail.id === "paid" && performance?.crypto_plan) {
    panel = (
      <DetailPanel
        title={paidTitle}
        backLabel={c.back}
        onClose={perfDetail.close}
      >
        <PaidInPanel plan={performance.crypto_plan} kind={c.title} />
      </DetailPanel>
    );
  } else if (perfDetail.id && performance) {
    panel = (
      <DetailPanel
        title={c.perfPanelTitle}
        backLabel={c.back}
        onClose={perfDetail.close}
      >
        <PerformancePanel
          figures={performance.crypto}
          portfolios={portfolios}
          eyebrow={c.eyebrow}
          note={c.perfNote}
          plan={performance.crypto_plan}
          paidLink={perfDetail.childLinkProps("paid", c.perfPanelTitle)}
          tone="kc"
        />
      </DetailPanel>
    );
  } else if (statementDetail.id) {
    panel = (
      <DetailPanel
        title={t.statementTitle}
        backLabel={c.back}
        onClose={statementDetail.close}
      >
        <StatementCard />
      </DetailPanel>
    );
  }
  if (accounts.length === 0) {
    return (
      <DetailLayout panel={panel}>
        <CardStack>
          <Card variant="top" tone="accent" label={c.title}>
            <CardHead icon="K">{c.title}</CardHead>
            <span className="k-big2">{c.noCoinsTitle}</span>
            <OneLine>{c.noCoinsLine}</OneLine>
            <div className="krypto-wide">
              <Buttons>
                <Button link={{ href: "/accounts", "data-back": "none" }}>{c.addWallet}</Button>
              </Buttons>
            </div>
          </Card>
          {/* Phase 10 §7.58 (Luis, 13 Dec 2026): the export is uploaded right here. */}
          <Card variant="top" tone="accent" label={c.uploadExport}>
            <CardHead icon="B">{c.uploadExport}</CardHead>
            <OneLine>{c.uploadExportLine}</OneLine>
            <InPlaceUpload label={c.uploadExport} />
          </Card>
          {/* The year-end statements of past years stay reachable (mockup 33i frame 1c moved the
              card off the tab); a quiet line under the two cards. */}
          <p className="muted hint">
            <a {...statementDetail.linkProps("jahr")}>{t.statementButton} ›</a>
          </p>
        </CardStack>
      </DetailLayout>
    );
  }
  const free = byAsset.filter((row) => (row.tax_free_lots ?? 0) > 0);
  return (
    <DetailLayout panel={panel}>
      <div className="etf-cols">
        <CardStack>
          <MainCard
            data={data}
            accounts={accounts}
            link={accountDetail.linkProps("gesamt")}
            onRefreshed={onRefreshed}
          />
          {performance ? (
            <PerformanceCard
              title={c.perfTitle}
              icon="W"
              figures={performance.crypto}
              portfolios={portfolios}
              link={perfDetail.linkProps("krypto")}
              plan={performance.crypto_plan}
              paidLink={perfDetail.linkProps("paid")}
              tone="kc"
              lead="rate"
            />
          ) : null}
          {data.unfilled_movements ? (
            <div className="notice notice-warn" role="status">
              <p>
                {t.unfilled(data.unfilled_movements)}{" "}
                {(data.unfilled_account_ids ?? []).map((id, i) => (
                  <span key={id}>
                    {i > 0 ? " · " : ""}
                    <Link href={`/accounts/${id}`}>
                      {t.openMovements(accountOf(id)?.label ?? t.ofAccount)}
                    </Link>
                  </span>
                ))}
              </p>
            </div>
          ) : null}
        </CardStack>
        <CardStack label={t.positions}>
          {accounts.map((account) => (
            <AccountCard
              key={account.account_id}
              account={account}
              coins={coins.filter(
                (coin) => coin.account_id === account.account_id,
              )}
              portfolio={
                portfolios.find(
                  (row) => row.account_id === account.account_id,
                ) ?? null
              }
              waiting={
                (data.waiting ?? []).find(
                  (line) => line.account_id === account.account_id,
                )?.groups ?? 0
              }
              colour={colourOf(account.account_id)}
              link={accountDetail.linkProps(account.account_id)}
            />
          ))}
          {byAsset.length > 0 ? (
            <AllCoinsCard
              data={data}
              rows={byAsset}
              link={accountDetail.linkProps("coins")}
            />
          ) : null}
          {sellFailed ? (
            <SellPlanUnavailable onReload={sellFailed} />
          ) : sell?.goal ? (
            <GoalSellCard
              plan={sell}
              all={byAsset}
              link={sellDetail.linkProps("plan")}
            />
          ) : (
            <SellPlanCard
              data={data}
              rows={free}
              all={byAsset}
              link={sellDetail.linkProps("plan")}
              noLead={sell?.no_goal === "no_lead"}
            />
          )}
          <p className="muted hint">
            {t.priceSources}{" "}
            <InfoNote label={t.priceSources}>{t.cryptoAttribution}</InfoNote>
          </p>
        </CardStack>
      </div>
    </DetailLayout>
  );
}

// --- the cards --------------------------------------------------------------------------------

/** „Krypto“: the total with the exchanges' euros, its bar split by account with each one's part,
 * „Jetzt aktualisieren“ and the stand. The head is the link to the panel, so the button inside is
 * not a link in a link. */
function MainCard({
  data,
  accounts,
  link,
  onRefreshed,
}: {
  data: CryptoHoldings;
  accounts: CryptoAccount[];
  link: LinkProps;
  onRefreshed: () => void;
}) {
  const t = useT(assets);
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const parts: BarPart[] = accounts.map((account, index) => ({
    key: account.account_id,
    label: account.label,
    value: account.total_eur ?? account.value_eur,
    // The account's part of the total, the server's fraction rounded for the legend.
    figure:
      account.share != null
        ? f.percent((Math.round(Number(account.share) * 100) / 100).toFixed(2))
        : undefined,
    colour: depotClass(index),
  }));
  return (
    <Card variant="top" tone="kc" label={t.cryptoTotal}>
      <CardHead icon="K" link={link}>
        {c.title}
      </CardHead>
      <span className="k-xl" data-testid="crypto-total">
        {kf.euro(data.total_with_cash_eur ?? data.total_eur)}
      </span>
      <SplitBar parts={parts} label={t.inAccounts(accounts.length)} />
      <div className="krypto-foot">
        <CryptoRefresh onRefreshed={onRefreshed} />
        <span className="krypto-stand">
          {data.spot_read_at
            ? t.spotAt(f.time(data.spot_read_at))
            : kf.asOf(kf.shortDay(data.on))}
        </span>
      </div>
    </Card>
  );
}

/** A wallet's or exchange's card: its total, its gain and yearly return as chips, then what needs
 * a person: a line per gap that opens the panel, and a receipt without a purchase price with
 * „Eintragen“. The head is the link, so the button is not a link in a link. */
function AccountCard({
  account,
  coins,
  portfolio,
  waiting,
  colour,
  link,
}: {
  account: CryptoAccount;
  coins: CryptoCoin[];
  portfolio: PortfolioPerformance | null;
  waiting: number;
  colour: string;
  link: LinkProps;
}) {
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const figures = portfolio?.figures;
  const gain = figures?.gain_eur;
  const noPrice = coins.filter((coin) => coin.value_eur == null).length;
  const warns = [
    noPrice > 0 ? c.coinPriceMissing(noPrice) : null,
    waiting > 0 ? c.waitingCount(waiting) : null,
    // „2 Eingänge warten“ already says it; the gain's own word only when nothing else does.
    portfolio?.waiting && waiting === 0 ? c.gainWaitingShort : null,
  ].filter((line): line is string => line != null);
  // A coin with no price says „Kurs fehlt“ above; its receipts are not asked for a cost here.
  const noCost = coins
    .filter((coin) => coin.value_eur != null)
    .flatMap((coin) =>
      (coin.lots ?? []).filter(lacksCost).map((lot) => ({ coin, lot })),
    );
  const firstNoCost = noCost[0];
  return (
    <Card variant="top" className={colour} label={account.label}>
      <CardHead
        icon={initial(account.label)}
        link={{ ...link, "aria-label": account.label }}
      >
        {account.label}
      </CardHead>
      <span className="k-big">
        {kf.euro(account.total_eur ?? account.value_eur)}
      </span>
      {figures ? (
        <span className="k-chips">
          {gain != null ? (
            <>
              <Chip tone={isNegative(gain) ? "down" : "up"}>
                {c.gainChip(kf.signedEuro(gain))}
              </Chip>
              <WeightedChip
                percent={figures.money_weighted_percent}
                noPercent={figures.no_percent}
              />
              {figures.yearly_return != null ? (
                <Chip tone={isNegative(figures.yearly_return) ? "down" : "up"}>
                  {c.ratioChip(
                    f.percent(
                      (
                        Math.round(Number(figures.yearly_return) * 1000) / 1000
                      ).toFixed(3),
                    ),
                  )}
                </Chip>
              ) : (
                <NoRateChip figures={figures} />
              )}
            </>
          ) : (
            <Chip tone="warn">{c.gainOpenChip}</Chip>
          )}
        </span>
      ) : null}
      {warns.length > 0 ? (
        <div className="krypto-warns">
          {warns.map((line) => (
            <a key={line} {...link} className="krypto-warn-row">
              <Chip tone="warn">{line}</Chip>
              <span aria-hidden="true">›</span>
            </a>
          ))}
        </div>
      ) : null}
      {firstNoCost ? (
        <div className="krypto-todo">
          <span>
            <b>{c.noCostTitle(noCost.length)}</b>
            <span className="muted">
              {" "}
              {c.noCostLine(
                units(f, firstNoCost.lot.units_open, firstNoCost.coin.symbol),
                kf.shortDay(firstNoCost.lot.acquired_on),
              )}
            </span>
          </span>
          <Button secondary link={{ href: costHref(firstNoCost.lot) }}>
            {c.enterCost}
          </Button>
        </div>
      ) : null}
    </Card>
  );
}

/** „Alle Coins“: the coins' value (the tab's total without the exchanges' euros), and how many. */
function AllCoinsCard({
  data,
  rows,
  link,
}: {
  data: CryptoHoldings;
  rows: CryptoAssetSum[];
  link: LinkProps;
}) {
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  // §7.33 (b), frame 14: a chip per coin more than 10 % below its average
  // deepest first (mockup 33i frame 14)
  const below = rows
    .filter((row) => row.average?.below && row.average.versus != null)
    .sort((a, b) => Number(a.average?.versus) - Number(b.average?.versus));
  return (
    <Card
      variant="top"
      tone="kc"
      link={{ ...link, "aria-label": c.allCoinsTitle }}
    >
      <CardHead icon="A" more>
        {c.allCoinsTitle}
      </CardHead>
      <span className="k-big">{kf.euro(data.total_eur)}</span>
      <OneLine>{c.coinsCount(rows.length)}</OneLine>
      {below.length > 0 ? (
        <span className="k-chips">
          {below.map((row) => (
            <Chip key={row.asset_id} tone="warn">
              {c.avgChipShort(
                coinLabel(row),
                wholePercent(f, row.average?.versus ?? "0"),
              )}
            </Chip>
          ))}
        </span>
      ) : null}
    </Card>
  );
}

/** „Verkaufsplan“: the euros sellable tax-free today and one row per coin that has a purchase
 * tax-free today (its tax-free amount and how many purchases), or „0 €“ and one line. The
 * server's sums (by_asset); the mockup's goal prices are not built. */
function SellPlanCard({
  data,
  rows,
  all,
  link,
  noLead = false,
}: {
  data: CryptoHoldings;
  rows: CryptoAssetSum[];
  all: CryptoAssetSum[];
  link: LinkProps;
  /** §7.29 (a), D390: the plan has no lead, so nothing is ready; the line says so */
  noLead?: boolean;
}) {
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  return (
    <Card variant="top" tone="kb" link={{ ...link, "aria-label": c.sellTitle }}>
      <CardHead icon="V" more>
        {c.sellTitle}
      </CardHead>
      <span className="k-big">{kf.euro(data.tax_free_today_eur)}</span>
      <OneLine>
        {noLead ? c.sellNoLeadLine : rows.length > 0 ? c.sellLine : c.sellNone}
        {data.tax_free_today_excluded
          ? ` · ${c.taxFreeCardExcluded(data.tax_free_today_excluded)}`
          : ""}
      </OneLine>
      {rows.length > 0 ? (
        <div className="krypto-sellrows">
          {rows.map((row) => (
            <div key={row.asset_id} className="krypto-sellrow">
              <span>
                <b>
                  <Dot index={all.indexOf(row)} />
                  {coinLabel(row)}
                </b>
                <span className="muted">
                  {c.sellRowSub(
                    units(f, row.tax_free_units, row.symbol),
                    row.tax_free_lots ?? 0,
                  )}
                </span>
              </span>
              <b>
                {row.tax_free_value_eur != null
                  ? kf.euro(row.tax_free_value_eur)
                  : "–"}
              </b>
            </div>
          ))}
        </div>
      ) : null}
    </Card>
  );
}

// --- the panels -------------------------------------------------------------------------------

/** The main card's panel: the accounts add up to the main number; where the prices come from;
 * the year-end statement (D190), which left the tab as a card (mockup 33i frame 1c). */
function TotalPanel({
  data,
  accounts,
  statementDetail,
}: {
  data: CryptoHoldings;
  accounts: CryptoAccount[];
  statementDetail: Detail;
}) {
  const t = useT(assets);
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const toStatement = useChildLink(statementDetail);
  const total = data.total_with_cash_eur ?? data.total_eur;
  const lines: CalcLine[] = accounts.map((account, index) => ({
    key: account.account_id,
    op: index === 0 ? "" : "+",
    label: (
      <>
        <Dot index={index} />
        {account.label}
      </>
    ),
    value: kf.euro(account.total_eur ?? account.value_eur),
  }));
  if (
    sumsTo(
      accounts.map((account) => account.total_eur ?? account.value_eur),
      total,
    )
  ) {
    lines.push({ key: "sum", op: "=", label: c.title, value: kf.euro(total) });
  }
  const coinsLine = [
    t.coins((data.coins ?? []).length),
    t.inAccounts(accounts.length),
  ].join(" ");
  const notes = [
    ...(data.cash_eur && Number(data.cash_eur) !== 0
      ? [{ text: c.cashNote(kf.euro(data.cash_eur)) }]
      : []),
    { text: c.mainNote },
    { text: t.cryptoAttribution },
  ];
  return (
    <>
      <PanelHead
        eyebrow={c.eyebrow}
        number={kf.euro(total)}
        tone="kc"
        sub={`${coinsLine}${data.unvalued_coins ? ` · ${t.unvaluedCoins(data.unvalued_coins)}` : ""}`}
      />
      <PanelBody>
        <PanelStep title={`1 · ${c.mainStep1}`}>
          <Calc lines={lines} label={c.mainStep1} />
        </PanelStep>
        <PanelStep title={`2 · ${c.mainStep2}`}>
          <RowList>
            <FigureRow label={c.priceMorning} sub={c.priceMorningLine} />
            <FigureRow
              label={c.priceNow}
              sub={c.priceNowLine}
              figure={data.spot_read_at ? f.time(data.spot_read_at) : undefined}
            />
          </RowList>
          <Footnotes notes={notes} />
        </PanelStep>
        <PanelStep title={`3 · ${c.statementStep}`}>
          <RowList>
            <LinkRow
              link={toStatement("jahr")}
              label={c.statementRow}
              sub={c.statementRowLine}
            />
          </RowList>
        </PanelStep>
      </PanelBody>
    </>
  );
}

/** One coin as a row that opens its panel: its amount and price moment, its value, its tax-free
 * state; a coin without a price says so with „kein Kurs“. */
function CoinRow({
  coin,
  data,
  where,
  link,
}: {
  coin: CryptoCoin;
  data: CryptoHoldings;
  where?: string;
  link: LinkProps;
}) {
  const t = useT(assets);
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const moment = priceMoment(t, f, coin, data);
  return (
    <LinkRow
      link={link}
      label={
        <>
          {coinLabel(coin)}
          {coin.value_eur == null ? (
            <>
              {" "}
              <Chip tone="warn">{t.noValue}</Chip>
            </>
          ) : null}
          {!coin.reconciled ? (
            <>
              {" "}
              <Chip tone="warn">{c.checkDiffers}</Chip>
            </>
          ) : null}
        </>
      }
      sub={[
        units(f, coin.units, coin.symbol),
        where,
        moment,
        holdingText(t, f, coin),
      ]
        .filter(Boolean)
        .join(" · ")}
      figure={coin.value_eur != null ? kf.euro(coin.value_eur) : "–"}
    />
  );
}

/** An exchange's or wallet's panel: what waits for a person first, then its coins (and an
 * exchange's euros) adding up to its total, its gain and payments, and the check: per address
 * against the blockchain for a wallet, per coin for an exchange. */
function AccountPanel({
  account,
  owner,
  coins,
  portfolio,
  data,
  coinDetail,
}: {
  account: CryptoAccount;
  owner: string | null;
  coins: CryptoCoin[];
  portfolio: PortfolioPerformance | null;
  data: CryptoHoldings;
  coinDetail: Detail;
}) {
  const t = useT(assets);
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const toCoin = useChildLink(coinDetail);
  const waiting =
    (data.waiting ?? []).find(
      (line) => line.account_id === account.account_id,
    ) ?? null;
  // §7.26 (c) 1, Q-O226: one day; two in one month „10. und 24. Nov.“; two „10. Okt. und 24. Nov.“;
  // three or more „seit 10. Okt.“.
  const waitingDays = (days: string[]): string | null => {
    if (days.length === 0) return null;
    const [first, last] = [days[0] ?? "", days[1] ?? ""];
    if (days.length === 2 && first.slice(0, 7) === last.slice(0, 7))
      return c.waitingSameMonth(
        String(Number(first.slice(8, 10))),
        kf.shortDay(last),
      );
    return c.waitingDays(days.map((day) => kf.shortDay(day)));
  };
  const wallet = account.kind === "wallet";
  // The steps are numbered as they are drawn.
  const figures = portfolio?.figures;
  const perfSteps = figures
    ? figures.gain_eur != null
      ? 2
      : figures.paid_in_eur != null
        ? 1
        : 0
    : 0;
  // §7.29 (e), D394 (frames 7, 7b): a wallet's „Gewinn seit Kauf“, the server's sums over the
  // coins whose gain is known; an exchange keeps its performance steps only (no frame draws both)
  const gainKnown = wallet && account.unrealized_eur != null && account.bought_eur != null && account.bought_value_eur != null;
  const order = [
    waiting ? "waiting" : null,
    "coins",
    gainKnown ? "gain" : null,
    ...Array<string>(perfSteps).fill("perf"),
    portfolio ? "pay" : null,
    coins.length > 0 || wallet ? "check" : null,
  ].filter((key): key is string => key != null);
  const num = (key: string) => order.indexOf(key) + 1;
  const cash = account.cash_eur ?? "0.00";
  const total = account.total_eur ?? account.value_eur;
  const lines: CalcLine[] = [];
  if (Number(cash) !== 0) {
    lines.push({
      key: "coins",
      op: "carry",
      label: c.coinsRow,
      value: kf.euro(account.value_eur),
    });
    lines.push({
      key: "cash",
      op: "+",
      label: c.cashRow,
      value: kf.euro(cash),
    });
    if (sumsTo([account.value_eur, cash], total))
      lines.push({
        key: "sum",
        op: "=",
        label: account.label,
        value: kf.euro(total),
      });
  } else if (
    sumsTo(
      coins.map((coin) => coin.value_eur),
      account.value_eur,
    )
  ) {
    lines.push({
      key: "sum",
      op: "=",
      label: account.label,
      value: kf.euro(account.value_eur),
    });
  }
  return (
    <>
      <PanelHead
        eyebrow={c.eyebrow}
        number={kf.euro(total)}
        tone="kf"
        chips={
          <Chip nb>
            {[account.provider ?? accountKindLabel(t, account.kind), owner]
              .filter(Boolean)
              .join(" · ")}
          </Chip>
        }
      />
      <PanelBody>
        {!owner ? (
          <PanelNote>
            <Link href={`/accounts/${account.account_id}`}>{t.setOwners}</Link>
          </PanelNote>
        ) : null}
        {waiting ? (
          <>
            <PanelStep title={`${num("waiting")} · ${c.waitingStep}`}>
              <RowList>
                {(waiting.coins ?? []).map((coin) => (
                  <FigureRow
                    key={coin.asset_id}
                    label={c.waitingOn(
                      coin.groups || waiting.groups,
                      coinLabel(coin),
                    )}
                    sub={
                      waitingDays(coin.days ?? []) ??
                      t.waitingTx(waiting.groups)
                    }
                    figure={
                      <span className="krypto-lotfig">
                        <Chip tone="warn">{c.waitingCheck}</Chip>
                        <b>{units(f, coin.units, coin.symbol)}</b>
                      </span>
                    }
                  />
                ))}
              </RowList>
              <PanelNote>{waiting.text}</PanelNote>
            </PanelStep>
            <LinkCard
              link={{ href: waiting.href }}
              label={waiting.action}
              sub={c.allMovementsWhere(account.label)}
            />
          </>
        ) : null}
        <PanelStep
          title={`${num("coins")} · ${c.accountStep1(account.kind === "exchange")}`}
        >
          {coins.length === 0 ? (
            <PanelNote>{t.noCoins(f.date(data.on))}</PanelNote>
          ) : (
            <FoldedRows
              rows={coins}
              flagged={(coin) => coin.value_eur == null || !coin.reconciled}
              render={(coin) => (
                <CoinRow
                  key={coinKey(coin)}
                  coin={coin}
                  data={data}
                  link={toCoin(coinKey(coin))}
                />
              )}
              openLabel={c.allCoinsMore(coins.length)}
              closeLabel={c.less}
              label={t.coinsOfAccount}
            />
          )}
          {lines.length > 0 ? <Calc lines={lines} /> : null}
        </PanelStep>
        {gainKnown ? (
          <PanelStep title={`${num("gain")} · ${c.coinStep2}`}>
            <Calc
              label={c.coinStep2}
              lines={[
                { key: "value", op: "carry", label: c.coinValueToday, value: kf.euro(account.bought_value_eur!) },
                {
                  key: "cost",
                  op: "−",
                  label: (
                    <>
                      {c.coinBoughtFor} <Fn n={1} />
                    </>
                  ),
                  value: kf.euro(account.bought_eur!),
                },
                { key: "gain", op: "=", label: c.coinGain, value: kf.signedEuro(account.unrealized_eur!) },
              ]}
            />
            <Footnotes
              notes={[
                { n: 1, text: c.accountGainNote },
                ...(account.unrealized_excluded ? [{ text: c.accountGainExcluded(account.unrealized_excluded) }] : []),
              ]}
            />
          </PanelStep>
        ) : null}
        {portfolio ? (
          <>
            <PerformanceSteps
              figures={portfolio.figures}
              portfolios={[portfolio]}
              first={num(gainKnown ? "gain" : "coins") + 1}
              note={c.perfNote}
            />
            <PanelStep title={`${num("pay")} · ${t.paymentsTitle}`}>
              <PaymentRows portfolio={portfolio} label={t.paymentsTitle} />
            </PanelStep>
          </>
        ) : null}
        {wallet ? (
          <PanelStep title={`${num("check")} · ${c.checkStep}`}>
            <AddressCheck account={account} coins={coins} waiting={waiting} />
          </PanelStep>
        ) : coins.length > 0 ? (
          <PanelStep title={`${num("check")} · ${c.checkExchange}`}>
            <RowList>
              {coins.map((coin) => (
                <FigureRow
                  key={coinKey(coin)}
                  label={coinLabel(coin)}
                  sub={units(f, coin.units, coin.symbol)}
                  figure={
                    <Chip tone={coin.reconciled ? "up" : "warn"}>
                      {coin.reconciled ? c.checkAgrees : c.checkDiffers}
                    </Chip>
                  }
                />
              ))}
            </RowList>
          </PanelStep>
        ) : null}
        <LinkCard
          link={{ href: `/accounts/${account.account_id}` }}
          label={c.allMovements(account.label)}
          sub={c.allMovementsWhere(account.label)}
        />
      </PanelBody>
    </>
  );
}

/** A wallet's check against the blockchain: each address (by its chain, never the address
 * itself, D179) with its last read and whether it held what the app counts (GET /wallets/{id}). */
function AddressCheck({
  account,
  coins,
  waiting,
}: {
  account: CryptoAccount;
  coins: CryptoCoin[];
  waiting: WalletWaiting | null;
}) {
  const t = useT(assets);
  const c = useT(cryptoText);
  const f = useFormat();
  const load = useCallback(
    () =>
      ok(
        api.GET("/api/wallets/{account_id}", {
          params: { path: { account_id: account.account_id } },
        }),
      ),
    [account.account_id],
  );
  const page = useLoad(load);
  return (
    <Loading state={page}>
      {(wallet) => {
        const addresses: WalletAddress[] = (wallet.addresses ?? []).filter(
          (address) => address.active,
        );
        return (
          <>
            {addresses.length === 0 ? null : (
              <RowList>
                {addresses.map((address) => {
                  const sync = address.last_sync;
                  const chain = CHAIN[address.chain as Chain] ?? address.chain;
                  // §7.26 (c) 2 (frames 7, 7b): the units the chain holds, then „stimmt“, the
                  // signed difference per coin, or for a run that waits, the waiting units of
                  // its coins on the account.
                  const held = (sync?.coins ?? [])
                    .map((coin) => units(f, coin.units, coin.symbol))
                    .join(" · ");
                  const signed = (amount: string, symbol?: string | null) =>
                    `${amount.startsWith("-") ? "" : "+"}${units(f, amount, symbol)}`;
                  const differs = (sync?.difference ?? []).map((coin) =>
                    signed(coin.units, coin.symbol),
                  );
                  const ids = new Set(
                    (sync?.coins ?? []).map((coin) => coin.asset_id),
                  );
                  const waits = sync?.waiting
                    ? (waiting?.coins ?? [])
                        .filter((coin) => ids.has(coin.asset_id))
                        .map((coin) => signed(coin.units, coin.symbol))
                    : [];
                  const chip = !sync?.finished_at ? (
                    <Chip tone="muted">{c.notReadYet}</Chip>
                  ) : differs.length > 0 ? (
                    <Chip tone="warn">{differs.join(" · ")}</Chip>
                  ) : waits.length > 0 ? (
                    <Chip tone="warn">{waits.join(" · ")}</Chip>
                  ) : sync.reconciled === false ? (
                    <Chip tone="warn">{c.checkDiffers}</Chip>
                  ) : (
                    <Chip tone="up">{c.checkAgrees}</Chip>
                  );
                  return (
                    <FigureRow
                      key={address.id}
                      label={address.label ?? c.addressRow(chain)}
                      sub={
                        sync?.finished_at
                          ? c.readAt(f.dateTime(sync.finished_at))
                          : undefined
                      }
                      figure={
                        <span className="krypto-lotfig">
                          {chip}
                          {held ? <b>{held}</b> : null}
                        </span>
                      }
                    />
                  );
                })}
              </RowList>
            )}
            {coins.some((coin) => !coin.reconciled) ? (
              <PanelNote>
                {t.notReconciled}{" "}
                <Link href={`/accounts/${account.account_id}`}>
                  {t.openWallet}
                </Link>
              </PanelNote>
            ) : null}
            <Footnotes notes={[{ text: c.checkNote }]} />
          </>
        );
      }}
    </Loading>
  );
}

/** „Alle Coins“: every coin once across the accounts, largest first, each opening its panel (a
 * coin on several accounts opens the panel that shows each), adding up to the coins' value; then
 * the exchanges' euros to reach the tab's total. */
function AllCoinsPanel({
  data,
  rows,
  coins,
  accounts,
  coinDetail,
}: {
  data: CryptoHoldings;
  rows: CryptoAssetSum[];
  coins: CryptoCoin[];
  accounts: CryptoAccount[];
  coinDetail: Detail;
}) {
  const t = useT(assets);
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const toCoin = useChildLink(coinDetail);
  const avgShort = useAverageShort();
  const label = (id: string) =>
    accounts.find((a) => a.account_id === id)?.label ?? "";
  const linkOf = (row: CryptoAssetSum) => {
    const positions = coins.filter((coin) => inRow(coin, row));
    if (positions.length === 1 && positions[0])
      return toCoin(coinKey(positions[0]));
    return toCoin(`all~${row.asset_id}`);
  };
  const lines: CalcLine[] = sumsTo(
    rows.map((row) => row.value_eur ?? "0.00"),
    data.total_eur,
  )
    ? [
        {
          key: "sum",
          op: "=",
          label: c.allCoinsTitle,
          value: kf.euro(data.total_eur),
        },
      ]
    : [];
  const cash = data.cash_eur ?? "0.00";
  const total = data.total_with_cash_eur ?? data.total_eur;
  const rest: CalcLine[] = [
    {
      key: "coins",
      op: "carry",
      label: c.allCoinsTitle,
      value: kf.euro(data.total_eur),
    },
    { key: "cash", op: "+", label: c.cashRow, value: kf.euro(cash) },
  ];
  if (sumsTo([data.total_eur, cash], total))
    rest.push({ key: "sum", op: "=", label: c.title, value: kf.euro(total) });
  return (
    <>
      <PanelHead
        eyebrow={c.eyebrow}
        number={kf.euro(data.total_eur)}
        tone="kc"
      />
      <PanelBody>
        <PanelStep title={`1 · ${c.allCoinsStep}`}>
          <FoldedRows
            rows={rows}
            flagged={(row) => row.value_eur == null}
            render={(row) => {
              const held = coins.filter((coin) => inRow(coin, row));
              return (
                <LinkRow
                  key={row.asset_id}
                  link={linkOf(row)}
                  label={
                    <>
                      {coinLabel(row)}
                      {row.value_eur == null ? (
                        <>
                          {" "}
                          <Chip tone="warn">{t.noValue}</Chip>
                        </>
                      ) : null}
                      {held.some((coin) => !coin.reconciled) ? (
                        <>
                          {" "}
                          <Chip tone="warn">{c.checkDiffers}</Chip>
                        </>
                      ) : null}
                      {row.average?.below ? (
                        <>
                          {" "}
                          <AverageChip average={row.average} />
                        </>
                      ) : null}
                    </>
                  }
                  sub={[
                    units(f, row.units, row.symbol),
                    avgShort(row.average),
                    (row.account_ids ?? []).map(label).join(" + "),
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                  figure={row.value_eur != null ? kf.euro(row.value_eur) : "–"}
                />
              );
            }}
            openLabel={c.allCoinsMore(rows.length)}
            closeLabel={c.less}
            label={c.allCoinsTitle}
          />
          {lines.length > 0 ? <Calc lines={lines} /> : null}
          <Footnotes
            notes={[
              { text: c.allCoinsWhere },
              { text: c.allCoinsNote },
              { text: c.avgAllCoins },
              { text: c.avgChipRule },
            ]}
          />
        </PanelStep>
        {Number(cash) !== 0 ? (
          <PanelStep title={`2 · ${c.restStep}`}>
            <Calc lines={rest} label={c.restStep} />
          </PanelStep>
        ) : null}
      </PanelBody>
    </>
  );
}

/** A coin held on several accounts (from „Alle Coins“): each account's amount and value, each
 * opening that account's coin panel, adding up to the coin's value. */
function AssetPanel({
  row,
  coins,
  accounts,
  data,
  coinDetail,
  rebuy,
}: {
  row: CryptoAssetSum;
  coins: CryptoCoin[];
  accounts: CryptoAccount[];
  data: CryptoHoldings;
  coinDetail: Detail;
  rebuy: SellRebuy | null;
}) {
  const c = useT(cryptoText);
  const kf = useKitFormat();
  const toCoin = useChildLink(coinDetail);
  // Each position of the coin, in the server's account order (largest first), each account with
  // its chain when the coin is a chain token.
  const order = row.account_ids ?? [];
  const held = coins
    .filter((coin) => inRow(coin, row))
    .sort((a, b) => order.indexOf(a.account_id) - order.indexOf(b.account_id));
  const where = (coin: CryptoCoin) => {
    const account =
      accounts.find((a) => a.account_id === coin.account_id)?.label ?? "";
    const chain = coin.chain
      ? (CHAIN[coin.chain as Chain] ?? coin.chain)
      : null;
    return chain ? `${account} · ${chain}` : account;
  };
  const lines: CalcLine[] =
    row.value_eur != null &&
    sumsTo(
      held.map((coin) => coin.value_eur),
      row.value_eur,
    )
      ? [
          {
            key: "sum",
            op: "=",
            label: coinLabel(row),
            value: kf.euro(row.value_eur),
          },
        ]
      : [];
  return (
    <>
      <PanelHead
        eyebrow={c.eyebrow}
        number={row.value_eur != null ? kf.euro(row.value_eur) : "–"}
        tone="kc"
        chips={row.average?.below ? <AverageChip average={row.average} /> : undefined}
      />
      <PanelBody>
        <PanelStep title={`1 · ${c.whereStep}`}>
          <RowList>
            {held.map((coin) => (
              <CoinRow
                key={coinKey(coin)}
                coin={coin}
                data={data}
                where={where(coin)}
                link={toCoin(coinKey(coin))}
              />
            ))}
          </RowList>
          {lines.length > 0 ? <Calc lines={lines} /> : null}
        </PanelStep>
        {row.average ? (
          <AverageStep
            n={2}
            average={row.average}
            priceEur={held.find((coin) => coin.price_eur != null)?.price_eur}
            symbol={row.symbol}
          />
        ) : null}
        <RebuyLink coinId={row.asset_id} rebuy={rebuy} coinDetail={coinDetail} />
      </PanelBody>
    </>
  );
}

/** „Nachkaufen senkt den Schnitt ›“ (§7.33 (c), frame 16) when the coin has the chip: its table
 * is the sell plan's answer's, per coin over all its accounts (D424). */
function RebuyLink({
  coinId,
  rebuy,
  coinDetail,
}: {
  coinId: string;
  rebuy: SellRebuy | null;
  coinDetail: Detail;
}) {
  const toCoin = useChildLink(coinDetail);
  const failed = useContext(SellPlanFailed);
  if (failed) return <SellPlanUnavailable onReload={failed} />;
  if (!rebuy || !(rebuy.coins ?? []).some((row) => row.coin_id === coinId))
    return null;
  return <RebuyCard link={toCoin(`nachkauf~${coinId}`)} plan={rebuy} />;
}

/** One coin's or day's purchases in the sell plan, folding open (▸ closed, ▾ open). */
function CoinBlock({
  index = 0,
  dot = true,
  label,
  figure,
  sub,
  defaultOpen,
  children,
}: {
  index?: number;
  dot?: boolean;
  label: string;
  figure: ReactNode;
  sub?: string;
  defaultOpen: boolean;
  children: ReactNode;
}) {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <section className={`k-card krypto-block${open ? " krypto-open" : ""}`}>
      <button
        type="button"
        className="krypto-block-head"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="krypto-ar" aria-hidden="true">
          {open ? "▾" : "▸"}
        </span>
        <span className="krypto-block-name">
          <b>
            {dot ? <Dot index={index} /> : null}
            {label}
          </b>
          {sub ? <span className="muted">{sub}</span> : null}
        </span>
        <span className="krypto-block-fig">{figure}</span>
      </button>
      {open ? <div className="krypto-block-body">{children}</div> : null}
    </section>
  );
}

type SellView = "by_day" | "by_coin";

const lotAccountIds = (lot: { account_id: string; account_ids?: string[] }) =>
  (lot.account_ids ?? []).length > 0 ? lot.account_ids! : [lot.account_id];

const dayKey = (day: SellPlanDay) =>
  day.kind === "date" && day.day ? `date:${day.day}` : day.kind;

function sellStateChip(
  c: Translation<(typeof cryptoText)["de"]>,
  state: SellPlanLot["state"],
) {
  return state === "ready"
    ? { tone: "up" as const, text: c.stateReady }
    : state === "price_low"
      ? { tone: "warn" as const, text: c.statePriceLow }
      : state === "not_tax_free"
        ? { tone: "muted" as const, text: c.stateNotTaxFree }
        : state === "no_cost"
          ? { tone: "warn" as const, text: c.stateNoCost }
          : state === "no_price"
            ? { tone: "warn" as const, text: c.stateNoPrice }
            : null;
}

function SellViewToggle({
  value,
  onChange,
}: {
  value: SellView;
  onChange: (value: SellView) => void;
}) {
  const c = useT(cryptoText);
  return (
    <div className="krypto-sell-toggle">
      <SegSwitch
        label={c.sellViewLabel}
        value={value}
        onChange={onChange}
        tone="kb"
        options={[
          { value: "by_day", label: c.sellByDay },
          { value: "by_coin", label: c.sellByCoin },
        ]}
      />
    </div>
  );
}

function SellDayBlock({
  day,
  all,
  accountName,
  showGoal,
  defaultOpen,
}: {
  day: SellPlanDay;
  all: CryptoAssetSum[];
  accountName: (id: string) => string;
  showGoal: boolean;
  defaultOpen: boolean;
}) {
  const c = useT(cryptoText);
  const f = useFormat();
  const items = day.items ?? [];
  const title =
    day.kind === "tax_free_today"
      ? c.sellDayTaxFreeToday
      : day.kind === "unknown_origin"
        ? c.sellDayUnknownOrigin
        : day.day
          ? f.date(day.day)
          : c.sellDayUnknownOrigin;
  const subParts = [c.sellDayCoins(day.coin_count)];
  if (showGoal && Number(day.ready_eur) > 0) {
    subParts.push(c.sellDayReady(f.money(day.ready_eur)));
  }
  const allUnpriced = items.every((item) => item.value_eur == null);
  return (
    <CoinBlock
      dot={false}
      label={title}
      sub={subParts.join(" · ")}
      figure={
        allUnpriced ? (
          <span className="muted">–</span>
        ) : (
          <b>{f.money(day.total_eur)}</b>
        )
      }
      defaultOpen={defaultOpen}
    >
      <FoldedRows
        rows={items}
        flagged={(item) =>
          showGoal && (item.state === "ready" || item.state === "price_low")
        }
        render={(item) => (
          <SellDayItemRow
            key={item.lot_id}
            item={item}
            dayKind={day.kind}
            all={all}
            accountName={accountName}
            showGoal={showGoal}
          />
        )}
        openLabel={c.allLots(items.length)}
        closeLabel={c.less}
      />
    </CoinBlock>
  );
}

function SellDayItemRow({
  item,
  dayKind,
  all,
  accountName,
  showGoal,
}: {
  item: SellPlanDayItem;
  dayKind: SellPlanDay["kind"];
  all: CryptoAssetSum[];
  accountName: (id: string) => string;
  showGoal: boolean;
}) {
  const t = useT(assets);
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const colorIndex = Math.max(
    0,
    all.findIndex((row) => row.asset_id === item.coin_id),
  );
  const ids = lotAccountIds(item);
  const where =
    ids.length > 1 ? ids.map(accountName).filter(Boolean).join(" + ") : null;
  const merged =
    (item.lot_count ?? 1) > 1 ? c.sellMergedLots(item.lot_count ?? 1) : null;
  const now =
    item.price_eur != null ? price(f, kf.euro, item.price_eur) : null;
  const from =
    item.goal_price != null && now != null
      ? c.sellFrom(price(f, kf.euro, item.goal_price), now)
      : now != null
        ? c.sellPriceNow(now)
        : t.noValue;
  const state = sellStateChip(c, item.state);
  const unknown = Boolean(item.unknown_origin);
  return (
    <div className="krypto-lot">
      <div className="krypto-lot-line">
        <span className="krypto-day-coin">
          <Dot index={colorIndex} />
          <b>{coinLabel(item)}</b>{" "}
          <span className="muted">{units(f, item.units, item.symbol)}</span>
        </span>
        <b className="krypto-nowrap">
          {item.value_eur != null ? f.money(item.value_eur) : "–"}
        </b>
      </div>
      {unknown ? (
        <>
          <div className="krypto-lot-line">
            <span className="muted">
              {[f.date(item.acquired_on), where, merged]
                .filter(Boolean)
                .join(" · ")}
            </span>
            <Chip tone="warn">{t.lotUnknown}</Chip>
          </div>
          <div className="krypto-lot-sub muted">
            {now != null ? c.sellPriceNow(now) : t.noValue}
          </div>
        </>
      ) : showGoal && dayKind === "tax_free_today" ? (
        <>
          <div className="krypto-lot-line">
            <span className="muted">
              {[f.date(item.acquired_on), where, merged]
                .filter(Boolean)
                .join(" · ")}
            </span>
            {state ? <Chip tone={state.tone}>{state.text}</Chip> : null}
          </div>
          <div className="krypto-lot-sub muted">{from}</div>
        </>
      ) : showGoal ? (
        <div className="krypto-lot-line">
          <span className="muted">
            {[where, merged, from].filter(Boolean).join(" · ")}
          </span>
          {state ? (
            <Chip
              tone={item.state === "not_tax_free" ? undefined : state.tone}
              neutral={item.state === "not_tax_free"}
            >
              {state.text}
            </Chip>
          ) : null}
        </div>
      ) : (
        <div className="krypto-lot-line">
          <span className="muted">
            {[
              dayKind === "tax_free_today" ? f.date(item.acquired_on) : null,
              where,
              merged,
              now != null ? c.sellPriceNow(now) : t.noValue,
            ]
              .filter(Boolean)
              .join(" · ")}
          </span>
          {dayKind === "tax_free_today" ? (
            <Chip tone="up">{t.taxFree}</Chip>
          ) : (
            <span className="krypto-dashed">{c.sellNotYet}</span>
          )}
        </div>
      )}
    </div>
  );
}

/** The sell plan (mockup 33i frame 9, tax-free part): daily grouping by default (from
 * `sell.days`), toggleable to coin blocks (`sell.coins`), falling back to raw holdings lots only
 * when `sell` is absent. */
function SellPlanPanel({
  data,
  rows,
  coins,
  accounts,
  sell,
}: {
  data: CryptoHoldings;
  rows: CryptoAssetSum[];
  coins: CryptoCoin[];
  accounts: CryptoAccount[];
  sell: SellPlan | null;
}) {
  const t = useT(assets);
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const [view, setView] = useState<SellView>("by_day");
  const accountName = (id: string) =>
    accounts.find((a) => a.account_id === id)?.label ?? "";
  const days = sell?.days ?? [];
  const taxFreeDay = days.find((d) => d.kind === "tax_free_today") ?? null;
  const nextDay = days.find((d) => d.kind === "date" && d.day != null) ?? null;
  const sellCoins = (sell?.coins ?? []).filter(
    (coin) => (coin.lots ?? []).length > 0,
  );
  const firstSellFree =
    sellCoins.find((coin) =>
      (coin.lots ?? []).some((lot) => lot.tax_free && !lot.unknown_origin),
    ) ?? null;
  const shown = rows.filter((row) => (row.lots ?? 0) > 0);
  const firstFree = shown.find((row) => (row.tax_free_lots ?? 0) > 0);
  const headEuro =
    sell != null ? (taxFreeDay?.total_eur ?? "0.00") : data.tax_free_today_eur;
  const hasTaxFreeToday = sell != null ? taxFreeDay != null : firstFree != null;
  const excludedCount =
    sell != null
      ? (taxFreeDay?.items ?? []).filter((item) => item.value_eur == null).length
      : (data.tax_free_today_excluded ?? 0);
  const next = data.next_tranche;
  return (
    <>
      <PanelHead
        eyebrow={c.eyebrow}
        number={kf.euro(headEuro)}
        tone="kb"
        chips={<Chip nb>{hasTaxFreeToday ? c.sellLine : c.sellNone}</Chip>}
        sub={
          excludedCount > 0 ? c.taxFreeCardExcluded(excludedCount) : undefined
        }
      />
      <PanelBody>
        {sell ? <NoGoalNote plan={sell} /> : null}
        {days.length > 0 ? <SellViewToggle value={view} onChange={setView} /> : null}
        {view === "by_day" && days.length > 0
          ? days.map((day, idx) => (
              <SellDayBlock
                key={dayKey(day)}
                day={day}
                all={rows}
                accountName={accountName}
                showGoal={false}
                defaultOpen={idx === 0}
              />
            ))
          : sell != null
            ? sellCoins.map((coin) => {
                const lotList = coin.lots ?? [];
                const several =
                  new Set(lotList.flatMap(lotAccountIds)).size > 1;
                const freeLots = lotList.filter(
                  (lot) => lot.tax_free && !lot.unknown_origin,
                );
                const free = freeLots.length > 0;
                const freeUnits = free
                  ? (sumDecimals(freeLots.map((lot) => lot.units)) ?? "0")
                  : "0";
                const pricedValues = freeLots
                  .map((lot) => lot.value_eur)
                  .filter((v): v is string => v != null);
                const freeValue =
                  pricedValues.length > 0 ? sumDecimals(pricedValues) : null;
                return (
                  <CoinBlock
                    key={coin.coin_id}
                    index={Math.max(
                      0,
                      rows.findIndex((row) => row.asset_id === coin.coin_id),
                    )}
                    label={coinLabel(coin)}
                    sub={
                      free
                        ? c.sellBlockFree(units(f, freeUnits, coin.symbol))
                        : undefined
                    }
                    figure={
                      free ? (
                        <b>
                          {freeValue != null ? kf.euro(freeValue) : t.noValue}
                        </b>
                      ) : (
                        <span className="muted">{c.sellBlockNone}</span>
                      )
                    }
                    defaultOpen={coin === (firstSellFree ?? sellCoins[0])}
                  >
                    <FoldedRows
                      rows={lotList}
                      flagged={(lot) => lot.tax_free && !lot.unknown_origin}
                      render={(lot) => {
                        const ids = lotAccountIds(lot);
                        const where =
                          ids.length > 1 || several
                            ? ids.map(accountName).filter(Boolean).join(" + ")
                            : null;
                        return (
                          <SellPlanLotRow
                            key={lot.lot_id}
                            coin={coin}
                            lot={lot}
                            where={where}
                          />
                        );
                      }}
                      openLabel={c.allLots(lotList.length)}
                      closeLabel={c.less}
                    />
                  </CoinBlock>
                );
              })
            : shown.map((row) => {
                const held = coins.filter((coin) => inRow(coin, row));
                const several = held.length > 1;
                const lots = held
                  .flatMap((coin) =>
                    (coin.lots ?? []).map((lot) => ({ coin, lot })),
                  )
                  .sort((a, b) =>
                    a.lot.acquired_on.localeCompare(b.lot.acquired_on),
                  );
                const free = (row.tax_free_lots ?? 0) > 0;
                return (
                  <CoinBlock
                    key={row.asset_id}
                    index={rows.indexOf(row)}
                    label={coinLabel(row)}
                    sub={
                      free
                        ? c.sellBlockFree(
                            units(f, row.tax_free_units, row.symbol),
                          )
                        : undefined
                    }
                    figure={
                      free ? (
                        <b>
                          {row.tax_free_value_eur != null
                            ? kf.euro(row.tax_free_value_eur)
                            : t.noValue}
                        </b>
                      ) : (
                        <span className="muted">{c.sellBlockNone}</span>
                      )
                    }
                    defaultOpen={row === firstFree}
                  >
                    {lots.map(({ coin, lot }) => (
                      <SellLot
                        key={lot.id}
                        coin={coin}
                        lot={lot}
                        where={several ? accountName(coin.account_id) : null}
                      />
                    ))}
                  </CoinBlock>
                );
              })}
        <PanelStep title={`${c.sellNextStep}`}>
          {sell != null ? (
            nextDay ? (
              <RowList>
                {(nextDay.items ?? []).map((item) => {
                  const ids = lotAccountIds(item);
                  const where =
                    ids.length > 1
                      ? ids.map(accountName).filter(Boolean).join(" + ")
                      : accountName(item.account_id);
                  return (
                    <FigureRow
                      key={item.lot_id}
                      label={`${coinLabel(item)} · ${units(f, item.units, item.symbol)}`}
                      sub={[where, t.taxFreeFromLong(f.date(nextDay.day!))]
                        .filter(Boolean)
                        .join(" · ")}
                      figure={
                        item.value_eur != null ? f.money(item.value_eur) : "–"
                      }
                    />
                  );
                })}
              </RowList>
            ) : (
              <PanelNote>{t.noNextTaxFree}</PanelNote>
            )
          ) : next ? (
            <RowList>
              {(next.parts ?? []).map((part) => (
                <FigureRow
                  key={`${part.account_id}~${part.asset_id}`}
                  label={units(f, part.units, part.symbol)}
                  sub={`${accountName(part.account_id)} · ${t.taxFreeFromLong(f.date(next.on))}`}
                  figure={
                    part.value_eur != null ? kf.euro(part.value_eur) : "–"
                  }
                />
              ))}
            </RowList>
          ) : (
            <PanelNote>{t.noNextTaxFree}</PanelNote>
          )}
        </PanelStep>
        <PanelStep title={c.sellGainStep}>
          <RowList>
            <FigureRow
              label={t.unrealisedGain}
              sub={
                data.unrealized_excluded
                  ? t.unrealisedExcluded(data.unrealized_excluded)
                  : c.unrealisedLine
              }
              figure={kf.signedEuro(data.unrealized_eur)}
            />
          </RowList>
          <Footnotes
            notes={[
              { text: c.sellNote },
              { text: t.holdingYear },
              { text: t.fifoHint },
            ]}
          />
        </PanelStep>
      </PanelBody>
    </>
  );
}

/** Why the sell plan has no goal price (§7.26 (a) 1), with the way to Haushalt › Ziel. */
function NoGoalNote({ plan }: { plan: SellPlan }) {
  const c = useT(cryptoText);
  const reason = plan.plan_check
    ? c.sellPlanCheck
    : plan.no_goal === "no_goal"
      ? c.sellNoGoal
      : plan.no_goal === "reserve_goal"
        ? c.sellReserveGoal
        : plan.no_goal === "no_walk"
          ? c.sellNoWalk
          : plan.no_goal === "no_lead"
            ? c.sellNoLead
            : c.sellNotTracked;
  return (
    <PanelNote>
      {reason} <Link href="/household?tab=ziel">{c.sellToGoal} ›</Link>
    </PanelNote>
  );
}

/** The goal's sell card (mockup 33i frames 1, 1d): the euros ready to sell (tax-free and at or
 * above the goal price) and one row per coin that has a ready purchase, or „0 €“ and „Noch nichts
 * bereit“. Every figure is the server's (GET /holdings/crypto/sell-plan). */
function GoalSellCard({
  plan,
  all,
  link,
}: {
  plan: SellPlan;
  all: CryptoAssetSum[];
  link: LinkProps;
}) {
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const ready = (plan.coins ?? []).filter((coin) => (coin.ready_lots ?? 0) > 0);
  const colour = (coin: SellPlanCoin) =>
    Math.max(
      0,
      all.findIndex((row) => row.asset_id === coin.coin_id),
    );
  return (
    <Card variant="top" tone="kb" link={{ ...link, "aria-label": c.sellTitle }}>
      <CardHead icon="V" more>
        {c.sellTitle}
      </CardHead>
      <span className="k-big">{kf.euro(plan.ready_eur)}</span>
      <OneLine>{ready.length > 0 ? c.sellReadyLine : c.sellReadyNone}</OneLine>
      {ready.length > 0 ? (
        <div className="krypto-sellrows">
          {ready.map((coin) => (
            <div key={coin.coin_id} className="krypto-sellrow">
              <span>
                <b>
                  <Dot index={colour(coin)} />
                  {coinLabel(coin)}
                </b>
                <span className="muted">
                  {c.sellRowSub(
                    units(f, coin.ready_units, coin.symbol),
                    coin.ready_lots ?? 0,
                  )}
                </span>
              </span>
              <b>{kf.euro(coin.ready_eur)}</b>
            </div>
          ))}
        </div>
      ) : null}
    </Card>
  );
}

/** The sell plan with goal prices (mockup 33i frames 9, 9b, 9c): daily grouping by default
 * (from `plan.days`), toggleable to coin blocks (`plan.coins`), then „So rechnen wir“, folded.
 * Every figure is the server's; the calculation draws its lines, nothing is computed here. */
function GoalSellPanel({
  plan,
  all,
  accounts,
}: {
  plan: SellPlan;
  all: CryptoAssetSum[];
  accounts: CryptoAccount[];
}) {
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const [view, setView] = useState<SellView>("by_day");
  const goal = plan.goal;
  const days = plan.days ?? [];
  const coins = (plan.coins ?? []).filter(
    (coin) => (coin.lots ?? []).length > 0,
  );
  const firstReady = coins.find((coin) => (coin.ready_lots ?? 0) > 0) ?? null;
  const accountName = (id: string) =>
    accounts.find((a) => a.account_id === id)?.label ?? "";
  if (!goal) return null;
  return (
    <>
      <PanelHead
        eyebrow={c.eyebrow}
        number={kf.euro(plan.ready_eur)}
        tone="kb"
        chips={
          <>
            <Chip nb>{firstReady ? c.sellReadyLine : c.sellReadyNone}</Chip>
            {goal.rate != null ? (
              <Chip nb>{c.sellRate(f.percent(goal.rate))}</Chip>
            ) : null}
          </>
        }
      />
      <PanelBody>
        {days.length > 0 ? <SellViewToggle value={view} onChange={setView} /> : null}
        {view === "by_day" && days.length > 0
          ? days.map((day, idx) => (
              <SellDayBlock
                key={dayKey(day)}
                day={day}
                all={all}
                accountName={accountName}
                showGoal
                defaultOpen={idx === 0}
              />
            ))
          : coins.map((coin) => {
              const lotList = coin.lots ?? [];
              const several = new Set(lotList.flatMap(lotAccountIds)).size > 1;
              const ready = (coin.ready_lots ?? 0) > 0;
              return (
                <CoinBlock
                  key={coin.coin_id}
                  index={Math.max(
                    0,
                    all.findIndex((row) => row.asset_id === coin.coin_id),
                  )}
                  label={coinLabel(coin)}
                  sub={
                    ready
                      ? c.sellBlockReady(units(f, coin.ready_units, coin.symbol))
                      : undefined
                  }
                  figure={
                    ready ? (
                      <b>{kf.euro(coin.ready_eur)}</b>
                    ) : (
                      <span className="muted">{c.sellBlockNothing}</span>
                    )
                  }
                  defaultOpen={coin === (firstReady ?? coins[0])}
                >
                  {/* Over five purchases the first four show and „Alle N Käufe ▾“ opens the rest
                      (rule 10); a ready or price-low purchase never folds. */}
                  <FoldedRows
                    rows={lotList}
                    flagged={(lot) =>
                      lot.state === "ready" || lot.state === "price_low"
                    }
                    render={(lot) => {
                      const ids = lotAccountIds(lot);
                      const where =
                        ids.length > 1 || several
                          ? ids.map(accountName).filter(Boolean).join(" + ")
                          : null;
                      return (
                        <GoalSellLot
                          key={lot.lot_id}
                          coin={coin}
                          lot={lot}
                          unknown={Boolean(lot.unknown_origin)}
                          where={where}
                        />
                      );
                    }}
                    openLabel={c.allLots(lotList.length)}
                    closeLabel={c.less}
                  />
                </CoinBlock>
              );
            })}
        <SellHow plan={plan} />
      </PanelBody>
    </>
  );
}

/** One purchase with its goal price (mockup 33i frame 9): units and day, its value; „steuerfrei“
 * or „steuerfrei ab …“ with its state chip; „ab … € · jetzt … €“. */
function GoalSellLot({
  coin,
  lot,
  unknown,
  where,
}: {
  coin: SellPlanCoin;
  lot: SellPlanLot;
  unknown: boolean;
  where: string | null;
}) {
  const t = useT(assets);
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const state = sellStateChip(c, lot.state);
  const now = coin.price_eur != null ? price(f, kf.euro, coin.price_eur) : null;
  const from =
    lot.goal_price != null && now != null
      ? c.sellFrom(price(f, kf.euro, lot.goal_price), now)
      : now != null
        ? c.sellPriceNow(now)
        : t.noValue;
  const merged =
    (lot.lot_count ?? 1) > 1 ? c.sellMergedLots(lot.lot_count ?? 1) : null;
  return (
    <div className="krypto-lot">
      <div className="krypto-lot-line">
        <b>
          {units(f, lot.units, coin.symbol)} · {f.date(lot.acquired_on)}
        </b>
        <b>{lot.value_eur != null ? kf.euro(lot.value_eur) : "–"}</b>
      </div>
      <div className="krypto-lot-line">
        {unknown ? (
          <Chip tone="warn">{t.lotUnknown}</Chip>
        ) : lot.tax_free ? (
          <Chip tone="up">{t.taxFree}</Chip>
        ) : (
          <span className="muted">
            {t.taxFreeFromLong(f.date(lot.tax_free_from))}
          </span>
        )}
        {state && !unknown ? (
          <Chip
            tone={lot.state === "not_tax_free" ? undefined : state.tone}
            neutral={lot.state === "not_tax_free"}
          >
            {state.text}
          </Chip>
        ) : null}
      </div>
      <div className="krypto-lot-sub muted">
        {[where, merged, from].filter(Boolean).join(" · ")}
      </div>
    </div>
  );
}

/** One consolidated purchase from `sell.coins` without a goal price. */
function SellPlanLotRow({
  coin,
  lot,
  where,
}: {
  coin: SellPlanCoin;
  lot: SellPlanLot;
  where: string | null;
}) {
  const t = useT(assets);
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const unknown = Boolean(lot.unknown_origin);
  const merged =
    (lot.lot_count ?? 1) > 1 ? c.sellMergedLots(lot.lot_count ?? 1) : null;
  return (
    <div className="krypto-lot">
      <div className="krypto-lot-line">
        <b>
          {units(f, lot.units, coin.symbol)} · {f.date(lot.acquired_on)}
        </b>
        <b>{lot.value_eur != null ? kf.euro(lot.value_eur) : "–"}</b>
      </div>
      <div className="krypto-lot-line">
        {unknown ? (
          <Chip tone="warn">{t.lotUnknown}</Chip>
        ) : lot.tax_free ? (
          <Chip tone="up">{t.taxFree}</Chip>
        ) : (
          <span className="muted">
            {t.taxFreeFromLong(f.date(lot.tax_free_from))}
          </span>
        )}
        {!unknown && !lot.tax_free ? (
          <span className="krypto-dashed">{c.sellNotYet}</span>
        ) : null}
      </div>
      <div className="krypto-lot-sub muted">
        {[
          where,
          merged,
          coin.price_eur != null
            ? c.sellPriceNow(price(f, kf.euro, coin.price_eur))
            : t.noValue,
        ]
          .filter(Boolean)
          .join(" · ")}
      </div>
    </div>
  );
}

/** „So rechnen wir“ (mockup 33i frame 9b), folded: (1) what the goal needs from crypto today, (2)
 * that need per coin by the money paid in, (3) for one purchase how its „ab“ follows. The lines
 * are the server's figures; „=“ rows are drawn only where the parts add up (sumsTo). */
function SellHow({ plan }: { plan: SellPlan }) {
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const goal = plan.goal;
  if (!goal) return null;
  const counted = Number(goal.uncounted_eur) !== 0;
  const step1: CalcLine[] = counted
    ? [
        {
          key: "all",
          op: "carry",
          label: c.sellAllCoins,
          value: kf.euro(goal.total_eur),
        },
        {
          key: "uncounted",
          op: "−",
          label: c.sellUncounted,
          value: kf.euro(goal.uncounted_eur),
        },
        {
          key: "today",
          op: "=",
          label: c.sellToday,
          value: kf.euro(goal.counted_eur),
          result: false,
        },
      ]
    : [
        {
          key: "today",
          op: "carry",
          label: c.sellToday,
          value: kf.euro(goal.counted_eur),
        },
      ];
  step1.push({
    key: "lead",
    op: "−",
    label: c.sellLead,
    value: kf.euro(goal.lead_today_eur),
  });
  step1.push({
    key: "need",
    op: "=",
    label: c.sellNeed,
    value: kf.euro(goal.need_eur),
  });
  const shared = (plan.coins ?? []).filter((coin) => coin.need_eur != null);
  // The example: the first coin (the server's order) with a purchase that has a cost and an „ab“.
  const example = shared
    .map((coin) => ({
      coin,
      lot: (coin.lots ?? []).find(
        (lot) =>
          lot.goal_price != null &&
          lot.need_eur != null &&
          lot.cost_eur != null &&
          Number(lot.cost_eur) > 0,
      ),
    }))
    .find((pair) => pair.lot != null);
  const rate = goal.rate != null ? f.percent(goal.rate) : f.percent("0");
  return (
    <details className="prop-howc">
      <summary>{c.sellHow} ›</summary>
      <PanelStep title={`1 · ${c.sellHowStep1}`}>
        <Calc lines={step1} label={c.sellHowStep1} />
        <Footnotes
          notes={[
            {
              text: c.sellLeadNote(
                kf.euro(goal.lead_due_eur),
                f.month(goal.due_month),
                rate,
              ),
            },
          ]}
        />
      </PanelStep>
      <PanelStep title={`2 · ${c.sellHowStep2}`}>
        <RowList>
          {shared.map((coin) => (
            <FigureRow
              key={coin.coin_id}
              label={coinLabel(coin)}
              sub={c.sellPaidIn(kf.euro(coin.paid_in_eur))}
              figure={kf.euro(coin.need_eur ?? "0")}
            />
          ))}
        </RowList>
      </PanelStep>
      {example?.lot ? (
        <PanelStep
          title={`3 · ${c.sellHowStep3(coinLabel(example.coin), f.date(example.lot.acquired_on))}`}
        >
          <Calc
            label={c.sellHow}
            lines={[
              {
                key: "coin",
                op: "carry",
                label: c.sellNeedOf(coinLabel(example.coin)),
                value: kf.euro(example.coin.need_eur ?? "0"),
              },
              {
                key: "share",
                op: "×",
                label: c.sellShare,
                value: c.sellShareOf(
                  kf.euro(example.lot.cost_eur ?? "0"),
                  kf.euro(example.coin.paid_in_eur),
                ),
              },
              {
                key: "lot",
                op: "=",
                label: c.sellNeedLot,
                value: kf.euro(example.lot.need_eur ?? "0"),
              },
            ]}
          />
          <Calc
            label={c.sellFromPrice}
            lines={[
              {
                key: "need",
                op: "carry",
                label: c.sellNeedShort,
                value: kf.euro(example.lot.need_eur ?? "0"),
              },
              {
                key: "units",
                op: "÷",
                label: c.sellUnits,
                value: units(f, example.lot.units, example.coin.symbol),
              },
              {
                key: "from",
                op: "=",
                label: c.sellFromPrice,
                value: price(f, kf.euro, example.lot.goal_price ?? "0"),
              },
            ]}
          />
        </PanelStep>
      ) : null}
      <PanelStep title={c.sellHow}>
        <Footnotes
          notes={[
            { text: c.sellReadyRule },
            { text: c.sellTaxFreeRule },
            { text: c.sellPlain },
          ]}
        />
      </PanelStep>
    </details>
  );
}

/** One purchase in the sell plan: units and day, its value today; „steuerfrei“, or the exact day
 * it turns tax-free with „noch nicht steuerfrei“; the coin's price today. A receipt of open origin
 * has no purchase day: „Herkunft offen“. */
function SellLot({
  coin,
  lot,
  where,
}: {
  coin: CryptoCoin;
  lot: CryptoLot;
  where: string | null;
}) {
  const t = useT(assets);
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const unknown = lot.source === "unknown";
  return (
    <div className="krypto-lot">
      <div className="krypto-lot-line">
        <b>
          {units(f, lot.units_open, coin.symbol)} · {f.date(lot.acquired_on)}
        </b>
        <b>{lot.value_eur != null ? kf.euro(lot.value_eur) : "–"}</b>
      </div>
      <div className="krypto-lot-line">
        {unknown ? (
          <Chip tone="warn">{t.lotUnknown}</Chip>
        ) : lot.tax_free ? (
          <Chip tone="up">{t.taxFree}</Chip>
        ) : (
          <span className="muted">
            {t.taxFreeFromLong(f.date(lot.tax_free_from))}
          </span>
        )}
        {!unknown && !lot.tax_free ? (
          <span className="krypto-dashed">{c.sellNotYet}</span>
        ) : null}
      </div>
      <div className="krypto-lot-sub muted">
        {[
          where,
          coin.price_eur != null
            ? c.sellPriceNow(price(f, kf.euro, coin.price_eur))
            : t.noValue,
        ]
          .filter(Boolean)
          .join(" · ")}
      </div>
    </div>
  );
}

/** A coin's panel (mockup 33i frame 8): its value as amount × price, its gain since bought, the
 * gain in percent (the server's fraction), then each purchase held with its value and the day it
 * turns tax-free. */
function LotsPanel({
  coin,
  account,
  owner,
  data,
  row,
  rebuy,
  coinDetail,
}: {
  coin: CryptoCoin;
  account: CryptoAccount | undefined;
  owner: string | null;
  data: CryptoHoldings;
  row: CryptoAssetSum | undefined;
  rebuy: SellRebuy | null;
  coinDetail: Detail;
}) {
  const t = useT(assets);
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const lots = coin.lots ?? [];
  const gain = coin.unrealized_eur;
  const ratio = coin.unrealized_ratio;
  const moment =
    priceMoment(t, f, coin, data) ??
    (coin.price_on ? f.date(coin.price_on) : "");
  const valueLines: CalcLine[] = [
    {
      key: "units",
      op: "",
      label: c.coinAmount,
      value: units(f, coin.units, coin.symbol),
    },
  ];
  if (coin.price_eur != null) {
    valueLines.push({
      key: "price",
      op: "×",
      label: c.coinPriceAt(moment),
      value: price(f, kf.euro, coin.price_eur),
    });
    if (productHolds(coin.units, coin.price_eur, coin.value_eur ?? "")) {
      valueLines.push({
        key: "value",
        op: "=",
        label: coinLabel(coin),
        value: kf.euro(coin.value_eur),
      });
    }
  }
  const costLines: CalcLine[] =
    coin.cost_eur != null
      ? [
          {
            key: "value",
            op: "carry",
            label: c.coinValueToday,
            value: kf.euro(coin.value_eur),
          },
          {
            key: "cost",
            op: "−",
            label: c.coinBoughtFor,
            value: kf.euro(coin.cost_eur),
          },
        ]
      : [];
  if (
    costLines.length > 0 &&
    gain != null &&
    sumsTo([coin.value_eur, negate(coin.cost_eur ?? "0")], gain)
  ) {
    costLines.push({
      key: "gain",
      op: "=",
      label: c.coinGain,
      value: kf.signedEuro(gain),
    });
  }
  const ratioLines: CalcLine[] =
    gain != null && ratio != null && coin.cost_eur != null
      ? [
          {
            key: "gain",
            op: "carry",
            label: c.coinGain,
            value: kf.signedEuro(gain),
          },
          {
            key: "cost",
            op: "÷",
            label: c.coinBoughtFor,
            value: kf.euro(coin.cost_eur),
          },
          {
            key: "ratio",
            op: "=",
            label: c.coinSinceBought,
            value: signedPercent(f, ratio),
          },
        ]
      : [];
  const flaggedLot = (lot: CryptoLot) =>
    lot.source === "unknown" ||
    (lot.cost_eur == null && (lot.price_needs ?? []).length > 0);
  const steps = [
    "value",
    "gain",
    ...(ratioLines.length > 0 ? ["ratio"] : []),
    ...(coin.average ? ["average"] : []),
    "lots",
  ];
  const num = (key: string) => steps.indexOf(key) + 1;
  const example = lots.find((lot) => lot.source !== "unknown");
  return (
    <>
      <PanelHead
        eyebrow={`${c.eyebrow.split(" · ")[0]} · ${account?.label ?? ""}`}
        number={kf.euro(coin.value_eur)}
        tone="up"
        chips={
          <>
            {gain != null ? (
              <Chip tone={isNegative(gain) ? "down" : "up"}>
                {kf.signedEuro(gain)}
              </Chip>
            ) : null}
            {ratio != null ? (
              <Chip tone={isNegative(ratio) ? "down" : "up"}>
                {c.ratioSinceBought(signedPercent(f, ratio))}
              </Chip>
            ) : null}
            {row?.average?.below ? (
              <AverageChip average={row.average} />
            ) : null}
            <Chip nb>{holdingText(t, f, coin)}</Chip>
            {owner ? <Chip nb>{owner}</Chip> : null}
          </>
        }
      />
      <PanelBody>
        <PanelStep title={`${num("value")} · ${c.coinStep1}`}>
          <Calc lines={valueLines} label={c.coinStep1} />
        </PanelStep>
        <PanelStep title={`${num("gain")} · ${c.coinStep2}`}>
          {costLines.length > 0 ? (
            <Calc lines={costLines} label={c.coinStep2} />
          ) : (
            <RowList>
              <FigureRow label={c.coinBoughtFor} figure="–" />
              <FigureRow
                label={c.coinGain}
                figure={gain != null ? kf.signedEuro(gain) : "–"}
              />
            </RowList>
          )}
          {!coin.reconciled ? (
            <PanelNote>
              {t.notReconciled}{" "}
              <Link href={`/accounts/${coin.account_id}`}>{t.openWallet}</Link>
            </PanelNote>
          ) : null}
        </PanelStep>
        {ratioLines.length > 0 ? (
          <PanelStep title={`${num("ratio")} · ${c.coinStep3Ratio}`}>
            <Calc lines={ratioLines} label={c.coinStep3Ratio} />
          </PanelStep>
        ) : null}
        {coin.average ? (
          <AverageStep
            n={num("average")}
            average={coin.average}
            priceEur={coin.price_eur}
            symbol={coin.symbol}
          />
        ) : null}
        {row ? (
          <RebuyLink coinId={row.asset_id} rebuy={rebuy} coinDetail={coinDetail} />
        ) : null}
        <PanelStep title={`${num("lots")} · ${c.coinStepWhen}`}>
          <LotList coin={coin} lots={lots} flagged={flaggedLot} />
          <PanelNote>
            {t.taxFreeSellable(
              units(f, coin.tax_free_units, coin.symbol),
              coin.tax_free_value_eur != null
                ? f.money(coin.tax_free_value_eur)
                : null,
            )}
          </PanelNote>
          <Footnotes
            notes={[
              {
                text: example
                  ? c.taxFreeExample(
                      f.date(example.acquired_on),
                      f.date(example.tax_free_from),
                    )
                  : c.taxFreeNote,
              },
              { text: c.oldestFirst(account?.label ?? c.back) },
              { text: t.fifoHint },
            ]}
          />
        </PanelStep>
        <LinkCard
          link={{ href: `/accounts/${coin.account_id}` }}
          label={c.movementsOf(coinLabel(coin))}
          sub={c.allMovementsWhere(account?.label ?? c.back)}
        />
      </PanelBody>
    </>
  );
}

function LotList({
  coin,
  lots,
  flagged,
}: {
  coin: CryptoCoin;
  lots: CryptoLot[];
  flagged: (lot: CryptoLot) => boolean;
}) {
  const t = useT(assets);
  const c = useT(cryptoText);
  return (
    <FoldedRows
      rows={lots}
      flagged={flagged}
      render={(lot) => <LotRow key={lot.id} lot={lot} coin={coin} />}
      openLabel={c.allLots(lots.length)}
      closeLabel={c.less}
      label={t.openLots}
    />
  );
}

/** A coin no price source knows (mockup 33i frame 10): why, then the two ways out: type a price
 * (the same forms as Anlagen › Übersicht's), or hide it as a token never bought (POST
 * /assets/{id}/demote, D187; only a chain token with a contract, `hideable`). The coin's
 * purchases stay listed under them. */
function NoPricePanel({
  coin,
  account,
  data,
  onChanged,
  onHidden,
}: {
  coin: CryptoCoin;
  account: CryptoAccount | undefined;
  data: CryptoHoldings;
  onChanged: () => void;
  onHidden: () => void;
}) {
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const lots = coin.lots ?? [];
  const since = lots.length > 0 ? kf.shortDay(lots[0]!.acquired_on) : null;
  const chain = coin.chain ? (CHAIN[coin.chain as Chain] ?? coin.chain) : null;

  async function hide() {
    setBusy(true);
    setError(null);
    try {
      await ok(
        api.POST("/api/assets/{asset_id}/demote", {
          params: { path: { asset_id: coin.asset_id } },
        }),
      );
      onHidden();
      onChanged();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PanelHead
        eyebrow={`${c.eyebrow.split(" · ")[0]} · ${account?.label ?? ""}`}
        number={units(f, coin.units, coin.symbol ?? "Token")}
        tone="warn"
      />
      <PanelBody>
        <PanelStep title={`1 · ${c.coinWhyNoPrice}`}>
          <RowList>
            <FigureRow
              label={c.noPriceRow}
              sub={c.noPriceWhere(chain, since, account?.label ?? c.back)}
            />
          </RowList>
        </PanelStep>
        <PanelStep title={`2 · ${c.boughtStep}`}>
          <PriceBox
            assetId={coin.asset_id}
            day={data.on}
            dayLabel={kf.shortDay(data.on)}
            unitsText={units(f, coin.units, coin.symbol)}
            example="0.35"
            label={c.priceLabel(kf.shortDay(data.on))}
            onSaved={onChanged}
          />
          <RowList>
            <LinkRow
              link={{
                href: `/assets?kurs=${encodeURIComponent(coin.asset_id)}`,
              }}
              label={c.priceSource}
              sub={c.coinTypePriceWhere}
            />
          </RowList>
          <Footnotes notes={[{ text: c.coinWarning }]} />
        </PanelStep>
        {coin.hideable ? (
          <>
            <PriceBoxOr />
            <button
              type="button"
              className="k-card k-top krypto-hide"
              onClick={() => void hide()}
              disabled={busy}
            >
              <CardHead icon="A" more>
                {busy ? c.hiding : c.hideTitle}
              </CardHead>
              <OneLine>{c.hideLine}</OneLine>
            </button>
            <ErrorNotice error={error} />
          </>
        ) : null}
        {lots.length > 0 ? (
          <PanelStep title={c.heldStep}>
            <LotList coin={coin} lots={lots} flagged={() => false} />
          </PanelStep>
        ) : null}
        <LinkCard
          link={{ href: `/accounts/${coin.account_id}` }}
          label={c.movementsOf(coinLabel(coin))}
          sub={c.allMovementsWhere(account?.label ?? c.back)}
        />
      </PanelBody>
    </>
  );
}

function lotSource(t: T, source: string): string {
  const words: Record<string, string> = {
    acquisition: t.lotAcquisition,
    reward: t.lotReward,
    transfer: t.lotTransfer,
    unknown: t.lotUnknown,
  };
  return words[source] ?? source;
}

/** One open lot: its day, amount, origin and cost; on the right „steuerfrei“ or „ab <day>“ (the
 * exact day, D188 (3)) over its value. What a lot with no known price or origin needs is a to-do
 * with its button (principle 7). */
function LotRow({ lot, coin }: { lot: CryptoLot; coin: CryptoCoin }) {
  const t = useT(assets);
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const moved = (lot.moved_through ?? []).length > 0;
  const origin = `${lotSource(t, lot.source)}${moved ? ` · ${t.lotMoved}` : ""}`;
  const needs =
    lot.cost_eur == null && lot.source !== "unknown"
      ? (lot.price_needs ?? [])
      : [];
  return (
    <div className="etf-lot">
      <FigureRow
        label={f.date(lot.acquired_on)}
        sub={`${units(f, lot.units_open, coin.symbol)} · ${origin} · ${t.cost(lot.cost_eur != null ? f.money(lot.cost_eur) : costMissing(t, lot))}`}
        figure={
          <span className="krypto-lotfig">
            {/* A lot of open origin is dated the day it arrived, not a known purchase day: no
                „steuerfrei ab“ until a person assigns where it came from. */}
            {lot.source === "unknown" ? (
              <Chip tone="warn">{t.lotUnknown}</Chip>
            ) : lot.tax_free ? (
              <Chip tone="up">{t.taxFree}</Chip>
            ) : (
              <span className="krypto-dashed">
                {c.freeFromShort(f.date(lot.tax_free_from))}
              </span>
            )}
            <b>{lot.value_eur != null ? kf.euro(lot.value_eur) : "–"}</b>
          </span>
        }
      />
      {lot.source === "unknown" ? (
        <p className="k-note">
          {t.unknownOrigin} <Link href="/inbox">{t.assignInInbox}</Link>
        </p>
      ) : null}
      {needs.length > 0 ? (
        <Buttons>
          {needs.map((need) => (
            <Button
              key={`${need.asset_id}:${need.on}`}
              link={{
                href: `/assets?kurs=${encodeURIComponent(need.asset_id)}&tag=${encodeURIComponent(need.on)}`,
              }}
            >
              {t.typePriceFor(
                need.asset_id !== coin.asset_id && need.symbol
                  ? need.symbol
                  : "",
                f.date(need.on),
              )}
            </Button>
          ))}
        </Buttons>
      ) : null}
    </div>
  );
}

/** Why a lot has no cost, as a plain to-do (principle 7). */
function costMissing(t: T, lot: CryptoLot): string {
  if (lot.source === "unknown") return t.costOpenOrigin;
  if ((lot.price_needs ?? []).length > 0) return t.costOpenPrice;
  return t.costOpen;
}

// --- „Bestandsnachweis 31.12.<Jahr> erstellen“ (D190), opened from the main card's panel -------

function StatementCard() {
  const t = useT(assets);
  const lastYear = new Date().getFullYear() - 1;
  const [year, setYear] = useState(lastYear);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const load = useCallback(() => ok(api.GET("/api/exports/holdings")), []);
  const exports = useLoad(load);

  async function create() {
    setBusy(true);
    setError(null);
    try {
      await ok(api.POST("/api/exports/holdings", { body: { year } }));
      exports.reload();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card stack" aria-labelledby="statement-title">
      <h2 id="statement-title">{t.statementTitle}</h2>
      <p className="muted">{t.statementText}</p>
      <div
        className="row"
        style={{ gap: 8, flexWrap: "wrap", alignItems: "end" }}
      >
        <div className="field">
          <label htmlFor="statement-year">{t.year}</label>
          <select
            id="statement-year"
            value={year}
            onChange={(e) => setYear(Number(e.target.value))}
          >
            {[0, 1, 2].map((back) => (
              <option key={back} value={lastYear - back}>
                {lastYear - back}
              </option>
            ))}
          </select>
        </div>
        <button type="button" onClick={() => void create()} disabled={busy}>
          {busy ? t.creating : t.createStatement(year)}
        </button>
      </div>
      <ErrorNotice error={error} />
      <Loading state={exports}>
        {(rows) => <ExportList rows={rows} onRefresh={exports.reload} />}
      </Loading>
    </section>
  );
}

function ExportList({
  rows,
  onRefresh,
}: {
  rows: HoldingsExport[];
  onRefresh: () => void;
}) {
  const t = useT(assets);
  const f = useFormat();
  if (rows.length === 0) return <p className="muted">{t.noStatement}</p>;
  return (
    <>
      <ul className="asset-lots">
        {rows.map((row) => (
          <li key={row.id}>
            <strong>
              {f.date(row.as_of)} · {row.account_label}
            </strong>
            <span className="muted">
              {t.colCreated} {f.dateTime(row.created_at)}
            </span>
            <span>
              {row.pdf_url ? <a href={row.pdf_url}>PDF</a> : null}
              {" · "}
              {row.csv_url ? <a href={row.csv_url}>CSV</a> : null}
            </span>
          </li>
        ))}
      </ul>
      <p className="muted hint">
        {t.linksExpire}{" "}
        <button type="button" className="link" onClick={onRefresh}>
          {t.renewLinks}
        </button>
      </p>
    </>
  );
}
