"""An exchange's export stored through Dokumente, read onto its account from the stored file
(docs/phases/phase-6.md §19, D428–D430; 7 Dec 2026, Luis uploaded a Kraken export under
Dokumente and was told to upload it again on the account).

An export uploaded anywhere but its account's page stops before the model with
proposal.exchange_export_not_read (D166: it holds Binance's User ID and the withdrawal
addresses). That stop stays; what changes is the answer: the file is read by code where it is,

- `exchange_offer`: which exchange the stored file is (its header line, read_export) and the
  accounts of that exchange it can go onto; derived on read, so a card from before this change
  gets the offer too;
- `import_stored_export`: „Auf Konto importieren“, the stored bytes through import_export, so
  every check, the dedup (the same file twice imports nothing twice) and the superseding of the
  stop are the account page's own;
- `create_account_from_export`: „Konto anlegen und einlesen“ for a transaction export when the
  household has no account of that exchange yet;
- `import_onto_only_exchange`: the document_read job's follow-up, the file read at once onto the
  one account of its exchange (D429), as a bank file follows the account that holds its IBAN.

Nothing here quotes a cell of the file, and the ZIP member name is never kept (D178 (2)).
"""

import hashlib
from datetime import date
from uuid import UUID

from sqlalchemy import Connection, exists, func, select

from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import movement_import as import_table
from hausbuch.db.tables import proposal as proposal_table
from hausbuch.rules import errors as E
from hausbuch.rules.errors import RuleError
from hausbuch.rules.exchange import BINANCE
from hausbuch.schemas.bank import (
    AccountCreate,
    ExchangeAccountBody,
    ExchangeAccountCreated,
    ExchangeFileCandidate,
    ExchangeFileKind,
    ExchangeFileOffer,
)
from hausbuch.schemas.enums import AccountKind, AccountPurpose, EntityType, ProposalStatus
from hausbuch.schemas.household import ExchangeUpload, SetOwnershipBody
from hausbuch.storage import BlobStore

from ..context import CommandContext
from ..documents import LOCAL_TIME_ZONE, document_media_type, get_document, read_original
from ..errors import NotFoundError
from . import ExportKind, read_export
from .imports import _PROVIDER, import_export

# The stop proposals.PROPOSAL_EXCHANGE_EXPORT_NOT_READ (proposals imports matching, which
# imports the exchange services, so the code is repeated here and checked equal by a test).
EXCHANGE_EXPORT_NOT_READ = "proposal.exchange_export_not_read"

_KINDS = {
    ExportKind.BISON: ExchangeFileKind.TRANSACTIONS,
    ExportKind.BINANCE_TRANSACTIONS: ExchangeFileKind.TRANSACTIONS,
    ExportKind.KRAKEN: ExchangeFileKind.TRANSACTIONS,
    ExportKind.BINANCE_WITHDRAWALS: ExchangeFileKind.WITHDRAWALS,
}


def _waiting(conn: Connection, document_id: UUID) -> bool:
    """The document's read stopped as an exchange export (the stop still failed, not
    superseded) and no import holds it: one query, before any blob is read."""
    p = proposal_table.c
    refused = exists().where(
        p.document_id == document_id,
        p.status == ProposalStatus.FAILED.value,
        p.error_code == EXCHANGE_EXPORT_NOT_READ,
    )
    imported = exists().where(import_table.c.document_id == document_id)
    return bool(conn.execute(select(refused & ~imported)).scalar_one())


def _file_kind(data: bytes) -> tuple[str, ExchangeFileKind] | None:
    """The exchange and the kind of export of the bytes, None for a file that is none."""
    try:
        export = read_export(data)
    except RuleError as exc:
        if exc.code == E.EXCHANGE_BINANCE_SPOT_HISTORY:
            return BINANCE, ExchangeFileKind.SPOT_HISTORY
        return None
    return _PROVIDER[export.kind], _KINDS[export.kind]


def _accounts_of(conn: Connection, provider: str) -> list[ExchangeFileCandidate]:
    a = account_table.c
    rows = conn.execute(
        select(a.id, a.label)
        .where(a.kind == AccountKind.EXCHANGE.value, a.provider == provider)
        .order_by(a.label, a.id)
    ).all()
    return [ExchangeFileCandidate(account_id=r.id, label=r.label) for r in rows]


