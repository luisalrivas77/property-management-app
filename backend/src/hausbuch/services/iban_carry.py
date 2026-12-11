"""The IBAN a skipped line states, carried to its twin (phase 6 §19 (b″), D436, D438, D439).

DKB's PDF prints no counterparty IBAN. A CSV or sync line of the same day and amount as a stored
PDF line is skipped as the same booking (D433); its IBAN goes to the PDF line through a
`carried_counterparty` row (migration 0068), which services/carried_iban.py reads for every
matcher. The pairing is rules.statements.carry_counterparty's; this module writes it, queues the
existing deterministic re-match for the waiting lines that got an IBAN, and re-derives the carry
once for imports stored before it existed (`hausbuch carry-ibans`).
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import exists, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import account_extra_iban as extra_iban_table
from hausbuch.db.tables import allocation as allocation_table
from hausbuch.db.tables import carried_counterparty as carry_table
from hausbuch.db.tables import matching_rule as rule_table
from hausbuch.db.tables import statement_import as import_table
from hausbuch.db.tables import tenant_iban as tenant_iban_table
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.jobs import enqueue
from hausbuch.rules import statements as rules
from hausbuch.schemas.bank import ParsedStatement, StatementFormat, StatementLine
from hausbuch.schemas.enums import AccountPurpose, AllocationStatus
from hausbuch.storage import BlobStore

from .bank import parse_statement
from .context import CommandContext
from .documents import document_media_type, read_original
from .iban import ProtectedIban
from .statements import Overlap, _line_hashes, _protect, overlap_with_other_format

_BIC = re.compile(r"^[A-Z]{6}[A-Z0-9]{2}([A-Z0-9]{3})?$")
_BIC_KEYS = ("counterparty_bic", "BIC (SWIFT-Code)", "BIC")  # camt's raw, the CSV-camt column
_NAME_MAX = 500


@dataclass(frozen=True)
class CarryOutcome:
    """The stored lines that got an IBAN now, and the skipped lines stating one that carried
    nothing (twins the references cannot pair, or a line carrying another IBAN already)."""

    carried: list[UUID]
    not_carried: int


def _bic(line: StatementLine) -> str | None:
    for key in _BIC_KEYS:
        value = line.raw.get(key)
        if isinstance(value, str):
            compact = "".join(value.split()).upper()
            if _BIC.match(compact):
                return compact
    return None


def _name(line: StatementLine) -> str | None:
    name = " ".join((line.counterparty_name or "").split())
    return name[:_NAME_MAX] or None


def carry_skipped(
    ctx: CommandContext,
    import_id: UUID,
    statement: ParsedStatement,
    ibans: Sequence[ProtectedIban | None],
    overlap: Overlap,
    *,
    write: bool = True,
    carried_now: dict[UUID, str] | None = None,
) -> CarryOutcome:
    """D436: the IBANs of the file's lines D433 skipped (overlap.covered), carried to the
    stored lines that cover them, where the pairing is certain (rules.carry_counterparty: one
    line each, or twins of one IBAN, or twins one-to-one by their references, D436 amended);
    one read of the carries already on those lines, one INSERT. A line keeps its first carried IBAN
    (ON CONFLICT DO NOTHING on the line; a different one lost to a concurrent import counts as
    not carried). `write=False` decides without writing (the backfill's dry run);
    `carried_now` collects the pairs decided, so a later file of the same run sees them."""
    if not any(ibans[index] is not None for index in overlap.covered):
        return CarryOutcome(carried=[], not_carried=0)  # a PDF over CSV lines: none states one
    targets = {line.id: line for line in overlap.stored}
    c = carry_table.c
    before = {
        row.transaction_id: bytes(row.iban_hmac).hex()
        for row in ctx.conn.execute(
            select(c.transaction_id, c.iban_hmac).where(c.transaction_id.in_(list(targets)))
        )
    }
    if carried_now:
        before.update({k: v for k, v in carried_now.items() if k in targets})
    plan = rules.carry_counterparty(
        [
            rules.CarryLine(
                booking_date=line.booking_date,
                amount=line.amount,
                iban=None if iban is None else iban.hmac.hex(),
                purpose=line.purpose,
                end_to_end_ref=line.end_to_end_ref,
                mandate_ref=line.mandate_ref,
            )
            for line, iban in zip(statement.lines, ibans, strict=True)
        ],
        overlap.stored,
        overlap.covered,
        new_format=statement.format,
        held=overlap.held,
        carried=before,
    )
    rows = []
    for index, target_id in sorted(plan.pairs.items()):
        line, iban = statement.lines[index], ibans[index]
        assert iban is not None  # the rule pairs only a line stating an IBAN
        rows.append(
            {
                "workspace_id": ctx.workspace_id,
                "transaction_id": target_id,
                "source_import_id": import_id,
                "iban_hmac": iban.hmac,
                "iban_masked": iban.masked,
                "bic": _bic(line),
                "counterparty_name": (
                    _name(line) if targets[target_id].counterparty_name is None else None
                ),
                # D452: always, so is_shared_iban compares the file's own spellings.
                "stated_name": _name(line),
                "created_at": ctx.now,
            }
        )
    if carried_now is not None:
        carried_now.update({row["transaction_id"]: row["iban_hmac"].hex() for row in rows})
    if not rows:
        return CarryOutcome(carried=[], not_carried=len(plan.not_carried))
    if not write:
        return CarryOutcome(
            carried=[row["transaction_id"] for row in rows], not_carried=len(plan.not_carried)
        )
    written = list(
        ctx.conn.execute(
            pg_insert(carry_table)
            .values(rows)
            .on_conflict_do_nothing(index_elements=["workspace_id", "transaction_id"])
            .returning(c.transaction_id)
        ).scalars()
    )
    return CarryOutcome(
        carried=written, not_carried=len(plan.not_carried) + len(rows) - len(written)
    )


def waiting_among(ctx: CommandContext, transaction_ids: Sequence[UUID]) -> list[UUID]:
    """The lines among these with no confirmed allocation row (none, or only proposed ones):
    the lines rematch_waiting would re-check (services.matching.waiting_lines' test)."""
    if not transaction_ids:
        return []
    t, a = transaction_table.c, allocation_table.c
    confirmed = exists().where(
        a.transaction_id == t.id, a.status == AllocationStatus.CONFIRMED.value
    )
    return list(
        ctx.conn.execute(
            select(t.id).where(t.id.in_(list(transaction_ids)), ~confirmed).order_by(t.id)
        ).scalars()
    )


def rematch_carried(
    ctx: CommandContext,
    account_id: UUID,
    carried: Sequence[UUID],
    *,
    queue: bool = True,
    carried_hexes: Sequence[str] = (),
) -> int:
    """D438: after lines got a carried IBAN, the existing deterministic re-match
    (`rematch_waiting`, never the model, never a confirmed row) when one of them waits. A
    private account queues `private_lines` (every waiting line of the account, the IBAN history
    D49 included); a rental account one trigger per enabled learned rule, tenant and own
    account holding a carried IBAN (Q-O282). Returns the number of lines the queued jobs will
    look at (services.matching.waiting_lines, as `hausbuch rematch-waiting` counts them), which
    for a private account is more than the carried lines. `queue=False` counts only (the
    backfill's dry run)."""
    from .matching import waiting_lines  # matching reads through carried_iban only

    waiting = waiting_among(ctx, carried)
    if not waiting:
        return 0
    conn = ctx.conn
    purpose = conn.execute(
        select(account_table.c.purpose).where(account_table.c.id == account_id)
    ).scalar_one()
    triggers: list[tuple[str, UUID]] = []
    if purpose == AccountPurpose.PRIVATE.value:
        triggers.append((enqueue.TRIGGER_PRIVATE_LINES, account_id))
    else:
        hmacs = list(
            conn.execute(
                select(carry_table.c.iban_hmac)
                .distinct()
                .where(carry_table.c.transaction_id.in_(waiting))
            ).scalars()
        )
        if not queue:  # the dry run wrote no carry: the would-be IBANs are not stored
            hmacs += [bytes.fromhex(h) for h in carried_hexes]
        hexes = [bytes(h).hex() for h in hmacs]
        r = rule_table.c
        triggers += [
            (enqueue.TRIGGER_RULE, rule_id)
            for rule_id in conn.execute(
                select(r.id)
                .where(r.enabled.is_(True), r.matcher["counterparty_iban_hmac"].astext.in_(hexes))
                .order_by(r.id)
            ).scalars()
        ]
        triggers += [
            (enqueue.TRIGGER_TENANT, tenant_id)
            for tenant_id in conn.execute(
                # D575: any IBAN in force of the tenant's list.
                select(tenant_iban_table.c.tenant_id)
                .where(
                    tenant_iban_table.c.iban_hmac.in_(hmacs),
                    tenant_iban_table.c.removed_at.is_(None),
                )
                .distinct()
                .order_by(tenant_iban_table.c.tenant_id)
            ).scalars()
        ]
        acc, x = account_table.c, extra_iban_table.c
        # §7.47 2 (D635): a depot holding the carried IBAN as its extra (clearing) IBAN too
        extra = select(x.account_id).where(x.iban_hmac.in_(hmacs), x.removed_at.is_(None))
        triggers += [
            (enqueue.TRIGGER_ACCOUNT, own_id)
            for own_id in conn.execute(
                select(acc.id)
                .where(
                    acc.id != account_id,
                    or_(
                        acc.iban_hmac.in_(hmacs),
                        acc.payment_iban_hmac.in_(hmacs),
                        acc.id.in_(extra),
                    ),
                )
                .order_by(acc.id)
            ).scalars()
        ]
    looked_at: set[UUID] = set()
    if triggers and not queue:
        # The dry run stored no carry, so a rental trigger's waiting_lines cannot find the
        # carried lines by their IBAN yet: they are counted here (an estimate on rental).
        looked_at.update(waiting)
    for kind, entity_id in triggers:
        looked_at.update(waiting_lines(conn, kind, entity_id))
        if queue:
            enqueue.enqueue_rematch_waiting(
                conn, workspace_id=ctx.workspace_id, kind=kind, entity_id=entity_id
            )
    return len(looked_at)


# --- `hausbuch carry-ibans` (D439) -----------------------------------------------------------


@dataclass
class CarryBackfill:
    """What `hausbuch carry-ibans` did or, with --dry-run, would do. Counts only."""

    imports_read: int = 0
    carried: int = 0
    not_carried: int = 0
    waiting: int = 0
    unreadable: list[UUID] = field(default_factory=list)  # import ids


def _candidate_imports(ctx: CommandContext) -> list[tuple[UUID, UUID, UUID]]:
    """(import id, account id, document id) of every stored import of another format that
    skipped a line, on an account holding a DKB PDF import whose days overlap it; oldest
    first. One query."""
    i = import_table.c
    pdf = import_table.alias("pdf")
    overlapping = (
        exists()
        .where(
            pdf.c.account_id == i.account_id,
            pdf.c.format == StatementFormat.DKB_PDF.value,
            pdf.c.first_booking_on <= i.last_booking_on,
            pdf.c.last_booking_on >= i.first_booking_on,
        )
        .correlate(import_table)
    )
    rows = ctx.conn.execute(
        select(i.id, i.account_id, i.document_id)
        .where(
            i.format != StatementFormat.DKB_PDF.value,
            func.coalesce(i.lines_skipped, 0) > 0,
            i.document_id.is_not(None),
            overlapping,
        )
        .order_by(i.created_at, i.id)
    ).all()
    return [(r.id, r.account_id, r.document_id) for r in rows]


def backfill(
    ctx: CommandContext, store: BlobStore, *, iban_key: bytes, dry_run: bool
) -> CarryBackfill:
    """D439: the carry re-derived for the imports stored before it existed. Each candidate
    import's stored document is read again through the blob store and parsed (the skipped
    lines are stored nowhere), and paired against the account's lines now: its own lines and
    those earlier files stored are skipped by their hash (`held`), the ones D433 skipped are
    covered again by the PDF lines still there. Lines carried already are left, so a second run
    writes nothing. With `dry_run` nothing is written or queued; the counts are the same."""
    result = CarryBackfill()
    carried_now: dict[UUID, str] = {}
    by_account: dict[UUID, list[UUID]] = {}
    for import_id, account_id, document_id in _candidate_imports(ctx):
        try:
            media_type = document_media_type(ctx.conn, document_id)
            data = read_original(ctx.conn, store, document_id)
            statement = parse_statement(data, media_type or "").statement
        except Exception:  # noqa: BLE001 - one unreadable original never stops the others
            result.unreadable.append(import_id)
            continue
        result.imports_read += 1
        if not statement.lines:
            continue
        dates = [line.booking_date for line in statement.lines]
        hashes = _line_hashes(account_id, statement, iban_key)
        overlap = overlap_with_other_format(
            ctx.conn, account_id, statement, hashes, min(dates), max(dates)
        )
        ibans = [_protect(line.counterparty_iban, iban_key) for line in statement.lines]
        outcome = carry_skipped(
            ctx,
            import_id,
            statement,
            ibans,
            overlap,
            write=not dry_run,
            carried_now=carried_now,
        )
        result.carried += len(outcome.carried)
        result.not_carried += outcome.not_carried
        by_account.setdefault(account_id, []).extend(outcome.carried)
    for account_id, carried in by_account.items():
        result.waiting += rematch_carried(
            ctx,
            account_id,
            carried,
            queue=not dry_run,
            carried_hexes=[carried_now[c] for c in carried],
        )
    return result
