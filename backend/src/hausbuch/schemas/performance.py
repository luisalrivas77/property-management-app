"""Phase 4: performance (docs/phases/phase-4.md §4, §5, §7).

Four groups:
- The income tax tariff as data (Tariff, TariffZone, SocialInsurance): loaded from
  rules/tax/tariffs/<year>.yaml by registry.tariff (D81). A year without a file gets the latest
  earlier file, marked `reused_from`.
- Household income inputs (D83): one append-only table `income_input` (migration 0016) with a
  typed `value` per kind, like tax_input (D58).
- Scenarios (D87): the levers of a projection, one append-only table `projection_scenario`.
- The results of the pure rules in hausbuch.rules.performance and rules.tax.tariff (§5): the
  tax breakdown and effect (D82), the household zvE estimate (D84), the year figures of actual
  and projected years alike (D85, D86, D91), the sale (D88, D89) and the projection.
- The Nebenkostenpauschale rise test (D155): the cost level when each Pauschale was set and
  today, and per flat-rate tenancy its share of the rise and the to-do's verdict; the
  figures of the letter that tells a tenant (D155 (7)).

Sign conventions: year figures are magnitudes as the screen shows them (rent in, costs out);
`taxable_result`, `tax_effect.effect`, `umlagen_net`, `net_cash` and `flat_rate_gap_monthly`
are signed (a saving is a negative tax effect). Money is Decimal; nothing here is a float.
"""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from .allocation import AllocationCategory
from .common import (
    _STRING_ONLY,
    Fraction,
    Money,
    NonNegativeMoney,
    Percent,
    PositiveMoney,
    Rate,
    ReturnRate,
    Schema,
    TariffCoefficient,
    TaxRate,
    TaxYear,
    VacancyMonths,
    _string_schema,
)
from .enums import IncomeInputKind, StateCode
from .tax import RuleSetStamp, SourceRef

# Error codes the schemas raise inside a validation message; rules/errors.py holds the same
# strings with the other phase 4 codes (schemas do not import rules).
ZERO_MONEY = Decimal("0.00")
INCOME_INPUT_SCOPE_INVALID = "income_input.scope_invalid"
TARIFF_INVALID = "tariff.invalid"

# --- The tariff as data (§4, D81) ------------------------------------------------------


class TariffZone(Schema):
    """One zone of §32a Abs. 1 EStG, for the whole-euro zvE x of one person.

    zero: 0. progressive: (a·v + b)·v + c with v = (x − offset) / 10,000. linear: rate·x − c.
    The tax is floored to whole euros by the rule (§32a Abs. 1 S. 6), not here."""

    up_to: int | None = Field(ge=0)  # last whole euro of the zone; None = open
    kind: Literal["zero", "progressive", "linear"]
    a: TariffCoefficient | None = None
    b: TariffCoefficient | None = None
    c: TariffCoefficient = Decimal("0")
    offset: int | None = Field(default=None, ge=0)
    rate: Rate | None = None

    @model_validator(mode="after")
    def _parameters(self) -> Self:
        given = {k for k in ("a", "b", "offset", "rate") if getattr(self, k) is not None}
        needed = {
            "zero": set(),
            "progressive": {"a", "b", "offset"},
            "linear": {"rate"},
        }[self.kind]
        if given != needed:
            raise ValueError(f"{TARIFF_INVALID}: a {self.kind} zone takes {sorted(needed)}")
        if self.kind == "zero" and self.c != 0:
            raise ValueError(f"{TARIFF_INVALID}: a zero zone has no c")
        return self


class SocialInsurance(Schema):
    """The employee's shares and the caps of one year (D84). health_rate is the employee half
    of the general rate (§241 SGB V), health_extra_rate half the average Zusatzbeitrag,
    care_rate half the Pflegeversicherung rate (no childless surcharge, no Saxony split)."""

    pension_rate: Rate
    unemployment_rate: Rate  # listed for completeness; never deducted (D84)
    health_rate: Rate
    health_extra_rate: Rate
    care_rate: Rate
    bbg_pension: PositiveMoney  # Beitragsbemessungsgrenze RV, per year
    bbg_health: PositiveMoney  # Beitragsbemessungsgrenze KV/PV, per year
    health_deductible_share: Rate = Decimal("0.96")  # §10 Abs. 1 Nr. 3 S. 4 EStG


# Phase 4b additions to the tariff file (docs/phases/phase-4b.md §4, D109, D112). Optional
# blocks, so a tariff without them still loads; the whole-return estimate needs them.


class ChildFigures(Schema):
    allowance_per_parent: PositiveMoney  # §32 Abs. 6 S. 1, Kinderfreibetrag per parent
    bea_per_parent: PositiveMoney  # §32 Abs. 6 S. 1, Betreuungs-/Erziehungs-/Ausbildungsbedarf
    kindergeld_monthly: PositiveMoney  # §66 Abs. 1


class HouseholdServicesCaps(Schema):
    """§35a Abs. 1–3 EStG: 20 % of the labour cost, capped per class (the credit, not the
    cost)."""

    rate: Rate = Decimal("0.20")
    handwerker: PositiveMoney = Decimal("1200")  # Abs. 3
    haushaltsnah: PositiveMoney = Decimal("4000")  # Abs. 2
    minijob: PositiveMoney = Decimal("510")  # Abs. 1


class BurdenBand(Schema):
    """One band of the zumutbare Belastung (§33 Abs. 3 EStG); up_to None = above the last."""

    up_to: PositiveMoney | None
    rate_single: Rate  # no child, Grundtarif
    rate_joint: Rate  # no child, Splittingtarif
    rate_one_two_children: Rate
    rate_three_plus: Rate


class ChildcareFigures(Schema):
    """§10 Abs. 1 Nr. 5 EStG: two thirds became 80 % from 2025, cap 4,800 per child."""

    share: Rate = Decimal("0.80")
    cap_per_child: PositiveMoney = Decimal("4800")
    max_age: int = Field(default=14, ge=1)  # before the 14th birthday


class Tariff(Schema):
    """The income tax tariff of one tax year and the defaults the zvE estimate needs (§4).

    reused_from: set by registry.tariff when the year has no file of its own and the latest
    earlier file stands in (D81); `tax_year` is then the year asked for."""

    tax_year: TaxYear
    version: str = Field(min_length=1)
    source_url: str = Field(min_length=1)
    reused_from: TaxYear | None = None
    zones: list[TariffZone] = Field(min_length=2)  # §32a Abs. 1, contiguous
    soli_rate: Rate = Decimal("0.055")  # §4 S. 1 SolZG
    soli_mitigation_rate: Rate = Decimal("0.119")  # §4 S. 2 SolZG
    soli_free_limit_joint: PositiveMoney  # §3 Abs. 3 SolZG
    soli_free_limit_single: PositiveMoney
    church_tax_rates: dict[StateCode, Rate]  # every Bundesland
    employee_allowance: NonNegativeMoney  # §9a S. 1 Nr. 1a EStG
    special_expenses_allowance: NonNegativeMoney  # §10c EStG, per owner
    social_insurance: SocialInsurance
    # Phase 4b (D109, D112)
    children: ChildFigures | None = None
    household_services: HouseholdServicesCaps | None = None
    childcare: ChildcareFigures | None = None
    donation_cap_share: Rate = Decimal("0.20")  # §10b Abs. 1 S. 1 Nr. 1 EStG, of the GdE
    # §46 Abs. 2 Nr. 1 EStG: other income or Lohnersatzleistungen above this → filing required
    filing_threshold_progression: NonNegativeMoney = Decimal("410.00")
    extraordinary_burden_bands: list[BurdenBand] | None = None  # §33 Abs. 3 (reminder only)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        problems = []
        zones = self.zones
        if zones[0].kind != "zero":
            problems.append("the first zone is the Grundfreibetrag (kind zero)")
        if zones[-1].up_to is not None:
            problems.append("the last zone is open (up_to null)")
        bounds = [z.up_to for z in zones[:-1]]
        if any(b is None for b in bounds) or bounds != sorted(set(bounds)):  # type: ignore[type-var]
            problems.append("zones must be contiguous: up_to strictly increasing, one open end")
        for before, zone in zip(zones, zones[1:], strict=False):
            if zone.kind == "progressive" and zone.offset != before.up_to:
                problems.append("a progressive zone counts from the previous zone's up_to")
        if set(self.church_tax_rates) != set(StateCode):
            problems.append("church_tax_rates names every Bundesland exactly once")
        if self.reused_from is not None and self.reused_from >= self.tax_year:
            problems.append("reused_from is an earlier year")
        if self.soli_free_limit_single >= self.soli_free_limit_joint:
            problems.append("the joint Freigrenze is the larger one")
        if self.extraordinary_burden_bands is not None:
            bands = self.extraordinary_burden_bands
            tops = [b.up_to for b in bands[:-1]]
            if not bands or bands[-1].up_to is not None:
                problems.append("the last burden band is open (up_to null)")
            elif any(t is None for t in tops) or tops != sorted(set(tops)):  # type: ignore[type-var]
                problems.append("burden bands: up_to strictly increasing, one open end")
        if problems:
            raise ValueError(f"{TARIFF_INVALID}: {'; '.join(problems)}")
        return self


