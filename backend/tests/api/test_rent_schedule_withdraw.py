"""Append-only withdrawal of rent schedule rows and duplicate-date guards."""

from datetime import date
from decimal import Decimal
from uuid import UUID

import pytest
from api_support import create, new_property, new_tenant, new_unit, ok, tenancy_body
from sqlalchemy import insert

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import rent_schedule as rent_table
from hausbuch.rules.performance.flat_rate import recorded_change
from hausbuch.services.tax import draft_facts
from hausbuch.services.tenancies import list_rent_schedule

pytestmark = pytest.mark.db


def _flat_with_rent(client):
    prop = new_property(client)
    unit = new_unit(client, prop["id"])
    tenant = new_tenant(client)
    tenancy = create(
        client,
        "/api/tenancies",
        tenancy_body(
            unit["id"],
            [tenant["id"]],
            initial_rent={"cold_rent": "950.00", "operating_costs_prepayment": "220.00"},
        ),
    )
    return {"property": prop, "unit": unit, "tenant": tenant, "tenancy": tenancy}


def test_withdraw_rent_row_reverts_rent_and_keeps_history(client_a):
    setup = _flat_with_rent(client_a)
    tenancy_id = setup["tenancy"]["id"]
    [initial] = ok(client_a.get(f"/api/tenancies/{tenancy_id}/rent-schedule"))

    # Add a later rent increase on 2025-07-01, then withdraw it.
    step = create(
        client_a,
        "/api/rent-schedule",
        {
            "tenancy_id": tenancy_id,
            "effective_from": "2025-07-01",
            "cold_rent": "1100.00",
            "operating_costs_prepayment": "250.00",
            "reason": "rent_increase",
        },
    )
    assert ok(client_a.get(f"/api/tenancies/{tenancy_id}/rent?at=2025-08-01"))["id"] == step["id"]

    withdrawn = create(client_a, f"/api/rent-schedule/{step['id']}/withdraw", None)
    assert withdrawn["reason"] == "withdrawn"
    assert withdrawn["supersedes_id"] == step["id"]
    assert withdrawn["document_id"] is None
    assert withdrawn["effective_from"] == "2025-07-01"
    assert withdrawn["cold_rent"] == "1100.00"
    assert withdrawn["operating_costs_prepayment"] == "250.00"

    # Active rent reverts to the initial row; full schedule keeps all rows append-only.
    current = ok(client_a.get(f"/api/tenancies/{tenancy_id}/rent?at=2025-08-01"))
    assert current["id"] == initial["id"]
    rows = ok(client_a.get(f"/api/tenancies/{tenancy_id}/rent-schedule"))
    assert [r["id"] for r in rows] == [initial["id"], step["id"], withdrawn["id"]]

    # Audit event corrects the withdrawn row's event.
    events = ok(client_a.get(f"/api/events?entity_id={tenancy_id}"))
    rent_events = [e for e in events if e["type"] == "tenancy.rent_scheduled"]
    by_row = {e["payload"]["rent_schedule_id"]: e for e in rent_events}
    assert by_row[withdrawn["id"]]["corrects_event_id"] == by_row[step["id"]]["id"]

    # Already withdrawn / superseded rows refuse withdraw and correction with 409.
    assert client_a.post(f"/api/rent-schedule/{withdrawn['id']}/withdraw").status_code == 409
    assert client_a.post(f"/api/rent-schedule/{step['id']}/withdraw").status_code == 409
    assert (
        client_a.post(
            f"/api/rent-schedule/{withdrawn['id']}/corrections", json={"cold_rent": "1.00"}
        ).status_code
        == 409
    )
    corr_withdrawn_target = client_a.post(
        f"/api/rent-schedule/{step['id']}/corrections", json={"cold_rent": "1.00"}
    )
    assert corr_withdrawn_target.status_code == 409
    assert "withdrawn" in corr_withdrawn_target.json()["message"]
    assert "correct that row" not in corr_withdrawn_target.json()["message"]

    # Cannot withdraw the last remaining active row.
    resp = client_a.post(f"/api/rent-schedule/{initial['id']}/withdraw")
    assert resp.status_code == 422
    assert resp.json()["codes"] == ["rent_schedule.cannot_withdraw_last"]


