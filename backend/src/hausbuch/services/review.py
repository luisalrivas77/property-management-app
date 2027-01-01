"""The review queue and a person's answer (docs/phases/phase-2.md §8.3, §8.1, D25, D38).

- `inbox`: GET /inbox, one list newest first: pending proposals (ready, failed,
  blocked_tenant_data), unreconciled or pending-balance imports, open possible duplicates
  (statements.import_inbox_items), and lines of reconciled imports with a proposed
  allocation set or none (excluded lines and the later line of an open possible duplicate
  are not listed: the duplicate is decided first).
  An unmatched line whose latest categorize call failed says so (D50), so a failing model is
  visible in the queue rather than looking like "nothing fits". A private line holding only
  the model's proposal that a transfer card's button books (transfers.lines_on_cards, phase 6
  D162 amended (5)) is listed on that card only, so one decision is listed and counted once.
- `allocate_transaction`: PUT /transactions/{id}/allocations. The person's answer is written
  through services.allocations (sum check, events, paid_on), optionally followed by a learned
  rule (services.rules_learned).
- `request_ai_suggestions`: POST /inbox/ai-retry (D50). Queues match_transaction (the normal
  order, so the model may be called) for every listed line that has no rows. Nothing else
  re-asks the model: rematch_waiting and rematch_on_evidence never call it.
"""

import logging
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Select, exists, or_, select

from hausbuch import i18n
from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import ai_call as ai_call_table
from hausbuch.db.tables import allocation as allocation_table
from hausbuch.db.tables import asset_movement as movement_table
from hausbuch.db.tables import owner as owner_table
from hausbuch.db.tables import possible_duplicate as duplicate_table
from hausbuch.db.tables import property_ as property_table
from hausbuch.db.tables import proposal as proposal_table
from hausbuch.db.tables import statement_import as import_table
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.db.tables import transfer_link as transfer_link_table
from hausbuch.jobs import enqueue
from hausbuch.rules import matching as matchers
from hausbuch.rules.errors import (
    AI_DISABLED,
    RULE_CONFLICTS,
    RULE_NO_MERCHANT,
    RULE_REBOOK_BLOCKED,
    RULE_TOO_BROAD,
    RuleError,
)
from hausbuch.rules.household.taxonomy import BULK_CONFIRMABLE, allowed_categories
from hausbuch.rules.review import THRESHOLDS
from hausbuch.schemas.ai import AiJob
from hausbuch.schemas.allocation import (
    Allocation,
    AllocationCategory,
    AllocationDraft,
    AllocationMethod,
    AllocationSet,
    MatchContext,
    MatchingRuleCreate,
    MatchTransaction,
    NameHistory,
    SplitMethod,
)
from hausbuch.schemas.api import (
    AiRetryResult,
    ConfirmAllocationsBody,
    ConfirmCategoryBody,
    ConfirmCategoryResult,
    ConfirmCategorySkip,
    DepositIbanOffer,
    DepotPayoutOffer,
    InboxItem,
    InboxItemKind,
    InboxLines,
    NameCategoryCount,
    NarrowRuleOffer,
    PurposeStart,
    PurposeStarts,
    RebookBlocker,
    RebookBlockReason,
    TransactionAllocations,
)
from hausbuch.schemas.bank import Transaction
from hausbuch.schemas.enums import (
    AccountPurpose,
    AllocationStatus,
    DuplicateStatus,
    EntityType,
    ImportStatus,
    ProposalStatus,
)
from hausbuch.settings import Settings

from . import allocations, matching, rules_learned, transfers, workspace_settings
from .context import CommandContext
from .documents import LOCAL_TIME_ZONE
from .errors import NotFoundError, RuleViolationError
from .proposals import PROPOSAL_BANK_FILE_NOT_READ, PROPOSAL_EXCHANGE_EXPORT_NOT_READ
from .statements import (
    _to_transaction,
    import_inbox_items,
    imports_by_id,
    list_possible_duplicates,
    no_bookings_inbox_items,
    transaction_select,
    transactions_by_id,
)
from .timed_items import TimedItems, earliest

TRANSACTION_MISMATCH = "allocation.transaction_mismatch"
IMPORT_NOT_RECONCILED = "allocation.import_not_reconciled"
NOT_OPEN = "allocation.line_not_open"
BULK_CATEGORY_REFUSED = "inbox.category_not_bulk"  # „Alle bestätigen“ (D159 amended)
BULK_NOT_PRIVATE = "inbox.line_not_private"
USER_CONFIDENCE = "1.000"

logger = logging.getLogger("hausbuch.services.review")


# --- PUT / GET /transactions/{id}/allocations --------------------------------------------


def allocate_transaction(
    ctx: CommandContext, transaction_id: UUID, body: ConfirmAllocationsBody, *, iban_key: bytes
) -> TransactionAllocations:
    """The person's answer. Refused (nothing written): a set for another transaction
    (allocation.transaction_mismatch), a line of an import that is not reconciled
    (allocation.import_not_reconciled, §3.4), an excluded line or the later line of an open
    possible duplicate (allocation.line_not_open), a set that does not sum
    (allocation.empty / allocation.sum_mismatch), a rule asked for that cannot be learned
    (rule.not_learnable) or a pattern that does not compile (rule.invalid_pattern)."""
    if body.allocation_set.transaction_id != transaction_id:
        raise RuleViolationError([TRANSACTION_MISMATCH], "the set is for another transaction")
    # D162 amended (8), lock order: the exchange's row before the line and before the transfer
    # lock this answer's hook may take, as an exchange import takes them.
    locked = None
    if body.learn_deposit_iban:
        locked = transfers.lock_deposit_exchange(ctx, transaction_id)
    line = _open_line(ctx.conn, transaction_id)
    drafts = body.allocation_set.allocations
    allocations.check_categories(ctx.conn, line.account_id, drafts)
    current = line.current
    # D162 amended (8), review: the deposit the panel's box named, read before the answer is
    # written, so a link the answer itself lets the matcher write teaches nothing.
    offer = _deposit_iban_offer(ctx.conn, line) if body.learn_deposit_iban else None
    if offer is not None and offer.exchange_account_id != locked:
        offer = None  # a link written since names another exchange, whose row is not locked
    corrects = None
    if current and allocations.same_answer(drafts, current):
        if current[0].status is AllocationStatus.PROPOSED:
            written = allocations.confirm_proposed(ctx, transaction_id)
        else:
            written = current
    else:
        corrects = _booked_by_rule(current)
        answer = AllocationSet(
            transaction_id=transaction_id,
            allocations=drafts,
            method=AllocationMethod.USER,
            confidence=USER_CONFIDENCE,
        )
        written = allocations.record_set(ctx, answer, confirm=True, auto=False)
    if offer is not None:
        # Also for the same answer on a confirmed line: the box was shown and ticked.
        transfers.learn_deposit_iban_on_confirm(ctx, transaction_id, offer)
    confirmed = _as_set(transaction_id, written)
    context = _context(ctx.conn, ctx.now.date(), line, iban_key)
    names = _names(ctx.conn, line)
    proposed, refusal = rules_learned.proposed_rule_or_refusal(
        line.tx,
        confirmed,
        context,
        name_pattern=body.counterparty_name_pattern,
        purpose_pattern=body.purpose_pattern,
        names=names,
        # Phase 6 D448: ticked in the box for the narrower rule (narrow_rule), the name rule
        # refused as too broad is learned "only for payments of this amount".
        narrow=body.same_amount_only,
    )
    learn = body.learn_rule
    if learn is None:
        learn = rules_learned.learn_default(proposed, confirmed)
    rule = None
    rebooked: list[UUID] = []
    if learn:
        corrected = {corrects} if corrects is not None else set()
        if proposed is None and body.rebook_earlier and refusal in _REBOOKABLE:
            # D160, 14 Nov 2026: the name's other confirmed lines are re-booked to this
            # answer first (all or none), then the rule is checked again against them.
            rebooked, rules_replaced = _rebook_earlier(ctx, line, confirmed, refusal)
            corrected |= rules_replaced
            names = _names(ctx.conn, line)
            proposed, refusal = rules_learned.proposed_rule_or_refusal(
                line.tx, confirmed, context, names=names
            )
        if proposed is None:
            # D160: a name rule refused for the name's other lines says why, so the card can
            # ask for a purpose pattern (rule.too_broad) or name the conflict (rule.conflicts).
            raise RuleViolationError(
                [refusal or rules_learned.NOT_LEARNABLE],
                "no rule can be learned from this answer",
            )
        data = proposed.model_dump() | {
            "created_from_allocation_id": written[0].id,
            "same_amount_only": body.same_amount_only and not rules_learned.checks_amount(proposed),
        }
        rule = rules_learned.create_rule(
            ctx, MatchingRuleCreate.model_validate(data), corrects=corrected
        )
    return _response(
        ctx.conn,
        line,
        written,
        context,
        names=names,
        today=ctx.now.astimezone(LOCAL_TIME_ZONE).date(),
        rule=rule,
        rebooked=len(rebooked),
    )


