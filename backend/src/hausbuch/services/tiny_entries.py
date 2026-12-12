"""Crypto entries worth less than a cent, booked by code (docs/phases/phase-10.md §7.42 (c),
D594–D598).

- `plan(conn, account_ids)`: what would be booked, read only: an exchange's movement waiting
  for a person, or a wallet's transaction waiting for one, whose worth `rules.tiny_entries`
  finds below the limit at the price the lots use (that day's stored row of the asset or its
  `priced_as` asset, never spot) or the EUR amount the movement carries. The guards (D595):
  no live transfer link on a leg, no other live movement carrying the transaction's hash (a
  transfer between own accounts, the matcher's), no spam asset or spam leg, no unreadable
  transaction, no leg confirmed already, no transaction a person took an answer back on (in
  its whole chain of groups), no stranger's dust D262 flags (D597 amended).
- `book(ctx, account_ids)`: the plan written, as a person's answer would be, under the
  system actor (D596 amended), skipping an exchange movement answered since the plan.
  The accounts' rows are locked in id order before the transfer lock
  (services.transfers._lock's order); an exchange's import calls it for its own account
  inside its command, after its relink, holding both already.
- `book_after(engine, workspace_id, actor, clock)`: the hook after a wallet sync's relink and
  the daily price fetch, in its own transaction; a failure is logged by its class name.
- `hausbuch book-tiny-entries [--dry-run]` books the open ones once (D596).

Reads (each once per call): the exchange and wallet accounts, the open movements, the open
groups and their legs, the links on them, the movements sharing their hashes, the undone
groups' events and the prices of their days (from 12 Dec 2026 with the `fallback_days` days
before each, §7.52, D655: a day without its closing price yet takes the latest one of the week
before, booked only if its worth × `fallback_margin` is below the limit; never spot).
"""

import dataclasses
import logging
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection, Engine, or_, select

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import asset as asset_table
from hausbuch.db.tables import asset_movement as movement_table
from hausbuch.db.tables import event as event_table
from hausbuch.db.tables import movement_group as group_table
from hausbuch.db.tables import price as price_table
from hausbuch.db.tables import transfer_link as link_table
from hausbuch.rules import tiny_entries as rule
from hausbuch.rules import valuation
from hausbuch.rules.chain.solana import QUESTION_UNREADABLE
from hausbuch.rules.lots import berlin_day
from hausbuch.schemas.enums import AccountKind, ActorType, EntityType
from hausbuch.schemas.events import EventType
from hausbuch.schemas.household import AssetKind, MovementKind, MovementStatus
from hausbuch.schemas.prices import PricePoint, PriceSourceKind

from .context import Actor, CommandContext, new_command

logger = logging.getLogger("hausbuch.services.tiny_entries")

# D596 amended: the actor every booking by code is written under, unless the caller's own
# actor is a system one already (a job, the command line).
SYSTEM_ACTOR = Actor(ActorType.SYSTEM, "tiny_entries")

# The exchange kinds a person is asked about (rules.exchange.review_needed, for a coin).
_ASKED = (
    MovementKind.CASHBACK_REWARD.value,
    MovementKind.UNCATEGORIZED.value,
    MovementKind.INTERNAL_TRANSFER_IN.value,
    MovementKind.INTERNAL_TRANSFER_OUT.value,
)
_FEE = MovementKind.FEE.value
_SPAM = MovementKind.SPAM.value
_PROPOSED = MovementStatus.PROPOSED.value


@dataclass(frozen=True)
class Booking:
    """One entry to book: an exchange movement's id or a wallet transaction's group id."""

    wallet: bool
    entry_id: UUID
    kind: MovementKind
    incoming: bool


@dataclass
class TinyPlan:
    bookings: list[Booking] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        """The dry run's lines: how many of each, never an amount, a coin or a name."""
        seen = Counter(
            ("wallet" if b.wallet else "exchange", "in" if b.incoming else "out")
            for b in self.bookings
        )
        return {
            f"{where}_{way}": seen[(where, way)]
            for where in ("exchange", "wallet")
            for way in ("in", "out")
        }


