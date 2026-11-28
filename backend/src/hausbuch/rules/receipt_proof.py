"""What proves each payment of the Anlage V sources drawer (phase 10 §7.13 follow-up, Luis's
phone test of 28 Nov 2026: "There are payments that don't show a receipt but also don't say a
receipt is missing"). Principle 7: every payment says whether it needs a document, which one,
and whether the app holds it. Read by the drawer only, never by a tax rule or the checklist.

One table, PROOF_BY_CATEGORY, maps every rental category to the kind of document that proves
its payments:
- BILL: the payment's own invoice, for the categories whose Beleg the checklist asks for
  (document_checklist.RECEIPT_CATEGORIES, the cost_receipt entry, D64).
- A contract or recurring document of the property, its loan or its tenancy: the lease for
  rent, the loan contract (or the year's Zinsbescheinigung) for the loan's payments, the
  Wirtschaftsplan (or the year's Hausgeldabrechnung) for Hausgeld, the Verwaltervertrag for the
  rental management fee, the Grundsteuerbescheid for the Grundsteuer, the Kaufvertrag for the
  purchase price.
- BANK_STATEMENT: the statement line is the proof (bank fees, refunds, deposits, owner
  transfers, everything else).

Whether a contract document is held is the checklist's answer, never a second matching rule:
the payment's year's checklist items (build_checklist) for the requirement and the payment's
tenancy or loan; an item present, or incomplete (a document of the right kind without its tax
year), holds its oldest document. The Verwaltervertrag has no checklist entry, so it is found by
its subtype on the property or a unit. A year in which the checklist asks for none of the
requirement's documents (Hausgeld of a house that is no ETW, the Grundsteuerbescheid before the
first full year of ownership, a tenancy or loan with no item that year) leaves the statement as
the proof. An item still expected (due later) shows as not held, „… fehlt“, with its upload.
"""

from dataclasses import dataclass
from datetime import date
from uuid import UUID

from hausbuch.rules.document_checklist import RECEIPT_CATEGORIES, available_years
from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.checklist import (
    ChecklistFacts,
    ChecklistItem,
    ChecklistStatus,
    RequirementCode,
)
from hausbuch.schemas.enums import AccountPurpose, DocumentSubtype, LinkTarget
from hausbuch.schemas.tax import AllocationFact, ReceiptProof, ReceiptState

C = AllocationCategory
P = ReceiptProof

PROOF_BY_CATEGORY: dict[AllocationCategory, ReceiptProof] = {
    **{category: P.BILL for category in RECEIPT_CATEGORIES},
    C.RENT_COLD: P.LEASE,
    C.OPERATING_COSTS_PREPAYMENT: P.LEASE,
    C.LOAN_INTEREST: P.LOAN_CONTRACT,
    C.LOAN_PRINCIPAL: P.LOAN_CONTRACT,
    C.LOAN_DISBURSEMENT: P.LOAN_CONTRACT,
    C.HAUSGELD_UMLAGEFAEHIG: P.HAUSGELD_PLAN,
    C.HAUSGELD_VERWALTUNG: P.HAUSGELD_PLAN,
    C.HAUSGELD_RUECKLAGE: P.HAUSGELD_PLAN,
    C.PROPERTY_MANAGEMENT: P.MANAGEMENT_CONTRACT,
    C.GRUNDSTEUER: P.GRUNDSTEUERBESCHEID,
    C.PURCHASE_PRICE: P.PURCHASE_CONTRACT,
    # The statement is the proof.
    C.BANK_FEES: P.BANK_STATEMENT,
    C.DEPOSIT_IN: P.BANK_STATEMENT,
    C.DEPOSIT_OUT: P.BANK_STATEMENT,
    C.OWNER_TRANSFER_IN: P.BANK_STATEMENT,
    C.OWNER_TRANSFER_OUT: P.BANK_STATEMENT,
    C.OPERATING_COSTS_SETTLEMENT: P.BANK_STATEMENT,
    C.OTHER_INCOME: P.BANK_STATEMENT,
    C.OTHER_EXPENSE: P.BANK_STATEMENT,
    C.ELECTRICITY: P.BANK_STATEMENT,
    C.INSURANCE: P.BANK_STATEMENT,
    # Its bill is the Nebenkosten row's Beleg (acquisition_cost_evidence), not the payment's.
    C.ACQUISITION_COST: P.BANK_STATEMENT,
    C.UNCATEGORIZED: P.BANK_STATEMENT,
}

