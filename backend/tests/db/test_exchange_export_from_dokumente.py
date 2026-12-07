"""An exchange's export uploaded through Dokumente is read onto its account from the stored file
(docs/phases/phase-6.md §19, D428–D430; 7 Dec 2026). The read still stops before the model
(proposal.exchange_export_not_read, D166); what follows is new: the document offers „Auf Konto
importieren“ onto the exchange's account (the only one pre-selected, read at once by the job,
D429), „Konto anlegen und einlesen“ when the exchange has no account yet, and the same dedup as an
upload on the account page. Invented files only (tests/fixtures/phase6/)."""

import threading

import pytest
from db.test_exchange_export_not_read import (
    BINANCE,
    BISON_TEXT,
    SPOT,
    T0,
    TRANSACTIONS,
    WITHDRAWALS,
    _read_failed,
    _run_read,
    _upload_through_dokumente,
)
from db.test_services_exchange_import import _exchange, _zip
from sqlalchemy import func, select

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import asset_movement as movement_table
from hausbuch.db.tables import movement_import as import_table
from hausbuch.rules import errors as E
from hausbuch.rules.errors import RuleError
from hausbuch.schemas.bank import ExchangeAccountBody, ExchangeFileKind
from hausbuch.schemas.enums import ActorType, ProposalStatus
from hausbuch.services import proposals
from hausbuch.services.context import Actor, new_command
from hausbuch.services.exchange import stored

pytestmark = pytest.mark.db

BISON_FILE = (BISON_TEXT.encode(), "text/csv")


def _stopped(app_engine, blob_store, ws, tmp_path, data, media_type):
    doc, queued = _upload_through_dokumente(app_engine, blob_store, ws, data, media_type)
    _run_read(app_engine, blob_store, ws, tmp_path, doc, queued)
    return doc, queued


def _offer(read, blob_store, ws, doc_id):
    return read(ws, stored.exchange_offer, blob_store, doc_id)


def _count(read, ws, table, **where):
    def query(conn):
        q = select(func.count()).select_from(table)
        for column, value in where.items():
            q = q.where(table.c[column] == value)
        return conn.execute(q).scalar_one()

    return read(ws, query)


def test_the_stop_code_is_the_one_proposals_writes():
    assert stored.EXCHANGE_EXPORT_NOT_READ == proposals.PROPOSAL_EXCHANGE_EXPORT_NOT_READ


def test_no_account_offers_konto_anlegen_und_einlesen(
    run, read, app_engine, blob_store, fresh_workspaces, tmp_path
):
    ws, _ = fresh_workspaces
    doc, queued = _stopped(app_engine, blob_store, ws, tmp_path, *BISON_FILE)
    offer = _offer(read, blob_store, ws, doc.id)
    assert offer.provider == "BISON"
    assert offer.kind is ExchangeFileKind.TRANSACTIONS
    assert offer.candidates == [] and offer.can_create

    created = run(
        ws,
        stored.create_account_from_export,
        blob_store,
        doc.id,
        ExchangeAccountBody(label="BISON"),
        now=T0,
    )
    assert created.account.kind == "exchange" and created.account.provider == "BISON"
    assert created.upload.movement_import.document_id == doc.id
    assert _read_failed(read, ws) == []  # the card left Zu prüfen
    with workspace_transaction(app_engine, ws) as conn:
        assert proposals.get_proposal(conn, queued.id).status is ProposalStatus.SUPERSEDED
    assert _offer(read, blob_store, ws, doc.id) is None
    with pytest.raises(RuleError) as again:
        body = ExchangeAccountBody(label="x")
        run(ws, stored.create_account_from_export, blob_store, doc.id, body)
    assert again.value.code == E.EXCHANGE_NO_ACCOUNT_OFFER
    assert _count(read, ws, account_table, kind="exchange") == 1


def test_the_job_reads_it_onto_the_only_account_of_its_exchange(
    run, read, app_engine, blob_store, fresh_workspaces, tmp_path
):
    """D429: with one BISON account, nothing to click; another exchange's account is no
    candidate."""
    ws, _ = fresh_workspaces
    _exchange(run, ws, provider="Binance")
    account = _exchange(run, ws, provider="BISON")
    doc, queued = _stopped(app_engine, blob_store, ws, tmp_path, *BISON_FILE)
    assert _read_failed(read, ws) == []
    with workspace_transaction(app_engine, ws) as conn:
        assert proposals.get_proposal(conn, queued.id).status is ProposalStatus.SUPERSEDED
    assert _count(read, ws, import_table, account_id=account.id, document_id=doc.id) == 1
    assert _offer(read, blob_store, ws, doc.id) is None


