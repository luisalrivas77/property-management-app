"""The Budget: needs, wants and saving against the household's own targets, and the month card
of Konten › Umsätze (docs/phases/phase-10.md D269, D272–D276, §4, §6; no migration).

Phase 10 step 0 writes the shapes; step 1 fills them (rules/budget/, services/budget.py,
rules/account_month.py). The Budget is a partition of phase 9's household month over the same
window (D273): Notwendiges + Wünsche + Ohne Einordnung + Sparen = E, the window's income, so
Sparen ÷ E is phase 9's Sparquote; the one-offs („Einmalig im Zeitraum“) stand beside the
partition, not in it, and Sparen is the income less the regular spending (§7.12 (c), D308,
amended 25 Nov 2026; until then the one-offs were a line of the partition). Every figure is
computed on read and never stored; only the targets and the class overrides are stored, in
the default household scenario's levers (D274). Amounts are exact sums to the cent or monthly
means apportioned by largest remainder; shares are of E, four places half-up, None when E ≤ 0.
"""

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, model_validator

from .allocation import AllocationCategory
from .common import _STRING_ONLY, Money, NonNegativeMoney, Schema, _string_schema
from .enums import AccountKind
from .health import HealthTodo, NameSource, PayeeNameText, Window, YearMonth
from .household import BudgetClass, HouseholdGroup
from .household import SavingsRate as Ratio  # signed, four places
from .recurring import RecurringInterval, RecurringState

# A target in percent of the income (D274): 0 to 100, one place.
BudgetPercent = Annotated[
    Decimal,
    Field(ge=0, le=100, max_digits=4, decimal_places=1),
    _STRING_ONLY,
    _string_schema(1),
]
# A gap in percentage points (D274's sentence): signed, one place.
Points = Annotated[
    Decimal,
    Field(max_digits=7, decimal_places=1),
    _STRING_ONLY,
    _string_schema(1, signed=True),
]


# --- The levers (D274): stored in household_scenario.levers --------------------------------


class BudgetTargets(Schema):
    """The household's own targets, each a percent of the income with one place, None while
    not set (no mark then). Needs, wants and the housing share are maxima, saving a minimum.
    No default and no proposal: a reference's one tap only fills the form (D275)."""

    needs_max: BudgetPercent | None = None
    wants_max: BudgetPercent | None = None
    saving_min: BudgetPercent | None = None
    housing_max: BudgetPercent | None = None


# --- The Budget (D273–D276, §6) -----------------------------------------------------------


class BudgetLineKey(StrEnum):
    """The lines of the partition, in this order on screen (D272, D273)."""

    NEED = "need"  # Notwendiges
    WANT = "want"  # Wünsche
    # „Einmalig im Zeitraum“: served beside the partition (BudgetView.one_off), never in
    # `lines` (D308, 25 Nov 2026)
    ONE_OFF = "one_off"
    UNCATEGORIZED = "uncategorized"  # Ohne Einordnung, shown only when not zero
    SAVING = "saving"  # Sparen = E − A


class BudgetMarkColour(StrEnum):
    """D274: green when the target is met, amber when it is missed; never red."""

    GREEN = "green"
    AMBER = "amber"


class BudgetMark(Schema):
    """A line's or the housing share's mark against its target, with the sentence that says by
    how many points and euros a month it meets or misses it (D274). Computed on read."""

    colour: BudgetMarkColour
    target: BudgetPercent
    gap_points: Points  # share − target, in points; signed
    gap_monthly: Money  # monthly amount − the target's amount of the monthly income; signed
    # the target's amount of the monthly income, to the cent (Haushalt's Budget line, §7.6):
    # „Notwendiges 1.900 von 2.000 €“; gap_monthly = monthly − at_target
    at_target: Money
    text: str


class BudgetCode(Schema):
    """One code inside a line or the housing share: its window mean (largest remainder within
    its line, D273), the class shown (the override, else the taxonomy's) and the default."""

    category: AllocationCategory
    group: HouseholdGroup
    budget_class: BudgetClass | None = None  # None for the one-off line and uncategorized
    default_class: BudgetClass | None = None
    overridden: bool = False
    monthly: Money
    total: Money  # the window's sum


class BudgetFixedPayment(Schema):
    """One fixed payment inside Notwendiges or Wünsche (§7.10 (c), D300): a recurring series
    of D296 that GET /household/recurring lists (active or maybe ended, not hidden as „kein
    Abo“) whose newest payment's code the Budget places in the class. `key` is the id of the
    series' oldest payment, the opaque id the recurring panel uses (never the payee's words);
    `monthly` the expected monthly amount (the yearly total ÷ 12, to the cent half-up); `mean`
    the series' payments the Budget counts in the class inside the window, ÷ the window's
    months, to the cent half-up."""

    key: UUID
    label: str
    category: AllocationCategory  # the newest payment's code
    interval: RecurringInterval
    state: RecurringState
    monthly: NonNegativeMoney
    mean: Money
    change: Money | None = None
    since: YearMonth | None = None
    # Phase 10 §7.55 3, D660: its payee group's name, a member's or the AI's; None while it has
    # none (the screen shows `label`)
    name: PayeeNameText | None = None
    name_source: NameSource | None = None


class BudgetNamedFixed(Schema):
    """Phase 10 §7.55 3, D660: the fixed payments of one name shown as one row, for display
    only: `name` the rows' name (or label) as the first row has it, `name_source` its source
    (None for a label), `keys` the rows' keys in `fixed`'s order, `monthly` and `mean` their
    sums (served so the screen sums nothing, D269). Two rows are one name when their names
    (else labels) are equal with case ignored."""

    name: str
    name_source: NameSource | None = None
    keys: list[UUID] = Field(min_length=1)
    monthly: NonNegativeMoney
    mean: Money


class BudgetGroup(Schema):
    """One spending group's codes on a Budget line (phase 10 §7.14, mockup 33a frame 14: a
    category opened from Notwendiges or Wünsche, „Wohnen 1.240 € · 23 % des Einkommens“), set
    by services.budget, read only: `monthly` = Σ the line's codes of the group's `monthly`, so
    the groups add up to the line's mean; `total` = Σ their `total`; `share` = total ÷ ΣE, as
    the line's own share (None exactly when the line's is)."""

    group: HouseholdGroup
    monthly: Money
    total: Money
    share: Ratio | None = None


