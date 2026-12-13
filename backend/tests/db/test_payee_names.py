"""Every payee has a name (docs/phases/phase-10.md §7.55 3, D660; migration 0074): a member's
name on a payee group, the AI's suggestion (jobs.payee_names) under the private-accounts gate,
a person's name over the AI's, the names on GET /household/recurring, the Budget's fixed
payments (one row per name) and the month's spending lines, and no figure moved by a name.
Invented payees only."""

# ruff: noqa: F811 - the fixtures world and private, imported, are the tests' arguments

import dataclasses
import json
from datetime import date
from decimal import Decimal

import pytest
from db.matching_support import World
from db.test_spending_kind import (  # noqa: F401 - the fixtures world and private
    NOW,
    TODAY,
    _base,
    _consent,
    _deps,
    _line,
    private,
    world,
)
from pydantic import ValidationError
from sqlalchemy import select, text

from hausbuch.ai.fake import FakeModelClient, text_response
from hausbuch.db.tables import ai_call as ai_call_table
from hausbuch.db.tables import event as event_table
from hausbuch.db.tables import payee_name as name_table
from hausbuch.jobs.enqueue import NAME_TASK
from hausbuch.jobs.payee_names import asked_mark, run_names
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.health import NameSource
from hausbuch.schemas.recurring import PayeeNameSet
from hausbuch.services import household_differences, payee_names, recurring
from hausbuch.services.budget import household_budget
from hausbuch.services.errors import NotFoundError

pytestmark = pytest.mark.db

STREAM = "Streamdienst Muster"
CLOUD = "CLOUDSPEICHER BEISPIEL"


@pytest.fixture(autouse=True)
def _no_name_jobs(app_engine):
    def clear():
        with app_engine.begin() as conn:
            conn.execute(
                text("DELETE FROM procrastinate_jobs WHERE task_name = :t"), {"t": NAME_TASK}
            )

    clear()
    yield
    clear()


def _subscriptions(world: World, private) -> None:
    """Two monthly series from October 2026 to March 2027 on two payees."""
    _base(world, private)
    for year, month in [(2026, m) for m in range(10, 13)] + [(2027, m) for m in range(1, 4)]:
        _line(world, private, date(year, month, 2), "-12.99", STREAM, C.HH_STREAMING)
        _line(world, private, date(year, month, 5), "-2.99", CLOUD, C.HH_CLOUD)


def _series(world: World, name: str):
    found = world.query(payee_names.recurring_named, TODAY).series
    return next(s for s in found if s.label.casefold().startswith(name.casefold()[:6]))


def _names_answer(*names):
    body = {"names": [{"id": i, "name": n} for i, n in enumerate(names, start=1)]}
    return text_response(json.dumps(body))


def test_a_person_names_a_payee_and_the_lists_carry_it(world, private):
    _subscriptions(world, private)
    plain = world.query(recurring.recurring_payments, TODAY)
    stream = _series(world, STREAM)
    assert stream.name is None and stream.name_source is None

    stored = world.cmd(payee_names.set_name, PayeeNameSet(key=stream.key, name="  Mein Stream "))
    assert (stored.name, stored.name_source) == ("Mein Stream", NameSource.PERSON)
    named = _series(world, STREAM)
    assert (named.name, named.name_source) == ("Mein Stream", NameSource.PERSON)
    assert {p.name for p in named.lines} == {"Mein Stream"}
    # display only: every figure as before
    after = world.query(payee_names.recurring_named, TODAY)
    assert after.yearly_total == plain.yearly_total
    assert after.model_dump(exclude={"series", "hidden"}) == plain.model_dump(
        exclude={"series", "hidden"}
    )
    drop = {"name", "name_source", "lines"}
    assert [s.model_dump(exclude=drop) for s in after.series] == [
        s.model_dump(exclude=drop) for s in plain.series
    ]

    # by one of its payments, the newest person's name counts
    allocation = named.lines[-1].allocation_id
    world.cmd(payee_names.set_name, PayeeNameSet(allocation_id=allocation, name="Stream B"))
    assert _series(world, STREAM).name == "Stream B"
    with world.engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.workspace_id', :w, true)"), {"w": str(world.ws)})
        rows = conn.execute(select(name_table.c.source, name_table.c.set_by)).all()
        events = conn.execute(
            select(event_table.c.payload).where(event_table.c.type == "household.payee_named")
        ).all()
    assert [r.source for r in rows] == ["person", "person"]
    # the event names the source only, never the payee's words
    assert [e.payload for e in events] == [{"source": "person"}] * 2


