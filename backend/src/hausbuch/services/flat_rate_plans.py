"""The Wirtschaftspläne the Nebenkostenpauschale check reads, and the household's one missing
figure (docs/phases/phase-4.md D155 (g), amended 5 Dec 2026).

`property_plans` reads every Wirtschaftsplan of a property as rules/performance/flat_rate.py
takes it: the document's current reading of kind wirtschaftsplan, linked to the property as
the matcher reads it (directly, or through a unit or loan). The passable part itself is the
rule's (rules/performance/wirtschaftsplan.py); this module only says which stored value is a
typed one, which the plan's printed one, and hands over the cost lines as read.

`set_hausgeld_passable` (PUT /documents/{id}/hausgeld-passable, the to-do „Umlagefähigen
Anteil … eintragen“) writes the typed value into a new `manual` version of the plan's reading
(D37's way of correcting a reading by hand, through services.documents.type_document), so the
history stays append-only and no migration is needed. A later reading of the document
(„Neu auslesen“) is a newer version and replaces it.
"""

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, func, select

from hausbuch.db.tables import document_extraction as extraction_table
from hausbuch.rules.errors import FLAT_RATE_PASSABLE_ABOVE_ADVANCE, RuleError
from hausbuch.rules.performance.wirtschaftsplan import printed_passable, typed_passable
from hausbuch.rules.tax.rounding import cents
from hausbuch.schemas.ai import ExtractedValue
from hausbuch.schemas.document import Document
from hausbuch.schemas.enums import EntityType, ExtractionKind, ExtractionSource
from hausbuch.schemas.extraction import WirtschaftsplanExtraction
from hausbuch.schemas.performance import HausgeldPassableBody, WirtschaftsplanFact
from hausbuch.services.documents import (
    EXTRACTION_KIND_MISMATCH,
    EXTRACTION_STALE,
    current_extraction,
    get_document,
    type_document,
)
from hausbuch.services.errors import NotFoundError
from hausbuch.services.matching import evidence_of_many

ZERO = Decimal("0.00")


def _money(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return cents(amount) if amount.is_finite() and amount >= 0 else None


def _date(value: Any) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _valid_from(fields: WirtschaftsplanExtraction) -> date | None:
    """The reading's valid_from, else 1 January of its Wirtschaftsjahr (as the matcher)."""
    found = _date(fields.valid_from.value)
    year = fields.tax_year.value
    if found is None and isinstance(year, int):
        found = date(year, 1, 1)
    return found


def _lines(value: ExtractedValue) -> list[str]:
    """The cost lines as read, only with their citation (D155 (g3)): a list the model gave
    without one, or one a person stored, gives nothing."""
    if "cited" not in value.checks:
        return []
    items = value.value
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, str)]


def property_plans(conn: Connection, property_id: UUID) -> list[WirtschaftsplanFact]:
    """Every Wirtschaftsplan of the property as the flat-rate check reads it, by document id.
    A plan without a start (no valid_from, no Wirtschaftsjahr) is left out."""
    x = extraction_table.c
    newest = (
        select(x.document_id, func.max(x.version).label("version"))
        .group_by(x.document_id)
        .subquery()
    )
    ids = list(
        conn.execute(
            select(x.document_id)
            .join(
                newest,
                (newest.c.document_id == x.document_id) & (newest.c.version == x.version),
            )
            .where(x.kind == ExtractionKind.WIRTSCHAFTSPLAN.value)
            .order_by(x.document_id)
        ).scalars()
    )
    plans = []
    for doc_id, evidence in evidence_of_many(conn, ids).items():
        reading = evidence.extraction
        if evidence.property_id != property_id:
            continue
        if reading.kind is not ExtractionKind.WIRTSCHAFTSPLAN:
            continue
        fields = reading.fields
        assert isinstance(fields, WirtschaftsplanExtraction)
        plan = plan_fact(
            fields,
            document_id=doc_id,
            title=evidence.row.title,
            document_date=evidence.row.document_date,
            extraction_version=reading.version,
            source=reading.source,
        )
        if plan is not None:
            plans.append(plan)
    return sorted(plans, key=lambda p: str(p.document_id))


def plan_fact(
    fields: WirtschaftsplanExtraction,
    *,
    document_id: UUID,
    title: str | None,
    document_date: date | None,
    extraction_version: int,
    source: ExtractionSource,
) -> WirtschaftsplanFact | None:
    """One reading of a Wirtschaftsplan as the flat-rate check reads it (D155 (g1), (g3));
    None without a start (no valid_from, no Wirtschaftsjahr). Also what the evals check a
    real reading with (tests/evals: expected_passable_unknown)."""
    valid_from = _valid_from(fields)
    if valid_from is None:
        return None
    passable = fields.hausgeld_umlagefaehig_monthly
    return WirtschaftsplanFact(
        document_id=document_id,
        title=title,
        document_date=document_date,
        extraction_version=extraction_version,
        valid_from=valid_from,
        total_monthly=_money(fields.hausgeld_total_monthly.value),
        ruecklage_monthly=_money(fields.hausgeld_ruecklage_monthly.value),
        # only a version the household saved can hold a typed value (D155 (g1))
        passable_hand=typed_passable(passable) if source is ExtractionSource.MANUAL else None,
        passable_printed=printed_passable(passable),
        cost_lines=_lines(fields.cost_lines),
    )


def set_hausgeld_passable(ctx, document_id: UUID, body: HausgeldPassableBody) -> Document:
    """PUT /documents/{id}/hausgeld-passable (D155 (g4)): the passable monthly part of a
    Wirtschaftsplan's Hausgeld, typed by the household, as a new manual version of the plan's
    reading (only `hausgeld_umlagefaehig_monthly` changes). 404 for an unknown document; 422
    document.extraction_kind_mismatch when its current reading is not a Wirtschaftsplan (or it
    is not typed), document.extraction_stale when `shown_version` is no longer current, and
    flat_rate.passable_above_advance for a value above the advance (total − Rücklage) when
    the reading states the total."""
    document = get_document(ctx.conn, document_id)
    if document is None:
        raise NotFoundError(EntityType.DOCUMENT, document_id)
    latest = current_extraction(ctx.conn, document_id)
    if (
        latest is None
        or latest.kind is not ExtractionKind.WIRTSCHAFTSPLAN
        or document.typing is None
    ):
        raise RuleError(EXTRACTION_KIND_MISMATCH, "the document's reading is not a Wirtschaftsplan")
    if body.shown_version != latest.version:
        raise RuleError(
            EXTRACTION_STALE,
            f"the plan was shown from extraction version {body.shown_version}, "
            f"the current one is {latest.version}",
        )
    fields = latest.fields
    assert isinstance(fields, WirtschaftsplanExtraction)
    total = _money(fields.hausgeld_total_monthly.value)
    ruecklage = _money(fields.hausgeld_ruecklage_monthly.value) or ZERO
    amount = cents(body.passable_monthly)
    if total is not None and amount > total - ruecklage:
        raise RuleError(
            FLAT_RATE_PASSABLE_ABOVE_ADVANCE,
            f"the passable part {amount} is above the advance {total - ruecklage}",
        )
    typed = ExtractedValue(value=str(amount), checks=["validates"], confidence="high")
    reading = fields.model_copy(update={"hausgeld_umlagefaehig_monthly": typed})
    return type_document(
        ctx, document_id, document.typing, reading, shown_version=body.shown_version
    )
