"""Unit tests for rules.budget.account_split (proportional per-account investment split)."""

from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from hausbuch.rules.budget.account_split import AccountSplitInput, compute_account_split
from hausbuch.schemas.enums import AccountKind
from hausbuch.schemas.health import AccountSplitTier

TODAY = date(2026, 12, 29)
ZERO = Decimal("0.00")


def _acct(
    label: str,
    balance: str,
    *,
    kind: AccountKind = AccountKind.BANK_CURRENT,
    min_buffer: str = "0.00",
    as_of: date | None = None,
    account_id: UUID | None = None,
) -> AccountSplitInput:
    return AccountSplitInput(
        account_id=account_id or uuid4(),
        label=label,
        kind=kind,
        balance=Decimal(balance),
        min_buffer=Decimal(min_buffer),
        as_of=as_of if as_of is not None else TODAY,
    )


def test_luis_real_scenario_proportional_split_and_reserve_protected():
    dkb = _acct("DKB Giro", "49502.15", min_buffer="1000.00")
    c24 = _acct("C24 Giro", "8743.91", min_buffer="1000.00")
    joint = _acct("Gemeinschaftskonto", "7704.49", min_buffer="2000.00")
    quirion = _acct("Quirion Cash Invest", "15504.65", kind=AccountKind.DEPOT)

    result = compute_account_split(
        today=TODAY,
        budget_investable=Decimal("6000.00"),
        budget_invested_total=Decimal("0.00"),
        budget_remaining=Decimal("6000.00"),
        budget_over=ZERO,
        reserve_slice_target=Decimal("4176.83"),
        reserve_slice_months=12,
        reserve_direct_invested=ZERO,
        reserve_target=Decimal("15225.72"),
        accounts=[dkb, c24, joint, quirion],
    )

    assert result.combined_remaining == Decimal("10176.83")
    assert result.target_amount == Decimal("10176.83")
    assert result.allocated_total == Decimal("10176.83")
    assert result.shortfall == ZERO
    assert result.tier2_pull_total == ZERO
    assert result.tier1_pull_total == Decimal("10176.83")

    by_label = {r.label: r for r in result.accounts}
    assert sum(r.pull for r in result.accounts) == Decimal("10176.83")
    assert (
        by_label["DKB Giro"].pull > by_label["C24 Giro"].pull > by_label["Gemeinschaftskonto"].pull
    )
    assert by_label["Quirion Cash Invest"].tier is AccountSplitTier.RESERVE
    assert by_label["Quirion Cash Invest"].pull == ZERO
    assert by_label["Quirion Cash Invest"].after_balance == Decimal("15504.65")
    for row in result.accounts:
        assert row.after_balance == row.balance - row.pull
        assert row.after_balance >= row.min_buffer
    assert result.reserve_total_after >= result.reserve_target


def test_exact_cent_rounding_across_thirds_and_primes():
    a = _acct("A", "100.00", account_id=UUID("00000000-0000-0000-0000-000000000001"))
    b = _acct("B", "100.00", account_id=UUID("00000000-0000-0000-0000-000000000002"))
    c = _acct("C", "100.00", account_id=UUID("00000000-0000-0000-0000-000000000003"))

    result = compute_account_split(
        today=TODAY,
        budget_investable=Decimal("100.00"),
        budget_invested_total=ZERO,
        budget_remaining=Decimal("100.00"),
        budget_over=ZERO,
        reserve_slice_target=None,
        reserve_slice_months=None,
        reserve_direct_invested=ZERO,
        reserve_target=ZERO,
        accounts=[a, b, c],
    )

    pulls = sorted((r.pull for r in result.accounts), reverse=True)
    assert pulls == [Decimal("33.34"), Decimal("33.33"), Decimal("33.33")]
    assert sum(pulls) == Decimal("100.00")

    # Prime ratios with 1-cent remainder distribution.
    p1 = _acct("P1", "7.00", account_id=UUID("00000000-0000-0000-0000-000000000001"))
    p2 = _acct("P2", "11.00", account_id=UUID("00000000-0000-0000-0000-000000000002"))
    p3 = _acct("P3", "13.00", account_id=UUID("00000000-0000-0000-0000-000000000003"))
    prime_res = compute_account_split(
        today=TODAY,
        budget_investable=Decimal("19.99"),
        budget_invested_total=ZERO,
        budget_remaining=Decimal("19.99"),
        budget_over=ZERO,
        reserve_slice_target=None,
        reserve_slice_months=None,
        reserve_direct_invested=ZERO,
        reserve_target=ZERO,
        accounts=[p1, p2, p3],
    )
    assert sum(r.pull for r in prime_res.accounts) == Decimal("19.99")


