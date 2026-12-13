"""Phase 10 §7.59 1–2 (D666, D667): the workspace's AI provider, Claude or Gemini on Vertex AI.

Spec: docs/phases/phase-10.md §7.59 1–2 (13 Dec 2026, Luis's go).

`workspace.ai_provider`: `anthropic` (the default, every workspace until now) or
`gemini_vertex`, set under Einstellungen › KI › „Anbieter“ (services.workspace_settings, its own
workspace.ai_provider_changed event like phase 9's advice_mode). One provider at a time, no
automatic switching (D666); the jobs read it when they resolve their client
(ai.per_workspace.workspace_provider).

No table is added, so no row-level security or grant changes (a column is covered by the
table's grants and row triggers).

The downgrade is refused while a workspace uses Gemini (a downgrade never drops data, and the
workspace would silently go back to Claude). It lifts FORCE RLS for the check, since the owner
has no workspace set, and restores it.

Revision ID: 0075_workspace_ai_provider
Revises: 0074_payee_name
Create Date: 2026-12-13
"""

from alembic import op

revision = "0075_workspace_ai_provider"
down_revision = "0074_payee_name"
branch_labels = None
depends_on = None

UPGRADE = """
ALTER TABLE workspace ADD COLUMN ai_provider text NOT NULL DEFAULT 'anthropic'
    CONSTRAINT workspace_ai_provider_check CHECK (ai_provider IN ('anthropic', 'gemini_vertex'));
COMMENT ON COLUMN workspace.ai_provider IS
    'Phase 10 §7.59 1, D666: the one AI provider the workspace uses, Claude (anthropic) or '
    'Gemini on Vertex AI in the EU (gemini_vertex, D667).';
"""

REFUSE_IF_DATA = f"""
DO $$
BEGIN
    ALTER TABLE workspace NO FORCE ROW LEVEL SECURITY;
    IF EXISTS (SELECT 1 FROM workspace WHERE ai_provider <> 'anthropic') THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: a workspace uses Gemini'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Set the provider back to Claude first; a downgrade never drops data.';
    END IF;
    ALTER TABLE workspace FORCE ROW LEVEL SECURITY;
END
$$;
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    op.execute("ALTER TABLE workspace DROP COLUMN ai_provider;")