# The name rule's refusals that come from the name's other confirmed lines only (D160).
_REBOOKABLE = frozenset({RULE_CONFLICTS, RULE_TOO_BROAD})


def _rebook_earlier(
    ctx: CommandContext, line: matching.Line, confirmed: AllocationSet, refusal: str
) -> tuple[list[UUID], set[UUID]]:
    """„Diese auch auf <Kategorie> umbuchen“ (phase 6 D160, 14 Nov 2026): every confirmed
    private line of the same sign whose name the line's name rule hits, and whose booking is
    not already the answer's category, is re-booked to that category as a person's
    correction (services.allocations.record_set: new confirmed rows, the old ones superseded,
    transaction.reallocated), each keeping its own period and recurring flag. All or none:
    a hit line that is not one confirmed row of a learnable household code without a
    property, tenancy, loan or Beleg, or that is linked as a transfer or a depot movement,
    or is no longer open, refuses the whole answer with rule.rebook_blocked, naming the kind
    of block and that line's id, booking date and amount, before anything is written (the
    GET names such lines beforehand in rebook_blockers, and the panel does not offer the box).

    Lines whose rows are not all confirmed, or that are already one row of the answer's
    category, are dropped from the unlocked read before any lock is taken; the rest are
    locked in id order and checked again under the lock. Two re-books of the same payee at
    once may still lock each other's lines in another order than a concurrent answer on one
    of them: Postgres then aborts one request with a deadlock error, and that request writes
    nothing. Returns the re-booked line ids and the rules whose bookings were corrected
    (create_rule replaces one with the same matcher, D49)."""
    if len(confirmed.allocations) != 1:
        raise RuleViolationError([refusal], "no rule can be learned from this answer")
    (only,) = confirmed.allocations
    tx = line.tx
    hits = sorted(
        (
            hit.transaction_id
            for hit in matching.name_lines(ctx.conn, tx)
            if hit.confirmed
            and not _already(hit.rows, only.category)
            and matchers.rule_name_hits(tx, hit.counterparty_name, hit.purpose)
        ),
        key=str,
    )
    targets: list[tuple[matching.Line, Allocation]] = []
    for transaction_id in hits:
        hit = matching.load_line(ctx.conn, transaction_id, lock=True)
        if hit is None or not hit.current:
            continue
        if any(a.status is not AllocationStatus.CONFIRMED for a in hit.current):
            continue  # a waiting proposal is no earlier answer; the new rule re-checks it
        if _already(hit.current, only.category):
            continue
        reason = _block_of_line(hit)
        if reason is not None:
            raise _blocked(hit.tx, reason)
        targets.append((hit, hit.current[0]))
    target_ids = [hit.tx.id for hit, _ in targets]
    if _linked(ctx.conn, target_ids):
        first = next(hit for hit, _ in targets if _linked(ctx.conn, [hit.tx.id]))
        raise _blocked(first.tx, RebookBlockReason.LINKED)
    replaced: set[UUID] = set()
    for hit, row in targets:
        by_rule = _booked_by_rule(hit.current)
        if by_rule is not None:
            replaced.add(by_rule)
        draft = AllocationDraft(
            amount=hit.tx.amount,
            category=only.category,
            service_period_start=row.service_period_start,
            service_period_end=row.service_period_end,
            recurring=row.recurring,
        )
        answer = AllocationSet(
            transaction_id=hit.tx.id,
            allocations=[draft],
            method=AllocationMethod.USER,
            confidence=USER_CONFIDENCE,
        )
        allocations.record_set(ctx, answer, confirm=True, auto=False)
    return target_ids, replaced


def _already(rows: Sequence[Any], category: AllocationCategory) -> bool:
    """One row, already of the answer's category: nothing to re-book."""
    return len(rows) == 1 and AllocationCategory(rows[0].category) is category


def _blocked(tx: MatchTransaction, reason: RebookBlockReason) -> RuleViolationError:
    """rule.rebook_blocked, naming the kind of block and the blocking line by id, booking
    date and amount (never its counterparty)."""
    return RuleViolationError(
        [RULE_REBOOK_BLOCKED],
        f"an earlier line of the name cannot be re-booked ({reason.value}): transaction "
        f"{tx.id} booked {tx.booking_date.isoformat()} amount {tx.amount}",
    )


def _rebookable(hit: matching.Line) -> bool:
    """One confirmed row of a learnable household code with no scope or Beleg, on an open
    line of a private account."""
    return _block_of_line(hit) is None


def _block_of_line(hit: matching.Line) -> RebookBlockReason | None:
    return _block_of(
        private=hit.private,
        excluded=hit.excluded,
        awaiting_duplicate=hit.awaiting_duplicate,
        import_status=hit.import_status,
        rows=hit.current,
    )


def _block_of(
    *,
    private: bool,
    excluded: bool,
    awaiting_duplicate: bool,
    import_status: ImportStatus,
    rows: Sequence[Any],
) -> RebookBlockReason | None:
    """Why a confirmed line cannot be re-booked (_rebookable's checks, which the GET's
    rebook_blockers reads too): not an open line of a private account, more than one row, a
    row with a property, unit, tenancy or loan, a Beleg, or a code no rule is learned for.
    The transfer and depot links are _linked's. `rows` are Allocations or name_lines rows."""
    if not private or excluded or awaiting_duplicate:
        return RebookBlockReason.NOT_OPEN
    if import_status is not ImportStatus.RECONCILED:
        return RebookBlockReason.NOT_OPEN
    if len(rows) != 1:
        return RebookBlockReason.SPLIT
    (row,) = rows
    if any(v is not None for v in (row.property_id, row.unit_id, row.tenancy_id, row.loan_id)):
        return RebookBlockReason.SCOPED
    if row.document_id is not None:
        return RebookBlockReason.DOCUMENT
    if not matchers.learnable_household(AllocationCategory(row.category)):
        return RebookBlockReason.CATEGORY
    return None


