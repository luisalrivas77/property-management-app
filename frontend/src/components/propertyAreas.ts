// The flat's areas as side panels on the Immobilien list (phase 10 §7.38, D522–D524; mockup
// 35d). Each area is a panel `#d-area-<property id>.<area>` that closes back to the list; an item
// inside an area is a panel on that panel whose id names the property too, so a reload or a
// shared link resolves it without the stack: `#d-cost-<property id>.<cost id>`,
// `#d-split-<property id>.<split id>`, `#d-kaufmeilen-<property id>`,
// `#d-plananteil-<property id>`. A unit is `#d-unit-<unit id>` (the list has every unit).
//
// The old property page `/properties/<id>?tab=…` (six sections, ten former tabs, `#card-…`,
// `#nebenkostenpauschalen`) is gone; `oldPropertyTarget` maps such a link to the panel it
// lands on (D524), and every link the app builds points at the list directly.

export const AREAS = [
  "stammdaten",
  "anteile",
  "einheiten",
  "mietverhaeltnisse",
  "pauschalen",
  "kauf",
  "checkliste",
  "dokumente",
  "verlauf",
  "protokoll",
] as const;

export type AreaKey = (typeof AREAS)[number];

export function isArea(value: string): value is AreaKey {
  return (AREAS as readonly string[]).includes(value);
}

/** The panel id of an area: `<property id>.<area>`. */
export function areaId(propertyId: string, area: AreaKey): string {
  return `${propertyId}.${area}`;
}

/** A property id and the rest after the first dot, or null. */
export function splitId(id: string | null): { propertyId: string; rest: string } | null {
  if (!id) return null;
  const dot = id.indexOf(".");
  if (dot <= 0) return null;
  return { propertyId: id.slice(0, dot), rest: id.slice(dot + 1) };
}

export function parseAreaId(id: string | null): { propertyId: string; area: AreaKey } | null {
  const parts = splitId(id);
  return parts && isArea(parts.rest) ? { propertyId: parts.propertyId, area: parts.rest } : null;
}

/** The link to an area's panel on the list. */
export function areaHref(propertyId: string, area: AreaKey): string {
  return `/properties#d-area-${encodeURIComponent(areaId(propertyId, area))}`;
}

/** The link to the flat's own panel (frame 2). */
export function flatHref(propertyId: string): string {
  return `/properties#d-property-${encodeURIComponent(propertyId)}`;
}

/** The old section keys and former tab keys of the property page, and the area each lands on;
 * null: the flat's own panel (Übersicht, Darlehen). */
const OLD_KEYS: Record<string, AreaKey | null> = {
  uebersicht: null,
  kauf: "kauf",
  darlehen: null,
  unterlagen: "checkliste",
  dokumente: "dokumente",
  verlauf: "verlauf",
  stammdaten: "stammdaten",
  eigentuemer: "anteile",
  einheiten: "einheiten",
  nebenkosten: "kauf",
  aufteilung: "kauf",
  protokoll: "protokoll",
  nebenkostenpauschalen: "pauschalen",
};

/**
 * Where an old link to `/properties/<id>` lands (D524): the hash first (`#card-<key>`,
 * `#nebenkostenpauschalen`, an old row hash `#d-cost-<id>` or `#d-split-<id>`), then `?tab=`,
 * then `?neu=1` (a property just created: its shares). `loan`: the `darlehen` key, which goes to
 * the loan's page when the flat has exactly one loan.
 */
export function oldPropertyTarget(
  propertyId: string,
  tab: string | null,
  hash: string,
  created: boolean,
): { kind: "area"; area: AreaKey } | { kind: "item"; hash: string; area: AreaKey } | { kind: "flat"; loan: boolean } {
  const row = /^#d-(cost|split)-(.+)$/.exec(hash);
  if (row) return { kind: "item", hash: `#d-${row[1]}-${encodeURIComponent(`${propertyId}.${decodeURIComponent(row[2] ?? "")}`)}`, area: "kauf" };
  const fromHash = hash.startsWith("#card-") ? hash.slice("#card-".length) : hash.startsWith("#") ? hash.slice(1) : "";
  for (const key of [fromHash, tab ?? ""]) {
    if (key in OLD_KEYS) {
      const area = OLD_KEYS[key];
      if (area) return { kind: "area", area };
      if (key === "darlehen") return { kind: "flat", loan: true };
      if (key === "uebersicht" && !created) return { kind: "flat", loan: false };
    }
  }
  if (created) return { kind: "area", area: "anteile" };
  return { kind: "flat", loan: false };
}
