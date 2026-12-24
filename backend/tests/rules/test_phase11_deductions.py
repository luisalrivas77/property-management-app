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


def test_cloud_and_small_software_match_work_equipment_with_property_target():
    """Cloud hosting (hh_cloud) and low-cost software/domains (hh_software >= 1 €) match
    work_equipment and allow switching to a rental property (Anlage V), while other categories
    still respect the 10 € floor."""
    from datetime import date

    from hausbuch.rules.tax.deductions.matchers import FinderLine
    from hausbuch.schemas.allocation import AllocationCategory
    from hausbuch.schemas.enums import AccountPurpose

    catalogue = registry.deductions(TAX_YEAR)
    lines = [
        FinderLine(
            allocation_id=ident("alloc-cloud"),
            transaction_id=ident("tx-cloud"),
            account_purpose=AccountPurpose.PRIVATE,
            owner_ids=[ident("A")],
            booking_date=date(TAX_YEAR, 4, 1),
            amount=Decimal("-6.50"),
            category=AllocationCategory.HH_CLOUD,
            payee="Scaleway SAS",
        ),
        FinderLine(
            allocation_id=ident("alloc-soft"),
            transaction_id=ident("tx-soft"),
            account_purpose=AccountPurpose.PRIVATE,
            owner_ids=[ident("A")],
            booking_date=date(TAX_YEAR, 4, 2),
            amount=Decimal("-4.99"),
            category=AllocationCategory.HH_SOFTWARE,
            payee="Anthropic Claude",
        ),
        FinderLine(
            allocation_id=ident("alloc-tiny-edu"),
            transaction_id=ident("tx-tiny-edu"),
            account_purpose=AccountPurpose.PRIVATE,
            owner_ids=[ident("A")],
            booking_date=date(TAX_YEAR, 4, 3),
            amount=Decimal("-5.00"),
            category=AllocationCategory.HH_WORK_EDUCATION,
            payee="Tiny Book",
        ),
    ]
    found = find(TAX_YEAR, catalogue, lines)
    assert [(f.deduction_key, f.payee, f.paid) for f in found] == [
        ("work_equipment", "Scaleway SAS", Decimal("6.50")),
        ("work_equipment", "Anthropic Claude", Decimal("4.99")),
    ]
    facts = facts_of(World(owners=["A"], pay={"A": Decimal("60000.00")}))
    cards = [decide(f, catalogue, facts) for f in found]
    assert all(c.allow_property_target is True for c in cards)


def test_telecom_custom_share_omits_monthly_cap_room_left():
    """Telecom candidate with custom professional_share computes uncapped amount and omits
    the 20 €/month cap room_left card."""
    from datetime import date

    from hausbuch.rules.tax.deductions.matchers import FinderLine
    from hausbuch.schemas.allocation import AllocationCategory
    from hausbuch.schemas.enums import AccountPurpose

    catalogue = registry.deductions(TAX_YEAR)
    line = FinderLine(
        allocation_id=ident("alloc-tel"),
        transaction_id=ident("tx-tel"),
        account_purpose=AccountPurpose.PRIVATE,
        owner_ids=[ident("A")],
        booking_date=date(TAX_YEAR, 1, 15),
        amount=Decimal("-600.00"),
        category=AllocationCategory.HH_TELECOM,
        payee="Telekom",
    )
    (found,) = find(TAX_YEAR, catalogue, [line])
    facts = facts_of(World(owners=["A"], pay={"A": Decimal("60000.00")}))

    flat_card = decide(found, catalogue, facts)
    assert flat_card.amount == Decimal("20.00")
    assert flat_card.room_left is not None

    custom_found = found.model_copy(
        update={
            "value": {
                **(found.value or {}),
                "professional_share": {"numerator": 50, "denominator": 100},
            }
        }
    )
    custom_card = decide(custom_found, catalogue, facts)
    assert custom_card.amount == Decimal("300.00")
    assert custom_card.room_left is None


def test_manual_found_excludes_never_codes_and_owned_elsewhere():
    """Manual candidates must never count never_codes (e.g. groceries) or OWNED_ELSEWHERE
    (e.g. donations, property costs) on split or re-categorised transactions."""
    from datetime import UTC, date, datetime

    from hausbuch.rules.tax.deductions.flag import manual_found
    from hausbuch.rules.tax.deductions.matchers import FinderLine, candidate_key
    from hausbuch.schemas.allocation import AllocationCategory
    from hausbuch.schemas.deductions import DeductionCandidate
    from hausbuch.schemas.enums import AccountPurpose

    catalogue = registry.deductions(TAX_YEAR)
    tx = ident("tx-split")
    key = candidate_key(TAX_YEAR, "work_equipment", f"tx:{tx}")
    stored = {
        key: DeductionCandidate(
            id=ident("cand-split"),
            workspace_id=ident("ws-1"),
            candidate_key=key,
            tax_year=TAX_YEAR,
            deduction_key="work_equipment",
            transaction_id=tx,
            allocation_id=ident("alloc-other"),
            found_by="rule",
            catalogue_version=catalogue.version,
            reason={"code": "deduction.manual"},
            status="open",
            recorded_at=datetime(TAX_YEAR, 4, 1, tzinfo=UTC),
        )
    }
    split_lines = [
        FinderLine(
            allocation_id=ident("alloc-other"),
            transaction_id=tx,
            account_purpose=AccountPurpose.PRIVATE,
            owner_ids=[ident("A")],
            booking_date=date(TAX_YEAR, 4, 1),
            amount=Decimal("-40.00"),
            category=AllocationCategory.HH_OTHER,
            payee="Mixed Shop",
        ),
        FinderLine(
            allocation_id=ident("alloc-groceries"),
            transaction_id=tx,
            account_purpose=AccountPurpose.PRIVATE,
            owner_ids=[ident("A")],
            booking_date=date(TAX_YEAR, 4, 1),
            amount=Decimal("-60.00"),
            category=AllocationCategory.HH_GROCERIES,
            payee="Mixed Shop",
        ),
    ]
    (found,) = manual_found(TAX_YEAR, catalogue, split_lines, [], stored)
    assert found.paid == Decimal("40.00")
    assert found.allocation_ids == [ident("alloc-other")]

    # Re-categorised entirely to groceries or donation -> dropped cleanly
    rebooked_groceries = [split_lines[1]]
    assert manual_found(TAX_YEAR, catalogue, rebooked_groceries, [], stored) == []
    rebooked_donation = [
        split_lines[0].model_copy(update={"category": AllocationCategory.HH_DONATION})
    ]
    assert manual_found(TAX_YEAR, catalogue, rebooked_donation, [], stored) == []


