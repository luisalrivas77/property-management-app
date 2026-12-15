"""§5.5, D112 (a): telecom deduction (R 9.1 Abs. 5 LStR, Q-O27).

Default (`professional_share is None`): the no-proof flat rule (R 9.1 Abs. 5 S. 4 LStR),
`min(cents(bills × 20 %), 20 × months) − employer reimbursement`, floored at 0.

Custom share (`professional_share` set): `cents(bills × share) − employer reimbursement`,
floored at 0, without the 20 €/month flat cap (the taxpayer keeps a representative 3-month log
if the tax office asks).
"""

from dataclasses import dataclass
from decimal import Decimal

from hausbuch.schemas.employment import AnlageNRuleSet, TelecomFact

from ._base import ZERO, cents

_SHARE_PREC = Decimal("0.000001")


@dataclass
class TelecomResult:
    share: Decimal
    share_amount: Decimal  # cents(bills × share)
    cap: Decimal | None  # cap per month × months, or None when custom_share
    amount: Decimal
    custom_share: bool = False


def telecom_result(fact: TelecomFact, rs: AnlageNRuleSet) -> TelecomResult:
    if fact.professional_share is not None:
        num, den = fact.professional_share.numerator, fact.professional_share.denominator
        share = (Decimal(num) / Decimal(den)).quantize(_SHARE_PREC)
        share_amount = cents(fact.bills_year * num / den)
        return TelecomResult(
            share=share,
            share_amount=share_amount,
            cap=None,
            amount=max(ZERO, share_amount - fact.employer_reimbursed),
            custom_share=True,
        )
    share_amount = cents(fact.bills_year * rs.telecom_share)
    cap = rs.telecom_cap_monthly * fact.months
    flat = min(share_amount, cap)
    return TelecomResult(
        share=rs.telecom_share,
        share_amount=share_amount,
        cap=cap,
        amount=max(ZERO, flat - fact.employer_reimbursed),
        custom_share=False,
    )


def telecom_line(fact: TelecomFact, rs: AnlageNRuleSet) -> Decimal:
    return telecom_result(fact, rs).amount
