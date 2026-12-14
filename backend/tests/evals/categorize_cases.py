# ruff: noqa: E501  (one line per case reads as a table)
"""The synthetic categorisation set (phase 10 §7.59, D672): fictional German bank lines with the
category the prompts' own wording gives them, in the case-file format of
hausbuch.evals.categorize (the same as `hausbuch evals categorize-export` writes).

FICTIONAL: the people, numbers, contracts and addresses are invented; the merchants are public
brands or invented names. Never a line, payee, IBAN or amount of the household: real lines are
exported outside the repository and given to the runner with --file.

Each line's input is the request's data as services.matching builds it for that account
(categorize_input on the rental account, with the property, its tenancy and its loan;
household_categorize_input on a private one, with the account's kind), the tenant already
replaced as the app replaces it. Every household group the prompt offers has at least one
line (uncategorized excepted), and every rental category but uncategorized has one. No line
asks for a transfer to one of the household's own accounts (internal_transfer_*, an own depot
or exchange): cold, without the accounts the app holds, the model cannot tell those from an
investment, and the app books them by the transfer matcher or a person's link (D162). The
expected code is the one the prompt's category list names for such a line; a line two codes
could fairly claim was left out, so a miss is the model's, not the set's. The expected codes
were still written by a person reading Claude's prompt, which a reader of the scores should
keep in mind.
"""

from hausbuch.evals.categorize import FORMAT

_PROPERTY = ["Wohnung Musterweg 5"]
_TENANCIES = ["Mietverhältnis WE 2: Kaltmiete 720.00 €, Nebenkostenvorauszahlung 160.00 €"]
_LOANS = ["Darlehen Beispielbank AG: Rate 1180.00 €"]


def _private(
    id: str,
    day: str,
    amount: str,
    name: str,
    purpose: str,
    expected: str,
    *,
    text: str = "Lastschrift",
    kind: str = "bank_current",
    last4: str | None = None,
) -> dict:
    return {
        "id": id,
        "account": "private",
        "tier": "synthetic",
        "expected": expected,
        "input": {
            "booking_date": day,
            "value_date": day,
            "amount": amount,
            "counterparty_name": name,
            "purpose": purpose,
            "booking_text": text,
            "iban_last4": last4,
            "account_kind": kind,
            "similar": [],
        },
    }


def _rental(
    id: str,
    day: str,
    amount: str,
    name: str,
    purpose: str,
    expected: str,
    *,
    text: str = "Überweisung",
    last4: str | None = None,
) -> dict:
    return {
        "id": id,
        "account": "rental",
        "tier": "synthetic",
        "expected": expected,
        "input": {
            "booking_date": day,
            "value_date": day,
            "amount": amount,
            "counterparty_name": name,
            "purpose": purpose,
            "booking_text": text,
            "iban_last4": last4,
            "properties": _PROPERTY,
            "tenancies": _TENANCIES,
            "loans": _LOANS,
            "similar": [],
        },
    }


_TENANT = "Mieter (Mietverhältnis WE 2)"
_CARD = "Kartenzahlung"
_IN = "Gutschrift"