@dataclass(frozen=True)
class _Leg:
    movement_id: UUID
    asset_id: UUID
    quantity: Decimal
    eur_amount: Decimal | None


@dataclass
class _Entry:
    wallet: bool
    entry_id: UUID  # the movement's or the group's
    day: date
    tx_hash: str | None
    legs: list[_Leg]


def _accounts(conn: Connection, account_ids: Iterable[UUID] | None) -> list[UUID]:
    a = account_table.c
    query = select(a.id).where(a.kind.in_((AccountKind.EXCHANGE.value, AccountKind.WALLET.value)))
    if account_ids is not None:
        query = query.where(a.id.in_(list(account_ids)))
    return list(conn.execute(query.order_by(a.id)).scalars())


def _exchange_entries(conn: Connection, account_ids: list[UUID]) -> list[_Entry]:
    m, a, t = movement_table.c, account_table.c, asset_table.c
    rows = conn.execute(
        select(m.id, m.account_id, m.asset_id, m.quantity, m.eur_amount, m.occurred_at, m.tx_hash)
        .select_from(
            movement_table.join(account_table, a.id == m.account_id).join(
                asset_table, t.id == m.asset_id
            )
        )
        .where(
            m.account_id.in_(account_ids),
            a.kind == AccountKind.EXCHANGE.value,
            m.group_id.is_(None),
            m.status == _PROPOSED,
            m.superseded_by.is_(None),
            m.kind.in_(_ASKED),
            t.kind == AssetKind.CRYPTO.value,
            t.spam.is_(False),
        )
    ).all()
    undone = _undone_movements(conn, list({r.account_id for r in rows}), [r.id for r in rows])
    return [
        _Entry(
            wallet=False,
            entry_id=r.id,
            day=berlin_day(r.occurred_at),
            tx_hash=r.tx_hash,
            legs=[_Leg(r.id, r.asset_id, r.quantity, r.eur_amount)],
        )
        for r in rows
        if r.id not in undone
    ]


def _undone_movements(conn: Connection, account_ids: list[UUID], ids: list[UUID]) -> set[UUID]:
    """Phase 10 §7.43 (a), D602: the open exchange movements a person took an answer back on
    (`movement.answer_undone` on the movement or on any row before it in its chain, as D598
    amended looks across a wallet transaction's groups): left to the person, never booked by
    code again. Two reads: the accounts' superseded rows, the marker events by the entity
    index."""
    if not ids:
        return set()
    from .exchange.imports import movement_chains
    from .transfers import _among

    chains = movement_chains(conn, account_ids, ids)
    head = {row: current for current, rows in chains.items() for row in rows}
    e = event_table.c
    marked = conn.execute(
        select(e.entity_id).where(
            e.entity_type == EntityType.MOVEMENT.value,
            _among(e.entity_id, list(head)),
            e.type == EventType.MOVEMENT_ANSWER_UNDONE.value,
        )
    ).scalars()
    return {head[i] for i in marked}


def _chains(conn: Connection, ids: list[UUID]) -> dict[UUID, set[UUID]]:
    """D598 amended: per open group, the group and every group before it in its transaction's
    chain (`superseded_by` walked back, as wallet_groups._root_group does), one read per step."""
    g = group_table.c
    root_of = {i: i for i in ids}
    chain: dict[UUID, set[UUID]] = {i: {i} for i in ids}
    frontier = list(ids)
    while frontier:
        rows = conn.execute(
            select(g.id, g.superseded_by).where(g.superseded_by.in_(frontier))
        ).all()
        frontier = []
        for before, after in rows:
            if before in root_of:
                continue  # a cycle never exists; a guard all the same
            root_of[before] = root_of[after]
            chain[root_of[after]].add(before)
            frontier.append(before)
    return chain


