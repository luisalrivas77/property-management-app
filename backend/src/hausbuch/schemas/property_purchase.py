"""Schemas for Haushalt › Hauskauf (property affordability, mortgage rates, refinancing).

All Decimal fields serialize as JSON strings (`Money`, `NonNegativeMoney`, `Rate`,
`NonNegativeRatio`, `SignedRate`, `ReturnRate`) so OpenAPI publishes zero JSON numbers.
"""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated
from uuid import UUID

from pydantic import Field

from .common import (
    _STRING_ONLY,
    Money,
    NonNegativeMoney,
    Rate,
    ReturnRate,
    Schema,
    _string_schema,
)
from .enums import StateCode
from .health import YearMonth

# Non-negative ratio (LTV or gross yield) that may reach >= 1.0 if closing costs are financed
# or when a small/mid-typing purchase price yields a large gross yield ratio.
NonNegativeRatio = Annotated[
    Decimal, Field(ge=0, max_digits=16, decimal_places=6), _STRING_ONLY, _string_schema(6)
]

# Interactive purchase/rent/budget inputs capped at 100M EUR so derived ratios and totals stay
# within response Decimal bounds.
CappedNonNegativeMoney = Annotated[
    Decimal,
    Field(ge=0, le=Decimal("100000000.00"), max_digits=11, decimal_places=2),
    _STRING_ONLY,
    _string_schema(2),
]

# Signed rate change (e.g. month-over-month Bundesbank delta: "-0.000500" or "0.001200").
SignedRate = Annotated[
    Decimal,
    Field(gt=Decimal("-1"), lt=Decimal("1"), max_digits=7, decimal_places=6),
    _STRING_ONLY,
    _string_schema(6, signed=True),
]


class MortgageSeriesKey(StrEnum):
    ONE_TO_FIVE_YEARS = "1_5y"
    FIVE_TO_TEN_YEARS = "5_10y"
    OVER_TEN_YEARS = "over_10y"


class BundeslandOption(Schema):
    code: StateCode
    name: str
    transfer_tax_rate: Rate


class MortgageRatePoint(Schema):
    period: YearMonth
    rate: Rate
    provisional: bool = False


class MortgageRateSeriesView(Schema):
    series_key: MortgageSeriesKey
    bundesbank_key: str
    latest_period: YearMonth
    latest_rate: Rate
    previous_rate: Rate | None = None
    delta: SignedRate | None = None
    provisional: bool = False
    points: list[MortgageRatePoint]


class MortgageRatesBundle(Schema):
    source: str
    is_fallback: bool
    as_of: YearMonth
    source_updated_at: str | None = None
    fetched_at: datetime | None = None
    series: list[MortgageRateSeriesView]


class PurchaseHouseholdBaseline(Schema):
    liquid_equity: NonNegativeMoney
    reserve_target: NonNegativeMoney
    monthly_net_income: NonNegativeMoney
    monthly_free_cash: Money
    current_rent: NonNegativeMoney
    depot_return_assumption: ReturnRate | None = None
    has_enough_months: bool


class HomeAffordabilityResult(Schema):
    state_code: StateCode
    state_name: str
    transfer_tax_rate: Rate
    notary_rate: Rate
    land_registry_rate: Rate
    broker_rate: Rate
    closing_cost_rate: Rate
    include_broker: bool
    include_current_rent: bool
    interest_rate: Rate
    initial_repayment_rate: Rate
    equity: NonNegativeMoney
    monthly_budget_cap: NonNegativeMoney
    max_loan: NonNegativeMoney
    purchase_price: NonNegativeMoney
    transfer_tax_amount: NonNegativeMoney
    notary_land_registry_amount: NonNegativeMoney
    broker_amount: NonNegativeMoney
    closing_costs: NonNegativeMoney
    loan_amount: NonNegativeMoney
    ltv: NonNegativeRatio
    monthly_payment: NonNegativeMoney
    income_share: NonNegativeRatio | None = None
    closing_costs_buffer: Money
    income_share_ok: bool | None = None
    closing_costs_covered: bool
    ltv_under_80: bool


class RentalPropertyResult(Schema):
    state_code: StateCode
    state_name: str
    transfer_tax_rate: Rate
    notary_rate: Rate
    land_registry_rate: Rate
    broker_rate: Rate
    closing_cost_rate: Rate
    include_broker: bool
    interest_rate: Rate
    initial_repayment_rate: Rate
    non_recoverable_cost_rate: Rate
    purchase_price: NonNegativeMoney
    monthly_cold_rent: NonNegativeMoney
    equity: NonNegativeMoney
    transfer_tax_amount: NonNegativeMoney
    notary_land_registry_amount: NonNegativeMoney
    broker_amount: NonNegativeMoney
    closing_costs: NonNegativeMoney
    loan_amount: NonNegativeMoney
    ltv: NonNegativeRatio
    gross_yield: NonNegativeRatio
    monthly_payment: NonNegativeMoney
    monthly_non_recoverable: NonNegativeMoney
    monthly_cashflow_before_tax: Money
    closing_costs_covered: bool
    closing_costs_buffer: Money


class LoanRefinancingResult(Schema):
    loan_id: UUID
    property_id: UUID
    property_label: str
    lender: str
    principal: NonNegativeMoney
    current_balance: NonNegativeMoney
    nominal_rate: Rate
    monthly_payment: NonNegativeMoney
    fixed_until: date | None = None
    remaining_at_fixed: NonNegativeMoney
    months_until_fixed_end: int = Field(ge=0)
    market_rate: Rate
    repayment_rate: Rate
    new_monthly_payment: NonNegativeMoney
    monthly_delta: Money
    extra_repayment: NonNegativeMoney
    applied_extra: NonNegativeMoney
    interest_saved: NonNegativeMoney
    depot_return_rate: ReturnRate | None = None
    depot_growth_comparison: Money | None = None


class HouseholdPurchaseView(Schema):
    baseline: PurchaseHouseholdBaseline
    rates: MortgageRatesBundle
    states: list[BundeslandOption]
    default_state: StateCode
    selected_series: MortgageSeriesKey = MortgageSeriesKey.FIVE_TO_TEN_YEARS
    max_income_share: Rate
    preferred_ltv: Rate
    home: HomeAffordabilityResult
    rental: RentalPropertyResult
    refinancing: list[LoanRefinancingResult]


class HouseholdPurchaseSimulateRequest(Schema):
    state_code: StateCode = StateCode.NW
    selected_series: MortgageSeriesKey = MortgageSeriesKey.FIVE_TO_TEN_YEARS
    interest_rate: Rate | None = None
    initial_repayment_rate: Rate = Decimal("0.020000")
    include_broker: bool = True
    include_current_rent: bool = True
    equity_override: CappedNonNegativeMoney | None = None
    monthly_budget_override: CappedNonNegativeMoney | None = None
    home_purchase_price_override: CappedNonNegativeMoney | None = None
    rental_purchase_price: CappedNonNegativeMoney = Decimal("300000.00")
    rental_monthly_cold_rent: CappedNonNegativeMoney = Decimal("1150.00")
    rental_equity_override: CappedNonNegativeMoney | None = None
    extra_repayment: CappedNonNegativeMoney = Decimal("10000.00")
    refinancing_market_rate: Rate | None = None


class HouseholdPurchaseSimulateResponse(Schema):
    home: HomeAffordabilityResult
    rental: RentalPropertyResult
    refinancing: list[LoanRefinancingResult]
