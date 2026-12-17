"""The document finder of phase 11 (docs/phases/phase-11.md §6.3, D679, D681, D682). Pure, no
I/O, Decimal throughout; nothing is written here.

Input: the stored documents of the six deduction subtypes (`FinderDocument`: the typing a
person applied, the stated values of the current reading), the bank lines whose Beleg each
one is (any year), the year's lines and the line candidates of rules/tax/deductions/matchers.
Output: the year's candidates with the documents joined in. Every figure is a value the
document states (read with page and quote) or a sum of such values; the rule decides the rest
(rules/tax/deductions/decide.py).

**Which kind.** A document's subtype names its kinds through the catalogue's document signals
(`document_subtypes`): a signal with words takes the document when one of its words is in the
document's own texts (service text, subject, sender, items, title); a signal without words is
the fallback. Two kinds whose words both match, or none and no fallback (a §35a bill that says
neither cleaning nor a trade): the first kind, with the class its preset fixes left out, so the
person picks it (decide asks a preset the finder left out).

**The own home's statement (D681).** A statement with a property linked, or whose address the
reading kept (a general reading keeps only a property's, D96), is the let flat's paper and
yields nothing here. Otherwise its positions are sorted by the catalogue's statement words
(anywhere in the text, `statement_never` first): one `household_services` candidate per class
with `source: nebenkostenabrechnung`, its positions as items and the household's share as
`paid`. Its labour is the share when every position of the class has a `labour_only` word,
else asked (a Handwerker position holds material too). A printed §35a statement wins over the
words: the classes and their labour are then the statement's lines. Positions that match no
word are one more candidate (`item_key` unsorted) whose class and labour the person gives.
The tax year is the typing's year when a person set one, else the year the statement arrived
(Q-O414 (a)).

**One candidate per cost (D679).**
1. A document that is the Beleg of a bank line is that line's candidate (the document is its
   evidence, its key the line's): on the rental account, in a code D293, D401 or D161 owns or
   in a never code, it is no candidate at all (the owner of that line proposes it); a line in
   another year makes it that year's. A summed candidate (an insurer's premiums) takes the
   document as evidence and its insurance type.
2. A document no line names, whose amount (± 0.01) a debit of the year in a D293 code of the
   same target pays, is D293's; one whose amount a line candidate of the same target holds
   joins that candidate as its evidence.
3. A live decision taken on the document's own candidate before it was matched stays: the
   document keeps its own key and takes the line in (`live`, the keys whose stored row is a
   decision in force), also when the line is booked in a code D293 owns (D293 then leaves
   that line out, services/deductions.booked_feed (3)); a decision stored in another year
   comes with it (C10: a December bill paid in January).
4. A cash payment (the bill says so) is `paid_in_cash`: not deductible for §35a (Abs. 5 S. 3).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from uuid import UUID

from hausbuch.rules.extraction_parse import normalize_value
from hausbuch.rules.household.taxonomy import TAXONOMY
from hausbuch.rules.tax.anlage_n._base import ZERO, cents
from hausbuch.rules.tax.deductions.decide import NO_RULES_ITEM, tax_year_of
from hausbuch.rules.tax.deductions.matchers import (
    LABEL_MAX,
    OWNED_ELSEWHERE,
    _has,
    _only_owner,
    candidate_key,
    prefill,
)
from hausbuch.schemas.deductions import (
    DeductionCatalogue,
    DeductionKind,
    FinderDocument,
    FinderLine,
    Found,
    StatementItem,
)
from hausbuch.schemas.enums import AccountPurpose, DocumentSubtype

S = DocumentSubtype
SUBTYPES = frozenset(
    {
        S.HOUSEHOLD_SERVICES_INVOICE,
        S.WORK_EXPENSE_INVOICE,
        S.DONATION_RECEIPT,
        S.CHILDCARE_INVOICE,
        S.INSURANCE_CONTRIBUTION_CERTIFICATE,
        S.OWN_HOME_COSTS_STATEMENT,
    }
)
STATEMENT_SOURCE = "nebenkostenabrechnung"
UNSORTED = "unsorted"
SAME_AMOUNT = Decimal("0.01")  # D679 (3)
_CLASS_KIND = {
    "haushaltsnah": "services_haushaltsnah",
    "handwerker": "services_handwerker",
    "minijob": "services_minijob",  # a printed Beschäftigungsverhältnis line (C12)
}
NO_RULES = NO_RULES_ITEM  # the item of a statement whose year has no catalogue (C2)
LABOUR_TO_CONFIRM = "deduction.labour_to_confirm"
YEAR_UNKNOWN = "deduction.year_unknown"
NO_RULES_FOR_YEAR = "deduction.no_rules_for_year"
MEMBERSHIP_FEE = "deduction.membership_fee"
_YEAR = re.compile(r"\b(19[5-9][0-9]|20[0-9][0-9])\b")
_TEXT_FIELDS = ("service_text", "subject", "sender", "title")
SERVICE_TEXT_MAX = 200  # HouseholdServicesFact.service_text


# --- Values as read ------------------------------------------------------------------------


def _money(raw: object) -> Decimal | None:
    """A stored money value ("640.00") or an item's amount as printed ("640,00 €")."""
    if raw is None:
        return None
    try:
        return Decimal(normalize_value(str(raw), "money"))
    except (ValueError, InvalidOperation):
        return None


