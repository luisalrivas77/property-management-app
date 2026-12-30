"""Absetzbares finden (docs/phases/phase-11.md §6–§11): the year's deduction candidates, what
code decides about them, and the person's decisions.

**The read** (`deduction_overview`, GET /tax/{year}/deductions). One query reads the confirmed
bank and card lines (`finder_lines`: the year's, plus every rental-account debit, so a payee
of the flat is known from any year); the pure finder (rules/tax/deductions/matchers.find)
turns them into candidates with a stable key; the pure decision rule (decide.decide) gives each
its state from the current return_input, income_input and private_cost rows and the stored
decisions (`deduction_candidate`, read once). The effect of a `ready` card is the whole-return
estimate (rules/tax/return_estimate) run with and without the proposed fact, from inputs read
once per request: one „without“ run, one „with“ run per ready card, never a read per card
(§8 „Speed“). A rental cost moves its property's Anlage V result by the amount the decision
rule counted for it, the line it adds to the draft (draft._private_costs); the draft itself
is not run again.

**Nothing is stored for a candidate code found** until a person decides it (D678): the key is
a uuid5 of year, kind and subject, so the same candidate is found again on the next read.

**Writes** (each under the workspace lock, the lock return_input writes take, so two decisions
on one candidate queue behind each other):
- `POST /return-inputs` or `POST /properties/{id}/tax-inputs` with `from_candidate`
  (`check_from_candidate` before the write, `record_confirmed` after it, in the same
  transaction): the candidate, found again now, must be open (ready, needs_input or
  maybe_covered) and of this target, else 409 deduction.candidate_stale and nothing is
  written. An insurer's premium joins the owner's current other_insurance row of the year
  (`merge_insurance_body`, §10).
- link, dismiss, reopen (`/deduction-candidates/{key}/…`), dismiss-booked (§9: the dismissal
  D293's proposals lack; `apply_booked_dismissals` in services/return_inputs reads them).

Every write appends one deduction.* event with ids and codes only (never a line's text).

**The model flag** (phase 11 step 3, §6.2, D684; the gate is rules/tax/deductions/flag.py,
the job jobs/deduction_flag.py): `flag_due` names the private lines the model may look at and
has not seen for the catalogue version; while „Private Konten mit KI zuordnen“ is off they are
only counted (`held_back`). `scan` (the button) and `after_confirmed` (a confirmed private
debit, so after each import) queue the job once per workspace while one waits; the job stores
each flag code keeps as an open candidate (`store_flags`, found_by model, event
deduction.found) and marks every line it sent in `deduction_scan`. `read_year` rebuilds the
model's candidates from their stored rows (flag.model_found), and the decision rule decides
them exactly as code's.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from functools import cache
from types import SimpleNamespace
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import Connection, and_, exists, func, insert, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import account_ownership as ownership_table
from hausbuch.db.tables import allocation as allocation_table
from hausbuch.db.tables import deduction_candidate as candidate_table
from hausbuch.db.tables import deduction_scan as scan_table
from hausbuch.db.tables import deduction_scan_attempt as attempt_table
from hausbuch.db.tables import document as document_table
from hausbuch.db.tables import document_extraction as extraction_table
from hausbuch.db.tables import document_link as link_table
from hausbuch.db.tables import return_input as return_input_table
from hausbuch.db.tables import tax_input as tax_input_table
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.rules.errors import RuleError
from hausbuch.rules.matching import payee_key
from hausbuch.rules.tax import registry
from hausbuch.rules.tax.anlage_n._base import ZERO, current, rules_for
from hausbuch.rules.tax.deductions.decide import (
    DecideFacts,
    _live,
    _owner_with,
    apply_booked_dismissals,
    chain_head,
    decide,
    fact_current,
    insurance_item_current,
    line_decided,
    merge_insurance,
    proposal_row,
)
from hausbuch.rules.tax.deductions.documents import SUBTYPES, join_documents
from hausbuch.rules.tax.deductions.flag import (
    FLAG_ATTEMPTS,
    SEPARATE_RETAIL_CODES,
    DueLine,
    KeptFlag,
    due,
    flag_key,
    manual_found,
    merge_grouped,
    model_found,
)
from hausbuch.rules.tax.deductions.matchers import (
    OWNED_ELSEWHERE,
    CompanyPayeeIndex,
    _only_owner,
    candidate_key,
    company_payee_index,
    find,
)
from hausbuch.rules.tax.questionnaire import reminders
from hausbuch.rules.tax.return_estimate import return_estimate
from hausbuch.schemas.ai import AiProvider
from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.booked_inputs import BookedLine, BookedProposal
from hausbuch.schemas.deductions import (
    GROUP_ORDER,
    CandidateCard,
    CandidateGroup,
    CandidateSource,
    DeductionCandidate,
    DeductionCatalogue,
    DeductionOverview,
    DismissBody,
    DismissBookedBody,
    FinderDocument,
    FinderLine,
    Found,
    HeldBackReason,
    LinkBody,
    ManualCandidateBody,
    PreviewBody,
    ScanAnswer,
)
from hausbuch.schemas.employment import (
    HOUSEHOLD_KINDS,
    InsuranceItem,
    OtherInsuranceFact,
    OwnerReturnFacts,
    PropertyIncome,
    ReturnEstimate,
    ReturnInputCreate,
    ReturnInputFact,
)
from hausbuch.schemas.enums import (
    AccountPurpose,
    AllocationStatus,
    DocumentSubtype,
    ReturnInputKind,
)
from hausbuch.schemas.events import DeductionRecorded, EventType
from hausbuch.schemas.tax import TaxInputCreate, TaxInputFact, TaxInputKind

from .allocations import user_id
from .context import CommandContext
from .errors import ConflictError, NotFoundError
from .events import append_event
from .workspace_settings import private_ai_allowed

# Both configured AI providers (Claude and Gemini) are cleared for private-account flagging
# without requiring an extra provider-switch permission.
FLAG_EVALUATED_PROVIDERS = frozenset(p.value for p in AiProvider)

CANDIDATE_STALE = "deduction.candidate_stale"
BOOKED_PREFIX = "d293_"  # the deduction_key of a dismissed D293 proposal (§9)
_DECIDED = frozenset({"dismissed", "confirmed", "linked"})  # a stored decision row's status
OPEN_STATES = frozenset({"maybe_covered", "needs_input", "ready", "needs_update"})
_SHOWN_OPEN = ("maybe_covered", "not_deductible", "needs_input", "ready", "needs_update")
_PAYEE_KEY_MAX = 200  # group_key holds at most 300 characters (0076)


def _stale(message: str) -> ConflictError:
    return ConflictError(message, constraint=CANDIDATE_STALE)


# --- Reads -------------------------------------------------------------------------------


def finder_lines(
    conn: Connection, start: date, end: date, *, documents: Sequence[UUID] | None = None
) -> list[FinderLine]:
    """The confirmed allocations of every account booked from `start` to `end`, plus every
    rental-account debit of any day (the payees of the flat, §6.1), a line marked as a
    duplicate left out; with the account's current owners (a second query, once). Read for
    the finder only: the purpose text reaches the rules, never a card or an event. With
    `documents`: instead the confirmed allocations of any day whose Beleg is one of them
    (phase 11 step 2, the bank lines that paid a tax document)."""
    a, t, acc = allocation_table.c, transaction_table.c, account_table.c
    if documents is not None and not documents:
        return []
    which = (
        a.document_id.in_(sorted(documents, key=str))
        if documents is not None
        else or_(
            and_(t.booking_date >= start, t.booking_date <= end),
            and_(acc.purpose == AccountPurpose.RENTAL.value, a.amount < 0),
        )
    )
    rows = conn.execute(
        select(
            a.id,
            a.transaction_id,
            a.amount,
            a.category,
            a.property_id,
            a.document_id,
            t.booking_date,
            t.counterparty_name,
            t.purpose,
            t.booking_text,
            t.counterparty_iban_hmac,
            t.account_id,
            acc.purpose.label("account_purpose"),
            acc.kind.label("account_kind"),
            acc.label.label("account_label"),
        )
        .join(transaction_table, t.id == a.transaction_id)
        .join(account_table, acc.id == t.account_id)
        .where(
            a.status == AllocationStatus.CONFIRMED.value,
            t.excluded_as_duplicate_of.is_(None),
            which,
        )
        .order_by(t.booking_date, a.id)
    ).all()
    if not rows:
        return []
    o = ownership_table.c
    owners: dict[UUID, list[UUID]] = {}
    for account_id, owner_id in conn.execute(
        select(o.account_id, o.owner_id).where(
            o.account_id.in_({r.account_id for r in rows}), o.superseded_by.is_(None)
        )
    ):
        owners.setdefault(account_id, []).append(owner_id)
    return [
        FinderLine(
            allocation_id=r.id,
            transaction_id=r.transaction_id,
            account_purpose=AccountPurpose(r.account_purpose),
            account_kind=r.account_kind,
            owner_ids=sorted(owners.get(r.account_id, []), key=str),
            property_id=r.property_id,
            booking_date=r.booking_date,
            amount=r.amount,
            category=r.category,
            payee=r.counterparty_name,
            purpose=r.purpose,
            iban_key=None if r.counterparty_iban_hmac is None else r.counterparty_iban_hmac.hex(),
            document_id=r.document_id,
            booking_text=r.booking_text,
            account_label=r.account_label,
        )
        for r in rows
    ]


def finder_documents(conn: Connection) -> list[FinderDocument]:
    """The documents of the six deduction subtypes as the document finder reads them (§6.3):
    their typing, owner and property links and the stated values of their current reading.
    Three queries, whatever their number; a document's year is decided by the rule, so every
    year's are read (a household holds a few dozen)."""
    d = document_table.c
    docs = conn.execute(
        select(d.id, d.subtype, d.title, d.document_date, d.tax_year, d.received_at).where(
            d.subtype.in_(sorted(s.value for s in SUBTYPES))
        )
    ).all()
    if not docs:
        return []
    ids = [r.id for r in docs]
    owners: dict[UUID, list[UUID]] = {}
    linked: set[UUID] = set()
    lc = link_table.c
    for row in conn.execute(
        select(lc.document_id, lc.owner_id, lc.property_id).where(lc.document_id.in_(ids))
    ):
        if row.owner_id is not None:
            owners.setdefault(row.document_id, []).append(row.owner_id)
        if row.property_id is not None:
            linked.add(row.document_id)
    e = extraction_table.c
    fields: dict[UUID, dict] = {
        r.document_id: r.fields
        for r in conn.execute(
            select(e.document_id, e.fields)
            .where(e.document_id.in_(ids))
            .order_by(e.document_id, e.version.desc())
            .distinct(e.document_id)
        )
    }
    out = []
    for r in docs:
        stated = {
            name: entry.get("value")
            for name, entry in (fields.get(r.id) or {}).items()
            if isinstance(entry, dict) and entry.get("value") is not None
        }
        address = any(n in stated for n in ("street", "house_number", "postal_code"))
        for n in ("street", "house_number", "postal_code"):
            stated.pop(n, None)  # never carried further (D96)
        out.append(
            FinderDocument(
                document_id=r.id,
                subtype=DocumentSubtype(r.subtype),
                title=r.title,
                document_date=r.document_date,
                tax_year=r.tax_year,
                received_on=r.received_at.date(),
                owner_ids=sorted(set(owners.get(r.id, [])), key=str),
                property_linked=r.id in linked,
                address_read=address,
                fields=stated,
            )
        )
    return out


