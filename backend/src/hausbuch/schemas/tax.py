"""Phase 3: the tax year (docs/phases/phase-3.md §4.1, §5, §7).

Three groups:
- The rule set as data (RuleSet, FormMapping, FormLine): loaded from
  rules/tax/rulesets/<year>.yaml (D53). Form lines are keyed by a stable Hausbuch line code;
  the Zeile and the ELSTER Kennzahl belong to one form year.
- Tax inputs (D58): the user's tax decisions and verified certificate figures, one append-only
  table `tax_input` (migration 0013) with a typed `value` per kind.
- Facts and results of the pure rules in hausbuch.rules.tax (§5) and the draft they assemble
  (AnlageVDraft, §5.11). No tenant name, IBAN or purpose text appears in any of them (D5): a
  counterparty is at most a masked IBAN.

Sign conventions (shared by every rule and fixture):
- An allocation's amount is signed like its transaction: income positive, costs negative.
- An income line's amount is the signed sum of its allocations (a refund to a tenant reduces
  it); a cost line's amount is the negated sum, so a cost line is positive.
- Tracked, moved and basis-addition amounts are magnitudes (positive), as the screen shows them.
- `excluded_open.sum` is the signed sum of the excluded lines.
"""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import (
    Field,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)

from .allocation import AllocationCategory, ServicePeriod
from .checklist import ChecklistFacts, ChecklistItem
from .common import (
    Area,
    BuildingShare,
    Fraction,
    LivingArea,
    MaskedIban,
    Money,
    NonNegativeMoney,
    Percent,
    PositiveMoney,
    Rate,
    Record,
    Schema,
    Sha256Hex,
    TaxYear,
    Year,
)
from .enums import (
    AccountPurpose,
    AcquisitionCostKind,
    DocumentSubtype,
    DocumentType,
    OperatingCostsTerms,
    PriceSplitSource,
    PropertyKind,
)
from .property import Address

# Error codes the schemas raise inside a validation message; rules/errors.py holds the same
# strings with the other phase 3 codes (schemas do not import rules).
FORM_MAPPING_INCOMPLETE = "form_mapping.incomplete"
TAX_INPUT_SCOPE_INVALID = "tax_input.scope_invalid"
GRUNDSTEUER_SCHEDULE_INVALID = "tax_input.grundsteuer_schedule_invalid"  # phase 5 D126

# --- The rule set as data (§4.1) -------------------------------------------------------


class FormStatus(StrEnum):
    """Whether a form mapping is the year's published form or a copy of an earlier one (§4.3)."""

    PUBLISHED = "published"
    PROVISIONAL = "provisional"


LineKind = Literal["header", "income", "cost", "afa", "total", "result", "flag"]
Rounding = Literal["down", "up", "none"]  # D60: income down, cost up


class FormLine(Schema):
    """One line of one year's Anlage V.

    zeile is the printed line that carries the Kennzahl and the amount (for a block such as
    "Schuldzinsen" Z46–48 that is the "abzugsfähig" line 48); zeile_from is the block's first
    line when it spans several (46), else None. A line the form does not print (a total the
    form leaves to ELSTER) has zeile None. The one block of repeated rows, income.rent_units
    (Z13 "Bezeichnung der Wohneinheit", Z14 "weiterer Wohneinheiten"), prints its first row on
    zeile_from (13) and rows 2..n on zeile (14).
    """

    key: str = Field(min_length=1)  # Hausbuch line code, stable across years ("wk.interest")
    zeile_from: int | None = Field(default=None, ge=1)
    zeile: int | None = Field(default=None, ge=1)
    kennzahl: str | None = Field(default=None, pattern=r"^[0-9]{2,3}$")
    label: str = Field(min_length=1)  # German, as on the form
    kind: LineKind
    rounding: Rounding

    @model_validator(mode="after")
    def _block_ordered(self) -> Self:
        if self.zeile_from is not None and (self.zeile is None or self.zeile_from > self.zeile):
            raise ValueError("zeile_from is the first line of a block that ends at zeile")
        return self


# Every line key the draft writes (§4.2). A mapping without one of them fails to load.
SPREAD_PRIOR_KEYS = tuple(f"wk.maintenance_spread_prior_{k}" for k in (1, 2, 3, 4))
DRAFT_LINE_KEYS: tuple[str, ...] = (
    "header.address",
    "header.aktenzeichen",
    "header.contract_date",
    "header.transfer_date",
    "header.completed",
    "header.sold",
    "header.living_area",
    "income.rent_units",
    "income.rent_total",
    "income.umlagen",
    "income.umlagen_settlement",
    "income.umlagen_not_agreed",
    "income.other",
    "income.total",
    "wk.afa",
    "wk.afa_movable",  # D80: AfA on movable assets (the Einbauküche), Z42–45
    "wk.interest",
    "wk.financing_costs",
    "wk.maintenance",
    "wk.maintenance_spread_total",
    "wk.maintenance_spread_current",
    *SPREAD_PRIOR_KEYS,  # _k = the spread that started k years before the tax year
    "wk.allocable_costs",
    "wk.non_allocable_costs",
    "wk.other",
    "wk.total",
    "result.surplus",
    "result.owner_a",
    "result.owner_b",
    "reduced_rent.cut_percent",
)


class FormMapping(Schema):
    """Category → line, and line → Zeile/Kennzahl, for one form year.

    category_lines names every AllocationCategory: a line key, or None when the category is
    not on the form. `tracked` lists the None categories the draft still shows as "erfasst,
    nicht abziehbar" (Tilgung, Erhaltungsrücklage); `open` the undecided ones it excludes and
    counts (D59). `renovation` maps to the maintenance line; without a renovation_treatment
    input it is open as well (§5.4), which is the rules' business, not the mapping's.
    """

    form_year: TaxYear
    status: FormStatus
    version_stamp: str = Field(min_length=1)  # "2025AnlV101NET – September 2025"
    source_url: str = Field(min_length=1)
    lines: dict[str, FormLine]
    category_lines: dict[AllocationCategory, str | None]
    tracked: list[AllocationCategory] = Field(default_factory=list)
    open: list[AllocationCategory] = Field(default_factory=list)
    spread_prior_years: int = Field(default=4, ge=1, le=4)  # Z61–72: "aus Y−4" … "aus Y−1"

    @model_validator(mode="after")
    def _complete(self) -> Self:
        problems: list[str] = []
        missing = [c.value for c in AllocationCategory if c not in self.category_lines]
        if missing:
            problems.append(f"categories without a line or None: {', '.join(missing)}")
        unknown = sorted(
            {k for k in self.category_lines.values() if k is not None and k not in self.lines}
        )
        if unknown:
            problems.append(f"categories map to unknown lines: {', '.join(unknown)}")
        absent = [k for k in DRAFT_LINE_KEYS if k not in self.lines]
        if absent:
            problems.append(f"lines the draft writes are missing: {', '.join(absent)}")
        misnamed = [k for k, line in self.lines.items() if line.key != k]
        if misnamed:
            problems.append(f"line keys differ from their entry: {', '.join(misnamed)}")
        for name, cats in (("tracked", self.tracked), ("open", self.open)):
            bad = [c.value for c in cats if self.category_lines.get(c) is not None]
            if bad:
                problems.append(f"{name} categories must map to None: {', '.join(bad)}")
        if problems:
            raise ValueError(f"{FORM_MAPPING_INCOMPLETE}: {'; '.join(problems)}")
        return self


class AfaRateRule(Schema):
    """§7 Abs. 4 S. 1 Nr. 2 EStG by completion year; bounds inclusive, None = open."""

    completed_from: Year | None = None
    completed_to: Year | None = None
    rate: Rate


