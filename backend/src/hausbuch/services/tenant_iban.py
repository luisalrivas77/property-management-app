"""A tenant's IBAN taken from a matched rent payment (phase 10 §7.38 (e), D536–D538; mockup 35d
frames 19, 32).

The proposal: for a tenant who has no IBAN yet, the latest incoming bank line booked as their
rent (a confirmed allocation of rent_cold or operating_costs_prepayment on a tenancy they are a
party of, the line not excluded as a duplicate) whose counterparty IBAN (its own or the one
carried to it, services/carried_iban.py) no party of that tenancy has. „Übernehmen“ stores that
line's IBAN on the tenant through the tenant update command (the same TENANT_UPDATED event,
mask and HMAC copied from the line, never the full IBAN, which the app does not keep) and only
while the proposal the screen showed is still the proposal (409 tenant.iban_proposal_stale
otherwise). Once a party has
the IBAN, no party of the tenancy is proposed it again (D538), so a second payment from it
proposes nothing.
"""

from uuid import UUID

from sqlalchemy import Connection, Row, exists, select

from hausbuch.db.tables import allocation as allocation_table
from hausbuch.db.tables import tenancy_tenant as party_table
from hausbuch.db.tables import tenant as tenant_table
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.enums import EntityType
from hausbuch.schemas.tenancy import Tenant, TenantIbanProposal

from . import carried_iban
from .context import CommandContext
from .errors import IbanProposalStaleError
from .iban import ProtectedIban
from .lookup import require_row
from .tenants import update_tenant

RENT_CATEGORIES = (AllocationCategory.RENT_COLD, AllocationCategory.OPERATING_COSTS_PREPAYMENT)


def _proposal(conn: Connection, tenant_id: UUID) -> Row | None:
    """The proposed line (id, booking_date, amount, masked, hmac), or None."""
    t = transaction_table
    a = allocation_table
    hmac = carried_iban.iban_hmac(t)
    masked = carried_iban.iban_masked(t)
    # D536: no party of the line's tenancy has that IBAN yet.
    party = party_table.alias("party")
    known = exists().where(
        party.c.tenancy_id == a.c.tenancy_id,
        tenant_table.c.id == party.c.tenant_id,
        tenant_table.c.iban_hmac == hmac,
    )
    row = conn.execute(
        select(
            t.c.id,
            t.c.booking_date,
            t.c.amount,
            a.c.tenancy_id,
            masked.label("masked"),
            hmac.label("hmac"),
        )
        .select_from(
            a.join(t, a.c.transaction_id == t.c.id).join(
                party_table, party_table.c.tenancy_id == a.c.tenancy_id
            )
        )
        .where(
            party_table.c.tenant_id == tenant_id,
            a.c.status == "confirmed",
            a.c.category.in_([c.value for c in RENT_CATEGORIES]),
            t.c.amount > 0,
            t.c.excluded_as_duplicate_of.is_(None),
            hmac.is_not(None),
            ~known,
        )
        .order_by(t.c.booking_date.desc(), t.c.id.desc())
        .limit(1)
    ).first()
    return None if row is None or row.masked is None else row


def _tenant_without_iban(conn: Connection, tenant_id: UUID, *, for_update: bool = False) -> bool:
    current = require_row(conn, tenant_table, EntityType.TENANT, tenant_id, for_update=for_update)
    return current.erased_at is None and current.iban_hmac is None


def tenant_iban_proposal(conn: Connection, tenant_id: UUID) -> TenantIbanProposal | None:
    """GET /tenants/{id}/iban-proposal: the line to take the IBAN from, or None."""
    if not _tenant_without_iban(conn, tenant_id):
        return None
    found = _proposal(conn, tenant_id)
    if found is None:
        return None
    return TenantIbanProposal(
        transaction_id=found.id,
        booking_date=found.booking_date,
        amount=found.amount,
        iban_masked=found.masked,
        tenancy_id=found.tenancy_id,
    )


def take_iban_from_payment(ctx: CommandContext, tenant_id: UUID, transaction_id: UUID) -> Tenant:
    """POST /tenants/{id}/iban-from-payment: store the proposed line's IBAN on the tenant, under
    the tenant's row lock, through update_tenant (its event, its rematch of waiting rent)."""
    without = _tenant_without_iban(ctx.conn, tenant_id, for_update=True)
    found = _proposal(ctx.conn, tenant_id) if without else None
    if found is None or found.id != transaction_id:
        raise IbanProposalStaleError()
    protected = ProtectedIban(masked=found.masked, hmac=found.hmac)
    return update_tenant(ctx, tenant_id, iban=protected)