def test_an_unknown_payee_is_not_found_and_a_request_names_one_way(world, private):
    _subscriptions(world, private)
    with pytest.raises(NotFoundError):
        world.cmd(payee_names.set_name, PayeeNameSet(key="KEIN EMPFAENGER", name="X"))
    with pytest.raises(ValidationError):
        PayeeNameSet(name="X")
    with pytest.raises(ValidationError):
        PayeeNameSet(key="A", allocation_id=private.import_id, name="X")
    with pytest.raises(ValidationError):
        PayeeNameSet(key="A", name="   ")


def test_the_ai_names_unnamed_payees_once_under_the_gate(world, private, app_engine, tmp_path):
    _subscriptions(world, private)
    closed = FakeModelClient()
    assert run_names(_deps(app_engine, tmp_path, closed), workspace_id=world.ws).asked == 0
    assert closed.requests == []

    _consent(world)
    # a person's name first: that payee is never asked
    cloud = _series(world, CLOUD)
    world.cmd(payee_names.set_name, PayeeNameSet(key=cloud.key, name="Cloud"))
    due = world.query(lambda c: payee_names.payee_names(_inputs(c), TODAY).unnamed())
    asked = [g.key for g in due]
    assert cloud.key not in asked and asked
    client = FakeModelClient([_names_answer(*[f"Name {i}" for i in range(len(asked))])])
    result = run_names(_deps(app_engine, tmp_path, client), workspace_id=world.ws)
    assert (result.asked, result.named) == (len(asked), len(asked))
    (request,) = client.requests
    assert request.job.value == "name"
    sent = request.content[0]["text"]
    assert STREAM in sent and CLOUD not in sent

    stream = _series(world, STREAM)
    assert stream.name_source is NameSource.AI and stream.name.startswith("Name ")
    with world.engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.workspace_id', :w, true)"), {"w": str(world.ws)})
        (call,) = conn.execute(
            select(ai_call_table.c.output).where(ai_call_table.c.job == "name")
        ).all()
    # the call keeps the groups asked as hashes, never the payee's words
    assert set(call.output["asked"]) == {asked_mark(k) for k in asked}
    assert STREAM.upper() not in json.dumps(call.output)

    # asked once: the next run sends nothing; a person's name wins over the AI's
    again = FakeModelClient()
    assert run_names(_deps(app_engine, tmp_path, again), workspace_id=world.ws).asked == 0
    world.cmd(payee_names.set_name, PayeeNameSet(key=stream.key, name="Streaming"))
    assert (_series(world, STREAM).name, _series(world, STREAM).name_source) == (
        "Streaming",
        NameSource.PERSON,
    )


def test_a_refused_answer_names_nothing_and_is_not_asked_again(
    world, private, app_engine, tmp_path
):
    _subscriptions(world, private)
    _consent(world)
    client = FakeModelClient([text_response("kein JSON")])
    result = run_names(_deps(app_engine, tmp_path, client), workspace_id=world.ws)
    assert result.named == 0 and result.refused == result.asked > 0
    assert world.query(lambda c: c.execute(select(name_table.c.id)).all()) == []
    assert (
        run_names(_deps(app_engine, tmp_path, FakeModelClient()), workspace_id=world.ws).asked == 0
    )


