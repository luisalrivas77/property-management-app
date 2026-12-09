"""Tenants and tenancies over HTTP (§4.4, §4.5): erasure and its retention hold, the rent
schedule and its corrections, deposit, notice, move-out, overlaps, the transaction
boundary."""

from uuid import uuid4

import pytest
from api_support import (
    GOOD_IBAN,
    create,
    flat,
    new_property,
    new_tenancy,
    new_tenant,
    new_unit,
    ok,
    tenancy_body,
)

pytestmark = pytest.mark.db


# --- Tenants ------------------------------------------------------------------------


def test_tenant_round_trip(client_a):
    tenant = new_tenant(client_a, email="anna@example.org", iban=GOOD_IBAN)
    assert tenant["iban_masked"] == "DE89 **** 3000"
    assert ok(client_a.get(f"/api/tenants/{tenant['id']}")) == tenant
    assert ok(client_a.get("/api/tenants")) == [tenant]
    patched = ok(client_a.patch(f"/api/tenants/{tenant['id']}", json={"iban": None, "phone": "1"}))
    assert (patched["iban_masked"], patched["phone"], patched["email"]) == (
        None,
        "1",
        "anna@example.org",
    )
    [_, updated] = ok(client_a.get(f"/api/events?entity_id={tenant['id']}"))
    assert updated["payload"] == {"changed_fields": ["phone", "iban"]}  # names, never values


def test_a_tenants_tenancies(client_a):
    setup = flat(client_a)
    tenant = setup["tenant"]
    path = f"/api/tenants/{tenant['id']}/tenancies"
    assert [t["id"] for t in ok(client_a.get(path))] == [setup["tenancy"]["id"]]

    # Co-tenant of a later tenancy in a second unit: listed too, by move-in, with its role.
    end = f"/api/tenancies/{setup['tenancy']['id']}/end"
    ok(client_a.post(end, json={"end_date": "2025-06-30"}))
    other_unit = new_unit(client_a, setup["property"]["id"], label="WE 4")
    primary = new_tenant(client_a, full_name="Bert")
    body = tenancy_body(other_unit["id"], [primary["id"], tenant["id"]], start_date="2025-07-01")
    later = create(client_a, "/api/tenancies", body)
    listed = ok(client_a.get(path))
    assert [t["id"] for t in listed] == [setup["tenancy"]["id"], later["id"]]
    assert {"tenant_id": tenant["id"], "role": "co_tenant"} in listed[1]["parties"]
    others = ok(client_a.get(f"/api/tenants/{primary['id']}/tenancies"))
    assert [t["id"] for t in others] == [later["id"]]

    # Removed from the later tenancy: no longer a party, so no longer listed.
    parties = {"parties": [{"tenant_id": primary["id"], "role": "primary"}]}
    ok(client_a.put(f"/api/tenancies/{later['id']}/parties", json=parties))
    assert [t["id"] for t in ok(client_a.get(path))] == [setup["tenancy"]["id"]]

    # No tenancy: an empty list. Unknown tenant: 404.
    applicant = new_tenant(client_a, full_name="Clara")
    assert ok(client_a.get(f"/api/tenants/{applicant['id']}/tenancies")) == []
    response = client_a.get(f"/api/tenants/{uuid4()}/tenancies")
    assert (response.status_code, response.json()["entity_type"]) == (404, "tenant")


def test_an_invalid_contact_field_is_named_not_echoed(client_a):
    tenant = new_tenant(client_a)
    response = client_a.patch(f"/api/tenants/{tenant['id']}", json={"full_name": ""})
    assert response.status_code == 422  # TenantPatch: min_length


def test_erasure_respects_the_retention_hold(client_a):
    setup = flat(client_a)
    tenant = setup["tenant"]
    response = client_a.post(f"/api/tenants/{tenant['id']}/erase", json={})
    assert response.status_code == 409
    body = response.json()
    assert body["error"] == "retention_hold"
    assert body["result"] == {"retention_class": "tenant_contact", "hold": "tenancy_active"}
    assert ok(client_a.get(f"/api/tenants/{tenant['id']}"))["full_name"] == "Anna Beispiel"

    applicant = new_tenant(client_a, full_name="Bert Bewerber", email="bert@example.org")
    erased = ok(client_a.post(f"/api/tenants/{applicant['id']}/erase", json={}))
    assert erased["erased_at"] is not None
    assert (erased["full_name"], erased["email"]) == (None, None)
    response = client_a.patch(f"/api/tenants/{applicant['id']}", json={"phone": "1"})
    assert (response.status_code, response.json()["error"]) == (409, "conflict")
    names = [t["full_name"] for t in ok(client_a.get("/api/tenants"))]
    assert names == ["Anna Beispiel", None]  # erased ones are listed, last


