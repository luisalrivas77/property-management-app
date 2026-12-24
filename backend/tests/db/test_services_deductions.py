"""Phase 11 step 1 (docs/phases/phase-11.md §7–§11, D678, D679): the deduction read on real
rows, taking a candidate over through the existing create routes' services with
`from_candidate`, link, dismiss, reopen, and D293's dismissal. No double counting: a candidate
taken over once is refused the second time, a line D293 proposes is never a candidate, a
card's settlement never is. Invented names, IBANs and amounts only."""

from datetime import date
from decimal import Decimal

import pytest
from db.matching_support import World
from db.test_services_private_matching import Private
from sqlalchemy import func, select

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import deduction_candidate as candidate_table
from hausbuch.db.tables import event as event_table
from hausbuch.db.tables import return_input as return_input_table
from hausbuch.schemas.allocation import AllocationDraft, AllocationMethod, AllocationSet
from hausbuch.schemas.deductions import DismissBody, DismissBookedBody, LinkBody
from hausbuch.schemas.employment import ReturnInputCreate
from hausbuch.schemas.property import OwnerCreate
from hausbuch.schemas.tax import TaxInputCreate
from hausbuch.services import allocations, deductions
from hausbuch.services.errors import ConflictError
from hausbuch.services.owners import create_owner
from hausbuch.services.return_inputs import booked_input_proposals, create_input
from hausbuch.services.tax_inputs import create_tax_input

pytestmark = pytest.mark.db

TODAY = date(2026, 12, 14)
INSURER_IBAN = "DE89370400440532013000"


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0])


@pytest.fixture
def private(world) -> Private:
    return Private(world)


@pytest.fixture
def owner(world):
    return world.cmd(create_owner, OwnerCreate(full_name="Person A")).id


def _book(world, tx, amount: str, category: str, property_id=None):
    part = {"amount": Decimal(amount), "category": category}
    if property_id is not None:
        part["property_id"] = property_id
    world.cmd(
        allocations.record_set,
        AllocationSet(
            transaction_id=tx,
            allocations=[AllocationDraft(**part)],
            method=AllocationMethod.USER,
            confidence=Decimal("1.000"),
        ),
        confirm=True,
        auto=False,
    )


def _overview(world):
    return world.query(deductions.deduction_overview, 2026, today=TODAY)


def _open(world):
    return [c for g in _overview(world).groups for c in g.cards]


def _count(world, table) -> int:
    with workspace_transaction(world.engine, world.ws) as conn:
        return conn.execute(select(func.count()).select_from(table)).scalar_one()


def _training(world, private, owner):
    tx = private.line(date(2026, 3, 2), "-250.00", name="Lernplattform Muster")
    _book(world, tx, "-250.00", "hh_work_education")
    (card,) = _open(world)
    assert (card.deduction_key, card.state) == ("training", "needs_input")
    assert card.missing == ["owner_id"]  # a private account without an owner of record
    body = ReturnInputCreate.model_validate(card.proposal | {"owner_id": str(owner)})
    return tx, card, body


def test_a_candidate_taken_over_once_is_refused_the_second_time(world, private, owner):
    _, card, body = _training(world, private, owner)
    assert body.from_candidate == card.key
    created = world.cmd(create_input, body)
    over = _overview(world)
    assert [c.key for c in over.confirmed] == [card.key]
    assert over.confirmed[0].return_input_id == created.id
    assert over.open == 0
    rows = _count(world, return_input_table)
    with pytest.raises(ConflictError) as refused:
        world.cmd(create_input, body)
    assert refused.value.constraint == deductions.CANDIDATE_STALE
    assert _count(world, return_input_table) == rows
    # A row typed by hand (no from_candidate) is not checked, as before.
    with workspace_transaction(world.engine, world.ws) as conn:
        types = conn.execute(
            select(event_table.c.type).where(event_table.c.entity_type == "deduction")
        ).scalars()
        assert list(types) == ["deduction.confirmed"]


