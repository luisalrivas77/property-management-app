// The wallet page's holdings, one row per coin and chain (phase 10 §7.36 „Wallet holdings
// redrawn“, D500). The server sends a holding per address (an account-scope chain such as
// Bitcoin one for the wallet); the rows add the same coin on the same chain up, with exact
// decimals: digits as BigInt at a common scale, never a float. Pure, so `npm run test:unit`
// covers it.

/** What a row needs of the API's `WalletHolding`. */
export type HoldingIn = {
  chain: string;
  asset_id?: string | null;
  symbol: string;
  asset_name?: string | null;
  chain_units: string;
  booked_units?: string | null;
  state: string;
};

export type CoinRow = {
  key: string;
  chain: string;
  symbol: string;
  /** The coin's name for the line under the symbol; null when it adds nothing (empty, or the symbol). */
  name: string | null;
  /** The chain's units, summed, as a plain decimal string. */
  chainUnits: string;
  /** What Hausbuch books, summed; null when any address has none (it waits for an answer). */
  bookedUnits: string | null;
  /** |chain − booked| when both are known and differ, else null. */
  difference: string | null;
  /** The chain agrees with the books: equal units, or (nothing booked yet) every verdict is „stimmt“. */
  matches: boolean;
  /** Without booked units, the state to show: the first one that is not „stimmt“, else „stimmt“. */
  state: string;
};

type Scaled = { digits: bigint; scale: number };

const PLAIN = /^(-?)(\d+)(?:\.(\d+))?$/;
const ZERO = /^0(\.0+)?$/;

function parse(value: string): Scaled | null {
  const match = PLAIN.exec(value.trim());
  if (!match) return null;
  const [, sign, whole = "0", fraction = ""] = match;
  const digits = BigInt(whole + fraction);
  return { digits: sign === "-" ? -digits : digits, scale: fraction.length };
}

function format({ digits, scale }: Scaled): string {
  const negative = digits < 0n;
  const text = (negative ? -digits : digits).toString().padStart(scale + 1, "0");
  const whole = scale > 0 ? text.slice(0, -scale) : text;
  const fraction = scale > 0 ? text.slice(-scale).replace(/0+$/, "") : "";
  return `${negative ? "-" : ""}${whole}${fraction ? `.${fraction}` : ""}`;
}

function align(a: Scaled, b: Scaled): [bigint, bigint, number] {
  const scale = Math.max(a.scale, b.scale);
  return [a.digits * 10n ** BigInt(scale - a.scale), b.digits * 10n ** BigInt(scale - b.scale), scale];
}

/** The exact sum of plain decimal strings ("0.0100", "0.0082" → "0.0182"); null when one is no plain decimal. */
export function sumDecimals(values: string[]): string | null {
  let total: Scaled = { digits: 0n, scale: 0 };
  for (const value of values) {
    const next = parse(value);
    if (!next) return null;
    const [x, y, scale] = align(total, next);
    total = { digits: x + y, scale };
  }
  return format(total);
}

/** |a − b| as a plain decimal ("0" when equal); null when one is no plain decimal. */
export function absDifference(a: string, b: string): string | null {
  const x = parse(a);
  const y = parse(b);
  if (!x || !y) return null;
  const [p, q, scale] = align(x, y);
  return format({ digits: p > q ? p - q : q - p, scale });
}

/** One row per coin and chain, in the order the server sends them. A coin is told apart by its
 * stored asset (two tokens may share a symbol), by its symbol while it has none. */
export function coinRows(holdings: HoldingIn[]): CoinRow[] {
  const groups = new Map<string, HoldingIn[]>();
  for (const holding of holdings) {
    const key = `${holding.chain}|${holding.asset_id ?? holding.symbol}`;
    const group = groups.get(key);
    if (group) group.push(holding);
    else groups.set(key, [holding]);
  }
  return [...groups].map(([key, group]) => {
    const first = group[0]!;
    const chainUnits = sumDecimals(group.map((holding) => holding.chain_units)) ?? first.chain_units;
    const booked = group.map((holding) => holding.booked_units);
    const bookedUnits = booked.some((value) => value == null) ? null : sumDecimals(booked as string[]);
    const gap = bookedUnits == null ? null : absDifference(chainUnits, bookedUnits);
    const unsettled = group.find((holding) => holding.state !== "reconciled");
    const named = group.find((holding) => holding.asset_name && holding.asset_name !== holding.symbol);
    const equal = gap !== null && ZERO.test(gap);
    return {
      key,
      chain: first.chain,
      symbol: first.symbol,
      name: named?.asset_name ?? null,
      chainUnits,
      bookedUnits,
      difference: equal ? null : gap,
      matches: bookedUnits == null ? unsettled === undefined : equal,
      state: unsettled?.state ?? "reconciled",
    };
  });
}