class TariffStamp(Schema):
    """Which tariff a figure was computed with (shown with every projection)."""

    tax_year: TaxYear
    version: str
    reused_from: TaxYear | None = None


# --- Owners as the tariff sees them ----------------------------------------------------


class OwnerTaxProfile(Schema):
    """An owner's church tax status (§5.1 church_tax). No name, no Steuer-ID."""

    owner_id: UUID
    church_tax: bool = False
    tax_state: StateCode | None = None

    @model_validator(mode="after")
    def _state_with_church(self) -> Self:
        if self.church_tax and self.tax_state is None:
            raise ValueError("church tax needs the Bundesland (tax_state)")
        return self


# --- Income inputs (D83, §6, §7) -------------------------------------------------------


class ExpectedGrossPay(Schema):
    amount: NonNegativeMoney  # the owner's expected Bruttoarbeitslohn of the year


class DeductionsOverride(Schema):
    amount: NonNegativeMoney  # replaces the whole default deduction (D84)


class BescheidZve(Schema):
    amount: Money  # the joint zvE as assessed; document_id on the row


class MarginalRateOverride(Schema):
    rate: TaxRate  # incl. Soli and church tax


IncomeInputValue = ExpectedGrossPay | DeductionsOverride | BescheidZve | MarginalRateOverride

K = IncomeInputKind
INCOME_INPUT_VALUES: dict[IncomeInputKind, type[Schema]] = {
    K.EXPECTED_GROSS_PAY: ExpectedGrossPay,
    K.DEDUCTIONS_OVERRIDE: DeductionsOverride,
    K.BESCHEID_ZVE: BescheidZve,
    K.MARGINAL_RATE_OVERRIDE: MarginalRateOverride,
}
# Per owner; the other two are household-level (joint filing: one zvE, one rate). Migration
# 0016's CHECKs say the same.
OWNER_SCOPED = frozenset({K.EXPECTED_GROSS_PAY, K.DEDUCTIONS_OVERRIDE})
del K


def income_value_by_kind(data: Any) -> Any:
    """Parse `value` by `kind`: three kinds share the shape {amount}, so a plain union would
    guess. Used by IncomeInputCreate and the two income_input_recorded payloads."""
    if isinstance(data, dict) and isinstance(data.get("value"), dict):
        try:
            model = INCOME_INPUT_VALUES[IncomeInputKind(data.get("kind"))]
        except ValueError:
            return data  # an unknown kind fails on its own field
        return data | {"value": model.model_validate(data["value"])}
    return data


class IncomeInputCreate(Schema):
    """One income input row as written. A correction is a new row with supersedes_id (a
    current row of the same kind, year and owner); withdrawn = true ends a row without
    replacing it (its value repeats the withdrawn row's). Rows are never changed."""

    owner_id: UUID | None = None
    kind: IncomeInputKind
    tax_year: TaxYear
    document_id: UUID | None = None  # the Bescheid (required for bescheid_zve)
    value: IncomeInputValue
    note: str | None = Field(default=None, max_length=500)
    supersedes_id: UUID | None = None
    withdrawn: bool = False

    @model_validator(mode="before")
    @classmethod
    def _value_by_kind(cls, data: Any) -> Any:
        return income_value_by_kind(data)

    @model_validator(mode="after")
    def _scope(self) -> Self:
        k = self.kind
        problems = []
        if type(self.value) is not INCOME_INPUT_VALUES[k]:
            problems.append("value does not match the kind")
        if (self.owner_id is not None) != (k in OWNER_SCOPED):
            problems.append(
                "owner_id is set exactly for expected_gross_pay and deductions_override"
            )
        if k is IncomeInputKind.BESCHEID_ZVE and self.document_id is None:
            problems.append("a Bescheid's zvE needs the Bescheid as its document")
        if self.withdrawn and self.supersedes_id is None:
            problems.append("a withdrawal supersedes the row it withdraws")
        if problems:
            raise ValueError(f"{INCOME_INPUT_SCOPE_INVALID}: {'; '.join(problems)}")
        return self


class IncomeInputFact(IncomeInputCreate):
    """A stored row as the rules see it: every row of the history, so the rules can tell the
    one in force (not superseded by another row, not withdrawn) from the rest."""

    id: UUID


class IncomeInput(IncomeInputFact):
    """API read model (the table names its timestamp recorded_at, so not Record)."""

    workspace_id: UUID
    recorded_at: datetime
    recorded_by: UUID | None = None


# --- Scenarios (D87) -------------------------------------------------------------------


class LoanLever(Schema):
    loan_id: UUID
    follow_up_rate: Rate | None = None  # None = the loan record's (null there = nominal rate)


class Levers(Schema):
    """What the user sets for a projection (D87). Defaults are the spec's (Q4, Luis)."""

    value_growth: Rate = Decimal("0.02")
    rent_growth: Rate = Decimal("0.02")
    cost_inflation: Rate = Decimal("0.02")
    sale_year: TaxYear
    today_value: PositiveMoney | None = None  # None = the purchase price
    upkeep_per_year: NonNegativeMoney = Decimal("600.00")
    selling_costs_rate: Rate = Decimal("0.0357")
    vacancy_months: VacancyMonths = Decimal("0")
    loans: list[LoanLever] = Field(default_factory=list)

    @model_validator(mode="after")
    def _one_lever_per_loan(self) -> Self:
        ids = [lever.loan_id for lever in self.loans]
        if len(ids) != len(set(ids)):
            raise ValueError("one lever per loan")
        return self


class ScenarioCreate(Schema):
    property_id: UUID
    name: str = Field(min_length=1, max_length=100)
    is_default: bool = False
    levers: Levers
    supersedes_id: UUID | None = None
    withdrawn: bool = False

    @model_validator(mode="after")
    def _withdrawal(self) -> Self:
        if self.withdrawn and self.supersedes_id is None:
            raise ValueError("a withdrawal supersedes the scenario it withdraws")
        return self


class Scenario(ScenarioCreate):
    id: UUID
    workspace_id: UUID
    recorded_at: datetime
    recorded_by: UUID | None = None


# --- Tax effect and the household zvE (§5.1, §5.2) -------------------------------------

