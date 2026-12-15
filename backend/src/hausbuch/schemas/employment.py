"""Phase 4b: employment income, the whole-return estimate and the yearly questionnaire
(docs/phases/phase-4b.md §4, §5, §7).

Four groups:
- The Anlage N rule set as data (AnlageNRuleSet, AnlageNFormMapping): loaded from
  rules/tax/anlage_n/<year>.yaml by registry.anlage_n. Form lines reuse phase 3's FormLine and
  are keyed by stable line codes; Kennzahlen repeat across the commute blocks, so the key is
  the identity (D99).
- Return inputs (D97): one append-only table `return_input` (migration 0018) with a typed
  `value` per kind, like tax_input (D58) and income_input (D83). Household kinds carry no owner.
- The questionnaire (D110): the year's questions as data (rules/tax/questionnaire/<year>.yaml)
  and the answers, one append-only table `questionnaire_answer` with no free-text column.
- Results of the pure rules (§5): the Anlage N draft, Vorsorge, the assessed tax and the
  whole-return estimate.

Privacy (D96, D103): no identifier anywhere here (no Steuer-ID, no social insurance number, no
birth date of an owner, no IBAN, no address). Free-text labels (an employer, an item, a
recipient) stay in the row's value and never enter an event payload.

Sign conventions: amounts are magnitudes as the form shows them; `result` of an Anlage N draft
and `ReturnEstimate.result` are signed (the estimate's result is positive for a back-payment,
negative for a refund).
"""

from datetime import date, datetime
from decimal import ROUND_FLOOR, Decimal, InvalidOperation
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import Field, field_validator, model_validator

from .common import (
    Area,
    ChildAllowanceCount,
    Fraction,
    Money,
    NonNegativeMoney,
    PositiveMoney,
    Rate,
    Schema,
    Share,
    TaxYear,
)
from .enums import (
    HOUSEHOLD_KINDS,
    NOT_CARRIED_KINDS,
    QuestionnaireAnswerValue,
    ReturnInputKind,
)

# ChildFact and HouseholdTaxContext live in performance (ZveEstimate carries the context, D98)
# and are re-exported here for the 4b rules.
from .performance import (  # noqa: F401
    ChildFact,
    HouseholdTaxContext,
    IncomeInputFact,
    TariffStamp,
)
from .tax import (
    FORM_MAPPING_INCOMPLETE,
    DraftLine,
    DraftWarning,
    FormLine,
    FormStatus,
    RuleSetStamp,
    SourceRef,
    TaxInputCreate,
    TaxInputKind,
)

# Error codes the schemas raise inside a validation message; rules/errors.py holds the same
# strings with the other phase 4b codes (schemas do not import rules).
RETURN_INPUT_SCOPE_INVALID = "return_input.scope_invalid"
RETURN_INPUT_CARRIED_FROM_INVALID = "return_input.carried_from_invalid"
QUESTIONNAIRE_SCOPE_INVALID = "questionnaire.scope_invalid"
ANLAGE_N_RULE_SET_INVALID = "anlage_n.rule_set_invalid"

ItemClass = Literal["computer", "software", "phone", "furniture", "tools", "subscription", "other"]
ITEM_CLASSES: tuple[str, ...] = ItemClass.__args__  # type: ignore[attr-defined]

# --- The Anlage N rule set as data (§4) ------------------------------------------------


class CommuteRateTier(Schema):
    """§9 Abs. 1 S. 3 Nr. 4 EStG: the rate per full kilometre and day from from_km on."""

    from_km: int = Field(ge=1)  # 2026: one tier from km 1
    rate: PositiveMoney


class UsefulLifeDefault(Schema):
    item_class: ItemClass
    months: int | None = Field(default=None, ge=1)  # None = must be typed (other)
    full_in_year: bool = False  # computer, software (BMF 22 Feb 2022), subscription


# Every line key the Anlage N draft writes (§4.1). A mapping without one of them fails to load.
COMMUTE_ROUTE_FIELDS = (
    "kind",
    "address",
    "period",
    "days_per_week",
    "absent_days",
    "days",
    "km",
    "km_car",
    "km_collective",
    "km_other",
    "public_transport_costs",
)
COMMUTE_ROUTES = 3  # the form's three blocks; more → anlage_n.too_many_routes
ANLAGE_N_LINE_KEYS: tuple[str, ...] = (
    "header.tax_class",
    "pay.gross",
    "pay.income_tax",
    "pay.soli",
    "pay.church_tax",
    "pay.church_tax_spouse",
    # the form's second column: a Steuerklasse-6 certificate (a second job), D99
    "pay.gross_class_6",
    "pay.income_tax_class_6",
    "pay.soli_class_6",
    "pay.church_tax_class_6",
    "pay.church_tax_spouse_class_6",
    "pay.replacement_benefits",
    *(
        f"commute.route_{r}.{field}"
        for r in range(1, COMMUTE_ROUTES + 1)
        for field in COMMUTE_ROUTE_FIELDS
    ),
    "commute.employer_tax_free",
    "commute.employer_flat_taxed",
    "commute.agency_subsidy",
    "dues.associations",
    "equipment.items",
    "equipment.total",
    "work_room.amount",
    "home_office.days_other_workplace",
    "home_office.days_no_other_workplace",
    "training.total",
    "other.ferry_flight",
    "other.items",
    "other.total",
    # phase 4b D399: the business trips (Zeilen and Kennzahlen not read yet, Q-O242)
    "trips.costs",
    "trips.meals",
    "trips.reimbursed",
    "trips.total",
    "wk.itemised",
    "wk.allowance",
    "wk.applied",
    "result",
)


class AnlageNFormMapping(Schema):
    """Line key → Zeile/Kennzahl for one form year of the Anlage N. No Kennzahl uniqueness
    (D99): the same Kz may stand on two lines of one block."""

    form_year: TaxYear
    status: FormStatus
    version_stamp: str = Field(min_length=1)  # "2025AnlN031NET – Oktober 2025"
    source_url: str = Field(min_length=1)
    lines: dict[str, FormLine]

    @model_validator(mode="after")
    def _complete(self) -> Self:
        problems = []
        absent = [k for k in ANLAGE_N_LINE_KEYS if k not in self.lines]
        if absent:
            problems.append(f"lines the draft writes are missing: {', '.join(absent)}")
        misnamed = [k for k, line in self.lines.items() if line.key != k]
        if misnamed:
            problems.append(f"line keys differ from their entry: {', '.join(misnamed)}")
        if problems:
            raise ValueError(f"{FORM_MAPPING_INCOMPLETE}: {'; '.join(problems)}")
        return self


class BusinessTripRates(Schema):
    """Phase 4b D400 (7 Dec 2026): the domestic Verpflegungspauschalen of §9 Abs. 4a EStG and
    the breakfast's share, per tax year. The foreign rates (Satz 5) are not built (Q-O244)."""

    meal_rate_full_day: PositiveMoney  # S. 3 Nr. 1: each calendar day 24 hours away
    meal_rate_travel_day: PositiveMoney  # S. 3 Nr. 2: the arrival and the departure day
    meal_rate_day_trip: PositiveMoney  # S. 3 Nr. 3: one day, more than day_trip_min_hours
    day_trip_min_hours: int = Field(ge=1, le=24)
    # S. 8 Nr. 1, of the full-day rate; in a self-paid hotel price: BMF-Schreiben vom
    # 25.11.2020, Rz. 118 (Q-O243 closed)
    breakfast_share: Rate
    # S. 6: a trip ends before the same date this many calendar months after its first day
    # (§16.9; no work site is tracked, Luis 7 Dec 2026)
    max_trip_months: int = Field(ge=1, le=12)
    source_url: str = Field(min_length=1)
    read_on: date


class AnlageNRuleSet(Schema):
    tax_year: TaxYear
    version: str = Field(min_length=1)
    commute_rates: list[CommuteRateTier] = Field(min_length=1)  # §9 Abs. 1 S. 3 Nr. 4
    commute_cap_non_car: PositiveMoney = Decimal("4500.00")
    home_office_day_rate: PositiveMoney = Decimal("6.00")  # §4 Abs. 5 S. 1 Nr. 6c
    home_office_cap: PositiveMoney = Decimal("1260.00")
    work_room_flat: PositiveMoney = Decimal("1260.00")  # §4 Abs. 5 S. 1 Nr. 6b S. 3, D106
    gwg_limit_net: PositiveMoney = Decimal("800.00")  # §6 Abs. 2 S. 1
    default_vat_rate: Rate = Decimal("0.19")
    useful_lives: list[UsefulLifeDefault]  # one per item class (Q-O21: phone 60, not full)
    telecom_share: Rate = Decimal("0.20")  # R 9.1 Abs. 5 S. 4 LStR, D112
    telecom_cap_monthly: PositiveMoney = Decimal("20.00")
    account_fee_flat: PositiveMoney = Decimal("16.00")  # practice, H 9.1 LStH
    union_dues_beside_allowance: bool  # §9a S. 3 EStG, true from 2026
    other_vorsorge_cap_employee: PositiveMoney = Decimal("1900.00")  # §10 Abs. 4 S. 2
    other_vorsorge_cap_self_paying: PositiveMoney = Decimal("2800.00")  # §10 Abs. 4 S. 1
    pension_max_contribution: PositiveMoney  # §10 Abs. 3 S. 1
    weekdays_in_year: int = Field(ge=250, le=262)  # D100 (2) plausibility
    business_trip: BusinessTripRates  # D400
    form: AnlageNFormMapping

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        problems = []
        if self.form.status is FormStatus.PUBLISHED and self.form.form_year != self.tax_year:
            problems.append("a published form mapping is the tax year's own form")
        if self.form.status is FormStatus.PROVISIONAL and self.form.form_year >= self.tax_year:
            problems.append("a provisional mapping copies an earlier year's form")
        tiers = [t.from_km for t in self.commute_rates]
        if tiers[0] != 1 or tiers != sorted(set(tiers)):
            problems.append("commute_rates start at km 1, from_km strictly increasing")
        classes = [u.item_class for u in self.useful_lives]
        if sorted(classes) != sorted(ITEM_CLASSES):
            problems.append("useful_lives names every item class exactly once")
        for u in self.useful_lives:
            if u.item_class == "subscription" and not u.full_in_year:
                problems.append("a subscription is a running cost (full_in_year)")
            if u.months is None and not u.full_in_year and u.item_class != "other":
                problems.append(f"{u.item_class}: a default life in months")
        if self.other_vorsorge_cap_employee > self.other_vorsorge_cap_self_paying:
            problems.append("the employee cap is the smaller one (§10 Abs. 4)")
        if problems:
            raise ValueError(f"{ANLAGE_N_RULE_SET_INVALID}: {'; '.join(problems)}")
        return self

    def useful_life(self, item_class: str) -> UsefulLifeDefault:
        return next(u for u in self.useful_lives if u.item_class == item_class)


