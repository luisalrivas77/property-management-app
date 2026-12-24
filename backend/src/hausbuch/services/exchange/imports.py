"""The exchange account's imports (docs/phases/phase-6.md D166 as amended 13 Nov 2026, D175,
D178; step 5a). The parsers and the pure rules are `bison_csv`, `binance_csv`,
`kraken_csv` and `rules/exchange`; this module stores what they read.

- `import_export`: one upload on an exchange account. A transaction export (BISON's, Binance's
  transaction history, or Kraken's ledgers, D178 amended (5)) is stored as the immutable
  original (typed by code as a statement of subtype exchange_export, never classified or sent to
  the model, D166), gets a `movement_import` row, and adds every movement whose hash is not
  stored yet (a longer export re-uploaded adds only its new rows, D178 (5)); an EUR deposit or
  withdrawal is then linked to its bank leg by D162. Binance's withdrawal history adds no
  import: it completes each open withdrawal with its network, fee and transaction hash by a new
  row that supersedes the old one (D178 (4)). Each trade's legs are written in one
  `movement_group` of kind swap without a chain (D178 amended (3), migration 0043), so phase 7's
  lots read the given leg and the fee with the acquisition (D188 (1), (4)). Binance's times are
  read in the zone its file names name and stored as UTC, the hash kept on the time as written;
  a file whose names name no zone is read as UTC with the to-do `exchange.time_zone_unknown`,
  and the same file uploaded again under Binance's own name, or a later export naming its zone,
  moves that import's rows (D178 amended (4), `services/exchange/times`).
- `group_stored_trades`: `hausbuch group-exchange-trades`, the same groups for the trades
  imported before 0043, each leg superseded by a grouped row.
- `declare_holdings`: the balances the exchange shows, typed once per import; Σ movements
  per asset to the import's last row against them (D166, D178 (6)), never bridged by code.
- `book_correction`: „Differenz als Korrektur buchen“ (D178 amended, migration 0030): one
  coin's difference booked by a person, with their reason, when the export misses a movement
  the exchange does not list; then the import is checked again.
- `confirm_withdrawals`, `confirm_movement`, `answer_movement`: a person's answers.
- `undo_movement`: „Antwort zurücknehmen“ (phase 10 §7.43 (a)): an answer taken back.
- `exchange_overview`, `exchange_movements`, `exchange_inbox_items`: the reads.

Never stored (D178 (2)): Binance's User ID and the withdrawal Address; the parsers never
read them into a value, so no movement, event, message or log can carry them. The original
file is kept as uploaded (principle 6).
"""

from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection, Row, func, insert, select, update

from hausbuch import i18n
from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import asset as asset_table
from hausbuch.db.tables import asset_movement as movement_table
from hausbuch.db.tables import event as event_table
from hausbuch.db.tables import holding_statement as holding_table
from hausbuch.db.tables import movement_group as group_table
from hausbuch.db.tables import movement_import as import_table
from hausbuch.db.tables import transaction as tx_table
from hausbuch.db.tables import wallet_address as address_table
from hausbuch.db.tables import wallet_sync as sync_table
from hausbuch.rules import errors as E
from hausbuch.rules import exchange as rules
from hausbuch.rules.errors import RuleError
from hausbuch.rules.household.assets import registry
from hausbuch.schemas.api import InboxItem, InboxItemKind
from hausbuch.schemas.chain import GroupStatus
from hausbuch.schemas.common import TAX_YEAR_MIN
from hausbuch.schemas.document import Document, DocumentTyping
from hausbuch.schemas.enums import (
    AccountKind,
    ActorType,
    DocumentSource,
    DocumentSubtype,
    DocumentType,
    EntityType,
    ImportStatus,
)
from hausbuch.schemas.events import (
    AssetRecorded,
    BalanceCorrected,
    EventType,
    ExchangeTradeGrouped,
    MovementAnswerUndone,
    MovementImportChecked,
    MovementImportRecorded,
    MovementRecorded,
    MovementSuperseded,
    WithdrawalHistoryChecked,
)
from hausbuch.schemas.household import (
    AnswerMovementBody,
    AssetKind,
    BalanceCorrectionBody,
    DeclareHoldingsBody,
    ExchangeImport,
    ExchangeMovement,
    ExchangeMovementRow,
    ExchangeOverview,
    ExchangePosition,
    ExchangeUpload,
    HoldingBalance,
    HoldingSource,
    ImportBalance,
    KrakenRow,
    LearnedExchangeAddress,
    MovementImport,
    MovementImportFormat,
    MovementKind,
    MovementSource,
    MovementStatus,
    WithdrawalsConfirmed,
)
from hausbuch.storage import BlobStore

from ..chain import learned
from ..chain.sync import queue_deposit_lookups
from ..context import CommandContext
from ..documents import type_document, upload_document
from ..errors import RuleViolationError
from ..events import append_event
from ..lookup import require_row
from . import ExportKind, binance_csv, bison_csv, kraken_csv, read_export, times

MOVEMENT_IMPORT = "movement_import"  # require_row's name for a movement_import row

_PROVIDER = {
    ExportKind.BISON: rules.BISON,
    ExportKind.BINANCE_TRANSACTIONS: rules.BINANCE,
    ExportKind.BINANCE_WITHDRAWALS: rules.BINANCE,
    ExportKind.KRAKEN: rules.KRAKEN,
}
# The movement_import.format each transaction export is stored as (binance_csv since 0028,
# kraken_csv since 0059).
_FORMAT = {
    ExportKind.BISON: MovementImportFormat.BISON_CSV,
    ExportKind.BINANCE_TRANSACTIONS: MovementImportFormat.BINANCE_CSV,
    ExportKind.KRAKEN: MovementImportFormat.KRAKEN_CSV,
}
_EXCHANGE_HOLDING_SOURCES = (HoldingSource.USER.value, HoldingSource.EXPORT.value)
# The files Binance names its time zone in (D178 amended (4)); BISON and Kraken write UTC.
_BINANCE_KINDS = frozenset({ExportKind.BINANCE_TRANSACTIONS, ExportKind.BINANCE_WITHDRAWALS})
_INWARD_ANSWERS = (
    MovementKind.CASHBACK_REWARD,
    MovementKind.STAKING_REWARD,
    MovementKind.INTERNAL_TRANSFER_IN,
)
_OUTWARD_ANSWERS = (MovementKind.INTERNAL_TRANSFER_OUT, MovementKind.DISPOSAL, MovementKind.FEE)


# --- Reading the account's movements ---------------------------------------------------------


@dataclass(frozen=True)
class _Stored:
    """A current movement of the account as rules.exchange reads it (the Moved protocol)."""

    id: UUID
    asset_id: UUID
    asset: str
    kind: MovementKind
    status: MovementStatus
    quantity: Decimal
    eur_amount: Decimal | None
    occurred_at: datetime
    tx_hash: str | None
    document_id: UUID | None
    created_at: datetime


def _current(conn: Connection, account_id: UUID, *where) -> list[_Stored]:  # noqa: ANN002
    m, a = movement_table.c, asset_table.c
    rows = conn.execute(
        select(
            m.id,
            m.asset_id,
            a.symbol,
            m.kind,
            m.status,
            m.quantity,
            m.eur_amount,
            m.occurred_at,
            m.tx_hash,
            m.document_id,
            m.created_at,
        )
        .join(asset_table, a.id == m.asset_id)
        .where(m.account_id == account_id, m.superseded_by.is_(None), *where)
        .order_by(m.occurred_at, m.id)
    ).all()
    return [
        _Stored(
            id=r.id,
            asset_id=r.asset_id,
            asset=r.symbol or "",
            kind=MovementKind(r.kind),
            status=MovementStatus(r.status),
            quantity=r.quantity,
            eur_amount=r.eur_amount,
            occurred_at=r.occurred_at,
            tx_hash=r.tx_hash,
            document_id=r.document_id,
            created_at=r.created_at,
        )
        for r in rows
    ]


def _open_withdrawals(stored: Iterable[_Stored]) -> list[_Stored]:
    """Crypto withdrawals without a transaction hash (D178 (4))."""
    return [
        s
        for s in stored
        if s.kind is MovementKind.INTERNAL_TRANSFER_OUT and s.asset != rules.EUR and not s.tx_hash
    ]


def _require_exchange(conn: Connection, account_id: UUID, *, for_update: bool = False) -> Row:
    account = require_row(
        conn, account_table, EntityType.ACCOUNT, account_id, for_update=for_update
    )
    if account.kind != AccountKind.EXCHANGE.value:
        raise RuleError(E.EXCHANGE_NOT_AN_EXCHANGE, "the account is no exchange account")
    return account


# --- Assets -----------------------------------------------------------------------------------


def asset_for_symbol(ctx: CommandContext, symbol: str) -> UUID:
    """The workspace's asset of a symbol, created on first use: EUR as cash, any other as a
    coin named (and given its price ids) from the asset registry when it lists it. Never a
    chain asset (`chain IS NULL`): an exchange holds the chainless coin, and a chain token's
    symbol is a label (phase 7 D180 amended, §15.1 item 10)."""
    a = asset_table.c
    found = ctx.conn.execute(
        select(a.id).where(a.symbol == symbol, a.chain.is_(None))
    ).one_or_none()
    if found is not None:
        return found.id
    if symbol == rules.EUR:
        kind, name, ids = AssetKind.CASH, "Euro", {}
    else:
        coin = registry().coin(symbol)
        kind, name = AssetKind.CRYPTO, coin.name if coin else symbol
        ids = {"coingecko_id": coin.coingecko_id, "kraken_pair": coin.kraken_pair} if coin else {}
    asset_id = ctx.conn.execute(
        insert(asset_table)
        .values(
            workspace_id=ctx.workspace_id,
            kind=kind.value,
            symbol=symbol,
            name=name,
            **ids,
            created_at=ctx.now,
            updated_at=ctx.now,
        )
        .returning(asset_table.c.id)
    ).scalar_one()
    append_event(
        ctx, EventType.ASSET_CREATED, asset_id, AssetRecorded(kind=kind, symbol=symbol, name=name)
    )
    return asset_id