def stored_rows(conn: Connection, tax_year: int | None = None) -> dict[UUID, DeductionCandidate]:
    """The current row (the one nothing supersedes) per candidate key, of one year or all."""
    c = candidate_table.c
    later = candidate_table.alias("later")
    query = select(candidate_table).where(~exists().where(later.c.supersedes_id == c.id))
    if tax_year is not None:
        query = query.where(c.tax_year == tax_year)
    return {
        r.candidate_key: DeductionCandidate.model_validate(r._asdict()) for r in conn.execute(query)
    }


def document_rows(conn: Connection) -> dict[UUID, DeductionCandidate]:
    """The current stored row per candidate key whose subject is a document, of every year."""
    c = candidate_table.c
    later = candidate_table.alias("later")
    query = select(candidate_table).where(
        c.document_id.is_not(None), ~exists().where(later.c.supersedes_id == c.id)
    )
    return {
        r.candidate_key: DeductionCandidate.model_validate(r._asdict()) for r in conn.execute(query)
    }


def _stored_one(conn: Connection, key: UUID) -> DeductionCandidate | None:
    c = candidate_table.c
    later = candidate_table.alias("later")
    row = conn.execute(
        select(candidate_table).where(
            c.candidate_key == key, ~exists().where(later.c.supersedes_id == c.id)
        )
    ).one_or_none()
    return None if row is None else DeductionCandidate.model_validate(row._asdict())


def fact_history(
    conn: Connection,
) -> tuple[dict[UUID, tuple[UUID | None, bool]], dict[UUID, dict]]:
    """Every return_input and private_cost row as id → (supersedes_id, withdrawn), and every
    return_input row's value: a decided candidate's fact followed to its newest row (a
    correction keeps it, a withdrawal opens the candidate again, D679 (4)) and a summed
    candidate's sum at take-over (D679 (7)). Two queries."""
    r, t = return_input_table.c, tax_input_table.c
    history: dict[UUID, tuple[UUID | None, bool]] = {}
    values: dict[UUID, dict] = {}
    for row in conn.execute(select(r.id, r.supersedes_id, r.withdrawn, r.value)):
        history[row.id] = (row.supersedes_id, row.withdrawn)
        values[row.id] = row.value
    for row in conn.execute(
        select(t.id, t.supersedes_id, t.withdrawn, t.value).where(
            t.kind == TaxInputKind.PRIVATE_COST.value
        )
    ):
        history[row.id] = (row.supersedes_id, row.withdrawn)
        values[row.id] = row.value
    return history, values


@dataclass
class Year:
    """One year's candidates and what the decision rule reads, read once per request."""

    tax_year: int
    catalogue: DeductionCatalogue
    lines: list[FinderLine]
    found: list[Found]
    facts: DecideFacts
    by_key: dict[UUID, Found] = field(default_factory=dict)

    def card(self, key: UUID) -> CandidateCard | None:
        found = self.by_key.get(key)
        return None if found is None else decide(found, self.catalogue, self.facts)


def read_year(conn: Connection, tax_year: int, *, gde: Decimal | None = None) -> Year:
    """The year's lines, candidates and facts. RuleError tax.no_rule_set before the first
    catalogue or Anlage N rule set."""
    from .questionnaire import _private_costs
    from .return_inputs import household_rows, owner_facts

    catalogue = registry.deductions(tax_year)
    rs = rules_for(tax_year)
    lines = finder_lines(conn, date(tax_year, 1, 1), date(tax_year, 12, 31))
    salary_by_owner: dict[UUID, Decimal] = {}
    for line in lines:
        if (
            line.booking_date.year == tax_year
            and line.category is AllocationCategory.HH_SALARY
            and line.amount > 0
            and len(line.owner_ids) == 1
        ):
            oid = line.owner_ids[0]
            salary_by_owner[oid] = salary_by_owner.get(oid, ZERO) + line.amount
    history, values = fact_history(conn)
    facts = DecideFacts(
        owner_facts=owner_facts(conn, tax_year),
        household_rows=household_rows(conn),
        private_costs=_private_costs(conn, tax_year),
        tariff=registry.tariff(tax_year),
        rs=rs,
        rule_set=registry.rule_set_or_latest(tax_year),
        stored=stored_rows(conn, tax_year),
        gde=gde,
        history=history,
        values=values,
        salary_by_owner=salary_by_owner,
    )
    decided = facts.decided_lines()
    live_groups = [r for r in facts.stored.values() if r.group_key is not None and _live(r, facts)]
    pk_index = company_payee_index([x for x in lines if x.booking_date.year == tax_year], catalogue)
    found = find(
        tax_year,
        catalogue,
        lines,
        decided,
        include_zero=True,
        live_groups=live_groups,
        payee_index=pk_index,
    )
    # Phase 11 step 3 (§6.2): the model's candidates, from their stored rows and lines.
    found += model_found(
        tax_year,
        catalogue,
        lines,
        found,
        facts.stored,
        decided,
        live_groups=live_groups,
        payee_index=pk_index,
    )
    # Manually flagged private debits (`reason.code == "deduction.manual"`).
    found += manual_found(
        tax_year,
        catalogue,
        lines,
        found,
        facts.stored,
        decided,
        live_groups=live_groups,
        payee_index=pk_index,
    )
    found = merge_grouped(tax_year, catalogue, lines, found)
    facts.group_decided = _decided_group_transactions(
        conn, tax_year, catalogue, lines, facts, decided, payee_index=pk_index
    )
    if facts.group_decided:
        grouped_keys = {f.key for f in found if f.group_key is not None}
        found = [
            f
            for f in found
            if not (
                f.group_key is None
                and f.transaction_id is not None
                and f.transaction_id in facts.group_decided
                and facts.group_decided[f.transaction_id].candidate_key in grouped_keys
            )
        ]
    # Phase 11 step 2 (§6.3): the documents, joined to the lines that paid them (D679).
    documents = finder_documents(conn)
    if documents:
        # C10: a decision on a document's own candidate crosses the year boundary (a bill of
        # December paid in January keeps its dismissal), so those rows of every year are read.
        for key, row in document_rows(conn).items():
            facts.stored.setdefault(key, row)
        paid_by = finder_lines(
            conn,
            date(tax_year, 1, 1),
            date(tax_year, 12, 31),
            documents=[x.document_id for x in documents],
        )
        found = join_documents(
            tax_year,
            catalogue,
            found,
            documents,
            paid_by,
            lines,
            facts.live_keys(),
            first_year=min(registry.deduction_years()),
        )
    return Year(tax_year, catalogue, lines, found, facts, {f.key: f for f in found})


def _sources(
    found: Found, lines: dict[UUID, FinderLine], names: object | None = None
) -> list[CandidateSource]:
    out: list[CandidateSource] = []
    for x in (lines[i] for i in found.allocation_ids if i in lines):
        named = None if not names else names.of_text(x.payee, x.purpose)  # type: ignore[attr-defined]
        out.append(
            CandidateSource(
                allocation_id=x.allocation_id,
                booking_date=x.booking_date,
                amount=x.amount,
                payee=x.payee,
                payee_name=None if named is None else named.name,
                transaction_id=x.transaction_id,
                account_label=x.account_label,
            )
        )
    return out


