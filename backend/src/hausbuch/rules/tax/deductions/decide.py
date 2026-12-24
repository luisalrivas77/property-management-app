"""The decision rule of phase 11 (docs/phases/phase-11.md §8, D679, D680). Pure, no I/O,
Decimal throughout. The model never judges whether or how much: every figure here is one of
the existing rules of phase 3 and 4b, run with and without the candidate.

For one found candidate (rules/tax/deductions/matchers.Found), the year's catalogue and the
current facts:

1. **Stored decisions** first (D678): a dismissed candidate stays dismissed; a confirmed or
   linked one stays so while its fact is current, and is open again once the fact is
   withdrawn or superseded (D679 (4)). For an insurer's item inside the owner's yearly
   `other_insurance` row the test is whether the current row still holds an item naming the
   candidate, since every added item supersedes the row.
2. **State**, the first that applies: `covered` (a current fact holds the line's Beleg; not
   shown) → `maybe_covered` (D679 (3): a current fact of the target kind with the same
   amount ± 0.01 within 10 days of the payment, or in the same year for a fact without a
   date; a telecom row of the owner and year; an insurer's sum typed without items; a §35a
   row naming the same payee; a private cost of the property and year with the same
   amount) → `not_deductible` (`deduction.cash_payment`, `deduction.child_too_old`) →
   `needs_input` (a `needs` field is empty; a donation above 300 € without its receipt,
   `deduction.receipt_needed`) → `ready`.
3. **Amount and room left**: what the rule counts for the candidate (the Werbungskosten item,
   the §35a credit, the childcare or donation counted, the other-insurance part of the
   Vorsorge, the Anlage V line) as the difference of the rule run with and without it, and
   the room left under the kind's cap after it (§8.3; the reading of the fixture
   handwerker_cap_reached: room 0.00 once the cap is reached), in the cap's own unit.
4. **Effect** (`ready` only): zero is decided here when the rule's own figure does not move
   (`deduction.below_allowance`: the Werbungskosten stay under the Arbeitnehmer-Pauschbetrag;
   `deduction.cap_full`: the cap is used up). A non-zero effect is the whole-return estimate
   run twice, which the service computes (services/deductions.py) for the cards it returns.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_DOWN, Decimal
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import ValidationError

from hausbuch.rules.errors import RuleError
from hausbuch.rules.matching import same_payee
from hausbuch.rules.tax._common import in_force
from hausbuch.rules.tax.anlage_n._base import ZERO, cents, current
from hausbuch.rules.tax.anlage_n.draft import itemise
from hausbuch.rules.tax.anlage_n.summary import CENT, household_figures
from hausbuch.rules.tax.anlage_n.vorsorge import vorsorge
from hausbuch.rules.tax.booked_inputs import DONATION_RECEIPT_LIMIT
from hausbuch.rules.tax.draft import _private_cost_line
from hausbuch.schemas.deductions import (
    CandidateCard,
    DeductionCandidate,
    DeductionCatalogue,
    DeductionKind,
    EffectCode,
    Found,
    RoomLeft,
)
from hausbuch.schemas.employment import (
    HOUSEHOLD_KINDS,
    AnlageNRuleSet,
    ChildFact,
    InsuranceItem,
    OtherInsuranceFact,
    OwnerReturnFacts,
    ReturnInputFact,
)
from hausbuch.schemas.enums import ReturnInputKind
from hausbuch.schemas.performance import Tariff
from hausbuch.schemas.tax import RuleSet, TaxInputFact, TaxInputKind

K = ReturnInputKind
SAME_AMOUNT = Decimal("0.01")  # D679 (3)
SAME_DAYS = 10
_SERVICES = "household_services"
STATEMENT = "nebenkostenabrechnung"  # HouseholdServicesFact.source of an own-home statement
NO_RULES_ITEM = "no_rules"  # documents.NO_RULES: a statement of a year without a catalogue
_ANLAGE_N_KINDS = frozenset(
    {K.WORK_EQUIPMENT, K.TRAINING, K.PROFESSIONAL_ASSOCIATION, K.TELECOM, K.OTHER_EXPENSE}
)
# At 25.000 € net salary in Germany, gross > ~36.000 € and statutory employee health + care
# basis > ~3.300 €, well above the 1.900 € employee other-insurance cap (§10 Abs. 4 EStG).
EMPLOYEE_SALARY_CAP_LIKELY_NET = Decimal("25000.00")


@dataclass
class DecideFacts:
    """The current facts the rule reads: every owner's current return_input rows (all
    years, with the expected pay that applies), the household's current rows, the current
    private_cost rows of every property, the current stored row per candidate key, and the
    year's rule files. `gde`: the Gesamtbetrag der Einkünfte when the caller has the
    estimate (the donation ceiling), else None. `history`: every return_input and private_cost
    row of the workspace as id → (supersedes_id, withdrawn), so a decided candidate's fact can
    be followed to its newest row; None takes it from the rows given (the fixtures give the
    whole history)."""

    owner_facts: list[OwnerReturnFacts]
    household_rows: list[ReturnInputFact]
    private_costs: list[TaxInputFact]
    tariff: Tariff
    rs: AnlageNRuleSet
    rule_set: RuleSet | None = None
    stored: dict[UUID, DeductionCandidate] = field(default_factory=dict)
    gde: Decimal | None = None
    history: dict[UUID, tuple[UUID | None, bool]] | None = None
    # The value of every return_input row of the history (superseded ones too), so a summed
    # candidate's sum at take-over is known (D679 (7)); None takes it from the rows given.
    values: dict[UUID, dict] | None = None
    group_decided: dict[UUID, DeductionCandidate] = field(default_factory=dict)
    salary_by_owner: dict[UUID, Decimal] = field(default_factory=dict)
    _successor: dict[UUID, UUID] | None = field(default=None, repr=False)
    _by_line: dict[UUID, DeductionCandidate] | None = field(default=None, repr=False)

    def _chain(self) -> tuple[dict[UUID, tuple[UUID | None, bool]], dict[UUID, UUID]]:
        if self.history is None or self.values is None:
            rows = [r for f in self.owner_facts for r in f.inputs]
            rows += list(self.household_rows)
            every = [*rows, *self.private_costs]
            if self.values is None:
                self.values = {r.id: r.value.model_dump(mode="json") for r in every}
            if self.history is None:
                self.history = {r.id: (r.supersedes_id, r.withdrawn) for r in every}
        if self._successor is None:
            self._successor = {
                sup: row for row, (sup, _) in self.history.items() if sup is not None
            }
        return self.history, self._successor

    def fact_head(self, fact_id: UUID) -> UUID:
        """The newest row of `fact_id`'s correction chain."""
        _, successor = self._chain()
        return chain_head(successor, fact_id)

    def fact_alive(self, fact_id: UUID) -> bool:
        """Whether the newest row of `fact_id`'s chain is not withdrawn: a correction keeps
        the fact (D679 (4) reopens a candidate only when its fact is withdrawn)."""
        history, _ = self._chain()
        head = self.fact_head(fact_id)
        return head in history and not history[head][1]

    def fact_value(self, fact_id: UUID) -> dict | None:
        self._chain()
        assert self.values is not None
        return self.values.get(fact_id)

    def store(self, row: DeductionCandidate) -> None:
        """A decision just recorded: the candidate's current row from now on."""
        self.stored[row.candidate_key] = row
        self._by_line = None

    def line_row(self, transaction_id: UUID) -> DeductionCandidate | None:
        """The newest stored row of any kind about this bank line (D679 (6)): a decision
        follows the line when a re-booking or a new rental payee changes its kind."""
        if self._by_line is None:
            by: dict[UUID, DeductionCandidate] = {}
            for row in self.stored.values():
                if row.transaction_id is None:
                    continue
                kept = by.get(row.transaction_id)
                if kept is None or (row.recorded_at, str(row.id)) > (
                    kept.recorded_at,
                    str(kept.id),
                ):
                    by[row.transaction_id] = row
            self._by_line = by
        return self._by_line.get(transaction_id)

    def decided_lines(self) -> frozenset[UUID]:
        """The bank lines a live decision names: dismissed, or confirmed or linked with its
        fact in force. matchers.find keeps them out of every summed candidate."""
        out = set()
        for row in self.stored.values():
            if row.transaction_id is None:
                continue
            latest = self.line_row(row.transaction_id)
            if latest is not None and _live(latest, self):
                out.add(row.transaction_id)
        return frozenset(out)

    def live_keys(self) -> frozenset[UUID]:
        """The candidate keys whose stored row is a decision in force (dismissed, or confirmed
        or linked with its fact current): a document matched to a line later keeps such a key
        (rules/tax/deductions/documents.join_documents, item 3)."""
        return frozenset(k for k, row in self.stored.items() if _live(row, self))

    def return_rows(self) -> list[ReturnInputFact]:
        rows = [r for f in self.owner_facts for r in f.inputs] + list(self.household_rows)
        return current(rows)

    def owner(self, owner_id: UUID | None) -> OwnerReturnFacts | None:
        return next((f for f in self.owner_facts if f.owner_id == owner_id), None)


