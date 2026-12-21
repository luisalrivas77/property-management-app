"""Bank accounts, their statement imports and transactions (docs/phases/phase-2.md §7).

The IBAN appears only in the create body; every read shape carries iban_masked, and no error
body or log line quotes an IBAN, a name or a purpose text.

Phase 6 step 4 adds GET /assets/etf here, the Anlagen screen's ETF tab (§13, mockup 09b): every
depot account with its funds and the depot's documents; read only. Since phase 10 D280 its
funds are valued by the Übersicht's valuation (services.prices.overview.etf_today).
"""

from datetime import date, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import File, Form, Query, Response, UploadFile
from pydantic import SecretStr
from sqlalchemy import Connection
from starlette.concurrency import run_in_threadpool

from hausbuch.schemas.api import (
    AccountPatch,
    PaidOutFromDepotBody,
    PortfolioChosen,
    PortfolioChosenBody,
    TransactionAllocations,
)
from hausbuch.schemas.bank import (
    Account,
    AccountCreate,
    ConfirmPaymentIbanBody,
    PaymentIbanConfirmed,
    StatementImport,
    Transaction,
)
from hausbuch.schemas.budget import AccountMonth
from hausbuch.schemas.enums import EntityType
from hausbuch.schemas.household import AccountOwnership, SetOwnershipBody
from hausbuch.schemas.prices import EtfToday
from hausbuch.services import depot
from hausbuch.services.account_month import account_month
from hausbuch.services.accounts import (
    choose_portfolio,
    confirm_depot_iban,
    confirm_payment_iban,
    create_account,
    forget_extra_iban,
    forget_learned_iban,
    get_account,
    get_account_ownership,
    keep_learned_as_clearing,
    list_accounts,
    paid_out_from_depot,
    set_account_ownership,
    update_account,
    with_learned_iban,
)
from hausbuch.services.context import CommandContext
from hausbuch.services.documents import LOCAL_TIME_ZONE
from hausbuch.services.pdf_unlock import PdfTooLargeError, unlock_pdf_if_needed
from hausbuch.services.prices.overview import etf_today
from hausbuch.services.statements import import_statement, list_imports, list_transactions
from hausbuch.storage import BlobStore

from ..deps import Cmd, SettingsDep, StoreDep, domain_router, found, require
from ..limits import too_large
from .documents import upload_media_type

router = domain_router()


@router.get("/accounts")
def accounts_list(cmd: Cmd) -> list[Account]:
    """Rental accounts first, then the household's private accounts, each by label; each
    with its current owner shares, ownership_missing when none is set (phase 6 D157)."""
    return cmd.read(lambda conn: with_learned_iban(conn, list_accounts(conn)))


@router.post("/accounts", status_code=201)
def account_create(
    body: AccountCreate, cmd: Cmd, settings: SettingsDep, store: StoreDep
) -> Account:
    """409 when the workspace already has an account with this IBAN."""
    return cmd.run(create_account, body, iban_key=settings.iban_hmac_key, store=store)


@router.get("/accounts/{account_id}")
def account_get(account_id: UUID, cmd: Cmd) -> Account:
    def read(conn: Connection) -> Account | None:
        account = get_account(conn, account_id)
        return None if account is None else with_learned_iban(conn, [account])[0]

    return found(cmd.read(read), EntityType.ACCOUNT, account_id)


@router.patch("/accounts/{account_id}")
def account_update(account_id: UUID, body: AccountPatch, cmd: Cmd) -> Account:
    """Moving the anchor re-checks every import of the account. kind, purpose and provider
    (phase 6 D156): 422 account.kind_not_available for a kind that is not a bank kind, 422
    allocation.category_not_for_account for a purpose the account's bookings do not fit."""
    return cmd.run(update_account, account_id, **body.changes())


def _ownership(conn: Connection, account_id: UUID) -> list[AccountOwnership]:
    require(conn, get_account, EntityType.ACCOUNT, account_id)
    return get_account_ownership(conn, account_id)


