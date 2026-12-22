"""GET and POST /api/tenancies/{id}/flat-rate-letter (phase-4.md D155 (7)) over HTTP: the
figures of a Grundsteuer rise from two confirmed schedules, the letter as a downloaded PDF,
flat_rate.no_letter without a rise, and workspace isolation. Synthetic data."""

import io
from uuid import uuid4

import pytest
from api_support import create, new_property, new_tenancy, new_tenant, new_unit, ok, upload
from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy import insert
from test_tax_inputs import sessions as sessions  # noqa: F401 (users exist: recorded_by FK)

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import document_extraction as extraction_table

pytestmark = pytest.mark.db


def _schedule(pid: str, doc: str, year: int, quarter: str) -> dict:
    return {
        "property_id": pid,
        "kind": "grundsteuer_schedule",
        "tax_year": year,
        "document_id": doc,
        "value": {
            "annual_amount": f"{4 * int(quarter)}.00",
            "instalments": [
                {"due_on": f"{year}-{m}-15", "amount": f"{quarter}.00"}
                for m in ("02", "05", "08", "11")
            ],
            "rhythm": "quarterly",
        },
    }


def _flat_rate(client, *, schedules: bool = True) -> str:
    pid = new_property(client)["id"]  # bought in 2024
    unit = new_unit(client, pid, label="Zimmer 1")
    tenant = new_tenant(client)
    tenancy = new_tenancy(client, unit["id"], tenant["id"], operating_costs_terms="flat_rate")
    create(
        client,
        "/api/rent-schedule",
        {
            "tenancy_id": tenancy["id"],
            "effective_from": "2024-07-01",
            "cold_rent": "400.00",
            "operating_costs_prepayment": "100.00",
            "reason": "initial",
        },
    )
    if schedules:
        doc = ok(upload(client, b"%PDF-1.7 Grundsteuerbescheid", filename="gst.pdf"), 201)["id"]
        path = f"/api/properties/{pid}/tax-inputs"
        create(client, path, _schedule(pid, doc, 2024, "120"))  # 40.00 a month
        create(client, path, _schedule(pid, doc, 2025, "186"))  # 62.00 a month: +22.00
    return tenancy["id"]


