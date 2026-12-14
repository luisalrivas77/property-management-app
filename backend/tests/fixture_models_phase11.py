"""Shapes of the phase 11 YAML rule fixtures (docs/phases/phase-11.md §13, D673).

Loading a fixture through these models is itself a test (tests/test_fixtures_valid.py). Labels
(A, B, P, l1, r1, c1, ...) become fixed UUIDs through `ident`; return_input rows are built as
ReturnInputFact and private costs as TaxInputFact, so a row the write would refuse by its shape
fails on load. Every euro figure a fixture expects was worked out by hand from the 2026 rule
files and is checked against the existing rules by the runner
(tests/rules/test_phase11_deductions.py runs the decision rule, which computes them with the
phase 3 and 4b rules); the own-home
statement's credits are checked on load (StatementCase._sums). The fixtures are the contract,
the code under rules/tax/deductions has to meet them.

The runners: tests/rules/test_phase11_deductions.py (catalogue, matchers, decide) and
tests/rules/test_phase11_documents.py (own_home_statement.yaml and deduction_documents.yaml,
step 2). deduction_flag_gate.yaml is step 3's: until then only its shape is checked here.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal
from uuid import NAMESPACE_URL, UUID, uuid5

import yaml
from pydantic import Field, model_validator

from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.common import Money, NonNegativeMoney, Schema
from hausbuch.schemas.deductions import (
    CandidateState,
    DeductionCandidate,
    DismissReason,
    FinderDocument,
    FinderLine,
    Found,
)
from hausbuch.schemas.employment import BookedGroup, ReturnInputFact
from hausbuch.schemas.enums import AccountPurpose, DocumentSubtype, ReturnInputKind
from hausbuch.schemas.tax import TaxInputFact, TaxInputKind

FIXTURES = Path(__file__).parent / "fixtures" / "phase11"
TAX_YEAR = 2026
RECORDED = "2026-12-14T09:00:00+01:00"


def ident(label: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"hausbuch:fixture:phase11:{label}")


def iban_key(label: str) -> str:
    """A counterparty IBAN's key as the finder sees it (hex of a keyed hash): invented."""
    return uuid5(NAMESPACE_URL, f"hausbuch:fixture:phase11:iban:{label}").hex


def raw(name: str) -> Any:
    return yaml.safe_load((FIXTURES / f"{name}.yaml").read_text(encoding="utf-8"))


def _id_or_key(label: str) -> str:
    if not label.startswith("key:"):
        return str(ident(label))
    from hausbuch.rules.tax.deductions.matchers import candidate_key

    _, kind, document, *year = label.split(":")
    tax_year = int(year[0]) if year else TAX_YEAR
    return str(candidate_key(tax_year, kind, f"doc:{ident(document)}"))


def _ids(value: Any, keys: tuple[str, ...] = ("child_id", "candidate_id")) -> Any:
    """Labels in a value's id fields become their UUIDs (recursively, for items). A
    `key:<kind>:<document>[:<year>]` is that document candidate's key (matchers.candidate_key
    of the year, default TAX_YEAR, the kind and `doc:<document>`)."""
    if isinstance(value, dict):
        return {
            k: (_id_or_key(v) if k in keys and isinstance(v, str) else _ids(v, keys))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_ids(v, keys) for v in value]
    return value


# --- The world a case reads ------------------------------------------------------------


class AccountIn(Schema):
    id: str
    purpose: AccountPurpose = AccountPurpose.PRIVATE
    kind: str = "bank_current"
    owners: list[str] = Field(default_factory=list)


