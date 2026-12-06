"""Planned future events in the month walk (docs/phases/phase-10.md §7.25, D362–D365).
Fixture: tests/fixtures/phase10/future_events.yaml.

The lever `events` (HouseholdLevers.events) holds four kinds. Each becomes what the month
function and the walk already read, so every screen that reads the walk follows (D362):

- **parental_leave** (Elternzeit): in each month of the leave the income changes by
  −lost_net + Elterngeld (Elterngeld only in the first `months_per_parent` months of the leave,
  §4 Abs. 4 BEEG, rules/plan/benefits.yaml); the new child's Kindergeld is an income change of
  +kindergeld from `kindergeld_from` for `kindergeld_months` months (§66 Abs. 2, §32 Abs. 3 EStG).
  The leave month's gap is max(0, lost_net − Elterngeld − Kindergeld in force).
- **purchase** (Große Anschaffung): a one-off of −amount in its month, paid from the reserve or
  the investments as §7.17 (f) pays a one-off; `prepare`: its gap is the amount, in its month.
- **pay_change** (Gehaltsänderung): an income change of `monthly_net` from its month, no end.
- **new_cost** (Neue laufende Kosten): an income-side deduction of −amount a month from its
  month, no end; a cost on a need-class code raises the reserve target from that month by
  amount × the reserve target's months (D365).

Only events that are a period with less income (a leave) or a purchase `prepare` are prepared
(D364). A month at or before the newest closed one is measured, so it carries no gap and no
change (as `month_at` ignores it for an income change).

**The preparation (D364), per prepared event in the order of its first gap month (a tie in the
list's order), each step only for what the one before leaves:**

(a) Saved month by month from the first walked month to the month before the event's first
    gap, each month min(the month's room left, cent(need left ÷ months left)); a month's room
    is the walk month's „Anlegbar“ less the continuing savings plans (never below 0), computed
    with every prepared event covered, less what an earlier event already takes from it.
(b) What (a) leaves is set aside at once, in the first walked month, from the money above the
    reserve target at the walk's start (the part not yet taken by an earlier event).
(c) What (b) leaves the reserve pays in the event's months: the walk sees it as a month without
    enough income („Notfallmodus“, D339) and refills the reserve afterwards. Statically, at
    most the reserve at the start up to its target (less what an earlier event takes).
(d) What (c) leaves is `missing`.

What (a) and (b) set aside („covered“) lies beside the reserve, not in it (the walk's
set-aside row): (a)'s months move it there out of the month's money, (b) out of the reserve
row in the first month, and each gap month takes from it the covered part of its gap, in the
gap months' order, so the month's income reads as without the event as far as it is covered.

Pure: no I/O.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.plan import (
    EventPaidFrom,
    HouseholdLevers,
    IncomeChange,
    IncomeChangeNote,
    OneOff,
    OneOffPaidFrom,
    PlannedEvent,
    PlannedEventKind,
)

from .benefits import elterngeld_months, kindergeld_months
from .levers import MonthBasis, add_months, months, months_after
from .surplus import ZERO

K = PlannedEventKind


def _cent(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), ROUND_HALF_UP)


@dataclass(frozen=True)
class LeaveMonth:
    """One month of a parental leave after the newest closed month."""

    month: str
    lost: Decimal  # the net pay that stops
    elterngeld: Decimal
    kindergeld: Decimal  # the new child's Kindergeld in force that month
    gap: Decimal  # max(0, lost − Elterngeld − Kindergeld)


def leave_months(event: PlannedEvent, newest: str) -> list[LeaveMonth]:
    """The leave's months after `newest`, each with its figures (the module doc)."""
    assert event.kind is K.PARENTAL_LEAVE and event.to_month is not None
    lost = event.lost_net or ZERO
    paid = elterngeld_months(int(event.from_month[:4])) or 12
    out: list[LeaveMonth] = []
    for i in range(months_after(event.from_month, event.to_month) + 1):
        month = add_months(event.from_month, i)
        if month <= newest:
            continue
        eg = (event.elterngeld or ZERO) if i < paid else ZERO
        kg = _kindergeld_in(event, month)
        out.append(LeaveMonth(month, lost, eg, kg, max(ZERO, lost - eg - kg)))
    return out


def _kindergeld_in(event: PlannedEvent, month: str) -> Decimal:
    if event.kindergeld is None or event.kindergeld_from is None:
        return ZERO
    last = add_months(event.kindergeld_from, kindergeld_months() - 1)
    return event.kindergeld if event.kindergeld_from <= month <= last else ZERO


def prepared(event: PlannedEvent) -> bool:
    """D364: the events the app prepares for: a leave, a purchase paid `prepare`."""
    return event.kind is K.PARENTAL_LEAVE or (
        event.kind is K.PURCHASE and event.paid_from is EventPaidFrom.PREPARE
    )