class BudgetVariableGroup(Schema):
    """Phase 10 §7.56 2, D662: one spending group's variable mean on a need or want line, for
    „Variabel“'s rows, read only: `monthly` = the group's window mean (BudgetGroup.monthly) less
    the means of the line's fixed payments whose code is in the group, so the groups add up to
    the line's `variable` (served so the screen subtracts nothing, D269). Negative only when a
    series counted more in the group than the group's codes hold (its older payments under
    another code)."""

    group: HouseholdGroup
    monthly: Money


class BudgetLine(Schema):
    key: BudgetLineKey
    monthly: Money  # the window's monthly mean, apportioned so the lines add up to E's mean
    total: Money  # the window's exact sum
    share: Ratio | None = None  # total ÷ ΣE, None when ΣE ≤ 0
    codes: list[BudgetCode] = Field(default_factory=list)  # empty for saving
    target: BudgetPercent | None = None  # need, want, saving only
    mark: BudgetMark | None = None
    # §7.10 (c), D300, need and want only: „Feste Zahlungen (erwartet)“, largest monthly amount
    # first, and „Veränderlich“ = monthly − Σ the fixed means, so the two add up to `monthly`
    # to the cent. None on the other lines (and while no recurring read was applied).
    fixed: list[BudgetFixedPayment] | None = None
    variable: Money | None = None
    # Σ the fixed means, served so the screen's „fest X · schwankend Y“ sums nothing (D269):
    # fixed_monthly + variable = monthly. Present exactly when `fixed` is.
    fixed_monthly: Money | None = None
    # §7.18 (b), D330, need and want only: the part of `variable` that was Abos & Verträge (no
    # series). Always 0.00 since §7.55 2, D659 (13 Dec 2026, reverses D330: fixed is a listed
    # running series and nothing else), kept for the API's readers. Present exactly when
    # `fixed` is. `fixed_shown` = fixed_monthly + fixed_rest and `variable_shown` = variable −
    # fixed_rest are the card's two figures, served so the card sums nothing (D269);
    # fixed_shown + variable_shown = monthly.
    fixed_rest: Money | None = None
    fixed_shown: Money | None = None
    variable_shown: Money | None = None
    # §7.51 1 (D651), need and want only: what the fixed payments cost a month now, the card's
    # big number, so it is the sum of the rows it stands over: `fixed_now` = Σ the rows'
    # `monthly` (each series' expected monthly amount today, not its window mean) and
    # `fixed_now_shown` = fixed_now + fixed_rest (the „Weitere Abos & Verträge“ row, which is no
    # series and so has no amount today, counted as the card shows it: its window mean). The
    # window's mean (`fixed_monthly`, `fixed_shown`) moves to the card's secondary line; the
    # budget's arithmetic (fixed + variable = monthly, D269) is unchanged. Present exactly when
    # `fixed` is.
    fixed_now: NonNegativeMoney | None = None
    fixed_now_shown: Money | None = None
    # Mockup 33a frame 14, need, want and the one-offs only, set by services.budget: the line's
    # codes by spending group, largest mean first (BudgetGroup). None on saving.
    group_means: list[BudgetGroup] | None = None
    # Phase 10 §7.55 3, D660, need and want only: `fixed` with the rows of one name as one row
    # (BudgetNamedFixed), largest monthly first as `fixed`; set exactly when `fixed` is, by
    # services.budget
    fixed_named: list[BudgetNamedFixed] | None = None
    # Phase 10 §7.56 2, D662, need and want only: „Variabel“ by group (BudgetVariableGroup),
    # largest first; set exactly when `fixed` and `group_means` are, by services.budget
    variable_groups: list[BudgetVariableGroup] | None = None

    @model_validator(mode="after")
    def _codes(self) -> Self:
        if self.key is BudgetLineKey.SAVING:
            if self.codes:
                raise ValueError("saving has no codes")
        else:
            if sum((c.monthly for c in self.codes), Decimal("0.00")) != self.monthly:
                raise ValueError(f"{self.key}: the codes' means must add up to the line's")
            if sum((c.total for c in self.codes), Decimal("0.00")) != self.total:
                raise ValueError(f"{self.key}: the codes' sums must add up to the line's")
        if self.mark is not None and self.target != self.mark.target:
            raise ValueError("a mark is against the line's target")
        if not (self.fixed is None) == (self.variable is None) == (self.fixed_monthly is None):
            raise ValueError("fixed, variable and fixed_monthly come together")
        if self.group_means is not None and (
            sum((g.monthly for g in self.group_means), Decimal("0.00")) != self.monthly
            or sum((g.total for g in self.group_means), Decimal("0.00")) != self.total
            or any((g.share is None) != (self.share is None) for g in self.group_means)
        ):
            raise ValueError(f"{self.key}: the groups add up to the line")
        if self.fixed is not None and self.variable is not None:
            if self.key not in (BudgetLineKey.NEED, BudgetLineKey.WANT):
                raise ValueError("only need and want split into fixed and variable")
            if sum((f.mean for f in self.fixed), self.variable) != self.monthly:
                raise ValueError(f"{self.key}: fixed + variable must add up to the line's")
            if sum((f.mean for f in self.fixed), Decimal("0.00")) != self.fixed_monthly:
                raise ValueError(f"{self.key}: fixed_monthly is the fixed means' sum")
        if self.variable_groups is not None and (
            self.variable is None
            or sum((g.monthly for g in self.variable_groups), Decimal("0.00")) != self.variable
        ):
            raise ValueError(f"{self.key}: the variable groups add up to `variable`")
        if self.fixed_now is not None or self.fixed_now_shown is not None:
            if self.fixed is None or self.fixed_now is None or self.fixed_now_shown is None:
                raise ValueError("fixed_now and fixed_now_shown come with fixed")
            if sum((f.monthly for f in self.fixed), Decimal("0.00")) != self.fixed_now:
                raise ValueError(f"{self.key}: fixed_now is the fixed rows' monthly sum")
            if self.fixed_now + (self.fixed_rest or Decimal("0.00")) != self.fixed_now_shown:
                raise ValueError(f"{self.key}: fixed_now_shown is fixed_now + fixed_rest")
        return self