# --- Import -----------------------------------------------------------------------------------


_IMPORT_COLUMNS = tuple(import_table.c)


def _to_import(row: Row) -> MovementImport:
    return MovementImport.model_validate(row, from_attributes=True)


def _store_original(
    ctx: CommandContext,
    store: BlobStore,
    data: bytes,
    media_type: str,
    original_filename: str | None,
    last: datetime,
) -> Document:
    document = upload_document(
        ctx,
        store,
        data,
        media_type=media_type,
        source=DocumentSource.UPLOAD,
        original_filename=original_filename,
    )
    # The same file uploaded through Dokumente before failed its read with
    # proposal.exchange_export_not_read; read on its account now, that card leaves Zu prüfen.
    from hausbuch.services.proposals import (  # proposals imports matching, which imports this
        PROPOSAL_EXCHANGE_EXPORT_NOT_READ,
        supersede_bank_file_refusals,
    )

    supersede_bank_file_refusals(ctx, document.id, PROPOSAL_EXCHANGE_EXPORT_NOT_READ)
    if document.typing is None:
        # Typed by code only when untyped: a person's own typing of the same file stays.
        day = last.date()
        type_document(
            ctx,
            document.id,
            DocumentTyping(
                type=DocumentType.STATEMENT,
                subtype=DocumentSubtype.EXCHANGE_EXPORT,
                document_date=day,
                tax_year=day.year if day.year >= TAX_YEAR_MIN else None,
            ),
        )
    return document


def _insert_movement(
    ctx: CommandContext,
    account_id: UUID,
    movement: ExchangeMovement,
    document_id: UUID,
    group_id: UUID | None = None,
) -> UUID:
    asset_id = asset_for_symbol(ctx, movement.asset)
    movement_id = ctx.conn.execute(
        insert(movement_table)
        .values(
            workspace_id=ctx.workspace_id,
            account_id=account_id,
            asset_id=asset_id,
            group_id=group_id,
            kind=movement.kind.value,
            quantity=movement.quantity,
            eur_amount=movement.eur_amount,
            fee_eur=movement.fee_eur,
            fee_quantity=movement.fee_quantity,
            occurred_at=movement.occurred_at,
            external_ref=movement.external_ref,
            network=movement.network,
            tx_hash=movement.tx_hash,
            movement_hash=movement.movement_hash,
            source=MovementSource.CSV.value,
            document_id=document_id,
            status=movement.status.value,
            created_at=ctx.now,
        )
        .returning(movement_table.c.id)
    ).scalar_one()
    event = (
        EventType.MOVEMENT_CONFIRMED
        if movement.status is MovementStatus.CONFIRMED
        else EventType.MOVEMENT_PROPOSED
    )
    append_event(
        ctx,
        event,
        movement_id,
        MovementRecorded(
            account_id=account_id,
            asset_id=asset_id,
            kind=movement.kind,
            source=MovementSource.CSV,
            document_id=document_id,
        ),
    )
    return movement_id


# --- Trades as movement groups (phase 6 D178 amended (3), migration 0043) --------------------


def _insert_group(ctx: CommandContext, account_id: UUID, occurred_at: datetime) -> UUID:
    """One exchange trade's movement group: no chain and no transaction hash (a CHECK of 0043
    allows that for a swap only), confirmed, since a trade's legs are confirmed by code
    (D166). Its movement_group.trade_recorded event follows once its legs are written."""
    return ctx.conn.execute(
        insert(group_table)
        .values(
            workspace_id=ctx.workspace_id,
            account_id=account_id,
            chain=None,
            tx_hash=None,
            occurred_at=occurred_at,
            kind=rules.TRADE_GROUP_KIND.value,
            status=GroupStatus.CONFIRMED.value,
            created_at=ctx.now,
        )
        .returning(group_table.c.id)
    ).scalar_one()


def _group_recorded(
    ctx: CommandContext,
    group_id: UUID,
    account_id: UUID,
    movement_ids: list[UUID],
    document_id: UUID | None,
) -> None:
    append_event(
        ctx,
        EventType.MOVEMENT_GROUP_TRADE_RECORDED,
        group_id,
        ExchangeTradeGrouped(
            account_id=account_id,
            kind=rules.TRADE_GROUP_KIND,
            movement_ids=movement_ids,
            document_id=document_id,
        ),
    )


def _insert_movements(
    ctx: CommandContext,
    account_id: UUID,
    provider: str,
    movements: list[ExchangeMovement],
    document_id: UUID,
) -> None:
    """The import's new movements, each trade's legs in one group (rules.trade_groups)."""
    trades = rules.trade_groups(movements, provider)
    group_of: dict[int, UUID] = {}
    for legs in trades:
        group_id = _insert_group(ctx, account_id, min(movements[i].occurred_at for i in legs))
        group_of |= dict.fromkeys(legs, group_id)
    ids = [
        _insert_movement(ctx, account_id, movement, document_id, group_of.get(i))
        for i, movement in enumerate(movements)
    ]
    for legs in trades:
        _group_recorded(ctx, group_of[legs[0]], account_id, [ids[i] for i in legs], document_id)


@dataclass(frozen=True)
class GroupedTrades:
    """`group_stored_trades`'s answer: the groups written, the movements superseded into
    them, how many acquisitions gained a fee_eur from their trade's EUR fee, and the labels of
    the exchange accounts skipped because their provider is neither BISON nor Binance."""

    groups: int
    movements: int
    fees: int
    skipped: tuple[str, ...] = ()


def group_stored_trades(ctx: CommandContext) -> GroupedTrades:
    """`hausbuch group-exchange-trades` (D178 amended (3)): the trades every exchange account
    of the workspace imported before migration 0043, tied as the import ties them now. Each
    trade gets its movement group, and each of its legs a new row with the group's id that
    supersedes the stored one (0025's movement_forward refuses an UPDATE of group_id; the
    `_supersede` path of the withdrawal history), quantity, EUR leg and status unchanged; an
    acquisition whose trade paid a fee in EUR also gets that fee as its fee_eur, as the import
    writes it now. Only the export's own legs are read: current, confirmed, ungrouped rows
    that still carry their movement_hash (a person's answer or a completed withdrawal is a
    superseding row without one), so a second run finds nothing. An exchange account whose
    provider was changed to one the trade rule does not know (PATCH /accounts takes any text)
    is skipped and named by its label, so the other accounts are still grouped."""
    m, a, acc = movement_table.c, asset_table.c, account_table.c
    accounts = ctx.conn.execute(
        select(acc.id, acc.provider, acc.label)
        .where(acc.kind == AccountKind.EXCHANGE.value)
        .order_by(acc.created_at, acc.id)
    ).all()
    groups = movements = fees = 0
    skipped: list[str] = []
    for account in accounts:
        if account.provider == rules.KRAKEN:
            continue  # imported since 0059, so its trades were grouped when they came in
        if account.provider not in (rules.BISON, rules.BINANCE):
            skipped.append(account.label)
            continue
        rows = ctx.conn.execute(
            select(m.id, m.kind, m.quantity, m.eur_amount, m.fee_eur, m.occurred_at, a.symbol)
            .join(asset_table, a.id == m.asset_id)
            .where(
                m.account_id == account.id,
                m.superseded_by.is_(None),
                m.group_id.is_(None),
                m.movement_hash.is_not(None),
                m.source == MovementSource.CSV.value,
                m.status == MovementStatus.CONFIRMED.value,
                m.kind.in_([k.value for k in rules.TRADE_LEG_KINDS]),
            )
            .order_by(m.occurred_at, m.id)
        ).all()
        stored = [
            _Leg(
                id=r.id,
                asset=r.symbol or "",
                kind=MovementKind(r.kind),
                quantity=r.quantity,
                eur_amount=r.eur_amount,
                fee_eur=r.fee_eur,
                occurred_at=r.occurred_at,
            )
            for r in rows
        ]
        for legs in rules.trade_groups(stored, account.provider):
            trade = [stored[i] for i in legs]
            fee = rules.trade_fee_eur(trade)
            group_id = _insert_group(ctx, account.id, min(t.occurred_at for t in trade))
            new_ids = []
            for leg in trade:
                changes: dict = {"group_id": group_id}
                if fee is not None and leg.kind is MovementKind.ACQUISITION and leg.fee_eur is None:
                    changes["fee_eur"] = fee
                    fees += 1
                new_ids.append(_supersede(ctx, leg.id, changes))
            _group_recorded(ctx, group_id, account.id, new_ids, None)
            groups += 1
            movements += len(trade)
    return GroupedTrades(groups=groups, movements=movements, fees=fees, skipped=tuple(skipped))


@dataclass(frozen=True)
class _Leg:
    """A stored trade leg as rules.trade_groups and rules.trade_fee_eur read it."""

    id: UUID
    asset: str
    kind: MovementKind
    quantity: Decimal
    eur_amount: Decimal | None
    fee_eur: Decimal | None
    occurred_at: datetime


def _lock_kraken_imports(conn: Connection, account_id: UUID) -> frozenset[UUID]:
    """Lock the account's Kraken import rows in id order before the account row, preserving the
    movement_import -> account lock order of book_correction and declare_holdings."""
    i = import_table.c
    return frozenset(
        conn.execute(
            select(i.id)
            .where(i.account_id == account_id, i.format == MovementImportFormat.KRAKEN_CSV.value)
            .order_by(i.id)
            .with_for_update()
        ).scalars()
    )


