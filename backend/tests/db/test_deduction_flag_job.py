"""Phase 11 step 3 (docs/phases/phase-11.md §6.2, §7, D676, D677, D684): the model flag job on
real rows with the fake model client. With the switch „Private Konten mit KI zuordnen“ off
nothing is sent, recorded, marked or queued; with it on, only private lines code left alone go,
each once per catalogue version, with the fields D168 allows; a kept flag is an open candidate
found by the model that the decision rule decides as code's, and that a person takes over
through the existing route. Invented names, IBANs and amounts only."""

import dataclasses
import json
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from db.matching_support import World
from db.test_services_private_matching import OWNER_A, Private
from db.test_services_private_matching import _deps as _matching_deps
from sqlalchemy import func, select, text

from hausbuch.ai.client import ModelCallError
from hausbuch.ai.fake import FakeModelClient, text_response
from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import ai_call as ai_call_table
from hausbuch.db.tables import deduction_candidate as candidate_table
from hausbuch.db.tables import deduction_scan as scan_table
from hausbuch.db.tables import event as event_table
from hausbuch.jobs import deduction_flag
from hausbuch.jobs.deduction_flag import run_flag
from hausbuch.jobs.enqueue import FLAG_TASK
from hausbuch.schemas.allocation import AllocationDraft, AllocationMethod, AllocationSet
from hausbuch.schemas.employment import ReturnInputCreate
from hausbuch.schemas.property import OwnerCreate
from hausbuch.services import allocations, deductions, workspace_settings
from hausbuch.services.owners import create_owner
from hausbuch.services.return_inputs import create_input

pytestmark = pytest.mark.db

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
TODAY = date(2026, 12, 14)
BOOK = "Fachverlag Muster"
FIELDS = {
    "line",
    "counterparty_name",
    "purpose",
    "booking_text",
    "amount",
    "booking_date",
    "account_kind",
    "category",
}


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0], now=NOW)


@pytest.fixture
def private(world) -> Private:
    return Private(world)


@pytest.fixture(autouse=True)
def _no_flag_jobs(app_engine):
    def clear():
        with app_engine.begin() as conn:
            conn.execute(
                text("DELETE FROM procrastinate_jobs WHERE task_name = :t"), {"t": FLAG_TASK}
            )

    clear()
    yield
    clear()


def _deps(app_engine, tmp_path, client):
    return dataclasses.replace(_matching_deps(app_engine, tmp_path, client), clock=lambda: NOW)


def _consent(world: World, on: bool = True) -> None:
    world.cmd(workspace_settings.update_settings, ai_private_accounts=on, actor=OWNER_A)


def _book(world, tx, amount: str, category: str) -> None:
    world.cmd(
        allocations.record_set,
        AllocationSet(
            transaction_id=tx,
            allocations=[AllocationDraft(amount=Decimal(amount), category=category)],
            method=AllocationMethod.USER,
            confidence=Decimal("1.000"),
        ),
        confirm=True,
        auto=False,
    )


def _lines(world, private) -> dict[str, object]:
    """A book for work (left to the model), groceries (never), a donation (D293's), a
    laptop (code's), and a rental-account line (never sent by this job)."""
    out = {}
    for label, day, amount, name, purpose, code in [
        ("book", 3, "-34.90", BOOK, "Rechnung 77 Kommentar Arbeitsrecht DE89370400440532013000",
         "hh_online_shopping"),
        ("groceries", 4, "-64.12", "Markt Beispiel", "Einkauf", "hh_groceries"),
        ("donation", 5, "-50.00", "Hilfswerk Beispiel", "Spende", "hh_donation"),
        ("laptop", 6, "-1299.00", "Elektronik Muster", "Notebook", "hh_electronics"),
    ]:  # fmt: skip
        tx = private.line(date(2026, 3, day), amount, name=name, purpose=purpose)
        _book(world, tx, amount, code)
        out[label] = tx
    rental = world.line(date(2026, 3, 7), "-64.90", name="Baumarkt Beispiel")
    _book(world, rental, "-64.90", "other_expense")
    out["rental"] = rental
    return out


def _flags(*entries) -> object:
    return text_response(json.dumps({"flags": list(entries)}))


def _book_flag(confidence="0.9", **over) -> dict:
    return {
        "line": 1,
        "kind": "work_equipment",
        "cited_text": "Kommentar Arbeitsrecht",
        "reason_de": "Fachbuch: kann ein Arbeitsmittel sein.",
        "confidence": confidence,
        "amount": "34.90",  # dropped: a figure never comes from the model
    } | over


def _count(world, table, *where) -> int:
    with workspace_transaction(world.engine, world.ws) as conn:
        query = select(func.count()).select_from(table)
        for w in where:
            query = query.where(w)
        return conn.execute(query).scalar_one()


def _queued(world) -> int:
    with world.engine.begin() as conn:
        return conn.execute(
            text(
                "SELECT count(*) FROM procrastinate_jobs WHERE task_name = :t"
                " AND args->>'workspace_id' = :w"
            ),
            {"t": FLAG_TASK, "w": str(world.ws)},
        ).scalar_one()


