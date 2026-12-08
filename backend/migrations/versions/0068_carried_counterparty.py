"""Phase 6 §19 (b″), D436: the counterparty IBAN a skipped line states, carried to its twin.

Spec: docs/phases/phase-6.md §19 (b″) (8 Dec 2026, Luis's go). DKB's PDF prints no counterparty
IBAN; a CSV or sync line of the same day and amount is skipped as the same booking (D433), and
its IBAN was lost with it. `carried_counterparty` keeps it against the stored line that covers
it: one row per line at most (UNIQUE (workspace_id, transaction_id), so a line keeps its first
carried IBAN), the IBAN as the transaction stores one (mask + HMAC, never the plaintext), the BIC
and the name where the covering line lacks them, the name the skipped line stated (always, D452:
what tells whether the IBAN is shared by two payees), and the import whose skipped line stated it.
The transaction row is not changed (it keeps what its own file stated, and its line_hash).

Append-only (the app role gets SELECT and INSERT; triggers refuse UPDATE, DELETE and TRUNCATE),
forced row-level security on `workspace_id`, and both data-version marks a workspace table
carries: 0050's `mark_data_version_*` and 0062's `mark_table_version_*`
(tests/db/test_data_version.py checks both), so a carry moves the versions of the kept reads
that scan it. The first table created since 0062, so both mark sets are written here.

The downgrade is refused while a row exists (a downgrade never drops data, as 0061); it lifts
FORCE RLS for the check, since the owner has no workspace set, and restores it.

Revision ID: 0068_carried_counterparty
Revises: 0067_dkb_pdf
Create Date: 2026-12-08
"""

from alembic import op

revision = "0068_carried_counterparty"
down_revision = "0067_dkb_pdf"
branch_labels = None
depends_on = None

APP_ROLE = "hausbuch_app"
TABLE = "carried_counterparty"

DDL = r"""
CREATE TABLE carried_counterparty (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id       uuid NOT NULL REFERENCES workspace (id),
    transaction_id     uuid NOT NULL,
    source_import_id   uuid NOT NULL,
    iban_hmac          bytea NOT NULL CHECK (octet_length(iban_hmac) = 32),
    iban_masked        text NOT NULL CHECK (char_length(iban_masked) BETWEEN 1 AND 64),
    bic                text CHECK (char_length(bic) BETWEEN 1 AND 11),
    counterparty_name  text CHECK (char_length(counterparty_name) BETWEEN 1 AND 500),
    -- D452: the name the skipped line stated, on every carry: what is_shared_iban compares.
    stated_name        text CHECK (char_length(stated_name) BETWEEN 1 AND 500),
    created_at         timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, id),
    UNIQUE (workspace_id, transaction_id),
    FOREIGN KEY (workspace_id, transaction_id) REFERENCES transaction (workspace_id, id),
    FOREIGN KEY (workspace_id, source_import_id) REFERENCES statement_import (workspace_id, id)
);
-- The readers' filter by IBAN (services/carried_iban.py: has_iban, iban_in).
CREATE INDEX carried_counterparty_iban ON carried_counterparty (workspace_id, iban_hmac);
COMMENT ON TABLE carried_counterparty IS
    'Phase 6 §19 (b″), D436: the counterparty IBAN (mask + HMAC), BIC and name a line skipped '
    'by D433 stated, carried to the stored line that covers it; append-only, one per line.';

CREATE TRIGGER carried_counterparty_append_only BEFORE UPDATE OR DELETE ON carried_counterparty
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TRIGGER carried_counterparty_no_truncate BEFORE TRUNCATE ON carried_counterparty
    FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation();

ALTER TABLE carried_counterparty ENABLE ROW LEVEL SECURITY;
ALTER TABLE carried_counterparty FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON carried_counterparty
    USING (workspace_id = current_workspace_id())
    WITH CHECK (workspace_id = current_workspace_id());

-- As 0050 creates them on every workspace table.
CREATE TRIGGER mark_data_version_insert AFTER INSERT ON carried_counterparty FOR EACH ROW
    WHEN (data_version_queue_first(NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();
CREATE TRIGGER mark_data_version_update AFTER UPDATE ON carried_counterparty FOR EACH ROW
    WHEN (data_version_queue_first(OLD.workspace_id, NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();
CREATE TRIGGER mark_data_version_delete AFTER DELETE ON carried_counterparty FOR EACH ROW
    WHEN (data_version_queue_first(OLD.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();

-- As 0062 creates them beside 0050's.
CREATE TRIGGER mark_table_version_insert AFTER INSERT ON carried_counterparty FOR EACH ROW
    WHEN (table_version_queue_first('carried_counterparty', NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_table_version();
CREATE TRIGGER mark_table_version_update AFTER UPDATE ON carried_counterparty FOR EACH ROW
    WHEN (table_version_queue_first('carried_counterparty', OLD.workspace_id, NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_table_version();
CREATE TRIGGER mark_table_version_delete AFTER DELETE ON carried_counterparty FOR EACH ROW
    WHEN (table_version_queue_first('carried_counterparty', OLD.workspace_id))
    EXECUTE FUNCTION mark_workspace_table_version();
"""

GRANTS = f"""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
        GRANT SELECT, INSERT ON {TABLE} TO {APP_ROLE};
    ELSE
        RAISE NOTICE 'role {APP_ROLE} does not exist; skipping grants';
    END IF;
END
$$;
"""

REFUSE_IF_DATA = f"""
DO $$
BEGIN
    ALTER TABLE {TABLE} NO FORCE ROW LEVEL SECURITY;
    IF EXISTS (SELECT 1 FROM {TABLE}) THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: a carried counterparty IBAN exists'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY;
END
$$;
"""


def upgrade() -> None:
    op.execute(DDL)
    op.execute(GRANTS)


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    op.execute(f"DROP TABLE {TABLE};")
