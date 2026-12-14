"""D705 (1): nothing a draft holds is lost on the way to ELSTER. A household whose Anlage N
drafts come from phase 4b's own rule (draft_n) over one fact of every kind, and whose Anlage V
drafts are phase 3's rule over every 2026 case of anlage_v_2026.yaml: every non-zero draft line
is placed or named (`not_sent`, e-Daten, or a to-do), and every sum with a draft figure differs
from it by less than its rows can move it. Synthetic data only."""

import copy
from decimal import Decimal
from uuid import uuid4

import pytest
from fixture_models_phase3 import load as load_phase3

from hausbuch.elster import builder, households, render
from hausbuch.rules.tax import registry
from hausbuch.rules.tax.anlage_n._base import rules_for
from hausbuch.rules.tax.anlage_n.draft import draft_n
from hausbuch.rules.tax.draft import draft as draft_v
from hausbuch.schemas.elster import ElsterBuildInputs
from hausbuch.schemas.employment import OwnerReturnFacts, ReturnInputFact

MAPPING = registry.elster_mapping(2026)
A = households.record_id("owner_a")
B = households.record_id("owner_b")


def _fact(kind: str, value: dict, owner=A, **kw) -> ReturnInputFact:
    return ReturnInputFact.model_validate(
        {
            "id": str(uuid4()),
            "owner_id": str(owner) if owner else None,
            "kind": kind,
            "tax_year": 2026,
            "value": value,
            **kw,
        }
    )


def _wage(owner, church: str) -> ReturnInputFact:
    value = {
        "period_from": "2026-01-01",
        "period_to": "2026-12-31",
        "employer": "Beispiel GmbH",
        "tax_class": 4,
        "gross": "52000.00",
        "income_tax": "7412.00",
        "church_tax": church,
        "church_tax_marked": True,
    }
    return _fact("wage_certificate", value, owner=owner, document_id=str(uuid4()))


def _route(owner, label: str, km: int) -> ReturnInputFact:
    return _fact(
        "commute",
        {
            "kind": "first_workplace",
            "workplace_label": label,
            "period_from": "2026-01-01",
            "period_to": "2026-12-31",
            "days_per_week": 5,
            "absent_days": 30,
            "days": 200,
            "km": km,
            "km_car": km,
        },
        owner=owner,
    )


def _trip(owner, label: str, reimbursement: str, hotel: str) -> ReturnInputFact:
    costs = [{"kind": "fare", "amount": "120.00"}]
    if hotel != "0":
        costs.append({"kind": "hotel", "amount": hotel})
    value = {
        "label": label,
        "reimbursement": reimbursement,
        "first_day": "2026-05-04",
        "last_day": "2026-05-06",
        "costs": costs,
    }
    if reimbursement == "partial":
        value["reimbursed"] = "50.00"
    return _fact("business_trip", value, owner=owner)


FACTS_A = [
    _wage(A, "649.63"),
    _route(A, "Musterstadt, Hauptstraße 1", 18),
    _fact(
        "work_room", {"months": 12, "room_m2": "12.00", "home_m2": "80.00", "rent_year": "12000.00"}
    ),
    _fact("telecom", {"bills_year": "600.00"}),
    _fact("professional_association", {"name": "Berufsverband A", "amount": "120.00"}),
    _fact("training", {"label": "Kurs", "amount": "380.00"}),
    _fact("other_expense", {"expense_class": "account_fee", "label": "Kontoführung"}),
    _fact("other_expense", {"expense_class": "ferry_flight", "label": "Fähre", "amount": "90.00"}),
    _fact(
        "other_expense", {"expense_class": "application", "label": "Bewerbung", "amount": "45.00"}
    ),
    _trip(A, "Messe Beispielstadt", "none", "300.00"),
    _trip(A, "Kundentermin Beispielort", "partial", "0"),
    _trip(A, "Schulung Musterstadt", "full", "200.00"),
]
FACTS_B = [
    _wage(B, "301.27"),
    _route(B, "Musterstadt, Schulstraße 9", 11),
    _fact("home_office", {"days_other_workplace": 40, "days_no_other_workplace": 0}, owner=B),
    _fact(
        "professional_association",
        {"name": "Gewerkschaft B", "amount": "240.00", "is_union": True},
        owner=B,
    ),
]


def _anlage_n(owner, facts):
    orf = OwnerReturnFacts(owner_id=owner, church_tax=True, inputs=facts)
    return draft_n(orf, 2026, rules_for(2026), registry.tariff(2026))


def _phase3_drafts():
    fixture = load_phase3("anlage_v_2026")
    out = []
    for case in fixture.cases:
        if case.tax_year != 2026 or case.pending is not None:
            continue
        rules = registry.rule_set(case.rule_set_year)
        out.append((case.id, draft_v(case.facts, case.tax_year, rules)))
    return out


PHASE3 = _phase3_drafts()


def _ours(d) -> dict:
    """Phase 3's draft with its owners renamed to the household's A and B."""
    data = d.model_dump(mode="json")
    for owner, ours in zip(data["owners"], (A, B), strict=False):
        owner["owner_id"] = str(ours)
    return data


