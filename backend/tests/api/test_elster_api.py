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


def test_child_and_supported_person_identities_resolve_root_and_merge_contributors(
    client_a, client_b, setup, monkeypatch
):
    """Child and supported-person identity endpoints anchor on the return_input chain root,
    refuse kind mismatches, mask IdNrs, enforce RLS, and merge supported-person contributors
    per tax year so editing one year keeps the others (D707 fix 6)."""
    child_root = client_a.post(
        "/api/return-inputs",
        json={
            "kind": "child",
            "tax_year": 2026,
            "owner_id": None,
            "value": {"born_on": "2026-03-14"},
        },
    )
    assert child_root.status_code == 201, child_root.text
    c1 = child_root.json()["id"]
    # Supersede the child row so current id != chain root
    child_v2 = client_a.post(
        "/api/return-inputs",
        json={
            "kind": "child",
            "tax_year": 2026,
            "owner_id": None,
            "supersedes_id": c1,
            "value": {"born_on": "2026-03-14", "kindergeld_from": "2026-04-01"},
        },
    )
    assert child_v2.status_code == 201, child_v2.text
    c2 = child_v2.json()["id"]

    sp_root = client_a.post(
        "/api/return-inputs",
        json={
            "kind": "supported_person",
            "tax_year": 2026,
            "owner_id": None,
            "value": {
                "relationship": "Mutter",
                "household_size": 1,
                "others_contributed": True,
                "contributions": [
                    {
                        "period": {"start": "2026-01-01", "end": "2026-12-31"},
                        "amount": "1200.00",
                    }
                ],
            },
        },
    )
    assert sp_root.status_code == 201, sp_root.text
    sp1 = sp_root.json()["id"]

    # GET /elster/status exposes both by their chain root, plus contributions_by_year
    status = client_a.get("/api/elster/status").json()
    assert [c["subject_id"] for c in status["children"]] == [c1]
    assert status["children"][0]["label"] == "2026-03-14"
    assert [p["subject_id"] for p in status["supported_persons"]] == [sp1]
    assert status["supported_persons"][0]["contributions_by_year"] == {"2026": 1}

    # Saving child identity using superseded id c2 anchors cleanly on root c1
    saved_child = client_a.put(
        "/api/elster/identity/child",
        json={
            "subject_id": c2,
            "values": {
                "first_name": "Cleo",
                "idnr": "01234567890",
                "familienkasse": "Familienkasse Musterstadt",
                "relation_a": "1",
                "relation_b": "1",
            },
        },
    )
    assert saved_child.status_code == 200, saved_child.text
    assert saved_child.json()["child_input_id"] == c1
    assert saved_child.json()["masked"]["idnr"] == "…890"
    assert saved_child.json()["masked"]["first_name"] == "Cleo"

    # Wrong subject kind and contributors on child are refused
    wrong_kind = client_a.put(
        "/api/elster/identity/supported_person",
        json={"subject_id": c1, "values": {"name": "Wrong"}},
    )
    assert wrong_kind.status_code == 422
    wrong_contrib = client_a.put(
        "/api/elster/identity/child",
        json={"subject_id": c1, "values": {"first_name": "Cleo"}, "contributors": {"2026": ["X"]}},
    )
    assert wrong_contrib.status_code == 422

    # RLS: another workspace cannot read or write client_a's identities
    assert client_b.get("/api/elster/identity/child").json() == []
    assert (
        client_b.put(
            "/api/elster/identity/child",
            json={"subject_id": c1, "values": {"first_name": "Nope"}},
        ).status_code
        == 404
    )

    # Supported person: save 2025 contributors, then add 2026 contributors -> 2025 stays!
    r1 = client_a.put(
        "/api/elster/identity/supported_person",
        json={
            "subject_id": sp1,
            "values": {
                "name": "Muster, Erika",
                "idnr": "02234567890",
                "birth_date": "1955-05-10",
                "address": "Hauptstr. 1, 10115 Berlin",
            },
            "contributors": {"2025": ["Anna Alt, Weg 1, 10115 Berlin"]},
        },
    )
    assert r1.status_code == 200, r1.text
    assert r1.json()["masked"]["idnr"] == "…890"
    assert "contributors" not in r1.json()["masked"]
    assert r1.json()["contributors"] == {"2025": ["Anna Alt, Weg 1, 10115 Berlin"]}

    r2 = client_a.put(
        "/api/elster/identity/supported_person",
        json={
            "subject_id": sp1,
            "values": {
                "name": "Muster, Erika",
                "idnr": "02234567890",
                "birth_date": "1955-05-10",
                "address": "Hauptstr. 1, 10115 Berlin",
            },
            "contributors": {"2026": ["Max Neu, Weg 2, 10115 Berlin"]},
        },
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["contributors"] == {
        "2025": ["Anna Alt, Weg 1, 10115 Berlin"],
        "2026": ["Max Neu, Weg 2, 10115 Berlin"],
    }

    # Updating other fields without contributors preserves all years
    r3 = client_a.put(
        "/api/elster/identity/supported_person",
        json={
            "subject_id": sp1,
            "values": {
                "name": "Muster, Erika",
                "idnr": "02234567890",
                "birth_date": "1955-05-10",
                "address": "Hauptstr. 2, 10115 Berlin",
            },
        },
    )
    assert r3.status_code == 200, r3.text
    assert r3.json()["contributors"] == {
        "2025": ["Anna Alt, Weg 1, 10115 Berlin"],
        "2026": ["Max Neu, Weg 2, 10115 Berlin"],
    }

    # Clearing 2026 via empty list drops only 2026 and keeps 2025
    r4 = client_a.put(
        "/api/elster/identity/supported_person",
        json={
            "subject_id": sp1,
            "values": {
                "name": "Muster, Erika",
                "idnr": "02234567890",
                "birth_date": "1955-05-10",
                "address": "Hauptstr. 2, 10115 Berlin",
            },
            "contributors": {"2026": []},
        },
    )
    assert r4.status_code == 200, r4.text
    assert r4.json()["contributors"] == {"2025": ["Anna Alt, Weg 1, 10115 Berlin"]}

    # Review fix 1: return_view exposes child_ids and supported_person_ids in the exact 1..N
    # instance order builder.py uses (recorded_at order, excluding over-18 children and
    # other-year supported persons).
    child_older = client_a.post(
        "/api/return-inputs",
        json={
            "kind": "child",
            "tax_year": 2026,
            "owner_id": None,
            "value": {"born_on": "2020-01-10"},
        },
    )
    assert child_older.status_code == 201, child_older.text
    c_older = child_older.json()["id"]
    child_adult = client_a.post(
        "/api/return-inputs",
        json={
            "kind": "child",
            "tax_year": 2026,
            "owner_id": None,
            "value": {"born_on": "2000-01-10"},
        },
    )
    assert child_adult.status_code == 201, child_adult.text

    sp_2027_only = client_a.post(
        "/api/return-inputs",
        json={
            "kind": "supported_person",
            "tax_year": 2027,
            "owner_id": None,
            "value": {"relationship": "Vater", "household_size": 1},
        },
    )
    assert sp_2027_only.status_code == 201, sp_2027_only.text
    sp_2026_second = client_a.post(
        "/api/return-inputs",
        json={
            "kind": "supported_person",
            "tax_year": 2026,
            "owner_id": None,
            "value": {"relationship": "Großmutter", "household_size": 1},
        },
    )
    assert sp_2026_second.status_code == 201, sp_2026_second.text
    sp2 = sp_2026_second.json()["id"]

    monkeypatch.setattr(elster, "READ_YEAR", elster.read_year)
    monkeypatch.setattr(elster, "_hersteller_id", lambda conn, settings: HID)
    rv = client_a.get("/api/tax/2026/elster/return")
    assert rv.status_code == 200, rv.text
    rv_body = rv.json()
    # c1 (superseded as c2, recorded_at before child_older) is instance 1, child_older is 2;
    # adult child (born 2000) is excluded from 2026.
    assert rv_body["child_ids"] == [c1, c_older]
    # sp1 then sp2 for 2026; sp_2027_only is excluded from 2026.
    assert rv_body["supported_person_ids"] == [sp1, sp2]
    # Instance 1 has Cleo's identity saved already, while instance 2 (c_older) has no identity yet,
    # so child.first_name gap must name instance 2 (never instance 1).
    child_first_gaps = [
        b
        for b in rv_body["blockers"]
        if b["code"] == "elster.gap" and b.get("params", {}).get("field") == "child.first_name"
    ]
    assert child_first_gaps and child_first_gaps[0]["params"]["instance"] == "2"


def test_signed_copy_upload_closes_todo_blocks_delete_and_refuses_unsigned(
    client_a, client_b, setup
):
    """Phase 12 §10 (3), frame 43: uploading the signed Freizeichnungsdokument scan requires a
    filed year, refuses the unchanged unsigned printout and other-typed vault documents, stores
    an immutable tax_return_copy original protected against deletion, sets signed_copy_document_id,
    and respects workspace RLS."""
    (a, _), _ = setup

    # Before filing: refused with 409 elster.not_filed
    before = client_a.post(
        "/api/tax/2026/elster/signed-copy",
        files={"file": ("signed.pdf", b"%PDF-1.4 signed scan", "application/pdf")},
    )
    assert before.status_code == 409 and before.json()["code"] == "elster.not_filed"

    # File the return
    assert (
        client_a.put(
            "/api/elster/certificate",
            files={"file": ("cert.pfx", fake.certificate(PIN), "application/x-pkcs12")},
            data={"owner_id": a, "pin": PIN},
        ).status_code
        == 200
    )
    assert (
        client_a.post(
            "/api/elster/notices/seen", json={"notices": list(elster.NOTICES)}
        ).status_code
        == 200
    )
    assert client_a.put("/api/elster/live", json={"enabled": True}).status_code == 200
    sha = client_a.post("/api/tax/2026/elster/validate").json()["xml_sha256"]
    for role in ("sender", "other_owner"):
        assert (
            client_a.post(
                "/api/tax/2026/elster/confirm", json={"xml_sha256": sha, "role": role}
            ).status_code
            == 200
        )
    sent = client_a.post(
        "/api/tax/2026/elster/send", json={"xml_sha256": sha, "pin": PIN, "test": False}
    )
    assert sent.status_code == 200 and sent.json()["outcome"] == "ok"
    receipt_doc_id = sent.json()["receipt_document_id"]
    assert receipt_doc_id

    view_before = client_a.get("/api/tax/2026/elster/return").json()
    assert view_before["status"] == "filed"
    assert view_before["signed_copy_document_id"] is None

    # Wrong media type refused with 415; empty file refused with 422 (not elster.bad_request)
    bad_type = client_a.post(
        "/api/tax/2026/elster/signed-copy",
        files={"file": ("note.txt", b"hello", "text/plain")},
    )
    assert bad_type.status_code == 415
    empty = client_a.post(
        "/api/tax/2026/elster/signed-copy",
        files={"file": ("empty.pdf", b"", "application/pdf")},
    )
    assert empty.status_code == 422 and empty.json().get("code") != "elster.bad_request"

    # Uploading the exact unsigned ERiC receipt bytes is refused with elster.signed_copy_unsigned
    receipt_bytes = client_a.get(f"/api/documents/{receipt_doc_id}/original").content
    unsigned = client_a.post(
        "/api/tax/2026/elster/signed-copy",
        files={"file": ("unsigned.pdf", receipt_bytes, "application/pdf")},
    )
    assert unsigned.status_code == 409 and unsigned.json()["code"] == "elster.signed_copy_unsigned"

    # Uploading a document already typed as something else (with or without subtype) or from
    # another tax year is refused with elster.signed_copy_other_document
    other_bytes = b"%PDF-1.4 unrelated invoice"
    other_doc = client_a.post(
        "/api/documents",
        files={"file": ("invoice.pdf", other_bytes, "application/pdf")},
        data={"ai": "false"},
    )
    assert other_doc.status_code == 201
    other_id = other_doc.json()["id"]
    assert (
        client_a.put(
            f"/api/documents/{other_id}/typing",
            json={"typing": {"type": "invoice", "subtype": "utility_bill", "title": "Strom"}},
        ).status_code
        == 200
    )
    wrong_doc = client_a.post(
        "/api/tax/2026/elster/signed-copy",
        files={"file": ("invoice.pdf", other_bytes, "application/pdf")},
    )
    assert (
        wrong_doc.status_code == 409
        and wrong_doc.json()["code"] == "elster.signed_copy_other_document"
    )

    stmt_bytes = b"%PDF-1.4 bank statement without subtype"
    stmt_doc = client_a.post(
        "/api/documents",
        files={"file": ("stmt.pdf", stmt_bytes, "application/pdf")},
        data={"ai": "false"},
    )
    assert stmt_doc.status_code == 201
    assert (
        client_a.put(
            f"/api/documents/{stmt_doc.json()['id']}/typing",
            json={"typing": {"type": "statement", "title": "Kontoauszug"}},
        ).status_code
        == 200
    )
    wrong_stmt = client_a.post(
        "/api/tax/2026/elster/signed-copy",
        files={"file": ("stmt.pdf", stmt_bytes, "application/pdf")},
    )
    assert (
        wrong_stmt.status_code == 409
        and wrong_stmt.json()["code"] == "elster.signed_copy_other_document"
    )

    prev_year_bytes = b"%PDF-1.4 2025 signed return"
    prev_doc = client_a.post(
        "/api/documents",
        files={"file": ("2025.pdf", prev_year_bytes, "application/pdf")},
        data={"ai": "false"},
    )
    assert prev_doc.status_code == 201
    assert (
        client_a.put(
            f"/api/documents/{prev_doc.json()['id']}/typing",
            json={
                "typing": {
                    "type": "other",
                    "subtype": "tax_return_copy",
                    "title": "ELSTER 2025",
                    "tax_year": 2025,
                }
            },
        ).status_code
        == 200
    )
    wrong_year = client_a.post(
        "/api/tax/2026/elster/signed-copy",
        files={"file": ("2025.pdf", prev_year_bytes, "application/pdf")},
    )
    assert (
        wrong_year.status_code == 409
        and wrong_year.json()["code"] == "elster.signed_copy_other_document"
    )

    # Uploading a >1 MiB signed scan succeeds (BodyLimitMiddleware allows max_upload_bytes),
    # sets signed_copy_document_id, and types it tax_return_copy
    signed_bytes = b"%PDF-1.4 signed Freizeichnungsdokument scan" + b"0" * (1_100_000)
    uploaded = client_a.post(
        "/api/tax/2026/elster/signed-copy",
        files={"file": ("Freizeichnung_unterschrieben.pdf", signed_bytes, "application/pdf")},
    )
    assert uploaded.status_code == 200, uploaded.text
    signed_doc_id = uploaded.json()["signed_copy_document_id"]
    assert signed_doc_id and signed_doc_id != receipt_doc_id

    doc_detail = client_a.get(f"/api/documents/{signed_doc_id}").json()
    assert doc_detail["document"]["typing"]["subtype"] == "tax_return_copy"
    assert doc_detail["document"]["typing"]["tax_year"] == 2026

    # Deletion of the stored signed copy is blocked as an ELSTER original (principle 6)
    deleted = client_a.delete(f"/api/documents/{signed_doc_id}")
    assert deleted.status_code == 409
    assert "document.delete_blocked.elster_transmission" in deleted.json()["codes"]

    # Another workspace still cannot upload to 2026 (not filed there) or see the signed document
    assert (
        client_b.post(
            "/api/tax/2026/elster/signed-copy",
            files={"file": ("signed.pdf", signed_bytes, "application/pdf")},
        ).status_code
        == 409
    )
    assert client_b.get(f"/api/documents/{signed_doc_id}").status_code == 404
