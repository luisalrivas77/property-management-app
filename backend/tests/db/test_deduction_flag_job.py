"""Phase 11 step 3 (docs/phases/phase-11.md §6.2, §7, D676, D677, D684): the model flag job on
real rows with the fake model client. With the switch „Private Konten mit KI zuordnen“ off
nothing is sent, recorded, marked or queued; with it on, only private lines code left alone go,
each once per catalogue version, with the fields D168 allows; a kept flag is an open candidate
found by the model that the decision rule decides as code's, and that a person takes over
through the existing route. Invented names, IBANs and amounts only."""

import dataclasses
import json
from datetime import UTC, date, datetime, timedelta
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
from hausbuch.db.tables import deduction_scan_attempt as attempt_table
from hausbuch.db.tables import event as event_table
from hausbuch.jobs import deduction_flag
from hausbuch.jobs.deduction_flag import run_flag
from hausbuch.jobs.enqueue import FLAG_TASK
from hausbuch.schemas.ai import AiProvider
from hausbuch.schemas.allocation import AllocationDraft, AllocationMethod, AllocationSet
from hausbuch.schemas.deductions import DismissBody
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
    assert (answer.queued, answer.held_back, answer.held_back_reason) == (0, 1, "consent_off")
    assert _queued(world) == 0
    over = _overview(world)
    assert (over.ai_private_active, over.held_back, over.held_back_reason) == (
        False,
        1,
        "consent_off",
    )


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
        "marked": "read",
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


def _three(world, private) -> list:
    """Three lines left to the model, in booking order."""
    out = []
    for day in (3, 4, 5):
        tx = private.line(date(2026, 3, day), "-20.00", name=f"Laden {day}", purpose=f"Ware {day}")
        _book(world, tx, "-20.00", "hh_online_shopping")
        out.append(tx)
    return out


def _names(client: FakeModelClient) -> list[str]:
    return [x["counterparty_name"] for batch in _sent_lines(client) for x in batch]


def _outcomes(world) -> dict:
    with workspace_transaction(world.engine, world.ws) as conn:
        return dict(conn.execute(select(scan_table.c.transaction_id, scan_table.c.outcome)).all())


BAD_ANSWERS = {
    "refused": text_response("", stop_reason="refusal"),
    "fenced": text_response('```json\n{"flags": []}\n```'),
    "flags_null": text_response('{"flags": null}'),
    "entry_not_an_object": text_response('{"flags": [1, "x", null]}'),
    "max_tokens": text_response('{"flags": [', stop_reason="max_tokens"),
}


@pytest.mark.parametrize("bad", sorted(BAD_ANSWERS))
def test_a_bad_answer_is_tried_three_times_then_unreadable(
    world, private, app_engine, tmp_path, bad
):
    """R1, F1 (step 3 review, D684 amended): a refused, malformed or cut answer marks nothing
    read; the line goes again with the next run, and its third attempt marks it unreadable:
    never sent a fourth time, counted apart, not queued or held back."""
    _consent(world)
    tx = _three(world, private)[0]
    for attempt in (1, 2, 3):
        client = FakeModelClient([BAD_ANSWERS[bad]])
        result = run_flag(_deps(app_engine, tmp_path, client), workspace_id=world.ws, limit=1)
        assert (result.sent, result.refused, result.flagged) == (1, 1, 0)
        assert _names(client) == ["Laden 3"]
        assert result.unreadable == (1 if attempt == 3 else 0)
        assert _outcomes(world) == ({tx: "unreadable"} if attempt == 3 else {})
    assert _count(world, attempt_table) == 3
    assert _count(world, candidate_table) == 0
    with workspace_transaction(world.engine, world.ws) as conn:
        codes = conn.execute(select(ai_call_table.c.error_code)).scalars().all()
    assert codes == ["ai.output_invalid"] * 3
    # The fourth run sends the next line, never the unreadable one.
    client = FakeModelClient([_flags()])
    run_flag(_deps(app_engine, tmp_path, client), workspace_id=world.ws, limit=1)
    assert _names(client) == ["Laden 4"]
    over = _overview(world)
    assert (over.unreadable, over.held_back) == (1, 0)
    answer = world.cmd(deductions.scan, 2026)
    assert answer.queued == 1  # Laden 5 only


