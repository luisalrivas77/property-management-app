"""Phase 11 (docs/phases/phase-11.md §5, §6, §8, §13): the deduction catalogue, the code
finder and the decision rule against tests/fixtures/phase11. The fixtures are the contract."""

from decimal import Decimal

import pytest
from fixture_models_phase11 import (
    TAX_YEAR,
    BookedDismissalCase,
    CatalogueCase,
    DecideCase,
    MergeCase,
    NeedsCase,
    TaxYearCase,
    World,
    ident,
    load,
    raw,
)
from pydantic import ValidationError

from hausbuch.rules.errors import RuleError
from hausbuch.rules.matching import payee_key
from hausbuch.rules.tax import registry
from hausbuch.rules.tax.deductions.decide import (
    DecideFacts,
    apply_booked_dismissals,
    decide,
    merge_insurance,
    tax_year_of,
)
from hausbuch.rules.tax.deductions.matchers import find
from hausbuch.schemas.deductions import DeductionCatalogue, DeductionKind
from hausbuch.schemas.employment import InsuranceItem, OwnerReturnFacts
from hausbuch.schemas.enums import IncomeInputKind
from hausbuch.schemas.performance import IncomeInputFact

CATALOGUE = load("deduction_catalogue")
MATCHERS = load("deduction_matchers")
DECIDE = load("deduction_decide")


def _by_name(cases):
    return [pytest.param(c, id=c.name) for c in cases]


def facts_of(world: World, stored=(), gde: Decimal | None = None) -> DecideFacts:
    rows = [r.row() for r in world.rows]
    owners = []
    for label in world.owners:
        owner = ident(label)
        pay = world.pay.get(label)
        owners.append(
            OwnerReturnFacts(
                owner_id=owner,
                inputs=[r for r in rows if r.owner_id == owner],
                expected_gross_pay=None
                if pay is None
                else IncomeInputFact(
                    id=ident(f"pay:{label}"),
                    owner_id=owner,
                    kind=IncomeInputKind.EXPECTED_GROSS_PAY,
                    tax_year=TAX_YEAR,
                    value={"amount": str(pay)},
                ),
            )
        )
    return DecideFacts(
        owner_facts=owners,
        household_rows=[r for r in rows if r.owner_id is None],
        private_costs=[c.row() for c in world.private_costs],
        tariff=registry.tariff(TAX_YEAR),
        rs=registry.anlage_n(TAX_YEAR),
        rule_set=registry.rule_set_or_latest(TAX_YEAR),
        stored={ident(s.candidate): s.stored(ident(s.candidate)) for s in stored},
        gde=gde,
    )


# --- deduction_catalogue.yaml -------------------------------------------------------------


@pytest.mark.parametrize("case", _by_name(CATALOGUE.cases))
def test_catalogue(case: CatalogueCase):
    if case.add_kinds is None:
        catalogue = registry.deductions(case.year)
        assert catalogue.reused_from == case.reused_from
        assert len(catalogue.kinds) >= (case.kinds_at_least or 1)
        return
    data = CATALOGUE.base | {"kinds": CATALOGUE.base["kinds"] + case.add_kinds}
    with pytest.raises((ValueError, RuleError)) as refused:
        registry.check_limits(DeductionCatalogue.model_validate(data))
    assert case.error in str(refused.value)


def test_the_base_catalogue_itself_loads():
    registry.check_limits(DeductionCatalogue.model_validate(CATALOGUE.base))


def test_every_limit_of_the_2026_file_resolves():
    catalogue = registry.deductions(2026)
    for kind in catalogue.kinds:
        if kind.limits is not None:
            for path in (kind.limits.rate, kind.limits.cap):
                if path is not None:
                    assert isinstance(registry.resolve_limit(path, 2026), Decimal)


# --- deduction_matchers.yaml --------------------------------------------------------------


@pytest.mark.parametrize("case", _by_name(MATCHERS.cases))
def test_matchers(case):
    catalogue = registry.deductions(TAX_YEAR)
    lines = case.world.finder_lines()
    found = find(TAX_YEAR, catalogue, lines)
    assert [f.deduction_key for f in found] == [e.kind for e in case.expect]
    facts = facts_of(case.world)
    for got, want in zip(found, case.expect, strict=True):
        assert got.allocation_ids == [ident(x) for x in want.lines]
        assert got.paid == want.paid
        assert got.owner_id == (None if want.owner is None else ident(want.owner))
        assert got.property_id == (None if want.property is None else ident(want.property))
        assert (got.group_key is not None) == want.group
        assert got.reason["code"] == want.reason
        expected = None if want.value is None else _with_key(want.value, str(got.key))
        assert got.value == expected
        card = decide(got, catalogue, facts)
        assert card.missing == want.missing