class BudgetHousing(Schema):
    """D276: the window's spending in the Wohnen group ÷ E; an override does not move it."""

    monthly: Money
    total: Money
    share: Ratio | None = None
    codes: list[BudgetCode] = Field(default_factory=list)
    target: BudgetPercent | None = None
    mark: BudgetMark | None = None


class BudgetIncome(Schema):
    """E over the window (D232, D273): its monthly mean, of which the flat's result."""

    monthly: Money  # mean of E to the cent, half-up: what the lines add up to
    total: Money  # ΣE
    rental_monthly: Money  # the flat's result's mean, half-up („inkl. Wohnung −120 €“)
    private_monthly: Money  # monthly − rental_monthly

    @model_validator(mode="after")
    def _parts(self) -> Self:
        if self.private_monthly + self.rental_monthly != self.monthly:
            raise ValueError("private + rental must be the monthly income")
        return self


class BudgetMonth(Schema):
    """One window month's partition, exact sums (D273 per month): the lines add up to E, the
    one-offs beside them (D308)."""

    month: YearMonth
    income: Money  # E
    need: Money
    want: Money
    one_off: Money  # beside the partition: the month's one-off spending
    uncategorized: Money
    saving: Money  # E − the regular spending (D308)

    @model_validator(mode="after")
    def _identity(self) -> Self:
        if self.need + self.want + self.uncategorized + self.saving != self.income:
            raise ValueError(f"{self.month}: the lines must add up to the income")
        return self


class BudgetReferenceKind(StrEnum):
    SPLIT = "split"  # a split of the income into needs, wants and saving
    HOUSING = "housing"  # a threshold for the housing share


class BudgetThreshold(Schema):
    """One band of a housing reference: from `above` (exclusive) up to `up_to` (inclusive),
    in percent of that source's own denominator; None is open."""

    above: BudgetPercent | None = None
    up_to: BudgetPercent | None = None
    label: str


class BudgetReference(Schema):
    """One published reference point of rules/budget/references.yaml (D275, D276, §3): never a
    default, never a target until the household saves one."""

    key: str = Field(pattern=r"^[a-z0-9_]+$")
    kind: BudgetReferenceKind
    label: str
    source: str
    read_on: date
    measures: str  # what the source's figure is a share of
    does_not_measure: str  # why it is not the app's figure
    needs: BudgetPercent | None = None  # a split's three numbers
    wants: BudgetPercent | None = None
    saving: BudgetPercent | None = None
    thresholds: list[BudgetThreshold] = Field(default_factory=list)  # a housing reference's

    @model_validator(mode="after")
    def _shape(self) -> Self:
        parts = (self.needs, self.wants, self.saving)
        if self.kind is BudgetReferenceKind.SPLIT:
            if any(p is None for p in parts) or self.thresholds:
                raise ValueError(f"{self.key}: a split has its three numbers and no bands")
            if sum(parts, Decimal("0")) != 100:  # type: ignore[arg-type]
                raise ValueError(f"{self.key}: a split adds up to 100")
        elif any(p is not None for p in parts) or not self.thresholds:
            raise ValueError(f"{self.key}: a housing reference has bands only")
        return self


class BudgetRunningGroup(Schema):
    """One spending group of Notwendiges or Wünsche in the budget's month (phase 10 §7.14,
    mockup 33a frames 13, 15 „Diesen Monat gegen Ø“), set by services.budget, read only:
    `amount` = the month's spending of the group's codes on that line, placed as the Budget
    places them (rules.budget.budget.placed), so the groups of a line add up to the running
    block's `need` or `want`; `mean` = the window's mean of the same (the line's BudgetGroup
    `monthly`, 0.00 when the window holds none of it); `difference` = amount − mean."""

    key: BudgetLineKey  # need or want
    group: HouseholdGroup
    amount: Money
    mean: Money
    difference: Money

    @model_validator(mode="after")
    def _difference(self) -> Self:
        if self.key not in (BudgetLineKey.NEED, BudgetLineKey.WANT):
            raise ValueError("a running group is of Notwendiges or Wünsche")
        if self.difference != self.amount - self.mean:
            raise ValueError("difference = amount − mean")
        return self


class BudgetRunningCode(Schema):
    """Phase 10 §7.50 1 (D648): one spending category (allocation code) of Notwendiges or
    Wünsche in the budget's month, set by services.budget, read only: `amount` = the month's
    spending of the code on that line, placed as `month_groups` places it (the same
    rules.budget.budget.placed call, payments marked one-off left out), so a group's codes add
    up to its BudgetRunningGroup `amount`. A code netting to 0.00 is kept, as placed keeps it."""

    key: BudgetLineKey  # need or want
    group: HouseholdGroup
    category: AllocationCategory
    amount: Money

    @model_validator(mode="after")
    def _line(self) -> Self:
        if self.key not in (BudgetLineKey.NEED, BudgetLineKey.WANT):
            raise ValueError("a running code is of Notwendiges or Wünsche")
        return self


class BudgetForecastBasis(StrEnum):
    """Which figure a part of the running month's forecast counts (phase 10 §7.14, D319)."""

    ACTUAL = "actual"  # what was booked so far („bisher“)
    USUAL = "usual"  # the window's mean („üblich“)