def test_the_budget_shows_one_row_per_name_and_no_figure_moves(world, private):
    _subscriptions(world, private)
    before = world.query(household_budget, TODAY)
    stream, cloud = _series(world, STREAM), _series(world, CLOUD)
    world.cmd(payee_names.set_name, PayeeNameSet(key=stream.key, name="Digitales"))
    world.cmd(payee_names.set_name, PayeeNameSet(key=cloud.key, name="DIGITALES"))
    after = world.query(household_budget, TODAY)
    for old, new in zip(before.lines, after.lines, strict=True):
        assert old.model_dump(exclude={"fixed", "fixed_named"}) == new.model_dump(
            exclude={"fixed", "fixed_named"}
        )
    want = next(line for line in after.lines if line.fixed and len(line.fixed) >= 2)
    by_name = {f.name for f in want.fixed}
    assert {"Digitales", "DIGITALES"} <= by_name
    (joined,) = [r for r in want.fixed_named if r.name.casefold() == "digitales"]
    assert joined.name_source is NameSource.PERSON
    assert len(joined.keys) == 2
    assert joined.monthly == sum(
        (f.monthly for f in want.fixed if f.key in joined.keys), Decimal(0)
    )
    assert sum((r.monthly for r in want.fixed_named), Decimal(0)) == sum(
        (f.monthly for f in want.fixed), Decimal(0)
    )


def test_the_months_spending_lines_carry_the_name(world, private):
    _subscriptions(world, private)
    stream = _series(world, STREAM)
    world.cmd(payee_names.set_name, PayeeNameSet(key=stream.key, name="Mein Stream"))
    lines = world.query(household_differences.month_lines, "2027-03", TODAY)
    by_payee = {p.payee: p.name for line in lines.lines for p in line.payments}
    assert by_payee[STREAM] == "Mein Stream"
    assert by_payee["Markt Beispiel"] is None


def test_the_payment_panel_reads_its_payees_name(world, private):
    """§7.55 3, D660: the payment panel's „So zählt die Zahlung“ read (GET
    /household/one-off-marks?transaction_id=) carries the payee's name for „Name ändern“."""
    from hausbuch.services.judgements import payment_one_offs

    _subscriptions(world, private)
    stream = _series(world, STREAM)
    line = stream.lines[-1]
    (part,) = world.query(payment_one_offs, TODAY, line.transaction_id)
    assert part.payee is not None and (part.name, part.name_source) == (None, None)
    world.cmd(payee_names.set_name, PayeeNameSet(allocation_id=part.allocation_id, name="Stream"))
    (named,) = world.query(payment_one_offs, TODAY, line.transaction_id)
    assert (named.name, named.name_source) == ("Stream", NameSource.PERSON)
    assert named.model_dump(exclude={"name", "name_source"}) == part.model_dump(
        exclude={"name", "name_source"}
    )


def _inputs(conn):
    from hausbuch.services.plan_inputs import PlanInputs

    return PlanInputs(conn, TODAY)


assert NOW  # the clock the fixtures use


