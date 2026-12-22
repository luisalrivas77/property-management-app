"""The one exception type rules raise. Its code is a stable API contract."""


class RuleError(Exception):
    """A rule could not produce a result for valid-looking input.

    code: stable error code, e.g. "iban.bad_checksum" (docs/phases/phase-1.md).
    at_number: for loan schedule errors, the 1-based payment number where it fails.
    """

    def __init__(self, code: str, message: str | None = None, *, at_number: int | None = None):
        super().__init__(message or code)
        self.code = code
        self.at_number = at_number


# --- Phase 2 codes (docs/phases/phase-2.md §12) ---------------------------------------
# Stable strings: the API returns them as `code`, proposal.error_code stores the ai.* ones,
# and the frontend maps each to its German text.

PROPOSAL_ALREADY_DECIDED = "proposal.already_decided"  # applied or rejected before
PROPOSAL_NOT_READY = "proposal.not_ready"  # queued, running, failed, blocked or superseded

AI_DISABLED = "ai.disabled"  # HAUSBUCH_AI_ENABLED is false (§5.5 step 1)
AI_BLOCKED_TENANT_DATA = "ai.blocked_tenant_data"  # the privacy gate (D16, §5.5 steps 2-3)
AI_UNPARSABLE = "ai.unparsable"  # no parsable line, twice (§5.3)
AI_REFUSED = "ai.refused"  # stop_reason refusal or max_tokens, twice (§5.3)
AI_TOO_MANY_PAGES = "ai.too_many_pages"  # past the API's page limit (§5.2)
AI_UNSUPPORTED_MEDIA_TYPE = "ai.unsupported_media_type"  # HEIC and others (D30)
# Used by the document_read job beyond §12:
AI_API_ERROR = "ai.api_error"  # the API answered with an error that retries did not clear
AI_UNAVAILABLE = "ai.unavailable"  # the API could not be reached (timeouts, overload)
AI_UNREADABLE = "ai.unreadable"  # the original could not be prepared for the model
AI_INTERNAL_ERROR = "ai.internal_error"  # a bug in the job; the dead letter names it
# D43: an Adobe-only (dynamic XFA) form; failed before any model call, never retried.
DOCUMENT_ADOBE_FORM = "document.adobe_form"
# Phase 6 step 4 (D168): a depot document (by its text layer, or as the classifier typed it)
# while ai_private_accounts is off; failed before any extraction, never retried.
AI_BLOCKED_PRIVATE_DATA = "ai.blocked_private_data"

AI_ERROR_CODES = frozenset(
    {
        AI_DISABLED,
        AI_BLOCKED_TENANT_DATA,
        AI_UNPARSABLE,
        AI_REFUSED,
        AI_TOO_MANY_PAGES,
        AI_UNSUPPORTED_MEDIA_TYPE,
        AI_API_ERROR,
        AI_UNAVAILABLE,
        AI_UNREADABLE,
        AI_INTERNAL_ERROR,
        DOCUMENT_ADOBE_FORM,
        AI_BLOCKED_PRIVATE_DATA,
    }
)

# Upload-time PDF unlocking (no DB migration; password is never stored or logged).
DOCUMENT_PASSWORD_REQUIRED = "document.password_required"
DOCUMENT_PASSWORD_WRONG = "document.password_wrong"


# --- Phase 3 codes (docs/phases/phase-3.md §10, §13) -----------------------------------

