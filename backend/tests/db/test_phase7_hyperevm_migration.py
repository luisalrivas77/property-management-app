"""Migration 0060 (docs/phases/phase-7.md D180/D181 amended (e)): every chain CHECK accepts
`hyperevm` beside the five chains of 0041, a HyperEVM address must be an EVM one, the
downgrade restores 0059's CHECKs exactly, and it is refused while a row names the chain.
Synthetic data only."""

import pytest
from db.db_support import OWNER, _admin, alembic, create_database, drop_database
from db.test_phase6_migration import _as_owner, _forced, _new_workspace
from db.test_phase7_migration import _address, _wallet
from psycopg import errors
from sqlalchemy.exc import DBAPIError

HEAD = "0060_hyperevm"
PREVIOUS = "0059_kraken_csv"
TABLES = (
    "asset",
    "wallet_address",
    "movement_group",
    "chain_decoder",
    "chain_pair",
    "exchange_deposit_address",
)


def _checks(conn) -> list[tuple]:
    return conn.execute(
        "SELECT conrelid::regclass::text, conname, pg_get_constraintdef(oid) FROM pg_constraint"
        " WHERE contype = 'c' AND conrelid::regclass::text = ANY(%s) ORDER BY 1, 2",
        (list(TABLES),),
    ).fetchall()


def test_a_hyperevm_address_is_accepted_and_must_be_evm(connect, workspaces):
    a, _ = workspaces
    with connect(OWNER, a) as conn:
        wallet = _wallet(conn, a)
        assert _address(conn, a, wallet, chain="hyperevm") is not None
        with pytest.raises(errors.CheckViolation), conn.transaction():
            _address(
                conn,
                a,
                wallet,
                chain="hyperevm",
                address="BU8oH89B6z89SV3HfU1FBa5p8aE43HhZz3F6BQBtjsJP",
                address_masked="BU8o…jsJP",
            )
        with pytest.raises(errors.CheckViolation), conn.transaction():
            _address(conn, a, wallet, chain="hyperliquid")


def test_0060_runs_up_down_and_up_on_an_empty_database():
    name = create_database()
    try:
        alembic(name, "upgrade", PREVIOUS)
        with _admin(name) as conn:
            before = _checks(conn)
        alembic(name, "upgrade", HEAD)
        with _admin(name) as conn:
            named = [r for r in _checks(conn) if "hyperevm" in r[2]]
            assert len(named) == 10  # the seven chain lists and the three EVM formats
        alembic(name, "downgrade", PREVIOUS)
        with _admin(name) as conn:
            assert _checks(conn) == before
        alembic(name, "upgrade", HEAD)
    finally:
        drop_database(name)


def test_0060_downgrade_refuses_while_a_hyperevm_row_exists():
    """A downgrade never leaves a row the old CHECK refuses; the guard sees rows under forced
    RLS and leaves it forced."""
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws = _new_workspace(name)
        with _admin(name) as conn:
            _as_owner(conn, ws)
            _address(conn, ws, _wallet(conn, ws), chain="hyperevm")
            forced = _forced(conn)
        reason = "a wallet_address row names hyperevm"
        with pytest.raises(DBAPIError, match=f"downgrade of {HEAD} refused: {reason}") as refused:
            alembic(name, "downgrade", PREVIOUS)
        assert isinstance(refused.value.orig, errors.RestrictViolation)
        with _admin(name) as conn:
            assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [(HEAD,)]
            assert _forced(conn) == forced
    finally:
        drop_database(name)
