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

type BudgetLine = components["schemas"]["BudgetLine"];
type BudgetFixedPayment = components["schemas"]["BudgetFixedPayment"];
type BudgetJudgement = components["schemas"]["BudgetJudgement"];
type BudgetCheck = components["schemas"]["BudgetCheck"];
type RecurringSeries = components["schemas"]["RecurringSeries"];

const FOLD_AFTER = 5;
/** Frame 6: four fixed payments, then „Alle 7 Zahlungen ▾“. */
const FIXED_SHOWN = 4;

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

  const row = (payment: BudgetFixedPayment) => {
    const ai = seriesOf(recurring.data?.series, payment.key);
    if (ai?.source === "ai") {
      // frame 7: „erst 1 Zahlung“ and „KI: Abo“, the AI's reason in its panel (frame 11)
      return (
        <CategoryRow
          key={payment.key}
          icon={letter(payment.label)}
          tone={tone}
          label={payment.label}
          sub={
            <>
              {t.firstPayments(ai.payments)} <Chip nb>{t.aiSubscription}</Chip>
            </>
          }
          figure={f.money(payment.monthly)}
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
    return (
      <CategoryRow
        key={payment.key}
        icon={letter(payment.label)}
        tone={tone}
        label={payment.label}
        sub={change ? `${intervalWord(r, payment.interval)} · ${change}` : intervalWord(r, payment.interval)}
        chip={payment.state === "maybe_ended" ? <Chip tone="warn">{t.maybeEnded}</Chip> : undefined}
        figure={f.money(payment.monthly)}
        link={link?.(`${ABO_PREFIX}${payment.key}`)}
      />
    );
  };
  // §7.18 (b), D330: the Abos & Verträge spending that is no series counts as fixed, one row
  const rest = line.fixed_rest != null && toCents(line.fixed_rest) !== 0n ? line.fixed_rest : null;
  const restRow = rest ? (
    <CategoryRow
      key="fixed-rest"
      icon="+"
      tone={tone}
      label={t.moreSubscriptions}
      sub={t.moreSubscriptionsSub}
      figure={f.money(rest)}
    />
  ) : null;
  // v16: a row that flags something (KI: Abo, Fehlt zuletzt) never folds; the fold takes only
  // the plain rows past the first FIXED_SHOWN.
  const flagged = (payment: BudgetFixedPayment) =>
    payment.state === "maybe_ended" || seriesOf(recurring.data?.series, payment.key)?.source === "ai";
  const allRows = [...rows.map((p) => ({ el: row(p), flag: flagged(p) })), ...(restRow ? [{ el: restRow, flag: false }] : [])];
  const shownRows = allRows.map((r) => r.el);
  let plain = 0;
  const visible: ReturnType<typeof row>[] = [];
  const folded: ReturnType<typeof row>[] = [];
  for (const r of allRows) {
    if (r.flag || plain < FIXED_SHOWN) visible.push(r.el);
    else folded.push(r.el);
    if (!r.flag) plain += 1;
  }
  const undoRow = (s: RecurringSeries, label: string, aria: string) => (
    <CategoryRow
      key={seriesId(s)}
      icon={letter(s.label)}
      tone="muted"
      label={s.label}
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
  const endedRows = ended.map((s) => undoRow(s, t.notEnded, mb.showAria(s.label)));
  const notSubscriptionRows = notSubscriptions.map((s) => undoRow(s, t.isSubscription, t.isSubscriptionAria(s.label)));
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
        {asked > 0 ? <Chip tone="warn">{t.toCheck(asked)}</Chip> : null}
        {inBudget ? <Chip nb>{t.fixedInBudget}</Chip> : null}
      </span>
      {error != null ? <ErrorNotice error={error} /> : null}
      {shownRows.length === 0 ? (
        <OneLine>{mb.fixedNone}</OneLine>
      ) : folded.length > 1 ? (
        <Fold openLabel={t.allPaymentsFold(shownRows.length)} closeLabel={t.fewer} more={folded}>
          {visible}
        </Fold>
      ) : (
        shownRows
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
  onDone,
  onChanged,
}: {
  tone: Tone;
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
        icon={letter(found.label)}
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
  onDone,
  onChanged,
}: {
  row: BudgetFixedPayment;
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
        icon={letter(found.label)}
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

/** „Variabel“: the class's spending that is no fixed payment, its largest categories named. */
export function VariableCard({ line }: { line: BudgetLine }) {
  const t = useT(fixedBudget);
  const f = useFormat();
  if (line.variable == null) return null;
  // §7.18 (n) 8, D330: Abos & Verträge is all in the fixed part (its series and „Weitere Abos &
  // Verträge“), so it is never named as variable spending.
  const names = [...(line.group_means ?? [])]
    .filter((g) => g.group !== "subscriptions")
    .sort((a, z) => {
      const diff = toCents(z.monthly) - toCents(a.monthly);
      return diff > 0n ? 1 : diff < 0n ? -1 : 0;
    })
    .slice(0, 3)
    .map((g) => groupLabel(g.group));
  return (
    <Card variant="top" tone="muted" label={t.variableTitle}>
      <CardHead icon="~">{t.variableTitle}</CardHead>
      <BigFigure>{f.money(line.variable_shown ?? line.variable)}</BigFigure>
      {names.length > 0 ? <OneLine>{t.variableSub(names.join(", "))}</OneLine> : null}
    </Card>
  );
}

/** „Diesen Monat gegen Budget“: the class's categories as bars against their budget amounts. */
export function JudgedCard({
  rows,
  label,
  link,
}: {
  rows: BudgetJudgement[];
  label: (key: string) => string;
  link: (group: string) => DetailLinkProps;
}) {
  const t = useT(fixedBudget);
  const m = useT(monthText);
  const kf = useKitFormat();
  const sorted = [...rows].sort((a, z) => {
    const diff = toCents(z.spent) - toCents(a.spent);
    return diff > 0n ? 1 : diff < 0n ? -1 : 0;
  });
  const bar = (j: BudgetJudgement) => {
    const over = negative(j.left);
    const fill = over ? 1 : toCents(j.budget) > 0n ? Number(j.spent) / Number(j.budget) : 0;
    return (
      <CategoryBar
        key={j.key}
        icon={letter(label(j.key))}
        label={label(j.key)}
        tone={groupTone(j.group)}
        fill={fill}
        over={over}
        figure={
          over ? (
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
    <Card label={t.thisMonth}>
      <CardHead aside={<b>{t.againstBudget}</b>}>{t.thisMonth}</CardHead>
      <div>
        {sorted.length > FOLD_AFTER ? (
          <Fold openLabel={t.allRows(sorted.length)} closeLabel={t.fewer} more={sorted.slice(FOLD_AFTER).map(bar)}>
            {sorted.slice(0, FOLD_AFTER).map(bar)}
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
