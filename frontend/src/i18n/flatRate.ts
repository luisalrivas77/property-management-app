// The Nebenkostenpauschale rise test outside Planung (components/flatRate.tsx): its to-dos, the
// buttons and the form for the letter to a tenant. German first, English beside it (glossary.md).
// The letter itself is a paper for the tenant and stays German (the backend renders it).
import { defineMessages } from "./core";

export const flatRateText = defineMessages({
  de: {
    notAdvice:
      "Ob und ab wann eine Pauschale steigt oder sinkt, entscheidet § 560 BGB; die erste Erhöhung lohnt eine Prüfung beim Vermieterverein.",
    since: (date: string) => `seit die Pauschale am ${date} festgelegt wurde`,
    raiseText: (since: string, reasons: string, rise: string, earliest: string, planStart: string, notAdvice: string) =>
      `Die umlagefähigen Kosten der Wohnung sind gestiegen, ${since}${reasons ? ` (${reasons})` : ""}. ` +
      `Auf dieses Zimmer entfallen ${rise} pro Monat; frühester Beginn ist der ` +
      `${earliest}, wenn das Schreiben diesen Monat zugeht.${planStart} ` +
      `„Schreiben erstellen“ macht den Brief an den Mieter, „Mietänderung“ trägt die neue Pauschale ein. ${notAdvice}`,
    lowerText: (since: string, reasons: string, fall: string, fellOn: string, notAdvice: string) =>
      `Die umlagefähigen Kosten der Wohnung sind gesunken, ${since}${reasons ? ` (${reasons})` : ""}. ` +
      `Die Pauschale dieses Zimmers sinkt um ${fall} pro Monat, ab dem ${fellOn}, ` +
      `und der Mieter ist unverzüglich zu informieren (§ 560 Abs. 3 BGB). ` +
      `„Schreiben erstellen“ macht den Brief, „Mietänderung“ trägt die neue Pauschale ein. ${notAdvice}`,
    todoTitle: (unit: string, raise: boolean) => `Nebenkostenpauschale ${unit} ${raise ? "kann steigen" : "senken"}`,
    planStart: (date: string) =>
      ` Die höheren Kosten gelten laut Wirtschaftsplan ab dem ${date}; früher beginnt die Erhöhung nicht. ` +
      "Ob eine beschlossene, aber noch nicht fällige Erhöhung schon jetzt erklärt werden darf, entscheidet § 560 BGB; das kann der Vermieterverein beurteilen.",
    planFallback: (date: string) => `Wirtschaftsplan ab ${date}`,
    passableTodoTitle: (plan: string) => `Umlagefähigen Anteil im ${plan} eintragen`,
    passableTodoText: (date: string) =>
      `Der Wirtschaftsplan gilt ab dem ${date}. Hausbuch kennt daraus nur das ganze Hausgeld, nicht den Teil, ` +
      `den Mieter über die Nebenkostenpauschale tragen. Ohne diesen Teil schlägt Hausbuch keine Änderung der Pauschale vor. ` +
      `„Anteil eintragen“ sagt, wo er im Wirtschaftsplan steht.`,
    passableButton: "Anteil eintragen",
    passableTitle: (plan: string) => `Umlagefähiger Anteil: ${plan}`,
    openPlan: "Wirtschaftsplan öffnen",
    passableIntro: (plan: string, date: string, total: string | null) =>
      `${plan}, gültig ab ${date}${total ? `, Hausgeld ${total} pro Monat` : ""}. ` +
      `Gesucht ist der Teil des Hausgelds, den ihr auf Mieter umlegen dürft.`,
    passableWhere1:
      "Im Einzelwirtschaftsplan eurer Wohnung die Summe der Zeilen, die als „umlagefähig“ oder „umlegbar“ markiert sind (oft: „davon umlagefähige Kosten“).",
    passableWhere2: "Steht dort ein Jahresbetrag, teilt ihn durch 12.",
    passableWhere3:
      "Nicht dazu gehören die Rücklage (Erhaltungsrücklage), die Verwaltervergütung, Bankgebühren und Instandhaltung.",
    passableWhere4:
      "Steht im Plan nur ein Betrag wie „Vorschuss auf Bewirtschaftung“ ohne Aufteilung, bittet die Hausverwaltung um den Einzelwirtschaftsplan mit den umlagefähigen Kosten eurer Wohnung und tragt den Betrag dann hier ein. Das ganze Hausgeld ist es nicht.",
    passableLabel: "Umlagefähiger Anteil (€ pro Monat)",
    passableDescription:
      "Wird als von Hand ergänzte Fassung der Angaben zum Wirtschaftsplan gespeichert; das Dokument selbst bleibt unverändert. Höchstens das Hausgeld ohne Rücklage.",
    save: "Speichern",
    saving: "Speichert …",
    decidedNotDue:
      "Die höheren Kosten sind beschlossen, aber noch nicht fällig. Ob die Erhöhung schon jetzt erklärt werden darf, entscheidet § 560 BGB; das kann der Vermieterverein beurteilen.",
    joined: (names: string[]) =>
      names.length < 2 ? (names[0] ?? "") : `${names.slice(0, -1).join(", ")} und ${names[names.length - 1]}`,
    conflictTodoTitle: (plans: string) => `Umlagefähigen Anteil klären: ${plans}`,
    conflictTodoText: (date: string, parts: string) =>
      `Diese Wirtschaftspläne gelten beide ab dem ${date}, nennen aber verschiedene umlagefähige Anteile (${parts}). ` +
      `Hausbuch wählt keinen davon aus und schlägt deshalb keine Änderung der Pauschale vor. ` +
      `„Anteil eintragen“ nimmt den richtigen Betrag und trägt ihn in beide ein.`,
    openNamedPlan: (plan: string) => `${plan} öffnen`,
    passableIntoEach: "Der Betrag wird in jeden dieser Wirtschaftspläne eingetragen, damit sie übereinstimmen.",
    rentChange: "Mietänderung",
    costsAndSources: "Kosten und Quellen ansehen",
    writeLetter: "Schreiben erstellen",
    letterTitle: "Schreiben an den Mieter",
    dateRequired: "Bitte das Datum eingeben.",
    senderRequired: "Bitte den Namen des Absenders eingeben.",
    maxChars: (n: number) => `Höchstens ${n} Zeichen.`,
    maxLines: (n: number) => `Höchstens ${n} Zeilen.`,
    maxCharsPerLine: (n: number) => `Höchstens ${n} Zeichen je Zeile.`,
    sentOn: "Datum des Schreibens",
    sentOnDescription:
      "Der Tag, an dem das Schreiben dem Mieter zugeht. Eine Erhöhung gilt ab dem übernächsten Monatsersten danach (§ 560 Abs. 2 BGB).",
    sender: "Absender",
    senderDescription: "Der oder die Vermieter, wie im Mietvertrag. Vorbelegt mit den Eigentümern.",
    senderAddress: "Anschrift des Absenders",
    senderAddressHint: "Bis zu vier Zeilen, z. B. Straße und Hausnummer, Postleitzahl und Ort.",
    senderAddressDescription: "Wird nur auf das Schreiben gedruckt und nicht in Hausbuch gespeichert.",
    rememberAddress: "Anschrift in diesem Browser merken",
    creating: "Erstellt …",
    createPdf: "PDF erstellen",
    openEmailDraft: "E-Mail-Entwurf öffnen",
    sharePdf: "PDF teilen",
    copyEmail: "E-Mail kopieren",
    copiedEmail: "Kopiert",
    emailHintWithRecipients: (emails: string) =>
      `Empfänger: ${emails}. Der Browser kann das PDF nicht automatisch anhängen – bitte die heruntergeladene Datei in der E-Mail anhängen.`,
    emailHintNoRecipients:
      "Für diesen Mieter ist noch keine E-Mail-Adresse hinterlegt – der Entwurf öffnet sich ohne Empfänger.",
    downloaded: (file: string) => `„${file}“ heruntergeladen; Hausbuch speichert das Schreiben nicht.`,
    downloadedCombined: (file: string, count: number) =>
      `„${file}“ heruntergeladen (Schreiben + ${count} ${count === 1 ? "Nachweis" : "Nachweise"}); Hausbuch speichert das Schreiben nicht.`,
    enclosuresTitle: "Nachweise (z. B. Wirtschaftsplan)",
    enclosuresHint:
      "Prüfen Sie die Belege kurz vor dem Versand, falls sie Angaben enthalten, die nicht für Mieter bestimmt sind.",
    enclosurePreview: "Ansehen",
    enclosureDownload: "Herunterladen",
    combineIntoOnePdf: "Ausgewählte PDF-Nachweise direkt ans Schreiben anhängen (ein gemeinsames PDF)",
    sharePdfs: (count: number) => (count > 1 ? `${count} PDFs teilen` : "PDF teilen"),
    enclosureShareWarning:
      "Einzelne Nachweise konnten nicht für das Teilen geladen werden – bitte separat herunterladen.",
    previewHeading: (raise: boolean, unit: string, from: string, to: string, start: string) =>
      `${raise ? "Erhöhung" : "Herabsetzung"} der Nebenkostenpauschale ${unit}: ${from} → ${to} pro Monat, ab dem ${start}.`,
    previewText: (total: string, cold: string, reasons: string, share: string) =>
      `Neue Gesamtmiete ${total} (Kaltmiete ${cold} und Pauschale). Begründung im Schreiben: ${reasons} pro Monat ` +
      `für die Wohnung, davon ${share} % für dieses Zimmer.`,
  },
  en: {
    notAdvice:
      "Whether and from when a flat rate rises or falls is decided by § 560 BGB; before the first increase, a check with a landlords' association (Vermieterverein) is worth it.",
    since: (date: string) => `since the flat rate was set on ${date}`,
    raiseText: (since: string, reasons: string, rise: string, earliest: string, planStart: string, notAdvice: string) =>
      `The flat's recoverable running costs have risen ${since}${reasons ? ` (${reasons})` : ""}. ` +
      `This room's share is ${rise} per month; the earliest start is ` +
      `${earliest}, if the letter reaches the tenant this month.${planStart} ` +
      `“Write letter” drafts the letter to the tenant, “Rent change” records the new flat rate. ${notAdvice}`,
    lowerText: (since: string, reasons: string, fall: string, fellOn: string, notAdvice: string) =>
      `The flat's recoverable running costs have fallen ${since}${reasons ? ` (${reasons})` : ""}. ` +
      `This room's flat rate falls by ${fall} per month, from ${fellOn}, ` +
      `and the tenant must be told without delay (§ 560 Abs. 3 BGB). ` +
      `“Write letter” drafts the letter, “Rent change” records the new flat rate. ${notAdvice}`,
    todoTitle: (unit: string, raise: boolean) =>
      raise
        ? `Nebenkostenpauschale (flat-rate service charge) for ${unit} can rise`
        : `Lower the Nebenkostenpauschale (flat-rate service charge) for ${unit}`,
    planStart: (date: string) =>
      ` By the Wirtschaftsplan (owners' association budget) the higher costs apply from ${date}; the increase starts no earlier. ` +
      "Whether a rise that is decided but not yet due may already be declared is for § 560 BGB to decide; a landlords' association (Vermieterverein) can judge it.",
    planFallback: (date: string) => `Wirtschaftsplan from ${date}`,
    passableTodoTitle: (plan: string) => `Enter the recoverable share in ${plan}`,
    passableTodoText: (date: string) =>
      `The Wirtschaftsplan (owners' association budget) applies from ${date}. Hausbuch knows only the whole Hausgeld (service charge) from it, ` +
      `not the part tenants pay through the flat rate. Without that part Hausbuch proposes no change to the flat rate. ` +
      `“Enter share” says where to find it in the Wirtschaftsplan.`,
    passableButton: "Enter share",
    passableTitle: (plan: string) => `Recoverable share: ${plan}`,
    openPlan: "Open the Wirtschaftsplan",
    passableIntro: (plan: string, date: string, total: string | null) =>
      `${plan}, valid from ${date}${total ? `, Hausgeld ${total} per month` : ""}. ` +
      `Wanted: the part of the Hausgeld you may pass on to tenants.`,
    passableWhere1:
      "In your flat's Einzelwirtschaftsplan, the sum of the lines marked „umlagefähig“ or „umlegbar“ (recoverable; often „davon umlagefähige Kosten“).",
    passableWhere2: "If it is a yearly amount, divide it by 12.",
    passableWhere3:
      "Not included: the reserve (Erhaltungsrücklage), the administrator's fee, bank charges and maintenance (Instandhaltung).",
    passableWhere4:
      "If the plan shows only one amount such as „Vorschuss auf Bewirtschaftung“ (advance for running the building) with no split, ask the property manager for the Einzelwirtschaftsplan with your flat's recoverable costs and enter the amount here. It is not the whole Hausgeld.",
    passableLabel: "Recoverable share (€ per month)",
    passableDescription:
      "Saved as a hand-completed version of the Wirtschaftsplan's details; the document itself stays unchanged. At most the Hausgeld without the reserve.",
    save: "Save",
    saving: "Saving …",
    decidedNotDue:
      "The higher costs are decided but not yet due. Whether the increase may already be declared is for § 560 BGB to decide; a landlords' association (Vermieterverein) can judge it.",
    joined: (names: string[]) =>
      names.length < 2 ? (names[0] ?? "") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`,
    conflictTodoTitle: (plans: string) => `Settle the recoverable share: ${plans}`,
    conflictTodoText: (date: string, parts: string) =>
      `These Wirtschaftspläne (owners' association budgets) both apply from ${date} but give different recoverable shares (${parts}). ` +
      `Hausbuch does not pick one and so proposes no change to the flat rate. ` +
      `“Enter share” takes the right amount and enters it into both.`,
    openNamedPlan: (plan: string) => `Open ${plan}`,
    passableIntoEach: "The amount is entered into each of these Wirtschaftspläne, so that they agree.",
    rentChange: "Rent change",
    costsAndSources: "See costs and sources",
    writeLetter: "Write letter",
    letterTitle: "Letter to the tenant",
    dateRequired: "Please enter the date.",
    senderRequired: "Please enter the sender's name.",
    maxChars: (n: number) => `At most ${n} characters.`,
    maxLines: (n: number) => `At most ${n} lines.`,
    maxCharsPerLine: (n: number) => `At most ${n} characters per line.`,
    sentOn: "Date of the letter",
    sentOnDescription:
      "The day the letter reaches the tenant. An increase applies from the first day of the month after next (§ 560 Abs. 2 BGB).",
    sender: "Sender",
    senderDescription: "The landlord or landlords, as in the lease. Pre-filled with the owners.",
    senderAddress: "Sender's address",
    senderAddressHint: "Up to four lines, e.g. street and house number, postcode and town.",
    senderAddressDescription: "Printed on the letter only, not stored in Hausbuch.",
    rememberAddress: "Remember the address in this browser",
    creating: "Creating …",
    createPdf: "Create PDF",
    openEmailDraft: "Open email draft",
    sharePdf: "Share PDF",
    copyEmail: "Copy email",
    copiedEmail: "Copied",
    emailHintWithRecipients: (emails: string) =>
      `Recipients: ${emails}. Browsers cannot attach files automatically — please attach the downloaded PDF in your email app.`,
    emailHintNoRecipients:
      "No email address is stored for this tenant yet — the draft opens with an empty recipient field.",
    downloaded: (file: string) => `“${file}” downloaded; Hausbuch does not store the letter.`,
    downloadedCombined: (file: string, count: number) =>
      `“${file}” downloaded (letter + ${count} supporting ${count === 1 ? "document" : "documents"}); Hausbuch does not store the letter.`,
    enclosuresTitle: "Supporting documents (e.g. Wirtschaftsplan)",
    enclosuresHint: "Review the documents briefly before sending in case they include owner-only details.",
    enclosurePreview: "Preview",
    enclosureDownload: "Download",
    combineIntoOnePdf: "Merge selected PDF documents into the letter (one combined PDF)",
    sharePdfs: (count: number) => (count > 1 ? `Share ${count} PDFs` : "Share PDF"),
    enclosureShareWarning:
      "Some supporting documents could not be preloaded for sharing — please download them separately.",
    previewHeading: (raise: boolean, unit: string, from: string, to: string, start: string) =>
      `${raise ? "Increase" : "Reduction"} of the Nebenkostenpauschale (flat-rate service charge) for ${unit}: ${from} → ${to} per month, from ${start}.`,
    previewText: (total: string, cold: string, reasons: string, share: string) =>
      `New total rent ${total} (base rent ${cold} plus the flat rate). Reasons given in the letter: ${reasons} per month ` +
      `for the flat, of which ${share}% for this room.`,
  },
});
