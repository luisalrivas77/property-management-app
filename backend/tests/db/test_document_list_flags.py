"""The Dokumente list's two flags (phase 10 §7.37, D506): `proposal_status` (the newest
proposal's status) and `waits_for_import` (a bank file the read refused, no import yet), served
on every row of the list from one query each, as hausbuch_app under RLS. Invented files only."""

import pytest
from sqlalchemy import event, text
from test_services_stored_statement import (
    _card,
    _card_bytes,
    _import_stored,
    _uploaded_and_refused,
)

from hausbuch.db.session import workspace_transaction
from hausbuch.schemas.enums import DocumentSource, ProposalStatus
from hausbuch.services import documents, proposals, statements

pytestmark = pytest.mark.db


@pytest.fixture
def hook_calls(monkeypatch) -> list:
    calls: list = []
    monkeypatch.setattr(
        statements, "_on_reconciled", lambda ctx, import_id: calls.append(import_id)
    )
    return calls


def _upload(run, blob_store, ws, name: str):
    return run(
        ws,
        documents.upload_document,
        blob_store,
        f"%PDF-1.4\n% {name}\n%%EOF\n".encode(),
        media_type="application/pdf",
        source=DocumentSource.UPLOAD,
        original_filename=name,
    )


def _items(read, ws):
    return {item.original_filename: item for item in read(ws, documents.list_document_items)}


def _set_status(app_engine, ws, proposal_id, status: str) -> None:
    with workspace_transaction(app_engine, ws) as conn:
        conn.execute(
            text(
                "UPDATE proposal SET status = :s, "
                "error_code = CASE WHEN :s = 'failed' THEN 'proposal.test' END WHERE id = :i"
            ),
            {"s": status, "i": proposal_id},
        )


def test_a_document_without_a_proposal_carries_neither_flag(
    run, read, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    _upload(run, blob_store, ws, "plain.pdf")
    item = _items(read, ws)["plain.pdf"]
    assert item.proposal_status is None
    assert item.waits_for_import is False


def test_the_newest_proposal_decides_the_status(
    run, read, app_engine, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    doc = _upload(run, blob_store, ws, "twice.pdf")
    other = _upload(run, blob_store, ws, "other.pdf")
    older = run(ws, proposals.request_read, doc.id)
    _set_status(app_engine, ws, older.id, ProposalStatus.FAILED.value)
    assert _items(read, ws)["twice.pdf"].proposal_status is ProposalStatus.FAILED
    # A later read: the failed one is no longer the document's state, the new one is.
    newer = run(ws, proposals.request_read, doc.id)
    assert newer.id != older.id
    assert _items(read, ws)["twice.pdf"].proposal_status is ProposalStatus.QUEUED
    _set_status(app_engine, ws, newer.id, ProposalStatus.READY.value)
    items = _items(read, ws)
    assert items["twice.pdf"].proposal_status is ProposalStatus.READY
    assert items["other.pdf"].proposal_status is None
    assert other.id != doc.id


def test_a_refused_bank_file_waits_for_an_import_until_it_is_imported(
    run, read, app_engine, blob_store, fresh_workspaces, tmp_path, hook_calls
):
    ws, _ = fresh_workspaces
    doc, _queued = _uploaded_and_refused(app_engine, blob_store, ws, tmp_path, _card_bytes())
    _upload(run, blob_store, ws, "plain.pdf")
    items = _items(read, ws)
    assert items["scan.pdf"].proposal_status is ProposalStatus.FAILED
    assert items["scan.pdf"].waits_for_import is True
    assert items["plain.pdf"].waits_for_import is False
    account = _card(run, ws)
    _import_stored(run, blob_store, ws, doc.id, account.id)
    assert _items(read, ws)["scan.pdf"].waits_for_import is False


def test_the_flags_cost_the_same_queries_for_more_documents(
    run, read, app_engine, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces

    def queries_of_a_read() -> int:
        seen: list[str] = []

        def count(conn, cursor, statement, parameters, context, executemany):
            seen.append(statement)

        event.listen(app_engine, "before_cursor_execute", count)
        try:
            read(ws, documents.list_document_items)
        finally:
            event.remove(app_engine, "before_cursor_execute", count)
        return len(seen)

    for index in range(2):
        _upload(run, blob_store, ws, f"a{index}.pdf")
    few = queries_of_a_read()
    for index in range(8):
        _upload(run, blob_store, ws, f"b{index}.pdf")
    assert queries_of_a_read() == few
