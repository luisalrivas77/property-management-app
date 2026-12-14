"""Haushalt › Budget's fixed budget in euros (docs/phases/phase-10.md §7.15, D320–D326): the
reads, the proposal and the commands that write the lever `budget`. The rules are
rules/budget/fixed_budget.py; this module reads their inputs and writes the lever.

- **The inputs** (`budget_reads`): phase 9's window as the goal reads it (services.plan
  `plan_parts` on the levers *measured*: without the saved budget and without a cut an older
  adopted path wrote as spending changes, services.goal `measured_levers`), so the proposal
  never stands on itself: the mean income, the codes' means, the regular spending; the fixed
  payments the Budget lists (D300); the household's type for the reference table (D324: the
  owners and the children under 18 of phase 4b's child rows); the goal's need as a planned
  saving (`saving_needed` on route 2's extra a month, 0 on track, None without a goal or an
  answer).
- **GET /household-budget/fixed** (`fixed_budget`): the saved budget, the proposal, both
  identities for the walk's first month, the targets as a check, the month's judgement and
  „Budget prüfen“. Read only.
- **The writes**, each one new row superseding the default scenario in force (D248,
  append-only, its `household_scenario.created` event): `save_budget` (the amounts typed;
  the server adds the fixed payments listed today, `income_at_save` and `saving_at_save`),
  `dismiss_check` („Nicht jetzt“: the triggers' fingerprint, held until it changes) and
  `adopt_changes` („Als Budget übernehmen“ in Durchspielen: the spending changes without an
  end folded into the amounts). A save writes the budget; a spending change on one of its
  lines collides (3 Dec 2026: equal ones dropped, others refused
  household_scenario.budget_collision until `resolutions` keeps one), and the walk never
  applies a change on top of a line (services.plan `budget_guard`).
- §7.15 (g), D326 (3 Dec 2026): services.goal.adopt_path writes the budget with its path
  (`path_budget`): the path's cut taken from the saved budget, else the usual months, its
  fixed wants cancelled whole as the proposal cancels them (D322 amended), so the two agree.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection

from hausbuch.rules.budget import fixed_budget as FB
from hausbuch.rules.budget.budget import class_of, month_codes, placed
from hausbuch.rules.errors import HOUSEHOLD_SCENARIO_BUDGET_INVALID
from hausbuch.rules.household.taxonomy import RETIRED
from hausbuch.rules.plan import spending as SP
from hausbuch.rules.plan.levers import add_months
from hausbuch.rules.recurring.series import joined_payees
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.api import BudgetCollision, InboxItem, InboxItemKind
from hausbuch.schemas.budget import (
    BudgetCheckKey,
    BudgetKeepCover,
    BudgetLineChange,
    BudgetLineKey,
    BudgetProposal,
    BudgetProposalFixed,
    BudgetSide,
    BudgetSides,
    BudgetTrigger,
    BudgetView,
    FixedBudgetView,
    SavedBudgetRead,
)
from hausbuch.schemas.goal import GoalWord, HouseholdGoal
from hausbuch.schemas.goal_details import GoalBudgetBridge, GoalCutsBridge
from hausbuch.schemas.health import HealthTodo, HealthTodoCode, month_of
from hausbuch.schemas.household import BudgetClass
from hausbuch.schemas.plan import (
    BudgetResolution,
    FixedBudgetDismiss,
    FixedBudgetSave,
    HouseholdLevers,
    HouseholdScenario,
    HouseholdScenarioCreate,
    SavedBudget,
    SavedFixedPayment,
    SpendingChange,
    SurplusKey,
)

from . import household_scenarios as scenarios
from .budget import household_budget
from .budget_keep import Keeps, keeps_today, kept_items
from .context import CommandContext
from .documents import LOCAL_TIME_ZONE
from .errors import BudgetCollisionError, BudgetProposalChangedError, RuleViolationError
from .goal import budget_basis, goal_inputs, measured_levers, path_goal_of
from .health import FIRST_MONTH, MonthRead, levers_one_off_codes
from .plan import _scenario, plan_parts
from .plan_inputs import PlanInputs
from .recurring import payee_texts, recurring_found
from .todo_texts import english

BUDGET_PAGE_HREF = "/household"
ZERO = Decimal("0.00")


@dataclass(frozen=True)
class BudgetReads:
    """What the fixed budget is computed from (the module doc). `income` and `proposal` are None
    below three closed months; `first` is the walk's first month (the newest closed + 1)."""

    row: HouseholdScenario | None
    levers: HouseholdLevers
    view: BudgetView
    codes: frozenset[C]
    reads: dict[str, MonthRead]
    income: Decimal | None
    regular: Decimal | None
    means: Mapping[C, Decimal]
    fixed: tuple[FB.Fixed, ...]
    first: str | None
    goal_need: Decimal | None
    proposal: BudgetProposal | None
    # §7.18 (c), D331: the keeps in force; (d), D332: the extra a month the need was made for
    keeps: Keeps = field(default_factory=Keeps)
    goal_extra: Decimal | None = None
    cats: tuple[FB.Category, ...] = ()
    basis: FB.Basis | None = None  # §7.24 (b) 4, D358: what the proposal was made under
    # §7.54, D657: per saved fixed payment that was a duplicate, the listed payment's label
    merged: Mapping[UUID, str] = field(default_factory=dict)


