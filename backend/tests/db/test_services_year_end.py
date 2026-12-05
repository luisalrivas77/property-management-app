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


def _pay(world: World, tx, amount: str, document_id=None) -> None:
    world.cmd(
        record_set,
        AllocationSet(
            transaction_id=tx,
            allocations=[
                AllocationDraft(
                    amount=Decimal(amount),
                    category=AllocationCategory.PROPERTY_MANAGEMENT,
                    property_id=world.property_id,
                    document_id=document_id,
                )
            ],
            method=AllocationMethod.USER,
            confidence=Decimal("1"),
        ),
        confirm=False,
        auto=False,
    )


FEE = {"document_date": "2026-12-01", "amount_total": "35.70", "sender": "Muster Verwaltung"}


def test_a_payment_of_the_amount_on_the_property_pays_the_invoice_without_carrying_it(world):
    """Luis's test of 5 Dec 2026: the allocation of the bank line has no document_id."""
    fee = world.document("invoice", FEE, title="Rechnung Verwaltung 11.2026")
    assert [b.document_id for b in _listed(world)] == [fee]
    _pay(world, world.line(date(2026, 12, 3), "-35.70", name="Muster Verwaltung"), "-35.70")
    assert _listed(world) == []


def test_a_payment_outside_the_window_or_of_another_amount_pays_nothing(world):
    fee = world.document("invoice", FEE)
    _pay(world, world.line(date(2026, 10, 31), "-35.70"), "-35.70")  # 31 days before
    _pay(world, world.line(date(2026, 12, 3), "-35.71"), "-35.71")
    assert [b.document_id for b in _listed(world)] == [fee]


def test_a_payment_carrying_another_invoice_pays_only_that_one(world):
    other = world.document("invoice", FEE | {"document_date": "2026-11-15"})
    fee = world.document("invoice", FEE)
    _pay(world, world.line(date(2026, 12, 3), "-35.70"), "-35.70", document_id=other)
    assert [b.document_id for b in _listed(world)] == [fee]


def test_two_equal_invoices_and_one_payment_leave_the_later_one_listed(world):
    world.document("invoice", FEE | {"document_date": "2026-11-10"})
    later = world.document("invoice", FEE | {"document_date": "2026-11-20"})
    _pay(world, world.line(date(2026, 11, 25), "-35.70"), "-35.70")
    assert [b.document_id for b in _listed(world)] == [later]


def test_a_monthly_fee_takes_its_own_months_payment(world):
    """November's payment is on file but November's invoice is not: the December invoice takes
    the December payment, so the invoice of 15 December is not hidden by the older one."""
    world.document("invoice", FEE)
    later = world.document("invoice", FEE | {"document_date": "2026-12-15"})
    _pay(world, world.line(date(2026, 11, 4), "-35.70"), "-35.70")
    _pay(world, world.line(date(2026, 12, 3), "-35.70"), "-35.70")
    assert [b.document_id for b in _listed(world)] == [later]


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
