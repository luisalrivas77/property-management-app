"""Actual years and the projection to the sale (docs/phases/phase-4.md §5.3, §5.4, D85–D89).

Pure: the rule sets and tariffs are parameters (by default the registry's, which reads the
packaged YAML files once). Nothing is stored.

- actual_year: one owned year from the real facts: the draft under the year's rule set (the
  latest earlier one for a year without a file, D86), its §11 allocations and the tax effect
  on its result (income.year_tax_effect, D83's precedence).
- project: the actual years (purchase year … today's year, for the AfA claimed and the cash
  flows of the sale) and every projected year (today.year + 1 … sale year): synthesized rows
  join the real facts, phase 3's draft gives each year's result and AfA, the tax effect uses
  the year's base (carried forward), value = today_value × (1 + value_growth)^n half-up,
  equity = value − the loans' balance. The sale on 31 Dec of the sale year closes it.
  Phase 10 §7.29 (f), D395 (Q-O235): the running year's cash flow in the sale is its actual net
  cash so far plus its forecast (rules/performance/rest_of_year, counted per basis: a payment
  booked never forecast, one missing forecast) less the scenario's upkeep and the tax difference
  of the months left (running_cash), so no month between today and next January is missing and
  nothing steps at New Year; the year's own figures stay the actual. sale_today() sells today
  and counts no forecast.

Drafts of projected years run with checklist, today, coverage and pending cleared, over every
synthesized row of every projected year (as phase 3 reads every year's allocations); their
warnings are dropped except `draft.form_provisional`, which becomes an assumption.
"""

from collections.abc import Callable, Mapping, Sequence
from datetime import date
from decimal import Decimal
from functools import cache
from uuid import UUID, uuid5

from hausbuch.rules.tax import registry
from hausbuch.rules.tax._common import RunYears, afa_facts, of_year
from hausbuch.rules.tax.draft import draft
from hausbuch.rules.tax.rounding import cents
from hausbuch.rules.tax.spekulation import tax_free_from
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.employment import OwnerEmployment
from hausbuch.schemas.enums import IncomeInputKind
from hausbuch.schemas.loan import LoanTerms
from hausbuch.schemas.performance import (
    Assumption,
    DatedFlow,
    HouseholdTaxContext,
    IncomeInputFact,
    Levers,
    MarginalRateOverride,
    OwnerTaxProfile,
    Projection,
    RestOfYearSplit,
    SaleResult,
    Tariff,
    TariffStamp,
    TaxEffect,
    YearFigures,
    YearKind,
    ZveEstimate,
)
from hausbuch.schemas.tax import (
    AllocationFact,
    AnlageVDraft,
    DraftFacts,
    ExcludeFrom15Pct,
    OpenLines,
    RuleSet,
    SourceRef,
    TaxInputFact,
    TaxInputKind,
    TaxOwner,
    WarningCode,
)

from .income import in_force, year_tax_effect
from .rest_of_year import INCOME, LOAN, Forecast, counted_rows, forecast_of
from .sale import SaleFacts, sale
from .synthesize import NAMESPACE, synthesize
from .year_figures import year_figures

ZERO = Decimal("0.00")
ONE = Decimal("1")
RuleSets = Callable[[int], RuleSet]
Tariffs = Callable[[int], Tariff]
# phase 4b D98: (year, the property's result that year) -> (Anlage N summaries, household
# context); rules/tax/anlage_n/summary.TaxContexts, built by the service from return_input rows
Contexts = Callable[[int, Decimal], tuple[list[OwnerEmployment] | None, HouseholdTaxContext | None]]


def _contexts(
    contexts: Contexts | None, year: int, result: Decimal
) -> tuple[list[OwnerEmployment] | None, HouseholdTaxContext | None]:
    return contexts(year, result) if contexts is not None else (None, None)


def year_kind(year: int, today: date) -> YearKind:
    """The current year before 31 Dec is partial ("bisher"); earlier years are complete."""
    if year == today.year and today < date(year, 12, 31):
        return YearKind.ACTUAL_PARTIAL
    return YearKind.ACTUAL


