"""DKB's PDF Kontoauszug read by code (phase 6 §19 (b), D431), and the rule that keeps its
overlap with another format from being booked twice (D433); fixture
tests/fixtures/phase6/dkb_pdf.yaml. The import half is in tests/db/test_dkb_pdf_import.py.

Each case's page text is also drawn into a PDF in a fixed-width font, so the bytes path (the
sniff on pypdf's plain text, the reader on its layout text) is replayed, not only the reader.
Invented data only.
"""

import io
from datetime import date
from decimal import Decimal
from uuid import uuid4

import fixture_models_phase6 as phase6
import pytest
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from hausbuch.rules import statements as rules
from hausbuch.rules.errors import RuleError
from hausbuch.schemas.bank import StatementFormat, StoredLine
from hausbuch.services.bank import detect_format, dkb_pdf, parse_statement

DKB = phase6.load("dkb_pdf")
assert isinstance(DKB, phase6.DkbPdfFixture)


def draw(pages: list[str]) -> bytes:
    """The pages as a PDF in Courier, so pypdf's layout mode gives the columns back."""
    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4, invariant=1)
    for page in pages:
        y = 810
        for line in page.splitlines():
            pdf.setFont("Courier", 5.5)
            pdf.drawString(12, y, line)
            y -= 8
        pdf.showPage()
    pdf.save()
    return buf.getvalue()


def _check(statement, balance_error, expect: phase6.DkbPdfExpect) -> None:
    assert statement.format is StatementFormat.DKB_PDF
    assert statement.account_iban == expect.account_iban
    assert statement.account_ref is None
    assert (statement.opening_balance, statement.closing_balance) == (
        expect.opening_balance,
        expect.closing_balance,
    )
    assert balance_error is None  # an unbalanced file is refused (D431 amended)
    assert len(statement.lines) == expect.line_count
    assert sum(line.amount for line in statement.lines) == expect.total
    dates = [line.booking_date for line in statement.lines]
    assert (min(dates), max(dates)) == (expect.first_booking_on, expect.last_booking_on)
    for pinned in expect.lines:
        assert statement.lines[pinned.index] == pinned.line, pinned.description


@pytest.mark.rule
@pytest.mark.parametrize("case", DKB.cases, ids=lambda c: c.id)
def test_dkb_pdf_pages(case):
    pages = DKB.case_pages(case.id)
    if case.error is not None:
        with pytest.raises(RuleError) as refused:
            dkb_pdf.parse_dkb_pages(pages)
        assert refused.value.code == case.error.code
        return
    result = dkb_pdf.parse_dkb_pages(pages)
    _check(result.statement, result.balance_error, case.expect)


@pytest.mark.rule
@pytest.mark.parametrize("case", [c for c in DKB.cases if c.expect], ids=lambda c: c.id)
def test_dkb_pdf_bytes_are_sniffed_and_parsed(case):
    data = draw(DKB.case_pages(case.id))
    assert detect_format(data, "application/pdf") is StatementFormat.DKB_PDF
    outcome = parse_statement(data, "application/pdf")
    _check(outcome.statement, outcome.balance_error, case.expect)


def test_the_notice_rows_wert_date_is_no_booking_but_a_wert_on_a_booking_is_its_value_date():
    pages = DKB.case_pages("two_pages_and_the_rechnungsabschluss")
    edited = pages[1].replace(
        "Kartenzahlung onl                 ", "Kartenzahlung onl / Wert: 07.04.2025", 1
    )
    assert edited != pages[1]
    lines = dkb_pdf.parse_dkb_pages([pages[0], edited]).statement.lines
    card = next(line for line in lines if line.amount == Decimal("-7.49"))
    assert card.value_date == date(2025, 4, 7)
    assert all(line.amount != 0 for line in lines)


def test_any_other_pdf_is_not_sniffed_as_dkb():
    data = draw(["Kontoauszug 4/2025\nSparkasse Beispiel\nDatum Text Betrag"])
    assert detect_format(data, "application/pdf") is not StatementFormat.DKB_PDF


def _stored(fmt: StatementFormat, booked: date, amount: Decimal, excluded: bool) -> StoredLine:
    return StoredLine(
        id=uuid4(),
        account_id=uuid4(),
        format=fmt,
        line_hash="0" * 64,
        booking_date=booked,
        amount=amount,
        excluded_as_duplicate_of=uuid4() if excluded else None,
    )


@pytest.mark.rule
@pytest.mark.parametrize("case", DKB.cover_cases, ids=lambda c: c.id)
def test_covered_by_other_format(case):
    stored = [_stored(s.format, s.booking_date, s.amount, s.excluded) for s in case.stored]
    covered = rules.covered_by_other_format(case.new_format, case.new, stored, held=case.held)
    assert sorted(covered) == case.covered
