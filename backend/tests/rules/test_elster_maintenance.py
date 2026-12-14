"""Phase 12 step 2c (D707 (1'), (6')): the Opfergrenze proposal from the booked Finanzamt lines
and a supported person carried to the next year. Pure; synthetic data only."""

import uuid
from datetime import date
from decimal import Decimal

from hausbuch.rules.tax import questionnaire
from hausbuch.rules.tax.elster.maintenance import means_proposal
from hausbuch.schemas.booked_inputs import BookedLine
from hausbuch.schemas.employment import SupportedPersonFact


def _line(category: str, amount: str) -> BookedLine:
    return BookedLine(
        allocation_id=uuid.uuid4(),
        booking_date=date(2026, 5, 4),
        amount=Decimal(amount),
        text="Finanzamt Beispielstadt",
        owner_ids=[],
        category=category,
        payee="Finanzamt Beispielstadt",
        purpose=None,
    )


def test_paid_and_refunded_from_the_booked_lines():
    lines = [
        _line("hh_tax_payment", "-200.00"),
        _line("hh_tax_payment", "-50.00"),
        _line("hh_tax_refund", "412.37"),
        _line("hh_groceries", "-30.00"),  # not a Finanzamt line
    ]
    p = means_proposal(lines)
    assert p is not None
    assert (p.tax_paid, p.tax_refunded) == (Decimal("250.00"), Decimal("412.37"))
    assert set(p.allocation_ids) == {x.allocation_id for x in lines[:3]}


def test_a_payment_back_lowers_and_a_sum_is_never_negative():
    p = means_proposal([_line("hh_tax_payment", "-100.00"), _line("hh_tax_payment", "150.00")])
    assert p is not None and (p.tax_paid, p.tax_refunded) == (Decimal("0.00"), Decimal("0.00"))


def test_no_line_no_proposal():
    assert means_proposal([]) is None
    assert means_proposal([_line("hh_groceries", "-30.00")]) is None


def test_a_carried_person_keeps_the_lasting_answers_only():
    """Q-O440 (a): the person is offered again; last year's periods, rows and amounts are not,
    and a box answered for part of the year is asked again."""
    last = SupportedPersonFact.model_validate(
        {
            "household_size": 2,
            "relationship": "Vater",
            "lived_in_household": False,
            "kindergeld_claim": True,
            "kindergeld_claim_period": {"start": "2026-01-01", "end": "2026-06-30"},
            "has_income": True,
            "income": [
                {
                    "kind": "pension",
                    "period": {"start": "2026-01-01", "end": "2026-12-31"},
                    "amount": "7200.00",
                }
            ],
            "health_insurance": "1200.00",
            "others_contributed": False,
        }
    )
    carried = SupportedPersonFact.model_validate(questionnaire.shift(last).model_dump())
    assert (carried.household_size, carried.relationship) == (2, "Vater")
    assert carried.lived_in_household is False  # a whole-year answer stays as the proposal
    assert carried.kindergeld_claim is None and carried.kindergeld_claim_period is None
    assert (carried.has_income, carried.income) == (None, [])
    assert carried.health_insurance is None and carried.others_contributed is None
