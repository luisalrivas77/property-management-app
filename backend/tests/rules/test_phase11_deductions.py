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