def budget_reads(
    conn: Connection,
    today: date,
    row: HouseholdScenario | None,
    inputs: PlanInputs,
    *,
    goal: bool = True,
) -> BudgetReads:
    """The fixed budget's inputs on `today` for `row`'s levers (the module doc). `goal` False:
    without the goal's need, so the proposal's usual months and the fixed payments only
    („Behalten“'s check, §7.24 (b) 7, D361)."""
    levers = HouseholdLevers() if row is None else row.levers
    codes = frozenset(levers_one_off_codes(levers))
    reads = inputs.ended_reads(codes)
    measured = measured_levers(levers)
    row_id = None if row is None else row.id
    # the household budget reads the stored row by its id, so it is kept per data version and
    # day like a row (§7.21 (b), D345); the goal below depends only on that row and the measured
    # levers, so Durchspielen's preview, which reads the budget twice, computes each once
    view = inputs.part(
        ("household_budget", row_id),
        lambda c: household_budget(c, today, row_id, inputs=inputs),
    )
    answer: HouseholdGoal | None = None
    if measured.goal is not None and goal:

        def measured_goal() -> tuple:
            built = goal_inputs(conn, today, row, measured, reads, inputs)
            if isinstance(built, HouseholdGoal):
                return built, None, None
            return built.plan, built.parts, path_goal_of(built, inputs)

        key = ("budget_goal", row_id, tuple(sorted(codes)), measured.model_dump_json())
        plan, parts, answer = inputs.once(key, measured_goal)
    else:
        plan, parts = plan_parts(conn, today, row, measured, reads, inputs)
    if parts is None or isinstance(plan, HouseholdGoal):
        return BudgetReads(row, levers, view, codes, reads, None, None, {}, (), None, None, None)
    income = plan.surplus.amount(SurplusKey.MEAN_INCOME)
    regular = plan.surplus.amount(SurplusKey.MEAN_REGULAR_SPENDING)
    # the same basis the goal's plan reads (services.goal `budget_basis`): one proposal
    basis = budget_basis(conn, today, row, levers, inputs, view)
    fixed = basis.fixed
    extra = None if answer is None else _goal_extra(answer)
    cats = basis.categories(parts.means)
    # the plan's own need; a refund lowers it not (Luis, 4 Dec 2026: „Don't count on refunds“)
    need = (
        None
        if extra is None or measured.goal is None
        else FB.saving_needed(income, regular, extra, levers.buffer_percent)
    )
    proposal = FB.basis_proposal(income, cats, basis, need)
    return BudgetReads(
        row=row,
        levers=levers,
        view=view,
        codes=codes,
        reads=reads,
        income=income,
        regular=regular,
        means=parts.means,
        fixed=fixed,
        first=add_months(parts.months[-1].month, 1),
        goal_need=need,
        proposal=proposal,
        keeps=keeps_today(conn, today, inputs, fixed),
        goal_extra=None if need is None else extra,
        cats=tuple(cats),
        basis=basis,
        merged=_merged(conn, today, inputs, levers.budget, fixed),
    )


def _merged(
    conn: Connection,
    today: date,
    inputs: PlanInputs,
    saved: SavedBudget | None,
    fixed: Sequence[FB.Fixed],
) -> dict[UUID, str]:
    """§7.54, D657 (`FB.merged_into`): nothing to compute while every saved fixed payment is
    listed or cancelled; else the listed series' payments from the kept recurring payments,
    and for a saved key none of them holds one read of its payment's payee and purpose, joined
    with the listed series' texts as the series join them (D652)."""
    listed = {f.key for f in fixed}
    if saved is None or all(s.cancelled or s.key in listed for s in saved.fixed):
        return {}
    series = {}
    for s in recurring_found(inputs, today).series:
        key = s.sources[0] if s.sources else (s.lines[0].allocation_id if s.lines else None)
        if key in listed:
            series[key] = s
    held = {a: key for key, s in series.items() for a in s.sources}
    rest = [
        s.key for s in saved.fixed if not s.cancelled and s.key not in listed and s.key not in held
    ]
    texts = payee_texts(conn, rest)
    mates: dict[UUID, list[UUID]] = {}
    if texts:
        keys = list(texts)
        owners = [(key, (p.payee, p.purpose)) for key, s in series.items() for p in s.lines]
        groups = joined_payees([texts[k] for k in keys] + [text for _, text in owners])
        of_group: dict[int, set[UUID]] = {}
        for (key, _), group in zip(owners, groups[len(keys) :], strict=True):
            if group is not None:
                of_group.setdefault(group, set()).add(key)
        for k, group in zip(keys, groups, strict=False):
            if group is not None and group in of_group:
                mates[k] = sorted(of_group[group], key=str)
    return FB.merged_into(saved, fixed, held, mates)


def _goal_extra(goal: HouseholdGoal) -> Decimal | None:
    """The goal's extra a month: 0 on track; the adoptable plan's extra (step 1's, or step 2's
    whole room at the return needed: the cut adopting writes, review 3 Dec 2026); else route
    2's (D302); None without an answer."""
    if goal.word is GoalWord.ON_TRACK:
        return ZERO
    path = goal.goal_path
    if path is not None and path.adoptable and path.extra is not None:
        return path.extra
    if goal.word is None or goal.more_saving is None:
        return None
    return goal.more_saving.extra


# --- GET /household-budget/fixed ---------------------------------------------------------------


def budget_check_todo() -> HealthTodo:
    """„Budget prüfen“ (§7.15 (f), D325): something the saved budget was computed from moved."""
    return HealthTodo(
        code=HealthTodoCode.BUDGET_CHECK,
        text=(
            "Seit ihr das Budget gespeichert habt, hat sich etwas geändert (eine feste Zahlung, "
            "euer Einkommen oder was euer Ziel braucht). Prüft das Budget und speichert es neu, "
            "wenn es passt."
        ),
        action="Budget prüfen",
        href=BUDGET_PAGE_HREF,
    )


