"use client";

// Anlagen › Übersicht (phase 6 step 5b, §13; phase 10 §7.14, mockup 33f version 15): what the
// household holds in investments, as the main card „Eure Anlagen“ and one card per kind; no fund
// and no coin is listed here (Luis, 23 Nov 2026): they open on the ETF and Krypto tabs and in
// their portfolio's panel. Built from the card kit (components/kit); every euro is the server's.
// - The main card: GET /assets/performance's `total_eur` (the depots, exchanges and wallets at
//   today's price plus the property's equity, its estimate less its loans), the gain since the
//   start of the ETF and Krypto (`invested`) as its chip, „N Kurse fehlen“ (GET /assets/overview's
//   `unvalued_positions` and `stale_positions`) and the split bar of ETF, Krypto and Immobilie.
//   It opens a panel: what the household has and how the gain comes about (./OverviewPanel.tsx).
// - A card per kind (ETF, Krypto, Immobilie), each opening its tab; ETF says „3 Fonds in 2
//   Depots“ (the funds held in the depots on GET /assets/overview, each once). ETF and Krypto end
//   on the Plan row (33f frames 1, 6): GET /assets/performance's `etf_plan` / `crypto_plan`
//   (rules/kind_plan.py), „auf Kurs 8,1 % statt 7 % im Jahr ›“, opening the tab at its
//   performance card (PerformanceParts.tsx PlanLinkRow).
// - `?kurs=<asset id>` (`&tag=<day>`, from a lot's „Kurs fehlt“, a portfolio's missing price and
//   the price cards on Zu prüfen) opens „Kursquelle wählen“ (a coin's CoinGecko id and Kraken
//   pair, PATCH /assets/{id}) and „Kurs eintragen“ (POST /assets/{id}/prices) in the panel.
// - „Für euer Ziel“ (./GoalTracking.tsx, §7.9 (e) 3) after the cards, once the household follows
//   a return on Haushalt › Ziel; GET /household-goal/tracking, its panel in the hash.
// - „Noch nicht angelegt“ (./NotInvested.tsx, §7.11 (a) 6) after it, once a split is saved and
//   the purchases fall short of it; GET /household-plan's `not_invested`, its own read. Mockup
//   33f frame 7 moves it to Haushalt › Monat, whose „Frei zum Anlegen“ now lists a closed
//   month's shortfall per kind; the window's total has no place there yet, so the card stays
//   here until Luis says otherwise (e2e/household-play.spec.ts holds it).
//
// A wallet whose read movements wait for a person (a first sync proposes the whole history) is
// counted nowhere yet: its line names the coins not yet counted and links „Transaktionen prüfen“.
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useState, type FormEvent } from "react";

import { api, ok } from "@/api/client";
import type { AssetRow, AssetsOverview, WalletWaiting } from "@/api/schemas";
import type { components } from "@/api/types";
import { todayIso } from "@/components/format";
import { decimalInput, toDecimalString } from "@/components/input";
import { DetailLayout, DetailPanel, useDetail } from "@/components/DetailPanel";
import { Button, Card, CardHead, CardStack, Chip, LinkRow, OneLine, RowList, type Tone, useKitFormat } from "@/components/kit";
import { Loading, Notice } from "@/components/ui";
import { useLoad, type Loaded } from "@/components/useLoad";
import { useFormat, useT, type Formatter, type Translation } from "@/i18n";
import { assets } from "@/i18n/assets";
import { assetsOverview } from "@/i18n/assetsOverview";
import { kindPlanText } from "@/i18n/kindPlan";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { type GoalTracking, GoalTrackingCard, GoalTrackingFailedCard, GoalTrackingPanel, loadTracking, TRACKING_DETAIL, TRACKING_ID } from "./GoalTracking";
import { NOT_INVESTED_ID, NotInvestedCard, NotInvestedPanel, useNotInvested } from "./NotInvested";
import { MISSING_ID, missingPrices, MissingPricesPanel, OVERVIEW_DETAIL, OVERVIEW_ID, OverviewPanel, priceHref } from "./OverviewPanel";
import { type AssetsPerformance, loadPerformance } from "./Performance";
import { type KindPlan, PERFORMANCE_ANCHOR, PlanLinkRow, WeightedChip } from "./PerformanceParts";
import { sourceLabel } from "./words";

