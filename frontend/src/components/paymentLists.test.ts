// Unit tests of the payment lists' display rules (paymentLists.ts): `npm run test:unit`.
import assert from "node:assert/strict";
import { test } from "node:test";

import { collapsedItems, COLLAPSED_SHOWN, EVERYDAY_CODES, offersOneOffMark } from "./paymentLists.ts";

type P = { id: string; amount: string };
const amountOf = (p: P) => p.amount;

test("a list of at most three is shown whole", () => {
  const items: P[] = [
    { id: "a", amount: "1.00" },
    { id: "b", amount: "2.00" },
    { id: "c", amount: "3.00" },
  ];
  assert.equal(COLLAPSED_SHOWN, 3);
  assert.deepEqual(collapsedItems(items, amountOf), items);
  assert.deepEqual(collapsedItems([], amountOf), []);
});

test("a longer list shows its three largest, in the list's own order", () => {
  const items: P[] = [
    { id: "a", amount: "12.00" },
    { id: "b", amount: "120.00" },
    { id: "c", amount: "5.50" },
    { id: "d", amount: "60.00" },
    { id: "e", amount: "99.99" },
  ];
  assert.deepEqual(
    collapsedItems(items, amountOf).map((p) => p.id),
    ["b", "d", "e"],
  );
});

test("a refund's size counts, cents are compared exactly, and ties keep the earlier item", () => {
  const items: P[] = [
    { id: "a", amount: "10.1" },
    { id: "b", amount: "-200.00" },
    { id: "c", amount: "10.09" },
    { id: "d", amount: "10.10" },
    { id: "e", amount: "not money" },
  ];
  assert.deepEqual(
    collapsedItems(items, amountOf).map((p) => p.id),
    ["a", "b", "d"],
  );
});

test("„Als einmalig markieren“ is not offered on an everyday purchase, but its undo always is", () => {
  for (const code of ["hh_supermarket", "hh_drugstore", "hh_bakery", "hh_groceries", "hh_fuel", "hh_public_transport"]) {
    assert.ok(EVERYDAY_CODES.has(code), code);
    assert.equal(offersOneOffMark(code, false), false, code);
    assert.equal(offersOneOffMark(code, true), true, code);
  }
  for (const code of ["hh_restaurant", "hh_electronics", "hh_clothing", "hh_streaming"]) {
    assert.equal(offersOneOffMark(code, false), true, code);
  }
});
