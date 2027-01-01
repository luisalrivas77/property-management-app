"""Running-month „Frei zum Anlegen“ budget and live Goal Plan progress (pure rules).

Kept outside `rules/health/` and `rules/plan/` intentionally so `services.health.rule_version()`
is unchanged: nothing here is stored in `health_snapshot`.
"""

from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from hausbuch.rules.investment_split import PURCHASE_KINDS
from hausbuch.rules.plan.surplus import buffer_of
from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.enums import AccountKind
from hausbuch.schemas.goal_details import GoalMonthProgress
from hausbuch.schemas.health import (
    CardSettlement,
    ClosedMonth,
    ClosedReasonCode,
    HealthTodo,
    HouseholdMonth,
    InvestBudget,
    InvestBudgetAssetClass,
    InvestBudgetMove,
    InvestBudgetStatus,
    MonthLine,
)

ZERO = Decimal("0.00")

_ASSET_CLASSES: dict[AccountKind, InvestBudgetAssetClass] = {
    kind: plan_class.value for kind, plan_class in PURCHASE_KINDS.items()
}

# Confirmed unlinked Geldanlage categories that count as real investments (`hh_investment_savings`
# = „Sparen & Tagesgeld“ is intentionally excluded like BANK_SAVINGS reserve transfers).
_INVESTMENT_CATEGORY_CLASSES: dict[AllocationCategory, InvestBudgetAssetClass] = {
    AllocationCategory.HH_INVESTMENT_SECURITIES: "depot",
    AllocationCategory.HH_INVESTMENT_CRYPTO: "crypto",
    AllocationCategory.HH_INVESTMENT: "other",
    AllocationCategory.HH_INVESTMENT_PROPERTY: "other",
}


@dataclass(frozen=True)
class CardSettlementCandidate:
    """One bank-account payment matched to an uncovered credit card for `M-1`."""

    account_id: UUID
    account_label: str
    booked_on: date
    payment_amount: Decimal
    already_in_spending: bool
    upload_href: str
    already_booked_amount: Decimal | None = None


@dataclass(frozen=True)
class InvestmentLine:
    """One candidate outgoing payment or transfer in running month `M`."""

    booked_on: date
    amount: Decimal
    label: str
    account_id: UUID | None = None
    account_kind: AccountKind | None = None
    category: AllocationCategory | None = None


_BASIS_INCOME_CATEGORIES = frozenset(
    {
        AllocationCategory.HH_SALARY,
        AllocationCategory.HH_WAGE_REPLACEMENT,
    }
)


def basis_salaries(lines: Sequence[MonthLine]) -> Decimal:
    """Sum confirmed `hh_salary` and `hh_wage_replacement` (Elterngeld, Mutterschaftsgeld,
    Krankengeld, etc.) lines of `M-1`, excluding Kindergeld, refunds, and other income."""
    return sum(
        (line.amount for line in lines if line.category in _BASIS_INCOME_CATEGORIES),
        ZERO,
    )


def build_card_settlements(
    candidates: Sequence[CardSettlementCandidate],
    card_spending_in_basis: Mapping[UUID, Decimal],
) -> list[CardSettlement]:
    """Convert matched settlement payments into `CardSettlement` rows without double-counting
    spending already booked in `M-1` (either the payoff itself or partial card lines)."""
    remaining_credit = {k: max(ZERO, v) for k, v in card_spending_in_basis.items()}
    ordered = sorted(candidates, key=lambda c: (c.booked_on, c.account_label, str(c.account_id)))
    out: list[CardSettlement] = []
    for c in ordered:
        payment = max(ZERO, c.payment_amount)
        if c.already_booked_amount is not None:
            booked = min(payment, max(ZERO, c.already_booked_amount))
        else:
            booked = payment if c.already_in_spending else ZERO
        unbooked = payment - booked
        already = unbooked == ZERO
        if already:
            added = ZERO
        else:
            credit = remaining_credit.get(c.account_id, ZERO)
            used = min(credit, unbooked)
            remaining_credit[c.account_id] = credit - used
            added = unbooked - used
        out.append(
            CardSettlement(
                account_id=c.account_id,
                account_label=c.account_label,
                booked_on=c.booked_on,
                payment_amount=payment,
                added_spending=added,
                already_in_spending=already,
                upload_href=c.upload_href,
            )
        )
    return out


