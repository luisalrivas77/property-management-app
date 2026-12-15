"""Phase 12 step 3 (§12): the ELSTER routes with the fake runner. No route returns the
certificate, a PIN, the Hersteller-ID or an unmasked identification number, and neither the
PIN nor the identification number reaches the log (D691)."""

import json
import logging
import time
from datetime import date

import pytest
from sqlalchemy import insert

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import app_user
from hausbuch.elster import builder, fake, households, render
from hausbuch.rules.tax import registry
from hausbuch.services import elster
from hausbuch.services.elster_build import person_a

pytestmark = pytest.mark.db

PIN = "pin-4711-fixture"
HID = "40404"
IDNR = households.TEST_NUMBERS["{IDNR_A}"]
MAPPING = registry.elster_mapping(2026)
SECRETS = (PIN, HID, IDNR)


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
    runner = fake.FakeRunner()
    from db.test_services_elster import STATE_KEYS
    from rules.test_elster_blockers import CASES, inputs_of

    facts = {
        k: v
        for k, v in inputs_of(CASES["clean_year_no_blockers"]).model_dump().items()
        if k not in STATE_KEYS
    }

    def read_year(conn, settings, tax_year, *, today):
        first = str(person_a(conn))
        ids = {"A": first, "B": next(o for o in owners if o != first)}
        inputs = households.household("joint_two_employees_one_flat", hersteller_id=HID)
        placed = [o.model_copy(update={"owner_id": ids[o.person]}) for o in inputs.owners]
        inputs = inputs.model_copy(update={"owners": placed, "test": False})
        built = builder.build(inputs, MAPPING)
        return elster.Year(inputs, built, MAPPING, render.render(built.values, MAPPING), facts)

    monkeypatch.setattr(elster, "RUN", runner)
    monkeypatch.setattr(elster, "AVAILABLE", lambda: True)
    monkeypatch.setattr(elster, "INSTALLED", lambda: "45.2.6.0")
    monkeypatch.setattr(elster, "READ_YEAR", read_year)
    # the year is over (elster.before_year_end blocks a 2026 send before 1 Jan 2027)
    monkeypatch.setattr("hausbuch.api.routes.elster._today", lambda: date(2027, 3, 1))
    return owners, runner


def _clean(response, logs) -> None:
    for secret in SECRETS:
        assert secret not in response.text, secret
        assert secret not in logs(), secret