def budget_inbox_items(conn: Connection, today: date) -> list[InboxItem]:
    """Zu prüfen's card „Budget prüfen“ (§7.15 (f)): GET /household-budget/fixed's to-do, in
    the request's language, dated by the save of the default scenario in force; none without
    a saved budget (read first, so a household without one computes nothing) or while
    „Nicht jetzt“ holds. Since phase 10 §7.23 (d) (D353) its own read, GET /inbox/budget, so
    GET /inbox (every page's menu count) never computes the fixed budget."""
    row = scenarios.default_scenario(conn)
    if row is None or row.levers.budget is None:
        return []
    inputs = PlanInputs(conn, today)
    view = _kept_view(inputs, row, month_of(today))
    return [
        InboxItem(
            kind=InboxItemKind.BUDGET_CHECK,
            created_at=row.created_at,
            reasoning=todo.text,
            question=todo.action,
        )
        for todo in english(view).todos
    ]


def fixed_budget(
    conn: Connection, today: date, scenario_id: UUID | None = None, month: str | None = None
) -> FixedBudgetView:
    """GET /household-budget/fixed: see FixedBudgetView. `month`: the month judged (from
    January 2026 to the month running today, else RuleViolationError; the running one when
    not given)."""
    running = month_of(today)
    if month is not None and not FIRST_MONTH <= month <= running:
        raise RuleViolationError(
            [HOUSEHOLD_SCENARIO_BUDGET_INVALID], f"{month}: a month from {FIRST_MONTH} to {running}"
        )
    shown = running if month is None else month
    inputs = PlanInputs(conn, today)
    row = _scenario(conn, scenario_id, inputs)
    return _kept_view(inputs, row, shown)


def _kept_view(inputs: PlanInputs, row: HouseholdScenario | None, shown: str) -> FixedBudgetView:
    """The view of `row` for the month `shown`, kept per data version and day (phase 10 §7.23
    (d), D353): GET /household-budget/fixed and Zu prüfen's „Budget prüfen“ card (GET
    /inbox/budget) compute it once. A stored row is the same row for its id."""
    today = inputs.today
    assert today is not None
    return inputs.part(
        ("fixed_budget_view", None if row is None else row.id, shown),
        lambda c: _view(budget_reads(c, today, row, inputs), today, shown, inputs),
    )


def reads_and_view(
    conn: Connection, today: date, row: HouseholdScenario | None, inputs: PlanInputs
) -> tuple[BudgetReads, FixedBudgetView]:
    """GET /household-budget/fixed's answer for `row` (the running month judged) with the reads
    it was computed from (services.goal_details reads both)."""
    r = budget_reads(conn, today, row, inputs)
    return r, _view(r, today, month_of(today), inputs)


def bridges(
    r: BudgetReads,
    anlegbar: Decimal,
    extra: Decimal,
    rental_cash: Decimal,
    *,
    saved: bool,
) -> tuple[GoalBudgetBridge | None, GoalCutsBridge | None]:
    """§7.18 (d), D332 (Q-O203 „A“): chain 1 from the budget the plan counts on (`saved`: the
    saved budget as the walk counts it, while the adopted plan is followed and not moved; else
    the proposal) to the plan Anlegbar + extra; chain 2 from the extra the proposal was made
    for to its cuts. Both None below three closed months; chain 2 None without a goal's need."""
    if r.income is None or r.proposal is None or r.regular is None:
        return None, None
    budget = r.levers.budget
    if saved and budget is not None:
        saving, source = r.income - counted(r, budget).total, "saved"
    else:
        saving, source = r.proposal.saving, "proposal"
    one = FB.budget_bridge(saving, rental_cash, r.levers.buffer_percent, anlegbar, extra, source)
    two = None
    if r.goal_extra is not None:
        two = FB.cuts_bridge(
            r.proposal, r.cats, r.fixed, r.regular, r.goal_extra, r.levers.buffer_percent
        )
    return one, two


def _view(r: BudgetReads, today: date, shown: str, inputs: PlanInputs) -> FixedBudgetView:
    levers, saved = r.levers, r.levers.budget
    out = FixedBudgetView(
        as_of=today,
        scenario_id=None if r.row is None else r.row.id,
        month=shown,
        saved=None if saved is None else _saved_read(saved, levers, _covered(r, saved)),
    )
    if r.income is None or r.proposal is None or r.first is None:
        return out
    overrides = levers.budget_class_overrides
    proposed = FB.as_saved(r.proposal, r.first)
    update: dict = {
        "income": r.income,
        "proposal": r.proposal,
        "proposal_identity": FB.identity(r.income, proposed, levers.one_offs, r.first),
        "checks": FB.checks(
            r.income,
            proposed if saved is None else counted(r, saved),
            levers.budget_targets,
            overrides,
            r.codes,
        ),
    }
    if saved is not None:
        update["identity"] = FB.identity(r.income, counted(r, saved), levers.one_offs, r.first)
        now = inputs.reads([shown], r.codes)[shown]
        spent: dict[C, Decimal] = {}
        codes = month_codes(now.household, now.private.lines)
        rows = placed(codes, now.private.lines, overrides, now.one_off_ids, r.codes)
        for (line, code), amount in rows.items():
            if line is not BudgetLineKey.ONE_OFF:
                spent[code] = spent.get(code, ZERO) + amount
        update["judgement"] = FB.judge(saved, spent, overrides, r.codes)
        update["judgement_groups"] = FB.judge_groups(update["judgement"])
        found = _triggers(r, saved)
        mark = FB.fingerprint(found)
        update |= {
            "triggers": [_with_difference(t) for t in found],
            "fingerprint": mark,
            "todos": [] if mark is None or mark == saved.dismissed else [budget_check_todo()],
        }
    update["sides"] = _sides(r, proposed, None if saved is None else counted(r, saved))
    update["kept"] = kept_items(r.keeps, r.proposal, r.fixed, keep_covers(r))
    update["proposal_fingerprint"] = proposal_mark(r)
    return out.model_copy(update=update)


