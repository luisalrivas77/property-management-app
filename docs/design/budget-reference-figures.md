# Destatis reference spending per household type (research, read 1 Dec 2026)

This is research for a proposed monthly budget. The reference figures act as a floor for a controllable need when the household has a goal, and as a cap at 125 % of the reference otherwise. Every figure below was read from the sources listed in section 1. Figures marked **derived** were added up or computed by me; they are not printed in the source.

## 0. The answer in brief

- **Use the EVS 2023 (Einkommens- und Verbrauchsstichprobe, statistic 63221), sheets 63221-33 and 63221-34.**
  - It is the only official table that splits couples by the number of children: none, 1, 2, and 3 or more. A child counts here only if it is under 18.
  - The figures are euros per household per month for 2023. The download is a free xlsx with no login.
- **The newer LWR 2024 (Laufende Wirtschaftsrechnungen, statistic 63111) is a cross-check only.**
  - It splits couples only into "with children" and "without", not by the number of children.
  - Its method also changed in 2024: one month of diary, with large purchases asked about for the past year. So it should not be mixed with the EVS in one rule file. For example, its car purchases for a couple without children read 238 €, against 133 € in the EVS, and price changes do not explain that gap.
- **GENESIS-Online is not usable here.**
  - It holds the LWR only up to 2022.
  - The guest login was refused (error code 15).
  - The 2023 and 2024 results exist only in the downloadable xlsx reports.
- **Only 11 references are safe.** They are listed in section 3, and almost all of them work at group level. Every other app code gets "none".
- **Prices:** the figures are in 2023 prices.
  - The consumer price index (2020 = 100) was 116,7 on average in 2023 and 126,5 in Oct 2026.
  - That gives an overall factor of **1.084 (derived)**.
  - Store the raw euros and the index values. Do not store pre-multiplied euros.

## 1. Sources (all read 1 Dec 2026)

| # | Source | URL | Notes |
|---|---|---|---|
| S1 | Statistischer Bericht "Einkommens- und Verbrauchsstichprobe – Hauptprogramm 2023" (article 5632203239005), xlsx | https://www.destatis.de/DE/Themen/Gesellschaft-Umwelt/Einkommen-Konsum-Lebensbedingungen/Ausstattung-Gebrauchsgueter/Publikationen/Downloads-Ausstattung/statistischer-bericht-einkommen-verbrauchsstichprobe-hauptprogramm-5632203239005.xlsx | Free download, no login. Consumption sheets: 63221-30 (household size), -31 (social status), -32 (household net income), -33 (household type), -34 (single parents and couples by number of children), -35 and -36 (region). Machine-readable `csv-63221-xx` sheets carry quality flags. Consumption results published 9 Dec 2025. Sheets -b01, -05, -12, -19, -26, -33, -40, -44, -48, -55 and -62 were corrected on 24 Jun 2026; -34 was not. The figures below come from the current file. |
| S2 | Statistischer Bericht "Laufende Wirtschaftsrechnungen 2024" (article 2150100247005), xlsx | https://www.destatis.de/DE/Themen/Gesellschaft-Umwelt/Einkommen-Konsum-Lebensbedingungen/Konsumausgaben-Lebenshaltungskosten/Publikationen/Downloads-Konsumausgaben/statistischer-bericht-laufende-wirtschaftsrechnungen-2150100247005.xlsx | Free download. Sheet 63111-04 is by household type; couples with children are not split by number. 12,415 households were recorded in all, 3,723 of them couples without children and 1,842 couples with children (sheet 63111-b01). Published 17 Aug 2026. Classification SEA 2021. |
| S3 | Qualitätsbericht EVS 2023 (PDF) | https://www.destatis.de/DE/Methoden/Qualitaet/Qualitaetsberichte/Einkommen-Konsum-Lebensbedingungen/einkommens-verbrauchsstichprobe-2023.pdf?__blob=publicationFile | Definition of rent (lines around "Miete/Eigentümermietwert"); notes on self-employed and high-income households. |
| S4 | Qualitätsbericht LWR 2024 (PDF) | https://www.destatis.de/DE/Methoden/Qualitaet/Qualitaetsberichte/Einkommen-Konsum-Lebensbedingungen/laufende-wirtschaftsrechnungen-2024.pdf?__blob=publicationFile | Same rent definition; the survey design. |
| S5 | Verbraucherpreisindizes Gesamtindex und 12 Abteilungen | https://www.destatis.de/DE/Themen/Wirtschaft/Preise/Verbraucherpreisindex/Tabellen/Verbraucherpreise-12Kategorien.html | Raw HTML parsed by me. "Verbraucherpreisindex insgesamt", 2020=100: annual average 2023 116,7; 2024 119,3; 2025 121,9; Sep 2026 126,6; **Oct 2026 126,5** (newest month on the page). |
| S6 | Destatis Open Data | https://www.destatis.de/DE/Service/OpenData/_inhalt.html | "Die statistischen Daten können unter den Bedingungen der Datenlizenz Deutschland 2.0 weiterverwendet werden." |
| S7 | Destatis Copyright (general) | https://www.destatis.de/EN/Service/Legal-Notice/CopyrightGeneral.html | Quoted in section 5.5. |
| S8 | GENESIS-Online API | https://genesis.destatis.de | The guest login GAST/GAST was refused (code 15). Not used. |