import "./assetsParts.css";

type T = Translation<(typeof assets)["de"]>;
type PropertiesPayback = components["schemas"]["PropertiesPayback"];

export function OverviewTab({ priceFor, priceDay = null }: { priceFor: string | null; priceDay?: string | null }) {
  const load = useCallback(async () => {
    const [overview, performance, payback, read] = await Promise.all([
      ok(api.GET("/api/assets/overview")),
      loadPerformance(),
      // The Immobilie card's name and the panel's „Geld zurück“ line only; Anlagen shows without it.
      ok(api.GET("/api/properties/payback")).catch(() => null),
      loadTracking(),
    ]);
    const trackingFailed = read === "failed";
    return { overview, performance, payback, tracking: trackingFailed ? null : read, trackingFailed };
  }, []);
  const state = useLoad(load);
  return (
    <Loading state={state}>
      {(data) => <Overview {...data} priceFor={priceFor} priceDay={priceDay} onSaved={state.reload} />}
    </Loading>
  );
}

function Overview({
  overview,
  performance,
  payback,
  tracking,
  trackingFailed,
  priceFor,
  priceDay,
  onSaved,
}: {
  overview: AssetsOverview;
  performance: AssetsPerformance;
  payback: PropertiesPayback | null;
  tracking: GoalTracking | null;
  trackingFailed: boolean;
  priceFor: string | null;
  priceDay: string | null;
  onSaved: () => void;
}) {
  const t = useT(assets);
  const router = useRouter();
  const goalDetail = useDetail(TRACKING_DETAIL);
  const overviewDetail = useDetail(OVERVIEW_DETAIL);
  const notInvested = useNotInvested();
  const hasProperty = (payback?.properties ?? []).length > 0 || Number(performance.property_estimate_eur) !== 0;
  const panel = priceFor ? (
    <DetailPanel title={t.typePrice} backLabel={t.tabOverview} onClose={() => router.replace("/assets", { scroll: false })}>
      <PriceForms assetId={priceFor} day={priceDay} onSaved={onSaved} titled />
    </DetailPanel>
  ) : overviewDetail.id === MISSING_ID && missingPrices(overview).length > 0 ? (
    <MissingPricesPanel overview={overview} backLabel={t.tabOverview} />
  ) : overviewDetail.id === OVERVIEW_ID ? (
    <OverviewPanel overview={overview} performance={performance} payback={payback} hasProperty={hasProperty} backLabel={t.tabOverview} />
  ) : tracking?.shown && goalDetail.id === TRACKING_ID ? (
    <GoalTrackingPanel tracking={tracking} backLabel={t.tabOverview} />
  ) : notInvested && goalDetail.id === NOT_INVESTED_ID ? (
    <NotInvestedPanel value={notInvested} backLabel={t.tabOverview} />
  ) : null;
  if ((overview.accounts ?? []).length === 0 && !hasProperty) {
    return (
      <DetailLayout panel={panel}>
        <CardStack>
          <WaitingNotices lines={overview.waiting ?? []} />
          <EmptyCards />
          {/* A followed route with nothing invested yet still says how far it is (§7.9 (e) 3). */}
          {tracking?.shown ? <GoalTrackingCard tracking={tracking} /> : null}
          {trackingFailed ? <GoalTrackingFailedCard onRetry={onSaved} /> : null}
          {notInvested ? <NotInvestedCard value={notInvested} /> : null}
        </CardStack>
      </DetailLayout>
    );
  }
  return (
    <DetailLayout panel={panel}>
      <CardStack>
        <WaitingNotices lines={overview.waiting ?? []} />
        <div className="asset-cards asset-over">
          <TotalCard overview={overview} performance={performance} hasProperty={hasProperty} />
          <KindCards overview={overview} performance={performance} payback={payback} hasProperty={hasProperty} />
          {tracking?.shown ? <GoalTrackingCard tracking={tracking} /> : null}
          {trackingFailed ? <GoalTrackingFailedCard onRetry={onSaved} /> : null}
          {notInvested ? <NotInvestedCard value={notInvested} /> : null}
        </div>
      </CardStack>
    </DetailLayout>
  );
}

/** Mockup 33f frame 5: no account and no property yet, one card with one button, and the upload
 * that creates the account from its statement (every upload box takes any document). */
