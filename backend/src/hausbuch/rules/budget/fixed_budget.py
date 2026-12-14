"""The fixed budget in euros (docs/phases/phase-10.md §7.15, D320–D326). Fixtures:
tests/fixtures/phase10/budget_proposal.yaml, budget_identity.yaml. Pure: no I/O.

- **Categories** (Q-O197: per category as Monat lists them). A spending code's category key is
  the code that stands for its group (rules.plan.spending.group_code: a group's fallback, or a
  group's only code) when that code has the same class, else the code itself; `uncategorized`
  is its own category without a class; a one-off code in force has none (D307: it is never in
  a budget). So Lebensmittel is one amount for hh_groceries, hh_supermarket and hh_bakery
  (hh_drugstore is a group of its own since phase 10 D671), while hh_taxi (a want in the needs'
  Mobilität) keeps its own.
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

from hausbuch.rules.household.taxonomy import FORMER_MEMBERS, ONE_OFF, RETIRED
from hausbuch.rules.plan.levers import add_months
from hausbuch.rules.plan.spending import group_code, group_of, mean_of, planned
from hausbuch.rules.plan.surplus import buffer_of
from hausbuch.rules.recurring.series import BAND  # D296's amount band (D657)
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.budget import (
    BudgetCheck,
    BudgetCheckKey,
    BudgetIdentity,
    BudgetJudgement,
    BudgetJudgementGroup,
    BudgetJudgementWord,
    BudgetKeepCover,
    BudgetProposal,
    BudgetProposalFixed,
    BudgetTargets,
    BudgetTrigger,
    BudgetTriggerKind,
    FixedBudgetCategory,
)
from hausbuch.schemas.goal_details import GoalBudgetBridge, GoalCutsBridge
from hausbuch.schemas.health import ratio
from hausbuch.schemas.household import BudgetClass, HouseholdGroup
from hausbuch.schemas.plan import OneOff, SavedBudget, SavedFixedPayment, SpendingChange

from .budget import HOUSING_CODES, class_of, is_spending, mark
from .household_reference import TypedReference

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
# The codes a legacy line (retired_in) still stands for: D658's retired hh_subscriptions its
# former codes; phase 10 D671 (§7.60): a Lebensmittel line of a budget saved before Drogerie
# became a group of its own, hh_drugstore (only in the budget: a spending change of
# hh_groceries plans Lebensmittel without it, rules.plan.spending.members).
LEGACY_COVERS = {**FORMER_MEMBERS, C.HH_GROCERIES: frozenset({C.HH_DRUGSTORE})}
MOVED_SHARE = Decimal("0.05")  # Q-O192, D325: more than 5 % is a change


# --- Categories ------------------------------------------------------------------------------


def category_of(
    code: C,
    overrides: Mapping[C, BudgetClass],
    one_off_codes: Collection[C] = ONE_OFF,
    retired: Collection[C] = (),
) -> C | None:
    """The key a spending code's regular spending is budgeted under (see the module), None for
    a code no budget holds (not spending, one-off in force, no class). `retired`: the legacy
    lines a saved budget holds (`retired_in`); such a line still stands for the codes of its
    class it stood for when it was saved (LEGACY_COVERS; phase 10 D658: a budget saved with
    „Abos & Verträge“ keeps covering streaming and software; D671: a Lebensmittel line saved
    before Drogerie left it keeps covering hh_drugstore)."""
    if not is_spending(code) or code in one_off_codes:
        return None
    if code is C.UNCATEGORIZED:
        return C.UNCATEGORIZED
    own = class_of(code, overrides, one_off_codes)
    if own is None:
        return None
    for key in retired:
        if (
            code in LEGACY_COVERS.get(key, ())
            and key not in one_off_codes
            and class_of(key, overrides, one_off_codes) is own
        ):
            return key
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
    retired: Collection[C] = (),
) -> list[Category]:
    """The categories of the window's regular spending per code (`code_means`: the codes'
    window means on Notwendiges, Wünsche and „Ohne Einordnung“), ordered by key; `retired` as
    in category_of (a saved budget's retired lines)."""
    by_key: dict[C, dict[C, Decimal]] = {}
    for code, mean in code_means.items():
        key = category_of(code, overrides, one_off_codes, retired)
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


def gross(extra: Decimal, buffer_percent: Decimal) -> Decimal:
    """An extra a month grossed up for the buffer (phase 9 keeps the buffer back from every
    positive free month, so a cut reaches the walk only at 1 − buffer): ÷ (1 − b), up to the
    cent, + 0.01 when b > 0; the extra itself without a buffer, 0 for none."""
    wanted = max(ZERO, extra)
    if wanted > 0 and buffer_percent > 0:
        up = Fraction(wanted) / (1 - Fraction(buffer_percent) / 100)
        wanted = (Decimal(math.ceil(up * 100)) / 100).quantize(CENT) + CENT
    return wanted


def saving_needed(
    income: Decimal, regular: Decimal, extra: Decimal, buffer_percent: Decimal
) -> Decimal:
    """The planned saving the goal's plan needs (D321, D322): income − the regular spending the
    goal was computed on + its extra a month grossed up for the buffer (`gross`), so the walk
    keeps the extra after the buffer."""
    return income - regular + gross(extra, buffer_percent)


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
    kept_categories: Collection[C] = frozenset(),
    kept_fixed: Collection[UUID] = frozenset(),
) -> BudgetProposal:
    """The proposal (see the module). `goal_need`: the planned saving the goal's plan needs
    (`saving_needed`), None without a goal. §7.18 (c) 3, D331: a category in
    `kept_categories` keeps its usual month (its floor) and a fixed payment in `kept_fixed` is
    offered to no chooser, so the same amount is looked for in the other wants first; what
    stays short is `missing`."""
    bounded, shown = units(cats, fixed, references, cap_percent)
    amounts = {c.key: c.usual for c in cats}
    floors: dict[C, int | None] = {}
    caps: dict[C, int | None] = {}
    for c in cats:
        unit = bounded.get(c.key)
        caps[c.key] = None if unit is None else unit.cap[c.key]
        if c.key in kept_categories and c.budget_class is not None:
            floors[c.key] = c.usual
        elif c.budget_class is BudgetClass.WANT:
            floors[c.key] = _want_floor(c)
        elif c.budget_class is BudgetClass.NEED and unit is not None:
            floors[c.key] = min(c.usual, unit.floor[c.key])
        else:
            floors[c.key] = None
    cancelled: set[UUID] = set()
    missing = None
    if goal_need is not None:
        total = usual_total(cats, fixed)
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
                wants = [
                    (f.key, f.monthly)
                    for f in fixed
                    if f.budget_class is BudgetClass.WANT and f.key not in kept_fixed
                ]
                cancelled = set(whole_cancels(wants, rest))
                freed = sum((f.monthly for f in fixed if f.key in cancelled), ZERO)
                wanted = max(0, math.ceil(rest - freed))
    else:
        for unit in {id(u): u for u in bounded.values()}.values():
            usual = {k: amounts[k] for k in unit.keys}
            cap = sum(unit.cap.values())
            if sum(usual.values()) > cap:
                for k, v in _spread(cap, usual).items():
                    if k not in kept_categories:  # a kept category is never lowered (D331)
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
                kept=c.key in kept_categories,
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
                kept=f.key in kept_fixed,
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


