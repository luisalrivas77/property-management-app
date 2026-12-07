"""A wallet's addresses (docs/phases/phase-7.md D179, §4, §13; step 1).

- A wallet is an account of kind `wallet` (create_account, D179 (1)); its addresses are
  `wallet_address` rows, one per chain it is read on.
- Adding an address: rules/chain/address.validate (the normalised form, or
  wallet.address_invalid naming the chain's shape), the mask, and the keyed HMAC under
  HAUSBUCH_IBAN_HMAC_KEY (address_hmac, domain-separated from the IBANs). An address on another
  own account is refused (wallet.address_taken), whichever chain it is on there: the HMAC is
  of the address alone, and one address is one key. „Auch auf Arbitrum und BNB Smart Chain
  lesen“ (`also_on`) writes the same 0x address on the other EVM chains in the one transaction,
  skipping a chain this wallet already reads it on.
- Relabel, retire (active = false; its movements stay) and reactivate: wallet.address_updated.
- „kopieren“ is the one read of the full address (reveal_address), audited as
  wallet.address_revealed and sent no-store by the route.

The plaintext address leaves `wallet_address` only through reveal_address. Every event carries
the masked form, the chain and the label, never the address or its HMAC, and no RuleError
message here repeats the input. The model never sees a wallet row (D179 (3)).
"""

import hashlib
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection, Row, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import asset as asset_table
from hausbuch.db.tables import asset_movement as movement_table
from hausbuch.db.tables import wallet_address as address_table
from hausbuch.db.tables import wallet_sync as sync_table
from hausbuch.jobs.sync_wallets import enqueue_sync_wallet
from hausbuch.rules import errors as E
from hausbuch.rules.chain.address import EVM_CHAINS, address_hmac, mask, validate
from hausbuch.rules.errors import WALLET_ADDRESS_INVALID, WALLET_ADDRESS_TAKEN, RuleError
from hausbuch.schemas.chain import (
    AddressKind,
    Chain,
    SyncCoin,
    WalletAddress,
    WalletSyncSummary,
)
from hausbuch.schemas.enums import AccountKind, EntityType
from hausbuch.schemas.events import (
    EventType,
    WalletAddressAdded,
    WalletAddressRevealed,
    WalletAddressUpdated,
)
from hausbuch.schemas.wallets import WalletAddressBody, WalletAddressPlain, WalletPage

from .accounts import get_account
from .context import CommandContext
from .errors import NotFoundError, violated_constraint
from .events import append_event, diff_changes
from .owners import UNSET, Unset

# Every column a read shape may carry: the address itself and its HMAC never leave.
_READ_COLUMNS = [c for c in address_table.c if c.name not in {"address", "address_hmac"}]
_TAKEN = "wallet_address_workspace_id_chain_address_hmac_key"
_CHAIN_ORDER = {chain: i for i, chain in enumerate(Chain)}
_LOCK_DOMAIN = b"wallet_address_lock\x00"

_TAKEN_ELSEWHERE = "Diese Adresse ist schon auf einem anderen eigenen Konto eingetragen."
_TAKEN_HERE = "Diese Adresse ist auf dieser Wallet für diese Chain schon eingetragen."
_ALSO_ON_EVM_ONLY = (
    "Nur eine 0x-Adresse (Ethereum, Arbitrum, BNB Smart Chain) lässt sich zusätzlich auf "
    "weiteren Chains lesen."
)


def wallet_page(conn: Connection, account_id: UUID) -> WalletPage | None:
    """GET /wallets/{id}: None when there is no such account or it is no wallet. Each
    address's last_sync is its newest finished wallet_sync row (any status, a deferred run
    included). The page's balances and syncs stay empty: the runs are GET
    /wallets/{id}/syncs, and the balances wait for the screens step (an account-scope chain's
    rows each carry the account's balances, so they are not summed per address)."""
    account = get_account(conn, account_id)
    if account is None or account.kind is not AccountKind.WALLET:
        return None
    rows = conn.execute(
        select(*_READ_COLUMNS).where(address_table.c.account_id == account_id)
    ).all()
    last = _last_syncs(conn, account_id)
    addresses = sorted(
        (_to_address(row).model_copy(update={"last_sync": last.get(row.id)}) for row in rows),
        key=lambda a: (not a.active, _CHAIN_ORDER[a.chain]),
    )
    return WalletPage(account=account, addresses=addresses)