PRIVATE_CASES = [
    # Income
    _private("p01", "2026-11-27", "3412.55", "Beispiel Software GmbH", "LOHN/GEHALT 11/2026 PERS.NR. 0815", "hh_salary", text="Gehalt/Rente", last4="3001"),
    _private("p02", "2026-11-14", "255.00", "Bundesagentur fuer Arbeit - Familienkasse", "KG-NR. 123FK456789 KINDERGELD 11/26", "hh_child_benefit", text=_IN),
    _private("p03", "2026-11-28", "1180.40", "L-Bank Elterngeldstelle", "Elterngeld Zahlung 11/2026 Az. EG-2026-0815", "hh_wage_replacement", text=_IN),
    _private("p04", "2026-10-09", "612.00", "Finanzamt Musterstadt", "ERSTATTUNG EST 2025 STNR 123/456/78901", "hh_tax_refund", text=_IN),
    # Home
    _private("p05", "2026-12-01", "-98.00", "eprimo GmbH", "Abschlag Strom Vertragskonto 400123456 12/2026", "hh_energy"),
    _private("p06", "2026-11-15", "-55.08", "Rundfunk ARD, ZDF, DRadio", "Beitragsnummer 123456789 Rundfunkbeitrag 10.2026 - 12.2026", "hh_broadcast_fee"),
    _private("p07", "2026-12-01", "-1150.00", "Wohnungsbau Muster eG", "Miete Dezember 2026 Whg 4.2", "hh_rent", text="Dauerauftrag"),
    # Groceries
    _private("p08", "2026-11-28", "-63.27", "REWE Markt GmbH", "REWE SAGT DANKE 28.11 18:42", "hh_supermarket", text=_CARD),
    _private("p09", "2026-11-21", "-18.45", "dm-drogerie markt", "dm fil. 1234 Musterstadt", "hh_drugstore", text=_CARD),
    # Eating out
    _private("p11", "2026-11-20", "-54.90", "Trattoria Da Marco", "Trattoria Da Marco Musterstadt", "hh_restaurant", text=_CARD),
    _private("p12", "2026-11-23", "-27.40", "Lieferando.de", "Bestellung 8H3K2Q Lieferando", "hh_delivery"),
    # Mobility
    _private("p13", "2026-11-18", "-71.30", "ARAL Station 2810", "ARAL Tankstelle Musterstadt", "hh_fuel", text=_CARD),
    _private("p14", "2026-12-01", "-58.00", "DB Vertrieb GmbH", "Deutschlandticket 12/2026 Abo-Nr. 99887766", "hh_public_transport"),
    # Insurance
    _private("p17", "2027-01-02", "-412.80", "HUK-COBURG", "Kfz-Versicherung Vertrag 123/456789 Beitrag 2027", "hh_ins_car"),
    _private("p18", "2027-01-02", "-89.50", "Musterversicherung AG", "Privathaftpflicht und Hausrat Vertrag 7788 Beitrag 2027", "hh_ins_liability_contents"),
    # Media and entertainment
    _private("p20", "2026-11-10", "-13.99", "Netflix International B.V.", "Netflix.com Mitgliedschaft", "hh_streaming"),
    _private("p21", "2026-11-12", "-10.99", "Spotify AB", "Spotify Premium P1234ABCD", "hh_music_audio"),
    _private("p22", "2026-11-01", "-30.00", "Sky Deutschland Fernsehen GmbH", "Ihr Sky Abo 11/2026 Kundennr. 123456789", "hh_pay_tv"),
    # Software and digital services
    _private("p24", "2026-11-08", "-23.99", "Adobe Systems Software Ireland", "Creative Cloud Fotografie-Abo", "hh_software", kind="credit_card", text=_CARD),
    # Phone and internet
    _private("p26", "2026-11-25", "-24.99", "Muster Mobilfunk GmbH", "Mobilfunkvertrag Rechnung 11/2026 Kundennr. 5550123", "hh_mobile_phone"),
    _private("p27", "2026-11-25", "-39.99", "1&1 Telecom GmbH", "DSL-Anschluss Rechnung 11/2026", "hh_internet"),
    # Health
    _private("p28", "2026-11-17", "-16.85", "Shop Apotheke", "Bestellung 987654 Shop Apotheke", "hh_pharmacy"),
    _private("p29", "2026-10-30", "-189.00", "Fielmann AG", "Brille Auftrag 4711 Filiale Musterstadt", "hh_dental_optical", text=_CARD),
    # Leisure
    _private("p31", "2026-10-02", "-42.00", "CTS Eventim", "Tickets Konzert Stadthalle Auftrag 77123", "hh_outings"),
    _private("p32", "2026-01-15", "-60.00", "Kleingartenverein Sonnenschein e.V.", "Mitgliedsbeitrag 2026", "hh_memberships"),
    # Travel
    _private("p33", "2026-09-12", "-312.00", "Booking.com", "Hotel Lisboa Centro 3 Naechte", "hh_lodging", kind="credit_card", text=_CARD),
    _private("p34", "2026-08-30", "-189.98", "Deutsche Lufthansa AG", "Flugticket FRA-LIS 220-1234567890", "hh_flights", kind="credit_card", text=_CARD),
    # Family and children
    _private("p35", "2026-12-06", "-34.99", "Spielwaren Teddy & Co", "Spielwaren Teddy & Co Musterstadt", "hh_toys", text=_CARD),
    # Other spending
    _private("p37", "2026-11-19", "-32.00", "Friseursalon Schnittpunkt", "Schnittpunkt Musterstadt", "hh_personal_care", text=_CARD),
    _private("p38", "2026-11-16", "-79.95", "Zalando SE", "Zalando Bestellung 10102345 Schuhe", "hh_clothing"),
    _private("p39", "2026-10-21", "-129.00", "IKEA Deutschland GmbH", "IKEA Einrichtungshaus Musterstadt", "hh_home", text=_CARD),
    _private("p40", "2026-11-29", "-249.00", "MediaMarkt", "MediaMarkt Musterstadt Kopfhoerer", "hh_electronics", text=_CARD),
    _private("p41", "2026-11-24", "-37.12", "AMAZON PAYMENTS EUROPE S.C.A.", "302-1234567-7654321 Amazon.de", "hh_online_shopping"),
    _private("p42", "2026-09-08", "-37.50", "Stadt Musterstadt Buergerbuero", "Gebuehr Reisepass Kassenzeichen 2026-0815", "hh_fees", text=_CARD),
    _private("p43", "2026-12-10", "-45.00", "Blumen Rosengarten", "Blumenstrauss Geburtstag", "hh_gifts", text=_CARD),
    _private("p44", "2026-12-02", "-300.00", "Maria Beispiel", "Unterstuetzung fuer Mama Dezember", "hh_family_transfers", text="Überweisung", last4="0042"),
    _private("p45", "2026-09-15", "-890.00", "IHK Akademie Musterstadt", "Weiterbildung Projektmanagement Kursgebuehr", "hh_work_education", text="Überweisung"),
    _private("p46", "2026-11-01", "-29.90", "FitX Deutschland GmbH", "Mitgliedsbeitrag Fitnessstudio 11/2026", "hh_sport"),
    _private("p47", "2026-11-26", "49.95", "Zalando SE", "Erstattung Retoure Bestellung 10102345", "hh_refund", text=_IN),
    _private("p48", "2026-11-13", "-5.49", "Deutsche Post AG", "Internetmarke Paket national", "hh_postage"),
    # Money put aside
    _private("p49", "2026-11-15", "-150.00", "Bausparkasse Musterstadt", "Sparrate Bausparvertrag 6612345 fuer Wohneigentum", "hh_investment_property"),
    # Tax-relevant spending
    _private("p51", "2026-12-12", "-50.00", "Aerzte ohne Grenzen e.V.", "Spende Nothilfe", "hh_donation", text="Überweisung"),
    _private("p52", "2026-12-01", "-230.00", "Kita Regenbogen", "Elternbeitrag Dezember 2026", "hh_childcare"),
    _private("p53", "2026-11-30", "-96.00", "Reinigungsservice Blitzblank", "Rechnung 2026-117 Wohnungsreinigung November", "hh_household_services", text="Überweisung"),
    _private("p54", "2026-12-10", "-1250.00", "Finanzamt Musterstadt", "EST-VORAUSZAHLUNG IV/2026 STNR 123/456/78901", "hh_tax_payment"),
    # Movements and the bank
    _private("p55", "2026-11-07", "-200.00", "Musterbank", "Bargeldauszahlung GA 1234 Musterstadt", "hh_cash", text="Bargeldauszahlung"),
    _private("p57", "2026-12-15", "-812.44", "Musterbank Kreditkarte", "Kreditkartenabrechnung 11/2026 Karte ...1234", "hh_credit_card"),
    _private("p58", "2026-11-30", "-4.95", "Musterbank", "Kontofuehrungsentgelt 11/2026", "bank_fees", text="Entgelt"),
]  # fmt: skip

