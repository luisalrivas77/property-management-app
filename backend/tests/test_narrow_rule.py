"""The narrower rule (phase 6 D448-D451): rules.matching.narrow_offer, narrow_rule and
rule_answer's reference by name, replayed on tests/fixtures/phase6/narrow_rule.yaml. The panel's
offer, the PUT and the re-check are in tests/db/test_narrow_rule_api.py. Invented data only."""

import hashlib
from datetime import date
from decimal import Decimal
from uuid import NAMESPACE_URL, uuid5

import fixture_models_phase6 as phase6
import pytest

from hausbuch.rules import matching
from hausbuch.rules.errors import RULE_TOO_BROAD, RuleError
from hausbuch.schemas.allocation import (
    AllocationDraft,
    AllocationMethod,
    AllocationSet,
    AllocationStatus,
    HistoryLine,
    HistoryRow,
    MatchContext,
    MatchingRule,
    MatchTransaction,
    NameHistory,
)
from hausbuch.schemas.enums import AccountPurpose

FIXTURE = phase6.load("narrow_rule")
assert isinstance(FIXTURE, phase6.NarrowRuleFixture)
PRIVATE = MatchContext(account_purpose=AccountPurpose.PRIVATE)


def _id(case: str, n: object):
    return uuid5(NAMESPACE_URL, f"narrow-rule/{case}/{n}")


def _tx(case: str, line: phase6.NarrowLine, n: object = "line") -> MatchTransaction:
    return MatchTransaction(
        id=_id(case, n),
        booking_date=line.booking_date or date(2026, 12, 4),
        amount=line.amount,
        counterparty_name=line.name,
        purpose=line.purpose,
        counterparty_iban_hmac=_hmac(line.iban),
    )


def _hmac(label: str | None) -> str | None:
    return None if label is None else hashlib.sha256(label.encode()).hexdigest()


def _history(case: str, earlier: list[phase6.NarrowLine]) -> list[HistoryLine]:
    """D49's IBAN history: the earlier lines that state an IBAN (the service hands over only
    the same payee's lines of a shared IBAN, services.matching.rule_history)."""
    return [
        HistoryLine(
            transaction_id=_id(case, i),
            booking_date=e.booking_date,
            amount=e.amount,
            counterparty_iban_hmac=_hmac(e.iban),
            rows=[HistoryRow(category=e.category, status=AllocationStatus.CONFIRMED)],
        )
        for i, e in enumerate(earlier)
        if e.iban is not None
    ]


def _names(case: str, earlier: list[phase6.NarrowLine]) -> list[NameHistory]:
    return [
        NameHistory(
            transaction_id=_id(case, i),
            counterparty_name=e.name,
            category=e.category,
            amount=e.amount,
            purpose=e.purpose,
            booking_date=e.booking_date,
        )
        for i, e in enumerate(earlier)
    ]


def _answer(tx: MatchTransaction, category) -> AllocationSet:
    return AllocationSet(
        transaction_id=tx.id,
        allocations=[AllocationDraft(amount=tx.amount, category=category)],
        method=AllocationMethod.USER,
        confidence=Decimal(1),
    )


@pytest.mark.rule
@pytest.mark.parametrize("case", FIXTURE.learn, ids=lambda c: c.id)
def test_learn(case: phase6.NarrowLearnCase):
    tx = _tx(case.id, case.line)
    names = _names(case.id, case.earlier)
    confirmed = _answer(tx, case.answer)
    if matching.learnable_household(case.answer):
        # The precondition: the payee's own name rule is too broad.
        with pytest.raises(RuleError) as refused:
            matching.infer_rule(tx, confirmed, PRIVATE, names)
        assert refused.value.code == RULE_TOO_BROAD
    offer = matching.narrow_offer(tx, names)
    if case.expect.payee is None:
        assert offer is None
    else:
        assert offer is not None
        assert (offer.payee, offer.category) == (case.expect.payee, case.expect.category)
    if case.expect.error is not None:
        with pytest.raises(RuleError) as refused:
            matching.narrow_rule(tx, confirmed, names)
        assert refused.value.code == case.expect.error
        return
    rule = matching.narrow_rule(tx, confirmed, names)
    if not case.expect.rule:
        assert rule is None
        return
    assert rule is not None
    assert rule.same_amount_only and rule.category is case.answer
    # The name rule's own matcher: the payee's name (and a service's shop), no IBAN, no amount.
    found = matching.payee(tx.counterparty_name, tx.purpose)
    assert rule.matcher.counterparty_iban_hmac is None
    assert rule.matcher.counterparty_name_pattern == found.name_pattern
    assert rule.matcher.purpose_pattern == found.purpose_pattern
    assert "amount" not in rule.matcher.model_dump()


def _rule(case: phase6.NarrowBookCase) -> MatchingRule:
    source = _tx(case.id, case.learned_from, "learned")
    learned = matching.narrow_rule(
        source, _answer(source, case.learned_from.category), _names(case.id, case.earlier)
    )
    assert learned is not None
    return MatchingRule.model_validate(
        learned.model_dump()
        | {
            "id": _id(case.id, "rule"),
            "workspace_id": _id(case.id, "workspace"),
            "created_at": "2026-12-04T10:00:00Z",
            "updated_at": "2026-12-04T10:00:00Z",
        }
    )


@pytest.mark.rule
@pytest.mark.parametrize("case", FIXTURE.book, ids=lambda c: c.id)
def test_book(case: phase6.NarrowBookCase):
    rule = _rule(case)
    tx = _tx(case.id, case.line)
    names = _names(case.id, case.earlier)
    history = _history(case.id, case.earlier)
    found = matching.rule_answer([rule], tx, PRIVATE, history, names)
    if not case.booked:
        assert found is None  # no booking and no proposal
        return
    assert found is not None and found.confidence == matching.EXACT
    assert [a.category for a in found.allocations] == [case.learned_from.category]
    assert matching.deterministic_answer([rule], tx, PRIVATE, history, names) == found
    if tx.counterparty_iban_hmac is None:
        # Without an IBAN the names are its only reference: none without them.
        assert matching.deterministic_answer([rule], tx, PRIVATE, []) is None


def test_rule_with_iban_keeps_d49_history():
    """A line with an IBAN reads D49's IBAN history, never the names (named_reference)."""
    case = FIXTURE.book[0]
    rule = _rule(case)
    tx = _tx(case.id, case.line).model_copy(update={"counterparty_iban_hmac": "a" * 64})
    assert not matching.named_reference(rule, tx)
