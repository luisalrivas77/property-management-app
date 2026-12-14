"""Phase 11 step 3 (docs/phases/phase-11.md §6.2, §9, D684): the job `flag_deductions` of
`ai_call`.

Spec: docs/phases/phase-11.md §9 (amended 14 Dec 2026 with step 3).

The model flag (jobs.deduction_flag) records one `ai_call` row per request, as every model job
does, under its own value of `ai_call.job` (`flag_deductions`), as 0061 added `judge` and 0074
`name`. Nothing else changes: its candidates are `deduction_candidate` rows (`found_by =
model`) and its marks `deduction_scan` rows, both from 0076.

The downgrade is refused while an ai_call row is of the job `flag_deductions` (a downgrade never
drops data, as 0061 and 0074); it lifts FORCE RLS for the check, since the owner has no
workspace set, and restores it.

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


def _sql_list(names: tuple[str, ...]) -> str:
    return ", ".join(f"'{n}'" for n in names)


def _job_check(jobs: tuple[str, ...]) -> str:
    return f"""
ALTER TABLE ai_call DROP CONSTRAINT ai_call_job_check;
ALTER TABLE ai_call ADD CONSTRAINT ai_call_job_check CHECK (job IN ({_sql_list(jobs)}));
"""


REFUSE_IF_DATA = f"""
DO $$
BEGIN
    ALTER TABLE ai_call NO FORCE ROW LEVEL SECURITY;
    IF EXISTS (SELECT 1 FROM ai_call WHERE job = '{NEW_JOB}') THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: an ai_call row is of the job {NEW_JOB}'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    ALTER TABLE ai_call FORCE ROW LEVEL SECURITY;
END
$$;
"""


def upgrade() -> None:
    op.execute(_job_check((*OLD_JOBS, NEW_JOB)))


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    op.execute(_job_check(OLD_JOBS))
