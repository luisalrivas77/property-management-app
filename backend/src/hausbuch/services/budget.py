"""The Budget on read (docs/phases/phase-10.md D272–D277, §6; step 1).

GET /household-budget?scenario_id= is rules.budget.budget.budget over the window of closed
months phase 9's key figures use (services.health.read_months, `_window`), with the targets and
the class overrides of the scenario named (any row, a withdrawn one too), else of the default
household scenario in force, else none (services.plan._scenario, the row GET /household-plan
reads; NotFoundError for an unknown scenario). `scenario_id` in the view is the row read (the
default's id when none was named), None with the defaults. Reads only: nothing is stored, no
event.

Notwendiges and Wünsche each carry their fixed payments and the variable rest (§7.10 (c),
D300; rules.budget.fixed.with_fixed): the series GET /household/recurring lists, computed by
services.recurring.recurring_from over the same inputs. Those inputs (the private lines from
1 Jan 2026, the series answers, each account's reach) are lever-free and kept per data version
and day with the months' reads (services.plan_inputs); rules.recurring runs on every call.

`running` (phase 10 §7.14, Übersicht's row „Monatsbudget … übrig“): the month running today
against the needs and wants targets, rules.budget.budget.running_month over that month's read,
kept with the other months' reads. Haushalt › Monat (mockup 33a) reads its `free`, `estimate`,
`plan` and `plan_difference`, set here from the same month's read and the scenario's adopted
goal path, the `need_left` and `want_left` under its bar and the `need_budget` and
`want_budget` of its panel's calculation; stored nowhere.

`?month=` (phase 10 §7.14, mockup 33a v12 frames 3, 4, 9, 13, 15; Q-O177's „no single month“
until 30 Nov 2026): the Budget of that month, any from January 2026 to the one running today.
Its window is the unbroken run of closed months before it (what GET /household/differences?
month= compares with), the targets and class overrides the scenario's, and `running` is that
month against them, with `free`, `estimate` and `plan` only for the month running today. No
month, or the month running today, gives the answer without the parameter.

Read only, for Haushalt › Monat's panels (mockup 33a v12): each need, want and one-off line's
codes by spending group (`group_means`, frame 14), the month's Notwendiges and Wünsche by group
against those means (`running.month_groups`, frames 13, 15), and where Sparen goes on average
(`saving_destinations`, `saving_rest`, frame 15b: services.transfers.saving_links over the
window, by the own account the money went to).
"""

import logging
from collections.abc import Collection, Mapping, Sequence
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from uuid import UUID

from sqlalchemy import Connection

from hausbuch.rules.budget import fixed_budget as FB
from hausbuch.rules.budget.budget import (
    _euros,
    _group,
    _half_up_cents,
    budget,
    month_codes,
    placed,
    running_month,
)
from hausbuch.rules.budget.fixed import with_fixed
from hausbuch.rules.budget.forecast import forecast
from hausbuch.rules.budget.references import references
from hausbuch.rules.errors import HEALTH_RANGE_INVALID
from hausbuch.rules.health.month import MonthLine
from hausbuch.rules.plan.spending import group_of
from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.budget import (
    BudgetCheckKey,
    BudgetGroup,
    BudgetLine,
    BudgetLineKey,
    BudgetRunning,
    BudgetRunningCode,
    BudgetRunningGroup,
    BudgetVariableGroup,
    BudgetView,
    SavingDestination,
)
from hausbuch.schemas.enums import AccountKind
from hausbuch.schemas.health import HouseholdMonth, month_of, ratio
from hausbuch.schemas.household import BudgetClass, HouseholdGroup
from hausbuch.schemas.plan import HouseholdLevers

from .errors import RuleViolationError
from .health import FIRST_MONTH, _window, levers_one_off_codes
from .household import month_bounds
from .plan import _scenario
from .plan_inputs import PlanInputs
from .recurring import recurring_found
from .transfers import saving_links

_ZERO = Decimal("0.00")
_CENT = Decimal("0.01")
logger = logging.getLogger("hausbuch.services.budget")


