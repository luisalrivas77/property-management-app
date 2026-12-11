"""Owner, Property and Unit, plus the facts the AfA basis is built from."""

import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import Literal, Self
from uuid import UUID

from pydantic import ConfigDict, Field, JsonValue, field_validator, model_validator

from .allocation import AllocationCategory
from .common import (
    Area,
    BuildingShare,
    Fraction,
    LivingArea,
    Money,
    MutableRecord,
    NonNegativeMoney,
    PositiveMoney,
    Rooms,
    Schema,
    Year,
)
from .enums import AcquisitionCostKind, PriceSplitSource, PropertyKind, StateCode

# --- Owner -------------------------------------------------------------------


def reject_raw_tax_number(value: str | None) -> str | None:
    """Reject any value containing what looks like a Steuer-ID (11 digits) or Steuernummer
    (10-13 digits), labelled or not ("IdNr. 12345678901"): it would otherwise land
    permanently in the append-only event log. Separators inside the number are ignored.
    Shared by OwnerCreate and the API's OwnerPatch."""
    if value is not None and re.search(r"(?<!\d)\d{10,13}(?!\d)", re.sub(r"[\s/.-]", "", value)):
        raise ValueError("tax_id_ref must be a secrets-manager reference, not a tax number")
    return value


class OwnerCreate(Schema):
    # Validation errors never echo input: a mistyped Steuer-ID must not reach a log.
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    full_name: str = Field(min_length=1)
    # Reference into the secrets manager. The raw Steuer-ID is never stored in Postgres.
    tax_id_ref: str | None = None
    # Phase 4 D90: church tax and its Bundesland replace the typed marginal_tax_rate (dropped
    # by migration 0016; a typed rate is now a per-year income_input row).
    church_tax: bool = False
    tax_state: StateCode | None = None

    @field_validator("tax_id_ref")
    @classmethod
    def _not_a_raw_tax_number(cls, value: str | None) -> str | None:
        return reject_raw_tax_number(value)

    @model_validator(mode="after")
    def _state_with_church(self) -> Self:
        if self.church_tax and self.tax_state is None:
            raise ValueError("church tax needs the Bundesland (tax_state)")
        return self


class Owner(OwnerCreate, MutableRecord):
    pass


# --- Property ----------------------------------------------------------------


class Address(Schema):
    street: str = Field(min_length=1)
    house_number: str = Field(min_length=1)
    postal_code: str = Field(pattern=r"^[0-9]{5}$")
    city: str = Field(min_length=1)
    country_code: str = Field(default="DE", pattern=r"^DE$")  # v1 is German tax only


class PropertyCreate(Schema):
    label: str = Field(min_length=1, max_length=100)  # e.g. "Wohnung Lindenstraße"
    kind: PropertyKind
    address: Address
    build_year: Year  # Fertigstellungsjahr; drives the AfA rate
    # Date the Kaufvertrag was notarized. Starts the §23 EStG Spekulationsfrist.
    notarized_on: date
    # Übergang von Besitz, Nutzen und Lasten. AfA starts in this month.
    purchase_date: date
    purchase_price: PositiveMoney
    # Phase 3 D71: the flat's Wohnfläche (purchase contract or Wohnflächenberechnung) for the
    # Anlage V's Z11 and its one Z13 row per Wohnung. Null: the draft sums the units' m² and
    # warns, since rooms let separately leave out kitchen, bath and hall.
    living_area_m2: LivingArea | None = None

    @model_validator(mode="after")
    def _dates_in_order(self) -> Self:
        if self.purchase_date < self.notarized_on:
            raise ValueError("purchase_date must not be before notarized_on")
        return self


class Property(PropertyCreate, MutableRecord):
    selected_price_split_id: UUID | None = None
    ownership_ended_on: date | None = None  # set on sale; starts ownership-record retention


class OwnerShare(Schema):
    owner_id: UUID
    share: Fraction


class PropertyOwnership(Schema):
    """Shares per property must sum to exactly 1 (service-layer rule, see fixtures)."""

    property_id: UUID
    shares: list[OwnerShare] = Field(min_length=1)


class AcquisitionCostCreate(Schema):
    property_id: UUID
    kind: AcquisitionCostKind
    amount: PositiveMoney
    paid_on: date | None = None
    document_id: UUID | None = None
    note: str | None = None


class AcquisitionCost(AcquisitionCostCreate, MutableRecord):
    pass


