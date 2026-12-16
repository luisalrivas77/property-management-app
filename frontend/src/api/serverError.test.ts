// Unit tests of the server-error rules (serverError.ts): `npm run test:unit`.
import assert from "node:assert/strict";
import { test } from "node:test";

import { ERROR_TEXT_EN } from "../i18n/errors.ts";
import { neverRetried, retriesServerError, SERVER_ERROR_RETRY_MS, withHttpStatus } from "./serverError.ts";

test("a GET without an error body is asked again once on a status of 500 or more", () => {
  assert.equal(SERVER_ERROR_RETRY_MS, 1_000);
  for (const status of [500, 502, 503, 504]) assert.equal(retriesServerError("GET", status, false), true, String(status));
  assert.equal(retriesServerError("get", 502, false), true);
});

test("an error the API answered with its own body, a client error and a write are never repeated", () => {
  assert.equal(retriesServerError("GET", 500, true), false);
  assert.equal(retriesServerError("GET", 404, false), false);
  assert.equal(retriesServerError("GET", 499, false), false);
  for (const method of ["POST", "PUT", "PATCH", "DELETE"]) assert.equal(retriesServerError(method, 502, false), false, method);
});

test("the text names the status in both languages", () => {
  assert.equal(
    withHttpStatus("Der Server ist nicht erreichbar oder hat einen Fehler gemeldet.", 502),
    "Der Server ist nicht erreichbar oder hat einen Fehler gemeldet (HTTP 502).",
  );
  assert.equal(withHttpStatus(ERROR_TEXT_EN.noBody500, 504), "The server cannot be reached or reported an error (HTTP 504).");
  assert.equal(withHttpStatus("No period", 500), "No period (HTTP 500).");
});

test("ELSTER send and PIN-bearing routes are never cloned or retried (D691, D695)", () => {
  assert.equal(neverRetried("/api/tax/2026/elster/send"), true);
  assert.equal(neverRetried("http://localhost:3100/api/tax/2026/elster/send"), true);
  assert.equal(neverRetried("/api/elster/certificate"), true);
  assert.equal(neverRetried("/api/tax/2026/elster/belege/fetch"), true);
  assert.equal(neverRetried("/api/tax/2026/elster/belege/permission"), true);
  assert.equal(neverRetried("/api/tax/2026/elster/belege/permission-list"), true);
  assert.equal(neverRetried("/api/tax/2026/elster/belege/unlock"), true);
  assert.equal(neverRetried("/api/tax/2026/elster/validate"), false);
  assert.equal(neverRetried("/api/tax/2026/elster/confirm"), false);
  assert.equal(neverRetried("/api/workspace/settings"), false);
});
