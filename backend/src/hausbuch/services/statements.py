"""Statement imports, transactions and possible duplicates (docs/phases/phase-2.md §7, D21, D22).

Import flow (§7.2), one transaction per upload, under the account row's lock:

    parse -> check the file is this account's -> store the original (upload_document)
    -> hash every line -> insert the new transactions (known hashes are skipped and counted)
    -> possible_duplicate rows for likely cross-format duplicates
    -> declared balances from the file (camt) or none until POST /imports/{id}/balances (CSV)
    -> reconcile -> status + statement.imported and statement.reconciled / .unreconciled
    -> re-check the account's other imports, whose stored window the new lines may change.

A reconciliation sums the *stored* window (D21), so every write that changes what is stored
or which lines count (a new import, a merged duplicate, a moved anchor) re-checks the
account's imports and records each changed result as a new event. The account row is locked
first by every one of these writes, so their sums never interleave.

Privacy: the counterparty IBAN is stored masked + keyed HMAC only. `transaction.raw` never
holds a plaintext IBAN: the parsers leave the IBAN columns out and `_scrub` masks anything
else that parses as one. Messages and events never quote a name, purpose or IBAN.

Matching starts in `_on_reconciled`, the one place an import becomes reconciled: it queues
`match_import` in the same transaction (phase 2 step 4). A possible duplicate decided
kept_both queues `match_transaction` for the later line, which waited for the decision.
"""

