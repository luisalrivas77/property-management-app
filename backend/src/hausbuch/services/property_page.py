"""The Immobilien list's first view in one read (phase 10 §7.38): per flat what GET
/properties/{id}/units, /loans, /card, /ownership, /purchase-summary, /checklist and every
unit's /tenancies answer, plus GET /owners and /tenants. Each part comes from the service
function its own route calls, so every figure is that route's; the tenancies of all of a flat's
units are read at once (two statements), never one read per unit or tenancy.
"""

from datetime import date

from sqlalchemy import Connection

from hausbuch.schemas.property_page import PropertyPage, PropertyPageFlat

from .checklist import document_checklist
from .loans import list_loans
from .owners import list_owners
from .properties import get_ownership, list_properties
from .property_card import property_card, tax_inputs
from .tax import purchase_summary
from .tenancies import list_tenancies_of_units
from .tenants import list_tenants
from .units import list_units


def property_page(conn: Connection, *, today: date) -> PropertyPage:
    flats = []
    household = None  # §7.43 (b): the tax inputs once for every flat, read with the first
    for prop in list_properties(conn):
        if household is None:
            household = tax_inputs(conn)
        units = list_units(conn, prop.id)
        by_unit = list_tenancies_of_units(conn, [u.id for u in units])
        flats.append(
            PropertyPageFlat(
                property=prop,
                units=units,
                loans=list_loans(conn, prop.id),
                tenancies=[t for u in units for t in by_unit[u.id]],
                card=property_card(conn, prop.id, today=today, household=household),
                ownership=get_ownership(conn, prop.id),
                purchase=purchase_summary(conn, prop.id, today=today),
                checklist=document_checklist(conn, prop.id, tax_year=None, today=today),
            )
        )
    return PropertyPage(flats=flats, owners=list_owners(conn), tenants=list_tenants(conn))