def test_the_whole_path_through_the_routes_leaks_no_secret(client_a, setup, logs):
    (a, b), runner = setup
    status = client_a.get("/api/elster/status")
    assert status.status_code == 200 and status.json()["available"]

    response = client_a.put(
        "/api/elster/certificate",
        files={"file": ("cert.pfx", fake.certificate(PIN), "application/x-pkcs12")},
        data={"owner_id": a, "pin": PIN},
    )
    assert response.status_code == 200, response.text
    assert set(response.json()) == {
        "owner_id",
        "valid_until",
        "holder_kind",
        "uploaded_at",
        "uploaded_by",
    }
    _clean(response, logs)

    wrong = client_a.put(
        "/api/elster/certificate",
        files={"file": ("cert.pfx", fake.certificate(PIN), "application/x-pkcs12")},
        data={"owner_id": a, "pin": "wrong-pin-0815"},
    )
    assert wrong.status_code == 422 and wrong.json()["code"] == "elster.pin_wrong"
    assert "wrong-pin-0815" not in wrong.text and "wrong-pin-0815" not in logs()

    response = client_a.put(
        "/api/elster/identity/owner",
        json={"subject_id": a, "values": {"idnr": IDNR, "first_name": "Ada"}},
    )
    assert response.status_code == 200, response.text
    assert response.json()["masked"]["idnr"] == "…" + IDNR[-3:]
    _clean(response, logs)
    bad = client_a.put(
        "/api/elster/identity/owner", json={"subject_id": a, "values": {"idnr": "999" + IDNR}}
    )
    assert bad.status_code == 422 and IDNR not in bad.text
    listed = client_a.get("/api/elster/identity/owner")
    assert [r["masked"]["idnr"] for r in listed.json()] == ["…" + IDNR[-3:]]
    _clean(listed, logs)

    assert client_a.post(
        "/api/elster/notices/seen", json={"notices": list(elster.NOTICES)}
    ).json() == list(elster.NOTICES)
    assert client_a.put("/api/elster/live", json={"enabled": True}).json()["live"]

    started = time.perf_counter()
    view = client_a.post("/api/tax/2026/elster/validate")
    print(f"POST validate: {(time.perf_counter() - started) * 1000:.0f} ms")
    assert view.status_code == 200, view.text
    sha = view.json()["xml_sha256"]
    _clean(view, logs)
    preview = client_a.get(f"/api/tax/2026/elster/preview?xml_sha256={sha}")
    assert preview.status_code == 200 and preview.content.startswith(b"%PDF")

    stale = client_a.post(
        "/api/tax/2026/elster/send", json={"xml_sha256": "0" * 64, "pin": PIN, "test": False}
    )
    assert stale.status_code == 409 and stale.json()["code"] == "elster.preview_stale"
    _clean(stale, logs)

    for role in ("sender", "other_owner"):
        response = client_a.post(
            "/api/tax/2026/elster/confirm", json={"xml_sha256": sha, "role": role}
        )
        assert response.status_code == 200, response.text

    started = time.perf_counter()
    sent = client_a.post(
        "/api/tax/2026/elster/send", json={"xml_sha256": sha, "pin": PIN, "test": False}
    )
    print(f"POST send: {(time.perf_counter() - started) * 1000:.0f} ms")
    assert sent.status_code == 200, sent.text
    assert sent.json()["outcome"] == "ok" and sent.json()["transfer_ticket"]
    _clean(sent, logs)
    again = client_a.post(
        "/api/tax/2026/elster/send", json={"xml_sha256": sha, "pin": PIN, "test": False}
    )
    assert again.status_code == 409 and again.json()["code"] == "elster.already_sent"

    started = time.perf_counter()
    view = client_a.get("/api/tax/2026/elster/return")
    print(f"GET return: {(time.perf_counter() - started) * 1000:.0f} ms")
    assert view.json()["status"] == "filed"
    _clean(view, logs)
    log = client_a.get("/api/tax/2026/elster/transmissions")
    assert [(r["purpose"], r["phase"]) for r in log.json()][-2:] == [
        ("send", "started"),
        ("send", "finished"),
    ]
    _clean(log, logs)
    _clean(client_a.get("/api/elster/status"), logs)
    assert (
        client_a.post("/api/tax/2026/elster/resolve-unknown", json={"arrived": True}).json()["code"]
        == "elster.nothing_to_answer"
    )


def test_an_invalid_send_body_does_not_echo_the_pin(client_a, setup, logs):
    response = client_a.post(
        "/api/tax/2026/elster/send", json={"xml_sha256": "nope", "pin": PIN, "test": False}
    )
    assert response.status_code == 422
    _clean(response, logs)
    assert PIN not in json.dumps(response.json())


def test_the_switch_and_person_a(client_a, setup):
    (a, b), _ = setup
    status = client_a.put("/api/elster/sender", json={"owner_id": b}).json()
    assert status["person_a"] == b and status["sender_owner_id"] == b
    assert client_a.put("/api/elster/live", json={"enabled": False}).json()["test_send_offered"]
    assert client_a.delete(f"/api/elster/certificate/{a}").status_code == 404


def test_a_refused_certificate_upload_does_not_echo_the_pin(client_a, setup, logs):
    response = client_a.put(
        "/api/elster/certificate",
        files={"file": ("cert.pfx", fake.certificate(PIN), "application/x-pkcs12")},
        data={"owner_id": "not-an-id", "pin": PIN},
    )
    assert response.status_code == 422
    _clean(response, logs)
    unknown = client_a.put(
        "/api/elster/certificate",
        files={"file": ("cert.pfx", fake.certificate(PIN), "application/x-pkcs12")},
        data={"owner_id": "00000000-0000-4000-8000-000000000000", "pin": PIN},
    )
    assert unknown.status_code == 404
    _clean(unknown, logs)


def test_a_send_names_test_or_real_explicitly(client_a, setup, logs):
    response = client_a.post("/api/tax/2026/elster/send", json={"xml_sha256": "0" * 64, "pin": PIN})
    assert response.status_code == 422
    assert "test" in json.dumps(response.json())
    _clean(response, logs)