# --- Return inputs (D97, §6, §7) -------------------------------------------------------

CERTIFICATE_AMOUNTS: tuple[str, ...] = (
    "gross",  # Nr. 3
    "income_tax",  # Nr. 4
    "soli",  # Nr. 5
    "church_tax",  # Nr. 6
    "church_tax_spouse",  # Nr. 7
    "replacement_benefits",  # Nr. 15
    "short_time_allowance",  # Nr. 15a (informational)
    "employer_commute_tax_free",  # Nr. 17
    "employer_commute_flat_taxed",  # Nr. 18
    "pension_employer",  # Nr. 22a
    "pension_employee",  # Nr. 23a
    "pension_employee_professional",  # Nr. 23b
    "subsidy_health",  # Nr. 24a
    "subsidy_private_health",  # Nr. 24b
    "subsidy_care",  # Nr. 24c
    "health_employee",  # Nr. 25
    "care_employee",  # Nr. 26
    "unemployment_employee",  # Nr. 27
)
_ZERO = Decimal("0")


class WageCertificate(Schema):
    """The confirmed figures of one Lohnsteuerbescheinigung (§5.1). A line the model did not
    read is 0 with its field listed under `unread` (the review lets the user type it)."""

    period_from: date
    period_to: date
    employer: str = Field(min_length=1, max_length=120)  # the name only
    tax_class: int = Field(ge=1, le=6)
    # "Steuerklasse/Faktor" is read as the class and this flag: IV with a Faktor (§39f), a
    # filing reason of §46 Abs. 2 Nr. 3a; a yes/no, never in an event's amounts
    tax_class_factor: bool = False
    church_tax_marked: bool = False
    child_allowance_count: ChildAllowanceCount = _ZERO
    gross: NonNegativeMoney = _ZERO
    income_tax: NonNegativeMoney = _ZERO
    soli: NonNegativeMoney = _ZERO
    church_tax: NonNegativeMoney = _ZERO
    church_tax_spouse: NonNegativeMoney = _ZERO
    replacement_benefits: NonNegativeMoney = _ZERO
    short_time_allowance: NonNegativeMoney = _ZERO
    employer_commute_tax_free: NonNegativeMoney = _ZERO
    employer_commute_flat_taxed: NonNegativeMoney = _ZERO
    pension_employer: NonNegativeMoney = _ZERO
    pension_employee: NonNegativeMoney = _ZERO
    pension_employee_professional: NonNegativeMoney = _ZERO
    subsidy_health: NonNegativeMoney = _ZERO
    subsidy_private_health: NonNegativeMoney = _ZERO
    subsidy_care: NonNegativeMoney = _ZERO
    health_employee: NonNegativeMoney = _ZERO
    care_employee: NonNegativeMoney = _ZERO
    unemployment_employee: NonNegativeMoney = _ZERO
    unread: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.period_from > self.period_to or self.period_from.year != self.period_to.year:
            raise ValueError("the certificate's period lies within one year, from before to")
        unknown = [f for f in self.unread if f not in CERTIFICATE_AMOUNTS]
        if unknown:
            raise ValueError(f"unread names certificate amounts only: {', '.join(unknown)}")
        if self.short_time_allowance > self.replacement_benefits:
            raise ValueError("Nr. 15a is part of Nr. 15")
        if self.tax_class_factor and self.tax_class != 4:
            raise ValueError("a Faktor stands beside Steuerklasse IV only (§39f)")
        return self


class MonthAndYtd(Schema):
    month: NonNegativeMoney = _ZERO
    ytd: NonNegativeMoney | None = None  # None: the Jahreswerte column was not read


PAYSLIP_FIGURES: tuple[str, ...] = (
    "gross",  # Steuer-Brutto, not Gesamt-Brutto
    "income_tax",
    "soli",
    "church_tax",
    "pension_employee",
    "health_employee",
    "care_employee",
    "unemployment_employee",
    "tax_free_benefits",
)


def employer_key(name: str) -> str:
    """The employer as compared (D105): case folded, whitespace runs collapsed to one space,
    stripped, so "Muster GmbH" and "MUSTER  GMBH" are one employer. Only for comparing and
    grouping; rows keep the spelling as read."""
    return " ".join(name.casefold().split())


class Payslip(Schema):
    """One month's payslip of one employer (D105). months_remaining_paid defaults to
    12 − month in the review; fewer when pay stops before December."""

    period_month: date  # the first of the month
    employer: str = Field(min_length=1, max_length=120)
    tax_class: int = Field(ge=1, le=6)
    tax_class_factor: bool = False  # IV with a Faktor (§39f), as on the certificate
    months_remaining_paid: int = Field(ge=0, le=11)
    gross: MonthAndYtd = MonthAndYtd()
    income_tax: MonthAndYtd = MonthAndYtd()
    soli: MonthAndYtd = MonthAndYtd()
    church_tax: MonthAndYtd = MonthAndYtd()
    pension_employee: MonthAndYtd = MonthAndYtd()
    health_employee: MonthAndYtd = MonthAndYtd()
    care_employee: MonthAndYtd = MonthAndYtd()
    unemployment_employee: MonthAndYtd = MonthAndYtd()
    tax_free_benefits: MonthAndYtd = MonthAndYtd()

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.period_month.day != 1:
            raise ValueError("period_month is the first of the month")
        if self.months_remaining_paid > 12 - self.period_month.month:
            raise ValueError("months_remaining_paid cannot run past December")
        if self.tax_class_factor and self.tax_class != 4:
            raise ValueError("a Faktor stands beside Steuerklasse IV only (§39f)")
        return self


def _floor_km(value: Any) -> Any:
    """A typed decimal distance is floored to full kilometres (§9 Abs. 1 S. 3 Nr. 4)."""
    if isinstance(value, str):
        try:
            return int(Decimal(value).to_integral_value(ROUND_FLOOR))
        except InvalidOperation:
            return value
    return value


class CommuteFact(Schema):
    """One route for one period (§5.2). km_car + km_collective + km_other = km; a decimal
    distance typed as a string ("25.9") is floored to full km."""

    kind: Literal["first_workplace", "collection_point"]
    workplace_label: str = Field(min_length=1, max_length=120)
    period_from: date
    period_to: date
    days_per_week: int = Field(ge=1, le=7)
    # the form's "Urlaubs-, Krankheits-, Heimarbeits- und Dienstreisetage" (no Kz; informational)
    absent_days: int = Field(default=0, ge=0, le=366)
    days: int = Field(ge=0, le=366)
    km: int = Field(ge=1, le=1000)
    km_car: int = Field(default=0, ge=0)
    km_collective: int = Field(default=0, ge=0)
    km_other: int = Field(default=0, ge=0)
    public_transport_costs: NonNegativeMoney | None = None

    @field_validator("km", "km_car", "km_collective", "km_other", mode="before")
    @classmethod
    def _floored(cls, value: Any) -> Any:
        return _floor_km(value)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.km_car + self.km_collective + self.km_other != self.km:
            raise ValueError("km_car + km_collective + km_other = km")
        if self.period_from > self.period_to or self.period_from.year != self.period_to.year:
            raise ValueError("a route's period lies within one year, from before to")
        return self


class HomeOfficeFact(Schema):
    days_other_workplace: int = Field(default=0, ge=0, le=366)  # Z58
    days_no_other_workplace: int = Field(default=0, ge=0, le=366)  # Z59


class WorkRoomFact(Schema):
    """The häusliches Arbeitszimmer (D106): Jahrespauschale or actual costs by the m² share."""

    months: int = Field(ge=1, le=12)
    room_m2: Area
    home_m2: Area
    rent_year: NonNegativeMoney
    running_costs_year: NonNegativeMoney = _ZERO
    room_only_costs_year: NonNegativeMoney = _ZERO
    prefer: Literal["flat", "actual"] | None = None

    @model_validator(mode="after")
    def _room_in_home(self) -> Self:
        if self.room_m2 >= self.home_m2:
            raise ValueError("the room is smaller than the home")
        return self


