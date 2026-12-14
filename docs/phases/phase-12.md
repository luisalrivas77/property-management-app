# Phase 12 spec: ELSTER-Abgabe — filing the income tax return through ERiC, and fetching what ELSTER already holds

Dec 14, 2026 · **Status: spec drafted 14 Dec 2026 by the architect on Luis's go of that day (build plan from 14 Dec 2026, point 4). Step 0 built 14 Dec 2026 (schemas, migration 0077, the 2026 mapping, the fixtures; no runner, no ERiC call, no screen). This spec reverses a non-goal (D686). Its facts about ERiC were first read from the 45.1.5.0 package of 10 Nov 2026 and checked in step 0 against **ERiC 45.2.6.0**, the productive November release (its release notes call 45.1 a beta and 45.2 „Neues Haupt-Release ohne Testmerkerzwang“), and the preview of the February 2027 release (45.3); what the release confirmed, corrected or contradicted is §3a.**

| Step | What | State |
| --- | --- | --- |
| 0 | Spec PR: `schemas/elster.py`, the migration (0077), the field mapping for form year 2026 read from 45.2.6.0's Jahresdokumentation, the five fixture files of §14 with their golden XML | built 14 Dec 2026 (§3a, §7 as built); two contradictions with the release written into §20 (Q-O422, Q-O423) |
| 1 | Spike, validation only: ERiC as a private image, the runner, one synthetic joint return validated on the VM and in CI, a test send with the test mark; memory and time measured. *Release fact (§3a):* ERiC refuses an ESt 2026 return before 1 Jan 2027, so 2026 is validated without the date check and its first test send waits for January (Q-O423) | not started |
| 2 | The whole return from stored figures: the builder for every form of §6, the identity data, the gaps as to-dos | not started |
| 2b | The forms Q-O420 adds (D703): Anlage Außergewöhnliche Belastungen, Anlage AV, Anlage Unterhalt and the removal costs on Anlage N, their facts, questions and mapping | not started |
| 3 | Blockers, preview, confirmation, the transmission log; test sends from the app | not started |
| 4 | Belegabruf: permission, fetch, proposals, conflicts | not started |
| 5 | Screens (from the mockup of §13) | not started |
| 6 | Closing: the real return for 2026, sent by Luis (§16) | not started, earliest spring 2027 |

**Read first:** `docs/ARCHITECTURE.md` (principles 1, 2, 3, 6, 7; the Security bullet on the bank PIN; the paragraph „Input for a later phase: filing through ERiC“). `docs/phases/phase-3.md` §4 (the Anlage V form mapping, D53). `docs/phases/phase-4b.md` D95–D97, D101, D103, D110. `docs/phases/phase-6.md` D196 (bank PIN), D260 (typed secrets). `docs/phases/phase-11.md` (the facts the forms need). `deploy/gcp-vm.md`. The ERiC package is in `~/hausbuch-samples/eric/` on the dev box, private, and nothing of it is ever committed: this spec cites handbook chapters, it does not copy their tables or test accounts.

## 1. Scope

**In**

- The joint income tax return (Zusammenveranlagung) of the two owners for one tax year, built by code from the figures the app already computes, validated by ERiC, shown field by field, confirmed by a person, sent once.
- Test first: validation without sending, and sends that carry ELSTER's test mark (Testmerker), which ELSTER deletes on arrival.
- The certificate file of one owner, stored encrypted; its PIN typed at every use and never stored.
- The identity data a return needs (identification numbers, birth dates, tax number, address, refund account), stored encrypted.
- Belegabruf: fetching the data ELSTER holds (wage certificates, insurance and pension certificates, benefits) and showing every difference to what the app read from documents.
- A check before sending that nothing in the stored data needs a form the app does not fill (Anlage KAP, Anlage SO and others), refusing with a to-do.
- The evidence of a filing, kept as immutable originals.

**Out**

- Anlage KAP, KAP-BET, KAP-INV, SO (phase 8, deferred); Anlage G, S, L, R, AUS, N-AUS, N-DHH, FW, AV, Unterhalt, Mobilitätsprämie, Energetische Maßnahmen. A year that needs one of them is refused (§9).
- A corrected return after a sent one, an objection (Einspruch), sending documents later (Belegnachreichung), fetching the Bescheid as data. Each is a later step; the first is the likeliest to be wanted.
- Authenticating with the ID card or the ElsterSecure app (§4: not possible from a server).
- Any model. Nothing in this phase is read, sorted or worded by an LLM: the return is built from stored facts by code, and the fetched certificates are structured data parsed by code. There is no eval.

## 2. Decisions taken in this spec

