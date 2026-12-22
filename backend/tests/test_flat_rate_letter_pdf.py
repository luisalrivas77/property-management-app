"""The letter to a tenant (docs/phases/phase-4.md D155 (7)) as rendered: the PDF's text holds
the fixture's figures, the subject, the start and the enclosed documents, never electricity
and never an IBAN-shaped string, even when a document title or the sender's typed lines carry
one. No database: the renderer is driven with flat_rate_letter.yaml's figures."""

import io
import re
from uuid import UUID

import pytest
from fixture_models_phase4 import load
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, NameObject
from reportlab.pdfgen.canvas import Canvas

from hausbuch.rules.errors import AI_UNREADABLE, FLAT_RATE_ENCLOSURE_TOO_LARGE, RuleError
from hausbuch.rules.iban import _IBAN_LIKE
from hausbuch.schemas.performance import (
    FlatRateLetterFigures,
    FlatRateLetterRequest,
    FlatRateVerdict,
)
from hausbuch.schemas.property import Address
from hausbuch.services.flat_rate_letter import (
    LetterContent,
    _document_label,
    _merge_pdfs,
    _safe_enclosure_filename,
    render_flat_rate_letter,
)
from hausbuch.services.tax_export_files import _date, _money

LETTER = load("flat_rate_letter")
CASES = [c for c in LETTER.cases if c.expect is not None]
IBAN = "DE89370400440532013000"  # the standard example IBAN: valid checksum
ADDRESS = Address(street="Beispielweg", house_number="7", postal_code="12345", city="Musterstadt")


def _content(figures: FlatRateLetterFigures, *, sender_lines=("Musterallee 1",)) -> LetterContent:
    refs = [s for r in figures.reasons for s in (*r.then_sources, *r.now_sources)]
    labels = {
        (s.kind, s.id): f"Wirtschaftsplan {i} vom 01.12.2026 (Konto {IBAN})"
        for i, s in enumerate(refs)
    }
    return LetterContent(
        figures=figures,
        request=FlatRateLetterRequest(
            sent_on=figures.sent_on,
            sender_name="Eigentümer A",
            sender_address=list(sender_lines),
        ),
        tenants=["Mieterin B"],
        address=ADDRESS,
        source_labels=labels,
        enclosed=frozenset(labels),
    )


def _text(data: bytes) -> str:
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(data)).pages)


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_the_letter_prints_the_figures(case):
    f = FlatRateLetterFigures.model_validate(case.expect.model_dump())
    data = render_flat_rate_letter(_content(f))
    assert data.startswith(b"%PDF")
    text = _flat(_text(data))
    for figure in (f.pauschale, f.new_pauschale, f.cold_rent, f.new_total, f.pauschalen_total):
        assert _money(figure) in text, (case.id, figure)
    assert _money(abs(f.rise)) in text
    assert f"ab dem {_date(f.starts_on)}" in text
    if f.kind is FlatRateVerdict.RAISE:
        assert "Erhöhung der Nebenkostenpauschale (§ 560 Abs. 1 BGB, Ziffer 4.1" in text
        assert "Zugang dieses Schreibens" in text
    else:
        assert "Herabsetzung der Nebenkostenpauschale (§ 560 Abs. 3 BGB)" in text
    assert "Mieterin B" in text and "Beispielweg 7" in text and f.unit_label in text
    assert "Wirtschaftsplan 0 vom 01.12.2026" in text  # an enclosure by title and date
    assert "Strom" not in text  # electricity is never a reason (D155 (3))


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_no_iban_shaped_string_reaches_the_letter(case):
    f = FlatRateLetterFigures.model_validate(case.expect.model_dump())
    text = _text(render_flat_rate_letter(_content(f, sender_lines=(f"IBAN {IBAN}",))))
    assert IBAN not in text.replace(" ", "")
    assert _IBAN_LIKE.search(_flat(text)) is None
    assert "DE89 **** 3000" in _flat(text)  # masked, as everywhere else


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_the_english_translation_follows_the_german_letter(case):
    """D155 (7) amended 5 Dec 2026: the German text first and unchanged, then the headed
    English translation with its amounts and dates in English form."""
    f = FlatRateLetterFigures.model_validate(case.expect.model_dump())
    text = _flat(_text(render_flat_rate_letter(_content(f))))
    german, english = text.split(
        "English translation (for information; the German text is binding)"
    )
    assert "Mit freundlichen Grüßen" in german and "Guten Tag Mieterin B," in german
    assert "Dear Mieterin B," in english and "Kind regards, Eigentümer A" in english
    assert (
        f"Your flat rate of €{f.pauschale:,.2f} divided by" not in english
    )  # sentence wraps below
    assert f"your flat rate of €{f.pauschale:,.2f} divided by the sum of the flat rates" in english
    assert f"€{f.new_pauschale:,.2f}" in english and f"€{f.new_total:,.2f}" in english
    assert f"from {f.starts_on.day} {f.starts_on.strftime('%B %Y')}" in english
    assert f"{f.share_percent:.1f}%" in english
    if f.kind is FlatRateVerdict.RAISE:
        assert "Increase of the flat-rate service charge" in english
    else:
        assert "Reduction of the flat-rate service charge" in english
    assert "Wirtschaftsplan 0 vom 01.12.2026" in english  # an enclosure, its German title kept