class EquipmentFact(Schema):
    """One work item or subscription (D108). bought_on may lie before the tax year."""

    label: str = Field(min_length=1, max_length=120)
    item_class: ItemClass
    gross: PositiveMoney
    net: PositiveMoney | None = None  # typed from the invoice; else gross ÷ 1.19
    bought_on: date
    disposed_on: date | None = None
    professional_share: Fraction = Fraction(numerator=1, denominator=1)
    useful_life_months: int | None = Field(default=None, ge=1, le=600)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.net is not None and self.net > self.gross:
            raise ValueError("net is at most gross")
        if self.disposed_on is not None and self.disposed_on < self.bought_on:
            raise ValueError("disposed_on lies after bought_on")
        return self


class TelecomFact(Schema):
    bills_year: NonNegativeMoney
    months: int = Field(default=12, ge=1, le=12)
    employer_reimbursed: NonNegativeMoney = _ZERO
    # None: R 9.1 Abs. 5 S. 4 LStR flat rule (20 %, max 20 €/month, no proof).
    # Set: custom work-use share (e.g. 50/100), calculated as bills × share without the 20 € cap.
    professional_share: Fraction | None = None


class AssociationFact(Schema):
    name: str = Field(min_length=1, max_length=120)
    amount: NonNegativeMoney
    is_union: bool = False


class TrainingFact(Schema):
    label: str = Field(min_length=1, max_length=120)
    amount: NonNegativeMoney


class OtherExpenseFact(Schema):
    # job_move (phase 12 D703, step 2b): one cost of a job-related removal, a row of the
    # Anlage N's „Weitere Werbungskosten“ like any other cost of this block
    expense_class: Literal["account_fee", "application", "ferry_flight", "job_move", "other"]
    label: str = Field(min_length=1, max_length=120)
    amount: NonNegativeMoney | None = None  # None only for account_fee (the 16.00 flat)

    @model_validator(mode="after")
    def _amount(self) -> Self:
        if self.amount is None and self.expense_class != "account_fee":
            raise ValueError("only the account fee may leave its amount to the flat rate")
        return self


InsuranceType = Literal[
    "liability",
    "car_liability",
    "accident",
    "disability",
    "term_life",
    "supplementary_health",
    "other",
]


class InsuranceItem(Schema):
    """One insurer's premium inside the owner's yearly `other_insurance` row (phase 11 D675,
    §10): a confirmed candidate adds one, a sum typed by hand before is kept as one of type
    `other`. `candidate_id` is the candidate's stable key (services.deductions), None for a
    sum typed by hand."""

    insurance_type: InsuranceType
    payee_label: str | None = Field(
        default=None, min_length=1, max_length=120, exclude_if=lambda v: v is None
    )
    amount: NonNegativeMoney
    candidate_id: UUID | None = Field(default=None, exclude_if=lambda v: v is None)


