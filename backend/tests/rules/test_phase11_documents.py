"""Phase 11 step 2 (docs/phases/phase-11.md §6.3, D679, D681, D682): candidates from documents
against tests/fixtures/phase11/own_home_statement.yaml and deduction_documents.yaml. The line
finder, the document join and the decision rule run as the service runs them
(services/deductions.read_year); every figure is the rules' own. The fixtures are the
contract."""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from fixture_models_phase11 import (
    TAX_YEAR,
    DocStoredIn,
    DocumentsCase,
    RowIn,
    StatementCase,
    World,
    ident,
    load,
)
from test_phase11_deductions import facts_of

from hausbuch.rules.tax import registry
from hausbuch.rules.tax.deductions.decide import decide
from hausbuch.rules.tax.deductions.documents import (
    UNSORTED,
    document_candidates,
    insurance_type,
    join_documents,
    sort_statement,
    statement_positions,
)
from hausbuch.rules.tax.deductions.matchers import candidate_key, find
from hausbuch.schemas.deductions import DeductionCandidate, FinderDocument
from hausbuch.schemas.enums import DocumentSubtype

STATEMENTS = load("own_home_statement")
DOCUMENTS = load("deduction_documents")
CATALOGUE = registry.deductions(TAX_YEAR)


def _by_name(cases):
    return [pytest.param(c, id=c.name) for c in cases]


def _german(amount: Decimal) -> str:
    whole, cents_ = f"{amount:.2f}".split(".")
    return f"{int(whole):,}".replace(",", ".") + f",{cents_} €"


# --- own_home_statement.yaml ---------------------------------------------------------------


def _statement_document(case: StatementCase) -> FinderDocument:
    fields: dict = {
        "positions": [f"{p.text} | {_german(p.amount)}" for p in case.positions],
    }
    if case.period:
        fields["statement_period"] = case.period
    if case.certified_35a:
        fields["certified_35a"] = [
            f"{c['text']} | {_german(Decimal(c['amount']))} | {c['service_class']}"
            for c in case.certified_35a
        ]
    return FinderDocument(
        document_id=ident(f"statement:{case.name}"),
        subtype=DocumentSubtype.OWN_HOME_COSTS_STATEMENT,
        title="Nebenkostenabrechnung",
        received_on=case.received_on,
        address_read=case.address_is_property,
        property_linked=case.address_is_property,
        fields=fields,
    )


def _earlier_statement_world(case: StatementCase) -> World:
    if not case.earlier_statement_same_period:
        return World()
    row = RowIn(
        id="earlier",
        kind="household_services",
        value={
            "service_class": "haushaltsnah",
            "labour_cost": "186.40",
            "paid_to_account": True,
            "source": "nebenkostenabrechnung",
        },
        document="earlier-statement",
    )
    return World(rows=[row])