def test_the_run_ends_at_its_second_bad_batch(world, private, app_engine, tmp_path, monkeypatch):
    """A bad batch does not stop the run, the second does; a good batch between them counts."""
    _consent(world)
    _three(world, private)
    tx = private.line(date(2026, 3, 6), "-20.00", name="Laden 6", purpose="Ware 6")
    _book(world, tx, "-20.00", "hh_online_shopping")
    monkeypatch.setattr(deduction_flag, "FLAG_BATCH", 1)
    client = FakeModelClient([BAD_ANSWERS["refused"], _flags(), BAD_ANSWERS["fenced"]])
    result = run_flag(_deps(app_engine, tmp_path, client), workspace_id=world.ws)
    assert _names(client) == ["Laden 3", "Laden 4", "Laden 5"]
    assert (result.sent, result.refused, result.bad_batches, result.stopped) == (3, 2, 2, True)
    assert list(_outcomes(world).values()) == ["read"]  # Laden 4
    assert _count(world, attempt_table) == 2


def test_a_call_that_fails_for_good_counts_attempts(
    world, private, app_engine, tmp_path, monkeypatch
):
    """R2, F3: a 400 on every run is not sent endlessly, nor does it block the lines behind
    it for ever: three attempts, then unreadable, and the next line goes."""
    _consent(world)
    _three(world, private)
    monkeypatch.setattr(deduction_flag, "FLAG_BATCH", 1)
    seen = []
    for _ in range(3):
        failure = ModelCallError(retryable=False, status=400)
        client = FakeModelClient([failure, failure])
        result = run_flag(_deps(app_engine, tmp_path, client), workspace_id=world.ws)
        assert (result.bad_batches, result.stopped) == (2, True)
        seen.append(_names(client))
    assert seen == [["Laden 3", "Laden 4"]] * 3
    assert list(_outcomes(world).values()) == ["unreadable", "unreadable"]
    with workspace_transaction(world.engine, world.ws) as conn:
        reasons = set(conn.execute(select(attempt_table.c.reason)).scalars())
        calls = conn.execute(select(func.count()).select_from(ai_call_table)).scalar_one()
    assert reasons == {"call_failed"} and calls == 6
    client = FakeModelClient([_flags()])
    run_flag(_deps(app_engine, tmp_path, client), workspace_id=world.ws)
    assert _names(client) == ["Laden 5"]


@pytest.mark.parametrize(
    "failure",
    [
        ModelCallError(retryable=True, status=529),
        ModelCallError(retryable=True, status=429),
        ModelCallError(retryable=False, status=None, limit=True),
        ModelCallError(retryable=False, status=401),  # a wrong key: the account's, not a line's
        ModelCallError(retryable=False, status=404),  # an unknown model
    ],
    ids=["overloaded", "rate_limited", "spend_limit", "wrong_key", "unknown_model"],
)
def test_a_passing_failure_counts_nothing(world, private, app_engine, tmp_path, failure):
    """A passing failure, the spend limit or a failure of the account (a wrong key, an unknown
    model) records the call, no attempt, and ends the run: the line goes again with the next
    run, as often as it takes; only a failure the request caused (400) counts attempts."""
    _consent(world)
    _three(world, private)
    for _ in range(4):
        client = FakeModelClient([failure])
        result = run_flag(_deps(app_engine, tmp_path, client), workspace_id=world.ws)
        assert (result.failed, result.stopped, result.bad_batches) == (3, True, 0)
    assert _count(world, attempt_table) == 0
    assert _count(world, scan_table) == 0
    assert _count(world, ai_call_table, ai_call_table.c.job == "flag_deductions") == 4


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


def _book_parts(world, tx, *parts) -> None:
    world.cmd(
        allocations.record_set,
        AllocationSet(
            transaction_id=tx,
            allocations=[AllocationDraft(amount=Decimal(a), category=c) for a, c in parts],
            method=AllocationMethod.USER,
            confidence=Decimal("1.000"),
        ),
        confirm=True,
        auto=False,
    )


