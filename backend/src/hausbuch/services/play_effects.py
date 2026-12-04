"""POST /household-plan/play-effects (phase 10 §7.14, mockup 33e version 23): what Haushalt ›
Durchspielen shows beside the two previews, from stored data, read only (D269: the screen adds
no euros). Each part is the server's own figure, never a new rule:

- `budget` (frames 8, 13, 13b): the fixed budget before and after „Als Budget übernehmen“,
  as POST /household-budget/fixed/adopt-changes would write it for the typed levers (`adopted`
  repeats services.fixed_budget.adopt_changes step for step; a db test holds the two equal),
  each side as GET /household-budget/fixed's `sides` give it.
- `reserve_dip` (frames 3, 11): the reserve's low point on the plan's `as_is` path walk
  (rules.plan.paths: reserve(k) = reserve(k−1) + investable(k) − every plan) from the first
  expense among the one-offs, and when it is back at its target.
- `year_ends` (frames 11, 12): each 31 December of the saved plan's projection less the typed
  one's, split as the projection's change is (§7.5 (7)).
- `budget_saved_at` (frame 5): when the saved budget was written, from the default
  scenario's history (append-only rows, so the first row holding it).
- `kept_lines` (frame 5b): each saved line's closed months since the budget's first month and
  how many spent above it, as GET /household-budget/fixed?month= judges each.
"""

from collections.abc import Sequence
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection

from hausbuch.rules.budget import fixed_budget as FB
from hausbuch.rules.budget.budget import month_codes, placed
from hausbuch.rules.plan import spending as SP
from hausbuch.rules.plan.levers import add_months
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.budget import BudgetJudgementWord, BudgetLineKey
from hausbuch.schemas.health import month_of
from hausbuch.schemas.plan import (
    HouseholdLevers,
    HouseholdPlan,
    HouseholdScenario,
    PlanMonth,
    SavedBudget,
    SpendingChange,
)
from hausbuch.schemas.play_effects import (
    AdoptBudgetPreview,
    KeptLineMonths,
    PlayEffects,
    ReserveDip,
    YearEndDifference,
)

from . import fixed_budget as F
from .household_scenarios import list_scenarios
from .plan import _plan, _scenario, plan_parts, previewed
from .plan_inputs import PlanInputs

ZERO = Decimal("0.00")


def play_effects(
    conn: Connection, today: date, levers: HouseholdLevers, scenario_id: UUID | None = None
) -> PlayEffects:
    """See the module doc. The levers are checked as POST /household-plan/preview checks them
    (services.plan.previewed). Reads only: no row, no event."""
    inputs = PlanInputs(conn, today)
    saved_row = _scenario(conn, scenario_id, inputs)
    saved_levers = HouseholdLevers() if saved_row is None else saved_row.levers
    row, reads = previewed(conn, today, levers, scenario_id, inputs)
    saved_plan = plan_parts(conn, today, saved_row, saved_levers, None, inputs)[0]
    typed_plan = _plan(conn, today, row, levers, reads, inputs)
    out = PlayEffects(
        reserve_dip=_dip_of(typed_plan, levers),
        year_ends=year_ends(saved_plan, typed_plan),
    )
    if saved_row is None:
        return out
    saved = saved_levers.budget
    # both sides on the typed levers' reads with the saved budget carried, so they differ
    # only by the fold (the identity's saving reads the levers' one-offs)
    typed_row = saved_row.model_copy(update={"levers": levers.model_copy(update={"budget": saved})})
    r = F.budget_reads(conn, today, typed_row, inputs)
    if r.income is None or r.proposal is None or r.first is None:
        return out
    update: dict = {"budget": adopt_preview(r, today)}
    if saved is not None:
        update["budget_saved_at"] = saved_at(conn, saved_row)
        update["kept_lines"] = kept_lines(r, inputs, saved, saved.from_month)
    return out.model_copy(update=update)


