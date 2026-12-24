"""Allow holding_statement.source = 'export' for Kraken auto-reconciliation.

Kraken's ledgers export carries a running `balance` column on every row. When every asset held
through a Kraken import agrees with the export's closing balances (and, for untouched assets from
an earlier import, with their prior reconciled balance), Hausbuch records `holding_statement`
rows with `source = 'export'` (`document_id = NULL`) and marks the import reconciled directly.

The CHECK `holding_statement_source_check` is replaced whole, keeping `report` and `user` from
0025. Downgrade refuses while any row has `source = 'export'`, lifting FORCE RLS for the check
just like 0059_kraken_csv.

Revision ID: 0087_holding_source_export
Revises: 0086_web_push
Create Date: 2026-12-24
"""

from alembic import op

revision = "0087_holding_source_export"
down_revision = "0086_web_push"
branch_labels = None
depends_on = None

OLD_SOURCES = ("report", "user")
NEW_SOURCE = "export"


def _sql_list(names: tuple[str, ...]) -> str:
    return ", ".join(f"'{n}'" for n in names)


def _set_sources(names: tuple[str, ...]) -> None:
    """Replace holding_statement_source_check (the name 0025 gave it)."""
    op.execute("ALTER TABLE holding_statement DROP CONSTRAINT holding_statement_source_check")
    op.execute(
        "ALTER TABLE holding_statement ADD CONSTRAINT holding_statement_source_check"
        f" CHECK (source IN ({_sql_list(names)}))"
    )


REFUSE_IF_DATA = f"""
DO $$
BEGIN
    ALTER TABLE holding_statement NO FORCE ROW LEVEL SECURITY;
    IF EXISTS (SELECT 1 FROM holding_statement WHERE source = '{NEW_SOURCE}') THEN
        RAISE EXCEPTION
            'downgrade of {revision} refused: a holding statement has source {NEW_SOURCE}'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    ALTER TABLE holding_statement FORCE ROW LEVEL SECURITY;
END
$$;
"""


def upgrade() -> None:
    _set_sources((*OLD_SOURCES, NEW_SOURCE))


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    _set_sources(OLD_SOURCES)