def keep_covers(r: BudgetReads) -> dict[object, list[BudgetKeepCover]]:
    """§7.24 (b) 4, D358: per kept category and kept fixed payment, what else the proposal cuts
    because of it: the proposal with every keep against the one with all but this one (one
    more proposal per kept item, on the reads already made)."""
    b, p = r.basis, r.proposal
    if b is None or p is None or r.income is None:
        return {}
    out: dict[object, list[BudgetKeepCover]] = {}
    cats = list(r.cats)
    for c in b.kept_categories:
        without = FB.basis_proposal(
            r.income, cats, b, r.goal_need, kept_categories=b.kept_categories - {c}
        )
        out[c] = [x for x in FB.keep_covers(p, without) if x.fixed_key is not None or x.key != c]
    for k in b.kept_fixed:
        without = FB.basis_proposal(r.income, cats, b, r.goal_need, kept_fixed=b.kept_fixed - {k})
        out[k] = [x for x in FB.keep_covers(p, without) if x.fixed_key != k]
    return out


def proposal_mark(r: BudgetReads) -> str | None:
    """GET /household-budget/fixed's `proposal_fingerprint` (§7.18 (c), D349); the save
    compares the one sent with this, from the same reads."""
    if r.proposal is None:
        return None
    keeps = r.keeps
    return FB.proposal_fingerprint(r.proposal, keeps.kept_categories, keeps.kept_fixed)


def _triggers(r: BudgetReads, saved: SavedBudget) -> list[BudgetTrigger]:
    """„Budget prüfen“'s triggers (D325), with §7.18 (c) 5's `kept_cut`: the saved budget cuts
    an item a member keeps."""
    usual = {} if r.proposal is None else {c.key: c.usual for c in r.proposal.categories}
    return FB.triggers(
        counted(r, saved),
        r.fixed,
        r.income,
        r.goal_need,
        kept_categories={c: usual[c] for c in r.keeps.categories if c in usual},
        kept_fixed=r.keeps.kept_fixed,
        merged=r.merged,
    )


# --- Side by side, for the screens (§7.15 (g), read only) ---------------------------------------


def _with_difference(trigger: BudgetTrigger) -> BudgetTrigger:
    """The trigger with `now` − `saved` (a missing side counts 0), None without either."""
    if trigger.saved is None and trigger.now is None:
        return trigger
    now = ZERO if trigger.now is None else trigger.now
    was = ZERO if trigger.saved is None else trigger.saved
    return trigger.model_copy(update={"difference": now - was})


def _usual(proposal: BudgetProposal, first: str) -> SavedBudget:
    """The usual month as a budget: every category at its usual month, every fixed payment at
    its expected monthly amount, none cancelled."""
    return FB.as_saved(
        proposal.model_copy(
            update={
                "categories": [
                    c.model_copy(update={"amount": c.usual}) for c in proposal.categories
                ],
                "fixed": [f.model_copy(update={"cancelled": False}) for f in proposal.fixed],
            }
        ),
        first,
    )


def _side(r: BudgetReads, budget: SavedBudget) -> BudgetSide:
    assert r.income is not None
    overrides = r.levers.budget_class_overrides
    sums = FB.class_sums(budget, overrides, r.codes)
    fixed = {BudgetClass.NEED: ZERO, BudgetClass.WANT: ZERO}
    for f in budget.kept_fixed:
        cls = class_of(f.category, overrides, r.codes)
        if cls is not None:
            fixed[cls] += f.monthly
    return BudgetSide(
        need=sums[BudgetCheckKey.NEEDS],
        want=sums[BudgetCheckKey.WANTS],
        need_fixed=fixed[BudgetClass.NEED],
        want_fixed=fixed[BudgetClass.WANT],
        total=budget.total,
        saving=FB.identity(r.income, budget, r.levers.one_offs, r.first).saving,
    )


def _less(a: BudgetSide, b: BudgetSide) -> BudgetSide:
    return BudgetSide.model_validate(
        {name: getattr(a, name) - getattr(b, name) for name in BudgetSide.model_fields}
    )


def _changes(
    r: BudgetReads, before: SavedBudget, after: SavedBudget, *, all_lines: bool
) -> list[BudgetLineChange]:
    """Every category line, then every fixed payment, of `after` against `before` (only the
    lines that differ unless `all_lines`); a line absent or cancelled counts 0."""
    overrides = r.levers.budget_class_overrides
    kept_cats, kept_fixed = r.keeps.kept_categories, r.keeps.kept_fixed
    out: list[BudgetLineChange] = []
    keys = list(after.amounts) + [k for k in before.amounts if k not in after.amounts]
    for key in keys:
        was, now = before.amounts.get(key, ZERO), after.amounts.get(key, ZERO)
        if all_lines or was != now:
            out.append(
                BudgetLineChange(
                    key=key,
                    budget_class=class_of(key, overrides, r.codes),
                    before=was,
                    after=now,
                    difference=now - was,
                    kept=key in kept_cats,
                )
            )
    was_fixed = {f.key: f for f in before.fixed}
    now_fixed = {f.key: f for f in after.fixed}
    for k in list(now_fixed) + [k for k in was_fixed if k not in now_fixed]:
        one = now_fixed.get(k) or was_fixed[k]
        was = ZERO if k not in was_fixed or was_fixed[k].cancelled else was_fixed[k].monthly
        now = ZERO if k not in now_fixed or now_fixed[k].cancelled else now_fixed[k].monthly
        if all_lines or was != now:
            out.append(
                BudgetLineChange(
                    key=one.category,
                    fixed_key=k,
                    label=one.label,
                    budget_class=class_of(one.category, overrides, r.codes),
                    before=was,
                    after=now,
                    difference=now - was,
                    kept=k in kept_fixed,
                    merged_into=r.merged.get(k) if k not in now_fixed else None,
                )
            )
    return out


