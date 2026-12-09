"""Tenant commands. Tenants hold personal data, so (D5):

- No personal data in events: tenant.updated names the changed fields, never their values.
- The IBAN is stored as mask + keyed HMAC; the plaintext is never stored, returned or logged.
  A tenant has a list of them (`tenant_iban`, phase 10 §7.41 (a), D575): a typed IBAN or one
  taken from a rent payment is added; one is removed by setting its removed_at (the row stays,
  with the event), never overwritten. The tenant row's own iban_masked/iban_hmac (before 0070)
  are no longer read and no longer written, except that erasure nulls them; a list change
  leaves them as they were, so an image rolled back still finds an IBAN there. A later
  migration drops them (D576).
- Erasure nulls the personal columns in place and sets erased_at; the PII-free events stay.
  It respects retention holds (end of the last tenancy + 4 years by default).
- Tenant events carry no History scope: a tenant may rent in several properties, or none.

Validation errors never repeat the submitted values, so personal data stays out of logs.
"""

from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import Connection, Row, delete, insert, select, update

from hausbuch.db.tables import tenancy as tenancy_table
from hausbuch.db.tables import tenant as tenant_table
from hausbuch.db.tables import tenant_iban as tenant_iban_table
from hausbuch.jobs import enqueue
from hausbuch.rules.retention import tenant_retention
from hausbuch.schemas.document import RetentionPolicy, RetentionResult, TenantRetentionInput
from hausbuch.schemas.enums import EntityType, RetentionClass, RetentionHold
from hausbuch.schemas.events import (
    Empty,
    ErasureBasis,
    EventType,
    TenantErased,
    TenantField,
    TenantUpdated,
)
from hausbuch.schemas.tenancy import Tenant, TenantCreate, TenantIban

from .context import CommandContext
from .erasure_scrub import scrub_for_erasure
from .errors import ConflictError, NotFoundError, RetentionHoldError
from .events import append_event
from .iban import ProtectedIban, protect_iban
from .lookup import require_row
from .owners import UNSET, Unset
from .parties import tenancies_ever_of

# Every column the Tenant read shape takes from the tenant row; the IBANs come from
# tenant_iban (D575), and an IBAN hash is for matching and never leaves.
_LEGACY_IBAN = ("iban_masked", "iban_hmac")
_READ_COLUMNS = [c for c in tenant_table.c if c.name not in _LEGACY_IBAN]
_CONTACT_FIELDS = ("full_name", "email", "phone")
DEFAULT_RETENTION_POLICY = RetentionPolicy()  # frozen, so one shared instance is safe


def create_tenant(ctx: CommandContext, data: TenantCreate, *, iban_key: bytes) -> Tenant:
    iban = None if data.iban is None else protect_iban(data.iban, iban_key)
    row = ctx.conn.execute(
        insert(tenant_table)
        .values(
            workspace_id=ctx.workspace_id,
            **data.model_dump(include=set(_CONTACT_FIELDS)),
            created_at=ctx.now,
            updated_at=ctx.now,
        )
        .returning(*_READ_COLUMNS)
    ).one()
    if iban is not None:
        _insert_iban(ctx, row.id, iban)
    created = _to_tenant(row, _ibans_of(ctx.conn, [row.id]).get(row.id, []))
    append_event(ctx, EventType.TENANT_CREATED, created.id, Empty())
    return created


def update_tenant(
    ctx: CommandContext,
    tenant_id: UUID,
    *,
    full_name: str | Unset = UNSET,
    email: str | None | Unset = UNSET,
    phone: str | None | Unset = UNSET,
    iban: str | ProtectedIban | None | Unset = UNSET,
    iban_key: bytes | None = None,
) -> Tenant:
    """Change only the fields passed (None clears email or phone). The event lists the changed
    field names only. No-op if nothing changes.

    `iban` (D575): the IBAN is added to the tenant's list (one already in force is no change);
    None removes every IBAN in force (each row keeps its removed_at). It may come already
    masked and hashed (a ProtectedIban, taken from a matched rent payment by
    services/tenant_iban.py; the API passes a string only)."""
    contact = {
        name: value
        for name, value in (("full_name", full_name), ("email", email), ("phone", phone))
        if value is not UNSET
    }
    _validate_contact(contact)
    new_iban = iban if isinstance(iban, ProtectedIban) else None
    if isinstance(iban, str):
        if iban_key is None:
            raise ValueError("iban_key is required to change a tenant's IBAN")
        new_iban = protect_iban(iban, iban_key)

    current = _lock_unerased(ctx, tenant_id)
    values = {name: value for name, value in contact.items() if getattr(current, name) != value}
    iban_changed = False
    if new_iban is not None:
        iban_changed = _add_iban(ctx, tenant_id, new_iban)
    elif iban is None:
        iban_changed = _remove_ibans(ctx, tenant_id, None)
    return _save(ctx, tenant_id, current, values, iban_changed=iban_changed)


