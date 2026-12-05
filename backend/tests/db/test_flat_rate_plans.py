"""The Wirtschaftspläne the Nebenkostenpauschale check reads and the household's typed passable
part (docs/phases/phase-4.md D155 (g), services/flat_rate_plans.py), against a real database."""

from datetime import date
from decimal import Decimal

import pytest
from db.matching_support import World
from sqlalchemy import insert, select

from hausbuch.db.tables import ai_call as ai_call_table
from hausbuch.db.tables import document_extraction as extraction_table
from hausbuch.db.tables import document_link as link_table
from hausbuch.rules.errors import FLAT_RATE_PASSABLE_ABOVE_ADVANCE, RuleError
from hausbuch.schemas.enums import ExtractionKind
from hausbuch.schemas.performance import HausgeldPassableBody
from hausbuch.services.documents import (
    EXTRACTION_KIND_MISMATCH,
    EXTRACTION_STALE,
    current_extraction,
)
from hausbuch.services.flat_rate_plans import property_plans, set_hausgeld_passable

pytestmark = pytest.mark.db

PLAN = {
    "tax_year": 2027,
    "valid_from": "2027-01-01",
    "hausgeld_total_monthly": "250.00",
    "hausgeld_ruecklage_monthly": "40.00",
}


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0])


def _plan(world: World, fields: dict, **kwargs) -> object:
    return world.document(
        "wirtschaftsplan", fields, type="wirtschaftsplan", title="Wirtschaftsplan 2027", **kwargs
    )


def _cited(value: str | list[str], quote: str) -> dict:
    """A value as the model reads it: cited, the value in the quote."""
    return {
        "value": value,
        "source": {"page": 1, "quote": quote},
        "checks": ["cited", "value_in_quote", "validates"],
        "confidence": "high",
    }


def _version(world: World, doc, fields: dict, version: int = 2) -> None:
    """A later reading of the document (stored as it is, not through the typing form)."""

    def q(conn):
        conn.execute(
            insert(extraction_table).values(
                workspace_id=world.ws,
                document_id=doc,
                version=version,
                source="manual",
                kind="wirtschaftsplan",
                fields=fields,
                created_at=world.now,
            )
        )

    world.query(q)


def test_the_property_plans_with_their_passable_part(world):
    typed = _plan(world, PLAN | {"hausgeld_umlagefaehig_monthly": "150.00"})
    _plan(world, PLAN | {"valid_from": "2028-01-01"}, link_property=False)  # not the property's
    lines = ["Betriebskosten | 150,00 | monat | umlagefaehig"]
    lines.append("Verwaltung | 60,00 | monat | nicht_umlagefaehig")
    listed = _plan(world, PLAN | {"valid_from": "2028-01-01"})
    hand = {name: ev_hand(value) for name, value in (PLAN | {"valid_from": "2028-01-01"}).items()}
    _version(world, listed, hand | {"cost_lines": _cited(lines, "Einzelwirtschaftsplan WE 3")})
    plans = world.query(property_plans, world.property_id)
    by_id = {p.document_id: p for p in plans}
    assert set(by_id) == {typed, listed}
    first = by_id[typed]
    assert (first.title, first.valid_from, first.total_monthly, first.ruecklage_monthly) == (
        "Wirtschaftsplan 2027",
        date(2027, 1, 1),
        Decimal("250.00"),
        Decimal("40.00"),
    )
    assert (first.passable_hand, first.passable_printed) == (Decimal("150.00"), None)
    assert by_id[listed].cost_lines == lines


def test_the_whole_advance_read_as_passable_is_never_taken(world):
    """The defect of 5 Dec 2026: a reading that put the Vorschuss auf Bewirtschaftung into
    „davon umlagefähig“ gives no passable part; a printed one that names it does."""
    doc = _plan(world, PLAN)
    fields = {
        name: {"value": value, "confidence": "high", "checks": ["validates"]}
        for name, value in PLAN.items()
    }
    advance = _cited("210.00", "Vorschuss auf Bewirtschaftung 210,00 EUR")
    _version(world, doc, fields | {"hausgeld_umlagefaehig_monthly": advance})
    [plan] = world.query(property_plans, world.property_id)
    assert (plan.passable_hand, plan.passable_printed, plan.extraction_version) == (None, None, 2)
    printed = _cited("120.00", "davon umlagefähige Kosten 120,00 EUR")
    _version(world, doc, fields | {"hausgeld_umlagefaehig_monthly": printed}, version=3)
    [plan] = world.query(property_plans, world.property_id)
    assert (plan.passable_hand, plan.passable_printed) == (None, Decimal("120.00"))
    # the API cites the whole page: the value's own line names it (D155 (g1), the review)
    page = (
        "Wirtschaftsplan 2027\r\nHausgeld gesamt monatlich: 250,00 EUR\r\n"
        "davon umlagefähige Kosten: 120,00 EUR\r\n"
        "davon nicht umlagefähig (Verwaltung): 90,00 EUR\r\ndavon Rücklage: 40,00 EUR"
    )
    _version(world, doc, fields | {"hausgeld_umlagefaehig_monthly": _cited("120.00", page)}, 4)
    [plan] = world.query(property_plans, world.property_id)
    assert (plan.extraction_version, plan.passable_printed) == (4, Decimal("120.00"))
    # the same page with the whole advance's line holding the value: refused
    advance_page = (
        page.replace("120,00", "210,00").replace(
            "davon umlagefähige Kosten", "Vorschuss auf Bewirtschaftung"
        )
        + "\r\nDie umlagefähigen Kosten entnehmen Sie der Abrechnung."
    )
    _version(
        world, doc, fields | {"hausgeld_umlagefaehig_monthly": _cited("210.00", advance_page)}, 5
    )
    [plan] = world.query(property_plans, world.property_id)
    assert (plan.extraction_version, plan.passable_printed) == (5, None)


