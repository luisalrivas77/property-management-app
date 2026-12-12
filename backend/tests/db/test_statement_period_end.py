"""A card statement's stated period end (phase 10 §7.50 3, D650; migration 0072): the import
stores it. Invented statements only (tests/test_card_pdf.py)."""

from datetime import date

import pytest
from db.test_services_card_import import _card, _first, _import
from sqlalchemy import select

from hausbuch.db.tables import statement_import as import_table
from hausbuch.schemas.enums import ImportStatus

pytestmark = pytest.mark.db


def _period_ends(conn, account_id) -> list[tuple]:
    s = import_table.c
    return conn.execute(
        select(s.last_booking_on, s.period_end, s.status).where(s.account_id == account_id)
    ).all()


def test_importing_a_card_statement_stores_its_period_end(run, read, blob_store, fresh_workspaces):
    ws, _ = fresh_workspaces
    account = _card(run, ws)
    imported = _import(run, blob_store, ws, account.id, _first())
    assert imported.status is ImportStatus.RECONCILED
    assert read(ws, _period_ends, account.id) == [
        (date(2026, 2, 9), date(2026, 2, 14), ImportStatus.RECONCILED.value)
    ]
