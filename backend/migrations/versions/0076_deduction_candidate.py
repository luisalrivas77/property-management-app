"""Phase 11 §9 (D678): deduction candidates and their decisions, and the model's scan marks.

Spec: docs/phases/phase-11.md §9 (14 Dec 2026, Luis's go).

`deduction_candidate` holds one row per found candidate and one superseding row per decision
on it: `open` (found; the model's flags, step 3), `confirmed` (it became a fact: the
return_input or tax_input row), `linked` (it is a fact that was already there), `dismissed`
(with a coded reason; `dismissed_amount` for a D293 group, so it returns only with the part
above). The current row of a candidate is the one nothing supersedes. A candidate is named by
its stable `candidate_key` (a uuid5 of its year, kind and subject, rules.tax.deductions):
code finds a candidate on every read and stores nothing until a person decides it, so the key
is what ties a decision to the candidate found again on the next read. One root row per key
(a partial unique index), and a row supersedes only a row of its own candidate.

The subject, exactly one by CHECK:
- a bank line: `transaction_id` with `allocation_id`, the allocation it was decided on. The
  key is built from the transaction, because a re-booking supersedes the allocation and books
  a new one (allocation status superseded): a dismissal must survive a re-booking. (Spec §9
  names `allocation_id` only; the transaction column is this migration's addition, phase-11.md
  as-built note.)
- a document, with `item_key` for one class of an own-home statement (D681);
- a group (`group_key`): a D293 group and payee of the year, a telecom year sum, an insurer's
  premiums of the year (spec §9 names only the first; the other two are summed candidates
  that have no single line).

Append-only with the grants of `return_input` (0018): SELECT and INSERT for the app role; the
trigger refuses UPDATE and TRUNCATE, and a DELETE unless it is a foreign key's cascade
(`forbid_mutation_unless_cascade`, new here): a candidate's rows are layers of its document,
so „Dokument löschen“ (phase 2 D193) takes them with it (§9), while a direct DELETE stays
refused. A cascade runs inside the referential action's trigger, so pg_trigger_depth() is
above 1 there and exactly 1 for a statement's own row trigger.

`deduction_scan` marks which line or document the model has looked at for which catalogue
version (D684): a processing marker, not history; one per subject and version. A line is
marked by its transaction, not its allocation, so a re-booked line (a new allocation) is not
sent to the model a second time (review of 14 Dec 2026). SELECT and INSERT for the app role;
a document's marks go with the document.

Both tables have forced row-level security on `workspace_id` and both data-version mark sets
(0050's and 0062's). `document.subtype` gains `own_home_costs_statement` (D681), and
`event.entity_type` gains `deduction` (deduction.found, .confirmed, .linked, .dismissed,
.reopened).

The downgrade is refused while either table holds a row, a document is of the new subtype or
an event is about a deduction (a downgrade never drops data); it lifts FORCE RLS for the
checks, since the owner has no workspace set, and restores it.

Revision ID: 0076_deduction_candidate
Revises: 0075_workspace_ai_provider
Create Date: 2026-12-14
"""

from alembic import op

revision = "0076_deduction_candidate"
down_revision = "0075_workspace_ai_provider"
branch_labels = None
depends_on = None

APP_ROLE = "hausbuch_app"
TABLES = ("deduction_candidate", "deduction_scan")

