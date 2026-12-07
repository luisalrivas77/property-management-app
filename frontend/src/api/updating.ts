// Phase 10 §7.34 (b), D447: while the household's background jobs write (an import's matching,
// a wallet sync), the API may answer a page's read with the last figures and the header
// X-Hausbuch-Updating: 1. This remembers which reads of the current page were answered so;
// a later answer to the same read without the header (the jobs are done) takes it back, and
// a new page starts empty. The layout shows one line „Wird aktualisiert …“ while any is.
export const UPDATING_HEADER = "X-Hausbuch-Updating";

const updatingReads = new Set<string>();
const listeners = new Set<() => void>();

function changed(): void {
  for (const listener of listeners) listener();
}

/** A GET's answer arrived: `updating` when it carried the header. */
export function noteAnswer(url: string, updating: boolean): void {
  const had = updatingReads.has(url);
  if (updating && !had) updatingReads.add(url);
  else if (!updating && had) updatingReads.delete(url);
  else return;
  changed();
}

/** A new page: the previous page's reads no longer count. */
export function clearUpdating(): void {
  if (updatingReads.size === 0) return;
  updatingReads.clear();
  changed();
}

export function isUpdating(): boolean {
  return updatingReads.size > 0;
}

export function subscribeUpdating(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}
