"""The model flag's gate (docs/phases/phase-11.md §6.2, §7, D676, D677, D684). Pure, no I/O.

What the job may send: the private-account debits of the year that code skips for none of
its reasons and found nothing in (`matchers.model_lines`: never a rental-account line, never
a line in a never code, a D293 or D401 code, below `min_amount` or a credit; never a line a
live decision names), less the transactions `deduction_scan` lists for this catalogue version
(`due`). One entry per bank transaction (a split of one transaction into two eligible lines is
one entry with their sum), because the scan mark is the transaction's. The texts sent are the
transaction's, so a transaction goes whole or not at all (step 3 review, F2, F6): not when one
of its private parts is in a never code or code found a candidate in one of its parts (a part
below min_amount, a credit part or a D293/D401 part blocks nothing). Whether the consent
switch and the provider let them go is the caller's: otherwise they are only counted (held
back).

What the job sends per line (`request_line`): exactly the fields D168 allows for categorising
a private line, as FlagRequestLine names them: the payee, the purpose and the booking text
(the caller scrubs IBANs and every tenant's name from them first, as the household categorise
request does), the amount, the booking day, the account's kind (never its label or its
owner) and the line's confirmed household code. The catalogue's `model_flag` kinds go with
them, one hint each (`flag_data`).

What code keeps of the answer (`read_flags`, `keep_flags`): an answer whose kind is not a
`model_flag` kind of the catalogue, whose `cited_text` is not found in the line's own texts as
sent (rules/quote_check.normalized: case, whitespace and dashes folded, nothing else
forgiven), whose reason is empty, or whose confidence is under `flag_min_confidence`, is
dropped; so is a quote shorter than QUOTE_MIN characters. A reason that names an amount, a
percentage or a currency (FIGURE) keeps the flag and loses the model's text: the card shows
the catalogue's own wording (step 3 review, F5). An answer that is not `{"flags": [...]}`, or
one of whose entries is not a valid entry, is malformed (`read_flags` raises ValueError; the
job counts an attempt, D684 amended). Every other key of an answer (an amount, a share, a
form line) is dropped by FlagAnswer, so no figure ever comes from the model (D676): the
candidate's amount is the line's, the decision rule's figures are code's.

A kept flag is stored as an open candidate (`found_by: model`) keyed like code's line
candidates (`matchers.candidate_key` of year, kind and `tx:<transaction>`), and rebuilt on
every read from its stored row and its line (`model_found`), since code does not find it
again. A line code now finds (a re-booking into a code a matcher reads) is code's candidate;
the stored row's decision still follows the line (D679 (6)).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import UUID

from pydantic import ValidationError

from hausbuch.rules.quote_check import normalized
from hausbuch.rules.tax.anlage_n._base import ZERO, cents
from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.deductions import (
    DeductionCandidate,
    DeductionCatalogue,
    DeductionKind,
    FinderLine,
    FlagAnswer,
    FlagRequestLine,
    Found,
    FoundBy,
)
from hausbuch.schemas.enums import AccountPurpose

from .matchers import (
    OWNED_ELSEWHERE,
    CompanyPayeeIndex,
    _only_owner,
    _skipped,
    candidate_key,
    company_payee_index,
    model_lines,
    prefill,
)

# General multi-purpose retail stores stay per-transaction so a private purchase can be
# dismissed without dismissing a work purchase at the same merchant.
SEPARATE_RETAIL_CODES = frozenset(
    {
        AllocationCategory.HH_ONLINE_SHOPPING,
        AllocationCategory.HH_ELECTRONICS,
        AllocationCategory.HH_HOME,
        AllocationCategory.HH_BOOKS_MEDIA,
    }
)
_SEPARATE_RETAIL_CODES = SEPARATE_RETAIL_CODES

FLAG_BATCH = 50  # lines per request (§6.2)
REASON_MAX = 200  # characters of the model's reason kept
CITED_MAX = 120  # characters of the cited text kept
# Rate is below 1 (numeric(7,6)); a model's „1.0“ is kept as the highest value Rate holds.
_TOP_CONFIDENCE = Decimal("0.999999")
TEXT_FIELDS = ("counterparty_name", "purpose", "booking_text")
QUOTE_MIN = 4  # characters a cited_text has at least (step 3 review)
FLAG_ATTEMPTS = 3  # failed attempts after which a line is marked unreadable (D684 amended)
# An amount, a percentage or a currency in the model's reason (D676: no figure from the model;
# the eval's „no figure“ bar uses the same pattern on the raw reason).
FIGURE = re.compile(r"\d+[.,]\d{2}\b|\d\s*%|€|\bEUR\b|\bEuro\b")


@dataclass(frozen=True)
class DueLine:
    """One bank transaction the model may look at: its eligible lines (allocations), in the
    order of their allocation ids."""

    transaction_id: UUID
    lines: tuple[FinderLine, ...]

    @property
    def first(self) -> FinderLine:
        return self.lines[0]

    @property
    def amount(self) -> Decimal:
        return sum((x.amount for x in self.lines), ZERO)


def due(
    tax_year: int,
    catalogue: DeductionCatalogue,
    lines: Sequence[FinderLine],
    found: Sequence[Found],
    decided: frozenset[UUID],
    scanned: Iterable[UUID],
) -> list[DueLine]:
    """The transactions the model may look at for `tax_year` that it has not seen for this
    catalogue version (`scanned`: the transactions deduction_scan lists for it), in booking
    order."""
    seen = set(scanned)
    # A transaction goes whole or not at all (the module docstring): one with a part in a
    # never code or a part a candidate names (code's, the model's rebuilt one, a document's)
    # is not sent.
    taken = {a for f in found for a in f.allocation_ids}
    blocked = {
        x.transaction_id
        for x in lines
        if x.account_purpose is AccountPurpose.PRIVATE
        and (x.category in catalogue.never_codes or x.allocation_id in taken)
    }
    groups: dict[UUID, list[FinderLine]] = {}
    for x in model_lines(tax_year, catalogue, lines, found, decided):
        if x.transaction_id not in seen and x.transaction_id not in blocked:
            groups.setdefault(x.transaction_id, []).append(x)
    out = [
        DueLine(tx, tuple(sorted(members, key=lambda x: str(x.allocation_id))))
        for tx, members in groups.items()
    ]
    return sorted(out, key=lambda d: (d.first.booking_date, str(d.transaction_id)))


def batches(
    lines: Sequence[DueLine], retried: Iterable[UUID], size: int = FLAG_BATCH
) -> list[list[DueLine]]:
    """The calls for `lines`: each line that already failed an attempt for this catalogue
    version (`retried`) alone, first, so only a line the model cannot read ever reaches
    `unreadable` (D684 amended, step 3 review); the others in batches of `size`, in order."""
    again = set(retried)
    alone = [[x] for x in lines if x.transaction_id in again]
    fresh = [x for x in lines if x.transaction_id not in again]
    return alone + [fresh[i : i + size] for i in range(0, len(fresh), size)]


def request_line(number: int, line: DueLine, texts: dict[str, str | None]) -> FlagRequestLine:
    """The line as the request carries it (the module docstring). `texts`: the payee,
    purpose and booking text, already scrubbed by the caller. The code is the one of the
    transaction's largest part."""
    largest = max(line.lines, key=lambda x: (abs(x.amount), str(x.allocation_id)))
    return FlagRequestLine(
        line=number,
        counterparty_name=texts.get("counterparty_name") or None,
        purpose=texts.get("purpose") or None,
        booking_text=texts.get("booking_text") or None,
        amount=line.amount,
        booking_date=line.first.booking_date,
        account_kind=line.first.account_kind,
        category=largest.category,
    )


