"""Phase 12 step 4 (docs/phases/phase-12.md §11, D698): the Belegabruf's permissions, the
certificates fetched and what a person decided about them.

- `elster_transmission.data_owner_id`: whose certificates a permission, unlock, revoke or
  fetch call is about (`owner_id` stays the certificate's holder, who signs). Set exactly for
  those four purposes; a follower carries its started row's (a composite foreign key, as for
  `owner_id`). A permission list reads every application at once and names none.
- `elster_permission` (append-only): each reading of one application to fetch an owner's
  certificates, as ELSTER answered it to an application, an unlock or a list: ELSTER's
  application id, its status (handbook table 9-25), how it is approved (`own`: the holder's
  own data, at once; `letter`: ELSTER's Ersatzverfahren, a letter with a code; `mein_elster`:
  the data owner approves in her own Mein ELSTER), the date it must be approved by. The newest
  reading per data owner is the state. Never the letter's code.
- `elster_beleg` (append-only): each certificate a fetch brought, as an immutable original
  (`document`, subtype `elster_beleg`) named by the fetch's finished row, assigned to the
  owner whose identification number it carries (else the fetch's data owner), with ELSTER's id
  and type and the fields the comparison reads (`fields`: amounts and dates, never an
  identification number, a name, an address or an IBAN; NULL for the master data, read from
  the original when shown). The certificates of the newest successful fetch for an owner and
  year are the current ones.
- `elster_beleg_decision` (append-only): a person's act on a certificate: `take_over` (the
  return_input row written from it), `keep` (the app's return_input row kept against it, so
  the return sends that value and the check warns), `identity` (the filer_identity row
  written from the master data).

All three tables have forced row-level security on `workspace_id` and both data-version mark
sets (0050's and 0062's). The downgrade is refused while any of them holds a row or a
transmission names a data owner (a downgrade never drops data); it lifts FORCE RLS for the
checks, since the owner has no workspace set, and restores it.

Revision ID: 0082_elster_belege
Revises: 0081_elster_sender
Create Date: 2026-12-15
"""

from alembic import op

revision = "0082_elster_belege"
down_revision = "0081_elster_sender"
branch_labels = None
depends_on = None

APP_ROLE = "hausbuch_app"
TABLES = ("elster_permission", "elster_beleg", "elster_beleg_decision")
DATA_OWNER_PURPOSES = "'permission', 'unlock', 'revoke', 'fetch'"
STATUSES = "'offen', 'genehmigt', 'abgelehnt', 'abgelaufen', 'widerrufen', 'ignoriert', 'veraltet'"

DDL = rf"""
ALTER TABLE elster_transmission ADD COLUMN data_owner_id uuid;
ALTER TABLE elster_transmission ADD CONSTRAINT elster_transmission_data_owner_fkey
    FOREIGN KEY (workspace_id, data_owner_id) REFERENCES owner (workspace_id, id);
ALTER TABLE elster_transmission ADD CONSTRAINT elster_transmission_data_owner
    CHECK ((purpose IN ({DATA_OWNER_PURPOSES})) = (data_owner_id IS NOT NULL));
ALTER TABLE elster_transmission ADD CONSTRAINT elster_transmission_data_owner_key
    UNIQUE (workspace_id, id, data_owner_id);
ALTER TABLE elster_transmission ADD CONSTRAINT elster_transmission_follows_data_owner_fkey
    FOREIGN KEY (workspace_id, follows_id, data_owner_id)
    REFERENCES elster_transmission (workspace_id, id, data_owner_id);
COMMENT ON COLUMN elster_transmission.data_owner_id IS
    'Phase 12 §11: whose certificates a permission, unlock, revoke or fetch call is about; '
    'owner_id is the certificate holder who signs.';

CREATE TABLE elster_permission (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id      uuid NOT NULL REFERENCES workspace (id),
    data_owner_id     uuid NOT NULL,
    fetcher_owner_id  uuid NOT NULL,
    antrag_id         text CHECK (antrag_id ~ '^[A-Za-z0-9]{{1,64}}$'),
    status            text NOT NULL CHECK (status IN ({STATUSES})),
    route             text CHECK (route IN ('own', 'letter', 'mein_elster')),
    approve_by        date,
    transmission_id   uuid NOT NULL,
    recorded_at       timestamptz NOT NULL DEFAULT now(),
    recorded_by       uuid,
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, data_owner_id) REFERENCES owner (workspace_id, id),
    FOREIGN KEY (workspace_id, fetcher_owner_id) REFERENCES owner (workspace_id, id),
    FOREIGN KEY (workspace_id, transmission_id) REFERENCES elster_transmission (workspace_id, id),
    FOREIGN KEY (workspace_id, recorded_by) REFERENCES app_user (workspace_id, id),
    -- the holder's own data are approved at once; another person's never by that route
    CONSTRAINT elster_permission_own
        CHECK ((route = 'own') IS NOT DISTINCT FROM (data_owner_id = fetcher_owner_id)
               OR route IS NULL)
);
CREATE INDEX elster_permission_owner ON elster_permission (workspace_id, data_owner_id);
COMMENT ON TABLE elster_permission IS
    'Phase 12 §11, D698: each reading of one application to fetch an owner''s certificates '
    '(ELSTER''s id, status, route, approval date); append-only, the newest per owner counts. '
    'Never the letter''s code.';

CREATE TABLE elster_beleg (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id     uuid NOT NULL REFERENCES workspace (id),
    owner_id         uuid NOT NULL,
    tax_year         smallint NOT NULL CHECK (tax_year >= 2000),
    beleg_type       text NOT NULL CHECK (beleg_type ~ '^VaSt_[A-Za-z0-9]{{1,12}}$'),
    elster_id        text NOT NULL CHECK (elster_id ~ '^[A-Za-z0-9]{{1,64}}$'),
    schema_version   text CHECK (schema_version ~ '^[0-9A-Za-z.]{{1,16}}$'),
    document_id      uuid NOT NULL,
    transmission_id  uuid NOT NULL,
    fields           jsonb CHECK (fields IS NULL OR jsonb_typeof(fields) = 'object'),
    recorded_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (workspace_id, id),
    UNIQUE (workspace_id, transmission_id, elster_id),
    FOREIGN KEY (workspace_id, owner_id) REFERENCES owner (workspace_id, id),
    FOREIGN KEY (workspace_id, document_id) REFERENCES document (workspace_id, id),
    FOREIGN KEY (workspace_id, transmission_id) REFERENCES elster_transmission (workspace_id, id)
);
CREATE INDEX elster_beleg_year ON elster_beleg (workspace_id, tax_year);
COMMENT ON TABLE elster_beleg IS
    'Phase 12 §11, D698: each certificate a fetch brought (its original a document of subtype '
    'elster_beleg), its owner and year and the compared fields (never an identification '
    'number, a name, an address or an IBAN); append-only.';

CREATE TABLE elster_beleg_decision (
    id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id       uuid NOT NULL REFERENCES workspace (id),
    beleg_id           uuid NOT NULL,
    decision           text NOT NULL CHECK (decision IN ('take_over', 'keep', 'identity')),
    return_input_id    uuid,
    filer_identity_id  uuid,
    recorded_at        timestamptz NOT NULL DEFAULT now(),
    -- a decision is a person's act
    recorded_by        uuid NOT NULL,
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, beleg_id) REFERENCES elster_beleg (workspace_id, id),
    FOREIGN KEY (workspace_id, return_input_id) REFERENCES return_input (workspace_id, id),
    FOREIGN KEY (workspace_id, filer_identity_id) REFERENCES filer_identity (workspace_id, id),
    FOREIGN KEY (workspace_id, recorded_by) REFERENCES app_user (workspace_id, id),
    -- a take-over or a keep names the return_input row, the master data the identity row
    CONSTRAINT elster_beleg_decision_target CHECK (
        CASE decision
            WHEN 'identity' THEN filer_identity_id IS NOT NULL AND return_input_id IS NULL
            ELSE return_input_id IS NOT NULL AND filer_identity_id IS NULL
        END
    )
);
CREATE INDEX elster_beleg_decision_beleg ON elster_beleg_decision (workspace_id, beleg_id);
COMMENT ON TABLE elster_beleg_decision IS
    'Phase 12 §11: a person''s act on a fetched certificate: taken over (the new return_input '
    'row), kept against it (the app''s row) or taken into the identity; append-only.';
"""


