"""Business trips proposed from the bookings and the year's trips as shown (phase 4b §16.4,
§16.5, D401, D403): the shapes of rules/tax/business_trips.py and GET /business-trips.

Nothing here is stored: a trip is a `return_input` row of kind `business_trip`
(schemas.employment.BusinessTripFact), written through POST /return-inputs.
"""

from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import Field

from .common import Money, NonNegativeMoney, Schema, TaxYear
from .employment import ReturnInput, TripCost, TripDetail
from .tax import DraftWarning

TripNeed = Literal["owner", "reimbursement", "days"]


class TripLine(Schema):
    """One confirmed „Dienstreisen“ allocation on a private account (internal to the rule):
    signed as on the account, a debit a cost, a credit a payback."""

    allocation_id: UUID
    booking_date: date
    amount: Money
    payee: str | None = None
    purpose: str | None = None
    owner_ids: list[UUID] = Field(default_factory=list)


class TripProposal(Schema):
    """One trip proposed from the year's open bookings (D401). `costs`, `reimbursement`,
    `reimbursed`, `reimbursement_allocation_ids` and the days are what the bookings say; the
    form asks for `needs` before it saves."""

    owner_id: UUID | None = None
    tax_year: TaxYear
    costs: list[TripCost] = Field(min_length=1)
    costs_total: NonNegativeMoney  # Σ costs, for the card (the rule's sum)
    reimbursement: Literal["full", "partial"] | None = None
    reimbursed: NonNegativeMoney = Decimal("0.00")
    reimbursement_allocation_ids: list[UUID] = Field(default_factory=list)
    first_day: date | None = None
    last_day: date | None = None
    needs: list[TripNeed] = Field(default_factory=list)


class TripProposals(Schema):
    proposals: list[TripProposal] = Field(default_factory=list)
    unpaired_credits: list[UUID] = Field(default_factory=list)


class TripPayment(Schema):
    """A Dienstreisen booking as the panel shows it: date, amount (signed) and payee, never the
    purpose text."""

    allocation_id: UUID
    booking_date: date
    amount: Money
    payee: str | None = None


class BusinessTripView(Schema):
    """One current trip row with the rule's figures (D399) and its notes."""

    row: ReturnInput
    detail: TripDetail
    warnings: list[DraftWarning] = Field(default_factory=list)
    # Phase 4b §16.10 (review of PR #1043): the bookings the row names that are no Dienstreisen
    # line any more (their costs count nothing; the form asks to untick them). Ids only.
    gone_booking_ids: list[UUID] = Field(default_factory=list)


class BusinessTrips(Schema):
    """GET /business-trips?tax_year= (D403): the year's trips of every owner, the proposals
    from the open bookings, the paybacks no trip took, and the bookings they name."""

    tax_year: TaxYear
    trips: list[BusinessTripView] = Field(default_factory=list)
    proposals: list[TripProposal] = Field(default_factory=list)
    unpaired_credits: list[UUID] = Field(default_factory=list)
    payments: list[TripPayment] = Field(default_factory=list)
    deductible: NonNegativeMoney
