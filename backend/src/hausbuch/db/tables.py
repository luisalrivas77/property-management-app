"""SQLAlchemy Core tables for migrations 0001-0025.

The migration is the source of truth. This module mirrors its columns (name, type, nullability,
whether a server default exists) and primary keys, so services can build typed queries; it
carries no CHECKs, FKs, indexes or policies, and is never used to create a schema.
Procrastinate's procrastinate_* tables (0005) are not mirrored: they belong to the queue (D20).
tests/db/test_tables_match_migration.py reflects the migrated database and fails on any drift.

`property_` has a trailing underscore so it does not shadow the builtin.
"""

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Computed,
    Date,
    DateTime,
    Identity,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    PrimaryKeyConstraint,
    SmallInteger,
    Table,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

metadata = MetaData()

NOW = text("now()")


def _id() -> Column:
    return Column(
        "id", UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )


def _uuid(name: str, *, nullable: bool = False) -> Column:
    return Column(name, UUID(as_uuid=True), nullable=nullable)


def _workspace_id() -> Column:
    return _uuid("workspace_id")


def _text(name: str, *, nullable: bool = False, **kw) -> Column:
    return Column(name, Text, nullable=nullable, **kw)


def _money(name: str, *, nullable: bool = False, **kw) -> Column:
    return Column(name, Numeric(14, 2), nullable=nullable, **kw)


def _rate(name: str, *, nullable: bool = False) -> Column:
    return Column(name, Numeric(7, 6), nullable=nullable)


def _date(name: str, *, nullable: bool = False) -> Column:
    return Column(name, Date, nullable=nullable)


def _timestamp(name: str, *, nullable: bool = False, default: bool = True) -> Column:
    return Column(
        name, DateTime(timezone=True), nullable=nullable, server_default=NOW if default else None
    )


def _created_at() -> Column:
    return _timestamp("created_at")


def _updated_at() -> Column:
    return _timestamp("updated_at")


# --- Tenancy root ------------------------------------------------------------

workspace = Table(
    "workspace",
    metadata,
    _id(),
    _text("name"),
    _created_at(),
    # 0005 (phase 2 settings)
    Column("ai_tenant_documents", Boolean, nullable=False, server_default=text("false")),
    Column("auto_accept_llm", Boolean, nullable=False, server_default=text("false")),
    # 0019 (phase 5, D123)
    Column("reminder_emails", Boolean, nullable=False, server_default=text("false")),
    # 0025 (phase 6, D168)
    Column("ai_private_accounts", Boolean, nullable=False, server_default=text("false")),
    # 0048 (phase 9, D251)
    _text("advice_mode", server_default=text("'own_use'::text")),
    # 0075 (phase 10 §7.59 1, D666)
    _text("ai_provider", server_default=text("'anthropic'::text")),
    # 0077 (phase 12 D689): „Echte Abgabe erlauben“
    Column("elster_live", Boolean, nullable=False, server_default=text("false")),
    # 0081 (phase 12 Q-O433 (a)): Person A, the owner who sends; NULL: not chosen yet
    _uuid("elster_sender_owner_id", nullable=True),
    # 0084 (Notfallordner): optional emergency contacts and storage-location notes
    _text("emergency_contacts", nullable=True),
    _text("emergency_notes", nullable=True),
)

app_user = Table(
    "app_user",
    metadata,
    _id(),
    _workspace_id(),
    _text("email"),
    _text("display_name"),
    _created_at(),
)

owner = Table(
    "owner",
    metadata,
    _id(),
    _workspace_id(),
    _text("full_name"),
    _text("tax_id_ref", nullable=True),
    _created_at(),
    _updated_at(),
    # 0016 (phase 4 D90): appended; marginal_tax_rate dropped.
    Column("church_tax", Boolean, nullable=False, server_default=text("false")),
    _text("tax_state", nullable=True),
)

# --- Documents ---------------------------------------------------------------

document_file = Table(
    "document_file",
    metadata,
    _workspace_id(),
    Column("sha256", LargeBinary, nullable=False),
    Column("size_bytes", BigInteger, nullable=False),
    _text("media_type"),
    _text("storage_key"),
    _created_at(),
    PrimaryKeyConstraint("workspace_id", "sha256"),
)

document = Table(
    "document",
    metadata,
    _id(),
    _workspace_id(),
    Column("file_sha256", LargeBinary, nullable=False),
    _text("source"),
    _text("original_filename", nullable=True),
    _text("type", nullable=True),
    _text("subtype", nullable=True),
    _text("title", nullable=True),
    _date("document_date", nullable=True),
    Column("tax_year", SmallInteger, nullable=True),
    _timestamp("received_at"),
    _created_at(),
    _updated_at(),
    _text("depot_kind", nullable=True),  # 0027, D177: set by code from the text layer
)

document_extraction = Table(
    "document_extraction",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("document_id"),
    Column("version", Integer, nullable=False),
    _text("source"),
    Column("fields", JSONB, nullable=False),
    Column("schema_version", SmallInteger, nullable=False, server_default=text("1")),
    _created_at(),
    # 0005
    _text("kind", server_default=text("'manual'")),
    _uuid("ai_call_id", nullable=True),
)

# --- Property ----------------------------------------------------------------

property_ = Table(
    "property",
    metadata,
    _id(),
    _workspace_id(),
    _text("label"),
    _text("kind"),
    _text("street"),
    _text("house_number"),
    _text("postal_code"),
    _text("city"),
    _text("country_code", server_default=text("'DE'")),
    Column("build_year", SmallInteger, nullable=False),
    _date("notarized_on"),
    _date("purchase_date"),
    _money("purchase_price"),
    _uuid("selected_price_split_id", nullable=True),
    _date("ownership_ended_on", nullable=True),
    _created_at(),
    _updated_at(),
    # 0013, appended by ADD COLUMN: the flat's Wohnfläche (D71).
    Column("living_area_m2", Numeric(7, 2), nullable=True),
)

property_ownership = Table(
    "property_ownership",
    metadata,
    _workspace_id(),
    _uuid("property_id"),
    _uuid("owner_id"),
    Column("share_numerator", Integer, nullable=False),
    Column("share_denominator", Integer, nullable=False),
    PrimaryKeyConstraint("property_id", "owner_id"),
)

property_acquisition_cost = Table(
    "property_acquisition_cost",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("property_id"),
    _text("kind"),
    _money("amount"),
    _date("paid_on", nullable=True),
    _uuid("document_id", nullable=True),
    _text("note", nullable=True),
    _created_at(),
    _updated_at(),
)

property_price_split = Table(
    "property_price_split",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("property_id"),
    _text("source"),
    _rate("building_share"),
    _uuid("evidence_document_id", nullable=True),
    Column("inputs", JSONB, nullable=True),
    _text("note", nullable=True),
    _timestamp("recorded_at"),
)

