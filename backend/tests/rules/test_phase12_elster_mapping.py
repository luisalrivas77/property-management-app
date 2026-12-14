"""Phase 12 step 0: the ELSTER field mapping of 2026 against its fixture
(tests/fixtures/phase12/elster_mapping.yaml, docs/phases/phase-12.md §7, §14)."""

import copy

import fixture_models_phase12 as phase12
import pytest
import yaml
from pydantic import ValidationError

from hausbuch.rules.errors import RuleError
from hausbuch.rules.tax import registry
from hausbuch.rules.tax.elster.sources import check_sources, resolves
from hausbuch.schemas.elster import FORMS_OF_THE_RETURN, ElsterMapping

CASES = {c.name: c for c in phase12.load("elster_mapping").cases}
MAPPING_FILE = registry._ELSTER / "2026.yaml"


def _matches(field: dict, ref) -> bool:
    return (
        field["key"] == ref.key
        and field.get("part", "value") == ref.part
        and field.get("row_field") == ref.row_field
        and field.get("person") == ref.person
    )


def _changed(change) -> dict:
    data = copy.deepcopy(yaml.safe_load(MAPPING_FILE.read_text(encoding="utf-8")))
    fields = data["fields"]
    if change.set is not None:
        (field,) = [f for f in fields if _matches(f, change.set)]
        value = change.set.value
        field[change.set.field] = value.split(",") if change.set.field == "adds" else value
    elif change.copy_ is not None:
        (field,) = [f for f in fields if _matches(f, change.copy_)]
        fields.append(copy.deepcopy(field))
    elif change.drop_form is not None:
        data["fields"] = [f for f in fields if f["form"] != change.drop_form.value]
    else:
        data["fields"] = [
            f for f in fields if not (f["key"] == change.drop_rows_of and f.get("part") == "row")
        ]
    return data


def _load_changed(change) -> ElsterMapping:
    loaded = ElsterMapping.model_validate(_changed(change))
    return check_sources(
        loaded, set(registry.rule_set(2026).form.lines), set(registry.anlage_n(2026).form.lines)
    )


@pytest.mark.parametrize("name", sorted(n for n, c in CASES.items() if c.error))
def test_a_bad_mapping_is_refused(name):
    case = CASES[name]
    if case.change is None:
        with pytest.raises(RuleError) as refused:
            registry.elster_mapping(case.year)
        assert refused.value.code == case.error
        return
    with pytest.raises((ValueError, ValidationError)) as refused:
        _load_changed(case.change)
    assert case.error in str(refused.value)


def test_mapping_loads_2026():
    case = CASES["mapping_loads_2026"]
    mapping = registry.elster_mapping(2026)
    assert len(mapping.fields) >= case.fields_at_least
    assert mapping.status == case.status
    assert mapping.source_release == case.source_release
    entries = {e.form: e.status for e in mapping.forms}
    assert {f for f, s in entries.items() if s == "mapped"} == set(case.mapped)
    assert {f for f, s in entries.items() if s == "planned"} == set(case.planned)
    assert set(case.mapped) == FORMS_OF_THE_RETURN


def test_field_sheet_and_xml_share_keys():
    """Every Anlage N and V line with a Kennzahl is placed by a field or listed as not sent."""
    mapping = registry.elster_mapping(2026)
    keys = {f.key for f in mapping.fields}
    placed = set()
    for f in mapping.fields:
        namespace, _, path = f.source.partition(":")
        if namespace in ("anlage_n", "anlage_v"):
            placed |= {path.replace("{row}", str(n)) for n in (1, 2, 3)}
        elif namespace == "v_rows":
            placed.add(path.partition("/")[0])
    not_sent = {n.key for n in mapping.not_sent}
    sheets = {
        "anlage_v": registry.rule_set(2026).form.lines,
        "anlage_n": registry.anlage_n(2026).form.lines,
    }
    for sheet in CASES["field_sheet_and_xml_share_keys"].sheets_covered:
        missing = sorted(
            key
            for key, line in sheets[sheet].items()
            if line.kennzahl and key not in keys | placed | not_sent
        )
        assert missing == [], f"{sheet}: lines with a Kennzahl and no field: {missing}"


def test_edaten_marked_as_released():
    case = CASES["edaten_marked_as_released"]
    mapping = registry.elster_mapping(2026)
    marked = {f.key for f in mapping.fields if f.edaten}
    assert set(case.edaten) <= marked
    assert not set(case.not_edaten) & marked


def test_every_source_resolves_and_a_wrong_one_does_not():
    v_lines = set(registry.rule_set(2026).form.lines)
    n_lines = set(registry.anlage_n(2026).form.lines)
    mapping = registry.elster_mapping(2026)
    questions = frozenset(q.key for q in registry.questionnaire(2026).questions) | {
        q.key for q in mapping.questions_planned
    }
    for field in mapping.fields:
        for source in (field.source, field.draft_source):
            if source is not None:
                assert resolves(source, v_lines, n_lines, questions), source
    for wrong in (
        "answer:property.colour_of_the_door",
        "n_draft:components.dues.items[is_union=maybe].label",
        "n_draft:components.dues.nothing",
        "v_rows:wk.maintenance/colour",
        "fact:child.born_at",
        "identity:owner.shoe_size",
        "derived:guess",
        "anlage_n:commute.route_{row}.speed",
    ):
        assert not resolves(wrong, v_lines, n_lines), wrong


def test_field_ids_are_elsters_own():
    """Every E-number of the mapping is unique within its form, and the whole file names no
    field twice."""
    mapping = registry.elster_mapping(2026)
    seen = {(f.form, f.context, f.feldkennung) for f in mapping.fields}
    assert len(seen) == len(mapping.fields)
