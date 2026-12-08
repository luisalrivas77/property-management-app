"""Phase 10 §7.34 (b), D442–D447: while the household's background jobs write, a person's page
is served the last figures, flagged as updating; never after their own write, never another
workspace's, never older than the batch's start or than STALE_FOR, never a tax figure.

A held answer served as current would show an outdated figure without a word, the failure this
module exists to prevent; so each rule has its own test, through the whole app."""

import logging
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import procrastinate
import procrastinate.testing
import pytest
from api_support import TOKEN_A, auth_for, client_for, new_property, ok
from sqlalchemy import text

from hausbuch.api.kept_answers import KEPT_ROUTES, jobs_waiting, read_data_version
from hausbuch.api.kept_stale import (
    NEVER_STALE,
    STALE_FOR,
    STALE_ROUTES,
    UPDATING_HEADER,
    WAITING_GRACE,
)
from hausbuch.api.logging import REQUEST_LOGGER
from hausbuch.db.session import workspace_transaction
from hausbuch.jobs import enqueue
from hausbuch.jobs.tasks import DEPS_KEY, in_batch, register_tasks

pytestmark = pytest.mark.db

HEADER = UPDATING_HEADER.decode()
T0 = datetime(2026, 12, 7, 22, 51, tzinfo=UTC)


@pytest.fixture
def now():
    return [T0]


@pytest.fixture
def kept(api_app, now):
    store = api_app.state.kept_answers
    store.clock = lambda: now[0]
    store.stale.clock = lambda: now[0]
    return store


@pytest.fixture(autouse=True)
def _no_leftover_jobs(app_engine):
    def clear():
        with app_engine.begin() as conn:
            conn.execute(text("DELETE FROM procrastinate_jobs"))

    clear()
    yield
    clear()


def _job_write(app_engine, ws, name="Vom Job") -> None:
    """A committed write by a background job (outside any person's request)."""
    with workspace_transaction(app_engine, ws) as conn:
        conn.execute(
            text("INSERT INTO owner (workspace_id, full_name) VALUES (:ws, :name)"),
            {"ws": ws, "name": name},
        )


def _start(kept, app_engine, ws) -> None:
    kept.stale.job_started(ws, lambda: read_data_version(app_engine, ws))


def _end(kept, ws, waiting=False) -> None:
    kept.stale.job_ended(ws, lambda: waiting)


def _names(response) -> list[str]:
    return sorted(o["full_name"] for o in response.json())


# --- What is served, and the flag ------------------------------------------------------------


def test_a_jobs_write_during_a_batch_serves_the_last_answer_flagged(
    client_a, kept, app_engine, auth_a, caplog
):
    caplog.set_level(logging.INFO, logger=REQUEST_LOGGER)
    ws = auth_a.workspace_id
    first = client_a.get("/api/owners")
    assert first.status_code == 200 and HEADER not in first.headers
    _start(kept, app_engine, ws)
    _job_write(app_engine, ws)
    second = client_a.get("/api/owners")
    assert second.content == first.content and second.headers[HEADER] == "1"
    assert kept.counters.updating == 1
    line = [r.fields for r in caplog.records if r.name == REQUEST_LOGGER][-1]
    assert line["kept"] == "updating" and line["kept_updating"]["behind"] == 1
    _end(kept, ws)  # the batch is done: the next load computes
    third = client_a.get("/api/owners")
    assert _names(third) == ["Vom Job"] and HEADER not in third.headers


def test_without_a_batch_a_write_is_seen_at_once(client_a, kept, app_engine, auth_a):
    ok(client_a.get("/api/owners"))
    _job_write(app_engine, auth_a.workspace_id)  # a write outside the API, no job running
    response = client_a.get("/api/owners")
    assert _names(response) == ["Vom Job"] and HEADER not in response.headers


def test_a_persons_own_write_is_seen_at_once_and_held_from_then_on(
    client_a, kept, app_engine, auth_a
):
    ws = auth_a.workspace_id
    ok(client_a.get("/api/properties"))
    _start(kept, app_engine, ws)
    _job_write(app_engine, ws)
    new_property(client_a, label="Eben angelegt")  # the person's own write, during the batch
    after = client_a.get("/api/properties")
    assert [p["label"] for p in after.json()] == ["Eben angelegt"]
    assert HEADER not in after.headers
    _job_write(app_engine, ws, "Noch ein Job")
    again = client_a.get("/api/properties")  # held after the person's write: it is in it
    assert again.headers[HEADER] == "1"
    assert [p["label"] for p in again.json()] == ["Eben angelegt"]