RateSource = Literal["estimate", "bescheid", "override"]


class TaxBreakdown(Schema):
    """T(zvE) of D82: Einkommensteuer (splitting, whole euros), Soli and church tax (cents).
    Under a phase 4b household context (D98) it is the assessed tax: est after the
    Günstigerprüfung, less the §35a credit (credit_35a, 0 on the plain tariff)."""

    est: NonNegativeMoney
    credit_35a: NonNegativeMoney = Decimal("0")
    soli: NonNegativeMoney
    church: NonNegativeMoney
    total: NonNegativeMoney

    @model_validator(mode="after")
    def _sum(self) -> Self:
        if self.est - self.credit_35a + self.soli + self.church != self.total:
            raise ValueError("total = est − credit_35a + soli + church")
        if self.est != self.est.to_integral_value():
            raise ValueError("the Einkommensteuer is whole euros (§32a Abs. 1 S. 6)")
        return self


class TaxEffect(Schema):
    """D82: effect = T(zvE_base + R) − T(zvE_base), or R × rate under an override (then the
    two breakdowns are None). effective_rate = effect ÷ R in percent, one decimal half-up,
    None for R = 0; slope (display only) is the tariff's slope at zvE_base including Soli and
    church tax, shown when R = 0."""

    effect: Money
    effective_rate: Percent | None = None
    slope: Percent | None = None
    source: RateSource
    carried_forward: bool = False
    breakdown_with: TaxBreakdown | None = None
    breakdown_without: TaxBreakdown | None = None
    sources: list[SourceRef] = Field(default_factory=list)


class OwnerZve(Schema):
    """One owner's part of the estimate (D84). deductions = the default, the override, or (phase
    4b D98) the Anlage N's applied Werbungskosten + Vorsorge + 36. gross_source says where the
    gross came from: the expected_gross_pay row, or a certificate or the payslip projection, or
    declared_none when the owner said „Kein Arbeitslohn“ for the year (phase 4b D195: gross 0)."""

    owner_id: UUID
    gross: NonNegativeMoney
    gross_source: Literal["expected", "certificate", "payslip", "declared_none"] = "expected"
    deductions: NonNegativeMoney
    deductions_source: Literal["default", "override", "employment"]
    amount: NonNegativeMoney  # max(0, gross − deductions)


class ChildFact(Schema):
    """A child of the household (phase 4b D109; return_input kind child, household scope). No
    name and no other identifier: the birth date decides the months, and it never enters an
    event payload (only months_in_year does). kindergeld_from: the first month Kindergeld is
    paid, when it differs from the birth month."""

    born_on: date
    kindergeld_from: date | None = None

    @model_validator(mode="after")
    def _after_birth(self) -> Self:
        if self.kindergeld_from is not None and self.kindergeld_from < self.born_on.replace(day=1):
            raise ValueError("Kindergeld starts in the birth month or later")
        return self


class HouseholdTaxContext(Schema):
    """What the assessed tax needs beyond the zvE (phase 4b D98, D109, D112), built by
    household_context: the children, the Lohnersatzleistungen after the §32b Abs. 2 reduction,
    church tax paid, the donations within the cap, childcare within the cap, and the §35a
    credit. Without it, the assessed tax is the plain tariff (total_tax)."""

    children: list[ChildFact] = Field(default_factory=list)
    replacement_benefits: NonNegativeMoney = Decimal("0")
    church_tax_paid: NonNegativeMoney = Decimal("0")
    donations: NonNegativeMoney = Decimal("0")
    childcare: NonNegativeMoney = Decimal("0")
    household_services_credit: NonNegativeMoney = Decimal("0")
    sources: list[SourceRef] = Field(default_factory=list)


class ZveEstimate(Schema):
    """zvE_base (D83, D84): the household's taxable income without this property. amount is
    None only under a rate override with nothing else entered for the year."""

    amount: NonNegativeMoney | None
    source: RateSource
    carried_forward: bool = False
    tax_year: TaxYear  # the year whose rows were used (earlier than asked when carried)
    per_owner: list[OwnerZve] = Field(default_factory=list)
    household: HouseholdTaxContext | None = None  # phase 4b D98, when 4b rows exist
    # phase 4b D98: the household's Sonderausgaben beyond the 36 per owner already in the
    # owners' deductions: max(0, church tax paid + donations − 2 × 36) + childcare
    household_deductions: NonNegativeMoney = Decimal("0")
    sources: list[SourceRef] = Field(default_factory=list)

    @model_validator(mode="after")
    def _amount(self) -> Self:
        if self.amount is None and self.source != "override":
            raise ValueError("an estimate or a Bescheid always has an amount")
        parts = sum((o.amount for o in self.per_owner), Decimal("0"))
        expected = max(Decimal("0"), parts - self.household_deductions)
        if self.source == "estimate" and self.per_owner and expected != self.amount:
            raise ValueError("an estimate is the sum of the owners' parts less the household's")
        return self


# --- Year figures (§5.3, D85, D86, D91) -------------------------------------------------


class YearKind(StrEnum):
    ACTUAL = "actual"  # a complete year from confirmed allocations
    ACTUAL_PARTIAL = "actual_partial"  # today's year, as far as booked ("bisher")
    PROJECTED = "projected"  # from the scenario (D86)


class YearFlag(StrEnum):
    SO_FAR = "so_far"  # the current year: what is booked so far
    INCOME_MISSING = "income.missing"  # no income input for the year: no tax effect
    TAX_ESTIMATED = "tax_estimated"  # the tax effect of a year not yet assessed


class YearFigures(Schema):
    """One year of the actuals card and the projection table (§5.3). The figures are sums of
    confirmed, non-zero allocations of the year by §11 (projected years: of the synthesized
    rows and the real lines §11 puts into that year)."""

    year: TaxYear
    kind: YearKind
    flags: list[YearFlag] = Field(default_factory=list)
    rent_in: Money
    other_income: Money
    umlagen_in: Money
    umlagen_out: Money
    umlagen_net: Money
    interest: Money
    principal_repaid: Money
    running_costs: Money
    cash_out: Money
    taxable_result: Money | None
    afa: Money | None  # the building's (wk.afa)
    # The D80 kitchen: the draft's wk.afa_movable line amount (§5.6, Q-O4); None without one.
    # The §23 add-back takes both `afa` and `afa_movable` (D94).
    afa_movable: Money | None = None
    tax_effect: TaxEffect | None
    net_cash: Money
    invested: Money | None = None  # purchase year: Σ purchase_price + acquisition_cost
    value: Money | None = None  # projected years (§5.4 step 6)
    loan_balance: Money | None = None
    equity: Money | None = None
    # The Pauschale check (D91, amended 9 Nov 2026; D92): the flat-rate charges received
    # (umlagen_in of flat_rate tenancies); the months they were in force (the calendar months
    # of the year in which at least one flat_rate tenancy was in force, any day of the month,
    # not before the month of the handover); and (flat_rate_in − umlagen_out) ÷ those months
    # to the cent, half-up. Both None without a flat_rate tenancy or with 0 months. Negative =
    # costs above the Pauschalen.
    flat_rate_in: Money = Decimal("0")
    flat_rate_months: int | None = Field(default=None, ge=1, le=12)
    flat_rate_gap_monthly: Money | None = None
    sources: list[SourceRef] = Field(default_factory=list)


# --- Sale, bridge, returns (§5.5, D88, D89) ---------------------------------------------


class OwnerGain(Schema):
    """One spouse's share of a §23 gain, tested against the Freigrenze of the sale year's rule
    set (`speculation_freigrenze`, D93; a cliff)."""

    owner_id: UUID
    share: Fraction
    gain: Money
    below_freigrenze: bool


