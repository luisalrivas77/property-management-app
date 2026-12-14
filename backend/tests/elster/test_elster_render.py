"""Phase 12 step 2: the renderer against elster_xml.yaml (docs/phases/phase-12.md §14): each
case's placed values written as ELSTER's XML, a golden file byte for byte, a derived case by
what must be present, absent or counted."""

import xml.etree.ElementTree as ET
from uuid import NAMESPACE_URL, uuid5

import fixture_models_phase12 as phase12
import pytest
from pydantic import ValidationError

from hausbuch.elster import render
from hausbuch.rules.tax import registry
from hausbuch.schemas.elster import ElsterHeader, ElsterReturnValues, ElsterSourceRef, ElsterValue

MAPPING = registry.elster_mapping(2026)
XML = phase12.load("elster_xml")
CASES = {c.name: c for c in XML.cases}


def _dropped(value, drop) -> bool:
    if drop.form is not None:
        f = render.field_for(MAPPING, _value(value))
        return f is not None and f.form == drop.form and value.person == drop.person
    return all(
        getattr(drop, name) is None or getattr(value, name) == getattr(drop, name)
        for name in ("key", "person", "row")
    )


def _value(v) -> ElsterValue:
    labels = [] if v.src is None else [v.src] if isinstance(v.src, str) else v.src
    return ElsterValue(
        key=v.key,
        part=v.part,
        row_field=v.row_field,
        person=v.person,
        instance=v.instance,
        row=v.row,
        value=v.value,
        sources=[
            ElsterSourceRef(kind="return_input", id=uuid5(NAMESPACE_URL, label)) for label in labels
        ],
        send_edaten=v.send_edaten,
        draft=v.draft,
    )


def fixture_values(case):
    if case.values is not None:
        return case.values
    base = CASES[case.base]
    kept = [v for v in base.values if not any(_dropped(v, d) for d in case.drop)]
    return kept + case.add


def _header(case) -> ElsterHeader:
    base = case if case.values is not None else CASES[case.base]
    header = base.header.model_dump()
    if case.base is not None and case.header is not None:
        header |= case.header.model_dump(exclude_none=True)
    return ElsterHeader.model_validate(header)


def rendered(case) -> str:
    values = ElsterReturnValues(
        tax_year=2026, header=_header(case), values=[_value(v) for v in fixture_values(case)]
    )
    return render.render(values, MAPPING)


def _strip(element):
    for e in element.iter():
        e.tag = e.tag.rpartition("}")[2]
    return element


def _find(root, path):
    head, _, rest = path.partition("/")
    if head == "E10":
        base = next(e for e in root.iter("E10"))
        return base.findall(rest)
    th = root.find("TransferHeader")
    return th.findall(rest)


@pytest.mark.parametrize("name", sorted(CASES))
def test_renderer_meets_elster_xml(name):
    case = CASES[name]
    if case.error is not None:
        with pytest.raises((ValidationError, render.RenderError)) as raised:
            rendered(case)
        if isinstance(raised.value, render.RenderError):
            assert raised.value.code == case.error
        else:
            assert "sources" in str(raised.value)
        return
    xml = rendered(case)
    if case.golden is not None:
        assert xml == (phase12.FIXTURES / "golden" / case.golden).read_text(encoding="utf-8")
    if case.expect is None:
        return
    root = _strip(ET.fromstring(xml))
    for path, text in case.expect.present.items():
        found = _find(root, path)
        assert found, path
        assert found[0].text == text, (path, found[0].text)
    for path in case.expect.absent:
        assert not _find(root, path), path
    for path, count in case.expect.count.items():
        assert len(_find(root, path)) == count, path


def test_a_value_of_no_mapped_field_is_refused():
    case = CASES["joint_two_employees_one_flat"]
    values = [_value(v) for v in case.values]
    values.append(values[0].model_copy(update={"key": "vorsatz.nothing"}))
    with pytest.raises(render.RenderError) as raised:
        render.render(
            ElsterReturnValues(tax_year=2026, header=_header(case), values=values), MAPPING
        )
    assert raised.value.code == render.VALUE_UNMAPPED


def test_every_mapped_form_has_its_place_in_the_order():
    assert {f.form for f in MAPPING.fields} <= set(render.FORM_ORDER)
