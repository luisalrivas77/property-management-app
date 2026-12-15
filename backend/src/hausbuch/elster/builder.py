"""The builder (docs/phases/phase-12.md §5, §15 step 2; fixtures elster_builder.yaml): what a
workspace stores (`ElsterBuildInputs`) placed into the fields of the year's ELSTER mapping.
Pure; no I/O.

Principle 1: the builder computes no euro figure. It takes each field's value from the source
the mapping names (a draft's line, a draft's item, a fact, an identity, an answer, a named
conversion) and adds rows only as Q-O424 says (every sum the sum of its rounded rows, the
Anlage V's totals of the placed sums, the owners' shares split from the placed surplus). A
value the stored data do not hold is not placed; when the return needs it (ELSTER's
Pflichtfeld, an identity field §6 names, a row's describing text) it is a gap, `elster.gap`,
and an unanswered yearly question is `elster.questions_open`. A zero amount or count is not
placed unless ELSTER requires the field.

Scopes: the Anlage N repeats per owner with a draft, the Anlage V per property, the Anlage
Kind per child; a context holding a `Person` index repeats per owner (ESt 1 A's benefits, the
statutory contributions of the Anlage Vorsorgeaufwand); a field of one person names it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel

from hausbuch.rules.tax.elster import convert
from hausbuch.rules.tax.rounding import whole_euros
from hausbuch.schemas.elster import (
    ChildFiling,
    DerivedValue,
    ElsterBuild,
    ElsterBuildInputs,
    ElsterField,
    ElsterForm,
    ElsterHeader,
    ElsterIssue,
    ElsterMapping,
    ElsterReturnValues,
    ElsterSourceRef,
    ElsterValue,
    FilingAnswer,
    OwnerFiling,
    PropertyFiling,
    SupportedPersonFiling,
    VRowDetail,
)
from hausbuch.schemas.employment import (
    SUPPORTED_BOXES,
    MaintenanceMeansFact,
    MaintenancePaymentFact,
    ReturnInputFact,
    SupportedPersonFact,
)
from hausbuch.schemas.tax import SourceRef

D = DerivedValue
RULE = ElsterSourceRef(kind="elster_mapping")
# Identity fields a return can go without (§6); every other one is a gap when missing.
OPTIONAL_IDENTITY = frozenset(
    {
        "owner.title",
        "household.house_number_suffix",
        "household.address_extra",
        "household.phone",
        "child.last_name",
        "supported_person.death_date",  # only for a person who died in the year
        "supported_person.spouse_name",  # only with a spouse living there
    }
)
REPLACEMENT_LABELS = {
    "elterngeld": "Elterngeld",
    "mutterschaftsgeld": "Mutterschaftsgeld",
    "krankengeld": "Krankengeld",
    "arbeitslosengeld": "Arbeitslosengeld",
    "kurzarbeitergeld": "Kurzarbeitergeld",
    "other": "Lohnersatzleistung",
}
MOVABLE_LABELS = {"einbaukueche": "Einbauküche"}
TELECOM_LABEL = "Telekommunikationskosten (Arbeitsanteil)"  # D705 (5)
CHURCH_TAX_LINES = (
    "pay.church_tax",
    "pay.church_tax_spouse",
    "pay.church_tax_class_6",
    "pay.church_tax_spouse_class_6",
)
# D705 (1): a draft line two blocks of the form carry together: phase 4b's dues line holds the
# union dues of line 58 too, so it is placed when the sums of both blocks add up to it.
SPLIT_LINES = {"dues.associations": ("dues.associations", "dues.union")}
# D705 (1): the Anlage N lines a derived value carries (the church tax rows of Anlage SA).
DERIVED_LINES = {D.CHURCH_TAX_WITHHELD.value: CHURCH_TAX_LINES}
# Required derived values whose missing source is its own to-do (an identity field's gap names
# the others, the sender's name and street among them).
DERIVED_GAPS = frozenset({"derived:property_street"})
# D705 (8): a row value that is a person's answer: missing, it is an open question on its row.
ROW_QUESTIONS = {"derived:childcare_period": "childcare_cost.period"}
LETTING_PLANNED = ("property.holiday_flat", "property.short_term_letting")  # D705 (13)
UMLAGEN_KEYS = frozenset(
    {"income.umlagen", "income.umlagen_settlement", "income.umlagen_not_agreed"}
)
# D705 (6): the to-do „Lohnsteuerbescheinigung fehlt“ (the check names it alike).
PAY_UNKNOWN = {"form": "N", "key": "pay.gross", "field": "wage_certificate"}
# The Anlage V lines whose rows the service reads from the line's sources (`v_rows:`).
ROW_AMOUNT_FIELDS = ("amount", "total")
# A row's describing values: missing on a placed row, each is a gap on that row (D705 (4)).
DESCRIBING = frozenset({"label", "period", "address", "kind"})


@dataclass(frozen=True)
class _Scope:
    """Where a field is being placed: the owner (Anlage N, a person's context or field), the
    property and its number, the child and its number."""

    owner: OwnerFiling | None = None
    prop: PropertyFiling | None = None
    child: ChildFiling | None = None
    person: SupportedPersonFiling | None = None  # Anlage Unterhalt's household block (D707)
    instance: int | None = None


@dataclass
class _Found:
    """A resolved source: one value (or a list of rows), each with its sources."""

    rows: list[tuple[Any, list[ElsterSourceRef]]] = field(default_factory=list)
    many: bool = False  # a list source (rows), not one value


def _refs(sources: Iterable[SourceRef]) -> list[ElsterSourceRef]:
    out: list[ElsterSourceRef] = []
    for s in sources:
        ref = ElsterSourceRef(kind=s.kind, id=s.id)
        if ref not in out:
            out.append(ref)
    return out


def _input(id_: UUID) -> list[ElsterSourceRef]:
    return [ElsterSourceRef(kind="return_input", id=id_)]


def _scalar(value: Any) -> Any:
    """A value as the renderer takes it: decimals and numbers as strings, dates ISO."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal | int):
        return str(value)
    return str(value)


def _empty(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, bool):
        return False
    if isinstance(value, Decimal | int):
        return value == 0
    if isinstance(value, str):
        if not value.strip():
            return True
        try:
            return Decimal(value) == 0
        except ArithmeticError:
            return False
    return False


# --- Walking a draft or a fact ----------------------------------------------------------


def _segments(path: str) -> list[tuple[str, str | None, set[str] | None]]:
    out = []
    for seg in path.split("."):
        name, _, rest = seg.partition("[")
        if rest:
            fname, _, values = rest.rstrip("]").partition("=")
            out.append((name, fname, set(values.split(","))))
        else:
            out.append((name, None, None))
    return out


def _carrier(obj: Any, fallback: list[ElsterSourceRef]) -> list[ElsterSourceRef]:
    for name in ("input_id", "tax_input_id"):
        value = getattr(obj, name, None)
        if isinstance(value, UUID):
            return [
                ElsterSourceRef(
                    kind="return_input" if name == "input_id" else "tax_input", id=value
                )
            ]
    sources = getattr(obj, "sources", None)
    if isinstance(sources, list) and sources and isinstance(sources[0], SourceRef):
        return _refs(sources)
    return fallback


def _matches(obj: Any, fname: str | None, allowed: set[str] | None) -> bool:
    if fname is None:
        return True
    value = getattr(obj, fname, None)
    if isinstance(value, bool):
        value = "true" if value else "false"
    return str(value) in (allowed or set())


def walk(root: Any, path: str, sources: list[ElsterSourceRef]) -> _Found:
    """The values at `path` below `root` (a list on the way makes rows), each with the sources
    of the nearest item that names its record; an item of a list without the value gives a
    row of None (D705 (4))."""
    nodes: list[tuple[Any, list[ElsterSourceRef]]] = [(root, sources)]
    many = False
    segments = _segments(path)
    for depth, (name, fname, allowed) in enumerate(segments):
        last = depth == len(segments) - 1
        nxt: list[tuple[Any, list[ElsterSourceRef]]] = []
        for obj, src in nodes:
            if obj is None:
                continue
            value = getattr(obj, name, None)
            if isinstance(value, list):
                many = True
                for item in value:
                    if _matches(item, fname, allowed):
                        nxt.append((item, _carrier(item, src)))
            elif value is not None and _matches(value, fname, allowed):
                nxt.append((value, _carrier(value, src) if isinstance(value, BaseModel) else src))
            elif value is None and last and many:
                # D705 (4): an item without the value keeps its place, so a row's fields
                # stay together; the missing value is the row's own gap
                nxt.append((None, src))
        nodes = nxt
    return _Found(rows=nodes, many=many)


# --- The builder ------------------------------------------------------------------------


class _Builder:
    def __init__(self, inputs: ElsterBuildInputs, mapping: ElsterMapping) -> None:
        self.inputs = inputs
        self.mapping = mapping
        self.values: list[ElsterValue] = []
        self.issues: list[ElsterIssue] = []
        self.owners = {o.person: o for o in inputs.owners}
        self.facts_by_id = {f.id: f for f in inputs.facts}
        self.by_value_key: dict[tuple, list[ElsterField]] = {}
        for f in mapping.fields:
            self.by_value_key.setdefault((f.key, f.part, f.row_field), []).append(f)
        # D705 (1): the draft lines a placed value read, (form, person or instance, line key)
        self.used: set[tuple[str, str | int | None, str]] = set()
        self.person_contexts = {
            (f.form, f.context)
            for f in mapping.fields
            if f.feldkennung == "Person" and f.context and f.repeat == "per_owner"
        }

    # --- issues

    def gap(self, f: ElsterField, scope: _Scope, extra: dict[str, str] | None = None) -> None:
        params = {"form": f.form.value, "key": f.key}
        person = f.person or (scope.owner.person if scope.owner is not None else None)
        if person is not None and not (f.form is ElsterForm.V or f.form is ElsterForm.KIND):
            params["person"] = person
        if scope.instance is not None:
            params["instance"] = str(scope.instance)
        if f.namespace == "identity":
            params["field"] = f.path
        params |= extra or {}
        self.issue("elster.gap", params)

    def issue(self, code: str, params: dict[str, str], refs: Iterable[UUID] = ()) -> None:
        for existing in self.issues:
            if existing.code == code and existing.params == params:
                existing.refs.extend(r for r in refs if r not in existing.refs)
                return
        self.issues.append(
            ElsterIssue(code=code, severity="blocker", params=params, refs=list(refs))
        )

    # --- placing

    def place(
        self,
        f: ElsterField,
        scope: _Scope,
        value: Any,
        sources: list[ElsterSourceRef],
        *,
        row: int | None = None,
        draft: Decimal | None = None,
    ) -> None:
        if f.type == "text" and isinstance(value, str):
            text = convert.elster_text(value)
            if text is None:  # a character ELSTER's set does not have: never guessed at
                extra = {"field": f.row_field or "text", "reason": "charset"}
                self.gap(f, scope, extra | ({"row": str(row)} if row is not None else {}))
                return
            value = text
        person = f.person
        if person is None and scope.owner is not None and self._personal(f):
            person = scope.owner.person
        self._mark(f, scope)
        self.values.append(
            ElsterValue(
                key=f.key,
                part=f.part,
                row_field=f.row_field,
                person=person,
                instance=scope.instance,
                row=row,
                value=_scalar(value),
                sources=sources or [RULE],
                draft=draft,
            )
        )

    def _mark(self, f: ElsterField, scope: _Scope) -> None:
        """D705 (1): the draft lines this field reads count as carried into the return."""
        for source in (f.source, f.draft_source):
            ns, _, path = (source or "").partition(":")
            if ns == "anlage_n" and scope.owner is not None:
                self.used.add(("N", scope.owner.person, path))
            elif ns in ("anlage_v", "v_rows") and scope.prop is not None:
                self.used.add(("V", scope.instance, path.split("/")[0]))
            elif ns == "derived":
                for key in DERIVED_LINES.get(path, ()):
                    for o in self.inputs.owners:
                        self.used.add(("N", o.person, key))

    def unplaced_lines(self) -> None:
        """D705 (1), the safety net: a non-zero draft line that is neither placed, nor listed
        in `not_sent`, nor e-Daten, is `elster.line_not_placed` naming the line."""
        not_sent = {(n.sheet, n.key) for n in self.mapping.not_sent}
        edaten = set()
        for f in self.mapping.fields:
            if f.edaten or f.with_edaten_sum:
                for source in (f.source, f.draft_source):
                    ns, _, path = (source or "").partition(":")
                    if ns in ("anlage_n", "anlage_v"):
                        edaten.add((ns, path))
        drafts: list[tuple[str, str, str | int | None, Any]] = [
            ("anlage_n", "N", o.person, o.anlage_n) for o in self.inputs.owners if o.anlage_n
        ]
        drafts += [
            ("anlage_v", "V", n, p.draft) for n, p in enumerate(self.inputs.properties, start=1)
        ]
        for sheet, form, who, draft in drafts:
            for line in draft.lines:
                if not (line.amount if line.amount is not None else line.ticked):
                    continue
                key = line.key
                pattern = re.sub(r"^commute\.route_[0-9]+\.", "commute.route_{row}.", key)
                if (sheet, key) in not_sent or (sheet, pattern) in edaten or (sheet, key) in edaten:
                    continue
                if key in SPLIT_LINES and form == "N":
                    if self._split_carried(key, str(who), line.amount):
                        continue
                elif (form, who, key) in self.used or (form, who, pattern) in self.used:
                    continue
                where = {"person": str(who)} if form == "N" else {"instance": str(who)}
                self.issue("elster.line_not_placed", {"form": form, "key": key, **where})

    def _split_carried(self, key: str, person: str, amount: Decimal | None) -> bool:
        """A split line is carried when its blocks' sums add up to it within their rows."""
        keys = SPLIT_LINES[key]
        mine = [v for v in self.values if v.key in keys and v.person == person]
        sums = [Decimal(v.value) for v in mine if v.part == "sum"]
        rows = sum(1 for v in mine if v.part == "row" and v.row_field == "amount")
        return bool(sums) and abs(sum(sums) - (amount or 0)) < max(rows, 1)

    def _personal(self, f: ElsterField) -> bool:
        if f.form is ElsterForm.N or f.person is not None:
            return True
        return any(
            form == f.form and (f.context == c or f.context.startswith(c + "/"))
            for form, c in self.person_contexts
        )

    # --- scopes

    def scopes(self, form: ElsterForm, fields: list[ElsterField]) -> Iterator[_Scope]:
        if form is ElsterForm.N:
            for o in self.inputs.owners:
                if o.anlage_n is not None:
                    yield _Scope(owner=o)
        elif form is ElsterForm.V:
            for n, p in enumerate(self.inputs.properties, start=1):
                yield _Scope(prop=p, instance=n)
        elif form is ElsterForm.KIND:
            for n, c in enumerate(self.inputs.children, start=1):
                yield _Scope(child=c, instance=n)
        elif form is ElsterForm.EST1A_U:
            for n, p in enumerate(self.supported(), start=1):
                yield _Scope(person=p, instance=n)
        else:
            yield _Scope()

    def field_scopes(self, f: ElsterField, scope: _Scope) -> Iterator[_Scope]:
        """A once-form's field of one person, or in a per-person context, per owner."""
        if scope.owner is not None or f.form in (ElsterForm.N, ElsterForm.V, ElsterForm.KIND):
            yield scope
            return
        if f.person is not None:
            owner = self.owners.get(f.person)
            if owner is not None:
                yield _Scope(owner=owner)
            return
        if self._personal(f):
            for o in self.inputs.owners:
                yield _Scope(owner=o)
            return
        yield scope

    # --- resolving a source

    def resolve(self, f: ElsterField, scope: _Scope, source: str | None = None) -> _Found:
        source = source or f.source
        ns, _, path = source.partition(":")
        if ns == "const":
            value: Any = {"true": True, "false": False}.get(path, path)
            return _Found(rows=[(value, [RULE])])
        if ns == "identity":
            return self.identity(path, scope)
        if ns == "derived":
            return self.derived(D(path), f, scope)
        if ns == "anlage_n":
            return self.anlage_n(path, scope)
        if ns == "anlage_v":
            return self.anlage_v(path, scope)
        if ns == "n_draft":
            if scope.owner is None or scope.owner.anlage_n is None:
                return _Found()
            found = walk(scope.owner.anlage_n, path, [])
            if path.startswith("components.other.items"):
                found.rows = [r for r in found.rows if not self._ferry(r[1])]
            return found
        if ns == "v_draft":
            if scope.prop is None:
                return _Found()
            found = walk(
                scope.prop.draft,
                path,
                [ElsterSourceRef(kind="property", id=scope.prop.property_id)],
            )
            if path == "movable_assets.label":
                found.rows = [(MOVABLE_LABELS.get(v, v), s) for v, s in found.rows]
            return found
        if ns == "v_rows":
            return self.v_rows(path, scope)
        if ns == "fact":
            return self.fact(path, f, scope)
        if ns == "answer":
            return self.answer(path, scope)
        raise ValueError(f"unknown source {source}")

    def _ferry(self, refs: list[ElsterSourceRef]) -> bool:
        for r in refs:
            fact = self.facts_by_id.get(r.id) if r.id is not None else None
            if fact is not None and getattr(fact.value, "expense_class", None) == "ferry_flight":
                return True
        return False

    def identity(self, path: str, scope: _Scope) -> _Found:
        subject, _, attr = path.partition(".")
        if subject == "owner":
            holder, row_id = (
                (scope.owner.identity, scope.owner.identity_id) if scope.owner else (None, None)
            )
        elif subject == "household":
            hh = self.inputs.household
            holder, row_id = hh.identity, hh.identity_id
        elif subject == "supported_person":
            holder, row_id = (
                (scope.person.identity, scope.person.identity_id) if scope.person else (None, None)
            )
        else:
            holder, row_id = (
                (scope.child.identity, scope.child.identity_id) if scope.child else (None, None)
            )
        value = getattr(holder, attr, None) if holder is not None else None
        if value is None or row_id is None:
            return _Found()
        ref = [ElsterSourceRef(kind="filer_identity", id=row_id)]
        if isinstance(value, dict):  # the contributors' names of the year (D707 fix 6)
            names = value.get(self.inputs.tax_year, [])
            return _Found(rows=[(v, ref) for v in names], many=True)
        return _Found(rows=[(value, ref)])

    def anlage_n(self, path: str, scope: _Scope) -> _Found:
        draft = scope.owner.anlage_n if scope.owner else None
        if draft is None:
            return _Found()
        lines = {line.key: line for line in draft.lines}
        if "{row}" in path:
            routes = draft.components.commute.routes if draft.components.commute else []
            counted = {k.split(".")[1] for k in lines if k.startswith("commute.route_")}
            rows = []
            for n, route in enumerate(routes, start=1):
                if f"route_{n}" not in counted:
                    break  # review R8: a route the draft gives no line (too_many_routes)
                key = path.replace("{row}", str(n))
                line = lines.get(key)
                if line is not None:
                    rows.append((line.amount, _refs(line.sources)))
                    continue
                fact = self.facts_by_id.get(route.input_id)
                if fact is not None and fact.withdrawn:
                    fact = None
                attr = key.rpartition(".")[2]
                value = None
                if fact is not None:
                    if attr == "period":
                        value = f"{fact.value.period_from}/{fact.value.period_to}"
                    else:
                        value = getattr(fact.value, attr, None)
                rows.append((value, _input(route.input_id)))
            return _Found(rows=rows, many=True)
        line = lines.get(path)
        if line is None:
            return _Found()
        value = line.ticked if line.amount is None else line.amount
        return _Found(rows=[(value, _refs(line.sources))])

    def anlage_v(self, path: str, scope: _Scope) -> _Found:
        if scope.prop is None:
            return _Found()
        for line in scope.prop.draft.lines:
            if line.key == path:
                value = line.ticked if line.amount is None else line.amount
                sources = _refs(line.sources) or [
                    ElsterSourceRef(kind="property", id=scope.prop.property_id)
                ]
                return _Found(rows=[(value, sources)])
        return _Found()

    def v_rows(self, path: str, scope: _Scope) -> _Found:
        """D702: the line's rows as the service read them from its sources; when they do not
        add up to the draft's line, the line as one row under its own label."""
        key, _, attr = path.partition("/")
        if scope.prop is None:
            return _Found()
        line = next((ln for ln in scope.prop.draft.lines if ln.key == key), None)
        if line is None or line.amount is None or line.amount == 0:
            return _Found(many=True)
        details = scope.prop.rows.get(key, [])
        if not details or sum(d.amount for d in details) != line.amount:
            sources = list(line.sources) or [SourceRef(kind="property", id=scope.prop.property_id)]
            details = [
                VRowDetail(label=line.label, total=line.amount, amount=line.amount, sources=sources)
            ]
        attr_of = {"date": "dated"}.get(attr, attr)
        return _Found(rows=[(getattr(d, attr_of), _refs(d.sources)) for d in details], many=True)

    def fact(self, path: str, f: ElsterField, scope: _Scope) -> _Found:
        head, _, rest = path.partition(".")
        kind, fname, allowed = _segments(head)[0]
        rows: list[tuple[Any, list[ElsterSourceRef]]] = []
        for fact in self.inputs.facts:
            if (
                fact.kind.value != kind
                or fact.withdrawn
                or not _matches(fact.value, fname, allowed)
            ):
                continue
            if not self._fact_in_scope(fact, scope):
                continue
            if fact.kind.value == "household_services" and not fact.value.paid_to_account:
                continue  # §35a Abs. 5 S. 3: paid in cash it does not count (cash_services)
            if isinstance(fact.value, MaintenancePaymentFact) and fact.value.cash:
                continue  # D707 (2'): cash does not count (maintenance)
            found = walk(fact.value, rest, _input(fact.id))
            if not found.rows and not found.many and f.part == "row":
                found.rows = [(None, _input(fact.id))]  # D705 (4): the fact keeps its row
            rows.extend(found.rows)
        return _Found(rows=rows, many=f.part == "row")

    def _fact_in_scope(self, fact: ReturnInputFact, scope: _Scope) -> bool:
        if scope.person is not None:
            if isinstance(fact.value, SupportedPersonFact):
                return fact.id == scope.person.year_input_id
            if isinstance(fact.value, MaintenancePaymentFact):
                return fact.value.supported_person_id == scope.person.person_input_id
            return False
        if scope.child is not None:
            if fact.kind.value == "child":
                return fact.id == scope.child.child_input_id
            return getattr(fact.value, "child_id", None) == scope.child.child_input_id
        if scope.owner is not None and fact.owner_id is not None:
            return fact.owner_id == scope.owner.owner_id
        return True

    def answer(self, key: str, scope: _Scope) -> _Found:
        answers: list[FilingAnswer] = scope.prop.answers if scope.prop else self.inputs.answers
        for a in answers:
            if a.key == key and a.confirmed and a.value is not None and a.answer_id is not None:
                return _Found(
                    rows=[
                        (
                            a.value == "yes",
                            [ElsterSourceRef(kind="questionnaire_answer", id=a.answer_id)],
                        )
                    ]
                )
        return _Found()

    # --- named values

    def derived(self, d: DerivedValue, f: ElsterField, scope: _Scope) -> _Found:
        inp = self.inputs
        hh = inp.household
        hh_ref = (
            [ElsterSourceRef(kind="filer_identity", id=hh.identity_id)] if hh.identity_id else []
        )

        def one(value: Any, refs: list[ElsterSourceRef]) -> _Found:
            return _Found() if value is None or not refs else _Found(rows=[(value, refs)])

        if d is D.TAX_YEAR:
            return one(str(inp.tax_year), [RULE])
        if d is D.VERSION_COPYRIGHT:
            return one(inp.copyright, [RULE])
        if d is D.FORM_SEQUENCE:
            return one(str(scope.instance), [RULE])
        if d is D.PERSON:
            o = scope.owner
            return one(o.person, [ElsterSourceRef(kind="owner", id=o.owner_id)]) if o else _Found()
        if d is D.SENDER_NAME:
            a = self.owners["A"]
            name = " ".join(p for p in (a.identity.first_name, a.identity.last_name) if p)
            refs = (
                [ElsterSourceRef(kind="filer_identity", id=a.identity_id)] if a.identity_id else []
            )
            ok = a.identity.first_name and a.identity.last_name
            return one(name[:45] if ok else None, refs)
        if d is D.SENDER_STREET:
            i = hh.identity
            street = (
                f"{i.street} {i.house_number or ''}{i.house_number_suffix or ''}".strip()
                if i.street
                else None
            )
            return one(street[:30] if street else None, hh_ref)
        if d is D.JOINT_ASSESSMENT:
            return one(True if hh.joint and len(inp.owners) == 2 else None, [RULE])
        if d in (D.ACCOUNT_HOLDER_A, D.ACCOUNT_HOLDER_B):
            holder = hh.identity.account_holder or ""
            letter = "A" if d is D.ACCOUNT_HOLDER_A else "B"
            return one(True if hh.identity.iban and letter in holder else None, hh_ref)
        if d is D.REPLACEMENT_BENEFIT_LABEL:
            rows = []
            for fact in self._owner_facts("replacement_income", scope):
                rows.append((REPLACEMENT_LABELS[fact.value.benefit], _input(fact.id)))
            return _Found(rows=rows, many=True)
        if d is D.WORK_ROOM_LABEL:
            n = scope.owner.anlage_n if scope.owner else None
            room = n.components.work_room if n else None
            return one("Häusliches Arbeitszimmer", _input(room.input_id)) if room else _Found()
        if d in (D.OTHER_ITEM_LABEL, D.OTHER_ITEM_AMOUNT):
            n = scope.owner.anlage_n if scope.owner else None
            if n is None:
                return _Found(many=True)
            rows = []
            tel = n.components.telecom
            if tel is not None and tel.amount:
                value = TELECOM_LABEL if d is D.OTHER_ITEM_LABEL else tel.amount
                rows.append((value, _input(tel.input_id)))
            attr = "label" if d is D.OTHER_ITEM_LABEL else "amount"
            items = walk(n, f"components.other.items.{attr}", [])
            rows += [r for r in items.rows if not self._ferry(r[1])]
            return _Found(rows=rows, many=True)
        if d is D.SUPPORTED_IDNR:
            person = scope.person
            idnr = person.identity.idnr if person is not None else None
            if (
                idnr is None
                or person is None
                or person.identity_id is None
                or idnr in self._owner_idnrs()
            ):
                return _Found()  # missing or an owner's: the maintenance pass names the gap
            return _Found(
                rows=[(idnr, [ElsterSourceRef(kind="filer_identity", id=person.identity_id)])]
            )
        if d is D.TRAINING_REIMBURSED:
            # D706 (1): line 66 beside the training rows; phase 4b's amounts are what was paid
            # after the employer's reimbursement, so it is 0 (ERiC rule 100200165)
            n = scope.owner.anlage_n if scope.owner else None
            training = n.components.training if n else None
            if training is None or not training.items:
                return _Found()
            return one(Decimal(0), [r for i in training.items for r in _input(i.input_id)])
        if d is D.FERRY_FLIGHT_LABEL:
            found = self.anlage_n("other.ferry_flight", scope)
            return one("Flug- und Fährkosten", found.rows[0][1]) if found.rows else _Found()
        if d in (D.TRIP_DAY_TRIP_DAYS, D.TRIP_TRAVEL_DAYS, D.TRIP_FULL_DAYS, D.TRIP_BREAKFAST_CUT):
            n = scope.owner.anlage_n if scope.owner else None
            trips = [  # D705 (3): phase 4b's Trips.lines() set, a trip paid back in full is none
                t
                for t in (n.components.trips.trips if n and n.components.trips else [])
                if t.reimbursement != "full"
            ]
            if d is D.TRIP_BREAKFAST_CUT:  # with a hotel cost the cut is inside line 74
                trips = [t for t in trips if t.hotel == 0]
            attr = {
                D.TRIP_DAY_TRIP_DAYS: "day_trip_days",
                D.TRIP_TRAVEL_DAYS: "travel_days",
                D.TRIP_FULL_DAYS: "full_days",
                D.TRIP_BREAKFAST_CUT: "breakfast_cut",
            }[d]
            total = sum(
                (getattr(t, attr) for t in trips), Decimal(0) if attr == "breakfast_cut" else 0
            )
            refs = [r for t in trips for r in _input(t.input_id)]
            return one(total, refs) if trips else _Found()
        if d is D.PROPERTY_STREET:
            addr = scope.prop.draft.header.address if scope.prop else None
            refs = (
                [ElsterSourceRef(kind="property", id=scope.prop.property_id)] if scope.prop else []
            )
            return one(f"{addr.street} {addr.house_number}" if addr else None, refs)
        if d is D.AFA_KIND:
            afa = scope.prop.draft.afa if scope.prop else None
            return one("1" if afa and afa.amount else None, _refs(afa.sources) if afa else [])
        if d is D.AFA_PERCENT:
            afa = scope.prop.draft.afa if scope.prop else None
            if afa is None or afa.rate is None:
                return _Found()
            return one(str(convert.afa_percent(afa.rate)), _refs(afa.sources) or [RULE])
        if d is D.LIVING_AREA_WHOLE:
            area = scope.prop.draft.header.living_area_m2 if scope.prop else None
            if area is None:
                return _Found()
            refs = [ElsterSourceRef(kind="property", id=scope.prop.property_id)]
            return one(str(convert.living_area_whole(area)), refs)
        if d is D.SUPPLEMENTARY_HEALTH_SUM:
            total, refs = Decimal(0), []
            for fact in self._owner_facts("other_insurance", scope):
                for item in fact.value.items or []:
                    if item.insurance_type == "supplementary_health":
                        total += item.amount
                        refs += _input(fact.id)
            return one(total, refs) if refs else _Found()
        if d in (D.CHURCH_TAX_LABEL, D.CHURCH_TAX_WITHHELD):
            rows = []
            for o in self.inputs.owners:
                lines = [
                    ln
                    for ln in (o.anlage_n.lines if o.anlage_n else [])
                    if ln.key in CHURCH_TAX_LINES
                ]
                total = sum((ln.amount or Decimal(0) for ln in lines), Decimal(0))
                if total:
                    refs = _refs(s for ln in lines for s in ln.sources)
                    label = "Kirchensteuer laut Lohnsteuerbescheinigung"
                    rows.append((label if d is D.CHURCH_TAX_LABEL else total, refs))
            for fact in self._church_assessments("church_tax_paid"):  # D705 (14)
                label = "Kirchensteuer laut Bescheid"
                rows.append(
                    (label if d is D.CHURCH_TAX_LABEL else fact.value.amount, _input(fact.id))
                )
            return _Found(rows=rows, many=True)
        if d is D.CHURCH_TAX_REFUNDED:
            refunds = self._church_assessments("church_tax_refunded")
            if len(refunds) > 1:  # line 4 has one field: the assessments' refunds in one sum
                self.issue(
                    "elster.gap",
                    {"form": "SA", "key": "sa.church_tax_refunded", "field": "one_row"},
                    [r.id for r in refunds],
                )
                return _Found()
            return one(refunds[0].value.amount, _input(refunds[0].id)) if refunds else _Found()
        if d is D.CHILDCARE_PERIOD:
            rows = []
            for fact in self._childcare(scope):
                v = fact.value
                period = f"{v.period_from}/{v.period_to}" if v.period_from else None
                rows.append((period, _input(fact.id)))
            return _Found(rows=rows, many=True)
        if d in (D.PARENTS_HOUSEHOLD_PERIOD, D.CHILD_HOUSEHOLD_PERIOD):
            care = self._childcare(scope)
            if not care:
                return _Found()  # the household block of the childcare costs, only with them
            name = "parents_household" if d is D.PARENTS_HOUSEHOLD_PERIOD else "household"
            periods = {
                f"{getattr(c.value, name + '_from')}/{getattr(c.value, name + '_to')}"
                for c in care
                if getattr(c.value, name + "_from") is not None
            }
            if not periods:
                self.issue(
                    "elster.questions_open",
                    {"key": "childcare_cost.household_period", "instance": str(scope.instance)},
                )
                return _Found()
            if len(periods) > 1:  # the child's rows answered it differently
                self.gap(f, scope, {"field": name + "_period"})
                return _Found()
            return one(periods.pop(), [r for c in care for r in _input(c.id)])
        if d is D.CHILD_KINDERGELD_YEAR:
            c = scope.child
            return one(c.kindergeld_year, _input(c.child_input_id)) if c else _Found()
        if d is D.CHILD_PERIOD:
            c = scope.child
            if c is None:
                return _Found()
            period = f"{c.period_from.isoformat()}/{c.period_to.isoformat()}"
            if f.key in ("child.parents_household", "child.our_household") and not any(
                getattr(x.value, "child_id", None) == c.child_input_id
                for x in self.inputs.facts
                if x.kind.value == "childcare_cost" and not x.withdrawn
            ):
                return _Found()  # the household block of the childcare costs, only with them
            if f.part == "row":
                care = self.fact("childcare_cost.amount", f, scope)
                return _Found(rows=[(period, s) for _, s in care.rows], many=True)
            return one(period, _input(c.child_input_id))
        raise ValueError(f"{d} is placed by the sums")  # rows_sum, placed_total, placed_share

    def _church_assessments(self, expense_class: str) -> list[ReturnInputFact]:
        return [
            f
            for f in self.inputs.facts
            if f.kind.value == "special_expense"
            and not f.withdrawn
            and f.value.expense_class == expense_class
        ]

    def _childcare(self, scope: _Scope) -> list[ReturnInputFact]:
        if scope.child is None:
            return []
        return [
            f
            for f in self.inputs.facts
            if f.kind.value == "childcare_cost"
            and not f.withdrawn
            and f.value.child_id == scope.child.child_input_id
        ]

    def _owner_facts(self, kind: str, scope: _Scope) -> list[ReturnInputFact]:
        return [
            f
            for f in self.inputs.facts
            if f.kind.value == kind
            and not f.withdrawn
            and (scope.owner is None or f.owner_id == scope.owner.owner_id)
        ]

    # --- one form

    def form(self, form: ElsterForm) -> None:
        fields = [f for f in self.mapping.fields if f.form is form]
        once: list[ElsterField] = []
        if form is ElsterForm.EST1A_U:  # the Opfergrenze block: once, with a household block
            once = [f for f in fields if f.repeat == "once"]
            fields = [f for f in fields if f.repeat != "once"]
        sums = {"derived:rows_sum", "derived:placed_total", "derived:placed_share"}
        scopes = list(self.scopes(form, fields))
        if once and scopes:
            self.maintenance_means(once)
        for scope in scopes:
            blocks: dict[tuple[str, str], list[ElsterField]] = {}
            for f in fields:
                if f.source in sums:
                    continue
                if f.part == "row":
                    blocks.setdefault((f.key, f.context), []).append(f)
                    continue
                for s in self.field_scopes(f, scope):
                    self.value_field(f, s)
            for block in blocks.values():
                for s in self.field_scopes(block[0], scope):
                    self.row_block(block, s)
            for f in fields:
                if f.source in sums:
                    for s in self.field_scopes(f, scope):
                        self.sum_field(f, s)
            self.drop_lonely_index(form, scope)
            if form is ElsterForm.V:
                self.umlagen_stated(scope)

    def umlagen_stated(self, scope: _Scope) -> None:
        """ERiC rule 100750265: rent placed and nothing said about the passed-on operating
        costs (an amount, a settlement, or „not agreed“) is refused; it is a to-do instead."""
        placed = {v.key for v in self.values if v.instance == scope.instance}
        if "income.rent_total" in placed and not placed & UMLAGEN_KEYS:
            self.issue(
                "elster.gap",
                {"form": "V", "key": "income.umlagen", "instance": str(scope.instance)},
            )

    def value_field(self, f: ElsterField, scope: _Scope) -> None:
        if f.namespace == "answer":
            found = self.resolve(f, scope)
            if not found.rows:
                self.issue(
                    "elster.questions_open",
                    {
                        "key": f.path,
                        **({"instance": str(scope.instance)} if scope.instance else {}),
                    },
                )
                return
        elif f.feldkennung == "Person":
            return  # placed with the person's first value (drop_lonely_index)
        else:
            found = self.resolve(f, scope)
        value = found.rows[0][0] if found.rows else None
        if value is None:
            if self._needed(f, scope):
                self.gap(f, scope)
            return
        if _empty(value) and not f.required:
            return  # a zero is not placed unless ELSTER requires the field
        value, refs = found.rows[0]
        if f.type == "flag" and value is not True:
            return
        self.place(f, scope, value, refs)

    def _needed(self, f: ElsterField, scope: _Scope) -> bool:
        if f.namespace == "identity":
            optional = f.path in OPTIONAL_IDENTITY
            return not optional and not (f.path.startswith("owner.") and scope.owner is None)
        return f.required and (f.namespace != "derived" or f.source in DERIVED_GAPS)

    def row_block(self, block: list[ElsterField], scope: _Scope) -> None:
        self._other_insurance_gaps(block, scope)
        resolved = {f.row_field: (f, self.resolve(f, scope)) for f in block}
        lengths = [len(found.rows) for _, found in resolved.values() if found.many]
        if lengths:
            count = max(lengths)
        else:  # D705 (2): single values only (the work room) are one row
            count = 1 if any(found.rows for _, found in resolved.values()) else 0
        if count == 0:
            return
        amount_field = next((rf for rf in ROW_AMOUNT_FIELDS if rf in resolved), None)
        if block[0].key == "commute.route":
            amount_field = "km"
        n = 0
        for i in range(count):
            row: dict[str, tuple[Any, list[ElsterSourceRef]]] = {}
            for rf, (_, found) in resolved.items():
                if found.many:
                    if i < len(found.rows):
                        row[rf] = found.rows[i]
                elif found.rows:
                    row[rf] = found.rows[0]
            if amount_field is not None and _empty(row.get(amount_field, (None,))[0]):
                continue
            n += 1
            for rf, (f, _) in resolved.items():
                value, refs = row.get(rf, (None, []))
                if value is None or (f.type in ("count",) and _empty(value)):
                    if f.source in ROW_QUESTIONS:  # D705 (8): a person's answer is missing
                        where = {"instance": str(scope.instance)} if scope.instance else {}
                        self.issue(
                            "elster.questions_open",
                            {"key": ROW_QUESTIONS[f.source], **where, "row": str(n)},
                        )
                    elif rf in DESCRIBING:  # D705 (4): the row's own gap
                        self.gap(f, scope, {"field": rf, "row": str(n)})
                    continue
                if isinstance(value, str) and not value.strip():
                    continue
                if f.type == "flag" and value is not True:
                    continue
                self.place(f, scope, value, refs, row=n)

    def _other_insurance_gaps(self, block: list[ElsterField], scope: _Scope) -> None:
        if not block[0].key.startswith("vor.other."):
            return
        for fact in self.inputs.facts:
            if fact.kind.value != "other_insurance" or fact.withdrawn:
                continue
            if scope.owner is not None and fact.owner_id not in (None, scope.owner.owner_id):
                continue
            items = fact.value.items or []
            # Q-O425 as built: an item of type other, or a row without items, asks its kind
            if not items or any(i.insurance_type == "other" for i in items):
                self.issue(
                    "elster.gap",
                    {
                        "form": "VOR",
                        "key": "vor.other",
                        "field": "insurance_type",
                        "insurance_type": "other",
                    },
                    refs=[fact.id],
                )

    def _placed(
        self, form: ElsterForm, scope: _Scope, person: str | None
    ) -> list[tuple[ElsterField, ElsterValue]]:
        out = []
        for v in self.values:
            if v.instance != scope.instance or v.person != person:
                continue
            g = self._field_of(v)
            if g is not None and g.form is form:
                out.append((g, v))
        return out

    def sum_field(self, f: ElsterField, scope: _Scope) -> None:
        person = f.person or (scope.owner.person if scope.owner and self._personal(f) else None)
        placed = self._placed(f.form, scope, person)
        draft = None
        if f.draft_source is not None:
            found = self.resolve(f, scope, f.draft_source)
            draft = (
                found.rows[0][0] if found.rows and isinstance(found.rows[0][0], Decimal) else None
            )
        if f.source == "derived:placed_share":
            self.share(f, scope, placed, draft)
            return

        def euros(ids: list[str]) -> tuple[list[int], list[ElsterSourceRef]]:
            """Q-O424: each placed row (or sum) rounded to whole euros by the sum's rule; rows
            in cents are added first and rounded once (D705 (10), ERiC's rule 1073)."""
            amounts, refs, cents = [], [], []
            for g, v in placed:
                if g.feldkennung in ids and not isinstance(v.value, bool):
                    if g.type == "euro_cent":
                        cents.append(Decimal(v.value))
                    else:
                        amounts.append(convert.rows_sum([Decimal(v.value)], f.rounding))
                    refs += [r for r in v.sources if r not in refs]
            if cents:
                amounts.append(convert.cents_sum(cents, f.rounding))
            return amounts, refs

        adds, refs = euros(f.adds)
        subs, sub_refs = euros(f.subtracts)
        if not adds and not subs and not f.required:
            return
        total = convert.placed_total(adds, subs)
        if total == 0 and not f.required:
            return
        refs += [r for r in sub_refs if r not in refs]
        self.place(f, scope, total, refs or [RULE], draft=draft)
        # D705 (1): each row moves the sum by less than a euro; more means a lost part
        if (
            f.source == "derived:rows_sum"
            and draft is not None
            and (f.draft_source or "").partition(":")[2] not in SPLIT_LINES
            and abs(Decimal(total) - draft) >= max(len(adds) + len(subs), 1)
        ):
            ns, _, line = (f.draft_source or "").partition(":")
            where = (
                {"person": person}
                if f.form is ElsterForm.N and person
                else ({"instance": str(scope.instance)} if scope.instance else {})
            )
            self.issue("elster.line_not_placed", {"form": f.form.value, "key": line, **where})

    def share(self, f: ElsterField, scope: _Scope, placed, draft: Decimal | None) -> None:
        prop = scope.prop
        surplus = next((v for g, v in placed if g.key == "result.surplus"), None)
        if prop is None or surplus is None:
            return
        persons = ["A", "B"]
        index = 0 if f.key.endswith("owner_a") else 1
        owners = [self.owners.get(p) for p in persons]
        by_id = {o.owner_id: o for o in prop.draft.owners}
        parts = [by_id.get(o.owner_id) if o else None for o in owners]
        present = [p for p in parts if p is not None]
        if parts[index] is None or not present:
            return
        split = convert.placed_shares(int(surplus.value), [p.share for p in present])
        value = split[present.index(parts[index])]
        self.place(f, scope, value, surplus.sources, draft=parts[index].amount)

    def drop_lonely_index(self, form: ElsterForm, scope: _Scope) -> None:
        """Place a context's `Person` index where the person has any other value in it."""
        for f in self.mapping.fields:
            if f.form is not form or f.feldkennung != "Person":
                continue
            for s in self.field_scopes(f, scope):
                person = s.owner.person if s.owner else None
                has = any(
                    v.person == person
                    and v.instance == s.instance
                    and (g := self._field_of(v)) is not None
                    and g.form is form
                    and g.feldkennung != "Person"
                    and (
                        not f.context
                        or g.context == f.context
                        or g.context.startswith(f.context + "/")
                    )
                    for v in self.values
                )
                if has:
                    found = self.resolve(f, s)
                    if found.rows:
                        self.place(f, s, found.rows[0][0], found.rows[0][1])

    def _field_of(self, v: ElsterValue) -> ElsterField | None:
        for f in self.by_value_key.get((v.key, v.part, v.row_field), ()):
            if f.person in (None, v.person):
                return f
        return None

    # --- the return

    def header(self) -> ElsterHeader | None:
        hh = self.inputs.household
        office = hh.identity.tax_office
        a = self.owners["A"].identity
        supplier = " ".join(p for p in (a.first_name, a.last_name) if p)
        if office is None:
            self.issue(
                "elster.gap",
                {"form": "Vorsatz", "key": "header.tax_office", "field": "household.tax_office"},
            )
        elif hh.state is None:  # a tax office of no known federal state (rules/.../offices)
            self.issue(
                "elster.gap",
                {"form": "Vorsatz", "key": "header.state", "field": "household.tax_office"},
            )
        if office is None or hh.state is None or not supplier:
            return None
        return ElsterHeader(
            test=self.inputs.test,
            hersteller_id=self.inputs.hersteller_id,
            tax_office=office,
            state=hh.state,
            data_supplier=supplier[:45],
        )

    def pay_unknown(self) -> None:
        """D705 (6): an owner without pay leaves the Anlage N out only when „Kein Arbeitslohn“
        was declared; with nothing known it is the to-do „Lohnsteuerbescheinigung fehlt“."""
        for o in self.inputs.owners:
            if o.pay == "none" and o.anlage_n is None:
                self.issue("elster.gap", {**PAY_UNKNOWN, "person": o.person}, [o.owner_id])

    def cash_services(self) -> None:
        """§35a Abs. 5 S. 3: a cost paid in cash does not count; phase 4b's household summary
        refuses it, so it is a to-do here too, and the row is not placed."""
        for fact in self.inputs.facts:
            if (
                fact.kind.value == "household_services"
                and not fact.withdrawn
                and not fact.value.paid_to_account
            ):
                self.issue(
                    "elster.gap",
                    {"form": "HA_35a", "key": "ha.cash", "field": "paid_to_account"},
                    [fact.id],
                )

    def benefits(self) -> None:
        """D705 (7): a benefit its payer does not report to ELSTER goes out with its sum (the
        rows follow the sum); a kind the mapping does not list is an open question."""
        reporting = self.mapping.benefit_reporting
        for o in self.inputs.owners:
            kinds = {
                f.value.benefit
                for f in self.inputs.facts
                if f.kind.value == "replacement_income"
                and not f.withdrawn
                and f.owner_id == o.owner_id
            }
            for kind in sorted(kinds - set(reporting)):
                self.issue(
                    "elster.questions_open",
                    {"key": "owner.replacement_income", "person": o.person, "benefit": kind},
                )
            if not any(reporting.get(k) == "not_reported" for k in kinds):
                continue
            self.values = [
                v.model_copy(update={"send_edaten": True})
                if (v.key, v.part, v.person) == ("est1a.replacement", "sum", o.person)
                else v
                for v in self.values
            ]

    def kept_differences(self) -> None:
        """§11, D693: an e-Daten field a person kept against a fetched certificate („Meinen
        Wert behalten“) is sent with the person's value (its rows follow their sum)."""
        kept = {(k.key, k.person) for k in self.inputs.kept_edaten}
        if not kept:
            return
        self.values = [
            v.model_copy(update={"send_edaten": True}) if (v.key, v.person) in kept else v
            for v in self.values
        ]

    def church_assessment(self) -> None:
        """D705 (14): „Ja“ to church tax by assessment with no row typed is a gap."""
        said_yes = any(
            a.key == "household.church_tax_assessment" and a.confirmed and a.value == "yes"
            for a in self.inputs.answers
        )
        rows = self._church_assessments("church_tax_paid") + self._church_assessments(
            "church_tax_refunded"
        )
        if said_yes and not rows:
            self.issue(
                "elster.gap", {"form": "SA", "key": "sa.church_tax_assessment", "field": "amount"}
            )

    def planned_letting(self) -> None:
        """D705 (13), (15): a holiday flat or short-term letting needs Anlage V-FeWo, and a
        third owner a form for more than two persons; neither is built, neither waivable."""
        for n, p in enumerate(self.inputs.properties, start=1):
            for a in p.answers:
                if a.key in LETTING_PLANNED and a.confirmed and a.value == "yes":
                    self.issue("elster.form_planned", {"key": a.key, "instance": str(n)})
            if len(p.draft.owners) > 2:
                self.issue("elster.form_planned", {"key": "property.co_owners", "instance": str(n)})

    # --- Anlage Unterhalt (D707 as built)

    def _owner_idnrs(self) -> set[str]:
        return {o.identity.idnr for o in self.inputs.owners if o.identity.idnr}

    def _person_fact(self, person: SupportedPersonFiling) -> ReturnInputFact | None:
        fact = self.facts_by_id.get(person.year_input_id)
        if fact is None or fact.withdrawn or not isinstance(fact.value, SupportedPersonFact):
            return None
        return fact

    def supported(self) -> list[SupportedPersonFiling]:
        """The supported persons with a row in the year, in the inputs' order."""
        return [p for p in self.inputs.supported_persons if self._person_fact(p) is not None]

    def _payments(self, person: SupportedPersonFiling) -> list[ReturnInputFact]:
        return [
            f
            for f in self.inputs.facts
            if isinstance(f.value, MaintenancePaymentFact)
            and not f.withdrawn
            and f.value.supported_person_id == person.person_input_id
        ]

    def maintenance_means(self, fields: list[ElsterField]) -> None:
        """D707 (6'): the Opfergrenze block once, from the year's one maintenance_means row;
        missing, an open question carrying code's proposal from the booked Finanzamt lines."""
        rows = [
            f
            for f in self.inputs.facts
            if isinstance(f.value, MaintenanceMeansFact) and not f.withdrawn
        ]
        if len(rows) > 1:
            self.issue(
                "elster.gap",
                {"form": "ESt1A_U", "key": "household.maintenance_means", "reason": "twice"},
                [r.id for r in rows],
            )
            return
        if not rows:
            p = self.inputs.means_proposal
            proposal = (
                {"proposed_paid": f"{p.tax_paid:.2f}", "proposed_refunded": f"{p.tax_refunded:.2f}"}
                if p is not None
                else {}
            )
            self.issue(
                "elster.questions_open",
                {"key": "household.maintenance_means", **proposal},
                p.allocation_ids if p is not None else (),
            )
            return
        for f in fields:
            self.value_field(f, _Scope())
        row = rows[0]
        v: MaintenanceMeansFact = row.value  # type: ignore[assignment]
        p = self.inputs.means_proposal
        if v.allocation_ids or p is not None:  # D707 fix 4: the booked lines changed
            current = p is not None and (
                set(v.allocation_ids) == set(p.allocation_ids)
                and v.tax_paid == p.tax_paid
                and v.tax_refunded == p.tax_refunded
            )
            if not current:
                proposal = (
                    {
                        "proposed_paid": f"{p.tax_paid:.2f}",
                        "proposed_refunded": f"{p.tax_refunded:.2f}",
                    }
                    if p is not None
                    else {}
                )
                self.issue(
                    "elster.gap",
                    {
                        "form": "ESt1A_U",
                        "key": "household.maintenance_means",
                        "reason": "booked_lines_changed",
                        **proposal,
                    },
                    [row.id, *(p.allocation_ids if p is not None else ())],
                )
        amount = next((f for f in fields if f.key == "maintenance.tax_free_amount"), None)
        if (
            amount is not None
            and v.tax_free_amount is not None
            and whole_euros(v.tax_free_amount, amount.rounding or "none") == 0
        ):  # rule 61: the label would stand alone
            self._drop({"maintenance.tax_free_label", "maintenance.tax_free_amount"})
            self.issue(
                "elster.gap",
                {
                    "form": "ESt1A_U",
                    "key": "maintenance.tax_free_amount",
                    "reason": "rounds_to_zero",
                },
                [row.id],
            )

    def _drop(self, keys: set[str], instance: int | None = None, row_above: int = 0) -> None:
        """Take placed values back (a to-do replaces them): the keys, of one instance, from
        the row after `row_above` on."""
        self.values = [
            x
            for x in self.values
            if not (
                x.key in keys
                and (instance is None or x.instance == instance)
                and (row_above == 0 or (x.row or 0) > row_above)
            )
        ]

    def _pair_civil_pensions(self, n: int, v: SupportedPersonFact, refs: list[UUID]) -> None:
        """D707 fix 8, ERiC rule 304311: a civil pension goes into the Ek_ns_A block of the
        first unpaired wages row whose period overlaps it; with none, its own block and a
        to-do (the gross pay belongs beside it)."""
        wages = [r for r in v.income if r.kind == "wages" and not _empty(r.amount)]
        civil = [r for r in v.income if r.kind == "civil_pension" and not _empty(r.amount)]
        if not civil:
            return
        taken: set[int] = set()
        target: dict[int, int] = {}
        spare = len(wages)
        for k, c in enumerate(civil, start=1):
            j = next(
                (
                    j
                    for j, w in enumerate(wages, start=1)
                    if j not in taken
                    and w.period.start <= c.period.end
                    and c.period.start <= w.period.end
                ),
                None,
            )
            if j is None:
                spare += 1
                j = spare
                self.issue(
                    "elster.gap",
                    {
                        "form": "ESt1A_U",
                        "key": "supported.income_civil_pension",
                        "instance": str(n),
                        "row": str(j),
                        "reason": "no_wages_in_period",
                    },
                    refs,
                )
            taken.add(j)
            target[k] = j
        self.values = [
            x.model_copy(update={"row": target.get(x.row or 0, x.row)})
            if x.key == "supported.income_civil_pension" and x.instance == n
            else x
            for x in self.values
        ]

    def maintenance(self) -> None:
        """D707 (3), (4'), (5), (7') and ERiC's rules of Anlage Unterhalt as to-dos: every
        unanswered box of each person, the identification number, the ground or relationship,
        the payments (cash is a gap), the rows a „Ja“ needs, the insurance within the payments,
        the contributors' names, and two persons at one address (not built)."""
        addresses: dict[str, int] = {}
        for n, person in enumerate(self.supported(), start=1):
            fact = self._person_fact(person)
            assert fact is not None
            v: SupportedPersonFact = fact.value  # type: ignore[assignment]
            where = {"form": "ESt1A_U", "instance": str(n)}
            refs = [fact.id]
            boxes = [*SUPPORTED_BOXES, *(("needs_declaration",) if v.country else ())]
            for box in boxes:
                if getattr(v, box) is None:
                    self.issue(
                        "elster.questions_open",
                        {"key": f"supported_person.{box}", "instance": str(n)},
                        refs,
                    )
            ident = person.identity
            if ident.idnr is None and v.country is None:  # rule 100120098
                self.issue(
                    "elster.gap",
                    {"key": "supported.idnr", **where, "field": "supported_person.idnr"},
                    refs,
                )
            elif ident.idnr is not None and ident.idnr in self._owner_idnrs():  # 100120046
                self.issue(
                    "elster.gap",
                    {
                        "key": "supported.idnr",
                        **where,
                        "field": "supported_person.idnr",
                        "reason": "owner_idnr",
                    },
                    refs,
                )
            grounds = (
                "divorced_spouse",
                "spouse_abroad",
                "parent_of_young_child",
                "public_means_cut",
            )
            if v.relationship is None and not any(getattr(v, g) is True for g in grounds):
                self.issue("elster.gap", {"key": "supported.relationship", **where}, refs)
            payments = self._payments(person)
            counted = [p for p in payments if not p.value.cash]  # type: ignore[union-attr]
            if any(p.value.cash for p in payments):  # type: ignore[union-attr]
                self.issue(
                    "elster.gap",
                    {"key": "maintenance.cash", **where},
                    [p.id for p in payments if p.value.cash],  # type: ignore[union-attr]
                )
            if not counted:  # rule 300131
                self.issue("elster.gap", {"key": "maintenance.payments", **where}, refs)
            if len(counted) > 12:  # U_Ztr takes 12 rows (D707 fix 7)
                self._drop({"maintenance.payments"}, n, row_above=12)
                self.issue(
                    "elster.gap",
                    {"key": "maintenance.payments", **where, "reason": "more_than_12"},
                    [p.id for p in counted[12:]],
                )
            death = ident.death_date
            if death is not None and death.year < self.inputs.tax_year:  # rule 308110
                self._drop({"supported.death_date"}, n)
                self.issue(
                    "elster.gap",
                    {
                        "key": "supported.death_date",
                        **where,
                        "field": "supported_person.death_date",
                        "reason": "before_year",
                    },
                    refs,
                )
            self._pair_civil_pensions(n, v, refs)
            paid = sum((p.value.amount for p in counted), Decimal(0))  # type: ignore[union-attr]
            if v.health_insurance is not None and v.health_insurance > paid:  # 100190019
                self.issue(
                    "elster.gap",
                    {"key": "supported.health_insurance", **where, "reason": "above_payments"},
                    refs,
                )
            for box, rows, key in (
                ("assets_above_limit", v.assets, "supported.assets"),
                ("has_income", v.income, "supported.income"),
                ("others_contributed", v.contributions, "supported.contributions"),
            ):
                if getattr(v, box) is True and not rows:
                    self.issue("elster.gap", {"key": key, **where}, refs)
            names = ident.contributors.get(self.inputs.tax_year, [])
            if v.contributions and len(v.contributions) != len(names):  # 301810
                self._drop({"supported.contributions"}, n)
                self.issue(
                    "elster.gap",
                    {
                        "key": "supported.contributions",
                        **where,
                        "field": "supported_person.contributors",
                    },
                    refs,
                )
            if ident.address is not None:
                addresses[ident.address.strip().casefold()] = (
                    addresses.get(ident.address.strip().casefold(), 0) + 1
                )
        if any(count > 1 for count in addresses.values()):  # D707 (4'), Q-O441
            self.issue("elster.form_planned", {"key": "supported_person.shared_household"})

    def build(self) -> ElsterBuild:
        self.pay_unknown()
        self.cash_services()
        self.planned_letting()
        self.church_assessment()
        for form in (
            ElsterForm.VORSATZ,
            ElsterForm.EST1A,
            ElsterForm.N,
            ElsterForm.V,
            ElsterForm.VOR,
            ElsterForm.SA,
            ElsterForm.HA_35A,
            ElsterForm.KIND,
            ElsterForm.EST1A_U,
        ):
            if any(f.form is form for f in self.mapping.fields):
                self.form(form)
        self.maintenance()
        self.benefits()
        self.kept_differences()
        self.unplaced_lines()
        header = self.header()
        values = (
            None
            if header is None
            else ElsterReturnValues(
                tax_year=self.inputs.tax_year, header=header, values=self.values
            )
        )
        return ElsterBuild(values=values, issues=self.issues)


def build(inputs: ElsterBuildInputs, mapping: ElsterMapping) -> ElsterBuild:
    """The placed values of the year's return and its gaps (module docstring)."""
    if inputs.tax_year != mapping.form_year:
        raise ValueError(f"a {inputs.tax_year} return with the {mapping.form_year} mapping")
    return _Builder(inputs, mapping).build()
