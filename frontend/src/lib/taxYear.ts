import { api, ok } from "@/api/client";
import { todayIso } from "@/components/format";

import { activeTaxYear } from "./taxYearCore";

export { activeTaxYear };

let cached: { day: string; promise: Promise<number> } | null = null;

/** Resolve the active tax year from GET /api/tax/anlage-n/years, cached for the current local
 * day so Übersicht and /tax avoid redundant round-trips while still rolling over at midnight.
 * Falls back to the calendar year on error without caching the failure. */
export function loadActiveTaxYear(): Promise<number> {
  const today = todayIso();
  const todayYear = Number(today.slice(0, 4));
  if (cached && cached.day === today) return cached.promise;
  const promise = ok(api.GET("/api/tax/anlage-n/years")).then(
    (data) => data.active_year ?? activeTaxYear(todayYear, data.years),
    () => {
      if (cached?.promise === promise) cached = null;
      return todayYear;
    },
  );
  cached = { day: today, promise };
  return promise;
}
