"""The AI health behind „KI ist aus“ (phase 10 §7.59 4, D668): every model call's outcome moves
the workspace's `ai_health` row from one place (ai.provenance.record_ai_call), GET /api/ai/health
reads it, and a health write that fails never breaks the AI job."""

from datetime import UTC, datetime, timedelta

import pytest
from api_support import ok
from sqlalchemy import Column, MetaData, Table, func, select

from hausbuch.ai.client import ModelCallError, ModelRequest
from hausbuch.ai.fake import text_response
from hausbuch.ai.provenance import record_ai_call
from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import ai_call, ai_health
from hausbuch.schemas.ai import AiJob
from hausbuch.services import ai_health as health_service

pytestmark = pytest.mark.db

ON = {"off": False, "reason": None, "since": None}
REQUEST = ModelRequest(
    job=AiJob.EXPLAIN,  # the plan explanation: no document or line to name
    model="claude-test",
    prompt_version="p1",
    system="s",
    content=[{"type": "text", "text": "x"}],
    max_tokens=10,
)
T0 = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)


def _call(engine, ws, *, failure=None, now=None):
    """One recorded call, as a job records it; `now` dates the health write."""
    with workspace_transaction(engine, ws) as conn:
        if now is None:
            if failure is None:
                return record_ai_call(
                    conn, workspace_id=ws, request=REQUEST, response=text_response("{}")
                )
            return record_ai_call(conn, workspace_id=ws, request=REQUEST, failure=failure)
        record_ai_call(
            conn,
            workspace_id=ws,
            request=REQUEST,
            response=text_response("{}") if failure is None else None,
            failure=failure,
            health=False,
        )
        health_service.record_outcome(conn, ws, failure=failure, now=now)


def _row(engine, ws):
    with workspace_transaction(engine, ws) as conn:
        return conn.execute(select(ai_health)).mappings().first()


UNREACHABLE = ModelCallError(retryable=True, status=529)
ERROR = ModelCallError(retryable=False, status=400)


def test_three_terminal_failures_in_a_row_turn_it_off_and_a_success_clears_it(
    client_a, client_b, auth_a, app_engine
):
    ws = auth_a.workspace_id
    assert ok(client_a.get("/api/ai/health")) == ON  # no row yet
    _call(app_engine, ws)
    assert _row(app_engine, ws)["failures_in_row"] == 0
    _call(app_engine, ws, failure=ERROR)
    _call(app_engine, ws, failure=UNREACHABLE)  # neither counts nor resets the count
    _call(app_engine, ws, failure=ERROR)
    assert ok(client_a.get("/api/ai/health")) == ON
    _call(app_engine, ws, failure=ERROR)
    row = _row(app_engine, ws)
    assert (row["failures_in_row"], row["failure_reason"]) == (3, "error")
    assert row["last_success_at"] < row["failing_since"] <= row["last_failure_at"]
    body = ok(client_a.get("/api/ai/health"))
    assert (body["off"], body["reason"]) == (True, "error")
    assert datetime.fromisoformat(body["since"]) == row["failing_since"]
    assert ok(client_b.get("/api/ai/health")) == ON  # the other workspace's own row (none)

    _call(app_engine, ws)
    row = _row(app_engine, ws)
    assert (row["failures_in_row"], row["failure_reason"], row["failing_since"]) == (0, None, None)
    assert row["last_failure_at"] is not None  # kept: when it last failed
    assert ok(client_a.get("/api/ai/health")) == ON


def test_retryable_failures_never_count_toward_three(client_a, auth_a, app_engine):
    """The spec's „three terminal failures in a row“: an unreachable provider lights the bar
    only through the 30 minutes."""
    ws = auth_a.workspace_id
    for _ in range(5):
        _call(app_engine, ws, failure=UNREACHABLE)
    row = _row(app_engine, ws)
    assert (row["failures_in_row"], row["failure_reason"]) == (0, "unreachable")
    assert row["failing_since"] is not None
    assert ok(client_a.get("/api/ai/health")) == ON