def test_a_bank_line_is_named_in_the_table_but_not_enclosed():
    f = FlatRateLetterFigures.model_validate(CASES[0].expect.model_dump())
    content = _content(f)
    first = f.reasons[0].then_sources[0]
    bank = {**content.source_labels, (first.kind, first.id): "Kontoauszug, Zahlung vom 01.07.2026"}
    enclosed = content.enclosed - {(first.kind, first.id)}
    data = render_flat_rate_letter(
        LetterContent(
            figures=f,
            request=content.request,
            tenants=content.tenants,
            address=content.address,
            source_labels=bank,
            enclosed=enclosed,
        )
    )
    german = _flat(_text(data)).split("English translation")[0]  # the German letter alone
    table, enclosures = german.split("Kopien dieser Unterlagen bei:")
    assert "Kontoauszug, Zahlung vom 01.07.2026" in table
    assert "Kontoauszug" not in enclosures


def test_the_same_content_gives_the_same_bytes():
    f = FlatRateLetterFigures.model_validate(CASES[0].expect.model_dump())
    assert render_flat_rate_letter(_content(f)) == render_flat_rate_letter(_content(f))


def test_a_document_is_named_by_title_and_date_never_its_file_name():
    from datetime import UTC, date, datetime

    from hausbuch.schemas.document import Document, DocumentTyping

    document = Document(
        id=UUID(int=1),
        workspace_id=UUID(int=2),
        created_at=datetime(2026, 12, 1, tzinfo=UTC),
        file_sha256="0" * 64,
        source="upload",
        original_filename="Kontoauszug Mieter Name.pdf",
        received_at=datetime(2026, 12, 1, tzinfo=UTC),
        updated_at=datetime(2026, 12, 1, tzinfo=UTC),
        typing=DocumentTyping(
            type="wirtschaftsplan", title="Wirtschaftsplan 2027", document_date=date(2026, 12, 1)
        ),
    )
    assert _document_label(document, "Beleg") == "Wirtschaftsplan 2027 vom 01.12.2026"
    untyped = document.model_copy(update={"typing": None})
    assert _document_label(untyped, "Kontoauszug, Zahlung vom 01.01.2027") == (
        "Kontoauszug, Zahlung vom 01.01.2027"
    )


def _letter(case_id: str) -> str:
    [case] = [c for c in CASES if c.id == case_id]
    f = FlatRateLetterFigures.model_validate(case.expect.model_dump())
    return _flat(_text(render_flat_rate_letter(_content(f))))