def _inputs(v_drafts) -> ElsterBuildInputs:
    data = copy.deepcopy(households.raw_household("joint_two_employees_one_flat"))
    data["owners"][0]["anlage_n"] = _anlage_n(A, FACTS_A).model_dump(mode="json")
    data["owners"][1]["anlage_n"] = _anlage_n(B, FACTS_B).model_dump(mode="json")
    data["facts"] = [f.model_dump(mode="json") for f in FACTS_A + FACTS_B] + [
        f for f in data["facts"] if f["kind"] != "commute"
    ]
    flat = data["properties"][0]
    data["properties"] = [
        {**flat, "property_id": str(d.property_id), "draft": _ours(d), "rows": {}}
        for _, d in v_drafts
    ]
    return ElsterBuildInputs.model_validate(data)


def _sum_tolerance(built, value) -> int:
    """A rows_sum moves by less than a euro per row; a total of sums or an owner's share of
    the placed surplus by less than a euro per value placed under it (Q-O424)."""
    fields = [f for f in MAPPING.fields if f.key == value.key and f.part == value.part]
    if fields[0].source in ("derived:placed_total", "derived:placed_share"):
        return sum(
            1
            for v in built.values.values
            if (v.person, v.instance) == (value.person, value.instance)
            and v.part in ("row", "sum")
            and not isinstance(v.value, bool)
        )
    rows = [
        v
        for v in built.values.values
        if (v.person, v.instance) == (value.person, value.instance)
        and v.part in ("row", "sum", "value")
        and v is not value
        and any(
            g.feldkennung in (fields[0].adds + fields[0].subtracts)
            for g in MAPPING.fields
            if (g.key, g.part, g.row_field) == (v.key, v.part, v.row_field)
        )
    ]
    return max(len(rows), 1)


def test_the_test_household_holds_every_kind():
    a = _anlage_n(A, FACTS_A)
    keys = {line.key for line in a.lines if line.amount}
    assert {"work_room.amount", "other.ferry_flight", "other.total", "trips.costs"} <= keys
    assert a.components.telecom is not None and a.components.telecom.amount > 0
    assert any(t.reimbursement == "full" for t in a.components.trips.trips)
    assert len(PHASE3) >= 5


@pytest.mark.parametrize("name", [n for n, _ in PHASE3])
def test_every_draft_line_is_placed_or_named(name):
    v = [(n, d) for n, d in PHASE3 if n == name]
    built = builder.build(_inputs(v), MAPPING)
    lost = [i.params for i in built.issues if i.code == "elster.line_not_placed"]
    assert lost == []
    assert built.values is not None
    for value in built.values.values:
        if value.draft is None or isinstance(value.value, bool):
            continue
        diff = abs(Decimal(value.value) - value.draft)
        assert diff < _sum_tolerance(built, value), (value.key, value.value, value.draft)


def _eric_rules_found_on_the_vm(xml: str) -> list[str]:
    """D706 (3): each ERiC plausibility rule a VM run found broken, checked on the rendered XML
    of every coverage household (ERiC itself cannot run on this aarch64 box)."""
    from xml.etree import ElementTree as ET

    ns = {"e": "http://finkonsens.de/elster/elstererklaerung/est/e10/v2026"}
    root = ET.fromstring(xml.encode("utf-8"))
    broken = []
    for n in root.iterfind(".//e:N", ns):  # 100200165: line 66 beside the training rows only
        rows = n.findall("e:Wk/e:Fortb/e:Einz/e:E0204808", ns)
        reimbursed = n.findall("e:Wk/e:Fortb/e:Stfrei_Erst/e:E0206305", ns)
        if bool(rows) != bool(reimbursed):
            broken.append("100200165")
    for paid in root.iterfind(".//e:SA/e:KiSt/e:Gezahlt", ns):  # 1073: the sum within 1 €
        rows = [Decimal(x.text.replace(",", ".")) for x in paid.iterfind("e:Einz/e:E0108004", ns)]
        total = paid.find("e:Sum/e:E0107601", ns)
        if rows and (total is None or abs(Decimal(total.text) - sum(rows)) > 1):
            broken.append("1073")
    for back in root.iterfind(".//e:Vorsatz/e:Rueckuebermittlung", ns):  # 10150 (Q-O438)
        notice = back.findtext("e:Bescheid", namespaces=ns)
        if notice == "1" and back.findtext("e:ArtRueckuebermittlung", namespaces=ns) != "INTERNET":
            broken.append("10150")
    if root.find(".//e:Vorsatz/e:Rueckuebermittlung", ns) is None:
        broken.append("10438")  # the notice flag is ERiC's Pflichtfeld
    return broken


@pytest.mark.parametrize("name", [n for n, _ in PHASE3])
def test_the_rules_erics_vm_run_found_hold(name):
    built = builder.build(_inputs([(n, d) for n, d in PHASE3 if n == name]), MAPPING)
    assert _eric_rules_found_on_the_vm(render.render(built.values, MAPPING)) == []


@pytest.mark.parametrize("name", households.names())
def test_the_rules_erics_vm_run_found_hold_for_each_household(name):
    built = builder.build(households.household(name), MAPPING)
    assert _eric_rules_found_on_the_vm(render.render(built.values, MAPPING)) == []