OLD_SUBTYPES = (
    "purchase_contract",
    "price_split_evidence",
    "appraisal",
    "loan_contract",
    "lease",
    "handover_protocol",
    "deposit_record",
    "cost_basis_evidence",
    "grundsteuerbescheid",
    "einkommensteuerbescheid",
    "land_register_extract",
    "declaration_of_division",
    "land_charge_deed",
    "energy_certificate",
    "building_records",
    "insurance_policy",
    "management_contract",
    "service_contract",
    "weg_minutes",
    "weg_invitation",
    "special_levy",
    "repayment_schedule",
    "loan_terms_change",
    "loan_statement",
    "financing_invoice",
    "lease_amendment",
    "rent_increase",
    "termination_notice",
    "tenant_self_disclosure",
    "landlord_confirmation",
    "operating_costs_statement",
    "tenant_correspondence",
    "utility_bill",
    "quote",
    "chimney_sweep_notice",
    "payment_proof",
    "prepayment_notice",
    "tax_return_copy",
    "donation_receipt",
    "childcare_invoice",
    "household_services_invoice",
    "insurance_contribution_certificate",
    "pension_contribution_certificate",
    "benefit_notice",
    "child_benefit_notice",
    "employment_contract",
    "employer_certificate",
    "work_expense_invoice",
    "depot_statement",
    "depot_report",
    "trade_confirmation",
    "capital_income_tax_certificate",
    "exchange_export",
    "distribution_note",
    "securities_transfer",
    "chain_sync",
)
NEW_SUBTYPE = "own_home_costs_statement"
OLD_ENTITY_TYPES = (
    "owner",
    "property",
    "unit",
    "tenant",
    "tenancy",
    "loan",
    "document",
    "user",
    "proposal",
    "account",
    "statement",
    "transaction",
    "rule",
    "workspace",
    "asset",
    "movement",
    "transfer",
    "wallet",
    "wallet_address",
    "movement_group",
    "household_scenario",
    "health",
    "plan",
    "household",
)
NEW_ENTITY_TYPE = "deduction"


def _sql_list(names: tuple[str, ...]) -> str:
    return ", ".join(f"'{n}'" for n in names)