function EmptyCards() {
  const o = useT(assetsOverview);
  return (
    <>
      <Card variant="top" tone="accent" label={o.mainTitle} className="k-maincard">
        <CardHead icon="A">{o.mainTitle}</CardHead>
        <span className="k-big2">{o.emptyTitle}</span>
        <OneLine>{o.emptyLine}</OneLine>
        <div className="asset-empty-action">
          <Button link={{ href: "/accounts", "data-back": "none" }}>{o.createAccount}</Button>
        </div>
      </Card>
      <Card variant="top" tone="accent" label={o.uploadTitle}>
        <CardHead icon="D">{o.uploadTitle}</CardHead>
        <OneLine>{o.uploadLine}</OneLine>
        <RowList>
          <LinkRow link={{ href: "/documents", "data-back": "none" }} label={o.documents} />
        </RowList>
      </Card>
    </>
  );
}

/** One share of the split bar. The widths are the returned amounts relative to their sum, for
 * display only; a negative equity (a loan above the estimate) has no width and no share. */
interface Share {
  key: "etf" | "crypto" | "property";
  colour: string;
  label: string;
  value: number;
}

/** The main card „Eure Anlagen“ (33f frames 1–4): the total, the gain since the start of the ETF
 * and Krypto as its chip (or „Gewinn offen“), „N Kurse fehlen ›“ when positions have no current
 * price, the split bar with each kind's share, and the stand date. It opens its panel. */
function TotalCard({ overview, performance, hasProperty }: { overview: AssetsOverview; performance: AssetsPerformance; hasProperty: boolean }) {
  const t = useT(assets);
  const o = useT(assetsOverview);
  const kf = useKitFormat();
  const detail = useDetail(OVERVIEW_DETAIL);
  const gain = performance.invested.gain_eur;
  const missing = (overview.unvalued_positions ?? 0) + (overview.stale_positions ?? 0);
  const shares: Share[] = [
    { key: "etf", colour: "var(--kit-kf)", label: o.kindEtf, value: Number(performance.etf.value_eur) },
    { key: "crypto", colour: "var(--kit-kc)", label: o.kindCrypto, value: Number(performance.crypto.value_eur) },
  ];
  if (hasProperty) shares.push({ key: "property", colour: "var(--kit-kp)", label: o.kindProperty, value: Number(performance.property_equity_eur) });
  const sum = shares.reduce((total, share) => total + Math.max(0, share.value), 0);
  // The legend's percents are the server's, adding up to 100 (rules/kind_shares.py); the bar's
  // widths divide the figures for the drawing only.
  const percents = performance.kind_percents ?? null;
  const edge: Tone = gain == null || missing > 0 ? "warn" : gain.startsWith("-") ? "down" : "up";
  // „N Kurse fehlen ›“ is its own link (33f frames 2, 2b): one position straight to its fund's or
  // coin's panel on its tab (frame 10), two or more to the list „Kurse fehlen“ (frame 10b). The
  // card is then a region whose head's link covers it, the chip's link above it.
  const unpriced = missingPrices(overview);
  const [onlyOne] = unpriced;
  const chipLink = unpriced.length === 1 && onlyOne ? { href: priceHref(onlyOne) } : unpriced.length > 1 ? detail.linkProps(MISSING_ID) : null;
  const cardLink = { ...detail.linkProps(OVERVIEW_ID), "aria-label": t.openTab(o.mainTitle) };
  return (
    <Card variant="top" tone={edge} link={chipLink ? undefined : cardLink} label={chipLink ? o.mainTitle : undefined} className="k-maincard asset-total">
      <CardHead icon="A" more={!chipLink} link={chipLink ? cardLink : undefined}>
        {o.mainTitle}
      </CardHead>
      <span className="k-xl" data-testid="assets-total">
        {kf.euro(performance.total_eur)}
      </span>
      <span className="k-chips k-main-chips">
        {gain != null ? (
          <>
            <Chip tone={gain.startsWith("-") ? "down" : "up"}>
              {kf.signedEuro(gain)} {o.sinceStart}
            </Chip>
            <WeightedChip percent={performance.invested.money_weighted_percent} noPercent={performance.invested.no_percent} />
          </>
        ) : (
          <Chip tone="warn">{o.gainOpen}</Chip>
        )}
        {missing > 0 && chipLink ? (
          <Link {...chipLink} className="asset-chip-link">
            <Chip tone="warn">{o.priceMissing(missing)} ›</Chip>
          </Link>
        ) : missing > 0 ? (
          <Chip tone="warn">{o.priceMissing(missing)} ›</Chip>
        ) : null}
      </span>
      {sum > 0 ? (
        <>
          <span className="asset-split" role="img" aria-label={o.splitLabel}>
            {shares.map((share) => (
              <i key={share.key} style={{ width: `${(Math.max(0, share.value) / sum) * 100}%`, background: share.colour }} />
            ))}
          </span>
          <span className="asset-split-legend">
            {shares
              .filter((share) => share.value > 0)
              .map((share) => (
                <span key={share.key}>
                  <i style={{ background: share.colour }} />
                  {percents?.[share.key] != null ? o.share(share.label, percents[share.key] ?? 0) : share.label}
                </span>
              ))}
          </span>
        </>
      ) : null}
      <span className="k-foot">
        <span />
        <span>{kf.asOf(kf.shortDay(performance.as_of))}</span>
      </span>
    </Card>
  );
}

