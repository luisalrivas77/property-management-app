// How Anlagen › Krypto writes a coin's figures (phase 10 §7.14, §7.33): units, prices and a coin's
// name. Formatting only: every figure is the server's (principle 1); nothing is computed here but
// the display's rounding.
import type { Formatter } from "@/i18n";

export function coinLabel(coin: { symbol?: string | null; name?: string }): string {
  if (coin.name) return coin.name;
  return coin.symbol ?? "Coin";
}

/** A decimal string without the trailing zeros the server's fixed scale adds ("0.0412000000" →
 * "0.0412"), keeping at least `keep` places. */
export function trimZeros(value: string, keep = 0): string {
  const [whole, fraction = ""] = value.split(".");
  let digits = fraction.replace(/0+$/, "");
  if (digits.length < keep) digits = fraction.slice(0, keep).padEnd(keep, "0");
  return digits ? `${whole}.${digits}` : (whole ?? value);
}

export const units = (f: Formatter, amount: string, symbol?: string | null) =>
  `${f.decimal(trimZeros(amount))} ${symbol ?? ""}`.trim();

/** A coin's price: whole euros when it has no cents („82.500 €“), else its own places, at least
 * two („0,35 €“, „0,000012 €“). */
export function price(f: Formatter, euro: (value: string) => string, value: string): string {
  return trimZeros(value).includes(".") ? f.money(trimZeros(value, 2)) : euro(trimZeros(value));
}

/** An average purchase price as the mockup writes it (33i v19 frames 15–18): whole euros from
 * 100 € („65.534 €“, „218 €“), cents from 1 € („2,47 €“), below 1 € its own places
 * („0,0000265 €“). The server's figure has 8 places; this only rounds what is shown. */
export function averagePrice(f: Formatter, euro: (value: string) => string, value: string): string {
  const n = Number(value);
  if (n >= 100) return euro(value);
  if (n >= 1) return f.money(n.toFixed(2));
  return price(f, euro, value);
}

/** Units bought, shortened for a row („+2,14 SOL“, „+0,00375 BTC“): two places from 1, else four
 * significant digits. Display rounding of the server's 8 places only. */
export function shortUnits(f: Formatter, amount: string, symbol?: string | null): string {
  const n = Number(amount);
  const text = n >= 1 ? n.toFixed(2) : Number(n.toPrecision(4)).toFixed(10);
  return units(f, trimZeros(text, n >= 1 ? 2 : 0), symbol);
}

/** A ratio's size as a whole percent („36 %“), for the chip and the lines beside an average. */
export function wholePercent(f: Formatter, ratio: string): string {
  return f.percent((Math.round(Math.abs(Number(ratio)) * 100) / 100).toFixed(2));
}
