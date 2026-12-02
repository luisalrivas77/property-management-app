"""The period a payment pays for (D27; tests/fixtures/phase2/service_period.yaml).

service_period(purpose, booking_date, recurring), first rule that applies:
  1. a range of months in the purpose: MM/YY-MM/YY or MM/YYYY-MM/YYYY -> the first day of its
     first month to the last day of its last month;
  1b. a quarter: Q1-Q4, then a two- or four-digit year after „/“ or a space -> its three months
     (D27 amended 15 Nov 2026: „Q4/2025“ had been read as April 2025);
  2. one month in the purpose, leftmost of: MM/YYYY, MM.YYYY, YYYY-MM, German or English month
     name + YYYY (case-insensitive, the name starting a word; English since D27 amended
     2 Dec 2026) -> that month;
  3. a bare four-digit year (2000-2100) -> that calendar year;
  4. a recurring line -> its booking month;
  5. else None.
A period read from the text counts only when its years lie from PAST_YEARS before the booking
year to FUTURE_YEARS after it; otherwise the next candidate is read (D27 amended 15 Nov 2026:
a house number in a card line, „2093 … Pike“, had become a period for 2093).
The period stands on its own when the purpose states one: January's rent paid on 30 December
is January's (the §11 ten-day rule in phase 3 reads both dates). Digits that belong to a longer
number or a full date (01.03.2027) are not read as a month or a year. A debit card's expiry
in a Sparkasse card line ("Debitk.1 2028-12", phase 6 D160) is not a period the payment is
for, so it is removed before reading.
"""

import calendar
import re
from datetime import date

from hausbuch.schemas.allocation import ServicePeriod

YEAR_MIN = 2000
YEAR_MAX = 2100
# The years a payment plausibly pays for, around its booking year (D27 amended): a back-payment
# for an old year, a prepayment for the next one.
PAST_YEARS = 10
FUTURE_YEARS = 1

_MONTHS = {
    "januar": 1,
    "februar": 2,
    "märz": 3,
    "maerz": 3,
    "april": 4,
    "mai": 5,
    "juni": 6,
    "juli": 7,
    "august": 8,
    "september": 9,
    "oktober": 10,
    "november": 11,
    "dezember": 12,
    # English names that differ from the German ones (D27 amended 2 Dec 2026: a tenant wrote
    # „Flat Rent payment for December 2026“, and „December“ was not read as a month).
    "january": 1,
    "february": 2,
    "march": 3,
    "may": 5,
    "june": 6,
    "july": 7,
    "october": 10,
    "december": 12,
}

# Not preceded by a digit or by "digit." / "digit/" (the day or month of a longer date), not
# followed by a digit or by ".digit" / "/digit" / "-digit".
_START = r"(?<!\d)(?<!\d[./])"
_END = r"(?![./-]?\d)"

_RANGE = re.compile(
    _START + r"(\d{1,2})/(\d{4}|\d{2})\s*-\s*(\d{1,2})/(\d{4}|\d{2})" + _END,
)
_MONTH = re.compile(
    _START
    + r"(?:(?P<mm>\d{1,2})[/.](?P<yyyy>\d{4})"
    + r"|(?P<iso_y>\d{4})-(?P<iso_m>\d{1,2})"
    # A month name starts a word („Dismay 2026“ is no May); the longest name first, so
    # „January“ is never cut to „Januar“.
    + r"|(?<![^\W\d_])(?P<name>"
    + "|".join(sorted(_MONTHS, key=len, reverse=True))
    + r")\s+(?P<name_y>\d{4}))"
    + _END,
    re.IGNORECASE,
)
# „Q4/2025“, „Q4/25“, „Q4.2025“, „Q4-2025“, „Quartal 4/2025“, „Q4 2025“; after a space only a
# four-digit year, so „LIDL Q3 24 BERLIN“ or „Parkhaus Q2 19,50“ is no quarter (review F2, F3).
_QUARTER = re.compile(
    r"(?<![A-Za-z0-9])(?:Q|Quartal\s*)([1-4])"
    + r"(?:[/.-]\s*(\d{4}|\d{2})|\s+(\d{4}))(?![.,/-]?\d)",
    re.IGNORECASE,
)
_YEAR = re.compile(_START + r"(\d{4})" + _END)
# A card and its expiry month, as a Sparkasse card purpose ends: "Debitk.1 2028-12".
_CARD_EXPIRY = re.compile(r"\b(?:Debitk|Kreditk)\.\s*\d+\s+\d{4}-\d{1,2}" + _END, re.IGNORECASE)


def service_period(purpose: str, booking_date: date, recurring: bool) -> ServicePeriod | None:
    text = _CARD_EXPIRY.sub(" ", purpose or "")
    lowest, highest = booking_date.year - PAST_YEARS, booking_date.year + FUTURE_YEARS

    def plausible(*years: int) -> bool:
        return all(lowest <= year <= highest for year in years)

    for m in _RANGE.finditer(text):
        first = _month(m.group(1), m.group(2))
        last = _month(m.group(3), m.group(4))
        if first and last and last >= first and plausible(first[0], last[0]):
            return _months(first, last)
    for m in _QUARTER.finditer(text):
        if (year := _year(m.group(2) or m.group(3))) is not None and plausible(year):
            quarter = int(m.group(1))
            return _months((year, 3 * quarter - 2), (year, 3 * quarter))
    for m in _MONTH.finditer(text):
        if m.group("mm"):
            found = _month(m.group("mm"), m.group("yyyy"))
        elif m.group("iso_y"):
            found = _month(m.group("iso_m"), m.group("iso_y"))
        else:
            found = _month(str(_MONTHS[m.group("name").casefold()]), m.group("name_y"))
        if found and plausible(found[0]):
            return _months(found, found)
    for m in _YEAR.finditer(text):
        if (year := _year(m.group(1))) is not None and plausible(year):
            return ServicePeriod(start=date(year, 1, 1), end=date(year, 12, 31))
    if recurring:
        month = (booking_date.year, booking_date.month)
        return _months(month, month)
    return None


def months_in(period: ServicePeriod) -> int | None:
    """The number of whole calendar months the period covers, or None when it does not start
    on a month's first day and end on a month's last day."""
    start, end = period.start, period.end
    if start.day != 1 or end.day != calendar.monthrange(end.year, end.month)[1]:
        return None
    return (end.year - start.year) * 12 + end.month - start.month + 1


def _year(text: str) -> int | None:
    year = int(text) + 2000 if len(text) == 2 else int(text)
    return year if YEAR_MIN <= year <= YEAR_MAX else None


def _month(mm: str, yy: str) -> tuple[int, int] | None:
    year, month = _year(yy), int(mm)
    if year is None or not 1 <= month <= 12:
        return None
    return year, month


def _months(first: tuple[int, int], last: tuple[int, int]) -> ServicePeriod:
    (y1, m1), (y2, m2) = first, last
    return ServicePeriod(start=date(y1, m1, 1), end=date(y2, m2, calendar.monthrange(y2, m2)[1]))
