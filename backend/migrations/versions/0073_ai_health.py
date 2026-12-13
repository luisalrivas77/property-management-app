"""Phase 10 §7.59 4 (D668): `ai_health`, how the workspace's model calls are going, for the bar
„KI ist aus“ on every page.

Spec: docs/phases/phase-10.md §7.59 4 (13 Dec 2026, Luis's go).

One row per workspace, replaced in place on every model call's outcome (ai.provenance
record_ai_call → services.ai_health.record_outcome, one upsert in the call's own transaction):
a success sets `last_success_at` and clears the streak (`failures_in_row` 0, `failure_reason` and
`failing_since` NULL); a failure sets `last_failure_at` and the reason read from the error, sets
`failing_since` when the streak starts, and counts `failures_in_row` up only when it is terminal
(not retryable: the spec's „three terminal failures in a row“; a retryable failure neither counts
nor resets it). `failing_since` (the first failure of any kind since the last success) is beside
the spec's four fields so the rule's „no success for 30 minutes while calls were made“ spans the
failing calls themselves, never the time since an old success (rules/ai_health.py). Saving or
deleting the workspace's AI key clears the streak too (services.ai_health.reset). The ai_call
rows stay the record of each call; this row is a running state, so it writes no event and keeps
no history.

Outside the data version on purpose, as 0058's `member_locale`: no `mark_data_version` or
`mark_table_version` trigger, so a model call never makes the household's kept answers be
computed again. No kept route reads it (tests/api/test_kept_answers.py `_UNVERSIONED_TABLES`),
and tests/db/test_data_version.py lists it beside 0058.

Forced row-level security on `workspace_id`. The downgrade drops the table: the state is rebuilt
by the next model call, so nothing is lost that the app cannot rebuild.

Revision ID: 0073_ai_health
Revises: 0072_statement_period_end
Create Date: 2026-12-13
"""

from alembic import op

revision = "0073_ai_health"
down_revision = "0072_statement_period_end"
branch_labels = None
depends_on = None

APP_ROLE = "hausbuch_app"
TABLE = "ai_health"

DDL = r"""
CREATE TABLE ai_health (
    workspace_id     uuid PRIMARY KEY REFERENCES workspace (id),
    last_success_at  timestamptz,
    last_failure_at  timestamptz,
    failure_reason   text CHECK (failure_reason IN ('limit', 'auth', 'unreachable', 'error')),
    failures_in_row  integer NOT NULL DEFAULT 0 CHECK (failures_in_row >= 0),
    failing_since    timestamptz,
    updated_at       timestamptz NOT NULL DEFAULT now(),
    -- a streak has its reason and its start, no streak has neither, and only a streak counts
    -- terminal failures (failures_in_row: terminal failures since the last success)
    CHECK ((failing_since IS NULL) = (failure_reason IS NULL)),
    CHECK (failing_since IS NOT NULL OR failures_in_row = 0)
);
COMMENT ON TABLE ai_health IS
    'Phase 10 §7.59 4, D668: the latest model call outcomes of the workspace, for the bar '
    '„KI ist aus“; replaced in place, no event, outside the data version (no marks).';

ALTER TABLE ai_health ENABLE ROW LEVEL SECURITY;
ALTER TABLE ai_health FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON ai_health
    USING (workspace_id = current_workspace_id())
    WITH CHECK (workspace_id = current_workspace_id());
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


def upgrade() -> None:
    op.execute(DDL)
    op.execute(GRANTS)


def downgrade() -> None:
    op.execute(f"DROP TABLE {TABLE};")
