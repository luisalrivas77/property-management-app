"""Phase 10 §7.41 (a), D575–D578: several IBANs per tenant, and the account a loan is paid from.

Spec: docs/phases/phase-10.md §7.41 (a) (9 Dec 2026, Luis: „Yes, several IBANs“).

`tenant_iban` holds a tenant's IBANs, one row per IBAN, as the tenant row held its one (mask +
keyed HMAC, never the plaintext). Rent from any IBAN in force (`removed_at IS NULL`) is the
tenant's. Removing one sets `removed_at` (the row stays, with the PII-free `tenant.updated`
event, so a removal is a correction, never a silent overwrite); erasure deletes the tenant's
rows (D5: the personal data goes, the events stay). An IBAN is in force at most once per tenant
(a partial UNIQUE index); two tenants may share one, as before. The existing single IBANs are
copied in (a tenant not erased, with an IBAN), stamped with the tenant row's `updated_at`.

`tenant.iban_masked` and `tenant.iban_hmac` stay in this migration, unchanged: it is applied
before the release, and the running image still reads them. The new code never reads them and
writes them only on erasure (it nulls them, as before); a change of a tenant's list leaves them
as they were, so an image rolled back after it still finds the IBAN there. A later migration
drops them once the release is live (D576).

`loan.paying_account_id`: the household's own account the instalments leave from, chosen by
the person (D577), a composite FK to `account` of the same workspace. It is not the loan's
`account_iban_*` (the lender's side, what the loan matcher compares with a line's counterparty).
A column on `loan` changes as the loan's other facts do (`loan.updated` with the old and new
value), so no table and no grant change for it.

The new table: forced row-level security on `workspace_id`, both data-version mark sets (0050's
and 0062's), the app role may SELECT, INSERT, UPDATE (removal) and DELETE (erasure).

The downgrade is refused while the new data says more than the old columns can hold: a loan
with a paying account, a removed IBAN, or an IBAN in force that is not its tenant's `iban_hmac`
(a second IBAN, or one added since). Otherwise it drops the table and the column (the old
columns still hold every IBAN). It lifts FORCE RLS for the check and restores it.

Revision ID: 0070_tenant_ibans_loan_account
Revises: 0069_payee_subscription
Create Date: 2026-12-09
"""

from alembic import op

revision = "0070_tenant_ibans_loan_account"
down_revision = "0069_payee_subscription"
branch_labels = None
depends_on = None

APP_ROLE = "hausbuch_app"
TABLE = "tenant_iban"

DDL = r"""
CREATE TABLE tenant_iban (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id  uuid NOT NULL REFERENCES workspace (id),
    tenant_id     uuid NOT NULL,
    iban_masked   text NOT NULL CHECK (iban_masked ~ '^[A-Z]{2}[0-9]{2} \*{4} [A-Z0-9]{4}$'),
    iban_hmac     bytea NOT NULL CHECK (octet_length(iban_hmac) = 32),
    removed_at    timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, tenant_id) REFERENCES tenant (workspace_id, id),
    CHECK (removed_at IS NULL OR removed_at >= created_at)
);
-- One IBAN in force once per tenant; a removed one may be added again.
CREATE UNIQUE INDEX tenant_iban_in_force ON tenant_iban (workspace_id, tenant_id, iban_hmac)
    WHERE removed_at IS NULL;
-- The rent matcher's and the import's lookups by IBAN.
CREATE INDEX tenant_iban_by_hmac ON tenant_iban (workspace_id, iban_hmac)
    WHERE removed_at IS NULL;
COMMENT ON TABLE tenant_iban IS
    'Phase 10 §7.41 (a), D575: a tenant''s IBANs (mask + HMAC). Personal data: erasure deletes '
    'the rows; a removal sets removed_at.';

ALTER TABLE loan ADD COLUMN paying_account_id uuid;
ALTER TABLE loan ADD CONSTRAINT loan_paying_account_fk
    FOREIGN KEY (workspace_id, paying_account_id) REFERENCES account (workspace_id, id);
COMMENT ON COLUMN loan.paying_account_id IS
    'Phase 10 §7.41 (a), D577: the own account the instalments are paid from, as the person '
    'chose it; not the lender''s account_iban.';
"""

# The tenant's one IBAN today, copied before the table's RLS and marks exist (the owner has no
# workspace set, so tenant's FORCE is lifted for the read and restored).
COPY = """
DO $$
BEGIN
    ALTER TABLE tenant NO FORCE ROW LEVEL SECURITY;
    INSERT INTO tenant_iban (workspace_id, tenant_id, iban_masked, iban_hmac, created_at)
    SELECT workspace_id, id, iban_masked, iban_hmac, updated_at
    FROM tenant
    WHERE iban_hmac IS NOT NULL AND erased_at IS NULL;
    ALTER TABLE tenant FORCE ROW LEVEL SECURITY;
END
$$;
"""

SECURITY = """
ALTER TABLE tenant_iban ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenant_iban FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON tenant_iban
    USING (workspace_id = current_workspace_id())
    WITH CHECK (workspace_id = current_workspace_id());

-- As 0050 creates them on every workspace table.
CREATE TRIGGER mark_data_version_insert AFTER INSERT ON tenant_iban FOR EACH ROW
    WHEN (data_version_queue_first(NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();
CREATE TRIGGER mark_data_version_update AFTER UPDATE ON tenant_iban FOR EACH ROW
    WHEN (data_version_queue_first(OLD.workspace_id, NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();
CREATE TRIGGER mark_data_version_delete AFTER DELETE ON tenant_iban FOR EACH ROW
    WHEN (data_version_queue_first(OLD.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();

-- As 0062 creates them beside 0050's.
CREATE TRIGGER mark_table_version_insert AFTER INSERT ON tenant_iban FOR EACH ROW
    WHEN (table_version_queue_first('tenant_iban', NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_table_version();
CREATE TRIGGER mark_table_version_update AFTER UPDATE ON tenant_iban FOR EACH ROW
    WHEN (table_version_queue_first('tenant_iban', OLD.workspace_id, NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_table_version();
CREATE TRIGGER mark_table_version_delete AFTER DELETE ON tenant_iban FOR EACH ROW
    WHEN (table_version_queue_first('tenant_iban', OLD.workspace_id))
    EXECUTE FUNCTION mark_workspace_table_version();
"""

GRANTS = f"""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON {TABLE} TO {APP_ROLE};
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
    ALTER TABLE tenant NO FORCE ROW LEVEL SECURITY;
    ALTER TABLE loan NO FORCE ROW LEVEL SECURITY;
    IF EXISTS (SELECT 1 FROM loan WHERE paying_account_id IS NOT NULL) THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: a loan has a paying account'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    IF EXISTS (
        SELECT 1 FROM {TABLE} i JOIN tenant t ON t.id = i.tenant_id
        WHERE i.removed_at IS NOT NULL OR t.iban_hmac IS DISTINCT FROM i.iban_hmac
    ) THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: a tenant IBAN is not the old column'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    ALTER TABLE loan FORCE ROW LEVEL SECURITY;
    ALTER TABLE tenant FORCE ROW LEVEL SECURITY;
    ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY;
END
$$;
"""


def upgrade() -> None:
    op.execute(DDL)
    op.execute(COPY)
    op.execute(SECURITY)
    op.execute(GRANTS)


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    op.execute(
        f"DROP TABLE {TABLE};"
        "ALTER TABLE loan DROP CONSTRAINT loan_paying_account_fk;"
        "ALTER TABLE loan DROP COLUMN paying_account_id;"
    )