def _sides(r: BudgetReads, proposed: SavedBudget, saved: SavedBudget | None) -> BudgetSides:
    assert r.proposal is not None and r.first is not None
    usual_budget = _usual(r.proposal, r.first)
    usual, proposal = _side(r, usual_budget), _side(r, proposed)
    own = None if saved is None else _side(r, saved)
    return BudgetSides(
        usual=usual,
        proposal=proposal,
        saved=own,
        proposal_less_usual=_less(proposal, usual),
        proposal_less_saved=None if own is None else _less(proposal, own),
        proposal_changes=_changes(r, usual_budget, proposed, all_lines=True),
        saved_changes=[] if saved is None else _changes(r, saved, proposed, all_lines=False),
    )


def counted(r: BudgetReads, saved: SavedBudget) -> SavedBudget:
    """The saved budget as the identity, the checks and the triggers count it: a category with
    spending it holds no line for at its usual month (`FB.unlined`, review 3 Dec 2026)."""
    unlined = FB.unlined(saved, r.means, r.levers.budget_class_overrides, r.codes)
    if not unlined:
        return saved
    return saved.model_copy(update={"amounts": {**unlined, **saved.amounts}})


def _covered(r: BudgetReads, saved: SavedBudget) -> list[C]:
    """Phase 10 D658 (decision B on the review of 6b): the proposal's categories a legacy line
    of `saved` (hh_subscriptions) covers, ordered by key; empty for a budget on today's keys."""
    retired = FB.retired_in(saved.amounts)
    if not retired or r.proposal is None:
        return []
    overrides = r.levers.budget_class_overrides
    return sorted(
        (
            c.key
            for c in r.proposal.categories
            if FB.category_of(c.key, overrides, r.codes, retired) is not c.key
        ),
        key=lambda c: c.value,
    )


def _saved_read(
    saved: SavedBudget, levers: HouseholdLevers, covered: list[C] | None = None
) -> SavedBudgetRead:
    overrides = levers.budget_class_overrides
    return SavedBudgetRead(
        covered=covered or [],
        amounts=saved.amounts,
        fixed=[
            BudgetProposalFixed(
                key=f.key,
                category=f.category,
                label=f.label,
                budget_class=class_of(f.category, overrides),
                monthly=f.monthly,
                cancelled=f.cancelled,
            )
            for f in saved.fixed
        ],
        from_month=saved.from_month,
        income_at_save=saved.income_at_save,
        saving_at_save=saved.saving_at_save,
        total=saved.total,
    )


# --- The writes --------------------------------------------------------------------------------


def _refused(message: str) -> RuleViolationError:
    return RuleViolationError([HOUSEHOLD_SCENARIO_BUDGET_INVALID], message)


def legacy_keys(saved: SavedBudget | None, amounts: Iterable[C]) -> frozenset[C]:
    """Phase 10 D658 (decision B on the review of 6b): the legacy lines (FB.retired_in:
    hh_subscriptions; since D671 a Lebensmittel line beside no Drogerie line) a write may keep:
    those the amounts hold that the saved budget in force holds too. A budget
    saved before D658 is written on its own keys (Durchspielen's draft, „Als Budget
    übernehmen“), never with today's keys beside its old line; it moves to today's keys only
    when a save sends today's (the proposal's, „Budget prüfen“)."""
    if saved is None:
        return frozenset()
    return FB.retired_in(amounts) & FB.retired_in(saved.amounts)


def written_legacy(r: BudgetReads, amounts: Iterable[C]) -> frozenset[C]:
    """The legacy lines a write of `amounts` keeps (saved_from, collisions): a retired key
    (hh_subscriptions, D658) the amounts hold (the saves refuse one the budget in force does
    not hold), and a legacy Lebensmittel line (phase 10 D671) only while the budget in force
    is a legacy one too, so a body that leaves the Drogerie line out of a budget already on
    today's keys is filled as any other, never read as a Lebensmittel line saved before."""
    return (FB.retired_in(amounts) & RETIRED) | legacy_keys(r.levers.budget, amounts)


def budget_categories_wrong(
    amounts: Iterable[C], r: BudgetReads, retired: Collection[C] = ()
) -> list[str]:
    """The keys of `amounts` that are no budget category (`retired`: the legacy keys kept)."""
    overrides = r.levers.budget_class_overrides
    return sorted(
        c.value for c in amounts if FB.category_of(c, overrides, r.codes, retired) is not c
    )