def _want_floor(c: Category) -> int:
    """How far the proposal cuts a want category: ⌈its mean ÷ 2⌉, never below 0 or above its
    usual month. §7.55 2, D659 (13 Dec 2026, reverses D330's exception for Abos & Verträge):
    every want category alike, the former subscription categories too; a series is still cut
    only whole, as a fixed want (`whole_cancels`)."""
    return min(c.usual, max(0, math.ceil(Fraction(c.mean) / 2)))


def usual_total(cats: Sequence[Category], fixed: Sequence[Fixed]) -> Decimal:
    """The proposal's base: every fixed payment at its monthly amount and every category at its
    usual month."""
    return sum((f.monthly for f in fixed), ZERO) + sum((Decimal(c.usual) for c in cats), ZERO)


def usual_wants(cats: Sequence[Category], fixed: Sequence[Fixed]) -> Decimal:
    """The wants of the proposal's base: the want categories' usual months and the fixed wants."""
    want = BudgetClass.WANT
    return sum((f.monthly for f in fixed if f.budget_class is want), ZERO) + sum(
        (Decimal(c.usual) for c in cats if c.budget_class is want), ZERO
    )


def wants_of(proposal: BudgetProposal) -> Decimal:
    """A proposal's wants: its want categories and the fixed wants it keeps (as `class_sums`
    reads the budget it saves)."""
    want = BudgetClass.WANT
    return sum(
        (f.monthly for f in proposal.fixed if f.budget_class is want and not f.cancelled), ZERO
    ) + sum((r.amount for r in proposal.categories if r.budget_class is want), ZERO)