def flag_kinds(catalogue: DeductionCatalogue) -> list[DeductionKind]:
    """The kinds the model may name, in the catalogue's order."""
    return [k for k in catalogue.kinds if k.model_flag]


def flag_data(catalogue: DeductionCatalogue, sent: Sequence[FlagRequestLine]) -> dict[str, Any]:
    """The request's data: the kinds with their one-line hints, then the lines."""
    return {
        "kinds": [{"key": k.key, "hint": k.model_hint_de} for k in flag_kinds(catalogue)],
        "lines": [x.model_dump(mode="json") for x in sent],
    }


def _confidence(value: Any) -> Any:
    """A number or a string as Rate takes it (a decimal string below 1); anything else as it
    came, for FlagAnswer to refuse."""
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return value
    try:
        number = Decimal(str(value).strip())
    except InvalidOperation:
        return value
    if not number.is_finite() or number < 0:
        return value
    return format(min(number, _TOP_CONFIDENCE).quantize(Decimal("0.000001")), "f")


def read_flags(text: str) -> list[FlagAnswer]:
    """The answers of one response, each as FlagAnswer (unknown keys dropped). ValueError when
    the response is not the object the response format defines or one of its entries is not a
    valid entry (malformed: the job counts an attempt, D684 amended)."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("unparsable") from exc
    if not isinstance(data, dict) or not isinstance(data.get("flags"), list):
        raise ValueError("no flags list")
    out: list[FlagAnswer] = []
    for item in data["flags"]:
        if not isinstance(item, dict):
            raise ValueError("an entry is not an object")
        item = dict(item)
        if "confidence" in item:
            item["confidence"] = _confidence(item["confidence"])
        if isinstance(item.get("kind"), str) and item["kind"].strip().lower() in ("", "none"):
            item["kind"] = None
        try:
            out.append(FlagAnswer.model_validate(item))
        except ValidationError as exc:
            raise ValueError("an entry is not valid") from exc
    return out


@dataclass(frozen=True)
class KeptFlag:
    line: int
    kind: str
    # {text, cited_text, confidence}, `text` left out when the model's reason names a figure;
    # the caller adds provenance_id
    reason: dict[str, str]


def quoted(cited: str | None, line: FlagRequestLine) -> bool:
    """Whether `cited` (at least QUOTE_MIN characters) is found in one of the line's texts as
    sent (rules/quote_check)."""
    needle = normalized(cited or "")
    if len(needle) < QUOTE_MIN:
        return False
    return any(
        needle in normalized(text)
        for text in (getattr(line, f) for f in TEXT_FIELDS)
        if text is not None
    )


def keep_flags(
    answers: Sequence[FlagAnswer], sent: Sequence[FlagRequestLine], catalogue: DeductionCatalogue
) -> list[KeptFlag]:
    """The answers code keeps (the module docstring), at most one per line (the first kept)."""
    kinds = {k.key for k in flag_kinds(catalogue)}
    by_number = {x.line: x for x in sent}
    kept: dict[int, KeptFlag] = {}
    for answer in answers:
        line = by_number.get(answer.line)
        if line is None or answer.line in kept or answer.kind not in kinds:
            continue
        if answer.confidence is None or answer.confidence < catalogue.flag_min_confidence:
            continue
        full = " ".join((answer.reason_de or "").split())
        if not full or not quoted(answer.cited_text, line):
            continue
        assert answer.cited_text is not None and answer.kind is not None
        reason = {
            "cited_text": " ".join(answer.cited_text.split())[:CITED_MAX],
            "confidence": format(answer.confidence.normalize(), "f"),
        }
        if not FIGURE.search(full):  # a figure: the flag stays, the model's words go (F5)
            reason = {"text": full[:REASON_MAX]} | reason
        kept[answer.line] = KeptFlag(line=answer.line, kind=answer.kind, reason=reason)
    return [kept[n] for n in sorted(kept)]


def flag_key(tax_year: int, kind: str, transaction_id: UUID) -> UUID:
    """A model candidate's key: a line candidate's (matchers.find's `tx:` subject)."""
    return candidate_key(tax_year, kind, f"tx:{transaction_id}")


def _grouped_found(
    tax_year: int,
    found_by: FoundBy,
    kinds: dict[str, DeductionKind],
    members: dict[UUID, list[FinderLine]],
    rows: Sequence[DeductionCandidate],
    found: Sequence[Found],
    stored: dict[UUID, DeductionCandidate],
    decided: frozenset[UUID] | None = None,
    *,
    payee_index: CompanyPayeeIndex,
    live_groups: Sequence[DeductionCandidate] | None = None,
) -> list[Found]:
    """Rebuild model/manual candidates from their stored per-transaction rows, grouping
    non-retail recurring companies by (deduction_key, canonical_payee_key, owner_or_joint) while
    preserving individual tx: decisions and keeping multi-purpose retail stores separate."""
    taken = {t for f in found for t in f.transaction_ids}
    taken |= {f.transaction_id for f in found if f.transaction_id is not None}
    live_decided = (
        decided
        if decided is not None
        else frozenset(
            r.transaction_id
            for r in stored.values()
            if r.transaction_id is not None and r.status in ("confirmed", "linked", "dismissed")
        )
    )
    active_groups: Sequence[DeductionCandidate] = (
        live_groups
        if live_groups is not None
        else [
            r
            for r in stored.values()
            if r.group_key is not None and r.status in ("confirmed", "linked", "dismissed")
        ]
    )
    groups: dict[tuple[str, str, bool], list[tuple[DeductionCandidate, list[FinderLine]]]] = {}
    for row in rows:
        tx = row.transaction_id
        kind = kinds.get(row.deduction_key)
        parts = members.get(tx) if tx is not None else None
        if tx is None or tx in taken or kind is None or not parts:
            continue
        taken.add(tx)
        parts = sorted(parts, key=lambda x: str(x.allocation_id))
        if -sum((x.amount for x in parts), ZERO) <= 0:
            continue
        first = parts[0]
        owner = _only_owner(parts)
        owner_tag = str(owner) if owner is not None else "joint"
        pk = payee_index.resolve(first.payee, first.purpose, kind.key, owner_tag, active_groups)
        separate_retail = any(p.category in _SEPARATE_RETAIL_CODES for p in parts)
        if (
            tx in live_decided
            or separate_retail
            or not pk
            or kind.target.kind == "household_services"
        ):
            subject = f"tx:{tx}"
            is_line = True
        else:
            subject = f"payee:{pk}:{owner_tag}"
            is_line = False
        groups.setdefault((kind.key, subject, is_line), []).append((row, parts))

    out: list[Found] = []
    for (kind_key, subject, is_line), entries in groups.items():
        kind = kinds[kind_key]
        all_parts = sorted(
            (p for _, parts in entries for p in parts),
            key=lambda x: (x.booking_date, str(x.allocation_id)),
        )
        paid = -sum((x.amount for x in all_parts), ZERO)
        if paid <= 0:
            continue
        first = all_parts[0]
        newest = max((r for r, _ in entries), key=lambda r: (r.recorded_at, str(r.id)))
        key = newest.candidate_key if is_line else candidate_key(tax_year, kind.key, subject)
        props = sorted({x.property_id for x in all_parts if x.property_id}, key=str)
        out.append(
            Found(
                key=key,
                deduction_key=kind.key,
                tax_year=tax_year,
                found_by=found_by,
                transaction_id=first.transaction_id if is_line else None,
                allocation_id=first.allocation_id if is_line else None,
                group_key=None if is_line else subject,
                allocation_ids=[x.allocation_id for x in all_parts],
                transaction_ids=[x.transaction_id for x in all_parts],
                owner_id=_only_owner(all_parts) if kind.scope == "owner" else None,
                property_id=props[0] if len(props) == 1 else None,
                payee=first.payee,
                paid=cents(paid),
                first_date=first.booking_date,
                reason=dict(newest.reason),
                value=None
                if kind.target.action is not None
                else prefill(kind, all_parts, key, paid),
                document_ids=sorted({x.document_id for x in all_parts if x.document_id}, key=str),
            )
        )
    return sorted(out, key=lambda f: (f.first_date, str(f.key)))


def model_found(
    tax_year: int,
    catalogue: DeductionCatalogue,
    lines: Sequence[FinderLine],
    found: Sequence[Found],
    stored: dict[UUID, DeductionCandidate],
    decided: frozenset[UUID] | None = None,
    *,
    live_groups: Sequence[DeductionCandidate] | None = None,
    payee_index: CompanyPayeeIndex | None = None,
) -> list[Found]:
    """The year's model candidates, rebuilt from their stored rows (`found_by: model`) and
    their bank lines as they are booked now: the line's current private debits that code
    neither skips nor found. A line code now finds, or whose kind the catalogue no longer
    lets the model name, gives none (its decision still follows the line, D679 (6))."""
    members: dict[UUID, list[FinderLine]] = {}
    for x in lines:
        if (
            x.booking_date.year == tax_year
            and x.account_purpose is AccountPurpose.PRIVATE
            and not _skipped(x, catalogue)
        ):
            members.setdefault(x.transaction_id, []).append(x)
    kinds = {k.key: k for k in flag_kinds(catalogue)}
    rows = sorted(
        (
            r
            for r in stored.values()
            if r.found_by == "model" and r.transaction_id is not None and r.tax_year == tax_year
        ),
        key=lambda r: (r.recorded_at, str(r.id)),
        reverse=True,  # the newest row of a line first
    )
    pk_index = (
        company_payee_index([x for x in lines if x.booking_date.year == tax_year], catalogue)
        if payee_index is None
        else payee_index
    )
    return _grouped_found(
        tax_year,
        "model",
        kinds,
        members,
        rows,
        found,
        stored,
        decided,
        payee_index=pk_index,
        live_groups=live_groups,
    )


def manual_found(
    tax_year: int,
    catalogue: DeductionCatalogue,
    lines: Sequence[FinderLine],
    found: Sequence[Found],
    stored: dict[UUID, DeductionCandidate],
    decided: frozenset[UUID] | None = None,
    *,
    live_groups: Sequence[DeductionCandidate] | None = None,
    payee_index: CompanyPayeeIndex | None = None,
) -> list[Found]:
    """Private debits a person manually marked as deductible (`found_by == 'rule'` with
    `reason['code'] == 'deduction.manual'`), rebuilt from their current allocations even when
    they would be skipped by the automatic floor or category rules."""
    members: dict[UUID, list[FinderLine]] = {}
    for x in lines:
        if (
            x.booking_date.year == tax_year
            and x.account_purpose is AccountPurpose.PRIVATE
            and x.amount < 0
            and x.category not in catalogue.never_codes
            and x.category not in OWNED_ELSEWHERE
        ):
            members.setdefault(x.transaction_id, []).append(x)
    kinds = {k.key: k for k in catalogue.kinds}
    rows = sorted(
        (
            r
            for r in stored.values()
            if r.found_by == "rule"
            and r.reason.get("code") == "deduction.manual"
            and r.transaction_id is not None
            and r.tax_year == tax_year
        ),
        key=lambda r: (r.recorded_at, str(r.id)),
        reverse=True,
    )
    pk_index = (
        company_payee_index([x for x in lines if x.booking_date.year == tax_year], catalogue)
        if payee_index is None
        else payee_index
    )
    return _grouped_found(
        tax_year,
        "rule",
        kinds,
        members,
        rows,
        found,
        stored,
        decided,
        payee_index=pk_index,
        live_groups=live_groups,
    )


def merge_grouped(
    tax_year: int,
    catalogue: DeductionCatalogue,
    lines: Sequence[FinderLine],
    found: Sequence[Found],
) -> list[Found]:
    """Merge grouped candidates that share a key across matchers, model_found and
    manual_found (e.g. one payment booked as hh_software and another as hh_other)."""
    by_alloc = {x.allocation_id: x for x in lines if x.booking_date.year == tax_year}
    by_key: dict[UUID, list[Found]] = {}
    for item in found:
        if item.group_key is not None:
            by_key.setdefault(item.key, []).append(item)

    out: list[Found] = []
    emitted: set[UUID] = set()
    for item in found:
        if item.group_key is None:
            out.append(item)
            continue
        if item.key in emitted:
            continue
        emitted.add(item.key)
        items = by_key[item.key]

        def _has_debit(entry: Found) -> bool:
            return any(aid in by_alloc and by_alloc[aid].amount < 0 for aid in entry.allocation_ids)

        primary = next(
            (
                x
                for x in items
                if _has_debit(x)
                and x.found_by == "rule"
                and x.reason.get("code") != "deduction.manual"
            ),
            next(
                (x for x in items if _has_debit(x) and x.found_by == "rule"),
                next(
                    (x for x in items if _has_debit(x)),
                    next(
                        (
                            x
                            for x in items
                            if x.found_by == "rule" and x.reason.get("code") != "deduction.manual"
                        ),
                        next((x for x in items if x.found_by == "rule"), items[0]),
                    ),
                ),
            ),
        )
        seen_allocs: set[UUID] = set()
        alloc_ids: list[UUID] = []
        for entry in items:
            for aid in entry.allocation_ids:
                if aid not in seen_allocs:
                    seen_allocs.add(aid)
                    alloc_ids.append(aid)
        parts = sorted(
            (by_alloc[aid] for aid in alloc_ids if aid in by_alloc),
            key=lambda x: (x.booking_date, str(x.allocation_id)),
        )
        if not parts:
            if primary.paid > 0:
                out.append(primary)
            continue
        paid = -sum((x.amount for x in parts), ZERO)
        debits = [x for x in parts if x.amount < 0]
        if paid <= 0 or not debits:
            continue
        if len(items) == 1:
            out.append(items[0])
            continue
        kind = catalogue.kind(primary.deduction_key)
        first = debits[0]
        props = sorted(
            {entry.property_id for entry in items if entry.property_id is not None}
            | {x.property_id for x in parts if x.property_id},
            key=str,
        )
        value = None
        if kind.target.action is None:
            value = dict(primary.value or {}) | prefill(kind, debits, primary.key, paid)
        docs = sorted(
            {d for entry in items for d in entry.document_ids}
            | {x.document_id for x in parts if x.document_id},
            key=str,
        )
        out.append(
            primary.model_copy(
                update={
                    "allocation_ids": [x.allocation_id for x in parts],
                    "transaction_ids": [x.transaction_id for x in parts],
                    "owner_id": _only_owner(parts) if kind.scope == "owner" else None,
                    "property_id": props[0] if len(props) == 1 else None,
                    "payee": first.payee,
                    "paid": cents(paid),
                    "first_date": first.booking_date,
                    "value": value,
                    "document_ids": docs,
                }
            )
        )
    return out
