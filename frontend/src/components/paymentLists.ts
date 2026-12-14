// Two display rules for the payment lists of Haushalt › Monat, from Luis's test on the phone of
// 1 Dec 2026 (mockup 33a v12, PR #856). Pure and import-free, so `npm run test:unit` checks them
// without a browser (paymentLists.test.ts).
//
// - A long list shows its largest payments first and opens the rest with „Alle N anzeigen ▾“.
// - „Als einmalig markieren“ is not offered on an everyday purchase.

/** How many payments a long list shows before „Alle N anzeigen ▾“. */
export const COLLAPSED_SHOWN = 3;

/** The spending codes of everyday purchases, which are never one-off: the groceries group
 * (rules/household/taxonomy.py: Supermarkt, Bäckerei and the group's fallback „Sonstige
 * Lebensmittel“), Drogerie (its own group since phase 10 D671), fuel and public transport. Luis on his test of Haushalt › Monat,
 * 1 Dec 2026: „Als einmalig markieren“ made no sense on a supermarket or a petrol station. Since
 * phase 10 D334 the server's own list is `rules/health/one_offs.EVERYDAY_CODES` (a mark there
 * still counts first, so a payment already marked keeps its „Doch normal zählen“); this copy only
 * decides which rows of a payment list offer the button, and must name the same codes. */
export const EVERYDAY_CODES: ReadonlySet<string> = new Set([
  "hh_supermarket",
  "hh_drugstore",
  "hh_bakery",
  "hh_groceries",
  "hh_fuel",
  "hh_public_transport",
]);

/** Whether a payment's row offers its one-off button: always to undo a mark, else only outside
 * the everyday codes. */
export function offersOneOffMark(category: string, marked: boolean): boolean {
  return marked || !EVERYDAY_CODES.has(category);
}

const MONEY = /^(-)?(\d+)(?:\.(\d{1,2}))?$/;

/** A server money string in cents, without its sign, for ordering only (never arithmetic on
 * a shown figure); an unreadable string counts as 0. */
function size(amount: string): bigint {
  const match = MONEY.exec(amount.trim());
  if (!match) return 0n;
  const [, , euros = "0", cents = ""] = match;
  return BigInt(euros) * 100n + BigInt(cents.padEnd(2, "0"));
}

/** The items a collapsed list shows: its `shown` largest by amount (a refund's size counts as
 * well), in the list's own order, so opening it only adds the others where they belong. All of
 * them when there are no more than `shown`. */
export function collapsedItems<T>(items: readonly T[], amountOf: (item: T) => string, shown: number = COLLAPSED_SHOWN): T[] {
  if (items.length <= shown) return [...items];
  const largest = new Set(
    items
      .map((item, index) => ({ index, cents: size(amountOf(item)) }))
      .sort((a, z) => (z.cents > a.cents ? 1 : z.cents < a.cents ? -1 : a.index - z.index))
      .slice(0, shown)
      .map((entry) => entry.index),
  );
  return items.filter((_, index) => largest.has(index));
}