| # | Decision | Why |
| --- | --- | --- |
| D686 | **Filing through ERiC is in scope.** Reverses the v1 non-goal „Filing directly to ELSTER“ (ARCHITECTURE, Purpose and scope) and phase 3's „Filing to ELSTER (ERiC) stays a non-goal; the field sheet is typed over“ (§1 Out). The field sheet stays, as the way to file by hand whenever the app refuses. A phase of its own, `phase-12.md`, fixtures in `tests/fixtures/phase12/`. | Luis, 14 Dec 2026: „add the Elster filing to the build“. The Hersteller-ID is there since 16 Nov 2026. |
| D687 | **The first filing is the joint return of tax year 2026** with ESt 1 A, Anlage N per owner with pay, Anlage V per property, Anlage Vorsorgeaufwand, Anlage Sonderausgaben, Anlage Haushaltsnahe Aufwendungen and Anlage Kind per child (§6). *Amended in step 0 (14 Dec 2026):* plus ELSTER's technical form `Vorsatz` (sender, tax office, tax number, whether the Bescheid is wanted as data), which the release makes mandatory; and, per Luis's answer to Q-O420, the forms D703 adds, built in step 2b before the first real send. Nothing else is sent. | The forms the app's stored data can fill. Phase 8 (Anlage KAP, SO) stays deferred, so the check of §9 decides for each year whether the app may file it. |
| D688 | **ERiC runs only on x86_64: on the VM and in CI, never on the dev box** (aarch64; ERiC ships no Linux ARM build). It runs in a short-lived child process of the API container (`python -m hausbuch.elster.runner`), one process per call, talking JSON over stdin and stdout. Its libraries come into the image from a private image in the project's Artifact Registry and are never in this public repository. On a machine without them every ELSTER route answers `elster.unavailable`, and tests use a fake runner (`elster/fake.py`, the pattern of `ai/fake.py`). | A crash or a leak of a C library must not take the API with it; a child process gives the memory back; the dev box cannot load the library at all. |
| D689 | **Test before real.** The first deliverable validates and test-sends only. A real send needs three things at once: the workspace switch `elster_live` on (off by default, switched in step 6), a library that is not a beta, and a person's confirmation of exactly the data being sent (D694). | The brief's order. A test send is harmless (ELSTER deletes it); a real send is a tax return. |
| D690 | **Authentication is a certificate file (.pfx) and its PIN.** ERiC accepts four tokens: the certificate file, the Sicherheitsstick, a signature card, and the ID card through the AusweisApp. The last three need hardware or a local program on the machine that runs ERiC; a server has neither. ElsterSecure (the phone app) is not an ERiC token at all. | Handbook chapter 5.2 (certificates) and 5.2.4 (ID card). Luis has a certificate already (14 Dec 2026); §4 says what must be true of it. |
| D691 | **The certificate is stored encrypted like the bank PIN; its PIN is never stored.** AES-256-GCM, a random nonce per write, the key derived by HKDF from `HAUSBUCH_SESSION_KEY` with its own label, the AAD binding workspace, owner and purpose (D196, D260). The PIN is typed for each send and each fetch, travels in that one request, is handed to the child process on stdin and is gone when the process ends. It is never in a job payload, an event, a log line or a response. So a send is a synchronous request, not a queued job. | Luis's preference. A queued job would have to carry or store the PIN, which the Security rule forbids. |
| D692 | **Identity data are stored, encrypted, and never reach a model.** Identification numbers, birth dates, the tax number, the address, the refund account, a child's name and identification number: typed by a person or taken from ELSTER's master-data certificate, stored in `filer_identity` under the same encryption as D691, shown masked, written only into the return's XML and its preview. *Amends phase 4b D96 and D103 in one point:* they say these values are never extracted and never stored. Never extracted by a model stays true; „never stored“ ends, because a return cannot be filed without them. | A return without identification numbers is not accepted. |
| D693 | **The return is built by code from a mapping that is rule data per form year** (`rules/tax/elster/<form_year>.yaml`, §7): each field of each form names its source in the drafts the app already computes, its field id in ELSTER's schema, its type and rounding. Fields that ELSTER marks as e-Daten (the wage certificate, the insurers' and authorities' transmissions) are left empty, so the Finanzamt uses what was transmitted (§150 Abs. 7 S. 2 AO, to be read at gesetze-im-internet.de in step 0; which fields are e-Daten is read per field from the Jahresdokumentation); the app sends such a field only when a person says the transmitted value is wrong. *Confirmed in step 0:* the Jahresdokumentation marks each such field („Markierung: eDaten“ in its Annotationen column: 25 fields of Anlage N, 23 of Vorsorgeaufwand, 4 of Sonderausgaben, the benefits' sum on ESt 1 A); the mapping copies the mark per field (`edaten`). The church tax line of Anlage Sonderausgaben (Z4) is *not* marked, so the app sends the church tax withheld on pay there itself, from the certificates. | Principle 5; the ARCHITECTURE finding of 10 Nov 2026 that ELSTER's field ids are not the Kennzahlen phase 3 stores. Leaving e-Daten empty removes the largest class of typing differences. |
| D694 | **A send is bound to a preview.** The app shows every field that will be sent, with its form, line, value and source, and ERiC's own preview PDF of the same data. The person's „Verbindlich senden“ names the SHA-256 of the XML; if any fact changed since, the hash differs and the send is refused (`elster.preview_stale`). For the joint return the other owner's review is recorded too (§10). | The brief: a final preview of every figure. §87d Abs. 3 AO: whoever transmits for someone else must give them the data to check; ERiC's own printout recommends documenting it. |
| D695 | **Every call to ELSTER is logged append-only, and a real send is never repeated by the app.** `elster_transmission` gets a row before the call and a row after it. If the outcome is unknown (the process died between sending and storing), the app does not retry; it asks the person to look in Mein ELSTER and to answer „angekommen“ or „nicht angekommen“. One accepted return per tax year; a second real send is refused. | Principle 4. Sending a return twice, or believing an unsent one was sent, are the two failures that cost real money or a deadline. |
| D696 | **What is kept as immutable originals** (principle 6, retention class `tax_records`): the XML exactly as sent, ELSTER's answer with the transfer ticket, and the PDF ERiC prints at sending. *Correction of the brief:* for an income tax return ERiC prints no „Übertragungsprotokoll“; that name is for data types that are not yearly returns (handbook 5.1.4.4). For an authenticated income tax return from tax year 2017 on it prints the **Freizeichnungsdokument** (handbook 5.1.4.3): the transmitted data, and a last page on which the taxpayers can sign that they checked them. That PDF is the stored evidence, as document subtype `tax_return_copy`, which exists. *Confirmed in 45.2.6.0* (handbook 5.1.4.3, unchanged; its note on §87d Abs. 3 AO for a joint return is on the last page); what the PDF of a test send looks like is step 1's. | The record of what the household declared, for ten years. |
| D697 | **Blockers are code over stored data** (`rules/tax/elster/blockers.py`, §9). The app refuses to send while anything stored needs a form it does not fill, while a figure is still a projection, while a question is open, or while the year's form mapping is provisional. A deduction the household may give up (it is a claim, not income) can be waived by an explicit, recorded choice; income never can. | Luis's fourth answer. Principle 7: each refusal is a to-do with its button. |
| D698 | **Belegabruf** (§11): fetched with the same certificate and PIN. The certificate holder's own data need no letter. The other owner's data need either her own certificate or a permission she unlocks with a code ELSTER posts to her. Fetched certificates are stored as originals, parsed by code, and become proposals; they never overwrite a confirmed row. A difference to a read document is a to-do showing both values. | Handbook 9.9. *Correction of the brief:* „it needs an activation code by post“ is true only for the other owner's data. *Confirmed and narrowed in 45.2.6.0 (step 0, handbook 9.9.1.4–9.9.2, tables 9-22 and 9-23):* the Abrufcode is gone since ERiC 40 (May 2024 release), so the certificate holder's own data need nothing beyond the enrolment call (`SpezRechtTeilnahme`). For the other owner the way follows from her account and is not a choice: no account, or one registered with a tax number → the letter with a Freischaltcode (14 characters, valid 90 days, one application per day, five wrong tries lock it), typed into the app (`SpezRechtFreischaltung`); an account registered with her identification number → she approves the app's application inside Mein ELSTER, and the letter is then *not* offered (ERiC cannot approve, only apply). Luis's answer to Q-O417 (b) is this second way. |
| D699 | **The licence's duties are built in.** Before first use each member sees, and confirms having seen, the tax administration's data-protection information and the notice that the software sends data about the operating system (licence §5); the app says that ERiC writes log files on the server and that they are sent to nobody (licence §15). ERiC's log directory is a volume of the API container, rotated, never shipped to the log service and never printed in CI. Every November the library is moved to the new release, before the minimum version rises in spring (handbook 5.4). | The licence allows distributing ERiC only together with the maker's own software and names a server installation as a normal case (§4, §15); read by the assistant, not legal advice. |
| D700 | **The „von Hand in ELSTER“ reminders end where the app files.** Phase 4b D95 and D110 print reminders for what the app does not compute (Riester, maintenance, extraordinary burdens, removal). With a filing through the app nobody types into ELSTER any more, so each such „yes“ becomes a blocker with two buttons: waive it for this year, or file this year by hand with the field sheet. Prepayments are not part of a return and block nothing. *Amended in step 0 by Luis's answer to Q-O420 (14 Dec 2026: „The app should be able to do the tax return by itself“):* the forms behind these reminders are built (D703, step 2b) before the first real send, so for a case the household has, the „yes“ leads to the form's facts, not to a waiver. The blocker and its two buttons stay only as the safety net for a case no step has built yet (a form or line the mapping lists as `planned`, §7). | Otherwise the app would file a return it knows to be incomplete. |
| D701 | **Secrets and the public repository.** The Hersteller-ID stays where it is (Einstellungen › Zugangsschlüssel, D260); CI gets it as a repository secret for the validation job only, on `main` and on manual runs, never on pull requests from forks. Golden XML fixtures carry a placeholder for it and invented identities. The mapping file (our keys beside ELSTER's field ids) is in the repository; ELSTER's own files (libraries, schemas, the yearly documentation, forms) are not. | The repository is public; the Hersteller-ID is secret (memory of 16 Nov 2026). *Open:* whether the mapping may be public (Q-O419). |
| D702 | **A mapping field names its place in the XML, and a form's blocks are rows plus a sum** (step 0, from the release; amends §7). The 2026 Jahresdokumentation nests every field in a context path (`Wk/Schuldzins/Direkt`), and most amount blocks are up to 99 rows of „Einzelangaben“ text and amount under one sum, which ERiC requires together (Anlage V rules 100750060–100750065: a sum without rows, rows without a sum, or a sum that differs from the rows by more than 5 € is an error). So one Hausbuch line key maps to several fields: an `ElsterField` carries `context`, `part` (`value`, `row` or `sum`) and, for a row, `row_field` (`label`, `amount`, `issuer`, `date`, `total`, `share`); uniqueness is on the field id within its form, and on (key, part, row_field), not on the key alone. The builder makes the rows from the line's own sources (one row per allocation category, contract or item, never more than the form allows) and writes the sum the draft already holds. | The release's structure; the spec's one-key-one-field shape could not express a single Anlage V block (Q-O422). |
| D703 | **Every form and line that applies to the household is built before the first real send** (Luis, Q-O420, 14 Dec 2026). Step 2b adds, each with its facts, questions and mapping rows: Anlage Außergewöhnliche Belastungen (`AgB`: illness, care, disability costs with the reimbursements, the disability allowance), Anlage AV (the Riester contracts: since 2024 the contributions are the provider's e-Daten, the form asks the eligibility and the contract numbers), Anlage Unterhalt (`ESt1A_U`) and the job-related removal on Anlage N (a row of „Weitere Werbungskosten“). Until a form is built the mapping lists it as `planned` with its reason, and a year whose answers need it is refused by the safety net of D700. | Luis: „Then we need to build anything that's missing. The app should be able to do the tax return by itself.“ |
| D704 | **Every call to ELSTER is one of eight purposes** (amends §8): `validate`, `test_send`, `send`, the Belegabruf's `permission` (`SpezRechtTeilnahme` or `SpezRechtAntrag`), `unlock` (`SpezRechtFreischaltung` with the letter's code), `permission_list` (`SpezRechtListe`, the state of an application), `revoke` (`SpezRechtStorno`) and `fetch` (`ElsterVaStDaten`). A certificate check is local to ERiC and no transmission. | D695 logs every call; the Belegabruf has four distinct calls (handbook 9.9.4, 9.9.7), and the CHECK constraint is frozen once merged. |

## 3. What the ERiC documentation says

Read from the 45.1.5.0 package. „Check against the release“ marks what step 0 reads again in the release Luis downloads, with the place to look.

- **What ERiC is.** C libraries with a small API; a Python sample using ctypes ships with it. One call (`EricBearbeiteVorgang`) validates, prints and sends, chosen by flags: validate only, validate and print a preview, validate and send with authentication (handbook 6.2.1). Validation checks the XML against the schema and against the year's plausibility rules and returns each error with its field.
- **Format.** An XML document: a transfer header (procedure `ElsterErklaerung`, data type `ESt`, the test mark, the Hersteller-ID) around the return itself in the data-type version of the year (`ESt_2026`). Since tax year 2020 the fields are named by Feldkennungen, documented per year in the Jahresdokumentation and the annotated form graphics (handbook 7.6). The Anlage V is technically split into a part per property and one summary part.
- **Tax years.** ERiC supports the income tax return for a window of about ten years up to the current one; 45.1.5.0 lists 2016 to 2026. *Check against the release:* that `ESt_2026` is there, and whether it still requires the test mark (`Datenartversionmatrix.ods`; the release notes' section for the release). Expected, not yet confirmed: real 2026 returns are accepted from the turn of the year, and the Finanzamt starts assessing in March.
- **Beta.** A release marked BETA sends only with the test mark (handbook 5.4.3). The 45.1 release notes carry BETA in their heading. *Check against the release:* whether Luis's download is the productive November release.
- **Test mode.** A test mark in the header makes ELSTER delete the data on arrival; a real case must not carry one (handbook 6.5.5). There are test tax numbers (handbook 6.5.1; they exist for one federal state only), test identification numbers (6.5.2), test tax offices (6.5.4) and a test certificate file inside the package's sample folders. A test certificate for a real person can be made in Mein ELSTER's test mode (handbook 15.5).
- **Authentication.** See D690. An unauthenticated income tax return has not been accepted since 2021 (handbook, table of the data type ESt).
- **Belegabruf.** See §11 (handbook 9.9 and 9.2.3). The older „Abrufcode“ is abolished since 2024.
- **Platforms.** Linux on x86_64 with glibc 2.28 or newer; Debian 12 and 13 are supported (handbook 2.4.4.5). No Linux ARM.
- **Size and memory.** On disk about 35 MB of base libraries plus about 12 MB for one year's income tax plugin and under 10 MB each for the shared data, Belegabruf and data-fetch plugins; the whole package is 1.4 GB because it holds every tax type and year, so the image takes only the plugins it uses. The documentation states no memory figure. Step 1 measures the peak memory of a validation and of a send on the VM (about 1 GB free). The bar: under 300 MB at peak in the child process; above that the plan changes before anything else is built (§18).
- **Licence.** Free of charge; use and distribution only inside the maker's own software as one product, no sublicensing; the notices of D699; the duty to stay at or above the minimum version; a server installation is foreseen. So: a private container image is fine, a public repository is not.

## 3a. What release 45.2.6.0 says (read in step 0, 14 Dec 2026)

Read from Luis's download in `~/hausbuch-samples/eric/` (handbook, release notes, `Datenartversionmatrix.ods`, the ESt Jahresdokumentation `Jahresdokumentation_E10_2026.ods`, the ElsterBRM documentation, the package's file list) and the preview of the February 2027 release (`Vorabdokumentation_Februar-2027.zip`). Nothing of it is committed; the mapping carries only ELSTER's field ids and names (Q-O419).

**Confirmed**
- **Version and beta.** 45.2.6.0 is the productive November release: the release notes head 45.1 „(BETA)“ and list 45.2's libraries as „Neues Haupt-Release ohne Testmerkerzwang“. `ESt_2026` came with 45.1 („ESt_2026 (ohne N-GRE)“) and carries no test-mark duty of its own in 45.2. So D689's „a library that is not a beta“ is met by this release; the minimum version will rise with the February release (handbook 5.4.2), which the real send in spring 2027 therefore needs.
- **Format.** The return's payload is `E10` in namespace `http://finkonsens.de/elster/elstererklaerung/est/e10/v2026`, attribute `version="2026"`, inside the transfer header of §3; amounts in German notation (`1234,56`, whole euros without a comma where the field is whole), dates `TT.MM.JJJJ`, check boxes `X` or `1`, yes/no fields `1`/`2`. The field ids are `E` + 7 digits; the form `ESt1A` is the main form, `Vorsatz` the mandatory technical form (sender name max. 45, street max. 30, town max. 29 characters, `Copyright` max. 50, `OrdNrArt` „S“ with the 13-digit ELSTER tax number or „O“ for a first filing without one, the four-digit Bundesfinanzamtsnummer, `Bescheid` 1/2 for the assessment as data). The form counts: N up to 2 (one per person, `Person` = `PersonA`/`PersonB`), V up to 999 (the handbook's 99,999 is the old figure), Kind up to 14.
- **No summary part of the Anlage V.** The 2026 Jahresdokumentation has no `V_Z` sheet; handbook 7.6.1's sentence on it is older than the form.
- **e-Daten** are marked per field (D693, confirmed).
- **Platforms.** Linux x86_64 with glibc 2.28 or newer and libgcc_s; Debian 12 (until 30 Jun 2028) and 13 (until 30 Jun 2030) supported (handbook 2.4.4.5). No Linux ARM build. A Python sample (`Beispiel/ericdemo-python`) ships in the Linux package, and the test certificate file `test-softidnr-pse.pfx` lies in the sample folders.
- **Size.** Base libraries 34.4 MB (`libericapi.so` 13.7 MB, `libotto.so` 8.5 MB, `libericxerces.so` 4.1 MB …); plugins: `libcheckESt_2026.so` 12.4 MB, `libcommonData.so` 6.4 MB, `libcheckVaSt.so` 3.4 MB, `libcheckElsterDatenabholung.so` 2.6 MB. The whole package unpacks to 2.9 GB. Still no memory figure in the documentation: step 1 measures it.
- **Freizeichnungsdokument** (D696) and the **Belegabruf** (D698): confirmed, D698 narrowed (the other owner's way follows from her account).
- **Hints.** Besides errors, ERiC checks „Hinweise“ (`ERIC_PRUEFE_HINWEISE`): notes that do not stop a send. The runner returns them apart from errors and the preview shows them as warnings.

**New**
- **No ESt 2026 before 1 Jan 2027.** The rule `Vorsatzdaten_Datum_vor_Veranlagungsjahr` (error 109000009, under ERiC's application condition `ERIC_DV_Freigabedatum_pruefen`) refuses an ESt return of a year before that year has ended: „eine Übermittlung vor Ablauf des Veranlagungszeitraums ist nicht zulässig“. Validation has a variant without this check (`ERIC_VALIDIERE_OHNE_FREIGABEDATUM`, with or without the preview PDF; handbook 6.2.1, EBV-1, EBV-2, EBV-8, EBV-9); the send combinations (EBV-3 to EBV-6) have none. So step 1 validates 2026 that way, and a test send of 2026 data is possible from 1 Jan 2027 only (Q-O423).
- **2026 form changes that touch the drafts.** The benefits subject to the progression reservation moved from Anlage N (2025 Z20) to ESt 1 A Z35 (`Eink_Ers`, its sum e-Daten). The Anlage N is renumbered (the commute from Z31, union dues on their own line Z58, the work equipment Z59–61, the work room Z62 with rows, the home-office days Z63–64, training Z65–67, further costs Z68–71, the business trips Z72–84) and has no telecom line of its own (a row of „Weitere Werbungskosten“). The Anlage V keeps its 2025 lines; a flat let to relatives (Z19) now has one row per flat. Phase 3's and 4b's 2026 form mappings are still copies of 2025 (`provisional`); the 2026 forms are now in the release, so both can be published by a data PR (a condition of §16), and phase 4b's Q-O242 (where the business trips go) is answered: Z72–84.
- **Mapping shape** (D702, Q-O422).

**The February 2027 release (45.3, preview)** changes, for ESt 2026: adds `N_GRE` (cross-border commuters, not ours); rewords 17 Anlage N rules on corrections of the gross pay (e-Daten fields, which the app leaves empty) and three rules of the Anlage Mobilitätsprämie; adds four data types. Compared sheet by sheet for every form of D687 and D703: no field id, name, format or length changes (the `Felder` sheets are identical). So the 2026 mapping holds for both releases; the February release is needed anyway for the minimum version.

## 4. The certificate, and what Luis has to check

Luis has a certificate already (14 Dec 2026). For this plan it must be:

1. **A file** (`.pfx`), not a Sicherheitsstick, a card, the ID card or ElsterSecure.
2. **A personal one registered with the identification number**, not an organisation's. The Belegabruf requires that (handbook 9.9.2).
3. **Valid** through the filing season. A certificate file has an expiry date (three years after it was issued, as far as known; Mein ELSTER shows the date) and is renewed there.
4. **Whose it is.** One owner's certificate is enough to send the joint return. It decides whose certificates the Belegabruf fetches without a letter (§11).

If one of these is not so: Mein ELSTER lets a person add a certificate file to an existing account as a further login option, from inside the account, free of charge („Mein Benutzerkonto“, the login options; ELSTER's page „Wechsel der Login-Option“). Whether that step needs an activation code by post was not confirmed from an official source; a new registration with a certificate file does send the second part of its activation data by post, which takes several days. Other login options of the same account keep working beside the file.

**Storing it** (D691): Einstellungen › „ELSTER“, a card „Zertifikat“ with „Zertifikatsdatei hochladen“. The file is checked once with the typed PIN (ERiC's own check), its holder type and expiry date are read and stored beside the ciphertext, the PIN is dropped. The card then shows the owner, „gültig bis …“, and „Entfernen“. A reminder (phase 5's kind) fires 60 days before expiry. After a rotation of the session key the certificate must be uploaded again, as the bank PINs must.

**Using it.** The child process writes the decrypted file into a private temporary directory in memory (`/dev/shm`, mode 0600), hands ERiC the path and the PIN, and deletes the file in a `finally` and again at the parent's cleanup.

## 5. Architecture

- **`hausbuch.elster.runner`** (the only code that loads ERiC): reads one JSON request from stdin (`validate | preview | send | cert_check | permission | fetch`), calls ERiC, writes one JSON answer (ERiC's code, the server's answer, the messages by field, paths of PDFs it wrote into a temporary directory). It imports nothing of the app. A timeout kills it. Step 1 decides between ERiC's single-thread API and its instance API; one call per process makes either work.
- **`hausbuch.elster.builder`** (pure): facts and drafts → the XML, through the mapping. No I/O.
- **`hausbuch.rules.tax.elster`** (pure): the mapping loader, `blockers.py`, `belege.py` (parsing fetched certificates and comparing them).
- **`hausbuch.services.elster`**: the state, the encryption, the transmission log, starting the runner.
- **The image.** A script `deploy/eric-image.sh` packs the chosen libraries and plugins of a downloaded release into a private image (`FROM scratch`, files only, so it can be built on the dev box although ERiC cannot run there) and pushes it to the project's registry. `deploy/api.Dockerfile` copies from it behind a build argument; the amd64 build of `publish-images-gcp.yml` sets the argument. The frontend image is untouched.
- **CI.** A job `elster` in `backend.yml`, x86_64, on `main` and on manual runs: pulls the private image, runs the golden cases through real validation with the Hersteller-ID from a repository secret, prints only pass or fail per case and ERiC's code, never ERiC's log. Pull requests run the pure tests and the fake runner only.
- **The VM.** One-off commands through `deploy/gcp-deploy.sh` (the pattern in `deploy/gcp-vm.md`) for the spike's validations and test sends.

## 6. The forms, and what the app holds for each

Short names are ELSTER's in the 2026 form set. „Holds“ is what today's drafts and facts deliver; „gap“ is a field the app does not hold and how it gets it. Every gap is a to-do in the step „Prüfen und abgeben“ with its button; none is left to the person to know.

| Form | Filled from | Gaps |
| --- | --- | --- |
| **Vorsatz** (technical, mandatory; added in step 0, §3a) | Constants (Unterfallart 10, Vorgang 01, Zeitraum, the software's copyright line, `Bescheid` 1); the sender's name, street and town from the identity data | The tax number in ELSTER's 13-digit form and the Bundesfinanzamtsnummer: the same to-do as the tax number of ESt 1 A |
| **ESt 1 A** (main form) | Joint assessment (the household's choice, phase 4b); the owners' names; the federal state and church membership (already used for the church tax) | Tax number and tax office; both identification numbers and birth dates; address; religion key as the form codes it; occupation; date of marriage; the refund account. To-do „Angaben zur Person ergänzen“ → Einstellungen › ELSTER › „Personen“. Most are pre-filled from ELSTER's master-data certificate once the Belegabruf ran (§11) |
| **Anlage N**, one per owner with pay | `AnlageNDraft` (phase 4b §5.6): every Werbungskosten block with its line key. The pay, the withheld taxes and the benefits on the certificate are e-Daten and stay empty (D693) | The form's describing texts beside the amounts: the place of the first workplace for the commute, a name per piece of work equipment, per training, per other cost. The facts hold labels for most; where one is missing the to-do opens that fact. An owner with a certificate the app never saw is a blocker (§9) |
| **Anlage V**, one per property | Phase 3's draft with its line keys: income, AfA with its basis and rate, interest, maintenance, running costs, privately paid costs (D111) | The property's file number at the tax office (Aktenzeichen of the Einheitswert or Grundsteuerwert), where the form asks it; the split of the result between the owners as the form wants it (the ownership shares exist). To-do on the property page |
| **Anlage Vorsorgeaufwand** | The pension, health, care and unemployment contributions are e-Daten and stay empty. Other insurance from `other_insurance` rows | The form asks other insurance by type (accident and liability, term life, supplementary health): phase 11's `insurance_type`. The yes/no boxes on sick-pay entitlement and tax-free subsidies come from the Jahresfragen answer `owner.insurance_status`; a privately insured owner (`vorsorge_override`) is a blocker in the first build |
| **Anlage Sonderausgaben** | Church tax withheld (the certificates' lines; whether the form takes it as e-Daten is read from the Jahresdokumentation) and donations (`special_expense`) | Church tax paid or refunded by Bescheid during the year: a yes/no question with two amounts (phase 11 lists it as a reminder; here it becomes a field). Donations as the form groups them |
| **Anlage Haushaltsnahe Aufwendungen** | `household_services` rows by class with their labour cost | The describing text per row („Art der Tätigkeit“): phase 11's `service_text` |
| **Anlage Kind**, one per child | `child` rows (birth date, Kindergeld months), `childcare_cost` rows | The child's name and identification number, the Familienkasse, the relationship to both parents, the provider and period of the childcare. To-do „Angaben zum Kind ergänzen“ |
| Elterngeld and other benefits | Transmitted by the authority (e-Daten); the app's `replacement_income` rows are compared with the fetched certificate (§11) | A benefit ELSTER does not hold (from abroad) is a blocker |

Not sent, and refused when the data need them: see §9.

## 7. The mapping (`rules/tax/elster/2026.yaml`, `ElsterMapping`)

`form_year`, `datenart_version`, `status` (`provisional | final`), `source_release` (the ERiC release whose Jahresdokumentation it was read from), `read_on`, and `fields`. One `ElsterField`: `key` (the Hausbuch line key; for Anlage N and V the `FormLine.key` that exists), `form`, `feldkennung`, `type` (`euro_whole | euro_cent | date | text | code | count | flag`), `rounding`, `repeat` (`per_owner | per_property | per_child | per_row | once`), `edaten: bool`, `source` (a path into `AnlageNDraft`, the Anlage V draft, `ReturnEstimate`'s inputs, a fact kind, or `identity`), `required_when`.

The loader refuses a file in which a `source` does not resolve, a key is mapped twice, or a form of D687 has no field. The Zeile and Kennzahl of phase 3 and 4b stay where they are (they serve the field sheet); this file adds the field id beside the same key, so the field sheet and the XML cannot name different lines for one figure. While the 2026 forms' mappings in phase 3 and 4b are still `provisional` (they are a copy of 2025), this file is too, and a real send is refused (§9).

Amounts go out as the form wants them (whole euros where it says so, rounded by the rule the draft already applies); the builder never recomputes a figure, it only places it.

## 8. Data model (migration, next free number)

All tables with forced row-level security by workspace.

- **`elster_certificate`**: `owner_id`, `ciphertext`, `nonce`, `key_version`, `valid_until`, `holder_kind`, `uploaded_at`, `uploaded_by`. One per owner; replaced by upload, removed by delete, like `bank_credential`.
- **`filer_identity`** (append-only, `supersedes_id`): `subject` (`owner | household | child`), `owner_id` or the child's `return_input` id, `ciphertext`, `nonce`, `key_version`, `source` (`typed | elster_stammdaten`), `document_id` (the fetched certificate, when it came from there), `recorded_at`, `recorded_by`.
- **`elster_transmission`** (append-only): `tax_year`, `purpose` (`validate | test_send | send | permission | fetch`), `phase` (`started | finished`), `follows_id` (the started row), `xml_sha256`, `outcome` (`ok | rejected | failed | unknown`), `eric_code`, `server_code`, `transfer_ticket`, `messages` jsonb (field id and ELSTER's text, never a value), `xml_document_id`, `receipt_document_id`, `answer_document_id`, `eric_version`, `test_mark`, `owner_id` (whose certificate), `recorded_at`, `recorded_by`.
- **`elster_confirmation`** (append-only): `tax_year`, `xml_sha256`, `role` (`sender | other_owner | waiver`), `waiver_key`, `recorded_at`, `recorded_by`, `note`.
- `workspace.elster_live boolean NOT NULL DEFAULT false` and `workspace.elster_notices_seen` as events per member (the settings-changed event that exists).
- `DocumentSubtype` gains `elster_beleg` (a fetched certificate, XML, `tax_records`); `tax_return_copy` exists.

Events: `elster.certificate_stored`, `elster.certificate_removed`, `elster.validated`, `elster.test_sent`, `elster.sent`, `elster.send_unknown`, `elster.belege_fetched`, `elster.waived`; ids, codes and hashes only.

## 9. The check before sending (`rules/tax/elster/blockers.py`, pure)

Input: the year's facts, drafts, questionnaire answers, the ledger of phases 6 and 7, the mapping, the transmission log. Output: blockers (the send button is off) and warnings (shown, not blocking), each with a to-do text and a button.

**Income the app cannot declare** (never waivable):

- `elster.crypto_disposal`: a sale, swap or spend of a coin in the year whose lot was bought less than a year before (`rules/lots.within_holding_period`). „Im Jahr 2026 wurde Krypto verkauft, das kürzer als ein Jahr gehalten war. Dafür braucht die Erklärung die Anlage SO, die die App noch nicht ausfüllt.“ Buttons „Verkäufe ansehen“, „Dieses Jahr von Hand abgeben“. Phase 8 is not built, so the app does not judge whether the gain stays under the exemption limit; any such disposal blocks.
- `elster.crypto_rewards`: staking, lending or airdrop income booked in the year.
- `elster.capital_untaxed`: a distribution, a sale or interest on a depot or an exchange in the year with no capital-income tax booked for that account in the year; and the answer „yes“ to a new yearly question „Gab es Kapitalerträge, von denen keine Steuer einbehalten wurde, etwa von einem ausländischen Konto?“ (`household.capital_untaxed`, added to `questionnaire/2026.yaml`). A German depot that withheld the tax blocks nothing.
- `elster.property_sold`: a sale of a property inside ten years (`rules/tax/spekulation.py`).
- `elster.other_income`: a „yes“ to self-employment, pensions or foreign income (asked by one new question; today no question covers them).

**Figures that are not final:** `elster.pay_projected` (an owner's pay is a payslip projection or an expected figure, no certificate); `elster.mapping_provisional`; `elster.rule_provisional` (a rule file of the year still marked provisional); `elster.questions_open` (unanswered Jahresfragen); `elster.gap` (one per missing field of §6); `elster.validation_failed` (ERiC's messages, each shown at its field in plain words where the app has them, else ELSTER's own text).

**Claims the household may give up** (D700; „Dieses Jahr ohne diese Kosten abgeben“ writes an `elster_confirmation` of role `waiver`): a „yes“ to extraordinary burdens, Riester, maintenance, a job-related removal.

**State:** `elster.already_sent`, `elster.outcome_unknown`, `elster.live_off`, `elster.library_beta`, `elster.certificate_missing_or_expired`, `elster.notices_unseen`, `elster.other_owner_unconfirmed`.

**Warnings only:** open proposals of phase 11 („7 Vorschläge sind noch offen“), a difference to a fetched certificate that the person kept (§11), an estimate whose refund differs from last year's by more than half (a hint to look again, no judgement).

## 10. Preview, confirmation, sending

1. **Prüfen.** `POST …/validate` builds the XML, runs ERiC's validation and preview, stores the preview PDF as an export, and returns the fields by form with their sources. No certificate is needed.
2. **Vorschau.** The screen lists every field that will be sent: form, line, label, value, and „Woher?“ opening the fact, bank line or document (principle 2). e-Daten fields are listed as „übernimmt das Finanzamt aus den gemeldeten Daten“ with the value the app knows beside it. ERiC's preview PDF opens beside it.
3. **Die andere Person.** The joint return is both owners' declaration. Before the send, the other owner's review is recorded (Q-O416): either she confirms in the app as a member, or the sender ticks „… hat die Erklärung geprüft und ist einverstanden“ and the app stores that with the time. After the send, the app offers ERiC's Freizeichnungsdokument, whose last page has the signature lines, for both to sign and keep; uploading the signed scan closes the to-do.
4. **Verbindlich senden.** Type the certificate's PIN, tick „Ich habe alle Angaben geprüft“, press. The request carries the hash, the PIN and `test: false`. The service checks the blockers again under the workspace lock, writes the `started` row, runs the child process (send with authentication and print), stores the XML, the answer and the PDF as originals, writes the `finished` row. The request waits for it (seconds; the screen says „wird gesendet“). If the browser goes away the child process still finishes and the row is written.
5. **Danach.** The year's Steuern page shows „Abgegeben am … · Transferticket …“ with the three originals, and the facts of that year get a note on any later change („nach der Abgabe geändert“); a changed year cannot be sent again in the first build.

A test send is the same path with `test: true`: the test mark is set, a test tax number and the test certificate or the real one are used, the result is stored with `test_mark` and never counts as filed. In the app it is offered only while `elster_live` is off or to a member in Einstellungen › ELSTER („Testübertragung“).

## 11. Belegabruf

**Who can fetch what.** The fetch runs under a certificate. Its holder's own certificates (data owner = fetcher) are released automatically by one enrolment call; no letter, no code. Another person's need a permission, and which way it is given is not a free choice: it follows from that person's own Mein ELSTER account (handbook 9.9.1.6, its decision tree). If she has no account, or one registered with a tax number, the app applies, ELSTER posts a code to her, and she types it into the app once (the route ERiC can complete). If she has an account registered with her identification number, the handbook describes the approval inside her Mein ELSTER; whether the letter route is still offered to her then is read in the release and tried in test mode. Or she has a certificate file of her own and the app fetches hers under it. So Q-O417 asks that fact first.

**What comes.** Per person and year: the wage certificates, the wage-replacement benefits, the health and care insurance certificate, pension and Riester or Rürup certificates, the capital-formation certificate, and the master data. Up to four years back. They can be fetched as often as wanted.

**What the app does** (`rules/tax/elster/belege.py`, pure; no model):

- Each fetched certificate is stored as an immutable original (`elster_beleg`), linked to its owner and year.
- A wage certificate becomes the same fields a read Lohnsteuerbescheinigung gives (phase 4b §5.1), by the mapping ELSTER documents. Then, per certificate (matched by employer and period):
  - the app has no row → a proposal „Aus ELSTER übernehmen“ (a `wage_certificate` row with the fetched certificate as its document), which the person confirms;
  - the app's row agrees to the cent → the row is marked „von ELSTER bestätigt“;
  - a value differs → to-do `elster.beleg_differs`: „Lohnsteuer: im Dokument 4.812,00 €, bei ELSTER 4.821,00 €“ with „ELSTER-Wert übernehmen“ (a superseding row; this is what the Finanzamt will use) and „Meinen Wert behalten“ (the return then sends the differing value in the field the form has for it, and the preview says the Finanzamt will ask);
  - the app has a row and ELSTER has none → a note („der Arbeitgeber hat noch nicht gemeldet; meist bis Ende Februar“).
- A benefit certificate is compared with the `replacement_income` rows and with what phase 10 D293 proposes from the bookings, the same four cases.
- The insurance certificate of a privately insured owner is shown beside the `vorsorge_override` row. A Riester or Rürup certificate turns the reminder into the blocker of §9.
- The master data pre-fill `filer_identity` (name, birth date, address, religion), as a proposal the person confirms.

**Test.** ELSTER offers test identification numbers with prepared certificates; under the test mark the permission code arrives by email instead of by post (handbook 9.9.8). Step 4 builds against them first.

## 12. API

- `GET /api/elster/status`: available on this machine, ERiC's version and whether it is a beta, the form years with a mapping and their status, the certificate (owner, valid until), notices seen, `elster_live`.
- `PUT /api/elster/certificate` (the file, the owner, the PIN for the one check), `DELETE /api/elster/certificate/{owner_id}`.
- `GET | PUT /api/elster/identity/{subject}`: values masked on read (the last three characters), written whole.
- `POST /api/elster/notices/seen`.
- `GET /api/tax/{tax_year}/elster/return`: the fields by form with sources, the blockers and warnings, the hash, the confirmations.
- `POST /api/tax/{tax_year}/elster/validate`; `POST …/confirm` `{xml_sha256, role}`; `POST …/waive` `{key}`; `POST …/send` `{xml_sha256, pin, test}`; `POST …/resolve-unknown` `{arrived: bool}`.
- `POST /api/tax/{tax_year}/elster/belege/permission` `{owner_id, pin}`, `…/unlock` `{owner_id, code, pin}`, `…/fetch` `{owner_id, pin}`; `GET …/belege` (the comparison).
- `GET /api/tax/{tax_year}/elster/transmissions`.

No route returns the certificate, the PIN, the Hersteller-ID or an unmasked identification number.

## 13. Screens and wording

**Steuern › Prüfen und abgeben** gains a card „Über ELSTER abgeben“ beside the field sheet: its state in one line („3 Punkte fehlen noch“, „bereit zum Prüfen“, „abgegeben am …“), „›“. Its panel walks four parts, each a card: „Was noch fehlt“ (the blockers as to-dos with their buttons), „Daten von ELSTER“ (the Belegabruf and its differences), „Vorschau“ (the field list by form and ERiC's PDF), „Senden“ (the other owner, the PIN, the tick, the button). Everything opens on top with a way back.

**Einstellungen › ELSTER**: cards „Zertifikat“, „Personen“ (identity), „Hinweise“ (the two notices), „Testübertragung“, and the switch „Echte Abgabe erlauben“ with its consequence in one sentence.

Wording: „Prüfen“ (validate), „Vorschau ansehen“, „Verbindlich senden“, „Testübertragung senden“, „Daten von ELSTER abrufen“, „Zertifikatsdatei hochladen“, „PIN des Zertifikats“ („wird nicht gespeichert“), „Dieses Jahr von Hand abgeben“ (opens the field sheet export), „Dieses Jahr ohne diese Kosten abgeben“. After a send: „Die Erklärung ist bei ELSTER angekommen.“ Unknown outcome: „Es ist unklar, ob die Erklärung angekommen ist. Bitte in Mein ELSTER unter „Mein Benutzerkonto › Übermittelte Formulare“ nachsehen.“ with „Ist angekommen“ and „Ist nicht angekommen“ (the exact menu name is checked in Mein ELSTER before the text ships).

**Mockup note** (into `docs/mockups/35e-redesign-steuern.html` and the Einstellungen mockup `35f`, before step 5): frames (1) the card in Prüfen und abgeben in its three states, (2) „Was noch fehlt“ with a gap, a crypto blocker and a waivable claim, (3) „Daten von ELSTER“ with one agreeing and one differing certificate, (4) the preview list with one „Woher?“ open and an e-Daten row, (5) „Senden“ with the PIN field and the other owner's line, (6) the sent state with the three originals, (7) the unknown-outcome card, (8) Einstellungen › ELSTER with the certificate card empty and filled. Sample identities are invented.

## 14. Fixtures (`backend/tests/fixtures/phase12/`)

All identities invented; the Hersteller-ID a placeholder the test replaces.

**`elster_mapping.yaml`**: `mapping_loads_2026`; `source_must_resolve`; `key_mapped_once`; `every_form_of_the_return_has_fields`; `field_sheet_and_xml_share_keys` (every Anlage N and V key with a Kennzahl has a field id or is listed as not sent, with the reason).

**`elster_xml.yaml`** with golden files in `golden/`: `joint_two_employees_one_flat` (the base case: both Anlage N with itemised costs above the allowance, one Anlage V with a negative result, §35a rows, one donation); `one_owner_no_pay` (D195: one Anlage N only); `child_born_in_year` (Anlage Kind, Kindergeld months); `two_certificates_one_owner`; `edaten_left_empty` (no pay field in the XML); `deviating_edata_sent` (the person kept a differing value); `whole_euro_fields_rounded_as_the_draft`; `test_mark_only_when_test`; `texts_escaped_and_cut_to_field_length`; `no_field_without_a_source` (every element of the XML traces to a fact id).

**`elster_blockers.yaml`**: `clean_year_no_blockers`; `crypto_sold_within_a_year_blocks`; `crypto_sold_after_a_year_ok` (bought 3 Mar 2025, sold 4 Mar 2026: free; sold 3 Mar 2026: blocks, the anniversary still counts per `within_holding_period`); `staking_reward_blocks`; `depot_sale_with_tax_withheld_ok`; `distribution_without_tax_blocks`; `capital_untaxed_answer_yes_blocks`; `property_sold_within_ten_years_blocks`; `pay_from_payslip_projection_blocks`; `open_question_blocks`; `mapping_provisional_blocks_real_not_test`; `riester_yes_blocks_until_waived`; `extraordinary_waived_ok_and_recorded`; `prepayments_never_block`; `open_deduction_proposals_warn_only`; `private_insurance_blocks`.

**`elster_belege.yaml`**: `wage_certificate_agrees_is_confirmed`; `wage_certificate_differs_shows_both` (4,812.00 against 4,821.00); `missing_in_app_is_proposed`; `missing_at_elster_is_a_note`; `two_employers_matched_by_period`; `benefit_against_typed_and_booked`; `master_data_proposes_identity`; `unknown_certificate_kept_unparsed`; `fetched_never_overwrites_a_confirmed_row`.

**`elster_send_state.yaml`**: `send_needs_the_previewed_hash`; `changed_fact_voids_the_confirmation`; `other_owner_must_be_recorded`; `live_switch_off_refuses_real`; `beta_library_refuses_real`; `started_without_finished_is_unknown`; `unknown_is_never_retried`; `second_real_send_refused`; `test_send_never_counts_as_filed`; `pin_absent_from_events_logs_and_rows`; `certificate_bound_to_workspace_and_owner` (a ciphertext moved to another owner does not open).

## 15. Steps

0. **Spec PR**, after Luis's download: the schemas, the migration, the mapping read from that release's Jahresdokumentation, the fixtures. Reviewed once (a migration, secrets, a state machine).
1. **Spike, validation only.** The private image, the runner and its fake, the base case built and validated on the VM by a one-off command and in CI; one test send with the test mark and the package's test certificate; peak memory and time written into this spec. If the memory bar fails, stop and decide (§18).
2. **The whole return**: the builder for every form of §6, `filer_identity`, the gaps as to-dos.
3. **Blockers, preview, confirmation, log**; the certificate storage; test sends from the app. Reviewed once (the send path, the PIN, the unknown-outcome rule).
4. **Belegabruf** against ELSTER's test numbers, then with Luis's certificate for his own data.
5. **Screens** from the mockup.
6. **Closing** (§16).

Phase 11 need not be finished first, but its `insurance_type` and `service_text` fields are gaps of §6 until it is.

## 16. Done when

The household's joint return for 2026 was sent by Luis from the app: the library was a productive release that accepts 2026 without the test mark; the 2026 form mappings of phases 3 and 4b and this phase's mapping were final; no blocker was open; the preview showed every field with its source; both owners' review was recorded; the app stores the XML, ELSTER's answer with the transfer ticket and the Freizeichnungsdokument as originals; Mein ELSTER shows the same return as received; and when the Bescheid arrives, its figures are compared with what was sent (phase 4b D129 reads it). Before that, in order: the validation and a test send green on the VM and in CI, and one full test send of the real data with the test mark.

Phase 4b's own closing (its step 5, the comparison with a calculation by hand) and phase 3's step 4 come before the real send: a return is filed only from drafts that have been checked once.

## 17. What needs Luis

1. **The download**, from ELSTER's download area for developers on www.elster.de (signed in as the registered software maker), newest release, into `~/hausbuch-samples/eric/`:
   - `ERiC-<version>-Linux-x86_64.jar`: the libraries, the plugins, the headers, the sample programs (the Python one is the model for the runner) and the test certificate file.
   - `ERiC-<version>-Dokumentation.zip`: the developer handbook, the release notes, the API reference, the tutorial, `Datenartversionmatrix.ods`, `Finanzamtsdaten.ods`, the licence, the delta documentation.
   - `ERiC-<version>-Schemadokumentation.zip`: the XML schemas, the Jahresdokumentation of the income tax return, the schemas and field assignments of the fetched certificates, the test scenarios for the Belegabruf.
   - `Vordrucke_2026_ERiC-<version>.zip`: the 2026 forms with every field id drawn in. `Vordrucke_VZ_unabhaengig_ERiC-<version>.zip` as well (forms that belong to no year).
   - From the same download area, if listed separately: `Pruefung_der_Steuer_und_Steueridentifikatsnummer.pdf` (how tax numbers and identification numbers are checked), and any separate package of test cases or test certificates.
   - Not needed: the Windows, macOS and AIX packages, the Grundsteuer packages, the forms of 2027.
   - And one line: whether the page calls the release a beta.
2. **The certificate**: the four points of §4.
3. **The identity data**, typed once in Einstellungen › ELSTER (or confirmed from the fetch): §6, first row.
4. **The other owner**: how her review is recorded (Q-O416) and how her certificates are fetched (Q-O417).
5. **A repository secret** for the Hersteller-ID, if CI is to validate (Q-O418).
6. **The real send**, in spring 2027.

## 18. Risks

- **Memory on the VM.** Unknown until measured. If a validation needs more than the bar: run the runner while the worker is paused, or as a one-off container beside the app, or resize the VM for the filing week (Luis declined a larger machine for speed on 5 Dec 2026; this would be his call again).
- **The release cycle.** 2026 may be sendable only with the test mark until a later release; the mapping is provisional until the 2026 forms are final. The plan tolerates both: everything before step 6 runs in test mode.
- **Field coverage.** The plausibility rules may demand fields this spec does not list. Step 1's base case finds most of them; each becomes a gap of §6, not a guess.
- **A wrong return.** Mitigated by: leaving e-Daten empty, the hash-bound preview, ERiC's own preview PDF, the blockers, the test send of the real data, and the order of §16. It stays the household's declaration; the app says „Entwurf, von euch zu prüfen“ until the tick.
- **A public repository beside secret material.** The Hersteller-ID, ERiC's files and logs never enter the repository or CI output (D701); the review of step 0 checks the fixtures for real identities.
- **The licence** was read by an assistant. If the maker registration's terms differ from this reading, D699 changes, not the design.
- **Rotation of the session key** makes the certificate and the identity data unreadable; they must be entered again (as bank PINs). The Einstellungen card says so, and a Zu prüfen card appears, as for the typed secrets.

## 19. Edits to other docs (made with this spec, 14 Dec 2026)

`docs/ARCHITECTURE.md`: the non-goal bullet, the paragraph „Input for a later phase: filing through ERiC“ (three statements of 10 Nov 2026 corrected: the ID card is not usable from a server; an income tax return gets a Freizeichnungsdokument, not a transfer protocol; the size), the parked row of 10 Nov 2026, the build plan's point 4, the delivery-phases row, one Decisions row. `docs/phases/phase-3.md` §1 Out. `docs/phases/phase-4b.md` §1 Out („Filing“) and D95. `CLAUDE.md` gets its line for phase 12 from the orchestrator. Not yet edited, because nothing is built: ARCHITECTURE's Security bullet (it gains the certificate, its PIN and the identity data when step 3 lands) and the in-scope bullet on exports.

## 20. Open questions

- **Q-O415** (D690, §4): is Luis's certificate a personal certificate file registered with the identification number, and valid past mid-2027? (a) Yes, a `.pfx` of his own (then nothing to do); (b) it is another kind (then add a certificate file to the account, §4); (c) not sure, he checks in Mein ELSTER under the login options.
- **Q-O416** (D694): how the other owner's review is recorded. (a) The sender ticks it and the signed Freizeichnungsdokument is uploaded afterwards (recommended while the workspace has one member); (b) she gets her own login and confirms in the app; (c) both.
- **Q-O417** (D698): does the other owner have her own Mein ELSTER account, and is it registered with her identification number? (a) No account: the app applies and the code comes to her by post, typed once (one letter, then it holds); (b) an account with her identification number: she approves the app's application inside her Mein ELSTER (recommended when it applies: no letter); (c) she has, or gets, a certificate file of her own and it is stored too; (d) her data are not fetched and come from the read documents only.
- **Q-O418** (D701): where real validation runs. (a) In CI on `main` and on the VM, the Hersteller-ID as a repository secret (recommended: every change to the builder is checked by ERiC itself); (b) on the VM only, by hand before a deploy.
- **Q-O419** (D701): the mapping file with ELSTER's field ids in the public repository. (a) In the repository (recommended: rule data belong with their fixtures; field ids are printed on forms other makers publish); (b) in a private location fetched at build, with the golden XML.
- **Q-O420** (D700): a „yes“ to extraordinary burdens, Riester or maintenance at filing time. (a) Block, with „ohne diese Kosten abgeben“ or „von Hand abgeben“ (recommended); (b) always block until the app supports the form.
- **Q-O421** (§9): a crypto sale inside a year with a small gain. (a) Always refuse until phase 8 is built (recommended; the app does not judge the exemption limit without the rule); (b) build the Anlage SO totals of phase 8 first.

**Answered 14 Dec 2026** (Luis, asked one at a time; the orchestrator took the recommended default where the question was technical):
- Q-O415: (a), a certificate file (.pfx) registered with his identification number (Luis); its validity date is read at upload.
- Q-O416: (a), the sender ticks that the other owner reviewed it; the signed Freizeichnungsdokument is stored (Luis).
- Q-O417: (b), she approves the fetch inside her own Mein ELSTER; Luis is not sure she has an account and says she will create one if not.
- Q-O418: (a), CI on `main` and the VM, the Hersteller-ID as a repository secret (orchestrator's default, technical).
- Q-O419: (a), the mapping file in the repository (orchestrator's default; the field ids are ELSTER's published form numbers).
- Q-O420: **neither option.** Luis: „Then we need to build anything that's missing. The app should be able to do the tax return by itself.“ So every form and line that applies to the household is in scope of this phase (extraordinary burdens, Riester, maintenance and the rest D700 lists), built before the first real send; the block stays only as a safety net for a case the household has not met yet. D700 is to be amended in step 0 to say this.
- Q-O421: (a), refuse until phase 8 is built (orchestrator's default); Luis said on 14 Dec 2026 that there is no capital or crypto income to declare for 2026.

**Raised in step 0 (14 Dec 2026), where release 45.2.6.0 contradicts the spec:**
- **Q-O422** (§7, D702): the spec's mapping gives each line key one field id; the release nests fields in context paths and makes most amount blocks rows of text and amount under a sum, required together. Step 0 built the shape of D702 (context, part, row field; uniqueness on the field id) rather than the spec's. Technical; the orchestrator confirms or asks for another shape before step 2 builds on it.
- **Q-O423** (§15 step 1, §3a): ERiC refuses an ESt 2026 return before 1 Jan 2027, test mark or not, and only validation can skip that check. (a) Step 1 validates 2026 without the date check now and makes its test send with a synthetic 2025 return (ERiC 45.2.6.0 still supports `ESt_2025`), then one 2026 test send from 2 Jan 2027 (recommended: the send path is proven in December); (b) step 1 validates only, and every test send waits for January.

