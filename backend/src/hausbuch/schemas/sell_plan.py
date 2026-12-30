"""The „Verkaufsplan“ on Anlagen › Krypto with a goal price per purchase (docs/phases/phase-10.md
§7.26 (a), D369–D371; mockup 33i frames 9, 9b, 9c).

Every figure is computed on read by `rules.sell_plan` from the adopted plan the goal tracks
(`HouseholdGoal.tracked`, D356) and the open lots of `rules.lots` with the day's price
(principle 1); nothing is typed or stored. Each purchase carries its lot id and account
(principle 2). Without a tracked plan of a net-worth goal no purchase has a goal price
(`goal` None, `no_goal` says why) and the plan shows only what is tax-free.
"""

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated
from uuid import UUID

from pydantic import Field

from .common import _STRING_ONLY, Money, NonNegativeMoney, Schema, _string_schema
from .goal import GoalReturn
from .health import YearMonth
from .holdings import CoinAverage
from .household import NonNegativeQuantity, PriceEur, Quantity

# „ab … €“: a purchase's goal price, rounded up to the cent (8 places below 1 €), 0 allowed.
GoalPrice = Annotated[
    Decimal, Field(ge=0, max_digits=28, decimal_places=8), _STRING_ONLY, _string_schema(8)
]


class SellState(StrEnum):
    """One purchase's state (§7.26 (a) 5)."""

    READY = "ready"  # „bereit“: tax-free and the price at or above the goal price
    PRICE_LOW = "price_low"  # „Kurs zu tief“: tax-free, the price below the goal price
    NOT_TAX_FREE = "not_tax_free"  # „noch nicht steuerfrei“, whatever the price
    TAX_FREE = "tax_free"  # „steuerfrei“ without a goal price (no tracked plan)
    NO_COST = "no_cost"  # no purchase price: no goal price
    NO_PRICE = "no_price"  # the coin has no price today


class SellNoGoal(StrEnum):
    """Why no purchase has a goal price (§7.26 (a) 1)."""

    NO_GOAL = "no_goal"  # no goal set
    NOT_TRACKED = "not_tracked"  # no plan adopted, the plan moved, or another route followed
    RESERVE_GOAL = "reserve_goal"  # the goal counts the reserve, not crypto
    NO_WALK = "no_walk"  # the plan's walk has no value at the due month
    # §7.29 (a), D390 (Luis, 7 Dec 2026): the plan reaches the target with no lead (on it or
    # behind), so it needs all of crypto: no goal price, nothing ready, no reminder
    NO_LEAD = "no_lead"


class SellDayKind(StrEnum):
    """The kind of cross-coin day group in `SellPlan.days`."""

    TAX_FREE_TODAY = "tax_free_today"  # already tax-free today (known origin)
    DATE = "date"  # turns tax-free on `day` (known origin)
    UNKNOWN_ORIGIN = "unknown_origin"  # open origin: no reliable tax-free date


class SellPlanLot(Schema):
    lot_id: UUID
    account_id: UUID
    account_ids: list[UUID] = Field(default_factory=list)
    lot_count: int = Field(default=1, ge=1)
    acquired_on: date
    tax_free: bool
    tax_free_from: date
    unknown_origin: bool = False
    units: Quantity  # the open units
    cost_eur: Money | None = None  # the open part's cost; None: no purchase price
    value_eur: Money | None = None  # None: the coin has no price
    need_eur: Money | None = None  # „Ziel braucht von diesem Kauf“
    goal_price: GoalPrice | None = None  # „ab … €“
    state: SellState


class SellPlanDayItem(Schema):
    """One consolidated coin entry inside a cross-coin day group (`SellPlan.days`)."""

    coin_id: UUID
    symbol: str | None = None
    name: str = ""
    price_eur: PriceEur | None = None
    lot_id: UUID
    account_id: UUID
    account_ids: list[UUID] = Field(default_factory=list)
    lot_count: int = Field(default=1, ge=1)
    acquired_on: date
    tax_free: bool
    tax_free_from: date
    unknown_origin: bool = False
    units: Quantity
    cost_eur: Money | None = None
    value_eur: Money | None = None
    need_eur: Money | None = None
    goal_price: GoalPrice | None = None
    state: SellState


class SellPlanDay(Schema):
    """One cross-coin day group of sellable purchases."""

    kind: SellDayKind
    day: date | None = None  # exact `tax_free_from` for kind=DATE; None otherwise
    tax_free_today: bool = False
    total_eur: NonNegativeMoney
    ready_eur: NonNegativeMoney
    coin_count: int = Field(ge=1)
    items: list[SellPlanDayItem] = Field(default_factory=list)