def test_a_withdrawn_fact_opens_its_candidate_again(world, private, owner):
    _, card, body = _training(world, private, owner)
    created = world.cmd(create_input, body)
    withdraw = body.model_dump(mode="json", exclude={"from_candidate"}) | {
        "supersedes_id": str(created.id),
        "withdrawn": True,
    }
    world.cmd(create_input, ReturnInputCreate.model_validate(withdraw))
    (again,) = _open(world)
    assert (again.key, again.state) == (card.key, "needs_input")


def test_dismiss_reopen_and_link(world, private, owner):
    _, card, body = _training(world, private, owner)
    world.cmd(deductions.dismiss_candidate, card.key, DismissBody(reason="private"))
    over = _overview(world)
    assert over.groups == [] and [c.key for c in over.dismissed] == [card.key]
    with pytest.raises(ConflictError):
        world.cmd(deductions.dismiss_candidate, card.key, DismissBody(reason="private"))
    world.cmd(deductions.reopen_candidate, card.key)
    assert [c.key for c in _open(world)] == [card.key]
    with pytest.raises(ConflictError):
        world.cmd(deductions.reopen_candidate, card.key)

    # „Ja, ist schon drin“: a row typed by hand with the same amount.
    typed = body.model_dump(mode="json", exclude={"from_candidate"})
    hand = world.cmd(create_input, ReturnInputCreate.model_validate(typed))
    (maybe,) = _open(world)
    assert (maybe.state, maybe.maybe_covered_by) == ("maybe_covered", [hand.id])
    rows = _count(world, return_input_table)
    linked = world.cmd(deductions.link_candidate, card.key, LinkBody(return_input_id=hand.id))
    assert linked.state == "linked"
    assert _count(world, return_input_table) == rows  # a link writes no fact
    assert _open(world) == []
    assert _count(world, candidate_table) == 3  # dismissed, open, linked: rows, never updates


def test_a_line_rebooked_to_a_d293_code_is_no_candidate_and_its_proposal_can_be_dismissed(
    world, private, owner
):
    tx = private.line(date(2026, 4, 2), "-120.00", name="Kinderhilfe Muster e.V.")
    _book(world, tx, "-120.00", "hh_work_education")
    assert [c.deduction_key for c in _open(world)] == ["training"]
    _book(world, tx, "-120.00", "hh_donation")  # re-booked
    assert _open(world) == []  # D679 (1): D293 proposes it, never this list
    (proposal,) = world.query(booked_input_proposals, 2026)
    assert proposal.difference == Decimal("120.00")

    stale = DismissBookedBody(
        group="donation", dismiss_key=proposal.dismiss_key, amount=Decimal("1.00")
    )
    with pytest.raises(ConflictError):
        world.cmd(deductions.dismiss_booked, 2026, stale)
    dismissed = world.cmd(
        deductions.dismiss_booked,
        2026,
        DismissBookedBody(
            group="donation", dismiss_key=proposal.dismiss_key, amount=Decimal("120.00")
        ),
    )
    assert world.query(booked_input_proposals, 2026) == []
    # A second gift to the same payee: the proposal returns with the new part only.
    tx2 = private.line(date(2026, 9, 2), "-60.00", name="Kinderhilfe Muster e.V.")
    _book(world, tx2, "-60.00", "hh_donation")
    (back,) = world.query(booked_input_proposals, 2026)
    assert back.difference == Decimal("60.00")
    assert back.payload["value"]["amount"] == "60.00"
    world.cmd(deductions.reopen_candidate, dismissed.candidate_key)
    (whole,) = world.query(booked_input_proposals, 2026)
    assert whole.difference == Decimal("180.00")


def test_a_card_settlement_is_never_a_candidate(world, private):
    tx = private.line(date(2026, 4, 30), "-2140.55", name="Kreditkartenabrechnung")
    _book(world, tx, "-2140.55", "hh_credit_card")
    assert _overview(world).counts == {}