def _last_syncs(conn: Connection, account_id: UUID) -> dict[UUID, WalletSyncSummary]:
    """Each address's last finished run; phase 10 §7.26 (c) 2 (D374): with its stored
    balances and difference per coin in the coin's units (one asset read for all addresses)
    and whether the run's difference was only receipts that wait (`reconciled` null with
    balances)."""
    rows = conn.execute(
        select(
            sync_table.c.address_id,
            sync_table.c.finished_at,
            sync_table.c.block,
            sync_table.c.reconciled,
            sync_table.c.error_code,
            sync_table.c.movements_new,
            sync_table.c.balances,
            sync_table.c.difference,
            address_table.c.chain,
        )
        .join(address_table, address_table.c.id == sync_table.c.address_id)
        .distinct(sync_table.c.address_id)
        .where(sync_table.c.account_id == account_id, sync_table.c.finished_at.is_not(None))
        .order_by(
            sync_table.c.address_id,
            sync_table.c.started_at.desc(),
            sync_table.c.created_at.desc(),
        )
    ).all()
    chains = {r.chain for r in rows if r.balances or r.difference}
    assets: dict[tuple[str, str], Row] = {}
    if chains:
        for a in conn.execute(
            select(
                asset_table.c.id,
                asset_table.c.symbol,
                asset_table.c.name,
                asset_table.c.decimals,
                asset_table.c.chain,
                asset_table.c.contract_address,
            ).where(asset_table.c.chain.in_(chains), asset_table.c.spam.is_(False))
        ):
            assets[(a.chain, a.contract_address or "native")] = a

    def coins(chain: str, stored: dict[str, str] | None) -> list[SyncCoin]:
        out = []
        for key, units in sorted((stored or {}).items()):
            a = assets.get((chain, key))
            if a is None:
                continue
            out.append(
                SyncCoin(
                    asset_id=a.id,
                    symbol=a.symbol,
                    name=a.name,
                    units=Decimal(f"{int(units)}E-{a.decimals}"),
                )
            )
        return sorted(out, key=lambda c: (c.symbol or c.name, str(c.asset_id)))

    return {
        r.address_id: WalletSyncSummary(
            finished_at=r.finished_at,
            block=r.block,
            reconciled=r.reconciled,
            error_code=r.error_code,
            movements_new=r.movements_new,
            coins=coins(r.chain, r.balances),
            difference=coins(r.chain, r.difference),
            waiting=r.balances is not None and r.reconciled is None,
        )
        for r in rows
    }


def add_address(
    ctx: CommandContext, account_id: UUID, body: WalletAddressBody, *, key: bytes
) -> list[WalletAddress]:
    """POST /wallets/{id}/addresses: the rows written, the body's chain first, then `also_on`
    in registry order. A chain this wallet already reads the address on is skipped; when every
    chain is, wallet.address_taken (reactivate a retired row through PATCH instead)."""
    _lock_wallet(ctx.conn, account_id)
    normalised = validate(body.chain, body.address)
    extra = {chain for chain in body.also_on if chain is not body.chain}
    if extra and not (body.chain in EVM_CHAINS and extra <= EVM_CHAINS):
        raise RuleError(WALLET_ADDRESS_INVALID, _ALSO_ON_EVM_ONLY)
    chains = [body.chain, *sorted(extra, key=_CHAIN_ORDER.__getitem__)]
    digest = address_hmac(normalised, key)
    _lock_address(ctx, digest)
    known = ctx.conn.execute(
        select(address_table.c.account_id, address_table.c.chain).where(
            address_table.c.address_hmac == digest
        )
    ).all()
    if any(row.account_id != account_id for row in known):
        raise RuleError(WALLET_ADDRESS_TAKEN, _TAKEN_ELSEWHERE)
    here = {Chain(row.chain) for row in known}
    chains = [chain for chain in chains if chain not in here]
    if not chains:
        raise RuleError(WALLET_ADDRESS_TAKEN, _TAKEN_HERE)
    masked = mask(body.chain, normalised)
    created = [
        _insert_address(
            ctx, account_id, chain, normalised, masked, digest, body.label, AddressKind.RECEIVE
        )
        for chain in chains
    ]
    enqueue_first_sync(ctx, account_id)
    return created


def register_change_address(
    ctx: CommandContext, account_id: UUID, address: str, *, key: bytes
) -> WalletAddress:
    """„Ja, eigene Adresse“ on a Bitcoin change card (D185 (2)): an output of an own spend,
    read from the stored original, registered on the same wallet as kind change, with the
    add path's checks, event and first sync. The caller holds the wallet's lock
    (_lock_wallet). `discovered_from` stays empty: the card has no movement to name, and
    the row cannot be changed afterwards (D179)."""
    normalised = validate(Chain.BITCOIN, address)
    digest = address_hmac(normalised, key)
    _lock_address(ctx, digest)
    known = ctx.conn.execute(
        select(address_table.c.account_id, address_table.c.chain).where(
            address_table.c.address_hmac == digest
        )
    ).all()
    if any(row.account_id != account_id for row in known):
        raise RuleError(WALLET_ADDRESS_TAKEN, _TAKEN_ELSEWHERE)
    if any(Chain(row.chain) is Chain.BITCOIN for row in known):
        raise RuleError(WALLET_ADDRESS_TAKEN, _TAKEN_HERE)
    created = _insert_address(
        ctx,
        account_id,
        Chain.BITCOIN,
        normalised,
        mask(Chain.BITCOIN, normalised),
        digest,
        None,
        AddressKind.CHANGE,
    )
    enqueue_first_sync(ctx, account_id)
    return created


