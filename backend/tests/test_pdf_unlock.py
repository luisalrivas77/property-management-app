"""Unit tests for in-memory PDF unlocking on upload (services/pdf_unlock.py)."""

import io
import logging

import pytest
from pypdf import PdfReader, PdfWriter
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


def test_fallback_to_add_page_when_append_fails(monkeypatch):
    encrypted = _encrypt_pdf(_make_text_pdf("Fallback works"), user_password="pw")

    def boom(self, *args, **kwargs):
        raise ValueError("malformed outline")

    monkeypatch.setattr(PdfWriter, "append", boom)
    unlocked = unlock_pdf_if_needed(
        encrypted, media_type="application/pdf", password="pw", max_bytes=10**6
    )
    assert "Fallback works" in _extract_text(unlocked)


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
