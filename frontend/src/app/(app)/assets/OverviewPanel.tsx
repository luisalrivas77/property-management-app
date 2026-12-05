"use client";

// The panel of Anlagen › Übersicht's main card (phase 10 §7.14, mockup 33f frames 8 and 9): what
// the household has, adding up to the card's number, then the gain of the ETF and Krypto since the
// start (value today less what was paid in, plus what was taken out). Every figure is the
// server's (GET /assets/performance, GET /assets/overview, GET /properties/payback); the panel
// computes nothing. The gain's to-dos (a price to enter, a statement to assign) stay under it as
// links, and the price sources are its last footnote. While the gain is unknown (frame 9) its
// figures read „offen“. Step 1's last footnote (frame 8) is GET /net-worth/parts' reserve and
// total, read when the panel opens: „Eure Reserve (14.600 €) zählt nicht als Anlage; mit ihr ist
// euer Vermögen 77.800 €“ (where Anlagen and the reserve make the total, else the
// total with the other accounts named); left out below three closed months (no reserve yet), while it loads,
// on an error, and when a depot is ticked into the reserve (it is then in both figures).
import { useCallback } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import type { AssetsOverview } from "@/api/schemas";
import { DetailPanel, useDetail } from "@/components/DetailPanel";
import { sumsTo } from "@/components/reserveView";
import { useLoad } from "@/components/useLoad";
import { Calc, type CalcLine, Fn, type Footnote, Footnotes, LinkRow, PanelBody, PanelHead, PanelStep, RowList, useKitFormat } from "@/components/kit";
import { type Translation, useT } from "@/i18n";
import { assets } from "@/i18n/assets";
import { assetsOverview } from "@/i18n/assetsOverview";

import { type AssetsPerformance, GainTodos } from "./Performance";
import { WeightedCalc } from "./PerformanceParts";

type PropertiesPayback = components["schemas"]["PropertiesPayback"];
type T = Translation<(typeof assets)["de"]>;

/** The panel's state in the URL hash, like every panel (D267). */
export const OVERVIEW_DETAIL = "anlagen";
export const OVERVIEW_ID = "gesamt";
/** „Kurse fehlen“ (33f frame 10b): the positions without a current price. */
export const MISSING_ID = "kurse";

type Position = components["schemas"]["OverviewPosition"];
export type MissingPrice = { accountId: string; accountKind: string; accountLabel: string; position: Position };

/** The positions GET /assets/overview counts in `unvalued_positions` and `stale_positions`: no
 * value, or a price older than its source allows; euro cash is never one. */
export function missingPrices(overview: AssetsOverview): MissingPrice[] {
  return (overview.accounts ?? []).flatMap((account) =>
    (account.positions ?? [])
      .filter((position) => position.kind !== "cash" && (position.stale || position.not_valued_reason != null))
      .map((position) => ({ accountId: account.account_id, accountKind: account.kind, accountLabel: account.label, position })),
  );
}

/** Where a position's price is explained and fixed (frame 10): its fund's panel on ETF, its
 * coin's panel on Krypto (the tabs' own panels, `#d-fonds-…`, `#d-coin-…`). */
export function priceHref(missing: MissingPrice): string {
  const key = `${missing.accountId}~${missing.position.asset_id}`;
  return missing.position.kind === "crypto" ? `/assets?tab=krypto#d-coin-${key}` : `/assets?tab=etf#d-fonds-${key}`;
}

/** „Kurse fehlen“ (33f frame 10b): each position without a current price with its value and the
 * day of its last price, each opening its panel on its tab; they still count at their last
 * price. */
export function MissingPricesPanel({ overview, backLabel }: { overview: AssetsOverview; backLabel: string }) {
  const o = useT(assetsOverview);
  const kf = useKitFormat();
  const detail = useDetail(OVERVIEW_DETAIL);
  const rows = missingPrices(overview);
  const funds = rows.filter((row) => row.position.kind !== "crypto").length;
  const coins = rows.length - funds;
  // A name held in two accounts says which one („Fonds C · Depot A“).
  const names = rows.map((row) => row.position.name);
  const twice = new Set(names.filter((name, i) => names.indexOf(name) !== i));
  return (
    <DetailPanel title={o.missingTitle} backLabel={backLabel} onClose={detail.close}>
      <PanelHead eyebrow={o.panelEyebrow} number={o.missingCount(funds, coins)} tone="warn" />
      <PanelBody>
        <PanelStep title={o.stepMissingPrice}>
          <RowList>
            {rows.map((row) => (
              <LinkRow
                key={`${row.accountId}~${row.position.asset_id}`}
                link={{ href: priceHref(row) }}
                label={twice.has(row.position.name) ? `${row.position.name} · ${row.accountLabel}` : row.position.name}
                sub={row.position.price ? o.priceOf(kf.shortDay(row.position.price.on)) : o.noPrice}
                figure={row.position.value_eur != null ? kf.euro(row.position.value_eur) : o.noValue}
              />
            ))}
          </RowList>
          <Footnotes notes={[{ text: o.missingNote }]} />
        </PanelStep>
      </PanelBody>
    </DetailPanel>
  );
}

