"""Phase 10 §7.47 3 (D636, Luis: „Update right after a plan change“): the sell plan's ready
marks are recorded right after a write that changes the default household scenario's plan
(its goal, adopted path or goal choice; a withdraw), not only after the next price run; a
write that changes nothing of the plan records nothing, and a failure never undoes the write.
The marks themselves are tests/db/test_sell_plan.py."""

import pytest
from api_support import create, ok
from test_goal_path_api import GOAL, SCENARIOS, sessions  # noqa: F401

from hausbuch.services import sell_plan

pytestmark = pytest.mark.db


@pytest.fixture
def recorded(monkeypatch) -> list:
    calls: list = []
    monkeypatch.setattr(
        sell_plan, "record_marks", lambda ctx, today, goal=None: calls.append(goal) or 0
    )
    return calls


def test_a_plan_change_records_the_marks_and_other_writes_do_not(
    client_a,
    sessions,  # noqa: F811
    recorded,
):
    row = create(
        client_a, SCENARIOS, {"name": "Basis", "is_default": True, "levers": {"goal": GOAL}}
    )
    assert len(recorded) == 1  # a goal set
    other = create(client_a, SCENARIOS, {"name": "Idee", "is_default": False, "levers": {}})
    assert len(recorded) == 1  # not the default
    renamed = create(
        client_a,
        SCENARIOS,
        {
            "name": "Basis 2",
            "is_default": True,
            "supersedes_id": row["id"],
            "levers": {"goal": GOAL},
        },
    )
    assert len(recorded) == 1  # the default's plan unchanged
    changed = create(
        client_a,
        SCENARIOS,
        {
            "name": "Basis 2",
            "is_default": True,
            "supersedes_id": renamed["id"],
            "levers": {"goal": GOAL | {"target": "260000.00"}},
        },
    )
    assert len(recorded) == 2  # the goal changed
    ok(client_a.post(f"{SCENARIOS}/{other['id']}/withdraw"), 201)
    assert len(recorded) == 2
    ok(client_a.post(f"{SCENARIOS}/{changed['id']}/withdraw"), 201)
    assert len(recorded) == 3  # the plan dropped


def test_a_failure_never_undoes_the_plan_write(client_a, sessions, monkeypatch):  # noqa: F811
    def broken(ctx, today, goal=None):
        raise RuntimeError("boom")

    monkeypatch.setattr(sell_plan, "record_marks", broken)
    row = create(
        client_a, SCENARIOS, {"name": "Basis", "is_default": True, "levers": {"goal": GOAL}}
    )
    assert [r["id"] for r in ok(client_a.get(SCENARIOS))] == [row["id"]]
