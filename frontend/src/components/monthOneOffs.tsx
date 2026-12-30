// „Einmaliges im Nov.“ on Haushalt › Monat (phase 10 §7.15 (g), §7.18 (f); mockup 33a v16 frames
// 2, 14, 22): the month's one-offs payment by payment, each with its payee, day, amount and why
// it counts (the AI's kind with its reason, the size rule, or a person's mark), opening its bank
// line. The rows are GET /household/one-offs?month= (D334: decided per payment by the server);
// the total is the server's (MonthFigures.one_off). Nothing here adds money (D269). The card's
// link opens the one-offs' panel, which lists them all and the payees set back to normal.
"use client";

import { Fragment, useCallback, useState, type ReactNode } from "react";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import type { DetailLinkProps } from "@/components/DetailPanel";
import { toCents } from "@/components/cashflow";
import { BigFigure, Card, CardHead, CategoryRow, Chip, useKitFormat } from "@/components/kit";
import { SourceChip } from "@/components/oneOffSheet";
import { PAYMENT, useRecordLink } from "@/components/RecordPanels";
import { useLoad } from "@/components/useLoad";
import { useT } from "@/i18n";
import { fixedBudget } from "@/i18n/fixedBudget";
import { monthText } from "@/i18n/householdMonth";
import { ErrorNotice } from "@/lib/ErrorNotice";

import { ALLOCATION_CATEGORY } from "./labels";

import "./oneOffs.css";

type MonthFigures = components["schemas"]["MonthFigures"];
type MonthOneOffs = components["schemas"]["MonthOneOffs"];
type OneOffPayment = components["schemas"]["OneOffPayment"];

const SHOWN = 3;

// Kept here, not imported from householdMonthCards, which imports this module (its panel).
const letter = (label: string) => label.charAt(0).toUpperCase();
const nonZero = (value: string | null | undefined) => value != null && toCents(value) !== 0n;

/** A display order only: by booking day, oldest first. */
function byDay<T extends { booked_on: string }>(list: readonly T[]): T[] {
  return [...list].sort((a, z) => (a.booked_on < z.booked_on ? -1 : a.booked_on > z.booked_on ? 1 : 0));
}

/** The month's one-offs, or with `span` "year" those of its year through the month (§7.18 (n) 7:
 * the months the year's figure sums, so their total is `one_off_year`). */
export function loadMonthOneOffs(month: string, span: "month" | "year" = "month"): Promise<MonthOneOffs> {
  return ok(api.GET("/api/household/one-offs", { params: { query: span === "year" ? { month, span } : { month } } }));
}

/** The bank line of a payment: Zu prüfen's payment panel, opened on top of the panel or page it
 * is tapped in (phase 10 §7.58, D664), with „‹ <that panel>“ back. `title` is the row's name. */
export function useLineLink(): (transactionId: string, title?: string) => DetailLinkProps {
  const record = useRecordLink();
  return (transactionId, title) => record(PAYMENT, transactionId, title);
}

export function paymentName(payment: { name?: string | null; payee?: string | null; category: string }): string {
  return payment.name || payment.payee || ALLOCATION_CATEGORY[payment.category as keyof typeof ALLOCATION_CATEGORY] || payment.category;
}

/** Why a payment counts as one-off: „KI“ and the AI's reason, the rule's words, or „von euch
 * markiert“ (frame 14's second line). */
export function OneOffWhy({ payment }: { payment: OneOffPayment }) {
  const m = useT(monthText);
  if (payment.source === "ai") {
    return (
      <>
        <SourceChip source="ai" />
        {payment.reason ?? m.kindOneOff}
      </>
    );
  }
  if (payment.source === "mark") return <SourceChip source="mark" />;
  // §7.18 (n) 7: the size rule's one-offs carry their „Regel“ chip too, not only its words.
  return (
    <>
      <SourceChip source="rule" />
      {m.ruleReason}
    </>
  );
}

/** One one-off row: payee, „04.11. · <why>“, the amount, the bank line. */
export function OneOffRow({ payment }: { payment: OneOffPayment }) {
  const kf = useKitFormat();
  const lineLink = useLineLink();
  const name = paymentName(payment);
  return (
    <CategoryRow
      icon={letter(name)}
      tone="co"
      label={name}
      sub={
        <>
          {kf.numDay(payment.booked_on)} · <OneOffWhy payment={payment} />
        </>
      }
      figure={kf.euro(payment.amount)}
      link={lineLink(payment.transaction_id, name)}
    />
  );
}

