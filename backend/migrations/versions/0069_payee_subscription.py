"""Phase 10 §7.35 (a), D456, D457: „Abo“ on a payee, and the amount it is narrowed to.

Spec: docs/phases/phase-10.md §7.35 (a). „Abo“ on a payment in Zu prüfen's card „So zählt die
Zahlung“ is a row of `spending_mark` on the payment's payee key, as `payee_regular` and
`payee_auto` are (0061): a new answer `payee_subscription`. When the payee is too broad (its
earlier lines confirmed under two or more categories, D457) the answer covers only the payments
of one amount: the new nullable column `series_amount` (what was paid, positive), set on a
payee answer only. 0066's two CHECKs are replaced whole with the answer added in the payee's
shape, and a third CHECK keeps the amount on payee answers. No table is added, so no row-level
security, data-version mark or grant changes (a column is covered by the table's grants and
row triggers); the event `household.mark_recorded` carries the answer only, never the key or
the amount.

The downgrade is refused while a mark uses the new answer or an amount (the old CHECKs would
refuse it, and a downgrade never drops data). It lifts FORCE RLS for the check, since the owner
has no workspace set, and restores it.

Revision ID: 0069_payee_subscription
Revises: 0068_carried_counterparty
Create Date: 2026-12-08
"""

from alembic import op

revision = "0069_payee_subscription"
down_revision = "0068_carried_counterparty"
branch_labels = None
depends_on = None

PAYMENT = ("one_off", "regular", "auto")
SERIES = ("hidden", "shown", "not_subscription", "running")
OLD_PAYEE = ("payee_regular", "payee_auto")
NEW_PAYEE = ("payee_subscription",)


def _sql_list(names: tuple[str, ...]) -> str:
    return ", ".join(f"'{n}'" for n in names)


def _mark_checks(payee: tuple[str, ...]) -> str:
    """0066's two CHECKs with the payee answers `payee`."""
    answers = ("one_off", "regular", *SERIES, "auto", *payee)
    return f"""
ALTER TABLE spending_mark DROP CONSTRAINT spending_mark_answer_check;
ALTER TABLE spending_mark ADD CONSTRAINT spending_mark_answer_check
    CHECK (answer IN ({_sql_list(answers)}));
ALTER TABLE spending_mark DROP CONSTRAINT spending_mark_target_check;
ALTER TABLE spending_mark ADD CONSTRAINT spending_mark_target_check CHECK (
    (allocation_id IS NOT NULL AND series_key IS NULL AND series_interval IS NULL
        AND answer IN ({_sql_list(PAYMENT)}))
    OR (allocation_id IS NULL AND series_key IS NOT NULL AND series_interval IS NOT NULL
        AND answer IN ({_sql_list(SERIES)}))
    OR (allocation_id IS NULL AND series_key IS NOT NULL AND series_interval IS NULL
        AND answer IN ({_sql_list(payee)}))
);
"""


UPGRADE = f"""
ALTER TABLE spending_mark ADD COLUMN series_amount numeric(14, 2);
{_mark_checks((*OLD_PAYEE, *NEW_PAYEE))}
ALTER TABLE spending_mark ADD CONSTRAINT spending_mark_amount_check CHECK (
    series_amount IS NULL
    OR (series_amount > 0 AND allocation_id IS NULL AND series_key IS NOT NULL
        AND series_interval IS NULL AND answer IN ({_sql_list((*OLD_PAYEE, *NEW_PAYEE))}))
);
"""

REFUSE_IF_DATA = f"""
DO $$
BEGIN
    ALTER TABLE spending_mark NO FORCE ROW LEVEL SECURITY;
    IF EXISTS (
        SELECT 1 FROM spending_mark
        WHERE answer IN ({_sql_list(NEW_PAYEE)}) OR series_amount IS NOT NULL
    ) THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: a spending mark uses a new answer'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    ALTER TABLE spending_mark FORCE ROW LEVEL SECURITY;
END
$$;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    op.execute(
        "ALTER TABLE spending_mark DROP CONSTRAINT spending_mark_amount_check;"
        + _mark_checks(OLD_PAYEE)
        + "ALTER TABLE spending_mark DROP COLUMN series_amount;"
    )
