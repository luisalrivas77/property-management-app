"""services.year_end reads the December checklist's invoices (docs/phases/phase-3.md D329): an
AI-read invoice's own date, amount and sender; its property through a loan link; a payment
proposed in Zu prüfen already counts as found; a bill of two properties names none. Invented
names and amounts only."""

from datetime import date
from decimal import Decimal

import pytest
from db.matching_support import World
from sqlalchemy import insert

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import document_link as link_table
from hausbuch.schemas.allocation import (
    AllocationCategory,
    AllocationDraft,
    AllocationMethod,
    AllocationSet,
)
from hausbuch.schemas.property import Address, PropertyCreate
from hausbuch.services.allocations import record_set
from hausbuch.services.properties import create_property
from hausbuch.services.year_end import bill_facts, year_end_checklist

pytestmark = pytest.mark.db

DECEMBER = date(2026, 12, 5)
READ = {"document_date": "2026-11-02", "amount_total": "476.00", "sender": "Muster Elektro"}


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0])


def _listed(world: World) -> list:
    return world.query(year_end_checklist, DECEMBER).bills


def test_an_ai_read_invoice_and_its_payment_proposed_in_zu_pruefen(world):
    bill = world.document("invoice", READ, title="Rechnung Elektrik")
    [item] = _listed(world)
    assert (item.document_id, item.property_id, item.issued_on, item.amount, item.issuer) == (
        bill,
        world.property_id,
        date(2026, 11, 2),
        Decimal("476.00"),
        "Muster Elektro",
    )

    tx = world.line(date(2026, 11, 20), "-476.00", name="Muster Elektro")
    world.cmd(
        record_set,
        AllocationSet(
            transaction_id=tx,
            allocations=[
                AllocationDraft(
                    amount=Decimal("-476.00"),
                    category=AllocationCategory.REPAIRS,
                    property_id=world.property_id,
                    document_id=bill,
                )
            ],
            method=AllocationMethod.USER,
            confidence=Decimal("1"),
        ),
        confirm=False,
        auto=False,
    )
    assert _listed(world) == []


def test_the_property_through_a_loan_and_none_for_two(world):
    loan = world.loan()
    by_loan = world.document("invoice", READ, link_property=False, loan_ids=[loan])
    two = world.document("invoice", READ | {"amount_total": "99.00"})
    other = world.cmd(
        create_property,
        PropertyCreate(
            label="Haus Muster",
            kind="efh",
            address=Address(
                street="Musterweg", house_number="1", postal_code="10115", city="Berlin"
            ),
            build_year=2001,
            notarized_on=date(2024, 3, 15),
            purchase_date=date(2024, 5, 1),
            purchase_price=Decimal("400000.00"),
        ),
    ).id
    with workspace_transaction(world.engine, world.ws) as conn:
        conn.execute(
            insert(link_table).values(
                workspace_id=world.ws, document_id=two, property_id=other, created_at=world.now
            )
        )
    facts = {f.document_id: f for f in world.query(bill_facts)}
    assert facts[by_loan].property_id == world.property_id
    assert facts[two].property_id is None
    assert [b.document_id for b in _listed(world)] == [by_loan]