def _sent_lines(client: FakeModelClient) -> list[list[dict]]:
    out = []
    for request in client.requests:
        body = request.content[0]["text"]
        data = json.loads(body.split("\n", 1)[1].rsplit("\n", 1)[0])
        out.append(data["lines"])
    return out


def _overview(world):
    return world.query(deductions.deduction_overview, 2026, today=TODAY)


def test_with_the_switch_off_nothing_is_sent_recorded_marked_or_queued(
    world, private, app_engine, tmp_path
):
    _lines(world, private)
    assert _queued(world) == 0  # the confirmations queued nothing
    client = FakeModelClient()
    assert run_flag(_deps(app_engine, tmp_path, client), workspace_id=world.ws).sent == 0
    assert client.requests == []
    assert _count(world, ai_call_table) == 0
    assert _count(world, scan_table) == 0
    assert _count(world, candidate_table) == 0
    answer = world.cmd(deductions.scan, 2026)
    assert (answer.queued, answer.held_back) == (0, 1)
    assert _queued(world) == 0
    over = _overview(world)
    assert (over.ai_private_active, over.held_back) == (False, 1)


def test_a_flag_is_an_open_candidate_the_rule_decides_and_a_person_takes_over(
    world, private, app_engine, tmp_path
):
    _consent(world)
    lines = _lines(world, private)
    assert _queued(world) == 1  # after the import's confirmations, once per workspace
    client = FakeModelClient([_flags(_book_flag())])
    result = run_flag(_deps(app_engine, tmp_path, client), workspace_id=world.ws)
    assert (result.sent, result.flagged, result.stopped) == (1, 1, False)

    # Only the book went, with exactly D168's fields, its IBAN scrubbed.
    ((sent,),) = _sent_lines(client)
    assert set(sent) == FIELDS
    assert sent["counterparty_name"] == BOOK and sent["amount"] == "-34.90"
    assert "DE89" not in sent["purpose"] and "[IBAN]" in sent["purpose"]
    assert sent["account_kind"] == "bank_current" and sent["category"] == "hh_online_shopping"
    (request,) = client.requests
    assert request.job.value == "flag_deductions"

    with workspace_transaction(world.engine, world.ws) as conn:
        call = conn.execute(select(ai_call_table)).one()
        row = conn.execute(select(candidate_table)).one()
        events = conn.execute(
            select(event_table.c.type, event_table.c.payload).where(
                event_table.c.entity_type == "deduction"
            )
        ).all()
        marks = conn.execute(select(scan_table.c.transaction_id)).scalars().all()
    assert call.job == "flag_deductions" and call.transaction_id is None
    assert call.output == {
        "tax_year": 2026,
        "catalogue_version": "2026.1",
        "lines": 1,
        "flagged": 1,
        "marked": True,
    }
    assert (row.found_by, row.status, row.transaction_id) == ("model", "open", lines["book"])
    assert row.reason == {
        "text": "Fachbuch: kann ein Arbeitsmittel sein.",
        "cited_text": "Kommentar Arbeitsrecht",
        "confidence": "0.9",
        "provenance_id": str(call.id),
    }
    assert [e.type for e in events] == ["deduction.found"]
    assert "Arbeitsrecht" not in json.dumps(events[0].payload)  # ids and codes only
    assert marks == [lines["book"]]

    # Never twice: a second run sends nothing (the fake would refuse a request).
    assert run_flag(_deps(app_engine, tmp_path, FakeModelClient()), workspace_id=world.ws).sent == 0

    # The rule decides it as code's: the line's amount, the person's share asked.
    over = _overview(world)
    (card,) = [c for g in over.groups for c in g.cards if c.found_by == "model"]
    assert (card.deduction_key, card.state, card.paid) == (
        "work_equipment",
        "needs_input",
        Decimal("34.90"),
    )
    assert card.reason["cited_text"] == "Kommentar Arbeitsrecht"
    assert card.proposal["value"]["gross"] == "34.90"
    assert over.held_back == 0
    owner = world.cmd(create_owner, OwnerCreate(full_name="Person A")).id
    proposal = card.proposal | {"owner_id": str(owner)}
    proposal["value"] = proposal["value"] | {
        "professional_share": {"numerator": 1, "denominator": 1},
        "item_class": "computer",
    }
    created = world.cmd(create_input, ReturnInputCreate.model_validate(proposal))
    over = _overview(world)
    assert [(c.key, c.found_by, c.return_input_id) for c in over.confirmed] == [
        (card.key, "model", created.id)
    ]
    with workspace_transaction(world.engine, world.ws) as conn:
        found_by = conn.execute(select(candidate_table.c.found_by)).scalars().all()
    assert found_by == ["model", "model"]


def test_a_dropped_answer_still_marks_its_line(world, private, app_engine, tmp_path):
    _consent(world)
    _lines(world, private)
    client = FakeModelClient([_flags(_book_flag(confidence="0.4"))])
    result = run_flag(_deps(app_engine, tmp_path, client), workspace_id=world.ws)
    assert (result.sent, result.flagged) == (1, 0)
    assert _count(world, candidate_table) == 0
    assert _count(world, scan_table) == 1