def _linked(conn: Connection, transaction_ids: list[UUID]) -> bool:
    """Whether a line is a leg of a current transfer link (D162) or carries a depot
    movement (D165): its booking belongs to that link, not to a name rule."""
    if not transaction_ids:
        return False
    link = transfer_link_table.c
    movement = movement_table.c
    linked = conn.execute(
        select(
            exists().where(
                link.superseded_by.is_(None),
                or_(
                    link.out_transaction_id.in_(transaction_ids),
                    link.in_transaction_id.in_(transaction_ids),
                ),
            )
            | exists().where(
                movement.superseded_by.is_(None), movement.transaction_id.in_(transaction_ids)
            )
        )
    ).scalar_one()
    return bool(linked)


def _rebook_blockers(conn: Connection, tx: MatchTransaction) -> list[RebookBlocker]:
    """D160: the payee's earlier confirmed lines that _rebook_earlier would refuse, by the
    same checks without a lock, oldest first: what the panel names instead of offering
    „Diese auch auf … umbuchen“. The re-book skips a line already of the chosen category,
    so the panel drops a blocker whose category is the one chosen."""
    lines = [
        hit
        for hit in matching.name_lines(conn, tx)
        if hit.confirmed and matchers.rule_name_hits(tx, hit.counterparty_name, hit.purpose)
    ]
    if not lines:
        return []
    t = transaction_table.c
    awaiting = (
        exists()
        .where(
            duplicate_table.c.other_transaction_id == t.id,
            duplicate_table.c.status == DuplicateStatus.OPEN.value,
        )
        .label("awaiting")
    )
    state = {
        row.id: row
        for row in conn.execute(
            select(t.id, t.booking_date, import_table.c.status, awaiting)
            .join(import_table, import_table.c.id == t.import_id)
            .where(t.id.in_([hit.transaction_id for hit in lines]))
        )
    }
    reasons: dict[UUID, RebookBlockReason] = {}
    for hit in lines:
        reason = _block_of(
            private=True,  # name_lines reads private accounts only, never a merged line
            excluded=False,
            awaiting_duplicate=bool(state[hit.transaction_id].awaiting),
            import_status=ImportStatus(state[hit.transaction_id].status),
            rows=hit.rows,
        )
        if reason is not None:
            reasons[hit.transaction_id] = reason
    rest = [hit.transaction_id for hit in lines if hit.transaction_id not in reasons]
    if _linked(conn, rest):
        for transaction_id in rest:
            if _linked(conn, [transaction_id]):
                reasons[transaction_id] = RebookBlockReason.LINKED
    return [
        RebookBlocker(
            transaction_id=hit.transaction_id,
            booking_date=state[hit.transaction_id].booking_date,
            amount=hit.amount,
            reason=reasons[hit.transaction_id],
            category=AllocationCategory(hit.rows[0].category) if len(hit.rows) == 1 else None,
        )
        for hit in lines
        if hit.transaction_id in reasons
    ]


def _deposit_iban_offer(conn: Connection, line: matching.Line) -> DepositIbanOffer | None:
    """The box „IBAN als Einzahlungskonto von <Börse> merken“ (D162 amended (8), review): only
    for a private bank debit (transfers.deposit_iban_offer), so no other line reads the links."""
    if not line.private or line.tx.amount >= 0:
        return None
    return transfers.deposit_iban_offer(conn, line.tx.id)


def _depot_payout_offer(conn: Connection, line: matching.Line) -> DepotPayoutOffer | None:
    """Phase 10 §7.48 (D646): the button „Aus eigenem Depot ausgezahlt“ (accounts.
    depot_payout_offer); only a private bank credit reads further."""
    if not line.private or line.tx.amount <= 0:
        return None
    from . import accounts  # accounts imports services that import this module

    return accounts.depot_payout_offer(conn, line)


def _booked_by_rule(current: list[Allocation]) -> UUID | None:
    """The rule whose booking an answer with another split corrects (D49, review F2): the
    line's current rows are all confirmed and all carry that rule's id. None for an open
    line or a proposal (the model's, a matcher's, a rule's near miss): an answer there is
    another kind of payment, not a correction."""
    rule_ids = {a.rule_id for a in current}
    if not current or len(rule_ids) != 1:
        return None
    if any(a.status is not AllocationStatus.CONFIRMED for a in current):
        return None
    return next(iter(rule_ids))


def transaction_allocations(
    conn: Connection, transaction_id: UUID, *, iban_key: bytes, today: date
) -> TransactionAllocations | None:
    line = matching.load_line(conn, transaction_id)
    if line is None:
        return None
    context = _context(conn, today, line, iban_key)
    return _response(conn, line, line.current, context, names=_names(conn, line), today=today)


def _names(conn: Connection, line: matching.Line) -> list[NameHistory]:
    """The private lines a name rule from this line is checked against (D160); none for a
    rental line, which learns on its IBAN only."""
    return matching.name_history(conn, line.tx) if line.private else []


def _open_line(conn: Connection, transaction_id: UUID) -> matching.Line:
    line = matching.load_line(conn, transaction_id, lock=True)
    if line is None:
        raise NotFoundError(EntityType.TRANSACTION, transaction_id)
    if line.import_status is not ImportStatus.RECONCILED:
        raise RuleViolationError([IMPORT_NOT_RECONCILED], "the line's import is not reconciled")
    if line.excluded or line.awaiting_duplicate:
        raise RuleViolationError(
            [NOT_OPEN], "the line is excluded or waits for a duplicate decision"
        )
    return line


def _context(conn: Connection, today: date, line: matching.Line, iban_key: bytes) -> MatchContext:
    return matching.build_context(
        conn,
        iban_key=iban_key,
        today=today,
        for_transaction=line.tx.id,
        account_purpose=line.account_purpose,
        account_id=line.account_id,
    )


def _as_set(transaction_id: UUID, rows: list[Allocation]) -> AllocationSet:
    first = rows[0]
    return AllocationSet(
        transaction_id=transaction_id,
        allocations=[
            AllocationDraft.model_validate(r.model_dump(include=set(AllocationDraft.model_fields)))
            for r in rows
        ],
        method=first.method,
        confidence=first.confidence,
        rule_id=first.rule_id,
        ai_call_id=first.ai_call_id,
    )


def _probe_category(line: matching.Line) -> AllocationCategory:
    """A category the line's account takes and a rule may be learned for, to ask whether the
    line can become a rule at all: a learnable household code on a private line (D160)."""
    if not line.private:
        return AllocationCategory.OTHER_EXPENSE
    return AllocationCategory.HH_SALARY if line.tx.amount > 0 else AllocationCategory.HH_GROCERIES