/** ETF, Krypto and Immobilie, one card each (33f frame 1): the value, the gain since the start as
 * a chip („Gewinn offen“ while it is unknown) and one line; each card opens its tab. */
function KindCards({
  overview,
  performance,
  payback,
  hasProperty,
}: {
  overview: AssetsOverview;
  performance: AssetsPerformance;
  payback: PropertiesPayback | null;
  hasProperty: boolean;
}) {
  const o = useT(assetsOverview);
  const portfolios = performance.portfolios ?? [];
  const count = (kind: string) => portfolios.filter((p) => p.kind === kind).length;
  const join = (...parts: (string | null)[]) => parts.filter(Boolean).join(", ");
  const depots = count("depot");
  const exchanges = count("exchange");
  const wallets = count("wallet");
  // „3 Fonds in 2 Depots“ (33f frame 1): the funds and shares held in the depots today, each once.
  const funds = new Set(
    (overview.accounts ?? [])
      .filter((a) => a.kind === "depot")
      .flatMap((a) => a.positions ?? [])
      .filter((p) => (p.kind === "etf" || p.kind === "stock") && !/^-?0*(\.0*)?$/.test(p.units))
      .map((p) => p.asset_id),
  ).size;
  const labels = (payback?.properties ?? []).map((p) => p.label);
  // §7.16 (c): the property's gain today („Gewinn bei Verkauf heute“) over the counted properties.
  const counted = (payback?.properties ?? []).some((p) => p.reason == null && p.sale_today != null);
  return (
    <>
      <KindCard
        title={o.kindEtf}
        icon="E"
        tone="kf"
        href="/assets?tab=etf"
        figures={performance.etf}
        plan={performance.etf_plan}
        line={depots > 0 ? (funds > 0 ? o.fundsIn(funds, depots) : o.depots(depots)) : null}
      />
      <KindCard
        title={o.kindCrypto}
        icon="K"
        tone="kc"
        href="/assets?tab=krypto"
        figures={performance.crypto}
        plan={performance.crypto_plan}
        line={join(exchanges > 0 ? o.exchanges(exchanges) : null, wallets > 0 ? o.wallets(wallets) : null) || null}
      />
      {hasProperty ? (
        <KindCard
          title={o.kindProperty}
          icon="I"
          tone="kp"
          href="/assets?tab=immobilie"
          value={performance.property_equity_eur}
          line={o.equityLine(labels.length === 1 ? (labels[0] ?? null) : null)}
          saleToday={payback && counted ? payback : null}
        />
      ) : null}
    </>
  );
}

