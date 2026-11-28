"""hausbuch.rules.receipt_proof: what proves each payment of the Anlage V sources drawer (phase
10 §7.13 follow-up). The held documents come from build_checklist; invented ids and amounts."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

import pytest

from hausbuch.rules import document_checklist as checklist_rule
from hausbuch.rules.household.taxonomy import allowed_categories
from hausbuch.rules.receipt_proof import PROOF_BY_CATEGORY, proof_year, receipt
from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.checklist import (
    ChecklistDocument,
    ChecklistFacts,
    ChecklistLink,
    ChecklistLoan,
    ChecklistTenancy,
    ChecklistUnit,
)
from hausbuch.schemas.enums import (
    AccountPurpose,
    DocumentSubtype,
    DocumentType,
    LinkTarget,
    PropertyKind,
)
from hausbuch.schemas.tax import AllocationFact, ReceiptProof, ReceiptState

C = AllocationCategory
S = ReceiptState
P = ReceiptProof
TODAY = date(2026, 11, 28)
PROPERTY = UUID("0000000c-0000-4000-8000-000000000001")
UNIT = UUID("0000000c-0000-4000-8000-000000000002")
TENANCY_A = UUID("0000000c-0000-4000-8000-000000000003")
TENANCY_B = UUID("0000000c-0000-4000-8000-000000000004")
LOAN = UUID("0000000c-0000-4000-8000-000000000005")
BILL = UUID("0000000c-0000-4000-8000-0000000000b1")
ALLOCATION = UUID("0000000c-0000-4000-8000-0000000000a1")


_TYPE_OF = {DocumentSubtype.GRUNDSTEUERBESCHEID: DocumentType.BESCHEID}


def _doc(n: int, target: LinkTarget, target_id: UUID, *, subtype=None, type=None, year=None):
    """A typed document; a subtype brings its type, as a stored one does (an untyped document
    matches no checklist entry)."""
    if type is None and subtype is not None:
        type = _TYPE_OF.get(subtype, DocumentType.CONTRACT)
    return ChecklistDocument(
        id=UUID(f"0000000c-0000-4000-8000-0000000001{n:02d}"),
        type=type,
        subtype=subtype,
        tax_year=year,
        received_at=datetime(2026, 1, n),
        links=[ChecklistLink(target_type=target, target_id=target_id)],
    )


def _facts(*documents: ChecklistDocument, tenancies=(TENANCY_A,), kind=PropertyKind.ETW):
    return ChecklistFacts(
        property_id=PROPERTY,
        kind=kind,
        purchase_date=date(2026, 3, 1),
        loans=[ChecklistLoan(id=LOAN, lender="Bank A", disbursed_on=date(2026, 2, 1))],
        units=[ChecklistUnit(id=UNIT, label="WE 1")],
        tenancies=[
            ChecklistTenancy(id=t, unit_id=UNIT, start_date=date(2026, 3, 1)) for t in tenancies
        ],
        documents=list(documents),
    )


def _fact(category: C, amount: str = "-100.00", **kw) -> AllocationFact:
    return AllocationFact(
        allocation_id=ALLOCATION,
        booking_date=date(2026, 6, 5),
        amount=Decimal(amount),
        category=category,
        property_id=PROPERTY,
        **kw,
    )


def _receipt(fact: AllocationFact, facts: ChecklistFacts):
    year = proof_year(facts, fact.booking_date, TODAY)
    return receipt(fact, facts, checklist_rule.build_checklist(facts, year, TODAY))


def _receipt_missing(fact: AllocationFact) -> bool:
    """services/tax._receipt_missing, the drawer's earlier flag, restated."""
    return (
        fact.account_purpose == AccountPurpose.RENTAL
        and fact.category in checklist_rule.RECEIPT_CATEGORIES
        and fact.amount != 0
        and fact.document_id is None
    )


def test_every_rental_category_has_a_proof():
    """A new rental category fails here until it is given a row of the table."""
    rental = allowed_categories(AccountPurpose.RENTAL)
    assert rental - PROOF_BY_CATEGORY.keys() == set()
    assert PROOF_BY_CATEGORY.keys() - rental == set()