def test_another_members_write_is_seen_at_once_too(api_app, kept, sessions, app_engine, auth_a):
    ws = auth_a.workspace_id
    other = auth_for(ws)
    sessions["c" * 43] = other
    first, second = client_for(api_app, TOKEN_A), client_for(api_app, "c" * 43)
    ok(first.get("/api/properties"))
    _start(kept, app_engine, ws)
    _job_write(app_engine, ws)
    new_property(second, label="Vom Partner")
    response = first.get("/api/properties")
    assert HEADER not in response.headers
    assert [p["label"] for p in response.json()] == ["Vom Partner"]


def test_nothing_is_served_stale_while_a_persons_write_runs(client_a, kept, app_engine, auth_a):
    ws = auth_a.workspace_id
    ok(client_a.get("/api/owners"))
    _start(kept, app_engine, ws)
    _job_write(app_engine, ws)
    kept.stale.write_began()  # a write request whose answer is still being sent
    assert HEADER not in client_a.get("/api/owners").headers
    kept.stale.write_ended()
    _job_write(app_engine, ws, "Zweiter")
    # The answer computed while the write ran is not served after it: its generation is old.
    response = client_a.get("/api/owners")
    assert HEADER not in response.headers and _names(response) == ["Vom Job", "Zweiter"]


def test_another_workspace_never_gets_a_held_answer(client_a, client_b, kept, app_engine, auth_a):
    """Workspace A's answer is held and A's batch runs; B's request finds nothing of A's."""
    ws = auth_a.workspace_id
    _job_write(app_engine, ws, "Nur A")
    ok(client_a.get("/api/owners"))
    _start(kept, app_engine, ws)
    _job_write(app_engine, ws, "A später")
    b = client_b.get("/api/owners")
    assert b.json() == [] and HEADER not in b.headers
    assert client_a.get("/api/owners").headers[HEADER] == "1"


# --- The bounds ------------------------------------------------------------------------------


def test_never_an_answer_older_than_the_batchs_start(client_a, kept, app_engine, auth_a):
    ws = auth_a.workspace_id
    ok(client_a.get("/api/owners"))  # held at version V
    _job_write(app_engine, ws, "Vorher")  # V + 1, before any job of the batch ran
    _start(kept, app_engine, ws)  # the batch starts at V + 1
    _job_write(app_engine, ws, "Im Job")
    response = client_a.get("/api/owners")
    assert HEADER not in response.headers and _names(response) == ["Im Job", "Vorher"]


@pytest.mark.parametrize(
    ("after", "served"), [(STALE_FOR, True), (STALE_FOR + timedelta(seconds=1), False)]
)
def test_never_stale_for_longer_than_the_bound(
    client_a, kept, app_engine, auth_a, now, after, served
):
    ws = auth_a.workspace_id
    ok(client_a.get("/api/owners"))
    _start(kept, app_engine, ws)
    _job_write(app_engine, ws)
    now[0] = T0 + after
    assert (HEADER in client_a.get("/api/owners").headers) is served


def test_the_bound_counts_from_the_batchs_start_for_an_older_answer(
    client_a, kept, app_engine, auth_a, now
):
    """An answer kept an hour before the batch is out of date only since the batch began."""
    ws = auth_a.workspace_id
    now[0] = T0 - timedelta(hours=1)
    ok(client_a.get("/api/owners"))
    now[0] = T0
    _start(kept, app_engine, ws)
    _job_write(app_engine, ws)
    assert client_a.get("/api/owners").headers[HEADER] == "1"
    now[0] = T0 + STALE_FOR + timedelta(seconds=1)
    assert HEADER not in client_a.get("/api/owners").headers


def test_a_new_day_is_never_served_yesterdays_answer(client_a, kept, app_engine, auth_a, now):
    ws = auth_a.workspace_id
    now[0] = datetime(2026, 12, 7, 22, 59, 30, tzinfo=UTC)  # 23:59:30 in Berlin
    ok(client_a.get("/api/owners"))
    _start(kept, app_engine, ws)
    _job_write(app_engine, ws)
    now[0] = datetime(2026, 12, 7, 23, 0, 30, tzinfo=UTC)  # the next day in Berlin
    assert HEADER not in client_a.get("/api/owners").headers


def test_a_tax_figure_is_never_served_stale(client_a, kept, app_engine, auth_a):
    ws = auth_a.workspace_id
    first = client_a.get("/api/tax/anlage-n/years")
    assert first.status_code == 200
    _start(kept, app_engine, ws)
    _job_write(app_engine, ws)
    assert HEADER not in client_a.get("/api/tax/anlage-n/years").headers
    assert kept.counters.updating == 0


