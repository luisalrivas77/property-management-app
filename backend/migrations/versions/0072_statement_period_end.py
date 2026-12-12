"""Phase 10 §7.50 3 (D650; amends phase 9 D231 (a)): a card statement's stated period end.

Spec: docs/phases/phase-10.md §7.50 3 (12 Dec 2026, Luis: „Build all 3“).

`statement_import.period_end` holds the last day of the period the file states („Zeitraum:
01.11.2026 - 30.11.2026“ on the card statement, services.bank.card_pdf), NULL when the file
states none (every other format for now). A reconciled import balances from its opening to its
closing over that whole period, so coverage (services.health `_covered_to`) reads it as covered
to the period end, not only to its last booking. The imports stored before 0072 are filled once
from their stored originals by the worker job `fill_statement_periods`
(`hausbuch fill-statement-periods`).

No CHECK against the booking days: the import stores what the file states, and coverage reads
a period end before the last booking as none. No table is added, so no row-level security,
data-version mark or grant changes (a column is covered by the table's grants and row
triggers).

The downgrade is refused while an import holds a period end (a downgrade never drops data). It
lifts FORCE RLS for the check, since the owner has no workspace set, and restores it.

Revision ID: 0072_statement_period_end
Revises: 0071_account_extra_iban
Create Date: 2026-12-12
"""

from alembic import op

revision = "0072_statement_period_end"
down_revision = "0071_account_extra_iban"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE statement_import ADD COLUMN period_end date;
COMMENT ON COLUMN statement_import.period_end IS
    'Phase 10 §7.50 3, D650: the last day of the period the file states (a card statement''s '
    '„Zeitraum“); NULL when it states none.';
"""

REFUSE_IF_DATA = f"""
DO $$
BEGIN
    ALTER TABLE statement_import NO FORCE ROW LEVEL SECURITY;
    IF EXISTS (SELECT 1 FROM statement_import WHERE period_end IS NOT NULL) THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: an import holds a period end'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    ALTER TABLE statement_import FORCE ROW LEVEL SECURITY;
END
$$;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    op.execute("ALTER TABLE statement_import DROP COLUMN period_end;")
