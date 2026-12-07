"""Business trips proposed from the bookings (docs/phases/phase-4b.md §16.4, D401; fixture
tests/fixtures/phase4b/business_trip_proposals.yaml). Pure, no I/O, Decimal throughout; nothing
is written here: a proposal is a suggestion the person confirms through POST /return-inputs.

- Lines named by a current trip row (its costs or its payback) are left out.
- Debits, by booking date, form chains: a debit joins the newest chain of the same owners
  whose latest debit is at most CHAIN_DAYS before it, else it starts a chain.
- Each credit, by booking date, pairs with the chain whose latest debit is the newest on or
  before the credit and at most PAIR_DAYS before it (any owners); else it is unpaired. A chain
  with paired credits is `partial` with their sum, even when it reaches the costs (§16.9: the
  receipts may be paid back without the Pauschalen; `full` is only typed); a chain without a
  credit asks „Erstattet?“ (`needs: reimbursement`). A payback
  that came with the salary is no Dienstreisen line and cannot be paired.
- A cost's kind is read from its payee and purpose, whole words: HOTEL_WORDS, then FARE_WORDS,
  else other.
- The days are proposed as the chain's first and last booking date when they differ; the
  person always confirms them (`needs: days`), since a booking date is not a travel date.
- The owner is the lines' only owner; a joint account (or none recorded) asks for the owner.
"""

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from uuid import UUID

from hausbuch.schemas.business_trips import TripLine, TripNeed, TripProposal, TripProposals
from hausbuch.schemas.employment import TripCost, TripCostKind

CHAIN_DAYS = 14
PAIR_DAYS = 90
ZERO = Decimal("0.00")

HOTEL_WORDS = re.compile(
    r"\bhotels?\b|booking\.com|\bairbnb\b|\bhostel\b|\bmotel\b|übernachtung|uebernachtung",
    re.IGNORECASE,
)
FARE_WORDS = re.compile(
    r"\bbahn\b|\bdb\b|fernverkehr|lufthansa|eurowings|ryanair|easyjet|condor|\bairlines?\b"
    r"|airways|\bflug\b|\bflix\w*|\btaxi\b|\buber\b",
    re.IGNORECASE,
)


def cost_kind(line: TripLine) -> TripCostKind:
    text = " ".join(x for x in (line.payee, line.purpose) if x)
    if HOTEL_WORDS.search(text):
        return "hotel"
    if FARE_WORDS.search(text):
        return "fare"
    return "other"


@dataclass
class _Chain:
    owners: tuple[UUID, ...]
    debits: list[TripLine] = field(default_factory=list)
    credits: list[TripLine] = field(default_factory=list)

    @property
    def last(self):
        return self.debits[-1].booking_date


def _order(line: TripLine):
    return (line.booking_date, str(line.allocation_id))


def trip_proposals(lines: Sequence[TripLine], taken: Collection[UUID]) -> TripProposals:
    """The year's proposed trips from its open Dienstreisen lines (module doc)."""
    open_lines = sorted((x for x in lines if x.allocation_id not in taken), key=_order)
    chains: list[_Chain] = []
    for line in (x for x in open_lines if x.amount < 0):
        owners = tuple(sorted(line.owner_ids, key=str))
        near = [
            c
            for c in chains
            if c.owners == owners and (line.booking_date - c.last).days <= CHAIN_DAYS
        ]
        if near:
            near[-1].debits.append(line)
        else:
            chains.append(_Chain(owners=owners, debits=[line]))
    unpaired: list[UUID] = []
    for credit in (x for x in open_lines if x.amount > 0):
        before = [
            c
            for c in chains
            if c.last <= credit.booking_date and (credit.booking_date - c.last).days <= PAIR_DAYS
        ]
        if before:
            max(before, key=lambda c: c.last).credits.append(credit)
        else:
            unpaired.append(credit.allocation_id)
    return TripProposals(proposals=[_proposal(c) for c in chains], unpaired_credits=unpaired)


def _proposal(chain: _Chain) -> TripProposal:
    costs = [
        TripCost(
            kind=cost_kind(x),
            amount=-x.amount,
            allocation_id=x.allocation_id,
            paid_on=x.booking_date,
        )
        for x in chain.debits
    ]
    needs: list[TripNeed] = []
    owner = chain.owners[0] if len(chain.owners) == 1 else None
    if owner is None:
        needs.append("owner")
    paid_back = sum((x.amount for x in chain.credits), ZERO)
    total = sum((c.amount for c in costs), ZERO)
    reimbursement = None
    reimbursed = ZERO
    if chain.credits:
        # §16.9: always partial with the credits' sum, never full: the employer may have paid
        # back the receipts without the Pauschalen; „Ja, alles“ is only typed
        reimbursement, reimbursed = "partial", paid_back
    else:
        needs.append("reimbursement")
    needs.append("days")
    first, last = chain.debits[0].booking_date, chain.last
    return TripProposal(
        owner_id=owner,
        tax_year=first.year,
        costs=costs,
        costs_total=total,
        reimbursement=reimbursement,
        reimbursed=reimbursed,
        reimbursement_allocation_ids=[x.allocation_id for x in chain.credits],
        first_day=first if first != last else None,
        last_day=last if first != last else None,
        needs=needs,
    )
