/** Display helpers for saved payee/subscription names (phase 10 §7.55 3, D660).
 *  Original bank statement text is kept untouched and shown subtly when it differs. */

export function differsFromBank(
  clean: string | null | undefined,
  raw: string | null | undefined,
): boolean {
  const c = clean?.trim();
  const r = raw?.trim();
  return Boolean(c && r && c.toLocaleLowerCase("de") !== r.toLocaleLowerCase("de"));
}
