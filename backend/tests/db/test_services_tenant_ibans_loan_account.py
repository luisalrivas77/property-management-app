"""Phase 10 §7.41 (a) (D575–D578): rent from any of a tenant's IBANs is the tenant's, and the
own account a loan is paid from, chosen by the person and proposed from the confirmed
instalments. Synthetic values only."""

from datetime import date
from decimal import Decimal

import pytest
from db.db_support import TEST_IBAN_KEY
from db.matching_support import LOAN_IBAN, OTHER_TENANT_IBAN, TENANT_IBAN, World
from sqlalchemy import insert, select

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import allocation as allocation_table
from hausbuch.db.tables import tenancy_tenant as party_table
from hausbuch.schemas.events import EventType
from hausbuch.services import matching
from hausbuch.services.errors import NotFoundError
from hausbuch.services.events import list_events
from hausbuch.services.iban import protect_iban
from hausbuch.services.loans import get_loan, loan_paying_account, update_loan
from hausbuch.services.tenants import remove_tenant_iban, update_tenant

pytestmark = pytest.mark.db


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0])


def _match(world: World, tx_id):
    return world.cmd(matching.match_line, tx_id, iban_key=TEST_IBAN_KEY, ai_available=False)


def _rows(world: World, tx_id):
    a = allocation_table
    return world.query(
        lambda conn: conn.execute(
            select(a).where(a.c.transaction_id == tx_id, a.c.status != "superseded")
        ).all()
    )


def _tenant_of(world: World, tenancy):
    return world.query(
        lambda conn: conn.execute(
            select(party_table.c.tenant_id).where(party_table.c.tenancy_id == tenancy)
        ).scalar_one()
    )


def test_rent_from_any_iban_in_force_is_the_tenants(world):
    tenancy = world.tenancy()
    tenant = _tenant_of(world, tenancy)
    world.cmd(update_tenant, tenant, iban=OTHER_TENANT_IBAN, iban_key=TEST_IBAN_KEY)

    for paid_on, iban in ((date(2025, 1, 3), TENANT_IBAN), (date(2025, 2, 3), OTHER_TENANT_IBAN)):
        tx = world.line(paid_on, "1280.00", iban=iban, purpose="Miete")
        _match(world, tx)
        rows = _rows(world, tx)
        assert {r.tenancy_id for r in rows} == {tenancy}, iban
        assert {r.status for r in rows} == {"confirmed"}, iban


def test_rent_from_a_removed_iban_is_no_longer_the_tenants_by_its_iban(world):
    tenancy = world.tenancy()
    tenant = _tenant_of(world, tenancy)
    both = world.cmd(update_tenant, tenant, iban=OTHER_TENANT_IBAN, iban_key=TEST_IBAN_KEY)
    first = next(i for i in both.ibans if i.iban_masked == "DE89 **** 3000")  # TENANT_IBAN
    world.cmd(remove_tenant_iban, tenant, first.id)
    tx = world.line(date(2025, 1, 3), "1280.00", iban=TENANT_IBAN, purpose="Überweisung")
    _match(world, tx)
    assert {r.method for r in _rows(world, tx)} != {"matcher_rent"}


# --- The loan's paying account (D577, D578) -------------------------------------------------


def _other_account(world: World, label: str, kind: str):
    """A second account: a savings account (with a synthetic IBAN, as a bank kind needs) or a
    depot (without)."""
    iban = protect_iban("DE75512108001245126199", TEST_IBAN_KEY) if kind != "depot" else None
    with workspace_transaction(world.engine, world.ws) as conn:
        return conn.execute(
            insert(account_table)
            .values(
                workspace_id=world.ws,
                label=label,
                bank="Testbank",
                iban_masked=None if iban is None else iban.masked,
                iban_hmac=None if iban is None else iban.hmac,
                opening_balance=Decimal("0.00"),
                opening_balance_on=date(2024, 1, 1),
                kind=kind,
                created_at=world.now,
                updated_at=world.now,
            )
            .returning(account_table.c.id)
        ).scalar_one()


def test_the_paying_account_is_proposed_from_the_confirmed_instalments(world):
    loan = world.loan()
    assert world.query(loan_paying_account, loan).proposal is None  # nothing paid yet
    for month in (5, 6):
        tx = world.line(date(2024, month, 2), "-1400.00", iban=LOAN_IBAN, purpose="Rate")
        _match(world, tx)

    found = world.query(loan_paying_account, loan)
    assert (found.account_id, found.label) == (None, None)
    assert found.proposal is not None
    assert (found.proposal.account_id, found.proposal.label) == (world.account_id, "Konto")
    assert (found.proposal.instalments, found.proposal.last_paid_on) == (2, date(2024, 6, 2))
    # A proposal is never stored by itself.
    assert world.query(get_loan, loan).paying_account_id is None


def test_choosing_the_paying_account_is_a_loan_update_on_the_record(world):
    loan = world.loan()
    savings = _other_account(world, "Tagesgeld", kind="bank_savings")

    chosen = world.cmd(update_loan, loan, paying_account_id=world.account_id)
    assert chosen.paying_account_id == world.account_id
    read = world.query(loan_paying_account, loan)
    assert (read.account_id, read.label, read.proposal) == (world.account_id, "Konto", None)
    # A correction: the event keeps the old and the new account; no rematch is queued for it.
    world.cmd(update_loan, loan, paying_account_id=savings)
    world.cmd(update_loan, loan, paying_account_id=savings)  # the same: no event
    events = [
        e for e in world.query(list_events, entity_id=loan) if e.type is EventType.LOAN_UPDATED
    ]
    assert [e.payload["changes"]["paying_account_id"] for e in events] == [
        {"old": None, "new": str(world.account_id)},
        {"old": str(world.account_id), "new": str(savings)},
    ]
    cleared = world.cmd(update_loan, loan, paying_account_id=None)
    assert cleared.paying_account_id is None


def test_the_paying_account_is_an_own_bank_account_of_the_workspace(world, app_engine):
    loan = world.loan()
    depot = _other_account(world, "Depot", kind="depot")
    with pytest.raises(ValueError, match="current or savings"):
        world.cmd(update_loan, loan, paying_account_id=depot)
    with pytest.raises(NotFoundError):
        world.cmd(update_loan, loan, paying_account_id=world.unit_id)
    assert world.query(get_loan, loan).paying_account_id is None
