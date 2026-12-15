"""Phase 12 step 4 (§11, §12, D698): the Belegabruf routes with the fake runner.
Every route works end to end (permission, permission-list, unlock, fetch, view, decide)
and neither the PIN, the letter's code, the Hersteller-ID, the test e-mail nor an
identification number leaks in any response (including 409/422 errors) or log line."""

import json
import logging
from datetime import date

import pytest
from db.test_services_elster_belege import (
    CODE,
    EMAIL,
    HID,
    IDNR_A,
    IDNR_B,
    BelegeRunner,
    lstb,
    pers1,
)
from sqlalchemy import insert

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import app_user
from hausbuch.elster import fake
from hausbuch.elster.process import RunResult
from hausbuch.services import elster, elster_belege

pytestmark = pytest.mark.db

PIN = "pin-belege-4711"
SECRETS = (PIN, CODE, HID, IDNR_A, IDNR_B, EMAIL)


@pytest.fixture
def logs(caplog):
    caplog.set_level(logging.DEBUG)

    def text() -> str:
        return "\n".join(
            f"{r.getMessage()} {r.__dict__!r}"
            for r in caplog.records
            if r.name.split(".")[0] not in ("httpx", "httpx2")
        )

    return text


def _clean(response, logs) -> None:
    for secret in SECRETS:
        assert secret not in response.text, secret
        assert secret not in logs(), secret


@pytest.fixture
def setup(client_a, auth_a, app_engine, monkeypatch):
    with workspace_transaction(app_engine, auth_a.workspace_id) as conn:
        conn.execute(
            insert(app_user).values(
                id=auth_a.user_id,
                workspace_id=auth_a.workspace_id,
                email=f"{auth_a.user_id}@example.invalid",
                display_name="A",
            )
        )
    owners = [
        client_a.post("/api/owners", json={"full_name": name}).json()["id"]
        for name in ("Person A", "Person B")
    ]
    runner = BelegeRunner()
    monkeypatch.setattr(elster, "RUN", runner)
    monkeypatch.setattr(elster, "AVAILABLE", lambda: True)
    monkeypatch.setattr(elster, "INSTALLED", lambda: "45.2.6.0")
    monkeypatch.setattr(elster_belege, "HERSTELLER_ID", lambda conn, settings: HID)
    monkeypatch.setattr("hausbuch.api.routes.elster._today", lambda: date(2027, 3, 1))

    cert = client_a.put(
        "/api/elster/certificate",
        files={"file": ("cert.pfx", fake.certificate(PIN), "application/x-pkcs12")},
        data={"owner_id": owners[0], "pin": PIN},
    )
    assert cert.status_code == 200, cert.text
    for owner_id, idnr, birth in (
        (owners[0], IDNR_A, "1988-04-12"),
        (owners[1], IDNR_B, "1987-09-03"),
    ):
        r = client_a.put(
            "/api/elster/identity/owner",
            json={
                "subject_id": owner_id,
                "values": {"idnr": idnr, "birth_date": birth, "last_name": "Muster"},
            },
        )
        assert r.status_code == 200, r.text
    return owners, runner


