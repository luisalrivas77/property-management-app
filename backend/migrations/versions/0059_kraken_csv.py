"""Phase 6 D178 amended (5): Kraken's ledgers export as an exchange import.

Spec: docs/phases/phase-6.md D178 amended (5) (4 Dec 2026). Kraken's ledgers export is read
into movements as Binance's transaction history is (services/exchange/kraken_csv.py), so
movement_import.format gains `kraken_csv`. The CHECK is replaced whole, keeping every value it
holds since 0041 (bison_csv, binance_csv, chain_sync). Nothing else changes: the account's
provider is free text checked in code (rules/exchange.EXCHANGE_PROVIDERS).

The downgrade is refused while a `kraken_csv` import exists (0028's guard): the old CHECK would
refuse it, and a downgrade never drops data. It lifts FORCE RLS for the check, since the owner
has no workspace set.

Revision ID: 0059_kraken_csv
Revises: 0058_member_locale
Create Date: 2026-12-04
"""

from alembic import op

revision = "0059_kraken_csv"
down_revision = "0058_member_locale"
branch_labels = None
depends_on = None

OLD_FORMATS = ("bison_csv", "binance_csv", "chain_sync")
NEW_FORMAT = "kraken_csv"


def _sql_list(names: tuple[str, ...]) -> str:
    return ", ".join(f"'{n}'" for n in names)


def _set_formats(names: tuple[str, ...]) -> None:
    """Replace movement_import_format_check (the name 0028 and 0041 gave it)."""
    op.execute("ALTER TABLE movement_import DROP CONSTRAINT movement_import_format_check")
    op.execute(
        "ALTER TABLE movement_import ADD CONSTRAINT movement_import_format_check"
        f" CHECK (format IN ({_sql_list(names)}))"
    )


REFUSE_IF_DATA = f"""
DO $$
BEGIN
    ALTER TABLE movement_import NO FORCE ROW LEVEL SECURITY;
    IF EXISTS (SELECT 1 FROM movement_import WHERE format = '{NEW_FORMAT}') THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: an import is of format {NEW_FORMAT}'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    ALTER TABLE movement_import FORCE ROW LEVEL SECURITY;
END
$$;
"""


def upgrade() -> None:
    _set_formats((*OLD_FORMATS, NEW_FORMAT))


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    _set_formats(OLD_FORMATS)
