"""One job per import (phase 10 §7.34 (a), D440, D441): `match_import` matches every line
itself, in booking order, with the same results as one `match_transaction` job per line.

The same seeded import, the same scripted model answers, in two workspaces: one matched line
by line as the per-line jobs ran (in booking order), one by `run_match_import`. Their
allocations, model calls, events and document links, ids and times normalised, are equal."""

import json
import re
import uuid
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest
from db.db_support import TEST_IBAN_KEY
from db.matching_support import TENANT_IBAN, World
from sqlalchemy import select, text

from hausbuch.ai.client import ModelCallError
from hausbuch.ai.fake import FakeModelClient, text_response
from hausbuch.db.tables import ai_call as ai_call_table
from hausbuch.db.tables import allocation as allocation_table
from hausbuch.db.tables import document_link as link_table
from hausbuch.db.tables import event as event_table
from hausbuch.jobs import tasks
from hausbuch.jobs.document_read import JobDeps, RetryLater
from hausbuch.jobs.matching import run_match_import, run_match_transaction
from hausbuch.jobs.tasks import DEPS_KEY
from hausbuch.settings import Settings

pytestmark = pytest.mark.db

NOW = datetime(2026, 11, 7, 8, 0, tzinfo=UTC)
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


@pytest.fixture(autouse=True)
def _no_leftover_jobs(app_engine):
    def clear():
        with app_engine.begin() as conn:
            conn.execute(text("DELETE FROM procrastinate_jobs"))

    clear()
    yield
    clear()


def _deps(app_engine, tmp_path, client, **overrides) -> JobDeps:
    values = {
        "database_url": "postgresql+psycopg://hausbuch_app@localhost/unused",
        "iban_hmac_key": TEST_IBAN_KEY,
        "session_key": bytes(range(1, 33)),
        "rp_id": "testserver",
        "origin": "https://testserver",
        "blob_store": "local",
        "blob_root": tmp_path / "blobs",
        "ai_enabled": True,
        "anthropic_api_key": "sk-ant-test-not-a-key",
    } | overrides
    return JobDeps(
        engine=app_engine,
        settings=Settings(**values),
        blob_store=None,  # type: ignore[arg-type]  # matching reads no original
        model_client=client,
        clock=lambda: NOW,
    )


def _answer(*parts, confidence="high", ambiguous=False, model="fake-sonnet"):
    body = {
        "allocations": [
            {"category": c, "amount": a, "service_period": None, "recurring": r}
            for c, a, r in parts
        ],
        "confidence": confidence,
        "reasoning": "Synthetische Begründung.",
        "question": None,
        "ambiguous": ambiguous,
    }
    return text_response(json.dumps(body), model=model)


def _explained():
    body = {"reasoning": "Miete vom Mieterkonto, 20 € zu wenig.", "question": "Teilzahlung?"}
    return text_response(json.dumps(body))


def _script():
    """The model's answers in the order the lines ask them (booking order)."""
    return [
        _explained(),  # 1: the rent matcher's set bound for review is worded (explain)
        _answer(("insurance", "-312.40", True)),  # 2: auto-confirmed
        _answer(("other_expense", "-450.00", False), confidence="low", ambiguous=True),
        _answer(("repairs", "-450.00", False), model="fake-opus"),  # 3: the hard model
        text_response("kein JSON"),  # 4: unusable twice: gives up
        text_response('{"allocations": []}'),
        ModelCallError(retryable=True, status=529),  # 5: retried later
        _answer(("bank_fees", "-7.50", False)),  # 6: proposed
    ]


def _seed(world: World) -> list[uuid.UUID]:
    world.tenancy()
    world.set_auto_accept_llm(True)
    return [
        world.line(date(2025, 1, 3), "1260.00", iban=TENANT_IBAN, purpose="Miete"),
        world.line(date(2026, 3, 3), "-312.40", name="Allianz", purpose="Beitrag"),
        world.line(date(2026, 3, 4), "-450.00", name="Maler Schulz"),
        world.line(date(2026, 3, 5), "-99.00", name="Unbekannt"),
        world.line(date(2026, 3, 6), "-55.00", name="Später"),
        world.line(date(2026, 3, 7), "-7.50", name="Bank", purpose="Kontoführung"),
    ]


def _normalise(value, names: dict[str, str]):
    if isinstance(value, dict):
        return {k: _normalise(v, names) for k, v in value.items()}
    if isinstance(value, list):
        return [_normalise(v, names) for v in value]
    if isinstance(value, uuid.UUID):
        value = str(value)
    if isinstance(value, str):
        return _UUID.sub(lambda m: names.get(m.group(0), "<id>"), value)
    return value


def _snapshot(world: World, lines: list[uuid.UUID], events_before: int):
    names = {str(tx): f"line{i}" for i, tx in enumerate(lines)}
    names[str(world.property_id)] = "property"
    index = {tx: i for i, tx in enumerate(lines)}

    def read(conn):
        a = allocation_table.c
        rows = conn.execute(select(allocation_table).where(a.transaction_id.in_(lines))).all()
        allocations = sorted(
            (
                index[r.transaction_id],
                r.category,
                str(r.amount),
                r.status,
                r.method,
                str(r.confidence),
                r.reasoning,
                r.question,
                r.recurring,
                r.property_id is not None,
                r.ai_call_id is not None,
            )
            for r in rows
        )
        c = ai_call_table.c
        calls = [
            (index[r.transaction_id], r.job, r.model, r.error_code, r.output)
            for r in conn.execute(
                select(ai_call_table)
                .where(c.transaction_id.in_(lines))
                .order_by(c.transaction_id, c.created_at, c.id)
            ).all()
        ]
        calls.sort(key=lambda call: call[0])  # stable: each line's calls stay in order
        e = event_table.c
        events = [
            (
                r.type,
                r.entity_type,
                names.get(str(r.entity_id), "<id>"),
                r.actor_type,
                r.actor_id,
                _normalise(r.payload, names),
            )
            for r in conn.execute(select(event_table).order_by(e.seq)).all()
        ][events_before:]
        links = sorted(
            json.dumps(_normalise(dict(r._mapping), names), default=str, sort_keys=True)
            for r in conn.execute(select(link_table)).all()
        )
        return allocations, calls, events, links

    return world.query(read)