def chain_head(successor: dict[UUID, UUID], fact_id: UUID) -> UUID:
    """The newest row of a fact's correction chain (successor: superseded id → its row)."""
    head, seen = fact_id, {fact_id}
    while head in successor and successor[head] not in seen:
        head = successor[head]
        seen.add(head)
    return head


def line_decided(
    rows: Sequence[DeductionCandidate], history: dict[UUID, tuple[UUID | None, bool]]
) -> frozenset[UUID]:
    """The bank lines whose newest stored row is a live decision (dismissed, or confirmed or
    linked with its fact's chain not withdrawn), for a caller without the year's facts (the
    D293 proposals, D679 (6)). An insurer's item is not checked here: insurers are summed,
    never line candidates."""
    successor = {sup: row for row, (sup, _) in history.items() if sup is not None}
    newest: dict[UUID, DeductionCandidate] = {}
    for row in rows:
        if row.transaction_id is None:
            continue
        kept = newest.get(row.transaction_id)
        if kept is None or (row.recorded_at, str(row.id)) > (kept.recorded_at, str(kept.id)):
            newest[row.transaction_id] = row
    out = set()
    for tx, row in newest.items():
        if row.status == "dismissed":
            out.add(tx)
        elif row.status in ("confirmed", "linked"):
            fact = row.return_input_id or row.tax_input_id
            head = chain_head(successor, fact) if fact else None
            if head is not None and head in history and not history[head][1]:
                out.add(tx)
    return frozenset(out)


