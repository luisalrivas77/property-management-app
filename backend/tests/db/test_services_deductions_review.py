"""Phase 11 step 1, the review of 14 Dec 2026 on real rows (docs/phases/phase-11.md § As
built, review round): a decision follows its bank line across a re-booking (D679 (6)), a
private line booked as a cost of the flat is D161's alone (D679 (5)), a fact written from a
candidate covers nothing of D293's lines, and a taken-over telecom sum that grew is updated
by a new version of its fact (D679 (7)). Invented names, IBANs and amounts only."""

from datetime import date
from decimal import Decimal

import pytest
from db.matching_support import World
from db.test_services_deductions import TODAY, _book, _open, _overview
from db.test_services_private_matching import Private
from db.test_services_proposals import enqueued as enqueued  # noqa: F401
from db.test_services_proposals import job as job  # noqa: F401
from db.test_services_proposals_private_costs import _linked_bill, _private_line

from hausbuch.schemas.deductions import DismissBody
from hausbuch.schemas.employment import ReturnInputCreate
from hausbuch.schemas.property import OwnerCreate
from hausbuch.schemas.tax import TaxInputKind
from hausbuch.services import deductions, property_costs
from hausbuch.services.errors import ConflictError
from hausbuch.services.owners import create_owner
from hausbuch.services.return_inputs import (
    booked_input_proposals,
    create_input,
    list_return_inputs,
)
from hausbuch.services.tax import anlage_v_draft
from hausbuch.services.tax_inputs import list_tax_inputs

pytestmark = pytest.mark.db


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0])


@pytest.fixture
def private(world) -> Private:
    return Private(world)


@pytest.fixture
def owner(world):
    return world.cmd(create_owner, OwnerCreate(full_name="Person A")).id


def _laptop(world, private, owner):
    tx = private.line(date(2026, 3, 12), "-1299.00", name="Elektronikmarkt Muster")
    _book(world, tx, "-1299.00", "hh_electronics")
    (card,) = _open(world)
    assert card.deduction_key == "work_equipment"
    return tx, card


def test_a_rebooked_line_keeps_its_take_over(world, private, owner):
    """R1: a 1,299.00 laptop taken over as work equipment, the line re-booked to training:
    nothing open, the confirmed card stays, a second take-over is refused."""
    tx, card = _laptop(world, private, owner)
    value = card.proposal["value"] | {
        "professional_share": {"numerator": 1, "denominator": 1},
        "item_class": "computer",
    }
    world.cmd(
        create_input,
        ReturnInputCreate.model_validate(card.proposal | {"owner_id": str(owner), "value": value}),
    )
    _book(world, tx, "-1299.00", "hh_work_education")  # re-booked
    over = _overview(world)
    assert over.open == 0 and over.groups == []
    assert [(c.key, c.deduction_key, c.state) for c in over.confirmed] == [
        (card.key, "work_equipment", "confirmed")
    ]
    training_key = deductions.candidate_key(2026, "training", f"tx:{tx}")
    body = {
        "owner_id": str(owner),
        "kind": "training",
        "tax_year": 2026,
        "value": {"label": "Elektronikmarkt Muster", "amount": "1299.00"},
        "from_candidate": str(training_key),
    }
    with pytest.raises(ConflictError) as refused:
        world.cmd(create_input, ReturnInputCreate.model_validate(body))
    assert refused.value.constraint == deductions.CANDIDATE_STALE
    assert len(world.query(list_return_inputs)) == 1
    # Re-booked into a D293 code: D293 does not propose it again either.
    _book(world, tx, "-1299.00", "hh_donation")
    assert world.query(booked_input_proposals, 2026) == []


def test_a_dismissal_follows_the_line_and_reopen_undoes_it(world, private, owner):
    tx, card = _laptop(world, private, owner)
    world.cmd(deductions.dismiss_candidate, card.key, DismissBody(reason="private"))
    _book(world, tx, "-1299.00", "hh_work_education")
    over = _overview(world)
    assert over.open == 0
    assert [(c.key, c.state) for c in over.dismissed] == [(card.key, "dismissed")]
    world.cmd(deductions.reopen_candidate, card.key)
    (again,) = _open(world)
    assert again.deduction_key == "training" and again.key != card.key