@pytest.mark.parametrize("case", _by_name(STATEMENTS.cases))
def test_own_home_statement(case: StatementCase):
    doc = _statement_document(case)
    found = join_documents(TAX_YEAR, CATALOGUE, [], [doc], [], [])
    if case.expect_flow == "rental":
        assert found == []
        return
    facts = facts_of(_earlier_statement_world(case))
    cards = {f.item_key: decide(f, CATALOGUE, facts) for f in found}
    by_class = {f.item_key: f for f in found}
    if case.expect_tax_year is not None:
        assert {f.tax_year for f in found} == {case.expect_tax_year}
    if case.expect_flow == "maybe_covered":
        assert cards["haushaltsnah"].state == "maybe_covered"
        assert cards["haushaltsnah"].maybe_covered_by == [ident("earlier")]
        return
    sort = sort_statement(statement_positions(doc.fields["positions"]), [], CATALOGUE)
    assert sorted(sort.never) == sorted(case.expect_never)
    classes = {c.service_class for c in case.expect_classes}
    assert set(by_class) - {UNSORTED} == classes
    for want in case.expect_classes:
        got = by_class[want.service_class]
        card = cards[want.service_class]
        assert got.deduction_key == f"services_{want.service_class}"
        assert got.document_id == doc.document_id
        assert got.value["source"] == "nebenkostenabrechnung"
        labels = [i["label"] for i in got.value.get("items", [])]
        assert labels == want.positions
        assert got.paid == (want.share if want.share is not None else want.labour)
        if want.labour is None:
            assert "labour_cost" not in got.value
            assert card.state == "needs_input" and card.missing == ["labour_cost"]
        elif want.labour_to_confirm:
            # C7: the share proposed as the labour, for the person to confirm or change
            assert got.value["labour_cost"] == str(want.labour)
            assert (card.state, card.state_code) == ("needs_input", "deduction.labour_to_confirm")
            assert card.missing == ["labour_cost"]
            assert card.proposal["value"]["labour_cost"] == str(want.labour)
        else:
            assert got.value["labour_cost"] == str(want.labour)
            assert card.state == "ready"
            assert card.amount == want.credit  # 20 % of the labour, by the §35a rule
    if case.expect_ask:
        unsorted = by_class[UNSORTED]
        assert [i["label"] for i in unsorted.value["items"]] == case.expect_ask
        card = cards[UNSORTED]
        assert card.state == "needs_input"
        assert set(card.missing) == {"labour_cost", "service_class"}
    else:
        assert UNSORTED not in by_class


def test_a_statement_with_a_year_set_by_a_person_takes_it():
    case = next(c for c in STATEMENTS.cases if c.name == "year_is_the_year_received")
    doc = _statement_document(case).model_copy(update={"tax_year": 2025})
    assert {f.tax_year for f in document_candidates(doc, CATALOGUE)} == {2025}


def test_a_second_class_of_one_statement_is_not_covered_by_the_first_ones_row():
    case = next(c for c in STATEMENTS.cases if c.name == "tenant_statement_sorted")
    doc = _statement_document(case)
    found = {f.item_key: f for f in join_documents(TAX_YEAR, CATALOGUE, [], [doc], [], [])}
    taken = RowIn(
        id="taken",
        kind="household_services",
        value={
            "service_class": "haushaltsnah",
            "labour_cost": "378.45",
            "paid_to_account": True,
            "source": "nebenkostenabrechnung",
        },
        document=f"statement:{case.name}",
    )
    facts = facts_of(World(rows=[taken]))
    # the fact holds the document, but only its own class is that row (C2: covered by it)
    assert decide(found["handwerker"], CATALOGUE, facts).state == "needs_input"
    assert decide(found["haushaltsnah"], CATALOGUE, facts).state == "covered"


# --- deduction_documents.yaml ----------------------------------------------------------------


def _stored(case: DocumentsCase) -> dict:
    """The decisions stored on the documents' own candidates, of any year (as read_year
    reads them, C10)."""
    rows = [
        DocStoredIn(document=d.document, kind=d.kind, status="dismissed") for d in case.dismissed
    ]
    out = {}
    for d in [*rows, *case.stored]:
        subject = f"doc:{ident(d.document)}" + (f":{d.item}" if d.item else "")
        key = candidate_key(d.year, d.kind, subject)
        out[key] = DeductionCandidate(
            id=ident(f"stored:{d.document}:{d.kind}"),
            workspace_id=ident("workspace"),
            candidate_key=key,
            tax_year=d.year,
            deduction_key=d.kind,
            document_id=ident(d.document),
            item_key=d.item,
            found_by="rule",
            catalogue_version=CATALOGUE.version,
            status=d.status,
            dismiss_reason="private" if d.status == "dismissed" else None,
            return_input_id=None if d.return_input is None else ident(d.return_input),
            recorded_at=datetime(2026, 12, 14, tzinfo=UTC),
        )
    return out