class RuleSet(Schema):
    tax_year: TaxYear
    version: str = Field(min_length=1)  # "2026.1"; stamped on every export
    short_period_days: int = Field(default=10, ge=1)  # §11, H 11 EStH
    afa_rates: list[AfaRateRule] = Field(min_length=1)
    anschaffungsnah_share: Rate = Decimal("0.15")
    anschaffungsnah_years: int = Field(default=3, ge=1)
    default_vat_rate: Rate = Decimal("0.19")  # net estimate when no invoice net (D56)
    spread_82b_min_years: int = Field(default=2, ge=1)
    spread_82b_max_years: int = Field(default=5, ge=1)
    reduced_rent_full: Rate = Decimal("0.66")
    reduced_rent_split: Rate = Decimal("0.50")
    speculation_years: int = Field(default=10, ge=1)
    speculation_freigrenze: PositiveMoney = Decimal("1000")  # §23 Abs. 3 S. 5, per spouse (D93)
    # §9 Abs. 1 S. 3 Nr. 4a S. 2 EStG with §5 Abs. 2 BRKG: a landlord's own-car trip to the
    # flat, per km driven (phase 4b D111, private_cost travel).
    travel_rate_per_km: Rate = Decimal("0.30")
    form: FormMapping

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.form.status is FormStatus.PUBLISHED and self.form.form_year != self.tax_year:
            raise ValueError("a published form mapping is the tax year's own form")
        if self.form.status is FormStatus.PROVISIONAL and self.form.form_year >= self.tax_year:
            raise ValueError("a provisional mapping copies an earlier year's form")
        if self.reduced_rent_split >= self.reduced_rent_full:
            raise ValueError("the split threshold lies below the full-deduction threshold")
        if self.spread_82b_min_years > self.spread_82b_max_years:
            raise ValueError("spread_82b_min_years exceeds spread_82b_max_years")
        # The AfA rates cover every completion year exactly once, in order.
        rates = self.afa_rates
        if rates[0].completed_from is not None or rates[-1].completed_to is not None:
            raise ValueError("afa_rates must be open at both ends")
        for before, after in zip(rates, rates[1:], strict=False):
            if before.completed_to is None or after.completed_from != before.completed_to + 1:
                raise ValueError("afa_rates must be contiguous and ordered")
        return self

    def afa_rate(self, build_year: int) -> Decimal:
        for r in self.afa_rates:
            if (r.completed_from is None or build_year >= r.completed_from) and (
                r.completed_to is None or build_year <= r.completed_to
            ):
                return r.rate
        raise AssertionError("afa_rates cover every year")  # guaranteed by the validator


# --- Tax inputs (D58, §6, §7) ----------------------------------------------------------


class TaxInputKind(StrEnum):
    SPREAD_82B = "spread_82b"  # §82b EStDV, per allocation (D62)
    RENOVATION_TREATMENT = "renovation_treatment"  # erhaltung | herstellung, per allocation
    EXCLUDE_FROM_15PCT = "exclude_from_15pct"  # per allocation, with a reason (D56)
    MARKET_RENT = "market_rent"  # ortsübliche Miete per Wohnung (D61, D71)
    RUECKLAGE_SPENT = "ruecklage_spent"  # the Hausgeldabrechnung's Entnahme, per year (D57)
    INTEREST_CERTIFIED = "interest_certified"  # the Zinsbescheinigung, per loan and year (D66)
    PRE_HANDOVER_INCOME = "pre_handover_income"  # how income before the handover counts (D63)
    USEFUL_LIFE = "useful_life"  # a shorter actual useful life from a Gutachten, from a year (D79)
    MOVABLE_ASSET = "movable_asset"  # a movable asset (the Einbauküche), from a year (D80)
    PRIVATE_COST = "private_cost"  # a rental cost paid privately, per year (phase 4b D111)
    # Phase 5 D126: the Grundsteuerbescheid's instalments, per property from its first year
    GRUNDSTEUER_SCHEDULE = "grundsteuer_schedule"
    # Phase 3 D287: the seller's renovation inside the purchase price, claimed as the
    # household's own; per property, one current row, document required (the Kaufvertrag)
    PRICE_RENOVATION = "price_renovation"


class Spread82b(Schema):
    years: int = Field(ge=2, le=5)


class RenovationTreatment(Schema):
    treatment: Literal["erhaltung", "herstellung"]


class ExcludeFrom15Pct(Schema):
    reason: Literal["annual_maintenance", "extension", "damage_after_acquisition"]


class MarketRent(Schema):
    """The Mietspiegel's net cold rent per m² (D61); the running costs come from the ledger."""

    valid_from: date
    cold_rent_per_m2: PositiveMoney
    source: Literal["mietspiegel", "gutachten", "portal", "other"]


class RuecklageSpent(Schema):
    amount: NonNegativeMoney  # the owner's share; tax_year and document_id on the row


class InterestCertified(Schema):
    amount: NonNegativeMoney  # loan_id, tax_year and document_id on the row


class PreHandoverIncome(Schema):
    treatment: Literal["rent"]  # D63; the only reading decided (Q1)


class UsefulLife(Schema):
    """§7 Abs. 4 S. 2 EStG (D79): the building's shorter actual useful life in whole years, as
    the Gutachten (document_id on the row) states it; tax_year on the row is the first tax year
    it applies to. The service refuses a life not shorter than the statutory one."""

    years: int = Field(ge=1)


class MovableAsset(Schema):
    """A movable asset with its own AfA (D80; BFH IX R 14/15: a fitted kitchen is not part of
    the building). tax_year on the row is its first year (the purchase year when it came with
    the flat); document_id is optional (the estimate's evidence, e.g. a planner printout).

    amount is its share of the purchase price, gross (or its own price when bought separately).
    in_purchase_price: bought with the flat, so its basis (amount plus its share of the
    Nebenkosten) leaves the building's AfA basis, never the land's."""

    label: Literal["einbaukueche"]  # one asset per label; more labels may follow
    amount: PositiveMoney
    useful_life_years: int = Field(default=10, ge=1, le=25)
    in_purchase_price: bool = True


# The categories the 15 % test counts (phase 3 §5.3, D56): allocations of them, and since D137
# the private_cost rows that carry one (only repairs can: renovation is no private cost).
LIMIT_15_CATEGORIES = frozenset({AllocationCategory.REPAIRS, AllocationCategory.RENOVATION})

# The categories a cost paid from another account may carry (phase 2 D135): the deductible
# ones of rules.categories.TAX_TREATMENT (tests/rules/tax/test_private_cost_category.py keeps the
# two equal). Tilgung, the Rücklage, the purchase price and its Nebenkosten, renovation and
# the open categories never become a private cost.
PRIVATE_COST_CATEGORIES = frozenset(
    {
        AllocationCategory.LOAN_INTEREST,
        AllocationCategory.LOAN_FEES,
        AllocationCategory.HAUSGELD_UMLAGEFAEHIG,
        AllocationCategory.HAUSGELD_VERWALTUNG,
        AllocationCategory.PROPERTY_MANAGEMENT,
        AllocationCategory.GRUNDSTEUER,
        AllocationCategory.INSURANCE,
        AllocationCategory.ELECTRICITY,
        AllocationCategory.REPAIRS,
        AllocationCategory.PROFESSIONAL_FEES,
        AllocationCategory.BANK_FEES,
    }
)


class PrivateCostValue(Schema):
    """A rental cost paid from a private account (phase 4b D111): trips to the flat, postage,
    a landlords' association, software and the like; tax_year on the row is the year paid.
    travel: trips × km_round_trip × the rule set's travel_rate_per_km (no amount typed);
    every other class: amount × share. financing (phase 4b D134) is a Geldbeschaffungskosten
    bill paid privately, such as the notary and land registry for the Grundschuld: it goes to
    wk.financing_costs, every other class to wk.other. Phase 2 D135: a cost a bill's reading
    proposes carries its `category` (PRIVATE_COST_CATEGORIES, with class other, or financing
    for loan_fees); the draft then books it on that category's line of the rule set's
    category_lines, as a confirmed allocation of the category would land. The label is free
    text: it stays in the row and never enters the event payload (only amounts and codes do).

    Phase 3 D137: a row whose category the 15 % test counts (LIMIT_15_CATEGORIES) may carry
    performed_on (when the work was done, the date tested against the window, D76) and
    amount_net (the bill's net for this part, before share; at most amount); a row without
    them is counted conservatively. Other rows carry neither."""

    cost_class: Literal[
        "travel",
        "postage",
        "advertising",
        "association",
        "legal_insurance",
        "software",
        "financing",
        "other",
    ]
    label: str = Field(min_length=1, max_length=120)
    amount: NonNegativeMoney | None = None
    trips: int | None = Field(default=None, ge=1, le=366)
    km_round_trip: int | None = Field(default=None, ge=1, le=2000)
    trip_dates: list[date] = Field(default_factory=list)
    share: Fraction = Fraction(numerator=1, denominator=1)
    category: AllocationCategory | None = None  # phase 2 D135
    performed_on: date | None = None  # phase 3 D137
    amount_net: NonNegativeMoney | None = None  # phase 3 D137

    @field_validator("amount_net")
    @classmethod
    def _net_within_amount(cls, net: Decimal | None, info: ValidationInfo) -> Decimal | None:
        # A field validator, so a refusal names value.amount_net and the card shows it there.
        amount = info.data.get("amount")
        if net is not None and amount is not None and net > amount:
            raise ValueError("Der Nettobetrag kann nicht höher sein als der Betrag.")
        return net

    @model_validator(mode="after")
    def _by_class(self) -> Self:
        if (self.performed_on is not None or self.amount_net is not None) and (
            self.category not in LIMIT_15_CATEGORIES
        ):
            raise ValueError("a work date and a net go with a category the 15 % test counts")
        if self.category is not None:
            if self.category not in PRIVATE_COST_CATEGORIES:
                raise ValueError("a private cost's category is a deductible one")
            if self.cost_class not in ("other", "financing"):
                raise ValueError("a category goes with the class other or financing")
            if (self.cost_class == "financing") != (self.category is AllocationCategory.LOAN_FEES):
                raise ValueError("the class financing goes with the category loan_fees")
        if self.cost_class == "travel":
            if self.trips is None or self.km_round_trip is None or self.amount is not None:
                raise ValueError("a travel cost has trips and km_round_trip, no amount")
            if self.trip_dates and len(self.trip_dates) != self.trips:
                raise ValueError("trip_dates, when given, list every trip")
        elif self.amount is None or self.trips is not None or self.km_round_trip is not None:
            raise ValueError("a cost other than travel has an amount and no trips")
        return self