def remove_tenant_iban(ctx: CommandContext, tenant_id: UUID, tenant_iban_id: UUID) -> Tenant:
    """DELETE /tenants/{id}/ibans/{iban_id} (D575): the IBAN leaves the list; its row keeps
    removed_at and the tenant.updated event records the change (never the value), so rent
    from it is no longer the tenant's by its IBAN. 404 for an IBAN not in force on this
    tenant."""
    current = _lock_unerased(ctx, tenant_id)
    if not _remove_ibans(ctx, tenant_id, tenant_iban_id):
        raise NotFoundError("tenant_iban", tenant_iban_id)
    return _save(ctx, tenant_id, current, {}, iban_changed=True)


def _lock_unerased(ctx: CommandContext, tenant_id: UUID) -> Row:
    """The tenant row, locked FOR UPDATE as erase_tenant locks it, so a change of the list
    and an erasure never interleave."""
    current = require_row(ctx.conn, tenant_table, EntityType.TENANT, tenant_id, for_update=True)
    if current.erased_at is not None:
        raise ConflictError(f"tenant {tenant_id} was erased")
    return current


def _save(
    ctx: CommandContext,
    tenant_id: UUID,
    current: Row,
    values: dict[str, str | None],
    *,
    iban_changed: bool,
) -> Tenant:
    """Write the contact changes, the one tenant.updated event, and the rematch an added IBAN
    needs. The row's own IBAN columns from before 0070 are left as they were (D576): an image
    rolled back after a list change still finds the tenant's IBAN there; only erasure nulls them."""
    changed = [TenantField(name) for name in _CONTACT_FIELDS if name in values]
    if iban_changed:
        changed.append(TenantField.IBAN)
    ibans = _ibans_of(ctx.conn, [tenant_id]).get(tenant_id, [])
    if not changed:
        return _to_tenant(current, ibans)
    row = ctx.conn.execute(
        update(tenant_table)
        .where(tenant_table.c.id == tenant_id)
        .values(**values, updated_at=ctx.now)
        .returning(*_READ_COLUMNS)
    ).one()
    append_event(ctx, EventType.TENANT_UPDATED, tenant_id, TenantUpdated(changed_fields=changed))
    if iban_changed and ibans:
        # Rent paid from an added IBAN before it was saved waits in the inbox; the rent
        # matcher can book it now (rematch_waiting, phase-2.md §8.1).
        enqueue.enqueue_rematch_waiting(
            ctx.conn,
            workspace_id=ctx.workspace_id,
            kind=enqueue.TRIGGER_TENANT,
            entity_id=tenant_id,
        )
    return _to_tenant(row, ibans)


def _insert_iban(ctx: CommandContext, tenant_id: UUID, iban: ProtectedIban) -> None:
    ctx.conn.execute(
        insert(tenant_iban_table).values(
            workspace_id=ctx.workspace_id,
            tenant_id=tenant_id,
            iban_masked=iban.masked,
            iban_hmac=iban.hmac,
            created_at=ctx.now,
        )
    )


def _add_iban(ctx: CommandContext, tenant_id: UUID, iban: ProtectedIban) -> bool:
    """Add `iban` unless it is in force on the tenant already; whether it was added."""
    ti = tenant_iban_table
    held = ctx.conn.execute(
        select(ti.c.id).where(
            ti.c.tenant_id == tenant_id, ti.c.iban_hmac == iban.hmac, ti.c.removed_at.is_(None)
        )
    ).first()
    if held is not None:
        return False
    _insert_iban(ctx, tenant_id, iban)
    return True


