"""GET /properties/page (phase 10 §7.38): everything the Immobilien list's first view shows, in
one answer, so the page sends one request instead of one per flat, unit and area. Every part is
the answer of the read it replaces, computed by the same service function."""

from hausbuch.schemas.checklist import DocumentChecklist
from hausbuch.schemas.common import Schema
from hausbuch.schemas.loan import Loan
from hausbuch.schemas.property import (
    Owner,
    Property,
    PropertyCardFigures,
    PropertyOwnership,
    Unit,
)
from hausbuch.schemas.tax import PurchaseSummary
from hausbuch.schemas.tenancy import Tenancy, Tenant


class PropertyPageFlat(Schema):
    """One flat: GET /properties/{id}/units, /loans, /card, /ownership (None where that read
    answers 404: no shares set yet), /purchase-summary and /checklist (the default year); the
    tenancies are every unit's GET /units/{id}/tenancies, in the units' order."""

    property: Property
    units: list[Unit]
    loans: list[Loan]
    tenancies: list[Tenancy]
    card: PropertyCardFigures
    ownership: PropertyOwnership | None
    purchase: PurchaseSummary
    checklist: DocumentChecklist


class PropertyPage(Schema):
    """The flats in GET /properties's order, with GET /owners and GET /tenants."""

    flats: list[PropertyPageFlat]
    owners: list[Owner]
    tenants: list[Tenant]
