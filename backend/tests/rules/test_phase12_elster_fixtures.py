"""Phase 12 step 0: the fixtures of steps 2 to 4 point into the 2026 mapping
(tests/fixtures/phase12/elster_xml.yaml and golden/, docs/phases/phase-12.md §14).

The renderer, the check before sending, the Belegabruf comparison and the send service are
built in steps 2 to 4; until then this file checks that every placed value names a mapped
field, that every element of a golden file is a field ELSTER's 2026 schema has under the
mapping's form and context, and that the golden files carry only placeholders and test marks.
The golden files were checked against the E10 2026 schema of ERiC 45.2.6.0 when they were
written; ERiC's own plausibility check runs on them in step 1.
"""

import re
import xml.etree.ElementTree as ET
from decimal import Decimal
from fractions import Fraction

import fixture_models_phase12 as phase12
import pytest

from hausbuch.rules.tax import registry
from hausbuch.rules.tax.elster import convert
from hausbuch.rules.tax.rounding import whole_euros

MAPPING = registry.elster_mapping(2026)
XML = phase12.load("elster_xml")
CASES = {c.name: c for c in XML.cases}
GOLDEN = phase12.FIXTURES / "golden"
E10 = "{http://finkonsens.de/elster/elstererklaerung/est/e10/v2026}"
TH = "{http://www.elster.de/elsterxml/schema/v11}"
FIELD_ID = re.compile(r"^E[0-9]{7}$")


def _field(value):
    """The mapped field a placed value is for (a field mapped once for both owners has no
    person of its own)."""
    for person in (value.person, None):
        for field in MAPPING.fields:
            if (field.key, field.part, field.row_field, field.person) == (
                value.key,
                value.part,
                value.row_field,
                person,
            ):
                return field
    return None


def _dropped(value, drop) -> bool:
    if drop.form is not None:
        field = _field(value)
        return field is not None and field.form == drop.form and value.person == drop.person
    return all(
        getattr(drop, name) is None or getattr(value, name) == getattr(drop, name)
        for name in ("key", "person", "row")
    )


def _values(case):
    if case.values is not None:
        return case.values
    kept = [v for v in CASES[case.base].values if not any(_dropped(v, d) for d in case.drop)]
    return kept + case.add


@pytest.mark.parametrize("name", sorted(CASES))
def test_every_placed_value_names_a_mapped_field(name):
    case = CASES[name]
    if case.error == "elster.value_without_source":
        values = [v for v in _values(case) if v.src]
    else:
        values = _values(case)
    unmapped = [(v.key, v.part, v.row_field, v.person) for v in values if _field(v) is None]
    assert not unmapped


def _leaves(element, path=()):
    for child in element:
        tag = child.tag.removeprefix(E10)
        if len(child):
            yield from _leaves(child, (*path, tag))
        else:
            yield (*path, tag), child.text


def _goldens():
    return sorted(c.golden for c in XML.cases if c.golden)


@pytest.mark.parametrize("golden", _goldens())
def test_golden_elements_are_mapped_fields(golden):
    root = ET.parse(GOLDEN / golden).getroot()
    (payload,) = root.iter(f"{E10}E10")
    assert payload.get("version") == "2026"
    known = {(f.form.value, f.context, f.feldkennung) for f in MAPPING.fields}
    for path, text in _leaves(payload):
        form, *context, name = path
        if name == "Person":  # the person index of a repeated form (derived:person)
            assert text in ("PersonA", "PersonB")
            continue
        assert (form, "/".join(context), name) in known, path
        assert text and text == text.strip(), path


@pytest.mark.parametrize("golden", _goldens())
def test_golden_carries_placeholders_and_the_test_mark(golden):
    text = (GOLDEN / golden).read_text(encoding="utf-8")
    root = ET.fromstring(text)
    header = root.find(f"{TH}TransferHeader")
    assert header.findtext(f"{TH}Testmerker") == "700000004"
    assert header.findtext(f"{TH}HerstellerID") == "{HERSTELLER_ID}"
    assert header.findtext(f"{TH}DatenArt") == "ESt"
    # No identification or tax number but the placeholders (the repo is public).
    assert not re.search(r"\b[0-9]{11}\b|\b[0-9]{13}\b", text)
    for placeholder in ("{STNR}", "{IDNR_A}", "{IDNR_B}"):
        assert placeholder in text


def test_golden_field_ids_are_elster_numbers():
    for golden in _goldens():
        payload = next(ET.parse(GOLDEN / golden).getroot().iter(f"{E10}E10"))
        for path, _ in _leaves(payload):
            name = path[-1]
            index = name in ("Person", "Laufende_Nummer_V")  # a repeated form's index
            assert FIELD_ID.match(name) or path[0] == "Vorsatz" or index, path


def test_derived_cases_point_at_a_case_with_values():
    for case in XML.cases:
        if case.base is not None:
            assert CASES[case.base].values is not None


def _placed(field, value) -> int:
    """A whole-euro value as the XML carries it."""
    return whole_euros(Decimal(value.value), field.rounding)


@pytest.mark.parametrize("name", sorted(CASES))
def test_every_sum_is_the_sum_of_its_rounded_rows(name):
    """Q-O424 as answered: a sum is the sum of its rows as placed, a total adds the placed
    sums, the owners' shares add up to the surplus; the draft's figure rides beside."""
    case = CASES[name]
    values = [v for v in _values(case) if v.src]
    by_id = {f.feldkennung: f for f in MAPPING.fields}
    for v in values:
        field = _field(v)
        if field.draft_source is not None:
            assert v.draft is not None, (name, v.key)
        if field.source not in ("derived:rows_sum", "derived:placed_total"):
            continue
        same = [w for w in values if (w.person, w.instance) == (v.person, v.instance)]

        def total(ids, same=same):
            return sum(
                _placed(by_id[i], w)
                for i in ids
                for w in same
                if _field(w) is not None and _field(w).feldkennung == i
            )

        expected = total(field.adds) - total(field.subtracts)
        assert int(v.value) == expected, (name, v.key, v.value, expected)
    shares = [v for v in values if _field(v).source == "derived:placed_share"]
    for instance in {v.instance for v in shares}:
        parts = [int(v.value) for v in shares if v.instance == instance]
        (surplus,) = [
            int(v.value) for v in values if v.key == "result.surplus" and v.instance == instance
        ]
        assert sum(parts) == surplus, (name, instance)


@pytest.mark.parametrize("conversion", XML.conversions, ids=lambda c: f"{c.name}-{c.input}")
def test_named_conversions(conversion):
    numbers = [Decimal(i) for i in conversion.input]
    if conversion.name == "afa_percent":
        got = [convert.afa_percent(numbers[0])]
    elif conversion.name == "living_area_whole":
        got = [convert.living_area_whole(numbers[0])]
    elif conversion.name == "rows_sum":
        got = [convert.rows_sum(numbers, conversion.rounding)]
    else:
        shares = [Fraction(s) for s in conversion.shares]
        got = convert.placed_shares(int(numbers[0]), shares)
    assert [str(g) for g in got] == conversion.output