def _event_count(world: World) -> int:
    return world.query(lambda c: c.execute(select(event_table.c.id)).all().__len__())


def _jobs(app_engine, workspace_id):
    with app_engine.begin() as conn:
        return conn.execute(
            text(
                "SELECT task_name, args, lock, scheduled_at FROM procrastinate_jobs"
                " WHERE status = 'todo' AND args->>'workspace_id' = :ws ORDER BY id"
            ),
            {"ws": str(workspace_id)},
        ).all()


def test_one_job_per_import_matches_exactly_as_one_job_per_line(
    app_engine, fresh_workspaces, tmp_path
):
    per_line = World(app_engine, fresh_workspaces[0])
    batched = World(app_engine, fresh_workspaces[1])
    lines_a, lines_b = _seed(per_line), _seed(batched)
    before_a, before_b = _event_count(per_line), _event_count(batched)

    # Today's path: one match_transaction per line, in booking order, each its first attempt.
    deps_a = _deps(app_engine, tmp_path, FakeModelClient(_script()))
    waits = {}
    for tx in lines_a:
        try:
            run_match_transaction(deps_a, workspace_id=per_line.ws, transaction_id=tx, attempt=0)
        except RetryLater as later:
            waits[tx] = later.wait_s
    assert waits == {lines_a[4]: 10}

    # One job for the import.
    deps_b = _deps(app_engine, tmp_path, FakeModelClient(_script()))
    count = run_match_import(
        deps_b, workspace_id=batched.ws, import_id=batched.import_id, attempt=0
    )
    assert count == len(lines_b)
    assert deps_b.model_client.script == []  # every scripted answer asked, in the same order
    queued_a = [j.task_name for j in _jobs(app_engine, per_line.ws)]
    queued_b = _jobs(app_engine, batched.ws)
    (job,) = [j for j in queued_b if j.task_name == "match_transaction"]
    # Whatever else the lines' writes queued (the judge job), queued alike.
    assert queued_a == [j.task_name for j in queued_b if j is not job]
    assert job.task_name == "match_transaction" and job.lock == f"tx:{lines_b[4]}"
    assert job.args == {
        "workspace_id": str(batched.ws),
        "transaction_id": str(lines_b[4]),
        "retried": "1",
    }
    assert job.scheduled_at is not None  # after the line's own retry wait (10 s)

    assert _snapshot(per_line, lines_a, before_a) == _snapshot(batched, lines_b, before_b)
    assert [r.body() for r in deps_a.model_client.requests] == [
        r.body() for r in deps_b.model_client.requests
    ]

    # The handed-over line runs as its second attempt, as its own job's retry would have.
    retry = [_answer(("bank_fees", "-55.00", False))]
    deps_a = _deps(app_engine, tmp_path, FakeModelClient(list(retry)))
    run_match_transaction(deps_a, workspace_id=per_line.ws, transaction_id=lines_a[4], attempt=1)
    deps_b = _deps(app_engine, tmp_path, FakeModelClient(list(retry)))
    context = SimpleNamespace(
        additional_context={DEPS_KEY: deps_b}, job=SimpleNamespace(attempts=0)
    )
    tasks.match_transaction(context, **job.args)  # type: ignore[arg-type]
    assert _snapshot(per_line, lines_a, before_a) == _snapshot(batched, lines_b, before_b)
    snapshot = _snapshot(batched, lines_b, before_b)
    assert {a[0] for a in snapshot[0]} == {0, 1, 2, 4, 5}  # line 3 gave up: no rows

    # A second run (a retry, or the stalled sweep after a restart) writes nothing new.
    quiet = _deps(app_engine, tmp_path, FakeModelClient(), ai_enabled=False)
    run_match_import(quiet, workspace_id=batched.ws, import_id=batched.import_id, attempt=1)
    assert _snapshot(batched, lines_b, before_b) == snapshot


def test_a_retried_line_s_job_counts_its_first_run_as_the_second_attempt(
    app_engine, fresh_workspaces, tmp_path
):
    """D441: a line handed over by match_import is not asked once more than its own job's
    retries would have asked it: its job's runs are attempts 1, 2 and 3, then it gives up."""
    world = World(app_engine, fresh_workspaces[0])
    tx = world.line(date(2026, 3, 6), "-55.00", name="Später")
    busy = ModelCallError(retryable=True, status=529)
    deps = _deps(app_engine, tmp_path, FakeModelClient([busy, busy, busy]))
    args = {"workspace_id": str(world.ws), "transaction_id": str(tx), "retried": "1"}
    waits = []
    for attempts in (0, 1):
        context = SimpleNamespace(
            additional_context={DEPS_KEY: deps}, job=SimpleNamespace(attempts=attempts)
        )
        with pytest.raises(RetryLater) as later:
            tasks.match_transaction(context, **args)  # type: ignore[arg-type]
        waits.append(later.value.wait_s)
    assert waits == [60, 300]  # attempts 1 and 2, as the per-line job's retries
    context = SimpleNamespace(additional_context={DEPS_KEY: deps}, job=SimpleNamespace(attempts=2))
    tasks.match_transaction(context, **args)  # type: ignore[arg-type]  # attempt 3: gives up
