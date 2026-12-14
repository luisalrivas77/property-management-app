"""§5.9, D98: what phase 4's zvE estimate and the whole-return estimate take from phase 4b.

`employment_summary`: one owner's gross, its source, the Werbungskosten applied and the
Vorsorge deductible (from `draft_n`'s figures and `vorsorge`). `household_figures`: the
household's context for the assessed tax (D109, D112, D102):

- Lohnersatzleistungen `L` per owner = Σ Nr. 15 of the certificates (real or projected) + the
  typed `replacement_income` rows, less the part of the Arbeitnehmer-Pauschbetrag not used
  against pay (§32b Abs. 2: `unused = min(own, max(0, 1,230 − gross))`); an owner without any
  pay source (no `itemise` result) counts with gross 0, so only their typed rows, less the whole
  Pauschbetrag (D102 amended 15 Nov 2026); a typed amount equal to one of that owner's non-zero
  Nr. 15 amounts raises `return.benefit_possible_double`;
- church tax paid = Σ Nr. 6 + Nr. 7 over the certificates;
- donations within `20 % × max(0, GdE)`, cut to the cent (§10b Abs. 1); the excess raises
  `return.donation_over_cap {excess}` (no carry-forward);
- childcare per row `min(cents(amount × 80 %), 4,800)` (§10 Abs. 1 Nr. 5); a child 14 before the
  year began: RuleError `return.childcare_age`; one `return.childcare_until_14` per child turning
  14 in the year;
- §35a: any row paid in cash: RuleError `return.household_services_cash`; the credit per class
  `min(cents(labour × 20 %), cap)`.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_DOWN, Decimal
from uuid import UUID

from hausbuch.rules.errors import (
    ANLAGE_N_NO_PAY,
    RETURN_CHILDCARE_AGE,
    RETURN_HOUSEHOLD_SERVICES_CASH,
    RETURN_INPUT_SCOPE_INVALID,
    RuleError,
)
from hausbuch.rules.tax._common import unique, warning
from hausbuch.schemas.employment import (
    AnlageNRuleSet,
    OwnerEmployment,
    OwnerReturnFacts,
    ReturnInputFact,
)
from hausbuch.schemas.enums import IncomeInputKind
from hausbuch.schemas.enums import ReturnInputKind as K
from hausbuch.schemas.performance import HouseholdTaxContext, IncomeInputFact, Tariff
from hausbuch.schemas.tax import DraftWarning, SourceRef, WarningCode

from ._base import SPANNING_KINDS, ZERO, cents, current, in_year, row_sources
from .draft import Itemised, itemise
from .payslip import pay_of_rows
from .vorsorge import vorsorge

CENT = Decimal("0.01")
_SERVICE_CLASSES = ("handwerker", "haushaltsnah", "minijob")


def employment_summary(
    facts: OwnerReturnFacts, tax_year: int, rs: AnlageNRuleSet, tariff: Tariff
) -> OwnerEmployment:
    """One owner's Anlage N summary for phase 4's zvE estimate. RuleError as `itemise`
    (anlage_n.no_pay when the owner has no pay source at all)."""
    item = itemise(facts, tax_year, rs, tariff)
    if item.gross_source == "declared_none":
        # „Kein Arbeitslohn“ (D195): nothing counted, as for an owner without any pay source
        return OwnerEmployment(
            owner_id=facts.owner_id,
            gross=ZERO,
            gross_source="declared_none",
            wk_applied=ZERO,
            vorsorge=ZERO,
            sources=item.line_sources["pay"],
        )
    v = vorsorge(facts, tax_year, rs, tariff)
    return OwnerEmployment(
        owner_id=facts.owner_id,
        gross=item.gross,
        gross_source=item.gross_source,
        wk_applied=item.applied,
        vorsorge=v.deductible,
        sources=unique([*(ref for refs in item.line_sources.values() for ref in refs), *v.sources]),
    )


@dataclass
class HouseholdFigures:
    context: HouseholdTaxContext
    allowance_unused: Decimal = ZERO
    donated: Decimal = ZERO
    warnings: list[DraftWarning] = field(default_factory=list)
    # context.sources split by what each one proves: benefits, church_tax_paid, donations,
    # childcare, children, credit_35a (the Gesamt card's line sources)
    line_sources: dict[str, list[SourceRef]] = field(default_factory=dict)


def household_figures(
    items: dict[UUID, Itemised],
    owner_facts: list[OwnerReturnFacts],
    household_rows: list[ReturnInputFact],
    gde: Decimal,
    tax_year: int,
    tariff: Tariff,
) -> HouseholdFigures:
    """The household context of `tax_year` from the owners' figures and the household rows
    (the module docstring). `items` holds the `itemise` result of each owner with a pay
    source; an owner of `owner_facts` missing from it has none and brings only their typed
    wage-replacement benefits."""
    warnings: list[DraftWarning] = []
    refs: list[SourceRef] = []
    lines: dict[str, list[SourceRef]] = {}

    def cite(line: str, found: list[SourceRef]) -> None:
        refs.extend(found)
        lines.setdefault(line, []).extend(found)

    benefits = unused_total = ZERO
    church_paid = ZERO
    for facts in owner_facts:
        # None: an owner without any pay source, whose typed benefits still count (D102
        # amended 15 Nov 2026), against the whole Pauschbetrag since the gross is 0
        item = items.get(facts.owner_id)
        year_rows = [r for r in in_year(facts.inputs, tax_year) if r.tax_year == tax_year]
        typed = [r for r in year_rows if r.kind is K.REPLACEMENT_INCOME]
        on_certificates = item.replacement_benefits if item is not None else ZERO
        gross = item.gross if item is not None else ZERO
        own = on_certificates + sum((r.value.amount for r in typed), ZERO)
        unused = min(own, max(ZERO, tariff.employee_allowance - gross))
        benefits += own - unused
        unused_total += unused
        if own:
            cite("benefits", row_sources(typed))
            if item is not None and on_certificates:
                cite("benefits", item.pay.sources())
        nr15 = {
            r.value.replacement_benefits
            for r in year_rows
            if r.kind is K.WAGE_CERTIFICATE and r.value.replacement_benefits > 0
        }
        if any(r.value.amount in nr15 for r in typed):
            warnings.append(warning(WarningCode.RETURN_BENEFIT_POSSIBLE_DOUBLE, row_sources(typed)))
        if item is None:
            continue
        paid = sum((c.church_tax + c.church_tax_spouse for c in item.pay.certificates), ZERO)
        if paid:
            church_paid += paid
            cite("church_tax_paid", item.pay.sources())

    rows = in_year(household_rows, tax_year)
    of_year = [r for r in rows if r.tax_year == tax_year]

    donation_rows = [  # church tax by assessment (phase 12 D705 (14)) is no donation
        r for r in of_year if r.kind is K.SPECIAL_EXPENSE and r.value.expense_class == "donation"
    ]
    donated = sum((r.value.amount for r in donation_rows), ZERO)
    cap = (tariff.donation_cap_share * max(ZERO, gde)).quantize(CENT, ROUND_DOWN)
    donations = min(donated, cap)
    if donated > cap:
        warnings.append(
            warning(
                WarningCode.RETURN_DONATION_OVER_CAP,
                row_sources(donation_rows),
                excess=str(donated - cap),
            )
        )
    cite("donations", row_sources(donation_rows))

    child_rows = {r.id: r for r in rows if r.kind is K.CHILD}
    children = [r.value for r in child_rows.values()]
    care = tariff.childcare
    care_rows = [r for r in of_year if r.kind is K.CHILDCARE_COST]
    childcare = ZERO
    turning: set[UUID] = set()
    if care_rows:
        assert care is not None, "the tariff's childcare figures (D112)"
        per_child: dict[UUID, Decimal] = {}
        for r in care_rows:
            child = child_rows.get(r.value.child_id)
            if child is None:
                raise RuleError(
                    RETURN_INPUT_SCOPE_INVALID, "a childcare cost names a child the household lacks"
                )
            born = child.value.born_on
            if born <= date(tax_year - care.max_age, 1, 1):
                raise RuleError(
                    RETURN_CHILDCARE_AGE,
                    f"the child was {care.max_age} before {tax_year} began (§10 Abs. 1 Nr. 5)",
                )
            if born.year == tax_year - care.max_age:
                turning.add(child.id)
            per_child[child.id] = per_child.get(child.id, ZERO) + r.value.amount
        # D112 (e): Σ per child, so two rows of one child (Kita and Tagesmutter) share one cap.
        for paid in per_child.values():
            childcare += min(cents(paid * care.share), care.cap_per_child)
        cite("childcare", row_sources(care_rows))
    warnings += [
        warning(WarningCode.RETURN_CHILDCARE_UNTIL_14, row_sources([child_rows[c]]))
        for c in sorted(turning)
    ]
    cite("children", row_sources(child_rows.values()))

    service_rows = [r for r in of_year if r.kind is K.HOUSEHOLD_SERVICES]
    if any(not r.value.paid_to_account for r in service_rows):
        raise RuleError(
            RETURN_HOUSEHOLD_SERVICES_CASH,
            "a §35a cost paid in cash does not count (§35a Abs. 5 S. 3)",
        )
    credit = ZERO
    if service_rows:
        caps = tariff.household_services
        assert caps is not None, "the tariff's §35a caps (D112)"
        for service_class in _SERVICE_CLASSES:
            labour = sum(
                (
                    r.value.labour_cost
                    for r in service_rows
                    if r.value.service_class == service_class
                ),
                ZERO,
            )
            credit += min(cents(labour * caps.rate), getattr(caps, service_class))
        cite("credit_35a", row_sources(service_rows))

    context = HouseholdTaxContext(
        children=children,
        replacement_benefits=benefits,
        church_tax_paid=church_paid,
        donations=donations,
        childcare=childcare,
        household_services_credit=credit,
        sources=unique(refs),
    )
    return HouseholdFigures(
        context=context,
        allowance_unused=unused_total,
        donated=donated,
        warnings=warnings,
        line_sources={line: unique(found) for line, found in lines.items()},
    )


def household_context(
    owner_facts: list[OwnerReturnFacts],
    household_rows: list[ReturnInputFact],
    tax_year: int,
    rs: AnlageNRuleSet,
    tariff: Tariff,
    *,
    rental_result: Decimal = ZERO,
) -> HouseholdTaxContext:
    """The household context for phase 4's tax effect (D98): `household_figures` with the GdE
    of the owners' Anlage N results plus `rental_result` (the Anlage V results of the year).
    Every owner given must have a pay source (RuleError anlage_n.no_pay otherwise)."""
    items = {f.owner_id: itemise(f, tax_year, rs, tariff) for f in owner_facts}
    gde = sum((i.result for i in items.values()), ZERO) + rental_result
    return household_figures(items, owner_facts, household_rows, gde, tax_year, tariff).context


Contexts = tuple[list[OwnerEmployment] | None, HouseholdTaxContext | None]


@dataclass
class TaxContexts:
    """The D98 contexts of a year for phase 4's tax effect, from the household's current
    return_input rows (`owner_facts` with every year's rows, `household_rows` the household
    kinds'). Call it with the year and the property's result of that year (the GdE for the
    donation cap).

    The source year S is the latest year ≤ Y with a current row of a yearly kind (a child or a
    work item alone, being spanning rows, make no year). No such year: (None, None), phase 4
    unchanged. At S: an Anlage N summary per owner whose pay of S is a certificate or payslips
    (an owner with only expected pay gets none, so D84's default stays); the household context
    of S over every owner (one without any pay source brings only their typed benefits, D102
    amended 15 Nov 2026). A projected year after S reuses S's figures (D98's carry-forward:
    the certified pay, the itemised costs) with no wage-replacement benefits, and the children
    in force in Y (assessed_tax counts their months for Y).

    „Kein Arbeitslohn in <Jahr>“ (D195) holds for its own year only: an owner with a current
    no_pay row of Y and no certificate or payslip of Y gets a summary of gross 0
    (`declared_none`, nothing applied, no Vorsorge), which phase 4 takes instead of any expected
    pay; that owner's figures of an earlier source year are not reused for Y. A no_pay row never
    makes a source year, and one of an earlier source year is read as absent."""

    owner_facts: list[OwnerReturnFacts]
    household_rows: list[ReturnInputFact]
    rules: Callable[[int], AnlageNRuleSet]
    tariffs: Callable[[int], Tariff]
    # The current expected_gross_pay rows (phase 4, all years): an owner whose facts carry
    # none gets the latest one up to the source year, as itemise's last fallback.
    expected_pay: list[IncomeInputFact] = field(default_factory=list)

    def _with_expected(self, facts: OwnerReturnFacts, year: int) -> OwnerReturnFacts:
        if facts.expected_gross_pay is not None:
            return facts
        rows = [
            r
            for r in self.expected_pay
            if r.owner_id == facts.owner_id
            and r.kind is IncomeInputKind.EXPECTED_GROSS_PAY
            and r.tax_year <= year
            and not r.withdrawn
        ]
        if not rows:
            return facts
        latest = max(rows, key=lambda r: r.tax_year)
        return facts.model_copy(update={"expected_gross_pay": latest})

    def source_year(self, tax_year: int) -> int | None:
        rows = [*(r for f in self.owner_facts for r in f.inputs), *self.household_rows]
        years = [
            r.tax_year
            for r in current(rows)
            if r.kind not in SPANNING_KINDS and r.kind is not K.NO_PAY and r.tax_year <= tax_year
        ]
        return max(years) if years else None

    def declared(self, tax_year: int) -> list[OwnerEmployment]:
        """The owners who said „Kein Arbeitslohn“ for `tax_year` and have no certificate or
        payslip of it (D195), as summaries of gross 0."""
        out: list[OwnerEmployment] = []
        for f in self.owner_facts:
            rows = in_year(f.inputs, tax_year)
            markers = [r for r in rows if r.kind is K.NO_PAY and r.tax_year == tax_year]
            if markers and not pay_of_rows(rows, tax_year).certificates:
                out.append(
                    OwnerEmployment(
                        owner_id=f.owner_id,
                        gross=ZERO,
                        gross_source="declared_none",
                        wk_applied=ZERO,
                        vorsorge=ZERO,
                        sources=row_sources(markers),
                    )
                )
        return out

    def __call__(self, tax_year: int, rental_result: Decimal = ZERO) -> Contexts:
        declared = self.declared(tax_year)
        year = self.source_year(tax_year)
        if year is None:
            return declared or None, None
        rs, tariff = self.rules(year), self.tariffs(year)
        owner_facts = [self._with_expected(f, year) for f in self.owner_facts]
        if year < tax_year:
            # a marker holds for its own year only (D195): an earlier one is read as absent
            owner_facts = [
                f.model_copy(update={"inputs": [r for r in f.inputs if r.kind is not K.NO_PAY]})
                for f in owner_facts
            ]
        items: dict[UUID, Itemised] = {}
        for f in owner_facts:
            try:
                items[f.owner_id] = itemise(f, year, rs, tariff)
            except RuleError as error:
                if error.code != ANLAGE_N_NO_PAY:
                    raise
        if year < tax_year:
            # an owner without pay in Y (D195) brings nothing of the source year into Y
            for e in declared:
                items.pop(e.owner_id, None)
        employment = [
            employment_summary(f, year, rs, tariff)
            for f in owner_facts
            if f.owner_id in items
            and items[f.owner_id].gross_source in ("certificate", "payslip", "declared_none")
        ]
        if year < tax_year:
            employment += declared
        gde = sum((i.result for i in items.values()), ZERO) + rental_result
        # every owner: one without pay still brings their typed benefits (D102 amended)
        context = household_figures(
            items, owner_facts, self.household_rows, gde, year, tariff
        ).context
        if year < tax_year:
            in_force = in_year(self.household_rows, tax_year)
            context = context.model_copy(
                update={
                    "replacement_benefits": ZERO,
                    "children": [r.value for r in in_force if r.kind is K.CHILD],
                }
            )
        return employment or None, context