def import_export(
    ctx: CommandContext,
    store: BlobStore,
    account_id: UUID,
    data: bytes,
    *,
    media_type: str,
    original_filename: str | None = None,
) -> ExchangeUpload:
    """One file uploaded on an exchange account (see the module docstring). Refused before
    anything is written (RuleError): an account that is no exchange, a file that is no export
    of BISON, Binance or Kraken (exchange.unreadable, exchange.binance_spot_history), the other
    exchange's file (exchange.account_mismatch), an export without rows, and a withdrawal
    history before any transaction history (exchange.transactions_first). The same file
    again returns its stored import and writes nothing."""
    # Review C (D178 amended (4)): lock Binance and Kraken import rows before the account row,
    # matching the movement_import -> account order of book_correction and declare_holdings.
    # Only Binance rows are passed to times.* repair; Kraken rows are guarded on re-upload.
    locked = times.lock_imports(ctx.conn, account_id)
    locked_kraken = _lock_kraken_imports(ctx.conn, account_id)
    account = _require_exchange(ctx.conn, account_id, for_update=True)
    export = read_export(data)
    if account.provider != _PROVIDER[export.kind]:
        raise RuleError(
            E.EXCHANGE_ACCOUNT_MISMATCH,
            f"this is an export of {_PROVIDER[export.kind]}, the account is {account.provider}",
        )
    offset = None
    renamed = times.TimesCorrected()
    if export.kind in _BINANCE_KINDS:
        # D178 amended (4): the zone Binance wrote the file in, from its names (never stored);
        # the imports read as UTC before the amendment are moved by their stored names first.
        offset = binance_csv.utc_offset(export.member_name, original_filename)
        renamed = times.correct_by_name(ctx, account_id, locked)
    if export.kind is ExportKind.BINANCE_WITHDRAWALS:
        if renamed.imports:
            from ..transfers import relink

            relink(ctx, account_id)  # review B: a moved EUR leg finds its bank leg (D162)
        return _complete_withdrawals(
            ctx, store, account_id, data, export.text, media_type, original_filename, offset
        )
    fmt = _FORMAT[export.kind]
    kraken_rows: list[KrakenRow] | None = None
    if export.kind is ExportKind.BISON:
        movements = rules.bison_movements(bison_csv.parse_text(export.text))
    elif export.kind is ExportKind.KRAKEN:
        kraken_rows = kraken_csv.parse_text(export.text)
        movements = rules.kraken_movements(kraken_rows)
    else:
        shift = offset or timedelta(0)  # no zone named: read as UTC, the to-do asks again
        movements = rules.binance_movements(
            binance_csv.parse_transactions_text(export.text, shift), shift
        )
    if not movements:
        raise RuleError(E.EXCHANGE_UNREADABLE, "the export holds no row")
    first = min(m.occurred_at for m in movements)
    last = max(m.occurred_at for m in movements)
    document = _store_original(ctx, store, data, media_type, original_filename, last)
    existing = ctx.conn.execute(
        select(*_IMPORT_COLUMNS).where(
            import_table.c.account_id == account_id, import_table.c.document_id == document.id
        )
    ).one_or_none()
    if existing is not None:
        same = times.TimesCorrected()
        if offset is not None:
            # D178 amended (4): the same file again under a name that names its zone.
            same = times.correct_same_file(
                ctx, account_id, existing.id, offset, document.id, locked
            )
        if same.imports or renamed.imports:
            # Review B: whatever moved at the start of this upload links again, as after an
            # import, though the file is one stored already.
            existing = ctx.conn.execute(
                select(*_IMPORT_COLUMNS).where(import_table.c.id == existing.id)
            ).one()
            _relink_after_import(ctx, account_id)
        if kraken_rows is not None and existing.id in locked_kraken:
            existing = _refetch(ctx.conn, existing.id)
            if existing.status == ImportStatus.IMPORTED.value:
                existing = _try_auto_reconcile_kraken(ctx, account, existing, kraken_rows)
        return ExchangeUpload(movement_import=_to_import(existing))

    m = movement_table.c
    stored = set(
        ctx.conn.execute(
            select(m.movement_hash).where(
                m.account_id == account_id,
                m.movement_hash.in_([mv.movement_hash for mv in movements]),
            )
        ).scalars()
    )
    if offset is not None and stored:
        # D178 amended (4): rows an import read as UTC carries too were written in this zone.
        times.correct_overlapping(ctx, account_id, stored, offset, document.id, locked)
    elsewhere: tuple[set[str], list[UUID]] = (set(), [])
    if export.kind is ExportKind.BINANCE_TRANSACTIONS and offset is not None:
        # Review F (D178 amended (4)): the same rows exported before in another zone.
        elsewhere = times.stored_in_another_zone(ctx.conn, account_id, movements, stored)
    # A movement is new when no stored movement of the account and no earlier movement of the
    # same file carries its hash: BISON can repeat a Transaction ID inside one export, and the
    # first row is kept (D166, D22's dedup within a file), never a unique-index failure.
    new = []
    for mv in movements:
        if mv.movement_hash in stored or mv.movement_hash in elsewhere[0]:
            continue
        stored.add(mv.movement_hash)
        new.append(mv)
    if export.kind is ExportKind.BINANCE_TRANSACTIONS and not new:
        # D178 amended (4), review: a file whose every row was stored already wrote none, so
        # its bounds are those of the rows it matched, on their clock (never later than the
        # import that wrote them), and its zone is never asked for (times.live_bounds).
        matched = ctx.conn.execute(
            select(m.id).where(
                m.account_id == account_id,
                m.movement_hash.in_([mv.movement_hash for mv in movements]),
            )
        ).scalars()
        roots = [*matched, *elsewhere[1]]
        first, last = times.live_bounds(ctx.conn, account_id, roots) or (first, last)
    imported = ctx.conn.execute(
        insert(import_table)
        .values(
            workspace_id=ctx.workspace_id,
            account_id=account_id,
            document_id=document.id,
            format=fmt.value,
            rows_total=len(movements),
            rows_new=len(new),
            rows_skipped=len(movements) - len(new),
            first_at=first,
            last_at=last,
            status=ImportStatus.IMPORTED.value,
            created_at=ctx.now,
            updated_at=ctx.now,
        )
        .returning(*_IMPORT_COLUMNS)
    ).one()
    asset_for_symbol(ctx, rules.EUR)  # the EUR balance is typed even with no EUR row
    _insert_movements(ctx, account_id, account.provider, new, document.id)
    append_event(
        ctx,
        EventType.ACCOUNT_MOVEMENTS_IMPORTED,
        account_id,
        MovementImportRecorded(
            import_id=imported.id,
            document_id=document.id,
            format=fmt,
            rows_total=imported.rows_total,
            rows_new=imported.rows_new,
            rows_skipped=imported.rows_skipped,
            **_zone_fields(export.kind, offset),
        ),
        effective_date=last.date(),
    )
    _relink_after_import(ctx, account_id)
    _read_wallets_after(ctx, new)
    _follow_withdrawals(ctx)
    if kraken_rows is not None:
        imported = _try_auto_reconcile_kraken(ctx, account, imported, kraken_rows)
    return ExchangeUpload(
        movement_import=_to_import(imported),
        withdrawals_open=len(_open_withdrawals(_current(ctx.conn, account_id))),
    )


def _supersede(
    ctx: CommandContext,
    old_id: UUID,
    changes: dict,
    *,
    document_id: UUID | None = None,
) -> UUID:
    """A new row with `changes` replaces the movement (the old one kept, superseded_by); the
    new row carries no movement_hash, so a re-import still finds the original's."""
    m = movement_table.c
    old = ctx.conn.execute(select(movement_table).where(m.id == old_id)).one()
    values = {
        c: getattr(old, c)
        for c in (
            "account_id",
            "asset_id",
            "group_id",  # a trade's leg stays in its group (D178 amended (3))
            "kind",
            "quantity",
            "eur_amount",
            "fee_eur",
            "fee_quantity",
            "tax_withheld_eur",
            "occurred_at",
            "external_ref",
            "network",
            "tx_hash",
            "source",
            "document_id",
            "transaction_id",
            "status",
            "note",
        )
    }
    values |= changes
    new_id = ctx.conn.execute(
        insert(movement_table)
        .values(workspace_id=ctx.workspace_id, movement_hash=None, created_at=ctx.now, **values)
        .returning(m.id)
    ).scalar_one()
    ctx.conn.execute(update(movement_table).where(m.id == old_id).values(superseded_by=new_id))
    append_event(
        ctx,
        EventType.MOVEMENT_SUPERSEDED,
        old_id,
        MovementSuperseded(superseded_by=new_id, document_id=document_id),
    )
    status = MovementStatus(values["status"])
    append_event(
        ctx,
        EventType.MOVEMENT_CONFIRMED
        if status is MovementStatus.CONFIRMED
        else EventType.MOVEMENT_PROPOSED,
        new_id,
        MovementRecorded(
            account_id=values["account_id"],
            asset_id=values["asset_id"],
            kind=MovementKind(values["kind"]),
            source=MovementSource(values["source"]),
            document_id=values["document_id"],
        ),
    )
    return new_id


def _relink_after_import(ctx: CommandContext, account_id: UUID) -> None:
    from ..chain import transfers as chain_transfers
    from ..transfers import relink  # transfers imports the statement services

    relink(ctx, account_id)  # an EUR deposit or withdrawal finds its bank leg (D162)
    chain_transfers.relink(ctx)  # a coin withdrawal or deposit finds its chain leg (D184)
    queue_deposit_lookups(ctx)  # D181 (c) amended: a BSC withdrawal's deposit, read by hash
    from .. import tiny_entries

    tiny_entries.book_inside(ctx, [account_id])  # §7.42 (c): entries under a cent, never failing it


