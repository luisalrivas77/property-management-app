// Pure helpers for pre-filling and submitting exchange holdings (HoldingsForm in exchange.tsx),
// kept dependency-free so `npm run test:unit` runs them directly under Node.

export type HoldingsLocale = "de" | "en";

export interface HoldingBalanceInput {
  asset_id: string;
  held: string;
  typed?: string | null;
}

/** A decimal string in plain notation: "0E-10" → "0.0000000000", "1E+2" → "100". The API
 * writes plain notation since 13 Nov 2026; this only guards against an exponent string, by
 * moving the decimal point in the text (never through a float). Anything else is returned as
 * it is. */
export function plainDecimal(value: string): string {
  const match = /^(-?)(\d*)(?:\.(\d*))?[eE]([+-]?\d+)$/.exec(value.trim());
  if (!match) return value;
  const [, sign = "", whole = "", fraction = "", exponent = "0"] = match;
  const digits = whole + fraction;
  const point = whole.length + Number(exponent);
  let text: string;
  if (point <= 0) text = `0.${"0".repeat(-point)}${digits}`;
  else if (point >= digits.length) text = digits + "0".repeat(point - digits.length);
  else text = `${digits.slice(0, point)}.${digits.slice(point)}`;
  const [integer = "", rest] = text.split(".");
  const cleaned = (integer.replace(/^0+(?=\d)/, "") || "0") + (rest !== undefined ? `.${rest}` : "");
  return sign + cleaned;
}

function normalizedDecimal(value: string): string {
  const plain = plainDecimal(value.trim());
  const trimmed = plain.includes(".") ? plain.replace(/0+$/, "").replace(/\.$/, "") : plain;
  return trimmed === "-0" || trimmed === "" ? "0" : trimmed;
}

/** True when `value` represents a strictly negative decimal ("-0.5" → true, "-0.00" → false). */
export function isNegativeDecimal(value: string): boolean {
  return normalizedDecimal(value).startsWith("-");
}

/** An editable decimal string with the locale's decimal mark and no thousands separator:
 * "1234.5600" → "1234,56" (de) / "1234.56" (en); "0.0000000300" → "0,00000003" (de) / "0.00000003" (en). */
export function editableUnits(value: string, locale: HoldingsLocale): string {
  const normalized = normalizedDecimal(value);
  return locale === "en" ? normalized : normalized.replace(".", ",");
}

/** Initial field values for HoldingsForm: existing typed balance if present, else the export's
 * non-negative held balance as a proposal, else blank for negative held (missing buys). */
export function initialHoldingValues(
  balances: readonly HoldingBalanceInput[],
  locale: HoldingsLocale,
): Record<string, string> {
  return Object.fromEntries(
    balances.map((balance) => [
      balance.asset_id,
      balance.typed != null
        ? editableUnits(balance.typed, locale)
        : !isNegativeDecimal(balance.held)
          ? editableUnits(balance.held, locale)
          : "",
    ]),
  );
}

/** True when an unchecked import still holds the exact non-negative proposed export balances. */
export function isUneditedProposal(
  status: string,
  balances: readonly HoldingBalanceInput[],
  values: Record<string, string>,
  locale: HoldingsLocale,
): boolean {
  if (status !== "imported" || balances.length === 0) return false;
  return balances.every(
    (balance) => !isNegativeDecimal(balance.held) && (values[balance.asset_id] ?? "") === editableUnits(balance.held, locale),
  );
}