DDL = r"""
CREATE FUNCTION forbid_mutation_unless_cascade() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    -- A foreign key's ON DELETE CASCADE runs in the referential action's trigger, so the row
    -- trigger it fires sits deeper than 1; a statement's own DELETE fires it at depth 1.
    IF TG_OP = 'DELETE' AND pg_trigger_depth() > 1 THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION '% on % is not allowed: rows are append-only', TG_OP, TG_TABLE_NAME
        USING ERRCODE = 'restrict_violation',
              HINT = 'Record a correction as a new row instead.';
END
$$;
COMMENT ON FUNCTION forbid_mutation_unless_cascade() IS
    'Phase 11 (0076): forbid_mutation, except a DELETE cascaded by a foreign key (the rows go '
    'with the document they are layers of, phase 2 D193).';

CREATE TABLE deduction_candidate (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id       uuid NOT NULL REFERENCES workspace (id),
    candidate_key      uuid NOT NULL,
    tax_year           smallint NOT NULL CHECK (tax_year >= 2000),
    deduction_key      text NOT NULL CHECK (deduction_key ~ '^[a-z][a-z0-9_]{1,40}$'),
    allocation_id      uuid,
    transaction_id     uuid,
    document_id        uuid,
    item_key           text CHECK (char_length(item_key) BETWEEN 1 AND 40),
    group_key          text CHECK (char_length(group_key) BETWEEN 1 AND 300),
    found_by           text NOT NULL CHECK (found_by IN ('rule', 'model')),
    catalogue_version  text NOT NULL CHECK (char_length(catalogue_version) BETWEEN 1 AND 40),
    reason             jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(reason) = 'object'),
    status             text NOT NULL
        CHECK (status IN ('open', 'confirmed', 'linked', 'dismissed')),
    dismiss_reason     text
        CHECK (dismiss_reason IN ('private', 'reimbursed', 'already_claimed', 'not_ours', 'other')),
    dismissed_amount   numeric(14, 2) CHECK (dismissed_amount >= 0),
    return_input_id    uuid,
    tax_input_id       uuid,
    supersedes_id      uuid UNIQUE,
    recorded_at        timestamptz NOT NULL DEFAULT now(),
    recorded_by        uuid,
    UNIQUE (workspace_id, id),
    UNIQUE (workspace_id, candidate_key, id),
    FOREIGN KEY (workspace_id, allocation_id) REFERENCES allocation (workspace_id, id),
    FOREIGN KEY (workspace_id, transaction_id) REFERENCES transaction (workspace_id, id),
    FOREIGN KEY (workspace_id, document_id) REFERENCES document (workspace_id, id)
        ON DELETE CASCADE,
    FOREIGN KEY (workspace_id, return_input_id) REFERENCES return_input (workspace_id, id),
    FOREIGN KEY (workspace_id, tax_input_id) REFERENCES tax_input (workspace_id, id),
    FOREIGN KEY (workspace_id, recorded_by) REFERENCES app_user (workspace_id, id),
    -- A decision supersedes a row of its own candidate.
    FOREIGN KEY (workspace_id, candidate_key, supersedes_id)
        REFERENCES deduction_candidate (workspace_id, candidate_key, id) ON DELETE CASCADE,
    CHECK (supersedes_id IS NULL OR supersedes_id <> id),
    -- Exactly one subject: a bank line, a document (a statement's class), or a group.
    CONSTRAINT deduction_candidate_one_subject CHECK (
        (transaction_id IS NOT NULL AND allocation_id IS NOT NULL
            AND document_id IS NULL AND item_key IS NULL AND group_key IS NULL)
        OR (document_id IS NOT NULL
            AND transaction_id IS NULL AND allocation_id IS NULL AND group_key IS NULL)
        OR (group_key IS NOT NULL
            AND transaction_id IS NULL AND allocation_id IS NULL
            AND document_id IS NULL AND item_key IS NULL)
    ),
    -- A dismissal names its reason, and only a dismissal carries a reason or an amount.
    CONSTRAINT deduction_candidate_dismissal CHECK (
        (status = 'dismissed') = (dismiss_reason IS NOT NULL)
        AND (dismissed_amount IS NULL OR status = 'dismissed')
    ),
    -- A confirmed or linked candidate names exactly one fact; the others none.
    CONSTRAINT deduction_candidate_fact CHECK (
        CASE WHEN status IN ('confirmed', 'linked')
            THEN (return_input_id IS NULL) <> (tax_input_id IS NULL)
            ELSE return_input_id IS NULL AND tax_input_id IS NULL
        END
    )
);
CREATE UNIQUE INDEX deduction_candidate_one_root
    ON deduction_candidate (workspace_id, candidate_key) WHERE supersedes_id IS NULL;
CREATE INDEX deduction_candidate_year ON deduction_candidate (workspace_id, tax_year);
CREATE INDEX deduction_candidate_document ON deduction_candidate (workspace_id, document_id)
    WHERE document_id IS NOT NULL;
COMMENT ON TABLE deduction_candidate IS
    'Phase 11 §9, D678: a deduction candidate and the decisions on it (open, confirmed, '
    'linked, dismissed); append-only, the row nothing supersedes is current.';

CREATE TRIGGER deduction_candidate_append_only BEFORE UPDATE OR DELETE ON deduction_candidate
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation_unless_cascade();
CREATE TRIGGER deduction_candidate_no_truncate BEFORE TRUNCATE ON deduction_candidate
    FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation();

CREATE TABLE deduction_scan (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id       uuid NOT NULL REFERENCES workspace (id),
    transaction_id     uuid,
    document_id        uuid,
    catalogue_version  text NOT NULL CHECK (char_length(catalogue_version) BETWEEN 1 AND 40),
    scanned_at         timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, id),
    UNIQUE (workspace_id, transaction_id, catalogue_version),
    UNIQUE (workspace_id, document_id, catalogue_version),
    FOREIGN KEY (workspace_id, transaction_id) REFERENCES "transaction" (workspace_id, id),
    FOREIGN KEY (workspace_id, document_id) REFERENCES document (workspace_id, id)
        ON DELETE CASCADE,
    CONSTRAINT deduction_scan_one_subject CHECK ((transaction_id IS NULL) <> (document_id IS NULL))
);
COMMENT ON TABLE deduction_scan IS
    'Phase 11 §9, D684: the lines and documents the model has looked at for a catalogue '
    'version; a processing marker, not history.';
"""