@pytest.mark.parametrize("case", _by_name(DOCUMENTS.cases))
def test_documents(case: DocumentsCase):
    year = case.year
    catalogue = registry.deductions(year)
    lines = case.world.finder_lines()
    facts = facts_of(case.world)
    facts.stored = _stored(case)
    docs = [d.document() for d in case.documents]
    year_lines = [x for x in lines if x.booking_date.year == year]
    found = join_documents(
        year,
        catalogue,
        find(year, catalogue, year_lines, facts.decided_lines()),
        docs,
        [x for x in lines if x.document_id is not None],
        year_lines,
        facts.live_keys(),
        first_year=min(registry.deduction_years()),
    )
    assert [f.deduction_key for f in found] == [e.kind for e in case.expect]
    for got, want in zip(found, case.expect, strict=True):
        subject = (
            "line"
            if got.transaction_id is not None
            else "document"
            if got.document_id is not None
            else "group"
        )
        assert subject == want.subject
        assert got.allocation_ids == [ident(x) for x in want.lines]
        assert got.document_ids == [ident(x) for x in want.documents]
        assert got.owner_id == (None if want.owner is None else ident(want.owner))
        assert got.paid == want.paid
        if want.tax_year is not None:
            assert got.tax_year == want.tax_year
        if want.item_key is not None:
            assert got.item_key == want.item_key
        if want.payee is not None:
            assert got.payee == want.payee
            assert (got.value or {})["items"][0]["payee_label"] == want.payee
        value = got.value or {}
        for key, expected in want.value.items():
            assert value.get(key) == expected, key
        if want.insurance_type is not None:
            assert value["items"][0].get("insurance_type") == want.insurance_type
        card = decide(got, catalogue, facts)
        assert card.state == want.state
        if want.state_code is not None:
            assert card.state_code == want.state_code
        if want.missing is not None:
            assert card.missing == want.missing
        if want.amount is not None:
            assert card.amount == want.amount
        if want.state_params is not None:
            assert card.state_params == want.state_params
        if want.maybe_covered_by is not None:
            assert card.maybe_covered_by == [ident(x) for x in want.maybe_covered_by]


@pytest.mark.parametrize(
    ("printed", "expected"),
    [
        ("Privathaftpflichtversicherung", ("liability", False)),
        ("Kfz-Haftpflicht", ("car_liability", False)),
        ("Unfallversicherung", ("accident", False)),
        ("Berufsunfähigkeitsversicherung", ("disability", False)),
        ("Risikolebensversicherung", ("term_life", False)),
        ("Zahnzusatzversicherung", ("supplementary_health", False)),
        ("Krankenzusatzversicherung", ("supplementary_health", False)),
        ("Kranken- und Pflegeversicherung", (None, True)),
        ("Hausratversicherung", (None, False)),
        # C8 (review of 14 Dec 2026): a Zusatzbeitrag is the basic cover's; the other types'
        # words still come before the health words
        ("Kranken- und Pflegeversicherung einschließlich Zusatzbeitrag", (None, True)),
        ("Gesetzliche Krankenversicherung, Zusatzbeitrag 1,7 %", (None, True)),
        ("Privathaftpflicht Basis", ("liability", False)),
        ("Kfz-Haftpflicht Basis-Tarif", ("car_liability", False)),
        ("Unfallversicherung mit Krankenhaustagegeld", ("accident", False)),
        ("Auslandsreisekrankenversicherung", ("supplementary_health", False)),
    ],
)
def test_the_insurers_printed_type_is_read_by_code(printed, expected):
    assert insurance_type(printed) == expected


