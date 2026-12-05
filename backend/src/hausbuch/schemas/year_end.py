"""The December checklist (docs/phases/phase-3.md D329): what only counts for the tax year if it
happens by 31 December, read from the stored data. Pure facts in, facts out: the German and
English sentences are the frontend's (components/yearEnd.tsx, i18n/yearEnd.ts); no figure here
is a tax figure (nothing is deducted or taxed by this list).

- `YearEndBillFacts`: an invoice document as the service read it, with every signal that it was
  paid or that the §11 sentence does not apply to it; `rules.tax.year_end` decides.
- `YearEndPaymentFacts`: a live allocation that may have paid an invoice without carrying it
  (same property, same amount to the cent, booked within the window of the invoice's date).
- `YearEndLotFacts`: one open lot of `services.holdings.crypto_holdings` (phase 7 D188), as the
  Krypto tab shows it; the rule groups them per coin and tax-free day.
"""

from datetime import date
from uuid import UUID

from pydantic import Field

from .common import Money, PositiveMoney, Schema, TaxYear
from .enums import DocumentSubtype
from .household import NonNegativeQuantity


class YearEndBillFacts(Schema):
    """An invoice (document type `invoice`). `property_id`: the one property its links name
    (directly, through a unit or a loan), None for none or more than one. `issued_on`: the
    typing's document date, else its reading's document date, else its due date. `amount`: its
    reading's (or hand-typed) amount_total. The signals that it is handled: a live allocation
    of a bank line carries it (`paid_by_line`, any status but superseded, on a line that is no
    duplicate), or a Nebenkosten row or a private_cost input in force carries it
    (`recorded_cost`). `proof_linked` (a payment proof linked to it, D143) is read but ends
    nothing: a proof records no cost (D329 amended 5 Dec 2026)."""

    document_id: UUID
    property_id: UUID | None = None
    title: str | None = None
    issuer: str | None = None
    issued_on: date | None = None
    amount: Money | None = None
    subtype: DocumentSubtype | None = None
    paid_by_line: bool = False
    proof_linked: bool = False
    recorded_cost: bool = False


class YearEndPaymentFacts(Schema):
    """One live allocation of a bank line that could be a bill's payment (D329 (1) amended
    5 Dec 2026): not superseded, on a line that is no duplicate. `property_id`: its own, else its
    unit's. `amount`: as booked, negative for a payment out. `carries_invoice`: it already
    carries an invoice document (then it is that invoice's own payment, `paid_by_line`)."""

    payment_id: UUID
    property_id: UUID | None = None
    amount: Money
    booked_on: date
    carries_invoice: bool = False


class YearEndLotFacts(Schema):
    """One open lot (rules.lots, phase 7 D188), with its coin as the Krypto tab merges it
    (`coin_id`, D187's priced-as asset), its account, its value today (None: no price) and
    whether its origin is known (an unknown origin has no acquisition day, so no holding
    period the app can state)."""

    lot_id: UUID
    coin_id: UUID
    symbol: str | None = None
    name: str
    account_id: UUID
    units_open: NonNegativeQuantity
    value_eur: Money | None = None
    acquired_on: date
    tax_free_from: date
    known_source: bool = True


class YearEndBill(Schema):
    """„Rechnung … : keine Zahlung gefunden“ (D329 (1))."""

    document_id: UUID
    property_id: UUID
    title: str | None = None
    issuer: str | None = None
    issued_on: date
    amount: PositiveMoney


class YearEndLot(Schema):
    """„<Coin>: steuerfrei verkaufbar ab …“ (D329 (2)): the open lots of one coin that turn
    free on one day, over every account holding a part. `value_eur` None when a part has no
    price; `lot_ids` the lots it sums (principle 2)."""

    coin_id: UUID
    symbol: str | None = None
    name: str
    units: NonNegativeQuantity
    value_eur: Money | None = None
    acquired_on: date
    tax_free_from: date
    account_ids: list[UUID] = Field(default_factory=list)
    lot_ids: list[UUID] = Field(default_factory=list)


class YearEndChecklist(Schema):
    """GET /tax/year-end?on=: `today` is the day asked for (`on`, else the Berlin day); `shown`
    only from 1 to 31 December of its year, which is the tax year; outside it both lists are
    empty. `deadline` is 31 December of the tax year; `horizon` the last tax-free day a lot may
    have to be listed (31 January of the next year)."""

    today: date
    tax_year: TaxYear
    shown: bool
    deadline: date
    horizon: date
    bills: list[YearEndBill] = Field(default_factory=list)
    lots: list[YearEndLot] = Field(default_factory=list)