# The rounding the instalments of a Grundsteuerbescheid may carry against the yearly amount:
# a quarter of an annual figure in cents is rounded per instalment, so four instalments may
# miss it by at most 4 × 0.01 (phase 5 §9).
GRUNDSTEUER_SUM_TOLERANCE = Decimal("0.04")


class GrundsteuerInstalment(Schema):
    due_on: date
    amount: PositiveMoney


class GrundsteuerSchedule(Schema):
    """The Grundsteuerbescheid's schedule (phase 5 D126; §28 GrStG). tax_year on the row is the
    first year it applies to, document_id the Bescheid; a later year repeats this row's dates
    (same day and month) until a newer row exists. Every amount is a confirmed figure from the
    Bescheid, never a model's (D13-D15).

    payment_mode None = inferred (D126): `remind` until an earlier instalment was cleared by a
    direct-debit line, then `sepa_mandate`. rhythm is informational (the Bescheid's wording);
    the dates are what reminders use."""

    annual_amount: PositiveMoney
    instalments: list[GrundsteuerInstalment] = Field(min_length=1, max_length=4)
    rhythm: Literal["quarterly", "half_yearly", "yearly_august", "yearly_july"] | None = None
    payment_mode: Literal["remind", "sepa_mandate"] | None = None

    @model_validator(mode="after")
    def _instalments(self) -> Self:
        problems = []
        dates = [i.due_on for i in self.instalments]
        if len({d.year for d in dates}) != 1:
            problems.append("every instalment falls in one calendar year")
        if len(set(dates)) != len(dates) or dates != sorted(dates):
            problems.append("instalment dates are distinct and in order")
        total = sum((i.amount for i in self.instalments), Decimal("0"))
        if abs(total - self.annual_amount) > GRUNDSTEUER_SUM_TOLERANCE:
            problems.append("the instalments sum to the annual amount (within 0.04)")
        if problems:
            raise ValueError(f"{GRUNDSTEUER_SCHEDULE_INVALID}: {'; '.join(problems)}")
        return self


PriceRenovationStatus = Literal["claimed", "accepted", "declined"]


class PriceRenovation(Schema):
    """Phase 3 D287 (Q-O180, Luis 23 Nov 2026): the Kaufvertrag obliges the seller to renovate
    the flat after the handover, paid inside the price; the household claims that part as its
    own renovation, openly (BFH IX R 34/03 points the other way, so the Finanzamt may refuse).

    While `claimed` (or `accepted`, after the Finanzamt's assessment said yes) the gross
    `amount` leaves the building's share of the AfA basis (never the land's), counts in the
    15 % test at `amount_net` as work done on `period_end` (D76), and within the limit is
    Erhaltungsaufwand in the year of `paid_on` (§11 EStG, the day the price was paid). Over the
    limit it returns to the basis (limit_exceeded). `declined` (the Finanzamt's „Nein“) and no
    row leave the draft exactly as without the claim.

    document_id on the row is the Kaufvertrag; `clause` quotes its renovation clause (free text:
    it stays in the row and never enters the event payload). The row has no tax_year."""

    status: PriceRenovationStatus
    amount: PositiveMoney  # gross, VAT included, as the price contains it
    amount_net: PositiveMoney
    period_start: date
    period_end: date
    paid_on: date
    clause: str | None = Field(default=None, max_length=1000)

    @field_validator("amount_net")
    @classmethod
    def _net_within_amount(cls, net: Decimal, info: ValidationInfo) -> Decimal:
        amount = info.data.get("amount")
        if amount is not None and net > amount:
            raise ValueError("Der Nettobetrag kann nicht höher sein als der Betrag.")
        return net

    @field_validator("period_end")
    @classmethod
    def _end_after_start(cls, end: date, info: ValidationInfo) -> date:
        start = info.data.get("period_start")
        if start is not None and end < start:
            raise ValueError("Das Ende der Arbeiten liegt nicht vor ihrem Beginn.")
        return end

    @property
    def counts(self) -> bool:
        """The claim stands: claimed, or accepted by the Finanzamt."""
        return self.status != "declined"


TaxInputValue = (
    Spread82b
    | RenovationTreatment
    | ExcludeFrom15Pct
    | MarketRent
    | RuecklageSpent
    | InterestCertified
    | PreHandoverIncome
    | UsefulLife
    | MovableAsset
    | PrivateCostValue
    | GrundsteuerSchedule
    | PriceRenovation
)

K = TaxInputKind
TAX_INPUT_VALUES: dict[TaxInputKind, type[Schema]] = {
    K.SPREAD_82B: Spread82b,
    K.RENOVATION_TREATMENT: RenovationTreatment,
    K.EXCLUDE_FROM_15PCT: ExcludeFrom15Pct,
    K.MARKET_RENT: MarketRent,
    K.RUECKLAGE_SPENT: RuecklageSpent,
    K.INTEREST_CERTIFIED: InterestCertified,
    K.PRE_HANDOVER_INCOME: PreHandoverIncome,
    K.USEFUL_LIFE: UsefulLife,
    K.MOVABLE_ASSET: MovableAsset,
    K.PRIVATE_COST: PrivateCostValue,
    K.GRUNDSTEUER_SCHEDULE: GrundsteuerSchedule,
    K.PRICE_RENOVATION: PriceRenovation,
}
# The scope each kind needs; migration 0013's CHECKs say the same.
ALLOCATION_SCOPED = frozenset({K.SPREAD_82B, K.RENOVATION_TREATMENT, K.EXCLUDE_FROM_15PCT})
# tax_year set: the year, or the first year (useful_life D79, movable_asset D80).
YEAR_SCOPED = frozenset(
    {
        K.RUECKLAGE_SPENT,
        K.INTEREST_CERTIFIED,
        K.USEFUL_LIFE,
        K.MOVABLE_ASSET,
        K.PRIVATE_COST,
        K.GRUNDSTEUER_SCHEDULE,  # the first year the Bescheid applies to (phase 5 D126)
    }
)
# A document required: the certificate, the Abrechnung, the Gutachten (D79). A movable asset's
# evidence is optional (D80: its value is often an estimate). The seller's renovation needs
# the Kaufvertrag (D287).
DOCUMENT_REQUIRED = frozenset(
    {
        K.RUECKLAGE_SPENT,
        K.INTEREST_CERTIFIED,
        K.USEFUL_LIFE,
        K.GRUNDSTEUER_SCHEDULE,
        K.PRICE_RENOVATION,
    }
)
# The yearly kinds a row may be confirmed from last year's (the questionnaire's copy, D110).
CARRIED_KINDS = frozenset({K.PRIVATE_COST})
del K


def value_by_kind(data: Any) -> Any:
    """Parse `value` by `kind`: two kinds share the shape {amount}, so a plain union would
    guess. Used by TaxInputCreate and the property.tax_input_recorded payload."""
    if isinstance(data, dict) and isinstance(data.get("value"), dict):
        try:
            model = TAX_INPUT_VALUES[TaxInputKind(data.get("kind"))]
        except ValueError:
            return data  # an unknown kind fails on its own field
        try:
            return data | {"value": model.model_validate(data["value"])}
        except ValidationError as exc:
            # Each error names its field under value (value.amount_net), so a form shows the
            # message at that field instead of above the form (phase 3 D137 review F4).
            raise ValidationError.from_exception_data(
                exc.title,
                [
                    {"type": e["type"], "loc": ("value", *e["loc"]), "input": e["input"]}
                    | ({"ctx": e["ctx"]} if "ctx" in e else {})
                    for e in exc.errors(include_url=False)
                ],
            ) from None
    return data


