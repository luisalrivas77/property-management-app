"""DKB's PDF Kontoauszug of a current account, read by code from its text layer
(docs/phases/phase-6.md §19 (b), D431–D433; fixture tests/fixtures/phase6/dkb_pdf.yaml).

Before this reader the PDF went to the model, whose reading has room for the balances and the
period but not for a list of bookings, so no import was ever created from it (7 Dec 2026). The
statement is read as pypdf's layout extraction places it (one printed row per line, the columns
at their printed positions); `parse_dkb_pages` reads that text, one string per page, so the
fixture pins the layout as text, and `parse_dkb_pdf` is the thin wrapper over the bytes. The
sniff (`looks_like`) needs only labels, so it runs on the plain text the format sniff has.

The layout, as pypdf's layout mode extracts it (one real statement read on the dev box, never
committed):

- Every page with bookings: „Kontoauszug MM/YYYY … Seite n von m“, the account line
  „<product> <account number>, <IBAN in groups of four>“, then the column header „Datum
  Erläuterung Betrag Soll EUR Betrag Haben EUR“. Page 1 starts with „Deutsche Kreditbank AG“,
  the address and the date; it and the pages after it end with the bank's footer, printed at
  the left margin.
- The first row after page 1's header: „Kontostand am DD.MM.YYYY, Auszug Nr. n“ with the
  opening balance in the Haben column.
- One row per booking: the booking date (one date only; no value date is printed), the
  „Erläuterung“ (Kartenzahlung, Basislastschrift, Überweisung, Zahlungseingang, …), the amount
  in the Soll column (printed with „-“) or the Haben column (printed unsigned); then, indented
  to the Erläuterung column, the lines that describe it (the merchant or the counterparty
  first, then the purpose). A notice row (Pflichtinformation) prints 0,00: it is no booking.
- After the last booking, indented: „Kontostand am DD.MM.YYYY um HH:MM Uhr“ with the closing
  balance; then at the margin „Gesamtumsatzsummen Summe Soll EUR<debits> Anzahl<n> Summe Haben
  EUR<credits> Anzahl<m>“. A Rechnungsabschluss page may follow; nothing after the totals is
  read.

Reading rules:

- The account IBAN routes the file (D164); it is returned as `account_iban`, masked and HMAC'd
  on store. The file must name exactly one.
- A line: booking_date = the printed date; value_date only when the Erläuterung names one
  („/ Wert: DD.MM.YYYY“); amount signed (Soll negative, Haben positive; a Soll amount without
  its „-“ or a signed Haben amount is unreadable); booking_text = the Erläuterung; purpose =
  the lines under it, joined by one space; counterparty_name = the first of them, a card
  payment's merchant up to its first „/“ with the dots as spaces, any other's up to „ DATUM “;
  no counterparty IBAN, no reference (D22's content path, as DKB's CSV).
- The file must agree with itself: opening + the lines = closing, and the lines' count and
  sums per column = „Gesamtumsatzsummen“; anything else is statement.pdf_unbalanced, the
  file refused whole (D431 amended 7 Dec 2026: no import, no line; the person uploads the
  CSV export instead), so a layout change fails loudly and never books a wrong figure.
"""

import re
from datetime import date, datetime
from decimal import Decimal

from hausbuch.rules.errors import RuleError
from hausbuch.rules.iban import normalize_iban
from hausbuch.rules.statements import EMPTY, PDF_UNBALANCED, UNPARSABLE
from hausbuch.schemas.bank import ParsedStatement, StatementFormat, StatementLine

from .card_pdf import CardParse
from .consors_pdf import layout_pages