def test_subscriptions_cloud_ai_and_rental_vendors_group_while_retail_stays_separate():
    """Claude, Helius, Vultr, hh_software/hh_cloud, and known_rental_payee group and sum per
    company, while general retail shops (hh_online_shopping, hh_electronics) stay per-line."""
    from datetime import date

    from hausbuch.rules.tax.deductions.matchers import FinderLine
    from hausbuch.schemas.allocation import AllocationCategory as C
    from hausbuch.schemas.enums import AccountPurpose

    catalogue = registry.deductions(TAX_YEAR)
    lines = [
        # Two Claude payments (hh_software) + three Helius/Vultr payments (payee_words)
        FinderLine(
            allocation_id=ident("c1"),
            transaction_id=ident("tx-c1"),
            account_purpose=AccountPurpose.PRIVATE,
            owner_ids=[ident("A")],
            booking_date=date(TAX_YEAR, 1, 10),
            amount=Decimal("-20.00"),
            category=C.HH_SOFTWARE,
            payee="Claude.AI Subscription",
        ),
        FinderLine(
            allocation_id=ident("c2"),
            transaction_id=ident("tx-c2"),
            account_purpose=AccountPurpose.PRIVATE,
            owner_ids=[ident("A")],
            booking_date=date(TAX_YEAR, 2, 10),
            amount=Decimal("-20.00"),
            category=C.HH_SOFTWARE,
            payee="Claude.AI Subscription",
        ),
        FinderLine(
            allocation_id=ident("h1"),
            transaction_id=ident("tx-h1"),
            account_purpose=AccountPurpose.PRIVATE,
            owner_ids=[ident("A")],
            booking_date=date(TAX_YEAR, 1, 15),
            amount=Decimal("-49.00"),
            category=C.HH_OTHER,
            payee="Helius Labs",
        ),
        FinderLine(
            allocation_id=ident("h2"),
            transaction_id=ident("tx-h2"),
            account_purpose=AccountPurpose.PRIVATE,
            owner_ids=[ident("A")],
            booking_date=date(TAX_YEAR, 2, 15),
            amount=Decimal("-49.00"),
            category=C.HH_OTHER,
            payee="Helius Labs",
        ),
        FinderLine(
            allocation_id=ident("v1"),
            transaction_id=ident("tx-v1"),
            account_purpose=AccountPurpose.PRIVATE,
            owner_ids=[ident("A")],
            booking_date=date(TAX_YEAR, 1, 20),
            amount=Decimal("-12.00"),
            category=C.HH_CLOUD,
            payee="Vultr Holdings",
        ),
        FinderLine(
            allocation_id=ident("v2"),
            transaction_id=ident("tx-v2"),
            account_purpose=AccountPurpose.PRIVATE,
            owner_ids=[ident("A")],
            booking_date=date(TAX_YEAR, 2, 20),
            amount=Decimal("-12.00"),
            category=C.HH_CLOUD,
            payee="Vultr Holdings",
        ),
        # General retail shops stay separate per transaction
        FinderLine(
            allocation_id=ident("amz1"),
            transaction_id=ident("tx-amz1"),
            account_purpose=AccountPurpose.PRIVATE,
            owner_ids=[ident("A")],
            booking_date=date(TAX_YEAR, 1, 25),
            amount=Decimal("-160.00"),
            category=C.HH_ONLINE_SHOPPING,
            payee="Amazon EU",
        ),
        FinderLine(
            allocation_id=ident("amz2"),
            transaction_id=ident("tx-amz2"),
            account_purpose=AccountPurpose.PRIVATE,
            owner_ids=[ident("A")],
            booking_date=date(TAX_YEAR, 2, 25),
            amount=Decimal("-220.00"),
            category=C.HH_ONLINE_SHOPPING,
            payee="Amazon EU",
        ),
        # Known rental payee paid twice privately -> grouped rental_private_cost
        FinderLine(
            allocation_id=ident("rent-base"),
            transaction_id=ident("tx-rent-base"),
            account_purpose=AccountPurpose.RENTAL,
            property_id=ident("P"),
            owner_ids=[ident("A")],
            booking_date=date(TAX_YEAR, 1, 5),
            amount=Decimal("-80.00"),
            category=C.REPAIRS,
            payee="Handwerker Mietshaus",
        ),
        FinderLine(
            allocation_id=ident("rp1"),
            transaction_id=ident("tx-rp1"),
            account_purpose=AccountPurpose.PRIVATE,
            owner_ids=[ident("A")],
            booking_date=date(TAX_YEAR, 2, 5),
            amount=Decimal("-45.00"),
            category=C.HH_OTHER,
            payee="Handwerker Mietshaus",
        ),
        FinderLine(
            allocation_id=ident("rp2"),
            transaction_id=ident("tx-rp2"),
            account_purpose=AccountPurpose.PRIVATE,
            owner_ids=[ident("A")],
            booking_date=date(TAX_YEAR, 3, 5),
            amount=Decimal("-55.00"),
            category=C.HH_OTHER,
            payee="Handwerker Mietshaus",
        ),
    ]
    found = find(TAX_YEAR, catalogue, lines)
    summary = [
        (f.deduction_key, f.payee, f.paid, f.group_key is not None, len(f.transaction_ids))
        for f in found
    ]
    assert summary == [
        ("work_equipment", "Claude.AI Subscription", Decimal("40.00"), True, 2),
        ("work_equipment", "Helius Labs", Decimal("98.00"), True, 2),
        ("work_equipment", "Vultr Holdings", Decimal("24.00"), True, 2),
        ("work_equipment", "Amazon EU", Decimal("160.00"), False, 1),
        ("rental_private_cost", "Handwerker Mietshaus", Decimal("100.00"), True, 2),
        ("work_equipment", "Amazon EU", Decimal("220.00"), False, 1),
    ]


def test_sum_changed_works_for_grouped_work_equipment_and_private_cost():
    """_sum_changed detects growth on ANY grouped candidate confirmed into return_input
    (work_equipment gross) or tax_input (private_cost amount)."""
    from datetime import UTC, date, datetime
    from uuid import uuid4

    from hausbuch.rules.tax.deductions.matchers import FinderLine
    from hausbuch.schemas.allocation import AllocationCategory as C
    from hausbuch.schemas.deductions import DeductionCandidate
    from hausbuch.schemas.employment import ReturnInputFact
    from hausbuch.schemas.enums import AccountPurpose
    from hausbuch.schemas.tax import TaxInputFact

    catalogue = registry.deductions(TAX_YEAR)
    l1 = FinderLine(
        allocation_id=ident("we-1"),
        transaction_id=ident("tx-we-1"),
        account_purpose=AccountPurpose.PRIVATE,
        owner_ids=[ident("A")],
        booking_date=date(TAX_YEAR, 1, 10),
        amount=Decimal("-20.00"),
        category=C.HH_SOFTWARE,
        payee="Claude.AI",
    )
    l2 = FinderLine(
        allocation_id=ident("we-2"),
        transaction_id=ident("tx-we-2"),
        account_purpose=AccountPurpose.PRIVATE,
        owner_ids=[ident("A")],
        booking_date=date(TAX_YEAR, 2, 10),
        amount=Decimal("-20.00"),
        category=C.HH_SOFTWARE,
        payee="Claude.AI",
    )
    (taken_found,) = find(TAX_YEAR, catalogue, [l1])
    ret_fact = ReturnInputFact(
        id=uuid4(),
        owner_id=ident("A"),
        kind="work_equipment",
        tax_year=TAX_YEAR,
        value={
            "label": "Claude.AI",
            "item_class": "subscription",
            "gross": "20.00",
            "bought_on": "2026-01-10",
            "professional_share": {"numerator": 1, "denominator": 1},
        },
    )
    stored_ret = DeductionCandidate(
        id=uuid4(),
        workspace_id=ident("ws-1"),
        candidate_key=taken_found.key,
        tax_year=TAX_YEAR,
        deduction_key="work_equipment",
        group_key=taken_found.group_key,
        found_by="rule",
        catalogue_version=catalogue.version,
        status="confirmed",
        return_input_id=ret_fact.id,
        recorded_at=datetime(TAX_YEAR, 1, 12, tzinfo=UTC),
    )
    (grown_found,) = find(TAX_YEAR, catalogue, [l1, l2])
    ret_card = decide(
        grown_found,
        catalogue,
        DecideFacts(
            owner_facts=[
                OwnerReturnFacts(owner_id=ident("A"), inputs=[ret_fact]),
            ],
            household_rows=[],
            private_costs=[],
            tariff=registry.tariff(TAX_YEAR),
            rs=registry.anlage_n(TAX_YEAR),
            rule_set=registry.rule_set_or_latest(TAX_YEAR),
            stored={taken_found.key: stored_ret},
        ),
    )
    assert (ret_card.state, ret_card.state_code) == ("needs_update", "deduction.sum_changed")
    assert ret_card.state_params == {"taken": "20.00", "now": "40.00"}
    assert ret_card.proposal["supersedes_id"] == str(ret_fact.id)
    assert ret_card.proposal["value"]["gross"] == "40.00"
    assert ret_card.proposal["value"]["item_class"] == "subscription"

    # Now confirmed into tax_input (private_cost): growth emits target='tax_input'
    tax_fact = TaxInputFact(
        id=uuid4(),
        property_id=ident("P"),
        kind="private_cost",
        tax_year=TAX_YEAR,
        value={
            "label": "Claude.AI",
            "amount": "20.00",
            "cost_class": "software",
            "share": {"numerator": 1, "denominator": 1},
        },
    )
    stored_tax = DeductionCandidate(
        id=uuid4(),
        workspace_id=ident("ws-1"),
        candidate_key=taken_found.key,
        tax_year=TAX_YEAR,
        deduction_key="work_equipment",
        group_key=taken_found.group_key,
        found_by="rule",
        catalogue_version=catalogue.version,
        status="confirmed",
        tax_input_id=tax_fact.id,
        recorded_at=datetime(TAX_YEAR, 1, 12, tzinfo=UTC),
    )
    tax_card = decide(
        grown_found,
        catalogue,
        DecideFacts(
            owner_facts=[OwnerReturnFacts(owner_id=ident("A"), inputs=[])],
            household_rows=[],
            private_costs=[tax_fact],
            tariff=registry.tariff(TAX_YEAR),
            rs=registry.anlage_n(TAX_YEAR),
            rule_set=registry.rule_set_or_latest(TAX_YEAR),
            stored={taken_found.key: stored_tax},
        ),
    )
    assert (tax_card.state, tax_card.target, tax_card.state_code) == (
        "needs_update",
        "tax_input",
        "deduction.sum_changed",
    )
    assert tax_card.state_params == {"taken": "20.00", "now": "40.00"}
    assert tax_card.proposal["property_id"] == str(ident("P"))
    assert tax_card.proposal["supersedes_id"] == str(tax_fact.id)
    assert tax_card.proposal["value"]["amount"] == "40.00"


