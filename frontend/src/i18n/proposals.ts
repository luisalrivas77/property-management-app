// The pre-fill suggestion on the document page (phase 10 D284, step 4c): components/proposals.tsx,
// its field labels and descriptions (proposalFields) and its own texts (proposalsText). German
// first, English beside it (glossary.md); tax-form words stay German with their gloss.
import { defineMessages } from "./core";

/** The labels and descriptions of the fields a suggestion's cards show (L: label, D: description). */
export const proposalFields = defineMessages({
  de: {
    // a Gutachten's shorter useful life (D147)
    ulYearsL: "Nutzungsdauer laut Gutachten (Jahre)",
    ulYearsD:
      "Die Restnutzungsdauer des Gebäudes laut Gutachten, umgerechnet auf den Beginn: die Übergabe, oder der 1. Januar des Stichtag-Jahres, wenn das Gutachten erst in einem späteren Jahr erstellt wurde. Liegt der Stichtag vor diesem Beginn, zieht Hausbuch die vollen Monate dazwischen ab; liegt er danach, rechnet es sie hinzu. Dann rundet es auf ganze Jahre auf (die längere Nutzungsdauer ist die vorsichtige Wahl). Mit „Übernehmen“ wird die AfA des Gebäudes über diese Jahre gerechnet statt über die gesetzliche Nutzungsdauer (§ 7 Abs. 4 Satz 2 EStG); sie muss kürzer sein als die gesetzliche.",
    ulFromL: "Gilt ab Steuerjahr",
    ulFromD:
      "Das erste Jahr, für das die kürzere Nutzungsdauer gilt: das Jahr der Übergabe, oder das Jahr des Stichtags, wenn das Gutachten erst Jahre nach dem Kauf erstellt wurde. Davor bleibt es bei der gesetzlichen AfA.",
    // the seller's renovation in the price, from the Kaufvertrag (phase 3 D287)
    prAmountL: "Renovierung im Kaufpreis, brutto (€)",
    prAmountD:
      "Der Teil des Kaufpreises, der laut Kaufvertrag auf die Renovierung durch den Verkäufer entfällt, mit Umsatzsteuer. Er verlässt mit „Übernehmen“ die AfA-Bemessungsgrundlage des Gebäudes (nie den Grund und Boden) und muss unter dem Gebäudeanteil bleiben.",
    prNetL: "Renovierung, netto (€)",
    prNetD:
      "Der Betrag ohne Umsatzsteuer: wie im Vertrag gedruckt, sonst von Hausbuch aus dem Bruttobetrag und dem genannten Umsatzsteuersatz gerechnet. Nennt der Vertrag beides nicht, bitte eintragen. Die 15-%-Grenze der ersten drei Jahre rechnet netto.",
    prStartL: "Beginn der Arbeiten",
    prStartD: "Der Tag, an dem die Renovierung beginnt. Er muss am oder nach dem Tag der Übergabe liegen.",
    prEndL: "Ende der Arbeiten",
    prEndD: "Der Tag, an dem die Renovierung fertig ist. An diesem Tag zählt sie für die 15-%-Grenze als ausgeführt.",
    prPaidL: "Kaufpreis bezahlt am",
    prPaidD:
      "Der Tag, an dem der Kaufpreis (mit dieser Renovierung) bezahlt wurde. In diesem Jahr ist die Renovierung Erhaltungsaufwand (§ 11 EStG). Der Kaufvertrag nennt ihn nicht, daher bitte eintragen.",
    prClauseL: "Renovierungsklausel",
    prClauseD:
      "Der Satz des Kaufvertrags, der den Verkäufer zur Renovierung nach der Übergabe verpflichtet. Er bleibt bei der Angabe und wird beim Finanzamt zitiert, wenn es nachfragt.",
    // shared labels
    amountL: "Betrag (€)",
    nameL: "Bezeichnung",
    kindL: "Art",
    noteL: "Notiz",
    dateL: "Datum",
    referenceL: "Referenz",
    taxYearL: "Steuerjahr",
    validFromL: "Gültig ab",
    contractDateL: "Vertragsdatum",
    ibanL: "IBAN",
    privateCostAmountD:
      "Dieser Teil der Rechnung mit seinem Anteil an der Umsatzsteuer. Er wird erst mit „Übernehmen“ als privat bezahlte Kosten gespeichert; jede Rechnung ergibt eine eigene Zeile.",
    // property
    propLabelD:
      "Ein frei wählbarer Name, unter dem Sie die Immobilie in Hausbuch wiederfinden. Leer gelassen heißt sie nach Straße und Hausnummer.",
    propKindD:
      "Eigentumswohnung, Einfamilien- oder Mehrfamilienhaus, wie im Kaufvertrag beschrieben. Bei einer Eigentumswohnung fragt die Unterlagen-Checkliste zusätzlich nach Wirtschaftsplan und Hausgeldabrechnung.",
    streetL: "Straße",
    streetD: "Die Straße der Immobilie, wie sie im Kaufvertrag steht.",
    houseNumberL: "Hausnummer",
    houseNumberD:
      "Die Hausnummer mit Zusatz, wie im Kaufvertrag, z. B. 12a oder 3-5, ohne die Wohnungsnummer (z. B. WE 03): die gehört in die Bezeichnung der Einheit. Mit Straße und Hausnummer findet Hausbuch die Immobilie in hochgeladenen Dokumenten wieder.",
    postalCodeL: "PLZ",
    postalCodeD: "Die fünfstellige Postleitzahl der Immobilie.",
    cityL: "Ort",
    cityD: "Die Stadt oder Gemeinde, in der die Immobilie liegt.",
    buildYearL: "Baujahr",
    buildYearD:
      "Das Jahr, in dem das Gebäude fertiggestellt wurde, laut Kaufvertrag, Exposé oder Energieausweis. Danach richtet sich der AfA-Satz: vor 1925 2,5 %, von 1925 bis 2022 2 %, ab 2023 3 % im Jahr.",
    notarizedL: "Notartermin (Kaufvertrag beurkundet)",
    notarizedD:
      "Der Tag, an dem der Kaufvertrag beim Notar beurkundet wurde: das Datum der Urkunde. Ab diesem Tag laufen die zehn Jahre der Spekulationsfrist, nach denen ein Verkauf steuerfrei ist.",
    purchaseDateL: "Übergang Besitz, Nutzen und Lasten",
    purchaseDateD:
      "Der Tag, an dem die Immobilie laut Kaufvertrag auf Sie überging, meist nach Zahlung des Kaufpreises. Ab diesem Monat läuft die AfA; ab diesem Jahr fragt die Unterlagen-Checkliste nach Unterlagen.",
    purchasePriceL: "Kaufpreis (€)",
    purchasePriceD:
      "Der Kaufpreis laut Kaufvertrag, ohne Nebenkosten wie Grunderwerbsteuer, Notar oder Makler; die stehen als eigene Einträge unter „Nebenkosten“.",
    livingAreaL: "Wohnfläche (m²)",
    livingAreaD:
      "Die Wohnfläche der ganzen Wohnung in Quadratmetern, laut Wohnflächenberechnung oder Kaufvertrag. Sie steht in der Anlage V (Zeile 13) und wird für den Vergleich Ihrer Miete mit dem Mietspiegel gebraucht.",
    // a depot reading (phase 6 step 4)
    depotL: "Depot",
    depotD:
      "Das Depot unter Konten, auf dem dieser Vorgang gebucht wird. Hausbuch wählt das Depot vor, dessen Nummer auf dem Dokument steht, und das einzige, wenn das Dokument keine Nummer trägt. Ist keins gewählt, bitte das wählen, dessen Nummer auf dem Dokument steht.",
    isinL: "ISIN",
    isinD: "Die zwölfstellige Kennung des Wertpapiers, wie auf dem Dokument.",
    securityL: "Wertpapier",
    securityD: "Der Name des Fonds, wie auf dem Dokument; so heißt er unter Anlagen.",
    movementKindL: "Vorgang",
    movementKindD:
      "Kauf oder Verkauf laut Wertpapierabrechnung, Ausschüttung laut Erträgnisabrechnung, Ein- oder Ausbuchung, wenn Anteile zwischen zwei eigenen Depots umgezogen sind. Eine Umbuchung ist kein Verkauf: die Anteile behalten ihr Kaufdatum.",
    unitsL: "Anteile",
    unitsD:
      "Die Stückzahl, die der Vorgang bewegt: positiv bei Kauf und Einbuchung, negativ bei Verkauf und Ausbuchung, 0 bei einer Ausschüttung.",
    movementAmountD:
      "Bei Kauf und Verkauf der Endbetrag (Ausmachender Betrag), beim Kauf negativ; bei einer Ausschüttung der Bruttobetrag in Euro. Mit ihm sucht Hausbuch die Buchung auf dem Kontoauszug des Depots.",
    feesL: "Gebühren (€)",
    feesD: "Provision, Courtage und Spesen dieses Vorgangs zusammen, laut Abrechnung.",
    taxWithheldL: "Einbehaltene Steuern (€)",
    taxWithheldD:
      "Kapitalertragsteuer, Solidaritätszuschlag und Kirchensteuer, die die Bank einbehalten hat. Ausgewertet wird das mit der Anlage KAP (Phase 8).",
    occurredD: "Der Handelstag, der Zahltag einer Ausschüttung oder der Tag der Umbuchung.",
    movementRefD: "Die Referenznummer der Bank. Mit ihr erkennt Hausbuch denselben Vorgang wieder und die beiden Seiten einer Umbuchung.",
    asOfL: "Stichtag",
    asOfD: "Der Tag, für den der Bericht den Bestand angibt.",
    declaredUnitsL: "Anteile laut Bericht",
    declaredUnitsD:
      "Die Stückzahl laut Bericht. Hausbuch vergleicht sie mit den gebuchten Abrechnungen bis zum Stichtag; stimmen sie überein, übernimmt es den Kurs des Berichts.",
    declaredValueL: "Wert laut Bericht (€)",
    declaredValueD: "Der Kurswert der Position am Stichtag, laut Bericht.",
    // the document's typing and hand fields (D132)
    docTypeL: "Typ des Dokuments",
    docTypeD:
      "Welche Art Dokument das ist, z. B. Rechnung, Kontoauszug oder Bescheid. Danach richtet sich, welche Werte gelesen werden und wofür das Dokument in der Unterlagen-Checkliste zählt.",
    subtypeL: "Untertyp",
    subtypeD:
      "Genauer als der Typ, z. B. Kaufvertrag, Mietvertrag oder Grundsteuerbescheid. Danach richten sich die Aufbewahrungsfrist und die Unterlagen-Checkliste.",
    titleL: "Titel",
    titleD: "Ein kurzer Name, unter dem Sie das Dokument wiederfinden.",
    docDateL: "Datum des Dokuments",
    docDateD:
      "Das Datum, das auf dem Dokument steht, z. B. das Rechnungs- oder Bescheiddatum. Ohne Steuerjahr zählt die Aufbewahrungsfrist ab dem Jahr dieses Datums.",
    typingTaxYearD:
      "Das Jahr, für das das Dokument gilt, z. B. 2026 bei der Zinsbescheinigung 2026. Die Unterlagen-Checkliste ordnet Jahresunterlagen danach zu, und die Aufbewahrungsfrist zählt ab diesem Jahr.",
    amountTotalL: "Betrag gesamt (€)",
    amountTotalD:
      "Der Gesamtbetrag laut Dokument, bei einer Rechnung brutto. Bei Rechnungen und Bescheiden sucht Hausbuch damit die passende Zahlung im Kontoauszug.",
    counterpartyL: "Gegenpartei",
    counterpartyD: "Wer das Dokument ausgestellt hat oder an wen gezahlt wird, z. B. Handwerker, Stadtkasse oder Hausverwaltung.",
    periodStartL: "Zeitraum von",
    periodStartD: "Der Beginn des Zeitraums, für den das Dokument gilt, z. B. des Abrechnungsjahrs einer Hausgeldabrechnung.",
    periodEndL: "Zeitraum bis",
    periodEndD: "Das Ende dieses Zeitraums.",
    typingRefD:
      "Die Rechnungsnummer oder das Aktenzeichen laut Dokument. Steht sie im Verwendungszweck einer Überweisung, hilft das, die Zahlung diesem Beleg zuzuordnen.",
    freeTextD: "Freier Text für Sie.",
    // unit
    unitLabelD: "Wie die Einheit in Teilungserklärung oder Kaufvertrag heißt, z. B. „WE 3“ für Wohnung Nr. 3 oder ein Stellplatz.",
    meaL: "MEA (Miteigentumsanteil)",
    meaD:
      "Ihr Anteil am gemeinschaftlichen Eigentum der WEG (Grundstück, Dach, Treppenhaus …), laut Teilungserklärung oder Kaufvertrag, z. B. 56,18/1.000. Nach ihm verteilt die WEG meist die gemeinsamen Kosten (Hausgeld). Bei einzeln vermieteten Zimmern einer Wohnung leer lassen.",
    floorAreaL: "Fläche (m²)",
    floorAreaD:
      "Die Wohnfläche in Quadratmetern laut Mietvertrag, Kaufvertrag oder Wohnflächenberechnung. Hausbuch rechnet noch nicht damit; gebraucht wird sie später z. B. für die Betriebskostenabrechnung.",
    roomsL: "Zimmer",
    roomsD: "Die Zahl der Zimmer laut Mietvertrag oder Exposé; ein halbes Zimmer als ,5.",
    // price split, ownership, cost
    buildingShareL: "Gebäudeanteil (%)",
    buildingShareD:
      "Der Anteil des Kaufpreises, der auf das Gebäude entfällt; der Rest ist Grund und Boden, der nicht abgeschrieben wird. Der Gebäudeanteil ist die Grundlage der AfA.",
    splitNoteD: "Freier Text für Sie, z. B. wie der Wert zustande kam.",
    sharesL: "Eigentumsanteile",
    sharesD:
      "Wem die Immobilie zu welchem Anteil gehört, laut Kaufvertrag (z. B. „je zur Hälfte“). Hausbuch hat die Käufer im Vertrag den angelegten Eigentümern über den Namen zugeordnet.",
    ownershipFromD: "Ab wann diese Anteile gelten. Leer beim Kauf; ein Datum nur, wenn sich die Anteile später ändern.",
    costKindD:
      "Welche Erwerbsnebenkosten das sind: Grunderwerbsteuer (Bescheid des Finanzamts), Notar, Grundbuchamt, Makler oder Sonstige.",
    costAmountD:
      "Der Betrag laut Rechnung oder Bescheid. Erwerbsnebenkosten zählen zu den Anschaffungskosten; ihr Gebäudeanteil gehört zur AfA-Grundlage.",
    paidOnL: "Bezahlt am",
    paidOnD: "Der Tag der Zahlung, laut Kontoauszug.",
    costNoteD: "Freier Text für Sie, z. B. eine Rechnungsnummer.",
    // loan
    lenderL: "Bank",
    lenderD:
      "Der Darlehensgeber laut Darlehensvertrag. Steht dieser Name im Kontoauszug als Empfänger, erkennt Hausbuch daran auch die Raten.",
    contractNumberL: "Vertragsnummer",
    contractNumberD: "Die Darlehens- oder Vertragsnummer laut Darlehensvertrag; sie unterscheidet mehrere Darlehen derselben Bank.",
    principalL: "Darlehenssumme (€)",
    principalD:
      "Der Darlehensbetrag laut Darlehensvertrag (Nennbetrag). Aus ihm, dem Zins und der Rate rechnet Hausbuch den Tilgungsplan.",
    nominalRateL: "Nominalzins (% p. a.)",
    nominalRateD:
      "Der gebundene Sollzins pro Jahr laut Darlehensvertrag, nicht der effektive Jahreszins. Mit ihm rechnet der Tilgungsplan den Zinsanteil jeder Rate.",
    monthlyPaymentL: "Rate (€ / Monat)",
    monthlyPaymentD:
      "Die monatliche Rate aus Zins und Tilgung laut Darlehensvertrag. Eine Abbuchung in dieser Höhe teilt Hausbuch nach dem Tilgungsplan in Zinsen und Tilgung auf.",
    fixedUntilL: "Zinsbindung bis",
    fixedUntilD: "Das Ende der Sollzinsbindung laut Darlehensvertrag. Danach rechnet der Tilgungsplan mit dem Anschlusszins.",
    followUpL: "Anschlusszins (% p. a.)",
    followUpD:
      "Ihre Annahme für den Zins nach der Zinsbindung, solange keine Anschlussfinanzierung vereinbart ist. Leer: der Tilgungsplan rechnet mit dem Nominalzins weiter.",
    disbursedL: "Auszahlung am",
    disbursedD:
      "Der Tag, an dem die Bank das Darlehen ausgezahlt hat, laut Kontoauszug oder Auszahlungsbestätigung. Ab diesem Tag laufen im Tilgungsplan die Zinsen.",
    firstPaymentL: "Erste Rate am",
    firstPaymentD: "Der Tag, an dem die erste Rate fällig ist, laut Darlehensvertrag. Die weiteren Raten folgen monatlich zum selben Tag.",
    interestOnlyL: "Vor der ersten Rate nur Zinsen",
    interestOnlyD:
      "Bei einer Auszahlung in Teilen berechnet die Bank bis zur ersten vollen Rate nur Zinsen auf den ausgezahlten Betrag; diese Zahlungen werden ganz als Darlehenszinsen gebucht, wenn der Buchungstext die Zinsen in genau dieser Höhe nennt. Der Tilgungsplan beginnt dann mit der ersten Rate.",
    loanIbanL: "Darlehenskonto (IBAN)",
    loanIbanD:
      "Die IBAN des Darlehenskontos laut Darlehensvertrag. Gespeichert wird sie nur maskiert und als nicht umkehrbarer Prüfwert; daran erkennt Hausbuch die Raten im Kontoauszug.",
    loanSignedD: "Der Tag, an dem der Darlehensvertrag unterschrieben wurde.",
    // tenant
    tenantNameL: "Name",
    tenantNameD: "Der Name der Mieterin oder des Mieters, wie im Mietvertrag.",
    emailL: "E-Mail",
    contactD: "Eine Kontaktangabe, z. B. aus dem Mietvertrag.",
    phoneL: "Telefon",
    tenantIbanD:
      "Die IBAN des Kontos, von dem die Miete kommt. Gespeichert wird sie nur maskiert und als nicht umkehrbarer Prüfwert; daran erkennt Hausbuch die Mietzahlungen im Kontoauszug.",
    // tenancy
    unitL: "Einheit",
    tenancyUnitD:
      "Die vermietete Wohnung oder das vermietete Zimmer. Hausbuch schlägt die Einheit vor, deren Bezeichnung zur Anschrift und zur Wohnungs- oder Zimmerangabe im Mietvertrag passt, oder die einzige Einheit der Immobilie; sonst wählen Sie sie hier.",
    startL: "Mietbeginn",
    startD: "Der Tag, ab dem das Mietverhältnis laut Mietvertrag läuft.",
    tenancySignedD: "Der Tag, an dem der Mietvertrag unterschrieben wurde, meist neben den Unterschriften.",
    fixedTermL: "Befristet bis",
    fixedTermD: "Nur bei einem Zeitmietvertrag: das vereinbarte Ende. Leer, wenn der Vertrag unbefristet ist.",
    endL: "Auszug",
    endD:
      "Nur bei einem schon beendeten Mietverhältnis: der Tag, an dem es endete; sonst leer lassen. Danach richtet sich, wie lange Mietunterlagen und Mieterdaten aufbewahrt werden.",
    rentModelL: "Mietmodell",
    rentModelD:
      "Festmiete, Staffelmiete (die Erhöhungen stehen schon im Vertrag) oder Indexmiete (an den Verbraucherpreisindex gekoppelt), laut Mietvertrag.",
    depositL: "Kaution (€)",
    depositD: "Die vereinbarte Kaution laut Mietvertrag.",
    depositFormL: "Art der Kaution",
    depositFormD:
      "Wie die Kaution geleistet wird, laut Mietvertrag. Ist eine vereinbart, fragt die Unterlagen-Checkliste nach einem Kautionsnachweis.",
    depositBankL: "Bank des Kautionskontos",
    depositBankD: "Die Bank, bei der die Kaution angelegt ist, z. B. laut Kontoeröffnung oder Sparbuch.",
    depositIbanL: "IBAN des Kautionskontos",
    depositIbanD: "Die IBAN des Kontos, auf dem die Kaution liegt. Gespeichert wird sie nur maskiert.",
    opCostsL: "Nebenkosten laut Mietvertrag",
    opCostsD:
      "Wie der Mietvertrag die Nebenkosten regelt: als Vorauszahlung mit jährlicher Abrechnung, als Pauschale ohne Abrechnung, oder gar nicht gesondert (eine Warmmiete, in der alles enthalten ist). Hausbuch liest es aus der Nebenkosten-Klausel des Mietvertrags. Davon hängt ab, in welcher Zeile der Anlage V die Beträge stehen und ob eine Nebenkostenabrechnung fällig wird. Leer gelassen: Vorauszahlung.",
    dueDayL: "Miete fällig am Tag",
    dueDayD:
      "Der Tag im Monat, an dem die Miete laut Mietvertrag fällig ist; „spätestens am dritten Werktag“ steht hier als 3. Er entscheidet, ob eine Miete, die um den Jahreswechsel gezahlt wird, steuerlich ins alte oder ins neue Jahr gehört (Zehn-Tage-Regel, § 11 EStG). Leer gelassen: der 3.",
    // rent
    coldRentL: "Kaltmiete (€ / Monat)",
    coldRentD:
      "Die monatliche Miete ohne Nebenkosten laut Mietvertrag. Mit ihr und der NK-Vorauszahlung erkennt Hausbuch eingehende Mietzahlungen und teilt sie auf.",
    prepaymentL: "NK-Vorauszahlung (€ / Monat)",
    prepaymentD: "Die monatliche Vorauszahlung auf Betriebs- und Heizkosten laut Mietvertrag, beide zusammen.",
    rentFromD: "Der erste Tag, für den diese Miete gilt, meist der Mietbeginn.",
    // deposit received
    depositReceivedD: "Der Kautionsbetrag, der laut Dokument eingegangen ist.",
    receivedOnL: "Eingegangen am",
    receivedOnD: "Der Tag, an dem die Kaution einging, laut Quittung oder Kontoauszug.",
    tenancyL: "Mietverhältnis",
    tenancyD:
      "Das Mietverhältnis, zu dem die Kaution gehört. Hausbuch schlägt das vor, dessen vereinbarte Kaution diesem Betrag entspricht, oder das einzige; sonst wählen Sie es hier.",
    // tax inputs
    certTaxYearD: "Das Jahr, für das die Bescheinigung oder Abrechnung den Betrag ausweist.",
    costClassD:
      "Folgt der Kategorie: Geldbeschaffungskosten bei der Kategorie Geldbeschaffungskosten, sonst „Sonstiges“. Beim Übernehmen setzt Hausbuch sie passend zur gewählten Kategorie.",
    categoryL: "Kategorie",
    categoryD:
      "Bestimmt die Zeile der Anlage V, so wie eine Buchung vom Mietkonto mit dieser Kategorie. Vorgeschlagen aus den Positionen der Rechnung; ändern Sie sie, wenn sie nicht passt.",
    privateLabelD: "Wofür die Kosten waren; erscheint in der Liste der privat bezahlten Kosten.",
    loanL: "Darlehen",
    loanD:
      "Das Darlehen, für das die Bank die Zinsen bescheinigt. Hausbuch schlägt das vor, dessen Bank und Vertragsnummer passen, oder das einzige; sonst wählen Sie es hier.",
    taxAmountD:
      "Der Betrag laut Dokument. Er wird erst mit „Übernehmen“ als Steuerangabe gespeichert und ersetzt dann eine frühere Angabe derselben Art für dieses Jahr.",
    performedOnL: "Leistungsdatum",
    performedOnD:
      "Wann die Arbeit gemacht wurde. Vorgeschlagen ist das Rechnungsdatum; steht auf der Rechnung ein Leistungsdatum oder -zeitraum, tragen Sie dessen letzten Tag ein. Hausbuch braucht es für die 15-%-Grenze in den ersten drei Jahren nach dem Kauf: Liegen die Arbeiten in diesen drei Jahren über 15 % des Gebäudewerts (netto), zählen sie zu den Anschaffungskosten statt zum Erhaltungsaufwand.",
    netL: "Netto (€)",
    netD: "Der Betrag ohne Umsatzsteuer, aus den Positionen der Rechnung. Die 15-%-Grenze rechnet netto; abgesetzt wird der Bruttobetrag.",
    annualL: "Jahresbetrag (€)",
    annualD: "Die festgesetzte Grundsteuer für ein Jahr, laut Bescheid.",
    slotDueL: (n: number) => `Rate ${n}: fällig am`,
    slotDueD: "Die Fälligkeit im ersten Jahr des Bescheids.",
    slotAmountL: (n: number) => `Rate ${n}: Betrag (€)`,
    slotAmountD: "Der Betrag dieser Rate laut Bescheid; nennt er keinen, der Jahresbetrag geteilt durch die Zahl der Raten.",
    rhythmL: "Rhythmus",
    rhythmD: "Die Zahlweise, wie der Bescheid sie nennt; nur zur Information, die Erinnerungen folgen den Daten.",
    paymentModeL: "Zahlungsweise",
    paymentModeD:
      "„Erinnern“: eine Woche vor jeder Rate. „Lastschrift prüfen“: drei Tage danach, falls die Abbuchung fehlt. Leer lassen: Hausbuch nimmt Lastschrift an, sobald eine Rate per Lastschrift abgebucht wurde.",
    yearMoveD:
      "Das Jahr, in dem die Rechnung laut Zahlungsnachweis bezahlt wurde. Kosten zählen im Jahr der Zahlung; mit „Übernehmen“ zählt die Rechnung in diesem Jahr statt im bisherigen.",
    zveTaxYearD: "Das Jahr, über das der Bescheid die Einkommensteuer festsetzt („Bescheid für 20xx“).",
    zveL: "zu versteuerndes Einkommen (€)",
    zveD:
      "Die Zeile „zu versteuerndes Einkommen“ des Bescheids, nicht Summe der Einkünfte, Gesamtbetrag der Einkünfte oder Einkommen. Mit „Übernehmen“ wird sie zum zvE laut Bescheid für dieses Jahr (Steuern › Eure Angaben) und ersetzt einen früheren Bescheid desselben Jahres; die Steuerwirkung rechnet dann mit diesem Betrag statt mit der Schätzung.",
    // a Verwaltervertrag's Betrag
    feeL: "Vergütung pro Monat (€)",
    feeD:
      "Die Verwaltervergütung je Monat mit MwSt. Hausbuch rechnet sie aus dem Nettobetrag laut Vertrag; steht dort „zzgl. MwSt.“ ohne Satz, mit 19 %. Gebucht wird sie aus den Zahlungen im Kontoauszug, nicht aus dem Vertrag.",
  },
  en: {
    ulYearsL: "Useful life per the appraisal (years)",
    ulYearsD:
      "The building's remaining useful life per the appraisal (Gutachten), converted to the start: the handover, or 1 January of the valuation date's year if the appraisal was made in a later year. If the valuation date (Stichtag) is before that start, Hausbuch subtracts the full months in between; if it is after it, it adds them. Then it rounds up to whole years (the longer useful life is the cautious choice). With “Apply”, the building's AfA (depreciation) is computed over these years instead of the statutory useful life (§ 7 Abs. 4 Satz 2 EStG); it must be shorter than the statutory one.",
    ulFromL: "Applies from tax year",
    ulFromD:
      "The first year the shorter useful life applies to: the year of the handover, or the year of the valuation date if the appraisal was made years after the purchase. Before it, the statutory AfA (depreciation) stays.",
    prAmountL: "Renovation in the price, gross (€)",
    prAmountD:
      "The part of the purchase price that the purchase contract (Kaufvertrag) assigns to the seller's renovation, VAT included. With “Apply” it leaves the building's AfA (depreciation) basis (never the land's) and must stay below the building's share.",
    prNetL: "Renovation, net (€)",
    prNetD:
      "The amount without VAT: as printed in the contract, else computed by Hausbuch from the gross amount and the VAT rate the contract names. If the contract names neither, please type it. The 15% limit of the first three years is computed net.",
    prStartL: "Work begins",
    prStartD: "The day the renovation begins. It must be on or after the day of the handover.",
    prEndL: "Work ends",
    prEndD: "The day the renovation is finished. On this day it counts as done for the 15% limit.",
    prPaidL: "Purchase price paid on",
    prPaidD:
      "The day the purchase price (with this renovation) was paid. In that year the renovation is a repair expense (Erhaltungsaufwand, § 11 EStG). The contract does not state it, so please type it.",
    prClauseL: "Renovation clause",
    prClauseD:
      "The sentence of the purchase contract that obliges the seller to renovate after the handover. It stays with the entry and is quoted to the tax office if it asks.",
    amountL: "Amount (€)",
    nameL: "Name",
    kindL: "Type",
    noteL: "Note",
    dateL: "Date",
    referenceL: "Reference",
    taxYearL: "Tax year",
    validFromL: "Valid from",
    contractDateL: "Contract date",
    ibanL: "IBAN",
    privateCostAmountD:
      "This part of the bill with its share of the VAT. It is saved as a privately paid cost only with “Apply”; each bill makes its own line.",
    propLabelD: "A name of your choice to find the property by in Hausbuch. Left empty, it is named after its street and house number.",
    propKindD:
      "Flat, detached house or apartment building, as described in the purchase contract. For a flat the paperwork checklist also asks for the Wirtschaftsplan (owners' association budget) and the Hausgeldabrechnung (owners' association annual statement).",
    streetL: "Street",
    streetD: "The property's street, as in the purchase contract.",
    houseNumberL: "House number",
    houseNumberD:
      "The house number with any suffix, as in the purchase contract, e.g. 12a or 3-5, without the flat number (e.g. WE 03): that belongs in the unit's name. By the street and house number Hausbuch finds the property again in uploaded documents.",
    postalCodeL: "Postcode",
    postalCodeD: "The property's five-digit postcode.",
    cityL: "Town",
    cityD: "The town or municipality where the property is.",
    buildYearL: "Year built",
    buildYearD:
      "The year the building was completed, per the purchase contract, the listing or the energy certificate. It sets the AfA (depreciation) rate: before 1925 2.5%, from 1925 to 2022 2%, from 2023 3% a year.",
    notarizedL: "Notarisation (purchase contract notarised)",
    notarizedD:
      "The day the purchase contract was notarised: the date of the deed. From this day the ten years of the Spekulationsfrist (holding period for tax-free sale) run, after which a sale is tax-free.",
    purchaseDateL: "Handover (possession, benefits, burdens)",
    purchaseDateD:
      "The day the property passed to you per the purchase contract, usually after the purchase price was paid. The AfA (depreciation) runs from this month; the paperwork checklist asks for papers from this year.",
    purchasePriceL: "Purchase price (€)",
    purchasePriceD:
      "The purchase price per the purchase contract, without purchase costs such as the Grunderwerbsteuer (property transfer tax), the notary or the broker; those are separate entries under “Purchase costs”.",
    livingAreaL: "Living area (m²)",
    livingAreaD:
      "The living area of the whole flat in square metres, per the floor-area calculation or the purchase contract. It goes on the Anlage V (rental income form), Zeile (line on the form) 13, and is needed to compare your rent with the Mietspiegel (local rent index).",
    depotL: "Depot",
    depotD:
      "The depot under Accounts this transaction is booked on. Hausbuch preselects the depot whose number is on the document, and the only one if the document carries no number. If none is chosen, please choose the one whose number is on the document.",
    isinL: "ISIN",
    isinD: "The security's twelve-character identifier, as on the document.",
    securityL: "Security",
    securityD: "The fund's name, as on the document; it is called so under Investments.",
    movementKindL: "Transaction",
    movementKindD:
      "Purchase or sale per the trade confirmation, distribution per the income statement, transfer in or out when units moved between two own depots. A transfer is not a sale: the units keep their purchase date.",
    unitsL: "Units",
    unitsD:
      "The number of units the transaction moves: positive for a purchase and a transfer in, negative for a sale and a transfer out, 0 for a distribution.",
    movementAmountD:
      "For a purchase or sale the final amount (Ausmachender Betrag), negative for a purchase; for a distribution the gross amount in euros. With it Hausbuch looks for the booking on the depot's statement.",
    feesL: "Fees (€)",
    feesD: "Commission, brokerage and charges of this transaction together, per the confirmation.",
    taxWithheldL: "Taxes withheld (€)",
    taxWithheldD:
      "Capital gains tax, solidarity surcharge and church tax the bank withheld. They are evaluated with the Anlage KAP (capital income form) (phase 8).",
    occurredD: "The trade day, the payment day of a distribution or the day of the transfer.",
    movementRefD: "The bank's reference number. By it Hausbuch recognises the same transaction again, and the two sides of a transfer.",
    asOfL: "Reference date",
    asOfD: "The day for which the report states the holding.",
    declaredUnitsL: "Units per the report",
    declaredUnitsD:
      "The number of units per the report. Hausbuch compares it with the booked confirmations up to the reference date; if they agree, it takes the report's price.",
    declaredValueL: "Value per the report (€)",
    declaredValueD: "The position's market value on the reference date, per the report.",
    docTypeL: "Document type",
    docTypeD:
      "What kind of document this is, e.g. a bill, a statement or a notice (Bescheid). It decides which values are read and what the document counts for in the paperwork checklist.",
    subtypeL: "Subtype",
    subtypeD:
      "More precise than the type, e.g. purchase contract, lease or Grundsteuerbescheid (property tax notice). It sets the retention period and the paperwork checklist.",
    titleL: "Title",
    titleD: "A short name to find the document by.",
    docDateL: "Document date",
    docDateD:
      "The date printed on the document, e.g. the bill or notice date. Without a tax year the retention period counts from this date's year.",
    typingTaxYearD:
      "The year the document applies to, e.g. 2026 for the 2026 interest certificate. The paperwork checklist files yearly papers by it, and the retention period counts from this year.",
    amountTotalL: "Total amount (€)",
    amountTotalD:
      "The total per the document, gross for a bill. For bills and notices Hausbuch looks for the matching payment on the statement by it.",
    counterpartyL: "Counterparty",
    counterpartyD: "Who issued the document or who is paid, e.g. a tradesperson, the town treasury or the property manager.",
    periodStartL: "Period from",
    periodStartD:
      "The start of the period the document applies to, e.g. the accounting year of a Hausgeldabrechnung (owners' association annual statement).",
    periodEndL: "Period to",
    periodEndD: "The end of this period.",
    typingRefD:
      "The bill number or file reference per the document. If it is in a transfer's payment reference, that helps to match the payment to this receipt.",
    freeTextD: "Free text for you.",
    unitLabelD: "What the declaration of division or the purchase contract calls the unit, e.g. “WE 3” for flat no. 3, or a parking space.",
    meaL: "MEA (co-ownership share)",
    meaD:
      "Your share in the WEG's (owners' association's) common property (land, roof, stairwell …) per the declaration of division or the purchase contract, typed the German way, e.g. 56,18/1.000. The WEG usually splits the common costs, the Hausgeld (monthly payment to the owners' association), by it. Leave empty for rooms of a flat let one by one.",
    floorAreaL: "Floor area (m²)",
    floorAreaD:
      "The living area in square metres per the lease, the purchase contract or the floor-area calculation. Hausbuch does not compute with it yet; it is needed later, e.g. for the running-cost settlement.",
    roomsL: "Rooms",
    roomsD: "The number of rooms per the lease or the listing; half a room as ,5 (with a comma).",
    buildingShareL: "Building share (%)",
    buildingShareD:
      "The share of the purchase price that falls on the building; the rest is land, which is not depreciated. The building share is the basis of the AfA (depreciation).",
    splitNoteD: "Free text for you, e.g. how the value came about.",
    sharesL: "Ownership shares",
    sharesD:
      "Who owns which share of the property, per the purchase contract (e.g. „je zur Hälfte“, half each). Hausbuch matched the buyers in the contract to the owners on record by name.",
    ownershipFromD: "From when these shares apply. Empty at the purchase; a date only if the shares change later.",
    costKindD:
      "Which purchase cost this is: Grunderwerbsteuer (property transfer tax; the Finanzamt's notice), notary, land registry office, broker or other.",
    costAmountD:
      "The amount per the bill or notice. Purchase costs count towards the acquisition cost; their building share belongs to the AfA (depreciation) basis.",
    paidOnL: "Paid on",
    paidOnD: "The day of payment, per the statement.",
    costNoteD: "Free text for you, e.g. a bill number.",
    lenderL: "Bank",
    lenderD:
      "The lender named in the loan contract. When this name appears as the payee on the statement, Hausbuch also recognises the instalments by it.",
    contractNumberL: "Contract number",
    contractNumberD: "The loan or contract number in the loan contract; it tells several loans from the same bank apart.",
    principalL: "Loan amount (€)",
    principalD:
      "The loan amount in the loan contract (nominal amount). From it, the rate and the instalment Hausbuch computes the repayment schedule.",
    nominalRateL: "Nominal rate (% p.a.)",
    nominalRateD:
      "The fixed borrowing rate per year in the loan contract, not the effective annual rate. The repayment schedule computes each instalment's interest with it.",
    monthlyPaymentL: "Instalment (€ / month)",
    monthlyPaymentD:
      "The monthly instalment of interest and repayment in the loan contract. Hausbuch splits a debit of this amount into interest and repayment by the repayment schedule.",
    fixedUntilL: "Fixed rate until",
    fixedUntilD: "The end of the fixed-rate period in the loan contract. After it the repayment schedule uses the follow-up rate.",
    followUpL: "Follow-up rate (% p.a.)",
    followUpD:
      "Your assumption for the rate after the fixed-rate period, as long as no follow-up financing is agreed. Empty: the repayment schedule keeps the nominal rate.",
    disbursedL: "Paid out on",
    disbursedD:
      "The day the bank paid out the loan, from the statement or the payout confirmation. Interest runs in the repayment schedule from this day.",
    firstPaymentL: "First instalment on",
    firstPaymentD: "The day the first instalment is due, from the loan contract. The others follow monthly on the same day.",
    interestOnlyL: "Interest only before the first instalment",
    interestOnlyD:
      "When a loan is paid out in parts, the bank charges only interest on the amount paid out until the first full instalment; these payments are booked entirely as loan interest when the booking text names the interest at exactly this amount. The repayment schedule then starts with the first instalment.",
    loanIbanL: "Loan account (IBAN)",
    loanIbanD:
      "The IBAN of the loan account in the loan contract. It is stored only masked and as a one-way check value; by it Hausbuch recognises the instalments on the statement.",
    loanSignedD: "The day the loan contract was signed.",
    tenantNameL: "Name",
    tenantNameD: "The tenant's name, as in the lease.",
    emailL: "Email",
    contactD: "A contact detail, e.g. from the lease.",
    phoneL: "Phone",
    tenantIbanD:
      "The IBAN of the account the rent comes from. It is stored only masked and as a one-way check value; by it Hausbuch recognises the rent payments on the statement.",
    unitL: "Unit",
    tenancyUnitD:
      "The flat or room let. Hausbuch suggests the unit whose name fits the address and the flat or room given in the lease, or the property's only unit; otherwise choose it here.",
    startL: "Move-in",
    startD: "The day the tenancy starts per the lease.",
    tenancySignedD: "The day the lease was signed, usually next to the signatures.",
    fixedTermL: "Fixed term until",
    fixedTermD: "Only for a fixed-term lease: the agreed end. Empty if the lease is open-ended.",
    endL: "Move-out",
    endD:
      "Only for a tenancy that has already ended: the day it ended; otherwise leave empty. It sets how long lease papers and tenant data are kept.",
    rentModelL: "Rent model",
    rentModelD:
      "Fixed rent, stepped rent (the increases are already in the lease) or index rent (tied to the consumer price index), per the lease.",
    depositL: "Deposit (€)",
    depositD: "The deposit agreed in the lease.",
    depositFormL: "Type of deposit",
    depositFormD:
      "How the deposit is provided, per the lease. If one is agreed, the paperwork checklist asks for proof of the deposit.",
    depositBankL: "Bank of the deposit account",
    depositBankD: "The bank holding the deposit, e.g. per the account opening or the savings book.",
    depositIbanL: "IBAN of the deposit account",
    depositIbanD: "The IBAN of the deposit account. It is stored masked only.",
    opCostsL: "Service charges per the lease",
    opCostsD:
      "How the lease handles the service charges: as a prepayment with an annual settlement, as a flat rate without a settlement, or not separately at all (a rent including service charges that covers everything). Hausbuch reads it from the lease's service-charge clause. It decides on which Zeile (line on the form) of the Anlage V (rental income form) the amounts go and whether a service-charge settlement falls due. Left empty: prepayment.",
    dueDayL: "Rent due on day",
    dueDayD:
      "The day of the month the rent is due per the lease; „spätestens am dritten Werktag“ (by the third working day) is entered as 3. It decides whether rent paid around the turn of the year belongs to the old or the new year for tax (ten-day rule, § 11 EStG). Left empty: the 3rd.",
    coldRentL: "Base rent (€ / month)",
    coldRentD:
      "The monthly rent without service charges per the lease. With it and the service-charge prepayment Hausbuch recognises incoming rent payments and splits them.",
    prepaymentL: "Service-charge prepayment (€ / month)",
    prepaymentD: "The monthly prepayment on operating and heating costs per the lease, both together.",
    rentFromD: "The first day this rent applies, usually the move-in.",
    depositReceivedD: "The deposit amount received per the document.",
    receivedOnL: "Received on",
    receivedOnD: "The day the deposit came in, per the receipt or the statement.",
    tenancyL: "Tenancy",
    tenancyD:
      "The tenancy the deposit belongs to. Hausbuch suggests the one whose agreed deposit equals this amount, or the only one; otherwise choose it here.",
    certTaxYearD: "The year for which the certificate or statement shows the amount.",
    costClassD:
      "Follows the category: Geldbeschaffungskosten (loan costs) for the category Geldbeschaffungskosten, otherwise “Other”. On applying, Hausbuch sets it to match the chosen category.",
    categoryL: "Category",
    categoryD:
      "Sets the Zeile (line on the form) of the Anlage V (rental income form), as a booking from the rental account with this category would. Suggested from the bill's lines; change it if it does not fit.",
    privateLabelD: "What the costs were for; shown in the list of privately paid costs.",
    loanL: "Loan",
    loanD:
      "The loan whose interest the bank certifies. Hausbuch suggests the one whose bank and contract number fit, or the only one; otherwise choose it here.",
    taxAmountD:
      "The amount per the document. It is saved as a tax entry only with “Apply”, and then replaces an earlier entry of the same kind for this year.",
    performedOnL: "Date of the work",
    performedOnD:
      "When the work was done. The bill date is suggested; if the bill gives a date or period of the work, enter its last day. Hausbuch needs it for the 15% limit in the first three years after the purchase: if the work in those three years exceeds 15% of the building's value (net), it counts towards the acquisition cost instead of as maintenance (Erhaltungsaufwand).",
    netL: "Net (€)",
    netD: "The amount without VAT, from the bill's lines. The 15% limit is computed net; the gross amount is deducted.",
    annualL: "Annual amount (€)",
    annualD: "The Grundsteuer (property tax) assessed for one year, per the notice.",
    slotDueL: (n: number) => `Instalment ${n}: due on`,
    slotDueD: "The due date in the notice's first year.",
    slotAmountL: (n: number) => `Instalment ${n}: amount (€)`,
    slotAmountD: "This instalment's amount per the notice; if it names none, the annual amount divided by the number of instalments.",
    rhythmL: "Frequency",
    rhythmD: "The payment frequency the notice names; for information only, the reminders follow the dates.",
    paymentModeL: "Payment method",
    paymentModeD:
      "“Remind”: a week before each instalment. “Check direct debit”: three days after it, in case the debit is missing. Leave empty: Hausbuch assumes a direct debit as soon as an instalment has been debited by direct debit.",
    yearMoveD:
      "The year the bill was paid in, per the proof of payment. Costs count in the year of payment; with “Apply” the bill counts in this year instead of the previous one.",
    zveTaxYearD: "The year for which the notice assesses the income tax („Bescheid für 20xx“).",
    zveL: "Taxable income (zu versteuerndes Einkommen) (€)",
    zveD:
      "The line „zu versteuerndes Einkommen“ (taxable income) of the Einkommensteuerbescheid (income tax assessment), not „Summe der Einkünfte“, „Gesamtbetrag der Einkünfte“ or „Einkommen“. With “Apply” it becomes the year's taxable income per the assessment (Taxes › Your details) and replaces an earlier assessment of the same year; the tax effect then uses this amount instead of the estimate.",
    feeL: "Fee per month (€)",
    feeD:
      "The management fee per month including VAT. Hausbuch computes it from the net amount in the contract; if it says „zzgl. MwSt.“ (plus VAT) without a rate, with 19%. It is booked from the payments on the statement, not from the contract.",
  },
});

