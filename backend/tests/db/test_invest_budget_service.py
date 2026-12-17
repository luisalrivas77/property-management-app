"""Database tests for running-month „Frei zum Anlegen“ (`services.health.health_months`) and
live Goal Plan progress (`services.goal_details.goal_details`)."""

import hashlib
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from db.db_support import TEST_IBAN_KEY
from db.matching_support import World
from db.test_goal_path import DOABLE, _goal_world
from db.test_services_health import _account, _book
from db.test_services_health_snapshots import TODAY as GOAL_TODAY
from sqlalchemy import insert, select, update

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import account_extra_iban as extra_iban_table
from hausbuch.db.tables import carried_counterparty as carry_table
from hausbuch.db.tables import household_scenario as scenario_table
from hausbuch.db.tables import statement_import as import_table
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.db.tables import transfer_link as transfer_link_table
from hausbuch.schemas.allocation import (
    AllocationCategory as C,
)
from hausbuch.schemas.allocation import (
    AllocationDraft,
    AllocationMethod,
    AllocationSet,
)
from hausbuch.schemas.enums import AccountKind, AccountPurpose, ImportStatus
from hausbuch.schemas.health import InvestBudgetStatus
from hausbuch.services import allocations, goal_details, health, iban

pytestmark = pytest.mark.db

