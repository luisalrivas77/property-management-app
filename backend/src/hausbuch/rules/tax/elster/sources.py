"""Where an ELSTER field's value comes from (docs/phases/phase-12.md §7, D702): the check
that every `source` of a mapping names something that exists. Pure; the registry runs it when
it loads a year's mapping, so a mistyped source fails the load, never a send.

A source is `<namespace>:<path>` (schemas.elster.SOURCE_PATTERN):
- `anlage_v:<line key>`, `anlage_n:<line key>`: a line of the year's form mapping (the field
  sheet's own keys); `{row}` in an Anlage N key stands for a row's number (a commute route).
- `v_draft:<path>`, `n_draft:<path>`: a path through AnlageVDraft or AnlageNDraft.
- `v_rows:<Anlage V line key>/<label|issuer|date|total|amount>`: the line's sources as rows.
- `fact:<return_input kind>.<path>`: a field of a stored fact (RETURN_INPUT_VALUES).
- `answer:<question key>`: a yearly question's stored answer (the year's questionnaire, or a
  question the mapping lists as planned for step 2).
- `identity:<IdentityField>`, `derived:<DerivedValue>`, `const:<value>`.

A path segment may filter a list, `items[insurance_type=liability,accident]`: the field must
exist on the list's items and every value must be one its type allows.
"""

from __future__ import annotations

import re
import types
from typing import Literal, Union, get_args, get_origin

from pydantic import BaseModel

from hausbuch.schemas.elster import (
    V_ROW_FIELDS,
    DerivedValue,
    ElsterMapping,
    IdentityField,
    identity_field_resolves,
)
from hausbuch.schemas.employment import RETURN_INPUT_VALUES, AnlageNDraft
from hausbuch.schemas.tax import AnlageVDraft

SOURCE_UNRESOLVED = "elster.source_unresolved"
ROW_NUMBERS = (1, 2, 3)  # the Anlage N's commute routes
_SEGMENT = re.compile(r"^([a-z_][a-z0-9_]*)(?:\[([a-z_][a-z0-9_]*)=([A-Za-z0-9_,]+)\])?$")


def _inner(annotation: object) -> object:
    """The model or value type behind Optional[...] and list[...]."""
    while True:
        origin = get_origin(annotation)
        if origin in (Union, types.UnionType):
            args = [a for a in get_args(annotation) if a is not type(None)]
            if len(args) != 1:
                return annotation
            annotation = args[0]
        elif origin is list:
            annotation = get_args(annotation)[0]
        else:
            return annotation


def _value_allowed(annotation: object, value: str) -> bool:
    kind = _inner(annotation)
    if get_origin(kind) is Literal:
        return value in {str(a) for a in get_args(kind)}
    if kind is bool:
        return value in ("true", "false")
    return True


def walk(model: type[BaseModel], path: str) -> bool:
    """Whether `path` (dot-separated segments, each with an optional filter) names a field
    reachable from `model`."""
    node: object = model
    for segment in path.split("."):
        match = _SEGMENT.match(segment)
        if match is None or not (isinstance(node, type) and issubclass(node, BaseModel)):
            return False
        name, filter_field, filter_values = match.groups()
        field = node.model_fields.get(name)
        if field is None:
            return False
        node = _inner(field.annotation)
        if filter_field is not None:
            if not (isinstance(node, type) and issubclass(node, BaseModel)):
                return False
            target = node.model_fields.get(filter_field)
            if target is None:
                return False
            if not all(_value_allowed(target.annotation, v) for v in filter_values.split(",")):
                return False
    return True


def _fact(path: str) -> bool:
    head, dot, rest = path.partition(".")
    match = _SEGMENT.match(head)
    if match is None or not dot:
        return False
    kind, filter_field, filter_values = match.groups()
    model = RETURN_INPUT_VALUES.get(kind)  # type: ignore[call-overload]
    if model is None:
        return False
    if filter_field is not None:
        target = model.model_fields.get(filter_field)
        if target is None or not all(
            _value_allowed(target.annotation, v) for v in filter_values.split(",")
        ):
            return False
    return walk(model, rest)


def resolves(
    source: str, v_lines: set[str], n_lines: set[str], questions: frozenset[str] = frozenset()
) -> bool:
    """Whether a mapping source names something that exists, given the year's Anlage V and
    Anlage N line keys and question keys."""
    namespace, _, path = source.partition(":")
    if namespace == "answer":
        return path in questions
    if namespace == "anlage_v":
        return path in v_lines
    if namespace == "anlage_n":
        if "{row}" in path:
            return all(path.replace("{row}", str(n)) in n_lines for n in ROW_NUMBERS)
        return path in n_lines
    if namespace == "v_draft":
        return walk(AnlageVDraft, path)
    if namespace == "n_draft":
        return walk(AnlageNDraft, path)
    if namespace == "v_rows":
        key, slash, attr = path.partition("/")
        return bool(slash) and key in v_lines and attr in V_ROW_FIELDS
    if namespace == "fact":
        return _fact(path)
    if namespace == "identity":
        return path in {f.value for f in IdentityField} and identity_field_resolves(path)
    if namespace == "derived":
        return path in {d.value for d in DerivedValue}
    return namespace == "const" and bool(path)


def check_sources(
    mapping: ElsterMapping,
    v_lines: set[str],
    n_lines: set[str],
    questions: frozenset[str] = frozenset(),
) -> ElsterMapping:
    """Every field's source and draft figure resolves, and every not-sent key is a line of
    its sheet; returns the mapping. ValueError elster.source_unresolved names the first that
    does not. A planned question is no question the questionnaire already asks."""
    planned = frozenset(q.key for q in mapping.questions_planned)
    if planned & questions:
        raise ValueError(f"{SOURCE_UNRESOLVED}: planned and asked: {sorted(planned & questions)}")
    known = questions | planned
    for field in mapping.fields:
        for source in (field.source, field.draft_source):
            if source is not None and not resolves(source, v_lines, n_lines, known):
                raise ValueError(
                    f"{SOURCE_UNRESOLVED}: {field.form.value} {field.feldkennung} "
                    f"({field.key}): {source!r} names nothing"
                )
    for entry in mapping.not_sent:
        lines = v_lines if entry.sheet == "anlage_v" else n_lines
        if entry.key not in lines:
            raise ValueError(
                f"{SOURCE_UNRESOLVED}: not_sent {entry.key!r} is no {entry.sheet} line"
            )
    return mapping