class _Drafts:
    """The real facts' drafts, computed once per year (the actual years, and the result a
    Bescheid's zvE contains, D84)."""

    def __init__(self, facts: DraftFacts, rule_sets: RuleSets):
        self.facts = facts
        self.rule_sets = rule_sets
        # Each allocation's §5.1 year once per run, not once per draft (phase 10 §7.3 (3)).
        self.years = RunYears(facts.allocations)
        self._get = cache(self._draft)

    def _draft(self, year: int) -> AnlageVDraft:
        rule_set = self.rule_sets(year)
        return draft(self.facts, year, rule_set, years=self.years(rule_set))

    def __call__(self, year: int) -> AnlageVDraft:
        return self._get(year)

    def result(self, year: int) -> Decimal:
        """The property's result in a Bescheid's year. A year the property was not owned in
        (before the purchase, after the end of ownership) has none: its assessment contains
        nothing of the property, and there may be no rule set to draft it with."""
        prop = self.facts.property
        ended = prop.ownership_ended_on
        if year < prop.purchase_date.year or (ended is not None and year > ended.year):
            return ZERO
        return self(year).totals.result


def actual_year(
    facts: DraftFacts,
    year: int,
    today: date,
    owners: Sequence[OwnerTaxProfile],
    inputs: Sequence[IncomeInputFact],
    *,
    rule_sets: RuleSets = registry.rule_set_or_latest,
    tariffs: Tariffs = registry.tariff,
    drafts: _Drafts | None = None,
    contexts: Contexts | None = None,
) -> YearFigures:
    """§5.3 for one year of the real facts (D85); `contexts` the phase 4b inputs (D98)."""
    drafts = drafts or _Drafts(facts, rule_sets)
    year_draft = drafts(year)
    rule_set = rule_sets(year)
    employment, household = _contexts(contexts, year, year_draft.totals.result)
    _, effect = year_tax_effect(
        year,
        year_draft.totals.result,
        inputs,
        owners,
        tariffs(year),
        assessed_result=drafts.result,
        employment=employment,
        household=household,
    )
    return year_figures(
        year,
        year_kind(year, today),
        of_year(facts.allocations, year, rule_set, drafts.years(rule_set)),
        year_draft,
        effect,
        tenancies=facts.tenancies,
        purchase_year=facts.property.purchase_date.year,
        handover=facts.property.purchase_date,
        until=today,
    )


def actual_year_before_tax(
    facts: DraftFacts,
    year: int,
    today: date,
    *,
    rows: Sequence[AllocationFact] | None = None,
) -> YearFigures:
    """The cash of `actual_year` without the year's tax effect (phase 10 §7.43 (b), D607): the
    same year figures from the same counted lines (`rows`, rest_of_year.counted_rows, given when
    the caller has them), `tax_effect` None, so `net_cash` is actual_year's net_cash + its tax
    effect. No draft: the draft only moves pre-handover income from other income into the rent
    row (D63), and net_cash adds both, so the cash figures are the same without it (result and
    AfA are None here). Needs no tax inputs and no tariff file."""
    counted = counted_rows(facts, year) if rows is None else rows
    return year_figures(
        year,
        year_kind(year, today),
        counted,
        None,
        None,
        tenancies=facts.tenancies,
        purchase_year=facts.property.purchase_date.year,
        handover=facts.property.purchase_date,
        until=today,
    )


def actual_years(
    facts: DraftFacts,
    today: date,
    owners: Sequence[OwnerTaxProfile],
    inputs: Sequence[IncomeInputFact],
    *,
    rule_sets: RuleSets = registry.rule_set_or_latest,
    tariffs: Tariffs = registry.tariff,
    contexts: Contexts | None = None,
) -> list[YearFigures]:
    """Every owned year from the purchase year through today's (the last one partial before
    31 Dec), oldest first; none before the purchase or after the end of ownership."""
    prop = facts.property
    last = today.year
    if prop.ownership_ended_on is not None:
        last = min(last, prop.ownership_ended_on.year)
    drafts = _Drafts(facts, rule_sets)
    return [
        actual_year(
            facts,
            y,
            today,
            owners,
            inputs,
            rule_sets=rule_sets,
            tariffs=tariffs,
            drafts=drafts,
            contexts=contexts,
        )
        for y in range(prop.purchase_date.year, last + 1)
    ]


