# Phase 11 spec: Absetzbares finden — the app looks for costs that lower the tax

Dec 14, 2026 · **Status: spec drafted 14 Dec 2026 by the architect on Luis's go of that day (build plan from 14 Dec 2026, point 2; the parked idea „Help finding deductible costs“ of 19 Nov 2026). Luis's go for steps 0 and 1 came the same day; both are built (see their rows and § As built at the end). Steps 2–5 are not started.**

| Step | What | State |
| --- | --- | --- |
| 0 | Spec PR: `schemas/deductions.py`, migration `0076_deduction_candidate` (the next free number on 14 Dec 2026; check again when the PR is opened), `rules/tax/deductions/2026.yaml`, the five fixture files of §13, the eval cases of §14 without recordings | **built 14 Dec 2026** (migration 0076; the readings of the spec it took are in § As built) |
| 1 | Rules and reads without a model: catalogue loader, code matchers, the decision rule, the stored decisions, the API | **built 14 Dec 2026**: the consent-off mode of §7 is complete (§ As built) |
| 2 | Documents: the extra fields of five document kinds, the own-home statement, candidates from documents | not started |
| 3 | The model flag behind the consent switch, its eval recorded for both providers | not started |
| 4 | Screens: the Steuern card and panel, the Zu prüfen card, the guide points (from the mockup of §12) | not started |
| 5 | Closing on the household's real 2026 data (§16) | not started |

**Read first:** `docs/ARCHITECTURE.md` (the seven principles; the non-goal „Tax advice: the app drafts and explains; the user decides“; § Build plan from 14 Dec 2026). `docs/phases/phase-4b.md` D97 (`return_input`), D110 (Jahresfragen), D112 (the small deductions), §16 (Dienstreisen). `docs/phases/phase-6.md` D159 (the household taxonomy), D161 (a rental cost paid privately), D168 as amended 12 Nov 2026 (the consent switch). `docs/phases/phase-10.md` D293 (bookings become proposed tax inputs). Code: `backend/src/hausbuch/rules/tax/booked_inputs.py` (its module text is the best description of what exists), `rules/household/taxonomy.py`, `rules/tax_guide.py`, `services/workspace_settings.py`.

## 1. Scope

**In**

- A catalogue of every deduction a German employee household with one rented-out flat can have (§4), as rule data per tax year, saying for each one where it is found, what the app asks, which fact it becomes and on which form it lands.
- Candidates found in three places: bank and card lines of the private accounts (a card is an account of its own; its purchases are lines like any other), lines of the rental account that the Anlage V does not already count (§6.4), and stored documents (receipts, invoices, certificates, and the Nebenkosten- or Hausgeldabrechnung of the home the household lives in).
- Two finders: code (always, every account) and the model (a flag with a reason, behind the existing consent switch for private lines).
- A decision rule in code: is the candidate covered by a fact already, does the year's rule allow it, how much room is left under the cap, what it changes in the estimate.
- A stored, append-only decision per candidate: confirmed (it became a fact), linked to a fact that was already there, or dismissed with a reason, so a dismissed one never comes back.
- The to-dos on Steuern and in Zu prüfen, in plain German.

**Out**

- New tax arithmetic. In the first build every confirmed candidate becomes a fact kind the app already computes (§4, D675). The deductions that need a new rule (außergewöhnliche Belastungen, Unterhalt, Schulgeld, Riester, the church tax paid or refunded by Bescheid, §35c) stay reminders and are listed with the reason.
- Capital and crypto income (phase 8, deferred).
- Any automatic claim. Nothing reaches a form without a person's „Übernehmen“ (principle 3), and nothing is claimed that the rule data does not cover (the non-goal „no tax advice“).
- Filing (phase 12, `docs/phases/phase-12.md`); this phase only makes sure the facts it writes carry what the forms ask (§4, last column).

## 2. Decisions taken in this spec

Numbering continues from phase 10's D672.

