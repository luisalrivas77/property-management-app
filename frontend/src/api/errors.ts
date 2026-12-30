// The API's error envelope (docs/phases/phase-1-step-3.md §3.5) as a thrown error, and the
// German text the UI shows for it (English when chosen, src/i18n/errors.ts). Rule: show the API's `error`, `message` and field `msg`s,
// never anything the user typed (the API never echoes input either, §3.6).
import { AI_ERROR_TEXT_EN, ERROR_TEXT_EN, KIND_TEXT_EN, RULE_CODE_TEXT_EN } from "@/i18n/errors";
import { getLocale } from "@/i18n/locale";

import type { ErrorKind, ErrorResponse, FieldError } from "./schemas";
import { withHttpStatus } from "./serverError";

/** English is chosen on this device (phase 10 D284); the German below stays the source. */
const english = () => getLocale() === "en";

export class ApiError extends Error {
  readonly status: number;
  /** The parsed ErrorResponse, or null when the body was not one (e.g. the proxy's own 500). */
  readonly body: ErrorResponse | null;
  readonly requestId: string | null;

  constructor(status: number, body: ErrorResponse | null, requestId: string | null) {
    super(body ? `${status} ${body.error}` : `HTTP ${status}`);
    this.name = "ApiError";
    this.status = status;
    this.body = body;
    this.requestId = body?.request_id ?? requestId;
  }

  get kind(): ErrorKind | null {
    return this.body?.error ?? null;
  }
}

/** Parse a non-2xx response body into an ErrorResponse, or null if it is not one. */
export async function readErrorBody(response: Response): Promise<ErrorResponse | null> {
  try {
    const parsed: unknown = await response.json();
    if (parsed && typeof parsed === "object" && typeof (parsed as { error?: unknown }).error === "string") {
      return parsed as ErrorResponse;
    }
  } catch {
    // not JSON
  }
  return null;
}

const KIND_TEXT: Record<ErrorKind, string> = {
  validation: "Die Eingaben sind ungültig.",
  rule_violation: "Die Angaben verletzen eine Regel.",
  invalid: "Der Server hat die Anfrage abgelehnt.",
  unauthenticated: "Nicht angemeldet oder Sitzung abgelaufen.",
  forbidden_origin: "Anfrage abgelehnt: sie kam nicht von dieser Seite.",
  not_found: "Nicht gefunden.",
  conflict: "Konflikt mit dem gespeicherten Stand.",
  retention_hold: "Aufbewahrungsfrist läuft noch.",
  payload_too_large: "Die Datei ist zu groß.",
  unsupported_media_type: "Dieser Dateityp wird nicht angenommen.",
  shutting_down: "Der Server startet gerade neu. Bitte gleich noch einmal versuchen.",
  internal: "Interner Serverfehler.",
};