class BridgeRow(Schema):
    key: Literal[
        "appreciation", "loan_paid_down", "cash_flow", "buying_costs", "selling_costs", "sale_tax"
    ]
    amount: Money
    sources: list[SourceRef] = Field(default_factory=list)


class DatedFlow(Schema):
    """One flow of the IRR (D89): −E₀ on the purchase date, each year's net cash on 31 Dec,
    the net sale proceeds on the sale date."""

    on: date
    amount: Money
    kind: Literal["initial_equity", "cash_flow", "net_proceeds"]
    sources: list[SourceRef] = Field(default_factory=list)


class SaleResult(Schema):
    """D88, D89. gain is None when the sale is outside §23 (taxable False); a negative gain is
    a loss that is not offset ("nicht verrechenbar", sale_tax 0.00)."""

    sale_date: date
    tax_free_from: date | None
    taxable: bool
    value: Money
    selling_costs: Money
    # D94: the AfA added back, building (wk.afa) and the D80 kitchen (wk.afa_movable), of
    # every year owned through the sale year; afa_claimed is their sum.
    afa_claimed: Money
    afa_claimed_building: Money
    afa_claimed_movable: Money
    gain: Money | None
    gain_per_owner: list[OwnerGain] = Field(default_factory=list)
    freigrenze_applied: bool
    sale_tax: Money
    loan_balance: Money
    net_proceeds: Money  # value − selling costs − sale tax − loan balance
    initial_equity: Money  # E₀ = purchase price + Σ cost rows − Σ loan principal
    profit: Money
    bridge: list[BridgeRow] = Field(default_factory=list)
    cagr: ReturnRate | None = None
    irr: ReturnRate | None = None
    flows: list[DatedFlow] = Field(default_factory=list)

    @model_validator(mode="after")
    def _arithmetic(self) -> Self:
        if self.net_proceeds != (
            self.value - self.selling_costs - self.sale_tax - self.loan_balance
        ):
            raise ValueError("net_proceeds = value − selling costs − sale tax − loan balance")
        if self.afa_claimed != self.afa_claimed_building + self.afa_claimed_movable:
            raise ValueError("afa_claimed = the building's AfA + the kitchen's (D94)")
        if self.bridge and sum((r.amount for r in self.bridge), Decimal("0")) != self.profit:
            raise ValueError("the bridge rows sum to the profit")
        if not self.taxable and (self.gain is not None or self.sale_tax != 0):
            raise ValueError("a sale outside §23 has no gain and no tax")
        return self


class Assumption(Schema):
    """A stated assumption of the projection, as data; the frontend holds the German text."""

    code: str = Field(min_length=1)
    params: dict[str, str] = Field(default_factory=dict)


class YearPaidOut(Schema):
    """Phase 10 §7.14 (mockup 33j frame 7): a year's cash paid out in two parts, read only and
    never stored. loan_payments = interest + principal_repaid (the loan's rate); other_costs =
    running_costs + umlagen_out (Hausgeld and the other costs); the two add to cash_out."""

    year: TaxYear
    loan_payments: Money
    other_costs: Money
    # Phase 10 §7.28 (g), D389 (33j frame 7, „11 × 908 €“): the months with a booked loan payment
    # (its service month, else its booking month) and the one monthly rate when every such
    # month's interest + principal is the same (rules/performance/rest_of_year.loan_rate).
    loan_months: int = Field(default=0, ge=0)
    loan_rate: Money | None = None


class ForecastRow(Schema):
    """One row of the rest of the year's forecast (§7.28 (f) 2): its month, category and signed
    amount (income +, costs −), and its basis: the tenancy's rent row, the loan's schedule or the
    cost line (an allocation) it repeats."""

    month: int = Field(ge=1, le=12)
    category: AllocationCategory
    amount: Money
    basis: Literal["tenancy", "loan", "allocation"]
    basis_id: UUID


class RestOfYear(Schema):
    """Phase 10 §7.28 (f), D388 (33j frame 6, „davon 1 Monat Prognose“), amended by §7.29 (f) 1:
    the running year's forecast, counted per basis (each tenancy's rent and NK, each loan's
    interest and principal, each cost line: its expected months less the lines the year counts)
    from the rent rows, the loan schedules and the cost lines; never stored, never booked.
    `months` are the rows' months; `first_month` is January, or the handover's month in the
    purchase year; `through_month` (shown only) the last month whose rents and rates are paid as
    often as they expect to it (None: none); the sums are magnitudes,
    net_cash = rent_in + umlagen_in − loan_payments − other_costs; year_net_cash = the actual
    year so far's net_cash + net_cash. The sale and the payback count it with the upkeep and the
    tax difference of the months left (Projection.rest_of_year_cash)."""

    year: TaxYear
    first_month: int = Field(ge=1, le=12)
    # The first month a line counted in the year so far belongs to (its service month, else its
    # booking month; January for one of an earlier year): before `first_month` when the loan was
    # paid before the handover. „Was geflossen ist, <booked_from> bis <through_month>“.
    booked_from: int | None = Field(default=None, ge=1, le=12)
    through_month: int | None = Field(default=None, ge=1, le=12)
    months: list[int] = Field(default_factory=list)
    rows: list[ForecastRow] = Field(default_factory=list)
    rent_in: Money
    umlagen_in: Money
    loan_payments: Money
    other_costs: Money
    net_cash: Money
    year_net_cash: Money

    @model_validator(mode="after")
    def _sums(self) -> Self:
        if self.net_cash != self.rent_in + self.umlagen_in - self.loan_payments - self.other_costs:
            raise ValueError("net_cash = rent + NK − loan − costs")
        return self


class RestOfYearSplit(Schema):
    """Phase 10 §7.29 (f) 2, 3: the running year's forecast as the sale counts it, in parts:
    the forecast rows' net cash (GET …/performance/actuals' `rest_of_year.net_cash`), the
    scenario's upkeep and the tax difference of the months `from_month` (today's, or the
    handover's) to December; the sale counts cash − upkeep − tax (Projection.rest_of_year_cash).
    `tax` is the change of the year's tax effect: + more tax, − a refund. `forecast` = cash −
    upkeep − tax; `year_net_cash` = the actual year so far's net_cash + forecast (the running
    year's cash flow in the sale)."""

    year: TaxYear
    from_month: int = Field(ge=1, le=12)
    cash: Money
    upkeep: Money
    tax: Money
    forecast: Money
    year_net_cash: Money

    @model_validator(mode="after")
    def _adds_up(self) -> Self:
        if self.forecast != self.cash - self.upkeep - self.tax:
            raise ValueError("forecast = cash − upkeep − tax")
        return self


class Actuals(Schema):
    property_id: UUID
    years: list[YearFigures]
    # Phase 10 §7.14: per year of `years`, its cash paid out split into the loan's rate and the
    # other costs (services/performance.paid_out); read only.
    paid_out: list[YearPaidOut] = Field(default_factory=list)
    # Phase 10 §7.28 (f): the running year's forecast while it is owned and not over; read only.
    rest_of_year: RestOfYear | None = None


class BridgeChange(Schema):
    """One bridge row of the sale without the request's overrides (`before`) and with them
    (`after`); change = after − before."""

    key: Literal[
        "appreciation", "loan_paid_down", "cash_flow", "buying_costs", "selling_costs", "sale_tax"
    ]
    before: Money
    after: Money
    change: Money


class SaleCompared(Schema):
    """Phase 10 §7.14 (mockup 33j frames 5, 5c, 12): the sale with the scenario's own levers
    (the projection read without the request's lever overrides) against the one this read
    shows, read only and never stored. profit_change = the shown profit − before's profit;
    `bridge` per bridge key, every row, so Σ change = profit_change (both bridges sum to their
    profit)."""

    levers: Levers
    value: Money
    profit: Money
    cagr: ReturnRate | None = None
    sale_tax: Money
    profit_change: Money
    bridge: list[BridgeChange] = Field(default_factory=list)