def tax_year_of(paid_on: date | None, document_date: date | None, received_on: date) -> int:
    """§8.1: the year of payment (§11 Abs. 2 EStG); a document without a payment line its
    payment date if read, else its date; else the year it arrived (an own-home statement,
    Q-O414 (a))."""
    for day in (paid_on, document_date):
        if day is not None:
            return day.year
    return received_on.year


# --- Stored decisions --------------------------------------------------------------------


def insurance_item_current(facts: DecideFacts, key: UUID, year: int):
    """The current other_insurance row of `year` holding an item named `key` (an owner's
    yearly row; the key names one candidate, so the owner needs no check)."""
    for r in facts.return_rows():
        if (
            r.kind is K.OTHER_INSURANCE
            and r.tax_year == year
            and isinstance(r.value, OtherInsuranceFact)
            and any(i.candidate_id == key for i in r.value.items or [])
        ):
            return r
    return None


def _live(row: DeductionCandidate, facts: DecideFacts) -> bool:
    """Whether a stored row is a decision in force: dismissed, or confirmed or linked with its
    fact current."""
    if row.status == "dismissed":
        return True
    return row.status in ("confirmed", "linked") and fact_current(row, facts)


def fact_current(stored: DeductionCandidate, facts: DecideFacts) -> bool:
    """Whether a confirmed or linked candidate's fact is still in force (D679 (4)): its row,
    or the row that corrected it, is not withdrawn. An insurer taken over as an item: a
    current row of the year still holds an item naming it."""
    if stored.deduction_key == "other_insurance" and stored.status == "confirmed":
        found = insurance_item_current(facts, stored.candidate_key, stored.tax_year)
        return found is not None
    fact = stored.return_input_id or stored.tax_input_id
    return fact is not None and facts.fact_alive(fact)


_SUM_AMOUNT_FIELDS: dict[K, str] = {
    K.TELECOM: "bills_year",
    K.WORK_EQUIPMENT: "gross",
    K.TRAINING: "amount",
    K.PROFESSIONAL_ASSOCIATION: "amount",
    K.OTHER_EXPENSE: "amount",
    K.SPECIAL_EXPENSE: "amount",
    K.CHILDCARE_COST: "amount",
}


def _sum_changed(found: Found, stored: DeductionCandidate, facts: DecideFacts) -> dict | None:
    """D679 (7): a summed candidate (telecom, an insurer's premiums, or any grouped company)
    taken over while its sum was smaller or larger than now: an open to-do „Summe
    aktualisieren“ whose body appends a new version of the fact with today's sum (an insurer's
    item replaces its own item in the owner's row, every other fact is superseded). None when
    nothing changed."""
    if stored.status != "confirmed" or found.group_key is None or found.value is None:
        return None
    if stored.tax_input_id is None and stored.return_input_id is None:
        return None

    body: dict = {"tax_year": found.tax_year, "from_candidate": str(found.key)}
    if stored.tax_input_id is not None:

        def tax_figure(fact_id: UUID) -> Decimal | None:
            value = facts.fact_value(fact_id)
            if value is None or value.get("amount") is None:
                return None
            return Decimal(str(value["amount"]))

        taken = tax_figure(stored.tax_input_id)
        head = facts.fact_head(stored.tax_input_id)
        current_val = tax_figure(head)
        expected = found.paid
        if taken is None or any(
            x is not None and abs(expected - x) <= SAME_AMOUNT for x in (taken, current_val)
        ):
            return None
        tax_row = next(
            (r for r in in_force(facts.private_costs, TaxInputKind.PRIVATE_COST) if r.id == head),
            None,
        )
        if tax_row is None:
            return None
        body |= {
            "property_id": str(tax_row.property_id),
            "kind": "private_cost",
            "value": tax_row.value.model_dump(mode="json") | {"amount": str(expected)},
            "supersedes_id": str(head),
        }
        doc_id = tax_row.document_id or (found.document_ids[0] if found.document_ids else None)
        if doc_id is not None:
            body["document_id"] = str(doc_id)
        return {
            "target": "tax_input",
            "proposal": body,
            "state": "needs_update",
            "state_code": "deduction.sum_changed",
            "state_params": {"taken": str(taken), "now": str(expected)},
            "key": found.key,
            "deduction_key": found.deduction_key,
        }

    assert stored.return_input_id is not None
    if found.deduction_key == "other_insurance":

        def ins_figure(fact_id: UUID) -> Decimal | None:
            value = facts.fact_value(fact_id)
            if value is None:
                return None
            items = [i for i in value.get("items") or [] if i.get("candidate_id") == str(found.key)]
            return Decimal(str(items[0]["amount"])) if items else None

        taken = ins_figure(stored.return_input_id)
        ins_row = insurance_item_current(facts, found.key, found.tax_year)
        current_val = None if ins_row is None else ins_figure(ins_row.id)
        expected = found.paid
        if taken is None or any(
            x is not None and abs(expected - x) <= SAME_AMOUNT for x in (taken, current_val)
        ):
            return None
        if ins_row is None:
            return None
        assert isinstance(ins_row.value, OtherInsuranceFact)
        item = next(i for i in ins_row.value.items or [] if i.candidate_id == found.key)
        new_item = item.model_copy(update={"amount": expected}).model_dump(mode="json")
        body |= {
            "owner_id": str(ins_row.owner_id),
            "kind": "other_insurance",
            "value": {"amount": str(expected), "items": [new_item]},
        }
    else:
        head = facts.fact_head(stored.return_input_id)
        row = next((r for r in facts.return_rows() if r.id == head), None)
        if row is None:
            return None
        field_name = _SUM_AMOUNT_FIELDS.get(row.kind)
        if field_name is None:
            return None

        def ret_figure(fact_id: UUID) -> Decimal | None:
            value = facts.fact_value(fact_id)
            if value is None or value.get(field_name) is None:
                return None
            return Decimal(str(value[field_name]))

        taken = ret_figure(stored.return_input_id)
        current_val = ret_figure(head)
        raw_expected = found.value.get(field_name)
        expected = found.paid if raw_expected is None else Decimal(str(raw_expected))
        if taken is None or any(
            x is not None and abs(expected - x) <= SAME_AMOUNT for x in (taken, current_val)
        ):
            return None
        if row.kind is K.TELECOM:
            new_value = row.value.model_dump(mode="json") | dict(found.value)
        else:
            new_value = row.value.model_dump(mode="json") | {field_name: str(expected)}
            if (
                row.kind is K.WORK_EQUIPMENT
                and getattr(row.value, "net", None) is not None
                and row.value.net > expected
            ):
                new_value.pop("net", None)
        body |= {
            "owner_id": None
            if row.kind in HOUSEHOLD_KINDS or row.owner_id is None
            else str(row.owner_id),
            "kind": row.kind.value,
            "value": new_value,
            "supersedes_id": str(head),
        }
        doc_id = row.document_id or (found.document_ids[0] if found.document_ids else None)
        if doc_id is not None:
            body["document_id"] = str(doc_id)

    return {
        "proposal": body,
        "state": "needs_update",
        "state_code": "deduction.sum_changed",
        "state_params": {"taken": str(taken), "now": str(expected)},
        "key": found.key,
        "deduction_key": found.deduction_key,
    }