@router.get("/accounts/{account_id}/ownership")
def account_ownership(account_id: UUID, cmd: Cmd) -> list[AccountOwnership]:
    """The current owner shares as stored rows (with their effective_from), by owner;
    empty when none is set (phase 6 D157)."""
    return cmd.read(_ownership, account_id)


@router.post("/accounts/{account_id}/ownership")
def account_ownership_set(account_id: UUID, body: SetOwnershipBody, cmd: Cmd) -> Account:
    """The full new set of owner shares (phase 6 D157): the current rows are superseded,
    never deleted. 422 when the shares do not sum to exactly 1 or name an owner twice
    (ownership.sum_not_one) or name no owner of the household (ownership.owner_missing)."""
    return cmd.run(set_account_ownership, account_id, body)


@router.post("/accounts/{account_id}/payment-iban")
def account_payment_iban_confirm(
    account_id: UUID, body: ConfirmPaymentIbanBody, cmd: Cmd, store: StoreDep, settings: SettingsDep
) -> PaymentIbanConfirmed:
    """Confirm the payment IBAN a card statement prints (phase 6 D176 (4)): read again from
    that import's original, stored masked + HMAC'd. 422 account.kind_not_available for an
    account that is no credit card, statement.no_payment_iban for a statement that prints
    none; 404 for an import of another account. Every enabled learned rule on the IBAN is
    switched off, counted in rules_disabled (a payment to the card is a transfer now)."""
    return cmd.run(confirm_payment_iban, store, account_id, body, iban_key=settings.iban_hmac_key)


@router.post("/accounts/{account_id}/learned-iban/forget")
def account_learned_iban_forget(account_id: UUID, cmd: Cmd) -> Account:
    """„Gelernte IBAN vergessen“ (phase 10 §7.42, D593): the IBAN the transfer tick „Künftig
    solche Überträge automatisch verknüpfen“ taught the account is removed again (append-only:
    account.iban_forgotten). 404; 409 when the account holds no learned IBAN."""
    return cmd.run(forget_learned_iban, account_id)


@router.post("/accounts/{account_id}/learned-iban/keep")
def account_learned_iban_keep(
    account_id: UUID, cmd: Cmd, store: StoreDep, settings: SettingsDep
) -> Account:
    """„Verrechnungskonto behalten“ (phase 10 §7.47 9, D642): the IBAN the transfer tick
    taught the depot stays as its clearing account (an extra IBAN), the one its statement
    prints becomes the depot's. 404; 409 when there is nothing to decide."""
    return cmd.run(keep_learned_as_clearing, store, account_id, iban_key=settings.iban_hmac_key)


@router.post("/transactions/{transaction_id}/portfolio")
def transaction_portfolio(
    transaction_id: UUID, body: PortfolioChosenBody, cmd: Cmd
) -> PortfolioChosen:
    """„Aus welchem Portfolio?“ (phase 10 §7.47 12, D645): the depot a payout naming a clearing
    IBAN several depots share came from (transaction.portfolio_chosen; a later answer
    supersedes it), matched against that depot's legs at once. 404; 409 when the line is no
    such payout of that depot, or is linked already."""
    return cmd.run(choose_portfolio, transaction_id, body)


@router.post("/transactions/{transaction_id}/paid-out-from-depot")
def transaction_paid_out_from_depot(
    transaction_id: UUID, body: PaidOutFromDepotBody, cmd: Cmd, settings: SettingsDep
) -> TransactionAllocations:
    """„Aus eigenem Depot ausgezahlt“ (phase 10 §7.48, D646): the bank credit is booked as a
    transfer in from the chosen depot, its IBAN becomes an extra IBAN of every depot of that
    provider, the portfolio is recorded when several hold it, and it is matched at once. Answers
    with the line's panel. 404; 409 when the account is no depot or the line is no such payout
    (a debit, another kind of account, no IBAN or an own one, linked)."""
    return cmd.run(paid_out_from_depot, transaction_id, body, iban_key=settings.iban_hmac_key)