_SNIFF_TEXTS = (
    "Deutsche Kreditbank AG",
    "Erläuterung",
    "Betrag Soll EUR",
    "Betrag Haben EUR",
    "Kontostand am",
)
_AMOUNT = r"-?\d{1,3}(?:\.\d{3})*,\d{2}"
_DATE = r"\d{2}\.\d{2}\.\d{4}"
_GAP = r"\s{2,}"
_OPENING = re.compile(rf"^Kontostand am {_DATE}, Auszug Nr\.\s*\d+{_GAP}(?P<amount>{_AMOUNT})$")
_CLOSING = re.compile(rf"^Kontostand am {_DATE} um \d{{2}}:\d{{2}} Uhr{_GAP}(?P<amount>{_AMOUNT})$")
_TOTALS = re.compile(
    rf"^Gesamtumsatzsummen\s+Summe Soll EUR\s*(?P<debits>{_AMOUNT})\s+Anzahl\s*(?P<n_debits>\d+)"
    rf"\s+Summe Haben EUR\s*(?P<credits>{_AMOUNT})\s+Anzahl\s*(?P<n_credits>\d+)$"
)
_ROW = re.compile(rf"^\s*(?P<date>{_DATE}){_GAP}(?P<text>\S.*?){_GAP}(?P<amount>{_AMOUNT})\s*$")
_IBAN = r"DE\d{2}(?: \d{4}){4} \d{2}"
_ACCOUNT = re.compile(rf"^[A-Za-zÄÖÜäöü][\w-]*(?: [\w-]+)* \d+, (?P<iban>{_IBAN}),?$")
_VALUE_DATE = re.compile(rf"\s*/\s*Wert:\s*(?P<date>{_DATE})\s*$")
_DATUM = re.compile(rf"\s+DATUM {_DATE}.*$")
_CONTINUATION_SLACK = 3  # characters a description line may sit off the Erläuterung column
_CARD_PAYMENT = "Kartenzahlung"


def looks_like(pages: list[str]) -> bool:
    """A DKB current account's PDF statement: its bank, its table's labels, its totals."""
    text = "\n".join(pages)
    return all(label in text for label in _SNIFF_TEXTS) and "Gesamtumsatzsummen" in text


def parse_dkb_pdf(data: bytes) -> CardParse:
    pages = layout_pages(data)
    if pages is None:
        raise RuleError(UNPARSABLE, "the PDF cannot be read")
    return parse_dkb_pages(pages)


class _Row:
    def __init__(self, booked: date, text: str, amount: Decimal) -> None:
        self.booked = booked
        self.text = text
        self.amount = amount
        self.details: list[str] = []


class _Table:
    def __init__(self) -> None:
        self.opening: Decimal | None = None
        self.closing: Decimal | None = None
        self.totals: dict[str, Decimal] | None = None
        self.counts: tuple[int, int] | None = None
        self.rows: list[_Row] = []


def parse_dkb_pages(pages: list[str]) -> CardParse:
    pages = [page.replace("\xa0", " ") for page in pages]
    iban = _iban(pages)
    table = _table(pages)
    if table.opening is None or table.closing is None:
        raise RuleError(UNPARSABLE, "the statement prints no opening or no closing balance")
    lines = [_line(row) for row in table.rows if row.amount != 0]
    if not lines:
        raise RuleError(EMPTY, "the statement holds no line")
    statement = ParsedStatement(
        format=StatementFormat.DKB_PDF,
        account_iban=iban,
        opening_balance=table.opening,
        closing_balance=table.closing,
        lines=lines,
    )
    if not _balanced(table, lines):
        # D431 amended: refused whole. Stored lines of a misread statement would keep
        # the CSV and the bank sync from repairing the period (D433 covers by twins),
        # and no route removes an import.
        raise RuleError(PDF_UNBALANCED, "the lines disagree with the printed balances")
    return CardParse(statement, None)


def _iban(pages: list[str]) -> str:
    found = {
        normalize_iban(m.group("iban"))
        for page in pages
        for line in page.splitlines()
        if (m := _ACCOUNT.match(line.strip()))
    }
    if len(found) != 1:
        raise RuleError(UNPARSABLE, "the statement names no single account IBAN")
    return found.pop()


