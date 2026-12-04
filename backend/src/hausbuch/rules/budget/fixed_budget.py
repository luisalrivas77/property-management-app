"""The fixed budget in euros (docs/phases/phase-10.md §7.15, D320–D326). Fixtures:
tests/fixtures/phase10/budget_proposal.yaml, budget_identity.yaml. Pure: no I/O.

- **Categories** (Q-O197: per category as Monat lists them). A spending code's category key is
  the code that stands for its group (rules.plan.spending.group_code: a group's fallback, or a
  group's only code) when that code has the same class, else the code itself; `uncategorized`
  is its own category without a class; a one-off code in force has none (D307: it is never in
  a budget). So Lebensmittel is one amount for hh_groceries, hh_supermarket, hh_bakery and
  hh_drugstore, while hh_taxi (a want in the needs' Mobilität) keeps its own.
- **Usual month** (D322) of a category: Σ its codes' window means less the window means of the
  fixed payments booked on them (D300's variable part), half-up to whole euros, never below 0.
- **The proposal** (`propose`, D322 amended 3 Dec 2026): fixed payments at their expected
  monthly amount; each category at its usual month. With a goal, the cut = the goal's need −
  (income − Σ), up to a whole euro, taken first from the wants in proportion to what each can
  give (down to half its mean, up to a whole euro), then from the fixed wants, each cancelled
  whole or kept (`whole_cancels`: there is no half a subscription; what a cancel frees above
  the rest goes to the planned saving), then from the controllable needs in proportion to
  what each can give down to its usable reference; a fixed need is never cut. Whatever is
  still short is `missing` and the proposal is the most-cut budget. Without a goal, a
  category is capped at `cap_percent` of its usable reference (Q-O196). Shares are whole
  euros by largest remainder (ties by the key's value), so the amounts are whole euros and
  the planned saving (income − Σ) takes the cents.
- **References against categories** (docs/design/budget-reference-figures.md §3: a reference
  is compared with the Σ of its app codes). A reference's unit is every category holding one
  of its codes; a unit whose categories are of two classes, or a category in two units, has
  no reference. Its floor (a need's cut) and its cap (no goal) apply to the unit's variable
  part: the reference (× cap) less the fixed payments booked on its codes, plus the variable
  part of the unit's codes outside the reference (they are neither cut nor capped by it);
  the floor up to a whole euro, the cap down to one, shared over the unit's categories by
  their usual months. A weak reference (`usable` False) never cuts or caps (D324 amended).
- **The identity** (`identity`, D321): income − Σ fixed − Σ amounts − the month's planned
  one-offs (the levers' `one_offs`, signed as there: an expense negative, so it is
  subtracted as spending) = planned saving.
- **The targets** (`checks`, D323): needs, wants, saving and housing as shares of the income,
  each against its saved target with rules.budget.budget's `mark`.
- **Judgement** (`judge`, D326) and **triggers** (`triggers`, D325, the 5 % of Q-O192).

Outside rules/health/ and rules/plan/, so services.health.rule_version() does not change with
it; rules/plan reads only the budget's total (MonthBasis.planned_spending).
"""

import math
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from uuid import UUID

from hausbuch.rules.household.taxonomy import ONE_OFF
from hausbuch.rules.plan.levers import add_months
from hausbuch.rules.plan.spending import group_code, group_of, mean_of, planned
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.budget import (
    BudgetCheck,
    BudgetCheckKey,
    BudgetIdentity,
    BudgetJudgement,
    BudgetJudgementWord,
    BudgetProposal,
    BudgetProposalFixed,
    BudgetTargets,
    BudgetTrigger,
    BudgetTriggerKind,
    FixedBudgetCategory,
)
from hausbuch.schemas.health import ratio
from hausbuch.schemas.household import BudgetClass, HouseholdGroup
from hausbuch.schemas.plan import OneOff, SavedBudget, SavedFixedPayment, SpendingChange

from .budget import HOUSING_CODES, class_of, is_spending, mark
from .household_reference import TypedReference

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
MOVED_SHARE = Decimal("0.05")  # Q-O192, D325: more than 5 % is a change


# --- Categories ------------------------------------------------------------------------------