function KindCard({
  title,
  icon,
  tone,
  href,
  figures,
  value,
  line,
  plan,
  saleToday,
}: {
  title: string;
  icon: string;
  tone: Tone;
  href: string;
  figures?: AssetsPerformance["etf"];
  value?: string;
  line: string | null;
  /** The kind's Plan row (33f frame 1); none: the card has no row. */
  plan?: KindPlan | null;
  /** Immobilie: the gain if sold today and its money-weighted percent (§7.16 (c)). */
  saleToday?: PropertiesPayback | null;
}) {
  const t = useT(assets);
  const o = useT(assetsOverview);
  const p = useT(kindPlanText);
  const kf = useKitFormat();
  const gain = figures?.gain_eur;
  // A tab of this page (phase 10 §7.58 keeps it without the back bar).
  const tabLink = { href, "aria-label": t.openTab(title), "data-back": "none" as const };
  // With a Plan row the card holds two links (the tab, and the tab at its performance card), so
  // the head is the tab's link stretched over the card and the Plan row sits above it.
  return (
    <Card variant="top" tone={tone} link={plan ? undefined : tabLink} label={plan ? title : undefined} className={`asset-kind-card asset-kind-${icon}`}>
      <CardHead icon={icon} more={!plan} link={plan ? tabLink : undefined}>
        {title}
      </CardHead>
      <span className="k-big2">{kf.euro(figures?.value_eur ?? value)}</span>
      {figures ? (
        <span className="k-chips">
          {gain != null ? (
            <Chip tone={gain.startsWith("-") ? "down" : "up"}>
              {kf.signedEuro(gain)} {o.sinceStart}
            </Chip>
          ) : (
            <Chip tone="warn">{o.gainOpen}</Chip>
          )}
          {gain != null ? <WeightedChip percent={figures.money_weighted_percent} noPercent={figures.no_percent} /> : null}
        </span>
      ) : null}
      {saleToday ? (
        <span className="k-chips">
          <Chip tone={saleToday.no_percent === "tax_open" ? "warn" : saleToday.profit_today.startsWith("-") ? "down" : "up"}>
            {o.atSaleToday(kf.signedEuro(saleToday.profit_today))}
            {saleToday.no_percent === "tax_open" ? ` (${o.beforeTax})` : null}
          </Chip>
          <WeightedChip percent={saleToday.money_weighted_percent} />
        </span>
      ) : null}
      {line ? <OneLine>{line}</OneLine> : null}
      {plan ? <PlanLinkRow plan={plan} href={`${href}#${PERFORMANCE_ANCHOR}`} label={p.toPerformance(title)} figures={figures} /> : null}
    </Card>
  );
}

/** A wallet's coins read but not yet confirmed, with the link that confirms them (principle 7).
 * The text and the link's label come from the server. */
export function WaitingNotices({ lines }: { lines: WalletWaiting[] }) {
  return (
    <>
      {lines.map((line) => (
        <Notice key={line.account_id}>
          {line.text} <Link href={line.href}>{line.action}</Link>
        </Notice>
      ))}
    </>
  );
}

// --- „Kursquelle wählen“ and „Kurs eintragen“ ------------------------------------------------

export function PriceForms({ assetId, day, onSaved, titled = false }: { assetId: string; day: string | null; onSaved: () => void; titled?: boolean }) {
  const t = useT(assets);
  const f = useFormat();
  const load = useCallback(() => ok(api.GET("/api/assets")), []);
  const rows: Loaded<AssetRow[]> = useLoad(load);
  return (
    <Loading state={rows}>
      {(list) => {
        const asset = list.find((row) => row.id === assetId);
        if (!asset) {
          return (
            <p className="muted">
              {t.assetGone} <Link href="/assets">{t.backToOverview}</Link>
            </p>
          );
        }
        const saved = () => {
          rows.reload();
          onSaved();
        };
        return (
          <div className="stack">
            {titled ? <h3>{t.priceFor(asset.name)}</h3> : null}
            <p className="muted">{howPriced(t, f, asset)}</p>
            {asset.kind === "crypto" ? <SourceForm asset={asset} onSaved={saved} /> : null}
            {asset.kind === "cash" && asset.currency === "EUR" ? null : <TypedPriceForm asset={asset} day={day} onSaved={saved} />}
          </div>
        );
      }}
    </Loading>
  );
}

/** How this asset is priced now, in plain words (D167, D174). */
function howPriced(t: T, f: Formatter, asset: AssetRow): string {
  const latest = asset.latest_price
    ? t.latestPrice(f.money(asset.latest_price.price_eur), sourceLabel(t, asset.latest_price.source), f.date(asset.latest_price.on))
    : t.noPriceYet;
  if (asset.kind === "cash") return asset.currency === "EUR" ? t.cashEuro : `${t.cashFx(asset.currency)}${latest}`;
  if (asset.kind === "crypto") return `${asset.has_source ? t.coinWithSource : t.coinWithoutSource}${latest}`;
  // D264 (8): a fund with no issuer source, priced by the exchange's daily quote.
  if (asset.price_venue) return `${t.fundVenue(asset.price_venue)}${latest}`;
  return `${asset.has_source ? t.fundNav : t.fundReport}${latest}`;
}

