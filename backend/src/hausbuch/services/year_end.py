"""GET /tax/year-end (docs/phases/phase-3.md D329): the December checklist's facts, read from
the stored data and handed to rules/tax/year_end.py, which decides what is listed. Outside
December nothing is read at all (the crypto ledger is the heavy part).

- The invoices: every document typed `invoice` with its current reading (an AI reading's or a
  hand-typed amount_total, sender or counterparty, document date, due date), the one property
  its links name (directly, through a unit or a loan, as services.matching.evidence_of_many
  finds a bill's property), and its signals in a fixed number of queries (a linked payment
  proof is read as a fact but ends nothing, D329 amended).
- The payments: the live allocations of a bill's amount on its property that carry no invoice
  (D329 (1) amended 5 Dec 2026), which the rule may match to a bill by amount and date.
- The lots: the open lots of services.holdings.crypto_holdings, the Krypto tab's own (phase 7
  D188), with their coin as the tab merges it (`coin_id`) and today's value per lot.
"""

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, and_, exists, func, or_, select

from hausbuch.db.tables import allocation as allocation_table
from hausbuch.db.tables import document as document_table
from hausbuch.db.tables import document_extraction as extraction_table
from hausbuch.db.tables import document_link as link_table
from hausbuch.db.tables import loan as loan_table
from hausbuch.db.tables import property_acquisition_cost as acquisition_cost_table
from hausbuch.db.tables import tax_input as tax_input_table
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.db.tables import unit as unit_table
from hausbuch.rules.tax import year_end as rule
from hausbuch.schemas.chain import LotSource
from hausbuch.schemas.document import DocumentExtraction
from hausbuch.schemas.enums import AllocationStatus, DocumentSubtype, DocumentType
from hausbuch.schemas.tax import TaxInputKind
from hausbuch.schemas.year_end import (
    YearEndBillFacts,
    YearEndChecklist,
    YearEndLotFacts,
    YearEndPaymentFacts,
)

from . import holdings

_CENT = Decimal("0.01")


def year_end_checklist(conn: Connection, today: date) -> YearEndChecklist:
    if not rule.shown(today):
        return rule.checklist(today, [], [])
    bills = bill_facts(conn)
    return rule.checklist(today, bills, lot_facts(conn, today), payment_facts(conn, bills))


# --- The invoices ---------------------------------------------------------------------------


def _field(extraction: DocumentExtraction | None, name: str) -> Any:
    """A reading's value: an AI field's `.value`, a hand-typed field as it is."""
    if extraction is None:
        return None
    item = getattr(extraction.fields, name, None)
    return getattr(item, "value", item)


