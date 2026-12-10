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


def _starts_for(world, tx, category: str):
    from hausbuch.schemas.allocation import AllocationCategory

    return world.query(
        lambda c: review.purpose_starts(
            c, tx, category=AllocationCategory(category), iban_key=TEST_IBAN_KEY, today=NOW.date()
        )
    )


def test_the_starts_are_offered_for_another_category_and_learn_it(world, private):
    """Phase 10 §7.46 (3), D630: a line proposed as one category offers its starts for another
    the person picks, checked as the card's own; the PUT with that category and a start learns
    the rule for it (the PUT's pattern check unchanged)."""
    first = _fee(private, 3)
    _propose(world, first, "-4.95", "bank_fees")
    _fee(private, 4)  # waiting, no rows
    picked = _starts_for(world, first, "hh_fees")
    assert [(s.pattern, s.text, s.waiting) for s in picked.starts] == [
        ("^Entgeltabrechnung", "Entgeltabrechnung", 1),
        (TWO, "Entgeltabrechnung siehe", 1),
    ]
    assert (picked.category.value, picked.rule_refusal) == ("hh_fees", None)

    learned = world.cmd(
        review.allocate_transaction,
        first,
        ConfirmAllocationsBody(
            allocation_set=_user_set(first, "-4.95", "hh_fees"),
            learn_rule=True,
            purpose_pattern=TWO,
        ),
        iban_key=TEST_IBAN_KEY,
    )
    assert learned.rule is not None and learned.rule.matcher.purpose_pattern == TWO
    assert learned.rule.category is not None and learned.rule.category.value == "hh_fees"


def test_a_line_with_no_row_gets_starts_once_a_category_is_picked(world, private):
    """§7.46 (3), D630: the card has no starts for a line without a row (none to check them
    for); picked, the category's starts are offered."""
    tx = _fee(private, 3)
    _fee(private, 4)
    assert _view(world, tx).suggested_purpose_starts == []
    picked = _starts_for(world, tx, "bank_fees")
    assert [s.text for s in picked.starts] == ["Entgeltabrechnung", "Entgeltabrechnung siehe"]
    assert picked.rule_refusal is None


def test_no_starts_for_a_matcher_category_or_one_that_never_auto_confirms(world, private):
    """§7.46 (3), D630: the gates of the card's own starts hold for the picked category: none
    for a category a deterministic matcher owns (D40's floor) or one without a threshold, and
    the card's refusal is said instead."""
    tx = _fee(private, 3)
    _propose(world, tx, "-4.95", "bank_fees")
    for category in ("loan_interest", "other_expense", "hh_other"):
        picked = _starts_for(world, tx, category)
        assert picked.starts == [] and picked.rule_refusal is not None, category


def test_a_learnable_line_offers_no_starts_for_any_category(world, private):
    """§7.46 (3), D630: a line that becomes a rule on its own (an IBAN or a name) needs no start,
    whatever category is picked."""
    tx = private.line(date(2026, 10, 5), "-27.50", name="LIEFERDIENST BEISPIEL 4711")
    picked = _starts_for(world, tx, "hh_dining")
    assert (picked.starts, picked.rule_refusal) == ([], None)
