/** The app counts days in Berlin (the API's LOCAL_TIME_ZONE): a CI run at 23:37 UTC is already
 * the next day there, so a test's „today“, month or year comes from Berlin's clock, never the
 * runner's. */

/** Today in Berlin as YYYY-MM-DD. */
export function berlinToday(now: Date = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: "Europe/Berlin",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(now);
}

/** Berlin's current year. */
export function berlinYear(): number {
  return Number(berlinToday().slice(0, 4));
}

/** YYYY-MM, `shift` months after Berlin's current month (negative: before it). */
export function berlinMonth(shift = 0): string {
  const today = berlinToday();
  const year = Number(today.slice(0, 4));
  const month = Number(today.slice(5, 7));
  return new Date(Date.UTC(year, month - 1 + shift, 1)).toISOString().slice(0, 7);
}