def saved_from(
    r: BudgetReads,
    amounts: Mapping[C, Decimal],
    from_month: str,
    dismissed: str | None = None,
    cancelled: Collection[UUID] = (),
) -> SavedBudget:
    """The lever as the server writes it: the amounts given, the fixed payments listed today at
    their expected monthly amount (those in `cancelled` marked cancelled, D322 amended), the
    income and the planned saving of the day saved. A category with variable spending the
    amounts leave out (a fixed payment listed under it or not) is given its usual month, the
    variable part's (review 3 Dec 2026: never counted at 0). A legacy line (hh_subscriptions,
    D658) the amounts hold covers its former codes: today's categories it covers are not added
    beside it."""
    assert r.income is not None and r.proposal is not None
    filled = dict(amounts)
    retired = written_legacy(r, amounts)
    overrides = r.levers.budget_class_overrides
    for c in r.proposal.categories:
        if retired and FB.category_of(c.key, overrides, r.codes, retired) is not c.key:
            continue  # on the legacy line
        if c.key not in filled and c.usual > 0:
            filled[c.key] = c.usual
    budget = SavedBudget(
        amounts=filled,
        fixed=[
            SavedFixedPayment(
                key=f.key,
                category=f.category,
                label=f.label,
                monthly=f.monthly,
                cancelled=f.key in cancelled,
            )
            for f in r.fixed
        ],
        from_month=from_month,
        dismissed=dismissed,
    )
    return budget.model_copy(
        update={"income_at_save": r.income, "saving_at_save": r.income - budget.total}
    )


def _write(ctx: CommandContext, row: HouseholdScenario, levers: HouseholdLevers):
    data = HouseholdScenarioCreate(
        name=row.name,
        is_default=True,
        levers=HouseholdLevers.model_validate(levers.model_dump(mode="json")),
        supersedes_id=row.id,
    )
    return scenarios.create_scenario(ctx, data, budget=True)


def _default(ctx: CommandContext, today: date) -> tuple[HouseholdScenario, BudgetReads]:
    row = scenarios.default_scenario(ctx.conn)
    if row is None:
        raise _refused("there is no default scenario to hold the budget")
    r = budget_reads(ctx.conn, today, row, PlanInputs(ctx.conn, today))
    if r.income is None or r.first is None:
        raise _refused("a budget needs three closed months")
    return row, r


def save_budget(ctx: CommandContext, data: FixedBudgetSave) -> HouseholdScenario:
    """POST /household-budget/fixed (§7.15 (g), D326): the budget saved into one new row
    superseding the default scenario. RuleViolationError household_scenario.budget_invalid
    without a default scenario, below three closed months, for an amount on a code that is not
    a budget category, a first month before the month running today, or a cancelled key that
    is not a fixed want listed today (a fixed need is never cancelled, D322 amended).

    A spending change of the household (in play, in a month the budget applies to) on a
    category the budget holds a line for (an amount, or a fixed payment booked under it) is a
    collision (3 Dec 2026): dropped silently when the amount it implies (`collisions`) equals
    the save's; else the body's `resolutions` says which to keep, „change“ writing the implied
    amount as the line. The colliding changes are then cut to the months before the budget's
    first month. BudgetCollisionError household_scenario.budget_collision, listing each
    collision, when one is left unresolved.

    §7.18 (c), D349: with `proposal_fingerprint` (the proposal as the screen read it) that is
    not today's proposal's, BudgetProposalChangedError household_scenario.budget_proposal_changed
    (409) once the default scenario and its reads are there, before the save's other checks;
    without it the save is not compared with the proposal."""
    scenarios._lock(ctx)
    today = ctx.now.astimezone(LOCAL_TIME_ZONE).date()
    row, r = _default(ctx, today)
    mark = data.proposal_fingerprint
    if mark is not None and mark != proposal_mark(r):
        raise BudgetProposalChangedError()
    wrong = budget_categories_wrong(data.amounts, r, legacy_keys(r.levers.budget, data.amounts))
    if wrong:
        raise _refused(f"not a budget category: {', '.join(wrong)}")
    first = month_of(today) if data.from_month is None else data.from_month
    if first < month_of(today):
        raise _refused("a budget applies from the month running today on")
    wants = {f.key for f in r.fixed if f.budget_class is BudgetClass.WANT}
    if not set(data.cancelled) <= wants:
        raise _refused("only a fixed want listed today can be cancelled")
    amounts, changes = _resolved(r, data, first)
    budget = saved_from(r, amounts, first, cancelled=frozenset(data.cancelled))
    levers = r.levers.model_copy(update={"budget": budget, "spending_changes": changes})
    return _write(ctx, row, levers)