def gaps(event: PlannedEvent, newest: str) -> list[tuple[str, Decimal]]:
    """The prepared event's gap per month after `newest`, months with a gap only, in order."""
    if event.kind is K.PARENTAL_LEAVE:
        return [(m.month, m.gap) for m in leave_months(event, newest) if m.gap > 0]
    if prepared(event) and event.from_month > newest:
        assert event.amount is not None
        return [(event.from_month, event.amount)]
    return []


@dataclass(frozen=True)
class EventPrep:
    """One prepared event's preparation (D364)."""

    index: int  # its place in the lever `events`
    start: str  # its first gap month
    need: Decimal
    saves: tuple[tuple[str, Decimal], ...]  # (a): the months with a set-aside, in order
    from_above: Decimal  # (b)
    from_reserve: Decimal  # (c)
    missing: Decimal  # (d)

    @property
    def saved(self) -> Decimal:
        return sum((a for _, a in self.saves), ZERO)

    @property
    def covered(self) -> Decimal:
        """What lies beside the reserve for it: (a) + (b)."""
        return self.saved + self.from_above


def prepare(
    events: Sequence[PlannedEvent],
    newest: str,
    room: Mapping[str, Decimal],
    above: Decimal,
    reserve: Decimal,
) -> list[EventPrep]:
    """(a)–(d) of the module doc for each prepared event with a gap. `room`: each walk month's
    room (Anlegbar less the continuing plans, ≥ 0); `above`: the reserve above its target at
    the walk's start; `reserve`: the reserve at the start up to its target."""
    first = add_months(newest, 1)
    left = dict(room)
    above_left = max(ZERO, above)
    reserve_left = max(ZERO, reserve)
    order = sorted(
        ((gaps(e, newest), i) for i, e in enumerate(events) if prepared(e)),
        key=lambda item: (item[0][0][0] if item[0] else "9999-99", item[1]),
    )
    out: list[EventPrep] = []
    for g, index in order:
        if not g:
            continue
        start = g[0][0]
        need = sum((a for _, a in g), ZERO)
        n = months_after(first, start)  # the months from the first walked one to the start
        saves: list[tuple[str, Decimal]] = []
        need_left = need
        for i in range(max(0, n)):
            month = add_months(first, i)
            share = _cent(need_left / (n - i))
            amount = min(max(ZERO, left.get(month, ZERO)), share, need_left)
            if amount > 0:
                saves.append((month, amount))
                left[month] = left.get(month, ZERO) - amount
                need_left -= amount
        from_above = min(need_left, above_left)
        above_left -= from_above
        need_left -= from_above
        from_reserve = min(need_left, reserve_left)
        reserve_left -= from_reserve
        out.append(
            EventPrep(
                index=index,
                start=start,
                need=need,
                saves=tuple(saves),
                from_above=from_above,
                from_reserve=from_reserve,
                missing=need_left - from_reserve,
            )
        )
    return out


@dataclass(frozen=True)
class Expanded:
    """The events as the month function and the walk read them."""

    income_changes: tuple[IncomeChange, ...]
    one_offs: tuple[OneOff, ...]
    uses: Mapping[str, Decimal]  # what the set-aside row pays into each month
    steps: Mapping[str, Decimal]  # the reserve target's rise from a month (D365)


def _runs(amounts: Sequence[tuple[str, Decimal]]) -> list[IncomeChange]:
    """Consecutive months with the same amount as one income change each (the amounts ≠ 0)."""
    out: list[IncomeChange] = []
    for month, amount in amounts:
        if amount == 0:
            continue
        prev = out[-1] if out else None
        if (
            prev is not None
            and prev.monthly_net == amount
            and prev.to_month is not None
            and add_months(prev.to_month, 1) == month
        ):
            out[-1] = prev.model_copy(update={"to_month": month})
        else:
            out.append(
                IncomeChange(
                    monthly_net=amount,
                    from_month=month,
                    to_month=month,
                    note_code=IncomeChangeNote.PARENTAL_LEAVE,
                )
            )
    return out


