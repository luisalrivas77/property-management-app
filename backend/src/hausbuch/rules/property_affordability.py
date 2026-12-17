"""Deterministic property affordability, rental cashflow, and refinancing/Sondertilgung rules.

All calculations use `Decimal` (Principle 1) and versioned YAML rule data (Principle 5).
Outputs pure facts, euros, and published bank reference bands — never buy/wait verdicts.
Sits outside `rules/health/` and `rules/plan/` so `services.health.rule_version()` stays unchanged.
"""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext
from functools import lru_cache
from pathlib import Path
from uuid import UUID

import yaml

from hausbuch.rules.loan_schedule import build_schedule, initial_repayment_rate
from hausbuch.schemas.enums import StateCode
from hausbuch.schemas.loan import LoanTerms

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
ZERO_RATE = Decimal("0.000000")
RATE_PLACES = Decimal("0.000001")
THOUSAND = Decimal("1000")
_TWELVE = Decimal("12")
_ONE = Decimal("1")
_MIN_REPAYMENT_RATE = Decimal("0.010000")
_FALLBACK_REPAYMENT_RATE = Decimal("0.020000")

_CONTEXT = Context(prec=50)
_RULES_DIR = Path(__file__).resolve().parent / "property_costs"


def _cent(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _rate(value: Decimal) -> Decimal:
    return value.quantize(RATE_PLACES, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class BundeslandRule:
    code: StateCode
    name: str
    transfer_tax_rate: Decimal


@dataclass(frozen=True)
class PropertyCostRuleSet:
    year: int
    source: str
    notary_rate: Decimal
    land_registry_rate: Decimal
    broker_rate: Decimal
    initial_repayment_rate: Decimal
    non_recoverable_cost_rate: Decimal
    default_state: StateCode
    max_income_share: Decimal
    preferred_ltv: Decimal
    states: dict[StateCode, BundeslandRule]


@dataclass(frozen=True)
class HomeAffordabilityResult:
    state_code: StateCode
    state_name: str
    transfer_tax_rate: Decimal
    notary_rate: Decimal
    land_registry_rate: Decimal
    broker_rate: Decimal
    closing_cost_rate: Decimal
    include_broker: bool
    include_current_rent: bool
    interest_rate: Decimal
    initial_repayment_rate: Decimal
    equity: Decimal
    monthly_budget_cap: Decimal
    max_loan: Decimal
    purchase_price: Decimal
    transfer_tax_amount: Decimal
    notary_land_registry_amount: Decimal
    broker_amount: Decimal
    closing_costs: Decimal
    loan_amount: Decimal
    ltv: Decimal
    monthly_payment: Decimal
    income_share: Decimal | None
    closing_costs_buffer: Decimal
    income_share_ok: bool | None
    closing_costs_covered: bool
    ltv_under_80: bool


@dataclass(frozen=True)
class RentalPropertyResult:
    state_code: StateCode
    state_name: str
    transfer_tax_rate: Decimal
    notary_rate: Decimal
    land_registry_rate: Decimal
    broker_rate: Decimal
    closing_cost_rate: Decimal
    include_broker: bool
    interest_rate: Decimal
    initial_repayment_rate: Decimal
    non_recoverable_cost_rate: Decimal
    purchase_price: Decimal
    monthly_cold_rent: Decimal
    equity: Decimal
    transfer_tax_amount: Decimal
    notary_land_registry_amount: Decimal
    broker_amount: Decimal
    closing_costs: Decimal
    loan_amount: Decimal
    ltv: Decimal
    gross_yield: Decimal
    monthly_payment: Decimal
    monthly_non_recoverable: Decimal
    monthly_cashflow_before_tax: Decimal
    closing_costs_covered: bool
    closing_costs_buffer: Decimal


@dataclass(frozen=True)
class LoanRefinancingResult:
    loan_id: UUID
    property_id: UUID
    property_label: str
    lender: str
    principal: Decimal
    current_balance: Decimal
    nominal_rate: Decimal
    monthly_payment: Decimal
    fixed_until: date | None
    remaining_at_fixed: Decimal
    months_until_fixed_end: int
    market_rate: Decimal
    repayment_rate: Decimal
    new_monthly_payment: Decimal
    monthly_delta: Decimal
    extra_repayment: Decimal
    applied_extra: Decimal
    interest_saved: Decimal
    depot_return_rate: Decimal | None
    depot_growth_comparison: Decimal | None


@lru_cache(maxsize=4)
def load_property_cost_rules(year: int = 2026) -> PropertyCostRuleSet:
    """Load and validate versioned property closing-cost and bank reference rules."""
    path = _RULES_DIR / f"{year}.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    defaults = data["defaults"]
    bank_ref = data["bank_reference"]
    states: dict[StateCode, BundeslandRule] = {}
    for raw_code, entry in data["states"].items():
        code = StateCode(str(raw_code))
        states[code] = BundeslandRule(
            code=code,
            name=str(entry["name"]),
            transfer_tax_rate=_rate(Decimal(str(entry["transfer_tax_rate"]))),
        )
    if set(states) != set(StateCode):
        missing = sorted(c.value for c in set(StateCode) - set(states))
        raise ValueError(f"property cost rules {year} missing states: {missing}")
    return PropertyCostRuleSet(
        year=int(data["year"]),
        source=str(data["source"]),
        notary_rate=_rate(Decimal(str(defaults["notary_rate"]))),
        land_registry_rate=_rate(Decimal(str(defaults["land_registry_rate"]))),
        broker_rate=_rate(Decimal(str(defaults["broker_rate"]))),
        initial_repayment_rate=_rate(Decimal(str(defaults["initial_repayment_rate"]))),
        non_recoverable_cost_rate=_rate(Decimal(str(defaults["non_recoverable_cost_rate"]))),
        default_state=StateCode(str(defaults["default_state"])),
        max_income_share=_rate(Decimal(str(bank_ref["max_income_share"]))),
        preferred_ltv=_rate(Decimal(str(bank_ref["preferred_ltv"]))),
        states=states,
    )


def compute_home_affordability(
    *,
    equity: Decimal,
    monthly_net_income: Decimal,
    monthly_free_cash: Decimal,
    current_rent: Decimal,
    state_code: StateCode,
    interest_rate: Decimal,
    initial_repayment_rate: Decimal,
    include_broker: bool = True,
    include_current_rent: bool = True,
    purchase_price_override: Decimal | None = None,
    monthly_budget_override: Decimal | None = None,
    rules: PropertyCostRuleSet | None = None,
) -> HomeAffordabilityResult:
    """Compute affordable home purchase price, closing costs, monthly payment, and bank bands."""
    rule_set = rules or load_property_cost_rules()
    state = rule_set.states[state_code]
    with localcontext(_CONTEXT):
        clean_equity = _cent(max(ZERO, equity))
        clean_income = _cent(max(ZERO, monthly_net_income))
        clean_rent = _cent(max(ZERO, current_rent))
        rate_interest = _rate(max(ZERO_RATE, interest_rate))
        rate_repay = _rate(max(ZERO_RATE, initial_repayment_rate))
        broker_rate = rule_set.broker_rate if include_broker else ZERO_RATE
        closing_cost_rate = _rate(
            state.transfer_tax_rate
            + rule_set.notary_rate
            + rule_set.land_registry_rate
            + broker_rate
        )

        if monthly_budget_override is not None:
            monthly_budget_cap = _cent(max(ZERO, monthly_budget_override))
        else:
            effective_free_cash = max(
                ZERO, monthly_free_cash + (clean_rent if include_current_rent else ZERO)
            )
            if clean_income > ZERO:
                monthly_budget_cap = _cent(
                    min(effective_free_cash, clean_income * rule_set.max_income_share)
                )
            else:
                monthly_budget_cap = _cent(effective_free_cash)

        annual_annuity_rate = rate_interest + rate_repay
        if annual_annuity_rate > ZERO_RATE:
            max_loan = _cent(monthly_budget_cap * _TWELVE / annual_annuity_rate)
        else:
            max_loan = ZERO

        if purchase_price_override is None:
            raw_price = (clean_equity + max_loan) / (_ONE + closing_cost_rate)
            floored = (raw_price // THOUSAND) * THOUSAND
            purchase_price = max(ZERO, floored).quantize(CENT, rounding=ROUND_HALF_UP)
        else:
            purchase_price = _cent(max(ZERO, purchase_price_override))

        transfer_tax_amount = _cent(purchase_price * state.transfer_tax_rate)
        notary_land_registry_amount = _cent(
            purchase_price * (rule_set.notary_rate + rule_set.land_registry_rate)
        )
        broker_amount = _cent(purchase_price * broker_rate)
        closing_costs = transfer_tax_amount + notary_land_registry_amount + broker_amount

        loan_amount = _cent(max(ZERO, purchase_price + closing_costs - clean_equity))
        ltv = _rate(loan_amount / purchase_price) if purchase_price > ZERO else ZERO_RATE
        monthly_payment = _cent(loan_amount * annual_annuity_rate / _TWELVE)
        income_share = _rate(monthly_payment / clean_income) if clean_income > ZERO else None
        closing_costs_buffer = _cent(clean_equity - closing_costs)

        return HomeAffordabilityResult(
            state_code=state.code,
            state_name=state.name,
            transfer_tax_rate=state.transfer_tax_rate,
            notary_rate=rule_set.notary_rate,
            land_registry_rate=rule_set.land_registry_rate,
            broker_rate=broker_rate,
            closing_cost_rate=closing_cost_rate,
            include_broker=include_broker,
            include_current_rent=include_current_rent,
            interest_rate=rate_interest,
            initial_repayment_rate=rate_repay,
            equity=clean_equity,
            monthly_budget_cap=monthly_budget_cap,
            max_loan=max_loan,
            purchase_price=purchase_price,
            transfer_tax_amount=transfer_tax_amount,
            notary_land_registry_amount=notary_land_registry_amount,
            broker_amount=broker_amount,
            closing_costs=closing_costs,
            loan_amount=loan_amount,
            ltv=ltv,
            monthly_payment=monthly_payment,
            income_share=income_share,
            closing_costs_buffer=closing_costs_buffer,
            income_share_ok=(
                None if income_share is None else (income_share <= rule_set.max_income_share)
            ),
            closing_costs_covered=clean_equity >= closing_costs,
            ltv_under_80=ltv <= rule_set.preferred_ltv,
        )


def compute_rental_property(
    *,
    purchase_price: Decimal,
    monthly_cold_rent: Decimal,
    equity: Decimal,
    state_code: StateCode,
    interest_rate: Decimal,
    initial_repayment_rate: Decimal,
    include_broker: bool = True,
    non_recoverable_cost_rate: Decimal | None = None,
    rules: PropertyCostRuleSet | None = None,
) -> RentalPropertyResult:
    """Compute rental property financing, gross yield, and monthly cashflow before tax."""
    rule_set = rules or load_property_cost_rules()
    state = rule_set.states[state_code]
    with localcontext(_CONTEXT):
        clean_price = _cent(max(ZERO, purchase_price))
        clean_rent = _cent(max(ZERO, monthly_cold_rent))
        clean_equity = _cent(max(ZERO, equity))
        rate_interest = _rate(max(ZERO_RATE, interest_rate))
        rate_repay = _rate(max(ZERO_RATE, initial_repayment_rate))
        broker_rate = rule_set.broker_rate if include_broker else ZERO_RATE
        non_rec_rate = _rate(
            max(
                ZERO_RATE,
                rule_set.non_recoverable_cost_rate
                if non_recoverable_cost_rate is None
                else non_recoverable_cost_rate,
            )
        )
        closing_cost_rate = _rate(
            state.transfer_tax_rate
            + rule_set.notary_rate
            + rule_set.land_registry_rate
            + broker_rate
        )

        transfer_tax_amount = _cent(clean_price * state.transfer_tax_rate)
        notary_land_registry_amount = _cent(
            clean_price * (rule_set.notary_rate + rule_set.land_registry_rate)
        )
        broker_amount = _cent(clean_price * broker_rate)
        closing_costs = transfer_tax_amount + notary_land_registry_amount + broker_amount

        loan_amount = _cent(max(ZERO, clean_price + closing_costs - clean_equity))
        ltv = _rate(loan_amount / clean_price) if clean_price > ZERO else ZERO_RATE
        gross_yield = (
            _rate((clean_rent * _TWELVE) / clean_price) if clean_price > ZERO else ZERO_RATE
        )
        annual_annuity_rate = rate_interest + rate_repay
        monthly_payment = _cent(loan_amount * annual_annuity_rate / _TWELVE)
        monthly_non_recoverable = _cent(clean_rent * non_rec_rate)
        monthly_cashflow_before_tax = _cent(clean_rent - monthly_payment - monthly_non_recoverable)
        closing_costs_buffer = _cent(clean_equity - closing_costs)

        return RentalPropertyResult(
            state_code=state.code,
            state_name=state.name,
            transfer_tax_rate=state.transfer_tax_rate,
            notary_rate=rule_set.notary_rate,
            land_registry_rate=rule_set.land_registry_rate,
            broker_rate=broker_rate,
            closing_cost_rate=closing_cost_rate,
            include_broker=include_broker,
            interest_rate=rate_interest,
            initial_repayment_rate=rate_repay,
            non_recoverable_cost_rate=non_rec_rate,
            purchase_price=clean_price,
            monthly_cold_rent=clean_rent,
            equity=clean_equity,
            transfer_tax_amount=transfer_tax_amount,
            notary_land_registry_amount=notary_land_registry_amount,
            broker_amount=broker_amount,
            closing_costs=closing_costs,
            loan_amount=loan_amount,
            ltv=ltv,
            gross_yield=gross_yield,
            monthly_payment=monthly_payment,
            monthly_non_recoverable=monthly_non_recoverable,
            monthly_cashflow_before_tax=monthly_cashflow_before_tax,
            closing_costs_covered=clean_equity >= closing_costs,
            closing_costs_buffer=closing_costs_buffer,
        )


def _simulate_interest_over_months(
    opening_balance: Decimal,
    monthly_payment: Decimal,
    nominal_rate: Decimal,
    months: int,
) -> Decimal:
    """Exact monthly interest simulation over `months`, stopping once the balance reaches zero."""
    bal = opening_balance
    total_interest = ZERO
    for _ in range(months):
        if bal <= ZERO:
            break
        interest = _cent(bal * nominal_rate / _TWELVE)
        total_interest += interest
        if bal + interest <= monthly_payment:
            bal = ZERO
            break
        bal = bal + interest - monthly_payment
    return _cent(total_interest)


def compute_loan_refinancing(
    loan_terms: LoanTerms,
    property_label: str,
    property_id: UUID,
    loan_id: UUID,
    lender: str,
    today: date,
    market_rate: Decimal,
    extra_repayment: Decimal,
    depot_return_rate: Decimal | None,
) -> LoanRefinancingResult:
    """Compute follow-up financing payment at market rate and Sondertilgung savings vs depot."""
    entries = build_schedule(loan_terms).entries
    orig_repay = initial_repayment_rate(loan_terms)
    with localcontext(_CONTEXT):
        current_balance = loan_terms.principal
        for entry in entries:
            if entry.due_on <= today:
                current_balance = entry.closing_balance
            else:
                break

        fixed_until = loan_terms.fixed_until
        if fixed_until is None or fixed_until <= today:
            remaining_at_fixed = current_balance
            months_until_fixed_end = 0
        else:
            remaining_at_fixed = loan_terms.principal
            for entry in entries:
                if entry.due_on <= fixed_until:
                    remaining_at_fixed = entry.closing_balance
                else:
                    break
            months_until_fixed_end = max(
                0, (fixed_until.year - today.year) * 12 + (fixed_until.month - today.month)
            )

        clean_market_rate = _rate(max(ZERO_RATE, market_rate))
        repayment_rate = max(
            _MIN_REPAYMENT_RATE,
            orig_repay if orig_repay is not None else _FALLBACK_REPAYMENT_RATE,
        )
        new_monthly_payment = _cent(
            remaining_at_fixed * (clean_market_rate + repayment_rate) / _TWELVE
        )
        monthly_delta = _cent(new_monthly_payment - loan_terms.monthly_payment)

        clean_extra = _cent(max(ZERO, extra_repayment))
        applied_extra = _cent(min(clean_extra, current_balance))

        if months_until_fixed_end > 0 and applied_extra > ZERO:
            baseline_interest = _simulate_interest_over_months(
                current_balance,
                loan_terms.monthly_payment,
                loan_terms.nominal_rate,
                months_until_fixed_end,
            )
            accelerated_interest = _simulate_interest_over_months(
                max(ZERO, _cent(current_balance - applied_extra)),
                loan_terms.monthly_payment,
                loan_terms.nominal_rate,
                months_until_fixed_end,
            )
            interest_saved = max(ZERO, _cent(baseline_interest - accelerated_interest))
            if depot_return_rate is not None and _ONE + depot_return_rate > Decimal("0"):
                years = Decimal(months_until_fixed_end) / _TWELVE
                depot_growth_comparison = _cent(
                    applied_extra * ((_ONE + depot_return_rate) ** years - _ONE)
                )
            else:
                depot_growth_comparison = None
        else:
            interest_saved = ZERO
            depot_growth_comparison = ZERO if depot_return_rate is not None else None

        return LoanRefinancingResult(
            loan_id=loan_id,
            property_id=property_id,
            property_label=property_label,
            lender=lender,
            principal=loan_terms.principal,
            current_balance=current_balance,
            nominal_rate=loan_terms.nominal_rate,
            monthly_payment=loan_terms.monthly_payment,
            fixed_until=fixed_until,
            remaining_at_fixed=remaining_at_fixed,
            months_until_fixed_end=months_until_fixed_end,
            market_rate=clean_market_rate,
            repayment_rate=repayment_rate,
            new_monthly_payment=new_monthly_payment,
            monthly_delta=monthly_delta,
            extra_repayment=clean_extra,
            applied_extra=applied_extra,
            interest_saved=interest_saved,
            depot_return_rate=depot_return_rate,
            depot_growth_comparison=depot_growth_comparison,
        )