def path_budget(
    conn: Connection,
    today: date,
    row: HouseholdScenario,
    basis: HouseholdLevers,
    resolutions: Mapping[C, BudgetResolution],
    inputs: PlanInputs,
) -> tuple[SavedBudget, list[SpendingChange]]:
    """D326, review 3 Dec 2026 (Luis: „the goal triggers the calculation of the budget“): the
    budget a goal path writes when adopted is the proposal for the goal's need, on the real
    months (`budget_reads`; never on a saved budget), as saved from the month running today at
    the earliest, with the spending changes kept. `basis`: the levers the path was computed on
    (the household's own spending changes). The household's lasting changes on the budget's
    lines collide as on a save (`_resolved`). RuleViolationError
    household_scenario.budget_invalid below three closed months or when the proposal still
    leaves less than the plan needs (its `missing`); BudgetCollisionError
    household_scenario.budget_collision for a collision `resolutions` leaves open."""
    r = budget_reads(conn, today, row, inputs)
    if r.income is None or r.first is None or r.proposal is None:
        raise _refused("a budget needs three closed months")
    # §7.15 „The plan reads the proposal“ (4 Dec 2026): the plan's cut is this proposal, so it
    # meets the need exactly; no tolerance
    if r.proposal.missing is not None and r.proposal.missing > 0:
        raise _refused("the budget's proposal leaves less than the goal's plan needs")
    first = max(r.first, month_of(today))
    proposed = FB.as_saved(r.proposal, first)
    cancelled = [f.key for f in proposed.fixed if f.cancelled]
    data = FixedBudgetSave(
        amounts=proposed.amounts, from_month=first, cancelled=cancelled, resolutions=resolutions
    )
    r = replace(r, levers=basis)
    amounts, changes = _resolved(r, data, first)
    budget = saved_from(r, amounts, first, cancelled=frozenset(cancelled))
    need = r.goal_need
    if need is not None and r.income - budget.total < need:
        # a change kept („change“) raised a line above the proposal: the plan breaks
        kept = sorted(
            {
                c.code.value
                for c in r.levers.spending_changes
                if c.to_month is None
                and FB.category_of(c.code, basis.budget_class_overrides, r.codes) in resolutions
                and resolutions[FB.category_of(c.code, basis.budget_class_overrides, r.codes)]
                is BudgetResolution.CHANGE
            }
        )
        raise _refused(
            f"with the kept change(s) {', '.join(kept) or '-'} the budget saves "
            f"{r.income - budget.total} a month, less than the goal's plan needs ({need})"
        )
    return budget, changes


def collisions(
    r: BudgetReads, amounts: Mapping[C, Decimal], first: str, cancelled: Collection[UUID] = ()
) -> tuple[list[BudgetCollision], dict[C, list[SpendingChange]], dict[C, Decimal]]:
    """The categories a save of `amounts` from `first` (with the fixed wants `cancelled`)
    and the household's lasting spending changes (no end month; a temporary one stays a
    what-if the walk's guard mutes, review 3 Dec 2026) both plan, those whose totals differ
    (ordered by key), the colliding changes per category (the equal ones too) and each line's
    kept fixed payments. Compared as the line's whole month: the save's amount + the fixed
    payments it keeps on the line, against the changes' implied month (`implied`)."""
    overrides = r.levers.budget_class_overrides
    retired = written_legacy(r, amounts)  # as saved_from reads them
    kept_on = kept_on_lines(r, cancelled, retired)
    keys = FB.line_keys(amounts, (f.category for f in r.fixed), overrides, r.codes, retired)
    on: dict[C, list[SpendingChange]] = {}
    for change in SP.in_play(r.levers.spending_changes, r.codes):
        if change.to_month is not None:
            continue
        key = FB.on_line(change, keys, first, overrides, r.codes, retired)
        if key is not None:
            on.setdefault(key, []).append(change)
    found = []
    for key, month in implied(r, on, cancelled, retired).items():
        given = amounts.get(key, ZERO) + kept_on.get(key, ZERO)
        if month != given:
            found.append(BudgetCollision(key=key, budget=given, change=month))
    return found, on, kept_on


def kept_on_lines(
    r: BudgetReads, cancelled: Collection[UUID] = (), retired: Collection[C] = ()
) -> dict[C, Decimal]:
    """Per line, the fixed payments listed on it the budget keeps (not `cancelled`);
    `retired` a legacy budget's retired lines (FB.retired_in)."""
    overrides = r.levers.budget_class_overrides
    kept_on: dict[C, Decimal] = {}
    for f in r.fixed:
        line = FB.category_of(f.category, overrides, r.codes, retired)
        if line is not None and f.key not in cancelled:
            kept_on[line] = kept_on.get(line, ZERO) + f.monthly
    return kept_on


def implied(
    r: BudgetReads,
    on: Mapping[C, Sequence[SpendingChange]],
    cancelled: Collection[UUID] = (),
    retired: Collection[C] = (),
) -> dict[C, Decimal]:
    """Each line's whole month as its changes plan it (ordered by key), against the fixed
    payments the budget KEEPS (not `cancelled`), as the callers subtract them (review 3 Dec
    2026): a changed code at what its changes plan (a change plans the code's whole spending,
    a fixed payment booked on it included: one change is its amount, whether that payment is
    kept or cancelled); every other code of the line (a subcategory of a changed fallback
    excepted, its group's change plans it) at its variable window mean + its kept fixed
    payments. To the cent, never below 0. So a cancelled fixed want's saving stays when a
    change on another code of its line is kept. `retired`: a legacy budget's retired lines
    (FB.retired_in), each standing for its former codes."""
    overrides = r.levers.budget_class_overrides
    cats = {c.key: c for c in FB.categories(r.means, r.fixed, overrides, r.codes, retired)}
    kept: dict[C, Decimal] = {}
    for f in r.fixed:
        if f.key not in cancelled:
            kept[f.category] = kept.get(f.category, ZERO) + f.monthly
    out: dict[C, Decimal] = {}
    for key in sorted(on, key=lambda c: c.value):
        changed: dict[C, list[SpendingChange]] = {}
        for change in on[key]:
            changed.setdefault(change.code, []).append(change)
        cat = cats.get(key)
        codes = set(() if cat is None else cat.codes)
        codes |= {
            f.category
            for f in r.fixed
            if FB.category_of(f.category, overrides, r.codes, retired) is key
        }
        total = sum(
            (FB.fold(SP.mean_of(c, r.means), chs, r.means) for c, chs in changed.items()), ZERO
        )
        for code in codes:
            # a changed code, or one a changed fallback (or a legacy hh_subscriptions change,
            # D658: its former codes) plans
            if any(code in SP.members(c, r.codes) for c in changed):
                continue
            total += (ZERO if cat is None else cat.variable(code)) + kept.get(code, ZERO)
        out[key] = max(ZERO, total)
    return out