def _day(raw: object) -> date | None:
    try:
        return date.fromisoformat(str(raw)) if raw else None
    except ValueError:
        return None


def _text(raw: object, limit: int = LABEL_MAX) -> str | None:
    text = " ".join(str(raw).split())[:limit].strip() if raw is not None else ""
    return text or None


def _items(raw: object) -> list[list[str]]:
    """A list field's items split on „|“ (`text | amount` and the like)."""
    if not isinstance(raw, list):
        return []
    return [[" ".join(p.split()) for p in str(item).split("|")] for item in raw if item]


# --- The own home's statement (D681) -----------------------------------------------------------


@dataclass
class StatementClass:
    service_class: str  # haushaltsnah | handwerker | unsorted
    share: Decimal  # the household's share of its positions (the certificate's labour)
    labour: Decimal | None  # None: asked
    positions: list[tuple[str, Decimal]] = field(default_factory=list)
    certified: bool = False


@dataclass
class StatementSort:
    classes: list[StatementClass] = field(default_factory=list)
    never: list[str] = field(default_factory=list)
    ask: list[tuple[str, Decimal]] = field(default_factory=list)


def _contains(words: Sequence[str], text: str) -> bool:
    low = text.lower()
    return any(w.lower() in low for w in words)


def _certificate_class(text: str) -> str | None:
    low = text.lower()
    if "beschäftigung" in low:
        return "minijob"  # §35a Abs. 1: a haushaltsnahes Beschäftigungsverhältnis (C12)
    if "handwerk" in low:
        return "handwerker"
    if "haushaltsnah" in low or "dienstleistung" in low:
        return "haushaltsnah"
    return None


def sort_statement(
    positions: Sequence[tuple[str, Decimal]],
    certified: Sequence[tuple[str, Decimal, str]],
    catalogue: DeductionCatalogue,
) -> StatementSort:
    """The statement's positions by class (the module docstring): `certified` are the printed
    §35a statement's lines (text, labour, class as printed)."""
    out = StatementSort()
    never_words = catalogue.statement_never
    for text, _ in positions:
        if _contains(never_words, text):
            out.never.append(text)
    if certified:
        by: dict[str, StatementClass] = {}
        for text, amount, printed in certified:
            cls = _certificate_class(printed) or _certificate_class(text)
            if cls is None:
                out.ask.append((text, amount))
                continue
            entry = by.setdefault(cls, StatementClass(cls, ZERO, ZERO, certified=True))
            entry.share += amount
            entry.labour = (entry.labour or ZERO) + amount
        out.classes = [by[c] for c in ("haushaltsnah", "handwerker", "minijob") if c in by]
        return out
    words = {
        cls: catalogue.kind(key).statement_words
        for cls, key in _CLASS_KIND.items()
        if any(k.key == key for k in catalogue.kinds)
    }
    sorted_: dict[str, list[tuple[str, Decimal, bool]]] = {}
    for text, amount in positions:
        if text in out.never:
            continue
        for cls in ("haushaltsnah", "handwerker"):
            hits = [w for w in words.get(cls, []) if w.word.lower() in text.lower()]
            if hits:
                labour_only = all(w.labour_only for w in hits)
                sorted_.setdefault(cls, []).append((text, amount, labour_only))
                break
        else:
            out.ask.append((text, amount))
    for cls in ("haushaltsnah", "handwerker"):
        rows = sorted_.get(cls)
        if not rows:
            continue
        share = sum((a for _, a, _ in rows), ZERO)
        labour = share if all(only for _, _, only in rows) else None
        out.classes.append(StatementClass(cls, share, labour, [(t, a) for t, a, _ in rows]))
    return out


