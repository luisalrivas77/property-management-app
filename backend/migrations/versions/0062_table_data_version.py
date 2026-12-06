"""Phase 10 §7.23 (f), D355: a data version per workspace and table, beside the whole version.

Migration 0050 gives each workspace one version that every committed write moves, so a budget
save drops every read the API keeps (services/plan_inputs), the closed months, the balances and
the tax drafts included. This migration counts the writes per table as well, so a kept read
that declares the tables it reads (services/read_tables.py) survives a write to any other
table. The whole version and everything of 0050, 0051 and 0055 stay as they are: the kept
answers (api/kept_answers.py) keep the whole version.

- `workspace_table_version`: one row per workspace and table written since this migration,
  `version` a bigint that only grows (the same BEFORE UPDATE guard as 0050's); a table without
  a row reads as version 0. Nothing is seeded: a read kept before the first write of a table
  is kept under 0, and the first write moves it to 1.
- Marking, at the write: beside each of 0050's `mark_data_version_<event>` triggers, a
  `mark_table_version_<event>` trigger on the same table and event, whose WHEN calls
  `table_version_queue_first(<table>, <the row's workspaces>)`: true only for the first row a
  transaction writes per workspace and table, recorded in the transaction-local setting
  `app.table_version_queued` (",<workspace>:<table>," entries; undone with a rolled-back
  savepoint, as 0050's). The mark (`mark_workspace_table_version()`) inserts one row into
  `workspace_table_version_pending`. The tables are exactly those carrying 0050's marks, read
  from the catalog at the upgrade, so `auth_session`, `auth_passkey` and `member_locale` stay
  without; `event`'s INSERT mark exempts the same sign-in and sign-out events as 0055.
- `event` is counted twice: as the table `event` (any event) and per event type as
  `event:<type>` (`event:transaction.allocated` …), because every read of the event log by a
  kept read filters on the type, and nearly every write appends an event: a part reading
  only the members' AI consent survives a budget save's `household_scenario.created` event. An
  INSERT marks once per transaction, workspace and type. The event log refuses UPDATE and
  DELETE (forbid_mutation); were one let through, its marks fire on every row, with its old
  and its new type.
- Bumping, at the commit: one deferred constraint trigger on the pending table
  (`bump_workspace_table_version()`). Its first call in a transaction for a workspace bumps
  every table that transaction marked for it, in the order of the table names, and deletes
  those pending rows; the later calls find their row gone and do nothing. A transaction's
  first write queues 0050's whole-version bump before this one (the triggers of one event fire
  in name order, `mark_data_version_*` before `mark_table_version_*`, and deferred events run
  in the order queued), so every committer takes its workspace's `workspace_data_version` row
  lock first and holds it to the end of its commit: two writers of one workspace never hold
  table rows the other waits for, and within the bump the rows are locked in name order
  anyway. The versions follow the commit order; the data and the new versions become visible
  in the same instant.
- SECURITY INVOKER, as 0050 (its docstring says why): the forced RLS policy
  `workspace_isolation` decides on both new tables; the app role gets SELECT, INSERT and
  UPDATE on the versions (no DELETE) and SELECT, INSERT and DELETE on the pending rows.

A table added later with `workspace_id` needs both marks, 0050's and this one's;
tests/db/test_data_version.py fails for a table without them.

Revision ID: 0062_table_data_version
Revises: 0061_budget_calculation
Create Date: 2026-12-06
"""

from alembic import op
from sqlalchemy import text

revision = "0062_table_data_version"
down_revision = "0061_budget_calculation"
branch_labels = None
depends_on = None

APP_ROLE = "hausbuch_app"
WHOLE_MARK = "mark_data_version"  # 0050's, on every table that gets this migration's marks
MARK = "mark_table_version"
# 0055's event types of entity `user` that move no version, as they are on 6 Dec 2026.
EXEMPT_TYPES = (
    "user.signed_in",
    "user.passkey_enrolled",
    "user.passkey_renamed",
    "user.passkey_removed",
    "user.signed_out",
    "user.sessions_revoked",
)

