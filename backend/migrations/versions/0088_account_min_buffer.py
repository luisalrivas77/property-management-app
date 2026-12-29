"""Add min_buffer to account for proportional per-account investment split.

Each household checking (or reserve) account can store an editable non-negative operating buffer
so the "Woher nehmen" split leaves that buffer untouched when suggesting transfers.

Revision ID: 0088_account_min_buffer
Revises: 0087_holding_source_export
Create Date: 2026-12-29
"""

import sqlalchemy as sa
from alembic import op

revision = "0088_account_min_buffer"
down_revision = "0087_holding_source_export"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "account",
        sa.Column(
            "min_buffer",
            sa.Numeric(14, 2),
            nullable=False,
            server_default=sa.text("0.00"),
        ),
    )
    op.create_check_constraint(
        "ck_account_min_buffer_non_negative",
        "account",
        "min_buffer >= 0",
    )


def downgrade() -> None:
    op.drop_constraint("ck_account_min_buffer_non_negative", "account", type_="check")
    op.drop_column("account", "min_buffer")