def test_a_rise_from_a_decided_plan_starts_with_the_plan():
    """D155 (g5): sent on 25 October, the plan's start (1 January) is the later date; the
    letter says it is the plan's start and that it holds while the letter arrives by the end
    of November."""
    text = _letter("rise_from_a_decided_plan")
    assert "ab dem 01.01.2028, dem Beginn des Wirtschaftsplans" in text
    assert "Geht es Ihnen erst nach Ende November 2027 zu" in text
    # sent in December the month after next is later than the plan's start: the usual text
    # a later plan that did not raise the passable part: the same start, not named as the plan's
    [case] = [c for c in CASES if c.id == "rise_from_a_decided_plan"]
    f = FlatRateLetterFigures.model_validate(case.expect.model_dump() | {"plan_rise_from": None})
    text = _flat(_text(render_flat_rate_letter(_content(f))))
    assert "ab dem 01.01.2028" in text and "Beginn des Wirtschaftsplans" not in text
    text = _letter("rise_from_a_decided_plan_sent_in_december")
    assert "ab dem 01.02.2028. Nach § 560 Abs. 2 BGB" in text
    assert "Geht es Ihnen erst nach Ende Dezember 2027 zu" in text


def _simple_pdf(text: str, *, pages: int = 1) -> bytes:
    buf = io.BytesIO()
    c = Canvas(buf)
    for i in range(pages):
        c.drawString(72, 720, f"{text} page {i + 1}")
        c.showPage()
    c.save()
    return buf.getvalue()


def test_safe_enclosure_filename_transliterates_sanitizes_caps_and_masks_iban():
    assert (
        _safe_enclosure_filename("Wirtschaftsplan 2026 vom 12.11.2025", "application/pdf")
        == "Wirtschaftsplan-2026-vom-12-11-2025.pdf"
    )
    assert (
        _safe_enclosure_filename("Äpfel Öl Übung Straße / Test", "image/jpeg")
        == "Aepfel-Oel-Uebung-Strasse-Test.jpg"
    )
    assert _safe_enclosure_filename("Beleg", "image/png") == "Beleg.png"
    assert _safe_enclosure_filename("Beleg", "image/webp") == "Beleg.webp"
    assert _safe_enclosure_filename("Beleg", "application/octet-stream") == "Beleg.bin"
    assert _safe_enclosure_filename("---///...", "application/pdf") == "Nachweis.pdf"
    long_name = _safe_enclosure_filename("A" * 120, "application/pdf")
    assert long_name.endswith(".pdf") and len(long_name) == 80
    iban_name = _safe_enclosure_filename(f"Plan {IBAN}", "application/pdf")
    assert IBAN not in iban_name
    assert (
        _safe_enclosure_filename(f"Plan {IBAN} vom 01.02.2025", "application/pdf")
        == "Plan-DE89-3000-vom-01-02-2025.pdf"
    )
    spaced_iban = "DE89 3704 0044 0532 0130 00"
    assert (
        _safe_enclosure_filename(
            f"Grundsteuer {spaced_iban} 2025 vom 01.02.2025", "application/pdf"
        )
        == "Grundsteuer-DE89-3000-2025-vom-01-02-2025.pdf"
    )
    assert (
        _safe_enclosure_filename(f"Plan {IBAN} 2025", "application/pdf")
        == "Plan-DE89-3000-2025.pdf"
    )


def test_merge_pdfs_preserves_acroform_and_letter_metadata():
    f = FlatRateLetterFigures.model_validate(CASES[0].expect.model_dump())
    letter = render_flat_rate_letter(_content(f))
    base = PdfWriter()
    base.append(io.BytesIO(_simple_pdf("FILLABLE_FORM")))
    base._root_object[NameObject("/AcroForm")] = DictionaryObject(
        {NameObject("/Fields"): ArrayObject()}
    )
    form_buf = io.BytesIO()
    base.write(form_buf)

    merged = _merge_pdfs(letter, [form_buf.getvalue()])
    reader = PdfReader(io.BytesIO(merged))
    assert "/AcroForm" in reader.trailer["/Root"]
    assert reader.metadata is not None and reader.metadata.get("/Author") == "Hausbuch"
    assert "FILLABLE_FORM page 1" in _text(merged)


