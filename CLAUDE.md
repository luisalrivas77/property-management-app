# Hausbuch

Single-household landlord workspace (built SaaS-ready) that turns bank statements,
invoices and letters into a traceable property ledger, a draft Anlage V per tax year,
and a running profit view through to sale.

## Reference spec

The architecture spec `docs/ARCHITECTURE.md` is the source of truth for scope, domain model,
pipeline, AI layer, tax rules, stack, decisions and delivery phases. It is not loaded into every
message (it is about 260 KB): read the sections a task touches before designing or changing
anything. Check every change against its seven architecture principles:

1. **AI explains, code calculates.** Models extract, classify, match and explain; every euro figure
   in a tax or performance view is computed by deterministic, tested code from stored data.
2. **Every number is traceable** to the allocations, transactions and documents it came from.
3. **Human-in-the-loop by confidence.** Auto-accept only above a per-category threshold; everything
   else goes to the review queue with the model's reasoning and one concrete question.
4. **Append-only history.** Changes are events; corrections are new events, never overwrites.
5. **Tax rules are versioned data, not branches in code**, keyed by tax year and effective dates.
6. **Originals are immutable** (content-addressed, SHA-256); layers sit on top. A document nothing
   relies on may be deleted (phase 2 D193).
7. **The user needs no tax knowledge.** The app proposes the tax treatment and every gap as a plain
   to-do with the button or link that resolves it; the user confirms, the app never decides alone.

## Working agreement and agents

The main session orchestrates: it scopes, judges results and does small changes itself, and
hands bigger work to the agents in `.claude/agents/` (coder, reviewer, architect). How and when,
plus the reporting and chat-writing rules, are in the working agreement:

@.claude/WORKING_AGREEMENT.md

## Phase specs

Each phase's spec (schemas, migrations, rule fixtures, decisions, a status table at its top) lives
in `docs/phases/`. Read the current phase's spec before implementing; rule fixtures are the contract
and change only in a spec PR, never to make an implementation pass. Below is one short line per
phase; what shipped when (PRs, images, migrations) is recorded in the phase spec and in
`docs/ARCHITECTURE.md`, never here, because this file is loaded into every message.

- Phase 1, vault and ledger: `phase-1.md`, closed 6 Nov 2026.
- Phase 2, AI inbox (pre-fill, statement import, matching, Zu prüfen): `phase-2.md`, built and live.
- Phase 3, tax year (Anlage V, checklist, 15 % tracker, exports): `phase-3.md`, steps 0–3 live;
  step 4 (closing against a hand calculation) not started.
- Phase 4, performance (projection to sale, §23, IRR): `phase-4.md`, steps 0–3 and 2c live; step 4
  (closing) not started; step 5 (Betriebskostenabrechnung) waits for the first prepayment lease.
- Phase 4b, Lohn und Einkommensteuer: `phase-4b.md`, steps 0–4 and 6 live; business trips (§16) live 7 Dec 2026;
  step 5 (closing) in 2027.
