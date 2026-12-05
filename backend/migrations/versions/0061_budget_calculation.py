"""Phase 10 §7.18 (h) (D331, D333, D334): the budget calculation's four schema changes.

Spec: docs/phases/phase-10.md §7.18 (h) (5 Dec 2026). One migration for both parts of the
build ((i) the calculation, (ii) the AI recognition), written first so both rebase on it.

- `budget_keep` (D331, „Behalten“): one row per answer, `keep` or `release`, on a category (its
  key as Monat lists it) or on a series (its payee key and interval, as `spending_mark` stores a
  „kein Abo“, so the answer outlives a re-booked oldest payment); the newest per target counts.
- `spending_judgement` (D333): the AI's kind of one household payment (`one_off_purchase`,
  `subscription` with its interval, `running`), its confidence (0.30, 0.60, 0.90 by code from
  low, medium, high) and a short reason, with the `ai_call` it came from; the newest per
  allocation counts. The reason may name what was bought, so the event carries the kind only.
- `spending_mark.answer` gains `auto` (a payment back to the app's decision) and
  `payee_regular`, `payee_auto` (on a payee: its key with no interval) (§7.18 (g)); the target
  CHECK is rewritten for the three shapes.
- `ai_call.job` gains `judge` (0005's inline CHECK `ai_call_job_check` rewritten).

Both new tables are append-only (the app role gets SELECT and INSERT; triggers refuse UPDATE,
DELETE and TRUNCATE), carry forced row-level security on `workspace_id`, and the three
`mark_data_version` triggers 0050 gives every workspace table, so an answer or a judgement moves
the workspace's data version and no kept answer stays stale. Their events use the entity type
`household` (0056).

The downgrade is refused while a new table holds a row, a mark uses a new answer or an ai_call
row the job `judge` (a downgrade never drops data, as 0056); it lifts FORCE RLS for the checks,
since the owner has no workspace set, and restores it.

Revision ID: 0061_budget_calculation
Revises: 0060_hyperevm
Create Date: 2026-12-05
"""

from alembic import op

revision = "0061_budget_calculation"
down_revision = "0060_hyperevm"
branch_labels = None
depends_on = None

APP_ROLE = "hausbuch_app"
NEW_TABLES = ("budget_keep", "spending_judgement")
OLD_MARK_ANSWERS = ("one_off", "regular", "hidden", "shown")
NEW_MARK_ANSWERS = ("auto", "payee_regular", "payee_auto")
OLD_JOBS = ("classify", "extract", "match", "explain")
NEW_JOB = "judge"


def _sql_list(names: tuple[str, ...]) -> str:
    return ", ".join(f"'{n}'" for n in names)


DDL = r"""
CREATE TABLE budget_keep (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id     uuid NOT NULL REFERENCES workspace (id),
    category         text CHECK (char_length(category) BETWEEN 1 AND 64),
    series_key       text CHECK (char_length(series_key) BETWEEN 1 AND 500),
    series_interval  text CHECK (series_interval IN ('monthly', 'quarterly', 'yearly')),
    answer           text NOT NULL CHECK (answer IN ('keep', 'release')),
    created_by       uuid,
    created_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, created_by) REFERENCES app_user (workspace_id, id),
    -- A category alone, or a series by its payee key and interval.
    CONSTRAINT budget_keep_target_check CHECK (
        (category IS NOT NULL AND series_key IS NULL AND series_interval IS NULL)
        OR (category IS NULL AND series_key IS NOT NULL AND series_interval IS NOT NULL)
    )
);
CREATE INDEX budget_keep_category
    ON budget_keep (workspace_id, category, created_at) WHERE category IS NOT NULL;
CREATE INDEX budget_keep_series
    ON budget_keep (workspace_id, series_key, series_interval, created_at)
    WHERE series_key IS NOT NULL;
COMMENT ON TABLE budget_keep IS
    'Phase 10 §7.18 (c), D331: „Behalten“, a person''s keep or release of a proposed cut on a '
    'category or a series (payee key and interval); append-only, the newest per target counts.';

CREATE TABLE spending_judgement (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id     uuid NOT NULL REFERENCES workspace (id),
    allocation_id    uuid NOT NULL,
    kind             text NOT NULL
                     CHECK (kind IN ('one_off_purchase', 'subscription', 'running')),
    interval         text CHECK (interval IN ('monthly', 'quarterly', 'yearly')),
    confidence       numeric(3, 2) NOT NULL CHECK (confidence IN (0.30, 0.60, 0.90)),
    reason           text NOT NULL CHECK (char_length(reason) BETWEEN 1 AND 200),
    ai_call_id       uuid NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, allocation_id) REFERENCES allocation (workspace_id, id),
    FOREIGN KEY (workspace_id, ai_call_id) REFERENCES ai_call (workspace_id, id),
    CONSTRAINT spending_judgement_subscription_check
        CHECK (kind <> 'subscription' OR interval IS NOT NULL)
);
CREATE INDEX spending_judgement_allocation
    ON spending_judgement (workspace_id, allocation_id, created_at);
COMMENT ON TABLE spending_judgement IS
    'Phase 10 §7.18 (e), D333: the AI''s kind of one household payment with its confidence, '
    'reason and ai_call; append-only, the newest per allocation counts.';
"""