function SourceForm({ asset, onSaved }: { asset: AssetRow; onSaved: () => void }) {
  const t = useT(assets);
  const [coingecko, setCoingecko] = useState(asset.coingecko_id ?? "");
  const [kraken, setKraken] = useState(asset.kraken_pair ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const body: { coingecko_id?: string; kraken_pair?: string } = {};
    if (coingecko.trim() && coingecko.trim() !== asset.coingecko_id) body.coingecko_id = coingecko.trim();
    if (kraken.trim() && kraken.trim() !== asset.kraken_pair) body.kraken_pair = kraken.trim().toUpperCase();
    if (Object.keys(body).length === 0) return;
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      await ok(api.PATCH("/api/assets/{asset_id}", { params: { path: { asset_id: asset.id } }, body }));
      setSaved(true);
      onSaved();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={(event) => void submit(event)} noValidate>
      <h3>{t.chooseSource}</h3>
      <div className="field">
        <label htmlFor="asset-coingecko">{t.coingeckoId}</label>
        <input id="asset-coingecko" value={coingecko} onChange={(e) => setCoingecko(e.target.value)} placeholder={t.coingeckoPlaceholder} />
      </div>
      <div className="field">
        <label htmlFor="asset-kraken">{t.krakenPair}</label>
        <input id="asset-kraken" value={kraken} onChange={(e) => setKraken(e.target.value)} placeholder={t.krakenPlaceholder} />
      </div>
      <p className="muted hint">{t.sourceHint}</p>
      <div className="row">
        <button type="submit" className="secondary" disabled={busy}>
          {busy ? t.saving : t.saveSource}
        </button>
      </div>
      {saved ? <Notice>{t.sourceSaved}</Notice> : null}
      <ErrorNotice error={error} />
    </form>
  );
}

function TypedPriceForm({ asset, day, onSaved }: { asset: AssetRow; day: string | null; onSaved: () => void }) {
  const t = useT(assets);
  // `?tag=<day>` from a lot's „Kurs fehlt“ on the Krypto tab (phase 7 D188 (4)).
  const [on, setOn] = useState(day && /^\d{4}-\d{2}-\d{2}$/.test(day) ? day : todayIso());
  const [price, setPrice] = useState(decimalInput(null));
  const [invalid, setInvalid] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const parsed = toDecimalString(price, 8);
    if (!parsed.ok) {
      setInvalid(parsed.message);
      return;
    }
    setInvalid(null);
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      await ok(
        api.POST("/api/assets/{asset_id}/prices", {
          params: { path: { asset_id: asset.id } },
          body: { on, price_eur: parsed.value },
        }),
      );
      setSaved(true);
      setPrice("");
      onSaved();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={(event) => void submit(event)} noValidate>
      <h3>{t.typePrice}</h3>
      <div className="filter-row">
        <div className="field">
          <label htmlFor="asset-price-on">{t.day}</label>
          <input id="asset-price-on" type="date" value={on} onChange={(e) => setOn(e.target.value)} required />
        </div>
        <div className="field">
          <label htmlFor="asset-price-eur">{t.pricePerUnit}</label>
          <input
            id="asset-price-eur"
            inputMode="decimal"
            value={price}
            onChange={(e) => setPrice(e.target.value)}
            aria-invalid={invalid ? true : undefined}
            aria-describedby={invalid ? "asset-price-eur-error" : undefined}
          />
          {invalid ? (
            <ul id="asset-price-eur-error" className="field-errors">
              <li>{invalid}</li>
            </ul>
          ) : null}
        </div>
      </div>
      <p className="muted hint">{t.typedHint}</p>
      <div className="row">
        <button type="submit" disabled={busy}>
          {busy ? t.saving : t.savePrice}
        </button>
      </div>
      {saved ? <Notice>{t.priceSaved}</Notice> : null}
      <ErrorNotice error={error} />
    </form>
  );
}