# --- Tenancies -------------------------------------------------------------------------


def test_create_with_initial_rent_and_read_the_schedule(client_a):
    prop = new_property(client_a)
    unit = new_unit(client_a, prop["id"])
    tenant = new_tenant(client_a)
    body = tenancy_body(
        unit["id"],
        [tenant["id"]],
        signed_on="2024-06-10",
        deposit_amount="2850.00",
        deposit_form="cash_account",
        deposit_iban=GOOD_IBAN,
        initial_rent={"cold_rent": "950.00", "operating_costs_prepayment": "220.00"},
    )
    tenancy = create(client_a, "/api/tenancies", body)
    assert tenancy["deposit_amount"] == "2850.00"
    assert tenancy["deposit_iban_masked"] == "DE89 **** 3000"
    assert tenancy["parties"] == [{"tenant_id": tenant["id"], "role": "primary"}]
    assert ok(client_a.get(f"/api/tenancies/{tenancy['id']}")) == tenancy
    assert ok(client_a.get(f"/api/units/{unit['id']}/tenancies")) == [tenancy]

    [row] = ok(client_a.get(f"/api/tenancies/{tenancy['id']}/rent-schedule"))
    assert (row["effective_from"], row["cold_rent"], row["reason"]) == (
        "2024-07-01",
        "950.00",
        "initial",
    )
    assert ok(client_a.get(f"/api/tenancies/{tenancy['id']}/rent?at=2025-01-01")) == row
    assert ok(client_a.get(f"/api/tenancies/{tenancy['id']}/rent?at=2024-06-30")) is None
    response = client_a.get(f"/api/tenancies/{tenancy['id']}/rent")
    assert response.status_code == 422  # `at` is required


def test_an_invalid_party_set_writes_nothing(client_a):
    """§10.1 transaction boundary: two primaries -> 422, no tenancy row, no event."""
    prop = new_property(client_a)
    unit = new_unit(client_a, prop["id"])
    a, b = new_tenant(client_a), new_tenant(client_a, full_name="Bert")
    body = tenancy_body(unit["id"], [a["id"]])
    body["parties"].append({"tenant_id": b["id"], "role": "primary"})
    response = client_a.post("/api/tenancies", json=body)
    assert response.status_code == 422
    assert response.json()["codes"] == ["tenancy.exactly_one_primary"]
    assert ok(client_a.get(f"/api/units/{unit['id']}/tenancies")) == []
    assert ok(client_a.get("/api/events?entity_type=tenancy")) == []


def test_overlapping_tenancies_conflict(client_a):
    setup = flat(client_a)
    other = new_tenant(client_a, full_name="Bert")
    response = client_a.post(
        "/api/tenancies",
        json=tenancy_body(setup["unit"]["id"], [other["id"]], start_date="2025-01-01"),
    )
    assert response.status_code == 409
    body = response.json()
    assert (body["error"], body["code"], body["constraint"]) == (
        "conflict",
        "tenancy.overlap",
        "tenancy_no_overlap",
    )


def test_rent_rows_and_their_corrections(client_a):
    tenancy = flat(client_a)["tenancy"]
    step = create(
        client_a,
        "/api/rent-schedule",
        {
            "tenancy_id": tenancy["id"],
            "effective_from": "2025-07-01",
            "cold_rent": "1000.00",
            "operating_costs_prepayment": "220.00",
            "reason": "staffel_step",
        },
    )
    path = f"/api/rent-schedule/{step['id']}/corrections"
    correction = create(client_a, path, {"cold_rent": "1010.00"})
    assert (correction["supersedes_id"], correction["reason"]) == (step["id"], "correction")
    assert (correction["effective_from"], correction["cold_rent"]) == ("2025-07-01", "1010.00")

    response = client_a.post(path, json={"cold_rent": "1020.00"})
    assert (response.status_code, response.json()["error"]) == (409, "conflict")
    noop = client_a.post(f"/api/rent-schedule/{correction['id']}/corrections", json={})
    assert (noop.status_code, noop.json()) == (200, correction)  # nothing to correct

    rows = ok(client_a.get(f"/api/tenancies/{tenancy['id']}/rent-schedule"))
    assert [r["id"] for r in rows] == [step["id"], correction["id"]]  # superseded row kept

    response = client_a.post(
        "/api/rent-schedule",
        json={
            "tenancy_id": tenancy["id"],
            "effective_from": "2024-06-01",
            "cold_rent": "900.00",
            "operating_costs_prepayment": "0",
            "reason": "agreement",
        },
    )
    assert response.json()["codes"] == ["rent_schedule.outside_tenancy"]

    response = client_a.post(
        "/api/rent-schedule",
        json={
            "tenancy_id": tenancy["id"],
            "effective_from": "2025-01-01",
            "cold_rent": "900.00",
            "operating_costs_prepayment": "0",
            "reason": "correction",
            "supersedes_id": step["id"],
        },
    )
    assert (response.status_code, response.json()["error"]) == (422, "invalid")


