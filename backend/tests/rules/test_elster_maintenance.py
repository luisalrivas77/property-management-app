"""Phase 12 step 2c (D707 (1'), (6')): the Opfergrenze proposal from the booked Finanzamt lines
and a supported person carried to the next year. Pure; synthetic data only."""

import uuid
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from hausbuch.rules.tax import questionnaire
from hausbuch.rules.tax.elster.maintenance import means_proposal
from hausbuch.schemas.booked_inputs import BookedLine
from hausbuch.schemas.elster import SupportedPersonIdentity
from hausbuch.schemas.employment import ReturnInputCreate, SupportedPersonFact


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
    """Q-O440 (a), D707 review fix 6: the person is offered again with household size, country
    and relationship; every yes/no box, period, row and amount is asked again."""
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
    assert carried.country is None
    assert carried.lived_in_household is None  # D707 fix 6: no yes/no box is carried
    assert carried.kindergeld_claim is None and carried.kindergeld_claim_period is None
    assert (carried.has_income, carried.income) == (None, [])
    assert carried.health_insurance is None and carried.others_contributed is None


PERSON = str(uuid.uuid4())
YEAR = {"start": "2026-01-01", "end": "2026-12-31"}
LAST = {"start": "2025-01-01", "end": "2025-12-31"}


def _create(kind: str, value: dict) -> ReturnInputCreate:
    return ReturnInputCreate.model_validate({"kind": kind, "tax_year": 2026, "value": value})


def _payment(support: dict, paid: dict) -> dict:
    return {
        "supported_person_id": PERSON,
        "support_period": support,
        "payment_period": paid,
        "amount": "300.00",
    }


@pytest.mark.parametrize(
    ("kind", "value"),
    [
        # S2: a 2026 payment whose periods lie in 2025
        ("maintenance_payment", _payment(LAST, {"start": "2025-01-05", "end": "2025-12-05"})),
        ("maintenance_payment", _payment(YEAR, {"start": "2025-12-05", "end": "2025-12-05"})),
        # R1b: a 2026 person whose income lies in 2025
        (
            "supported_person",
            {"has_income": True, "income": [{"kind": "pension", "period": LAST, "amount": "1.00"}]},
        ),
        # S5: last year's row confirmed unchanged, its part-year box and rows dated 2025
        (
            "supported_person",
            {"kindergeld_claim": True, "kindergeld_claim_period": LAST},
        ),
        (
            "supported_person",
            {"assets_above_limit": True, "assets": [{"period": LAST, "value": "20000.00"}]},
        ),
        (
            "supported_person",
            {"others_contributed": True, "contributions": [{"period": LAST, "amount": "1.00"}]},
        ),
    ],
)
def test_every_period_lies_in_the_tax_year(kind, value):
    """D707, review of step 2c (fix 1): return_input.scope_invalid at the schema."""
    with pytest.raises(ValidationError, match="every period of Anlage Unterhalt lies in tax_year"):
        _create(kind, value)


def test_periods_of_the_tax_year_are_taken():
    _create("maintenance_payment", _payment(YEAR, {"start": "2026-01-05", "end": "2026-12-05"}))
    _create(
        "supported_person",
        {"has_income": True, "income": [{"kind": "pension", "period": YEAR, "amount": "1.00"}]},
    )


def test_contributors_are_kept_per_year():
    """Review of step 2c (fix 6): a year's names; the list step 2c stored names no year."""
    names = SupportedPersonIdentity(contributors={2026: ["Muster, Pia"]}).contributors
    assert names == {2026: ["Muster, Pia"]}
    assert (
        SupportedPersonIdentity.model_validate({"contributors": ["Muster, Pia"]}).contributors == {}
    )
    with pytest.raises(ValidationError):
        SupportedPersonIdentity(contributors={2026: [f"P{n}" for n in range(7)]})
