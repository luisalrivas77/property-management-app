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
from sqlalchemy import update

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import document as document_table
from hausbuch.schemas.allocation import AllocationDraft, AllocationMethod, AllocationSet
from hausbuch.schemas.deductions import DismissBody
from hausbuch.schemas.employment import ReturnInputCreate
from hausbuch.services import allocations, deductions
from hausbuch.services.errors import ConflictError
from hausbuch.services.return_inputs import (
    booked_input_proposals,
    create_input,
    list_return_inputs,
)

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
    # C7: the share proposed as the labour, for the person to confirm (never ready by words)
    assert (near.state, near.state_code) == ("needs_input", "deduction.labour_to_confirm")
    assert near.proposal["value"]["labour_cost"] == "278.50"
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


def _set_year(world, doc, year: int) -> None:
    """The typing's year as a person sets it (services/documents writes document.tax_year)."""
    with workspace_transaction(world.engine, world.ws) as conn:
        conn.execute(update(document_table).where(document_table.c.id == doc).values(tax_year=year))


def test_statement_year_changed_after_take_over(world):
    """C2 (review of 14 Dec 2026): a class taken over in 2026, then the statement's year set
    to 2027, is covered there (no second row); set to a year without rules, one to-do shows in
    the year it arrived."""
    doc = world.document(
        "general",
        {
            "title": "Nebenkostenabrechnung 2025",
            "positions": ["Hausmeister | 186,40 €", "Treppenhausreinigung | 92,10 €"],
        },
        type="letter",
        subtype="own_home_costs_statement",
        link_property=False,
    )
    (card,) = _open(world)
    world.cmd(create_input, ReturnInputCreate.model_validate(card.proposal))
    assert _open(world) == []
    _set_year(world, doc, 2027)
    assert world.query(deductions.deduction_overview, 2027, today=TODAY).open == 0
    assert len(world.query(list_return_inputs)) == 1
    _set_year(world, doc, 2025)
    (todo,) = _open(world)
    assert (todo.state, todo.state_code, todo.state_params) == (
        "needs_input",
        "deduction.no_rules_for_year",
        {"year": "2025"},
    )
    assert todo.missing == ["tax_year"]


@pytest.mark.parametrize("bank_name", ["Jan Beispiel", "MALERMEISTER JAN BEISPIEL"])
def test_a_bill_taken_over_is_not_proposed_again_by_d293(world, private, bank_name):
    """C3 (review of 14 Dec 2026): a §35a bill taken over on its own card, its payment then
    booked „Handwerker und Haushaltsdienste“ with the bill as Beleg: D293 proposes nothing,
    whatever the bank calls the payee."""
    bill = world.document(
        "invoice",
        {
            "title": "Rechnung Malerarbeiten",
            "document_date": "2026-03-12",
            "sender": "Malermeister Jan Beispiel",
            "service_text": "Malerarbeiten Wohnzimmer",
            "labour_cost": "640.00",
            "amount_total": "850.00",
        },
        type="invoice",
        subtype="household_services_invoice",
        link_property=False,
    )
    (card,) = _open(world)
    body = dict(card.proposal)
    body["value"] = dict(body["value"], paid_to_account=True)
    world.cmd(create_input, ReturnInputCreate.model_validate(body))
    tx = private.line(date(2026, 3, 20), "-850.00", name=bank_name)
    _book(world, tx, "-850.00", "hh_household_services", document_id=bill)
    over = _overview(world)
    assert over.open == 0 and len(over.confirmed) == 1
    assert world.query(booked_input_proposals, 2026) == []
    assert len(world.query(list_return_inputs)) == 1


def test_a_december_bill_dismissed_stays_dismissed_when_paid_in_january(world, private):
    """C10 (review of 14 Dec 2026): the dismissal stored in 2026 is read in 2027, where the
    bill's line is paid; the card shows there as dismissed, never open."""
    bill = world.document(
        "invoice",
        {
            "title": "Rechnung Malerarbeiten",
            "document_date": "2026-12-28",
            "sender": "Malerbetrieb Beispiel",
            "labour_cost": "640.00",
            "amount_total": "850.00",
        },
        type="invoice",
        subtype="household_services_invoice",
        link_property=False,
    )
    (card,) = _open(world)
    world.cmd(deductions.dismiss_candidate, card.key, DismissBody(reason="private"))
    tx = private.line(date(2027, 1, 4), "-850.00", name="Malerbetrieb Beispiel")
    _book(world, tx, "-850.00", "hh_housing", document_id=bill)
    over27 = world.query(deductions.deduction_overview, 2027, today=TODAY)
    assert over27.open == 0
    assert [c.key for c in over27.dismissed] == [card.key]
    assert _overview(world).open == 0


def test_a_membership_fee_is_asked_and_no_dismisses_it(world):
    """C6 (review of 14 Dec 2026): a receipt naming only a Mitgliedsbeitrag is a question
    card; „Nein“ dismisses it with reason `other` and it stays gone. „Ja“ is the card's
    proposal taken over as a donation (the screen asks it, step 4)."""
    world.document(
        "general",
        {
            "title": "Bestätigung über Mitgliedsbeiträge",
            "amount": "120.00",
            "donation_date": "2026-05-02",
            "recipient": "Sportverein Beispiel e.V.",
            "is_membership_fee": "Mitgliedsbeitrag",
        },
        type="letter",
        subtype="donation_receipt",
        link_property=False,
    )
    (card,) = _open(world)
    assert (card.state, card.state_code) == ("needs_input", "deduction.membership_fee")
    assert card.missing == ["membership_fee_deductible"]
    world.cmd(deductions.dismiss_candidate, card.key, DismissBody(reason="other"))
    over = _overview(world)
    assert over.open == 0 and [c.key for c in over.dismissed] == [card.key]
    assert world.query(list_return_inputs) == []