def test_manual_found_and_merge_grouped_combine_company_payments():
    """manual_found groups non-retail payees while keeping retail shops separate, and
    merge_grouped combines code, model and manual lines of the same company."""
    from datetime import UTC, date, datetime

    from hausbuch.rules.tax.deductions.flag import manual_found, merge_grouped, model_found
    from hausbuch.rules.tax.deductions.matchers import FinderLine, candidate_key
    from hausbuch.schemas.allocation import AllocationCategory as C
    from hausbuch.schemas.deductions import DeductionCandidate
    from hausbuch.schemas.enums import AccountPurpose

    catalogue = registry.deductions(TAX_YEAR)
    tx_code = FinderLine(
        allocation_id=ident("a-code"),
        transaction_id=ident("t-code"),
        account_purpose=AccountPurpose.PRIVATE,
        owner_ids=[ident("A")],
        booking_date=date(TAX_YEAR, 1, 5),
        amount=Decimal("-20.00"),
        category=C.HH_SOFTWARE,
        payee="DevCloud AG",
    )
    tx_model = FinderLine(
        allocation_id=ident("a-model"),
        transaction_id=ident("t-model"),
        account_purpose=AccountPurpose.PRIVATE,
        owner_ids=[ident("A")],
        booking_date=date(TAX_YEAR, 2, 5),
        amount=Decimal("-20.00"),
        category=C.HH_OTHER,
        payee="DevCloud AG",
    )
    tx_manual = FinderLine(
        allocation_id=ident("a-man"),
        transaction_id=ident("t-man"),
        account_purpose=AccountPurpose.PRIVATE,
        owner_ids=[ident("A")],
        booking_date=date(TAX_YEAR, 3, 5),
        amount=Decimal("-20.00"),
        category=C.HH_OTHER,
        payee="DevCloud AG",
    )
    tx_amz1 = FinderLine(
        allocation_id=ident("a-amz1"),
        transaction_id=ident("t-amz1"),
        account_purpose=AccountPurpose.PRIVATE,
        owner_ids=[ident("A")],
        booking_date=date(TAX_YEAR, 4, 1),
        amount=Decimal("-25.00"),
        category=C.HH_ONLINE_SHOPPING,
        payee="Amazon EU",
    )
    tx_amz2 = FinderLine(
        allocation_id=ident("a-amz2"),
        transaction_id=ident("t-amz2"),
        account_purpose=AccountPurpose.PRIVATE,
        owner_ids=[ident("A")],
        booking_date=date(TAX_YEAR, 4, 2),
        amount=Decimal("-35.00"),
        category=C.HH_ONLINE_SHOPPING,
        payee="Amazon EU",
    )
    stored = {
        candidate_key(
            TAX_YEAR, "work_equipment", f"tx:{tx_model.transaction_id}"
        ): DeductionCandidate(
            id=ident("s-model"),
            workspace_id=ident("ws-1"),
            candidate_key=candidate_key(
                TAX_YEAR, "work_equipment", f"tx:{tx_model.transaction_id}"
            ),
            tax_year=TAX_YEAR,
            deduction_key="work_equipment",
            transaction_id=tx_model.transaction_id,
            allocation_id=tx_model.allocation_id,
            found_by="model",
            catalogue_version=catalogue.version,
            reason={"text": "Cloud", "cited_text": "DevCloud", "confidence": "0.9"},
            status="open",
            recorded_at=datetime(TAX_YEAR, 2, 6, tzinfo=UTC),
        ),
        **{
            candidate_key(
                TAX_YEAR, "work_equipment", f"tx:{line.transaction_id}"
            ): DeductionCandidate(
                id=ident(f"s-{line.transaction_id}"),
                workspace_id=ident("ws-1"),
                candidate_key=candidate_key(
                    TAX_YEAR, "work_equipment", f"tx:{line.transaction_id}"
                ),
                tax_year=TAX_YEAR,
                deduction_key="work_equipment",
                transaction_id=line.transaction_id,
                allocation_id=line.allocation_id,
                found_by="rule",
                catalogue_version=catalogue.version,
                reason={"code": "deduction.manual"},
                status="open",
                recorded_at=datetime(TAX_YEAR, 4, 3, tzinfo=UTC),
            )
            for line in (tx_manual, tx_amz1, tx_amz2)
        },
    }
    lines = [tx_code, tx_model, tx_manual, tx_amz1, tx_amz2]
    found = find(TAX_YEAR, catalogue, lines)
    found += model_found(TAX_YEAR, catalogue, lines, found, stored, frozenset())
    found += manual_found(TAX_YEAR, catalogue, lines, found, stored, frozenset())
    merged = merge_grouped(TAX_YEAR, catalogue, lines, found)
    assert [(f.payee, f.paid, f.group_key is not None, len(f.transaction_ids)) for f in merged] == [
        ("DevCloud AG", Decimal("60.00"), True, 3),
        ("Amazon EU", Decimal("25.00"), False, 1),
        ("Amazon EU", Decimal("35.00"), False, 1),
    ]


def test_cross_category_refund_and_zero_cancelled_rule_group():
    """Finding 2:
    1. A code-matched refund nets into a model/manual debit group via merge_grouped.
    2. A rule group netted to <= 0 keeps its debits `taken` from model_found/manual_found."""
    from datetime import UTC, date, datetime

    from hausbuch.rules.tax.deductions.flag import merge_grouped, model_found
    from hausbuch.rules.tax.deductions.matchers import FinderLine, candidate_key
    from hausbuch.schemas.allocation import AllocationCategory as C
    from hausbuch.schemas.deductions import DeductionCandidate
    from hausbuch.schemas.enums import AccountPurpose

    catalogue = registry.deductions(TAX_YEAR)
    # 1. Partial cross-category refund: hh_other model debit (-20) + hh_software refund (+10) -> 10
    tx_model_debit = FinderLine(
        allocation_id=ident("a-md"),
        transaction_id=ident("t-md"),
        account_purpose=AccountPurpose.PRIVATE,
        owner_ids=[ident("A")],
        booking_date=date(TAX_YEAR, 1, 10),
        amount=Decimal("-20.00"),
        category=C.HH_OTHER,
        payee="DevCloud AG",
    )
    tx_code_refund = FinderLine(
        allocation_id=ident("a-cr"),
        transaction_id=ident("t-cr"),
        account_purpose=AccountPurpose.PRIVATE,
        owner_ids=[ident("A")],
        booking_date=date(TAX_YEAR, 1, 20),
        amount=Decimal("10.00"),
        category=C.HH_SOFTWARE,
        payee="DevCloud AG",
    )
    stored = {
        candidate_key(
            TAX_YEAR, "work_equipment", f"tx:{tx_model_debit.transaction_id}"
        ): DeductionCandidate(
            id=ident("s-md"),
            workspace_id=ident("ws-1"),
            candidate_key=candidate_key(
                TAX_YEAR, "work_equipment", f"tx:{tx_model_debit.transaction_id}"
            ),
            tax_year=TAX_YEAR,
            deduction_key="work_equipment",
            transaction_id=tx_model_debit.transaction_id,
            allocation_id=tx_model_debit.allocation_id,
            found_by="model",
            catalogue_version=catalogue.version,
            reason={"text": "Cloud", "cited_text": "DevCloud", "confidence": "0.9"},
            status="open",
            recorded_at=datetime(TAX_YEAR, 1, 11, tzinfo=UTC),
        )
    }
    lines = [tx_model_debit, tx_code_refund]
    found = find(TAX_YEAR, catalogue, lines, include_zero=True)
    found += model_found(TAX_YEAR, catalogue, lines, found, stored, frozenset())
    merged = merge_grouped(TAX_YEAR, catalogue, lines, found)
    assert len(merged) == 1
    assert (merged[0].paid, merged[0].found_by, (merged[0].value or {})["gross"]) == (
        Decimal("10.00"),
        "model",
        "10.00",
    )

    # Full refund (+20) drops the group altogether
    lines_full = [
        tx_model_debit,
        tx_code_refund.model_copy(update={"amount": Decimal("20.00")}),
    ]
    found_full = find(TAX_YEAR, catalogue, lines_full, include_zero=True)
    found_full += model_found(TAX_YEAR, catalogue, lines_full, found_full, stored, frozenset())
    assert merge_grouped(TAX_YEAR, catalogue, lines_full, found_full) == []

    # 2. Zero-cancelled rule group keeps debits `taken` so stale model row never resurfaces
    tx_zero_debit = FinderLine(
        allocation_id=ident("a-zd"),
        transaction_id=ident("t-zd"),
        account_purpose=AccountPurpose.PRIVATE,
        owner_ids=[ident("A")],
        booking_date=date(TAX_YEAR, 2, 10),
        amount=Decimal("-20.00"),
        category=C.HH_SOFTWARE,
        payee="SaaS Zero GmbH",
    )
    tx_zero_refund = FinderLine(
        allocation_id=ident("a-zr"),
        transaction_id=ident("t-zr"),
        account_purpose=AccountPurpose.PRIVATE,
        owner_ids=[ident("A")],
        booking_date=date(TAX_YEAR, 2, 12),
        amount=Decimal("20.00"),
        category=C.HH_SOFTWARE,
        payee="SaaS Zero GmbH",
    )
    stored_zero = {
        candidate_key(
            TAX_YEAR, "work_equipment", f"tx:{tx_zero_debit.transaction_id}"
        ): DeductionCandidate(
            id=ident("s-zd"),
            workspace_id=ident("ws-1"),
            candidate_key=candidate_key(
                TAX_YEAR, "work_equipment", f"tx:{tx_zero_debit.transaction_id}"
            ),
            tax_year=TAX_YEAR,
            deduction_key="work_equipment",
            transaction_id=tx_zero_debit.transaction_id,
            allocation_id=tx_zero_debit.allocation_id,
            found_by="model",
            catalogue_version=catalogue.version,
            reason={"text": "SaaS", "cited_text": "SaaS Zero", "confidence": "0.9"},
            status="open",
            recorded_at=datetime(TAX_YEAR, 2, 11, tzinfo=UTC),
        )
    }
    zero_lines = [tx_zero_debit, tx_zero_refund]
    assert find(TAX_YEAR, catalogue, zero_lines) == []
    zero_found = find(TAX_YEAR, catalogue, zero_lines, include_zero=True)
    zero_found += model_found(TAX_YEAR, catalogue, zero_lines, zero_found, stored_zero, frozenset())
    assert merge_grouped(TAX_YEAR, catalogue, zero_lines, zero_found) == []