def _response(
    conn: Connection,
    line: matching.Line,
    rows: list[Allocation],
    context: MatchContext,
    *,
    names: list[NameHistory],
    today: date,
    rule=None,  # noqa: ANN001 - MatchingRule | None
    rebooked: int = 0,
) -> TransactionAllocations:
    tx = line.tx
    transaction_id = tx.id
    can_learn, refusal, own_iban, narrow = _probe(conn, line, context, names)
    default = False
    suggestion: _Suggestion | None = None
    starts: list[_Suggestion] = []
    if rows:
        current = _as_set(transaction_id, rows)
        if not can_learn and not own_iban and narrow is None:
            starts = _suggested_starts(conn, line, current, context, names)
            # today's one suggestion stays the first word's (§7.35 (b) 2: a longer start is
            # offered to tick beside it, never in its place)
            first = matchers.suggested_purpose_pattern(tx.purpose)
            suggestion = next((s for s in starts if s.rule.matcher.purpose_pattern == first), None)
        default = rules_learned.learn_default(
            suggestion.rule
            if suggestion is not None
            else rules_learned.proposed_rule(tx, current, context, names=names),
            current,
        )
    history = _name_history(line, context, names)
    found = matchers.payee(tx.counterparty_name, tx.purpose)
    waiting = (
        matching.waiting_amount_counts(
            conn, tx, shared=tx.counterparty_iban_hmac in context.shared_iban_hmacs
        )
        if can_learn
        else {}
    )
    return TransactionAllocations(
        transaction=_transaction(conn, transaction_id, today=today),
        allocations=rows,
        can_learn_rule=can_learn,
        learn_rule_default=default,
        no_default_rule_categories=[c for c in AllocationCategory if THRESHOLDS[c] is None],
        unlearnable_categories=_unlearnable(line),
        waiting_other_amounts=matching.other_amounts(waiting, tx.amount),
        waiting_other_count=sum(n for value, n in waiting.items() if value != tx.amount),
        waiting_same_amount_count=waiting.get(tx.amount, 0),
        rule=rule,
        name_history=history,
        rebook_blockers=_rebook_blockers(conn, tx) if history else [],
        rebooked=rebooked,
        suggested_purpose_pattern=None if suggestion is None else suggestion.pattern,
        suggested_pattern_waiting=0 if suggestion is None else suggestion.waiting,
        payee_label=found.label if line.private else None,
        no_merchant=line.private and refusal == RULE_NO_MERCHANT,
        own_iban=own_iban,
        deposit_iban_offer=_deposit_iban_offer(conn, line),
        depot_payout_offer=_depot_payout_offer(conn, line),
        narrow_rule=narrow,
        suggested_purpose_starts=[
            PurposeStart(pattern=s.pattern or "", text=s.text, waiting=s.waiting) for s in starts
        ],
        rule_refusal=_refusal(refusal, own_iban, can_learn or narrow is not None or bool(starts)),
    )


def _probe(
    conn: Connection, line: matching.Line, context: MatchContext, names: list[NameHistory]
) -> tuple[bool, str | None, bool, NarrowRuleOffer | None]:
    """What the rule card offers whatever the answer: whether the line can become a rule on its
    own (can_learn), the probe's refusal, whether it names an own IBAN, and the narrower rule's
    offer. The card (_response) and the starts for another category (purpose_starts) read it
    the same way."""
    tx = line.tx
    probe = AllocationSet(
        transaction_id=tx.id,
        allocations=[AllocationDraft(amount=tx.amount, category=_probe_category(line))],
        method=AllocationMethod.USER,
        confidence=USER_CONFIDENCE,
    )
    probed, refusal = rules_learned.proposed_rule_or_refusal(tx, probe, context, names=names)
    # rule.conflicts depends on the answer (another category may be learned); too_broad not.
    can_learn = probed is not None or refusal == RULE_CONFLICTS
    # D160 amended (5), review fixes: a line naming an own IBAN learns no rule at all, so no
    # box, no suggested pattern and no pattern field (the test the matching order uses).
    own_iban = line.private and matchers.own_rule_blind(tx, context)
    # Phase 6 D451: the narrower rule when the payee's name rule is too broad; the suggested
    # purpose pattern only when there is none.
    narrow = (
        _narrow_offer(conn, line, names)
        if line.private and refusal == RULE_TOO_BROAD and not own_iban
        else None
    )
    return can_learn, refusal, own_iban, narrow


def purpose_starts(
    conn: Connection,
    transaction_id: UUID,
    *,
    category: AllocationCategory,
    iban_key: bytes,
    today: date,
) -> PurposeStarts | None:
    """GET /transactions/{id}/purpose-starts?category= (phase 10 §7.46 (3), D630): the starts
    the card would offer if the line's one row were `category` over its whole amount, checked
    exactly as the card's own (_suggested_starts, under the same gates: no rule on the line's
    own, no own IBAN, no narrower rule), and the card's refusal for it. None for an unknown
    line. Reads what the card reads, without the card's other parts."""
    line = matching.load_line(conn, transaction_id)
    if line is None:
        return None
    context = _context(conn, today, line, iban_key)
    names = _names(conn, line)
    can_learn, refusal, own_iban, narrow = _probe(conn, line, context, names)
    starts: list[_Suggestion] = []
    if not can_learn and not own_iban and narrow is None:
        picked = AllocationSet(
            transaction_id=transaction_id,
            allocations=[AllocationDraft(amount=line.tx.amount, category=category)],
            method=AllocationMethod.USER,
            confidence=USER_CONFIDENCE,
        )
        starts = _suggested_starts(conn, line, picked, context, names)
    return PurposeStarts(
        category=category,
        starts=[
            PurposeStart(pattern=s.pattern or "", text=s.text, waiting=s.waiting) for s in starts
        ],
        rule_refusal=_refusal(refusal, own_iban, can_learn or narrow is not None or bool(starts)),
    )


RULE_OWN_IBAN = "rule.own_iban"  # §7.35 (b) 1: a line naming another own account's IBAN
RULE_NO_PAYEE = "rule.no_payee"  # §7.35 (b) 1: nothing on the line a rule could recognise


def _refusal(refusal: str | None, own_iban: bool, offered: bool) -> str | None:
    """Phase 10 §7.35 (b) 1, D463: why the rule card is greyed out, or None while it offers
    a rule (an IBAN or name rule, the narrower rule, a start of the purpose). Without a rule
    and without a refusal code nothing on the line names a payee (rule.no_payee)."""
    if own_iban:
        return RULE_OWN_IBAN  # never learned, whatever the probe found (D160 amended (5))
    if offered:
        return None
    return refusal or RULE_NO_PAYEE


def _narrow_offer(
    conn: Connection, line: matching.Line, names: list[NameHistory]
) -> NarrowRuleOffer | None:
    """Phase 6 D451: what the box for the narrower rule names (rules.matching.narrow_offer),
    or None when there is none or the one category the payee's lines of this amount carry
    could not become a rule (rules.matching.narrow_rule's gates). `waiting`: the payee's other
    lines of this amount and sign, on every private account, whose current rows are all
    proposed (the kept name_lines read; a line without any row is not counted)."""
    tx = line.tx
    offer = matchers.narrow_offer(tx, names)
    if offer is None:
        return None
    if offer.category is not None and (
        not matchers.learnable_household(offer.category) or THRESHOLDS[offer.category] is None
    ):
        return None
    waiting = sum(
        1
        for other in matching.name_lines(conn, tx)
        if other.amount == tx.amount
        and other.rows
        and all(r.status == AllocationStatus.PROPOSED.value for r in other.rows)
        and matchers.rule_name_hits(tx, other.counterparty_name, other.purpose)
    )
    return NarrowRuleOffer(
        payee=offer.payee, amount=tx.amount, category=offer.category, waiting=waiting
    )


@dataclass(frozen=True)
class _Suggestion:
    rule: MatchingRuleCreate  # what a PUT with the suggested pattern would learn
    waiting: int
    text: str = ""  # §7.35 (b) 2: the start as the person reads it

    @property
    def pattern(self) -> str | None:
        return self.rule.matcher.purpose_pattern