def test_cost_lines_without_their_citation_give_nothing(world):
    """D155 (g3), the review: a list of cost lines counts only when the model cited it."""
    doc = _plan(world, PLAN)
    hand = {name: ev_hand(value) for name, value in PLAN.items()}
    lines = ["Betriebskosten | 150,00 | monat | umlagefaehig"]
    lines.append("Verwaltung | 60,00 | monat | nicht_umlagefaehig")
    _version(world, doc, hand | {"cost_lines": ev_hand(lines)})
    [plan] = world.query(property_plans, world.property_id)
    assert (plan.extraction_version, plan.cost_lines) == (2, [])


def test_only_a_saved_version_holds_a_typed_part(world):
    """A value without a citation in the model's own reading is never taken as typed by the
    household (D155 (g1)): the whole advance must not slip in that way."""
    doc = _plan(world, PLAN)
    fields = {name: ev_hand(value) for name, value in PLAN.items()}
    fields["hausgeld_umlagefaehig_monthly"] = ev_hand("210.00")

    def q(conn):
        call = conn.execute(
            insert(ai_call_table)
            .values(
                workspace_id=world.ws,
                job="extract",
                document_id=doc,
                model="fake",
                prompt_version="test",
                input_sha256=b"\x00" * 32,
                created_at=world.now,
            )
            .returning(ai_call_table.c.id)
        ).scalar_one()
        conn.execute(
            insert(extraction_table).values(
                workspace_id=world.ws,
                document_id=doc,
                version=2,
                source="ai",
                ai_call_id=call,
                kind="wirtschaftsplan",
                fields=fields,
                created_at=world.now,
            )
        )

    world.query(q)
    [plan] = world.query(property_plans, world.property_id)
    assert (plan.extraction_version, plan.passable_hand) == (2, None)


def ev_hand(value: str) -> dict:
    return {"value": value, "confidence": "high", "checks": ["validates"]}


def test_typing_the_passable_part_is_a_new_manual_version(world):
    doc = _plan(world, PLAN)
    body = HausgeldPassableBody(passable_monthly=Decimal("130.5"), shown_version=1)
    world.cmd(set_hausgeld_passable, doc, body)
    reading = world.query(current_extraction, doc)
    assert (reading.version, reading.source.value, reading.kind) == (
        2,
        "manual",
        ExtractionKind.WIRTSCHAFTSPLAN,
    )
    assert reading.fields.hausgeld_umlagefaehig_monthly.value == "130.50"
    assert reading.fields.hausgeld_total_monthly.value == "250.00"  # the rest as it was
    [plan] = world.query(property_plans, world.property_id)
    assert plan.passable_hand == Decimal("130.50")
    # the links stay: the plan is still the property's
    links = world.query(
        lambda conn: conn.execute(select(link_table).where(link_table.c.document_id == doc)).all()
    )
    assert len(links) == 1


def test_typing_is_refused_when_stale_above_the_advance_or_not_a_plan(world):
    doc = _plan(world, PLAN)
    with pytest.raises(RuleError) as stale:
        world.cmd(
            set_hausgeld_passable,
            doc,
            HausgeldPassableBody(passable_monthly=Decimal("10"), shown_version=2),
        )
    assert stale.value.code == EXTRACTION_STALE
    with pytest.raises(RuleError) as above:
        world.cmd(
            set_hausgeld_passable,
            doc,
            HausgeldPassableBody(passable_monthly=Decimal("210.01"), shown_version=1),
        )
    assert above.value.code == FLAT_RATE_PASSABLE_ABOVE_ADVANCE
    world.cmd(
        set_hausgeld_passable,
        doc,
        HausgeldPassableBody(passable_monthly=Decimal("210.00"), shown_version=1),
    )
    invoice = world.document("invoice", {"amount_total": "50.00"})
    with pytest.raises(RuleError) as other:
        world.cmd(
            set_hausgeld_passable,
            invoice,
            HausgeldPassableBody(passable_monthly=Decimal("1"), shown_version=1),
        )
    assert other.value.code == EXTRACTION_KIND_MISMATCH