class PriceSplitCreate(Schema):
    """One candidate building/land split. Rows are append-only; the property selects one."""

    property_id: UUID
    source: PriceSplitSource
    building_share: BuildingShare
    evidence_document_id: UUID | None = None
    # BMF Arbeitshilfe inputs exactly as entered. Typed properly in the phase 3 spec PR.
    inputs: dict[str, JsonValue] | None = None
    note: str | None = None

    @model_validator(mode="after")
    def _evidence(self) -> Self:
        if self.source is PriceSplitSource.APPRAISAL and self.evidence_document_id is None:
            raise ValueError("an appraisal split needs the Gutachten as evidence_document_id")
        if (self.source is PriceSplitSource.BMF_TOOL) != (self.inputs is not None):
            raise ValueError("inputs are required for, and only allowed on, a bmf_tool split")
        return self


class PriceSplit(PriceSplitCreate):
    id: UUID
    workspace_id: UUID
    recorded_at: datetime


# --- Unit --------------------------------------------------------------------


class UnitCreate(Schema):
    property_id: UUID
    label: str = Field(min_length=1, max_length=50)  # e.g. "WE 3"
    floor_area_m2: Area
    rooms: Rooms | None = None
    mea: Fraction | None = None  # Miteigentumsanteil in the WEG


class Unit(UnitCreate, MutableRecord):
    pass


# --- Own money put in (Übersicht, 21 Nov 2026) --------------------------------------------

PaidInReason = Literal["no_purchase_price", "ownership_ended"]


class PropertyPaidIn(Schema):
    """One property's own money put in (rules.property_equity.paid_in): purchase_price +
    acquisition_costs (Σ the Nebenkosten rows, the sum the AfA basis adds) + own_loan_costs
    (the private_cost rows of class financing in force, every tax year, amount × share)
    − loan_principal (Σ the property's loans' principal). Signed: a loan above price and
    costs gives a negative paid_in, served as it is. paid_in None, with `reason`, when the
    property is left out of the total: no purchase price, or ownership ended by today (as
    the net worth leaves a sold property out)."""

    property_id: UUID
    label: str
    purchase_price: PositiveMoney | None
    acquisition_costs: NonNegativeMoney
    own_loan_costs: NonNegativeMoney
    loan_principal: NonNegativeMoney
    paid_in: Money | None
    reason: PaidInReason | None = None


class PropertiesPaidIn(Schema):
    """GET /properties/equity: every property of the workspace (by label) and total_paid_in,
    Σ paid_in over the properties that have one (0.00 without any)."""

    properties: list[PropertyPaidIn]
    total_paid_in: Money


# --- The Immobilien list's card (phase 10 §7.38, D535) -------------------------------------


class RentRowFigures(Schema):
    """The two figures of a rent row (tenancy.rent_schedule) the card shows."""

    cold_rent: NonNegativeMoney
    operating_costs_prepayment: NonNegativeMoney


class CardTenancyRent(Schema):
    """A tenancy the list's card shows (per unit the one in force on `as_of`, else the next to
    start) and its rent row on `as_of`, or on its start when `upcoming`; None before any row."""

    tenancy_id: UUID
    unit_id: UUID
    upcoming: bool
    rent: RentRowFigures | None = None


class CardLoan(Schema):
    """A loan of the property: its Restschuld on `as_of` (as services.loans.loan_summary
    computes it; None before the payout or for terms that never amortise) and its Zinsbindung."""

    loan_id: UUID
    lender: str
    balance_today: Money | None
    fixed_until: date | None


class CardMonthPlan(Schema):
    """The flat's „Überschuss im Monat“ (phase 10 §7.41 (b), D579): `month` (its first day) as
    the forecast's bases expect it (rules/performance/rest_of_year.month_plan): the cold rent and
    the Pauschalen or prepayments of the tenancies let in it, the loans' instalments due in it
    (interest + principal) and the cost lines on their cadence in it, the sums magnitudes;
    net_cash = rent_in + umlagen_in − loan_payments − other_costs (negative: a deficit)."""

    month: date
    rent_in: NonNegativeMoney
    umlagen_in: NonNegativeMoney
    loan_payments: Money
    other_costs: Money
    net_cash: Money

    @model_validator(mode="after")
    def _sums(self) -> Self:
        if self.net_cash != self.rent_in + self.umlagen_in - self.loan_payments - self.other_costs:
            raise ValueError("net_cash = rent + NK − loan − costs")
        return self


class AveragePartKey(StrEnum):
    """Phase 10 §7.47 8 (D641): a row of the average's basis (rules.performance.average_parts)."""

    RENT_IN = "rent_in"
    UMLAGEN_IN = "umlagen_in"
    OTHER_INCOME = "other_income"
    HAUSGELD = "hausgeld"
    OTHER_COSTS = "other_costs"
    LOAN = "loan"


class AverageBooking(Schema):
    """One booked row behind a part: its allocation and bank line, the line's account, booking
    day and counterparty, and the row's signed amount."""

    allocation_id: UUID
    transaction_id: UUID | None = None
    account_id: UUID | None = None
    account_label: str | None = None
    booking_date: date
    counterparty: str | None = None
    category: AllocationCategory
    amount: Money


