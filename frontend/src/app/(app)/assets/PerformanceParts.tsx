"use client";

// The parts Anlagen › ETF and › Krypto share in the redesign (phase 10 §7.14, mockups 33g and
// 33i): the bar split by depot or account, the performance card („Wertentwicklung“) and its
// panel (the gain in euros, then the yearly return it means), and a portfolio's payments in and
// out as a folding list. Every figure is the server's (GET /assets/performance, principle 1); the
// bar's widths divide two of its figures for the drawing only, a „=“ row is drawn only when the
// server's parts add up to its total (sumsTo), and nothing else is summed here.
//
// The Plan row (33f frames 1, 6–6c, 10c, 10d; 33g frames 1, 6, 6b; 33i frames 6, 6b) is the
// server's `etf_plan` / `crypto_plan` (GET /assets/performance, rules/kind_plan.py): the word
// („auf Kurs“, „dahinter“, „offen“) and the rate typed, „Eingezahlt · N Monate“ with what is
// missing and its panel (PaidInPanel), and the performance panel's step „Gegen euren Plan“.
import Link from "next/link";
import { type ReactNode, useEffect } from "react";

import type { components } from "@/api/types";
import { Calc, type CalcLine, Card, CardHead, Chip, Fold, Footnotes, FigureRow, LinkRow, PanelBody, PanelHead, PanelStep, RowList, type Tone, useKitFormat } from "@/components/kit";
import type { CardLink } from "@/components/kit/cards";
import { foldRows, isNegative, sumsTo } from "@/components/reserveView";
import { useFormat, useT, type Formatter, type Translation } from "@/i18n";
import { assets } from "@/i18n/assets";
import { etfText } from "@/i18n/etfTab";
import { kindPlanText } from "@/i18n/kindPlan";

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
  /** The part's figure, already formatted; the legend writes it when there is no `share`. */
  figure?: string;
  /** The part's share of the whole, the server's ratio formatted („57 %“); the legend's text. */
  share?: string;
  /** The colour's class; none draws the part in grey. */
  colour?: string;
}

/** The bar of a main card split by depot (or wallet and exchange), with its legend: each part's
 * label and its `share` as the server serves it (33g frame 1 „Depot A 57 %“, 33i frame 1 „Wallet
 * 66 %“), else its `figure`. A single part says nothing, so the screen leaves the bar out (33g
 * frame 4c). */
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
            {part.share ? ` ${part.share}` : part.figure ? ` ${part.figure}` : ""}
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
export function noRateText(t: Translation<(typeof assets)["de"]>, figures: PortfolioFigures): string | null {
  if (figures.yearly_return != null) return null;
  if (figures.no_rate === "short_history") return t.noRateShort;
  if (figures.no_rate === "no_flows") return t.noRateFlows;
  if (figures.no_rate === "no_rate") return t.noRateOther;
  return null;
}

/** A money-weighted percent (phase 10 §7.16, D327; the server's one-decimal `SignedPercent`,
 * "8.6") with its sign: de „+8,6 %“, en „+8.6%“. */
export function weightedText(f: Formatter, value: string): string {
  const sign = value.startsWith("-") ? "" : "+";
  const text = f.decimal(value, 1);
  return f.locale === "de" ? `${sign}${text} %` : `${sign}${text}%`;
}

/** The money-weighted percent beside a euro gain, in the gain's tone; nothing while the server
 * has none (the panel says why). */
export function WeightedChip({
  percent,
  noPercent,
  lossTone = "down",
}: {
  percent: string | null | undefined;
  noPercent?: string | null;
  lossTone?: "down" | "warn";
}) {
  const f = useFormat();
  const t = useT(assets);
  // §7.16 (a) pass_through: the money only passed through, so a percent would only mislead.
  if (percent == null && noPercent === "pass_through") return <Chip nb>{t.weightedPassThroughChip}</Chip>;
  if (percent == null) return null;
  return <Chip tone={isNegative(percent) ? lossTone : "up"}>{weightedText(f, percent)}</Chip>;
}

/** The panel's §7.16 (a) step: the gain ÷ „Im Schnitt angelegt“ = „Gewinn in Prozent“ and its
 * note; without a percent, the server's reason in one sentence. Used by the ETF and Krypto
 * performance panels, the „Eure Anlagen“ panel and the property's „Geld zurück“ panel. */
