"""The Gemini route's stand-in for a citation (phase 10 §7.59 2, D667): rules/quote_check.py."""

import pytest

from hausbuch.rules.quote_check import normalized, quote_on_page

PAGES = [
    "Notarrechnung\nKaufpreis: 325.000,00 €\nUrkunde vom 12.02.2026",
    "Grund-\nschuldbestellung\nGebühr – Nr. 21100\nVer­wahrung",
]


@pytest.mark.parametrize(
    ("quote", "page"),
    [
        ("Kaufpreis: 325.000,00 €", 1),
        ("kaufpreis:325.000,00€", 1),  # spacing and case
        ("Kaufpreis:\n  325.000,00 €", 1),
        ("Grundschuldbestellung", 2),  # hyphenated across a line break
        ("Grund-schuldbestellung", 2),
        ("Gebühr - Nr. 21100", 2),  # an en dash in the text
        ("Verwahrung", 2),  # a soft hyphen in the text
        ("Gebühr", 2),  # a decomposed umlaut (NFKC)
    ],
)
def test_a_quote_on_its_page_is_found(quote, page):
    assert quote_on_page(quote, page, PAGES)


@pytest.mark.parametrize(
    ("quote", "page"),
    [
        ("Kaufpreis: 325.000,00 €", 2),  # another page
        ("Kaufpreis: 352.000,00 €", 1),  # a digit differs
        ("Kaufpreis 325.000,00 € netto", 1),  # words added
        ("", 1),
        ("   \n", 1),
        ("Notarrechnung", 0),
        ("Notarrechnung", 3),
    ],
)
def test_anything_else_fails(quote, page):
    assert not quote_on_page(quote, page, PAGES)


def test_no_page_text_finds_nothing():
    assert not quote_on_page("Notarrechnung", 1, [])
    assert not quote_on_page("Notarrechnung", 1, [""])


def test_normalized_keeps_every_character_but_spacing():
    assert normalized("A  b­-−C\n") == "ab--c"