def _remove_ibans(ctx: CommandContext, tenant_id: UUID, tenant_iban_id: UUID | None) -> bool:
    """Set removed_at on the tenant's IBAN `tenant_iban_id` (on every one in force when None);
    whether any was in force."""
    ti = tenant_iban_table
    query = (
        update(ti)
        .where(ti.c.tenant_id == tenant_id, ti.c.removed_at.is_(None))
        .values(removed_at=ctx.now)
        .returning(ti.c.id)
    )
    if tenant_iban_id is not None:
        query = query.where(ti.c.id == tenant_iban_id)
    return bool(ctx.conn.execute(query).all())


def erase_tenant(
    ctx: CommandContext,
    tenant_id: UUID,
    *,
    on_request: bool = False,
    policy: RetentionPolicy = DEFAULT_RETENTION_POLICY,
) -> Tenant:
    """Null every personal column and set erased_at (GDPR erasure). Idempotent.

    Deletion respects retention holds (ARCHITECTURE.md, privacy):
    - Always refused while any of the tenant's tenancies runs: the data performs the lease,
      so there is no right to erasure yet. "The tenant's tenancies" are every tenancy they
      were ever a party of, including one they were later removed from (set_parties).
    - Otherwise refused until retain_until has passed (end of tenancy + 4 years by default),
      unless on_request: the tenant asked and the landlord chose to honour it. Keeping data
      for possible legal claims is allowed but not required, so that choice is the landlord's.
    - A tenant with no tenancy (an applicant, hold "unlinked") may always be erased.

    The tenant.erased event records the basis and the scrub counts, never any erased value.
    Documents linked to the tenant (e.g. the lease) keep their own retention and are not
    touched here; what the AI layer derived from them is scrubbed in the same transaction
    (erasure_scrub, phase-2.md D42 (3)). A refused erasure scrubs nothing.
    """
    current = require_row(ctx.conn, tenant_table, EntityType.TENANT, tenant_id, for_update=True)
    if current.erased_at is not None:
        return _to_tenant(current, [])
    # The FOR UPDATE above waits for any create_tenancy holding this tenant FOR KEY SHARE, so
    # a tenancy committed just before is seen here.
    # Every tenancy they were ever a party of, removed ones included (parties.py).
    tenancy_ids = tenancies_ever_of(ctx.conn, [tenant_id])
    end_dates = list(
        ctx.conn.execute(
            select(tenancy_table.c.end_date).where(tenancy_table.c.id.in_(tenancy_ids))
        ).scalars()
    )
    # "Running" is decided here, not by the retention hold: the retention rule treats a
    # recorded future end date as a known end (retention.yaml), but the tenant still lives in
    # the flat until then. The end date itself still runs (dates are inclusive).
    today = ctx.now.date()
    if any(end is None or end >= today for end in end_dates):
        raise RetentionHoldError(
            f"tenant {tenant_id} has a running tenancy; their data is retained",
            result=RetentionResult(
                retention_class=RetentionClass.TENANT_CONTACT, hold=RetentionHold.TENANCY_ACTIVE
            ),
        )
    result = tenant_retention(TenantRetentionInput(tenancy_end_dates=end_dates), policy)
    # The basis records what permitted the erasure: a request only when it was needed.
    if result.hold is RetentionHold.UNLINKED:
        basis = ErasureBasis.NO_TENANCY
    elif result.retain_until is not None and result.retain_until < today:
        basis = ErasureBasis.RETENTION_EXPIRED
    elif on_request:
        basis = ErasureBasis.DATA_SUBJECT_REQUEST
    else:
        raise RetentionHoldError(
            f"tenant {tenant_id}'s data is retained until {result.retain_until}", result=result
        )
    # Every IBAN hash the tenant has or had (the list's rows, removed ones included, and the
    # row's own column from before 0070), read under the tenant's lock before it is cleared.
    ti = tenant_iban_table
    hmacs = {
        bytes(h)
        for h in ctx.conn.execute(select(ti.c.iban_hmac).where(ti.c.tenant_id == tenant_id))
        .scalars()
        .all()
    }
    if current.iban_hmac is not None:
        hmacs.add(bytes(current.iban_hmac))
    scrubbed = scrub_for_erasure(ctx, tenant_id, sorted(tenancy_ids), sorted(hmacs))
    ctx.conn.execute(delete(ti).where(ti.c.tenant_id == tenant_id))
    row = ctx.conn.execute(
        update(tenant_table)
        .where(tenant_table.c.id == tenant_id)
        .values(
            full_name=None,
            email=None,
            phone=None,
            iban_masked=None,
            iban_hmac=None,
            erased_at=ctx.now,
            updated_at=ctx.now,
        )
        .returning(*_READ_COLUMNS)
    ).one()
    erased = TenantErased(
        basis=basis,
        proposals_scrubbed=scrubbed.proposals_scrubbed,
        ai_calls_scrubbed=scrubbed.ai_calls_scrubbed,
        rules_disabled=scrubbed.rules_disabled,
    )
    append_event(ctx, EventType.TENANT_ERASED, tenant_id, erased)
    return _to_tenant(row, [])