# --- The proposed value --------------------------------------------------------------------


def _filled(value: dict, name: str) -> bool:
    if name in ("owner_id", "property_id", "document_id"):
        return True  # checked on the body, below
    if name == "insurance_type":
        items = value.get("items") or []
        return bool(items) and all(i.get("insurance_type") for i in items)
    return value.get(name) not in (None, "")


def eligible_children(facts: DecideFacts, tax_year: int) -> tuple[list[UUID], bool]:
    """The current children under the childcare age when the year began, and whether the
    household has any child at all (§10 Abs. 1 Nr. 5; services/return_inputs refuses a
    childcare row for any other)."""
    care = facts.tariff.childcare
    max_age = 14 if care is None else care.max_age
    out, any_child = [], False
    for r in facts.return_rows():
        if r.kind is not K.CHILD or r.tax_year > tax_year:
            continue
        assert isinstance(r.value, ChildFact)
        any_child = True
        born = r.value.born_on
        if born <= date(tax_year, 12, 31) and born > date(tax_year - max_age, 1, 1):
            out.append(r.id)
    return sorted(out, key=str), any_child


def merge_insurance(current_row: ReturnInputFact | None, item: InsuranceItem) -> OtherInsuranceFact:
    """D675, §10: the owner's yearly row with one insurer more. A row typed without items
    keeps its sum as an item of type `other`; an item naming the same candidate is replaced,
    never doubled."""
    items: list[InsuranceItem] = []
    if current_row is not None:
        value = current_row.value
        assert isinstance(value, OtherInsuranceFact)
        if value.items:
            items = [i for i in value.items if i.candidate_id != item.candidate_id]
        elif value.amount > 0:
            items = [InsuranceItem(insurance_type="other", amount=value.amount)]
    items.append(item)
    return OtherInsuranceFact(amount=sum((i.amount for i in items), ZERO), items=items)


def proposal_row(
    found: Found, kind: DeductionKind, facts: DecideFacts, value: dict, owner_id: UUID | None
):
    """The fact the candidate would become, as the rules see it (a ReturnInputFact or a
    TaxInputFact with a made-up id), or None when the value does not validate yet."""
    target = kind.target
    row_id = uuid5(NAMESPACE_URL, f"hausbuch:deduction:proposed:{found.key}")
    try:
        if target.table == "return_input":
            assert target.kind is not None
            rkind = ReturnInputKind(target.kind)
            if rkind is K.OTHER_INSURANCE:
                item = InsuranceItem.model_validate(value["items"][0])
                existing = _insurance_row(facts, owner_id, found.tax_year)
                merged = merge_insurance(existing, item)
                return ReturnInputFact(
                    id=row_id,
                    owner_id=owner_id,
                    kind=rkind,
                    tax_year=found.tax_year,
                    value=merged.model_dump(mode="json"),
                    supersedes_id=None if existing is None else existing.id,
                )
            return ReturnInputFact(
                id=row_id,
                owner_id=None if rkind in HOUSEHOLD_KINDS else owner_id,
                kind=rkind,
                tax_year=found.tax_year,
                value=value,
            )
        if found.property_id is None:
            return None
        return TaxInputFact(
            id=row_id,
            property_id=found.property_id,
            kind=TaxInputKind.PRIVATE_COST,
            tax_year=found.tax_year,
            value=value,
        )
    except (ValidationError, KeyError, IndexError, TypeError):
        return None