class BudgetForecastSource(Schema):
    """One income source of the running month's forecast (phase 10 §7.14, D319): a private
    income code (`category`), or with `category` None the rental accounts' result
    (HouseholdMonth.rental_result, as MonthFigures.income_sources names it). `actual` = its
    sum booked in the month so far; `mean` = its mean over the Budget's window (Σ ÷ the window's
    months, a month without it counting 0, to the cent half-up; None when the window holds
    none of it); `arrived` = a credit of it is booked in the month (for the flat: any rent
    credit on a rental account, RentalMonth.rent > 0). `amount` = `mean` while it has not
    arrived and has a mean (`basis` usual), else `actual`. The flat alone carries its loan's
    repayment the same way: `principal_actual`, `principal_mean` (its window mean, 0.00 when
    none) and `principal` = the one its `basis` names."""

    category: AllocationCategory | None = None
    actual: Money
    mean: Money | None = None
    arrived: bool
    basis: BudgetForecastBasis
    amount: Money
    principal_actual: Money | None = None
    principal_mean: Money | None = None
    principal: Money | None = None

    @model_validator(mode="after")
    def _basis(self) -> Self:
        usual = not self.arrived and self.mean is not None
        if self.basis is not (BudgetForecastBasis.USUAL if usual else BudgetForecastBasis.ACTUAL):
            raise ValueError("usual exactly while the source has not arrived and has a mean")
        if self.amount != (self.mean if usual else self.actual):
            raise ValueError("amount = the mean while usual, else the actual")
        flat = (self.principal_actual, self.principal_mean, self.principal)
        if self.category is None:
            if any(p is None for p in flat):
                raise ValueError("the flat carries its repayment")
            if self.principal != (self.principal_mean if usual else self.principal_actual):
                raise ValueError("the repayment follows the flat's basis")
        elif any(p is not None for p in flat):
            raise ValueError("only the flat carries a repayment")
        return self


class BudgetForecastGroup(Schema):
    """One spending group of the running month's regular spending in its forecast (phase 10
    §7.14, D319), on Notwendiges, Wünsche or „Ohne Einordnung“: `actual` = the month's spending
    of the group's codes on that line so far, placed as the Budget places them
    (rules.budget.budget.placed, one-offs left out); `mean` = the window's mean of the same (the
    line's codes' `monthly` summed by group, BudgetGroup.monthly; None when the window holds
    none of it); `amount` = the higher of the two (`basis` usual when the mean is higher), the
    actual alone without a mean."""

    key: BudgetLineKey  # need, want or uncategorized
    group: HouseholdGroup
    actual: Money
    mean: Money | None = None
    basis: BudgetForecastBasis
    amount: Money

    @model_validator(mode="after")
    def _higher(self) -> Self:
        if self.key not in (BudgetLineKey.NEED, BudgetLineKey.WANT, BudgetLineKey.UNCATEGORIZED):
            raise ValueError("a forecast group is regular spending")
        usual = self.mean is not None and self.mean > self.actual
        if self.basis is not (BudgetForecastBasis.USUAL if usual else BudgetForecastBasis.ACTUAL):
            raise ValueError("usual exactly when the mean is higher than the actual")
        if self.amount != (self.mean if usual else self.actual):
            raise ValueError("amount = the higher of actual and mean")
        return self


class BudgetForecast(Schema):
    """The running month as it will likely end (phase 10 §7.14, D319, Luis 1 Dec 2026:
    „Forecast“), only for the month running today and with a window of three closed months;
    a closed month shows its real figures. Read only, stored nowhere, computed by
    rules.budget.forecast: `income` = Σ the sources' amounts; `principal` = the flat's
    repayment counted (0.00 without a flat); `regular` = Σ the groups' amounts; `one_off` = the
    month's one-offs as booked (never forecast, HouseholdMonth.one_off_spending); `spending` =
    regular + one_off; `free` = income − spending − principal, Haushalt › Monat's
    „Voraussichtlich frei zum Anlegen“ while the month runs; `plan_difference` = free + one_off
    − the adopted path's monthly amount, set by services.budget beside BudgetRunning.plan
    (None without one)."""

    sources: list[BudgetForecastSource]
    income: Money
    principal: Money
    groups: list[BudgetForecastGroup]
    regular: Money
    one_off: Money
    spending: Money
    free: Money
    plan_difference: Money | None = None

    @model_validator(mode="after")
    def _identities(self) -> Self:
        zero = Decimal("0.00")
        if sum((s.amount for s in self.sources), zero) != self.income:
            raise ValueError("income = Σ the sources' amounts")
        flats = [s for s in self.sources if s.category is None]
        if len(flats) > 1 or self.principal != (flats[0].principal if flats else zero):
            raise ValueError("principal = the flat's repayment counted")
        if sum((g.amount for g in self.groups), zero) != self.regular:
            raise ValueError("regular = Σ the groups' amounts")
        if self.spending != self.regular + self.one_off:
            raise ValueError("spending = regular + one_off")
        if self.free != self.income - self.spending - self.principal:
            raise ValueError("free = income − spending − principal")
        return self