# --- The goal's plan reads the proposal (§7.15 „The plan reads the proposal“, 4 Dec 2026) -----
#
# Luis, 3 Dec 2026: „The goal triggers the calculation of the budget … They're not two separate
# paths.“ The goal's plan (rules/goal) cuts nothing on its own: for an extra a month it reads
# `propose` for the need that extra makes (`plan_cut`), and its room is the largest whole euro
# the wants alone close (`plan_room`). Fixtures: tests/fixtures/phase10/goal_path.yaml.


@dataclass(frozen=True)
class Basis:
    """What the proposal reads besides the window's means: the fixed payments the Budget lists
    (D300), the references for the household's type (D324) with the table's cap, year and the
    type, the household's class moves and the codes one-off in force (D307)."""

    fixed: tuple[Fixed, ...] = ()
    references: Mapping[str, TypedReference] = field(default_factory=dict)
    overrides: Mapping[C, BudgetClass] = field(default_factory=dict)
    one_off_codes: frozenset[C] = ONE_OFF
    cap_percent: Decimal = Decimal("125")  # read without a goal only; the plan passes one
    household_type: str | None = None
    reference_year: int | None = None
    # §7.18 (c), D331: what a member keeps („Behalten“): never cut, by the proposal or the plan
    kept_categories: frozenset[C] = frozenset()
    kept_fixed: frozenset[UUID] = frozenset()

    def categories(self, code_means: Mapping[C, Decimal]) -> list[Category]:
        return categories(code_means, self.fixed, self.overrides, self.one_off_codes)


def plan_room(
    regular: Decimal,
    cats: Sequence[Category],
    fixed: Sequence[Fixed],
    buffer_percent: Decimal,
    *,
    kept_categories: Collection[C] = frozenset(),
    kept_fixed: Collection[UUID] = frozenset(),
) -> Decimal:
    """The goal plan's room: the largest whole euro e ≥ 0 a month whose need (`saving_needed`)
    the wants alone close, every want category at most down to its floor and the fixed wants
    cancelled whole, so `propose` meets it without its needs step: gross(e) ≤ the regular
    spending − M, M the most-cut budget (the base less what the wants give); a refund lowers
    neither (Luis, 4 Dec 2026: „Don't count on refunds“). 0 when even e = 0 is not closed so.
    §7.18 (c) 4, D331: a kept category and a kept fixed want give nothing."""
    want = BudgetClass.WANT
    variable = sum(
        (
            Decimal(c.usual - _want_floor(c))
            for c in cats
            if c.budget_class is want and c.key not in kept_categories
        ),
        ZERO,
    )
    whole = sum(
        (
            f.monthly
            for f in fixed
            if f.budget_class is want and f.monthly > 0 and f.key not in kept_fixed
        ),
        ZERO,
    )
    gives = variable + whole
    limit = regular - (usual_total(cats, fixed) - gives)
    if limit <= 0 or buffer_percent >= 100:
        return ZERO
    e = math.floor(Fraction(limit) * (1 - Fraction(buffer_percent) / 100))
    while e > 0 and gross(Decimal(e), buffer_percent) > limit:
        e -= 1
    return Decimal(e).quantize(CENT)