def household_budget(
    conn: Connection,
    today: date,
    scenario_id: UUID | None = None,
    month: str | None = None,
    inputs: PlanInputs | None = None,
) -> BudgetView:
    """The Budget on `today` (Berlin) for the scenario's levers, of `month` when named (from
    January 2026 to the month running today, else RuleViolationError); see the module doc.
    `inputs`: the call's reads when a caller shares them (services.fixed_budget)."""
    running_now = month_of(today)
    if month is not None and not FIRST_MONTH <= month <= running_now:
        raise RuleViolationError(
            [HEALTH_RANGE_INVALID], f"{month}: a month from {FIRST_MONTH} to {running_now}"
        )
    shown = running_now if month is None else month
    if inputs is None:
        inputs = PlanInputs(conn, today)  # the months' reads, kept (phase 10 §7.10 (b))
    row = _scenario(conn, scenario_id, inputs)
    levers = HouseholdLevers() if row is None else row.levers
    codes = levers_one_off_codes(levers)  # phase 10 D307
    reads = inputs.ended_reads(codes)
    # The closed run before the month shown: for the month running today every ended month,
    # today's window.
    win = _window(reads, month_of(month_bounds(shown)[0] - timedelta(days=1)))
    window_reads = [reads[m] for m in win.months]
    one_off_ids = reads[win.months[-1]].one_off_ids if win.months else frozenset()
    view = budget(
        [r.household for r in window_reads],
        [r.private.lines for r in window_reads],
        levers.budget_class_overrides,
        levers.budget_targets,
        as_of=today,
        scenario_id=None if row is None else row.id,
        references=references()[1],
        one_off_ids=one_off_ids,
        one_off_codes=codes,
    )
    if not view.lines:  # below three closed months: no figure to split
        return view
    found = recurring_found(inputs, today)
    view = with_fixed(
        view,
        found.series,
        levers.budget_class_overrides,
        one_off_codes=codes,
        one_off_ids=one_off_ids,
        window_ids=frozenset(line.allocation_id for r in window_reads for line in r.private.lines),
    )
    from .payee_names import display_payee_names, named_fixed  # it reads services.recurring

    # Phase 10 §7.55 3, D660: the fixed payments' names, display only (no figure moves)
    view = named_fixed(view, found.series, display_payee_names(inputs, today))
    view = _with_saving_destinations(_with_group_means(view), inputs, win.months)
    # Phase 10 §7.15 (g), D326: from the month a saved fixed budget applies, the month's budget
    # is its Σ (needs: its need amounts and need fixed payments), percent targets or not.
    saved = (
        levers.budget if levers.budget is not None and levers.budget.from_month <= shown else None
    )
    if saved is None and (view.targets.needs_max is None or view.targets.wants_max is None):
        return view
    now = inputs.reads([shown], codes)[shown]
    running = running_month(
        view,
        now.household,
        now.private.lines,
        levers.budget_class_overrides,
        one_off_ids=now.one_off_ids,
        one_off_codes=codes,
        planned=None if saved is None else saved.total,
    )
    if running is not None:
        if saved is not None:
            sums = FB.class_sums(saved, levers.budget_class_overrides, codes)
            needs = sums[BudgetCheckKey.NEEDS]
        else:
            assert view.income is not None and view.targets.needs_max is not None
            needs = _euros(
                _half_up_cents(Fraction(view.income.monthly) * Fraction(view.targets.needs_max))
            )
        need_left = needs - running.need
        figures: dict[str, object] = {
            "need_left": need_left,
            "want_left": running.left - need_left,
            "need_budget": needs,
            "want_budget": running.budget - needs,
        }
        groups, by_code = _month_groups(
            view,
            now.household,
            now.private.lines,
            levers.budget_class_overrides,
            now.one_off_ids,
            codes,
        )
        figures |= {"month_groups": groups, "month_codes": by_code}
        if shown == running_now:
            # Haushalt › Monat's „Voraussichtlich frei“ (phase 10 §7.14, mockup 33a frame 16).
            h = now.household
            free = h.free_cash - h.one_off_spending
            estimate = free - max(running.left, Decimal("0"))
            path = levers.goal_path
            plan = None if path is None else path.monthly
            figures |= {
                "free": free,
                "estimate": estimate,
                "plan": plan,
                "plan_difference": None if plan is None else estimate + h.one_off_spending - plan,
            }
            # The month as it will likely end (phase 10 §7.14, D319): read only, never stored.
            # Its own checks (income codes, one-offs against the household month) refusing a
            # month drop the forecast only, logged without an amount: Monat then shows the
            # month so far, as before D319, instead of failing the whole Budget read.
            try:
                likely = forecast(
                    view,
                    [r.household for r in window_reads],
                    [r.private.lines for r in window_reads],
                    h,
                    now.private.lines,
                    now.rental,
                    levers.budget_class_overrides,
                    one_off_ids=now.one_off_ids,
                    one_off_codes=codes,
                )
            except ValueError as exc:
                logger.warning("budget.forecast_refused month=%s reason=%s", shown, exc)
                likely = None
            if likely is not None and plan is not None:
                likely = likely.model_copy(
                    update={"plan_difference": likely.free + likely.one_off - plan}
                )
            figures["forecast"] = likely
        running = BudgetRunning.model_validate({**running.model_dump(), **figures})
    return view.model_copy(update={"running": running})


_GROUPED = (BudgetLineKey.NEED, BudgetLineKey.WANT, BudgetLineKey.ONE_OFF)


def _with_group_means(view: BudgetView) -> BudgetView:
    """Each need, want and one-off line with its codes by spending group (BudgetGroup)."""
    assert view.income is not None  # the lines stand on an income
    total = view.income.total
    lines = [_line_groups(line, total) for line in view.lines]
    one_off = None if view.one_off is None else _line_groups(view.one_off, total)
    return BudgetView.model_validate({**view.model_dump(), "lines": lines, "one_off": one_off})


