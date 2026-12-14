"""Migration 0080 (docs/phases/phase-12.md D707 as built, step 2c): the household return_input
kinds supported_person, maintenance_payment and maintenance_means in the kind, scope and
not-carried CHECKs, the filer_identity subject supported_person, and the downgrade guard. The
CHECKs against the enums are test_schema_consistency.py's. Synthetic data only."""

import pytest
from db.db_support import APP, _admin, _insert, alembic, create_database, drop_database
from db.test_phase4b_migration import _owner
from db.test_phase6_migration import _as_owner, _forced, _new_workspace
from db.test_phase12_elster_migration import _identity
from psycopg import errors
from psycopg.types.json import Jsonb
from sqlalchemy.exc import DBAPIError

HEAD = "0080_maintenance"
PREVIOUS = "0079_elster_draft_waivers"
PERSON = {"household_size": 1, "relationship": "Mutter"}


def _row(ws, kind: str, value: dict, **overrides) -> dict:
    return {
        "workspace_id": ws,
        "owner_id": None,
        "kind": kind,
        "tax_year": 2026,
        "value": Jsonb(value),
    } | overrides


def test_a_supported_person_is_household_scoped_and_carried(connect, workspaces):
    a, _ = workspaces
    with connect(APP, a) as conn:
        owner = _owner(conn, a)
        last_year = _insert(
            conn, "return_input", _row(a, "supported_person", PERSON, tax_year=2025)
        )
        person = _insert(
            conn, "return_input", _row(a, "supported_person", PERSON, carried_from_id=last_year)
        )
        with pytest.raises(errors.CheckViolation), conn.transaction():  # a household kind
            _insert(conn, "return_input", _row(a, "supported_person", PERSON, owner_id=owner))
        identity = _insert(
            conn, "filer_identity", _identity(a, subject="supported_person", child_input_id=person)
        )
        assert identity is not None
        with pytest.raises(errors.CheckViolation), conn.transaction():  # anchored on its row
            _insert(conn, "filer_identity", _identity(a, subject="supported_person"))


@pytest.mark.parametrize("kind", ["maintenance_payment", "maintenance_means"])
def test_payments_and_means_are_never_carried(connect, workspaces, kind):
    a, _ = workspaces
    with connect(APP, a) as conn:
        last_year = _insert(conn, "return_input", _row(a, kind, {"x": 1}, tax_year=2025))
        _insert(conn, "return_input", _row(a, kind, {"x": 1}))
        with pytest.raises(errors.CheckViolation), conn.transaction():
            _insert(conn, "return_input", _row(a, kind, {"x": 1}, carried_from_id=last_year))


def _defs(conn) -> dict[str, str]:
    return dict(
        conn.execute(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conname IN"
            " ('return_input_kind_check', 'return_input_check3', 'return_input_check5',"
            " 'filer_identity_subject_check')"
        ).fetchall()
    )


def test_0080_runs_up_down_and_up_on_an_empty_database():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        with _admin(name) as conn:
            d = _defs(conn)
            assert len(d) == 4
            for kind in ("supported_person", "maintenance_payment", "maintenance_means"):
                assert kind in d["return_input_kind_check"]
                assert kind in d["return_input_check3"]
            assert "maintenance_payment" in d["return_input_check5"]
            assert "maintenance_means" in d["return_input_check5"]
            assert "supported_person" not in d["return_input_check5"]
            assert "supported_person" in d["filer_identity_subject_check"]
        alembic(name, "downgrade", PREVIOUS)
        with _admin(name) as conn:
            d = _defs(conn)
            assert not any("maintenance" in v or "supported_person" in v for v in d.values())
            assert "business_trip" in d["return_input_kind_check"]
            assert "special_expense" in d["return_input_check3"]
            assert "child" in d["filer_identity_subject_check"]
        alembic(name, "upgrade", HEAD)
    finally:
        drop_database(name)


@pytest.mark.parametrize("what", ["return_input", "filer_identity"])
def test_0080_downgrade_refuses_while_its_data_exists(what):
    """A downgrade never leaves a row the old CHECK refuses; the guard sees rows under forced
    RLS and restores FORCE when it refuses."""
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            if what == "return_input":
                _insert(conn, "return_input", _row(ws, "maintenance_means", {"x": 1}))
                message = "a return input of a kind of 0080 exists"
            else:
                child = _insert(conn, "return_input", _row(ws, "child", {"born_on": "2026-01-01"}))
                _insert(
                    conn,
                    "filer_identity",
                    _identity(ws, subject="supported_person", child_input_id=child),
                )
                message = "an identity of a supported person exists"
            forced = _forced(conn)
        with pytest.raises(DBAPIError, match=f"downgrade of {HEAD} refused: {message}") as refused:
            alembic(name, "downgrade", PREVIOUS)
        assert isinstance(refused.value.orig, errors.RestrictViolation)
        with _admin(name) as conn:
            assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(HEAD,)]
            assert _forced(conn) == forced
    finally:
        drop_database(name)
