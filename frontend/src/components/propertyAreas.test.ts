import assert from "node:assert/strict";
import { test } from "node:test";

import { areaHref, flatHref, oldPropertyTarget, parseAreaId, splitId } from "./propertyAreas.ts";

const P = "11111111-2222-3333-4444-555555555555";

test("an area's panel id names the property and the area, and parses back", () => {
  assert.equal(areaHref(P, "kauf"), `/properties#d-area-${P}.kauf`);
  assert.equal(flatHref(P), `/properties#d-property-${P}`);
  assert.deepEqual(parseAreaId(`${P}.pauschalen`), { propertyId: P, area: "pauschalen" });
  assert.equal(parseAreaId(`${P}.unknown`), null);
  assert.equal(parseAreaId(P), null);
  assert.deepEqual(splitId(`${P}.abc`), { propertyId: P, rest: "abc" });
});

test("old section and tab keys land on their area (D524)", () => {
  assert.deepEqual(oldPropertyTarget(P, "kauf", "", false), { kind: "area", area: "kauf" });
  assert.deepEqual(oldPropertyTarget(P, "nebenkosten", "", false), { kind: "area", area: "kauf" });
  assert.deepEqual(oldPropertyTarget(P, "unterlagen", "", false), { kind: "area", area: "checkliste" });
  assert.deepEqual(oldPropertyTarget(P, "dokumente", "", false), { kind: "area", area: "dokumente" });
  assert.deepEqual(oldPropertyTarget(P, "eigentuemer", "", false), { kind: "area", area: "anteile" });
});

test("a card hash wins over the section; the flat-rate anchor opens Nebenkostenpauschalen", () => {
  assert.deepEqual(oldPropertyTarget(P, "uebersicht", "#card-einheiten", false), { kind: "area", area: "einheiten" });
  assert.deepEqual(oldPropertyTarget(P, "kauf", "#card-aufteilung", false), { kind: "area", area: "kauf" });
  assert.deepEqual(oldPropertyTarget(P, null, "#nebenkostenpauschalen", false), { kind: "area", area: "pauschalen" });
});

test("an old row hash opens the row's panel with the property in its id", () => {
  assert.deepEqual(oldPropertyTarget(P, "kauf", "#d-cost-abc", false), { kind: "item", hash: `#d-cost-${P}.abc`, area: "kauf" });
});

test("Darlehen asks for the loan page; Übersicht and nothing open the flat; a new property its shares", () => {
  assert.deepEqual(oldPropertyTarget(P, "darlehen", "", false), { kind: "flat", loan: true });
  assert.deepEqual(oldPropertyTarget(P, "uebersicht", "", false), { kind: "flat", loan: false });
  assert.deepEqual(oldPropertyTarget(P, null, "", false), { kind: "flat", loan: false });
  assert.deepEqual(oldPropertyTarget(P, "uebersicht", "#card-eigentuemer", true), { kind: "area", area: "anteile" });
  assert.deepEqual(oldPropertyTarget(P, "uebersicht", "", true), { kind: "area", area: "anteile" });
});