def category_of(
    code: C, overrides: Mapping[C, BudgetClass], one_off_codes: Collection[C] = ONE_OFF
) -> C | None:
    """The key a spending code's regular spending is budgeted under (see the module), None for
    a code no budget holds (not spending, one-off in force, no class)."""
    if not is_spending(code) or code in one_off_codes:
        return None
    if code is C.UNCATEGORIZED:
        return C.UNCATEGORIZED
    own = class_of(code, overrides, one_off_codes)
    if own is None:
        return None
    standing = group_code(group_of(code))
    if (
        standing is not None
        and standing not in one_off_codes
        and class_of(standing, overrides, one_off_codes) is own
    ):
        return standing
    return code


@dataclass(frozen=True)
class Fixed:
    """A fixed payment (D300): its series key, label, code, class, expected monthly amount and
    its window mean."""

    key: UUID
    label: str
    category: C
    budget_class: BudgetClass
    monthly: Decimal
    mean: Decimal = ZERO


@dataclass(frozen=True)
class Category:
    """A category's codes with their window means (fixed payments included) and the window
    means of the fixed payments booked on them."""

    key: C
    budget_class: BudgetClass | None
    codes: Mapping[C, Decimal]
    fixed_means: Mapping[C, Decimal] = field(default_factory=dict)

    @property
    def group(self) -> HouseholdGroup:
        return group_of(self.key)

    def variable(self, code: C) -> Decimal:
        return self.codes.get(code, ZERO) - self.fixed_means.get(code, ZERO)

    @property
    def mean(self) -> Decimal:
        """The variable part's window mean (D300), signed."""
        return sum((self.variable(c) for c in self.codes), ZERO)

    @property
    def usual(self) -> int:
        """Its usual month in whole euros, half-up, never below 0."""
        return max(0, _half_up(Fraction(self.mean)))


def categories(
    code_means: Mapping[C, Decimal],
    fixed: Sequence[Fixed],
    overrides: Mapping[C, BudgetClass],
    one_off_codes: Collection[C] = ONE_OFF,
) -> list[Category]:
    """The categories of the window's regular spending per code (`code_means`: the codes'
    window means on Notwendiges, Wünsche and „Ohne Einordnung“), ordered by key."""
    by_key: dict[C, dict[C, Decimal]] = {}
    for code, mean in code_means.items():
        key = category_of(code, overrides, one_off_codes)
        if key is not None:
            by_key.setdefault(key, {})[code] = mean
    fixed_means: dict[C, Decimal] = {}
    for f in fixed:
        fixed_means[f.category] = fixed_means.get(f.category, ZERO) + f.mean
    out = []
    for key in sorted(by_key, key=lambda c: c.value):
        codes = by_key[key]
        cls = None if key is C.UNCATEGORIZED else class_of(key, overrides, one_off_codes)
        out.append(
            Category(
                key=key,
                budget_class=cls,
                codes=codes,
                fixed_means={c: fixed_means[c] for c in codes if c in fixed_means},
            )
        )
    return out


# --- References against categories ---------------------------------------------------------


@dataclass(frozen=True)
class Unit:
    """A usable reference and the categories it bounds: `floor` and `cap` per category in whole
    euros (the unit's figure shared by their usual months)."""

    reference: TypedReference
    keys: tuple[C, ...]
    floor: Mapping[C, int]
    cap: Mapping[C, int]