/** The suggestion section's own texts: titles, buttons, notices, hints. */
export const proposalsText = defineMessages({
  de: {
    noBookings:
      "Aus diesem Kontoauszug sind keine Buchungen eingelesen: die KI liest bei einem Kontoauszug nur Zeitraum und Salden.",
    noBookingsCsv:
      "Hausbuch liest dieses Format nicht selbst. Bitte für diesen Zeitraum den CSV-Export der Bank auf dem Konto hochladen (bei DKB: Umsätze › Exportieren › CSV).",
    countWholeNumber: "Bitte eine ganze Zahl ab 1 eingeben.",
    security: "Wertpapier",
    yes: "Ja",
    no: "Nein",
    // record titles
    typing: "Typisierung",
    property: "Immobilie",
    correction: (label: string) => `Korrektur: ${label}`,
    unit: "Einheit",
    unitNamed: (label: string) => `Einheit ${label}`,
    priceSplit: "Kaufpreisaufteilung",
    ownership: "Eigentumsanteile",
    cost: (label: string) => `Nebenkosten: ${label}`,
    costOtherNotice: (label: string) => `${label}, weiterer Bescheid`,
    loan: "Darlehen",
    tenant: (name: string) => `Mieter ${name}`,
    tenancy: "Mietverhältnis",
    rent: "Anfangsmiete",
    proofBill: "Welche Rechnung dieser Nachweis bezahlt",
    linkTo: (target: string) => `Verknüpfung: ${target}`,
    privateCost: (category: string) => `Von einem anderen Konto bezahlt: ${category}`,
    zve: "Einkommensteuerbescheid: zvE laut Bescheid",
    yearMove: "Von einem anderen Konto bezahlt: Jahr der Zahlung",
    holding: (security: string) => `Bestand laut Bericht: ${security}`,
    // stored values as text
    tenancyFrom: (date: string) => `Mietverhältnis ab ${date}`,
    assignedEntry: "zugeordneter Eintrag",
    owner: "Eigentümer",
    // where to type by hand
    createProperty: "Immobilie anlegen",
    createLoan: "Darlehen anlegen",
    createLoanAtProperty: "Darlehen bei der Immobilie anlegen",
    propertyCosts: "Nebenkosten der Immobilie",
    costsAtProperty: "Nebenkosten bei der Immobilie",
    createTenancy: "Mietverhältnis anlegen",
    typingBelow: "Typisierung unten",
    typingInSuggestion: "Typisierung im Vorschlag",
    manualEntry: "Von Hand eingeben",
    manualInCard: "Typ und Felder im Vorschlag unten eintragen und übernehmen",
    manualBelow: "das Dokument unten typisieren und verknüpfen",
    // the section
    suggestion: "Vorschlag",
    starting: "Startet …",
    loading: "Lädt …",
    bankSyncFile:
      "Diese Datei hat Hausbuch beim Bankabruf von der Bank geholt. Sie wird nicht automatisch ausgelesen: gebucht wird aus den Umsatzdaten der Bank, ein Kontoauszug als PDF ist der Nachweis dazu.",
    notReadYet: "Dieses Dokument wurde noch nicht automatisch ausgelesen.",
    containsTenantData: "Enthält Mieterdaten",
    readAutomatically: "Automatisch auslesen",
    waiting: "Wartet auf das Auslesen …",
    reading: "Wird ausgelesen …",
    readingTakes: "Lange Verträge brauchen bis zu einer Minute; die Seite aktualisiert sich von selbst.",
    confirmRerunReplace: "Das Dokument neu auslesen? Dieser Vorschlag wird ersetzt.",
    confirmRerunNew: "Das Dokument neu auslesen? Das legt einen neuen Vorschlag an.",
    blockedAllowed:
      "Dieses Dokument enthält Mieterdaten und wurde deshalb nicht an die KI geschickt. Inzwischen ist das für den Haushalt freigegeben; es lässt sich jetzt neu auslesen.",
    blockedBefore:
      "Dieses Dokument enthält Mieterdaten. Solche Dokumente werden erst an die KI geschickt, wenn das für den Haushalt freigegeben ist: unter",
    settings: "Einstellungen",
    blockedAfter: ", „Mieterdokumente von der KI lesen lassen“. Bis dahin bitte von Hand eingeben.",
    readAgain: "Neu auslesen",
    typingOnly: "Erkannt wurde nur die Art des Dokuments; diese Typisierung lässt sich übernehmen, die Felder von Hand ergänzt.",
    couldNotRead: "Konnte nicht gelesen werden:",
    decided: (status: string, at: string | null): string =>
      `Vorschlag ${status === "applied" ? "übernommen" : status === "rejected" ? "verworfen" : "ersetzt"}${at ? ` am ${at}` : ""}.`,
    retry: "Erneut versuchen",
    // what an apply did
    applied: "Übernommen.",
    nothingChanged: "Nichts angelegt oder geändert.",
    verb: (mode: string): string => (mode === "create" ? "angelegt" : mode === "correction" ? "korrigiert" : "geändert"),
    typed: "Dokument typisiert",
    proofLinked: "als Zahlungsnachweis der Rechnung zugeordnet",
    linkedWith: (target: string) => `verknüpft mit ${target}`,
    propertyDone: (verb: string) => `Immobilie ${verb}`,
    notarizedShort: "Notartermin",
    handoverShort: "Übergang",
    corrected: (what: string) => `${what} korrigiert`,
    unitDone: (verb: string) => `Einheit ${verb}`,
    priceSplitDone: "Kaufpreisaufteilung erfasst",
    ownershipDone: "Eigentumsanteile festgelegt",
    costDone: (label: string, created: boolean) => `Nebenkosten (${label}) ${created ? "erfasst" : "mit Beleg verknüpft"}`,
    loanDone: (verb: string) => `Darlehen ${verb}`,
    tenantDone: (name: string, verb: string) => `Mieter ${name} ${verb}`,
    tenancyDone: (verb: string) => `Mietverhältnis ${verb}`,
    rentDone: "Anfangsmiete erfasst",
    depositDone: "Kautionseingang erfasst",
    taxInputDone: (title: string) => `${title} als Steuerangabe erfasst`,
    zveDone: "zvE laut Bescheid erfasst",
    yearMoveDone: "Rechnung ins Jahr der Zahlung verschoben",
    movementDone: "Wertpapiervorgang auf dem Depot gebucht",
    holdingDone: "Bestand laut Bericht erfasst und mit den Abrechnungen abgeglichen",
    // the review form
    reviewForm: "Vorschlag prüfen",
    reviewIntro:
      "Bitte jeden Wert mit der Fundstelle vergleichen. Gespeichert wird erst mit „Übernehmen“; jeder Eintrag läuft dabei durch dieselben Prüfungen wie beim Eingeben von Hand.",
    confirmReject: "Den Vorschlag verwerfen? Es wird nichts angelegt oder geändert.",
    applying: "Übernimmt …",
    apply: "Übernehmen",
    rejecting: "Verwirft …",
    reject: "Verwerfen",
    skipLink: "nicht verknüpfen",
    skipCreate: "nicht anlegen",
    skipChange: "nicht ändern",
    willLink: "Das Dokument wird verknüpft mit: ",
    unchangedNote: "Stimmt mit dem Gespeicherten überein; beim Übernehmen ändert sich hier nichts.",
    priceSplitRecorded: "Diese Aufteilung ist schon erfasst.",
    newProperty: "der neu angelegten Immobilie",
    newLoan: "dem neu angelegten Darlehen",
    newEntry: "dem neu angelegten Eintrag",
    proofPays: "Dieser Zahlungsnachweis bezahlt:",
    viewBill: "Rechnung ansehen",
    noneOfThese: "keine dieser Rechnungen",
    fieldOptions: (label: string) => `${label}: Vorschläge aus dem Dokument`,
    choose: "– wählen –",
    sourcePage: (page: number) => `S. ${page}`,
    showSource: " – Fundstelle anzeigen",
    quoted: (quote: string) => `„${quote}“`,
    // a field's hint
    notProposedBool: "Nicht im Vorschlag; bei Bedarf von Hand ankreuzen.",
    notProposed: "Nicht im Vorschlag; bei Bedarf von Hand eintragen.",
    notRead: "Nicht ausgelesen; bei Bedarf von Hand eintragen.",
    storedBefore: "Bisher beim Dokument gespeichert.",
    noUnitFits: "Keine Einheit passt eindeutig zum Mietvertrag; bitte wählen.",
    noTenancyFits: "Kein Mietverhältnis passt eindeutig; bitte wählen.",
    noLoanFits: "Kein Darlehen passt eindeutig zur Bescheinigung; bitte wählen.",
    chooseDepot: "Bitte das Depot wählen, dessen Nummer auf dem Dokument steht.",
    notFoundSeeNote: "Im Dokument nicht als Wert gefunden; siehe Hinweis oben.",
    notFound: "Im Dokument nicht gefunden.",
    computedFrom: (inputs: string) => `Berechnet aus: ${inputs}.`,
    noSource: "Ohne Fundstelle (vom Programm gesetzt).",
    // nothing to pick yet
    noLoan: "Noch kein Darlehen angelegt. Bitte zuerst ",
    noLoanLink: "das Darlehen anlegen",
    pickAfterIt: "; danach steht es hier zur Wahl.",
    noTenancy: "Noch kein Mietverhältnis angelegt. Bitte zuerst ",
    noTenancyLink: "das Mietverhältnis anlegen",
    noUnit: "Noch keine Einheit angelegt. Bitte zuerst bei der Immobilie ",
    noUnitLink: "die Einheit anlegen",
    pickAfterHer: "; danach steht sie hier zur Wahl.",
    noUnitOpen: "Noch keine Einheit angelegt. Bitte zuerst bei der Immobilie (",
    overview: "Übersicht",
    noUnitClose: ") die Einheit anlegen; danach steht sie hier zur Wahl.",
    // the source and the confidence
    noBrowser: "Dieser Dateityp öffnet nicht im Browser.",
    openOriginal: (page: number) => `Original auf S. ${page} öffnen`,
    confidence: (level: string, checks: string) => `Sicherheit ${level}${checks ? ` (${checks})` : ""}`,
    stored: "Gespeichert: ",
    takeOrKeep: (label: string) => `${label}: übernehmen oder behalten`,
    take: "übernehmen",
    keep: "behalten",
  },
  en: {
    noBookings:
      "No bookings were read from this statement: the AI reads only the period and the balances of a statement.",
    noBookingsCsv:
      "Hausbuch does not read this format itself. Please upload the bank's CSV export for this period on the account (at DKB: Umsätze › Exportieren › CSV).",
    countWholeNumber: "Please enter a whole number from 1.",
    security: "Security",
    yes: "Yes",
    no: "No",
    typing: "Document type",
    property: "Property",
    correction: (label: string) => `Correction: ${label}`,
    unit: "Unit",
    unitNamed: (label: string) => `Unit ${label}`,
    priceSplit: "Purchase price split",
    ownership: "Ownership shares",
    cost: (label: string) => `Purchase costs: ${label}`,
    costOtherNotice: (label: string) => `${label}, further notice`,
    loan: "Loan",
    tenant: (name: string) => `Tenant ${name}`,
    tenancy: "Tenancy",
    rent: "Initial rent",
    proofBill: "Which bill this proof pays",
    linkTo: (target: string) => `Link: ${target}`,
    privateCost: (category: string) => `Paid from another account: ${category}`,
    zve: "Einkommensteuerbescheid (income tax assessment): taxable income per the assessment",
    yearMove: "Paid from another account: year of payment",
    holding: (security: string) => `Holding per the report: ${security}`,
    tenancyFrom: (date: string) => `Tenancy from ${date}`,
    assignedEntry: "assigned entry",
    owner: "Owner",
    createProperty: "Add property",
    createLoan: "Add loan",
    createLoanAtProperty: "Add the loan at the property",
    propertyCosts: "The property's purchase costs",
    costsAtProperty: "Purchase costs at the property",
    createTenancy: "Add tenancy",
    typingBelow: "Document type below",
    typingInSuggestion: "Document type in the suggestion",
    manualEntry: "Enter by hand",
    manualInCard: "enter the type and the fields in the suggestion below and apply",
    manualBelow: "set the document's type below and link it",
    suggestion: "Suggestion",
    starting: "Starting …",
    loading: "Loading …",
    bankSyncFile:
      "Hausbuch fetched this file from the bank during the bank sync. It is not read automatically: bookings come from the bank's transaction data, and a statement as a PDF is the proof of them.",
    notReadYet: "This document has not been read automatically yet.",
    containsTenantData: "Contains tenant data",
    readAutomatically: "Read automatically",
    waiting: "Waiting to be read …",
    reading: "Being read …",
    readingTakes: "Long contracts take up to a minute; the page updates by itself.",
    confirmRerunReplace: "Read the document again? This suggestion will be replaced.",
    confirmRerunNew: "Read the document again? This creates a new suggestion.",
    blockedAllowed:
      "This document contains tenant data and was therefore not sent to the AI. The household has allowed that since; it can be read again now.",
    blockedBefore: "This document contains tenant data. Such documents are sent to the AI only once the household allows it: under",
    settings: "Settings",
    blockedAfter: ", “Let the AI read tenant documents”. Until then, please enter it by hand.",
    readAgain: "Read again",
    typingOnly: "Only the kind of document was recognised; this document type can be applied and the fields added by hand.",
    couldNotRead: "Could not be read:",
    decided: (status: string, at: string | null): string =>
      `Suggestion ${status === "applied" ? "applied" : status === "rejected" ? "discarded" : "replaced"}${at ? ` on ${at}` : ""}.`,
    retry: "Try again",
    applied: "Applied.",
    nothingChanged: "Nothing added or changed.",
    verb: (mode: string): string => (mode === "create" ? "added" : mode === "correction" ? "corrected" : "changed"),
    typed: "Document type set",
    proofLinked: "assigned to the bill as proof of payment",
    linkedWith: (target: string) => `linked with ${target}`,
    propertyDone: (verb: string) => `Property ${verb}`,
    notarizedShort: "Notarisation date",
    handoverShort: "Handover",
    corrected: (what: string) => `${what} corrected`,
    unitDone: (verb: string) => `Unit ${verb}`,
    priceSplitDone: "Purchase price split recorded",
    ownershipDone: "Ownership shares set",
    costDone: (label: string, created: boolean) => `Purchase costs (${label}) ${created ? "recorded" : "linked with the receipt"}`,
    loanDone: (verb: string) => `Loan ${verb}`,
    tenantDone: (name: string, verb: string) => `Tenant ${name} ${verb}`,
    tenancyDone: (verb: string) => `Tenancy ${verb}`,
    rentDone: "Initial rent recorded",
    depositDone: "Deposit receipt recorded",
    taxInputDone: (title: string) => `${title} recorded as a tax entry`,
    zveDone: "Taxable income per the assessment recorded",
    yearMoveDone: "Bill moved to the year of payment",
    movementDone: "Securities transaction booked on the depot",
    holdingDone: "Holding per the report recorded and reconciled with the confirmations",
    reviewForm: "Review suggestion",
    reviewIntro:
      "Please compare each value with its source. Nothing is saved before “Apply”; each entry then goes through the same checks as when entered by hand.",
    confirmReject: "Discard the suggestion? Nothing will be added or changed.",
    applying: "Applying …",
    apply: "Apply",
    rejecting: "Discarding …",
    reject: "Discard",
    skipLink: "do not link",
    skipCreate: "do not add",
    skipChange: "do not change",
    willLink: "The document will be linked with: ",
    unchangedNote: "Matches what is stored; applying changes nothing here.",
    priceSplitRecorded: "This split is already recorded.",
    newProperty: "the newly added property",
    newLoan: "the newly added loan",
    newEntry: "the newly added entry",
    proofPays: "This proof of payment pays:",
    viewBill: "View bill",
    noneOfThese: "none of these bills",
    fieldOptions: (label: string) => `${label}: suggestions from the document`,
    choose: "– choose –",
    sourcePage: (page: number) => `p. ${page}`,
    showSource: " – show source",
    quoted: (quote: string) => `“${quote}”`,
    notProposedBool: "Not in the suggestion; tick by hand if needed.",
    notProposed: "Not in the suggestion; enter by hand if needed.",
    notRead: "Not read; enter by hand if needed.",
    storedBefore: "Stored with the document so far.",
    noUnitFits: "No unit clearly fits the lease; please choose.",
    noTenancyFits: "No tenancy clearly fits; please choose.",
    noLoanFits: "No loan clearly fits the certificate; please choose.",
    chooseDepot: "Please choose the depot whose number is on the document.",
    notFoundSeeNote: "Not found as a value in the document; see the note above.",
    notFound: "Not found in the document.",
    computedFrom: (inputs: string) => `Computed from: ${inputs}.`,
    noSource: "Without a source (set by the program).",
    noLoan: "No loan added yet. Please first ",
    noLoanLink: "add the loan",
    pickAfterIt: "; then it can be chosen here.",
    noTenancy: "No tenancy added yet. Please first ",
    noTenancyLink: "add the tenancy",
    noUnit: "No unit added yet. Please first, at the property, ",
    noUnitLink: "add the unit",
    pickAfterHer: "; then it can be chosen here.",
    noUnitOpen: "No unit added yet. Please first add the unit at the property (",
    overview: "Overview",
    noUnitClose: "); then it can be chosen here.",
    noBrowser: "This file type does not open in the browser.",
    openOriginal: (page: number) => `Open the original at p. ${page}`,
    confidence: (level: string, checks: string) => `Confidence ${level}${checks ? ` (${checks})` : ""}`,
    stored: "Stored: ",
    takeOrKeep: (label: string) => `${label}: apply or keep`,
    take: "apply",
    keep: "keep",
  },
});