/** German text for the stable rule codes (phase-1.md, §9.5). */
const RULE_CODE_TEXT_DE: Record<string, string> = {
  "ownership.shares_must_sum_to_one": "Die Anteile müssen zusammen genau 1 ergeben.",
  "tenancy.exactly_one_primary": "Ein Mietverhältnis braucht genau einen Hauptmieter.",
  "tenancy.no_tenant": "Ein Mietverhältnis braucht mindestens einen Mieter.",
  "tenancy.overlap": "Für diese Einheit gibt es in diesem Zeitraum schon ein Mietverhältnis.",
  "rent_schedule.outside_tenancy": "Die Miete muss innerhalb der Laufzeit des Mietverhältnisses beginnen.",
  "rent_schedule.duplicate_date": "Für dieses Datum gibt es schon eine gültige Mietzeile. Bitte diese korrigieren oder zurücknehmen.",
  "rent_schedule.cannot_withdraw_last": "Ein Mietverhältnis muss mindestens eine gültige Mietzeile behalten.",
  "iban.malformed": "Das ist keine gültige IBAN.",
  "iban.bad_length": "Die IBAN hat für dieses Land nicht die richtige Länge.",
  "iban.bad_checksum": "Die Prüfziffern der IBAN stimmen nicht.",
  "loan.payment_does_not_cover_interest": "Die Rate deckt die Zinsen nicht; das Darlehen würde nie getilgt.",
  "loan.term_too_long": "Mit dieser Rate dauert die Tilgung länger als 100 Jahre.",
  "mortgage_rates.fetch_failed": "Die Bauzinsen der Deutschen Bundesbank konnten gerade nicht geladen werden.",
  "event.correction_mismatch": "Die Korrektur passt nicht zum ursprünglichen Eintrag.",
  // phase 2 (phase-2.md §12)
  "proposal.already_decided": "Über diesen Vorschlag wurde schon entschieden (übernommen oder verworfen).",
  "proposal.not_ready": "Dieser Vorschlag ist noch nicht fertig oder wurde ersetzt.",
  "proposal.other_notice_without_patch":
    "Der zweite Eintrag passt nur, wenn der Betrag der Grunderwerbsteuer oben auf diesen Bescheid gesenkt wird. Bitte beides übernehmen oder den zweiten Eintrag überspringen.",
  "proposal.bank_file_not_read":
    "Diese Datei wird nicht mit KI ausgelesen: Hausbuch hat sie beim Bankabruf von der Bank geholt, oder sie ist ein Kontoauszug oder Umsatz-Export einer Bank, eine Kreditkartenabrechnung oder ein Kontoauszug des Depot-Verrechnungskontos. Solche Dateien liest Hausbuch selbst, ohne KI, auf ihrem Konto ein; steht sie dort noch nicht, auf der Seite des Dokuments „Auf Konto importieren“ oder „Konto anlegen und einlesen“ wählen.",
  "exchange.no_account_offer":
    "Aus dieser Datei lässt sich kein Konto der Börse anlegen: sie ist schon eingelesen, oder die Börse hat schon ein Konto. Bitte die Seite neu laden.",
  "statement.no_account_offer":
    "Aus dieser Datei lässt sich kein neues Konto anlegen: sie ist schon eingelesen, oder sie ist kein Kontoauszug, den Hausbuch selbst liest. Bitte die Seite neu laden.",
  // Review of 15 Nov 2026: a file that followed its account but could not be read just now.
  "statement.follow_unreadable":
    "Diese Datei ließ sich gerade nicht lesen; bitte später auf ihrer Seite „Auf Konto importieren“ klicken.",
  // Phase 6 D166, step 5a: an exchange export is never sent to the model.
  "proposal.exchange_export_not_read":
    "Das ist ein Export einer Börse (BISON, Binance oder Kraken). Hausbuch liest ihn selbst, ohne KI, auf das Konto der Börse ein: mit „Auf Konto importieren“ auf der Seite dieses Dokuments oder unter Zu prüfen, direkt aus der gespeicherten Datei, ohne sie noch einmal hochzuladen. Gibt es das Konto noch nicht, legt „Konto anlegen und einlesen“ es an.",
  "document.extraction_stale": "Das Dokument wurde inzwischen neu ausgelesen. Bitte die Seite neu laden und die Felder prüfen.",
  "document.extraction_kind_mismatch": "Für diese Dokumentart gibt es eines der Felder von Hand nicht; es kann nicht gespeichert werden.",
  "document.password_required": "Dieses PDF ist mit einem Passwort geschützt. Bitte das Passwort eingeben.",
  "document.password_wrong": "Das Passwort hat nicht gestimmt. Bitte erneut versuchen.",
  // bank statements (phase-2.md §12 and the step 3 additions, rules/statements.py)
  "statement.unreconciled": "Der berechnete Endsaldo stimmt nicht mit dem Saldo der Bank überein.",
  "statement.opening_mismatch": "Der Anfangssaldo der Datei stimmt nicht mit dem berechneten Kontostand überein.",
  "statement.before_anchor":
    "Der Auszug enthält Umsätze am oder vor dem Datum des Anfangssaldos. Den Anfangssaldo auf einen früheren Tag legen.",
  "statement.unknown_format":
    "Dateiformat nicht erkannt. Erwartet: camt (XML oder ZIP), Sparkasse CSV-CAMT, der CSV-Export der DKB, die PDF-Abrechnung einer Kreditkarte oder der PDF-Kontoauszug eines Depots. Andere Unterlagen unter Dokumente hochladen.",
  "statement.unparsable": "Die Datei ist beschädigt oder unvollständig und konnte nicht gelesen werden.",
  "statement.archive_rejected":
    "Das ZIP-Archiv wurde abgelehnt: nur XML-Dateien ohne Ordner, höchstens 400 Dateien und 20 MiB, keine ZIPs im ZIP.",
  "statement.entity_declared": "Die XML-Datei enthält eine DTD oder Entity-Deklaration und wird aus Sicherheitsgründen abgelehnt.",
  "statement.report_unbalanced": "In einem Tagesbericht ergeben Anfangssaldo und Umsätze nicht den Endsaldo.",
  "statement.chain_break": "Ein Tagesbericht beginnt nicht mit dem Endsaldo des vorherigen; vermutlich fehlt ein Tag.",
  "statement.account_mismatch":
    "Der Auszug gehört zu einem anderen Konto: die IBAN oder Kundennummer in der Datei passt nicht, oder die Datei ist keine Abrechnung dieser Kontoart (eine Kreditkartenabrechnung nur auf eine Kreditkarte, ein Kontoauszug nur auf ein Bankkonto).",
  "statement.no_payment_iban": "Diese Abrechnung nennt keine IBAN für Einzahlungen.",
  "statement.unsupported_currency": "Es werden nur Umsätze in Euro unterstützt.",
  "statement.empty": "Die Datei enthält keine gebuchten Umsätze.",
  "statement.pdf_unbalanced":
    "Hausbuch konnte diesen Kontoauszug nicht sauber lesen: die gelesenen Buchungen passen nicht zu seinen gedruckten Salden. Bitte für diesen Zeitraum den CSV-Export der Bank hochladen (bei DKB: Umsätze › Exportieren › CSV).",
  "statement.owner_account": "Auf ein Privatkonto der Eigentümer werden keine Kontoauszüge importiert.",
  "statement.balance_from_file": "Dieser Auszug bringt seine Salden selbst mit; ein Saldo wird nicht eingegeben.",
  "statement.opening_not_derivable":
    "Der Anfangssaldo lässt sich aus diesem Auszug nicht mehr ableiten: ein früherer Auszug ist hinzugekommen, ein anderer geht schon auf, oder der Endsaldo wurde geändert. Bitte die Seite neu laden.",
  "statement.duplicate_accounts_differ": "Die beiden Umsätze gehören zu verschiedenen Konten.",
  "statement.duplicate_excludes_both": "Zusammenführen würde beide Umsätze aus dem Saldo nehmen; einer muss zählen.",
  // allocations and learned rules (phase-2.md §8, step 4)
  "allocation.sum_mismatch": "Die Zeilen ergeben zusammen nicht den Betrag der Buchung.",
  "allocation.empty": "Eine Zuordnung braucht mindestens eine Zeile.",
  "allocation.transaction_mismatch": "Die Zuordnung gehört zu einer anderen Buchung. Bitte die Seite neu laden.",
  "allocation.import_not_reconciled":
    "Der Kontoauszug dieser Buchung ist nicht abgestimmt. Erst wenn seine Salden stimmen, kann sie zugeordnet werden.",
  "allocation.line_not_open":
    "Diese Buchung zählt nicht (zusammengeführte Doppelbuchung) oder wartet noch auf die Entscheidung über eine mögliche Doppelbuchung.",
  "allocation.scope_mismatch":
    "Einheit, Mietverhältnis oder Darlehen gehören nicht zur gewählten Immobilie, oder die Immobilie fehlt.",
  "allocation.excluded_transaction": "Diese Buchung wurde als Doppelbuchung zusammengeführt und zählt nicht.",
  "rule.not_learnable":
    "Für diese Zuordnung lernt Hausbuch keine Regel. Bitte ohne „Künftig immer so zuordnen“ bestätigen.",
  "rule.invalid_pattern":
    "Das Muster ist kein gültiger Suchausdruck (regulärer Ausdruck, höchstens 200 Zeichen).",
  // every account of the household (phase-6.md D156-D160, D168)
  // „Alle bestätigen“ in Zu prüfen (phase-6.md D159 amended 13 Nov 2026)
  "inbox.category_not_bulk": "Zahlungen dieser Kategorie werden einzeln bestätigt, nicht als Gruppe.",
  "inbox.line_not_private": "Nur Zahlungen privater Konten lassen sich als Gruppe bestätigen. Bitte die Seite neu laden.",
  "allocation.category_not_for_account":
    "Diese Kategorie passt nicht zu diesem Konto: ein Privatkonto nimmt nur Haushaltskategorien, das Mietkonto nur die der Immobilie. Für ein Konto mit Buchungen der anderen Art bitte erst diese Buchungen umbuchen.",
  "account.kind_not_available": "Diese Kontoart kann noch nicht angelegt werden.",
  "ownership.sum_not_one": "Die Anteile müssen zusammen genau 1 (100 %) ergeben, jeder Eigentümer höchstens einmal.",
  "ownership.owner_missing": "Ein Anteil nennt keinen Eigentümer dieses Haushalts. Bitte die Seite neu laden.",
  "rule.too_broad":
    "Unter diesem Namen wurden schon Umsätze verschiedener Kategorien bestätigt (z. B. PayPal). Bitte stattdessen ein Muster aus dem Verwendungszweck angeben.",
  "rule.conflicts":
    "Eine Regel für diesen Namen würde Umsätze treffen, die anders bestätigt wurden. Ohne Regel bestätigen oder ein Muster aus dem Verwendungszweck angeben.",
  // „Diese auch auf … umbuchen“ (phase-6.md D160, 14 Nov 2026); the panel names the line beforehand.
  "rule.rebook_blocked":
    "Nichts wurde umgebucht: eine frühere Zahlung dieses Empfängers lässt sich nicht automatisch umbuchen (sie ist aufgeteilt, hat einen Beleg, ist mit einer Immobilie, einer Überweisung oder dem Depot verknüpft, oder ihr Kontoauszug ist nicht abgestimmt). Bitte die Seite neu laden: die Zahlung wird dann hier genannt und lässt sich öffnen und von Hand ändern. Oder ohne „Künftig immer so zuordnen“ bestätigen.",
  // a payment service's line without a merchant (phase-6.md D160 amended (4), 14 Nov 2026)
  "rule.no_merchant":
    "Diese Zahlung über einen Zahlungsdienst (PayPal, Klarna, Google Pay) nennt keinen Händler, darum lernt Hausbuch für sie keine Regel. Bitte ohne „Künftig immer so zuordnen“ bestätigen.",
  "settings.consent_switch_off": "Erst „Private Konten mit KI zuordnen“ einschalten, dann zustimmen.",
  "settings.consent_already_recorded": "Ihre Zustimmung ist schon gespeichert.",
  // POST /inbox/ai-retry (D50); a proposal's ai.disabled has its own text in AI_ERROR_TEXT.
  "ai.disabled":
    "Die KI ist nicht eingerichtet: sie ist auf dem Server ausgeschaltet, oder es gibt keinen lesbaren Anthropic-Schlüssel (unter Einstellungen › Zugangsschlüssel eintragen; steht dort „Kann nicht gelesen werden“, neu eintragen). Zahlungen lassen sich bis dahin nur von Hand zuordnen.",
  // the Anlage V draft (phase-3.md §10)
  "tax.year_not_available": "Für dieses Jahr gibt es zu dieser Immobilie keinen Entwurf (vor dem Kauf oder in der Zukunft).",
  "tax.no_rule_set": "Für dieses Steuerjahr gibt es noch kein Regelwerk, also keinen Entwurf.",
  // tax inputs (phase-3.md §10, D78, D79)
  "tax_input.extension_needs_herstellung":
    "Eine Erweiterung zählt nur bei einer Renovierung mit „Herstellungskosten“ nicht zur 15 %-Grenze. Solange diese Ausnahme gilt, bleibt die Renovierung Herstellungskosten; dafür erst die Ausnahme „Erweiterung“ zurücknehmen.",
  "tax_input.useful_life_not_shorter":
    "Die Nutzungsdauer laut Gutachten muss kürzer sein als der Rest der gesetzlichen (40 Jahre vor 1925, 50 Jahre bis 2022, 33⅓ Jahre ab 2023 fertiggestellt, abzüglich der Jahre seit der Übergabe). Sonst gilt der gesetzliche AfA-Satz.",
  // a movable asset, the Einbauküche (D80)
  "tax_input.movable_asset_year":
    "Eine mit der Wohnung gekaufte Einbauküche beginnt im Steuerjahr des Kaufs; eine später gekaufte frühestens in diesem Jahr.",
  "tax_input.movable_asset_exceeds_building":
    "Der Wert der Küche (mit ihrem Anteil an den Nebenkosten) muss kleiner sein als der Gebäudeanteil des Kaufpreises. Bitte den Wert oder die Kaufpreisaufteilung prüfen.",
  "tax_input.movable_asset_no_split":
    "Zuerst eine Kaufpreisaufteilung wählen: eine mitgekaufte Küche wird aus dem Gebäudeanteil herausgerechnet.",
  "tax_input.movable_asset_separate_unsupported":
    "Eine gesondert gekaufte Küche wird noch nicht unterstützt; sie braucht ihr Anschaffungsdatum.",
  "tax_input.movable_asset_no_purchase_date": "Zuerst das Übergabedatum der Immobilie eintragen.",
  // the seller's renovation inside the purchase price (D287)
  "tax_input.price_renovation_no_purchase_date":
    "Zuerst das Übergabedatum der Immobilie eintragen: die Renovierung zählt nur, wenn sie nach der Übergabe beginnt.",
  "tax_input.price_renovation_before_handover":
    "Die Renovierung beginnt vor der Übergabe; dann ist sie Sache des Verkäufers und zählt nicht als eure. Bitte den Zeitraum der Arbeiten prüfen.",
  "tax_input.price_renovation_paid_before_handover_year":
    "Das Zahlungsdatum liegt in einem Jahr vor dem Jahr der Übergabe. Bitte den Tag eintragen, an dem der restliche Kaufpreis bezahlt wurde.",
  "tax_input.price_renovation_exceeds_building":
    "Der Betrag der Renovierung (mit einer mitgekauften Küche) muss kleiner sein als der Gebäudeanteil des Kaufpreises. Bitte den Betrag oder die Kaufpreisaufteilung prüfen.",
  // household income and the tax effect (phase-4.md §8, D83)
  "income_input.scope_invalid":
    "Diese Angabe passt nicht zu ihrem Eintrag: eine Korrektur gilt für dieselbe Art, dasselbe Jahr und dieselbe Person, eine Rücknahme wiederholt den Wert.",
  "income_input.not_current":
    "Für dieses Jahr gibt es schon einen gültigen Eintrag dieser Art, oder der korrigierte Eintrag ist nicht mehr aktuell. Bitte die Seite neu laden und den aktuellen Eintrag ändern.",
  "income.assessed_result_needed":
    "Der Bescheid eines früheren Jahres gilt weiter; für die Steuerwirkung braucht es die Immobilie, deren Ergebnis im Bescheid steckt.",
  "tariff.no_file": "Für dieses Jahr gibt es keinen Einkommensteuertarif.",
  // the projection and its scenarios (phase-4.md §8, D87)
  "projection.no_rule_set":
    "Für das Kaufjahr dieser Immobilie gibt es noch kein Regelwerk, also weder Ist-Zahlen noch eine Prognose.",
  "scenario.sale_year_before_today": "Das Verkaufsjahr muss nach dem laufenden Jahr liegen: die Prognose beginnt im nächsten Januar.",
  "net_worth.not_month_end": "Ein Monatsabschluss gilt immer für den letzten Tag eines Monats.",
  "net_worth.month_end_before_history":
    "Monatsabschlüsse gibt es ab Januar 2026, dem ersten Monat der Kontoumsätze in Hausbuch.",
  "net_worth.month_end_not_closed":
    "Dieser Monat läuft noch: sein Abschluss lässt sich erst ab dem 1. des Folgemonats festhalten.",
  "health.month_not_closed":
    "Dieser Monat ist noch nicht abgeschlossen: Es fehlen Umsätze, oder etwas wartet in „Zu prüfen“. Die offenen Punkte stehen beim Monat.",
  "health.month_end_missing":
    "Für das Ende dieses Monats ist noch kein Monatsabschluss gespeichert. Bitte zuerst „Monatsabschluss festhalten“.",
  "health.month_end_incomplete":
    "Das Nettovermögen zum Monatsende ist noch unvollständig: Ein Kurs, ein Kontoauszug oder eine Buchung fehlt. Was fehlt, steht beim Monat; danach lassen sich die Kennzahlen festhalten.",
  "health.range_invalid":
    "Dieser Zeitraum geht nicht: Der Anfang muss vor dem Ende liegen, und es sind höchstens 24 Monate.",
  // the household plan's scenarios (phase-9.md §7.3, D248)
  "household_scenario.not_current":
    "Dieses Haushaltsszenario ist nicht mehr aktuell, oder es gibt schon ein Standard-Szenario. Bitte die Seite neu laden.",
  "household_scenario.account_invalid":
    "Zur Reserve zählen nur Giro- und Sparkonten und Kreditkarten. Bitte ein solches Konto wählen.",
  "household_scenario.one_off_outside":
    "Eine einmalige Zahlung liegt nach dem Ende des Planungszeitraums. Bitte einen Monat darin wählen oder den Zeitraum verlängern.",
  "household_scenario.one_off_invalid":
    "Eine einmalige Ausgabe kann noch nicht aus den Anlagen bezahlt werden. Bitte „Reserve“ wählen.",
  "household_scenario.withdrawal_invalid":
    "Beim Zurückziehen bleiben die Annahmen des Szenarios unverändert. Bitte die Seite neu laden.",
  "household_scenario.spending_invalid":
    "Für diese Kategorie gibt es noch keine gemessenen Ausgaben, deshalb geht keine Änderung in Prozent. Bitte einen Betrag pro Monat eintragen.",
  "budget_keep.target_invalid":
    "Diese Ausgabe lässt sich nicht behalten: sie ist keine Kategorie des Budgets, oder die Zahlen haben sich inzwischen geändert. Bitte die Seite neu laden.",
  "household_scenario.budget_class_invalid":
    "Diese Kategorie lässt sich nicht zwischen Notwendiges und Wünsche verschieben: einmalige Ausgaben und Umsätze ohne Einordnung gehören zu keiner der beiden. Bitte die Seite neu laden.",
  "household_scenario.one_off_code_invalid":
    "Diese Kategorie lässt sich nicht als einmalig markieren: nur Ausgaben des Haushalts können einmalig sein. Bitte die Seite neu laden.",
  "household_scenario.path_invalid":
    "Dieser Plan lässt sich so nicht übernehmen: es gibt keinen erreichbaren Weg, oder die Zahlen haben sich inzwischen geändert. Bitte die Seite neu laden.",
  "household_scenario.budget_invalid":
    "Dieses Budget lässt sich so nicht speichern: es fehlen noch Monate, eine Kategorie passt nicht, oder die Zahlen haben sich inzwischen geändert. Bitte die Seite neu laden.",
  "household_scenario.budget_collision":
    "Für diese Kategorie gibt es schon eine geplante Ausgabenänderung mit einem anderen Betrag. Bitte wählt, welchen Betrag das Budget behält.",
  "tenant.iban_proposal_stale":
    "Die Zahlung, aus der die IBAN kommen sollte, ist nicht mehr der Vorschlag. Bitte die Seite neu laden.",
  "household_scenario.budget_proposal_changed":
    "Der Vorschlag hat sich inzwischen geändert. Bitte prüft ihn und übernehmt ihn dann noch einmal.",
  "household_scenario.goal_invalid":
    "Der Zielmonat muss nach dem laufenden Monat liegen. Bitte einen späteren Monat wählen.",
  "scenario.not_current":
    "Das Szenario ist nicht mehr aktuell, oder es gibt schon ein Standard-Szenario. Bitte die Seite neu laden.",
  "scenario.scope_invalid": "Das Szenario passt nicht zu dieser Immobilie oder ihren Darlehen.",
  // the letter to a tenant about the Nebenkostenpauschale (phase-4.md D155 (7))
  "flat_rate.no_letter":
    "Für dieses Mietverhältnis gibt es heute nichts mitzuteilen: die Kosten sind seit der Festlegung der Pauschale nicht um mehr als 10 € im Monat gestiegen und nicht gesunken.",
  // a Wirtschaftsplan's passable part, typed by hand (phase-4.md D155 (g4))
  "flat_rate.passable_above_advance":
    "Der umlagefähige Anteil kann nicht höher sein als das Hausgeld ohne Rücklage. Bitte den Betrag pro Monat aus dem Wirtschaftsplan prüfen.",
  // supporting-document enclosures on a flat-rate letter
  "flat_rate.enclosure_not_allowed": "Einer der gewählten Nachweise gehört nicht zu diesem Schreiben.",
  "flat_rate.enclosure_not_pdf": "Nur PDF-Nachweise lassen sich direkt ans Schreiben anhängen.",
  "flat_rate.enclosure_too_large":
    "Das kombinierte PDF ist zu groß; bitte Schreiben und Nachweise einzeln herunterladen.",
  // exports of the draft (phase-3.md §10, §12)
  // the FinTS sync (phase-5.md §4.4)
  "bank.not_configured":
    "Der Bankabruf ist nicht eingerichtet: die FinTS-Produkt-ID fehlt oder lässt sich nicht mehr lesen. Bitte unter Einstellungen › Zugangsschlüssel eintragen (oder in der Serverkonfiguration, Runbook Schritt 14).",
  "bank.rate_limited": "Höchstens vier Abrufe pro Stunde von Hand. Bitte etwas später noch einmal.",
  "bank.sync_running": "Für dieses Konto läuft schon ein Abruf.",
  "bank.window_invalid":
    "Der Abruf hätte nach heute begonnen. Entweder liegt der Anfangssaldo des Kontos heute oder später: dann den Stichtag im Konto prüfen. Oder die hochgeladenen Kontoauszüge reichen schon bis heute: dann morgen erneut abrufen.",
  "bank.url_not_https": "Die FinTS-Adresse muss mit https:// beginnen.",
  "bank.tan_not_decoupled":
    "Die Bank bietet für diesen Zugang keine Freigabe per App (pushTAN) an. Im Online-Banking S-pushTAN einrichten.",
  "bank.approval_timeout": "Die Freigabe in der S-pushTAN-App kam nicht innerhalb von fünf Minuten.",
  "bank.account_not_found": "Unter diesem Zugang führt die Bank kein Konto mit der IBAN dieses Kontos. Anmeldename und BLZ prüfen.",
  "bank.state_rejected":
    "Die gespeicherte Verbindung zur Bank passte nicht mehr und wurde verworfen; der nächste Abruf fragt wieder nach einer Freigabe.",
  "bank.unreachable": "Die Bank war nicht erreichbar. Später erneut abrufen; hält es an, die FinTS-Adresse prüfen.",
  "bank.refused":
    "Die Bank hat den Abruf abgelehnt: wegen Anmeldename oder PIN, einer in der App abgelehnten Freigabe oder der ersten Einrichtung; der Code der Bank steht unter Zu prüfen. Nicht einfach erneut abrufen: nach drei falschen PINs sperrt die Bank den Zugang.",
  "bank.unsupported_format": "Die Bank liefert Umsätze in keinem Format, das Hausbuch lesen kann. Kontoauszüge weiter als Datei hochladen.",
  "bank.failed": "Der Abruf ist an einem unerwarteten Fehler gescheitert. Erneut abrufen; hält es an, als Datei hochladen.",
  // one PIN per online-banking login, a private account's history first, DKB's daily fetch (phase-6.md D163, D173)
  "bank.pin_missing":
    "Für den Zugang dieses Kontos ist noch keine PIN hinterlegt. Beim Bankabruf unter „PIN (Online-Banking)“ die PIN eingeben und „PIN speichern“ drücken, dann erneut abrufen.",
  "bank.pin_unreadable":
    "Die in Hausbuch gespeicherte PIN lässt sich nicht mehr lesen, weil der Schlüssel des Servers gewechselt wurde. Beim Bankabruf „PIN ändern“ wählen, die PIN neu eingeben und erneut abrufen.",
  // a PIN is sent only to the FinTS address it was typed for (phase-6.md D196 amended)
  "bank.pin_server_changed":
    "Die gespeicherte PIN muss einmal neu eingegeben werden: Hausbuch sendet sie nur an die FinTS-Adresse, für die sie eingegeben wurde, und eine vor dem 16.11.2026 eingegebene PIN nennt noch keine Adresse. Beim Bankabruf „PIN ändern“ wählen, die PIN neu eingeben und erneut abrufen.",
  "bank.login_unreadable":
    "Der gespeicherte Anmeldename lässt sich nicht mehr lesen, weil der Schlüssel des Servers gewechselt wurde. Beim Bankabruf „Zugang ändern“ wählen, den Anmeldenamen neu eingeben und erneut abrufen.",
  "bank.pin_invalid": "Die PIN hat 5 bis 64 Zeichen.",
  "bank.history_missing": "Laden Sie zuerst den Kontoauszug-Export für 2026 hoch, dann verbinden Sie das Konto.",
  "bank.auto_sync_waits":
    "Der tägliche Abruf lässt sich erst einschalten, wenn zwei Abrufe von Hand nacheinander ohne Freigabe in der DKB-App durchgelaufen sind; sonst käme jeden Morgen eine Anfrage aufs Handy.",
  "tax_export.too_large":
    "Die Belege des Jahres sind zusammen größer als 100 MiB. Das Archiv bitte von Hand aufteilen; die Ausfüllhilfe geht weiterhin.",
  "tax_export.failed": "Der Export ist fehlgeschlagen. Bitte noch einmal versuchen.",
  "tax_export.kind_invalid":
    "Diese Art Export gibt es hier nicht: das Feldblatt der Anlage N je Eigentümer, Ausfüllhilfe und Archiv je Immobilie.",
  // return inputs, the Anlage N draft and the whole-return estimate (phase-4b.md §9)
  "return_input.scope_invalid":
    "Diese Angabe passt nicht zu ihrem Eintrag: eine Änderung gilt für dieselbe Art, dasselbe Jahr und dieselbe Person, eine Rücknahme wiederholt den Wert, und Zeiträume liegen im Steuerjahr.",
  "return_input.not_current":
    "Für dieses Jahr gibt es schon einen gültigen Eintrag dieser Art, oder der geänderte Eintrag ist nicht mehr aktuell. Bitte die Seite neu laden und den aktuellen Eintrag ändern.",
  "return_input.work_room_conflict":
    "Ein Arbeitszimmer, das das ganze Jahr Mittelpunkt der Tätigkeit ist, schließt die Homeoffice-Tagespauschale aus. Erst die Homeoffice-Tage entfernen oder weniger als 12 Monate angeben.",
  "return_input.carried_from_invalid": "Diese Angabe lässt sich nicht aus dem Vorjahr übernehmen.",
  "return_input.person_has_payments":
    "Für diese Person sind in diesem Jahr noch Unterhaltszahlungen eingetragen. Bitte zuerst die Zahlungen zurücknehmen.",
  "anlage_n.no_pay":
    "Für dieses Jahr ist noch kein Arbeitslohn erfasst (Lohnsteuerbescheinigung, Gehaltsabrechnung oder erwartetes Bruttogehalt).",
  // Phase 4b D195: „Kein Arbeitslohn in <Jahr>“, so there is no Anlage N sheet to print.
  "anlage_n.no_pay_declared":
    "Für dieses Jahr ist „Kein Arbeitslohn“ angegeben: es gibt keine Anlage N. Wer doch Arbeitslohn hatte, hebt die Angabe unter Steuern › Eure Angaben auf.",
  "anlage_n.useful_life_missing": "Für ein sonstiges Arbeitsmittel bitte die Nutzungsdauer in Monaten angeben.",
  "anlage_n.work_room_excludes_day_rate":
    "Ein ganzjähriges Arbeitszimmer und die Homeoffice-Tagespauschale schließen sich aus.",
  "return.childcare_age": "Kinderbetreuungskosten zählen nur bis zum 14. Geburtstag des Kindes.",
  "return.household_services_cash":
    "Bar bezahlte Handwerker- oder Haushaltsleistungen zählen nicht (§ 35a): nur Überweisungen.",
  // Phase 6 step 4: the depot's documents (services/depot.py)
  "depot.account_required": "Bitte als Konto ein Depot wählen; Wertpapiere werden nur auf einem Depot gebucht.",
  "depot.movement_exists":
    "Dieser Vorgang (gleiche Referenz oder gleicher Tag und Betrag) ist auf dem Depot schon gebucht. Das Dokument wurde vermutlich zweimal hochgeladen; diesen Eintrag überspringen.",
  "depot.statement_trade_differs":
    "Dieser Kauf oder Verkauf ist schon aus dem Kontoauszug des Depots gebucht, mit anderen Anteilen oder einem anderen Betrag als in dieser Abrechnung. Es wurde nichts geändert; bitte beide Dokumente vergleichen.",
  "depot.line_books_trade":
    "Diese Zeile des Depot-Kontoauszugs hat einen Kauf oder Verkauf im Depot gebucht. Sie bleibt als Wertpapierkauf oder -verkauf gebucht und wird nicht als Doppelbuchung zusammengeführt, sonst zählten ihre Anteile weiter ohne passende Buchung. Stimmt der Umsatz nicht, bitte die Wertpapierabrechnung hochladen.",
  "depot.holding_exists":
    "Dieser Bericht ist für dieses Depot und diesen Stichtag schon übernommen. Diesen Eintrag überspringen.",
  "depot.holdings_mismatch":
    "Der Depotbericht nennt andere Stückzahlen, als die gebuchten Abrechnungen ergeben. Bitte die fehlenden Wertpapierabrechnungen hochladen.",
  // Phase 6 step 5b: prices (services/prices/overview.py)
  "asset.not_crypto":
    "Eine CoinGecko-ID oder ein Kraken-Paar gibt es nur für Kryptowährungen. Für einen Fonds bitte „Kurs eintragen“ nutzen.",
  "asset.is_euro": "Der Euro hat immer den Kurs 1; dafür wird kein Kurs eingetragen.",
  // Phase 10 §7.28 (a): a fund's chosen price source
  "asset.not_fund": "Eine Kursquelle zum Auswählen gibt es nur für Fonds.",
  "asset.price_source_unknown": "Diese Kursquelle kennt Hausbuch nicht. Bitte eine aus der Liste wählen.",
  // Phase 6 step 5a: an exchange's exports (services/exchange/imports.py, D166, D178)
  "exchange.unreadable":
    "Diese Datei ist kein Export von BISON, Binance oder Kraken, oder eine Zeile darin ist unlesbar. Bitte den Transaktions-Export der Börse unverändert hochladen (CSV oder die ZIP-Datei, in der er kommt).",
  "exchange.binance_spot_history":
    "Das ist Binances Spot-Handelsverlauf. Hausbuch braucht ihn nicht: bitte den Transaktionsverlauf („Transaction History“) und den Auszahlungsverlauf hochladen.",
  "exchange.binance_ambiguous_trade":
    "In derselben Sekunde stehen zwei Tauschgeschäfte, die sich nicht eindeutig zuordnen lassen. Bitte den Export für einen kürzeren Zeitraum erneut herunterladen.",
  "exchange.transactions_first":
    "Das ist der Auszahlungsverlauf. Bitte zuerst den Transaktionsverlauf hochladen, dann den Auszahlungsverlauf.",
  "exchange.account_mismatch":
    "Diese Datei stammt von einer anderen Börse als dieses Konto. Bitte beim richtigen Börsenkonto hochladen.",
  "exchange.not_an_exchange": "Dieses Konto ist kein Börsenkonto.",
  "exchange.balance_unknown_asset":
    "Für einen der Coins gibt es in diesem Export keine Bewegung. Bitte nur die Coins eintragen, die das Formular zeigt.",
  "exchange.balance_missing": "Bitte für jeden Coin, den der Export als Bestand ergibt, den Bestand laut Börse eintragen.",
  "exchange.provider_unknown": "Bitte als Börse BISON, Binance oder Kraken wählen.",
  "exchange.answer_invalid": "Diese Antwort passt nicht zu dieser Bewegung (Eingang oder Ausgang).",
  "exchange.movement_done": "Diese Bewegung ist schon bestätigt oder beantwortet.",
  // Phase 10 §7.43 (a): „Antwort zurücknehmen“ on an exchange movement
  "exchange.undo_not_answered": "Diese Bewegung hat niemand beantwortet; es gibt keine Antwort zurückzunehmen.",
  "exchange.undo_linked":
    "Diese Bewegung ist mit einer Übertragung zwischen eigenen Konten verknüpft; solange die Verknüpfung besteht, lässt sich die Antwort nicht zurücknehmen.",
  "exchange.undo_stale": "Diese Bewegung wurde inzwischen geändert. Bitte die Seite neu laden.",
  "exchange.unreconciled":
    "Der Bestand laut Börse weicht von den eingelesenen Bewegungen ab. Fehlt ein Teil des Exports, oder wurde ein Bestand falsch abgelesen?",
  "exchange.withdrawal_history_missing":
    "Binance nennt Netzwerk und Transaktions-Hash einer Auszahlung nur im Auszahlungsverlauf. Bitte ihn hochladen.",
  "exchange.time_zone_unknown":
    "Ein Binance-Export nennt seine Zeitzone nur im Dateinamen, und dieser Name nannte keine. Seine Zeiten wurden als UTC gelesen und können um Stunden verschoben sein, so dass eine Auszahlung vor dem Kauf steht, der sie bezahlt hat.",
  "exchange.withdrawal_history_no_match":
    "Im Auszahlungsverlauf steht keine abgeschlossene Auszahlung desselben Coins, deren Betrag plus Gebühr dem gesendeten Betrag entspricht, innerhalb einer Stunde davor.",
  "exchange.deposit_question": "Ist dieser Eingang ein Bonus, eine Belohnung oder kam er von einer eigenen Wallet?",
  // D178 amended: „Differenz als Korrektur buchen“
  "exchange.correction_not_unreconciled":
    "Für diesen Export weicht kein Bestand ab. Eine Korrektur ist nur möglich, solange ein Coin abweicht.",
  "exchange.correction_not_latest":
    "Nach diesem Export wurde schon ein späterer eingelesen. Bitte die Korrektur beim neuesten Export buchen, sonst ändert sie dessen Abgleich unbemerkt.",
  "exchange.correction_eur":
    "Für Euro gibt es keine Korrektur: Euro-Beträge gleichen sich innerhalb der Rundung ab. Bitte den Euro-Bestand prüfen und neu eingeben.",
  "exchange.correction_no_difference": "Dieser Coin stimmt mit dem Bestand laut Börse überein; es gibt nichts zu korrigieren.",
  "exchange.correction_stale":
    "Seit der Eingabe des Bestands haben sich die Bewegungen geändert. Bitte den Bestand laut Börse neu eingeben und dann die Differenz buchen.",
  // Phase 6 D260: Einstellungen › Zugangsschlüssel. Neither text repeats the typed value.
  "app_secret.invalid":
    "Dieser Wert wird nicht übernommen: er ist leer, zu lang (höchstens 512 Zeichen) oder enthält Zeichen, die hier nicht passen (etwa Leerzeichen in einem Schlüssel oder eine E-Mail-Adresse ohne @). Bitte den Wert unverändert aus dem Konto des Anbieters kopieren.",
  "app_secret.url_invalid":
    "Das ist keine gültige Adresse. Sie muss mit https:// (oder http://) beginnen und einen Servernamen enthalten, wie der Anbieter sie angibt.",
  "wallet.key_unreadable":
    "Der unter Einstellungen › Zugangsschlüssel gespeicherte Schlüssel kann nicht mehr gelesen werden (der Server hat einen neuen Sitzungsschlüssel). Bitte den Schlüssel dort neu eintragen.",
  // Phase 7 step 1 (D179): a wallet's addresses. Neither text repeats the pasted address.
  "wallet.address_invalid":
    "Das ist keine gültige Adresse für die gewählte Chain. Bitte die öffentliche Adresse unverändert aus der Wallet kopieren; das Format steht unter dem Feld.",
  "wallet.address_taken":
    "Diese Adresse ist schon eingetragen: auf einem anderen eigenen Konto, oder auf dieser Wallet schon für jede gewählte Chain. Eine stillgelegte Adresse lässt sich in der Liste mit „Wieder aktivieren“ zurückholen.",
  // Phase 7 step 4 (D185 amended): „Nein, Empfänger“ on a Bitcoin change card.
  "wallet.change_answered":
    "Diese Frage ist schon beantwortet oder hat sich geändert, etwa durch eine andere Antwort. Bitte die Seite neu laden und die aktuelle Frage beantworten.",
  "wallet.original_missing":
    "Die Daten zu dieser Zahlung wurden bei ihrem Abruf nicht gespeichert, deshalb lässt sich die Frage hier nicht beantworten. Die Zahlung bleibt als offene Frage auf der Wallet stehen.",
  // Phase 7 step 5, review of PR #396 (D184 (1)(a)): a coin pair whose units do not fit.
  "transfer.units_differ":
    "Auf dem anderen Konto kam eine andere Menge an, als hier abging: ein Teil der Coins ging in derselben Transaktion an eine andere Adresse. Deshalb sind die beiden kein Übertrag; die Transaktion wird auf der Seite der Wallet beantwortet.",
  // Phase 7 wallet screens: „Bestätigen“ and the answers on a wallet's transactions.
  "wallet.group_done": "Diese Transaktion ist schon beantwortet oder bestätigt. Bitte die Seite neu laden.",
  "wallet.group_needs_answer":
    "Diese Transaktion braucht eine Antwort, bevor sie gebucht werden kann: bitte auswählen, was sie war.",
  "wallet.answer_unfit":
    "Diese Antwort passt nicht zu der Transaktion (etwa „Bezahlung“ bei einem Eingang oder „Spam“ bei der eigenen Währung der Blockchain).",
  // Phase 7 step 6 (D190): „Bestandsnachweis 31.12.<Jahr> erstellen“.
  "holdings_export.year_open":
    "Der Bestandsnachweis zum 31.12. lässt sich erst ab dem 1. Januar des Folgejahres erstellen, wenn der Tag vorbei ist.",
  "holdings_export.nothing_held":
    "Bis zum 31.12. dieses Jahres gibt es auf keiner Wallet und keiner Börse eine bestätigte Bewegung; es gibt nichts nachzuweisen.",
  // D193: why a document cannot be deleted; each names what still depends on it.
  "document.delete_blocked.statement_import": "Aus diesem Auszug wurden Umsätze eingelesen; sie bleiben unverändert im Konto.",
  "document.delete_blocked.bank_statement": "Es ist ein Kontoauszug, den die Bank über den Bankabruf geliefert hat; er gehört ins Jahresarchiv.",
  "document.delete_blocked.movement_import": "Aus dieser Datei wurden Depot- oder Börsenbewegungen eingelesen; sie bleiben unverändert.",
  "document.delete_blocked.asset_movement": "Eine eingelesene Depot- oder Börsenbewegung nennt dieses Dokument als Quelle.",
  "document.delete_blocked.holding_statement": "Ein Depotbestand (Bestandsmeldung) beruht auf diesem Dokument.",
  "document.delete_blocked.price": "Ein gespeicherter Kurs beruht auf diesem Dokument.",
  "document.delete_blocked.allocation": "Eine Buchung nennt dieses Dokument als Beleg.",
  "document.delete_blocked.applied_proposal": "Aus seinem Vorschlag wurden schon Werte übernommen.",
  "document.delete_blocked.link":
    "Das Dokument ist verknüpft. Zuerst unten unter „Verknüpfungen“ jede Verknüpfung entfernen, dann kann es gelöscht werden.",
  "document.delete_blocked.linked_from_document":
    "Ein anderes Dokument (z. B. ein Zahlungsnachweis) ist mit diesem verknüpft. Zuerst dort die Verknüpfung entfernen.",
  "document.delete_blocked.acquisition_cost":
    "Es ist der Beleg einer Kaufnebenkosten-Zeile. Zuerst bei der Immobilie unter Kauf der Zeile einen anderen Beleg geben.",
  "document.delete_blocked.price_split": "Es belegt eine Kaufpreisaufteilung der Immobilie.",
  "document.delete_blocked.rent_schedule": "Es belegt eine Mietänderung.",
  "document.delete_blocked.tax_input": "Eine Steuerangabe beruht auf diesem Dokument.",
  "document.delete_blocked.income_input": "Eine Einkommensangabe (z. B. aus einem Steuerbescheid) beruht auf diesem Dokument.",
  "document.delete_blocked.return_input":
    "Eine Angabe zur Einkommensteuer (z. B. aus einer Lohnsteuerbescheinigung oder Gehaltsabrechnung) beruht auf diesem Dokument.",
  "document.delete_blocked.tax_export": "Es steckt in einem schon erstellten Steuer-Export (Ausfüllhilfe oder Jahresarchiv), der unverändert bleibt.",
  "document.delete_blocked.inbound_mail": "Es kam als Anhang einer weitergeleiteten E-Mail; deren Eingangsliste bleibt unverändert.",
  "document.delete_blocked.elster_transmission": "Gehört zu einer ELSTER-Übertragung; die gesendete Erklärung, ihr Protokoll und die Antwort von ELSTER bleiben unverändert.",
  "document.delete_blocked.elster_beleg": "Es ist eine von ELSTER abgerufene Bescheinigung; sie bleibt als Nachweis unverändert.",
  "document.delete_blocked.other_proposal":
    "Ein offener Vorschlag eines anderen Dokuments nennt dieses. Zuerst diesen Vorschlag übernehmen oder verwerfen.",
  "document.delete_blocked.ai_call": "Eine KI-Auswertung dieses Dokuments ist an anderer Stelle als Quelle genannt.",
  // Phase 12 step 5: the ELSTER refusals (services/elster.py, rules/tax/elster/blockers.py).
  "elster.unavailable": "ELSTER ist auf diesem Server nicht eingerichtet; prüfen und senden geht hier nicht.",
  "elster.memory_dir_missing": "Der Server hat keinen Speicherbereich, in dem das Zertifikat nur im Arbeitsspeicher liegt; deshalb sendet die App nichts.",
  "elster.call_in_flight": "Gerade läuft schon eine Übertragung an ELSTER. Bitte warten, bis sie fertig ist.",
  "elster.preview_stale": "Die Erklärung hat sich seit der Vorschau geändert, oder die Bestätigungen fehlen. Bitte noch einmal prüfen und bestätigen.",
  "elster.nothing_to_answer": "Es gibt keine offene Sendung mehr, deren Ausgang unklar ist.",
  "elster.call_may_still_run": "Die letzte Übertragung kann noch laufen. Bitte in ein paar Minuten antworten.",
  "elster.certificate_unreadable": "Das gespeicherte Zertifikat lässt sich nicht öffnen. Bitte unter Einstellungen › ELSTER neu hochladen.",
  "elster.pin_wrong": "Die PIN passt nicht zum Zertifikat. Nichts wurde gesendet.",
  "elster.pin_locked": "Das Zertifikat ist nach zu vielen falschen PINs gesperrt. Nichts wurde gesendet.",
  "elster.certificate_invalid": "Die Datei lässt sich nicht als ELSTER-Zertifikat lesen.",
  "elster.certificate_kind": "Dieses Zertifikat ist von einer Art, die die App nicht kennt (z. B. für eine Organisation).",
  "elster.certificate_expired": "Das Zertifikat ist abgelaufen. Bitte in Mein ELSTER ein neues holen.",
  "elster.certificate_too_large": "Die Datei ist zu groß für ein Zertifikat.",
  "elster.hersteller_id_missing": "Auf dem Server fehlt die Hersteller-ID der App für ELSTER.",
  "elster.not_built": "Die Erklärung lässt sich noch nicht bilden. Was fehlt, steht unter „Was noch fehlt“.",
  "elster.test_case_unavailable": "Für euren Haushalt gibt es keinen Testfall von ELSTER; eine Testübertragung geht nicht.",
  "elster.render_failed": "Die Erklärung ließ sich nicht in ELSTERs Format schreiben.",
  "elster.bad_request": "ELSTERs Programm hat die Anfrage nicht verstanden.",
  "elster.needs_member": "Das geht nur angemeldet als Mitglied des Haushalts.",
  "elster.identity_invalid": "Eine Angabe hat nicht die erwartete Form (z. B. Steuer-ID 11 Ziffern, Steuernummer 13 Ziffern, Postleitzahl 5 Ziffern).",
  "elster.no_owner": "Es ist noch kein Eigentümer angelegt.",
  "elster.crypto_disposal": "Ein Coin-Verkauf innerhalb eines Jahres wird noch nicht mitgesendet.",
  "elster.crypto_rewards": "Staking- oder ähnliche Erträge werden noch nicht mitgesendet.",
  "elster.capital_untaxed": "Kapitalerträge ohne einbehaltene Steuer werden noch nicht mitgesendet.",
  "elster.property_sold": "Ein steuerpflichtiger Immobilienverkauf wird noch nicht mitgesendet.",
  "elster.other_income": "Weitere Einkünfte werden noch nicht mitgesendet.",
  "elster.pay_projected": "Ein Arbeitslohn ist noch hochgerechnet.",
  "elster.mapping_provisional": "Die ELSTER-Formulare des Jahres sind noch vorläufig.",
  "elster.rule_provisional": "Die Steuerregeln des Jahres sind noch vorläufig.",
  "elster.questions_open": "Eine Jahresfrage ist noch offen.",
  "elster.gap": "Eine Angabe fehlt noch.",
  "elster.validation_failed": "ELSTER hat die Erklärung bei der Prüfung abgelehnt.",
  "elster.private_insurance": "Eine private Krankenversicherung wird noch nicht mitgesendet.",
  "elster.line_not_placed": "Ein Betrag hat noch kein Feld bei ELSTER.",
  "elster.draft_warning": "Ein Hinweis im Entwurf ist noch offen.",
  "elster.form_planned": "Eine angegebene Ausgabe wird noch nicht mitgesendet.",
  "elster.already_sent": "Dieses Jahr ist schon abgegeben.",
  "elster.outcome_unknown": "Es ist noch unklar, ob die letzte Sendung angekommen ist.",
  "elster.live_off": "Echte Abgabe ist unter Einstellungen › ELSTER ausgeschaltet.",
  "elster.library_beta": "Auf dem Server läuft eine Vorabversion von ELSTERs Programm.",
  "elster.certificate_missing_or_expired": "Es ist kein gültiges Zertifikat hochgeladen.",
  "elster.notices_unseen": "Die Hinweise zu ELSTER sind noch nicht gelesen.",
  "elster.other_owner_unconfirmed": "Die andere Person hat die Erklärung noch nicht bestätigt.",
  "elster.before_year_end": "ELSTER nimmt die Erklärung erst nach dem Ende des Steuerjahres an.",
  // Phase 12 step 4: Belegabruf refusals (services/elster_belege.py).
  "elster.certificate_not_idnr": "Für den Belegabruf braucht es ein persönliches Zertifikat mit Steuer-ID (kein Organisations- oder Steuernummern-Zertifikat).",
  "elster.identity_missing": "Steuer-ID oder Geburtsdatum der Person fehlen noch (unter Einstellungen › ELSTER eintragen).",
  "elster.test_email_needed": "Für einen Test-Antrag braucht ELSTER eine E-Mail-Adresse, an die der Test-Code geht.",
  "elster.permission_missing": "Für diese Person ist der Belegabruf noch nicht genehmigt.",
  "elster.permission_exists": "Für diese Person gibt es bereits einen offenen oder genehmigten Abruf-Antrag.",
  "elster.permission_unsettled": "Der Ausgang des letzten Antrags oder der Freischaltung ist unklar. Bitte zuerst „Status prüfen“ ausführen.",
  "elster.no_open_application": "Es gibt keinen offenen Abruf-Antrag, der freigeschaltet werden könnte.",
  "elster.year_out_of_range": "ELSTER stellt Bescheinigungen nur für die letzten vier Jahre bereit.",
  "elster.beleg_not_current": "Diese Bescheinigung gehört nicht mehr zum neuesten Abruf; die Ansicht wurde aktualisiert.",
  "elster.beleg_decision_not_applicable": "Diese Aktion gilt für die Bescheinigung gerade nicht mehr.",
  "elster.beleg_negative": "ELSTER meldet hier einen negativen Korrekturbetrag; bitte den Eintrag von Hand prüfen.",
  "elster.beleg_incomplete": "Der Bescheinigung fehlen Angaben (z. B. Steuerklasse oder Zeitraum), um daraus einen Eintrag anzulegen.",
  "elster.beleg_ambiguous": "Es gibt mehrere Einträge dieser Leistungsart; bitte unter Eure Angaben von Hand anpassen.",
  "elster.not_filed": "Dieses Steuerjahr wurde noch nicht über ELSTER abgegeben.",
  "elster.signed_copy_unsigned": "Das ist noch das unveränderte ELSTER-Dokument ohne Unterschrift. Bitte den unterschriebenen Scan hochladen.",
  "elster.signed_copy_other_document": "Diese Datei ist bereits als anderes Dokument gespeichert. Bitte den unterschriebenen Scan des Freizeichnungsdokuments wählen.",
};