def units(
    cats: Sequence[Category],
    fixed: Sequence[Fixed],
    references: Mapping[str, TypedReference],
    cap_percent: Decimal,
) -> tuple[dict[C, Unit], dict[C, TypedReference]]:
    """Each category's usable unit (only those with one) and each category's reference for the
    comparison (weak ones too); see the module."""
    member: dict[C, list[TypedReference]] = {}
    for ref in references.values():
        for cat in cats:
            if cat.budget_class is not None and set(cat.codes) & ref.codes:
                member.setdefault(cat.key, []).append(ref)
    shown = {k: refs[0] for k, refs in member.items() if len(refs) == 1}
    out: dict[C, Unit] = {}
    by_key = {c.key: c for c in cats}
    for ref in references.values():
        keys = tuple(k for k, r in shown.items() if r is ref)
        if not keys or not ref.usable:
            continue
        if len({by_key[k].budget_class for k in keys}) != 1:
            continue
        mapped_fixed = sum((f.monthly for f in fixed if f.category in ref.codes), ZERO)
        outside = sum(
            (by_key[k].variable(c) for k in keys for c in by_key[k].codes if c not in ref.codes),
            ZERO,
        )
        outside = max(ZERO, outside)
        floor = max(ZERO, ref.monthly - mapped_fixed) + outside
        cap = max(ZERO, ref.monthly * cap_percent / 100 - mapped_fixed) + outside
        weights = {k: by_key[k].usual for k in keys}
        unit = Unit(
            reference=ref,
            keys=keys,
            floor=_spread(math.ceil(floor), weights),
            cap=_spread(math.floor(cap), weights),
        )
        for k in keys:
            out[k] = unit
    return out, shown


def _spread(total: int, weights: Mapping[C, int]) -> dict[C, int]:
    """`total` shared by the weights (largest remainder, ties by the key's value); equal shares
    without any weight."""
    if not weights:
        return {}
    w = dict(weights)
    if sum(w.values()) <= 0:
        w = dict.fromkeys(w, 1)
    return _shares(total, w)


