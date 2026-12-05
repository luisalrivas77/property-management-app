"""The December checklist (docs/phases/phase-3.md D329; fixture tests/fixtures/phase3/
year_end.yaml). Pure: the service (services/year_end.py) reads the invoices with their paid
signals and the Krypto tab's open lots; this module decides what is listed. It computes no tax
figure: a lot item's units and value are sums of the lots' own figures.

- `shown(today)`: from 1 to 31 December only; the tax year is `today`'s year.
- (1) `bills`: an invoice of one property, dated in the tax year, with an amount above zero,
  not a cost-basis invoice (§11 does not decide its year: it joins the AfA basis), and no paid
  signal (a live bank line carries it, a cost row carries it). A linked payment proof alone
  ends nothing: it records no cost (D329 amended 5 Dec 2026).
  §11 Abs. 2 S. 1 EStG: it counts in the year the bank books its payment.
  The bill also has a paid signal when `paid_for` finds it a payment: a live allocation on its
  property, of its amount to the cent as a payment out, booked from 30 days before the bill's
  date to 90 days after, carrying no invoice yet, one on or after the date before one before it;
  one payment pays one bill (D329 amended 5 Dec 2026).
- (2) `lots`: the open lots of a known origin turning free of §23 Abs. 1 S. 1 Nr. 2 EStG after
  `today` and by 31 January of the next year (HORIZON), one item per coin and tax-free day.
"""

from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

from hausbuch.schemas.enums import DocumentSubtype
from hausbuch.schemas.year_end import (
    YearEndBill,
    YearEndBillFacts,
    YearEndChecklist,
    YearEndLot,
    YearEndLotFacts,
    YearEndPaymentFacts,
)

MONTH = 12  # the checklist's month: 1 to 31 December
PAYMENT_BEFORE = timedelta(days=30)  # a payment booked this long before the bill's date counts
PAYMENT_AFTER = timedelta(days=90)  # ... and this long after it
HORIZON = (1, 31)  # (years after the tax year's, day of January): the last tax-free day listed


def shown(today: date) -> bool:
    return today.month == MONTH


def deadline(tax_year: int) -> date:
    return date(tax_year, 12, 31)


def horizon(tax_year: int) -> date:
    years, day = HORIZON
    return date(tax_year + years, 1, day)


def _payable(bill: YearEndBillFacts) -> bool:
    """A bill that can take a payment: a property, a date, an amount above zero, and not paid by
    a line that carries it (that line is its own payment)."""
    return (
        bill.property_id is not None
        and bill.issued_on is not None
        and bill.amount is not None
        and bill.amount > 0
        and not bill.paid_by_line
    )


def _takes(bill: YearEndBillFacts, free: list[YearEndPaymentFacts]) -> YearEndPaymentFacts | None:
    """The payment a bill takes: the earliest unused one on or after its date (up to 90 days),
    else the latest unused one before it (up to 30 days), the closest to the date. Same
    property and the amount to the cent as a payment out. `free` is sorted by booking day,
    then payment id."""
    assert bill.issued_on is not None and bill.amount is not None  # _payable
    fits = [p for p in free if p.property_id == bill.property_id and p.amount == -bill.amount]
    after = [p for p in fits if bill.issued_on <= p.booked_on <= bill.issued_on + PAYMENT_AFTER]
    if after:
        return after[0]
    before = [p for p in fits if bill.issued_on - PAYMENT_BEFORE <= p.booked_on < bill.issued_on]
    return before[-1] if before else None


def paid_for(
    facts: Sequence[YearEndBillFacts], payments: Sequence[YearEndPaymentFacts]
) -> set[UUID]:
    """The bills a payment that carries no invoice paid. The bills take the payments one by
    one, the earlier bill (date, document id) first, each payment once; a payment on or after
    the bill's date comes before one before it (a monthly fee of one amount must not let this
    month's bill take last month's payment); a bill handled otherwise (a cost row) takes its
    payment too."""
    free = sorted(
        (p for p in payments if not p.carries_invoice),
        key=lambda p: (p.booked_on, str(p.payment_id)),
    )
    found: set[UUID] = set()
    for bill in sorted(
        (b for b in facts if _payable(b)), key=lambda b: (b.issued_on, str(b.document_id))
    ):
        payment = _takes(bill, free)
        if payment is not None:
            free.remove(payment)
            found.add(bill.document_id)
    return found


def _open_bill(bill: YearEndBillFacts, tax_year: int) -> bool:
    return (
        bill.property_id is not None
        and bill.issued_on is not None
        and bill.issued_on.year == tax_year
        and bill.amount is not None
        and bill.amount > 0
        and bill.subtype is not DocumentSubtype.COST_BASIS_EVIDENCE
        and not (bill.paid_by_line or bill.recorded_cost)
    )


def bills(
    facts: Sequence[YearEndBillFacts],
    tax_year: int,
    payments: Sequence[YearEndPaymentFacts] = (),
) -> list[YearEndBill]:
    paid = paid_for(facts, payments)
    listed = [
        YearEndBill(
            document_id=b.document_id,
            property_id=b.property_id,
            title=b.title,
            issuer=b.issuer,
            issued_on=b.issued_on,
            amount=b.amount,
        )
        for b in facts
        if _open_bill(b, tax_year) and b.document_id not in paid
    ]
    return sorted(listed, key=lambda b: (b.issued_on, str(b.document_id)))


def lots(facts: Sequence[YearEndLotFacts], today: date) -> list[YearEndLot]:
    last = horizon(today.year)
    groups: dict[tuple[UUID, date], list[YearEndLotFacts]] = {}
    for lot in facts:
        if not lot.known_source or lot.units_open <= 0:
            continue
        if not (today < lot.tax_free_from <= last):
            continue
        groups.setdefault((lot.coin_id, lot.tax_free_from), []).append(lot)
    items = []
    for (coin_id, free_from), parts in groups.items():
        first = min(parts, key=lambda p: (p.acquired_on, str(p.lot_id)))
        values = [p.value_eur for p in parts]
        items.append(
            YearEndLot(
                coin_id=coin_id,
                symbol=first.symbol,
                name=first.name,
                units=sum((p.units_open for p in parts), Decimal(0)),
                value_eur=(
                    None
                    if any(v is None for v in values)
                    else sum((v for v in values if v is not None), Decimal("0.00"))
                ),
                acquired_on=first.acquired_on,
                tax_free_from=free_from,
                account_ids=sorted({p.account_id for p in parts}, key=str),
                lot_ids=sorted({p.lot_id for p in parts}, key=str),
            )
        )
    return sorted(items, key=lambda i: (i.tax_free_from, i.symbol or "", str(i.coin_id)))


def checklist(
    today: date,
    bills_facts: Sequence[YearEndBillFacts],
    lots_facts: Sequence[YearEndLotFacts],
    payments: Sequence[YearEndPaymentFacts] = (),
) -> YearEndChecklist:
    tax_year = today.year
    on = shown(today)
    return YearEndChecklist(
        today=today,
        tax_year=tax_year,
        shown=on,
        deadline=deadline(tax_year),
        horizon=horizon(tax_year),
        bills=bills(bills_facts, tax_year, payments) if on else [],
        lots=lots(lots_facts, today) if on else [],
    )