class LineIn(Schema):
    """One confirmed allocation. `monthly: n` stands for n lines a month apart, labelled
    <id>-1 … <id>-n. `tx` names the transaction (default: the line's own)."""

    id: str
    account: str
    booked_on: date
    amount: Money  # signed as booked: a debit is negative
    category: AllocationCategory
    payee: str | None = None
    purpose: str | None = None
    iban: str | None = None
    property: str | None = None
    document: str | None = None
    tx: str | None = None
    monthly: int = Field(default=1, ge=1, le=12)

    def labels(self) -> list[str]:
        if self.monthly == 1:
            return [self.id]
        if self.booked_on.month + self.monthly - 1 > 12:
            raise ValueError(f"{self.id}: the monthly lines stay in the year")
        return [f"{self.id}-{i}" for i in range(1, self.monthly + 1)]

    def lines(self, accounts: dict[str, AccountIn]) -> list[FinderLine]:
        account = accounts[self.account]
        out = []
        for i, label in enumerate(self.labels()):
            day = self.booked_on.replace(month=self.booked_on.month + i)
            out.append(
                FinderLine(
                    allocation_id=ident(label),
                    transaction_id=ident(f"tx:{self.tx or label}"),
                    account_purpose=account.purpose,
                    account_kind=account.kind,
                    owner_ids=[ident(o) for o in account.owners],
                    property_id=None if self.property is None else ident(self.property),
                    booking_date=day,
                    amount=self.amount,
                    category=self.category,
                    payee=self.payee,
                    purpose=self.purpose,
                    iban_key=None if self.iban is None else iban_key(self.iban),
                    document_id=None if self.document is None else ident(self.document),
                )
            )
        return out


class RowIn(Schema):
    """One return_input row (as the booked-inputs fixture's)."""

    id: str
    owner: str | None = None
    kind: ReturnInputKind
    tax_year: int = TAX_YEAR
    value: dict[str, Any]
    document: str | None = None
    supersedes: str | None = None
    withdrawn: bool = False

    def row(self) -> ReturnInputFact:
        return ReturnInputFact(
            id=ident(self.id),
            owner_id=None if self.owner is None else ident(self.owner),
            kind=self.kind,
            tax_year=self.tax_year,
            document_id=None if self.document is None else ident(self.document),
            value=_ids(self.value),
            supersedes_id=None if self.supersedes is None else ident(self.supersedes),
            withdrawn=self.withdrawn,
        )


class CostIn(Schema):
    """One private_cost tax_input row of a property."""

    id: str
    property: str = "P"
    tax_year: int = TAX_YEAR
    value: dict[str, Any]
    document: str | None = None

    def row(self) -> TaxInputFact:
        return TaxInputFact(
            id=ident(self.id),
            property_id=ident(self.property),
            kind=TaxInputKind.PRIVATE_COST,
            tax_year=self.tax_year,
            document_id=None if self.document is None else ident(self.document),
            value=self.value,
        )


class StoredIn(Schema):
    """The current stored row of a candidate (its label is the candidate's)."""

    candidate: str
    kind: str
    status: Literal["open", "confirmed", "linked", "dismissed"]
    dismiss_reason: DismissReason | None = None
    return_input: str | None = None
    tax_input: str | None = None

    def stored(self, key: UUID) -> DeductionCandidate:
        return DeductionCandidate(
            id=ident(f"stored:{self.candidate}"),
            workspace_id=ident("workspace"),
            candidate_key=key,
            tax_year=TAX_YEAR,
            deduction_key=self.kind,
            group_key=f"fixture:{self.candidate}",
            found_by="rule",
            catalogue_version="2026.1",
            status=self.status,
            dismiss_reason=self.dismiss_reason,
            return_input_id=None if self.return_input is None else ident(self.return_input),
            tax_input_id=None if self.tax_input is None else ident(self.tax_input),
            recorded_at=RECORDED,  # type: ignore[arg-type]
        )


class World(Schema):
    owners: list[str] = Field(default_factory=lambda: ["A", "B"])
    # Expected gross pay per owner (phase 4 D83), the pay source Anlage N's figures need.
    pay: dict[str, NonNegativeMoney] = Field(default_factory=dict)
    accounts: list[AccountIn] = Field(default_factory=list)
    lines: list[LineIn] = Field(default_factory=list)
    rows: list[RowIn] = Field(default_factory=list)
    private_costs: list[CostIn] = Field(default_factory=list)

    @model_validator(mode="after")
    def _shape(self) -> World:
        labels = [x for line in self.lines for x in line.labels()] + [r.id for r in self.rows]
        labels += [c.id for c in self.private_costs]
        if len(labels) != len(set(labels)):
            raise ValueError("a label is used twice")
        accounts = {a.id for a in self.accounts}
        for line in self.lines:
            if line.account not in accounts:
                raise ValueError(f"{line.id}: unknown account {line.account}")
        for r in self.rows:
            r.row()
        for c in self.private_costs:
            c.row()
        return self

    def finder_lines(self) -> list[FinderLine]:
        accounts = {a.id: a for a in self.accounts}
        return [x for line in self.lines for x in line.lines(accounts)]