def test_a_rental_payee_paid_privately_becomes_a_private_cost_once(world, private):
    rental = world.line(
        date(2026, 2, 1), "-310.00", name="Gebäudeversicherung Nord AG", iban=INSURER_IBAN
    )
    _book(world, rental, "-310.00", "insurance", property_id=world.property_id)
    paid = private.line(
        date(2026, 5, 10), "-142.80", name="Gebaeudeversicherung Nord", iban=INSURER_IBAN
    )
    _book(world, paid, "-142.80", "hh_other")
    (card,) = _open(world)
    assert (card.deduction_key, card.state, card.missing) == (
        "rental_private_cost",
        "needs_input",
        ["cost_class"],
    )
    body = card.proposal | {"value": card.proposal["value"] | {"cost_class": "other"}}
    data = TaxInputCreate.model_validate(body)
    world.cmd(create_tax_input, world.property_id, data)
    over = _overview(world)
    assert [c.key for c in over.confirmed] == [card.key] and over.open == 0
    with pytest.raises(ConflictError) as refused:
        world.cmd(create_tax_input, world.property_id, data)
    assert refused.value.constraint == deductions.CANDIDATE_STALE


def test_two_insurers_join_one_yearly_row(world, private, owner):
    a = private.line(date(2026, 1, 2), "-96.00", name="Haftpflicht Muster Versicherung AG")
    b = private.line(date(2026, 1, 5), "-54.30", name="Kfz Versicherung Beispiel")
    _book(world, a, "-96.00", "hh_ins_liability_contents")
    _book(world, b, "-54.30", "hh_ins_car")
    cards = {c.payee: c for c in _open(world)}
    for payee, kind in (
        ("Haftpflicht Muster Versicherung AG", "liability"),
        ("Kfz Versicherung Beispiel", "car_liability"),
    ):
        card = cards[payee]
        value = card.proposal["value"]
        value["items"][0]["insurance_type"] = kind
        body = card.proposal | {"owner_id": str(owner), "value": value}
        world.cmd(create_input, ReturnInputCreate.model_validate(body))
    rows = [r for r in world.query(lambda c: c.execute(select(return_input_table)).all())]
    current = [r for r in rows if not any(o.supersedes_id == r.id for o in rows)]
    (row,) = [r for r in current if r.kind == "other_insurance"]
    assert row.value["amount"] == "150.30"
    assert len(row.value["items"]) == 2
    assert {c.state for c in _overview(world).confirmed} == {"confirmed"}
    assert len(_overview(world).confirmed) == 2


def test_rental_lines_only_of_the_two_kinds(world):
    counted = world.line(date(2026, 3, 1), "-480.00", name="Installateur Muster")
    _book(world, counted, "-480.00", "repairs", property_id=world.property_id)
    assert _open(world) == []
    other = world.line(date(2026, 9, 12), "-64.90", name="Baumarkt Beispiel")
    _book(world, other, "-64.90", "other_expense", property_id=world.property_id)
    (card,) = _open(world)
    assert (card.deduction_key, card.target, card.proposal) == ("rental_uncounted", "rebook", None)


def test_scan_holds_the_private_lines_back_while_the_switch_is_off(world, private):
    tx = private.line(date(2026, 3, 2), "-34.90", name="Versandhaus Beispiel")
    _book(world, tx, "-34.90", "hh_online_shopping")
    answer = world.cmd(deductions.scan, 2026)
    assert (answer.queued, answer.held_back) == (0, 1)
    over = _overview(world)
    assert (over.ai_private_active, over.held_back) == (False, 1)


def test_a_corrected_fact_keeps_its_candidate_taken(world, private, owner):
    """D679 (4): only a withdrawal opens the candidate again; a correction (a new row that
    supersedes the fact with another amount) keeps it confirmed, so it is not proposed a
    second time and counted twice."""
    _, card, body = _training(world, private, owner)
    created = world.cmd(create_input, body)
    corrected = body.model_dump(mode="json", exclude={"from_candidate"})
    corrected["value"]["amount"] = "199.00"
    world.cmd(
        create_input,
        ReturnInputCreate.model_validate(corrected | {"supersedes_id": str(created.id)}),
    )
    over = _overview(world)
    assert over.groups == [] and [c.key for c in over.confirmed] == [card.key]
    with pytest.raises(ConflictError):
        world.cmd(create_input, body)


