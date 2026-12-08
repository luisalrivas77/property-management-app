"""Phase 10 §7.35 (b), D463, D464 under hausbuch_app and RLS: the rule card of the payment
panel (GET /transactions/{id}/allocations) names why no rule can be learned (`rule_refusal`)
and offers the purpose's starts to tick (`suggested_purpose_starts`), each checked as the one
suggestion; a PUT with a start's pattern learns it. Invented payees, purposes and IBANs."""

from datetime import date

import pytest
from db.db_support import TEST_IBAN_KEY
from db.matching_support import World
from db.test_services_card_settlement import Card, _match
from db.test_services_own_iban_rules import CARD_IBAN, OTHER_PAYEE
from db.test_services_payee_recognition import PAYPAL_IBAN, SHORT
from db.test_services_private_matching import (
    NOW,
    Private,
    _answer_line,
    _fee,
    _propose,
    _user_set,
    _view,
)

from hausbuch.schemas.api import ConfirmAllocationsBody
from hausbuch.services import review

pytestmark = pytest.mark.db

TWO = r"^Entgeltabrechnung siehe(?![^\W\d_])"


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0], now=NOW)


@pytest.fixture
def private(world) -> Private:
    return Private(world)


def _starts(view) -> list[tuple[str, str, int]]:
    return [(s.pattern, s.text, s.waiting) for s in view.suggested_purpose_starts]


def test_a_fee_line_offers_two_starts_and_no_refusal(world, private):
    first = _fee(private, 3)
    _propose(world, first, "-4.95", "bank_fees")
    _fee(private, 4)  # waiting, no rows
    view = _view(world, first)
    assert _starts(view) == [
        ("^Entgeltabrechnung", "Entgeltabrechnung", 1),
        (TWO, "Entgeltabrechnung siehe", 1),
    ]
    assert view.suggested_purpose_pattern == "^Entgeltabrechnung"  # the first start, as before
    assert view.rule_refusal is None


def test_the_two_word_start_stays_when_the_first_word_hits_a_line_confirmed_otherwise(
    world, private
):
    first = _fee(private, 3)
    _propose(world, first, "-4.95", "bank_fees")
    other = private.line(date(2026, 4, 2), "-30.00", purpose="Entgeltabrechnung Rechnung 17")
    _answer_line(world, other, "-30.00", "hh_other", learn=False)
    view = _view(world, first)
    assert [s.text for s in view.suggested_purpose_starts] == ["Entgeltabrechnung siehe"]
    assert view.suggested_purpose_pattern is None  # the first word's suggestion, as before
    assert view.rule_refusal is None

    learned = world.cmd(
        review.allocate_transaction,
        first,
        ConfirmAllocationsBody(
            allocation_set=_user_set(first, "-4.95", "bank_fees"),
            learn_rule=True,
            purpose_pattern=TWO,
        ),
        iban_key=TEST_IBAN_KEY,
    )
    assert learned.rule is not None and learned.rule.matcher.purpose_pattern == TWO


def test_a_paypal_line_without_a_merchant_says_why(world, private):
    tx = private.line(
        date(2026, 10, 5), "-12.00", name=SHORT, iban=PAYPAL_IBAN, purpose="1041234567 PP.1234.PP"
    )
    view = _view(world, tx)
    assert (view.can_learn_rule, view.rule_refusal) == (False, "rule.no_merchant")


def test_a_line_naming_nothing_says_why(world, private):
    tx = private.line(date(2026, 10, 5), "-12.00", purpose="1041234567")
    _propose(world, tx, "-12.00", "hh_other")
    view = _view(world, tx)
    assert view.can_learn_rule is False and view.suggested_purpose_starts == []
    assert view.rule_refusal == "rule.no_payee"


def test_a_line_naming_an_own_iban_says_why(world, private):
    Card(world, CARD_IBAN)
    line = private.line(
        date(2026, 9, 9), "-55.00", name=OTHER_PAYEE, iban=CARD_IBAN, purpose="Rate"
    )
    _match(world, line)
    view = _view(world, line)
    assert (view.own_iban, view.rule_refusal) == (True, "rule.own_iban")


def test_a_learnable_line_has_no_refusal(world, private):
    tx = private.line(date(2026, 10, 5), "-27.50", name="LIEFERDIENST BEISPIEL 4711")
    view = _view(world, tx)
    assert (view.can_learn_rule, view.rule_refusal) == (True, None)