class OtherInsuranceFact(Schema):
    amount: NonNegativeMoney  # §10 Abs. 1 Nr. 3a premiums beyond health, care and AV
    # Phase 11 §10: the insurers the sum is made of. When present, `amount` is their sum, so
    # the rule of phase 4b §5.7 reads `amount` as before; a row without items is a typed sum.
    items: list[InsuranceItem] | None = Field(
        default=None, max_length=50, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def _items_sum(self) -> Self:
        if self.items is not None and sum((i.amount for i in self.items), _ZERO) != self.amount:
            raise ValueError("amount is the sum of the items")
        return self


class ReplacementFact(Schema):
    """A benefit paid by an authority (D102); the employer's Zuschuss is on the certificate."""

    benefit: Literal[
        "elterngeld",
        "mutterschaftsgeld",
        "krankengeld",
        "arbeitslosengeld",
        "kurzarbeitergeld",
        "other",
    ]
    amount: NonNegativeMoney
    period_from: date | None = None
    period_to: date | None = None

    @model_validator(mode="after")
    def _period(self) -> Self:
        if self.period_from and self.period_to and self.period_from > self.period_to:
            raise ValueError("period_from lies before period_to")
        return self


class NoPayFact(Schema):
    """„Kein Arbeitslohn in <Jahr>“ (D195): the owner had no pay that year (e.g. a whole year of
    parental leave). The row is the statement; its value carries nothing."""


class VorsorgeOverride(Schema):
    pension: NonNegativeMoney
    health_care_basis: NonNegativeMoney
    other: NonNegativeMoney
    krankengeld_entitlement: bool = True


class ServiceItem(Schema):
    """One position of a §35a row (phase 11 §10): its label as printed and its amount."""

    label: str = Field(min_length=1, max_length=120)
    amount: NonNegativeMoney


class ChildcareFact(Schema):
    child_id: UUID  # the child's return_input row
    amount: NonNegativeMoney
    paid_to_account: bool
    # Phase 12 D705 (8): a person's answers for Anlage Kind lines 68 and 70, proposed from the
    # child's months by the screen: the period of this care, the child in the household, and
    # the parents' common household. None: not answered (the return is blocked).
    period_from: date | None = Field(default=None, exclude_if=lambda v: v is None)
    period_to: date | None = Field(default=None, exclude_if=lambda v: v is None)
    household_from: date | None = Field(default=None, exclude_if=lambda v: v is None)
    household_to: date | None = Field(default=None, exclude_if=lambda v: v is None)
    parents_household_from: date | None = Field(default=None, exclude_if=lambda v: v is None)
    parents_household_to: date | None = Field(default=None, exclude_if=lambda v: v is None)
    # The payee a proposal from the bookings named (phase 10 D293): the row covers that
    # payee's payments first. None for a row typed by hand or saved before.
    payee_label: str | None = Field(
        default=None, min_length=1, max_length=120, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def _periods(self) -> Self:
        for name in ("period", "household", "parents_household"):
            start, end = getattr(self, f"{name}_from"), getattr(self, f"{name}_to")
            if (start is None) != (end is None):
                raise ValueError(f"{name}: a period has both its days")
            if start is not None and (start > end or start.year != end.year):
                raise ValueError(f"{name}: a period runs forward within one year")
        return self


class HouseholdServicesFact(Schema):
    service_class: Literal["handwerker", "haushaltsnah", "minijob"]
    labour_cost: NonNegativeMoney
    paid_to_account: bool  # §35a Abs. 5 S. 3: required true (return.household_services_cash)
    source: Literal["own_invoice", "nebenkostenabrechnung"]
    payee_label: str | None = Field(
        default=None, min_length=1, max_length=120, exclude_if=lambda v: v is None
    )
    # Phase 11 §10 (D681): the positions of an own-home statement a row sums (label, the
    # household's share), and the bill's service text a candidate read; both optional, never
    # computed with (the rule reads labour_cost).
    items: list[ServiceItem] | None = Field(
        default=None, max_length=50, exclude_if=lambda v: v is None
    )
    service_text: str | None = Field(
        default=None, min_length=1, max_length=200, exclude_if=lambda v: v is None
    )


class SpecialExpenseFact(Schema):
    # phase 12 D705 (14): church tax paid or refunded by an assessment (Anlage SA lines 4, 5);
    # only a donation counts in the estimate's donations
    expense_class: Literal["donation", "church_tax_paid", "church_tax_refunded"]
    amount: NonNegativeMoney
    recipient_label: str = Field(min_length=1, max_length=120)


TripCostKind = Literal["fare", "hotel", "other"]
TRIP_MAX_DAYS = 92  # the schema's bound; the year's max_trip_months is stricter (D400)
TRIP_NEW_YEAR = "Bitte am 31.12. in zwei Reisen teilen: jedes Jahr zählt seine eigenen Reisetage"
TRIP_NONE_WITH_PAYBACK = "a trip not reimbursed names no payback"


class TripCost(Schema):
    """One payment of a business trip (D398): a fare, the hotel or another cost, from a
    „Dienstreisen“ booking (`allocation_id`) or typed (none)."""

    kind: TripCostKind
    amount: PositiveMoney
    allocation_id: UUID | None = None
    paid_on: date | None = None


class BusinessTripFact(Schema):
    """One business trip (phase 4b D398, §16.2). The bank knows the costs; the person types
    the days, whether it was abroad and the breakfasts included in a hotel price."""

    label: str = Field(min_length=1, max_length=120)
    reimbursement: Literal["full", "partial", "none"]
    reimbursed: NonNegativeMoney = _ZERO  # partial: the amount paid back tax-free
    first_day: date | None = None
    last_day: date | None = None
    away_over_8h: bool = False  # a one-day trip (first_day = last_day) of more than 8 hours
    abroad: bool = False
    breakfasts: int = Field(default=0, ge=0, le=TRIP_MAX_DAYS)
    costs: list[TripCost] = Field(default_factory=list, max_length=50)
    reimbursement_allocation_ids: list[UUID] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        problems = []
        if (self.first_day is None) != (self.last_day is None):
            problems.append("the first and the last day are typed together")
        nights = self.nights
        if nights is not None and nights < 0:
            problems.append("the last day is on or after the first")
        if nights is not None and nights > TRIP_MAX_DAYS:
            problems.append("a trip of more than three months is not modelled (§9 Abs. 4a S. 6)")
        if self.first_day and self.last_day and self.first_day.year != self.last_day.year:
            problems.append(TRIP_NEW_YEAR)  # §16.9: each year's return counts its own days
        if self.reimbursement == "none" and self.reimbursement_allocation_ids:
            problems.append(TRIP_NONE_WITH_PAYBACK)  # §16.9, D398
        if nights is not None and 0 <= nights < self.breakfasts:
            problems.append("at most one breakfast per night")
        if self.reimbursement == "partial" and self.reimbursed <= 0:
            problems.append("a partial reimbursement names the amount paid back")
        if self.reimbursement != "partial" and self.reimbursed != 0:
            problems.append("only a partial reimbursement carries an amount")
        if self.away_over_8h and nights != 0:
            problems.append("more than 8 hours is asked of a one-day trip only")
        # Phase 10 §7.47 10 (D643 amended): costs may share one booking (a split merged back:
        # each keeps its saved amount and kind, services.business_trips caps their sum at the
        # row's amount); a payback is named once, and never as a cost too
        costs = {c.allocation_id for c in self.costs if c.allocation_id is not None}
        paybacks = self.reimbursement_allocation_ids
        if len(paybacks) != len(set(paybacks)) or costs & set(paybacks):
            problems.append("a booking is named once")
        if problems:
            raise ValueError(f"{RETURN_INPUT_SCOPE_INVALID}: {'; '.join(problems)}")
        return self

    @property
    def nights(self) -> int | None:
        if self.first_day is None or self.last_day is None:
            return None
        return (self.last_day - self.first_day).days

    def booking_ids(self) -> list[UUID]:
        """Every Dienstreisen allocation the trip names (its costs and its payback)."""
        ids = [c.allocation_id for c in self.costs if c.allocation_id is not None]
        return [*ids, *self.reimbursement_allocation_ids]


# --- Anlage Unterhalt (phase 12 D707 as built, step 2c) ------------------------------------

# ELSTER's list for line 21 (E0120701, an open list in the 2026 Jahresdokumentation).
SupportedRelationship = Literal[
    "Bruder", "Cousin", "Cousine", "Enkel", "Enkelin", "Großmutter", "Großvater", "Kind",
    "Mutter", "Neffe", "Nichte", "Onkel", "Schwager", "Schwägerin", "Schwester",
    "Schwiegermutter", "Schwiegersohn", "Schwiegertochter", "Schwiegervater", "Sohn",
    "Stiefkind", "Stiefmutter", "Stiefvater", "Tante", "Tochter", "Urenkel", "Urenkelin",
    "Urgroßmutter", "Urgroßvater", "Vater",
]  # fmt: skip
# Lines 32–40 of the person's income, each its own ELSTER context.
SupportedIncomeKind = Literal[
    "wages",  # line 32, Bruttoarbeitslohn (with its Werbungskosten)
    "civil_pension",  # line 34, Versorgungsbezüge within the pay (with lines 34's other three)
    "pension",  # line 35, Renten (taxable part, Werbungskosten)
    "capital_tariff",  # line 37, Kapitalvermögen (tarifliche Einkommensteuer)
    "capital_flat",  # line 37, Kapitalerträge (Abgeltungsteuer)
    "other",  # line 38, übrige Einkünfte
    "benefits",  # line 39, Sozialleistungen / übrige Bezüge
    "training_aid",  # line 39, öffentliche Ausbildungshilfen
    "costs",  # line 40, Kosten zu allen Bezügen
]
_INCOME_EXTRAS: dict[str, frozenset[str]] = {
    "wages": frozenset({"costs"}),
    "civil_pension": frozenset({"costs", "basis", "start_year"}),
    "pension": frozenset({"taxable_part", "costs"}),
}


class DatePeriod(Schema):
    """A period within one year, as ELSTER's TT.MM-TT.MM fields take it; its text is
    `start/end` (the builder's form of a period)."""

    start: date
    end: date

    @model_validator(mode="after")
    def _forward(self) -> Self:
        if self.start > self.end or self.start.year != self.end.year:
            raise ValueError("a period runs forward within one year")
        return self

    def __str__(self) -> str:
        return f"{self.start.isoformat()}/{self.end.isoformat()}"


class SupportedIncomeRow(Schema):
    """One row of the supported person's income (lines 32–40): its period and amount always
    together (ERiC's rules 303001–304201); the extras only on the rows that have them."""

    kind: SupportedIncomeKind
    period: DatePeriod
    amount: Money
    costs: NonNegativeMoney | None = Field(default=None, exclude_if=lambda v: v is None)
    taxable_part: Money | None = Field(default=None, exclude_if=lambda v: v is None)
    basis: NonNegativeMoney | None = Field(default=None, exclude_if=lambda v: v is None)
    start_year: int | None = Field(default=None, ge=1900, le=2100, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def _extras(self) -> Self:
        given = {n for n in ("costs", "taxable_part", "basis", "start_year") if getattr(self, n)}
        if given - _INCOME_EXTRAS.get(self.kind, frozenset()):
            raise ValueError(f"{self.kind}: {', '.join(sorted(given))} not on this row")
        if self.kind == "costs" and self.amount < 0:
            raise ValueError("costs are never negative")
        if self.kind == "civil_pension" and (self.basis is None or self.start_year is None):
            raise ValueError("civil_pension: the basis and its year (rules 303141, 304351)")
        return self


class AssetsRow(Schema):
    """Line 29: the assets' value while above the limit, and that period (up to three)."""

    period: DatePeriod
    value: NonNegativeMoney


class Contribution(Schema):
    """Lines 46–49: what another person paid (their name and address are the identity's
    `contributors`, by position)."""

    period: DatePeriod
    amount: PositiveMoney
    health_insurance: NonNegativeMoney | None = Field(default=None, exclude_if=lambda v: v is None)
    sick_pay_share: NonNegativeMoney | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def _within(self) -> Self:
        if self.health_insurance is not None and self.health_insurance > self.amount:
            raise ValueError("the insurance is part of the amount (rule 100120004)")
        if self.sick_pay_share is not None and (
            self.health_insurance is None or self.sick_pay_share > self.health_insurance
        ):
            raise ValueError("the sick-pay share is part of the insurance (100120010, 100120022)")
        return self


# The yes/no boxes of a supported person with a period „falls Ja (wenn nicht ganzjährig)“.
SUPPORTED_PERIOD_BOXES = (
    "lived_in_household",  # line 23
    "kindergeld_claim",  # line 24
    "divorced_spouse",  # line 25
    "spouse_abroad",  # line 26
    "parent_of_young_child",  # line 27
    "public_means_cut",  # line 28
)
# Every yes/no box a person answers (D707 (3)); needs_declaration only for a person abroad.
SUPPORTED_BOXES = (
    *SUPPORTED_PERIOD_BOXES,
    "assets_above_limit",  # line 29
    "has_income",  # line 31
    "others_contributed",  # line 45
)


class SupportedPersonFact(Schema):
    """One supported person of a year (return_input kind supported_person, phase 12 D707): the
    answers that identify nobody; the person's name, numbers and addresses are the
    `filer_identity` row of subject supported_person. Every yes/no box is None until a person
    answers it (an open question, never proposed); a box's period and rows go only with its
    „Ja“ (ERiC's rules 100120069–100120091, 301210, 100120002, 301901)."""

    household_size: int | None = Field(default=None, ge=1, le=99)  # line 12
    country: str | None = Field(default=None, min_length=1, max_length=60)  # line 11; None: DE
    relationship: SupportedRelationship | None = None  # line 21
    lived_in_household: bool | None = None
    lived_in_household_period: DatePeriod | None = None
    kindergeld_claim: bool | None = None
    kindergeld_claim_period: DatePeriod | None = None
    divorced_spouse: bool | None = None
    divorced_spouse_period: DatePeriod | None = None
    spouse_abroad: bool | None = None
    spouse_abroad_period: DatePeriod | None = None
    parent_of_young_child: bool | None = None
    parent_of_young_child_period: DatePeriod | None = None
    public_means_cut: bool | None = None
    public_means_cut_period: DatePeriod | None = None
    assets_above_limit: bool | None = None
    assets: list[AssetsRow] = Field(default_factory=list, max_length=3)
    needs_declaration: bool | None = None  # line 30, a person abroad only
    has_income: bool | None = None
    income: list[SupportedIncomeRow] = Field(default_factory=list, max_length=12)
    # lines 41, 42: basic health and care insurance within the payments (D707 (5))
    health_insurance: NonNegativeMoney | None = None
    health_insurance_earmarked: bool = False
    sick_pay_share: NonNegativeMoney | None = None
    others_contributed: bool | None = None
    contributions: list[Contribution] = Field(default_factory=list, max_length=6)

    @model_validator(mode="after")
    def _with_yes(self) -> Self:
        problems = [
            f"{box}_period goes only with „Ja“"
            for box in SUPPORTED_PERIOD_BOXES
            if getattr(self, f"{box}_period") is not None and getattr(self, box) is not True
        ]
        for box, rows in (
            ("assets_above_limit", "assets"),
            ("has_income", "income"),
            ("others_contributed", "contributions"),
        ):
            if getattr(self, rows) and getattr(self, box) is not True:
                problems.append(f"{rows} go only with „Ja“ to {box}")
        if self.needs_declaration is not None and self.country is None:
            problems.append("needs_declaration is asked only for a person abroad")
        if self.sick_pay_share is not None and (
            self.health_insurance is None or self.sick_pay_share > self.health_insurance
        ):
            problems.append("the sick-pay share is part of the insurance (100190001, 100190010)")
        if self.health_insurance_earmarked and not self.health_insurance:
            problems.append("earmarked goes with the insurance (rule 100120100)")
        kinds = [r.kind for r in self.income]
        limits = (
            ("pension", 4),
            ("capital_tariff", 4),
            ("capital_flat", 4),
            ("training_aid", 6),
            ("costs", 6),
        )  # the schema's
        for kind, limit in limits:
            if kinds.count(kind) > limit:
                problems.append(f"at most {limit} rows of {kind}")
        if "civil_pension" in kinds and "wages" not in kinds:
            problems.append("civil_pension is within the wages: a wages row (rule 304311)")
        if problems:
            raise ValueError("; ".join(problems))
        return self


def maintenance_periods(value: Schema) -> list[DatePeriod]:
    """Every period of a supported person's or a maintenance payment's row (review fix 1:
    each lies in the row's tax year)."""
    if isinstance(value, MaintenancePaymentFact):
        return [value.support_period, value.payment_period]
    if isinstance(value, SupportedPersonFact):
        boxes = [getattr(value, f"{b}_period") for b in SUPPORTED_PERIOD_BOXES]
        rows = [*value.assets, *value.income, *value.contributions]
        return [p for p in boxes if p is not None] + [r.period for r in rows]
    return []


class MaintenancePaymentFact(Schema):
    """One maintenance payment period (return_input kind maintenance_payment, D707 (2)): the
    person it went to (their first `supported_person` row), the support period, the period
    from the first to the last payment and the amount. Cash does not count (marked, it is a
    gap and not placed)."""

    supported_person_id: UUID
    support_period: DatePeriod  # line 13
    payment_period: DatePeriod  # line 14
    amount: PositiveMoney  # line 15
    cash: bool = False


class MaintenanceMeansFact(Schema):
    """The Opfergrenze block (return_input kind maintenance_means, one per household and year,
    D707 (6'), Q-O439 (a)): the household's own tax-free receipts and the income tax (with
    church tax and Soli) paid and refunded in the year. The tax lines are proposed from the
    booked Finanzamt lines (`allocation_ids` names them) and confirmed by saving the row."""

    training_aid: Money | None = None  # line 4
    social_benefits: Money | None = None  # line 5
    other_receipts: NonNegativeMoney | None = None  # line 6
    tax_paid: NonNegativeMoney  # line 7
    tax_refunded: NonNegativeMoney  # line 8
    tax_free_label: str | None = Field(default=None, min_length=1, max_length=120)  # line 9
    tax_free_amount: Money | None = None
    allocation_ids: list[UUID] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def _together(self) -> Self:
        if (self.tax_free_label is None) != (self.tax_free_amount is None):
            raise ValueError("line 9: the label and the amount together (rule 61)")
        return self


ReturnInputValue = (
    WageCertificate
    | Payslip
    | CommuteFact
    | HomeOfficeFact
    | WorkRoomFact
    | EquipmentFact
    | TelecomFact
    | AssociationFact
    | TrainingFact
    | OtherExpenseFact
    | OtherInsuranceFact
    | ReplacementFact
    | VorsorgeOverride
    | ChildFact
    | ChildcareFact
    | HouseholdServicesFact
    | SpecialExpenseFact
    | NoPayFact
    | BusinessTripFact
    | SupportedPersonFact
    | MaintenancePaymentFact
    | MaintenanceMeansFact
)

R = ReturnInputKind
RETURN_INPUT_VALUES: dict[ReturnInputKind, type[Schema]] = {
    R.WAGE_CERTIFICATE: WageCertificate,
    R.PAYSLIP: Payslip,
    R.COMMUTE: CommuteFact,
    R.HOME_OFFICE: HomeOfficeFact,
    R.WORK_ROOM: WorkRoomFact,
    R.WORK_EQUIPMENT: EquipmentFact,
    R.TELECOM: TelecomFact,
    R.PROFESSIONAL_ASSOCIATION: AssociationFact,
    R.TRAINING: TrainingFact,
    R.OTHER_EXPENSE: OtherExpenseFact,
    R.OTHER_INSURANCE: OtherInsuranceFact,
    R.REPLACEMENT_INCOME: ReplacementFact,
    R.VORSORGE_OVERRIDE: VorsorgeOverride,
    R.CHILD: ChildFact,
    R.CHILDCARE_COST: ChildcareFact,
    R.HOUSEHOLD_SERVICES: HouseholdServicesFact,
    R.SPECIAL_EXPENSE: SpecialExpenseFact,
    R.NO_PAY: NoPayFact,
    R.BUSINESS_TRIP: BusinessTripFact,
    R.SUPPORTED_PERSON: SupportedPersonFact,
    R.MAINTENANCE_PAYMENT: MaintenancePaymentFact,
    R.MAINTENANCE_MEANS: MaintenanceMeansFact,
}
# A document required: the certificate and the payslip are their documents (D96, D105).
DOCUMENT_REQUIRED = frozenset({R.WAGE_CERTIFICATE, R.PAYSLIP})
del R


def return_value_by_kind(data: Any) -> Any:
    """Parse `value` by `kind`: several kinds share a shape ({amount}), so a plain union would
    guess. Used by ReturnInputCreate and the return_input_recorded payloads."""
    if isinstance(data, dict) and isinstance(data.get("value"), dict):
        try:
            model = RETURN_INPUT_VALUES[ReturnInputKind(data.get("kind"))]
        except ValueError:
            return data  # an unknown kind fails on its own field
        return data | {"value": model.model_validate(data["value"])}
    return data


# Decimal fields of a value that are not money (they never enter an event's amounts).
_NOT_MONEY = frozenset({"child_allowance_count", "room_m2", "home_m2"})


def return_input_amounts(value: Schema) -> dict[str, Decimal]:
    """The money fields of a return input value, by name, for the event payload (§6): a
    payslip's pairs as "gross.month" / "gross.ytd"; None (an unread ytd, an account fee left to
    the flat) is left out. Never a label, an employer, a date or a share."""
    amounts: dict[str, Decimal] = {}
    for name in type(value).model_fields:
        v = getattr(value, name)
        if isinstance(v, Decimal) and name not in _NOT_MONEY:
            amounts[name] = v
        elif isinstance(v, MonthAndYtd):
            amounts[f"{name}.month"] = v.month
            if v.ytd is not None:
                amounts[f"{name}.ytd"] = v.ytd
    if isinstance(value, BusinessTripFact):  # D398: the trip's costs by kind
        for kind in ("fare", "hotel", "other"):
            total = sum((c.amount for c in value.costs if c.kind == kind), Decimal("0"))
            if total:
                amounts[f"costs.{kind}"] = total
    return amounts


def carried_allowed(kind: ReturnInputKind, value: Schema) -> bool:
    """Whether a row of this kind may be confirmed from last year's (D110): the yearly kinds,
    and of work_equipment only a subscription (a yearly item); never a spanning item or a
    year's document."""
    if kind in NOT_CARRIED_KINDS or kind is ReturnInputKind.CHILD:
        return False
    if kind is ReturnInputKind.WORK_EQUIPMENT:
        return isinstance(value, EquipmentFact) and value.item_class == "subscription"
    return True


# What a booked proposal stands for (phase 10 §7.8 (a), D293); schemas/booked_inputs.py re-exports
# it. Kept here so a row's create body can name the proposal it was taken from.
BookedGroup = Literal["benefit", "donation", "childcare", "household_services"]


class ProposalOrigin(Schema):
    """What a booked proposal's card showed when „Übernehmen“ was pressed (D293 review): its
    group, the allocations it summed and its difference. Never stored: `create_input` recomputes
    the year's proposals under the workspace lock and refuses the row (409
    return_input.proposal_stale) unless one of them still matches exactly, so a card posted
    twice, or after the bookings or rows changed, cannot count a sum twice."""

    group: BookedGroup
    allocation_ids: list[UUID] = Field(min_length=1)
    difference: NonNegativeMoney


class ReturnInputCreate(Schema):
    """One return input row as written. A correction is a new row with supersedes_id (a current
    row of the same kind and year, and the same owner); withdrawn = true ends it. Rows are
    never changed."""

    owner_id: UUID | None = None  # None exactly for the household kinds
    kind: ReturnInputKind
    tax_year: TaxYear  # the year; for a spanning kind the first year it counts
    document_id: UUID | None = None
    value: ReturnInputValue
    note: str | None = Field(default=None, max_length=500)
    supersedes_id: UUID | None = None
    carried_from_id: UUID | None = None  # D110: the Y−1 row this one was confirmed from
    withdrawn: bool = False
    # Sent by a booked proposal's card only; checked, never stored (create_input leaves it out).
    from_proposal: ProposalOrigin | None = Field(default=None, exclude_if=lambda v: v is None)
    # Phase 11 §11 (D675): the deduction candidate (its stable key) this row confirms. Checked
    # and recorded on the candidate under the workspace lock, never stored on the row.
    from_candidate: UUID | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="before")
    @classmethod
    def _value_by_kind(cls, data: Any) -> Any:
        return return_value_by_kind(data)

    @model_validator(mode="after")
    def _scope(self) -> Self:
        k = self.kind
        problems = []
        if type(self.value) is not RETURN_INPUT_VALUES[k]:
            problems.append("value does not match the kind")
        if (self.owner_id is None) != (k in HOUSEHOLD_KINDS):
            problems.append("owner_id is set exactly for the owner kinds")
        if k in DOCUMENT_REQUIRED and self.document_id is None:
            problems.append("a certificate or payslip row needs its document")
        if k is ReturnInputKind.NO_PAY and self.document_id is not None:
            problems.append("a „Kein Arbeitslohn“ row has no document (D195)")
        if self.withdrawn and self.supersedes_id is None:
            problems.append("a withdrawal supersedes the row it withdraws")
        if self.from_candidate is not None and (self.from_proposal is not None or self.withdrawn):
            problems.append("a row confirms one candidate or one proposal, never a withdrawal")
        v = self.value
        if isinstance(v, WageCertificate) and v.period_from.year != self.tax_year:
            problems.append("the certificate's period lies in tax_year")
        if isinstance(v, Payslip) and v.period_month.year != self.tax_year:
            problems.append("the payslip's month lies in tax_year")
        if isinstance(v, CommuteFact) and v.period_from.year != self.tax_year:
            problems.append("the route's period lies in tax_year")
        if any(p.start.year != self.tax_year for p in maintenance_periods(v)):
            problems.append("every period of Anlage Unterhalt lies in tax_year")
        if problems:
            raise ValueError(f"{RETURN_INPUT_SCOPE_INVALID}: {'; '.join(problems)}")
        if self.carried_from_id is not None and not carried_allowed(k, self.value):
            raise ValueError(
                f"{RETURN_INPUT_CARRIED_FROM_INVALID}: only a yearly kind is confirmed from last"
                " year's row (never a document, a child or an item with a useful life)"
            )
        return self


class ReturnInputFact(ReturnInputCreate):
    """A stored row as the rules see it (every row of the history, as TaxInputFact)."""

    id: UUID


class ReturnInput(ReturnInputFact):
    """API read model."""

    workspace_id: UUID
    recorded_at: datetime
    recorded_by: UUID | None = None


class ReturnInputEvidenceValue(Schema):
    """One value of the pre-fill a row was applied from: where the document states it (page
    and quote, when the model cited one) and what the user did with it on apply."""

    field: str  # the proposal's field name, e.g. "value.gross" or "value.gross.ytd"
    page: int | None = Field(default=None, ge=1)
    quote: str | None = None
    decision: Literal["accepted", "edited", "cleared", "skipped"] | None = None


class ReturnInputEvidence(Schema):
    """GET /return-inputs/{id}/evidence: the row's Beleg and, when the row was applied from a
    pre-fill proposal, each value's page and quote (read-only, gap 3). `scrubbed` says the
    proposal's values were removed 90 days after the decision (phase 2 D19), so only the Beleg
    is left; `values` is then empty."""

    return_input_id: UUID
    document_id: UUID | None = None
    opens_inline: bool = False  # the original opens in the browser (#page= works)
    proposal_id: UUID | None = None
    decided_at: datetime | None = None
    scrubbed: bool = False
    values: list[ReturnInputEvidenceValue] = Field(default_factory=list)


class OwnerReturnFacts(Schema):
    """Everything draft_n and vorsorge read for one owner and year: the owner's rows (yearly
    kinds of the year, spanning kinds up to it), the expected-pay row as the last fallback,
    and the owner's church tax flag (anlage_n.church_mismatch)."""

    owner_id: UUID
    church_tax: bool = False
    inputs: list[ReturnInputFact] = Field(default_factory=list)
    expected_gross_pay: IncomeInputFact | None = None
    # Phase 10 §7.46 (2) (review of PR #1043): the bookings the owner's trips name that are no
    # current „Dienstreisen“ line any more (re-categorised, or their successor is not one);
    # their costs count nothing and the trip says so (anlage_n.trip_booking_gone). Set by
    # services/return_inputs.owner_facts, which also points the trips at the current rows.
    trip_bookings_gone: list[UUID] = Field(default_factory=list)

    @model_validator(mode="after")
    def _owner(self) -> Self:
        if any(i.owner_id != self.owner_id for i in self.inputs):
            raise ValueError("every input is the owner's own (no household kind)")
        if self.expected_gross_pay is not None and (
            self.expected_gross_pay.owner_id != self.owner_id
        ):
            raise ValueError("the expected-pay row is the owner's")
        return self


class BookedBenefit(Schema):
    """A confirmed `hh_wage_replacement` allocation on a private account (phase 6 D159
    amended (8)), as rules/tax/anlage_n/booked_benefits reads it. Internal to the rule: no
    response carries it, since `text` is the line's payee and purpose; the warning it yields
    carries the year, amounts, an owner id and a benefit code only.

    `amount` is signed (a payment back lowers the year's sum); `owner_ids` are the account's
    current owners, and only an account with exactly one names the benefit's owner."""

    allocation_id: UUID
    booking_date: date
    amount: Money
    text: str = ""
    owner_ids: list[UUID] = Field(default_factory=list)


# --- The questionnaire (D110, §4.2) ----------------------------------------------------

QuestionScope = Literal["owner", "household", "property"]
# The topics of Eure Angaben (schemas.tax_guide.GuideTopicKind says the same).
QuestionTopic = Literal[
    "couple", "pay", "work_costs", "insurance", "benefits", "children", "household"
]
QUESTION_KEY_PATTERN = r"^(owner|household|property)\.[a-z0-9_]{1,52}$"
CHOICE_CODE_PATTERN = r"^[a-z0-9_]{1,32}$"


class Choice(Schema):
    code: str = Field(pattern=CHOICE_CODE_PATTERN)
    label_de: str = Field(min_length=1)


class QuestionTarget(Schema):
    """What a "yes" leads to: rows of a return_input or tax_input kind, or a reminder printed on
    the Gesamt card and the sheet. value_match selects the target rows by their value's coded
    fields (e.g. {"item_class": "subscription"}, {"expense_class": "account_fee"}), so two
    questions can share one kind (spec §7 addition, 10 Nov 2026)."""

    kind: Literal["return_input", "tax_input", "reminder"]
    input_kind: ReturnInputKind | TaxInputKind | None = None
    value_match: dict[str, str] = Field(default_factory=dict)
    reminder_de: str | None = None

    @model_validator(mode="after")
    def _shape(self) -> Self:
        if self.kind == "reminder":
            if not self.reminder_de or self.input_kind is not None or self.value_match:
                raise ValueError("a reminder has its sentence and no input kind")
        else:
            expected = ReturnInputKind if self.kind == "return_input" else TaxInputKind
            if not isinstance(self.input_kind, expected) or self.reminder_de is not None:
                raise ValueError(f"a {self.kind} target names a {expected.__name__} member")
        return self


class Question(Schema):
    key: str = Field(pattern=QUESTION_KEY_PATTERN)  # stable across years
    section: Literal["einkommen", "werbungskosten", "haushalt", "kinder", "immobilie"]
    scope: QuestionScope
    question_de: str = Field(min_length=1)
    why_de: str = Field(min_length=1)
    answer_type: Literal["yes_no", "choice", "facts"]
    choices: list[Choice] | None = None
    targets: list[QuestionTarget] = Field(default_factory=list)
    carry_forward: Literal["copy", "reconfirm", "none"]
    default_answer: Literal["yes", "no"] | None = None
    # The topic of Eure Angaben it is asked in (phase 10 §7.8 (b), D294): every owner and
    # household question names one, a property question none (its slot is the property's).
    topic: QuestionTopic | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        problems = []
        if self.key.split(".", 1)[0] != self.scope:
            problems.append("the key starts with its scope")
        if (self.topic is None) != (self.scope == "property"):
            problems.append("an owner or household question names its topic, a property one none")
        if self.answer_type == "choice" and not self.choices:
            problems.append("a choice question lists its choices")
        if self.answer_type == "yes_no" and self.choices:
            problems.append("a yes/no question has no choices")
        if self.choices and len({c.code for c in self.choices}) != len(self.choices):
            problems.append("choice codes are unique")
        for t in self.targets:
            if t.kind == "tax_input" and self.scope != "property":
                problems.append("a tax_input target belongs to a property question")
            if t.kind == "return_input":
                household = t.input_kind in HOUSEHOLD_KINDS
                if household != (self.scope == "household"):
                    problems.append(f"{t.input_kind}: its scope is the question's")
        if self.carry_forward != "none" and not any(t.kind != "reminder" for t in self.targets):
            problems.append("only a question with rows carries forward")
        if problems:
            raise ValueError(f"{self.key}: {'; '.join(problems)}")
        return self


class Questionnaire(Schema):
    """The year's questions (rules/tax/questionnaire/<year>.yaml). reused_from: set by
    registry.questionnaire when the year has no file of its own (D81's fallback); the screen
    then shows questionnaire_provisional."""

    tax_year: TaxYear
    version: str = Field(min_length=1)
    reused_from: TaxYear | None = None
    questions: list[Question] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique(self) -> Self:
        keys = [q.key for q in self.questions]
        if len(set(keys)) != len(keys):
            raise ValueError("question keys are unique")
        if self.reused_from is not None and self.reused_from >= self.tax_year:
            raise ValueError("reused_from is an earlier year")
        return self

    def question(self, key: str) -> Question | None:
        return next((q for q in self.questions if q.key == key), None)


class QuestionnaireAnswerCreate(Schema):
    """One answer (D110). No free-text column: choice is a coded option. The question's scope
    decides which id is set (owner. → owner_id, property. → property_id, household. → none);
    the service checks the key against the year's file."""

    question_key: str = Field(pattern=QUESTION_KEY_PATTERN, max_length=64)
    tax_year: TaxYear
    owner_id: UUID | None = None
    property_id: UUID | None = None
    answer: QuestionnaireAnswerValue
    choice: str | None = Field(default=None, pattern=CHOICE_CODE_PATTERN)
    supersedes_id: UUID | None = None
    carried_from_id: UUID | None = None
    withdrawn: bool = False

    @model_validator(mode="after")
    def _scope(self) -> Self:
        scope = self.question_key.split(".", 1)[0]
        problems = []
        if (self.owner_id is not None) != (scope == "owner"):
            problems.append("owner_id is set exactly for an owner question")
        if (self.property_id is not None) != (scope == "property"):
            problems.append("property_id is set exactly for a property question")
        if self.withdrawn and self.supersedes_id is None:
            problems.append("a withdrawal supersedes the answer it withdraws")
        if problems:
            raise ValueError(f"{QUESTIONNAIRE_SCOPE_INVALID}: {'; '.join(problems)}")
        return self


class QuestionnaireAnswer(QuestionnaireAnswerCreate):
    id: UUID
    workspace_id: UUID
    recorded_at: datetime
    recorded_by: UUID | None = None


class QuestionPrefill(Schema):
    """One answer slot of the year with what last year leaves (§5.11). proposed_answer is the
    prior answer carried, or the question's default_answer when there is none (spec §7
    addition, 10 Nov 2026)."""

    key: str = Field(pattern=QUESTION_KEY_PATTERN)
    scope: QuestionScope
    owner_id: UUID | None = None
    property_id: UUID | None = None
    prior_answer: QuestionnaireAnswer | None = None
    proposed_answer: Literal["yes", "no"] | None = None
    proposed_rows: list[ReturnInputCreate | TaxInputCreate] = Field(default_factory=list)
    reconfirm_rows: list[ReturnInputFact] = Field(default_factory=list)


class OpenQuestion(Schema):
    key: str = Field(pattern=QUESTION_KEY_PATTERN)
    scope: QuestionScope
    owner_id: UUID | None = None
    property_id: UUID | None = None


class QuestionnaireProgress(Schema):
    answered: int = Field(ge=0)
    total: int = Field(ge=0)
    open: list[OpenQuestion] = Field(default_factory=list)

    @model_validator(mode="after")
    def _counts(self) -> Self:
        if self.answered + len(self.open) != self.total:
            raise ValueError("answered + open = total slots")
        return self


# --- Rule results (§5) -----------------------------------------------------------------

# The itemised Werbungskosten by block (§5.2–5.6), as the rules computed them: each block's
# `amount` is the figure the rule returned, its other fields the inputs and intermediate values
# that rule used, so the screen can explain the amount without computing it. The blocks' amounts
# add up to AnlageNDraft.wk_itemised. A block is None when the owner has no row of its kind.


class CommuteRouteDetail(Schema):
    """One route as typed, with its part of the Pauschale (§5.2): the car km and the other km
    (Sammelbeförderung, Bus, Bahn, Rad) each × days × rate, to the cent."""

    input_id: UUID
    workplace_label: str
    days: int = Field(ge=0)
    km: int = Field(ge=1)
    km_car: int = Field(ge=0)
    km_rest: int = Field(ge=0)  # km_collective + km_other
    pauschale_car: NonNegativeMoney
    pauschale_rest: NonNegativeMoney
    public_transport_costs: NonNegativeMoney | None = None


class CommuteComponent(Schema):
    """§5.2: the routes' Pauschale (the non-car part capped), the tickets when higher, minus
    the employer's tax-free and flat-taxed commute benefits, floored at 0."""

    amount: NonNegativeMoney  # the deductible part
    routes: list[CommuteRouteDetail] = Field(default_factory=list)
    rates: list[CommuteRateTier] = Field(default_factory=list)
    pauschale_car: NonNegativeMoney
    pauschale_rest: NonNegativeMoney
    cap_non_car: NonNegativeMoney
    rest_capped: bool  # the non-car part was cut to cap_non_car
    public_transport_costs: NonNegativeMoney
    public_transport_used: bool  # the tickets replaced the Pauschale
    total: NonNegativeMoney  # before the employer's benefits
    employer_offset: NonNegativeMoney


class HomeOfficeComponent(Schema):
    """§5.3: (days_other_workplace + days_no_other_workplace) × day_rate, at most cap."""

    amount: NonNegativeMoney
    input_id: UUID  # the return_input row the block reads
    days_other_workplace: int = Field(ge=0)
    days_no_other_workplace: int = Field(ge=0)
    day_rate: NonNegativeMoney
    full: NonNegativeMoney  # days × day_rate before the cap
    cap: NonNegativeMoney
    capped: bool


class WorkRoomComponent(Schema):
    """§5.4: the flat rate (a twelfth per month) against the room's share of the costs."""

    amount: NonNegativeMoney
    input_id: UUID  # the return_input row the block reads
    months: int = Field(ge=1, le=12)
    actual: NonNegativeMoney
    flat: NonNegativeMoney
    method: Literal["actual", "flat"]
    prefer: Literal["flat", "actual"] | None = None


class EquipmentItemDetail(Schema):
    """§5.5: one item's amount in the year. method `full`: the base in the purchase year only
    (a subscription, a low-value item, a class written off at once); `depreciated`: the base
    over `life_months` from the purchase month, `months_in_year` of them in this year."""

    input_id: UUID
    label: str
    item_class: ItemClass
    bought_year: TaxYear
    professional_share: Fraction
    gross: NonNegativeMoney
    base: NonNegativeMoney  # gross × professional share
    method: Literal["full", "depreciated"]
    life_months: int | None = Field(default=None, ge=1)
    months_in_year: int = Field(ge=0, le=12)
    disposed: bool = False  # disposed of in or before this year
    amount: NonNegativeMoney


class EquipmentComponent(Schema):
    amount: NonNegativeMoney
    items: list[EquipmentItemDetail] = Field(default_factory=list)


class TelecomComponent(Schema):
    """§5.5: flat rule min(bills × 20 %, 20 € × months) − reimbursement, or custom share
    bills × share − reimbursement (no 20 € cap), floored at 0."""

    amount: NonNegativeMoney
    input_id: UUID  # the return_input row the block reads
    bills_year: NonNegativeMoney
    share: Share
    share_amount: NonNegativeMoney  # bills × share, to the cent
    months: int = Field(ge=1, le=12)
    cap_monthly: NonNegativeMoney | None = None
    cap: NonNegativeMoney | None = None  # cap_monthly × months (None when custom_share)
    custom_share: bool = False
    employer_reimbursed: NonNegativeMoney


class TripDetail(Schema):
    """One business trip as rules/tax/anlage_n/trips.py computed it (D399, §16.3)."""

    input_id: UUID
    label: str
    reimbursement: Literal["full", "partial", "none"]
    first_day: date | None = None
    last_day: date | None = None
    abroad: bool = False
    fares: NonNegativeMoney
    hotel: NonNegativeMoney  # Σ hotel costs as paid
    breakfast_cut: NonNegativeMoney  # breakfasts × share × full-day rate
    lodging: NonNegativeMoney  # max(0, hotel − cut) with a hotel cost, else 0
    other: NonNegativeMoney
    full_days: int = Field(ge=0)  # 24 hours away (28 € in 2026)
    travel_days: int = Field(ge=0, le=2)  # arrival and departure day of a trip with a night
    day_trip_days: int = Field(ge=0, le=1)  # one day of more than 8 hours
    meals: NonNegativeMoney  # the Pauschalen, after a provided breakfast's cut
    total: NonNegativeMoney  # fares + lodging + other + meals
    reimbursed: NonNegativeMoney  # what was paid back, as received (§16.9: not capped)
    deductible: NonNegativeMoney  # max(0, total − reimbursed), never netted across trips

    @model_validator(mode="after")
    def _arithmetic(self) -> Self:
        if self.total != self.fares + self.lodging + self.other + self.meals:
            raise ValueError("total = fares + lodging + other + meals")
        if self.deductible != max(Decimal("0"), self.total - self.reimbursed):
            raise ValueError("deductible = max(0, total − reimbursed)")
        return self


class TripsComponent(Schema):
    """D399: the year's business trips; amount = Σ deductible."""

    amount: NonNegativeMoney
    trips: list[TripDetail] = Field(default_factory=list)


class AmountItem(Schema):
    """One typed row of a sum block (dues, training, other)."""

    input_id: UUID
    label: str
    amount: NonNegativeMoney
    is_union: bool = False  # dues: a union (beside the Pauschbetrag from 2026)
    flat: bool = False  # other: the account fee's flat amount, none typed


class SumComponent(Schema):
    amount: NonNegativeMoney  # Σ items
    items: list[AmountItem] = Field(default_factory=list)


class WerbungskostenComponents(Schema):
    commute: CommuteComponent | None = None
    home_office: HomeOfficeComponent | None = None
    work_room: WorkRoomComponent | None = None
    equipment: EquipmentComponent | None = None
    telecom: TelecomComponent | None = None
    dues: SumComponent | None = None
    training: SumComponent | None = None
    other: SumComponent | None = None
    trips: TripsComponent | None = None  # D399

    def total(self) -> Decimal:
        blocks = (
            self.commute,
            self.home_office,
            self.work_room,
            self.equipment,
            self.telecom,
            self.dues,
            self.training,
            self.other,
            self.trips,
        )
        return sum((b.amount for b in blocks if b is not None), Decimal("0"))


class AnlageNDraft(Schema):
    """One owner's Anlage N for one year (§5.6). status: certified (from certificates),
    estimate (payslip projection or expected pay), none (no pay source; gross_source
    declared_none when the owner said „Kein Arbeitslohn“ for the year, D195)."""

    owner_id: UUID
    tax_year: TaxYear
    status: Literal["certified", "estimate", "none"]
    gross_source: Literal["certificate", "payslip", "expected", "declared_none"] | None = None
    lines: list[DraftLine] = Field(default_factory=list)
    gross: NonNegativeMoney
    wk_itemised: NonNegativeMoney
    wk_union: NonNegativeMoney = _ZERO
    wk_allowance: NonNegativeMoney
    wk_applied: NonNegativeMoney
    result: Money
    replacement_benefits: NonNegativeMoney = _ZERO  # Σ Nr. 15 (Z20)
    warnings: list[DraftWarning] = Field(default_factory=list)
    sources: list[SourceRef] = Field(default_factory=list)
    form: RuleSetStamp
    components: WerbungskostenComponents = Field(default_factory=WerbungskostenComponents)

    @model_validator(mode="after")
    def _arithmetic(self) -> Self:
        if self.result != self.gross - self.wk_applied:
            raise ValueError("result = gross − wk_applied")
        if self.components.total() != self.wk_itemised:
            raise ValueError("Σ components = wk_itemised")
        if (self.status == "none") != (self.gross_source in (None, "declared_none")):
            raise ValueError("a draft with pay names its source, one without pay none or D195's")
        return self


class VorsorgeResult(Schema):
    owner_id: UUID
    pension: NonNegativeMoney
    health_care_basis: NonNegativeMoney
    other: NonNegativeMoney
    deductible: NonNegativeMoney
    source: Literal["certificate", "payslip", "override", "expected", "none"]
    sources: list[SourceRef] = Field(default_factory=list)

    @model_validator(mode="after")
    def _sum(self) -> Self:
        if self.deductible != self.pension + self.health_care_basis + self.other:
            raise ValueError("deductible = pension + health_care_basis + other")
        return self


class OwnerEmployment(Schema):
    """What phase 4's zvE estimate takes from 4b per owner (D98). declared_none: the owner said
    „Kein Arbeitslohn“ for the year (D195), so gross 0 replaces any expected pay."""

    owner_id: UUID
    gross: NonNegativeMoney
    gross_source: Literal["certificate", "payslip", "expected", "declared_none"]
    wk_applied: NonNegativeMoney
    vorsorge: NonNegativeMoney
    sources: list[SourceRef] = Field(default_factory=list)


class ProgressionInfo(Schema):
    """§32b (D102): the special rate is income_tax(zvE + L) ÷ (zvE + L), truncated to four
    decimals of the percentage (six of the fraction, H 32b EStH 2025 Fall B: 6,8648 %), and
    applied to the zvE with the tax floored to whole euros."""

    benefits: NonNegativeMoney  # L after the §32b Abs. 2 reduction
    allowance_unused: NonNegativeMoney  # the Pauschbetrag part not used against pay
    rate: Rate
    fictitious_zve: NonNegativeMoney  # zvE + L
    fictitious_tax: NonNegativeMoney  # income_tax(zvE + L)


class ChildrenResult(Schema):
    months: int = Field(ge=0)  # Σ months over the children
    kindergeld: NonNegativeMoney
    allowances: NonNegativeMoney
    saving: Money  # est_without − est_with
    favourable: Literal["kindergeld", "allowances"]


class AssessedTax(Schema):
    """§5.10: the tax as assessed. est = est_with + kindergeld when the allowances win, else
    est_without; Soli and church tax on est_with minus the §35a credit (§51a Abs. 2 S. 1)."""

    zve: NonNegativeMoney
    zve_after_allowances: NonNegativeMoney
    est_without: NonNegativeMoney
    est_with: NonNegativeMoney
    est: NonNegativeMoney
    credit_35a: NonNegativeMoney = _ZERO
    est_final: NonNegativeMoney
    progression: ProgressionInfo | None = None
    children: ChildrenResult | None = None
    soli: NonNegativeMoney
    church: NonNegativeMoney
    total: NonNegativeMoney

    @model_validator(mode="after")
    def _arithmetic(self) -> Self:
        if self.est_final != self.est - self.credit_35a:
            raise ValueError("est_final = est − credit_35a")
        if self.total != self.est_final + self.soli + self.church:
            raise ValueError("total = est_final + soli + church")
        return self


class FilingCheck(Schema):
    """§46 Abs. 2 EStG. deadline: 31 July of the following year (§149 Abs. 2 S. 1 AO), moved
    to the next working day when that is a Saturday, Sunday or a nationwide public holiday
    (§108 Abs. 3 AO); computed by rule, never typed. Regional holidays are not considered."""

    required: bool
    reasons: list[str] = Field(default_factory=list)
    deadline: date


TaxClass = Literal["i", "ii", "iii", "iv", "iv_factor", "v", "vi"]  # owner.tax_class's codes


class OwnerIncome(Schema):
    owner_id: UUID
    result: Money  # the Anlage N result
    status: Literal["certified", "estimate", "none"]
    # The Steuerklasse for the Gesamt card's sentence only (Q-O18): it changes no figure. From
    # the latest confirmed certificate (else payslip) outside class VI, else the year's
    # owner.tax_class answer, else none.
    tax_class: TaxClass | None = None
    tax_class_source: Literal["certificate", "payslip", "questionnaire"] | None = None
    # „Kein Arbeitslohn in <Jahr>“ (D195): status none because the owner said so, not because
    # no pay was entered; sources then name the marker row
    no_pay_declared: bool = False
    sources: list[SourceRef] = Field(default_factory=list)  # the Anlage N lines' rows


class PropertyIncome(Schema):
    property_id: UUID
    result: Money  # the Anlage V result
    sources: list[SourceRef] = Field(default_factory=list)  # the estimate sets the property


class Withheld(Schema):
    income_tax: NonNegativeMoney = _ZERO
    soli: NonNegativeMoney = _ZERO
    church_tax: NonNegativeMoney = _ZERO
    total: NonNegativeMoney = _ZERO

    @model_validator(mode="after")
    def _sum(self) -> Self:
        if self.total != self.income_tax + self.soli + self.church_tax:
            raise ValueError("total = income_tax + soli + church_tax")
        return self


class MissingItem(Schema):
    """Something the estimate still waits for: an open question slot, a document, or a
    benefit letter answered "yes, pending"."""

    kind: Literal["question", "document", "benefit_letter"]
    key: str | None = None  # the question key, or the return input kind
    owner_id: UUID | None = None
    property_id: UUID | None = None


class ChildMonthsDetail(Schema):
    """One child's months in the year (D109), with the birth month only: never the day."""

    born_month: str = Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")  # YYYY-MM
    months: int = Field(ge=0, le=12)


class EstimateLineSources(Schema):
    """What each line of the whole-return estimate came from, so the Gesamt card opens the
    sources line by line (ReturnEstimate.sources stays their union). The Anlage N and V lines
    carry theirs on OwnerIncome and PropertyIncome."""

    vorsorge: list[SourceRef] = Field(default_factory=list)
    church_tax_paid: list[SourceRef] = Field(default_factory=list)
    donations: list[SourceRef] = Field(default_factory=list)
    childcare: list[SourceRef] = Field(default_factory=list)
    special_allowance: list[SourceRef] = Field(default_factory=list)
    # the income tax with the Progressionsvorbehalt: tariff, rule set and the benefits' rows
    income_tax: list[SourceRef] = Field(default_factory=list)
    children: list[SourceRef] = Field(default_factory=list)
    credit_35a: list[SourceRef] = Field(default_factory=list)
    # Soli and church tax: the tariff
    surcharges: list[SourceRef] = Field(default_factory=list)
    withheld: list[SourceRef] = Field(default_factory=list)


class ReturnEstimate(Schema):
    """The whole-return estimate (§5.8, D101). result = assessed.total − withheld.total:
    positive is a back-payment, negative a refund."""

    tax_year: TaxYear
    status: Literal["estimate", "certified"]
    income_n: list[OwnerIncome] = Field(default_factory=list)
    income_v: list[PropertyIncome] = Field(default_factory=list)
    total_income: Money
    vorsorge_total: NonNegativeMoney
    church_tax_paid: NonNegativeMoney = _ZERO
    donations: NonNegativeMoney = _ZERO
    childcare: NonNegativeMoney = _ZERO
    special_expenses: NonNegativeMoney
    # The Sonderausgaben-Pauschbetrag (§10c, joint) and whether it counted instead of the
    # church tax paid and the donations (they were below it): labels for the screen only.
    special_allowance: NonNegativeMoney = _ZERO
    special_allowance_used: bool = False
    # The household's zumutbare Belastung (§33 Abs. 3) over total_income: a reminder figure
    # for the außergewöhnliche Belastungen the estimate does not model, never subtracted
    # (D95, D112). None when the tariff carries no bands.
    extraordinary_threshold: NonNegativeMoney | None = None
    zve: NonNegativeMoney
    assessed: AssessedTax
    withheld: Withheld
    result: Money
    filing_required: FilingCheck
    questionnaire: QuestionnaireProgress
    missing: list[MissingItem] = Field(default_factory=list)
    not_modelled: list[str] = Field(default_factory=list)
    reminders: list[str] = Field(default_factory=list)
    warnings: list[DraftWarning] = Field(default_factory=list)
    tariff: TariffStamp
    sources: list[SourceRef] = Field(default_factory=list)  # every line's sources, once each
    line_sources: EstimateLineSources = Field(default_factory=EstimateLineSources)
    # the household's children with their months in the year, in the household's order
    children: list[ChildMonthsDetail] = Field(default_factory=list)

    @model_validator(mode="after")
    def _arithmetic(self) -> Self:
        problems = []
        parts = sum((i.result for i in self.income_n), _ZERO) + sum(
            (i.result for i in self.income_v), _ZERO
        )
        if (self.income_n or self.income_v) and parts != self.total_income:
            problems.append("total_income = Σ Anlage N + Σ Anlage V results")
        if self.result != self.assessed.total - self.withheld.total:
            problems.append("result = assessed.total − withheld.total")
        if self.assessed.zve != self.zve:
            problems.append("the assessed zvE is the estimate's")
        if problems:
            raise ValueError("; ".join(problems))
        return self
