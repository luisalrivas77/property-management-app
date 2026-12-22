"""The letter that tells a tenant of a rise or a fall of their Nebenkostenpauschale
(docs/phases/phase-4.md D155 (7)).

Every figure comes from rules.performance.flat_rate.flat_rate_letter (fixture
tests/fixtures/phase4/flat_rate_letter.yaml), never from a model. The service resolves what the
letter prints besides the figures: the tenants' names, the property's address, and the title and
date of the document each reason's rate came from (never an IBAN, a counterparty or a purpose
text; every free string is IBAN-masked before it is printed). The PDF is returned, not stored,
and nothing is written: the signed letter as sent becomes the Beleg of the „Mietänderung“ that
records the new Pauschale. The sender's name and address come with the request and are printed
only.

Below the signature the PDF repeats the letter in English (heading „English translation (for
information; the German text is binding)“, D155 (7) amended 5 Dec 2026), built by the same code
from the same figures; the German text is the binding one.

The layout reuses the ELSTER field sheet's styles and formatting helpers
(services/tax_export_files.py) so both PDFs look alike.
"""

import io
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID
from xml.sax.saxutils import escape

from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table
from sqlalchemy import Connection

from hausbuch.rules.errors import (
    AI_UNREADABLE,
    FLAT_RATE_ENCLOSURE_NOT_ALLOWED,
    FLAT_RATE_ENCLOSURE_NOT_PDF,
    FLAT_RATE_ENCLOSURE_TOO_LARGE,
    FLAT_RATE_NO_LETTER,
    RuleError,
)
from hausbuch.rules.iban import mask_ibans_in_text
from hausbuch.rules.performance.flat_rate import flat_rate_letter
from hausbuch.rules.tax._common import add_months
from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.enums import DocumentType, EntityType
from hausbuch.schemas.performance import (
    FlatRateLetterFigures,
    FlatRateLetterRequest,
    FlatRateVerdict,
    LetterEnclosure,
)
from hausbuch.schemas.property import Address
from hausbuch.schemas.tax import DraftFacts, SourceRef
from hausbuch.storage import BlobStore

from .documents import document_file_sizes, document_media_type, get_document, read_original
from .errors import NotFoundError
from .flat_rate_plans import property_plans
from .tax import draft_facts
from .tax_export_files import (
    _BODY,
    _CELL,
    _GRID,
    _H2,
    _NUM,
    _SMALL,
    PDF_MEDIA_TYPE,
    _date,
    _money,
)
from .tenancies import get_tenancy
from .tenants import get_tenant
from .units import get_unit

__all__ = [
    "PDF_MEDIA_TYPE",
    "LetterContent",
    "flat_rate_letter_figures",
    "flat_rate_letter_pdf",
    "render_flat_rate_letter",
]

# The reason's names as a tenant reads them (§560 Abs. 1 S. 2 BGB: the reason named).
REASON_LABEL = {
    AllocationCategory.HAUSGELD_UMLAGEFAEHIG: (
        "Umlagefähige Kosten aus dem Hausgeld der Eigentümergemeinschaft"
    ),
    AllocationCategory.GRUNDSTEUER: "Grundsteuer",
    AllocationCategory.INSURANCE: "Versicherungen",
}
SUBJECT = {
    FlatRateVerdict.RAISE: (
        "Erhöhung der Nebenkostenpauschale (§ 560 Abs. 1 BGB, Ziffer 4.1 des Mietvertrags)"
    ),
    FlatRateVerdict.LOWER: "Herabsetzung der Nebenkostenpauschale (§ 560 Abs. 3 BGB)",
}
_MONTHS = (
    "Januar",
    "Februar",
    "März",
    "April",
    "Mai",
    "Juni",
    "Juli",
    "August",
    "September",
    "Oktober",
    "November",
    "Dezember",
)