def test_company_grouping_merges_card_codes_addresses_and_domain_variants() -> None:
    """Avarda credit-card 8-char codes, billing address switches, and domain suffixes
    (Anthropic US vs Ireland vs API, Helius vs Helius.dev) all group into one company card."""
    from datetime import date

    from hausbuch.rules.tax.deductions.matchers import FinderLine
    from hausbuch.schemas.allocation import AllocationCategory as C
    from hausbuch.schemas.enums import AccountPurpose

    catalogue = registry.deductions(TAX_YEAR)
    owner = ident("A")
    claude_us = FinderLine(
        allocation_id=ident("a-cl-1"),
        transaction_id=ident("t-cl-1"),
        account_purpose=AccountPurpose.PRIVATE,
        account_kind="credit_card",
        owner_ids=[owner],
        booking_date=date(TAX_YEAR, 7, 9),
        amount=Decimal("-21.42"),
        category=C.HH_SOFTWARE,
        payee="G0A3LMSE ANTHROPIC* CLAUDE SUB 548 Market Street PMB 90375",
        purpose="G0A3LMSE ANTHROPIC* CLAUDE SUB 548 Market Street PMB 90375",
    )
    claude_api = FinderLine(
        allocation_id=ident("a-cl-2"),
        transaction_id=ident("t-cl-2"),
        account_purpose=AccountPurpose.PRIVATE,
        account_kind="credit_card",
        owner_ids=[owner],
        booking_date=date(TAX_YEAR, 7, 9),
        amount=Decimal("-5.22"),
        category=C.HH_SOFTWARE,
        payee="G0A3LMSE ANTHROPIC 548 Market Street PMB 90375",
        purpose="G0A3LMSE ANTHROPIC 548 Market Street PMB 90375 (5.95 USD, Kurs 0.87731)",
    )
    claude_ie = FinderLine(
        allocation_id=ident("a-cl-3"),
        transaction_id=ident("t-cl-3"),
        account_purpose=AccountPurpose.PRIVATE,
        account_kind="credit_card",
        owner_ids=[owner],
        booking_date=date(TAX_YEAR, 11, 16),
        amount=Decimal("-121.33"),
        category=C.HH_SOFTWARE,
        payee="BDXBFXTP ANTHROPIC* CLAUDE SUB 6th Floor, South Bank House Barrow Street",
        purpose="BDXBFXTP ANTHROPIC* CLAUDE SUB 6th Floor, South Bank House Barrow Street",
    )
    helius_1 = FinderLine(
        allocation_id=ident("a-he-1"),
        transaction_id=ident("t-he-1"),
        account_purpose=AccountPurpose.PRIVATE,
        account_kind="credit_card",
        owner_ids=[owner],
        booking_date=date(TAX_YEAR, 7, 17),
        amount=Decimal("-44.54"),
        category=C.HH_CLOUD,
        payee="GSAWMNGF HELIUS 2093 Philadelphia Pike Unit 7808",
        purpose="GSAWMNGF HELIUS 2093 Philadelphia Pike Unit 7808",
    )
    helius_2 = FinderLine(
        allocation_id=ident("a-he-2"),
        transaction_id=ident("t-he-2"),
        account_purpose=AccountPurpose.PRIVATE,
        account_kind="credit_card",
        owner_ids=[owner],
        booking_date=date(TAX_YEAR, 10, 19),
        amount=Decimal("-45.34"),
        category=C.HH_CLOUD,
        payee="GSAWMNGF HELIUS.DEV 2093 Philadelphia Pike Unit 7808",
        purpose="GSAWMNGF HELIUS.DEV 2093 Philadelphia Pike Unit 7808",
    )
    # Refund carrying variant spelling nets into the same company group
    helius_refund = FinderLine(
        allocation_id=ident("a-he-3"),
        transaction_id=ident("t-he-3"),
        account_purpose=AccountPurpose.PRIVATE,
        account_kind="credit_card",
        owner_ids=[owner],
        booking_date=date(TAX_YEAR, 10, 21),
        amount=Decimal("5.00"),
        category=C.HH_CLOUD,
        payee="GSAWMNGF HELIUS 2093 Philadelphia Pike Unit 7808",
        purpose="GSAWMNGF HELIUS 2093 Philadelphia Pike Unit 7808",
    )

    found = find(
        TAX_YEAR,
        catalogue,
        [claude_us, claude_api, claude_ie, helius_1, helius_2, helius_refund],
    )
    assert len(found) == 2
    by_paid = {f.paid: f for f in found}
    assert Decimal("147.97") in by_paid
    assert Decimal("84.88") in by_paid
    assert len(by_paid[Decimal("147.97")].transaction_ids) == 3
    assert by_paid[Decimal("147.97")].group_key == f"payee:ANTHROPIC CLAUDE SUB:{owner}"
    assert len(by_paid[Decimal("84.88")].transaction_ids) == 3

    # Even without the US Claude Sub line, IE code-led + API plain still group into one.
    found_two = find(TAX_YEAR, catalogue, [claude_api, claude_ie])
    assert len(found_two) == 1
    assert found_two[0].paid == Decimal("126.55")

    # Two different all-alpha 8-char card codes on the same brand also group together.
    claude_ie_2 = claude_ie.model_copy(
        update={
            "allocation_id": ident("a-cl-4"),
            "transaction_id": ident("t-cl-4"),
            "payee": "QWRTYUIK ANTHROPIC* CLAUDE SUB 548 Market Street PMB 90375",
            "purpose": "QWRTYUIK ANTHROPIC* CLAUDE SUB 548 Market Street PMB 90375",
            "amount": Decimal("-50.00"),
        }
    )
    found_two_codes = find(TAX_YEAR, catalogue, [claude_ie, claude_ie_2])
    assert len(found_two_codes) == 1
    assert found_two_codes[0].paid == Decimal("171.33")