def statement_positions(raw: object) -> list[tuple[str, Decimal]]:
    out = []
    for parts in _items(raw):
        amount = _money(parts[1]) if len(parts) >= 2 else None
        if parts[0] and amount is not None:
            out.append((parts[0], amount))
    return out


def certified_lines(raw: object) -> list[tuple[str, Decimal, str]]:
    out = []
    for parts in _items(raw):
        amount = _money(parts[1]) if len(parts) >= 2 else None
        if parts[0] and amount is not None:
            out.append((parts[0], amount, parts[2] if len(parts) >= 3 else ""))
    return out


def is_rental_paper(doc: FinderDocument) -> bool:
    """D681: a statement linked to a property, or whose read address the reading kept (only a
    property's is kept), is the let flat's and keeps the rental's flow."""
    return doc.property_linked or doc.address_read


def statement_year(doc: FinderDocument) -> int:
    """Q-O414 (a): the year the statement arrived, unless a person set the typing's year."""
    return doc.tax_year if doc.tax_year is not None else doc.received_on.year


def _statement_found(doc: FinderDocument, catalogue: DeductionCatalogue) -> list[Found]:
    if is_rental_paper(doc):
        return []
    sort = sort_statement(
        statement_positions(doc.fields.get("positions")),
        certified_lines(doc.fields.get("certified_35a")),
        catalogue,
    )
    classes = list(sort.classes)
    if sort.ask:
        share = sum((a for _, a in sort.ask), ZERO)
        classes.append(StatementClass(UNSORTED, share, None, list(sort.ask)))
    year = statement_year(doc)
    # Step 4 (frame 35): the positions that never count, shown on each class's card
    never_items = [
        StatementItem(label=t[:LABEL_MAX], amount=cents(a))
        for t, a in statement_positions(doc.fields.get("positions"))
        if t in sort.never
    ]
    out = []
    for c in classes:
        kind = catalogue.kind(_CLASS_KIND.get(c.service_class, "services_handwerker"))
        key = candidate_key(year, kind.key, f"doc:{doc.document_id}:{c.service_class}")
        value: dict = {
            "paid_to_account": True,
            "source": STATEMENT_SOURCE,
        }
        if c.service_class != UNSORTED:
            value["service_class"] = c.service_class
        if c.labour is not None:
            value["labour_cost"] = str(cents(c.labour))
        # C7: no word makes a class ready while the BMF list is unverified; a labour the
        # words gave (not a printed §35a figure) is proposed for the person to confirm.
        confirm = c.labour is not None and not c.certified
        items = [{"label": t[:LABEL_MAX], "amount": str(cents(a))} for t, a in c.positions]
        if items:
            value["items"] = items[:50]
        if doc.title:
            value["payee_label"] = doc.title[:LABEL_MAX]
        out.append(
            Found(
                key=key,
                deduction_key=kind.key,
                tax_year=year,
                document_id=doc.document_id,
                item_key=c.service_class,
                payee=doc.title,
                paid=cents(c.share),
                first_date=doc.received_on,
                reason={
                    "code": "deduction.own_home_statement",
                    "params": {
                        "class": c.service_class,
                        "certified": "true" if c.certified else "false",
                        "never": str(len(sort.never)),
                    },
                },
                value=value,
                document_ids=[doc.document_id],
                ask_code=LABOUR_TO_CONFIRM if confirm else None,
                ask_fields=["labour_cost"] if confirm else [],
                never_items=never_items,
            )
        )
    return out


