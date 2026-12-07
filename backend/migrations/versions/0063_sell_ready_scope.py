"""Phase 10 §7.26 (b), D373: a reminder scoped to a coin.

Spec: docs/phases/phase-10.md §7.26 (b) 2, D373. The reminder „<Coin> ist bereit zum Verkauf“
(`crypto.sell_ready`) is per coin, so „Erledigt“ on it writes a `reminder_ack` row whose
`scope_type` is `asset` (the coin's asset row, its `coin_id`). 0019 listed the scope types in
an inline CHECK (Postgres named it `reminder_ack_scope_type_check`); it is replaced whole with
`asset` added. `reminder_key` is 0019's pattern CHECK, which `crypto.sell_ready` already meets,
and the ready marks themselves are events (`asset.sell_ready`, `asset.sell_unready`; 0001's
`event.type` pattern and 0025's `asset` entity type), so nothing else changes. No table is
added, so no row-level security, data-version mark or grant changes.

The downgrade is refused while a reminder_ack row has the scope `asset` (the old CHECK would
refuse it, and a downgrade never drops data). It lifts FORCE RLS for the check, since the
owner has no workspace set.

Revision ID: 0063_sell_ready_scope
Revises: 0062_table_data_version
Create Date: 2026-12-07
"""

from alembic import op

revision = "0063_sell_ready_scope"
down_revision = "0062_table_data_version"
branch_labels = None
depends_on = None

OLD_SCOPES = ("workspace", "property", "loan", "tenancy", "owner", "account")
NEW_SCOPE = "asset"
CHECK = "reminder_ack_scope_type_check"


def _sql_list(names: tuple[str, ...]) -> str:
    return ", ".join(f"'{n}'" for n in names)


def _set_scopes(scopes: tuple[str, ...]) -> None:
    op.execute(f"ALTER TABLE reminder_ack DROP CONSTRAINT {CHECK}")
    op.execute(
        f"ALTER TABLE reminder_ack ADD CONSTRAINT {CHECK} "
        f"CHECK (scope_type IN ({_sql_list(scopes)}))"
    )


def upgrade() -> None:
    _set_scopes((*OLD_SCOPES, NEW_SCOPE))


def downgrade() -> None:
    op.execute(
        f"""DO $$
BEGIN
    ALTER TABLE reminder_ack NO FORCE ROW LEVEL SECURITY;
    IF EXISTS (SELECT 1 FROM reminder_ack WHERE scope_type = '{NEW_SCOPE}') THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: a reminder_ack row has scope {NEW_SCOPE}'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    ALTER TABLE reminder_ack FORCE ROW LEVEL SECURITY;
END
$$;"""
    )
    _set_scopes(OLD_SCOPES)
