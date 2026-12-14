"""Phase 11 §11: the deduction routes over HTTP (the rules and the services have their own
tests: tests/rules/test_phase11_deductions.py, tests/db/test_services_deductions.py)."""

import pytest
from api_support import create, ok
from test_tax_guide_api import _allocate, _booked_line, sessions  # noqa: F401 (users exist)

pytestmark = pytest.mark.db


def _cards(client) -> list[dict]:
    got = ok(client.get("/api/tax/2026/deductions"))
    return [c for g in got["groups"] for c in g["cards"]]


def test_a_card_is_taken_over_once_dismissed_and_reopened(client_a, client_b):
    owner = create(client_a, "/api/owners", {"full_name": "Person A"})
    line = _booked_line(client_a, debit=True)
    _allocate(client_a, line, "hh_work_education")
    (card,) = _cards(client_a)
    assert card["deduction_key"] == "training"
    assert card["sources"][0]["amount"] == line["amount"]
    assert not {"purpose", "text"} & set(card["sources"][0])  # the purpose never leaves
    assert _cards(client_b) == []  # RLS

    body = card["proposal"] | {"owner_id": owner["id"]}
    saved = create(client_a, "/api/return-inputs", body)
    assert "from_candidate" not in saved
    again = client_a.post("/api/return-inputs", json=body)
    assert again.status_code == 409, again.text
    assert again.json()["constraint"] == "deduction.candidate_stale"
    got = ok(client_a.get("/api/tax/2026/deductions"))
    assert [c["key"] for c in got["confirmed"]] == [card["key"]]

    refused = client_a.post(
        f"/api/deduction-candidates/{card['key']}/dismiss", json={"reason": "private"}
    )
    assert refused.status_code == 409  # confirmed: it ends with its fact


def test_scan_answers_202_with_what_it_holds_back(client_a):
    got = client_a.post("/api/tax/2026/deductions/scan")
    assert got.status_code == 202, got.text
    # nothing waits, so no reason is given (held_back_reason, step 3 review)
    assert got.json() == {"queued": 0, "held_back": 0, "held_back_reason": None}
    assert client_a.get("/api/tax/1999/deductions").status_code == 422


def test_the_preview_is_a_read_of_one_open_card(client_a, client_b):
    """Phase 11 step 4: POST …/{key}/preview answers the card with what was typed, writes
    nothing, and is refused for a card that is not open (409) or of another workspace."""
    owner = create(client_a, "/api/owners", {"full_name": "Person A"})
    line = _booked_line(client_a, debit=True)
    _allocate(client_a, line, "hh_work_education")
    (card,) = _cards(client_a)
    assert card["missing"] == ["owner_id"]
    url = f"/api/tax/2026/deductions/{card['key']}/preview"
    got = ok(client_a.post(url, json={"owner_id": owner["id"]}))
    assert (got["key"], got["state"], got["missing"]) == (card["key"], "ready", [])
    assert got["label_de"] == "Fortbildung"
    assert got["sources"][0]["transaction_id"] == line["id"]
    assert _cards(client_a)[0]["state"] == "needs_input"  # nothing written
    assert client_b.post(url, json={}).status_code == 409  # RLS: not found there
    client_a.post(f"/api/deduction-candidates/{card['key']}/dismiss", json={"reason": "other"})
    stale = client_a.post(url, json={})
    assert stale.status_code == 409 and stale.json()["constraint"] == "deduction.candidate_stale"
