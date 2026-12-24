"""Planned future events (docs/phases/phase-10.md §7.25, D362–D368): GET /household-events,
POST /household-events/alone, POST /household-events/invest-months and the events view on
Durchspielen's preview.

The view is built from the plan's own computation (services.plan.plan_parts: the month function
with the events in, the preparation, the reserve at the newest closed month-end) and the people's
net pay (D366: the newest month of their current payslips, else their newest wage certificate ÷
its months). Every figure is the server's (D269); nothing here writes but `save_months`.
"""

from collections.abc import Sequence
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from sqlalchemy import Connection

from hausbuch.rules.goal.risks import split_amount
from hausbuch.rules.plan import benefits as BN
from hausbuch.rules.plan import events as E
from hausbuch.rules.plan import levers as L
from hausbuch.rules.plan.projection import ABOVE_TARGET_MONTHS
from hausbuch.schemas.employment import Payslip, ReturnInputKind, WageCertificate
from hausbuch.schemas.household_events import (
    AboveTarget,
    EventAlone,
    EventMonth,
    EventPerson,
    EventPreparation,
    EventProposals,
    EventRow,
    HouseholdEvents,
    LegacyKind,
    LegacyRow,
    MonthAmount,
    MonthRow,
    MonthRowKey,
    NetSource,
)
from hausbuch.schemas.plan import (
    HouseholdLevers,
    HouseholdPlan,
    HouseholdScenario,
    HouseholdScenarioCreate,
    IncomeChangeNote,
    PlanClass,
    PlannedEvent,
    PlannedEventKind,
)

from . import household_scenarios as scenarios
from .context import CommandContext
from .health import levers_one_off_codes
from .owners import list_owners
from .plan import PlanParts, plan_parts
from .plan_inputs import PlanInputs
from .return_inputs import current_rows

ZERO = Decimal("0.00")
K = PlannedEventKind
SOCIAL = (
    "income_tax",
    "soli",
    "church_tax",
    "pension_employee",
    "health_employee",
    "care_employee",
    "unemployment_employee",
)


def _cent(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), ROUND_HALF_UP)


# --- People and their net pay (D366) -----------------------------------------------------------


def people(conn: Connection, today: date) -> list[EventPerson]:
    """Every owner with the net pay the app knows: the newest month of the current payslips (all
    employers of that month: gross less income tax, Soli, church tax and the four employee social
    contributions), else the newest wage certificate's same figures ÷ its months, else none."""
    rows = [
        r
        for r in current_rows(conn)
        if r.kind in (ReturnInputKind.PAYSLIP, ReturnInputKind.WAGE_CERTIFICATE)
    ]
    out: list[EventPerson] = []
    for owner in list_owners(conn):
        mine = [r for r in rows if r.owner_id == owner.id]
        net, source, month = _net(mine)
        out.append(
            EventPerson(
                owner_id=owner.id,
                name=owner.full_name,
                net_monthly=net,
                net_source=source,
                net_month=month,
                elterngeld=None if net is None else BN.elterngeld(net, today.year),
            )
        )
    return out


def _net(rows: Sequence) -> tuple[Decimal | None, NetSource | None, str | None]:
    slips = [r.value for r in rows if isinstance(r.value, Payslip)]
    if slips:
        newest = max(s.period_month for s in slips)
        net = sum(
            (
                s.gross.month - sum((getattr(s, f).month for f in SOCIAL), ZERO)
                for s in slips
                if s.period_month == newest
            ),
            ZERO,
        )
        return max(ZERO, net), NetSource.PAYSLIP, newest.strftime("%Y-%m")
    certificates = [r.value for r in rows if isinstance(r.value, WageCertificate)]
    if certificates:
        c = max(certificates, key=lambda c: c.period_to)
        months = (c.period_to.year - c.period_from.year) * 12 + (
            c.period_to.month - c.period_from.month + 1
        )
        taken = sum((getattr(c, f) for f in SOCIAL), ZERO) + c.church_tax_spouse
        net = _cent((c.gross - taken) / max(1, months))
        return max(ZERO, net), NetSource.WAGE_CERTIFICATE, c.period_to.strftime("%Y-%m")
    return None, None, None


# --- The view ------------------------------------------------------------------------------------


def _preparation(p: E.EventPrep) -> EventPreparation:
    return EventPreparation(
        start=p.start,
        need=p.need,
        saves=[MonthAmount(month=m, amount=a) for m, a in p.saves],
        saved=p.saved,
        monthly=max((a for _, a in p.saves), default=None),
        from_above=p.from_above,
        from_reserve=p.from_reserve,
        missing=p.missing,
    )


