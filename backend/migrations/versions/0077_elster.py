"""Phase 12 §8: filing the return through ERiC: the certificate, the identity data, the
transmission log and the confirmations.

Spec: docs/phases/phase-12.md §8, D690–D704 (step 0, 14 Dec 2026). No code writes these
tables yet: the runner (step 1), the builder (step 2) and the screens (step 3) come later.

`elster_certificate` (D690, D691): one owner's ELSTER certificate file (.pfx), AES-256-GCM
like `bank_credential` (D196): the file's bytes plus the 16-byte tag, under a key derived
from the session key; AAD = workspace id + owner id. Its PIN is typed at each send and never
stored. One per owner, replaced by an upload and removed by a delete: a secret, not history
(SELECT, INSERT, UPDATE, DELETE for the app role, as `bank_credential`).

`filer_identity` (D692): the identity data a return needs (identification numbers, birth
dates, names, the household's address, tax number and IBAN, a child's Familienkasse), as one
encrypted JSON object per subject (owner, household, child; schemas.elster.*Identity).
Append-only: a change is a new row that supersedes the current one (`supersedes_id`, one
root per subject by a partial unique index; a row supersedes only a row of its own subject,
by three composite foreign keys). A child is named by the first `return_input` row of its
`child` chain (code follows `supersedes_id` and `carried_from_id` back to it), so the name
survives a correction and the next year's carried row. `source` says whether a person typed
it or it came from ELSTER's master data (`elster_stammdaten`, D698), then with the fetched
document; that document cannot be deleted while the row names it (no cascade).

`elster_transmission` (D695, D704): every call to ELSTER as a `started` row written before
the call and a `finished` row after it that names it (`follows_id`, one follower per row). A
follower carries its started row's workspace, purpose, tax year, test mark, XML hash and owner
(composite foreign keys). A started row nothing follows, or a finished row with outcome
`unknown`, is an unknown outcome: never retried. A person answers it from Mein ELSTER once,
as an `answered` row following it (`ok`: arrived, `not_arrived`), with `recorded_by` set and
no ERiC code, server code or ticket; no other row can be followed (the generated `link`).
`messages` holds ERiC's and the server's messages as field id, rule code and ELSTER's text,
never a value. The XML sent, the receipt PDF and the server's answer are documents (no
cascade: they are the proof of the filing). One accepted send per year is the service's rule,
not the table's: a correction later is another send through preview and confirmation.

`elster_confirmation` (D694, D697, D700): the sender's and the other owner's confirmation of
one XML (by its SHA-256), and the claims a person gave up for the year (`waiver`, with its
key, D700 as amended by D703). Append-only.

`workspace.elster_live` (D689): „Echte Abgabe erlauben“, off by default; its own event
(workspace.elster_live_changed), not one of WorkspaceSetting's, so the general settings route
does not offer it before step 5.

All four tables have forced row-level security on `workspace_id` and both data-version mark
sets (0050's and 0062's). `document.subtype` gains `elster_beleg` (a certificate fetched
by the Belegabruf, D698) and `event.entity_type` gains `elster`.

The downgrade is refused while any table holds a row, a workspace allows real filing, a
document is a fetched certificate or an event is about ELSTER (a downgrade never drops data);
it lifts FORCE RLS for the checks, since the owner has no workspace set, and restores it.

Revision ID: 0077_elster
Revises: 0076_deduction_candidate
Create Date: 2026-12-14
"""

from alembic import op

revision = "0077_elster"
down_revision = "0076_deduction_candidate"
branch_labels = None
depends_on = None

APP_ROLE = "hausbuch_app"
SECRET_TABLES = ("elster_certificate",)
APPEND_ONLY = ("filer_identity", "elster_transmission", "elster_confirmation")
TABLES = (*SECRET_TABLES, *APPEND_ONLY)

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
    "own_home_costs_statement",
)
NEW_SUBTYPE = "elster_beleg"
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
    "deduction",
)
NEW_ENTITY_TYPE = "elster"


def _sql_list(names: tuple[str, ...]) -> str:
    return ", ".join(f"'{n}'" for n in names)


PURPOSES = (
    "validate",
    "test_send",
    "send",
    "permission",
    "unlock",
    "permission_list",
    "revoke",
    "fetch",
)
SIGNED = tuple(p for p in PURPOSES if p != "validate")
WAIVER_KEYS = ("extraordinary", "riester", "maintenance", "job_move")