def test_a_split_with_a_never_code_part_is_not_sent(world, private, app_engine, tmp_path):
    """R3b, F2: the texts sent are the transaction's, so a part in a never code (health) keeps
    the whole transaction from the model."""
    _consent(world)
    tx = private.line(
        date(2026, 3, 10), "-90.00", name="Praxis Dr. Muster", purpose="Rechnung 5 Attest"
    )
    _book_parts(world, tx, ("-60.00", "hh_doctor"), ("-30.00", "hh_other"))
    client = FakeModelClient()
    result = run_flag(_deps(app_engine, tmp_path, client), workspace_id=world.ws)
    assert (result.sent, client.requests) == (0, [])
    assert _count(world, scan_table) == 0
    assert world.cmd(deductions.scan, 2026).queued == 0


def test_a_split_with_a_part_code_found_is_not_sent(world, private, app_engine, tmp_path):
    """R3, F6: code found the monitor part; the book part is not sent on its own (the text is
    the transaction's), so no model card can sit beside code's."""
    _consent(world)
    tx = private.line(
        date(2026, 3, 9), "-150.00", name="Versand Muster", purpose="Bestellung 9 Monitor Fachbuch"
    )
    _book_parts(world, tx, ("-120.00", "hh_electronics"), ("-30.00", "hh_books_media"))
    client = FakeModelClient()
    assert run_flag(_deps(app_engine, tmp_path, client), workspace_id=world.ws).sent == 0
    assert _count(world, scan_table) == 0
    cards = [(c.deduction_key, c.found_by) for g in _overview(world).groups for c in g.cards]
    assert cards == [("work_equipment", "rule")]


def test_a_dismissal_made_while_the_call_is_out_stays(world, private, app_engine, tmp_path):
    """R6, F4: while the call is out the line is re-booked, code finds it and the person
    dismisses code's card; the model's late flag is not stored, the line is still marked,
    and the dismissal stays."""
    _consent(world)
    tx = private.line(
        date(2026, 3, 9), "-120.00", name="Versand Muster", purpose="Bestellung 9 Monitor Fachkurs"
    )
    _book(world, tx, "-120.00", "hh_other")  # left to the model

    class Racing(FakeModelClient):
        def send(self, request):
            response = super().send(request)
            _book(world, tx, "-120.00", "hh_electronics")  # code finds it now
            (card,) = [c for g in _overview(world).groups for c in g.cards]
            world.cmd(deductions.dismiss_candidate, card.key, DismissBody(reason="private"))
            return response

    flag = _book_flag(kind="training", cited_text="Fachkurs", reason_de="Ein Kurs.")
    client = Racing([_flags(flag)])
    result = run_flag(_deps(app_engine, tmp_path, client), workspace_id=world.ws)
    assert (result.sent, result.flagged) == (1, 0)
    assert _count(world, candidate_table, candidate_table.c.found_by == "model") == 0
    assert _outcomes(world) == {tx: "read"}
    over = _overview(world)
    assert [c for g in over.groups for c in g.cards] == []
    assert [c.state for c in over.dismissed] == ["dismissed"]


def test_gemini_holds_the_lines_back(world, private, app_engine, tmp_path):
    """The provider gate (D684 amended): with Gemini set, whose flag eval is not recorded
    yet, nothing is queued, sent or marked; the lines are held back with their reason."""
    _consent(world)
    world.cmd(
        workspace_settings.update_settings, ai_provider=AiProvider.GEMINI_VERTEX, actor=OWNER_A
    )
    _lines(world, private)
    assert _queued(world) == 0  # the confirmations queued nothing
    client = FakeModelClient()
    result = run_flag(_deps(app_engine, tmp_path, client), workspace_id=world.ws)
    assert (result.sent, result.held_back_reason, client.requests) == (
        0,
        "provider_not_evaluated",
        [],
    )
    assert _count(world, ai_call_table) == 0 and _count(world, scan_table) == 0
    answer = world.cmd(deductions.scan, 2026)
    assert (answer.queued, answer.held_back, answer.held_back_reason) == (
        0,
        1,
        "provider_not_evaluated",
    )
    assert _queued(world) == 0
    over = _overview(world)
    assert (over.ai_private_active, over.held_back, over.held_back_reason) == (
        True,
        1,
        "provider_not_evaluated",
    )
    # Back on Claude, the line goes.
    world.cmd(workspace_settings.update_settings, ai_provider=AiProvider.ANTHROPIC, actor=OWNER_A)
    client = FakeModelClient([_flags()])
    assert run_flag(_deps(app_engine, tmp_path, client), workspace_id=world.ws).sent == 1


