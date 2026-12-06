"""The paths to the reserve target (docs/phases/phase-9.md §7.2, D246, D251). Fixture:
tests/fixtures/phase9/paths.yaml.

Rows: `reserve_first` (every plan paused), `pause:<plan>` for each of the four largest plans
(largest first, a tie in the plans' order), `as_is` (every plan continued); under the advice
mode `generic` only the first and the last. reserve(k) = reserve(k−1) + investable(k) − the
plans that continue, from the reserve at the end of the newest closed month. Phase 10 D343
(Luis, 5 Dec 2026: „Go with A“): each month goes through the walk's own
`projection.month_money` (D339's „Notfallmodus“): a month whose cash before the row's plans
does not cover them pauses the plans, then the wants, keeps no buffer, and the reserve pays
the rest; „im Monat“ and „ab <Monat>“ follow the same rule. `reached`: the
first month with reserve ≥ target; `used_up`: the first month below 0. A reserve already at its
target gives every row reached = the newest closed month and months_needed 0. Rows sorted by
`reached`, the rows never reached last, ties in the order above; no row is recommended. The
plans beyond the four largest have no row: `others` names them (the screen's „weitere“).

`flat_change` (phase 9 step 3): the first month whose flat result differs from the first plan
month's, with each path's amount from then on, for the screen's „ab Januar 2028: … im Monat“;
`holds_from` says whether that one month's figure holds from then on, else it is not shown.
"""

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol

from hausbuch.schemas.advice import AdviceMode
from hausbuch.schemas.plan import FlatChange, OneOff, Path, PathLater, PlanMonth

from .projection import month_money
from .surplus import ZERO

# the want part of a month (MonthBasis.wants); none without a saved budget
Wants = Callable[[str], Decimal]


def no_wants(_: str) -> Decimal:
    return ZERO


# Phase 10 §7.25, D364: what a month moves beside the reserve for planned events (the walk's
# set-aside row); none without a prepared event
no_aside = no_wants


SHOWN_PAUSES = 4


class Plan(Protocol):
    @property
    def key(self) -> str: ...

    @property
    def monthly(self) -> Decimal: ...


@dataclass(frozen=True)
class PathRows:
    rows: list[Path]
    others: list[str] = field(default_factory=list)  # plan keys without a pause row


def path_defs(
    plans: Sequence[Plan], mode: AdviceMode
) -> tuple[list[tuple[str, list[str]]], list[str]]:
    """The rows' keys with the plans each pauses, and the plans left without a row."""
    order = sorted(plans, key=lambda p: -p.monthly)  # stable: the plans' order on a tie
    shown = order[:SHOWN_PAUSES]
    defs = [("reserve_first", [p.key for p in order])]
    defs += [(f"pause:{p.key}", [p.key]) for p in shown]
    defs += [("as_is", [])]
    if mode is AdviceMode.GENERIC:
        defs = [defs[0], defs[-1]]
    return defs, [p.key for p in order[SHOWN_PAUSES:]]


def to_reserve(
    month: PlanMonth,
    plans: Decimal,
    one_offs: Sequence[OneOff] = (),
    wants: Wants = no_wants,
) -> Decimal:
    """What one month adds to a row's reserve with `plans` running on it (D343: through the
    walk's month_money). `one_offs`: the levers' one-offs when `month` carries them, none for
    a month without them, so a refund never reads as cash before the plans twice."""
    inflow, running, _ = month_money(month, one_offs, plans, wants(month.month))
    return inflow - running


def reserve_row(
    start: Decimal,
    months: Sequence[PlanMonth],
    plans: Decimal,
    one_offs: Sequence[OneOff] = (),
    wants: Wants = no_wants,
    aside: Wants = no_aside,
) -> Iterator[tuple[str, Decimal]]:
    """One row's reserve month by month from `start`, each month's value after it; `aside`:
    what the month sets aside for planned events (§7.25, D364), out of the row."""
    value = start
    for month in months:
        value += to_reserve(month, plans, one_offs, wants) - aside(month.month)
        yield month.month, value


