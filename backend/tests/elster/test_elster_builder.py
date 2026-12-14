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
from hausbuch.rules.tax.elster import blockers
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
    ) and expected.send_edaten in (None, placed.send_edaten)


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
    if case.findings is not None:
        got = [
            (f.form, f.subject, f.kind, f.code) for f in blockers.draft_findings(inputs_of(case))
        ]
        want = [(f.form, str(households.resolve(f.subject)), f.kind, f.code) for f in case.findings]
        assert sorted(got) == sorted(want)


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


def _two_of_each():
    """child_born_in_year with a second flat and a second child, each a copy under its own id;
    the second flat's interest changed to 1,000.00 (no rows of its own: one row)."""
    data = copy.deepcopy(households.raw_household("child_born_in_year"))
    flat = copy.deepcopy(data["properties"][0])
    flat["property_id"] = flat["draft"]["property_id"] = str(households.record_id("property_2"))
    for line in flat["draft"]["lines"]:
        if line["key"] == "wk.interest":
            line["amount"] = "1000.00"
    flat["rows"].pop("wk.interest", None)
    data["properties"].append(flat)
    child = copy.deepcopy(data["children"][0])
    second = str(households.record_id("child_2"))
    facts = []
    for fact in data["facts"]:
        if fact["id"] == child["child_input_id"]:
            facts.append({**copy.deepcopy(fact), "id": second})
        elif fact.get("value", {}).get("child_id") == child["child_input_id"]:
            facts.append(
                {
                    **copy.deepcopy(fact),
                    "id": str(households.record_id("care_2")),
                    "value": {**fact["value"], "child_id": second},
                }
            )
    data["facts"] += facts
    child["child_input_id"] = second
    child["identity_id"] = str(households.record_id("identity_child_2"))
    data["children"].append(child)
    return ElsterBuildInputs.model_validate(data)


def _of(values, instance, form_keys):
    return sorted(
        (v.key, v.part, v.row_field, v.person, v.row, str(v.value))
        for v in values
        if v.instance == instance and v.key.split(".")[0] in form_keys
    )


def test_a_second_flat_and_child_use_only_their_own_values():
    one = builder.build(households.household("child_born_in_year"), MAPPING)
    two = builder.build(_two_of_each(), MAPPING)
    assert two.issues == []
    placed = two.values.values
    child_keys = {"child"}
    assert _of(placed, 2, child_keys) == _of(placed, 1, child_keys) != []
    assert _of(placed, 1, child_keys) == _of(one.values.values, 1, child_keys)
    v_keys = {"header", "income", "wk", "result", "afa"}
    assert _of(placed, 1, v_keys) == _of(one.values.values, 1, v_keys)

    def value(instance, key, part="sum"):
        return next(
            int(v.value) for v in placed if (v.instance, v.key, v.part) == (instance, key, part)
        )

    interest_1 = value(1, "wk.interest")
    assert value(2, "wk.interest") == 1000
    assert value(2, "wk.total", "value") == value(1, "wk.total", "value") - interest_1 + 1000
    assert value(2, "result.surplus", "value") == value(2, "income.total", "value") - value(
        2, "wk.total", "value"
    )
    assert value(2, "result.owner_a", "value") + value(2, "result.owner_b", "value") == value(
        2, "result.surplus", "value"
    )
    assert render.render(two.values, MAPPING).count("<Laufende_Nummer_V>") in (0, 2)