def _suggested_starts(
    conn: Connection,
    line: matching.Line,
    current: AllocationSet,
    context: MatchContext,
    names: list[NameHistory],
) -> list[_Suggestion]:
    """14 Nov 2026 (principle 7): the purpose pattern the panel proposes for a line without
    an IBAN whose answer cannot become a rule on its own, so a person need not know which word
    to type (a bank's „Entgeltabrechnung siehe Anlage …“). The candidate is `^` + the
    purpose's first word (rules.matching.suggested_purpose_pattern); the rule is the one the
    PUT would create with it (rules_learned.proposed_rule_or_refusal: one row of a category a
    typed pattern learns on this account), and it must be safe on the workspace's lines
    (rules.matching.pattern_waiting: none it hits has an IBAN or is confirmed otherwise).
    Never for a category a deterministic matcher owns (D40's floor: rent, prepayment, loan,
    Hausgeld, owner transfers; without an IBAN no amount check would guard such a rule) nor
    for one that never auto-confirms (no threshold); a hand-typed pattern (D38) still may.

    Phase 10 §7.35 (b) 2, D464: every start of rules.matching.suggested_purpose_starts (the
    first word, then the first two words) is checked the same way, on the one pattern_lines
    read of the first word (every start begins with it, so that read holds every line any of
    them hits); the ones that pass, broadest first. The first word's is today's suggestion."""
    tx = line.tx
    if tx.counterparty_iban_hmac is not None or len(current.allocations) != 1:
        return []
    category = current.allocations[0].category
    if category in matching._MATCHER_CATEGORIES or THRESHOLDS[category] is None:
        return []
    word = matchers.purpose_word(tx.purpose)
    if word is None:
        return []
    lines = None
    out: list[_Suggestion] = []
    for candidate, text in matchers.suggested_purpose_starts(tx.purpose):
        if len(candidate) > rules_learned.PATTERN_MAX_LENGTH:
            continue  # a longer one would be refused (rule.invalid_pattern), never a GET error
        rule, _ = rules_learned.proposed_rule_or_refusal(
            tx, current, context, purpose_pattern=candidate, names=names
        )
        if (
            rule is None
            or rule.split_method is not SplitMethod.SINGLE_CATEGORY
            or rule.category is None
            or rule.matcher.counterparty_iban_hmac is not None
            or rule.matcher.purpose_pattern != candidate
        ):
            continue
        if lines is None:
            lines = matching.pattern_lines(conn, tx, word, line.account_purpose)
        waiting = matchers.pattern_waiting(rule.matcher, rule.category, lines)
        if waiting is not None:
            out.append(_Suggestion(rule=rule, waiting=waiting, text=text))
    return out


def _name_history(
    line: matching.Line, context: MatchContext, names: list[NameHistory]
) -> list[NameCategoryCount]:
    """D160: the payee's other confirmed lines by category, when the line's rule would be on
    its name (a private line without an IBAN, or on a shared one): the lines the name rule's
    checks read (rules.matching.name_hits), most frequent first."""
    tx = line.tx
    if not line.private:
        return []
    hmac = tx.counterparty_iban_hmac
    service = matchers.payee(tx.counterparty_name, tx.purpose).service is not None
    if hmac is not None and hmac not in context.shared_iban_hmacs and not service:
        return []  # a rule on the IBAN alone (a payment service's line is on its name)
    counts = Counter(h.category for h in matchers.name_hits(tx, names))
    order = list(AllocationCategory)
    return [
        NameCategoryCount(category=category, count=count)
        for category, count in sorted(counts.items(), key=lambda i: (-i[1], order.index(i[0])))
    ]


def _unlearnable(line: matching.Line) -> list[AllocationCategory]:
    """The categories the line's account takes for which a one-row answer can never become
    a rule, whatever is typed (D160 amended (5) on a private account: matchers.NEVER_LEARNED,
    a transfer or depot code, a property bill, work and education, uncategorized); the panel
    shows no rule box for them. None on the rental account, whose limits depend on the
    counterparty (D38) and stay can_learn_rule's."""
    if not line.private:
        return []
    allowed = allowed_categories(line.account_purpose)
    return [c for c in AllocationCategory if c in allowed and not matchers.learnable_household(c)]


def _transaction(conn: Connection, transaction_id: UUID, *, today: date) -> Transaction:
    row = conn.execute(transaction_select().where(transaction_table.c.id == transaction_id)).one()
    from .payee_names import named_transaction

    return named_transaction(conn, _to_transaction(row), today=today)


# --- GET /inbox ----------------------------------------------------------------------------

# The card texts, German beside English (phase 10 D284); chosen when the queue is read.
TEXTS = i18n.Texts(
    "review",
    {
        "proposal.ready": (
            "Die KI hat das Dokument gelesen und schlägt Werte vor.",
            "The AI has read the document and suggests values.",
        ),
        "proposal.ready.question": (
            "Stimmen die vorgeschlagenen Werte?",
            "Are the suggested values right?",
        ),
        "proposal.failed": ("Konnte nicht gelesen werden.", "Could not be read."),
        "proposal.failed.question": (
            "Möchtest du es erneut lesen lassen oder die Werte selbst eintragen?",
            "Would you like to have it read again or enter the values yourself?",
        ),
        "proposal.blocked": (
            "Das Dokument enthält Mieterdaten; die KI darf es nicht lesen.",
            "The document contains tenant data; the AI may not read it.",
        ),
        "proposal.blocked.question": (
            "Möchtest du die Werte selbst eintragen?",
            "Would you like to enter the values yourself?",
        ),
        # Phase 6 D176 (3), step 4: a card or depot statement uploaded through Dokumente is
        # read by code on its account; the card offers „Auf Konto importieren“ instead of a
        # new read.
        "bank_file": (
            "Ein Kontoauszug oder Umsatz-Export einer Bank, eine Kreditkartenabrechnung oder ein "
            "Kontoauszug eines Depots: Hausbuch liest sie selbst, ohne KI, auf ihrem Konto ein.",
            "A bank statement or transaction export, a credit card statement or a depot's "
            "statement: Hausbuch reads it itself, without AI, onto its account.",
        ),
        "bank_file.question": (
            "Auf welches Konto soll sie importiert werden?",
            "Which account should it be imported to?",
        ),
        # Phase 6 D166, step 5a: an exchange export uploaded through Dokumente; since §19
        # (D428, 7 Dec 2026) read onto its exchange's account from the stored file, right here.
        "exchange_export": (
            "Ein Export einer Börse (BISON, Binance oder Kraken): Hausbuch liest ihn selbst, "
            "ohne KI, auf das Konto der Börse ein, direkt aus der gespeicherten Datei.",
            "An exchange export (BISON, Binance or Kraken): Hausbuch reads it itself, without "
            "AI, onto the exchange's account, straight from the stored file.",
        ),
        "exchange_export.question": (
            "Auf welches Konto der Börse soll er eingelesen werden?",
            "Which of the exchange's accounts should it be read onto?",
        ),
        "unmatched": (
            "Nicht zugeordnet: keine Regel, kein Abgleich und kein Beleg passen.",
            "Not categorised: no rule, no match and no receipt fits.",
        ),
        "ai_failed": (
            "Die KI konnte diese Zahlung nicht einordnen (Anfrage fehlgeschlagen).",
            "The AI could not categorise this payment (the request failed).",
        ),
        # Phase 6 D168: a private line nothing explains, while the model may not see private
        # lines.
        "private_no_ai": (
            "Privates Konto: keine Regel und kein Beleg passen. Die KI ordnet private Umsätze "
            "erst zu, wenn beide unter Einstellungen „Private Konten mit KI zuordnen“ zugestimmt "
            "haben.",
            "Private account: no rule and no receipt fits. The AI categorises private "
            "transactions only once both of you have agreed under Settings to “Categorise "
            "private accounts with AI”.",
        ),
        "unmatched.question": ("Wofür war diese Buchung?", "What was this payment for?"),
        # The frontend's bulk list hides this generic question in either language (inbox.tsx
        # GENERIC_PROPOSED_QUESTIONS).
        "proposed.question": ("Stimmt diese Zuordnung?", "Is this categorisation right?"),
        "questionnaire": (
            "Die Jahresfragen {year} sind noch offen: {answered} von {total} beantwortet.",
            "The yearly questions for {year} are still open: {answered} of {total} answered.",
        ),
        "questionnaire.question": (
            "Möchtest du die Jahresfragen {year} jetzt beantworten?",
            "Would you like to answer the yearly questions for {year} now?",
        ),
        # Phase 11 step 4 (§12): one card per tax year with open deduction candidates
        "deductions": (
            "Absetzbares {year}: {count} Vorschläge",
            "Deductible costs {year}: {count} proposals",
        ),
        "deductions.one": (
            "Absetzbares {year}: 1 Vorschlag",
            "Deductible costs {year}: 1 proposal",
        ),
        "deductions.question": (
            "Möchtest du die Vorschläge jetzt durchgehen?",
            "Would you like to go through the proposals now?",
        ),
    },
)
_PROPOSAL_TEXTS = {
    ProposalStatus.READY: (InboxItemKind.PROPOSAL, "proposal.ready"),
    ProposalStatus.FAILED: (InboxItemKind.READ_FAILED, "proposal.failed"),
    ProposalStatus.BLOCKED_TENANT_DATA: (InboxItemKind.BLOCKED_TENANT_DATA, "proposal.blocked"),
}