export function MonthOneOffCard({
  figures,
  month,
  link,
  className,
}: {
  figures: MonthFigures;
  month: string;
  link: DetailLinkProps;
  className?: string;
}) {
  const t = useT(fixedBudget);
  const m = useT(monthText);
  const kf = useKitFormat();
  const load = useCallback(() => loadMonthOneOffs(month), [month]);
  const rows = useLoad(load);
  if (!nonZero(figures.one_off)) return null;
  const title = t.oneOffMonth(kf.shortMonth(month));
  // Oldest first, as the mockup lists them (frame 14); the server sends the newest first.
  const all = byDay(rows.data?.payments ?? []);
  return (
    <Card variant="top" tone="co" label={title} className={className}>
      <CardHead icon="1×" link={link}>
        {title}
      </CardHead>
      <BigFigure>{kf.euro(figures.one_off)}</BigFigure>
      <span className="k-chips k-main-chips">
        <Chip nb>{m.notInBudget}</Chip>
      </span>
      <div data-testid="month-one-offs">
        {all.slice(0, SHOWN).map((payment) => (
          <OneOffRow key={payment.allocation_id} payment={payment} />
        ))}
      </div>
      {all.length > SHOWN ? (
        <a {...link} className="k-showall">
          {t.allPayments(all.length)} ›
        </a>
      ) : null}
    </Card>
  );
}

/** The one-offs' panel's month part (frames 14, 19): „Erkannte Zahlungen“, and „Von euch auf
 * normal gesetzt“ with „<Empfänger> wieder automatisch erkennen“ (POST /household/payee-marks
 * `payee_auto`, which also puts the payment back to the app's decision, §7.18 (g)). */
export function MonthOneOffsFound({
  data,
  onChanged,
  title,
  list,
}: {
  data: MonthOneOffs | null;
  onChanged: () => void;
  /** The first card's title; „Erkannte Zahlungen“ when not given. */
  title?: string;
  /** How the rows are listed (the year's panel folds them); one row each when not given. */
  list?: (payments: OneOffPayment[]) => ReactNode;
}) {
  const m = useT(monthText);
  const kf = useKitFormat();
  const lineLink = useLineLink();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const payments = byDay(data?.payments ?? []);
  const back = data?.set_regular ?? [];

  async function autoAgain(allocationId: string) {
    setBusy(allocationId);
    setError(null);
    try {
      await ok(api.POST("/api/household/payee-marks", { body: { allocation_id: allocationId, answer: "payee_auto" } }));
      onChanged();
    } catch (caught) {
      setError(caught);
    } finally {
      setBusy(null);
    }
  }

  return (
    <>
      <Card label={title ?? m.oneOffFound}>
        <CardHead>{title ?? m.oneOffFound}</CardHead>
        <div data-testid="one-offs-found">
          {payments.length === 0 ? <p className="muted">{m.oneOffNoneFound}</p> : null}
          {list
            ? list(payments)
            : payments.map((payment) => <OneOffRow key={payment.allocation_id} payment={payment} />)}
        </div>
      </Card>
      {back.length > 0 ? (
        <Card label={m.setRegularTitle}>
          <CardHead>{m.setRegularTitle}</CardHead>
          {error != null ? <ErrorNotice error={error} /> : null}
          <div data-testid="one-offs-set-regular">
            {back.map((payment) => {
              const name = paymentName(payment);
              return (
                <Fragment key={payment.allocation_id}>
                  <CategoryRow
                    icon={letter(name)}
                    tone="muted"
                    label={name}
                    sub={`${kf.numDay(payment.booked_on)} · ${paymentName({ category: payment.category })}`}
                    figure={kf.euro(payment.amount)}
                    link={lineLink(payment.transaction_id, name)}
                  />
                  <button
                    type="button"
                    className="k-showall one-off-again"
                    disabled={busy !== null}
                    aria-busy={busy === payment.allocation_id}
                    onClick={() => void autoAgain(payment.allocation_id)}
                  >
                    {m.autoAgain(name)} ›
                  </button>
                </Fragment>
              );
            })}
          </div>
        </Card>
      ) : null}
    </>
  );
}
