// Unit tests of the wallet holdings' rows (walletHoldings.ts): `npm run test:unit`.
import assert from "node:assert/strict";
import { test } from "node:test";

import { absDifference, coinRows, sumDecimals, type HoldingIn } from "./walletHoldings.ts";

const holding = (over: Partial<HoldingIn>): HoldingIn => ({
  chain: "ethereum",
  asset_id: "a1",
  symbol: "ETH",
  asset_name: "Ether",
  chain_units: "0.1000000000",
  booked_units: "0.1000000000",
  state: "reconciled",
  ...over,
});

test("decimals add up exactly, where floats would not", () => {
  assert.equal(sumDecimals(["0.1", "0.2"]), "0.3");
  assert.equal(sumDecimals(["0.1000000000", "0.0150000000"]), "0.115");
  assert.equal(sumDecimals(["12.5", "0.0000000001"]), "12.5000000001");
  assert.equal(sumDecimals(["1", "2"]), "3");
  assert.equal(sumDecimals(["0.0182", "x"]), null);
});

test("the difference is absolute and exact", () => {
  assert.equal(absDifference("4.00", "3.60"), "0.4");
  assert.equal(absDifference("3.60", "4.00"), "0.4");
  assert.equal(absDifference("0.1", "0.10"), "0");
});

test("two addresses with the same coin and chain are one row with the sum", () => {
  const rows = coinRows([
    holding({ chain_units: "0.1000000000", booked_units: "0.1000000000" }),
    holding({ chain_units: "0.0150000000", booked_units: "0.0150000000" }),
  ]);
  assert.equal(rows.length, 1);
  assert.equal(rows[0]!.chainUnits, "0.115");
  assert.equal(rows[0]!.bookedUnits, "0.115");
  assert.equal(rows[0]!.difference, null);
  assert.equal(rows[0]!.matches, true);
  assert.equal(rows[0]!.name, "Ether");
});

test("the same coin on two chains stays two rows", () => {
  const rows = coinRows([holding({}), holding({ chain: "arbitrum", asset_id: "a2" })]);
  assert.deepEqual(
    rows.map((row) => row.chain),
    ["ethereum", "arbitrum"],
  );
});

test("booked none on one address means none for the row, which waits", () => {
  const rows = coinRows([holding({}), holding({ booked_units: null, state: "waiting", chain_units: "0.2" })]);
  assert.equal(rows.length, 1);
  assert.equal(rows[0]!.bookedUnits, null);
  assert.equal(rows[0]!.matches, false);
  assert.equal(rows[0]!.state, "waiting");
  assert.equal(rows[0]!.chainUnits, "0.3");
});

test("a difference shows what is missing, and the row does not match", () => {
  const [row] = coinRows([
    holding({ symbol: "SOL", asset_name: "Solana", chain_units: "4.00", booked_units: "3.60", state: "coins_left" }),
  ]);
  assert.equal(row!.difference, "0.4");
  assert.equal(row!.matches, false);
});

test("a balance-only holding with no booked figure but a reconciled verdict matches", () => {
  const [row] = coinRows([holding({ booked_units: null })]);
  assert.equal(row!.matches, true);
  assert.equal(row!.state, "reconciled");
});

test("two tokens sharing a symbol are told apart by their asset", () => {
  const rows = coinRows([holding({ symbol: "USDC", asset_id: "x1" }), holding({ symbol: "USDC", asset_id: "x2" })]);
  assert.equal(rows.length, 2);
});

test("a name that is the symbol, or none, is no name", () => {
  assert.equal(coinRows([holding({ asset_name: "ETH" })])[0]!.name, null);
  assert.equal(coinRows([holding({ asset_name: null })])[0]!.name, null);
});