def _with_key(value, key: str):
    if isinstance(value, dict):
        return {k: _with_key(v, key) for k, v in value.items()}
    if isinstance(value, list):
        return [_with_key(v, key) for v in value]
    return key if value == "KEY" else value


def test_the_key_is_stable_and_survives_a_rebooking():
    """§9: the key is the transaction's, so a re-booked line (a new allocation) keeps it."""
    case = next(c for c in MATCHERS.cases if c.name == "weak_signal_above_threshold")
    catalogue = registry.deductions(TAX_YEAR)
    lines = case.world.finder_lines()
    first = find(TAX_YEAR, catalogue, lines)
    rebooked = [x.model_copy(update={"allocation_id": ident("e1-new")}) for x in lines]
    again = find(TAX_YEAR, catalogue, rebooked)
    assert [f.key for f in first] == [f.key for f in again]
    assert again[0].allocation_id == ident("e1-new")


def test_a_line_of_another_year_is_not_this_years_candidate():
    case = next(c for c in MATCHERS.cases if c.name == "weak_signal_above_threshold")
    catalogue = registry.deductions(2027)
    assert find(2027, catalogue, case.world.finder_lines()) == []


def test_per_payee_groups_by_the_payee_key():
    case = next(c for c in MATCHERS.cases if c.name == "insurance_one_candidate_per_payee")
    found = find(TAX_YEAR, registry.deductions(TAX_YEAR), case.world.finder_lines())
    first = case.world.lines[0]
    assert found[0].group_key == f"payee:{payee_key(first.payee, first.purpose)}:{ident('A')}"


# --- deduction_decide.yaml ----------------------------------------------------------------


def _decide_cases(kind):
    return _by_name([c for c in DECIDE.cases if isinstance(c, kind)])


@pytest.mark.parametrize("case", _decide_cases(DecideCase))
def test_decide(case: DecideCase):
    catalogue = registry.deductions(TAX_YEAR)
    facts = facts_of(case.world, case.stored, case.gde)
    if case.candidates:
        found = [c.found() for c in case.candidates]
    else:
        found = find(TAX_YEAR, catalogue, case.world.finder_lines())
    cards = [decide(f, catalogue, facts) for f in found]
    cards = [c for c in cards if c.state != "covered"]
    assert len(cards) == len(case.expect), [c.state for c in cards]
    for card, want in zip(cards, case.expect, strict=True):
        assert card.state == want.state
        for name in (
            "state_code",
            "state_params",
            "missing",
            "amount",
            "line_key",
            "effect",
            "effect_code",
            "effect_params",
            "dismiss_reason",
        ):
            expected = getattr(want, name)
            if expected is not None:
                assert getattr(card, name) == expected, name
        if want.room_left is not None:
            assert card.room_left is not None
            assert card.room_left.model_dump(exclude_none=True) == want.room_left.model_dump(
                exclude_none=True
            )
        if want.maybe_covered_by is not None:
            assert card.maybe_covered_by == [ident(x) for x in want.maybe_covered_by]
        if want.return_input is not None:
            assert card.return_input_id == ident(want.return_input)


@pytest.mark.parametrize("case", _decide_cases(BookedDismissalCase))
def test_booked_dismissal(case: BookedDismissalCase):
    dismissed = {(d.group, payee_key(d.payee, None)): d.difference for d in case.dismissed}
    got = apply_booked_dismissals(
        [(p.group, payee_key(p.payee, None), p.difference) for p in case.proposals], dismissed
    )
    assert got == case.expect


@pytest.mark.parametrize("case", _decide_cases(MergeCase))
def test_merge_insurance(case: MergeCase):
    from fixture_models_phase11 import _ids

    row = None if case.row is None else case.row.row()
    merged = merge_insurance(row, InsuranceItem.model_validate(_ids(case.item)))
    assert merged.model_dump(mode="json") == _ids(case.expect)


@pytest.mark.parametrize("case", _decide_cases(NeedsCase))
def test_catalogue_kind(case: NeedsCase):
    with pytest.raises(ValidationError, match=case.error):
        DeductionKind.model_validate(case.kind)


@pytest.mark.parametrize("case", _decide_cases(TaxYearCase))
def test_tax_year(case: TaxYearCase):
    assert tax_year_of(case.paid_on, case.document_date, case.received_on) == case.expect


def test_every_fixture_names_its_cases_once():
    for name in ("deduction_catalogue", "deduction_matchers", "deduction_decide"):
        names = [c["name"] for c in raw(name)["cases"]]
        assert len(names) == len(set(names)), name
