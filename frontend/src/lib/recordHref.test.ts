import assert from "node:assert/strict";
import { test } from "node:test";

import { DOCUMENT, PAYMENT, recordOf } from "./recordHref.ts";

const ID = "0b6c2c1e-4f1a-4c5e-9f00-000000000001";

test("a payment's line and a document's page open on top", () => {
  assert.deepEqual(recordOf(`/inbox?umsatz=${ID}`), { kind: PAYMENT, id: ID });
  assert.deepEqual(recordOf(`/documents/${ID}`), { kind: DOCUMENT, id: ID });
});

test("everything else stays a page change", () => {
  assert.equal(recordOf("/inbox"), null);
  assert.equal(recordOf(`/documents/${ID}#typisierung`), null, "a section of the page");
  assert.equal(recordOf(`/documents/${ID}?x=1`), null);
  assert.equal(recordOf("/documents/new"), null);
  assert.equal(recordOf("/documents"), null);
  assert.equal(recordOf(`/loans/${ID}`), null);
  assert.equal(recordOf(`https://example.org/documents/${ID}`), null);
});
