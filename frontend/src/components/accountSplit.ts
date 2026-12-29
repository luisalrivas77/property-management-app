// Pure display/form helpers for the "Woher nehmen" proportional per-account investment split.
// All euro arithmetic stays on the server (D269); this module has zero app/DOM imports so it runs
// directly under `node --test --experimental-strip-types` (matching reserveView.ts).

export interface BufferRowRef {
  account_id: string;
  min_buffer: string;
}

export interface BufferPatch {
  account_id: string;
  min_buffer: string;
}

export function isPositiveDecimal(value: string | null | undefined): boolean {
  if (!value) return false;
  const num = Number(value);
  return Number.isFinite(num) && num > 0;
}

/** Seed a German-friendly editable euro field from a server Decimal string ("1000.00" → "1000,00"). */
export function formatEuroInput(value: string): string {
  const [intPart = "0", fracPart = "00"] = value.split(".");
  return `${intPart},${fracPart.padEnd(2, "0").slice(0, 2)}`;
}

/** Parse a non-negative German or dot-decimal euro string into canonical "1234.56", or null. */
export function parseNonNegativeEuro(raw: string): string | null {
  let text = raw.trim().replace(/\s+/g, "").replace(/€$/, "");
  if (text === "" || text.startsWith("-")) return null;
  if (text.includes(",")) {
    text = text.replaceAll(".", "").replace(",", ".");
  } else if (/^\d{1,3}(\.\d{3})+$/.test(text)) {
    text = text.replaceAll(".", "");
  }
  if (!/^\d+(\.\d+)?$/.test(text)) return null;
  const [intPart = "0", fracPart = ""] = text.split(".");
  if (fracPart.length > 2) return null;
  const normalizedInt = intPart.replace(/^0+(?=\d)/, "");
  return `${normalizedInt}.${fracPart.padEnd(2, "0")}`;
}

/** Build PATCH payloads for only those accounts whose minimum buffer changed. */
export function changedBufferPatches(
  rows: readonly BufferRowRef[],
  drafts: Record<string, string>,
): { ok: true; patches: BufferPatch[] } | { ok: false; invalidId: string } {
  const patches: BufferPatch[] = [];
  for (const row of rows) {
    const raw = drafts[row.account_id];
    if (raw === undefined) continue;
    const parsed = parseNonNegativeEuro(raw);
    if (parsed === null) return { ok: false, invalidId: row.account_id };
    if (parsed !== row.min_buffer) {
      patches.push({ account_id: row.account_id, min_buffer: parsed });
    }
  }
  return { ok: true, patches };
}

/** Clamp a server share percentage ("77.1") into 0..100 for CSS bar width only. */
export function shareBarPercent(sharePercent: string): number {
  const value = Number(sharePercent);
  if (!Number.isFinite(value) || value <= 0) return 0;
  return Math.min(100, value);
}

/** Which top state the "Woher nehmen" panel shows. */
export function splitSummaryMode(split: {
  combined_remaining: string;
  custom_total?: string | null | undefined;
}): "done" | "custom" | "combined" {
  if (split.custom_total != null) return "custom";
  if (!isPositiveDecimal(split.combined_remaining)) return "done";
  return "combined";
}
