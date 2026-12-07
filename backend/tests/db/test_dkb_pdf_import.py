"""DKB's PDF statement imported (phase 6 §19 (b), D431–D434): onto the account holding its
IBAN, straight from Dokumente without the model; its overlap with a DKB CSV of the same account
booked once (D433, either order); and a statement whose AI reading gave no bookings shown in
Zu prüfen and on its page, with „Auf Konto importieren“ when Hausbuch reads the file itself
(D434). Invented data only (tests/fixtures/phase6/dkb_pdf.yaml)."""

import io
import zipfile
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from db.db_support import TEST_IBAN_KEY
from sqlalchemy import insert, select, text, update
from test_dkb_pdf import DKB, draw
from test_jobs_document_read import _settings as _test_settings

from hausbuch.ai.fake import FakeModelClient
from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import ai_call as ai_call_table
from hausbuch.db.tables import document as document_table
from hausbuch.db.tables import proposal as proposal_table
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.jobs.document_read import JobDeps, run_document_read
from hausbuch.rules import statements as rules
from hausbuch.rules.errors import RuleError
from hausbuch.schemas.api import InboxItemKind
from hausbuch.schemas.bank import AccountCreate, StatementAccountBody, StatementFormat
from hausbuch.schemas.enums import (
    AccountPurpose,
    ActorType,
    DocumentSource,
    ImportStatus,
    ProposalStatus,
)
from hausbuch.services import documents, proposals, review, statements
from hausbuch.services.accounts import create_account, create_account_from_statement
from hausbuch.services.context import Actor, new_command
from hausbuch.services.statements import import_statement

T0 = datetime(2025, 4, 15, 18, 0, tzinfo=UTC)
IBAN = "DE91100000000123456789"
PDF = draw(DKB.case_pages("two_pages_and_the_rechnungsabschluss"))
# The same account's CSV export for 17–20 March: two of the PDF's bookings, with IBAN-less clean
# names where the PDF prints merchant strings, so D22 cannot see they are the same.
CSV = (
    '﻿"Girokonto";"DE91 1000 0000 0123 4567 89"\n""\n'
    '"Kontostand vom 20.03.2025:";"2.400,16 €"\n""\n'
    '"Buchungsdatum";"Wertstellung";"Status";"Zahlungspflichtige*r";"Zahlungsempfänger*in";'
    '"Verwendungszweck";"Umsatztyp";"IBAN";"Betrag (€)";"Gläubiger-ID";"Mandatsreferenz";'
    '"Kundenreferenz"\n'
    '"20.03.25";"20.03.25";"Gebucht";"Owner A";"Muster Versicherung AG";"Vertrag V-0000001";'
    '"Ausgang";"DE45100000000000003001";"-87,50";"";"";""\n'
    '"17.03.25";"17.03.25";"Gebucht";"Owner A";"Beispiel Markt";"Kartenzahlung";"Ausgang";"";'
    '"-12,34";"";"";""\n'
).encode()


@pytest.fixture(autouse=True)
def _no_matching(monkeypatch):
    monkeypatch.setattr(statements, "_on_reconciled", lambda ctx, import_id: None)


def _account(run, ws):
    data = AccountCreate(
        label="Girokonto DKB",
        bank="DKB",
        iban=IBAN,
        opening_balance=Decimal("2500.00"),
        opening_balance_on=date(2025, 3, 14),
        purpose=AccountPurpose.PRIVATE,
        provider="DKB",
    )
    return run(ws, create_account, data, iban_key=TEST_IBAN_KEY, now=T0)


def _import(run, blob_store, ws, account_id, data, media_type, n=0):
    return run(
        ws,
        import_statement,
        blob_store,
        account_id,
        data,
        media_type=media_type,
        iban_key=TEST_IBAN_KEY,
        original_filename="auszug",
        now=T0 + timedelta(minutes=n),
    )


def _amounts(read, ws, account_id) -> list[Decimal]:
    rows = read(
        ws,
        lambda conn: conn.execute(
            select(transaction_table.c.amount).where(transaction_table.c.account_id == account_id)
        ).all(),
    )
    return sorted(r.amount for r in rows)