def _wallet_entries(conn: Connection, account_ids: list[UUID]) -> list[_Entry]:
    from hausbuch.schemas.household import MovementKind as K
    from hausbuch.schemas.household import MovementStatus as S

    from .wallet_groups import PERSON_UNDONE, _dust_candidate, dust_groups, open_clause

    g, m, t, e = group_table.c, movement_table.c, asset_table.c, event_table.c
    groups = conn.execute(
        select(g.id, g.occurred_at, g.tx_hash, g.question, g.status, g.kind).where(
            open_clause(), g.account_id.in_(account_ids)
        )
    ).all()
    groups = [r for r in groups if r.question != QUESTION_UNREADABLE]
    if not groups:
        return []
    ids = [r.id for r in groups]
    chains = _chains(conn, ids)
    marked = set(
        conn.execute(
            select(e.entity_id).where(
                e.entity_id.in_({i for c in chains.values() for i in c}),
                e.payload["reason"].astext == PERSON_UNDONE,
            )
        ).scalars()
    )
    undone = {i for i, c in chains.items() if c & marked}
    legs: dict[UUID, list] = defaultdict(list)
    for r in conn.execute(
        select(m.id, m.group_id, m.asset_id, m.kind, m.status, m.quantity, m.eur_amount, t.spam)
        .select_from(movement_table.join(asset_table, t.id == m.asset_id))
        .where(m.group_id.in_(ids), m.superseded_by.is_(None))
    ).all():
        legs[r.group_id].append(r)
    # D597 amended: a stranger's receipt D262 flags as dust keeps its warning card.
    candidates = [
        found
        for r in groups
        if (
            found := _dust_candidate(
                r,
                [
                    (x.id, x.asset_id, K(x.kind), S(x.status), x.quantity)
                    for x in legs.get(r.id, [])
                ],
            )
        )
        is not None
    ]
    dust = dust_groups(conn, candidates)
    out = []
    for r in groups:
        rows = legs.get(r.id, [])
        moving = [x for x in rows if x.kind != _FEE]
        if (
            r.id in undone
            or r.id in dust
            or not moving
            or any(x.status != _PROPOSED for x in rows)
            or any(x.kind == _SPAM or x.spam for x in moving)
        ):
            continue
        out.append(
            _Entry(
                wallet=True,
                entry_id=r.id,
                day=berlin_day(r.occurred_at),
                tx_hash=r.tx_hash,
                legs=[_Leg(x.id, x.asset_id, x.quantity, x.eur_amount) for x in moving],
            )
        )
    return out


def _linked(conn: Connection, entries: Sequence[_Entry]) -> set[UUID]:
    k = link_table.c
    ids = [leg.movement_id for entry in entries for leg in entry.legs]
    found: set[UUID] = set()
    if not ids:
        return found
    for out_id, in_id in conn.execute(
        select(k.out_movement_id, k.in_movement_id).where(
            k.superseded_by.is_(None), or_(k.out_movement_id.in_(ids), k.in_movement_id.in_(ids))
        )
    ).all():
        found |= {out_id, in_id}
    return found


def _hash_holders(conn: Connection, entries: Sequence[_Entry]) -> dict[str, set[tuple]]:
    """Per transaction hash, every live movement carrying it: (its id, its group's id)."""
    m = movement_table.c
    hashes = {e.tx_hash for e in entries if e.tx_hash}
    found: dict[str, set[tuple]] = defaultdict(set)
    if hashes:
        for tx_hash, movement_id, group_id in conn.execute(
            select(m.tx_hash, m.id, m.group_id).where(
                m.tx_hash.in_(hashes), m.superseded_by.is_(None)
            )
        ).all():
            found[tx_hash].add((movement_id, group_id))
    return found


def _shared(entry: _Entry, holders: dict[str, set[tuple]]) -> bool:
    """Another live movement carries the entry's hash: not one of its legs, nor (for a wallet
    transaction) a leg of its own group, its fee."""
    if not entry.tx_hash:
        return False
    own = {leg.movement_id for leg in entry.legs}
    for movement_id, group_id in holders.get(entry.tx_hash, ()):
        if movement_id in own or (entry.wallet and group_id == entry.entry_id):
            continue
        return True
    return False