The xlsx imprint (S1, S2) reads: "© Statistisches Bundesamt (Destatis), 2026. Vervielfältigung und Verbreitung, auch auszugsweise, mit Quellenangabe gestattet."

## 2. Household types and the table

### 2.1 Which types exist

- **S1 sheet 63221-33** splits households into these types:
  - Alleinlebende (one person living alone)
  - Alleinerziehende (single parents)
  - Paare zusammen (all couples)
  - Paare ohne Kind (couples without children)
  - Paare mit Kind(ern) (couples with children)
  - Sonstige Haushalte (other households)
- **S1 sheet 63221-34** splits couples with children into one child, two children, and three or more children. It does the same for single parents.
- **The meaning of "Kind" (S1 and S2 footnote):** "Bei den Paaren mit Kind(ern) werden nur ledige Kinder unter 18 Jahren der Haupteinkommenspersonen oder der Ehe- beziehungsweise Lebenspartner und -partnerinnen mit einbezogen."
  - A couple living with an adult child is therefore a **"Sonstiger Haushalt"**, not a couple with a child.
- **No table splits by the children's ages.**
- **Income split:**
  - Sheet 63221-32 splits by household net income in eight bands, from "unter 1 000 EUR" to "5 000 EUR und mehr".
  - It is **not crossed with household type**, so it cannot refine the couple rows.
  - Sheet 63221-30 splits by household size, from 1 to 5+ persons.

**Which row fits the app's household (married couple plus N children):**

| Children under 18 | Row | EVS households recorded (S1 63221-b01) |
|---|---|---|
| 0 | Paare ohne Kind (63221-33, column H) | 16,381 |
| 1 | Paare mit einem Kind (63221-34) | 4,699 |
| 2 | Paare mit zwei Kindern (63221-34) | 4,144 |
| 3 or more | Paare mit drei und mehr Kindern (63221-34) | 1,216 |
| any child 18 or older living in | no fitting couple row | (Sonstige Haushalte) |

### 2.2 Monthly euros per household, Germany 2023 (S1)

How to read this table:
- Values come from the `csv-63221-33` and `csv-63221-34` sheets, matched by row order.
- `(x)` means 25 to 99 households, so the value has limited reliability.
- `/` means fewer than 25 households, so no value is published.
- The layout sheets print `(x)` cells as negative numbers. The csv sheets are authoritative.
- Rows in **bold** are divisions; the other rows are sub-rows of the division above them.
- Column P0 is a couple without children; P1, P2 and P3+ are couples with one, two, and three or more children.