def test_the_bill_categories_are_the_checklists():
    bills = {c for c, proof in PROOF_BY_CATEGORY.items() if proof is P.BILL}
    assert bills == checklist_rule.RECEIPT_CATEGORIES


@pytest.mark.parametrize("category", sorted(allowed_categories(AccountPurpose.RENTAL)))
@pytest.mark.parametrize("amount", ["-100.00", "0.00", "250.00"])
@pytest.mark.parametrize("document_id", [None, BILL])
def test_missing_is_exactly_the_earlier_flag(category, amount, document_id):
    fact = _fact(category, amount, document_id=document_id, tenancy_id=TENANCY_A, loan_id=LOAN)
    got = _receipt(fact, _facts())
    assert (got.state is S.MISSING) == _receipt_missing(fact)


def test_a_linked_beleg_is_linked_whatever_the_category():
    got = _receipt(_fact(C.BANK_FEES, document_id=BILL), _facts())
    assert (got.state, got.document_id) == (S.LINKED, BILL)
    got = _receipt(_fact(C.REPAIRS, document_id=BILL), _facts())
    assert (got.state, got.proof, got.document_id) == (S.LINKED, P.BILL, BILL)


def test_a_repair_without_its_bill_is_missing_and_a_bank_fee_needs_none():
    assert _receipt(_fact(C.REPAIRS), _facts()).state is S.MISSING
    got = _receipt(_fact(C.BANK_FEES, "-4.90"), _facts())
    assert (got.state, got.proof) == (S.BANK, P.BANK_STATEMENT)


def test_a_private_proof_line_without_a_beleg_needs_only_its_statement():
    fact = _fact(C.HH_PROPERTY_COST, account_purpose=AccountPurpose.PRIVATE)
    assert _receipt(fact, _facts()).state is S.BANK


def test_rent_is_proven_by_its_tenancys_lease():
    lease = _doc(1, LinkTarget.TENANCY, TENANCY_A, subtype=DocumentSubtype.LEASE)
    rent = _fact(C.RENT_COLD, "950.00", tenancy_id=TENANCY_A)
    got = _receipt(rent, _facts(lease))
    assert (got.state, got.proof, got.document_id) == (S.CONTRACT, P.LEASE, lease.id)
    got = _receipt(rent, _facts())
    assert (got.state, got.proof, got.document_id, got.unassigned) == (
        S.CONTRACT,
        P.LEASE,
        None,
        False,
    )


def test_another_tenancys_lease_does_not_prove_rent():
    lease = _doc(1, LinkTarget.TENANCY, TENANCY_B, subtype=DocumentSubtype.LEASE)
    rent = _fact(C.RENT_COLD, "950.00", tenancy_id=TENANCY_A)
    got = _receipt(rent, _facts(lease, tenancies=(TENANCY_A, TENANCY_B)))
    assert (got.state, got.document_id) == (S.CONTRACT, None)


def test_rent_tied_to_no_tenancy_is_checked_only_when_there_is_one():
    lease = _doc(1, LinkTarget.TENANCY, TENANCY_A, subtype=DocumentSubtype.LEASE)
    rent = _fact(C.RENT_COLD, "950.00")
    got = _receipt(rent, _facts(lease))
    assert (got.state, got.document_id) == (S.CONTRACT, lease.id)
    got = _receipt(rent, _facts(lease, tenancies=(TENANCY_A, TENANCY_B)))
    assert (got.state, got.document_id, got.unassigned) == (S.CONTRACT, None, True)


def test_rent_of_a_tenancy_with_no_item_this_year_needs_only_its_statement():
    """A tenancy the year's checklist does not cover (ended before it, here not on the
    property's list): neither „fehlt“ nor „keinem Mietverhältnis zugeordnet“."""
    lease = _doc(1, LinkTarget.TENANCY, TENANCY_A, subtype=DocumentSubtype.LEASE)
    rent = _fact(C.RENT_COLD, "950.00", tenancy_id=TENANCY_B)
    got = _receipt(rent, _facts(lease))
    assert (got.state, got.proof, got.unassigned) == (S.BANK, P.BANK_STATEMENT, False)


