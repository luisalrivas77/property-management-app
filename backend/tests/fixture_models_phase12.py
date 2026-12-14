"""Shapes of the phase 12 YAML fixtures (docs/phases/phase-12.md §14).

Loading a fixture through these models is itself a test (tests/test_fixtures_valid.py). Every
identity in them is invented (owner A and B, child C, invented identification and tax
numbers that only have the right shape); the Hersteller-ID is the placeholder
`{HERSTELLER_ID}` the test replaces (D701). The fixtures are the contract the code of steps 1
to 5 has to meet.

The runners: tests/rules/test_phase12_elster_mapping.py (the mapping, step 0). The XML, the
check before sending, the certificates fetched and the send state are steps 2 to 4's; until
then only their shape and their references into the 2026 mapping are checked here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import Field, model_validator

from hausbuch.schemas.common import Schema
from hausbuch.schemas.elster import ElsterForm

FIXTURES = Path(__file__).parent / "fixtures" / "phase12"


def raw(name: str) -> Any:
    return yaml.safe_load((FIXTURES / f"{name}.yaml").read_text(encoding="utf-8"))


# --- elster_mapping.yaml --------------------------------------------------------------


class FieldRef(Schema):
    key: str
    part: Literal["value", "row", "sum"] = "value"
    row_field: str | None = None
    person: Literal["A", "B"] | None = None


class SetChange(FieldRef):
    field: Literal["source", "feldkennung", "format", "type", "context", "repeat"]
    value: str


class MappingChange(Schema):
    set: SetChange | None = None
    copy_: FieldRef | None = Field(default=None, alias="copy")
    drop_form: ElsterForm | None = None
    drop_rows_of: str | None = None

    @model_validator(mode="after")
    def _one(self) -> MappingChange:
        given = [v for v in (self.set, self.copy_, self.drop_form, self.drop_rows_of) if v]
        if len(given) != 1:
            raise ValueError("a change does exactly one thing")
        return self


class MappingCase(Schema):
    name: str
    year: int | None = None
    change: MappingChange | None = None
    error: str | None = None
    fields_at_least: int | None = None
    mapped: list[ElsterForm] = Field(default_factory=list)
    planned: list[ElsterForm] = Field(default_factory=list)
    status: Literal["provisional", "final"] | None = None
    source_release: str | None = None
    sheets_covered: list[Literal["anlage_n", "anlage_v"]] = Field(default_factory=list)
    edaten: list[str] = Field(default_factory=list)
    not_edaten: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _shape(self) -> MappingCase:
        if (self.year is None) == (self.change is None):
            raise ValueError("a case loads a year's file or changes the 2026 file")
        return self


class MappingFixture(Schema):
    cases: list[MappingCase]


MODELS: dict[str, type[Schema]] = {
    "elster_mapping": MappingFixture,
}


def load(name: str) -> Any:
    return MODELS[name].model_validate(raw(name))


# The cases each fixture must carry (spec §14; a file may carry more). A case renamed or
# dropped here is a spec change.
CASES = {
    "elster_mapping": {
        "mapping_loads_2026",
        "source_must_resolve",
        "key_mapped_once",
        "every_form_of_the_return_has_fields",
        "field_sheet_and_xml_share_keys",
    },
}
