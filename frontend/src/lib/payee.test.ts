import assert from "node:assert/strict";
import { test } from "node:test";

import { differsFromBank } from "./payee.ts";

test("differsFromBank compares clean name and raw bank text ignoring case and outer spaces", () => {
  assert.equal(differsFromBank("Spotify", "SPOTIFY AB"), true);
  assert.equal(differsFromBank("Spotify", "  spotify "), false);
  assert.equal(differsFromBank("Spotify", "SPOTIFY"), false);
  assert.equal(differsFromBank(null, "SPOTIFY AB"), false);
  assert.equal(differsFromBank("Spotify", null), false);
  assert.equal(differsFromBank("   ", "SPOTIFY AB"), false);
});