def basis_proposal(
    income: Decimal,
    cats: Sequence[Category],
    basis: Basis,
    goal_need: Decimal | None,
    kept_categories: Collection[C] | None = None,
    kept_fixed: Collection[UUID] | None = None,
) -> BudgetProposal:
    """`propose` under the basis (its fixed payments, references and keeps, unless given)."""
    return propose(
        income,
        cats,
        basis.fixed,
        goal_need=goal_need,
        references=basis.references,
        cap_percent=basis.cap_percent,
        household_type=basis.household_type,
        reference_year=basis.reference_year,
        kept_categories=basis.kept_categories if kept_categories is None else kept_categories,
        kept_fixed=basis.kept_fixed if kept_fixed is None else kept_fixed,
    )


def keep_covers(with_keep: BudgetProposal, without_keep: BudgetProposal) -> list[BudgetKeepCover]:
    """Phase 10 §7.24 (b) 4, D358: what the proposal with a keep cuts more than the one without
    it, the kept item itself left out by the caller: each category lowered further (`more` the
    difference) and each fixed payment cancelled only with the keep (`more` its monthly)."""
    before = {c.key: c.amount for c in without_keep.categories}
    cancelled = {f.key for f in without_keep.fixed if f.cancelled}
    out = [
        BudgetKeepCover(key=c.key, more=before[c.key] - c.amount)
        for c in with_keep.categories
        if c.key in before and c.amount < before[c.key]
    ]
    out += [
        BudgetKeepCover(key=f.category, fixed_key=f.key, label=f.label, more=f.monthly)
        for f in with_keep.fixed
        if f.cancelled and f.key not in cancelled
    ]
    return out


def plan_cut(
    income: Decimal,
    regular: Decimal,
    cats: Sequence[Category],
    basis: Basis,
    extra: Decimal,
    buffer_percent: Decimal,
) -> BudgetProposal | None:
    """The proposal for the need an extra of `extra` a month makes (`saving_needed`); None for
    an extra of 0, which cuts nothing (on track, or step 2 at a room of 0)."""
    if extra <= 0:
        return None
    return propose(
        income,
        cats,
        basis.fixed,
        goal_need=saving_needed(income, regular, extra, buffer_percent),
        references=basis.references,
        cap_percent=basis.cap_percent,
        household_type=basis.household_type,
        reference_year=basis.reference_year,
        kept_categories=basis.kept_categories,
        kept_fixed=basis.kept_fixed,
    )


def basis_room(
    regular: Decimal, cats: Sequence[Category], basis: Basis, buffer_percent: Decimal
) -> Decimal:
    """`plan_room` under the basis' fixed payments and keeps."""
    return plan_room(
        regular,
        cats,
        basis.fixed,
        buffer_percent,
        kept_categories=basis.kept_categories,
        kept_fixed=basis.kept_fixed,
    )


# --- §7.18 (b), D330: every cut listed once --------------------------------------------------


@dataclass(frozen=True)
class Cut:
    """One row of a cuts list: a category's own variable part (`fixed_key` None; `before` its
    usual month, `after` the proposal's amount, the fixed payments booked on it not folded in)
    or one cancelled fixed payment (`fixed_key` its series, `key` its code, `label` its payee,
    `before` its monthly amount, `after` 0)."""

    key: C
    budget_class: BudgetClass | None
    before: Decimal
    after: Decimal
    fixed_key: UUID | None = None
    label: str | None = None


