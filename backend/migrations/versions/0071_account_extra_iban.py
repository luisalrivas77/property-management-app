"""Phase 10 §7.47 2 (D635): a depot's extra (clearing) IBANs, learned by the transfer tick.

Spec: docs/phases/phase-10.md §7.47 2 (11 Dec 2026, Luis: „Learn it with the tick“).

`account_extra_iban` holds the IBANs an account is paid through besides its own (a depot's
clearing account at its bank), one row per IBAN, mask + keyed HMAC as `account.iban_*` (never
the plaintext), with the bank line the tick learned it from. Matching reads an extra IBAN in
force (`removed_at IS NULL`) as an own IBAN of that account. „Vergessen“ sets `removed_at`
(the row stays, with the `account.iban_removed` event, so a removal is a correction, never a
silent overwrite). An IBAN is in force at most once per account (a partial UNIQUE index);
§7.47 12 (D645, amended before 0071 went live): several depots of one provider may hold the
same one (quirion pays every portfolio out of one clearing account), which the write checks,
as it checks that the IBAN is no account's own IBAN or payment IBAN
(services.accounts.transfer_iban_outcome), which locks the depot's row only: a concurrent
create or confirm of another account with the same IBAN is not blocked by it (a known limit,
docs/phases/phase-10.md §7.47 as built).

Forced row-level security on `workspace_id`, both data-version mark sets (0050's and 0062's),
the app role may SELECT, INSERT and UPDATE (removal); nothing deletes a row (the IBAN is the
household's own account's, no personal data of a third party).

The downgrade is refused while a row exists (a downgrade never drops data); otherwise it drops
the table. It lifts FORCE RLS for the check and restores it.

Revision ID: 0071_account_extra_iban
Revises: 0070_tenant_ibans_loan_account
Create Date: 2026-12-11
"""

from alembic import op

revision = "0071_account_extra_iban"
down_revision = "0070_tenant_ibans_loan_account"
branch_labels = None
depends_on = None

APP_ROLE = "hausbuch_app"
TABLE = "account_extra_iban"

DDL = r"""
CREATE TABLE account_extra_iban (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id   uuid NOT NULL REFERENCES workspace (id),
    account_id     uuid NOT NULL,
    iban_masked    text NOT NULL CHECK (iban_masked ~ '^[A-Z]{2}[0-9]{2} \*{4} [A-Z0-9]{4}$'),
    iban_hmac      bytea NOT NULL CHECK (octet_length(iban_hmac) = 32),
    transaction_id uuid,
    removed_at     timestamptz,
    created_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, account_id) REFERENCES account (workspace_id, id),
    FOREIGN KEY (workspace_id, transaction_id) REFERENCES transaction (workspace_id, id),
    CHECK (removed_at IS NULL OR removed_at >= created_at)
);
-- One IBAN in force once per account (D645: depots of one provider may share it, which the
-- write checks); a removed one may be learned again.
CREATE UNIQUE INDEX account_extra_iban_in_force
    ON account_extra_iban (workspace_id, account_id, iban_hmac)
    WHERE removed_at IS NULL;
COMMENT ON TABLE account_extra_iban IS
    'Phase 10 §7.47 2, D635: an account''s extra (clearing) IBANs, learned by the transfer tick '
    '(mask + HMAC); a removal sets removed_at.';
"""

SECURITY = f"""
ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY;
ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON {TABLE}
    USING (workspace_id = current_workspace_id())
    WITH CHECK (workspace_id = current_workspace_id());

-- As 0050 creates them on every workspace table.
CREATE TRIGGER mark_data_version_insert AFTER INSERT ON {TABLE} FOR EACH ROW
    WHEN (data_version_queue_first(NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();
CREATE TRIGGER mark_data_version_update AFTER UPDATE ON {TABLE} FOR EACH ROW
    WHEN (data_version_queue_first(OLD.workspace_id, NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();
CREATE TRIGGER mark_data_version_delete AFTER DELETE ON {TABLE} FOR EACH ROW
    WHEN (data_version_queue_first(OLD.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();

-- As 0062 creates them beside 0050's.
CREATE TRIGGER mark_table_version_insert AFTER INSERT ON {TABLE} FOR EACH ROW
    WHEN (table_version_queue_first('{TABLE}', NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_table_version();
CREATE TRIGGER mark_table_version_update AFTER UPDATE ON {TABLE} FOR EACH ROW
    WHEN (table_version_queue_first('{TABLE}', OLD.workspace_id, NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_table_version();
CREATE TRIGGER mark_table_version_delete AFTER DELETE ON {TABLE} FOR EACH ROW
    WHEN (table_version_queue_first('{TABLE}', OLD.workspace_id))
    EXECUTE FUNCTION mark_workspace_table_version();
"""

GRANTS = f"""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
        GRANT SELECT, INSERT, UPDATE ON {TABLE} TO {APP_ROLE};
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
        RAISE EXCEPTION 'downgrade of {revision} refused: an account has an extra IBAN'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY;
END
$$;
"""


def upgrade() -> None:
    op.execute(DDL)
    op.execute(SECURITY)
    op.execute(GRANTS)


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    op.execute(f"DROP TABLE {TABLE};")
