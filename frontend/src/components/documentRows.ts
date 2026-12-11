// The Dokumente list's display rules (phase 10 §7.37, D504–D509), apart from the screen so that
// they are tested without a browser: `npm run test:unit`. Only what the list answer carries is
// read here; nothing is summed in euros (principle 1).

/** The part of a list row these rules read (a `DocumentListItem`). */
export interface RowFacts {
  id: string;
  received_at: string;
  typing?: { document_date?: string | null } | null;
  proposal_status?: string | null;
  waits_for_import?: boolean;
}

/** What a row says about itself, the first that holds (D506): a ready suggestion, a read that
 * failed, tenant data held back, a file waiting for „Auf Konto importieren“, a read in flight.
 * §7.46 (6), D633: a failed read of a file waiting for the import is that file's import, never
 * „Nicht lesbar“ (only a file nothing can read is). */
export type RowState = "ready" | "unreadable" | "blocked" | "import" | "reading" | null;

export function stateOf(row: RowFacts): RowState {
  if (row.proposal_status === "ready") return "ready";
  if (row.proposal_status === "failed") return row.waits_for_import ? "import" : "unreadable";
  if (row.proposal_status === "blocked_tenant_data") return "blocked";
  if (row.waits_for_import) return "import";
  if (row.proposal_status === "queued" || row.proposal_status === "running") return "reading";
  return null;
}

/** A flagged row never folds away (D507): something waits on it, or it is not typed yet. A
 * read in flight is shown with its chip but flags nothing (Q-O339). */
export function isFlagged(row: RowFacts): boolean {
  const state = stateOf(row);
  return (state !== null && state !== "reading") || !row.typing;
}

/** The day a row shows and is ordered by (D504, Q-O337): the document's own date when it is
 * typed with one, else the day it was received (Berlin's day). */
export function rowDay(row: RowFacts): string {
  const own = row.typing?.document_date;
  if (own) return own;
  return new Date(row.received_at).toLocaleDateString("sv-SE", { timeZone: "Europe/Berlin" });
}

/** Newest first by that day; the same day by the moment it was received, then by id. */
export function newestFirst<T extends RowFacts>(rows: readonly T[]): T[] {
  return [...rows].sort((a, b) => {
    const day = rowDay(b).localeCompare(rowDay(a));
    if (day !== 0) return day;
    const received = b.received_at.localeCompare(a.received_at);
    return received !== 0 ? received : b.id.localeCompare(a.id);
  });
}

/** A card with more than this many rows folds (D507). */
export const FOLD_ABOVE = 5;
/** The rows a folded card shows before its flagged rows. */
export const SHOWN_ROWS = 4;

/** The rows of a card shown while it is folded: the first four, and every flagged row in its
 * own place. Up to FOLD_ABOVE rows are all shown. */
export function shownRows<T extends RowFacts>(rows: readonly T[]): T[] {
  if (rows.length <= FOLD_ABOVE) return [...rows];
  return rows.filter((row, index) => index < SHOWN_ROWS || isFlagged(row));
}

/** What the main card counts from the one list answer (D509, Q-O338): the four never count a
 * document twice; a file waiting for the import counts under „zu importieren“ (§7.46 (6), D633). */
export function stateCounts(rows: readonly RowFacts[]): { ready: number; unreadable: number; toImport: number; open: number } {
  let ready = 0;
  let unreadable = 0;
  let toImport = 0;
  let open = 0;
  for (const row of rows) {
    const state = stateOf(row);
    if (state === "ready") ready += 1;
    else if (state === "unreadable") unreadable += 1;
    else if (state === "import") toImport += 1;
    else if (!row.typing) open += 1;
  }
  return { ready, unreadable, toImport, open };
}

/** Whether a card starts open (D508): a flagged row is in it. */
export function startsOpen(rows: readonly RowFacts[]): boolean {
  return rows.some(isFlagged);
}