def _projected_facts(facts: DraftFacts, rows, tax_inputs) -> DraftFacts:
    return facts.model_copy(
        update={
            "allocations": [*facts.allocations, *rows],
            "tax_inputs": [*facts.tax_inputs, *tax_inputs],
            "checklist": None,
            "today": None,
            "coverage": [],
            "pending": OpenLines(count=0),
        }
    )


def _value(levers: Levers, purchase_price: Decimal, n: int) -> Decimal:
    base = levers.today_value if levers.today_value is not None else purchase_price
    return cents(base * (ONE + levers.value_growth) ** n)


def value_today(levers: Levers | None, purchase_price: Decimal) -> Decimal:
    """The property's value in today's year (n = 0): the scenario's today value, else the
    purchase price. Phase 6's net worth shows it as the property's estimate (D167 (4)), so
    the Übersicht and the Planung screen start from the same figure."""
    return cents(purchase_price) if levers is None else _value(levers, purchase_price, 0)


def _shares(facts: DraftFacts, owners: Sequence[OwnerTaxProfile]) -> list[TaxOwner]:
    """The owners' shares of the property; equal shares of the profiles when it lists none."""
    if facts.owners:
        return list(facts.owners)
    return [
        TaxOwner(owner_id=o.owner_id, share={"numerator": 1, "denominator": len(owners)})
        for o in owners
    ]


