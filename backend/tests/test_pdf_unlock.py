"""Unit tests for in-memory PDF unlocking on upload (services/pdf_unlock.py)."""

import io
import logging

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DictionaryObject,
    NameObject,
    StreamObject,
    TextStringObject,
)
from reportlab.pdfgen import canvas

from hausbuch.ai.documents import MAX_TOTAL_PAGES
from hausbuch.rules.errors import (
    AI_TOO_MANY_PAGES,
    AI_UNREADABLE,
    DOCUMENT_PASSWORD_REQUIRED,
    DOCUMENT_PASSWORD_WRONG,
    RuleError,
)
from hausbuch.services import pdf_unlock
from hausbuch.services.pdf_unlock import PdfTooLargeError, unlock_pdf_if_needed


def _make_text_pdf(text: str, *, pages: int = 1) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    for i in range(pages):
        c.drawString(72, 720, f"{text} (page {i + 1})")
        c.showPage()
    c.save()
    return buf.getvalue()


def _encrypt_pdf(
    data: bytes,
    *,
    user_password: str,
    owner_password: str = "owner-only-secret",
    algorithm: str = "AES-256",
) -> bytes:
    reader = PdfReader(io.BytesIO(data))
    writer = PdfWriter()
    writer.append(reader)
    writer.encrypt(
        user_password=user_password,
        owner_password=owner_password,
        algorithm=algorithm,
    )
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _extract_text(data: bytes) -> str:
    reader = PdfReader(io.BytesIO(data))
    assert not reader.is_encrypted
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def test_unencrypted_pdf_is_returned_unchanged():
    raw = _make_text_pdf("Hello Hausbuch")
    assert (
        unlock_pdf_if_needed(raw, media_type="application/pdf", password=None, max_bytes=10**6)
        == raw
    )


def test_non_pdf_media_type_is_returned_unchanged():
    encrypted = _encrypt_pdf(_make_text_pdf("Secret"), user_password="pw")
    assert (
        unlock_pdf_if_needed(encrypted, media_type="image/png", password=None, max_bytes=10**6)
        == encrypted
    )


def test_malformed_pdf_bytes_are_returned_unchanged():
    dummy = b"%PDF-1.4 fake"
    assert (
        unlock_pdf_if_needed(dummy, media_type="application/pdf", password=None, max_bytes=10**6)
        == dummy
    )


def test_owner_only_encrypted_pdf_is_returned_unchanged():
    owner_only = _encrypt_pdf(_make_text_pdf("Signed notice"), user_password="")
    result = unlock_pdf_if_needed(
        owner_only, media_type="application/pdf", password=None, max_bytes=10**6
    )
    assert result == owner_only


@pytest.mark.parametrize("algorithm", ["RC4-128", "AES-128", "AES-256"])
def test_encrypted_pdf_requires_checks_and_unlocks_deterministically(algorithm, caplog):
    secret = f"TopSecret-{algorithm}-123"
    wrong = f"WrongPass-{algorithm}-999"
    encrypted = _encrypt_pdf(
        _make_text_pdf(f"Payslip {algorithm}"), user_password=secret, algorithm=algorithm
    )

    for missing in (None, ""):
        with pytest.raises(RuleError) as exc:
            unlock_pdf_if_needed(
                encrypted, media_type="application/pdf", password=missing, max_bytes=10**6
            )
        assert exc.value.code == DOCUMENT_PASSWORD_REQUIRED

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(RuleError) as exc:
            unlock_pdf_if_needed(
                encrypted, media_type="application/pdf", password=wrong, max_bytes=10**6
            )
        assert exc.value.code == DOCUMENT_PASSWORD_WRONG
        assert wrong not in str(exc.value)
        assert secret not in str(exc.value)
    assert wrong not in caplog.text
    assert secret not in caplog.text

    unlocked_1 = unlock_pdf_if_needed(
        encrypted, media_type="application/pdf", password=secret, max_bytes=10**6
    )
    unlocked_2 = unlock_pdf_if_needed(
        encrypted, media_type="application/pdf", password=secret, max_bytes=10**6
    )
    assert unlocked_1 == unlocked_2
    assert f"Payslip {algorithm}" in _extract_text(unlocked_1)


