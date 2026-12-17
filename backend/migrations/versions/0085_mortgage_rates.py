"""Build 2: Deutsche Bundesbank MFI mortgage-rate series (`mortgage_rate_series`).

Stores the three official housing-loan interest-rate series (effective annual rate on new
housing loans to households, Deutsche Bundesbank MFI-Zinsstatistik `BBIM1`):
- `1_5y`: initial fixation over 1 and up to 5 years (`BBIM1.M.DE.B.A2C.I.R.A.2250.EUR.N`)
- `5_10y`: initial fixation over 5 and up to 10 years (`BBIM1.M.DE.B.A2C.O.R.A.2250.EUR.N`)
- `over_10y`: initial fixation over 10 years (`BBIM1.M.DE.B.A2C.P.R.A.2250.EUR.N`)

Workspace-scoped with forced row-level security (`app.workspace_id`), both 0050 and 0062
data-version triggers, and upsert grants (`SELECT, INSERT, UPDATE`) for `hausbuch_app`.
Downgrade refuses while any row is stored (a downgrade never drops data).

Revision ID: 0085_mortgage_rates
Revises: 0084_emergency_folder
Create Date: 2026-12-17
"""

from alembic import op

revision = "0085_mortgage_rates"
down_revision = "0084_emergency_folder"
branch_labels = None
depends_on = None

APP_ROLE = "hausbuch_app"
TABLE = "mortgage_rate_series"

DDL = rf"""
CREATE TABLE {TABLE} (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id       uuid NOT NULL REFERENCES workspace (id),
    series_key         text NOT NULL CHECK (series_key IN ('1_5y', '5_10y', 'over_10y')),
    bundesbank_key     text NOT NULL CHECK (char_length(bundesbank_key) BETWEEN 1 AND 128),
    period             text NOT NULL CHECK (period ~ '^[0-9]{{4}}-(0[1-9]|1[0-2])$'),
    rate               numeric(8, 6) NOT NULL CHECK (rate >= 0 AND rate < 1),
    provisional        boolean NOT NULL DEFAULT false,
    source_updated_at  text,
    fetched_at         timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, series_key, period)
);
CREATE INDEX mortgage_rate_series_lookup
    ON {TABLE} (workspace_id, series_key, period DESC);
COMMENT ON TABLE {TABLE} IS
    'Build 2: Deutsche Bundesbank MFI mortgage-rate monthly series (1_5y, 5_10y, over_10y), '
    'upserted per workspace on refresh or daily job.';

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
        RAISE EXCEPTION 'downgrade of {revision} refused: table {TABLE} holds rows'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Remove the mortgage rate rows first; a downgrade never drops data.';
    END IF;
    ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY;
END
$$;
"""


def upgrade() -> None:
    op.execute(DDL)
    op.execute(GRANTS)


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    op.execute(f"DROP TABLE {TABLE};")
