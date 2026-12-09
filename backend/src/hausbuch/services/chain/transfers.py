"""Transfers between own accounts on a chain (docs/phases/phase-7.md D184, D186 (1), §7); built
in step 5. rules/chain/match_transfer decides; this module reads the coin legs, writes the
`transfer_link` rows of kind chain, bridge and wrap, and computes the cards on read.

A coin leg is a live (not superseded) asset_movement, proposed or confirmed, of a crypto asset
that is not spam:

- on an exchange account (phase 6 D178): kind internal_transfer_out or _in (a withdrawal, a
  deposit a person answered as a transfer); the exchange's fee_quantity, network and hash;
- on a wallet account: in a live movement group of kind transfer, exchange_transfer, wrap or
  bridge, kind internal_transfer_out, _in or uncategorized (a transfer whose other side the
  classifier did not know). A group's fee legs are never a leg.

The asset the matcher compares is the priced_as symbol (a token's price twin, else the
registry's, else its own symbol); an asset with none is never a leg.

relink(ctx) runs the matcher over every open sending leg (not in a current link) with every
open receiving leg as a candidate, the workspace's chain_pair rows (D191) as extra bridges and
wraps. A linked result with no rival send is written (matched_by matcher) only when its units
fit and:

1. both legs are confirmed, and a bridge or wrap is one the workspace's chain_pair holds
   (D186 (1); a pair the registry alone knows is always a person's pick); or
2. the two legs share their transaction hash, the link is of kind chain, and each proposed leg
   may be confirmed by code (D186 (1): an exchange's withdrawal by hash, own address to own
   address): an exchange row with a transfer kind, or a leg whose group is a transfer or
   exchange_transfer that waits only for its link (routed routing.no_match, or since D261 a
   wallet's first sync, routing.chain_first_sync) and holds no leg but the pair's, its fees
   and the rent of a token account the send opened. The link confirms them in the same
   transaction (the group, its legs and its fees, each with its event; a group with its rent
   leg stays proposed for a person), so the sync's `linked` (which the classifiers leave
   false, §15.1) is filled here, after the fact.

The units fit (D184 (1)(a), review of PR #396) for a pair of kind chain when the sent units
less the exchange's fee_quantity equal the received units within the chain's dust, also under
one hash: a hash names the transaction, not what each own address got of it. A bridge's units
are the matcher's fee-share fit, a wrap's its unit fit.

Anything else (an amount-only fit, a bridge, a wrap, an ambiguous fit) waits for
a person on a card of GET /transfers/open: transfer.proposed with the one fit,
transfer.ambiguous with every fit, transfer.partial when the transaction's hash names own legs
of other units (part of the coins went elsewhere, or one send paid several own receipts: they
are shown, no pick is offered, and the wallet's answer for it is not built yet), and
transfer.unmatched_leg once a transfer leg's 48 hours have passed and a wallet that could hold
its counterpart exists. The person's pick (POST /transfers, link_by_hand) confirms both legs
as the person's answer and writes the link (matched_by user), only for a pair the matcher
itself fits, of the kind it reads, whose units fit (else 422 transfer.units_differ).

Currentness is decided on read, as phase 6's: services.transfers._current_links counts a chain,
bridge or wrap link only while both legs are live, whoever wrote it, so re-booking a leg
(superseding it) ends the link (D184 (5)) and the leg's successor is open again. Nothing here
sets transfer_link.superseded_by (services.transfers.unlink does, for a person's replacement).
What a matcher's link confirmed is recorded on its transfer.linked event; once the link is no
longer current, the next relink returns it to proposed (_reopen: proposed copies that supersede
the rows, never a person's answer), so it waits for a person again (review of PR #396).

A balance-only address (D181 (c), BNB Smart Chain) reads no history, so its deposits are
written (D181 (c) amended 16 Nov 2026): one by the sync from the node's receipt of a withdrawal
the exchange names by hash (services.chain.sync, a chain row like any other), and one by this
module for a withdrawal no hash proves (BISON's export names none; a hash the node did not
know a day later): the person's pick „An eigene Wallet“ (write_own_wallet_deposit, matched_by
user, reason own_wallet) or, once that pick taught the pair (exchange, address), the linker
for the exchange's next withdrawals of the chain's native coin (_balance_only_pass, matched_by
matcher, reason withdrawal_pair), only while the address's last read balance covers the
deposits already on it plus this one. Such a deposit is the withdrawal less its fee, on its
date, a confirmed group whose movement_group.confirmed event carries
routing.chain_written_deposit; it lives exactly as long as its link: a link that ends
(„Verknüpfung lösen“, a re-booked withdrawal, a replaced link) ends it by a successor of 0
units (_end_written, append-only), so the address's balance check never counts a deposit
nothing proves.

Locks: the workspace's transfer lock (services.transfers._lock); a movement or group row is
locked with SKIP LOCKED by the matcher (a row a person is answering right now is left for the
next run) and with NOWAIT on a link by hand (409), so this module never waits for a row while
it holds the transfer lock. It writes no account row.

Privacy (D179): events carry ids only (transfer.linked, movement.confirmed,
movement_group.confirmed); the log carries counts; a card names the account, the date, the
quantity and the symbol, never an address or a hash.
"""

import hashlib
import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, Engine, Row, and_, func, insert, select, update
from sqlalchemy.orm import aliased

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import asset as asset_table
from hausbuch.db.tables import asset_movement as movement_table
from hausbuch.db.tables import chain_pair as pair_table
from hausbuch.db.tables import event as event_table
from hausbuch.db.tables import movement_group as group_table
from hausbuch.db.tables import transfer_link as link_table
from hausbuch.db.tables import wallet_address as address_table
from hausbuch.db.tables import wallet_sync as sync_table
from hausbuch.rules.chain import balance_rise
from hausbuch.rules.chain.match_transfer import (
    WINDOW,
    ChainLeg,
    ChainMatch,
    _contract,
    _joins,
    _units_fit,
    match,
)
from hausbuch.rules.chain.registry import registry
from hausbuch.rules.errors import TRANSFER_LEGS_INVALID, TRANSFER_UNITS_DIFFER
from hausbuch.rules.exchange import WITHDRAWALS_COMPLETED_BY_HISTORY
from hausbuch.rules.household.assets import registry as asset_registry
from hausbuch.rules.review import (
    CHAIN_FIRST_SYNC,
    CHAIN_WRITTEN_DEPOSIT,
    CHAIN_WRITTEN_DEPOSIT_ENDED,
    DETERMINISTIC,
    NO_MATCH,
)
from hausbuch.schemas.allocation import AllocationCategory, TransferLegSource
from hausbuch.schemas.chain import (
    AssetKey,
    BridgePair,
    Chain,
    ChainSourceKind,
    GroupKind,
    GroupStatus,
    WalletSyncStatus,
    WrapPair,
)
from hausbuch.schemas.enums import AccountKind
from hausbuch.schemas.events import (
    EventType,
    MovementGroupRecorded,
    MovementRecorded,
    MovementSuperseded,
    TransferLinked,
    TransferUnlinked,
)
from hausbuch.schemas.household import (
    AssetKind,
    MovementKind,
    MovementSource,
    MovementStatus,
    OpenTransfer,
    OpenTransferCode,
    OwnWalletChoice,
    OwnWalletDepositCreate,
    TransferLegView,
    TransferLink,
    TransferLinkCreate,
    TransferLinkKind,
    TransferMatchedBy,
)

from ..context import Actor, CommandContext, new_command
from ..errors import ConflictError, NotFoundError, RuleViolationError
from ..events import append_event

logger = logging.getLogger("hausbuch.services.chain.transfers")

BERLIN = ZoneInfo("Europe/Berlin")
CHAIN_LINK_KINDS = frozenset(
    {TransferLinkKind.CHAIN, TransferLinkKind.BRIDGE, TransferLinkKind.WRAP}
)
_GROUP_KINDS = frozenset(
    {GroupKind.TRANSFER, GroupKind.EXCHANGE_TRANSFER, GroupKind.WRAP, GroupKind.BRIDGE}
)
# A group whose proposed legs a hash link may confirm by code (D186 (1)): a wrap waits for its
# decoder and a bridge for a learned pair, never for this module.
_CONFIRMABLE_GROUPS = frozenset({GroupKind.TRANSFER, GroupKind.EXCHANGE_TRANSFER})
_TRANSFER_KINDS = frozenset({MovementKind.INTERNAL_TRANSFER_OUT, MovementKind.INTERNAL_TRANSFER_IN})
_CHAIN_KINDS = _TRANSFER_KINDS | {MovementKind.UNCATEGORIZED}
_LIVE = (MovementStatus.PROPOSED.value, MovementStatus.CONFIRMED.value)
# The routing reasons of a group that waits only for its link (D186 (1)): routing.no_match,
# and since D261 (16 Nov 2026) a wallet's first sync too, whose history arrives in that one
# sync; a pair under one hash with fitting units is proof enough there as well.
_LINK_WAITS = frozenset({NO_MATCH, CHAIN_FIRST_SYNC})


# --- Reading legs ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Row:
    """One coin leg with what the cards show of it."""

    id: UUID
    account_id: UUID
    account_label: str
    account_kind: AccountKind
    asset_id: UUID
    symbol: str  # what the card shows
    priced: str  # what the matcher compares (D184: the priced_as symbol)
    chain: Chain | None
    contract: str | None
    decimals: int
    quantity: Decimal
    fee_quantity: Decimal | None
    occurred_at: datetime
    tx_hash: str | None
    network: str | None
    kind: MovementKind
    status: MovementStatus
    group_id: UUID | None
    group_status: GroupStatus | None
    group_kind: GroupKind | None
    group_question: bool
    # D261: the own address a wallet leg is on, its group's chain, and the HMAC of the one
    # external address a plain send paid (never the plaintext).
    address_id: UUID | None = None
    group_chain: Chain | None = None
    counterparty_hmac: bytes | None = field(default=None, repr=False)
    # the account's provider (an exchange's name, D178 (7)): whether its withdrawals wait for
    # a withdrawal history (WITHDRAWALS_COMPLETED_BY_HISTORY)
    provider: str | None = None

    @property
    def sends(self) -> bool:
        return self.quantity < 0

    @property
    def confirmed(self) -> bool:
        return self.status is MovementStatus.CONFIRMED

    def leg(self) -> ChainLeg:
        return ChainLeg(
            ref=str(self.id),
            account=str(self.account_id),
            asset=self.priced,
            units=abs(self.quantity),
            at=self.occurred_at,
            chain=self.chain,
            contract=self.contract,
            decimals=self.decimals if self.chain is not None else None,
            fee=self.fee_quantity or Decimal(0),
            tx_hash=self.tx_hash,
            network=self.network,
        )

    def view(self, link_kind: TransferLinkKind | None = None) -> TransferLegView:
        transfer = self.kind in _TRANSFER_KINDS
        return TransferLegView(
            source=TransferLegSource.MOVEMENT,
            id=self.id,
            account_id=self.account_id,
            account_label=self.account_label,
            booked_on=self.occurred_at.astimezone(BERLIN).date(),
            amount=None,
            account_kind=self.account_kind,
            booked_category=(
                (
                    AllocationCategory.INTERNAL_TRANSFER_OUT
                    if self.sends
                    else AllocationCategory.INTERNAL_TRANSFER_IN
                )
                if transfer
                else None
            ),
            booked_as_transfer=transfer,
            quantity=self.quantity,
            asset_symbol=self.symbol,
            chain=None if self.chain is None else self.chain.value,
            link_kind=link_kind,
        )