| # | Row | P0 | P1 | P2 | P3+ |
|---|---|---|---|---|---|
| 0 | **Nahrungsmittel, Getränke, Tabakwaren und Ähnliches** | 495 | 580 | 674 | 799 |
| 1 | Nahrungsmittel, alkoholfreie Getränke | 435 | 526 | 619 | 740 |
| 2 | alkoholische Getränke, Tabakwaren und Ähnliches | 60 | 54 | 55 | 58 |
| 3 | **Bekleidung und Schuhe** | 116 | 166 | 198 | 223 |
| 6 | Bekleidung für Kinder (unter 14 Jahren) | 2 | 34 | 51 | 63 |
| 8 | Schuhe und Schuhzubehör | 19 | 29 | 39 | 48 |
| 10 | **Wohnen, Energie, Wohnungsinstandhaltung** | 1278 | 1371 | 1553 | 1615 |
| 11 | Wohnungsmieten und Ähnliches | 982 | 1082 | 1221 | 1269 |
| 12 | Energie | 244 | 248 | 273 | 291 |
| 13 | Wohnungsinstandhaltung | 52 | 42 | 59 | 55 |
| 14 | **Innenausstattung, Haushaltsgeräte und -gegenstände** | 172 | 193 | 207 | 227 |
| 15 | Möbel, Einrichtungsgegenstände, lose Teppiche | 71 | 87 | 92 | 97 |
| 18 | Reparatur, Miete, Leasing von Haushaltsgeräten | 2 | 2 | 2 | (3) |
| 21 | Verbrauchsgüter für den Haushalt | 17 | 19 | 21 | 24 |
| 22 | Dienstleistungen von Haushaltshilfen und häusliche Dienste | 11 | 11 | 12 | 17 |
| 23 | **Gesundheit** | 156 | 86 | 89 | 101 |
| 24 | Hilfsmittel für die Gesundheit | 24 | 11 | 13 | 15 |
| 25 | Arzneimittel, medizinische Erzeugnisse | 43 | 29 | 27 | 28 |
| 26 | Gesundheitsdienstleistungen (ambulant und stationär) | 89 | 46 | 49 | 58 |
| 27 | **Verkehr** | 424 | 514 | 538 | 583 |
| 28 | Personenkraftwagen (auch Leasing) | 133 | 162 | 159 | 179 |
| 29 | Kraft- und Fahrräder inkl. E-Bikes und Pedelecs | 16 | 21 | 28 | 29 |
| 30 | Ersatzteile und Zubehör | 17 | 24 | 25 | 26 |
| 31 | Kraft- und Schmierstoffe | 114 | 141 | 150 | 161 |
| 32 | Wartung, Reparaturen an Privatfahrzeugen | 63 | 62 | 71 | 80 |
| 33 | sonstige Dienstleistungen (Verkehr) | 27 | 45 | 46 | 48 |
| 34 | Personenbeförderungsdienstleistungen | 48 | 55 | 52 | 56 |
| 35 | Transportdienstleistungen für Waren (auch Briefe und Pakete) | 5 | 4 | 5 | 4 |
| 36 | **Information und Kommunikation** | 149 | 175 | 176 | 192 |
| 37 | Telefone und andere Geräte (ohne Verträge) | 9 | 10 | 12 | 16 |
| 38 | Computer, Laptops, Tablets (ohne Software) | 9 | 12 | 11 | 14 |
| 44 | Software (ohne Spiele) | 3 | 3 | 3 | 4 |
| 45 | Dienstleistungen für Festnetz, Mobilfunk, Internet | 69 | 79 | 80 | 86 |
| 46 | Reparatur und Miete von Geräten | 1 | 1 | 1 | (2) |
| 47 | andere Dienstleistungen und Gebühren | 37 | 43 | 43 | 40 |
| 48 | **Freizeit, Sport und Kultur** | 321 | 340 | 404 | 439 |
| 51 | Geräte und Ausrüstungen für Sport und Camping | 10 | 16 | 19 | 26 |
| 53 | Spielwaren und Hobbys | 25 | 54 | 68 | 79 |
| 55 | Haustiere, Produkte für Haustiere | 18 | 19 | 18 | 21 |
| 56 | Freizeitdienstleistungen | 47 | 65 | 84 | 86 |
| 57 | Kulturdienstleistungen | 32 | 40 | 50 | 58 |
| 58 | Bücher (auch CD-ROMs, E-Book-Downloads) | 11 | 14 | 17 | 22 |
| 59 | Zeitungen, Zeitschriften und Ähnliches | 26 | 9 | 11 | 12 |
| 61 | Pauschalreisen | 106 | 72 | 84 | 77 |
| 62 | **Bildungsdienstleistungen** | 13 | 66 | 92 | 91 |
| 63 | Nachhilfeunterricht | (0) | 5 | 6 | (6) |
| 64 | Gebühren für Bildungseinrichtungen und Kinderbetreuung (ohne Verpflegung) | 13 | 61 | 86 | 85 |
| 65 | **Gastronomie- und Beherbergungsdienstleistungen** | 266 | 297 | 334 | 320 |
| 66 | Gastronomiedienstleistungen | 170 | 197 | 216 | 201 |
| 67 | Beherbergungsdienstleistungen | 96 | 100 | 118 | 119 |
| 68 | **Versicherungs- und Finanzdienstleistungen** | 7 | 8 | 7 | 7 |
| 69 | Versicherungsdienstleistungen | / | / | / | / |
| 70 | Finanzdienstleistungen | 7 | 7 | 7 | 7 |
| 71 | **Andere Waren und Dienstleistungen** | 126 | 156 | 164 | 173 |
| 74 | Dienstleistungen für die Körperpflege | 44 | 42 | 41 | 39 |
| 75 | Körperpflegeartikel und -geräte | 40 | 65 | 69 | 74 |
| 76 | sonstige Dienstleistungen (Andere Waren) | 22 | 21 | 32 | 38 |
| 77 | **Private Konsumausgaben** | 3523 | 3953 | 4437 | 4770 |

**Notes on the table:**
- **Missing sub-rows:** sub-rows not shown here (clothing by person, small appliances, devices and so on) are in S1. The row numbers above follow the csv sheet's order.
- **Duplicate name:** two rows are both called "sonstige Dienstleistungen". Row 33 is under Verkehr; row 76 is under Andere Waren.
- **Cross-check with LWR 2024 (S2 sheet 63111-04, 2024 prices).** Couples without children / couples with children (not split by number):

  | Row | Without | With |
  |---|---|---|
  | Private Konsumausgaben | 3885 | 4664 |
  | Nahrungsmittel, alkoholfreie Getränke | 458 | 644 |
  | Wohnungsmieten | 1064 | 1283 |
  | Energie | 243 | 252 |
  | Kraft- und Schmierstoffe | 114 | 161 |
  | Personenkraftwagen | 238 | 278 |
  | Festnetz/Mobilfunk/Internet | 69 | 80 |

  The direction and size match the EVS, except for car purchases (the method change noted in section 0).
- **Income spread (S1 sheet 63221-32, all households).** This is the best evidence that these are averages, not minimums:

  | Row | Under 1 000 € net | 5 000 € and more net |
  |---|---|---|
  | Nahrungsmittel, alkoholfreie Getränke | 178 | 565 |
  | Wohnungsmieten | 412 | 1276 |

## 3. Mapping of app codes to reference rows

**Rule used.** The same number serves as both floor and cap. Being conservative therefore means the reference must be **at least as wide** as everything the app codes compared with it can contain.
- If the statistic is wider, the cap is looser and the floor protects more spending from cuts. Both err on the household's side.
- If the statistic is narrower, both the floor and the cap become too tight, and the mapping is refused.

**Two mismatches force group-level comparisons:**
- The app codes follow the **merchant**, for example "Supermarkt" or "Drogerie".
- The statistic follows the **purpose**, for example food or personal-care products.

