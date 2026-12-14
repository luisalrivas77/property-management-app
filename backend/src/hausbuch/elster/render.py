"""The renderer (docs/phases/phase-12.md §7, §15 step 2; fixtures elster_xml.yaml): the placed
values of a return written as the XML ERiC takes. Pure; it computes nothing but the formats.

- Each value goes to its mapping field (key, part, row_field, person); its form instance is
  the owner (Anlage N), the property or the child (`instance`), or, in Anlage Unterhalt, the
  household block of the supported person (`INSTANCE_CONTEXTS`); a field in a context ELSTER
  repeats per person (a `Person` index) goes to that person's copy; a row to the n-th copy of
  its context's last element (or of the segment its field names in `row_at`).
- An e-Daten field is written only when a person kept a differing value (`send_edaten`,
  D693); a row that goes with an e-Daten sum only together with that sum.
- Formats as the Jahresdokumentation says (§3a): whole euros rounded by the field's rule
  (phase 3 D60), cents and decimals with a comma, dates TT.MM.JJJJ, a period TT.MM-TT.MM, a
  check box X or 1 (left out when not ticked), yes/no 1 or 2, texts cut to the field's length.
  A zero in a field whose format refuses it (G, M) is left out.
- The order is the E10 2026 schema's: the forms in `FORM_ORDER`, within a form the contexts
  and fields in the mapping's order (checked against the schema when the mapping was read), the
  rows in their numbers. A context that would hold only its `Person` index is left out.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from xml.sax.saxutils import escape

from hausbuch.rules.tax.rounding import whole_euros
from hausbuch.schemas.elster import (
    ElsterField,
    ElsterForm,
    ElsterMapping,
    ElsterReturnValues,
    ElsterValue,
)

TEST_MARK = "700000004"  # ELSTER deletes a return carrying it on arrival (handbook 6.5.5)
TH_NAMESPACE = "http://www.elster.de/elsterxml/schema/v11"
# The E10 schema's sequence of the forms the mapping knows (its own order, §3a).
FORM_ORDER: tuple[ElsterForm, ...] = (
    ElsterForm.EST1A,
    ElsterForm.SA,
    ElsterForm.AGB,
    ElsterForm.HA_35A,
    ElsterForm.EST1A_U,
    ElsterForm.KIND,
    ElsterForm.N,
    ElsterForm.V,
    ElsterForm.VOR,
    ElsterForm.AV,
    ElsterForm.VORSATZ,
)
INDEX_FIELDS = frozenset({"Person", "Laufende_Nummer_V"})
# A form that occurs once but repeats a block per instance (D707: one household block of
# Anlage Unterhalt per supported person): the block's element, keyed by the instance.
INSTANCE_CONTEXTS: dict[ElsterForm, str] = {ElsterForm.EST1A_U: "Ang_HH_unt_P_Unt_Leist"}

VALUE_WITHOUT_SOURCE = "elster.value_without_source"
VALUE_UNMAPPED = "elster.value_unmapped"
VALUE_INVALID = "elster.value_invalid"


class RenderError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


def field_for(mapping: ElsterMapping, value: ElsterValue) -> ElsterField | None:
    """The mapping field a placed value goes to; a field mapped once for both owners (Anlage N,
    a per-person context) has no person of its own."""
    for person in (value.person, None):
        for f in mapping.fields:
            if (f.key, f.part, f.row_field, f.person) == (
                value.key,
                value.part,
                value.row_field,
                person,
            ):
                return f
    return None


# --- Formats ------------------------------------------------------------------------------


def _german(number: Decimal, places: int) -> str:
    quantum = Decimal(1).scaleb(-places)
    return f"{number.quantize(quantum):f}".replace(".", ",")


def _period(text: str, with_year: bool) -> str:
    start, _, end = text.partition("/")
    a, b = date.fromisoformat(start), date.fromisoformat(end)
    if with_year:
        return f"{a:%d.%m.%Y}-{b:%d.%m.%Y}"
    return f"{a:%d.%m}-{b:%d.%m}"


def format_value(f: ElsterField, value: ElsterValue) -> str | None:
    """The text the XML carries for a placed value; None when the field is left out (a check
    box not ticked, a zero the format refuses)."""
    v = value.value
    try:
        if f.feldkennung == "Person":
            return f"Person{v}"
        if f.type == "flag":
            if not isinstance(v, bool):
                raise ValueError("a check box is true or false")
            return ("X" if f.format == "X" else "1") if v else None
        if f.type == "yes_no":
            if not isinstance(v, bool):
                raise ValueError("a yes/no field is true or false")
            return "1" if v else "2"
        if isinstance(v, bool):
            raise ValueError("only a check box or a yes/no field is true or false")
        if f.type == "euro_whole":
            whole = whole_euros(Decimal(v), f.rounding)
            return None if whole == 0 and f.format in ("G", "M") else str(whole)
        if f.type == "euro_cent":
            return _german(Decimal(v), 2)
        if f.type == "number":
            return _german(Decimal(v), 2)
        if f.type == "count":
            n = int(Decimal(v))
            return None if n == 0 and f.format == "G" else str(n)
        if f.type == "date":
            return f"{date.fromisoformat(v):%d.%m.%Y}"
        if f.type == "period":
            return _period(v, with_year=f.format == "Z")
        if f.type == "month":
            return f"{int(v):02d}"
        if f.type == "code" and f.codes is not None:
            return f.codes[v]
        text = v.strip()
        if f.max_length is not None:
            text = text[: f.max_length].rstrip()
        return text or None
    except (ArithmeticError, ValueError, KeyError) as exc:
        raise RenderError(VALUE_INVALID, f"{f.form.value} {f.feldkennung} ({value.key})") from exc


# --- The tree -----------------------------------------------------------------------------


@dataclass
class _Node:
    tag: str
    text: str | None = None
    attrs: tuple[tuple[str, str], ...] = ()
    children: list[_Node] = field(default_factory=list)
    _index: dict[tuple[str, object], _Node] = field(default_factory=dict)

    def child(self, tag: str, key: object = None) -> _Node:
        node = self._index.get((tag, key))
        if node is None:
            node = _Node(tag)
            self._index[(tag, key)] = node
            self.children.append(node)
        return node

    def leaf(self, tag: str, text: str) -> None:
        self.children.append(_Node(tag, text))

    def only_index(self) -> bool:
        """Whether nothing but index fields lies below."""
        if not self.children:
            return self.text is None or self.tag in INDEX_FIELDS
        return all(c.only_index() for c in self.children)

    def prune(self) -> None:
        self.children = [c for c in self.children if not (c.children and c.only_index())]
        for c in self.children:
            c.prune()


def _person_contexts(mapping: ElsterMapping) -> dict[ElsterForm, list[str]]:
    """The contexts of a form that repeat per person: those holding a `Person` index in a
    form that occurs once (in the Anlage N the whole form repeats)."""
    out: dict[ElsterForm, list[str]] = {}
    for f in mapping.fields:
        if f.feldkennung == "Person" and f.context and f.repeat == "per_owner":
            out.setdefault(f.form, []).append(f.context)
    return out


def _form_key(f: ElsterField, value: ElsterValue) -> object:
    if f.form is ElsterForm.N:
        return value.person
    if f.form in (ElsterForm.V, ElsterForm.KIND):
        return value.instance
    return None


def _sent(f: ElsterField, value: ElsterValue, values: list[ElsterValue], mapping) -> bool:
    if f.edaten and not value.send_edaten:
        return False
    if f.with_edaten_sum:
        for other in values:
            g = field_for(mapping, other)
            if (
                g is not None
                and g.part == "sum"
                and g.edaten
                and other.key == value.key
                and other.person == value.person
                and other.instance == value.instance
            ):
                return other.send_edaten
        return False
    return True


def payload(values: ElsterReturnValues, mapping: ElsterMapping) -> _Node:
    """The E10 element with every form, as a tree."""
    index = {id(f): n for n, f in enumerate(mapping.fields)}
    person_ctx = _person_contexts(mapping)
    placed: list[tuple[tuple, ElsterField, ElsterValue, str]] = []
    for value in values.values:
        f = field_for(mapping, value)
        if f is None:
            raise RenderError(VALUE_UNMAPPED, f"{value.key} {value.part} {value.row_field or ''}")
        if not value.sources:
            raise RenderError(VALUE_WITHOUT_SOURCE, value.key)
        if not _sent(f, value, values.values, mapping):
            continue
        text = format_value(f, value)
        if text is None:
            continue
        fkey = _form_key(f, value)
        order = (
            FORM_ORDER.index(f.form),
            "" if fkey is None else str(fkey).zfill(4),
            index[id(f)],
            value.person or "",
            value.instance or 0,
            value.row or 0,
        )
        placed.append((order, f, value, text))
    placed.sort(key=lambda p: p[0])
    root = _Node(
        "E10",
        attrs=(("xmlns", mapping.namespace), ("version", str(mapping.form_year))),
    )
    for _, f, value, text in placed:
        node = root.child(f.form.value, _form_key(f, value))
        segments = [s for s in f.context.split("/") if s]
        repeated = next(
            (
                c
                for c in person_ctx.get(f.form, [])
                if f.context == c or f.context.startswith(c + "/")
            ),
            None,
        )
        depth_person = len(repeated.split("/")) if repeated else None
        row_depth = segments.index(f.row_at) + 1 if f.row_at else len(segments)
        for depth, segment in enumerate(segments, start=1):
            key: object = None
            if depth == depth_person:
                key = value.person
            if depth == 1 and INSTANCE_CONTEXTS.get(f.form) == segment:
                key = value.instance
            if f.part == "row" and depth == row_depth:
                key = (key, value.row)
            node = node.child(segment, key)
        node.leaf(f.feldkennung, text)
    root.prune()
    root.children = [c for c in root.children if not c.only_index()]
    return root


def _header(values: ElsterReturnValues) -> _Node:
    h = values.header
    th = _Node("TransferHeader", attrs=(("version", "11"),))
    th.leaf("Verfahren", "ElsterErklaerung")
    th.leaf("DatenArt", "ESt")
    th.leaf("Vorgang", "send-Auth")
    if h.test:
        th.leaf("Testmerker", TEST_MARK)
    receiver = th.child("Empfaenger")
    receiver.attrs = (("id", "L"),)
    receiver.leaf("Ziel", h.state)
    th.leaf("HerstellerID", h.hersteller_id)
    th.leaf("DatenLieferant", h.data_supplier[:45])
    datei = th.child("Datei")
    datei.leaf("Verschluesselung", "CMSEncryptedData")
    datei.leaf("Kompression", "GZIP")
    datei.children.append(_Node("TransportSchluessel"))
    return th


def _write(node: _Node, depth: int, out: list[str]) -> None:
    pad = "  " * depth
    attrs = "".join(f' {k}="{escape(v, {chr(34): "&quot;"})}"' for k, v in node.attrs)
    if node.children:
        out.append(f"{pad}<{node.tag}{attrs}>")
        for c in node.children:
            _write(c, depth + 1, out)
        out.append(f"{pad}</{node.tag}>")
    elif node.text is None:
        out.append(f"{pad}<{node.tag}{attrs}/>")
    else:
        out.append(f"{pad}<{node.tag}{attrs}>{escape(node.text)}</{node.tag}>")


def render(values: ElsterReturnValues, mapping: ElsterMapping) -> str:
    """The whole document: TransferHeader, NutzdatenHeader (the receiving tax office) and the
    return. RenderError names a value without a mapped field, without a source, or with a
    value its field cannot take."""
    if values.tax_year != mapping.form_year:
        raise RenderError(
            VALUE_INVALID, f"a {values.tax_year} return with the {mapping.form_year} mapping"
        )
    root = _Node("Elster", attrs=(("xmlns", TH_NAMESPACE),))
    root.children.append(_header(values))
    block = root.child("DatenTeil").child("Nutzdatenblock")
    nh = block.child("NutzdatenHeader")
    nh.attrs = (("version", "11"),)
    nh.leaf("NutzdatenTicket", "1")
    receiver = nh.child("Empfaenger")
    receiver.attrs = (("id", "F"),)
    receiver.text = values.header.tax_office
    block.child("Nutzdaten").children.append(payload(values, mapping))
    out = ["<?xml version='1.0' encoding='UTF-8'?>"]
    _write(root, 0, out)
    return "\n".join(out) + "\n"