def test_a_property_cost_line_is_d161s_alone(world, run, read, job, blob_store, enqueued):
    """R2: a private line booked hh_property_cost with its bill is no phase 11 candidate,
    before and after D161's card writes the cost once; the flat's costs stay 297.50."""
    doc, _ready = _linked_bill(world, run, job, blob_store, enqueued, b"%PDF review r2")
    tx = _private_line(world, date(2026, 6, 15), doc.id)
    assert _overview(world).counts == {}
    assert world.cmd(property_costs.record_proposed, tx)
    assert _overview(world).counts == {}
    rows = world.query(
        list_tax_inputs, world.property_id, tax_year=2026, kind=TaxInputKind.PRIVATE_COST
    )
    assert [r.value.amount for r in rows] == [Decimal("297.50")]
    draft = world.query(anlage_v_draft, world.property_id, tax_year=2026, today=TODAY)
    (total,) = [x.amount for x in draft.lines if x.key == "wk.total"]
    assert total == Decimal("297.50")


def test_a_property_cost_line_without_a_bill_is_no_candidate(world, private):
    tx = private.line(date(2026, 6, 15), "-84.20", name="Baumarkt Beispiel")
    _book(world, tx, "-84.20", "hh_property_cost", property_id=world.property_id)
    assert _overview(world).counts == {}


def test_a_candidate_fact_covers_none_of_d293s_lines(world, private, owner):
    """A 120 € gift found by its payee (booked hh_memberships) and taken over must not hide
    D293's 80 € proposal of another payee (booked hh_donation)."""
    gift = private.line(date(2026, 4, 2), "-120.00", name="UNICEF Deutschland")
    _book(world, gift, "-120.00", "hh_memberships")
    (card,) = _open(world)
    assert card.deduction_key == "donation"
    world.cmd(create_input, ReturnInputCreate.model_validate(card.proposal))
    shelter = private.line(date(2026, 5, 2), "-80.00", name="Tierheim Musterstadt e.V.")
    _book(world, shelter, "-80.00", "hh_donation")
    (proposal,) = world.query(booked_input_proposals, 2026)
    assert (proposal.payee, proposal.difference) == ("Tierheim Musterstadt e.V.", Decimal("80.00"))


def test_a_grown_telecom_sum_is_updated_by_a_new_version(world, private, owner):
    """R4: the telecom year taken over at one bill; a later bill makes it a to-do whose
    body supersedes the fact with the new sum; then it is confirmed again."""
    a = private.line(date(2026, 1, 3), "-65.00", name="Mobilfunk Muster")
    _book(world, a, "-65.00", "hh_mobile_phone")
    (card,) = _open(world)
    first = world.cmd(
        create_input, ReturnInputCreate.model_validate(card.proposal | {"owner_id": str(owner)})
    )
    b = private.line(date(2026, 2, 3), "-65.00", name="Mobilfunk Muster")
    _book(world, b, "-65.00", "hh_mobile_phone")
    (todo,) = _open(world)
    assert (todo.key, todo.state, todo.state_code) == (
        card.key,
        "needs_update",
        "deduction.sum_changed",
    )
    assert todo.proposal["supersedes_id"] == str(first.id)
    world.cmd(create_input, ReturnInputCreate.model_validate(todo.proposal))
    over = _overview(world)
    assert over.open == 0 and [c.state for c in over.confirmed] == ["confirmed"]
    (row,) = world.query(list_return_inputs)
    assert row.value.bills_year == Decimal("130.00")


def test_a_per_payee_fact_keeps_covering_its_lines_after_a_rebooking(world, private, owner):
    """A mini-job's per-payee candidate taken over, its line re-booked into D293's household
    services code: the fact still covers it, so D293 proposes nothing (no second claim)."""
    tx = private.line(date(2026, 3, 15), "-120.00", name="Minijob-Zentrale")
    _book(world, tx, "-120.00", "hh_other")
    (card,) = _open(world)
    assert card.deduction_key == "services_minijob"
    value = card.proposal["value"] | {"labour_cost": "120.00"}
    world.cmd(create_input, ReturnInputCreate.model_validate(card.proposal | {"value": value}))
    _book(world, tx, "-120.00", "hh_household_services")
    assert world.query(booked_input_proposals, 2026) == []