def _no_rules_found(
    doc: FinderDocument, tax_year: int, year: int, catalogue: DeductionCatalogue
) -> list[Found]:
    """C2 (the orchestrator's decision): a statement whose year has no catalogue is one to-do in
    the year it arrived, the year asked, never nothing."""
    if is_rental_paper(doc):
        return []
    never = catalogue.statement_never
    share = sum(
        (a for t, a in statement_positions(doc.fields.get("positions")) if not _contains(never, t)),
        ZERO,
    )
    kind = catalogue.kind(_CLASS_KIND["haushaltsnah"])
    return [
        Found(
            key=candidate_key(tax_year, kind.key, f"doc:{doc.document_id}:{NO_RULES}"),
            deduction_key=kind.key,
            tax_year=tax_year,
            document_id=doc.document_id,
            item_key=NO_RULES,
            payee=doc.title,
            paid=cents(share),
            first_date=doc.received_on,
            reason={"code": "deduction.own_home_statement", "params": {"class": NO_RULES}},
            value={"paid_to_account": True, "source": STATEMENT_SOURCE},
            document_ids=[doc.document_id],
            ask_code=NO_RULES_FOR_YEAR,
            ask_fields=["tax_year"],
            ask_params={"year": str(year)},
            ask_only=True,
        )
    ]


# --- The five tax documents ------------------------------------------------------------------


def _document_text(doc: FinderDocument) -> str:
    parts = [str(doc.fields.get(n) or "") for n in _TEXT_FIELDS]
    parts += [p[0] for p in _items(doc.fields.get("items")) if p]
    parts.append(doc.title or "")
    return " ".join(p for p in parts if p)


def document_kind(
    doc: FinderDocument, catalogue: DeductionCatalogue
) -> tuple[DeductionKind | None, bool]:
    """The document's kind and whether its words decided it (the module docstring)."""
    text = _document_text(doc)
    worded: list[DeductionKind] = []
    plain: list[DeductionKind] = []
    first: DeductionKind | None = None
    for kind in catalogue.kinds:
        for signal in kind.signals:
            if doc.subtype not in signal.document_subtypes:
                continue
            first = first or kind
            if not signal.purpose_words:
                plain.append(kind)
            elif _has(signal.purpose_words, text) and kind not in worded:
                worded.append(kind)
    if len(worded) == 1:
        return worded[0], True
    if not worded and plain:
        return plain[0], True
    return first, False


# Code reads the insurer's printed type (§10 Abs. 1 Nr. 3a); basic health and care cover is the
# wage certificate's (Nr. 3), never a candidate. Checked in order, on the lower-case text.
_SUPPLEMENTARY = (
    "zahnzusatz",
    "krankenzusatz",
    "zusatzversicherung",
    "pflegezusatz",
    "auslandsreisekranken",
)
_INSURANCE_TYPES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("kfz", "haftpflicht"), "car_liability"),
    (("kraftfahrzeug", "haftpflicht"), "car_liability"),
    (("haftpflicht",), "liability"),
    (("unfall",), "accident"),
    (("berufsunfähig",), "disability"),
    (("erwerbsunfähig",), "disability"),
    (("risikoleben",), "term_life"),
)
_BASIC_HEALTH = ("kranken", "pflege")


def insurance_type(printed: object) -> tuple[str | None, bool]:
    """(the InsuranceType, whether the certificate is basic health or care cover only). A
    supplementary health cover is named as one (Zahnzusatz, Krankenzusatz, a travel health
    cover); then the other types' words (an accident cover with a hospital allowance is the
    accident one); any other health or care word is the basic cover, a „Zusatzbeitrag“
    included (C8)."""
    low = (str(printed) if printed else "").lower()
    if any(w in low for w in _SUPPLEMENTARY):
        return "supplementary_health", False
    for words, kind in _INSURANCE_TYPES:
        if all(w in low for w in words):
            return kind, False
    return None, any(w in low for w in _BASIC_HEALTH)


def _owner(doc: FinderDocument, kind: DeductionKind) -> UUID | None:
    if kind.scope == "owner" and len(doc.owner_ids) == 1:
        return doc.owner_ids[0]
    return None