def _card_payee_name(
    card: CandidateCard, sources: Sequence[CandidateSource], names: object | None
) -> str | None:
    resolved = next((s.payee_name for s in sources if s.payee_name), None)
    if resolved is not None:
        return resolved
    if names and card.payee:
        found = names.of_text(card.payee, None)  # type: ignore[attr-defined]
        return None if found is None else found.name
    return None


@dataclass
class _Estimate:
    """The whole-return estimate's inputs, read once; `run` is pure."""

    tax_year: int
    profiles: list
    owner_facts: list[OwnerReturnFacts]
    household: list[ReturnInputFact]
    properties: list[PropertyIncome]
    progress: object
    answers: list
    reminders: list[str]

    def run(
        self,
        owner_facts: Sequence[OwnerReturnFacts] | None = None,
        household: Sequence[ReturnInputFact] | None = None,
        properties: Sequence[PropertyIncome] | None = None,
    ) -> ReturnEstimate:
        return return_estimate(
            self.tax_year,
            self.profiles,
            self.owner_facts if owner_facts is None else owner_facts,
            self.household if household is None else household,
            self.properties if properties is None else properties,
            self.progress,  # type: ignore[arg-type]
            self.answers,
            registry.tariff(self.tax_year),
            rules_for(self.tax_year),
            reminders=self.reminders,
        )


def _estimate_inputs(conn: Connection, year: Year, today: date) -> _Estimate:
    from .income_inputs import owner_profiles
    from .questionnaire import current_answers, questionnaire_progress
    from .return_inputs import property_results

    answers = current_answers(conn, year.tax_year)
    return _Estimate(
        tax_year=year.tax_year,
        profiles=owner_profiles(conn),
        owner_facts=year.facts.owner_facts,
        household=year.facts.household_rows,
        properties=property_results(conn, year.tax_year, today),
        progress=questionnaire_progress(conn, year.tax_year),
        answers=answers,
        reminders=reminders(answers, registry.questionnaire(year.tax_year)),
    )


def _effect(year: Year, est: _Estimate, base: ReturnEstimate, card: CandidateCard):
    """The estimate's result without minus with the card's fact (positive: the household
    pays that much less or gets that much more back), or None when the rules refuse."""
    found = year.by_key[card.key]
    kind = year.catalogue.kind(card.deduction_key)
    value = (card.proposal or {}).get("value")
    if not isinstance(value, dict):
        return None
    row = proposal_row(found, kind, year.facts, value, found.owner_id)
    try:
        if isinstance(row, TaxInputFact):
            if card.amount is None or not any(
                p.property_id == row.property_id for p in est.properties
            ):
                return None
            props = [
                p.model_copy(update={"result": p.result - card.amount})
                if p.property_id == row.property_id
                else p
                for p in est.properties
            ]
            with_it = est.run(properties=props)
        elif isinstance(row, ReturnInputFact) and row.kind in HOUSEHOLD_KINDS:
            with_it = est.run(household=[*est.household, row])
        elif isinstance(row, ReturnInputFact):
            with_it = est.run(
                owner_facts=[
                    _owner_with(f, row) if f.owner_id == row.owner_id else f
                    for f in est.owner_facts
                ]
            )
        else:
            return None
    except RuleError:
        return None
    return base.result - with_it.result


def deduction_overview(conn: Connection, tax_year: int, *, today: date) -> DeductionOverview:
    """GET /tax/{year}/deductions (§11): the year's candidates by group with their states,
    the decided ones apart, the counts and the consent state. RuleError tax.no_rule_set
    before the first catalogue or Anlage N rule set."""
    year = read_year(conn, tax_year)
    est: _Estimate | None = None
    base: ReturnEstimate | None = None
    names = None
    if year.found:
        from .payee_names import display_payee_names
        from .plan_inputs import PlanInputs

        names = display_payee_names(PlanInputs(conn, today), today)
        est = _estimate_inputs(conn, year, today)
        try:
            base = est.run()
        except RuleError:
            base = None
        if base is not None:
            year.facts.gde = base.total_income  # the donation ceiling's base (§10b)
    lines = {x.allocation_id: x for x in year.lines}
    cards: list[CandidateCard] = []
    for found in year.found:
        card = decide(found, year.catalogue, year.facts)
        if card.state == "covered":
            continue
        sources = _sources(found, lines, names)
        update: dict = {
            "sources": sources,
            "payee_name": _card_payee_name(card, sources, names),
        }
        if (
            card.state == "ready"
            and card.effect_code is None
            and est is not None
            and base is not None
        ):
            update["effect"] = _effect(year, est, base, card)
        cards.append(card.model_copy(update=update))

    order = {g: i for i, g in enumerate(GROUP_ORDER)}
    shown = sorted(
        (c for c in cards if c.state in _SHOWN_OPEN),
        key=lambda c: (order.get(c.group, 99), -c.paid),
    )
    groups: dict[str, list[CandidateCard]] = {}
    for card in shown:
        groups.setdefault(card.group, []).append(card)
    counts: dict[str, int] = {}
    for card in cards:
        counts[card.state] = counts.get(card.state, 0) + 1
    allowed = private_ai_allowed(conn)
    reason = _hold_reason(conn, allowed)
    held, unreadable, last = _held_back(conn, year, reason)
    return DeductionOverview(
        tax_year=tax_year,
        catalogue_version=year.catalogue.version,
        reused_from=year.catalogue.reused_from,
        groups=[CandidateGroup(group=g, cards=c) for g, c in groups.items()],  # type: ignore[arg-type]
        confirmed=[c for c in cards if c.state in ("confirmed", "linked")],
        dismissed=[c for c in cards if c.state == "dismissed"],
        counts=counts,
        open=sum(1 for c in cards if c.state in OPEN_STATES),
        ai_private_active=allowed,
        held_back=held,
        held_back_reason=reason if held else None,
        unreadable=unreadable,
        last_scan_at=last,
    )


def preview_candidate(
    conn: Connection, tax_year: int, key: UUID, body: PreviewBody, *, today: date
) -> CandidateCard:
    """POST /tax/{year}/deductions/{key}/preview (step 4): one open card with what the person
    typed so far laid over the finder's pre-fill, decided by the same rule as the read, with
    its amount, room left and effect once nothing is missing (principle 1: the screen shows
    these, it never computes them). Every field the body names counts as answered, the
    finder's own questions (a labour to confirm, the year) too. Nothing is written. 409
    deduction.candidate_stale when the card is not open in this year now."""
    year = read_year(conn, tax_year)
    _open_card(year, key)
    found = year.by_key[key]
    kind = year.catalogue.kind(found.deduction_key)
    as_property = body.target == "tax_input" and kind.allow_property_target
    answered = set(body.value)
    if body.tax_year is not None and body.tax_year == found.tax_year:
        answered.add("tax_year")
    if as_property:
        if (
            found.property_id is not None
            and body.property_id is not None
            and body.property_id != found.property_id
        ):
            raise _stale("candidate belongs to another property")
        rental_value: dict = {
            "label": (found.payee or kind.label_de)[:120],
            "amount": str(found.paid),
            "cost_class": "software",
            **body.value,
        }
        update: dict = {
            "deduction_key": "rental_private_cost",
            "value": rental_value,
            "property_id": body.property_id if body.property_id is not None else found.property_id,
            "ask_fields": [],
            "ask_code": None,
            "ask_params": {},
        }
    else:
        update = {"value": {**(found.value or {}), **body.value}}
        if not found.ask_only:
            asked = [n for n in found.ask_fields if n not in answered]
            update["ask_fields"] = asked
            if not asked:
                update |= {"ask_code": None, "ask_params": {}}
        if body.owner_id is not None:
            update["owner_id"] = body.owner_id
        if body.property_id is not None:
            update["property_id"] = body.property_id
    typed = found.model_copy(update=update)
    year.by_key[key] = typed
    est = _estimate_inputs(conn, year, today)
    try:
        base: ReturnEstimate | None = est.run()
    except RuleError:
        base = None
    if base is not None:
        year.facts.gde = base.total_income
    card = decide(typed, year.catalogue, year.facts)
    from .payee_names import display_payee_names
    from .plan_inputs import PlanInputs

    names = display_payee_names(PlanInputs(conn, today), today)
    sources = _sources(typed, {x.allocation_id: x for x in year.lines}, names)
    out: dict = {
        "sources": sources,
        "payee_name": _card_payee_name(card, sources, names),
    }
    if card.state == "ready" and card.effect_code is None and base is not None:
        out["effect"] = _effect(year, est, base, card)
    if as_property:
        out |= {"deduction_key": found.deduction_key, "allow_property_target": True}
    return card.model_copy(update=out)


def open_counts(conn: Connection, tax_year: int) -> dict[tuple[str, UUID | None], int] | None:
    """The year's open candidates (OPEN_STATES, as the overview's `open` counts them) per
    group, the rental group per property (None: no property known yet): the guide's point
    `deduction.candidates_open` and Zu prüfen's card (step 4). The decision rule only, no
    estimate (a card's state never reads it). None for a year without a catalogue."""
    try:
        year = read_year(conn, tax_year)
    except RuleError:
        return None
    out: dict[tuple[str, UUID | None], int] = {}
    for found in year.found:
        card = decide(found, year.catalogue, year.facts)
        if card.state not in OPEN_STATES:
            continue
        prop = found.property_id if card.group == "vermietung" else None
        out[(card.group, prop)] = out.get((card.group, prop), 0) + 1
    return out