def test_every_kept_route_may_be_stale_or_is_named_with_a_reason():
    assert STALE_ROUTES.isdisjoint(NEVER_STALE)
    assert set(KEPT_ROUTES) == STALE_ROUTES | set(NEVER_STALE)
    tax = [t for t in STALE_ROUTES if "tax" in t or "anlage" in t or "export" in t]
    assert tax == []


# A field of these names is a computed tax figure; a stale-allowed answer never carries one.
# Booked taxes (`tax_withheld_eur`, `distributions_tax_eur`, a payment's `tax_eur`), a label's
# `tax_year` and an owner's typed `church_tax` / `tax_state` / `tax_id_ref` are not (D446).
_BOOKED_OR_LABEL = {
    "refunds",  # the goal's bridge: spending categories whose window mean is below 0
    "tax_year",
    "tax_withheld_eur",
    "distributions_tax_eur",
    "tax_eur",
    "church_tax",
    "tax_state",
    "tax_id_ref",
}


def test_no_stale_allowed_answer_carries_a_computed_tax_figure(tmp_path):
    from api_support import FakeResolver, make_settings
    from sqlalchemy import create_engine

    from hausbuch.api.app import create_app
    from hausbuch.storage import LocalBlobStore

    engine = create_engine("postgresql+psycopg://")  # never connects
    app = create_app(
        make_settings(tmp_path), engine, LocalBlobStore(tmp_path / "blobs"), FakeResolver({})
    )
    document = app.openapi()
    engine.dispose()
    schemas = document["components"]["schemas"]

    def refs(node, out):
        if isinstance(node, dict):
            if "$ref" in node:
                out.append(node["$ref"].rsplit("/", 1)[-1])
            for value in node.values():
                refs(value, out)
        elif isinstance(node, list):
            for value in node:
                refs(value, out)

    def fields(name, seen):
        if name in seen:
            return set()
        seen.add(name)
        found = set()
        for field, spec in (schemas[name].get("properties") or {}).items():
            if any(w in field.lower() for w in ("tax", "refund", "anlage", "afa")):
                found.add(field)
            nested: list[str] = []
            refs(spec, nested)
            for child in nested:
                found |= fields(child, seen)
        return found

    carrying = {}
    for template in STALE_ROUTES:
        nested: list[str] = []
        refs(document["paths"][template]["get"]["responses"]["200"], nested)
        found = set().union(*(fields(n, set()) for n in nested)) - _BOOKED_OR_LABEL
        if found:
            carrying[template] = sorted(found)
    assert carrying == {}


def test_internal_requests_are_never_served_stale(client_a, kept, app_engine, auth_a):
    import asyncio

    ws = auth_a.workspace_id
    ok(client_a.get("/api/owners"))
    _start(kept, app_engine, ws)
    _job_write(app_engine, ws)
    response = asyncio.run(kept.internal_get(auth_a, "/api/owners", {}))
    assert response.kept != "updating" and b"Vom Job" in response.body


# --- An answer computed across a job's commit (D445) ------------------------------------------


def test_an_answer_computed_across_a_jobs_commit_is_held_never_kept(
    client_a, kept, app_engine, auth_a
):
    ws = auth_a.workspace_id
    _start(kept, app_engine, ws)
    real_stamp = kept.stamp
    calls = []

    def stamp_then_commit(workspace_id):
        result = real_stamp(workspace_id)
        calls.append(result)
        if len(calls) == 1:
            _job_write(app_engine, workspace_id, "Während")
        return result

    kept.stamp = stamp_then_commit
    first = client_a.get("/api/owners")
    kept.stamp = real_stamp
    assert kept.counters.discarded == 1 and len(kept) == 0  # the store never sees it
    assert len(kept.stale) == 1
    assert not [k for k, _ in kept.items()]
    _job_write(app_engine, ws, "Danach")
    second = client_a.get("/api/owners")
    assert second.headers[HEADER] == "1" and second.content == first.content


def test_the_checks_never_compare_a_held_answer(client_a, kept, app_engine, auth_a):
    """With a held answer present and nothing in the store, the checks compare nothing; a
    check's emptying of the store drops the held answers too."""
    import asyncio

    ws = auth_a.workspace_id
    _start(kept, app_engine, ws)
    real_stamp = kept.stamp
    calls = []

    def stamp_then_commit(workspace_id):
        result = real_stamp(workspace_id)
        calls.append(result)
        if len(calls) == 1:
            _job_write(app_engine, workspace_id, "Während")
        return result

    kept.stamp = stamp_then_commit
    ok(client_a.get("/api/owners"))
    kept.stamp = real_stamp
    assert len(kept.stale) == 1 and len(kept) == 0
    assert asyncio.run(kept.compare_all()) == []
    assert asyncio.run(kept.check(0)) is None
    kept.clear()
    assert len(kept.stale) == 0