class ValueGrowthHistory(Schema):
    """§7.28 (e), as `PlanHousePrices` (§7.13 (d) 5, D316): every run of `window_years` of the
    German house price index, Q4 to Q4; `reached` of `windows` grew at least as fast as the
    value growth; `never` when none did (the mark); `thin` under five windows (no mark)."""

    window_years: int = Field(ge=1)
    windows: int = Field(ge=0)
    reached: int = Field(ge=0)
    never: bool
    thin: bool


class Projection(Schema):
    property_id: UUID
    scenario: Levers
    scenario_id: UUID | None = None  # None: levers from the request only
    tariff: TariffStamp
    rule_set: RuleSetStamp
    years: list[YearFigures]
    sale: SaleResult
    assumptions: list[Assumption] = Field(default_factory=list)
    # Phase 10 §7.14: the GET route's answer when a lever is overridden (the screen's „Bisher /
    # Neu“), None otherwise (services/performance.compare_sales).
    compared: SaleCompared | None = None
    # Phase 10 §7.28 (e), D387 (33j frame 1c, „Noch nie erreicht“): the shown value growth
    # against the German house price index over the years to the sale (D316's check); None in
    # the generic advice mode or without a window. Read only.
    house_prices: ValueGrowthHistory | None = None
    # Phase 10 §7.29 (f), D395 (Q-O235, Luis 7 Dec 2026: „count it“): the running year's
    # forecast as the sale counts it: GET …/performance/actuals' `rest_of_year.net_cash` less
    # the scenario's upkeep and the tax difference of the months left (§7.29 (f) 2, no step at
    # New Year), added to that year's cash flow in the sale; None when there is no forecast
    # (31 Dec, a later handover, the ownership ended). Never in the year's own figures.
    rest_of_year_cash: Money | None = None
    # §7.29 (f) 3 (one figure on both screens): rest_of_year_cash's parts, for the flat's
    # „Jahr für Jahr“; None exactly when rest_of_year_cash is.
    rest_of_year_split: RestOfYearSplit | None = None


# --- The Nebenkostenpauschale rise test (D155) -------------------------------------------

# The categories the cost level reads, in the card's order: the three BetrKV items (§2 BetrKV)
# whose rise §560 Abs. 1 BGB lets a landlord pass on to a Pauschale, then the flat's own
# electricity, which is not a BetrKV item: it is shown on its own line and never counts toward
# the rise (D155 (3)).
FLAT_RATE_BETRKV = (
    AllocationCategory.HAUSGELD_UMLAGEFAEHIG,
    AllocationCategory.GRUNDSTEUER,
    AllocationCategory.INSURANCE,
)
FLAT_RATE_CATEGORIES = (*FLAT_RATE_BETRKV, AllocationCategory.ELECTRICITY)
# A rise above this per month and tenancy is a to-do (D155 (4)); 10.00 itself is not.
FLAT_RATE_RAISE_ABOVE = Decimal("10.00")


class RateBasis(StrEnum):
    """How a category's monthly rate was found (D155 (2))."""

    MONTHLY_PAYMENT = "monthly_payment"  # one payment, as a month's (Hausgeld, Strom, insurance)
    YEARLY_PREMIUM = "yearly_premium"  # insurance: the only line within 6 months either side, ÷ 12
    SCHEDULE = "schedule"  # the confirmed grundsteuer_schedule's yearly total ÷ 12
    TWELVE_MONTHS = "twelve_months"  # Grundsteuer: Σ lines of 12 months ÷ 12
    NONE = "none"  # nothing known: 0.00
    # D155 (g): the Hausgeld's passable part from a Wirtschaftsplan of the property.
    WIRTSCHAFTSPLAN = "wirtschaftsplan"  # the plan's known passable monthly part
    PASSABLE_UNKNOWN = "passable_unknown"  # the plan's passable part is not known: no amount


PLAN_BASES = frozenset({RateBasis.WIRTSCHAFTSPLAN, RateBasis.PASSABLE_UNKNOWN})


class PassableFrom(StrEnum):
    """Where a Wirtschaftsplan's passable monthly part came from (D155 (g1)), in precedence."""

    HAND = "hand"  # typed by the household into a manual version of the plan's reading
    COST_LINES = "cost_lines"  # Σ of the plan's cost lines it marks passable, by code (g3)
    PRINTED = "printed"  # the plan's own „davon umlagefähig“, read with high confidence


class WirtschaftsplanFact(Schema):
    """A Wirtschaftsplan of the property as the flat-rate check reads it (D155 (g1)): the
    document's current reading of kind wirtschaftsplan, linked to the property. `valid_from`
    the reading's, else 1 January of its tax year. `passable_hand` a value the household typed
    (no citation); `passable_printed` the reading's „davon umlagefähig“ only when cited with
    high confidence and its quote names „umlagefähig“; `cost_lines` the reading's cost lines as
    read (`Kostenart | amount | monat or jahr | mark`). `extraction_version` is the reading the
    hand entry is shown from (its stale check)."""

    document_id: UUID
    title: str | None = None
    document_date: date | None = None
    extraction_version: int = Field(default=1, ge=1)
    valid_from: date
    total_monthly: NonNegativeMoney | None = None
    ruecklage_monthly: NonNegativeMoney | None = None
    passable_hand: NonNegativeMoney | None = None
    passable_printed: NonNegativeMoney | None = None
    cost_lines: list[str] = Field(default_factory=list)


class PlanPassable(Schema):
    """A plan's passable monthly part (D155 (g1), (g3)): None when unknown."""

    monthly: NonNegativeMoney | None = None
    source: PassableFrom | None = None

    @model_validator(mode="after")
    def _both(self) -> Self:
        if (self.monthly is None) != (self.source is None):
            raise ValueError("a passable part names where it came from, an unknown one nothing")
        return self


class FlatRatePlan(Schema):
    """A Wirtschaftsplan the check read (D155 (g)), for the card and the to-do: its passable
    monthly part (None: unknown) and where it came from. `blocking`: unknown, and a level the
    check compares (a tenancy's set_on or today) needs it, so a tenancy's verdict is unknown and
    the to-do asks for the figure. `conflicting` (amended after the review, 5 Dec 2026): another
    plan of the same start has a different known part, so the group is unknown; such a plan has
    its own part and still blocks, and the to-do names every plan of the group."""

    document_id: UUID
    title: str | None = None
    document_date: date | None = None
    extraction_version: int = Field(ge=1)
    valid_from: date
    total_monthly: NonNegativeMoney | None = None
    passable_monthly: NonNegativeMoney | None = None
    passable_from: PassableFrom | None = None
    conflicting: bool = False
    blocking: bool = False

    @model_validator(mode="after")
    def _known(self) -> Self:
        if (self.passable_monthly is None) != (self.passable_from is None):
            raise ValueError("a passable part names where it came from, an unknown one nothing")
        if self.conflicting and self.passable_monthly is None:
            raise ValueError("only a plan with a known part conflicts with another")
        if self.blocking and self.passable_monthly is not None and not self.conflicting:
            raise ValueError("a plan with a known part blocks the check only in a conflict")
        return self


