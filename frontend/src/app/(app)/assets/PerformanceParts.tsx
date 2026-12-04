"use client";

// The parts Anlagen › ETF and › Krypto share in the redesign (phase 10 §7.14, mockups 33g and
// 33i): the bar split by depot or account, the performance card („Wertentwicklung“) and its
// panel (the gain in euros, then the yearly return it means), and a portfolio's payments in and
// out as a folding list. Every figure is the server's (GET /assets/performance, principle 1); the
// bar's widths divide two of its figures for the drawing only, a „=“ row is drawn only when the
// server's parts add up to its total (sumsTo), and nothing else is summed here.
import type { ReactNode } from "react";

import { Calc, type CalcLine, Card, CardHead, Chip, Fold, Footnotes, FigureRow, PanelBody, PanelHead, PanelStep, RowList, type Tone, useKitFormat } from "@/components/kit";
import type { CardLink } from "@/components/kit/cards";
import { foldRows, isNegative, sumsTo } from "@/components/reserveView";
import { useFormat, useT, type Translation } from "@/i18n";
import { assets } from "@/i18n/assets";
import { etfText } from "@/i18n/etfTab";

import "./etf.css";
import { flowLabel, GainTodos, percentOne, type PortfolioFigures, type PortfolioPerformance } from "./Performance";
import { signed } from "./words";

/** A depot's colour (mockup 33g's dA … dE), by its place in the list; the sixth starts again. */
export function depotClass(index: number): string {
  return `etf-d${index % 5}`;
}

export interface BarPart {
  key: string;
  label: string;
  /** The server's figure, for the part's width only. */
  value: string;
  /** The figure written in the legend, already formatted; none for a „+ 3 weitere“ part. */
  figure?: string;
  /** The colour's class; none draws the part in grey. */
  colour?: string;
}

/** The bar of a main card split by depot (or wallet and exchange), with its legend. A single
 * part says nothing, so the screen leaves the bar out (33g frame 4c). */
export function SplitBar({ parts, label }: { parts: BarPart[]; label: string }) {
  const widths = parts.map((part) => Math.max(0, Number(part.value)));
  const sum = widths.reduce((a, b) => a + b, 0);
  if (parts.length < 2 || sum <= 0) return null;
  return (
    <>
      <span className="etf-bar" role="img" aria-label={label}>
        {parts.map((part, index) => (
          <i key={part.key} className={part.colour ?? "etf-rest"} style={{ width: `${((widths[index] ?? 0) / sum) * 100}%` }} />
        ))}
      </span>
      <span className="etf-leg">
        {parts.map((part) => (
          <span key={part.key} className={part.colour ?? "etf-rest"}>
            <i aria-hidden="true" />
            {part.label}
            {part.figure ? ` ${part.figure}` : ""}
          </span>
        ))}
      </span>
    </>
  );
}

/** A minus sign put in front of a figure, or taken off it. */
export function negate(value: string): string {
  return value.startsWith("-") ? value.slice(1) : `-${value}`;
}

/** A figure with no sign, for a calculation row that carries its own operator. */
export function unsigned(value: string): string {
  return value.startsWith("-") ? value.slice(1) : value;
}

function isZero(value: string | null | undefined): boolean {
  return value == null || /^-?0+(\.0+)?$/.test(value);
}

/** The edge of a performance card: green for a gain, red for a loss, amber while it is open. */
export function gainTone(figures: PortfolioFigures): Tone {
  if (figures.gain_eur == null) return "warn";
  return isNegative(figures.gain_eur) ? "down" : "up";
}

/** Why a yearly return is missing, as the card says it. */
function noRateText(t: Translation<(typeof assets)["de"]>, figures: PortfolioFigures): string | null {
  if (figures.yearly_return != null) return null;
  if (figures.no_rate === "short_history") return t.noRateShort;
  if (figures.no_rate === "no_flows") return t.noRateFlows;
  if (figures.no_rate === "no_rate") return t.noRateOther;
  return null;
}

/**
 * „Wertentwicklung“ (frame 1): the gain since the start and the yearly return as two figures,
 * the gain's share and its start as chips, what was paid in as one row, and what keeps a figure
 * open as to-dos with their links. Its head opens the panel; the to-do links are the card's own.
 */
