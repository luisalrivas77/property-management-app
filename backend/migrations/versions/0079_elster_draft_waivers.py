"""Phase 12 D705 (11): a person may waive one draft finding for the year.

Spec: docs/phases/phase-12.md §2 D705 (the step 2 review of 14 Dec 2026).

A draft warning of severity `warning`, a provisional line or an Anlage N of status `estimate`
blocks the send (`elster.draft_warning`) until a person waives that one finding. The waiver is
an `elster_confirmation` row of role `waiver`, like the claims of D700; its key names the form,
the owner's letter or the property's id, and the finding's code:
`draft:<N|V>:<subject>:<code>` (schemas.elster.DRAFT_WAIVER_PATTERN). This migration widens the
waiver key's CHECK to take that shape beside the four claim keys; nothing else changes.

Downgrade refuses while a draft waiver is stored (a downgrade never drops data).
"""

from alembic import op

revision = "0079_elster_draft_waivers"
down_revision = "0078_flag_deductions_job"
branch_labels = None
depends_on = None

CLAIM_KEYS = ("extraordinary", "riester", "maintenance", "job_move")
# The same shape as schemas.elster.DRAFT_WAIVER_PATTERN.
DRAFT_KEY = r"^draft:(N|V):[A-Za-z0-9-]{1,36}:[a-z0-9_.]{1,64}$"


def _claims() -> str:
    return ", ".join(f"'{k}'" for k in CLAIM_KEYS)


def upgrade() -> None:
    op.execute(
        "ALTER TABLE elster_confirmation DROP CONSTRAINT elster_confirmation_waiver_key_check"
    )
    op.execute(
        "ALTER TABLE elster_confirmation ADD CONSTRAINT elster_confirmation_waiver_key_check"
        f" CHECK (waiver_key IN ({_claims()}) OR waiver_key ~ '{DRAFT_KEY}')"
    )


def downgrade() -> None:
    op.execute(
        f"""
DO $$
BEGIN
    -- Row-level security is forced on the table: the guard must see every workspace's rows.
    ALTER TABLE elster_confirmation NO FORCE ROW LEVEL SECURITY;
    IF EXISTS (SELECT 1 FROM elster_confirmation WHERE waiver_key LIKE 'draft:%') THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: draft waivers are stored'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    ALTER TABLE elster_confirmation FORCE ROW LEVEL SECURITY;
END
$$;
"""
    )
    op.execute(
        "ALTER TABLE elster_confirmation DROP CONSTRAINT elster_confirmation_waiver_key_check"
    )
    op.execute(
        "ALTER TABLE elster_confirmation ADD CONSTRAINT elster_confirmation_waiver_key_check"
        f" CHECK (waiver_key IN ({_claims()}))"
    )