def test_several_accounts_the_person_picks_and_the_same_file_imports_nothing_twice(
    run, read, app_engine, blob_store, fresh_workspaces, tmp_path
):
    ws, _ = fresh_workspaces
    first = _exchange(run, ws, provider="BISON", label="BISON A")
    _exchange(run, ws, provider="BISON", label="BISON B")
    doc, _ = _stopped(app_engine, blob_store, ws, tmp_path, *BISON_FILE)
    offer = _offer(read, blob_store, ws, doc.id)
    assert [c.label for c in offer.candidates] == ["BISON A", "BISON B"]
    assert offer.suggested_account_id is None and not offer.can_create
    assert len(_read_failed(read, ws)) == 1

    upload = run(ws, stored.import_stored_export, blob_store, doc.id, first.id, now=T0)
    rows = _count(read, ws, movement_table, account_id=first.id)
    assert upload.movement_import.rows_new == rows > 0
    assert _read_failed(read, ws) == []
    again = run(ws, stored.import_stored_export, blob_store, doc.id, first.id, now=T0)
    assert again.movement_import.id == upload.movement_import.id
    assert _count(read, ws, movement_table, account_id=first.id) == rows


def test_another_exchanges_account_is_refused_and_nothing_is_written(
    run, read, app_engine, blob_store, fresh_workspaces, tmp_path
):
    ws, _ = fresh_workspaces
    binance = _exchange(run, ws, provider="Binance")
    doc, _ = _stopped(app_engine, blob_store, ws, tmp_path, *BISON_FILE)
    with pytest.raises(RuleError) as refused:
        run(ws, stored.import_stored_export, blob_store, doc.id, binance.id, now=T0)
    assert refused.value.code == E.EXCHANGE_ACCOUNT_MISMATCH
    assert len(_read_failed(read, ws)) == 1


def test_a_spot_history_offers_nothing_to_import(
    read, app_engine, blob_store, fresh_workspaces, tmp_path
):
    ws, _ = fresh_workspaces
    doc, _ = _stopped(app_engine, blob_store, ws, tmp_path, _zip(SPOT), "application/zip")
    offer = _offer(read, blob_store, ws, doc.id)
    assert offer.kind is ExchangeFileKind.SPOT_HISTORY and offer.provider == "Binance"
    assert offer.candidates == [] and not offer.can_create


def test_a_withdrawal_history_needs_an_account_and_never_creates_one(
    run, read, app_engine, blob_store, fresh_workspaces, tmp_path
):
    """D430: the withdrawal history completes a Binance account's withdrawals; it is offered
    onto that account once the transaction history is in, and never creates an account."""
    ws, _ = fresh_workspaces
    doc, _ = _stopped(app_engine, blob_store, ws, tmp_path, WITHDRAWALS.encode(), "text/csv")
    offer = _offer(read, blob_store, ws, doc.id)
    assert offer.kind is ExchangeFileKind.WITHDRAWALS
    assert offer.candidates == [] and not offer.can_create

    account = _exchange(run, ws, provider="Binance")
    with pytest.raises(RuleError) as first:
        run(ws, stored.import_stored_export, blob_store, doc.id, account.id, now=T0)
    assert first.value.code == E.EXCHANGE_TRANSACTIONS_FIRST
    run(
        ws,
        stored.import_stored_export,
        blob_store,
        _stopped(app_engine, blob_store, ws, tmp_path, _zip(TRANSACTIONS), "application/zip")[0].id,
        account.id,
        now=T0,
    )
    run(ws, stored.import_stored_export, blob_store, doc.id, account.id, now=T0)
    assert _offer(read, blob_store, ws, doc.id) is None  # its stop superseded
    assert BINANCE.never_stored.user_id  # the fixture's User ID, never in an offer


def test_two_simultaneous_konto_anlegen_create_one_account(
    read, app_engine, blob_store, fresh_workspaces, tmp_path
):
    """Review of §19: the second call waits for the first's workspace lock, then sees its
    account and is refused (exchange.no_account_offer); one exchange account, one import."""
    ws, _ = fresh_workspaces
    doc, _ = _stopped(app_engine, blob_store, ws, tmp_path, *BISON_FILE)
    actor = Actor(ActorType.USER, "user:test")
    second: dict = {}

    def other_call():
        try:
            with workspace_transaction(app_engine, ws) as conn:
                ctx = new_command(conn, ws, actor, now=T0)
                stored.create_account_from_export(
                    ctx, blob_store, doc.id, ExchangeAccountBody(label="BISON 2")
                )
        except RuleError as refused:
            second["code"] = refused.code

    with workspace_transaction(app_engine, ws) as conn:
        ctx = new_command(conn, ws, actor, now=T0)
        stored.create_account_from_export(
            ctx, blob_store, doc.id, ExchangeAccountBody(label="BISON")
        )
        waiting = threading.Thread(target=other_call)
        waiting.start()
        waiting.join(timeout=2)
        assert waiting.is_alive()  # blocked on the lock until this transaction commits
    waiting.join(timeout=30)
    assert not waiting.is_alive()
    assert second == {"code": E.EXCHANGE_NO_ACCOUNT_OFFER}
    assert _count(read, ws, account_table, kind="exchange") == 1
    assert _count(read, ws, import_table) == 1