# --- Unit --------------------------------------------------------------------

unit = Table(
    "unit",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("property_id"),
    _text("label"),
    Column("floor_area_m2", Numeric(8, 2), nullable=False),
    Column("rooms", Numeric(4, 1), nullable=True),
    Column("mea_numerator", Integer, nullable=True),
    Column("mea_denominator", Integer, nullable=True),
    _created_at(),
    _updated_at(),
)

# --- Tenant (personal data) --------------------------------------------------

tenant = Table(
    "tenant",
    metadata,
    _id(),
    _workspace_id(),
    _text("full_name", nullable=True),
    _text("email", nullable=True),
    _text("phone", nullable=True),
    _text("iban_masked", nullable=True),
    Column("iban_hmac", LargeBinary, nullable=True),
    _timestamp("erased_at", nullable=True, default=False),
    _created_at(),
    _updated_at(),
)

# Phase 10 §7.41 (a), D575 (migration 0070): a tenant's IBANs, mask + HMAC. In force while
# removed_at is null; erasure deletes the rows. tenant.iban_masked/iban_hmac are no longer read.
tenant_iban = Table(
    "tenant_iban",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("tenant_id"),
    _text("iban_masked"),
    Column("iban_hmac", LargeBinary, nullable=False),
    _timestamp("removed_at", nullable=True, default=False),
    _created_at(),
)

# Phase 10 §7.47 2 (D635, migration 0071): an account's extra (clearing) IBANs.
account_extra_iban = Table(
    "account_extra_iban",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("account_id"),
    _text("iban_masked"),
    Column("iban_hmac", LargeBinary, nullable=False),
    _uuid("transaction_id", nullable=True),
    _timestamp("removed_at", nullable=True, default=False),
    _created_at(),
)

# --- Tenancy -----------------------------------------------------------------

tenancy = Table(
    "tenancy",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("unit_id"),
    _date("signed_on", nullable=True),
    _date("start_date"),
    _date("end_date", nullable=True),
    _date("fixed_term_until", nullable=True),
    _text("rent_model"),
    _money("deposit_amount", server_default=text("0")),
    _text("deposit_form", server_default=text("'none'")),
    _text("deposit_bank", nullable=True),
    _text("deposit_iban_masked", nullable=True),
    Column("deposit_iban_hmac", LargeBinary, nullable=True),
    _date("notice_given_on", nullable=True),
    _created_at(),
    _updated_at(),
    # 0013, appended by ADD COLUMN: the rent's due day (D67) and the running-cost terms (D72).
    Column("rent_due_day", SmallInteger, nullable=False, server_default=text("3")),
    _text("operating_costs_terms", server_default=text("'prepayment'")),
)

tenancy_tenant = Table(
    "tenancy_tenant",
    metadata,
    _workspace_id(),
    _uuid("tenancy_id"),
    _uuid("tenant_id"),
    _text("role"),
    PrimaryKeyConstraint("tenancy_id", "tenant_id"),
)

rent_schedule = Table(
    "rent_schedule",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("tenancy_id"),
    _date("effective_from"),
    _money("cold_rent"),
    _money("operating_costs_prepayment", server_default=text("0")),
    _text("reason"),
    _uuid("supersedes_id", nullable=True),
    _uuid("document_id", nullable=True),
    _timestamp("recorded_at"),
)

# --- Loan --------------------------------------------------------------------

loan = Table(
    "loan",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("property_id"),
    _text("lender"),
    _text("contract_number", nullable=True),
    _money("principal"),
    _rate("nominal_rate"),
    _money("monthly_payment"),
    _date("disbursed_on"),
    _date("first_payment_on"),
    _date("fixed_until", nullable=True),
    _rate("follow_up_rate", nullable=True),
    _text("account_iban_masked", nullable=True),
    Column("account_iban_hmac", LargeBinary, nullable=True),
    _created_at(),
    _updated_at(),
    # 0010, appended by ADD COLUMN: before first_payment_on the lender charges interest only.
    Column(
        "interest_only_before_first_payment", Boolean, nullable=False, server_default=text("false")
    ),
    # 0070 (phase 10 §7.41 (a), D577): the own account the instalments leave from.
    _uuid("paying_account_id", nullable=True),
)

# --- Document links ----------------------------------------------------------

document_link = Table(
    "document_link",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("document_id"),
    _uuid("owner_id", nullable=True),
    _uuid("property_id", nullable=True),
    _uuid("unit_id", nullable=True),
    _uuid("tenant_id", nullable=True),
    _uuid("tenancy_id", nullable=True),
    _uuid("loan_id", nullable=True),
    _created_at(),
    # Phase 3 D143 (migration 0023, appended): LinkTarget.DOCUMENT, a payment proof's bill.
    _uuid("target_document_id", nullable=True),
)

# --- Event log ---------------------------------------------------------------

event = Table(
    "event",
    metadata,
    _id(),
    _workspace_id(),
    Column("seq", BigInteger, Identity(always=True), nullable=False),
    _text("type"),
    _text("entity_type"),
    _uuid("entity_id"),
    _uuid("property_id", nullable=True),
    _uuid("unit_id", nullable=True),
    _date("effective_date", nullable=True),
    _timestamp("recorded_at"),
    _text("actor_type"),
    _text("actor_id"),
    _uuid("correlation_id"),
    _uuid("corrects_event_id", nullable=True),
    Column("payload", JSONB, nullable=False, server_default=text("'{}'")),
    Column("payload_version", SmallInteger, nullable=False, server_default=text("1")),
)


# --- Auth (migration 0003; readable before sign-in only under app.auth_lookup) -----

auth_passkey = Table(
    "auth_passkey",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("user_id"),
    Column("credential_id", LargeBinary, nullable=False),
    Column("public_key", LargeBinary, nullable=False),
    Column("sign_count", BigInteger, nullable=False, server_default=text("0")),
    _uuid("aaguid", nullable=True),
    Column("transports", JSONB, nullable=True),
    Column("backup_eligible", Boolean, nullable=False),
    Column("backed_up", Boolean, nullable=False),
    _text("label"),
    _created_at(),
    _timestamp("last_used_at", nullable=True, default=False),
)

auth_session = Table(
    "auth_session",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("user_id"),
    _uuid("passkey_id", nullable=True),
    Column("token_hash", LargeBinary, nullable=False),
    _created_at(),
    _timestamp("last_seen_at"),
    _timestamp("expires_at", default=False),
    _timestamp("idle_expires_at", default=False),
    _timestamp("revoked_at", nullable=True, default=False),
)