class TaxInputCreate(Schema):
    """One tax input row as written. A correction is a new row with supersedes_id (the row it
    replaces, a current row of the same kind and scope); withdrawn = true ends a decision
    without replacing it (its value repeats the withdrawn row's). Rows are never changed."""

    property_id: UUID
    kind: TaxInputKind
    tax_year: TaxYear | None = None
    unit_id: UUID | None = None  # market_rent of an MFH unit; None = the property's flat
    loan_id: UUID | None = None
    allocation_id: UUID | None = None
    # evidence: the certificate, the Abrechnung, the Mietspiegel, the Gutachten (useful_life),
    # an estimate's printout (movable_asset, optional)
    document_id: UUID | None = None
    value: TaxInputValue
    note: str | None = Field(default=None, max_length=500)
    supersedes_id: UUID | None = None
    # phase 4b D110: the previous year's row this one was confirmed from (private_cost only)
    carried_from_id: UUID | None = None
    withdrawn: bool = False
    # Phase 11 §11 (D675): the deduction candidate (its stable key) this row confirms, a
    # private_cost only. Checked and recorded on the candidate under the workspace lock, never
    # stored on the row.
    from_candidate: UUID | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="before")
    @classmethod
    def _value_by_kind(cls, data: Any) -> Any:
        return value_by_kind(data)

    @model_validator(mode="after")
    def _scope(self) -> Self:
        k = self.kind
        problems = []
        if type(self.value) is not TAX_INPUT_VALUES[k]:
            problems.append("value does not match the kind")
        if (self.allocation_id is not None) != (k in ALLOCATION_SCOPED):
            problems.append("allocation_id is set exactly for the per-allocation kinds")
        if self.unit_id is not None and k is not TaxInputKind.MARKET_RENT:
            problems.append("unit_id belongs to market_rent only")
        if (self.loan_id is not None) != (k is TaxInputKind.INTEREST_CERTIFIED):
            problems.append("loan_id is set exactly for interest_certified")
        if (self.tax_year is not None) != (k in YEAR_SCOPED):
            problems.append(
                "tax_year is set exactly for ruecklage_spent, interest_certified, useful_life,"
                " movable_asset, private_cost and grundsteuer_schedule"
            )
        if self.carried_from_id is not None and k not in CARRIED_KINDS:
            problems.append("carried_from_id belongs to private_cost only")
        if k in DOCUMENT_REQUIRED and self.document_id is None:
            problems.append(
                "a certificate figure, a useful life, a Grundsteuer schedule or the seller's"
                " renovation needs its document"
            )
        if self.withdrawn and self.supersedes_id is None:
            problems.append("a withdrawal supersedes the row it withdraws")
        if self.from_candidate is not None and (
            k is not TaxInputKind.PRIVATE_COST or self.withdrawn
        ):
            problems.append("from_candidate belongs to a new private_cost row only")
        if problems:
            raise ValueError(f"{TAX_INPUT_SCOPE_INVALID}: {'; '.join(problems)}")
        if (
            isinstance(self.value, GrundsteuerSchedule)
            and self.value.instalments[0].due_on.year != self.tax_year
        ):
            # D126: the row's dates are the first year it applies to
            raise ValueError(
                f"{GRUNDSTEUER_SCHEDULE_INVALID}: the instalments fall in the row's tax_year"
            )
        return self


class TaxInputFact(TaxInputCreate):
    """A stored row as the rules see it: every row of the history, so the rules can tell the
    one in force (not superseded by another row, not withdrawn) from the rest."""

    id: UUID


class TaxInput(TaxInputFact):
    """API read model (the table names its timestamp recorded_at, so not Record)."""

    workspace_id: UUID
    recorded_at: datetime
    recorded_by: UUID | None = None


# --- Warnings and sources (§5.11, §13) -------------------------------------------------


class WarningCode(StrEnum):
    YEAR_END_STRADDLE = "year_end_straddle"
    AFA_NO_SPLIT = "afa.no_split"
    AFA_COST_ROW_UNPAID = "afa.cost_row_unpaid"
    AFA_ACQUISITION_COST_WITHOUT_ROW = "afa.acquisition_cost_without_row"
    AFA_PURCHASE_PRICE_MISMATCH = "afa.purchase_price_mismatch"
    AFA_USEFUL_LIFE_REPORT = "afa.useful_life_report"  # D79: Z33 laut Erläuterung, the Gutachten
    AFA_MOVABLE_ASSET_NO_EVIDENCE = "afa.movable_asset_no_evidence"  # D80: an estimate, no Beleg
    # D80: a movable asset's basis is not below the building's (a later split changed it)
    AFA_MOVABLE_ASSET_EXCEEDS_BUILDING = "afa.movable_asset_exceeds_building"
    LIMIT_EXCEEDED = "limit.exceeded"
    LIMIT_PRIOR_YEAR_AMENDMENT = "limit.prior_year_amendment"
    LIMIT_ESTIMATED_NET = "limit.estimated_net"
    # D137: a private repair without the date of the work, counted or near the window's end
    LIMIT_PRIVATE_COST_UNDATED = "limit.private_cost_undated"
    # D137: a private repair dated (by its bill) within 90 days after the window: not counted,
    # but the real date of the work is asked, as D76 asks it of a payment
    LIMIT_PRIVATE_COST_AFTER_WINDOW = "limit.private_cost_after_window"
    # A cost booked soon after the window with no service period: when was the work done? (D76)
    ANSCHAFFUNGSNAH_PERFORMANCE_DATE_CHECK = "anschaffungsnah.performance_date_check"
    RENOVATION_UNDECIDED = "renovation.undecided"
    INTEREST_CERTIFICATE_MISMATCH = "interest.certificate_mismatch"
    HAUSGELD_ABRECHNUNG_PENDING = "hausgeld.abrechnung_pending"
    INCOME_OTHER_REVIEW = "income.other_review"
    INCOME_PRE_HANDOVER = "income.pre_handover"
    INCOME_LIVING_AREA_MISSING = "income.living_area_missing"  # D71
    UMLAGEN_MIXED_TERMS = "umlagen.mixed_terms"  # D72
    REDUCED_RENT_NO_MARKET_RENT = "reduced_rent.no_market_rent"
    REDUCED_RENT_PROGNOSIS_NEEDED = "reduced_rent.prognosis_needed"
    REDUCED_RENT_PARTIAL = "reduced_rent.partial"
    DRAFT_OPEN_LINES_EXCLUDED = "draft.open_lines_excluded"
    DRAFT_FORM_PROVISIONAL = "draft.form_provisional"
    DRAFT_ALLOCATION_WITHOUT_PROPERTY = "draft.allocation_without_property"
    ARCHIVE_FINANZAMT_COPY_NEEDED = "archive.finanzamt_copy_needed"  # Q8
    # Phase 4b (docs/phases/phase-4b.md §9)
    TAX_TRAVEL_FREQUENCY = "tax.travel_frequency"  # D111: more than 50 trips to the flat
    # Phase 2 D135: a cost entered as paid from another account whose bill a bank line paid
    TAX_PRIVATE_COST_PAID_FROM_ACCOUNT = "tax.private_cost_paid_from_account"
    # Phase 3 D143: a counted bill no bank line paid and no matching payment proof proves
    PAYMENT_PROOF_MISSING = "payment_proof.missing"
    # Phase 3 D287: the seller's renovation claimed out of the price, the year's assessment
    # confirmed: did the Finanzamt accept it? („Ja“ / „Nein“)
    TAX_PRICE_RENOVATION_ASK = "tax.price_renovation_ask"
    # D287: a claim in force that the draft cannot apply (its work begins before the handover,
    # or it does not fit in the building's share of the price); the draft is as without it
    TAX_PRICE_RENOVATION_NOT_APPLIED = "tax.price_renovation_not_applied"
    ANLAGE_N_CERTIFICATE_MISSING = "anlage_n.certificate_missing"
    ANLAGE_N_CHURCH_MISMATCH = "anlage_n.church_mismatch"
    ANLAGE_N_TAX_CLASS_6 = "anlage_n.tax_class_6"
    ANLAGE_N_PERIODS_OVERLAP = "anlage_n.periods_overlap"
    ANLAGE_N_DAYS_IMPLAUSIBLE = "anlage_n.days_implausible"
    ANLAGE_N_HOME_OFFICE_CAPPED = "anlage_n.home_office_capped"
    ANLAGE_N_TOO_MANY_ROUTES = "anlage_n.too_many_routes"
    ANLAGE_N_RECEIPT_MISSING = "anlage_n.receipt_missing"
    ANLAGE_N_FORM_PROVISIONAL = "anlage_n.form_provisional"
    ANLAGE_N_PAYSLIP_GAP = "anlage_n.payslip_gap"
    ANLAGE_N_PAYSLIP_NO_YTD = "anlage_n.payslip_no_ytd"
    ANLAGE_N_WORK_ROOM_RECORDS = "anlage_n.work_room_records"
    ANLAGE_N_WORK_ROOM_CENTRE = "anlage_n.work_room_centre"
    ANLAGE_N_WORK_ROOM_PARTIAL = "anlage_n.work_room_partial"  # F5: a room for 1-11 months
    ANLAGE_N_FIRST_WORKPLACE_CHECK = "anlage_n.first_workplace_check"
    # D195: a confirmed certificate or payslip of a year the owner marked „Kein Arbeitslohn“
    ANLAGE_N_NO_PAY_OVERRULED = "anlage_n.no_pay_overruled"
    # Phase 4b D402 (7 Dec 2026): a business trip not paid back in full without its days; a
    # trip abroad (no foreign Pauschale built, Q-O244); a cost paid in another year (Q-O245)
    ANLAGE_N_TRIP_DAYS_MISSING = "anlage_n.trip_days_missing"
    ANLAGE_N_TRIP_ABROAD_RATE_MISSING = "anlage_n.trip_abroad_rate_missing"
    ANLAGE_N_TRIP_COST_OTHER_YEAR = "anlage_n.trip_cost_other_year"
    # §16.9 (7 Dec 2026): a trip paid back above its total, never netted with another trip
    ANLAGE_N_TRIP_OVER_REIMBURSED = "anlage_n.trip_over_reimbursed"
    # Phase 10 §7.46 (2) (review of PR #1043): a booking a trip names is no „Dienstreisen“
    # line any more; a cost on it counts nothing (params `label`)
    ANLAGE_N_TRIP_BOOKING_GONE = "anlage_n.trip_booking_gone"
    # Phase 10 §7.46 (2), D629: „Dienstreisen“ bookings no trip names yet (the guide's point;
    # params `count`, the trips proposed from them)
    ANLAGE_N_TRIPS_UNASSIGNED = "anlage_n.trips_unassigned"
    RETURN_PROGRESSION_PROVISIONAL = "return.progression_provisional"
    RETURN_BENEFIT_POSSIBLE_DOUBLE = "return.benefit_possible_double"
    # Phase 6 D159 amended (8) 15 Nov 2026: confirmed wage-replacement payments on the
    # accounts exceed the typed Lohnersatzleistungen of the year.
    RETURN_BENEFIT_BOOKED = "return.benefit_booked"
    RETURN_CHILDREN_MISMATCH = "return.children_mismatch"
    RETURN_KINDERGELD_APPLY = "return.kindergeld_apply"
    RETURN_CHILD_OVER_18 = "return.child_over_18"
    RETURN_CHILDCARE_UNTIL_14 = "return.childcare_until_14"  # F6: the year the child turns 14
    RETURN_DONATION_OVER_CAP = "return.donation_over_cap"
    RETURN_FILING_REQUIRED = "return.filing_required"
    RETURN_QUESTIONNAIRE_OPEN = "return.questionnaire_open"
    RETURN_NOT_MODELLED = "return.not_modelled"
    QUESTIONNAIRE_PROVISIONAL = "questionnaire_provisional"
    TAX_EXPORT_QUESTIONS_OPEN = "tax_export.questions_open"