def _insurance_row(facts: DecideFacts, owner_id: UUID | None, year: int):
    rows = [
        r
        for r in facts.return_rows()
        if r.kind is K.OTHER_INSURANCE and r.owner_id == owner_id and r.tax_year == year
    ]
    return rows[0] if rows else None


# --- D679 (3) ----------------------------------------------------------------------------


def _amount_of(value) -> Decimal | None:
    for name in ("gross", "amount", "bills_year"):
        got = getattr(value, name, None)
        if isinstance(got, Decimal):
            return got
    return None


def _money_of(value: dict) -> Decimal | None:
    for name in ("gross", "amount", "bills_year"):
        raw = value.get(name)
        if raw is not None:
            try:
                return Decimal(str(raw))
            except ArithmeticError:
                return None
    return None


def statement_class_taken(found: Found, facts: DecideFacts) -> bool:
    """C2 (review of 14 Dec 2026): a class of an own-home statement is covered by a current
    household_services row of any year naming the same document and class; the positions no
    word sorted by a row of the same positions. One class never covers another; the to-do of
    a year without rules is never covered (the person moved the statement's year)."""
    if found.item_key == NO_RULES_ITEM:
        return False
    labels = [i.get("label") for i in (found.value or {}).get("items") or [] if isinstance(i, dict)]
    for r in facts.return_rows():
        if r.kind is not K.HOUSEHOLD_SERVICES or r.document_id not in found.document_ids:
            continue
        held = [i.label for i in r.value.items or []]
        if held:
            if held == labels:
                return True
        elif found.item_key == r.value.service_class:
            return True
    return False


def maybe_covered(
    found: Found, kind: DeductionKind, facts: DecideFacts, owner_id: UUID | None
) -> list[UUID]:
    """The current facts the candidate may already be (D679 (3)); empty when none."""
    target = kind.target
    if target.action is not None:
        return []
    if target.table == "tax_input":
        return [
            r.id
            for r in in_force(facts.private_costs, TaxInputKind.PRIVATE_COST)
            if r.tax_year == found.tax_year
            and (found.property_id is None or r.property_id == found.property_id)
            and r.value.amount is not None
            and abs(r.value.amount - found.paid) <= SAME_AMOUNT
        ]
    rkind = ReturnInputKind(target.kind)
    rows = [
        r
        for r in facts.return_rows()
        if r.kind is rkind
        and r.tax_year == found.tax_year
        and (rkind in HOUSEHOLD_KINDS or owner_id is None or r.owner_id == owner_id)
    ]
    if rkind is K.TELECOM:
        return [r.id for r in rows]
    if rkind is K.OTHER_INSURANCE:
        # A row typed without items, or (C4, review of 14 Dec 2026) a row holding an item of
        # the candidate's insurance type (any, while its type is not known) that is not the
        # candidate's own: the same insurer taken from a certificate and from the account.
        items = (found.value or {}).get("items") or [{}]
        own_type = items[0].get("insurance_type") if isinstance(items[0], dict) else None
        out = []
        for r in rows:
            held = r.value.items or []
            if (
                not held
                or all(i.candidate_id != found.key for i in held)
                and any(own_type is None or i.insurance_type == own_type for i in held)
            ):
                out.append(r.id)
        return out
    if rkind is K.HOUSEHOLD_SERVICES and (found.value or {}).get("source") == STATEMENT:
        # An own-home statement (D681): a current row of the class taken from a statement of
        # the year already (a second statement of the same period, or one typed by hand).
        wanted = (found.value or {}).get("service_class")
        return [
            r.id
            for r in rows
            if r.value.source == STATEMENT and (wanted is None or r.value.service_class == wanted)
        ]
    if rkind is K.HOUSEHOLD_SERVICES:
        return [
            r.id
            for r in rows
            if r.value.payee_label
            and found.payee
            and r.value.service_class == (kind.target.preset or {}).get("service_class")
            and same_payee(r.value.payee_label, found.payee)
        ]
    # C5 (b): the amount the candidate proposes (a Kita bill less its meals), not the gross paid
    proposed = _money_of(found.value or {}) or found.paid
    out = []
    for r in rows:
        if found.document_ids and r.document_id in found.document_ids:
            out.append(r.id)
            continue
        if (
            rkind is K.CHILDCARE_COST
            and found.payee
            and getattr(r.value, "payee_label", None)
            and same_payee(r.value.payee_label, found.payee)
        ):
            out.append(r.id)  # one provider's year, from a bill and from the account
            continue
        amount = _amount_of(r.value)
        if amount is None or abs(amount - proposed) > SAME_AMOUNT:
            continue
        day = getattr(r.value, "bought_on", None)
        if day is None or abs((day - found.first_date).days) <= SAME_DAYS:
            out.append(r.id)
    return out


