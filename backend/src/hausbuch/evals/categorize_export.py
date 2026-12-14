"""The household's real lines as a categorisation case file (phase 10 §7.59, D672), for
`hausbuch evals categorize-export`. Read-only. The file holds real bank lines (minimised as the
app sends them to the model: no IBAN beyond its last four characters, no tenant name), so it
lives outside the repository (~/hausbuch-samples/categorize/), never in it.

Which category counts as the truth (most stored categories were proposed by Claude in
November, so scoring against all of them would favour Claude by construction). A line counts
only when its current allocation set (the rows not superseded) is confirmed, books one
category in one or more parts, and that category is one the line's request offers (a retired
code such as hh_subscriptions, a depot or a card code is never asked of the model). Then:

- tier `person`, the main truth: the set's method is `user` and a person confirmed it
  (confirmed_by set), and the category differs from the last model answer the line had, or the
  line never had one. Origin `typed` (no model answer before: a rule, a matcher or nothing had
  proposed) or `changed_ai` (the model's answer was overruled). changed_ai lines are by
  construction the lines the earlier model got wrong, so they weigh against that model; the
  runner scores the two origins apart.
- tier `confirmed_ai`, weaker: the set's method is `llm` and a person confirmed it as proposed
  (origin `confirmed_ai`), or the set's method is `user` with the category of the model's last
  answer (origin `kept_ai`: a person re-saved the model's category, changing a period or a
  split).

Never counted: proposed sets, model sets confirmed by no person (auto-confirmed), sets of a rule
or a matcher (no person chose them for this line), split sets of two categories, lines merged
away as duplicates, an exchange's or a wallet's lines (booked by code), transfers between the
household's own accounts (internal_transfer_*: booked by the transfer matcher or a person's link
or button, D162, and a cold model cannot know which accounts the app holds), and private lines
while the workspace does not allow private lines to reach the model (D168): the eval sends these
lines to a provider.

Each tier is capped at `limit` lines, spread over categories: round robin over the categories,
within one in a fixed pseudo-random order (the SHA-256 of the line's id), at most `per_payee`
lines of one payee name, so a run is not 40 Netflix payments. The input of each line is built by
the job's own builders (categorize_input, household_categorize_input); `similar`, the payee's
earlier confirmed answers, is kept beside it, since a later line may carry the very category
scored against.
"""

import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, select

from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import ai_call as ai_call_table
from hausbuch.db.tables import allocation as allocation_table
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.rules.household.taxonomy import TRANSFER_CODES
from hausbuch.schemas.allocation import AllocationCategory, AllocationMethod
from hausbuch.schemas.enums import AccountKind, AccountPurpose, AllocationStatus

from .categorize import (
    CONFIRMED_AI,
    FORMAT,
    PERSON,
    PRIVATE,
    PRIVATE_CODES,
    RENTAL,
    RENTAL_CODES,
)

DEFAULT_EXPORT_LIMIT = 200  # per tier (about 35 ms a line on the dev box: the job's own builders)
DEFAULT_PER_PAYEE = 3

# An exchange's or a wallet's rows are read from its own files and booked by code (phase 6,
# phase 7), never asked of the model.
_NOT_ASKED_KINDS = frozenset({AccountKind.EXCHANGE.value, AccountKind.WALLET.value})
_LLM = AllocationMethod.LLM.value
_USER = AllocationMethod.USER.value
_CONFIRMED = AllocationStatus.CONFIRMED.value
_SUPERSEDED = AllocationStatus.SUPERSEDED.value


@dataclass
class ExportCounts:
    """Per tier the lines found and written, and per reason the lines left out."""

    found: Counter = field(default_factory=Counter)
    written: Counter = field(default_factory=Counter)
    left_out: Counter = field(default_factory=Counter)


@dataclass(frozen=True)
class _Candidate:
    transaction_id: UUID
    account: str
    category: AllocationCategory
    tier: str
    origin: str
    payee: str
    proposer: str | None


def _current_sets(conn: Connection) -> dict[UUID, list[Any]]:
    a, t = allocation_table.c, transaction_table.c
    rows = conn.execute(
        select(
            a.transaction_id,
            a.category,
            a.method,
            a.status,
            a.confirmed_by,
            ai_call_table.c.model,
            t.counterparty_name,
            account_table.c.purpose,
            account_table.c.kind,
        )
        .join(transaction_table, transaction_table.c.id == a.transaction_id)
        .join(account_table, account_table.c.id == t.account_id)
        .outerjoin(ai_call_table, ai_call_table.c.id == a.ai_call_id)
        .where(a.status != _SUPERSEDED, t.excluded_as_duplicate_of.is_(None))
    ).all()
    sets: dict[UUID, list[Any]] = defaultdict(list)
    for row in rows:
        sets[row.transaction_id].append(row)
    return sets


def _last_model_answers(conn: Connection) -> dict[UUID, tuple[set[str], str | None]]:
    """Per line the categories of its last superseded model set, and that set's model."""
    a = allocation_table.c
    rows = conn.execute(
        select(a.transaction_id, a.category, a.recorded_at, ai_call_table.c.model)
        .outerjoin(ai_call_table, ai_call_table.c.id == a.ai_call_id)
        .where(a.method == _LLM, a.status == _SUPERSEDED)
    ).all()
    latest: dict[UUID, Any] = {}
    found: dict[UUID, tuple[set[str], str | None]] = {}
    for row in rows:
        seen = latest.get(row.transaction_id)
        if seen is None or row.recorded_at > seen:
            latest[row.transaction_id] = row.recorded_at
            found[row.transaction_id] = ({row.category}, row.model)
        elif row.recorded_at == seen:
            found[row.transaction_id][0].add(row.category)
    return found