def exchange_offer(
    conn: Connection, store: BlobStore, document_id: UUID
) -> ExchangeFileOffer | None:
    """D428: for a document whose read stopped as an exchange export and that no import holds,
    the exchange its stored file is and the accounts of that exchange; the only one is
    pre-selected. None for any other document and for an original the store cannot give back
    (the import itself then reports the reason)."""
    if not _waiting(conn, document_id):
        return None
    try:
        found = _file_kind(read_original(conn, store, document_id))
    except Exception:  # noqa: BLE001 - an offer is never worth an unreachable document page
        return None
    if found is None:
        return None
    provider, kind = found
    if kind is ExchangeFileKind.SPOT_HISTORY:
        return ExchangeFileOffer(provider=provider, kind=kind)
    candidates = _accounts_of(conn, provider)
    return ExchangeFileOffer(
        provider=provider,
        kind=kind,
        candidates=candidates,
        suggested_account_id=candidates[0].account_id if len(candidates) == 1 else None,
        can_create=kind is ExchangeFileKind.TRANSACTIONS and not candidates,
    )


def import_stored_export(
    ctx: CommandContext, store: BlobStore, document_id: UUID, account_id: UUID
) -> ExchangeUpload:
    """POST /documents/{id}/import-exchange, „Auf Konto importieren“: the stored original read
    onto the exchange account exactly as an upload of the same file on its page (import_export
    with the document's bytes, media type and file name: Binance names its time zone there,
    D178 amended (4)). The bytes are the document's, so upload_document finds this document
    again (D9), the stop is superseded and the same file again imports nothing new."""
    document = get_document(ctx.conn, document_id)
    if document is None:
        raise NotFoundError(EntityType.DOCUMENT, document_id)
    media_type = document_media_type(ctx.conn, document_id)
    assert media_type is not None  # every document has its file row
    data = read_original(ctx.conn, store, document_id)
    return import_export(
        ctx,
        store,
        account_id,
        data,
        media_type=media_type,
        original_filename=document.original_filename,
    )


def _lock_exchange_accounts(ctx: CommandContext) -> None:
    """pg_advisory_xact_lock per workspace for „Konto anlegen und einlesen“ from an exchange
    export (review of §19, 7 Dec 2026), released at commit or rollback: taken before the
    offer is read, so of two simultaneous calls (one document twice, or two exports of one
    exchange) the second waits, then sees the first's account and is refused
    (exchange.no_account_offer) instead of creating a second one (READ COMMITTED)."""
    material = b"hausbuch:exchange-account:" + ctx.workspace_id.bytes
    key = int.from_bytes(hashlib.sha256(material).digest()[:8], "big", signed=True)
    ctx.conn.execute(select(func.pg_advisory_xact_lock(key)))


def create_account_from_export(
    ctx: CommandContext, store: BlobStore, document_id: UUID, body: ExchangeAccountBody
) -> ExchangeAccountCreated:
    """POST /documents/{id}/exchange-account, „Konto anlegen und einlesen“ (D428): for a
    transaction export waiting under Dokumente whose exchange has no account yet, the exchange
    account is created (its provider read from the stored file on the server, private, no cash
    anchor: 0,00 from today, as the account form creates one) and the file read onto it, in the
    caller's one transaction, so a refused import leaves no account behind. 404 for an unknown
    document; 422 exchange.no_account_offer for a document without that offer (not waiting,
    not a transaction export, or its exchange has an account already)."""
    if get_document(ctx.conn, document_id) is None:
        raise NotFoundError(EntityType.DOCUMENT, document_id)
    _lock_exchange_accounts(ctx)
    offer = exchange_offer(ctx.conn, store, document_id)
    if offer is None or not offer.can_create:
        raise RuleError(E.EXCHANGE_NO_ACCOUNT_OFFER, "no exchange export waiting for an account")
    from ..accounts import create_account, set_account_ownership  # accounts imports statements

    account = create_account(
        ctx,
        AccountCreate(
            label=body.label,
            bank=offer.provider,
            opening_balance="0.00",
            opening_balance_on=_today(ctx),
            kind=AccountKind.EXCHANGE,
            purpose=AccountPurpose.PRIVATE,
            provider=offer.provider,
        ),
        iban_key=b"",  # an exchange has no IBAN and no number to protect
    )
    if body.shares:
        set_account_ownership(ctx, account.id, SetOwnershipBody(shares=body.shares))
    upload = import_stored_export(ctx, store, document_id, account.id)
    return ExchangeAccountCreated(account=account, upload=upload)


def _today(ctx: CommandContext) -> date:
    return ctx.now.astimezone(LOCAL_TIME_ZONE).date()


def import_onto_only_exchange(
    ctx: CommandContext, store: BlobStore, document_id: UUID
) -> ExchangeUpload | None:
    """D429: an export just stopped under Dokumente is read at once onto the one account of its
    exchange (the provider is the only check the account page makes too). None when the file is
    no importable export or its exchange has no account or several (the offer then waits on
    the document page). A refusal raises; the caller rolls back to its savepoint."""
    offer = exchange_offer(ctx.conn, store, document_id)
    if offer is None or offer.suggested_account_id is None:
        return None
    return import_stored_export(ctx, store, document_id, offer.suggested_account_id)
