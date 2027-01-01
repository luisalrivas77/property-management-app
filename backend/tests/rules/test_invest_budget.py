"""Pure tests for running-month „Frei zum Anlegen“, credit-card early unlock, and Goal Plan
live progress (`rules/budget/invest_budget.py`), plus `rule_version()` invariance."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

from hausbuch.rules.budget.invest_budget import (
    CardSettlementCandidate,
    InvestmentLine,
    compute_goal_month_progress,
    compute_invest_budget,
)
from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.enums import AccountKind
from hausbuch.schemas.health import (
    ClosedMonth,
    ClosedReason,
    ClosedReasonCode,
    HealthTodo,
    HealthTodoCode,
    HouseholdMonth,
    InvestBudgetStatus,
    MonthLine,
)
from hausbuch.services.health import rule_version

C = AllocationCategory
ZERO = Decimal("0.00")
PINNED_RULE_VERSION = "72a6f774aa64cc887b733142ac25780d0730b35288db418b1eaecaa55df9675c"


def _household(
    month: str = "2026-11",
    *,
    private_income: str = "8700.00",
    private_spending: str = "4200.00",
    one_off_spending: str = "0.00",
    rental_result: str = "400.00",
    principal: str = "0.00",
) -> HouseholdMonth:
    pi = Decimal(private_income)
    ps = Decimal(private_spending)
    oo = Decimal(one_off_spending)
    reg = ps - oo
    rr = Decimal(rental_result)
    pr = Decimal(principal)
    rc = rr - pr
    inc = pi + rr
    rate = ((inc - ps) / inc).quantize(Decimal("0.0001")) if inc > 0 else None
    return HouseholdMonth(
        month=month,
        private_income=pi,
        private_spending=ps,
        one_off_spending=oo,
        regular_spending=reg,
        rental_result=rr,
        rental_cash=rc,
        income=inc,
        spending=ps,
        saved=inc - ps,
        principal=pr,
        invested_property=ZERO,
        invested=ZERO,
        free_cash=pi - reg + rc,
        savings_rate=rate,
    )


def _lines(
    *,
    salary: str = "8200.00",
    kindergeld: str = "250.00",
    tax_refund: str = "250.00",
    extra_salary: str = "0.00",
) -> list[MonthLine]:
    out = [MonthLine(allocation_id=uuid4(), category=C.HH_SALARY, amount=Decimal(salary))]
    if Decimal(extra_salary) != 0:
        out.append(
            MonthLine(allocation_id=uuid4(), category=C.HH_SALARY, amount=Decimal(extra_salary))
        )
    if Decimal(kindergeld) != 0:
        out.append(
            MonthLine(
                allocation_id=uuid4(), category=C.HH_CHILD_BENEFIT, amount=Decimal(kindergeld)
            )
        )
    if Decimal(tax_refund) != 0:
        out.append(
            MonthLine(allocation_id=uuid4(), category=C.HH_TAX_REFUND, amount=Decimal(tax_refund))
        )
    return out


def _closed_ok(month: str = "2026-11") -> ClosedMonth:
    return ClosedMonth(month=month, closed=True)


def _todo(code: HealthTodoCode, action: str = "Öffnen") -> HealthTodo:
    return HealthTodo(code=code, text="fehlt", action=action, href="/inbox")


def test_rule_version_unchanged() -> None:
    rule_version.cache_clear()
    assert rule_version() == PINNED_RULE_VERSION


def test_salaries_only_excludes_kindergeld_refunds_and_rental_profit() -> None:
    depot_id = uuid4()
    crypto_id = uuid4()
    joint_id = uuid4()
    tagesgeld_id = uuid4()
    reserve_depot_id = uuid4()
    card_id = uuid4()

    got = compute_invest_budget(
        basis_month="2026-11",
        current_month="2026-12",
        basis_household=_household(rental_result="600.00"),
        basis_private_lines=_lines(salary="8200.00", kindergeld="250.00", tax_refund="250.00"),
        basis_closed=_closed_ok(),
        uncovered_card_ids=set(),
        card_candidates=[],
        card_spending_in_basis={},
        open_transfers_are_settled_cards_only=True,
        buffer_percent=Decimal("10.0"),
        current_moves=[
            InvestmentLine(
                booked_on=date(2026, 12, 3),
                amount=Decimal("-1500.00"),
                label="Trade Republic",
                account_id=depot_id,
                account_kind=AccountKind.DEPOT,
            ),
            InvestmentLine(
                booked_on=date(2026, 12, 5),
                amount=Decimal("-400.00"),
                label="Kraken",
                account_id=crypto_id,
                account_kind=AccountKind.EXCHANGE,
            ),
            InvestmentLine(
                booked_on=date(2026, 12, 6),
                amount=Decimal("-100.00"),
                label="Hardware Wallet",
                account_id=uuid4(),
                account_kind=AccountKind.WALLET,
            ),
            # Strictly excluded transfers / categories / wrong months:
            InvestmentLine(
                booked_on=date(2026, 12, 4),
                amount=Decimal("-1000.00"),
                label="Gemeinschaftskonto",
                account_id=joint_id,
                account_kind=AccountKind.BANK_CURRENT,
            ),
            InvestmentLine(
                booked_on=date(2026, 12, 4),
                amount=Decimal("-750.00"),
                label="Tagesgeld",
                account_id=tagesgeld_id,
                account_kind=AccountKind.BANK_SAVINGS,
            ),
            InvestmentLine(
                booked_on=date(2026, 12, 4),
                amount=Decimal("-500.00"),
                label="Reserve Depot",
                account_id=reserve_depot_id,
                account_kind=AccountKind.DEPOT,
            ),
            InvestmentLine(
                booked_on=date(2026, 12, 4),
                amount=Decimal("-850.00"),
                label="Barclays",
                account_id=card_id,
                account_kind=AccountKind.CREDIT_CARD,
            ),
            InvestmentLine(
                booked_on=date(2026, 12, 7),
                amount=Decimal("-300.00"),
                label="Sparen extern",
                category=C.HH_INVESTMENT_SAVINGS,
            ),
            InvestmentLine(
                booked_on=date(2026, 11, 28),
                amount=Decimal("-999.00"),
                label="Vormonat",
                account_id=depot_id,
                account_kind=AccountKind.DEPOT,
            ),
            # Payout (+) must not reduce or enter move list
            InvestmentLine(
                booked_on=date(2026, 12, 8),
                amount=Decimal("200.00"),
                label="Rückzahlung",
                account_id=depot_id,
                account_kind=AccountKind.DEPOT,
            ),
        ],
        reserve_accounts={reserve_depot_id},
    )

    assert got.status is InvestBudgetStatus.READY
    assert got.salaries == Decimal("8200.00")
    assert got.spending_other == Decimal("4200.00")
    assert got.rental_shortfall == Decimal("0.00")  # rental profit ignored
    assert got.surplus == Decimal("4000.00")
    assert got.buffer_amount == Decimal("400.00")
    assert got.investable == Decimal("3600.00")
    assert got.invested_depot == Decimal("1500.00")
    assert got.invested_crypto == Decimal("500.00")
    assert got.invested_other == Decimal("0.00")
    assert got.invested_total == Decimal("2000.00")
    assert got.remaining == Decimal("1600.00")
    assert got.over_budget == Decimal("0.00")
    assert len(got.invested_items) == 3


def test_wage_replacement_counts_with_salaries_in_invest_budget() -> None:
    """Salary-replacement benefits (Elterngeld, Mutterschaftsgeld, Krankengeld) replace pay and
    count in `basis_salaries`, while Kindergeld and tax refunds remain excluded."""
    lines = [
        *_lines(salary="5343.73", kindergeld="259.00", tax_refund="100.00"),
        MonthLine(
            allocation_id=uuid4(),
            category=C.HH_WAGE_REPLACEMENT,
            amount=Decimal("1335.48"),
        ),
    ]
    got = compute_invest_budget(
        basis_month="2026-12",
        current_month="2027-01",
        basis_household=_household(
            month="2026-12",
            private_income="7038.21",
            private_spending="3729.29",
            rental_result="109.14",
            principal="340.34",
        ),
        basis_private_lines=lines,
        basis_closed=_closed_ok("2026-12"),
        uncovered_card_ids=set(),
        card_candidates=[],
        card_spending_in_basis={},
        open_transfers_are_settled_cards_only=True,
        buffer_percent=Decimal("15"),
        current_moves=[],
        reserve_accounts=set(),
    )

    assert got.salaries == Decimal("6679.21")
    assert got.rental_shortfall == Decimal("231.20")
    assert got.surplus == Decimal("2718.72")
    assert got.buffer_amount == Decimal("407.81")
    assert got.investable == Decimal("2310.91")
    assert got.remaining == Decimal("2310.91")


def test_wage_replacement_repayment_reduces_basis_salaries() -> None:
    lines = [
        MonthLine(allocation_id=uuid4(), category=C.HH_SALARY, amount=Decimal("4000.00")),
        MonthLine(
            allocation_id=uuid4(),
            category=C.HH_WAGE_REPLACEMENT,
            amount=Decimal("1200.00"),
        ),
        MonthLine(
            allocation_id=uuid4(),
            category=C.HH_WAGE_REPLACEMENT,
            amount=Decimal("-200.00"),
        ),
    ]
    got = compute_invest_budget(
        basis_month="2026-12",
        current_month="2027-01",
        basis_household=_household(month="2026-12", private_spending="3000.00"),
        basis_private_lines=lines,
        basis_closed=_closed_ok("2026-12"),
        uncovered_card_ids=set(),
        card_candidates=[],
        card_spending_in_basis={},
        open_transfers_are_settled_cards_only=True,
        buffer_percent=Decimal("10"),
        current_moves=[],
        reserve_accounts=set(),
    )
    assert got.salaries == Decimal("5000.00")


def test_rental_shortfall_reduces_surplus_and_buffer_is_zero_when_negative() -> None:
    got = compute_invest_budget(
        basis_month="2026-11",
        current_month="2026-12",
        basis_household=_household(
            private_income="3000.00",
            private_spending="2800.00",
            rental_result="-100.00",
            principal="400.00",
        ),
        basis_private_lines=_lines(salary="3000.00", kindergeld="0.00", tax_refund="0.00"),
        basis_closed=_closed_ok(),
        uncovered_card_ids=set(),
        card_candidates=[],
        card_spending_in_basis={},
        open_transfers_are_settled_cards_only=True,
        buffer_percent=Decimal("10.0"),
        current_moves=[],
        reserve_accounts=set(),
    )

    assert got.rental_shortfall == Decimal("500.00")
    assert got.surplus == Decimal("-300.00")
    assert got.buffer_amount == Decimal("0.00")
    assert got.investable == Decimal("0.00")


def test_card_settlement_timing_and_zero_double_counting_cases() -> None:
    card_id = uuid4()
    open_card_closed = ClosedMonth(
        month="2026-11",
        closed=False,
        reasons=[
            ClosedReason(code=ClosedReasonCode.ACCOUNT_NOT_COVERED, account_id=card_id),
            ClosedReason(code=ClosedReasonCode.TRANSFER_OPEN, count=1),
        ],
        todos=[
            _todo(HealthTodoCode.ACCOUNT_NOT_COVERED, "Abrechnung hochladen"),
            _todo(HealthTodoCode.TRANSFER_OPEN, "Gegenbuchung"),
        ],
    )

    # Case 1: Early M internal_transfer_out / hh_credit_card, no prior card lines in M-1
    s1 = compute_invest_budget(
        basis_month="2026-11",
        current_month="2026-12",
        basis_household=_household(private_spending="3350.00"),
        basis_private_lines=_lines(salary="8200.00", kindergeld="0.00", tax_refund="0.00"),
        basis_closed=open_card_closed,
        uncovered_card_ids={card_id},
        card_candidates=[
            CardSettlementCandidate(
                account_id=card_id,
                account_label="Barclays Visa",
                booked_on=date(2026, 12, 2),
                payment_amount=Decimal("850.00"),
                already_in_spending=False,
                upload_href=f"/accounts/{card_id}?tab=kontoauszuege",
            )
        ],
        card_spending_in_basis={},
        open_transfers_are_settled_cards_only=True,
        buffer_percent=Decimal("10.0"),
        current_moves=[],
        reserve_accounts=set(),
    )
    assert s1.status is InvestBudgetStatus.CARD_SETTLED
    assert s1.card_settlements[0].added_spending == Decimal("850.00")
    assert s1.surplus == Decimal("4000.00")
    assert s1.investable == Decimal("3600.00")
    assert s1.missing_todos == []

    # Case 2: Card payoff already booked as hh_credit_card in M-1 -> added_spending = 0.00
    s2 = compute_invest_budget(
        basis_month="2026-11",
        current_month="2026-12",
        basis_household=_household(private_spending="4200.00"),
        basis_private_lines=_lines(salary="8200.00", kindergeld="0.00", tax_refund="0.00"),
        basis_closed=open_card_closed,
        uncovered_card_ids={card_id},
        card_candidates=[
            CardSettlementCandidate(
                account_id=card_id,
                account_label="Barclays Visa",
                booked_on=date(2026, 11, 29),
                payment_amount=Decimal("850.00"),
                already_in_spending=True,
                upload_href=f"/accounts/{card_id}?tab=kontoauszuege",
            )
        ],
        card_spending_in_basis={},
        open_transfers_are_settled_cards_only=True,
        buffer_percent=Decimal("10.0"),
        current_moves=[],
        reserve_accounts=set(),
    )
    assert s2.status is InvestBudgetStatus.CARD_SETTLED
    assert s2.card_settlements[0].added_spending == Decimal("0.00")
    assert s2.surplus == Decimal("4000.00")

    # Case 3: Partial card statement (300 EUR already in M-1 private_spending) + 850 EUR payoff in M
    s3 = compute_invest_budget(
        basis_month="2026-11",
        current_month="2026-12",
        basis_household=_household(private_spending="3650.00"),  # includes 300 card lines
        basis_private_lines=_lines(salary="8200.00", kindergeld="0.00", tax_refund="0.00"),
        basis_closed=open_card_closed,
        uncovered_card_ids={card_id},
        card_candidates=[
            CardSettlementCandidate(
                account_id=card_id,
                account_label="Barclays Visa",
                booked_on=date(2026, 12, 2),
                payment_amount=Decimal("850.00"),
                already_in_spending=False,
                upload_href=f"/accounts/{card_id}?tab=kontoauszuege",
            )
        ],
        card_spending_in_basis={card_id: Decimal("300.00")},
        open_transfers_are_settled_cards_only=True,
        buffer_percent=Decimal("10.0"),
        current_moves=[],
        reserve_accounts=set(),
    )
    assert s3.card_settlements[0].added_spending == Decimal("550.00")
    assert s3.surplus == Decimal("4000.00")


def test_preliminary_keeps_blocking_todos_and_excludes_settled_card() -> None:
    card_id = uuid4()
    other_card_id = uuid4()
    mixed_closed = ClosedMonth(
        month="2026-11",
        closed=False,
        reasons=[
            ClosedReason(code=ClosedReasonCode.ACCOUNT_NOT_COVERED, account_id=card_id),
            ClosedReason(code=ClosedReasonCode.ACCOUNT_NOT_COVERED, account_id=other_card_id),
            ClosedReason(code=ClosedReasonCode.LINES_WAITING, count=2),
        ],
        todos=[
            _todo(HealthTodoCode.ACCOUNT_NOT_COVERED, "Card 1"),
            _todo(HealthTodoCode.ACCOUNT_NOT_COVERED, "Card 2"),
            _todo(HealthTodoCode.LINES_WAITING, "Zu prüfen öffnen"),
        ],
    )
    got = compute_invest_budget(
        basis_month="2026-11",
        current_month="2026-12",
        basis_household=_household(),
        basis_private_lines=_lines(salary="8200.00", kindergeld="0.00", tax_refund="0.00"),
        basis_closed=mixed_closed,
        uncovered_card_ids={card_id, other_card_id},
        card_candidates=[
            CardSettlementCandidate(
                account_id=card_id,
                account_label="Barclays Visa",
                booked_on=date(2026, 12, 2),
                payment_amount=Decimal("500.00"),
                already_in_spending=False,
                upload_href=f"/accounts/{card_id}?tab=kontoauszuege",
            )
        ],
        card_spending_in_basis={},
        open_transfers_are_settled_cards_only=True,
        buffer_percent=Decimal("10.0"),
        current_moves=[
            InvestmentLine(
                booked_on=date(2026, 12, 5),
                amount=Decimal("-3800.00"),
                label="Private Equity",
                category=C.HH_INVESTMENT,
            )
        ],
        reserve_accounts=set(),
    )
    assert got.status is InvestBudgetStatus.PRELIMINARY
    assert [t.action for t in got.missing_todos] == ["Card 2", "Zu prüfen öffnen"]
    assert got.invested_other == Decimal("3800.00")
    assert got.remaining == Decimal("0.00")
    assert got.over_budget == Decimal("650.00")


def test_non_settled_open_transfer_blocks_card_settled() -> None:
    card_id = uuid4()
    open_closed = ClosedMonth(
        month="2026-11",
        closed=False,
        reasons=[
            ClosedReason(code=ClosedReasonCode.ACCOUNT_NOT_COVERED, account_id=card_id),
            ClosedReason(code=ClosedReasonCode.TRANSFER_OPEN, count=2),
        ],
        todos=[
            _todo(HealthTodoCode.ACCOUNT_NOT_COVERED, "Card 1"),
            _todo(HealthTodoCode.TRANSFER_OPEN, "Gegenbuchung"),
        ],
    )
    got = compute_invest_budget(
        basis_month="2026-11",
        current_month="2026-12",
        basis_household=_household(),
        basis_private_lines=_lines(salary="8200.00", kindergeld="0.00", tax_refund="0.00"),
        basis_closed=open_closed,
        uncovered_card_ids={card_id},
        card_candidates=[
            CardSettlementCandidate(
                account_id=card_id,
                account_label="Barclays Visa",
                booked_on=date(2026, 11, 29),
                payment_amount=Decimal("500.00"),
                already_in_spending=False,
                upload_href=f"/accounts/{card_id}?tab=kontoauszuege",
            )
        ],
        card_spending_in_basis={},
        open_transfers_are_settled_cards_only=False,
        buffer_percent=Decimal("10.0"),
        current_moves=[],
        reserve_accounts=set(),
    )
    assert got.status is InvestBudgetStatus.PRELIMINARY
    assert [t.code for t in got.missing_todos] == [HealthTodoCode.TRANSFER_OPEN]


def test_goal_month_progress_direct_vs_via_checking_no_double_counting() -> None:
    # Direct 1.000 EUR from Tagesgeld + 700 EUR from checking -> reserve slice done, depot partial
    direct = compute_goal_month_progress(
        month="2026-12",
        depot_target=Decimal("1125.00"),
        crypto_target=Decimal("375.00"),
        total_target=Decimal("1500.00"),
        non_reserve_buys_depot=Decimal("700.00"),
        non_reserve_buys_crypto=ZERO,
        direct_savings_reserve_depot=Decimal("1000.00"),
        direct_savings_reserve_crypto=ZERO,
        reserve_slice_target=Decimal("1000.00"),
        reserve_above_total=Decimal("12000.00"),
        reserve_spread_months=12,
        reserve_current=Decimal("28000.00"),
        reserve_target=Decimal("16000.00"),
        wants_spent=Decimal("420.00"),
        wants_budget=Decimal("850.00"),
    )
    assert direct.depot_invested == Decimal("700.00")
    assert direct.depot_remaining == Decimal("425.00")
    assert direct.depot_done is False
    assert direct.crypto_invested == ZERO
    assert direct.crypto_remaining == Decimal("375.00")
    assert direct.reserve_slice_invested == Decimal("1000.00")
    assert direct.reserve_slice_remaining == ZERO
    assert direct.reserve_slice_done is True
    assert direct.reserve_missing == ZERO
    assert direct.reserve_done is True
    assert direct.wants_over == ZERO
    assert direct.wants_done is True
    assert (direct.done_count, direct.total_count) == (3, 5)

    # Routed via checking (2.500 EUR invested from checking against 1.500 regular target)
    via_checking = compute_goal_month_progress(
        month="2026-12",
        depot_target=Decimal("1125.00"),
        crypto_target=Decimal("375.00"),
        total_target=Decimal("1500.00"),
        non_reserve_buys_depot=Decimal("2125.00"),
        non_reserve_buys_crypto=Decimal("375.00"),
        direct_savings_reserve_depot=ZERO,
        direct_savings_reserve_crypto=ZERO,
        reserve_slice_target=Decimal("1000.00"),
        reserve_above_total=Decimal("12000.00"),
        reserve_spread_months=12,
        reserve_current=Decimal("28000.00"),
        reserve_target=Decimal("16000.00"),
        wants_spent=Decimal("900.00"),
        wants_budget=Decimal("850.00"),
    )
    assert via_checking.depot_done is True
    assert via_checking.crypto_done is True
    assert via_checking.reserve_slice_invested == Decimal("1000.00")
    assert via_checking.reserve_slice_done is True
    assert via_checking.wants_over == Decimal("50.00")
    assert via_checking.wants_done is False
    assert (via_checking.done_count, via_checking.total_count) == (4, 5)


def test_english_read_texts_swaps_category_move_label() -> None:
    from hausbuch import i18n
    from hausbuch.schemas.health import InvestBudgetMove
    from hausbuch.services import todo_texts

    cat_move = InvestBudgetMove(
        category=C.HH_INVESTMENT,
        label="Sonstige Geldanlage",
        booked_on=date(2026, 12, 5),
        asset_class="other",
        amount=Decimal("250.00"),
    )
    payee_move = InvestBudgetMove(
        category=C.HH_INVESTMENT,
        label="Fidelity",
        booked_on=date(2026, 12, 6),
        asset_class="other",
        amount=Decimal("250.00"),
    )
    with i18n.use(i18n.EN):
        assert todo_texts.english(cat_move).label == "Other investments"
        assert todo_texts.english(payee_move).label == "Fidelity"


def test_uncovered_empty_with_transfer_open_stays_preliminary() -> None:
    transfer_open_only = ClosedMonth(
        month="2026-11",
        closed=False,
        reasons=[ClosedReason(code=ClosedReasonCode.TRANSFER_OPEN, count=1)],
        todos=[_todo(HealthTodoCode.TRANSFER_OPEN, "Gegenbuchung zuordnen")],
    )
    got = compute_invest_budget(
        basis_month="2026-11",
        current_month="2026-12",
        basis_household=_household(),
        basis_private_lines=_lines(salary="8200.00", kindergeld="0.00", tax_refund="0.00"),
        basis_closed=transfer_open_only,
        uncovered_card_ids=set(),
        card_candidates=[],
        card_spending_in_basis={},
        open_transfers_are_settled_cards_only=False,
        buffer_percent=Decimal("10.0"),
        current_moves=[],
        reserve_accounts=set(),
    )
    assert got.status is InvestBudgetStatus.PRELIMINARY
    assert [t.code for t in got.missing_todos] == [HealthTodoCode.TRANSFER_OPEN]


def test_split_settlement_subtracts_only_already_booked_split() -> None:
    card_id = uuid4()
    open_card_closed = ClosedMonth(
        month="2026-11",
        closed=False,
        reasons=[ClosedReason(code=ClosedReasonCode.ACCOUNT_NOT_COVERED, account_id=card_id)],
        todos=[_todo(HealthTodoCode.ACCOUNT_NOT_COVERED, "Abrechnung hochladen")],
    )
    got = compute_invest_budget(
        basis_month="2026-11",
        current_month="2026-12",
        basis_household=_household(private_spending="3400.00"),  # includes 50 hh_credit_card
        basis_private_lines=_lines(salary="8200.00", kindergeld="0.00", tax_refund="0.00"),
        basis_closed=open_card_closed,
        uncovered_card_ids={card_id},
        card_candidates=[
            CardSettlementCandidate(
                account_id=card_id,
                account_label="Barclays Visa",
                booked_on=date(2026, 11, 29),
                payment_amount=Decimal("850.00"),
                already_in_spending=False,
                upload_href=f"/accounts/{card_id}?tab=kontoauszuege",
                already_booked_amount=Decimal("50.00"),
            )
        ],
        card_spending_in_basis={},
        open_transfers_are_settled_cards_only=True,
        buffer_percent=Decimal("10.0"),
        current_moves=[],
        reserve_accounts=set(),
    )
    assert got.status is InvestBudgetStatus.CARD_SETTLED
    assert len(got.card_settlements) == 1
    assert got.card_settlements[0].already_in_spending is False
    assert got.card_settlements[0].added_spending == Decimal("800.00")
    assert got.surplus == Decimal("4000.00")  # 8200 - 3400 - 800 - 0
    assert got.investable == Decimal("3600.00")
