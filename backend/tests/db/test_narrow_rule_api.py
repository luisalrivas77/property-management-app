"""The narrower rule through the service (phase 6 D448-D451): the panel's offer (GET), the PUT
that learns it, the re-check that books only the same amount and never touches a confirmed
line, and the rule's answer on a new line. The pure rule is replayed in
tests/test_narrow_rule.py. Invented payees and amounts only."""

from datetime import date

import pytest
from db.db_support import TEST_IBAN_KEY
from db.matching_support import World
from db.test_services_private_matching import NOW, Private, _deps, _propose, _rows, _user_set
from sqlalchemy import select

from hausbuch.ai.fake import FakeModelClient
from hausbuch.db.tables import matching_rule as rule_table
from hausbuch.jobs.matching import run_match_transaction, run_rematch_waiting
from hausbuch.schemas.api import ConfirmAllocationsBody
from hausbuch.services import matching, review
from hausbuch.services.errors import RuleViolationError

pytestmark = pytest.mark.db

NAME = "Fernwelt Kommunikation GmbH"
BILL = "Kd-Nr. 4711, Rechnung"
PAYPAL = "PayPal Europe S.a.r.l. et Cie S.C.A"
PHONE = (
    "1040000000002 PP.2222.PP . Fernwelt Kommunikation GmbH, "
    "Ihr Einkauf bei Fernwelt Kommunikation GmbH"
)


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0], now=NOW)


@pytest.fixture
def private(world) -> Private:
    return Private(world)


def _confirm(world: World, tx, amount: str, category: str, **body):
    return world.cmd(
        review.allocate_transaction,
        tx,
        ConfirmAllocationsBody(allocation_set=_user_set(tx, amount, category), **body),
        iban_key=TEST_IBAN_KEY,
    )


def _view(world: World, tx):
    return world.query(
        lambda c: review.transaction_allocations(c, tx, iban_key=TEST_IBAN_KEY, today=NOW.date())
    )


def _too_broad_payee(world: World, private: Private) -> None:
    """Two Internet bills at 39,90 and the phone contract through PayPal at 12,50, confirmed
    without a rule: the payee's name is too broad."""
    for day in (3, 4):
        tx = private.line(date(2026, 9, day), "-39.90", name=NAME, purpose=BILL)
        _confirm(world, tx, "-39.90", "hh_internet", learn_rule=False)
    phone = private.line(date(2026, 9, 10), "-12.50", name=PAYPAL, purpose=PHONE)
    _confirm(world, phone, "-12.50", "hh_mobile_phone", learn_rule=False)


def test_the_panel_offers_the_narrower_rule_and_the_tick_learns_it(world, private):
    _too_broad_payee(world, private)
    line = private.line(date(2026, 11, 30), "-39.90", name=NAME, purpose=BILL)
    _propose(world, line, "-39.90", "hh_mobile_phone")  # the model's wrong guess
    waiting = private.line(date(2026, 10, 30), "-39.90", name=NAME, purpose=BILL)
    _propose(world, waiting, "-39.90", "hh_mobile_phone")
    other = private.line(date(2026, 10, 31), "-44.90", name=NAME, purpose=BILL)
    _propose(world, other, "-44.90", "hh_mobile_phone")

    view = _view(world, line)
    assert view.can_learn_rule is False and view.learn_rule_default is False
    offer = view.narrow_rule
    assert offer is not None
    assert (offer.payee, str(offer.amount), offer.category) == (NAME, "-39.90", "hh_internet")
    assert offer.waiting == 1  # `waiting`, not `other` (another amount)
    assert view.suggested_purpose_pattern is None  # the narrower rule replaces it

    # Without the narrower tick the name rule is still refused as before.
    with pytest.raises(RuleViolationError) as refused:
        _confirm(world, line, "-39.90", "hh_internet", learn_rule=True)
    assert refused.value.code == "rule.too_broad"

    result = _confirm(world, line, "-39.90", "hh_internet", learn_rule=True, same_amount_only=True)
    rule = result.rule
    assert rule is not None and rule.same_amount_only and rule.category == "hh_internet"
    assert rule.matcher.counterparty_iban_hmac is None
    assert rule.matcher.counterparty_name_pattern == "^FERNWELT KOMMUNIKATION GMBH"
    assert world.query(lambda c: len(c.execute(select(rule_table)).all())) == 1


def test_the_narrower_rule_refuses_an_answer_its_amount_contradicts(world, private):
    _too_broad_payee(world, private)
    line = private.line(date(2026, 11, 30), "-39.90", name=NAME, purpose=BILL)
    with pytest.raises(RuleViolationError) as refused:
        _confirm(world, line, "-39.90", "hh_mobile_phone", learn_rule=True, same_amount_only=True)
    assert refused.value.code == "rule.conflicts"
    assert world.query(lambda c: c.execute(select(rule_table)).all()) == []