/** A depot movement's kind (backend schemas/household.MovementKind). */
export const MOVEMENT_KIND_DE: Record<string, string> = {
  acquisition: "Kauf",
  disposal: "Verkauf",
  distribution: "Ausschüttung",
  internal_transfer_in: "Einbuchung (aus eigenem Depot)",
  internal_transfer_out: "Ausbuchung (in eigenes Depot)",
};
export const MOVEMENT_KIND_EN: Record<string, string> = {
  acquisition: "Purchase",
  disposal: "Sale",
  distribution: "Distribution",
  internal_transfer_in: "Transfer in (from an own depot)",
  internal_transfer_out: "Transfer out (to an own depot)",
};

/** A tax_input record's title, by the kind its key names. */
export const TAX_INPUT_TITLE_DE: Record<string, string> = {
  interest_certified: "Zinsbescheinigung: gezahlte Zinsen",
  ruecklage_spent: "Hausgeldabrechnung: Entnahme aus der Rücklage",
  grundsteuer_schedule: "Grundsteuerbescheid: Jahresbetrag und Fälligkeiten",
  useful_life: "Gutachten: kürzere Nutzungsdauer des Gebäudes",
  price_renovation: "Kaufvertrag: Renovierung des Verkäufers im Kaufpreis",
};
export const TAX_INPUT_TITLE_EN: Record<string, string> = {
  interest_certified: "Interest certificate: interest paid",
  ruecklage_spent: "Hausgeldabrechnung (owners' association annual statement): withdrawal from the reserve",
  grundsteuer_schedule: "Grundsteuerbescheid (property tax notice): annual amount and due dates",
  useful_life: "Appraisal (Gutachten): shorter useful life of the building",
  price_renovation: "Purchase contract (Kaufvertrag): the seller's renovation in the price",
};

