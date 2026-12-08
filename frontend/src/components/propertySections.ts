// The links to a flat's areas that other screens build (a to-do's button, a tax warning's link).
// Until phase 10 §7.38 they named a card of the property page (`/properties/<id>?tab=…#card-…`,
// mockup 25); the property page is gone and each area is a side panel on the Immobilien list
// (D523), so the same card keys now lead to the area's panel. Old links in stored reminders and
// bookmarks are mapped by the redirect on `/properties/<id>` (D524, propertyAreas.ts).
import { type AreaKey, areaHref, flatHref } from "./propertyAreas";

/** A card, named by the key of the tab it was until phase 10. */
export type PropertyCard =
  | "stammdaten"
  | "eigentuemer"
  | "einheiten"
  | "nebenkosten"
  | "aufteilung"
  | "darlehen"
  | "unterlagen"
  | "dokumente"
  | "verlauf"
  | "protokoll";

/** Each card's area; null: the flat's own panel (Darlehen: its row opens the loan's page). */
const AREA_OF: Record<PropertyCard, AreaKey | null> = {
  stammdaten: "stammdaten",
  eigentuemer: "anteile",
  einheiten: "einheiten",
  nebenkosten: "kauf",
  aufteilung: "kauf",
  darlehen: null,
  unterlagen: "checkliste",
  dokumente: "dokumente",
  verlauf: "verlauf",
  protokoll: "protokoll",
};

/** The link to the panel of a flat's area that the card became. */
export function propertyCardHref(propertyId: string, card: PropertyCard): string {
  const area = AREA_OF[card];
  return area ? areaHref(propertyId, area) : flatHref(propertyId);
}
