"""Phase 11 (docs/phases/phase-11.md §5, §9, §10): finding the costs that lower the tax.

The catalogue (`DeductionCatalogue`, rule data per tax year in
`rules/tax/deductions/<year>.yaml`, loaded by `registry.deductions`), the stored decisions
(`DeductionCandidate`, one row of the append-only table `deduction_candidate`, migration 0076)
and what the read returns (`CandidateCard`, `DeductionOverview`). No figure is copied into the
catalogue: a kind names the *path* of its rate and cap in the year's other rule files
(`limits`), and the loader refuses a path that does not resolve (D674).

A candidate has a stable key (`candidate_key`, rules.tax.deductions.matchers.candidate_key):
a uuid5 of its year, kind and subject. A candidate found by code exists only on read until a
person decides it; its key is what `from_candidate` and the decision routes name, so a card
never stored can still be confirmed or dismissed, and the key stays the same across reads.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import Field, JsonValue, model_validator

from .allocation import AllocationCategory
from .common import Money, NonNegativeMoney, Rate, Schema, TaxYear
from .employment import RETURN_INPUT_VALUES
from .enums import AccountPurpose, DocumentSubtype, ReturnInputKind
from .tax import TAX_INPUT_VALUES, TaxInputKind

KEY_PATTERN = r"^[a-z][a-z0-9_]{1,40}$"
FoundBy = Literal["rule", "model"]

DeductionGroup = Literal["arbeit", "haushalt", "spenden", "versicherung", "kinder", "vermietung"]
GROUP_ORDER: tuple[DeductionGroup, ...] = (
    "arbeit",
    "haushalt",
    "spenden",
    "versicherung",
    "kinder",
    "vermietung",
)
SignalStrength = Literal["strong", "weak"]
KindScope = Literal["owner", "household", "property"]
FormKey = Literal[
    "anlage_n", "anlage_v", "haushaltsnahe", "sonderausgaben", "vorsorgeaufwand", "kind"
]
# The fields a `needs` may name beside the target value class's own: the row's owner and the
# private cost's property (D674, §5).
ROW_NEEDS = frozenset({"owner_id", "property_id"})


class LegalBasis(Schema):
    """Where a kind comes from, read at the source (§4: the paragraph, the sentence as read,
    the page and the day it was read)."""

    paragraph: str = Field(min_length=1, max_length=120)
    sentence_de: str = Field(min_length=1)
    source_url: str = Field(min_length=1)
    read_on: date


class DeductionTarget(Schema):
    """What a confirmed candidate becomes: a `return_input` or `tax_input` row of `kind`, with
    the value fields the kind fixes (`preset`); or `action: rebook` for a kind that writes no
    fact (rental_uncounted: the line is re-booked into its category)."""

    table: Literal["return_input", "tax_input"] | None = None
    kind: str | None = None
    preset: dict[str, JsonValue] = Field(default_factory=dict)
    action: Literal["rebook"] | None = None

    @model_validator(mode="after")
    def _one(self) -> Self:
        if self.action is not None:
            if self.table is not None or self.kind is not None or self.preset:
                raise ValueError("deduction.unknown_target: a rebook writes no fact")
            return self
        if self.table is None or self.kind is None:
            raise ValueError("deduction.unknown_target: a target names its table and kind")
        try:
            value_class(self.table, self.kind)
        except (KeyError, ValueError):
            raise ValueError(
                f"deduction.unknown_target: no {self.table} kind {self.kind!r}"
            ) from None
        fields = value_fields(self.table, self.kind)
        unknown = set(self.preset) - fields
        if unknown:
            raise ValueError(f"deduction.unknown_target: preset names {sorted(unknown)}")
        return self


def value_class(table: str, kind: str) -> type[Schema]:
    """The value class of a target (KeyError, ValueError for an unknown one)."""
    if table == "return_input":
        return RETURN_INPUT_VALUES[ReturnInputKind(kind)]
    if table == "tax_input":
        return TAX_INPUT_VALUES[TaxInputKind(kind)]
    raise KeyError(table)


def value_fields(table: str, kind: str) -> set[str]:
    """The names a target's `needs` and `preset` may use: the value class's fields and, for a
    class holding `items`, the item class's fields (`insurance_type` of an insurer, §10)."""
    cls = value_class(table, kind)
    names = set(cls.model_fields)
    items = cls.model_fields.get("items")
    if items is not None:
        for arg in _args(items.annotation):
            for inner in _args(arg):
                if isinstance(inner, type) and issubclass(inner, Schema):
                    names |= set(inner.model_fields)
    return names


