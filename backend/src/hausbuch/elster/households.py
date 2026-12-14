"""The synthetic households of phase 12 step 2 (`households.yaml`, docs/phases/phase-12.md
§14): what the builder's fixtures and `hausbuch elster-validate --fixture` build from.

`@name` stands for a record's id (uuid5 of the name in a namespace of its own, so the same name
is the same id in every household). The placeholders of the identification numbers and the tax
number are filled with test numbers (`test_numbers`): an identification number that starts
with 0 has ELSTER accept it only together with the test mark (ERiC handbook 6.5.2), and the tax
number is the spike's Bavarian test tax number. `placeholders_back` turns an XML built from a
household into the fixtures' placeholder form again.
"""

from __future__ import annotations

import copy
from functools import cache
from importlib.resources import files
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

import yaml

from hausbuch.elster.spike import TEST_TAX_NUMBER
from hausbuch.schemas.elster import ElsterBuildInputs

_NAMESPACE = uuid5(NAMESPACE_URL, "hausbuch:elster:households")


def record_id(name: str) -> UUID:
    return uuid5(_NAMESPACE, name)


def idnr_check_digit(first_ten: str) -> int:
    """The check digit of an identification number (ISO 7064 MOD 11,10, the BZSt's rule)."""
    product = 10
    for ch in first_ten:
        total = (int(ch) + product) % 10 or 10
        product = (total * 2) % 11
    check = 11 - product
    return 0 if check == 10 else check


def make_test_idnr(first_ten: str) -> str:
    """A test identification number: a leading 0, one digit twice, its check digit."""
    if len(first_ten) != 10 or not first_ten.isdigit() or first_ten[0] != "0":
        raise ValueError("a test identification number starts with 0 and has 10 digits")
    return first_ten + str(idnr_check_digit(first_ten))


# Invented, each with one digit twice and the rest once (the structure §139b AO numbers have).
TEST_NUMBERS: dict[str, str] = {
    "{IDNR_A}": make_test_idnr("0123456779"),
    "{IDNR_B}": make_test_idnr("0234567889"),
    "{IDNR_C}": make_test_idnr("0345678991"),
    "{IDNR_P}": make_test_idnr("0456789124"),  # a supported person (step 2c)
    "{STNR}": TEST_TAX_NUMBER,
}


def _resolve(node: Any, numbers: dict[str, str]) -> Any:
    if isinstance(node, dict):
        return {k: _resolve(v, numbers) for k, v in node.items() if not str(k).startswith("_")}
    if isinstance(node, list):
        return [_resolve(v, numbers) for v in node]
    if isinstance(node, str):
        if node.startswith("@"):
            return str(record_id(node[1:]))
        return numbers.get(node, node)
    return node


@cache
def _raw() -> dict[str, Any]:
    text = files("hausbuch.elster").joinpath("households.yaml").read_text(encoding="utf-8")
    return yaml.safe_load(text)["households"]


def names() -> list[str]:
    return list(_raw())


def resolve(node: Any) -> Any:
    """Raw household data with `@name` as its record id and the test numbers in place."""
    return _resolve(node, TEST_NUMBERS)


def raw_household(name: str) -> dict[str, Any]:
    """The household's data before validation (a fixture case changes it first). A household
    may name `append`: items added to a list of the household it merges (YAML cannot extend
    an anchored list), by a slash-separated path."""
    data = copy.deepcopy(resolve(_raw()[name]))
    for path, items in data.pop("append", {}).items():
        node: Any = data
        for part in path.split("/"):
            node = node[int(part)] if isinstance(node, list) else node[part]
        node.extend(items)
    return data


def household(name: str, *, hersteller_id: str | None = None) -> ElsterBuildInputs:
    """The household's builder inputs with test numbers in place of the placeholders and, when
    given, the real Hersteller-ID (never stored; the VM's command passes it)."""
    data = raw_household(name)
    if hersteller_id is not None:
        data["hersteller_id"] = hersteller_id
    return ElsterBuildInputs.model_validate(data)


def placeholders_back(xml: str) -> str:
    for placeholder, number in TEST_NUMBERS.items():
        xml = xml.replace(number, placeholder)
    return xml