# --- Amount, room left, zero effect ------------------------------------------------------


@dataclass
class Figures:
    amount: Decimal | None = None
    room_left: RoomLeft | None = None
    line_key: str | None = None
    effect_code: str | None = None
    effect_params: dict[str, str] = field(default_factory=dict)


def _owner_with(facts: OwnerReturnFacts, row: ReturnInputFact) -> OwnerReturnFacts:
    """The owner's facts with `row` added (and the row it supersedes taken out)."""
    inputs = [r for r in facts.inputs if r.id != row.supersedes_id] + [row]
    return facts.model_copy(update={"inputs": inputs})


def _anlage_n(found, row, facts: DecideFacts, owner_id) -> Figures:
    """The Werbungskosten item: the owner's applied Werbungskosten with and without it."""
    owner = facts.owner(owner_id)
    out = Figures()
    year = found.tax_year
    if owner is None:
        return out
    try:
        before = itemise(owner, year, facts.rs, facts.tariff)
        after = itemise(_owner_with(owner, row), year, facts.rs, facts.tariff)
    except RuleError:
        return out  # no pay source yet: the effect waits for one
    out.amount = after.itemised - before.itemised
    if row.kind is K.TELECOM and row.value.professional_share is None:
        cap = facts.rs.telecom_cap_monthly * row.value.months
        out.room_left = RoomLeft(
            cap=cap, rate=facts.rs.telecom_share, left=max(ZERO, cap - out.amount), unit="monthly"
        )
    if after.applied == before.applied:
        out.effect_code = "deduction.below_allowance"
        out.effect_params = {
            "allowance": str(after.allowance),
            "itemised": str(after.itemised),
            "gap": str(max(ZERO, after.allowance - after.itemised)),
        }
    return out


def _household(found, row, facts: DecideFacts, kind: DeductionKind) -> Figures:
    """§35a, childcare and donations: the household figure with and without the row."""
    year = found.tax_year
    same = [r for r in facts.household_rows if r.tax_year == year and r.kind is row.kind]
    gde = facts.gde if facts.gde is not None else Decimal("999999999")
    out = Figures()
    if row.kind is K.HOUSEHOLD_SERVICES:
        service_class = row.value.service_class
        mine = [r for r in same if r.value.service_class == service_class]

        def credit(extra):
            ctx = household_figures({}, [], mine + extra, gde, year, facts.tariff)
            return ctx.context.household_services_credit

        before, after = credit([]), credit([row])
        caps = facts.tariff.household_services
        assert caps is not None
        cap = getattr(caps, service_class)
        out.amount = after - before
        out.room_left = RoomLeft(
            cap=cap, rate=caps.rate, left=max(ZERO, cap - after), unit="credit"
        )
    elif row.kind is K.CHILDCARE_COST:
        children = [r for r in facts.household_rows if r.kind is K.CHILD]
        mine = [r for r in same if r.value.child_id == row.value.child_id]

        def counted(extra):
            ctx = household_figures({}, [], children + mine + extra, gde, year, facts.tariff)
            return ctx.context.childcare

        before, after = counted([]), counted([row])
        care = facts.tariff.childcare
        assert care is not None
        out.amount = after - before
        out.room_left = RoomLeft(
            cap=care.cap_per_child,
            rate=care.share,
            left=max(ZERO, care.cap_per_child - after),
            unit="deduction",
        )
    elif row.kind is K.SPECIAL_EXPENSE:

        def donations(extra):
            ctx = household_figures({}, [], same + extra, gde, year, facts.tariff)
            return ctx.context.donations

        before, after = donations([]), donations([row])
        out.amount = after - before
        if facts.gde is not None:
            # Rounded down to the cent, as the rule rounds the ceiling (summary.py)
            cap = (facts.tariff.donation_cap_share * max(ZERO, facts.gde)).quantize(
                CENT, ROUND_DOWN
            )
            out.room_left = RoomLeft(cap=cap, left=max(ZERO, cap - after), unit="deduction")
    if out.amount is not None and out.amount == 0:
        out.effect_code = "deduction.cap_full"
    return out


def _insurance_cap_status(
    found: Found, facts: DecideFacts, owner_id: UUID | None
) -> tuple[EffectCode | None, RoomLeft | None]:
    """Whether the 1.900 € employee other-insurance cap is already proven full or likely full
    from salary across the card's relevant owners (respecting vorsorge_override when an owner
    has room)."""
    if owner_id is not None:
        owner = facts.owner(owner_id)
        relevant = [owner] if owner is not None else []
    else:
        relevant = list(facts.owner_facts)
    if not relevant:
        return None, None
    cap = facts.rs.other_vorsorge_cap_employee
    all_proven = True
    all_proven_or_likely = True
    for o in relevant:
        v = vorsorge(o, found.tax_year, facts.rs, facts.tariff)
        proven_full = v.health_care_basis >= cap
        likely_full = (
            v.source == "none"
            and facts.salary_by_owner.get(o.owner_id, ZERO) >= EMPLOYEE_SALARY_CAP_LIKELY_NET
        )
        if not proven_full:
            all_proven = False
        if not (proven_full or likely_full):
            all_proven_or_likely = False
    if all_proven:
        return "deduction.cap_full", RoomLeft(cap=cap, left=ZERO, unit="deduction")
    if all_proven_or_likely:
        return "deduction.cap_likely_full", None
    return None, None