def test_duplicate_date_guard_and_reuse_after_withdraw(client_a):
    setup = _flat_with_rent(client_a)
    tenancy_id = setup["tenancy"]["id"]
    [initial] = ok(client_a.get(f"/api/tenancies/{tenancy_id}/rent-schedule"))

    # Duplicate effective_from on POST /api/rent-schedule is refused.
    dup_initial = client_a.post(
        "/api/rent-schedule",
        json={
            "tenancy_id": tenancy_id,
            "effective_from": initial["effective_from"],
            "cold_rent": "999.00",
            "operating_costs_prepayment": "200.00",
            "reason": "agreement",
        },
    )
    assert dup_initial.status_code == 422
    assert dup_initial.json()["codes"] == ["rent_schedule.duplicate_date"]

    # reason='withdrawn' is refused directly on POST /api/rent-schedule.
    direct_withdraw = client_a.post(
        "/api/rent-schedule",
        json={
            "tenancy_id": tenancy_id,
            "effective_from": "2025-07-01",
            "cold_rent": "999.00",
            "operating_costs_prepayment": "200.00",
            "reason": "withdrawn",
            "supersedes_id": initial["id"],
        },
    )
    assert direct_withdraw.status_code == 422

    # Add a step on 2025-07-01; adding another on the same date fails.
    step = create(
        client_a,
        "/api/rent-schedule",
        {
            "tenancy_id": tenancy_id,
            "effective_from": "2025-07-01",
            "cold_rent": "1100.00",
            "operating_costs_prepayment": "250.00",
            "reason": "staffel_step",
        },
    )
    dup_step = client_a.post(
        "/api/rent-schedule",
        json={
            "tenancy_id": tenancy_id,
            "effective_from": "2025-07-01",
            "cold_rent": "1150.00",
            "operating_costs_prepayment": "250.00",
            "reason": "agreement",
        },
    )
    assert dup_step.status_code == 422
    assert dup_step.json()["codes"] == ["rent_schedule.duplicate_date"]

    # Correcting step to move onto initial's active date is refused.
    move_conflict = client_a.post(
        f"/api/rent-schedule/{step['id']}/corrections",
        json={"effective_from": initial["effective_from"]},
    )
    assert move_conflict.status_code == 422
    assert move_conflict.json()["codes"] == ["rent_schedule.duplicate_date"]

    # After withdrawing step, adding a new row on 2025-07-01 succeeds.
    create(client_a, f"/api/rent-schedule/{step['id']}/withdraw", None)
    replacement = create(
        client_a,
        "/api/rent-schedule",
        {
            "tenancy_id": tenancy_id,
            "effective_from": "2025-07-01",
            "cold_rent": "1120.00",
            "operating_costs_prepayment": "250.00",
            "reason": "agreement",
        },
    )
    assert (
        ok(client_a.get(f"/api/tenancies/{tenancy_id}/rent?at=2025-07-01"))["id"]
        == replacement["id"]
    )


def test_correct_in_place_allowed_with_legacy_duplicate_date(client_a, app_engine, auth_a):
    setup = _flat_with_rent(client_a)
    tenancy_id = UUID(setup["tenancy"]["id"])
    [initial] = ok(client_a.get(f"/api/tenancies/{tenancy_id}/rent-schedule"))

    # Simulate an existing historical duplicate directly in DB on initial's effective_from.
    with workspace_transaction(app_engine, auth_a.workspace_id) as conn:
        dup_id = conn.execute(
            insert(rent_table)
            .values(
                workspace_id=auth_a.workspace_id,
                tenancy_id=tenancy_id,
                effective_from=date.fromisoformat(initial["effective_from"]),
                cold_rent=Decimal("999.00"),
                operating_costs_prepayment=Decimal("100.00"),
                reason="agreement",
            )
            .returning(rent_table.c.id)
        ).scalar_one()

    # Correcting the initial row in place (keeping its own effective_from) still works.
    corrected = create(
        client_a,
        f"/api/rent-schedule/{initial['id']}/corrections",
        {"cold_rent": "975.00"},
    )
    assert corrected["effective_from"] == initial["effective_from"]
    assert corrected["cold_rent"] == "975.00"
    assert str(dup_id) != corrected["id"]


def test_tax_facts_and_flat_rate_ignore_withdrawn_rows(client_a, app_engine, auth_a):
    setup = _flat_with_rent(client_a)
    property_id = UUID(setup["property"]["id"])
    tenancy_id = setup["tenancy"]["id"]
    client_a.patch(
        f"/api/tenancies/{tenancy_id}",
        json={"operating_costs_terms": "flat_rate"},
    )
    future = create(
        client_a,
        "/api/rent-schedule",
        {
            "tenancy_id": tenancy_id,
            "effective_from": "2027-01-01",
            "cold_rent": "950.00",
            "operating_costs_prepayment": "320.00",
            "reason": "rent_increase",
        },
    )

    with workspace_transaction(app_engine, auth_a.workspace_id) as conn:
        before = draft_facts(conn, property_id, tax_year=2026, today=date(2026, 6, 1))
        [t_before] = before.tenancies
        assert recorded_change(t_before, date(2026, 6, 1)) is not None

    create(client_a, f"/api/rent-schedule/{future['id']}/withdraw", None)

    with workspace_transaction(app_engine, auth_a.workspace_id) as conn:
        after = draft_facts(conn, property_id, tax_year=2026, today=date(2026, 6, 1))
        [t_after] = after.tenancies
        assert recorded_change(t_after, date(2026, 6, 1)) is None
        assert len(t_after.rents) == 1
        assert len(list_rent_schedule(conn, UUID(tenancy_id))) == 3