import hmac
import logging
import threading
from collections import OrderedDict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import JsonValue
from sqlalchemy import (
    ColumnElement,
    Connection,
    Row,
    Select,
    exists,
    func,
    insert,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.dialects.postgresql import insert as pg_insert

from hausbuch import i18n
from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import allocation as allocation_table
from hausbuch.db.tables import document as document_table
from hausbuch.db.tables import document_file as file_table
from hausbuch.db.tables import event as event_table
from hausbuch.db.tables import possible_duplicate as duplicate_table
from hausbuch.db.tables import proposal as proposal_table
from hausbuch.db.tables import statement_import as import_table
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.jobs import enqueue
from hausbuch.rules import statements as rules
from hausbuch.rules.errors import RuleError
from hausbuch.rules.iban import mask_ibans_in_text
from hausbuch.schemas.api import InboxItem, InboxItemKind
from hausbuch.schemas.bank import (
    DeclareBalanceBody,
    LineForHash,
    ParsedStatement,
    PossibleDuplicate,
    ReconcileStatus,
    StatementFileCandidate,
    StatementFileImport,
    StatementFileOffer,
    StatementFormat,
    StatementImport,
    StatementLine,
    StatementNewAccount,
    StatementRefusal,
    StoredLine,
    Transaction,
    TransactionAllocationStatus,
)
from hausbuch.schemas.bank_sync import SyncPreview
from hausbuch.schemas.common import TAX_YEAR_MIN
from hausbuch.schemas.document import DocumentTyping
from hausbuch.schemas.enums import (
    BANK_ACCOUNT_KINDS,
    AccountKind,
    AllocationStatus,
    BalanceSource,
    DocumentSource,
    DocumentType,
    DuplicateStatus,
    EntityType,
    ExtractionKind,
    ImportStatus,
    ProposalStatus,
)
from hausbuch.schemas.events import (
    EventType,
    StatementBalanceChecked,
    StatementDuplicateResolved,
    StatementImported,
    Updated,
)
from hausbuch.storage import BlobStore

from .bank import BANK_EXPORT_FORMATS, parse_statement
from .context import CommandContext
from .documents import (
    document_media_type,
    get_document,
    read_original,
    type_document,
    upload_document,
)
from .errors import ConflictError, NotFoundError
from .events import append_event, diff_changes
from .iban import ProtectedIban, protect_iban, protect_ref
from .lookup import require_row

POSSIBLE_DUPLICATE = "possible_duplicate"  # NotFoundError entity type: it has no events

logger = logging.getLogger("hausbuch.services.statements")

# A followed file (one imported by itself after another, never the one a person chose) that
# failed for a reason other than a rule (its original unreadable, the document gone): it keeps
# its offer, and only this file is rolled back (review, 15 Nov 2026).
STATEMENT_FOLLOW_UNREADABLE = "statement.follow_unreadable"

# Codes that come from the file itself (D34): no anchor or declaration can clear them.
_FILE_ERRORS = frozenset({rules.REPORT_UNBALANCED, rules.CHAIN_BREAK})
_BERLIN = ZoneInfo("Europe/Berlin")
# Stored, not served: the AI call and (phase 10 §7.50 3, D650) the stated period end, which
# only coverage reads (services.health).
_NOT_SERVED = frozenset({"ai_call_id", "period_end"})
_IMPORT_COLUMNS = [c for c in import_table.c if c.name not in _NOT_SERVED]
# Computed on read (transaction_select), not columns of the transaction table.
# returned_with (D162 amended (7)) is filled by list_transactions from the transfer links.
_COMPUTED_TRANSACTION_FIELDS = frozenset(
    {
        "allocation_status",
        "allocation_categories",
        "returned_with",
        "payee_name",
        "payee_name_source",
    }
)
_TRANSACTION_COLUMNS = [
    transaction_table.c[name]
    for name in Transaction.model_fields
    if name != "line_hash" and name not in _COMPUTED_TRANSACTION_FIELDS
] + [transaction_table.c.line_hash]


# --- Import ----------------------------------------------------------------------------


def import_statement(
    ctx: CommandContext,
    store: BlobStore,
    account_id: UUID,
    data: bytes,
    *,
    media_type: str,
    iban_key: bytes,
    original_filename: str | None = None,
) -> StatementImport:
    """Import one statement file into the account. The same bytes imported again return the
    existing import and write nothing (the document is deduplicated on its bytes, D9); a
    different file overlapping stored lines adds only the lines not stored yet (D22).

    Refused before anything is written (RuleError): an unreadable file (statement.* parser
    codes), another account's statement (statement.account_mismatch: the file's own IBAN
    routes it, phase 6 D164), a file without booked lines. A camt file whose reports do not
    sum or chain (D34) is stored, unreconciled. Since phase 6 step 1 a private account
    imports like the rental one (D156: the owner-account guard is gone)."""
    account = require_row(ctx.conn, account_table, EntityType.ACCOUNT, account_id, for_update=True)
    outcome = parse_statement(data, media_type)
    statement = outcome.statement
    _route(ctx.conn, account, statement, iban_key)
    if not statement.lines:
        raise RuleError(rules.EMPTY, "the file holds no booked line")

    document = upload_document(
        ctx,
        store,
        data,
        media_type=media_type,
        source=DocumentSource.UPLOAD,
        original_filename=original_filename,
        detect_depot_kind=True,
    )
    # A card or depot statement uploaded through Dokumente first failed its read with
    # proposal.bank_file_not_read; on its account now, that „couldn't read this“ card is
    # stale, whether or not the document was typed by hand meanwhile, and also when this is
    # the same file again (a read queued before the first import may have failed after it).
    from .proposals import supersede_bank_file_refusals  # proposals imports matching

    supersede_bank_file_refusals(ctx, document.id)
    existing = ctx.conn.execute(
        select(*_IMPORT_COLUMNS).where(
            import_table.c.account_id == account_id, import_table.c.document_id == document.id
        )
    ).one_or_none()
    if existing is not None:
        return _to_import(existing)
    numbered = _set_ref(ctx, account, statement.account_ref, iban_key)

    dates = [line.booking_date for line in statement.lines]
    first, last = min(dates), max(dates)
    if document.typing is None:
        # Typed only when untyped: a person's own typing of the same file is left alone.
        type_document(
            ctx,
            document.id,
            DocumentTyping(
                type=DocumentType.STATEMENT,
                document_date=last,
                tax_year=last.year if last.year >= TAX_YEAR_MIN else None,
            ),
        )

    ibans = [_protect(line.counterparty_iban, iban_key) for line in statement.lines]
    hashes = _line_hashes(account_id, statement, iban_key)
    overlap = overlap_with_other_format(ctx.conn, account_id, statement, hashes, first, last)
    covered = overlap.covered
    from_file = statement.closing_balance is not None
    imported = ctx.conn.execute(
        insert(import_table)
        .values(
            workspace_id=ctx.workspace_id,
            account_id=account_id,
            document_id=document.id,
            format=statement.format.value,
            lines_total=len(statement.lines),
            first_booking_on=first,
            last_booking_on=last,
            declared_opening=statement.opening_balance if from_file else None,
            declared_closing=statement.closing_balance,
            balance_source=(BalanceSource.FILE if from_file else BalanceSource.NONE).value,
            status=ImportStatus.IMPORTED.value,
            period_end=statement.period_end,
            created_at=ctx.now,
            updated_at=ctx.now,
        )
        .returning(import_table.c.id)
    ).scalar_one()

    rows = [
        _transaction_values(ctx, account_id, imported, line, iban, line_hash)
        for index, (line, iban, line_hash) in enumerate(
            zip(statement.lines, ibans, hashes, strict=True)
        )
        if index not in covered  # D433: the account holds it from another format already
    ]
    inserted = (
        ctx.conn.execute(
            pg_insert(transaction_table)
            .values(rows)
            .on_conflict_do_nothing(index_elements=["workspace_id", "account_id", "line_hash"])
            .returning(transaction_table.c.id, transaction_table.c.line_hash)
        ).all()
        if rows
        else []
    )
    id_by_hash = {row.line_hash.hex(): row.id for row in inserted}
    new_ids = [id_by_hash[h] for h in dict.fromkeys(hashes) if h in id_by_hash]
    _record_duplicates(ctx, account_id, first, last, new_ids)
    if covered:
        # Phase 6 §19 (b″), D436, D438: the skipped lines' IBANs to the lines that cover them,
        # and the waiting ones among those re-checked. iban_carry imports this module.
        from .iban_carry import carry_skipped, rematch_carried

        carry = carry_skipped(ctx, imported, statement, ibans, overlap)
        rematch_carried(ctx, account_id, carry.carried)
        if carry.carried or carry.not_carried:
            logger.info(
                "statement ibans carried",
                extra={
                    "fields": {
                        "import_id": str(imported),
                        "ibans_carried": len(carry.carried),
                        "ibans_not_carried": carry.not_carried,
                    }
                },
            )

    row = ctx.conn.execute(
        update(import_table)
        .where(import_table.c.id == imported)
        .values(lines_new=len(new_ids), lines_skipped=len(statement.lines) - len(new_ids))
        .returning(*_IMPORT_COLUMNS)
    ).one()
    append_event(
        ctx,
        EventType.STATEMENT_IMPORTED,
        imported,
        StatementImported(
            account_id=account_id,
            document_id=document.id,
            format=statement.format,
            lines_total=row.lines_total,
            lines_new=row.lines_new,
            lines_skipped=row.lines_skipped,
            first_booking_on=first,
            last_booking_on=last,
            transaction_ids=new_ids,
            stated_closing=statement.stated_balance,
            stated_closing_on=statement.stated_balance_on,
            card_last4=statement.card_last4,
            payment_iban_masked=_masked(statement.payment_iban, iban_key),
            account_iban_masked=(
                _masked(statement.account_iban, iban_key)
                if statement.format is StatementFormat.DEPOT_PDF
                else None
            ),
        ),
        effective_date=last,
    )
    checked = _check(ctx, account, row, announce=True, file_error=outcome.balance_error)
    recheck_account(ctx, account_id, skip=imported)
    if numbered:
        # The account has its number now (14 Nov 2026): the other statements of it waiting
        # under Dokumente follow, and a depot's waiting readings are rebuilt with it.
        account_numbered(ctx, store, account_id, iban_key=iban_key)
        # The follow imported the account's earlier files and re-checked this one, so its
        # status is read again rather than returned as it was before (review, 15 Nov 2026).
        checked = get_import(ctx.conn, imported) or checked
    if account.kind == AccountKind.DEPOT.value:
        # D162 amended 15 Nov 2026: a depot's cash lines carry no IBAN, so the bank debits
        # naming the depot book and link them (follow-accounts and „Auf Konto importieren“
        # import through here too). Only a reconciled import's lines are legs.
        from .depot import book_statement_trades  # it imports the asset services
        from .transfers import relink  # transfers imports the statement services

        relink(ctx, account_id)
        # D292 (1): its trade lines already confirmed (a statement imported again after its
        # lines were booked) become their movements; a new line's turn comes when its match
        # confirms it (services.allocations).
        book_statement_trades(ctx, account_ids=[account_id])
    return checked.model_copy(
        update={
            "stated_closing": statement.stated_balance,
            "stated_closing_on": statement.stated_balance_on,
        }
    )


def import_stored_statement(
    ctx: CommandContext,
    store: BlobStore,
    document_id: UUID,
    account_id: UUID,
    *,
    iban_key: bytes,
) -> StatementImport:
    """POST /documents/{id}/import-statement, „Auf Konto importieren“ (phase 6 D176 (3),
    step 4): a file already stored as a document (a card or depot statement uploaded through
    Dokumente, whose read failed with proposal.bank_file_not_read) imported onto the account
    from its stored original, with no second upload. The same import as an upload on the
    account's page: the bytes are the document's (verified against its SHA-256), so
    upload_document finds this document again (D9), and every check of import_statement
    applies (routing, reconciliation, the stale „couldn't read this“ card superseded). Called
    again for the same account it returns the existing import and writes nothing new;
    another account's statement is refused with statement.account_mismatch."""
    document = get_document(ctx.conn, document_id)
    if document is None:
        raise NotFoundError(EntityType.DOCUMENT, document_id)
    media_type = document_media_type(ctx.conn, document_id)
    assert media_type is not None  # every document has its file row
    data = read_original(ctx.conn, store, document_id)
    return import_statement(
        ctx,
        store,
        account_id,
        data,
        media_type=media_type,
        iban_key=iban_key,
        original_filename=document.original_filename,
    )


def document_statement_imports(conn: Connection, document_id: UUID) -> list[StatementFileImport]:
    """The imports this document is the original of, with their account's name; oldest
    first."""
    i = import_table.c
    rows = conn.execute(
        select(i.id, i.account_id, i.status, account_table.c.label)
        .join(account_table, account_table.c.id == i.account_id)
        .where(i.document_id == document_id)
        .order_by(i.created_at, i.id)
    ).all()
    return [
        StatementFileImport(
            import_id=r.id,
            account_id=r.account_id,
            account_label=r.label,
            status=ImportStatus(r.status),
        )
        for r in rows
    ]


_OFFER_KINDS = {
    StatementFormat.CARD_PDF: AccountKind.CREDIT_CARD,
    StatementFormat.DEPOT_PDF: AccountKind.DEPOT,
}
# „Konto anlegen und einlesen“: what each format says about its account, as suggestions the
# person edits (label, bank, provider). A camt file names no bank by its format.
_NEW_ACCOUNT_WORDS: dict[StatementFormat, tuple[str, str | None, str | None]] = {
    StatementFormat.CAMT: ("Girokonto", None, None),
    StatementFormat.CSV_CAMT: ("Girokonto Sparkasse", "Sparkasse", "Sparkasse"),
    StatementFormat.DKB_CSV: ("Girokonto DKB", "DKB", "DKB"),
    StatementFormat.DKB_PDF: ("Girokonto DKB", "DKB", "DKB"),
    # The card statement names no issuer the reader keeps, so the person types the bank: an
    # institution's name is never guessed (13 Nov 2026).
    StatementFormat.CARD_PDF: ("Kreditkarte", None, None),
    StatementFormat.DEPOT_PDF: ("quirion Depot", "quirion", "quirion"),
}


# A stored original never changes (content-addressed, principle 6), so its reading as a
# statement file is kept in process, per workspace and SHA-256 (phase 6 §19, 7 Dec 2026): a
# PDF costs about 0.2 s of CPU to read, and the document page and the Zu prüfen card read it
# on every load while the offer stands. The reading or the refusal's code; an original the
# store cannot give back is not kept. The least recently used is dropped first.
_READINGS_MAX = 32
_readings: OrderedDict[tuple[UUID, bytes, str], ParsedStatement | str] = OrderedDict()
_readings_lock = threading.Lock()


def stored_statement_reading(
    conn: Connection, store: BlobStore, document_id: UUID
) -> ParsedStatement | str | None:
    """The stored original read as a statement file (services.bank.parse_statement): the
    statement, or the RuleError code the import would refuse it with; None when the document
    or its original cannot be read. Read once per workspace and file (_readings)."""
    d, f = document_table.c, file_table.c
    row = conn.execute(
        select(d.workspace_id, d.file_sha256, f.media_type)
        .join(file_table, (f.workspace_id == d.workspace_id) & (f.sha256 == d.file_sha256))
        .where(d.id == document_id)
    ).one_or_none()
    if row is None:
        return None
    key = (row.workspace_id, bytes(row.file_sha256), row.media_type)
    with _readings_lock:
        if key in _readings:
            _readings.move_to_end(key)
            return _readings[key]
    try:
        data = read_original(conn, store, document_id)
    except Exception:  # noqa: BLE001 - an offer is never worth an unreachable document page
        return None
    reading: ParsedStatement | str
    try:
        reading = parse_statement(data, row.media_type).statement
    except RuleError as refused:
        reading = refused.code
    except Exception:  # noqa: BLE001 - a file the parsers cannot take is no offer either
        return None
    with _readings_lock:
        _readings[key] = reading
        _readings.move_to_end(key)
        while len(_readings) > _READINGS_MAX:
            _readings.popitem(last=False)
    return reading


def _waits_for_an_import(
    conn: Connection, document_id: UUID, without_bookings: bool | None
) -> bool:
    """A document stored through Dokumente whose read failed with proposal.bank_file_not_read
    (still failed, not superseded) or, since §19 (D434), a statement whose AI reading gave no
    bookings (statement_without_bookings; `without_bookings` when the caller knows it
    already), and that no import holds yet."""
    from .proposals import PROPOSAL_BANK_FILE_NOT_READ  # proposals imports matching

    p = proposal_table.c
    refused = exists().where(
        p.document_id == document_id,
        p.status == ProposalStatus.FAILED.value,
        p.error_code == PROPOSAL_BANK_FILE_NOT_READ,
    )
    imported = exists().where(import_table.c.document_id == document_id)
    if conn.execute(select(refused & ~imported)).scalar_one():
        return True
    if without_bookings is None:
        return statement_without_bookings(conn, document_id)
    return without_bookings


def refused_statement_file(
    conn: Connection,
    store: BlobStore,
    document_id: UUID,
    *,
    without_bookings: bool | None = None,
) -> ParsedStatement | None:
    """The statement a document stored through Dokumente holds, for „Auf Konto importieren“
    and „Konto anlegen und einlesen“: only for a document waiting for an import
    (_waits_for_an_import), so only such a document's original is read and parsed here. None
    for any other document, for a file the import would refuse and for an original the store
    cannot give back (the import itself then reports the reason)."""
    if not _waits_for_an_import(conn, document_id, without_bookings):
        return None
    reading = stored_statement_reading(conn, store, document_id)
    return reading if isinstance(reading, ParsedStatement) else None


def refused_statement_error(
    conn: Connection,
    store: BlobStore,
    document_id: UUID,
    *,
    without_bookings: bool | None = None,
) -> str | None:
    """Phase 6 §19 (D431 amended): the code the import refuses a waiting document's file with
    (statement.pdf_unbalanced for a DKB PDF that disagrees with its own balances), so its page
    and its Zu prüfen card say why no „Auf Konto importieren“ is offered. None otherwise."""
    if not _waits_for_an_import(conn, document_id, without_bookings):
        return None
    reading = stored_statement_reading(conn, store, document_id)
    return reading if isinstance(reading, str) else None


def statement_file_kind(statement: ParsedStatement) -> AccountKind | None:
    """The kind of account a statement file goes onto: a bank's export onto a bank account
    (a new one is a Girokonto), a card statement onto a card, a depot's onto a depot."""
    if statement.format in BANK_EXPORT_FORMATS:
        return AccountKind.BANK_CURRENT
    return _OFFER_KINDS.get(statement.format)


def statement_file_identity(statement: ParsedStatement, key: bytes) -> ProtectedIban | None:
    """The file's own account identifier, masked + HMAC'd: a bank export's account IBAN, a
    card's number (the first issuer's customer number, Consors Finanz's Kontonummer) or a
    depot's account number (D164). None when the file names none that can be protected."""
    try:
        if statement.format in BANK_EXPORT_FORMATS:
            return protect_iban(statement.account_iban, key) if statement.account_iban else None
        if statement.account_ref is None:
            return None
        ref = protect_ref(statement.account_ref, key)
    except RuleError:
        return None
    return ProtectedIban(masked=ref.masked, hmac=ref.hmac)


def statement_file_anchor(statement: ParsedStatement) -> tuple[Decimal, date, bool]:
    """The anchor an account created from a statement file starts with („Konto anlegen und
    einlesen“): the file's own opening balance, else 0,00 for a CSV, which states none; dated
    the day before the file's first booking; and whether the file printed it. The file must
    hold at least one booked line."""
    first = min(line.booking_date for line in statement.lines)
    printed = statement.opening_balance is not None
    opening = statement.opening_balance if printed else Decimal("0.00")
    return opening, first - timedelta(days=1), printed


def statement_file_held(conn: Connection, statement: ParsedStatement, digest: bytes) -> bool:
    """Whether any account of the workspace already holds the file's IBAN or number."""
    a = account_table.c
    column = a.iban_hmac if statement.format in BANK_EXPORT_FORMATS else a.external_ref_hmac
    return conn.execute(select(a.id).where(column == digest)).first() is not None


def statement_offer(
    conn: Connection,
    store: BlobStore,
    document_id: UUID,
    *,
    iban_key: bytes,
    without_bookings: bool | None = None,
) -> StatementFileOffer | None:
    """For „Auf Konto importieren“ (phase 6 D176 (3), step 4): the accounts a statement file
    stored as a document can be imported onto (refused_statement_file says which documents).

    A card or depot statement: the file's printed number (the card's customer or account
    number, the depot's account number) decides: an account of the kind whose stored number
    is it is the suggestion; an account with another number is left out (the import would
    refuse it); one
    without a number may take it (its first statement sets the number) and is the suggestion
    when it is the only candidate. A bank's export (camt, Sparkasse CSV, DKB CSV; 13 Nov 2026):
    the bank account whose IBAN is the file's own, pre-selected; no other (the import would
    refuse it). `new_account` (13 Nov 2026) whenever no account holds the file's IBAN or
    number and the file holds a booked line: „Konto anlegen und einlesen“, with the starting
    balance the account gets (statement_file_anchor). None when the file is no longer one of
    these statements."""
    statement = refused_statement_file(conn, store, document_id, without_bookings=without_bookings)
    if statement is None:
        return None
    kind = statement_file_kind(statement)
    if kind is None:
        return None
    identity = statement_file_identity(statement, iban_key)
    a = account_table.c
    if statement.format in BANK_EXPORT_FORMATS:
        rows = conn.execute(
            select(a.id, a.label, a.bank, a.kind, a.external_ref_masked, a.iban_hmac)
            .where(a.kind.in_([k.value for k in BANK_ACCOUNT_KINDS]))
            .order_by(a.label, a.id)
        ).all()
        if identity is None:
            # A file naming no IBAN of its own is taken by any bank account (_route).
            candidates = list(rows)
        else:
            candidates = [
                r
                for r in rows
                if r.iban_hmac is not None and hmac.compare_digest(r.iban_hmac, identity.hmac)
            ]
        matched = bool(candidates)
        if len(candidates) == 1:
            kind = AccountKind(candidates[0].kind)
    else:
        if statement.account_ref is None or identity is None:
            return None
        rows = conn.execute(
            select(a.id, a.label, a.bank, a.external_ref_masked, a.external_ref_hmac)
            .where(a.kind == kind.value)
            .order_by(a.label, a.id)
        ).all()
        matching = [
            r
            for r in rows
            if r.external_ref_hmac is not None
            and hmac.compare_digest(r.external_ref_hmac, identity.hmac)
        ]
        held_elsewhere = not matching and statement_file_held(conn, statement, identity.hmac)
        unnumbered = [] if held_elsewhere else [r for r in rows if r.external_ref_hmac is None]
        candidates = matching or unnumbered
        matched = bool(matching)
    suggested = candidates[0].id if len(candidates) == 1 else None
    new_account = None
    if (
        identity is not None
        and statement.lines  # an empty export would only be refused (statement.empty)
        and not matched
        and not statement_file_held(conn, statement, identity.hmac)
    ):
        label, bank, provider = _NEW_ACCOUNT_WORDS[statement.format]
        bank_file = statement.format in BANK_EXPORT_FORMATS
        siblings = same_account_files(conn, store, statement, identity, iban_key=iban_key)
        opening, opening_on, from_file = statement_file_anchor(
            earliest_statement(siblings) or statement
        )
        new_account = StatementNewAccount(
            kind=statement_file_kind(statement) or kind,
            label=label,
            bank=bank,
            provider=provider,
            iban_masked=identity.masked if bank_file else None,
            external_ref_masked=None if bank_file else identity.masked,
            opening_balance=opening,
            opening_balance_on=opening_on,
            opening_from_file=from_file,
            other_statements=sum(1 for doc, _ in siblings if doc != document_id),
        )
    return StatementFileOffer(
        format=statement.format,
        account_kind=kind,
        candidates=[
            StatementFileCandidate(
                account_id=r.id,
                label=r.label,
                bank=r.bank,
                external_ref_masked=r.external_ref_masked,
            )
            for r in candidates
        ],
        suggested_account_id=suggested,
        new_account=new_account,
    )


# --- Statements follow their account (phase 6, 14 Nov 2026) ---------------------------------
#
# D165 (a) and D176 (3) amended (Luis: "when importing all the documents for a depot (or another
# account in general) the app should recognize that they're all for the same account and when
# you create the account they are all assigned directly to it"). A statement file waiting under
# Dokumente (its read refused with proposal.bank_file_not_read, no import yet) goes onto the one
# account whose stored IBAN (a bank's export) or number (a card's or depot's statement) is the
# one it prints, the same test that pre-selects that account in statement_offer: when the
# account is created from one of them, when it gets its number from its first statement, when
# it is created by hand with it, and when the file is uploaded after the account exists. Read
# by code only; these files never reach the model.


@dataclass
class FollowedStatements:
    """What import_waiting_statements did: the imports it wrote, in statement order, and the
    files whose import refused (each keeps its offer)."""

    imported: list[StatementImport] = field(default_factory=list)
    refused: list[StatementRefusal] = field(default_factory=list)


def waiting_statement_documents(conn: Connection) -> list[UUID]:
    """The documents stored through Dokumente whose read was refused as a statement file
    (proposal.bank_file_not_read, still failed) and that no import holds yet; oldest first."""
    from .proposals import PROPOSAL_BANK_FILE_NOT_READ  # proposals imports matching

    p = proposal_table.c
    d = document_table.c
    refused = select(p.document_id).where(
        p.status == ProposalStatus.FAILED.value, p.error_code == PROPOSAL_BANK_FILE_NOT_READ
    )
    return list(
        conn.execute(
            select(d.id)
            .where(d.id.in_(refused), ~exists().where(import_table.c.document_id == d.id))
            .order_by(d.created_at, d.id)
        ).scalars()
    )


def _statement_order(statement: ParsedStatement) -> tuple[date, date]:
    """A statement's place in its account's chain: its first booking, then its last (D21's
    reconciliation chains by date). A file without lines sorts last."""
    dates = [line.booking_date for line in statement.lines]
    return (min(dates), max(dates)) if dates else (date.max, date.max)


def _waiting_files(
    conn: Connection, store: BlobStore, key: bytes
) -> list[tuple[UUID, ParsedStatement, ProtectedIban]]:
    """Every waiting statement file that names its account (a kind and an IBAN or number),
    in statement order, then upload order (sorted() is stable)."""
    files = []
    for document_id in waiting_statement_documents(conn):
        statement = refused_statement_file(conn, store, document_id)
        if statement is None or statement_file_kind(statement) is None:
            continue
        identity = statement_file_identity(statement, key)
        if identity is not None:
            files.append((document_id, statement, identity))
    return sorted(files, key=lambda f: _statement_order(f[1]))


def _same_family(a: ParsedStatement, b: ParsedStatement) -> bool:
    """Both files go onto the same kind of account: any bank export onto a bank account (by
    its IBAN), a card's onto a card, a depot's onto a depot (by the printed number)."""
    if a.format in BANK_EXPORT_FORMATS or b.format in BANK_EXPORT_FORMATS:
        return a.format in BANK_EXPORT_FORMATS and b.format in BANK_EXPORT_FORMATS
    return statement_file_kind(a) is statement_file_kind(b)


def same_account_files(
    conn: Connection,
    store: BlobStore,
    statement: ParsedStatement,
    identity: ProtectedIban,
    *,
    iban_key: bytes,
) -> list[tuple[UUID, ParsedStatement]]:
    """The waiting statement files of the same account as this one (the same kind of account
    and the same printed IBAN or number), this one's document included while it waits, in
    statement order."""
    return [
        (document_id, other)
        for document_id, other, theirs in _waiting_files(conn, store, iban_key)
        if _same_family(statement, other) and hmac.compare_digest(theirs.hmac, identity.hmac)
    ]


def earliest_statement(files: Sequence[tuple[UUID, ParsedStatement]]) -> ParsedStatement | None:
    """The first file of the chain that holds a booked line: its opening is the account's
    anchor when the account is created from these files (statement_file_anchor)."""
    return next((statement for _, statement in files if statement.lines), None)


def _holds(account: Row, statement: ParsedStatement, identity: ProtectedIban) -> bool:
    """Whether the account is the file's: of the kind the file imports onto, with the stored
    IBAN (a bank's export) or number (a card's or depot's statement) the file prints."""
    if statement.format in BANK_EXPORT_FORMATS:
        stored = account.iban_hmac
        fits = account.kind in {k.value for k in BANK_ACCOUNT_KINDS}
    else:
        kind = statement_file_kind(statement)
        stored = account.external_ref_hmac
        fits = kind is not None and account.kind == kind.value
    return fits and stored is not None and hmac.compare_digest(stored, identity.hmac)


def _import_or_refusal(
    ctx: CommandContext, store: BlobStore, document_id: UUID, account_id: UUID, key: bytes
) -> StatementImport | StatementRefusal:
    """One waiting file imported under a savepoint: a refusal rolls back this file only (the
    import writes nothing before its checks pass) and is returned with its code. Any other
    failure of this followed file (its original unreadable, the document gone) is a refusal of
    this file too, `statement.follow_unreadable`, logged by its exception class only: a file
    that merely followed never rolls back the account or the file a person chose."""
    try:
        with ctx.conn.begin_nested():
            return import_stored_statement(ctx, store, document_id, account_id, iban_key=key)
    except (RuleError, ConflictError) as exc:
        code = exc.code if isinstance(exc, RuleError) else "statement.conflict"
        return StatementRefusal(document_id=document_id, code=code)
    except Exception as exc:  # noqa: BLE001 - this file keeps its offer; see the docstring
        logger.warning(
            "followed statement not imported",
            extra={"fields": {"document_id": str(document_id), "exc_type": type(exc).__name__}},
        )
        return StatementRefusal(document_id=document_id, code=STATEMENT_FOLLOW_UNREADABLE)


def import_files(
    ctx: CommandContext,
    store: BlobStore,
    account_id: UUID,
    document_ids: Sequence[UUID],
    *,
    iban_key: bytes,
) -> FollowedStatements:
    """These waiting files imported onto the account, in the order given, each under its own
    savepoint, so one refusal never blocks the others."""
    result = FollowedStatements()
    for document_id in document_ids:
        outcome = _import_or_refusal(ctx, store, document_id, account_id, iban_key)
        if isinstance(outcome, StatementRefusal):
            result.refused.append(outcome)
        else:
            result.imported.append(outcome)
    return result


def import_waiting_statements(
    ctx: CommandContext, store: BlobStore, account_id: UUID, *, iban_key: bytes
) -> FollowedStatements:
    """Every statement file waiting under Dokumente that prints this account's IBAN or number
    imported onto it, in statement order (its first booking, then its last), so D21's
    reconciliation chains and a gap names its missing statement (D176 (3) amended 13 Nov 2026).
    A file whose import refuses keeps its offer; nothing for an account without an IBAN or
    number. Under the account row's lock."""
    account = _lock_account(ctx, account_id)
    if account.iban_hmac is None and account.external_ref_hmac is None:
        return FollowedStatements()
    files = [
        document_id
        for document_id, statement, identity in _waiting_files(ctx.conn, store, iban_key)
        if _holds(account, statement, identity)
    ]
    return import_files(ctx, store, account_id, files, iban_key=iban_key)


def import_onto_holding_account(
    ctx: CommandContext, store: BlobStore, document_id: UUID, *, iban_key: bytes
) -> StatementImport | None:
    """A statement file just uploaded through Dokumente (its read refused as a statement
    file): imported at once onto the one account that already holds the IBAN or number it
    prints, as „Auf Konto importieren“ would. None when no account holds it (or, since an
    IBAN and a number are unique per workspace, impossibly several) or the file names none;
    the offer then waits on the document page. A refusal raises; the caller decides what it
    rolls back."""
    statement = refused_statement_file(ctx.conn, store, document_id)
    if statement is None or statement_file_kind(statement) is None:
        return None
    identity = statement_file_identity(statement, iban_key)
    if identity is None:
        return None
    a = account_table.c
    rows = ctx.conn.execute(
        select(a.id, a.kind, a.iban_hmac, a.external_ref_hmac).order_by(a.id)
    ).all()
    holders = [r.id for r in rows if _holds(r, statement, identity)]
    if len(holders) != 1:
        return None
    return import_stored_statement(ctx, store, document_id, holders[0], iban_key=iban_key)


def account_numbered(
    ctx: CommandContext, store: BlobStore, account_id: UUID, *, iban_key: bytes
) -> FollowedStatements:
    """An account got its IBAN or number (created with it, or its first statement set it):
    its waiting statements follow (import_waiting_statements) and, for a depot, the waiting
    readings of the depot's documents are rebuilt, so it is among their accounts and
    pre-selected when they print its number (services.proposals.rebuild_depot_proposals)."""
    followed = import_waiting_statements(ctx, store, account_id, iban_key=iban_key)
    kind = ctx.conn.execute(
        select(account_table.c.kind).where(account_table.c.id == account_id)
    ).scalar_one()
    if kind == AccountKind.DEPOT.value:
        from .proposals import rebuild_depot_proposals  # proposals imports matching

        rebuild_depot_proposals(ctx, store, iban_key=iban_key)
    return followed


@dataclass
class AccountsFollowed:
    """What follow_all_accounts did: statements imported and refused, depot suggestions
    rebuilt."""

    imported: int = 0
    refused: int = 0
    rebuilt: int = 0


def follow_all_accounts(
    ctx: CommandContext, store: BlobStore, *, iban_key: bytes
) -> AccountsFollowed:
    """Once after the deploy of 14 Nov 2026 (`hausbuch follow-accounts`, run by the worker,
    which holds the object store): every account that already has its IBAN or number takes the
    statements waiting for it (import_waiting_statements, oldest account first), and every
    ready depot suggestion is rebuilt (pre-selected depot, Steuerjahr). What a new account or
    a new number does from now on by itself (account_numbered)."""
    from .proposals import rebuild_depot_proposals  # proposals imports matching

    a = account_table.c
    numbered = ctx.conn.execute(
        select(a.id)
        .where((a.iban_hmac.is_not(None)) | (a.external_ref_hmac.is_not(None)))
        .order_by(a.created_at, a.id)
    ).scalars()
    result = AccountsFollowed()
    for account_id in list(numbered):
        followed = import_waiting_statements(ctx, store, account_id, iban_key=iban_key)
        result.imported += len(followed.imported)
        result.refused += len(followed.refused)
    result.rebuilt = rebuild_depot_proposals(ctx, store, iban_key=iban_key)
    return result


def declare_balances(
    ctx: CommandContext, import_id: UUID, body: DeclareBalanceBody
) -> StatementImport:
    """The closing (and optionally opening) balance Luis reads in online banking, for an
    import whose file states none (CSV). May be declared again to correct a typo; each
    declaration records statement.reconciled or .unreconciled."""
    return _declare(ctx, import_id, body.closing_balance, body.opening_balance, BalanceSource.USER)


def declare_bank_balance(
    ctx: CommandContext, import_id: UUID, closing_balance: Decimal
) -> StatementImport:
    """Phase 5 D117: a FinTS sync's import whose camt states no closing balance is reconciled
    against HKSAL's booked balance, read in the same dialog (balance_source bank). The sibling
    of declare_balances; the bank states no opening balance."""
    return _declare(ctx, import_id, closing_balance, None, BalanceSource.BANK)


def _declare(
    ctx: CommandContext,
    import_id: UUID,
    closing: Decimal,
    opening: Decimal | None,
    source: BalanceSource,
) -> StatementImport:
    current = require_row(ctx.conn, import_table, EntityType.STATEMENT, import_id)
    account = _lock_account(ctx, current.account_id)
    current = require_row(ctx.conn, import_table, EntityType.STATEMENT, import_id, for_update=True)
    if current.balance_source == BalanceSource.FILE.value:
        raise RuleError(rules.BALANCE_FROM_FILE, "the file states its own balances")
    row = ctx.conn.execute(
        update(import_table)
        .where(import_table.c.id == import_id)
        .values(
            declared_closing=closing,
            declared_opening=opening,
            balance_source=source.value,
            # Back to unchecked until _check stores the new result: a reconciled row must
            # never hold a declared balance its computed one does not match (0006 CHECK).
            status=ImportStatus.IMPORTED.value,
            error_code=None,
            updated_at=ctx.now,
        )
        .returning(*_IMPORT_COLUMNS)
    ).one()
    # Compared with the row as it was before this declaration, not the reset one: an
    # identical declaration (a double click, a retry) must not count as becoming reconciled.
    return _check(ctx, account, row, announce=True, before=current)


# --- Preview (phase 5 D127) --------------------------------------------------------------


def preview_import(
    conn: Connection,
    account_id: UUID,
    data: bytes,
    *,
    iban_key: bytes,
    media_type: str = "application/zip",
) -> SyncPreview:
    """What import_statement would do with these bytes, without writing anything (D127): the
    same parser, the same account check, the same line hash over the same fields, compared
    with the account's stored hashes. A FinTS sync stores its ZIP (and imports it) only when
    lines_new > 0. Raises the same RuleErrors import_statement raises before its first
    write (unreadable file, another account's statement, no booked line)."""
    account = require_row(conn, account_table, EntityType.ACCOUNT, account_id)
    statement = parse_statement(data, media_type).statement
    _route(conn, account, statement, iban_key)
    if not statement.lines:
        raise RuleError(rules.EMPTY, "the file holds no booked line")
    positions = _line_hashes(account_id, statement, iban_key)
    hashes = list(dict.fromkeys(positions))
    known = {
        row.line_hash.hex()
        for row in conn.execute(
            select(transaction_table.c.line_hash).where(
                transaction_table.c.account_id == account_id,
                transaction_table.c.line_hash.in_([bytes.fromhex(h) for h in hashes]),
            )
        )
    }
    # Phase 6 §19, D433: the lines the account holds already from another format count as
    # import_statement counts them, so a sync over a period a DKB PDF holds stores nothing.
    dates = [line.booking_date for line in statement.lines]
    covered = overlap_with_other_format(
        conn, account_id, statement, positions, min(dates), max(dates)
    ).covered
    new = {h for i, h in enumerate(positions) if i not in covered and h not in known}
    return SyncPreview(
        lines_total=len(statement.lines),
        lines_new=len(new),
        closing_balance=statement.closing_balance,
        last_booking_on=max(line.booking_date for line in statement.lines),
    )


def _line_hashes(account_id: UUID, statement: ParsedStatement, iban_key: bytes) -> list[str]:
    """The line hashes import_statement stores, from the parsed lines. DKB's Kundenreferenz
    is the counterparty's, not the bank's, so a DKB line hashes by its content and its
    position among identical lines (phase 6 D173 (3), D22's fallback): two different lines
    of one day, amount and customer reference both survive. The reference stays on the line."""
    lines = statement.lines
    own_ref = statement.format is not StatementFormat.DKB_CSV
    ibans = [_protect(line.counterparty_iban, iban_key) for line in lines]
    return rules.line_hashes(
        account_id,
        [
            _for_hash(line, iban, end_to_end=own_ref)
            for line, iban in zip(lines, ibans, strict=True)
        ],
    )


def last_reconciled_closing(conn: Connection, account_id: UUID) -> Decimal | None:
    """Phase 5 D117: the closing balance a sync that brought nothing new compares HKSAL with.
    The account's latest import (by last booking day, then creation) when it is reconciled:
    its declared closing equals the stored window's sum. None when that import is not
    reconciled (it already has its own card in Zu prüfen, so the drift check is skipped)
    or the account has no import with lines (the caller compares with the anchor then)."""
    row = conn.execute(
        select(import_table.c.status, import_table.c.declared_closing)
        .where(
            import_table.c.account_id == account_id,
            import_table.c.last_booking_on.is_not(None),
        )
        .order_by(
            import_table.c.last_booking_on.desc(),
            import_table.c.created_at.desc(),
            import_table.c.id.desc(),
        )
        .limit(1)
    ).one_or_none()
    if row is None or row.status != ImportStatus.RECONCILED.value:
        return None
    return row.declared_closing


def account_has_lines(conn: Connection, account_id: UUID) -> bool:
    return bool(
        conn.execute(
            select(exists().where(transaction_table.c.account_id == account_id))
        ).scalar_one()
    )


def recheck_account(ctx: CommandContext, account_id: UUID, *, skip: UUID | None = None) -> None:
    """Reconcile every import of the account again (after its stored lines, their exclusions
    or its anchor changed). Only imports whose result changed get an event."""
    account = _lock_account(ctx, account_id)
    rows = ctx.conn.execute(
        select(*_IMPORT_COLUMNS)
        .where(import_table.c.account_id == account_id)
        .order_by(import_table.c.first_booking_on, import_table.c.created_at, import_table.c.id)
        .with_for_update()
    ).all()
    for row in rows:
        if row.id != skip:
            _check(ctx, account, row, announce=False)


def _check(
    ctx: CommandContext,
    account: Row,
    row: Row,
    *,
    announce: bool,
    file_error: str | None = None,
    before: Row | None = None,
) -> StatementImport:
    """Reconcile one import against the stored window and store the result. The event is
    written when the result changed, or always when `announce` (a new import or a new
    declaration). Nothing is announced while no closing balance is declared (pending).

    `before`: the row as it was before the caller's own update (declare_balances resets the
    status first); "changed" is judged against it, so the hook fires only on a real change.
    """
    before = before if before is not None else row
    if row.first_booking_on is None:  # no lines (a PDF read in a later step)
        return _to_import(row)
    sums = rules.window_sums(
        _stored_lines(
            ctx.conn,
            row.account_id,
            through=row.last_booking_on,
            last_day_as_of=_fetched_during(row),
        ),
        anchor_on=account.opening_balance_on,
        first_booking_on=row.first_booking_on,
        last_booking_on=row.last_booking_on,
    )
    result = rules.reconcile(
        account.opening_balance,
        sums.stored_before,
        sums.stored_through,
        row.declared_closing,
        row.declared_opening,
        anchor_on=account.opening_balance_on,
        first_booking_on=row.first_booking_on,
    )
    file_error = file_error or (row.error_code if row.error_code in _FILE_ERRORS else None)
    if file_error is not None:
        status, code = ImportStatus.UNRECONCILED, file_error
    elif result.status is ReconcileStatus.PENDING_BALANCE:
        status, code = ImportStatus.IMPORTED, None
    else:
        status, code = ImportStatus(result.status.value), result.error_code

    values = {
        "status": status.value,
        "error_code": code,
        "computed_opening": result.computed_opening,
        "computed_closing": result.computed_closing,
    }
    changed = any(getattr(before, name) != value for name, value in values.items())
    if any(getattr(row, name) != value for name, value in values.items()):
        row = ctx.conn.execute(
            update(import_table)
            .where(import_table.c.id == row.id)
            .values(**values, updated_at=ctx.now)
            .returning(*_IMPORT_COLUMNS)
        ).one()
    if (changed or announce) and status is not ImportStatus.IMPORTED:
        reconciled = status is ImportStatus.RECONCILED
        append_event(
            ctx,
            EventType.STATEMENT_RECONCILED if reconciled else EventType.STATEMENT_UNRECONCILED,
            row.id,
            StatementBalanceChecked(
                declared_opening=row.declared_opening,
                computed_opening=result.computed_opening,
                declared_closing=row.declared_closing,
                computed_closing=result.computed_closing,
                difference=result.difference,
                opening_difference=result.opening_difference,
                balance_source=BalanceSource(row.balance_source),
            ),
        )
    if changed and status is ImportStatus.RECONCILED:
        _on_reconciled(ctx, row.id)
    return _to_import(row)


def _on_reconciled(ctx: CommandContext, import_id: UUID) -> None:
    """The import just became reconciled, so its lines may now be
    matched. `match_import(import_id)` is queued here, in the same transaction, so the
    job commits with the result. Lines of an import that is not reconciled are never
    matched (§3.4); `match_import` must re-check the status itself, since a later import or
    merge can turn a reconciled import unreconciled again.

    It fires once per change of result, not once per import: an import that stays
    reconciled while its computed balances move (an anchor change, a merge) fires again, so
    the job must be idempotent per import (match only lines not yet matched)."""
    enqueue.enqueue_match_import(ctx.conn, workspace_id=ctx.workspace_id, import_id=import_id)


# --- Possible duplicates ---------------------------------------------------------------


def resolve_duplicate(
    ctx: CommandContext, possible_duplicate_id: UUID, status: DuplicateStatus
) -> PossibleDuplicate:
    """kept_both: both lines stay. merged: the later-imported line (other_transaction_id) is
    excluded as a duplicate of the first and leaves every balance, then the account's
    imports are re-checked. Refused: lines on two accounts, a keeper that is itself excluded
    (both copies would leave the balance), an already decided pair."""
    status = DuplicateStatus(status)
    if status is DuplicateStatus.OPEN:
        raise ValueError("decide kept_both or merged")
    pair = require_row(ctx.conn, duplicate_table, POSSIBLE_DUPLICATE, possible_duplicate_id)
    keeper = require_row(ctx.conn, transaction_table, EntityType.TRANSACTION, pair.transaction_id)
    later = require_row(
        ctx.conn, transaction_table, EntityType.TRANSACTION, pair.other_transaction_id
    )
    if keeper.account_id != later.account_id:
        raise RuleError(rules.DUPLICATE_ACCOUNTS_DIFFER, "the two lines are on different accounts")
    _lock_account(ctx, keeper.account_id)
    pair = require_row(
        ctx.conn, duplicate_table, POSSIBLE_DUPLICATE, possible_duplicate_id, for_update=True
    )
    if pair.status != DuplicateStatus.OPEN.value:
        raise ConflictError(f"possible duplicate {possible_duplicate_id} was already decided")

    exclusion = rules.resolve_duplicate(keeper.id, later.id, status)
    if exclusion is not None:
        keeper, later = (
            require_row(ctx.conn, transaction_table, EntityType.TRANSACTION, tid, for_update=True)
            for tid in (keeper.id, later.id)
        )
        if keeper.excluded_as_duplicate_of is not None:
            raise RuleError(
                rules.DUPLICATE_EXCLUDES_BOTH,
                "the line to keep is itself excluded; merging would drop both copies",
            )
        if later.excluded_as_duplicate_of is not None:
            raise ConflictError(f"transaction {later.id} is already excluded as a duplicate")
        from . import depot  # it imports the asset services

        # Phase 6 D292 amended (c): a line that booked a trade is never merged away.
        depot.refuse_unbooking_trade_line(ctx.conn, exclusion.excluded_id)
        ctx.conn.execute(
            update(transaction_table)
            .where(transaction_table.c.id == exclusion.excluded_id)
            .values(excluded_as_duplicate_of=exclusion.excluded_as_duplicate_of)
        )
    row = ctx.conn.execute(
        update(duplicate_table)
        .where(duplicate_table.c.id == possible_duplicate_id)
        .values(status=status.value, decided_at=ctx.now)
        .returning(*duplicate_table.c)
    ).one()
    append_event(
        ctx,
        EventType.STATEMENT_DUPLICATE_RESOLVED,
        later.import_id,
        StatementDuplicateResolved(
            possible_duplicate_id=possible_duplicate_id,
            transaction_id=keeper.id,
            other_transaction_id=later.id,
            status=status,
        ),
    )
    if exclusion is not None:
        recheck_account(ctx, keeper.account_id)
    elif status is DuplicateStatus.KEPT_BOTH:
        # The later line waited for this decision (services.matching skips it while open).
        enqueue.enqueue_match_transaction(
            ctx.conn, workspace_id=ctx.workspace_id, transaction_id=later.id
        )
    return _to_duplicate(row)


@dataclass(frozen=True)
class Overlap:
    """overlap_with_other_format's answer: the positions D433 skips (`covered`), the
    account's lines in the file's days it read (`stored`), and the positions whose hash the
    account stores already (`held`, D22 skips them). The carry (D436) pairs from the same
    read."""

    covered: set[int]
    stored: list[StoredLine] = field(default_factory=list)
    held: set[int] = field(default_factory=set)


def overlap_with_other_format(
    conn: Connection,
    account_id: UUID,
    statement: ParsedStatement,
    hashes: Sequence[str],
    first: date,
    last: date,
) -> Overlap:
    """D433 (phase 6 §19): the file's lines the account holds already from another format when
    one side is DKB's PDF (rules.covered_by_other_format). One read of the account's lines in
    the file's days, only when a DKB PDF is imported or the account holds one. A stored DKB
    PDF always agrees with its own balances: an unbalanced one is refused whole (D431
    amended), so its lines never block the CSV or the sync of that period."""
    if statement.format is not StatementFormat.DKB_PDF:
        holds_pdf = conn.execute(
            select(import_table.c.id)
            .where(
                import_table.c.account_id == account_id,
                import_table.c.format == StatementFormat.DKB_PDF.value,
            )
            .limit(1)
        ).first()
        if holds_pdf is None:
            return Overlap(covered=set())
    stored = _stored_lines(conn, account_id, since=first, through=last, with_text=True)
    known = {line.line_hash for line in stored}
    held = {index for index, digest in enumerate(hashes) if digest in known}
    covered = rules.covered_by_other_format(
        statement.format,
        [(line.booking_date, line.amount) for line in statement.lines],
        stored,
        held=held,
    )
    return Overlap(covered=covered, stored=stored, held=held)


def _record_duplicates(
    ctx: CommandContext, account_id: UUID, first: date, last: date, new_ids: Sequence[UUID]
) -> None:
    """A possible_duplicate row per (stored line, new line) pair that rules.likely_duplicates
    reports: same amount, day and counterparty in another format (D22)."""
    if not new_ids:
        return
    lines = _stored_lines(ctx.conn, account_id, since=first, through=last)
    fresh = set(new_ids)
    earlier = [line for line in lines if line.id not in fresh]
    pairs = [
        {
            "workspace_id": ctx.workspace_id,
            "transaction_id": stored_id,
            "other_transaction_id": line.id,
            "created_at": ctx.now,
        }
        for line in lines
        if line.id in fresh
        for stored_id in rules.likely_duplicates(line, earlier)
    ]
    if pairs:
        ctx.conn.execute(
            pg_insert(duplicate_table)
            .values(pairs)
            .on_conflict_do_nothing(index_elements=["transaction_id", "other_transaction_id"])
        )


# --- Reads -------------------------------------------------------------------------------


def get_import(conn: Connection, import_id: UUID) -> StatementImport | None:
    row = conn.execute(select(*_IMPORT_COLUMNS).where(import_table.c.id == import_id)).one_or_none()
    if row is None:
        return None
    return _with_derived(conn, _with_stated(conn, [_to_import(row)]))[0]


def list_imports(conn: Connection, account_id: UUID) -> list[StatementImport]:
    """The account's imports, newest first."""
    return _imports_where(conn, import_table.c.account_id == account_id)


def imports_by_id(conn: Connection, import_ids: Iterable[UUID]) -> list[StatementImport]:
    """The imports among `import_ids` (an id of no statement import is left out), newest
    first, each serialised as list_imports serialises it (phase 10 §7.3 (5): GET
    /inbox/lines). Each import's stated and derived balances read its own rows and its
    account's, so they do not depend on which other imports are asked for."""
    wanted = sorted(set(import_ids))
    if not wanted:
        return []
    return _imports_where(conn, import_table.c.id.in_(wanted))


def _imports_where(conn: Connection, *where: ColumnElement[bool]) -> list[StatementImport]:
    rows = conn.execute(
        select(*_IMPORT_COLUMNS)
        .where(*where)
        .order_by(import_table.c.created_at.desc(), import_table.c.id)
    )
    return _with_derived(conn, _with_stated(conn, [_to_import(r) for r in rows]))


def derived_opening(conn: Connection, account: Row, import_id: UUID) -> tuple[Decimal, date] | None:
    """The opening balance, and its day, that makes this import reconcile (principle 7: a new
    account's balance on its anchor day is rarely known, but its statements state it).

    Two cases, both only for the account's earliest import (no import with an earlier first
    booking day):

    - **No opening in the file** (a CSV, a sync): the export states today's balance, so the
      opening on the account's anchor day is the declared closing less the stored lines
      after the anchor day through the import's last booking day. Only while the import is
      off by its closing alone (statement.unreconciled) and no import is reconciled yet (a
      reconciled one already proves the anchor).
    - **An opening in the file** (a card statement's Alter Saldo, a PDF statement): the
      anchor moves to the day before the import's first booking, with the file's opening.
      Offered when the import is off by its opening (statement.opening_mismatch) or starts
      on or before the anchor (statement.before_anchor), and either no import is reconciled
      yet or this one ends where the anchor starts (its closing is the anchor balance and its
      last booking is on or before the anchor day), so the move extends the reconciled chain
      backwards and cannot break it. A gap between two statements is never bridged."""
    rows = conn.execute(
        select(*_IMPORT_COLUMNS).where(import_table.c.account_id == account.id)
    ).all()
    row = next((r for r in rows if r.id == import_id), None)
    if (
        row is None
        or row.status != ImportStatus.UNRECONCILED.value
        or row.declared_closing is None
        or row.first_booking_on is None
        or row.last_booking_on is None
    ):
        return None
    if any(
        r.first_booking_on is not None and r.first_booking_on < row.first_booking_on for r in rows
    ):
        return None
    any_reconciled = any(r.status == ImportStatus.RECONCILED.value for r in rows)
    if row.declared_opening is not None:
        if row.error_code not in (rules.OPENING_MISMATCH, rules.BEFORE_ANCHOR):
            return None
        if any_reconciled and not _chains_to_anchor(rows, row, account):
            return None
        return (
            row.declared_opening.quantize(Decimal("0.01")),
            row.first_booking_on - timedelta(days=1),
        )
    if any_reconciled or row.error_code != rules.UNRECONCILED:
        return None
    sums = rules.window_sums(
        _stored_lines(
            conn, account.id, through=row.last_booking_on, last_day_as_of=_fetched_during(row)
        ),
        anchor_on=account.opening_balance_on,
        first_booking_on=row.first_booking_on,
        last_booking_on=row.last_booking_on,
    )
    return (
        (row.declared_closing - sums.stored_through).quantize(Decimal("0.01")),
        account.opening_balance_on,
    )


def _chains_to_anchor(rows: Sequence[Row], first: Row, account: Row) -> bool:
    """The imports that end on or before the anchor day, from `first` (the earliest import),
    form one unbroken chain to the anchor: each declared closing is the next one's declared
    opening, and the last closing is the anchor balance (15 Nov 2026: an account created from
    a later statement and then given its earlier months by D176 (3)'s follow had them all
    before the anchor, and the earliest's offer was refused because its own closing was not
    the anchor). A gap or a spanning statement breaks the chain, so nothing is bridged."""
    before = sorted(
        (
            r
            for r in rows
            if r.first_booking_on is not None
            and r.last_booking_on is not None
            and r.last_booking_on <= account.opening_balance_on
        ),
        key=lambda r: (r.first_booking_on, r.last_booking_on),
    )
    if not before or before[0].id != first.id:
        return False
    if any(
        r.first_booking_on is not None
        and r.last_booking_on is not None
        and r.first_booking_on <= account.opening_balance_on < r.last_booking_on
        for r in rows
    ):
        return False
    for earlier, later in zip(before, before[1:], strict=False):
        if earlier.declared_closing is None or earlier.declared_closing != later.declared_opening:
            return False
    return before[-1].declared_closing == account.opening_balance


_DERIVABLE_CODES = (rules.UNRECONCILED, rules.OPENING_MISMATCH, rules.BEFORE_ANCHOR)


def _with_derived(conn: Connection, imports: list[StatementImport]) -> list[StatementImport]:
    """derived_opening_balance on the imports that offer it (only an unreconciled import can,
    so the other accounts cost no query)."""
    candidates = [i for i in imports if i.error_code in _DERIVABLE_CODES]
    if not candidates:
        return imports
    accounts = {
        r.id: r
        for r in conn.execute(
            select(account_table).where(account_table.c.id.in_({i.account_id for i in candidates}))
        )
    }
    derived: dict[UUID, tuple[Decimal, date]] = {}
    for imp in candidates:
        account = accounts.get(imp.account_id)
        if account is None:
            continue
        opening = derived_opening(conn, account, imp.id)
        if opening is not None:
            derived[imp.id] = opening
    return [
        i
        if i.id not in derived
        else i.model_copy(
            update={
                "derived_opening_balance": derived[i.id][0],
                "derived_opening_balance_on": derived[i.id][1],
            }
        )
        for i in imports
    ]


def _stated_balances(
    conn: Connection, import_ids: Sequence[UUID]
) -> dict[UUID, tuple[Decimal, date]]:
    """Phase 6 D173 (3): the balance each import's file stated beside its lines, from its
    statement.imported event (only a DKB CSV states one)."""
    if not import_ids:
        return {}
    rows = conn.execute(
        select(event_table.c.entity_id, event_table.c.payload).where(
            event_table.c.type == EventType.STATEMENT_IMPORTED.value,
            event_table.c.entity_id.in_(import_ids),
            event_table.c.payload.has_key("stated_closing"),
        )
    )
    found: dict[UUID, tuple[Decimal, date]] = {}
    for row in rows:
        closing, on = row.payload.get("stated_closing"), row.payload.get("stated_closing_on")
        if closing is not None and on is not None:
            found[row.entity_id] = (Decimal(str(closing)), date.fromisoformat(on))
    return found


def _with_stated(conn: Connection, imports: list[StatementImport]) -> list[StatementImport]:
    stated = _stated_balances(
        conn, [i.id for i in imports if i.balance_source != BalanceSource.FILE]
    )
    return [
        i
        if i.id not in stated
        else i.model_copy(
            update={"stated_closing": stated[i.id][0], "stated_closing_on": stated[i.id][1]}
        )
        for i in imports
    ]


def list_transactions(
    conn: Connection,
    account_id: UUID,
    *,
    import_id: UUID | None = None,
    booked_from: date | None = None,
    booked_to: date | None = None,
    include_payee_names: bool = True,
) -> list[Transaction]:
    """The account's transactions, newest booking day first; optionally only one import's
    new lines, or a booking-date range (both ends inclusive). Excluded duplicates are
    included, flagged by excluded_as_duplicate_of."""
    t = transaction_table.c
    where = [t.account_id == account_id]
    if import_id is not None:
        where.append(t.import_id == import_id)
    if booked_from is not None:
        where.append(t.booking_date >= booked_from)
    if booked_to is not None:
        where.append(t.booking_date <= booked_to)
    return _transactions_where(conn, *where, include_payee_names=include_payee_names)


def transactions_by_id(conn: Connection, transaction_ids: Iterable[UUID]) -> list[Transaction]:
    """The lines among `transaction_ids`, excluded duplicates included, newest booking day
    first, each serialised as list_transactions serialises it (phase 10 §7.3 (5): GET
    /inbox/lines). A line's partner in a returned payment is read for that line, so it does
    not depend on which other lines are asked for."""
    wanted = sorted(set(transaction_ids))
    if not wanted:
        return []
    return _transactions_where(conn, transaction_table.c.id.in_(wanted))


def _transactions_where(
    conn: Connection, *where: ColumnElement[bool], include_payee_names: bool = True
) -> list[Transaction]:
    query = transaction_select().where(*where)
    rows = conn.execute(
        query.order_by(
            transaction_table.c.booking_date.desc(),
            transaction_table.c.created_at,
            transaction_table.c.id,
        )
    )
    lines = [_to_transaction(r) for r in rows]
    # Phase 6 D162 amended (7): each half of a returned payment booked as such names the other.
    from .returns import returned_partners  # it imports the transfer services

    partners = returned_partners(conn, [line.id for line in lines])
    if partners:
        lines = [
            line.model_copy(update={"returned_with": partners[line.id]})
            if line.id in partners
            else line
            for line in lines
        ]
    if not include_payee_names:
        return lines
    from .payee_names import named_transactions

    return named_transactions(conn, lines)


def list_possible_duplicates(
    conn: Connection, *, status: DuplicateStatus | None = None
) -> list[PossibleDuplicate]:
    """Possible duplicates, newest first; optionally one status (the inbox shows open)."""
    query = select(duplicate_table)
    if status is not None:
        query = query.where(duplicate_table.c.status == DuplicateStatus(status).value)
    rows = conn.execute(query.order_by(duplicate_table.c.created_at.desc(), duplicate_table.c.id))
    return [_to_duplicate(r) for r in rows]


# The cards' texts, German beside English (phase 10 D284); chosen when Zu prüfen is read.
TEXTS = i18n.Texts(
    "statements",
    {
        rules.BEFORE_ANCHOR: (
            "Der Auszug beginnt vor dem Anfangssaldo des Kontos.",
            "The statement starts before the account's opening balance.",
        ),
        f"{rules.BEFORE_ANCHOR}.question": (
            "Stimmt das Datum des Anfangssaldos des Kontos?",
            "Is the date of the account's opening balance right?",
        ),
        rules.OPENING_MISMATCH: (
            "Der Anfangssaldo der Datei passt nicht zu den gespeicherten Umsätzen.",
            "The file's opening balance does not match the stored transactions.",
        ),
        f"{rules.OPENING_MISMATCH}.question": (
            "Fehlt ein früherer Auszug oder ist ein Umsatz doppelt?",
            "Is an earlier statement missing or is a transaction duplicated?",
        ),
        rules.UNRECONCILED: (
            "Der Endsaldo passt nicht zu den gespeicherten Umsätzen.",
            "The closing balance does not match the stored transactions.",
        ),
        f"{rules.UNRECONCILED}.question": (
            "Fehlt ein Auszug oder ist ein Umsatz doppelt?",
            "Is a statement missing or is a transaction duplicated?",
        ),
        rules.REPORT_UNBALANCED: (
            "Ein Tagesbericht der Datei geht in sich nicht auf.",
            "A daily report in the file does not add up.",
        ),
        f"{rules.REPORT_UNBALANCED}.question": (
            "Kannst du die Datei erneut aus dem Online-Banking exportieren?",
            "Can you export the file again from online banking?",
        ),
        rules.CHAIN_BREAK: (
            "Die Tagesberichte der Datei schließen nicht lückenlos aneinander an.",
            "The file's daily reports do not follow on from each other without a gap.",
        ),
        f"{rules.CHAIN_BREAK}.question": (
            "Kannst du die Datei erneut aus dem Online-Banking exportieren?",
            "Can you export the file again from online banking?",
        ),
        "stated": (
            "Die Datei nennt den Kontostand vom {day}, aber keinen Saldo zu ihren Umsätzen."
            " Hausbuch schlägt ihn als Endsaldo vor.",
            "The file states the balance as of {day}, but no balance for its transactions."
            " Hausbuch suggests it as the closing balance.",
        ),
        "stated.question": (
            "Ist das der Saldo nach der letzten Buchung vom {day}?",
            "Is this the balance after the last transaction of {day}?",
        ),
        "no_balance": (
            "Die Datei enthält keinen Kontostand.",
            "The file contains no balance.",
        ),
        "no_balance.question": (
            "Wie lautet der Kontostand am {day} laut Online-Banking?",
            "What is the balance on {day} according to online banking?",
        ),
        "duplicate": (
            "Gleicher Tag, Betrag und Empfänger in zwei verschiedenen Dateiformaten.",
            "Same day, amount and payee in two different file formats.",
        ),
        "duplicate.question": ("Ist das dieselbe Buchung?", "Is this the same transaction?"),
        # Phase 6 §19 (b′), D434: a statement read by the model, which reads no bookings.
        "no_bookings": (
            "Aus diesem Kontoauszug sind keine Buchungen eingelesen: die KI liest bei einem "
            "Kontoauszug nur Zeitraum und Salden.",
            "No bookings were read from this statement: the AI reads only the period and the "
            "balances of a statement.",
        ),
        "no_bookings.question": (
            "Steht hier „Auf Konto importieren“, liest Hausbuch die Datei selbst ein; sonst für "
            "diesen Zeitraum den CSV-Export der Bank auf dem Konto hochladen (bei DKB: Umsätze › "
            "Exportieren › CSV).",
            "If “Import to account” („Auf Konto importieren“) shows here, Hausbuch reads the "
            "file itself; otherwise upload the bank's CSV export for this period on the account "
            "(at DKB: Umsätze › Exportieren › CSV).",
        ),
    },
)


# --- A statement that gave no bookings (phase 6 §19 (b′), D434) -----------------------------


def _without_bookings(document_id: UUID | None = None, *, decided_only: bool = False) -> Select:
    """The documents whose newest reading is an account statement's (kind `statement`; ready,
    applied or rejected, or with `decided_only` applied or rejected only), uploaded by a
    person (never the bank sync's own PDFs), not typed as another kind of statement (a
    subtype), and that no statement import holds: the model read their
    period and balances but no booking, and no import was made (7 Dec 2026). With the
    reading's last change, for the card's time. One query; derived on read, nothing stored."""
    p, d = proposal_table.c, document_table.c
    newest = (
        select(p.document_id, p.kind, p.status, p.updated_at)
        .distinct(p.document_id)
        .where(p.document_id.in_(select(p.document_id).where(p.kind == ExtractionKind.STATEMENT)))
        .order_by(p.document_id, p.created_at.desc(), p.id.desc())
    )
    if document_id is not None:
        newest = newest.where(p.document_id == document_id)
    newest = newest.subquery()
    return (
        select(newest.c.document_id, newest.c.updated_at)
        .join(document_table, d.id == newest.c.document_id)
        .where(
            newest.c.kind == ExtractionKind.STATEMENT.value,
            newest.c.status.in_(
                [ProposalStatus.APPLIED.value, ProposalStatus.REJECTED.value]
                + ([] if decided_only else [ProposalStatus.READY.value])
            ),
            d.source != DocumentSource.BANK_SYNC.value,
            d.subtype.is_(None),
            ~exists().where(import_table.c.document_id == newest.c.document_id),
        )
    )


def documents_waiting_for_import(conn: Connection) -> set[UUID]:
    """Phase 10 §7.37 (D506): every document `_waits_for_an_import` says yes to, for the
    Dokumente list at once (two queries, whatever the number of documents): a read that failed
    with proposal.bank_file_not_read and no import yet, or a statement whose reading gave no
    bookings and no import. Whether the stored file parses is not read here (that opens the
    original); the document's panel does it for one document."""
    from .proposals import PROPOSAL_BANK_FILE_NOT_READ  # proposals imports matching

    p = proposal_table.c
    refused = select(p.document_id).where(
        p.status == ProposalStatus.FAILED.value,
        p.error_code == PROPOSAL_BANK_FILE_NOT_READ,
        ~exists().where(import_table.c.document_id == p.document_id),
    )
    waiting = {row.document_id for row in conn.execute(refused)}
    waiting.update(row.document_id for row in conn.execute(_without_bookings()))
    return waiting


def statement_without_bookings(conn: Connection, document_id: UUID) -> bool:
    """D434: whether this document is a statement that gave no bookings (its page says so)."""
    return conn.execute(_without_bookings(document_id)).first() is not None


def no_bookings_inbox_items(conn: Connection) -> list[InboxItem]:
    """D434: one Zu prüfen card per statement that gave no bookings, with what to do: „Auf
    Konto importieren“ when Hausbuch reads the stored file itself (the card loads the offer),
    else the bank's CSV export for the period. Only once the reading is applied or rejected:
    while it is still ready, its own proposal card stands for the document (one card per
    document, 7 Dec 2026). It goes when the file is imported, the reading is replaced by
    another kind, or the document is deleted."""
    return [
        InboxItem(
            kind=InboxItemKind.STATEMENT_NO_BOOKINGS,
            created_at=row.updated_at,
            reasoning=TEXTS("no_bookings"),
            question=TEXTS("no_bookings.question"),
            document_id=row.document_id,
        )
        for row in conn.execute(_without_bookings(decided_only=True)).all()
    ]


def import_inbox_items(conn: Connection) -> list[InboxItem]:
    """The review-queue items of step 3 (§8.3): unreconciled imports, imports waiting for a
    declared balance, open possible duplicates. Newest first; texts quote no bank line."""
    items: list[InboxItem] = []
    rows = conn.execute(
        select(*_IMPORT_COLUMNS).where(
            import_table.c.status.in_(
                [ImportStatus.UNRECONCILED.value, ImportStatus.IMPORTED.value]
            )
        )
    ).all()
    stated = _stated_balances(
        conn, [r.id for r in rows if r.declared_closing is None and r.last_booking_on]
    )
    for row in rows:
        if row.status == ImportStatus.UNRECONCILED.value:
            code = row.error_code if row.error_code in TEXTS.entries else rules.UNRECONCILED
            items.append(
                InboxItem(
                    kind=InboxItemKind.IMPORT_UNRECONCILED,
                    created_at=row.updated_at,
                    reasoning=TEXTS(code),
                    question=TEXTS(f"{code}.question"),
                    document_id=row.document_id,
                    import_id=row.id,
                )
            )
        elif row.id in stated:
            # Phase 6 D173 (3), Q-O75: the file's „Kontostand vom“ pre-fills the closing; the
            # user confirms it is the balance after the file's last booking.
            items.append(
                InboxItem(
                    kind=InboxItemKind.IMPORT_PENDING_BALANCE,
                    created_at=row.created_at,
                    reasoning=TEXTS("stated", day=i18n.day(stated[row.id][1])),
                    question=TEXTS("stated.question", day=i18n.day(row.last_booking_on)),
                    document_id=row.document_id,
                    import_id=row.id,
                )
            )
        elif row.declared_closing is None and row.last_booking_on is not None:
            items.append(
                InboxItem(
                    kind=InboxItemKind.IMPORT_PENDING_BALANCE,
                    created_at=row.created_at,
                    reasoning=TEXTS("no_balance"),
                    question=TEXTS("no_balance.question", day=i18n.day(row.last_booking_on)),
                    document_id=row.document_id,
                    import_id=row.id,
                )
            )
    for pair in list_possible_duplicates(conn, status=DuplicateStatus.OPEN):
        items.append(
            InboxItem(
                kind=InboxItemKind.POSSIBLE_DUPLICATE,
                created_at=pair.created_at,
                reasoning=TEXTS("duplicate"),
                question=TEXTS("duplicate.question"),
                possible_duplicate_id=pair.id,
                transaction_id=pair.other_transaction_id,
            )
        )
    return sorted(items, key=lambda item: item.created_at, reverse=True)


# --- Helpers -------------------------------------------------------------------------------


def _lock_account(ctx: CommandContext, account_id: UUID) -> Row:
    return require_row(ctx.conn, account_table, EntityType.ACCOUNT, account_id, for_update=True)


_STATEMENT_KINDS = frozenset(
    kind.value for kind in (*BANK_ACCOUNT_KINDS, AccountKind.CREDIT_CARD, AccountKind.DEPOT)
)


def _route(conn: Connection, account: Row, statement: ParsedStatement, key: bytes) -> None:
    """Whether the file is this account's statement (D164). A card statement goes onto a
    card account only, and a card account takes card statements only (phase 6 D176 (3)); a
    card statement is routed by the number its issuer prints (account.external_ref), every
    other file by its own IBAN when it names one. The same holds for a depot and its cash
    statement (phase 6 step 4): routed by the account number it prints, and, once the depot
    carries the IBAN a person confirmed (D156 amended), by that IBAN too.

    Only a bank account, a card and a depot take statements (review of PR #374, 16 Nov 2026):
    a wallet is read from its chains (phase 7) and an exchange from its own export (D178), so
    a bank file that names no IBAN of its own is refused there instead of booking its lines."""
    if account.kind not in _STATEMENT_KINDS:
        raise RuleError(rules.ACCOUNT_MISMATCH, "this kind of account takes no statement")
    is_card = account.kind == AccountKind.CREDIT_CARD.value
    is_depot = account.kind == AccountKind.DEPOT.value
    if (statement.format is StatementFormat.CARD_PDF) != is_card:
        raise RuleError(rules.ACCOUNT_MISMATCH, "the file is not a statement of this kind")
    if (statement.format is StatementFormat.DEPOT_PDF) != is_depot:
        raise RuleError(rules.ACCOUNT_MISMATCH, "the file is not a statement of this kind")
    if is_card or is_depot:
        _require_same_ref(conn, account, statement.account_ref, key)
        if is_depot and account.iban_hmac is not None:
            from .accounts import iban_tick_learned  # accounts imports this module

            # §7.47 9 (D642): an IBAN the transfer tick taught the depot may be its clearing
            # account's; the statement then imports and Zu prüfen asks which IBAN is the
            # depot's (accounts.depot_iban_items)
            if not iban_tick_learned(conn, account.id, account.iban_masked):
                _require_same_account(statement.account_iban, account.iban_hmac, key)
    else:
        _require_same_account(statement.account_iban, account.iban_hmac, key)


def _require_same_account(file_iban: str | None, account_hmac: bytes | None, key: bytes) -> None:
    """The file's own account IBAN, when it names one, must be this account's."""
    if file_iban is None:
        return
    try:
        theirs = protect_iban(file_iban, key).hmac
    except RuleError:
        theirs = b""
    if account_hmac is None or not hmac.compare_digest(theirs, account_hmac):
        raise RuleError(rules.ACCOUNT_MISMATCH, "the file is a statement of another account")


def _require_same_ref(conn: Connection, account: Row, file_ref: str | None, key: bytes) -> None:
    """A card statement names its customer or account number, a depot's its account number:
    it must be the account's, or, while the account has none yet (its first import sets it,
    _set_ref), no other account's."""
    if file_ref is None:
        raise RuleError(rules.ACCOUNT_MISMATCH, "the file names no account reference")
    theirs = protect_ref(file_ref, key).hmac
    if account.external_ref_hmac is not None:
        if not hmac.compare_digest(theirs, account.external_ref_hmac):
            raise RuleError(rules.ACCOUNT_MISMATCH, "the file is a statement of another account")
        return
    other = conn.execute(
        select(account_table.c.id).where(
            account_table.c.external_ref_hmac == theirs, account_table.c.id != account.id
        )
    ).first()
    if other is not None:
        raise RuleError(rules.ACCOUNT_MISMATCH, "the file is a statement of another account")


def _set_ref(ctx: CommandContext, account: Row, file_ref: str | None, key: bytes) -> bool:
    """Phase 6 D176 (3): the first card statement imported onto a card account without a
    reference sets it (masked + HMAC'd, never in clear), recorded as account.updated; so does
    a depot's first cash statement (step 4). The routing check (_route) ran first, under the
    account row's lock. Whether it set the number."""
    if account.external_ref_hmac is not None or account.kind not in (
        AccountKind.CREDIT_CARD.value,
        AccountKind.DEPOT.value,
    ):
        return False
    assert file_ref is not None  # _route refused a card statement without one
    ref = protect_ref(file_ref, key)
    ctx.conn.execute(
        update(account_table)
        .where(account_table.c.id == account.id)
        .values(external_ref_masked=ref.masked, external_ref_hmac=ref.hmac, updated_at=ctx.now)
    )
    append_event(
        ctx,
        EventType.ACCOUNT_UPDATED,
        account.id,
        Updated(changes=diff_changes({}, {"external_ref_masked": ref.masked})),
    )
    return True


def _masked(raw: str | None, key: bytes) -> str | None:
    protected = _protect(raw, key)
    return protected.masked if protected is not None else None


def _protect(raw: str | None, key: bytes) -> ProtectedIban | None:
    """A counterparty IBAN as mask + HMAC. One that does not validate is dropped: it cannot
    be stored masked, and the plaintext is never stored."""
    if not raw:
        return None
    try:
        return protect_iban(raw, key)
    except RuleError:
        return None


def _for_hash(
    line: StatementLine, iban: ProtectedIban | None, *, end_to_end: bool = True
) -> LineForHash:
    return LineForHash(
        booking_date=line.booking_date,
        value_date=line.value_date,
        amount=line.amount,
        counterparty_name=line.counterparty_name,
        counterparty_iban_hmac=None if iban is None else iban.hmac.hex(),
        purpose=line.purpose,
        booking_text=line.booking_text,
        bank_reference=line.bank_reference,
        end_to_end_ref=line.end_to_end_ref if end_to_end else None,
    )


def _transaction_values(
    ctx: CommandContext,
    account_id: UUID,
    import_id: UUID,
    line: StatementLine,
    iban: ProtectedIban | None,
    line_hash: str,
) -> dict[str, Any]:
    return {
        "workspace_id": ctx.workspace_id,
        "account_id": account_id,
        "import_id": import_id,
        "line_hash": bytes.fromhex(line_hash),
        "booking_date": line.booking_date,
        "value_date": line.value_date,
        "amount": line.amount,
        "currency": line.currency.value,
        "counterparty_name": line.counterparty_name,
        "counterparty_iban_masked": None if iban is None else iban.masked,
        "counterparty_iban_hmac": None if iban is None else iban.hmac,
        "purpose": line.purpose,
        "booking_text": line.booking_text,
        "bank_reference": line.bank_reference,
        "end_to_end_ref": line.end_to_end_ref,
        "mandate_ref": line.mandate_ref,
        "raw": _scrub(line.raw),
        "is_pending": line.pending,
        "created_at": ctx.now,
    }


def _scrub(value: JsonValue) -> JsonValue:
    """`raw` with every IBAN in it masked (§14 step 3 FOCUS: raw never holds a plaintext
    IBAN). The parsers already leave the IBAN columns out; this catches the rest."""
    if isinstance(value, dict):
        return {key: _scrub(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_scrub(item) for item in value]
    if not isinstance(value, str):
        return value
    return mask_ibans_in_text(value)


def _fetched_during(row: Row) -> datetime | None:
    """The import's creation time when it was taken on or before its last booking day (Berlin
    time): a daily fetch or an export made during the day, whose balance is the balance at
    that moment. None for a statement made after its last day ended (a monthly statement
    uploaded later), which covers the whole day, so every line of that day counts as before."""
    if row.created_at is None or row.last_booking_on is None:
        return None
    if row.created_at.astimezone(_BERLIN).date() <= row.last_booking_on:
        return row.created_at
    return None


def _stored_lines(
    conn: Connection,
    account_id: UUID,
    *,
    through: date,
    since: date | None = None,
    last_day_as_of: datetime | None = None,
    with_text: bool = False,
) -> list[StoredLine]:
    """The account's stored lines booked through `through` (and from `since`).

    `with_text`: with their purpose and references too (what pairs twins, D436 amended); only
    the overlap of another format reads them.

    `last_day_as_of`: the import's own creation time, for an import taken during its last
    day (_fetched_during). A line booked on `through` itself counts
    only when it arrived with that import or an earlier one (D21 amended 2 Dec 2026): a fetch
    during the day states the balance at that moment, and a line the bank books later the
    same day arrives with the next fetch, dated that day, without the earlier statement
    having missed it. A late line on any earlier day still counts, and still shows a gap."""
    query = (
        select(
            transaction_table.c.id,
            transaction_table.c.account_id,
            import_table.c.format,
            transaction_table.c.line_hash,
            transaction_table.c.booking_date,
            transaction_table.c.amount,
            transaction_table.c.counterparty_iban_hmac,
            transaction_table.c.counterparty_name,
            transaction_table.c.excluded_as_duplicate_of,
        )
        .join(import_table, import_table.c.id == transaction_table.c.import_id)
        .where(
            transaction_table.c.account_id == account_id,
            transaction_table.c.booking_date <= through,
        )
    )
    if with_text:
        query = query.add_columns(
            transaction_table.c.purpose,
            transaction_table.c.end_to_end_ref,
            transaction_table.c.mandate_ref,
        )
    if since is not None:
        query = query.where(transaction_table.c.booking_date >= since)
    if last_day_as_of is not None:
        query = query.where(
            or_(
                transaction_table.c.booking_date < through,
                import_table.c.created_at <= last_day_as_of,
            )
        )
    return [
        StoredLine(
            id=r.id,
            account_id=r.account_id,
            format=StatementFormat(r.format),
            line_hash=r.line_hash.hex(),
            booking_date=r.booking_date,
            amount=r.amount,
            counterparty_iban_hmac=(
                None if r.counterparty_iban_hmac is None else r.counterparty_iban_hmac.hex()
            ),
            counterparty_name=r.counterparty_name,
            excluded_as_duplicate_of=r.excluded_as_duplicate_of,
            **(
                {
                    "purpose": r.purpose or "",
                    "end_to_end_ref": r.end_to_end_ref,
                    "mandate_ref": r.mandate_ref,
                }
                if with_text
                else {}
            ),
        )
        for r in conn.execute(query)
    ]


def _to_import(row: Row) -> StatementImport:
    return StatementImport.model_validate(
        {k: v for k, v in row._mapping.items() if k not in _NOT_SERVED}
    )


def transaction_select() -> Select:
    """The transaction columns plus what allocation_status and allocation_categories are
    computed from, in one query: the line's import status, whether it is the later line of
    an open possible duplicate, and one aggregate row per line over its current allocation
    rows (status != superseded, D23), outer-joined so a line without rows gets NULLs.

    The aggregate is two levels: per (line, category) the summed absolute amount and whether
    any row is proposed, then per line the categories ordered by that amount (largest
    first, ties by category) and whether any is proposed. Read with _to_transaction."""
    a = allocation_table.c
    t = transaction_table.c
    per_category = (
        select(
            a.transaction_id,
            a.category,
            func.sum(func.abs(a.amount)).label("weight"),
            func.bool_or(a.status == AllocationStatus.PROPOSED.value).label("proposed"),
        )
        .where(a.status != AllocationStatus.SUPERSEDED.value)
        .group_by(a.transaction_id, a.category)
        .subquery("current_per_category")
    )
    c = per_category.c
    current = (
        select(
            c.transaction_id,
            func.array_agg(aggregate_order_by(c.category, c.weight.desc(), c.category)).label(
                "categories"
            ),
            func.bool_or(c.proposed).label("any_proposed"),
        )
        .group_by(c.transaction_id)
        .subquery("current_allocations")
    )
    awaiting_duplicate = (
        exists()
        .where(
            duplicate_table.c.other_transaction_id == t.id,
            duplicate_table.c.status == DuplicateStatus.OPEN.value,
        )
        .correlate(transaction_table)
    )
    return select(
        *_TRANSACTION_COLUMNS,
        import_table.c.status.label("_import_status"),
        awaiting_duplicate.label("_awaiting_duplicate"),
        current.c.categories.label("_categories"),
        current.c.any_proposed.label("_any_proposed"),
    ).select_from(
        transaction_table.join(import_table, import_table.c.id == t.import_id).outerjoin(
            current, current.c.transaction_id == t.id
        )
    )


def allocation_status(
    *,
    excluded: bool,
    import_status: ImportStatus,
    awaiting_duplicate: bool,
    has_current_rows: bool,
    any_proposed: bool,
) -> TransactionAllocationStatus:
    """The precedence documented on TransactionAllocationStatus; the first that applies."""
    if excluded:
        return TransactionAllocationStatus.EXCLUDED
    if import_status is not ImportStatus.RECONCILED:
        return TransactionAllocationStatus.NOT_RECONCILED
    if awaiting_duplicate:
        return TransactionAllocationStatus.DUPLICATE_OPEN
    if any_proposed:
        return TransactionAllocationStatus.PROPOSED
    if has_current_rows:
        return TransactionAllocationStatus.CONFIRMED
    return TransactionAllocationStatus.OPEN


def _to_transaction(row: Row) -> Transaction:
    """A row of transaction_select."""
    values = dict(row._mapping)
    import_status = ImportStatus(values.pop("_import_status"))
    awaiting_duplicate = bool(values.pop("_awaiting_duplicate"))
    categories = values.pop("_categories") or []
    any_proposed = bool(values.pop("_any_proposed"))
    status = allocation_status(
        excluded=values["excluded_as_duplicate_of"] is not None,
        import_status=import_status,
        awaiting_duplicate=awaiting_duplicate,
        has_current_rows=bool(categories),
        any_proposed=any_proposed,
    )
    return Transaction.model_validate(
        values
        | {
            "line_hash": values["line_hash"].hex(),
            "allocation_status": status,
            "allocation_categories": categories,
        }
    )


def _to_duplicate(row: Row) -> PossibleDuplicate:
    return PossibleDuplicate.model_validate(dict(row._mapping))