/** The rule codes' text in the chosen language; a code with no English yet reads German. */
export const RULE_CODE_TEXT: Record<string, string> = new Proxy(RULE_CODE_TEXT_DE, {
  get: (target, key) => (english() ? (Reflect.get(RULE_CODE_TEXT_EN, key) ?? Reflect.get(target, key)) : Reflect.get(target, key)),
});

/** German text for a proposal's `error_code`: why reading the document failed or was
 * stopped (phase-2.md §5.5, §12; the job's extra codes in backend rules/errors.py). */
export const AI_ERROR_TEXT: Record<string, string> = {
  "ai.disabled":
    "Automatisches Auslesen ist nicht eingerichtet: die KI ist auf dem Server ausgeschaltet, oder es gibt keinen lesbaren Anthropic-Schlüssel (unter Einstellungen › Zugangsschlüssel eintragen; steht dort „Kann nicht gelesen werden“, neu eintragen). Danach das Dokument erneut auslesen.",
  "ai.blocked_tenant_data": "Dokumente mit Mieterdaten werden nicht an die KI geschickt, solange das nicht freigegeben ist.",
  "ai.unparsable": "Die Antwort der KI ließ sich auch beim zweiten Versuch nicht auswerten.",
  "ai.refused": "Die KI hat das Auslesen abgelehnt, oder ihre Antwort wurde auch im zweiten Versuch mit mehr Platz zu lang.",
  "ai.too_many_pages": "Das Dokument hat zu viele Seiten, um es automatisch auszulesen.",
  "ai.unsupported_media_type": "Dieser Dateityp kann nicht automatisch ausgelesen werden (z. B. HEIC); bitte als PDF, JPEG oder PNG hochladen.",
  "ai.api_error": "Der KI-Dienst hat die Anfrage mit einem Fehler beantwortet.",
  "ai.unavailable": "Der KI-Dienst war nicht erreichbar. Später noch einmal auslesen.",
  "ai.unreadable": "Die Datei ließ sich nicht öffnen (beschädigt oder mit Passwort geschützt).",
  "ai.internal_error": "Beim Auslesen ist ein interner Fehler aufgetreten.",
  "document.adobe_form":
    "Dieses PDF ist ein Adobe-Formular und lässt sich nur in Adobe Reader anzeigen. Öffnen Sie es dort, drucken Sie es als PDF und laden Sie die Kopie hoch.",
  // Phase 6 step 4 (D168): a depot document while the private-accounts switch is off.
  "ai.blocked_private_data":
    "Das ist ein Dokument Ihres Depots. Es geht erst an die KI, wenn unter Einstellungen „Private Konten mit KI zuordnen“ eingeschaltet ist; danach hier „Neu auslesen“ drücken.",
  // Phase 6 D176 (3) and step 4: a credit card statement or the depot's cash statement uploaded
  // as a document is never sent to the model; since 13 Nov 2026 a bank's export neither.
  "proposal.bank_file_not_read":
    "Das ist ein Kontoauszug oder Umsatz-Export einer Bank, eine Kreditkartenabrechnung oder ein Kontoauszug des Depot-Verrechnungskontos. Hausbuch liest die Datei selbst, ohne KI, auf ihrem Konto ein: mit „Auf Konto importieren“ auf der Seite dieses Dokuments oder unter Zu prüfen, direkt aus der gespeicherten Datei, ohne sie noch einmal hochzuladen. Gibt es das Konto noch nicht, legt „Konto anlegen und einlesen“ es aus der Datei an.",
  // Phase 6 D166, step 5a: a BISON, Binance or Kraken export uploaded through Dokumente.
  "proposal.exchange_export_not_read":
    "Das ist ein Export einer Börse (BISON, Binance oder Kraken). Hausbuch liest ihn selbst, ohne KI, auf das Konto der Börse ein: mit „Auf Konto importieren“ auf der Seite dieses Dokuments oder unter Zu prüfen, direkt aus der gespeicherten Datei, ohne sie noch einmal hochzuladen. Gibt es das Konto noch nicht, legt „Konto anlegen und einlesen“ es an.",
};