DDL = r"""
CREATE TABLE workspace_table_version (
    workspace_id  uuid NOT NULL REFERENCES workspace (id) ON DELETE CASCADE,
    table_name    text NOT NULL,
    version       bigint NOT NULL CHECK (version >= 1),
    PRIMARY KEY (workspace_id, table_name)
);
COMMENT ON TABLE workspace_table_version IS
    'Phase 10 §7.23 (f): moves at the commit of every write to the workspace''s table, once '
    'per transaction; a kept read declaring its tables is kept under their versions. Only '
    'grows; a missing row is version 0.';

CREATE TABLE workspace_table_version_pending (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id  uuid NOT NULL,
    table_name    text NOT NULL
);
COMMENT ON TABLE workspace_table_version_pending IS
    'Phase 10 §7.23 (f): one row per transaction, workspace and table written, inserted at the '
    'first write and deleted by the bump at COMMIT; always empty outside a transaction.';

ALTER TABLE workspace_table_version ENABLE ROW LEVEL SECURITY;
ALTER TABLE workspace_table_version FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON workspace_table_version
    USING (workspace_id = current_workspace_id())
    WITH CHECK (workspace_id = current_workspace_id());

ALTER TABLE workspace_table_version_pending ENABLE ROW LEVEL SECURITY;
ALTER TABLE workspace_table_version_pending FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON workspace_table_version_pending
    USING (workspace_id = current_workspace_id())
    WITH CHECK (workspace_id = current_workspace_id());

CREATE FUNCTION workspace_table_version_only_grows() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.workspace_id <> OLD.workspace_id OR NEW.table_name <> OLD.table_name
       OR NEW.version <= OLD.version THEN
        RAISE EXCEPTION 'workspace_table_version only grows'
            USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER workspace_table_version_only_grows
    BEFORE UPDATE ON workspace_table_version
    FOR EACH ROW EXECUTE FUNCTION workspace_table_version_only_grows();
"""

FUNCTIONS = r"""
-- True when one of `ids` is not yet marked for `tbl` in this transaction (and records it), or
-- when one is NULL (so the mark runs and raises). Called by the WHEN of every table mark.
CREATE FUNCTION table_version_queue_first(tbl text, VARIADIC ids uuid[]) RETURNS boolean
LANGUAGE plpgsql
VOLATILE
SECURITY INVOKER
SET search_path = public, pg_temp
AS $$
DECLARE
    queued text := coalesce(current_setting('app.table_version_queued', true), '');
    entry text;
    w uuid;
    first boolean := false;
BEGIN
    FOREACH w IN ARRAY ids LOOP
        IF w IS NULL THEN
            RETURN true;
        END IF;
        entry := ',' || w::text || ':' || tbl || ',';
        CONTINUE WHEN strpos(queued, entry) > 0;
        queued := CASE WHEN queued = '' THEN entry ELSE queued || substr(entry, 2) END;
        first := true;
    END LOOP;
    IF first THEN
        PERFORM set_config('app.table_version_queued', queued, true);
    END IF;
    RETURN first;
END
$$;

-- The row's workspace(s) and table into the pending table (both workspaces of an UPDATE that
-- moves a row, as 0050's mark).
CREATE FUNCTION mark_workspace_table_version() RETURNS trigger
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = public, pg_temp
AS $$
DECLARE
    old_ws uuid;
    new_ws uuid;
BEGIN
    IF TG_TABLE_NAME = 'workspace' THEN
        IF TG_OP <> 'INSERT' THEN old_ws := OLD.id; END IF;
        IF TG_OP <> 'DELETE' THEN new_ws := NEW.id; END IF;
    ELSE
        IF TG_OP <> 'INSERT' THEN old_ws := OLD.workspace_id; END IF;
        IF TG_OP <> 'DELETE' THEN new_ws := NEW.workspace_id; END IF;
    END IF;
    IF (TG_OP <> 'INSERT' AND old_ws IS NULL) OR (TG_OP <> 'DELETE' AND new_ws IS NULL) THEN
        RAISE EXCEPTION 'mark_workspace_table_version: % row without a workspace on %',
            TG_OP, TG_TABLE_NAME;
    END IF;
    IF old_ws IS NOT NULL THEN
        INSERT INTO workspace_table_version_pending (workspace_id, table_name)
        VALUES (old_ws, TG_TABLE_NAME);
    END IF;
    IF new_ws IS NOT NULL AND new_ws IS DISTINCT FROM old_ws THEN
        INSERT INTO workspace_table_version_pending (workspace_id, table_name)
        VALUES (new_ws, TG_TABLE_NAME);
    END IF;
    IF TG_TABLE_NAME = 'event' THEN  -- and per type (the module docstring)
        IF TG_OP <> 'INSERT' THEN
            INSERT INTO workspace_table_version_pending (workspace_id, table_name)
            VALUES (old_ws, 'event:' || OLD.type);
        END IF;
        IF TG_OP <> 'DELETE' THEN
            INSERT INTO workspace_table_version_pending (workspace_id, table_name)
            VALUES (new_ws, 'event:' || NEW.type);
        END IF;
    END IF;
    RETURN NULL;
END
$$;

-- At COMMIT: the first call for a workspace bumps every table this transaction marked for it,
-- in name order, and removes those pending rows; a later call finds its row gone. Every
-- statement must touch exactly the rows it should, or the commit fails.
CREATE FUNCTION bump_workspace_table_version() RETURNS trigger
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = public, pg_temp
AS $$
DECLARE
    tbl text;
    touched bigint;
    bumped bigint := 0;
BEGIN
    PERFORM 1 FROM workspace_table_version_pending WHERE id = NEW.id;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    FOR tbl IN
        SELECT DISTINCT p.table_name FROM workspace_table_version_pending p
        WHERE p.workspace_id = NEW.workspace_id ORDER BY p.table_name
    LOOP
        INSERT INTO workspace_table_version AS v (workspace_id, table_name, version)
        VALUES (NEW.workspace_id, tbl, 1)
        ON CONFLICT (workspace_id, table_name) DO UPDATE SET version = v.version + 1;
        GET DIAGNOSTICS touched = ROW_COUNT;
        IF touched <> 1 THEN
            RAISE EXCEPTION 'bump_workspace_table_version: % of workspace % not bumped (% rows)',
                tbl, NEW.workspace_id, touched;
        END IF;
        bumped := bumped + 1;
    END LOOP;
    DELETE FROM workspace_table_version_pending WHERE workspace_id = NEW.workspace_id;
    GET DIAGNOSTICS touched = ROW_COUNT;
    IF bumped = 0 OR touched < bumped THEN
        RAISE EXCEPTION 'bump_workspace_table_version: workspace % bumped % tables, removed %'
            ' pending rows', NEW.workspace_id, bumped, touched;
    END IF;
    RETURN NULL;
END
$$;

CREATE CONSTRAINT TRIGGER bump_table_version
    AFTER INSERT ON workspace_table_version_pending
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION bump_workspace_table_version();
"""

