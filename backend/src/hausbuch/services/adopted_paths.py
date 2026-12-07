"""The history of adopted goal paths (docs/phases/phase-10.md §7.27, D378), read, not stored.

Every save of the default household scenario is a new row (D248, append-only), so the rows hold
every path the household adopted (the lever `goal_path`) with the levers of its day. One read of
the default rows, selecting only the JSON fields needed (never the path's walk of up to 481
months), taken along the chain of `supersedes_id` from the default row in force back to the
first row or a withdrawn one: the newest run of rows holding a path, split into adopted paths
where the path's day, monthly amount, „Anlegbar“, extra or state changes. A row without a path
ends the run before it.

Each adopted path carries the split of its adopting row (the lever `investment_split`, else the
path's own) and that row's one-offs, events and income changes (None when they no longer
validate, an old row's shape), which Ziel's reason line compares with today's (§7.27 (a)).
Read only; kept per data version as the part `adopted_paths` (services.read_tables).
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import Connection, select

from hausbuch.db.tables import household_scenario as scenario_table
from hausbuch.rules.goal.path import PlannedItems
from hausbuch.schemas.plan import (
    GoalPathLever,
    IncomeChange,
    InvestmentSplit,
    OneOff,
    PlannedEvent,
)

_ONE_OFFS = TypeAdapter(list[OneOff])
_EVENTS = TypeAdapter(list[PlannedEvent])
_INCOME = TypeAdapter(list[IncomeChange])
_SPLIT = TypeAdapter(InvestmentSplit | None)


@dataclass(frozen=True)
class AdoptedPath:
    adopted_on: date
    monthly: Decimal
    split: InvestmentSplit | None
    items: PlannedItems | None
    key: tuple  # the figures that tell two adopted paths apart (`_identity`)

    def same(self, lever: GoalPathLever) -> bool:
        """Whether `lever` is this adopted path."""
        return self.key == _identity(
            lever.adopted_on.isoformat(),
            lever.monthly,
            lever.anlegbar,
            lever.extra,
            lever.state.value,
        )


def _identity(day: Any, monthly: Any, anlegbar: Any, extra: Any, state: Any) -> tuple:
    def dec(value: Any) -> Decimal | None:
        return None if value is None else Decimal(str(value)).normalize()

    return (str(day), dec(monthly), dec(anlegbar), dec(extra), str(state))


def adopted_paths(conn: Connection) -> list[AdoptedPath]:
    """The newest run of adopted paths, oldest first; the last is the path in force when the
    default row in force holds one. Empty without one. The rows are taken along the chain of
    `supersedes_id` back from the default row in force (the newest when two are, as
    services.household_scenarios `default_scenario` picks it), so rows saved in the same
    instant keep their order and another chain's rows are never read as this one's."""
    hs = scenario_table.c
    path = hs.levers["goal_path"]
    rows = conn.execute(
        select(
            hs.id,
            hs.supersedes_id,
            hs.withdrawn,
            path["adopted_on"].astext.label("adopted_on"),
            path["monthly"].astext.label("monthly"),
            path["anlegbar"].astext.label("anlegbar"),
            path["extra"].astext.label("extra"),
            path["state"].astext.label("state"),
            path["investment_split"].label("path_split"),
            hs.levers["investment_split"].label("split"),
            hs.levers["one_offs"].label("one_offs"),
            hs.levers["events"].label("events"),
            hs.levers["income_changes"].label("income_changes"),
        )
        .where(hs.is_default.is_(True))
        .order_by(hs.created_at.desc(), hs.id)
    ).all()
    by_id = {row.id: row for row in rows}
    superseded = {row.supersedes_id for row in rows if row.supersedes_id is not None}
    head = next((r for r in rows if r.id not in superseded and not r.withdrawn), None)
    chain: list[Any] = []
    seen: set = set()
    row = head
    while row is not None and row.id not in seen and not row.withdrawn:
        seen.add(row.id)
        chain.append(row)
        row = by_id.get(row.supersedes_id)
    out: list[AdoptedPath] = []
    last: tuple | None = None
    for row in reversed(chain):
        if row.adopted_on is None:
            out, last = [], None
            continue
        key = _identity(row.adopted_on, row.monthly, row.anlegbar, row.extra, row.state)
        if key == last:
            continue
        last = key
        out.append(
            AdoptedPath(
                adopted_on=date.fromisoformat(row.adopted_on),
                monthly=Decimal(row.monthly),
                split=_split(row.split) or _split(row.path_split),
                items=_items(row),
                key=key,
            )
        )
    return out


def _split(value: Any) -> InvestmentSplit | None:
    try:
        return _SPLIT.validate_python(value)
    except ValidationError:
        return None


def _items(row: Any) -> PlannedItems | None:
    try:
        return PlannedItems(
            one_offs=tuple(_ONE_OFFS.validate_python(row.one_offs or [])),
            events=tuple(_EVENTS.validate_python(row.events or [])),
            income_changes=tuple(_INCOME.validate_python(row.income_changes or [])),
        )
    except ValidationError:
        return None


def adopting_items(history: list[AdoptedPath], lever: GoalPathLever) -> PlannedItems | None:
    """The one-offs, events and income changes of the row that adopted `lever` (the newest
    adopted path, when it is this one); None when it is not found."""
    if not history or not history[-1].same(lever):
        return None
    return history[-1].items
