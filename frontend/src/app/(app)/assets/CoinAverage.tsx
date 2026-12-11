"use client";

// Anlagen › Krypto: a coin's average purchase price (phase 10 §7.33, D420–D427; mockup 33i
// version 19 frames 14–20). „Ø Kaufpreis“ as a step of the coin's panel, the chip „N % unter
// eurem Schnitt“ when today's price is more than 10 % below it, the card „Nachkaufen senkt den
// Schnitt ›“ and its panel: the plan's crypto money × 1, 2, 3 and 6 months with the new average
// each gives, „So rechnen wir“ and „Gut zu wissen“. Every figure is the server's (GET
// /holdings/crypto's `average`, GET /holdings/crypto/sell-plan's `rebuy`); nothing is computed
// here but the display's rounding, and a „=“ row is drawn only when the server's parts add up.
import type { components } from "@/api/types";
import type { DetailLinkProps } from "@/components/DetailPanel";
import { createContext } from "react";

import {
  Button,
  Calc,
  type CalcLine,
  Card,
  CardHead,
  Chip,
  Footnotes,
  OneLine,
  PanelBody,
  PanelHead,
  PanelNote,
  PanelStep,
  RowList,
  FigureRow,
  useKitFormat,
} from "@/components/kit";
import { sumsTo } from "@/components/reserveView";
import { useFormat, useT } from "@/i18n";
import { cryptoText } from "@/i18n/cryptoTab";

import { averagePrice, coinLabel, price, shortUnits, units, wholePercent } from "./cryptoFormat";

type CoinAverage = components["schemas"]["CoinAverage"];
type CoinRebuy = components["schemas"]["CoinRebuy"];
type SellRebuy = components["schemas"]["SellRebuy"];
type RebuyRow = components["schemas"]["RebuyRow"];

/** „36 % unter eurem Schnitt“, only on a coin with the chip. */
export function AverageChip({ average }: { average: CoinAverage | null | undefined }) {
  const c = useT(cryptoText);
  const f = useFormat();
  if (!average?.below || average.versus == null) return null;
  return <Chip tone="warn">{c.avgChip(wholePercent(f, average.versus))}</Chip>;
}

/** „Ø 3.176 €“ for a coin's row in „Alle Coins“, or null. */
export function useAverageShort(): (average: CoinAverage | null | undefined) => string | null {
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  return (average) => (average ? c.avgShort(averagePrice(f, kf.euro, average.average_eur)) : null);
}

/** The step „N · Ø Kaufpreis“ (frames 16, 18): Gekauft für ÷ Menge, die ihr noch haltet =
 * Ø Kaufpreis, the line where today's price lies against it and what counts. */
export function AverageStep({
  n,
  average,
  priceEur,
  symbol,
}: {
  n: number;
  average: CoinAverage;
  priceEur: string | null | undefined;
  symbol: string | null | undefined;
}) {
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const lines: CalcLine[] = [
    { key: "cost", op: "", label: c.coinBoughtFor, value: kf.euro(average.cost_eur) },
    { key: "units", op: "÷", label: c.avgUnits, value: units(f, average.units, symbol) },
    { key: "avg", op: "=", label: c.avgStep, value: averagePrice(f, kf.euro, average.average_eur) },
  ];
  let where: string | null = null;
  if (priceEur != null && average.versus != null) {
    const today = price(f, kf.euro, priceEur);
    const pct = wholePercent(f, average.versus);
    const v = Number(average.versus);
    where = Math.round(Math.abs(v) * 100) === 0 ? c.avgAt(today) : v < 0 ? c.avgBelow(today, pct) : c.avgAbove(today, pct);
  }
  return (
    <PanelStep title={`${n} · ${c.avgStep}`}>
      <Calc lines={lines} label={c.avgStep} />
      <Footnotes notes={[...(where ? [{ text: where }] : []), { text: c.avgHeld }, { text: c.accountGainNote }]} />
    </PanelStep>
  );
}

/** „Nachkaufen senkt den Schnitt ›“ in a coin's panel (frame 16), only on a coin with the chip. */
/** §7.47 4 (D637): set while GET /holdings/crypto/sell-plan failed, to the function that asks
 * it again; null while it answered. Where the sell plan or its „Nachkaufen“ card would stand,
 * SellPlanUnavailable stands instead, with no tax-free or sell figure. */
export const SellPlanFailed = createContext<(() => void) | null>(null);

/** „Verkaufsplan gerade nicht verfügbar“ with „Erneut laden“ (D637). */
export function SellPlanUnavailable({ onReload }: { onReload: () => void }) {
  const c = useT(cryptoText);
  return (
    <Card variant="top" tone="accent" label={c.sellUnavailable}>
      <CardHead icon="!">{c.sellUnavailable}</CardHead>
      <Button secondary onClick={onReload}>
        {c.sellReload}
      </Button>
    </Card>
  );
}

