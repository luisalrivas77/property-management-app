"""In-memory PDF unlocking on upload.

Password-protected PDFs (e.g. payslips or bank/card statements) are unlocked once before being
stored or parsed. The password is never logged, persisted, or echoed in any exception message.
"""

import io

from pypdf import PdfReader, PdfWriter

from hausbuch.ai.documents import MAX_TOTAL_PAGES
from hausbuch.rules.errors import (
    AI_TOO_MANY_PAGES,
    AI_UNREADABLE,
    DOCUMENT_PASSWORD_REQUIRED,
    DOCUMENT_PASSWORD_WRONG,
    RuleError,
)


class PdfTooLargeError(Exception):
    """The unlocked PDF exceeds the configured upload size ceiling."""


def _write_unlocked(reader: PdfReader, mode: str) -> bytes:
    if mode == "clone":
        writer = PdfWriter(clone_from=reader)
    else:
        writer = PdfWriter()
        if mode == "append":
            writer.append(reader)
        else:
            for page in reader.pages:
                writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def unlock_pdf_if_needed(
    data: bytes,
    *,
    media_type: str,
    password: str | None,
    max_bytes: int,
) -> bytes:
    """Return unencrypted PDF bytes if `data` is a user-password-protected PDF.

    Non-PDFs, unencrypted PDFs, malformed/unparsable bytes, and owner-only encrypted PDFs
    (empty user password) are returned unchanged so existing validation and signed PDFs are
    left untouched.
    """
    if media_type != "application/pdf":
        return data

    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception:
        return data

    if not reader.is_encrypted:
        return data

    # Permissions-only / signed PDFs open with an empty user password: leave bytes untouched.
    try:
        if reader.decrypt(""):
            return data
    except Exception:
        if not password:
            raise RuleError(
                AI_UNREADABLE, "the PDF uses an unsupported encryption format"
            ) from None

    if not password:
        raise RuleError(DOCUMENT_PASSWORD_REQUIRED, "the PDF is password-protected")

    try:
        decrypted = reader.decrypt(password)
    except Exception:
        raise RuleError(AI_UNREADABLE, "the encrypted PDF could not be opened") from None
    if not decrypted:
        raise RuleError(DOCUMENT_PASSWORD_WRONG, "the PDF password is incorrect")

    try:
        count = len(reader.pages)
    except Exception:
        raise RuleError(AI_UNREADABLE, "the encrypted PDF could not be opened") from None
    if count < 1:
        raise RuleError(AI_UNREADABLE, "the PDF has no pages")
    if count > MAX_TOTAL_PAGES:
        raise RuleError(AI_TOO_MANY_PAGES, "the PDF has too many pages")

    unlocked: bytes | None = None
    for mode in ("clone", "append", "add_page"):
        try:
            current = reader
            if mode != "clone":
                current = PdfReader(io.BytesIO(data))
                if not current.decrypt(password):
                    raise RuleError(AI_UNREADABLE, "the encrypted PDF could not be rewritten")
            unlocked = _write_unlocked(current, mode)
            break
        except RuleError:
            raise
        except Exception:
            continue
    if unlocked is None:
        raise RuleError(AI_UNREADABLE, "the encrypted PDF could not be rewritten")

    if len(unlocked) > max_bytes:
        raise PdfTooLargeError()

    try:
        check = PdfReader(io.BytesIO(unlocked))
        if check.is_encrypted or "/Encrypt" in check.trailer or len(check.pages) < 1:
            raise RuleError(AI_UNREADABLE, "the unlocked PDF could not be verified")
    except RuleError:
        raise
    except Exception:
        raise RuleError(AI_UNREADABLE, "the unlocked PDF could not be verified") from None

    return unlocked