class BudgetRunning(Schema):
    """The month running today against the household's needs and wants targets (phase 10
    §7.14, mockup 33k „Monatsbudget <Monat> … übrig“; the definition mockup 33a's panel gives):
    the budget is the window's mean income × (needs target + wants target), to the cent
    half-up; Notwendiges and Wünsche are the running month's spending on those lines so far,
    placed as the Budget places them (rules.budget.budget.placed); `left` = budget − need −
    want, negative when more was spent. Read only, stored nowhere."""

    month: YearMonth
    budget: Money
    need: Money
    want: Money
    left: Money
    # Haushalt › Monat's „Voraussichtlich frei zum Anlegen“ (phase 10 §7.14, mockup 33a frames
    # 2, 16), set by services.budget, read only: `free` = the month's free cash so far less its
    # one-offs (HealthMonthView.free); `estimate` = free − what the budget still allows (left,
    # never below 0: an overspent budget raises nothing); `plan` = the adopted goal path's
    # monthly amount, None without one; `plan_difference` = the usual month's estimate (the
    # estimate with the month's one-offs added back) − plan.
    free: Money | None = None
    estimate: Money | None = None
    plan: Money | None = None
    plan_difference: Money | None = None
    # „Notwendiges noch …“ and „Wünsche noch …“ under the budget's bar (mockup 33a frame 1),
    # set by services.budget, read only: `need_left` = the needs part of the budget (the
    # window's mean income × the needs target, to the cent half-up) − need; `want_left` = left −
    # need_left, so the two add up to `left` whatever the rounding.
    need_left: Money | None = None
    want_left: Money | None = None
    # The budget's two parts in its panel's calculation (mockup 33a frame 10, „Notwendiges ·
    # 50 % davon 2.655 €“ + „Wünsche · 20 % davon 1.062 €“ = „Budget im Monat“), read only:
    # `need_budget` the needs part need_left is taken from, `want_budget` = budget −
    # need_budget, so the two add up to `budget` whatever the rounding.
    need_budget: Money | None = None
    want_budget: Money | None = None
    # Mockup 33a frames 13, 15: the month's Notwendiges and Wünsche by spending group
    # (BudgetRunningGroup), each line's largest first; set by services.budget, read only.
    month_groups: list[BudgetRunningGroup] | None = None
    # Phase 10 §7.50 1 (D648): the same month by spending category (BudgetRunningCode), each
    # (key, group)'s largest first, so the category panel shows the month's subcategories
    # without summing in the browser; set with month_groups, read only.
    month_codes: list[BudgetRunningCode] | None = None
    # Phase 10 §7.14, D319: the month running today as it will likely end (BudgetForecast),
    # set by services.budget, read only; None for a closed month and in an answer built without
    # it. The screen shows its figures marked „Prognose“ instead of the ones so far.
    forecast: BudgetForecast | None = None

    @model_validator(mode="after")
    def _left(self) -> Self:
        if self.budget - self.need - self.want != self.left:
            raise ValueError("left = budget − need − want")
        if (self.need_left is None) != (self.want_left is None) or (
            self.need_left is not None and self.need_left + self.want_left != self.left
        ):
            raise ValueError("need_left + want_left = left")
        if (self.need_budget is None) != (self.want_budget is None) or (
            self.need_budget is not None
            and (
                self.need_budget + self.want_budget != self.budget
                or self.need_left != self.need_budget - self.need
            )
        ):
            raise ValueError("need_budget + want_budget = budget, need_left = need_budget − need")
        if (self.free is None) != (self.estimate is None):
            raise ValueError("an estimate comes with its free cash")
        if self.free is not None and self.estimate != self.free - max(self.left, Decimal("0")):
            raise ValueError("estimate = free − max(left, 0)")
        if (self.plan is None) != (self.plan_difference is None) or (
            self.plan is not None and self.estimate is None
        ):
            raise ValueError("a plan comes with its difference and an estimate")
        if self.month_groups is not None:
            for key, total in ((BudgetLineKey.NEED, self.need), (BudgetLineKey.WANT, self.want)):
                parts = (g.amount for g in self.month_groups if g.key is key)
                if sum(parts, Decimal("0.00")) != total:
                    raise ValueError(f"the {key} groups add up to the month's {key}")
        if self.month_codes is not None:
            if self.month_groups is None:
                raise ValueError("the month's codes come with its groups")
            groups = {(g.key, g.group): g.amount for g in self.month_groups}
            sums: dict[tuple[BudgetLineKey, HouseholdGroup], Decimal] = {}
            for c in self.month_codes:
                if (c.key, c.group) not in groups:
                    raise ValueError("a month code names a group the month does not hold")
                sums[(c.key, c.group)] = sums.get((c.key, c.group), Decimal("0.00")) + c.amount
            if any(sums.get(k, Decimal("0.00")) != amount for k, amount in groups.items()):
                raise ValueError("a group's codes add up to the group's amount")
        if self.forecast is not None:
            fc = self.forecast
            for key, total in ((BudgetLineKey.NEED, self.need), (BudgetLineKey.WANT, self.want)):
                actual = (g.actual for g in fc.groups if g.key is key)
                if sum(actual, Decimal("0.00")) != total:
                    raise ValueError(f"the forecast's {key} so far is the month's {key}")
            if (fc.plan_difference is None) != (self.plan is None) or (
                self.plan is not None and fc.plan_difference != fc.free + fc.one_off - self.plan
            ):
                raise ValueError("the forecast's plan_difference = free + one_off − plan")
        return self


class SavingDestination(Schema):
    """Where Sparen goes on average (phase 10 §7.14, mockup 33a frame 15b „Wohin es im
    Schnitt geht“), set by services.budget, read only: the transfers from a current account
    into one own savings, depot or exchange account (services.transfers.saving_links, what
    HealthMonthView.invested counts), with the in-leg booked in the window; `total` their sum,
    `monthly` total ÷ the window's months to the cent half-up."""

    account_id: UUID
    account_label: str
    account_kind: AccountKind
    monthly: Money
    total: Money


class BudgetView(Schema):
    """GET /household-budget?scenario_id= (§6). Below three closed months, `income`, `months`
    and `lines` are empty and a to-do says why (D231); with ΣE ≤ 0 the lines stand without
    shares or marks and `no_shares` says why (D273)."""

    as_of: date
    scenario_id: UUID | None = None  # the scenario whose targets and overrides were read
    window: Window
    months: list[BudgetMonth] = Field(default_factory=list)
    income: BudgetIncome | None = None
    lines: list[BudgetLine] = Field(default_factory=list)
    # „Einmalig im Zeitraum“ (D308): the window's one-off spending beside the partition, its
    # codes inside; None when the window holds none
    one_off: BudgetLine | None = None
    housing: BudgetHousing | None = None
    targets: BudgetTargets = Field(default_factory=BudgetTargets)
    no_shares: str | None = None
    references: list[BudgetReference] = Field(default_factory=list)
    todos: list[HealthTodo] = Field(default_factory=list)
    # Phase 10 §7.14: the running month against the targets; None below three closed months
    # or while the needs or the wants target is not set („kein Budget“)
    running: BudgetRunning | None = None
    # Mockup 33a frame 15b, set by services.budget, read only, None without a saving line:
    # `saving_destinations` largest mean first; `saving_rest` = the saving line's `monthly` − Σ
    # their `monthly`: the rest of Sparen that no transfer to an own savings account carries
    # (left on the current accounts, the loan's repayment, the rental account's cash; negative
    # when more was moved than the mean leaves).
    saving_destinations: list[SavingDestination] | None = None
    saving_rest: Money | None = None

    @model_validator(mode="after")
    def _partition(self) -> Self:
        if [m.month for m in self.months] != (self.window.months if self.months else []):
            raise ValueError("the months are the window's")
        keys = [line.key for line in self.lines]
        if keys != sorted(keys, key=list(BudgetLineKey).index) or len(keys) != len(set(keys)):
            raise ValueError("each line once, in BudgetLineKey's order")
        if BudgetLineKey.ONE_OFF in keys:
            raise ValueError("the one-offs stand beside the partition (D308)")
        if self.one_off is not None and self.one_off.key is not BudgetLineKey.ONE_OFF:
            raise ValueError("the one-off figure is the one-off line")
        if self.income is None:
            if self.lines or self.months or self.housing is not None or self.one_off is not None:
                raise ValueError("no figure without an income")
            return self
        if sum((line.monthly for line in self.lines), Decimal("0.00")) != self.income.monthly:
            raise ValueError("the lines' means must add up to the income's (D273)")
        if sum((line.total for line in self.lines), Decimal("0.00")) != self.income.total:
            raise ValueError("the lines must add up to the income (D273)")
        if (self.saving_destinations is None) != (self.saving_rest is None):
            raise ValueError("the saving destinations come with their rest")
        if self.saving_destinations is not None:
            saving = next((x for x in self.lines if x.key is BudgetLineKey.SAVING), None)
            moved = sum((d.monthly for d in self.saving_destinations), Decimal("0.00"))
            if saving is None or saving.monthly - moved != self.saving_rest:
                raise ValueError("saving_rest = the saving line's monthly − Σ the destinations")
        return self


