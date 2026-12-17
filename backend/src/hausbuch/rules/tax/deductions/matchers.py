"""The code finder of phase 11 (docs/phases/phase-11.md §6.1, §6.4, D676, D679). Pure, no I/O,
Decimal throughout; nothing is written here.

Input: the year's confirmed allocations of every account (`FinderLine`: payee, purpose, code,
the account's purpose and owners, the counterparty IBAN's key), already narrowed by the
service to lines not marked as a duplicate. Output: the candidates (`Found`), each with a
stable key (`candidate_key`), its reason code and the value code can pre-fill. Whether a
candidate is shown, covered or ready is rules/tax/deductions/decide.py's.

Private accounts (§6.1), in order:

1. Skipped: credits, lines under the catalogue's `min_amount`, the catalogue's `never_codes`,
   and the codes D293 and D401 own (a household code whose taxonomy row proposes a donation,
   childcare, §35a, a wage replacement or a business trip): those lines are already proposed
   by rules/tax/booked_inputs.py and the trips (D679 (1)), so they are never a candidate.
2. A line takes the first kind it matches, by the strength of the signal: a `sum_per_year`
   signal, then a strong one, then a known rental payee, then a weak one from its
   `min_amount` on (below it the line is left to the model, step 3). Ties go to the
   catalogue's order.
3. Grouping: a `sum_per_year` kind is one candidate per owner and year (telecom); a
   `per_payee` signal one per payee (rules/matching.payee_key) and owner and year (an
   insurer's premiums); every other one is one per bank transaction (a split of one
   transaction into two lines of the same kind is one candidate).
4. A known rental payee is the payee of a confirmed rental-account debit in a category the
   Anlage V counts (deductible or capitalized, or undecided other than other_expense and
   uncategorized): the same counterparty IBAN key, or the same payee by
   rules/matching.same_payee.

The rental account (§6.4): only the signals marked `account: rental` run there, so a line
the Anlage V already counts by its category is never a candidate.

The key of a line's candidate is built from its transaction, not its allocation: a
re-booking supersedes the allocation and books a new one, and a dismissal must survive it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from functools import cache
from uuid import NAMESPACE_URL, UUID, uuid5

from hausbuch.rules.categories import tax_treatment
from hausbuch.rules.household.taxonomy import TAXONOMY
from hausbuch.rules.matching import payee_key, same_payee, shared_iban
from hausbuch.rules.tax.anlage_n._base import ZERO, cents
from hausbuch.rules.tax.booked_inputs import PROPOSING_CODES
from hausbuch.schemas.allocation import AllocationCategory, TaxTreatment
from hausbuch.schemas.deductions import (
    DeductionCatalogue,
    DeductionKind,
    DeductionSignal,
    FinderLine,
    Found,
)
from hausbuch.schemas.enums import AccountPurpose
from hausbuch.schemas.household import ProposedInput

C = AllocationCategory
LABEL_MAX = 120

# D679 (1): the lines D293 (booked_inputs) and D401 (the Dienstreisen trips) already propose.
OWNED_ELSEWHERE = frozenset(PROPOSING_CODES) | frozenset(
    code for code, row in TAXONOMY.items() if row.proposes is ProposedInput.RETURN_BUSINESS_TRIP
)
_NOT_A_RENTAL_COST = frozenset({C.OTHER_EXPENSE, C.UNCATEGORIZED})


def candidate_key(tax_year: int, deduction_key: str, subject: str) -> UUID:
    """The stable key of a candidate: the same year, kind and subject give the same key on
    every read (migration 0076's `candidate_key`)."""
    return uuid5(NAMESPACE_URL, f"hausbuch:deduction:{tax_year}:{deduction_key}:{subject}")


@cache
def _word_pattern(words: tuple[str, ...]) -> re.Pattern[str] | None:
    """One pattern per word list, compiled once per process (a read checks every line)."""
    if not words:
        return None
    return re.compile("|".join(rf"(?<!\w){re.escape(w)}" for w in words))


def _has(words: Sequence[str], text: str | None) -> bool:
    pattern = _word_pattern(tuple(words))
    return pattern is not None and text is not None and pattern.search(text.lower()) is not None


@dataclass(frozen=True)
class _KnownPayee:
    payee: str | None
    purpose: str | None
    iban_key: str | None
    property_id: UUID | None


def known_rental_payees(lines: Iterable[FinderLine]) -> list[_KnownPayee]:
    """The payees of the rental account's confirmed debits in a category the Anlage V counts
    (the module docstring, item 4), one per (payee, IBAN key, property)."""
    seen: dict[tuple, _KnownPayee] = {}
    for x in lines:
        if x.account_purpose is not AccountPurpose.RENTAL or x.amount >= 0:
            continue
        treatment = tax_treatment(x.category)
        counted = treatment in (TaxTreatment.DEDUCTIBLE, TaxTreatment.CAPITALIZED) or (
            treatment is TaxTreatment.UNDECIDED and x.category not in _NOT_A_RENTAL_COST
        )
        if not counted or (x.payee is None and x.iban_key is None):
            continue
        seen.setdefault(
            (payee_key(x.payee, x.purpose), x.iban_key, x.property_id),
            _KnownPayee(x.payee, x.purpose, x.iban_key, x.property_id),
        )
    return list(seen.values())


def shared_ibans(lines: Iterable[FinderLine]) -> frozenset[str]:
    """The IBAN keys several payees share (a payment service's, rules/matching.shared_iban):
    such an IBAN says nothing about the payee, so only the names compare."""
    by_iban: dict[str, list[tuple[str | None, str | None]]] = {}
    for x in lines:
        if x.iban_key is not None:
            by_iban.setdefault(x.iban_key, []).append((x.payee, x.purpose))
    return frozenset(k for k, names in by_iban.items() if shared_iban(names))


def _known_payee_properties(
    line: FinderLine, known: Sequence[_KnownPayee], shared: frozenset[str] = frozenset()
) -> list[UUID | None]:
    out: list[UUID | None] = []
    for k in known:
        same_iban = (
            line.iban_key is not None and line.iban_key == k.iban_key and k.iban_key not in shared
        )
        same = same_iban or same_payee(line.payee, k.payee, line.purpose, k.purpose)
        if same and k.property_id not in out:
            out.append(k.property_id)
    return out


def _matches(signal: DeductionSignal, line: FinderLine) -> bool:
    if signal.codes and line.category not in signal.codes:
        return False
    if signal.payee_words and not _has(signal.payee_words, line.payee):
        return False
    if signal.purpose_words and not _has(signal.purpose_words, line.purpose):
        return False
    return bool(signal.codes or signal.payee_words or signal.purpose_words)


# Priority of a signal's match (the module docstring, item 2): lower wins.
_SUM, _STRONG, _KNOWN, _WEAK = 0, 1, 2, 3


@dataclass
class _Hit:
    kind: DeductionKind
    signal: DeductionSignal
    priority: int
    properties: list[UUID | None] = field(default_factory=list)


def _private_hit(
    line: FinderLine,
    catalogue: DeductionCatalogue,
    known: Sequence[_KnownPayee],
    shared: frozenset[str] = frozenset(),
) -> _Hit | None:
    best: _Hit | None = None
    for kind in catalogue.kinds:
        for signal in kind.signals:
            if signal.account != "private" or signal.document_subtypes and not signal.codes:
                continue
            if signal.known_rental_payee:
                props = _known_payee_properties(line, known, shared)
                hit = _Hit(kind, signal, _KNOWN, props) if props else None
            elif not _matches(signal, line):
                hit = None
            elif signal.sum_per_year:
                hit = _Hit(kind, signal, _SUM)
            elif signal.strength == "weak":
                assert signal.min_amount is not None
                hit = _Hit(kind, signal, _WEAK) if -line.amount >= signal.min_amount else None
            else:
                hit = _Hit(kind, signal, _STRONG)
            if hit is not None and (best is None or hit.priority < best.priority):
                best = hit
    return best


def _rental_hit(line: FinderLine, catalogue: DeductionCatalogue) -> _Hit | None:
    for kind in catalogue.kinds:
        for signal in kind.signals:
            if signal.account == "rental" and _matches(signal, line):
                return _Hit(kind, signal, _STRONG)
    return None


# Categories where small monthly/usage bills (e.g. cloud hosting, domains, software) count
# down to 1.00 € even below the global 10.00 € floor.
_LOW_FLOOR_CODES = frozenset({AllocationCategory.HH_CLOUD, AllocationCategory.HH_SOFTWARE})
_LOW_FLOOR_MIN = Decimal("1.00")


def _skipped(line: FinderLine, catalogue: DeductionCatalogue) -> bool:
    """Step 1 of the module docstring, for a private line."""
    floor = _LOW_FLOOR_MIN if line.category in _LOW_FLOOR_CODES else catalogue.min_amount
    return (
        line.amount >= 0
        or -line.amount < floor
        or line.category in catalogue.never_codes
        or line.category in OWNED_ELSEWHERE
    )


def _only_owner(lines: Sequence[FinderLine]) -> UUID | None:
    owners = {tuple(sorted(x.owner_ids, key=str)) for x in lines}
    if len(owners) == 1:
        (only,) = owners
        if len(only) == 1:
            return only[0]
    return None


def _label(text: str | None, fallback: str) -> str:
    return ((text or "").strip()[:LABEL_MAX].strip()) or fallback


def prefill(
    kind: DeductionKind,
    lines: Sequence[FinderLine],
    key: UUID,
    paid: Decimal,
    signal: DeductionSignal | None = None,
) -> dict:
    """What code can fill of the target's value from the lines (§6.1): the payee as label,
    the amount paid, the day; the fields of the kind's `needs` it cannot tell stay out. Never
    a figure the lines do not state: a §35a labour cost never comes from a bank line (only
    the bill's labour counts, read from the bill or typed; statement words' `labour_only` is
    an own-home statement's, rules/tax/deductions/documents.py)."""
    first = min(lines, key=lambda x: (x.booking_date, str(x.allocation_id)))
    payee = first.payee
    target = kind.target
    value: dict = dict(target.preset) | (dict(signal.preset) if signal is not None else {})
    amount = str(cents(paid))
    match target.kind:
        case "work_equipment":
            value |= {
                "label": _label(payee, kind.label_de),
                "gross": amount,
                "bought_on": first.booking_date.isoformat(),
            }
        case "training":
            value |= {"label": _label(payee, kind.label_de), "amount": amount}
        case "professional_association":
            value |= {"name": _label(payee, kind.label_de), "amount": amount}
        case "telecom":
            months = {(x.booking_date.year, x.booking_date.month) for x in lines}
            value |= {"bills_year": amount, "months": min(12, len(months))}
        case "other_expense":
            value |= {"label": _label(payee, kind.label_de), "amount": amount}
        case "household_services":
            if payee:
                value["payee_label"] = _label(payee, kind.label_de)
        case "special_expense":
            value |= {"amount": amount}
            if payee:
                value["recipient_label"] = _label(payee, kind.label_de)
        case "other_insurance":
            item: dict = {"amount": amount, "candidate_id": str(key)}
            if payee:
                item["payee_label"] = _label(payee, kind.label_de)
            value |= {"amount": amount, "items": [item]}
        case "childcare_cost":
            value |= {"amount": amount}
            if payee:
                value["payee_label"] = _label(payee, kind.label_de)
        case "private_cost":
            value |= {"label": _label(payee, kind.label_de), "amount": amount}
    return value


def _is_credit_of_a_sum(line: FinderLine, catalogue: DeductionCatalogue) -> bool:
    """A private credit (a refund) nets into a summed candidate of its payee or code (§6.1
    amended 14 Dec 2026, as D293's year sums do); it is never a candidate of its own."""
    return (
        line.account_purpose is AccountPurpose.PRIVATE
        and line.amount > 0
        and line.category not in catalogue.never_codes
        and line.category not in OWNED_ELSEWHERE
    )


def find(
    tax_year: int,
    catalogue: DeductionCatalogue,
    lines: Sequence[FinderLine],
    decided: frozenset[UUID] = frozenset(),
    *,
    include_zero: bool = False,
) -> list[Found]:
    """The year's candidates from the bank and card lines (the module docstring), in the
    order of their first line (booking date, then allocation id). `decided`: the transactions
    a live decision of a line candidate names (confirmed or linked with its fact in force, or
    dismissed; decide.line_decisions). Such a line still yields its own line candidate (the
    decision rule shows it as decided, whatever its kind is now, D679 (6)), but it never joins a
    summed candidate, which would count it a second time."""
    of_year = sorted(
        (x for x in lines if x.booking_date.year == tax_year),
        key=lambda x: (x.booking_date, str(x.allocation_id)),
    )
    known = known_rental_payees(lines)
    shared = shared_ibans(lines)
    groups: dict[str, tuple[_Hit, list[FinderLine]]] = {}
    for line in of_year:
        if line.account_purpose is AccountPurpose.RENTAL:
            hit = _rental_hit(line, catalogue)
        elif _is_credit_of_a_sum(line, catalogue):
            hit = _private_hit(
                line.model_copy(update={"amount": -line.amount}), catalogue, known, shared
            )
            if hit is not None and not (hit.signal.sum_per_year or hit.signal.per_payee):
                hit = None
        elif _skipped(line, catalogue):
            continue
        else:
            hit = _private_hit(line, catalogue, known, shared)
        if hit is None:
            continue
        kind = hit.kind
        owner = _only_owner([line])
        summed = hit.signal.sum_per_year or hit.signal.per_payee
        if summed and line.transaction_id in decided:
            # Its own line candidate, shown as the decision it carries (D679 (6)).
            subject = f"tx:{line.transaction_id}"
        elif hit.signal.sum_per_year:
            subject = f"{kind.key}:{owner or 'joint'}"
        elif hit.signal.per_payee:
            pk = payee_key(line.payee, line.purpose)[:200]
            subject = f"payee:{pk}:{owner or 'joint'}" if pk else f"tx:{line.transaction_id}"
        else:
            subject = f"tx:{line.transaction_id}"
        entry = groups.setdefault(f"{kind.key}|{subject}", (hit, []))
        entry[1].append(line)
        for prop in hit.properties:
            if prop not in entry[0].properties:
                entry[0].properties.append(prop)

    out: list[Found] = []
    for group, (hit, members) in groups.items():
        kind = hit.kind
        _, subject = group.split("|", 1)
        is_line = subject.startswith("tx:")
        key = candidate_key(tax_year, kind.key, subject)
        paid = -sum((x.amount for x in members), ZERO)
        debits = [x for x in members if x.amount < 0]
        if paid <= 0 and not (include_zero and not is_line):
            continue
        first = debits[0] if debits else members[0]
        props = [p for p in hit.properties if p is not None]
        if not hit.signal.known_rental_payee:
            props = sorted({x.property_id for x in members if x.property_id}, key=str)
        reason = _reason(kind, hit, first)
        out.append(
            Found(
                key=key,
                deduction_key=kind.key,
                tax_year=tax_year,
                transaction_id=first.transaction_id if is_line else None,
                allocation_id=first.allocation_id if is_line else None,
                group_key=None if is_line else subject,
                allocation_ids=[x.allocation_id for x in members],
                transaction_ids=[x.transaction_id for x in members],
                owner_id=_only_owner(members) if kind.scope == "owner" else None,
                property_id=props[0] if len(props) == 1 else None,
                payee=first.payee,
                paid=cents(max(ZERO, paid)),
                first_date=first.booking_date,
                reason=reason,
                value=None
                if kind.target.action is not None or paid <= 0 or not debits
                else prefill(kind, debits, key, paid, hit.signal),
                document_ids=sorted({x.document_id for x in members if x.document_id}, key=str),
            )
        )
    return out


def _reason(kind: DeductionKind, hit: _Hit, line: FinderLine) -> dict:
    """The reason as a code and its params (never the purpose text)."""
    signal = hit.signal
    if signal.known_rental_payee:
        code = "deduction.known_rental_payee"
    elif signal.account == "rental" and signal.purpose_words:
        code = "deduction.refund_word"
    elif signal.account == "rental":
        code = "deduction.rental_undecided"
    elif signal.sum_per_year:
        code = "deduction.code_sum"
    elif signal.payee_words:
        code = "deduction.payee_word"
    elif signal.strength == "weak":
        code = "deduction.code_above"
    else:
        code = "deduction.code"
    params: dict = {"kind": kind.key, "category": line.category.value}
    if signal.strength == "weak" and signal.min_amount is not None:
        params["min_amount"] = str(signal.min_amount)
    return {"code": code, "params": params}


def model_lines(
    tax_year: int,
    catalogue: DeductionCatalogue,
    lines: Sequence[FinderLine],
    found: Sequence[Found],
    decided: frozenset[UUID] = frozenset(),
) -> list[FinderLine]:
    """The lines the model flag may look at (§6.2, §7): the private-account debits of the
    year that code skips for none of its reasons and found nothing in. A rental-account line
    never (§6.4). Whether the consent switch lets them go, and which the model has seen for
    this catalogue version, is the service's (services/deductions.py). A line a live decision
    names (`decided`) is never sent: the person answered it."""
    taken = {a for f in found for a in f.allocation_ids}
    return [
        x
        for x in lines
        if x.booking_date.year == tax_year
        and x.account_purpose is AccountPurpose.PRIVATE
        and not _skipped(x, catalogue)
        and x.allocation_id not in taken
        and x.transaction_id not in decided
    ]