def project(
    facts: DraftFacts,
    levers: Levers,
    owners: Sequence[OwnerTaxProfile],
    inputs: Sequence[IncomeInputFact],
    today: date,
    loans: Mapping[UUID, LoanTerms],
    *,
    scenario_id: UUID | None = None,
    rule_sets: RuleSets = registry.rule_set_or_latest,
    tariffs: Tariffs = registry.tariff,
    contexts: Contexts | None = None,
) -> Projection:
    """§5.4 and the sale (§5.5). levers.sale_year must be after today's year (the caller
    refuses it otherwise: scenario.sale_year_before_today). `contexts`: the phase 4b inputs of
    each year (D98); with children in a projected year's context the `tax.no_child_allowances`
    assumption is dropped."""
    if levers.sale_year <= today.year:
        raise ValueError("the sale year is after today's year")
    prop = facts.property
    drafts = _Drafts(facts, rule_sets)
    actual = [
        actual_year(
            facts,
            y,
            today,
            owners,
            inputs,
            rule_sets=rule_sets,
            tariffs=tariffs,
            drafts=drafts,
            contexts=contexts,
        )
        for y in range(prop.purchase_date.year, today.year + 1)
    ]

    found = running_forecast(facts, loans, today, actual)
    split = None
    if found is not None:
        split = _running_cash(
            facts,
            found,
            levers,
            today,
            actual[-1],
            owners,
            inputs,
            rule_sets,
            tariffs,
            drafts,
            contexts,
        )
    rest = None if split is None else split.forecast
    synthesis = synthesize(
        facts, levers, loans, today, scenario_id=scenario_id, rule_sets=rule_sets
    )
    projected_facts = _projected_facts(facts, synthesis.all_rows(), synthesis.tax_inputs)
    projected_years = RunYears(projected_facts.allocations)
    scenario_refs = [SourceRef(kind="scenario", id=scenario_id)] if scenario_id else []
    assumptions: list[Assumption] = [
        Assumption(code="sale.on_31_december", params={"year": str(levers.sale_year)}),
        Assumption(code="tax.no_child_allowances"),
    ]

    def ref_of(row) -> SourceRef:
        return synthesis.refs.get(row.allocation_id) or SourceRef(
            kind="allocation", id=row.allocation_id, amount=row.amount
        )

    years: list[YearFigures] = []
    year_drafts: dict[int, AnlageVDraft] = {}
    zve_bases: dict[int, tuple] = {}
    provisional: list[int] = []
    children_modelled = False
    for year in range(today.year + 1, levers.sale_year + 1):
        n = year - today.year
        rule_set = rule_sets(year)
        year_draft = draft(projected_facts, year, rule_set, years=projected_years(rule_set))
        year_drafts[year] = year_draft
        if any(w.code is WarningCode.DRAFT_FORM_PROVISIONAL for w in year_draft.warnings):
            provisional.append(year)
        employment, household = _contexts(contexts, year, year_draft.totals.result)
        if household is not None and household.children:
            children_modelled = True
        base, effect = year_tax_effect(
            year,
            year_draft.totals.result,
            inputs,
            owners,
            tariffs(year),
            assessed_result=drafts.result,
            employment=employment,
            household=household,
        )
        zve_bases[year] = (base, effect)
        value = _value(levers, prop.purchase_price, n)
        figures = year_figures(
            year,
            YearKind.PROJECTED,
            of_year(projected_facts.allocations, year, rule_set, projected_years(rule_set)),
            year_draft,
            effect,
            tenancies=facts.tenancies,
            purchase_year=prop.purchase_date.year,
            handover=prop.purchase_date,
            value=value,
            loan_balance=synthesis.balances.get(year, ZERO),
            extra_sources=scenario_refs,
            ref_of=ref_of,
        )
        years.append(figures)
    if children_modelled:
        assumptions = [a for a in assumptions if a.code != "tax.no_child_allowances"]
    if provisional:
        assumptions.append(
            Assumption(
                code="draft.form_provisional",
                params={"years": ",".join(str(y) for y in provisional)},
            )
        )

    sale_year = levers.sale_year
    last = years[-1]
    sale_rule_set = rule_sets(sale_year)
    sale_tariff = tariffs(sale_year)
    if sale_tariff.reused_from is not None:
        assumptions.append(
            Assumption(
                code="tariff.reused",
                params={"year": str(sale_year), "from": str(sale_tariff.reused_from)},
            )
        )
    base, effect = zve_bases[sale_year]
    result = sale(
        _sale_facts(
            facts,
            owners,
            inputs,
            loans,
            owned=[*actual, *years],
            sale_draft=year_drafts[sale_year],
            base=base,
            effect=effect,
            value=last.value or ZERO,
            loan_balance=last.loan_balance or ZERO,
            selling_costs_rate=levers.selling_costs_rate,
            rule_set=sale_rule_set,
            scenario_refs=scenario_refs,
            assumptions=assumptions,
            forecast={} if rest is None else {today.year: rest},
        ),
        sale_tariff,
    )
    sale_draft = year_drafts[sale_year]
    return Projection(
        property_id=prop.id,
        scenario=levers,
        scenario_id=scenario_id,
        tariff=TariffStamp(
            tax_year=sale_tariff.tax_year,
            version=sale_tariff.version,
            reused_from=sale_tariff.reused_from,
        ),
        rule_set=sale_draft.rule_set,
        years=years,
        sale=result,
        assumptions=assumptions,
        rest_of_year_cash=rest,
        rest_of_year_split=split,
    )


def running_forecast(
    facts: DraftFacts,
    loans: Mapping[UUID, LoanTerms | None],
    today: date,
    actual: Sequence[YearFigures],
) -> Forecast | None:
    """§7.29 (f), D395: the running year's forecast (its rows' net cash before upkeep and tax),
    when the newest actual year is today's and still running (ACTUAL_PARTIAL) and the property
    is still owned after it; None otherwise (31 Dec, a handover after today's year, the
    ownership ended)."""
    if (
        not actual
        or actual[-1].year != today.year
        or actual[-1].kind is not YearKind.ACTUAL_PARTIAL
    ):
        return None
    ended = facts.property.ownership_ended_on
    if ended is not None and ended.year <= today.year:
        return None
    return forecast_of(facts, loans, today)