def test_an_insurer_linked_to_a_typed_total_stays_linked_after_another_joins(world, private, owner):
    """The typed sum without items (420.00) holds insurer A („Ja, ist schon drin“: link);
    taking insurer B over supersedes that row with the sum kept as an item `other` and B's
    item. A stays linked: its fact was corrected, not withdrawn."""
    world.cmd(
        create_input,
        ReturnInputCreate.model_validate(
            {
                "owner_id": str(owner),
                "kind": "other_insurance",
                "tax_year": 2026,
                "value": {"amount": "420.00"},
            }
        ),
    )
    a = private.line(date(2026, 1, 2), "-96.00", name="Haftpflicht Muster Versicherung AG")
    b = private.line(date(2026, 1, 5), "-54.30", name="Kfz Versicherung Beispiel")
    _book(world, a, "-96.00", "hh_ins_liability_contents")
    _book(world, b, "-54.30", "hh_ins_car")
    cards = {c.payee: c for c in _open(world)}
    assert {c.state for c in cards.values()} == {"maybe_covered"}
    typed = cards["Haftpflicht Muster Versicherung AG"].maybe_covered_by[0]
    world.cmd(
        deductions.link_candidate,
        cards["Haftpflicht Muster Versicherung AG"].key,
        LinkBody(return_input_id=typed),
    )
    other = cards["Kfz Versicherung Beispiel"]
    value = other.proposal["value"]
    value["items"][0]["insurance_type"] = "car_liability"
    world.cmd(
        create_input,
        ReturnInputCreate.model_validate(other.proposal | {"owner_id": str(owner), "value": value}),
    )
    over = _overview(world)
    assert over.groups == []
    assert sorted(c.state for c in over.confirmed) == ["confirmed", "linked"]


def test_abbreviated_insurer_payments_group_and_warn_cap_likely_full_from_salary(
    world, private, owner
):
    from sqlalchemy import insert

    from hausbuch.db.tables import account_ownership as ownership_table
    from hausbuch.schemas.deductions import PreviewBody

    with workspace_transaction(world.engine, world.ws) as conn:
        conn.execute(
            insert(ownership_table).values(
                workspace_id=world.ws,
                account_id=private.account_id,
                owner_id=owner,
                share_numerator=1,
                share_denominator=1,
                effective_from=date(2026, 1, 1),
            )
        )
    for month in range(1, 13):
        sal = private.line(date(2026, month, 28), "2500.00", name="Arbeitgeber GmbH")
        _book(world, sal, "2500.00", "hh_salary")
        ins_name = "Volkswagen Autovers. AG" if month <= 6 else "VOLKSWAGEN AUTOVERSICHERUNG AG"
        ins = private.line(date(2026, month, 5), "-50.00", name=ins_name, iban=INSURER_IBAN)
        _book(world, ins, "-50.00", "hh_ins_car")

    (card,) = _open(world)
    assert card.deduction_key == "other_insurance"
    assert len(card.sources) == 12
    assert card.paid == Decimal("600.00")
    assert card.state == "needs_input"
    assert card.effect_code == "deduction.cap_likely_full"
    assert card.effect is None
    assert card.room_left is None

    preview = world.query(
        deductions.preview_candidate,
        2026,
        card.key,
        PreviewBody(
            value={
                "items": [
                    {
                        "amount": "600.00",
                        "candidate_id": str(card.key),
                        "insurance_type": "car_liability",
                    }
                ]
            }
        ),
        today=TODAY,
    )
    assert preview.state == "ready"
    assert preview.effect_code == "deduction.cap_likely_full"
    assert preview.effect is None
    assert preview.room_left is None
