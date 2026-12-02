// Where Planung's places are since phase 10 wave 3 (a) (§7.9 (a), D288): Planung left the menu;
// its Budget and Reserve are Haushalt's tabs, „Anlegen“ is the foot of Haushalt › Budget („Was
// mit dem Rest passiert“), „Vermögen“ (the net worth on typed rates) is on Anlagen › Übersicht,
// and Immobilie on Anlagen › Immobilie. Since §7.10 (a) (D299) the panel „Annahmen“ is gone: the
// spending, income and one-off levers are Haushalt › Durchspielen, and the others sit beside the
// figure they act on, each saving on its own (the reserve target and the buffer in Reserve's
// panels since 33d v5, `#d-reserve-ziel` and `#d-reserve-puffer`; the rates on Anlagen `#rendite`).
// An old `#d-annahmen-<group>` link leads to the group's new place (`assumptionsHref`).
//
// Every old link still works: /planning is a redirect page that sends each URL through
// `planningTarget`, and a to-do whose href the server writes under rules/plan/ (those files feed
// rule_version(), so their hrefs stay as they are: `/planning?tab=haushalt`, its
// `#ausgaben-durchspielen`, and `/planning` for the property's scenario) is mapped by
// `planTodoTarget` where it is shown.

/** The groups of the former „Annahmen“ panel, which old links and to-dos still name. */
export const ASSUMPTION_GROUPS = ["reserve", "puffer", "einkommen", "zahlungen", "sparplaene", "rendite", "ausgaben"] as const;
export type AssumptionGroup = (typeof ASSUMPTION_GROUPS)[number];

/** The detail panel's kind „Annahmen“ had (lib/detailHash.ts): an old `#d-annahmen-<group>`
 * hash is sent to the group's new place. */
export const ASSUMPTIONS = "annahmen";

/** The levers beside their figures (§7.10 (a) 7): each an anchor that opened its form. The
 * reserve's two (`#reserve-ziel`, `#puffer`) are old hashes since 33d v5, sent to Reserve's panels
 * (`reserveOldHashTarget`); the rates' is still Anlagen's anchor. */
export const RESERVE_LEVER = "reserve-ziel";
export const BUFFER_LEVER = "puffer";
export const RATE_LEVER = "rendite";

/** Haushalt › Reserve's side panels (§7.14, mockup 33d v5): `#d-reserve-<panel>`. `reserve` the
 * main card's (frame 6), `konten` „Was zählt“ (7), `wege` the ways (8), `ziel` „Reserve-Ziel
 * ändern“ (9), `puffer` „Puffer ändern“ (9b). */
export const RESERVE_DETAIL = "reserve";
export const RESERVE_PANELS = ["reserve", "konten", "wege", "ziel", "puffer"] as const;
export type ReservePanel = (typeof RESERVE_PANELS)[number];

export function isReservePanel(value: string | null): value is ReservePanel {
  return value !== null && (RESERVE_PANELS as readonly string[]).includes(value);
}

/** Haushalt › Reserve with one of its panels open. */
export function reservePanelHref(panel: ReservePanel): string {
  return `/household?tab=reserve#d-${RESERVE_DETAIL}-${panel}`;
}

export function isAssumptionGroup(value: string | null): value is AssumptionGroup {
  return value !== null && (ASSUMPTION_GROUPS as readonly string[]).includes(value);
}

/** The Haushalt tabs (D288; Durchspielen since §7.10 (a), D299; Budget folded into Monat's
 * budget card and its panel since §7.14, mockup 33a). */
export const HOUSEHOLD_TABS = ["monat", "ziel", "reserve", "durchspielen"] as const;
export type HouseholdTab = (typeof HOUSEHOLD_TABS)[number];

/** The panel of Monat's budget card (§7.14, mockup 33a frame 10): `#d-monatsbudget-<part>`,
 * `offen` its top, `rest` „Was mit dem Rest passiert“; `puffer`, from before 33a v12, leads to
 * the buffer's form on Reserve (`HOUSEHOLD_BUFFER`). */
export const MONTH_BUDGET = "monatsbudget";
export const MONTH_BUDGET_PARTS = ["offen", "rest", "puffer"] as const;
export type MonthBudgetPart = (typeof MONTH_BUDGET_PARTS)[number];

