// Notwendiges and Wünsche against the fixed budget (phase 10 §7.15 (g); mockup 33a v16 frames
// 6, 7, 10, 20): „Feste Zahlungen“ with each fixed payment, its interval and price change, the
// ended ones folded under „Beendet (N)“ with „Doch nicht beendet“; „Variabel“, the rest; the
// month's categories as bars against their budget amounts; „Budget gegen Ziel“. Every euro figure
// is the server's (GET /household-budget's `fixed`, `fixed_now_shown`, `fixed_shown`, `variable_shown`, `fixed_rest`; GET
// /household-budget/fixed's `judgement`, `checks`); nothing here adds money (D269). The answers on
// a fixed payment are the recurring card's (D296): POST /household/recurring-marks.
//
// §7.18 (f) 3, D335 (frames 11, 12): a series the AI recognised (GET /household/recurring's
// `source: "ai"`, matched to the Budget's row by its oldest payment) reads „KI: Abo“ and „erst N
// Zahlung(en)“, never folds, and opens its own panel (AiSubscriptionPanel) with the AI's reason,
// its debits and „Kein Abo“ (`hidden`); a hidden AI series sits under „Kein Abo (N)“ with „Doch ein
// Abo“ (`shown`), a hidden series of the code under „Beendet (N)“ as before.
"use client";

import { useRef, useState } from "react";

import type { components } from "@/api/types";
import { toCents } from "@/components/cashflow";
import type { DetailLinkProps } from "@/components/DetailPanel";
import { groupLabel, groupTone, letter, negative } from "@/components/householdMonthCards";
import { loadRecurring, postSeriesMark, seriesId } from "@/components/householdRecurring";
import {
  BigFigure,
  Button,
  Buttons,
  Card,
  CardHead,
  CategoryBar,
  CategoryRow,
  Chip,
  FigureRow,
  Fold,
  OneLine,
  PanelBody,
  PanelHead,
  PanelNote,
  PaymentRow,
  RowList,
  type Tone,
  useKitFormat,
} from "@/components/kit";
import { usePlanFormat } from "@/components/planFormat";
import { useLoad } from "@/components/useLoad";
import { useFormat, useT } from "@/i18n";
import { fixedBudget } from "@/i18n/fixedBudget";
import { monthText } from "@/i18n/householdMonth";
import { monthBudget } from "@/i18n/monthBudget";
import { recurring as recurringText } from "@/i18n/recurring";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { PayeeNameCard } from "./payeeName";

type BudgetLine = components["schemas"]["BudgetLine"];
type BudgetFixedPayment = components["schemas"]["BudgetFixedPayment"];
type BudgetNamedFixed = components["schemas"]["BudgetNamedFixed"];
type BudgetJudgement = components["schemas"]["BudgetJudgement"];
type BudgetCheck = components["schemas"]["BudgetCheck"];
type RecurringSeries = components["schemas"]["RecurringSeries"];

const FOLD_AFTER = 5;
/** §7.56 1 (D662, frame 17.1): each of the class panel's three cards shows its three biggest rows. */
const SHOWN = 3;

function intervalWord(t: (typeof recurringText)["de"], interval: string): string {
  return interval === "monthly" ? t.monthly : interval === "quarterly" ? t.quarterly : t.yearly;
}

/** The panel id of a fixed payment's own panel under `#d-budget-<id>` (frames 8, 9, 11). */
export const ABO_PREFIX = "abo-";

/** The recurring read's series of a Budget row: the same oldest payment (BudgetFixedPayment.key). */
function seriesOf(series: readonly RecurringSeries[] | undefined, key: string): RecurringSeries | undefined {
  return (series ?? []).find((s) => seriesId(s) === key);
}