def test_clone_preserves_metadata_xmp_attachment_outline_and_acroform():
    base = PdfReader(io.BytesIO(_make_text_pdf("ZUGFeRD Invoice")))
    writer = PdfWriter()
    writer.append(base)
    writer.add_metadata({"/Title": "Rechnung 2026-01", "/Author": "Muster GmbH"})
    writer.add_attachment("factur-x.xml", b"<rsm:CrossIndustryInvoice/>")
    writer.add_outline_item("Summary", 0)
    xmp = StreamObject()
    xmp._data = b"<x:xmpmeta><dc:title>Rechnung 2026-01</dc:title></x:xmpmeta>"
    xmp[NameObject("/Type")] = NameObject("/Metadata")
    xmp[NameObject("/Subtype")] = NameObject("/XML")
    writer._root_object[NameObject("/Metadata")] = writer._add_object(xmp)
    field = writer._add_object(
        DictionaryObject(
            {
                NameObject("/FT"): NameObject("/Tx"),
                NameObject("/T"): TextStringObject("invoice_number"),
                NameObject("/V"): TextStringObject("RE-2026-001"),
            }
        )
    )
    acro = DictionaryObject({NameObject("/Fields"): ArrayObject([field])})
    writer._root_object[NameObject("/AcroForm")] = writer._add_object(acro)
    writer.encrypt(user_password="pw", owner_password="own", algorithm="AES-256")
    out = io.BytesIO()
    writer.write(out)
    encrypted = out.getvalue()

    unlocked_1 = unlock_pdf_if_needed(
        encrypted, media_type="application/pdf", password="pw", max_bytes=10**6
    )
    unlocked_2 = unlock_pdf_if_needed(
        encrypted, media_type="application/pdf", password="pw", max_bytes=10**6
    )
    assert unlocked_1 == unlocked_2

    reader = PdfReader(io.BytesIO(unlocked_1))
    assert reader.is_encrypted is False
    assert "/Encrypt" not in reader.trailer
    assert reader.metadata is not None
    assert reader.metadata["/Title"] == "Rechnung 2026-01"
    assert reader.metadata["/Author"] == "Muster GmbH"
    assert b"Rechnung 2026-01" in reader.root_object["/Metadata"].get_data()
    assert reader.attachments["factur-x.xml"] == [b"<rsm:CrossIndustryInvoice/>"]
    assert len(reader.outline) == 1
    assert reader.outline[0].title == "Summary"
    fields = reader.get_fields()
    assert fields is not None
    assert fields["invoice_number"]["/V"] == "RE-2026-001"
    assert "ZUGFeRD Invoice" in (reader.pages[0].extract_text() or "")


def test_fallbacks_to_append_and_add_page_when_clone_fails(monkeypatch):
    encrypted = _encrypt_pdf(_make_text_pdf("Fallback works"), user_password="pw")
    real_writer = PdfWriter

    def no_clone(*args, **kwargs):
        if kwargs.get("clone_from") is not None:
            raise ValueError("clone failed")
        return real_writer(*args, **kwargs)

    monkeypatch.setattr(pdf_unlock, "PdfWriter", no_clone)
    via_append = unlock_pdf_if_needed(
        encrypted, media_type="application/pdf", password="pw", max_bytes=10**6
    )
    assert "Fallback works" in _extract_text(via_append)

    def boom(self, *args, **kwargs):
        raise ValueError("malformed outline")

    monkeypatch.setattr(real_writer, "append", boom)
    via_add_page = unlock_pdf_if_needed(
        encrypted, media_type="application/pdf", password="pw", max_bytes=10**6
    )
    assert "Fallback works" in _extract_text(via_add_page)


def test_size_guard_raises_pdf_too_large():
    encrypted = _encrypt_pdf(_make_text_pdf("Too big once unlocked"), user_password="pw")
    unlocked = unlock_pdf_if_needed(
        encrypted, media_type="application/pdf", password="pw", max_bytes=10**6
    )
    with pytest.raises(PdfTooLargeError):
        unlock_pdf_if_needed(
            encrypted, media_type="application/pdf", password="pw", max_bytes=len(unlocked) - 1
        )


def test_page_limit_is_enforced():
    writer = PdfWriter()
    for _ in range(MAX_TOTAL_PAGES + 1):
        writer.add_blank_page(width=100, height=100)
    writer.encrypt(user_password="pw", owner_password="own", algorithm="AES-128")
    out = io.BytesIO()
    writer.write(out)

    with pytest.raises(RuleError) as exc:
        unlock_pdf_if_needed(
            out.getvalue(), media_type="application/pdf", password="pw", max_bytes=10**7
        )
    assert exc.value.code == AI_TOO_MANY_PAGES


def test_decrypt_errors_map_to_ai_unreadable_without_leaking_password(monkeypatch):
    encrypted = _encrypt_pdf(_make_text_pdf("Unsupported"), user_password="pw")
    secret = "SensitiveAttemptValue"

    def unsupported(self, password):
        raise NotImplementedError(f"unsupported cipher for {password}")

    monkeypatch.setattr(pdf_unlock.PdfReader, "decrypt", unsupported)

    with pytest.raises(RuleError) as exc:
        unlock_pdf_if_needed(
            encrypted, media_type="application/pdf", password=None, max_bytes=10**6
        )
    assert exc.value.code == AI_UNREADABLE

    with pytest.raises(RuleError) as exc:
        unlock_pdf_if_needed(
            encrypted, media_type="application/pdf", password=secret, max_bytes=10**6
        )
    assert exc.value.code == AI_UNREADABLE
    assert secret not in str(exc.value)