NOW = datetime(2027, 4, 10, 8, 0, tzinfo=UTC)
TODAY = date(2027, 4, 10)
CHECK_IBAN = "DE62370400440532013001"
CARD_PAY_IBAN = "DE35370400440532013002"
CARD_EXTRA_IBAN = "DE08370400440532013003"
DEPOT_IBAN = "DE78370400440532013004"
SAVINGS_IBAN = "DE51370400440532013005"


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
    r_imp = _imp(world, world.account_id, date(2027, 3, 1), date(2027, 4, 5))
    checking = _account(world, "Giro", AccountKind.BANK_CURRENT)
    savings = _account(world, "Tagesgeld", AccountKind.BANK_SAVINGS)
    depot = _account(world, "Depot", AccountKind.DEPOT)
    wallet = _account(world, "Cold Wallet", AccountKind.WALLET)
    c_imp = _imp(world, checking, date(2027, 3, 1), date(2027, 4, 5))
    s_imp = _imp(world, savings, date(2027, 3, 1), date(2027, 4, 5))
    d_imp = _imp(world, depot, date(2027, 3, 1), date(2027, 4, 5))

    # Each covered account needs at least one line in March so `_first_days` sees history_start.
    rent_tx = _tx(world, world.account_id, r_imp, date(2027, 3, 2), "500.00", name="Mieter")
    _book(world, rent_tx, "500.00", C.RENT_COLD)  # positive rental cash -> rental_shortfall stays 0
    sav_int = _tx(world, savings, s_imp, date(2027, 3, 2), "5.00", name="Zinsen")
    _book(world, sav_int, "5.00", C.HH_OTHER_INCOME)  # non-salary -> excluded from salaries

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
        for out_id, in_id, link_kind in (
            (out_d, in_d, "depot_cash"),
            (out_s, in_s, "bank"),
        ):
            conn.execute(
                insert(transfer_link_table).values(
                    id=uuid.uuid4(),
                    workspace_id=world.ws,
                    kind=link_kind,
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

    # Stale settlement from 2027-03-16 (<= card.covered_to=2027-03-20), already linked to the
    # card statement's counterpart credit: must be ignored for March's uncovered tail.
    stale = _tx(
        world,
        checking,
        c_imp,
        date(2027, 3, 16),
        "-120.00",
        iban_str=CARD_PAY_IBAN,
        name="Old Cycle",
    )
    stale_in = _tx(world, card, c_card_imp, date(2027, 3, 16), "120.00", name="Ausgleich")
    _book(world, stale, "-120.00", C.INTERNAL_TRANSFER_OUT)
    _book(world, stale_in, "120.00", C.INTERNAL_TRANSFER_IN)
    with workspace_transaction(world.engine, world.ws) as conn:
        conn.execute(
            insert(transfer_link_table).values(
                id=uuid.uuid4(),
                workspace_id=world.ws,
                kind="bank",
                out_transaction_id=stale,
                in_transaction_id=stale_in,
                matched_by="matcher",
                created_at=NOW,
            )
        )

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
    got_before = world.query(goal_details.goal_details, GOAL_TODAY)
    assert got_before.month_progress is not None
    assert got_before.month_progress.month == "2027-04"
    assert got_before.month_progress.total_target > 0
    assert got_before.month_progress.total_count >= 2

    # Issue #4 & #5: a running-month (April) WANT line in a category with 0.00 closed-window
    # spend (C.HH_SPORT) updates live reserve_current/missing/done AND wants_spent via class_of.
    with workspace_transaction(world.engine, world.ws) as conn:
        priv = conn.execute(
            select(account_table.c.id).where(
                account_table.c.kind == AccountKind.BANK_CURRENT.value,
                account_table.c.purpose == AccountPurpose.PRIVATE.value,
            )
        ).scalar_one()
        priv_imp = conn.execute(
            select(import_table.c.id).where(import_table.c.account_id == priv)
        ).scalar_one()
        conn.execute(
            update(import_table)
            .where(import_table.c.id == priv_imp)
            .values(last_booking_on=date(2027, 4, 10))
        )
    sport_tx = _tx(world, priv, priv_imp, date(2027, 4, 5), "-150.00", name="Sportverein")
    _book(world, sport_tx, "-150.00", C.HH_SPORT)

    got_after = world.query(goal_details.goal_details, GOAL_TODAY)
    mp_before = got_before.month_progress
    mp_after = got_after.month_progress
    assert mp_after is not None
    assert mp_after.reserve_current == mp_before.reserve_current - Decimal("150.00")
    assert mp_after.wants_spent == (mp_before.wants_spent or Decimal("0.00")) + Decimal("150.00")


def test_no_uncovered_cards_with_open_transfer_stays_preliminary(world: World) -> None:
    checking, c_imp, *_ = _setup_closed_march_and_april(world)
    unmatched = _tx(world, checking, c_imp, date(2027, 3, 25), "-200.00", name="Unmatched")
    _book(world, unmatched, "-200.00", C.INTERNAL_TRANSFER_OUT)

    views = world.query(health.health_months, "2027-04", "2027-04", TODAY)
    ib = views[0].invest_budget
    assert ib is not None
    assert ib.status is InvestBudgetStatus.PRELIMINARY
    assert any(t.code.value == "transfer_open" for t in ib.missing_todos)


def test_stale_card_settlement_guards(world: World) -> None:
    checking, c_imp, *_ = _setup_closed_march_and_april(world)
    card = _account(world, "Barclays Visa", AccountKind.CREDIT_CARD)
    with workspace_transaction(world.engine, world.ws) as conn:
        pay = iban.protect_iban(CARD_PAY_IBAN, TEST_IBAN_KEY)
        conn.execute(
            account_table.update()
            .where(account_table.c.id == card)
            .values(payment_iban_masked=pay.masked, payment_iban_hmac=pay.hmac)
        )
        # Case A: card covered_to 2 months behind (2027-02-20 < 2027-02-28) -> never settled
        imp_old = conn.execute(
            insert(import_table)
            .values(
                workspace_id=world.ws,
                account_id=card,
                document_id=world._document_row(conn, type="statement", subtype=None, title=None),
                format="pdf",
                status=ImportStatus.RECONCILED.value,
                period_end=date(2027, 2, 20),
                balance_source="file",
                declared_opening=Decimal("0.00"),
                computed_opening=Decimal("0.00"),
                declared_closing=Decimal("0.00"),
                computed_closing=Decimal("0.00"),
                first_booking_on=date(2027, 2, 1),
                last_booking_on=date(2027, 2, 20),
                created_at=NOW,
                updated_at=NOW,
            )
            .returning(import_table.c.id)
        ).scalar_one()

    _tx_april = _tx(
        world,
        checking,
        c_imp,
        date(2027, 4, 2),
        "-600.00",
        iban_str=CARD_PAY_IBAN,
        name="Barclays",
    )
    _book(world, _tx_april, "-600.00", C.INTERNAL_TRANSFER_OUT)
    views = world.query(health.health_months, "2027-04", "2027-04", TODAY)
    assert views[0].invest_budget is not None
    assert views[0].invest_budget.status is InvestBudgetStatus.PRELIMINARY
    assert views[0].invest_budget.card_settlements == []

    # Case B: mid-month covered_to (2027-03-20): debit on 2027-03-19 (< day 20) and 2027-03-23
    # (<= 2027-03-25) are both rejected while April 2 debit settles.
    with workspace_transaction(world.engine, world.ws) as conn:
        conn.execute(
            update(import_table)
            .where(import_table.c.id == imp_old)
            .values(
                period_end=date(2027, 3, 20),
                last_booking_on=date(2027, 3, 20),
            )
        )
    early_m2 = _tx(
        world, checking, c_imp, date(2027, 3, 19), "-100.00", iban_str=CARD_PAY_IBAN, name="M-2"
    )
    _book(world, early_m2, "-100.00", C.INTERNAL_TRANSFER_OUT)
    mid_month = _tx(
        world, checking, c_imp, date(2027, 3, 23), "-200.00", iban_str=CARD_PAY_IBAN, name="Mid"
    )
    _book(world, mid_month, "-200.00", C.INTERNAL_TRANSFER_OUT)

    views_mid = world.query(health.health_months, "2027-04", "2027-04", TODAY)
    ib_mid = views_mid[0].invest_budget
    assert ib_mid is not None
    assert len(ib_mid.card_settlements) == 1
    assert ib_mid.card_settlements[0].booked_on == date(2027, 4, 2)
    assert ib_mid.card_settlements[0].payment_amount == Decimal("600.00")


def test_withdrawn_matcher_link_and_split_settlement(world: World) -> None:
    checking, c_imp, savings, s_imp, *_ = _setup_closed_march_and_april(world)
    card = _account(world, "Barclays Visa", AccountKind.CREDIT_CARD)
    with workspace_transaction(world.engine, world.ws) as conn:
        pay = iban.protect_iban(CARD_PAY_IBAN, TEST_IBAN_KEY)
        conn.execute(
            account_table.update()
            .where(account_table.c.id == card)
            .values(payment_iban_masked=pay.masked, payment_iban_hmac=pay.hmac)
        )

    # (a) Running-month tx whose matcher link was withdrawn by re-booking to securities
    inv_tx = _tx(world, checking, c_imp, date(2027, 4, 6), "-500.00", name="Broker")
    sav_in = _tx(world, savings, s_imp, date(2027, 4, 6), "500.00")
    _book(world, sav_in, "500.00", C.INTERNAL_TRANSFER_IN)
    with workspace_transaction(world.engine, world.ws) as conn:
        conn.execute(
            insert(transfer_link_table).values(
                id=uuid.uuid4(),
                workspace_id=world.ws,
                kind="bank",
                out_transaction_id=inv_tx,
                in_transaction_id=sav_in,
                matched_by="matcher",
                created_at=NOW,
            )
        )
    _book(world, inv_tx, "-500.00", C.HH_INVESTMENT_SECURITIES)  # withdraws matcher link

    # (b) Split settlement in March (-50 hh_credit_card + -800 internal_transfer_out) with a
    # withdrawn matcher link (re-booked one side so matcher link no longer holds)
    split_tx = _tx(
        world,
        checking,
        c_imp,
        date(2027, 3, 28),
        "-850.00",
        iban_str=CARD_PAY_IBAN,
        name="Barclays Split",
    )
    bogus_in = _tx(world, savings, s_imp, date(2027, 3, 28), "850.00")
    _book(world, bogus_in, "850.00", C.HH_GROCERIES)  # NOT a transfer -> withdraws matcher link
    with workspace_transaction(world.engine, world.ws) as conn:
        conn.execute(
            insert(transfer_link_table).values(
                id=uuid.uuid4(),
                workspace_id=world.ws,
                kind="bank",
                out_transaction_id=split_tx,
                in_transaction_id=bogus_in,
                matched_by="matcher",
                created_at=NOW,
            )
        )
    world.cmd(
        allocations.record_set,
        AllocationSet(
            transaction_id=split_tx,
            allocations=[
                AllocationDraft(amount=Decimal("-50.00"), category=C.HH_CREDIT_CARD),
                AllocationDraft(amount=Decimal("-800.00"), category=C.INTERNAL_TRANSFER_OUT),
            ],
            method=AllocationMethod.USER,
            confidence=Decimal("1.000"),
        ),
        confirm=True,
        auto=False,
    )

    views = world.query(health.health_months, "2027-04", "2027-04", TODAY)
    ib = views[0].invest_budget
    assert ib is not None
    assert ib.invested_depot == Decimal("500.00")
    assert len(ib.card_settlements) == 1
    assert ib.card_settlements[0].payment_amount == Decimal("850.00")
    assert ib.card_settlements[0].added_spending == Decimal("800.00")
    assert ib.card_settlements[0].already_in_spending is False


def test_unlinked_carried_iban_depot_transfers_counted_and_reserve_depot_excluded(
    world: World,
) -> None:
    """Running-month unlinked `internal_transfer_out` debits whose own or carried IBAN
    (`carried_counterparty`) uniquely names a non-reserve depot count immediately before the
    depot's month-end PDF arrives, while a reserve depot (`reserve_accounts.added`) is excluded,
    and linking later does not double-count."""
    checking, c_imp, _savings, _s_imp, _depot, _d_imp, _wallet = _setup_closed_march_and_april(
        world
    )
    depot_a = _account(world, "Quirion Globales Portfolio", AccountKind.DEPOT)
    depot_b = _account(world, "Quirion Megatrends Portfolio", AccountKind.DEPOT)
    depot_res = _account(world, "Quirion Cash Invest Portfolio", AccountKind.DEPOT)

    # Valid mod-97 IBANs for each depot
    iban_a = "DE24370400440532013006"
    iban_b = "DE94370400440532013007"
    iban_res = "DE67370400440532013008"
    with workspace_transaction(world.engine, world.ws) as conn:
        for aid, raw in ((depot_a, iban_a), (depot_b, iban_b), (depot_res, iban_res)):
            prot = iban.protect_iban(raw, TEST_IBAN_KEY)
            conn.execute(
                account_table.update()
                .where(account_table.c.id == aid)
                .values(iban_masked=prot.masked, iban_hmac=prot.hmac)
            )
        # Mark Quirion Cash Invest Portfolio as a reserve depot
        conn.execute(
            insert(scenario_table).values(
                id=uuid.uuid4(),
                workspace_id=world.ws,
                name="Default",
                is_default=True,
                levers={"reserve_accounts": {"added": [str(depot_res)], "removed": []}},
                created_at=NOW,
            )
        )

    # Three unlinked April debits on checking with NO own counterparty_iban (like DKB PDF),
    # each carrying its target depot's IBAN in `carried_counterparty`
    tx_a = _tx(world, checking, c_imp, date(2027, 4, 3), "-600.00", name="Quirion A")
    tx_b = _tx(world, checking, c_imp, date(2027, 4, 3), "-600.00", name="Quirion B")
    tx_res = _tx(world, checking, c_imp, date(2027, 4, 3), "-7750.00", name="Quirion Reserve")
    for tx_id in (tx_a, tx_b, tx_res):
        _book(world, tx_id, "-600.00" if tx_id != tx_res else "-7750.00", C.INTERNAL_TRANSFER_OUT)

    with workspace_transaction(world.engine, world.ws) as conn:
        for tx_id, raw in ((tx_a, iban_a), (tx_b, iban_b), (tx_res, iban_res)):
            prot = iban.protect_iban(raw, TEST_IBAN_KEY)
            conn.execute(
                insert(carry_table).values(
                    id=uuid.uuid4(),
                    workspace_id=world.ws,
                    transaction_id=tx_id,
                    source_import_id=c_imp,
                    iban_hmac=prot.hmac,
                    iban_masked=prot.masked,
                    created_at=NOW,
                )
            )

    views = world.query(health.health_months, "2027-04", "2027-04", TODAY)
    ib = views[0].invest_budget
    assert ib is not None
    assert ib.invested_depot == Decimal("1200.00")
    assert ib.invested_total == Decimal("1200.00")
    assert sorted(m.label for m in ib.invested_items) == [
        "Quirion Globales Portfolio",
        "Quirion Megatrends Portfolio",
    ]

    # Once depot_a's statement arrives and links tx_a, it must still be counted once (1200.00)
    da_imp = _imp(world, depot_a, date(2027, 4, 1), date(2027, 4, 5))
    in_a = _tx(world, depot_a, da_imp, date(2027, 4, 3), "600.00", name="Einzahlung")
    _book(world, in_a, "600.00", C.INTERNAL_TRANSFER_IN)
    with workspace_transaction(world.engine, world.ws) as conn:
        conn.execute(
            insert(transfer_link_table).values(
                id=uuid.uuid4(),
                workspace_id=world.ws,
                kind="depot_cash",
                out_transaction_id=tx_a,
                in_transaction_id=in_a,
                matched_by="matcher",
                created_at=NOW,
            )
        )
    views_linked = world.query(health.health_months, "2027-04", "2027-04", TODAY)
    ib_linked = views_linked[0].invest_budget
    assert ib_linked is not None
    assert ib_linked.invested_depot == Decimal("1200.00")
    assert ib_linked.invested_total == Decimal("1200.00")


def test_goal_details_counts_unlinked_carried_iban_depot_transfer(world: World) -> None:
    _goal_world(world, DOABLE)
    got_before = world.query(goal_details.goal_details, GOAL_TODAY)
    assert got_before.month_progress is not None
    before_depot = got_before.month_progress.depot_invested

    depot = _account(world, "Quirion Globales Portfolio", AccountKind.DEPOT)
    depot_res = _account(world, "Quirion Cash Invest", AccountKind.DEPOT)
    iban_d = "DE24370400440532013006"
    iban_res = "DE89370400440532013000"
    with workspace_transaction(world.engine, world.ws) as conn:
        for aid, raw in ((depot, iban_d), (depot_res, iban_res)):
            prot = iban.protect_iban(raw, TEST_IBAN_KEY)
            conn.execute(
                account_table.update()
                .where(account_table.c.id == aid)
                .values(iban_masked=prot.masked, iban_hmac=prot.hmac)
            )
        superseded = select(scenario_table.c.supersedes_id).where(
            scenario_table.c.supersedes_id.is_not(None)
        )
        scen = (
            conn.execute(
                select(scenario_table).where(
                    scenario_table.c.is_default.is_(True),
                    scenario_table.c.withdrawn.is_(False),
                    scenario_table.c.id.not_in(superseded),
                )
            )
            .mappings()
            .one()
        )
        levers = dict(scen["levers"])
        levers["reserve_accounts"] = {"added": [str(depot_res)], "removed": []}
        conn.execute(
            insert(scenario_table).values(
                id=uuid.uuid4(),
                workspace_id=world.ws,
                name=scen["name"],
                is_default=True,
                levers=levers,
                supersedes_id=scen["id"],
                created_at=scen["created_at"] + timedelta(seconds=1),
            )
        )
        priv = conn.execute(
            select(account_table.c.id).where(
                account_table.c.kind == AccountKind.BANK_CURRENT.value,
                account_table.c.purpose == AccountPurpose.PRIVATE.value,
            )
        ).scalar_one()
        priv_imp = conn.execute(
            select(import_table.c.id).where(import_table.c.account_id == priv)
        ).scalar_one()
        conn.execute(
            update(import_table)
            .where(import_table.c.id == priv_imp)
            .values(last_booking_on=date(2027, 4, 10))
        )
    tx_d = _tx(world, priv, priv_imp, date(2027, 4, 4), "-600.00", name="Quirion")
    tx_res = _tx(world, priv, priv_imp, date(2027, 4, 4), "-7750.00", name="Quirion Cash")
    _book(world, tx_d, "-600.00", C.INTERNAL_TRANSFER_OUT)
    _book(world, tx_res, "-7750.00", C.INTERNAL_TRANSFER_OUT)
    with workspace_transaction(world.engine, world.ws) as conn:
        for tx_id, raw in ((tx_d, iban_d), (tx_res, iban_res)):
            prot = iban.protect_iban(raw, TEST_IBAN_KEY)
            conn.execute(
                insert(carry_table).values(
                    id=uuid.uuid4(),
                    workspace_id=world.ws,
                    transaction_id=tx_id,
                    source_import_id=priv_imp,
                    iban_hmac=prot.hmac,
                    iban_masked=prot.masked,
                    created_at=NOW,
                )
            )

    got_after = world.query(goal_details.goal_details, GOAL_TODAY)
    assert got_after.month_progress is not None
    assert got_after.month_progress.depot_invested == before_depot + Decimal("600.00")