def test_rebooked_decided_payee_transaction_to_retail_stays_decided(world, private, owner):
    """Finding 3: transactions that belonged to a confirmed or dismissed `payee:` group stay
    decided if re-booked to `hh_online_shopping`, while brand-new retail transactions stay open."""
    from hausbuch.schemas.deductions import ManualCandidateBody

    # 1. Single-tx confirmed `payee:` group re-booked to `hh_online_shopping` stays confirmed
    solo = private.line(date(2026, 1, 5), "-250.00", name="CloudHost Solo GmbH")
    _book(world, solo, "-250.00", "hh_software")
    (solo_card,) = _open(world)
    solo_val = solo_card.proposal["value"] | {
        "item_class": "subscription",
        "professional_share": {"numerator": 100, "denominator": 100},
    }
    world.cmd(
        create_input,
        ReturnInputCreate.model_validate(
            solo_card.proposal | {"owner_id": str(owner), "value": solo_val}
        ),
    )
    _book(world, solo, "-250.00", "hh_online_shopping")
    solo_over = _overview(world)
    assert solo_over.open == 0 and [c.key for c in solo_over.confirmed] == [solo_card.key]

    # 2. Multi-tx confirmed `payee:` group: re-booking one tx does not open a `tx:` card
    c1 = private.line(date(2026, 1, 10), "-250.00", name="CloudHosting Muster GmbH")
    c2 = private.line(date(2026, 2, 10), "-20.00", name="CloudHosting Muster GmbH")
    _book(world, c1, "-250.00", "hh_software")
    _book(world, c2, "-20.00", "hh_software")
    (cloud_card,) = _open(world)
    assert cloud_card.paid == Decimal("270.00")
    val = cloud_card.proposal["value"] | {
        "item_class": "subscription",
        "professional_share": {"numerator": 100, "denominator": 100},
    }
    world.cmd(
        create_input,
        ReturnInputCreate.model_validate(
            cloud_card.proposal | {"owner_id": str(owner), "value": val}
        ),
    )
    _book(world, c1, "-250.00", "hh_online_shopping")
    assert all(all(s.transaction_id != c1 for s in c.sources) for c in _open(world))

    # 3. Dismissed `payee:` group (`Amazon`), single tx originally in `hh_cloud` / manual
    # `hh_other`, then re-booked to `hh_online_shopping`, stays dismissed
    a1 = private.line(date(2026, 3, 10), "-250.00", name="Amazon EU")
    _book(world, a1, "-250.00", "hh_cloud")
    a_man = private.line(date(2026, 3, 15), "-49.00", name="Amazon Business")
    _book(world, a_man, "-49.00", "hh_other")
    amz_card = next(c for c in _open(world) if c.payee == "Amazon EU")
    world.cmd(deductions.dismiss_candidate, amz_card.key, DismissBody(reason="private"))
    manual_card = world.cmd(
        deductions.create_manual_candidate,
        ManualCandidateBody(transaction_id=a_man, deduction_key="work_equipment"),
    )
    world.cmd(deductions.dismiss_candidate, manual_card.key, DismissBody(reason="private"))

    _book(world, a1, "-250.00", "hh_online_shopping")
    _book(world, a_man, "-49.00", "hh_online_shopping")
    over = _overview(world)
    assert not [c for c in _open(world) if any(s.transaction_id in (a1, a_man) for s in c.sources)]
    assert amz_card.key in {c.key for c in over.dismissed}
    assert manual_card.key in {c.key for c in over.dismissed}

    # Re-trying manual candidate on re-booked dismissed tx raises 409 without orphan rows
    with pytest.raises(ConflictError) as refused:
        world.cmd(
            deductions.create_manual_candidate,
            ManualCandidateBody(transaction_id=a_man, deduction_key="work_equipment"),
        )
    assert refused.value.constraint == deductions.CANDIDATE_STALE

    # 4. Brand-new future `hh_online_shopping` purchase at Amazon opens normally!
    a_new = private.line(date(2026, 4, 20), "-250.00", name="Amazon EU")
    _book(world, a_new, "-250.00", "hh_online_shopping")
    new_cards = [c for c in _open(world) if any(s.transaction_id == a_new for s in c.sources)]
    assert len(new_cards) == 1
    assert (new_cards[0].paid, new_cards[0].deduction_key) == (
        Decimal("250.00"),
        "work_equipment",
    )