DDL = rf"""
CREATE TABLE elster_certificate (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id  uuid NOT NULL REFERENCES workspace (id),
    owner_id      uuid NOT NULL,
    nonce         bytea NOT NULL CHECK (octet_length(nonce) = 12),
    -- AES-GCM: the .pfx file's bytes plus the 16-byte tag; a soft certificate is a few KB.
    ciphertext    bytea NOT NULL CHECK (octet_length(ciphertext) BETWEEN 17 AND 65536),
    key_version   smallint NOT NULL CHECK (key_version >= 1),
    valid_until   date NOT NULL,
    holder_kind   text NOT NULL
        CHECK (holder_kind IN ('personal_idnr', 'personal_tax_number', 'organisation')),
    uploaded_at   timestamptz NOT NULL DEFAULT now(),
    uploaded_by   uuid,
    UNIQUE (workspace_id, id),
    UNIQUE (workspace_id, owner_id),
    FOREIGN KEY (workspace_id, owner_id) REFERENCES owner (workspace_id, id),
    FOREIGN KEY (workspace_id, uploaded_by) REFERENCES app_user (workspace_id, id)
);
COMMENT ON TABLE elster_certificate IS
    'Phase 12 D690, D691: an owner''s ELSTER certificate file, AES-256-GCM under a key derived '
    'from the session key (never stored here); AAD = workspace id + owner id. Its PIN is never '
    'stored. Replaced in place and deleted by a person: a secret, not history.';

CREATE TABLE filer_identity (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id    uuid NOT NULL REFERENCES workspace (id),
    subject         text NOT NULL CHECK (subject IN ('owner', 'household', 'child')),
    owner_id        uuid,
    child_input_id  uuid,
    nonce           bytea NOT NULL CHECK (octet_length(nonce) = 12),
    ciphertext      bytea NOT NULL CHECK (octet_length(ciphertext) BETWEEN 17 AND 16384),
    key_version     smallint NOT NULL CHECK (key_version >= 1),
    source          text NOT NULL CHECK (source IN ('typed', 'elster_stammdaten')),
    document_id     uuid,
    supersedes_id   uuid UNIQUE,
    recorded_at     timestamptz NOT NULL DEFAULT now(),
    recorded_by     uuid,
    UNIQUE (workspace_id, id),
    UNIQUE (workspace_id, subject, id),
    UNIQUE (workspace_id, owner_id, id),
    UNIQUE (workspace_id, child_input_id, id),
    FOREIGN KEY (workspace_id, owner_id) REFERENCES owner (workspace_id, id),
    FOREIGN KEY (workspace_id, child_input_id) REFERENCES return_input (workspace_id, id),
    FOREIGN KEY (workspace_id, document_id) REFERENCES document (workspace_id, id),
    FOREIGN KEY (workspace_id, recorded_by) REFERENCES app_user (workspace_id, id),
    -- A row supersedes only a row of its own subject (MATCH SIMPLE: a NULL owner or child
    -- skips that key, the subject's key always applies).
    FOREIGN KEY (workspace_id, subject, supersedes_id)
        REFERENCES filer_identity (workspace_id, subject, id),
    FOREIGN KEY (workspace_id, owner_id, supersedes_id)
        REFERENCES filer_identity (workspace_id, owner_id, id),
    FOREIGN KEY (workspace_id, child_input_id, supersedes_id)
        REFERENCES filer_identity (workspace_id, child_input_id, id),
    CHECK (supersedes_id IS NULL OR supersedes_id <> id),
    CONSTRAINT filer_identity_subject CHECK (
        CASE subject
            WHEN 'owner' THEN owner_id IS NOT NULL AND child_input_id IS NULL
            WHEN 'household' THEN owner_id IS NULL AND child_input_id IS NULL
            ELSE owner_id IS NULL AND child_input_id IS NOT NULL
        END
    ),
    -- Master data fetched from ELSTER names the document it came in.
    CONSTRAINT filer_identity_source
        CHECK ((source = 'elster_stammdaten') = (document_id IS NOT NULL))
);
CREATE UNIQUE INDEX filer_identity_one_root ON filer_identity (
    workspace_id, subject,
    COALESCE(owner_id, child_input_id, '00000000-0000-0000-0000-000000000000'::uuid)
) WHERE supersedes_id IS NULL;
COMMENT ON TABLE filer_identity IS
    'Phase 12 D692: the identity data of an owner, the household or a child, AES-256-GCM '
    '(AAD = workspace id + subject + its id); append-only, the row nothing supersedes is current.';

CREATE TRIGGER filer_identity_append_only BEFORE UPDATE OR DELETE ON filer_identity
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TRIGGER filer_identity_no_truncate BEFORE TRUNCATE ON filer_identity
    FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation();

CREATE TABLE elster_transmission (
    id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id         uuid NOT NULL REFERENCES workspace (id),
    tax_year             smallint NOT NULL CHECK (tax_year >= 2000),
    purpose              text NOT NULL CHECK (purpose IN ({_sql_list(PURPOSES)})),
    phase                text NOT NULL CHECK (phase IN ('started', 'finished', 'answered')),
    follows_id           uuid UNIQUE,
    -- What the row it follows must be: a started call, or a finished one whose outcome is
    -- unknown (only a person's answer follows that one).
    follows_link         text CHECK (follows_link IN ('started', 'unknown')),
    xml_sha256           text CHECK (xml_sha256 ~ '^[0-9a-f]{{64}}$'),
    outcome              text
        CHECK (outcome IN ('ok', 'rejected', 'failed', 'unknown', 'not_arrived')),
    eric_code            integer,
    server_code          text CHECK (char_length(server_code) BETWEEN 1 AND 40),
    transfer_ticket      text CHECK (char_length(transfer_ticket) BETWEEN 1 AND 100),
    messages             jsonb NOT NULL DEFAULT '[]'::jsonb
        CHECK (jsonb_typeof(messages) = 'array'),
    xml_document_id      uuid,
    receipt_document_id  uuid,
    answer_document_id   uuid,
    eric_version         text NOT NULL CHECK (eric_version ~ '^[0-9]+(\.[0-9]+){{3}}$'),
    test_mark            boolean NOT NULL,
    owner_id             uuid,
    recorded_at          timestamptz NOT NULL DEFAULT now(),
    recorded_by          uuid,
    -- What a row can be followed by: a started call by its finished row or a person's
    -- answer, a finished call of unknown outcome by a person's answer, any other row by none.
    link                 text NOT NULL GENERATED ALWAYS AS (
        CASE
            WHEN phase = 'started' THEN 'started'
            WHEN phase = 'finished' AND outcome = 'unknown' THEN 'unknown'
            ELSE 'closed'
        END
    ) STORED,
    UNIQUE (workspace_id, id),
    UNIQUE (workspace_id, purpose, tax_year, test_mark, id, link),
    UNIQUE (workspace_id, id, xml_sha256),
    UNIQUE (workspace_id, id, owner_id),
    -- A follower is of its started call's workspace, purpose, year and test mark, has its
    -- XML hash and its owner (a purpose fixes whether either is set, so a NULL on both sides
    -- is the only way past the last two keys).
    FOREIGN KEY (workspace_id, purpose, tax_year, test_mark, follows_id, follows_link)
        REFERENCES elster_transmission (workspace_id, purpose, tax_year, test_mark, id, link),
    FOREIGN KEY (workspace_id, follows_id, xml_sha256)
        REFERENCES elster_transmission (workspace_id, id, xml_sha256),
    FOREIGN KEY (workspace_id, follows_id, owner_id)
        REFERENCES elster_transmission (workspace_id, id, owner_id),
    FOREIGN KEY (workspace_id, xml_document_id) REFERENCES document (workspace_id, id),
    FOREIGN KEY (workspace_id, receipt_document_id) REFERENCES document (workspace_id, id),
    FOREIGN KEY (workspace_id, answer_document_id) REFERENCES document (workspace_id, id),
    FOREIGN KEY (workspace_id, owner_id) REFERENCES owner (workspace_id, id),
    FOREIGN KEY (workspace_id, recorded_by) REFERENCES app_user (workspace_id, id),
    CHECK (follows_id IS NULL OR follows_id <> id),
    -- started: before the call, nothing of its result. finished: the runner's result after
    -- the call, following its started row; an ERiC code unless the outcome is unknown, and a
    -- transfer ticket on a send that went through. answered: a person's answer to an unknown
    -- outcome from Mein ELSTER (arrived or not), recorded by that person, no ERiC result.
    CONSTRAINT elster_transmission_phase CHECK (
        CASE phase
            WHEN 'started' THEN
                follows_id IS NULL AND follows_link IS NULL AND outcome IS NULL
                AND eric_code IS NULL AND server_code IS NULL AND transfer_ticket IS NULL
                AND receipt_document_id IS NULL AND answer_document_id IS NULL
            WHEN 'finished' THEN
                follows_id IS NOT NULL AND follows_link = 'started'
                AND outcome IN ('ok', 'rejected', 'failed', 'unknown')
                AND (outcome = 'unknown') = (eric_code IS NULL)
                AND (outcome = 'ok' OR transfer_ticket IS NULL)
                AND (outcome <> 'ok' OR purpose NOT IN ('test_send', 'send')
                     OR transfer_ticket IS NOT NULL)
            ELSE
                follows_id IS NOT NULL AND follows_link IN ('started', 'unknown')
                AND outcome IN ('ok', 'not_arrived') AND recorded_by IS NOT NULL
                AND eric_code IS NULL AND server_code IS NULL AND transfer_ticket IS NULL
                AND receipt_document_id IS NULL AND answer_document_id IS NULL
                AND purpose IN ('test_send', 'send')
        END
    ),
    -- A call under a certificate names its owner; a validation runs without one.
    CONSTRAINT elster_transmission_owner CHECK (
        (purpose IN ({_sql_list(SIGNED)})) = (owner_id IS NOT NULL)
    ),
    -- A return's call, and only a return's, names the hash of its XML; a test send carries
    -- the test mark, a real send never.
    CONSTRAINT elster_transmission_return CHECK (
        (purpose IN ('validate', 'test_send', 'send')) = (xml_sha256 IS NOT NULL)
        AND (purpose <> 'send' OR NOT test_mark)
        AND (purpose <> 'test_send' OR test_mark)
    )
);
CREATE INDEX elster_transmission_year ON elster_transmission (workspace_id, tax_year);
COMMENT ON TABLE elster_transmission IS
    'Phase 12 D695, D704: every call to ELSTER, a started row before and a finished row after; '
    'append-only. A started row nothing follows, or a finished one of outcome unknown, is an '
    'unknown outcome, never retried; a person answers it once (phase answered).';

CREATE TRIGGER elster_transmission_append_only BEFORE UPDATE OR DELETE ON elster_transmission
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TRIGGER elster_transmission_no_truncate BEFORE TRUNCATE ON elster_transmission
    FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation();

CREATE TABLE elster_confirmation (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id  uuid NOT NULL REFERENCES workspace (id),
    tax_year      smallint NOT NULL CHECK (tax_year >= 2000),
    xml_sha256    text CHECK (xml_sha256 ~ '^[0-9a-f]{{64}}$'),
    role          text NOT NULL CHECK (role IN ('sender', 'other_owner', 'waiver')),
    waiver_key    text CHECK (waiver_key IN ({_sql_list(WAIVER_KEYS)})),
    note          text CHECK (char_length(note) BETWEEN 1 AND 500),
    recorded_at   timestamptz NOT NULL DEFAULT now(),
    -- A confirmation or a waiver is a person's act.
    recorded_by   uuid NOT NULL,
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, recorded_by) REFERENCES app_user (workspace_id, id),
    -- A waiver names its key; a confirmation names the XML it confirms.
    CONSTRAINT elster_confirmation_role CHECK (
        (role = 'waiver') = (waiver_key IS NOT NULL)
        AND (role = 'waiver' OR xml_sha256 IS NOT NULL)
    )
);
CREATE INDEX elster_confirmation_year ON elster_confirmation (workspace_id, tax_year);
COMMENT ON TABLE elster_confirmation IS
    'Phase 12 D694, D697, D700: the confirmations of one XML by its hash and the claims given '
    'up for a year; append-only.';

CREATE TRIGGER elster_confirmation_append_only BEFORE UPDATE OR DELETE ON elster_confirmation
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TRIGGER elster_confirmation_no_truncate BEFORE TRUNCATE ON elster_confirmation
    FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation();

ALTER TABLE workspace ADD COLUMN elster_live boolean NOT NULL DEFAULT false;
COMMENT ON COLUMN workspace.elster_live IS
    'Phase 12 D689: „Echte Abgabe erlauben“; off by default, a real send refused while off.';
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
        GRANT SELECT, INSERT, UPDATE, DELETE ON {", ".join(SECRET_TABLES)} TO {APP_ROLE};
        GRANT SELECT, INSERT ON {", ".join(APPEND_ONLY)} TO {APP_ROLE};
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


_GUARDED = (*TABLES, "workspace", "document", "event")  # all forced: lift FORCE to see rows
REFUSE_IF_DATA = f"""
DO $$
BEGIN
    {" ".join(f"ALTER TABLE {t} NO FORCE ROW LEVEL SECURITY;" for t in _GUARDED)}
    {" ".join(_refuse(f"SELECT 1 FROM {t}", f"{t} holds a row") for t in TABLES)}
    {_refuse("SELECT 1 FROM workspace WHERE elster_live", "a workspace allows real filing")}
    {_refuse(f"SELECT 1 FROM document WHERE subtype = '{NEW_SUBTYPE}'", "a document was fetched from ELSTER")}
    {_refuse(f"SELECT 1 FROM event WHERE entity_type = '{NEW_ENTITY_TYPE}'", "an event is about ELSTER")}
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
    op.execute("ALTER TABLE workspace DROP COLUMN elster_live;")
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE {table};")