def scan_marks(conn: Connection, version: str) -> dict[UUID, str]:
    """The transactions deduction_scan lists for a catalogue version, with their outcome
    (`read` or `unreadable`, D684 amended); neither is sent again."""
    s = scan_table.c
    return dict(
        conn.execute(
            select(s.transaction_id, s.outcome).where(
                s.catalogue_version == version, s.transaction_id.is_not(None)
            )
        ).all()
    )


def year_due(conn: Connection, year: Year, marks: dict[UUID, str] | None = None) -> list[DueLine]:
    """The year's lines the model may look at and has not seen for its catalogue version."""
    if marks is None:
        marks = scan_marks(conn, year.catalogue.version)
    return due(
        year.tax_year,
        year.catalogue,
        year.lines,
        year.found,
        year.facts.decided_lines() | frozenset(year.facts.group_decided),
        marks,
    )


def flag_due(conn: Connection, tax_year: int) -> tuple[Year, list[DueLine]]:
    """The year and its lines due for the model (the flag job's read). RuleError
    tax.no_rule_set before the first catalogue or Anlage N rule set."""
    year = read_year(conn, tax_year)
    return year, year_due(conn, year)


def flag_years(today: date) -> list[int]:
    """The years the flag job looks at: each from the first catalogue's to today's."""
    return list(range(min(registry.deduction_years()), today.year + 1))


def flag_provider_ready(conn: Connection) -> bool:
    """Whether the workspace's AI provider has a recorded flag eval (FLAG_EVALUATED_PROVIDERS)."""
    from hausbuch.ai.per_workspace import workspace_provider

    return workspace_provider(conn) in FLAG_EVALUATED_PROVIDERS


def _hold_reason(conn: Connection, allowed: bool) -> HeldBackReason | None:
    if not allowed:
        return "consent_off"
    if not flag_provider_ready(conn):
        return "provider_not_evaluated"
    return None


def flag_hold_reason(conn: Connection) -> HeldBackReason | None:
    """Why the model flag may not send now (§7, D684 amended): the switch „Private Konten mit
    KI zuordnen“ off, or a provider without a recorded flag eval; None when it may."""
    return _hold_reason(conn, private_ai_allowed(conn))


def _held_back(conn: Connection, year: Year, reason: HeldBackReason | None):
    """(the year's lines the model may not see now, its lines marked unreadable, the last
    scan's time). The marks are read once."""
    s = scan_table.c
    last = conn.execute(select(func.max(s.scanned_at))).scalar_one_or_none()
    marks = scan_marks(conn, year.catalogue.version)
    mine = {x.transaction_id for x in year.lines if x.booking_date.year == year.tax_year}
    unreadable = sum(1 for tx, o in marks.items() if o == "unreadable" and tx in mine)
    held = 0 if reason is None else len(year_due(conn, year, marks))
    return held, unreadable, last


def scan(ctx: CommandContext, tax_year: int) -> ScanAnswer:
    """POST /tax/{year}/deductions/scan (§11, the button „Absetzbares suchen“): with the
    switch on and a provider whose flag eval is recorded, the flag job is queued for the
    workspace (once while one waits; it looks at every year with a catalogue up to today's)
    and `queued` counts the asked year's lines it will send; otherwise nothing is queued or
    written, and `held_back` counts them with its `held_back_reason`."""
    from hausbuch.jobs.enqueue import enqueue_flag

    year = read_year(ctx.conn, tax_year)
    waiting = year_due(ctx.conn, year)
    reason = flag_hold_reason(ctx.conn)
    if reason is not None:
        return ScanAnswer(
            queued=0, held_back=len(waiting), held_back_reason=reason if waiting else None
        )
    if waiting:
        enqueue_flag(ctx.conn, workspace_id=ctx.workspace_id)
    return ScanAnswer(queued=len(waiting), held_back=0)


@cache
def _first_catalogue_year() -> int:
    """The first year with a deduction catalogue, read once per process (the confirm hook runs
    on every confirmed line)."""
    return min(registry.deduction_years())


def after_confirmed(ctx: CommandContext, tx, rows) -> None:
    """Called by services.allocations when a set is confirmed (an import's lines are confirmed
    by the matching job, so this runs after each import, D684): a private debit in a year with
    a catalogue, with the switch on and a provider whose flag eval is recorded, queues the
    flag job for the workspace (once while one waits; the job reads the lines when it runs and
    sends only those not yet seen). Cheap checks first; the job decides which lines go."""
    if tx.booking_date.year < _first_catalogue_year():
        return
    if not any(a.amount < 0 for a in rows):
        return
    from hausbuch.jobs.enqueue import enqueue_flag

    from .allocations import account_purpose  # it calls this function

    if account_purpose(ctx.conn, tx.account_id) is not AccountPurpose.PRIVATE:
        return
    if flag_hold_reason(ctx.conn) is not None:
        return
    enqueue_flag(ctx.conn, workspace_id=ctx.workspace_id)


def flag_texts(conn: Connection, lines: Sequence[DueLine]) -> dict[UUID, dict[str, str]]:
    """Per transaction, its payee, purpose and booking text as the model may see them (D168):
    every IBAN-like run and every tenant's name replaced, as the household categorise request
    does (services.matching). The tenants' names are read once."""
    from .matching import _tenant_names, _without, scrub

    if not lines:
        return {}
    names, _ = _tenant_names(conn, SimpleNamespace(counterparty_iban_hmac=None))  # type: ignore[arg-type]
    out: dict[UUID, dict[str, str]] = {}
    for d in lines:
        first = d.first
        out[d.transaction_id] = {
            "counterparty_name": _without(scrub(first.payee), names),
            "purpose": _without(scrub(first.purpose), names),
            "booking_text": _without(scrub(first.booking_text), names),
        }
    return out


def store_flags(
    ctx: CommandContext,
    *,
    tax_year: int,
    catalogue_version: str,
    sent: Sequence[DueLine],
    kept: Sequence[KeptFlag],
    call_id: UUID,
    mark: bool = True,
) -> int:
    """One answered flag call (§6.2): each kept flag as an open candidate found by the model
    (event deduction.found), unless its key already has a row or a current decision row
    (dismissed, confirmed, linked; any key) names its transaction: a dismissal made while the
    call was out stays (step 3 review, F4). Under the workspace lock the decisions take, read
    in one query for the batch. With `mark`, every line sent is marked `read` in
    deduction_scan for the catalogue version, found or not (a mark already there is kept).
    Returns the candidates stored."""
    stored = 0
    keys: set[UUID] = set()
    decided: set[UUID] = set()
    if kept:
        lock_workspace(ctx)
        c = candidate_table.c
        later = candidate_table.alias("later")
        rows = ctx.conn.execute(
            select(c.candidate_key, c.transaction_id, c.status).where(
                c.transaction_id.in_([sent[f.line - 1].transaction_id for f in kept]),
                ~exists().where(later.c.supersedes_id == c.id),
            )
        ).all()
        keys = {r.candidate_key for r in rows}
        decided = {r.transaction_id for r in rows if r.status in _DECIDED}
    for flag in kept:
        line = sent[flag.line - 1]
        key = flag_key(tax_year, flag.kind, line.transaction_id)
        if key in keys or line.transaction_id in decided:
            continue
        _record(
            ctx,
            key=key,
            tax_year=tax_year,
            deduction_key=flag.kind,
            subject={
                "transaction_id": line.transaction_id,
                "allocation_id": line.first.allocation_id,
                "document_id": None,
                "item_key": None,
                "group_key": None,
            },
            found_by="model",
            catalogue_version=catalogue_version,
            reason=dict(flag.reason) | {"provenance_id": str(call_id)},
            status="open",
            event=EventType.DEDUCTION_FOUND,
        )
        stored += 1
    if mark:
        mark_scanned(ctx, catalogue_version, [x.transaction_id for x in sent])
    return stored


def mark_scanned(
    ctx: CommandContext,
    catalogue_version: str,
    transactions: Sequence[UUID],
    outcome: str = "read",
) -> None:
    """The lines sent, marked once per catalogue version (D684): `read` (the answer came
    back) or `unreadable` (the third failed attempt). A mark already there is kept."""
    if not transactions:
        return
    ctx.conn.execute(
        pg_insert(scan_table)
        .values(
            [
                {
                    "workspace_id": ctx.workspace_id,
                    "transaction_id": tx,
                    "catalogue_version": catalogue_version,
                    "scanned_at": ctx.now,
                    "outcome": outcome,
                }
                for tx in transactions
            ]
        )
        .on_conflict_do_nothing()
    )


def attempted_lines(conn: Connection, catalogue_version: str) -> set[UUID]:
    """The transactions with a failed attempt for a catalogue version (D684 amended): the flag
    job sends each of them alone."""
    a = attempt_table.c
    return set(
        conn.execute(
            select(a.transaction_id).where(a.catalogue_version == catalogue_version).distinct()
        ).scalars()
    )