def test_saving_or_deleting_the_ai_key_clears_the_bar(client_a, auth_a, app_engine):
    ws = auth_a.workspace_id
    _call(app_engine, ws, failure=ModelCallError(retryable=False, status=401))
    assert ok(client_a.get("/api/ai/health"))["off"] is True
    # another key changes nothing
    ok(client_a.put("/api/app-secrets/etherscan_key", json={"value": "etherscan-typed-1"}))
    assert ok(client_a.get("/api/ai/health"))["off"] is True

    ok(client_a.put("/api/app-secrets/anthropic_api_key", json={"value": "sk-ant-typed-1"}))
    assert ok(client_a.get("/api/ai/health")) == ON
    row = _row(app_engine, ws)
    assert (row["failures_in_row"], row["failure_reason"], row["failing_since"]) == (0, None, None)
    assert row["last_failure_at"] is not None  # the times stay

    _call(app_engine, ws, failure=ModelCallError(retryable=False, status=400, limit=True))
    assert ok(client_a.get("/api/ai/health"))["reason"] == "limit"
    assert client_a.delete("/api/app-secrets/anthropic_api_key").status_code == 204
    assert ok(client_a.get("/api/ai/health")) == ON


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        (ModelCallError(retryable=False, status=400, limit=True), "limit"),
        (ModelCallError(retryable=False, status=401), "auth"),
        (ModelCallError(retryable=False, status=403), "auth"),
    ],
)
def test_one_limit_or_access_answer_turns_it_off(client_a, auth_a, app_engine, failure, reason):
    _call(app_engine, auth_a.workspace_id, failure=failure)
    body = ok(client_a.get("/api/ai/health"))
    assert (body["off"], body["reason"]) == (True, reason)


def test_one_other_error_is_counted_but_leaves_it_on(client_a, auth_a, app_engine):
    _call(app_engine, auth_a.workspace_id, failure=ERROR)
    assert _row(app_engine, auth_a.workspace_id)["failure_reason"] == "error"
    assert ok(client_a.get("/api/ai/health")) == ON


def test_a_streak_of_30_minutes_turns_it_off(client_a, auth_a, app_engine):
    ws = auth_a.workspace_id
    _call(app_engine, ws, failure=UNREACHABLE, now=T0)
    _call(app_engine, ws, failure=UNREACHABLE, now=T0 + timedelta(minutes=29))
    assert ok(client_a.get("/api/ai/health")) == ON
    _call(app_engine, ws, now=T0 + timedelta(minutes=29, seconds=30))  # a success between
    _call(app_engine, ws, failure=UNREACHABLE, now=T0 + timedelta(minutes=31))
    assert ok(client_a.get("/api/ai/health")) == ON  # a new streak of one
    _call(app_engine, ws, failure=UNREACHABLE, now=T0 + timedelta(minutes=61))
    body = ok(client_a.get("/api/ai/health"))
    assert (body["off"], body["reason"]) == (True, "unreachable")
    assert datetime.fromisoformat(body["since"]) == T0 + timedelta(minutes=31)


def test_a_failing_health_write_never_breaks_the_job(auth_a, app_engine, monkeypatch):
    """The write runs in its own savepoint: when it fails, the ai_call row and the rest of the
    job's transaction still commit."""
    ws = auth_a.workspace_id
    broken = Table(
        "no_such_table",
        MetaData(),
        *(Column(c.name, c.type, primary_key=c.primary_key) for c in ai_health.c),
    )
    monkeypatch.setattr(health_service, "ai_health", broken)
    call_id = _call(app_engine, ws, failure=UNREACHABLE)
    with workspace_transaction(app_engine, ws) as conn:
        assert conn.execute(select(ai_call.c.id).where(ai_call.c.id == call_id)).scalar_one()
        assert conn.execute(select(func.count()).select_from(ai_health)).scalar_one() == 0


def test_a_failure_the_job_made_up_leaves_the_health_alone(auth_a, app_engine):
    ws = auth_a.workspace_id
    with workspace_transaction(app_engine, ws) as conn:
        record_ai_call(conn, workspace_id=ws, request=REQUEST, failure=UNREACHABLE, health=False)
    assert _row(app_engine, ws) is None