export function isMonthBudgetPart(value: string | null): value is MonthBudgetPart {
  return value !== null && (MONTH_BUDGET_PARTS as readonly string[]).includes(value);
}

/** Haushalt › Monat (the month running) with the budget's panel open at `part`. */
export function householdBudgetHref(part: MonthBudgetPart = "offen"): string {
  return `/household#d-${MONTH_BUDGET}-${part}`;
}

/** What was Haushalt › Budget (`/household?tab=budget`): Monat with the budget's panel open. */
export const HOUSEHOLD_BUDGET = householdBudgetHref();
export const HOUSEHOLD_RESERVE = "/household?tab=reserve";
export const HOUSEHOLD_GOAL = "/household?tab=ziel";
/** „Euer Plan“ under Haushalt › Ziel (phase 10 §7.11 (h), D306). */
export const HOUSEHOLD_PLAN_PAGE = "/household/plan";
/** Haushalt › Durchspielen, the what-if (§7.10 (a), D299). */
export const HOUSEHOLD_PLAY = "/household?tab=durchspielen";
/** The buffer's form, „Puffer ändern“, a panel of Haushalt › Reserve (33d v5 frame 9b; an old
 * `#puffer` or `#d-monatsbudget-puffer` leads here). */
export const HOUSEHOLD_BUFFER = reservePanelHref("puffer");
/** „Reserve-Ziel ändern“, a panel of Haushalt › Reserve (33d v5 frame 9). */
export const HOUSEHOLD_RESERVE_TARGET = reservePanelHref("ziel");
/** The foot of Haushalt › Budget, what was Planung › Anlegen. */
export const REST_ANCHOR = "was-mit-dem-rest";
/** The net worth on typed rates on Anlagen › Übersicht, what was Planung › Vermögen. */
export const PROJECTION_ANCHOR = "annahme";

/** Where a group of the former panel „Annahmen“ is now (§7.10 (a), D299): the spending, income
 * and one-offs on Haushalt › Durchspielen, the reserve target and its accounts on Reserve, the
 * buffer and the savings plans on Budget, the rates on Anlagen. `_path` is the page the link was
 * written for; the place no longer depends on it. */
export function assumptionsHref(_path: string, group: AssumptionGroup): string {
  switch (group) {
    case "reserve":
      return HOUSEHOLD_RESERVE_TARGET;
    case "puffer":
    case "sparplaene":
      return HOUSEHOLD_BUFFER;
    case "rendite":
      return `/assets#${RATE_LEVER}`;
    case "einkommen":
    case "zahlungen":
    case "ausgaben":
      return HOUSEHOLD_PLAY;
  }
}

/** A hash Haushalt › Reserve had before 33d v5, as the panel it opens now: the old anchors
 * `#reserve-ziel` and `#puffer`, and the old card panels `#d-reservekarte-<card>` (the reserve,
 * „Anlegbar“ and the need, all now in the reserve's panel). Null for any other hash. */
export function reserveOldHashTarget(hash: string): string | null {
  if (hash === `#${RESERVE_LEVER}`) return HOUSEHOLD_RESERVE_TARGET;
  if (hash === `#${BUFFER_LEVER}`) return HOUSEHOLD_BUFFER;
  if (hash.startsWith("#d-reservekarte-")) return reservePanelHref("reserve");
  return null;
}

/** An old `#d-annahmen-<group>` hash (a bookmark, a link from before §7.10 (a)) as the group's
 * new place, or null for any other hash. */
export function staleAssumptionsTarget(hash: string, path: string): string | null {
  const prefix = `#d-${ASSUMPTIONS}-`;
  if (!hash.startsWith(prefix)) return null;
  const group = hash.slice(prefix.length);
  return assumptionsHref(path, isAssumptionGroup(group) ? group : "reserve");
}

/** The query parameters Anlagen › Immobilie reads: the property and the projection's levers. */
const PROPERTY_PARAMS = ["immobilie", "szenario", "wertsteigerung", "mieterhoehung", "verkauf"] as const;

/** Anlagen › Immobilie, keeping the property and its levers from an old Planung link. */
export function propertyPlanningHref(search?: URLSearchParams): string {
  const query = new URLSearchParams({ tab: "immobilie" });
  for (const name of PROPERTY_PARAMS) {
    const value = search?.get(name) ?? null;
    if (value !== null) query.set(name, value);
  }
  return `/assets?${query.toString()}`;
}

