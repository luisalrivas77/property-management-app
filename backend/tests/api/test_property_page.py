"""The Immobilien list's first view in one read (phase 10 §7.38): GET /properties/page. Every part
equals the answer of the read it replaces, and the read sends the same number of statements
for one unit or many (no read per unit or tenancy). Invented values only."""

import pytest
from api_support import create, loan_body, new_property, new_tenancy, new_tenant, new_unit, ok
from sqlalchemy import event

pytestmark = pytest.mark.db


def _flat(client, *, rooms: int) -> str:
    pid = new_property(client)["id"]
    tenant = new_tenant(client)
    second = new_tenant(client)
    for n in range(rooms):
        unit = new_unit(client, pid, label=f"Zimmer {n + 1}")
        if n % 2 == 0:
            new_tenancy(
                client,
                unit["id"],
                tenant["id"],
                operating_costs_terms="flat_rate",
                end_date="2029-12-31",
                initial_rent={"cold_rent": "520.00", "operating_costs_prepayment": "110.00"},
            )
            new_tenancy(
                client,
                unit["id"],
                second["id"],
                start_date="2030-01-01",
                initial_rent={"cold_rent": "530.00", "operating_costs_prepayment": "110.00"},
            )
    return pid


def test_every_part_is_the_answer_of_the_read_it_replaces(client_a):
    pid = _flat(client_a, rooms=3)
    create(client_a, "/api/loans", loan_body(pid))
    empty = new_property(client_a, label="Wohnung B")["id"]  # no units, no shares

    page = ok(client_a.get("/api/properties/page"))

    assert [f["property"] for f in page["flats"]] == ok(client_a.get("/api/properties"))
    assert page["owners"] == ok(client_a.get("/api/owners"))
    assert page["tenants"] == ok(client_a.get("/api/tenants"))
    for flat in page["flats"]:
        base = f"/api/properties/{flat['property']['id']}"
        assert flat["units"] == ok(client_a.get(f"{base}/units"))
        assert flat["loans"] == ok(client_a.get(f"{base}/loans"))
        assert flat["card"] == ok(client_a.get(f"{base}/card"))
        assert flat["purchase"] == ok(client_a.get(f"{base}/purchase-summary"))
        assert flat["checklist"] == ok(client_a.get(f"{base}/checklist"))
        tenancies = [
            t
            for unit in flat["units"]
            for t in ok(client_a.get(f"/api/units/{unit['id']}/tenancies"))
        ]
        assert flat["tenancies"] == tenancies
        ownership = client_a.get(f"{base}/ownership")
        if ownership.status_code == 404:  # no shares set yet
            assert flat["ownership"] is None
        else:
            assert flat["ownership"] == ok(ownership)
        if flat["property"]["id"] == empty:
            assert flat["units"] == [] and flat["tenancies"] == []
    by_id = {f["property"]["id"]: f for f in page["flats"]}
    assert len(by_id[pid]["tenancies"]) == 4 and len(by_id[pid]["tenancies"][0]["parties"]) == 1


def _statements(client, app_engine) -> int:
    statements: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(app_engine, "before_cursor_execute", record)
    try:
        ok(client.get("/api/properties/page"))
    finally:
        event.remove(app_engine, "before_cursor_execute", record)
    # The store's one-off check of its version table (on its first kept route) is not the read's.
    return len([x for x in statements if "workspace_table_version" not in x])


def test_more_rooms_and_tenancies_send_no_more_statements(client_a, app_engine):
    pid = _flat(client_a, rooms=1)
    one = _statements(client_a, app_engine)
    tenant = new_tenant(client_a)
    for n in range(5):
        unit = new_unit(client_a, pid, label=f"Zimmer {n + 2}")
        new_tenancy(
            client_a,
            unit["id"],
            tenant["id"],
            initial_rent={"cold_rent": "500.00", "operating_costs_prepayment": "100.00"},
        )
    six = _statements(client_a, app_engine)
    assert one > 0 and six == one, (one, six)