def _args(annotation: Any) -> tuple[Any, ...]:
    return getattr(annotation, "__args__", ()) or ()


class DeductionSignal(Schema):
    """One way code recognises a kind (§5, §6.1). A strong signal makes a candidate by code
    alone; a weak one (a general shop's code) only from its `min_amount` on, and otherwise
    leaves the line to the model. `known_rental_payee`: a private debit to a payee of the
    rental account (§6.1 step 4). `sum_per_year`: one candidate per owner and year from the
    codes' sum (telecom). `per_payee`: one candidate per payee and year (an insurer's
    premiums), else one per line. All the criteria a signal names must hold (its codes, and
    one of its payee words, and one of its purpose words); a word matches at the start of a
    word of the text, case ignored. `account: rental` is for the two rental-account kinds
    (§6.4) only; every other signal reads the private accounts."""

    codes: list[AllocationCategory] = Field(default_factory=list)
    strength: SignalStrength = "strong"
    min_amount: NonNegativeMoney | None = None
    payee_words: list[str] = Field(default_factory=list)
    purpose_words: list[str] = Field(default_factory=list)
    document_subtypes: list[DocumentSubtype] = Field(default_factory=list)
    known_rental_payee: bool = False
    sum_per_year: bool = False
    per_payee: bool = False
    account: Literal["private", "rental"] = "private"
    # Value fields a match of this signal fixes beside the kind's preset (a union's dues:
    # is_union true).
    preset: dict[str, JsonValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _shape(self) -> Self:
        if not (
            self.codes
            or self.payee_words
            or self.purpose_words
            or self.document_subtypes
            or self.known_rental_payee
        ):
            raise ValueError("a signal names codes, words, document subtypes or a known payee")
        if self.strength == "weak" and self.min_amount is None:
            raise ValueError("a weak signal names its min_amount")
        if self.sum_per_year and self.per_payee:
            raise ValueError("a signal sums per year or per payee, not both")
        if any(w != w.lower() or not w.strip() for w in self.payee_words + self.purpose_words):
            raise ValueError("words are lower case and not empty")
        return self


class StatementWord(Schema):
    """A word of an own home's statement position (§5, D681), with the source that supports
    it (the BMF letter of 9 Nov 2016, its Anlage 1 line) and whether the household's whole
    share of such a position counts as labour (no material part). `labour_only` is read for an
    own-home statement's positions only (rules/tax/deductions/documents.py): a bank line never
    pre-fills a labour cost, whatever its payee (review of 14 Dec 2026). A word matches
    anywhere in a position's text (German compounds: Treppenhausreinigung,
    Aufzugswartung)."""

    word: str = Field(min_length=2)
    labour_only: bool = False
    source: str = Field(min_length=1)


class DeductionLimits(Schema):
    """Paths into the year's other rule files (`tariff.<field>...`, `anlage_n.<field>...`)
    for the room-left line (§8.3). The loader fails when one does not resolve."""

    rate: str | None = None
    cap: str | None = None
    unit: Literal["credit", "deduction", "monthly"] = "deduction"


class DeductionForm(Schema):
    form: FormKey
    line_key: str | None = None


class DeductionKind(Schema):
    key: str = Field(pattern=KEY_PATTERN)
    label_de: str = Field(min_length=1)
    label_en: str = Field(min_length=1)
    group: DeductionGroup
    basis: LegalBasis
    target: DeductionTarget
    scope: KindScope
    signals: list[DeductionSignal] = Field(default_factory=list)
    model_flag: bool = False
    model_hint_de: str | None = None
    question_de: str | None = None
    question_en: str | None = None
    needs: list[str] = Field(default_factory=list)
    allow_property_target: bool = False
    limits: DeductionLimits | None = None
    form: DeductionForm
    statement_words: list[StatementWord] = Field(default_factory=list)

    @model_validator(mode="after")
    def _shape(self) -> Self:
        if self.model_flag and not (self.question_de and self.question_en and self.model_hint_de):
            raise ValueError(
                "deduction.model_kind_without_question: a kind the model may flag has its"
                " question (de, en) and its hint"
            )
        if self.target.action is not None:
            if self.needs:
                raise ValueError("a rebook kind needs nothing")
        else:
            assert self.target.table is not None and self.target.kind is not None
            allowed = value_fields(self.target.table, self.target.kind) | ROW_NEEDS
            unknown = [n for n in self.needs if n not in allowed]
            if unknown:
                raise ValueError(
                    f"deduction.needs_unknown: {self.key} needs {unknown}, which"
                    f" {self.target.table}:{self.target.kind} does not have"
                )
        if self.target.action is None:
            assert self.target.table is not None and self.target.kind is not None
            fields = value_fields(self.target.table, self.target.kind)
            for signal in self.signals:
                if set(signal.preset) - fields:
                    raise ValueError(f"deduction.unknown_target: {self.key} signal preset")
        rental = {s.account for s in self.signals} == {"rental"}
        if rental and self.group != "vermietung":
            raise ValueError("a rental-account signal belongs to a vermietung kind")
        return self


class DeductionCatalogue(Schema):
    """One tax year's catalogue (§5). `reused_from`: set by the loader when the year has no
    file of its own and the latest earlier one is used (D674, as the tariff, D81)."""

    tax_year: TaxYear
    version: str = Field(min_length=1)
    reused_from: TaxYear | None = None
    flag_min_confidence: Rate
    min_amount: NonNegativeMoney
    never_codes: list[AllocationCategory] = Field(default_factory=list)
    statement_never: list[str] = Field(default_factory=list)
    kinds: list[DeductionKind] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique(self) -> Self:
        keys = [k.key for k in self.kinds]
        if len(keys) != len(set(keys)):
            raise ValueError("a kind key is used twice")
        return self

    def kind(self, key: str) -> DeductionKind:
        for k in self.kinds:
            if k.key == key:
                return k
        raise KeyError(key)


# --- What the finder reads and finds (§6.1) ---------------------------------------------


class FinderLine(Schema):
    """One confirmed allocation as the code finder reads it (rules.tax.deductions.matchers):
    signed as booked (a debit is negative). `iban_key` is the counterparty IBAN's keyed hash
    (hex), never the IBAN; `property_id` the allocation's property (rental-account lines);
    `document_id` the allocation's Beleg (a bill D161 matched)."""

    allocation_id: UUID
    transaction_id: UUID
    account_purpose: AccountPurpose
    account_kind: str = "bank_current"
    owner_ids: list[UUID] = Field(default_factory=list)
    property_id: UUID | None = None
    booking_date: date
    amount: Money
    category: AllocationCategory
    payee: str | None = None
    purpose: str | None = None
    iban_key: str | None = None
    document_id: UUID | None = None
    # The bank's booking text (Lastschrift, Kartenzahlung): read for the model flag only (§6.2),
    # which sends it with the payee and purpose; no code matcher reads it.
    booking_text: str | None = None
    # The account's label, shown on the card's payment (step 4); never sent to the model.
    account_label: str | None = None


class FinderDocument(Schema):
    """One stored document of the six deduction subtypes as the document finder reads it
    (§6.3, rules/tax/deductions/documents.py): its typing as the person applied it, the
    owners and whether a property is linked (`property_linked`), and the stated values of its
    current reading by field name (the normalised value only; page and quote stay on the
    reading). `fields` never holds an address: a general reading keeps only a property's
    (D96), and `address_read` says whether one was kept."""

    document_id: UUID
    subtype: DocumentSubtype
    title: str | None = None
    document_date: date | None = None
    tax_year: TaxYear | None = None  # the typing's year (a person may set it, D681)
    received_on: date
    owner_ids: list[UUID] = Field(default_factory=list)
    property_linked: bool = False
    address_read: bool = False
    fields: dict[str, JsonValue] = Field(default_factory=dict)


class StatementItem(Schema):
    """A position of the own home's statement as the card shows it (step 4, frame 35)."""

    label: str
    amount: Money


class Found(Schema):
    """A candidate as the finder found it, before the decision rule (§6, §8). Exactly one
    subject: a bank line (`transaction_id` with the first `allocation_id`), a document, or a
    group (`group_key`). `value` is what code could pre-fill of the target's value (None for a
    rebook); `paid` what its lines paid, positive."""

    key: UUID
    deduction_key: str
    tax_year: TaxYear
    found_by: FoundBy = "rule"
    transaction_id: UUID | None = None
    allocation_id: UUID | None = None
    document_id: UUID | None = None
    item_key: str | None = None
    group_key: str | None = None
    allocation_ids: list[UUID] = Field(default_factory=list)
    transaction_ids: list[UUID] = Field(default_factory=list)  # the lines', in the same order
    owner_id: UUID | None = None
    property_id: UUID | None = None
    payee: str | None = None
    paid: NonNegativeMoney
    first_date: date
    reason: dict[str, JsonValue] = Field(default_factory=dict)
    value: dict[str, JsonValue] | None = None
    document_ids: list[UUID] = Field(default_factory=list)
    paid_in_cash: bool = False
    # A question the finder asks with the card (step 2 review, 14 Dec 2026): its state code
    # (deduction.labour_to_confirm, deduction.year_unknown, deduction.no_rules_for_year,
    # deduction.membership_fee), the fields it asks and their params. `ask_only`: nothing else
    # is asked (a year without rules).
    ask_code: str | None = None
    ask_fields: list[str] = Field(default_factory=list)
    ask_params: dict[str, str] = Field(default_factory=dict)
    ask_only: bool = False
    # An own-home statement's positions that never count (taxes, insurance, consumption),
    # shown on each of its class cards (step 4, frame 35); never stored.
    never_items: list[StatementItem] = Field(default_factory=list)


# --- Stored decisions (migration 0076, §9) ----------------------------------------------

CandidateStatus = Literal["open", "confirmed", "linked", "dismissed"]
DismissReason = Literal["private", "reimbursed", "already_claimed", "not_ours", "other"]


class DeductionCandidate(Schema):
    """One row of `deduction_candidate`: a found candidate (`open`) or a decision on it.
    Rows are never changed; a decision supersedes the candidate's current row. The subject
    is exactly one of: a bank line (`transaction_id`, with the allocation it was decided on),
    a document (with `item_key` for a class of an own-home statement), or a group
    (`group_key`: a D293 group and payee, a telecom year, an insurer's year)."""

    id: UUID
    workspace_id: UUID
    candidate_key: UUID
    tax_year: TaxYear
    deduction_key: str
    allocation_id: UUID | None = None
    transaction_id: UUID | None = None
    document_id: UUID | None = None
    item_key: str | None = None
    group_key: str | None = None
    found_by: FoundBy
    catalogue_version: str
    reason: dict[str, JsonValue] = Field(default_factory=dict)
    status: CandidateStatus
    dismiss_reason: DismissReason | None = None
    dismissed_amount: NonNegativeMoney | None = None
    return_input_id: UUID | None = None
    tax_input_id: UUID | None = None
    supersedes_id: UUID | None = None
    recorded_at: datetime
    recorded_by: UUID | None = None


# --- What the read returns (§10, §11) -----------------------------------------------------

CandidateState = Literal[
    "covered",
    "maybe_covered",
    "not_deductible",
    "needs_input",
    "ready",
    "needs_update",  # a summed candidate taken over whose sum changed since (D679 (7))
    "confirmed",
    "linked",
    "dismissed",
]
EffectCode = Literal["deduction.below_allowance", "deduction.cap_full", "deduction.cap_likely_full"]


class CandidateSource(Schema):
    """A payment behind a candidate: date, amount and payee, never the purpose text; its
    transaction (the payment panel opens by it) and its account's label (step 4)."""

    allocation_id: UUID
    booking_date: date
    amount: Money
    payee: str | None = None
    # Phase 10 §7.55 3, D660: saved payee name for display only; `payee` stays raw bank text.
    payee_name: str | None = None
    transaction_id: UUID | None = None
    account_label: str | None = None


class RoomLeft(Schema):
    """The room under the kind's cap after the candidate (§8.3), in the cap's own unit:
    `credit` for §35a (the tax credit), `deduction` for a deduction cap."""

    cap: NonNegativeMoney
    rate: Rate | None = None
    left: NonNegativeMoney
    unit: Literal["credit", "deduction", "monthly"]


class CandidateCard(Schema):
    key: UUID
    deduction_key: str
    # The kind's name from the catalogue („Arbeitsmittel“), for „zählt als …“ (step 4)
    label_de: str | None = None
    label_en: str | None = None
    group: DeductionGroup
    tax_year: TaxYear
    state: CandidateState
    state_code: str | None = None  # deduction.cash_payment, deduction.child_too_old, ...
    state_params: dict[str, str] = Field(default_factory=dict)
    found_by: FoundBy = "rule"
    reason: dict[str, JsonValue] = Field(default_factory=dict)  # {code, params}
    question_de: str | None = None
    question_en: str | None = None
    needs: list[str] = Field(default_factory=list)  # the fields the form shows
    missing: list[str] = Field(default_factory=list)  # those of them still empty
    target: Literal["return_input", "tax_input", "rebook"]
    allow_property_target: bool = False
    # The create body „Übernehmen“ posts (with from_candidate set); None for a rebook.
    proposal: dict[str, JsonValue] | None = None
    payee: str | None = None
    # Phase 10 §7.55 3, D660: saved payee name for display only; `payee` stays raw bank text.
    payee_name: str | None = None
    paid: NonNegativeMoney  # what the sources paid, positive
    amount: Money | None = None  # what the rule counts for it (the deduction, or the credit)
    line_key: str | None = None  # the form line it lands on, where the draft names one
    room_left: RoomLeft | None = None
    effect: Money | None = None
    effect_code: EffectCode | None = None
    effect_params: dict[str, str] = Field(default_factory=dict)
    maybe_covered_by: list[UUID] = Field(default_factory=list)  # the facts it may be
    sources: list[CandidateSource] = Field(default_factory=list)
    document_ids: list[UUID] = Field(default_factory=list)
    status: CandidateStatus = "open"
    dismiss_reason: DismissReason | None = None
    return_input_id: UUID | None = None
    tax_input_id: UUID | None = None
    # An own-home statement's positions that never count (step 4, frame 35)
    never_items: list[StatementItem] = Field(default_factory=list)


class CandidateGroup(Schema):
    group: DeductionGroup
    cards: list[CandidateCard]


# Why the model flag holds a year's lines back (§7; step 3 review): the switch „Private Konten
# mit KI zuordnen“ is off, or the workspace's AI provider has no recorded flag eval (D684).
HeldBackReason = Literal["consent_off", "provider_not_evaluated"]


class DeductionOverview(Schema):
    tax_year: TaxYear
    catalogue_version: str
    reused_from: TaxYear | None = None
    groups: list[CandidateGroup] = Field(default_factory=list)  # the open ones, by group
    confirmed: list[CandidateCard] = Field(default_factory=list)  # confirmed or linked
    dismissed: list[CandidateCard] = Field(default_factory=list)
    counts: dict[str, int] = Field(default_factory=dict)  # per state
    open: int = 0
    ai_private_active: bool
    held_back: int = 0  # private lines the model may not see now (held_back_reason)
    held_back_reason: HeldBackReason | None = None
    # the year's lines the model could not read after three attempts (D684 amended):
    # „N Zahlungen konnte die KI nicht lesen“
    unreadable: int = Field(default=0, ge=0)
    last_scan_at: datetime | None = None


# --- The model flag (§6.2; the job is phase 11 step 3) -------------------------------------


class FlagRequestLine(Schema):
    """One private line as the flag job sends it: exactly the fields D168 allows for
    categorising, never the account's label or its owner's name (§6.2)."""

    line: int = Field(ge=1)  # its number in the request
    counterparty_name: str | None = None
    purpose: str | None = None
    booking_text: str | None = None
    amount: Money
    booking_date: date
    account_kind: str
    category: AllocationCategory


class FlagAnswer(Schema):
    """The model's answer for one line. The parser keeps these keys and drops the rest
    (an amount, a share, a form line), so no figure ever comes from the model (D676)."""

    line: int = Field(ge=1)
    kind: str | None = None  # a catalogue key with model_flag, or None for „none“
    cited_text: str | None = None
    reason_de: str | None = None
    confidence: Rate | None = None

    @model_validator(mode="before")
    @classmethod
    def _drop_unknown(cls, data: Any) -> Any:
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if k in cls.model_fields}
        return data