export function WeightedCalc({
  gainLabel,
  gain,
  average,
  percent,
  noPercent,
}: {
  gainLabel: string;
  gain: string | null | undefined;
  average: string | null | undefined;
  percent: string | null | undefined;
  noPercent: string | null | undefined;
}) {
  const t = useT(assets);
  const f = useFormat();
  const kf = useKitFormat();
  if (gain == null) return null;
  if (average != null && percent != null) {
    const lines: CalcLine[] = [
      { key: "w-gain", op: "carry", label: gainLabel, value: kf.signedEuro(gain) },
      { key: "w-avg", op: "÷", label: t.weightedRow, value: kf.euro(average) },
      { key: "w-pct", op: "=", label: t.weightedResult, value: weightedText(f, percent) },
    ];
    return (
      <>
        <Calc lines={lines} label={t.weightedResult} />
        <p className="k-note">{t.weightedNote}</p>
      </>
    );
  }
  const why =
    noPercent === "not_invested"
      ? t.weightedNotInvested
      : noPercent === "pass_through"
        ? t.weightedPassThrough
        : noPercent === "out_of_range"
        ? t.weightedOutOfRange
        : noPercent === "tax_open"
          ? t.weightedTaxOpen
          : null;
  return why ? <p className="k-note">{why}</p> : null;
}

/** On a portfolio card without a yearly return: why there is none yet („Jahresrendite ab einem
 * Jahr Verlauf“, Krypto's words) while the gain is known (§7.16 (d)); nothing otherwise. */