def require_unerased_tenants(conn: Connection, tenant_ids: list[UUID]) -> None:
    """The tenants exist and are not erased, locked FOR KEY SHARE until commit. A concurrent
    erase_tenant (FOR UPDATE on the tenant row) then either waits for this transaction and
    sees what it wrote (a tenancy's retention hold, an applied proposal naming the tenant),
    or locked first, and this read waits and sees erased_at: ConflictError."""
    found = {
        r.id: r
        for r in conn.execute(
            select(tenant_table.c.id, tenant_table.c.erased_at)
            .where(tenant_table.c.id.in_(tenant_ids))
            .with_for_update(read=True, key_share=True)
        )
    }
    for tenant_id in tenant_ids:
        if tenant_id not in found:
            raise NotFoundError(EntityType.TENANT, tenant_id)
        if found[tenant_id].erased_at is not None:
            raise ConflictError(f"tenant {tenant_id} was erased")


def get_tenant(conn: Connection, tenant_id: UUID) -> Tenant | None:
    row = conn.execute(select(*_READ_COLUMNS).where(tenant_table.c.id == tenant_id)).one_or_none()
    if row is None:
        return None
    return _to_tenant(row, _ibans_of(conn, [tenant_id]).get(tenant_id, []))


def list_tenants(conn: Connection) -> list[Tenant]:
    """Every tenant of the workspace, by name; erased ones (no name, erased_at set) last. Their
    IBANs in one more statement, never one per tenant."""
    rows = conn.execute(
        select(*_READ_COLUMNS).order_by(
            tenant_table.c.full_name.asc().nulls_last(),
            tenant_table.c.created_at,
            tenant_table.c.id,
        )
    ).all()
    ibans = _ibans_of(conn, None)
    return [_to_tenant(r, ibans.get(r.id, [])) for r in rows]


def _ibans_of(conn: Connection, tenant_ids: list[UUID] | None) -> dict[UUID, list[TenantIban]]:
    """The IBANs in force per tenant, oldest first (of `tenant_ids`, or of every tenant)."""
    ti = tenant_iban_table
    query = (
        select(ti.c.tenant_id, ti.c.id, ti.c.iban_masked, ti.c.created_at)
        .where(ti.c.removed_at.is_(None))
        .order_by(ti.c.tenant_id, ti.c.created_at, ti.c.id)
    )
    if tenant_ids is not None:
        query = query.where(ti.c.tenant_id.in_(tenant_ids))
    found: dict[UUID, list[TenantIban]] = {}
    for row in conn.execute(query):
        found.setdefault(row.tenant_id, []).append(
            TenantIban(id=row.id, iban_masked=row.iban_masked, created_at=row.created_at)
        )
    return found


def _validate_contact(contact: dict[str, str | None]) -> None:
    """Check the contact fields with TenantCreate's rules without echoing their values."""
    probe = {"full_name": "x"} | contact
    try:
        TenantCreate.model_validate(probe)
    except ValidationError as exc:
        fields = sorted({".".join(map(str, e["loc"])) for e in exc.errors()})
        raise ValueError(f"invalid tenant fields: {', '.join(fields)}") from None


def _to_tenant(row: Row, ibans: list[TenantIban]) -> Tenant:
    """The read shape: `iban_masked` is the IBAN added last (D575)."""
    values = {k: v for k, v in row._mapping.items() if k not in _LEGACY_IBAN}
    last = ibans[-1].iban_masked if ibans else None
    return Tenant.model_validate(values | {"ibans": ibans, "iban_masked": last})