def _rls_and_marks(table: str) -> str:
    return f"""
ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
ALTER TABLE {table} FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON {table}
    USING (workspace_id = current_workspace_id())
    WITH CHECK (workspace_id = current_workspace_id());

-- As 0050 creates them on every workspace table.
CREATE TRIGGER mark_data_version_insert AFTER INSERT ON {table} FOR EACH ROW
    WHEN (data_version_queue_first(NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();
CREATE TRIGGER mark_data_version_update AFTER UPDATE ON {table} FOR EACH ROW
    WHEN (data_version_queue_first(OLD.workspace_id, NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();
CREATE TRIGGER mark_data_version_delete AFTER DELETE ON {table} FOR EACH ROW
    WHEN (data_version_queue_first(OLD.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();

-- As 0062 creates them beside 0050's.
CREATE TRIGGER mark_table_version_insert AFTER INSERT ON {table} FOR EACH ROW
    WHEN (table_version_queue_first('{table}', NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_table_version();
CREATE TRIGGER mark_table_version_update AFTER UPDATE ON {table} FOR EACH ROW
    WHEN (table_version_queue_first('{table}', OLD.workspace_id, NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_table_version();
CREATE TRIGGER mark_table_version_delete AFTER DELETE ON {table} FOR EACH ROW
    WHEN (table_version_queue_first('{table}', OLD.workspace_id))
    EXECUTE FUNCTION mark_workspace_table_version();
"""


GRANTS = f"""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
        GRANT SELECT, INSERT ON {", ".join(TABLES)} TO {APP_ROLE};
    ELSE
        RAISE NOTICE 'role {APP_ROLE} does not exist; skipping grants';
    END IF;
END
$$;
"""


def _set_value_list(table: str, column: str, names: tuple[str, ...]) -> None:
    """Replace a column's value-list CHECK, named <table>_<column>_check (no IF EXISTS)."""
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {table}_{column}_check")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {table}_{column}_check"
        f" CHECK ({column} IN ({_sql_list(names)}))"
    )


def _refuse(condition: str, what: str) -> str:
    return f"""
    IF EXISTS ({condition}) THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: {what}'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;"""


_GUARDED = (*TABLES, "document", "event")
REFUSE_IF_DATA = f"""
DO $$
BEGIN
    {" ".join(f"ALTER TABLE {t} NO FORCE ROW LEVEL SECURITY;" for t in _GUARDED)}
    {_refuse("SELECT 1 FROM deduction_candidate", "a deduction candidate exists")}
    {_refuse("SELECT 1 FROM deduction_scan", "a deduction scan mark exists")}
    {_refuse(f"SELECT 1 FROM document WHERE subtype = '{NEW_SUBTYPE}'", "a document is an own-home statement")}
    {_refuse(f"SELECT 1 FROM event WHERE entity_type = '{NEW_ENTITY_TYPE}'", "an event is about a deduction")}
    {" ".join(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY;" for t in _GUARDED)}
END
$$;
"""  # noqa: E501


def upgrade() -> None:
    op.execute(DDL)
    for table in TABLES:
        op.execute(_rls_and_marks(table))
    op.execute(GRANTS)
    _set_value_list("document", "subtype", (*OLD_SUBTYPES, NEW_SUBTYPE))
    _set_value_list("event", "entity_type", (*OLD_ENTITY_TYPES, NEW_ENTITY_TYPE))


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    _set_value_list("event", "entity_type", OLD_ENTITY_TYPES)
    _set_value_list("document", "subtype", OLD_SUBTYPES)
    op.execute("DROP TABLE deduction_scan;")
    op.execute("DROP TABLE deduction_candidate;")
    op.execute("DROP FUNCTION forbid_mutation_unless_cascade();")