def _row(
    index: int,
    e: PlannedEvent,
    newest: str,
    names: dict[UUID, str],
    by_owner: dict[UUID, EventPerson],
    preps: dict[int, E.EventPrep],
) -> EventRow:
    monthly: Decimal | None = None
    once: Decimal | None = None
    months: int | None = None
    proposals: EventProposals | None = None
    if e.kind is K.PARENTAL_LEAVE:
        assert e.to_month is not None
        leave = E.leave_months(e, newest)
        monthly = -leave[0].gap if leave else ZERO
        months = L.months_after(e.from_month, e.to_month) + 1
        person = by_owner.get(e.owner_id) if e.owner_id is not None else None
        net = None if person is None else person.net_monthly
        # D366: Elterngeld from the person's net pay as the app knows it, else from the net pay
        # the household typed as what stops (the leave's own figure, never a guess)
        basis = e.lost_net if net is None else net
        year = int(e.from_month[:4])
        proposals = EventProposals(
            lost_net=net,
            elterngeld=None if basis is None else BN.elterngeld(basis, year),
            kindergeld=BN.kindergeld(int((e.kindergeld_from or e.from_month)[:4])),
        )
    elif e.kind is K.PURCHASE:
        once = -(e.amount or ZERO)
    elif e.kind is K.PAY_CHANGE:
        monthly = e.monthly_net
    else:
        monthly = -(e.amount or ZERO)
    prep = preps.get(index)
    return EventRow(
        index=index,
        event=e,
        owner_name=None if e.owner_id is None else names.get(e.owner_id),
        monthly=monthly,
        once=once,
        months=months,
        last_month=e.to_month,
        preparation=None if prep is None else _preparation(prep),
        proposals=proposals,
    )


def _legacy(levers: HouseholdLevers) -> list[LegacyRow]:
    out = [
        LegacyRow(
            kind=LegacyKind.INCOME_CHANGE,
            index=i,
            parental_leave=c.note_code is IncomeChangeNote.PARENTAL_LEAVE,
            from_month=c.from_month,
            to_month=c.to_month,
            monthly=c.monthly_net,
        )
        for i, c in enumerate(levers.income_changes)
    ]
    out += [
        LegacyRow(
            kind=LegacyKind.ONE_OFF,
            index=i,
            label=o.label,
            from_month=o.month,
            to_month=o.month,
            amount=o.amount,
        )
        for i, o in enumerate(levers.one_offs)
        if not o.from_return_estimate
    ]
    out += [
        LegacyRow(
            kind=LegacyKind.SPENDING_CHANGE,
            index=i,
            label=c.code.value,
            from_month=c.from_month,
            to_month=c.to_month,
            monthly=c.monthly,
        )
        for i, c in enumerate(levers.spending_changes)
    ]
    return out


def view(
    plan: HouseholdPlan,
    parts: PlanParts | None,
    levers: HouseholdLevers,
    persons: list[EventPerson],
    today: date,
) -> HouseholdEvents:
    """The events view for `levers` (the stored levers of the plan's row, or a draft's) on the
    plan computed for them (pure, the module doc)."""
    names = {p.owner_id: p.name for p in persons}
    by_owner = {p.owner_id: p for p in persons}
    sources = [s.url for s in BN.benefit_rules().sources]
    kg = BN.kindergeld(today.year)
    if parts is None or plan.newest_closed is None:
        return HouseholdEvents(
            events=[
                _row(i, e, "0000-00", names, by_owner, {}) for i, e in enumerate(levers.events)
            ],
            legacy=_legacy(levers),
            people=persons,
            kindergeld=kg,
            sources=sources,
        )
    newest = plan.newest_closed
    prepared = parts.prepared
    preps = {p.index: p for p in (prepared.events if prepared is not None else ())}
    rows = [_row(i, e, newest, names, by_owner, preps) for i, e in enumerate(levers.events)]
    set_aside_now = sum((p.from_above for p in preps.values()), ZERO)
    above = _above(plan, parts, levers, set_aside_now)
    by_month = {m.month: m for m in plan.months}
    return HouseholdEvents(
        newest_closed=newest,
        events=rows,
        legacy=_legacy(levers),
        people=persons,
        above=above,
        reserve_without_set_aside=(
            None if plan.reserve is None else plan.reserve.amount - set_aside_now
        ),
        set_aside_now=set_aside_now,
        months=_months(plan, parts, levers, preps, above, newest),
        saving_now=plan.months[0].investable if plan.months else None,
        saving_after=_saving_after(levers.events, newest, by_month),
        kindergeld=kg,
        sources=sources,
    )