def months_left(today: date, first_month: int) -> int:
    """§7.29 (f) 2: the running year's months still to come, today's included (12 on 1 Jan),
    from the handover's month in a purchase year whose handover is still ahead."""
    return 13 - max(today.month, first_month)


def pro_rata_upkeep(upkeep_per_year: Decimal, months: int) -> Decimal:
    """The scenario's upkeep for `months` of a year, at the first projected year's level."""
    return cents(upkeep_per_year * months / 12)


def running_cash(
    cash: Decimal,
    upkeep_per_year: Decimal,
    months: int,
    effect_with: Decimal | None,
    effect_actual: Decimal | None,
) -> tuple[Decimal, Decimal, Decimal]:
    """§7.29 (f) 2 (fixture rest_of_year_sale.yaml `running_cash`): (upkeep, tax, running cash)
    of the running year's forecast as the sale counts it: cash − upkeep − tax, the tax being the
    year's effect with the forecast and upkeep rows less the effect it carries (0 without
    either)."""
    upkeep = pro_rata_upkeep(upkeep_per_year, months)
    tax = ZERO if effect_with is None or effect_actual is None else effect_with - effect_actual
    return upkeep, tax, cash - upkeep - tax


def _forecast_facts(facts: DraftFacts, found: Forecast, upkeep: Decimal, year: int) -> DraftFacts:
    """The real facts with the forecast's rows and the upkeep row as lines of `year` (never
    stored), for the year's draft as a projected year is drafted (the upkeep row out of the
    15 % test, as synthesize's)."""
    prop = facts.property
    units = {t.id: t.unit_id for t in facts.tenancies}
    lines = {a.allocation_id: a for a in facts.allocations}

    def uid(*parts: object) -> UUID:
        return uuid5(NAMESPACE, "|".join(str(p) for p in ("forecast", prop.id, year, *parts)))

    rows = []
    for i, r in enumerate(found.rest.rows):
        if r.category in INCOME:
            extra = {"tenancy_id": r.basis, "unit_id": units.get(r.basis)}
        elif r.category in LOAN:
            extra = {"loan_id": r.basis}
        else:
            line = lines.get(r.basis)
            extra = {"unit_id": line.unit_id if line is not None else None}
        rows.append(
            AllocationFact(
                allocation_id=uid(i),
                booking_date=date(year, r.month, 15),
                amount=r.amount,
                category=r.category,
                property_id=prop.id,
                **extra,
            )
        )
    tax_inputs = []
    if upkeep != 0:
        row = AllocationFact(
            allocation_id=uid("upkeep"),
            booking_date=date(year, 12, 15),
            amount=-upkeep,
            category=C.REPAIRS,
            property_id=prop.id,
        )
        rows.append(row)
        tax_inputs.append(
            TaxInputFact(
                id=uid("exclude_from_15pct"),
                property_id=prop.id,
                kind=TaxInputKind.EXCLUDE_FROM_15PCT,
                allocation_id=row.allocation_id,
                value=ExcludeFrom15Pct(reason="annual_maintenance"),
            )
        )
    return _projected_facts(facts, rows, tax_inputs)


