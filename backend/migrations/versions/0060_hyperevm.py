"""Phase 7 D180/D181 amended (e): HyperEVM as the sixth chain.

Spec: docs/phases/phase-7.md D180/D181 amended (e) (4 Dec 2026). The chain registry gains
`hyperevm` (chain id 999, native HYPE, balance-only), so every CHECK that lists the chains is
replaced whole with it added: the `chain IN (…)` lists 0041 and 0046 wrote (asset, wallet_address,
movement_group, chain_decoder, chain_pair's two, exchange_deposit_address; Postgres named the
inline ones `<table>_<column>_check`, read from pg_constraint at 0059), and the three per-chain
format CHECKs that list the EVM chains (wallet_address_format_check,
asset_contract_address_check, chain_decoder_program_format_check). The regular expressions are
0041's, unchanged: a HyperEVM address is an EVM one (0x and 40 lower-case hex digits).

The downgrade is refused while any row names `hyperevm` (0059's guard): the old CHECKs would
refuse it, and a downgrade never drops data. It lifts FORCE RLS for the check, since the owner
has no workspace set.

Revision ID: 0060_hyperevm
Revises: 0059_kraken_csv
Create Date: 2026-12-04
"""

from alembic import op

revision = "0060_hyperevm"
down_revision = "0059_kraken_csv"
branch_labels = None
depends_on = None

OLD_CHAINS = ("bitcoin", "ethereum", "arbitrum", "bsc", "solana")
OLD_EVM_CHAINS = ("ethereum", "arbitrum", "bsc")
NEW_CHAIN = "hyperevm"

# (table, constraint, column) of every `chain IN (…)` CHECK.
CHAIN_CHECKS = (
    ("asset", "asset_chain_check", "chain"),
    ("wallet_address", "wallet_address_chain_check", "chain"),
    ("movement_group", "movement_group_chain_check", "chain"),
    ("chain_decoder", "chain_decoder_chain_check", "chain"),
    ("chain_pair", "chain_pair_from_chain_check", "from_chain"),
    ("chain_pair", "chain_pair_to_chain_check", "to_chain"),
    ("exchange_deposit_address", "exchange_deposit_address_chain_check", "chain"),
)
# The tables a row naming the chain may sit in (the downgrade's guard).
TABLES = (
    "asset",
    "wallet_address",
    "movement_group",
    "chain_decoder",
    "chain_pair",
    "exchange_deposit_address",
)

# 0041's address formats, unchanged.
_B58 = "[1-9A-HJ-NP-Za-km-z]"
BITCOIN_ADDRESS = rf"^(bc1[02-9ac-hj-np-z]{{8,87}}|[13]{_B58}{{25,34}})$"
EVM_ADDRESS = r"^0x[0-9a-f]{40}$"
SOLANA_ADDRESS = rf"^{_B58}{{32,44}}$"


def _sql_list(names: tuple[str, ...]) -> str:
    return ", ".join(f"'{n}'" for n in names)


def _format_check(column: str, evm_chains: tuple[str, ...]) -> str:
    """0041's per-chain format of an address column, with the EVM chains given."""
    return (
        f"(chain = 'bitcoin' AND {column} ~ '{BITCOIN_ADDRESS}')"
        f" OR (chain IN ({_sql_list(evm_chains)}) AND {column} ~ '{EVM_ADDRESS}')"
        f" OR (chain = 'solana' AND {column} ~ '{SOLANA_ADDRESS}')"
    )


def _set_chains(chains: tuple[str, ...], evm_chains: tuple[str, ...]) -> None:
    for table, name, column in CHAIN_CHECKS:
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
        op.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({column} IN ({_sql_list(chains)}))"
        )
    formats = (
        (
            "wallet_address",
            "wallet_address_format_check",
            f"({_format_check('address', evm_chains)})",
        ),
        (
            "asset",
            "asset_contract_address_check",
            "contract_address IS NULL OR (chain <> 'bitcoin' AND "
            f"({_format_check('contract_address', evm_chains)}))",
        ),
        (
            "chain_decoder",
            "chain_decoder_program_format_check",
            f"chain <> 'bitcoin' AND ({_format_check('program', evm_chains)})",
        ),
    )
    for table, name, check in formats:
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({check})")


def _refuse_if_data() -> str:
    checks = "\n".join(
        f"""    ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY;
    IF EXISTS (SELECT 1 FROM {table} WHERE {
            " OR ".join(f"{column} = '{NEW_CHAIN}'" for t, _, column in CHAIN_CHECKS if t == table)
        }) THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: a {table} row names {NEW_CHAIN}'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;
    ALTER TABLE {table} FORCE ROW LEVEL SECURITY;"""
        for table in TABLES
    )
    return f"DO $$\nBEGIN\n{checks}\nEND\n$$;"


def upgrade() -> None:
    _set_chains((*OLD_CHAINS, NEW_CHAIN), (*OLD_EVM_CHAINS, NEW_CHAIN))


def downgrade() -> None:
    op.execute(_refuse_if_data())
    _set_chains(OLD_CHAINS, OLD_EVM_CHAINS)