def _document_found(doc: FinderDocument, catalogue: DeductionCatalogue) -> list[Found]:
    """The candidate of one of the five tax documents, before any line is joined in; its
    subject the document, its year the payment date read, else its date, else the year it
    arrived (§8.1)."""
    kind, decided = document_kind(doc, catalogue)
    if kind is None or kind.target.action is not None:
        return []
    f = doc.fields
    value: dict = dict(kind.target.preset)
    paid: Decimal | None = None
    paid_on: date | None = None
    paid_in_cash = False
    payee: str | None = None
    covered_year: int | None = None
    year_asked = False
    ask_code: str | None = None
    ask_fields: list[str] = []
    match kind.target.kind:
        case "household_services":
            value["source"] = "own_invoice"
            value.pop("paid_to_account", None)  # known once a bank line pays it
            if not decided:
                value.pop("service_class", None)  # the person picks the class
            payee = _text(f.get("sender"))
            if payee:
                value["payee_label"] = payee
            service = _text(f.get("service_text") or f.get("subject"), SERVICE_TEXT_MAX)
            if service:
                value["service_text"] = service
            labour = _money(f.get("labour_cost"))
            if labour is not None:
                value["labour_cost"] = str(labour)
            paid = _money(f.get("amount_total"))
            paid_in_cash = bool(_text(f.get("paid_in_cash")))
        case "work_equipment" | "training":
            items = [p for p in _items(f.get("items")) if p and p[0]]
            single = items[0] if len(items) == 1 else None
            paid = _money(f.get("amount_total"))
            if paid is None and single is not None and len(single) >= 2:
                paid = _money(single[1])
            label = _text(
                (single[0] if single else None) or f.get("subject") or doc.title or f.get("sender")
            )
            payee = _text(f.get("sender"))
            paid_on = _day(f.get("purchase_date"))
            if kind.target.kind == "work_equipment":
                value |= {"label": label or kind.label_de}
                if paid is not None and paid > 0:
                    value["gross"] = str(paid)
                bought = paid_on or doc.document_date
                if bought is not None:
                    value["bought_on"] = bought.isoformat()
            else:
                value |= {"label": label or kind.label_de}
                if paid is not None:
                    value["amount"] = str(paid)
        case "special_expense":
            paid = _money(f.get("amount"))
            paid_on = _day(f.get("donation_date"))
            payee = _text(f.get("recipient"))
            if paid is not None:
                value["amount"] = str(paid)
            if payee:
                value["recipient_label"] = payee
            # C1/S2: the year of the donation day; a Sammelbestätigung's period read in its
            # place („01.01.2026 – 31.12.2026“) is the year it covers; else asked
            if paid_on is None:
                covered_year = covered(f.get("donation_date"))
            year_asked = paid_on is None and covered_year is None
            if is_membership_fee(f.get("is_membership_fee")):
                ask_code, ask_fields = MEMBERSHIP_FEE, ["membership_fee_deductible"]  # C6
        case "childcare_cost":
            value.pop("paid_to_account", None)
            total = _money(f.get("amount"))
            meals = _money(f.get("meals_amount")) or ZERO
            paid = total
            payee = _text(f.get("provider"))
            if total is not None:
                value["amount"] = str(cents(max(ZERO, total - meals)))  # meals never count
            if payee:
                value["payee_label"] = payee
            # C1/S2: the year the bill covers (its period names one year), else asked
            covered_year = covered(f.get("period"))
            year_asked = covered_year is None
        case "other_insurance":
            printed = f.get("insurance_type")
            itype, basic = insurance_type(printed)
            if basic:
                return []  # health and care cover: the wage certificate's (§10 Abs. 1 Nr. 3)
            paid = _money(f.get("premium_year"))
            # C4: the insurer's name when the reading has it, else the document's title
            payee = _text(f.get("sender") or f.get("provider") or doc.title)
        case _:
            return []
    year_read = f.get("tax_year")
    if kind.target.kind == "other_insurance" and isinstance(year_read, int):
        year = year_read
    elif covered_year is not None:
        year = covered_year
    else:
        year = tax_year_of(paid_on, doc.document_date, doc.received_on)
    if year_asked:
        # Shown in the year of its date, the year asked (§8.1 as amended 14 Dec 2026)
        ask_code, ask_fields = ask_code or YEAR_UNKNOWN, [*ask_fields, "tax_year"]
    key = candidate_key(year, kind.key, f"doc:{doc.document_id}")
    if kind.target.kind == "other_insurance":
        item: dict = {"amount": str(paid or ZERO), "candidate_id": str(key)}
        if itype is not None:
            item["insurance_type"] = itype
        if payee:
            item["payee_label"] = payee
        value |= {"amount": str(paid or ZERO), "items": [item]}
    return [
        Found(
            key=key,
            deduction_key=kind.key,
            tax_year=year,
            document_id=doc.document_id,
            owner_id=_owner(doc, kind),
            payee=payee,
            paid=cents(paid or ZERO),
            first_date=paid_on or doc.document_date or doc.received_on,
            reason={
                "code": "deduction.document",
                "params": {"kind": kind.key, "subtype": doc.subtype.value},
            },
            value=value,
            document_ids=[doc.document_id],
            paid_in_cash=paid_in_cash,
            ask_code=ask_code,
            ask_fields=ask_fields,
        )
    ]