export function NoRateChip({ figures }: { figures: PortfolioFigures }) {
  const t = useT(assets);
  if (figures.yearly_return != null || figures.gain_eur == null) return null;
  const reason = noRateText(t, figures);
  return reason ? <Chip nb>{reason}</Chip> : null;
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
  plan,
  paidLink,
  tone,
  lead = "gain",
}: {
  title: string;
  icon: string;
  figures: PortfolioFigures;
  portfolios: PortfolioPerformance[];
  link: CardLink;
  /** The top edge; else the gain's colour (33g frame 1). Krypto draws its kind's (33i frame 1). */
  tone?: Tone;
  /** The kind's Plan row (`etf_plan` / `crypto_plan`); none: no row. */
  plan?: KindPlan | null;
  /** Where „Eingezahlt · N Monate“ leads: the tab's PaidInPanel. */
  paidLink?: CardLink;
  /** „gain“: the gain and the yearly return side by side, their chips under them (33g frame 1);
   *  „rate“: one big yearly return with the gain as its chip (33i frame 1, Krypto). */
  lead?: "gain" | "rate";
}) {
  const t = useT(assets);
  const e = useT(etfText);
  const f = useFormat();
  const kf = useKitFormat();
  const gain = figures.gain_eur;
  const reason = noRateText(t, figures);
  return (
    <Card variant="top" tone={tone ?? gainTone(figures)} label={title}>
      <PerformanceAnchor />
      <CardHead icon={icon} link={link}>
        {title}
      </CardHead>
      {lead === "rate" ? (
        <>
          <span className="k-big">
            {figures.yearly_return != null
              ? `${percentOne(f, figures.yearly_return)} ${e.perYear}`
              : gain != null
                ? `${kf.signedEuro(gain)} ${e.sinceStart}`
                : e.open}
          </span>
          {gain != null && (figures.yearly_return != null || figures.money_weighted_percent != null) ? (
            <span className="k-chips">
              {figures.yearly_return != null ? <Chip tone={isNegative(gain) ? "down" : "up"}>{`${kf.signedEuro(gain)} ${e.sinceStart}`}</Chip> : null}
              <WeightedChip percent={figures.money_weighted_percent} noPercent={figures.no_percent} />
            </span>
          ) : null}
        </>
      ) : (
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
      )}
      {lead === "gain" && gain != null ? (
        <span className="k-chips">
          {/* §7.16 (c): the money-weighted percent replaces the simple gain ratio on the card. */}
          <WeightedChip percent={figures.money_weighted_percent} noPercent={figures.no_percent} />
          {figures.start ? <Chip nb>{e.sinceChip(f.date(figures.start))}</Chip> : null}
        </span>
      ) : null}
      {reason ? <span className="k-one">{reason}</span> : null}
      {plan ? <PlanRow plan={plan} /> : null}
      {plan && hasPaidPlan(plan) ? (
        <PaidRow plan={plan} link={paidLink} />
      ) : figures.paid_in_eur != null ? (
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
          {/* §7.16 (a): the gain over the average money invested, the card's percent. */}
          <WeightedCalc
            gainLabel={e.gainRow}
            gain={gain}
            average={figures.average_invested_eur}
            percent={figures.money_weighted_percent}
            noPercent={figures.no_percent}
          />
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
  plan,
  paidLink,
  tone,
}: {
  figures: PortfolioFigures;
  portfolios: PortfolioPerformance[];
  eyebrow: string;
  note?: ReactNode;
  /** The head's edge, as the card's (Krypto: its kind's, 33i frame 6); else the gain's colour. */
  tone?: Tone;
  /** The kind's plan: step 3 „Gegen euren Plan“ (33g frame 6, 33i frame 6). */
  plan?: KindPlan | null;
  /** Step 3's „Eingezahlt“ row opens the PaidInPanel through it. */
  paidLink?: CardLink;
}) {
  const e = useT(etfText);
  const f = useFormat();
  const number = figures.yearly_return != null ? `${percentOne(f, figures.yearly_return)} ${e.perYear}` : e.open;
  const first = figures.gain_eur != null || figures.paid_in_eur != null ? 1 : 0;
  const steps = first + (figures.gain_eur != null ? 1 : 0);
  return (
    <>
      <PanelHead eyebrow={eyebrow} number={number} tone={tone ?? gainTone(figures)} />
      <PanelBody>
        <PerformanceSteps figures={figures} portfolios={portfolios} note={note} />
        {plan ? <PlanStep plan={plan} number={steps + 1} link={paidLink} /> : null}
      </PanelBody>
    </>
  );
}

// --- The Plan row (rules/kind_plan.py) -------------------------------------------------------

export type KindPlan = components["schemas"]["KindPlan"];
type KindPlanMonth = components["schemas"]["KindPlanMonth"];

/** The id the performance card carries, so Übersicht's Plan row can open the tab at it (33f
 * frame 6: „Tapping the line … opens the Krypto tab at its performance card“). */
export const PERFORMANCE_ANCHOR = "wertentwicklung";

/** An empty anchor at the top of the performance card; when the page was opened with its hash,
 * it scrolls the card into view once the tab's data has loaded. */
function PerformanceAnchor() {
  useEffect(() => {
    if (window.location.hash === `#${PERFORMANCE_ANCHOR}`) {
      document.getElementById(PERFORMANCE_ANCHOR)?.scrollIntoView({ block: "start" });
    }
  }, []);
  return <span id={PERFORMANCE_ANCHOR} className="perf-anchor" aria-hidden="true" />;
}

/** Whether the plan asks money of this kind and has a closed month to show. */
export function hasPaidPlan(plan: KindPlan): boolean {
  return plan.monthly != null && (plan.months ?? []).length > 0;
}

/** The word as a chip: „auf Kurs“ green, „dahinter“ amber, and the word `open` grey as what it
 * is (§7.24 (b) 6, D360): „noch zu früh“, or „keine Annahme“ without a typed return. */
export function PlanWordChip({ plan }: { plan: KindPlan }) {
  const p = useT(kindPlanText);
  if (plan.word === "on_track") return <Chip tone="up">{p.onTrack}</Chip>;
  if (plan.word === "behind") return <Chip tone="warn">{p.behind}</Chip>;
  return <Chip neutral>{plan.rate == null ? p.openNoRate : p.openEarly}</Chip>;
}

/** The plan's figure on the tab's card: the rate typed („7 % im Jahr“), as a grey chip. */
function PlanRow({ plan }: { plan: KindPlan }) {
  const p = useT(kindPlanText);
  const f = useFormat();
  const kf = useKitFormat();
  // §7.19 (b) 6, D338 (Luis's test, 5 Dec 2026: „the performance against the plan shows still
  // open“): „offen“ says why, no month closed since the plan was adopted, or no yearly return yet
  const why =
    plan.word !== "open"
      ? null
      : plan.first_month && (plan.months ?? []).length === 0
        ? p.openFrom(`${kf.shortMonth(plan.first_month)} ${plan.first_month.slice(0, 4)}`)
        : plan.yearly_return == null
          ? p.openNoReturn
          : null;
  return (
    <span className="plan-row">
      <span className="plan-label">{p.plan}</span>
      <PlanWordChip plan={plan} />
      {plan.rate != null ? <Chip nb>{p.perYear(f.percent(plan.rate))}</Chip> : null}
      {why ? <span className="plan-text" data-testid="plan-open-why">{why}</span> : null}
    </span>
  );
}

/** Übersicht's Plan row (33f frame 1): the word, then „8,1 % statt 7 % im Jahr“ („Gewinn noch
 * offen“ while the return is unknown, frame 3), the whole row a link to the tab's performance
 * card. */
export function PlanLinkRow({ plan, href, label, figures }: { plan: KindPlan; href: string; label: string; figures?: PortfolioFigures }) {
  const p = useT(kindPlanText);
  const t = useT(assets);
  const f = useFormat();
  // 33f frame 3: while the gain is unknown the row says so („Gewinn noch offen“); with the gain
  // known and less than a year of history, why there is no yearly return yet (§7.16 (d)).
  const why = figures && figures.gain_eur != null ? noRateText(t, figures) : null;
  const text =
    plan.yearly_return == null
      ? (why ?? p.gainOpen)
      : plan.rate == null
        ? null
        : p.instead(percentOne(f, plan.yearly_return), f.percent(plan.rate));
  return (
    <Link href={href} className="plan-link" aria-label={label} data-back="none">
      <span className="plan-row">
        <span className="plan-label">{p.plan}</span>
        <PlanWordChip plan={plan} />
        {text ? <span className="plan-text">{text}</span> : null}
      </span>
      <span className="plan-arrow" aria-hidden="true">
        ›
      </span>
    </Link>
  );
}

/** „Okt. fehlt“, „Aug. und Okt. fehlen“, „3 Monate fehlen“, or „vollständig“ (33f frame 6c). */
export function paidState(p: Translation<(typeof kindPlanText)["de"]>, shortMonth: (m: string) => string, plan: KindPlan): string {
  const missing = plan.missing ?? [];
  if (plan.complete !== false || missing.length === 0) return p.complete;
  if (missing.length === 1) return p.missingOne(shortMonth(missing[0] ?? ""));
  if (missing.length === 2) return p.missingTwo(shortMonth(missing[0] ?? ""), shortMonth(missing[1] ?? ""));
  return p.missingMany(missing.length);
}

/** „Eingezahlt · 6 Monate ›“ with „vollständig“ or „Okt. fehlt · Plan 1.800 €“ (33g frame 1, 33i
 * frame 1): the window's paid-in sum, opening the PaidInPanel. */
function PaidRow({ plan, link }: { plan: KindPlan; link?: CardLink }) {
  const p = useT(kindPlanText);
  const kf = useKitFormat();
  const n = (plan.months ?? []).length;
  const state = paidState(p, kf.shortMonth, plan);
  const sub = plan.complete === false && plan.planned != null ? p.withPlan(state, kf.euro(plan.planned)) : state;
  const figure = plan.paid != null ? kf.euro(plan.paid) : undefined;
  return (
    <RowList>
      {link ? <LinkRow link={link} label={p.paidRow(n)} sub={sub} figure={figure} /> : <FigureRow label={p.paidRow(n)} sub={sub} figure={figure} />}
    </RowList>
  );
}

/** The performance panel's step „Gegen euren Plan“ (33g frame 6, 33i frame 6): the return against
 * the rate typed, and what was paid in against the plan. */
function PlanStep({ plan, number, link }: { plan: KindPlan; number: number; link?: CardLink }) {
  const p = useT(kindPlanText);
  const f = useFormat();
  const kf = useKitFormat();
  const n = (plan.months ?? []).length;
  const versus = plan.rate_met == null ? undefined : plan.rate_met ? p.above : p.below;
  return (
    <PanelStep title={`${number} · ${p.stepPlan}`} aside={<PlanWordChip plan={plan} />}>
      <RowList>
        <FigureRow
          label={p.returnRow}
          sub={plan.rate != null ? p.planRate(f.percent(plan.rate)) : p.noRate}
          figure={plan.yearly_return != null ? percentOne(f, plan.yearly_return) : p.open}
          figureSub={versus}
        />
        {hasPaidPlan(plan) ? (
          link ? (
            <LinkRow
              link={link}
              label={p.paidIn}
              sub={p.monthsPlan(n, kf.euro(plan.planned))}
              figure={plan.paid != null ? kf.euro(plan.paid) : undefined}
              figureSub={paidState(p, kf.shortMonth, plan)}
            />
          ) : (
            <FigureRow
              label={p.paidIn}
              sub={p.monthsPlan(n, kf.euro(plan.planned))}
              figure={plan.paid != null ? kf.euro(plan.paid) : undefined}
              figureSub={paidState(p, kf.shortMonth, plan)}
            />
          )
        ) : null}
      </RowList>
    </PanelStep>
  );
}

/** „Eingezahlt, letzte N Monate“ (33g frame 6b, 33i frame 6b, 33f frames 10c, 10d): step 1 the
 * plan of the window and the months above and below it, ending on the card's figure; step 2 the
 * months (or, with three or more missing, what is missing); step 3 the long view since the plan's
 * first month once it is longer than the window. Every euro is the server's; a „=“ row only
 * where its parts add up. */
/** The paid-in panel's title, „Eingezahlt, letzte 12 Monate“, for its DetailPanel. */
export function usePaidInTitle(plan: KindPlan | null | undefined): string {
  const p = useT(kindPlanText);
  return p.title((plan?.months ?? []).length);
}

export function PaidInPanel({ plan, kind }: { plan: KindPlan; kind: string }) {
  const p = useT(kindPlanText);
  const f = useFormat();
  const kf = useKitFormat();
  const months = plan.months ?? [];
  const n = months.length;
  // „Okt. 2029“, „1. Mai 2026“ (33f frames 10c, 10d)
  const monthName = (m: KindPlanMonth) => `${kf.shortMonth(m.month)} ${m.month.slice(0, 4)}`;
  const longDay = (day: string) => `${kf.shortDay(day)} ${day.slice(0, 4)}`;
  const over = months.filter((m) => !isNegative(m.difference) && !isZeroMoney(m.difference));
  const under = months.filter((m) => isNegative(m.difference));
  const perMonth = months[0]?.planned ?? "0.00";
  const lines: CalcLine[] = [{ key: "planned", op: "", label: p.planned(n, kf.euro(perMonth)), value: kf.euro(plan.planned) }];
  const parts: (string | null | undefined)[] = [plan.planned];
  if (over.length > 0) {
    const [only] = over;
    lines.push({
      key: "over",
      op: "+",
      label: over.length === 1 && only ? p.moreIn(monthName(only)) : p.monthsMore(over.length),
      value: kf.euro(over.length === 1 && only ? only.difference : plan.over),
    });
    parts.push(over.length === 1 && only ? only.difference : plan.over);
  }
  if (under.length > 0) {
    const [only] = under;
    const label =
      under.length === 1 && only
        ? isZeroMoney(only.paid)
          ? p.missingOne(monthName(only))
          : p.tooLittle(monthName(only))
        : under.every((m) => isZeroMoney(m.paid))
          ? p.missingMany(under.length)
          : p.monthsShort(under.length);
    const value = under.length === 1 && only ? negate(only.difference) : (plan.under ?? "0.00");
    lines.push({ key: "under", op: "−", label, value: kf.euro(value) });
    parts.push(negate(value));
  }
  if (plan.paid != null && sumsTo(parts, plan.paid)) lines.push({ key: "paid", op: "=", label: p.paidIn, value: kf.euro(plan.paid) });
  const manyMissing = under.length >= 3;
  const newestFirst = [...months].reverse();
  const flagged = (m: KindPlanMonth) => !isZeroMoney(m.difference);
  const { shown, folded } = foldRows(newestFirst, flagged);
  const monthRow = (m: KindPlanMonth) => (
    <FigureRow
      key={m.month}
      label={monthName(m)}
      figure={kf.euro(m.paid)}
      figureSub={isZeroMoney(m.difference) ? undefined : kf.signedEuro(m.difference)}
    />
  );
  // §7.27 (b), D379 (33f frame 10c): the long view split at each plan change, the server's parts
  const planParts = plan.parts ?? [];
  const earlierParts = planParts.filter((part) => part.since !== plan.since).length;
  const notes = [
    { text: plan.since ? p.noteStart(longDay(plan.since)) : "" },
    ...(planParts.length > 0 ? [{ text: p.noteParts }] : []),
    ...(plan.first_month && plan.since && plan.first_month !== plan.since.slice(0, 7) ? [{ text: p.noteFirstMonth(`${kf.shortMonth(plan.first_month)} ${plan.first_month.slice(0, 4)}`) }] : []),
    ...(plan.complete && under.length > 0 ? [{ text: p.noteMadeUp }] : []),
    ...(plan.complete === false ? [{ text: p.notePayLater }] : []),
    ...(plan.share != null && plan.monthly != null ? [{ text: p.noteSplit(f.percent((Number(plan.share) / 100).toFixed(3)), kf.euro(plan.monthly)) }] : []),
  ].filter((note) => note.text !== "");
  return (
    <>
      <PanelHead eyebrow={p.eyebrow(kind)} number={kf.euro(plan.paid)} tone={plan.complete === false ? "warn" : "up"} />
      <PanelBody>
        <PanelStep title={`1 · ${p.stepLast(n)}`}>
          <Calc lines={lines} label={p.stepLast(n)} />
        </PanelStep>
        {manyMissing ? (
          <PanelStep title={`2 · ${p.stepMissing}`}>
            <RowList>
              {under.map((m) => (
                <FigureRow key={m.month} label={monthName(m)} figure={kf.euro(negate(m.difference))} />
              ))}
            </RowList>
          </PanelStep>
        ) : (
          <PanelStep title={`2 · ${p.stepMonths}`}>
            <Fold openLabel={p.older(folded.length)} closeLabel={p.less} more={folded.length > 0 ? <RowList>{folded.map(monthRow)}</RowList> : undefined}>
              <RowList>{shown.map(monthRow)}</RowList>
            </Fold>
          </PanelStep>
        )}
        {planParts.length > 0 && plan.started ? (
          <PanelStep title={`3 · ${p.sinceStart(longDay(plan.started))}`}>
            <RowList>
              {planParts.map((part, n) => {
                // the next plan's day: the next part's, else the plan in force's when this part
                // is an earlier one (the plan in force may count no closed month yet)
                const next = planParts[n + 1]?.since ?? (part.since !== plan.since ? plan.since : null);
                const label = !next
                  ? p.sinceDay(longDay(part.since))
                  : earlierParts === 1
                    ? p.untilChange
                    : p.untilDay(longDay(next));
                return (
                  <FigureRow
                    key={part.since}
                    label={label}
                    sub={p.monthsTimes(part.months, kf.euro(part.monthly))}
                    figure={p.ofPlanned(kf.euro(part.paid), kf.euro(part.planned))}
                  />
                );
              })}
              <FigureRow label={p.together} figure={p.ofPlanned(kf.euro(plan.total_paid), kf.euro(plan.total_planned))} />
            </RowList>
          </PanelStep>
        ) : plan.total_months != null && plan.since ? (
          <PanelStep title={`3 · ${p.sinceStart(longDay(plan.since))}`}>
            <RowList>
              <FigureRow
                label={p.together}
                sub={p.monthsTimes(plan.total_months, kf.euro(perMonth))}
                figure={p.ofPlanned(kf.euro(plan.total_paid), kf.euro(plan.total_planned))}
              />
            </RowList>
          </PanelStep>
        ) : null}
        <Footnotes notes={notes} />
      </PanelBody>
    </>
  );
}

function isZeroMoney(value: string | null | undefined): boolean {
  return value == null || /^-?0+(\.0+)?$/.test(value);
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
