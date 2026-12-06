"""The planned events over HTTP (docs/phases/phase-10.md §7.25, D362–D368): GET
/api/household-events, POST /api/household-events/alone and /invest-months, and the events in
Durchspielen's preview and save. The world is tests/db/test_goal_path.py's with the goal's plan
adopted (rows INVENTED, round values), as test_household_play_api.py uses it; its day is
10 Apr 2027, so every event starts after March 2027, the newest closed month."""

import pytest
from api import test_household_play_api as play
from api_support import ok

pytestmark = pytest.mark.db

person = play.person
world = play.world

EVENTS = "/api/household-events"
ALONE = "/api/household-events/alone"
MONTHS = "/api/household-events/invest-months"
PREVIEW = play.PREVIEW
SAVE = play.SAVE
GOAL = play.GOAL
SCENARIOS = play.SCENARIOS

LEAVE = {
    "kind": "parental_leave",
    "from_month": "2027-09",
    "to_month": "2028-02",
    "lost_net": "2000.00",
    "elterngeld": "1300.00",
    "kindergeld": "259.00",
    "kindergeld_from": "2027-09",
}
KITCHEN = {
    "kind": "purchase",
    "label": "Küche",
    "from_month": "2028-04",
    "amount": "6000.00",
    "paid_from": "prepare",
}
CHILDCARE = {
    "kind": "new_cost",
    "code": "hh_childcare",
    "from_month": "2028-03",
    "amount": "400.00",
}


def _default(client) -> dict:
    (row,) = [r for r in ok(client.get(SCENARIOS)) if r["is_default"]]
    return row


def test_without_events_nothing_changes(client_a, world):
    play._adopted(client_a, world)
    got = ok(client_a.get(EVENTS))
    assert got["events"] == [] and got["months"] == []
    assert got["above"] is not None and got["above"]["months"] == 12
    assert got["kindergeld"] == "259.00"
    assert all(u.startswith("https://www.gesetze-im-internet.de/") for u in got["sources"])
    preview = ok(client_a.post(PREVIEW, json=play._saved_draft(client_a)))
    assert "events" not in preview  # a preview without events answers as before
    assert "events" not in _default(client_a)["levers"]


def test_a_preview_with_events_writes_nothing_and_prepares(client_a, world):
    play._adopted(client_a, world)
    before = play._counts(world)
    base = play._saved_draft(client_a)
    today = ok(client_a.post(PREVIEW, json=base))
    draft = {**base, "events": [LEAVE, KITCHEN, CHILDCARE]}
    got = ok(client_a.post(PREVIEW, json=draft))
    assert play._counts(world) == before
    events = got["events"]
    assert [e["index"] for e in events["events"]] == [0, 1, 2]
    leave, kitchen, childcare = events["events"]
    # 2,000 stop, 1,300 Elterngeld and 259 Kindergeld come: 441 a month for six months
    assert leave["monthly"] == "-441.00" and leave["months"] == 6
    assert leave["preparation"]["need"] == "2646.00"
    prep = kitchen["preparation"]
    assert prep["need"] == "6000.00"
    total = sum(float(prep[k]) for k in ("saved", "from_above", "from_reserve", "missing"))
    assert total == 6000.0
    assert childcare["preparation"] is None and childcare["monthly"] == "-400.00"
    # the months inside the leave, each with Elterngeld and Kindergeld as income
    months = [m for m in events["months"] if m["event_index"] == 0]
    assert [m["month"] for m in months] == [
        "2027-09",
        "2027-10",
        "2027-11",
        "2027-12",
        "2028-01",
        "2028-02",
    ]
    keys = [r["key"] for r in months[0]["income"]]
    assert keys == ["income_rest", "elterngeld", "kindergeld"]
    # the plan's months follow the events
    assert play._investable(got["plan"]) != play._investable(today["plan"])


def test_the_save_takes_the_events_into_the_plan(client_a, world):
    play._adopted(client_a, world)
    draft = {**play._saved_draft(client_a), "events": [LEAVE, KITCHEN]}
    preview = ok(client_a.post(PREVIEW, json=draft))
    saved = client_a.post(SAVE, json=draft)
    assert saved.status_code == 201, saved.text
    levers = _default(client_a)["levers"]
    assert [e["kind"] for e in levers["events"]] == ["parental_leave", "purchase"]
    got = ok(client_a.get(EVENTS))
    assert got["events"] == preview["events"]["events"]
    assert play._investable(ok(client_a.get(play.PLAN))) == play._investable(preview["plan"])
    # the followed plan was adopted again on the events (D367), so it is still tracked
    goal = ok(client_a.get(GOAL))
    assert goal["choice"]["investment"] == "path"
    # saving the same draft again writes nothing
    before = play._counts(world)
    again = client_a.post(SAVE, json=draft)
    assert again.status_code == 201, again.text
    assert play._counts(world) == before


def test_refusals_write_nothing(client_a, world):
    play._adopted(client_a, world)
    base = play._saved_draft(client_a)
    before = play._counts(world)
    leave_change = {
        "monthly_net": "-700.00",
        "from_month": "2027-11",
        "to_month": "2027-12",
        "note_code": "parental_leave",
    }
    overlap = {**base, "income_changes": [leave_change], "events": [LEAVE]}
    for path in (PREVIEW, SAVE):
        got = client_a.post(path, json=overlap)
        assert got.status_code == 422, got.text
        assert got.json()["code"] == "household_scenario.event_overlaps"
    stranger = {**base, "events": [{**LEAVE, "owner_id": "00000000-0000-4000-8000-000000000001"}]}
    got = client_a.post(SAVE, json=stranger)
    assert got.status_code == 422, got.text
    assert got.json()["code"] == "household_scenario.event_invalid"
    income = {**base, "events": [{**CHILDCARE, "code": "hh_salary"}]}
    got = client_a.post(SAVE, json=income)
    assert got.status_code == 422, got.text
    assert got.json()["code"] == "household_scenario.event_invalid"
    shape = {**base, "events": [{"kind": "purchase", "from_month": "2027-01"}]}
    assert client_a.post(SAVE, json=shape).status_code == 422
    assert play._counts(world) == before


def test_this_event_alone(client_a, world):
    play._adopted(client_a, world)
    got = ok(client_a.post(ALONE, json={"event": KITCHEN}))
    assert got["row"]["preparation"]["need"] == "6000.00"
    assert got["without"] is not None
    if got["month"] is not None:
        assert isinstance(got["months_later"], int) and got["months_later"] >= 0


def test_the_months_above_the_reserve(client_a, world):
    play._adopted(client_a, world)
    before = play._counts(world)
    got = client_a.post(MONTHS, json={"months": 6})
    assert got.status_code == 201, got.text
    assert got.json()["levers"]["above_target_months"] == 6
    assert ok(client_a.get(EVENTS))["above"]["months"] == 6
    after = play._counts(world)
    assert after[0] > before[0]
    again = client_a.post(MONTHS, json={"months": 6})
    assert again.status_code == 201
    assert play._counts(world) == after
    assert client_a.post(MONTHS, json={"months": 0}).status_code == 422