def test_the_pdf_imports_onto_its_account_and_reconciles(run, read, blob_store, fresh_workspaces):
    ws, _ = fresh_workspaces
    account = _account(run, ws)
    imported = _import(run, blob_store, ws, account.id, PDF, "application/pdf")
    assert imported.format is StatementFormat.DKB_PDF
    assert imported.status is ImportStatus.RECONCILED
    assert (imported.lines_total, imported.lines_new) == (8, 8)
    again = _import(run, blob_store, ws, account.id, PDF, "application/pdf", 1)
    assert again.id == imported.id  # the same file twice imports nothing twice (D9)


def test_the_pdf_after_the_csv_books_the_overlap_once(run, read, blob_store, fresh_workspaces):
    ws, _ = fresh_workspaces
    account = _account(run, ws)
    _import(run, blob_store, ws, account.id, CSV, "text/csv")
    pdf = _import(run, blob_store, ws, account.id, PDF, "application/pdf", 1)
    assert (pdf.lines_total, pdf.lines_new, pdf.lines_skipped) == (8, 6, 2)
    assert pdf.status is ImportStatus.RECONCILED
    amounts = _amounts(read, ws, account.id)
    assert len(amounts) == 8 and sum(amounts) == Decimal("1673.87")


def test_the_csv_after_the_pdf_books_nothing_twice(run, read, blob_store, fresh_workspaces):
    ws, _ = fresh_workspaces
    account = _account(run, ws)
    _import(run, blob_store, ws, account.id, PDF, "application/pdf")
    csv = _import(run, blob_store, ws, account.id, CSV, "text/csv", 1)
    assert (csv.lines_total, csv.lines_new, csv.lines_skipped) == (2, 0, 2)
    assert len(_amounts(read, ws, account.id)) == 8


def _upload(app_engine, blob_store, ws, data: bytes):
    actor = Actor(ActorType.USER, "user:test")
    with workspace_transaction(app_engine, ws) as conn:
        ctx = new_command(conn, ws, actor, now=T0)
        doc = documents.upload_document(
            ctx, blob_store, data, media_type="application/pdf", source=DocumentSource.UPLOAD
        )
    return doc


def test_a_pdf_uploaded_in_dokumente_goes_onto_its_account_without_the_model(
    run, read, app_engine, blob_store, fresh_workspaces, tmp_path
):
    ws, _ = fresh_workspaces
    account = _account(run, ws)
    doc = _upload(app_engine, blob_store, ws, PDF)
    with workspace_transaction(app_engine, ws) as conn:
        ctx = new_command(conn, ws, Actor(ActorType.USER, "user:test"), now=T0)
        queued = proposals.request_read(ctx, doc.id)
    client = FakeModelClient([])
    deps = JobDeps(
        engine=app_engine,
        settings=_test_settings(tmp_path),
        blob_store=blob_store,
        model_client=client,
        clock=lambda: T0,
    )
    try:
        run_document_read(
            deps, workspace_id=ws, document_id=doc.id, proposal_id=queued.id, attempt=0
        )
    finally:
        with app_engine.begin() as conn:
            conn.execute(text("DELETE FROM procrastinate_jobs WHERE task_name = 'document_read'"))
    assert client.requests == []
    with workspace_transaction(app_engine, ws) as conn:
        assert conn.execute(select(ai_call_table.c.id)).all() == []
        imports = statements.list_imports(conn, account.id)
        assert proposals.get_proposal(conn, queued.id).status is ProposalStatus.SUPERSEDED
        kinds = [i.kind for i in review.inbox(conn)]
    assert [(i.document_id, i.format) for i in imports] == [(doc.id, StatementFormat.DKB_PDF)]
    assert InboxItemKind.READ_FAILED not in kinds