/** „Feste Zahlungen“ of one class (frames 6, 7, 10, 12). */
export function FixedPaymentsCard({
  line,
  tone,
  inBudget,
  onChanged,
  link,
  span = "",
}: {
  line: BudgetLine;
  tone: Tone;
  /** A saved budget applies: „fest im Budget“. */
  inBudget: boolean;
  onChanged: () => void;
  /** Opens a fixed payment's own panel (frames 8, 9, 11) under its `ABO_PREFIX` id. */
  link?: (id: string) => DetailLinkProps;
  /** The window's months („Jan.–Nov.“) for the mean's chip (§7.51 1). */
  span?: string;
}) {
  const t = useT(fixedBudget);
  const r = useT(recurringText);
  const mb = useT(monthBudget);
  const f = useFormat();
  const recurring = useLoad(loadRecurring);
  const [shownNow, setShownNow] = useState<ReadonlySet<string>>(new Set());
  const [busy, setBusy] = useState<string | null>(null);
  const inFlight = useRef(false);
  const [error, setError] = useState<unknown>(null);
  if (line.fixed == null || line.fixed_monthly == null) return null;
  const rows = line.fixed;
  const asked = rows.filter((row) => row.state === "maybe_ended").length;
  const codes = new Set<string>((line.codes ?? []).map((code) => code.category));
  const hiddenHere = (recurring.data?.hidden ?? []).filter(
    (s) => codes.has(s.lines?.[0]?.category ?? "") && !shownNow.has(seriesId(s)),
  );
  // a hidden series of the code ended („Beendet“); a hidden AI series was „Kein Abo“ (frame 12),
  // and so was a series of the code answered „Kein Abo“ (§7.29 (b), D391: `not_subscription`)
  const ended = hiddenHere.filter((s) => s.source !== "ai" && !s.not_subscription);
  const notSubscriptions = hiddenHere.filter((s) => s.source === "ai" || s.not_subscription);

  async function notEnded(series: RecurringSeries) {
    if (inFlight.current) return;
    inFlight.current = true;
    const id = seriesId(series);
    setBusy(id);
    setError(null);
    setShownNow((now) => new Set(now).add(id));
    try {
      await postSeriesMark(series, "shown");
      recurring.reload();
      onChanged();
    } catch (caught) {
      setShownNow((now) => {
        const next = new Set(now);
        next.delete(id);
        return next;
      });
      setError(caught);
    } finally {
      inFlight.current = false;
      setBusy(null);
    }
  }

  // §7.55 3, D660: one row per name (`fixed_named`, served with its sums and order); before the
  // names were served, one row per payment.
  const named: BudgetNamedFixed[] =
    line.fixed_named ??
    rows.map((p) => ({ name: p.name || p.label, name_source: p.name_source ?? null, keys: [p.key], monthly: p.monthly, mean: p.mean }));
  const byKey = new Map(rows.map((p) => [p.key, p]));
  const row = (entry: BudgetNamedFixed) => {
    const payment = byKey.get(entry.keys[0] ?? "");
    if (payment === undefined) return null;
    const ai = seriesOf(recurring.data?.series, payment.key);
    const extras = entry.keys.length > 1 ? ` · ${t.extras(entry.keys.length - 1)}` : "";
    // frame 17.1: the AI's name until a person confirms it („KI-Name“); a payee with no name yet
    // shows its bank text with „Name?“
    const nameChip =
      entry.name_source === "ai" ? (
        <Chip nb>{t.aiNameChip}</Chip>
      ) : entry.name_source == null && payment.name == null ? (
        <Chip tone="warn">{t.noNameChip}</Chip>
      ) : null;
    if (ai?.source === "ai") {
      // frame 7: „erst 1 Zahlung“ and „KI: Abo“, the AI's reason in its panel (frame 11)
      return (
        <CategoryRow
          key={payment.key}
          icon={letter(entry.name)}
          tone={tone}
          label={entry.name}
          sub={
            <>
              {nameChip} {t.firstPayments(ai.payments)}
              {extras} <Chip nb>{t.aiSubscription}</Chip>
            </>
          }
          figure={f.money(entry.monthly)}
          link={link?.(`${ABO_PREFIX}${payment.key}`)}
        />
      );
    }
    const change =
      payment.change != null && payment.since != null && toCents(payment.change) !== 0n
        ? negative(payment.change)
          ? r.changeDown(f.money(payment.change.replace(/^-/, "")), f.month(payment.since))
          : r.changeUp(f.money(payment.change), f.month(payment.since))
        : null;
    const words = `${intervalWord(r, payment.interval)}${change ? ` · ${change}` : ""}${extras}`;
    return (
      <CategoryRow
        key={payment.key}
        icon={letter(entry.name)}
        tone={tone}
        label={entry.name}
        sub={
          nameChip ? (
            <>
              {nameChip} {words}
            </>
          ) : (
            words
          )
        }
        chip={payment.state === "maybe_ended" ? <Chip tone="warn">{t.maybeEnded}</Chip> : undefined}
        figure={f.money(entry.monthly)}
        link={link?.(`${ABO_PREFIX}${payment.key}`)}
      />
    );
  };
  // §7.56 1 (D662, frame 17.1): the three biggest rows, flagged or not (this card no longer keeps
  // README rule 10's „a flagged row never folds“); the rest behind „Alle N Zahlungen ▾“, and the
  // folded rows whose AI name is not confirmed counted in a chip on the card.
  const visible = named.slice(0, SHOWN).map(row);
  const foldedRows = named.slice(SHOWN);
  const folded = foldedRows.map(row);
  const foldedAi = foldedRows.filter((entry) => entry.name_source === "ai").length;
  const undoRow = (s: RecurringSeries, label: string, aria: string) => {
    const title = s.name || s.label;
    return (
      <CategoryRow
        key={seriesId(s)}
        icon={letter(title)}
        tone="muted"
        label={title}
        sub={
          <button
            type="button"
            className="k-btn k-sec fixed-line-undo"
            disabled={busy === seriesId(s)}
            aria-label={aria}
            onClick={() => void notEnded(s)}
          >
            {label}
          </button>
        }
        figure={f.money(s.last_amount)}
      />
    );
  };
  const endedRows = ended.map((s) => undoRow(s, t.notEnded, mb.showAria(s.name || s.label)));
  const notSubscriptionRows = notSubscriptions.map((s) => undoRow(s, t.isSubscription, t.isSubscriptionAria(s.name || s.label)));
  return (
    <Card variant="top" tone="muted" label={t.fixedTitle}>
      <CardHead icon="↻">{t.fixedTitle}</CardHead>
      {/* §7.51 1 (D651): what the rows cost a month now, their sum served (`fixed_now_shown`);
          the window's mean (`fixed_shown`, the budget's own figure) as one chip beside it */}
      <BigFigure>
        <span data-testid="fixed-total">{f.money(line.fixed_now_shown ?? line.fixed_shown ?? line.fixed_monthly)}</span>
      </BigFigure>
      <span className="k-chips">
        {line.fixed_shown != null ? (
          <Chip nb>
            <span data-testid="fixed-mean">{t.fixedMean(span, f.money(line.fixed_shown))}</span>
          </Chip>
        ) : null}
        <Chip nb>{t.payments(rows.length)}</Chip>
        {foldedAi > 0 ? <Chip tone="up">{t.aiNames(foldedAi)}</Chip> : null}
        {asked > 0 ? <Chip tone="warn">{t.toCheck(asked)}</Chip> : null}
        {inBudget ? <Chip nb>{t.fixedInBudget}</Chip> : null}
      </span>
      {error != null ? <ErrorNotice error={error} /> : null}
      {named.length === 0 ? (
        <OneLine>{mb.fixedNone}</OneLine>
      ) : folded.length > 0 ? (
        <Fold openLabel={t.allPaymentsFold(named.length)} closeLabel={t.fewer} more={folded}>
          {visible}
        </Fold>
      ) : (
        visible
      )}
      {endedRows.length > 0 ? (
        <details className="k-fold">
          <summary className="k-fold-toggle">
            <span className="k-fold-o">{t.endedFold(endedRows.length)} ▾</span>
            <span className="k-fold-c">{t.endedFold(endedRows.length)} ▴</span>
          </summary>
          {endedRows}
        </details>
      ) : null}
      {notSubscriptionRows.length > 0 ? (
        <details className="k-fold" data-testid="not-subscriptions">
          <summary className="k-fold-toggle">
            <span className="k-fold-o">{t.notSubscriptionFold(notSubscriptionRows.length)} ▾</span>
            <span className="k-fold-c">{t.notSubscriptionFold(notSubscriptionRows.length)} ▴</span>
          </summary>
          {notSubscriptionRows}
        </details>
      ) : null}
    </Card>
  );
}