def _running_cash(
    facts: DraftFacts,
    found: Forecast,
    levers: Levers,
    today: date,
    so_far: YearFigures,
    owners: Sequence[OwnerTaxProfile],
    inputs: Sequence[IncomeInputFact],
    rule_sets: RuleSets,
    tariffs: Tariffs,
    drafts: "_Drafts",
    contexts: Contexts | None,
) -> RestOfYearSplit:
    """§7.29 (f) 2, 3: the forecast's cash, the upkeep and the tax difference of the months
    left (today's month, or the handover's, to December)."""
    year = today.year
    months = months_left(today, found.first_month)
    upkeep = pro_rata_upkeep(levers.upkeep_per_year, months)
    effect_actual = so_far.tax_effect.effect if so_far.tax_effect is not None else None
    effect_with = None
    if effect_actual is not None:
        running = _forecast_facts(facts, found, upkeep, year)
        rule_set = rule_sets(year)
        year_draft = draft(running, year, rule_set, years=RunYears(running.allocations)(rule_set))
        employment, household = _contexts(contexts, year, year_draft.totals.result)
        _, effect = year_tax_effect(
            year,
            year_draft.totals.result,
            inputs,
            owners,
            tariffs(year),
            assessed_result=drafts.result,
            employment=employment,
            household=household,
        )
        effect_with = effect.effect if effect is not None else None
    upkeep, tax, forecast = running_cash(
        found.rest.net_cash, levers.upkeep_per_year, months, effect_with, effect_actual
    )
    return RestOfYearSplit(
        year=year,
        from_month=13 - months,
        cash=found.rest.net_cash,
        upkeep=upkeep,
        tax=tax,
        forecast=forecast,
        year_net_cash=so_far.net_cash + forecast,
    )


def year_cash_flows(
    owned: Sequence[YearFigures], property_id: UUID, forecast: Mapping[int, Decimal] | None = None
) -> list[DatedFlow]:
    """Each owned year's cash flow on its 31 Dec: its net cash, plus (§7.29 (f), D395) the
    forecast months' net cash `forecast` names for it (only ever the running year)."""
    forecast = forecast or {}
    return [
        DatedFlow(
            on=date(y.year, 12, 31),
            amount=y.net_cash + forecast.get(y.year, ZERO),
            kind="cash_flow",
            sources=[SourceRef(kind="property", id=property_id)],
        )
        for y in owned
    ]


def _price_renovation(facts: DraftFacts) -> Decimal:
    """The gross of the seller's renovation claimed out of the price while the claim counts
    (phase 3 D287), else 0.00: §23 then reads the price without it (sale.py)."""
    claim = afa_facts(facts).price_renovation
    return claim.amount if claim is not None else ZERO


def _sale_facts(
    facts: DraftFacts,
    owners: Sequence[OwnerTaxProfile],
    inputs: Sequence[IncomeInputFact],
    loans: Mapping[UUID, LoanTerms],
    *,
    owned: Sequence[YearFigures],
    sale_draft: AnlageVDraft,
    base: ZveEstimate | None,
    effect: TaxEffect | None,
    value: Decimal,
    loan_balance: Decimal,
    selling_costs_rate: Decimal,
    rule_set: RuleSet,
    scenario_refs: Sequence[SourceRef],
    assumptions: list[Assumption],
    forecast: Mapping[int, Decimal] | None = None,
) -> SaleFacts:
    """The sale's facts for a sale in the last of the `owned` years (every year owned, oldest
    first, its last one the sale year), as project() and sale_today() hand them to sale();
    appends the sale.no_contract_date and sale.tax_without_income assumptions it makes.
    `forecast`: per year the forecast months' net cash added to its cash flow (§7.29 (f))."""
    prop = facts.property
    last = owned[-1]
    sale_year = last.year
    free_from = None
    if prop.notarized_on is not None:
        free_from = tax_free_from(prop.notarized_on, rule_set)
    else:
        assumptions.append(Assumption(code="sale.no_contract_date"))
    override = None
    if effect is not None and effect.source == "override" and effect.breakdown_with is None:
        override = _override_rate(inputs, sale_year)
    if effect is None:
        assumptions.append(Assumption(code="sale.tax_without_income"))

    cash_flows = year_cash_flows(owned, prop.id, forecast)
    afa_building = sum((y.afa or ZERO for y in owned), ZERO)
    afa_movable = sum((y.afa_movable or ZERO for y in owned), ZERO)  # D94: the kitchen's too
    sale_afa = sale_draft.afa
    additions = sale_afa.additions if sale_afa is not None else ZERO
    return SaleFacts(
        sale_year=sale_year,
        purchase_date=prop.purchase_date,
        tax_free_from=free_from,
        purchase_price=prop.purchase_price,
        cost_rows=sum((c.amount for c in facts.cost_rows), ZERO),
        loan_principal=sum((t.principal for t in loans.values()), ZERO),
        value=value,
        selling_costs_rate=selling_costs_rate,
        afa_claimed_building=afa_building,
        afa_claimed_movable=afa_movable,
        loan_balance=loan_balance,
        zve_base=base.amount if base is not None else None,
        result_sale_year=last.taxable_result or ZERO,
        shares=_shares(facts, owners),
        profiles=owners,
        cash_flows=cash_flows,
        freigrenze=rule_set.speculation_freigrenze,
        basis_additions=additions,
        price_renovation=_price_renovation(facts),
        override_rate=override,
        value_sources=[*scenario_refs, SourceRef(kind="property", id=prop.id)],
        balance_sources=[SourceRef(kind="loan", id=loan_id) for loan_id in loans],
        tax_sources=[*(effect.sources if effect is not None else [])],
    )


