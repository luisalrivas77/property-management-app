// Haushalt › Ziel's display decisions (phase 10 §7.14, mockup 33c v17), kept out of the
// components like reserveView.ts: which card a path state gets, its colour, which of the
// server's actions fills a checklist row, and whether a calculation's "=" row holds. Nothing here
// makes a euro figure: a month count between two months the server sent is a count, and
// `diffHolds` only checks the server's parts against its total (D269).
import type { components } from "@/api/types";

import type { Tone } from "./kit";
import { sumsTo } from "./reserveView";

type GoalWord = components["schemas"]["GoalWord"];
type GoalPath = components["schemas"]["GoalPath"];
type GoalPathAction = components["schemas"]["GoalPathAction"];
type GoalPathState = components["schemas"]["GoalPathState"];
type PlanRisks = components["schemas"]["PlanRisks"];

/** The goal card's edge in its word's colour (33c v15): green Auf Kurs, blue Machbar, amber
 * Ehrgeizig, red Kaum erreichbar, the app's green without a word. */
export function wordTone(word: GoalWord | null | undefined): Tone {
  switch (word) {
    case "on_track":
      return "up";
    case "feasible":
      return "go";
    case "ambitious":
      return "warn";
    case "hardly":
      return "down";
    default:
      return "accent";
  }
}

/** A plan is shown only when it reaches the goal (33c v13, Luis: no plan for an unrealistic
 * goal): Auf Kurs and the two Machbar states. */
export function hasPlan(state: GoalPathState): boolean {
  return state === "on_track" || state === "doable_rates" || state === "doable_return";
}

/** The server's action of a kind, or null. */
export function actionOf(path: GoalPath, kind: GoalPathAction["kind"]): GoalPathAction | null {
  return (path.actions ?? []).find((action) => action.kind === kind) ?? null;
}

/** Months from `from` to `to` ("2031-04" → "2031-12" is 8); a count, never money. */
export function monthsBetween(from: string, to: string): number {
  const at = (month: string) => Number(month.slice(0, 4)) * 12 + Number(month.slice(5, 7));
  return at(to) - at(from);
}

/** The month of a day or a month ("2027-03-31" → "2027-03"). */
export function monthOf(value: string): string {
  return value.slice(0, 7);
}

function negate(value: string): string {
  return value.startsWith("-") ? value.slice(1) : `-${value}`;
}

/** Whether a − b = result holds to the cent for the server's three figures: the panel draws its
 * "=" row only then (reserveView.sumsTo), so it never shows a difference that does not add up. */
export function diffHolds(a: string | null | undefined, b: string | null | undefined, result: string | null | undefined): boolean {
  if (a == null || b == null) return false;
  return sumsTo([a, negate(b)], result);
}

/** The largest delay of the three risks in whole months (a count of the server's counts). */
export function largestDelay(risks: PlanRisks): number | null {
  const delays = [risks.weak_markets, risks.income_gap, risks.repair]
    .filter((risk) => risk.available)
    .map((risk) => risk.delay_months)
    .filter((n): n is number => n != null);
  return delays.length > 0 ? Math.max(...delays) : null;
}