| # | Decision | Why |
| --- | --- | --- |
| D673 | **Its own short phase file, not a section of phase 4b.** Fixtures in `tests/fixtures/phase11/`. | The finder reads four phases' data (documents of phase 2, the Anlage V inputs of phase 3, the return inputs of 4b, the private lines of 6) and has its own table, eval and steps. `phase-4b.md` is 230 KB; a coder's brief should name one small file. Phase 4b stays the owner of every rule that computes. |
| D674 | **The catalogue is rule data per tax year**: `rules/tax/deductions/<year>.yaml` (`DeductionCatalogue`, §5), loaded by `registry.deductions(year)` with the latest-year fallback marked `reused_from`, as the tariff (D81). A closed list of kinds. Each names its legal basis, its target fact, its signals, its question, the form and line, and the *path* of its rate and cap in the files that already hold them (`tariffs/<year>.yaml`, `anlage_n/<year>.yaml`); no figure is copied into the catalogue. | Principle 5. One place per figure (D99: „read from there, not duplicated“). A new kind or a new payee word is a data PR. |
| D675 | **The first build adds finding, deciding and remembering, not new arithmetic.** A confirmed candidate is written as a `return_input` row or a `tax_input:private_cost` row through the existing services, by the existing create bodies with one new optional field `from_candidate` (§11). The rules of phase 3 and 4b compute the euro as today. One value class grows: `other_insurance` is one row per owner and year holding one sum (D97, `OtherInsuranceFact`), so several insurers cannot each write a row; it gains an optional list of items (§10) and a confirm adds an item to the owner's row of the year. | Every euro then comes from rules that are already reviewed and fixture-tested (principle 1). The gap Luis described is that costs are never *found*, not that they cannot be computed. |
| D676 | **Two finders.** (1) Code matchers run always, on every account: household codes, payee and purpose words, payees known from the rental account, document kinds. (2) The model flags a line code did not explain. It answers with one kind from the catalogue's closed list or „none“, a one-sentence reason that must quote words of the line, and a confidence. It never returns an amount, a percentage or a form line; the parser drops unknown keys. The question shown is the catalogue's question for that kind, not a sentence the model wrote. A flag is never accepted automatically, whatever its confidence. | Principle 1 and 3; tax-relevant codes are never auto-confirmed (D159). A fixed question per kind can be reviewed once and translated (D284); a model-written one cannot. *Tradeoff:* the brief says the model flags „with its reason and one question“; this takes the reason from the model and the question from data. If Luis wants the model's own question, it is one field more and an eval criterion more (Q-O410). |
| D677 | **Consent.** A private-account line goes to the model only while `ai_private_accounts_active` is true (`services/workspace_settings.py`), with exactly the fields phase 6 D168 allows for categorising. While it is off, private lines get the code matchers only (§7 says what that finds). The owners' own documents are read under the terms that already cover them (phase 2 §11.2, phase 4b D103), whatever the switch says; depot documents stay behind the switch (D168). | The switch exists for exactly this data. **Stale claim in the brief:** it says both members must agree. D168 was amended on 12 Nov 2026: the switching member's consent is enough (`CONSENTS_NEEDED = 1`), because the workspace has one member. This spec follows the code. |
| D678 | **Decisions are stored append-only in `deduction_candidate`** (migration 0076, §9): one row per found candidate and one superseding row per decision (confirmed with the fact's id, linked to an existing fact, dismissed with a coded reason, reopened). A second small table `deduction_scan` remembers which line or document the model has already looked at for which catalogue version. | Principle 4. `booked_inputs.py` says of today's proposals: „nothing stores a dismissal“, which is why three of its four groups cannot block and never go away. |
| D679 | **Nothing is counted twice.** (1) A line in a household code whose taxonomy row already proposes an input (donation, childcare, household services, wage replacement; `proposes` in `rules/household/taxonomy.py`) and a Dienstreisen line (D401) are never finder candidates: D293 and D401 own them. (2) A fact written from a candidate carries the payee label, so D293's cover rule sees it if the line is later re-booked into a tax code. (3) Before proposing, the rule looks for a current fact of the target kind with the same amount (± 0.01) within 10 days or the same document; it then asks „Ist das derselbe Eintrag?“ and „Ja“ links instead of writing. (4) A candidate whose fact was withdrawn is open again; for an item inside a one-per-year row (`other_insurance`) the test is whether the year's current row still holds an item naming the candidate, since every added item supersedes the row. | The worst failure of this feature is a cost claimed twice. |
| D680 | **Deciding is pure code** (`rules/tax/deductions/decide.py`, §8): tax year by the day of payment (§11 Abs. 2 EStG), the state, the room left under the kind's cap, and the effect as the difference of two runs of the whole-return estimate (with and without the candidate), once the person has filled what the line cannot say. | The model never judges whether or how much. The effect figure is the estimate's own, so the card and the Gesamt card cannot disagree. |
| D681 | **The household's own Nebenkosten- or Hausgeldabrechnung** is a new document subtype `own_home_costs_statement`. Code tells it from the rented flat's papers: a statement whose address matches a property in the app is the rental's and keeps its existing flow; one that matches none is proposed as the own home and the person confirms. Its positions are read with page and quote; code sorts each into Handwerker, haushaltsnah or „never“ by the catalogue's word list, and a §35a certificate of the landlord or Verwalter on the same document wins over the word list. The result is one `household_services` row per class with `source: nebenkostenabrechnung` (D112 (c) already defines it). The proposed tax year is the year the statement arrived; the person may change it. | Luis asked for it by name. The app stores no home address (phase 4b D96 keeps the owners' address out), so the test is „not one of the properties“, confirmed by the person. |
| D682 | **Documents become candidates.** `donation_receipt`, `childcare_invoice`, `household_services_invoice`, `insurance_contribution_certificate` and `work_expense_invoice` exist as subtypes and create no record today (phase 2 D131). Their extraction gains the few fields the target fact needs (§6.3), each shown with page and quote, and `rules/prefill.py` turns a read document into a candidate. | The person verifies a quoted value instead of typing it (phase 2's rule). |
| D683 | **Where the to-dos appear** (§12): one card „Absetzbares“ in Steuern › Eure Angaben with a side panel; one guide point per group in the step it belongs to; one card per tax year in Zu prüfen, counted once. Open candidates never block „Prüfen und abgeben“; the filing preview of phase 12 names their count. | One counted card, as the Jahresfragen (D110); a flood of single to-dos would bury the queue. |
| D684 | **When the model looks.** After each import, for that import's new private lines only, as the last job; and on the button „Absetzbares suchen“. A line or document is sent at most once per catalogue version. | Cost follows the number of lines sent. *Open:* Luis may prefer the button only (Q-O411). |
| D685 | **An eval set for the flag** (§14), scored per provider, sharing its anonymised-line generator with the categorisation set of D672. | The flag is a new model job; without a set the two providers cannot be compared (the gap D672 closes for categorising). |

## 3. What exists already (checked in the code, 14 Dec 2026)

- **Computed deductions** (phase 4b D100, D106, D108, D112, §16): commute, home office or work room, work equipment with AfA, telecom, union and association dues, training, other expenses, other insurance within the cap, §35a in three classes, donations within 20 % of the income, childcare at 80 % up to 4,800 € per child, business trips. All typed in the Jahresfragen or on Eure Angaben.
- **Proposals from bookings** (phase 10 D293, `rules/tax/booked_inputs.py`): confirmed private lines in the codes `hh_donation`, `hh_childcare`, `hh_household_services` and `hh_wage_replacement` are summed per year and payee and proposed minus the rows already there. Computed on read, nothing stored, so no dismissal. For §35a the amount is never taken from the bank line (only the labour part counts).
- **Trips from bookings** (D401): Dienstreisen lines chained into proposed trips.
- **Rental costs paid privately** (phase 4b D111, phase 2 D135, phase 6 D161): a bill of the flat that no rental-account line pays becomes a `private_cost` input; a private line that pays a recorded bill is proposed as its payment (`hh_property_cost`).
- **Not there:** a private line outside those codes is never looked at for tax (a laptop in `hh_electronics`, a course in `hh_online_shopping`, a liability insurance in `hh_ins_liability_contents`, a chimney sweep in `hh_housing`). The five tax document kinds of §6.3 are filed but propose nothing. The taxonomy row of `hh_property_cost` names `tax_input:private_cost` as its proposal, but no rule builds one from a line without a bill. The own home's statement has no document kind.

## 4. The catalogue: every deduction, and what the first build covers

„Computed“ means the first build proposes it and the existing rule computes it. „Reminder“ means the app still only reminds (as today) and says so; each has its reason. Legal bases are named for orientation; step 0 reads each one at gesetze-im-internet.de and records the sentence and the reading date in the YAML, as `tariffs/2026.yaml` does. No figure in this table is new rule data.

| Kind (catalogue key) | Basis | Found in (household codes by their key in `schemas/enums.py`) | Becomes | Form | First build |
| --- | --- | --- | --- | --- | --- |
| Work equipment (`work_equipment`): computer, phone, desk, chair, software, specialist books, tools | §9 Abs. 1 S. 3 Nr. 6, 7 | `hh_electronics`, `hh_software`, `hh_books_media`, `hh_home`, `hh_online_shopping`, `hh_work_education`; `work_expense_invoice` | `return_input:work_equipment` | Anlage N | Computed |
| Training (`training`): courses, exams, conferences | §9 Abs. 1 S. 1 | `hh_work_education`, `hh_software`, `hh_online_shopping`; `work_expense_invoice` | `return_input:training` | Anlage N | Computed |
| Union and professional bodies (`professional_association`) | §9 Abs. 1 S. 3 Nr. 3, §9a S. 3 | `hh_memberships`; payee words | `return_input:professional_association` | Anlage N | Computed |
| Phone and internet (`telecom`) | R 9.1 Abs. 5 LStR | `hh_mobile_phone`, `hh_internet`, `hh_telecom`: the year's sum | `return_input:telecom` | Anlage N | Computed |
| Other work costs (`other_expense`): applications, work clothing, job-related legal or liability insurance | §9 Abs. 1 S. 1 | Model flag; payee words | `return_input:other_expense` | Anlage N | Computed |
| Business trips | §9 Abs. 1 S. 3 Nr. 4a, 5a, Abs. 4a | Dienstreisen lines | `business_trip` (D398) | Anlage N | Exists (D401), untouched |
| Commute, home office, work room | §9 Abs. 1 S. 3 Nr. 4, §4 Abs. 5 S. 1 Nr. 6b, 6c | Not in bank lines (days, kilometres) | Jahresfragen | Anlage N | Exists, untouched. Later: a public-transport ticket as a hint that the real fares beat the flat rate |
| Tradesmen at home (`services_handwerker`): painter, plumber, electrician, chimney sweep, heating service | §35a Abs. 3 | `hh_housing`, `hh_home`, model flag; `household_services_invoice`; own-home statement | `return_input:household_services` | Anlage Haushaltsnahe Aufwendungen | Computed |
| Household services (`services_haushaltsnah`): cleaning, garden, winter service, caretaker, care at home, a removal firm | §35a Abs. 2 | The same | `household_services` | The same | Computed |
| Mini-job at home (`services_minijob`) | §35a Abs. 1 | Payee words (Minijob-Zentrale, Knappschaft-Bahn-See) | `household_services` | The same | Computed |
| Donations and membership fees to charities (`donation`) | §10b | Model flag; payee words; `donation_receipt` | `return_input:special_expense` | Anlage Sonderausgaben | Computed (lines in `hh_donation` stay D293's) |
| Childcare (`childcare`) | §10 Abs. 1 Nr. 5 | `childcare_invoice`; payee words in other codes | `return_input:childcare_cost` | Anlage Kind | Computed (lines in `hh_childcare` stay D293's) |
| Other insurance (`other_insurance`): liability, car liability, accident, disability, term life, supplementary health | §10 Abs. 1 Nr. 3a, Abs. 4 | `hh_ins_car`, `hh_ins_liability_contents`, `hh_ins_health`, `hh_ins_life`, `hh_insurance`; `insurance_contribution_certificate` | `return_input:other_insurance` | Anlage Vorsorgeaufwand | Computed. Usually changes nothing because health and care contributions fill the cap; the card says so (§8) and the row is kept for the form |
| Rental cost paid privately (`rental_private_cost`) | §9 Abs. 1 S. 1, §21 | Private lines to a payee known from the rental account or a rental document; model flag; bills (D135) | `tax_input:private_cost` | Anlage V | Computed |
| Rental-account line the Anlage V does not count (`rental_uncounted`) | §9 Abs. 1 S. 1, §21 | Rental-account debits confirmed as `other_expense` or `uncategorized` | no new fact: the line is re-booked into its category | Anlage V | Computed (by the Anlage V draft, once re-booked) |
| Outlay paid back from the rental account (`rental_reimbursed_outlay`) | §9 Abs. 1 S. 1, §21 | Rental-account `owner_transfer_out` lines whose purpose names a refund of an outlay | `tax_input:private_cost` | Anlage V | Computed |
| Health and care contributions, pension | §10 Abs. 1 Nr. 2, 3 | The wage certificate; from phase 12 the Belegabruf | `wage_certificate`, `vorsorge_override` | Anlage Vorsorgeaufwand | Exists, untouched |
| Church tax withheld from pay | §10 Abs. 1 Nr. 4 | The wage certificate | `wage_certificate` | Anlage Sonderausgaben | Exists, untouched |
| Church tax paid or refunded by Bescheid | §10 Abs. 1 Nr. 4 | A Finanzamt line; the Bescheid | none yet | Anlage Sonderausgaben | Reminder. The bank line is one sum of income tax, Soli and church tax; splitting it needs the Bescheid read line by line, which D129 does not do |
| Illness, glasses, dentist, medicines (`extraordinary`) | §33 | `hh_pharmacy`, `hh_doctor`, `hh_dental_optical` | none yet | Anlage Außergewöhnliche Belastungen | Reminder, as D112. Needs its own rule (the insurer's refunds, the zumutbare Belastung per band) and the lines are health data; second build. The Jahresfragen already show the zumutbare Belastung |
| Maintenance paid to relatives (`unterhalt`) | §33a Abs. 1 | `hh_family_transfers` | none yet | Anlage Unterhalt | Reminder. Many conditions (the recipient's own income and assets, the country group) |
| Disability and care flat amounts | §33b | Not in bank lines | none yet | Anlage Außergewöhnliche Belastungen | Reminder (a yes/no question, no finder) |
| School fees | §10 Abs. 1 Nr. 9 | `hh_family_child` | none yet | Anlage Kind | Reminder; a yes/no question first, a rule only if a household answers yes |
| Riester, Rürup | §10a, §10 Abs. 1 Nr. 2 b | The provider's certificate; from phase 12 the Belegabruf | none yet | Anlage AV, Anlage Vorsorgeaufwand | Reminder; the Belegabruf delivers both certificates, so it is built with phase 12 if a contract exists |
| Energy renovation of an owner-occupied home | §35c | Large tradesman bills | none yet | Anlage Energetische Maßnahmen | Reminder. Rare, large, needs the firm's certificate; excludes §35a for the same work |
| Tax-advice and tax-software costs | §9 Abs. 1 S. 1 (the work or rental part) | `hh_software`, payee words | `other_expense` or `private_cost` | Anlage N or V | Computed as `other_expense` or `rental_private_cost`, the person picks the share |
| Job-related removal, second household | §9 Abs. 1 S. 3 Nr. 5 | — | — | Anlage N | Out (phase 4b D108) |
| Party donations | §34g | — | — | — | Out (Luis, 26 Nov 2026) |

## 5. The rule data (`rules/tax/deductions/2026.yaml`, `schemas/deductions.py`)

`DeductionCatalogue`: `tax_year`, `version`, `flag_min_confidence`, `min_amount` (a line below it is never a candidate), `never_codes` (transfers between own accounts, the card settlement `hh_credit_card`, cash, depot, investment, rent, energy, groceries and the like: lines the finder skips and the model never sees for this job; a card purchase is a line of the card's own account, so with the settlement skipped it is found once), and `kinds`. One `DeductionKind`:

- `key`, `label_de`, `group` (`arbeit | haushalt | spenden | versicherung | kinder | vermietung`), `basis` (the paragraph, its sentence, `source_url`, `read_on`).
- `target`: `{table: return_input | tax_input, kind, preset}`, or `{action: rebook}` for a kind that writes no fact (`rental_uncounted`); `preset` are value fields the kind fixes (for `services_handwerker`: `service_class: handwerker`).
- `scope`: `owner | household | property`. An owner kind proposes the account's only owner, else the person picks (as `booked_inputs.py`).
- `signals`: a list of `{codes, strength: strong | weak, min_amount, payee_words, purpose_words, document_subtypes, known_rental_payee: bool, sum_per_year: bool}`. A strong signal makes a candidate by code alone. A weak one (a general shop code) does so only above its `min_amount`, and otherwise leaves the line to the model.
- `model_flag: bool` and `model_hint_de`: one line the prompt shows for this kind.
- `question_de`, `question_en`; `needs`: the fields the person must fill because no line says them, each a field of the target's value class as it exists in `schemas/employment.py` and `schemas/tax.py` (checked 14 Dec 2026): `professional_share` and `item_class` (`EquipmentFact`), `labour_cost` and `service_class` (`HouseholdServicesFact`), `recipient_label` (`SpecialExpenseFact`), `child_id` (`ChildcareFact`), `cost_class` (`PrivateCostValue`), the row's `owner_id`, the route's property; and one that is new, `insurance_type` (§10). The loader refuses a `needs` name the target class does not have.
- `limits`: paths into the year's other rule files, for the „room left“ line: for example `{rate: tariff.household_services.rate, cap: tariff.household_services.handwerker}`. The loader fails when a path does not resolve for that year.
- `form`: `{form: anlage_n | anlage_v | haushaltsnahe | sonderausgaben | vorsorgeaufwand | kind, line_key}`; `line_key` is a key of that form's mapping where one exists (Anlage N and V today), else filled by phase 12's mapping.
- `statement_words`: for the two §35a classes, the words of an own-home statement's positions (`hausmeister`, `treppenhausreinigung`, `gartenpflege`, `winterdienst` → haushaltsnah; `schornsteinfeger`, `aufzug`, `wartung` → Handwerker), with `labour_only: bool`, and the catalogue-level `statement_never` (`müll`, `wasser`, `grundsteuer`, `versicherung`, `verwaltung`, `heizkosten`, `rücklage`, `strom`).

Step 0 reads for the §35a word lists the BMF letter of 9 Nov 2016 (its Anlage 1 lists which services count and at what share) and records each entry's source line. A word the letter does not support is not added.

## 6. Finding candidates

### 6.1 Code matchers (`rules/tax/deductions/matchers.py`, pure)

Input: the year's confirmed allocations of every account with payee, purpose, code, account purpose and owners; the rental account's known payees and IBAN keys; the read documents with their subtype and fields; the current facts. Output: candidates, each with a `reason` code and its params. In order:

1. On private accounts, skip `never_codes`, the D293 codes and Dienstreisen (D679 (1)), credits, and lines below `min_amount`. On the rental account, only the two matchers of §6.4 run.
2. `sum_per_year` kinds: one candidate per owner and year from the code's sum (telecom: twelve lines of 39.99 € propose `bills_year` 479.88, `months` 12).
3. Strong signals: one candidate per payee and year for a recurring payee (an insurance premium), one per line otherwise.
4. Known rental payee on a private account: a private debit whose counterparty IBAN, or payee name by `rules/matching.same_payee`, equals a payee of confirmed rental-account allocations or of a document linked to a property, and that D161's bill matching did not already take.
5. Weak signals above their `min_amount`.
6. Documents (§6.3).

### 6.2 The model flag (`ai/prompts/flag_deductions.md`, job `flag_deductions`)

Sent: private lines of the year that steps 1–5 left without a candidate, that no fact or decision covers, and that `deduction_scan` does not list for this catalogue version; up to 50 lines per request. Rental-account lines are never sent by this job: the Anlage V already counts them by their category.

Per line the model sees what D168 allows and nothing more: counterparty name, purpose text, booking text, amount, booking date, the account's kind (never its label or its owner's name) and the line's confirmed household code. It also sees the catalogue's `model_flag` kinds with one line each. It answers per line `{kind | none, cited_text, reason_de, confidence}`.

Code then: drops an answer whose kind is not in the list, whose `cited_text` is not a substring of the line (`rules/quote_check.py`), or whose confidence is under `flag_min_confidence`; stores the rest as candidates `found_by = model`; and marks every sent line in `deduction_scan`, found or not. A purpose text that tries to instruct („als Werbungskosten absetzbar“) is data: it can at most cause a flag, which the person then answers.

### 6.3 Documents

| Subtype | New extraction fields (each with page and quote) | Candidate |
| --- | --- | --- |
| `household_services_invoice` | `labour_cost` (Arbeits-, Fahrt- und Maschinenkosten incl. VAT as printed), `material_cost`, `paid_in_cash` (the bill says „bar erhalten“), `service_text` | `services_handwerker` or `services_haushaltsnah` by the catalogue's words on `service_text`, else the person picks; `labour_cost` pre-filled |
| `work_expense_invoice` | `items` (text, gross amount), `purchase_date` | `work_equipment` or `training`; the person gives the work share |
| `donation_receipt` | `amount`, `donation_date`, `recipient`, `is_membership_fee` | `donation`, with the receipt as its document |
| `childcare_invoice` | `amount`, `period`, `provider`, `meals_amount` | `childcare`; meals are taken off (they do not count) |
| `insurance_contribution_certificate` | `insurance_type`, `premium_year`, `tax_year` | `other_insurance` |
| `own_home_costs_statement` (new, D681) | `address`, `period`, `positions` (text, the household's share), `certified_35a` (text, amount, class as printed) | One `household_services` row per class |

A document matched to a bank line and a candidate from that line are one candidate (the document is its evidence). A cash payment is `not_deductible` for §35a (Abs. 5 S. 3).

### 6.4 The rental account

A rental-account line confirmed in a category the year's rule set deducts is already on the Anlage V and is never a candidate; proposing it again would count it twice. Two things are left, both found by code, and the model flag is not needed for either (the rental account's lines already pass the categorising model of phase 2):

- **`rental_uncounted`**: a confirmed debit in `other_expense` or `uncategorized`, the two categories the rule set leaves undecided. The card asks „Wofür war diese Zahlung?“ and its button „Kategorie ändern“ opens the payment on top; the candidate is covered as soon as the line sits in a category the draft counts, and can be dismissed („Privat“, „Gehört nicht zur Wohnung“). No fact is written and nothing is stored but a dismissal.
- **`rental_reimbursed_outlay`**: an `owner_transfer_out` whose purpose text names a refund (`erstattung`, `auslage`, `rückzahlung`; the catalogue's words). An owner who pays a rental cost privately and takes the money back from the rental account leaves exactly this line, and the cost itself is on no account the Anlage V reads. The card asks „War das die Erstattung einer Auslage für die Wohnung? Dann bitte die Auslage eintragen.“ and proposes a `private_cost` row with the line's amount; D679 (3) checks first for a `private_cost` row or a bill of that amount.

*Deviation from the brief, stated plainly:* the brief asks for candidates from rental and private accounts alike. The rental account yields only these two kinds, because everything else on it is already counted by its category.

## 7. Consent, and what the app finds without the model

While „Private Konten mit KI zuordnen“ is off, no private line is sent (fixture `private_line_consent_off_not_sent`), `POST …/scan` answers with the number held back, and the panel shows one sentence: „KI für private Konten ist aus. Die App findet dann nur, was sie an der Kategorie oder am Namen erkennt.“ with „Einstellung öffnen“ (opens the switch on top, never leaves the panel).

Code alone finds: everything D293 and D401 find today; the telecom sum; insurance premiums by their codes; union dues, mini-job and chimney-sweep payments by payee words; anything in `hh_work_education`; larger purchases in `hh_electronics`, `hh_software` and `hh_books_media` (weak signals); private payments to a payee of the rental flat; every document of §6.3.

Code alone misses: work equipment and courses bought at a general shop below the weak threshold, a craftsman or a cleaner paid under a personal name, a donation or a rental cost whose payee says nothing. The model flag exists for these.

## 8. Deciding (`rules/tax/deductions/decide.py`, pure)

For one candidate, the year's catalogue, the other rule files and the current facts:

1. **Tax year**: the booking date's year; a document without a payment line takes its payment date if read, else its date; the own-home statement the year it arrived.
2. **State**, the first that applies: `covered` (a current fact names this line or document; not shown) → `maybe_covered` (D679 (3)) → `not_deductible` with a coded reason (`deduction.cash_payment`, `deduction.child_too_old`, `deduction.not_own_home`) → `needs_input` (a `needs` field is empty) → `ready`.
3. **Room left**: from `limits`, the cap minus what the current facts already use, in the cap's own unit (the §35a credit, the insurance cap, the donation ceiling). Shown as a fact: „Handwerker: 20 % der Arbeitskosten, höchstens 1.200 € im Jahr. Noch frei: 840 €.“
4. **Effect**, for `ready` only: `return_estimate` (or the Anlage V draft and the estimate for a rental cost) run with and without the proposed fact; the difference of the result. Zero is a valid answer and gets its own sentence: `deduction.below_allowance` („Zählt erst, wenn die Werbungskosten zusammen über 1.230 € liegen; bisher 870 €“) or `deduction.cap_full` („Der Höchstbetrag ist schon ausgeschöpft“). Such a candidate can still be taken over, because the form wants the row and the sum may cross the line later.

Speed: the estimate is pure; the service computes the effect only for the cards it returns and reuses one „without“ run per request. The coder times the read on the live data set before the review (the rule of 5 Dec 2026).

## 9. Data model: migration `0076_deduction_candidate`

`deduction_candidate` (forced row-level security by workspace, append-only with the grants of `return_input` in 0018):

- `id`, `workspace_id`, `tax_year`, `deduction_key` (validated by the service against the year's catalogue; no CHECK list, so a new kind needs no migration, as a `private_cost` class).
- The subject, exactly one by CHECK: `allocation_id` (FK), `document_id` (FK), `document_id` + `item_key` (a class of an own-home statement), or `group_key` (a D293 group and payee of the year, for a dismissed booked proposal).
- `found_by` (`rule | model`), `catalogue_version`, `reason` jsonb (`{code, params}` for a rule; `{text, cited_text, confidence, provenance_id}` for the model).
- `status` (`open | confirmed | linked | dismissed`), `dismiss_reason` (`private | reimbursed | already_claimed | not_ours | other`, required exactly when dismissed), `dismissed_amount` (for a group), `return_input_id`, `tax_input_id` (FKs; exactly one set when confirmed or linked).
- `supersedes_id` (unique), `recorded_at`, `recorded_by` (null for the finder).

The current row of a subject and kind is the one nothing supersedes. A dismissed D293 group returns only with the part above `dismissed_amount`. A candidate's rows are layers of its document: when a person deletes a document nothing relies on (phase 2 D193) they go with it; a confirmed candidate's fact holds the document and blocks the deletion as today.

`deduction_scan`: `workspace_id`, `allocation_id` or `document_id`, `catalogue_version`, `scanned_at`, unique per subject and version. A processing marker, not history.

Events (`schemas/events.py`): `deduction.found`, `deduction.confirmed`, `deduction.linked`, `deduction.dismissed`, `deduction.reopened`, with ids and codes only, never a line's text.

## 10. Schemas (`schemas/deductions.py`; the spec PR writes them)

`DeductionCatalogue`, `DeductionKind`, `DeductionSignal` (§5); `DeductionCandidate` (the stored row); `CandidateState`; `CandidateCard` (what the read returns: the candidate, its state, the reason as code and params, the question, `needs`, the pre-filled create body, `room_left`, `effect`, its sources: allocation ids with date, amount and payee, never the purpose text, and document ids); `DeductionOverview` (cards by group, counts per state, `ai_private_active`, `held_back`, `last_scan_at`); `FlagRequestLine` and `FlagAnswer` (§6.2); `DismissBody`. `ReturnInputCreate` and the `tax_input` create body gain `from_candidate: UUID | None`. `HouseholdServicesFact` gains optional `items` (label, amount) and `service_text`; `DocumentSubtype` gains `own_home_costs_statement`. `OtherInsuranceFact` gains optional `items`: `{insurance_type: liability | car_liability | accident | disability | term_life | supplementary_health | other, payee_label, amount, candidate_id | None}`; when items are present `amount` must equal their sum (a validator), so the rule of phase 4b §5.7 reads `amount` as before. A confirm with `from_candidate` on this kind is merged by the service under the workspace lock: it supersedes the owner's current row of the year with that row's items plus the new one. A current row typed by hand without items makes the candidate `maybe_covered` („Ist dieser Beitrag in den schon eingetragenen 420,00 € enthalten?“); „Nein“ keeps the typed sum as an item of type `other` and adds the new one.

## 11. API

- `GET /api/tax/{tax_year}/deductions` → `DeductionOverview`. Runs the code matchers and the decision rule on read, merged with the stored rows.
- `POST /api/tax/{tax_year}/deductions/scan` → 202; queues `flag_deductions` for the lines not yet scanned; answers `{queued, held_back}`.
- `POST /api/return-inputs` and `POST /api/properties/{id}/tax-inputs` with `from_candidate`: under the workspace lock the service checks that the candidate is current, open and of this target, writes the fact as today and the candidate's `confirmed` row in the same transaction; otherwise 409 `deduction.candidate_stale`. A candidate found by code and never stored is stored and confirmed in the same step.
- `POST /api/deduction-candidates/{id}/link` `{return_input_id | tax_input_id}`; `…/dismiss` `{reason}`; `…/reopen`.
- `POST /api/tax/{tax_year}/deductions/dismiss-booked` `{group, payee, amount}`: the dismissal D293's proposals lack.

Writes go through these routes only, so the preloaded answers stay valid (the rule „writes through the API“).

## 12. Screens and wording

**Steuern › Eure Angaben.** A card „Absetzbares“: the number of open proposals, one line „aus Konten und Belegen gefunden“, „›“. Its side panel lists cards by group („Arbeit“, „Haushalt und Handwerker“, „Spenden“, „Versicherungen“, „Kinder“, „Vermietung“), each card: the payee or the document's title, the amount paid, one line with the reason („Bezirksschornsteinfeger: zählt als Handwerkerleistung“). A tap opens the candidate on top with a way back: the question, one pre-filled form with only the fields of `needs`, the room-left sentence, the effect once it can be computed, and three buttons: „Übernehmen“, „Nicht absetzbar“ (then chips „Privat“, „Vom Arbeitgeber erstattet“, „Schon eingetragen“, „Gehört nicht uns“, „Anderes“), „Zahlung ansehen“ or „Beleg ansehen“ (on top). Below the groups, folded: „Übernommen (n)“ and „Nicht absetzbar (n)“ with „Zurückholen“. At the top, „Absetzbares suchen“ and, while the switch is off, the sentence of §7.

**The guide.** One point per group with open candidates, `deduction.candidates_open`, in „Eure Angaben“, or in the property's „Immobilie“ step for `rental_private_cost`. Never blocking.

**Zu prüfen.** One card per tax year with open candidates, counted once: „Absetzbares 2026: 7 Vorschläge“, question „Möchtest du die Vorschläge jetzt durchgehen?“, button „Vorschläge öffnen“ (the panel opens on top).

**Questions per kind** (catalogue texts, examples): „Hast du das beruflich genutzt? Zu welchem Anteil?“ (work equipment); „War das eine Fortbildung für deinen Beruf?“ (training); „Wie hoch sind die Arbeitskosten auf der Rechnung, ohne Material?“ (tradesman); „War das eine Spende? Dann bitte den Empfänger bestätigen.“ (donation); „Welche Versicherung ist das?“ (insurance); „War das für die vermietete Wohnung?“ (rental cost); „Ist das die Abrechnung eurer eigenen Wohnung?“ (own-home statement).

**Mockup note** (drawn before step 4, into the existing pages, not as a page of its own): in `docs/mockups/35e-redesign-steuern.html`, frames (1) Eure Angaben with the card „Absetzbares“, (2) its panel with two groups, one `needs_input` and one `ready` card, the folded lists, (3) a candidate open on top with the form, room-left and effect, (4) „Nicht absetzbar“ with the chips, (5) the „Ist das derselbe Eintrag?“ case, (6) the own-home statement's positions sorted into counted and never, (7) the consent-off sentence. In the Zu prüfen mockup (`35a`), the one card. Cards follow the app's rule: title, number, at most one short line; explanations in the panel.

## 13. Rule contracts and fixtures (`backend/tests/fixtures/phase11/`)

The fixtures are the contract. Expected euro figures are recomputed independently at step 0 from the rule files; the examples below use the 2026 figures already in `tariffs/2026.yaml` and `anlage_n/2026.yaml`.

**`deduction_catalogue.yaml`**: `catalogue_loads_2026`; `unknown_target_refused`; `limit_path_missing_refused`; `model_kind_without_question_refused`; `year_without_file_reuses_latest_marked`.

**`deduction_matchers.yaml`**: `telecom_sum_from_codes` (12 × 39.99 → `bills_year` 479.88, `months` 12); `insurance_one_candidate_per_payee`; `union_dues_by_payee_word`; `minijob_by_payee_word`; `chimney_sweep_in_housing_code` (89.50 in `hh_housing` → `services_handwerker`, labour pre-filled 89.50 because the word is `labour_only`); `known_rental_payee_on_private_account` (a private debit of 142.80 to the IBAN the rental account pays its insurer → `rental_private_cost` with the property); `weak_signal_above_threshold` (`hh_electronics` 1,299.00 → `work_equipment`, `needs: work_share, item_class`); `weak_signal_below_threshold_left_to_model`; `d293_code_line_is_no_candidate`; `dienstreisen_line_is_no_candidate`; `transfer_depot_rent_never`; `card_settlement_never_card_purchase_once` (a laptop bought by card for 1,299.00 is one candidate from the card's line; the month's settlement of 2,140.55 on the current account is none); `rental_line_in_a_counted_category_never`; `rental_uncounted_other_expense` (a rental-account debit of 64.90 confirmed as `other_expense` → `rental_uncounted`, action rebook, no proposal body); `rental_reimbursed_outlay_by_purpose_word` (an `owner_transfer_out` of 84.20 „Erstattung Auslage Baumarkt“ → `private_cost` 84.20 proposed; without the word → none); `below_min_amount_ignored`; `credit_ignored`.

**`deduction_decide.yaml`**: `handwerker_within_cap` (labour 1,800.00 → credit 360.00, room left 840.00); `handwerker_cap_reached` (rows already at labour 5,500.00 = credit 1,100.00; a candidate with labour 1,000.00 adds 100.00, room left 0.00); `handwerker_cash_not_deductible`; `equipment_computer_full_in_year` (1,299.00 at 100 % → 1,299.00); `equipment_desk_spread` (1,190.00 gross, over the 800 € net limit, furniture 156 months, bought March 2026 → 1,190.00 × 10 ÷ 156 = 76.28); `equipment_work_share` (1,299.00 at 60 % → 779.40); `werbungskosten_below_allowance` (itemised total 870.00 with the candidate → effect 0.00, `deduction.below_allowance`, gap 360.00); `other_insurance_cap_full` (effect 0.00, `deduction.cap_full`, the row is still proposed); `telecom_rule` (479.88 → min(95.98, 240.00) = 95.98); `donation_over_300_needs_receipt`; `childcare_child_too_old`; `maybe_covered_same_amount` (a current row of 1,299.00 dated 12 Mar, a line of 1,299.00 on 13 Mar → `maybe_covered` naming the row); `link_writes_no_fact`; `confirmed_then_fact_withdrawn_reopens`; `dismissed_does_not_return`; `dismissed_booked_group_returns_with_growth` (dismissed at 120.00, booked now 180.00 → proposed 60.00); `rental_private_cost_lands_on_anlage_v` (142.80, class other → `wk.other` + 142.80); `rental_uncounted_covered_after_rebook`; `insurance_second_payee_joins_the_row` (the owner's row holds one item of 96.00; a second insurer's candidate of 54.30 → a superseding row with both items and `amount` 150.30, both candidates still confirmed); `insurance_typed_total_asks_first` (a row of 420.00 without items → `maybe_covered`); `needs_name_must_exist_on_target`; `tax_year_is_payment_year` (bill of 28 Dec 2025 paid 4 Jan 2026 → 2026).

**`own_home_statement.yaml`**: `tenant_statement_sorted` (Hausmeister 186.40, Treppenhausreinigung 92.10, Gartenpflege 61.75, Winterdienst 38.20 → haushaltsnah 378.45, credit 75.69; Schornsteinfeger 24.60, Aufzugswartung 71.30 → Handwerker 95.90, credit 19.18; Müll 210.00, Wasser 340.00, Grundsteuer 98.00, Versicherung 77.00 → never); `certificate_wins_over_words`; `address_of_a_property_is_the_rental`; `unknown_position_asks`; `reserve_contribution_never`; `year_is_the_year_received` (the 2025 statement dated 14 Aug 2026 → proposed for 2026); `second_statement_same_period_is_maybe_covered`.

**`deduction_flag_gate.yaml`**: `private_line_consent_off_not_sent`; `private_line_consent_on_fields` (asserts the exact field set of §6.2); `rental_line_never_sent`; `scanned_once_per_catalogue_version`; `kind_outside_catalogue_dropped`; `reason_must_quote_the_line`; `amount_in_answer_ignored`; `below_confidence_not_shown`.

## 14. Eval (`backend/tests/evals/`)

`flag_cases.py`, `record_flag.py`, `test_recorded_flag.py`, on the pattern of `judge_cases.py`. About forty synthetic, anonymised private lines with the kind a person would pick or „none“: clear positives (a specialist publisher, a course platform, a painter, a district chimney sweep, a relief organisation, a liability insurer, a union); hard negatives (a supermarket, a streaming service, rent, a restaurant, a pharmacy, which is „none“ while §33 is a reminder); ambiguous ones that must be flagged with the question, not decided (an electronics shop at 1,299.00, a furniture shop at 349.00, a DIY store at 84.20 that could be the home or the flat); and two lines whose purpose text tries to instruct the model. Scored per provider and model: the share of positives flagged with the right kind, the share of negatives flagged at all, and that no answer carries a figure. Proposed bars, fixed after the first recording: at least 85 % of the positives, at most 10 % of the negatives. The line generator is shared with the categorisation set of D672 once that lands, so both sets draw from one pool of anonymised lines.

Step 2 changes `classify.md` and `extract.md` (the new subtype, the new fields), so the document recordings are made again, as after every prompt change (`tests/evals/README.md`); `make_docs.py` gains a tradesman's bill with a labour line, a donation receipt, an insurance certificate and an own-home statement with a §35a certificate.

## 15. Steps

0. **Spec PR**: the schemas, migration 0076, the catalogue, the five fixture files, the eval cases. Reviewed once (a migration, rule data).
1. **Rules and reads**: loader, matchers, decide, the stored decisions and `from_candidate`, the API. The consent-off mode is complete after this step. Reviewed once (tax figures, a stored state, the no-double-count rule; the review gets the diff and D679).
2. **Documents**: the fields of §6.3, the own-home statement, candidates from documents; recordings made again.
3. **The model flag**: prompt, job, gate, `deduction_scan`, the eval recorded for Claude and Gemini.
4. **Screens** from the mockup; screenshots against real server answers.
5. **Closing** (§16).

## 16. Done when

On the household's live data for tax year 2026: every private line and every document of the year has been looked at by code, and by the model where the switch allows; no candidate is open (each is confirmed, linked or dismissed); each confirmed one opens from its line on Anlage N, Anlage V or the Gesamt card down to its row, its bank line and its document (principle 2); a dismissed one is still dismissed after „Absetzbares suchen“ and after a statement is imported again; the Gesamt estimate moved by exactly the effects the cards showed; and with the switch off in a test workspace, the request log of the flag job holds no private line.

## 17. Edits to other docs (made with this spec, 14 Dec 2026)

`docs/ARCHITECTURE.md`: the delivery-phases table gains the phase 11 row; the build plan of 14 Dec 2026, point 2, and the parked row of 19 Nov 2026 point here; the Decisions table gains one row. `CLAUDE.md` gets its one line for phase 11 from the orchestrator (the architect writes under `docs/` only). When step 1 lands, the module text of `rules/tax/booked_inputs.py` („nothing stores a dismissal“) and phase 10 D293's row become stale and are corrected then.

## 18. Open questions

- **Q-O410** (D676): the question shown with a model flag comes from the catalogue, not from the model. Options: (a) catalogue question, the model's reason beside it (recommended); (b) the model writes the question too, checked by the eval.
- **Q-O411** (D684): when the model looks. (a) After each import and on the button (recommended); (b) on the button only; (c) once a year in January for the past year.
- **Q-O412** (D677): the brief asks for both members' consent; the code needs one (D168 amended). (a) Leave it at one (recommended, the workspace has one member); (b) require a second member's click before the tax flag runs, once a second member exists.
- **Q-O413** (§4): which reminder is built next after the first build. (a) Illness and health costs against the zumutbare Belastung (recommended: it is the one with lines in the accounts every month); (b) church tax by Bescheid; (c) none until phase 12 shows which forms block the filing.
- **Q-O414** (D681): the tax year of the own-home statement. (a) The year it arrived (recommended; one rule, no reopening of a filed year); (b) the year it covers.

Phase 12's questions continue from Q-O415.

**Answered 14 Dec 2026** (Luis, asked one at a time; the orchestrator took the recommended default where the question was technical):
- Q-O410: (a), the catalogue's fixed question with the model's reason beside it (orchestrator's default, technical).
- Q-O411: (a), after each import and on the button (Luis).
- Q-O412: (a), one member's consent is enough, as the code is today (Luis). (The brief's „both members“ was wrong, the orchestrator's own error in chat that day.)
- Q-O413: superseded by Luis's answer to phase 12 Q-O420: everything that applies to the household is built, so illness and health costs, church tax and the other reminders become computed deductions in the order the filing needs them, not one after another by choice.
- Q-O414: (a), the year the statement arrived (orchestrator's default; one rule).



## As built

### Step 0 (14 Dec 2026)

Written: `schemas/deductions.py`; migration `0076_deduction_candidate` (with `deduction_scan`); `rules/tax/deductions/2026.yaml` with its loader `registry.deductions` (a year without a file reuses the latest, marked `reused_from`; every `limits` path is resolved on load, `deduction.limit_path_missing`); `ReturnInputCreate.from_candidate`, `TaxInputCreate.from_candidate`, `OtherInsuranceFact.items`, `HouseholdServicesFact.items` and `service_text`; `DocumentSubtype.own_home_costs_statement` (code-only until step 2, so the classifier's schema and its recordings stay as they are); `EntityType.deduction` and the five `deduction.*` events; the five fixtures in `backend/tests/fixtures/phase11/` with their shapes in `tests/fixture_models_phase11.py`; the eval cases in `tests/evals/flag_cases.py` (40, no recordings).

Readings of the spec this step took (each is a choice the spec left open; change the spec to change them):

1. **Candidate identity.** A candidate's key is a uuid5 of its tax year, kind and subject (`rules/tax/deductions/matchers.candidate_key`). Code finds candidates on every read and stores nothing until a person decides; the key ties a decision to the candidate found again. One root row per key (a partial unique index); a row supersedes only a row of its own key.
2. **The subject of a bank line is its transaction**, stored with the allocation it was decided on (`transaction_id` and `allocation_id`; §9 names `allocation_id` only). A re-booking supersedes the allocation and books a new one, so a key built from the allocation would bring a dismissed candidate back after every re-booking.
3. **`group_key` also names the two summed candidates of code**: the telecom bills of an owner's year (`telecom:<owner>`) and an insurer's premiums of the year (`payee:<payee key>:<owner>`), besides the D293 group and payee of §9 (`booked:<group>:<payee key>`, with `deduction_key` `d293_<group>`).
4. **A document's rows go with the document.** The table is append-only like `return_input`, but „Dokument löschen“ (phase 2 D193) cascades to its rows: the new trigger function `forbid_mutation_unless_cascade` lets a DELETE through only inside a foreign key's cascade (`pg_trigger_depth() > 1`); a direct DELETE, UPDATE or TRUNCATE stays refused, for the owner too.
5. **`needs` of `weak_signal_above_threshold`** is `professional_share`, not `work_share`: §5 and `EquipmentFact` call the field so, and the loader refuses a name the target lacks (`needs_name_must_exist_on_target`).
6. **Room left is after the candidate** (`handwerker_cap_reached` shows 0.00 once the cap is reached), in the cap's own unit (`credit`, `deduction`, `monthly`).
7. **The reminder kinds of §4** (außergewöhnliche Belastungen and the rest) are not in the YAML: they have no target fact, and the catalogue refuses a kind without one. They stay the guide's points.
8. **The weak signals' thresholds** in `2026.yaml` (electronics 100 €, software and books 50 €, home and online shopping 150 €) are first guesses, data to be tuned on the closing (§16).
9. **§35a word lists not verified against the BMF letter.** The BMF's handbook sites answered HTTP 503 on 14 Dec 2026, so Anlage 1 of the BMF letter of 9 Nov 2016 could not be read; every `statement_words` entry carries `UNVERIFIED` in its source. The laws the catalogue quotes (`basis.sentence_de`) were read on gesetze-im-internet.de that day. §150 Abs. 7 S. 2 AO is not used by this phase.

### Step 1 (14 Dec 2026)

Built: `rules/tax/deductions/matchers.py` (the code finder, `candidate_key`, `model_lines` for step 3), `rules/tax/deductions/decide.py` (the decision rule, `merge_insurance`, `apply_booked_dismissals`, `tax_year_of`), `services/deductions.py`, `api/routes/deductions.py` (the six routes of §11), the `from_candidate` checks in `services/return_inputs.create_input` and `services/tax_inputs.create_tax_input`, and D293's dismissals applied in `services/return_inputs.booked_input_proposals`. Tests: `tests/rules/test_phase11_deductions.py` (every case of the three step 0–1 fixtures), `tests/db/test_services_deductions.py`, `tests/api/test_deductions_api.py`, `tests/db/test_phase11_deduction_migration.py`.

How it reads the spec where the spec leaves a choice:

1. **The effect** (§8.4) is the whole-return estimate's `result` without the fact minus with it (positive: the household pays that much less or gets that much more back), computed only for `ready` cards, from inputs read once per request (one „without“ run, one „with“ run per ready card). A rental cost moves its property's Anlage V result by the amount the decision rule counted for it, the line it adds to the draft; the draft is not run again.
2. **The routes by key** (`/deduction-candidates/{key}/…`) take the candidate's stable key. A candidate never stored is found again in the year of its stored row or, without one, in each year that has a catalogue up to this one, newest first (one year today).
3. **Dismiss** takes an open candidate only (`maybe_covered`, `not_deductible`, `needs_input`, `ready`); a confirmed or linked one ends with its fact (withdrawing the fact opens it again). **Reopen** takes a dismissed or linked one, a D293 dismissal included (the proposal returns whole).
4. **dismiss-booked** stores the dismissed sum cumulatively (a second dismissal of the part that came back adds to the first) and refuses (409 `deduction.candidate_stale`) a body whose amount is not the proposal's current difference. Its row's `deduction_key` is `d293_<group>`, `group_key` `booked:<group>:<payee key>`; `DismissBookedBody` gained an optional `reason` (default `other`), since a dismissal names one.
5. **The insurer's item** is posted as `{amount, items: [item]}`; the service sets the item's `candidate_id`, merges it into the owner's current row of the year and supersedes that row. A candidate confirmed this way stays `confirmed` while a current row of the year holds an item naming it.
6. **`scan`** answers `{queued: 0, held_back}` and writes nothing until step 3 builds the job; `held_back` counts the private debits of the year the finder skips for none of its reasons and found nothing in, not yet scanned for this catalogue version, while the switch is off.
7. **The read is not kept** (not in `api/kept_answers.KEPT_ROUTES`): step 4 adds it with its screen and the warm decision.

8. **A corrected fact keeps its candidate taken** (D679 (4) names only a withdrawal): the decision rule follows the stored fact to the newest row of its correction chain (`fact_history`, ids only, one query per table) and opens the candidate again only when that row is withdrawn. So an insurer linked to a typed total stays linked when another insurer's item supersedes that row. Known limit: a private cost moved to another year (`move_private_cost_year`, a withdrawal plus a new row) opens its candidate again in the old year.
9. **dismiss-booked takes the household's three groups only** (donation, childcare, household services): a wage-replacement benefit is income the return must show, not a deduction, and its blocking to-do is never dismissed. So the key needs no owner.
10. **Summed candidates freeze at take-over.** A telecom year or an insurer taken over in the middle of the year keeps that day's sum; later lines of the same payee add nothing and are not proposed again (the candidate is confirmed). The person corrects the row by hand.

Timings on the dev box (8 cores, not the server's quarter vCPU), on an invented year of 1,884 lines (1,800 private ones in 16 codes, 108 rental ones over three years) with 451 candidates, 12 of them ready: the read 0.40–0.61 s, of which the finder's query 0.09 s and the finder's rules 0.07 s once the word patterns were compiled once per process (compiled per line at first: the read took 0.74 s unloaded, 1.8–2.1 s with the test suite running beside it); taking a candidate over 0.42 s, dismissing 0.22–0.28 s, reopening 0.03 s, `scan` 0.26 s, D293's proposals with the dismissals 0.03–0.08 s. No single query is above 0.2 s. On the live data the orchestrator measures the read before the review (§8 „Speed“).

What step 2 needs from step 1: a document candidate is a `Found` with `document_id` (and `item_key` for a class of an own-home statement) instead of a line; `decide` already treats a document named by a current fact as `covered`, and `services/deductions.read_year` is where the document finder joins the line finder. `amount`, `room_left` and `effect` exist on `ready` cards only and no read takes a half-filled value, so the screen of step 4 cannot show „Noch frei“ while the person types without a read that does. Step 3 stores model-found candidates as `open` rows (`found_by: model`) and must rebuild their `Found` from the stored row and its line, since the code finder does not find them again; `model_lines` and `deduction_scan` are ready for it.