def test_account_at_or_below_buffer_gets_zero_and_others_absorb():
    below = _acct("Below", "800.00", min_buffer="1000.00")
    at_buf = _acct("Exact", "2000.00", min_buffer="2000.00")
    spare1 = _acct("Spare1", "4000.00", min_buffer="1000.00")  # available 3000
    spare2 = _acct("Spare2", "2000.00", min_buffer="1000.00")  # available 1000

    result = compute_account_split(
        today=TODAY,
        budget_investable=Decimal("2000.00"),
        budget_invested_total=ZERO,
        budget_remaining=Decimal("2000.00"),
        budget_over=ZERO,
        reserve_slice_target=None,
        reserve_slice_months=None,
        reserve_direct_invested=ZERO,
        reserve_target=ZERO,
        accounts=[below, at_buf, spare1, spare2],
    )

    by_label = {r.label: r for r in result.accounts}
    assert by_label["Below"].at_or_below_buffer is True
    assert by_label["Below"].pull == ZERO
    assert by_label["Exact"].at_or_below_buffer is True
    assert by_label["Exact"].pull == ZERO
    assert by_label["Spare1"].pull == Decimal("1500.00")
    assert by_label["Spare2"].pull == Decimal("500.00")
    assert by_label["Spare1"].share_percent == Decimal("75.0")
    assert by_label["Spare2"].share_percent == Decimal("25.0")


def test_water_filling_tier2_fallback_and_reserve_target_cap():
    checking = _acct("Checking", "3000.00", min_buffer="1000.00")  # available 2000
    savings = _acct("Savings", "12000.00", kind=AccountKind.BANK_SAVINGS, min_buffer="0.00")
    # total balance = 15000, reserve_target = 11000 => headroom = 4000
    # target = 6000 => Tier 1 takes 2000, Tier 2 takes 2000, shortfall = 2000
    result = compute_account_split(
        today=TODAY,
        budget_investable=Decimal("6000.00"),
        budget_invested_total=ZERO,
        budget_remaining=Decimal("6000.00"),
        budget_over=ZERO,
        reserve_slice_target=None,
        reserve_slice_months=None,
        reserve_direct_invested=ZERO,
        reserve_target=Decimal("11000.00"),
        accounts=[checking, savings],
    )

    by_label = {r.label: r for r in result.accounts}
    assert by_label["Checking"].pull == Decimal("2000.00")
    assert by_label["Checking"].after_balance == Decimal("1000.00")
    assert by_label["Savings"].pull == Decimal("2000.00")
    assert by_label["Savings"].after_balance == Decimal("10000.00")
    assert result.tier1_pull_total == Decimal("2000.00")
    assert result.tier2_pull_total == Decimal("2000.00")
    assert result.allocated_total == Decimal("4000.00")
    assert result.shortfall == Decimal("2000.00")
    assert result.reserve_total_after == Decimal("11000.00")


def test_reserve_target_caps_tier1_too():
    checking = _acct("Checking", "5000.00", min_buffer="0.00")
    result = compute_account_split(
        today=TODAY,
        budget_investable=Decimal("3000.00"),
        budget_invested_total=ZERO,
        budget_remaining=Decimal("3000.00"),
        budget_over=ZERO,
        reserve_slice_target=None,
        reserve_slice_months=None,
        reserve_direct_invested=ZERO,
        reserve_target=Decimal("4000.00"),
        accounts=[checking],
    )

    assert result.allocated_total == Decimal("1000.00")
    assert result.tier1_pull_total == Decimal("1000.00")
    assert result.shortfall == Decimal("2000.00")
    assert result.reserve_total_after == Decimal("4000.00")


def test_combination_math_zero_double_counting_and_custom_amount():
    checking = _acct("DKB", "20000.00")

    # Over-budget (500) + direct savings investment (300) reduce the 2000 reserve slice to 1200.
    result = compute_account_split(
        today=TODAY,
        budget_investable=Decimal("5000.00"),
        budget_invested_total=Decimal("5500.00"),
        budget_remaining=ZERO,
        budget_over=Decimal("500.00"),
        reserve_slice_target=Decimal("2000.00"),
        reserve_slice_months=12,
        reserve_direct_invested=Decimal("300.00"),
        reserve_target=Decimal("5000.00"),
        accounts=[checking],
    )
    assert result.reserve_slice_invested == Decimal("800.00")
    assert result.reserve_slice_remaining == Decimal("1200.00")
    assert result.combined_target == Decimal("7000.00")
    assert result.combined_invested == Decimal("5800.00")
    assert result.combined_remaining == Decimal("1200.00")
    assert result.target_amount == Decimal("1200.00")
    assert result.allocated_total == Decimal("1200.00")

    # Done state: 0.00 remaining
    done = compute_account_split(
        today=TODAY,
        budget_investable=Decimal("5000.00"),
        budget_invested_total=Decimal("5500.00"),
        budget_remaining=ZERO,
        budget_over=Decimal("500.00"),
        reserve_slice_target=Decimal("1000.00"),
        reserve_slice_months=12,
        reserve_direct_invested=Decimal("600.00"),
        reserve_target=Decimal("5000.00"),
        accounts=[checking],
    )
    assert done.reserve_slice_remaining == ZERO
    assert done.combined_remaining == ZERO
    assert done.allocated_total == ZERO
    assert done.accounts[0].share_percent == Decimal("0.0")

    # Custom total overrides combined_remaining (even in done state)
    custom = compute_account_split(
        today=TODAY,
        budget_investable=Decimal("5000.00"),
        budget_invested_total=Decimal("5500.00"),
        budget_remaining=ZERO,
        budget_over=Decimal("500.00"),
        reserve_slice_target=Decimal("1000.00"),
        reserve_slice_months=12,
        reserve_direct_invested=Decimal("600.00"),
        reserve_target=Decimal("5000.00"),
        accounts=[checking],
        custom_total=Decimal("1500.00"),
    )
    assert custom.combined_remaining == ZERO
    assert custom.custom_total == Decimal("1500.00")
    assert custom.target_amount == Decimal("1500.00")
    assert custom.allocated_total == Decimal("1500.00")