def classify_investment_moves(
    lines: Sequence[InvestmentLine],
    current_month: str,
    reserve_accounts: AbstractSet[UUID],
) -> list[InvestBudgetMove]:
    """Filter `current_month` lines to real investment purchases (`DEPOT`/`EXCHANGE`/`WALLET`
    not marked `counts_to_reserve`, plus non-savings `hh_investment*` bookings). Strictly
    excludes `BANK_CURRENT`, `BANK_SAVINGS`, reserve depots, and `CREDIT_CARD`."""
    moves: list[InvestBudgetMove] = []
    for line in lines:
        if line.amount >= 0 or line.booked_on.strftime("%Y-%m") != current_month:
            continue
        asset_class: InvestBudgetAssetClass | None = None
        if line.account_id is not None:
            if line.account_id in reserve_accounts or line.account_kind is None:
                continue
            asset_class = _ASSET_CLASSES.get(line.account_kind)
            if asset_class is None:
                continue
            moves.append(
                InvestBudgetMove(
                    account_id=line.account_id,
                    label=line.label,
                    booked_on=line.booked_on,
                    asset_class=asset_class,
                    amount=-line.amount,
                )
            )
        elif line.category is not None:
            asset_class = _INVESTMENT_CATEGORY_CLASSES.get(line.category)
            if asset_class is None:
                continue
            moves.append(
                InvestBudgetMove(
                    category=line.category,
                    label=line.label,
                    booked_on=line.booked_on,
                    asset_class=asset_class,
                    amount=-line.amount,
                )
            )
    return sorted(
        moves,
        key=lambda m: (m.booked_on, -m.amount, m.label, str(m.account_id or m.category or "")),
    )


def compute_invest_budget(
    *,
    basis_month: str,
    current_month: str,
    basis_household: HouseholdMonth,
    basis_private_lines: Sequence[MonthLine],
    basis_closed: ClosedMonth,
    uncovered_card_ids: AbstractSet[UUID],
    card_candidates: Sequence[CardSettlementCandidate],
    card_spending_in_basis: Mapping[UUID, Decimal],
    open_transfers_are_settled_cards_only: bool,
    buffer_percent: Decimal,
    current_moves: Sequence[InvestmentLine],
    reserve_accounts: AbstractSet[UUID],
) -> InvestBudget:
    """Compute running month `M`'s „Frei zum Anlegen“ from prior month `M-1` and `M`'s moves."""
    salaries = basis_salaries(basis_private_lines)
    private_spending = basis_household.private_spending
    spending_other = private_spending
    settlements = build_card_settlements(card_candidates, card_spending_in_basis)
    added_spending = sum((s.added_spending for s in settlements), ZERO)
    rental_shortfall = max(ZERO, -basis_household.rental_cash)

    surplus = salaries - spending_other - added_spending - rental_shortfall
    buffer_amount = buffer_of(surplus, buffer_percent)
    investable = max(ZERO, surplus - buffer_amount)

    items = classify_investment_moves(current_moves, current_month, reserve_accounts)
    invested_depot = sum((m.amount for m in items if m.asset_class == "depot"), ZERO)
    invested_crypto = sum((m.amount for m in items if m.asset_class == "crypto"), ZERO)
    invested_other = sum((m.amount for m in items if m.asset_class == "other"), ZERO)
    invested_total = invested_depot + invested_crypto + invested_other

    remaining = max(ZERO, investable - invested_total)
    over_budget = max(ZERO, invested_total - investable)

    settled_card_ids = {s.account_id for s in settlements}
    uncovered_accounts = {
        r.account_id
        for r in basis_closed.reasons
        if r.code is ClosedReasonCode.ACCOUNT_NOT_COVERED and r.account_id is not None
    }
    has_waiting = any(r.code is ClosedReasonCode.LINES_WAITING for r in basis_closed.reasons)
    has_open_transfer = any(r.code is ClosedReasonCode.TRANSFER_OPEN for r in basis_closed.reasons)
    cards_settled = (
        uncovered_accounts <= uncovered_card_ids and uncovered_accounts <= settled_card_ids
    )

    if basis_closed.closed:
        status = InvestBudgetStatus.READY
        missing_todos: list[HealthTodo] = []
    elif (
        not has_waiting
        and cards_settled
        and (not has_open_transfer or open_transfers_are_settled_cards_only)
    ):
        status = InvestBudgetStatus.CARD_SETTLED
        missing_todos = []
    else:
        status = InvestBudgetStatus.PRELIMINARY
        missing_todos = [
            todo
            for reason, todo in zip(basis_closed.reasons, basis_closed.todos, strict=True)
            if not (
                reason.code is ClosedReasonCode.ACCOUNT_NOT_COVERED
                and reason.account_id in settled_card_ids
            )
            and not (
                reason.code is ClosedReasonCode.TRANSFER_OPEN
                and open_transfers_are_settled_cards_only
            )
        ]

    return InvestBudget(
        basis_month=basis_month,
        status=status,
        salaries=salaries,
        private_spending=private_spending,
        spending_other=spending_other,
        card_settlements=settlements,
        rental_shortfall=rental_shortfall,
        surplus=surplus,
        buffer_percent=buffer_percent,
        buffer_amount=buffer_amount,
        investable=investable,
        invested_depot=invested_depot,
        invested_crypto=invested_crypto,
        invested_other=invested_other,
        invested_total=invested_total,
        invested_items=items,
        remaining=remaining,
        over_budget=over_budget,
        missing_todos=missing_todos,
    )