Severity = Literal["info", "warning"]
W = WarningCode
# "info": nothing is wrong, the user should know; "warning": a figure may be wrong or open.
WARNING_SEVERITY: dict[WarningCode, Severity] = {
    W.YEAR_END_STRADDLE: "info",
    W.AFA_NO_SPLIT: "warning",
    W.AFA_COST_ROW_UNPAID: "info",
    W.AFA_ACQUISITION_COST_WITHOUT_ROW: "warning",
    W.AFA_PURCHASE_PRICE_MISMATCH: "info",
    W.AFA_USEFUL_LIFE_REPORT: "info",
    W.AFA_MOVABLE_ASSET_NO_EVIDENCE: "info",
    W.AFA_MOVABLE_ASSET_EXCEEDS_BUILDING: "warning",
    W.LIMIT_EXCEEDED: "warning",
    W.LIMIT_PRIOR_YEAR_AMENDMENT: "warning",
    W.LIMIT_ESTIMATED_NET: "info",
    W.LIMIT_PRIVATE_COST_UNDATED: "warning",
    W.LIMIT_PRIVATE_COST_AFTER_WINDOW: "warning",
    W.ANSCHAFFUNGSNAH_PERFORMANCE_DATE_CHECK: "warning",
    W.RENOVATION_UNDECIDED: "warning",
    W.INTEREST_CERTIFICATE_MISMATCH: "warning",
    W.HAUSGELD_ABRECHNUNG_PENDING: "info",
    W.INCOME_OTHER_REVIEW: "warning",
    W.INCOME_PRE_HANDOVER: "warning",
    W.INCOME_LIVING_AREA_MISSING: "warning",
    W.UMLAGEN_MIXED_TERMS: "warning",
    W.REDUCED_RENT_NO_MARKET_RENT: "info",
    W.REDUCED_RENT_PROGNOSIS_NEEDED: "warning",
    W.REDUCED_RENT_PARTIAL: "warning",
    W.DRAFT_OPEN_LINES_EXCLUDED: "warning",
    W.DRAFT_FORM_PROVISIONAL: "info",
    W.DRAFT_ALLOCATION_WITHOUT_PROPERTY: "warning",
    W.ARCHIVE_FINANZAMT_COPY_NEEDED: "info",
    W.TAX_TRAVEL_FREQUENCY: "info",
    W.TAX_PRIVATE_COST_PAID_FROM_ACCOUNT: "warning",
    W.PAYMENT_PROOF_MISSING: "warning",
    W.TAX_PRICE_RENOVATION_ASK: "warning",
    W.TAX_PRICE_RENOVATION_NOT_APPLIED: "warning",
    W.ANLAGE_N_CERTIFICATE_MISSING: "warning",
    W.ANLAGE_N_CHURCH_MISMATCH: "warning",
    W.ANLAGE_N_TAX_CLASS_6: "warning",
    W.ANLAGE_N_PERIODS_OVERLAP: "warning",
    W.ANLAGE_N_DAYS_IMPLAUSIBLE: "warning",
    W.ANLAGE_N_HOME_OFFICE_CAPPED: "info",
    W.ANLAGE_N_TOO_MANY_ROUTES: "warning",
    W.ANLAGE_N_RECEIPT_MISSING: "info",
    W.ANLAGE_N_FORM_PROVISIONAL: "info",
    W.ANLAGE_N_PAYSLIP_GAP: "warning",
    W.ANLAGE_N_PAYSLIP_NO_YTD: "warning",
    W.ANLAGE_N_WORK_ROOM_RECORDS: "info",
    W.ANLAGE_N_WORK_ROOM_CENTRE: "info",
    W.ANLAGE_N_WORK_ROOM_PARTIAL: "info",
    W.ANLAGE_N_FIRST_WORKPLACE_CHECK: "info",
    W.ANLAGE_N_NO_PAY_OVERRULED: "warning",
    W.ANLAGE_N_TRIP_DAYS_MISSING: "warning",
    W.ANLAGE_N_TRIP_ABROAD_RATE_MISSING: "info",
    W.ANLAGE_N_TRIP_COST_OTHER_YEAR: "info",
    W.ANLAGE_N_TRIP_OVER_REIMBURSED: "warning",
    W.ANLAGE_N_TRIP_BOOKING_GONE: "warning",
    W.ANLAGE_N_TRIPS_UNASSIGNED: "warning",
    W.RETURN_PROGRESSION_PROVISIONAL: "info",
    W.RETURN_BENEFIT_POSSIBLE_DOUBLE: "warning",
    W.RETURN_BENEFIT_BOOKED: "warning",
    W.RETURN_CHILDREN_MISMATCH: "info",
    W.RETURN_KINDERGELD_APPLY: "info",
    W.RETURN_CHILD_OVER_18: "warning",
    W.RETURN_CHILDCARE_UNTIL_14: "info",
    W.RETURN_DONATION_OVER_CAP: "info",
    W.RETURN_FILING_REQUIRED: "info",
    W.RETURN_QUESTIONNAIRE_OPEN: "info",
    W.RETURN_NOT_MODELLED: "info",
    W.QUESTIONNAIRE_PROVISIONAL: "info",
    W.TAX_EXPORT_QUESTIONS_OPEN: "info",
}
del W

SourceKind = Literal[
    "allocation",
    "transaction",
    "document",
    "property",
    "price_split",
    "acquisition_cost",
    "loan",
    "tax_input",
    "rule",
    # Phase 4 (docs/phases/phase-4.md §7): a projection's lever row, a loan schedule entry
    # (id = the synthetic row's UUID5), an income input row, and the tariff file (no id).
    "scenario",
    "schedule_entry",
    "income_input",
    "tariff",
    # Phase 4b (docs/phases/phase-4b.md §7): a return input row, a questionnaire answer, and
    # the Anlage N rule set file (no id).
    "return_input",
    "questionnaire_answer",
    "anlage_n_rule_set",
]
# The sources that are a rule file rather than a record: they carry no id.
_FILE_SOURCES = frozenset({"rule", "tariff", "anlage_n_rule_set"})


class SourceRef(Schema):
    """What a figure came from (principle 2). `rule` is the rule set and `tariff` the income
    tax tariff file (no id); every other kind names its record."""

    kind: SourceKind
    id: UUID | None = None
    amount: Money | None = None

    @model_validator(mode="after")
    def _id_unless_rule(self) -> Self:
        if (self.id is None) != (self.kind in _FILE_SOURCES):
            raise ValueError("every source but the rule set and the tariff names its record")
        return self


