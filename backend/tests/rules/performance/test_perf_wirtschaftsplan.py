"""A Wirtschaftsplan's passable monthly part against wirtschaftsplan_passable.yaml, and the two
readers of a stored field (docs/phases/phase-4.md D155 (g1), (g3))."""

from decimal import Decimal

import pytest
from fixture_models_phase4 import PassableFixture, load

from hausbuch.rules.performance.wirtschaftsplan import (
    plan_cost_lines,
    plan_passable,
    printed_passable,
    typed_passable,
)
from hausbuch.schemas.ai import ExtractedValue, SourceRef

FIXTURE = load("wirtschaftsplan_passable")
assert isinstance(FIXTURE, PassableFixture)


@pytest.mark.rule
@pytest.mark.parametrize("case", FIXTURE.cases, ids=lambda c: c.id)
def test_wirtschaftsplan_passable_fixture(case):
    assert plan_passable(case.plan) == case.expect, case.id


def _read(value: str, quote: str, confidence: str = "high") -> ExtractedValue:
    checks = ["cited", "value_in_quote", "validates"] if confidence == "high" else ["cited"]
    return ExtractedValue(
        value=value,
        source=SourceRef(page=1, quote=quote),
        checks=checks,
        confidence=confidence,  # type: ignore[arg-type]
    )


def test_printed_passable_needs_the_word_in_its_quote():
    assert printed_passable(_read("90.00", "davon umlagefähige Kosten: 90,00 EUR")) == Decimal(
        "90.00"
    )
    assert printed_passable(_read("90.00", "auf Mieter umlegbar 90,00")) == Decimal("90.00")
    # the whole advance, read into the passable field: refused
    assert printed_passable(_read("130.00", "Vorschuss auf Bewirtschaftung 130,00")) is None
    assert printed_passable(_read("40.00", "davon nicht umlagefähig 40,00")) is None
    assert printed_passable(_read("90.00", "umlagefähig 90", confidence="medium")) is None
    assert printed_passable(ExtractedValue.missing()) is None


# The API cites a whole page; the recording's page (tests/evals/recordings/wirtschaftsplan.json).
RECORDED_PAGE = (
    "WEG Lindenstraße 7, 10115 Berlin\r\n"
    "Wirtschaftsplan 2026 - Einzelplan WE 3\r\n"
    "gültig ab 01.01.2026\r\n"
    "Hausgeld gesamt monatlich: 310,00 EUR\r\n"
    "davon umlagefähige Kosten: 190,00 EUR\r\n"
    "davon nicht umlagefähig (Verwaltung): 45,00 EUR\r\n"
    "davon Erhaltungsrücklage: 75,00 EUR\r\n"
    "Zahlung an das WEG-Konto DE02 1203 0000 0000 2020 51"
)
ADVANCE_PAGE = (
    "Neufestsetzung der Beträge\n"
    "bisher ab 01.01.2028 Differenz\n"
    "Vorschuss auf Bewirtschaftung 230,00 250,00 20,00\n"
    "Zugang Rücklage 40,00 40,00 0,00\n"
    "Gesamt 270,00 290,00 20,00\n"
    "Die umlagefähigen Kosten entnehmen Sie der Einzelabrechnung."
)


def test_printed_passable_reads_the_values_own_line():
    """D155 (g1), amended after the review: the line that holds the value names the passable
    part; a note elsewhere on the page, or the whole advance's line, does not."""
    assert printed_passable(_read("190.00", RECORDED_PAGE)) == Decimal("190.00")
    assert printed_passable(_read("250.00", ADVANCE_PAGE)) is None
    assert printed_passable(_read("45.00", RECORDED_PAGE)) is None  # „nicht umlagefähig“
    assert printed_passable(_read("70.00", "Kosten\nnicht auf Mieter umlegbar 70,00")) is None
    assert printed_passable(_read("70.00", "Heizung n. umlagefähig 70,00")) is None
    assert printed_passable(_read("1234.56", "umlagefähig gesamt 1.234,56 EUR")) == Decimal(
        "1234.56"
    )
    # the value's digits on another line than the word: refused
    assert printed_passable(_read("90.00", "umlagefähige Kosten:\n90,00 EUR")) is None


def test_typed_passable_is_a_hand_value_without_a_citation():
    typed = ExtractedValue(value="85.00", checks=["validates"], confidence="high")
    assert typed_passable(typed) == Decimal("85.00")
    assert typed_passable(_read("85.00", "umlagefähig 85,00")) is None  # the model's reading
    assert typed_passable(ExtractedValue.missing()) is None
    raw = ExtractedValue(value="ca. 85", checks=[], confidence="low")
    assert typed_passable(raw) is None


def test_cost_lines_parse():
    lines = plan_cost_lines(["Wasser | 1.200,00 € | jährlich | Umlagefähig"])
    assert lines is not None
    assert (lines[0].text, lines[0].monthly, lines[0].mark) == (
        "Wasser",
        Decimal("100"),
        "umlagefaehig",
    )
    assert plan_cost_lines([]) is None
    assert plan_cost_lines(["Wasser | 20,00 | monat"]) is None  # three parts
    assert plan_cost_lines(["Wasser | 20,00 | quartal | umlagefaehig"]) is None
    assert plan_cost_lines(["Wasser | 20,00 | monat | teilweise"]) is None