def _line_groups(line: BudgetLine, income_total: Decimal) -> BudgetLine:
    if line.key not in _GROUPED:
        return line
    monthly: dict[HouseholdGroup, Decimal] = {}
    total: dict[HouseholdGroup, Decimal] = {}
    for code in line.codes:
        monthly[code.group] = monthly.get(code.group, _ZERO) + code.monthly
        total[code.group] = total.get(code.group, _ZERO) + code.total
    groups = [
        BudgetGroup(
            group=group,
            monthly=monthly[group],
            total=total[group],
            share=None if line.share is None else ratio(total[group], income_total),
        )
        for group in sorted(monthly, key=lambda g: (-monthly[g], g.value))
    ]
    variable = None
    if line.fixed is not None and line.key is not BudgetLineKey.ONE_OFF:
        # §7.56 2, D662: each group's mean less its fixed payments' means (by the code a
        # payment carries), so „Variabel“'s rows add up to `variable`
        left = dict(monthly)
        for payment in line.fixed:
            group = group_of(payment.category)
            left[group] = left.get(group, _ZERO) - payment.mean
        variable = [
            BudgetVariableGroup(group=group, monthly=left[group])
            for group in sorted(left, key=lambda g: (-left[g], g.value))
        ]
    return BudgetLine.model_validate(
        {**line.model_dump(), "group_means": groups, "variable_groups": variable}
    )


def _month_groups(
    view: BudgetView,
    month: HouseholdMonth,
    rows: Sequence[MonthLine],
    overrides: Mapping[AllocationCategory, BudgetClass],
    one_off_ids: Collection[UUID],
    one_off_codes: Collection[AllocationCategory],
) -> tuple[list[BudgetRunningGroup], list[BudgetRunningCode]]:
    """The month's Notwendiges and Wünsche by spending group, placed as running_month places
    them, each against its line's group mean over the window (0.00 when it has none); and the
    same placement by code (§7.50 1, D648), each group's codes largest first, so the codes of a
    group add up to its amount."""
    amounts: dict[tuple[BudgetLineKey, HouseholdGroup], Decimal] = {}
    by_code: list[BudgetRunningCode] = []
    for (key, code), amount in placed(
        month_codes(month, rows), rows, overrides, one_off_ids, one_off_codes
    ).items():
        if key in (BudgetLineKey.NEED, BudgetLineKey.WANT):
            amounts[(key, _group(code))] = amounts.get((key, _group(code)), _ZERO) + amount
            by_code.append(
                BudgetRunningCode(key=key, group=_group(code), category=code, amount=amount)
            )
    means = {(line.key, g.group): g.monthly for line in view.lines for g in line.group_means or []}
    out = []
    for key in (BudgetLineKey.NEED, BudgetLineKey.WANT):
        mine = [(group, amount) for (k, group), amount in amounts.items() if k is key]
        for group, amount in sorted(mine, key=lambda x: (-x[1], x[0].value)):
            mean = means.get((key, group), _ZERO)
            out.append(
                BudgetRunningGroup(
                    key=key, group=group, amount=amount, mean=mean, difference=amount - mean
                )
            )
    by_code.sort(key=lambda c: (c.key.value, c.group.value, -c.amount, c.category.value))
    return out, by_code


def _with_saving_destinations(
    view: BudgetView, inputs: PlanInputs, months: Sequence[str]
) -> BudgetView:
    """Where the window's Sparen went: the saving links' in-legs booked in the window, by the
    own account they credited; the links read once per data version (PlanInputs.part)."""
    if not months or not any(line.key is BudgetLineKey.SAVING for line in view.lines):
        return view
    shown = set(months)
    totals: dict[UUID, Decimal] = {}
    about: dict[UUID, tuple[str, AccountKind]] = {}
    start, end = month_bounds(months[0])[0], month_bounds(months[-1])[1]
    links = inputs.part(
        ("saving_links", start, end), lambda c: saving_links(c, start=start, end=end)
    )
    for link in links:
        leg = link.in_leg
        if month_of(leg.booked_on) not in shown or leg.amount is None or leg.account_kind is None:
            continue
        totals[leg.account_id] = totals.get(leg.account_id, _ZERO) + leg.amount
        about[leg.account_id] = (leg.account_label, leg.account_kind)
    count = Decimal(len(months))
    destinations = sorted(
        (
            SavingDestination(
                account_id=account_id,
                account_label=about[account_id][0],
                account_kind=about[account_id][1],
                monthly=(total / count).quantize(_CENT, ROUND_HALF_UP),
                total=total,
            )
            for account_id, total in totals.items()
        ),
        key=lambda d: (-d.monthly, d.account_label, str(d.account_id)),
    )
    saving = next(line for line in view.lines if line.key is BudgetLineKey.SAVING)
    rest = saving.monthly - sum((d.monthly for d in destinations), _ZERO)
    return BudgetView.model_validate(
        {**view.model_dump(), "saving_destinations": destinations, "saving_rest": rest}
    )