def _above(
    plan: HouseholdPlan, parts: PlanParts, levers: HouseholdLevers, set_aside: Decimal
) -> AboveTarget:
    """D363 on the walk's start (the newest closed month-end's reserve and target)."""
    reserve = parts.reserve
    newest = plan.newest_closed
    assert newest is not None
    amount = max(ZERO, reserve.amount - reserve.target)
    to_invest = max(ZERO, amount - set_aside)
    months = levers.above_target_months or ABOVE_TARGET_MONTHS
    split = plan.investment_split.shares if plan.investment_split is not None else None
    per_month = _cent(to_invest / months)
    shares = (
        {}
        if split is None
        else {c: getattr(split, c.value) for c in (PlanClass.DEPOT, PlanClass.CRYPTO)}
    )
    return AboveTarget(
        reserve=reserve.amount,
        target=reserve.target,
        amount=amount,
        set_aside=set_aside,
        to_invest=to_invest,
        months=months,
        per_month=per_month,
        first_month=L.add_months(newest, 1) if to_invest > 0 else None,
        last_month=L.add_months(newest, months) if to_invest > 0 else None,
        by_class={PlanClass(k): v for k, v in split_amount(per_month, shares).items()},
        shares={c: share for c, share in shares.items() if share > 0},
    )


def _saving_after(
    events: Sequence[PlannedEvent], newest: str, by_month: dict
) -> MonthAmount | None:
    """The plan's „Anlegbar“ in the first month every event has started and every leave ended."""
    if not events:
        return None
    month = max(
        L.add_months(e.to_month, 1) if e.to_month is not None else e.from_month for e in events
    )
    month = max(month, L.add_months(newest, 1))
    at = by_month.get(month)
    return None if at is None else MonthAmount(month=month, amount=at.investable)


def _months(
    plan: HouseholdPlan,
    parts: PlanParts,
    levers: HouseholdLevers,
    preps: dict[int, E.EventPrep],
    above: AboveTarget,
    newest: str,
) -> list[EventMonth]:
    """Each month inside a prepared event within the plan's horizon (Monat, 33d frame 15)."""
    by_month = {m.month: m for m in plan.months}
    plans_by = {c: ZERO for c in (PlanClass.DEPOT, PlanClass.CRYPTO)}
    for p in plan.plans:
        plans_by[p.asset_class] = plans_by.get(p.asset_class, ZERO) + p.monthly
    plans_total = sum(plans_by.values(), ZERO)
    saves_by: dict[str, list[tuple[int, Decimal]]] = {}
    for p in preps.values():
        for m, a in p.saves:
            saves_by.setdefault(m, []).append((p.index, a))
    basis = parts.basis
    # the income without the cover (what the household really receives)
    raw = E.expand(levers.events, newest, {}, lambda _: False, levers.reserve_target_months)
    changes = [*levers.income_changes, *raw.income_changes]
    labels = {i: e.label for i, e in enumerate(levers.events)}
    out: list[EventMonth] = []
    for index, p in sorted(preps.items(), key=lambda item: (item[1].start, item[0])):
        e = levers.events[index]
        cover = p.covered
        gaps = dict(E.gaps(e, newest))
        if e.kind is K.PARENTAL_LEAVE:
            months = E.leave_months(e, newest)
            detail = {m.month: m for m in months}
            span = [m.month for m in months]
        else:
            detail = {}
            span = [e.from_month] if e.from_month > newest else []
        for month in span:
            paid = min(gaps.get(month, ZERO), cover)
            cover -= paid
            at = by_month.get(month)
            if at is None:
                continue
            income = basis.mean_income + sum(
                (
                    c.monthly_net
                    for c in changes
                    if c.from_month <= month and (c.to_month is None or month <= c.to_month)
                ),
                ZERO,
            )
            rows: list[MonthRow] = []
            leave = detail.get(month)
            if leave is not None:
                rest = income - leave.elterngeld - leave.kindergeld
                rows.append(MonthRow(key=MonthRowKey.INCOME_REST, amount=rest))
                if leave.elterngeld:
                    rows.append(MonthRow(key=MonthRowKey.ELTERNGELD, amount=leave.elterngeld))
                if leave.kindergeld:
                    rows.append(MonthRow(key=MonthRowKey.KINDERGELD, amount=leave.kindergeld))
            else:
                rows.append(MonthRow(key=MonthRowKey.INCOME_REST, amount=income))
            emergency = at.investable < plans_total
            saving = [
                MonthRow(key=MonthRowKey.PLAN, amount=a, asset_class=c)
                for c, a in plans_by.items()
                if a > 0
            ]
            asides = saves_by.get(month, [])
            saving += [
                MonthRow(key=MonthRowKey.SET_ASIDE, amount=a, event_index=i, label=labels.get(i))
                for i, a in asides
            ]
            rest_saved = at.investable - plans_total - sum((a for _, a in asides), ZERO)
            saving.append(MonthRow(key=MonthRowKey.REST, amount=rest_saved))
            k = L.months_after(newest, month)
            part = above.to_invest > 0 and 1 <= k <= above.months
            out.append(
                EventMonth(
                    month=month,
                    event_index=index,
                    income=rows,
                    income_total=income,
                    from_aside=paid,
                    aside_left=cover,
                    emergency=emergency,
                    saving=saving,
                    saving_total=at.investable,
                    invested_part=above.per_month if part else None,
                    part_number=k if part else None,
                    parts=above.months if part else None,
                )
            )
    return out