auth_invite = Table(
    "auth_invite",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("user_id"),
    Column("token_hash", LargeBinary, nullable=False),
    _text("purpose", server_default=text("'enrollment'")),
    _uuid("created_by", nullable=True),
    _created_at(),
    _timestamp("expires_at", default=False),
    _timestamp("used_at", nullable=True, default=False),
)


# --- Phase 2: AI calls and proposals (0005) ----------------------------------

ai_call = Table(
    "ai_call",
    metadata,
    _id(),
    _workspace_id(),
    _text("job"),
    _uuid("document_id", nullable=True),
    _uuid("transaction_id", nullable=True),
    _text("model"),
    _text("prompt_version"),
    _text("inference_geo", nullable=True),
    Column("input_sha256", LargeBinary, nullable=False),
    Column("input_tokens", Integer, nullable=True),
    Column("output_tokens", Integer, nullable=True),
    Column("cache_read_tokens", Integer, nullable=True),
    _text("stop_reason", nullable=True),
    Column("output", JSONB, nullable=True),
    _text("raw_text", nullable=True),
    _text("error_code", nullable=True),
    Column("duration_ms", Integer, nullable=True),
    _created_at(),
)

proposal = Table(
    "proposal",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("document_id"),
    _text("kind", nullable=True),
    _text("status", server_default=text("'queued'")),
    _text("error_code", nullable=True),
    _uuid("extraction_id", nullable=True),
    _uuid("ai_call_id", nullable=True),
    _text("target_mode", server_default=text("'create'")),
    Column("contains_tenant_data", Boolean, nullable=False, server_default=text("false")),
    Column("targets", JSONB, nullable=True),
    Column("fields", JSONB, nullable=True),
    Column("decisions", JSONB, nullable=True),
    Column("applied_entities", JSONB, nullable=True),
    _created_at(),
    _updated_at(),
    _timestamp("decided_at", nullable=True, default=False),
    _uuid("decided_by", nullable=True),
    _timestamp("scrubbed_at", nullable=True, default=False),
)


# --- Phase 2: accounts, statements, transactions (0006) ------------------------

account = Table(
    "account",
    metadata,
    _id(),
    _workspace_id(),
    _text("label"),
    _text("bank"),
    _text("iban_masked", nullable=True),  # nullable since 0025 (a depot has no IBAN)
    Column("iban_hmac", LargeBinary, nullable=True),
    _text("source", server_default=text("'upload'")),
    _money("opening_balance"),
    _date("opening_balance_on"),
    Column("is_owner_account", Boolean, nullable=False, server_default=text("false")),
    _created_at(),
    _updated_at(),
    # 0025 (phase 6, D156)
    _text("kind", server_default=text("'bank_current'")),
    _text("purpose", server_default=text("'private'")),
    _text("provider", nullable=True),
    _text("currency", server_default=text("'EUR'")),
    _text("external_ref_masked", nullable=True),
    Column("external_ref_hmac", LargeBinary, nullable=True),
    # 0026 (phase 6, D176 (4)): the IBAN a credit card is paid to, confirmed by a person
    _text("payment_iban_masked", nullable=True),
    Column("payment_iban_hmac", LargeBinary, nullable=True),
    # 0088: editable minimum operating buffer for proportional investment splits
    _money("min_buffer", server_default=text("0.00")),
)

statement_import = Table(
    "statement_import",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("account_id"),
    _uuid("document_id"),
    _text("format"),
    Column("lines_total", Integer, nullable=False, server_default=text("0")),
    Column("lines_new", Integer, nullable=False, server_default=text("0")),
    Column("lines_skipped", Integer, nullable=False, server_default=text("0")),
    _date("first_booking_on", nullable=True),
    _date("last_booking_on", nullable=True),
    _money("declared_opening", nullable=True),
    _money("declared_closing", nullable=True),
    _text("balance_source", server_default=text("'none'")),
    _money("computed_opening", nullable=True),
    _money("computed_closing", nullable=True),
    _text("status", server_default=text("'imported'")),
    _text("error_code", nullable=True),
    _uuid("ai_call_id", nullable=True),
    _created_at(),
    _updated_at(),
    # 0072 (phase 10 §7.50 3, D650): the last day of the period the file states
    _date("period_end", nullable=True),
)