def test_the_recheck_books_the_same_amount_only_and_keeps_confirmed_lines(
    world, private, app_engine, tmp_path
):
    _too_broad_payee(world, private)
    line = private.line(date(2026, 11, 30), "-39.90", name=NAME, purpose=BILL)
    same = private.line(date(2026, 10, 30), "-39.90", name=NAME, purpose=BILL)
    _propose(world, same, "-39.90", "hh_mobile_phone")
    other = private.line(date(2026, 10, 31), "-44.90", name=NAME, purpose=BILL)
    _propose(world, other, "-44.90", "hh_mobile_phone")
    phone = private.line(date(2026, 10, 10), "-12.50", name=PAYPAL, purpose=PHONE)
    _propose(world, phone, "-12.50", "hh_mobile_phone")
    result = _confirm(world, line, "-39.90", "hh_internet", learn_rule=True, same_amount_only=True)
    rule = result.rule
    assert rule is not None
    confirmed_before = {tx: _rows(world, tx) for tx in _confirmed_lines(world)}

    plans = run_rematch_waiting(
        _deps(app_engine, tmp_path, FakeModelClient()),  # any model request fails the test
        workspace_id=world.ws,
        trigger=f"rule:{rule.id}",
        attempt=0,
    )
    assert "written" in [p.outcome for p in plans]
    (row,) = _rows(world, same)
    assert (row.category, row.method, row.status) == ("hh_internet", "rule", "confirmed")
    for untouched in (other, phone):  # another amount keeps the model's proposal
        (row,) = _rows(world, untouched)
        assert (row.category, row.method, row.status) == ("hh_mobile_phone", "llm", "proposed")
    for tx, rows in confirmed_before.items():  # every confirmed line as it was
        assert _rows(world, tx) == rows


def test_a_new_line_is_booked_at_the_amount_and_left_alone_at_another(
    world, private, app_engine, tmp_path
):
    _too_broad_payee(world, private)
    line = private.line(date(2026, 11, 30), "-39.90", name=NAME, purpose=BILL)
    _confirm(world, line, "-39.90", "hh_internet", learn_rule=True, same_amount_only=True)

    deps = _deps(app_engine, tmp_path, FakeModelClient())
    nxt = private.line(date(2026, 12, 30), "-39.90", name=NAME, purpose=BILL)
    plan = run_match_transaction(deps, workspace_id=world.ws, transaction_id=nxt, attempt=0)
    assert (plan.outcome, plan.reason) == ("written", "routing.auto_confirm")
    (row,) = _rows(world, nxt)
    assert (row.category, row.method) == ("hh_internet", "rule")

    odd = private.line(date(2026, 12, 31), "-44.90", name=NAME, purpose=BILL)
    plan = run_match_transaction(
        deps, workspace_id=world.ws, transaction_id=odd, attempt=0, rematch=True
    )
    assert plan.reason == "routing.no_match" and _rows(world, odd) == []


def test_no_offer_when_the_amount_does_not_tell_the_kind_either(world, private):
    for day, category in ((3, "hh_internet"), (4, "hh_mobile_phone")):
        tx = private.line(date(2026, 9, day), "-39.90", name=NAME, purpose=BILL)
        _confirm(world, tx, "-39.90", category, learn_rule=False)
    line = private.line(date(2026, 11, 30), "-39.90", name=NAME, purpose=BILL)
    _propose(world, line, "-39.90", "hh_internet")
    view = _view(world, line)
    assert view.can_learn_rule is False and view.narrow_rule is None
    with pytest.raises(RuleViolationError) as refused:
        _confirm(world, line, "-39.90", "hh_internet", learn_rule=True, same_amount_only=True)
    assert refused.value.code == "rule.too_broad"


def _confirmed_lines(world: World):
    return world.query(
        lambda c: [
            line.transaction_id
            for positive in (False,)
            for line in matching._name_lines(c, positive)
            if line.confirmed
        ]
    )


PAYPAL_IBAN = "DE88100000000000003003"  # Bundesbank test bank code, an invented account
SHOP = "1040000000001 PP.1111.PP . Duftladen GmbH, Ihr Einkauf bei Duftladen GmbH"


def test_a_shops_rule_on_the_services_iban_leaves_a_nearer_amount_alone(
    world, private, app_engine, tmp_path
):
    """A payment service's direct debits carry its IBAN, so the narrower rule reads D49's
    IBAN history there (the shop's own lines). A waiting line at an amount nearer to the
    rule's than to the shop's other kind keeps the model's proposal: the rule proposes
    nothing at another amount (D450)."""
    for day, amount, category in ((3, "-24.99", "hh_drugstore"), (4, "-61.00", "hh_clothing")):
        tx = private.line(date(2026, 9, day), amount, name=PAYPAL, iban=PAYPAL_IBAN, purpose=SHOP)
        _confirm(world, tx, amount, category, learn_rule=False)
    line = private.line(date(2026, 11, 30), "-24.99", name=PAYPAL, iban=PAYPAL_IBAN, purpose=SHOP)
    same = private.line(date(2026, 10, 30), "-24.99", name=PAYPAL, iban=PAYPAL_IBAN, purpose=SHOP)
    _propose(world, same, "-24.99", "hh_clothing")
    near = private.line(date(2026, 10, 31), "-30.00", name=PAYPAL, iban=PAYPAL_IBAN, purpose=SHOP)
    _propose(world, near, "-30.00", "hh_clothing")

    offer = _view(world, line).narrow_rule
    assert offer is not None
    assert (offer.payee, offer.category, offer.waiting) == (
        "PayPal · Duftladen GmbH",
        "hh_drugstore",
        1,
    )
    result = _confirm(world, line, "-24.99", "hh_drugstore", learn_rule=True, same_amount_only=True)
    rule = result.rule
    assert rule is not None and rule.same_amount_only
    assert rule.matcher.counterparty_iban_hmac is None and rule.matcher.purpose_pattern

    run_rematch_waiting(
        _deps(app_engine, tmp_path, FakeModelClient()),
        workspace_id=world.ws,
        trigger=f"rule:{rule.id}",
        attempt=0,
    )
    (row,) = _rows(world, same)
    assert (row.category, row.method, row.status) == ("hh_drugstore", "rule", "confirmed")
    (row,) = _rows(world, near)
    assert (row.category, row.method, row.status) == ("hh_clothing", "llm", "proposed")