/** Why the total is not the whole picture, as a plain to-do (principle 7). */
function coverageText(t: T, unvalued: number, stale: number): string {
  const parts: string[] = [];
  if (unvalued > 0) parts.push(t.unvalued(unvalued));
  if (stale > 0) parts.push(t.staleCount(stale));
  return `${parts.join("; ")}. ${t.coverageEnd}`;
}

export function OverviewPanel({
  overview,
  performance,
  payback,
  hasProperty,
  backLabel,
}: {
  overview: AssetsOverview;
  performance: AssetsPerformance;
  payback: PropertiesPayback | null;
  hasProperty: boolean;
  backLabel: string;
}) {
  const t = useT(assets);
  const o = useT(assetsOverview);
  const kf = useKitFormat();
  const detail = useDetail(OVERVIEW_DETAIL);
  const invested = performance.invested;
  const gainKnown = invested.gain_eur != null;
  const unvalued = overview.unvalued_positions ?? 0;
  const stale = overview.stale_positions ?? 0;

  const have: CalcLine[] = [
    { op: "", label: o.kindEtf, value: kf.euro(performance.etf.value_eur), key: "etf" },
    { op: "+", label: o.kindCrypto, value: kf.euro(performance.crypto.value_eur), key: "crypto" },
  ];
  if (hasProperty) {
    have.push({
      op: "+",
      label: (
        <>
          {o.propertyEquity}
          <Fn n={1} />
        </>
      ),
      value: kf.euro(performance.property_equity_eur),
      key: "property",
    });
  }
  have.push({ op: "=", label: o.mainTitle, value: kf.euro(performance.total_eur), key: "total" });

  const notes: Footnote[] = [];
  if (hasProperty) notes.push({ n: 1, text: o.fnEquity(kf.euro(performance.property_estimate_eur), kf.euro(performance.property_loans_eur)) });
  if (hasProperty && payback && payback.cash_back != null && payback.paid_in != null) {
    notes.push({ text: o.fnMoneyBack(kf.euro(payback.cash_back), kf.euro(payback.paid_in)) });
  }
  if (unvalued > 0 || stale > 0) notes.push({ text: coverageText(t, unvalued, stale) });
  const loadParts = useCallback(() => ok(api.GET("/api/net-worth/parts")), []);
  const parts = useLoad(loadParts).data;
  if (parts && parts.reserve != null && (parts.reserve_depots ?? 0) === 0) {
    // „mit ihr ist euer Vermögen …“ only where Anlagen and the reserve make the total
    const adds = sumsTo([performance.total_eur, parts.reserve], parts.total);
    notes.push({ text: (adds ? o.fnReserve : o.fnReserveOther)(kf.euro(parts.reserve), kf.euro(parts.total)) });
  }

  const gain: CalcLine[] = [
    { op: "", label: o.valueToday, value: kf.euro(invested.value_eur), key: "value" },
    { op: "−", label: o.paidIn, value: invested.paid_in_eur != null ? kf.euro(invested.paid_in_eur) : o.unknown, key: "in" },
    { op: "+", label: o.takenOut, value: invested.taken_out_eur != null ? kf.euro(invested.taken_out_eur) : o.unknown, key: "out" },
    { op: "=", label: o.gainSince, value: invested.gain_eur != null ? kf.signedEuro(invested.gain_eur) : o.unknown, key: "gain" },
  ];
  const gainNotes: Footnote[] = [{ text: t.gainExplained }, { text: o.fnCash }];
  if (hasProperty) gainNotes.push({ text: o.fnNoProperty });
  gainNotes.push({ text: t.attribution });

  return (
    <DetailPanel title={o.mainTitle} backLabel={backLabel} onClose={detail.close}>
      <PanelHead eyebrow={o.panelEyebrow} tone={gainKnown ? "up" : "warn"} number={kf.euro(performance.total_eur)} />
      <PanelBody>
        <PanelStep title={o.stepHave}>
          <Calc lines={have} label={o.stepHave} />
          <Footnotes notes={notes} />
        </PanelStep>
        <PanelStep title={o.stepGain}>
          <Calc lines={gain} label={o.stepGain} />
          {/* §7.16 (a): the total card's percent, gain ÷ the average money invested. */}
          <WeightedCalc
            gainLabel={o.gainSince}
            gain={invested.gain_eur}
            average={invested.average_invested_eur}
            percent={invested.money_weighted_percent}
            noPercent={invested.no_percent}
          />
          <GainTodos portfolios={performance.portfolios ?? []} />
          <Footnotes notes={gainNotes} />
        </PanelStep>
      </PanelBody>
    </DetailPanel>
  );
}