# The checklist entries that hold a proof's document, preferred first.
_REQUIREMENTS: dict[ReceiptProof, tuple[RequirementCode, ...]] = {
    P.LEASE: (RequirementCode.LEASE,),
    P.LOAN_CONTRACT: (RequirementCode.LOAN_CONTRACT, RequirementCode.ZINSBESCHEINIGUNG),
    P.HAUSGELD_PLAN: (RequirementCode.WIRTSCHAFTSPLAN, RequirementCode.HAUSGELDABRECHNUNG),
    P.GRUNDSTEUERBESCHEID: (RequirementCode.GRUNDSTEUERBESCHEID,),
    P.PURCHASE_CONTRACT: (RequirementCode.PURCHASE_CONTRACT,),
}
_HELD = frozenset({ChecklistStatus.PRESENT, ChecklistStatus.INCOMPLETE})


@dataclass(frozen=True)
class Receipt:
    state: ReceiptState
    proof: ReceiptProof
    document_id: UUID | None = None
    unassigned: bool = False  # a contract payment with no tenancy or loan to check it against


def proof_year(facts: ChecklistFacts, booked: date, today: date) -> int:
    """The checklist year a payment is checked in: its booking year, within the property's
    available years (a payment before the handover's year is checked in the first)."""
    years = available_years(facts, today)
    return min(max(booked.year, years[0]), years[-1])


def receipt(fact: AllocationFact, facts: ChecklistFacts, items: list[ChecklistItem]) -> Receipt:
    """The receipt state of one payment. `items`: build_checklist(facts, proof_year(...)).
    linked when a Beleg is on the payment; missing exactly when receipt_missing holds (a rental
    payment of a cost_receipt category, not 0.00, without a Beleg); else by its proof."""
    proof = (
        PROOF_BY_CATEGORY.get(fact.category, P.BANK_STATEMENT)
        if fact.account_purpose is AccountPurpose.RENTAL
        else P.BANK_STATEMENT
    )
    if fact.document_id is not None:
        return Receipt(ReceiptState.LINKED, proof, fact.document_id)
    if fact.amount == 0 or proof is P.BANK_STATEMENT:  # a 0.00 row is never evidence (D70)
        return Receipt(ReceiptState.BANK, P.BANK_STATEMENT)
    if proof is P.BILL:
        return Receipt(ReceiptState.MISSING, proof)
    if proof is P.MANAGEMENT_CONTRACT:
        return Receipt(ReceiptState.CONTRACT, proof, _management_contract(facts))
    codes = _REQUIREMENTS[proof]
    asked = [item for item in items if item.code in codes]
    if not asked:  # the checklist asks for no such document this year
        return Receipt(ReceiptState.BANK, P.BANK_STATEMENT)
    if proof in (P.LEASE, P.LOAN_CONTRACT):
        entity = fact.tenancy_id if proof is P.LEASE else fact.loan_id
        scopes = {item.scope.id for item in asked}
        if entity is None:
            if len(scopes) != 1:  # several tenancies or loans, and the payment names none
                return Receipt(ReceiptState.CONTRACT, proof, unassigned=True)
            [entity] = scopes  # the property's one tenancy or loan of the year
        elif entity not in scopes:
            # Its tenancy or loan has no item this year (a tenancy ended in December paid in
            # January, a payment clamped into another year): the checklist asks for nothing.
            return Receipt(ReceiptState.BANK, P.BANK_STATEMENT)
        asked = [item for item in asked if item.scope.id == entity]
    for code in codes:
        for item in asked:
            if item.code is code and item.status in _HELD and item.documents:
                return Receipt(ReceiptState.CONTRACT, proof, item.documents[0])
    return Receipt(ReceiptState.CONTRACT, proof)


def _management_contract(facts: ChecklistFacts) -> UUID | None:
    """The oldest Verwaltervertrag linked to the property or one of its units (typed, as the
    checklist matches: an untyped document matches nothing)."""
    targets = {(LinkTarget.PROPERTY, facts.property_id)} | {
        (LinkTarget.UNIT, unit.id) for unit in facts.units
    }
    for document in sorted(facts.documents, key=lambda d: (d.received_at, d.id)):
        if (
            document.type is not None and document.subtype is DocumentSubtype.MANAGEMENT_CONTRACT
        ) and any((link.target_type, link.target_id) in targets for link in document.links):
            return document.id
    return None