# --- The fixed budget in euros (phase 10 §7.15, D320–D326) ---------------------------------


class FixedBudgetCategory(Schema):
    """One controllable category of a proposed budget (§7.15 (c), D322), keyed as the lever's
    `amounts` (rules/budget/fixed_budget.py `category_of`): `usual` the window's mean of its
    variable part (its codes less the fixed payments booked on them), in whole euros, never
    below 0; `amount` the proposal; `floor` how far a goal's cut may take it (half the mean for
    a want, the reference for a need with a usable one), None when it is never cut;
    `reference` the reference figure its unit is compared with (today's prices, the whole
    reference, which may span several categories), None without one; `reference_usable` False
    for a weak one, which only compares; `cap` the most it is proposed at without a goal
    (Q-O196), None when nothing caps it."""

    key: AllocationCategory
    group: HouseholdGroup
    budget_class: BudgetClass | None = None  # None: „Ohne Einordnung“
    usual: NonNegativeMoney
    amount: NonNegativeMoney
    floor: NonNegativeMoney | None = None
    cap: NonNegativeMoney | None = None
    reference_key: str | None = None
    reference: NonNegativeMoney | None = None
    reference_usable: bool | None = None
    # §7.18 (c), D331: a member keeps it („Behalten“): never cut, its floor its usual month
    kept: bool = False


class BudgetProposalFixed(Schema):
    """A fixed payment as the proposal takes it (D322: as it is, never cut): its expected
    monthly amount (BudgetFixedPayment.monthly)."""

    key: UUID
    category: AllocationCategory
    label: str
    budget_class: BudgetClass
    monthly: NonNegativeMoney
    # D322 amended 3 Dec 2026: a fixed want cancelled whole for the goal; it counts 0.
    cancelled: bool = False
    # §7.18 (c), D331: a member keeps it („Behalten“): never cancelled
    kept: bool = False
    # Phase 10 §7.55 3, D660: saved payee name for display only; None falls back to `label`.
    name: str | None = None
    name_source: NameSource | None = None


class BudgetProposal(Schema):
    """The budget the app proposes (§7.15 (c), D322), by code only, never stored until a member
    saves it. `total` = Σ fixed + Σ amounts; `saving` = income − total (the planned saving the
    proposal leaves, D321); `goal_need`: the planned saving the goal's plan needs (None without
    a goal or without an answer for it); `missing`: what the most-cut budget still leaves short
    of it, 0.00 when it is closed, None without a goal; `household_type` the reference table's
    row (None: no reference for this household, so nothing is cut or capped by one)."""

    income: Money
    fixed: list[BudgetProposalFixed] = Field(default_factory=list)
    categories: list[FixedBudgetCategory] = Field(default_factory=list)
    total: Money
    saving: Money
    goal_need: Money | None = None
    missing: NonNegativeMoney | None = None
    household_type: str | None = None
    reference_year: int | None = None

    @model_validator(mode="after")
    def _identity(self) -> Self:
        fixed = sum((f.monthly for f in self.fixed if not f.cancelled), Decimal("0.00"))
        amounts = sum((c.amount for c in self.categories), Decimal("0.00"))
        if self.total != fixed + amounts or self.saving != self.income - self.total:
            raise ValueError("total = Σ fixed kept + Σ amounts, saving = income − total")
        return self


class BudgetIdentity(Schema):
    """D321: income − Σ fixed − Σ amounts − planned one-offs of the month = planned saving.
    `one_offs` is the month's planned one-offs as spending (an expense positive, a refund
    negative), 0.00 in a month without one."""

    month: YearMonth | None = None
    income: Money
    fixed: NonNegativeMoney
    amounts: NonNegativeMoney
    one_offs: Money
    saving: Money

    @model_validator(mode="after")
    def _identity(self) -> Self:
        if self.saving != self.income - self.fixed - self.amounts - self.one_offs:
            raise ValueError("saving = income − fixed − amounts − one-offs")
        return self


class BudgetCheckKey(StrEnum):
    NEEDS = "needs"
    WANTS = "wants"
    SAVING = "saving"
    HOUSING = "housing"


class BudgetCheck(Schema):
    """§7.15 (d), D323: one of the saved budget's shares of the income against the target the
    household saved for it, a dot and a sentence (BudgetMark); only for a target saved."""

    key: BudgetCheckKey
    monthly: Money
    share: Ratio | None = None
    mark: BudgetMark


class BudgetJudgementWord(StrEnum):
    ON_OR_UNDER = "on_or_under"
    OVER = "over"


class BudgetJudgement(Schema):
    """§7.15 (g), D326: one category's month against its saved amount: `budget` = its amount +
    the saved fixed payments booked on its codes; `spent` = the month's regular spending of its
    codes (one-offs left out); `left` = budget − spent („noch frei“, negative when over);
    `difference` = spent − budget (positive when over, negative when under, i.e. −left);
    `over` = spent − budget when above it, else None."""

    key: AllocationCategory
    group: HouseholdGroup
    budget_class: BudgetClass | None = None
    budget: Money
    spent: Money
    left: Money
    difference: Money | None = None
    word: BudgetJudgementWord
    over: NonNegativeMoney | None = None


