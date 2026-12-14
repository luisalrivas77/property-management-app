"""Phase 11 step 2 (docs/phases/phase-11.md §6.3, D681, D682): the deduction fields of the tax
documents are read with page and quote like every field, and the own home's statement is told
from the let flat's papers by its address alone. Invented addresses and amounts only."""

import uuid
from datetime import date

from hausbuch.rules import prefill
from hausbuch.rules.extraction_parse import PropertyAddress, parse_lines
from hausbuch.schemas.ai import CitedTextBlock, PageCitation
from hausbuch.schemas.enums import DocumentSubtype, DocumentType, ExtractionKind, PropertyKind
from hausbuch.schemas.extraction import GeneralExtraction, InvoiceExtraction
from hausbuch.schemas.proposal import ClassifyOutput, ExistingProperty, PrefillContext

S = DocumentSubtype
PROPERTIES = (PropertyAddress("Lindenstraße", "12", "10115"),)
FLAT = ExistingProperty(
    id=uuid.uuid4(),
    kind=PropertyKind.ETW,
    address={
        "street": "Lindenstraße",
        "house_number": "12",
        "postal_code": "10115",
        "city": "Berlin",
    },
    build_year=1998,
    notarized_on=date(2024, 3, 1),
    purchase_date=date(2024, 5, 1),
    purchase_price="250000.00",
)


def _answer(page: str, **lines: str) -> list[CitedTextBlock]:
    blocks: list[CitedTextBlock] = []
    for index, (key, value) in enumerate(lines.items()):
        cited = PageCitation(cited_text=page, start_page_number=1, end_page_number=2)
        blocks.append(CitedTextBlock(text=("\n" if index else "") + f"{key}: "))
        blocks.append(CitedTextBlock(text=value, citations=[cited]))
    return blocks


TRADESMAN = "\n".join(
    [
        "Malerbetrieb Beispiel GmbH",
        "Rechnung Nr. 2026-117 vom 12.03.2026",
        "Malerarbeiten Wohnzimmer",
        "Arbeitskosten 640,00 €",
        "Material 210,00 €",
        "Gesamtbetrag 850,00 €",
        "Betrag bar erhalten",
    ]
)


def test_a_tradesmans_bill_keeps_labour_material_cash_and_service_with_their_quote():
    values = parse_lines(
        _answer(
            TRADESMAN,
            amount_total="850,00 €",
            labour_cost="640,00 €",
            material_cost="210,00 €",
            paid_in_cash="Betrag bar erhalten",
            service_text="Malerarbeiten Wohnzimmer",
        ),
        ExtractionKind.INVOICE,
        subtype=S.HOUSEHOLD_SERVICES_INVOICE,
    )
    x = InvoiceExtraction.model_validate(values)
    assert x.labour_cost.value == "640.00"
    assert x.material_cost.value == "210.00"
    assert x.paid_in_cash.value == "Betrag bar erhalten"
    assert x.service_text.value == "Malerarbeiten Wohnzimmer"
    for field in (x.labour_cost, x.material_cost, x.paid_in_cash, x.service_text):
        assert field.source is not None and field.source.page == 1


STATEMENT = "\n".join(
    [
        "Nebenkostenabrechnung 2025",
        "Objekt: Birkenweg 3, 34117 Kassel",
        "Hausmeister Ihr Anteil 186,40 €",
        "Treppenhausreinigung Ihr Anteil 92,10 €",
        "Bescheinigung nach § 35a EStG: haushaltsnahe Dienstleistungen 150,00 €",
    ]
)


def _statement(street: str, number: str, postal: str) -> GeneralExtraction:
    page = STATEMENT.replace("Birkenweg 3, 34117", f"{street} {number}, {postal}")
    values = parse_lines(
        _answer(
            page,
            title="Nebenkostenabrechnung 2025",
            street=street,
            house_number=number,
            postal_code=postal,
            statement_period="01.01.2025 – 31.12.2025",
            positions="Hausmeister | 186,40 €; Treppenhausreinigung | 92,10 €",
            certified_35a="Dienstleistungen | 150,00 € | haushaltsnahe Dienstleistung",
        ),
        ExtractionKind.GENERAL,
        subtype=S.OWN_HOME_COSTS_STATEMENT,
        properties=PROPERTIES,
    )
    return GeneralExtraction.model_validate(values)


def test_the_own_homes_address_is_never_stored_but_its_positions_are():
    x = _statement("Birkenweg", "3", "34117")
    assert x.street.value is None and x.postal_code.value is None  # D96: no home address
    assert x.positions.value == ["Hausmeister | 186,40 €", "Treppenhausreinigung | 92,10 €"]
    assert x.certified_35a.value is not None and x.certified_35a.source is not None


def _records(x: GeneralExtraction):
    context = PrefillContext(
        document_id=uuid.uuid4(),
        classification=ClassifyOutput(
            type=DocumentType.LETTER,
            subtype=S.OWN_HOME_COSTS_STATEMENT,
            language="de",
            confidence="high",
            contains_tenant_data=False,
        ),
        properties=[FLAT],
    )
    return prefill.build_proposal(ExtractionKind.GENERAL, x, context)


def test_an_address_that_is_no_propertys_is_proposed_as_the_own_home():
    records = _records(_statement("Birkenweg", "3", "34117"))
    assert [r.key for r in records] == ["typing"]  # never the only property by default
    assert any("eigenen Wohnung" in n for n in records[0].notes)


def test_a_propertys_address_is_the_rentals_paper():
    records = _records(_statement("Lindenstraße", "12", "10115"))
    assert [r.key for r in records] == ["typing", "link:property"]
    assert any("vermieteten Wohnungen" in n for n in records[0].notes)