def _priced(symbol: str | None, chain: str | None, contract: str | None) -> str | None:
    """The registry's price twin of a chain token (a WETH prices as ETH), else None."""
    if chain is None or contract is None:
        return None
    try:
        token = asset_registry().token(Chain(chain), contract)
    except ValueError:
        return None
    return None if token is None else asset_registry().priced_as(token).symbol


def _read_legs(
    conn: Connection,
    *where,  # noqa: ANN002
    exchange_kinds: frozenset[MovementKind] = _TRANSFER_KINDS,
) -> list[_Row]:
    """The coin legs (module docstring). exchange_kinds: the kinds an exchange row may have
    (D261's deposit pass also reads a proposed crypto Deposit, cashback_reward)."""
    m, a, acc, g = movement_table.c, asset_table.c, account_table.c, group_table.c
    twin = aliased(asset_table)
    rows = conn.execute(
        select(
            m.id,
            m.account_id,
            acc.label.label("account_label"),
            acc.kind.label("account_kind"),
            acc.provider.label("account_provider"),
            m.asset_id,
            a.symbol,
            a.name,
            a.chain,
            a.contract_address,
            a.decimals,
            twin.c.symbol.label("twin_symbol"),
            m.quantity,
            m.fee_quantity,
            m.occurred_at,
            m.tx_hash,
            m.network,
            m.kind,
            m.status,
            m.group_id,
            g.status.label("group_status"),
            g.kind.label("group_kind"),
            g.question.label("group_question"),
            g.superseded_by.label("group_superseded_by"),
            g.chain.label("group_chain"),
            m.address_id,
            m.counterparty_hmac,
        )
        .select_from(
            movement_table.join(asset_table, a.id == m.asset_id)
            .join(account_table, acc.id == m.account_id)
            .outerjoin(twin, twin.c.id == a.priced_as_asset_id)
            .outerjoin(group_table, g.id == m.group_id)
        )
        .where(
            m.superseded_by.is_(None),
            m.status.in_(_LIVE),
            m.quantity != 0,
            a.kind == AssetKind.CRYPTO.value,
            a.spam.is_(False),
            acc.kind.in_([AccountKind.EXCHANGE.value, AccountKind.WALLET.value]),
            m.kind.in_([k.value for k in _CHAIN_KINDS | exchange_kinds]),
            *where,
        )
        .order_by(m.occurred_at, m.id)
    ).all()
    legs = []
    for r in rows:
        kind = MovementKind(r.kind)
        exchange = AccountKind(r.account_kind) is AccountKind.EXCHANGE
        if exchange:
            if kind not in exchange_kinds:
                continue
        elif (
            r.group_id is None
            or r.group_superseded_by is not None
            or GroupKind(r.group_kind) not in _GROUP_KINDS
        ):
            continue
        priced = r.twin_symbol or _priced(r.symbol, r.chain, r.contract_address) or r.symbol
        if priced is None:
            continue  # a token without a symbol and no price twin: nothing to compare
        legs.append(
            _Row(
                id=r.id,
                account_id=r.account_id,
                account_label=r.account_label,
                account_kind=AccountKind(r.account_kind),
                asset_id=r.asset_id,
                symbol=r.symbol or r.name,
                priced=priced,
                chain=None if r.chain is None else Chain(r.chain),
                contract=r.contract_address,
                decimals=r.decimals,
                quantity=r.quantity,
                fee_quantity=r.fee_quantity,
                occurred_at=r.occurred_at,
                tx_hash=r.tx_hash,
                network=r.network,
                kind=kind,
                status=MovementStatus(r.status),
                group_id=r.group_id,
                group_status=None if r.group_status is None else GroupStatus(r.group_status),
                group_kind=None if r.group_kind is None else GroupKind(r.group_kind),
                group_question=r.group_question is not None,
                address_id=r.address_id,
                group_chain=None if r.group_chain is None else Chain(r.group_chain),
                counterparty_hmac=(
                    None if r.counterparty_hmac is None else bytes(r.counterparty_hmac)
                ),
                provider=r.account_provider,
            )
        )
    return legs


def _pairs(conn: Connection) -> tuple[list[BridgePair], list[tuple[Chain, WrapPair]]]:
    """The workspace's confirmed chain_pair rows (D191) as the matcher's extras. A bridge row
    without a max_fee_share, or a wrap whose wrapped side has no contract, is left out."""
    p = pair_table.c
    src, dst = aliased(asset_table), aliased(asset_table)
    rows = conn.execute(
        select(
            p.kind,
            p.from_chain,
            p.to_chain,
            p.max_fee_share,
            src.c.contract_address.label("from_contract"),
            src.c.symbol.label("from_symbol"),
            dst.c.contract_address.label("to_contract"),
        )
        .select_from(
            pair_table.join(src, src.c.id == p.from_asset_id).join(dst, dst.c.id == p.to_asset_id)
        )
        .where(p.superseded_by.is_(None))
        .order_by(p.created_at, p.id)
    ).all()
    bridges: list[BridgePair] = []
    wraps: list[tuple[Chain, WrapPair]] = []
    for r in rows:
        try:
            if r.kind == TransferLinkKind.BRIDGE.value and r.max_fee_share is not None:
                bridges.append(
                    BridgePair(
                        from_chain=Chain(r.from_chain),
                        from_contract=r.from_contract,
                        to_chain=Chain(r.to_chain),
                        to_contract=r.to_contract,
                        max_fee_share=r.max_fee_share,
                    )
                )
            elif r.kind == TransferLinkKind.WRAP.value and r.to_contract and r.from_symbol:
                wraps.append(
                    (Chain(r.from_chain), WrapPair(native=r.from_symbol, wrapped=r.to_contract))
                )
        except ValueError:  # a row the registry's shapes refuse: no pair, never a failure
            continue
    return bridges, wraps


@dataclass
class _World:
    """Every open leg and the workspace's pairs, read once per relink or card read."""

    legs: list[_Row]
    linked: set[UUID]
    bridges: list[BridgePair]
    wraps: list[tuple[Chain, WrapPair]]

    @classmethod
    def read(cls, conn: Connection, linked: set[UUID] | None = None) -> "_World":
        """`linked`: the current links' legs when the caller read them in this transaction
        with nothing written since (services.transfers.open_transfers); read otherwise."""
        from ..transfers import _linked_ids  # transfers imports this module lazily

        bridges, wraps = _pairs(conn)
        legs = _read_legs(conn)
        return cls(legs, _linked_ids(conn) if linked is None else linked, bridges, wraps)

    def open(self) -> list[_Row]:
        return [r for r in self.legs if r.id not in self.linked]

    def match(self, leg: _Row, candidates: Sequence[_Row]) -> ChainMatch:
        return match(
            leg.leg(),
            [c.leg() for c in candidates],
            extra_bridges=self.bridges,
            extra_wraps=self.wraps,
        )

    def receivers(self, leg: _Row) -> list[_Row]:
        return [r for r in self.open() if not r.sends and r.id != leg.id]

    def rivals(self, leg: _Row, other: _Row) -> list[_Row]:
        """The other open sending legs `other` would be the one fit of too: a receiving leg two
        sends fit is never linked by the matcher (the card asks which)."""
        return [
            s
            for s in self.open()
            if s.sends and s.id != leg.id and self.match(s, [other]).result == "linked"
        ]


def _same_hash(a: _Row, b: _Row) -> bool:
    from hausbuch.rules.chain.match_transfer import _same_hash as same

    return same(a.leg(), b.leg())


def _fits(out: _Row, in_: _Row, kind: TransferLinkKind | None) -> bool:
    """D184 (1)(a) for a pair of kind chain: the sent units less the exchange's fee_quantity
    against the received units, within the chain's dust (match_transfer._units_fit, the one
    formula). The matcher compares units only without a hash: a hash names the transaction,
    not what each own address got of it, so 1.0 sent and 0.4 received under one hash (0.6 to a
    third party in the same transaction, or a second own receipt) is no transfer of 1.0 (review
    of PR #396). A bridge's units are the matcher's fee-share fit, a wrap's its unit fit."""
    return kind is not TransferLinkKind.CHAIN or _units_fit(out.leg(), in_.leg())


def _learned(world: "_World", out: _Row, in_: _Row, kind: TransferLinkKind) -> bool:
    """D186 (1): a bridge or a wrap is linked by code only once the workspace's chain_pair
    (D191) holds its pair, even with both legs confirmed; a pair the registry alone knows waits
    for a person's pick (review of PR #396). chain_pair is not written yet (§15.1), so today
    this is never true."""
    sent = (out.chain, _contract(out.contract))
    got = (in_.chain, _contract(in_.contract))
    if kind is TransferLinkKind.BRIDGE:
        return any(_joins(p, sent, got) for p in world.bridges)  # type: ignore[arg-type]
    if kind is TransferLinkKind.WRAP:
        return any(
            chain is out.chain
            and w.native == out.priced
            and {sent[1], got[1]} == {None, _contract(w.wrapped)}
            for chain, w in world.wraps
        )
    return True


# --- Confirming legs ------------------------------------------------------------------------


def _group_reason(conn: Connection, group_id: UUID) -> str | None:
    """The routing reason the group's movement_group.proposed event recorded."""
    e = event_table.c
    return conn.execute(
        select(e.payload["reason"].astext)
        .where(e.entity_id == group_id, e.type == EventType.MOVEMENT_GROUP_PROPOSED.value)
        .order_by(e.seq.desc())
        .limit(1)
    ).scalar_one_or_none()


def _group_rest(conn: Connection, group_id: UUID) -> list:
    """The group's live movements that are not a fee: id, status, kind, index."""
    m = movement_table.c
    return conn.execute(
        select(m.id, m.status, m.kind, m.index).where(
            m.group_id == group_id,
            m.superseded_by.is_(None),
            m.kind != MovementKind.FEE.value,
        )
    ).all()


def _code_may_confirm(
    conn: Connection, leg: _Row, pair: set[UUID], *, learned: bool = False
) -> bool:
    """D186 (1): a proposed leg the matcher may confirm with a hash link, or (learned, D261)
    with a learned deposit address or withdrawal pair: an exchange's crypto deposit read as a
    possible bonus too, which the link re-books as a transfer."""
    if leg.confirmed:
        return True
    if leg.account_kind is AccountKind.EXCHANGE:
        return learned or leg.kind in _TRANSFER_KINDS
    if (
        leg.group_id is None
        or leg.group_kind not in _CONFIRMABLE_GROUPS
        or leg.group_question
        or leg.group_status is not GroupStatus.PROPOSED
    ):
        return False
    if _group_reason(conn, leg.group_id) not in _LINK_WAITS:
        return False  # anything but a missing link (a question, a decoder) waits for a person
    return {r.id for r in _group_rest(conn, leg.group_id) if not _rent(r)} <= pair


def _rent(row) -> bool:  # noqa: ANN001 - a _group_rest row
    """The SOL rent an account opener paid into a new own token account (rules/chain/solana:
    an airdrop leg of index `rent`): an own send that creates the receiving wallet's token
    account brings one beside the token. It does not keep the hash link from confirming the
    pair, and it is not confirmed by it: it stays proposed, and its group with it, for a
    person on the wallet's page (review of PR #396)."""
    return row.index == "rent" and row.kind == MovementKind.AIRDROP.value