# The English translation below the German letter (D155 (7), amended 5 Dec 2026): the same
# content, built the same way from the same figures, for information; the German text binds.
EN_HEADING = "English translation (for information; the German text is binding)"
REASON_LABEL_EN = {
    AllocationCategory.HAUSGELD_UMLAGEFAEHIG: (
        "Costs that can be passed on, from the owners' association's Hausgeld"
    ),
    AllocationCategory.GRUNDSTEUER: "Property tax (Grundsteuer)",
    AllocationCategory.INSURANCE: "Insurance",
}
SUBJECT_EN = {
    FlatRateVerdict.RAISE: (
        "Increase of the flat-rate service charge (Nebenkostenpauschale; § 560 (1) BGB, "
        "clause 4.1 of the lease)"
    ),
    FlatRateVerdict.LOWER: (
        "Reduction of the flat-rate service charge (Nebenkostenpauschale; § 560 (3) BGB)"
    ),
}
_MONTHS_EN = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


@dataclass(frozen=True)
class LetterContent:
    """Everything the letter prints. `source_labels` names each reason's source by
    (kind, id): a document's title and date, else the bank line's date; `enclosed` are the
    sources named by a document, whose copies the letter lists as enclosed (a bank line is
    named in the table only)."""

    figures: FlatRateLetterFigures
    request: FlatRateLetterRequest
    tenants: Sequence[str]
    address: Address
    source_labels: Mapping[tuple[str, UUID], str]
    enclosed: frozenset[tuple[str, UUID]] = frozenset()


def _resolve(
    conn: Connection, tenancy_id: UUID, today: date, sent_on: date
) -> tuple[FlatRateLetterFigures, DraftFacts, list[str], list[str]]:
    """The figures, the property's facts, and the tenants' names and emails. NotFoundError for an
    unknown tenancy (or one of another workspace); RuleError flat_rate.no_letter when there is no
    rise above 10 € or fall to tell."""
    tenancy = get_tenancy(conn, tenancy_id)
    unit = None if tenancy is None else get_unit(conn, tenancy.unit_id)
    if tenancy is None or unit is None:
        raise NotFoundError(EntityType.TENANCY, tenancy_id)
    facts = draft_facts(conn, unit.property_id, tax_year=today.year, today=today)
    plans = property_plans(conn, unit.property_id)
    figures = flat_rate_letter(facts, today, tenancy_id, sent_on, plans=plans)
    if figures is None:
        raise RuleError(
            FLAT_RATE_NO_LETTER,
            "no rise above 10 € a month or fall of the Nebenkostenpauschale to tell",
        )
    names: list[str] = []
    emails: list[str] = []
    seen_emails: set[str] = set()
    for party in sorted(tenancy.parties, key=lambda p: p.role != "primary"):
        tenant = get_tenant(conn, party.tenant_id)
        if tenant is None:
            continue
        if tenant.full_name and tenant.full_name.strip():
            names.append(tenant.full_name.strip())
        if tenant.email:
            cleaned = tenant.email.strip()
            if cleaned and cleaned.lower() not in seen_emails:
                seen_emails.add(cleaned.lower())
                emails.append(cleaned)
    return figures, facts, names, emails