def covered(period: object) -> int | None:
    """The one year a read period names („01.01.2026 – 31.12.2026“, „Januar – Dezember
    2026“), else None (none, or two years)."""
    years = {int(m) for m in _YEAR.findall(str(period))} if period else set()
    return years.pop() if len(years) == 1 else None


def is_membership_fee(read: object) -> bool:
    """C6: the receipt's read choice names a Mitgliedsbeitrag and not a Zuwendung (the
    official form's title „Geldzuwendungen/Mitgliedsbeitrag“ names both: a donation)."""
    low = (str(read) if read else "").lower()
    return "mitglied" in low and "zuwendung" not in low


def document_candidates(doc: FinderDocument, catalogue: DeductionCatalogue) -> list[Found]:
    """A document's own candidates, before lines are joined in (any year)."""
    if doc.subtype is S.OWN_HOME_COSTS_STATEMENT:
        return _statement_found(doc, catalogue)
    if doc.subtype in SUBTYPES:
        return _document_found(doc, catalogue)
    return []


# --- Joining documents and lines (D679) ---------------------------------------------------


def _target(catalogue: DeductionCatalogue, key: str) -> str:
    t = catalogue.kind(key).target
    return f"{t.table}:{t.kind}"


def _owned_elsewhere(line: FinderLine, catalogue: DeductionCatalogue) -> bool:
    return (
        line.account_purpose is AccountPurpose.RENTAL
        or line.category in OWNED_ELSEWHERE
        or line.category in catalogue.never_codes
    )


def _with_document(found: Found, doc_found: Found) -> Found:
    """`found` with the document as its evidence, and what the document states that the line
    does not (a labour cost, a recipient, an insurer's type) filled in."""
    ids = list(found.document_ids)
    for d in doc_found.document_ids:
        if d not in ids:
            ids.append(d)
    value = dict(found.value) if found.value is not None else None
    if value is not None and doc_found.value is not None:
        if "items" in value and "items" in doc_found.value and value.get("items"):
            item = dict(value["items"][0])
            read = doc_found.value["items"][0]
            if "insurance_type" not in item and read.get("insurance_type"):
                item["insurance_type"] = read["insurance_type"]
            value["items"] = [item, *value["items"][1:]]
        for name in ("labour_cost", "service_text", "recipient_label"):
            if name not in value and name in doc_found.value:
                value[name] = doc_found.value[name]
        net = _money(doc_found.value.get("amount"))
        lines_amount = _money(value.get("amount"))
        if (
            doc_found.deduction_key == "childcare"
            and net is not None
            and lines_amount is not None
            and doc_found.paid > net
        ):
            # C5 (a): the bill's meals never count, also when its lines are the candidate
            value["amount"] = str(cents(max(ZERO, lines_amount - (doc_found.paid - net))))
    return found.model_copy(update={"document_ids": ids, "value": value})


def join_documents(
    tax_year: int,
    catalogue: DeductionCatalogue,
    line_found: Sequence[Found],
    documents: Sequence[FinderDocument],
    document_lines: Sequence[FinderLine],
    year_lines: Sequence[FinderLine],
    live: frozenset[UUID] = frozenset(),
    *,
    first_year: int | None = None,
) -> list[Found]:
    """The year's candidates: the line finder's with the documents joined in (the module
    docstring). `document_lines`: the confirmed debits whose Beleg is one of `documents`, of
    any year; `year_lines`: the year's lines the line finder read; `first_year`: the first
    year with a catalogue (an own-home statement of an earlier year is one to-do, C2)."""
    found = list(line_found)
    by_tx: dict[UUID, int] = {}
    for i, f in enumerate(found):
        for tx in f.transaction_ids:
            by_tx.setdefault(tx, i)
    dropped: set[int] = set()
    extra: list[Found] = []
    for doc in documents:
        if doc.subtype is S.OWN_HOME_COSTS_STATEMENT:
            year = statement_year(doc)
            if first_year is not None and year < first_year:
                if doc.received_on.year == tax_year:
                    extra += _no_rules_found(doc, tax_year, year, catalogue)
                continue
            if year == tax_year:
                extra += document_candidates(doc, catalogue)
            continue
        for d in document_candidates(doc, catalogue):
            paid_by = sorted(
                (x for x in document_lines if x.document_id == doc.document_id and x.amount < 0),
                key=lambda x: (x.booking_date, str(x.allocation_id)),
            )
            if paid_by:
                joined = _join_paid(tax_year, catalogue, d, paid_by, found, by_tx, live, year_lines)
                if joined is None:
                    continue
                new, absorbed = joined
                dropped |= absorbed
                if new is not None:
                    extra.append(new)
                continue
            if d.tax_year != tax_year:
                continue
            if d.key not in live and _d293_pays(d, catalogue, year_lines):
                continue
            twin = None if d.key in live else _twin(d, catalogue, found, dropped)
            if twin is not None:
                found[twin] = _with_document(found[twin], d)
                continue
            extra.append(d)
    return [f for i, f in enumerate(found) if i not in dropped] + extra