def _lock_rows(ctx: CommandContext, legs: Iterable[_Row], *, wait_for_none: bool) -> bool:
    """Lock the legs' movement rows and their groups' rows. wait_for_none: SKIP LOCKED (False
    when any row is held by another transaction); else NOWAIT (ConflictError)."""
    m, g = movement_table.c, group_table.c
    ids = sorted({leg.id for leg in legs}, key=str)
    groups = sorted({leg.group_id for leg in legs if leg.group_id is not None}, key=str)
    if wait_for_none:
        got = ctx.conn.execute(
            select(m.id).where(m.id.in_(ids)).with_for_update(skip_locked=True)
        ).all()
        got_groups = (
            ctx.conn.execute(
                select(g.id).where(g.id.in_(groups)).with_for_update(skip_locked=True)
            ).all()
            if groups
            else []
        )
        return len(got) == len(ids) and len(got_groups) == len(groups)
    from sqlalchemy.exc import OperationalError

    try:
        ctx.conn.execute(select(m.id).where(m.id.in_(ids)).with_for_update(nowait=True)).all()
        if groups:
            ctx.conn.execute(
                select(g.id).where(g.id.in_(groups)).with_for_update(nowait=True)
            ).all()
    except OperationalError:
        raise ConflictError("a leg of this transfer is being answered right now") from None
    return True


def _still(conn: Connection, legs: Iterable[_Row]) -> bool:
    """Every leg still live, as read (nothing superseded or answered since)."""
    m = movement_table.c
    ids = [leg.id for leg in legs]
    found = dict(
        conn.execute(select(m.id, m.status).where(m.id.in_(ids), m.superseded_by.is_(None))).all()
    )
    return all(found.get(leg.id) == leg.status.value for leg in legs)


def _confirm_movement(ctx: CommandContext, movement_id: UUID) -> bool:
    m = movement_table.c
    row = ctx.conn.execute(
        update(movement_table)
        .where(m.id == movement_id, m.status == MovementStatus.PROPOSED.value)
        .values(status=MovementStatus.CONFIRMED.value)
        .returning(m.account_id, m.asset_id, m.kind, m.source, m.document_id)
    ).one_or_none()
    if row is None:
        return False
    append_event(
        ctx,
        EventType.MOVEMENT_CONFIRMED,
        movement_id,
        MovementRecorded(
            account_id=row.account_id,
            asset_id=row.asset_id,
            kind=MovementKind(row.kind),
            source=MovementSource(row.source),
            document_id=row.document_id,
        ),
    )
    return True


@dataclass
class _Confirmed:
    """What a matcher's link confirmed, recorded on its transfer.linked event (review of
    PR #396), so _reopen can return it to proposed once the link is no longer current."""

    movements: list[UUID] = field(default_factory=list)
    groups: list[UUID] = field(default_factory=list)


def _confirm(
    ctx: CommandContext, leg: _Row, pair: set[UUID], done: _Confirmed | None = None
) -> int:
    """The leg confirmed; on a chain, its group too once no leg of it but the pair's waits
    (its fee legs with it: the fee is a fact of the transaction); a group asking a question,
    or with another leg still waiting, stays proposed. The count of movements confirmed;
    `done` collects their ids and the group's."""
    done = done if done is not None else _Confirmed()
    count = 0
    if not leg.confirmed and _confirm_movement(ctx, leg.id):
        done.movements.append(leg.id)
        count += 1
    if (
        leg.group_id is None or leg.group_status is not GroupStatus.PROPOSED or leg.group_question
    ):  # a group asking a question (a change address) waits for its answer
        return count
    rest = _group_rest(ctx.conn, leg.group_id)
    if any(r.status != MovementStatus.CONFIRMED.value and r.id not in pair for r in rest):
        return count  # another leg of the transaction still waits: the group waits with it
    m, g = movement_table.c, group_table.c
    fees = ctx.conn.execute(
        select(m.id).where(
            m.group_id == leg.group_id,
            m.superseded_by.is_(None),
            m.kind == MovementKind.FEE.value,
            m.status == MovementStatus.PROPOSED.value,
        )
    ).scalars()
    for fee in list(fees):
        if _confirm_movement(ctx, fee):
            done.movements.append(fee)
            count += 1
    group = ctx.conn.execute(
        update(group_table)
        .where(g.id == leg.group_id, g.status == GroupStatus.PROPOSED.value)
        .values(status=GroupStatus.CONFIRMED.value)
        .returning(g.account_id, g.chain, g.kind)
    ).one_or_none()
    if group is not None:
        done.groups.append(leg.group_id)
        append_event(
            ctx,
            EventType.MOVEMENT_GROUP_CONFIRMED,
            leg.group_id,
            MovementGroupRecorded(
                account_id=group.account_id,
                chain=group.chain,
                kind=group.kind,
                reason=DETERMINISTIC,
            ),
        )
    return count


# --- Writing links -----------------------------------------------------------------------

# Why a matcher's coin link was written, on its transfer.linked event (D261).
# balance_rise: a balance-only address's rise of exactly the withdrawal's units (D180/D181
# amended (e) (2)); first_reading: its earliest stored reading already held exactly them ((f)).
LinkReason = Literal[
    "hash",
    "deposit_address",
    "withdrawal_pair",
    "confirmed",
    "own_wallet",
    "balance_rise",
    "first_reading",
]


def _write(
    ctx: CommandContext,
    out: _Row,
    in_: _Row,
    kind: TransferLinkKind,
    matched_by: TransferMatchedBy,
    confirmed: _Confirmed | None = None,
    reason: LinkReason | None = None,
) -> TransferLink:
    """One transfer_link row of two coin movements and its transfer.linked event (ids only),
    as services.transfers._write writes a EUR link, without its bank-line hooks; `confirmed`
    what the matcher's link confirmed (a person's link by hand records none: that was their
    answer; a person's pick of an own wallet records what it confirmed of the withdrawal, so
    „Verknüpfung lösen“ returns exactly that)."""
    legs = {"out_movement_id": out.id, "in_movement_id": in_.id}
    row = ctx.conn.execute(
        insert(link_table)
        .values(
            id=uuid4(),
            workspace_id=ctx.workspace_id,
            kind=kind.value,
            matched_by=matched_by.value,
            created_at=ctx.now,
            **legs,
        )
        .returning(*link_table.c)
    ).one()
    link = TransferLink.model_validate(row._asdict())
    append_event(
        ctx,
        EventType.TRANSFER_LINKED,
        link.id,
        TransferLinked(
            kind=kind,
            matched_by=matched_by,
            confirmed_movements=confirmed.movements if confirmed else [],
            confirmed_groups=confirmed.groups if confirmed else [],
            reason=reason,
            **legs,
        ),
    )
    return link


# --- Reopening what a dead link confirmed (review of PR #396) -------------------------------


def _lock_ids(ctx: CommandContext, movement_ids: Iterable[UUID], group_ids: Iterable[UUID]) -> bool:
    """_lock_rows' order by ids, SKIP LOCKED: False when any row is held elsewhere."""
    m, g = movement_table.c, group_table.c
    ids, groups = sorted(set(movement_ids), key=str), sorted(set(group_ids), key=str)
    got = (
        ctx.conn.execute(select(m.id).where(m.id.in_(ids)).with_for_update(skip_locked=True)).all()
        if ids
        else []
    )
    got_groups = (
        ctx.conn.execute(
            select(g.id).where(g.id.in_(groups)).with_for_update(skip_locked=True)
        ).all()
        if groups
        else []
    )
    return len(got) == len(ids) and len(got_groups) == len(groups)


def _reopened_hash(old: str, new_id: UUID) -> str:
    """A chain row's copy needs its own movement_hash (0041's unique index spans superseded
    rows, and source chain requires one). The superseded original keeps the sync's hash, and
    sync._stored_hashes reads every row of the account, superseded ones too, so a re-sync of
    the transaction still finds it and writes nothing new."""
    return hashlib.sha256(f"{old}:reopened:{new_id}".encode()).hexdigest()


def _copy_movement(
    ctx: CommandContext,
    old,  # noqa: ANN001
    *,
    group_id: UUID | None,
    status: MovementStatus,
    kind: MovementKind | None = None,
) -> UUID:
    """A copy of the live row `old` with `status` in `group_id` that supersedes it, with its
    events: movement.superseded on the old row, movement.proposed (or .confirmed) on the
    new. A chain row gets a hash of its own (_reopened_hash); an exchange's row none, as
    services.exchange.imports._supersede writes its corrections. `kind` re-books the copy
    (D261: a learned transfer's legs), else the old row's kind."""
    m = movement_table.c
    new_id = uuid4()
    skip = {"id", "superseded_by", "created_at", "movement_hash", "status", "group_id"}
    values = {c.name: getattr(old, c.name) for c in movement_table.c if c.name not in skip}
    if kind is not None:
        values["kind"] = kind.value
    chain = old.source == MovementSource.CHAIN.value and old.movement_hash is not None
    ctx.conn.execute(
        insert(movement_table).values(
            id=new_id,
            movement_hash=_reopened_hash(old.movement_hash, new_id) if chain else None,
            status=status.value,
            group_id=group_id,
            created_at=ctx.now,
            **values,
        )
    )
    ctx.conn.execute(update(movement_table).where(m.id == old.id).values(superseded_by=new_id))
    append_event(
        ctx, EventType.MOVEMENT_SUPERSEDED, old.id, MovementSuperseded(superseded_by=new_id)
    )
    append_event(
        ctx,
        EventType.MOVEMENT_CONFIRMED
        if status is MovementStatus.CONFIRMED
        else EventType.MOVEMENT_PROPOSED,
        new_id,
        MovementRecorded(
            account_id=old.account_id,
            asset_id=old.asset_id,
            kind=MovementKind(values["kind"]),
            source=MovementSource(old.source),
            document_id=old.document_id,
        ),
    )
    return new_id


def _reopen_side(
    ctx: CommandContext,
    side_id: UUID,
    movements: set[UUID],
    groups: set[UUID],
    linked: set[UUID],
    picked: set[UUID],
) -> int:
    """One leg's side of a dead matcher link: the movements of the leg's transaction the
    link confirmed back to proposed, and the group with them when the link confirmed it and no
    leg of it is in a current link or was ever a person's pick. Nothing when the leg was
    answered by a person (superseded), is in a current link again, or was ever in a person's
    link (`picked`, current or not: the person's pick confirmed it too). The count of
    movements reopened."""
    m, g = movement_table.c, group_table.c
    side = ctx.conn.execute(
        select(movement_table).where(m.id == side_id, m.superseded_by.is_(None))
    ).one_or_none()
    if side is None or side.id in linked or side.id in picked:
        return 0
    same = m.id == side.id if side.group_id is None else m.group_id == side.group_id
    rows = ctx.conn.execute(
        select(movement_table).where(same, m.superseded_by.is_(None)).order_by(m.index, m.id)
    ).all()
    reopen = {
        r.id
        for r in rows
        if r.id in movements
        and r.id not in linked
        and r.id not in picked
        and r.status == MovementStatus.CONFIRMED.value
    }
    group = None
    if side.group_id in groups:
        group = ctx.conn.execute(
            select(group_table).where(
                g.id == side.group_id,
                g.superseded_by.is_(None),
                g.status == GroupStatus.CONFIRMED.value,
            )
        ).one_or_none()
    if group is not None and any(r.id in linked or r.id in picked for r in rows):
        group = None  # a leg of it is in another link: only the legs, in place
    if not reopen and group is None:
        return 0
    copied = [r for r in rows if group is not None or r.id in reopen]
    if not _lock_ids(ctx, [r.id for r in copied], [group.id] if group is not None else []):
        return 0  # a person is answering it right now: the next relink
    still = {
        r.id: r.status
        for r in ctx.conn.execute(
            select(m.id, m.status).where(
                m.id.in_([r.id for r in copied]), m.superseded_by.is_(None)
            )
        )
    }
    if any(still.get(r.id) != r.status for r in copied):
        return 0  # answered meanwhile
    group_id = side.group_id
    if group is not None:
        group_id = ctx.conn.execute(
            insert(group_table)
            .values(
                workspace_id=ctx.workspace_id,
                account_id=group.account_id,
                chain=group.chain,
                tx_hash=group.tx_hash,
                occurred_at=group.occurred_at,
                kind=group.kind,
                decoder=group.decoder,
                status=GroupStatus.PROPOSED.value,
                question=group.question,
                created_at=ctx.now,
            )
            .returning(g.id)
        ).scalar_one()
        ctx.conn.execute(update(group_table).where(g.id == group.id).values(superseded_by=group_id))
        e = event_table.c
        sync_id = ctx.conn.execute(  # the run that read it, which the sync's lookups follow
            select(e.payload["sync_id"].astext)
            .where(e.entity_id == group.id, e.type == EventType.MOVEMENT_GROUP_PROPOSED.value)
            .order_by(e.seq)
            .limit(1)
        ).scalar_one_or_none()
        append_event(
            ctx,
            EventType.MOVEMENT_GROUP_PROPOSED,
            group_id,
            MovementGroupRecorded(
                account_id=group.account_id,
                chain=group.chain,
                kind=group.kind,
                reason=NO_MATCH,
                sync_id=UUID(sync_id) if sync_id else None,
            ),
        )
    for r in copied:
        status = MovementStatus.PROPOSED if r.id in reopen else MovementStatus(r.status)
        _copy_movement(ctx, r, group_id=group_id, status=status)
    return len(reopen)


