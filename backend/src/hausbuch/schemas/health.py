"""The household's key figures and their marks (docs/phases/phase-9.md §4, §5, §11, §12;
migration 0048).

Phase 9 step 0 writes the shapes; step 1 fills them (rules/health/, services/health.py).
Every figure is computed on read from confirmed allocations and stored runs (D230); only a
closed month's figures are stored once, in `health_snapshot` (D242). Amounts are exact sums
to the cent; ratios are rounded to four places half-up, multiples to two, reserve months to
one (§4.2, D235, D237, D239). A figure that cannot be computed is None, never 0, and a
`HealthTodo` says what to do (D250 (8)).
"""

import calendar
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from .allocation import AllocationCategory
from .common import _STRING_ONLY, Money, NonNegativeMoney, Schema, _string_schema
from .common import Fraction as ExactShare
from .enums import AccountKind
from .household import HouseholdGroup, NetWorthClass
from .household import SavingsRate as Ratio  # signed, four places (numeric(9,4))

# A calendar month, "2027-05".
YearMonth = Annotated[str, Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]

# A share of the gross assets (D240): 0 to 1, four places.
Share = Annotated[
    Decimal, Field(ge=0, le=1, max_digits=5, decimal_places=4), _STRING_ONLY, _string_schema(4)
]
# Schulden zu Jahreseinkommen (D239 (4)): a multiple with two places.
Multiple = Annotated[
    Decimal, Field(ge=0, max_digits=9, decimal_places=2), _STRING_ONLY, _string_schema(2)
]
# Reserve months (D237): one place.
# Signed: a reserve below 0 (cards' debt above the balances, an overdrawn account, D237) is
# below 0 months of the need, never an error.
ReserveMonths = Annotated[
    Decimal, Field(max_digits=7, decimal_places=1), _STRING_ONLY, _string_schema(1)
]
# The reserve target in months of the need (D238, §7.3): 0 to 24 in steps of 0.5.
TargetMonths = Annotated[
    Decimal,
    Field(ge=0, le=24, max_digits=3, decimal_places=1, multiple_of=Decimal("0.5")),
    _STRING_ONLY,
    _string_schema(1),
]
# A limit of a mark (D250): a ratio or, for the reserve, a share of the target; signed, since
# a member may type a negative limit for the savings rate.
LimitValue = Annotated[
    Decimal,
    Field(ge=-100, le=100, max_digits=8, decimal_places=4),
    _STRING_ONLY,
    _string_schema(4, signed=True),
]

BAND_ORDER_INVALID = "band.limits_out_of_order"
BAND_ON_SHARE = "band.share_refused"