TAX_NO_RULE_SET = "tax.no_rule_set"  # no rulesets/<year>.yaml
TAX_YEAR_NOT_AVAILABLE = "tax.year_not_available"  # outside the checklist's available_years
TAX_DUE_DATE_UNRESOLVED = "tax.due_date_unresolved"  # a loan line without a schedule entry
FORM_MAPPING_INCOMPLETE = "form_mapping.incomplete"  # a category or draft line unmapped
TAX_INPUT_SCOPE_INVALID = "tax_input.scope_invalid"  # the kind's scope is not met
TAX_INPUT_NOT_CURRENT = "tax_input.not_current"  # supersedes a superseded or withdrawn row
TAX_INPUT_ALLOCATION_NOT_CONFIRMED = "tax_input.allocation_not_confirmed"
# D78: an Erweiterung is excluded from the 15 % test only on a renovation elected herstellung.
TAX_INPUT_EXTENSION_NEEDS_HERSTELLUNG = "tax_input.extension_needs_herstellung"
# D79: a useful_life must be shorter than the statutory life for the build year.
TAX_INPUT_USEFUL_LIFE_NOT_SHORTER = "tax_input.useful_life_not_shorter"
# D80: a movable asset's first year: not before the purchase year; the purchase year itself
# when it came with the flat (in_purchase_price).
TAX_INPUT_MOVABLE_ASSET_YEAR = "tax_input.movable_asset_year"
# D80: a movable asset bought with the flat must stay below the building's basis (its basis,
# with its Nebenkosten share, comes out of the building's); that needs a selected price split.
TAX_INPUT_MOVABLE_ASSET_EXCEEDS_BUILDING = "tax_input.movable_asset_exceeds_building"
TAX_INPUT_MOVABLE_ASSET_NO_SPLIT = "tax_input.movable_asset_no_split"
# D80 review: a kitchen bought separately needs its own acquisition date, which the
# value does not carry yet (its first year would count from the handover month).
TAX_INPUT_MOVABLE_ASSET_SEPARATE_UNSUPPORTED = "tax_input.movable_asset_separate_unsupported"
# D80 review: without the handover date there is no first year and no AfA start.
TAX_INPUT_MOVABLE_ASSET_NO_PURCHASE_DATE = "tax_input.movable_asset_no_purchase_date"
# D287: the seller's renovation inside the price is work after the handover (so the handover
# date is needed), and its gross, with a kitchen bought with the flat, stays below the
# building's share of the price (checked when a split is selected).
TAX_INPUT_PRICE_RENOVATION_NO_PURCHASE_DATE = "tax_input.price_renovation_no_purchase_date"
TAX_INPUT_PRICE_RENOVATION_BEFORE_HANDOVER = "tax_input.price_renovation_before_handover"
TAX_INPUT_PRICE_RENOVATION_EXCEEDS_BUILDING = "tax_input.price_renovation_exceeds_building"
# the price paid in a year before the handover's: its deduction would fall in a year whose
# draft holds no AfA and that the performance view never reads (D287 review)
TAX_INPUT_PRICE_RENOVATION_PAID_BEFORE_HANDOVER_YEAR = (
    "tax_input.price_renovation_paid_before_handover_year"
)
TAX_EXPORT_FAILED = "tax_export.failed"
TAX_EXPORT_TOO_LARGE = "tax_export.too_large"  # an archive over 100 MiB
# phase 4b D104: an Anlage N sheet is exported per owner, every other kind per property
TAX_EXPORT_KIND_INVALID = "tax_export.kind_invalid"


# --- Phase 4 codes (docs/phases/phase-4.md §8) -----------------------------------------

TARIFF_NO_FILE = "tariff.no_file"  # no tariffs/<year>.yaml for the year or any earlier year
TARIFF_INVALID = "tariff.invalid"  # a tariff file that does not validate (schemas/performance)
INCOME_MISSING = "income.missing"  # a flag on a year's figures, not an error (§5.2)
INCOME_INPUT_SCOPE_INVALID = "income_input.scope_invalid"  # the kind's scope is not met
INCOME_INPUT_NOT_CURRENT = "income_input.not_current"  # supersedes a superseded/withdrawn row
# GET /api/tax-rate: a Bescheid of an earlier year applies, and its own year's result (which
# the assessed zvE contains) needs the property to compute (phase 4 step 1).
INCOME_ASSESSED_RESULT_NEEDED = "income.assessed_result_needed"
SCENARIO_NOT_CURRENT = "scenario.not_current"  # supersedes a superseded or withdrawn scenario
SCENARIO_SALE_YEAR_BEFORE_TODAY = "scenario.sale_year_before_today"
# The body's property is not the path's, a loan lever names another property's loan, or a
# correction supersedes another property's scenario (step 2).
SCENARIO_SCOPE_INVALID = "scenario.scope_invalid"
PROJECTION_NO_RULE_SET = "projection.no_rule_set"  # no rule set file for the year or earlier
# D155 (7): a letter only for a flat_rate tenancy in force whose verdict today is a rise above
# 10 € a month or a fall; any other tenancy has nothing to tell.
FLAT_RATE_NO_LETTER = "flat_rate.no_letter"
# D155 (g4): a typed passable part of a Wirtschaftsplan above its advance (total − Rücklage).
FLAT_RATE_PASSABLE_ABOVE_ADVANCE = "flat_rate.passable_above_advance"
# Supporting-document enclosures on a flat-rate letter (optional combined PDF merge).
FLAT_RATE_ENCLOSURE_NOT_ALLOWED = "flat_rate.enclosure_not_allowed"
FLAT_RATE_ENCLOSURE_NOT_PDF = "flat_rate.enclosure_not_pdf"
FLAT_RATE_ENCLOSURE_TOO_LARGE = "flat_rate.enclosure_too_large"


