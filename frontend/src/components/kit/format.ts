// The kit's display helpers (phase 10 §7.14): the short month of 33a–33k („Okt.“, en „Oct“), a
// day with its short month („29. Nov.“), „in N Jahren“, and whole euros from planFormat (the
// same rounding as every Planung and Haushalt figure). Nothing is computed here, only shown.
import { useMemo } from "react";

import { useT } from "@/i18n";
import { kitText } from "@/i18n/kit";

import { shiftDecimal } from "../format";
import { usePlanFormat } from "../planFormat";

export interface KitFormat {
  /** "2026-10" or "2026-10-31" → de „Okt.“, en „Oct“. */
  shortMonth(value: string): string;
  /** "2026-11-29" → de „29. Nov.“, en „29 Nov“. */
  shortDay(value: string): string;
  /** "2026-11-03" → de „03.11.“, en „03/11“: a payment's day in a list (33a `.pay .d`). */
  numDay(value: string): string;
  /** „Stand 29. Nov.“ */
  asOf(day: string): string;
  /** 1 → „in 1 Jahr“, 3 → „in 3 Jahren“. */
  inYears(years: number): string;
  /** Whole euros: de „9.990 €“, en „€9,990“. */
  euro(value: string | null | undefined): string;
  /** Whole euros with a sign: „+1.250 €“, „0 €“. */
  signedEuro(value: string | null | undefined): string;
  /** A full month name: "2026-10" → de „Oktober“. */
  monthName(value: string): string;
  /** A yearly rate stored as a fraction ("0.07", "0.075") → de „7 %“, „7,5 %“; "–" without. */
  rate(value: string | null | undefined): string;
  today: string;
}

export function useKitFormat(): KitFormat {
  const t = useT(kitText);
  const p = usePlanFormat();
  return useMemo(() => {
    const months = t.months.split("|");
    const shortMonth = (value: string) => {
      const match = /^\d{4}-(\d{2})/.exec(value);
      return (match && months[Number(match[1]) - 1]) || value;
    };
    return {
      shortMonth,
      shortDay(value) {
        const match = /^\d{4}-\d{2}-(\d{2})/.exec(value);
        return match ? t.day(Number(match[1]), shortMonth(value)) : value;
      },
      numDay(value) {
        const match = /^\d{4}-(\d{2})-(\d{2})/.exec(value);
        return match ? t.numDay(match[2] ?? "", match[1] ?? "") : value;
      },
      asOf: (day) => t.asOf(day),
      inYears: (years) => t.inYears(years),
      euro: (value) => p.euro(value),
      signedEuro: (value) => p.signedEuro(value),
      monthName: (value) => p.monthName(value.slice(0, 7)),
      rate(value) {
        if (value == null || value === "") return "–";
        const points = shiftDecimal(value, 2);
        return points === null ? value : p.percentValue(points);
      },
      today: t.today,
    };
  }, [t, p]);
}