def test_a_real_jobs_batch_serves_flagged_while_it_runs_and_closes_after(
    client_a, kept, app_engine, auth_a
):
    """KeptAnswers.background_job as the worker runs it (jobs/tasks.in_batch): the version read
    at its start, the queue read at its end (nothing waits), against the real database."""
    ws = auth_a.workspace_id
    first = client_a.get("/api/owners")
    with kept.background_job(ws, "match_import"):
        assert kept.stale.batch(ws) is not None
        _job_write(app_engine, ws)
        during = client_a.get("/api/owners")
        assert during.headers[HEADER] == "1" and during.content == first.content
    assert kept.stale.batch(ws) is None
    after = client_a.get("/api/owners")
    assert HEADER not in after.headers and _names(after) == ["Vom Job"]
    with kept.background_job(ws, "kept_answers_warm_now"):  # writes nothing a page reads
        assert kept.stale.batch(ws) is None


# --- Batches -----------------------------------------------------------------------------------


def test_a_batch_waits_for_a_queued_job_then_closes(kept, app_engine, auth_a, now):
    ws = auth_a.workspace_id
    _start(kept, app_engine, ws)
    _end(kept, ws, waiting=True)
    assert kept.stale.batch(ws) is not None
    _start(kept, app_engine, ws)  # the queued job starts: the same batch
    start = kept.stale.batch(ws)
    assert start is not None and start.opened_at == T0
    _end(kept, ws, waiting=True)
    now[0] = T0 + WAITING_GRACE
    assert kept.stale.batch(ws) is None
    _start(kept, app_engine, ws)
    _end(kept, ws, waiting=False)
    assert kept.stale.batch(ws) is None


def _queue_line_job(app_engine, ws, in_s: int) -> None:
    with workspace_transaction(app_engine, ws) as conn:
        enqueue.enqueue_match_transaction(conn, workspace_id=ws, transaction_id=uuid.uuid4())
    with app_engine.begin() as conn:  # as a retry scheduled `in_s` seconds from now
        conn.execute(
            text(
                "UPDATE procrastinate_jobs SET scheduled_at = now() + make_interval(secs => :s)"
                " WHERE id = (SELECT max(id) FROM procrastinate_jobs)"
            ),
            {"s": in_s},
        )


def test_the_queue_counts_due_jobs_of_the_workspace_only(app_engine, auth_a):
    ws = auth_a.workspace_id
    assert jobs_waiting(app_engine, ws) is False
    _queue_line_job(app_engine, ws, 300)
    assert jobs_waiting(app_engine, ws) is False  # five minutes away
    with workspace_transaction(app_engine, ws) as conn:
        enqueue.enqueue_kept_warm(conn, workspace_id=ws)
    assert jobs_waiting(app_engine, ws) is False  # writes nothing a page reads
    _queue_line_job(app_engine, ws, 10)
    assert jobs_waiting(app_engine, ws) is True
    assert jobs_waiting(app_engine, uuid.uuid4()) is False


def test_every_sync_task_naming_a_workspace_runs_in_its_batch():
    seen = []

    class Store:
        def background_job(self, workspace_id, name):
            from contextlib import contextmanager

            @contextmanager
            def around():
                seen.append(("start", workspace_id, name))
                yield
                seen.append(("end", workspace_id, name))

            return around()

    ws = uuid.uuid4()
    context = SimpleNamespace(additional_context={DEPS_KEY: SimpleNamespace(kept_answers=Store())})
    run = in_batch("match_import", lambda ctx, **kw: seen.append(("run", kw["import_id"])))
    run(context, workspace_id=str(ws), import_id="i")
    assert seen == [("start", ws, "match_import"), ("run", "i"), ("end", ws, "match_import")]
    seen.clear()
    in_batch("scrub", lambda ctx, **kw: seen.append("run"))(context, timestamp=1)
    assert seen == ["run"]  # no workspace: no batch
    app = register_tasks(procrastinate.App(connector=procrastinate.testing.InMemoryConnector()))
    wrapped = {n for n, t in app.tasks.items() if getattr(t.func, "__wrapped__", None)}
    assert {"match_import", "match_transaction", "refresh_crypto", "sync_wallet"} <= wrapped
    assert "kept_answers_warm_now" not in wrapped  # async: never wrapped


def test_a_failing_version_read_opens_no_batch_and_the_job_runs(kept, auth_a):
    ws = auth_a.workspace_id
    kept.engine = None  # as in a process without the store's engine
    ran = []
    with kept.background_job(ws, "match_import"):
        ran.append(True)
    assert ran == [True] and kept.stale.batch(ws) is None