class BudgetJudgementTotals(Schema):
    """Server-computed totals across a closed month's judgement rows (D269: no summing in the
    browser): overall `spent`, `budget` and `difference` (spent − budget, positive = over,
    negative = under), plus the same three figures for Needs and Wants separately."""

    spent: Money
    budget: Money
    difference: Money
    need_spent: Money
    need_budget: Money
    need_difference: Money
    want_spent: Money
    want_budget: Money
    want_difference: Money

    @model_validator(mode="after")
    def _differences(self) -> Self:
        if self.difference != self.spent - self.budget:
            raise ValueError("difference = spent − budget")
        if self.need_difference != self.need_spent - self.need_budget:
            raise ValueError("need_difference = need_spent − need_budget")
        if self.want_difference != self.want_spent - self.want_budget:
            raise ValueError("want_difference = want_spent − want_budget")
        return self


class BudgetJudgementGroup(Schema):
    """Phase 10 §7.50 1 (D648): a spending group's month against the saved budget on one class,
    the category panel's chips „von X €“ and „Y € übrig“ / „Y € drüber“: the judgement rows
    (BudgetJudgement) of that class and group summed, so the browser adds no euros. `left` =
    budget − spent, negative when over."""

    budget_class: BudgetClass
    group: HouseholdGroup
    budget: Money
    spent: Money
    left: Money

    @model_validator(mode="after")
    def _left(self) -> Self:
        if self.left != self.budget - self.spent:
            raise ValueError("left = budget − spent")
        return self


class BudgetKeepAnswer(StrEnum):
    """budget_keep.answer (§7.18 (c), D331, migration 0061): „Behalten“ and „Nicht mehr
    behalten“."""

    KEEP = "keep"
    RELEASE = "release"


class BudgetKeepKind(StrEnum):
    """What a „Behalten“ names (§7.18 (c) 2): a category as Monat lists it, or a fixed payment
    (stored by its series' payee key and interval)."""

    CATEGORY = "category"
    FIXED = "fixed"


class BudgetKeepCover(Schema):
    """Phase 10 §7.24 (b) 4, D358: one other cut that grows because an item is kept: a
    category (`key`) lowered by `more` a month, or a fixed payment (`fixed_key`, `label`)
    cancelled only with the keep, `more` its expected monthly amount."""

    key: AllocationCategory
    fixed_key: UUID | None = None
    label: str | None = None
    more: NonNegativeMoney
    # Phase 10 §7.55 3, D660: saved payee name for display only; None falls back to `label`.
    name: str | None = None


class BudgetKept(Schema):
    """One item a member keeps, as in force today (§7.18 (i)): `key` the category, or the
    fixed payment's code with `fixed_key` today's series key and `label` its payee;
    `amount` the category's usual month or the payment's expected monthly amount (None for a
    category with no spending in the window); `kept_on` the day of the answer in force."""

    kind: BudgetKeepKind
    key: AllocationCategory
    fixed_key: UUID | None = None
    label: str | None = None
    amount: NonNegativeMoney | None = None
    kept_on: date
    # §7.24 (b) 4, D358: the proposal with every keep against the one without this keep, what
    # else it cuts more; empty when nothing else moves (or the rest is `missing`). GET
    # /household-budget/fixed only: POST /household-budget/keep's answer carries none.
    covered_by: list[BudgetKeepCover] = Field(default_factory=list)
    # Phase 10 §7.55 3, D660: saved payee name for display only; None falls back to `label`.
    name: str | None = None
    name_source: NameSource | None = None


class BudgetTriggerKind(StrEnum):
    """What makes „Budget prüfen“ show (§7.15 (f), D325)."""

    FIXED_NEW = "fixed_new"  # a fixed payment appeared
    FIXED_ENDED = "fixed_ended"  # a saved fixed payment is no longer listed
    # §7.54, D657: a saved fixed payment no longer listed because its payee now belongs to a
    # listed one (counted twice, „doppelt gezählt“); `label` the listed payment's
    FIXED_MERGED = "fixed_merged"
    FIXED_CHANGED = "fixed_changed"  # its expected monthly amount moved by more than 5 %
    INCOME_MOVED = "income_moved"  # the mean income moved by more than 5 %
    GOAL_NEEDS_MORE = "goal_needs_more"  # the goal's plan needs more saving than it leaves
    KEPT_CUT = "kept_cut"  # §7.18 (c) 5, D331: the saved budget cuts an item a member keeps


class BudgetTrigger(Schema):
    """`difference` (read only, for the screens, §7.15 (g)): `now` − `saved`, a fixed payment
    that appeared counting from 0 and one that ended down to 0; None for no figure."""

    kind: BudgetTriggerKind
    key: UUID | None = None  # the fixed payment's series, for the fixed kinds (and kept_cut's)
    code: AllocationCategory | None = None  # kept_cut on a category (§7.18 (c) 5)
    label: str | None = None
    saved: Money | None = None
    now: Money | None = None
    difference: Money | None = None
    # Phase 10 §7.55 3, D660: saved payee name for display only; None falls back to `label`.
    name: str | None = None


class BudgetSide(Schema):
    """One budget by class, read only, so no screen adds euros (§7.15 (g), D326): `need` and
    `want` its needs and wants (amounts and kept fixed payments by their code's class, the
    household's moves applied), `need_fixed` and `want_fixed` the kept fixed payments among
    them, `total` Σ kept fixed + Σ amounts, `saving` the D321 identity's planned saving (income
    − total − the planned one-offs of the walk's first month)."""

    need: Money
    want: Money
    need_fixed: Money
    want_fixed: Money
    total: Money
    saving: Money