def _read_wallets_after(ctx: CommandContext, new: Sequence[ExchangeMovement]) -> None:
    """Phase 6 §19 (c), D435: a new coin withdrawal newer than the last successful reading of any
    active own wallet address (one never read counts as older) queues the refresh_crypto job
    „Jetzt aktualisieren“ queues (its lock and two-minute rule apply), so the arrivals are read
    and linked now instead of at the next morning's sync. No query without a coin withdrawal."""
    newest = max(
        (
            mv.occurred_at
            for mv in new
            if mv.kind is MovementKind.INTERNAL_TRANSFER_OUT and mv.asset != rules.EUR
        ),
        default=None,
    )
    if newest is None:
        return
    a, s = address_table.c, sync_table.c
    last_read = (
        select(func.max(s.finished_at))
        .where(s.address_id == a.id, s.status == "succeeded")
        .scalar_subquery()
    )
    stale = ctx.conn.execute(
        select(a.id).where(a.active.is_(True), func.coalesce(last_read < newest, True)).limit(1)
    ).first()
    if stale is None:
        return
    from ..crypto_refresh import queue_refresh  # it imports the jobs

    queue_refresh(ctx)


def _follow_withdrawals(ctx: CommandContext) -> None:
    """Phase 10 §7.53, D656: a coin withdrawal still open (no transfer link yet, under 6 hours
    old) queues the wallets' follow-up 30 minutes later, once per workspace, in the import's
    transaction (jobs.sync_wallets.enqueue_follow; a follow-up already waiting is left as it
    is)."""
    from hausbuch.jobs.sync_wallets import enqueue_follow  # the jobs import the services

    enqueue_follow(ctx.conn, ctx.workspace_id, ctx.now)