export function RebuyCard({ link, plan }: { link: DetailLinkProps; plan: SellRebuy }) {
  const c = useT(cryptoText);
  return (
    <Card variant="top" tone="accent" link={{ ...link, "aria-label": c.rebuyTitle }}>
      <CardHead icon="N" more>
        {c.rebuyTitle}
      </CardHead>
      <OneLine>{plan.monthly_eur != null ? c.rebuyCardRows : c.rebuyCardNone}</OneLine>
    </Card>
  );
}

/** The table's panel (frames 17, 17b, 17c, 19, 20): today's average with the price and the chip,
 * the plan's crypto money of 1, 2, 3 and 6 months with the new average each gives (or why there
 * is none), the rule of thumb, one calculation, and „Gut zu wissen“ folded. */
export function RebuyPanel({ coin, plan }: { coin: CoinRebuy; plan: SellRebuy }) {
  const c = useT(cryptoText);
  const f = useFormat();
  const kf = useKitFormat();
  const name = coinLabel(coin);
  const avg = coin.average;
  const today = price(f, kf.euro, coin.price_eur);
  const rows = coin.rows ?? [];
  const example: RebuyRow = rows[0] ?? coin.half_gap;
  const none = plan.none === "no_plan" ? c.rebuyNoPlan : plan.none === "reserve_first" ? c.rebuyReserveFirst : c.rebuyNoCrypto;
  const step1: CalcLine[] = [
    { key: "so-far", op: "", label: c.rebuySoFar, value: kf.euro(avg.cost_eur) },
    { key: "new", op: "+", label: c.rebuyNew, value: kf.euro(example.amount_eur) },
  ];
  if (sumsTo([avg.cost_eur, example.amount_eur], example.paid_after_eur)) {
    step1.push({ key: "paid", op: "=", label: c.rebuyPaid, value: kf.euro(example.paid_after_eur) });
  }
  const held = shortUnits(f, avg.units);
  const step2: CalcLine[] = [
    { key: "paid", op: "carry", label: c.rebuyPaid, value: kf.euro(example.paid_after_eur) },
    {
      key: "after",
      op: "÷",
      label: c.rebuyAfter(held, shortUnits(f, example.units, coin.symbol)),
      value: shortUnits(f, example.units_after, coin.symbol),
    },
    { key: "avg", op: "=", label: c.rebuyNewAverage, value: averagePrice(f, kf.euro, example.average_eur) },
  ];
  const how = rows[0] ? c.rebuyHowRow(rows[0].months ?? 1, kf.euro(rows[0].amount_eur)) : c.rebuyHowThumb(kf.euro(coin.half_gap.amount_eur));
  return (
    <>
      <PanelHead
        eyebrow={c.rebuyEyebrow(name)}
        number={c.avgShort(averagePrice(f, kf.euro, avg.average_eur))}
        tone="accent"
        chips={
          <>
            <Chip nb>{c.rebuyPriceToday(today)}</Chip>
            <AverageChip average={avg} />
          </>
        }
      />
      <PanelBody>
        <PanelStep title={`1 · ${c.rebuyStep1}`}>
          {rows.length > 0 ? (
            <RowList label={c.rebuyStep1}>
              {rows.map((row) => (
                <FigureRow
                  key={row.months ?? 0}
                  label={c.rebuyRow(row.months ?? 1, kf.euro(row.amount_eur))}
                  sub={c.rebuyRowSub(shortUnits(f, row.units, coin.symbol), today)}
                  figure={c.avgShort(averagePrice(f, kf.euro, row.average_eur))}
                />
              ))}
            </RowList>
          ) : (
            <PanelNote>{none}</PanelNote>
          )}
          <Footnotes
            notes={[
              ...(rows.length > 0 && plan.monthly_eur != null ? [{ text: c.rebuyPlanMoney(kf.euro(plan.monthly_eur), name) }] : []),
              { text: c.rebuyThumb(units(f, avg.units, coin.symbol), today, kf.euro(coin.half_gap.amount_eur)) },
              { text: c.rebuyNever },
              { text: c.rebuyNoAdvice },
            ]}
          />
        </PanelStep>
        <PanelStep title={`2 · ${how}`}>
          <Calc lines={step1} label={how} />
          <Calc lines={step2} label={c.rebuyNewAverage} />
        </PanelStep>
        <details className="prop-howc">
          <summary>{c.rebuyGood(3)} ›</summary>
          <PanelStep title={c.rebuyHintTitle}>
            <PanelNote>{c.rebuyHint}</PanelNote>
          </PanelStep>
          <PanelStep title={c.rebuyTaxTitle}>
            <PanelNote>{c.rebuyTax}</PanelNote>
          </PanelStep>
          <PanelStep title={c.rebuyOnlyTitle}>
            <PanelNote>{c.rebuyOnly}</PanelNote>
          </PanelStep>
        </details>
      </PanelBody>
    </>
  );
}