transaction = Table(
    "transaction",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("account_id"),
    _uuid("import_id"),
    Column("line_hash", LargeBinary, nullable=False),
    _date("booking_date"),
    _date("value_date", nullable=True),
    _money("amount"),
    _text("currency", server_default=text("'EUR'")),
    _text("counterparty_name", nullable=True),
    _text("counterparty_iban_masked", nullable=True),
    Column("counterparty_iban_hmac", LargeBinary, nullable=True),
    _text("purpose", server_default=text("''")),
    _text("booking_text", nullable=True),
    _text("bank_reference", nullable=True),
    _text("end_to_end_ref", nullable=True),
    _text("mandate_ref", nullable=True),
    Column("raw", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("is_pending", Boolean, nullable=False, server_default=text("false")),
    _uuid("excluded_as_duplicate_of", nullable=True),
    _created_at(),
)

# Phase 6 §19 (b″), D436 (0068): the counterparty IBAN a line skipped by D433 stated, carried
# to the stored line that covers it; append-only, one per line. Read through
# services/carried_iban.py, never beside it.
carried_counterparty = Table(
    "carried_counterparty",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("transaction_id"),
    _uuid("source_import_id"),
    Column("iban_hmac", LargeBinary, nullable=False),
    _text("iban_masked"),
    _text("bic", nullable=True),
    _text("counterparty_name", nullable=True),
    _text("stated_name", nullable=True),  # D452: the skipped line's own name, for is_shared_iban
    _created_at(),
)

possible_duplicate = Table(
    "possible_duplicate",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("transaction_id"),
    _uuid("other_transaction_id"),
    _text("status", server_default=text("'open'")),
    _timestamp("decided_at", nullable=True, default=False),
    _created_at(),
)


# --- Phase 2: allocations and learned rules (0007) -----------------------------

allocation = Table(
    "allocation",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("transaction_id"),
    _money("amount"),
    _text("category"),
    _uuid("property_id", nullable=True),
    _uuid("unit_id", nullable=True),
    _uuid("tenancy_id", nullable=True),
    _uuid("loan_id", nullable=True),
    _date("service_period_start", nullable=True),
    _date("service_period_end", nullable=True),
    Column("recurring", Boolean, nullable=False, server_default=text("false")),
    _text("method"),
    Column("confidence", Numeric(4, 3), nullable=False),
    _text("status", server_default=text("'proposed'")),
    _uuid("supersedes_id", nullable=True),
    _uuid("rule_id", nullable=True),
    _uuid("ai_call_id", nullable=True),
    _uuid("document_id", nullable=True),
    _text("reasoning", nullable=True),
    _text("question", nullable=True),
    _timestamp("recorded_at"),
    _timestamp("confirmed_at", nullable=True, default=False),
    _uuid("confirmed_by", nullable=True),
)

matching_rule = Table(
    "matching_rule",
    metadata,
    _id(),
    _workspace_id(),
    Column("matcher", JSONB, nullable=False),
    _text("split_method"),
    _text("category", nullable=True),
    _uuid("property_id", nullable=True),
    _uuid("tenancy_id", nullable=True),
    _uuid("loan_id", nullable=True),
    Column("recurring", Boolean, nullable=False, server_default=text("false")),
    _uuid("created_from_allocation_id", nullable=True),
    Column("enabled", Boolean, nullable=False, server_default=text("true")),
    Column("hit_count", Integer, nullable=False, server_default=text("0")),
    _created_at(),
    _updated_at(),
    # 0011, appended by ADD COLUMN: the rule books only the latest amount of its kind (D49).
    Column("same_amount_only", Boolean, nullable=False, server_default=text("false")),
    # 0012, appended by ADD COLUMN: as_last_split's kind, a category list (D51). None is SQL
    # NULL, never a JSON null: the CHECK reads NULL as "not as_last_split".
    Column("categories", JSONB(none_as_null=True), nullable=True),
)


# --- Phase 3: the tax year (0013) --------------------------------------------
tax_input = Table(
    "tax_input",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("property_id"),
    _text("kind"),
    Column("tax_year", SmallInteger, nullable=True),
    _uuid("unit_id", nullable=True),
    _uuid("loan_id", nullable=True),
    _uuid("allocation_id", nullable=True),
    _uuid("document_id", nullable=True),
    Column("value", JSONB, nullable=False),
    _text("note", nullable=True),
    _uuid("supersedes_id", nullable=True),
    Column("withdrawn", Boolean, nullable=False, server_default=text("false")),
    _timestamp("recorded_at"),
    _uuid("recorded_by", nullable=True),
    _uuid("carried_from_id", nullable=True),  # 0018, phase 4b D110
)
tax_export = Table(
    "tax_export",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("property_id", nullable=True),  # nullable since 0018 (D104)
    Column("tax_year", SmallInteger, nullable=False),
    _text("kind"),
    _text("rule_set_version"),
    Column("form_year", SmallInteger, nullable=False),
    _text("form_status"),
    Column("draft", JSONB, nullable=False),
    Column("file_sha256", LargeBinary, nullable=False),
    Column("size_bytes", BigInteger, nullable=False),
    _created_at(),
    _uuid("created_by", nullable=True),
    _uuid("owner_id", nullable=True),  # 0018: an Anlage N sheet's owner (D104)
)

# --- Phase 4: performance (0016) ---------------------------------------------

income_input = Table(
    "income_input",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("owner_id", nullable=True),
    _text("kind"),
    Column("tax_year", SmallInteger, nullable=False),
    _uuid("document_id", nullable=True),
    Column("value", JSONB, nullable=False),
    _text("note", nullable=True),
    _uuid("supersedes_id", nullable=True),
    Column("withdrawn", Boolean, nullable=False, server_default=text("false")),
    _timestamp("recorded_at"),
    _uuid("recorded_by", nullable=True),
)
projection_scenario = Table(
    "projection_scenario",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("property_id"),
    _text("name"),
    Column("is_default", Boolean, nullable=False, server_default=text("false")),
    Column("levers", JSONB, nullable=False),
    _uuid("supersedes_id", nullable=True),
    Column("withdrawn", Boolean, nullable=False, server_default=text("false")),
    _timestamp("recorded_at"),
    _uuid("recorded_by", nullable=True),
)

# --- Phase 4b: income tax return (0018) --------------------------------------

return_input = Table(
    "return_input",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("owner_id", nullable=True),
    _text("kind"),
    Column("tax_year", SmallInteger, nullable=False),
    _uuid("document_id", nullable=True),
    Column("value", JSONB, nullable=False),
    _text("note", nullable=True),
    _uuid("supersedes_id", nullable=True),
    _uuid("carried_from_id", nullable=True),
    Column("withdrawn", Boolean, nullable=False, server_default=text("false")),
    _timestamp("recorded_at"),
    _uuid("recorded_by", nullable=True),
)
questionnaire_answer = Table(
    "questionnaire_answer",
    metadata,
    _id(),
    _workspace_id(),
    _text("question_key"),
    Column("tax_year", SmallInteger, nullable=False),
    _uuid("owner_id", nullable=True),
    _uuid("property_id", nullable=True),
    _text("answer"),
    _text("choice", nullable=True),
    _uuid("supersedes_id", nullable=True),
    _uuid("carried_from_id", nullable=True),
    Column("withdrawn", Boolean, nullable=False, server_default=text("false")),
    _timestamp("recorded_at"),
    _uuid("recorded_by", nullable=True),
)


# --- Phase 5: automation (0019) ----------------------------------------------

bank_connection = Table(
    "bank_connection",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("account_id"),
    _text("bank_code"),
    _text("fints_url"),
    _text("login_name", nullable=True),  # nullable since 0039: readable until encrypted (D196)
    _text("tan_mechanism", nullable=True),
    Column("client_data", LargeBinary, nullable=True),
    Column("client_data_mac", LargeBinary, nullable=True),
    Column("auto_sync", Boolean, nullable=False, server_default=text("false")),
    _timestamp("sca_confirmed_at", nullable=True, default=False),
    _timestamp("last_sync_at", nullable=True, default=False),
    _date("last_booking_on", nullable=True),
    _created_at(),
    _updated_at(),
    # 0024 (D154 (7))
    Column("fetch_statements", Boolean, nullable=False, server_default=text("false")),
    # 0025 (phase 6, D163)
    _text("credential_slot", server_default=text("'primary'")),
    # 0039 (phase 6, D196): the login name, AES-256-GCM (AAD = workspace id + connection id)
    Column("login_nonce", LargeBinary, nullable=True),
    Column("login_ciphertext", LargeBinary, nullable=True),
    Column("login_key_version", SmallInteger, nullable=True),
)
# 0039 (phase 6, D196): a credential slot's PIN typed in the app, AES-256-GCM.
bank_credential = Table(
    "bank_credential",
    metadata,
    _id(),
    _workspace_id(),
    _text("credential_slot"),
    Column("nonce", LargeBinary, nullable=False),
    Column("ciphertext", LargeBinary, nullable=False),
    Column("key_version", SmallInteger, nullable=False),
    _uuid("set_by", nullable=True),
    _created_at(),
    _updated_at(),
)
# Phase 6 D260 (migration 0045): a provider key or URL typed in the app, encrypted.
app_secret = Table(
    "app_secret",
    metadata,
    _id(),
    _workspace_id(),
    _text("name"),
    Column("nonce", LargeBinary, nullable=False),
    Column("ciphertext", LargeBinary, nullable=False),
    Column("key_version", SmallInteger, nullable=False),
    _uuid("set_by", nullable=True),
    _created_at(),
    _updated_at(),
)
bank_sync = Table(
    "bank_sync",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("account_id"),
    _uuid("connection_id"),
    _text("trigger"),
    _text("status", server_default=text("'queued'")),
    _date("requested_from", nullable=True),
    _date("requested_to", nullable=True),
    _uuid("import_id", nullable=True),
    Column("lines_total", Integer, nullable=True),
    Column("lines_new", Integer, nullable=True),
    _text("balance_source", nullable=True),
    Column("balance_checked", Boolean, nullable=False, server_default=text("false")),
    _text("error_code", nullable=True),
    _timestamp("started_at", nullable=True, default=False),
    _timestamp("finished_at", nullable=True, default=False),
    _uuid("created_by", nullable=True),
    _created_at(),
    _updated_at(),
)
inbound_mail = Table(
    "inbound_mail",
    metadata,
    _id(),
    _workspace_id(),
    Column("message_id_hash", LargeBinary, nullable=False),
    Column("attempt", SmallInteger, nullable=False),
    _timestamp("received_at", nullable=True, default=False),
    _text("decision"),
    _text("code", nullable=True),
    Column("attachments_total", SmallInteger, nullable=True),
    Column("attachments_accepted", SmallInteger, nullable=True),
    _timestamp("recorded_at"),
)
bank_statement = Table(
    "bank_statement",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("account_id"),
    Column("year", SmallInteger, nullable=False),
    Column("number", Integer, nullable=False),
    _uuid("document_id"),
    _uuid("sync_id"),
    _timestamp("fetched_at"),
)
inbound_mail_attachment = Table(
    "inbound_mail_attachment",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("mail_id"),
    _uuid("document_id"),
    _uuid("import_id", nullable=True),
    _timestamp("recorded_at"),
)
reminder_ack = Table(
    "reminder_ack",
    metadata,
    _id(),
    _workspace_id(),
    _text("reminder_key"),
    _text("scope_type"),
    _uuid("scope_id", nullable=True),
    _date("due_on", nullable=True),
    _text("action"),
    _date("snoozed_until", nullable=True),
    _timestamp("recorded_at"),
    _uuid("recorded_by", nullable=True),
)
notification = Table(
    "notification",
    metadata,
    _id(),
    _workspace_id(),
    _text("reminder_id"),
    Column("lead_days", SmallInteger, nullable=False),
    _text("channel"),
    _uuid("recipient_user_id"),
    _timestamp("sent_at"),
    _text("status"),
    _text("error_code", nullable=True),
    Column("attempt", SmallInteger, nullable=False),
)


# --- Phase 6 (0025): household accounts, assets, movements, prices --------------------------


def _quantity(name: str, *, nullable: bool = False) -> Column:
    # numeric(38,18) since 0042 (phase 7 §15.1 item 9): an 18-decimal coin's units to the unit
    return Column(name, Numeric(38, 18), nullable=nullable)


account_ownership = Table(
    "account_ownership",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("account_id"),
    _uuid("owner_id"),
    Column("share_numerator", Integer, nullable=False),
    Column("share_denominator", Integer, nullable=False),
    _text("reason", nullable=True),
    _date("effective_from"),
    _uuid("superseded_by", nullable=True),
    _created_at(),
)
asset = Table(
    "asset",
    metadata,
    _id(),
    _workspace_id(),
    _text("kind"),
    _text("symbol", nullable=True),
    _text("isin", nullable=True),
    _text("name"),
    _text("currency", server_default=text("'EUR'")),
    _text("coingecko_id", nullable=True),
    _text("kraken_pair", nullable=True),
    Column("decimals", Integer, nullable=False, server_default=text("8")),
    _created_at(),
    _updated_at(),
    # 0041 (phase 7 D180, D187): a chain asset's identity, its price twin and the spam flag
    _text("chain", nullable=True),
    _text("contract_address", nullable=True),
    _uuid("priced_as_asset_id", nullable=True),
    Column("spam", Boolean, nullable=False, server_default=text("false")),
)
movement_import = Table(
    "movement_import",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("account_id"),
    _uuid("document_id"),
    _text("format"),
    Column("rows_total", Integer, nullable=False, server_default=text("0")),
    Column("rows_new", Integer, nullable=False, server_default=text("0")),
    Column("rows_skipped", Integer, nullable=False, server_default=text("0")),
    _timestamp("first_at", nullable=True, default=False),
    _timestamp("last_at", nullable=True, default=False),
    _text("status", server_default=text("'imported'")),
    _text("error_code", nullable=True),
    _created_at(),
    _updated_at(),
)
asset_movement = Table(
    "asset_movement",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("account_id"),
    _uuid("asset_id"),
    _text("kind"),
    _quantity("quantity"),
    _money("eur_amount", nullable=True),
    _money("fee_eur", nullable=True),
    _quantity("fee_quantity", nullable=True),
    _money("tax_withheld_eur", nullable=True),
    _timestamp("occurred_at", default=False),
    _text("external_ref", nullable=True),
    _text("network", nullable=True),
    _text("tx_hash", nullable=True),
    _text("movement_hash", nullable=True),
    _text("source"),
    _uuid("document_id", nullable=True),
    _uuid("transaction_id", nullable=True),
    _text("status", server_default=text("'proposed'")),
    _uuid("superseded_by", nullable=True),
    _created_at(),
    _text("note", nullable=True),  # 0030: a balance_correction's reason (D178 amended)
    # 0041 (phase 7 D182 (2), D183 (1)): a chain movement's group, own address and index
    _uuid("group_id", nullable=True),
    _uuid("address_id", nullable=True),
    _text("index", nullable=True),  # a reserved word: quoted in hand-written SQL ("index")
    # 0046 (phase 7 D261): the one external address a plain send paid, HMAC and masked only
    Column("counterparty_hmac", LargeBinary, nullable=True),
    _text("counterparty_masked", nullable=True),
)
holding_statement = Table(
    "holding_statement",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("account_id"),
    _uuid("asset_id"),
    _date("as_of"),
    _quantity("declared_units"),
    _money("declared_value_eur", nullable=True),
    _text("source"),
    _uuid("document_id", nullable=True),
    _uuid("import_id", nullable=True),
    Column("reconciled", Boolean, nullable=True),
    _quantity("difference_units", nullable=True),
    _created_at(),
    _uuid("superseded_by", nullable=True),  # 0027: a report read again with other figures
)
transfer_link = Table(
    "transfer_link",
    metadata,
    _id(),
    _workspace_id(),
    _text("kind"),
    _uuid("out_transaction_id", nullable=True),
    _uuid("out_movement_id", nullable=True),
    _uuid("in_transaction_id", nullable=True),
    _uuid("in_movement_id", nullable=True),
    _text("matched_by"),
    _uuid("superseded_by", nullable=True),
    _created_at(),
)
price = Table(
    "price",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("asset_id"),
    _date("on"),  # a reserved word: quoted in hand-written SQL ("on")
    Column("price_eur", Numeric(20, 8), nullable=False),
    _text("source"),
    _timestamp("fetched_at"),
    _uuid("document_id", nullable=True),
    Column("raw", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    _created_at(),
)
valuation_snapshot = Table(
    "valuation_snapshot",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("account_id", nullable=True),  # 0040: exactly one of account, property, loan
    _uuid("asset_id", nullable=True),
    _date("as_of"),
    _quantity("units", nullable=True),
    Column("price_eur", Numeric(20, 8), nullable=True),
    _text("price_source", nullable=True),
    _money("value_eur"),
    _uuid("net_worth_run_id"),
    _created_at(),
    _uuid("property_id", nullable=True),
    _uuid("loan_id", nullable=True),
)


# --- Phase 7 (0041): wallets, chain syncs, movement groups, holdings exports ----------------

wallet_address = Table(
    "wallet_address",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("account_id"),
    _text("chain"),
    _text("address"),
    _text("address_masked"),
    Column("address_hmac", LargeBinary, nullable=False),
    _text("label", nullable=True),
    _text("kind", server_default=text("'receive'")),
    _uuid("discovered_from", nullable=True),
    Column("active", Boolean, nullable=False, server_default=text("true")),
    _created_at(),
)
# 0046 (phase 7 D261): what a person's link taught about an exchange, ended once
exchange_deposit_address = Table(
    "exchange_deposit_address",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("account_id"),
    _text("chain"),
    Column("address_hmac", LargeBinary, nullable=False),
    _text("address_masked"),
    _uuid("learned_from"),
    _uuid("set_by", nullable=True),
    _created_at(),
    _timestamp("ended_at", default=False, nullable=True),
    _uuid("ended_by", nullable=True),
)
exchange_withdrawal_pair = Table(
    "exchange_withdrawal_pair",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("account_id"),
    _uuid("address_id"),
    _uuid("learned_from"),
    _uuid("set_by", nullable=True),
    _created_at(),
    _timestamp("ended_at", default=False, nullable=True),
    _uuid("ended_by", nullable=True),
)
movement_group = Table(
    "movement_group",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("account_id"),
    # Null together on an exchange trade's group (kind swap, migration 0043).
    _text("chain", nullable=True),
    _text("tx_hash", nullable=True),
    _timestamp("occurred_at", default=False),
    _text("kind"),
    _text("decoder", nullable=True),
    _text("status", server_default=text("'proposed'")),
    _text("question", nullable=True),
    _uuid("superseded_by", nullable=True),
    _created_at(),
)
wallet_sync = Table(
    "wallet_sync",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("account_id"),
    _uuid("address_id"),
    _timestamp("started_at"),
    _timestamp("finished_at", nullable=True, default=False),
    _text("status", server_default=text("'running'")),
    _text("source_host"),
    _text("cursor_before", nullable=True),
    _text("cursor_after", nullable=True),
    Column("block", BigInteger, nullable=True),
    Column("oldest_slot_reached", BigInteger, nullable=True),
    Column("txs_seen", Integer, nullable=False, server_default=text("0")),
    Column("movements_new", Integer, nullable=False, server_default=text("0")),
    Column("balances", JSONB, nullable=True),
    Column("reconciled", Boolean, nullable=True),
    Column("difference", JSONB, nullable=True),
    _text("error_code", nullable=True),
    _uuid("import_id", nullable=True),
    _uuid("document_id", nullable=True),
    _created_at(),
)
chain_decoder = Table(
    "chain_decoder",
    metadata,
    _id(),
    _workspace_id(),
    _text("chain"),
    _text("program"),
    _text("method", nullable=True),
    _text("kind"),
    _uuid("created_from_group_id", nullable=True),
    _uuid("superseded_by", nullable=True),
    _created_at(),
)
chain_pair = Table(
    "chain_pair",
    metadata,
    _id(),
    _workspace_id(),
    _text("kind"),
    _text("from_chain"),
    _uuid("from_asset_id"),
    _text("to_chain"),
    _uuid("to_asset_id"),
    Column("max_fee_share", Numeric(5, 4), nullable=True),
    _uuid("created_from_group_id", nullable=True),
    _uuid("superseded_by", nullable=True),
    _created_at(),
)
holdings_export = Table(
    "holdings_export",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("account_id"),
    _date("as_of"),
    Column("pdf_sha256", LargeBinary, nullable=False),
    Column("csv_sha256", LargeBinary, nullable=False),
    Column("statement", JSONB, nullable=False),
    _created_at(),
    _uuid("created_by", nullable=True),
)

# --- Phase 9: the household's key figures and plan (0048) -----------------------------------

household_scenario = Table(
    "household_scenario",
    metadata,
    _id(),
    _workspace_id(),
    _text("name"),
    Column("is_default", Boolean, nullable=False, server_default=text("false")),
    Column("levers", JSONB, nullable=False),
    _uuid("supersedes_id", nullable=True),
    Column("withdrawn", Boolean, nullable=False, server_default=text("false")),
    _uuid("created_by", nullable=True),
    _created_at(),
)
health_snapshot = Table(
    "health_snapshot",
    metadata,
    _id(),
    _workspace_id(),
    _date("month_end"),
    _uuid("net_worth_run_id"),
    Column("figures", JSONB, nullable=False),
    _text("rule_version"),
    _uuid("created_by", nullable=True),
    _created_at(),
)
plan_explanation = Table(
    "plan_explanation",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("scenario_id", nullable=True),
    _text("advice_mode"),
    _text("status"),
    _text("reason", nullable=True),
    Column("facts", JSONB, nullable=False),
    Column("labels", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("facts_sha256", LargeBinary, nullable=False),
    Column("paragraphs", JSONB, nullable=False),
    Column("violations", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column(
        "ai_call_ids",
        ARRAY(UUID(as_uuid=True)),
        nullable=False,
        server_default=text("'{}'::uuid[]"),
    ),
    _text("prompt_version", nullable=True),
    _text("validator_version"),
    _text("lexicon_version"),
    _text("vocabulary_version"),
    _uuid("created_by", nullable=True),
    _created_at(),
)

# Phase 10 §7.4 (migration 0050): moved at the commit of every write to the workspace.
workspace_data_version = Table(
    "workspace_data_version",
    metadata,
    Column("workspace_id", UUID(as_uuid=True), primary_key=True),
    Column("version", BigInteger, nullable=False),
)

# Phase 10 §7.4 (migration 0050): one row per transaction and workspace written, deleted by
# the version bump at COMMIT; empty outside a transaction. Never read by the app.
workspace_data_version_pending = Table(
    "workspace_data_version_pending",
    metadata,
    _id(),
    _workspace_id(),
)

# Phase 10 §7.23 (f) (migration 0062): each table's writes per workspace, moved at the commit;
# the event log also per type (`event:<type>`). Read by services.plan_inputs' stamp (raw SQL).
workspace_table_version = Table(
    "workspace_table_version",
    metadata,
    Column("workspace_id", UUID(as_uuid=True), primary_key=True),
    Column("table_name", Text, primary_key=True),
    Column("version", BigInteger, nullable=False),
)

# Phase 10 §7.23 (f) (migration 0062): one row per transaction, workspace and table written,
# deleted by the bump at COMMIT; empty outside a transaction. Never read by the app.
workspace_table_version_pending = Table(
    "workspace_table_version_pending",
    metadata,
    _id(),
    _workspace_id(),
    Column("table_name", Text, nullable=False),
)

# Phase 10 wave 3 §7.9 (f) (migration 0056): a person's answer on a payment (one_off,
# regular) or a recurring series (hidden, shown); append-only, the newest per target counts.
spending_mark = Table(
    "spending_mark",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("allocation_id", nullable=True),
    _text("series_key", nullable=True),
    _text("series_interval", nullable=True),
    _text("answer"),
    _uuid("created_by", nullable=True),
    _created_at(),
    # Phase 10 §7.35 (a), D457 (migration 0069): a payee answer's amount when it covers the
    # payments of one amount only (what was paid, positive); None: every payment to the payee
    _money("series_amount", nullable=True),
)

# Phase 10 §7.11 (c) 3, D310 amended (migration 0057): Kenneth French's annual Developed market
# return per download and year, as published (percent, USD); insert-only, the newest download
# per series counts; never committed to the repository.
reference_return = Table(
    "reference_return",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("download_id"),
    _text("series"),
    Column("year", SmallInteger, nullable=False),
    Column("market_excess_pct", Numeric(9, 4), nullable=False),
    Column("risk_free_pct", Numeric(9, 4), nullable=False),
    _text("currency"),
    _text("source"),
    _text("url"),
    _text("series_key"),
    _date("read_on"),
    _text("licence"),
    _text("attribution"),
    Column("repo_allowed", Boolean, nullable=False, server_default=text("false")),
    Column("commercial_use", Boolean, nullable=False, server_default=text("false")),
    _timestamp("fetched_at"),
)

# Phase 10 §7.13 (e) 3 (migration 0058): the language each member last used, for the warm of
# the kept answers; outside the data version (no marks), no event.
member_locale = Table(
    "member_locale",
    metadata,
    Column("workspace_id", UUID(as_uuid=True), primary_key=True),
    Column("user_id", UUID(as_uuid=True), primary_key=True),
    _text("locale"),
    _timestamp("updated_at"),
)

# Phase 10 §7.59 4, D668 (migration 0073): how the workspace's model calls are going, for the bar
# „KI ist aus“; one row per workspace, replaced in place on every call's outcome.
ai_health = Table(
    "ai_health",
    metadata,
    Column("workspace_id", UUID(as_uuid=True), primary_key=True),
    _timestamp("last_success_at", nullable=True, default=False),
    _timestamp("last_failure_at", nullable=True, default=False),
    _text("failure_reason", nullable=True),
    Column("failures_in_row", Integer, nullable=False, server_default=text("0")),
    _timestamp("failing_since", nullable=True, default=False),
    _timestamp("updated_at"),
)

# Phase 10 §7.18 (c), D331 (migration 0061): „Behalten“, a person's keep or release of a proposed
# cut on a category or a series (payee key and interval); append-only, the newest per target
# counts.
budget_keep = Table(
    "budget_keep",
    metadata,
    _id(),
    _workspace_id(),
    _text("category", nullable=True),
    _text("series_key", nullable=True),
    _text("series_interval", nullable=True),
    _text("answer"),
    _uuid("created_by", nullable=True),
    _created_at(),
)

# Phase 10 §7.18 (e), D333 (migration 0061): the AI's kind of one household payment with its
# confidence, reason and ai_call; append-only, the newest per allocation counts.
spending_judgement = Table(
    "spending_judgement",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("allocation_id"),
    _text("kind"),
    _text("interval", nullable=True),
    Column("confidence", Numeric(3, 2), nullable=False),
    _text("reason"),
    _uuid("ai_call_id"),
    _created_at(),
)

# Phase 10 §7.55 3, D660 (migration 0074): a payee group's name (key: the joined payee key of
# D652), a person's or the AI's; append-only, the newest person row counts, else the newest AI
# row.
payee_name = Table(
    "payee_name",
    metadata,
    _id(),
    _workspace_id(),
    _text("key"),
    _text("name"),
    _text("source"),
    _uuid("set_by", nullable=True),
    _uuid("ai_call_id", nullable=True),
    _timestamp("set_at"),
)

# Phase 11 §9, D678 (migration 0076): a deduction candidate and the decisions on it, append-only
# (the row nothing supersedes is current); and the model's scan marks (D684).
deduction_candidate = Table(
    "deduction_candidate",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("candidate_key"),
    Column("tax_year", SmallInteger, nullable=False),
    _text("deduction_key"),
    _uuid("allocation_id", nullable=True),
    _uuid("transaction_id", nullable=True),
    _uuid("document_id", nullable=True),
    _text("item_key", nullable=True),
    _text("group_key", nullable=True),
    _text("found_by"),
    _text("catalogue_version"),
    Column("reason", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    _text("status"),
    _text("dismiss_reason", nullable=True),
    _money("dismissed_amount", nullable=True),
    _uuid("return_input_id", nullable=True),
    _uuid("tax_input_id", nullable=True),
    _uuid("supersedes_id", nullable=True),
    _timestamp("recorded_at"),
    _uuid("recorded_by", nullable=True),
)
deduction_scan = Table(
    "deduction_scan",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("transaction_id", nullable=True),
    _uuid("document_id", nullable=True),
    _text("catalogue_version"),
    _timestamp("scanned_at"),
    # Phase 11 step 3 review (migration 0078, D684 amended): read or unreadable
    _text("outcome", server_default=text("'read'::text")),
)

deduction_scan_attempt = Table(
    "deduction_scan_attempt",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("transaction_id"),
    _text("catalogue_version"),
    _text("reason"),
    _uuid("ai_call_id", nullable=True),
    _timestamp("attempted_at"),
)

# --- Phase 12: filing through ERiC (migration 0077, docs/phases/phase-12.md §8) ----------

# D690, D691: an owner's certificate file, encrypted; its PIN is never stored.
elster_certificate = Table(
    "elster_certificate",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("owner_id"),
    Column("nonce", LargeBinary, nullable=False),
    Column("ciphertext", LargeBinary, nullable=False),
    Column("key_version", SmallInteger, nullable=False),
    _date("valid_until"),
    _text("holder_kind"),
    _timestamp("uploaded_at"),
    _uuid("uploaded_by", nullable=True),
)
# D692: identity data per subject, encrypted; append-only.
filer_identity = Table(
    "filer_identity",
    metadata,
    _id(),
    _workspace_id(),
    _text("subject"),
    _uuid("owner_id", nullable=True),
    _uuid("child_input_id", nullable=True),
    Column("nonce", LargeBinary, nullable=False),
    Column("ciphertext", LargeBinary, nullable=False),
    Column("key_version", SmallInteger, nullable=False),
    _text("source"),
    _uuid("document_id", nullable=True),
    _uuid("supersedes_id", nullable=True),
    _timestamp("recorded_at"),
    _uuid("recorded_by", nullable=True),
)
# D695, D704: every call to ELSTER, started and finished; append-only.
elster_transmission = Table(
    "elster_transmission",
    metadata,
    _id(),
    _workspace_id(),
    Column("tax_year", SmallInteger, nullable=False),
    _text("purpose"),
    _text("phase"),
    _uuid("follows_id", nullable=True),
    _text("follows_link", nullable=True),
    _text("xml_sha256", nullable=True),
    _text("outcome", nullable=True),
    Column("eric_code", Integer, nullable=True),
    _text("server_code", nullable=True),
    _text("transfer_ticket", nullable=True),
    Column("messages", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    _uuid("xml_document_id", nullable=True),
    _uuid("receipt_document_id", nullable=True),
    _uuid("answer_document_id", nullable=True),
    _text("eric_version"),
    Column("test_mark", Boolean, nullable=False),
    _uuid("owner_id", nullable=True),
    _timestamp("recorded_at"),
    _uuid("recorded_by", nullable=True),
    # generated: what may follow this row (started | unknown | closed)
    Column(
        "link",
        Text,
        Computed(
            "CASE WHEN phase = 'started' THEN 'started' "
            "WHEN phase = 'finished' AND outcome = 'unknown' THEN 'unknown' ELSE 'closed' END",
            persisted=True,
        ),
        nullable=False,
    ),
    # 0081 (§10 (1)): the preview PDF of a finished validation (a document_file)
    Column("preview_file_sha256", LargeBinary, nullable=True),
    # 0082 (§11): whose certificates a permission, unlock, revoke or fetch call is about
    _uuid("data_owner_id", nullable=True),
)
# 0082 (§11, D698): each reading of an application to fetch an owner's certificates.
elster_permission = Table(
    "elster_permission",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("data_owner_id"),
    _uuid("fetcher_owner_id"),
    _text("antrag_id", nullable=True),
    _text("status"),
    _text("route", nullable=True),
    _date("approve_by", nullable=True),
    _uuid("transmission_id"),
    _timestamp("recorded_at"),
    _uuid("recorded_by", nullable=True),
)
# 0082 (§11, D698): each certificate a fetch brought; append-only.
elster_beleg = Table(
    "elster_beleg",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("owner_id"),
    Column("tax_year", SmallInteger, nullable=False),
    _text("beleg_type"),
    _text("elster_id"),
    _text("schema_version", nullable=True),
    _uuid("document_id"),
    _uuid("transmission_id"),
    Column("fields", JSONB(none_as_null=True), nullable=True),
    _timestamp("recorded_at"),
)
# 0082 (§11): a person's act on a fetched certificate; append-only.
elster_beleg_decision = Table(
    "elster_beleg_decision",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("beleg_id"),
    _text("decision"),
    _uuid("return_input_id", nullable=True),
    _uuid("filer_identity_id", nullable=True),
    _timestamp("recorded_at"),
    _uuid("recorded_by"),
)
# D694, D697, D700: confirmations of one XML and the claims given up; append-only.
elster_confirmation = Table(
    "elster_confirmation",
    metadata,
    _id(),
    _workspace_id(),
    Column("tax_year", SmallInteger, nullable=False),
    _text("xml_sha256", nullable=True),
    _text("role"),
    _text("waiver_key", nullable=True),
    _text("note", nullable=True),
    _timestamp("recorded_at"),
    _uuid("recorded_by"),
    # 0083 (§10 (3), Q-O416): uploaded signed Freizeichnungsdokument scan (role = signed_copy)
    _uuid("document_id", nullable=True),
)

# Build 2 (migration 0085): Deutsche Bundesbank MFI mortgage-rate monthly series per workspace.
mortgage_rate_series = Table(
    "mortgage_rate_series",
    metadata,
    _id(),
    _workspace_id(),
    _text("series_key"),
    _text("bundesbank_key"),
    _text("period"),
    Column("rate", Numeric(8, 6), nullable=False),
    Column("provisional", Boolean, nullable=False, server_default=text("false")),
    _text("source_updated_at", nullable=True),
    _timestamp("fetched_at"),
)

# Migration 0086: Native Web Push notifications (RFC 8291/8292).
push_subscription = Table(
    "push_subscription",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("user_id"),
    _text("endpoint"),
    _text("p256dh"),
    _text("auth"),
    _text("device_label", server_default=text("''")),
    _timestamp("created_at"),
    _timestamp("last_used_at", nullable=True, default=False),
    _timestamp("revoked_at", nullable=True, default=False),
)
push_preference = Table(
    "push_preference",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("user_id"),
    Column("show_amounts", Boolean, nullable=False, server_default=text("false")),
    Column("quiet_hours_enabled", Boolean, nullable=False, server_default=text("true")),
    Column("quiet_start_hour", SmallInteger, nullable=False, server_default=text("22")),
    Column("quiet_end_hour", SmallInteger, nullable=False, server_default=text("7")),
    Column("enabled_categories", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    _timestamp("updated_at"),
)
push_delivery = Table(
    "push_delivery",
    metadata,
    _id(),
    _workspace_id(),
    _uuid("user_id"),
    _text("category"),
    _text("dedup_key"),
    _text("title_private"),
    _text("body_private"),
    _text("title_amounts"),
    _text("body_amounts"),
    _text("url"),
    _text("status"),
    _timestamp("deliver_after", default=False),
    Column("attempts", SmallInteger, nullable=False, server_default=text("0")),
    _text("last_error", nullable=True),
    _timestamp("created_at"),
    _timestamp("sent_at", nullable=True, default=False),
)
