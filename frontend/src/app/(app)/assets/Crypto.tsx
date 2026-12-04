"use client";

// Anlagen › Krypto (phase 7 step 6, docs/phases/phase-7.md D188 (5), D190, §14), in the redesign
// of phase 10 §7.14 (mockup 33i version 17): „Krypto“ as the main card with its bar split by
// account and „Jetzt aktualisieren“ in it, „Wertentwicklung · Krypto“, one card per wallet and
// exchange, „Alle Coins“, the sell cards („Heute steuerfrei verkaufbar“, „Nächste steuerfrei“,
// the gain not yet realised) and the foot link to „Bestandsnachweis 31.12.“. Every euro figure is
// the backend's (principle 1, GET /holdings/crypto and /assets/performance): nothing is summed
// here, and a „=“ row is drawn only when the server's parts add up (sumsTo).
//
// Every card with more opens a side panel with „›“ (rule 7); panels are cards (rule 9) and a list
// over five rows folds (rule 10). Panels (hash `#d-<kind>-<id>`): `krypto-<account>` an account
// (its coins, what waits for a person, the check against the blockchain, its gain and payments),
// `krypto-gesamt` the main card, `krypto-coins` all coins, `coin-<account>~<asset>` one coin with
// its lots (D267; each names its day, units, cost and „steuerfrei ab“, or „Kurs fehlt“ with
// „Kurs eintragen“ for the coin and day whose price is missing, principle 7), `steuerfrei-heute`
// the lots tax-free today and the next ones, `rendite-krypto` the performance and `nachweis-jahr`
// D190's immutable year-end statement per account. A wallet whose read movements wait for a
// person is counted nowhere above: its card says so and its panel links „Transaktionen prüfen“.
import Link from "next/link";
import { useCallback, useState } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import { CryptoRefresh } from "@/components/cryptoRefresh";
import { type Detail, DetailLayout, DetailPanel, useDetail } from "@/components/DetailPanel";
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
  useKitFormat,
} from "@/components/kit";
import { isNegative, sumsTo } from "@/components/reserveView";
import { Loading } from "@/components/ui";
import { useLoad } from "@/components/useLoad";
import { useFormat, useT, type Formatter, type Translation } from "@/i18n";
import { assets } from "@/i18n/assets";
import { cryptoText } from "@/i18n/cryptoTab";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { type AssetsPerformance, InfoNote, loadPerformance, type PortfolioPerformance } from "./Performance";
import {
  type BarPart,
  depotClass,
  FoldedRows,
  negate,
  PaymentRows,
  PerformanceCard,
  PerformancePanel,
  PerformanceSteps,
  productHolds,
  SplitBar,
} from "./PerformanceParts";
import { accountKindLabel, ownerLabel } from "./words";

type T = Translation<(typeof assets)["de"]>;
type CryptoHoldings = components["schemas"]["CryptoHoldings"];
type CryptoAccount = components["schemas"]["CryptoAccount"];
type CryptoCoin = components["schemas"]["CryptoCoin"];
type CryptoLot = components["schemas"]["CryptoLot"];
type HoldingsExport = components["schemas"]["HoldingsExport"];
type Owner = components["schemas"]["Owner"];
type LinkProps = ReturnType<Detail["linkProps"]>;

export function CryptoTab() {
  const load = useCallback(async () => {
    const [holdings, owners, performance] = await Promise.all([
      ok(api.GET("/api/holdings/crypto")),
      ok(api.GET("/api/owners")),
      // The gain since the start; the tab shows its coins without it.
      loadPerformance().catch(() => null),
    ]);
    return { holdings, owners, performance };
  }, []);
  const state = useLoad(load);
  return (
    <Loading state={state}>
      {({ holdings, owners, performance }) => (
        <Crypto data={holdings} owners={owners} performance={performance} onRefreshed={state.reload} />
      )}
    </Loading>
  );
}

function coinLabel(coin: { symbol?: string | null; name?: string }): string {
  if (coin.symbol && coin.name && coin.name !== coin.symbol) return `${coin.name} (${coin.symbol})`;
  return coin.symbol ?? coin.name ?? "Coin";
}

const coinKey = (coin: CryptoCoin) => `${coin.account_id}~${coin.asset_id}`;