/** The hash an old Planung link carried, as a group of the „Annahmen“ panel: „Ausgaben
 * durchspielen“, „Weitere Annahmen“, and the old scenario sheet (`#d-scenario-…`), which opens at
 * the place's own group. */
function groupOfOldHash(hash: string, section: string | null): AssumptionGroup | null {
  if (hash === "#ausgaben-durchspielen") return "ausgaben";
  if (hash === "#weitere-annahmen") return "einkommen";
  if (hash.startsWith("#d-scenario-")) return section === "reserve" ? "reserve" : "ausgaben";
  return null;
}

/** Budget's own panels (the targets, a line's codes) keep their hash on Haushalt › Monat. */
function isBudgetPanelHash(hash: string): boolean {
  return hash.startsWith("#d-goals-") || hash.startsWith("#d-budget-");
}

/**
 * Where an old `/planning…` URL lands now (D266, §7.9 (a) 6): the bare route and `?section=budget`
 * (and phase 9's `?tab=haushalt`) on Haushalt › Budget, `reserve` on Haushalt › Reserve, `anlegen`
 * on Haushalt › Budget at „Was mit dem Rest passiert“, `vermoegen` on Anlagen › Übersicht at the
 * projection, `immobilie` and any link naming a property on Anlagen › Immobilie. `hash` is the
 * old URL's hash (`#ausgaben-durchspielen`, `#weitere-annahmen`, `#annahme`, the old scenario
 * sheet `#d-scenario-…`, Budget's `#d-goals-…` and `#d-budget-…`).
 */
export function planningTarget(search: URLSearchParams, hash = ""): string {
  const section = search.get("section");
  if (section === "immobilie" || (section === null && search.get("immobilie") !== null)) return propertyPlanningHref(search);
  if (section === "vermoegen") {
    return hash === `#${PROJECTION_ANCHOR}` || hash.startsWith("#d-scenario-")
      ? assumptionsHref("/assets", "rendite")
      : `/assets#${PROJECTION_ANCHOR}`;
  }
  const page = section === "reserve" ? HOUSEHOLD_RESERVE : HOUSEHOLD_BUDGET;
  const group = groupOfOldHash(hash, section);
  if (group) return assumptionsHref(page, group);
  if (isBudgetPanelHash(hash)) return `/household${hash}`;
  if (section === "anlegen") return householdBudgetHref("rest");
  return page;
}

/** A server to-do's href from rules/plan/ (left unchanged, D271): where it leads now. Phase 9's
 * `/planning?tab=haushalt` leads to the place of the group its code names, the bare `/planning`
 * is the property's scenario (`PROPERTY_HREF`) and leads to Anlagen › Immobilie. Any other href
 * is returned as it is. */
export function planTodoTarget(href: string, code: string, page: string): string {
  if (href === "/planning") return propertyPlanningHref();
  if (!href.startsWith("/planning")) return href;
  const [pathAndQuery, hash = ""] = href.split("#", 2);
  const query = new URLSearchParams(pathAndQuery!.split("?", 2)[1] ?? "");
  if (query.get("tab") === "haushalt") {
    const group = groupOfOldHash(hash ? `#${hash}` : "", null) ?? (code === "rate_missing" ? "rendite" : "reserve");
    return assumptionsHref(page, group);
  }
  return planningTarget(query, hash ? `#${hash}` : "");
}

/** Where an old `/household?tab=budget` URL lands (§7.14, mockup 33a): Monat with the budget's
 * panel open; Budget's own panels (`#d-budget-…`, `#d-goals-…`) and the budget's panel itself keep
 * their hash, „Was mit dem Rest passiert“ (`#was-mit-dem-rest`) opens its part of the panel, the
 * buffer (`#puffer`, `#d-monatsbudget-puffer`) its form on Reserve (33a v12), any other hash the
 * panel's top. */
export function oldBudgetTabTarget(hash: string): string {
  if (hash === `#${BUFFER_LEVER}` || hash === `#d-${MONTH_BUDGET}-puffer`) return HOUSEHOLD_BUFFER;
  if (isBudgetPanelHash(hash) || hash.startsWith(`#d-${MONTH_BUDGET}-`)) return `/household${hash}`;
  if (hash === `#${REST_ANCHOR}`) return householdBudgetHref("rest");
  return householdBudgetHref();
}