def cuts(proposal: BudgetProposal) -> list[Cut]:
    """The proposal's cuts, each once (§7.18 (b)): the categories below their usual month, by
    key, then the cancelled fixed payments in the proposal's order. A category at its usual
    month has no row, so „Abos & Verträge“ is never a cut beside its own subscriptions."""
    out = [
        Cut(key=c.key, budget_class=c.budget_class, before=c.usual, after=c.amount)
        for c in sorted(proposal.categories, key=lambda c: c.key.value)
        if c.amount < c.usual
    ]
    out += [
        Cut(
            key=f.category,
            budget_class=f.budget_class,
            before=f.monthly,
            after=ZERO,
            fixed_key=f.key,
            label=f.label,
        )
        for f in proposal.fixed
        if f.cancelled
    ]
    return out


# --- §7.18 (c), D331: „Behalten“ ----------------------------------------------------------------


@dataclass(frozen=True)
class KeepAnswer:
    """One stored answer (budget_keep): on a category, or on a series by payee key and
    interval; `keep` True for „Behalten“, False for „Nicht mehr behalten“."""

    keep: bool
    category: C | None = None
    series: tuple[str, str] | None = None


def keeps_in_force(
    answers: Iterable[KeepAnswer],
) -> tuple[frozenset[C], frozenset[tuple[str, str]]]:
    """The kept categories and series: per target the newest answer counts (`answers` oldest
    first); a release, or no answer, keeps nothing."""
    newest: dict[object, KeepAnswer] = {}
    for a in answers:
        newest[a.category if a.category is not None else a.series] = a
    cats = frozenset(a.category for a in newest.values() if a.keep and a.category is not None)
    series = frozenset(a.series for a in newest.values() if a.keep and a.series is not None)
    return cats, series


def kept_missing(extra_needed: Decimal, room: Decimal) -> Decimal:
    """What the plan still misses a month with the keeps (§7.18 (c) 4): the extra the goal
    needs at the typed rates less the room under the keeps, at least 0."""
    return max(ZERO, extra_needed - room)


# --- §7.18 (d), D332 (Q-O203 „A“): the budget's saving and the plan as one figure ---------------


def budget_bridge(
    saving: Decimal,
    rental_cash: Decimal,
    buffer_percent: Decimal,
    anlegbar: Decimal,
    extra: Decimal,
    source: str,
) -> GoalBudgetBridge:
    """Chain 1, budget → plan: the budget's saving `saving` (a steady month) plus the rental
    cash, less the walk's buffer on that free cash (rules/plan/surplus `buffer_of`, as
    rules/plan/levers `month_at` takes it), is what the walk invests under that budget; the
    plan is Anlegbar + extra, and the rest is extra saving."""
    free = saving + rental_cash
    buffer = buffer_of(free, buffer_percent)
    invested = free - buffer
    plan = anlegbar + extra
    return GoalBudgetBridge(
        source=source,
        saving=saving,
        rental_cash=rental_cash,
        buffer=buffer,
        invested=invested,
        anlegbar=anlegbar,
        plan=plan,
        extra_saving=invested - plan,
    )


def cuts_bridge(
    proposal: BudgetProposal,
    cats: Sequence[Category],
    fixed: Sequence[Fixed],
    regular: Decimal,
    extra: Decimal,
    buffer_percent: Decimal,
) -> GoalCutsBridge | None:
    """Chain 2, extra → cuts, for the proposal made for the need of `extra` a month (its
    `goal_need`, `saving_needed`): the extra, the buffer's gross-up, the base above the
    measured regular spending `regular` in its three parts, and the overshoot add up to the
    cuts. None without a need, or when the regular spending is not the categories' and the
    fixed payments' window means (a code outside every category), so the parts cannot name
    the base."""
    if proposal.goal_need is None:
        return None
    refunds = sum((-c.mean for c in cats if c.mean < 0), ZERO)
    rounding = sum((Decimal(c.usual) - c.mean for c in cats if c.mean >= 0), ZERO)
    above = sum((f.monthly - f.mean for f in fixed), ZERO)
    base = usual_total(cats, fixed) - regular
    if refunds + rounding + above != base:
        return None
    return GoalCutsBridge(
        extra=extra,
        buffer_on_extra=gross(extra, buffer_percent) - extra,
        base=base,
        refunds=refunds,
        fixed_above_mean=above,
        rounding=rounding,
        overshoot=proposal.saving - proposal.goal_need,
        cuts=usual_total(cats, fixed) - proposal.total,
    )


