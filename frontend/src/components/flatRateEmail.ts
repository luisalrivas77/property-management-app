// Pure email draft builder for the flat-rate operating-cost letter (D155 (7)).
// Zero JSX and zero `@/` imports so Node `--experimental-strip-types` unit tests run directly.

const SAFE_EMAIL = /^[^\s,;<>?"'\\/\r\n@]+@[^\s,;<>?"'\\/\r\n@]+\.[^\s,;<>?"'\\/\r\n@]+$/;
const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})$/;
const DECIMAL = /^(-?)(\d+)(?:\.(\d+))?$/;

export interface FlatRateEmailDraftInput {
  kind: "raise" | "lower";
  unitLabel: string;
  pauschale: string;
  newPauschale: string;
  newTotal: string;
  startsOn: string;
  tenantNames: readonly string[];
  tenantEmails: readonly string[];
  senderName: string;
  enclosureLabels?: readonly string[];
  combinedPdf?: boolean;
  separateEnclosureLabels?: readonly string[];
}

export interface FlatRateEmailDraft {
  recipients: string[];
  subject: string;
  body: string;
  mailtoHref: string;
}

/** Trim, validate against RFC/header-injection characters, and deduplicate case-insensitively. */
export function safeMailtoRecipients(emails: readonly string[]): string[] {
  const result: string[] = [];
  const seen = new Set<string>();
  for (const raw of emails) {
    const cleaned = raw.trim();
    if (!cleaned || !SAFE_EMAIL.test(cleaned)) continue;
    const key = cleaned.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    result.push(cleaned);
  }
  return result;
}

/** Format an ISO date ("2030-03-01") as German DD.MM.YYYY ("01.03.2030"). */
export function formatGermanDate(isoDate: string): string {
  const trimmed = isoDate.trim();
  const match = ISO_DATE.exec(trimmed);
  if (!match) return isoDate;
  const [, year, month, day] = match;
  return `${day}.${month}.${year}`;
}

/** Format a backend decimal string ("122.00" -> "122,00 €", "1234.50" -> "1.234,50 €"). */
export function formatGermanMoney(amount: string): string {
  const trimmed = amount.trim();
  const match = DECIMAL.exec(trimmed);
  if (!match) return amount;
  const [, sign = "", int = "", frac = ""] = match;
  const fraction = frac.padEnd(2, "0");
  const grouped = int.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  return `${sign}${grouped},${fraction} €`;
}

function joinDe(names: readonly string[]): string {
  const cleaned = names.map((name) => name.trim()).filter(Boolean);
  if (cleaned.length < 2) return cleaned[0] ?? "";
  return `${cleaned.slice(0, -1).join(", ")} und ${cleaned[cleaned.length - 1]}`;
}

const MAX_MAILTO_LENGTH = 1950;

function makeMailtoHref(recipients: readonly string[], subject: string, body: string): string {
  return `mailto:${recipients.join(",")}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body.replace(/\r?\n/g, "\r\n"))}`;
}

/** Pick the richest subset of created files the browser reports it can share. */
export function selectShareableFiles(
  files: readonly File[],
  canShare: (candidate: File[]) => boolean,
): File[] {
  if (files.length === 0) return [];
  const all = [...files];
  if (canShare(all)) return all;
  const pdfs = all.filter((file) => file.type === "application/pdf");
  if (pdfs.length > 1 && pdfs.length < all.length && canShare(pdfs)) return pdfs;
  const first = all[0];
  if (first && canShare([first])) return [first];
  return [];
}

function cleanLabels(labels: readonly string[] | undefined): string[] {
  return (labels ?? []).map((label) => label.trim()).filter(Boolean);
}

function countLabelDe(count: number): string {
  return count === 1 ? "1 Nachweis" : `${count} Nachweise`;
}

function countLabelEn(count: number): string {
  return count === 1 ? "1 document" : `${count} documents`;
}

function formatSlice(items: readonly string[], keep: number, lang: "de" | "en"): string {
  if (keep <= 0) return lang === "de" ? countLabelDe(items.length) : countLabelEn(items.length);
  if (keep >= items.length) return items.join(", ");
  const remaining = items.length - keep;
  return `${items.slice(0, keep).join(", ")}, + ${remaining} ${lang === "de" ? "weitere" : "more"}`;
}

