"""Every payee has a name (docs/phases/phase-10.md §7.55 3, D660; migration 0074).

- **Read** (`payee_names`): the joined payee groups of the household's spending lines (the
  lines GET /household/recurring reads, rules.recurring.series `payee_group_list`) and every
  `payee_name` row, in one read each, kept per call and per the tables' versions (the part
  `payee_names`); rules.recurring.names decides which name counts (a person's over the AI's).
- **Where it shows**: the series of GET /household/recurring and the Budget's fixed payments
  (`name`, `name_source`, and the Budget line's `fixed_named`, the rows of one name as one), and
  the payments of a spending list (`GroupPayment.name`). Additive only; no figure changes.
- **A person's name** (`set_name`, POST /household/payee-names): on a payee group named by a
  series' or payment's payee key, or by one of its payments; stored under the group's key with
  `source` person and the member, and the event household.payee_named. Confirming the AI's
  suggestion is the same write with its name.
- **The AI's suggestion** (`store_ai`, from jobs.payee_names): one row with `source` ai and its
  ai_call, never over a person's name (rules.recurring.names reads a person's first anyway).
"""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection, func, insert, select

from hausbuch.db.tables import payee_name as name_table
from hausbuch.rules.recurring.names import Named, NameRow, Names, same_name
from hausbuch.rules.recurring.series import payee_group_list, payee_key
from hausbuch.schemas.budget import BudgetFixedPayment, BudgetNamedFixed, BudgetView
from hausbuch.schemas.events import EventType, PayeeNamedEvent
from hausbuch.schemas.health import GroupPayment, NameSource
from hausbuch.schemas.recurring import (
    PayeeNameRead,
    PayeeNameSet,
    RecurringPayments,
    RecurringSeries,
)

from .allocations import user_id
from .context import CommandContext
from .documents import LOCAL_TIME_ZONE
from .errors import NotFoundError
from .events import append_event
from .plan_inputs import PlanInputs
from .recurring import payee_texts, recurring_found, recurring_groups, recurring_inputs

ZERO = Decimal("0.00")


def name_rows(conn: Connection) -> list[NameRow]:
    """Every stored name answer, in one read."""
    n = name_table.c
    return [
        NameRow(key=r.key, name=r.name, source=NameSource(r.source), set_at=r.set_at)
        for r in conn.execute(select(n.key, n.name, n.source, n.set_at))
    ]


def payee_names(inputs: PlanInputs, today: date) -> Names:
    """The names in force over the household's payee groups (see the module), kept per call
    and per the tables' versions."""

    def read(conn: Connection) -> Names:
        lines = inputs.part(("recurring",), lambda c: recurring_inputs(c, today)).lines
        groups = payee_group_list(lines, recurring_groups(inputs, today))
        return Names(groups, name_rows(conn))

    return inputs.part(("payee_names",), read)


def _named(found: Named | None) -> dict[str, object]:
    if found is None:
        return {}
    return {"name": found.name, "name_source": found.source}


def named_series(series: RecurringSeries, names: Names) -> RecurringSeries:
    found = names.of_key(series.key)
    lines = [named_payment(p, names) for p in series.lines]
    return series.model_copy(update={**_named(found), "lines": lines})


def named_payment[P: GroupPayment](payment: P, names: Names) -> P:
    found = names.of_text(payment.payee, payment.purpose)
    return payment if found is None else payment.model_copy(update=_named(found))


def named_payments(payments: RecurringPayments, names: Names) -> RecurringPayments:
    """GET /household/recurring with each series' and payment's name."""
    return payments.model_copy(
        update={
            "series": [named_series(s, names) for s in payments.series],
            "hidden": [named_series(s, names) for s in payments.hidden],
        }
    )


def recurring_named(conn: Connection, today: date) -> RecurringPayments:
    """GET /household/recurring: services.recurring's kept series with their names."""
    inputs = PlanInputs(conn, today)
    return named_payments(recurring_found(inputs, today), payee_names(inputs, today))


def named_fixed(view: BudgetView, series: Sequence[RecurringSeries], names: Names) -> BudgetView:
    """The Budget's fixed payments with their names, and each line's `fixed_named` (the rows
    of one name as one row, largest monthly first). A row's series is the
    one whose oldest payment is its key (BudgetFixedPayment.key)."""
    key_of = {s.sources[0]: s.key for s in series if s.sources}
    lines = []
    for line in view.lines:
        if line.fixed is None:
            lines.append(line)
            continue
        fixed = [f.model_copy(update=_named(names.of_key(key_of.get(f.key)))) for f in line.fixed]
        lines.append(line.model_copy(update={"fixed": fixed, "fixed_named": _joined(fixed)}))
    return view.model_copy(update={"lines": lines})


def _joined(fixed: Sequence[BudgetFixedPayment]) -> list[BudgetNamedFixed]:
    rows: dict[str, BudgetNamedFixed] = {}
    for f in fixed:
        shown = f.name or f.label
        key = same_name(shown)
        held = rows.get(key)
        if held is None:
            rows[key] = BudgetNamedFixed(
                name=shown, name_source=f.name_source, keys=[f.key], monthly=f.monthly, mean=f.mean
            )
        else:
            rows[key] = held.model_copy(
                update={
                    "keys": [*held.keys, f.key],
                    "monthly": held.monthly + f.monthly,
                    "mean": held.mean + f.mean,
                }
            )
    # largest monthly first, as `fixed` (a stable sort: ties keep `fixed`'s order)
    return sorted(rows.values(), key=lambda r: -r.monthly)


def _store(
    ctx: CommandContext, key: str, name: str, source: NameSource, ai_call_id: UUID | None
) -> UUID:
    row_id = ctx.conn.execute(
        insert(name_table)
        .values(
            workspace_id=ctx.workspace_id,
            key=key,
            name=name,
            source=source.value,
            set_by=user_id(ctx) if source is NameSource.PERSON else None,
            ai_call_id=ai_call_id,
            set_at=func.clock_timestamp(),
        )
        .returning(name_table.c.id)
    ).scalar_one()
    append_event(ctx, EventType.HOUSEHOLD_PAYEE_NAMED, row_id, PayeeNamedEvent(source=source))
    return row_id


def set_name(ctx: CommandContext, data: PayeeNameSet) -> PayeeNameRead:
    """POST /household/payee-names (the module): a member's name on a payee group, named by a
    payee key of the group or by one of its payments; NotFoundError for a key or payment no
    group of the household's spending holds."""
    today = ctx.now.astimezone(LOCAL_TIME_ZONE).date()
    names = payee_names(PlanInputs(ctx.conn, today), today)
    if data.allocation_id is not None:
        text = payee_texts(ctx.conn, [data.allocation_id]).get(data.allocation_id)
        group = None if text is None else names.group(payee_key(*text))
        if group is None:
            raise NotFoundError("payee", data.allocation_id)
    else:
        group = names.group(data.key)
        if group is None:  # the key is the payee's words: never in an error or a log
            raise NotFoundError("payee", UUID(int=0))
    name = data.name.strip()
    _store(ctx, group.key, name, NameSource.PERSON, None)
    return PayeeNameRead(key=group.key, name=name, name_source=NameSource.PERSON)


def store_ai(ctx: CommandContext, key: str, name: str, ai_call_id: UUID) -> UUID:
    """The AI's suggestion for a payee group (jobs.payee_names), with its call."""
    return _store(ctx, key, name, NameSource.AI, ai_call_id)


__all__ = [
    "name_rows",
    "named_fixed",
    "named_payment",
    "named_payments",
    "payee_names",
    "recurring_named",
    "set_name",
    "store_ai",
]
