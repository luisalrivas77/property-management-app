"""POST /documents/{id}/import-exchange and /exchange-account, and `exchange_offer` on
GET /documents/{id} (phase 6 §19, D428). The service and the job are covered in
tests/db/test_exchange_export_from_dokumente.py; these check the routes: status codes, the read
shape, that no cell of the file travels. Invented files only (tests/fixtures/phase6/)."""

from datetime import UTC, datetime

import fixture_models_phase6 as fixtures
import pytest
from api_support import ok, upload
from sqlalchemy import text

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import proposal as proposal_table
from hausbuch.schemas.enums import ProposalStatus
from hausbuch.services.proposals import PROPOSAL_EXCHANGE_EXPORT_NOT_READ

pytestmark = pytest.mark.db

T0 = datetime(2026, 12, 7, 19, 0, tzinfo=UTC)
BISON = fixtures.load("bison_csv")
BISON_TEXT = next(c for c in BISON.parse_cases if c.id == "real_layout").text


def _stopped_upload(client, app_engine, workspace_id):
    """The export uploaded through Dokumente, and the stop the document job records for it,
    written directly (the job is covered in tests/db)."""
    document = ok(upload(client, BISON_TEXT.encode(), media_type="text/csv", filename="x.csv"), 201)
    with workspace_transaction(app_engine, workspace_id) as conn:
        conn.execute(
            proposal_table.insert().values(
                workspace_id=workspace_id,
                document_id=document["id"],
                status=ProposalStatus.FAILED.value,
                error_code=PROPOSAL_EXCHANGE_EXPORT_NOT_READ,
                created_at=T0,
                updated_at=T0,
            )
        )
    return document


def test_create_the_exchange_account_then_the_offer_is_gone(client_a, app_engine, auth_a):
    document = _stopped_upload(client_a, app_engine, auth_a.workspace_id)
    path = f"/api/documents/{document['id']}"
    offer = ok(client_a.get(path))["exchange_offer"]
    assert offer == {
        "provider": "BISON",
        "kind": "transactions",
        "candidates": [],
        "suggested_account_id": None,
        "can_create": True,
    }
    created = ok(client_a.post(f"{path}/exchange-account", json={"label": "BISON"}), 201)
    assert created["account"]["kind"] == "exchange"
    assert created["account"]["provider"] == "BISON"
    assert created["upload"]["movement_import"]["document_id"] == document["id"]
    assert ok(client_a.get(path))["exchange_offer"] is None
    again = client_a.post(f"{path}/exchange-account", json={"label": "BISON"})
    assert ok(again, 422)["code"] == "exchange.no_account_offer"


def test_import_onto_the_account_201_then_200(client_a, app_engine, auth_a):
    document = _stopped_upload(client_a, app_engine, auth_a.workspace_id)
    account = ok(
        client_a.post(
            "/api/accounts",
            json={
                "label": "BISON",
                "bank": "BISON",
                "kind": "exchange",
                "provider": "BISON",
                "opening_balance": "0.00",
                "opening_balance_on": "2026-01-01",
            },
        ),
        201,
    )
    path = f"/api/documents/{document['id']}"
    offer = ok(client_a.get(path))["exchange_offer"]
    assert offer["suggested_account_id"] == account["id"]
    body = {"account_id": account["id"]}
    first = ok(client_a.post(f"{path}/import-exchange", json=body), 201)
    second = ok(client_a.post(f"{path}/import-exchange", json=body), 200)
    assert first["movement_import"]["id"] == second["movement_import"]["id"]


def test_unknown_document_404(client_a):
    missing = "00000000-0000-4000-8000-000000000000"
    response = client_a.post(
        f"/api/documents/{missing}/import-exchange", json={"account_id": missing}
    )
    assert response.status_code == 404


def test_a_statement_read_without_bookings_is_flagged_on_its_page(client_a, app_engine, auth_a):
    """Phase 6 §19 (D434): GET /documents/{id} says a decided statement reading gave no
    bookings, and Zu prüfen holds its one card."""
    document = ok(upload(client_a, b"%PDF-1.7 Kontoauszug", filename="auszug.pdf"), 201)
    path = f"/api/documents/{document['id']}"
    assert ok(client_a.get(path))["statement_no_bookings"] is False
    with workspace_transaction(app_engine, auth_a.workspace_id) as conn:
        conn.execute(
            proposal_table.insert().values(
                workspace_id=auth_a.workspace_id,
                document_id=document["id"],
                status=ProposalStatus.REJECTED.value,
                decided_at=T0,
                kind="statement",
                created_at=T0,
                updated_at=T0,
            )
        )
    detail = ok(client_a.get(path))
    assert detail["statement_no_bookings"] is True
    assert detail["statement_offer"] is None  # not a format Hausbuch reads itself
    cards = [i for i in ok(client_a.get("/api/inbox")) if i["kind"] == "statement_no_bookings"]
    assert [c["document_id"] for c in cards] == [document["id"]]


def _bison_account(client) -> dict:
    return ok(
        client.post(
            "/api/accounts",
            json={
                "label": "BISON",
                "bank": "BISON",
                "kind": "exchange",
                "provider": "BISON",
                "opening_balance": "0.00",
                "opening_balance_on": "2026-01-01",
            },
        ),
        201,
    )


def _nothing_read(app_engine, workspace_id) -> None:
    with workspace_transaction(app_engine, workspace_id) as conn:
        assert conn.execute(text("SELECT count(*) FROM movement_import")).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM asset_movement")).scalar_one() == 0


def test_another_workspace_cannot_read_or_create_from_a_document(
    client_a, client_b, app_engine, auth_a, fresh_workspaces
):
    """Review of §19 (workspace isolation): workspace B posting A's document id is 404 on
    both routes, and nothing is written in either workspace."""
    document = _stopped_upload(client_a, app_engine, auth_a.workspace_id)
    path = f"/api/documents/{document['id']}"
    b_account = _bison_account(client_b)
    imported = client_b.post(f"{path}/import-exchange", json={"account_id": b_account["id"]})
    assert imported.status_code == 404
    created = client_b.post(f"{path}/exchange-account", json={"label": "BISON"})
    assert created.status_code == 404
    _nothing_read(app_engine, auth_a.workspace_id)
    _nothing_read(app_engine, fresh_workspaces[1])
    with workspace_transaction(app_engine, fresh_workspaces[1]) as conn:
        exchanges = "SELECT count(*) FROM account WHERE kind = 'exchange'"
        assert conn.execute(text(exchanges)).scalar_one() == 1  # B's own, nothing more


def test_a_document_cannot_be_read_onto_another_workspaces_account(
    client_a, client_b, app_engine, auth_a, fresh_workspaces
):
    document = _stopped_upload(client_a, app_engine, auth_a.workspace_id)
    b_account = _bison_account(client_b)
    response = client_a.post(
        f"/api/documents/{document['id']}/import-exchange", json={"account_id": b_account["id"]}
    )
    assert response.status_code == 404
    _nothing_read(app_engine, auth_a.workspace_id)
    _nothing_read(app_engine, fresh_workspaces[1])