def test_a_collective_receipts_period_is_its_year():
    """C1/S2 (review of 14 Dec 2026): a Sammelbestätigung issued in January whose period was
    read in place of a day is the year it covers, not the year it arrived."""
    doc = FinderDocument(
        document_id=uuid4(),
        subtype=DocumentSubtype.DONATION_RECEIPT,
        title="Sammelbestätigung",
        document_date=date(2027, 1, 20),
        received_on=date(2027, 1, 22),
        fields={
            "amount": "240.00",
            "recipient": "Beispielhilfe e.V.",
            "donation_date": "01.01.2026 – 31.12.2026",
        },
    )
    (found,) = join_documents(2026, CATALOGUE, [], [doc], [], [])
    assert found.tax_year == 2026 and found.ask_fields == []
    assert join_documents(2027, registry.deductions(2027), [], [doc], [], []) == []


def test_live_document_on_one_line_keeps_sibling_payments_in_group():
    """Finding 5: confirming one invoice document that pays tx1 removes only tx1 from a
    grouped payee candidate, preserving sibling tx2 intact in the group."""
    from hausbuch.rules.matching import payee_key
    from hausbuch.schemas.allocation import AllocationCategory as C
    from hausbuch.schemas.deductions import FinderLine
    from hausbuch.schemas.enums import AccountPurpose

    doc = FinderDocument(
        document_id=ident("doc1"),
        subtype=DocumentSubtype.WORK_EXPENSE_INVOICE,
        title="Rechnung CloudTools",
        document_date=date(2026, 1, 9),
        received_on=date(2026, 1, 9),
        fields={
            "amount": "40.00",
            "vendor": "CloudTools GmbH",
            "item_description": "Abo Januar",
            "invoice_date": "2026-01-09",
        },
    )
    tx1 = FinderLine(
        allocation_id=ident("a1"),
        transaction_id=ident("tx1"),
        account_purpose=AccountPurpose.PRIVATE,
        owner_ids=[ident("A")],
        booking_date=date(2026, 1, 10),
        amount=Decimal("-40.00"),
        category=C.HH_SOFTWARE,
        payee="CloudTools GmbH",
        document_id=ident("doc1"),
    )
    tx2 = FinderLine(
        allocation_id=ident("a2"),
        transaction_id=ident("tx2"),
        account_purpose=AccountPurpose.PRIVATE,
        owner_ids=[ident("A")],
        booking_date=date(2026, 2, 10),
        amount=Decimal("-60.00"),
        category=C.HH_SOFTWARE,
        payee="CloudTools GmbH",
    )
    lines = [tx1, tx2]
    doc_key = candidate_key(TAX_YEAR, "work_equipment", f"doc:{ident('doc1')}")
    ri_id = ident("ri-doc1")
    world = World(
        owners=["A"],
        rows=[
            RowIn(
                id="ri-doc1",
                owner="A",
                kind="work_equipment",
                document="doc1",
                value={
                    "label": "Abo Januar",
                    "gross": "40.00",
                    "bought_on": "2026-01-09",
                    "item_class": "subscription",
                    "professional_share": {"numerator": 100, "denominator": 100},
                },
            )
        ],
    )
    stored_doc = DeductionCandidate(
        id=ident("stored-doc1"),
        workspace_id=ident("workspace"),
        candidate_key=doc_key,
        tax_year=TAX_YEAR,
        deduction_key="work_equipment",
        document_id=ident("doc1"),
        found_by="rule",
        catalogue_version=CATALOGUE.version,
        reason={"code": "deduction.document"},
        status="confirmed",
        return_input_id=ri_id,
        recorded_at=datetime(2026, 1, 12, tzinfo=UTC),
    )
    facts = facts_of(world)
    facts.stored[doc_key] = stored_doc
    out = join_documents(
        TAX_YEAR,
        CATALOGUE,
        find(TAX_YEAR, CATALOGUE, lines, facts.decided_lines()),
        [doc],
        [tx1],
        lines,
        facts.live_keys(),
        first_year=min(registry.deduction_years()),
    )
    by_key = {f.key: f for f in out}
    pk = payee_key("CloudTools GmbH", None)
    group_key = candidate_key(TAX_YEAR, "work_equipment", f"payee:{pk}:{ident('A')}")
    assert set(by_key) == {doc_key, group_key}
    assert (
        by_key[doc_key].paid,
        by_key[doc_key].transaction_ids,
        decide(by_key[doc_key], CATALOGUE, facts).state,
    ) == (Decimal("40.00"), [ident("tx1")], "confirmed")
    assert (
        by_key[group_key].paid,
        by_key[group_key].transaction_ids,
        by_key[group_key].document_ids,
        (by_key[group_key].value or {})["gross"],
        decide(by_key[group_key], CATALOGUE, facts).state,
    ) == (Decimal("60.00"), [ident("tx2")], [], "60.00", "needs_input")