/** Frame 11: a fixed payment the AI recognised as an Abo, in its own panel: the monthly amount
 * with „erst N Zahlung(en)“ and „KI: Abo“, the AI's one-line reason, its debits and „Kein Abo“
 * (`hidden` on its key and interval, then back to the class's panel). „Abo beendet“ of the
 * mockup is not offered: an ended Abo and „Kein Abo“ are the same stored answer, so an ended AI
 * series would read „Kein Abo“; an AI series the household stops paying leaves the list by itself
 * after three missed intervals (D296). */
export function AiSubscriptionPanel({
  row,
  className,
  tone,
  extras = [],
  onDone,
  onChanged,
}: {
  tone: Tone;
  /** §7.55 3 (frame 17.5): the other payments shown under the same name. */
  extras?: BudgetFixedPayment[];
  /** The Budget's row (its `monthly` the server's figure); its series read by its key. */
  row: BudgetFixedPayment;
  /** „Notwendiges“ or „Wünsche“: the class whose panel it opened from. */
  className: string;
  onDone: () => void;
  onChanged: () => void;
}) {
  const t = useT(fixedBudget);
  const f = useFormat();
  const kf = useKitFormat();
  const recurring = useLoad(loadRecurring);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  if (recurring.error != null) return <ErrorNotice error={recurring.error} />;
  if (recurring.data === undefined) return <OneLine>…</OneLine>;
  const series = seriesOf(recurring.data.series, row.key);
  if (series === undefined || series.source !== "ai") return <OneLine>{t.aiGone}</OneLine>;
  const found = series;
  async function notSubscription() {
    setBusy(true);
    setError(null);
    try {
      await postSeriesMark(found, "hidden");
      onChanged();
      onDone();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }
  const lines = [...(found.lines ?? [])].sort((a, z) => (a.booked_on < z.booked_on ? 1 : a.booked_on > z.booked_on ? -1 : 0));
  return (
    <>
      <PanelHead
        eyebrow={t.fixedEyebrow(className)}
        icon={letter(row.name || found.name || found.label)}
        tone={tone}
        label={t.inMonth}
        number={f.money(row.monthly)}
        chips={
          <>
            <Chip nb>{t.firstPayments(found.payments)}</Chip>
            <Chip nb>{t.aiSubscription}</Chip>
          </>
        }
      />
      <PanelBody>
        <PayeeNameCard
          name={row.name ?? found.name}
          source={row.name_source ?? found.name_source}
          bankText={found.label}
          target={{ key: found.key }}
          onSaved={() => {
            recurring.reload();
            onChanged();
          }}
        />
        <Card variant="top" tone="muted" label={t.aiRecognised}>
          <CardHead icon="↻">{t.aiRecognised}</CardHead>
          <OneLine>{found.reason || t.aiNoReason}</OneLine>
        </Card>
        <Card label={t.lastDebits}>
          <CardHead>{t.lastDebits}</CardHead>
          {lines.map((l) => (
            <PaymentRow
              key={l.allocation_id}
              day={kf.shortDay(l.booked_on)}
              label={t.debit}
              figure={f.money(l.amount.replace(/^-/, ""))}
            />
          ))}
        </Card>
        <ExtraPayments extras={extras} />
        {error != null ? <ErrorNotice error={error} /> : null}
        <Buttons>
          <Button secondary disabled={busy} onClick={() => void notSubscription()}>
            {t.notSubscription}
          </Button>
        </Buttons>
        <PanelNote>{t.notSubscriptionNote}</PanelNote>
      </PanelBody>
    </>
  );
}

/** „Weitere Zahlungen“ (§7.55 3, frame 17.5): the payments joined to this row by their name,
 * each with its bank text and monthly amount (the server's). */
function ExtraPayments({ extras }: { extras: BudgetFixedPayment[] }) {
  const t = useT(fixedBudget);
  const r = useT(recurringText);
  const f = useFormat();
  if (extras.length === 0) return null;
  return (
    <Card label={t.morePayments}>
      <CardHead>{t.morePayments}</CardHead>
      <RowList>
        {extras.map((extra) => (
          <FigureRow
            key={extra.key}
            label={extra.label}
            sub={intervalWord(r, extra.interval)}
            figure={f.money(extra.monthly)}
          />
        ))}
      </RowList>
    </Card>
  );
}

type SavedFixed = components["schemas"]["BudgetProposalFixed"];

/** "2026-05" → "2026-04": the month before (a label's month, never money). */
function monthBefore(month: string): string {
  const [y, m] = month.split("-").map(Number);
  if (!y || !m) return month;
  return m === 1 ? `${y - 1}-12` : `${y}-${String(m - 1).padStart(2, "0")}`;
}

/** Frames 8, 9 (phase 10 §7.27 (c), D380): a fixed payment the code found, in its own panel:
 * „Im Monat“ (the Budget's figure) with its rhythm and price change; for one that may have ended
 * „Läuft das noch?“ with „Ja, beendet“ (`hidden`) and „Läuft noch“ (`running`, §7.29 (b), D392:
 * stored, so the question comes back only at the next missed debit); „Als Abo gezählt“ (how it
 * comes, its payments); with a saved budget what it plans for it („Im Budget“, or cancelled by
 * the plan); „Letzte Abbuchungen“ (folded past five); „Preis“ from the server's `before` and last
 * amount; „Abo beendet“ (`hidden`) and „Kein Abo“ (`not_subscription`, §7.29 (b), D391). Reads
 * GET /household/recurring (shared with the card) and the saved budget the Monat page already
 * holds; every figure is the server's. */
export function FixedPaymentPanel({
  row,
  className,
  tone,
  saved,
  extras = [],
  onDone,
  onChanged,
}: {
  row: BudgetFixedPayment;
  /** §7.55 3 (frame 17.5): the other payments shown under the same name. */
  extras?: BudgetFixedPayment[];
  className: string;
  tone: Tone;
  /** The saved budget's line for this payment (GET /household-budget/fixed `saved.fixed`);
   * undefined without a saved budget, null when the saved budget does not hold it. */
  saved: SavedFixed | null | undefined;
  onDone: () => void;
  onChanged: () => void;
}) {
  const t = useT(fixedBudget);
  const r = useT(recurringText);
  const mb = useT(monthBudget);
  const f = useFormat();
  const kf = useKitFormat();
  const recurring = useLoad(loadRecurring);
  const [busy, setBusy] = useState(false);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<unknown>(null);
  if (recurring.error != null) return <ErrorNotice error={recurring.error} />;
  if (recurring.data === undefined) return <OneLine>…</OneLine>;
  const series = seriesOf(recurring.data.series, row.key);
  if (series === undefined) return <OneLine>{t.paymentGone}</OneLine>;
  const found = series;
  async function answer(given: "hidden" | "not_subscription" | "running") {
    setBusy(true);
    setError(null);
    try {
      await postSeriesMark(found, given);
      onChanged();
      if (given === "running") {
        setRunning(true); // stays open: the question is answered, the panel reads on
        recurring.reload();
      } else onDone();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(false);
    }
  }
  const asked = row.state === "maybe_ended" && !running;
  const change =
    row.change != null && row.since != null && toCents(row.change) !== 0n
      ? negative(row.change)
        ? r.changeDown(f.money(row.change.replace(/^-/, "")), f.month(row.since))
        : r.changeUp(f.money(row.change), f.month(row.since))
      : null;
  const lines = [...(found.lines ?? [])].sort((a, z) => (a.booked_on < z.booked_on ? 1 : a.booked_on > z.booked_on ? -1 : 0));
  const debit = (l: (typeof lines)[number]) => (
    <PaymentRow key={l.allocation_id} day={kf.shortDay(l.booked_on)} label={t.debit} figure={f.money(l.amount.replace(/^-/, ""))} />
  );
  const shown = lines.slice(0, FOLD_AFTER);
  const more = lines.slice(FOLD_AFTER);
  const comes = row.state === "maybe_ended" ? t.came(row.interval, found.payments) : t.comes(row.interval, found.payments);
  return (
    <>
      <PanelHead
        eyebrow={t.fixedEyebrow(className)}
        icon={letter(row.name || found.name || found.label)}
        tone={tone}
        label={t.inMonth}
        number={f.money(row.monthly)}
        chips={
          <>
            <Chip nb>{intervalWord(r, row.interval)}</Chip>
            {change ? <Chip nb>{change}</Chip> : null}
            {row.state === "maybe_ended" ? <Chip tone="warn">{t.maybeEnded}</Chip> : null}
          </>
        }
      />
      <PanelBody>
        <PayeeNameCard
          name={row.name ?? found.name}
          source={row.name_source ?? found.name_source}
          bankText={found.label}
          target={{ key: found.key }}
          onSaved={() => {
            recurring.reload();
            onChanged();
          }}
        />
        {asked ? (
          <Card variant="top" tone="warn" label={t.stillRunningAsk}>
            <CardHead icon="?">{t.stillRunningAsk}</CardHead>
            <OneLine>{mb.lastDebited(f.date(found.last_on))}</OneLine>
            <Buttons>
              <Button disabled={busy} onClick={() => void answer("hidden")}>
                {mb.yesEnded}
              </Button>
              <Button secondary disabled={busy} onClick={() => void answer("running")}>
                {t.stillRuns}
              </Button>
            </Buttons>
          </Card>
        ) : null}
        <Card variant="top" tone="muted" label={t.countedFixed}>
          <CardHead icon="↻">{t.countedFixed}</CardHead>
          <OneLine>{comes}</OneLine>
        </Card>
        {saved !== undefined ? (
          <Card label={t.inBudget}>
            <CardHead>{t.inBudget}</CardHead>
            <BigFigure>{saved == null ? "–" : saved.cancelled ? f.money("0.00") : f.money(saved.monthly)}</BigFigure>
            <OneLine>{saved == null ? t.notInBudget : saved.cancelled ? t.cancelledInBudget : t.fixedInBudget}</OneLine>
          </Card>
        ) : null}
        <Card label={t.lastDebits}>
          <CardHead>{t.lastDebits}</CardHead>
          {more.length > 0 ? (
            <Fold openLabel={t.allPaymentsFold(lines.length)} closeLabel={t.fewer} more={more.map(debit)}>
              {shown.map(debit)}
            </Fold>
          ) : (
            shown.map(debit)
          )}
        </Card>
        <ExtraPayments extras={extras} />
        {found.before != null && found.since != null ? (
          <Card label={t.price}>
            <CardHead>{t.price}</CardHead>
            <RowList>
              <FigureRow label={t.priceFrom(f.month(found.since))} figure={f.money(found.last_amount)} />
              <FigureRow label={t.priceUntil(f.month(monthBefore(found.since)))} figure={f.money(found.before)} />
            </RowList>
          </Card>
        ) : null}
        {error != null ? <ErrorNotice error={error} /> : null}
        {running ? <PanelNote>{t.stillRunsNoted}</PanelNote> : null}
        {asked ? null : (
          <div className="fixed-payment-foot">
            <Buttons>
              <Button secondary disabled={busy} onClick={() => void answer("hidden")}>
                {t.subscriptionEnded}
              </Button>
              <Button secondary disabled={busy} onClick={() => void answer("not_subscription")}>
                {t.notSubscription}
              </Button>
            </Buttons>
            <PanelNote>{t.subscriptionEndedNote}</PanelNote>
            <PanelNote>{t.notSubscriptionPanelNote}</PanelNote>
          </div>
        )}
      </PanelBody>
    </>
  );
}

/** „Variabel“ (§7.56 2, D662, frame 17.1): the class's spending that is no fixed payment, its
 * groups (each group's mean less its fixed payments' means, `variable_groups`, served) biggest
 * first, three shown and the rest behind „Alle N Gruppen ▾“; a group opens its payments of the
 * month on top (`link`, frame 17.2). */
export function VariableCard({ line, link }: { line: BudgetLine; link?: (group: string) => DetailLinkProps }) {
  const t = useT(fixedBudget);
  const f = useFormat();
  if (line.variable == null) return null;
  const groups = (line.variable_groups ?? []).filter((g) => toCents(g.monthly) !== 0n);
  const row = (g: (typeof groups)[number]) => {
    const label = groupLabel(g.group);
    return (
      <CategoryRow
        key={g.group}
        icon={letter(label)}
        tone={groupTone(g.group)}
        label={label}
        sub={t.perMonthMean}
        figure={f.money(g.monthly)}
        link={link?.(g.group)}
      />
    );
  };
  return (
    <Card variant="top" tone="muted" label={t.variableTitle}>
      <CardHead icon="~">{t.variableTitle}</CardHead>
      <BigFigure>{f.money(line.variable_shown ?? line.variable)}</BigFigure>
      {groups.length > 0 ? (
        <span className="k-chips">
          <Chip nb>{t.groups(groups.length)}</Chip>
        </span>
      ) : null}
      {groups.length > SHOWN ? (
        <Fold openLabel={t.allGroupsFold(groups.length)} closeLabel={t.fewer} more={groups.slice(SHOWN).map(row)}>
          {groups.slice(0, SHOWN).map(row)}
        </Fold>
      ) : (
        groups.map(row)
      )}
    </Card>
  );
}

/** „Diesen Monat gegen Budget“ (§7.56 3, D662, frame 17.1): a card of its own, every category of
 * the class against its budget amount, fixed and variable alike, the three biggest shown and the
 * rest behind „Alle N Kategorien ▾“; „N drüber“ counts the categories over their amount. */
export function JudgedCard({
  rows,
  label,
  link,
  tone,
}: {
  rows: BudgetJudgement[];
  label: (key: string) => string;
  link: (group: string) => DetailLinkProps;
  tone?: Tone;
}) {
  const t = useT(fixedBudget);
  const m = useT(monthText);
  const kf = useKitFormat();
  const sorted = [...rows].sort((a, z) => {
    const diff = toCents(z.spent) - toCents(a.spent);
    return diff > 0n ? 1 : diff < 0n ? -1 : 0;
  });
  const over = sorted.filter((j) => negative(j.left)).length;
  const bar = (j: BudgetJudgement) => {
    const isOver = negative(j.left);
    const fill = isOver ? 1 : toCents(j.budget) > 0n ? Number(j.spent) / Number(j.budget) : 0;
    return (
      <CategoryBar
        key={j.key}
        icon={letter(label(j.key))}
        label={label(j.key)}
        tone={groupTone(j.group)}
        fill={fill}
        over={isOver}
        figure={
          isOver ? (
            m.overBy(kf.euro(j.left.replace(/^-/, "")))
          ) : (
            <>
              {m.barLeftBefore}
              <b>{kf.euro(j.left)}</b>
              {m.barLeftAfter}
            </>
          )
        }
        link={link(`${j.budget_class ?? "need"}.${j.group}`)}
      />
    );
  };
  return (
    <Card variant="top" tone={tone ?? "muted"} label={t.thisMonthAgainstBudget}>
      <CardHead icon="%">{t.thisMonthAgainstBudget}</CardHead>
      <span className="k-chips">
        <Chip nb>{t.everything}</Chip>
        {over > 0 ? <Chip tone="warn">{t.overCount(over)}</Chip> : null}
      </span>
      <div>
        {sorted.length > SHOWN ? (
          <Fold openLabel={t.allCategoriesFold(sorted.length)} closeLabel={t.fewer} more={sorted.slice(SHOWN).map(bar)}>
            {sorted.slice(0, SHOWN).map(bar)}
          </Fold>
        ) : (
          sorted.map(bar)
        )}
      </div>
    </Card>
  );
}

/** „Budget gegen Ziel“: the class's share of the income against its target (D323, a check). */
export function GoalCheckCard({ check, income, upTo }: { check: BudgetCheck; income: string; upTo: boolean }) {
  const t = useT(fixedBudget);
  const kf = useKitFormat();
  const p = usePlanFormat();
  const green = check.mark.colour === "green";
  const points = Math.round(Math.abs(Number(check.mark.gap_points))).toString();
  return (
    <Card variant="top" tone={green ? "up" : "warn"} label={t.budgetVsGoal}>
      <CardHead icon="%">{t.budgetVsGoal}</CardHead>
      <BigFigure>{check.share != null ? p.wholePercent(check.share) : "–"}</BigFigure>
      <span className="k-chips">
        <Chip tone={green ? "up" : "warn"}>{green ? t.inGoal : t.pointsOver(points)}</Chip>
        <Chip nb>{t.ofIncomeGoal(kf.euro(check.monthly), kf.euro(income), upTo, p.percentValue(check.mark.target))}</Chip>
      </span>
    </Card>
  );
}
