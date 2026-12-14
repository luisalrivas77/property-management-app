"""Phase 11 step 2 (docs/phases/phase-11.md §6.3, D679, D681, D682): candidates from documents
on real rows. A tradesman's bill and the bank line that paid it are one card, taken over once;
an own-home statement gives one card per class, and taking one class over leaves the other
open; a dismissal of a document's card survives the bill becoming a line's Beleg. Invented
names and amounts only."""

from datetime import date
from decimal import Decimal

import pytest
from db.matching_support import World
from db.test_services_private_matching import Private

from hausbuch.schemas.allocation import AllocationDraft, AllocationMethod, AllocationSet
from hausbuch.schemas.deductions import DismissBody
from hausbuch.schemas.employment import ReturnInputCreate
from hausbuch.services import allocations, deductions
from hausbuch.services.errors import ConflictError
from hausbuch.services.return_inputs import create_input, list_return_inputs

pytestmark = pytest.mark.db

TODAY = date(2026, 12, 14)


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0])


@pytest.fixture
def private(world) -> Private:
    return Private(world)


def _book(world, tx, amount: str, category: str, document_id=None):
    part = {"amount": Decimal(amount), "category": category, "document_id": document_id}
    world.cmd(
        allocations.record_set,
        AllocationSet(
            transaction_id=tx,
            allocations=[AllocationDraft(**part)],
            method=AllocationMethod.USER,
            confidence=Decimal("1.000"),
        ),
        confirm=True,
        auto=False,
    )


def _overview(world):
    return world.query(deductions.deduction_overview, 2026, today=TODAY)


def _open(world):
    return [c for g in _overview(world).groups for c in g.cards]


def _painter_bill(world):
    return world.document(
        "invoice",
        {
            "title": "Rechnung Malerarbeiten",
            "document_date": "2026-03-12",
            "sender": "Malerbetrieb Beispiel",
            "service_text": "Malerarbeiten Wohnzimmer",
            "labour_cost": "640.00",
            "material_cost": "210.00",
            "amount_total": "850.00",
        },
        type="invoice",
        subtype="household_services_invoice",
        link_property=False,
    )


def test_a_bill_and_the_line_that_paid_it_are_one_card_taken_over_once(world, private):
    bill = _painter_bill(world)
    tx = private.line(date(2026, 3, 20), "-850.00", name="Malerbetrieb Beispiel")
    _book(world, tx, "-850.00", "hh_housing", document_id=bill)
    (card,) = _open(world)
    assert (card.deduction_key, card.state) == ("services_handwerker", "ready")
    assert card.document_ids == [bill] and [s.amount for s in card.sources] == [Decimal("-850.00")]
    assert card.proposal["value"]["labour_cost"] == "640.00"
    assert card.amount == Decimal("128.00")  # 20 % of the bill's labour
    body = ReturnInputCreate.model_validate(card.proposal)
    created = world.cmd(create_input, body)
    assert created.document_id == bill
    over = _overview(world)
    assert over.open == 0 and [c.key for c in over.confirmed] == [card.key]
    with pytest.raises(ConflictError):
        world.cmd(create_input, body)
    assert len(world.query(list_return_inputs)) == 1


def test_a_dismissed_bill_stays_dismissed_when_its_line_arrives(world, private):
    bill = _painter_bill(world)
    (card,) = _open(world)
    assert card.missing == ["paid_to_account"]  # no line pays it yet
    world.cmd(deductions.dismiss_candidate, card.key, DismissBody(reason="private"))
    tx = private.line(date(2026, 3, 20), "-850.00", name="Malerbetrieb Beispiel")
    _book(world, tx, "-850.00", "hh_housing", document_id=bill)
    over = _overview(world)
    assert over.open == 0
    assert [c.key for c in over.dismissed] == [card.key]


def _statement(world):
    return world.document(
        "general",
        {
            "title": "Nebenkostenabrechnung 2025",
            "statement_period": "01.01.2025 – 31.12.2025",
            "positions": [
                "Hausmeister | 186,40 €",
                "Treppenhausreinigung | 92,10 €",
                "Schornsteinfeger | 24,60 €",
                "Müllabfuhr | 210,00 €",
            ],
        },
        type="letter",
        subtype="own_home_costs_statement",
        link_property=False,
    )


def test_an_own_home_statement_gives_one_card_per_class(world):
    doc = _statement(world)
    cards = {c.deduction_key: c for c in _open(world)}
    assert set(cards) == {"services_haushaltsnah", "services_handwerker"}
    near = cards["services_haushaltsnah"]
    assert near.state == "ready" and near.amount == Decimal("55.70")  # 20 % of 278.50
    assert cards["services_handwerker"].state == "needs_input"
    assert cards["services_handwerker"].missing == ["labour_cost"]
    created = world.cmd(create_input, ReturnInputCreate.model_validate(near.proposal))
    assert created.document_id == doc
    assert created.value.source == "nebenkostenabrechnung"
    (left,) = _open(world)
    assert left.deduction_key == "services_handwerker"  # not covered by the other class's row


def test_a_statement_linked_to_a_property_is_the_rentals(world):
    world.document(
        "general",
        {"title": "Hausgeldabrechnung 2025", "positions": ["Hausmeister | 186,40 €"]},
        type="letter",
        subtype="own_home_costs_statement",
        link_property=True,
    )
    assert _overview(world).counts == {}
