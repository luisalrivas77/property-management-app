// The colours a kit component can be given (phase 10 §7.14): each names a `--kit-*` token of
// globals.css (light and dark), read by kit.css through the class `k-tone-<tone>`. A screen
// names a tone, never a colour.

/** up / down: gains and losses; warn: something to do; go: a link onwards; accent: the app's
 * green; muted: no state; kp, kf, kc, kb: the kinds of 33k (property, funds, crypto, bank);
 * c…: the spending groups of 33b–33d; cn, cw, cs, co: the budget classes of 33a (Notwendiges,
 * Wünsche, Sparen, Einmaliges); cha, cab: two more categories of 33a frame 17; cfa … csp: the
 * spending groups no mockup colours (family, health, other, home, electronics, online shopping,
 * fees, gifts, family transfers, work, sport); cpc: Friseur & Körperpflege since Drogerie took
 * cdr (phase 10 D671); eve, eva, evg, evk: the planned events of
 * phase 10 §7.25 (Elternzeit, Anschaffung, Gehalt, Kosten; mockup 34). */
export type Tone =
  | "up"
  | "down"
  | "warn"
  | "go"
  | "accent"
  | "muted"
  | "kp"
  | "kf"
  | "kc"
  | "kb"
  | "cwo"
  | "cle"
  | "ces"
  | "cmo"
  | "cre"
  | "cve"
  | "ckl"
  | "cfr"
  | "cdr"
  | "cn"
  | "cw"
  | "cs"
  | "co"
  | "cha"
  | "cab"
  | "cfa"
  | "che"
  | "cot"
  | "cho"
  | "cel"
  | "con"
  | "cfe"
  | "cge"
  | "cft"
  | "cwe"
  | "csp"
  | "cpc"
  | "eve"
  | "eva"
  | "evg"
  | "evk";

/** The verdict a word or dot shows (33k): good „Sehr gut“, ok „Gut“, strained „Angespannt“,
 * none: no mark yet. */
export type Status = "good" | "ok" | "strained" | "none";

export function toneClass(tone: Tone | undefined): string {
  return tone ? `k-tone-${tone}` : "";
}

export function statusClass(status: Status): string {
  return `k-status-${status}`;
}

/** Class names joined, the empty ones left out. */
export function cx(...names: (string | false | null | undefined)[]): string {
  return names.filter(Boolean).join(" ");
}