# --- frames 8, 13, 13b ---------------------------------------------------------------------------


def adopt_preview(r: F.BudgetReads, today: date) -> AdoptBudgetPreview | None:
    """The budget before (the saved one as the screens count it, else the usual months) and
    after „Als Budget übernehmen“ for `r`'s levers; None where the adopt would refuse."""
    assert r.proposal is not None and r.first is not None
    saved = r.levers.budget
    before = F._usual(r.proposal, r.first) if saved is None else F.counted(r, saved)
    written = adopted(r, today)
    if written is None:
        return None
    after = F.counted(r, written)
    return AdoptBudgetPreview(
        before=F._side(r, before),
        after=F._side(r, after),
        changes=F._changes(r, before, after, all_lines=False),
    )


def adopted(r: F.BudgetReads, today: date) -> SavedBudget | None:
    """The budget services.fixed_budget.adopt_changes writes for `r`'s levers, step for step
    (tests/db/test_play_effects.py holds the two equal), written nowhere; None where it
    refuses (no lasting change, or a line planned below the fixed payments it keeps)."""
    assert r.first is not None and r.proposal is not None
    overrides = r.levers.budget_class_overrides
    folded = [c for c in SP.in_play(r.levers.spending_changes, r.codes) if c.to_month is None]
    if not folded:
        return None
    saved = r.levers.budget
    if saved is None:
        amounts = {c.key: c.usual for c in r.proposal.categories}
        for change in folded:
            key = FB.category_of(change.code, overrides, r.codes) or change.code
            amounts[key] = FB.fold(amounts.get(key, ZERO), [change], r.means)
        cancelled: frozenset[UUID] = frozenset()
        first = max(r.first, month_of(today))
    else:
        listed = {f.key for f in r.fixed}
        cancelled = frozenset(f.key for f in saved.fixed if f.cancelled and f.key in listed)
        kept_on = F.kept_on_lines(r, cancelled)
        on: dict[C, list[SpendingChange]] = {}
        for change in folded:
            key = FB.category_of(change.code, overrides, r.codes) or change.code
            on.setdefault(key, []).append(change)
        amounts = dict(saved.amounts)
        for key, month in F.implied(r, on, cancelled).items():
            if month < kept_on.get(key, ZERO):
                return None
            amounts[key] = month - kept_on.get(key, ZERO)
        first = saved.from_month
    return F.saved_from(r, amounts, first, cancelled=cancelled)


# --- frames 3, 11 --------------------------------------------------------------------------------


def _dip_of(plan: HouseholdPlan, levers: HouseholdLevers) -> ReserveDip | None:
    """From the first expense among the one-offs in the plan's months (a refund or a one-off
    in a closed month is no dip)."""
    walked = {m.month for m in plan.months}
    spent = [o.month for o in levers.one_offs if o.amount < 0 and o.month in walked]
    if plan.reserve is None or not spent:
        return None
    continuing = sum((p.monthly for p in plan.plans), ZERO)
    return reserve_dip(
        plan.reserve.amount, plan.reserve.target, continuing, plan.months, min(spent)
    )


def reserve_dip(
    start: Decimal,
    target: Decimal,
    continuing: Decimal,
    months: Sequence[PlanMonth],
    one_off: str,
) -> ReserveDip | None:
    """The `as_is` walk of rules.plan.paths (every plan continued): the lowest reserve from
    the month of the first one-off (`one_off`) on, and the first later month at or above
    `target`; None when that month is outside `months` or the reserve does not fall in it."""
    value, before = start, start
    walk: list[tuple[str, Decimal]] = []
    at: int | None = None
    for month in months:
        value += month.investable - continuing
        if month.month == one_off:
            if value >= before:
                return None
            at = len(walk)
        walk.append((month.month, value))
        before = value
    if at is None:
        return None
    low_at = min(range(at, len(walk)), key=lambda i: (walk[i][1], i))
    month, low = walk[low_at]
    again = next((m for m, v in walk[low_at + 1 :] if v >= target), None)
    return ReserveDip(start=start, month=month, low=low, full_again=again)