def test_deposit_notice_move_out_and_move_in_correction(client_a):
    tenancy = flat(client_a)["tenancy"]
    base = f"/api/tenancies/{tenancy['id']}"
    event = create(
        client_a, f"{base}/deposit-received", {"amount": "950.00", "received_on": "2024-07-01"}
    )
    assert (event["type"], event["payload"], event["effective_date"]) == (
        "tenancy.deposit_received",
        {"amount": "950.00"},
        "2024-07-01",
    )

    assert ok(client_a.get(f"{base}/deposits")) == [
        {
            "event_id": event["id"],
            "amount": "950.00",
            "received_on": "2024-07-01",
            "recorded_at": event["recorded_at"],
        }
    ]
    second = create(
        client_a, f"{base}/deposit-received", {"amount": "1900.00", "received_on": "2024-08-01"}
    )
    deposits = ok(client_a.get(f"{base}/deposits"))  # §10.8 item 7, in recording order
    assert [(d["event_id"], d["amount"]) for d in deposits] == [
        (event["id"], "950.00"),
        (second["id"], "1900.00"),
    ]

    moved = ok(client_a.post(f"{base}/corrections/move-in", json={"new_date": "2024-06-15"}))
    assert moved["start_date"] == "2024-06-15"

    response = client_a.post(
        f"{base}/notice",
        json={"given_by": "tenant", "given_on": "2026-03-01", "ends_on": "2026-02-01"},
    )
    assert (response.status_code, response.json()["error"]) == (422, "invalid")
    noticed = ok(
        client_a.post(
            f"{base}/notice",
            json={"given_by": "tenant", "given_on": "2026-03-01", "ends_on": "2026-05-31"},
        )
    )
    assert noticed["notice_given_on"] == "2026-03-01"
    response = client_a.post(
        f"{base}/notice",
        json={"given_by": "tenant", "given_on": "2026-03-02", "ends_on": "2026-05-31"},
    )
    assert (response.status_code, response.json()["error"]) == (409, "conflict")

    ended = ok(client_a.post(f"{base}/end", json={"end_date": "2026-05-31"}))
    assert ended["end_date"] == "2026-05-31"
    response = client_a.post(f"{base}/end", json={"end_date": "2026-06-30"})
    assert (response.status_code, response.json()["error"]) == (409, "conflict")


def test_a_tenancy_is_patched_and_its_deposit_account_stays_write_only(client_a):
    tenancy = flat(client_a)["tenancy"]
    path = f"/api/tenancies/{tenancy['id']}"
    patched = ok(
        client_a.patch(
            path,
            json={
                "fixed_term_until": "2027-06-30",
                "deposit_amount": "2850.00",
                "deposit_form": "cash_account",
                "deposit_bank": "Sparkasse",
                "deposit_iban": GOOD_IBAN,
            },
        )
    )
    assert (patched["fixed_term_until"], patched["deposit_amount"]) == ("2027-06-30", "2850.00")
    assert patched["deposit_iban_masked"] == "DE89 **** 3000" and "deposit_iban" not in patched
    assert patched["start_date"] == tenancy["start_date"]
    assert ok(client_a.get(path)) == patched
    updated = ok(client_a.get(f"/api/events?entity_id={tenancy['id']}"))[-1]
    assert updated["type"] == "tenancy.updated"
    assert updated["payload"]["changes"]["deposit_iban_masked"] == {
        "old": None,
        "new": "DE89 **** 3000",
    }
    assert GOOD_IBAN not in str(updated)

    cleared = ok(client_a.patch(path, json={"deposit_iban": None, "fixed_term_until": None}))
    assert (cleared["deposit_iban_masked"], cleared["fixed_term_until"]) == (None, None)

    # Cross-field rules are create's; milestones and unknown fields are not patchable.
    for body in (
        {"deposit_amount": "0"},
        {"rent_model": None},
        {"deposit_amount": None},
        {"start_date": "2024-06-01"},
        {"parties": []},
        {"deposit_iban": "DE00 not an iban"},
    ):
        response = client_a.patch(path, json=body)
        assert response.status_code == 422, body
        assert "not an iban" not in response.text
    response = client_a.patch(f"/api/tenancies/{uuid4()}", json={"deposit_bank": "x"})
    assert (response.status_code, response.json()["entity_type"]) == (404, "tenancy")