/** Whether the catalogue has its own sentence for this code (else `aiErrorText` is the generic one). */
export function hasAiErrorText(code: string | null): boolean {
  return code !== null && (code in AI_ERROR_TEXT || code in AI_ERROR_TEXT_EN);
}

/** The German sentence for a proposal's error code; unknown codes get a generic one. */
export function aiErrorText(code: string | null): string {
  if (english()) return (code && (AI_ERROR_TEXT_EN[code] ?? AI_ERROR_TEXT[code])) || ERROR_TEXT_EN.documentUnreadable;
  return (code && AI_ERROR_TEXT[code]) || "Das Dokument konnte nicht gelesen werden.";
}

/** The German sentence for one rule code, with the payment number of a loan schedule error. */
export function ruleCodeText(code: string, atNumber?: number | null): string | null {
  const text = RULE_CODE_TEXT[code];
  if (!text) return null;
  if (atNumber == null || !code.startsWith("loan.")) return text;
  return english() ? `${text}${ERROR_TEXT_EN.fromPayment(atNumber)}` : `${text} (ab Rate Nr. ${atNumber})`;
}

/** Every rule code of an error body, without repeats (`code` is also `codes[0]`). */
export function ruleCodes(body: ErrorResponse): string[] {
  return [...new Set([...(body.codes ?? []), ...(body.code ? [body.code] : [])])];
}