RENTAL_CASES = [
    _rental("r01", "2026-12-01", "880.00", _TENANT, "Miete 12/2026 WE 2 inkl. Nebenkosten", "rent_cold", text=_IN),
    _rental("r02", "2026-12-02", "160.00", _TENANT, "Nebenkostenvorauszahlung 12/2026 WE 2", "operating_costs_prepayment", text=_IN),
    _rental("r03", "2026-07-14", "143.27", _TENANT, "Nachzahlung Nebenkostenabrechnung 2025 WE 2", "operating_costs_settlement", text=_IN),
    _rental("r04", "2026-03-28", "2160.00", _TENANT, "Mietkaution WE 2", "deposit_in", text=_IN),
    _rental("r05", "2026-03-10", "-1980.00", "[Mieter]", "Rueckzahlung Mietkaution WE 2 abzgl. Einbehalt Schoenheitsreparaturen", "deposit_out"),
    _rental("r06", "2026-02-02", "1500.00", "Erika Musterfrau", "Einzahlung vom Privatkonto fuer Ruecklage", "owner_transfer_in", text=_IN, last4="7001"),
    _rental("r07", "2026-12-20", "-500.00", "Erika Musterfrau", "Uebertrag Ueberschuss auf Privatkonto", "owner_transfer_out", last4="7001"),
    _rental("r08", "2026-03-31", "-412.33", "Beispielbank AG", "Zinsabrechnung Darlehen 6001234567 Q1 2026 Sollzinsen", "loan_interest", text="Abschluss"),
    _rental("r09", "2026-12-30", "-10000.00", "Beispielbank AG", "Sondertilgung Darlehen 6001234567", "loan_principal"),
    _rental("r10", "2026-02-20", "-386.75", "Notar Dr. Beispiel", "Kostenrechnung Grundschuldbestellung UR-Nr. 1234/2026", "loan_fees"),
    _rental("r11", "2026-04-30", "180000.00", "Beispielbank AG", "Darlehensauszahlung Darlehen 6001234567", "loan_disbursement", text=_IN),
    _rental("r12", "2026-12-03", "-310.00", "WEG Musterweg 5", "Hausgeld 12/2026 WE 2 Bewirtschaftungskosten", "hausgeld_umlagefaehig", text="Dauerauftrag"),
    _rental("r13", "2026-06-15", "-600.00", "WEG Musterweg 5", "Zufuehrung Erhaltungsruecklage lt. Wirtschaftsplan 2026 WE 2", "hausgeld_ruecklage"),
    _rental("r14", "2026-12-05", "-29.75", "Mietverwaltung Sorglos GmbH", "SE-Verwaltung Mietverwaltung WE 2 Dezember 2026", "property_management"),
    _rental("r15", "2026-11-15", "-98.40", "Stadtkasse Musterstadt", "Grundsteuer B 4. Quartal 2026 Kassenzeichen 5.012.345", "grundsteuer"),
    _rental("r16", "2026-01-10", "-84.20", "Musterversicherung AG", "Haus- und Grundbesitzerhaftpflicht Wohnung Musterweg 5 Beitrag 2026", "insurance"),
    _rental("r17", "2026-12-01", "-64.00", "Stadtwerke Musterstadt", "Abschlag Strom WE 2 Vertragskonto 300112233 12/2026", "electricity", text="Lastschrift"),
    _rental("r18", "2026-10-07", "-412.00", "Sanitaer Mueller GmbH", "Rechnung 2026-331 Reparatur Durchlauferhitzer WE 2", "repairs"),
    _rental("r19", "2026-05-22", "-18450.00", "Badsanierung Komplett GmbH", "Schlussrechnung Komplettmodernisierung Bad und Elektrik WE 2", "renovation"),
    _rental("r20", "2024-04-30", "-289000.00", "Notar Dr. Beispiel Anderkonto", "Kaufpreis Wohnung Musterweg 5 WE 2 UR-Nr. 0815/2024", "purchase_price"),
    _rental("r21", "2024-05-20", "-14450.00", "Finanzamt Musterstadt", "Grunderwerbsteuer Kaufvertrag vom 15.03.2024 Musterweg 5", "acquisition_cost"),
    _rental("r22", "2026-08-12", "-238.00", "Kanzlei Recht & Partner", "Honorar Mietrechtsberatung WE 2 Rechnung 26-118", "professional_fees"),
    _rental("r23", "2026-11-30", "-9.90", "Beispielbank AG", "Kontofuehrungsentgelt 11/2026", "bank_fees", text="Entgelt"),
    _rental("r24", "2026-09-03", "45.00", _TENANT, "Ersatz verlorener Wohnungsschluessel WE 2", "other_income", text=_IN),
    _rental("r25", "2026-02-11", "-59.90", "Immobilien Scout GmbH", "Inserat Mietwohnung WE 2 Laufzeit 4 Wochen", "other_expense"),
    _rental("r26", "2026-11-28", "-35.70", "WEG Musterweg 5 c/o Hausverwaltung Kraft", "Verwalterverguetung WEG 12/2026 WE 2", "hausgeld_verwaltung"),
]  # fmt: skip

SYNTHETIC = {"format": FORMAT, "source": "synthetic", "cases": PRIVATE_CASES + RENTAL_CASES}