# --- deduction_catalogue.yaml ------------------------------------------------------------


class CatalogueCase(Schema):
    name: str
    year: int = TAX_YEAR
    # inline: the fixture's `base` catalogue with these kinds added (validated as a whole);
    # without it the registry's file of `year` is loaded.
    add_kinds: list[dict[str, Any]] | None = None
    error: str | None = None  # the code the refusal's message carries
    reused_from: int | None = None
    kinds_at_least: int | None = None


class CatalogueFixture(Schema):
    base: dict[str, Any]
    cases: list[CatalogueCase]


# --- deduction_matchers.yaml -------------------------------------------------------------


class FoundExpect(Schema):
    kind: str
    lines: list[str]
    owner: str | None = None
    property: str | None = None
    paid: NonNegativeMoney
    group: bool = False  # a summed candidate (group_key), not one line
    reason: str
    value: dict[str, Any] | None = None  # the pre-filled value, exactly; None for a rebook
    missing: list[str] = Field(default_factory=list)


class MatcherCase(Schema):
    name: str
    world: World
    expect: list[FoundExpect]

    @model_validator(mode="after")
    def _paid(self) -> MatcherCase:
        lines = {x.allocation_id: x for x in self.world.finder_lines()}
        for e in self.expect:
            got = -sum((lines[ident(label)].amount for label in e.lines), Decimal(0))
            if got != e.paid:
                raise ValueError(f"{self.name}: {e.kind} paid {e.paid} but its lines sum {got}")
        return self


class MatcherFixture(Schema):
    defaults: Any = None  # YAML anchors shared by the cases
    cases: list[MatcherCase]


# --- deduction_decide.yaml ---------------------------------------------------------------


class CandidateIn(Schema):
    """A found candidate as the decision rule receives it, with what the person filled."""

    id: str
    kind: str
    owner: str | None = None
    property: str | None = None
    payee: str | None = None
    paid: NonNegativeMoney
    first_date: date = date(2026, 3, 13)
    value: dict[str, Any] | None = None
    documents: list[str] = Field(default_factory=list)
    paid_in_cash: bool = False

    def found(self) -> Found:
        return Found(
            key=ident(self.id),
            deduction_key=self.kind,
            tax_year=TAX_YEAR,
            group_key=f"fixture:{self.id}",
            owner_id=None if self.owner is None else ident(self.owner),
            property_id=None if self.property is None else ident(self.property),
            payee=self.payee,
            paid=self.paid,
            first_date=self.first_date,
            reason={"code": "deduction.fixture", "params": {}},
            value=None if self.value is None else _ids(self.value),
            document_ids=[ident(d) for d in self.documents],
            paid_in_cash=self.paid_in_cash,
        )


class RoomExpect(Schema):
    cap: NonNegativeMoney
    left: NonNegativeMoney
    rate: Decimal | None = None
    unit: str


class CardExpect(Schema):
    state: CandidateState
    state_code: str | None = None
    state_params: dict[str, str] | None = None
    missing: list[str] | None = None
    amount: Money | None = None
    room_left: RoomExpect | None = None
    line_key: str | None = None
    effect: Money | None = None
    effect_code: str | None = None
    effect_params: dict[str, str] | None = None
    maybe_covered_by: list[str] | None = None
    return_input: str | None = None
    dismiss_reason: DismissReason | None = None


class DecideCase(Schema):
    name: str
    rule: Literal["decide"] = "decide"
    world: World = Field(default_factory=World)
    gde: NonNegativeMoney | None = None
    candidates: list[CandidateIn] = Field(default_factory=list)  # else found in world.lines
    stored: list[StoredIn] = Field(default_factory=list)
    expect: list[CardExpect]

    @model_validator(mode="after")
    def _shape(self) -> DecideCase:
        if self.candidates and len(self.candidates) != len(self.expect):
            raise ValueError(f"{self.name}: one expectation per candidate")
        return self