@dataclass(frozen=True)
class WantLine:
    """A want category a proposal lowers: its line before (usual month + the fixed wants booked
    on it) and after (the proposal's amount + the fixed wants it keeps)."""

    key: C
    before: Decimal
    after: Decimal


def want_lines(proposal: BudgetProposal, basis: Basis) -> list[WantLine]:
    """The want categories `proposal` lowers, ordered by key."""
    before: dict[C, Decimal] = {}
    after: dict[C, Decimal] = {}
    for r in proposal.categories:
        if r.budget_class is BudgetClass.WANT:
            before[r.key] = before.get(r.key, ZERO) + r.usual
            after[r.key] = after.get(r.key, ZERO) + r.amount
    for f in proposal.fixed:
        if f.budget_class is not BudgetClass.WANT:
            continue
        key = category_of(f.category, basis.overrides, basis.one_off_codes) or f.category
        before[key] = before.get(key, ZERO) + f.monthly
        after[key] = after.get(key, ZERO) + (ZERO if f.cancelled else f.monthly)
    return [
        WantLine(key=k, before=before[k], after=after[k])
        for k in sorted(before, key=lambda c: c.value)
        if after[k] < before[k]
    ]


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
    the month spent in without an amount is judged against 0. Ordered by key. Phase 10 D658:
    a budget saved on the retired hh_subscriptions judges the former group's codes against it,
    as `unlined` and `on_line` read it, until it is saved again."""
    retired = retired_in(budget.amounts)
    budgets: dict[C, Decimal] = dict(budget.amounts)
    for f in budget.kept_fixed:
        key = category_of(f.category, overrides, one_off_codes, retired) or f.category
        budgets[key] = budgets.get(key, ZERO) + f.monthly
    month: dict[C, Decimal] = {}
    for code, amount in spent.items():
        key = category_of(code, overrides, one_off_codes, retired)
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


def judge_groups(rows: Sequence[BudgetJudgement]) -> list[BudgetJudgementGroup]:
    """§7.50 1 (D648): the judgement's rows summed per class and spending group, for the
    category panel's chips; a row without a class (Ohne Kategorie) is in no group of Notwendiges
    or Wünsche. Ordered by class, then group."""
    sums: dict[tuple[BudgetClass, HouseholdGroup], tuple[Decimal, Decimal]] = {}
    for row in rows:
        if row.budget_class is None:
            continue
        have, used = sums.get((row.budget_class, row.group), (ZERO, ZERO))
        sums[(row.budget_class, row.group)] = (have + row.budget, used + row.spent)
    return [
        BudgetJudgementGroup(
            budget_class=cls, group=group, budget=have, spent=used, left=have - used
        )
        for (cls, group), (have, used) in sorted(
            sums.items(), key=lambda kv: (kv[0][0].value, kv[0][1].value)
        )
    ]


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
    *,
    kept_categories: Mapping[C, Decimal] | None = None,
    kept_fixed: Collection[UUID] = frozenset(),
    merged: Mapping[UUID, str] | None = None,
) -> list[BudgetTrigger]:
    """What changed since the save (D325): a fixed payment that appeared, ended (no longer
    listed) or whose expected monthly amount moved by more than 5 %; the mean income moved by
    more than 5 % against `income_at_save`; the goal's need above the saving the budget
    leaves (income − total). A fixed payment the budget cancels raises nothing: still paid,
    the month's judgement shows it over; ended, it went as planned. §7.18 (c) 5, D331
    (`kept_cut`): the budget holds a kept category below its usual month (`kept_categories`:
    each kept category's usual month) or cancels a kept fixed payment. §7.54, D657 (`merged`:
    per saved key the label of the listed payment its payee now belongs to, `merged_into`): a
    saved fixed payment not listed any more raises `fixed_merged` under that label instead of
    `fixed_ended`."""
    out: list[BudgetTrigger] = []
    merged = merged or {}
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
        if key in merged:
            out.append(
                BudgetTrigger(
                    kind=BudgetTriggerKind.FIXED_MERGED,
                    key=key,
                    label=merged[key],
                    saved=s.monthly,
                )
            )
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
    # in the budget's whole euros (review of PR #899): its total above the largest whole-euro
    # total that meets the need, rounded up, so a gap of cents never raises it, a euro does
    if goal_need is not None and budget.total > _ceil_euro(income - goal_need):
        out.append(
            BudgetTrigger(kind=BudgetTriggerKind.GOAL_NEEDS_MORE, saved=saving, now=goal_need)
        )
    for code, usual in sorted((kept_categories or {}).items(), key=lambda kv: kv[0].value):
        amount = budget.amounts.get(code)
        if amount is not None and amount < usual:
            out.append(
                BudgetTrigger(kind=BudgetTriggerKind.KEPT_CUT, code=code, saved=amount, now=usual)
            )
    for key in sorted(saved.keys() & set(kept_fixed), key=str):
        s = saved[key]
        if s.cancelled:
            out.append(
                BudgetTrigger(
                    kind=BudgetTriggerKind.KEPT_CUT,
                    key=key,
                    label=s.label,
                    saved=ZERO,
                    now=s.monthly,
                )
            )
    return out


def merged_into(
    budget: SavedBudget,
    fixed: Sequence[Fixed],
    held: Mapping[UUID, UUID],
    mates: Mapping[UUID, Collection[UUID]],
) -> dict[UUID, str]:
    """§7.54, D657: per saved fixed payment that is neither cancelled nor listed any more, the
    label of the listed fixed payment it was a duplicate of. `held`: an allocation → the
    listed key whose series holds that payment; `mates`: a saved key → the listed keys whose
    payments' texts are its key payment's payee (rules.recurring.series `joined_payees`,
    D652). A saved key its listed series holds is that one's; else one of its mates within
    D296's band of the saved amount (two subscriptions of one merchant at clearly different
    amounts stay apart, so one that really ended still reads ended), the nearest amount, then
    by label and key; else none (it ended). Only a listed payment the budget also holds, not
    cancelled, counts: a series whose key moved to an older payment (an older statement
    imported) was in the budget once, so it still reads ended and new, as before."""
    holds = {s.key for s in budget.fixed if not s.cancelled}
    shown = {f.key for f in fixed}
    listed = {f.key: f for f in fixed if f.key in holds}
    out: dict[UUID, str] = {}
    for s in budget.fixed:
        if s.cancelled or s.key in shown:
            continue
        holder = held.get(s.key)
        if holder in listed:
            out[s.key] = listed[holder].label
            continue
        near = [
            listed[k]
            for k in mates.get(s.key, ())
            if k in listed and abs(listed[k].monthly - s.monthly) <= listed[k].monthly * BAND
        ]
        if near:
            best = min(near, key=lambda f: (abs(f.monthly - s.monthly), f.label, str(f.key)))
            out[s.key] = best.label
    return out


def _ceil_euro(value: Decimal) -> Decimal:
    return Decimal(math.ceil(value)).quantize(CENT)


def fingerprint(found: Sequence[BudgetTrigger]) -> str | None:
    """The triggers' id, by kind and series only (an amount that moves again within the same
    trigger keeps it), None without a trigger; „Nicht jetzt“ stores it (`dismissed`)."""
    if not found:
        return None
    parts = sorted(f"{t.kind.value}:{t.key or t.code or ''}" for t in found)
    return sha256("\n".join(parts).encode()).hexdigest()[:32]


def proposal_fingerprint(
    proposal: BudgetProposal, kept_categories: Collection[C], kept_fixed: Collection[UUID]
) -> str:
    """The proposal's id as a save sends it back (§7.18 (c), D349): the income, its amounts by
    category, each fixed payment listed (key, monthly, cancelled) and the keeps in force, each
    sorted, amounts to the cent. What POST /household-budget/fixed saves or saves beside the
    amounts, and nothing else: a write elsewhere in the workspace that leaves the proposal as
    it was keeps it, so it refuses no save of a proposal still today's."""
    parts = [f"i:{proposal.income.quantize(CENT)}"]
    parts += [f"a:{c.key.value}={c.amount.quantize(CENT)}" for c in proposal.categories]
    parts += [f"x:{f.key}={f.monthly.quantize(CENT)}:{int(f.cancelled)}" for f in proposal.fixed]
    parts += [f"k:{code.value}" for code in kept_categories]
    parts += [f"f:{key}" for key in kept_fixed]
    return sha256("\n".join(sorted(parts)).encode()).hexdigest()[:32]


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
    "as_saved",
    "unlined",
    "categories",
    "category_of",
    "retired_in",
    "checks",
    "fingerprint",
    "identity",
    "judge",
    "one_offs_in",
    "propose",
    "proposal_fingerprint",
    "saving_needed",
    "triggers",
    "units",
]