class CostRate(Schema):
    """One category's monthly rate in force on a date (D155 (2)), with what it came from
    (principle 2): the allocations of the payment or the 12 months, or the schedule's tax
    input. `from_later`: nothing was known on or before the date, so the first payment (or the
    first schedule, or the first 12 months of lines) after it stands for it, as the handover
    month's payment does for a lease that began before the landlord paid anything.

    D155 (g): a Hausgeld rate from a Wirtschaftsplan names the plan's document(s) as sources
    and `applies_from`, the plan's start (after the date for today's level when the plan is a
    decided change); `monthly` is None exactly when the plan's passable part is unknown
    (basis passable_unknown), never a 0.00 that would show as a change."""

    category: AllocationCategory
    monthly: Money | None
    basis: RateBasis
    from_later: bool = False
    applies_from: date | None = None
    sources: list[SourceRef] = Field(default_factory=list)

    @model_validator(mode="after")
    def _none_is_empty(self) -> Self:
        if (self.basis is RateBasis.NONE) != (not self.sources):
            raise ValueError("a rate has sources exactly when something was found")
        if self.basis is RateBasis.NONE and (self.monthly != 0 or self.from_later):
            raise ValueError("a rate from nothing is 0.00")
        if (self.monthly is None) != (self.basis is RateBasis.PASSABLE_UNKNOWN):
            raise ValueError("a rate has no amount exactly when the passable part is unknown")
        if (self.applies_from is not None) != (self.basis in PLAN_BASES):
            raise ValueError("a rate names a start exactly when it is a Wirtschaftsplan's")
        if self.basis in PLAN_BASES and any(s.kind != "document" for s in self.sources):
            raise ValueError("a Wirtschaftsplan rate names the plan's documents")
        return self


def _sum_known(values: list[Decimal | None]) -> Decimal | None:
    """Σ of the values, None when any is unknown (D155 (g4): unknown is never 0.00)."""
    if any(v is None for v in values):
        return None
    return sum((v for v in values if v is not None), ZERO_MONEY)


class CostLevel(Schema):
    """The flat's costs per month in force on `as_of`: one rate per FLAT_RATE_CATEGORIES, in that
    order; `betrkv` is the sum of the three BetrKV rates (electricity left out), None when one
    of them is unknown (D155 (g4))."""

    as_of: date
    rates: list[CostRate]
    betrkv: Money | None

    @model_validator(mode="after")
    def _shape(self) -> Self:
        if tuple(r.category for r in self.rates) != FLAT_RATE_CATEGORIES:
            raise ValueError("one rate per category, in FLAT_RATE_CATEGORIES order")
        total = _sum_known([r.monthly for r in self.rates if r.category in FLAT_RATE_BETRKV])
        if self.betrkv != total:
            raise ValueError("betrkv = Σ of the BetrKV rates")
        if any(r.monthly is None for r in self.rates if r.category not in FLAT_RATE_BETRKV):
            raise ValueError("only a BetrKV rate (the Hausgeld's) can be unknown")
        return self


class CategoryChange(Schema):
    """A category's rate when the Pauschale was set and today, for the whole flat; None for an
    unknown rate, and the change None when either is (D155 (g4))."""

    category: AllocationCategory
    then: Money | None
    now: Money | None
    change: Money | None

    @model_validator(mode="after")
    def _change(self) -> Self:
        if self.then is None or self.now is None:
            if self.change is not None:
                raise ValueError("no change from an unknown rate")
        elif self.change != self.now - self.then:
            raise ValueError("change = now − then")
        return self


class FlatRateVerdict(StrEnum):
    RAISE = "raise"  # „kann steigen“: the BetrKV rise for the tenancy is above 10.00 € a month
    LOWER = "lower"  # „senken“: a fall of at least 0.01 € a month (§560 Abs. 3 BGB)
    NONE = "none"
    # D155 (g4): a Wirtschaftsplan the comparison needs has no known passable part, so the rise
    # is unknown: no to-do to raise or lower, no letter; the plan's to-do asks for the figure.
    UNKNOWN = "unknown"