def _reopen(ctx: CommandContext) -> int:
    """Review of PR #396: what a matcher's coin link confirmed goes back to proposed once the
    link is no longer current (a person re-booked one leg, or replaced the link), so it shows
    again as a card or among the wallet's open groups; never what a person confirmed or
    answered (their rows are not in the link's record, or are superseded already). Append-only:
    each row is superseded by a proposed copy (_copy_movement), a group the link confirmed by a
    proposed copy routed routing.no_match, as a sync would have written it. Idempotent: the
    recorded rows are superseded afterwards. Each run reads every dead matcher coin link; their
    number only grows (§15.1)."""
    from ..transfers import _current_links, _leg_ids

    c, e = link_table.c, event_table.c
    current = _current_links(ctx.conn)
    current_ids = {r.id for r in current}
    linked = {i for r in current for i in _leg_ids(r)}
    picked = {
        i
        for r in ctx.conn.execute(
            select(c.out_movement_id, c.in_movement_id).where(
                c.matched_by == TransferMatchedBy.USER.value
            )
        )
        for i in r
        if i is not None
    }
    dead = [
        r
        for r in ctx.conn.execute(
            select(c.id, c.out_movement_id, c.in_movement_id).where(
                c.matched_by == TransferMatchedBy.MATCHER.value,
                c.kind.in_([k.value for k in CHAIN_LINK_KINDS]),
            )
        ).all()
        if r.id not in current_ids
    ]
    if not dead:
        return 0
    payloads = dict(
        ctx.conn.execute(
            select(e.entity_id, e.payload).where(
                e.type == EventType.TRANSFER_LINKED.value,
                e.entity_id.in_([r.id for r in dead]),
            )
        ).all()
    )
    count = 0
    for link in dead:
        payload = payloads.get(link.id) or {}
        movements = {UUID(i) for i in payload.get("confirmed_movements") or []}
        groups = {UUID(i) for i in payload.get("confirmed_groups") or []}
        if not movements and not groups:
            continue  # it confirmed nothing (both legs were confirmed), or a link before this
        for side in (link.out_movement_id, link.in_movement_id):
            count += _reopen_side(ctx, side, movements, groups, linked, picked)
    return count


@dataclass
class RelinkResult:
    linked: int = 0
    confirmed: int = 0  # movements the links confirmed (D186 (1))
    skipped_locked: int = 0  # a fit left for the next run: a person was answering a leg
    busy: bool = False  # relink(wait=False) found the transfer lock taken: nothing done
    reopened: int = 0  # movements a dead matcher link had confirmed, back to proposed
    written: int = 0  # deposits written on a balance-only address (D181 (c) amended)
    # wallets a balance rise wrote a deposit on (D180/D181 amended (e) (2)): their sync is
    # queued once, so the balance check reads it the same day
    rise_wallets: set[UUID] = field(default_factory=set)
    ended: int = 0  # written deposits whose link had ended, ended with it


# --- What a person's link taught (D261) -------------------------------------------------------

# D261 (2), (3): the windows of a learned pair, the deposit after the send, the receipt after
# the withdrawal. A learned pair is directional, so the matcher's WINDOW (both ways) is not
# used here.
DEPOSIT_WINDOW = timedelta(hours=48)
WITHDRAWAL_WINDOW = timedelta(hours=24)
_DEPOSIT_KINDS = frozenset({MovementKind.CASHBACK_REWARD, MovementKind.INTERNAL_TRANSFER_IN})


def _network_fits(exchange_leg: _Row, wallet_leg: _Row) -> bool:
    """An exchange row naming a network fits only a wallet leg on that network's chain."""
    if exchange_leg.network is None:
        return True
    return registry().network(exchange_leg.network) is wallet_leg.group_chain


def _within(first: _Row, then: _Row, window: timedelta) -> bool:
    return first.occurred_at <= then.occurred_at <= first.occurred_at + window


def _hashes_agree(a: _Row, b: _Row) -> bool:
    """A learned fit never pairs two legs that both name a transaction hash and name different
    ones: the hash proves they are two transactions (the matcher and a person's pick refuse
    such a pair too; review of D261, 16 Nov 2026). Without a hash on either leg, units decide."""
    return not (a.tx_hash and b.tx_hash) or _same_hash(a, b)


def _deposit_fits(send: _Row, deposit: _Row) -> bool:
    """D261 (2): a wallet send and an exchange's crypto deposit of the same asset, the units
    equal within the chain's dust (the exchange credits what arrived), the deposit at or after
    the send and within 48 hours, never under another transaction hash (_hashes_agree)."""
    return (
        send.priced == deposit.priced
        and _network_fits(deposit, send)
        and _within(send, deposit, DEPOSIT_WINDOW)
        and _units_fit(send.leg(), deposit.leg())
        and _hashes_agree(send, deposit)
    )


def _withdrawal_fits(withdrawal: _Row, receipt: _Row) -> bool:
    """D261 (3): the received units equal the sent units less the exchange's fee_quantity
    within the chain's dust, the receipt at or after the withdrawal and within 24 hours, never
    under another transaction hash (_hashes_agree)."""
    return (
        withdrawal.priced == receipt.priced
        and _network_fits(withdrawal, receipt)
        and _within(withdrawal, receipt, WITHDRAWAL_WINDOW)
        and _units_fit(withdrawal.leg(), receipt.leg())
        and _hashes_agree(withdrawal, receipt)
    )


def _rebook(ctx: CommandContext, leg: _Row, kind: MovementKind) -> _Row:
    """The leg re-booked as `kind` by a proposed copy that supersedes it (an uncategorized
    wallet leg, an exchange's crypto Deposit read as a possible bonus); the leg itself when it
    has that kind already."""
    if leg.kind is kind:
        return leg
    m = movement_table.c
    old = ctx.conn.execute(select(movement_table).where(m.id == leg.id)).one()
    new_id = _copy_movement(
        ctx, old, group_id=leg.group_id, status=MovementStatus.PROPOSED, kind=kind
    )
    return replace(leg, id=new_id, kind=kind, status=MovementStatus.PROPOSED)


def _link_learned(
    ctx: CommandContext,
    world: _World,
    result: RelinkResult,
    out: _Row,
    in_: _Row,
    reason: LinkReason,
) -> None:
    """Write one learned pair: each leg re-booked as a transfer when it is not one yet, both
    confirmed (their groups once nothing else of them waits), the link matched_by matcher with
    the reason on its event. A leg a person is answering right now is left for the next run."""
    pair = {out.id, in_.id}
    if not (
        _code_may_confirm(ctx.conn, out, pair, learned=True)
        and _code_may_confirm(ctx.conn, in_, pair, learned=True)
    ):
        return  # a question, another leg of the transaction or a decoder waits for a person
    if not _lock_rows(ctx, (out, in_), wait_for_none=True) or not _still(ctx.conn, (out, in_)):
        result.skipped_locked += 1
        return
    world.linked |= pair
    out = _rebook(ctx, out, MovementKind.INTERNAL_TRANSFER_OUT)
    in_ = _rebook(ctx, in_, MovementKind.INTERNAL_TRANSFER_IN)
    pair = {out.id, in_.id}
    done = _Confirmed()
    result.confirmed += _confirm(ctx, out, pair, done) + _confirm(ctx, in_, pair, done)
    _write(ctx, out, in_, TransferLinkKind.CHAIN, TransferMatchedBy.MATCHER, done, reason)
    world.linked |= pair
    result.linked += 1


def _deposit_pass(ctx: CommandContext, world: _World, result: RelinkResult) -> None:
    """D261 (2): a wallet send to a learned deposit address linked to that exchange's crypto
    deposit when exactly one deposit fits the send and no other open send fits the deposit."""
    from .learned import deposit_addresses

    learned = deposit_addresses(ctx.conn)
    if not learned:
        return
    deposits = [
        d
        for d in _read_legs(
            ctx.conn,
            account_table.c.kind == AccountKind.EXCHANGE.value,
            movement_table.c.quantity > 0,
            exchange_kinds=_DEPOSIT_KINDS,
        )
        # a bonus a person confirmed is their answer: never re-booked by code
        if d.kind is MovementKind.INTERNAL_TRANSFER_IN or not d.confirmed
    ]
    sends = [
        s
        for s in world.open()
        if s.sends
        and s.account_kind is AccountKind.WALLET
        and s.kind in (MovementKind.UNCATEGORIZED, MovementKind.INTERNAL_TRANSFER_OUT)
    ]
    for send in sends:
        if send.counterparty_hmac is None or send.group_chain is None or send.id in world.linked:
            continue
        exchange = learned.get((send.group_chain.value, send.counterparty_hmac))
        if exchange is None:
            continue
        fits = [
            d
            for d in deposits
            if d.id not in world.linked and d.account_id == exchange and _deposit_fits(send, d)
        ]
        if len(fits) != 1:
            continue  # none, or several: the card asks which
        (deposit,) = fits
        if any(
            s.id != send.id and s.id not in world.linked and _deposit_fits(s, deposit)
            for s in world.open()
            if s.sends and s.account_kind is AccountKind.WALLET
        ) or any(s.id not in world.linked for s in world.rivals(send, deposit)):
            # another open send fits the deposit too, a wallet's (by this pass's fit, whatever
            # it was booked as) or an own exchange's withdrawal (by the matcher's, as
            # _withdrawal_pass): the card asks which (review of D261, 16 Nov 2026)
            continue
        _link_learned(ctx, world, result, send, deposit, "deposit_address")