# --- Bodies -------------------------------------------------------------------------------


class DismissBody(Schema):
    reason: DismissReason


class LinkBody(Schema):
    return_input_id: UUID | None = None
    tax_input_id: UUID | None = None

    @model_validator(mode="after")
    def _one(self) -> Self:
        if (self.return_input_id is None) == (self.tax_input_id is None):
            raise ValueError("a link names exactly one return input or tax input")
        return self


class DismissBookedBody(Schema):
    """POST /tax/{year}/deductions/dismiss-booked: a D293 proposal dismissed as it stands
    (`group`, its `dismiss_key` as the proposal carries it, `amount` its difference). The
    household's groups only, so the key needs no owner."""

    # Not `benefit`: a wage-replacement benefit is income the return must show (it raises the
    # tax rate), no deduction; its to-do blocks the year and is never dismissed here.
    group: Literal["donation", "childcare", "household_services"]
    dismiss_key: str = Field(min_length=1, max_length=200)  # BookedProposal.dismiss_key
    amount: NonNegativeMoney
    reason: DismissReason = "other"


class PreviewBody(Schema):
    """POST /tax/{year}/deductions/{key}/preview (step 4): what the person typed so far into a
    card's form, laid over the finder's pre-fill. Every field named here counts as answered,
    the finder's own questions too (a labour to confirm, the year), so the card comes back
    with the rule's figures when nothing is missing. Nothing is written."""

    value: dict[str, JsonValue] = Field(default_factory=dict)
    owner_id: UUID | None = None
    property_id: UUID | None = None
    tax_year: TaxYear | None = None
    target: Literal["return_input", "tax_input"] | None = None


class ManualCandidateBody(Schema):
    """POST /deduction-candidates/manual: a person manually marks a private bank/card debit as
    a deduction candidate (when automatic matchers and AI flagging missed it)."""

    transaction_id: UUID
    deduction_key: Literal["work_equipment", "rental_private_cost"] = "work_equipment"


class ScanAnswer(Schema):
    """POST /tax/{year}/deductions/scan: the lines queued for the model and those held back
    while „Private Konten mit KI zuordnen“ is off or the provider has no recorded flag eval
    (§7, D684 amended)."""

    queued: int = Field(ge=0)
    held_back: int = Field(ge=0)
    held_back_reason: HeldBackReason | None = None
