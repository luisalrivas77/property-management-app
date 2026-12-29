"""Pure proportional per-account investment split ("Woher nehmen").

Kept under rules/budget/ (outside rules/health/ and rules/plan/) so
services.health.rule_version() does not change with it.

Combines the running month's remaining investable budget with the running month's
remaining excess-reserve slice without double-counting, then distributes the total across
participating household accounts in two tiers using exact integer-cent Hamilton rounding:
1. Tier 1 (checking / BANK_CURRENT): proportionally to spare cash above min_buffer.
2. Tier 2 (reserve / BANK_SAVINGS & reserve DEPOT): fallback only when Tier 1 cannot cover
   the target, still capped globally so total balance never drops below reserve_target.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from hausbuch.schemas.enums import AccountKind
from hausbuch.schemas.health import AccountInvestmentSplit, AccountSplitRow, AccountSplitTier

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
TENTH = Decimal("0.1")
HUNDRED = Decimal("100")
BANK_BALANCE_STALE_DAYS = 3

_BANK_STALE_KINDS = frozenset({AccountKind.BANK_CURRENT, AccountKind.BANK_SAVINGS})
_RESERVE_TIER_KINDS = frozenset({AccountKind.BANK_SAVINGS, AccountKind.DEPOT})


@dataclass(frozen=True)
class AccountSplitInput:
    """One private, non-rental, non-credit-card account participating in the reserve split."""

    account_id: UUID
    label: str
    kind: AccountKind
    balance: Decimal
    as_of: date
    min_buffer: Decimal = ZERO


def _cent(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _to_cents(value: Decimal) -> int:
    return int((_cent(value) * 100).to_integral_exact())


def _from_cents(cents: int) -> Decimal:
    return (Decimal(cents) / 100).quantize(CENT)


def _hamilton_allocate_cents(pull_cents: int, items: Sequence[tuple[str, int]]) -> dict[str, int]:
    """Allocate `pull_cents` proportionally to each item's non-negative cent capacity.

    Guarantees:
    - 0 <= alloc_i <= cap_i for every item
    - sum(alloc_i) == pull_cents (when 0 <= pull_cents <= sum(cap_i))
    """
    allocations = {key: 0 for key, _ in items}
    total_cap = sum(cap for _, cap in items)
    if pull_cents <= 0 or total_cap <= 0:
        return allocations

    target = min(pull_cents, total_cap)
    remainders: list[tuple[int, int, str]] = []
    assigned = 0
    for key, cap in items:
        if cap <= 0:
            continue
        numerator = target * cap
        floor_val = numerator // total_cap
        rem_val = numerator % total_cap
        allocations[key] = floor_val
        assigned += floor_val
        if floor_val < cap:
            remainders.append((rem_val, cap, key))

    leftover = target - assigned
    remainders.sort(key=lambda item: (-item[0], -item[1], item[2]))
    for _, _, key in remainders[:leftover]:
        allocations[key] += 1
    return allocations


def _share_percent(pull: Decimal, allocated_total: Decimal) -> Decimal:
    if allocated_total <= ZERO or pull <= ZERO:
        return Decimal("0.0")
    return (pull * HUNDRED / allocated_total).quantize(TENTH, rounding=ROUND_HALF_UP)


def _build_rows(
    accounts: Sequence[AccountSplitInput],
    tier: AccountSplitTier,
    pull_by_id: dict[str, Decimal],
    allocated_total: Decimal,
    today: date,
) -> list[AccountSplitRow]:
    rows: list[AccountSplitRow] = []
    for account in accounts:
        balance = _cent(account.balance)
        min_buffer = max(ZERO, _cent(account.min_buffer))
        available = max(ZERO, balance - min_buffer)
        pull = pull_by_id.get(str(account.account_id), ZERO)
        days_old = max(0, (today - account.as_of).days)
        rows.append(
            AccountSplitRow(
                account_id=account.account_id,
                label=account.label,
                kind=account.kind,
                tier=tier,
                balance=balance,
                min_buffer=min_buffer,
                available=available,
                pull=pull,
                after_balance=balance - pull,
                share_percent=_share_percent(pull, allocated_total),
                at_or_below_buffer=balance <= min_buffer,
                as_of=account.as_of,
                days_old=days_old,
                stale=account.kind in _BANK_STALE_KINDS and days_old > BANK_BALANCE_STALE_DAYS,
                sync_href=f"/accounts/{account.account_id}",
            )
        )
    rows.sort(key=lambda r: (-r.pull, -r.balance, r.label, str(r.account_id)))
    return rows


def compute_account_split(
    *,
    today: date,
    budget_investable: Decimal,
    budget_invested_total: Decimal,
    budget_remaining: Decimal,
    budget_over: Decimal,
    reserve_slice_target: Decimal | None,
    reserve_slice_months: int | None,
    reserve_direct_invested: Decimal,
    reserve_target: Decimal,
    accounts: Sequence[AccountSplitInput],
    reserve_card_balance: Decimal = ZERO,
    custom_total: Decimal | None = None,
) -> AccountInvestmentSplit:
    """Compute the combined monthly amount and two-tier proportional account split."""
    b_investable = max(ZERO, _cent(budget_investable))
    b_invested = max(ZERO, _cent(budget_invested_total))
    b_remaining = max(ZERO, _cent(budget_remaining))
    b_over = max(ZERO, _cent(budget_over))
    direct_inv = max(ZERO, _cent(reserve_direct_invested))
    target_reserve = max(ZERO, _cent(reserve_target))

    slice_target = max(ZERO, _cent(reserve_slice_target or ZERO))
    slice_invested = min(slice_target, direct_inv + b_over)
    slice_remaining = max(ZERO, slice_target - slice_invested)

    combined_target = b_investable + slice_target
    combined_invested = b_invested + direct_inv
    combined_remaining = b_remaining + slice_remaining

    custom_amount = None if custom_total is None else max(ZERO, _cent(custom_total))
    amount_to_split = custom_amount if custom_amount is not None else combined_remaining

    primary = [a for a in accounts if a.kind is AccountKind.BANK_CURRENT]
    reserve_tier = [a for a in accounts if a.kind in _RESERVE_TIER_KINDS]
    participating = [*primary, *reserve_tier]

    card_balance = _cent(reserve_card_balance)
    total_balance = sum((_cent(a.balance) for a in participating), ZERO) + card_balance
    global_reserve_headroom = max(ZERO, total_balance - target_reserve)
    headroom_cents = _to_cents(global_reserve_headroom)
    target_cents = _to_cents(amount_to_split)

    tier1_caps = [
        (str(a.account_id), _to_cents(max(ZERO, _cent(a.balance) - max(ZERO, _cent(a.min_buffer)))))
        for a in primary
    ]
    tier1_total_available_cents = sum(cap for _, cap in tier1_caps)
    tier1_pull_cents = min(target_cents, tier1_total_available_cents, headroom_cents)
    tier1_alloc_cents = _hamilton_allocate_cents(tier1_pull_cents, tier1_caps)

    still_needed_cents = max(0, target_cents - tier1_pull_cents)
    headroom_left_cents = max(0, headroom_cents - tier1_pull_cents)
    tier2_caps = [
        (str(a.account_id), _to_cents(max(ZERO, _cent(a.balance) - max(ZERO, _cent(a.min_buffer)))))
        for a in reserve_tier
    ]
    tier2_total_available_cents = sum(cap for _, cap in tier2_caps)
    tier2_pull_cents = min(still_needed_cents, tier2_total_available_cents, headroom_left_cents)
    tier2_alloc_cents = _hamilton_allocate_cents(tier2_pull_cents, tier2_caps)

    tier1_pull_total = _from_cents(tier1_pull_cents)
    tier2_pull_total = _from_cents(tier2_pull_cents)
    allocated_total = tier1_pull_total + tier2_pull_total
    shortfall = max(ZERO, amount_to_split - allocated_total)

    pull_by_id = {
        **{k: _from_cents(v) for k, v in tier1_alloc_cents.items()},
        **{k: _from_cents(v) for k, v in tier2_alloc_cents.items()},
    }

    rows = [
        *_build_rows(primary, AccountSplitTier.PRIMARY, pull_by_id, allocated_total, today),
        *_build_rows(reserve_tier, AccountSplitTier.RESERVE, pull_by_id, allocated_total, today),
    ]

    return AccountInvestmentSplit(
        as_of=today,
        budget_remaining=b_remaining,
        reserve_slice_target=slice_target,
        reserve_slice_months=reserve_slice_months if slice_target > ZERO else None,
        reserve_direct_invested=direct_inv,
        budget_over=b_over,
        reserve_slice_invested=slice_invested,
        reserve_slice_remaining=slice_remaining,
        combined_target=combined_target,
        combined_invested=combined_invested,
        combined_remaining=combined_remaining,
        custom_total=custom_amount,
        target_amount=amount_to_split,
        allocated_total=allocated_total,
        shortfall=shortfall,
        reserve_target=target_reserve,
        reserve_card_balance=card_balance,
        reserve_total_before=total_balance,
        reserve_total_after=total_balance - allocated_total,
        reserve_headroom=global_reserve_headroom,
        tier1_pull_total=tier1_pull_total,
        tier2_pull_total=tier2_pull_total,
        accounts=rows,
    )