def test_on_gemini_the_name_job_records_the_body_it_sent(world, private, app_engine, tmp_path):
    """Phase 10 §7.59 (D667): the name job prepares its request once, so the ai_call row of a
    failure and of an answer carry Gemini's model and the hash of the body Gemini was sent."""
    import hashlib

    from hausbuch.ai.gemini import GeminiVertexClient

    _subscriptions(world, private)
    _consent(world)
    sent: list[dict] = []
    answers: list[tuple[int, dict]] = [
        (503, {"error": {"code": 503, "status": "UNAVAILABLE", "message": "try again"}}),
    ]

    def transport(url, body, headers, timeout):
        assert "/locations/eu/" in url and url.endswith("gemini-4-hydrogen:generateContent")
        sent.append(body)
        if answers:
            return answers.pop(0)
        count = body["contents"][0]["parts"][0]["text"].count('"id":')
        names = {"names": [{"id": i, "name": f"Name {i}"} for i in range(1, count + 1)]}
        return 200, {
            "candidates": [
                {"content": {"parts": [{"text": json.dumps(names)}]}, "finishReason": "STOP"}
            ]
        }

    deps = _deps(app_engine, tmp_path, FakeModelClient())
    client = GeminiVertexClient(
        deps.settings, transport=transport, tokens=lambda: ("t", "proj-1", None)
    )
    deps = dataclasses.replace(deps, model_client=client)
    failed = run_names(deps, workspace_id=world.ws)
    assert failed.failed > 0 and failed.stopped
    named = run_names(deps, workspace_id=world.ws)
    assert named.named == named.asked > 0

    with world.engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.workspace_id', :w, true)"), {"w": str(world.ws)})
        rows = conn.execute(
            select(
                ai_call_table.c.model,
                ai_call_table.c.inference_geo,
                ai_call_table.c.input_sha256,
                ai_call_table.c.error_code,
            )
            .where(ai_call_table.c.job == "name")
            .order_by(ai_call_table.c.created_at)
        ).all()
    assert len(rows) == len(sent) == 2
    for row, body in zip(rows, sent, strict=True):
        assert row.model == "gemini_vertex/gemini-4-hydrogen"
        canonical = json.dumps(
            {**body, "model": row.model}, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        assert bytes(row.input_sha256) == hashlib.sha256(canonical.encode()).digest()
    assert rows[0].error_code is not None and rows[1].error_code is None
    # the region is the answer's, as on Claude: a failure has none
    assert (rows[0].inference_geo, rows[1].inference_geo) == (None, "eu")


OLD_PROMPT = "0123456789abcdef"  # the version an earlier name prompt recorded


@pytest.fixture
def old_prompt(monkeypatch):
    """Name calls recorded as an earlier prompt's (D670) while the fixture's `on` is True."""
    from hausbuch.jobs import payee_names as job

    state = {"on": True}
    real = job.name_request

    def request(settings, data):
        made = real(settings, data)
        return dataclasses.replace(made, prompt_version=OLD_PROMPT) if state["on"] else made

    monkeypatch.setattr(job, "name_request", request)
    return state


def _names_of(world: World, source: str) -> list[str]:
    def read(conn):
        n = name_table.c
        query = select(n.name).where(n.source == source).order_by(n.set_at)
        return list(conn.execute(query).scalars())

    return world.query(read)


def test_an_earlier_prompts_marks_do_not_block_the_current_prompts_run(
    world, private, app_engine, tmp_path, old_prompt
):
    """D670: a group is asked once per name prompt; an earlier prompt's refused call no longer
    counts as asked, so the changed prompt asks it again once."""
    _subscriptions(world, private)
    _consent(world)
    refused = run_names(
        _deps(app_engine, tmp_path, FakeModelClient([text_response("kein JSON")])),
        workspace_id=world.ws,
    )
    assert refused.refused == refused.asked > 0

    old_prompt["on"] = False
    client = FakeModelClient([_names_answer(*[f"Neu {i}" for i in range(refused.asked)])])
    current = run_names(_deps(app_engine, tmp_path, client), workspace_id=world.ws)
    assert (current.asked, current.named) == (refused.asked, refused.asked)
    assert (
        run_names(_deps(app_engine, tmp_path, FakeModelClient()), workspace_id=world.ws).asked == 0
    )


def test_rename_ai_asks_the_ai_named_payees_again_never_a_persons(
    world, private, app_engine, tmp_path, old_prompt
):
    """D670 (`hausbuch payee-names --rename-ai`): the groups whose name in force is the AI's
    are asked again with the current prompt; the new name is a new row (the old one stays),
    the newest AI row counts; a person's name (typed or confirmed) is never asked again."""
    _subscriptions(world, private)
    _consent(world)
    due = len(world.query(lambda c: payee_names.payee_names(_inputs(c), TODAY).unnamed()))
    old = [f"Alt {i}" for i in range(1, due + 1)]
    first = run_names(
        _deps(app_engine, tmp_path, FakeModelClient([_names_answer(*old)])),
        workspace_id=world.ws,
    )
    assert first.named == first.asked == due > 1
    old_prompt["on"] = False
    # a plain run asks no named payee, whatever the prompt
    plain = run_names(_deps(app_engine, tmp_path, FakeModelClient()), workspace_id=world.ws)
    assert plain.asked == 0

    cloud = _series(world, CLOUD)
    assert cloud.name_source is NameSource.AI
    world.cmd(payee_names.set_name, PayeeNameSet(key=cloud.key, name=cloud.name))  # confirmed
    new = [f"Neu {i} · Filme & Serien" for i in range(1, due)]
    client = FakeModelClient([_names_answer(*new)])
    renamed = run_names(_deps(app_engine, tmp_path, client), workspace_id=world.ws, rename_ai=True)
    assert (renamed.asked, renamed.named) == (due - 1, due - 1)
    (request,) = client.requests
    sent = request.content[0]["text"]
    assert STREAM in sent and CLOUD not in sent

    stream = _series(world, STREAM)
    assert stream.name in new and stream.name_source is NameSource.AI
    assert _series(world, CLOUD).name_source is NameSource.PERSON
    # append-only: the earlier suggestion stays, the new one is a new row with its event
    assert _names_of(world, "ai") == old + new
    events = world.query(
        lambda c: c.execute(
            select(event_table.c.id).where(event_table.c.type == "household.payee_named")
        ).all()
    )
    assert len(events) == due + 1 + (due - 1)  # suggestions, a confirmation, new suggestions

    # once per prompt: a second rename run sends nothing
    twice = FakeModelClient()
    again = run_names(_deps(app_engine, tmp_path, twice), workspace_id=world.ws, rename_ai=True)
    assert again.asked == 0 and twice.requests == []


def test_a_rename_run_is_queued_beside_a_waiting_plain_run_once(world, private):
    from hausbuch.jobs.enqueue import enqueue_names_due

    def queue(rename: bool) -> bool:
        with world.engine.begin() as conn:
            return enqueue_names_due(conn, workspace_id=world.ws, rename_ai=rename)

    assert queue(False) and not queue(False)
    assert queue(True) and not queue(True)
    with world.engine.begin() as conn:
        args = conn.execute(
            text("SELECT args FROM procrastinate_jobs WHERE task_name = :t ORDER BY id"),
            {"t": NAME_TASK},
        ).scalars()
        assert [a.get("rename_ai") for a in args] == [None, "true"]


def test_names_are_asked_in_the_language_of_the_member_who_used_the_app_last(
    world, private, app_engine, tmp_path
):
    """D670 (Luis, 14 Dec 2026): the purpose is written in the app's language, the language
    of the member who used it last (member_locale), German without one; a group asked in the
    other language counts as not asked."""
    import uuid

    from hausbuch.jobs.payee_names import name_language

    _subscriptions(world, private)
    _consent(world)
    assert world.query(name_language) == "de"
    german = FakeModelClient([text_response("kein JSON")])
    first = run_names(_deps(app_engine, tmp_path, german), workspace_id=world.ws)
    assert first.refused == first.asked > 0
    assert json.loads(_fenced_json(german.requests[0]))["language"] == "de"

    with world.engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.workspace_id', :w, true)"), {"w": str(world.ws)})
        for user, locale, minutes in [(0xA, "de", 5), (0xB, "en", 1)]:
            conn.execute(
                text(
                    "INSERT INTO app_user (id, workspace_id, email, display_name)"
                    " VALUES (:u, :w, :e, 'Mitglied') ON CONFLICT DO NOTHING"
                ),
                {"u": uuid.UUID(int=user), "w": world.ws, "e": f"m{user}@example.invalid"},
            )
            conn.execute(
                text(
                    "INSERT INTO member_locale (workspace_id, user_id, locale, updated_at)"
                    " VALUES (:w, :u, :l, now() - make_interval(mins => :m))"
                ),
                {"w": world.ws, "u": uuid.UUID(int=user), "l": locale, "m": minutes},
            )
    assert world.query(name_language) == "en"  # B used the app last
    english = FakeModelClient([_names_answer(*["Stream · Movies"] * first.asked)])
    second = run_names(_deps(app_engine, tmp_path, english), workspace_id=world.ws)
    assert second.asked == first.asked
    assert json.loads(_fenced_json(english.requests[0]))["language"] == "en"
    assert (
        run_names(_deps(app_engine, tmp_path, FakeModelClient()), workspace_id=world.ws).asked == 0
    )


def _fenced_json(request) -> str:
    """The JSON between the request's data markers."""
    return request.content[0]["text"].split("\n", 1)[1].rsplit("\n", 1)[0]