function enclosureSentences(
  mainCount: number,
  mainDe: string,
  mainEn: string,
  sepCount: number,
  sepDe: string,
  sepEn: string,
  combinedPdf: boolean,
): { de: string; en: string } {
  if (combinedPdf && mainCount > 0 && sepCount > 0) {
    const deMain = mainCount === 1 ? "den Nachweis" : "die Nachweise";
    const deSep = sepCount === 1 ? "der weitere Nachweis" : "die weiteren Nachweise";
    const deVerb = sepCount === 1 ? "liegt" : "liegen";
    const enMain = mainCount === 1 ? "document" : "documents";
    const enSep = sepCount === 1 ? "document is" : "documents are";
    return {
      de: `Alle Einzelheiten sowie ${deMain} (${mainDe}) finden Sie im angehängten PDF; ${deSep} (${sepDe}) ${deVerb} separat bei.`,
      en: `Please see the attached PDF for details and supporting ${enMain} (${mainEn}); the additional supporting ${enSep} attached separately (${sepEn}).`,
    };
  }
  if (combinedPdf && mainCount > 0) {
    return {
      de: `Alle Einzelheiten sowie ${mainCount === 1 ? "den Nachweis" : "die Nachweise"} (${mainDe}) finden Sie im angehängten PDF.`,
      en: `Please see the attached PDF for details and supporting ${mainCount === 1 ? "document" : "documents"} (${mainEn}).`,
    };
  }
  const count = mainCount > 0 ? mainCount : sepCount;
  const deList = mainCount > 0 ? mainDe : sepDe;
  const enList = mainCount > 0 ? mainEn : sepEn;
  return {
    de: `Alle Einzelheiten finden Sie im angehängten PDF-Schreiben sowie ${count === 1 ? "im beigefügten Nachweis" : "in den beigefügten Nachweisen"} (${deList}).`,
    en: `Please see the attached PDF letter and supporting ${count === 1 ? "document" : "documents"} (${enList}) for details.`,
  };
}

/** Build the bilingual German + English summary email draft and RFC 6068 mailto: URI. */
export function buildFlatRateEmailDraft(input: FlatRateEmailDraftInput): FlatRateEmailDraft {
  const recipients = safeMailtoRecipients(input.tenantEmails);
  const unit = input.unitLabel.trim();
  const isRaise = input.kind === "raise";
  const subject = isRaise
    ? `Erhöhung der Nebenkostenpauschale – ${unit}`
    : `Herabsetzung der Nebenkostenpauschale – ${unit}`;

  const joinedNames = joinDe(input.tenantNames);
  const greeting = joinedNames ? `Hallo ${joinedNames},` : "Guten Tag,";

  const startsOn = formatGermanDate(input.startsOn);
  const pauschale = formatGermanMoney(input.pauschale);
  const newPauschale = formatGermanMoney(input.newPauschale);
  const newTotal = formatGermanMoney(input.newTotal);

  const sender = input.senderName.trim();
  const signOff = sender ? `Viele Grüße\n${sender}` : "Viele Grüße";

  const deAction = isRaise ? "Erhöhung" : "Herabsetzung";
  const enAction = isRaise ? "increase" : "reduction";
  const rawMain = cleanLabels(input.enclosureLabels);
  const rawSeparate = cleanLabels(input.separateEnclosureLabels);
  const combinedPdf = Boolean(input.combinedPdf);
  const mainEnclosures = combinedPdf ? rawMain : [...rawMain, ...rawSeparate];
  const separateEnclosures = combinedPdf ? rawSeparate : [];

  const compose = (deSentence: string, enSentence: string): { body: string; mailtoHref: string } => {
    const body = [
      greeting,
      "",
      `anbei erhalten Sie das Schreiben zur ${deAction} der Nebenkostenpauschale für ${unit}.`,
      "",
      `Ab dem ${startsOn} beträgt die monatliche Nebenkostenpauschale ${newPauschale} (bisher ${pauschale}). Die neue monatliche Gesamtmiete beträgt damit ${newTotal}. ${deSentence}`,
      "",
      signOff,
      "",
      "---",
      "English summary (for information):",
      `Attached is the letter regarding the ${enAction} of the flat-rate service charge (Nebenkostenpauschale) for ${unit}. From ${startsOn}, the monthly flat rate will be ${newPauschale} (previously ${pauschale}), bringing the total monthly rent to ${newTotal}. ${enSentence}`,
    ].join("\n");
    return { body, mailtoHref: makeMailtoHref(recipients, subject, body) };
  };

  if (mainEnclosures.length === 0 && separateEnclosures.length === 0) {
    const { body, mailtoHref } = compose(
      "Alle Einzelheiten und Belege finden Sie im angehängten PDF-Schreiben.",
      "Please see the attached PDF for details.",
    );
    return { recipients, subject, body, mailtoHref };
  }

  let keepMain = mainEnclosures.length;
  let keepSep = separateEnclosures.length;
  const render = (km: number, ks: number) => {
    const s = enclosureSentences(
      mainEnclosures.length,
      formatSlice(mainEnclosures, km, "de"),
      formatSlice(mainEnclosures, km, "en"),
      separateEnclosures.length,
      formatSlice(separateEnclosures, ks, "de"),
      formatSlice(separateEnclosures, ks, "en"),
      combinedPdf,
    );
    return compose(s.de, s.en);
  };

  let candidate = render(keepMain, keepSep);
  while (candidate.mailtoHref.length > MAX_MAILTO_LENGTH && (keepMain > 1 || keepSep > 1)) {
    if (keepMain >= keepSep && keepMain > 1) keepMain -= 1;
    else if (keepSep > 1) keepSep -= 1;
    candidate = render(keepMain, keepSep);
  }
  if (candidate.mailtoHref.length > MAX_MAILTO_LENGTH) {
    candidate = render(0, 0);
  }
  return { recipients, subject, ...candidate };
}