# (trigger suffix, event, the WHEN's workspaces with {col} the workspace column)
EVENTS = (
    ("insert", "INSERT", "NEW.{col}"),
    ("update", "UPDATE", "OLD.{col}, NEW.{col}"),
    ("delete", "DELETE", "OLD.{col}"),
)

# The tables carrying 0050's marks now, each with the events it marks.
MARKED = f"""
SELECT c.relname, array_agg(substr(t.tgname, {len(WHOLE_MARK) + 2}) ORDER BY t.tgname)
FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
WHERE c.relnamespace = current_schema()::regnamespace
  AND t.tgfoid = 'mark_workspace_data_version'::regproc
GROUP BY c.relname ORDER BY c.relname
"""


def _marks(table: str, suffixes: list[str]) -> list[str]:
    col = "id" if table == "workspace" else "workspace_id"
    out = []
    for suffix, event, args in EVENTS:
        if suffix not in suffixes:
            continue
        when = f" WHEN (table_version_queue_first('{table}', {args.format(col=col)}))"
        if table == "event" and suffix == "insert":  # once per type, sign-ins exempt (0055)
            exempt = ", ".join(f"'{name}'" for name in EXEMPT_TYPES)
            when = (
                " WHEN (table_version_queue_first('event:' || NEW.type,"
                f" VARIADIC CASE WHEN NEW.entity_type = 'user' AND NEW.type IN ({exempt})"
                " THEN '{}'::uuid[] ELSE ARRAY[NEW.workspace_id] END))"
            )
        elif table == "event":  # every row: its old and new type (an erasure, never the app)
            when = ""
        out.append(
            f"CREATE TRIGGER {MARK}_{suffix} AFTER {event} ON {table} FOR EACH ROW{when}"
            " EXECUTE FUNCTION mark_workspace_table_version();"
        )
    return out


GRANTS = f"""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
        GRANT SELECT, INSERT, UPDATE ON workspace_table_version TO {APP_ROLE};
        GRANT SELECT, INSERT, DELETE ON workspace_table_version_pending TO {APP_ROLE};
    ELSE
        RAISE NOTICE 'role {APP_ROLE} does not exist; skipping grants';
    END IF;
END
$$;
"""


def upgrade() -> None:
    marked = op.get_bind().execute(text(MARKED)).all()
    if len(marked) < 60:
        raise RuntimeError(f"{revision}: only {len(marked)} tables carry 0050's marks")
    for table, suffixes in marked:
        if sorted(suffixes) != sorted(
            s for s, _, _ in EVENTS if table != "workspace" or s != "delete"
        ):
            raise RuntimeError(f"{revision}: {table} carries the marks {suffixes}")
    op.execute(DDL)
    op.execute(FUNCTIONS)
    for table, suffixes in marked:
        for statement in _marks(table, suffixes):
            op.execute(statement)
    op.execute(GRANTS)


def downgrade() -> None:
    # Nothing is lost: the versions are derived bookkeeping, rebuilt from 0 by the next upgrade.
    marked = (
        op.get_bind()
        .execute(
            text(
                "SELECT c.relname, t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid"
                " WHERE c.relnamespace = current_schema()::regnamespace"
                " AND t.tgfoid = 'mark_workspace_table_version'::regproc ORDER BY 1, 2"
            )
        )
        .all()
    )
    for table, trigger in marked:
        op.execute(f"DROP TRIGGER {trigger} ON {table};")
    op.execute("DROP TABLE workspace_table_version_pending;")
    op.execute("DROP TABLE workspace_table_version;")
    op.execute("DROP FUNCTION bump_workspace_table_version();")
    op.execute("DROP FUNCTION mark_workspace_table_version();")
    op.execute("DROP FUNCTION table_version_queue_first(text, uuid[]);")
    op.execute("DROP FUNCTION workspace_table_version_only_grows();")