def household_events(conn: Connection, today: date) -> HouseholdEvents:
    """GET /household-events: the default scenario's events (a default with none: the legacy
    rows and the money above the reserve only)."""
    inputs = PlanInputs(conn, today)
    row = scenarios.default_scenario(conn)
    levers = HouseholdLevers() if row is None else row.levers
    plan, parts = plan_parts(conn, today, row, levers, inputs=inputs)
    return view(plan, parts, levers, people(conn, today), today)


def alone(conn: Connection, today: date, event: PlannedEvent) -> EventAlone:
    """POST /household-events/alone: the goal's month on the default levers with only `event`
    against without any event (Durchspielen's typed rates, D356), and the event's own row."""
    from .goal import preview_goal
    from .household_play import goal_month

    inputs = PlanInputs(conn, today)
    row = scenarios.default_scenario(conn)
    base = HouseholdLevers() if row is None else row.levers
    with_it = base.model_copy(update={"events": [event]})
    without = base.model_copy(update={"events": []})
    month = without_month = None
    if base.goal is not None:
        month = goal_month(preview_goal(conn, today, with_it, inputs=inputs), with_it)
        without_month = goal_month(preview_goal(conn, today, without, inputs=inputs), without)
    plan, parts = plan_parts(
        conn,
        today,
        None if row is None else row.model_copy(update={"levers": with_it}),
        with_it,
        inputs.ended_reads(levers_one_off_codes(with_it)),
        inputs,
    )
    shown = view(plan, parts, with_it, people(conn, today), today)
    later = None if month is None or without_month is None else L.months_after(without_month, month)
    return EventAlone(month=month, without=without_month, months_later=later, row=shown.events[0])


# --- Writes --------------------------------------------------------------------------------------


def save_months(ctx: CommandContext, months: int) -> HouseholdScenario:
    """POST /household-events/invest-months (§7.25 (f), D367): the lever `above_target_months`
    in a new row superseding the default (append-only, with its event), and the followed plan
    adopted again on it. Nothing is written when the lever already says so."""
    scenarios._lock(ctx)
    row = scenarios.default_scenario(ctx.conn)
    base = HouseholdLevers() if row is None else row.levers
    if row is not None and base.above_target_months == months:
        return row
    levers = base.model_copy(update={"above_target_months": months})
    write_levers(ctx, row, levers)
    readopt(ctx)
    saved = scenarios.default_scenario(ctx.conn)
    assert saved is not None
    return saved


def write_levers(
    ctx: CommandContext, row: HouseholdScenario | None, levers: HouseholdLevers
) -> None:
    from .household_play import DEFAULT_NAME

    scenarios.create_scenario(
        ctx,
        HouseholdScenarioCreate(
            name=DEFAULT_NAME if row is None else row.name,
            is_default=True,
            levers=HouseholdLevers.model_validate(levers.model_dump(mode="json")),
            supersedes_id=None if row is None else row.id,
        ),
    )


def readopt(ctx: CommandContext) -> None:
    """D367: the followed plan adopted again on the levers in force (services.goal.adopt_path
    keeps it when nothing it reads moved); nothing without a followed plan. When the events
    leave no plan that can be adopted (household_scenario.path_invalid, refused before
    adopt_path writes anything), the events stay saved and the plan adopted before stays
    followed: Ziel then says the goal is out of reach with the events (D367 amended, Q-O221).
    Any other refusal (a budget collision) undoes the whole save."""
    from hausbuch.rules.errors import HOUSEHOLD_SCENARIO_PATH_INVALID
    from hausbuch.schemas.goal import GoalInvestment

    from .errors import RuleViolationError
    from .goal import adopt_path

    row = scenarios.default_scenario(ctx.conn)
    if row is None or row.levers.goal is None or row.levers.goal_path is None:
        return
    choice = row.levers.goal_choice
    if choice is None or choice.investment != GoalInvestment.PATH.value:
        return
    try:
        adopt_path(ctx)
    except RuleViolationError as refused:
        if HOUSEHOLD_SCENARIO_PATH_INVALID not in refused.codes:
            raise