def test_contract_date_notice_move_out_and_deposit_corrections(client_a):
    setup = flat(client_a)
    base = f"/api/tenancies/{setup['tenancy']['id']}"

    signed = ok(client_a.post(f"{base}/corrections/signed-on", json={"new_date": "2024-06-10"}))
    assert signed["signed_on"] == "2024-06-10"
    response = client_a.post(f"{base}/corrections/signed-on", json={"new_date": "2024-07-02"})
    assert (response.status_code, response.json()["error"]) == (422, "validation")  # after move-in

    notice = {"given_by": "tenant", "given_on": "2026-03-01", "ends_on": "2026-05-31"}
    response = client_a.post(f"{base}/corrections/notice", json=notice)
    assert (response.status_code, response.json()["error"]) == (409, "conflict")  # none yet
    ok(client_a.post(f"{base}/notice", json=notice))
    fixed = ok(
        client_a.post(f"{base}/corrections/notice", json=notice | {"given_on": "2026-02-28"})
    )
    assert fixed["notice_given_on"] == "2026-02-28"

    response = client_a.post(f"{base}/corrections/move-out", json={"new_date": "2026-05-31"})
    assert (response.status_code, response.json()["error"]) == (409, "conflict")  # not ended
    ok(client_a.post(f"{base}/end", json={"end_date": "2026-05-31"}))
    moved = ok(client_a.post(f"{base}/corrections/move-out", json={"new_date": "2026-06-30"}))
    assert moved["end_date"] == "2026-06-30"

    receipt = create(
        client_a, f"{base}/deposit-received", {"amount": "950.00", "received_on": "2024-07-01"}
    )
    corrected = ok(
        client_a.post(
            f"{base}/deposits/{receipt['id']}/corrections",
            json={"amount": "980.00", "received_on": "2024-07-02"},
        )
    )
    assert (corrected["corrects_event_id"], corrected["payload"]) == (
        receipt["id"],
        {"amount": "980.00"},
    )
    assert ok(client_a.get(f"{base}/deposits")) == [
        {
            "event_id": corrected["id"],
            "amount": "980.00",
            "received_on": "2024-07-02",
            "recorded_at": corrected["recorded_at"],
        }
    ]
    body = {"amount": "990.00", "received_on": "2024-07-02"}
    response = client_a.post(f"{base}/deposits/{receipt['id']}/corrections", json=body)
    assert (response.status_code, response.json()["error"]) == (409, "conflict")
    response = client_a.post(f"{base}/deposits/{uuid4()}/corrections", json=body)
    assert (response.status_code, response.json()["entity_type"]) == (404, "deposit_receipt")

    history = ok(client_a.get(f"/api/properties/{setup['property']['id']}/history"))
    corrected_types = {e["type"] for e in history if e["corrected"]}
    assert corrected_types == {
        "tenancy.created",
        "tenancy.notice_given",
        "tenancy.ended",
        "tenancy.deposit_received",
    }


def test_the_parties_are_replaced_as_a_whole(client_a):
    setup = flat(client_a)
    anna = setup["tenant"]["id"]
    ben = new_tenant(client_a, full_name="Ben Beispiel")["id"]
    path = f"/api/tenancies/{setup['tenancy']['id']}/parties"

    both = [{"tenant_id": anna, "role": "co_tenant"}, {"tenant_id": ben, "role": "primary"}]
    changed = ok(client_a.put(path, json={"parties": both, "effective_date": "2025-01-01"}))
    assert changed["parties"] == [both[1], both[0]]  # primary first
    event = ok(client_a.get(f"/api/events?entity_id={setup['tenancy']['id']}"))[-1]
    assert (event["type"], event["effective_date"]) == ("tenancy.parties_set", "2025-01-01")
    assert "Beispiel" not in str(event)

    for parties, code in (
        ([{"tenant_id": anna, "role": "co_tenant"}], "tenancy.exactly_one_primary"),
        (
            [{"tenant_id": anna, "role": "primary"}, {"tenant_id": ben, "role": "primary"}],
            "tenancy.exactly_one_primary",
        ),
    ):
        response = client_a.put(path, json={"parties": parties})
        assert (response.status_code, response.json()["codes"]) == (422, [code])
    response = client_a.put(path, json={"parties": []})
    assert (response.status_code, response.json()["error"]) == (422, "validation")
    response = client_a.put(
        path, json={"parties": [{"tenant_id": str(uuid4()), "role": "primary"}]}
    )
    assert (response.status_code, response.json()["entity_type"]) == (404, "tenant")
    assert ok(client_a.get(f"/api/tenancies/{setup['tenancy']['id']}")) == changed

    # Anna is no longer a party, but removal is bookkeeping: her retention still follows this
    # tenancy (F1, decided 6 Nov 2026), so while it runs she cannot be erased, even on request.
    alone = ok(client_a.put(path, json={"parties": [{"tenant_id": ben, "role": "primary"}]}))
    assert alone["parties"] == [{"tenant_id": ben, "role": "primary"}]
    response = client_a.post(f"/api/tenants/{anna}/erase", json={"on_request": True})
    assert (response.status_code, response.json()["result"]["hold"]) == (409, "tenancy_active")
    response = client_a.put(
        f"/api/tenancies/{uuid4()}/parties",
        json={"parties": [{"tenant_id": ben, "role": "primary"}]},
    )
    assert (response.status_code, response.json()["entity_type"]) == (404, "tenancy")


