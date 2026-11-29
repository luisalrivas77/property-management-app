"""Assembling the Anlage V draft (phase 3 §5.11, D59, D60, D70). Pure: no DB, no model.

draft(facts, tax_year, rule_set) runs the rules of §5.1–5.10 over the property's confirmed
allocations and tax inputs and returns the draft with every line's sources:

1. The 15 % status first (§5.3), because a crossing moves costs from wk.maintenance into the
   AfA basis. The AfA additions are the herstellung elections (§5.4, all years) plus the
   limit_exceeded rows; each allocation is added once (D74).
2. AfA (§5.2) and the AfA on movable assets (D80, wk.afa_movable, from the same facts, so a
   kitchen bought with the flat leaves the building basis of both the AfA and the 15 % test),
   the line rules (§5.4–5.7, 5.10), then the categories no rule owns, routed by
   the rule set's category_lines (Grundsteuer, insurance, management and bank fees,
   professional fees), the year's private_cost rows into wk.other (phase 4b §5.12, D111),
   and the seller's renovation claimed out of the price into wk.maintenance in the year paid
   (D287, price_renovation.py).
3. Lines are merged by key (amounts summed, sources united). income.rent_total is the sum of
   the merged Z13 rows (D71). Open categories, an undecided renovation and the pending lines
   of the year are excluded and counted (D59).
4. Whole euros (D60, rounding.py): income lines down, cost lines up, totals from the rounded
   lines, the owners' parts by largest remainder.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.checklist import (
    ChecklistAllocation,
    ChecklistFacts,
    ChecklistItem,
    ChecklistMarketRent,
)
from hausbuch.schemas.tax import (
    AllocationFact,
    AnlageVDraft,
    BasisAddition,
    Coverage,
    DraftFacts,
    DraftHeader,
    DraftLine,
    DraftTotals,
    DraftWarning,
    FormStatus,
    LimitFacts,
    LimitStatus,
    MovableAfaLine,
    MovedPayment,
    OpenLines,
    OwnerResult,
    RuleLines,
    RuleSet,
    RuleSetStamp,
    SourceRef,
    TaxInputFact,
    TaxInputKind,
    TrackedAmount,
    UnitRow,
    UnlinkedProofFact,
    WarningCode,
)

from .. import proof_match
from ..document_checklist import build_checklist
from . import einnahmen, erhaltungsaufwand, hausgeld, price_renovation, schuldzinsen, vorab
from ._common import (
    ZERO,
    LineBook,
    YearIndex,
    afa_facts,
    flat_area,
    in_force,
    input_sources,
    owned_months,
    paid_bills,
    private_payments,
    rental_only,
    shared,
    sources_of,
    unique,
    warning,
    with_year_numbers,
    year_of,
)
from .afa import afa
from .anschaffungsnah import limit_status
from .movable import movable_afa
from .rounding import cents, money_str, split_cents, split_euros, whole_euros
from .spekulation import tax_free_from
from .tax_year import tax_year_of
from .verbilligt import check as reduced_rent_check

# Z32 = Z15 + Z20 + Z21 + Z31; Z83 = the abzugsfähig column (§4.2). Z57 (the spread's total)
# is information, its deductible part is on Z58–60.
INCOME_KEYS = ("income.rent_total", "income.umlagen", "income.umlagen_settlement", "income.other")
COST_KEYS = (
    "wk.afa",
    "wk.afa_movable",
    "wk.interest",
    "wk.financing_costs",
    "wk.maintenance",
    "wk.maintenance_spread_current",
    "wk.maintenance_spread_prior_1",
    "wk.maintenance_spread_prior_2",
    "wk.maintenance_spread_prior_3",
    "wk.maintenance_spread_prior_4",
    "wk.allocable_costs",
    "wk.non_allocable_costs",
    "wk.other",
)
OWNER_KEYS = ("result.owner_a", "result.owner_b")

# The categories a line rule owns; the rest of the mapped ones are routed generically.
RULE_CATEGORIES = frozenset(
    {
        C.RENT_COLD,
        C.OPERATING_COSTS_PREPAYMENT,
        C.OPERATING_COSTS_SETTLEMENT,
        C.OTHER_INCOME,
        C.LOAN_INTEREST,
        C.LOAN_FEES,
        C.LOAN_PRINCIPAL,
        C.REPAIRS,
        C.RENOVATION,
        C.HAUSGELD_UMLAGEFAEHIG,
        C.HAUSGELD_VERWALTUNG,
        C.HAUSGELD_RUECKLAGE,
    }
)


def _additions(
    facts: DraftFacts, rule_set: RuleSet, limit, years: YearIndex
) -> list[BasisAddition]:
    """Herstellung elections first, then the 15 % crossing; each allocation (and each private
    cost row, D137) once (D74)."""
    out: dict[tuple[str, UUID], BasisAddition] = {}
    herstellung = erhaltungsaufwand.herstellung_additions(facts, rule_set, years=years)
    for b in herstellung + list(limit.basis_additions):
        out.setdefault(b.source_key, b)
    return list(out.values())


def _with_bills(line, facts: DraftFacts, additions: list[BasisAddition], tax_year: int):
    """D137: a private cost row in the basis brings its bill along as a source (an allocation's
    Beleg reaches the archive through its payment; a tax input has none)."""
    rows = {r.id: r for r in facts.tax_inputs}
    docs = [
        SourceRef(kind="document", id=rows[b.tax_input_id].document_id)
        for b in additions
        if b.tax_year <= tax_year
        and b.tax_input_id in rows
        and rows[b.tax_input_id].document_id is not None
    ]
    if not docs:
        return line
    return line.model_copy(update={"sources": unique([*line.sources, *docs])})


MOVABLE_LABELS = {"einbaukueche": "Einbauküche"}


def _euro_de(amount: Decimal) -> str:
    """12345.6 → "12.345,60 €" (Z42's Einzelangaben are typed as they read)."""
    return f"{cents(amount):,.2f} €".replace(",", "_").replace(".", ",").replace("_", ".")


def _movable_einzelangabe(line: MovableAfaLine, prop) -> str:
    """Z42 asks for Bezeichnung, Anschaffungskosten und -datum, Nutzungsdauer."""
    if line.in_purchase_price and line.from_year == prop.purchase_date.year:
        acquired = f"{prop.purchase_date.month:02d}/{prop.purchase_date.year}"
    else:
        acquired = str(line.from_year)
    return (
        f"{MOVABLE_LABELS.get(line.label, line.label)}: Anschaffungskosten "
        f"{_euro_de(line.basis)}, angeschafft {acquired}, Nutzungsdauer "
        f"{line.useful_life_years} Jahre"
    )


def _merge_rows(rows: list[UnitRow]) -> list[UnitRow]:
    """einnahmen's and vorab's rows of one Wohnung become one (D63: the part before the
    handover is listed under the flat's row)."""
    merged: dict[tuple[str, UUID], UnitRow] = {}
    for row in rows:
        key = (row.wohnung, row.id)
        if key not in merged:
            merged[key] = row
            continue
        a = merged[key]
        merged[key] = a.model_copy(
            update={
                "amount": a.amount + row.amount,
                "pre_handover": a.pre_handover + row.pre_handover,
                "rooms": a.rooms or row.rooms,
                "sources": unique(a.sources + row.sources),
            }
        )
    return list(merged.values())


def _generic(
    facts: DraftFacts, tax_year: int, rule_set: RuleSet, book: LineBook, years: YearIndex
) -> None:
    mapping = rule_set.form.category_lines
    for a, year in with_year_numbers(facts.allocations, rule_set, years):
        if year != tax_year or a.category in RULE_CATEGORIES:
            continue
        key = mapping.get(a.category)
        if key is None:
            continue
        amount = a.amount if key.startswith("income.") else -a.amount
        book.add(key, amount, sources_of(a))


TRAVEL_FREQUENCY_TRIPS = 50  # phase 4b D111: above this, the flat may be a Tätigkeitsstätte


def _private_cost_line(value, rule_set: RuleSet) -> str:
    """A private cost's line: its category's (phase 2 D135, the rule set's category_lines,
    where a confirmed allocation of it would land), else wk.financing_costs for the class
    financing (D134), else wk.other."""
    if value.category is not None:
        key = rule_set.form.category_lines.get(value.category)
        if key is None or not key.startswith("wk."):
            raise ValueError(f"rule set {rule_set.tax_year} books {value.category} on no cost line")
        return key
    return "wk.financing_costs" if value.cost_class == "financing" else "wk.other"


def _paying_sources(
    a: AllocationFact, paying: list[AllocationFact], part: Decimal | None
) -> list[SourceRef]:
    """A private line that paid a private_cost row's bill, as the row's line sources (D161):
    with the part counted on that line when it is the bill's only paying line and paid more."""
    refs = sources_of(a)
    if part is not None and len(paying) == 1 and part < abs(a.amount):
        signed = -part if a.amount < 0 else part
        refs[0] = SourceRef(kind="allocation", id=a.allocation_id, amount=signed)
    return refs


def _private_costs(
    facts: DraftFacts,
    tax_year: int,
    rule_set: RuleSet,
    book: LineBook,
    limit: LimitStatus,
    private: dict[UUID, list[AllocationFact]],
) -> list[DraftWarning]:
    """Phase 4b §5.12, D111: rental costs paid from a private account, summed into wk.other,
    except the class financing (D134), which goes to wk.financing_costs beside the ledger's
    loan_fees (a privately paid Grundschuld notary bill is a Geldbeschaffungskosten).
    travel = trips × km_round_trip × travel_rate_per_km (§9 Abs. 1 S. 3 Nr. 4a S. 2 EStG with
    §5 Abs. 2 BRKG); every other class amount × share, to the cent. More than 50 trips in the
    year adds tax.travel_frequency (info): a near-daily presence can make the flat a
    regelmäßige Tätigkeitsstätte, where only the Entfernungspauschale applies.

    Phase 2 D135: a row whose document is the Beleg of a confirmed allocation (the bill was
    paid from the rental account after all) is not counted, so the bill is never deducted
    twice; tax.private_cost_paid_from_account (warning) names the row and the allocations.

    Phase 3 D137: a repair row the 15 % crossing moved into the AfA basis (limit_exceeded) is
    not booked here; the AfA carries it.

    Phase 6 D161: a private account's line that paid the row's bill (`private`, by bill) joins
    the line's sources after the row and its bill; it is never summed. When the bill's rows on
    this line count less than that one line paid (a Grundbuch bill whose Grundschuld part is a
    financing cost and whose purchase part joins the AfA basis), its source carries the part
    counted here, signed as the payment, so the sources never show the whole payment as the
    line's figure; with several paying lines no part is set (which line paid which part is
    unknown)."""
    warnings = []
    paid_from_account = paid_bills(facts.allocations)
    moved = {
        b.tax_input_id
        for b in limit.basis_additions
        if b.reason == "limit_exceeded" and b.tax_input_id is not None
    }
    rows = [
        r for r in in_force(facts.tax_inputs, TaxInputKind.PRIVATE_COST) if r.tax_year == tax_year
    ]
    trips = 0
    counted: list[tuple[TaxInputFact, str, Decimal]] = []
    for row in rows:
        v = row.value
        paying = paid_from_account.get(row.document_id) if row.document_id else None
        if paying:
            warnings.append(
                warning(
                    WarningCode.TAX_PRIVATE_COST_PAID_FROM_ACCOUNT,
                    unique([*input_sources(row), *(r for a in paying for r in sources_of(a))]),
                    label=row.value.label,
                )
            )
            continue
        if row.id in moved:
            continue  # capitalised by the 15 % crossing (D137)
        if v.cost_class == "travel":
            amount = cents(Decimal(v.trips) * v.km_round_trip * rule_set.travel_rate_per_km)
            trips += v.trips
        else:
            amount = shared(v.amount, row)
        if amount:
            counted.append((row, _private_cost_line(v, rule_set), amount))
    on_line: dict[tuple[str, UUID], Decimal] = {}
    for row, key, amount in counted:
        if row.document_id is not None:
            on_line[(key, row.document_id)] = on_line.get((key, row.document_id), ZERO) + amount
    for row, key, amount in counted:
        paying = private.get(row.document_id, []) if row.document_id else []
        part = on_line.get((key, row.document_id)) if row.document_id else None
        paid = (r for a in paying for r in _paying_sources(a, paying, part))
        refs = unique([*input_sources(row), *paid])
        book.add(key, amount, refs)
    if trips > TRAVEL_FREQUENCY_TRIPS:
        warnings.append(
            warning(
                WarningCode.TAX_TRAVEL_FREQUENCY,
                [ref for r in rows if r.value.cost_class == "travel" for ref in input_sources(r)],
                trips=str(trips),
            )
        )
    return warnings


PROOF_TOLERANCE = proof_match.TOLERANCE


@dataclass(frozen=True)
class _ProofNeed:
    """One part of a bill that needs a proof of payment in a year (D143): the acquisition
    cost rows that carry it, or its private_cost rows. acquisition and private: the amounts
    of all the bill's rows (rules.proof_match), whichever part this is; parts: the cost lines
    its reading states (D150, facts.bill_parts; used only when they sum to the total)."""

    bill: UUID
    source: str
    amount: Decimal
    combined: Decimal
    refs: list[SourceRef]
    name: dict[str, str]
    acquisition: list[Decimal]
    private: list[Decimal]
    parts: list[Decimal]


@dataclass(frozen=True)
class _BillProofs:
    """The evidence that a bill was paid, in two kinds kept apart: the payment_proof
    documents linked to it (D143, None for a proof whose amount was not read) and the
    magnitudes of the confirmed private-account lines that paid it (phase 6 D161). The two
    usually show the same payments (a receipt uploaded for a transfer the bank line also
    shows), so they are never only summed together: a bill is proven by either kind alone,
    or by both together for a bill paid partly each way (D143 amended 15 Nov 2026)."""

    documents: tuple[Decimal | None, ...] = ()
    lines: tuple[Decimal, ...] = ()

    def sets(self) -> list[list[Decimal | None]]:
        """The candidate sets, each non-empty: the documents, the lines, then both."""
        out: list[list[Decimal | None]] = []
        for s in (list(self.documents), list(self.lines)):
            if s:
                out.append(s)
        if self.documents and self.lines:
            out.append([*self.documents, *self.lines])
        return out


def _proven_by(amount: Decimal, proofs: list[Decimal | None]) -> bool:
    if any(p is None for p in proofs):
        return True
    read = [p for p in proofs if p is not None]
    return any(abs(p - amount) <= PROOF_TOLERANCE for p in read) or (
        bool(read) and abs(sum(read, ZERO) - amount) <= PROOF_TOLERANCE
    )


def _proven(amount: Decimal, proofs: _BillProofs) -> bool:
    """D143: a bill is proven by a proof whose amount was not read (the user saw the proof), or
    by one proof's amount or the proofs' sum equal to the bill's within 0.01, taken over the
    document proofs alone, the private lines alone, or both together (_BillProofs)."""
    return any(_proven_by(amount, s) for s in proofs.sets())


def _closest(amount: Decimal, proofs: _BillProofs) -> list[Decimal]:
    """The candidate set whose sum is closest to the bill (documents first on a tie): what
    the warning reports as proof_amount, so the same payment shown by a receipt and by its
    bank line is never reported twice."""
    sets = [[p for p in s if p is not None] for s in proofs.sets()]
    return min(sets, key=lambda s: abs(sum(s, ZERO) - amount)) if sets else []


def _proof_warning(
    need: _ProofNeed, proofs: _BillProofs, unlinked: list[UnlinkedProofFact]
) -> list[DraftWarning]:
    # A bill split into an acquisition cost part and a private_cost part was usually paid in
    # one transfer: a proof of the whole bill (combined) proves both parts.
    if _proven(need.amount, proofs) or _proven(need.combined, proofs):
        return []
    closest = _closest(need.amount, proofs)
    extra = {"proof_amount": money_str(sum(closest, ZERO))} if proofs.sets() else {}
    rests = [r for s in proofs.sets() if (r := _proof_rest(need, s)) is not None]
    rest = min(rests) if rests else None
    if rest is not None:
        extra["proof_rest"] = money_str(rest)
    offer = _proof_offer(need, unlinked)
    if offer is not None:
        assert offer.amount is not None  # _proof_offer offers read amounts only
        extra |= {
            "proof_offer": str(offer.proof_document_id),
            "proof_offer_amount": money_str(offer.amount),
        }
    return [
        warning(
            WarningCode.PAYMENT_PROOF_MISSING,
            unique([SourceRef(kind="document", id=need.bill), *need.refs]),
            document=str(need.bill),
            source=need.source,
            **need.name,
            amount=money_str(need.amount),
            **extra,
        )
    ]


def _proof_rest(need: _ProofNeed, proofs: list[Decimal | None]) -> Decimal | None:
    """D150: what is still to be proven of a bill not yet proven, when every linked proof pays
    one of its parts (rules.proof_match.bill_parts: the cost lines its reading states, summing
    to the combined total) and together they pay less than that total: the combined total
    minus their sum. None when no proof is linked, the bill has no parts, or a proof pays
    none of them (then the amount does not fit, "Betrag passt nicht")."""
    parts = proof_match.bill_parts(need.parts, need.acquisition, need.private)
    read = [p for p in proofs if p is not None]
    if not parts or not read or len(read) != len(proofs):
        return None
    if not all(any(abs(p - part) <= PROOF_TOLERANCE for part in parts) for p in read):
        return None
    paid = sum(read, ZERO)
    if paid >= need.combined - PROOF_TOLERANCE:
        return None
    return need.combined - paid


def _proof_offer(need: _ProofNeed, unlinked: list[UnlinkedProofFact]) -> UnlinkedProofFact | None:
    """D149: the one payment proof linked to no bill whose read amount fits this bill
    (rules.proof_match, as the pre-fill proposes a bill for a proof); None when none or
    several fit, or the bill has a private_cost row without an amount."""
    fitting = [
        p
        for p in unlinked
        if p.amount is not None
        and proof_match.proof_fit(p.amount, need.acquisition, need.private, parts=need.parts)
        is not None
    ]
    return fitting[0] if len(fitting) == 1 else None


def _proof_needs(facts: DraftFacts, tax_year: int) -> list[_ProofNeed]:
    """D143: the parts of bills the draft counts in `tax_year` that need a proof of payment,
    proven or not. A bill a confirmed allocation carries is proven by its bank line. The bills
    that need a proof: an acquisition cost row's document, in the purchase year (the year the
    Nebenkosten were paid), unless a bank line paid the row (paid_by) or the bill; and the
    document of the year's private_cost rows in force, unless a bank line paid the bill (D135:
    then the rows are not counted at all). A row without a document is left to
    acquisition_cost_evidence and afa.cost_row_unpaid. A bill split into both kinds of rows
    is one need per part; combined is the cost rows' amounts plus the private rows'
    value.amount."""
    paid_from_account = paid_bills(facts.allocations)
    cost_bills: dict[UUID, list] = {}
    for row in facts.cost_rows:
        if row.document_id is not None:
            cost_bills.setdefault(row.document_id, []).append(row)
    private = [
        r
        for r in in_force(facts.tax_inputs, TaxInputKind.PRIVATE_COST)
        if r.document_id is not None and r.document_id not in paid_from_account
    ]
    combined: dict[UUID, Decimal] = {}
    for bill, rows in cost_bills.items():
        combined[bill] = sum((r.amount for r in rows), ZERO)
    for r in private:
        if r.value.amount is not None:
            combined[r.document_id] = combined.get(r.document_id, ZERO) + r.value.amount

    def parts(bill: UUID) -> list[Decimal]:
        return list(facts.bill_parts.get(bill, []))

    def amounts(bill: UUID) -> tuple[list[Decimal], list[Decimal], bool]:
        rows = [r for r in private if r.document_id == bill]
        known = all(r.value.amount is not None for r in rows)
        return (
            [r.amount for r in cost_bills.get(bill, [])],
            [r.value.amount for r in rows if r.value.amount is not None],
            known,
        )

    out: list[_ProofNeed] = []
    purchase = facts.property.purchase_date
    if purchase is not None and purchase.year == tax_year:
        for bill, rows in cost_bills.items():
            if bill in paid_from_account or any(r.paid_by for r in rows):
                continue
            rows.sort(key=lambda r: str(r.id))
            acquisition, private_amounts, known = amounts(bill)
            out.append(
                _ProofNeed(
                    bill=bill,
                    source="acquisition_cost",
                    amount=sum((r.amount for r in rows), ZERO),
                    combined=combined[bill],
                    refs=[SourceRef(kind="acquisition_cost", id=r.id) for r in rows],
                    name={"kind": rows[0].kind.value},
                    acquisition=acquisition if known else [],
                    private=private_amounts if known else [],
                    parts=parts(bill),
                )
            )

    counted = {r.document_id for r in private if r.tax_year == tax_year}
    for bill in sorted(counted, key=str):
        rows = sorted((r for r in private if r.document_id == bill), key=lambda r: str(r.id))
        acquisition, private_amounts, known = amounts(bill)
        out.append(
            _ProofNeed(
                bill=bill,
                source="private_cost",
                amount=sum((r.value.amount for r in rows if r.value.amount is not None), ZERO),
                combined=combined.get(bill, ZERO),
                refs=[SourceRef(kind="tax_input", id=r.id) for r in rows],
                name={"label": rows[0].value.label},
                acquisition=acquisition if known else [],
                private=private_amounts if known else [],
                parts=parts(bill),
            )
        )
    return out


def _proofs_by_bill(facts: DraftFacts) -> dict[UUID, _BillProofs]:
    """The proofs per bill: its payment_proof documents' amounts (D143), and, since phase 6
    D161, the magnitude of each confirmed private-account line that paid it (a bank line of any
    own account proves the bill, as the rental account's matched line always has), kept as
    two kinds (_BillProofs)."""
    documents: dict[UUID, list[Decimal | None]] = {}
    for p in facts.payment_proofs:
        documents.setdefault(p.bill_document_id, []).append(p.amount)
    lines = {
        bill: [abs(a.amount) for a in rows]
        for bill, rows in private_payments(facts.allocations).items()
    }
    return {
        bill: _BillProofs(tuple(documents.get(bill, [])), tuple(lines.get(bill, [])))
        for bill in documents.keys() | lines.keys()
    }


def bills_without_proof(facts: DraftFacts, tax_year: int) -> list[UUID]:
    """Phase 3 D149: the bills whose payment_proof.missing the draft of `tax_year` raises
    (the same test, _proof_needs and _proven), each once, by id: what a payment proof
    uploaded without a bill may pay."""
    proofs = _proofs_by_bill(facts)
    return sorted(
        {
            need.bill
            for need in _proof_needs(facts, tax_year)
            if not (
                _proven(need.amount, proofs.get(need.bill, _BillProofs()))
                or _proven(need.combined, proofs.get(need.bill, _BillProofs()))
            )
        },
        key=str,
    )


def _payment_proofs(facts: DraftFacts, tax_year: int) -> list[DraftWarning]:
    """Phase 3 D143: every bill the draft counts has its proof of payment; a bill without one
    still counts and raises payment_proof.missing (a to-do with „Zahlungsnachweis hochladen“),
    one per part of the bill (_proof_needs); a proof of the combined total proves both parts.
    D149: when exactly one payment proof linked to no bill (facts.unlinked_proofs) fits the
    bill by its amount, the warning offers it (params proof_offer, proof_offer_amount), for
    the to-do's „Vorhandenen Nachweis zuordnen“. D150: when the linked proofs each pay one of
    the bill's parts but not all of it, the warning says what is still missing (proof_rest,
    _proof_rest)."""
    proofs = _proofs_by_bill(facts)
    unlinked = sorted(facts.unlinked_proofs, key=lambda p: str(p.proof_document_id))
    out: list[DraftWarning] = []
    for need in _proof_needs(facts, tax_year):
        out += _proof_warning(need, proofs.get(need.bill, _BillProofs()), unlinked)
    return out


def _open(
    facts: DraftFacts,
    tax_year: int,
    rule_set: RuleSet,
    rules_open: OpenLines,
    years: YearIndex,
) -> OpenLines:
    open_cats = set(rule_set.form.open)
    rows = [
        a
        for a, year in with_year_numbers(facts.allocations, rule_set, years)
        if year == tax_year and a.category in open_cats
    ]
    return OpenLines(
        count=len(rows) + rules_open.count + facts.pending.count,
        sum=sum((a.amount for a in rows), ZERO) + rules_open.sum + facts.pending.sum,
    )


def _moved(
    facts: DraftFacts, tax_year: int, rule_set: RuleSet, years: YearIndex
) -> list[MovedPayment]:
    out = []
    for a, year in with_year_numbers(facts.allocations, rule_set, years):
        if year != a.booking_date.year and tax_year in (year, a.booking_date.year):
            r = tax_year_of(a, rule_set)
            out.append(
                MovedPayment(
                    allocation_id=a.allocation_id,
                    booking_date=a.booking_date,
                    category=a.category,
                    amount=a.amount,
                    tax_year=r.year,
                    rule=r.rule,
                )
            )
    return out


def _coverage(facts: DraftFacts, tax_year: int) -> Coverage:
    prop = facts.property
    owned = owned_months(prop.purchase_date, prop.ownership_ended_on, tax_year)
    ends = [c.covered_through for c in facts.coverage]
    through = None if not ends or any(e is None for e in ends) else min(ends)
    covered = 0
    if through is not None and owned:
        first = prop.purchase_date.month if prop.purchase_date.year == tax_year else 1
        for month in range(first, first + owned):
            nxt = date(tax_year + (month == 12), month % 12 + 1, 1)
            last_day = date.fromordinal(nxt.toordinal() - 1)
            if last_day <= through:
                covered += 1
    return Coverage(months_owned=owned, months_covered=covered, covered_through=through)


def _missing_documents(facts: DraftFacts, rule_set: RuleSet, tax_year: int) -> list[ChecklistItem]:
    if facts.checklist is None or facts.today is None:
        return []
    # D142: a deposit line counts only with the property set, as the checklist service reads
    # it (an account line without a property cannot be split to a tenancy of it), so the
    # Dokumente checklist and this list agree.
    allocations = [
        ChecklistAllocation(
            id=a.allocation_id,
            category=a.category,
            amount=a.amount,
            booking_date=a.booking_date,
            tax_year=year_of(a, rule_set),
            document_id=a.document_id,
            tenancy_id=a.tenancy_id,
            transaction_id=a.transaction_id,
        )
        for a in facts.allocations
        if a.category is not C.DEPOSIT_IN or a.property_id == facts.property.id
    ]
    market_rents = [
        ChecklistMarketRent(
            id=r.id,
            unit_id=r.unit_id,
            valid_from=r.value.valid_from,
            supersedes_id=r.supersedes_id,
            withdrawn=r.withdrawn,
        )
        for r in facts.tax_inputs
        if r.kind is TaxInputKind.MARKET_RENT
    ]
    checklist = ChecklistFacts.model_validate(
        facts.checklist.model_dump() | {"allocations": allocations, "market_rents": market_rents}
    )
    return build_checklist(checklist, tax_year, facts.today)


def _header(facts: DraftFacts) -> DraftHeader:
    prop = facts.property
    area, _ = flat_area(facts)
    return DraftHeader(
        address=prop.address,
        aktenzeichen=prop.grundsteuer_reference,
        contract_date=prop.notarized_on,
        transfer_date=prop.purchase_date,
        completed=prop.build_year,
        sold=prop.ownership_ended_on,
        living_area_m2=area if area > 0 else None,
    )


def _cut_line(reduced, book: LineBook) -> None:
    """Z87: the Kürzung the Finanzamt would make, proposed only below 50 % (D61). With several
    Wohnungen below it, the largest is proposed (no fixture yet)."""
    partial = [c for c in reduced.checks if c.cut_percent is not None]
    if partial:
        worst = max(partial, key=lambda c: c.cut_percent)
        book.add("reduced_rent.cut_percent", Decimal(worst.cut_percent), worst.sources)


def draft(
    facts: DraftFacts, tax_year: int, rule_set: RuleSet, *, years: YearIndex | None = None
) -> AnlageVDraft:
    """`years`: a run's YearIndex of facts.allocations (a projection drafts the same facts for
    several years); without one, or one that does not serve these allocations, the draft
    builds its own. Either way each allocation's §5.1 year is computed once per draft, not once
    per rule (phase 10 §7.3 (3)); the draft is the same."""
    prop = facts.property
    form = rule_set.form
    warnings: list[DraftWarning] = []
    given = years if years is not None and years.serves(facts.allocations, rule_set) else None
    # Phase 6 D161: every rule sums the rental account's rows; a private account's line that
    # paid a bill is that bill's proof and a source of its private_cost row, never a cost.
    full, private = facts, private_payments(facts.allocations)
    facts = rental_only(facts)
    index = given.rental() if given is not None else YearIndex.of(facts.allocations, rule_set)

    # 1. The 15 % status and the AfA it changes.
    limit = limit_status(
        LimitFacts(
            afa=afa_facts(facts),
            allocations=facts.allocations,  # every Beleg a bank line paid (D137)
            tax_inputs=facts.tax_inputs,
        ),
        tax_year,
        rule_set,
        years=index,
    )
    building = afa_facts(facts, _additions(facts, rule_set, limit, index))
    afa_line = _with_bills(afa(building, tax_year, rule_set), facts, building.additions, tax_year)
    book = LineBook()
    if afa_line.amount:
        book.add("wk.afa", afa_line.amount, afa_line.sources)
    warnings += afa_line.warnings + limit.warnings
    movable = [m for m in movable_afa(building, tax_year) if m.months]
    for m in movable:  # D80: Z42–45, one Einzelangabe per asset
        if m.amount:
            book.add(
                "wk.afa_movable",
                m.amount,
                m.sources,
                einzelangaben=[_movable_einzelangabe(m, prop)],
            )
        warnings += m.warnings

    # 2. The line rules.
    results: list[RuleLines] = [
        einnahmen.lines(facts, tax_year, rule_set, years=index),
        vorab.split(facts, tax_year, rule_set, years=index),
        schuldzinsen.lines(facts, tax_year, rule_set, years=index),
        erhaltungsaufwand.lines(facts, tax_year, rule_set, limit=limit, years=index),
        hausgeld.lines(facts, tax_year, rule_set, years=index),
    ]
    rows: list[UnitRow] = []
    tracked: list[TrackedAmount] = []
    pre_handover: list[SourceRef] = []
    rules_open = OpenLines(count=0)
    for r in results:
        book.merge(line for line in r.lines if line.key != "income.rent_total")
        rows += r.unit_rows
        tracked += r.tracked
        pre_handover += r.pre_handover
        rules_open = OpenLines(
            count=rules_open.count + r.excluded_open.count, sum=rules_open.sum + r.excluded_open.sum
        )
        warnings += r.warnings
    _generic(facts, tax_year, rule_set, book, index)
    warnings += _private_costs(facts, tax_year, rule_set, book, limit, private)
    warnings += price_renovation.lines(facts, building, tax_year, book, limit)  # D287
    warnings += _payment_proofs(full, tax_year)  # D143, D161

    rows = _merge_rows(rows)
    if rows:
        book.add(
            "income.rent_total",
            sum((row.amount for row in rows), ZERO),
            [s for row in rows for s in row.sources],
        )
    living_missing = [w for w in warnings if w.code is WarningCode.INCOME_LIVING_AREA_MISSING]
    if not living_missing and any(
        r.wohnung == "property" and r.area_source == "units" for r in rows
    ):
        warnings.append(
            warning(
                WarningCode.INCOME_LIVING_AREA_MISSING, [SourceRef(kind="property", id=prop.id)]
            )
        )

    reduced = reduced_rent_check(facts, tax_year, rule_set, years=index)
    warnings += reduced.warnings
    _cut_line(reduced, book)

    for a, year in with_year_numbers(facts.allocations, rule_set, index):
        if year == tax_year and "year_end_straddle" in tax_year_of(a, rule_set).notes:
            warnings.append(
                warning(
                    WarningCode.YEAR_END_STRADDLE,
                    [SourceRef(kind="allocation", id=a.allocation_id)],
                    booking_date=a.booking_date.isoformat(),
                    value_date=a.value_date.isoformat() if a.value_date else "",
                )
            )

    excluded = _open(facts, tax_year, rule_set, rules_open, index)
    if excluded.count > 0:
        warnings.append(
            warning(
                WarningCode.DRAFT_OPEN_LINES_EXCLUDED,
                count=str(excluded.count),
                sum=money_str(excluded.sum),
            )
        )
    if form.status is FormStatus.PROVISIONAL:
        warnings.append(
            warning(
                WarningCode.DRAFT_FORM_PROVISIONAL,
                [SourceRef(kind="rule")],
                form_year=str(form.form_year),
            )
        )

    # 3. Totals in cents and in whole euros (D60).
    rounded_rows = [
        whole_euros(row.amount, form.lines["income.rent_units"].rounding) for row in rows
    ]

    def rounded(key: str) -> int:
        if key == "income.rent_total":
            return sum(rounded_rows)
        return whole_euros(book.amount(key), form.lines[key].rounding)

    income = cents(sum((book.amount(k) for k in INCOME_KEYS), ZERO))
    costs = cents(sum((book.amount(k) for k in COST_KEYS), ZERO))
    income_eur = sum(rounded(k) for k in INCOME_KEYS if k in book)
    costs_eur = sum(rounded(k) for k in COST_KEYS if k in book)
    totals = DraftTotals(
        income=income,
        costs=costs,
        result=income - costs,
        income_rounded=income_eur,
        costs_rounded=costs_eur,
        result_rounded=income_eur - costs_eur,
    )
    shares = [o.share for o in facts.owners]
    owners = [
        OwnerResult(owner_id=o.owner_id, share=o.share, amount=cents_part, amount_rounded=eur)
        for o, cents_part, eur in zip(
            facts.owners,
            split_cents(totals.result, shares),
            split_euros(totals.result_rounded, shares),
            strict=True,
        )
    ]

    # 4. The lines in form order.
    fixed = {
        "income.total": (totals.income, totals.income_rounded),
        "wk.total": (totals.costs, totals.costs_rounded),
        "result.surplus": (totals.result, totals.result_rounded),
    }
    for key, owner in zip(OWNER_KEYS, owners, strict=False):
        fixed[key] = (owner.amount, owner.amount_rounded)
    by_key = {line.key: line for line in book.lines()}
    lines: list[DraftLine] = []
    for key, form_line in form.lines.items():
        if form_line.kind == "header":
            continue
        placement = {
            "zeile_from": form_line.zeile_from,
            "zeile": form_line.zeile,
            "kennzahl": form_line.kennzahl,
            "label": form_line.label,
        }
        if key in fixed:
            amount, eur = fixed[key]
            lines.append(DraftLine(key=key, amount=amount, amount_rounded=eur, **placement))
            continue
        line = by_key.get(key)
        if line is None or not (line.ticked or line.provisional or line.amount):
            continue
        lines.append(
            DraftLine(
                **line.model_dump(),
                amount_rounded=None if line.amount is None else rounded(key),
                **placement,
            )
        )

    return AnlageVDraft(
        property_id=prop.id,
        tax_year=tax_year,
        rule_set=RuleSetStamp(
            tax_year=rule_set.tax_year,
            version=rule_set.version,
            form_year=form.form_year,
            form_status=form.status,
        ),
        header=_header(facts),
        lines=lines,
        unit_rows=rows,
        totals=totals,
        owners=owners,
        afa=afa_line,
        movable_assets=movable,
        tracked_not_deductible=tracked,
        moved_to_other_year=_moved(facts, tax_year, rule_set, index),
        pre_handover=pre_handover,
        excluded_open=excluded,
        warnings=warnings,
        missing_documents=_missing_documents(facts, rule_set, tax_year),
        limit_15=limit,
        reduced_rent=reduced,
        coverage=_coverage(facts, tax_year),
        tax_free_from=None
        if prop.notarized_on is None
        else tax_free_from(prop.notarized_on, rule_set),
    )