class BudgetLineChange(Schema):
    """One line of two budgets side by side, read only (§7.15 (g)): a category (`fixed_key`
    None) or a fixed payment (`fixed_key` its series, `label` its payee, `key` its code);
    `before`, `after` its monthly amount in each (0 when absent or cancelled) and `difference`
    = after − before."""

    key: AllocationCategory
    fixed_key: UUID | None = None
    label: str | None = None
    budget_class: BudgetClass | None = None
    before: Money
    after: Money
    difference: Money
    # §7.18 (c), D331: a member keeps this line („Behalten“); a kept line is never cut
    kept: bool = False
    # §7.54, D657: a saved fixed payment that was a duplicate of a listed one (its payee now
    # belongs to it): the listed payment's label, the row reads „… · doppelt gezählt“
    merged_into: str | None = None
    # Phase 10 §7.55 3, D660: saved payee names for display only; raw labels stay untouched.
    name: str | None = None
    name_source: NameSource | None = None
    merged_into_name: str | None = None


class BudgetSides(Schema):
    """The budgets the screens compare, read only (§7.15 (g)): `usual` the household's usual
    month as a budget (every fixed payment at its expected monthly amount, every category at
    its usual month), `proposal` the app's proposal, `saved` the saved budget as counted (a
    category with spending it holds no line for at its usual month); `proposal_less_usual` and
    `proposal_less_saved` field by field; `proposal_changes` every line of the proposal against
    the usual month (Monat's „Vorschlag“), `saved_changes` the lines where the proposal differs
    from the saved budget („Budget prüfen“)."""

    usual: BudgetSide
    proposal: BudgetSide
    saved: BudgetSide | None = None
    proposal_less_usual: BudgetSide
    proposal_less_saved: BudgetSide | None = None
    proposal_changes: list[BudgetLineChange] = Field(default_factory=list)
    saved_changes: list[BudgetLineChange] = Field(default_factory=list)


class FixedBudgetView(Schema):
    """GET /household-budget/fixed (§7.15, D320–D326), read only. `saved`: the lever in force
    (None until a member saves one); `proposal`: what the app proposes today (None below three
    closed months); `identity`: the saved budget's (else the proposal's) D321 sum for the month
    after the newest closed one; `checks`: the saved budget's (else the proposal's) shares
    against the saved targets (D323); `judgement`: each category's month against the saved
    budget (D326, None without one); `triggers` and `todos`: „Budget prüfen“ (D325), empty while
    dismissed with „Nicht jetzt“ or with nothing to check; `fingerprint` the triggers' id the
    dismiss writes; `sides` the budgets side by side for the screens (None without a
    proposal)."""

    as_of: date
    scenario_id: UUID | None = None
    month: YearMonth
    income: Money | None = None
    saved: "SavedBudgetRead | None" = None
    proposal: BudgetProposal | None = None
    identity: BudgetIdentity | None = None
    proposal_identity: BudgetIdentity | None = None
    checks: list[BudgetCheck] = Field(default_factory=list)
    judgement: list[BudgetJudgement] | None = None
    # §7.50 1 (D648): the judgement's rows summed per class and group (None without a judgement)
    judgement_groups: list[BudgetJudgementGroup] | None = None
    # Server-computed overall, Needs and Wants totals across `judgement` (None without a judgement)
    judgement_totals: BudgetJudgementTotals | None = None
    triggers: list[BudgetTrigger] = Field(default_factory=list)
    fingerprint: str | None = None
    todos: list[HealthTodo] = Field(default_factory=list)
    sides: BudgetSides | None = None
    # §7.18 (c), D331: the items a member keeps („Behalten (n) ▾“), oldest answer first
    kept: list[BudgetKept] = Field(default_factory=list)
    # §7.18 (c), D349: the proposal's id (the income, its amounts, its fixed payments with
    # what is cancelled, and the keeps in force), which „Budget übernehmen“ sends back so a
    # stale proposal is never saved; None without a proposal
    proposal_fingerprint: str | None = None


class SavedBudgetRead(Schema):
    """The lever `budget` as GET /household-budget/fixed shows it (schemas.plan.SavedBudget's
    fields; kept here so this module does not import schemas.plan, which imports it)."""

    amounts: dict[AllocationCategory, NonNegativeMoney] = Field(default_factory=dict)
    fixed: list[BudgetProposalFixed] = Field(default_factory=list)
    from_month: YearMonth
    income_at_save: Money | None = None
    saving_at_save: Money | None = None
    total: Money
    # Phase 10 D658 (decision B on the review of 6b): the proposal's categories a legacy line of
    # this budget (hh_subscriptions, saved before D658) covers; a write of this budget
    # (Durchspielen's draft) sends none of them beside that line. Empty on today's keys.
    covered: list[AllocationCategory] = Field(default_factory=list)


FixedBudgetView.model_rebuild()


# --- Konten › Umsätze: the month card (D269) ----------------------------------------------


class AccountMonth(Schema):
    """GET /accounts/{id}/month?month=YYYY-MM (D269). The balances are the net worth's
    (services.net_worth): opening balance plus the lines through the day its statements are
    reconciled to, `as_of` that day; None for a month ending before the account's opening
    balance, and for an account kind without a euro balance of lines (an exchange, a wallet).
    Eingänge and Ausgänge leave out the transfers between own accounts, which have their own
    figures; a line not yet confirmed counts by its sign and is counted in `open_lines`.
    Amounts are positive sums of each direction. A duplicate merged away counts nowhere."""

    account_id: UUID
    month: YearMonth
    running: bool  # the month of today: the closing balance is today's
    opening_balance: Money | None = None  # at the end of the month before
    opening_as_of: date | None = None
    closing_balance: Money | None = None
    closing_as_of: date | None = None
    incoming: NonNegativeMoney = Decimal("0.00")
    outgoing: NonNegativeMoney = Decimal("0.00")
    # Phase 10 §7.36, D478: Eingänge minus Ausgänge, the month card's main figure (signed)
    net: Money = Decimal("0.00")
    transfers_in: NonNegativeMoney = Decimal("0.00")
    transfers_out: NonNegativeMoney = Decimal("0.00")
    lines: int = Field(default=0, ge=0)
    open_lines: int = Field(default=0, ge=0)  # lines whose status is not „Gebucht“

    @model_validator(mode="after")
    def _balances(self) -> Self:
        if (self.closing_balance is None) != (self.closing_as_of is None):
            raise ValueError("a closing balance has its day")
        if (self.opening_balance is None) != (self.opening_as_of is None):
            raise ValueError("an opening balance has its day")
        if self.open_lines > self.lines:
            raise ValueError("more open lines than lines")
        return self