class _Prices:
    """The prices of the entries' days, read once: the asset's row of that day, else its
    `priced_as` asset's (D180 (3)), never a spot read (D291), as rules.lots reads them; and
    (§7.52, D655) the latest such row of the `fallback_days` days before, for a day whose
    version in force has a fallback. One read of the price table: the entries' days and, for
    those, the days of their windows (never a range spanning the years between entries)."""

    def __init__(self, conn: Connection, entries: Sequence[_Entry]) -> None:
        t, p = asset_table.c, price_table.c
        assets = {leg.asset_id for e in entries for leg in e.legs if leg.eur_amount is None}
        self._twin: dict[UUID, UUID] = {}
        self._rows: dict[tuple[UUID, date], list[PricePoint]] = defaultdict(list)
        self._window: dict[date, int] = {}
        if not assets:
            return
        tiny = rule.tiny_rule()
        for e in entries:
            if e.day not in self._window:
                version = tiny.on(e.day)
                self._window[e.day] = (
                    version.fallback_days if version and version.fallback_days else 0
                )
        days = {
            day - timedelta(days=back)
            for day, window in self._window.items()
            for back in range(window + 1)
        }
        self._twin = {
            r.id: r.priced_as_asset_id
            for r in conn.execute(
                select(t.id, t.priced_as_asset_id).where(
                    t.id.in_(assets), t.priced_as_asset_id.is_not(None)
                )
            ).all()
        }
        for r in conn.execute(
            select(p.asset_id, p.on, p.price_eur, p.source, p.fetched_at).where(
                p.asset_id.in_(assets | set(self._twin.values())),
                p.on.in_(days),
                p.source != PriceSourceKind.SPOT.value,
            )
        ).all():
            self._rows[(r.asset_id, r.on)].append(
                PricePoint(
                    asset_id=r.asset_id,
                    on=r.on,
                    price_eur=r.price_eur,
                    source=PriceSourceKind(r.source),
                    fetched_at=r.fetched_at,
                )
            )

    def of_day(self, asset_id: UUID, day: date) -> Decimal | None:
        twin = self._twin.get(asset_id)
        point = valuation.price_on(
            self._rows.get((asset_id, day), []),
            day,
            priced_as=self._rows.get((twin, day), []) if twin is not None else (),
        )
        return point.price_eur if point is not None and point.on == day else None

    def before(self, asset_id: UUID, day: date) -> PricePoint | None:
        """D655: the latest closing row of the asset (else its `priced_as` asset's) from 1 to
        the window's days before `day`, by rules.valuation's precedence; None without a window
        (the version in force has no fallback) or a row. Never spot: the read excludes it and
        no `today` is passed (D291)."""
        window = self._window.get(day, 0)
        if window == 0:
            return None
        twin = self._twin.get(asset_id)
        back = [day - timedelta(days=k) for k in range(1, window + 1)]
        own = [pt for d in back for pt in self._rows.get((asset_id, d), [])]
        priced_as = (
            [pt for d in back for pt in self._rows.get((twin, d), [])] if twin is not None else []
        )
        return valuation.price_on(own, day - timedelta(days=1), priced_as=priced_as)


def _tiny_leg(leg: _Leg, day: date, prices: _Prices) -> rule.TinyLeg:
    """The leg as the rule reads it: its own EUR amount, else its day's price, else (D655) the
    latest closing price before the day; the rule decides which one counts."""
    if leg.eur_amount is not None:
        return rule.TinyLeg(units=leg.quantity, eur=leg.eur_amount)
    price = prices.of_day(leg.asset_id, day)
    if price is not None:
        return rule.TinyLeg(units=leg.quantity, price=price)
    earlier = prices.before(leg.asset_id, day)
    return rule.TinyLeg(
        units=leg.quantity,
        fallback_price=None if earlier is None else earlier.price_eur,
        fallback_on=None if earlier is None else earlier.on,
    )