class DraftWarning(Schema):
    """A warning as data; the frontend holds the German text. params are strings (amounts as
    decimal strings, dates ISO) so the draft's JSON is the same before and after a round trip.
    severity defaults from WARNING_SEVERITY and must agree with it."""

    code: WarningCode
    severity: Severity
    params: dict[str, str] = Field(default_factory=dict)
    refs: list[SourceRef] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _default_severity(cls, data: Any) -> Any:
        if isinstance(data, dict) and "severity" not in data and "code" in data:
            try:
                return data | {"severity": WARNING_SEVERITY[WarningCode(data["code"])]}
            except ValueError:
                return data
        return data

    @model_validator(mode="after")
    def _severity_fixed(self) -> Self:
        if self.severity != WARNING_SEVERITY[self.code]:
            raise ValueError(f"{self.code} has severity {WARNING_SEVERITY[self.code]}")
        return self


# --- §5.1: the tax year of a payment ---------------------------------------------------


class PaymentFacts(Schema):
    """What §5.1 reads. due_on is resolved by the service before the rule runs (§5.1 step 4):
    the loan schedule entry, the tenancy's rent_due_day, or the service period's first day."""

    allocation_id: UUID | None = None
    booking_date: date
    value_date: date | None = None
    amount: Money
    category: AllocationCategory
    recurring: bool = False
    service_period: ServicePeriod | None = None
    due_on: date | None = None


class TaxYearNote(StrEnum):
    DUE_DATE_MISSING = "due_date_missing"  # recurring, one economic year, no due date known
    YEAR_END_STRADDLE = "year_end_straddle"  # value date in another year (§5.1 step 5)


class TaxYearResult(Schema):
    year: TaxYear
    rule: Literal["paid", "short_period_shift"]
    notes: list[TaxYearNote] = Field(default_factory=list)


class AllocationFact(PaymentFacts):
    """A confirmed allocation as the draft sees it. Amount signed (income +, costs −); a 0.00
    row may be present and is ignored by every rule (D70). invoice_net is this allocation's
    share of the linked invoice extraction's amount_net (a magnitude), for the 15 % tracker
    (D56): the whole net for a payment of the whole bill, net × part ÷ gross for one part of a
    bill split by its lines (phase 2 D135)."""

    allocation_id: UUID
    transaction_id: UUID | None = None
    property_id: UUID | None = None  # None: the account's line without a property (warning)
    unit_id: UUID | None = None
    tenancy_id: UUID | None = None
    loan_id: UUID | None = None
    document_id: UUID | None = None
    invoice_net: PositiveMoney | None = None
    counterparty_iban_masked: MaskedIban | None = None
    # Phase 6 D161: the purpose of the line's account. The draft sums rental-purpose rows only;
    # a private row (hh_property_cost with the property and the bill) is that bill's proof of
    # payment, never a cost. Rental unless stated, so every phase 3-5 fact keeps its meaning;
    # services/tax sets it from step 2.
    account_purpose: AccountPurpose = AccountPurpose.RENTAL


class ReceiptState(StrEnum):
    """What proves one payment of the sources drawer (§7.13 follow-up, rules/receipt_proof.py):
    a linked Beleg, a bill the checklist asks for and none linked, a contract or recurring
    document of the property, its loan or its tenancy, or the bank statement alone."""

    LINKED = "linked"
    MISSING = "missing"
    CONTRACT = "contract"
    BANK = "bank"


class ReceiptProof(StrEnum):
    """The kind of document that proves a payment (rules/receipt_proof.py PROOF_BY_CATEGORY)."""

    BILL = "bill"  # its own invoice (cost_receipt, D64)
    BANK_STATEMENT = "bank_statement"  # the statement line itself
    LEASE = "lease"  # Mietvertrag
    LOAN_CONTRACT = "loan_contract"  # Darlehensvertrag or Zinsbescheinigung
    HAUSGELD_PLAN = "hausgeld_plan"  # Wirtschaftsplan or Hausgeldabrechnung
    MANAGEMENT_CONTRACT = "management_contract"  # Verwaltervertrag
    GRUNDSTEUERBESCHEID = "grundsteuerbescheid"
    PURCHASE_CONTRACT = "purchase_contract"  # Kaufvertrag


class SourcePayment(AllocationFact):
    """One payment of the sources drawer (GET …/anlage-v/sources): the AllocationFact the draft
    reads, plus what proves it (principle 7; read by no tax rule):
    - receipt_missing (phase 10 §7.13 (c) 4, D315): a counted rental payment of a category
      whose bill the checklist asks for (cost_receipt, D64) with no Beleg linked, so the drawer
      says „Rechnung fehlt“ with „Rechnung hochladen“; equal to receipt = missing.
    - receipt, proof and the proof document (§7.13 follow-up, rules/receipt_proof.py): linked
      (the Beleg on the payment), missing, contract (the lease, loan contract, Wirtschaftsplan,
      Verwaltervertrag, Grundsteuerbescheid or Kaufvertrag the checklist holds, or none) or bank
      (the statement is enough). The document is named by its type and subtype only, never its
      title, which can name a tenant (D5). proof_unassigned: a contract payment tied to no
      tenancy or loan where the property has several, so no document can be checked."""

    receipt_missing: bool = False
    receipt: ReceiptState = ReceiptState.BANK
    proof: ReceiptProof = ReceiptProof.BANK_STATEMENT
    proof_document_id: UUID | None = None
    proof_document_type: DocumentType | None = None
    proof_document_subtype: DocumentSubtype | None = None
    proof_unassigned: bool = False


# --- §5.2 AfA and §5.3 the 15 % tracker ------------------------------------------------


class AfaCostRow(Schema):
    """An acquisition cost row of the property record. paid_by: the confirmed acquisition_cost
    allocations the service paired with it (same document, else the same amount); empty =
    `afa.cost_row_unpaid` for a row without a document (paid_on alone does not count: it may
    have been paid privately), and the draft's `payment_proof.missing` for a row with one
    (D143)."""

    id: UUID
    kind: AcquisitionCostKind
    amount: PositiveMoney
    paid_on: date | None = None
    document_id: UUID | None = None
    paid_by: list[UUID] = Field(default_factory=list)


class AfaSplit(Schema):
    id: UUID
    source: PriceSplitSource
    building_share: BuildingShare
    evidence_document_id: UUID | None = None


class _AllocationOrTaxInput(Schema):
    """A cost the 15 % test or the AfA basis names: a confirmed allocation, or (D137) a
    private_cost tax input. Exactly one of the two ids."""

    allocation_id: UUID | None = None
    tax_input_id: UUID | None = None

    @model_validator(mode="after")
    def _one_source(self) -> Self:
        if (self.allocation_id is None) == (self.tax_input_id is None):
            raise ValueError("an allocation or a tax input, exactly one")
        return self

    @property
    def source_key(self) -> tuple[str, UUID]:
        if self.allocation_id is not None:
            return ("allocation", self.allocation_id)
        assert self.tax_input_id is not None
        return ("tax_input", self.tax_input_id)

    def source_ref(self) -> SourceRef:
        kind, id_ = self.source_key
        return SourceRef(kind=kind, id=id_)


class BasisAddition(_AllocationOrTaxInput):
    """Herstellungskosten added to the AfA basis in the year paid, accruing from 1 January of
    that year (§5.2). The amount is gross: input VAT a VAT-exempt landlord cannot deduct is part
    of the Herstellungskosten (§9b Abs. 1 EStG); only the 15 % test itself is net (§5.3).
    Since D137 it may be a private_cost row (tax_input_id) moved by the 15 % crossing."""

    tax_year: TaxYear
    amount: PositiveMoney
    reason: Literal["herstellung", "limit_exceeded"]


class UsefulLifeFact(Schema):
    """A useful_life tax input in force (D79): from from_year on, the AfA runs over `years`
    from that year's book value (R 7.4 Abs. 9 EStR), until a later row takes over."""

    tax_input_id: UUID
    from_year: TaxYear
    years: int = Field(ge=1)
    document_id: UUID | None = None


class MovableAssetFact(Schema):
    """A movable_asset tax input in force (D80): its own linear AfA from from_year; when
    in_purchase_price, its basis leaves the building's AfA basis."""

    tax_input_id: UUID
    label: Literal["einbaukueche"]
    from_year: TaxYear
    amount: PositiveMoney  # its share of the purchase price, gross (or its own price)
    useful_life_years: int = Field(ge=1, le=25)
    in_purchase_price: bool = True
    document_id: UUID | None = None