def _trim_group_hits(
    found: list[Found],
    hits: Sequence[int],
    paid_allocs: set[UUID],
    paid_txs: set[UUID],
    year_lines: Sequence[FinderLine],
    catalogue: DeductionCatalogue,
) -> set[int]:
    """Remove `paid_allocs`/`paid_txs` from any grouped candidate in `hits` (keeping its
    remaining sibling payments intact) and return the indices of candidates fully absorbed."""
    by_alloc = {x.allocation_id: x for x in year_lines}
    absorbed: set[int] = set()
    for i in hits:
        if found[i].group_key is None or not year_lines:
            absorbed.add(i)
            continue
        rem_lines = sorted(
            (
                by_alloc[aid]
                for aid in found[i].allocation_ids
                if aid in by_alloc
                and aid not in paid_allocs
                and by_alloc[aid].transaction_id not in paid_txs
            ),
            key=lambda x: (x.booking_date, str(x.allocation_id)),
        )
        rem_debits = [x for x in rem_lines if x.amount < 0]
        rem_paid = -sum((x.amount for x in rem_lines), ZERO)
        if not rem_lines or rem_paid <= 0 or not rem_debits:
            absorbed.add(i)
            continue
        kind = catalogue.kind(found[i].deduction_key)
        first_rem = rem_debits[0]
        props = sorted({x.property_id for x in rem_lines if x.property_id}, key=str)
        prop_id = props[0] if len(props) == 1 else (found[i].property_id if not props else None)
        value = None
        if kind.target.action is None:
            prev_value = dict(found[i].value or {})
            new_value = prev_value | prefill(kind, rem_debits, found[i].key, rem_paid)
            if found[i].deduction_key == "other_insurance" and prev_value.get("items"):
                prev_item = dict(prev_value["items"][0])
                new_item = dict((new_value.get("items") or [{}])[0])
                new_value["items"] = [prev_item | new_item]
            value = new_value
        found[i] = found[i].model_copy(
            update={
                "allocation_ids": [x.allocation_id for x in rem_lines],
                "transaction_ids": [x.transaction_id for x in rem_lines],
                "owner_id": _only_owner(rem_lines) if kind.scope == "owner" else None,
                "property_id": prop_id,
                "payee": first_rem.payee,
                "paid": cents(rem_paid),
                "first_date": first_rem.booking_date,
                "value": value,
                "document_ids": sorted(
                    {x.document_id for x in rem_lines if x.document_id}, key=str
                ),
            }
        )
    return absorbed