def test_company_grouping_does_not_collide_unrelated_eight_letter_companies() -> None:
    """Unrelated companies, distinct insurance contracts, and WEAK single-first-word matches
    never merge, and a never_code (e.g. groceries) line never bridges two deductible payees."""
    from datetime import date

    from hausbuch.rules.tax.deductions.matchers import FinderLine
    from hausbuch.schemas.allocation import AllocationCategory as C
    from hausbuch.schemas.enums import AccountPurpose

    catalogue = registry.deductions(TAX_YEAR)
    owner = ident("A")

    def _ln(
        tag: str,
        payee: str,
        *,
        cat: C = C.HH_SOFTWARE,
        kind: str = "credit_card",
        amount: str = "-30.00",
    ) -> FinderLine:
        return FinderLine(
            allocation_id=ident(f"a-nc-{tag}"),
            transaction_id=ident(f"t-nc-{tag}"),
            account_purpose=AccountPurpose.PRIVATE,
            account_kind=kind,
            owner_ids=[owner],
            booking_date=date(TAX_YEAR, 3, 1),
            amount=Decimal(amount),
            category=cat,
            payee=payee,
            purpose=payee,
        )

    separate_pairs = [
        (_ln("1a", "VODAFONE DEUTSCHLAND GMBH"), _ln("1b", "TELEKOMM DEUTSCHLAND GMBH")),
        (_ln("2a", "VODAFONE BUSINESS GMBH"), _ln("2b", "TELEKOMM BUSINESS GMBH")),
        (_ln("3a", "VODAFONE BERLIN GMBH"), _ln("3b", "TELEKOMM BERLIN GMBH")),
        (
            _ln("4a", "BERLINER VOLKSBANK", kind="bank_current"),
            _ln("4b", "VOLKSBANK MUENCHEN", kind="bank_current"),
        ),
        (
            _ln("5a", "VODAFONE CLOUD GMBH", cat=C.HH_CLOUD, kind="bank_current"),
            _ln("5b", "CLOUD HOSTING", cat=C.HH_CLOUD, kind="bank_current"),
        ),
        (
            _ln("6a", "ALLIANZ HAFTPFLICHT", cat=C.HH_INS_LIABILITY_CONTENTS, kind="bank_current"),
            _ln("6b", "ALLIANZ LEBENSVERSICHERUNG", cat=C.HH_INS_LIFE, kind="bank_current"),
        ),
        (_ln("7a", "DIGITAL OCEAN", cat=C.HH_CLOUD), _ln("7b", "DIGITAL TRAINING")),
        (
            _ln("8a", "Amazon EU", kind="bank_current"),
            _ln("8b", "Amazon Business", kind="bank_current"),
        ),
        (
            _ln("9a", "VODAFONE DEUTSCHLAND 40213 Duesseldorf"),
            _ln("9b", "TELEKOMM DEUTSCHLAND 53113 Bonn"),
        ),
        (
            _ln("10a", "BERLINER APOTHEKE 10117 Berlin"),
            _ln("10b", "DRESDNER APOTHEKE 01067 Dresden"),
        ),
    ]
    for first_ln, second_ln in separate_pairs:
        found = find(TAX_YEAR, catalogue, [first_ln, second_ln])
        assert len(found) == 2, f"unexpectedly merged {first_ln.payee!r} and {second_ln.payee!r}"

    # A never_code line (hh_groceries) must not act as a transitive bridge.
    bridge = _ln("br", "ANTHROPIC", cat=C.HH_GROCERIES, kind="bank_current", amount="-15.00")
    a = _ln("ba", "ANTHROPIC CLAUDE", cat=C.HH_SOFTWARE, kind="bank_current")
    b = _ln("bb", "ANTHROPIC API", cat=C.HH_SOFTWARE, kind="bank_current")
    assert len(find(TAX_YEAR, catalogue, [a, b, bridge])) == 2


def test_company_grouping_stored_decision_priority_and_no_double_count() -> None:
    """Finding 1:
    - A live confirmed variant beats a dismissed default spelling so no tax fact is orphaned.
    - Two variants that are BOTH already confirmed stay separate so neither fact is orphaned
      or double-counted via needs_update."""
    from datetime import UTC, date, datetime

    from hausbuch.rules.tax.deductions.matchers import FinderLine, candidate_key
    from hausbuch.schemas.allocation import AllocationCategory as C
    from hausbuch.schemas.deductions import DeductionCandidate
    from hausbuch.schemas.enums import AccountPurpose

    catalogue = registry.deductions(TAX_YEAR)
    owner = ident("A")
    helius_short = FinderLine(
        allocation_id=ident("a-f1-1"),
        transaction_id=ident("t-f1-1"),
        account_purpose=AccountPurpose.PRIVATE,
        account_kind="credit_card",
        owner_ids=[owner],
        booking_date=date(TAX_YEAR, 7, 17),
        amount=Decimal("-44.54"),
        category=C.HH_CLOUD,
        payee="GSAWMNGF HELIUS 2093 Philadelphia Pike Unit 7808",
        purpose="GSAWMNGF HELIUS 2093 Philadelphia Pike Unit 7808",
    )
    helius_dev = FinderLine(
        allocation_id=ident("a-f1-2"),
        transaction_id=ident("t-f1-2"),
        account_purpose=AccountPurpose.PRIVATE,
        account_kind="credit_card",
        owner_ids=[owner],
        booking_date=date(TAX_YEAR, 10, 19),
        amount=Decimal("-45.34"),
        category=C.HH_CLOUD,
        payee="GSAWMNGF HELIUS.DEV 2093 Philadelphia Pike Unit 7808",
        purpose="GSAWMNGF HELIUS.DEV 2093 Philadelphia Pike Unit 7808",
    )
    gk_short = f"payee:GSAWMNGF HELIUS PHILADELPHIA PIKE UNIT:{owner}"
    gk_dev = f"payee:GSAWMNGF HELIUS DEV PHILADELPHIA PIKE UNIT:{owner}"
    ck_short = candidate_key(TAX_YEAR, "work_equipment", gk_short)
    ck_dev = candidate_key(TAX_YEAR, "work_equipment", gk_dev)

    # 1a. Default spelling dismissed, variant spelling confirmed -> confirmed wins.
    dismissed_short = DeductionCandidate(
        id=ident("s-f1-ds"),
        workspace_id=ident("ws-1"),
        candidate_key=ck_short,
        tax_year=TAX_YEAR,
        deduction_key="work_equipment",
        group_key=gk_short,
        found_by="rule",
        catalogue_version=catalogue.version,
        reason={"code": "deduction.payee_word"},
        status="dismissed",
        dismiss_reason="private",
        recorded_at=datetime(TAX_YEAR, 11, 1, tzinfo=UTC),
    )
    confirmed_dev = DeductionCandidate(
        id=ident("s-f1-cd"),
        workspace_id=ident("ws-1"),
        candidate_key=ck_dev,
        tax_year=TAX_YEAR,
        deduction_key="work_equipment",
        group_key=gk_dev,
        found_by="rule",
        catalogue_version=catalogue.version,
        reason={"code": "deduction.payee_word"},
        status="confirmed",
        return_input_id=ident("fact-dev"),
        recorded_at=datetime(TAX_YEAR, 10, 20, tzinfo=UTC),
    )
    found_1a = find(
        TAX_YEAR,
        catalogue,
        [helius_short, helius_dev],
        live_groups=[dismissed_short, confirmed_dev],
    )
    assert len(found_1a) == 1
    assert found_1a[0].key == ck_dev
    assert found_1a[0].paid == Decimal("89.88")

    # 1b. Both variants already confirmed separately -> stay separate (zero double-counting).
    confirmed_short = DeductionCandidate(
        id=ident("s-f1-cs"),
        workspace_id=ident("ws-1"),
        candidate_key=ck_short,
        tax_year=TAX_YEAR,
        deduction_key="work_equipment",
        group_key=gk_short,
        found_by="rule",
        catalogue_version=catalogue.version,
        reason={"code": "deduction.payee_word"},
        status="confirmed",
        return_input_id=ident("fact-short"),
        recorded_at=datetime(TAX_YEAR, 8, 1, tzinfo=UTC),
    )
    found_1b = find(
        TAX_YEAR,
        catalogue,
        [helius_short, helius_dev],
        live_groups=[confirmed_short, confirmed_dev],
    )
    assert {f.key: f.paid for f in found_1b} == {
        ck_short: Decimal("44.54"),
        ck_dev: Decimal("45.34"),
    }