def _header(lines: list[str]) -> tuple[int, int, int] | None:
    """The column header's line, the Erläuterung column and the Haben column, or None for a
    page without the bookings table."""
    for index, line in enumerate(lines):
        if "Erläuterung" in line and "Betrag Soll EUR" in line and "Betrag Haben EUR" in line:
            return index, line.index("Erläuterung"), line.index("Betrag Haben EUR")
    return None


def _table(pages: list[str]) -> _Table:
    table = _Table()
    for page in pages:
        lines = page.splitlines()
        header = _header(lines)
        if header is None:
            continue
        start, text_col, haben_col = header
        current: _Row | None = None
        for raw in lines[start + 1 :]:
            raw = raw.rstrip()
            stripped = raw.strip()
            if not stripped:
                continue
            if m := _OPENING.match(stripped):
                if table.opening is not None or table.rows:
                    raise RuleError(UNPARSABLE, "the opening balance is not the table's first row")
                table.opening = _money(m.group("amount"))
                current = None
            elif m := _CLOSING.match(stripped):
                table.closing = _money(m.group("amount"))
                current = None
            elif m := _TOTALS.match(" ".join(stripped.split())):
                table.totals = {
                    "debits": _money(m.group("debits")),
                    "credits": _money(m.group("credits")),
                }
                table.counts = (int(m.group("n_debits")), int(m.group("n_credits")))
                return table  # nothing after the totals is read (the Rechnungsabschluss)
            elif (m := _ROW.match(raw)) and raw.index(m.group("date")) < text_col:
                amount = _money(m.group("amount"))
                credit_column = m.end("amount") > haben_col
                if (credit_column and amount < 0) or (not credit_column and amount > 0):
                    raise RuleError(UNPARSABLE, "an amount is printed in the wrong column")
                current = _Row(_day(m.group("date")), m.group("text"), amount)
                table.rows.append(current)
            elif current is not None and abs(_indent(raw) - text_col) <= _CONTINUATION_SLACK:
                current.details.append(" ".join(stripped.split()))
            else:
                current = None  # a footer or a note at the margin ends the row
    return table


def _indent(raw: str) -> int:
    return len(raw) - len(raw.lstrip())


def _line(row: _Row) -> StatementLine:
    text = " ".join(row.text.split())
    value_date = None
    if m := _VALUE_DATE.search(text):
        value_date = _day(m.group("date"))
        text = text[: m.start()]
    return StatementLine(
        booking_date=row.booked,
        value_date=value_date,
        amount=row.amount,
        counterparty_name=_counterparty(text, row.details),
        purpose=" ".join(row.details),
        booking_text=text,
    )


def _counterparty(kind: str, details: list[str]) -> str | None:
    if not details:
        return None
    first = details[0]
    if kind.startswith(_CARD_PAYMENT):
        name = " ".join(first.split("/", 1)[0].replace(".", " ").split())
    else:
        name = _DATUM.sub("", first).strip()
    return name or None


def _balanced(table: _Table, lines: list[StatementLine]) -> bool:
    """Whether the lines agree with the file's own opening and closing balance and with its
    Gesamtumsatzsummen (count and sum per column)."""
    assert table.opening is not None and table.closing is not None
    if table.opening + sum((ln.amount for ln in lines), Decimal(0)) != table.closing:
        return False
    if table.totals is None or table.counts is None:
        return False
    debits = [ln.amount for ln in lines if ln.amount < 0]
    credits = [ln.amount for ln in lines if ln.amount > 0]
    return (
        (len(debits), len(credits)) == table.counts
        and sum(debits, Decimal(0)) == table.totals["debits"]
        and sum(credits, Decimal(0)) == table.totals["credits"]
    )


def _money(text: str) -> Decimal:
    return Decimal(text.replace(".", "").replace(",", "."))


def _day(text: str) -> date:
    return datetime.strptime(text, "%d.%m.%Y").date()