def _withdrawal_pass(ctx: CommandContext, world: _World, result: RelinkResult) -> None:
    """D261 (3): an exchange's withdrawal linked to a receipt on an own address the person
    paired with that exchange, when exactly one receipt fits the withdrawal and no other open
    send fits the receipt. Never by the chain's sender address."""
    from .learned import withdrawal_pairs

    pairs = withdrawal_pairs(ctx.conn)
    if not pairs:
        return
    open_legs = world.open()
    withdrawals = [
        w
        for w in open_legs
        if w.sends
        and w.account_kind is AccountKind.EXCHANGE
        and w.kind is MovementKind.INTERNAL_TRANSFER_OUT
    ]
    receipts = [
        r
        for r in open_legs
        if not r.sends
        and r.account_kind is AccountKind.WALLET
        and r.address_id is not None
        and r.kind in (MovementKind.UNCATEGORIZED, MovementKind.INTERNAL_TRANSFER_IN)
    ]
    for w in withdrawals:
        if w.id in world.linked:
            continue
        fits = [
            r
            for r in receipts
            if r.id not in world.linked
            and (w.account_id, r.address_id) in pairs
            and _withdrawal_fits(w, r)
        ]
        if len(fits) != 1:
            continue  # none, or several: the card asks which
        (receipt,) = fits
        if any(
            x.id != w.id and x.id not in world.linked and _withdrawal_fits(x, receipt)
            for x in withdrawals
        ) or any(s.id not in world.linked for s in world.rivals(w, receipt)):
            continue  # another open send fits the receipt too: the card asks which
        _link_learned(ctx, world, result, w, receipt, "withdrawal_pair")


def relink(ctx: CommandContext, *, wait: bool = True) -> RelinkResult:
    """Every open coin leg of the workspace linked where the module docstring says; the
    counts. Idempotent: a second run finds every written pair linked.

    wait=False (the hook after a person's answer on an exchange's movement, which holds that
    movement's row and not the exchange's account row, so it may not wait for the transfer
    lock: services.transfers._lock's order): when another linker holds the lock nothing is
    done and `busy` says so; the next sync or import links what is left."""
    from ..transfers import _lock, _try_lock

    if wait:
        _lock(ctx)
    elif not _try_lock(ctx):
        return RelinkResult(busy=True)
    result = RelinkResult(reopened=_reopen(ctx), ended=_end_orphans(ctx))
    world = _World.read(ctx.conn)
    for leg in [r for r in world.open() if r.sends]:
        if leg.id in world.linked:
            continue
        found = world.match(leg, world.receivers(leg))
        if found.result != "linked" or found.counterpart is None or found.link is None:
            continue
        other = next(r for r in world.legs if str(r.id) == found.counterpart.ref)
        if world.rivals(leg, other):
            continue  # two sends fit one receipt: the card asks which
        if not _fits(leg, other, found.link):
            continue  # part of the coins went elsewhere: a transfer.partial card
        if found.link is not TransferLinkKind.CHAIN and not _learned(world, leg, other, found.link):
            continue  # a bridge or wrap the workspace has not confirmed: a person's pick
        pair = {leg.id, other.id}
        reason: LinkReason = "confirmed"
        if not (leg.confirmed and other.confirmed):
            reason = "hash"
            if found.link is not TransferLinkKind.CHAIN or not _same_hash(leg, other):
                continue  # an amount-only fit, a bridge or a wrap waits for a person
            if not (
                _code_may_confirm(ctx.conn, leg, pair) and _code_may_confirm(ctx.conn, other, pair)
            ):
                continue
        if not _lock_rows(ctx, (leg, other), wait_for_none=True) or not _still(
            ctx.conn, (leg, other)
        ):
            result.skipped_locked += 1
            continue
        done = _Confirmed()
        result.confirmed += _confirm(ctx, leg, pair, done) + _confirm(ctx, other, pair, done)
        _write(ctx, leg, other, found.link, TransferMatchedBy.MATCHER, done, reason)
        world.linked |= pair
        result.linked += 1
    _deposit_pass(ctx, world, result)
    _withdrawal_pass(ctx, world, result)
    _balance_only_pass(ctx, world, result)
    _balance_rise_pass(ctx, world, result)
    if result.rise_wallets:
        # D180/D181 amended (e) (2): the wallet's balance check reads the deposit a rise
        # wrote at its next run, queued now in the caller's transaction (after a sync, an
        # import or an answer alike) rather than the next morning
        from hausbuch.jobs.sync_wallets import enqueue_sync_wallet

        for account_id in sorted(result.rise_wallets, key=str):
            enqueue_sync_wallet(
                ctx.conn, workspace_id=ctx.workspace_id, account_id=account_id, once=True
            )
    if result.linked or result.skipped_locked or result.reopened or result.ended:
        logger.info(
            "chain transfers relinked",
            extra={
                "fields": {
                    "event": "chain_relink",
                    "linked": result.linked,
                    "confirmed": result.confirmed,
                    "skipped_locked": result.skipped_locked,
                    "reopened": result.reopened,
                    "written": result.written,
                    "ended": result.ended,
                }
            },
        )
    return result


def relink_after_answer(ctx: CommandContext) -> None:
    """The hook after a person confirms or answers an exchange's coin movement: relink in the
    caller's transaction, without waiting for the transfer lock (relink's wait=False); a
    withdrawal confirmed on a balance-only chain queues its wallet's sync, which looks the
    deposit up by its hash (D181 (c) amended 16 Nov 2026)."""
    from .sync import queue_deposit_lookups

    relink(ctx, wait=False)
    queue_deposit_lookups(ctx)


def relink_after_sync(
    engine: Engine, workspace_id: UUID, *, actor: Actor, clock: Callable[[], datetime]
) -> None:
    """The hook after a wallet sync job's addresses ran (services.chain.sync.sync_wallets): one
    relink in its own transaction, so the linker never fails a sync; a failure is logged by
    its class name and the next run tries again. Then, in a transaction of its own, the
    entries worth under a cent are booked (services.tiny_entries, phase 10 §7.42 (c))."""
    try:
        with workspace_transaction(engine, workspace_id) as conn:
            relink(new_command(conn, workspace_id, actor, now=clock()))
    except Exception as exc:  # noqa: BLE001 - class name only: a message can quote data
        logger.error(
            "chain transfers not relinked",
            extra={"fields": {"event": "chain_relink_failed", "exc_type": type(exc).__name__}},
        )
    from ..tiny_entries import book_after

    book_after(engine, workspace_id, actor=actor, clock=clock)  # phase 10 §7.42 (c), D596


# --- A link by hand -------------------------------------------------------------------------


def is_coin_link(conn: Connection, body: TransferLinkCreate) -> bool:
    """Whether POST /transfers names two coin movements (this module's), not EUR legs."""
    if body.out_movement_id is None or body.in_movement_id is None:
        return False
    m, a = movement_table.c, asset_table.c
    kinds = conn.execute(
        select(a.kind)
        .select_from(movement_table.join(asset_table, a.id == m.asset_id))
        .where(m.id.in_([body.out_movement_id, body.in_movement_id]))
    ).scalars()
    return any(k == AssetKind.CRYPTO.value for k in kinds)


def link_by_hand(
    ctx: CommandContext, body: TransferLinkCreate, *, freed: frozenset[UUID] = frozenset()
) -> TransferLink:
    """POST /transfers for two coin legs (services.transfers.link_by_hand calls it after its
    locks): the person's pick on a transfer.proposed or transfer.ambiguous card. 404 for a leg
    that is no open coin leg; the pair linked already returns its link; 409 when a leg is in
    another link or being answered right now; 422 transfer.legs_invalid when the matcher does
    not fit the pair or reads another kind than the body names. Both legs are confirmed by the
    person's answer (their groups too, once nothing else of them waits), then linked
    (matched_by user).

    freed: the legs of the link services.transfers.unlink replaces (that link still current
    while the replacement is written): counted as free, and a replacement of the same pair is
    written anew rather than returned."""
    from ..transfers import _link_of

    assert body.out_movement_id is not None and body.in_movement_id is not None
    world = _World.read(ctx.conn)
    by_id = {r.id: r for r in world.legs}
    out, in_ = by_id.get(body.out_movement_id), by_id.get(body.in_movement_id)
    if out is None:
        raise NotFoundError("movement", body.out_movement_id)
    if in_ is None:
        raise NotFoundError("movement", body.in_movement_id)
    already = None if freed else _link_of(ctx.conn, out.id, in_.id)
    if already is not None:
        return _learn_on_link(ctx, body, out, in_, already)
    linked = world.linked - freed
    if out.id in linked or in_.id in linked:
        raise ConflictError("a leg of this transfer is linked already")
    found = world.match(out, [in_]) if out.sends and not in_.sends else None
    if found is None or found.result != "linked" or found.link is not body.kind:
        raise RuleViolationError(
            [TRANSFER_LEGS_INVALID], "these two coin legs are no transfer of this kind"
        )
    if not _fits(out, in_, found.link):
        raise RuleViolationError(
            [TRANSFER_UNITS_DIFFER], "the receiving leg holds other units than were sent"
        )
    _lock_rows(ctx, (out, in_), wait_for_none=False)
    if not _still(ctx.conn, (out, in_)):
        raise ConflictError("a leg of this transfer was answered meanwhile")
    pair = {out.id, in_.id}
    _confirm(ctx, out, pair)
    _confirm(ctx, in_, pair)
    link = _write(ctx, out, in_, found.link, TransferMatchedBy.USER)
    return _learn_on_link(ctx, body, out, in_, link)


def _learn_on_link(
    ctx: CommandContext, body: TransferLinkCreate, out: _Row, in_: _Row, link: TransferLink
) -> TransferLink:
    """D261 (2), (3): the remember box of a person's link. A wallet send linked to an
    exchange's deposit teaches the exchange's deposit address; an exchange's withdrawal linked
    to a receipt on an own address teaches the pair. Then the relink runs at once in the same
    transaction (the transfer lock is held already), so what waits clears itself (D261 (4)).
    The link carries the outcome; a box that does not apply to the pair is ignored. An address
    learned for another exchange raises the plain ConflictError, and nothing is written."""
    from .learned import learn_deposit_address, learn_withdrawal_pair

    outcome = None
    wallet, exchange = AccountKind.WALLET, AccountKind.EXCHANGE
    if (
        getattr(body, "remember_deposit_address", False)
        and out.account_kind is wallet
        and in_.account_kind is exchange
    ):
        outcome = learn_deposit_address(ctx, in_.account_id, out.id)
    elif (
        getattr(body, "remember_withdrawal_pair", False)
        and out.account_kind is exchange
        and in_.account_kind is wallet
        and in_.address_id is not None
    ):
        outcome = learn_withdrawal_pair(ctx, out.account_id, in_.address_id, out.id)
    if outcome == "learned":
        relink(ctx)
    return link if outcome is None else link.model_copy(update={"learned": outcome})


# --- Releasing a link code wrote from a learned row (D261, review fixes 16 Nov 2026) ----------

LEARNED_REASONS: frozenset[str] = frozenset({"deposit_address", "withdrawal_pair"})
RISE_REASONS: frozenset[str] = frozenset({balance_rise.RISE, balance_rise.FIRST_READING})


def _releasable(link, reason: str | None) -> bool:  # noqa: ANN001 - a transfer_link row
    """A link „Verknüpfung lösen“ ends: one code wrote from a learned row or from a
    balance-only address's rise or first reading (reasons balance_rise, first_reading,
    D180/D181 amended (e) (2) and (f)), or a person's pick of an own wallet on a balance-only
    chain (reason own_wallet, D181 (c) amended)."""
    if link.matched_by == TransferMatchedBy.MATCHER.value:
        return reason in LEARNED_REASONS or reason in RISE_REASONS
    return reason == "own_wallet"