def test_company_grouping_preserves_live_stored_group_key_and_triggers_sum_update() -> None:
    """When a user confirmed a longer variant spelling first (HELIUS.DEV) and a shorter
    spelling (HELIUS) arrives later, the merged group keeps the stored decision's key so
    the existing confirmation stays intact and surfaces needs_update."""
    from datetime import UTC, date, datetime

    from hausbuch.rules.tax.deductions.flag import merge_grouped, model_found
    from hausbuch.rules.tax.deductions.matchers import FinderLine, candidate_key
    from hausbuch.schemas.allocation import AllocationCategory as C
    from hausbuch.schemas.deductions import DeductionCandidate
    from hausbuch.schemas.enums import AccountPurpose

    catalogue = registry.deductions(TAX_YEAR)
    owner = ident("A")
    helius_dev = FinderLine(
        allocation_id=ident("a-sd-1"),
        transaction_id=ident("t-sd-1"),
        account_purpose=AccountPurpose.PRIVATE,
        account_kind="credit_card",
        owner_ids=[owner],
        booking_date=date(TAX_YEAR, 10, 19),
        amount=Decimal("-45.34"),
        category=C.HH_CLOUD,
        payee="GSAWMNGF HELIUS.DEV 2093 Philadelphia Pike Unit 7808",
        purpose="GSAWMNGF HELIUS.DEV 2093 Philadelphia Pike Unit 7808",
    )
    helius_short = FinderLine(
        allocation_id=ident("a-sd-2"),
        transaction_id=ident("t-sd-2"),
        account_purpose=AccountPurpose.PRIVATE,
        account_kind="credit_card",
        owner_ids=[owner],
        booking_date=date(TAX_YEAR, 11, 19),
        amount=Decimal("-44.54"),
        category=C.HH_CLOUD,
        payee="GSAWMNGF HELIUS 2093 Philadelphia Pike Unit 7808",
        purpose="GSAWMNGF HELIUS 2093 Philadelphia Pike Unit 7808",
    )
    stored_group_key = f"payee:GSAWMNGF HELIUS DEV PHILADELPHIA PIKE UNIT:{owner}"
    stored_cand_key = candidate_key(TAX_YEAR, "work_equipment", stored_group_key)
    fact_id = ident("f-helius-1")
    stored_row = DeductionCandidate(
        id=ident("s-helius-1"),
        workspace_id=ident("ws-1"),
        candidate_key=stored_cand_key,
        tax_year=TAX_YEAR,
        deduction_key="work_equipment",
        group_key=stored_group_key,
        found_by="rule",
        catalogue_version=catalogue.version,
        reason={"code": "deduction.payee_word"},
        status="confirmed",
        return_input_id=fact_id,
        recorded_at=datetime(TAX_YEAR, 10, 20, tzinfo=UTC),
    )

    found = find(TAX_YEAR, catalogue, [helius_dev, helius_short], live_groups=[stored_row])
    assert len(found) == 1
    assert found[0].key == stored_cand_key
    assert found[0].group_key == stored_group_key
    assert found[0].paid == Decimal("89.88")

    # Cross-source merge: a model-flagged variant spelling also merges into the same group.
    helius_model = FinderLine(
        allocation_id=ident("a-sd-3"),
        transaction_id=ident("t-sd-3"),
        account_purpose=AccountPurpose.PRIVATE,
        account_kind="credit_card",
        owner_ids=[owner],
        booking_date=date(TAX_YEAR, 12, 1),
        amount=Decimal("-20.00"),
        category=C.HH_OTHER,
        payee="GSAWMNGF HELIUS 2093 Philadelphia Pike Unit 7808",
        purpose="GSAWMNGF HELIUS 2093 Philadelphia Pike Unit 7808",
    )
    model_row = DeductionCandidate(
        id=ident("s-helius-m"),
        workspace_id=ident("ws-1"),
        candidate_key=candidate_key(
            TAX_YEAR, "work_equipment", f"tx:{helius_model.transaction_id}"
        ),
        tax_year=TAX_YEAR,
        deduction_key="work_equipment",
        transaction_id=helius_model.transaction_id,
        allocation_id=helius_model.allocation_id,
        found_by="model",
        catalogue_version=catalogue.version,
        reason={"text": "Cloud RPC", "cited_text": "HELIUS", "confidence": "0.9"},
        status="open",
        recorded_at=datetime(TAX_YEAR, 12, 2, tzinfo=UTC),
    )
    all_lines = [helius_dev, helius_short, helius_model]
    stored_map = {stored_cand_key: stored_row, model_row.candidate_key: model_row}
    all_found = find(TAX_YEAR, catalogue, all_lines, live_groups=[stored_row])
    all_found += model_found(
        TAX_YEAR,
        catalogue,
        all_lines,
        all_found,
        stored_map,
        frozenset(),
        live_groups=[stored_row],
    )
    merged = merge_grouped(TAX_YEAR, catalogue, all_lines, all_found)
    assert len(merged) == 1
    assert merged[0].key == stored_cand_key
    assert merged[0].paid == Decimal("109.88")