def record_attempts(
    ctx: CommandContext,
    catalogue_version: str,
    transactions: Sequence[UUID],
    reason: str,
    call_id: UUID | None,
) -> list[UUID]:
    """One failed attempt per line of a batch whose answer was refused, malformed or cut, or
    whose call failed for good (D684 amended); a line at its FLAG_ATTEMPTS-th attempt is
    marked `unreadable` and never sent again for the catalogue version. Returns those lines.
    Two statements for the batch: the inserts, then the counts."""
    if not transactions:
        return []
    ctx.conn.execute(
        insert(attempt_table),
        [
            {
                "workspace_id": ctx.workspace_id,
                "transaction_id": tx,
                "catalogue_version": catalogue_version,
                "reason": reason,
                "ai_call_id": call_id,
                "attempted_at": ctx.now,
            }
            for tx in transactions
        ],
    )
    a = attempt_table.c
    spent = list(
        ctx.conn.execute(
            select(a.transaction_id)
            .where(a.catalogue_version == catalogue_version, a.transaction_id.in_(transactions))
            .group_by(a.transaction_id)
            .having(func.count() >= FLAG_ATTEMPTS)
        ).scalars()
    )
    mark_scanned(ctx, catalogue_version, spent, outcome="unreadable")
    return spent


# --- Writes ------------------------------------------------------------------------------


def lock_workspace(ctx: CommandContext) -> None:
    from .return_inputs import _lock_workspace

    _lock_workspace(ctx.conn, ctx.workspace_id)


def _subject(found: Found | DeductionCandidate) -> dict:
    return {
        "transaction_id": found.transaction_id,
        "allocation_id": found.allocation_id,
        "document_id": found.document_id,
        "item_key": found.item_key,
        "group_key": found.group_key,
    }


def _subject_name(row: dict) -> str:
    if row["transaction_id"] is not None:
        return "transaction"
    if row["document_id"] is not None:
        return "document"
    return "group"


_EVENTS = {
    "open": EventType.DEDUCTION_REOPENED,
    "confirmed": EventType.DEDUCTION_CONFIRMED,
    "linked": EventType.DEDUCTION_LINKED,
    "dismissed": EventType.DEDUCTION_DISMISSED,
}


def _record(
    ctx: CommandContext,
    *,
    key: UUID,
    tax_year: int,
    deduction_key: str,
    subject: dict,
    found_by: str,
    catalogue_version: str,
    reason: dict,
    status: str,
    dismiss_reason: str | None = None,
    dismissed_amount: Decimal | None = None,
    return_input_id: UUID | None = None,
    tax_input_id: UUID | None = None,
    event: EventType | None = None,
) -> DeductionCandidate:
    """One row superseding the candidate's current row (or its first), and its event (by its
    status; `event` for the model's first row, deduction.found)."""
    current = _stored_one(ctx.conn, key)
    row = ctx.conn.execute(
        insert(candidate_table)
        .values(
            workspace_id=ctx.workspace_id,
            candidate_key=key,
            tax_year=tax_year,
            deduction_key=deduction_key,
            **subject,
            found_by=found_by,
            catalogue_version=catalogue_version,
            reason=reason,
            status=status,
            dismiss_reason=dismiss_reason,
            dismissed_amount=dismissed_amount,
            return_input_id=return_input_id,
            tax_input_id=tax_input_id,
            supersedes_id=None if current is None else current.id,
            recorded_at=ctx.now,
            recorded_by=user_id(ctx),
        )
        .returning(*candidate_table.c)
    ).one()
    stored = DeductionCandidate.model_validate(row._asdict())
    append_event(
        ctx,
        event or _EVENTS[status],
        stored.id,
        DeductionRecorded(
            candidate_key=key,
            tax_year=tax_year,
            deduction_key=deduction_key,
            subject=_subject_name(subject),  # type: ignore[arg-type]
            found_by=found_by,  # type: ignore[arg-type]
            status=status,  # type: ignore[arg-type]
            supersedes_id=stored.supersedes_id,
            dismiss_reason=dismiss_reason,  # type: ignore[arg-type]
            return_input_id=return_input_id,
            tax_input_id=tax_input_id,
        ),
    )
    return stored


def _record_found(
    ctx: CommandContext, year: Year, found: Found, status: str, **decision
) -> DeductionCandidate:
    return _record(
        ctx,
        key=found.key,
        tax_year=found.tax_year,
        deduction_key=found.deduction_key,
        subject=_subject(found),
        found_by=found.found_by,
        catalogue_version=year.catalogue.version,
        reason=dict(found.reason),
        status=status,
        **decision,
    )


def _find_year(ctx: CommandContext, key: UUID) -> Year:
    """The year a candidate of `key` is found in now: its stored row's, else each year with a
    catalogue up to this one, newest first (the key holds its year, but only as a hash).
    409 deduction.candidate_stale when no year finds it."""
    stored = _stored_one(ctx.conn, key)
    if stored is not None:
        years = [stored.tax_year]
    else:
        first = min(registry.deduction_years())
        years = list(range(max(first, ctx.now.year), first - 1, -1))
    for tax_year in years:
        try:
            year = read_year(ctx.conn, tax_year)
        except RuleError:
            continue
        if key in year.by_key:
            return year
    raise _stale(f"no deduction candidate {key} is found now; reload the list")


def _open_card(year: Year, key: UUID) -> CandidateCard:
    card = year.card(key)
    if card is None or card.state not in OPEN_STATES:
        state = "gone" if card is None else card.state
        raise _stale(f"the deduction candidate is {state} now; reload the list")
    return card


def check_from_candidate(
    ctx: CommandContext, data: ReturnInputCreate | TaxInputCreate
) -> tuple[Year, Found, ReturnInputCreate | TaxInputCreate]:
    """Before a fact taken over from a card is written (§11), under the workspace lock the
    caller holds: the candidate is found again in the body's year, open, and of this target.
    Returns the year, the candidate and the body to write: for an insurer, the new item merged
    into the owner's current other_insurance row of the year, superseding it (§10). 409
    deduction.candidate_stale otherwise; nothing is written then."""
    key = data.from_candidate
    assert key is not None
    try:
        year = read_year(ctx.conn, data.tax_year)  # type: ignore[arg-type]
    except RuleError:
        raise _stale("the deduction candidate's year has no catalogue") from None
    _open_card(year, key)
    found = year.by_key[key]
    kind = year.catalogue.kind(found.deduction_key)
    target = kind.target
    if isinstance(data, TaxInputCreate):
        ok = (target.table == "tax_input" or kind.allow_property_target) and (
            data.kind is TaxInputKind.PRIVATE_COST
        )
        ok = ok and (found.property_id is None or found.property_id == data.property_id)
    else:
        ok = target.table == "return_input" and data.kind == ReturnInputKind(target.kind)
    if not ok:
        raise _stale("the body is not the fact this deduction candidate becomes")
    if isinstance(data, ReturnInputCreate) and data.kind is ReturnInputKind.OTHER_INSURANCE:
        data = merge_insurance_body(year, data)
    return year, found, data


def merge_insurance_body(year: Year, data: ReturnInputCreate) -> ReturnInputCreate:
    """§10: the posted item (the body's only item, naming the candidate) joins the owner's
    current row of the year, which the new row supersedes."""
    value = data.value
    assert isinstance(value, OtherInsuranceFact)
    if not value.items or len(value.items) != 1:
        raise _stale("an insurer is taken over as one item")
    item: InsuranceItem = value.items[0].model_copy(update={"candidate_id": data.from_candidate})
    current = next(
        (
            r
            for r in year.facts.return_rows()
            if r.kind is ReturnInputKind.OTHER_INSURANCE
            and r.owner_id == data.owner_id
            and r.tax_year == data.tax_year
        ),
        None,
    )
    merged = merge_insurance(current, item)
    return ReturnInputCreate.model_validate(
        data.model_dump(mode="json")
        | {
            "value": merged.model_dump(mode="json"),
            "supersedes_id": None if current is None else str(current.id),
        }
    )


def record_confirmed(
    ctx: CommandContext,
    year: Year,
    found: Found,
    *,
    return_input_id: UUID | None = None,
    tax_input_id: UUID | None = None,
) -> DeductionCandidate:
    """After the fact is written, in the same transaction: the candidate's `confirmed` row."""
    return _record_found(
        ctx,
        year,
        found,
        "confirmed",
        return_input_id=return_input_id,
        tax_input_id=tax_input_id,
    )


def link_candidate(ctx: CommandContext, key: UUID, body: LinkBody) -> CandidateCard:
    """POST /deduction-candidates/{key}/link (§11): the candidate is a fact already there
    (D679 (3) „Ja, ist schon drin“). The fact must be current, of the candidate's target and
    year. No fact is written. 409 deduction.candidate_stale, 404 for an unknown fact."""
    lock_workspace(ctx)
    year = _find_year(ctx, key)
    _open_card(year, key)
    found = year.by_key[key]
    target = year.catalogue.kind(found.deduction_key).target
    if body.return_input_id is not None:
        row = next((r for r in year.facts.return_rows() if r.id == body.return_input_id), None)
        if row is None:
            raise NotFoundError("return_input", body.return_input_id)
        ok = target.table == "return_input" and row.kind == ReturnInputKind(target.kind)
    else:
        assert body.tax_input_id is not None
        row = next((r for r in year.facts.private_costs if r.id == body.tax_input_id), None)
        if row is None:
            raise NotFoundError("tax_input", body.tax_input_id)
        ok = target.table == "tax_input"
    if not ok or row.tax_year != found.tax_year:
        raise _stale("the fact is not of this deduction candidate's kind and year")
    year.facts.store(
        _record_found(
            ctx,
            year,
            found,
            "linked",
            return_input_id=body.return_input_id,
            tax_input_id=body.tax_input_id,
        )
    )
    return _card_after(year, key)