def test_create_manual_candidate_offset_by_variant_refund_returns_conflict(world, private, owner):
    """Finding 3: manually marking a debit that is fully offset by a refund on a variant
    spelling of the same company returns 409 ConflictError (rolling back cleanly) instead of 500."""
    from sqlalchemy import select

    from hausbuch.db.session import workspace_transaction
    from hausbuch.db.tables import deduction_candidate as candidate_table
    from hausbuch.schemas.deductions import ManualCandidateBody

    refund = private.line(
        date(2026, 7, 17),
        "25.00",
        name="HELIUS.DEV",
    )
    _book(world, refund, "25.00", "hh_cloud")
    debit = private.line(
        date(2026, 7, 20),
        "-20.00",
        name="HELIUS",
    )
    _book(world, debit, "-20.00", "hh_other")

    with pytest.raises(ConflictError) as refused:
        world.cmd(
            deductions.create_manual_candidate,
            ManualCandidateBody(transaction_id=debit, deduction_key="work_equipment"),
        )
    assert refused.value.constraint == deductions.CANDIDATE_STALE
    with workspace_transaction(world.engine, world.ws) as conn:
        rows = conn.execute(select(candidate_table)).all()
    assert rows == []


def test_create_manual_candidate_reopens_dismissed_tx_rebooked_into_grouped_company(
    world, private, owner
):
    """When a transaction was dismissed as a single `tx:` retail purchase and later re-booked
    into a grouped `per_payee` category (`hh_software`), calling `create_manual_candidate`
    reopens it into the company group cleanly instead of crashing with AssertionError."""
    from hausbuch.schemas.deductions import ManualCandidateBody

    tx = private.line(date(2026, 5, 10), "-200.00", name="DevSuite Pro GmbH")
    _book(world, tx, "-200.00", "hh_online_shopping")
    (retail_card,) = _open(world)
    world.cmd(deductions.dismiss_candidate, retail_card.key, DismissBody(reason="private"))

    # Re-book into `hh_software` (grouped `per_payee`) and reopen via manual marking.
    _book(world, tx, "-200.00", "hh_software")
    reopened = world.cmd(
        deductions.create_manual_candidate,
        ManualCandidateBody(transaction_id=tx, deduction_key="work_equipment"),
    )
    assert reopened.state == "needs_input"
    assert reopened.paid == Decimal("200.00")
    assert [s.transaction_id for s in reopened.sources] == [tx]
    assert reopened.key != retail_card.key

    # If the target company group itself is already dismissed, reopening rolls back with 409.
    tx2 = private.line(date(2026, 6, 10), "-180.00", name="DevSuite Pro GmbH")
    _book(world, tx2, "-180.00", "hh_online_shopping")
    card_tx2 = next(c for c in _open(world) if any(s.transaction_id == tx2 for s in c.sources))
    world.cmd(deductions.dismiss_candidate, card_tx2.key, DismissBody(reason="private"))
    world.cmd(deductions.dismiss_candidate, reopened.key, DismissBody(reason="private"))
    _book(world, tx2, "-180.00", "hh_software")
    with pytest.raises(ConflictError) as refused:
        world.cmd(
            deductions.create_manual_candidate,
            ManualCandidateBody(transaction_id=tx2, deduction_key="work_equipment"),
        )
    assert refused.value.constraint == deductions.CANDIDATE_STALE