def test_abbreviated_and_non_shared_iban_payee_grouping() -> None:
    """Abbreviated payee words (e.g. 'Volkswagen Autovers. AG' vs 'VOLKSWAGEN AUTOVERSICHERUNG
    AG') merge with or without a shared IBAN, while distinct policies/products stay separate
    even when they share the same IBAN."""
    from datetime import date

    from hausbuch.rules.tax.deductions.matchers import FinderLine
    from hausbuch.schemas.allocation import AllocationCategory as C
    from hausbuch.schemas.enums import AccountPurpose

    catalogue = registry.deductions(TAX_YEAR)
    owner = ident("A")
    iban_vw = "a" * 64
    iban_allianz = "b" * 64

    def _ln(
        tag: str,
        month: int,
        payee: str,
        *,
        cat: C = C.HH_INS_CAR,
        amount: str = "-50.00",
        iban_key: str | None = None,
    ) -> FinderLine:
        return FinderLine(
            allocation_id=ident(f"a-ab-{tag}"),
            transaction_id=ident(f"t-ab-{tag}"),
            account_purpose=AccountPurpose.PRIVATE,
            account_kind="bank_current",
            owner_ids=[owner],
            booking_date=date(TAX_YEAR, month, 1),
            amount=Decimal(amount),
            category=cat,
            payee=payee,
            purpose=payee,
            iban_key=iban_key,
        )

    vw_with_iban = [
        _ln(f"vw-i-{m}", m, "Volkswagen Autovers. AG", iban_key=iban_vw) for m in range(1, 7)
    ] + [
        _ln(f"vw-i-{m}", m, "VOLKSWAGEN AUTOVERSICHERUNG AG", iban_key=iban_vw)
        for m in range(7, 13)
    ]
    found_with_iban = find(TAX_YEAR, catalogue, vw_with_iban)
    assert len(found_with_iban) == 1
    assert len(found_with_iban[0].transaction_ids) == 12
    assert found_with_iban[0].paid == Decimal("600.00")

    vw_no_iban = [
        _ln(f"vw-n-{m}", m, "Volkswagen Autovers. AG", iban_key=None) for m in range(1, 7)
    ] + [_ln(f"vw-n-{m}", m, "VOLKSWAGEN AUTOVERSICHERUNG AG", iban_key=None) for m in range(7, 13)]
    found_no_iban = find(TAX_YEAR, catalogue, vw_no_iban)
    assert len(found_no_iban) == 1
    assert len(found_no_iban[0].transaction_ids) == 12
    assert found_no_iban[0].paid == Decimal("600.00")

    # Distinct sub-products stay separate even on the same IBAN.
    allianz_distinct = [
        _ln(
            "al-1",
            1,
            "ALLIANZ HAFTPFLICHT",
            cat=C.HH_INS_LIABILITY_CONTENTS,
            iban_key=iban_allianz,
        ),
        _ln("al-2", 2, "ALLIANZ LEBENSVERSICHERUNG", cat=C.HH_INS_LIFE, iban_key=iban_allianz),
    ]
    assert len(find(TAX_YEAR, catalogue, allianz_distinct)) == 2

    # Unrelated second words sharing a brand prefix stay separate without IBAN.
    adler_distinct = [
        _ln("ad-1", 1, "ADLER MODEMARKT", cat=C.HH_SOFTWARE, iban_key=None),
        _ln("ad-2", 2, "ADLER APOTHEKE", cat=C.HH_SOFTWARE, iban_key=None),
    ]
    assert len(find(TAX_YEAR, catalogue, adler_distinct)) == 2

    # Same-IBAN spelling variant with 3-letter prefix (VERS. / VERSICHERUNG) merges, while
    # a distinct product on the same IBAN stays separate.
    allianz_abbrev = [
        _ln("av-1", 1, "ALLIANZ VERS. AG", cat=C.HH_INS_LIABILITY_CONTENTS, iban_key=iban_allianz),
        _ln(
            "av-2",
            2,
            "ALLIANZ VERSICHERUNG AG",
            cat=C.HH_INS_LIABILITY_CONTENTS,
            iban_key=iban_allianz,
        ),
        _ln(
            "av-3", 3, "ALLIANZ HAFTPFLICHT", cat=C.HH_INS_LIABILITY_CONTENTS, iban_key=iban_allianz
        ),
    ]
    found_allianz = find(TAX_YEAR, catalogue, allianz_abbrev)
    assert sorted(f.paid for f in found_allianz) == [Decimal("50.00"), Decimal("100.00")]

    # Excluded-category lines still mark a clearing IBAN as shared (matching find()).
    rewe_shared = [
        _ln("rw-1", 1, "REWE MARKT GMBH", cat=C.HH_GROCERIES, iban_key=iban_allianz),
        _ln(
            "rw-2", 2, "ALLIANZ HAFTPFLICHT", cat=C.HH_INS_LIABILITY_CONTENTS, iban_key=iban_allianz
        ),
        _ln("rw-3", 3, "ALLIANZ AG", cat=C.HH_INS_LIABILITY_CONTENTS, iban_key=iban_allianz),
    ]
    assert len(find(TAX_YEAR, catalogue, rewe_shared)) == 2

    # Single-word names never merge with multi-word policies on the same IBAN.
    allianz_ag = [
        _ln("ag-1", 1, "ALLIANZ AG", cat=C.HH_INS_LIABILITY_CONTENTS, iban_key=iban_allianz),
        _ln(
            "ag-2", 2, "ALLIANZ HAFTPFLICHT", cat=C.HH_INS_LIABILITY_CONTENTS, iban_key=iban_allianz
        ),
        _ln("ag-3", 3, "ALLIANZ LEBENSVERSICHERUNG", cat=C.HH_INS_LIFE, iban_key=iban_allianz),
    ]
    assert len(find(TAX_YEAR, catalogue, allianz_ag)) == 3
    assert len(find(TAX_YEAR, catalogue, [allianz_ag[0], allianz_ag[2]])) == 2

    # Two-IBAN hub bridging through a single-word payee is blocked.
    iban_second = "c" * 64
    two_iban_hub = [
        _ln(
            "ti-1", 1, "ALLIANZ HAFTPFLICHT", cat=C.HH_INS_LIABILITY_CONTENTS, iban_key=iban_allianz
        ),
        _ln("ti-2", 2, "ALLIANZ AG", cat=C.HH_INS_LIABILITY_CONTENTS, iban_key=iban_allianz),
        _ln("ti-3", 3, "ALLIANZ AG", cat=C.HH_INS_LIABILITY_CONTENTS, iban_key=iban_second),
        _ln("ti-4", 4, "ALLIANZ LEBENSVERSICHERUNG", cat=C.HH_INS_LIFE, iban_key=iban_second),
    ]
    assert len(find(TAX_YEAR, catalogue, two_iban_hub)) == 3

    # Same-IBAN hub attempts (subset words, 3-char prefixes, mixed core lengths) never bridge.
    hub_subset = [
        _ln(
            "hs-1",
            1,
            "ALLIANZ DEUTSCHLAND AG",
            cat=C.HH_INS_LIABILITY_CONTENTS,
            iban_key=iban_allianz,
        ),
        _ln(
            "hs-2",
            2,
            "ALLIANZ HAFTPFLICHT DEUTSCHLAND",
            cat=C.HH_INS_LIABILITY_CONTENTS,
            iban_key=iban_allianz,
        ),
        _ln(
            "hs-3",
            3,
            "ALLIANZ LEBENSVERSICHERUNG DEUTSCHLAND",
            cat=C.HH_INS_LIFE,
            iban_key=iban_allianz,
        ),
    ]
    assert len(find(TAX_YEAR, catalogue, hub_subset)) == 3

    hub_short_prefix = [
        _ln("hp-1", 1, "ALLIANZ VER", cat=C.HH_INS_LIABILITY_CONTENTS, iban_key=iban_allianz),
        _ln(
            "hp-2",
            2,
            "ALLIANZ VERSICHERUNG",
            cat=C.HH_INS_LIABILITY_CONTENTS,
            iban_key=iban_allianz,
        ),
        _ln("hp-3", 3, "ALLIANZ VERMOEGEN", cat=C.HH_INS_LIFE, iban_key=iban_allianz),
    ]
    assert len(find(TAX_YEAR, catalogue, hub_short_prefix)) == 3

    hub_gothaer = [
        _ln(
            "hg-1", 1, "GOTHAER ALLGEMEINE", cat=C.HH_INS_LIABILITY_CONTENTS, iban_key=iban_allianz
        ),
        _ln(
            "hg-2",
            2,
            "GOTHAER ALLGEMEINE VERSICHERUNG",
            cat=C.HH_INS_LIABILITY_CONTENTS,
            iban_key=iban_allianz,
        ),
        _ln("hg-3", 3, "GOTHAER VERSICHERUNG", cat=C.HH_INS_LIFE, iban_key=iban_allianz),
    ]
    found_gothaer = find(TAX_YEAR, catalogue, hub_gothaer)
    assert len(found_gothaer) >= 2
    assert not any(len(f.transaction_ids) == 3 for f in found_gothaer)

    # No-IBAN complete-linkage guards stop abbreviated hubs from bridging incompatible policies.
    hub_privat = [
        _ln("np-1", 1, "ALLIANZ PRIVAT", cat=C.HH_INS_LIABILITY_CONTENTS),
        _ln("np-2", 2, "ALLIANZ PRIVATHAFTPFLICHT", cat=C.HH_INS_LIABILITY_CONTENTS),
        _ln("np-3", 3, "ALLIANZ PRIVATRENTE", cat=C.HH_INS_LIFE),
    ]
    found_privat = find(TAX_YEAR, catalogue, hub_privat)
    assert len(found_privat) >= 2
    assert not any(len(f.transaction_ids) == 3 for f in found_privat)

    hub_vers = [
        _ln("nv-1", 1, "ALLIANZ VERS. AG", cat=C.HH_INS_LIABILITY_CONTENTS),
        _ln("nv-2", 2, "ALLIANZ VERSICHERUNG AG", cat=C.HH_INS_LIABILITY_CONTENTS),
        _ln("nv-3", 3, "ALLIANZ VERSORGUNG AG", cat=C.HH_INS_LIFE),
    ]
    found_vers = find(TAX_YEAR, catalogue, hub_vers)
    assert len(found_vers) >= 2
    assert not any(len(f.transaction_ids) == 3 for f in found_vers)

    hub_vw = [
        _ln("vw-h1", 1, "VOLKSWAGEN AUTO", cat=C.HH_INS_CAR),
        _ln("vw-h2", 2, "VOLKSWAGEN AUTOVERS.", cat=C.HH_INS_CAR),
        _ln("vw-h3", 3, "VOLKSWAGEN AUTOVERSICHERUNG", cat=C.HH_INS_CAR),
        _ln("vw-h4", 4, "VOLKSWAGEN AUTOBANK", cat=C.HH_INS_CAR),
    ]
    found_vw_hub = find(TAX_YEAR, catalogue, hub_vw)
    assert len(found_vw_hub) >= 2
    assert not any(len(f.transaction_ids) == 4 for f in found_vw_hub)
    assert not any(
        ident("t-ab-vw-h3") in f.transaction_ids and ident("t-ab-vw-h4") in f.transaction_ids
        for f in found_vw_hub
    )

    # Positive standalone pair still merges without IBAN.
    assert len(find(TAX_YEAR, catalogue, hub_vers[:2])) == 1