# --- frames 11, 12 -------------------------------------------------------------------------------


def year_ends(saved: HouseholdPlan, typed: HouseholdPlan) -> list[YearEndDifference]:
    """Each 31 December both projections reach, the saved one less the typed one, split as
    the projection's change since the start splits (§7.5 (7))."""
    if saved.projection is None or typed.projection is None:
        return []
    by_day = {p.on: p for p in typed.projection.points if p.change is not None}
    out = []
    for point in saved.projection.points:
        other = by_day.get(point.on)
        if point.change is None or other is None or other.change is None:
            continue
        a, b = point.change, other.change
        out.append(
            YearEndDifference(
                on=point.on,
                paid_in_less=a.paid_in - b.paid_in,
                on_accounts_less=a.on_accounts - b.on_accounts,
                return_less=a.from_assumptions - b.from_assumptions,
                other_less=(a.flat_value + a.loan_repaid) - (b.flat_value + b.loan_repaid),
                total_less=a.total - b.total,
            )
        )
    return out


# --- frame 5 -------------------------------------------------------------------------------------


def _held(budget: SavedBudget | None) -> SavedBudget | None:
    """The budget as saved, without „Nicht jetzt“'s mark (dismissing writes a row, not a new
    budget)."""
    return None if budget is None else budget.model_copy(update={"dismissed": None})


def saved_at(conn: Connection, row: HouseholdScenario) -> datetime | None:
    """When `row`'s budget was written: the created_at of the earliest row in its chain of
    superseded rows that holds the same budget."""
    rows = {r.id: r for r in list_scenarios(conn, include_history=True)}
    return budget_written_at(row, rows)


def budget_written_at(
    row: HouseholdScenario, rows: dict[UUID, HouseholdScenario]
) -> datetime | None:
    held = _held(row.levers.budget)
    if held is None:
        return None
    first = row
    while first.supersedes_id is not None:
        previous = rows.get(first.supersedes_id)
        if previous is None or _held(previous.levers.budget) != held:
            break
        first = previous
    return first.created_at


# --- frame 5b ------------------------------------------------------------------------------------


def spent_in(r: F.BudgetReads, inputs: PlanInputs, month: str) -> dict[C, Decimal]:
    """`month`'s regular spending per code (one-offs left out), as GET
    /household-budget/fixed?month= reads it for its judgement (services.fixed_budget._view)."""
    now = inputs.reads([month], r.codes)[month]
    overrides = r.levers.budget_class_overrides
    spent: dict[C, Decimal] = {}
    codes = month_codes(now.household, now.private.lines)
    rows = placed(codes, now.private.lines, overrides, now.one_off_ids, r.codes)
    for (line, code), amount in rows.items():
        if line is not BudgetLineKey.ONE_OFF:
            spent[code] = spent.get(code, ZERO) + amount
    return spent


def kept_lines(
    r: F.BudgetReads, inputs: PlanInputs, saved: SavedBudget, from_month: str
) -> list[KeptLineMonths]:
    """Each line of `saved` over the closed months from `from_month` to the newest closed
    one: how many spent above it, as GET /household-budget/fixed?month= judges each month."""
    assert r.first is not None
    months = []
    month = from_month
    while month < r.first:
        months.append(month)
        month = add_months(month, 1)
    over = dict.fromkeys(saved.amounts, 0)
    overrides = r.levers.budget_class_overrides
    for m in months:
        for j in FB.judge(saved, spent_in(r, inputs, m), overrides, r.codes):
            if j.key in over and j.word is BudgetJudgementWord.OVER:
                over[j.key] += 1
    return [KeptLineMonths(key=k, over=n, months=len(months)) for k, n in over.items()]