@router.post("/accounts/{account_id}/extra-ibans/{extra_id}/forget")
def account_extra_iban_forget(account_id: UUID, extra_id: UUID, cmd: Cmd) -> Account:
    """„Vergessen“ on a depot's extra (clearing) IBAN (phase 10 §7.47 2, D635): it is no own
    IBAN any more (append-only: removed_at and account.iban_removed), its rules are on again
    and the lines naming it that wait are matched again. 404 for one not in force."""
    return cmd.run(forget_extra_iban, account_id, extra_id)


@router.post("/accounts/{account_id}/iban")
def account_iban_confirm(
    account_id: UUID, body: ConfirmPaymentIbanBody, cmd: Cmd, store: StoreDep, settings: SettingsDep
) -> PaymentIbanConfirmed:
    """Confirm the IBAN a depot's cash statement prints (phase 6 step 4, D156 amended): read
    again from that import's original, stored masked + HMAC'd as the depot's IBAN, so a
    transfer from a bank account to it is linked (D162). 422 account.kind_not_available for an
    account that is no depot, statement.no_payment_iban for a statement that prints none; 404
    for an import of another account; 409 when another account has that IBAN. Every enabled
    learned rule on the IBAN is switched off, counted in rules_disabled."""
    return cmd.run(confirm_depot_iban, store, account_id, body, iban_key=settings.iban_hmac_key)


@router.get("/assets/etf")
def assets_etf(cmd: Cmd) -> EtfToday:
    """The Anlagen ETF tab: per depot account its funds at the newest stored daily price on
    today (Berlin time), valued as the Übersicht and the net worth value
    them (phase 10 D280: units, price with its source and day, value, „Kurs aus dem Bericht
    vom …“ for a fund no daily source prices), with the latest report's figures kept as the
    panel's check, and the depot's documents with the status of their reading. The mockup's
    two tax cards are phase 8 (D170) and carry no figure."""
    return cmd.read(etf_today, datetime.now(LOCAL_TIME_ZONE).date())


def _book_report_trades(ctx: CommandContext, account_id: UUID) -> depot.ReportTradesBooked:
    require(ctx.conn, get_account, EntityType.ACCOUNT, account_id)
    return depot.book_report_trades(ctx, account_id)


@router.post("/accounts/{account_id}/report-trades")
def account_report_trades(account_id: UUID, cmd: Cmd) -> depot.ReportTradesBooked:
    """„Umsätze aus dem Bericht buchen“ on the depot's holdings card (phase 6 D165 amended,
    15 Nov 2026): the trades of the depot's current reports' confirmed readings that no
    movement carries are booked from the report (units and amount, source report, the report
    as its document), in one transaction under the depot's lock, then the reports' prices that
    now agree are stored. A fund is booked only when its units then equal the latest report's
    (else named in left_out), and a row that cannot be read is left out (review of 15 Nov
    2026). The list is computed here again, never sent by the page. 404 for no such account,
    422 depot.account_required for an account that is no depot; nothing to book is
    booked=0."""
    return cmd.run(_book_report_trades, account_id)


@router.post("/depot/statement-trades/{transaction_id}/resolve")
def depot_statement_trade_resolve(
    transaction_id: UUID, body: depot.StatementTradeResolve, cmd: Cmd
) -> depot.StatementTradeResolved:
    """The card „Kontoauszug und Abrechnung weichen ab“ (phase 6 D292 amended (b), 23 Nov
    2026): `keep: statement` („Kontoauszug übernehmen“) supersedes the confirmation's or
    report's movement with the cash statement line's units and amount; `keep: document`
    („Abrechnung behalten“) supersedes it with an identical movement linked to the line.
    Either way the line is linked and the card goes; both rows stay, with their events. The
    pair is found again under the depot's lock, never sent by the page. 404 for no such line,
    409 when the line has no differing trade to decide."""
    return cmd.run(depot.resolve_statement_trade, transaction_id, body.keep)


