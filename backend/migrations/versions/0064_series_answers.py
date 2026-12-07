"""Phase 10 §7.29 (b), D391, D392: two more answers on a recurring series.

Spec: docs/phases/phase-10.md §7.29 (b). A series the code found takes „Kein Abo“
(`not_subscription`) beside „Abo beendet“ (`hidden`, as before), and „Läuft noch“ (`running`),
which keeps a missed payment from being asked again until the next one is missed (its day is
the row's `created_at`). Both are rows of `spending_mark` on a series key and interval, as
`hidden` and `shown` are (0056, 0061): its two CHECKs are replaced whole with the two answers
added, in the series' shape only. No table is added, so no row-level security, data-version
mark or grant changes; the event `household.mark_recorded` carries the answer as before.

The downgrade is refused while a mark uses a new answer (the old CHECKs would refuse it, and a
downgrade never drops data). It lifts FORCE RLS for the check, since the owner has no workspace
set, and restores it.

Revision ID: 0064_series_answers
Revises: 0063_sell_ready_scope
Create Date: 2026-12-07
"""

from alembic import op

revision = "0064_series_answers"
down_revision = "0063_sell_ready_scope"
branch_labels = None
depends_on = None

PAYMENT = ("one_off", "regular", "auto")
PAYEE = ("payee_regular", "payee_auto")
OLD_SERIES = ("hidden", "shown")
NEW_SERIES = ("not_subscription", "running")


def _sql_list(names: tuple[str, ...]) -> str:
    return ", ".join(f"'{n}'" for n in names)


def _mark_checks(series: tuple[str, ...]) -> str:
    """0061's two CHECKs with the series answers `series`."""
    answers = ("one_off", "regular", *series, "auto", *PAYEE)  # 0061's order
    return f"""
ALTER TABLE spending_mark DROP CONSTRAINT spending_mark_answer_check;
ALTER TABLE spending_mark ADD CONSTRAINT spending_mark_answer_check
    CHECK (answer IN ({_sql_list(answers)}));
ALTER TABLE spending_mark DROP CONSTRAINT spending_mark_target_check;
ALTER TABLE spending_mark ADD CONSTRAINT spending_mark_target_check CHECK (
    (allocation_id IS NOT NULL AND series_key IS NULL AND series_interval IS NULL
        AND answer IN ({_sql_list(PAYMENT)}))
    OR (allocation_id IS NULL AND series_key IS NOT NULL AND series_interval IS NOT NULL
        AND answer IN ({_sql_list(series)}))
    OR (allocation_id IS NULL AND series_key IS NOT NULL AND series_interval IS NULL
        AND answer IN ({_sql_list(PAYEE)}))
);
"""


REFUSE_IF_DATA = f"""
DO $$
BEGIN
    ALTER TABLE spending_mark NO FORCE ROW LEVEL SECURITY;
    IF EXISTS (SELECT 1 FROM spending_mark WHERE answer IN ({_sql_list(NEW_SERIES)})) THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: a spending mark uses a new answer'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    ALTER TABLE spending_mark FORCE ROW LEVEL SECURITY;
END
$$;
"""


def upgrade() -> None:
    op.execute(_mark_checks((*OLD_SERIES, *NEW_SERIES)))


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    op.execute(_mark_checks(OLD_SERIES))