/** The extraction fields a derived value names in `derived_from`. */
export const DERIVED_INPUT_DE: Record<string, string> = {
  purchase_price: "Kaufpreis",
  land_value: "Bodenwert",
  principal: "Darlehenssumme",
  nominal_rate: "Sollzins",
  initial_repayment_rate: "anfängliche Tilgung",
  interest_only_clause: "Klausel „bis Tilgungsbeginn nur Zinsen“",
  buyers: "Käufer",
  ownership_clause: "Erwerbsverhältnis (z. B. „je zur Hälfte“)",
  operating_costs_prepayment: "Betriebskosten-Vorauszahlung",
  heating_costs_prepayment: "Heizkosten-Vorauszahlung",
  street: "Straße",
  house_number: "Hausnummer",
  postal_code: "PLZ",
  unit_label: "WE-Nummer",
  rent_clause: "Mietklausel",
  operating_costs_clause: "Nebenkosten-Klausel des Mietvertrags",
  rent_due_clause: "Fälligkeitsklausel des Mietvertrags",
  amount: "Kautionsbetrag",
  fee_net: "Vergütung laut Vertrag (netto)",
  monthly_fee: "Vergütungsklausel (z. B. „zzgl. MwSt.“)",
  cost_lines: "Rechnungspositionen",
  amount_total: "Gesamtbetrag",
  remaining_useful_life: "Restnutzungsdauer laut Gutachten",
  valuation_date: "Bewertungsstichtag des Gutachtens",
  // Phase 3 D287: the Kaufvertrag's renovation clause
  renovation_amount: "Renovierung im Kaufpreis (brutto)",
  renovation_vat_rate: "Umsatzsteuersatz der Renovierung",
  // Phase 6 step 4: a depot reading's fields
  side: "Kauf oder Verkauf",
  units: "Stückzahl",
  net_amount: "Ausmachender Betrag",
  gross_amount_eur: "Bruttobetrag in Euro",
  net_amount_eur: "Auszahlung in Euro",
  positions: "Positionen des Berichts",
  direction: "Ein- oder Ausbuchung",
};
export const DERIVED_INPUT_EN: Record<string, string> = {
  purchase_price: "Purchase price",
  land_value: "Land value",
  principal: "Loan amount",
  nominal_rate: "Borrowing rate",
  initial_repayment_rate: "initial repayment",
  interest_only_clause: "clause „bis Tilgungsbeginn nur Zinsen“ (interest only until repayment starts)",
  buyers: "Buyers",
  ownership_clause: "Terms of acquisition (e.g. „je zur Hälfte“, half each)",
  operating_costs_prepayment: "Operating-cost prepayment",
  heating_costs_prepayment: "Heating-cost prepayment",
  street: "Street",
  house_number: "House number",
  postal_code: "Postcode",
  unit_label: "Flat number (WE)",
  rent_clause: "Rent clause",
  operating_costs_clause: "The lease's service-charge clause",
  rent_due_clause: "The lease's due-date clause",
  amount: "Deposit amount",
  fee_net: "Fee per the contract (net)",
  monthly_fee: "Fee clause (e.g. „zzgl. MwSt.“, plus VAT)",
  cost_lines: "The bill's lines",
  amount_total: "Total amount",
  remaining_useful_life: "Remaining useful life per the appraisal",
  valuation_date: "The appraisal's valuation date",
  renovation_amount: "Renovation in the price (gross)",
  renovation_vat_rate: "The renovation's VAT rate",
  side: "Purchase or sale",
  units: "Number of units",
  net_amount: "Final amount (Ausmachender Betrag)",
  gross_amount_eur: "Gross amount in euros",
  net_amount_eur: "Payout in euros",
  positions: "The report's positions",
  direction: "Transfer in or out",
};