def dismiss_candidate(ctx: CommandContext, key: UUID, body: DismissBody) -> CandidateCard:
    """POST /deduction-candidates/{key}/dismiss (§11): „Nicht absetzbar“ with a reason; it
    never comes back on its own (D678). An open candidate only (a confirmed or linked one
    ends with its fact). 409 deduction.candidate_stale."""
    lock_workspace(ctx)
    year = _find_year(ctx, key)
    card = year.card(key)
    # needs_update: a taken-over sum that changed is updated, or its fact withdrawn; never
    # dismissed while its fact stands.
    if card is None or card.state in (
        "confirmed",
        "linked",
        "dismissed",
        "covered",
        "needs_update",
    ):
        raise _stale("the deduction candidate is not open; reload the list")
    year.facts.store(
        _record_found(ctx, year, year.by_key[key], "dismissed", dismiss_reason=body.reason)
    )
    return _card_after(year, key)


def reopen_candidate(ctx: CommandContext, key: UUID) -> DeductionCandidate:
    """POST /deduction-candidates/{key}/reopen (§11): a dismissed or linked candidate is open
    again (a new `open` row). A dismissed D293 proposal returns whole. 409
    deduction.candidate_stale when its current row is neither."""
    lock_workspace(ctx)
    stored = _stored_one(ctx.conn, key)
    if stored is None or stored.status not in ("dismissed", "linked"):
        raise _stale("only a dismissed or linked deduction candidate is reopened")
    return _record(
        ctx,
        key=key,
        tax_year=stored.tax_year,
        deduction_key=stored.deduction_key,
        subject=_subject(stored),
        found_by=stored.found_by,
        catalogue_version=stored.catalogue_version,
        reason=dict(stored.reason),
        status="open",
    )


def undo_candidate(ctx: CommandContext, key: UUID) -> DeductionCandidate:
    """POST /deduction-candidates/{key}/undo: withdraw the tax_input or return_input row
    created when this candidate was confirmed (append-only, preserving history; for merged
    other_insurance rows, remove only this candidate's item), and reopen the candidate in one
    transaction. 409 deduction.candidate_stale when not currently confirmed."""
    from .return_inputs import create_input
    from .tax_inputs import create_tax_input

    lock_workspace(ctx)
    stored = _stored_one(ctx.conn, key)
    if stored is None or stored.status != "confirmed":
        raise _stale("only a confirmed deduction candidate can be undone")
    history, _ = fact_history(ctx.conn)
    successor = {sup: row for row, (sup, _) in history.items() if sup is not None}
    if stored.tax_input_id is not None:
        head_id = chain_head(successor, stored.tax_input_id)
        t = tax_input_table.c
        head = ctx.conn.execute(select(tax_input_table).where(t.id == head_id)).one_or_none()
        if head is None or head.withdrawn:
            raise _stale("the tax entry for this deduction was already withdrawn")
        create_tax_input(
            ctx,
            head.property_id,
            TaxInputCreate.model_validate(
                {
                    "property_id": head.property_id,
                    "kind": head.kind,
                    "tax_year": head.tax_year,
                    "unit_id": head.unit_id,
                    "loan_id": head.loan_id,
                    "allocation_id": head.allocation_id,
                    "document_id": head.document_id,
                    "value": head.value,
                    "supersedes_id": head.id,
                    "withdrawn": True,
                }
            ),
        )
    elif stored.return_input_id is not None:
        head_id = chain_head(successor, stored.return_input_id)
        r = return_input_table.c
        head = ctx.conn.execute(select(return_input_table).where(r.id == head_id)).one_or_none()
        if head is None or head.withdrawn:
            raise _stale("the tax entry for this deduction was already withdrawn")
        if head.kind == ReturnInputKind.OTHER_INSURANCE.value and isinstance(head.value, dict):
            raw_items = head.value.get("items") or []
            if raw_items:
                items = [i for i in raw_items if str(i.get("candidate_id") or "") != str(key)]
                if len(items) == len(raw_items):
                    raise _stale("this insurance item was already removed")
                if items:
                    new_total = sum((Decimal(str(i["amount"])) for i in items), start=ZERO)
                    new_value = {**head.value, "amount": str(new_total), "items": items}
                    new_doc_id = head.document_id
                    if new_doc_id is not None:
                        year = read_year(ctx.conn, head.tax_year)
                        undone_found = year.by_key.get(key)
                        undone_docs = set(undone_found.document_ids) if undone_found else set()
                        if stored.document_id is not None:
                            undone_docs.add(stored.document_id)
                        if new_doc_id in undone_docs:
                            new_doc_id = None
                            for item in items:
                                cid = item.get("candidate_id")
                                if cid is None:
                                    continue
                                rem_found = year.by_key.get(UUID(str(cid)))
                                rem_docs = (
                                    [d for d in rem_found.document_ids if d not in undone_docs]
                                    if rem_found
                                    else []
                                )
                                if rem_docs:
                                    new_doc_id = rem_docs[0]
                                    break
                    create_input(
                        ctx,
                        ReturnInputCreate.model_validate(
                            {
                                "owner_id": head.owner_id,
                                "kind": head.kind,
                                "tax_year": head.tax_year,
                                "document_id": new_doc_id,
                                "value": new_value,
                                "supersedes_id": head.id,
                                "withdrawn": False,
                            }
                        ),
                    )
                else:
                    create_input(
                        ctx,
                        ReturnInputCreate.model_validate(
                            {
                                "owner_id": head.owner_id,
                                "kind": head.kind,
                                "tax_year": head.tax_year,
                                "document_id": head.document_id,
                                "value": head.value,
                                "supersedes_id": head.id,
                                "withdrawn": True,
                            }
                        ),
                    )
            elif head.id == stored.return_input_id:
                create_input(
                    ctx,
                    ReturnInputCreate.model_validate(
                        {
                            "owner_id": head.owner_id,
                            "kind": head.kind,
                            "tax_year": head.tax_year,
                            "document_id": head.document_id,
                            "value": head.value,
                            "supersedes_id": head.id,
                            "withdrawn": True,
                        }
                    ),
                )
            else:
                raise _stale("the insurance entry was edited by hand; edit or remove it directly")
        else:
            create_input(
                ctx,
                ReturnInputCreate.model_validate(
                    {
                        "owner_id": head.owner_id,
                        "kind": head.kind,
                        "tax_year": head.tax_year,
                        "document_id": head.document_id,
                        "value": head.value,
                        "supersedes_id": head.id,
                        "withdrawn": True,
                    }
                ),
            )
    return _record(
        ctx,
        key=key,
        tax_year=stored.tax_year,
        deduction_key=stored.deduction_key,
        subject=_subject(stored),
        found_by=stored.found_by,
        catalogue_version=stored.catalogue_version,
        reason=dict(stored.reason),
        status="open",
    )