def _link_payloads(conn: Connection, link_ids: Sequence[UUID]) -> dict[UUID, dict]:
    """Each link's transfer.linked payload (its reason, what it confirmed)."""
    if not link_ids:
        return {}
    e = event_table.c
    return {
        r.entity_id: (r.payload or {})
        for r in conn.execute(
            select(e.entity_id, e.payload).where(
                e.type == EventType.TRANSFER_LINKED.value, e.entity_id.in_(list(link_ids))
            )
        )
    }


def learned_links(
    conn: Connection, movement_ids: Iterable[UUID], *, links: Sequence[Row] | None = None
) -> dict[UUID, UUID]:
    """movement id → the current link code wrote from a learned row that it is a leg of, or a
    person's pick of an own wallet on a balance-only chain (D181 (c) amended 16 Nov 2026):
    what „Verknüpfung lösen“ offers on the exchange's movement rows. `links`: the current
    links (services.transfers._current_links) when the caller has read them already."""
    from ..transfers import _current_links

    ids = set(movement_ids)
    rows = [
        r
        for r in (_current_links(conn) if links is None else links)
        if r.kind == TransferLinkKind.CHAIN.value
        and (r.out_movement_id in ids or r.in_movement_id in ids)
    ]
    payloads = _link_payloads(conn, [r.id for r in rows])
    out: dict[UUID, UUID] = {}
    for r in rows:
        if _releasable(r, payloads.get(r.id, {}).get("reason")):
            out[r.out_movement_id] = r.id
            out[r.in_movement_id] = r.id
    return out


def release_learned_link(ctx: CommandContext, link_id: UUID) -> None:
    """POST /transfers/{id}/release, „Verknüpfung lösen“ (D261, review fixes 16 Nov 2026): a
    chain link code wrote from a learned deposit address or withdrawal pair ends, and so does
    a person's pick of an own wallet on a balance-only chain (D181 (c) amended 16 Nov 2026),
    whose written deposit ends with it (_end_written) while what the link confirmed of the
    withdrawal returns to proposed. Otherwise both legs go
    back to proposed (their groups too when the link confirmed them), as a dead matcher link's
    legs do (_reopen_side), so they show again as a card; the learned row that produced the
    link ends with it, its account.*_forgotten event naming the link, so the next relink cannot
    write the pair again; a person may teach again with a correct link. transfer.unlinked on
    the link (no replacement). The caller holds the transfer lock (services.transfers.release).

    404 for an unknown link; 409 for a link that is no longer current, a link proven by its
    transaction hash (the hash is the proof: one transaction), any link a person or the matcher
    wrote otherwise (a person's link is replaced through „Verknüpfung ändern“), and when a leg
    is being answered right now."""
    from ..transfers import _current_links, _leg_ids
    from .learned import forget_for_link

    c = link_table.c
    link = ctx.conn.execute(select(link_table).where(c.id == link_id)).one_or_none()
    if link is None:
        raise NotFoundError("transfer", link_id)
    current = _current_links(ctx.conn)
    if link.id not in {r.id for r in current}:
        raise ConflictError("Diese Verknüpfung besteht nicht mehr.")
    payload = _link_payloads(ctx.conn, [link.id]).get(link.id, {})
    reason = payload.get("reason")
    if link.kind == TransferLinkKind.CHAIN.value and reason == "hash":
        raise ConflictError(
            "Diese Verknüpfung beruht auf derselben Transaktion (gleicher Hash); "
            "sie lässt sich nicht lösen."
        )
    if link.kind != TransferLinkKind.CHAIN.value or not _releasable(link, reason):
        raise ConflictError(
            "Nur eine Verknüpfung, die die App über eine gemerkte Adresse gesetzt hat, "
            "lässt sich hier lösen."
        )
    out_id, in_id = link.out_movement_id, link.in_movement_id
    linked = {i for r in current if r.id != link.id for i in _leg_ids(r)}
    written = _written_deposits(ctx.conn, [in_id])
    if written:
        # D181 (c) amended: the deposit the app wrote is nothing but the link's consequence, so
        # it ends with it; the withdrawal returns to what it was before the link confirmed it,
        # and the pair (exchange, address) is forgotten, so the next withdrawals wait.
        if not _end_written(ctx, written[0]):
            raise ConflictError("Eine Seite wird gerade bearbeitet. Bitte noch einmal versuchen.")
        forget_for_link(ctx, "withdrawal_pair", out_id, in_id, link.id)
        movements = {UUID(i) for i in payload.get("confirmed_movements") or []}
        _reopen_side(ctx, out_id, movements, set(), linked, set())
        append_event(ctx, EventType.TRANSFER_UNLINKED, link.id, TransferUnlinked())
        return
    forget_for_link(ctx, reason, out_id, in_id, link.id)
    movements = {UUID(i) for i in payload.get("confirmed_movements") or []} | {out_id, in_id}
    groups = {UUID(i) for i in payload.get("confirmed_groups") or []}
    for side in (out_id, in_id):
        _reopen_side(ctx, side, movements, groups, linked, set())
    if link.id in {r.id for r in _current_links(ctx.conn)}:
        # neither leg could be reopened: one is being answered right now (nothing is kept)
        raise ConflictError("Eine Seite wird gerade bearbeitet. Bitte noch einmal versuchen.")
    append_event(ctx, EventType.TRANSFER_UNLINKED, link.id, TransferUnlinked())


# --- Deposits written on a balance-only address (D181 (c) amended 16 Nov 2026) --------------


def _balance_only(chain: Chain | None) -> bool:
    return chain is not None and registry().chain(chain).source is ChainSourceKind.EVM_RPC_BALANCE


def _native_balance_only_chain(priced: str) -> Chain | None:
    """The one balance-only chain whose native coin `priced` is (BNB: BNB Smart Chain)."""
    found = [
        r.code
        for r in registry().chains
        if r.source is ChainSourceKind.EVM_RPC_BALANCE and r.native_symbol == priced
    ]
    return found[0] if len(found) == 1 else None


def _awaits_history(leg: _Row) -> bool:
    """An exchange's withdrawal its withdrawal history has not completed yet (D178 (4)):
    no hash, at an exchange whose transaction export names none (Binance)."""
    return (
        leg.account_kind is AccountKind.EXCHANGE
        and leg.kind is MovementKind.INTERNAL_TRANSFER_OUT
        and leg.tx_hash is None
        and leg.provider in WITHDRAWALS_COMPLETED_BY_HISTORY
    )


def _own_wallet_chain(leg: _Row, unknown: Iterable[UUID] = ()) -> Chain | None:
    """The balance-only chain an exchange's withdrawal may be booked to by a written deposit,
    or None: a withdrawal (internal_transfer_out) of the chain's native coin that no hash can
    prove. One naming the chain's network needs a hash the node did not know a day after it
    was sent (`unknown`, sync.remembered_unknown); a hash not looked up yet waits for the
    lookup, and a withdrawal not completed yet has none. One naming no network (BISON's
    export) names no hash either, and its coin says the chain. A token is never offered: the
    node's balance of the native coin is what proves a written deposit. An exchange whose
    withdrawals its withdrawal history completes (Binance) is never offered before that: its
    row is the gross amount with the fee unknown, and the history then brings the hash, so
    the deposit is looked up by hash (review of 16 Nov 2026)."""
    if (
        leg.account_kind is not AccountKind.EXCHANGE
        or leg.kind is not MovementKind.INTERNAL_TRANSFER_OUT
        or not leg.sends
    ):
        return None
    if leg.network is not None:
        chain = registry().network(leg.network)
        if not _balance_only(chain) or leg.tx_hash is None or leg.id not in set(unknown):
            return None
    elif leg.tx_hash is not None or _awaits_history(leg):
        return None
    else:
        chain = _native_balance_only_chain(leg.priced)
    if chain is None or registry().chain(chain).native_symbol != leg.priced:
        return None
    return chain


def _own_wallet_choices(conn: Connection, chain: Chain) -> list[OwnWalletChoice]:
    """The active own addresses on `chain`, by wallet label and masked address (D179)."""
    w, acc = address_table.c, account_table.c
    rows = conn.execute(
        select(w.id, w.account_id, acc.label, w.chain, w.address_masked)
        .select_from(address_table.join(account_table, acc.id == w.account_id))
        .where(w.active.is_(True), w.chain == chain.value)
        .order_by(acc.label, w.id)
    ).all()
    return [
        OwnWalletChoice(
            address_id=r.id,
            account_id=r.account_id,
            account_label=r.label,
            chain=r.chain,
            address_masked=r.address_masked,
        )
        for r in rows
    ]


def _balance_only_pairs(conn: Connection) -> dict[UUID, list[tuple[UUID, Chain]]]:
    """exchange → the active own addresses on a balance-only chain it is learned to pay."""
    from .learned import withdrawal_pairs

    pairs = withdrawal_pairs(conn)
    if not pairs:
        return {}
    w = address_table.c
    chains = {
        r.id: Chain(r.chain)
        for r in conn.execute(
            select(w.id, w.chain).where(
                w.id.in_(sorted({a for _, a in pairs}, key=str)), w.active.is_(True)
            )
        )
    }
    out: dict[UUID, list[tuple[UUID, Chain]]] = {}
    for exchange, address in sorted(pairs, key=lambda p: (str(p[0]), str(p[1]))):
        chain = chains.get(address)
        if chain is not None and _balance_only(chain):
            out.setdefault(exchange, []).append((address, chain))
    return out


def _written_groups():  # noqa: ANN202 - a scalar subquery
    """The groups the app wrote as deposits (their movement_group.confirmed event's reason)."""
    e = event_table.c
    return select(e.entity_id).where(
        e.type == EventType.MOVEMENT_GROUP_CONFIRMED.value,
        e.payload["reason"].astext == CHAIN_WRITTEN_DEPOSIT,
    )


def _written_deposits(conn: Connection, movement_ids: Iterable[UUID] | None = None) -> list:
    """The live deposits the app wrote (not ended), optionally only among `movement_ids`."""
    m = movement_table.c
    where = [m.group_id.in_(_written_groups()), m.superseded_by.is_(None), m.quantity != 0]
    if movement_ids is not None:
        where.append(m.id.in_(list(movement_ids)))
    return conn.execute(select(movement_table).where(*where).order_by(m.occurred_at, m.id)).all()


def _deposit_units(withdrawal: _Row) -> Decimal:
    return abs(withdrawal.quantity) - (withdrawal.fee_quantity or Decimal(0))