export interface ErrorDescription {
  /** One German sentence. */
  text: string;
  /** The API's stable `error` string (or a client-side code), for reference. */
  code: string | null;
  /** The API's `message`, rule-code texts and field errors (`loc: msg`). */
  details: string[];
  /** Quote this when reporting a 500. */
  requestId: string | null;
}

function fieldErrorLine(error: FieldError): string {
  const loc = error.loc[0] === "body" ? error.loc.slice(1) : error.loc;
  return loc.length > 0 ? `${loc.join(".")}: ${error.msg}` : error.msg;
}

export function describeApiError(error: ApiError): ErrorDescription {
  const body = error.body;
  if (!body) {
    const en = english();
    const text =
      error.status >= 500
        ? withHttpStatus(en ? ERROR_TEXT_EN.noBody500 : "Der Server ist nicht erreichbar oder hat einen Fehler gemeldet.", error.status)
        : en
          ? ERROR_TEXT_EN.unexpected(error.status)
          : `Unerwartete Antwort des Servers (HTTP ${error.status}).`;
    return { text, code: null, details: [], requestId: error.requestId };
  }
  const details: string[] = [];
  const codes = ruleCodes(body);
  let allCodesKnown = codes.length > 0;
  for (const code of codes) {
    const known = ruleCodeText(code, body.at_number);
    if (!known) allCodesKnown = false;
    details.push(known ?? code);
  }
  // A known code says it in German; the server's message would only repeat it in English (and
  // a loan schedule message names the submitted payment). Unknown codes show the message.
  if (body.message && !allCodesKnown) details.push(body.message);
  for (const fieldError of body.detail ?? []) details.push(fieldErrorLine(fieldError));
  const text = english() ? (KIND_TEXT_EN[body.error] ?? ERROR_TEXT_EN.generic) : (KIND_TEXT[body.error] ?? "Fehler.");
  return { text, code: body.error, details, requestId: error.requestId };
}
