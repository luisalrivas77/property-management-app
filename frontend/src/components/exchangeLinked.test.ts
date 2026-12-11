// Unit tests of the line on an answered, linked exchange movement (exchangeLinked.ts):
// `npm run test:unit`.
import assert from "node:assert/strict";
import { test } from "node:test";

import { linkedLine } from "./exchangeLinked.ts";

test("a movement no link holds says nothing", () => {
  assert.equal(linkedLine({ linked: false, link_releasable: false }), null);
  assert.equal(linkedLine({}), null);
});

test("a releasable link points to „Verknüpfung lösen“", () => {
  assert.deepEqual(linkedLine({ linked: true, link_releasable: true, linked_account_name: "Wallet", linked_account_id: "w1" }), {
    kind: "release",
  });
});

test("a fixed link names the other side's account and links to it (§7.46 (4), D631)", () => {
  assert.deepEqual(linkedLine({ linked: true, link_releasable: false, linked_account_name: "Girokonto", linked_account_id: "a1" }), {
    kind: "fixed",
    name: "Girokonto",
    href: "/accounts/a1",
  });
  assert.deepEqual(linkedLine({ linked: true, link_releasable: false }), { kind: "fixed", name: null, href: null });
});
