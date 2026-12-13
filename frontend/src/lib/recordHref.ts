// Which plain in-app hrefs name a record that opens on top (phase 10 §7.58,
// components/RecordPanels.tsx): pure, so node --test checks it.

export const PAYMENT = "zahlung";
export const DOCUMENT = "dokument";
export type RecordKind = typeof PAYMENT | typeof DOCUMENT;

const BASE = "http://app.invalid";

/** The record a plain in-app href names, when it is one that opens on top: Zu prüfen's line
 * (`/inbox?umsatz=<id>`) or a document's page (`/documents/<id>`, without an anchor or query: a
 * link to one of the page's sections stays a page change with the back bar). */
export function recordOf(href: string): { kind: RecordKind; id: string } | null {
  let url: URL;
  try {
    url = new URL(href, BASE);
  } catch {
    return null;
  }
  if (url.origin !== BASE || url.hash) return null;
  const line = url.pathname === "/inbox" ? url.searchParams.get("umsatz") : null;
  if (line) return { kind: PAYMENT, id: line };
  const document = /^\/documents\/([0-9A-Za-z-]+)$/.exec(url.pathname)?.[1];
  if (document && document !== "new" && !url.search) return { kind: DOCUMENT, id: document };
  return null;
}
