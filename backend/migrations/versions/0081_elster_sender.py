"""Phase 12 step 3 (docs/phases/phase-12.md §10, Q-O433 (a)): who sends, and the preview kept.

Two columns, no new table:

- `workspace.elster_sender_owner_id` (Q-O433 (a), Luis 15 Dec 2026): Person A of the joint
  return is the owner who sends, the holder of the certificate it is signed with; chosen once in
  Einstellungen › ELSTER and changeable there, its own event (workspace.elster_sender_changed).
  NULL: nobody chose yet, and the service takes the owner whose certificate is stored, else the
  first owner by name (the step 2 order). A composite foreign key keeps it an owner of the same
  workspace.
- `elster_transmission.preview_file_sha256` (§10 (1)): the preview PDF ERiC printed for a
  validation, stored once as an original's file (`document_file`, content-addressed, no
  `document` row, so a preview never lists under Dokumente) and named by the validation's
  finished row; only a finished validation names one. The table stays append-only: the column is
  written with its row, never after.

The downgrade is refused while a workspace names a sender or a transmission names a preview (a
downgrade never drops data); it lifts FORCE RLS for the checks, since the owner has no
workspace set, and restores it.

Revision ID: 0081_elster_sender
Revises: 0080_maintenance
Create Date: 2026-12-15
"""

from alembic import op

revision = "0081_elster_sender"
down_revision = "0080_maintenance"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE workspace ADD COLUMN elster_sender_owner_id uuid;
ALTER TABLE workspace ADD CONSTRAINT workspace_elster_sender_fkey
    FOREIGN KEY (id, elster_sender_owner_id) REFERENCES owner (workspace_id, id);
COMMENT ON COLUMN workspace.elster_sender_owner_id IS
    'Phase 12 Q-O433 (a): Person A of the joint return, the owner who sends with their '
    'certificate; NULL: the owner whose certificate is stored, else the first by name.';

ALTER TABLE elster_transmission ADD COLUMN preview_file_sha256 bytea;
ALTER TABLE elster_transmission ADD CONSTRAINT elster_transmission_preview_fkey
    FOREIGN KEY (workspace_id, preview_file_sha256)
    REFERENCES document_file (workspace_id, sha256);
ALTER TABLE elster_transmission ADD CONSTRAINT elster_transmission_preview
    CHECK (preview_file_sha256 IS NULL OR (purpose = 'validate' AND phase = 'finished'));
COMMENT ON COLUMN elster_transmission.preview_file_sha256 IS
    'Phase 12 §10 (1): the preview PDF ERiC printed for this validation (a document_file, '
    'no document row); only a finished validation names one.';
"""

REFUSE_IF_DATA = f"""
DO $$
BEGIN
    ALTER TABLE workspace NO FORCE ROW LEVEL SECURITY;
    ALTER TABLE elster_transmission NO FORCE ROW LEVEL SECURITY;
    IF EXISTS (SELECT 1 FROM workspace WHERE elster_sender_owner_id IS NOT NULL) THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: a workspace names its ELSTER sender'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    IF EXISTS (SELECT 1 FROM elster_transmission WHERE preview_file_sha256 IS NOT NULL) THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: a validation names its preview'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    ALTER TABLE workspace FORCE ROW LEVEL SECURITY;
    ALTER TABLE elster_transmission FORCE ROW LEVEL SECURITY;
END
$$;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    op.execute("ALTER TABLE elster_transmission DROP COLUMN preview_file_sha256;")
    op.execute("ALTER TABLE workspace DROP COLUMN elster_sender_owner_id;")
