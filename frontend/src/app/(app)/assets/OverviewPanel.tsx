"use client";

// The panel of Anlagen › Übersicht's main card (phase 10 §7.14, mockup 33f frames 8 and 9): what
// the household has, adding up to the card's number, then the gain of the ETF and Krypto since the
// start (value today less what was paid in, plus what was taken out). Every figure is the
// server's (GET /assets/performance, GET /assets/overview, GET /properties/payback); the panel
// computes nothing. The gain's to-dos (a price to enter, a statement to assign) stay under it as
// links, and the price sources are its last footnote. While the gain is unknown (frame 9) its
// figures read „offen“.
import type { components } from "@/api/types";
import type { AssetsOverview } from "@/api/schemas";
import { DetailPanel, useDetail } from "@/components/DetailPanel";
import { Calc, type CalcLine, Fn, type Footnote, Footnotes, PanelBody, PanelHead, PanelStep, useKitFormat } from "@/components/kit";
import { type Translation, useT } from "@/i18n";
import { assets } from "@/i18n/assets";
import { assetsOverview } from "@/i18n/assetsOverview";

import { type AssetsPerformance, GainTodos } from "./Performance";

type PropertiesPayback = components["schemas"]["PropertiesPayback"];
type T = Translation<(typeof assets)["de"]>;

/** The panel's state in the URL hash, like every panel (D267). */
export const OVERVIEW_DETAIL = "anlagen";
export const OVERVIEW_ID = "gesamt";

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
          <GainTodos portfolios={performance.portfolios ?? []} />
          <Footnotes notes={gainNotes} />
        </PanelStep>
      </PanelBody>
    </DetailPanel>
  );
}