def sale_today(
    facts: DraftFacts,
    owners: Sequence[OwnerTaxProfile],
    inputs: Sequence[IncomeInputFact],
    today: date,
    loans: Mapping[UUID, LoanTerms],
    *,
    value: Decimal,
    loan_balance: Decimal,
    selling_costs_rate: Decimal,
    rule_sets: RuleSets = registry.rule_set_or_latest,
    tariffs: Tariffs = registry.tariff,
    contexts: Contexts | None = None,
) -> tuple[SaleResult, list[YearFigures], list[Assumption]]:
    """A sale in today's year at today's `value` and `loan_balance` (Übersicht's „Gewinn bei
    Verkauf heute“, Luis 21 Nov 2026), through the same sale() and the same facts project()
    builds for its sale year, the actual years it read (actual_years' list: purchase year
    … today's year), and the assumptions the sale made, as project() states them
    (sale.no_contract_date, sale.tax_without_income: no income input, so the sale tax is not
    computed and reads 0).

    sale() puts the sale on 31 December of its sale year (D88), so the §23 test is made for 31
    Dec of today's year, not for today: the two differ only when the ten-year period ends
    between today and 31 Dec. The AfA added back is every owned year's, today's year's in
    full; the sale tax is computed on today's year's base and the property's result booked so
    far, as the actual year's tax effect is."""
    year = today.year
    drafts = _Drafts(facts, rule_sets)
    actual = actual_years(
        facts, today, owners, inputs, rule_sets=rule_sets, tariffs=tariffs, contexts=contexts
    )
    year_draft = drafts(year)
    assumptions: list[Assumption] = []
    employment, household = _contexts(contexts, year, year_draft.totals.result)
    base, effect = year_tax_effect(
        year,
        year_draft.totals.result,
        inputs,
        owners,
        tariffs(year),
        assessed_result=drafts.result,
        employment=employment,
        household=household,
    )
    result = sale(
        _sale_facts(
            facts,
            owners,
            inputs,
            loans,
            owned=actual,
            sale_draft=year_draft,
            base=base,
            effect=effect,
            value=value,
            loan_balance=loan_balance,
            selling_costs_rate=selling_costs_rate,
            rule_set=rule_sets(year),
            scenario_refs=[],
            assumptions=assumptions,
        ),
        tariffs(year),
    )
    return result, actual, assumptions


def _override_rate(inputs: Sequence[IncomeInputFact], year: int) -> Decimal | None:
    """The marginal_rate_override that applies to `year` (D83: the latest year ≤ `year` with
    rows in force), as income.year_tax_effect used it."""
    rows = [r for r in in_force(inputs) if r.tax_year <= year]
    if not rows:
        return None
    used = max(r.tax_year for r in rows)
    overrides = [
        r for r in rows if r.tax_year == used and r.kind is IncomeInputKind.MARGINAL_RATE_OVERRIDE
    ]
    if not overrides:
        return None
    value = overrides[-1].value
    assert isinstance(value, MarginalRateOverride)
    return value.rate
