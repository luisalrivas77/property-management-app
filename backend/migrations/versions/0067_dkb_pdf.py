"""Phase 6 §19 (D431): DKB's PDF Kontoauszug read by code as a statement import.

Spec: docs/phases/phase-6.md §19 (b), D431–D433 (7 Dec 2026). DKB's PDF statement of a current
account is read from its text layer (services/bank/dkb_pdf.py) and imported like DKB's CSV, so
statement_import.format gains `dkb_pdf`. The CHECK (statement_import_format_check, as 0027 left
it) is replaced whole, keeping every value it holds. Nothing else changes: the lines are
ordinary transaction rows.

The downgrade is refused while a `dkb_pdf` import exists (the 0025 guard): the old CHECK would
refuse it, and a downgrade never drops data. It lifts FORCE RLS for the check, since the owner
has no workspace set.

Revision ID: 0067_dkb_pdf
Revises: 0066_series_answers
Create Date: 2026-12-07
"""

from alembic import op

revision = "0067_dkb_pdf"
down_revision = "0066_series_answers"
branch_labels = None
depends_on = None

OLD_FORMATS = ("csv_camt", "camt", "pdf", "dkb_csv", "card_pdf", "depot_pdf")
NEW_FORMAT = "dkb_pdf"


def _sql_list(names: tuple[str, ...]) -> str:
    return ", ".join(f"'{n}'" for n in names)


def _set_formats(names: tuple[str, ...]) -> None:
    """Replace statement_import_format_check (the name 0006 gave it, kept by 0025–0027)."""
    op.execute("ALTER TABLE statement_import DROP CONSTRAINT statement_import_format_check")
    op.execute(
        "ALTER TABLE statement_import ADD CONSTRAINT statement_import_format_check"
        f" CHECK (format IN ({_sql_list(names)}))"
    )


REFUSE_IF_DATA = f"""
DO $$
BEGIN
    ALTER TABLE statement_import NO FORCE ROW LEVEL SECURITY;
    IF EXISTS (SELECT 1 FROM statement_import WHERE format = '{NEW_FORMAT}') THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: an import is of format {NEW_FORMAT}'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    ALTER TABLE statement_import FORCE ROW LEVEL SECURITY;
END
$$;
"""


def upgrade() -> None:
    _set_formats((*OLD_FORMATS, NEW_FORMAT))


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    _set_formats(OLD_FORMATS)
