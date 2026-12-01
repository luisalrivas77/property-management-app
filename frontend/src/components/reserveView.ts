// Haushalt › Reserve (phase 10 §7.14, mockup 33d version 5): the display decisions of the tab,
// pure and tested. Every euro is the server's (D269); these helpers only choose which card,
// chip or row is shown, compare server figures in cents, and count days. Nothing here adds,
// subtracts or rounds a money figure that is shown.

const DECIMAL = /^(-)?(\d+)(?:\.(\d{1,2}))?$/;

/** The API's money string in cents (cashflow.toCents without its module's API imports, so
 * this file stays pure); anything else reads as 0. */
function toCents(value: string): bigint {
  const match = DECIMAL.exec(value);
  if (!match) return 0n;
  const [, sign, int = "0", frac = ""] = match;
  const cents = BigInt(int) * 100n + BigInt((frac + "00").slice(0, 2));
  return sign ? -cents : cents;
}

/** Where the reserve stands against its target: no counted account yet (frame 5), below
 * (frame 2), reached (frame 1) or above (frame 3). */
export type ReserveLevel = "none" | "below" | "reached" | "above";

interface ReserveLike {
  accounts?: { origin: string }[];
  gap: string;
  todos?: { code: string; href: string }[];
}

export function reserveLevel(reserve: ReserveLike, aboveTarget: string | null | undefined): ReserveLevel {
  const counted = (reserve.accounts ?? []).filter((account) => account.origin !== "removed");
  if (counted.length === 0) return "none";
  if (toCents(reserve.gap) > 0n) return "below";
  if (aboveTarget && toCents(aboveTarget) > 0n) return "above";
  return "reached";
}

/** The server's stale-balance to-dos for counted reserve accounts (rules.health.figures._stale),
 * each with the account it names. */
export function staleTodos<T extends { code: string; href: string }>(reserve: { todos?: T[] }): (T & { accountId: string | null })[] {
  return (reserve.todos ?? []).filter((todo) => todo.code === "balance_stale").map((todo) => ({ ...todo, accountId: staleAccountId(todo.href) }));
}

/** "/accounts/<id>?tab=kontoauszuege" → "<id>". */
export function staleAccountId(href: string): string | null {
  const match = /^\/accounts\/([0-9a-fA-F-]{8,})(?:[?#/]|$)/.exec(href);
  return match?.[1] ?? null;
}

/** Whole weeks between a balance's day and today (both "YYYY-MM-DD"), never below 0. */
export function weeksOld(asOf: string, today: string): number {
  const from = Date.parse(`${asOf}T00:00:00Z`);
  const to = Date.parse(`${today}T00:00:00Z`);
  if (Number.isNaN(from) || Number.isNaN(to) || to <= from) return 0;
  return Math.floor((to - from) / (7 * 86_400_000));
}

/** The main card's bar: the reserve's share of its target, 0 to 1, a display ratio only. */
export function barFill(amount: string, target: string): number {
  const a = toCents(amount);
  const t = toCents(target);
  if (t <= 0n) return a > 0n ? 1 : 0;
  if (a <= 0n) return 0;
  if (a >= t) return 1;
  return Number((a * 1000n) / t) / 1000;
}

/** The ways in the mockup's order: carry on as now, each paused plan, everything into the
 * reserve (frame 2). The server's order within the pauses is kept. */
export function orderPaths<T extends { key: string }>(paths: readonly T[]): T[] {
  const rank = (key: string) => (key === "as_is" ? 0 : key === "reserve_first" ? 2 : 1);
  return paths
    .map((path, index) => ({ path, index }))
    .sort((a, b) => rank(a.path.key) - rank(b.path.key) || a.index - b.index)
    .map(({ path }) => path);
}

/** The plan key a "pause:<key>" way pauses, or null. */
export function pausedKey(key: string): string | null {
  return key.startsWith("pause:") ? key.slice("pause:".length) : null;
}

/** Whether „Fehlt ÷ im Monat = Monate“ holds for a way: the server walks month by month (a
 * flat that changes, one-offs, a plan that ends), so the panel shows the division only when
 * rounding the gap up by the first month's amount gives the server's months. */
export function divisionHolds(gap: string, perMonth: string, monthsNeeded: number | null | undefined): boolean {
  if (monthsNeeded == null) return false;
  const g = toCents(gap);
  const m = toCents(perMonth);
  if (g <= 0n || m <= 0n) return false;
  const months = (g + m - 1n) / m;
  return months === BigInt(monthsNeeded);
}

/** A long list folds (33 README rule 10): more than five rows show the first four, plus every
 * row that flags something, which never folds; the rest go behind „Alle N … ▾“. Five rows or
 * fewer show whole. */
export function foldRows<T>(rows: readonly T[], flagged: (row: T) => boolean = () => false): { shown: T[]; folded: T[] } {
  if (rows.length <= 5) return { shown: [...rows], folded: [] };
  const shown: T[] = [];
  const folded: T[] = [];
  rows.forEach((row, index) => {
    if (index < 4 || flagged(row)) shown.push(row);
    else folded.push(row);
  });
  return { shown, folded };
}

/** The months of the window as the mockup writes them: "2026-06", "2026-10" → [first, last]
 * for „Ø Jun.–Okt.“; one month alone, or nothing. */
export function windowSpan(from: string | null | undefined, to: string | null | undefined): [string, string] | [string] | [] {
  if (from && to && from !== to) return [from, to];
  const one = to ?? from;
  return one ? [one] : [];
}

/** Whether a money string is negative. */
export function isNegative(value: string | null | undefined): boolean {
  return !!value && toCents(value) < 0n;
}

/** Whether a money string is above 0. */
export function isPositive(value: string | null | undefined): boolean {
  return !!value && toCents(value) > 0n;
}

/** Whether the server's parts add up to its total, to the cent: a panel's "=" row is drawn only
 * then, so the page never shows a sum that does not hold (D269: nothing is summed here). */
export function sumsTo(parts: readonly (string | null | undefined)[], total: string | null | undefined): boolean {
  if (total == null || total === "" || parts.some((part) => part == null || part === "")) return false;
  const sum = parts.reduce((acc, part) => acc + toCents(part as string), 0n);
  return sum === toCents(total);
}

/** Half-up whole euros of an amount in cents. */
function wholeEuros(cents: bigint): bigint {
  const negative = cents < 0n;
  const abs = negative ? -cents : cents;
  const euros = (abs + 50n) / 100n;
  return negative ? -euros : euros;
}

/** Whether „Monate × Bedarf“ in the whole euros shown differs from the target shown, so the
 * panel says why (33d v5 frame 6: „darum 14.600 € und nicht 6 × 2.433 €“). Compares only. */
export function roundingDiffers(need: string, months: string, target: string): boolean {
  const halves = BigInt(Math.round(Number(months) * 2));
  return wholeEuros(toCents(need)) * halves !== wholeEuros(toCents(target)) * 2n;
}