- Phase 5, automation: `phase-5.md`, FinTS daily sync, reminders and digest email live; email-in
  built but parked (no app password on the household's Gmail); the bank's PDF statements built but
  switched off (the bank refuses 9370).
- Phase 6, Konten & Vermögen: `phase-6.md`, steps 0–6 live (accounts, transfers, cards, depot,
  BISON and Binance, prices, net worth); step 7 not built; Kraken as the third exchange live
  since 4 Dec 2026 (HyperEVM, HYPE's chain, read balance-only since 4 Dec 2026); §19, imports from anywhere (exchange exports from Dokumente, DKB PDF statements read by code, wallets read after a withdrawal), live 7 Dec 2026; the CSV's IBAN carried onto DKB PDF lines (also same-day twins, a carried IBAN teaches an exchange its deposit IBAN and counts money in transit), DKB's PDF PayPal spelling read as the CSV's and the narrower learned rule live 8 Dec 2026.
- Phase 7, Krypto-Ledger: `phase-7.md`, steps 0–6 live; step 7 (closing) waits for the 31 Dec 2026
  statement.
- Phase 8, Steuern KAP + SO: `phase-8.md`, specced, deferred by Luis 17 Nov 2026; takes the next
  free migration number when it starts.
- Phase 9, Finanzgesundheit & Planung: `phase-9.md`, closed 20 Nov 2026.
- Phase 10, Layout und Budget: `phase-10.md`, the layout, the goal and Durchspielen live; the
  redesign (§7.14) built section by section (Übersicht, Haushalt › Monat, Reserve live; the four
  Anlagen tabs, Durchspielen and Ziel live); the fixed budget (§7.15) backend,
  the goal plan reading it and Monat's budget screens live; step 5 (closing) started 27 Nov 2026.
  What comes next: `docs/ARCHITECTURE.md` § Build plan from 5 Dec 2026 (points 1–4 live 5 Dec 2026, with the fixes from Luis's test of that day; point 5, speed, live 6 Dec 2026; point 6, planned future events, live 7 Dec 2026; point 7, the left-outs, live 7 Dec 2026; the speed round and the goal's two speed passes live 7 Dec 2026,
  the goal still above its target; §7.29, the 7 Dec answers and left-outs, live 7 Dec 2026; §7.33, the coin average price, live 7 Dec 2026; §7.34, pages fast while an import's jobs run, live 8 Dec 2026; the rest of the pages redesigned as mockups 35a–35f: Zu prüfen (§7.35), Konten (§7.36) and Dokumente (§7.37) live 8 Dec 2026, Immobilien (§7.38) and Einstellungen (§7.40) live 9 Dec 2026, Immobilien's one card per flat and left-outs (§7.41) and Zu prüfen's transfer tick, panels and crypto under 1 cent (§7.42) live 9 Dec 2026, Steuern (§7.39) all three passes live 9 Dec 2026; the remaining screen left-outs (§7.44: Steuern gaps, Dokumente, four Immobilien pages, Alle Personen) and taking back an exchange answer plus the flat's surplus as the monthly average over the months held (§7.43) live 9 Dec 2026; the code review's eight fixes (§7.45) live 10 Dec 2026, Luis's six decisions on it (§7.46) live 11 Dec 2026; his answers to the ten parked review points plus the depot payout and a shared clearing IBAN (§7.47, migration 0071) live 11 Dec 2026; „Aus eigenem Depot ausgezahlt“ (§7.48) and a depot's provider on Konten (§7.49) live 11 Dec 2026; §7.50, the category panel on the month and a card statement covering its stated period, live 12 Dec 2026; §7.51, cards that add up and one subscription under several bank texts, live 12 Dec 2026; §7.52–§7.54, tiny coin amounts booked at once, wallets re-read while a withdrawal waits and a duplicate fixed payment shown as counted twice, live 12 Dec 2026; §7.55–§7.59 (subscriptions as a marking, Monat's cards, the payment panel, no jump without a way back, Gemini as a second AI provider) specced 13 Dec 2026; §7.55, §7.58 and the AI-off bar live 13 Dec 2026, Gemini live and its eval on par with Claude (14 Dec 2026), Claude stays the provider until Luis switches; payee names as „Marke · Zweck“ (D670) live 14 Dec 2026; Drogerie as its own spending group (§7.60) live 14 Dec 2026, §7.56–§7.57 live 13 Dec 2026; 17 Dec 2026 (PR #1152, `75d88b63`, no migration): running-month „Frei zum Anlegen“ from previous month's salaries (`hh_salary`) with early credit-card settlement unlock & over-budget chip, plus live running-month checklist & monthly reserve slice on Ziel's plan card; PR #1154 (`6a36c00d`, no migration) adds unlinked carried-IBAN depot/exchange debit matching so savings-plan pulls count before month-end depot statements arrive while keeping reserve depots excluded; PR #1157 (`90c11338`, no migration) replaces the confirmed `net_worth` goal main card on `Haushalt › Ziel` with a streamlined live Goal Progress card (`GoalDetails.live_progress`, showing Month 1 live net worth vs the running month's milestone and closed-month progress, hiding the duplicate path card, and adding an `Entwurf` chip before confirmation).
- Phase 11, Absetzbares finden (deductible costs found and proposed): `phase-11.md`, steps 0–4 (finder, decision rule, documents, the AI flag on private lines behind the consent switch, the screens; migrations 0076, 0078) live 14 Dec 2026; 15 Dec 2026 fixes (catalogue `2026.2`, no migration: `work_equipment` property target + rental share, `hh_cloud`/1 € software floor + manual fallback, one-click undo on confirmed deductions, optional custom work share on `telecom`); 17 Dec 2026 (PR #1153, `4436ad1b`, no migration): recurring software/cloud/AI/service payments grouped & summed per company (general retail and §35a `household_services` stay per-transaction) with `needs_update` for `return_input`/`tax_input` and clickable payment breakdown, plus `gemini_vertex` unlocked in `FLAG_EVALUATED_PROVIDERS` at Luis's direction (no extra provider-switch block); PR #1155 (`28f5579f`, no migration) adds `CompanyPayeeIndex` so credit-card prefix codes, street-address switches, and domain suffixes (e.g. Anthropic US/Ireland/API, `HELIUS`/`HELIUS.DEV`) merge via STRONG identity while keeping unrelated companies and already-confirmed variant facts separate; PR #1156 (`022406f2`, no migration) fixes reopening dismissed single-tx retail payments into a grouped category and matching cross-kind documents paid by lines inside a grouped company; step 5 (closing) not started; recorded Gemini flag eval still open.
- Phase 12, ELSTER-Abgabe (filing the joint return through ERiC, test mode first): `phase-12.md`, specced 14 Dec 2026 (reverses phase 3's non-goal, D686), steps 0–2 and 2c (Anlage Unterhalt) live 14 Dec 2026 (ERiC 45.2.6 private image, runner, mapping, the whole-return builder; ERiC-valid on the VM); step 3 (certificate, Prüfen, confirmations, the send path, test sends) live 15 Dec 2026; step 4 (Belegabruf backend, PR #1148, migration 0082) and step 5 (screens, PR #1147) live 15 Dec 2026; 16 Dec 2026 follow-ups: „Daten von ELSTER“ Belegabruf UI and `child`/`supported_person` identity forms live (PR #1150, image `565c29e20f95`), plus post-send signed Freizeichnungsdokument scan to-do wired (frame 43, migration 0083); still open: live VM test against ELSTER's test numbers and Luis's certificate; real filing off until Luis switches it on, no 2026 send before 1 Jan 2027; step 6 not started.
- Emergency folder (*Notfallordner*): live 17 Dec 2026 (PR #1158, `f9b2d230`, migration `0084_emergency_folder`), `Einstellungen › Notfallordner` panel and ReportLab A4 PDF export (masked IBANs and wallet addresses only, never PINs/passwords/seeds, optional workspace emergency contacts & storage notes with `workspace.emergency_folder_updated` audit event).
- Property affordability & mortgage-rate tracker (*Haushalt › Hauskauf*): live 17 Dec 2026 (PR #1159, `6defa791`, migration `0085_mortgage_rates`), 5th tab under `Haushalt` with Eigenheim & Kapitalanlage calculators from versioned 2026 16-state *Grunderwerbsteuer* rule data, live Deutsche Bundesbank MFI housing-loan rates (`1–5y`, `5–10y`, `>10y`, daily 06:20 UTC sync + manual refresh + 24-month fallback), and existing-loan refinancing & exact monthly *Sondertilgung* simulation.
- Native Web Push (*Einstellungen › Handy-Push*): live 21 Dec 2026 (PR #1161, `6888d853`, migration `0086_web_push`; notification-click focus/navigation fix in PR #1162, `a1bd67aa`), pure RFC 8291 (`aes128gcm`) + RFC 8292 (VAPID ES256) with IP-pinned SSRF guard, `/sw.js` Service Worker, 11 per-user deduplicated event categories, lock-screen privacy toggle (`show_amounts` off by default), Europe/Berlin quiet hours (22:00–07:00), and 15-min background dispatch (`push_dispatch`).
- Password-protected PDF uploads: 21 Dec 2026 (no migration), one-time in-memory unlocking via `pypdf` (`PdfWriter(clone_from=reader)`, deterministic bytes, preserves metadata/attachments/AcroForm, owner-only PDFs left untouched, password accepted as `SecretStr` and never stored/logged) on `POST /api/documents` and `POST /api/accounts/{id}/imports`, with `document.password_required` / `document.password_wrong` and a native `<dialog>` prompt with optional in-memory batch password reuse across all upload controls.
- Household finances design (phases 6–9): `docs/design/household-finances.md`; a spec wins over it.

## UI mockups

Screen mockups (PNG + static HTML) live in `docs/mockups/`; its `README.md` lists them and what was
chosen („Chosen so far“). Before building or changing a screen, read that README and look at the
matching mockup. They set layout, content, flow and the visual style (tokens and classes in
`frontend/src/app/globals.css`); labels are German, the source and default, English comes from one
message catalogue (phase 10 D284), and papers for third parties stay German; their numbers are
sample data, never fixtures.

## Layout and commands

- `backend/`: Python 3.12, managed with uv. Schemas in `src/hausbuch/schemas/`, pure rules in
  `src/hausbuch/rules/`, hand-written SQL migrations in `migrations/versions/`, YAML rule
  fixtures in `tests/fixtures/`.
- From `backend/`:
  - `uv sync --python 3.12`
  - `uv run ruff check . && uv run ruff format --check .`
  - `uv run pytest -q -rs -n auto` (parallel with pytest-xdist, one throwaway database per
    worker; drop `-n auto` to run serially; db tests need `HAUSBUCH_TEST_ADMIN_URL`, a superuser URL).
    `--shard i/n` runs one of n disjoint parts by whole test files (`tests/conftest.py`); CI runs
    the suite as three parts in parallel jobs (since 16 Nov 2026; one job took about 4m40s)
    On the shared dev box use `-n 4`: `auto` starts 8 workers there, each importing the app for
    tens of seconds, and with other agents on the same cores that ran slower than 4
  - `uv run alembic upgrade head` (needs `HAUSBUCH_DATABASE_URL`; run as the schema owner,
    not a superuser)

## Production

Since 12 Dec 2026 one Google Compute Engine VM (`hausbuch-eu`), not Scaleway: images via
`publish-images-gcp.yml`, deploy and one-off commands with `deploy/gcp-deploy.sh`; read
`deploy/gcp-vm.md` before any deploy, migration or log read.

## Working rules

- If a change conflicts with the spec, stop and flag it rather than silently diverging.
- If a decision changes the architecture, update `docs/ARCHITECTURE.md` in the same PR
  (including the Decisions table).
- Each delivery phase starts with a short spec PR (schemas, rule fixtures, eval cases)
  before implementation code.
