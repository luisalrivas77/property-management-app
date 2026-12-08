"""The IBAN a skipped line states, carried to the stored line that covers it (phase 6 §19 (b″),
D436): rules.statements.carry_counterparty replayed on tests/fixtures/phase6/carried_iban.yaml.
The import, the read helper, the re-match and `hausbuch carry-ibans` are in
tests/db/test_carried_iban_import.py. Invented data only."""

import hashlib
from uuid import NAMESPACE_URL, uuid4, uuid5

import fixture_models_phase6 as phase6
import pytest

from hausbuch.rules import statements as rules
from hausbuch.schemas.bank import StoredLine

FIXTURE = phase6.load("carried_iban")
assert isinstance(FIXTURE, phase6.CarriedIbanFixture)


def _hmac(label: str | None) -> str | None:
    return None if label is None else hashlib.sha256(label.encode()).hexdigest()


def _id(ref: str):
    return uuid5(NAMESPACE_URL, f"carried-iban/{ref}")


@pytest.mark.rule
@pytest.mark.parametrize("case", FIXTURE.cases, ids=lambda c: c.id)
def test_carry_counterparty(case):
    account = uuid4()
    stored = [
        StoredLine(
            id=_id(s.ref),
            account_id=account,
            format=s.format,
            line_hash="0" * 64,
            booking_date=s.booking_date,
            amount=s.amount,
            counterparty_iban_hmac=_hmac(s.iban),
            excluded_as_duplicate_of=uuid4() if s.excluded else None,
            purpose=s.purpose,
            end_to_end_ref=s.end_to_end_ref,
            mandate_ref=s.mandate_ref,
        )
        for s in case.stored
    ]
    held = {i for i, line in enumerate(case.new) if line.held}
    days = [(line.booking_date, line.amount) for line in case.new]
    covered = rules.covered_by_other_format(case.new_format, days, stored, held=held)
    plan = rules.carry_counterparty(
        [
            rules.CarryLine(
                booking_date=line.booking_date,
                amount=line.amount,
                iban=_hmac(line.iban),
                purpose=line.purpose,
                end_to_end_ref=line.end_to_end_ref,
                mandate_ref=line.mandate_ref,
            )
            for line in case.new
        ],
        stored,
        covered,
        new_format=case.new_format,
        held=held,
        carried={_id(s.ref): _hmac(s.carries) for s in case.stored if s.carries is not None},
    )
    assert plan.pairs == {i: _id(ref) for i, ref in case.carried.items()}
    assert list(plan.not_carried) == case.not_carried