def _plan(conn: Connection, account_ids: list[UUID]) -> TinyPlan:
    if not account_ids:
        return TinyPlan()
    entries = _exchange_entries(conn, account_ids) + _wallet_entries(conn, account_ids)
    if not entries:
        return TinyPlan()
    linked = _linked(conn, entries)
    holders = _hash_holders(conn, entries)
    prices = _Prices(conn, entries)
    plan = TinyPlan()
    for entry in entries:
        own = {leg.movement_id for leg in entry.legs}
        if own & linked or _shared(entry, holders):
            continue
        legs = [_tiny_leg(leg, entry.day, prices) for leg in entry.legs]
        kind = rule.booked_as(legs, entry.day)
        if kind is not None:
            plan.bookings.append(
                Booking(
                    wallet=entry.wallet,
                    entry_id=entry.entry_id,
                    kind=kind,
                    incoming=entry.legs[0].quantity > 0,
                )
            )
    return plan


def plan(conn: Connection, account_ids: Iterable[UUID] | None = None) -> TinyPlan:
    """What `book` would book, read only (the dry run)."""
    return _plan(conn, _accounts(conn, account_ids))


def book(ctx: CommandContext, account_ids: Iterable[UUID] | None = None) -> TinyPlan:
    """The plan booked (D596). The accounts' rows are locked in id order before the transfer
    lock, the order of services.transfers._lock; the plan is read under both. Written under the
    system actor (D596 amended); an exchange movement a person answered since the plan was read
    is skipped and left out of the answer (D596 amended)."""
    from . import wallet_groups
    from .exchange import imports
    from .transfers import _lock

    if ctx.actor.actor_type is not ActorType.SYSTEM:
        ctx = dataclasses.replace(ctx, actor=SYSTEM_ACTOR)
    ids = _accounts(ctx.conn, account_ids)
    if not ids:
        return TinyPlan()
    a, m = account_table.c, movement_table.c
    ctx.conn.execute(select(a.id).where(a.id.in_(ids)).order_by(a.id).with_for_update()).all()
    _lock(ctx)
    found = _plan(ctx.conn, ids)
    booked = TinyPlan()
    for booking in found.bookings:
        if booking.wallet:
            wallet_groups.book_tiny_group(ctx, booking.entry_id, booking.kind)
            booked.bookings.append(booking)
            continue
        row = ctx.conn.execute(
            select(movement_table).where(m.id == booking.entry_id).with_for_update()
        ).one()
        if row.superseded_by is not None or row.status != _PROPOSED or row.kind not in _ASKED:
            continue  # a person's answer since the plan was read stands
        imports.book_as(ctx, row, booking.kind)
        booked.bookings.append(booking)
    return booked


def book_inside(ctx: CommandContext, account_ids: Iterable[UUID]) -> TinyPlan | None:
    """The exchange import's hook: `book` inside a savepoint of the import's command, so a
    failure here never fails the upload; None after a failure (logged by class name)."""
    try:
        with ctx.conn.begin_nested():
            return book(ctx, account_ids)
    except Exception as exc:  # noqa: BLE001 - class name only: a message can quote data
        logger.error(
            "tiny entries not booked",
            extra={"fields": {"event": "tiny_entries_failed", "exc_type": type(exc).__name__}},
        )
        return None


def book_after(
    engine: Engine, workspace_id: UUID, *, actor: Actor, clock: Callable[[], datetime]
) -> TinyPlan | None:
    """The hook after a wallet sync's relink and the daily price fetch: `book` in its own
    transaction, so it never fails the job; None after a failure (logged by class name)."""
    try:
        with workspace_transaction(engine, workspace_id) as conn:
            return book(new_command(conn, workspace_id, actor, now=clock()))
    except Exception as exc:  # noqa: BLE001 - class name only: a message can quote data
        logger.error(
            "tiny entries not booked",
            extra={"fields": {"event": "tiny_entries_failed", "exc_type": type(exc).__name__}},
        )
        return None


__all__ = ["Booking", "TinyPlan", "book", "book_after", "book_inside", "plan"]