def _join_paid(
    tax_year: int,
    catalogue: DeductionCatalogue,
    d: Found,
    paid_by: list[FinderLine],
    found: list[Found],
    by_tx: dict[UUID, int],
    live: frozenset[UUID],
    year_lines: Sequence[FinderLine] = (),
) -> tuple[Found | None, set[int]] | None:
    """A document paid by bank lines (item 1 of the module docstring): (the candidate to add
    or None, the line candidates it replaces); None when it is no candidate this year."""
    if paid_by[0].booking_date.year != tax_year:
        return None  # the year it was paid in reads it (§11 Abs. 2)
    hits = sorted({by_tx[x.transaction_id] for x in paid_by if x.transaction_id in by_tx})
    lines_paid = cents(-sum((x.amount for x in paid_by), ZERO))
    first = paid_by[0]
    if d.key not in live and any(_owned_elsewhere(x, catalogue) for x in paid_by):
        return None  # D293, D401, D161 or the Anlage V own that payment
    ids = [x.allocation_id for x in paid_by]
    txs = [x.transaction_id for x in paid_by]
    if d.key in live:
        # Item 3: the decision on the document stands; the line is its source now.
        absorbed = _trim_group_hits(found, hits, set(ids), set(txs), year_lines, catalogue)
        return d.model_copy(
            update={
                "tax_year": tax_year,
                "allocation_ids": ids,
                "transaction_ids": txs,
                "paid": lines_paid,
                "paid_in_cash": False,
            }
        ), absorbed
    for i in hits:
        if found[i].group_key is not None and found[i].deduction_key == d.deduction_key:
            # A summed candidate of the same kind (e.g. an insurer's year or software company):
            # the document is its evidence. A different-kind document (e.g. a training invoice
            # paid by one line in a work_equipment company group) keeps its own kind below.
            found[i] = _with_document(found[i], d)
            return None, set()
    line = found[hits[0]] if hits else None
    value = dict(d.value or {})
    preset = catalogue.kind(d.deduction_key).target.preset
    if "paid_to_account" in preset:
        value["paid_to_account"] = True  # a bank line paid it
    owner = d.owner_id
    if owner is None and catalogue.kind(d.deduction_key).scope == "owner" and line is not None:
        owner = line.owner_id
    if owner is None and catalogue.kind(d.deduction_key).scope == "owner":
        owners = {tuple(x.owner_ids) for x in paid_by}
        if len(owners) == 1 and len(next(iter(owners))) == 1:
            owner = next(iter(owners))[0]
    key = candidate_key(tax_year, d.deduction_key, f"tx:{first.transaction_id}")
    if d.deduction_key == "other_insurance" and value.get("items"):
        value["items"] = [dict(value["items"][0], candidate_id=str(key))]
    documents = (
        list(line.document_ids)
        if line is not None and line.group_key is None
        else sorted({x.document_id for x in paid_by if x.document_id}, key=str)
    )
    for doc_id in d.document_ids:
        if doc_id not in documents:
            documents.append(doc_id)
    absorbed = _trim_group_hits(found, hits, set(ids), set(txs), year_lines, catalogue)
    return (
        Found(
            key=key,
            deduction_key=d.deduction_key,
            tax_year=tax_year,
            transaction_id=first.transaction_id,
            allocation_id=first.allocation_id,
            allocation_ids=ids,
            transaction_ids=txs,
            owner_id=owner,
            payee=d.payee or first.payee,
            paid=lines_paid,
            first_date=first.booking_date,
            reason={
                "code": "deduction.document_and_line",
                "params": dict(d.reason.get("params") or {}),  # type: ignore[arg-type]
            },
            value=value,
            document_ids=documents,
        ),
        absorbed,
    )


def _d293_pays(d: Found, catalogue: DeductionCatalogue, lines: Sequence[FinderLine]) -> bool:
    """Item 2: a private debit of the year in a D293 code of the same target pays the
    document's amount: D293's proposal owns it."""
    target = _target(catalogue, d.deduction_key)
    for x in lines:
        if x.account_purpose is AccountPurpose.RENTAL or x.amount >= 0:
            continue
        row = TAXONOMY.get(x.category)
        proposes = None if row is None or row.proposes is None else row.proposes.value
        if proposes == target and abs(-x.amount - d.paid) <= SAME_AMOUNT:
            return True
    return False


def _twin(
    d: Found, catalogue: DeductionCatalogue, found: Sequence[Found], dropped: set[int]
) -> int | None:
    """Item 2: the line candidate of the same target and amount (± 0.01) without a document
    of these subtypes, which the document then proves."""
    target = _target(catalogue, d.deduction_key)
    for i, f in enumerate(found):
        if i in dropped or f.document_id is not None:
            continue
        if f.tax_year != d.tax_year or _target(catalogue, f.deduction_key) != target:
            continue
        if d.paid > 0 and abs(f.paid - d.paid) <= SAME_AMOUNT:
            return i
    return None


__all__ = [
    "SUBTYPES",
    "StatementSort",
    "document_candidates",
    "document_kind",
    "insurance_type",
    "is_rental_paper",
    "join_documents",
    "sort_statement",
    "statement_year",
]