# --- Phase 4b codes (docs/phases/phase-4b.md §9) ---------------------------------------

RETURN_INPUT_SCOPE_INVALID = "return_input.scope_invalid"  # the kind's scope is not met
RETURN_INPUT_NOT_CURRENT = "return_input.not_current"  # supersedes a superseded/withdrawn row
RETURN_INPUT_WORK_ROOM_CONFLICT = "return_input.work_room_conflict"  # D106, 12-month room
RETURN_INPUT_CARRIED_FROM_INVALID = "return_input.carried_from_invalid"  # D110
# phase 12 D707 (review of step 2c): a supported person withdrawn while payments name them
RETURN_INPUT_PERSON_HAS_PAYMENTS = "return_input.person_has_payments"
QUESTIONNAIRE_SCOPE_INVALID = "questionnaire.scope_invalid"
QUESTIONNAIRE_UNKNOWN_KEY = "questionnaire.unknown_key"  # not in the year's file
QUESTIONNAIRE_NOT_CURRENT = "questionnaire.not_current"
ANLAGE_N_RULE_SET_INVALID = "anlage_n.rule_set_invalid"  # an Anlage N file that does not load
ANLAGE_N_USEFUL_LIFE_MISSING = "anlage_n.useful_life_missing"  # an `other` item without life
ANLAGE_N_WORK_ROOM_EXCLUDES_DAY_RATE = "anlage_n.work_room_excludes_day_rate"  # D106
ANLAGE_N_NO_PAY = "anlage_n.no_pay"  # no certificate, payslip or expected pay
# „Kein Arbeitslohn in <Jahr>“ (D195): the owner said so, so there is no Anlage N to export
ANLAGE_N_NO_PAY_DECLARED = "anlage_n.no_pay_declared"
RETURN_CHILDCARE_AGE = "return.childcare_age"  # a child aged 14 or more (§10 Abs. 1 Nr. 5)
RETURN_HOUSEHOLD_SERVICES_CASH = "return.household_services_cash"  # §35a Abs. 5 S. 3


# --- Phase 5 codes (docs/phases/phase-5.md §4.4, §12) ----------------------------------

BANK_NOT_CONFIGURED = "bank.not_configured"  # no PIN or product id in the environment
BANK_TAN_NOT_DECOUPLED = "bank.tan_not_decoupled"  # chipTAN, smsTAN: not supported (D118)
BANK_APPROVAL_TIMEOUT = "bank.approval_timeout"  # no pushTAN approval in SYNC_APPROVAL_TIMEOUT_S
BANK_SYNC_RUNNING = "bank.sync_running"  # one sync per account at a time
BANK_RATE_LIMITED = "bank.rate_limited"  # more than 4 manual starts per account and hour
BANK_ACCOUNT_NOT_FOUND = "bank.account_not_found"  # the login does not list the account's IBAN
BANK_STATE_REJECTED = "bank.state_rejected"  # the stored client state's MAC does not verify
BANK_UNREACHABLE = "bank.unreachable"  # network or HTTP 5xx; the only retried failure
BANK_REFUSED = "bank.refused"  # a bank code starting 9; only the four digits are kept
BANK_NOTHING_NEW = "bank.nothing_new"  # an info code on the row, not a failure (D127)
BANK_BALANCE_DRIFT = "bank.balance_drift"  # info card: HKSAL differs from the last closing
BANK_UNSUPPORTED_FORMAT = "bank.unsupported_format"  # HICAZS lists no camt format we read
BANK_WINDOW_INVALID = "bank.window_invalid"  # the request window would start after it ends
BANK_URL_NOT_HTTPS = "bank.url_not_https"  # also raised by schemas/bank_sync.py
# Step 1: a sync that failed inside the app (neither the bank's refusal nor the network);
# the log line names the exception class, the row this code.
BANK_FAILED = "bank.failed"
EMAIL_ACCEPTED = "email.accepted"  # MailDecision.code of an accepted mail (step 0 choice)
EMAIL_SENDER_NOT_ALLOWED = "email.sender_not_allowed"
EMAIL_AUTH_FAILED = "email.auth_failed"  # Gmail's own header says neither dkim nor spf pass
EMAIL_AUTH_MISSING = "email.auth_missing"  # no Authentication-Results from the trusted authserv
EMAIL_RECIPIENT_MISMATCH = "email.recipient_mismatch"  # the token address is not a recipient
EMAIL_NO_ATTACHMENT = "email.no_attachment"
EMAIL_TOO_LARGE = "email.too_large"  # more than 20 attachments, or one above 25 MiB
EMAIL_NO_MESSAGE_ID = "email.no_message_id"
EMAIL_STATEMENT_UNMATCHED = "email.statement_unmatched"  # a statement for no or several accounts
EMAIL_FAILED = "email.failed"  # storage or processing failed; retried up to 3 attempts
EMAIL_AUTH_REJECTED = "email.auth_rejected"  # Gmail refused the app password (revoked)
EMAIL_LABEL_MISSING = "email.label_missing"  # the label folder does not exist
EMAIL_UNREACHABLE = "email.unreachable"  # the IMAP server not reached three polls in a row
REMINDER_UNKNOWN = "reminder.unknown"
REMINDER_SCOPE_INVALID = "reminder.scope_invalid"
NOTIFICATION_FAILED = "notification.failed"
TAX_INPUT_GRUNDSTEUER_SCHEDULE_INVALID = "tax_input.grundsteuer_schedule_invalid"  # D126