def _ai_read_statement(
    app_engine, ws, document_id, status: ProposalStatus = ProposalStatus.REJECTED
) -> None:
    """The model's reading of a statement before §19: kind statement, period and balances,
    no booking (the extract prompt has no room for a list); decided unless `status` is
    ready (the live one was applied)."""
    decided = status in (ProposalStatus.APPLIED, ProposalStatus.REJECTED)
    with workspace_transaction(app_engine, ws) as conn:
        conn.execute(
            insert(proposal_table).values(
                workspace_id=ws,
                document_id=document_id,
                status=status.value,
                kind="statement",
                decided_at=T0 if decided else None,
                created_at=T0,
                updated_at=T0,
            )
        )


def test_a_statement_read_without_bookings_says_so_and_offers_the_import(
    run, app_engine, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    account = _account(run, ws)
    doc = _upload(app_engine, blob_store, ws, PDF)
    _ai_read_statement(app_engine, ws, doc.id)
    with workspace_transaction(app_engine, ws) as conn:
        items = [i for i in review.inbox(conn) if i.kind is InboxItemKind.STATEMENT_NO_BOOKINGS]
        flagged = statements.statement_without_bookings(conn, doc.id)
        offer = statements.statement_offer(conn, blob_store, doc.id, iban_key=TEST_IBAN_KEY)
    assert [i.document_id for i in items] == [doc.id]
    assert items[0].reasoning and items[0].question
    assert flagged
    assert offer is not None and offer.suggested_account_id == account.id
    run(
        ws,
        statements.import_stored_statement,
        blob_store,
        doc.id,
        account.id,
        iban_key=TEST_IBAN_KEY,
    )
    with workspace_transaction(app_engine, ws) as conn:
        kinds = [i.kind for i in review.inbox(conn)]
        assert not statements.statement_without_bookings(conn, doc.id)
    assert InboxItemKind.STATEMENT_NO_BOOKINGS not in kinds


def test_a_statement_of_another_bank_is_flagged_without_an_offer(
    app_engine, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    doc = _upload(app_engine, blob_store, ws, draw(["Kontoauszug\nSparkasse Beispiel"]))
    _ai_read_statement(app_engine, ws, doc.id)
    with workspace_transaction(app_engine, ws) as conn:
        kinds = [i.kind for i in review.inbox(conn)]
        offer = statements.statement_offer(conn, blob_store, doc.id, iban_key=TEST_IBAN_KEY)
    assert InboxItemKind.STATEMENT_NO_BOOKINGS in kinds
    assert offer is None


def test_the_bank_syncs_own_pdfs_and_other_readings_are_never_flagged(
    app_engine, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    doc = _upload(app_engine, blob_store, ws, draw(["Rechnung Nr. 1"]))
    with workspace_transaction(app_engine, ws) as conn:
        conn.execute(
            insert(proposal_table).values(
                workspace_id=ws,
                document_id=doc.id,
                status=ProposalStatus.READY.value,
                kind="invoice",
                created_at=T0,
                updated_at=T0,
            )
        )
        assert not statements.statement_without_bookings(conn, doc.id)
        assert statements.no_bookings_inbox_items(conn) == []


def _csv_with(*rows: str) -> bytes:
    """The CSV head above with these rows (DKB's columns, newest first)."""
    head = CSV.decode().split('"Kundenreferenz"\n')[0] + '"Kundenreferenz"\n'
    return (head + "".join(rows)).encode()


DEBIT_1104 = (
    '"11.04.25";"11.04.25";"Gebucht";"Owner A";"Beispieldepot AG";"Sparplan";"Ausgang";'
    '"DE45100000000000003001";"-250,00";"";"";""\n'
)


def _debits_on(read, ws, account_id, day: date, amount: Decimal) -> int:
    return read(
        ws,
        lambda conn: len(
            conn.execute(
                select(transaction_table.c.id).where(
                    transaction_table.c.account_id == account_id,
                    transaction_table.c.booking_date == day,
                    transaction_table.c.amount == amount,
                    transaction_table.c.excluded_as_duplicate_of.is_(None),
                )
            ).all()
        ),
    )


def test_a_csv_line_stored_by_its_hash_spends_no_match(run, read, blob_store, fresh_workspaces):
    """CSV 1 holds one of two equal debits, the PDF both (one covered, one booked), CSV 2 both:
    its first is skipped by its hash, its second covered by the PDF's; the day keeps two."""
    ws, _ = fresh_workspaces
    account = _account(run, ws)
    _import(run, blob_store, ws, account.id, _csv_with(DEBIT_1104), "text/csv")
    pdf = _import(run, blob_store, ws, account.id, PDF, "application/pdf", 1)
    assert pdf.lines_skipped == 1
    both = _csv_with(DEBIT_1104, DEBIT_1104)
    again = _import(run, blob_store, ws, account.id, both, "text/csv", 2)
    assert (again.lines_total, again.lines_new) == (2, 0)
    assert _debits_on(read, ws, account.id, date(2025, 4, 11), Decimal("-250.00")) == 2


def test_an_unbalanced_pdf_is_refused_whole(run, read, blob_store, fresh_workspaces):
    """D431 amended (7 Dec 2026): a PDF whose lines disagree with its own totals stores no
    import and no line, so the CSV of the period then books in full."""
    ws, _ = fresh_workspaces
    account = _account(run, ws)
    unbalanced = draw(DKB.case_pages("totals_count_disagrees"))
    with pytest.raises(RuleError) as refused:
        _import(run, blob_store, ws, account.id, unbalanced, "application/pdf")
    assert refused.value.code == rules.PDF_UNBALANCED
    assert _amounts(read, ws, account.id) == []
    assert read(ws, lambda conn: statements.list_imports(conn, account.id)) == []
    csv = _import(run, blob_store, ws, account.id, CSV, "text/csv", 1)
    assert (csv.lines_total, csv.lines_new) == (2, 2)


def test_konto_anlegen_und_einlesen_from_a_flagged_pdf(
    run, app_engine, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    doc = _upload(app_engine, blob_store, ws, PDF)
    _ai_read_statement(app_engine, ws, doc.id)
    with workspace_transaction(app_engine, ws) as conn:
        offer = statements.statement_offer(conn, blob_store, doc.id, iban_key=TEST_IBAN_KEY)
    assert offer is not None and offer.new_account is not None and offer.candidates == []
    created = run(
        ws,
        create_account_from_statement,
        blob_store,
        doc.id,
        StatementAccountBody(label="Girokonto DKB", bank="DKB", provider="DKB"),
        iban_key=TEST_IBAN_KEY,
    )
    imported = created.statement_import
    assert imported.format is StatementFormat.DKB_PDF
    assert imported.status is ImportStatus.RECONCILED
    with workspace_transaction(app_engine, ws) as conn:
        assert not statements.statement_without_bookings(conn, doc.id)


@pytest.mark.parametrize("case", ["bank_sync", "subtype"])
def test_bank_sync_pdfs_and_typed_statements_are_never_flagged(
    case, app_engine, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    doc = _upload(app_engine, blob_store, ws, draw([f"Kontoauszug {case}"]))
    _ai_read_statement(app_engine, ws, doc.id)
    with workspace_transaction(app_engine, ws) as conn:
        assert statements.statement_without_bookings(conn, doc.id)
        values = (
            {"source": DocumentSource.BANK_SYNC.value}
            if case == "bank_sync"
            else {"type": "statement", "subtype": "exchange_export"}
        )
        conn.execute(update(document_table).where(document_table.c.id == doc.id).values(values))
        assert not statements.statement_without_bookings(conn, doc.id)
        assert statements.no_bookings_inbox_items(conn) == []


def _camt_zip(entries: list[tuple[str, str, str]]) -> bytes:
    """The bank sync's archive: one camt.053 of the account, entries (reference, day, amount)."""
    rows = "".join(
        f'<Ntry><Amt Ccy="EUR">{abs(Decimal(amount))}</Amt>'
        f"<CdtDbtInd>{'CRDT' if Decimal(amount) > 0 else 'DBIT'}</CdtDbtInd><Sts>BOOK</Sts>"
        f"<BookgDt><Dt>{day}</Dt></BookgDt><ValDt><Dt>{day}</Dt></ValDt>"
        f"<AcctSvcrRef>{ref}</AcctSvcrRef>"
        f"<NtryDtls><TxDtls><RmtInf><Ustrd>{ref}</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>"
        for ref, day, amount in entries
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt>'
        "<GrpHdr><MsgId>M</MsgId><CreDtTm>2025-04-15T06:00:00</CreDtTm></GrpHdr><Stmt>"
        f"<Id>S-1</Id><Acct><Id><IBAN>{IBAN}</IBAN></Id><Ccy>EUR</Ccy></Acct>{rows}"
        "</Stmt></BkToCstmrStmt></Document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("camt053.xml", xml)
    return buffer.getvalue()


def test_the_sync_preview_counts_what_the_import_would_store(
    run, read, blob_store, fresh_workspaces
):
    """D433 in preview_import (D127): a camt archive over a period a DKB PDF holds is
    nothing new, so the sync stores no file; a line the PDF lacks still counts."""
    ws, _ = fresh_workspaces
    account = _account(run, ws)
    _import(run, blob_store, ws, account.id, PDF, "application/pdf")
    held = [("C1", "2025-03-17", "-12.34"), ("C2", "2025-03-20", "-87.50")]

    def preview(entries):
        return read(
            ws,
            lambda conn: statements.preview_import(
                conn, account.id, _camt_zip(entries), iban_key=TEST_IBAN_KEY
            ),
        )

    assert (preview(held).lines_total, preview(held).lines_new) == (2, 0)
    assert preview([*held, ("C3", "2025-03-21", "-3.10")]).lines_new == 1


def test_a_ready_reading_keeps_its_one_card(app_engine, blob_store, fresh_workspaces):
    """One card per document: while the reading is still ready, its proposal card stands
    for it; the page already says it holds no booking."""
    ws, _ = fresh_workspaces
    doc = _upload(app_engine, blob_store, ws, PDF)
    _ai_read_statement(app_engine, ws, doc.id, ProposalStatus.READY)
    with workspace_transaction(app_engine, ws) as conn:
        assert statements.statement_without_bookings(conn, doc.id)
        assert statements.no_bookings_inbox_items(conn) == []
        kinds = [i.kind for i in review.inbox(conn) if i.document_id == doc.id]
    assert kinds == [InboxItemKind.PROPOSAL]


def test_an_unbalanced_pdf_read_by_the_model_says_why_it_is_not_offered(
    app_engine, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    doc = _upload(app_engine, blob_store, ws, draw(DKB.case_pages("closing_disagrees")))
    _ai_read_statement(app_engine, ws, doc.id)
    with workspace_transaction(app_engine, ws) as conn:
        offer = statements.statement_offer(conn, blob_store, doc.id, iban_key=TEST_IBAN_KEY)
        error = statements.refused_statement_error(conn, blob_store, doc.id)
        cards = statements.no_bookings_inbox_items(conn)
    assert offer is None
    assert error == rules.PDF_UNBALANCED
    assert [c.document_id for c in cards] == [doc.id]


def test_a_stored_file_is_read_once(app_engine, blob_store, fresh_workspaces, monkeypatch):
    """A stored original never changes: its reading is kept per workspace and SHA-256."""
    ws, _ = fresh_workspaces
    doc = _upload(app_engine, blob_store, ws, PDF)
    _ai_read_statement(app_engine, ws, doc.id)
    reads = []
    real = statements.parse_statement
    monkeypatch.setattr(
        statements, "parse_statement", lambda data, media: reads.append(1) or real(data, media)
    )
    with workspace_transaction(app_engine, ws) as conn:
        for _ in range(3):
            assert statements.statement_offer(conn, blob_store, doc.id, iban_key=TEST_IBAN_KEY)
    assert len(reads) <= 1  # none when an earlier test of this worker read the same bytes
