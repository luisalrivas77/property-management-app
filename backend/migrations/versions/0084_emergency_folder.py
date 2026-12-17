"""Build 1: Emergency Folder (Notfallordner) notes and contacts on the workspace row.

Adds two nullable text columns to `workspace`:
- `emergency_contacts`: optional free-text emergency contacts printed in section 5 of the PDF.
- `emergency_notes`: optional storage locations & hints (never PINs, passwords or seed phrases).

No table is added, so no row-level security or grant changes are needed (columns on `workspace`
are covered by its existing forced RLS policy and table grants). Changes are audited via
`workspace.emergency_folder_updated` (field names only, never the text values).

The downgrade is refused while any workspace stores emergency contacts or notes (a downgrade
never drops data); it lifts FORCE RLS for the check, since the owner has no workspace set, and
restores it.

Revision ID: 0084_emergency_folder
Revises: 0083_elster_signed_copy
Create Date: 2026-12-17
"""

from alembic import op

revision = "0084_emergency_folder"
down_revision = "0083_elster_signed_copy"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE workspace ADD COLUMN emergency_contacts text;
ALTER TABLE workspace ADD COLUMN emergency_notes text;
COMMENT ON COLUMN workspace.emergency_contacts IS
    'Notfallordner: optional emergency contacts (free text, printed in section 5 of the PDF).';
COMMENT ON COLUMN workspace.emergency_notes IS
    'Notfallordner: optional storage locations and hints (never PINs, passwords or seeds).';
"""

REFUSE_IF_DATA = f"""
DO $$
BEGIN
    ALTER TABLE workspace NO FORCE ROW LEVEL SECURITY;
    IF EXISTS (
        SELECT 1 FROM workspace
        WHERE emergency_contacts IS NOT NULL OR emergency_notes IS NOT NULL
    ) THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: a workspace holds emergency folder notes'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Clear emergency contacts and notes first; a downgrade never drops data.';
    END IF;
    ALTER TABLE workspace FORCE ROW LEVEL SECURITY;
END
$$;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    op.execute("ALTER TABLE workspace DROP COLUMN emergency_notes;")
    op.execute("ALTER TABLE workspace DROP COLUMN emergency_contacts;")
