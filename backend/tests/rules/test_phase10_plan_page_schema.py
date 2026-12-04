"""The plan's cards (phase 10 §7.11 (h), D306): every case of tests/fixtures/phase10/plan_page.yaml
through services.plan_page.page into the answer's models: the cards' figures fit the schema's
types (two places, signs, bounds), with the properties' labels and the to-dos. The share view
(„Zum Teilen“) was removed on 4 Dec 2026 with the plan page."""

import functools
import json

import pytest
from test_phase10_plan_page import FIXTURE, _inputs

from hausbuch.rules.goal import household_goal
from hausbuch.rules.goal.risks import plan_cards
from hausbuch.schemas.plan_page import PlanPage
from hausbuch.services.plan_page import page

LABEL = "Musterstraße 1, Erdgeschoss links"  # invented: a property label can be an address


@functools.cache
def _cards(case_id: str):
    case = next(c for c in FIXTURE.cases if c.id == case_id)
    inputs = _inputs(case)
    answer = household_goal(inputs.goal)
    return plan_cards(inputs, answer), answer, {p.key: LABEL for p in inputs.properties}


def _page(case) -> dict:
    cards, answer, labels = _cards(case.id)
    got = page(cards, answer, labels=labels, window=("2026-08", "2026-10"))
    text = got.model_dump_json(by_alias=True)
    PlanPage.model_validate_json(text)  # what the screen gets parses back
    return json.loads(text)


@pytest.mark.parametrize("case", FIXTURE.cases, ids=lambda c: c.id)
def test_the_cards_fit_the_schema(case) -> None:
    data = _page(case)
    assert "switches" not in data and "view" not in data
    assert "todos" in data
    for p in (data.get("assumptions") or {}).get("properties", []):
        assert p["label"] == LABEL
    if data.get("heute") is not None:
        assert data["heute"]["reserve_accounts"] == list(case.reserve_accounts)