def paths(
    start: Decimal,
    target: Decimal,
    plans: Sequence[Plan],
    months: Sequence[PlanMonth],
    newest_closed: str,
    mode: AdviceMode = AdviceMode.OWN_USE,
    steady: Sequence[PlanMonth] | None = None,
    one_offs: Sequence[OneOff] = (),
    wants: Wants = no_wants,
    aside: Wants = no_aside,
) -> PathRows:
    """Every path month by month over `months` (§7.1's, k = 1 … horizon); none recommended.

    `steady`: the same months without the one-offs. When given, „im Monat“
    (`to_reserve_first_month`) is taken from its first month, so a refund expected in the first
    plan month is not shown as the monthly rate; `reached`, `used_up` and
    `reserve_at_horizon` still run over `months`, one-offs included (PR #434 review B).
    `one_offs`: the one-offs inside `months` (D343: they never start „Notfallmodus“);
    `wants`: the want part of a month (MonthBasis.wants)."""
    if not months:
        raise ValueError("a path runs over at least one month")
    first, first_one_offs = (steady[0], ()) if steady else (months[0], one_offs)
    defs, others = path_defs(plans, mode)
    rows = []
    for key, paused in defs:
        continuing = sum((p.monthly for p in plans if p.key not in paused), ZERO)
        value = start
        reached = (newest_closed, 0) if start >= target else None
        used = None
        walked = reserve_row(start, months, continuing, one_offs, wants, aside)
        for k, (ym, value) in enumerate(walked, start=1):
            if reached is None and value >= target:
                reached = (ym, k)
            if used is None and value < 0:
                used = ym
        rows.append(
            Path(
                key=key,
                paused=paused,
                to_reserve_first_month=to_reserve(first, continuing, first_one_offs, wants),
                reached=reached[0] if reached else None,
                months_needed=reached[1] if reached else None,
                used_up=used,
                reserve_at_horizon=value,
            )
        )
    rows.sort(key=lambda r: (r.reached is None, r.reached or ""))
    return PathRows(rows=rows, others=others)


def holds_from(change: FlatChange, steady: Sequence[PlanMonth], one_offs: Sequence[OneOff]) -> bool:
    """Whether the later rate of `change` holds from its month on, as „ab <Monat>: … im Monat“
    says: no one-off after the change month, and every later month of `steady` (the months
    without one-offs) keeps the change month's income less spending (free − flat), so no
    income change starts or ends after it. The flat's own result may still move from year to
    year, as the projection gives it (PR #434 review B)."""
    if any(o.month > change.month for o in one_offs):
        return False
    at = next((m for m in steady if m.month == change.month), None)
    if at is None:
        return False
    return all(m.free - m.flat == at.free - at.flat for m in steady if m.month > change.month)


def flat_change(
    plans: Sequence[Plan],
    months: Sequence[PlanMonth],
    mean: Decimal,
    mode: AdviceMode = AdviceMode.OWN_USE,
    wants: Wants = no_wants,
) -> FlatChange | None:
    """The first month k > 1 whose flat result differs from month 1's, over `months` as §7.1
    gives them without one-offs (so a one-off month is never taken for the change), with what
    that month adds to each path's reserve (D343: through the walk's month_money); None when
    the flat's result never changes over the horizon."""
    if not months:
        return None
    before = months[0].flat
    change = next((m for m in months[1:] if m.flat != before), None)
    if change is None:
        return None
    defs, _ = path_defs(plans, mode)
    return FlatChange(
        month=change.month,
        flat=change.flat,
        before=before,
        before_is_mean=before == mean,
        paths=[
            PathLater(
                key=key,
                to_reserve=to_reserve(
                    change,
                    sum((p.monthly for p in plans if p.key not in paused), ZERO),
                    (),
                    wants,
                ),
            )
            for key, paused in defs
        ],
    )