class BookedIn(Schema):
    group: BookedGroup
    payee: str
    difference: NonNegativeMoney


class BookedDismissalCase(Schema):
    name: str
    rule: Literal["booked_dismissal"]
    proposals: list[BookedIn]
    dismissed: list[BookedIn]  # difference = the dismissed amount
    expect: list[NonNegativeMoney]


class MergeCase(Schema):
    name: str
    rule: Literal["merge_insurance"]
    row: RowIn | None = None
    item: dict[str, Any]
    expect: dict[str, Any]


class TaxYearCase(Schema):
    name: str
    rule: Literal["tax_year"]
    paid_on: date | None = None
    document_date: date | None = None
    received_on: date
    expect: int


class NeedsCase(Schema):
    name: str
    rule: Literal["catalogue_kind"]
    kind: dict[str, Any]
    error: str


DecideAny = DecideCase | BookedDismissalCase | MergeCase | TaxYearCase | NeedsCase


class DecideFixture(Schema):
    cases: list[DecideAny]


# --- own_home_statement.yaml (step 2) ----------------------------------------------------


class Position(Schema):
    text: str
    amount: NonNegativeMoney


class StatementClass(Schema):
    """One class of a statement. `share`: the household's share of its positions (default:
    its labour); `labour` null: asked (a Handwerker position holds material too, amended
    14 Dec 2026, step 2), and then no credit."""

    service_class: Literal["handwerker", "haushaltsnah", "minijob"]
    share: NonNegativeMoney | None = None
    labour: NonNegativeMoney | None
    credit: NonNegativeMoney | None
    positions: list[str]
    # Amended 14 Dec 2026 (step 2 review, C7): a class whose words are all `labour_only`
    # proposes its share as the labour, which the person confirms or changes: a needs_input
    # card (`deduction.labour_to_confirm`), no credit yet.
    labour_to_confirm: bool = False

    @model_validator(mode="after")
    def _paired(self) -> StatementClass:
        if self.labour_to_confirm:
            if self.labour is None or self.credit is not None:
                raise ValueError("a labour to confirm is proposed, without a credit yet")
            return self
        if (self.labour is None) != (self.credit is None):
            raise ValueError("a class has its credit exactly when its labour is known")
        if self.share is None and self.labour is None:
            raise ValueError("a class without labour names its share")
        return self


class StatementCase(Schema):
    name: str
    address_is_property: bool = False
    received_on: date = date(2026, 8, 14)
    period: str | None = None
    positions: list[Position] = Field(default_factory=list)
    certified_35a: list[dict[str, Any]] = Field(default_factory=list)
    earlier_statement_same_period: bool = False
    expect_flow: Literal["own_home", "rental", "maybe_covered"] = "own_home"
    expect_tax_year: int | None = None
    expect_classes: list[StatementClass] = Field(default_factory=list)
    expect_never: list[str] = Field(default_factory=list)
    expect_ask: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _sums(self) -> StatementCase:
        amounts = {p.text: p.amount for p in self.positions}
        for c in self.expect_classes:
            share = c.share if c.share is not None else c.labour
            if c.positions and not self.certified_35a:
                total = sum((amounts[t] for t in c.positions), Decimal(0))
                if total != share:
                    raise ValueError(f"{self.name}: {c.service_class} sums {total} ≠ {share}")
            if c.labour is None or c.credit is None or c.labour_to_confirm:
                continue
            # §35a: 20 % of the labour, to the cent (tariff household_services.rate)
            if (c.labour * Decimal("0.20")).quantize(Decimal("0.01")) != c.credit:
                raise ValueError(f"{self.name}: {c.service_class} credit ≠ 20 % of {c.labour}")
        return self


class StatementFixture(Schema):
    cases: list[StatementCase]


# --- deduction_documents.yaml (step 2) ----------------------------------------------------


