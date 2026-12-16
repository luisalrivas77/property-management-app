// What the app does with a server error that carries no Hausbuch error body (the proxy's own
// 502 or 504, a crashed or restarting container): one GET is asked again after a second, and
// the text names the status. Luis on his phone, 1 Dec 2026: Haushalt › Monat showed an error
// page where a moment later the same read answered. Pure and import-free, so `npm run
// test:unit` checks it without a browser (serverError.test.ts).

/** How long a GET waits before it is asked again after such an error. */
export const SERVER_ERROR_RETRY_MS = 1_000;

/** Whether a response is asked again once: only a read (GET, which changes nothing on the
 * server), only for a status of 500 or more, and only without the API's own error body (an
 * error the API answered with its envelope is its answer, and asking again would repeat it). A
 * POST, PUT, PATCH or DELETE is never repeated here: the server may have done it already. */
export function retriesServerError(method: string, status: number, hasErrorBody: boolean): boolean {
  return method.toUpperCase() === "GET" && status >= 500 && !hasErrorBody;
}

const NO_RETRY_PATH = /^\/api\/(elster\/certificate|tax\/\d{4}\/elster\/(send|belege\/(permission|permission-list|unlock|fetch)))$/;

/** Requests that carry an ELSTER PIN or submit a filing to ELSTER: never cloned for replay and
 * never retried, not even on 503 shutting_down (phase 12 D691, D695). */
export function neverRetried(url: string): boolean {
  let pathname = url;
  try {
    pathname = new URL(url, "http://localhost").pathname;
  } catch {
    return false;
  }
  return NO_RETRY_PATH.test(pathname);
}

/** A sentence with the HTTP status before its final period: „… gemeldet (HTTP 502).“ */
export function withHttpStatus(sentence: string, status: number): string {
  const base = sentence.endsWith(".") ? sentence.slice(0, -1) : sentence;
  return `${base} (HTTP ${status}).`;
}