def inbox(
    conn: Connection,
    today: date | None = None,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> list[InboxItem]:
    """Every item of §8.3, newest first (inbox_timed's items)."""
    return inbox_timed(conn, today=today, now=now, settings=settings).items


def inbox_timed(
    conn: Connection,
    today: date | None = None,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> TimedItems:
    """Every item of §8.3, newest first, with the first moment the list may change with no
    write in between (phase 10 §7.5 (b)): the earliest of its clock sections' (email-in,
    prices); every other section reads at most `today`'s date, which the kept answer's key
    holds. Texts quote no bank line, name or IBAN. Also the
    phase 6 D161 cards of private lines paying property costs, and a depot whose latest
    report disagrees with its booked movements (phase 6 step 4). With `today`, also last year's
    open Jahresfragen (phase 4b D110, `questionnaire_open`), the reminders visible today
    (phase 5 §6, `reminder`) and the transfer cards (phase 6 D162); with `now`, the email-in
    cards (phase 5 §5.4: email_received, email_failed) and the bank sync's (phase 5 §4.6,
    D117: bank_sync_failed, bank_balance_drift). With `settings`, also the card for values typed
    under Einstellungen › Zugangsschlüssel that no longer decrypt (phase 6 D260 amended (9),
    `app_secret_unreadable`).

    Logs one line, `inbox sections`, with each section's milliseconds and item count (field
    names and numbers only, never an item's content), so a slow queue can be traced to its
    section in the production log."""
    from .accounts import (
        depot_iban_items,  # phase 10 §7.47 9 (D642)
        portfolio_items,  # phase 10 §7.47 12 (D645)
    )
    from .depot import (  # it imports the asset services
        holdings_inbox_items,
        statement_trade_inbox_items,
    )
    from .exchange.imports import exchange_inbox_items  # it imports the transfer services
    from .property_costs import property_cost_items  # it imports the matching services
    from .returns import return_inbox_items  # it imports the transfer services

    sections: list[tuple[str, Callable[[], list[InboxItem] | TimedItems]]] = [
        ("proposals", lambda: _proposal_items(conn)),
        ("imports", lambda: import_inbox_items(conn)),
        ("no_bookings", lambda: no_bookings_inbox_items(conn)),
        ("allocations", lambda: _allocation_items(conn)),
        ("property_costs", lambda: property_cost_items(conn)),
        ("holdings", lambda: holdings_inbox_items(conn)),
        ("depot_iban", lambda: depot_iban_items(conn)),
        ("payout_portfolio", lambda: portfolio_items(conn)),
        ("statement_trades", lambda: statement_trade_inbox_items(conn)),
        ("exchange", lambda: exchange_inbox_items(conn)),
        ("returns", lambda: return_inbox_items(conn)),
    ]
    if today is not None:
        from .judgements import spending_kind_items  # phase 10 §7.18 (e) 5
        from .reminders import reminder_inbox_items  # it imports the checklist services
        from .transfers import transfer_inbox_items

        sections += [
            ("questionnaire", lambda: _questionnaire_items(conn, today)),
            ("deductions", lambda: _deduction_items(conn, today)),
            ("spending_kind", lambda: spending_kind_items(conn, today)),
            ("transfers", lambda: transfer_inbox_items(conn, today)),
            ("reminders", lambda: reminder_inbox_items(conn, today)),
        ]
    if now is not None:
        from .bank_sync import bank_sync_items  # it imports the statement services
        from .inbound_mail import inbound_mail_section  # it imports the statement services
        from .prices.overview import price_inbox_section  # phase 6 step 5b

        sections += [
            ("inbound_mail", lambda: inbound_mail_section(conn, now)),
            ("bank_sync", lambda: bank_sync_items(conn)),
            ("prices", lambda: price_inbox_section(conn, now)),
        ]
    if now is not None and settings is not None:
        from .wallet_cards import wallet_inbox_items  # phase 7 wallet screens

        sections.append(("wallets", lambda: wallet_inbox_items(conn, settings, now)))
    if settings is not None:
        from .app_secrets import unreadable_inbox_items  # phase 6 D260 amended (9)

        sections.append(("app_secrets", lambda: unreadable_inbox_items(conn, settings)))
        from .elster import unreadable_inbox_items as elster_unreadable  # phase 12 §4

        sections.append(("elster_certificate", lambda: elster_unreadable(conn, settings)))
    items: list[InboxItem] = []
    changes: list[datetime | None] = []
    section_ms: dict[str, float] = {}
    section_items: dict[str, int] = {}
    started = time.perf_counter()
    for name, build in sections:
        began = time.perf_counter()
        found = build()
        if isinstance(found, TimedItems):
            changes.append(found.changes_at)
            found = found.items
        section_ms[name] = round((time.perf_counter() - began) * 1000, 1)
        section_items[name] = len(found)
        items += found
    # The return cards decide first: a transfer card they drop no longer answers its
    # candidates, so only the transfer cards that stay hide lines (else a candidate of a
    # dropped card would be listed nowhere).
    on_return_cards = _lines_on_return_cards(items)
    dropped = {id(item) for item in on_return_cards}
    staying = [item for item in items if id(item) not in dropped]
    hidden = on_return_cards + _lines_on_cards(conn, staying)
    if hidden:
        gone = {id(item) for item in hidden}
        items = [item for item in items if id(item) not in gone]
    result = sorted(items, key=lambda item: item.created_at, reverse=True)
    logger.info(
        "inbox sections",
        extra={
            "fields": {
                "event": "inbox_sections",
                "total_ms": round((time.perf_counter() - started) * 1000, 1),
                "items": len(result),
                "section_ms": section_ms,
                "section_items": section_items,
                "lines_on_cards": len(hidden),
            }
        },
    )
    return TimedItems(result, earliest(changes))


def inbox_lines(
    conn: Connection,
    today: date | None = None,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> InboxLines:
    """GET /inbox/lines (inbox_lines_timed's lines)."""
    return inbox_lines_timed(conn, today=today, now=now, settings=settings)[0]


def inbox_lines_timed(
    conn: Connection,
    today: date | None = None,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> tuple[InboxLines, datetime | None]:
    """Phase 10 §7.3 (5), GET /inbox/lines: the lines and statement imports Zu prüfen's cards
    look up, from the same items GET /inbox lists (called with its arguments) and every
    possible duplicate GET /possible-duplicates lists: each item's line and import, both lines
    of each duplicate, and those lines' imports. An item's import that is no statement import
    (an exchange's) is left out, as the accounts' imports never held it."""
    items, changes_at = inbox_timed(conn, today=today, now=now, settings=settings)
    pairs = list_possible_duplicates(conn)
    pair_ids = {i for p in pairs for i in (p.transaction_id, p.other_transaction_id)}
    lines = transactions_by_id(
        conn, {item.transaction_id for item in items if item.transaction_id} | pair_ids
    )
    import_ids = {item.import_id for item in items if item.import_id} | {
        line.import_id for line in lines if line.id in pair_ids
    }
    lines_answer = InboxLines(transactions=lines, imports=imports_by_id(conn, import_ids))
    return lines_answer, changes_at


_TRANSFER_KINDS = (InboxItemKind.TRANSFER_LINK, InboxItemKind.TRANSFER_UNMATCHED)


def _lines_on_cards(conn: Connection, items: list[InboxItem]) -> list[InboxItem]:
    """Phase 6 D162 amended (5), 15 Nov 2026: the private lines' proposals that a transfer card
    lists as a candidate its button books, holding only the model's proposal: tied to the
    card's leg by an own IBAN, or a short deposit's debit on a proposed card inside the three
    banking days, never a by-amount candidate of a „Gegenbuchung fehlt“ card
    (transfers.lines_on_cards). They are answered on the card („Als Einzahlung verknüpfen“,
    „Als Übertrag buchen und verknüpfen“, or „Keine Überweisung – Zahlung anders zuordnen“),
    so they leave Zahlungen zuordnen, its „Alle N bestätigen“ groups and every count. Only a
    private line (its item names its account): a rental line is never re-booked as a transfer
    between own accounts. Without transfer cards (no `today`) nothing is hidden."""
    from .transfers import lines_on_cards  # it imports services that import this module

    cards = [item for item in items if item.kind in _TRANSFER_KINDS]
    if not cards:
        return []
    on_cards = lines_on_cards(conn, cards)
    return [
        item
        for item in items
        if item.kind is InboxItemKind.ALLOCATION_PROPOSED
        and item.account_id is not None
        and item.transaction_id in on_cards
    ]


def _lines_on_return_cards(items: list[InboxItem]) -> list[InboxItem]:
    """Phase 6 D162 amended (7), 15 Nov 2026: one decision, one place, for a returned payment
    (services.returns.lines_on_cards). A transfer card whose leg is a line of a „Rücküberweisung
    erkannt“ card leaves (the credit's „Überweisung ohne Gegenstück“ is the return card's
    question), and so does the proposal (or „Nicht zugeordnet“, a line without any answer) of the
    card's credit and of its one debit under Zahlungen zuordnen: the card's button books them,
    and „Keine Rücküberweisung – Zahlung anders zuordnen“ opens the line in the allocation
    panel. A line holding a person's answer is no proposal and is not listed there anyway."""
    from .returns import lines_on_cards  # it imports the transfer services

    named, booked = lines_on_cards(items)
    if not named:
        return []
    return [
        item
        for item in items
        if (
            item.kind in _TRANSFER_KINDS
            and item.transfer is not None
            and item.transfer.leg.id in named
        )
        or (
            item.kind in (InboxItemKind.ALLOCATION_PROPOSED, InboxItemKind.UNMATCHED)
            and item.account_id is not None
            and item.transaction_id in booked
        )
    ]


def _questionnaire_items(conn: Connection, today: date) -> list[InboxItem]:
    """One card for the previous year's questionnaire from 1 January until every slot is
    answered, when the workspace has a property bought by the end of that year or an owner.
    Never raises: a year without a questionnaire (before the first file) or a failure to
    compute the progress gives no card, so the queue always loads."""
    from .questionnaire import questionnaire_progress  # it imports the tax services

    year = today.year - 1
    has_activity = conn.execute(
        select(
            exists().where(property_table.c.purchase_date <= date(year, 12, 31))
            | exists().where(owner_table.c.id.is_not(None))
        )
    ).scalar_one()
    if not has_activity:
        return []
    try:
        progress = questionnaire_progress(conn, year)
    except (RuleError, ValueError):  # no file for the year; a file that does not validate
        return []
    if not progress.open:
        return []
    return [
        InboxItem(
            kind=InboxItemKind.QUESTIONNAIRE_OPEN,
            created_at=datetime(today.year, 1, 1, tzinfo=UTC),
            reasoning=TEXTS(
                "questionnaire", year=year, answered=progress.answered, total=progress.total
            ),
            question=TEXTS("questionnaire.question", year=year),
            tax_year=year,
        )
    ]


def _deduction_items(conn: Connection, today: date) -> list[InboxItem]:
    """Phase 11 step 4 (§12): one card per tax year with open deduction candidates, from the
    first catalogue's year to this one, counted once (services/deductions.open_counts, the
    decision rule without the estimate). Never raises: a year that cannot be read gives no
    card, so the queue always loads. Dated 1 January of the year after (or today, for this
    year), so it sorts below the payments of the day."""
    from .deductions import flag_years, open_counts  # it imports the tax services

    items = []
    for year in flag_years(today):
        try:
            count = sum((open_counts(conn, year) or {}).values())
        except (RuleError, ValueError):
            continue
        if count <= 0:
            continue
        day = date(year + 1, 1, 1) if year < today.year else date(year, 1, 1)
        items.append(
            InboxItem(
                kind=InboxItemKind.DEDUCTION_CANDIDATES,
                created_at=datetime(day.year, day.month, day.day, tzinfo=UTC),
                reasoning=TEXTS(
                    "deductions.one" if count == 1 else "deductions", year=year, count=count
                ),
                question=TEXTS("deductions.question"),
                tax_year=year,
                count=count,
            )
        )
    return items


def _proposal_items(conn: Connection) -> list[InboxItem]:
    """A failed read's card asks to read the document again or type it by hand, so it leaves
    once a later read of the same document exists, whatever that read's state (15 Nov 2026:
    a document's first read was cut off at its answer limit, its second was read and applied,
    and the card „Konnte nicht gelesen werden“ stayed). Decided on read; the failed row keeps
    its status."""
    t = proposal_table
    later = proposal_table.alias("later")
    rows = conn.execute(
        select(t).where(
            t.c.status.in_([s.value for s in _PROPOSAL_TEXTS]),
            (t.c.status != ProposalStatus.FAILED.value)
            | ~exists().where(
                later.c.document_id == t.c.document_id, later.c.created_at > t.c.created_at
            ),
        )
    )
    items = []
    for row in rows:
        kind, key = _PROPOSAL_TEXTS[ProposalStatus(row.status)]
        if kind is InboxItemKind.READ_FAILED and row.error_code == PROPOSAL_BANK_FILE_NOT_READ:
            key = "bank_file"
        if (
            kind is InboxItemKind.READ_FAILED
            and row.error_code == PROPOSAL_EXCHANGE_EXPORT_NOT_READ
        ):
            key = "exchange_export"
        reasoning, question = TEXTS(key), TEXTS(f"{key}.question")
        items.append(
            InboxItem(
                kind=kind,
                created_at=row.updated_at,
                reasoning=reasoning,
                question=question,
                document_id=row.document_id,
                proposal_id=row.id,
                error_code=row.error_code if kind is InboxItemKind.READ_FAILED else None,
            )
        )
    return items


def _listed_lines() -> Select:
    """The lines the queue may list: a reconciled import, not excluded as a duplicate, not
    the later line of an open possible duplicate (Line.open_for's conditions)."""
    t = transaction_table.c
    awaiting = exists().where(
        duplicate_table.c.other_transaction_id == t.id,
        duplicate_table.c.status == DuplicateStatus.OPEN.value,
    )
    return (
        select(t.id, t.created_at, t.account_id, account_table.c.purpose)
        .join(import_table, import_table.c.id == t.import_id)
        .join(account_table, account_table.c.id == t.account_id)
        .where(
            import_table.c.status == ImportStatus.RECONCILED.value,
            t.excluded_as_duplicate_of.is_(None),
            ~awaiting,
        )
    )


def _failed_categorize(conn: Connection) -> set[UUID]:
    """The lines whose latest categorize call (ai_call, job match) failed: an API error or an
    unusable answer, both stored with an error_code (D50). One query (DISTINCT ON)."""
    c = ai_call_table.c
    latest = (
        select(c.transaction_id, c.error_code)
        .where(c.job == AiJob.MATCH.value, c.transaction_id.is_not(None))
        .distinct(c.transaction_id)
        .order_by(c.transaction_id, c.created_at.desc(), c.id.desc())
    )
    return {row.transaction_id for row in conn.execute(latest) if row.error_code is not None}


def _allocation_items(conn: Connection) -> list[InboxItem]:
    a = allocation_table.c
    lines = conn.execute(_listed_lines()).all()
    failed = _failed_categorize(conn)
    private_ai = workspace_settings.private_ai_allowed(conn)
    current: dict[UUID, list] = {}
    for row in conn.execute(
        select(a.transaction_id, a.status, a.category, a.reasoning, a.question, a.recorded_at)
        .where(a.status != AllocationStatus.SUPERSEDED.value)
        .order_by(a.recorded_at, a.id)
    ):
        current.setdefault(row.transaction_id, []).append(row)
    items = []
    for line in lines:
        rows = current.get(line.id)
        private = line.purpose == AccountPurpose.PRIVATE.value
        if not rows:
            ai_off = line.id not in failed and private and not private_ai
            if line.id in failed:
                reasoning = TEXTS("ai_failed")
            elif ai_off:
                reasoning = TEXTS("private_no_ai")  # routing.ai_disabled (D168)
            else:
                reasoning = TEXTS("unmatched")
            items.append(
                InboxItem(
                    kind=InboxItemKind.UNMATCHED,
                    created_at=line.created_at,
                    reasoning=reasoning,
                    ai_off=ai_off,
                    question=TEXTS("unmatched.question"),
                    transaction_id=line.id,
                    account_id=line.account_id if private else None,
                )
            )
        elif rows[0].status == AllocationStatus.PROPOSED.value:
            category = AllocationCategory(rows[0].category) if len(rows) == 1 else None
            items.append(
                InboxItem(
                    kind=InboxItemKind.ALLOCATION_PROPOSED,
                    created_at=rows[0].recorded_at,
                    reasoning=rows[0].reasoning,
                    question=rows[0].question or TEXTS("proposed.question"),
                    transaction_id=line.id,
                    account_id=line.account_id if private else None,
                    category=category,
                    # a model question does not keep a line out: it is listed, ticked, with
                    # its question shown under the payee (Luis, 14 Nov 2026)
                    bulk_confirmable=private and category in BULK_CONFIRMABLE,
                )
            )
    return items


# --- POST /inbox/confirm-category -----------------------------------------------------------


def confirm_category(ctx: CommandContext, body: ConfirmCategoryBody) -> ConfirmCategoryResult:
    """„Alle bestätigen“ (phase 6 D159 amended 13 Nov 2026): the person confirms the listed
    private lines' proposals of one plain household category, each exactly as a single
    confirmation does (allocations.confirm_proposed: the rows move to confirmed by the person,
    one transaction.allocated event per line), in this one transaction. No rule is learned.

    Only the lines named in the body, never the category's other lines. A listed line whose
    proposal changed since the list was shown (confirmed or answered meanwhile, re-proposed
    in another category or split) or that no longer counts is skipped and named. A line whose
    proposal carries a model question is confirmed like the others: the list shows its
    question, and the person unticks it when the answer changes the category (Luis, 14 Nov
    2026). Refused, nothing confirmed: a category „Alle bestätigen“ does not offer
    (inbox.category_not_bulk: a tax-relevant, transfer, depot or uncategorized code, money to
    family, work costs, capital income), a line of the rental account (inbox.line_not_private),
    a line of no account of this workspace (404). Lines are locked in id order, so two
    requests never wait on each other crosswise."""
    if body.category not in BULK_CONFIRMABLE:
        raise RuleViolationError([BULK_CATEGORY_REFUSED], "this category is confirmed line by line")
    confirmed = 0
    skipped = []
    for transaction_id in sorted(set(body.transaction_ids)):
        line = matching.load_line(ctx.conn, transaction_id, lock=True)
        if line is None:
            raise NotFoundError(EntityType.TRANSACTION, transaction_id)
        if not line.private:
            raise RuleViolationError([BULK_NOT_PRIVATE], "only private lines are confirmed so")
        reason = _bulk_skip(line, body.category)
        if reason is not None:
            skipped.append(ConfirmCategorySkip(transaction_id=transaction_id, reason=reason))
            continue
        allocations.confirm_proposed(ctx, transaction_id)
        confirmed += 1
    return ConfirmCategoryResult(confirmed=confirmed, skipped=skipped)


def _bulk_skip(line: matching.Line, category: AllocationCategory) -> str | None:
    """Why a listed line is not confirmed with the others, or None (the inbox's
    bulk_confirmable, read again under the line's lock). A model question is not a reason:
    the list shows it beside the line."""
    if line.excluded or line.awaiting_duplicate:
        return "not_open"
    if line.import_status is not ImportStatus.RECONCILED:
        return "not_open"
    if not line.current or not line.waiting:
        return "not_waiting"
    if len(line.current) != 1:
        return "split"
    (row,) = line.current
    if row.category is not category:
        return "category_changed"
    return None  # a question is no reason to skip: the list showed it (14 Nov 2026)


# --- POST /inbox/ai-retry ----------------------------------------------------------------


def request_ai_suggestions(ctx: CommandContext, *, ai_enabled: bool) -> AiRetryResult:
    """Queue match_transaction for every line the queue lists as unmatched (no current rows),
    in this transaction; returns how many (D50). The job runs the whole order again, the model
    last, so a line a rule or matcher now books costs no call. A line already queued gets a
    second job, which is harmless: the first one's rows close it (Line.open_for). A private
    line is held back and counted while `ai_private_accounts` is off (D168), so the screen can
    say why nothing was sent. Refused with ai.disabled when HAUSBUCH_AI_ENABLED is off, since
    the job would then never call the model.
    Writes no event: nothing is recorded but the jobs, and each model call gets its ai_call
    row (as _on_reconciled queues match_import without an event)."""
    if not ai_enabled:
        raise RuleViolationError([AI_DISABLED], "the AI layer is switched off on the server")
    a = allocation_table.c
    t = transaction_table.c
    has_rows = exists().where(
        a.transaction_id == t.id, a.status != AllocationStatus.SUPERSEDED.value
    )
    listed = _listed_lines().where(~has_rows)
    held_back = 0
    if not workspace_settings.private_ai_allowed(ctx.conn):  # D168: the model may not see them
        is_private = account_table.c.purpose == AccountPurpose.PRIVATE.value
        held_back = len(ctx.conn.execute(listed.where(is_private)).all())
        listed = listed.where(~is_private)
    ids = list(ctx.conn.execute(listed.order_by(t.booking_date, t.id)).scalars())
    for transaction_id in ids:
        enqueue.enqueue_match_transaction(
            ctx.conn, workspace_id=ctx.workspace_id, transaction_id=transaction_id
        )
    return AiRetryResult(queued=len(ids), private_held_back=held_back)
