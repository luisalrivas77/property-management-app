"""`GET /household-events`, `POST /household-events/alone` and the events on Durchspielen's
preview (docs/phases/phase-10.md §7.25 (g), D368): the planned events with their figures and
preparation, the money above the reserve invested over months, and the plan's months inside an
event for Monat. Read-only; every figure computed by the server (D269)."""

from decimal import Decimal
from enum import StrEnum
from uuid import UUID

from pydantic import Field

from .common import Money, NonNegativeMoney, Schema
from .health import YearMonth
from .plan import PlanClass, PlannedEvent, SplitPercent


class NetSource(StrEnum):
    """Where a person's net pay comes from (D366)."""

    PAYSLIP = "payslip"  # the newest month of the current payslips
    WAGE_CERTIFICATE = "wage_certificate"  # the newest wage certificate ÷ its months


class EventPerson(Schema):
    """An owner with the net pay the app knows (D366); None: none known, the form asks."""

    owner_id: UUID
    name: str
    net_monthly: NonNegativeMoney | None = None
    net_source: NetSource | None = None
    net_month: YearMonth | None = None  # the payslip's month, or the certificate's last
    # Basiselterngeld for that net pay in the running year (§2 BEEG), None without a net pay
    elterngeld: NonNegativeMoney | None = None


class MonthAmount(Schema):
    month: YearMonth
    amount: Money


class EventPreparation(Schema):
    """One prepared event's preparation, (c) 1–4 of §7.25 (D364)."""

    start: YearMonth  # its first month with a gap
    need: NonNegativeMoney
    saves: list[MonthAmount] = Field(default_factory=list)  # 1: the months with a set-aside
    saved: NonNegativeMoney  # 1 in all
    monthly: NonNegativeMoney | None = None  # 1's largest month, None without one
    from_above: NonNegativeMoney  # 2
    from_reserve: NonNegativeMoney  # 3, an upper bound
    missing: NonNegativeMoney  # 4


class EventProposals(Schema):
    """The app's proposals for a leave (D366), each None when the app cannot propose it."""

    lost_net: NonNegativeMoney | None = None
    elterngeld: NonNegativeMoney | None = None
    kindergeld: NonNegativeMoney | None = None


class EventRow(Schema):
    index: int  # its place in the lever `events`
    event: PlannedEvent
    owner_name: str | None = None
    # a month's effect while it runs (a leave: −its largest gap; a pay change; a cost: −amount)
    monthly: Money | None = None
    once: Money | None = None  # a purchase: −amount
    months: int | None = None  # a leave's months
    last_month: YearMonth | None = None  # a leave's last month
    preparation: EventPreparation | None = None
    proposals: EventProposals | None = None


class LegacyKind(StrEnum):
    """A stored lever listed among the events (§7.25 (a)), walked as before."""

    INCOME_CHANGE = "income_change"
    ONE_OFF = "one_off"
    SPENDING_CHANGE = "spending_change"


class LegacyRow(Schema):
    kind: LegacyKind
    index: int  # its place in its own lever list
    parental_leave: bool = False  # an income change noted `parental_leave`
    label: str | None = None
    from_month: YearMonth
    to_month: YearMonth | None = None
    monthly: Money | None = None  # an income change's monthly net, a spending change's amount
    amount: Money | None = None  # a one-off's amount (signed)


class AboveTarget(Schema):
    """The money above the reserve target invested over months (§7.25 (b), D363)."""

    reserve: Money  # the reserve at the newest closed month-end, as the walk starts
    target: Money
    amount: NonNegativeMoney  # above the target then
    set_aside: NonNegativeMoney  # (c) 2, for the events
    to_invest: NonNegativeMoney
    months: int
    per_month: NonNegativeMoney  # to the cent; the last part may differ by a cent
    first_month: YearMonth | None = None
    last_month: YearMonth | None = None
    by_class: dict[PlanClass, NonNegativeMoney] = Field(default_factory=dict)
    shares: dict[PlanClass, SplitPercent] = Field(default_factory=dict)  # percent of the split


class MonthRowKey(StrEnum):
    INCOME_REST = "income_rest"  # the household's income without the leave's net pay
    ELTERNGELD = "elterngeld"
    KINDERGELD = "kindergeld"
    PLAN = "plan"  # a savings plan's kind
    SET_ASIDE = "set_aside"  # set aside for an event
    REST = "rest"  # the rest, into the reserve or above it invested


class MonthRow(Schema):
    key: MonthRowKey
    amount: Money
    asset_class: PlanClass | None = None  # `plan`
    event_index: int | None = None  # `set_aside`
    label: str | None = None  # `set_aside`: the event's name


class EventMonth(Schema):
    """A month inside a prepared event as the plan has it (Monat, 33d frame 15)."""

    month: YearMonth
    event_index: int
    income: list[MonthRow] = Field(default_factory=list)
    income_total: Money
    from_aside: NonNegativeMoney  # what the set-aside pays into the month for this event
    aside_left: NonNegativeMoney  # what it still holds for the event after the month
    emergency: bool = False  # the month falls short even so (D339)
    saving: list[MonthRow] = Field(default_factory=list)
    saving_total: Money  # the month's „Anlegbar“
    invested_part: NonNegativeMoney | None = None  # the money above the reserve, this month
    part_number: int | None = None
    parts: int | None = None


class HouseholdEvents(Schema):
    newest_closed: YearMonth | None = None
    events: list[EventRow] = Field(default_factory=list)
    legacy: list[LegacyRow] = Field(default_factory=list)
    people: list[EventPerson] = Field(default_factory=list)
    above: AboveTarget | None = None
    # the reserve today less what (c) 2 sets aside at once; None without a reserve
    reserve_without_set_aside: Money | None = None
    set_aside_now: NonNegativeMoney = Decimal("0.00")
    months: list[EventMonth] = Field(default_factory=list)
    saving_now: Money | None = None  # the first walked month's „Anlegbar“
    saving_after: MonthAmount | None = None  # after every event has started
    kindergeld: NonNegativeMoney | None = None  # §66 EStG, the running year's
    sources: list[str] = Field(default_factory=list)  # the statutes' URLs


class EventAloneBody(Schema):
    event: PlannedEvent


class EventAlone(Schema):
    """„Dieses Ereignis allein“ (§7.25 (g) 2)."""

    month: YearMonth | None = None  # the goal reached with this event alone
    without: YearMonth | None = None  # the goal reached without any event
    months_later: int | None = None  # signed: + later, − earlier; None if either is None
    row: EventRow


class InvestMonthsBody(Schema):
    months: int = Field(ge=1, le=36)
