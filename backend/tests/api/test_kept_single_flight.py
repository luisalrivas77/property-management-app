"""Phase 10 §7.22 (a) 1, D348: a kept route's GET that finds another request computing the same
key waits for it and is served what it stored; when that request stores nothing (a failure, a
refused answer, a check), the waiter computes its own. The route here is a stand-in app inside
the real middleware and store, so the test decides when the computation ends."""

import asyncio
import json

import pytest
from sqlalchemy import text

from hausbuch.api.kept_answers import AUTH_SCOPE_KEY, BYPASS_SCOPE_KEY, KeptAnswersMiddleware
from hausbuch.db.session import workspace_transaction

pytestmark = pytest.mark.db

PATH = "/api/properties"  # a kept route; the stand-in answers it


@pytest.fixture
def kept(api_app, app_engine, auth_a):
    store = api_app.state.kept_answers
    store.clear()
    with workspace_transaction(app_engine, auth_a.workspace_id) as conn:  # a data version row
        conn.execute(
            text("INSERT INTO owner (workspace_id, full_name) VALUES (:ws, 'X')"),
            {"ws": auth_a.workspace_id},
        )
    return store


class Route:
    """A stand-in route: counts its runs, waits for `release`, then answers (or fails)."""

    def __init__(self, outcomes: list[str]) -> None:
        self.outcomes = outcomes  # per run: "ok", "500" or "raise"
        self.runs = 0
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def __call__(self, scope, receive, send) -> None:
        outcome = self.outcomes[self.runs]
        self.runs += 1
        self.started.set()
        await self.release.wait()
        if outcome == "raise":
            raise RuntimeError("the route failed")
        status = 500 if outcome == "500" else 200
        body = json.dumps({"run": self.runs}).encode()
        await send({"type": "http.response.start", "status": status, "headers": []})
        await send({"type": "http.response.body", "body": body})


def _request(kept, route, auth, *, bypass: bool = False):
    sent: list[dict] = []
    scope = {
        "type": "http",
        "method": "GET",
        "path": PATH,
        "query_string": b"",
        "headers": [],
        AUTH_SCOPE_KEY: auth,
    }
    if bypass:
        scope[BYPASS_SCOPE_KEY] = True

    async def send(message):
        sent.append(message)

    async def run():
        try:
            await KeptAnswersMiddleware(route, kept)(scope, None, send)
        except RuntimeError:
            sent.append({"type": "raised"})
        return scope["state"].get("kept_answer"), sent

    return run()


def _body(sent) -> dict | None:
    bodies = [m["body"] for m in sent if m["type"] == "http.response.body"]
    return json.loads(bodies[0]) if bodies else None


def _two_at_once(kept, route, auth, *, first_bypass: bool = False):
    async def scenario():
        first = asyncio.create_task(_request(kept, route, auth, bypass=first_bypass))
        await route.started.wait()
        second = asyncio.create_task(_request(kept, route, auth))
        await asyncio.sleep(0.2)  # the second is waiting (or computing) by now
        route.release.set()
        return await first, await second

    return asyncio.run(scenario())


def test_two_requests_at_once_compute_once_and_both_get_the_answer(kept, auth_a):
    route = Route(["ok", "ok"])
    (first, sent_first), (second, sent_second) = _two_at_once(kept, route, auth_a)
    assert route.runs == 1
    assert (first, second) == ("stored", "joined")
    assert _body(sent_first) == _body(sent_second) == {"run": 1}
    assert kept.counters.joined == 1
    assert not kept._flights  # nothing in flight once both ended


@pytest.mark.parametrize("outcome", ["raise", "500"])
def test_when_the_first_stores_nothing_the_second_computes_its_own(kept, auth_a, outcome):
    route = Route([outcome, "ok"])
    (first, sent_first), (second, sent_second) = _two_at_once(kept, route, auth_a)
    assert route.runs == 2
    assert second == "stored"
    assert _body(sent_second) == {"run": 2}
    if outcome == "raise":
        assert sent_first[-1] == {"type": "raised"}
    assert not kept._flights


def test_a_check_is_never_waited_for(kept, auth_a):
    """A bypassed recomputation (the checks) leads nothing, so a person's request computes."""
    route = Route(["ok", "ok"])
    (first, _), (second, sent_second) = _two_at_once(kept, route, auth_a, first_bypass=True)
    assert route.runs == 2
    assert (first, second) == ("bypass", "stored")
    assert _body(sent_second) == {"run": 2}