def expand(
    events: Sequence[PlannedEvent],
    newest: str,
    covered: Mapping[int, Decimal],
    is_need: Callable[[AllocationCategory], bool],
    target_months: Decimal,
) -> Expanded:
    """The events as income changes, one-offs, the set-aside row's payments and the target's
    rises (the module doc). `covered`: per event index what lies beside the reserve for it; it
    pays the event's gap months in order, each up to its gap."""
    changes: list[IncomeChange] = []
    one_offs: list[OneOff] = []
    uses: dict[str, Decimal] = {}
    steps: dict[str, Decimal] = {}

    def use(month: str, amount: Decimal) -> None:
        if amount > 0:
            uses[month] = uses.get(month, ZERO) + amount

    for index, e in enumerate(events):
        cover = covered.get(index, ZERO)
        if e.kind is K.PARENTAL_LEAVE:
            per_month: list[tuple[str, Decimal]] = []
            for m in leave_months(e, newest):
                paid = min(m.gap, cover)
                cover -= paid
                use(m.month, paid)
                per_month.append((m.month, -m.lost + m.elterngeld + paid))
            changes += _runs(per_month)
            if e.kindergeld is not None and e.kindergeld_from is not None and e.kindergeld > 0:
                changes.append(
                    IncomeChange(
                        monthly_net=e.kindergeld,
                        from_month=e.kindergeld_from,
                        to_month=add_months(e.kindergeld_from, kindergeld_months() - 1),
                        note_code=IncomeChangeNote.PARENTAL_LEAVE,
                    )
                )
        elif e.kind is K.PURCHASE:
            assert e.amount is not None
            paid = min(e.amount, cover) if prepared(e) else ZERO
            use(e.from_month, paid)
            rest = e.amount - paid
            if rest > 0:
                one_offs.append(
                    OneOff(
                        month=e.from_month,
                        amount=-rest,
                        label=e.label,
                        paid_from=OneOffPaidFrom.INVESTMENTS
                        if e.paid_from is EventPaidFrom.INVESTMENTS
                        else None,
                    )
                )
        elif e.kind is K.PAY_CHANGE:
            assert e.monthly_net is not None
            if e.monthly_net != 0:
                changes.append(
                    IncomeChange(
                        monthly_net=e.monthly_net,
                        from_month=e.from_month,
                        note_code=IncomeChangeNote.JOB_CHANGE,
                    )
                )
        else:
            assert e.amount is not None and e.code is not None
            changes.append(IncomeChange(monthly_net=-e.amount, from_month=e.from_month))
            if is_need(e.code):
                month = max(e.from_month, add_months(newest, 1))
                steps[month] = steps.get(month, ZERO) + _cent(e.amount * target_months)
    return Expanded(tuple(changes), tuple(one_offs), uses, steps)


@dataclass(frozen=True)
class Preparation:
    """What the walk reads (rules.plan.projection): the set-aside row's inflows (`saves` by
    month from the month's money, `lump` from the reserve row in the first walked month) and
    outflows (`uses`), and the reserve target's rises (`steps`, from their month on)."""

    events: tuple[EventPrep, ...] = ()
    saves: Mapping[str, Decimal] | None = None
    lump: Decimal = ZERO
    uses: Mapping[str, Decimal] | None = None
    steps: Mapping[str, Decimal] | None = None

    def save(self, month: str) -> Decimal:
        return (self.saves or {}).get(month, ZERO)

    def use(self, month: str) -> Decimal:
        return (self.uses or {}).get(month, ZERO)

    def step_until(self, month: str) -> Decimal:
        """The target's rise in force in `month`."""
        return sum((a for m, a in (self.steps or {}).items() if m <= month), ZERO)


def preparation(preps: Sequence[EventPrep], expanded: Expanded) -> Preparation:
    saves: dict[str, Decimal] = {}
    for p in preps:
        for month, amount in p.saves:
            saves[month] = saves.get(month, ZERO) + amount
    return Preparation(
        events=tuple(preps),
        saves=saves,
        lump=sum((p.from_above for p in preps), ZERO),
        uses=dict(expanded.uses),
        steps=dict(expanded.steps),
    )


def walked_levers(
    levers: HouseholdLevers,
    basis: MonthBasis,
    flat_years: Mapping[int, Decimal] | None,
    continuing: Decimal,
    above: Decimal,
    reserve: Decimal,
    is_need: Callable[[AllocationCategory], bool],
) -> tuple[HouseholdLevers, Preparation | None]:
    """The levers the month function and the walk read with the planned events in (their income
    changes and one-offs after the stored ones) and the events' preparation: each month's room
    is its „Anlegbar“ with every prepared event covered, less the `continuing` savings plans
    (never below 0); `above` and `reserve` as `prepare` reads them. The levers unchanged and
    None without an event, so every answer is the one before."""
    events = levers.events
    if not events:
        return levers, None
    newest = basis.newest_closed

    def walked(expanded: Expanded) -> HouseholdLevers:
        return levers.model_copy(
            update={
                "income_changes": [*levers.income_changes, *expanded.income_changes],
                "one_offs": [*levers.one_offs, *expanded.one_offs],
            }
        )

    target_months = levers.reserve_target_months
    needs = {
        i: sum((a for _, a in gaps(e, newest)), ZERO) for i, e in enumerate(events) if prepared(e)
    }
    full = walked(expand(events, newest, needs, is_need, target_months))
    starts = [g[0][0] for e in events if (g := gaps(e, newest))]
    room: dict[str, Decimal] = {}
    if starts:
        span = months_after(newest, max(starts))
        for m in months(basis, span, flat_years, full.income_changes, full.one_offs):
            room[m.month] = max(ZERO, m.investable - continuing)
    preps = prepare(events, newest, room, above, reserve)
    actual = expand(events, newest, {p.index: p.covered for p in preps}, is_need, target_months)
    return walked(actual), preparation(preps, actual)