def test_the_figures_and_the_pdf(client_a):
    tenancy_id = _flat_rate(client_a)
    path = f"/api/tenancies/{tenancy_id}/flat-rate-letter"
    got = ok(client_a.get(path, params={"sent_on": "2030-01-15"}))
    assert (got["kind"], got["rise"], got["new_pauschale"], got["new_total"]) == (
        "raise",
        "22.00",
        "122.00",
        "522.00",
    )
    assert (got["sent_on"], got["starts_on"]) == ("2030-01-15", "2030-03-01")
    assert [r["category"] for r in got["reasons"]] == ["grundsteuer"]
    assert got["tenant_names"] == ["Anna Beispiel"]
    assert got["tenant_emails"] == []
    assert got["enclosures"] == []  # untyped document is not enclosed

    response = client_a.post(
        path,
        json={"sent_on": "2030-01-15", "sender_name": "Eigentümer A", "sender_address": ["X 1"]},
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"].startswith("attachment")
    assert response.headers["cache-control"] == "private, no-store"
    text = " ".join(p.extract_text() for p in PdfReader(io.BytesIO(response.content)).pages)
    assert "122,00 €" in text and "01.03.2030" in text and "Anna Beispiel" in text


def test_no_letter_without_a_rise(client_a):
    tenancy_id = _flat_rate(client_a, schedules=False)
    response = client_a.get(f"/api/tenancies/{tenancy_id}/flat-rate-letter")
    assert (response.status_code, response.json()["code"]) == (422, "flat_rate.no_letter")


def test_another_workspace_sees_nothing(client_a, client_b):
    tenancy_id = _flat_rate(client_a)
    response = client_b.get(f"/api/tenancies/{tenancy_id}/flat-rate-letter")
    assert (response.status_code, response.json()["entity_type"]) == (404, "tenancy")
    response = client_b.post(
        f"/api/tenancies/{tenancy_id}/flat-rate-letter",
        json={"sent_on": "2030-01-15", "sender_name": "B"},
    )
    assert response.status_code == 404
    assert client_a.get(f"/api/tenancies/{uuid4()}/flat-rate-letter").status_code == 404


def _plan(client, engine, ws, pid: str, title: str, fields: dict) -> str:
    """A Wirtschaftsplan of the property with its stored reading (the API writes a reading only
    through the worker's AI read, so the test stores it as the household's own version)."""
    doc = ok(upload(client, f"%PDF-1.7 {title}".encode(), filename="wp.pdf"), 201)["id"]
    typing = {"type": "wirtschaftsplan", "title": title, "document_date": "2029-11-10"}
    ok(client.put(f"/api/documents/{doc}/typing", json={"typing": typing}))
    stored = {
        k: {"value": v, "confidence": "high", "checks": ["validates"]} for k, v in fields.items()
    }
    with workspace_transaction(engine, ws) as conn:
        conn.execute(
            insert(extraction_table).values(
                workspace_id=ws,
                document_id=doc,
                version=1,
                source="manual",
                kind="wirtschaftsplan",
                fields=stored,
            )
        )
    create(client, f"/api/documents/{doc}/links", {"target_type": "property", "target_id": pid})
    return doc


def test_a_rise_from_a_decided_plan_names_the_plan_and_starts_with_it(
    client_a, app_engine, fresh_workspaces
):
    """D155 (g5) through the real services: the plan in force when the Pauschale was set (150 €
    passable) and one decided for 1 Jan 2030 (180 €); sent on 15 Oct 2029 the letter starts with
    the plan, not on 1 Dec, and names the plan by its title and date."""
    tenancy_id = _flat_rate(client_a, schedules=False)
    unit_id = ok(client_a.get(f"/api/tenancies/{tenancy_id}"))["unit_id"]
    pid = ok(client_a.get(f"/api/units/{unit_id}"))["property_id"]
    base = {"hausgeld_total_monthly": "250.00", "hausgeld_ruecklage_monthly": "40.00"}
    ws = fresh_workspaces[0]
    plan_2024 = _plan(client_a, app_engine, ws, pid, "Wirtschaftsplan 2024", base | {
        "valid_from": "2024-01-01", "hausgeld_umlagefaehig_monthly": "150.00"
    })  # fmt: skip
    decided = _plan(client_a, app_engine, ws, pid, "Wirtschaftsplan 2030", base | {
        "valid_from": "2030-01-01", "hausgeld_total_monthly": "300.00"
    })  # fmt: skip
    path = f"/api/tenancies/{tenancy_id}/flat-rate-letter"
    # the decided plan's passable part is unknown: no letter, never the whole advance
    response = client_a.get(path, params={"sent_on": "2029-10-15"})
    assert (response.status_code, response.json()["code"]) == (422, "flat_rate.no_letter")
    body = {"passable_monthly": "180.00", "shown_version": 1}
    ok(client_a.put(f"/api/documents/{decided}/hausgeld-passable", json=body))

    got = ok(client_a.get(path, params={"sent_on": "2029-10-15"}))
    assert (got["kind"], got["rise"], got["new_pauschale"]) == ("raise", "30.00", "130.00")
    assert [e["document_id"] for e in got["enclosures"]] == [plan_2024, decided]
    assert [e["filename"] for e in got["enclosures"]] == [
        "Wirtschaftsplan-2024-vom-10-11-2029.pdf",
        "Wirtschaftsplan-2030-vom-10-11-2029.pdf",
    ]
    assert (got["cost_from"], got["starts_on"]) == ("2030-01-01", "2030-01-01")
    [reason] = got["reasons"]
    assert reason["category"] == "hausgeld_umlagefaehig"
    assert [s["kind"] for s in reason["now_sources"]] == ["document"]
    assert reason["now_sources"][0]["id"] == decided

    letter = {"sent_on": "2029-10-15", "sender_name": "Eigentümer A", "sender_address": ["X 1"]}
    response = client_a.post(path, json=letter)
    assert response.status_code == 200
    pages = PdfReader(io.BytesIO(response.content)).pages
    text = " ".join(" ".join(p.extract_text().split()) for p in pages)
    assert "Wirtschaftsplan 2030 vom 10.11.2029" in text  # by title and date, D155 (7)
    assert "Wirtschaftsplan 2024 vom 10.11.2029" in text
    assert "ab dem 01.01.2030, dem Beginn des Wirtschaftsplans" in text
    assert "130,00 €" in text


def test_tenant_names_and_emails_primary_first_and_deduped(client_a):
    pid = new_property(client_a)["id"]
    unit = new_unit(client_a, pid, label="Zimmer 2")
    co1 = new_tenant(client_a, full_name="Erika Beispiel", email="max@example.com")
    co2 = new_tenant(client_a, full_name="Carla Co", email="   ")
    co3 = new_tenant(client_a, full_name="David Dritte", email="david@example.com")
    primary = new_tenant(client_a, full_name="  Max Muster  ", email=" Max@Example.com ")
    tenancy = create(
        client_a,
        "/api/tenancies",
        {
            "unit_id": unit["id"],
            "parties": [
                {"tenant_id": co1["id"], "role": "co_tenant"},
                {"tenant_id": co2["id"], "role": "co_tenant"},
                {"tenant_id": primary["id"], "role": "primary"},
                {"tenant_id": co3["id"], "role": "co_tenant"},
            ],
            "start_date": "2024-07-01",
            "rent_model": "fixed",
            "operating_costs_terms": "flat_rate",
        },
    )
    create(
        client_a,
        "/api/rent-schedule",
        {
            "tenancy_id": tenancy["id"],
            "effective_from": "2024-07-01",
            "cold_rent": "400.00",
            "operating_costs_prepayment": "100.00",
            "reason": "initial",
        },
    )
    doc = ok(upload(client_a, b"%PDF-1.7 Grundsteuerbescheid", filename="gst.pdf"), 201)["id"]
    path = f"/api/properties/{pid}/tax-inputs"
    create(client_a, path, _schedule(pid, doc, 2024, "120"))
    create(client_a, path, _schedule(pid, doc, 2025, "186"))

    got = ok(
        client_a.get(
            f"/api/tenancies/{tenancy['id']}/flat-rate-letter",
            params={"sent_on": "2030-01-15"},
        )
    )
    expected_co_names = [
        t["full_name"] for t in sorted([co1, co2, co3], key=lambda item: item["id"])
    ]
    assert got["tenant_names"] == ["Max Muster", *expected_co_names]
    assert got["tenant_emails"] == ["Max@Example.com", "david@example.com"]


def _pdf_bytes(text: str) -> bytes:
    buf = io.BytesIO()
    canvas = Canvas(buf)
    canvas.drawString(72, 720, text)
    canvas.showPage()
    canvas.save()
    return buf.getvalue()


def test_enclosures_metadata_and_combined_pdf_merge(client_a):
    pid = new_property(client_a)["id"]
    unit = new_unit(client_a, pid, label="Zimmer 1")
    tenant = new_tenant(client_a)
    tenancy = new_tenancy(client_a, unit["id"], tenant["id"], operating_costs_terms="flat_rate")
    create(
        client_a,
        "/api/rent-schedule",
        {
            "tenancy_id": tenancy["id"],
            "effective_from": "2024-07-01",
            "cold_rent": "400.00",
            "operating_costs_prepayment": "100.00",
            "reason": "initial",
        },
    )
    doc = ok(
        upload(
            client_a,
            _pdf_bytes("GRUNDSTEUER_SUPPORT_MARKER_2025"),
            filename="secret_owner_scan_123.pdf",
        ),
        201,
    )["id"]
    ok(
        client_a.put(
            f"/api/documents/{doc}/typing",
            json={
                "typing": {
                    "type": "bescheid",
                    "title": "Grundsteuerbescheid 2025",
                    "document_date": "2025-02-01",
                }
            },
        )
    )
    tax_path = f"/api/properties/{pid}/tax-inputs"
    create(client_a, tax_path, _schedule(pid, doc, 2024, "120"))
    create(client_a, tax_path, _schedule(pid, doc, 2025, "186"))

    path = f"/api/tenancies/{tenancy['id']}/flat-rate-letter"
    got = ok(client_a.get(path, params={"sent_on": "2030-01-15"}))
    assert got["enclosures"] == [
        {
            "document_id": doc,
            "label": "Grundsteuerbescheid 2025 vom 01.02.2025",
            "media_type": "application/pdf",
            "filename": "Grundsteuerbescheid-2025-vom-01-02-2025.pdf",
        }
    ]
    assert "secret_owner_scan" not in got["enclosures"][0]["filename"]

    plain = client_a.post(
        path,
        json={"sent_on": "2030-01-15", "sender_name": "Eigentümer A", "sender_address": ["X 1"]},
    )
    assert plain.status_code == 200
    plain_pages = len(PdfReader(io.BytesIO(plain.content)).pages)

    combined = client_a.post(
        path,
        json={
            "sent_on": "2030-01-15",
            "sender_name": "Eigentümer A",
            "sender_address": ["X 1"],
            "attach_document_ids": [doc, doc],
        },
    )
    assert combined.status_code == 200
    assert "-mit-Nachweisen.pdf" in combined.headers["content-disposition"]
    reader = PdfReader(io.BytesIO(combined.content))
    assert len(reader.pages) == plain_pages + 1
    text = " ".join(p.extract_text() for p in reader.pages)
    assert "122,00 €" in text
    assert "GRUNDSTEUER_SUPPORT_MARKER_2025" in text


def test_enclosure_security_rejects_unrelated_and_other_workspace_docs(client_a, client_b):
    tenancy_id = _flat_rate(client_a)
    unrelated_a = ok(upload(client_a, _pdf_bytes("PAYSLIP_A"), filename="payslip.pdf"), 201)["id"]
    other_ws_doc = ok(upload(client_b, _pdf_bytes("OTHER_WS"), filename="other.pdf"), 201)["id"]

    path = f"/api/tenancies/{tenancy_id}/flat-rate-letter"
    for bad_id in (unrelated_a, other_ws_doc):
        response = client_a.post(
            path,
            json={
                "sent_on": "2030-01-15",
                "sender_name": "Eigentümer A",
                "attach_document_ids": [bad_id],
            },
        )
        assert (response.status_code, response.json()["code"]) == (
            422,
            "flat_rate.enclosure_not_allowed",
        )


def test_enclosure_rejects_non_pdf(client_a):
    pid = new_property(client_a)["id"]
    unit = new_unit(client_a, pid, label="Zimmer 1")
    tenant = new_tenant(client_a)
    tenancy = new_tenancy(client_a, unit["id"], tenant["id"], operating_costs_terms="flat_rate")
    create(
        client_a,
        "/api/rent-schedule",
        {
            "tenancy_id": tenancy["id"],
            "effective_from": "2024-07-01",
            "cold_rent": "400.00",
            "operating_costs_prepayment": "100.00",
            "reason": "initial",
        },
    )
    jpeg_doc = ok(
        upload(
            client_a,
            b"\xff\xd8\xff\xe0\x00\x10JFIF",
            media_type="image/jpeg",
            filename="g.jpg",
        ),
        201,
    )["id"]
    ok(
        client_a.put(
            f"/api/documents/{jpeg_doc}/typing",
            json={
                "typing": {
                    "type": "bescheid",
                    "title": "Grundsteuerbescheid Foto",
                    "document_date": "2025-02-01",
                }
            },
        )
    )
    tax_path = f"/api/properties/{pid}/tax-inputs"
    create(client_a, tax_path, _schedule(pid, jpeg_doc, 2024, "120"))
    create(client_a, tax_path, _schedule(pid, jpeg_doc, 2025, "186"))

    path = f"/api/tenancies/{tenancy['id']}/flat-rate-letter"
    got = ok(client_a.get(path, params={"sent_on": "2030-01-15"}))
    assert got["enclosures"][0]["media_type"] == "image/jpeg"
    assert got["enclosures"][0]["filename"] == "Grundsteuerbescheid-Foto-vom-01-02-2025.jpg"

    response = client_a.post(
        path,
        json={
            "sent_on": "2030-01-15",
            "sender_name": "Eigentümer A",
            "attach_document_ids": [jpeg_doc],
        },
    )
    assert (response.status_code, response.json()["code"]) == (422, "flat_rate.enclosure_not_pdf")


def test_enclosures_exclude_bank_statement_documents(client_a):
    pid = new_property(client_a)["id"]
    unit = new_unit(client_a, pid, label="Zimmer 1")
    tenant = new_tenant(client_a)
    tenancy = new_tenancy(client_a, unit["id"], tenant["id"], operating_costs_terms="flat_rate")
    create(
        client_a,
        "/api/rent-schedule",
        {
            "tenancy_id": tenancy["id"],
            "effective_from": "2024-07-01",
            "cold_rent": "400.00",
            "operating_costs_prepayment": "100.00",
            "reason": "initial",
        },
    )
    stmt_doc = ok(
        upload(client_a, _pdf_bytes("BANK_STATEMENT_PRIVATE"), filename="kontoauszug.pdf"),
        201,
    )["id"]
    ok(
        client_a.put(
            f"/api/documents/{stmt_doc}/typing",
            json={
                "typing": {
                    "type": "statement",
                    "title": "Kontoauszug Januar 2025",
                    "document_date": "2025-02-01",
                }
            },
        )
    )
    tax_path = f"/api/properties/{pid}/tax-inputs"
    create(client_a, tax_path, _schedule(pid, stmt_doc, 2024, "120"))
    create(client_a, tax_path, _schedule(pid, stmt_doc, 2025, "186"))

    path = f"/api/tenancies/{tenancy['id']}/flat-rate-letter"
    got = ok(client_a.get(path, params={"sent_on": "2030-01-15"}))
    assert got["enclosures"] == []

    plain = client_a.post(
        path,
        json={"sent_on": "2030-01-15", "sender_name": "Eigentümer A", "sender_address": ["X 1"]},
    )
    assert plain.status_code == 200
    text = " ".join(p.extract_text() for p in PdfReader(io.BytesIO(plain.content)).pages)
    assert "Kontoauszug Januar 2025 vom 01.02.2025" in text

    rejected = client_a.post(
        path,
        json={
            "sent_on": "2030-01-15",
            "sender_name": "Eigentümer A",
            "attach_document_ids": [stmt_doc],
        },
    )
    assert (rejected.status_code, rejected.json()["code"]) == (
        422,
        "flat_rate.enclosure_not_allowed",
    )