class DocumentIn(Schema):
    """One stored document of a deduction subtype as the finder reads it (FinderDocument)."""

    id: str
    subtype: DocumentSubtype
    title: str | None = None
    document_date: date | None = None
    tax_year: int | None = None
    received_on: date = date(2026, 8, 14)
    owners: list[str] = Field(default_factory=list)
    property_linked: bool = False
    address_read: bool = False
    fields: dict[str, Any] = Field(default_factory=dict)

    def document(self) -> FinderDocument:
        return FinderDocument(
            document_id=ident(self.id),
            subtype=self.subtype,
            title=self.title,
            document_date=self.document_date,
            tax_year=self.tax_year,
            received_on=self.received_on,
            owner_ids=[ident(o) for o in self.owners],
            property_linked=self.property_linked,
            address_read=self.address_read,
            fields=self.fields,
        )


class DismissedIn(Schema):
    """A dismissal stored on a document's own candidate (its key: year, kind, document)."""

    document: str
    kind: str


class DocStoredIn(Schema):
    """A decision stored on a document's own candidate, of any year (its key: year, kind,
    document, and an own-home statement's class)."""

    document: str
    kind: str
    status: Literal["confirmed", "linked", "dismissed"]
    year: int = TAX_YEAR
    item: str | None = None
    return_input: str | None = None


class DocumentExpect(Schema):
    kind: str
    subject: Literal["document", "line", "group"]
    lines: list[str] = Field(default_factory=list)
    documents: list[str] = Field(default_factory=list)
    owner: str | None = None
    paid: NonNegativeMoney
    value: dict[str, Any] = Field(default_factory=dict)  # a subset, key by key
    insurance_type: str | None = None  # the first item's
    payee: str | None = None
    tax_year: int | None = None
    item_key: str | None = None
    state: CandidateState
    state_code: str | None = None
    state_params: dict[str, str] | None = None
    missing: list[str] | None = None
    maybe_covered_by: list[str] | None = None
    amount: Money | None = None


class DocumentsCase(Schema):
    name: str
    world: World = Field(default_factory=World)
    year: int = TAX_YEAR  # the year read (a later year reuses the 2026 catalogue)
    documents: list[DocumentIn]
    dismissed: list[DismissedIn] = Field(default_factory=list)
    stored: list[DocStoredIn] = Field(default_factory=list)
    expect: list[DocumentExpect]


class DocumentsFixture(Schema):
    defaults: Any = None
    cases: list[DocumentsCase]


# --- deduction_flag_gate.yaml (step 3) ---------------------------------------------------


class FlagCase(Schema):
    name: str
    consent: bool = True
    world: World = Field(default_factory=World)
    scanned: list[str] = Field(default_factory=list)  # lines already scanned this version
    answers: list[dict[str, Any]] = Field(default_factory=list)  # the model's raw answers
    expect_sent: list[str] = Field(default_factory=list)
    expect_fields: list[str] | None = None
    expect_held_back: int = 0
    expect_stored: list[dict[str, Any]] = Field(default_factory=list)


class FlagFixture(Schema):
    defaults: Any = None  # YAML anchors shared by the cases
    cases: list[FlagCase]


MODELS: dict[str, type[Schema]] = {
    "deduction_catalogue": CatalogueFixture,
    "deduction_matchers": MatcherFixture,
    "deduction_decide": DecideFixture,
    "own_home_statement": StatementFixture,
    "deduction_flag_gate": FlagFixture,
    "deduction_documents": DocumentsFixture,
}


def load(name: str) -> Any:
    return MODELS[name].model_validate(raw(name))