def _zone_fields(kind: ExportKind, offset: timedelta | None) -> dict:
    """D178 amended (4): the zone fields of a Binance file's event (none on BISON's or
    Kraken's, whose exports are UTC)."""
    if kind not in _BINANCE_KINDS:
        return {}
    return {
        "utc_offset_minutes": int((offset or timedelta(0)).total_seconds() // 60),
        "time_zone_assumed": offset is None,
    }


def _complete_withdrawals(
    ctx: CommandContext,
    store: BlobStore,
    account_id: UUID,
    data: bytes,
    text: str,
    media_type: str,
    original_filename: str | None,
    offset: timedelta | None,
) -> ExchangeUpload:
    """D178 (4): Binance's withdrawal history completes each open withdrawal of the account
    whose history row fits (rules.exchange.match_withdrawals) by a new row with the network,
    the fee in the coin and the transaction hash. A history row whose hash a movement of the
    account carries already completes nothing again. Run on every upload of the file, so
    the same history uploaded after a longer transaction export completes the new rows.

    D178 amended (4): its times are read in the zone its names name, else in the zone of the
    account's latest transaction import whose zone is known (Binance writes both files in the
    zone of the account's settings), else as UTC, so they are compared with the withdrawals on
    one clock."""
    if offset is None:
        offset = times.account_offset(ctx.conn, account_id)
    history = binance_csv.parse_withdrawals_text(text, offset or timedelta(0))
    current = _current(ctx.conn, account_id)
    if not current:
        raise RuleError(
            E.EXCHANGE_TRANSACTIONS_FIRST,
            "upload the transaction history first, then the withdrawal history",
        )
    if not history:
        raise RuleError(E.EXCHANGE_UNREADABLE, "the withdrawal history holds no completed row")
    known = {s.tx_hash for s in current if s.tx_hash}
    unused = [h for h in history if h.tx_hash not in known]
    open_rows = _open_withdrawals(current)
    found = rules.match_withdrawals(open_rows, unused)
    document = _store_original(
        ctx, store, data, media_type, original_filename, max(h.occurred_at for h in history)
    )
    for index, record in sorted(found.items()):
        _supersede(
            ctx,
            open_rows[index].id,
            {
                "fee_quantity": record.fee,
                "network": record.network,
                "tx_hash": record.tx_hash,
                "external_ref": record.tx_hash,
            },
            document_id=document.id,
        )
    still_open = len(open_rows) - len(found)
    append_event(
        ctx,
        EventType.ACCOUNT_WITHDRAWAL_HISTORY_CHECKED,
        account_id,
        WithdrawalHistoryChecked(
            document_id=document.id,
            withdrawals_completed=len(found),
            withdrawals_open=still_open,
            **_zone_fields(ExportKind.BINANCE_WITHDRAWALS, offset),
        ),
    )
    from ..chain import transfers as chain_transfers  # D184: a completed one has its hash

    chain_transfers.relink(ctx)
    queue_deposit_lookups(ctx)  # D181 (c) amended: a hash completed on a balance-only chain
    _follow_withdrawals(ctx)
    return ExchangeUpload(
        withdrawals_completed=len(found),
        withdrawals_open=still_open,
        withdrawals_reason=E.EXCHANGE_WITHDRAWAL_HISTORY_NO_MATCH if still_open else None,
    )


def withdrawal_history_todo(conn: Connection, account_id: UUID) -> str | None:
    """The exchange page's to-do for its open withdrawals (D178 (4)), for a Zu prüfen card of
    one of them (D181 (c) amended 16 Nov 2026, review): None when the exchange's withdrawals
    are not completed by a history (BISON) or none is open."""
    account = _require_exchange(conn, account_id)
    if account.provider not in rules.WITHDRAWALS_COMPLETED_BY_HISTORY:
        return None
    open_rows = _open_withdrawals(_current(conn, account_id))
    return _history_todo(conn, account_id, open_rows) if open_rows else None


def _history_todo(conn: Connection, account_id: UUID, open_rows: list[_Stored]) -> str:
    """The to-do for open withdrawals: the reason none fits when a withdrawal history was
    checked after every one of them was read (uploading the same history again cannot help),
    else the request to upload one (a later export brought a withdrawal no history covered)."""
    ev = event_table.c
    checked = conn.execute(
        select(func.max(ev.recorded_at)).where(
            ev.entity_id == account_id,
            ev.type == EventType.ACCOUNT_WITHDRAWAL_HISTORY_CHECKED.value,
        )
    ).scalar_one()
    read_at = _first_read(conn, account_id, [row.id for row in open_rows])
    if checked is not None and all(read_at[row.id] <= checked for row in open_rows):
        return E.EXCHANGE_WITHDRAWAL_HISTORY_NO_MATCH
    return E.EXCHANGE_WITHDRAWAL_HISTORY_MISSING


def _first_read(conn: Connection, account_id: UUID, ids: Sequence[UUID]) -> dict[UUID, datetime]:
    """When each movement was first read as what it is: the created_at of the row it descends
    from through copies of the same kind (its superseded_by chain walked back), since a copy
    the repair wrote (D178 amended (4), review D) is no row read later. A person's answer that
    made it a withdrawal changed its kind, so the walk stops there: a history checked before
    that answer was never tried against it."""
    m = movement_table.c
    rows = conn.execute(
        select(m.id, m.superseded_by, m.created_at, m.kind).where(m.account_id == account_id)
    ).all()
    back = {r.superseded_by: r.id for r in rows if r.superseded_by is not None}
    row_of = {r.id: r for r in rows}
    out = {}
    for movement_id in ids:
        at, seen = movement_id, set()
        while at in back and at not in seen and row_of[back[at]].kind == row_of[at].kind:
            seen.add(at)
            at = back[at]
        out[movement_id] = row_of[at].created_at
    return out


# --- Typed balances (D166, D178 (6)) ---------------------------------------------------------


def _held_by_asset(stored: Sequence[_Stored], conn: Connection) -> dict[UUID, Decimal]:
    """Σ per asset id, EUR with every trade's eur_amount (rules.exchange.positions)."""
    by_symbol = rules.positions(stored)
    ids = {s.asset: s.asset_id for s in stored}
    if rules.EUR in by_symbol and rules.EUR not in ids:
        a = asset_table.c
        eur = conn.execute(
            select(a.id).where(a.symbol == rules.EUR, a.chain.is_(None))
        ).scalar_one_or_none()
        if eur is not None:
            ids[rules.EUR] = eur
    return {ids[symbol]: units for symbol, units in by_symbol.items() if symbol in ids}


def _import_stored(conn: Connection, imported: Row) -> list[_Stored]:
    """The account's current movements through the import's last row."""
    m = movement_table.c
    return _current(conn, imported.account_id, m.occurred_at <= imported.last_at)


def _import_held(conn: Connection, imported: Row) -> dict[UUID, Decimal]:
    return _held_by_asset(_import_stored(conn, imported), conn)


def _try_auto_reconcile_kraken(
    ctx: CommandContext,
    account: Row,
    imported: Row,
    kraken_rows: Sequence[KrakenRow],
) -> Row:
    """Auto-reconcile a Kraken import from Kraken's `balance` column when every asset held
    through the import agrees with the export's closing balances (or, for an untouched asset
    absent from the CSV, with its latest prior reconciled balance or 0 when never declared).
    Never overwrites a non-`imported` import, an import older than a newer one on the account,
    an asset omitted from `kraken_closing_balances` despite appearing in the CSV, or an asset
    whose latest prior exchange statement is unreconciled."""
    if imported.status != ImportStatus.IMPORTED.value:
        return imported
    h, i = holding_table.c, import_table.c
    later = ctx.conn.execute(
        select(i.id)
        .where(i.account_id == imported.account_id, i.last_at > imported.last_at)
        .limit(1)
    ).first()
    if later is not None:
        return imported
    reported = rules.kraken_closing_balances(kraken_rows)
    if not reported:
        return imported
    seen_txids: set[str] = set()
    seen_in_csv: set[str] = set()
    for row in kraken_rows:
        if row.txid in seen_txids:
            continue
        seen_txids.add(row.txid)
        seen_in_csv.add(row.asset)
        if row.fee > 0:
            seen_in_csv.add(row.fee_asset)
    stored = _import_stored(ctx.conn, imported)
    held = _held_by_asset(stored, ctx.conn)
    if not held:
        return imported
    legs = rules.rounded_eur_legs(stored, account.provider or "")
    names = _symbols(ctx.conn, held)
    candidates: dict[UUID, Decimal] = {}
    for asset_id, held_units in held.items():
        symbol = names[asset_id].symbol or names[asset_id].name
        if symbol in reported:
            bal = reported[symbol]
        elif symbol in seen_in_csv:
            return imported
        else:
            prev = ctx.conn.execute(
                select(h.declared_units, h.reconciled, i.last_at)
                .join(import_table, i.id == h.import_id)
                .where(
                    h.account_id == imported.account_id,
                    h.asset_id == asset_id,
                    h.source.in_(_EXCHANGE_HOLDING_SOURCES),
                    h.superseded_by.is_(None),
                    i.last_at < imported.last_at,
                )
                .order_by(i.last_at.desc(), h.created_at.desc())
                .limit(1)
            ).one_or_none()
            if prev is not None:
                if prev.reconciled is not True:
                    return imported
                if any(
                    s.occurred_at > prev.last_at
                    and (
                        s.asset_id == asset_id
                        or (
                            symbol == rules.EUR
                            and s.kind in rules.TRADE_KINDS
                            and s.eur_amount is not None
                        )
                    )
                    for s in stored
                ):
                    return imported
                bal = prev.declared_units
            elif held_units == 0:
                bal = Decimal(0)
            else:
                return imported
        if bal < 0 or not rules.agrees(symbol, bal - held_units, legs):
            return imported
        candidates[asset_id] = bal
    as_of = imported.last_at.date()
    earlier = {
        r.asset_id: r.id
        for r in ctx.conn.execute(
            select(h.id, h.asset_id).where(
                h.import_id == imported.id,
                h.source.in_(_EXCHANGE_HOLDING_SOURCES),
                h.superseded_by.is_(None),
            )
        )
    }
    for asset_id, bal in candidates.items():
        new_id = ctx.conn.execute(
            insert(holding_table)
            .values(
                workspace_id=ctx.workspace_id,
                account_id=imported.account_id,
                asset_id=asset_id,
                as_of=as_of,
                declared_units=bal,
                source=HoldingSource.EXPORT.value,
                document_id=None,
                import_id=imported.id,
                reconciled=True,
                difference_units=bal - held[asset_id],
                created_at=ctx.now,
            )
            .returning(h.id)
        ).scalar_one()
        if asset_id in earlier:
            ctx.conn.execute(
                update(holding_table).where(h.id == earlier[asset_id]).values(superseded_by=new_id)
            )
    ctx.conn.execute(
        update(import_table)
        .where(import_table.c.id == imported.id)
        .values(
            status=ImportStatus.RECONCILED.value,
            error_code=None,
            updated_at=ctx.now,
        )
    )
    append_event(
        ctx,
        EventType.ACCOUNT_MOVEMENTS_RECONCILED,
        imported.account_id,
        MovementImportChecked(
            import_id=imported.id,
            assets_checked=len(candidates),
            assets_mismatched=0,
        ),
    )
    return _refetch(ctx.conn, imported.id)


def declare_holdings(
    ctx: CommandContext, import_id: UUID, body: DeclareHoldingsBody
) -> ExchangeImport:
    """POST /movement-imports/{id}/holdings: the balance per asset the exchange shows at the
    import's last row. Every asset the movements leave non-zero must be typed
    (exchange.balance_missing); an asset the account never moved is refused
    (exchange.balance_unknown_asset). Each typed balance becomes a holding_statement (source
    user, as of the last row's day), replacing the import's earlier typing of that asset; the
    import is reconciled when every typed coin equals Σ movements and the typed EUR lies
    within the rounding bound of the account's rounded EUR legs through the import
    (rules.exchange.agrees, D178 (6) as amended), else unreconciled with the difference named
    per asset, never bridged. The difference is stored on a reconciled EUR too. Typing again
    re-checks."""
    imported = require_row(ctx.conn, import_table, MOVEMENT_IMPORT, import_id, for_update=True)
    account = _require_exchange(ctx.conn, imported.account_id)
    stored = _import_stored(ctx.conn, imported)
    held = _held_by_asset(stored, ctx.conn)
    legs = rules.rounded_eur_legs(stored, account.provider or "")
    typed = {b.asset_id: b.units for b in body.balances}
    unknown = [a for a in typed if a not in held]
    if unknown:
        raise RuleViolationError(
            [E.EXCHANGE_BALANCE_UNKNOWN_ASSET], "a balance was typed for an asset not on it"
        )
    missing = [a for a, units in held.items() if units != 0 and a not in typed]
    if missing:
        raise RuleViolationError([E.EXCHANGE_BALANCE_MISSING], "type every asset it holds")
    as_of = imported.last_at.date()
    h = holding_table.c
    earlier = {
        r.asset_id: r.id
        for r in ctx.conn.execute(
            select(h.id, h.asset_id).where(
                h.import_id == import_id,
                h.source.in_(_EXCHANGE_HOLDING_SOURCES),
                h.superseded_by.is_(None),
            )
        )
    }
    names = _symbols(ctx.conn, held)
    mismatched = 0
    for asset_id, units in typed.items():
        difference = units - held[asset_id]
        reconciled = rules.agrees(names[asset_id].symbol or "", difference, legs)
        mismatched += not reconciled
        new_id = ctx.conn.execute(
            insert(holding_table)
            .values(
                workspace_id=ctx.workspace_id,
                account_id=imported.account_id,
                asset_id=asset_id,
                as_of=as_of,
                declared_units=units,
                source=HoldingSource.USER.value,
                import_id=import_id,
                reconciled=reconciled,
                difference_units=difference,
                created_at=ctx.now,
            )
            .returning(h.id)
        ).scalar_one()
        if asset_id in earlier:
            ctx.conn.execute(
                update(holding_table).where(h.id == earlier[asset_id]).values(superseded_by=new_id)
            )
    status = ImportStatus.UNRECONCILED if mismatched else ImportStatus.RECONCILED
    ctx.conn.execute(
        update(import_table)
        .where(import_table.c.id == import_id)
        .values(
            status=status.value,
            error_code=E.EXCHANGE_UNRECONCILED if mismatched else None,
            updated_at=ctx.now,
        )
    )
    append_event(
        ctx,
        EventType.ACCOUNT_MOVEMENTS_UNRECONCILED
        if mismatched
        else EventType.ACCOUNT_MOVEMENTS_RECONCILED,
        imported.account_id,
        MovementImportChecked(
            import_id=import_id, assets_checked=len(typed), assets_mismatched=mismatched
        ),
    )
    return _exchange_import(ctx.conn, _refetch(ctx.conn, import_id))


def _refetch(conn: Connection, import_id: UUID) -> Row:
    return conn.execute(select(*_IMPORT_COLUMNS).where(import_table.c.id == import_id)).one()


def _typed_now(conn: Connection, import_id: UUID) -> dict[UUID, Row]:
    """The import's current exchange balance per asset (source user or export, not superseded)."""
    h = holding_table.c
    return {
        r.asset_id: r
        for r in conn.execute(
            select(h.asset_id, h.declared_units, h.reconciled, h.difference_units).where(
                h.import_id == import_id,
                h.source.in_(_EXCHANGE_HOLDING_SOURCES),
                h.superseded_by.is_(None),
            )
        )
    }


def book_correction(
    ctx: CommandContext, import_id: UUID, body: BalanceCorrectionBody
) -> ExchangeImport:
    """POST /movement-imports/{id}/corrections: „Differenz als Korrektur buchen“ (D178
    amended, migration 0030). The export misses a movement the exchange itself does not list,
    so a person books one coin's difference: a confirmed `balance_correction` of exactly the
    typed balance's stored difference (the person types no amount), dated at the import's
    last row, source user, no EUR leg, with the person's reason as its note. Then the import
    is checked again with the same typed balances (declare_holdings), so it is reconciled when
    that was the only difference. Never automatic; reversed only by a counter-correction after
    a new typing.

    Refused (RuleViolationError): an import that is not unreconciled
    (exchange.correction_not_unreconciled), one with a later import on the account, whose
    check the correction would change unseen (exchange.correction_not_latest), EUR, which
    keeps D178 (6)'s rounding rule (exchange.correction_eur), a coin not typed for it or
    agreeing already (exchange.correction_no_difference), and a coin whose movements changed
    since the typing, so the difference shown is no longer the one booked
    (exchange.correction_stale)."""
    imported = require_row(ctx.conn, import_table, MOVEMENT_IMPORT, import_id, for_update=True)
    # The account row too: an upload locks it while it inserts its lines, so the checks below
    # never run on a sum a concurrent upload is about to change (lock order import → account;
    # no command takes the account and then an import).
    _require_exchange(ctx.conn, imported.account_id, for_update=True)
    if imported.status != ImportStatus.UNRECONCILED.value:
        raise RuleViolationError(
            [E.EXCHANGE_CORRECTION_NOT_UNRECONCILED], "this import's balances do not differ"
        )
    i = import_table.c
    later = ctx.conn.execute(
        select(i.id)
        .where(i.account_id == imported.account_id, i.last_at > imported.last_at)
        .limit(1)
    ).first()
    if later is not None:
        raise RuleViolationError(
            [E.EXCHANGE_CORRECTION_NOT_LATEST], "a later import of the account exists"
        )
    names = _symbols(ctx.conn, [body.asset_id])
    if body.asset_id in names and names[body.asset_id].symbol == rules.EUR:
        raise RuleViolationError([E.EXCHANGE_CORRECTION_EUR], "EUR keeps its rounding rule")
    typed = _typed_now(ctx.conn, import_id)
    balance = typed.get(body.asset_id)
    if balance is None or balance.reconciled or not balance.difference_units:
        raise RuleViolationError(
            [E.EXCHANGE_CORRECTION_NO_DIFFERENCE], "this coin agrees with its typed balance"
        )
    held = _import_held(ctx.conn, imported).get(body.asset_id, Decimal(0))
    if balance.declared_units - held != balance.difference_units:
        raise RuleViolationError(
            [E.EXCHANGE_CORRECTION_STALE], "the movements changed since the balance was typed"
        )
    quantity = balance.difference_units
    movement_id = ctx.conn.execute(
        insert(movement_table)
        .values(
            workspace_id=ctx.workspace_id,
            account_id=imported.account_id,
            asset_id=body.asset_id,
            kind=MovementKind.BALANCE_CORRECTION.value,
            quantity=quantity,
            occurred_at=imported.last_at,
            source=MovementSource.USER.value,
            status=MovementStatus.CONFIRMED.value,
            note=body.reason,
            created_at=ctx.now,
        )
        .returning(movement_table.c.id)
    ).scalar_one()
    append_event(
        ctx,
        EventType.MOVEMENT_CONFIRMED,
        movement_id,
        MovementRecorded(
            account_id=imported.account_id,
            asset_id=body.asset_id,
            kind=MovementKind.BALANCE_CORRECTION,
            source=MovementSource.USER,
        ),
    )
    append_event(
        ctx,
        EventType.ACCOUNT_BALANCE_CORRECTED,
        imported.account_id,
        BalanceCorrected(import_id=import_id, movement_id=movement_id, asset_id=body.asset_id),
    )
    return declare_holdings(
        ctx,
        import_id,
        DeclareHoldingsBody(
            balances=[
                HoldingBalance(asset_id=asset_id, units=row.declared_units)
                for asset_id, row in typed.items()
            ]
        ),
    )


# --- Answers ----------------------------------------------------------------------------------


def _require_proposed(conn: Connection, movement_id: UUID) -> Row:
    row = require_row(conn, movement_table, EntityType.MOVEMENT, movement_id, for_update=True)
    _require_exchange(conn, row.account_id)
    if row.superseded_by is not None or row.status != MovementStatus.PROPOSED.value:
        raise RuleViolationError(
            [E.EXCHANGE_MOVEMENT_DONE], "this movement was answered or corrected already"
        )
    return row


def _confirm(ctx: CommandContext, row: Row) -> None:
    m = movement_table.c
    ctx.conn.execute(
        update(movement_table).where(m.id == row.id).values(status=MovementStatus.CONFIRMED.value)
    )
    append_event(
        ctx,
        EventType.MOVEMENT_CONFIRMED,
        row.id,
        MovementRecorded(
            account_id=row.account_id,
            asset_id=row.asset_id,
            kind=MovementKind(row.kind),
            source=MovementSource(row.source),
            document_id=row.document_id,
        ),
    )


def confirm_movement(ctx: CommandContext, movement_id: UUID) -> None:
    """POST /movements/{id}/confirm: the proposed movement is right as it stands (a coin
    withdrawal went to an own wallet; a deposit was a bonus)."""
    from ..chain import transfers as chain_transfers

    _confirm(ctx, _require_proposed(ctx.conn, movement_id))
    chain_transfers.relink_after_answer(ctx)  # D184: a confirmed leg may link now


def answers_for(quantity: Decimal) -> list[MovementKind]:
    """The kinds a person may answer for a coin movement, by its direction."""
    return list(_INWARD_ANSWERS if quantity > 0 else _OUTWARD_ANSWERS)


def answer_movement(ctx: CommandContext, movement_id: UUID, body: AnswerMovementBody) -> UUID:
    """POST /movements/{id}/answer: what the proposed movement really was; a kind of the
    other direction is refused (exchange.answer_invalid). The same kind confirms it; another
    kind replaces it by a confirmed row of that kind. Returns the current movement's id.

    An answer never teaches a deposit address (D261, review fixes 16 Nov 2026): the person
    does not see which wallet send an address would come from, so a payment to a third party
    could be learned as the exchange's. Learning is the remember box of a person's pick of the
    two legs (POST /transfers), which the transfer card offers once the deposit is answered."""
    row = _require_proposed(ctx.conn, movement_id)
    if body.kind not in answers_for(row.quantity):
        raise RuleViolationError(
            [E.EXCHANGE_ANSWER_INVALID], "this kind does not fit the movement's direction"
        )
    from ..chain import transfers as chain_transfers

    new_id = book_as(ctx, row, body.kind)
    chain_transfers.relink_after_answer(ctx)  # D184: a confirmed leg may link now
    return new_id


def book_as(ctx: CommandContext, row: Row, kind: MovementKind) -> UUID:
    """The proposed movement `row` (locked) booked as `kind`: the same kind confirms it,
    another replaces it by a confirmed row of that kind; the current movement's id. A
    person's answer (answer_movement) and a movement worth under a cent booked by code
    (services.tiny_entries, phase 10 §7.42 (c)) write the same."""
    if kind.value == row.kind:
        _confirm(ctx, row)
        return row.id
    return _supersede(ctx, row.id, {"kind": kind.value, "status": MovementStatus.CONFIRMED.value})


def confirm_withdrawals(ctx: CommandContext, import_id: UUID) -> WithdrawalsConfirmed:
    """POST /movement-imports/{id}/withdrawals/confirm: „Alle Auszahlungen gingen an eigene
    Wallets“ (D178 (4)): every proposed coin withdrawal read from the import's file is
    confirmed as it stands."""
    imported = require_row(ctx.conn, import_table, MOVEMENT_IMPORT, import_id, for_update=True)
    m = movement_table.c
    rows = ctx.conn.execute(
        select(movement_table)
        .where(
            m.account_id == imported.account_id,
            m.document_id == imported.document_id,
            m.kind == MovementKind.INTERNAL_TRANSFER_OUT.value,
            m.status == MovementStatus.PROPOSED.value,
            m.superseded_by.is_(None),
        )
        .order_by(m.occurred_at, m.id)
        .with_for_update()
    ).all()
    for row in rows:
        _confirm(ctx, row)
    from ..chain import transfers as chain_transfers

    chain_transfers.relink_after_answer(ctx)  # D184: each confirmed withdrawal may link now
    return WithdrawalsConfirmed(confirmed=len(rows))


# --- Taking an answer back (phase 10 §7.43 (a), D600–D604) ------------------------------------


@dataclass(frozen=True)
class _Answer:
    """What the history says of a current, confirmed exchange movement that was proposed once:
    the kind it was last proposed as, and whether code booked it (§7.42 (c))."""

    proposed_kind: MovementKind
    by_app: bool


def movement_chains(
    conn: Connection, account_ids: Sequence[UUID], ids: Sequence[UUID]
) -> dict[UUID, list[UUID]]:
    """Per movement of `ids` (of the accounts `account_ids`), itself and every row before it
    (`superseded_by` walked back), newest first: one read of the accounts' superseded rows (by
    the account index), walked in memory."""
    if not ids:
        return {}
    m = movement_table.c
    before_of = {
        after: before
        for before, after in conn.execute(
            select(m.id, m.superseded_by).where(
                m.account_id.in_(list(set(account_ids))), m.superseded_by.is_not(None)
            )
        )
    }
    chains = {}
    for i in ids:
        chain, seen = [i], {i}
        while (before := before_of.get(chain[-1])) is not None and before not in seen:
            chain.append(before)
            seen.add(before)
        chains[i] = chain
    return chains


def _answers(conn: Connection, account_id: UUID, ids: Sequence[UUID]) -> dict[UUID, _Answer]:
    """D600: which of the account's current, confirmed movements `ids` hold an answer: the
    movement (or a row before it) was proposed, and confirmed after its last proposal. The
    answer is the first confirmation after that proposal: by the app when its actor is a system
    one (§7.42 (c)'s booking by code, D596 amended), else by a person. A movement imported
    confirmed (a trade, a reward, an EUR transfer, D166) or a balance correction was never
    proposed and holds none. One read for all of them: each movement's chain (`superseded_by`
    walked back within the account, by the account index) joined to its proposals and
    confirmations (the event log's entity index), oldest first."""
    from ..transfers import _among  # transfers imports the statement services

    if not ids:
        return {}
    m, e = movement_table.c, event_table.c
    start = select(m.id.label("head"), m.id.label("row")).where(_among(m.id, list(ids)))
    chain = start.cte("chain", recursive=True)
    before = movement_table.alias("before")
    chain = chain.union_all(
        select(chain.c.head, before.c.id).where(
            before.c.account_id == account_id, before.c.superseded_by == chain.c.row
        )
    )
    events = conn.execute(
        select(chain.c.head, e.type, e.seq, e.actor_type, e.payload["kind"].astext.label("kind"))
        .join(event_table, e.entity_id == chain.c.row)
        .where(
            e.entity_type == EntityType.MOVEMENT.value,
            e.type.in_([EventType.MOVEMENT_PROPOSED.value, EventType.MOVEMENT_CONFIRMED.value]),
        )
        .order_by(e.seq)
    ).all()
    proposed: dict[UUID, Row] = {}
    for event in events:
        if event.type == EventType.MOVEMENT_PROPOSED.value:
            proposed[event.head] = event
    out: dict[UUID, _Answer] = {}
    for event in events:
        last = proposed.get(event.head)
        if (
            event.type == EventType.MOVEMENT_CONFIRMED.value
            and last is not None
            and event.seq > last.seq
            and event.head not in out
        ):
            out[event.head] = _Answer(
                proposed_kind=MovementKind(last.kind),
                by_app=event.actor_type == ActorType.SYSTEM.value,
            )
    return out


def _linked_ids(
    conn: Connection, ids: Sequence[UUID], *, links: Sequence[Row] | None = None
) -> set[UUID]:
    """D603: the movements of `ids` a current transfer link holds (a coin link to a wallet's
    leg, an EUR leg paired with its bank line, a learned link: link_by_hand, the matchers).
    Current as services.transfers._current_links counts it (as chain.transfers.learned_links
    does): a link „Verknüpfung lösen“ ended, or one whose leg was re-booked, no longer holds the
    movement, though its row is not superseded. One of every page's shared reads (kept per
    data version)."""
    if not ids:
        return set()
    from ..transfers import _current_links

    wanted = set(ids)
    return {
        i
        for r in (_current_links(conn) if links is None else links)
        for i in (r.out_movement_id, r.in_movement_id)
        if i in wanted
    }


def undo_movement(ctx: CommandContext, movement_id: UUID) -> UUID:
    """POST /movements/{id}/undo: „Antwort zurücknehmen“ (phase 10 §7.43 (a), D600–D604). A
    new proposed row of the kind the movement was last proposed as replaces the answered one
    (`_supersede`: its hash, network, fees and amounts stay), so the movement is asked in Zu
    prüfen again; the answer stays in the history (append-only), and `movement.answer_undone`
    on the new row marks it, so code never books it again (services.tiny_entries, D602). The
    lots, the holdings statement and §23 read confirmed movements only, so they follow on the
    next read (D604). Returns the new row's id.

    Lock order (transfers._lock, tiny_entries.book): the exchange account's row, the transfer
    lock, then the movement; the link check runs under them. 404 for an unknown movement or
    one of another workspace; 422 exchange.not_an_exchange for a wallet's or a depot's leg,
    exchange.undo_stale for a row no longer current, exchange.undo_not_answered for one no
    person or code answered (imported confirmed, still proposed, a trade's leg),
    exchange.undo_linked while a transfer link holds it (D603)."""
    from ..transfers import _lock

    seen = require_row(ctx.conn, movement_table, EntityType.MOVEMENT, movement_id)
    _require_exchange(ctx.conn, seen.account_id, for_update=True)
    _lock(ctx)
    row = require_row(ctx.conn, movement_table, EntityType.MOVEMENT, movement_id, for_update=True)
    if row.superseded_by is not None:
        raise RuleError(E.EXCHANGE_UNDO_STALE, "the movement changed since it was read")
    answer = None
    if row.status == MovementStatus.CONFIRMED.value and row.group_id is None:
        answer = _answers(ctx.conn, row.account_id, [row.id]).get(row.id)
    if answer is None:
        raise RuleError(E.EXCHANGE_UNDO_NOT_ANSWERED, "no answer to take back")
    if _linked_ids(ctx.conn, [row.id]):
        raise RuleError(E.EXCHANGE_UNDO_LINKED, "a transfer link holds the movement")
    new_id = _supersede(
        ctx,
        row.id,
        {"kind": answer.proposed_kind.value, "status": MovementStatus.PROPOSED.value},
    )
    append_event(
        ctx,
        EventType.MOVEMENT_ANSWER_UNDONE,
        new_id,
        MovementAnswerUndone(
            undone_movement_id=row.id,
            answered_kind=MovementKind(row.kind),
            proposed_kind=answer.proposed_kind,
            by_app=answer.by_app,
        ),
    )
    return new_id


# --- Reads ------------------------------------------------------------------------------------


def _symbols(conn: Connection, ids: Iterable[UUID]) -> dict[UUID, Row]:
    a = asset_table.c
    wanted = list(set(ids))
    if not wanted:
        return {}
    return {r.id: r for r in conn.execute(select(a.id, a.symbol, a.name).where(a.id.in_(wanted)))}


def _exchange_import(conn: Connection, imported: Row) -> ExchangeImport:
    held = _import_held(conn, imported)
    h = holding_table.c
    typed = {
        r.asset_id: r
        for r in conn.execute(
            select(h.asset_id, h.declared_units, h.reconciled, h.difference_units).where(
                h.import_id == imported.id, h.superseded_by.is_(None)
            )
        )
    }
    names = _symbols(conn, held)
    balances = [
        ImportBalance(
            asset_id=asset_id,
            symbol=names[asset_id].symbol or names[asset_id].name,
            held=units,
            typed=typed[asset_id].declared_units if asset_id in typed else None,
            reconciled=typed[asset_id].reconciled if asset_id in typed else None,
            difference_units=typed[asset_id].difference_units if asset_id in typed else None,
        )
        for asset_id, units in held.items()
    ]
    balances.sort(key=lambda b: (b.symbol != rules.EUR, b.symbol))
    return ExchangeImport(**_to_import(imported).model_dump(), balances=balances)


def exchange_overview(conn: Connection, account_id: UUID) -> ExchangeOverview:
    """GET /accounts/{id}/exchange (see ExchangeOverview)."""
    account = _require_exchange(conn, account_id)
    stored = _current(conn, account_id)
    held = _held_by_asset(stored, conn)
    names = _symbols(conn, held)
    h = holding_table.c
    last_typed = {}
    for r in conn.execute(
        select(h.asset_id, h.as_of, h.declared_units, h.reconciled, h.difference_units)
        .where(
            h.account_id == account_id,
            h.source.in_(_EXCHANGE_HOLDING_SOURCES),
            h.superseded_by.is_(None),
        )
        .order_by(h.as_of, h.created_at)
    ):
        last_typed[r.asset_id] = r
    positions = [
        ExchangePosition(
            asset_id=asset_id,
            symbol=names[asset_id].symbol or names[asset_id].name,
            name=names[asset_id].name,
            units=units,
            typed_units=last_typed[asset_id].declared_units if asset_id in last_typed else None,
            typed_as_of=last_typed[asset_id].as_of if asset_id in last_typed else None,
            reconciled=last_typed[asset_id].reconciled if asset_id in last_typed else None,
            difference_units=(
                last_typed[asset_id].difference_units if asset_id in last_typed else None
            ),
        )
        for asset_id, units in held.items()
    ]
    positions.sort(key=lambda p: (p.symbol != rules.EUR, p.symbol))
    imports = conn.execute(
        select(*_IMPORT_COLUMNS)
        .where(import_table.c.account_id == account_id)
        .order_by(import_table.c.last_at.desc(), import_table.c.created_at.desc())
    ).all()
    open_rows = _open_withdrawals(stored)
    open_count = len(open_rows)
    todos = []
    if account.provider == rules.BINANCE and times.zone_unknown(conn, account_id):
        todos.append(E.EXCHANGE_TIME_ZONE_UNKNOWN)  # D178 amended (4)
    if account.provider == rules.BINANCE and open_count:
        todos.append(_history_todo(conn, account_id, open_rows))
    return ExchangeOverview(
        account_id=account_id,
        provider=account.provider or "",
        positions=positions,
        reconciled=rules.overall(p.reconciled for p in positions),
        imports=[_exchange_import(conn, r) for r in imports],
        withdrawals_open=open_count,
        movements_to_answer=sum(1 for s in stored if s.status is MovementStatus.PROPOSED),
        todos=todos,
        learned=[
            LearnedExchangeAddress.model_validate(asdict(r))
            for r in learned.learned_of(conn, account_id)
        ],
    )


def forget_learned(ctx: CommandContext, account_id: UUID, learned_id: UUID) -> None:
    """POST /accounts/{id}/learned/{learned_id}/forget: „Vergessen“ (D261). 404 for a row of
    another exchange or none; 409 when it was forgotten already. Links stay."""
    learned.forget(ctx, account_id, learned_id)


def _question(kind: MovementKind, status: MovementStatus) -> str | None:
    if status is MovementStatus.PROPOSED and kind is MovementKind.CASHBACK_REWARD:
        return E.EXCHANGE_DEPOSIT_QUESTION
    return None


_UNSHOWN = frozenset({"counterparty_hmac", "counterparty_masked"})


def exchange_movements(conn: Connection, account_id: UUID) -> list[ExchangeMovementRow]:
    """GET /accounts/{id}/movements: the account's current movements, newest first, each
    with its symbol and, while proposed, its question and the kinds it may be answered as;
    once answered, who answered it and whether „Antwort zurücknehmen“ applies (§7.43 (a))."""
    _require_exchange(conn, account_id)
    m, a = movement_table.c, asset_table.c
    rows = conn.execute(
        select(movement_table, a.symbol.label("symbol"), a.name.label("asset_name"))
        .join(asset_table, a.id == m.asset_id)
        .where(m.account_id == account_id, m.superseded_by.is_(None))
        .order_by(m.occurred_at.desc(), m.id)
    ).all()
    from ..chain import transfers as chain_transfers
    from ..transfers import _current_links

    # one read of the current links (each kept read checks the data version once) for both
    # „Verknüpfung lösen“ and the answers a link holds
    links = _current_links(conn)
    released = chain_transfers.learned_links(conn, [r.id for r in rows], links=links)
    # §7.43 (a), D600, D603: who answered each answered movement, and whether a link holds it
    candidates = [
        r.id for r in rows if r.status == MovementStatus.CONFIRMED.value and r.group_id is None
    ]
    answered = _answers(conn, account_id, candidates)
    linked = _linked_ids(conn, list(answered), links=links)
    other = _other_side_accounts(conn, linked, links)
    out = []
    for r in rows:
        kind, status = MovementKind(r.kind), MovementStatus(r.status)
        answer = answered.get(r.id)
        # D261: a chain send's counterparty (HMAC, masked) is the linker's, never shown here
        values = {c.name: getattr(r, c.name) for c in movement_table.c if c.name not in _UNSHOWN}
        out.append(
            ExchangeMovementRow(
                **values,
                symbol=r.symbol or r.asset_name,
                question=_question(kind, status),
                answers=answers_for(r.quantity) if status is MovementStatus.PROPOSED else [],
                learned_link_id=released.get(r.id),
                answered_by=None if answer is None else "app" if answer.by_app else "person",
                undoable=answer is not None and r.id not in linked,
                linked=answer is not None and r.id in linked,
                link_releasable=(
                    answer is not None and r.id in linked and released.get(r.id) is not None
                ),
                linked_account_id=other.get(r.id, (None, None))[0] if answer else None,
                linked_account_name=other.get(r.id, (None, None))[1] if answer else None,
            )
        )
    return out


def _other_side_accounts(
    conn: Connection, ids: set[UUID], links: Sequence[Row]
) -> dict[UUID, tuple[UUID, str]]:
    """Phase 10 §7.46 (4), D631: movement id → the account (id, label) of the other side of the
    current link that holds it (a bank line's account, or the other movement's: a wallet, a
    depot, another exchange). At most two reads, whatever the number of movements: the bank
    lines' accounts and the other movements' accounts, each joined with its label."""
    if not ids:
        return {}
    side_tx: dict[UUID, UUID] = {}
    side_mv: dict[UUID, UUID] = {}
    for r in links:
        for mine, tx, mv in (
            (r.out_movement_id, r.in_transaction_id, r.in_movement_id),
            (r.in_movement_id, r.out_transaction_id, r.out_movement_id),
        ):
            if mine is None or mine not in ids or mine in side_tx or mine in side_mv:
                continue
            if tx is not None:
                side_tx[mine] = tx
            elif mv is not None:
                side_mv[mine] = mv
    acc = account_table.c
    of_tx: dict[UUID, tuple[UUID, str]] = {}
    if side_tx:
        t = tx_table.c
        of_tx = {
            r.id: (r.account_id, r.label)
            for r in conn.execute(
                select(t.id, t.account_id, acc.label)
                .join(account_table, acc.id == t.account_id)
                .where(t.id.in_(set(side_tx.values())))
            )
        }
    of_mv: dict[UUID, tuple[UUID, str]] = {}
    if side_mv:
        m = movement_table.c
        of_mv = {
            r.id: (r.account_id, r.label)
            for r in conn.execute(
                select(m.id, m.account_id, acc.label)
                .join(account_table, acc.id == m.account_id)
                .where(m.id.in_(set(side_mv.values())))
            )
        }
    out = {mine: of_tx[tx] for mine, tx in side_tx.items() if tx in of_tx}
    out.update({mine: of_mv[mv] for mine, mv in side_mv.items() if mv in of_mv})
    return out


# The exchange cards' texts, German beside English (phase 10 D284); chosen when Zu prüfen is
# read.
TEXTS = i18n.Texts(
    "exchange",
    {
        "pending": (
            "Der Export von {label} bis {day} ist eingelesen. Zum Abgleich fehlt der Bestand,"
            " den die Börse je Coin zeigt.",
            "The export of {label} up to {day} has been read. To reconcile it, the balance the"
            " exchange shows per coin is missing.",
        ),
        "pending.question": (
            "Stimmt der vorgeschlagene Bestand mit der Börse überein? Bitte unter"
            " „Bestand prüfen & übernehmen“ prüfen und übernehmen.",
            "Does the proposed balance match the exchange? Please review and accept it under"
            " “Review & accept balance”.",
        ),
        "wrong": (
            "{symbol}: laut Börse {typed}, gebucht {held}",
            "{symbol}: per the exchange {typed}, booked {held}",
        ),
        "unreconciled": (
            "Der Bestand laut Börse zum {day} weicht ab ({wrong}).",
            "The balance per the exchange on {day} differs ({wrong}).",
        ),
        "unreconciled.question": (
            "Fehlt ein Teil des Exports, oder wurde ein Bestand falsch abgelesen? Bitte einen"
            " vollständigen Export hochladen oder den Bestand neu eingeben. Fehlt im Export eine"
            " Bewegung, die die Börse selbst nicht aufführt, lässt sich die Differenz eines Coins"
            " mit Grund als Korrektur buchen; Hausbuch gleicht nie selbst aus.",
            "Is part of the export missing, or was a balance read wrongly? Please upload a"
            " complete export or enter the balance again. If the export lacks a movement the"
            " exchange itself does not list, a coin's difference can be booked as a correction"
            " with a reason; Hausbuch never balances it by itself.",
        ),
        "withdrawals.one": (
            "{n} Auszahlung von Coins aus dem Export: Hausbuch weiß nicht, wohin sie gingen.",
            "{n} coin withdrawal from the export: Hausbuch does not know where it went.",
        ),
        "withdrawals.many": (
            "{n} Auszahlungen von Coins aus dem Export: Hausbuch weiß nicht, wohin sie gingen.",
            "{n} coin withdrawals from the export: Hausbuch does not know where they went.",
        ),
        "withdrawals.question": (
            "Gingen alle an eigene Wallets? Sonst einzeln auf der Kontoseite beantworten.",
            "Did they all go to own wallets? Otherwise answer them one by one on the account's"
            " page.",
        ),
        "cashback": (
            "Eingang von {symbol} am {day} ohne Kauf.",
            "Receipt of {symbol} on {day} without a purchase.",
        ),
        "cashback.question": (
            "Ist dieser Eingang ein Bonus oder kam er von einer eigenen Wallet?",
            "Is this receipt a bonus or did it come from an own wallet?",
        ),
        "unknown": (
            "Eine Bewegung von {symbol} am {day}, die Hausbuch nicht kennt.",
            "A movement of {symbol} on {day} that Hausbuch does not know.",
        ),
        "unknown.question": ("Was war diese Bewegung?", "What was this movement?"),
    },
)


def _units(units: Decimal) -> str:
    """A coin's units as typed, no grouping: de „150,01“, en „150.01“."""
    text = format(units.normalize(), "f") if units != 0 else "0"
    return text if i18n.english() else text.replace(".", ",")


def exchange_inbox_items(conn: Connection) -> list[InboxItem]:
    """The Zu prüfen cards of the exchange accounts (principle 7): the latest import of each
    account while it waits for its balances or disagrees with them; per import, its proposed
    coin withdrawals with the one answer for all (D178 (4)); and each other proposed coin
    movement (a crypto deposit: a bonus? an unknown row). Texts name coins and counts, never
    an amount in euro, an address or a transaction hash."""
    acc, i, m = account_table.c, import_table.c, movement_table.c
    items: list[InboxItem] = []
    latest = (
        select(i.account_id, func.max(i.last_at).label("last_at")).group_by(i.account_id)
    ).subquery()
    imports = conn.execute(
        select(*_IMPORT_COLUMNS, acc.label.label("account_label"))
        .join(account_table, acc.id == i.account_id)
        .join(latest, (latest.c.account_id == i.account_id) & (latest.c.last_at == i.last_at))
        .where(acc.kind == AccountKind.EXCHANGE.value)
        .order_by(i.created_at.desc())
    ).all()
    seen: set[UUID] = set()
    for r in imports:
        if r.account_id in seen:
            continue
        seen.add(r.account_id)
        day = i18n.day(r.last_at.date())
        if r.status == ImportStatus.IMPORTED.value:
            items.append(
                InboxItem(
                    kind=InboxItemKind.EXCHANGE_PENDING_BALANCE,
                    created_at=r.created_at,
                    reasoning=TEXTS("pending", label=r.account_label, day=day),
                    question=TEXTS("pending.question"),
                    import_id=r.id,
                    account_id=r.account_id,
                )
            )
        elif r.status == ImportStatus.UNRECONCILED.value:
            exchange_import = _exchange_import(conn, r)
            wrong = "; ".join(
                TEXTS(
                    "wrong",
                    symbol=b.symbol,
                    typed=_units(b.typed or Decimal(0)),
                    held=_units(b.held),
                )
                for b in exchange_import.balances
                if b.reconciled is False
            )
            items.append(
                InboxItem(
                    kind=InboxItemKind.EXCHANGE_UNRECONCILED,
                    created_at=r.updated_at,
                    reasoning=TEXTS("unreconciled", day=day, wrong=wrong),
                    question=TEXTS("unreconciled.question"),
                    import_id=r.id,
                    account_id=r.account_id,
                    error_code=E.EXCHANGE_UNRECONCILED,
                )
            )
    # Proposed coin withdrawals, one card per import (by the document they were read from).
    withdrawals = conn.execute(
        select(i.id, i.account_id, i.created_at, func.count(m.id).label("n"))
        .join(movement_table, (m.document_id == i.document_id) & (m.account_id == i.account_id))
        .join(account_table, acc.id == i.account_id)
        .where(
            acc.kind == AccountKind.EXCHANGE.value,
            m.kind == MovementKind.INTERNAL_TRANSFER_OUT.value,
            m.status == MovementStatus.PROPOSED.value,
            m.superseded_by.is_(None),
        )
        .group_by(i.id, i.account_id, i.created_at)
    ).all()
    for r in withdrawals:
        items.append(
            InboxItem(
                kind=InboxItemKind.EXCHANGE_WITHDRAWALS,
                created_at=r.created_at,
                reasoning=TEXTS("withdrawals.one" if r.n == 1 else "withdrawals.many", n=r.n),
                question=TEXTS("withdrawals.question"),
                import_id=r.id,
                account_id=r.account_id,
            )
        )
    a = asset_table.c
    singles = conn.execute(
        select(m.id, m.account_id, m.kind, m.occurred_at, m.created_at, a.symbol)
        .join(asset_table, a.id == m.asset_id)
        .join(account_table, acc.id == m.account_id)
        .where(
            acc.kind == AccountKind.EXCHANGE.value,
            m.kind != MovementKind.INTERNAL_TRANSFER_OUT.value,
            m.status == MovementStatus.PROPOSED.value,
            m.superseded_by.is_(None),
        )
    ).all()
    for r in singles:
        key = "cashback" if r.kind == MovementKind.CASHBACK_REWARD.value else "unknown"
        reasoning = TEXTS(key, symbol=r.symbol, day=i18n.day(r.occurred_at.date()))
        question = TEXTS(f"{key}.question")
        items.append(
            InboxItem(
                kind=InboxItemKind.EXCHANGE_MOVEMENT,
                created_at=r.created_at,
                reasoning=reasoning,
                question=question,
                movement_id=r.id,
                account_id=r.account_id,
                error_code=_question(MovementKind(r.kind), MovementStatus.PROPOSED),
            )
        )
    return items


__all__ = [
    "answer_movement",
    "asset_for_symbol",
    "book_correction",
    "confirm_movement",
    "confirm_withdrawals",
    "declare_holdings",
    "exchange_inbox_items",
    "exchange_movements",
    "exchange_overview",
    "import_export",
]
