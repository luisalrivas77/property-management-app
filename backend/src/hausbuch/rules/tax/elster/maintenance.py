"""The Opfergrenze proposal of Anlage Unterhalt (docs/phases/phase-12.md D707 (6'), Q-O439 (a)):
the income tax (with church tax and Soli) the household paid to and got back from the
Finanzamt in the year, read by code from the year's confirmed booked lines in Steuern
(`hh_tax_payment`, a debit) and Steuererstattung (`hh_tax_refund`, a credit). Pure, Decimal
throughout. A proposal only: the person confirms it by saving the `maintenance_means` row; the
builder never places it. A payment back has the other sign and lowers its sum; each sum is
clamped at zero. No line, no proposal.
"""

from collections.abc import Sequence
from decimal import Decimal

from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.booked_inputs import BookedLine
from hausbuch.schemas.elster import MeansProposal

PAID = AllocationCategory.HH_TAX_PAYMENT
REFUNDED = AllocationCategory.HH_TAX_REFUND
CODES = frozenset({PAID, REFUNDED})
_ZERO = Decimal("0.00")


def means_proposal(lines: Sequence[BookedLine]) -> MeansProposal | None:
    """The year's tax paid and refunded from its booked Finanzamt lines, or None."""
    mine = [x for x in lines if x.category in CODES]
    if not mine:
        return None
    paid = -sum((x.amount for x in mine if x.category == PAID), _ZERO)
    refunded = sum((x.amount for x in mine if x.category == REFUNDED), _ZERO)
    return MeansProposal(
        tax_paid=max(paid, _ZERO),
        tax_refunded=max(refunded, _ZERO),
        allocation_ids=[x.allocation_id for x in mine],
    )