PER_TABLE = """
CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t}
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TRIGGER {t}_no_truncate BEFORE TRUNCATE ON {t}
    FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation();

ALTER TABLE {t} ENABLE ROW LEVEL SECURITY;
ALTER TABLE {t} FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON {t}
    USING (workspace_id = current_workspace_id())
    WITH CHECK (workspace_id = current_workspace_id());

-- As 0050 creates them on every workspace table.
CREATE TRIGGER mark_data_version_insert AFTER INSERT ON {t} FOR EACH ROW
    WHEN (data_version_queue_first(NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();
CREATE TRIGGER mark_data_version_update AFTER UPDATE ON {t} FOR EACH ROW
    WHEN (data_version_queue_first(OLD.workspace_id, NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();
CREATE TRIGGER mark_data_version_delete AFTER DELETE ON {t} FOR EACH ROW
    WHEN (data_version_queue_first(OLD.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') THEN
        GRANT SELECT, INSERT ON {t} TO {role};
    ELSE
        RAISE NOTICE 'role {role} does not exist; skipping grants';
    END IF;
END
$$;
"""


def _mark_checks(answers: tuple[str, ...], with_payee: bool) -> str:
    payee = (
        """
        OR (allocation_id IS NULL AND series_key IS NOT NULL AND series_interval IS NULL
            AND answer IN ('payee_regular', 'payee_auto'))"""
        if with_payee
        else ""
    )
    payment = "('one_off', 'regular', 'auto')" if with_payee else "('one_off', 'regular')"
    return f"""
ALTER TABLE spending_mark DROP CONSTRAINT spending_mark_answer_check;
ALTER TABLE spending_mark ADD CONSTRAINT spending_mark_answer_check
    CHECK (answer IN ({_sql_list(answers)}));
ALTER TABLE spending_mark DROP CONSTRAINT spending_mark_target_check;
ALTER TABLE spending_mark ADD CONSTRAINT spending_mark_target_check CHECK (
    (allocation_id IS NOT NULL AND series_key IS NULL AND series_interval IS NULL
        AND answer IN {payment})
    OR (allocation_id IS NULL AND series_key IS NOT NULL AND series_interval IS NOT NULL
        AND answer IN ('hidden', 'shown')){payee}
);
"""


def _job_check(jobs: tuple[str, ...]) -> str:
    return f"""
ALTER TABLE ai_call DROP CONSTRAINT ai_call_job_check;
ALTER TABLE ai_call ADD CONSTRAINT ai_call_job_check CHECK (job IN ({_sql_list(jobs)}));
"""


REFUSE_IF_DATA = f"""
DO $$
BEGIN
    ALTER TABLE budget_keep NO FORCE ROW LEVEL SECURITY;
    ALTER TABLE spending_judgement NO FORCE ROW LEVEL SECURITY;
    ALTER TABLE spending_mark NO FORCE ROW LEVEL SECURITY;
    ALTER TABLE ai_call NO FORCE ROW LEVEL SECURITY;
    IF EXISTS (SELECT 1 FROM budget_keep) OR EXISTS (SELECT 1 FROM spending_judgement) THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: a new table holds rows'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    IF EXISTS (SELECT 1 FROM spending_mark WHERE answer IN ({_sql_list(NEW_MARK_ANSWERS)})) THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: a spending mark uses a new answer'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    IF EXISTS (SELECT 1 FROM ai_call WHERE job = '{NEW_JOB}') THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: an ai_call row is of the job {NEW_JOB}'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    ALTER TABLE budget_keep FORCE ROW LEVEL SECURITY;
    ALTER TABLE spending_judgement FORCE ROW LEVEL SECURITY;
    ALTER TABLE spending_mark FORCE ROW LEVEL SECURITY;
    ALTER TABLE ai_call FORCE ROW LEVEL SECURITY;
END
$$;
"""


def upgrade() -> None:
    op.execute(DDL)
    for table in NEW_TABLES:
        op.execute(PER_TABLE.format(t=table, role=APP_ROLE))
    op.execute(_mark_checks((*OLD_MARK_ANSWERS, *NEW_MARK_ANSWERS), with_payee=True))
    op.execute(_job_check((*OLD_JOBS, NEW_JOB)))


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    op.execute(_job_check(OLD_JOBS))
    op.execute(_mark_checks(OLD_MARK_ANSWERS, with_payee=False))
    for table in reversed(NEW_TABLES):
        op.execute(f"DROP TABLE {table};")