# --- a saved budget and the spending changes (3 Dec 2026, Luis: „Can't you keep what's
# different from each and ask which one to keep when there's a collision?“) ---------------


def retired_in(amounts: Iterable[C]) -> frozenset[C]:
    """The legacy lines a budget gives an amount, category_of's `retired`: phase 10 D658's
    retired keys (a budget saved before „Abos & Verträge“ went holds `hh_subscriptions`), and
    since D671 a Lebensmittel line (`hh_groceries`) beside no Drogerie line (`hh_drugstore`): a
    budget saved before Drogerie left Lebensmittel, whose Lebensmittel amount was sized with the
    drugstore's spending. A write keeps such a line only while the budget in force holds it
    (services.fixed_budget.legacy_keys), so a budget already on today's keys is never read so."""
    keys = set(amounts)
    legacy = set(RETIRED & keys)
    if C.HH_GROCERIES in keys and C.HH_DRUGSTORE not in keys:
        legacy.add(C.HH_GROCERIES)
    return frozenset(legacy)


def line_keys(
    amounts: Iterable[C],
    fixed_codes: Iterable[C],
    overrides: Mapping[C, BudgetClass],
    one_off_codes: Collection[C] = ONE_OFF,
    retired: Collection[C] | None = None,
) -> frozenset[C]:
    """The budget categories a budget holds a line for: those it gives an amount and those a
    fixed payment it lists is booked under (cancelled ones too: the budget decided them); a
    fixed payment on a code a retired line stands for under that line (D658). `retired`: the
    legacy lines, by default those of the amounts (`retired_in`); a write passes the ones it
    keeps (services.fixed_budget.written_legacy, D671)."""
    keys = set(amounts)
    retired = retired_in(keys) if retired is None else retired
    for code in fixed_codes:
        key = category_of(code, overrides, one_off_codes, retired)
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
    retired = retired_in(budget.amounts)
    return {
        c.key: Decimal(c.usual).quantize(CENT)
        for c in categories(code_means, (), overrides, one_off_codes, retired)
        if c.key not in keys and c.usual > 0
    }


def on_line(
    change: SpendingChange,
    keys: Collection[C],
    from_month: str,
    overrides: Mapping[C, BudgetClass],
    one_off_codes: Collection[C] = ONE_OFF,
    retired: Collection[C] | None = None,
) -> C | None:
    """The budget category of `keys` a change plans in a month the budget applies to (from
    `from_month` on), else None: a change of a code no line holds, or one that ends before. A
    retired line among `keys` holds the codes it stood for (D658); `retired` as in line_keys."""
    legacy = retired_in(keys) if retired is None else retired
    key = category_of(change.code, overrides, one_off_codes, legacy)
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