@pytest.mark.parametrize("retryable", [True, False])
def test_a_failed_call(world, private, app_engine, tmp_path, retryable):
    """A failed call, retryable or not, marks nothing and ends the run: the next run sends the
    line again (a request the provider refuses by its shape must not retire the lines unread)."""
    _consent(world)
    _lines(world, private)
    failure = ModelCallError(retryable=retryable, status=529 if retryable else 400)
    result = run_flag(
        _deps(app_engine, tmp_path, FakeModelClient([failure])), workspace_id=world.ws
    )
    assert (result.failed, result.stopped) == (1, True)
    assert _count(world, ai_call_table, ai_call_table.c.job == "flag_deductions") == 1
    assert _count(world, scan_table) == 0
    again = FakeModelClient([_flags()])
    sent = run_flag(_deps(app_engine, tmp_path, again), workspace_id=world.ws).sent
    assert sent == 1


def test_unparsable_answer_and_max_tokens_stop(world, private, app_engine, tmp_path):
    _consent(world)
    _lines(world, private)
    cut = text_response('{"flags": [', stop_reason="max_tokens")
    result = run_flag(_deps(app_engine, tmp_path, FakeModelClient([cut])), workspace_id=world.ws)
    assert (result.refused, result.stopped) == (1, True)
    assert _count(world, scan_table) == 0  # cut short: sent again
    broken = text_response("kein JSON")
    result = run_flag(_deps(app_engine, tmp_path, FakeModelClient([broken])), workspace_id=world.ws)
    assert (result.refused, result.stopped) == (1, False)
    assert _count(world, scan_table) == 1  # refused: marked, never sent twice
    with workspace_transaction(world.engine, world.ws) as conn:
        codes = conn.execute(select(ai_call_table.c.error_code)).scalars().all()
    assert codes == ["ai.output_invalid", "ai.output_invalid"]


def test_the_switch_going_off_mid_run_stops_it(world, private, app_engine, tmp_path, monkeypatch):
    _consent(world)
    for day in (3, 4):
        tx = private.line(date(2026, 3, day), "-20.00", name=f"Laden {day}", purpose="Ware")
        _book(world, tx, "-20.00", "hh_online_shopping")
    monkeypatch.setattr(deduction_flag, "FLAG_BATCH", 1)

    class Switching(FakeModelClient):
        def send(self, request):
            response = super().send(request)
            _consent(world, on=False)
            return response

    client = Switching([_flags(), _flags()])
    result = run_flag(_deps(app_engine, tmp_path, client), workspace_id=world.ws)
    assert (len(client.requests), result.sent, result.stopped) == (1, 1, True)
    assert _count(world, scan_table) == 1


def test_the_button_queues_one_run_and_counts_the_lines(world, private):
    _lines(world, private)  # switched off while importing: nothing queued
    _consent(world)
    answer = world.cmd(deductions.scan, 2026)
    assert (answer.queued, answer.held_back) == (1, 0)
    assert _queued(world) == 1
    world.cmd(deductions.scan, 2026)
    assert _queued(world) == 1  # one waiting run covers both


def test_a_bill_arriving_for_a_flagged_line_is_one_card(world, private, app_engine, tmp_path):
    """A line the model flagged as a craftsman's work later gets the §35a bill as its Beleg: one
    card, not the model's and the bill's side by side."""
    _consent(world)
    tx = private.line(date(2026, 3, 20), "-850.00", name="Herr Muster", purpose="Rechnung 12")
    _book(world, tx, "-850.00", "hh_other")
    flag = _book_flag(
        kind="services_handwerker", cited_text="Rechnung 12", reason_de="Handwerkerrechnung."
    )
    client = FakeModelClient([_flags(flag)])
    assert run_flag(_deps(app_engine, tmp_path, client), workspace_id=world.ws).flagged == 1
    (before,) = [c for g in _overview(world).groups for c in g.cards]
    assert (before.found_by, before.state) == ("model", "needs_input")
    bill = world.document(
        "invoice",
        {
            "title": "Rechnung Malerarbeiten",
            "document_date": "2026-03-12",
            "sender": "Herr Muster",
            "service_text": "Malerarbeiten Wohnzimmer",
            "labour_cost": "640.00",
            "material_cost": "210.00",
            "amount_total": "850.00",
        },
        type="invoice",
        subtype="household_services_invoice",
        link_property=False,
    )
    world.cmd(
        allocations.record_set,
        AllocationSet(
            transaction_id=tx,
            allocations=[
                AllocationDraft(amount=Decimal("-850.00"), category="hh_other", document_id=bill)
            ],
            method=AllocationMethod.USER,
            confidence=Decimal("1.000"),
        ),
        confirm=True,
        auto=False,
    )
    over = _overview(world)
    cards = [c for g in over.groups for c in g.cards]
    assert over.open == 1 and len(cards) == 1
    (card,) = cards
    assert card.deduction_key == "services_handwerker" and card.document_ids == [bill]