def _insurance(found, row, facts: DecideFacts, owner_id) -> Figures:
    owner = facts.owner(owner_id)
    out = Figures()
    if owner is None:
        return out
    year = found.tax_year
    before = vorsorge(owner, year, facts.rs, facts.tariff)
    after = vorsorge(_owner_with(owner, row), year, facts.rs, facts.tariff)
    cap = facts.rs.other_vorsorge_cap_employee
    out.amount = after.other - before.other
    out.room_left = RoomLeft(
        cap=cap, left=max(ZERO, cap - after.health_care_basis - after.other), unit="deduction"
    )
    if out.amount == 0:
        out.effect_code = "deduction.cap_full"
    return out


def _rental(row: TaxInputFact, facts: DecideFacts) -> Figures:
    """The Anlage V line and amount of a private cost (draft._private_costs: amount × share,
    to the cent, on its class's line)."""
    v = row.value
    out = Figures()
    if facts.rule_set is not None:
        out.line_key = _private_cost_line(v, facts.rule_set)
    if v.cost_class != "travel" and v.amount is not None:
        out.amount = cents(v.amount * v.share.numerator / v.share.denominator)
    return out


def figures(found: Found, kind: DeductionKind, row, facts: DecideFacts, owner_id) -> Figures:
    if isinstance(row, TaxInputFact):
        return _rental(row, facts)
    if row.kind in _ANLAGE_N_KINDS:
        return _anlage_n(found, row, facts, owner_id)
    if row.kind is K.OTHER_INSURANCE:
        return _insurance(found, row, facts, owner_id)
    return _household(found, row, facts, kind)


# --- The card ----------------------------------------------------------------------------


def body(found: Found, kind: DeductionKind, value: dict, owner_id, row) -> dict:
    """The create body „Übernehmen“ posts (with from_candidate): POST /return-inputs or
    POST /properties/{id}/tax-inputs. For an insurer, the new item only: the service merges
    it into the owner's row of the year under the workspace lock (§10)."""
    target = kind.target
    if target.table == "tax_input":
        return {
            "property_id": None if found.property_id is None else str(found.property_id),
            "kind": "private_cost",
            "tax_year": found.tax_year,
            "value": value,
            "from_candidate": str(found.key),
        }
    rkind = ReturnInputKind(target.kind)
    out = {
        "owner_id": None if rkind in HOUSEHOLD_KINDS or owner_id is None else str(owner_id),
        "kind": rkind.value,
        "tax_year": found.tax_year,
        "value": value,
        "from_candidate": str(found.key),
    }
    if found.document_ids:
        out["document_id"] = str(found.document_ids[0])
    return out