def _write_deposit(ctx: CommandContext, withdrawal: _Row, address, chain: Chain) -> _Row:  # noqa: ANN001 - a wallet_address row
    """The deposit of `withdrawal` on the own `address`: a confirmed group of kind
    exchange_transfer routed routing.chain_written_deposit, with one confirmed
    internal_transfer_in of the chain's native coin (source user), the withdrawal less its
    fee, on its date. The group's hash is the withdrawal's when it names one (so the sync
    never looks it up again), else one naming the withdrawal."""
    from .sync import chain_asset

    units = _deposit_units(withdrawal)
    if units <= 0:
        raise RuleViolationError(
            [TRANSFER_UNITS_DIFFER], "the exchange's fee is all of the withdrawal"
        )
    asset = chain_asset(ctx, AssetKey(chain=chain, contract=None))
    g, m = group_table.c, movement_table.c
    group_id = ctx.conn.execute(
        insert(group_table)
        .values(
            workspace_id=ctx.workspace_id,
            account_id=address.account_id,
            chain=chain.value,
            tx_hash=withdrawal.tx_hash or f"exchange-withdrawal:{withdrawal.id}",
            occurred_at=withdrawal.occurred_at,
            kind=GroupKind.EXCHANGE_TRANSFER.value,
            status=GroupStatus.CONFIRMED.value,
            created_at=ctx.now,
        )
        .returning(g.id)
    ).scalar_one()
    append_event(
        ctx,
        EventType.MOVEMENT_GROUP_CONFIRMED,
        group_id,
        MovementGroupRecorded(
            account_id=address.account_id,
            chain=chain.value,
            kind=GroupKind.EXCHANGE_TRANSFER.value,
            reason=CHAIN_WRITTEN_DEPOSIT,
        ),
    )
    movement_id = ctx.conn.execute(
        insert(movement_table)
        .values(
            workspace_id=ctx.workspace_id,
            account_id=address.account_id,
            asset_id=asset.id,
            kind=MovementKind.INTERNAL_TRANSFER_IN.value,
            quantity=units,
            occurred_at=withdrawal.occurred_at,
            tx_hash=withdrawal.tx_hash,
            source=MovementSource.USER.value,
            status=MovementStatus.CONFIRMED.value,
            group_id=group_id,
            address_id=address.id,
            index="0",
            created_at=ctx.now,
        )
        .returning(m.id)
    ).scalar_one()
    append_event(
        ctx,
        EventType.MOVEMENT_CONFIRMED,
        movement_id,
        MovementRecorded(
            account_id=address.account_id,
            asset_id=asset.id,
            kind=MovementKind.INTERNAL_TRANSFER_IN,
            source=MovementSource.USER,
        ),
    )
    [deposit] = _read_legs(ctx.conn, m.id == movement_id)
    if not _fits(withdrawal, deposit, TransferLinkKind.CHAIN):  # pragma: no cover - by its units
        raise RuleViolationError([TRANSFER_UNITS_DIFFER], "the written deposit does not fit")
    return deposit


def _end_written(ctx: CommandContext, move) -> bool:  # noqa: ANN001 - a live asset_movement row
    """A written deposit ended (append-only): its group superseded by a confirmed group routed
    routing.chain_written_deposit_ended whose one movement, of 0 units and kind uncategorized
    (no lot, no leg, nothing in the balance check), supersedes the deposit. False when a row
    is held elsewhere right now or was ended meanwhile."""
    g, m = group_table.c, movement_table.c
    if not _lock_ids(ctx, [move.id], [move.group_id]):
        return False
    if (
        ctx.conn.execute(select(m.id).where(m.id == move.id, m.superseded_by.is_(None))).first()
        is None
    ):
        return False
    group = ctx.conn.execute(select(group_table).where(g.id == move.group_id)).one()
    new_group = ctx.conn.execute(
        insert(group_table)
        .values(
            workspace_id=ctx.workspace_id,
            account_id=group.account_id,
            chain=group.chain,
            tx_hash=group.tx_hash,
            occurred_at=group.occurred_at,
            kind=group.kind,
            status=GroupStatus.CONFIRMED.value,
            created_at=ctx.now,
        )
        .returning(g.id)
    ).scalar_one()
    append_event(
        ctx,
        EventType.MOVEMENT_GROUP_CONFIRMED,
        new_group,
        MovementGroupRecorded(
            account_id=group.account_id,
            chain=group.chain,
            kind=group.kind,
            reason=CHAIN_WRITTEN_DEPOSIT_ENDED,
        ),
    )
    new_id = ctx.conn.execute(
        insert(movement_table)
        .values(
            workspace_id=ctx.workspace_id,
            account_id=move.account_id,
            asset_id=move.asset_id,
            kind=MovementKind.UNCATEGORIZED.value,
            quantity=Decimal(0),
            occurred_at=move.occurred_at,
            tx_hash=move.tx_hash,
            source=MovementSource.USER.value,
            status=MovementStatus.CONFIRMED.value,
            group_id=new_group,
            address_id=move.address_id,
            index=move.index,
            created_at=ctx.now,
        )
        .returning(m.id)
    ).scalar_one()
    ctx.conn.execute(update(movement_table).where(m.id == move.id).values(superseded_by=new_id))
    append_event(
        ctx, EventType.MOVEMENT_SUPERSEDED, move.id, MovementSuperseded(superseded_by=new_id)
    )
    append_event(
        ctx,
        EventType.MOVEMENT_CONFIRMED,
        new_id,
        MovementRecorded(
            account_id=move.account_id,
            asset_id=move.asset_id,
            kind=MovementKind.UNCATEGORIZED,
            source=MovementSource.USER,
        ),
    )
    if group.superseded_by is None:
        ctx.conn.execute(
            update(group_table).where(g.id == group.id).values(superseded_by=new_group)
        )
    return True


def _end_orphans(ctx: CommandContext) -> int:
    """Every written deposit no current link holds (its withdrawal re-booked, its link replaced
    or released) ended; the count. A row held elsewhere waits for the next relink."""
    from ..transfers import _current_links, _leg_ids

    rows = _written_deposits(ctx.conn)
    if not rows:
        return 0
    linked = {i for r in _current_links(ctx.conn) for i in _leg_ids(r)}
    return sum(1 for r in rows if r.id not in linked and _end_written(ctx, r))


def end_orphaned_deposits(ctx: CommandContext) -> int:
    """For services.transfers.unlink: the deposit a replaced link held ends at once."""
    return _end_orphans(ctx)


def _covered(conn: Connection, address_id: UUID, chain: Chain, withdrawal: _Row) -> bool:
    """Whether the address's last read balance, read after the withdrawal, covers the
    deposits on it plus this one: the latest succeeded sync that read a balance of the
    native coin, started after the withdrawal. No such read: it waits for the next one."""
    s, m, a = sync_table.c, movement_table.c, asset_table.c
    read = conn.execute(
        select(s.balances, s.started_at)
        .where(
            s.address_id == address_id,
            s.status == WalletSyncStatus.SUCCEEDED.value,
            s.balances.is_not(None),
        )
        .order_by(s.started_at.desc(), s.id.desc())
        .limit(1)
    ).first()
    if read is None or read.started_at <= withdrawal.occurred_at:
        return False
    native = (read.balances or {}).get("native")
    if native is None:
        return False
    balance = Decimal(int(native)).scaleb(-registry().chain(chain).native_decimals)
    held = conn.execute(
        select(func.coalesce(func.sum(m.quantity), 0))
        .select_from(movement_table.join(asset_table, a.id == m.asset_id))
        .where(
            m.address_id == address_id,
            m.superseded_by.is_(None),
            a.chain == chain.value,
            a.contract_address.is_(None),
        )
    ).scalar_one()
    return Decimal(held) + _deposit_units(withdrawal) <= balance


def _balance_only_pass(ctx: CommandContext, world: _World, result: RelinkResult) -> None:
    """D181 (c) amended: an exchange's withdrawal of a balance-only chain's native coin that
    names no hash, from an exchange learned to pay exactly one own address on that chain,
    gets its deposit written and linked (matched_by matcher, reason withdrawal_pair) while
    the address's last read balance covers it (_covered, re-read per withdrawal, so two
    waiting withdrawals never pass on one balance); otherwise it waits on its card."""
    learned = _balance_only_pairs(ctx.conn)
    if not learned:
        return
    for leg in world.open():
        if leg.id in world.linked or leg.tx_hash is not None:
            continue
        chain = _own_wallet_chain(leg)
        if chain is None:
            continue
        targets = [a for a, c in learned.get(leg.account_id, []) if c is chain]
        if len(targets) != 1 or not _covered(ctx.conn, targets[0], chain, leg):
            continue  # several addresses, or the balance does not cover it: the card
        if not _lock_rows(ctx, (leg,), wait_for_none=True) or not _still(ctx.conn, (leg,)):
            result.skipped_locked += 1
            continue
        address = ctx.conn.execute(
            select(address_table).where(address_table.c.id == targets[0])
        ).one()
        deposit = _write_deposit(ctx, leg, address, chain)
        pair = {leg.id, deposit.id}
        done = _Confirmed()
        result.confirmed += _confirm(ctx, leg, pair, done)
        _write(
            ctx,
            leg,
            deposit,
            TransferLinkKind.CHAIN,
            TransferMatchedBy.MATCHER,
            done,
            "withdrawal_pair",
        )
        world.linked |= pair
        result.linked += 1
        result.written += 1


def _rise_released(conn: Connection) -> set[UUID]:
    """The withdrawals that were the out leg of a link to a deposit the app wrote (whatever
    the link's reason: a balance rise, a person's „An eigene Wallet“, a learned withdrawal
    pair) which is no longer current, and every row that superseded one since (a release
    returns the withdrawal to proposed, _reopen_side): such a link was released by a person
    („Verknüpfung lösen“) or ended by a re-booking, and code never pairs the withdrawal by its
    units again (review of PR #909, 4 Dec 2026); its card waits for the person, who may still
    pick it by hand."""
    from ..transfers import _current_links  # it imports this module

    c, m = link_table.c, movement_table.c
    current = {r.id for r in _current_links(conn)}
    ids = {
        row.out_movement_id
        for row in conn.execute(
            select(c.id, c.out_movement_id)
            .select_from(link_table.join(movement_table, m.id == c.in_movement_id))
            .where(m.group_id.in_(_written_groups()))
        ).all()
        if row.id not in current
    }
    frontier = set(ids)
    while frontier:
        later = set(
            conn.execute(
                select(m.superseded_by).where(
                    m.id.in_(list(frontier)), m.superseded_by.is_not(None)
                )
            ).scalars()
        )
        frontier = later - ids
        ids |= frontier
    return ids


def _rise_addresses(conn: Connection, chain: Chain) -> list[tuple]:
    """The active own addresses on `chain` as (wallet_address row, RiseAddress): the ledger
    (Σ the address's live movements of the native coin, confirmed and proposed: D186 (2)'s
    sum), the stored readings of its native balance (succeeded runs with balances, oldest
    first) with the token balances stored beside it, and the ledger of each token (D180/D181
    amended (f) (1)(b); a token now marked spam is left out, as the reconciliation does)."""
    from .sync import _quantity_to_units  # it imports this module

    w, s, m, a = address_table.c, sync_table.c, movement_table.c, asset_table.c
    decimals = registry().chain(chain).native_decimals
    spam = set(
        conn.execute(
            select(a.contract_address).where(
                a.chain == chain.value, a.contract_address.is_not(None), a.spam.is_(True)
            )
        ).scalars()
    )
    out = []
    for address in conn.execute(
        select(address_table).where(w.active.is_(True), w.chain == chain.value).order_by(w.id)
    ).all():
        held = conn.execute(
            select(func.coalesce(func.sum(m.quantity), 0))
            .select_from(movement_table.join(asset_table, a.id == m.asset_id))
            .where(
                m.address_id == address.id,
                m.superseded_by.is_(None),
                a.chain == chain.value,
                a.contract_address.is_(None),
            )
        ).scalar_one()
        token_ledger: dict[str, int] = {}
        for t in conn.execute(
            select(a.contract_address, a.decimals, func.sum(m.quantity).label("total"))
            .select_from(movement_table.join(asset_table, a.id == m.asset_id))
            .where(
                m.address_id == address.id,
                m.superseded_by.is_(None),
                a.chain == chain.value,
                a.contract_address.is_not(None),
            )
            .group_by(a.contract_address, a.decimals)
        ).all():
            if t.contract_address in spam:
                continue
            token_ledger[t.contract_address] = token_ledger.get(
                t.contract_address, 0
            ) + _quantity_to_units(Decimal(t.total), t.decimals)
        readings = tuple(
            balance_rise.Reading(
                r.started_at,
                r.finished_at,
                int(r.balances["native"]),
                {
                    k: int(v)
                    for k, v in r.balances.items()
                    if k != "native" and k not in spam and v is not None
                },
            )
            for r in conn.execute(
                select(s.started_at, s.finished_at, s.balances)
                .where(
                    s.address_id == address.id,
                    s.status == WalletSyncStatus.SUCCEEDED.value,
                    s.balances.is_not(None),
                    s.finished_at.is_not(None),
                )
                .order_by(s.started_at, s.created_at, s.id)
            )
            if isinstance(r.balances, dict) and r.balances.get("native") is not None
        )
        ledger = Decimal(held).scaleb(decimals)
        if ledger != ledger.to_integral_value():  # pragma: no cover - numeric(38,18) holds wei
            continue
        out.append(
            (
                address,
                balance_rise.RiseAddress(str(address.id), int(ledger), readings, token_ledger),
            )
        )
    return out


