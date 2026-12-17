"""Database tests for running-month „Frei zum Anlegen“ (`services.health.health_months`) and
live Goal Plan progress (`services.goal_details.goal_details`)."""

import hashlib
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from db.db_support import TEST_IBAN_KEY
from db.matching_support import World
from db.test_goal_path import DOABLE, _goal_world
from db.test_services_health import _account, _book, _statement
from db.test_services_health_snapshots import TODAY as GOAL_TODAY
from sqlalchemy import insert

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import account_extra_iban as extra_iban_table
from hausbuch.db.tables import statement_import as import_table
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.db.tables import transfer_link as transfer_link_table
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.enums import AccountKind, ImportStatus
from hausbuch.schemas.health import InvestBudgetStatus
from hausbuch.services import goal_details, health, iban

pytestmark = pytest.mark.db

NOW = datetime(2027, 4, 10, 8, 0, tzinfo=UTC)
TODAY = date(2027, 4, 10)
CHECK_IBAN = "DE89370400440532013001"
CARD_PAY_IBAN = "DE89370400440532013002"
CARD_EXTRA_IBAN = "DE89370400440532013003"
DEPOT_IBAN = "DE89370400440532013004"
SAVINGS_IBAN = "DE89370400440532013005"


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0], now=NOW)


def _imp(
    world: World, account_id: uuid.UUID, first: date, last: date, *, fmt="camt", period_end=None
):
    with workspace_transaction(world.engine, world.ws) as conn:
        doc = world._document_row(conn, type="statement", subtype=None, title=None)
        return conn.execute(
            insert(import_table)
            .values(
                workspace_id=world.ws,
                account_id=account_id,
                document_id=doc,
                format=fmt,
                status=ImportStatus.RECONCILED.value,
                period_end=period_end,
                balance_source="file",
                declared_opening=Decimal("0.00"),
                computed_opening=Decimal("0.00"),
                declared_closing=Decimal("0.00"),
                computed_closing=Decimal("0.00"),
                first_booking_on=first,
                last_booking_on=last,
                created_at=NOW,
                updated_at=NOW,
            )
            .returning(import_table.c.id)
        ).scalar_one()


def _tx(
    world: World,
    account_id: uuid.UUID,
    import_id: uuid.UUID,
    booked_on: date,
    amount: str,
    *,
    iban_str: str | None = None,
    name: str | None = None,
    purpose: str = "",
) -> uuid.UUID:
    prot = None if iban_str is None else iban.protect_iban(iban_str, TEST_IBAN_KEY)
    with workspace_transaction(world.engine, world.ws) as conn:
        return conn.execute(
            insert(transaction_table)
            .values(
                workspace_id=world.ws,
                account_id=account_id,
                import_id=import_id,
                line_hash=hashlib.sha256(uuid.uuid4().bytes).digest(),
                booking_date=booked_on,
                value_date=booked_on,
                amount=Decimal(amount),
                counterparty_name=name,
                counterparty_iban_masked=None if prot is None else prot.masked,
                counterparty_iban_hmac=None if prot is None else prot.hmac,
                purpose=purpose,
                created_at=NOW,
            )
            .returning(transaction_table.c.id)
        ).scalar_one()


def _setup_closed_march_and_april(world: World):
    """Cover world's rental account through April 2027, create checking/savings/depot/wallet."""
    _statement(world, world.account_id, date(2027, 3, 1), date(2027, 4, 5), NOW)
    checking = _account(world, "Giro", AccountKind.BANK_CURRENT)
    savings = _account(world, "Tagesgeld", AccountKind.BANK_SAVINGS)
    depot = _account(world, "Depot", AccountKind.DEPOT)
    wallet = _account(world, "Cold Wallet", AccountKind.WALLET)
    c_imp = _imp(world, checking, date(2027, 3, 1), date(2027, 4, 5))
    s_imp = _imp(world, savings, date(2027, 3, 1), date(2027, 4, 5))
    d_imp = _imp(world, depot, date(2027, 3, 1), date(2027, 4, 5))

    sal = _tx(world, checking, c_imp, date(2027, 3, 28), "5000.00", name="Arbeitgeber")
    _book(world, sal, "5000.00", C.HH_SALARY)
    kg = _tx(world, checking, c_imp, date(2027, 3, 15), "250.00", name="Familienkasse")
    _book(world, kg, "250.00", C.HH_CHILD_BENEFIT)
    food = _tx(world, checking, c_imp, date(2027, 3, 18), "-2000.00", name="Einkauf")
    _book(world, food, "-2000.00", C.HH_GROCERIES)
    return checking, c_imp, savings, s_imp, depot, d_imp, wallet


