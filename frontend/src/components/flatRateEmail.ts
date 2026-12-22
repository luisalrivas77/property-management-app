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

function enclosureSentences(deList: string, enList: string, combinedPdf: boolean): { de: string; en: string } {
  if (combinedPdf) {
    return {
      de: `Alle Einzelheiten sowie die Nachweise (${deList}) finden Sie im angehängten PDF.`,
      en: `Please see the attached PDF for details and supporting documents (${enList}).`,
    };
  }
  return {
    de: `Alle Einzelheiten finden Sie im angehängten PDF-Schreiben sowie in den beigefügten Nachweisen (${deList}).`,
    en: `Please see the attached PDF letter and supporting documents (${enList}) for details.`,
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
  const cleanedEnclosures = (input.enclosureLabels ?? []).map((label) => label.trim()).filter(Boolean);
  const combinedPdf = Boolean(input.combinedPdf);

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

  if (cleanedEnclosures.length === 0) {
    const { body, mailtoHref } = compose(
      "Alle Einzelheiten und Belege finden Sie im angehängten PDF-Schreiben.",
      "Please see the attached PDF for details.",
    );
    return { recipients, subject, body, mailtoHref };
  }

  let candidate = compose(
    ...(() => {
      const joined = cleanedEnclosures.join(", ");
      const s = enclosureSentences(joined, joined, combinedPdf);
      return [s.de, s.en] as const;
    })(),
  );
  if (candidate.mailtoHref.length <= MAX_MAILTO_LENGTH) {
    return { recipients, subject, ...candidate };
  }

  for (let keep = cleanedEnclosures.length - 1; keep >= 1; keep -= 1) {
    const remaining = cleanedEnclosures.length - keep;
    const prefix = cleanedEnclosures.slice(0, keep).join(", ");
    const s = enclosureSentences(`${prefix}, + ${remaining} weitere`, `${prefix}, + ${remaining} more`, combinedPdf);
    candidate = compose(s.de, s.en);
    if (candidate.mailtoHref.length <= MAX_MAILTO_LENGTH) {
      return { recipients, subject, ...candidate };
    }
  }

  const count = cleanedEnclosures.length;
  const fallback = enclosureSentences(
    count === 1 ? "1 Nachweis" : `${count} Nachweise`,
    count === 1 ? "1 document" : `${count} documents`,
    combinedPdf,
  );
  candidate = compose(fallback.de, fallback.en);
  return { recipients, subject, ...candidate };
}