export function PerformanceCard({
  title,
  icon,
  figures,
  portfolios,
  link,
}: {
  title: string;
  icon: string;
  figures: PortfolioFigures;
  portfolios: PortfolioPerformance[];
  link: CardLink;
}) {
  const t = useT(assets);
  const e = useT(etfText);
  const f = useFormat();
  const kf = useKitFormat();
  const gain = figures.gain_eur;
  const reason = noRateText(t, figures);
  return (
    <Card variant="top" tone={gainTone(figures)} label={title}>
      <CardHead icon={icon} link={link}>
        {title}
      </CardHead>
      <div className="etf-figs">
        <div>
          <b>{gain != null ? kf.signedEuro(gain) : e.open}</b>
          <span>{e.sinceStart}</span>
        </div>
        <div>
          <b>{figures.yearly_return != null ? percentOne(f, figures.yearly_return) : e.open}</b>
          <span>{e.perYear}</span>
        </div>
      </div>
      {gain != null ? (
        <span className="k-chips">
          {figures.gain_ratio != null ? (
            <Chip tone={isNegative(gain) ? "down" : "up"}>
              {`${figures.gain_ratio.startsWith("-") ? "" : "+"}${percentOne(f, figures.gain_ratio)}`}
            </Chip>
          ) : null}
          {figures.start ? <Chip nb>{e.sinceChip(f.date(figures.start))}</Chip> : null}
        </span>
      ) : null}
      {reason ? <span className="k-one">{reason}</span> : null}
      {figures.paid_in_eur != null ? (
        <RowList>
          <FigureRow
            label={e.paidInRow}
            sub={figures.taken_out_eur != null && !isZero(figures.taken_out_eur) ? e.paidInRowSub(kf.euro(figures.taken_out_eur)) : undefined}
            figure={kf.euro(figures.paid_in_eur)}
          />
        </RowList>
      ) : null}
      <GainTodos portfolios={portfolios} />
    </Card>
  );
}

/**
 * The performance panel (frame 6, and a depot's own steps in frame 7): step 1 is the gain in
 * euros (value today, less what was paid in, plus what was taken out), step 2 turns it into the
 * yearly return the card's main number shows. The „=“ row is drawn when the server's parts add up.
 */
export function PerformanceSteps({
  figures,
  portfolios,
  first = 1,
  note,
  extra,
}: {
  figures: PortfolioFigures;
  portfolios: PortfolioPerformance[];
  /** The number of the first step, when the panel has steps before it. */
  first?: number;
  note?: ReactNode;
  extra?: ReactNode;
}) {
  const t = useT(assets);
  const e = useT(etfText);
  const f = useFormat();
  const kf = useKitFormat();
  const gain = figures.gain_eur;
  const lines: CalcLine[] = [{ key: "value", op: "carry", label: e.valueToday, value: kf.euro(figures.value_eur) }];
  const parts: (string | null | undefined)[] = [figures.value_eur];
  if (figures.taken_out_eur != null && !isZero(figures.taken_out_eur)) {
    lines.push({ key: "out", op: "+", label: e.takenOutRow, value: kf.euro(figures.taken_out_eur) });
    parts.push(figures.taken_out_eur);
  }
  if (figures.paid_in_eur != null) {
    lines.push({
      key: "in",
      op: "−",
      label: figures.start ? e.paidInSince(f.date(figures.start)) : e.paidInPlain,
      value: kf.euro(figures.paid_in_eur),
    });
    parts.push(negate(figures.paid_in_eur));
  }
  if (gain != null && sumsTo(parts, gain)) lines.push({ key: "gain", op: "=", label: e.gainRow, value: kf.signedEuro(gain) });
  const reason = noRateText(t, figures);
  const yearly: CalcLine[] =
    gain != null
      ? [
          { key: "carry", op: "carry", label: e.gainRow, value: kf.signedEuro(gain) },
          ...(figures.start ? [{ key: "since", op: "" as const, label: e.sinceRow(f.date(figures.start)), value: "" }] : []),
          {
            key: "yearly",
            op: "=",
            label: e.yearlyRow,
            value: figures.yearly_return != null ? percentOne(f, figures.yearly_return) : e.open,
          },
        ]
      : [];
  return (
    <>
      {gain != null || figures.paid_in_eur != null ? (
        <PanelStep title={`${first} · ${e.perfStep1}`}>
          <Calc lines={lines} label={e.perfStep1} />
        </PanelStep>
      ) : null}
      {gain != null ? (
        <PanelStep title={`${first + 1} · ${e.perfStep2}`}>
          <Calc lines={yearly} label={e.perfStep2} />
          {reason ? <p className="k-note">{reason}</p> : null}
          <Footnotes notes={[{ text: note ?? e.perfNote }, { text: t.gainExplained }]} />
        </PanelStep>
      ) : null}
      {gain == null ? (
        <PanelStep title={e.noGainTitle}>
          <GainTodos portfolios={portfolios} />
          <Footnotes notes={[{ text: t.gainExplained }]} />
        </PanelStep>
      ) : (
        <GainTodos portfolios={portfolios} />
      )}
      {extra}
    </>
  );
}