def test_an_undated_zinsbescheinigung_counts_as_held_as_the_checklists_incomplete_item():
    undated = _doc(1, LinkTarget.LOAN, LOAN, type=DocumentType.ZINSBESCHEINIGUNG)
    got = _receipt(_fact(C.LOAN_INTEREST, loan_id=LOAN), _facts(undated))
    assert (got.state, got.document_id) == (S.CONTRACT, undated.id)


def test_the_loans_payments_take_its_contract_else_the_years_zinsbescheinigung():
    interest = _fact(C.LOAN_INTEREST, loan_id=LOAN)
    contract = _doc(1, LinkTarget.LOAN, LOAN, subtype=DocumentSubtype.LOAN_CONTRACT)
    certificate = _doc(2, LinkTarget.LOAN, LOAN, type=DocumentType.ZINSBESCHEINIGUNG, year=2026)
    old_certificate = _doc(3, LinkTarget.LOAN, LOAN, type=DocumentType.ZINSBESCHEINIGUNG, year=2025)
    assert _receipt(interest, _facts(certificate, contract)).document_id == contract.id
    assert _receipt(interest, _facts(certificate)).document_id == certificate.id
    got = _receipt(interest, _facts(old_certificate))
    assert (got.state, got.proof, got.document_id) == (S.CONTRACT, P.LOAN_CONTRACT, None)


def test_hausgeld_takes_the_years_wirtschaftsplan_of_an_etw_and_a_house_needs_none():
    hausgeld = _fact(C.HAUSGELD_UMLAGEFAEHIG, "-210.00")
    plan = _doc(1, LinkTarget.PROPERTY, PROPERTY, type=DocumentType.WIRTSCHAFTSPLAN, year=2026)
    assert _receipt(hausgeld, _facts(plan)).document_id == plan.id
    got = _receipt(hausgeld, _facts())
    assert (got.state, got.proof, got.document_id) == (S.CONTRACT, P.HAUSGELD_PLAN, None)
    got = _receipt(hausgeld, _facts(kind=PropertyKind.EFH))
    assert got.state is S.BANK  # the checklist asks no Wirtschaftsplan of a house


def test_the_management_fee_is_proven_by_the_verwaltervertrag():
    fee = _fact(C.PROPERTY_MANAGEMENT, "-35.70")
    contract = _doc(1, LinkTarget.PROPERTY, PROPERTY, subtype=DocumentSubtype.MANAGEMENT_CONTRACT)
    got = _receipt(fee, _facts(contract))
    assert (got.state, got.proof, got.document_id) == (
        S.CONTRACT,
        P.MANAGEMENT_CONTRACT,
        contract.id,
    )
    got = _receipt(fee, _facts())
    assert (got.state, got.proof, got.document_id) == (S.CONTRACT, P.MANAGEMENT_CONTRACT, None)
    other = _doc(2, LinkTarget.LOAN, LOAN, subtype=DocumentSubtype.MANAGEMENT_CONTRACT)
    assert _receipt(fee, _facts(other)).document_id is None  # not on the property or a unit


def test_grundsteuer_follows_the_checklists_grundsteuerbescheid():
    """In the purchase year the checklist asks for no Bescheid (phase 5 D126), so the statement
    proves it; from the first full year the Bescheid does."""
    bescheid = _doc(
        1, LinkTarget.PROPERTY, PROPERTY, subtype=DocumentSubtype.GRUNDSTEUERBESCHEID, year=2027
    )
    first = _fact(C.GRUNDSTEUER, "-80.00")
    assert _receipt(first, _facts(bescheid)).state is S.BANK
    later = first.model_copy(update={"booking_date": date(2027, 2, 15)})
    facts = _facts(bescheid)
    items = checklist_rule.build_checklist(facts, 2027, date(2027, 3, 1))
    got = receipt(later, facts, items)
    assert (got.state, got.document_id) == (S.CONTRACT, bescheid.id)


def test_a_payment_before_the_handovers_year_is_checked_in_the_first_year():
    facts = _facts()
    assert proof_year(facts, date(2025, 12, 20), TODAY) == 2026
    assert proof_year(facts, date(2031, 1, 2), TODAY) == 2026