def test_different_kind_document_on_grouped_company_keeps_its_own_kind_and_trims_group():
    """A training invoice paid by one transaction in a grouped work_equipment company stays
    a `training` candidate and trims only that payment out of the `work_equipment` group
    (keeping sibling work_equipment payments intact without double-counting). A same-kind
    work_equipment invoice still attaches as evidence to the company group."""
    from hausbuch.schemas.allocation import AllocationCategory as C
    from hausbuch.schemas.deductions import FinderLine
    from hausbuch.schemas.enums import AccountPurpose

    training_doc = FinderDocument(
        document_id=ident("doc-tr"),
        subtype=DocumentSubtype.WORK_EXPENSE_INVOICE,
        title="Fortbildung Python Kurs",
        document_date=date(2026, 2, 8),
        received_on=date(2026, 2, 8),
        fields={
            "amount": "300.00",
            "vendor": "CloudAcademy GmbH",
            "item_description": "Online Seminar Fortbildung",
            "invoice_date": "2026-02-08",
        },
    )
    sub_doc = FinderDocument(
        document_id=ident("doc-sub"),
        subtype=DocumentSubtype.WORK_EXPENSE_INVOICE,
        title="CloudAcademy Abo",
        document_date=date(2026, 1, 9),
        received_on=date(2026, 1, 9),
        fields={
            "amount": "40.00",
            "vendor": "CloudAcademy GmbH",
            "item_description": "Software Abo Januar",
            "invoice_date": "2026-01-09",
        },
    )
    tx_sub = FinderLine(
        allocation_id=ident("a-ca-1"),
        transaction_id=ident("tx-ca-1"),
        account_purpose=AccountPurpose.PRIVATE,
        owner_ids=[ident("A")],
        booking_date=date(2026, 1, 10),
        amount=Decimal("-40.00"),
        category=C.HH_SOFTWARE,
        payee="CloudAcademy GmbH",
        document_id=ident("doc-sub"),
    )
    tx_course = FinderLine(
        allocation_id=ident("a-ca-2"),
        transaction_id=ident("tx-ca-2"),
        account_purpose=AccountPurpose.PRIVATE,
        owner_ids=[ident("A")],
        booking_date=date(2026, 2, 10),
        amount=Decimal("-300.00"),
        category=C.HH_SOFTWARE,
        payee="CloudAcademy GmbH",
        document_id=ident("doc-tr"),
    )
    lines = [tx_sub, tx_course]
    out = join_documents(
        TAX_YEAR,
        CATALOGUE,
        find(TAX_YEAR, CATALOGUE, lines),
        [sub_doc, training_doc],
        [tx_sub, tx_course],
        lines,
        frozenset(),
        first_year=min(registry.deduction_years()),
    )
    by_kind = {f.deduction_key: f for f in out}
    assert set(by_kind) == {"work_equipment", "training"}
    assert (
        by_kind["training"].paid,
        by_kind["training"].transaction_ids,
        by_kind["training"].document_ids,
    ) == (Decimal("300.00"), [ident("tx-ca-2")], [ident("doc-tr")])
    assert (
        by_kind["work_equipment"].paid,
        by_kind["work_equipment"].transaction_ids,
        by_kind["work_equipment"].document_ids,
    ) == (Decimal("40.00"), [ident("tx-ca-1")], [ident("doc-sub")])
