"""Phase 12 §10 (3), Q-O416, frame 43: record the signed Freizeichnungsdokument scan.

After a real joint return is sent, the app offers ERiC's Freizeichnungsdokument for both
owners to sign and keep; uploading the signed scan closes the post-send to-do.

Widens `elster_confirmation` (append-only, forced RLS):
- adds `document_id uuid` referencing `document (workspace_id, id)`
- widens `role` to include `'signed_copy'`
- requires `(role = 'signed_copy') = (document_id IS NOT NULL)` alongside the existing
  waiver and `xml_sha256` constraints.

Downgrade refuses while any `signed_copy` row is stored (a downgrade never drops data).

Revision ID: 0083_elster_signed_copy
Revises: 0082_elster_belege
Create Date: 2026-12-16
"""

from alembic import op

revision = "0083_elster_signed_copy"
down_revision = "0082_elster_belege"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE elster_confirmation ADD COLUMN document_id uuid;
ALTER TABLE elster_confirmation ADD CONSTRAINT elster_confirmation_document_fkey
    FOREIGN KEY (workspace_id, document_id) REFERENCES document (workspace_id, id);
ALTER TABLE elster_confirmation DROP CONSTRAINT elster_confirmation_role_check;
ALTER TABLE elster_confirmation ADD CONSTRAINT elster_confirmation_role_check
    CHECK (role IN ('sender', 'other_owner', 'waiver', 'signed_copy'));
ALTER TABLE elster_confirmation DROP CONSTRAINT elster_confirmation_role;
ALTER TABLE elster_confirmation ADD CONSTRAINT elster_confirmation_role CHECK (
    (role = 'waiver') = (waiver_key IS NOT NULL)
    AND (role = 'signed_copy') = (document_id IS NOT NULL)
    AND (role = 'waiver' OR xml_sha256 IS NOT NULL)
);
COMMENT ON COLUMN elster_confirmation.document_id IS
    'Phase 12 §10 (3), Q-O416: the uploaded signed Freizeichnungsdokument scan '
    '(document subtype tax_return_copy); set exactly when role = signed_copy.';
"""

REFUSE_IF_DATA = f"""
DO $$
BEGIN
    ALTER TABLE elster_confirmation NO FORCE ROW LEVEL SECURITY;
    IF EXISTS (SELECT 1 FROM elster_confirmation WHERE role = 'signed_copy') THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: signed copies are stored'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    ALTER TABLE elster_confirmation FORCE ROW LEVEL SECURITY;
END
$$;
"""

DOWNGRADE = """
ALTER TABLE elster_confirmation DROP CONSTRAINT elster_confirmation_role;
ALTER TABLE elster_confirmation ADD CONSTRAINT elster_confirmation_role CHECK (
    (role = 'waiver') = (waiver_key IS NOT NULL)
    AND (role = 'waiver' OR xml_sha256 IS NOT NULL)
);
ALTER TABLE elster_confirmation DROP CONSTRAINT elster_confirmation_role_check;
ALTER TABLE elster_confirmation ADD CONSTRAINT elster_confirmation_role_check
    CHECK (role IN ('sender', 'other_owner', 'waiver'));
ALTER TABLE elster_confirmation DROP COLUMN document_id;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    op.execute(DOWNGRADE)