def _shares(total: int, weights: Mapping[C, int]) -> dict[C, int]:
    whole = sum(weights.values())
    exact = {k: Fraction(total * v, whole) for k, v in weights.items()}
    floors = {k: v.numerator // v.denominator for k, v in exact.items()}
    left = total - sum(floors.values())
    order = sorted(exact, key=lambda k: (-(exact[k] - floors[k]), k.value))
    for k in order[:left]:
        floors[k] += 1
    return floors


def _cut(amounts: dict[C, int], gives: Mapping[C, int], wanted: int) -> int:
    """Take up to `wanted` from `amounts` in proportion to `gives` (each at most its give);
    returns what was taken."""
    gives = {k: g for k, g in gives.items() if g > 0}
    total = sum(gives.values())
    take = min(wanted, total)
    if take <= 0:
        return 0
    for k, cut in _shares(take, gives).items():
        amounts[k] -= cut
    return take


# --- The proposal (D322) -------------------------------------------------------------------


# Whole euros against the goal plan's cents (review 3 Dec 2026): a saving short of the plan's
# need by less than this is met, until the spec aligns the plan's figures with the proposal.
ROUNDING_GAP = Decimal("1.00")


def meets(need: Decimal, saving: Decimal) -> bool:
    """Whether a planned `saving` meets the goal plan's `need` (within `ROUNDING_GAP`)."""
    return need - saving < ROUNDING_GAP


def saving_needed(
    income: Decimal, regular: Decimal, extra: Decimal, buffer_percent: Decimal
) -> Decimal:
    """The planned saving the goal's plan needs (D321, D322): income − the regular spending the
    goal was computed on + its extra a month grossed up for the buffer as the path grosses
    its wants cut (rules/goal/path.py `wants_cuts`: ÷ (1 − b), up to the cent, + 0.01 when
    b > 0), so the walk keeps the extra after the buffer."""
    wanted = max(ZERO, extra)
    if wanted > 0 and buffer_percent > 0:
        gross = Fraction(wanted) / (1 - Fraction(buffer_percent) / 100)
        wanted = (Decimal(math.ceil(gross * 100)) / 100).quantize(CENT) + CENT
    return income - regular + wanted


def whole_cancels[K](fixed: Sequence[tuple[K, Decimal]], short: Decimal) -> list[K]:
    """The fixed wants cancelled whole to free `short` a month (D322 amended 3 Dec 2026, Luis:
    „it has to be the full amount not half as there's no half subscription“): the smallest one
    that frees the rest alone; when none does, the largest, and again for what is left, until
    nothing is left or none remains. Ties by the key's text. `fixed`: (key, monthly amount),
    those of 0 or less never cancelled. In the order cancelled."""
    left = [(k, m) for k, m in fixed if m > 0]
    out: list[K] = []
    while short > 0 and left:
        closing = sorted((f for f in left if f[1] >= short), key=lambda f: (f[1], str(f[0])))
        pick = closing[0] if closing else sorted(left, key=lambda f: (-f[1], str(f[0])))[0]
        out.append(pick[0])
        left.remove(pick)
        short -= pick[1]
    return out


def propose(
    income: Decimal,
    cats: Sequence[Category],
    fixed: Sequence[Fixed],
    *,
    goal_need: Decimal | None,
    references: Mapping[str, TypedReference],
    cap_percent: Decimal,
    household_type: str | None = None,
    reference_year: int | None = None,
) -> BudgetProposal:
    """The proposal (see the module). `goal_need`: the planned saving the goal's plan needs
    (`saving_needed`), None without a goal."""
    bounded, shown = units(cats, fixed, references, cap_percent)
    amounts = {c.key: c.usual for c in cats}
    floors: dict[C, int | None] = {}
    caps: dict[C, int | None] = {}
    for c in cats:
        unit = bounded.get(c.key)
        caps[c.key] = None if unit is None else unit.cap[c.key]
        if c.budget_class is BudgetClass.WANT:
            floors[c.key] = min(c.usual, max(0, math.ceil(Fraction(c.mean) / 2)))
        elif c.budget_class is BudgetClass.NEED and unit is not None:
            floors[c.key] = min(c.usual, unit.floor[c.key])
        else:
            floors[c.key] = None
    cancelled: set[UUID] = set()
    missing = None
    if goal_need is not None:
        total = sum((f.monthly for f in fixed), ZERO) + sum(amounts.values(), ZERO)
        short = goal_need - (income - total)
        wanted = max(0, math.ceil(short))
        for budget_class in (BudgetClass.WANT, BudgetClass.NEED):
            gives = {
                c.key: amounts[c.key] - (floors[c.key] or 0)
                for c in cats
                if c.budget_class is budget_class and floors[c.key] is not None
            }
            taken = _cut(amounts, gives, wanted)
            wanted -= taken
            if budget_class is BudgetClass.WANT and wanted > 0:
                # the rest to the cent, as the goal's path frees it (rules/goal/path.py)
                rest = short - taken
                wants = [(f.key, f.monthly) for f in fixed if f.budget_class is BudgetClass.WANT]
                cancelled = set(whole_cancels(wants, rest))
                freed = sum((f.monthly for f in fixed if f.key in cancelled), ZERO)
                wanted = max(0, math.ceil(rest - freed))
    else:
        for unit in {id(u): u for u in bounded.values()}.values():
            usual = {k: amounts[k] for k in unit.keys}
            cap = sum(unit.cap.values())
            if sum(usual.values()) > cap:
                for k, v in _spread(cap, usual).items():
                    amounts[k] = min(amounts[k], v)
    fixed_total = sum((f.monthly for f in fixed if f.key not in cancelled), ZERO)
    rows = []
    for c in cats:
        ref = shown.get(c.key)
        rows.append(
            FixedBudgetCategory(
                key=c.key,
                group=c.group,
                budget_class=c.budget_class,
                usual=Decimal(c.usual).quantize(CENT),
                amount=Decimal(amounts[c.key]).quantize(CENT),
                floor=None if floors[c.key] is None else Decimal(floors[c.key]).quantize(CENT),
                cap=None if caps[c.key] is None else Decimal(caps[c.key]).quantize(CENT),
                reference_key=None if ref is None else ref.key,
                reference=None if ref is None else ref.monthly,
                reference_usable=None if ref is None else ref.usable,
            )
        )
    total = fixed_total + sum((r.amount for r in rows), ZERO)
    saving = income - total
    if goal_need is not None:
        missing = max(ZERO, goal_need - saving)
    return BudgetProposal(
        income=income,
        fixed=[
            BudgetProposalFixed(
                key=f.key,
                category=f.category,
                label=f.label,
                budget_class=f.budget_class,
                monthly=f.monthly,
                cancelled=f.key in cancelled,
            )
            for f in fixed
        ],
        categories=rows,
        total=total,
        saving=saving,
        goal_need=goal_need,
        missing=missing,
        household_type=household_type,
        reference_year=reference_year,
    )


def as_saved(
    proposal: BudgetProposal, from_month: str, income: Decimal | None = None
) -> SavedBudget:
    """The proposal as the lever: its amounts above 0 and its fixed payments; the server's
    `income_at_save` and `saving_at_save` (the proposal's own unless `income` is given)."""
    income = proposal.income if income is None else income
    return SavedBudget(
        # a category with spending keeps its line at 0 too, so it is never filled again with
        # its usual month (`unlined`)
        amounts={c.key: c.amount for c in proposal.categories if c.amount > 0 or c.usual > 0},
        fixed=[
            SavedFixedPayment(
                key=f.key,
                category=f.category,
                label=f.label,
                monthly=f.monthly,
                cancelled=f.cancelled,
            )
            for f in proposal.fixed
        ],
        from_month=from_month,
        income_at_save=income,
        saving_at_save=income - proposal.total,
    )


# --- The identity (D321) -------------------------------------------------------------------


def one_offs_in(one_offs: Iterable[OneOff], month: str) -> Decimal:
    """The month's planned one-offs as spending: − Σ their signed amounts (an expense is
    negative in the lever)."""
    return -sum((o.amount for o in one_offs if o.month == month), ZERO)


def identity(
    income: Decimal,
    budget: SavedBudget,
    one_offs: Iterable[OneOff] = (),
    month: str | None = None,
) -> BudgetIdentity:
    fixed = sum((f.monthly for f in budget.kept_fixed), ZERO)
    amounts = sum(budget.amounts.values(), ZERO)
    spent = ZERO if month is None else one_offs_in(one_offs, month)
    return BudgetIdentity(
        month=month,
        income=income,
        fixed=fixed,
        amounts=amounts,
        one_offs=spent,
        saving=income - fixed - amounts - spent,
    )


# --- The targets as a check (D323) ---------------------------------------------------------

LABELS = {
    BudgetCheckKey.NEEDS: "Notwendiges",
    BudgetCheckKey.WANTS: "Wünsche",
    BudgetCheckKey.SAVING: "Sparen",
    BudgetCheckKey.HOUSING: "Wohnen",
}


def class_sums(
    budget: SavedBudget,
    overrides: Mapping[C, BudgetClass],
    one_off_codes: Collection[C] = ONE_OFF,
) -> dict[BudgetCheckKey, Decimal]:
    """The saved budget by class: its needs, its wants (amounts and fixed payments by their
    code's class, the household's moves applied) and its housing; the saving is left at 0."""
    sums = dict.fromkeys(BudgetCheckKey, ZERO)
    items = [(code, amount) for code, amount in budget.amounts.items()]
    items += [(f.category, f.monthly) for f in budget.kept_fixed]
    for code, amount in items:
        cls = class_of(code, overrides, one_off_codes)
        if cls is BudgetClass.NEED:
            sums[BudgetCheckKey.NEEDS] += amount
        elif cls is BudgetClass.WANT:
            sums[BudgetCheckKey.WANTS] += amount
        if code in HOUSING_CODES:
            sums[BudgetCheckKey.HOUSING] += amount
    return sums


def checks(
    income: Decimal,
    budget: SavedBudget,
    targets: BudgetTargets,
    overrides: Mapping[C, BudgetClass],
    one_off_codes: Collection[C] = ONE_OFF,
) -> list[BudgetCheck]:
    """The budget's shares of the income against each saved target (none without targets); the
    shares as rules.budget's: four places half-up, None when the income is not above 0."""
    sums = class_sums(budget, overrides, one_off_codes)
    sums[BudgetCheckKey.SAVING] = income - budget.total
    target_of = {
        BudgetCheckKey.NEEDS: targets.needs_max,
        BudgetCheckKey.WANTS: targets.wants_max,
        BudgetCheckKey.SAVING: targets.saving_min,
        BudgetCheckKey.HOUSING: targets.housing_max,
    }
    out = []
    for key in BudgetCheckKey:
        share = ratio(sums[key], income) if income > 0 else None
        dot = mark(
            LABELS[key],
            share,
            sums[key],
            income,
            target_of[key],
            minimum=key is BudgetCheckKey.SAVING,
        )
        if dot is not None:
            out.append(BudgetCheck(key=key, monthly=sums[key], share=share, mark=dot))
    return out


# --- Judgement (D326) ----------------------------------------------------------------------


def judge(
    budget: SavedBudget,
    spent: Mapping[C, Decimal],
    overrides: Mapping[C, BudgetClass],
    one_off_codes: Collection[C] = ONE_OFF,
) -> list[BudgetJudgement]:
    """Each category's month (`spent`: the month's regular spending per code, one-offs left
    out) against its saved amount and the saved fixed payments booked on its codes; a category
    the month spent in without an amount is judged against 0. Ordered by key."""
    budgets: dict[C, Decimal] = dict(budget.amounts)
    for f in budget.kept_fixed:
        key = category_of(f.category, overrides, one_off_codes) or f.category
        budgets[key] = budgets.get(key, ZERO) + f.monthly
    month: dict[C, Decimal] = {}
    for code, amount in spent.items():
        key = category_of(code, overrides, one_off_codes)
        if key is not None:
            month[key] = month.get(key, ZERO) + amount
    out = []
    for key in sorted(set(budgets) | set(month), key=lambda c: c.value):
        have, used = budgets.get(key, ZERO), month.get(key, ZERO)
        left = have - used
        cls = None if key is C.UNCATEGORIZED else class_of(key, overrides, one_off_codes)
        out.append(
            BudgetJudgement(
                key=key,
                group=group_of(key),
                budget_class=cls,
                budget=have,
                spent=used,
                left=left,
                word=BudgetJudgementWord.OVER if left < 0 else BudgetJudgementWord.ON_OR_UNDER,
                over=-left if left < 0 else None,
            )
        )
    return out


# --- „Budget prüfen“ (D325) ----------------------------------------------------------------


def _moved(now: Decimal, then: Decimal) -> bool:
    if then == 0:
        return now != 0
    return abs(now - then) > abs(then) * MOVED_SHARE


def triggers(
    budget: SavedBudget,
    fixed: Sequence[Fixed],
    income: Decimal,
    goal_need: Decimal | None,
) -> list[BudgetTrigger]:
    """What changed since the save (D325): a fixed payment that appeared, ended (no longer
    listed) or whose expected monthly amount moved by more than 5 %; the mean income moved by
    more than 5 % against `income_at_save`; the goal's need above the saving the budget
    leaves (income − total). A fixed payment the budget cancels raises nothing: still paid,
    the month's judgement shows it over; ended, it went as planned."""
    out: list[BudgetTrigger] = []
    saved = {f.key: f for f in budget.fixed}
    listed = {f.key: f for f in fixed}
    for key in sorted(listed.keys() - saved.keys(), key=str):
        f = listed[key]
        out.append(
            BudgetTrigger(kind=BudgetTriggerKind.FIXED_NEW, key=key, label=f.label, now=f.monthly)
        )
    for key in sorted(saved.keys() - listed.keys(), key=str):
        s = saved[key]
        if s.cancelled:
            continue
        out.append(
            BudgetTrigger(
                kind=BudgetTriggerKind.FIXED_ENDED, key=key, label=s.label, saved=s.monthly
            )
        )
    for key in sorted(saved.keys() & listed.keys(), key=str):
        s, f = saved[key], listed[key]
        if not s.cancelled and _moved(f.monthly, s.monthly):
            out.append(
                BudgetTrigger(
                    kind=BudgetTriggerKind.FIXED_CHANGED,
                    key=key,
                    label=f.label,
                    saved=s.monthly,
                    now=f.monthly,
                )
            )
    if budget.income_at_save is not None and _moved(income, budget.income_at_save):
        out.append(
            BudgetTrigger(
                kind=BudgetTriggerKind.INCOME_MOVED, saved=budget.income_at_save, now=income
            )
        )
    saving = income - budget.total
    if goal_need is not None and not meets(goal_need, saving):
        out.append(
            BudgetTrigger(kind=BudgetTriggerKind.GOAL_NEEDS_MORE, saved=saving, now=goal_need)
        )
    return out


def fingerprint(found: Sequence[BudgetTrigger]) -> str | None:
    """The triggers' id, by kind and series only (an amount that moves again within the same
    trigger keeps it), None without a trigger; „Nicht jetzt“ stores it (`dismissed`)."""
    if not found:
        return None
    parts = sorted(f"{t.kind.value}:{'' if t.key is None else t.key}" for t in found)
    return sha256("\n".join(parts).encode()).hexdigest()[:32]


def _half_up(value: Fraction) -> int:
    sign = -1 if value < 0 else 1
    magnitude = abs(value)
    whole = magnitude.numerator // magnitude.denominator
    if magnitude - whole >= Fraction(1, 2):
        whole += 1
    return sign * whole


__all__ = [
    "Category",
    "Fixed",
    "ROUNDING_GAP",
    "as_saved",
    "meets",
    "unlined",
    "categories",
    "category_of",
    "checks",
    "fingerprint",
    "identity",
    "judge",
    "one_offs_in",
    "propose",
    "saving_needed",
    "triggers",
    "units",
]


# --- a saved budget and the spending changes (3 Dec 2026, Luis: „Can't you keep what's
# different from each and ask which one to keep when there's a collision?“) ---------------


def line_keys(
    amounts: Iterable[C],
    fixed_codes: Iterable[C],
    overrides: Mapping[C, BudgetClass],
    one_off_codes: Collection[C] = ONE_OFF,
) -> frozenset[C]:
    """The budget categories a budget holds a line for: those it gives an amount and those a
    fixed payment it lists is booked under (cancelled ones too: the budget decided them)."""
    keys = set(amounts)
    for code in fixed_codes:
        key = category_of(code, overrides, one_off_codes)
        if key is not None:
            keys.add(key)
    return frozenset(keys)


def saved_line_keys(
    budget: SavedBudget,
    overrides: Mapping[C, BudgetClass],
    one_off_codes: Collection[C] = ONE_OFF,
) -> frozenset[C]:
    return line_keys(budget.amounts, (f.category for f in budget.fixed), overrides, one_off_codes)


def unlined(
    budget: SavedBudget,
    code_means: Mapping[C, Decimal],
    overrides: Mapping[C, BudgetClass],
    one_off_codes: Collection[C] = ONE_OFF,
) -> dict[C, Decimal]:
    """The categories with spending (a usual month above 0) a saved budget holds no line for
    (`saved_line_keys`), at their usual month (fixed payments included: none is listed on
    them): counted so, never at 0, in the identity and the walk (review 3 Dec 2026)."""
    keys = saved_line_keys(budget, overrides, one_off_codes)
    return {
        c.key: Decimal(c.usual).quantize(CENT)
        for c in categories(code_means, (), overrides, one_off_codes)
        if c.key not in keys and c.usual > 0
    }


def on_line(
    change: SpendingChange,
    keys: Collection[C],
    from_month: str,
    overrides: Mapping[C, BudgetClass],
    one_off_codes: Collection[C] = ONE_OFF,
) -> C | None:
    """The budget category of `keys` a change plans in a month the budget applies to (from
    `from_month` on), else None: a change of a code no line holds, or one that ends before."""
    key = category_of(change.code, overrides, one_off_codes)
    if key is None or key not in keys:
        return None
    if change.to_month is not None and change.to_month < from_month:
        return None
    return key


def fold(base: Decimal, changes: Iterable[SpendingChange], means: Mapping[C, Decimal]) -> Decimal:
    """A category's amount with its changes folded in, as „Als Budget übernehmen“ writes it:
    `base` + Σ (planned − mean) of the changes, to the cent, never below 0."""
    total = base
    for change in changes:
        mean = mean_of(change.code, means)
        total += planned(change, mean) - mean
    return max(ZERO, total)


def outside_budget(
    changes: Iterable[SpendingChange],
    keys: Collection[C],
    from_month: str,
    overrides: Mapping[C, BudgetClass],
    one_off_codes: Collection[C] = ONE_OFF,
) -> list[SpendingChange]:
    """The guard: a saved budget and a spending change never both apply to one category in a
    month. A change on a line is cut to the months before the budget's first month, and gone
    when none is left; every other change stays as it is."""
    out = []
    for change in changes:
        if on_line(change, keys, from_month, overrides, one_off_codes) is None:
            out.append(change)
        elif change.from_month < from_month:
            out.append(change.model_copy(update={"to_month": add_months(from_month, -1)}))
    return out
