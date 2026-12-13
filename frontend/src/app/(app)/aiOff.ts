// What the bar „KI ist aus“ says (phase 10 §7.59 4, D668), apart from the screen so that it is
// tested without a browser: `npm run test:unit`. Only GET /api/ai/health's fields are read.

export type AiOffReason = "limit" | "auth" | "unreachable" | "error";

/** The part of GET /api/ai/health this reads (an `AiHealthView`). */
export interface AiHealthFacts {
  off: boolean;
  reason?: AiOffReason | null;
}

/** The reason the bar names, or null when the bar is not shown (the AI is on, or the health
 * could not be read). A bar without a reason says „Fehler beim Anbieter“. */
export function aiOffReason(health: AiHealthFacts | null): AiOffReason | null {
  if (health === null || !health.off) return null;
  return health.reason ?? "error";
}