def test_stale_balance_flag_threshold_is_three_days():
    fresh = _acct("Fresh", "1000.00", as_of=TODAY - timedelta(days=3))
    stale = _acct("Stale", "1000.00", as_of=TODAY - timedelta(days=4))
    savings_stale = _acct(
        "Savings", "1000.00", kind=AccountKind.BANK_SAVINGS, as_of=TODAY - timedelta(days=5)
    )
    depot_old = _acct("Depot", "1000.00", kind=AccountKind.DEPOT, as_of=TODAY - timedelta(days=10))

    result = compute_account_split(
        today=TODAY,
        budget_investable=ZERO,
        budget_invested_total=ZERO,
        budget_remaining=ZERO,
        budget_over=ZERO,
        reserve_slice_target=None,
        reserve_slice_months=None,
        reserve_direct_invested=ZERO,
        reserve_target=ZERO,
        accounts=[fresh, stale, savings_stale, depot_old],
    )

    by_label = {r.label: r for r in result.accounts}
    assert by_label["Fresh"].days_old == 3
    assert by_label["Fresh"].stale is False
    assert by_label["Stale"].days_old == 4
    assert by_label["Stale"].stale is True
    assert by_label["Stale"].sync_href == f"/accounts/{stale.account_id}"
    assert by_label["Savings"].stale is True
    assert by_label["Depot"].stale is False


def test_counted_credit_card_debt_reduces_reserve_headroom():
    dkb = _acct("DKB", "15000.00", min_buffer="0.00")
    result = compute_account_split(
        today=TODAY,
        budget_investable=Decimal("3000.00"),
        budget_invested_total=ZERO,
        budget_remaining=Decimal("3000.00"),
        budget_over=ZERO,
        reserve_slice_target=None,
        reserve_slice_months=None,
        reserve_direct_invested=ZERO,
        reserve_target=Decimal("12000.00"),
        accounts=[dkb],
        reserve_card_balance=Decimal("-4000.00"),
    )

    assert result.reserve_card_balance == Decimal("-4000.00")
    assert result.reserve_total_before == Decimal("11000.00")
    assert result.reserve_headroom == ZERO
    assert result.allocated_total == ZERO
    assert result.shortfall == Decimal("3000.00")
    assert result.reserve_total_after == Decimal("11000.00")
    assert len(result.accounts) == 1
    assert result.accounts[0].pull == ZERO


def test_negative_checking_overdraft_and_empty_accounts():
    overdrawn = _acct("Overdrawn", "-500.00", min_buffer="1000.00")
    healthy = _acct("Healthy", "3000.00", min_buffer="500.00")
    res = compute_account_split(
        today=TODAY,
        budget_investable=Decimal("2000.00"),
        budget_invested_total=ZERO,
        budget_remaining=Decimal("2000.00"),
        budget_over=ZERO,
        reserve_slice_target=None,
        reserve_slice_months=None,
        reserve_direct_invested=ZERO,
        reserve_target=Decimal("1000.00"),
        accounts=[overdrawn, healthy],
    )
    by_label = {r.label: r for r in res.accounts}
    assert by_label["Overdrawn"].available == ZERO
    assert by_label["Overdrawn"].pull == ZERO
    assert by_label["Overdrawn"].at_or_below_buffer is True
    # Total balance = 2500, reserve target = 1000 => headroom = 1500
    assert res.reserve_total_before == Decimal("2500.00")
    assert res.reserve_headroom == Decimal("1500.00")
    assert by_label["Healthy"].pull == Decimal("1500.00")
    assert res.shortfall == Decimal("500.00")

    empty = compute_account_split(
        today=TODAY,
        budget_investable=Decimal("1000.00"),
        budget_invested_total=ZERO,
        budget_remaining=Decimal("1000.00"),
        budget_over=ZERO,
        reserve_slice_target=None,
        reserve_slice_months=None,
        reserve_direct_invested=ZERO,
        reserve_target=Decimal("500.00"),
        accounts=[],
        reserve_card_balance=Decimal("-200.00"),
    )
    assert empty.accounts == []
    assert empty.reserve_total_before == Decimal("-200.00")
    assert empty.reserve_headroom == ZERO
    assert empty.allocated_total == ZERO
    assert empty.shortfall == Decimal("1000.00")