def _insert_address(
    ctx: CommandContext,
    account_id: UUID,
    chain: Chain,
    normalised: str,
    masked: str,
    digest: bytes,
    label: str | None,
    kind: AddressKind,
) -> WalletAddress:
    """One wallet_address row and its wallet.address_added event (masked form only)."""
    try:
        row = ctx.conn.execute(
            insert(address_table)
            .values(
                workspace_id=ctx.workspace_id,
                account_id=account_id,
                chain=chain.value,
                address=normalised,
                address_masked=masked,
                address_hmac=digest,
                label=label,
                kind=kind.value,
                created_at=ctx.now,
            )
            .returning(*_READ_COLUMNS)
        ).one()
    except IntegrityError as exc:
        # A concurrent add of the same address to another wallet; the DBAPI text names the
        # values, so it is never chained.
        if violated_constraint(exc) == _TAKEN:
            raise RuleError(WALLET_ADDRESS_TAKEN, _TAKEN_ELSEWHERE) from None
        raise
    address = _to_address(row)
    append_event(
        ctx,
        EventType.WALLET_ADDRESS_ADDED,
        account_id,
        WalletAddressAdded(
            address_id=address.id,
            chain=address.chain,
            address_masked=address.address_masked,
            label=address.label,
            kind=address.kind,
        ),
    )
    return address


def enqueue_first_sync(ctx: CommandContext, account_id: UUID) -> None:
    """An added address gets its first sync (D182): one `sync_wallet` job for its wallet,
    deferred on the caller's connection, so it commits with the address and a rolled-back
    add queues nothing. The job syncs every active address of the wallet; one call however
    many chains the address was added on."""
    enqueue_sync_wallet(ctx.conn, workspace_id=ctx.workspace_id, account_id=account_id)


def update_address(
    ctx: CommandContext,
    account_id: UUID,
    address_id: UUID,
    *,
    label: str | None | Unset = UNSET,
    active: bool | Unset = UNSET,
) -> WalletAddress:
    """PATCH /wallets/{id}/addresses/{aid}: only the fields passed; no change records nothing.
    Retiring keeps the row and its movements; a retired address is not synced."""
    current = _to_address(_address_row(ctx.conn, account_id, address_id, for_update=True))
    requested = {
        name: value for name, value in (("label", label), ("active", active)) if value is not UNSET
    }
    changes = diff_changes(current.model_dump(include=set(requested)), requested)
    if not changes:
        return current
    refusal = _retire_refusal(ctx.conn, current) if requested.get("active") is False else None
    if "active" in changes and refusal is not None:
        raise RuleError(E.WALLET_ADDRESS_HOLDS_COINS, refusal)
    row = ctx.conn.execute(
        update(address_table)
        .where(address_table.c.id == address_id)
        .values(**{name: requested[name] for name in changes})
        .returning(*_READ_COLUMNS)
    ).one()
    updated = _to_address(row)
    append_event(
        ctx,
        EventType.WALLET_ADDRESS_UPDATED,
        account_id,
        WalletAddressUpdated(
            address_id=updated.id,
            chain=updated.chain,
            address_masked=updated.address_masked,
            changes=changes,
        ),
    )
    return updated


_HOLDS_COINS = (
    "Diese Adresse hält laut dem letzten Abruf noch Coins. Erst die Coins wegsenden und den "
    "nächsten Abruf abwarten, dann die Adresse stilllegen."
)
_HOLDS_BITCOIN = (
    "Diese Wallet hält laut dem letzten Abruf noch Bitcoin. Bitcoin wird je Wallet abgeglichen, "
    "nicht je Adresse, deshalb lässt sich eine einzelne Bitcoin-Adresse erst stilllegen, wenn "
    "die Wallet keine Bitcoin mehr hält. Erst die Bitcoin wegsenden und den nächsten Abruf "
    "abwarten."
)
_NEVER_READ = (
    "Für diese Adresse sind Bewegungen gespeichert, aber ihr Kontostand wurde noch nie "
    "abgerufen. Erst den nächsten vollständigen Abruf abwarten; zeigt er keine Coins mehr, "
    "lässt sich die Adresse stilllegen."
)