def create_manual_candidate(ctx: CommandContext, body: ManualCandidateBody) -> CandidateCard:
    """POST /deduction-candidates/manual: manually mark a private bank/card debit as a
    deduction candidate so it appears in Absetzbares finden even when automatic matchers and
    AI flagging skipped it."""
    lock_workspace(ctx)
    tx_row = ctx.conn.execute(
        select(
            transaction_table.c.id,
            transaction_table.c.booking_date,
            transaction_table.c.amount,
            account_table.c.purpose,
        )
        .join(account_table, account_table.c.id == transaction_table.c.account_id)
        .where(transaction_table.c.id == body.transaction_id)
    ).one_or_none()
    if tx_row is None:
        raise NotFoundError("transaction", body.transaction_id)
    if tx_row.purpose != AccountPurpose.PRIVATE.value or tx_row.amount >= 0:
        raise _stale("only private account debits can be marked as deductible here")
    tax_year = tx_row.booking_date.year
    try:
        year = read_year(ctx.conn, tax_year)
    except RuleError:
        raise _stale(f"no deduction catalogue for {tax_year}") from None
    if body.deduction_key not in ("work_equipment", "rental_private_cost") or not any(
        k.key == body.deduction_key for k in year.catalogue.kinds
    ):
        raise _stale(f"unsupported deduction kind: {body.deduction_key}")
    # Guard against live stored decisions (even if re-booked out of year.found) and grouped
    # dismissals so manual marking can never overwrite/shadow a live decision or reopen a group.
    lines = {x.allocation_id: x for x in year.lines}
    existing_found = next(
        (
            f
            for f in year.found
            if f.transaction_id == body.transaction_id or body.transaction_id in f.transaction_ids
        ),
        None,
    )

    def _reopen_and_return(candidate_to_reopen: UUID) -> CandidateCard:
        reopen_candidate(ctx, candidate_to_reopen)
        refreshed = read_year(ctx.conn, tax_year)
        found_after = refreshed.by_key.get(candidate_to_reopen) or next(
            (
                f
                for f in refreshed.found
                if f.transaction_id == body.transaction_id
                or body.transaction_id in f.transaction_ids
            ),
            None,
        )
        if found_after is None:
            raise _stale("this payment is already offset by a refund for the same company")
        reopened = refreshed.card(found_after.key)
        if reopened is None:
            raise _stale("this payment cannot be reopened right now")
        if reopened.state == "dismissed":
            raise _stale(
                "this payment belongs to a dismissed group; reopen it under Deductible costs"
            )
        if reopened.state == "linked":
            raise _stale("this payee already has a linked deduction candidate")
        return reopened.model_copy(
            update={"sources": _sources(found_after, {x.allocation_id: x for x in refreshed.lines})}
        )

    if body.transaction_id in year.facts.decided_lines():
        stored_tx = year.facts.line_row(body.transaction_id)
        if (
            stored_tx is not None
            and stored_tx.status == "dismissed"
            and existing_found is not None
            and existing_found.group_key is None
            and existing_found.key == stored_tx.candidate_key
        ):
            return _reopen_and_return(existing_found.key)
        state_label = stored_tx.status if stored_tx is not None else "decided"
        raise _stale(f"this payment already has a {state_label} deduction candidate")
    if body.transaction_id in year.facts.group_decided:
        group_row = year.facts.group_decided[body.transaction_id]
        raise _stale(f"this payment already has a {group_row.status} deduction candidate")
    if existing_found is not None:
        card = year.card(existing_found.key)
        assert card is not None
        if card.state in OPEN_STATES:
            return card.model_copy(update={"sources": _sources(existing_found, lines)})
        if card.state == "dismissed":
            if (
                existing_found.group_key is not None
                and len(set(existing_found.transaction_ids)) > 1
            ):
                raise _stale(
                    "this payment belongs to a dismissed group; reopen it under Deductible costs"
                )
            return _reopen_and_return(card.key)
        raise _stale(f"this payment already has a {card.state} deduction candidate")
    allocs = [
        x
        for x in year.lines
        if x.transaction_id == body.transaction_id
        and x.amount < 0
        and x.category not in year.catalogue.never_codes
        and x.category not in OWNED_ELSEWHERE
    ]
    if not allocs:
        raise _stale(
            "this payment has no eligible confirmed debit allocation; change its category first"
        )
    first_alloc = sorted(allocs, key=lambda x: str(x.allocation_id))[0]
    kind = year.catalogue.kind(body.deduction_key)
    live_groups = [
        r for r in year.facts.stored.values() if r.group_key is not None and _live(r, year.facts)
    ]
    pk_index = company_payee_index(
        [x for x in year.lines if x.booking_date.year == tax_year], year.catalogue
    )
    owner = _only_owner(allocs)
    owner_tag = str(owner) if owner is not None else "joint"
    pk = pk_index.resolve(
        first_alloc.payee, first_alloc.purpose, body.deduction_key, owner_tag, live_groups
    )
    separate_retail = any(x.category in SEPARATE_RETAIL_CODES for x in allocs)
    if not separate_retail and pk and kind.target.kind != "household_services":
        group_key = candidate_key(tax_year, body.deduction_key, f"payee:{pk}:{owner_tag}")
        stored_group = year.facts.stored.get(group_key)
        if stored_group is not None and (
            stored_group.status == "dismissed"
            or (stored_group.status == "linked" and fact_current(stored_group, year.facts))
        ):
            raise _stale(f"this payee already has a {stored_group.status} deduction candidate")
    key = candidate_key(tax_year, body.deduction_key, f"tx:{body.transaction_id}")
    _record(
        ctx,
        key=key,
        tax_year=tax_year,
        deduction_key=body.deduction_key,
        subject={
            "transaction_id": body.transaction_id,
            "allocation_id": first_alloc.allocation_id,
            "document_id": None,
            "item_key": None,
            "group_key": None,
        },
        found_by="rule",
        catalogue_version=year.catalogue.version,
        reason={"code": "deduction.manual"},
        status="open",
        event=EventType.DEDUCTION_FOUND,
    )
    year = read_year(ctx.conn, tax_year)
    found_after = next(
        (
            f
            for f in year.found
            if f.transaction_id == body.transaction_id or body.transaction_id in f.transaction_ids
        ),
        None,
    )
    if found_after is None:
        raise _stale("this payment is already offset by a refund for the same company")
    card = year.card(found_after.key)
    if card is None:
        raise _stale("this payment cannot be marked as a deduction candidate")
    return card.model_copy(
        update={"sources": _sources(found_after, {x.allocation_id: x for x in year.lines})}
    )


def _decided_group_transactions(
    conn: Connection,
    tax_year: int,
    catalogue: DeductionCatalogue,
    lines: Sequence[FinderLine],
    facts: DecideFacts,
    decided: frozenset[UUID] | None = None,
    *,
    payee_index: CompanyPayeeIndex | None = None,
) -> dict[UUID, DeductionCandidate]:
    """Map transactions that previously belonged to a live decided grouped candidate (via
    a superseded non-retail allocation or a model/manual row under that group) before
    being re-booked, so re-booking them to a retail category never resurrects them open."""
    live_groups = [r for r in facts.stored.values() if r.group_key is not None and _live(r, facts)]
    if not live_groups:
        return {}
    live_groups.sort(key=lambda r: (r.recorded_at, str(r.id)), reverse=True)
    line_dec = facts.decided_lines() if decided is None else decided
    pk_index = (
        company_payee_index([x for x in lines if x.booking_date.year == tax_year], catalogue)
        if payee_index is None
        else payee_index
    )
    by_tx: dict[UUID, list[FinderLine]] = {}
    rental_lines: list[FinderLine] = []
    for line in lines:
        if line.account_purpose is AccountPurpose.RENTAL:
            rental_lines.append(line)
        elif (
            line.booking_date.year == tax_year
            and line.account_purpose is AccountPurpose.PRIVATE
            and line.amount < 0
            and line.transaction_id not in line_dec
        ):
            by_tx.setdefault(line.transaction_id, []).append(line)
    if not by_tx:
        return {}

    candidates: dict[UUID, tuple[FinderLine, list[DeductionCandidate]]] = {}
    for tx, tx_lines in by_tx.items():
        tx_parts = sorted(tx_lines, key=lambda x: str(x.allocation_id))
        first = tx_parts[0]
        member_pks = pk_index.members(first.payee, first.purpose)
        owner = _only_owner(tx_parts)
        owner_tag = str(owner) if owner is not None else "joint"
        payee_group_keys = {f"payee:{m}:{owner_tag}" for m in member_pks}
        matching = [
            r
            for r in live_groups
            if r.group_key == f"{r.deduction_key}:{owner_tag}"
            or (payee_group_keys and r.group_key in payee_group_keys)
        ]
        if matching:
            candidates[tx] = (first, matching)
    if not candidates:
        return {}

    a = allocation_table.c
    prior_by_tx: dict[UUID, list] = {}
    for row in conn.execute(
        select(
            a.id,
            a.transaction_id,
            a.amount,
            a.category,
            a.property_id,
            a.document_id,
            a.confirmed_at,
            a.recorded_at,
        )
        .where(
            a.transaction_id.in_(sorted(candidates, key=str)),
            a.status == AllocationStatus.SUPERSEDED.value,
            a.amount < 0,
        )
        .order_by(a.recorded_at.desc(), a.id.desc())
    ):
        prior_by_tx.setdefault(row.transaction_id, []).append(row)

    flagged_rows_by_tx: dict[UUID, list[DeductionCandidate]] = {}
    for r in facts.stored.values():
        if r.transaction_id in candidates and (
            r.found_by == "model" or r.reason.get("code") == "deduction.manual"
        ):
            flagged_rows_by_tx.setdefault(r.transaction_id, []).append(r)

    known_kinds = {k.key: k for k in catalogue.kinds}
    result: dict[UUID, DeductionCandidate] = {}
    for tx, (first, matching) in candidates.items():
        prior_rows = prior_by_tx.get(tx)
        if not prior_rows:
            continue
        flagged_rows = flagged_rows_by_tx.get(tx, ())
        for r_group in matching:
            matching_keys = {r_group.candidate_key}
            kind = known_kinds.get(r_group.deduction_key)
            matched = False
            for row in prior_rows:
                prior_at = row.confirmed_at or row.recorded_at
                if prior_at > r_group.recorded_at:
                    continue
                old_cat = AllocationCategory(row.category)
                if old_cat in SEPARATE_RETAIL_CODES:
                    continue
                probe = first.model_copy(
                    update={
                        "allocation_id": row.id,
                        "amount": row.amount,
                        "category": old_cat,
                        "property_id": row.property_id,
                        "document_id": row.document_id,
                    }
                )
                probe_input = (
                    [probe, *rental_lines]
                    if r_group.deduction_key == "rental_private_cost"
                    else [probe]
                )
                if any(
                    f.key in matching_keys
                    for f in find(
                        tax_year,
                        catalogue,
                        probe_input,
                        live_groups=[r_group],
                        payee_index=pk_index,
                    )
                ):
                    matched = True
                    break
                if (
                    kind is not None
                    and kind.target.kind != "household_services"
                    and old_cat not in catalogue.never_codes
                    and old_cat not in OWNED_ELSEWHERE
                    and any(
                        fr.deduction_key == r_group.deduction_key
                        and fr.recorded_at <= r_group.recorded_at
                        for fr in flagged_rows
                    )
                ):
                    matched = True
                    break
            if matched:
                result[tx] = r_group
                break
    return result