def compute_goal_month_progress(
    *,
    month: str,
    depot_target: Decimal | None,
    crypto_target: Decimal | None,
    total_target: Decimal,
    non_reserve_buys_depot: Decimal,
    non_reserve_buys_crypto: Decimal,
    direct_savings_reserve_depot: Decimal,
    direct_savings_reserve_crypto: Decimal,
    reserve_slice_target: Decimal | None,
    reserve_above_total: Decimal | None,
    reserve_spread_months: int | None,
    reserve_current: Decimal | None,
    reserve_target: Decimal | None,
    wants_spent: Decimal | None,
    wants_budget: Decimal | None,
) -> GoalMonthProgress:
    """Compute live running-month progress for `GoalScreen`'s `PlanCard` without double-counting
    direct reserve-savings -> investment transfers against the regular monthly target."""
    if reserve_slice_target is not None:
        depot_invested = non_reserve_buys_depot
        crypto_invested = non_reserve_buys_crypto
    else:
        depot_invested = non_reserve_buys_depot + direct_savings_reserve_depot
        crypto_invested = non_reserve_buys_crypto + direct_savings_reserve_crypto

    total_invested = depot_invested + crypto_invested
    direct_from_savings_reserve = direct_savings_reserve_depot + direct_savings_reserve_crypto
    all_invested = non_reserve_buys_depot + non_reserve_buys_crypto + direct_from_savings_reserve

    if reserve_slice_target is not None:
        reserve_slice_invested = min(
            all_invested,
            direct_from_savings_reserve
            + max(ZERO, (all_invested - direct_from_savings_reserve) - total_target),
        )
        reserve_slice_done = reserve_slice_invested >= reserve_slice_target
    else:
        reserve_slice_invested = ZERO
        reserve_slice_done = False

    depot_done = depot_invested >= depot_target if depot_target is not None else False
    crypto_done = crypto_invested >= crypto_target if crypto_target is not None else False
    total_done = total_invested >= total_target
    depot_remaining = max(ZERO, depot_target - depot_invested) if depot_target is not None else ZERO
    crypto_remaining = (
        max(ZERO, crypto_target - crypto_invested) if crypto_target is not None else ZERO
    )
    total_remaining = max(ZERO, total_target - total_invested)
    reserve_slice_remaining = (
        max(ZERO, reserve_slice_target - reserve_slice_invested)
        if reserve_slice_target is not None
        else ZERO
    )
    reserve_done = (
        reserve_current >= reserve_target
        if reserve_current is not None and reserve_target is not None
        else False
    )
    reserve_missing = (
        max(ZERO, reserve_target - reserve_current)
        if reserve_current is not None and reserve_target is not None
        else ZERO
    )
    wants_done = (
        wants_spent <= wants_budget
        if wants_spent is not None and wants_budget is not None
        else False
    )
    wants_over = (
        max(ZERO, wants_spent - wants_budget)
        if wants_spent is not None and wants_budget is not None
        else ZERO
    )

    checks: list[bool] = []
    if depot_target is not None and crypto_target is not None:
        checks.extend([depot_done, crypto_done])
    else:
        checks.append(total_done)
    if reserve_slice_target is not None:
        checks.append(reserve_slice_done)
    if reserve_target is not None:
        checks.append(reserve_done)
    if wants_budget is not None:
        checks.append(wants_done)

    return GoalMonthProgress(
        month=month,
        depot_target=depot_target,
        depot_invested=depot_invested,
        depot_remaining=depot_remaining,
        depot_done=depot_done,
        crypto_target=crypto_target,
        crypto_invested=crypto_invested,
        crypto_remaining=crypto_remaining,
        crypto_done=crypto_done,
        total_target=total_target,
        total_invested=total_invested,
        total_remaining=total_remaining,
        total_done=total_done,
        reserve_slice_target=reserve_slice_target,
        reserve_slice_invested=reserve_slice_invested,
        reserve_slice_remaining=reserve_slice_remaining,
        reserve_slice_done=reserve_slice_done,
        reserve_above_total=reserve_above_total,
        reserve_spread_months=reserve_spread_months,
        reserve_current=reserve_current,
        reserve_target=reserve_target,
        reserve_missing=reserve_missing,
        reserve_done=reserve_done,
        wants_spent=wants_spent,
        wants_budget=wants_budget,
        wants_over=wants_over,
        wants_done=wants_done,
        done_count=sum(1 for ok in checks if ok),
        total_count=len(checks),
    )
