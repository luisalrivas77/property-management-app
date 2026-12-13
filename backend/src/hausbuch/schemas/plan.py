"""The household plan: levers, the surplus, savings plans, the paths to the reserve target and
the net worth in some years (docs/phases/phase-9.md §6, §7, §11, §12; migration 0048).

Phase 9 step 0 writes the shapes; step 2 fills them (rules/plan/, services/plan.py). A
scenario is the household's assumption, never a fact, and an append-only row like phase 4's
`projection_scenario` (D248). A lever without a default is None and no screen pre-fills it:
the two yearly rates of the projection have no default value and no example (D247 amended).
"""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Self
from uuid import UUID

from pydantic import (
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from .allocation import AllocationCategory
from .budget import (
    BudgetKeepAnswer,
    BudgetKeepKind,
    BudgetPercent,
    BudgetTargets,
    FixedBudgetView,
)
from .common import _STRING_ONLY, Money, NonNegativeMoney, PositiveMoney, Schema, _string_schema
from .enums import AccountKind
from .health import BandLimits, HealthTodo, Reserve, TargetMonths, YearMonth, is_month_end
from .household import BudgetClass, HouseholdGroup
from .household import SavingsRate as Ratio  # signed, four places

# The buffer kept back from the free cash (D244, §7.3): 0 to 50 %, one place.
BufferPercent = Annotated[
    Decimal,
    Field(ge=0, le=50, max_digits=3, decimal_places=1),
    _STRING_ONLY,
    _string_schema(1),
]
# An assumed yearly change of a class's value (D247 amended, §7.3): −0.50 to 0.50 in steps of
# 0.001. Not schemas.common.Rate, which cannot be negative (§12 names `Rate`; §7.3 and the
# worked example's −0.015 settle the bound).
ValueChangeRate = Annotated[
    Decimal,
    Field(ge=Decimal("-0.5"), le=Decimal("0.5"), max_digits=4, decimal_places=3),
    _STRING_ONLY,
    _string_schema(3, signed=True),
]
# An assumption's value (§7.5 (9)): a typed depot or crypto rate (ValueChangeRate, three
# places, signed) or phase 4's growth lever (Rate, six places); bounded by both.
AssumptionValue = Annotated[
    Decimal,
    Field(ge=Decimal("-0.5"), lt=Decimal("1"), max_digits=7, decimal_places=6),
    _STRING_ONLY,
    _string_schema(6, signed=True),
]
# A share of the investment split (phase 10 §7.11 (a) 2, D301): 0 to 100 %, one place.
SplitPercent = Annotated[
    Decimal,
    Field(ge=0, le=100, max_digits=4, decimal_places=1),
    _STRING_ONLY,
    _string_schema(1),
]
# A planned change of a code's measured mean (D263, §7.6 (1)): −1.00 to 2.00 in steps of 0.01.
SpendingPercent = Annotated[
    Decimal,
    Field(ge=Decimal("-1"), le=Decimal("2"), max_digits=3, decimal_places=2),
    _STRING_ONLY,
    _string_schema(2, signed=True),
]
# A savings plan's key: stable per destination (an account or a payee pattern).
PlanKey = Annotated[str, Field(pattern=r"^[a-z0-9_-]{1,64}$")]
# A path: reserve_first, as_is, or pause:<plan key> (D246).
PathKey = Annotated[str, Field(pattern=r"^(reserve_first|as_is|pause:[a-z0-9_-]{1,64})$")]

LEVER_INVALID = "plan.lever_invalid"


# --- Levers (D248, §7.3) ----------------------------------------------------------------


class IncomeChangeNote(StrEnum):
    """A code, never a sentence (§12), as phase 4b stores questionnaire answers."""

    PARENTAL_LEAVE = "parental_leave"
    JOB_CHANGE = "job_change"
    PART_TIME = "part_time"
    OTHER = "other"


class IncomeChange(Schema):
    monthly_net: Money  # signed: −600.00 lowers the monthly income
    from_month: YearMonth
    to_month: YearMonth | None = None  # None: no end
    note_code: IncomeChangeNote = IncomeChangeNote.OTHER

    @model_validator(mode="after")
    def _order(self) -> Self:
        if self.to_month is not None and self.to_month < self.from_month:
            raise ValueError(f"{LEVER_INVALID}: an income change ends on or after its start")
        return self


class OneOffSource(StrEnum):
    TYPED = "typed"
    RETURN_ESTIMATE = "return_estimate"  # phase 4b's refund or back-payment, once accepted


# An accepted refund or back-payment names its tax year inside `source` (PR #434 review D;
# no new field): "return_estimate:2026". A bare "return_estimate" (saved before the year was
# written) names no year.
RETURN_ESTIMATE_PREFIX = f"{OneOffSource.RETURN_ESTIMATE.value}:"
ReturnEstimateOfYear = Annotated[str, Field(pattern=r"^return_estimate:[0-9]{4}$")]


class OneOffPaidFrom(StrEnum):
    """Phase 10 §7.17 (f), D328: where a one-off expense is paid from. `investments`: the walk
    takes it out of the funds and crypto (Q-O202, rules.plan.projection); refused on a refund."""

    RESERVE = "reserve"
    INVESTMENTS = "investments"


class OneOff(Schema):
    """A one-off in `month`. §7.3 amended (PR #434 review D): a one-off in a month at or
    before the newest closed month may stay in a scenario row; the plan ignores it, since the
    measured months already hold it. Only a month after the horizon's end is refused.
    Phase 10 §7.17 (f), D328: `label` its name as typed in Durchspielen („Küche“), `paid_from`
    where it is paid from (None: the reserve, as every one-off stored before); both optional,
    so every row stored before still validates (an older image refuses a row holding them)."""

    month: YearMonth
    amount: Money  # signed: a refund positive, a back-payment negative
    source: OneOffSource | ReturnEstimateOfYear = Field(
        default=OneOffSource.TYPED, union_mode="left_to_right"
    )
    label: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    paid_from: OneOffPaidFrom | None = None

    @property
    def from_return_estimate(self) -> bool:
        """Phase 4b's refund or back-payment, accepted from a proposal (with or without its
        tax year)."""
        return self.source is OneOffSource.RETURN_ESTIMATE or str(self.source).startswith(
            RETURN_ESTIMATE_PREFIX
        )

    @property
    def tax_year(self) -> int | None:
        """The tax year an accepted refund names; None for a typed one or a bare
        `return_estimate`."""
        source = str(self.source)
        return (
            int(source[len(RETURN_ESTIMATE_PREFIX) :])
            if source.startswith(RETURN_ESTIMATE_PREFIX)
            else None
        )


class PlannedEventKind(StrEnum):
    """Phase 10 §7.25 (a), D362: the four kinds of a planned future event."""

    PARENTAL_LEAVE = "parental_leave"  # Elternzeit, with Elterngeld and Kindergeld
    PURCHASE = "purchase"  # Große Anschaffung
    PAY_CHANGE = "pay_change"  # Gehaltsänderung
    NEW_COST = "new_cost"  # Neue laufende Kosten


class EventPaidFrom(StrEnum):
    """Phase 10 §7.25 (c), D364: where a big purchase is paid from. `prepare`: saved up
    beforehand by the preparation rule; `reserve` and `investments` as a one-off (§7.17 (f))."""

    PREPARE = "prepare"
    RESERVE = "reserve"
    INVESTMENTS = "investments"


EVENT_INVALID = "household_scenario.event_invalid"


class PlannedEvent(Schema):
    """One planned event in the lever `events` (phase 10 §7.25 (a), D362). One flat shape for
    the four kinds; the fields a kind does not use stay None (refused when set):

    - parental_leave: `owner_id` (who stays home, None: not said), `from_month`, `to_month`,
      `lost_net` (the net pay a month that stops), `elterngeld` (a month, as confirmed),
      `kindergeld` and `kindergeld_from` (the new child's, a month; None: none counted);
    - purchase: `label`, `from_month` (the month paid), `amount`, `paid_from`;
    - pay_change: `owner_id`, `from_month`, `monthly_net` (signed: the net pay's change a month),
      no end;
    - new_cost: `code` (a spending category), `from_month`, `amount` (a month), no end.
    """

    kind: PlannedEventKind
    from_month: YearMonth
    to_month: YearMonth | None = None
    label: Annotated[str, Field(min_length=1, max_length=80)] | None = None
    owner_id: UUID | None = None
    amount: PositiveMoney | None = None
    lost_net: NonNegativeMoney | None = None
    elterngeld: NonNegativeMoney | None = None
    kindergeld: NonNegativeMoney | None = None
    kindergeld_from: YearMonth | None = None
    monthly_net: Money | None = None
    code: AllocationCategory | None = None
    paid_from: EventPaidFrom | None = None

    @model_validator(mode="after")
    def _by_kind(self) -> Self:
        k = PlannedEventKind
        uses = {
            k.PARENTAL_LEAVE: {
                "to_month",
                "owner_id",
                "lost_net",
                "elterngeld",
                "kindergeld",
                "kindergeld_from",
            },
            k.PURCHASE: {"label", "amount", "paid_from"},
            k.PAY_CHANGE: {"owner_id", "monthly_net", "label"},
            k.NEW_COST: {"code", "amount", "label"},
        }[self.kind]
        optional = {
            "to_month",
            "label",
            "owner_id",
            "amount",
            "lost_net",
            "elterngeld",
            "kindergeld",
            "kindergeld_from",
            "monthly_net",
            "code",
            "paid_from",
        }
        extra = sorted(f for f in optional - uses if getattr(self, f) is not None)
        if extra:
            raise ValueError(f"{EVENT_INVALID}: not for {self.kind.value}: {', '.join(extra)}")
        needed = {
            k.PARENTAL_LEAVE: ("to_month", "lost_net"),
            k.PURCHASE: ("amount",),
            k.PAY_CHANGE: ("monthly_net",),
            k.NEW_COST: ("code", "amount"),
        }[self.kind]
        missing = [f for f in needed if getattr(self, f) is None]
        if missing:
            raise ValueError(f"{EVENT_INVALID}: {self.kind.value} needs {', '.join(missing)}")
        if self.to_month is not None and self.to_month < self.from_month:
            raise ValueError(f"{EVENT_INVALID}: an event ends on or after its start")
        if (self.kindergeld is None) != (self.kindergeld_from is None):
            raise ValueError(f"{EVENT_INVALID}: Kindergeld needs its amount and its month")
        return self


class ProposedOneOff(Schema):
    """Phase 4b's expected refund (positive) or back-payment (negative) of one tax year, from
    the whole-return estimate of Steuern › Gesamt, proposed without a month (Q-O168, answered
    by mockup 12): a member picks the month the money is expected, and „Übernehmen“ adds it to
    the levers as `OneOff(source="return_estimate:<tax_year>")`. Until then the plan counts
    no refund."""

    tax_year: int = Field(ge=2000, le=2100)
    amount: Money  # signed like OneOff: −ReturnEstimate.result
    source: OneOffSource = OneOffSource.RETURN_ESTIMATE


class PlanOverride(Schema):
    """Sets a detected plan's monthly amount, or drops it (D245)."""

    plan_key: PlanKey
    monthly: NonNegativeMoney | None = None
    dropped: bool = False

    @model_validator(mode="after")
    def _one(self) -> Self:
        if self.dropped == (self.monthly is not None):
            raise ValueError(f"{LEVER_INVALID}: an override sets an amount or drops the plan")
        return self


class ReserveAccounts(Schema):
    """Accounts added to or removed from the reserve's default set (D237). Their kind
    (bank_current, bank_savings, credit_card) is checked by the service, which sees them."""

    added: list[UUID] = Field(default_factory=list)
    removed: list[UUID] = Field(default_factory=list)

    @model_validator(mode="after")
    def _disjoint(self) -> Self:
        if set(self.added) & set(self.removed):
            raise ValueError(f"{LEVER_INVALID}: an account is added or removed, not both")
        return self


class ValueChange(Schema):
    """The yearly change of a class's value without its distributions (§7.5 (10)), typed by
    a member. Neither field has a default value or an example: an empty field means no
    projection, a typed 0 is a rate (D247 amended)."""

    depot: ValueChangeRate | None = None
    crypto: ValueChangeRate | None = None
    # Phase 10 §7.11 (D304): the reserve's yearly rate, typed like the two above (no default,
    # an empty field means none, a typed 0 is a rate). Read by the goal's walk only. A None is
    # left out of the dump, so a row stored before stays byte for byte what it was.
    reserve: ValueChangeRate | None = None

    @model_serializer(mode="wrap")
    def _without_unset_reserve(self, handler: SerializerFunctionWrapHandler):
        # No return annotation: pydantic then keeps the fields' JSON schema for the answer.
        data = handler(self)
        if isinstance(data, dict) and data.get("reserve") is None:
            data.pop("reserve", None)
        return data


class PlanByHand(Schema):
    """One kind's plan against its savings plans (phase 10 §7.14, mockup 33g frame 10 step 2):
    „Plan für Fonds“ (`planned`, the path's `monthly` times the kind's `share` of the split),
    less „Sparpläne“ (`plans`), is „Per Hand im Monat“ (`by_hand`, signed). Computed on read,
    never stored."""

    monthly: NonNegativeMoney  # the adopted path's monthly amount
    share: SplitPercent  # the kind's percent of the split (80.0)
    planned: NonNegativeMoney
    plans: Money
    by_hand: Money


class InvestmentSplit(Schema):
    """Phase 10 §7.11 (a) 2, D301: the share of the money invested that goes to funds and
    securities (`depot`) and to crypto, each a percent with one place, adding up to exactly
    100. The household's own lever; the form is only prefilled from its purchases (§7.11 (f))
    and the app proposes no split (D247)."""

    depot: SplitPercent
    crypto: SplitPercent

    @model_validator(mode="after")
    def _hundred(self) -> Self:
        if self.depot + self.crypto != Decimal(100):
            raise ValueError(f"{LEVER_INVALID}: the split's shares add up to 100")
        return self


class SpendingChange(Schema):
    """One planned change of a household spending code (D263, §7.6 (1)): a planned amount per
    month, or a percent change of the code's measured mean, from a month and optionally to a
    month. A group's fallback code stands for the whole group, its subcategories included; a
    subcategory code for itself. `mean_at_save` is the code's mean (§7.6 (2)) the service
    writes when a new or altered change is stored; a change carried unaltered from the row
    superseded keeps the value stored with it (§7.6 (1) amended). A typed value is never read
    (§7.7 reads the stored one)."""

    code: AllocationCategory
    monthly: NonNegativeMoney | None = None
    percent: SpendingPercent | None = None
    from_month: YearMonth
    to_month: YearMonth | None = None  # None: no end
    mean_at_save: Money | None = None

    @model_validator(mode="after")
    def _one(self) -> Self:
        # Lazy: the schemas import no rules at module level; the taxonomy imports schemas only.
        from hausbuch.rules.plan.spending import refused_code

        if (self.monthly is None) == (self.percent is None):
            raise ValueError(f"{LEVER_INVALID}: a change is a planned amount or a percent")
        if self.to_month is not None and self.to_month < self.from_month:
            raise ValueError(f"{LEVER_INVALID}: a change ends on or after its start")
        # Phase 10 D307: a one-off code is refused on save (its switch can change), so a stored
        # change of a code switched to one-off since still reads.
        reason = refused_code(self.code, frozenset())
        if reason is not None:
            raise ValueError(f"{LEVER_INVALID}: {self.code.value} {reason}")
        return self

    def in_force(self, month: str) -> bool:
        return self.from_month <= month and (self.to_month is None or month <= self.to_month)


class GoalKind(StrEnum):
    """What a household goal measures (phase 10 §7.9 (d), D289 (1))."""

    NET_WORTH = "net_worth"  # the net worth on phase 9's projection (D247)
    SAVED_SUM = "saved_sum"  # the reserve accounts' sum (D237)
    RESERVE_MONTHS = "reserve_months"  # the reserve in months of the monthly need (D237)


# A reserve goal's months: the reserve target's bounds (TargetMonths, D237), above 0.
GOAL_RESERVE_MONTHS_MAX = Decimal("24")


class Goal(Schema):
    """The household's own goal (D289 (1)): a target and a due month the household typed; the
    app proposes neither. `target` is euros, or months for `reserve_months`. Only the shape is
    checked here; that the due month lies after the current month is refused when a scenario
    is saved (services.household_scenarios.check_levers), so a stored goal whose month has
    passed still reads."""

    kind: GoalKind
    target: PositiveMoney
    due_month: YearMonth
    set_on: date

    @property
    def year_end(self) -> str:
        """Phase 10 §7.13 (d) 8 (D316): the goal is judged by its year, not its month. It is
        reached when the walk reaches the target at any month-end of its year, and every route
        solves for December of that year; a goal stored with a month keeps its year."""
        return f"{self.due_month[:4]}-12"

    @model_validator(mode="after")
    def _months(self) -> Self:
        if self.kind is GoalKind.RESERVE_MONTHS and (
            self.target > GOAL_RESERVE_MONTHS_MAX or (self.target * 2) % 1 != 0
        ):
            raise ValueError(
                f"{LEVER_INVALID}: a reserve goal is up to {GOAL_RESERVE_MONTHS_MAX} months, "
                "in half months"
            )
        return self


class GoalSpending(StrEnum):
    """The spending scenario the household adopted for its goal (§7.9 (d))."""

    WANTS_ONLY = "wants_only"  # „Nur Wünsche kürzen“
    ALL_EQUAL = "all_equal"  # „Alles gleich kürzen“
    OWN = "own"  # „Eigene Aufteilung“


class GoalChoice(Schema):
    """What the household chose for its goal, each with the day chosen (§7.9 (d), (e)). The
    adopted budget itself is the scenario's `spending_changes` („Als Budget übernehmen“
    supersedes the default scenario with them); `investment` is a placeholder for §7.9 (e)."""

    spending: GoalSpending | None = None
    spending_chosen_on: date | None = None
    investment: str | None = Field(default=None, min_length=1, max_length=100)
    investment_chosen_on: date | None = None

    @model_validator(mode="after")
    def _days(self) -> Self:
        if (self.spending is None) != (self.spending_chosen_on is None):
            raise ValueError(f"{LEVER_INVALID}: a spending choice comes with its day")
        if (self.investment is None) != (self.investment_chosen_on is None):
            raise ValueError(f"{LEVER_INVALID}: an investment choice comes with its day")
        return self


class GoalPathState(StrEnum):
    """Where the goal's path stands (phase 10 §7.11 (i), D311): the first step that holds."""

    ON_TRACK = "on_track"  # the walk without change reaches the goal by its month
    DOABLE_RATES = "doable_rates"  # step 1: an extra within the room, at the typed rates
    DOABLE_RETURN = "doable_return"  # step 2: the whole room, a return reached in ≥ half
    AMBITIOUS = "ambitious"  # step 2: the return reached in some windows, under half
    HARDLY = "hardly"  # none of these: the why is shown


# The rate a path counts on, a yearly fraction to 0.1 % (schemas.goal.GoalReturn's shape).
PathRate = Annotated[
    Decimal,
    Field(max_digits=9, decimal_places=3),
    _STRING_ONLY,
    _string_schema(3, signed=True),
]
ADOPTABLE_STATES = frozenset(
    {GoalPathState.ON_TRACK, GoalPathState.DOABLE_RATES, GoalPathState.DOABLE_RETURN}
)


class GoalPathMonth(Schema):
    """One month of the adopted path's walk (§7.11 (i) item 6): the net worth the path reaches
    at that month's end, stored when the path is adopted, so a month that closes later is
    compared with the path as it was adopted (the live walk starts after the newest closed
    month and cannot give a past month)."""

    month: YearMonth
    net_worth: Money


class GoalPathBudgetChange(Schema):
    """One spending change the adopted path wrote as its wants budget (§7.11 (i) 5): the code
    and its planned amount a month. The months are left out on purpose: they run from the
    month after the newest closed one to the due month, and „Durchspielen“ moves a change's
    first month to today's, so a change still at this code and amount is still the path's."""

    code: AllocationCategory
    monthly: NonNegativeMoney


class GoalPathLever(Schema):
    """The path the household adopted for its goal (phase 10 §7.11 (i), D311), written by
    `POST /household-goal/path/adopt` from the server's own answer at that moment, never from
    figures a browser sends. What the path was computed from is kept with it, so a later read
    can tell that its inputs moved („Plan prüfen“) instead of replacing it silently."""

    adopted_on: date
    state: GoalPathState
    monthly: NonNegativeMoney  # „Anlegbar“ + extra, invested a month
    extra: NonNegativeMoney
    rate: PathRate | None = None  # the rate counted on: the typed rates, or the return needed
    return_needed: PathRate | None = None  # step 2 only
    windows: int | None = Field(default=None, ge=0)
    reached_windows: int | None = Field(default=None, ge=0)
    wants_budget_total: NonNegativeMoney
    # „Jetzt anlegen“ that day (§7.11 (k)): the money above the reserve target the walk invests
    # in its first month and its crypto part, so the tracking's first row plans it; None when
    # the walk invests none of it, and on a path adopted before 27 Nov 2026
    above_target: NonNegativeMoney | None = None
    above_target_crypto: NonNegativeMoney | None = None
    # What it was computed from: the goal, the typed rates, the wants target, and „Anlegbar“
    # and the room of that day.
    goal: Goal
    value_change: ValueChange
    wants_max: BudgetPercent | None = None
    anlegbar: Money
    room: NonNegativeMoney
    # The investment split in force that day (None: unset), stored for a later check of a
    # moved split; rules/goal/path.py `moved` does not read it yet.
    investment_split: InvestmentSplit | None = None
    # The wants budget the path wrote as the spending changes (empty on track, where the
    # household's own budget is kept), so adopting again strips only that budget while the
    # spending changes in force still are it (services.goal._without_path_budget)
    budget: list[GoalPathBudgetChange] = Field(default_factory=list, max_length=200)
    # Phase 10 §7.15 (g), D326 (3 Dec 2026): a path that cuts writes its cut into the fixed
    # budget (`budget_written`, the lever `budget` written with it) instead of spending
    # changes; `budget_before` is the saved budget it replaced (None: none was saved), so
    # adopting again reads the path on what it was computed from while the budget in force
    # still is the one written (services.goal._without_path_budget). Both None on a path
    # adopted before 3 Dec 2026 or one that cuts nothing.
    budget_before: "SavedBudget | None" = None
    budget_written: "SavedBudget | None" = None
    # The path's walk from the month after the newest closed one to the due month, at most the
    # walk's forty years
    months: list[GoalPathMonth] = Field(default_factory=list, max_length=481)

    @model_validator(mode="after")
    def _path(self) -> Self:
        if self.state not in ADOPTABLE_STATES:
            raise ValueError(f"{LEVER_INVALID}: only a path that holds is adopted")
        if self.monthly != self.anlegbar + self.extra or self.extra > self.room:
            raise ValueError(f"{LEVER_INVALID}: a path is Anlegbar + an extra within the room")
        if (self.state is GoalPathState.DOABLE_RETURN) != (self.return_needed is not None):
            raise ValueError(f"{LEVER_INVALID}: a return is needed exactly on step 2")
        seen = [m.month for m in self.months]
        if seen != sorted(set(seen)) or any(m > self.goal.year_end for m in seen):
            raise ValueError(
                f"{LEVER_INVALID}: the path's months, in order, up to the goal's year end"
            )
        return self


class SavedFixedPayment(Schema):
    """One fixed payment of a saved budget (phase 10 §7.15 (a), D320): a recurring series of
    D300 at its expected monthly amount on the day the budget was saved, so a later price
    change, a new series or one that ended shows against it („Budget prüfen“, D325). `key` is
    the series' key (BudgetFixedPayment.key), `category` its newest payment's code then."""

    key: UUID
    category: AllocationCategory
    label: str = Field(max_length=200)
    monthly: NonNegativeMoney
    # D322 amended 3 Dec 2026: a fixed want the budget cancels, whole (never half a
    # subscription); it counts 0 in the budget, its monthly amount kept for the panel.
    cancelled: bool = False


class SavedBudget(Schema):
    """The lever `budget` (phase 10 §7.15 (a), D320): the household's fixed monthly budget in
    euros, saved only when a member saves it (D325). `amounts`: one amount per controllable
    category, keyed by the code that stands for it as Monat lists it (a group's code for the
    group's codes of its class, any other code for itself: rules/budget/fixed_budget.py
    `category_of`); `fixed`: the fixed payments at the save. A one-off code is never in it;
    planned one-offs (the levers' `one_offs`) stand beside it. `income_at_save` and
    `saving_at_save` are written by the server on every save, never typed. `dismissed`: the
    fingerprint of the „Budget prüfen“ triggers a member answered with „Nicht jetzt“, so the
    to-do stays away until something else triggers it (no migration: levers are JSON)."""

    amounts: dict[AllocationCategory, NonNegativeMoney] = Field(default_factory=dict)
    fixed: list[SavedFixedPayment] = Field(default_factory=list, max_length=200)
    from_month: YearMonth
    income_at_save: Money | None = None
    saving_at_save: Money | None = None
    dismissed: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def _shape(self) -> Self:
        if len(self.amounts) > 200:
            raise ValueError(f"{LEVER_INVALID}: at most 200 budget amounts")
        keys = [f.key for f in self.fixed]
        if len(keys) != len(set(keys)):
            raise ValueError(f"{LEVER_INVALID}: one fixed payment per series")
        return self

    @property
    def kept_fixed(self) -> list[SavedFixedPayment]:
        """The fixed payments the budget plans: every one but those it cancels."""
        return [f for f in self.fixed if not f.cancelled]

    @property
    def total(self) -> Decimal:
        """Σ fixed kept + Σ amounts: the monthly spending the budget plans (D321)."""
        fixed = sum((f.monthly for f in self.kept_fixed), Decimal("0.00"))
        return fixed + sum(self.amounts.values(), Decimal("0.00"))


class HouseholdLevers(Schema):
    """`household_scenario.levers` (D248). The defaults are the spec's (§18 Q1)."""

    reserve_target_months: TargetMonths = Decimal("6.0")
    buffer_percent: BufferPercent = Decimal("10")
    horizon_months: int = Field(default=60, ge=12, le=240)
    reserve_accounts: ReserveAccounts = Field(default_factory=ReserveAccounts)
    plan_overrides: list[PlanOverride] = Field(default_factory=list)
    income_changes: list[IncomeChange] = Field(default_factory=list)
    one_offs: list[OneOff] = Field(default_factory=list)
    value_change: ValueChange = Field(default_factory=ValueChange)
    net_worth_years: int = Field(default=10, ge=1, le=30)
    bands: list[BandLimits] = Field(default_factory=list)  # confirmed limits (D250 (3))
    spending_changes: list[SpendingChange] = Field(default_factory=list)  # D263, §7.6
    # Phase 10 D274: the household's own budget targets and its moves of a code to the other
    # class, both empty by default so every row stored before still validates. Only the shape
    # is checked here: which codes may be moved is refused when a scenario is saved
    # (services.household_scenarios.check_levers), and rules/budget ignores a stored move the
    # taxonomy no longer allows, so a later taxonomy change never breaks a stored row's read.
    budget_targets: BudgetTargets = Field(default_factory=BudgetTargets)
    budget_class_overrides: dict[AllocationCategory, BudgetClass] = Field(default_factory=dict)
    # Phase 10 D307 (§7.12 (b)): the household's switch per spending code, true counted as
    # one-off, false as regular, beside the taxonomy's default
    # (rules.household.taxonomy.one_off_codes). Empty by default and then left out of the
    # dump, so every row stored before stays byte for byte what it was. Only the shape is
    # checked here; a non-spending code is refused when a scenario is saved
    # (services.household_scenarios.check_levers) and ignored on read.
    one_off_overrides: dict[AllocationCategory, bool] = Field(default_factory=dict)
    # Phase 10 §7.9 (d): the household's goal and what it chose for it, None when unset. A
    # None is left out of the dump, so a row stored without a goal stays byte for byte what it
    # was, and every answer that shows levers is unchanged (_without_unset_goal).
    goal: Goal | None = None
    goal_choice: GoalChoice | None = None
    # Phase 10 §7.11 (a) 2, D301: the household's investment split, None when unset (the walk
    # then takes the savings plans' or the holdings' mix, rules/investment_split.py). Left out
    # of the dump when None, like the goal.
    investment_split: InvestmentSplit | None = None
    # Phase 10 §7.11 (i), D311: the path adopted with „Diesen Plan übernehmen“, None until then;
    # left out of the dump when None, like the goal.
    goal_path: GoalPathLever | None = None
    # Phase 10 §7.15 (a), D320: the fixed budget in euros, None until a member saves one; left
    # out of the dump when None, like the goal, so every row stored before stays what it was.
    budget: SavedBudget | None = None
    # Phase 10 §7.25 (b), D363: over how many months the money above the reserve target today
    # is invested (None: ABOVE_TARGET_MONTHS, 12); left out of the dump when None
    above_target_months: int | None = Field(default=None, ge=1, le=36)
    # Phase 10 §7.25 (a), D362: the planned future events; left out of the dump when empty, so
    # every row stored before stays byte for byte what it was
    events: list[PlannedEvent] = Field(default_factory=list, max_length=20)

    @model_serializer(mode="wrap")
    def _without_unset_goal(self, handler: SerializerFunctionWrapHandler):
        # No return annotation: pydantic then keeps the fields' JSON schema for the answer.
        data = handler(self)
        if isinstance(data, dict):
            for key in (
                "goal",
                "goal_choice",
                "investment_split",
                "goal_path",
                "budget",
                "above_target_months",
            ):
                if data.get(key) is None:
                    data.pop(key, None)
            if not data.get("one_off_overrides"):
                data.pop("one_off_overrides", None)
            if not data.get("events"):
                data.pop("events", None)
        return data

    @model_validator(mode="after")
    def _unique(self) -> Self:
        from hausbuch.rules.plan.spending import refused_one_off, refused_together

        # on_read: a pair D658 newly put in one group still loads (refused on save only)
        reason = refused_together(self.spending_changes, on_read=True) or refused_one_off(
            self.spending_changes, self.one_off_overrides
        )
        if reason is not None:
            raise ValueError(f"{LEVER_INVALID}: {reason}")
        keys = [o.plan_key for o in self.plan_overrides]
        if len(keys) != len(set(keys)):
            raise ValueError(f"{LEVER_INVALID}: one override per plan")
        figures = [b.figure for b in self.bands]
        if len(figures) != len(set(figures)):
            raise ValueError(f"{LEVER_INVALID}: one band per figure")
        return self


class HouseholdScenarioCreate(Schema):
    name: str = Field(min_length=1, max_length=100)
    is_default: bool = False
    levers: HouseholdLevers = Field(default_factory=HouseholdLevers)
    supersedes_id: UUID | None = None
    withdrawn: bool = False

    @model_validator(mode="after")
    def _withdrawal(self) -> Self:
        if self.withdrawn and self.supersedes_id is None:
            raise ValueError("a withdrawal supersedes the scenario it withdraws")
        return self


class HouseholdScenario(HouseholdScenarioCreate):
    """household_scenario row (append-only; §11 names its columns created_*)."""

    id: UUID
    workspace_id: UUID
    created_at: datetime
    created_by: UUID | None = None


# --- The plan today (§6) ----------------------------------------------------------------


class SurplusKey(StrEnum):
    """The rows of „So entsteht die Zahl“, in this order (D244, §6.1)."""

    MEAN_INCOME = "mean_income"
    MEAN_REGULAR_SPENDING = "mean_regular_spending"
    MEAN_RENTAL_CASH = "mean_rental_cash"
    FREE_CASH = "free_cash"
    BUFFER = "buffer"
    INVESTABLE = "investable"
    MEDIAN_FREE_CASH = "median_free_cash"
    LOWEST_FREE_CASH = "lowest_free_cash"
    ONE_OFF_SPENDING_LEFT_OUT = "one_off_spending_left_out"


class SurplusRow(Schema):
    key: SurplusKey
    amount: Money
    month: YearMonth | None = None  # the lowest month's
    sources: list[UUID] = Field(default_factory=list)


class Surplus(Schema):
    """§6.1. Free cash is the sum of the three rounded means (D244); the buffer is 0 when the
    free cash is not positive; investable = max(0, free cash − buffer)."""

    rows: list[SurplusRow]

    def amount(self, key: SurplusKey) -> Decimal:
        return next(r.amount for r in self.rows if r.key is key)

    @model_validator(mode="after")
    def _rows(self) -> Self:
        if [r.key for r in self.rows] != list(SurplusKey):
            raise ValueError("every row once, in the spec's order")
        k = SurplusKey
        free = self.amount(k.MEAN_INCOME) - self.amount(k.MEAN_REGULAR_SPENDING)
        free += self.amount(k.MEAN_RENTAL_CASH)
        if self.amount(k.FREE_CASH) != free:
            raise ValueError("free cash = mean income − mean regular spending + mean flat")
        if free <= 0 and self.amount(k.BUFFER) != 0:
            raise ValueError("no buffer without free cash")
        if self.amount(k.INVESTABLE) != max(Decimal("0.00"), free - self.amount(k.BUFFER)):
            raise ValueError("investable = max(0, free cash − buffer)")
        return self


class PlanClass(StrEnum):
    DEPOT = "depot"
    CRYPTO = "crypto"


class SplitSource(StrEnum):
    """Where the effective split came from (§7.11 (a) 2): the saved lever, the continuing
    savings plans' mix, today's holdings' mix, or nothing (nothing saved, planned or held)."""

    SAVED = "saved"
    SAVINGS_PLANS = "savings_plans"
    HOLDINGS = "holdings"
    NONE = "none"


class EffectiveSplit(Schema):
    """§7.11 (a) 2: the mix the goal's walk invests the money above the reserve in. A kind
    without a typed yearly rate is in `left_out` and the other kind takes its share; when
    every kind with a share is left out, `shares` is None (nothing moves) and the to-do
    „Rendite eintragen“ names them. Computed by rules/investment_split.py from the levers and the
    stored rows, on every read."""

    source: SplitSource
    shares: InvestmentSplit | None = None  # None: nothing moves
    left_out: list[PlanClass] = Field(default_factory=list)
    todos: list[HealthTodo] = Field(default_factory=list)


class SplitPrefill(Schema):
    """§7.11 (f) 1: what the household bought per kind over the window (the closed months,
    at most twelve), as shares that only fill the form. Purchases into an account of the
    reserve's set are left out (D304)."""

    from_month: YearMonth
    to_month: YearMonth
    bought: dict[PlanClass, NonNegativeMoney]
    split: InvestmentSplit


class NotInvestedLine(Schema):
    """One kind whose purchases over the window stayed below its saved share (§7.11 (a) 6):
    `amount` = the share of everything invested less what was bought in it."""

    asset_class: PlanClass
    target_percent: SplitPercent
    actual_percent: SplitPercent
    amount: PositiveMoney


class NotInvested(Schema):
    """§7.11 (a) 6, „noch nicht angelegt“: once a split is saved, the amount by which the
    window's purchases fall short of it. A fact only: no reminder, no email, no colour. In
    `generic` mode (D251) `lines` is empty and only the amount is named."""

    from_month: YearMonth
    to_month: YearMonth
    invested: PositiveMoney
    amount: PositiveMoney
    lines: list[NotInvestedLine] = Field(default_factory=list)


class SavingsPlan(Schema):
    """A savings plan detected from the last three closed months (D245): the same destination
    in each of the three, monthly = the median of the three sums."""

    key: PlanKey
    destination_account_id: UUID | None = None
    destination_payee: str | None = None
    asset_class: PlanClass
    monthly: NonNegativeMoney
    months: list[Money] = Field(min_length=3, max_length=3)
    overridden: bool = False

    @model_validator(mode="after")
    def _destination(self) -> Self:
        if (self.destination_account_id is None) == (self.destination_payee is None):
            raise ValueError("a plan goes to an account or to a payee")
        return self


class PlanMonth(Schema):
    """One future month of §7.1; `spending_delta` is §7.6 (3)'s Δ(k), Σ (planned − mean) over
    the spending changes in force, already inside `free`."""

    month: YearMonth
    flat: Money
    free: Money
    investable: Money
    spending_delta: Money = Decimal("0.00")


class Path(Schema):
    """D246, §7.2. None: not within the horizon."""

    key: PathKey
    paused: list[PlanKey] = Field(default_factory=list)
    to_reserve_first_month: Money
    reached: YearMonth | None = None
    months_needed: int | None = Field(default=None, ge=0)
    used_up: YearMonth | None = None
    reserve_at_horizon: Money


# --- The net worth in some years (§7.5, D247 amended) -----------------------------------


class PathLater(Schema):
    """One path's amount to the reserve per month from `FlatChange.month` on."""

    key: PathKey
    to_reserve: Money


class FlatChange(Schema):
    """The month the flat's default scenario first gives another monthly result than the
    first plan month (phase 4's projected year after the newest closed month's year, §7.1),
    computed without one-offs: that month's flat result, the flat result of the months before
    it (`before_is_mean`: that is the window's measured mean, „statt im Schnitt“), and each
    path's amount to the reserve from then on (the month's investable less the plans that
    continue on that path), in the order of `HouseholdPlan.paths`."""

    month: YearMonth
    flat: Money
    before: Money
    before_is_mean: bool
    paths: list[PathLater]


class ProjectionChange(Schema):
    """The change since the start in five rows that sum to it (§7.5 (7))."""

    on_accounts: Money
    paid_in: Money  # into the savings plans
    from_assumptions: Money  # per class: value − start − paid in
    from_assumptions_by_class: dict[PlanClass, Money] = Field(default_factory=dict)
    flat_value: Money  # the flat's value by its scenario
    loan_repaid: Money
    total: Money

    @model_validator(mode="after")
    def _sums(self) -> Self:
        rows = self.on_accounts + self.paid_in + self.from_assumptions
        if rows + self.flat_value + self.loan_repaid != self.total:
            raise ValueError("the five rows sum to the change")
        by_class = sum(self.from_assumptions_by_class.values(), Decimal("0.00"))
        if self.from_assumptions_by_class and by_class != self.from_assumptions:
            raise ValueError("the classes sum to the assumptions' part")
        return self


class ProjectionPoint(Schema):
    """One 31 December (or the start): the classes, the liabilities, the total."""

    on: date
    bank: Money
    depot: Money
    crypto: Money
    property: Money
    loans: Money  # positive: owed on the properties' loans
    other_liabilities: Money  # a card's debt, kept at its start value
    total: Money
    change: ProjectionChange | None = None  # None at the start

    @model_validator(mode="after")
    def _total(self) -> Self:
        assets = self.bank + self.depot + self.crypto + self.property
        if assets - self.loans - self.other_liabilities != self.total:
            raise ValueError("total = the classes − the liabilities")
        if self.change is not None and not (self.on.month == 12 and self.on.day == 31):
            raise ValueError("a projected point is a 31 December")
        if self.change is None and not is_month_end(self.on):
            raise ValueError("the start is a month-end with a stored run")
        return self


class AssumptionKind(StrEnum):
    DEPOT_RATE = "depot_rate"
    CRYPTO_RATE = "crypto_rate"
    FLAT_GROWTH = "flat_growth"  # the property scenario's value growth (phase 4)


class ProjectionAssumption(Schema):
    """What was assumed, by which scenario row (§7.5 (9))."""

    kind: AssumptionKind
    value: AssumptionValue
    scenario_id: UUID  # a household_scenario or, for the flat, a projection_scenario
    property_id: UUID | None = None
    created_at: datetime
    created_by: UUID | None = None


class EmergencyMonth(Schema):
    """Phase 10 §7.19 (c), D339: a walk month in „Notfallmodus“ (its income does not cover the
    budget and the savings plans) and what was paused that month."""

    month: YearMonth
    paused_plans: Money
    paused_wants: Money


class NetWorthProjection(Schema):
    """§7.5. Instead of the points, the to-dos when an input is missing (§7.5 (1))."""

    start: ProjectionPoint | None = None
    points: list[ProjectionPoint] = Field(default_factory=list)
    assumptions: list[ProjectionAssumption] = Field(default_factory=list)
    # Always None since phase 10 §7.11 (a) 4 (D301): the walk runs past each property's sale
    # year, so no sale cuts the points any more; kept so older clients still read the answer.
    ends_before_sale_year: int | None = None
    used_up: YearMonth | None = None  # the as_is path's reserve falls below 0 (§7.5 (8))
    todos: list[HealthTodo] = Field(default_factory=list)
    # Phase 10 §7.19 (c), D339: the walked months in „Notfallmodus“, in order (the month the
    # reserve is used up included), read only
    emergency: list[EmergencyMonth] = Field(default_factory=list)

    @model_validator(mode="after")
    def _either(self) -> Self:
        if self.todos and self.points:
            raise ValueError("a missing input gives to-dos and no figure")
        if self.points and self.start is None:
            raise ValueError("the points start from a stored run")
        return self


# --- Spending in play (D263, §7.6) and the comparison (§7.7) ---------------------------


class PlayedChange(Schema):
    """One change of the levers with what it plans (§7.6 (3)): `planned` per month while it is
    in force, `delta` = planned − the code's mean."""

    change: SpendingChange
    planned: Money
    delta: Money


class SpendingPlayRow(Schema):
    """One spending code (§7.6 (5)): its measured mean (§7.6 (2)), the amount planned for the
    first future month and its change against the mean, and the changes the levers hold for
    it. `playable`: a change may name this code on its own row; a group's fallback code is
    planned on the group's row (it stands for the whole group), and bank fees, uncategorised
    lines and a refund count in the mean but are never planned (§7.6 (1))."""

    code: AllocationCategory
    mean: Money
    planned_first: Money
    change_first: Money
    playable: bool = True
    changes: list[PlayedChange] = Field(default_factory=list)


class SpendingPlayGroup(Schema):
    """A spending group as the Haushalt screen groups it. `code`: the code that stands for the
    whole group (its fallback, or its only code), None for a group that has neither (Steuerlich
    relevant, Bewegungen, Depot); `changes`: the changes naming that code. The group's mean is
    Σ of its rows; `change_first` holds the group's and the rows' changes of the first month."""

    group: HouseholdGroup
    code: AllocationCategory | None = None
    mean: Money
    planned_first: Money
    change_first: Money
    changes: list[PlayedChange] = Field(default_factory=list)
    rows: list[SpendingPlayRow]


class RateSegment(Schema):
    """The savings rate with the changes over consecutive months that share it and the
    regular spending planned in them, Ā_regular + Δ(k) (§7.6 (4))."""

    from_month: YearMonth
    to_month: YearMonth
    rate: Ratio | None = None  # None when Ē ≤ 0
    regular_spending: Money
    # „Anlegbar pro Monat“ in these months by §7.1 with the flat at its measured mean and no
    # one-off (the screen's „ohne Einmalausgaben“); None when the caller passes no month function
    investable: Money | None = None


class SpendingPlay(Schema):
    """§7.6 (5): every code with a mean or a change, grouped; today's rate without one-offs;
    the rate with the changes per stretch of months, never a mean of the months."""

    groups: list[SpendingPlayGroup] = Field(default_factory=list)
    mean_regular_spending: Money
    rate_regular_now: Ratio | None = None
    rates: list[RateSegment] = Field(default_factory=list)
    # „Neue Ausgabe“: the codes a change may name that have no mean and no change yet, in the
    # taxonomy's order; a group's fallback code only while its group has no row
    addable: list[AllocationCategory] = Field(default_factory=list)

    @model_validator(mode="after")
    def _sum(self) -> Self:
        total = sum((r.mean for g in self.groups for r in g.rows), Decimal("0.00"))
        if total != self.mean_regular_spending:
            raise ValueError("the codes' means sum to the mean regular spending (§7.6 (2))")
        return self


class ComparisonWords(StrEnum):
    MORE = "more"  # „<Betrag> mehr als geplant“
    LESS = "less"  # „<Betrag> weniger als geplant“
    AS_PLANNED = "as_planned"  # „wie geplant“, |difference| < 1 €


class SpendingComparisonRow(Schema):
    """One code the scenario plans for the month (§7.7)."""

    code: AllocationCategory
    group: HouseholdGroup
    planned: Money
    actual: Money
    difference: Money  # actual − planned, signed
    words: ComparisonWords
    text: str  # the words with the amount in whole euros, as the screen shows them
    sources: list[UUID] = Field(default_factory=list)

    @model_validator(mode="after")
    def _difference(self) -> Self:
        if self.difference != self.actual - self.planned:
            raise ValueError("difference = actual − planned")
        return self


class SpendingComparison(Schema):
    """GET /household-plan/comparison?month= (§7.7): the default scenario in force on the
    month's last day (today for the running month); `final` when the month has ended and is
    closed, otherwise the figures are „bisher“ and `open_lines` wait in Zu prüfen. No colour,
    no mark (D263 (e))."""

    month: YearMonth
    final: bool
    open_lines: int = Field(default=0, ge=0)
    scenario_id: UUID | None = None
    scenario_created_at: datetime | None = None
    rows: list[SpendingComparisonRow] = Field(default_factory=list)


class HouseholdPlanPreview(Schema):
    """POST /household-plan/preview (D263 (c)): the levers as typed; nothing is stored.
    `scenario_id`: the row previewed (its levers replaced; what is carried from it is not
    refused), else the default scenario in force."""

    levers: HouseholdLevers
    scenario_id: UUID | None = None


class ReserveNeedParts(Schema):
    """Haushalt › Reserve's need in three parts (phase 10 §7.14, mockup 33d frame 6, step 2),
    read on GET only, never stored: the fixed payments among Notwendiges (their means over the
    window, rules.budget.fixed), the variable rest of Notwendiges, and the flat's shortfall;
    fixed + variable + flat_gap = Reserve.need to the cent."""

    fixed: Money
    variable: Money  # may be negative (a refund in the class)
    flat_gap: Money

    @property
    def total(self) -> Decimal:
        return self.fixed + self.variable + self.flat_gap


class ReserveCandidate(Schema):
    """An account the lever `reserve_accounts.added` could add but the reserve does not list
    (a depot, a rental account; phase 10 D304), with its balance on the reserve's day; for
    Haushalt › Reserve's switches (mockup 33d frame 7). Read only."""

    account_id: UUID
    kind: AccountKind
    rental: bool = False
    balance: Money
    as_of: date


class ReserveInTransit(Schema):
    """A reserve account with money still on its way to it (phase 6 D292 (3)): its statement
    balance and the part in transit, which together make its reserve balance. Read only."""

    account_id: UUID
    statement: Money
    in_transit: Money


class HouseholdPlan(Schema):
    """GET /household-plan (§13)."""

    as_of: date
    scenario_id: UUID | None = None  # None: the defaults
    levers: HouseholdLevers
    newest_closed: YearMonth | None = None
    surplus: Surplus | None = None
    plans: list[SavingsPlan] = Field(default_factory=list)
    already_invested: Money | None = None  # Σ monthly of the plans
    # Phase 10 §7.14 (mockups 33g frame 10, 33i), read only, never stored: Σ monthly of the
    # plans per class („Sparpläne · 1.000 € im Monat“), and each plan's last payment day in the
    # three months it was read from („am 3.“, „zuletzt 3. Nov.“), by plan key.
    plans_monthly: dict[PlanClass, Money] = Field(default_factory=dict)
    plans_last_paid: dict[str, date] = Field(default_factory=dict)
    # Mockup 33g frame 10 step 2 („Gegen euren Plan“), read only: per class with a share in the
    # split, the plan's monthly amount for it against its savings plans (rules/kind_plan.py);
    # empty without an adopted path or a split.
    plans_by_hand: dict[PlanClass, PlanByHand] = Field(default_factory=dict)
    investable_left: Money | None = None  # investable − already invested, signed
    reserve: Reserve | None = None
    paths: list[Path] = Field(default_factory=list)
    # the plans with no pause row of their own (more than four plans): the screen's „weitere“
    paths_others: list[PlanKey] = Field(default_factory=list)
    # the flat's mean C when positive: that part lands on the rental account first, which is
    # not a reserve account by default (D246's „davon X € auf dem Mietkonto“); None otherwise,
    # and None while the lever `reserve_accounts.added` counts a rental account (PR #434 E)
    paths_on_rental_account: Money | None = None
    # the first month the flat's own scenario replaces the measured mean, with each path's
    # monthly amount from then on (mockup 12: „ab Januar 2028: 1.139 € im Monat“); None when
    # that one month's figure would not hold from then on (paths.holds_from, PR #434 B)
    flat_change: FlatChange | None = None
    months: list[PlanMonth] = Field(default_factory=list)
    proposed_one_offs: list[ProposedOneOff] = Field(default_factory=list)
    projection: NetWorthProjection | None = None
    spending_play: SpendingPlay | None = None  # D263, §7.6; None below three closed months
    # Phase 10 §7.11 (a) 2, (a) 6, (f) 1: the mix the goal's walk invests in, the form's
    # prefill from the window's purchases, and „noch nicht angelegt“ for Anlagen; each None
    # below three closed months (the prefill also when nothing was bought, the last also
    # without a saved split or a shortfall). The split's to-do stays on `investment_split`.
    investment_split: EffectiveSplit | None = None
    investment_split_prefill: SplitPrefill | None = None
    not_invested: NotInvested | None = None
    # Phase 10 §7.11 (d), „Anlegbar jetzt“: the reserve above its target today, which the walk
    # invests in its first month (D301 (a) 3); None below three closed months. Read on GET,
    # never part of the stored Reserve or a snapshot.
    above_target: NonNegativeMoney | None = None
    # Phase 10 §7.14, Haushalt › Reserve (mockup 33d), read only, never stored: the window's
    # first closed month („Ø Jun.–Okt.“); the reserve's interest a month at its typed yearly
    # rate (amount × rate ÷ 12, to the cent half-up, as the goal's walk earns it; 0 while the
    # reserve is not positive; None without a typed rate); the accounts that could be added;
    # and the need in parts (GET only, None on a preview). Each None below three closed months.
    window_from: YearMonth | None = None
    reserve_interest: Money | None = None
    reserve_candidates: list[ReserveCandidate] = Field(default_factory=list)
    reserve_need_parts: ReserveNeedParts | None = None
    # The reserve accounts with money „unterwegs“ to them (ReserveBalance.in_transit not 0),
    # so Reserve shows the statement balance and the money on its way apart, as Konten does
    # (Luis, 3 Dec 2026). Read on GET, never stored.
    reserve_in_transit: list[ReserveInTransit] = Field(default_factory=list)
    todos: list[HealthTodo] = Field(default_factory=list)


# --- The fixed budget's writes (phase 10 §7.15 (g), D326) ---------------------------------


class BudgetResolution(StrEnum):
    """Which amount a budget category keeps where a spending change plans it too (phase 10
    §7.15 (g), 3 Dec 2026): the save's, or the one the changes imply."""

    BUDGET = "budget"
    CHANGE = "change"


class FixedBudgetSave(Schema):
    """POST /household-budget/fixed: the amount a month per budget category (Q-O197: the
    category keys GET /household-budget/fixed's proposal lists) and the first month it
    applies (the month running today when not given, never before it). The fixed payments,
    `income_at_save` and `saving_at_save` are the server's."""

    amounts: dict[AllocationCategory, NonNegativeMoney] = Field(max_length=200)
    from_month: YearMonth | None = None
    # D322 amended 3 Dec 2026: the keys of the fixed wants listed today the budget cancels
    # whole (the proposal's `cancelled` ones, or the household's own choice); a fixed need
    # is never cancelled.
    cancelled: list[UUID] = Field(default_factory=list, max_length=200)
    # 3 Dec 2026 (Luis: keep what differs, ask on a collision): per budget category a spending
    # change plans too, the amount kept; the colliding changes are then taken out of the
    # budget's months. Without it such a save is refused household_scenario.budget_collision.
    resolutions: dict[AllocationCategory, BudgetResolution] = Field(
        default_factory=dict, max_length=200
    )
    # §7.18 (c), D349 (5 Dec 2026): GET /household-budget/fixed's `proposal_fingerprint` of the
    # proposal these amounts were read from; when given and the proposal today has another,
    # the save is refused 409 household_scenario.budget_proposal_changed and nothing is stored.
    # Left out (Durchspielen's own amounts), the save is not checked against the proposal.
    proposal_fingerprint: str | None = Field(default=None, min_length=1, max_length=64)


class BudgetKeepRequest(Schema):
    """POST /household-budget/keep (phase 10 §7.18 (c), (i), D331): „Behalten“ (`keep`) or
    „Nicht mehr behalten“ (`release`) on a proposed cut: `key` a category code for `category`,
    today's BudgetFixedPayment.key for `fixed`. `resolutions` as on POST
    /household-goal/path/adopt, for the plan adopted again with the keep (§7.18 (c) 5)."""

    model_config = ConfigDict(frozen=True)

    kind: BudgetKeepKind
    key: str = Field(min_length=1, max_length=64)
    answer: BudgetKeepAnswer
    resolutions: dict[AllocationCategory, BudgetResolution] = Field(
        default_factory=dict, max_length=200
    )


class GoalPathAdopt(Schema):
    """POST /household-goal/path/adopt's optional body (review 3 Dec 2026): per budget category
    a lasting spending change of the household plans too, the amount kept, as on
    POST /household-budget/fixed. Without it such an adopt is refused
    household_scenario.budget_collision, listing each collision. Any other field is ignored:
    the path itself is always computed on the server (§7.11 (i) 5)."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    resolutions: dict[AllocationCategory, BudgetResolution] = Field(
        default_factory=dict, max_length=200
    )


class FixedBudgetDismiss(Schema):
    """POST /household-budget/fixed/dismiss („Nicht jetzt“): the triggers' fingerprint as GET
    /household-budget/fixed gave it."""

    fingerprint: str = Field(min_length=1, max_length=64)


class HouseholdScenarioBudget(HouseholdScenario):
    """POST /household-budget/fixed, …/dismiss and …/adopt-changes, 201: the default scenario
    the budget was written into (or the row in force, when nothing changed), with GET
    /household-budget/fixed's answer read after the write committed (as the path's adopt,
    §7.13 (d) 7), so the screen shows the saved budget without a second request."""

    budget_view: FixedBudgetView