**How to apply a reference:** compare the **sum** of the listed app codes' monthly spending with the reference. Each reference is computed for each household variant: couple_0, couple_1, couple_2 and couple_3plus.

**Values per reference, € per month, 2023 prices, EVS 2023:**

| Reference | App codes compared (summed) | EVS rows | couple_0 | couple_1 | couple_2 | couple_3plus | Strength |
|---|---|---|---|---|---|---|---|
| food_and_personal_care | hh_groceries, hh_supermarket, hh_bakery, hh_drugstore, hh_personal_care | 1+2+21+74+75 (derived) | 596 | 706 | 805 | 935 | approximate |
| dining | hh_dining, hh_restaurant, hh_cafe, hh_bar | 66 | 170 | 197 | 216 | 201 | approximate |
| clothing | hh_clothing | 3 | 116 | 166 | 198 | 223 | good |
| housing | hh_housing, hh_rent, hh_energy | 10 | 1278 | 1371 | 1553 | 1615 | weak (see 5.2) |
| health | hh_health, hh_pharmacy, hh_doctor, hh_dental_optical | 23 | 156 | 86 | 89 | 101 | weak (see below) |
| mobility_running | hh_mobility, hh_fuel, hh_car_service, hh_public_transport | 30+31+32+33+34 (derived) | 269 | 327 | 344 | 371 | approximate |
| postage | hh_postage | 35 | 5 | 4 | 5 | 4 | good |
| telecom | hh_telecom, hh_mobile_phone, hh_internet | 37+45 (derived) | 78 | 89 | 92 | 102 | good |
| home | hh_home | 14 | 172 | 193 | 207 | 227 | approximate |
| leisure | hh_leisure_travel, hh_outings, hh_hobbies, hh_toys, hh_sport, hh_books_media | 48 − 61 (derived) | 215 | 268 | 320 | 362 | approximate |
| travel | hh_travel, hh_lodging, hh_flights | 61+67+34 (derived) | 250 | 227 | 254 | 252 | weak |

**What the strength means:**
- **good:** the same scope and nearly every household spends on it.
- **approximate:** a group-level comparison between merchant and purpose, where the statistic is wider.
- **weak:** lumpy spending, many households with zero, or a definition mismatch. My recommendation is to show weak references for comparison only and never cap on them. That decision belongs to the parent.

**Why each mapping holds:**
- **food_and_personal_care:**
  - A supermarket or drugstore bill holds food, drinks, alcohol, cleaning products and toiletries. The statistic splits those by purpose, so all those purpose rows are summed.
  - hh_personal_care ("Friseur & Körperpflege") covers both services and products, so it joins this group rather than mapping to row 74 alone.
  - Small leak: a kiosk's newspapers (row 59) are not in the sum.
- **dining:** restaurants, cafés and bars are compared against the published row "Gastronomiedienstleistungen".
  - Whether take-away, snack bars and delivered meals count in that row or as food was **not verified** in a read source. So hh_fast_food and hh_delivery are left out of the sum; the row may still contain them, which only makes the statistic wider.
  - hh_sweets ("Eis & Süßes") is left out too, because shop-bought sweets would be food.
- **housing:**
  - hh_rent alone would be wrong. The rent row excludes heating and hot water, while a tenant's debit is often the warm rent, so the rent row is narrower than the code.
  - hh_energy alone would pass the rule (row 12, all household energy, is wider than the code). But whether the heating sits in the rent or the energy code depends on the lease, so the two only mean something together.
  - Only the division total (rent, energy and upkeep) is used, against the app's rent, energy and other-housing codes together.
  - hh_broadcast_fee and hh_flat_search are left out.
  - The rent row also contains the imputed rent of owner-occupiers (see 5.2).
- **health:**
  - Row 23 is the division "Gesundheit": aids, medicines, and outpatient and inpatient services. The LWR 2024 questionnaire (S4, questions 64 and 65) lists glasses and contact lenses under aids, and dentures, dentists and opticians under services. I did not find the EVS 2023 questionnaire's wording; both surveys use SEA 2021.
  - The same LWR questionnaire asks for the amount actually paid, "ohne den Anteil abzuziehen, der von Krankenkassen, (Zusatz-)Versicherungen oder Beihilfen zurückerstattet wurde bzw. wird", that is, before reimbursement. It separates statutory and privately insured households. Whether the EVS 2023 does the same was not verified.
  - **Rated weak:** the average is mostly statutory-insured households with small co-payments. A privately insured household pays its whole bills first, so a cap at 125 % of 86 € (about 108 €) would sit far below its bank lines.
  - A pharmacy also sells cosmetics, so hh_pharmacy is not mapped to row 25 alone.
  - The couple_0 value (156) is higher than the values with children. My inference, not a published finding: couples without children include many retired couples (see 5.3).
- **mobility_running:**
  - The sum covers fuel, servicing, parts, other transport services and passenger transport, so a car-free couple's tickets and a driving couple's fuel compare against the same total.
  - The EVS 2023 diary instructions (S3) name "Bahn, Bus, Taxi, Flugzeug" as passenger transport, so taxis and flights are in row 34.
  - hh_taxi is a want inside an otherwise need-only group, so it is left out of the app's sum. Its spending still sits in row 34 on the statistic's side.
  - Car purchases (row 28) and motorbikes and bikes (row 29) are excluded, as hh_car_purchase is a one-off.
  - Row 33 is in the statistic's sum, but hh_parking is **not** in the app's sum, because where parking sits was not verified in a read source. That keeps the statistic wider.