def _rls_and_marks(table: str) -> str:
    return f"""
ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
ALTER TABLE {table} FORCE ROW LEVEL SECURITY;
CREATE POLICY workspace_isolation ON {table}
    USING (workspace_id = current_workspace_id())
    WITH CHECK (workspace_id = current_workspace_id());

CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table}
    FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON {table}
    FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation();

-- As 0050 creates them on every workspace table.
CREATE TRIGGER mark_data_version_insert AFTER INSERT ON {table} FOR EACH ROW
    WHEN (data_version_queue_first(NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();
CREATE TRIGGER mark_data_version_update AFTER UPDATE ON {table} FOR EACH ROW
    WHEN (data_version_queue_first(OLD.workspace_id, NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();
CREATE TRIGGER mark_data_version_delete AFTER DELETE ON {table} FOR EACH ROW
    WHEN (data_version_queue_first(OLD.workspace_id))
    EXECUTE FUNCTION mark_workspace_data_version();

-- As 0062 creates them beside 0050's.
CREATE TRIGGER mark_table_version_insert AFTER INSERT ON {table} FOR EACH ROW
    WHEN (table_version_queue_first('{table}', NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_table_version();
CREATE TRIGGER mark_table_version_update AFTER UPDATE ON {table} FOR EACH ROW
    WHEN (table_version_queue_first('{table}', OLD.workspace_id, NEW.workspace_id))
    EXECUTE FUNCTION mark_workspace_table_version();
CREATE TRIGGER mark_table_version_delete AFTER DELETE ON {table} FOR EACH ROW
    WHEN (table_version_queue_first('{table}', OLD.workspace_id))
    EXECUTE FUNCTION mark_workspace_table_version();
"""


GRANTS = f"""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
        GRANT SELECT, INSERT ON {", ".join(TABLES)} TO {APP_ROLE};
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


_GUARDED = (*TABLES, "elster_transmission")
REFUSE_IF_DATA = f"""
DO $$
BEGIN
    {" ".join(f"ALTER TABLE {t} NO FORCE ROW LEVEL SECURITY;" for t in _GUARDED)}
    {" ".join(_refuse(f"SELECT 1 FROM {t}", f"{t} holds a row") for t in TABLES)}
    {_refuse("SELECT 1 FROM elster_transmission WHERE data_owner_id IS NOT NULL", "a transmission names a data owner")}
    {" ".join(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY;" for t in _GUARDED)}
END
$$;
"""  # noqa: E501


def upgrade() -> None:
    op.execute(DDL)
    for table in TABLES:
        op.execute(_rls_and_marks(table))
    op.execute(GRANTS)


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    for table in reversed(TABLES):
        op.execute(f"DROP TABLE {table};")
    op.execute(
        "ALTER TABLE elster_transmission"
        " DROP CONSTRAINT elster_transmission_follows_data_owner_fkey;"
    )
    op.execute("ALTER TABLE elster_transmission DROP COLUMN data_owner_id;")
