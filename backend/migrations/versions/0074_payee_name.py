"""Phase 10 §7.55 3 (D660): every payee has a name, stored per joined payee group.

Spec: docs/phases/phase-10.md §7.55 3 (13 Dec 2026, Luis: „Go ahead. Let's build it“).

`payee_name` holds one row per answer on a payee group's name: the key is the joined payee key
of D652 (rules.recurring.series `payee_group_list`: the merchant's words a series of the group
keys, upper case; any payee key of the group names it on read), the name a short brand name,
and `source` who gave it: `person` (a member typed or confirmed it, `set_by` the member) or
`ai` (the job `name`, `ai_call_id` its call, `set_by` NULL). Append-only: a correction is
a new row. The answer that counts per group is the newest person row, else the newest AI row
(rules.recurring.names); a screen without either shows the series label as before.

The AI job gets its own value in `ai_call.job` (`name`), as 0061 added `judge`.

Append-only (the app role gets SELECT and INSERT; triggers refuse UPDATE, DELETE and TRUNCATE),
forced row-level security on `workspace_id`, and both data-version marks a workspace table
carries: 0050's `mark_data_version_*` and 0062's `mark_table_version_*`
(tests/db/test_data_version.py checks both), so a name moves the versions of the kept reads
that scan it, as 0068 writes them.

The downgrade is refused while a row exists or an ai_call row is of the job `name` (a downgrade
never drops data, as 0061); it lifts FORCE RLS for the check, since the owner has no workspace
set, and restores it.

Revision ID: 0074_payee_name
Revises: 0073_ai_health
Create Date: 2026-12-13
"""

from alembic import op

revision = "0074_payee_name"
down_revision = "0073_ai_health"
branch_labels = None
depends_on = None

APP_ROLE = "hausbuch_app"
TABLE = "payee_name"
OLD_JOBS = ("classify", "extract", "match", "explain", "judge")
NEW_JOB = "name"


def _sql_list(names: tuple[str, ...]) -> str:
    return ", ".join(f"'{n}'" for n in names)


DDL = r"""
CREATE TABLE payee_name (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id  uuid NOT NULL REFERENCES workspace (id),
    key           text NOT NULL CHECK (char_length(key) BETWEEN 1 AND 500),
    name          text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 60),
    source        text NOT NULL CHECK (source IN ('person', 'ai')),
    set_by        uuid,
    ai_call_id    uuid,
    set_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, set_by) REFERENCES app_user (workspace_id, id),
    FOREIGN KEY (workspace_id, ai_call_id) REFERENCES ai_call (workspace_id, id),
    -- A person's name names its member and no call; the AI's its call and no member.
    CONSTRAINT payee_name_source_fields CHECK (
        (source = 'person' AND ai_call_id IS NULL)
        OR (source = 'ai' AND set_by IS NULL AND ai_call_id IS NOT NULL)
    )
);
CREATE INDEX payee_name_key ON payee_name (workspace_id, key, set_at);
COMMENT ON TABLE payee_name IS
    'Phase 10 §7.55 3, D660: a payee group''s name (key: the joined payee key of D652), a '
    'person''s or the AI''s; append-only, the newest person row counts, else the newest AI row.';

CREATE TRIGGER payee_name_append_only BEFORE UPDATE OR DELETE ON payee_name
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TRIGGER payee_name_no_truncate BEFORE TRUNCATE ON payee_name
    FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation();

ALTER TABLE payee_name ENABLE ROW LEVEL SECURITY;
ALTER TABLE payee_name FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON payee_name
    USING (workspace_id = current_workspace_id())
    WITH CHECK (workspace_id = current_workspace_id());

-- As 0050 creates them on every workspace table.
CREATE TRIGGER mark_data_version_insert AFTER INSERT ON payee_name FOR EACH ROW
    WHEN (data_version_queue_first(NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();
CREATE TRIGGER mark_data_version_update AFTER UPDATE ON payee_name FOR EACH ROW
    WHEN (data_version_queue_first(OLD.workspace_id, NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();
CREATE TRIGGER mark_data_version_delete AFTER DELETE ON payee_name FOR EACH ROW
    WHEN (data_version_queue_first(OLD.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();

-- As 0062 creates them beside 0050's.
CREATE TRIGGER mark_table_version_insert AFTER INSERT ON payee_name FOR EACH ROW
    WHEN (table_version_queue_first('payee_name', NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_table_version();
CREATE TRIGGER mark_table_version_update AFTER UPDATE ON payee_name FOR EACH ROW
    WHEN (table_version_queue_first('payee_name', OLD.workspace_id, NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_table_version();
CREATE TRIGGER mark_table_version_delete AFTER DELETE ON payee_name FOR EACH ROW
    WHEN (table_version_queue_first('payee_name', OLD.workspace_id))
    EXECUTE FUNCTION mark_workspace_table_version();
"""

GRANTS = f"""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
        GRANT SELECT, INSERT ON {TABLE} TO {APP_ROLE};
    ELSE
        RAISE NOTICE 'role {APP_ROLE} does not exist; skipping grants';
    END IF;
END
$$;
"""


def _job_check(jobs: tuple[str, ...]) -> str:
    return f"""
ALTER TABLE ai_call DROP CONSTRAINT ai_call_job_check;
ALTER TABLE ai_call ADD CONSTRAINT ai_call_job_check CHECK (job IN ({_sql_list(jobs)}));
"""


REFUSE_IF_DATA = f"""
DO $$
BEGIN
    ALTER TABLE {TABLE} NO FORCE ROW LEVEL SECURITY;
    ALTER TABLE ai_call NO FORCE ROW LEVEL SECURITY;
    IF EXISTS (SELECT 1 FROM {TABLE}) THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: a payee name exists'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    IF EXISTS (SELECT 1 FROM ai_call WHERE job = '{NEW_JOB}') THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: an ai_call row is of the job {NEW_JOB}'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    ALTER TABLE {TABLE} FORCE ROW LEVEL SECURITY;
    ALTER TABLE ai_call FORCE ROW LEVEL SECURITY;
END
$$;
"""


def upgrade() -> None:
    op.execute(DDL)
    op.execute(GRANTS)
    op.execute(_job_check((*OLD_JOBS, NEW_JOB)))


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    op.execute(_job_check(OLD_JOBS))
    op.execute(f"DROP TABLE {TABLE};")