def _resolved(
    r: BudgetReads, data: FixedBudgetSave, first: str
) -> tuple[dict[C, Decimal], list[SpendingChange]]:
    """The amounts saved and the spending changes kept (see `save_budget`)."""
    amounts = dict(data.amounts)
    found, on, kept_on = collisions(r, amounts, first, data.cancelled)
    open_ = [c for c in found if c.key not in data.resolutions]
    if open_:
        raise BudgetCollisionError(open_)
    for c in found:
        if data.resolutions[c.key] is BudgetResolution.CHANGE:
            fixed = kept_on.get(c.key, ZERO)
            if c.change < fixed:  # the line cannot go below the fixed payments it keeps
                raise _refused(
                    f"{c.key.value}: the change plans less than the fixed payments kept; "
                    "cancel a fixed want or keep the budget's amount"
                )
            amounts[c.key] = c.change - fixed
    colliding = [change for changes in on.values() for change in changes]
    keys = frozenset(on)
    overrides = r.levers.budget_class_overrides
    kept = []
    for change in r.levers.spending_changes:
        if change in colliding:
            kept += FB.outside_budget([change], keys, first, overrides, r.codes)
        else:
            kept.append(change)
    return amounts, kept


def dismiss_check(ctx: CommandContext, data: FixedBudgetDismiss) -> HouseholdScenario:
    """POST /household-budget/fixed/dismiss („Nicht jetzt“, D325): the triggers shown today are
    held until they change. RuleViolationError household_scenario.budget_invalid without a
    saved budget or when the fingerprint is no longer today's."""
    scenarios._lock(ctx)
    today = ctx.now.astimezone(LOCAL_TIME_ZONE).date()
    row, r = _default(ctx, today)
    saved = r.levers.budget
    if saved is None:
        raise _refused("there is no saved budget")
    assert r.income is not None
    mark = FB.fingerprint(_triggers(r, saved))
    if mark is None or mark != data.fingerprint:
        raise _refused("the budget's triggers changed since they were shown")
    if saved.dismissed == mark:
        return row
    budget = saved.model_copy(update={"dismissed": mark})
    return _write(ctx, row, r.levers.model_copy(update={"budget": budget}))


def adopt_changes(ctx: CommandContext) -> HouseholdScenario:
    """POST /household-budget/fixed/adopt-changes („Als Budget übernehmen“ in Durchspielen,
    §7.15 (g), Q-O198): the default scenario's spending changes without an end folded into the
    budget (the saved one, else the usual months of the proposal without a goal's cut): each
    category's amount + Σ (planned − mean) of its changes, never below 0; those changes are
    then dropped, the ones with an end stay as what-ifs. RuleViolationError
    household_scenario.budget_invalid as `save_budget`, or with no change to fold."""
    scenarios._lock(ctx)
    today = ctx.now.astimezone(LOCAL_TIME_ZONE).date()
    row, r = _default(ctx, today)
    budget, folded = adopted(r, today)
    kept = [c for c in r.levers.spending_changes if c not in folded]
    return _write(
        ctx, row, r.levers.model_copy(update={"budget": budget, "spending_changes": kept})
    )


def adopted(r: BudgetReads, today: date) -> tuple[SavedBudget, list[SpendingChange]]:
    """The budget „Als Budget übernehmen“ writes for `r`'s levers and the lasting spending
    changes it folds in, written nowhere: the one computation of `adopt_changes` (the write)
    and services.play_effects (Durchspielen's preview of it). RuleViolationError as
    `adopt_changes`."""
    assert r.first is not None and r.proposal is not None
    levers, overrides = r.levers, r.levers.budget_class_overrides
    folded = [c for c in SP.in_play(levers.spending_changes, r.codes) if c.to_month is None]
    if not folded:
        raise _refused("there is no lasting spending change to take into the budget")
    saved = levers.budget
    if saved is None:
        amounts = {c.key: c.usual for c in r.proposal.categories}
        for change in folded:
            key = FB.category_of(change.code, overrides, r.codes) or change.code
            amounts[key] = FB.fold(amounts.get(key, ZERO), [change], r.means)
        cancelled: frozenset[UUID] = frozenset()
        first = max(r.first, month_of(today))
    else:
        # review 3 Dec 2026 (F1): each lasting change is the explicit „keep the change“: its
        # line becomes the change's implied month, less the fixed payments the budget keeps
        # on it (never saved + delta); the fixed wants it cancelled, still listed, stay so
        listed = {f.key for f in r.fixed}
        cancelled = frozenset(f.key for f in saved.fixed if f.cancelled and f.key in listed)
        # D658 (decision B): a budget saved on hh_subscriptions folds the changes onto its own
        # lines, never onto today's keys beside the legacy line
        retired = FB.retired_in(saved.amounts)
        kept_on = kept_on_lines(r, cancelled, retired)
        on: dict[C, list[SpendingChange]] = {}
        for change in folded:
            key = FB.category_of(change.code, overrides, r.codes, retired) or change.code
            on.setdefault(key, []).append(change)
        amounts = dict(saved.amounts)
        for key, month in implied(r, on, cancelled, retired).items():
            if month < kept_on.get(key, ZERO):  # as `_resolved`: never below the kept ones
                raise _refused(
                    f"{key.value}: the change plans less than the fixed payments kept; "
                    "cancel a fixed want or change the spending change"
                )
            amounts[key] = month - kept_on.get(key, ZERO)
        first = saved.from_month
    return saved_from(r, amounts, first, cancelled=cancelled), folded