def test_a_run_sends_at_most_its_limit(world, private, app_engine, tmp_path, monkeypatch):
    _consent(world)
    _three(world, private)
    monkeypatch.setattr(deduction_flag, "FLAG_BATCH", 1)
    client = FakeModelClient([_flags(), _flags()])
    result = run_flag(_deps(app_engine, tmp_path, client), workspace_id=world.ws, limit=2)
    assert (result.sent, len(client.requests)) == (2, 2)
    assert world.cmd(deductions.scan, 2026).queued == 1


def test_a_flag_whose_reason_names_a_figure_is_a_card_without_the_models_words(
    world, private, app_engine, tmp_path
):
    """F5 (step 3 review): stored and read again, the card stands on the catalogue's wording;
    the model's sentence with its amount, share and form line is never kept."""
    _consent(world)
    _lines(world, private)
    reason = "Fachbuch 34,90 EUR, davon 100 % absetzbar (Anlage N Zeile 42)."
    client = FakeModelClient([_flags(_book_flag(reason_de=reason))])
    assert run_flag(_deps(app_engine, tmp_path, client), workspace_id=world.ws).flagged == 1
    with workspace_transaction(world.engine, world.ws) as conn:
        stored = conn.execute(select(candidate_table.c.reason)).scalar_one()
    assert set(stored) == {"cited_text", "confidence", "provenance_id"}
    (card,) = [c for g in _overview(world).groups for c in g.cards if c.found_by == "model"]
    assert card.state == "needs_input" and "text" not in card.reason
    assert "34,90" not in json.dumps(card.model_dump(mode="json")["reason"])


POISON = "Prüfzeile 13"


class _Poisoned(FakeModelClient):
    """Refuses every request that carries the poison line, answers the others with no flag."""

    def send(self, request):
        self.requests.append(request)
        if POISON in request.content[0]["text"]:
            return text_response("", stop_reason="refusal")
        return text_response(json.dumps({"flags": []}))


def _fifty_with_one_poison(world, private) -> tuple[object, list]:
    others = []
    poison = None
    for i in range(50):
        purpose = POISON if i == 10 else f"Ware {i}"
        tx = private.line(date(2026, 1, 1) + timedelta(days=i), "-20.00", name=f"Laden {i}",
                          purpose=purpose)  # fmt: skip
        _book(world, tx, "-20.00", "hh_online_shopping")
        if i == 10:
            poison = tx
        else:
            others.append(tx)
    return poison, others


def test_one_line_the_model_refuses_never_takes_its_neighbours_with_it(
    world, private, app_engine, tmp_path
):
    """D684 amended (step 3 review): after a refused batch of 50, each of its lines is tried
    alone; the 49 the model reads are marked read, and only the poison line reaches
    unreadable at its third attempt."""
    _consent(world)
    poison, others = _fifty_with_one_poison(world, private)
    runs = []
    for _ in range(3):
        client = _Poisoned()
        result = run_flag(_deps(app_engine, tmp_path, client), workspace_id=world.ws)
        runs.append((len(client.requests), result.sent, result.bad_batches))
    # 1: one batch of 50, refused; 2: each alone (the poison refused, 49 read); 3: the poison
    assert runs == [(1, 50, 1), (50, 50, 1), (1, 1, 1)]
    outcomes = _outcomes(world)
    assert outcomes[poison] == "unreadable"
    assert {outcomes[t] for t in others} == {"read"} and len(outcomes) == 50
    over = _overview(world)
    assert (over.unreadable, over.held_back) == (1, 0)
    assert run_flag(_deps(app_engine, tmp_path, FakeModelClient()), workspace_id=world.ws).sent == 0