/** The day before an ISO day, as an ISO day. */
function dayBefore(day: string): string {
  const d = new Date(`${day}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() - 1);
  return d.toISOString().slice(0, 10);
}

/** Where a coin's price stands (D291): „Stand 14:32“ for a price read on demand today; once one
 * was read today, a coin still at a daily price says so: „Kurs von gestern“ for the last close
 * (yesterday's, or a feed's row of today, which is its midnight snapshot), else its day. */
function priceMoment(t: T, f: Formatter, coin: CryptoCoin, data: CryptoHoldings): string | null {
  if (coin.price_source === "spot" && coin.price_read_at) return t.spotAt(f.time(coin.price_read_at));
  if (!data.spot_read_at || !coin.price_on) return null;
  if (coin.price_source !== "coingecko_daily" && coin.price_source !== "kraken_daily") return null;
  return coin.price_on >= dayBefore(data.on) ? t.yesterdaysPrice : t.asOf(f.date(coin.price_on));
}

/** „steuerfrei“, „ab <Datum>“ or „k von n steuerfrei“ over the coin's open lots. */
function holdingText(t: T, f: Formatter, coin: CryptoCoin): string {
  const lots = coin.lots ?? [];
  const free = lots.filter((lot) => lot.tax_free).length;
  if (lots.length > 0 && free === lots.length) return t.taxFree;
  if (free === 0) return coin.next_tax_free_from ? t.taxFreeFrom(f.date(coin.next_tax_free_from)) : "–";
  return t.taxFreeOf(free, lots.length);
}

function initial(label: string): string {
  const word = label.trim().split(/\s+/)[0] ?? label;
  return (word[0] ?? "K").toUpperCase();
}

function Crypto({
  data,
  owners,
  performance,
  onRefreshed,
}: {
  data: CryptoHoldings;
  owners: Owner[];
  performance: AssetsPerformance | null;
  onRefreshed: () => void;
}) {
  const t = useT(assets);
  const c = useT(cryptoText);
  const coinDetail = useDetail("coin");
  const accountDetail = useDetail("krypto");
  const taxFreeDetail = useDetail("steuerfrei");
  const statementDetail = useDetail("nachweis");
  const perfDetail = useDetail("rendite");
  const f = useFormat();
  const coins = data.coins ?? [];
  // The accounts, largest first; the colours follow this order.
  const accounts = [...(data.accounts ?? [])].sort((a, b) => Number(b.value_eur) - Number(a.value_eur));
  const portfolios = (performance?.portfolios ?? []).filter((portfolio) => portfolio.kind !== "depot");
  const accountOf = (id: string) => accounts.find((a) => a.account_id === id);
  const owner = (account: CryptoAccount | undefined) =>
    account && (account.ownership ?? []).length > 0 ? ownerLabel(t, f, account.ownership ?? [], owners) : null;
  const selectedCoin = coins.find((coin) => coinKey(coin) === coinDetail.id) ?? null;
  const selectedAccount = accounts.find((account) => account.account_id === accountDetail.id) ?? null;
  let panel = null;
  if (selectedCoin) {
    panel = (
      <DetailPanel
        title={coinLabel(selectedCoin)}
        backLabel={accountOf(selectedCoin.account_id)?.label ?? c.back}
        onClose={() => accountDetail.open(selectedCoin.account_id)}
      >
        <LotsPanel
          coin={selectedCoin}
          account={accountOf(selectedCoin.account_id)}
          owner={owner(accountOf(selectedCoin.account_id))}
          data={data}
        />
      </DetailPanel>
    );
  } else if (selectedAccount) {
    panel = (
      <DetailPanel title={selectedAccount.label} backLabel={c.back} onClose={accountDetail.close}>
        <AccountPanel
          account={selectedAccount}
          owner={owner(selectedAccount)}
          coins={coins.filter((coin) => coin.account_id === selectedAccount.account_id)}
          portfolio={portfolios.find((portfolio) => portfolio.account_id === selectedAccount.account_id) ?? null}
          data={data}
          linkProps={(coin) => coinDetail.linkProps(coinKey(coin))}
        />
      </DetailPanel>
    );
  } else if (accountDetail.id === "gesamt") {
    panel = (
      <DetailPanel title={c.title} backLabel={c.back} onClose={accountDetail.close}>
        <TotalPanel data={data} accounts={accounts} />
      </DetailPanel>
    );
  } else if (accountDetail.id === "coins") {
    panel = (
      <DetailPanel title={c.allCoinsTitle} backLabel={c.back} onClose={accountDetail.close}>
        <AllCoinsPanel
          data={data}
          coins={coins}
          accounts={accounts}
          linkProps={(coin) => coinDetail.linkProps(coinKey(coin))}
        />
      </DetailPanel>
    );
  } else if (taxFreeDetail.id) {
    panel = (
      <DetailPanel title={t.taxFreeTitle} backLabel={c.back} onClose={taxFreeDetail.close}>
        <TaxFreePanel data={data} coins={coins} accounts={accounts} />
      </DetailPanel>
    );
  } else if (perfDetail.id && performance) {
    panel = (
      <DetailPanel title={c.perfPanelTitle} backLabel={c.back} onClose={perfDetail.close}>
        <PerformancePanel figures={performance.crypto} portfolios={portfolios} eyebrow={c.eyebrow} note={c.perfNote} />
      </DetailPanel>
    );
  } else if (statementDetail.id) {
    panel = (
      <DetailPanel title={t.statementTitle} backLabel={c.back} onClose={statementDetail.close}>
        <StatementCard />
      </DetailPanel>
    );
  }
  if (accounts.length === 0) {
    return (
      <CardStack>
        <Card variant="top" tone="kf" label={c.title}>
          <CardHead icon="K">{c.title}</CardHead>
          <span className="k-big2">{c.noCoinsTitle}</span>
          <OneLine>{c.noCoinsLine}</OneLine>
          <Buttons>
            <Button link={{ href: "/accounts" }}>{c.addWallet}</Button>
          </Buttons>
        </Card>
        <LinkCard link={{ href: "/documents" }} label={c.uploadExport} sub={c.uploadExportLine} />
        <StatementCard />
      </CardStack>
    );
  }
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
            />
          ) : null}
          {data.unfilled_movements ? (
            <div className="notice notice-warn" role="status">
              <p>
                {t.unfilled(data.unfilled_movements)}{" "}
                {(data.unfilled_account_ids ?? []).map((id, i) => (
                  <span key={id}>
                    {i > 0 ? " · " : ""}
                    <Link href={`/accounts/${id}`}>{t.openMovements(accountOf(id)?.label ?? t.ofAccount)}</Link>
                  </span>
                ))}
              </p>
            </div>
          ) : null}
        </CardStack>
        <CardStack label={t.positions}>
          {accounts.map((account, index) => (
            <AccountCard
              key={account.account_id}
              account={account}
              coins={coins.filter((coin) => coin.account_id === account.account_id)}
              portfolio={portfolios.find((row) => row.account_id === account.account_id) ?? null}
              waiting={(data.waiting ?? []).find((line) => line.account_id === account.account_id)?.groups ?? 0}
              owner={owner(account)}
              colour={depotClass(index)}
              link={accountDetail.linkProps(account.account_id)}
            />
          ))}
          {coins.length > 0 ? <AllCoinsCard count={coins.length} link={accountDetail.linkProps("coins")} /> : null}
          <SellCards data={data} accounts={accounts} link={taxFreeDetail.linkProps("heute")} />
          <LinkCard link={statementDetail.linkProps("jahr")} label={t.statementButton} sub={t.statementTitle} />
          <p className="muted hint">
            {t.priceSources} <InfoNote label={t.priceSources}>{t.cryptoAttribution}</InfoNote>
          </p>
        </CardStack>
      </div>
    </DetailLayout>
  );
}

// --- the cards --------------------------------------------------------------------------------

/** „Krypto“: the total, its bar split by account, „Jetzt aktualisieren“ and the stand. The head
 * is the link to the panel, so the button inside is not a link in a link. */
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
  const kf = useKitFormat();
  const parts: BarPart[] = accounts.map((account, index) => ({
    key: account.account_id,
    label: account.label,
    value: account.value_eur,
    figure: kf.euro(account.value_eur),
    colour: depotClass(index),
  }));
  return (
    <Card variant="top" tone="kf" label={t.cryptoTotal}>
      <CardHead icon="K" link={link}>
        {c.title}
      </CardHead>
      <span className="k-xl" data-testid="crypto-total">
        {kf.euro(data.total_eur)}
      </span>
      <SplitBar parts={parts} label={t.inAccounts(accounts.length)} />
      <span className="k-foot">
        <span>
          {t.coins((data.coins ?? []).length)} {t.inAccounts(accounts.length)}
          {data.unvalued_coins ? ` · ${t.unvaluedCoins(data.unvalued_coins)}` : ""}
        </span>
        <span>{kf.asOf(kf.shortDay(data.on))}</span>
      </span>
      <CryptoRefresh onRefreshed={onRefreshed} />
    </Card>
  );
}

/** What a wallet or exchange card says needs a person, by the server's own figures. */
function AccountCard({
  account,
  coins,
  portfolio,
  waiting,
  owner,
  colour,
  link,
}: {
  account: CryptoAccount;
  coins: CryptoCoin[];
  portfolio: PortfolioPerformance | null;
  waiting: number;
  owner: string | null;
  colour: string;
  link: LinkProps;
}) {
  const t = useT(assets);
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const figures = portfolio?.figures;
  const gain = figures?.gain_eur;
  const noPrice = coins.filter((coin) => coin.value_eur == null).length;
  const warns = [
    noPrice > 0 ? c.coinPriceMissing(noPrice) : null,
    waiting > 0 ? c.waitingCount(waiting) : null,
    portfolio?.waiting ? t.gainWaiting : null,
  ].filter((line): line is string => line != null);
  return (
    <Card variant="top" className={colour} link={{ ...link, "aria-label": account.label }}>
      <CardHead icon={initial(account.label)} more>
        {account.label}
      </CardHead>
      <span className="k-big">{kf.euro(account.value_eur)}</span>
      {figures ? (
        <span className="k-chips">
          {gain != null ? (
            <>
              <Chip tone={isNegative(gain) ? "down" : "up"}>{c.gainChip(kf.signedEuro(gain))}</Chip>
              {figures.yearly_return != null ? <Chip nb>{c.ratioChip(f.percent((Math.round(Number(figures.yearly_return) * 1000) / 1000).toFixed(3)))}</Chip> : null}
            </>
          ) : (
            <Chip tone="warn">{c.gainOpenChip}</Chip>
          )}
        </span>
      ) : null}
      <OneLine>
        {[account.provider ?? accountKindLabel(t, account.kind), c.coinsCount(coins.length), owner].filter(Boolean).join(" · ")}
      </OneLine>
      {warns.map((line) => (
        <span key={line} className="etf-warn">
          {line}
        </span>
      ))}
    </Card>
  );
}

function AllCoinsCard({ count, link }: { count: number; link: LinkProps }) {
  const c = useT(cryptoText);
  return (
    <Card variant="top" tone="kb" link={{ ...link, "aria-label": c.allCoinsTitle }}>
      <CardHead icon="A" more>
        {c.allCoinsTitle}
      </CardHead>
      <span className="k-big">{c.coinsCount(count)}</span>
      <OneLine>{c.allCoinsLine(count)}</OneLine>
    </Card>
  );
}

/** What can be sold, and the gain not yet realised: „Heute steuerfrei verkaufbar“ and „Nächste
 * steuerfrei“ open the lots panel (the mockup's „Verkaufsplan“ needs goal prices the API does not
 * serve, so this is the tax-free part of it only). */
function SellCards({ data, accounts, link }: { data: CryptoHoldings; accounts: CryptoAccount[]; link: LinkProps }) {
  const t = useT(assets);
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const next = data.next_tranche;
  const nextParts = (next?.parts ?? [])
    .map((part) => {
      const account = accounts.find((a) => a.account_id === part.account_id);
      return `${f.decimal(part.units)} ${part.symbol ?? ""} · ${account?.label ?? ""}`;
    })
    .join("; ");
  return (
    <>
      <Card variant="top" tone="kc" link={{ ...link, "aria-label": t.taxFreeToday }}>
        <CardHead icon="V" more>
          {t.taxFreeToday}
        </CardHead>
        <span className="k-big">{kf.euro(data.tax_free_today_eur)}</span>
        <OneLine>
          {c.taxFreeCardLine}
          {data.tax_free_today_excluded ? ` · ${c.taxFreeCardExcluded(data.tax_free_today_excluded)}` : ""}
        </OneLine>
      </Card>
      <Card variant="top" tone="kc" link={{ ...link, "aria-label": t.nextTranche }}>
        <CardHead icon="N" more>
          {t.nextTranche}
        </CardHead>
        <span className="k-big">{next ? f.date(next.on) : "–"}</span>
        <OneLine>
          {next ? `${nextParts}${next.value_eur != null ? ` · ${kf.euro(next.value_eur)}` : ""}` : c.nextCardNone}
        </OneLine>
      </Card>
      <Card variant="top" tone={isNegative(data.unrealized_eur) ? "down" : "up"} label={t.unrealisedGain}>
        <CardHead icon="G">{t.unrealisedGain}</CardHead>
        <span className="k-big">{kf.signedEuro(data.unrealized_eur)}</span>
        <OneLine>{data.unrealized_excluded ? t.unrealisedExcluded(data.unrealized_excluded) : c.unrealisedLine}</OneLine>
      </Card>
    </>
  );
}

// --- the panels -------------------------------------------------------------------------------

/** The main card's panel: the accounts add up to the main number; the prices and where they
 * come from. */
function TotalPanel({ data, accounts }: { data: CryptoHoldings; accounts: CryptoAccount[] }) {
  const t = useT(assets);
  const c = useT(cryptoText);
  const kf = useKitFormat();
  const lines: CalcLine[] = accounts.map((account, index) => ({
    key: account.account_id,
    op: index === 0 ? "" : "+",
    label: account.label,
    value: kf.euro(account.value_eur),
  }));
  if (sumsTo(accounts.map((account) => account.value_eur), data.total_eur)) {
    lines.push({ key: "sum", op: "=", label: c.title, value: kf.euro(data.total_eur) });
  }
  return (
    <>
      <PanelHead eyebrow={c.eyebrow} number={kf.euro(data.total_eur)} tone="kf" />
      <PanelBody>
        <PanelStep title={`1 · ${c.mainStep1}`}>
          <Calc lines={lines} label={c.mainStep1} />
        </PanelStep>
        <PanelStep title={`2 · ${c.mainStep2}`}>
          <RowList>
            <FigureRow label={c.priceMorning} sub={c.priceMorningLine} />
            <FigureRow label={c.priceNow} sub={c.priceNowLine} />
          </RowList>
          <Footnotes notes={[{ text: c.mainNote }, { text: t.cryptoAttribution }]} />
        </PanelStep>
      </PanelBody>
    </>
  );
}

/** One coin as a row that opens its panel: its amount and price moment, its value, its tax-free
 * state; a coin without a price says so with „Kurs fehlt“. */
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
      sub={[`${f.decimal(coin.units)} ${coin.symbol ?? ""}`.trim(), where, moment, holdingText(t, f, coin)].filter(Boolean).join(" · ")}
      figure={coin.value_eur != null ? kf.euro(coin.value_eur) : "–"}
    />
  );
}

/** An exchange's or wallet's panel: what waits for a person first, then its coins adding up to its
 * value, its gain and payments, and the check against the blockchain. */
function AccountPanel({
  account,
  owner,
  coins,
  portfolio,
  data,
  linkProps,
}: {
  account: CryptoAccount;
  owner: string | null;
  coins: CryptoCoin[];
  portfolio: PortfolioPerformance | null;
  data: CryptoHoldings;
  linkProps: (coin: CryptoCoin) => LinkProps;
}) {
  const t = useT(assets);
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const waiting = (data.waiting ?? []).find((line) => line.account_id === account.account_id) ?? null;
  // The steps are numbered as they are drawn.
  const figures = portfolio?.figures;
  const perfSteps = figures ? (figures.gain_eur != null ? 2 : figures.paid_in_eur != null ? 1 : 0) : 0;
  const order = [waiting ? "waiting" : null, "coins", ...Array<string>(perfSteps).fill("perf"), portfolio ? "pay" : null, "check"].filter(
    (key): key is string => key != null,
  );
  const num = (key: string) => order.indexOf(key) + 1;
  const adds = sumsTo(coins.map((coin) => coin.value_eur), account.value_eur);
  const lines: CalcLine[] = [{ key: "sum", op: "=", label: account.label, value: kf.euro(account.value_eur) }];
  return (
    <>
      <PanelHead
        eyebrow={c.eyebrow}
        number={kf.euro(account.value_eur)}
        tone="kf"
        chips={<Chip nb>{[account.provider ?? accountKindLabel(t, account.kind), owner].filter(Boolean).join(" · ")}</Chip>}
      />
      <PanelBody>
        {!owner ? (
          <PanelNote>
            <Link href={`/accounts/${account.account_id}`}>{t.setOwners}</Link>
          </PanelNote>
        ) : null}
        {waiting ? (
          <PanelStep title={`${num("waiting")} · ${c.waitingStep}`}>
            <RowList>
              <LinkRow link={{ href: waiting.href }} label={waiting.action} sub={waiting.text} figure={<Chip tone="warn">{t.waitingTx(waiting.groups)}</Chip>} />
            </RowList>
          </PanelStep>
        ) : null}
        <PanelStep title={`${num("coins")} · ${c.accountStep1(accountKindLabel(t, account.kind))}`}>
          {coins.length === 0 ? (
            <PanelNote>{t.noCoins(f.date(data.on))}</PanelNote>
          ) : (
            <FoldedRows
              rows={coins}
              flagged={(coin) => coin.value_eur == null || !coin.reconciled}
              render={(coin) => <CoinRow key={coinKey(coin)} coin={coin} data={data} link={linkProps(coin)} />}
              openLabel={c.allCoinsMore(coins.length)}
              closeLabel={c.less}
              label={t.coinsOfAccount}
            />
          )}
          {adds ? <Calc lines={lines} /> : null}
        </PanelStep>
        {portfolio ? (
          <>
            <PerformanceSteps figures={portfolio.figures} portfolios={[portfolio]} first={num("coins") + 1} note={c.perfNote} />
            <PanelStep title={`${num("pay")} · ${t.paymentsTitle}`}>
              <PaymentRows portfolio={portfolio} label={t.paymentsTitle} />
            </PanelStep>
          </>
        ) : null}
        <PanelStep title={`${num("check")} · ${c.checkStep}`}>
          {coins.length === 0 ? (
            <PanelNote>{t.noCoins(f.date(data.on))}</PanelNote>
          ) : (
            <RowList>
              {coins.map((coin) => (
                <FigureRow
                  key={coinKey(coin)}
                  label={coinLabel(coin)}
                  figure={<Chip tone={coin.reconciled ? "up" : "warn"}>{coin.reconciled ? c.checkAgrees : c.checkDiffers}</Chip>}
                />
              ))}
            </RowList>
          )}
          {coins.some((coin) => !coin.reconciled) ? (
            <PanelNote>
              {t.notReconciled} <Link href={`/accounts/${account.account_id}`}>{t.openWallet}</Link>
            </PanelNote>
          ) : null}
          <Footnotes notes={[{ text: c.checkNote }]} />
        </PanelStep>
        <LinkCard
          link={{ href: `/accounts/${account.account_id}` }}
          label={t.openAccount(account.label)}
          sub={c.allMovementsWhere(account.label)}
        />
      </PanelBody>
    </>
  );
}

/** „Alle Coins“: every coin across the accounts, largest first, each opening its own panel. */
function AllCoinsPanel({
  data,
  coins,
  accounts,
  linkProps,
}: {
  data: CryptoHoldings;
  coins: CryptoCoin[];
  accounts: CryptoAccount[];
  linkProps: (coin: CryptoCoin) => LinkProps;
}) {
  const c = useT(cryptoText);
  const kf = useKitFormat();
  const ordered = [...coins].sort(
    (a, b) => (a.value_eur == null ? 0 : 1) - (b.value_eur == null ? 0 : 1) || Number(b.value_eur ?? 0) - Number(a.value_eur ?? 0),
  );
  return (
    <>
      <PanelHead eyebrow={c.eyebrow} number={kf.euro(data.total_eur)} tone="kf" />
      <PanelBody>
        <PanelStep title={`1 · ${c.allCoinsStep}`}>
          <FoldedRows
            rows={ordered}
            flagged={(coin) => coin.value_eur == null}
            render={(coin) => (
              <CoinRow
                key={coinKey(coin)}
                coin={coin}
                data={data}
                where={accounts.find((a) => a.account_id === coin.account_id)?.label}
                link={linkProps(coin)}
              />
            )}
            openLabel={c.allCoinsMore(ordered.length)}
            closeLabel={c.less}
            label={c.allCoinsTitle}
          />
          <Footnotes notes={[{ text: c.allCoinsNote }]} />
        </PanelStep>
      </PanelBody>
    </>
  );
}

/** „Heute steuerfrei verkaufbar“ and „Nächste steuerfrei“ open this: the lots tax-free today
 * (units, value, purchase day, the account), then the next lots by the day they turn tax-free.
 * Every figure is a lot's own (GET /holdings/crypto); nothing is summed here. */
function TaxFreePanel({ data, coins, accounts }: { data: CryptoHoldings; coins: CryptoCoin[]; accounts: CryptoAccount[] }) {
  const t = useT(assets);
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const lots = coins.flatMap((coin) => (coin.lots ?? []).map((lot) => ({ coin, lot })));
  const free = lots.filter(({ lot }) => lot.tax_free && lot.source !== "unknown");
  const coming = lots
    .filter(({ lot }) => !lot.tax_free && lot.source !== "unknown")
    .sort((a, b) => a.lot.tax_free_from.localeCompare(b.lot.tax_free_from));
  const accountName = (id: string) => accounts.find((a) => a.account_id === id)?.label ?? "";
  const line = ({ coin, lot }: { coin: CryptoCoin; lot: CryptoLot }) => (
    <FigureRow
      key={lot.id}
      label={t.lotSince(`${f.decimal(lot.units_open)} ${coin.symbol ?? ""}`.trim(), f.date(lot.acquired_on))}
      sub={
        lot.tax_free ? (
          accountName(lot.account_id)
        ) : (
          <>
            {accountName(lot.account_id)} <Chip tone="muted">{t.taxFreeFromLong(f.date(lot.tax_free_from))}</Chip>
          </>
        )
      }
      figure={lot.value_eur != null ? kf.euro(lot.value_eur) : "–"}
    />
  );
  return (
    <>
      <PanelHead eyebrow={c.eyebrow} number={kf.euro(data.tax_free_today_eur)} tone="kc" />
      <PanelBody>
        <PanelStep title={`1 · ${t.taxFreeNowTitle}`}>
          {free.length === 0 ? (
            <PanelNote>{t.noneTaxFreeToday}</PanelNote>
          ) : (
            <FoldedRows rows={free} render={line} openLabel={c.allLots(free.length)} closeLabel={c.less} label={t.taxFreeNowTitle} />
          )}
        </PanelStep>
        <PanelStep title={`2 · ${t.nextTaxFreeTitle}`}>
          {coming.length === 0 ? (
            <PanelNote>{t.noNextTaxFree}</PanelNote>
          ) : (
            <FoldedRows rows={coming} render={line} openLabel={c.allLots(coming.length)} closeLabel={c.less} label={t.nextTaxFreeTitle} />
          )}
          <Footnotes notes={[{ text: t.holdingYear }, { text: t.fifoHint }]} />
        </PanelStep>
      </PanelBody>
    </>
  );
}

/** A coin's panel: its value as amount × price, its gain since the purchases, then its open lots
 * with the day each turns tax-free; a coin with no price says why and how to fix it. */
function LotsPanel({
  coin,
  account,
  owner,
  data,
}: {
  coin: CryptoCoin;
  account: CryptoAccount | undefined;
  owner: string | null;
  data: CryptoHoldings;
}) {
  const t = useT(assets);
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const lots = coin.lots ?? [];
  const valued = coin.value_eur != null;
  const gain = coin.unrealized_eur;
  const moment = priceMoment(t, f, coin, data) ?? (coin.price_on ? f.date(coin.price_on) : "");
  const valueLines: CalcLine[] = [
    { key: "units", op: "", label: c.coinAmount, value: `${f.decimal(coin.units)} ${coin.symbol ?? ""}`.trim() },
  ];
  if (coin.price_eur != null) {
    valueLines.push({ key: "price", op: "×", label: c.coinPriceAt(moment), value: f.money(coin.price_eur) });
    if (valued && productHolds(coin.units, coin.price_eur, coin.value_eur ?? "")) {
      valueLines.push({ key: "value", op: "=", label: coinLabel(coin), value: kf.euro(coin.value_eur) });
    }
  }
  const costLines: CalcLine[] =
    valued && coin.cost_eur != null
      ? [
          { key: "value", op: "", label: c.coinValueToday, value: kf.euro(coin.value_eur) },
          { key: "cost", op: "−", label: c.coinBoughtFor, value: kf.euro(coin.cost_eur) },
        ]
      : [];
  if (costLines.length > 0 && gain != null && sumsTo([coin.value_eur, negate(coin.cost_eur ?? "0")], gain)) {
    costLines.push({ key: "gain", op: "=", label: c.coinGain, value: kf.signedEuro(gain) });
  }
  const flaggedLot = (lot: CryptoLot) => lot.source === "unknown" || (lot.cost_eur == null && (lot.price_needs ?? []).length > 0);
  const steps = [valued ? "value" : "why", "gain", "lots"];
  const num = (key: string) => steps.indexOf(key) + 1;
  return (
    <>
      <PanelHead
        eyebrow={`${c.eyebrow.split(" · ")[0]} · ${account?.label ?? ""}`}
        number={valued ? kf.euro(coin.value_eur) : t.noValue}
        tone={valued ? "kf" : "warn"}
        chips={
          <>
            {gain != null ? <Chip tone={isNegative(gain) ? "down" : "up"}>{kf.signedEuro(gain)}</Chip> : null}
            <Chip nb>{holdingText(t, f, coin)}</Chip>
            {owner ? <Chip nb>{owner}</Chip> : null}
          </>
        }
      />
      <PanelBody>
        {valued ? (
          <PanelStep title={`${num("value")} · ${c.coinStep1}`}>
            <Calc lines={valueLines} label={c.coinStep1} />
          </PanelStep>
        ) : (
          <PanelStep title={`${num("why")} · ${c.coinWhyNoPrice}`}>
            <PanelNote>{c.coinNoSource}</PanelNote>
            <RowList>
              <LinkRow
                link={{ href: `/assets?kurs=${encodeURIComponent(coin.asset_id)}` }}
                label={c.coinTypePrice}
                sub={c.coinTypePriceWhere}
              />
            </RowList>
            <Footnotes notes={[{ text: c.coinWarning }]} />
          </PanelStep>
        )}
        <PanelStep title={`${num("gain")} · ${c.coinStep2}`}>
          {costLines.length > 0 ? (
            <Calc lines={costLines} label={c.coinStep2} />
          ) : (
            <RowList>
              <FigureRow label={c.coinBoughtFor} figure="–" />
              <FigureRow label={c.coinGain} figure={gain != null ? kf.signedEuro(gain) : "–"} />
            </RowList>
          )}
          {!coin.reconciled ? (
            <PanelNote>
              {t.notReconciled} <Link href={`/accounts/${coin.account_id}`}>{t.openWallet}</Link>
            </PanelNote>
          ) : null}
        </PanelStep>
        <PanelStep title={`${num("lots")} · ${c.coinStep3}`}>
          <FoldedRows
            rows={lots}
            flagged={flaggedLot}
            render={(lot) => <LotRow key={lot.id} lot={lot} coin={coin} />}
            openLabel={c.allLots(lots.length)}
            closeLabel={c.less}
            label={t.openLots}
          />
          <PanelNote>
            {t.taxFreeSellable(
              `${f.decimal(coin.tax_free_units)} ${coin.symbol ?? ""}`.trim(),
              coin.tax_free_value_eur != null ? f.money(coin.tax_free_value_eur) : null,
            )}
          </PanelNote>
          <Footnotes notes={[{ text: c.taxFreeNote }, { text: t.fifoHint }]} />
        </PanelStep>
        <LinkCard
          link={{ href: `/accounts/${coin.account_id}` }}
          label={t.openAccount(account?.label ?? c.back)}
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

/** One open lot: its day and amount, its origin and cost, the day it turns tax-free; what a lot
 * with no known price or origin needs is a to-do with its button (principle 7). */
function LotRow({ lot, coin }: { lot: CryptoLot; coin: CryptoCoin }) {
  const t = useT(assets);
  const f = useFormat();
  const kf = useKitFormat();
  const moved = (lot.moved_through ?? []).length > 0;
  const origin = `${lotSource(t, lot.source)}${moved ? ` · ${t.lotMoved}` : ""}`;
  const needs = lot.cost_eur == null && lot.source !== "unknown" ? (lot.price_needs ?? []) : [];
  return (
    <div className="etf-lot">
      <FigureRow
        label={`${f.date(lot.acquired_on)} · ${f.decimal(lot.units_open)} ${coin.symbol ?? ""}`.trim()}
        sub={
          <>
            {origin} · {t.cost(lot.cost_eur != null ? f.money(lot.cost_eur) : costMissing(t, lot))}{" "}
            {/* A lot of open origin is dated the day it arrived, not a known purchase day: no
                „steuerfrei ab“ until a person assigns where it came from. */}
            {lot.source === "unknown" ? (
              <Chip tone="warn">{t.lotUnknown}</Chip>
            ) : (
              <Chip tone={lot.tax_free ? "up" : "muted"}>
                {lot.tax_free ? t.taxFree : t.taxFreeFromLong(f.date(lot.tax_free_from))}
              </Chip>
            )}
          </>
        }
        figure={lot.value_eur != null ? kf.euro(lot.value_eur) : "–"}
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
              link={{ href: `/assets?kurs=${encodeURIComponent(need.asset_id)}&tag=${encodeURIComponent(need.on)}` }}
            >
              {t.typePriceFor(need.asset_id !== coin.asset_id && need.symbol ? need.symbol : "", f.date(need.on))}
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

// --- „Bestandsnachweis 31.12.<Jahr> erstellen“ (D190) ---------------------------------------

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
      <div className="row" style={{ gap: 8, flexWrap: "wrap", alignItems: "end" }}>
        <div className="field">
          <label htmlFor="statement-year">{t.year}</label>
          <select id="statement-year" value={year} onChange={(e) => setYear(Number(e.target.value))}>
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
      <Loading state={exports}>{(rows) => <ExportList rows={rows} onRefresh={exports.reload} />}</Loading>
    </section>
  );
}

function ExportList({ rows, onRefresh }: { rows: HoldingsExport[]; onRefresh: () => void }) {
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