# --- Phase 6 codes (docs/phases/phase-6.md D156-D175, §12) -----------------------------
# Step 0 names them; the steps that build each rule raise them.

ACCOUNT_KIND_NOT_AVAILABLE = "account.kind_not_available"  # wallet until phase 7 (D156)
# Phase 10 D269: GET /accounts/{id}/month for a month after the running one
ACCOUNT_MONTH_IN_FUTURE = "account.month_in_future"
OWNERSHIP_SUM_NOT_ONE = "ownership.sum_not_one"  # an account's shares do not sum to 1 (D157)
OWNERSHIP_OWNER_MISSING = "ownership.owner_missing"  # a share names no owner of the workspace
ALLOCATION_CATEGORY_NOT_FOR_ACCOUNT = "allocation.category_not_for_account"  # D159
ROUTING_AI_DISABLED = "routing.ai_disabled"  # a private line with ai_private_accounts off (D168)
RULE_CONFLICTS = "rule.conflicts"  # a name pattern hits a line confirmed otherwise (D160)
RULE_TOO_BROAD = "rule.too_broad"  # one name confirmed under two categories (D160, PayPal)
# D160 amended (4): a payment service's line (PayPal, Klarna) whose merchant cannot be read
RULE_NO_MERCHANT = "rule.no_merchant"
# „Diese auch auf … umbuchen“ (D160, 14 Nov 2026): an earlier line of the name cannot be re-booked
RULE_REBOOK_BLOCKED = "rule.rebook_blocked"
TRANSFER_AMBIGUOUS = "transfer.ambiguous"  # several candidate legs (D162)
TRANSFER_UNMATCHED_LEG = "transfer.unmatched_leg"  # no counterpart after the window (D162)
TRANSFER_LEGS_INVALID = "transfer.legs_invalid"  # not one out and one in leg of two accounts
# D162 amended (7): two lines that are no returned payment of one private account
TRANSFER_RETURN_INVALID = "transfer.return_invalid"
# Phase 7 step 5 review (D184 (1)(a)): a chain pair whose received units are not the sent units
# less the fee: part of the coins went to another address in the same transaction
TRANSFER_UNITS_DIFFER = "transfer.units_differ"
STATEMENT_ACCOUNT_MISMATCH = "statement.account_mismatch"  # the file names another IBAN (D164)
STATEMENT_IBAN_UNREAD = "statement.iban_unread"  # a PDF whose extraction has no IBAN (D164)
DEPOT_HOLDINGS_MISMATCH = "depot.holdings_mismatch"  # report units != Σ movements (D165)
EXCHANGE_UNRECONCILED = "exchange.unreconciled"  # typed balance != Σ movements (D166)
EXCHANGE_DEPOSIT_QUESTION = "exchange.deposit_question"  # a crypto Deposit: a bonus? (D166)
# Phase 6 step 5a (the exchanges' exports, D166 amended, D178)
EXCHANGE_UNREADABLE = "exchange.unreadable"  # not BISON's or Binance's export, or a bad cell
EXCHANGE_BINANCE_SPOT_HISTORY = "exchange.binance_spot_history"  # the third file, not needed
EXCHANGE_BINANCE_AMBIGUOUS_TRADE = "exchange.binance_ambiguous_trade"  # two pairs in a second
EXCHANGE_WITHDRAWAL_HISTORY_MISSING = "exchange.withdrawal_history_missing"  # a to-do (D178 (4))
# The history uploaded after every open withdrawal fits none of them (the to-do's reason)
EXCHANGE_WITHDRAWAL_HISTORY_NO_MATCH = "exchange.withdrawal_history_no_match"
# D178 amended (4): a Binance import whose file name named no time zone, read as UTC (a to-do)
EXCHANGE_TIME_ZONE_UNKNOWN = "exchange.time_zone_unknown"
EXCHANGE_TRANSACTIONS_FIRST = "exchange.transactions_first"  # a history before any transaction
EXCHANGE_ACCOUNT_MISMATCH = "exchange.account_mismatch"  # BISON's file on Binance's account
EXCHANGE_NOT_AN_EXCHANGE = "exchange.not_an_exchange"  # the account is no exchange account
EXCHANGE_BALANCE_UNKNOWN_ASSET = "exchange.balance_unknown_asset"  # typed for no asset of it
EXCHANGE_PROVIDER_UNKNOWN = "exchange.provider_unknown"  # not Binance, BISON or Kraken
EXCHANGE_NO_ACCOUNT_OFFER = "exchange.no_account_offer"  # no export waits for a new account (§19)
EXCHANGE_ANSWER_INVALID = "exchange.answer_invalid"  # a kind that does not fit the movement
EXCHANGE_MOVEMENT_DONE = "exchange.movement_done"  # confirmed or corrected already
# Phase 10 §7.43 (a), D600–D603: „Antwort zurücknehmen“ on an exchange movement
EXCHANGE_UNDO_NOT_ANSWERED = "exchange.undo_not_answered"  # no answer to take back
EXCHANGE_UNDO_LINKED = "exchange.undo_linked"  # a current transfer link holds the movement
EXCHANGE_UNDO_STALE = "exchange.undo_stale"  # the movement changed since the page was read
EXCHANGE_BALANCE_MISSING = "exchange.balance_missing"  # an asset held but not typed
# D178 amended (0030): „Differenz als Korrektur buchen“, refused when ...
EXCHANGE_CORRECTION_NOT_UNRECONCILED = "exchange.correction_not_unreconciled"  # nothing differs
EXCHANGE_CORRECTION_NOT_LATEST = "exchange.correction_not_latest"  # a later import exists
EXCHANGE_CORRECTION_EUR = "exchange.correction_eur"  # EUR keeps D178 (6)'s rounding rule
EXCHANGE_CORRECTION_NO_DIFFERENCE = "exchange.correction_no_difference"  # the coin agrees
EXCHANGE_CORRECTION_STALE = "exchange.correction_stale"  # movements changed since the typing
PRICE_NO_SOURCE = "price.no_source"  # an asset not in the registry (D167)
PRICE_SOURCE_FAILED = "price.source_failed"  # an issuer's NAV missing seven days (D174)
VALUATION_STALE_PRICE = "valuation.stale_price"  # the price is older than 7 days (D167)
VALUATION_NOT_VALUED = "valuation.not_valued"  # past the asset's last reconciled date
# Phase 9 D241 (POST /net-worth/snapshots {as_of}): a past month-end, refused when ...
NET_WORTH_NOT_MONTH_END = "net_worth.not_month_end"  # the day is not a month's last day
NET_WORTH_MONTH_END_BEFORE_HISTORY = "net_worth.month_end_before_history"  # before 31 Jan 2026
NET_WORTH_MONTH_END_NOT_CLOSED = "net_worth.month_end_not_closed"  # today's month or later
# Phase 9 D242 (POST /health/snapshots {month}, GET /health/months): refused when ...
HEALTH_MONTH_NOT_CLOSED = "health.month_not_closed"  # not ended, or D231's checks fail
HEALTH_MONTH_END_MISSING = "health.month_end_missing"  # no net worth run for its month-end
# the month-end read again has a position without a value or a missing value (review of PR #426)
HEALTH_MONTH_END_INCOMPLETE = "health.month_end_incomplete"
HEALTH_RANGE_INVALID = "health.range_invalid"  # from after to, or more than 24 months
# Phase 9 D248, §7.3 (POST /household-scenarios, POST /household-scenarios/{id}/withdraw)
# the superseded row is withdrawn or superseded, or a second default would be in force
HOUSEHOLD_SCENARIO_NOT_CURRENT = "household_scenario.not_current"
# a reserve account not of kind bank_current, bank_savings or credit_card
HOUSEHOLD_SCENARIO_ACCOUNT_INVALID = "household_scenario.account_invalid"
# a one-off outside the months 1 … horizon after the newest closed month
HOUSEHOLD_SCENARIO_ONE_OFF_OUTSIDE = "household_scenario.one_off_outside"
# Phase 10 §7.17 (f), D328: a one-off paid from the investments, which the walk does not read
# yet (Q-O202)
HOUSEHOLD_SCENARIO_ONE_OFF_INVALID = "household_scenario.one_off_invalid"
# a withdrawal that does not repeat the withdrawn row's levers
HOUSEHOLD_SCENARIO_WITHDRAWAL_INVALID = "household_scenario.withdrawal_invalid"
# D263, §7.6 (1): a percent change of a code with no measured spending in today's window
HOUSEHOLD_SCENARIO_SPENDING_INVALID = "household_scenario.spending_invalid"
# Phase 10 D272 (2): a budget class override of a code that may not move (one-off,
# uncategorized, a code without a class)
HOUSEHOLD_SCENARIO_BUDGET_CLASS_INVALID = "household_scenario.budget_class_invalid"
# Phase 10 D307: a one-off switch on a code that is not a household spending code
HOUSEHOLD_SCENARIO_ONE_OFF_CODE_INVALID = "household_scenario.one_off_code_invalid"
# Phase 10 §7.9 (d): a goal, new or altered against the superseded row, due in the current
# month or before it (D289 (1): the household types the due month; the app proposes none)
HOUSEHOLD_SCENARIO_GOAL_INVALID = "household_scenario.goal_invalid"
# Phase 10 §7.11 (i) 5, D311: a goal path (the lever `goal_path` or the followed return
# `path`) written other than by POST /household-goal/path/adopt, or an adopt without a path
# that can be adopted (no goal, no path, „Ehrgeizig“ or „Kaum erreichbar“, nothing to invest)
HOUSEHOLD_SCENARIO_PATH_INVALID = "household_scenario.path_invalid"
# Phase 10 §7.15 (g), D320, D326: a fixed budget (the lever `budget`) written other than by
# its own commands (save, „Nicht jetzt“, „Als Budget übernehmen“, the path's adopt), or one
# of those commands refused: no default scenario, fewer than three closed months, an amount
# on a code that is not a budget category, a first month before the month running today, or
# a „Nicht jetzt“ for triggers that are no longer the ones shown
HOUSEHOLD_SCENARIO_BUDGET_INVALID = "household_scenario.budget_invalid"
# Phase 10 §7.15 (g), 3 Dec 2026 (Luis: keep what differs, ask on a collision): a budget save
# where a spending change of the household plans a budget category the save gives another
# amount, and the body does not say which to keep (`resolutions`); the body ErrorResponse
# lists each one in `collisions`
HOUSEHOLD_SCENARIO_BUDGET_COLLISION = "household_scenario.budget_collision"
# Phase 10 §7.18 (c), D349 (5 Dec 2026): POST /household-budget/fixed sent the proposal's
# fingerprint (`proposal_fingerprint`) of a proposal that is no longer today's (a keep, its
# release or another answer moved it after the screen read it); 409, nothing stored
HOUSEHOLD_SCENARIO_BUDGET_PROPOSAL_CHANGED = "household_scenario.budget_proposal_changed"
# Phase 10 §7.38 (e), D537: POST /tenants/{id}/iban-from-payment named a bank line that is no
# longer the tenant's IBAN proposal (the tenant got an IBAN, or another payment is now the
# latest); 409, nothing stored
TENANT_IBAN_PROPOSAL_STALE = "tenant.iban_proposal_stale"
# Phase 10 §7.25 (a), D362: a planned event naming an owner of no one in the workspace or a cost on
# a code that is no spending category (the shape itself is refused by PlannedEvent, the same code)
HOUSEHOLD_SCENARIO_EVENT_INVALID = "household_scenario.event_invalid"
# Phase 10 §7.25 (a), D362: a parental-leave event in a month a stored income change with the note
# `parental_leave` covers too (the leave would count twice)
HOUSEHOLD_SCENARIO_EVENT_OVERLAPS = "household_scenario.event_overlaps"
# Phase 10 §7.18 (c), (i), D331: „Behalten“ on a key that is no budget category (`category`) or
# no fixed payment the Budget lists today (`fixed`, a key of no listed payment answers 404)
BUDGET_KEEP_TARGET_INVALID = "budget_keep.target_invalid"
# Phase 6 step 5b (PATCH /assets/{id}, POST /assets/{id}/prices)
ASSET_NOT_CRYPTO = "asset.not_crypto"  # a CoinGecko id or Kraken pair on a fund or cash
ASSET_NOT_FUND = "asset.not_fund"  # phase 10 §7.28 (a): a price source chosen for a coin or cash
ASSET_PRICE_SOURCE_UNKNOWN = "asset.price_source_unknown"  # no such issuer adapter or venue
ASSET_IS_EURO = "asset.is_euro"  # a typed price for the euro, which is 1.0
BANK_PIN_MISSING = "bank.pin_missing"  # the connection's slot has no secret (D163)
# Phase 6 step 3 (FinTS connections per login, DKB)
BANK_HISTORY_MISSING = "bank.history_missing"  # a private account without a reconciled import
BANK_AUTO_SYNC_WAITS = "bank.auto_sync_waits"  # DKB: two manual syncs without approval first
# Phase 6 D196: a PIN or login stored encrypted no longer decrypts (the session key changed)
BANK_PIN_UNREADABLE = "bank.pin_unreadable"  # type the PIN on the Bankabruf card again
BANK_LOGIN_UNREADABLE = "bank.login_unreadable"  # type the Anmeldename and the PIN again
# D196 amended (16 Nov 2026): the PIN typed into the app was typed for another FinTS address
# than the connection's (its address changed since, or the PIN predates the binding)
BANK_PIN_SERVER_CHANGED = "bank.pin_server_changed"  # type the PIN again for this address
# Phase 6 D260: a provider key or URL typed in the app (Einstellungen › Zugangsschlüssel)
APP_SECRET_INVALID = "app_secret.invalid"  # empty, blanks or control characters, > 512 chars
APP_SECRET_URL_INVALID = "app_secret.url_invalid"  # an RPC URL Settings would refuse too
# Phase 6 step 1 (D168): the second owner's own consent to ai_private_accounts.
SETTINGS_CONSENT_SWITCH_OFF = "settings.consent_switch_off"  # nothing to consent to
SETTINGS_CONSENT_ALREADY_RECORDED = "settings.consent_already_recorded"  # this member did
SETTINGS_CONSENT_NOT_A_MEMBER = "settings.consent_not_a_member"  # only a signed-in member
# Phase 7 (docs/phases/phase-7.md §12): wallets, chain syncs and movement groups. Written in
# step 0; each is raised or shown by the step that builds its rule (D179-D190).
WALLET_ADDRESS_INVALID = "wallet.address_invalid"  # not the chain's address format (D179 (2))
WALLET_ADDRESS_TAKEN = "wallet.address_taken"  # registered on another own account (D179 (2))
# „Diese Adresse hält laut dem letzten Abruf noch Coins. Erst die Coins wegsenden und den
# nächsten Abruf abwarten, dann die Adresse stilllegen.“ (retiring an address whose newest
# read balance is not zero; for Bitcoin, which is reconciled per wallet, the wallet's
# newest balance on the chain; a sync follow-up of the Bitcoin wiring's review). Bitcoin, and
# an address with movements whose balance was never read, refuse with their own texts
# (services/wallets._retire_refusal; review of PR #397).
WALLET_ADDRESS_HOLDS_COINS = "wallet.address_holds_coins"
WALLET_KEY_MISSING = "wallet.key_missing"  # the chain's source needs a key that is unset
# D260: the key or URL typed in the app for the chain's source no longer decrypts (the session
# key changed); never replaced silently by the container variable: type it again
WALLET_KEY_UNREADABLE = "wallet.key_unreadable"
WALLET_SOURCE_THROTTLED = "wallet.source_throttled"  # a 429: the sync resumes the next day
WALLET_SOURCE_REFUSED = "wallet.source_refused"  # a 401/403: change the URL or key (D182 (1))
# „Abruf fehlgeschlagen: der Anbieter hat nicht geantwortet oder eine unlesbare Antwort
# geschickt. Der nächste Abruf versucht es erneut.“ (a timeout, a 5xx, an unreadable body;
# phase 7 step 2 core, used by every source)
WALLET_SOURCE_FAILED = "wallet.source_failed"
# „Abruf abgebrochen: ein Fehler in Hausbuch beim Einlesen. Nichts davon ist gespeichert;
# der nächste Abruf liest dieselben Transaktionen noch einmal. Bleibt der Fehler, braucht es
# eine Korrektur in Hausbuch, kein Klick hier.“ (a classifier or a write of the sync failed
# after the provider answered; a transaction Hausbuch cannot store no longer ends here but
# becomes its own card, routing.chain_unstorable, so this repeats only for a bug in code)
WALLET_SYNC_ERROR = "wallet.sync_error"
# „Diese Blockchain liest Hausbuch noch nicht: die Adresse ist gespeichert und wird gelesen,
# sobald es das kann.“ (no services/chain/<kind>.py source is built yet; no row, like
# wallet.key_missing, and the other addresses of the run go on)
WALLET_SOURCE_UNAVAILABLE = "wallet.source_unavailable"
WALLET_UNRECONCILED = "wallet.unreconciled"  # Σ movements != the chain's balance (D186 (2))
WALLET_COINS_LEFT = "wallet.coins_left"  # a balance-only address below its linked deposits
# „Kontostand eines Tokens nicht lesbar: der Vertrag hat die Abfrage des Kontostands
# abgelehnt. Die Bewegungen sind gespeichert, aber die Adresse gilt als nicht abgeglichen.“
# (an EVM token the registry does not list whose `balanceOf` reverts or answers no number:
# that token is left out of the reconciliation, the run goes on and reads unreconciled;
# a follow-up of the EVM wiring's review, item 8)
WALLET_TOKEN_UNREADABLE = "wallet.token_unreadable"
WALLET_SYNC_DEFERRED = "wallet.sync_deferred"  # the run's budget ran out; a page note, no card
WALLET_CHANGE_CANDIDATE = "wallet.change_candidate"  # an own spend's unregistered output (D185)
# A record whose token legs cannot be read (a token balance row without an owner the sync can
# place, or a Token program call without token balances): the sync stops, never drops a leg.
WALLET_RECORD_UNREADABLE = "wallet.record_unreadable"
# A change card's answer (D185 (2), step 4): the group is no open card, or the output named is
# not one it asks about; the transaction is in no stored original of the account, so the
# address cannot be read again (a run whose only new item was the card stores none, D182 (3)).
WALLET_CHANGE_ANSWERED = "wallet.change_answered"
WALLET_ORIGINAL_MISSING = "wallet.original_missing"
GROUP_UNKNOWN = "group.unknown"  # no rule reads the transaction (D183 (3f))
GROUP_CONTRACT_CALL = "group.contract_call"  # a shape no rule reads (D183 (4))
GROUP_UNPRICED = "group.unpriced"  # a leg without the day's price (D188 (4))
GROUP_LP_UNDECIDED = "group.lp_undecided"  # a pool position, phase 8 decides (D183 (4))
# The wallet cards (phase 7 wallet screens): the group is no open card any more (answered,
# confirmed or superseded since the page was loaded); „Bestätigen“ on a group that needs an
# answer (a question, a leg not yet categorised, a group without legs); an answer that does
# not fit the group's legs (Bezahlung on a receipt, Spam on the chain's own coin).
WALLET_GROUP_DONE = "wallet.group_done"
WALLET_GROUP_NEEDS_ANSWER = "wallet.group_needs_answer"
WALLET_ANSWER_UNFIT = "wallet.answer_unfit"
# Phase 7 step 6 (D190): „Bestandsnachweis 31.12.<Jahr> erstellen“ before that day is over in
# Berlin, or for a year in which no wallet or exchange account had a confirmed movement.
HOLDINGS_EXPORT_YEAR_OPEN = "holdings_export.year_open"
HOLDINGS_EXPORT_NOTHING_HELD = "holdings_export.nothing_held"