def _import(
    ctx: CommandContext, store: BlobStore, account_id: UUID, data: bytes, **kwargs: Any
) -> tuple[StatementImport, bool]:
    """import_statement, and whether it created the import (the same bytes again return the
    existing one)."""
    imported = import_statement(ctx, store, account_id, data, **kwargs)
    return imported, imported.created_at == ctx.now


@router.post(
    "/accounts/{account_id}/imports",
    status_code=201,
    responses={200: {"model": StatementImport, "description": "These bytes were already imported"}},
)
async def account_import(
    account_id: UUID,
    file: Annotated[UploadFile, File()],
    cmd: Cmd,
    store: StoreDep,
    settings: SettingsDep,
    response: Response,
    pdf_password: Annotated[SecretStr | None, Form(max_length=256)] = None,
) -> StatementImport:
    """Import a camt.052/053 file, a ZIP of camt reports, a Sparkasse CSV-CAMT export, DKB's
    CSV export or, onto a credit card account, the card's PDF statement (phase 6 D176). The
    format is sniffed from the bytes. 201 with a new import, 200 with the existing one for
    the same bytes; 422 rule_violation with a statement.* code when the file cannot be
    imported (nothing is stored then); 413 / 415 as for POST /documents.

    `pdf_password`: optional one-time password to unlock a user-password-protected PDF in
    memory before storing or parsing it; never stored, logged, or echoed."""
    media_type = upload_media_type(file.content_type, settings.upload_media_types)
    data = await file.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise too_large()
    # Check workspace account existence (404) before spending work unlocking a PDF;
    # _import still re-reads the account with for_update=True inside cmd.run.
    await run_in_threadpool(cmd.read, require, get_account, EntityType.ACCOUNT, account_id)
    password = pdf_password.get_secret_value() if pdf_password is not None else None
    try:
        data = await run_in_threadpool(
            unlock_pdf_if_needed,
            data,
            media_type=media_type,
            password=password,
            max_bytes=settings.max_upload_bytes,
        )
    except PdfTooLargeError:
        raise too_large() from None
    imported, created = await run_in_threadpool(
        cmd.run,
        _import,
        store,
        account_id,
        data,
        media_type=media_type,
        iban_key=settings.iban_hmac_key,
        original_filename=file.filename or None,
    )
    if not created:
        response.status_code = 200
    return imported


def _imports(conn: Connection, account_id: UUID) -> list[StatementImport]:
    require(conn, get_account, EntityType.ACCOUNT, account_id)
    return list_imports(conn, account_id)


@router.get("/accounts/{account_id}/imports")
def account_imports(account_id: UUID, cmd: Cmd) -> list[StatementImport]:
    """Newest first."""
    return cmd.read(_imports, account_id)


@router.get("/accounts/{account_id}/month")
def account_month_get(
    account_id: UUID,
    cmd: Cmd,
    month: Annotated[str, Query(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")],
) -> AccountMonth:
    """Phase 10 D269: the month's balances, Eingänge and Ausgänge without the transfers
    between own accounts, the transfers, and how many lines are not yet booked; the running
    month to today (Berlin). 404 for another workspace's account; 422
    account.month_in_future for a month after the running one."""
    today = datetime.now(LOCAL_TIME_ZONE).date()
    return cmd.read(account_month, account_id, month, today)


def _transactions(conn: Connection, account_id: UUID, **filters: Any) -> list[Transaction]:
    require(conn, get_account, EntityType.ACCOUNT, account_id)
    return list_transactions(conn, account_id, **filters)


@router.get("/accounts/{account_id}/transactions")
def account_transactions(
    account_id: UUID,
    cmd: Cmd,
    import_id: UUID | None = None,
    booked_from: date | None = None,
    booked_to: date | None = None,
) -> list[Transaction]:
    """Newest booking day first; excluded duplicates included, flagged by
    excluded_as_duplicate_of. Filters: one import's lines, a booking-date range."""
    return cmd.read(
        _transactions,
        account_id,
        import_id=import_id,
        booked_from=booked_from,
        booked_to=booked_to,
    )