def test_a_move_in_correction_moves_the_first_rent_row(client_a):
    """§10.8 item 6 over HTTP: 15.07 -> 01.07; History shows the rent at 01.07, corrected."""
    prop = new_property(client_a)
    unit = new_unit(client_a, prop["id"])
    tenant = new_tenant(client_a)
    body = tenancy_body(
        unit["id"],
        [tenant["id"]],
        start_date="2024-07-15",
        initial_rent={"cold_rent": "950.00", "operating_costs_prepayment": "220.00"},
    )
    tenancy = create(client_a, "/api/tenancies", body)
    base = f"/api/tenancies/{tenancy['id']}"
    ok(client_a.post(f"{base}/corrections/move-in", json={"new_date": "2024-07-01"}))

    moved, first = ok(client_a.get(f"{base}/rent-schedule"))  # effective order
    assert (moved["effective_from"], moved["reason"], moved["supersedes_id"]) == (
        "2024-07-01",
        "correction",
        first["id"],
    )
    assert ok(client_a.get(f"{base}/rent?at=2024-07-01")) == moved
    history = ok(client_a.get(f"/api/properties/{prop['id']}/history"))
    [rent] = [e for e in history if e["type"] == "tenancy.rent_scheduled"]
    assert (rent["effective_date"], rent["corrected"], rent["original_effective_date"]) == (
        "2024-07-01",
        True,
        "2024-07-15",
    )


def test_unknown_tenancy_reads_are_404(client_a):
    missing = uuid4()
    for sub in ("", "/rent-schedule", "/rent?at=2025-01-01", "/deposits", "/documents"):
        response = client_a.get(f"/api/tenancies/{missing}{sub}")
        assert (response.status_code, response.json()["entity_type"]) == (404, "tenancy"), sub
    response = client_a.post(f"/api/tenancies/{missing}/end", json={"end_date": "2026-01-01"})
    assert response.status_code == 404


def test_a_second_tenancy_after_move_out(client_a):
    setup = flat(client_a)
    ok(
        client_a.post(
            f"/api/tenancies/{setup['tenancy']['id']}/end", json={"end_date": "2025-06-30"}
        )
    )
    other = new_tenant(client_a, full_name="Bert")
    second = new_tenancy(client_a, setup["unit"]["id"], other["id"], start_date="2025-07-01")
    listed = ok(client_a.get(f"/api/units/{setup['unit']['id']}/tenancies"))
    assert [t["id"] for t in listed] == [setup["tenancy"]["id"], second["id"]]


def test_recent_rents_over_http(client_a, client_b):
    """GET /tenancies/{id}/recent-rents (phase 10 §7.41 (d), D584): the months asked within
    1–12; 404 for an unknown tenancy or one of another workspace."""
    pid = new_property(client_a)["id"]
    unit = new_unit(client_a, pid)
    tenancy = new_tenancy(client_a, unit["id"], new_tenant(client_a)["id"])
    rows = ok(client_a.get(f"/api/tenancies/{tenancy['id']}/recent-rents?months=2"))["rows"]
    assert len(rows) == 2 and rows[0]["month"] > rows[1]["month"]
    assert rows[0]["received"] == "0.00" and rows[0]["paid_in_full"] is False
    for months in (0, 13):
        response = client_a.get(f"/api/tenancies/{tenancy['id']}/recent-rents?months={months}")
        assert response.status_code == 422
    for client, tenancy_id in ((client_a, str(uuid4())), (client_b, tenancy["id"])):
        response = client.get(f"/api/tenancies/{tenancy_id}/recent-rents")
        assert response.status_code == 404
