"""Migration 0065 (docs/phases/phase-4b.md §16, D397, D398, 7 Dec 2026): the household code
`hh_business_travel` in the three category CHECKs and the return_input kind `business_trip` in
the kind CHECK and the not-carried CHECK, and the downgrade guard. The CHECKs against the enums
are test_schema_consistency.py's. Synthetic data only."""

import pytest
from db.db_support import APP, _admin, _insert, alembic, create_database, drop_database
from db.test_phase4b_migration import _owner
from db.test_phase6_migration import _as_owner, _forced, _new_workspace
from psycopg import errors
from psycopg.types.json import Jsonb
from sqlalchemy.exc import DBAPIError

HEAD = "0065_business_trips"
PREVIOUS = "0063_sell_ready_scope"


def _trip(ws, owner, **overrides) -> dict:
    return {
        "workspace_id": ws,
        "owner_id": owner,
        "kind": "business_trip",
        "tax_year": 2026,
        "value": Jsonb({"label": "Dienstreise", "reimbursement": "none"}),
    } | overrides


def test_a_trip_is_accepted_and_never_carried(connect, workspaces):
    a, _ = workspaces
    with connect(APP, a) as conn:
        owner = _owner(conn, a)
        _insert(conn, "return_input", _trip(a, owner))
        last_year = _insert(conn, "return_input", _trip(a, owner, tax_year=2025))
        with pytest.raises(errors.CheckViolation), conn.transaction():
            _insert(conn, "return_input", _trip(a, owner, carried_from_id=last_year))
        with pytest.raises(errors.CheckViolation), conn.transaction():  # an owner kind
            _insert(conn, "return_input", _trip(a, None))


def _defs(conn) -> dict[str, str]:
    return dict(
        conn.execute(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint WHERE conname IN"
            " ('return_input_kind_check', 'return_input_check5', 'allocation_category_check',"
            " 'matching_rule_category_check', 'matching_rule_categories_check')"
        ).fetchall()
    )


def test_0065_runs_up_down_and_up_on_an_empty_database():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        with _admin(name) as conn:
            d = _defs(conn)
            assert "business_trip" in d["return_input_kind_check"]
            assert "business_trip" in d["return_input_check5"]
            for check in (
                "allocation_category_check",
                "matching_rule_category_check",
                "matching_rule_categories_check",
            ):
                assert "hh_business_travel" in d[check], check
                assert "hh_wage_replacement" in d[check], check
        alembic(name, "downgrade", PREVIOUS)
        with _admin(name) as conn:
            d = _defs(conn)
            assert not any("business_trip" in v or "hh_business_travel" in v for v in d.values())
            assert "no_pay" in d["return_input_kind_check"] and "no_pay" in d["return_input_check5"]
            assert "hh_wage_replacement" in d["allocation_category_check"]
        alembic(name, "upgrade", HEAD)
    finally:
        drop_database(name)


def test_0065_downgrade_refuses_while_a_trip_exists():
    """A downgrade never leaves a row the old CHECK refuses; the guard sees rows under forced
    RLS and restores FORCE when it refuses."""
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            owner = _owner(conn, ws)
            _insert(conn, "return_input", _trip(ws, owner))
            forced = _forced(conn)
        with pytest.raises(
            DBAPIError, match=f"downgrade of {HEAD} refused: a return input of kind business_trip"
        ) as refused:
            alembic(name, "downgrade", PREVIOUS)
        assert isinstance(refused.value.orig, errors.RestrictViolation)
        with _admin(name) as conn:
            assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(HEAD,)]
            assert _forced(conn) == forced
    finally:
        drop_database(name)