def _money(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        # Signed as read: a credit note (below zero) is no bill to pay; the rule wants > 0.
        return Decimal(str(value)).quantize(_CENT)
    except InvalidOperation:
        return None


def _day(value: Any) -> date | None:
    if value is None or isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _text(value: Any) -> str | None:
    if value is None:
        return None
    return str(value).strip() or None


def _newest_extractions(conn: Connection, ids: list[UUID]) -> dict[UUID, DocumentExtraction]:
    x = extraction_table.c
    newest = (
        select(x.document_id, func.max(x.version).label("version"))
        .where(x.document_id.in_(ids))
        .group_by(x.document_id)
        .subquery()
    )
    rows = conn.execute(
        select(extraction_table).join(
            newest, and_(newest.c.document_id == x.document_id, newest.c.version == x.version)
        )
    )
    return {row.document_id: DocumentExtraction.model_validate(dict(row._mapping)) for row in rows}


def _properties(conn: Connection, ids: list[UUID]) -> dict[UUID, set[UUID]]:
    """Per document the properties its links name, directly or through a unit or a loan."""
    found: dict[UUID, set[UUID]] = {doc: set() for doc in ids}
    links = conn.execute(
        select(
            link_table.c.document_id,
            link_table.c.property_id,
            unit_table.c.property_id.label("unit_property"),
            loan_table.c.property_id.label("loan_property"),
        )
        .select_from(link_table)
        .outerjoin(unit_table, unit_table.c.id == link_table.c.unit_id)
        .outerjoin(loan_table, loan_table.c.id == link_table.c.loan_id)
        .where(link_table.c.document_id.in_(ids))
    )
    for link in links:
        for prop in (link.property_id, link.unit_property, link.loan_property):
            if prop is not None:
                found[link.document_id].add(prop)
    return found


def _paid_by_line(conn: Connection, ids: list[UUID]) -> set[UUID]:
    """Bills a live allocation of a bank line carries (any status but superseded, so a
    payment proposed in Zu prüfen counts), on a line that is no duplicate."""
    a, t = allocation_table.c, transaction_table.c
    query = (
        select(a.document_id)
        .join(transaction_table, t.id == a.transaction_id)
        .where(
            a.document_id.in_(ids),
            a.status != AllocationStatus.SUPERSEDED.value,
            t.excluded_as_duplicate_of.is_(None),
        )
    )
    return set(conn.execute(query).scalars())


def payment_facts(conn: Connection, bills: list[YearEndBillFacts]) -> list[YearEndPaymentFacts]:
    """The live allocations that may have paid a bill without carrying it (D329 (1) amended
    5 Dec 2026): a payment out of a bill's amount, on a line that is no duplicate, booked in the
    bill's window; the rule matches them. The property is the allocation's own, else its unit's;
    `carries_invoice` when its document is an invoice."""
    wanted = [b for b in bills if b.issued_on is not None and b.amount is not None]
    if not wanted:
        return []
    first = min(b.issued_on for b in wanted if b.issued_on) - rule.PAYMENT_AFTER
    last = max(b.issued_on for b in wanted if b.issued_on) + rule.PAYMENT_BEFORE
    amounts = {-b.amount for b in wanted if b.amount is not None and b.amount > 0}
    a, t = allocation_table.c, transaction_table.c
    doc = document_table.c
    rows = conn.execute(
        select(
            a.id,
            func.coalesce(a.property_id, unit_table.c.property_id).label("property_id"),
            a.amount,
            t.booking_date,
            exists()
            .where(doc.id == a.document_id, doc.type == DocumentType.INVOICE.value)
            .label("carries_invoice"),
        )
        .select_from(allocation_table)
        .join(transaction_table, t.id == a.transaction_id)
        .outerjoin(unit_table, unit_table.c.id == a.unit_id)
        .where(
            a.status != AllocationStatus.SUPERSEDED.value,
            t.excluded_as_duplicate_of.is_(None),
            a.amount.in_(amounts),
            t.booking_date >= first,
            t.booking_date <= last,
            or_(a.property_id.is_not(None), unit_table.c.property_id.is_not(None)),
        )
    )
    return [
        YearEndPaymentFacts(
            payment_id=row.id,
            property_id=row.property_id,
            amount=row.amount,
            booked_on=row.booking_date,
            carries_invoice=row.carries_invoice,
        )
        for row in rows
    ]


def _proof_linked(conn: Connection, ids: list[UUID]) -> set[UUID]:
    """Bills a payment proof is linked to (D143): a fact only, the rule ends nothing on it."""
    query = select(link_table.c.target_document_id).where(link_table.c.target_document_id.in_(ids))
    return set(conn.execute(query).scalars())


def _recorded_cost(conn: Connection, ids: list[UUID]) -> set[UUID]:
    """Bills a Nebenkosten row or a private_cost input in force carries."""
    c, ti = acquisition_cost_table.c, tax_input_table.c
    rows = set(conn.execute(select(c.document_id).where(c.document_id.in_(ids))).scalars())
    later = tax_input_table.alias("later")
    private = conn.execute(
        select(ti.document_id).where(
            ti.kind == TaxInputKind.PRIVATE_COST.value,
            ti.document_id.in_(ids),
            ti.withdrawn.is_(False),
            ~exists().where(later.c.supersedes_id == ti.id),
        )
    ).scalars()
    return rows | set(private)


def bill_facts(conn: Connection) -> list[YearEndBillFacts]:
    d = document_table.c
    docs = conn.execute(
        select(d.id, d.subtype, d.title, d.document_date)
        .where(d.type == DocumentType.INVOICE.value)
        .order_by(d.id)
    ).all()
    ids = [doc.id for doc in docs]
    if not ids:
        return []
    readings = _newest_extractions(conn, ids)
    properties = _properties(conn, ids)
    by_line = _paid_by_line(conn, ids)
    proofs = _proof_linked(conn, ids)
    recorded = _recorded_cost(conn, ids)
    facts = []
    for doc in docs:
        x = readings.get(doc.id)
        props = properties[doc.id]
        issued = doc.document_date or _day(_field(x, "document_date")) or _day(_field(x, "due_on"))
        facts.append(
            YearEndBillFacts(
                document_id=doc.id,
                property_id=next(iter(props)) if len(props) == 1 else None,
                title=_text(doc.title),
                issuer=_text(_field(x, "sender")) or _text(_field(x, "counterparty")),
                issued_on=issued,
                amount=_money(_field(x, "amount_total")),
                subtype=DocumentSubtype(doc.subtype) if doc.subtype else None,
                paid_by_line=doc.id in by_line,
                proof_linked=doc.id in proofs,
                recorded_cost=doc.id in recorded,
            )
        )
    return facts


# --- The lots -------------------------------------------------------------------------------


def lot_facts(conn: Connection, today: date) -> list[YearEndLotFacts]:
    tab = holdings.crypto_holdings(conn, today, today=today)
    facts = []
    for coin in tab.coins:
        for lot in coin.lots:
            facts.append(
                YearEndLotFacts(
                    lot_id=lot.id,
                    coin_id=coin.coin_id or coin.asset_id,
                    symbol=coin.symbol,
                    name=coin.name,
                    account_id=coin.account_id,
                    units_open=lot.units_open,
                    value_eur=lot.value_eur,
                    acquired_on=lot.acquired_on,
                    tax_free_from=lot.tax_free_from,
                    known_source=lot.source is not LotSource.UNKNOWN,
                )
            )
    return facts
