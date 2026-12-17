"""Pure rule unit tests for Build 2: Bundesbank CSV, 16 states, affordability, rental & refi."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from hausbuch.rules.loan_schedule import build_schedule
from hausbuch.rules.mortgage_rates import (
    BUNDESBANK_SERIES,
    load_fallback_rates,
    parse_bundesbank_csv,
)
from hausbuch.rules.property_affordability import (
    compute_home_affordability,
    compute_loan_refinancing,
    compute_rental_property,
    load_property_cost_rules,
)
from hausbuch.schemas.enums import StateCode
from hausbuch.schemas.loan import LoanTerms
from hausbuch.services.health import rule_version

PINNED_RULE_VERSION = "72a6f774aa64cc887b733142ac25780d0730b35288db418b1eaecaa55df9675c"


def test_rule_version_is_untouched() -> None:
    rule_version.cache_clear()
    assert rule_version() == PINNED_RULE_VERSION


def test_parse_bundesbank_csv_bom_commas_provisional_and_skips() -> None:
    csv_text = (
        "\ufeff"
        ";BBIM1.M.DE.B.A2C.O.R.A.2250.EUR.N;\n"
        "Zeitraum;Effektivzinssatz;Status\n"
        "Stand vom;02.12.2026 11:51:29 Uhr;\n"
        "\n"
        "2026-07;.;\n"
        "2026-08;3,81;\n"
        "2026-09;3,91;\n"
        "2026-10;4,03;Vorläufiger Wert\n"
        "Quelle;Deutsche Bundesbank;\n"
    )
    parsed = parse_bundesbank_csv(csv_text, "5_10y")
    assert parsed.series_key == "5_10y"
    assert parsed.bundesbank_key == BUNDESBANK_SERIES["5_10y"].bundesbank_key
    assert parsed.source_updated_at == "02.12.2026 11:51:29 Uhr"
    assert [(p.period, p.rate, p.provisional) for p in parsed.points] == [
        ("2026-08", Decimal("0.038100"), False),
        ("2026-09", Decimal("0.039100"), False),
        ("2026-10", Decimal("0.040300"), True),
    ]


def test_parse_bundesbank_csv_rejects_malformed_and_empty() -> None:
    with pytest.raises(ValueError):
        parse_bundesbank_csv("unknown;header\n;.;\n", "5_10y")
    with pytest.raises(ValueError):
        parse_bundesbank_csv("2026-09;not-a-number;\n", "5_10y")
    with pytest.raises(ValueError):
        parse_bundesbank_csv("2026-09;-1,00;\n", "5_10y")
    with pytest.raises(ValueError):
        parse_bundesbank_csv("2026-09;3,50;\n", "invalid_key")
    with pytest.raises(ValueError, match="malformed mortgage rate CSV"):
        parse_bundesbank_csv("2026-09;3,50;\x00\n", "5_10y")
    with pytest.raises(ValueError, match="malformed mortgage rate CSV"):
        parse_bundesbank_csv("a" * 200_000, "5_10y")


def test_load_fallback_rates_has_all_three_series_with_24_points() -> None:
    bundle = load_fallback_rates()
    assert bundle.as_of == "2026-10"
    assert set(bundle.series) == {"1_5y", "5_10y", "over_10y"}
    for key, series in bundle.series.items():
        assert len(series.points) == 24, key
        assert series.points[0].period == "2024-11"
        assert series.points[-1].period == "2026-10"
        assert series.points[-1].provisional is True
    assert bundle.series["1_5y"].points[-1].rate == Decimal("0.043400")
    assert bundle.series["5_10y"].points[-1].rate == Decimal("0.040300")
    assert bundle.series["over_10y"].points[-1].rate == Decimal("0.043000")


def test_all_16_bundeslaender_transfer_tax_rates() -> None:
    rules = load_property_cost_rules(2026)
    expected = {
        StateCode.BY: Decimal("0.035000"),
        StateCode.BW: Decimal("0.050000"),
        StateCode.NI: Decimal("0.050000"),
        StateCode.RP: Decimal("0.050000"),
        StateCode.ST: Decimal("0.050000"),
        StateCode.TH: Decimal("0.050000"),
        StateCode.HB: Decimal("0.055000"),
        StateCode.HH: Decimal("0.055000"),
        StateCode.SN: Decimal("0.055000"),
        StateCode.BE: Decimal("0.060000"),
        StateCode.HE: Decimal("0.060000"),
        StateCode.MV: Decimal("0.060000"),
        StateCode.BB: Decimal("0.065000"),
        StateCode.NW: Decimal("0.065000"),
        StateCode.SL: Decimal("0.065000"),
        StateCode.SH: Decimal("0.065000"),
    }
    assert set(rules.states) == set(StateCode)
    for code, rate in expected.items():
        assert rules.states[code].transfer_tax_rate == rate


def test_home_affordability_math_and_bank_reference_flags() -> None:
    # Net income 6000 -> 35% cap = 2100. Free cash 1100 + rent 1000 = 2100 -> budget cap 2100.
    # Rate 4.03% + 2.00% = 6.03% -> max_loan = 2100 * 12 / 0.0603 = 417,910.45.
    # NW closing rate = 0.065 + 0.015 + 0.005 + 0.0357 = 0.1207.
    # Raw price = (120000 + 417910.45) / 1.1207 = 479,977.20 -> floored 479,000.00.
    res = compute_home_affordability(
        equity=Decimal("120000.00"),
        monthly_net_income=Decimal("6000.00"),
        monthly_free_cash=Decimal("1100.00"),
        current_rent=Decimal("1000.00"),
        state_code=StateCode.NW,
        interest_rate=Decimal("0.040300"),
        initial_repayment_rate=Decimal("0.020000"),
        include_broker=True,
        include_current_rent=True,
    )
    assert res.monthly_budget_cap == Decimal("2100.00")
    assert res.max_loan == Decimal("417910.45")
    assert res.purchase_price == Decimal("479000.00")
    assert res.transfer_tax_amount == Decimal("31135.00")
    assert res.notary_land_registry_amount == Decimal("9580.00")
    assert res.broker_amount == Decimal("17100.30")
    assert res.closing_costs == Decimal("57815.30")
    assert res.loan_amount == Decimal("416815.30")
    assert res.closing_costs_covered is True
    assert res.closing_costs_buffer == Decimal("62184.70")
    assert res.income_share_ok is True
    assert res.ltv == Decimal("0.870178")
    assert res.ltv_under_80 is False

    # Same household in Bayern without broker & higher equity achieves <= 80% LTV.
    res_by = compute_home_affordability(
        equity=Decimal("160000.00"),
        monthly_net_income=Decimal("6000.00"),
        monthly_free_cash=Decimal("1100.00"),
        current_rent=Decimal("1000.00"),
        state_code=StateCode.BY,
        interest_rate=Decimal("0.040300"),
        initial_repayment_rate=Decimal("0.020000"),
        include_broker=False,
        include_current_rent=True,
    )
    assert res_by.transfer_tax_rate == Decimal("0.035000")
    assert res_by.broker_amount == Decimal("0.00")
    assert res_by.closing_cost_rate == Decimal("0.055000")
    assert res_by.ltv_under_80 is True


def test_home_affordability_overrides_and_zero_income_edge_case() -> None:
    res = compute_home_affordability(
        equity=Decimal("10000.00"),
        monthly_net_income=Decimal("0.00"),
        monthly_free_cash=Decimal("0.00"),
        current_rent=Decimal("0.00"),
        state_code=StateCode.NW,
        interest_rate=Decimal("0.040000"),
        initial_repayment_rate=Decimal("0.020000"),
        purchase_price_override=Decimal("250000.00"),
        monthly_budget_override=Decimal("1500.00"),
    )
    assert res.purchase_price == Decimal("250000.00")
    assert res.monthly_budget_cap == Decimal("1500.00")
    assert res.loan_amount > Decimal("250000.00")
    assert res.ltv > Decimal("1.000000")
    assert res.closing_costs_covered is False
    assert res.closing_costs_buffer < Decimal("0.00")
    assert res.income_share is None
    assert res.income_share_ok is None


def test_rental_property_yield_and_cashflow() -> None:
    res = compute_rental_property(
        purchase_price=Decimal("300000.00"),
        monthly_cold_rent=Decimal("1150.00"),
        equity=Decimal("60000.00"),
        state_code=StateCode.NW,
        interest_rate=Decimal("0.040300"),
        initial_repayment_rate=Decimal("0.020000"),
        include_broker=True,
    )
    assert res.closing_costs == Decimal("36210.00")
    assert res.loan_amount == Decimal("276210.00")
    assert res.gross_yield == Decimal("0.046000")
    assert res.monthly_non_recoverable == Decimal("161.00")
    assert res.monthly_payment == Decimal("1387.96")
    assert res.monthly_cashflow_before_tax == Decimal("-398.96")
    assert res.closing_costs_covered is True
    assert res.closing_costs_buffer == Decimal("23790.00")


def test_loan_refinancing_and_sondertilgung_with_and_without_depot_rate() -> None:
    terms = LoanTerms(
        disbursed_on=date(2021, 6, 15),
        principal=Decimal("250000.00"),
        nominal_rate=Decimal("0.015000"),
        monthly_payment=Decimal("729.17"),  # ~2% initial repayment
        first_payment_on=date(2021, 7, 1),
        fixed_until=date(2031, 6, 30),
    )
    today = date(2026, 12, 17)
    res = compute_loan_refinancing(
        loan_terms=terms,
        property_label="ETW Köln",
        property_id=uuid4(),
        loan_id=uuid4(),
        lender="Sparkasse",
        today=today,
        market_rate=Decimal("0.040300"),
        extra_repayment=Decimal("10000.00"),
        depot_return_rate=Decimal("0.070"),
    )
    assert res.months_until_fixed_end == 54
    assert res.current_balance < Decimal("250000.00")
    assert res.remaining_at_fixed < res.current_balance
    assert res.new_monthly_payment > res.monthly_payment
    assert res.monthly_delta == res.new_monthly_payment - res.monthly_payment
    assert res.applied_extra == Decimal("10000.00")
    # Exact monthly simulation over 54 remaining months at 1.50% p.a. (rounded half-up to cents)
    assert res.interest_saved == Decimal("697.88")
    # 10000 * (1.07^(54/12) - 1) = 3558.98
    assert res.depot_growth_comparison == Decimal("3558.98")

    # Without depot assumption and with Sondertilgung exceeding balance:
    res_no_depot = compute_loan_refinancing(
        loan_terms=terms,
        property_label="ETW Köln",
        property_id=uuid4(),
        loan_id=uuid4(),
        lender="Sparkasse",
        today=date(2032, 1, 1),  # after fixed_until
        market_rate=Decimal("0.040300"),
        extra_repayment=Decimal("999999.00"),
        depot_return_rate=None,
    )
    assert res_no_depot.months_until_fixed_end == 0
    assert res_no_depot.applied_extra == res_no_depot.current_balance
    assert res_no_depot.interest_saved == Decimal("0.00")
    assert res_no_depot.depot_growth_comparison is None


def test_loan_refinancing_full_payoff_and_early_payoff_bound_interest_saved() -> None:
    # (a) applied_extra == current_balance with months_until_fixed_end > 0
    terms_std = LoanTerms(
        disbursed_on=date(2024, 1, 1),
        principal=Decimal("100000.00"),
        nominal_rate=Decimal("0.030000"),
        monthly_payment=Decimal("1200.00"),
        first_payment_on=date(2024, 2, 1),
        fixed_until=date(2028, 1, 31),
    )
    today = date(2026, 6, 15)
    scheduled_until_fixed = sum(
        (
            entry.interest
            for entry in build_schedule(terms_std).entries
            if today < entry.due_on <= date(2028, 1, 31)
        ),
        Decimal("0.00"),
    )
    res_full = compute_loan_refinancing(
        loan_terms=terms_std,
        property_label="ETW Mitte",
        property_id=uuid4(),
        loan_id=uuid4(),
        lender="DKB",
        today=today,
        market_rate=Decimal("0.040300"),
        extra_repayment=Decimal("500000.00"),
        depot_return_rate=None,
    )
    assert res_full.months_until_fixed_end == 19
    assert res_full.applied_extra == res_full.current_balance
    assert Decimal("0.00") < res_full.interest_saved <= scheduled_until_fixed
    assert res_full.interest_saved == scheduled_until_fixed

    # (b) Fast-amortizing loan paying off before fixed_until (~18 months left vs 79 months fixed)
    fast_terms = LoanTerms(
        disbursed_on=date(2024, 1, 1),
        principal=Decimal("50000.00"),
        nominal_rate=Decimal("0.040000"),
        monthly_payment=Decimal("1800.00"),
        first_payment_on=date(2024, 2, 1),
        fixed_until=date(2033, 1, 31),
    )
    fast_today = date(2025, 6, 15)
    fast_scheduled = sum(
        (
            entry.interest
            for entry in build_schedule(fast_terms).entries
            if fast_today < entry.due_on <= date(2033, 1, 31)
        ),
        Decimal("0.00"),
    )
    res_fast = compute_loan_refinancing(
        loan_terms=fast_terms,
        property_label="Garagenhof",
        property_id=uuid4(),
        loan_id=uuid4(),
        lender="ING",
        today=fast_today,
        market_rate=Decimal("0.040300"),
        extra_repayment=Decimal("15000.00"),
        depot_return_rate=None,
    )
    assert res_fast.months_until_fixed_end == 91
    assert res_fast.remaining_at_fixed == Decimal("0.00")
    assert Decimal("0.00") < res_fast.interest_saved <= fast_scheduled
