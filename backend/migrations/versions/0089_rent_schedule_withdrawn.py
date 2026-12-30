"""Allow append-only withdrawal rows on rent_schedule (reason = 'withdrawn').

A mistaken rent row (e.g., an accidental duplicate) is withdrawn by appending a row with
reason = 'withdrawn' and supersedes_id pointing to the withdrawn row; rent_schedule stays
strictly append-only (rent_schedule_append_only trigger untouched).

Downgrade refuses while any 'withdrawn' row is stored (a downgrade never drops data).

Revision ID: 0089_rent_schedule_withdrawn
Revises: 0088_account_min_buffer
Create Date: 2026-12-30
"""

from alembic import op

revision = "0089_rent_schedule_withdrawn"
down_revision = "0088_account_min_buffer"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE rent_schedule DROP CONSTRAINT rent_schedule_reason_check;
ALTER TABLE rent_schedule ADD CONSTRAINT rent_schedule_reason_check CHECK (reason IN (
    'initial', 'staffel_step', 'index_adjustment',
    'rent_increase', 'modernisation', 'agreement', 'correction', 'withdrawn'
));
ALTER TABLE rent_schedule DROP CONSTRAINT rent_schedule_check;
ALTER TABLE rent_schedule ADD CONSTRAINT rent_schedule_check CHECK (
    (reason IN ('correction', 'withdrawn')) = (supersedes_id IS NOT NULL)
);
COMMENT ON TABLE rent_schedule IS
    'Append-only dated rent rows (Kaltmiete + NK-Vorauszahlung per month). A wrong row is '
    'superseded by a correction or withdrawn row, never edited.';
"""

REFUSE_IF_DATA = f"""
DO $$
BEGIN
    ALTER TABLE rent_schedule NO FORCE ROW LEVEL SECURITY;
    IF EXISTS (SELECT 1 FROM rent_schedule WHERE reason = 'withdrawn') THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: withdrawn rent rows are stored'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    ALTER TABLE rent_schedule FORCE ROW LEVEL SECURITY;
END
$$;
"""

DOWNGRADE = """
ALTER TABLE rent_schedule DROP CONSTRAINT rent_schedule_check;
ALTER TABLE rent_schedule ADD CONSTRAINT rent_schedule_check CHECK (
    (reason = 'correction') = (supersedes_id IS NOT NULL)
);
ALTER TABLE rent_schedule DROP CONSTRAINT rent_schedule_reason_check;
ALTER TABLE rent_schedule ADD CONSTRAINT rent_schedule_reason_check CHECK (reason IN (
    'initial', 'staffel_step', 'index_adjustment',
    'rent_increase', 'modernisation', 'agreement', 'correction'
));
COMMENT ON TABLE rent_schedule IS
    'Append-only dated rent rows (Kaltmiete + NK-Vorauszahlung per month). A wrong row is '
    'superseded by a correction row, never edited.';
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    op.execute(DOWNGRADE)