def test_merge_pdfs_write_failure_maps_to_ai_unreadable(monkeypatch):
    f = FlatRateLetterFigures.model_validate(CASES[0].expect.model_dump())
    letter = render_flat_rate_letter(_content(f))
    attachment = _simple_pdf("ENCLOSURE")

    def boom(self, stream):
        raise RuntimeError("write exploded")

    monkeypatch.setattr(PdfWriter, "write", boom)
    with pytest.raises(RuleError) as exc:
        _merge_pdfs(letter, [attachment])
    assert exc.value.code == AI_UNREADABLE


def test_flat_rate_letter_pdf_prechecks_size_before_reading_blobs(monkeypatch):
    from hausbuch.schemas.performance import LetterEnclosure
    from hausbuch.services import flat_rate_letter as mod

    f = FlatRateLetterFigures.model_validate(CASES[0].expect.model_dump())
    doc_id = UUID(int=99)
    enclosure = LetterEnclosure(
        document_id=doc_id,
        label="Großer Wirtschaftsplan",
        media_type="application/pdf",
        filename="Grosser-Wirtschaftsplan.pdf",
    )

    class FailStore:
        def get(self, key: str) -> bytes:
            raise AssertionError(f"store.get must not be called, got {key}")

    fake_facts = type("F", (), {"property": type("P", (), {"address": ADDRESS})()})()
    monkeypatch.setattr(mod, "_resolve", lambda *_args, **_kw: (f, fake_facts, ["Mieterin B"], []))
    monkeypatch.setattr(
        mod, "_resolve_enclosures", lambda *_args, **_kw: ({}, frozenset(), [enclosure])
    )
    monkeypatch.setattr(
        mod, "document_file_sizes", lambda *_args, **_kw: {doc_id: mod.MAX_MERGED_BYTES + 1}
    )

    request = FlatRateLetterRequest(
        sent_on=f.sent_on,
        sender_name="Eigentümer A",
        sender_address=["Musterallee 1"],
        attach_document_ids=[doc_id],
    )
    with pytest.raises(RuleError) as exc:
        mod.flat_rate_letter_pdf(object(), f.tenancy_id, request, today=f.as_of, store=FailStore())
    assert exc.value.code == FLAT_RATE_ENCLOSURE_TOO_LARGE


def test_merge_pdfs_appends_pages_and_enforces_limits_and_readability():
    f = FlatRateLetterFigures.model_validate(CASES[0].expect.model_dump())
    letter = render_flat_rate_letter(_content(f))
    letter_pages = len(PdfReader(io.BytesIO(letter)).pages)
    attachment = _simple_pdf("ENCLOSURE_MARKER", pages=2)

    merged = _merge_pdfs(letter, [attachment])
    reader = PdfReader(io.BytesIO(merged))
    assert len(reader.pages) == letter_pages + 2
    full_text = _text(merged)
    assert "Mieterin B" in full_text
    assert "ENCLOSURE_MARKER page 1" in full_text
    assert "ENCLOSURE_MARKER page 2" in full_text

    with pytest.raises(RuleError) as exc_pages:
        _merge_pdfs(letter, [attachment], max_pages=letter_pages + 1)
    assert exc_pages.value.code == FLAT_RATE_ENCLOSURE_TOO_LARGE

    with pytest.raises(RuleError) as exc_bytes:
        _merge_pdfs(letter, [attachment], max_bytes=len(letter))
    assert exc_bytes.value.code == FLAT_RATE_ENCLOSURE_TOO_LARGE

    writer = PdfWriter()
    writer.append(io.BytesIO(attachment))
    writer.encrypt("secret-pw")
    enc_buf = io.BytesIO()
    writer.write(enc_buf)
    with pytest.raises(RuleError) as exc_enc:
        _merge_pdfs(letter, [enc_buf.getvalue()])
    assert exc_enc.value.code == AI_UNREADABLE

    with pytest.raises(RuleError) as exc_corrupt:
        _merge_pdfs(letter, [b"%PDF-1.7 not really a valid pdf"])
    assert exc_corrupt.value.code == AI_UNREADABLE
