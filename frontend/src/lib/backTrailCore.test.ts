import assert from "node:assert/strict";
import { test } from "node:test";

import { barOrigin, isJump, MAX_ORIGINS, ORIGIN_TTL_MS, pushOrigin, settle, type Origin } from "./backTrailCore.ts";

const at = 1_000_000;
const place = (url: string, extra: Partial<Origin> = {}): Origin => ({ url, stack: [], titles: [], scrollY: 0, label: url, at, ...extra });

test("the bar offers the newest place while another page is shown", () => {
  const list = pushOrigin([], place("/household?monat=2026-11"));
  assert.equal(barOrigin(list, "/household?tab=reserve")?.url, "/household?monat=2026-11");
  // back where the jump left: no bar
  assert.equal(barOrigin(list, "/household?monat=2026-11"), null);
  assert.equal(barOrigin([], "/"), null);
});

test("reaching a place again drops it and every later jump", () => {
  const list = [place("/a"), place("/b"), place("/c")];
  assert.deepEqual(
    settle(list, "/b", at).map((o) => o.url),
    ["/a"],
  );
  assert.deepEqual(
    settle(list, "/x", at).map((o) => o.url),
    ["/a", "/b", "/c"],
  );
  assert.equal(settle(list, "/x", at), list, "unchanged list keeps its identity");
});

test("old places are forgotten", () => {
  const list = [place("/old", { at: at - ORIGIN_TTL_MS - 1 }), place("/new")];
  assert.deepEqual(
    settle(list, "/x", at).map((o) => o.url),
    ["/new"],
  );
});

test("a long chain keeps its newest places", () => {
  let list: Origin[] = [];
  for (let n = 0; n < MAX_ORIGINS + 3; n += 1) list = pushOrigin(list, place(`/p${n}`));
  assert.equal(list.length, MAX_ORIGINS);
  assert.equal(list.at(-1)?.url, `/p${MAX_ORIGINS + 2}`);
});

test("a jump is another page or another query, never a hash or a file", () => {
  const here = { origin: "http://app", pathname: "/household", search: "?monat=2026-11" };
  assert.equal(isJump(here, new URL("http://app/household?tab=reserve")), true);
  assert.equal(isJump(here, new URL("http://app/assets")), true);
  assert.equal(isJump(here, new URL("http://app/household?monat=2026-11#d-zahlung-1")), false);
  assert.equal(isJump(here, new URL("http://app/api/documents/1/original")), false);
  assert.equal(isJump(here, new URL("http://other/assets")), false);
});
