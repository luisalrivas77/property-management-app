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

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection, func, insert, select

from hausbuch.db.tables import payee_name as name_table
from hausbuch.rules.recurring.names import Named, NameRow, Names, same_name
from hausbuch.rules.recurring.series import payee_group_list, payee_key
from hausbuch.schemas.bank import Transaction
from hausbuch.schemas.budget import (
    BudgetFixedPayment,
    BudgetKeepCover,
    BudgetKept,
    BudgetLineChange,
    BudgetNamedFixed,
    BudgetProposalFixed,
    BudgetTrigger,
    BudgetTriggerKind,
    BudgetView,
    FixedBudgetView,
)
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
    and per the tables' versions. Always reads the groups so `set_name` (.group) and the name
    job (.unnamed) work even before the first `payee_name` row exists."""

    def read(conn: Connection) -> Names:
        lines = inputs.part(("recurring",), lambda c: recurring_inputs(c, today)).lines
        groups = payee_group_list(lines, recurring_groups(inputs, today))
        return Names(groups, name_rows(conn))

    return inputs.part(("payee_names",), read)


def display_payee_names(inputs: PlanInputs, today: date) -> Names:
    """Display-only fast-path for `payee_names`: checks `payee_name` first and returns
    `Names((), ())` when empty so workspaces without saved names avoid loading recurring lines."""

    def read(conn: Connection) -> Names:
        rows = name_rows(conn)
        if not rows:
            return Names((), ())
        lines = inputs.part(("recurring",), lambda c: recurring_inputs(c, today)).lines
        groups = payee_group_list(lines, recurring_groups(inputs, today))
        return Names(groups, rows)

    return inputs.part(("payee_names_display",), read)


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
    return named_payments(recurring_found(inputs, today), display_payee_names(inputs, today))


def _series_key_map(series: Sequence[RecurringSeries]) -> dict[UUID, str]:
    out: dict[UUID, str] = {}
    for s in series:
        if s.sources:
            out[s.sources[0]] = s.key
        elif s.lines:
            out[s.lines[0].allocation_id] = s.key
    return out


def _resolve_fixed(
    fixed_key: UUID | None,
    label: str | None,
    key_of: Mapping[UUID, str],
    names: Names,
) -> Named | None:
    if fixed_key is not None:
        found = names.of_key(key_of.get(fixed_key))
        if found is not None:
            return found
    return names.of_text(label, None) if label else None


def _named_proposal_fixed(
    rows: Sequence[BudgetProposalFixed], key_of: Mapping[UUID, str], names: Names
) -> list[BudgetProposalFixed]:
    return [
        f
        if (found := _resolve_fixed(f.key, f.label, key_of, names)) is None
        else f.model_copy(update=_named(found))
        for f in rows
    ]


def _named_covers(
    covers: Sequence[BudgetKeepCover], key_of: Mapping[UUID, str], names: Names
) -> list[BudgetKeepCover]:
    out: list[BudgetKeepCover] = []
    for c in covers:
        if c.fixed_key is None:
            out.append(c)
            continue
        found = _resolve_fixed(c.fixed_key, c.label, key_of, names)
        out.append(c if found is None else c.model_copy(update={"name": found.name}))
    return out


def _named_kept(
    rows: Sequence[BudgetKept], key_of: Mapping[UUID, str], names: Names
) -> list[BudgetKept]:
    out: list[BudgetKept] = []
    for k in rows:
        update: dict[str, object] = {}
        if k.fixed_key is not None:
            update.update(_named(_resolve_fixed(k.fixed_key, k.label, key_of, names)))
        if k.covered_by:
            update["covered_by"] = _named_covers(k.covered_by, key_of, names)
        out.append(k if not update else k.model_copy(update=update))
    return out


def _named_triggers(
    triggers: Sequence[BudgetTrigger],
    key_of: Mapping[UUID, str],
    label_key: Mapping[str, str],
    names: Names,
) -> list[BudgetTrigger]:
    out: list[BudgetTrigger] = []
    for t in triggers:
        if t.kind is BudgetTriggerKind.FIXED_MERGED:
            merged = (
                (names.of_text(t.label, None) or names.of_key(label_key.get(t.label)))
                if t.label
                else None
            )
            out.append(t if merged is None else t.model_copy(update={"name": merged.name}))
            continue
        if t.key is None:
            out.append(t)
            continue
        found = _resolve_fixed(t.key, t.label, key_of, names)
        out.append(t if found is None else t.model_copy(update={"name": found.name}))
    return out


def _named_changes_with_maps(
    changes: Sequence[BudgetLineChange],
    key_of: Mapping[UUID, str],
    label_key: Mapping[str, str],
    names: Names,
) -> list[BudgetLineChange]:
    out: list[BudgetLineChange] = []
    for c in changes:
        if c.fixed_key is None:
            out.append(c)
            continue
        update = _named(_resolve_fixed(c.fixed_key, c.label, key_of, names))
        if c.merged_into:
            merged = names.of_text(c.merged_into, None) or names.of_key(
                label_key.get(c.merged_into)
            )
            if merged is not None:
                update["merged_into_name"] = merged.name
        out.append(c if not update else c.model_copy(update=update))
    return out


def named_budget_changes(
    changes: Sequence[BudgetLineChange],
    series: Sequence[RecurringSeries],
    names: Names,
) -> list[BudgetLineChange]:
    """`BudgetLineChange` rows with saved payee names on fixed-payment lines (display only)."""
    if not names or not changes:
        return list(changes)
    key_of = _series_key_map(series)
    label_key = {s.label: s.key for s in series if s.label}
    return _named_changes_with_maps(changes, key_of, label_key, names)


def named_fixed_budget_view(
    view: FixedBudgetView,
    series: Sequence[RecurringSeries],
    names: Names,
) -> FixedBudgetView:
    """`FixedBudgetView` with saved payee names on every fixed row (display only)."""
    if not names:
        return view
    key_of = _series_key_map(series)
    label_key = {s.label: s.key for s in series if s.label}
    update: dict[str, object] = {}
    if view.proposal is not None:
        update["proposal"] = view.proposal.model_copy(
            update={"fixed": _named_proposal_fixed(view.proposal.fixed, key_of, names)}
        )
    if view.saved is not None:
        update["saved"] = view.saved.model_copy(
            update={"fixed": _named_proposal_fixed(view.saved.fixed, key_of, names)}
        )
    if view.sides is not None:
        update["sides"] = view.sides.model_copy(
            update={
                "proposal_changes": _named_changes_with_maps(
                    view.sides.proposal_changes, key_of, label_key, names
                ),
                "saved_changes": _named_changes_with_maps(
                    view.sides.saved_changes, key_of, label_key, names
                ),
            }
        )
    if view.kept:
        update["kept"] = _named_kept(view.kept, key_of, names)
    if view.triggers:
        update["triggers"] = _named_triggers(view.triggers, key_of, label_key, names)
    return view if not update else view.model_copy(update=update)


def named_transactions(
    conn: Connection, lines: Sequence[Transaction], today: date | None = None
) -> list[Transaction]:
    """Transactions with their saved payee name (display only; raw bank text stays intact)."""
    if not lines:
        return list(lines)
    day = today or datetime.now(LOCAL_TIME_ZONE).date()
    names = display_payee_names(PlanInputs(conn, day), day)
    if not names:
        return list(lines)
    out: list[Transaction] = []
    for line in lines:
        found = names.of_text(line.counterparty_name, line.purpose)
        out.append(
            line
            if found is None
            else line.model_copy(
                update={"payee_name": found.name, "payee_name_source": found.source}
            )
        )
    return out


def named_transaction(
    conn: Connection, line: Transaction, today: date | None = None
) -> Transaction:
    """One transaction with its saved payee name (display only)."""
    return named_transactions(conn, [line], today)[0]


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
    "display_payee_names",
    "name_rows",
    "named_budget_changes",
    "named_fixed",
    "named_fixed_budget_view",
    "named_payment",
    "named_payments",
    "named_transaction",
    "named_transactions",
    "payee_names",
    "recurring_named",
    "set_name",
    "store_ai",
]