class PriceRenovationFact(Schema):
    """A price_renovation tax input in force that counts (D287: claimed or accepted, its work
    begun on or after the handover): its gross amount leaves the building's share of the AfA
    basis, its net counts in the 15 % test as work done on period_end, and within the limit it
    is Erhaltungsaufwand in the year of paid_on."""

    tax_input_id: UUID
    amount: PositiveMoney
    amount_net: PositiveMoney
    period_start: date
    period_end: date
    paid_on: date
    document_id: UUID | None = None


class AfaFacts(Schema):
    property_id: UUID
    purchase_price: PositiveMoney
    build_year: Year
    purchase_date: date  # Übergang; the AfA starts in its month
    ownership_ended_on: date | None = None
    cost_rows: list[AfaCostRow] = Field(default_factory=list)
    split: AfaSplit | None = None
    additions: list[BasisAddition] = Field(default_factory=list)
    # acquisition_cost and purchase_price allocations: evidence only, never summed (D55)
    allocations: list[AllocationFact] = Field(default_factory=list)
    useful_lives: list[UsefulLifeFact] = Field(default_factory=list)  # in force only (D79)
    movable_assets: list[MovableAssetFact] = Field(default_factory=list)  # in force only (D80)
    price_renovation: PriceRenovationFact | None = None  # D287, only while it counts


AfaMethod = Literal["statutory", "useful_life"]


class AfaLine(Schema):
    """wk.afa for one tax year. amount, basis and rate are None without a selected split.

    method (D79): `statutory` is the rate by completion year (rate set; the useful-life fields,
    book_value_start and remaining_months None); `useful_life` is the shorter actual useful
    life of a Gutachten, the book value at the start of the year spread over the months of that
    life remaining at its start (rate None)."""

    tax_year: TaxYear
    amount: NonNegativeMoney | None
    # (price + Σ cost rows) × share − the movable assets bought with the flat, before additions
    basis: NonNegativeMoney | None
    additions: NonNegativeMoney = Decimal("0")  # Σ additions of years ≤ tax_year
    rate: Rate | None
    months: int = Field(ge=0, le=12)
    method_code: Literal[1, 2] | None  # Z33: 1 linear / wie Vorjahr, 2 laut Erläuterung
    method: AfaMethod = "statutory"
    useful_life_years: int | None = None  # the governing useful_life row's years
    useful_life_from_year: TaxYear | None = None  # and its first year
    book_value_start: NonNegativeMoney | None = None  # basis + additions − earlier AfA
    remaining_months: int | None = Field(default=None, ge=0)  # of the useful life, at its start
    # D80: the movable assets' bases taken out of the building's share (0 without one)
    movable_deducted: NonNegativeMoney = Decimal("0.00")
    sources: list[SourceRef] = Field(default_factory=list)
    warnings: list[DraftWarning] = Field(default_factory=list)


class MovableAfaLine(Schema):
    """wk.afa_movable for one asset and tax year (D80): linear over useful_life_years from the
    AfA start month of from_year (§7 Abs. 1 EStG), pro rata by the months owned; the last year
    takes the rest, then 0.00.

    basis = amount × (price + Σ cost rows) ÷ price when in_purchase_price (its share of the
    Nebenkosten goes with it), else amount. book_value_start is the basis less the AfA of
    earlier years; remaining_months the months of the life left at the start of the year."""

    tax_input_id: UUID
    label: Literal["einbaukueche"]
    tax_year: TaxYear
    amount: NonNegativeMoney
    price_amount: PositiveMoney  # the input's amount
    basis: PositiveMoney
    in_purchase_price: bool
    useful_life_years: int = Field(ge=1, le=25)
    from_year: TaxYear
    months: int = Field(ge=0, le=12)
    book_value_start: NonNegativeMoney
    remaining_months: int = Field(ge=0)
    method_code: Literal[1, 2] | None  # Z42: 1 wie Vorjahr, 2 laut Erläuterung (first year)
    sources: list[SourceRef] = Field(default_factory=list)
    warnings: list[DraftWarning] = Field(default_factory=list)


class CountedCost(_AllocationOrTaxInput):
    """A cost the 15 % test counts: an allocation (booking_date set), or since D137 a
    private_cost row (tax_input_id, no booking_date: the row has a tax year, not a bank line)."""

    booking_date: date | None = None
    tax_year: TaxYear
    gross: PositiveMoney
    net: PositiveMoney
    net_source: Literal["invoice", "estimated"]


class LimitFacts(Schema):
    afa: AfaFacts
    # Counted: repairs and renovation; every other allocation only names the bills a bank line
    # paid, so a private_cost row with such a Beleg is left out (D135, D137).
    allocations: list[AllocationFact] = Field(default_factory=list)
    tax_inputs: list[TaxInputFact] = Field(default_factory=list)


class LimitStatus(Schema):
    tax_year: TaxYear
    basis_building_cost: NonNegativeMoney | None  # None without a split
    limit: NonNegativeMoney | None
    window_start: date
    window_end: date
    counted: list[CountedCost] = Field(default_factory=list)
    used_net: NonNegativeMoney
    # used_net ÷ limit × 100, one decimal, half-up: how much of the 15 % allowance is used
    # ("bisher 14,2 %"); above 100.0 once exceeded. None without a split.
    ratio_percent: Percent | None
    exceeded: bool
    exceeded_in_year: TaxYear | None = None
    basis_additions: list[BasisAddition] = Field(default_factory=list)
    warnings: list[DraftWarning] = Field(default_factory=list)


# --- Facts of the draft (§5.11) --------------------------------------------------------


class TaxProperty(Schema):
    id: UUID
    label: str
    kind: PropertyKind
    address: Address | None = None
    build_year: Year
    notarized_on: date | None = None
    purchase_date: date  # Übergang
    ownership_ended_on: date | None = None
    purchase_price: PositiveMoney
    living_area_m2: LivingArea | None = None  # D71
    grundsteuer_reference: str | None = None  # header.aktenzeichen


class TaxOwner(Schema):
    owner_id: UUID
    share: Fraction


class TaxUnit(Schema):
    id: UUID
    label: str
    floor_area_m2: Area


class TaxRent(Schema):
    effective_from: date
    cold_rent: NonNegativeMoney
    operating_costs_prepayment: NonNegativeMoney = Decimal("0")


class TaxTenancy(Schema):
    """No party names (D5): a tenancy is its unit, dates, terms and rent rows in force."""

    id: UUID
    unit_id: UUID
    start_date: date
    end_date: date | None = None
    rent_due_day: int = Field(default=3, ge=1, le=28)
    operating_costs_terms: OperatingCostsTerms = OperatingCostsTerms.PREPAYMENT
    rents: list[TaxRent] = Field(default_factory=list)


class TaxLoan(Schema):
    id: UUID
    lender: str  # the Einzelangabe on Z46


class AccountCoverage(Schema):
    account_id: UUID
    covered_through: date | None = None  # last day of reconciled statements


class OpenLines(Schema):
    count: int = Field(ge=0)
    sum: Money = Decimal("0")


class PaymentProofFact(Schema):
    """Phase 3 D143: a payment_proof document linked to a bill (document_link target
    `document`). amount: the magnitude its current reading states; None when it was not read
    or states no amount (the proof then counts: the user linked it from the to-do)."""

    proof_document_id: UUID
    bill_document_id: UUID
    amount: NonNegativeMoney | None = None


class UnlinkedProofFact(Schema):
    """Phase 3 D149: a payment_proof document linked to no bill, of this property or of none.
    amount: the magnitude its current reading states; None when not read (never offered)."""

    proof_document_id: UUID
    amount: NonNegativeMoney | None = None


class DraftFacts(Schema):
    """Everything draft() reads, built by services/tax.py. allocations: every confirmed
    allocation of the property, all years (the 15 % window, §82b and the AfA additions reach
    back); the rules give each its year by §5.1. checklist: the phase 1 checklist facts; draft
    adds the phase 3 parts (allocations, market rents) from its own facts before it runs
    build_checklist for `today`. pending: proposed and unmatched lines of the year."""

    property: TaxProperty
    owners: list[TaxOwner] = Field(default_factory=list)
    units: list[TaxUnit] = Field(default_factory=list)
    tenancies: list[TaxTenancy] = Field(default_factory=list)
    split: AfaSplit | None = None
    cost_rows: list[AfaCostRow] = Field(default_factory=list)
    loans: list[TaxLoan] = Field(default_factory=list)
    allocations: list[AllocationFact] = Field(default_factory=list)
    tax_inputs: list[TaxInputFact] = Field(default_factory=list)
    checklist: ChecklistFacts | None = None
    today: date | None = None
    coverage: list[AccountCoverage] = Field(default_factory=list)
    pending: OpenLines = OpenLines(count=0)
    # Phase 3 D143: every payment proof linked to a bill of the property.
    payment_proofs: list[PaymentProofFact] = Field(default_factory=list)
    # Phase 3 D149: the payment proofs linked to no bill, offered on a bill's to-do when one
    # fits its amount.
    unlinked_proofs: list[UnlinkedProofFact] = Field(default_factory=list)
    # Phase 3 D150: per bill (document id), the amounts of the cost lines its current reading
    # states; the rules use them only when they sum to the bill's combined total.
    bill_parts: dict[UUID, list[Money]] = Field(default_factory=dict)
    # Phase 3 D287: the tax years whose Einkommensteuerbescheid is confirmed (a bescheid_zve
    # income input in force); a claimed seller's renovation then asks whether it was accepted.
    assessed_years: list[TaxYear] = Field(default_factory=list)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        unit_ids = {u.id for u in self.units}
        if any(t.unit_id not in unit_ids for t in self.tenancies):
            raise ValueError("every tenancy must be on one of the units")
        if (self.checklist is None) != (self.today is None):
            raise ValueError("checklist facts and today come together")
        if self.checklist is not None and self.checklist.property_id != self.property.id:
            raise ValueError("the checklist facts are the property's")
        return self