def _balance_rise_pass(ctx: CommandContext, world: _World, result: RelinkResult) -> None:
    """D180/D181 amended (e) (2): an exchange's withdrawal of a balance-only chain's native
    coin that names no network and no hash (Kraken's ledgers, BISON's export), paired with
    the rise of an own address's balance by rules/chain/balance_rise: exactly its units on
    the one address that rose by them, between a stored reading without them and the next,
    inside the 48 hours. Each such pair gets its deposit written and linked (matched_by
    matcher, reason balance_rise), the withdrawal confirmed (D186 (1) amended as D261
    amended it: code knows both sides of the value); anything else waits on its card. A
    withdrawal whose link to a written deposit was released, whatever its reason, is never
    paired by units again (_rise_released). Runs
    after the learned pair's pass, whose links it then sees in the ledger."""
    released: set[UUID] | None = None
    for row in registry().chains:
        if row.source is not ChainSourceKind.EVM_RPC_BALANCE:
            continue
        chain = row.code
        legs = {
            str(leg.id): leg
            for leg in world.open()
            if leg.id not in world.linked
            and _own_wallet_chain(leg) is chain
            and balance_rise.candidate(chain, leg.priced, leg.network, leg.tx_hash)
        }
        if not legs:
            continue
        released = _rise_released(ctx.conn) if released is None else released
        withdrawals = []
        for ref, leg in legs.items():
            units = balance_rise.base_units(leg.quantity, leg.fee_quantity, row.native_decimals)
            if units is not None:
                withdrawals.append(
                    balance_rise.RiseWithdrawal(ref, units, leg.occurred_at, leg.id in released)
                )
        if not withdrawals:
            continue
        addresses = _rise_addresses(ctx.conn, chain)
        by_ref = {rise.ref: address for address, rise in addresses}
        for ref, (address_ref, reason) in balance_rise.pair(
            [rise for _, rise in addresses], withdrawals
        ).items():
            leg = legs[ref]
            if not _lock_rows(ctx, (leg,), wait_for_none=True) or not _still(ctx.conn, (leg,)):
                result.skipped_locked += 1
                continue
            address = by_ref[address_ref]
            deposit = _write_deposit(ctx, leg, address, chain)
            pair = {leg.id, deposit.id}
            done = _Confirmed()
            result.confirmed += _confirm(ctx, leg, pair, done)
            _write(
                ctx,
                leg,
                deposit,
                TransferLinkKind.CHAIN,
                TransferMatchedBy.MATCHER,
                done,
                reason,
            )
            world.linked |= pair
            result.linked += 1
            result.written += 1
            result.rise_wallets.add(address.account_id)


def write_own_wallet_deposit(ctx: CommandContext, body: OwnWalletDepositCreate) -> TransferLink:
    """POST /transfers/own-wallet-deposit (services.transfers.own_wallet_deposit calls it after
    its locks): „An eigene Wallet“ on an exchange's withdrawal no hash proves. The deposit is
    written on the own address (the withdrawal less its fee, on its date), the withdrawal
    confirmed by the person's answer, both linked (matched_by user, reason own_wallet, what it
    confirmed recorded); with remember_withdrawal_pair the pair (exchange, address) is
    learned and the relink runs at once, so the exchange's other such withdrawals that the
    balance covers are linked too.

    404 for no open exchange withdrawal or no active own address; 422 transfer.legs_invalid
    for a withdrawal that is not one of a balance-only chain's native coin without a hash
    proof, or an address on another chain; 409 when the withdrawal is linked already or is
    being answered right now."""
    from .learned import learn_withdrawal_pair
    from .sync import remembered_unknown

    world = _World.read(ctx.conn)
    leg = next((r for r in world.legs if r.id == body.withdrawal_movement_id), None)
    if leg is None or leg.account_kind is not AccountKind.EXCHANGE or not leg.sends:
        raise NotFoundError("movement", body.withdrawal_movement_id)
    w = address_table.c
    address = ctx.conn.execute(
        select(address_table).where(w.id == body.address_id, w.active.is_(True))
    ).one_or_none()
    if address is None:
        raise NotFoundError("wallet address", body.address_id)
    if leg.id in world.linked:
        raise ConflictError("Diese Abhebung ist schon verknüpft.")
    unknown = remembered_unknown(ctx.conn, [leg.id]) if leg.tx_hash else set()
    chain = _own_wallet_chain(leg, unknown)
    if chain is None or Chain(address.chain) is not chain:
        raise RuleViolationError(
            [TRANSFER_LEGS_INVALID],
            "this withdrawal cannot be booked to this address by a written deposit",
        )
    _lock_rows(ctx, (leg,), wait_for_none=False)
    if not _still(ctx.conn, (leg,)):
        raise ConflictError("Diese Abhebung wurde inzwischen beantwortet.")
    deposit = _write_deposit(ctx, leg, address, chain)
    pair = {leg.id, deposit.id}
    done = _Confirmed()
    _confirm(ctx, leg, pair, done)
    link = _write(
        ctx, leg, deposit, TransferLinkKind.CHAIN, TransferMatchedBy.USER, done, "own_wallet"
    )
    if not body.remember_withdrawal_pair:
        return link
    outcome = learn_withdrawal_pair(ctx, leg.account_id, address.id, leg.id, written=True)
    if outcome == "learned":
        relink(ctx)
    return link.model_copy(update={"learned": outcome})


# --- Cards ----------------------------------------------------------------------------------


def _window_end(leg: _Row) -> date:
    return (leg.occurred_at + WINDOW[TransferLinkKind.CHAIN]).astimezone(BERLIN).date()


def _pairable(conn: Connection, leg: _Row, unknown: frozenset[UUID] = frozenset()) -> bool:
    """Whether a counterpart of an unmatched leg could be in the app: a wallet leg's always
    (the classifier saw the other side as own); an exchange row's when a wallet address
    exists on the chain its network names (any wallet address when it names none). On a
    balance-only chain (D181 (c), BNB Smart Chain) the sync writes the deposit from the
    node's receipt of the withdrawal's hash (D181 (c) amended 16 Nov 2026), so there is no
    card while that lookup is still to come (no hash yet, or a hash not looked up yet), only
    for a hash the node did not know a day later (`unknown`), which the person may book to an
    own wallet by hand („An eigene Wallet“, OpenTransfer.own_wallets)."""
    if leg.account_kind is not AccountKind.EXCHANGE:
        return True
    w = address_table.c
    where = [w.active.is_(True)]
    if leg.network is not None:
        chain = registry().network(leg.network)
        if chain is None:
            return False
        if _balance_only(chain) and (leg.tx_hash is None or leg.id not in unknown):
            return False
        where.append(w.chain == chain.value)
    return conn.execute(select(w.id).where(and_(*where)).limit(1)).first() is not None


def open_transfers(
    conn: Connection, today: date, *, linked: set[UUID] | None = None
) -> list[OpenTransfer]:
    """The coin legs that wait for a person, computed now: a fit the matcher did not write
    (transfer.proposed), several fits (transfer.ambiguous, every one listed), and a transfer
    leg past its 48 hours whose counterpart could be in the app (transfer.unmatched_leg, no
    candidate). An uncategorized leg without a fit is a payment, not a transfer: no card. An
    unmatched exchange withdrawal to a balance-only chain lists the own addresses there it may
    be booked to, and names the one its exchange is learned to pay, if any (D181 (c) amended
    16 Nov 2026)."""
    from .sync import remembered_unknown

    world = _World.read(conn, linked)
    unknown = frozenset(
        remembered_unknown(
            conn,
            [
                r.id
                for r in world.open()
                if r.account_kind is AccountKind.EXCHANGE and r.tx_hash is not None and r.sends
            ],
        )
    )
    learned: dict[UUID, list[tuple[UUID, Chain]]] | None = None
    history: dict[UUID, str | None] = {}
    items: list[OpenTransfer] = []
    for leg in [r for r in world.open() if r.sends]:
        found = world.match(leg, world.receivers(leg))
        by_ref = {str(r.id): r for r in world.legs}
        if found.result == "linked" and found.counterpart is not None:
            other = by_ref[found.counterpart.ref]
            if not _fits(leg, other, found.link):
                code = OpenTransferCode.PARTIAL
            elif world.rivals(leg, other):
                code = OpenTransferCode.AMBIGUOUS
            else:
                code = OpenTransferCode.PROPOSED
            candidates = [other.view(found.link)]
        elif found.result == "ambiguous":
            fits = [
                (by_ref[c.ref], world.match(leg, [by_ref[c.ref]]).link) for c in found.candidates
            ]
            kept = [(c, kind) for c, kind in fits if _fits(leg, c, kind)]
            # one send that paid several own receipts under its hash (none of them all of it):
            # every receipt shown, no pick offered (review of PR #396)
            code = OpenTransferCode.AMBIGUOUS if kept else OpenTransferCode.PARTIAL
            candidates = [c.view(kind) for c, kind in (kept or fits)]
        elif (
            leg.kind is MovementKind.INTERNAL_TRANSFER_OUT
            and _window_end(leg) < today
            and _pairable(conn, leg, unknown)
        ):
            code, candidates = OpenTransferCode.UNMATCHED_LEG, []
        else:
            continue
        own: list[OwnWalletChoice] = []
        paired: UUID | None = None
        paired_count = 0
        history_todo: str | None = None
        chain = _own_wallet_chain(leg, unknown) if code is OpenTransferCode.UNMATCHED_LEG else None
        if chain is not None:
            own = _own_wallet_choices(conn, chain)
            if learned is None:
                learned = _balance_only_pairs(conn)
            targets = [a for a, c in learned.get(leg.account_id, []) if c is chain]
            if leg.tx_hash is None:
                paired_count = len(targets)
                if len(targets) == 1:
                    paired = targets[0]
        elif code is OpenTransferCode.UNMATCHED_LEG and _awaits_history(leg):
            if leg.account_id not in history:
                from ..exchange.imports import withdrawal_history_todo

                history[leg.account_id] = withdrawal_history_todo(conn, leg.account_id)
            history_todo = history[leg.account_id]
        items.append(
            OpenTransfer(
                code=code,
                leg=leg.view(),
                candidates=candidates,
                window_end=_window_end(leg),
                own_wallets=own,
                paired_address_id=paired,
                paired_addresses=paired_count,
                history_todo=history_todo,
            )
        )
    return items


def count_open(conn: Connection) -> int:
    """For the CLI's dry run: the open sending legs."""
    return sum(1 for r in _World.read(conn).open() if r.sends)


__all__ = [
    "CHAIN_LINK_KINDS",
    "RelinkResult",
    "count_open",
    "is_coin_link",
    "link_by_hand",
    "open_transfers",
    "relink",
    "relink_after_answer",
    "relink_after_sync",
    "write_own_wallet_deposit",
]