def _retire_refusal(conn: Connection, address: WalletAddress) -> str | None:
    """Why the address may not be retired, or None (the Bitcoin wiring's review, and the
    review of PR #397: a retired address is no longer synced, so coins on it would leave the
    wallet's figures unseen). The newest succeeded row with balances that covers the address
    decides: its own, or on a UTXO chain (Bitcoin, reconciled per wallet, D185) the wallet's
    newest on the chain, whose balances are the sum over its addresses, since no per-address
    figure is stored; any value other than 0 refuses (dust too), on Bitcoin with its own text,
    which says the wallet holds bitcoin, not this address. With no such row, an address that
    has live movements refuses (its coins were never read); one with none does not. Spam is
    never in a stored balance."""
    s, a, m = sync_table.c, address_table.c, movement_table.c
    bitcoin = address.chain is Chain.BITCOIN  # the one UTXO chain (schemas/chain.CHAIN_FAMILY)
    if bitcoin:
        covers = s.address_id.in_(
            select(a.id).where(a.account_id == address.account_id, a.chain == address.chain)
        )
    else:
        covers = s.address_id == address.id
    read = conn.execute(
        select(s.balances)
        .where(covers, s.status == "succeeded", s.balances.is_not(None))
        .order_by(s.started_at.desc(), s.created_at.desc())
        .limit(1)
    ).one_or_none()
    if read is not None:
        balances = read.balances or {}
        if any(str(units) != "0" for units in balances.values()):
            return _HOLDS_BITCOIN if bitcoin else _HOLDS_COINS
        return None
    moved = conn.execute(
        select(func.count())
        .select_from(movement_table)
        .where(m.address_id == address.id, m.superseded_by.is_(None))
    ).scalar_one()
    return _NEVER_READ if moved else None


def reveal_address(ctx: CommandContext, account_id: UUID, address_id: UUID) -> WalletAddressPlain:
    """GET /wallets/{id}/addresses/{aid}/plain, „kopieren“: the full address, audited."""
    row = _address_row(ctx.conn, account_id, address_id, plain=True)
    append_event(
        ctx,
        EventType.WALLET_ADDRESS_REVEALED,
        account_id,
        WalletAddressRevealed(
            address_id=row.id, chain=Chain(row.chain), address_masked=row.address_masked
        ),
    )
    return WalletAddressPlain(id=row.id, chain=Chain(row.chain), address=row.address)


def _lock_wallet(conn: Connection, account_id: UUID) -> None:
    """The wallet account, locked: adds to one wallet run one after the other. 404 when there
    is no such account or it is no wallet."""
    kind = conn.execute(
        select(account_table.c.kind).where(account_table.c.id == account_id).with_for_update()
    ).scalar_one_or_none()
    if kind != AccountKind.WALLET.value:
        raise NotFoundError(EntityType.WALLET, account_id)


def _lock_address(ctx: CommandContext, digest: bytes) -> None:
    """pg_advisory_xact_lock on the address (workspace and HMAC), released at commit or
    rollback (review of PR #374, 16 Nov 2026). The wallet lock serialises adds to one wallet
    only, and the unique key is per chain, so two adds of one 0x address to two wallets on two
    chains both committed. One lock covers every chain of an add (`also_on` included): the
    HMAC is of the address alone, so the rows of one add share one key. Taken after the
    wallet's row lock and before the „taken elsewhere“ read, which then sees the other add's
    committed row (READ COMMITTED). The unique key stays the backstop.

    The key is a signed 64-bit hash of workspace and HMAC computed here, so neither the HMAC
    nor a text holding it is a bind parameter a lock timeout's error could print."""
    material = _LOCK_DOMAIN + ctx.workspace_id.bytes + digest
    lock_key = int.from_bytes(hashlib.sha256(material).digest()[:8], "big", signed=True)
    ctx.conn.execute(select(func.pg_advisory_xact_lock(lock_key)))


def _address_row(
    conn: Connection,
    account_id: UUID,
    address_id: UUID,
    *,
    for_update: bool = False,
    plain: bool = False,
) -> Row:
    columns = [*_READ_COLUMNS, address_table.c.address] if plain else _READ_COLUMNS
    query = select(*columns).where(
        address_table.c.id == address_id, address_table.c.account_id == account_id
    )
    if for_update:
        query = query.with_for_update()
    row = conn.execute(query).one_or_none()
    if row is None:
        raise NotFoundError(EntityType.WALLET_ADDRESS, address_id)
    return row


def _to_address(row: Row) -> WalletAddress:
    return WalletAddress(
        id=row.id,
        account_id=row.account_id,
        chain=Chain(row.chain),
        address_masked=row.address_masked,
        label=row.label,
        kind=AddressKind(row.kind),
        active=row.active,
    )