def decide(found: Found, catalogue: DeductionCatalogue, facts: DecideFacts) -> CandidateCard:
    """The card of one candidate (the module docstring)."""
    kind = catalogue.kind(found.deduction_key)
    target = kind.target
    card = CandidateCard(
        key=found.key,
        deduction_key=kind.key,
        group=kind.group,
        tax_year=found.tax_year,
        state="ready",
        found_by=found.found_by,
        reason=found.reason,
        question_de=kind.question_de,
        question_en=kind.question_en,
        target="rebook" if target.action is not None else target.table,  # type: ignore[arg-type]
        allow_property_target=kind.allow_property_target,
        payee=found.payee,
        paid=found.paid,
        line_key=kind.form.line_key,
        document_ids=found.document_ids,
        label_de=kind.label_de,
        label_en=kind.label_en,
        never_items=found.never_items,
    )
    owner_id = found.owner_id
    stored = facts.stored.get(found.key)
    if found.transaction_id is not None:
        # D679 (6): a bank line's newest decision, of whatever kind it was taken under; when
        # the line only has an undecided row (or none) and previously belonged to a live
        # decided group, that group decision stays in force.
        line_stored = facts.line_row(found.transaction_id)
        if line_stored is not None and _live(line_stored, facts):
            stored = line_stored
        else:
            stored = facts.group_decided.get(found.transaction_id) or line_stored or stored
    if stored is not None and _live(stored, facts):
        decided = {
            "state": stored.status,
            "status": stored.status,
            "dismiss_reason": stored.dismiss_reason,
            "return_input_id": stored.return_input_id,
            "tax_input_id": stored.tax_input_id,
        }
        if stored.candidate_key != found.key:
            # Shown as the decision it is: its key and kind, so „Übernehmen“ on it is stale
            # and „Wieder öffnen“ reopens the decision itself.
            decided |= {"key": stored.candidate_key, "deduction_key": stored.deduction_key}
            if any(k.key == stored.deduction_key for k in catalogue.kinds):
                decided["group"] = catalogue.kind(stored.deduction_key).group
        grown = _sum_changed(found, stored, facts)
        if grown is None:
            return card.model_copy(update=decided)
        update_card = decided | grown
        if target.kind == "other_insurance" and not found.ask_only:
            cap_code, cap_room = _insurance_cap_status(found, facts, owner_id)
            if cap_code is not None:
                update_card["effect_code"] = cap_code
            if cap_code == "deduction.cap_full":
                update_card["room_left"] = cap_room
                update_card["effect"] = ZERO
        return card.model_copy(update=update_card)
    if target.action is not None:
        return card  # rental_uncounted: „Kategorie ändern“, no fact

    fact_documents = {r.document_id for r in facts.return_rows() if r.document_id} | {
        r.document_id for r in in_force(facts.private_costs) if r.document_id
    }
    # A class of an own-home statement is never covered by the document alone: each class is
    # its own row with the same document, so its class (of any year) decides.
    if found.item_key is None and set(found.document_ids) & fact_documents:
        return card.model_copy(update={"state": "covered"})
    if found.item_key is not None and statement_class_taken(found, facts):
        return card.model_copy(update={"state": "covered"})

    value = dict(found.value or {})
    missing = [n for n in kind.needs if not _filled(value, n)]
    # A field the kind's preset fixes that the finder left out (a bill's class the words did
    # not decide, whether a bill no bank line pays was paid to an account) is asked.
    if found.value is not None:
        missing += [n for n in target.preset if n not in value and n not in missing]
    # A question the finder asks (a labour to confirm, the year, a membership fee); a year
    # without rules asks only that.
    if found.ask_only:
        missing = list(found.ask_fields)
    else:
        missing += [n for n in found.ask_fields if n not in missing]
    if kind.scope == "owner" and owner_id is None:
        missing.append("owner_id")
    if kind.scope == "property" and found.property_id is None and "property_id" not in missing:
        missing.append("property_id")
    if kind.scope == "property" and found.property_id is not None and "property_id" in missing:
        missing.remove("property_id")
    state_code: str | None = found.ask_code
    state_params: dict[str, str] = dict(found.ask_params)
    not_deductible = False
    if found.ask_only:
        pass
    elif target.kind == "childcare_cost" and not value.get("child_id"):
        children, any_child = eligible_children(facts, found.tax_year)
        if len(children) == 1:
            value["child_id"] = str(children[0])
            missing = [n for n in missing if n != "child_id"]
        elif any_child and not children:
            not_deductible, state_code = True, "deduction.child_too_old"
    if found.paid_in_cash and target.kind == _SERVICES:
        not_deductible, state_code = True, "deduction.cash_payment"
    if (
        target.kind == "special_expense"
        and found.paid > DONATION_RECEIPT_LIMIT
        and not found.document_ids
    ):
        missing.append("document_id")
        state_code = state_code or "deduction.receipt_needed"
        state_params = {"limit": str(DONATION_RECEIPT_LIMIT)}

    row = None if missing or not_deductible else proposal_row(found, kind, facts, value, owner_id)
    covered_by = [] if found.ask_only else maybe_covered(found, kind, facts, owner_id)
    proposal = body(found, kind, value, owner_id, row)
    update: dict = {
        "needs": list(kind.needs) + [n for n in missing if n not in kind.needs],
        "missing": missing,
        "proposal": proposal,
        "state_params": state_params,
    }
    cap_code: EffectCode | None = None
    cap_room: RoomLeft | None = None
    if target.kind == "other_insurance" and not found.ask_only and not not_deductible:
        cap_code, cap_room = _insurance_cap_status(found, facts, owner_id)
        if cap_code is not None:
            update["effect_code"] = cap_code
        if cap_code == "deduction.cap_full":
            update["room_left"] = cap_room
            update["effect"] = ZERO
    if covered_by:
        update |= {"state": "maybe_covered", "maybe_covered_by": covered_by}
        if target.kind == "other_insurance":
            existing = _insurance_row(facts, owner_id, found.tax_year)
            if existing is not None:
                update["state_params"] = {"typed": str(existing.value.amount)}
        return card.model_copy(update=update)
    if not_deductible:
        return card.model_copy(
            update=update | {"state": "not_deductible", "state_code": state_code}
        )
    if missing or row is None:
        return card.model_copy(update=update | {"state": "needs_input", "state_code": state_code})
    got = figures(found, kind, row, facts, owner_id)
    effect_code = got.effect_code if got.effect_code is not None else cap_code
    update |= {
        "state": "ready",
        "amount": got.amount,
        "room_left": None if effect_code == "deduction.cap_likely_full" else got.room_left,
        "line_key": got.line_key or kind.form.line_key,
        "effect_code": effect_code,
        "effect_params": got.effect_params,
    }
    if got.effect_code is not None or cap_code == "deduction.cap_full":
        update["effect"] = ZERO
    return card.model_copy(update=update)


def apply_booked_dismissals(
    differences: Sequence[tuple[str, str, Decimal]],
    dismissed: dict[tuple[str, str], Decimal],
) -> list[Decimal]:
    """D293's proposals with their dismissals (§9): a group dismissed at an amount returns
    only with the part above it. `differences` are (group, payee key, difference) per
    proposal; `dismissed` the dismissed amount per (group, payee key). The difference each
    proposal keeps (0 = not shown)."""
    return [
        max(ZERO, diff - dismissed.get((group, payee), ZERO)) for group, payee, diff in differences
    ]