def _card_after(year: Year, key: UUID) -> CandidateCard:
    """The candidate's card with the decision just stored (no second read of the year)."""
    card = year.card(key)
    assert card is not None
    return card


# --- D293's proposals (§9) ------------------------------------------------------------------


def booked_feed(
    conn: Connection,
    tax_year: int,
    lines: list[BookedLine],
    owners: list[OwnerReturnFacts],
    household: list[ReturnInputFact],
) -> tuple[list[BookedLine], list[OwnerReturnFacts], list[ReturnInputFact]]:
    """What D293's pure rule reads, less phase 11's part (review of 14 Dec 2026):
    (1) the lines a live phase 11 decision names (D679 (6)): a line taken over or dismissed as
    one kind and re-booked into a D293 code is not proposed again; (2) the facts written from a
    phase 11 line candidate (a `confirmed` row, its correction chain included): such a fact pays a
    line outside D293's codes (D679 (1)), so it covers nothing of D293's lines (a 120 € gift
    found by its payee no longer hides an 80 € proposal of another payee). A linked fact stays:
    it was there before the candidate. (3) The lines whose Beleg is a document a live phase 11
    decision or a current fact names (C3, review of 14 Dec 2026): a §35a bill taken over on its
    own card, whose payment is then booked into a D293 code, is not proposed again. (3) reads
    the documents' stored rows (one query) whenever there are lines, and the allocations only
    when a document is claimed; (1) and (2) need no extra query when the year has no stored
    row."""
    lines = _without_claimed_belege(conn, lines, owners, household)
    rows = [
        r
        for r in stored_rows(conn, tax_year).values()
        if not r.deduction_key.startswith(BOOKED_PREFIX)
    ]
    if not rows or not (lines or owners or household):
        return lines, owners, household
    history, _ = fact_history(conn)
    decided = line_decided(rows, history)
    successor = {sup: row for row, (sup, _) in history.items() if sup is not None}
    born: set[UUID] = set()
    for r in rows:
        # A line candidate's fact only: its line leaves D293's input with it (`decided`). A
        # summed or per-payee candidate's lines are not followed here, so its fact keeps
        # covering them by its payee label if they are re-booked into a D293 code (hiding a
        # proposal is the lesser failure than claiming the payments twice).
        if r.status == "confirmed" and r.return_input_id is not None and r.transaction_id:
            head = r.return_input_id
            born.add(head)
            while head in successor and successor[head] not in born:
                head = successor[head]
                born.add(head)
    if decided and lines:
        a = allocation_table.c
        gone = set(
            conn.execute(
                select(a.id).where(
                    a.transaction_id.in_(sorted(decided, key=str)),
                    a.id.in_([x.allocation_id for x in lines]),
                )
            ).scalars()
        )
        lines = [x for x in lines if x.allocation_id not in gone]
    if born:
        owners = [
            f.model_copy(update={"inputs": [r for r in f.inputs if r.id not in born]})
            for f in owners
        ]
        household = [r for r in household if r.id not in born]
    return lines, owners, household


def _without_claimed_belege(
    conn: Connection,
    lines: list[BookedLine],
    owners: list[OwnerReturnFacts],
    household: list[ReturnInputFact],
) -> list[BookedLine]:
    """booked_feed (3): `lines` less those whose Beleg is a document named by a current fact
    (any owner's row of the year, any household row) or by a live decision on a document's
    candidate (dismissed, or confirmed or linked with its fact in force)."""
    if not lines:
        return lines
    rows = current([r for f in owners for r in f.inputs] + list(household))
    claimed = {r.document_id for r in rows if r.document_id is not None}
    decided = [r for r in document_rows(conn).values() if r.status != "open"]
    if decided:
        history, _ = fact_history(conn)
        successor = {sup: row for row, (sup, _) in history.items() if sup is not None}
        for r in decided:
            fact = r.return_input_id or r.tax_input_id
            head = chain_head(successor, fact) if fact else None
            alive = head is not None and head in history and not history[head][1]
            if r.status == "dismissed" or alive:
                claimed.add(r.document_id)
    if not claimed:
        return lines
    a = allocation_table.c
    gone = set(
        conn.execute(
            select(a.id).where(
                a.id.in_([x.allocation_id for x in lines]),
                a.document_id.in_(sorted(claimed, key=str)),
            )
        ).scalars()
    )
    return [x for x in lines if x.allocation_id not in gone]


def dismiss_key(proposal: BookedProposal, by_id: dict[UUID, BookedLine]) -> str:
    """A D293 proposal's dismissal key (BookedProposal.dismiss_key): its payee group's key as
    D293 groups the lines (payee_key of name and purpose), or for a nameless group its
    payments' ids, so no two proposals share one (§9, review of 14 Dec 2026)."""
    lines = [by_id[i] for i in proposal.allocation_ids if i in by_id]
    first = min(lines, key=lambda x: (x.booking_date, str(x.allocation_id)), default=None)
    key = "" if first is None else payee_key(first.payee, first.purpose)[:_PAYEE_KEY_MAX]
    if key:
        return key
    ids = ",".join(sorted(str(i) for i in proposal.allocation_ids))
    return f"ids:{uuid5(NAMESPACE_URL, f'hausbuch:booked:{ids}')}"


def booked_key(tax_year: int, group: str, key: str) -> tuple[UUID, str]:
    """A dismissed D293 proposal's candidate key and group_key: its group and dismiss key."""
    group_key = f"booked:{group}:{key}"
    return candidate_key(tax_year, f"{BOOKED_PREFIX}{group}", group_key), group_key


def booked_dismissals(conn: Connection, tax_year: int) -> dict[tuple[str, str], Decimal]:
    """The dismissed amount per (group, dismiss key) of the year's D293 proposals."""
    out: dict[tuple[str, str], Decimal] = {}
    for row in stored_rows(conn, tax_year).values():
        if row.deduction_key.startswith(BOOKED_PREFIX) and row.status == "dismissed":
            assert row.group_key is not None
            _, group, payee = row.group_key.split(":", 2)
            out[(group, payee)] = row.dismissed_amount or ZERO
    return out


def apply_dismissals(
    proposals: list[BookedProposal], dismissed: dict[tuple[str, str], Decimal]
) -> list[BookedProposal]:
    """D293's proposals less what was dismissed of them: a proposal returns with the part
    above its dismissed amount only, and goes when nothing is above it (§9). The payload's
    amount follows the difference where it carried it."""
    if not dismissed:
        return proposals
    keys = [(str(p.group), p.dismiss_key or "") for p in proposals]
    left = apply_booked_dismissals(
        [(g, k, p.difference) for (g, k), p in zip(keys, proposals, strict=True)], dismissed
    )
    out = []
    for p, (g, k), rest in zip(proposals, keys, left, strict=True):
        if (g, k) not in dismissed:
            out.append(p)
            continue
        if rest <= 0:
            continue
        payload = dict(p.payload)
        value = dict(payload.get("value") or {})
        if value.get("amount") == str(p.difference):
            value["amount"] = str(rest)
            payload["value"] = value
        out.append(p.model_copy(update={"difference": rest, "payload": payload}))
    return out


def dismiss_booked(
    ctx: CommandContext, tax_year: int, body: DismissBookedBody
) -> DeductionCandidate:
    """POST /tax/{year}/deductions/dismiss-booked (§11): a D293 proposal dismissed at the
    difference its card showed; it returns only with the part above the dismissed sum. 409
    deduction.candidate_stale when no current proposal has this group, key and difference."""
    from .return_inputs import booked_input_proposals

    lock_workspace(ctx)
    match = [
        p
        for p in booked_input_proposals(ctx.conn, tax_year, include_payee_names=False)
        if p.group == body.group
        and p.dismiss_key == body.dismiss_key
        and p.difference == body.amount
    ]
    if not match:
        raise _stale("the proposal has changed or is gone; reload the guide")
    key, group_key = booked_key(tax_year, body.group, body.dismiss_key)
    current = _stored_one(ctx.conn, key)
    before = (
        current.dismissed_amount or ZERO
        if current is not None and current.status == "dismissed"
        else ZERO
    )
    return _record(
        ctx,
        key=key,
        tax_year=tax_year,
        deduction_key=f"{BOOKED_PREFIX}{body.group}",
        subject={
            "transaction_id": None,
            "allocation_id": None,
            "document_id": None,
            "item_key": None,
            "group_key": group_key,
        },
        found_by="rule",
        catalogue_version=registry.deductions(tax_year).version,
        reason={"code": "deduction.booked_proposal", "params": {"group": body.group}},
        status="dismissed",
        dismiss_reason=body.reason,
        dismissed_amount=before + body.amount,
    )


__all__ = [
    "CANDIDATE_STALE",
    "apply_dismissals",
    "booked_dismissals",
    "check_from_candidate",
    "create_manual_candidate",
    "deduction_overview",
    "dismiss_booked",
    "dismiss_candidate",
    "insurance_item_current",
    "link_candidate",
    "record_confirmed",
    "reopen_candidate",
    "scan",
    "undo_candidate",
]
