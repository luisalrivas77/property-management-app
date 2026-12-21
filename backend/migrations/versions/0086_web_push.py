"""Native Web Push notifications (`push_subscription`, `push_preference`, `push_delivery`).

Workspace-scoped tables with forced row-level security (`app.workspace_id`). None of them is read
by any kept API answer, so they carry no 0050/0062 data-version triggers (like `member_locale`
and `ai_health`): periodic push dispatching every 15 minutes never busts the kept-answers cache.
Downgrade refuses while any row exists in any of the three tables.

Revision ID: 0086_web_push
Revises: 0085_mortgage_rates
Create Date: 2026-12-20
"""

from alembic import op

revision = "0086_web_push"
down_revision = "0085_mortgage_rates"
branch_labels = None
depends_on = None

APP_ROLE = "hausbuch_app"
TABLES = ("push_subscription", "push_preference", "push_delivery")

DDL = """
CREATE TABLE push_subscription (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id  uuid NOT NULL REFERENCES workspace (id),
    user_id       uuid NOT NULL REFERENCES app_user (id),
    endpoint      text NOT NULL CHECK (char_length(endpoint) BETWEEN 1 AND 2048),
    p256dh        text NOT NULL CHECK (char_length(p256dh) BETWEEN 1 AND 256),
    auth          text NOT NULL CHECK (char_length(auth) BETWEEN 1 AND 64),
    device_label  text NOT NULL DEFAULT '' CHECK (char_length(device_label) <= 120),
    created_at    timestamptz NOT NULL DEFAULT now(),
    last_used_at  timestamptz,
    revoked_at    timestamptz,
    UNIQUE (workspace_id, user_id, endpoint)
);
CREATE INDEX push_subscription_active_lookup
    ON push_subscription (workspace_id, user_id)
    WHERE revoked_at IS NULL;
COMMENT ON TABLE push_subscription IS
    'Browser Web Push subscriptions (RFC 8291/8292) per user and workspace; never exposed raw.';

CREATE TABLE push_preference (
    id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id         uuid NOT NULL REFERENCES workspace (id),
    user_id              uuid NOT NULL REFERENCES app_user (id),
    show_amounts         boolean NOT NULL DEFAULT false,
    quiet_hours_enabled  boolean NOT NULL DEFAULT true,
    quiet_start_hour     smallint NOT NULL DEFAULT 22 CHECK (quiet_start_hour BETWEEN 0 AND 23),
    quiet_end_hour       smallint NOT NULL DEFAULT 7 CHECK (quiet_end_hour BETWEEN 0 AND 23),
    enabled_categories   jsonb NOT NULL DEFAULT '{}'::jsonb
                         CHECK (jsonb_typeof(enabled_categories) = 'object'),
    updated_at           timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, user_id)
);
COMMENT ON TABLE push_preference IS
    'Per-user Web Push privacy, quiet-hours, and category preferences.';

CREATE TABLE push_delivery (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id   uuid NOT NULL REFERENCES workspace (id),
    user_id        uuid NOT NULL REFERENCES app_user (id),
    category       text NOT NULL CHECK (category IN (
                       'bank_sync_and_statements',
                       'salary_and_rent',
                       'inbox_items',
                       'invest_budget_ready',
                       'budget_crossed',
                       'goal_plan_moved',
                       'crypto_alerts',
                       'deductible_found',
                       'deadlines',
                       'flat_rate_shortfall',
                       'mortgage_rate_move'
                   )),
    dedup_key      text NOT NULL CHECK (char_length(dedup_key) BETWEEN 1 AND 256),
    title_private  text NOT NULL,
    body_private   text NOT NULL,
    title_amounts  text NOT NULL,
    body_amounts   text NOT NULL,
    url            text NOT NULL CHECK (
                       url = '/'
                       OR (
                           url LIKE '/%'
                           AND url NOT LIKE '//%'
                           AND position(chr(92) in url) = 0
                           AND url !~ '[[:space:][:cntrl:]]'
                       )
                   ),
    status         text NOT NULL CHECK (status IN ('pending', 'sent', 'failed', 'skipped')),
    deliver_after  timestamptz NOT NULL,
    attempts       smallint NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    last_error     text,
    created_at     timestamptz NOT NULL DEFAULT now(),
    sent_at        timestamptz,
    UNIQUE (workspace_id, user_id, dedup_key)
);
CREATE INDEX push_delivery_due_lookup
    ON push_delivery (workspace_id, deliver_after)
    WHERE status = 'pending';
COMMENT ON TABLE push_delivery IS
    'Deduplicated Web Push delivery queue with privacy-safe and amounts-enabled copy.';

ALTER TABLE push_subscription ENABLE ROW LEVEL SECURITY;
ALTER TABLE push_subscription FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON push_subscription
    USING (workspace_id = current_workspace_id())
    WITH CHECK (workspace_id = current_workspace_id());

ALTER TABLE push_preference ENABLE ROW LEVEL SECURITY;
ALTER TABLE push_preference FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON push_preference
    USING (workspace_id = current_workspace_id())
    WITH CHECK (workspace_id = current_workspace_id());

ALTER TABLE push_delivery ENABLE ROW LEVEL SECURITY;
ALTER TABLE push_delivery FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON push_delivery
    USING (workspace_id = current_workspace_id())
    WITH CHECK (workspace_id = current_workspace_id());
"""

GRANTS = f"""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON push_subscription TO {APP_ROLE};
        GRANT SELECT, INSERT, UPDATE, DELETE ON push_preference TO {APP_ROLE};
        GRANT SELECT, INSERT, UPDATE, DELETE ON push_delivery TO {APP_ROLE};
    ELSE
        RAISE NOTICE 'role {APP_ROLE} does not exist; skipping grants';
    END IF;
END
$$;
"""

REFUSE_IF_DATA = f"""
DO $$
DECLARE
    t text;
    has_rows boolean;
BEGIN
    FOREACH t IN ARRAY ARRAY['push_delivery', 'push_preference', 'push_subscription'] LOOP
        EXECUTE format('ALTER TABLE %I NO FORCE ROW LEVEL SECURITY', t);
        EXECUTE format('SELECT EXISTS (SELECT 1 FROM %I)', t) INTO has_rows;
        IF has_rows THEN
            EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
            RAISE EXCEPTION 'downgrade of {revision} refused: table % holds rows', t
                USING ERRCODE = 'restrict_violation',
                      HINT = 'Remove the Web Push rows first; a downgrade never drops data.';
        END IF;
        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    END LOOP;
END
$$;
"""


def upgrade() -> None:
    op.execute(DDL)
    op.execute(GRANTS)


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    for table in ("push_delivery", "push_preference", "push_subscription"):
        op.execute(f"DROP TABLE {table};")