- **telecom:** row 45 (contracts) plus row 37 (phones), because the fallback code "Sonstiges Telefon & Internet" may hold a handset.
- **home:** the whole furnishings and appliances division. It overlaps with row 21 in food_and_personal_care. The overlap only makes both references wider, which is safe.
- **leisure:**
  - The whole leisure division without package holidays.
  - It includes pets, flowers and garden, newspapers and toys, so it is wider than the app's leisure codes plus hh_toys.
  - Whether gym fees and app subscriptions sit in rows 56 or 57 or under Information und Kommunikation was not verified. Because the reference is a group, this does not matter unless the app adds subscription codes to the sum, which it should not.
- **travel:** package holidays, lodging ("Beherbergungsdienstleistungen") and passenger transport. Flights are in row 34 by the diary instructions quoted above. Row 34 is also counted in mobility_running. Weak because travel is lumpy and many households have none in a given year.

**Codes with no reference (never capped):**

| App code(s) | Reason |
|---|---|
| hh_rent, hh_energy (each on its own) | definition mismatch, see housing above; compared only as part of the housing group |
| hh_broadcast_fee | it is surveyed: the EVS 2023 household questionnaire (S3) asks "Gebühren für Rundfunk und Fernsehen (bisher GEZ)" in its housing block, next to rent and upkeep. But which published row it lands in was not verified; fixed by law |
| hh_flat_search | one-off |
| hh_sweets | mixes ice-cream parlours (gastronomy) and shop sweets (food) |
| hh_fast_food, hh_delivery | not verified whether take-away and delivered meals count as gastronomy or food |
| hh_taxi | a want; kept out of the need-only mobility sum (its spending is inside row 34 on the statistic's side) |
| hh_kids_gear | no matching row: children's clothing (row 6) is narrower; prams, cots and car seats are spread over furniture and leisure goods |
| hh_family_child | fallback code; contents unknown |
| hh_pregnancy_birth | one-off |
| hh_electronics | one-off |
| hh_work_education | one-off; work equipment is not a consumption purpose the table isolates |
| hh_car_purchase | one-off |
| hh_car_tax | a tax; its placement (or exclusion) was not verified in a read source |
| hh_parking | placement not verified (row 33 likely, unconfirmed); its spending is not in any compared sum |
| hh_insurance, hh_ins_car, hh_ins_liability_contents, hh_ins_health, hh_ins_life | the row "Versicherungsdienstleistungen" is "/" for every couple type; whether premiums count as consumption was not confirmed in a read source |
| hh_subscriptions, hh_streaming, hh_pay_tv, hh_music_audio, hh_software, hh_cloud, hh_gaming, hh_news, hh_memberships | spread over several rows (Information und Kommunikation, Kultur, Freizeit, newspapers); placement not verified; no row is as wide as the group |
| hh_fees | fees to authorities; not a consumption purpose the table isolates |
| hh_gifts | a gift is booked by what was bought, in any row |
| hh_family_transfers | transfers, not consumption |
| hh_refund | negative spending |
| hh_other, hh_online_shopping | merchant or fallback codes with unknown purpose |

**Codes not in the brief but present in the app** (from `src/hausbuch/rules/categories.py`):
- hh_childcare matches row 64. That row also holds school and other education fees, so it is wider than the code; it is otherwise a good match. It is the single largest child-related row.
- hh_household_services matches row 22 only in part.

## 4. Draft `rules/budget/household_reference.yaml`

```yaml
# Reference spending per household type, from official German statistics.
# Source: Statistisches Bundesamt (Destatis), Statistischer Bericht
# "Einkommens- und Verbrauchsstichprobe – Hauptprogramm 2023" (article 5632203239005),
# sheets 63221-33 and 63221-34 (values from their csv- sheets), read 1 Dec 2026.
# Licence: Datenlizenz Deutschland 2.0 (dl-de/by-2-0), www.govdata.de/dl-de/by-2-0.
# Changes: sums of several published rows are marked derived: true (Destatis asks
# that modifications be identified as such).
# Amounts are EUR per household per month, in 2023 prices. Do not pre-multiply;
# uprate on read with the price index below.
source:
  publisher: Statistisches Bundesamt (Destatis)
  table: "EVS 2023, Statistischer Bericht 5632203239005, sheets 63221-33 (couple_0), 63221-34 (couple_1..3plus)"
  url: https://www.destatis.de/DE/Themen/Gesellschaft-Umwelt/Einkommen-Konsum-Lebensbedingungen/Ausstattung-Gebrauchsgueter/Publikationen/Downloads-Ausstattung/statistischer-bericht-einkommen-verbrauchsstichprobe-hauptprogramm-5632203239005.xlsx
  year: 2023
  read_on: 2026-12-01
  licence: dl-de/by-2-0
price_index:
  series: "Verbraucherpreisindex für Deutschland, insgesamt, 2020=100"
  url: https://www.destatis.de/DE/Themen/Wirtschaft/Preise/Verbraucherpreisindex/Tabellen/Verbraucherpreise-12Kategorien.html
  base_year_average: {year: 2023, value: "116.7"}
  latest: {month: 2026-10, value: "126.5"}
  read_on: 2026-12-01
household_types:
  couple_0: {label: "Paare ohne Kind", children_under_18: 0, sheet: 63221-33}
  couple_1: {label: "Paare mit einem Kind", children_under_18: 1, sheet: 63221-34}
  couple_2: {label: "Paare mit zwei Kindern", children_under_18: 2, sheet: 63221-34}
  couple_3plus: {label: "Paare mit drei und mehr Kindern", children_under_18_at_least: 3, sheet: 63221-34}
  # A couple with a child aged 18 or older living in is "Sonstige Haushalte": no reference.
references:
  - key: food_and_personal_care
    source: "Destatis, EVS 2023, Statistischer Bericht 5632203239005"
    table: {couple_0: "63221-33", couple_1: "63221-34", couple_2: "63221-34", couple_3plus: "63221-34"}
    year: 2023
    read_on: 2026-12-01
    evs_rows:
      - "Nahrungsmittel, alkoholfreie Getränke"
      - "alkoholische Getränke, Tabakwaren und Ähnliches"
      - "Verbrauchsgüter für den Haushalt"
      - "Dienstleistungen für die Körperpflege"
      - "Körperpflegeartikel und -geräte"
    derived: true
    measures: "Food, drinks, tobacco, household cleaning and consumables, personal-care products and services (hairdresser), by purpose, whatever shop sold them."
    does_not_measure: "Newspapers bought at a kiosk; medicines; anything a supermarket sells outside these purposes."
    strength: approximate
    monthly_eur: {couple_0: 596, couple_1: 706, couple_2: 805, couple_3plus: 935}
    app_codes: [hh_groceries, hh_supermarket, hh_bakery, hh_drugstore, hh_personal_care]
  - key: dining
    source: "Destatis, EVS 2023, Statistischer Bericht 5632203239005"
    table: {couple_0: "63221-33", couple_1: "63221-34", couple_2: "63221-34", couple_3plus: "63221-34"}
    year: 2023
    read_on: 2026-12-01
    evs_rows: ["Gastronomiedienstleistungen"]
    derived: false
    measures: "Published row Gastronomiedienstleistungen (eating and drinking out). Whether take-away and delivered meals are in it was not verified."
    does_not_measure: "Lodging; sweets and ice cream bought in shops (food)."
    strength: approximate
    monthly_eur: {couple_0: 170, couple_1: 197, couple_2: 216, couple_3plus: 201}
    app_codes: [hh_dining, hh_restaurant, hh_cafe, hh_bar]
  - key: clothing
    source: "Destatis, EVS 2023, Statistischer Bericht 5632203239005"
    table: {couple_0: "63221-33", couple_1: "63221-34", couple_2: "63221-34", couple_3plus: "63221-34"}
    year: 2023
    read_on: 2026-12-01
    evs_rows: ["Bekleidung und Schuhe"]
    derived: false
    measures: "Clothing and shoes for every household member, children included, with repairs and cleaning."
    does_not_measure: "Baby equipment other than clothing."
    strength: good
    monthly_eur: {couple_0: 116, couple_1: 166, couple_2: 198, couple_3plus: 223}
    app_codes: [hh_clothing]
  - key: housing
    source: "Destatis, EVS 2023, Statistischer Bericht 5632203239005"
    table: {couple_0: "63221-33", couple_1: "63221-34", couple_2: "63221-34", couple_3plus: "63221-34"}
    year: 2023
    read_on: 2026-12-01
    evs_rows: ["Wohnen, Energie, Wohnungsinstandhaltung"]
    derived: false
    measures: "Rent including cold service charges (sewage, waste) but excluding heating and hot water; for owner-occupiers and rent-free households an imputed rent instead (Eigentümermietwert); all household energy; upkeep of the dwelling."
    does_not_measure: "Mortgage interest or repayment; the broadcast fee (placement not verified); moving costs."
    strength: weak   # national average mixing tenants with imputed owner rents
    monthly_eur: {couple_0: 1278, couple_1: 1371, couple_2: 1553, couple_3plus: 1615}
    app_codes: [hh_housing, hh_rent, hh_energy]
  - key: health
    source: "Destatis, EVS 2023, Statistischer Bericht 5632203239005"
    table: {couple_0: "63221-33", couple_1: "63221-34", couple_2: "63221-34", couple_3plus: "63221-34"}
    year: 2023
    read_on: 2026-12-01
    evs_rows: ["Gesundheit"]
    derived: false
    measures: "Published division Gesundheit: medical aids, medicines, outpatient and inpatient services. Glasses and dentists are named there in the LWR 2024 questionnaire (same SEA 2021); the EVS 2023 wording was not read."
    does_not_measure: "Health insurance premiums. Whether the EVS records amounts before or after reimbursement was not verified (the LWR 2024 asks for them before reimbursement)."
    strength: weak   # mostly statutory-insured co-payments; far below a privately insured household's bills
    monthly_eur: {couple_0: 156, couple_1: 86, couple_2: 89, couple_3plus: 101}
    app_codes: [hh_health, hh_pharmacy, hh_doctor, hh_dental_optical]
  - key: mobility_running
    source: "Destatis, EVS 2023, Statistischer Bericht 5632203239005"
    table: {couple_0: "63221-33", couple_1: "63221-34", couple_2: "63221-34", couple_3plus: "63221-34"}
    year: 2023
    read_on: 2026-12-01
    evs_rows:
      - "Ersatzteile und Zubehör"
      - "Kraft- und Schmierstoffe"
      - "Wartung, Reparaturen an Privatfahrzeugen"
      - "sonstige Dienstleistungen (Verkehr)"
      - "Personenbeförderungsdienstleistungen"
    derived: true
    measures: "Published rows for vehicle parts, fuel, servicing, other vehicle services and passenger transport (the EVS diary names Bahn, Bus, Taxi, Flugzeug as passenger transport)."
    does_not_measure: "Buying or leasing a car or bike. Vehicle tax, insurance and parking: placement not verified."
    strength: approximate   # average over households with and without a car
    monthly_eur: {couple_0: 269, couple_1: 327, couple_2: 344, couple_3plus: 371}
    app_codes: [hh_mobility, hh_fuel, hh_car_service, hh_public_transport]   # hh_taxi (a want) left out; its spending is inside row 34
  - key: postage
    source: "Destatis, EVS 2023, Statistischer Bericht 5632203239005"
    table: {couple_0: "63221-33", couple_1: "63221-34", couple_2: "63221-34", couple_3plus: "63221-34"}
    year: 2023
    read_on: 2026-12-01
    evs_rows: ["Transportdienstleistungen für Waren (auch Briefe und Pakete)"]
    derived: false
    measures: "Letters, parcels and other transport of goods."
    does_not_measure: "-"
    strength: good
    monthly_eur: {couple_0: 5, couple_1: 4, couple_2: 5, couple_3plus: 4}
    app_codes: [hh_postage]
  - key: telecom
    source: "Destatis, EVS 2023, Statistischer Bericht 5632203239005"
    table: {couple_0: "63221-33", couple_1: "63221-34", couple_2: "63221-34", couple_3plus: "63221-34"}
    year: 2023
    read_on: 2026-12-01
    evs_rows:
      - "Telefone und andere Geräte (Festnetz und mobil; ohne Verträge)"
      - "Dienstleistungen für Festnetz, Mobilfunk, Internet"
    derived: true
    measures: "Phone, mobile and internet contracts, and phone handsets."
    does_not_measure: "TV and streaming subscriptions; computers."
    strength: good
    monthly_eur: {couple_0: 78, couple_1: 89, couple_2: 92, couple_3plus: 102}
    app_codes: [hh_telecom, hh_mobile_phone, hh_internet]
  - key: home
    source: "Destatis, EVS 2023, Statistischer Bericht 5632203239005"
    table: {couple_0: "63221-33", couple_1: "63221-34", couple_2: "63221-34", couple_3plus: "63221-34"}
    year: 2023
    read_on: 2026-12-01
    evs_rows: ["Innenausstattung, Haushaltsgeräte und -gegenstände"]
    derived: false
    measures: "Furniture, appliances, home textiles, tools, household consumables and domestic help, with large items averaged over the year."
    does_not_measure: "Electronics (computers, TVs)."
    strength: approximate
    monthly_eur: {couple_0: 172, couple_1: 193, couple_2: 207, couple_3plus: 227}
    app_codes: [hh_home]
  - key: leisure
    source: "Destatis, EVS 2023, Statistischer Bericht 5632203239005"
    table: {couple_0: "63221-33", couple_1: "63221-34", couple_2: "63221-34", couple_3plus: "63221-34"}
    year: 2023
    read_on: 2026-12-01
    evs_rows: ["Freizeit, Sport und Kultur", "minus Pauschalreisen"]
    derived: true
    measures: "Leisure goods and equipment, toys and hobbies, pets, flowers and garden, leisure and culture services, books, newspapers, stationery."
    does_not_measure: "Package holidays; lodging; restaurants."
    strength: approximate
    monthly_eur: {couple_0: 215, couple_1: 268, couple_2: 320, couple_3plus: 362}
    app_codes: [hh_leisure_travel, hh_outings, hh_hobbies, hh_toys, hh_sport, hh_books_media]
  - key: travel
    source: "Destatis, EVS 2023, Statistischer Bericht 5632203239005"
    table: {couple_0: "63221-33", couple_1: "63221-34", couple_2: "63221-34", couple_3plus: "63221-34"}
    year: 2023
    read_on: 2026-12-01
    evs_rows: ["Pauschalreisen", "Beherbergungsdienstleistungen", "Personenbeförderungsdienstleistungen"]
    derived: true
    measures: "Published rows Pauschalreisen, Beherbergungsdienstleistungen and Personenbeförderungsdienstleistungen (flights included by the EVS diary instructions; also counted in mobility_running)."
    does_not_measure: "Eating out while travelling."
    strength: weak   # lumpy; many households have none in a year
    monthly_eur: {couple_0: 250, couple_1: 227, couple_2: 254, couple_3plus: 252}
    app_codes: [hh_travel, hh_lodging, hh_flights]
no_reference:   # never capped; reason per code in research section 3
  [hh_broadcast_fee, hh_flat_search, hh_sweets, hh_fast_food, hh_delivery, hh_taxi, hh_kids_gear, hh_family_child,
   hh_pregnancy_birth, hh_electronics, hh_work_education, hh_car_purchase, hh_car_tax,
   hh_parking, hh_insurance, hh_ins_car, hh_ins_liability_contents, hh_ins_health,
   hh_ins_life, hh_subscriptions, hh_streaming, hh_pay_tv, hh_music_audio, hh_software,
   hh_cloud, hh_gaming, hh_news, hh_memberships, hh_fees, hh_gifts, hh_family_transfers,
   hh_refund, hh_other, hh_online_shopping]
```

## 5. Caveats

### 5.1 The price level

- The figures are in 2023 prices.
- The consumer price index (S5, 2020 = 100) was 116,7 on average in 2023 and 126,5 in October 2026, the newest month on the page on 1 Dec 2026.
- The overall uprating factor is 126,5 ÷ 116,7 = **1.084 (derived)**.

**Do not uprate per category by the index's division numbers.**
- The index uses 12 divisions in the old COICOP order: 08 is "Post und Telekommunikation" and 12 is "Andere Waren und Dienstleistungen".
- The EVS uses 13 divisions in SEA 2021: "Information und Kommunikation" and "Versicherungs- und Finanzdienstleistungen" are separate divisions.
- The divisions also moved very differently between 2023 and Oct 2026:
  - food (01): 130,3 to 137,1 (+5 %)
  - restaurants and lodging (11): 119,5 to 136,9 (+15 %)
  - post and telecommunication (08): 99,8 to 100,0 (flat)
- So the single overall factor understates some categories and overstates others.

**Recommendation:** store the 2023 euros and both index values (as the yaml does), uprate on read with the overall index, and show the year of the data.

### 5.2 Housing measures the value of living somewhere, not the cash paid

S3 and S4 give this definition:

> "Die Mietzahlungen der Haushalte für Haupt- und Zweitwohnungen beinhalten die kalten Betriebskosten (Abwassergebühren, Müllabfuhr usw.), jedoch nicht die Ausgaben für Heizung und Warmwasser. Haushalten in selbstgenutztem Wohneigentum … wird eine fiktive Miete … unterstellt."

The LWR report (S4) adds that the imputed rents are included on the spending side.

What this means for the app:
- **Owner-occupiers:** their cash outflow (mortgage, Hausgeld) is a different thing from this row.
- **Tenants:** the row is a national average across tenants and imputed owners, at every rent level.
- **Size of the change:** S3 notes that housing costs rose strongly against 2018, partly because the sample changed.

So I rate housing as "weak": rent is rarely controllable month to month, and the figure is not a market rent for any particular place.

### 5.3 Averages, not minimums

Every figure is a mean over all households of the type, including:
- households with no spending in the category (no car, no travel that year, no pets);
- high-income households.

They are not subsistence or "Regelbedarf" levels. The income split (section 2.2) shows how wide the spread is.

Couples without children are likely older on average, many of them retired. That is my inference; no table crosses household type with age. It would explain why their health spending (156 €) is higher than that of couples with children (86 to 101 €).

S3 also notes a larger unexplained gap between income and spending for high-income households, so their spending may be under-reported.

### 5.4 Household types the table does not cover

- A couple living with a child aged 18 or older is a "Sonstiger Haushalt", so no couple row fits. A possible fallback is sheet 63221-30 (by number of persons), which was not drafted here.
- No row splits by the children's ages. A baby and a 17-year-old count the same.
- Every row is an average over all of Germany, with no regional split crossed with household type. Sheets 63221-35 and -36 split by region only.
- Self-employed households are in the survey, but S3 warns that their income and withdrawals are hard to measure.
- I found no stated income cut-off for the EVS in the parts of S3 I read, so I do not state one.

### 5.5 Licence

- **Open Data page (S6):** "Die statistischen Daten können unter den Bedingungen der Datenlizenz Deutschland 2.0 weiterverwendet werden. Diese ist durch den Sachverständigenrat der Open Definition als offene Lizenz anerkannt."
- **General copyright page (S7):**
  - "Reproduction and distribution, also of parts, are permitted provided that the source is mentioned."
  - "Re-use is permitted both for commercial and non-commercial purposes."
  - "It is, however, required to provide a source note."
  - "Amendments, deletions/abridgements or omissions, redesigns or other modifications shall be identified as such."

Two consequences for this public repository:
- The yaml can be committed with a source note.
- The summed rows must be marked as derived, as the draft does with `derived: true`.

### 5.6 Not verified

These points were not confirmed in a source I read. I searched every sheet of both workbooks and both quality reports offline for them; neither the workbooks nor the reports define what "Private Konsumausgaben" excludes.
- Whether insurance premiums and the vehicle tax are outside "Private Konsumausgaben". The insurance row is "/" for every couple type. The EVS sheets 63221-23 to -29 count households holding each kind of policy, not premiums. So I mapped none of these codes.
- Which published row holds the broadcast fee (it is surveyed in the housing block).
- Where parking, gym fees and digital subscriptions sit.
- Whether take-away and delivered meals count as gastronomy.
- Whether the EVS 2023 records health spending before reimbursement, as the LWR 2024 questionnaire does.

Each of these leaves its app code without a reference, or out of the compared sum, rather than guessing.
