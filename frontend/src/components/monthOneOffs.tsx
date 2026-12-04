// „Einmaliges im Nov.“ on Haushalt › Monat (phase 10 §7.15 (g); mockup 33a v16 frames 2, 22):
// the month's one-offs payment by payment, each with its payee, day and amount, opening its bank
// line. The total is the server's (MonthFigures.one_off, the month's one-off spending); the rows
// are GET /household/lines of each code the month's one-offs name (MonthFigures.one_offs): the
// payments a person marked one-off, or every payment of a code that counts as one-off whole.
// Nothing here adds money (D269). The one-offs' panel (the card's link) lists and unmarks them.
"use client";

import { useCallback } from "react";

import type { components } from "@/api/types";
import type { DetailLinkProps } from "@/components/DetailPanel";
import {
  categoryLabel,
  letter,
  loadLines,
  nonZero,
  paymentLink,
  unsigned,
} from "@/components/householdMonthCards";
import { BigFigure, Card, CardHead, CategoryRow, Chip, useKitFormat } from "@/components/kit";
import { useLoad } from "@/components/useLoad";
import { useT } from "@/i18n";
import { fixedBudget } from "@/i18n/fixedBudget";
import { monthText } from "@/i18n/householdMonth";

type MonthFigures = components["schemas"]["MonthFigures"];
type CategoryPayment = components["schemas"]["CategoryPayment"];

const SHOWN = 3;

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
  const codes = (figures.one_offs ?? [])
    .filter((o) => o.month.slice(0, 7) === month)
    .map((o) => o.category)
    .join(",");
  const load = useCallback(async () => {
    const read = await Promise.all(
      codes
        .split(",")
        .filter(Boolean)
        .map((code) => loadLines(month, code as CategoryPayment["category"])),
    );
    return read.flatMap((lines) => {
      const payments = lines.payments ?? [];
      const marked = payments.filter((p) => p.one_off);
      return (marked.length > 0 ? marked : payments).map((payment) => ({ payment }));
    });
  }, [codes, month]);
  const rows = useLoad(load);
  if (!nonZero(figures.one_off)) return null;
  const title = t.oneOffMonth(kf.shortMonth(month));
  const all = [...(rows.data ?? [])].sort((a, z) => (a.payment.booked_on < z.payment.booked_on ? -1 : a.payment.booked_on > z.payment.booked_on ? 1 : 0));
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
        {all.slice(0, SHOWN).map(({ payment }) => {
          const label = payment.payee || payment.purpose || categoryLabel(payment.category);
          return (
            <CategoryRow
              key={payment.allocation_id}
              icon={letter(label)}
              tone="co"
              label={label}
              sub={kf.numDay(payment.booked_on)}
              figure={kf.euro(unsigned(payment.amount))}
              link={paymentLink(payment)}
            />
          );
        })}
      </div>
      {all.length > SHOWN ? (
        <a {...link} className="k-showall">
          {t.allPayments(all.length)} ›
        </a>
      ) : null}
    </Card>
  );
}
