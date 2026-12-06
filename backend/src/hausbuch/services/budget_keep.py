"""„Behalten“ on a proposed cut (docs/phases/phase-10.md §7.18 (c), (i), D331): the insert-only
`budget_keep` rows (migration 0061) and the keeps in force.

- **What is stored**: one row per answer, `keep` or `release`, on a category (its key as Monat
  lists it) or on a fixed payment by its series' payee key and interval (as `spending_mark`
  stores a „kein Abo“), so the answer survives a re-booked oldest payment, whose allocation id
  is the series' `key` today. The newest answer per target counts (rules/budget/fixed_budget
  `keeps_in_force`). Each answer writes one row and the event
  `household.budget_keep_recorded` in the same transaction; the event carries the category or
  the interval and the answer, never the payee key.
- **The keeps in force** (`keeps_today`): the kept categories, and the fixed payments the
  Budget lists today whose series is kept (a monthly series switched to yearly, D296 amended
  (2), keeps the answer given on either interval). A kept series that ended drops out; a kept
  category with no spending is ignored by the rules. services.goal `budget_basis` passes them
  to every proposal and to the goal's plan, so both never cut a kept item.
- **POST /household-budget/keep** (`record_keep`): 404 for a fixed key no listed fixed payment
  has, 422 budget_keep.target_invalid for a code that is no budget category. §7.18 (c) 5
  (Q-O205, the orchestrator's default of 5 Dec 2026): a keep on an item the budget the adopted
  plan wrote cuts adopts the plan again in the same transaction (services.goal `adopt_path`,
  collisions refused as there unless `resolutions` says which to keep); else only the answer
  is stored, and a saved own budget that cuts it fires „Budget prüfen“ (`kept_cut`).
- `created_at` is the database's clock at the insert (`clock_timestamp()`), so two answers are
  ordered as given even inside one transaction.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import Connection, func, insert, select

from hausbuch.db.tables import budget_keep as keep_table
from hausbuch.rules.budget import fixed_budget as FB
from hausbuch.rules.errors import BUDGET_KEEP_TARGET_INVALID
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.budget import (
    BudgetKeepAnswer,
    BudgetKeepCover,
    BudgetKeepKind,
    BudgetKept,
    BudgetProposal,
)
from hausbuch.schemas.events import BudgetKeepRecordedEvent, EventType
from hausbuch.schemas.plan import BudgetKeepRequest, GoalPathAdopt, HouseholdScenario
from hausbuch.schemas.recurring import RecurringInterval, RecurringSeries

from .allocations import user_id
from .context import CommandContext
from .documents import LOCAL_TIME_ZONE
from .errors import BudgetCollisionError, NotFoundError, RuleViolationError
from .plan_inputs import PlanInputs
from .recurring import recurring_found

SWITCHED = frozenset({RecurringInterval.MONTHLY, RecurringInterval.YEARLY})


@dataclass(frozen=True)
class KeepRow:
    category: C | None
    series: tuple[str, RecurringInterval] | None
    keep: bool
    on: date


def keep_rows(conn: Connection) -> tuple[KeepRow, ...]:
    """Every answer, in the order stored."""
    k = keep_table.c
    rows = conn.execute(
        select(k.category, k.series_key, k.series_interval, k.answer, k.created_at).order_by(
            k.created_at, k.id
        )
    )
    return tuple(
        KeepRow(
            category=None if r.category is None else C(r.category),
            series=None
            if r.series_key is None
            else (r.series_key, RecurringInterval(r.series_interval)),
            keep=r.answer == BudgetKeepAnswer.KEEP.value,
            on=_day(r.created_at),
        )
        for r in rows
    )


def _day(at: datetime) -> date:
    return at.astimezone(LOCAL_TIME_ZONE).date()


@dataclass(frozen=True)
class Keeps:
    """The keeps in force: per kept category and per kept fixed payment (today's key) the day
    of the answer in force."""

    categories: dict[C, date] = field(default_factory=dict)
    fixed: dict[UUID, date] = field(default_factory=dict)

    @property
    def kept_categories(self) -> frozenset[C]:
        return frozenset(self.categories)

    @property
    def kept_fixed(self) -> frozenset[UUID]:
        return frozenset(self.fixed)


def _same_series(kept: tuple[str, RecurringInterval], s: RecurringSeries) -> bool:
    key, interval = kept
    if key != s.key:
        return False
    return interval is s.interval or {interval, s.interval} == SWITCHED


def keeps_today(
    conn: Connection, today: date, inputs: PlanInputs, fixed: Sequence[FB.Fixed]
) -> Keeps:
    """The keeps in force on `today` (the module); `fixed` the fixed payments the Budget lists."""
    return keeps_of(inputs.part(("budget_keep",), keep_rows), today, inputs, fixed)


def keeps_of(
    rows: Sequence[KeepRow], today: date, inputs: PlanInputs, fixed: Sequence[FB.Fixed]
) -> Keeps:
    """The keeps in force among `rows` (`keeps_today`)."""
    if not rows:
        return Keeps()
    answers = [
        FB.KeepAnswer(
            keep=r.keep,
            category=r.category,
            series=None if r.series is None else (r.series[0], r.series[1].value),
        )
        for r in rows
    ]
    cats, series = FB.keeps_in_force(answers)
    on: dict[object, date] = {}
    for r in rows:
        on[r.category if r.category is not None else r.series] = r.on
    out = Keeps(categories={c: on[c] for c in cats})
    if not series:
        return out
    listed = {f.key for f in fixed}
    for s in _series(today, inputs):
        if not s.sources or s.sources[0] not in listed:
            continue
        for key, interval in series:
            target = (key, RecurringInterval(interval))
            if _same_series(target, s):
                out.fixed[s.sources[0]] = on[target]
    return out


def _series(today: date, inputs: PlanInputs) -> list[RecurringSeries]:
    found = recurring_found(inputs, today)
    return list(found.series)


def kept_items(
    keeps: Keeps,
    proposal: BudgetProposal | None,
    fixed: Sequence[FB.Fixed],
    covers: Mapping[object, list[BudgetKeepCover]] | None = None,
) -> list[BudgetKept]:
    """GET /household-budget/fixed's `kept` (§7.18 (i)): the kept categories by key, then the
    kept fixed payments in the Budget's order; the amount the proposal leaves each (its usual
    month, its expected monthly amount); `covers` per category or fixed key what else the
    proposal cuts for it (§7.24 (b) 4, D358)."""
    usual = {} if proposal is None else {c.key: c.usual for c in proposal.categories}
    cover = {} if covers is None else covers
    out = [
        BudgetKept(
            kind=BudgetKeepKind.CATEGORY,
            key=c,
            amount=usual.get(c),
            kept_on=on,
            covered_by=cover.get(c, []),
        )
        for c, on in sorted(keeps.categories.items(), key=lambda kv: kv[0].value)
    ]
    out += [
        BudgetKept(
            kind=BudgetKeepKind.FIXED,
            key=f.category,
            fixed_key=f.key,
            label=f.label,
            amount=f.monthly,
            kept_on=keeps.fixed[f.key],
            covered_by=cover.get(f.key, []),
        )
        for f in fixed
        if f.key in keeps.fixed
    ]
    return out


# --- POST /household-budget/keep -------------------------------------------------------------


def _refused(message: str) -> RuleViolationError:
    return RuleViolationError([BUDGET_KEEP_TARGET_INVALID], message)


def record_keep(ctx: CommandContext, data: BudgetKeepRequest) -> list[BudgetKept]:
    """POST /household-budget/keep (the module): the keeps in force after the answer."""
    from . import household_scenarios as scenarios
    from .fixed_budget import budget_reads

    conn = ctx.conn
    scenarios._lock(ctx)
    today = ctx.now.astimezone(LOCAL_TIME_ZONE).date()
    row = scenarios.default_scenario(conn)
    inputs = PlanInputs(conn, today)
    # §7.24 (b) 7, D361: the key's check and the usual months need no goal; the page reads the
    # fixed budget with the goal again after the keep
    r = budget_reads(conn, today, row, inputs, goal=False)
    values: dict[str, object]
    event: BudgetKeepRecordedEvent
    if data.kind is BudgetKeepKind.CATEGORY:
        code = _category(data.key, r)
        values = {"category": code.value}
        event = BudgetKeepRecordedEvent(category=code, answer=data.answer)
        cut = _category_cut(row, r.proposal, code)
    else:
        key = _uuid(data.key)
        if key not in {f.key for f in r.fixed}:
            raise NotFoundError("fixed_payment", key)
        s = next((s for s in _series(today, inputs) if s.sources[:1] == [key]), None)
        if s is None:
            raise NotFoundError("fixed_payment", key)
        values = {"series_key": s.key, "series_interval": s.interval.value}
        event = BudgetKeepRecordedEvent(interval=s.interval, answer=data.answer)
        cut = _fixed_cut(row, key)
    recorded = conn.execute(
        insert(keep_table)
        .values(
            workspace_id=ctx.workspace_id,
            created_by=user_id(ctx),
            created_at=func.clock_timestamp(),
            answer=data.answer.value,
            **values,
        )
        .returning(keep_table.c.id)
    ).scalar_one()
    from .events import append_event

    append_event(ctx, EventType.HOUSEHOLD_BUDGET_KEEP_RECORDED, recorded, event)
    if data.answer is BudgetKeepAnswer.KEEP and cut and _plan_wrote_budget(row):
        from .goal import adopt_path

        # a collision is asked as on adopting (BudgetCollisionError, 409); a plan that can no
        # longer be adopted with the keep (its room too small for step 1 or 2) leaves the
        # budget as written: the keep is stored alone and „Budget prüfen“ fires (`kept_cut`)
        try:
            with conn.begin_nested():
                adopt_path(ctx, GoalPathAdopt(resolutions=data.resolutions), again=True)
        except BudgetCollisionError:
            raise
        except RuleViolationError:
            pass
    # the keeps in force after the write, from a fresh read of the answers (the call's kept
    # part was read before it); the usual months and the fixed payments do not move with it
    return kept_items(keeps_of(keep_rows(conn), today, inputs, r.fixed), r.proposal, r.fixed)


def _category(key: str, r) -> C:  # noqa: ANN001
    try:
        code = C(key)
    except ValueError:
        raise _refused(f"{key}: not a spending code") from None
    overrides = r.levers.budget_class_overrides
    if FB.category_of(code, overrides, r.codes) != code or code is C.UNCATEGORIZED:
        raise _refused(f"{key}: not a budget category")
    return code


def _uuid(key: str) -> UUID:
    try:
        return UUID(key)
    except ValueError:
        raise _refused(f"{key}: not a fixed payment's key") from None


def _plan_wrote_budget(row: HouseholdScenario | None) -> bool:
    """The budget in force is the one the adopted plan wrote (services.goal `_still_written`)."""
    from .goal import _still_written

    return row is not None and row.levers.goal_path is not None and _still_written(row.levers)


def _category_cut(row: HouseholdScenario | None, proposal: BudgetProposal | None, code: C) -> bool:
    """The saved budget holds the category below its usual month."""
    budget = None if row is None else row.levers.budget
    if budget is None or proposal is None:
        return False
    usual = {c.key: c.usual for c in proposal.categories}
    amount = budget.amounts.get(code)
    return amount is not None and code in usual and amount < usual[code]


def _fixed_cut(row: HouseholdScenario | None, key: UUID) -> bool:
    """The saved budget cancels the fixed payment."""
    budget = None if row is None else row.levers.budget
    return budget is not None and any(f.key == key and f.cancelled for f in budget.fixed)