def test_belege_routes_end_to_end_leak_no_secrets(client_a, setup, logs):
    (a, b), runner = setup

    # GET empty view
    empty = client_a.get("/api/tax/2026/elster/belege")
    assert empty.status_code == 200, empty.text
    assert empty.json()["belege"] == [] and empty.json()["permissions"] == []
    _clean(empty, logs)

    # Own data permission -> approved at once
    own = client_a.post(
        "/api/tax/2026/elster/belege/permission",
        json={"owner_id": a, "pin": PIN, "test": True},
    )
    assert own.status_code == 200, own.text
    assert own.json()["outcome"] == "ok"
    assert own.json()["permission"]["status"] == "genehmigt"
    assert own.json()["permission"]["route"] == "own"
    _clean(own, logs)

    # Other owner permission -> open, permission-list -> route=letter, unlock -> approved
    other = client_a.post(
        "/api/tax/2026/elster/belege/permission",
        json={"owner_id": b, "pin": PIN, "test": True, "test_email": EMAIL},
    )
    assert other.status_code == 200, other.text
    assert other.json()["permission"]["status"] == "offen"
    antrag_id = other.json()["permission"]["antrag_id"]
    _clean(other, logs)

    runner.by_kind["permission_list"] = [
        RunResult(
            answer={
                "ok": True,
                "code": 0,
                "stage": "process",
                "eric_version": "45.2.6.0",
                "permissions": [
                    {
                        "antrag_id": antrag_id,
                        "status": "offen",
                        "approve_by": "2027-03-31",
                        "procedure": "ERSATZVERFAHREN",
                        "idnr": IDNR_B,
                        "role": "fetcher",
                    }
                ],
            },
            error=None,
            seconds=0.1,
            peak_mb=None,
        )
    ]
    listed = client_a.post(
        "/api/tax/2026/elster/belege/permission-list",
        json={"owner_id": b, "pin": PIN, "test": True},
    )
    assert listed.status_code == 200, listed.text
    assert listed.json()["permission"]["route"] == "letter"
    _clean(listed, logs)

    unlocked = client_a.post(
        "/api/tax/2026/elster/belege/unlock",
        json={"owner_id": b, "code": CODE, "pin": PIN, "test": True},
    )
    assert unlocked.status_code == 200, unlocked.text
    assert unlocked.json()["permission"]["status"] == "genehmigt"
    _clean(unlocked, logs)

    # Fetch wage + master data for Person A
    runner.belege = [("VaSt_LStB", lstb(IDNR_A)), ("VaSt_Pers1", pers1(IDNR_A))]
    fetched = client_a.post(
        "/api/tax/2026/elster/belege/fetch",
        json={"owner_id": a, "pin": PIN, "test": True},
    )
    assert fetched.status_code == 200, fetched.text
    assert fetched.json()["outcome"] == "ok" and fetched.json()["fetched"] == 2
    _clean(fetched, logs)

    belege_rows = fetched.json()["view"]["belege"]
    wage_id = next(r["id"] for r in belege_rows if r["beleg_type"] == "VaSt_LStB")
    master_id = next(r["id"] for r in belege_rows if r["beleg_type"] == "VaSt_Pers1")

    # Take over wage certificate
    taken = client_a.post(
        "/api/tax/2026/elster/belege/decide",
        json={"beleg_id": wage_id, "decision": "take_over"},
    )
    assert taken.status_code == 200, taken.text
    wage_item = next(i for i in taken.json()["items"] if i["kind"] == "wage")
    assert wage_item["outcome"] == "confirmed"
    _clean(taken, logs)

    # Take master data into identity
    taken_id = client_a.post(
        "/api/tax/2026/elster/belege/decide",
        json={"beleg_id": master_id, "decision": "identity"},
    )
    assert taken_id.status_code == 200, taken_id.text
    master_item = next(i for i in taken_id.json()["items"] if i["kind"] == "master")
    assert master_item["outcome"] == "confirmed"
    _clean(taken_id, logs)

    # Fetched certificate document cannot be deleted via HTTP
    doc_id = next(r["document_id"] for r in belege_rows if r["beleg_type"] == "VaSt_Pers1")
    deleted = client_a.delete(f"/api/documents/{doc_id}")
    assert deleted.status_code == 409
    assert "document.delete_blocked.elster_beleg" in deleted.json()["codes"]


def test_invalid_belege_bodies_do_not_echo_pin_or_code(client_a, setup, logs):
    (a, _), _ = setup
    bad_unlock = client_a.post(
        "/api/tax/2026/elster/belege/unlock",
        json={"owner_id": "not-a-uuid", "code": CODE, "pin": PIN, "test": True},
    )
    assert bad_unlock.status_code == 422
    _clean(bad_unlock, logs)
    assert CODE not in json.dumps(bad_unlock.json())
    assert PIN not in json.dumps(bad_unlock.json())

    bad_code = client_a.post(
        "/api/tax/2026/elster/belege/unlock",
        json={"owner_id": a, "code": "BAD-CODE-SECRET", "pin": PIN, "test": True},
    )
    assert bad_code.status_code == 422
    assert "BAD-CODE-SECRET" not in bad_code.text
    _clean(bad_code, logs)

    wrong_pin = client_a.post(
        "/api/tax/2026/elster/belege/fetch",
        json={"owner_id": a, "pin": "wrong-pin-9999", "test": True},
    )
    assert wrong_pin.status_code == 409
    assert "wrong-pin-9999" not in wrong_pin.text
    assert "wrong-pin-9999" not in logs()