def test_other_insurance_cap_status_and_salary_hint() -> None:
    """other_insurance surfaces deduction.cap_full (proven) or deduction.cap_likely_full
    (source == 'none' with salary >= 25.000 €) in needs_input, maybe_covered, and ready states,
    respects vorsorge_override, and handles joint accounts across all owners."""
    from datetime import date

    from hausbuch.rules.tax.deductions.decide import EMPLOYEE_SALARY_CAP_LIKELY_NET
    from hausbuch.schemas.deductions import Found
    from hausbuch.schemas.employment import ReturnInputFact
    from hausbuch.schemas.enums import ReturnInputKind

    catalogue = registry.deductions(TAX_YEAR)
    tariff = registry.tariff(TAX_YEAR)
    rs = registry.anlage_n(TAX_YEAR)
    owner_a, owner_b = ident("A"), ident("B")

    def _found(tag: str, owner_id, *, ins_type: str | None = None) -> Found:
        item: dict = {"amount": "400.00", "candidate_id": str(ident(f"cand-{tag}"))}
        if ins_type is not None:
            item["insurance_type"] = ins_type
        return Found(
            key=ident(f"cand-{tag}"),
            deduction_key="other_insurance",
            tax_year=TAX_YEAR,
            group_key=f"payee:TEST INS:{owner_id or 'joint'}",
            owner_id=owner_id,
            payee="Test Vers. AG",
            paid=Decimal("400.00"),
            first_date=date(TAX_YEAR, 1, 10),
            reason={"code": "deduction.code", "params": {"category": "hh_ins_car"}},
            value={"amount": "400.00", "items": [item]},
        )

    def _owner_facts(oid, *, expected: str | None = None, inputs=()) -> OwnerReturnFacts:
        return OwnerReturnFacts(
            owner_id=oid,
            inputs=list(inputs),
            expected_gross_pay=None
            if expected is None
            else IncomeInputFact(
                id=ident(f"pay-{oid}"),
                owner_id=oid,
                kind=IncomeInputKind.EXPECTED_GROSS_PAY,
                tax_year=TAX_YEAR,
                value={"amount": expected},
            ),
        )

    def _override(oid, basis: str) -> ReturnInputFact:
        return ReturnInputFact(
            id=ident(f"ov-{oid}"),
            owner_id=oid,
            kind=ReturnInputKind.VORSORGE_OVERRIDE,
            tax_year=TAX_YEAR,
            value={"pension": "0.00", "health_care_basis": basis, "other": "0.00"},
        )

    def _typed_ins(oid) -> ReturnInputFact:
        return ReturnInputFact(
            id=ident(f"ins-{oid}"),
            owner_id=oid,
            kind=ReturnInputKind.OTHER_INSURANCE,
            tax_year=TAX_YEAR,
            value={"amount": "250.00"},
        )

    # Proven cap_full via expected_gross_pay: needs_input and maybe_covered both warn with 0 €.
    proven_facts = DecideFacts(
        owner_facts=[_owner_facts(owner_a, expected="60000.00")],
        household_rows=[],
        private_costs=[],
        tariff=tariff,
        rs=rs,
    )
    card_ni = decide(_found("p-ni", owner_a), catalogue, proven_facts)
    assert card_ni.state == "needs_input"
    assert card_ni.effect_code == "deduction.cap_full"
    assert card_ni.effect == Decimal("0.00")
    assert card_ni.room_left is not None and card_ni.room_left.left == Decimal("0.00")

    proven_mc_facts = DecideFacts(
        owner_facts=[_owner_facts(owner_a, expected="60000.00", inputs=[_typed_ins(owner_a)])],
        household_rows=[],
        private_costs=[],
        tariff=tariff,
        rs=rs,
    )
    card_mc = decide(_found("p-mc", owner_a), catalogue, proven_mc_facts)
    assert card_mc.state == "maybe_covered"
    assert card_mc.effect_code == "deduction.cap_full"
    assert card_mc.effect == Decimal("0.00")
    assert card_mc.room_left is not None and card_mc.room_left.left == Decimal("0.00")

    # Joint account: all proven -> cap_full; one has room -> None; proven + likely -> likely full.
    joint_all_proven = DecideFacts(
        owner_facts=[
            _owner_facts(owner_a, expected="60000.00"),
            _owner_facts(owner_b, expected="55000.00"),
        ],
        household_rows=[],
        private_costs=[],
        tariff=tariff,
        rs=rs,
    )
    card_jp = decide(_found("jp", None), catalogue, joint_all_proven)
    assert card_jp.effect_code == "deduction.cap_full"
    assert card_jp.effect == Decimal("0.00")
    assert card_jp.room_left is not None and card_jp.room_left.left == Decimal("0.00")

    joint_one_room = DecideFacts(
        owner_facts=[
            _owner_facts(owner_a, expected="60000.00"),
            _owner_facts(owner_b, inputs=[_override(owner_b, "500.00")]),
        ],
        household_rows=[],
        private_costs=[],
        tariff=tariff,
        rs=rs,
    )
    card_jr = decide(_found("jr", None), catalogue, joint_one_room)
    assert card_jr.effect_code is None
    assert card_jr.effect is None
    assert card_jr.room_left is None

    joint_mixed = DecideFacts(
        owner_facts=[
            _owner_facts(owner_a, expected="60000.00"),
            _owner_facts(owner_b),
        ],
        household_rows=[],
        private_costs=[],
        tariff=tariff,
        rs=rs,
        salary_by_owner={owner_b: EMPLOYEE_SALARY_CAP_LIKELY_NET},
    )
    card_jm = decide(_found("jm", None), catalogue, joint_mixed)
    assert card_jm.effect_code == "deduction.cap_likely_full"
    assert card_jm.effect is None
    assert card_jm.room_left is None

    # Likely full from salary when source == "none": needs_input, maybe_covered, and ready.
    likely_facts = DecideFacts(
        owner_facts=[_owner_facts(owner_a)],
        household_rows=[],
        private_costs=[],
        tariff=tariff,
        rs=rs,
        salary_by_owner={owner_a: Decimal("25000.00")},
    )
    for tag, ins_type, state in (("l-ni", None, "needs_input"), ("l-rd", "car_liability", "ready")):
        card = decide(_found(tag, owner_a, ins_type=ins_type), catalogue, likely_facts)
        assert card.state == state
        assert card.effect_code == "deduction.cap_likely_full"
        assert card.effect is None
        assert card.room_left is None

    # Below salary threshold: no cap warning.
    low_salary_facts = DecideFacts(
        owner_facts=[_owner_facts(owner_a)],
        household_rows=[],
        private_costs=[],
        tariff=tariff,
        rs=rs,
        salary_by_owner={owner_a: Decimal("24999.99")},
    )
    assert decide(_found("low", owner_a), catalogue, low_salary_facts).effect_code is None

    # vorsorge_override with room suppresses salary-based likely-full warning.
    override_facts = DecideFacts(
        owner_facts=[_owner_facts(owner_a, inputs=[_override(owner_a, "500.00")])],
        household_rows=[],
        private_costs=[],
        tariff=tariff,
        rs=rs,
        salary_by_owner={owner_a: Decimal("50000.00")},
    )
    assert decide(_found("ov", owner_a), catalogue, override_facts).effect_code is None

    # needs_update cards for other_insurance also surface cap_full and cap_likely_full.
    from datetime import UTC, datetime

    from hausbuch.schemas.deductions import DeductionCandidate

    def _confirmed_ins(
        tag: str, oid, taken_amount: str
    ) -> tuple[Found, ReturnInputFact, DeductionCandidate]:
        cand = _found(tag, oid, ins_type="car_liability")
        row_id = ident(f"ins-row-{tag}")
        row = ReturnInputFact(
            id=row_id,
            owner_id=oid,
            kind=ReturnInputKind.OTHER_INSURANCE,
            tax_year=TAX_YEAR,
            value={
                "amount": taken_amount,
                "items": [
                    {
                        "amount": taken_amount,
                        "candidate_id": str(cand.key),
                        "insurance_type": "car_liability",
                    }
                ],
            },
        )
        stored = DeductionCandidate(
            id=ident(f"stored-{tag}"),
            workspace_id=ident("ws-1"),
            candidate_key=cand.key,
            tax_year=TAX_YEAR,
            deduction_key="other_insurance",
            group_key=cand.group_key,
            found_by="rule",
            catalogue_version=catalogue.version,
            reason={"code": "deduction.code", "params": {"category": "hh_ins_car"}},
            status="confirmed",
            return_input_id=row_id,
            recorded_at=datetime(TAX_YEAR, 6, 1, tzinfo=UTC),
        )
        return cand, row, stored

    nu_full_cand, nu_full_row, nu_full_stored = _confirmed_ins("nu-full", owner_a, "200.00")
    nu_full_facts = DecideFacts(
        owner_facts=[_owner_facts(owner_a, expected="60000.00", inputs=[nu_full_row])],
        household_rows=[],
        private_costs=[],
        tariff=tariff,
        rs=rs,
        stored={nu_full_cand.key: nu_full_stored},
    )
    nu_full_card = decide(nu_full_cand, catalogue, nu_full_facts)
    assert nu_full_card.state == "needs_update"
    assert nu_full_card.effect_code == "deduction.cap_full"
    assert nu_full_card.effect == Decimal("0.00")
    assert nu_full_card.room_left is not None and nu_full_card.room_left.left == Decimal("0.00")

    nu_likely_cand, nu_likely_row, nu_likely_stored = _confirmed_ins("nu-likely", owner_a, "200.00")
    nu_likely_facts = DecideFacts(
        owner_facts=[_owner_facts(owner_a, inputs=[nu_likely_row])],
        household_rows=[],
        private_costs=[],
        tariff=tariff,
        rs=rs,
        stored={nu_likely_cand.key: nu_likely_stored},
        salary_by_owner={owner_a: Decimal("25000.00")},
    )
    nu_likely_card = decide(nu_likely_cand, catalogue, nu_likely_facts)
    assert nu_likely_card.state == "needs_update"
    assert nu_likely_card.effect_code == "deduction.cap_likely_full"
    assert nu_likely_card.effect is None
    assert nu_likely_card.room_left is None