class TenancyFlatRate(Schema):
    """One flat_rate tenancy in force on `as_of` (D155 (3), (4)).

    `pauschale` is the rent row in force today's operating_costs_prepayment; `set_on` the date
    it was set (the latest rent-schedule row in force that changed it, else the tenancy's
    start). `changes` per FLAT_RATE_CATEGORIES compare the levels on `set_on` and today;
    `flat_rise` is Σ of the BetrKV changes; `rise` = flat_rise × pauschale ÷ Σ Pauschalen,
    half-up to the cent (0.00 when the Pauschalen sum to 0). `share_percent` is that share for
    display only, one decimal; the rise is never computed from it. `earliest_start` (raise
    only) is the first day of the month after next from `as_of` (§560 Abs. 2 BGB);
    `fell_on` (lower only) the date the cost fell (§560 Abs. 3 BGB): of the BetrKV categories
    whose rate fell, the earliest date from which its rate today applies (the first line of the
    unbroken run of lines at today's rate; a schedule's 1 January).

    `recorded_from` and `recorded_pauschale` (both or neither): the first rent row dated after
    `as_of` that changes the Pauschale, a change already recorded (such as the pre-filled
    „Mietänderung“). The verdict is then none (no to-do, no letter, no pre-fill), whatever the
    rise; today's Pauschale stays in `pauschale` and the shares until the row takes effect.

    D155 (g): `flat_rise` and `rise` are None when a BetrKV rate then or now is unknown (a
    Wirtschaftsplan without a known passable part); the verdict is then unknown (none when a
    change is already recorded). A raise's `earliest_start` is the later of the first day of the
    month after next and the date today's level applies from (a Wirtschaftsplan starting after
    `as_of`); a lower's `fell_on` for a plan's rate is the plan's start."""

    tenancy_id: UUID
    unit_id: UUID
    unit_label: str
    pauschale: NonNegativeMoney
    set_on: date
    set_by: Literal["start", "rent_change"]
    share_percent: Percent | None = None
    changes: list[CategoryChange]
    flat_rise: Money | None
    rise: Money | None
    verdict: FlatRateVerdict
    earliest_start: date | None = None
    fell_on: date | None = None
    recorded_from: date | None = None
    recorded_pauschale: NonNegativeMoney | None = None

    # Phase 10 §7.38 (frame 11's „Pro Zimmer“ cards): the Pauschale with this tenancy's share of
    # the rise, `pauschale` + `rise`, None while the rise is unknown; served so the page adds
    # nothing. Derived here (never passed by the rule), so a fixture need not name it; a value
    # that is passed must be that sum. A recorded change keeps its own `recorded_pauschale`.
    new_pauschale: Money | None = None

    @model_validator(mode="before")
    @classmethod
    def _derive_new_pauschale(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("new_pauschale") is None:
            pauschale, rise = data.get("pauschale"), data.get("rise")
            if pauschale is not None and rise is not None:
                total = Decimal(str(pauschale)) + Decimal(str(rise))
                data = {**data, "new_pauschale": str(total)}
        return data

    @model_validator(mode="after")
    def _verdict(self) -> Self:
        if tuple(c.category for c in self.changes) != FLAT_RATE_CATEGORIES:
            raise ValueError("one change per category, in FLAT_RATE_CATEGORIES order")
        betrkv = _sum_known([c.change for c in self.changes if c.category in FLAT_RATE_BETRKV])
        if self.flat_rise != betrkv:
            raise ValueError("flat_rise = Σ of the BetrKV changes (electricity never counts)")
        if (self.rise is None) != (self.flat_rise is None):
            raise ValueError("the tenancy's rise is unknown exactly when the flat's is")
        want = None if self.rise is None else self.pauschale + self.rise
        if self.new_pauschale != want:
            raise ValueError("new_pauschale = pauschale + rise (None while the rise is unknown)")
        if self.rise is None:
            verdict = FlatRateVerdict.UNKNOWN  # D155 (g4)
        elif self.rise > FLAT_RATE_RAISE_ABOVE:
            verdict = FlatRateVerdict.RAISE
        elif self.rise < 0:
            verdict = FlatRateVerdict.LOWER
        else:
            verdict = FlatRateVerdict.NONE
        if (self.recorded_from is None) != (self.recorded_pauschale is None):
            raise ValueError("recorded_from and recorded_pauschale both or neither")
        if self.recorded_from is not None:
            verdict = FlatRateVerdict.NONE  # the change is already recorded
        if self.verdict is not verdict:
            raise ValueError(f"the verdict of a rise of {self.rise} is {verdict}")
        if (self.earliest_start is not None) != (verdict is FlatRateVerdict.RAISE):
            raise ValueError("an earliest start exactly for a raise")
        if (self.fell_on is not None) != (verdict is FlatRateVerdict.LOWER):
            raise ValueError("a date the cost fell exactly for a lower")
        return self


class SettlementHint(Schema):
    """A line of a monthly category that is not an instalment (an electricity Jahresabrechnung,
    a Hausgeldabrechnung's back-payment): not a rate, shown as a hint that the next instalment
    may rise. `amount` is the cost (a refund is negative)."""

    category: AllocationCategory
    allocation_id: UUID
    booking_date: date
    amount: Money


class FlatRateCheck(Schema):
    """GET /properties/{id}/flat-rate-check (D155): information, not advice; §560 BGB decides.

    `levels` are the cost levels on every tenancy's set_on and on `as_of` (today), distinct and
    ascending; `tenancies` the flat_rate tenancies in force on `as_of`; both empty without one.
    `settlements` are the hints of the 12 months up to `as_of`. `plans` (D155 (g)) are the
    property's Wirtschaftspläne the check read, by valid_from, each with its passable part."""

    property_id: UUID
    as_of: date
    raise_above: Money = FLAT_RATE_RAISE_ABOVE
    pauschalen_total: NonNegativeMoney
    tenancies: list[TenancyFlatRate] = Field(default_factory=list)
    levels: list[CostLevel] = Field(default_factory=list)
    settlements: list[SettlementHint] = Field(default_factory=list)
    plans: list[FlatRatePlan] = Field(default_factory=list)

    @model_validator(mode="after")
    def _levels(self) -> Self:
        dates = [lv.as_of for lv in self.levels]
        if dates != sorted(set(dates)):
            raise ValueError("levels are distinct and ascending")
        if self.tenancies:
            if {t.set_on for t in self.tenancies} | {self.as_of} != set(dates):
                raise ValueError("a level on each set_on and on `as_of`, no other")
        elif self.levels:
            raise ValueError("no levels without a flat_rate tenancy")
        total = sum((t.pauschale for t in self.tenancies), ZERO_MONEY)
        if self.pauschalen_total != total:
            raise ValueError("pauschalen_total = Σ of the tenancies' Pauschalen")
        return self


# --- The letter to a tenant (D155 (7)) ----------------------------------------------------

# Free text the sender types (D155 (7)): their name and address lines, printed on the letter
# and never stored; bounded so a body cannot grow the PDF without limit.
LetterLine = Annotated[str, Field(min_length=1, max_length=120)]


class LetterReason(Schema):
    """One Betriebskosten category in the letter's reason (§560 Abs. 1 S. 2 BGB: named and
    explained): the flat's monthly cost when the Pauschale was set and now, each with the
    allocations or tax input it came from (the service looks up their documents). Electricity
    is never a reason (D155 (3))."""

    category: AllocationCategory
    then: Money
    now: Money
    change: Money
    then_sources: list[SourceRef] = Field(default_factory=list)
    now_sources: list[SourceRef] = Field(default_factory=list)

    @model_validator(mode="after")
    def _betrkv(self) -> Self:
        if self.category not in FLAT_RATE_BETRKV:
            raise ValueError("only a Betriebskosten category (§2 BetrKV) is a reason")
        if self.change != self.now - self.then:
            raise ValueError("change = now − then")
        return self


class LetterEnclosure(Schema):
    """One supporting document behind a flat-rate letter's reasons (e.g. a Wirtschaftsplan or
    Grundsteuerbescheid), in the order the letter names it."""

    document_id: UUID
    label: str
    media_type: str
    filename: str


class FlatRateLetterFigures(Schema):
    """GET /tenancies/{id}/flat-rate-letter (D155 (7)): the figures of the letter for one
    tenancy's rise or fall, from the FlatRateCheck of `as_of` (today); the dialog shows them
    before the PDF is made and the PDF prints exactly these.

    `reasons`: the BetrKV categories with a cost then or now, in FLAT_RATE_BETRKV order.
    `new_pauschale` = pauschale + rise, to the cent, never below 0.00; `new_total` = the cold
    rent in force on the later of `as_of` and `starts_on`, + new_pauschale. `starts_on`: for a
    raise the first day of the month after next from `sent_on` (§560 Abs. 2 BGB), for a lower
    the date the cost fell (§560 Abs. 3 BGB). D155 (g5): `cost_from` is the date today's
    level applies from when that is after `as_of` (a decided Wirtschaftsplan); a raise then
    starts on the later of the two dates. `plan_rise_from` (amended after the review, 5 Dec
    2026): cost_from when that plan raised the Hausgeld's passable part against the plan it
    replaces, else None; only then does the letter say the start is the plan's."""

    tenancy_id: UUID
    unit_label: str
    kind: FlatRateVerdict
    as_of: date
    sent_on: date
    starts_on: date
    set_on: date
    cost_from: date | None = None
    plan_rise_from: date | None = None
    reasons: list[LetterReason]
    flat_rise: Money
    pauschale: NonNegativeMoney
    pauschalen_total: PositiveMoney
    share_percent: Percent
    rise: Money
    new_pauschale: NonNegativeMoney
    cold_rent: NonNegativeMoney
    new_total: NonNegativeMoney
    tenant_names: list[str] = Field(default_factory=list)
    tenant_emails: list[str] = Field(default_factory=list)
    enclosures: list[LetterEnclosure] = Field(default_factory=list)

    @model_validator(mode="after")
    def _figures(self) -> Self:
        if self.kind not in (FlatRateVerdict.RAISE, FlatRateVerdict.LOWER):
            raise ValueError("a letter is for a raise or a lower only")
        if self.plan_rise_from is not None and self.plan_rise_from != self.cost_from:
            raise ValueError("plan_rise_from is cost_from or None")
        if self.kind is FlatRateVerdict.RAISE and not self.rise > FLAT_RATE_RAISE_ABOVE:
            raise ValueError(f"a raise is a rise above {FLAT_RATE_RAISE_ABOVE}")
        if self.kind is FlatRateVerdict.LOWER and not self.rise < 0:
            raise ValueError("a lower is a fall")
        categories = [r.category for r in self.reasons]
        if categories != [c for c in FLAT_RATE_BETRKV if c in categories]:
            raise ValueError("reasons in FLAT_RATE_BETRKV order, one per category")
        if self.flat_rise != sum((r.change for r in self.reasons), ZERO_MONEY):
            raise ValueError("flat_rise = Σ of the reasons' changes")
        if self.new_pauschale != max(ZERO_MONEY, self.pauschale + self.rise):
            raise ValueError("new_pauschale = pauschale + rise, never below 0.00")
        if self.new_total != self.cold_rent + self.new_pauschale:
            raise ValueError("new_total = cold_rent + new_pauschale")
        return self


class HausgeldPassableBody(Schema):
    """PUT /documents/{id}/hausgeld-passable (D155 (g4)): the passable monthly part of a
    Wirtschaftsplan's Hausgeld as the household found it, and the reading it was shown from
    (D37's stale check)."""

    passable_monthly: NonNegativeMoney
    shown_version: int = Field(ge=1)


class FlatRateLetterRequest(Schema):
    """POST /tenancies/{id}/flat-rate-letter (D155 (7)): what the dialog asks. The sender's
    name and address lines are printed and never stored (the browser may remember them)."""

    sent_on: date
    sender_name: LetterLine
    sender_address: list[LetterLine] = Field(default_factory=list, max_length=4)
    attach_document_ids: list[UUID] = Field(default_factory=list, max_length=20)


# --- Payback (Übersicht's property tile, Luis 21 Nov 2026: „Both“) ------------------------

# The cash back as a share of the own money put in, one decimal: signed, since the early
# years usually pay out more than they bring in.
SignedPercent = Annotated[
    Decimal,
    Field(max_digits=9, decimal_places=1),
    _STRING_ONLY,
    _string_schema(1, signed=True),
]


class NoPercentReason(StrEnum):
    """Why a card shows no money-weighted percent (phase 10 §7.16 (a), D327;
    rules.performance.money_weighted.NoPercent)."""

    GAIN_OPEN = "gain_open"  # the gain, or a payment's euros, unknown
    NOT_INVESTED = "not_invested"  # the average money invested is ≤ 0
    PASS_THROUGH = "pass_through"  # the money only passed through (≥ 90 % out, average < 10 % in)
    OUT_OF_RANGE = "out_of_range"  # the percent too large to show
    TAX_OPEN = "tax_open"  # the property's sale tax today not computed (tax_not_computed)


PaybackReason = Literal[
    "no_purchase_price",  # the property has no price: no own money put in to compare with
    "ownership_ended",  # sold: the net worth leaves it out too
    "before_handover",  # not handed over yet: phase 4 has no actual year and no estimate
    "loan_not_valued",  # a loan's schedule cannot be computed (the net worth's to-do too)
    "not_computable",  # the projection or the sale raised a rule error; `error_code` names it
]


class PaybackYear(Schema):
    """One year of the payback series: phase 4's net cash after tax of an actual year (the
    current one so far) or a projected year of the default scenario, and the running sum from
    the purchase year."""

    year: TaxYear
    kind: YearKind
    net_cash: Money
    cumulative: Money
    # Phase 10 §7.6 (d): net_cash = cash_before_tax + tax_refund. tax_refund = −the tax effect
    # (positive a refund, negative a back-payment), None without one (income missing);
    # tax_assessed: the effect is the year's own Einkommensteuerbescheid's, else it is still
    # expected (rules.performance.payback).
    cash_before_tax: Money | None = None
    tax_refund: Money | None = None
    tax_assessed: bool = False
    # Phase 10 §7.29 (f), D395: on the running year only, the forecast months' net cash
    # (Projection.rest_of_year_cash), counted in `cumulative` beside net_cash (so cumulative −
    # the year before = net_cash + forecast); None otherwise.
    forecast: Money | None = None


class SaleToday(Schema):
    """„Gewinn bei Verkauf heute (Schätzung)“: rules.performance.sale.sale() for a sale in
    today's year at today's value and loan balance (rules.performance.projection.sale_today;
    sale() dates the sale 31 Dec of that year, so `taxable` is decided for that day).
    net_proceeds = value − selling_costs − sale_tax − loan_balance; profit = net_proceeds +
    the cash back so far − the own money put in. tax_not_computed: the sale is taxable with a
    gain but no income input exists, so phase 4 cannot compute the §23 tax (its assumption
    sale.tax_without_income) and sale_tax reads 0.00: net_proceeds and profit are then too
    high by that tax, and the screen says so instead of showing 0,00 €."""

    value: Money
    selling_costs_rate: Rate
    selling_costs: Money
    taxable: bool
    tax_free_from: date | None = None
    gain: Money | None = None
    sale_tax: Money
    tax_not_computed: bool = False
    loan_balance: Money
    net_proceeds: Money
    profit: Money


class PropertyPayback(Schema):
    """One property's way back to its own money put in. cash_back: Σ phase 4's actual years'
    net cash after tax (rent in + other income + Umlagen in − cash paid out, the loan's
    Tilgung included − the tax effect), purchase year through today's. percent = cash_back ÷
    paid_in, None when paid_in ≤ 0. break_even_year: the first year whose running sum of the
    actual and then the default scenario's projected net cash reaches paid_in; None when not
    by `sale_year`, the projection's last year. tax_estimated_years: actual years whose tax
    effect is an estimate (no Bescheid yet); income_missing_years: actual years without any
    income input, whose tax effect is not counted. Everything after paid_in is None with a
    `reason` when it cannot be computed. projection_error_code: the default scenario's
    projection raised a rule error (scenario.sale_year_before_today when its sale year is not
    after today's, or no rule set or tariff): only the projected years, break_even_year and
    sale_year are then missing; the cash back, its percent and the sale today stay."""

    property_id: UUID
    label: str
    paid_in: Money | None
    cash_back: Money | None = None
    # Phase 10 §7.6 (d): cash_back = arrived + expected_tax_refund (rules.performance.payback):
    # the money that has arrived, and the tax refund still expected from the years without
    # their Einkommensteuerbescheid (negative: an expected back-payment).
    arrived: Money | None = None
    expected_tax_refund: Money | None = None
    percent: SignedPercent | None = None
    years: list[PaybackYear] = Field(default_factory=list)
    break_even_year: TaxYear | None = None
    sale_year: TaxYear | None = None
    tax_estimated_years: list[TaxYear] = Field(default_factory=list)
    income_missing_years: list[TaxYear] = Field(default_factory=list)
    sale_today: SaleToday | None = None
    # Phase 10 §7.14 (mockup 33j frame 8, step 1): paid_in in its parts, read only.
    # price_and_costs = purchase_price + acquisition_costs + own_loan_costs; paid_in =
    # price_and_costs − loan_principal (rules.property_equity.paid_in).
    price_and_costs: Money | None = None
    own_loan_costs: Money | None = None
    loan_principal: Money | None = None
    reason: PaybackReason | None = None
    error_code: str | None = None
    loan_id: UUID | None = None  # reason loan_not_valued: the loan whose schedule fails
    projection_error_code: str | None = None
    # Phase 10 §7.16 (b) 2, D327, read only: „Gewinn bei Verkauf heute“ (sale_today.profit) ÷ the
    # average money invested, the own money put in on the purchase date and each actual year's
    # net cash spread over its held part (rules.performance.money_weighted).
    money_weighted_percent: SignedPercent | None = None
    average_invested_eur: Money | None = None
    no_percent: NoPercentReason | None = None


class PropertiesPayback(Schema):
    """GET /properties/payback: every property of the workspace (by label), and the totals over
    those with a payback (reason None): paid_in, cash_back, percent (None when paid_in ≤ 0 or
    none counts), profit_today, and break_even_year, the first year whose running sum over
    those properties (each held at its last year after it) reaches their paid_in, None when
    not by sale_year, the latest of their sale years; both None when one of them has no
    projection (projection_error_code). The years lists are the union."""

    properties: list[PropertyPayback]
    paid_in: Money
    cash_back: Money
    # Phase 10 §7.6 (d): the sums of the counted properties' parts; cash_back = arrived +
    # expected_tax_refund.
    arrived: Money
    expected_tax_refund: Money
    percent: SignedPercent | None = None
    profit_today: Money
    break_even_year: TaxYear | None = None
    sale_year: TaxYear | None = None
    tax_estimated_years: list[TaxYear] = Field(default_factory=list)
    income_missing_years: list[TaxYear] = Field(default_factory=list)
    # Phase 10 §7.16 (b) 2, D327, read only: profit_today ÷ the counted properties' average money
    # invested (their flows together).
    money_weighted_percent: SignedPercent | None = None
    average_invested_eur: Money | None = None
    no_percent: NoPercentReason | None = None