# The cases each fixture must carry (spec §13; a file may carry more). A case renamed or
# dropped here is a spec change.
CASES = {
    "deduction_catalogue": {
        "catalogue_loads_2026",
        "unknown_target_refused",
        "limit_path_missing_refused",
        "model_kind_without_question_refused",
        "year_without_file_reuses_latest_marked",
    },
    "deduction_matchers": {
        "telecom_sum_from_codes",
        "insurance_one_candidate_per_payee",
        "union_dues_by_payee_word",
        "minijob_by_payee_word",
        "chimney_sweep_in_housing_code",
        "known_rental_payee_on_private_account",
        "weak_signal_above_threshold",
        "weak_signal_below_threshold_left_to_model",
        "d293_code_line_is_no_candidate",
        "dienstreisen_line_is_no_candidate",
        "transfer_depot_rent_never",
        "card_settlement_never_card_purchase_once",
        "rental_line_in_a_counted_category_never",
        "rental_uncounted_other_expense",
        "rental_reimbursed_outlay_by_purpose_word",
        "below_min_amount_ignored",
        "credit_ignored",
        "property_cost_line_is_d161s",
        "shared_iban_is_no_known_rental_payee",
        "refund_nets_into_its_sum",
    },
    "deduction_decide": {
        "handwerker_within_cap",
        "handwerker_cap_reached",
        "handwerker_cash_not_deductible",
        "equipment_computer_full_in_year",
        "equipment_desk_spread",
        "equipment_work_share",
        "werbungskosten_below_allowance",
        "other_insurance_cap_full",
        "telecom_rule",
        "donation_over_300_needs_receipt",
        "childcare_child_too_old",
        "maybe_covered_same_amount",
        "link_writes_no_fact",
        "confirmed_then_fact_withdrawn_reopens",
        "dismissed_does_not_return",
        "dismissed_booked_group_returns_with_growth",
        "rental_private_cost_lands_on_anlage_v",
        "rental_uncounted_covered_after_rebook",
        "insurance_second_payee_joins_the_row",
        "insurance_typed_total_asks_first",
        "needs_name_must_exist_on_target",
        "tax_year_is_payment_year",
    },
    "own_home_statement": {
        "tenant_statement_sorted",
        "certificate_wins_over_words",
        "address_of_a_property_is_the_rental",
        "unknown_position_asks",
        "reserve_contribution_never",
        "year_is_the_year_received",
        "second_statement_same_period_is_maybe_covered",
        "certified_employment_line_is_the_minijob",
    },
    "deduction_documents": {
        "tradesman_bill_alone_asks_how_it_was_paid",
        "tradesman_bill_and_its_line_are_one_candidate",
        "tradesman_bill_paid_in_cash",
        "bill_whose_words_decide_nothing_asks_the_class",
        "cleaning_bill_is_haushaltsnah",
        "bill_paid_by_a_d293_line_is_d293s",
        "bill_paid_in_another_year_is_that_years",
        "donation_receipt_proposes_a_donation",
        "donation_receipt_of_a_d293_line_is_d293s",
        "childcare_bill_takes_the_meals_off",
        "insurance_certificate_typed_by_code",
        "insurance_certificate_of_health_cover_is_the_wage_certificates",
        "insurance_certificate_proves_the_premiums_found",
        "work_bill_for_a_course_is_training",
        "work_bill_for_a_laptop_asks_its_share",
        "dismissed_document_keeps_its_decision_once_its_line_arrives",
        "statement_class_taken_in_another_year_is_covered",
        "statement_year_without_rules_asks_the_year",
        "insurer_premiums_after_its_certificate_was_taken_over_ask",
        "insurer_certificate_uploaded_twice_asks",
        "insurer_of_another_type_joins_the_row",
        "insurer_name_read_is_the_payee",
        "childcare_lines_with_their_bill_take_the_meals_off",
        "childcare_bill_uploaded_twice_asks",
        "childcare_lines_after_the_bill_was_taken_over_ask",
        "kita_certificate_takes_the_year_it_covers",
        "kita_bill_without_a_year_asks_it",
        "donation_receipt_without_a_day_asks_the_year",
        "membership_fee_receipt_is_asked",
        "receipt_naming_both_choices_is_a_donation",
        "health_certificate_with_its_zusatzbeitrag_is_the_wage_certificates",
        "dismissed_bill_paid_next_year_stays_dismissed",
    },
    "deduction_flag_gate": {
        "private_line_consent_off_not_sent",
        "private_line_consent_on_fields",
        "rental_line_never_sent",
        "scanned_once_per_catalogue_version",
        "kind_outside_catalogue_dropped",
        "reason_must_quote_the_line",
        "amount_in_answer_ignored",
        "below_confidence_not_shown",
    },
}