def month_of(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def is_month_end(day: date) -> bool:
    return day.day == calendar.monthrange(day.year, day.month)[1]


def _consecutive(months: list[str]) -> bool:
    def index(month: str) -> int:
        year, number = month.split("-")
        return int(year) * 12 + int(number) - 1

    return all(index(b) - index(a) == 1 for a, b in zip(months, months[1:], strict=False))


# --- To-dos (D250 (8): the shape of NetWorthTodo) ---------------------------------------


class HealthTodoCode(StrEnum):
    MONTH_END_MISSING = "month_end_missing"  # „Monatsabschluss festhalten“
    ACCOUNT_NOT_COVERED = "account_not_covered"  # a statement or fetch missing for the month
    LINES_WAITING = "lines_waiting"  # lines of the month wait in Zu prüfen
    TRANSFER_OPEN = "transfer_open"  # a transfer leg without its counterpart
    TOO_FEW_MONTHS = "too_few_months"  # fewer than three closed months (D231)
    BALANCE_STALE = "balance_stale"  # a counted reserve account older than 7 days (§5.2)
    BANDS_UNCONFIRMED = "bands_unconfirmed"  # „Ampel-Grenzen festlegen“ (D250 (3))
    NO_DEFAULT_SCENARIO = "no_default_scenario"  # „Szenario für die Wohnung anlegen“
    SCENARIO_CHECK = "scenario_check"  # „Szenario prüfen“ (§7.3)
    RATE_MISSING = "rate_missing"  # „Annahme eintragen“ (§7.5 (1))
    INCOME_CHANGE_LINK = "income_change_link"  # an income change beside Eigentümer (Q-O141)
    UNCATEGORIZED_LINES = "uncategorized_lines"  # „N Zahlungen einordnen“ (phase 10 D272 (4))
    LIVING_AREA_MISSING = "living_area_missing"  # „Wohnfläche eintragen“ (phase 10 §7.11 (h))
    PLAN_CHECK = "plan_check"  # „Plan prüfen“: an adopted path's inputs moved (§7.11 (i) 5)
    BUDGET_CHECK = "budget_check"  # „Budget prüfen“: a saved budget's inputs moved (§7.15 (f))


class HealthTodo(Schema):
    """A gap as a plain to-do with the button or page that closes it (principle 7)."""

    code: HealthTodoCode
    text: str
    action: str  # the button's or link's words
    href: str


# --- The household month (§4, D230–D236) ------------------------------------------------


class MonthLine(Schema):
    """Input of `rules/health/month` (step 1): one confirmed, non-zero allocation booked in
    the month, signed as on the account (money in positive). `purchase_cost`: a private line
    whose document is the Beleg of a property's Nebenkosten row (D234), counted as
    hh_investment_property whatever it was booked as."""

    allocation_id: UUID
    category: AllocationCategory
    amount: Money
    purchase_cost: bool = False


class RentalMonth(Schema):
    """The confirmed, non-zero allocations of one property's rental accounts booked in the
    month, summed by phase 4's sets (§4.1). Signed: a refund to a tenant lowers its block."""

    month: YearMonth
    property_id: UUID
    rent: Money = Decimal("0.00")
    other_income: Money = Decimal("0.00")
    umlagen_in: Money = Decimal("0.00")
    umlagen_out: Money = Decimal("0.00")
    running: Money = Decimal("0.00")
    interest: Money = Decimal("0.00")
    principal: Money = Decimal("0.00")
    invested: Money = Decimal("0.00")  # the INVESTED set (purchase price, acquisition costs)
    loan_disbursement: Money = Decimal("0.00")  # the loan's payout (D234)
    sources: list[UUID] = Field(default_factory=list)
    # step 1: the same ids by block (the field names above), so a HouseholdMonth field can
    # name exactly the allocations behind it (principle 2)
    sources_by_block: dict[str, list[UUID]] = Field(default_factory=dict)

    @property
    def result(self) -> Decimal:
        """R = rent + other income + Umlagen in − Umlagen out − running − interest."""
        return (
            self.rent
            + self.other_income
            + self.umlagen_in
            - self.umlagen_out
            - self.running
            - self.interest
        )


class HouseholdMonth(Schema):
    """§4.2. The identities between the fields are checked here; how each block is summed is
    rules/health/month (step 1). `sources`: the allocation ids per field (principle 2), empty
    in a stored snapshot (§5.5)."""

    month: YearMonth
    private_income: Money
    private_spending: Money
    one_off_spending: Money
    regular_spending: Money
    rental_result: Money  # R
    rental_cash: Money  # C = R − principal
    income: Money  # E = private income + R
    spending: Money  # A = private spending
    saved: Money  # S = E − A
    principal: Money
    invested_property: Money  # D234, signed
    invested: Money
    free_cash: Money  # F = private income − regular spending + C
    savings_rate: Ratio | None = None  # S ÷ E, None when E ≤ 0
    sources: dict[str, list[UUID]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _identities(self) -> Self:
        checks = {
            "regular_spending": self.private_spending - self.one_off_spending,
            "rental_cash": self.rental_result - self.principal,
            "income": self.private_income + self.rental_result,
            "spending": self.private_spending,
            "saved": self.income - self.spending,
            "free_cash": self.private_income - self.regular_spending + self.rental_cash,
        }
        for name, want in checks.items():
            if getattr(self, name) != want:
                raise ValueError(f"{name} must be {want}")
        rate = ratio(self.saved, self.income)
        if self.savings_rate != rate:
            raise ValueError(f"savings_rate must be {rate}")
        return self


def ratio(numerator: Decimal, denominator: Decimal) -> Decimal | None:
    """A ratio to four places, half-up; None when the denominator is 0 or below (D235)."""
    if denominator <= 0:
        return None
    return (numerator / denominator).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


# --- Closed months and the window (D231) ------------------------------------------------


class ClosedReasonCode(StrEnum):
    ACCOUNT_NOT_COVERED = "account_not_covered"
    LINES_WAITING = "lines_waiting"
    TRANSFER_OPEN = "transfer_open"


class ClosedReason(Schema):
    code: ClosedReasonCode
    account_id: UUID | None = None  # account_not_covered
    count: int | None = Field(default=None, ge=1)  # lines_waiting, transfer_open

    @model_validator(mode="after")
    def _shape(self) -> Self:
        if (self.code is ClosedReasonCode.ACCOUNT_NOT_COVERED) != (self.account_id is not None):
            raise ValueError("an account is named by account_not_covered only")
        if (self.code is ClosedReasonCode.ACCOUNT_NOT_COVERED) == (self.count is not None):
            raise ValueError("a count belongs to lines_waiting and transfer_open")
        return self


class ClosedMonth(Schema):
    month: YearMonth
    closed: bool
    reasons: list[ClosedReason] = Field(default_factory=list)
    todos: list[HealthTodo] = Field(default_factory=list)

    @model_validator(mode="after")
    def _closed_without_reasons(self) -> Self:
        if self.closed == bool(self.reasons):
            raise ValueError("a month is closed exactly when it has no reason")
        if len(self.todos) != len(self.reasons):
            raise ValueError("one to-do per reason")
        return self


class AccountCoverage(Schema):
    """Input of `rules/health/window.closed` (step 1): one active bank account or credit card
    of purpose private or rental, as the service read its coverage (Q-O133)."""

    account_id: UUID
    label: str
    credit_card: bool = False  # names the card's upload in the to-do
    first_day: date | None = None  # its first imported day; None: nothing imported yet
    covered_to: date | None = None  # the last day its imports or fetches reach
    idle: bool = False  # a card idle by phase 5 D122 amended (6): covered
    own_opening: bool = False  # its opening on first_day is its first statement's own


class MonthFacts(Schema):
    """Input of `rules/health/window.closed` (step 1): what decides whether a month is
    closed (D231)."""

    month: YearMonth
    accounts: list[AccountCoverage] = Field(default_factory=list)
    lines_waiting: int = Field(default=0, ge=0)  # lines booked in the month in Zu prüfen
    transfers_open: int = Field(default=0, ge=0)  # transfer legs of the month still open


class Window(Schema):
    """The unbroken run of closed months ending at the newest, cut to 12 (D231)."""

    months: list[YearMonth] = Field(default_factory=list, max_length=12)
    enough: bool

    @model_validator(mode="after")
    def _run(self) -> Self:
        if not _consecutive(self.months):
            raise ValueError("the window's months are consecutive, oldest first")
        if self.enough != (len(self.months) >= 3):
            raise ValueError("enough = at least three months")
        return self

    @property
    def annualised(self) -> bool:
        return len(self.months) < 12


# --- Key figures (§5) ---------------------------------------------------------------------


class MonthRate(Schema):
    month: YearMonth
    rate: Ratio | None = None


class SavingsRate(Schema):
    """D235, §5.1. Every ratio None when income ≤ 0."""

    saved: Money
    income: Money
    one_off_spending: Money
    principal: Money  # „davon Tilgung“
    rate: Ratio | None = None
    rate_regular: Ratio | None = None  # „ohne Einmalausgaben“; None since phase 10 D308
    rate_without_principal: Ratio | None = None  # „ohne Tilgung“
    months: list[MonthRate] = Field(default_factory=list)  # each month's own S ÷ E
    # Phase 10 D308 (§7.12 (c), 25 Nov 2026): the one-offs are left out of the saving over the
    # window, as the Budget counts them: `saved` is Σ income − Σ regular spending, `rate` its
    # share of the income, `one_off_spending` shown beside it („Einmalig im Zeitraum“) and
    # `rate_regular` None (it is `rate`). A row stored before (health_snapshot, D242) has it
    # false and keeps its meaning: `saved` = Σ income − Σ spending, `rate_regular` without them.
    one_offs_left_out: bool = False

    @model_validator(mode="after")
    def _ratios(self) -> Self:
        want = (
            ratio(self.saved, self.income),
            None
            if self.one_offs_left_out
            else ratio(self.saved + self.one_off_spending, self.income),
            ratio(self.saved - self.principal, self.income),
        )
        got = (self.rate, self.rate_regular, self.rate_without_principal)
        if got != want:
            raise ValueError(f"the rates must be {want}")
        return self


class ReserveOrigin(StrEnum):
    DEFAULT = "default"  # a private current or savings account, or a card (D237)
    ADDED = "added"  # by the lever; a depot only so, „Zählt zur Reserve“ (phase 10 D304)
    REMOVED = "removed"  # by the lever: shown, not counted


class ReserveState(StrEnum):
    BELOW = "below"
    REACHED = "reached"


class ReserveNeedBasis(StrEnum):
    """What the reserve's monthly need is taken from (phase 10 D305)."""

    # Every regular spending, needs and wants (phase 9 D237): a row stored before D305.
    REGULAR = "regular"
    # Need-class spending only, the Budget's Notwendiges with the household's overrides.
    NEEDS = "needs"


class ReserveAccount(Schema):
    account_id: UUID
    kind: AccountKind
    balance: Money  # a card's debt negative
    as_of: date
    origin: ReserveOrigin

    @property
    def counted(self) -> bool:
        return self.origin is not ReserveOrigin.REMOVED


class ReserveBalance(Schema):
    """Input of `rules/health/figures.reserve` (step 1): one account's newest balance and
    its owner shares (phase 6's account_ownership, summing to 1; empty when none are
    recorded). `rental`: the account's purpose is rental, so it is no reserve account unless
    the lever adds it (D237)."""

    account_id: UUID
    label: str
    kind: AccountKind
    rental: bool = False
    balance: Money  # a card's debt negative
    as_of: date
    owners: dict[UUID, ExactShare] = Field(default_factory=dict)  # account_ownership as stored
    # A credit card idle by phase 5 D122 amended (6) (its last statement closed at 0, not used
    # since): its old statement is no gap, so no „Stand prüfen“ (Luis, 3 Dec 2026).
    idle: bool = False
    # The part of `balance` still „unterwegs“ to the account (phase 6 D292 (3): sent from
    # another own account after its newest statement), so a screen can show it apart as
    # Konten does (Luis, 3 Dec 2026). Never read by the rules.
    in_transit: Money = Decimal("0.00")


class Reserve(Schema):
    """D237, D238, §5.2. Compared in euros, never in rounded months."""

    accounts: list[ReserveAccount] = Field(default_factory=list)
    amount: Money
    # Mean need-class spending + max(0, −mean C), each mean to the cent (phase 10 D305; mean
    # regular spending in a row stored before it, `need_basis` regular).
    need: Money
    # Phase 10 D305: the need-class mean per code, the categories counted (they add up to the
    # need less the flat's shortfall); empty in a row stored before it.
    need_codes: dict[AllocationCategory, Money] = Field(default_factory=dict)
    need_basis: ReserveNeedBasis = ReserveNeedBasis.REGULAR
    need_basis_from: YearMonth | None = None  # „Seit <Monat>: Bedarf nur aus notwendigen …“
    months: ReserveMonths | None = None  # None when the need is 0
    target_months: TargetMonths
    target: Money  # target months × need
    gap: Money  # max(0, target − amount)
    state: ReserveState
    by_owner: dict[UUID, Money] = Field(default_factory=dict)
    todos: list[HealthTodo] = Field(default_factory=list)

    @model_validator(mode="after")
    def _figures(self) -> Self:
        counted = sum((a.balance for a in self.accounts if a.counted), Decimal("0.00"))
        if self.accounts and counted != self.amount:
            raise ValueError("the amount is the counted accounts' sum")
        target = (self.target_months * self.need).quantize(Decimal("0.01"), ROUND_HALF_UP)
        if self.target != target:
            raise ValueError(f"target must be {target}")
        if self.gap != max(Decimal("0.00"), self.target - self.amount):
            raise ValueError("gap = max(0, target − amount)")
        reached = self.amount >= self.target
        if (self.state is ReserveState.REACHED) != reached:
            raise ValueError("state compares the amount with the target in euros")
        if self.need == 0:
            if self.months is not None:
                raise ValueError("no months without a need")
        elif self.months != (self.amount / self.need).quantize(Decimal("0.1"), ROUND_HALF_UP):
            raise ValueError("months = amount ÷ need, one place")
        if self.by_owner and sum(self.by_owner.values()) != self.amount:
            raise ValueError("the owners' parts sum to the amount")
        return self


class EstimateSource(StrEnum):
    SCENARIO = "scenario"  # the default scenario's „Wert heute“
    PURCHASE_PRICE = "purchase_price"  # labelled „geschätzt“ all the same (D239 (1))
    # Before the handover: the price paid so far, „Anzahlung Kaufpreis“, no estimate (phase 6
    # D265).
    ADVANCE = "advance"


class PropertyLtv(Schema):
    property_id: UUID
    loan_balance: Money
    estimate: Money
    estimate_source: EstimateSource
    ltv: Ratio | None = None  # absent without a loan


class DebtFigure(StrEnum):
    LTV = "ltv"
    DEBT_RATIO = "debt_ratio"
    DEBT_SERVICE_RATIO = "debt_service_ratio"
    DEBT_TO_INCOME = "debt_to_income"


class DebtGap(Schema):
    """A debt figure whose denominator is 0 or below (§5.3)."""

    figure: DebtFigure
    reason: str


class Debt(Schema):
    """D239, §5.3. Annualised from n months when n < 12."""

    properties: list[PropertyLtv] = Field(default_factory=list)
    liabilities: Money  # positive: what is owed
    gross_assets: Money
    debt_ratio: Ratio | None = None  # Verschuldungsgrad
    interest: Money  # of the window
    principal: Money  # of the window
    debt_service_year: Money
    income_year: Money  # (Σ E + Σ interest) × 12 ÷ n
    debt_service_ratio: Ratio | None = None
    debt_to_income: Multiple | None = None
    months: int = Field(ge=1, le=12)
    gaps: list[DebtGap] = Field(default_factory=list)

    @property
    def annualised(self) -> bool:
        return self.months < 12


class RunTotals(Schema):
    """Input of `rules/health/figures.series` (step 1): one stored net worth run
    (valuation_snapshot rows of one net_worth_run_id) summed as phase 6 sums it."""

    net_worth_run_id: UUID
    month_end: date
    created_at: datetime
    total: Money
    by_class: dict[NetWorthClass, Money] = Field(default_factory=dict)
    by_owner: dict[UUID, Money] = Field(default_factory=dict)


class ScenarioValue(Schema):
    """Input of `rules/health/figures.estimate_on` (step 1, D241): one projection scenario
    row of a property with its „Wert heute“ (phase 4's value_today of its levers)."""

    scenario_id: UUID
    created_on: date  # the Berlin day the row was written
    recorded_at: datetime  # its timestamp: orders two rows of one day
    default: bool
    withdrawn: bool = False
    value_today: Money


class PropertyEstimate(Schema):
    """`rules/health/figures.estimate_on`: the property's estimate on a month-end and where
    it comes from (D239 (1), D241); `scenario_id` None for the purchase price."""

    value: Money
    source: EstimateSource
    scenario_id: UUID | None = None


class NetWorthPoint(Schema):
    """One month-end of the series (D241, §5.4). A month-end without a stored run is a gap:
    no run, no figures, and the to-do „Monatsabschluss festhalten“."""

    month_end: date
    net_worth_run_id: UUID | None = None
    total: Money | None = None
    by_class: dict[NetWorthClass, Money] = Field(default_factory=dict)
    by_owner: dict[UUID, Money] = Field(default_factory=dict)
    change: Money | None = None  # from the second point on
    saved: Money | None = None  # the month's S when the month is closed
    other: Money | None = None  # change − saved
    todo: HealthTodo | None = None

    @model_validator(mode="after")
    def _point(self) -> Self:
        if not is_month_end(self.month_end):
            raise ValueError("a point is a month's last day")
        if (self.net_worth_run_id is None) != (self.total is None):
            raise ValueError("a point has a total exactly when it has a run")
        if self.net_worth_run_id is None and self.todo is None:
            raise ValueError("a gap carries its to-do")
        if self.saved is not None and self.change is not None:
            if self.other != self.change - self.saved:
                raise ValueError("other = change − saved")
        elif self.other is not None:
            raise ValueError("other needs change and saved")
        return self


class NetWorthSince(Schema):
    """GET /health's `net_worth_since` (phase 10 §7.14, mockup 34 B2b: the net worth card's
    second chip „+19.400 € seit März“): the newest stored month-end's total less the first
    stored month-end's total. Read only, computed from `series` on read, never stored."""

    from_month_end: date
    to_month_end: date
    change: Money

    @model_validator(mode="after")
    def _order(self) -> Self:
        if not (is_month_end(self.from_month_end) and is_month_end(self.to_month_end)):
            raise ValueError("both ends are a month's last day")
        if self.from_month_end >= self.to_month_end:
            raise ValueError("from_month_end comes before to_month_end")
        return self


# --- Marks (D250, §5.6; data in rules/health/bands.yaml) --------------------------------


class MarkedFigure(StrEnum):
    """The figures a mark may be put on. The split's shares are not among them (D240)."""

    RESERVE = "reserve"
    SAVINGS_RATE = "savings_rate"
    LTV = "ltv"
    DEBT_SERVICE_RATIO = "debt_service_ratio"
    DEBT_RATIO = "debt_ratio"
    DEBT_TO_INCOME = "debt_to_income"


SHARE_FIGURES = frozenset({"share_bank", "share_depot", "share_crypto", "share_property"})


class Direction(StrEnum):
    LOWER = "lower"  # lower is better
    HIGHER = "higher"  # higher is better


DIRECTION = {
    MarkedFigure.RESERVE: Direction.HIGHER,
    MarkedFigure.SAVINGS_RATE: Direction.HIGHER,
    MarkedFigure.LTV: Direction.LOWER,
    MarkedFigure.DEBT_SERVICE_RATIO: Direction.LOWER,
    MarkedFigure.DEBT_RATIO: Direction.LOWER,
    MarkedFigure.DEBT_TO_INCOME: Direction.LOWER,
}


class LightColour(StrEnum):
    GREEN = "green"
    AMBER = "amber"
    RED = "red"


class LimitOrigin(StrEnum):
    SOURCE = "source"  # an original whose definition matches the figure was read
    OWN_LEVER = "own_lever"  # „eigene Grenze“: every limit as read on 16 Nov 2026


def _refuse_share(value: object) -> object:
    if isinstance(value, dict) and value.get("figure") in SHARE_FIGURES:
        raise ValueError(f"{BAND_ON_SHARE}: no limit on a share of the split (D240)")
    return value


class BandLimits(Schema):
    """A figure's limits as the household confirmed them (stored in the default scenario's
    `levers.bands`, D248). The reserve's green is its own target (D238), so it takes no green
    limit; its red is a share of the target. A side without a limit gives no colour."""

    figure: MarkedFigure
    green: LimitValue | None = None
    red: LimitValue | None = None

    @model_validator(mode="before")
    @classmethod
    def _no_share(cls, data: object) -> object:
        return _refuse_share(data)

    @model_validator(mode="after")
    def _order(self) -> Self:
        if self.figure is MarkedFigure.RESERVE:
            if self.green is not None:
                raise ValueError(f"{BAND_ORDER_INVALID}: the reserve's green is its target")
            if self.red is not None and not (0 < self.red <= 1):
                raise ValueError(f"{BAND_ORDER_INVALID}: the reserve's red is a share (0, 1]")
            return self
        if self.green is None or self.red is None:
            return self
        lower = DIRECTION[self.figure] is Direction.LOWER
        if (lower and self.green > self.red) or (not lower and self.green < self.red):
            raise ValueError(f"{BAND_ORDER_INVALID}: {self.figure} needs its limits in order")
        return self


class ProposedLimit(Schema):
    value: LimitValue
    origin: LimitOrigin
    citation: str | None = None  # only with origin source

    @model_validator(mode="after")
    def _citation(self) -> Self:
        if (self.origin is LimitOrigin.SOURCE) != (self.citation is not None):
            raise ValueError("a source limit names its citation, an own lever none")
        return self


class ReferencePoint(Schema):
    source: str
    says: str
    does_not_say: str


class BandProposal(Schema):
    """One figure of bands.yaml: direction, the proposed limits with their origins, the
    reference points and the sentence codes per colour (D250 (1))."""

    figure: MarkedFigure
    direction: Direction
    green: ProposedLimit | None = None
    red: ProposedLimit | None = None
    reference_points: list[ReferencePoint] = Field(default_factory=list)
    sentences: dict[LightColour, list[str]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if DIRECTION[self.figure] is not self.direction:
            raise ValueError(f"{self.figure} is {DIRECTION[self.figure]} is better")
        BandLimits(
            figure=self.figure,
            green=self.green.value if self.green else None,
            red=self.red.value if self.red else None,
        )
        return self


class Light(Schema):
    """One figure's mark: the colour (None: unmarked), the limits used with their origins, and
    the codes of its sentences (§5.6). Computed on read, never stored."""

    figure: MarkedFigure
    colour: LightColour | None = None
    green: LimitValue | None = None
    red: LimitValue | None = None
    origin: LimitOrigin | None = None  # of the limits used; None when no limit was confirmed
    sentences: list[str] = Field(default_factory=list)
    # The German text for the screen, rendered by code from bands.yaml (phase 9 step 3,
    # rules/health/bands.texts): the sentences of the codes above, or, for an unmarked figure
    # with a value, its intro sentence alone (13, 13b: "Eure Schulden machen 64,9 % …").
    texts: list[str] = Field(default_factory=list)


# --- Finanzielle Gesundheit: one word from three questions (phase 10 §7.6, 23 Nov 2026) -----


class VerdictWord(StrEnum):
    """The household's financial health in one word (rules/verdict)."""

    VERY_GOOD = "very_good"  # „Sehr gut“: all three questions good
    GOOD = "good"  # „Gut“: none strained, not all good
    STRAINED = "strained"  # „Angespannt“: at least one strained
    TOO_LITTLE_DATA = "too_little_data"  # „Noch zu wenig Daten“: a figure cannot be computed


class VerdictState(StrEnum):
    GOOD = "good"
    OK = "ok"
    STRAINED = "strained"
    MISSING = "missing"  # the figure cannot be computed yet


class VerdictOrigin(StrEnum):
    HOUSEHOLD = "household"  # the household's confirmed limit (levers.bands, D250)
    DEFAULT = "default"  # Hausbuch's standard limit (rules/verdict/verdict.yaml, bands.yaml)


class VerdictPart(Schema):
    """One of the three questions: its figure, its state against the limits used, and where
    each limit came from. The savings rate and the Schuldendienstquote are ratios (`value`,
    `good`, `strained`); the reserve is compared in euros (`amount` against `target`, good at
    or above it, strained below `strained_amount` = `strained` × target). Texts are German,
    figure-free, from verdict.yaml; the English is swapped in on read (services/read_texts)."""

    figure: MarkedFigure  # reserve, savings_rate or debt_service_ratio
    state: VerdictState
    value: Ratio | None = None  # the savings rate or the Schuldendienstquote
    amount: Money | None = None  # the reserve
    months: ReserveMonths | None = None
    target: Money | None = None  # the reserve target, its good limit
    # The reserve: what is still missing to the target, max(0, target − amount), so the card
    # reads „X € von Y €“ with „erreicht“ or „noch Z € bis zum Ziel“ (phase 10 §7.13 (d) 2)
    gap: Money | None = None
    target_months: TargetMonths | None = None
    good: LimitValue | None = None  # a ratio's good limit (None for the reserve: its target)
    strained: LimitValue | None = None  # a ratio's strained limit; the reserve's share
    strained_amount: Money | None = None  # the reserve's strained limit in euros
    good_origin: VerdictOrigin | None = None
    strained_origin: VerdictOrigin | None = None
    origin: VerdictOrigin | None = None  # household when either limit used is the household's
    no_loan: bool = False
    question: str
    headline: str
    why: str
    reference: str
    # Phase 10 §7.14 (mockup 33k frames 5, 6): the short calculation each question shows in
    # Übersicht's health panel, read only, from the same figures (never stored). The savings
    # rate: the window's monthly means of the income, the saving and the loan's principal, each
    # to whole euros, and the spending as income − saved + principal, so the panel's lines add
    # up (Einkommen − Ausgaben + Tilgung = Gespart); `one_off_mean` the one-offs left out of it
    # (D308). The reserve: `need`, its monthly need. The Schuldendienstquote: the yearly
    # interest and principal and the yearly income it is divided by.
    income_mean: Money | None = None
    spending_mean: Money | None = None
    principal_mean: Money | None = None
    saved_mean: Money | None = None
    one_off_mean: Money | None = None
    need: Money | None = None
    service_year: Money | None = None
    income_year: Money | None = None


class Verdict(Schema):
    """GET /health's `verdict`: computed on read from the same figures, never stored."""

    word: VerdictWord
    weakest: MarkedFigure | None = None  # the part `line` names
    line: str
    parts: list[VerdictPart] = Field(default_factory=list)
    todos: list[HealthTodo] = Field(default_factory=list)  # what is missing (too little data)
    # Phase 10 §7.14 (mockup 33k frames 2c, 7): below three closed months, the month at whose
    # start the first verdict can come, if every month from now on closes once it has ended;
    # None when the window is enough, nothing is known to count from, or that month has begun
    # (then only what keeps a month open stands in its way, `todos`). Read only.
    first_verdict: YearMonth | None = None


# --- Phase 10 §7.6 Haushalt (3): „Was diesen Monat anders ist“ --------------------------------


class DifferenceWords(StrEnum):
    MORE = "more"  # „<Betrag> mehr als üblich“
    LESS = "less"  # „<Betrag> weniger als üblich“


class NameSource(StrEnum):
    """payee_name.source (phase 10 §7.55 3, D660, migration 0074): who named a payee group, a
    member (`person`) or the AI's suggestion (`ai`, chip „KI-Name“ until confirmed)."""

    PERSON = "person"
    AI = "ai"


# D660: a payee's name, short (the AI suggests a brand name)
PayeeNameText = Annotated[str, Field(min_length=1, max_length=60)]


class GroupPayment(Schema):
    """One confirmed allocation of a private line behind a group's month, `amount` signed as
    the group's spending (money out positive, a refund negative), so a group's payments add
    up to its month. `name`, `name_source` (phase 10 §7.55 3, D660): its payee group's name,
    a member's or the AI's; None while the group has none (the screen shows `payee`)."""

    allocation_id: UUID
    transaction_id: UUID
    account_id: UUID
    account_label: str
    booked_on: date
    payee: str | None = None
    purpose: str = ""
    category: AllocationCategory
    amount: Money
    name: str | None = None
    name_source: NameSource | None = None


class GroupDifference(Schema):
    """A spending group whose month differs from its own mean over the closed months before
    it (phase 10 §7.6 Haushalt (3), build decision (a)); `difference` = `amount` − `mean`."""

    group: HouseholdGroup
    amount: Money
    mean: Money
    difference: Money
    words: DifferenceWords
    payments: list[GroupPayment] = Field(default_factory=list)

    @model_validator(mode="after")
    def _difference(self) -> Self:
        if self.difference != self.amount - self.mean:
            raise ValueError("difference = amount − mean")
        return self


class MonthDifferences(Schema):
    """The newest closed month (`month`) against the mean of the closed months before it
    (`baseline`, three to twelve, oldest first): at most three groups, the largest difference
    first; empty when none crosses both thresholds. Figures only: no colour, no advice."""

    month: YearMonth
    baseline: list[YearMonth]
    groups: list[GroupDifference] = Field(default_factory=list)


class CategoryDifference(Schema):
    """A spending code whose month differs from its own mean over the closed months before it
    (phase 10 §7.13 (b) 2, D314: „Supermarkt +84 €“); `difference` = `amount` − `mean`, both
    the code's regular spending (one-off codes, marked payments and refunds left out)."""

    category: AllocationCategory
    group: HouseholdGroup
    amount: Money
    mean: Money
    difference: Money
    words: DifferenceWords

    @model_validator(mode="after")
    def _difference(self) -> Self:
        if self.difference != self.amount - self.mean:
            raise ValueError("difference = amount − mean")
        return self


class CodeMonth(Schema):
    """One spending code of the chosen month's regular spending (MonthFigures.groups): its
    amount and its mean over `baseline`, the mean „Was diesen Monat anders ist“ uses (from the
    first earlier month with any spending of it); None below three earlier months."""

    category: AllocationCategory
    amount: Money
    mean: Money | None = None


class GroupMonth(Schema):
    """One spending group of the chosen month's regular spending: the sum of its codes, its
    mean over `baseline` (a month without it counting 0, to the cent half-up; None below
    three), and its codes, the largest first."""

    group: HouseholdGroup
    amount: Money
    mean: Money | None = None
    codes: list[CodeMonth] = Field(default_factory=list)
    # Mockup 33a v12 frames 1, 9, 13, 14, 15, 24, 27, read only: `difference` = amount − mean
    # (None without a mean); `named` = one of the group's codes is in the answer's
    # `categories`, so the group stands under „Anders als sonst“; `income_share` = amount ÷
    # the month's income (MonthFigures.income) to four places half-up, None when the income
    # is 0 or below. None in an answer built without them.
    difference: Money | None = None
    named: bool | None = None
    income_share: Ratio | None = None

    @model_validator(mode="after")
    def _sum(self) -> Self:
        if sum((c.amount for c in self.codes), Decimal("0.00")) != self.amount:
            raise ValueError("a group's amount is the sum of its codes")
        if self.difference is not None and (
            self.mean is None or self.difference != self.amount - self.mean
        ):
            raise ValueError("difference = amount − mean")
        return self


class IncomeSource(Schema):
    """One source of the chosen month's income (MonthFigures.income_sources, mockup 33a v12
    frame 10): a private income code (`category`), or with `category` None the rental
    account's result (HouseholdMonth.rental_result: rent less the flat's costs and interest,
    not the rent the tenants pay). `mean` over `baseline` (a month without it counting 0, to
    the cent half-up; None below three months), `difference` = amount − mean."""

    category: AllocationCategory | None = None
    amount: Money
    mean: Money | None = None
    difference: Money | None = None

    @model_validator(mode="after")
    def _difference(self) -> Self:
        if (self.mean is None) != (self.difference is None) or (
            self.mean is not None and self.difference != self.amount - self.mean
        ):
            raise ValueError("difference = amount − mean")
        return self


class WindowSaving(Schema):
    """Saving over `baseline` with and without its one-offs (MonthFigures.window_saving,
    mockup 33a v12 frame 21 „Sparquote Jun.–Okt.“), each a Σ over the months: `income`
    (HouseholdMonth.income), `one_off` (one_off_spending), `saved` = Σ HouseholdMonth.saved
    (one-offs counted), `saved_regular` = saved + one_off (one-offs left out); `rate` = saved
    ÷ income and `rate_regular` = saved_regular ÷ income, to four places half-up, None when
    the income is 0 or below (D235)."""

    months: list[YearMonth]
    income: Money
    one_off: Money
    saved: Money
    saved_regular: Money
    rate: Ratio | None = None
    rate_regular: Ratio | None = None

    @model_validator(mode="after")
    def _identities(self) -> Self:
        if self.saved_regular != self.saved + self.one_off:
            raise ValueError("saved_regular = saved + one_off")
        if self.rate != ratio(self.saved, self.income) or self.rate_regular != ratio(
            self.saved_regular, self.income
        ):
            raise ValueError("each rate is its saved ÷ income")
        return self


class OneOffMonth(Schema):
    """One one-off code in one month of the chosen month's calendar year (MonthFigures
    .one_offs): what the household month counts as one-off spending in it (a one-off code's
    spending, a payment marked one-off under its own code)."""

    month: YearMonth
    category: AllocationCategory
    amount: Money


# „≈ 8½ Monate eures Sparens“ (mockup 33a frame 3): a count of months to the nearest half.
HalfMonths = Annotated[
    Decimal,
    Field(ge=0, max_digits=7, decimal_places=1),
    _STRING_ONLY,
    _string_schema(1),
]


class MonthFigures(Schema):
    """The chosen month against its baseline (CategoryDifferences): `income` the household's
    (HouseholdMonth.income), `spending` its regular spending (HouseholdMonth.regular_spending:
    one-off codes and payments marked one-off left out, refunds lowering it), `one_off` the
    month's one-offs. Each mean over `baseline` to the cent half-up and each difference = the
    month − its mean, None below three earlier months. `groups`: the regular spending by
    group, the largest first; their amounts add up to `spending`."""

    income: Money
    income_mean: Money | None = None
    income_difference: Money | None = None
    spending: Money
    spending_mean: Money | None = None
    spending_difference: Money | None = None
    one_off: Money
    groups: list[GroupMonth] = Field(default_factory=list)
    # „Einmaliges <Jahr>“ (mockup 33a frames 3, 19): every one-off of the chosen month's
    # calendar year up to it, by month and code, the largest first; `one_off_year` their sum
    # (Σ HouseholdMonth.one_off_spending of those months). `saved_mean`: the household's mean
    # saved (HouseholdMonth.saved) over `baseline`, None below three months, so the card says
    # how many months of the usual saving the year's one-offs are.
    one_offs: list[OneOffMonth] = Field(default_factory=list)
    one_off_year: Money = Decimal("0.00")
    saved_mean: Money | None = None
    # one_off_year ÷ saved_mean to the nearest half month (half-up), None without a mean, with
    # a mean of 0 or less, or with no one-off this year.
    one_off_months: HalfMonths | None = None
    # Mockup 33a v12, read only: the month's income by source (IncomeSource, the largest
    # first, adding up to `income`), and saving over `baseline` with and without its one-offs
    # (WindowSaving, None below three months). None in an answer built without them.
    income_sources: list[IncomeSource] | None = None
    window_saving: WindowSaving | None = None

    @model_validator(mode="after")
    def _identities(self) -> Self:
        if sum((o.amount for o in self.one_offs), Decimal("0.00")) != self.one_off_year:
            raise ValueError("one_off_year is the sum of one_offs")
        if (
            self.income_sources is not None
            and sum((s.amount for s in self.income_sources), Decimal("0.00")) != self.income
        ):
            raise ValueError("the income sources add up to the income")
        for g in self.groups:
            if g.income_share is not None and g.income_share != ratio(g.amount, self.income):
                raise ValueError("a group's income share is its amount ÷ the income")
        for value, mean, difference in (
            (self.income, self.income_mean, self.income_difference),
            (self.spending, self.spending_mean, self.spending_difference),
        ):
            if (mean is None) != (difference is None):
                raise ValueError("a mean comes with its difference")
            if mean is not None and difference != value - mean:
                raise ValueError("difference = month − mean")
        return self


class CategoryDifferences(Schema):
    """GET /household/differences?month= (phase 10 §7.13 (b) 2, D314): the chosen month's
    spending codes against their mean over the closed months before it (`baseline`, the
    unbroken run ending before the month, three to twelve, oldest first). `final`: the month
    is closed (ended, nothing waiting); until then only codes already above their mean are
    named. `enough`: at least three months in `baseline`; below, `categories` is empty.
    Every named code, the largest difference first; figures only, no colour, no advice."""

    month: YearMonth
    final: bool
    enough: bool
    baseline: list[YearMonth]
    categories: list[CategoryDifference] = Field(default_factory=list)
    # Haushalt › Monat's cards „Einkommen“ and „Ausgaben“ (phase 10 §7.14, mockup 33a frames
    # 1, 6, 7, 9): read only, stored nowhere. None for a month before this answer had them.
    figures: MonthFigures | None = None


class CategoryPayment(GroupPayment):
    """One payment behind a code's month (GET /household/lines); `one_off`: a person marked
    it one-off, so it counts in the code's month but not in the comparison."""

    one_off: bool = False


class CategoryLines(Schema):
    """GET /household/lines?month=&category= (phase 10 §7.13 (b) 2, 3, D314): the confirmed
    private allocations counted under one spending code in the month (D234's recode applied,
    as month_cashflow counts them), oldest booking first, each signed as spending (a refund
    under the code negative). `total`: their sum, the code's figure in the month's spending
    by category; `regular`: the total less the payments marked one-off, the figure „Was
    diesen Monat anders ist“ compares. `group` None for a code that is no spending."""

    month: YearMonth
    category: AllocationCategory
    group: HouseholdGroup | None = None
    total: Money
    regular: Money
    payments: list[CategoryPayment] = Field(default_factory=list)

    @model_validator(mode="after")
    def _sums(self) -> Self:
        if self.total != sum((p.amount for p in self.payments), Decimal("0.00")):
            raise ValueError("total = Σ payments")
        regular = sum((p.amount for p in self.payments if not p.one_off), Decimal("0.00"))
        if self.regular != regular:
            raise ValueError("regular = Σ payments not marked one-off")
        return self


class MonthLines(Schema):
    """GET /household/month-lines?month= (phase 10 §7.21 (d), D347): per spending code with a
    payment in the month, GET /household/lines' answer for it, in the codes' order; a code not
    listed has no payment (its /household/lines answer: none, total and regular 0)."""

    month: YearMonth
    lines: list[CategoryLines] = Field(default_factory=list)


# --- GET /health, the stored month, the closing check -----------------------------------


class Health(Schema):
    """GET /health (§13): the window, the figures, the marks, the proposals not yet
    confirmed, and the to-dos."""

    as_of: date
    window: Window
    newest: HouseholdMonth | None = None
    savings_rate: SavingsRate | None = None
    reserve: Reserve | None = None
    debt: Debt | None = None
    split: dict[NetWorthClass, Share] = Field(default_factory=dict)
    free_cash: Money | None = None
    series: list[NetWorthPoint] = Field(default_factory=list)
    marks: dict[MarkedFigure, Light] = Field(default_factory=dict)
    proposals: list[BandProposal] = Field(default_factory=list)  # not yet confirmed
    todos: list[HealthTodo] = Field(default_factory=list)
    # Phase 10 §7.3 (2): the last ended month's household month, as GET /health/months returns
    # it for that month, so Übersicht's cash flow tile reads its savings rate from this answer
    # instead of a second read of the months; None before the first ended month.
    last_ended: HouseholdMonth | None = None
    # Phase 10 §7.6 (23 Nov 2026): the one-word verdict „Finanzielle Gesundheit“ from the
    # savings rate, the reserve and the Schuldendienstquote (rules/verdict); None only in a
    # Health built without it.
    verdict: Verdict | None = None
    # Phase 10 §7.6 Haushalt (3): the newest closed month's spending groups that differ most
    # from their mean over the closed months before it; None below three such months.
    differences: MonthDifferences | None = None
    # Phase 10 D308: the first month of the newest unbroken run of stored months whose key
    # figures leave the one-offs out of the savings rate, for „Seit <Monat>: Einmaliges nicht
    # im Schnitt“; None while the newest stored month does not (the months stored before keep
    # their figures, D242).
    one_offs_left_out_since: YearMonth | None = None
    # Phase 10 §7.13 follow-up (Luis's test of 28 Nov 2026): the first month Haushalt › Monat
    # offers, the later of Jan 2026 (the household's bank history) and the month of the
    # earliest private line with a confirmed allocation; None while there is none. Read only,
    # stored nowhere.
    first_month: YearMonth | None = None
    # Phase 10 §7.14 (mockup 34 B2b): the change of the net worth from the first stored
    # month-end to the newest, for the card's chip „seit <Monat>“; None below three stored
    # month-ends (with two it would repeat the last month-end's `change`). Read only, never
    # stored (health_snapshot stores HealthSnapshotFigures, not this answer).
    net_worth_since: NetWorthSince | None = None


class HealthSnapshotFigures(Schema):
    """`health_snapshot.figures` (§5.5): the month without sources, the window's savings rate
    and basis as of that month, the reserve, the debt figures and the split from the run, and
    the free cash. No mark (§5.6)."""

    month: HouseholdMonth
    window: Window
    savings_rate: SavingsRate | None = None
    reserve: Reserve | None = None
    debt: Debt | None = None
    split: dict[NetWorthClass, Share] = Field(default_factory=dict)
    free_cash: Money | None = None

    @model_validator(mode="after")
    def _no_sources(self) -> Self:
        if self.month.sources:
            raise ValueError("a stored month carries no sources (§5.5)")
        return self


class HealthSnapshot(Schema):
    """health_snapshot row (immutable, D242). `rule_version` is the hash of rules/health/ and
    rules/plan/; created_by None for the daily task."""

    id: UUID
    workspace_id: UUID
    month_end: date
    net_worth_run_id: UUID
    figures: HealthSnapshotFigures
    rule_version: str = Field(min_length=1)
    created_by: UUID | None = None
    created_at: datetime

    @model_validator(mode="after")
    def _month_end(self) -> Self:
        if not is_month_end(self.month_end):
            raise ValueError("month_end is a month's last day")
        if self.figures.month.month != month_of(self.month_end):
            raise ValueError("the figures are of the snapshot's month")
        return self


class HealthCheckRow(Schema):
    """One figure of one month: stored in the snapshot against recomputed from the stored
    rows today (D259 amended 17 Nov 2026). Values as decimal strings; None: not computed."""

    month: YearMonth
    figure: str
    stored: str | None = None
    recomputed: str | None = None
    equal: bool


class HealthCheckInput(Schema):
    """One input of a month against its own source: a month-end run's account and position
    lines as phase 6 already checks them (a statement balance, a depot report, an exchange's
    typed balance, a wallet's chain balance)."""

    month: YearMonth
    net_worth_run_id: UUID | None = None
    account_id: UUID | None = None
    agrees: bool
    reason: str | None = None  # why not, in plain words


class HealthCheckOneOff(Schema):
    """One payment of a checked month whose one-off reading differs from the reading when the
    month was stored (phase 10 §7.18 (f) 1, D334): `stored` one-off then, `now` one-off now,
    `step` the step of rules/health/one_offs that decides it now. So a difference in the
    month's figures that a later series, judgement or answer explains can be told from a
    defect. Ids only, never a payee or an amount."""

    month: YearMonth
    allocation_id: UUID
    stored: bool
    now: bool
    step: str


class HealthCheckResult(Schema):
    """`hausbuch health-check` (D259 amended 17 Nov 2026: no spreadsheet): for consecutive
    closed months, each stored figure equals the one recomputed from the stored rows, and each
    input agrees with its own source. The repo records only the date, the months and whether
    it matched, never a household figure."""

    months: list[YearMonth] = Field(min_length=1)
    rows: list[HealthCheckRow] = Field(default_factory=list)
    inputs: list[HealthCheckInput] = Field(default_factory=list)
    match: bool
    # Phase 10 D334: the payments whose one-off reading changed since each month was stored
    # (they explain a difference, they decide nothing: `match` is the rows' and inputs').
    one_offs: list[HealthCheckOneOff] = Field(default_factory=list)

    @model_validator(mode="after")
    def _match(self) -> Self:
        if not _consecutive(self.months):
            raise ValueError("the months are consecutive")
        everything = all(r.equal for r in self.rows) and all(i.agrees for i in self.inputs)
        if self.match != everything:
            raise ValueError("match = every row equal and every input agreeing")
        return self


# --- Step 1's endpoints (§13): appended by the service side, the shapes above unchanged ----


class MoneyMove(Schema):
    """Where money of the month went or came from (HealthMonthView.invested_to,
    .withdrawn_from; mockup 33a v12 frames 19, 20): one own account (`account_id` with its
    label and kind) or one Geldanlage code booked without an own account on the other side
    (`category`), never both. `amount` is positive in the direction its list names, a payout
    back on a code negative."""

    account_id: UUID | None = None
    account_label: str | None = None
    account_kind: AccountKind | None = None
    category: AllocationCategory | None = None
    amount: Money

    @model_validator(mode="after")
    def _one(self) -> Self:
        if (self.account_id is None) == (self.category is None):
            raise ValueError("a move names an account or a code, not both")
        if (self.account_id is None) != (self.account_label is None):
            raise ValueError("an account comes with its label")
        return self


class LateBooking(Schema):
    """One allocation the month counts that was confirmed after its newest snapshot was
    stored (HealthMonthView.late_bookings, mockup 33a v12 frame 23 „Nachträglich gebucht“):
    the bank line's booking date and payee, the code and the amount as booked (spending
    negative), and when it was confirmed."""

    allocation_id: UUID
    transaction_id: UUID
    booked_on: date
    confirmed_at: datetime
    payee: str | None = None
    category: AllocationCategory
    amount: Money
    # Phase 10 §7.55 3, D660: saved payee name for display only; None falls back to `payee`.
    name: str | None = None
    name_source: NameSource | None = None


InvestBudgetAssetClass = Literal["depot", "crypto", "other"]

# Mirror schemas/plan.py BufferPercent (0..50, 1 decimal place) without importing plan.py.
InvestBufferPercent = Annotated[
    Decimal,
    Field(ge=0, le=50, max_digits=3, decimal_places=1),
    _STRING_ONLY,
    _string_schema(1),
]


class InvestBudgetStatus(StrEnum):
    """Readiness of running-month „Frei zum Anlegen“ from the prior calendar month."""

    READY = "ready"
    CARD_SETTLED = "card_settled"
    PRELIMINARY = "preliminary"


class CardSettlement(Schema):
    """Detected credit-card payoff settling an uncovered card's prior month before PDF import."""

    account_id: UUID
    account_label: str
    booked_on: date
    payment_amount: NonNegativeMoney
    added_spending: NonNegativeMoney
    already_in_spending: bool
    upload_href: str


class InvestBudgetMove(Schema):
    """One real investment made in the running month."""

    account_id: UUID | None = None
    category: AllocationCategory | None = None
    label: str
    booked_on: date
    asset_class: InvestBudgetAssetClass
    amount: NonNegativeMoney

    @model_validator(mode="after")
    def _one_target(self) -> Self:
        if (self.account_id is None) == (self.category is None):
            raise ValueError("an investment move names an account or a category, not both")
        return self


class AccountSplitTier(StrEnum):
    """Tier in the proportional per-account investment split ("Woher nehmen")."""

    PRIMARY = "primary"
    RESERVE = "reserve"


# Share of the allocated investment amount in percent (0..100), one decimal place.
SplitPercent = Annotated[
    Decimal, Field(ge=0, le=100, max_digits=5, decimal_places=1), _STRING_ONLY, _string_schema(1)
]


class AccountSplitRow(Schema):
    """One participating household account row in the proportional investment split."""

    account_id: UUID
    label: str
    kind: AccountKind
    tier: AccountSplitTier
    balance: Money
    min_buffer: NonNegativeMoney
    available: NonNegativeMoney
    pull: NonNegativeMoney
    after_balance: Money
    share_percent: SplitPercent
    at_or_below_buffer: bool
    as_of: date
    days_old: int = Field(ge=0)
    stale: bool
    sync_href: str


class AccountInvestmentSplit(Schema):
    """Server-computed proportional per-account investment split ("Woher nehmen")."""

    as_of: date
    budget_remaining: NonNegativeMoney
    reserve_slice_target: NonNegativeMoney
    reserve_slice_months: int | None = Field(default=None, ge=1)
    reserve_direct_invested: NonNegativeMoney
    budget_over: NonNegativeMoney
    reserve_slice_invested: NonNegativeMoney
    reserve_slice_remaining: NonNegativeMoney
    combined_target: NonNegativeMoney
    combined_invested: NonNegativeMoney
    combined_remaining: NonNegativeMoney
    custom_total: NonNegativeMoney | None = None
    target_amount: NonNegativeMoney
    allocated_total: NonNegativeMoney
    shortfall: NonNegativeMoney
    reserve_target: NonNegativeMoney
    reserve_card_balance: Money = Decimal("0.00")
    reserve_total_before: Money
    reserve_total_after: Money
    reserve_headroom: NonNegativeMoney
    tier1_pull_total: NonNegativeMoney
    tier2_pull_total: NonNegativeMoney
    accounts: list[AccountSplitRow] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_invariants(self) -> Self:
        zero = Decimal("0.00")
        primary_pull = zero
        reserve_pull = zero
        total_balance = zero
        for row in self.accounts:
            if row.available != max(zero, row.balance - row.min_buffer):
                raise ValueError("available = max(0, balance - min_buffer)")
            if row.pull > row.available:
                raise ValueError("pull must not exceed available above min_buffer")
            if row.after_balance != row.balance - row.pull:
                raise ValueError("after_balance = balance - pull")
            if row.at_or_below_buffer != (row.balance <= row.min_buffer):
                raise ValueError("at_or_below_buffer matches balance <= min_buffer")
            total_balance += row.balance
            if row.tier is AccountSplitTier.PRIMARY:
                primary_pull += row.pull
            else:
                reserve_pull += row.pull
        if primary_pull != self.tier1_pull_total:
            raise ValueError("primary pulls sum to tier1_pull_total")
        if reserve_pull != self.tier2_pull_total:
            raise ValueError("reserve pulls sum to tier2_pull_total")
        if self.allocated_total != self.tier1_pull_total + self.tier2_pull_total:
            raise ValueError("allocated_total = tier1_pull_total + tier2_pull_total")
        if self.allocated_total + self.shortfall != self.target_amount:
            raise ValueError("allocated_total + shortfall = target_amount")
        expected_target = (
            self.custom_total if self.custom_total is not None else self.combined_remaining
        )
        if self.target_amount != expected_target:
            raise ValueError("target_amount matches custom_total or combined_remaining")
        expected_slice_invested = min(
            self.reserve_slice_target, self.reserve_direct_invested + self.budget_over
        )
        if self.reserve_slice_invested != expected_slice_invested:
            raise ValueError(
                "reserve_slice_invested = min(reserve_slice_target, direct + budget_over)"
            )
        if self.reserve_slice_remaining != max(
            zero, self.reserve_slice_target - self.reserve_slice_invested
        ):
            raise ValueError(
                "reserve_slice_remaining = max(0, reserve_slice_target - reserve_slice_invested)"
            )
        if self.combined_remaining != self.budget_remaining + self.reserve_slice_remaining:
            raise ValueError("combined_remaining = budget_remaining + reserve_slice_remaining")
        if self.reserve_total_before != total_balance + self.reserve_card_balance:
            raise ValueError(
                "reserve_total_before equals sum of account balances plus reserve_card_balance"
            )
        if self.reserve_total_after != self.reserve_total_before - self.allocated_total:
            raise ValueError("reserve_total_after = reserve_total_before - allocated_total")
        if self.reserve_headroom != max(zero, self.reserve_total_before - self.reserve_target):
            raise ValueError("reserve_headroom = max(0, reserve_total_before - reserve_target)")
        if self.allocated_total > self.reserve_headroom:
            raise ValueError("allocated_total must not exceed reserve_headroom")
        return self


class InvestBudget(Schema):
    """Running-month „Frei zum Anlegen“ derived from the prior month's salary surplus and real
    investments made in the running month (rules/budget/invest_budget.py)."""

    basis_month: YearMonth
    status: InvestBudgetStatus
    salaries: Money
    private_spending: Money
    spending_other: Money
    card_settlements: list[CardSettlement] = Field(default_factory=list)
    rental_shortfall: NonNegativeMoney
    surplus: Money
    buffer_percent: InvestBufferPercent
    buffer_amount: NonNegativeMoney
    investable: NonNegativeMoney
    invested_depot: NonNegativeMoney
    invested_crypto: NonNegativeMoney
    invested_other: NonNegativeMoney
    invested_total: NonNegativeMoney
    invested_items: list[InvestBudgetMove] = Field(default_factory=list)
    remaining: NonNegativeMoney
    over_budget: NonNegativeMoney
    missing_todos: list[HealthTodo] = Field(default_factory=list)
    account_split: AccountInvestmentSplit | None = None

    @model_validator(mode="after")
    def _balances(self) -> Self:
        added = sum((s.added_spending for s in self.card_settlements), Decimal("0.00"))
        if self.spending_other != self.private_spending:
            raise ValueError("spending_other = private_spending")
        if self.surplus != self.salaries - self.spending_other - added - self.rental_shortfall:
            raise ValueError(
                "surplus = salaries − spending_other − added_spending − rental_shortfall"
            )
        if self.investable != max(Decimal("0.00"), self.surplus - self.buffer_amount):
            raise ValueError("investable = max(0, surplus − buffer_amount)")
        if self.invested_total != self.invested_depot + self.invested_crypto + self.invested_other:
            raise ValueError("invested_total = invested_depot + invested_crypto + invested_other")
        if sum((m.amount for m in self.invested_items), Decimal("0.00")) != self.invested_total:
            raise ValueError("invested_items sum to invested_total")
        if self.remaining != max(Decimal("0.00"), self.investable - self.invested_total):
            raise ValueError("remaining = max(0, investable − invested_total)")
        if self.over_budget != max(Decimal("0.00"), self.invested_total - self.investable):
            raise ValueError("over_budget = max(0, invested_total − investable)")
        return self


class HealthMonthView(Schema):
    """GET /health/months: one calendar month on read (D232, D242). `household` with its
    sources; `closed` with its reasons and to-dos. `snapshot_id` names the newest stored row
    of the month; `stored` is that row's month (without sources) only when it differs from
    the month on read, the screen's „seit dem Abschluss geändert“ with both values. `todo`
    (code month_end_missing), for a month that has ended and is closed but has no snapshot:
    the first gap of its month-end read again (a missing or stale price, a balance not
    reconciled to the day) with the net worth's own button, while that month-end is
    incomplete; else „Monatsabschluss festhalten“ while no run holds the month-end and the
    daily task would store the month the next morning."""

    month: YearMonth
    household: HouseholdMonth
    closed: ClosedMonth
    snapshot_id: UUID | None = None
    stored: HouseholdMonth | None = None
    todo: HealthTodo | None = None
    # Haushalt › Monat's „Frei zum Anlegen“ (phase 10 §7.14, mockup 33a frames 2, 4, 5, 17,
    # 18): read only, stored nowhere. `free` = the usual month's free cash less the month's
    # one-offs (free_cash − one_off_spending, the cash left after spending and the loan's
    # repayment); `invested` = what the private accounts moved to own savings, depot or
    # exchange accounts in the month (the private cashflow's `saved`); `still_free` = free −
    # invested; `plan` = the monthly amount of the goal path the household adopted
    # („Sparrate laut Plan“, the figure GET /household-goal/tracking follows), None without
    # one; `plan_difference` = free_cash − plan: the plan is compared with the usual month, so
    # one car does not mark a month as failed.
    free: Money | None = None
    invested: Money | None = None
    still_free: Money | None = None
    plan: Money | None = None
    plan_difference: Money | None = None
    # Mockup 33a v12, read only, None in an answer built without them. `invested_to`: where
    # `invested` went, by own account (the saving links' in-legs booked in the month) and by
    # Geldanlage code (booked without an own account), the largest first; they add up to
    # `invested`. `withdrawn_from`: what links moved from a savings, depot or exchange account
    # to a current account in the month, by that account („Woher das Geld kam“: a fact of the
    # month, not an attribution of a gap). `late_bookings`: while `stored` differs, the
    # allocations the month counts that were confirmed after its snapshot was stored, oldest
    # booking first (a booking taken out of the month since is not named); else None.
    invested_to: list[MoneyMove] | None = None
    withdrawn_from: list[MoneyMove] | None = None
    late_bookings: list[LateBooking] | None = None
    invest_budget: InvestBudget | None = None

    @model_validator(mode="after")
    def _same_month(self) -> Self:
        if self.invested_to is not None and (
            self.invested is None
            or sum((m.amount for m in self.invested_to), Decimal("0.00")) != self.invested
        ):
            raise ValueError("invested_to adds up to invested")
        if self.late_bookings is not None and self.stored is None:
            raise ValueError("late bookings only for a month whose stored figures differ")
        if self.household.month != self.month or self.closed.month != self.month:
            raise ValueError("the view's parts are of its month")
        if self.stored is not None and self.snapshot_id is None:
            raise ValueError("a stored month names its snapshot")
        h = self.household
        if self.free is not None and self.free != h.free_cash - h.one_off_spending:
            raise ValueError("free = free_cash − one_off_spending")
        if self.still_free is not None and (
            self.free is None
            or self.invested is None
            or self.still_free != self.free - self.invested
        ):
            raise ValueError("still_free = free − invested")
        if (self.plan is None) != (self.plan_difference is None):
            raise ValueError("a plan comes with its difference")
        if self.plan is not None and self.plan_difference != h.free_cash - self.plan:
            raise ValueError("plan_difference = free_cash − plan")
        return self


class HealthSnapshotRequest(Schema):
    """POST /health/snapshots („Kennzahlen festhalten“)."""

    month: YearMonth


class HealthSnapshotOutcome(StrEnum):
    STORED = "stored"  # a new row
    UNCHANGED = "unchanged"  # the newest row of the month holds the same figures already


class HealthSnapshotResult(Schema):
    outcome: HealthSnapshotOutcome
    snapshot: HealthSnapshot