def test_running_month_invest_budget_and_exclusions(world: World) -> None:
    checking, c_imp, savings, s_imp, depot, d_imp, wallet = _setup_closed_march_and_april(world)

    # Real investment link checking -> depot (1.000 EUR)
    out_d = _tx(world, checking, c_imp, date(2027, 4, 3), "-1000.00", name="Trade Republic")
    in_d = _tx(world, depot, d_imp, date(2027, 4, 3), "1000.00")
    _book(world, out_d, "-1000.00", C.INTERNAL_TRANSFER_OUT)
    _book(world, in_d, "1000.00", C.INTERNAL_TRANSFER_IN)

    # Reserve transfer checking -> savings (600 EUR): MUST be excluded from invested_total
    out_s = _tx(world, checking, c_imp, date(2027, 4, 4), "-600.00", name="Tagesgeld")
    in_s = _tx(world, savings, s_imp, date(2027, 4, 4), "600.00")
    _book(world, out_s, "-600.00", C.INTERNAL_TRANSFER_OUT)
    _book(world, in_s, "600.00", C.INTERNAL_TRANSFER_IN)

    with workspace_transaction(world.engine, world.ws) as conn:
        for out_id, in_id in ((out_d, in_d), (out_s, in_s)):
            conn.execute(
                insert(transfer_link_table).values(
                    id=uuid.uuid4(),
                    workspace_id=world.ws,
                    kind="internal",
                    out_transaction_id=out_id,
                    in_transaction_id=in_id,
                    matched_by="matcher",
                    created_at=NOW,
                )
            )

    # Unlinked hh_investment (300 EUR) + unlinked hh_investment_savings (400 EUR -> excluded)
    inv_other = _tx(world, checking, c_imp, date(2027, 4, 5), "-300.00", name="Direct Invest")
    _book(world, inv_other, "-300.00", C.HH_INVESTMENT)
    inv_sav = _tx(world, checking, c_imp, date(2027, 4, 5), "-400.00", name="Ext Tagesgeld")
    _book(world, inv_sav, "-400.00", C.HH_INVESTMENT_SAVINGS)

    views = world.query(health.health_months, "2027-04", "2027-04", TODAY)
    assert len(views) == 1
    ib = views[0].invest_budget
    assert ib is not None
    assert ib.basis_month == "2027-03"
    assert ib.status is InvestBudgetStatus.READY
    # 5000 salary (Kindergeld excluded) - 2000 spending = 3000 surplus; 10% buffer = 300 -> 2700
    assert ib.salaries == Decimal("5000.00")
    assert ib.private_spending == Decimal("2000.00")
    assert ib.surplus == Decimal("3000.00")
    assert ib.buffer_amount == Decimal("300.00")
    assert ib.investable == Decimal("2700.00")
    assert ib.invested_depot == Decimal("1000.00")
    assert ib.invested_other == Decimal("300.00")
    assert ib.invested_total == Decimal("1300.00")
    assert ib.remaining == Decimal("1400.00")


def test_credit_card_early_unlock_via_extra_iban_and_open_transfer_allowed(world: World) -> None:
    checking, c_imp, *_ = _setup_closed_march_and_april(world)
    card = _account(world, "Barclays Visa", AccountKind.CREDIT_CARD)
    with workspace_transaction(world.engine, world.ws) as conn:
        pay = iban.protect_iban(CARD_PAY_IBAN, TEST_IBAN_KEY)
        extra = iban.protect_iban(CARD_EXTRA_IBAN, TEST_IBAN_KEY)
        conn.execute(
            insert(extra_iban_table).values(
                id=uuid.uuid4(),
                workspace_id=world.ws,
                account_id=card,
                iban_masked=extra.masked,
                iban_hmac=extra.hmac,
                created_at=NOW,
            )
        )
        # Card statement only covered through 2027-03-20 (partial card spending = 200.00 in March)
        c_card_imp = conn.execute(
            insert(import_table)
            .values(
                workspace_id=world.ws,
                account_id=card,
                document_id=world._document_row(conn, type="statement", subtype=None, title=None),
                format="pdf",
                status=ImportStatus.RECONCILED.value,
                period_end=date(2027, 3, 20),
                balance_source="file",
                declared_opening=Decimal("0.00"),
                computed_opening=Decimal("0.00"),
                declared_closing=Decimal("-200.00"),
                computed_closing=Decimal("-200.00"),
                first_booking_on=date(2027, 3, 1),
                last_booking_on=date(2027, 3, 20),
                created_at=NOW,
                updated_at=NOW,
            )
            .returning(import_table.c.id)
        ).scalar_one()
        conn.execute(
            account_table.update()
            .where(account_table.c.id == card)
            .values(payment_iban_masked=pay.masked, payment_iban_hmac=pay.hmac)
        )

    card_tx = _tx(world, card, c_card_imp, date(2027, 3, 12), "-200.00", name="Hotel")
    _book(world, card_tx, "-200.00", C.HH_TRAVEL)

    # Stale settlement from 2027-03-16 (<= card.covered_to=2027-03-20) must be ignored
    stale = _tx(
        world,
        checking,
        c_imp,
        date(2027, 3, 16),
        "-120.00",
        iban_str=CARD_PAY_IBAN,
        name="Old Cycle",
    )
    _book(world, stale, "-120.00", C.INTERNAL_TRANSFER_OUT)

    # Unlinked April 2 settlement matching card extra IBAN for 750.00
    payoff = _tx(
        world,
        checking,
        c_imp,
        date(2027, 4, 2),
        "-750.00",
        iban_str=CARD_EXTRA_IBAN,
        name="Barclays Einzug",
    )
    _book(world, payoff, "-750.00", C.INTERNAL_TRANSFER_OUT)

    views = world.query(health.health_months, "2027-03", "2027-04", TODAY)
    march, april = views[0], views[1]
    assert march.closed.closed is False  # formal month closing remains strict!
    ib = april.invest_budget
    assert ib is not None
    assert ib.status is InvestBudgetStatus.CARD_SETTLED
    assert len(ib.card_settlements) == 1
    assert ib.card_settlements[0].account_id == card
    assert ib.card_settlements[0].payment_amount == Decimal("750.00")
    assert ib.card_settlements[0].added_spending == Decimal("550.00")  # 750 - 200 already in March
    assert ib.surplus == Decimal("2250.00")  # 5000 - (2000 + 200) - 550


def test_goal_details_month_progress_live(world: World) -> None:
    _goal_world(world, DOABLE)
    got = world.query(goal_details.goal_details, GOAL_TODAY)
    assert got.month_progress is not None
    assert got.month_progress.month == "2027-04"
    assert got.month_progress.total_target > 0
    assert got.month_progress.total_count >= 2
