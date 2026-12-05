"use client";

// The December checklist's to-dos on Übersicht's „Jetzt dran“ (docs/phases/phase-3.md D329):
// from 1 to 31 December, GET /tax/year-end lists the invoices of a property with no payment
// found and the crypto purchases turning free of §23 by 31 January; outside December it lists
// nothing. The server decides what is listed and sums every figure (principle 1); this file only
// words it (i18n/yearEnd.ts) and gives each its buttons, as components/flatRate.tsx does for the
// Pauschale's to-dos.
import Link from "next/link";

import { api, ok } from "@/api/client";
import type { components } from "@/api/types";
import { translate } from "@/i18n";
import { formatter } from "@/i18n/format";
import { yearEndText } from "@/i18n/yearEnd";

import { ReadUpload } from "./documents";
import type { TodoEntry } from "./todos";

export type YearEndChecklist = components["schemas"]["YearEndChecklist"];

/** GET /tax/year-end for the browser's own day, so the list follows the day the household sees. */
export function loadYearEnd(today: string): Promise<YearEndChecklist> {
  return ok(api.GET("/api/tax/year-end", { params: { query: { on: today } } }));
}

/** "0.01000000" → "0.01": a coin's units without the trailing zeros of their stored scale. */
function trimZeros(value: string): string {
  return value.includes(".") ? value.replace(/0+$/, "").replace(/\.$/, "") : value;
}

/** The checklist's to-dos: the invoices first (oldest first), then the coins (soonest first). */
export function yearEndTodos(checklist: YearEndChecklist | null, propertyLabel: (propertyId: string) => string, onChanged: () => void): TodoEntry[] {
  if (!checklist?.shown) return [];
  const t = translate(yearEndText);
  const f = formatter();
  const entries: TodoEntry[] = [];
  for (const bill of checklist.bills ?? []) {
    entries.push({
      key: `year-end-bill-${bill.document_id}`,
      title: t.billTitle(f.money(bill.amount)),
      text: t.billText(f.date(bill.issued_on), checklist.tax_year),
      context: t.billContext(bill.issuer ?? bill.title ?? "", propertyLabel(bill.property_id)),
      action: (
        <>
          <Link href={`/documents/${bill.document_id}`}>{t.openBill}</Link>
          <ReadUpload label={t.uploadProof} proofFor={bill.document_id} onUploaded={onChanged} />
          <Link href="/inbox">{t.openInbox}</Link>
        </>
      ),
    });
  }
  for (const lot of checklist.lots ?? []) {
    const coin = lot.symbol ?? lot.name;
    const units = `${f.decimal(trimZeros(lot.units))} ${coin}`;
    const free = f.date(lot.tax_free_from);
    entries.push({
      key: `year-end-lot-${lot.coin_id}-${lot.tax_free_from}`,
      title: t.lotTitle(coin, free),
      text: t.lotText(units, f.date(lot.acquired_on), free),
      context: t.lotContext(units, lot.value_eur == null ? null : f.money(lot.value_eur)),
      action: <Link href={`/assets?tab=krypto#d-coin-all~${lot.coin_id}`}>{t.openCrypto}</Link>,
    });
  }
  return entries;
}