/** The performance panel's whole body: its head is the yearly return, then the steps. */
export function PerformancePanel({
  figures,
  portfolios,
  eyebrow,
  note,
}: {
  figures: PortfolioFigures;
  portfolios: PortfolioPerformance[];
  eyebrow: string;
  note?: ReactNode;
}) {
  const e = useT(etfText);
  const f = useFormat();
  const number = figures.yearly_return != null ? `${percentOne(f, figures.yearly_return)} ${e.perYear}` : e.open;
  return (
    <>
      <PanelHead eyebrow={eyebrow} number={number} tone={gainTone(figures)} />
      <PanelBody>
        <PerformanceSteps figures={figures} portfolios={portfolios} note={note} />
      </PanelBody>
    </>
  );
}

/** A portfolio's payments in and out, newest first, as a folding list (rule 10): a payment with
 * no price is flagged and never folds. */
export function PaymentRows({ portfolio, label }: { portfolio: PortfolioPerformance; label: string }) {
  const t = useT(assets);
  const e = useT(etfText);
  const f = useFormat();
  const flows = [...(portfolio.flows ?? [])].sort((a, b) => b.on.localeCompare(a.on));
  if (flows.length === 0) return <p className="k-note">{t.noPayments}</p>;
  const { shown, folded } = foldRows(flows, (flow) => flow.amount_eur == null);
  const row = (flow: (typeof flows)[number], index: number) => (
    <FigureRow
      key={`${flow.kind}-${flow.on}-${index}`}
      label={`${f.date(flow.on)} · ${flowLabel(t, flow)}`}
      sub={flow.internal ? t.flowInternal : undefined}
      figure={flow.amount_eur != null ? signed(f, flow.amount_eur) : t.flowNoPrice}
    />
  );
  return (
    <Fold
      openLabel={e.allPayments(flows.length)}
      closeLabel={e.less}
      more={folded.length > 0 ? <RowList label={label}>{folded.map((flow) => row(flow, flows.indexOf(flow)))}</RowList> : undefined}
    >
      <RowList label={label}>{shown.map((flow) => row(flow, flows.indexOf(flow)))}</RowList>
    </Fold>
  );
}

/** Rows that fold (rule 10 of mockups/README „Chosen so far“): over five rows the first four
 * show and „Alle N … ▾“ opens the rest; a flagged row never folds. */
export function FoldedRows<T>({
  rows,
  flagged,
  render,
  openLabel,
  closeLabel,
  label,
}: {
  rows: readonly T[];
  flagged?: (row: T) => boolean;
  render: (row: T) => ReactNode;
  openLabel: string;
  closeLabel: string;
  label?: string;
}) {
  const { shown, folded } = foldRows(rows, flagged);
  return (
    <Fold
      openLabel={openLabel}
      closeLabel={closeLabel}
      more={folded.length > 0 ? <RowList label={label}>{folded.map(render)}</RowList> : undefined}
    >
      <RowList label={label}>{shown.map(render)}</RowList>
    </Fold>
  );
}

/** units × price = value to the cent, on decimal strings (never a JS number), so the panel's „=“
 * row is drawn only when it holds. */
export function productHolds(units: string, price: string, total: string): boolean {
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