def _classify(
    rows: Sequence[Any], earlier: tuple[set[str], str | None] | None, counts: ExportCounts
) -> tuple[str, str, str | None] | None:
    """(tier, origin, proposer) of one line's current set, or None (counted as left out)."""
    if any(r.status != _CONFIRMED for r in rows):
        counts.left_out["proposed"] += 1
        return None
    categories = {r.category for r in rows}
    methods = {r.method for r in rows}
    if len(categories) > 1:
        counts.left_out["split_over_categories"] += 1
        return None
    if methods == {_LLM}:
        if any(r.confirmed_by is None for r in rows):
            counts.left_out["auto_confirmed"] += 1
            return None
        return CONFIRMED_AI, "confirmed_ai", rows[0].model
    if methods != {_USER}:
        counts.left_out["rule_or_matcher"] += 1
        return None
    if any(r.confirmed_by is None for r in rows):
        counts.left_out["no_person"] += 1
        return None
    if earlier is None:
        return PERSON, "typed", None
    model_categories, model = earlier
    if categories <= model_categories:
        return CONFIRMED_AI, "kept_ai", model
    return PERSON, "changed_ai", model


def _spread(candidates: list[_Candidate], limit: int, per_payee: int) -> list[_Candidate]:
    """Round robin over the categories, each in the SHA-256 order of its lines' ids, at most
    `per_payee` lines of one payee name."""
    by_category: dict[str, list[_Candidate]] = defaultdict(list)
    for c in sorted(candidates, key=lambda c: hashlib.sha256(c.transaction_id.bytes).digest()):
        by_category[c.category.value].append(c)
    queues = [by_category[k] for k in sorted(by_category)]
    taken: list[_Candidate] = []
    payees: Counter = Counter()
    while len(taken) < limit and any(queues):
        for queue in queues:
            while queue:
                c = queue.pop(0)
                if c.payee and payees[c.payee] >= per_payee:
                    continue
                payees[c.payee] += 1
                taken.append(c)
                break
            if len(taken) >= limit:
                break
    return taken


def _jsonable(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def _case(conn: Connection, c: _Candidate) -> dict[str, Any] | None:
    from hausbuch.jobs.matching import _payload
    from hausbuch.services import matching

    line = matching.load_line(conn, c.transaction_id)
    if line is None:  # unreachable: read in the same transaction
        return None
    if line.private:
        data = matching.household_categorize_input(conn, line)
    else:
        data = matching.categorize_input(conn, line)
    payload = _jsonable(_payload(data))  # type: ignore[arg-type]
    similar = payload.pop("similar")
    return {
        "id": str(c.transaction_id),
        "account": c.account,
        "tier": c.tier,
        "origin": c.origin,
        "expected": c.category.value,
        "proposer": c.proposer,
        "input": payload,
        "similar": similar,
    }


def export_cases(
    conn: Connection,
    *,
    limit: int = DEFAULT_EXPORT_LIMIT,
    per_payee: int = DEFAULT_PER_PAYEE,
    now: datetime | None = None,
) -> tuple[dict[str, Any], ExportCounts]:
    """The workspace's lines with a person's category as a case file (the module's rule), and
    the counts. Reads only; run it in the workspace's transaction."""
    from hausbuch.services.workspace_settings import private_ai_allowed

    counts = ExportCounts()
    private_allowed = private_ai_allowed(conn)
    earlier = _last_model_answers(conn)
    candidates: dict[str, list[_Candidate]] = defaultdict(list)
    for tx, rows in _current_sets(conn).items():
        purpose = rows[0].purpose
        if (
            purpose not in (AccountPurpose.RENTAL.value, AccountPurpose.PRIVATE.value)
            or rows[0].kind in _NOT_ASKED_KINDS
        ):
            counts.left_out["other_account"] += 1
            continue
        account = PRIVATE if purpose == AccountPurpose.PRIVATE.value else RENTAL
        found = _classify(rows, earlier.get(tx), counts)
        if found is None:
            continue
        category = AllocationCategory(rows[0].category)
        if category not in (PRIVATE_CODES if account == PRIVATE else RENTAL_CODES):
            counts.left_out["code_not_asked_of_the_model"] += 1
            continue
        if category in TRANSFER_CODES:
            counts.left_out["own_account_transfer"] += 1
            continue
        if account == PRIVATE and not private_allowed:
            counts.left_out["private_lines_not_allowed_to_the_model"] += 1
            continue
        tier, origin, proposer = found
        payee = (rows[0].counterparty_name or "").strip().lower()
        candidates[tier].append(_Candidate(tx, account, category, tier, origin, payee, proposer))
    cases = []
    for tier in (PERSON, CONFIRMED_AI):
        counts.found[tier] = len(candidates[tier])
        for c in _spread(candidates[tier], limit, per_payee):
            case = _case(conn, c)
            if case is not None:
                cases.append(case)
                counts.written[tier] += 1
    data = {
        "format": FORMAT,
        "source": "export",
        "exported_at": (now or datetime.now(UTC)).isoformat(timespec="seconds"),
        "counts": {
            "found": dict(counts.found),
            "written": dict(counts.written),
            "left_out": dict(counts.left_out),
        },
        "cases": cases,
    }
    return data, counts