class AveragePart(Schema):
    """Phase 10 §7.47 8 (D641): one row of the flat's „Überschuss im Monat“. `year_amount` is
    signed (income +, costs −): `booked` (the rows of the months held, `bookings`) plus
    `forecast` (the forecast's share of the months left); `per_month` its monthly average,
    rounded so the parts add up to the average's `per_month`."""

    key: AveragePartKey
    year_amount: Money
    booked: Money
    forecast: Money
    per_month: Money
    bookings: list[AverageBooking] = Field(default_factory=list)

    @model_validator(mode="after")
    def _sum(self) -> Self:
        if self.booked + self.forecast != self.year_amount:
            raise ValueError("year_amount = booked + forecast")
        if sum((b.amount for b in self.bookings), Decimal("0")) != self.booked:
            raise ValueError("booked = Σ bookings")
        return self


class CardYearAverage(Schema):
    """The flat's „Überschuss im Monat“ as the running year's monthly average (phase 10 §7.43
    (b), D605 and D607 (9 Dec 2026), amending D579): `year_net_cash` is the running year's cash
    before the tax effect, on the basis of `month_plan` (GET …/performance/actuals' running year,
    `rest_of_year.year_net_cash`, plus the year's tax effect: the booked months as booked plus
    the forecast of the months left); the year is held from `from_month` (the handover's month in
    the purchase year, else January) to `through_month` (the month the ownership ends in its
    year, else December); `per_month` = year_net_cash ÷ those months, half-up to the cent;
    D608: `year_net_cash` counts only the lines of those months (none before the handover).
    `handover` and `ownership_end` are given only when they fall in the year. D632 (§7.46 (5)):
    `from_month` is the first whole month held in the purchase year („seit November“): the
    handover's month for a handover on the 1st, else the month after."""

    year: Year
    year_net_cash: Money
    from_month: int = Field(ge=1, le=12)
    through_month: int = Field(ge=1, le=12)
    months: int = Field(ge=1, le=12)
    per_month: Money
    handover: date | None = None
    ownership_end: date | None = None
    # §7.47 8 (D641): the rows behind it; their year amounts add up to year_net_cash and their
    # monthly averages to per_month. Empty only for an answer built without them.
    parts: list[AveragePart] = Field(default_factory=list)

    @model_validator(mode="after")
    def _average(self) -> Self:
        if self.months != self.through_month - self.from_month + 1:
            raise ValueError("months = through_month − from_month + 1")
        if self.parts:
            zero = Decimal("0")
            if sum((p.year_amount for p in self.parts), zero) != self.year_net_cash:
                raise ValueError("the parts add up to year_net_cash")
            if sum((p.per_month for p in self.parts), zero) != self.per_month:
                raise ValueError("the parts' monthly averages add up to per_month")
        share = (self.year_net_cash / self.months).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if self.per_month != share + 0:
            raise ValueError("per_month = year_net_cash ÷ months, half-up to the cent")
        if self.handover is not None and (
            self.handover.year != self.year
            or self.from_month != self.handover.month + (0 if self.handover.day == 1 else 1)
        ):
            raise ValueError(
                "handover lies in the year, from_month is its first whole month (D632)"
            )
        end = self.ownership_end
        if end is not None and (end.year != self.year or end.month != self.through_month):
            raise ValueError("ownership_end lies in the year, on its last month")
        return self


class PropertyCardFigures(Schema):
    """GET /properties/{id}/card (phase 10 §7.38, D535): what the Immobilien list's card shows
    that no other read serves, in one answer. `cold_rent_today` and `operating_costs_today`
    are Σ over the tenancies in force on `as_of` (not the upcoming ones) of their rent row's
    cold rent and, for terms other than `included`, its Pauschale or prepayment."""

    property_id: UUID
    as_of: date
    tenancies: list[CardTenancyRent]
    cold_rent_today: NonNegativeMoney
    operating_costs_today: NonNegativeMoney
    loans: list[CardLoan]
    # §7.41 (b), D579: None before the handover, after the sale, or when the plan cannot be
    # counted (a loan whose terms never amortise; the loan page says why).
    month_plan: CardMonthPlan | None = None
    # §7.43 (b), D605: the card's main figure, the running year's net cash ÷ 12. None where
    # month_plan is None, and where the year's figure cannot be counted (no rule set or tariff
    # file for the year, a loan that never amortises).
    month_average: CardYearAverage | None = None
    # §7.46 (5), D632: the 1st of the first whole month held while it has not begun yet (a
    # handover after the 1st, today still in its month or before): no average yet, the screen
    # shows month_plan as the main figure and says when the average starts. None otherwise.
    average_starts: date | None = None