class SellPlanCoin(Schema):
    """One coin over every account that holds it (`coin_id`, as „Alle Coins“)."""

    coin_id: UUID
    symbol: str | None = None
    name: str = ""
    price_eur: PriceEur | None = None
    paid_in_eur: NonNegativeMoney  # Σ cost of its purchases with a purchase price
    need_eur: Money | None = None  # „Ziel braucht von <Coin>“; None without a goal or a price
    ready_units: Quantity
    ready_eur: NonNegativeMoney
    ready_lots: int = Field(default=0, ge=0)
    lots: list[SellPlanLot] = Field(default_factory=list)  # oldest first


class SellPlanGoal(Schema):
    """„So rechnen wir“ step 1: what the goal needs from crypto today. total − uncounted =
    counted; counted − lead_today = need (0 when the lead is larger)."""

    rate: GoalReturn | None = None  # the adopted plan's return („bei … % im Jahr“)
    due_month: YearMonth
    months_left: int = Field(ge=1)
    due_value: Money  # the plan's value at the due month
    target: Money
    lead_due_eur: NonNegativeMoney  # due_value − target, 0 when not above
    lead_today_eur: NonNegativeMoney  # „Vorsprung eures Ziels, auf heute gerechnet“
    total_eur: Money  # „Alle Coins“
    uncounted_eur: NonNegativeMoney  # the purchases without a purchase price
    counted_eur: Money  # „Krypto heute“
    need_eur: NonNegativeMoney  # „Ziel braucht heute“


class RebuyNone(StrEnum):
    """Why „Nachkaufen senkt den Schnitt“ has no amount rows (phase 10 §7.33 (c) 5, D425)."""

    NO_PLAN = "no_plan"  # „Ihr habt noch keinen Plan übernommen.“
    RESERVE_FIRST = "reserve_first"  # „Euer Plan füllt zuerst die Reserve; …“
    NO_CRYPTO = "no_crypto"  # „Euer Plan sieht kein Krypto-Sparen vor.“


class RebuyRow(Schema):
    """One purchase and the average it gives (§7.33 (c) 2, 3, D423): `months` of the plan's
    crypto money, or None for the rule of thumb's purchase (as many units as held). Units
    bought = amount ÷ price (8 places); the new average = (cost + amount) ÷ (units + bought);
    the purchase's fee is not counted."""

    months: int | None = Field(default=None, ge=1)
    amount_eur: NonNegativeMoney
    units: NonNegativeQuantity  # bought
    units_after: NonNegativeQuantity
    paid_after_eur: NonNegativeMoney  # „Zusammen bezahlt“
    average_eur: PriceEur  # „Neuer Ø Kaufpreis“


class CoinRebuy(Schema):
    """„Nachkaufen senkt den Schnitt“ for one coin with the chip, over all its accounts
    (§7.33 (c), (d), D424): its average, today's price, the rule of thumb and the rows."""

    coin_id: UUID
    symbol: str | None = None
    name: str = ""
    price_eur: PriceEur
    average: CoinAverage
    half_gap: RebuyRow
    rows: list[RebuyRow] = Field(default_factory=list)  # 1, 2, 3 and 6 months; empty: none


class SellRebuy(Schema):
    """The tab's „Nachkaufen“ tables (§7.33 (c)): the adopted plan's monthly crypto amount
    (`amount_crypto` of Ziel's checklist, D422) or why there is none, and each coin with the
    chip."""

    monthly_eur: NonNegativeMoney | None = None
    none: RebuyNone | None = None
    coins: list[CoinRebuy] = Field(default_factory=list)


class SellPlan(Schema):
    """GET /holdings/crypto/sell-plan (§7.26 (a) 7)."""

    on: date
    goal: SellPlanGoal | None = None
    no_goal: SellNoGoal | None = None
    plan_check: bool = False  # not tracked because the adopted plan moved: „Plan prüfen“
    ready_eur: NonNegativeMoney  # Σ of the ready purchases' value
    coins: list[SellPlanCoin] = Field(default_factory=list)  # ready first, then by value
    days: list[SellPlanDay] = Field(default_factory=list)  # tax-free today, dates, unknown origin
    # Phase 10 §7.33 (c): „Nachkaufen senkt den Schnitt“, set by services/sell_plan.py
    rebuy: SellRebuy | None = None
