"""Password-protected PDF uploads over HTTP (documents and account imports)."""

import io
import logging
from uuid import uuid4

import pytest
from api_support import create, ok
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen import canvas

from hausbuch.ai.documents import page_count
from hausbuch.api.routes import documents as documents_route
from hausbuch.services.pdf_unlock import PdfTooLargeError

pytestmark = pytest.mark.db


def _encrypted_pdf(text: str, password: str, *, algorithm: str = "AES-256") -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(72, 720, text)
    c.showPage()
    c.save()

    reader = PdfReader(io.BytesIO(buf.getvalue()))
    writer = PdfWriter()
    writer.append(reader)
    writer.encrypt(user_password=password, owner_password="owner-pw", algorithm=algorithm)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _post_document(client, data: bytes, *, password: str | None = None, filename: str = "lohn.pdf"):
    form = {"source": "upload", "ai": "false"}
    if password is not None:
        form["pdf_password"] = password
    return client.post(
        "/api/documents",
        files={"file": (filename, data, "application/pdf")},
        data=form,
    )


def _post_import(client, account_id: str, data: bytes, *, password: str | None = None):
    form = {}
    if password is not None:
        form["pdf_password"] = password
    return client.post(
        f"/api/accounts/{account_id}/imports",
        files={"file": ("statement.pdf", data, "application/pdf")},
        data=form,
    )


def test_documents_upload_unlocks_dedups_and_stores_nothing_on_failure(
    client_a, blob_store, caplog
):
    secret = "LohnSecret2026!"
    wrong = "WrongGuess987!"
    encrypted = _encrypted_pdf("Gehaltsabrechnung Dezember 2026", secret)
    blobs_before = list(blob_store.root.rglob("*")) if hasattr(blob_store, "root") else None

    # 1. Missing password -> 422 document.password_required, nothing persisted.
    res_missing = _post_document(client_a, encrypted)
    assert res_missing.status_code == 422
    body_missing = res_missing.json()
    assert body_missing["error"] == "rule_violation"
    assert body_missing["code"] == "document.password_required"
    assert ok(client_a.get("/api/documents")) == []
    if blobs_before is not None:
        assert list(blob_store.root.rglob("*")) == blobs_before

    # 2. Wrong password -> 422 document.password_wrong, nothing persisted or echoed/logged.
    with caplog.at_level(logging.DEBUG):
        res_wrong = _post_document(client_a, encrypted, password=wrong)
    assert res_wrong.status_code == 422
    body_wrong = res_wrong.json()
    assert body_wrong["error"] == "rule_violation"
    assert body_wrong["code"] == "document.password_wrong"
    assert wrong not in res_wrong.text
    assert wrong not in caplog.text
    assert secret not in caplog.text
    assert ok(client_a.get("/api/documents")) == []
    if blobs_before is not None:
        assert list(blob_store.root.rglob("*")) == blobs_before

    # 3. Right password -> 201, stored original is unencrypted and readable.
    with caplog.at_level(logging.DEBUG):
        res_ok = _post_document(client_a, encrypted, password=secret)
    doc = ok(res_ok, 201)
    assert secret not in res_ok.text
    assert secret not in caplog.text

    original = client_a.get(f"/api/documents/{doc['id']}/original")
    assert original.status_code == 200
    assert page_count(original.content) == 1
    reader = PdfReader(io.BytesIO(original.content))
    assert not reader.is_encrypted
    assert "Gehaltsabrechnung Dezember 2026" in (reader.pages[0].extract_text() or "")

    # 4. Uploading the exact same encrypted PDF again deduplicates to HTTP 200 (same id).
    res_dup = _post_document(client_a, encrypted, password=secret, filename="lohn-copy.pdf")
    assert res_dup.status_code == 200
    assert res_dup.json()["id"] == doc["id"]


def test_documents_upload_maps_pdf_too_large_to_413(client_a, monkeypatch):
    def too_big(*args, **kwargs):
        raise PdfTooLargeError()

    monkeypatch.setattr(documents_route, "unlock_pdf_if_needed", too_big)
    res = _post_document(client_a, b"%PDF-1.4 fake", password="pw")
    assert res.status_code == 413
    assert res.json()["error"] == "payload_too_large"


def test_account_import_checks_pdf_password_before_parsing(client_a, caplog):
    account = create(
        client_a,
        "/api/accounts",
        {
            "label": "Kreditkarte",
            "bank": "DKB",
            "iban": "DE50100000000000000001",
            "opening_balance": "0.00",
            "opening_balance_on": "2026-03-31",
        },
    )
    secret = "CardSecret2026!"
    wrong = "CardWrong456!"
    encrypted = _encrypted_pdf("Not a real bank statement", secret)

    res_missing = _post_import(client_a, account["id"], encrypted)
    assert res_missing.status_code == 422
    assert res_missing.json()["error"] == "rule_violation"
    assert res_missing.json()["code"] == "document.password_required"
    assert ok(client_a.get(f"/api/accounts/{account['id']}/imports")) == []
    assert ok(client_a.get("/api/documents")) == []

    with caplog.at_level(logging.DEBUG):
        res_wrong = _post_import(client_a, account["id"], encrypted, password=wrong)
    assert res_wrong.status_code == 422
    assert res_wrong.json()["error"] == "rule_violation"
    assert res_wrong.json()["code"] == "document.password_wrong"
    assert wrong not in res_wrong.text
    assert wrong not in caplog.text
    assert ok(client_a.get(f"/api/accounts/{account['id']}/imports")) == []
    assert ok(client_a.get("/api/documents")) == []

    # With the right password, unlocking succeeds and the statement parser rejects the content.
    res_unlocked = _post_import(client_a, account["id"], encrypted, password=secret)
    assert res_unlocked.status_code == 422
    assert res_unlocked.json()["code"] == "statement.unknown_format"
    assert secret not in res_unlocked.text


def test_account_import_returns_404_before_pdf_unlock(client_a):
    encrypted = _encrypted_pdf("Encrypted", "secret-pw")
    res = _post_import(client_a, str(uuid4()), encrypted)
    assert res.status_code == 404


def test_pdf_password_validation_and_empty_string(client_a):
    encrypted = _encrypted_pdf("Encrypted", "secret-pw")
    too_long = "x" * 257

    res_doc_long = _post_document(client_a, encrypted, password=too_long)
    assert res_doc_long.status_code == 422
    assert res_doc_long.json()["error"] == "validation"
    assert too_long not in res_doc_long.text

    res_doc_empty = _post_document(client_a, encrypted, password="")
    assert res_doc_empty.status_code == 422
    assert res_doc_empty.json()["error"] == "rule_violation"
    assert res_doc_empty.json()["code"] == "document.password_required"

    account = create(
        client_a,
        "/api/accounts",
        {
            "label": "Kreditkarte",
            "bank": "DKB",
            "iban": "DE50100000000000000001",
            "opening_balance": "0.00",
            "opening_balance_on": "2026-03-31",
        },
    )
    res_imp_long = _post_import(client_a, account["id"], encrypted, password=too_long)
    assert res_imp_long.status_code == 422
    assert res_imp_long.json()["error"] == "validation"
    assert too_long not in res_imp_long.text
