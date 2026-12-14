"""Phase 11 step 3 (docs/phases/phase-11.md §6.2, §9, D684): the job `flag_deductions` of
`ai_call`, a scan mark's outcome and the failed attempts of a line.

Spec: docs/phases/phase-11.md §9 (amended 14 Dec 2026 with step 3 and its review round).

The model flag (jobs.deduction_flag) records one `ai_call` row per request, as every model job
does, under its own value of `ai_call.job` (`flag_deductions`), as 0061 added `judge` and 0074
`name`. Its candidates are `deduction_candidate` rows (`found_by = model`) and its marks
`deduction_scan` rows, both from 0076.

Step 3 review (D684 amended: a line is never retired unread and never sent endlessly):

- `deduction_scan.outcome`: `read` (the model's answer came back; every mark before this
  migration is one) or `unreadable` (the line failed its third attempt; never sent again for
  the catalogue version, counted apart). A mark is still written once and never changed, so
  the app role keeps SELECT and INSERT only.
- `deduction_scan_attempt`: one row per failed attempt of a line (a refused, malformed or cut
  answer, or a call that failed for good), with the call it was (`ai_call_id`, kept as the
  call is). Append-only: SELECT and INSERT for the app role, forced row-level security on
  `workspace_id` and both data-version mark sets (0050's and 0062's), as every workspace
  table.

The downgrade is refused while an ai_call row is of the job `flag_deductions`, an attempt row
exists or a mark is `unreadable` (a downgrade never drops data, as 0061 and 0074); it lifts
FORCE RLS for the checks, since the owner has no workspace set, and restores it.

Revision ID: 0078_flag_deductions_job
Revises: 0077_elster
Create Date: 2026-12-14
"""

from alembic import op

revision = "0078_flag_deductions_job"
down_revision = "0077_elster"
branch_labels = None
depends_on = None

OLD_JOBS = ("classify", "extract", "match", "explain", "judge", "name")
NEW_JOB = "flag_deductions"
APP_ROLE = "hausbuch_app"
ATTEMPT = "deduction_scan_attempt"
ATTEMPT_REASONS = ("output_invalid", "max_tokens", "refused", "call_failed")


def _sql_list(names: tuple[str, ...]) -> str:
    return ", ".join(f"'{n}'" for n in names)


def _job_check(jobs: tuple[str, ...]) -> str:
    return f"""
ALTER TABLE ai_call DROP CONSTRAINT ai_call_job_check;
ALTER TABLE ai_call ADD CONSTRAINT ai_call_job_check CHECK (job IN ({_sql_list(jobs)}));
"""


DDL = f"""
ALTER TABLE deduction_scan ADD COLUMN outcome text NOT NULL DEFAULT 'read'
    CONSTRAINT deduction_scan_outcome_check CHECK (outcome IN ('read', 'unreadable'));

CREATE TABLE {ATTEMPT} (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id       uuid NOT NULL REFERENCES workspace (id),
    transaction_id     uuid NOT NULL,
    catalogue_version  text NOT NULL CHECK (char_length(catalogue_version) BETWEEN 1 AND 40),
    reason             text NOT NULL CHECK (reason IN ({_sql_list(ATTEMPT_REASONS)})),
    ai_call_id         uuid,
    attempted_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, transaction_id) REFERENCES "transaction" (workspace_id, id),
    FOREIGN KEY (workspace_id, ai_call_id) REFERENCES ai_call (workspace_id, id)
);
CREATE INDEX {ATTEMPT}_line ON {ATTEMPT} (workspace_id, catalogue_version, transaction_id);
COMMENT ON TABLE {ATTEMPT} IS
    'Phase 11 §6.2, D684 (step 3 review): one row per failed attempt of a line at the model '
    'flag; the third marks the line unreadable in deduction_scan. Append-only.';

ALTER TABLE {ATTEMPT} ENABLE ROW LEVEL SECURITY;
ALTER TABLE {ATTEMPT} FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON {ATTEMPT}
    USING (workspace_id = current_workspace_id())
    WITH CHECK (workspace_id = current_workspace_id());

-- As 0050 creates them on every workspace table.
CREATE TRIGGER mark_data_version_insert AFTER INSERT ON {ATTEMPT} FOR EACH ROW
    WHEN (data_version_queue_first(NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();
CREATE TRIGGER mark_data_version_update AFTER UPDATE ON {ATTEMPT} FOR EACH ROW
    WHEN (data_version_queue_first(OLD.workspace_id, NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();
CREATE TRIGGER mark_data_version_delete AFTER DELETE ON {ATTEMPT} FOR EACH ROW
    WHEN (data_version_queue_first(OLD.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();

-- As 0062 creates them beside 0050's.
CREATE TRIGGER mark_table_version_insert AFTER INSERT ON {ATTEMPT} FOR EACH ROW
    WHEN (table_version_queue_first('{ATTEMPT}', NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_table_version();
CREATE TRIGGER mark_table_version_update AFTER UPDATE ON {ATTEMPT} FOR EACH ROW
    WHEN (table_version_queue_first('{ATTEMPT}', OLD.workspace_id, NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_table_version();
CREATE TRIGGER mark_table_version_delete AFTER DELETE ON {ATTEMPT} FOR EACH ROW
    WHEN (table_version_queue_first('{ATTEMPT}', OLD.workspace_id))
    EXECUTE FUNCTION mark_workspace_table_version();

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
        GRANT SELECT, INSERT ON {ATTEMPT} TO {APP_ROLE};
    ELSE
        RAISE NOTICE 'role {APP_ROLE} does not exist; skipping grants';
    END IF;
END
$$;
"""


def _refuse(condition: str, what: str) -> str:
    return f"""
    IF EXISTS ({condition}) THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: {what}'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;"""


_GUARDED = ("ai_call", "deduction_scan", ATTEMPT)
REFUSE_IF_DATA = f"""
DO $$
BEGIN
    {" ".join(f"ALTER TABLE {t} NO FORCE ROW LEVEL SECURITY;" for t in _GUARDED)}
    {_refuse(f"SELECT 1 FROM ai_call WHERE job = '{NEW_JOB}'", f"an ai_call row is of the job {NEW_JOB}")}
    {_refuse(f"SELECT 1 FROM {ATTEMPT}", "a failed attempt of a line is recorded")}
    {_refuse("SELECT 1 FROM deduction_scan WHERE outcome <> 'read'", "a line is marked unreadable")}
    {" ".join(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY;" for t in _GUARDED)}
END
$$;
"""  # noqa: E501


def upgrade() -> None:
    op.execute(_job_check((*OLD_JOBS, NEW_JOB)))
    op.execute(DDL)


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    op.execute(f"DROP TABLE {ATTEMPT};")
    op.execute("ALTER TABLE deduction_scan DROP COLUMN outcome;")
    op.execute(_job_check(OLD_JOBS))