MAX_MERGED_PAGES = 300
MAX_MERGED_BYTES = 50 * 1024 * 1024
_EXTENSION_BY_MEDIA_TYPE = {
    "application/pdf": ".pdf",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
_GERMAN_TRANSLITERATION = str.maketrans(
    {"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue"}
)
_NON_ALNUM = re.compile(r"[^A-Za-z0-9]+")


def _safe_enclosure_filename(label: str, media_type: str) -> str:
    """An ASCII-safe download filename derived solely from the letter's label and media type."""
    ext = _EXTENSION_BY_MEDIA_TYPE.get(media_type, ".bin")
    masked = mask_ibans_in_text(label).translate(_GERMAN_TRANSLITERATION)
    stem_limit = max(1, 80 - len(ext))
    slug = _NON_ALNUM.sub("-", masked).strip("-")[:stem_limit].strip("-")
    return f"{slug or 'Nachweis'}{ext}"


def flat_rate_letter_figures(
    conn: Connection, tenancy_id: UUID, *, today: date, sent_on: date
) -> FlatRateLetterFigures:
    """GET /tenancies/{id}/flat-rate-letter: the figures the dialog shows before the PDF."""
    figures, facts, names, emails = _resolve(conn, tenancy_id, today, sent_on)
    _labels, _enclosed, enclosures = _resolve_enclosures(conn, facts, figures)
    return figures.model_copy(
        update={"tenant_names": names, "tenant_emails": emails, "enclosures": enclosures}
    )


def _resolve_enclosures(
    conn: Connection, facts: DraftFacts, figures: FlatRateLetterFigures
) -> tuple[dict[tuple[str, UUID], str], frozenset[tuple[str, UUID]], list[LetterEnclosure]]:
    """Each source's label, the sources named by a document, and the deduplicated supporting
    documents in the order the letter names them."""
    refs = [s for r in figures.reasons for s in (*r.then_sources, *r.now_sources)]
    allocations = {a.allocation_id: a for a in facts.allocations}
    tax_inputs = {t.id: t for t in facts.tax_inputs}
    labels: dict[tuple[str, UUID], str] = {}
    enclosed: set[tuple[str, UUID]] = set()
    enclosures: list[LetterEnclosure] = []
    seen_docs: set[UUID] = set()
    for ref in refs:
        key = (ref.kind, ref.id)
        if key in labels:
            continue
        document_id: UUID | None = None
        fallback = "Beleg"
        if ref.kind == "allocation" and ref.id in allocations:
            a = allocations[ref.id]
            document_id = a.document_id
            fallback = f"Kontoauszug, Zahlung vom {_date(a.booking_date)}"
        elif ref.kind == "tax_input" and ref.id in tax_inputs:
            document_id = tax_inputs[ref.id].document_id
            fallback = f"Grundsteuerbescheid {tax_inputs[ref.id].tax_year or ''}".strip()
        elif ref.kind == "document":
            # D155 (g): a Wirtschaftsplan's passable part, named by its title and date.
            document_id = ref.id
            fallback = "Wirtschaftsplan"
        document = None if document_id is None else get_document(conn, document_id)
        label = _document_label(document, fallback)
        labels[key] = label
        if document is not None and document.typing is not None:
            enclosed.add(key)
            if document.typing.type is not DocumentType.STATEMENT and document.id not in seen_docs:
                media_type = document_media_type(conn, document.id)
                if media_type is not None:
                    seen_docs.add(document.id)
                    safe_label = mask_ibans_in_text(label)
                    enclosures.append(
                        LetterEnclosure(
                            document_id=document.id,
                            label=safe_label,
                            media_type=media_type,
                            filename=_safe_enclosure_filename(safe_label, media_type),
                        )
                    )
    return labels, frozenset(enclosed), enclosures


def _document_label(document, fallback: str) -> str:
    """A document's title and date, never its file name (which may hold anything)."""
    if document is None or document.typing is None:
        return fallback
    title = document.typing.title or fallback
    when = document.typing.document_date
    return title if when is None else f"{title} vom {_date(when)}"


def _append_reader(writer: PdfWriter, reader: PdfReader) -> None:
    """Append a PDF reader preserving AcroForm/outlines, falling back to per-page copies."""
    before = len(writer.pages)
    try:
        writer.append(reader)
    except (PdfReadError, Exception):
        while len(writer.pages) > before:
            writer.remove_page(len(writer.pages) - 1)
        for page in reader.pages:
            writer.add_page(page)


def _merge_pdfs(
    letter_bytes: bytes,
    enclosure_blobs: Iterable[bytes],
    *,
    max_pages: int = MAX_MERGED_PAGES,
    max_bytes: int = MAX_MERGED_BYTES,
) -> bytes:
    """Append each supporting PDF's pages after the rendered letter PDF."""
    writer = PdfWriter()
    letter_reader = PdfReader(io.BytesIO(letter_bytes))
    total_pages = len(letter_reader.pages)
    if total_pages > max_pages:
        raise RuleError(
            FLAT_RATE_ENCLOSURE_TOO_LARGE,
            f"combined PDF exceeds {max_pages} pages",
        )
    _append_reader(writer, letter_reader)
    if letter_reader.metadata:
        writer.add_metadata({k: str(v) for k, v in letter_reader.metadata.items() if v is not None})
    for blob in enclosure_blobs:
        try:
            reader = PdfReader(io.BytesIO(blob))
            if reader.is_encrypted and not reader.decrypt(""):
                raise RuleError(
                    AI_UNREADABLE,
                    "supporting PDF is password-protected or unreadable",
                )
            page_count = len(reader.pages)
        except RuleError:
            raise
        except (PdfReadError, Exception) as exc:
            raise RuleError(AI_UNREADABLE, "supporting PDF could not be read") from exc
        if total_pages + page_count > max_pages:
            raise RuleError(
                FLAT_RATE_ENCLOSURE_TOO_LARGE,
                f"combined PDF exceeds {max_pages} pages",
            )
        total_pages += page_count
        try:
            _append_reader(writer, reader)
        except (PdfReadError, Exception) as exc:
            raise RuleError(AI_UNREADABLE, "supporting PDF could not be read") from exc
    buffer = io.BytesIO()
    try:
        writer.write(buffer)
    except Exception as exc:
        raise RuleError(AI_UNREADABLE, "supporting PDF could not be merged") from exc
    merged = buffer.getvalue()
    if len(merged) > max_bytes:
        raise RuleError(
            FLAT_RATE_ENCLOSURE_TOO_LARGE,
            f"combined PDF exceeds {max_bytes} bytes",
        )
    return merged


def flat_rate_letter_pdf(
    conn: Connection,
    tenancy_id: UUID,
    request: FlatRateLetterRequest,
    *,
    today: date,
    store: BlobStore | None = None,
) -> tuple[bytes, str]:
    """POST /tenancies/{id}/flat-rate-letter: the letter as PDF bytes and a file name."""
    figures, facts, names, _emails = _resolve(conn, tenancy_id, today, request.sent_on)
    labels, enclosed, enclosures = _resolve_enclosures(conn, facts, figures)
    requested: list[UUID] = []
    if request.attach_document_ids:
        requested = list(dict.fromkeys(request.attach_document_ids))
        allowed = {e.document_id: e for e in enclosures}
        for doc_id in requested:
            if doc_id not in allowed:
                raise RuleError(
                    FLAT_RATE_ENCLOSURE_NOT_ALLOWED,
                    "selected supporting document does not belong to this letter",
                )
        for doc_id in requested:
            if allowed[doc_id].media_type != PDF_MEDIA_TYPE:
                raise RuleError(
                    FLAT_RATE_ENCLOSURE_NOT_PDF,
                    "only PDF supporting documents can be merged into the letter",
                )
        if store is None:
            raise ValueError("blob store is required to merge supporting PDFs")
        sizes = document_file_sizes(conn, requested)
        if sum(sizes.get(doc_id, 0) for doc_id in requested) > MAX_MERGED_BYTES:
            raise RuleError(
                FLAT_RATE_ENCLOSURE_TOO_LARGE,
                f"combined PDF exceeds {MAX_MERGED_BYTES} bytes",
            )
    content = LetterContent(
        figures=figures,
        request=request,
        tenants=names,
        address=facts.property.address,
        source_labels=labels,
        enclosed=enclosed,
    )
    pdf_bytes = render_flat_rate_letter(content)
    kind = "Erhoehung" if figures.kind is FlatRateVerdict.RAISE else "Herabsetzung"
    unit = "".join(ch if ch.isalnum() else "-" for ch in figures.unit_label).strip("-")
    if requested:
        assert store is not None
        blobs = (read_original(conn, store, doc_id) for doc_id in requested)
        pdf_bytes = _merge_pdfs(pdf_bytes, blobs)
        filename = (
            f"Nebenkostenpauschale-{kind}-{unit or 'Mietverhaeltnis'}"
            f"-{request.sent_on}-mit-Nachweisen.pdf"
        )
    else:
        filename = f"Nebenkostenpauschale-{kind}-{unit or 'Mietverhaeltnis'}-{request.sent_on}.pdf"
    return pdf_bytes, filename


# --- The PDF -------------------------------------------------------------------------------


def _text(value: str) -> str:
    """Free text as printed: IBAN-masked, then escaped for a reportlab Paragraph; „§ 560“
    never breaks after the sign."""
    return escape(mask_ibans_in_text(value)).replace("§ ", "§\u00a0")


def _p(text: str, style=_BODY) -> Paragraph:
    return Paragraph(_text(text), style)


def _signed(value: Decimal) -> str:
    return _money(value) if value <= 0 else f"+{_money(value)}"


def _percent(value: Decimal) -> str:
    return f"{value:.1f}".replace(".", ",") + " %"


def _labels(content: LetterContent, refs: Sequence[SourceRef]) -> list[str]:
    seen: list[str] = []
    for ref in refs:
        label = content.source_labels.get((ref.kind, ref.id))
        if label and label not in seen:
            seen.append(label)
    return seen


def _enclosures(content: LetterContent) -> list[str]:
    """The documents behind the reasons, in the table's order, each once."""
    seen: list[str] = []
    for r in content.figures.reasons:
        for ref in (*r.then_sources, *r.now_sources):
            label = content.source_labels.get((ref.kind, ref.id))
            if (ref.kind, ref.id) in content.enclosed and label and label not in seen:
                seen.append(label)
    return seen


def _money_en(value: Decimal) -> str:
    """1234.5 → "€1,234.50"; below zero "-€5.00"."""
    return f"{'-' if value < 0 else ''}€{abs(value):,.2f}"


def _signed_en(value: Decimal) -> str:
    return _money_en(value) if value <= 0 else f"+{_money_en(value)}"


def _date_en(value: date) -> str:
    return f"{value.day} {_MONTHS_EN[value.month - 1]} {value.year}"


def _percent_en(value: Decimal) -> str:
    return f"{value:.1f}%"


def _english_story(content: LetterContent) -> list:
    """The translation's flowables: the German letter's content in English, with the amounts
    and dates in English form. The sender's and recipient's blocks are not repeated."""
    f = content.figures
    raise_ = f.kind is FlatRateVerdict.RAISE
    addressees = " and ".join(content.tenants)
    story: list = [
        Spacer(1, 10 * mm),
        _p(EN_HEADING, _H2),
        Paragraph(f"<b>{_text(SUBJECT_EN[f.kind])}</b>", _BODY),
        Spacer(1, 3 * mm),
        _p(f"Dear {addressees}," if addressees else "Dear tenant,"),
        Spacer(1, 2 * mm),
    ]
    if raise_:
        story.append(
            _p(
                f"the operating costs of the apartment have risen since your flat-rate service "
                f"charge was set on {_date_en(f.set_on)}. Under § 560 (1) BGB and clause 4.1 of "
                "your lease, I am passing on to you your share of the increase by raising the "
                "flat rate. The reasons in detail, per month for the whole apartment:"
            )
        )
    else:
        story.append(
            _p(
                f"the operating costs of the apartment have fallen since your flat-rate service "
                f"charge was set on {_date_en(f.set_on)}. Under § 560 (3) BGB, I am reducing your "
                "flat rate by your share. The reasons in detail, per month for the whole "
                "apartment:"
            )
        )
    story.append(Spacer(1, 2 * mm))

    rows: list[list] = [
        [
            _p("Type of cost", _CELL),
            _p(f"when set ({_date_en(f.set_on)})", _CELL),
            _p(f"now ({_date_en(f.as_of)})", _CELL),
            _p("Change", _CELL),
            _p("Basis", _CELL),
        ]
    ]
    for r in f.reasons:
        then_labels = _labels(content, r.then_sources)
        now_labels = _labels(content, r.now_sources)
        if then_labels == now_labels:
            basis = "; ".join(now_labels)
        else:
            basis = f"previously: {'; '.join(then_labels)}; now: {'; '.join(now_labels)}"
        rows.append(
            [
                _p(REASON_LABEL_EN[r.category], _CELL),
                _p(_money_en(r.then), _NUM),
                _p(_money_en(r.now), _NUM),
                _p(_signed_en(r.change), _NUM),
                _p(basis, _CELL),
            ]
        )
    rows.append(
        [
            Paragraph("<b>Total</b>", _CELL),
            _p(_money_en(sum((r.then for r in f.reasons), Decimal("0.00"))), _NUM),
            _p(_money_en(sum((r.now for r in f.reasons), Decimal("0.00"))), _NUM),
            Paragraph(f"<b>{_text(_signed_en(f.flat_rise))}</b>", _NUM),
            _p("", _CELL),
        ]
    )
    reasons = Table(rows, colWidths=[46 * mm, 26 * mm, 26 * mm, 22 * mm, 60 * mm], repeatRows=1)
    reasons.setStyle(_GRID)
    story += [reasons, Spacer(1, 3 * mm), _p("Your share", _H2)]
    story.append(
        _p(
            f"The change for the whole apartment is {_signed_en(f.flat_rise)} per month. It is "
            "split in proportion to the flat rates: your flat rate of "
            f"{_money_en(f.pauschale)} divided by the sum of the flat rates of all tenancies in "
            f"the apartment, {_money_en(f.pauschalen_total)}, gives a share of "
            f"{_percent_en(f.share_percent)}. Your share: {_signed_en(f.flat_rise)} × "
            f"{_money_en(f.pauschale)} ÷ {_money_en(f.pauschalen_total)} = "
            f"{_signed_en(f.rise)} per month (rounded to the cent)."
        )
    )
    story.append(Spacer(1, 2 * mm))
    amounts = Table(
        [
            [_p("Previous flat-rate service charge", _CELL), _p(_money_en(f.pauschale), _NUM)],
            [
                _p("Change", _CELL),
                _p(_signed_en(f.new_pauschale - f.pauschale), _NUM),
            ],
            [
                Paragraph("<b>New flat-rate service charge</b>", _CELL),
                Paragraph(f"<b>{_text(_money_en(f.new_pauschale))}</b>", _NUM),
            ],
            [_p("Net basic rent (Nettokaltmiete)", _CELL), _p(_money_en(f.cold_rent), _NUM)],
            [
                Paragraph("<b>New total monthly rent</b>", _CELL),
                Paragraph(f"<b>{_text(_money_en(f.new_total))}</b>", _NUM),
            ],
        ],
        colWidths=[80 * mm, 30 * mm],
    )
    amounts.setStyle(_GRID)
    story += [amounts, Spacer(1, 3 * mm)]

    if raise_:
        deadline = add_months(f.starts_on, -2)
        month = f"{_MONTHS_EN[deadline.month - 1]} {deadline.year}"
        if f.plan_rise_from is not None and f.starts_on == f.plan_rise_from:
            start = (
                f"The new flat rate applies from {_date_en(f.starts_on)}, the start of the "
                "Wirtschaftsplan (the owners' association's budget) from which the higher costs "
                "come, and not earlier. Under § 560 (2) BGB you owe an increase from the "
                "beginning of the month after next at the earliest, counting from the month in "
                "which this letter reaches you."
            )
        else:
            start = (
                f"The new flat rate applies from {_date_en(f.starts_on)}. Under § 560 (2) BGB "
                "you owe the increase from the beginning of the month after next, counting from "
                "the month in which this letter reaches you; the day you receive it is therefore "
                "decisive."
            )
        story.append(
            _p(
                f"{start} If it reaches you only after the end of {month}, the start moves "
                "accordingly."
            )
        )
    else:
        story.append(
            _p(
                f"The new flat rate applies from {_date_en(f.starts_on)}, the day the costs fell "
                "(§ 560 (3) BGB)."
            )
        )
    story.append(Spacer(1, 3 * mm))
    enclosures = _enclosures(content)
    if enclosures:
        story.append(_p("Copies of these documents are enclosed as evidence:"))
        story += [_p(f"– {label}") for label in enclosures]
        story.append(Spacer(1, 3 * mm))
    story.append(KeepTogether([_p("Kind regards,"), _p(content.request.sender_name)]))
    return story


def render_flat_rate_letter(content: LetterContent) -> bytes:
    """The letter as PDF bytes; the same content gives the same bytes."""
    f = content.figures
    req = content.request
    raise_ = f.kind is FlatRateVerdict.RAISE
    addressees = " und ".join(content.tenants)
    story: list = []

    sender = [req.sender_name, *req.sender_address]
    story.append(_p(" · ".join(sender), _SMALL))
    story.append(Spacer(1, 6 * mm))
    a = content.address
    recipient = [
        addressees or "An die Mieterin oder den Mieter",
        f.unit_label,
        f"{a.street} {a.house_number}",
        f"{a.postal_code} {a.city}",
    ]
    story += [_p(line) for line in recipient if line]
    story.append(Spacer(1, 8 * mm))
    story.append(Paragraph(_text(_date(req.sent_on)), _NUM))
    story.append(Spacer(1, 4 * mm))
    story.append(Paragraph(f"<b>{_text(SUBJECT[f.kind])}</b>", _BODY))
    story.append(Spacer(1, 4 * mm))
    story.append(_p(f"Guten Tag {addressees}," if addressees else "Guten Tag,"))
    story.append(Spacer(1, 2 * mm))
    if raise_:
        story.append(
            _p(
                f"die Betriebskosten der Wohnung sind gestiegen, seit Ihre Nebenkostenpauschale "
                f"am {_date(f.set_on)} festgelegt wurde. Nach § 560 Abs. 1 BGB und Ziffer 4.1 "
                "Ihres Mietvertrags lege ich den auf Sie entfallenden Teil der Erhöhung auf die "
                "Pauschale um. Die Gründe im Einzelnen, je Monat für die ganze Wohnung:"
            )
        )
    else:
        story.append(
            _p(
                f"die Betriebskosten der Wohnung sind gesunken, seit Ihre Nebenkostenpauschale am "
                f"{_date(f.set_on)} festgelegt wurde. Nach § 560 Abs. 3 BGB setze ich Ihre "
                "Pauschale um den auf Sie entfallenden Teil herab. Die Gründe im Einzelnen, je "
                "Monat für die ganze Wohnung:"
            )
        )
    story.append(Spacer(1, 2 * mm))

    rows: list[list] = [
        [
            _p("Kostenart", _CELL),
            _p(f"bei Festlegung ({_date(f.set_on)})", _CELL),
            _p(f"jetzt ({_date(f.as_of)})", _CELL),
            _p("Änderung", _CELL),
            _p("Grundlage", _CELL),
        ]
    ]
    for r in f.reasons:
        then_labels = _labels(content, r.then_sources)
        now_labels = _labels(content, r.now_sources)
        if then_labels == now_labels:
            basis = "; ".join(now_labels)
        else:
            basis = f"bisher: {'; '.join(then_labels)}; jetzt: {'; '.join(now_labels)}"
        rows.append(
            [
                _p(REASON_LABEL[r.category], _CELL),
                _p(_money(r.then), _NUM),
                _p(_money(r.now), _NUM),
                _p(_signed(r.change), _NUM),
                _p(basis, _CELL),
            ]
        )
    rows.append(
        [
            Paragraph("<b>Summe</b>", _CELL),
            _p(_money(sum((r.then for r in f.reasons), Decimal("0.00"))), _NUM),
            _p(_money(sum((r.now for r in f.reasons), Decimal("0.00"))), _NUM),
            Paragraph(f"<b>{_text(_signed(f.flat_rise))}</b>", _NUM),
            _p("", _CELL),
        ]
    )
    reasons = Table(rows, colWidths=[46 * mm, 26 * mm, 26 * mm, 22 * mm, 60 * mm], repeatRows=1)
    reasons.setStyle(_GRID)
    story.append(reasons)
    story.append(Spacer(1, 3 * mm))

    story.append(_p("Ihr Anteil", _H2))
    story.append(
        _p(
            f"Die Änderung für die ganze Wohnung beträgt {_signed(f.flat_rise)} im Monat. Sie "
            "wird nach dem Verhältnis der Pauschalen verteilt: Ihre Pauschale von "
            f"{_money(f.pauschale)} geteilt durch die Summe der Pauschalen aller Mietverhältnisse "
            f"der Wohnung von {_money(f.pauschalen_total)} ergibt einen Anteil von "
            f"{_percent(f.share_percent)}. Ihr Anteil: {_signed(f.flat_rise)} × "
            f"{_money(f.pauschale)} ÷ {_money(f.pauschalen_total)} = {_signed(f.rise)} im Monat "
            "(auf den Cent gerundet)."
        )
    )
    story.append(Spacer(1, 2 * mm))
    amounts = Table(
        [
            [_p("Bisherige Nebenkostenpauschale", _CELL), _p(_money(f.pauschale), _NUM)],
            [_p("Änderung", _CELL), _p(_signed(f.new_pauschale - f.pauschale), _NUM)],
            [
                Paragraph("<b>Neue Nebenkostenpauschale</b>", _CELL),
                Paragraph(f"<b>{_text(_money(f.new_pauschale))}</b>", _NUM),
            ],
            [_p("Nettokaltmiete", _CELL), _p(_money(f.cold_rent), _NUM)],
            [
                Paragraph("<b>Neue Monatsmiete insgesamt</b>", _CELL),
                Paragraph(f"<b>{_text(_money(f.new_total))}</b>", _NUM),
            ],
        ],
        colWidths=[80 * mm, 30 * mm],
    )
    amounts.setStyle(_GRID)
    story.append(amounts)
    story.append(Spacer(1, 3 * mm))

    if raise_:
        # The last month the letter may reach the tenant for this start: two before it (the
        # sending month, unless a Wirtschaftsplan's later start decides it, D155 (g5)).
        deadline = add_months(f.starts_on, -2)
        month = f"{_MONTHS[deadline.month - 1]} {deadline.year}"
        if f.plan_rise_from is not None and f.starts_on == f.plan_rise_from:
            start = (
                f"Die neue Pauschale gilt ab dem {_date(f.starts_on)}, dem Beginn des "
                "Wirtschaftsplans, aus dem die höheren Kosten stammen, und nicht früher. Nach "
                "§ 560 Abs. 2 BGB schulden Sie eine Erhöhung frühestens vom Beginn des "
                "übernächsten Monats an, der auf den Zugang dieses Schreibens folgt."
            )
        else:
            start = (
                f"Die neue Pauschale gilt ab dem {_date(f.starts_on)}. Nach § 560 Abs. 2 BGB "
                "schulden Sie die Erhöhung vom Beginn des übernächsten Monats an, der auf den "
                "Zugang dieses Schreibens folgt; maßgeblich ist also der Tag, an dem Sie es "
                "erhalten."
            )
        story.append(
            _p(
                f"{start} Geht es Ihnen erst nach Ende {month} zu, verschiebt sich der Beginn "
                "entsprechend."
            )
        )
    else:
        story.append(
            _p(
                f"Die neue Pauschale gilt ab dem {_date(f.starts_on)}, dem Tag, an dem die Kosten "
                "gesunken sind (§ 560 Abs. 3 BGB)."
            )
        )
    story.append(Spacer(1, 3 * mm))
    enclosures = _enclosures(content)
    if enclosures:
        story.append(_p("Als Nachweis liegen Kopien dieser Unterlagen bei:"))
        story += [_p(f"– {label}") for label in enclosures]
        story.append(Spacer(1, 3 * mm))

    closing = [
        _p("Mit freundlichen Grüßen"),
        Spacer(1, 14 * mm),
        _p("______________________________"),
        _p(req.sender_name),
    ]
    story.append(KeepTogether(closing))
    story += _english_story(content)

    def on_page(canvas, doc) -> None:
        if doc.page > 1:
            canvas.saveState()
            canvas.setFont("Helvetica", 7)
            canvas.drawRightString(A4[0] - 20 * mm, 10 * mm, f"Seite {doc.page}")
            canvas.restoreState()

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=SUBJECT[f.kind],
        author="Hausbuch",
        creator="Hausbuch",
        invariant=1,
    )
    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
    return buffer.getvalue()
