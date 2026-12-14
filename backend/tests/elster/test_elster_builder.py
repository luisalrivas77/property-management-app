"""Phase 12 step 2: the builder against elster_builder.yaml (docs/phases/phase-12.md §14, §15):
a synthetic household (src/hausbuch/elster/households.yaml), changed as a case says, placed
into the 2026 mapping's fields; the placed values, the rendered XML and the to-dos as the case
states them."""

import copy
import time
from decimal import Decimal

import fixture_models_phase12 as phase12
import pytest
from test_elster_render import fixture_values

from hausbuch.elster import builder, households, render
from hausbuch.rules.tax import registry
from hausbuch.schemas.elster import ElsterBuildInputs

MAPPING = registry.elster_mapping(2026)
FIXTURE = phase12.load("elster_builder")
CASES = {c.name: c for c in FIXTURE.cases}
XML_CASES = {c.name: c for c in phase12.load("elster_xml").cases}
COMPARED = ("key", "part", "row_field", "person", "instance", "row", "value", "draft")


def _walk(data, path: str):
    *head, last = path.split("/")
    node = data
    for part in head:
        node = node[int(part)] if isinstance(node, list) else node.setdefault(part, {})
    return node, (int(last) if isinstance(node, list) else last)


def inputs_of(case) -> ElsterBuildInputs:
    data = copy.deepcopy(households.raw_household(case.household))
    for path, value in case.set.items():
        node, last = _walk(data, path)
        if value is None:
            if isinstance(node, dict):
                node.pop(last, None)
            else:
                node[last] = None
        else:
            node[last] = households.resolve(value)
    for path, items in case.append.items():
        node, last = _walk(data, path)
        target = node[last] if isinstance(node, list) else node.setdefault(last, [])
        target.extend(households.resolve(items))
    return ElsterBuildInputs.model_validate(data)


def _norm(name: str, value):
    if value is None:
        return None
    if name == "value" and isinstance(value, bool):
        return value
    if name in ("value", "draft"):
        text = households.placeholders_back(str(value))
        try:
            return str(Decimal(text)) if name == "draft" else text
        except ArithmeticError:
            return text
    return value


def _row(v, names=COMPARED) -> tuple:
    return tuple(_norm(n, getattr(v, n, None)) for n in names)


def _matches(placed, expected) -> bool:
    return all(
        getattr(expected, n) is None
        or _norm(n, getattr(placed, n)) == _norm(n, getattr(expected, n))
        for n in COMPARED
    )


@pytest.mark.parametrize("name", sorted(CASES))
def test_builder_meets_elster_builder(name):
    case = CASES[name]
    built = builder.build(inputs_of(case), MAPPING)
    placed = built.values.values if built.values is not None else []
    for v in placed:  # principle 2
        assert v.sources, (v.key, v.part, v.row_field)
    if case.values_of is not None:
        expected = fixture_values(XML_CASES[case.values_of])
        want = sorted(_row(v) + (v.send_edaten,) for v in expected)
        got = sorted(_row(v) + (v.send_edaten,) for v in placed)
        assert got == want, sorted(set(got) ^ set(want))
    if case.golden is not None:
        xml = households.placeholders_back(render.render(built.values, MAPPING))
        golden = (phase12.FIXTURES / "golden" / case.golden).read_text(encoding="utf-8")
        assert xml == golden
    for p in case.present:
        assert any(_matches(v, p) for v in placed), p
    for a in case.absent:
        assert not any(_matches(v, a) for v in placed), a
    if case.issues is not None:
        got = sorted((i.code, sorted(i.params.items())) for i in built.issues)
        want = sorted((i.code, sorted(i.params.items())) for i in case.issues)
        assert got == want


def test_every_household_is_built_without_gaps_and_fast():
    """The timing of the brief: one full household, built and rendered, well under a second."""
    for name in households.names():
        inputs = households.household(name)
        started = time.perf_counter()
        built = builder.build(inputs, MAPPING)
        render.render(built.values, MAPPING)
        assert time.perf_counter() - started < 1.0, name
        assert built.issues == [], name


def test_a_mapping_of_another_year_is_refused():
    inputs = households.household("joint_two_employees_one_flat")
    with pytest.raises(ValueError):
        builder.build(inputs.model_copy(update={"tax_year": 2025}), MAPPING)