# --- Rule results and the draft --------------------------------------------------------


class LineAmount(Schema):
    """A line's amount as a rule returns it (sign: see the module docstring). ticked is for
    a flag line (Z24) and amount is then None."""

    key: str
    amount: Money | None = None
    ticked: bool | None = None
    sources: list[SourceRef] = Field(default_factory=list)
    provisional: bool = False
    einzelangaben: list[str] = Field(default_factory=list)  # Z46: the lenders


class RoomRent(Schema):
    unit_id: UUID
    label: str
    amount: Money


class UnitRow(Schema):
    """One Z13 row per Wohnung (D71): the flat (wohnung = property) with its rooms listed, or an
    MFH unit (wohnung = unit). pre_handover: the part booked before the handover (D63).
    area_m2 None: an ETW or EFH with no Wohnfläche and no units, so no area is known; the
    to-do income.living_area_missing asks for it (phase 2 D139)."""

    wohnung: Literal["property", "unit"]
    id: UUID
    label: str
    area_m2: Area | None = None
    area_source: Literal["living_area", "units"]
    amount: Money
    pre_handover: Money = Decimal("0")
    rooms: list[RoomRent] = Field(default_factory=list)
    sources: list[SourceRef] = Field(default_factory=list)


class TrackedAmount(Schema):
    """Booked, not deductible this year (Tilgung, Erhaltungsrücklage)."""

    category: AllocationCategory
    amount: NonNegativeMoney
    count: int = Field(ge=0)
    sources: list[SourceRef] = Field(default_factory=list)


class MovedPayment(Schema):
    """A payment booked in the draft's year that §5.1 counts in another year (or vice versa)."""

    allocation_id: UUID
    booking_date: date
    category: AllocationCategory
    amount: Money
    tax_year: TaxYear
    rule: Literal["paid", "short_period_shift"]


class RuleLines(Schema):
    """What a line rule (§5.4–5.7, 5.10) returns for one tax year."""

    tax_year: TaxYear
    lines: list[LineAmount] = Field(default_factory=list)
    unit_rows: list[UnitRow] = Field(default_factory=list)
    tracked: list[TrackedAmount] = Field(default_factory=list)
    basis_additions: list[BasisAddition] = Field(default_factory=list)
    pre_handover: list[SourceRef] = Field(default_factory=list)
    excluded_open: OpenLines = OpenLines(count=0)
    warnings: list[DraftWarning] = Field(default_factory=list)


class ReducedRentCheck(Schema):
    """§5.8 per Wohnung, monthly figures. market_warm = cold_rent_per_m2 × area + the year's
    umlagefähige costs ÷ months owned. ratio_percent: agreed ÷ market_warm, one decimal; the
    thresholds compare the exact ratio. cut_percent only below 50 %."""

    wohnung: Literal["property", "unit"]
    id: UUID
    agreed_warm: NonNegativeMoney
    area_m2: Area
    market_cold_per_m2: PositiveMoney | None = None
    umlagefaehig_monthly: NonNegativeMoney | None = None
    market_warm: PositiveMoney | None = None
    ratio_percent: Percent | None = None
    outcome: Literal["full", "prognosis_needed", "partial", "no_market_rent"]
    cut_percent: int | None = Field(default=None, ge=1, le=100)
    sources: list[SourceRef] = Field(default_factory=list)


class ReducedRentResult(Schema):
    tax_year: TaxYear
    checks: list[ReducedRentCheck] = Field(default_factory=list)
    warnings: list[DraftWarning] = Field(default_factory=list)


class DraftLine(LineAmount):
    zeile_from: int | None = None
    zeile: int | None = None
    kennzahl: str | None = None
    label: str
    amount_rounded: int | None = None  # whole euros for the field sheet (D60)
    notes: list[str] = Field(default_factory=list)


class RuleSetStamp(Schema):
    tax_year: TaxYear
    version: str
    form_year: TaxYear
    form_status: FormStatus


class DraftHeader(Schema):
    address: Address | None = None
    aktenzeichen: str | None = None
    contract_date: date | None = None  # notarized_on
    transfer_date: date  # purchase_date
    completed: Year
    sold: date | None = None
    living_area_m2: Area | None = None


class DraftTotals(Schema):
    income: Money
    costs: Money
    result: Money
    income_rounded: int
    costs_rounded: int
    result_rounded: int


class OwnerResult(Schema):
    owner_id: UUID
    share: Fraction
    amount: Money
    amount_rounded: int


class Coverage(Schema):
    months_owned: int = Field(ge=0, le=12)  # handover month (or January) to December or the end
    months_covered: int = Field(ge=0, le=12)  # months whose last day ≤ covered_through
    covered_through: date | None = None  # the earliest across the accounts


class PurchaseSummary(Schema):
    """GET /properties/{id}/purchase-summary (phase 10, mockup 25): the Nebenkosten's Summe and
    the AfA line of the selected split, both from the facts the Anlage V draft reads, so they
    cannot drift from it. acquisition_costs_total is Σ the cost rows the basis adds to the
    price (rules.tax.afa.cost_rows_total), served with or without a split. afa is the draft's
    wk.afa line for afa.tax_year: the property's last available year (today's, the purchase
    year if later, the year ownership ended if earlier) or, without a rule set for it, the
    latest earlier one that has one; None when no such year has a rule set. afa.basis None:
    no split selected."""

    acquisition_costs_total: NonNegativeMoney
    acquisition_cost_count: int = Field(ge=0)
    afa: AfaLine | None = None


class AnlageVDraft(Schema):
    property_id: UUID
    tax_year: TaxYear
    rule_set: RuleSetStamp
    header: DraftHeader
    lines: list[DraftLine] = Field(default_factory=list)
    unit_rows: list[UnitRow] = Field(default_factory=list)
    totals: DraftTotals
    owners: list[OwnerResult] = Field(default_factory=list)
    afa: AfaLine | None = None
    movable_assets: list[MovableAfaLine] = Field(default_factory=list)  # D80, wk.afa_movable
    tracked_not_deductible: list[TrackedAmount] = Field(default_factory=list)
    moved_to_other_year: list[MovedPayment] = Field(default_factory=list)
    pre_handover: list[SourceRef] = Field(default_factory=list)
    excluded_open: OpenLines = OpenLines(count=0)
    warnings: list[DraftWarning] = Field(default_factory=list)
    missing_documents: list[ChecklistItem] = Field(default_factory=list)
    limit_15: LimitStatus | None = None
    reduced_rent: ReducedRentResult | None = None
    coverage: Coverage
    tax_free_from: date | None = None  # §23, D68


# --- Exports (§12, D65) ----------------------------------------------------------------


class TaxExportKind(StrEnum):
    FIELD_SHEET = "field_sheet"
    ARCHIVE = "archive"
    ANLAGE_N_SHEET = "anlage_n_sheet"  # phase 4b D104: one owner's Anlage N sheet


class TaxExportCreate(Schema):
    tax_year: TaxYear
    kind: TaxExportKind


class TaxExport(Record):
    """A stored export (immutable). The draft it was built from is in the row's `draft`
    column; the API returns it with the file's signed download URL, not inline."""

    # Exactly one of the two (migration 0018): an Anlage V export names its property, an
    # Anlage N sheet its owner (phase 4b D104).
    property_id: UUID | None = None
    owner_id: UUID | None = None
    tax_year: TaxYear
    kind: TaxExportKind
    rule_set_version: str
    form_year: TaxYear
    form_status: FormStatus
    file_sha256: Sha256Hex
    size_bytes: int = Field(gt=0)
    created_by: UUID | None = None

    @model_validator(mode="after")
    def _one_subject(self) -> Self:
        if (self.property_id is None) == (self.owner_id is None):
            raise ValueError("an export names its property or its owner, not both")
        if (self.owner_id is not None) != (self.kind is TaxExportKind.ANLAGE_N_SHEET):
            raise ValueError("an Anlage N sheet names its owner; every other export a property")
        return self
