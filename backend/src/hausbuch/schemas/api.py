"""API-only models: the error envelope, PATCH bodies, action bodies and composite reads.

Spec: docs/phases/phase-1-step-3.md §3.5 (errors) and §4 (endpoints). Request bodies that
create an entity reuse the *Create schemas verbatim; these models cover the rest. Like every
schema they reject unknown fields and are frozen, and they import nothing from the services.

PATCH semantics (§4.1): a field absent from the JSON is unchanged; null clears it where the
field is nullable. A non-nullable field (a name, a label) has `Field(default=None)` only so
that it can be absent: the default is never validated, but an explicit null fails.
Patch.changes() is exactly the keyword arguments the matching update_* service takes (the
services' UNSET convention).
"""

from datetime import date, datetime
from enum import StrEnum
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import ConfigDict, Field, field_validator, model_validator

from .advice import AdviceMode
from .ai import AiProvider
from .allocation import Allocation, AllocationCategory, AllocationSet, MatchingRule
from .bank import (
    ExchangeFileOffer,
    StatementFileImport,
    StatementFileOffer,
    StatementImport,
    Transaction,
)
from .common import (
    Area,
    Fraction,
    IbanInput,
    LivingArea,
    Money,
    NonNegativeMoney,
    PositiveMoney,
    Rate,
    Rooms,
    Schema,
    Year,
)
from .document import (
    Document,
    DocumentExplanation,
    DocumentExtraction,
    DocumentLink,
    DocumentTyping,
    HandFields,
    ManualDocumentFields,
    RetentionResult,
)
from .enums import (
    AccountKind,
    AccountPurpose,
    AcquisitionCostKind,
    DepositForm,
    LinkTarget,
    OperatingCostsTerms,
    PropertyKind,
    ProposalStatus,
    RentModel,
    StateCode,
)
from .household import OpenReturn, OpenTransfer
from .loan import LoanCreate
from .property import Address, OwnerShare, reject_raw_tax_number
from .proposal import Proposal, RecordEntity
from .tax import TaxInputCreate
from .tenancy import InitialRent, RentDueDay, TenancyCreate, TenancyParty

# Validation errors never echo input (spec amendment 1): bodies that carry a tax reference or
# an IBAN hide it from the error's text, like their Create models.
_HIDE_INPUT = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

# --- Errors (§3.5) ---------------------------------------------------------------


class ErrorKind(StrEnum):
    """ErrorResponse.error: the stable string the frontend switches on."""

    VALIDATION = "validation"  # 422: body/query/path failed validation; see detail
    RULE_VIOLATION = "rule_violation"  # 422: a rule or invariant code; see codes / code
    INVALID = "invalid"  # 422: a service refused the request; see message
    UNAUTHENTICATED = "unauthenticated"  # 401
    FORBIDDEN_ORIGIN = "forbidden_origin"  # 403: failed same-origin check (§6.6)
    NOT_FOUND = "not_found"  # 404: see entity_type, entity_id
    CONFLICT = "conflict"  # 409: see code ("tenancy.overlap"), message, constraint
    RETENTION_HOLD = "retention_hold"  # 409: see result
    PAYLOAD_TOO_LARGE = "payload_too_large"  # 413
    UNSUPPORTED_MEDIA_TYPE = "unsupported_media_type"  # 415
    SHUTTING_DOWN = "shutting_down"  # 503, with Retry-After
    INTERNAL = "internal"  # 500: request_id only; details go to the log


class FieldError(Schema):
    """One validation error, whitelisted to these three keys: never input, ctx or url (§3.6)."""

    loc: list[str | int]
    msg: str
    type: str


class BudgetCollision(Schema):
    """Phase 10 §7.15 (g), 3 Dec 2026: a budget category a save gives an amount while a spending
    change of the household plans it too, each as the line's whole month: `budget` the save's
    amount + the fixed payments it keeps on the line; `change` the usual month + the fixed
    payments listed on it + Σ (planned − mean) of the changes, never below 0. The save body's
    `resolutions` keeps one."""

    key: AllocationCategory
    budget: NonNegativeMoney
    change: NonNegativeMoney


class ErrorResponse(Schema):
    """Every non-2xx body. Only the fields that apply to `error` are set (see ErrorKind)."""

    error: ErrorKind
    message: str | None = None
    detail: list[FieldError] | None = None
    codes: list[str] | None = None
    code: str | None = None
    at_number: int | None = None
    entity_type: str | None = None  # an EntityType, or a row name such as "rent_schedule"
    entity_id: UUID | None = None
    constraint: str | None = None  # the database constraint behind a conflict, when known
    result: RetentionResult | None = None
    request_id: UUID | None = None
    # household_scenario.budget_collision only (phase 10 §7.15 (g), 3 Dec 2026)
    collisions: list[BudgetCollision] | None = None


# --- PATCH bodies ------------------------------------------------------------------


class Patch(Schema):
    """Base for partial updates. Absent = unchanged, null = clear (where nullable)."""

    def changes(self) -> dict[str, Any]:
        """The fields the client sent, as keyword arguments for the update_* service."""
        return {name: getattr(self, name) for name in sorted(self.model_fields_set)}


class OwnerPatch(Patch):
    model_config = _HIDE_INPUT

    full_name: str = Field(default=None, min_length=1)
    tax_id_ref: str | None = None
    church_tax: bool = Field(default=None)  # phase 4 D90; not nullable
    tax_state: StateCode | None = None  # null clears it (only without church tax)

    @field_validator("tax_id_ref")
    @classmethod
    def _not_a_raw_tax_number(cls, value: str | None) -> str | None:
        return reject_raw_tax_number(value)


class PropertyPatch(Patch):
    """Non-milestone fields only: the purchase dates and price change through corrections."""

    label: str = Field(default=None, min_length=1, max_length=100)
    kind: PropertyKind = Field(default=None)
    address: Address = Field(default=None)
    build_year: Year = Field(default=None)
    living_area_m2: LivingArea | None = None  # phase 3 D71; null clears it


class AcquisitionCostPatch(Patch):
    """PATCH /acquisition-costs/{id}: null clears paid_on, the Beleg (document_id) or the note."""

    kind: AcquisitionCostKind = Field(default=None)
    amount: PositiveMoney = Field(default=None)
    paid_on: date | None = None
    document_id: UUID | None = None
    note: str | None = None


class UnitPatch(Patch):
    label: str = Field(default=None, min_length=1, max_length=50)
    floor_area_m2: Area = Field(default=None)
    rooms: Rooms | None = None
    mea: Fraction | None = None


class TenantPatch(Patch):
    model_config = _HIDE_INPUT

    full_name: str = Field(default=None, min_length=1)
    email: str | None = None
    phone: str | None = None
    iban: IbanInput | None = None  # write-only; null removes it


class AccountPatch(Patch):
    """PATCH /accounts/{id}. The IBAN cannot change: a different IBAN is another account.
    Moving the anchor (opening_balance, opening_balance_on) re-checks every import."""

    model_config = _HIDE_INPUT

    label: str = Field(default=None, min_length=1, max_length=100)
    bank: str = Field(default=None, min_length=1)
    opening_balance: Money = Field(default=None)
    opening_balance_on: date = Field(default=None)
    is_owner_account: bool = Field(default=None)
    # Phase 6 D156: a bank account's kind stays a bank kind (its IBAN is its identity); a
    # change of purpose re-checks the waiting lines and is refused while the account holds
    # a booking of a category the new purpose does not allow (D159). provider: null clears.
    kind: AccountKind = Field(default=None)
    purpose: AccountPurpose = Field(default=None)
    provider: str | None = Field(default=None, min_length=1, max_length=100)
    min_buffer: NonNegativeMoney = Field(default=None)


class LoanPatch(Patch):
    model_config = _HIDE_INPUT

    lender: str = Field(default=None, min_length=1)
    contract_number: str | None = None
    nominal_rate: Rate = Field(default=None)
    monthly_payment: PositiveMoney = Field(default=None)
    first_payment_on: date = Field(default=None)
    fixed_until: date | None = None
    follow_up_rate: Rate | None = None
    interest_only_before_first_payment: bool = Field(default=None)
    account_iban: IbanInput | None = None  # write-only; null removes it
    # Phase 10 §7.41 (a), D577: the own account the instalments leave from; null clears it.
    paying_account_id: UUID | None = None


class TenancyPatch(Patch):
    """PATCH /tenancies/{id}: the non-milestone fields. Move-in, move-out, notice and contract
    date change through their corrections, the parties through PUT .../parties."""

    model_config = _HIDE_INPUT

    fixed_term_until: date | None = None
    rent_model: RentModel = Field(default=None)
    deposit_amount: NonNegativeMoney = Field(default=None)
    deposit_form: DepositForm = Field(default=None)
    deposit_bank: str | None = None
    deposit_iban: IbanInput | None = None  # write-only; null removes it
    rent_due_day: RentDueDay = Field(default=None)  # phase 3 D67
    operating_costs_terms: OperatingCostsTerms = Field(default=None)  # phase 3 D72


class RentRowCorrection(Patch):
    """POST /rent-schedule/{row_id}/corrections: the correction row's values; an absent field
    keeps the wrong row's value (correct_rent_row)."""

    effective_from: date = Field(default=None)
    cold_rent: NonNegativeMoney = Field(default=None)
    operating_costs_prepayment: NonNegativeMoney = Field(default=None)
    document_id: UUID | None = None


# --- Action bodies -----------------------------------------------------------------


class NotarizedOnCorrection(Schema):
    new_date: date
    purchase_price: PositiveMoney | None = None  # None = keep the recorded price


class DisbursementCorrection(Schema):
    """POST /loans/{id}/corrections/disbursement: the payout date and/or the principal; an
    absent (or null) field keeps the recorded value."""

    new_date: date | None = None
    principal: PositiveMoney | None = None

    @model_validator(mode="after")
    def _something(self) -> Self:
        if self.new_date is None and self.principal is None:
            raise ValueError("give new_date, principal or both")
        return self


class DateCorrection(Schema):
    """Corrects a milestone date: purchase date (Übergang) or move-in."""

    new_date: date


class OwnershipBody(Schema):
    shares: list[OwnerShare] = Field(min_length=1)  # must sum to exactly 1 (service rule)
    effective_date: date | None = None


class TenancyPartiesBody(Schema):
    """PUT /tenancies/{id}/parties: the whole list (exactly one primary; service rule)."""

    parties: list[TenancyParty] = Field(min_length=1)
    effective_date: date | None = None  # from when, if known


class DepositReceivedBody(Schema):
    amount: PositiveMoney
    received_on: date


class NoticeBody(Schema):
    given_by: Literal["tenant", "landlord"]
    given_on: date
    ends_on: date


class EndTenancyBody(Schema):
    end_date: date


class ErasureBody(Schema):
    on_request: bool = False  # the tenant asked and the landlord honours it (D5)


class DocumentTypingBody(Schema):
    """PUT /documents/{id}/typing. `shown_version` is the extraction version the hand fields
    were shown from (0: none yet), required with `fields`; a save from a version that is no
    longer current is refused (document.extraction_stale, phase 2 D37)."""

    typing: DocumentTyping
    fields: ManualDocumentFields | None = None
    shown_version: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _version_with_fields(self) -> Self:
        if self.fields is not None and self.shown_version is None:
            raise ValueError("shown_version is required with fields")
        return self


class LinkBody(Schema):
    target_type: LinkTarget
    target_id: UUID


class PaymentProofBody(Schema):
    """Phase 3 D149: the bill an existing payment proof pays (the to-do's „Vorhandenen
    Nachweis zuordnen“)."""

    bill_id: UUID


# --- Create requests that carry one extra argument of the service -------------------


class TenancyCreateRequest(TenancyCreate):
    """POST /tenancies: TenancyCreate plus the first rent row (create_tenancy's initial_rent)."""

    initial_rent: InitialRent | None = None

    def as_create(self) -> TenancyCreate:
        """The TenancyCreate the service takes, without initial_rent."""
        return TenancyCreate.model_validate(self.model_dump(exclude={"initial_rent"}))


class LoanCreateRequest(LoanCreate):
    """POST /loans: LoanCreate plus the contract date (create_loan's signed_on)."""

    signed_on: date | None = None

    def as_create(self) -> LoanCreate:
        """The LoanCreate the service takes, without signed_on."""
        return LoanCreate.model_validate(self.model_dump(exclude={"signed_on"}))


# --- Composite reads -----------------------------------------------------------------


class DocumentDetail(Schema):
    """GET /documents/{id}: one read transaction over the document and its layers."""

    document: Document
    links: list[DocumentLink]
    extraction: DocumentExtraction | None  # the current (highest) version, if typed fields
    # The typing form's "Felder (von Hand)", read from `extraction` through D37's mapping, so
    # the client never repeats it.
    hand_fields: HandFields
    retention: RetentionResult
    media_type: str  # the file's, as uploaded (document_file.media_type)
    # Whether GET /documents/{id}/original?disposition=inline shows it in the browser (§4.7:
    # PDF and raster images only); otherwise the original is always a download.
    opens_inline: bool
    # Phase 6 D177: a depot document in plain words (what it is, what it means for the
    # account, what Hausbuch does with it); None for any other document.
    explanation: DocumentExplanation | None = None
    # Phase 6 D176 (3), step 4: the statement imports this document is the original of (the
    # account it went to), and, for a card or depot statement uploaded through Dokumente that
    # no account holds yet, the accounts „Auf Konto importieren“ offers.
    statement_imports: list[StatementFileImport] = Field(default_factory=list)
    statement_offer: StatementFileOffer | None = None
    # Phase 6 §19 (D428): for an exchange's export uploaded through Dokumente that no import
    # holds yet, the exchange read from the file and its accounts „Auf Konto importieren“
    # offers.
    exchange_offer: ExchangeFileOffer | None = None
    # Phase 6 §19 (D434): a statement whose reading gave no bookings and that no import
    # holds; the page says so and what to do.
    statement_no_bookings: bool = False
    # Phase 6 §19 (D431 amended): why a waiting statement file gets no „Auf Konto
    # importieren“: the code its import refuses it with (statement.pdf_unbalanced, …).
    statement_file_error: str | None = None
    # D193, „Dokument löschen“: whether DELETE /documents/{id} would delete it, and if not, why
    # (one `document.delete_blocked.<kind>` code per kind of row that depends on it).
    deletable: bool
    delete_blocked_by: list[str]


class LinkTargetRef(Schema):
    """One entity a document is linked to (a document_link row without its own id)."""

    target_type: LinkTarget
    target_id: UUID


class RelatedDocument(Schema):
    """GET /properties/{id}/documents and GET /units/{id}/documents: a document linked to the
    target or to one of its children (units, tenancies, loans), with every such link."""

    document: Document
    # The direct link (target_type property or unit) first, then unit, tenancy and loan
    # links, each group by target_id.
    via: list[LinkTargetRef]


class DepositReceipt(Schema):
    """GET /tenancies/{id}/deposits: one Kaution payment received (a tenancy.deposit_received
    event; the latest of its chain, should one ever be corrected)."""

    event_id: UUID
    amount: PositiveMoney
    received_on: date  # the event's effective date
    recorded_at: datetime


# --- Phase 2 (docs/phases/phase-2.md §6.1, §8.3) --------------------------------------
# Bodies that belong to one module live there: ProposalApplyBody (proposal.py),
# AccountCreate, DeclareBalanceBody and DuplicateDecisionBody (bank.py).


class WorkspaceSettings(Schema):
    """GET /workspace/settings. All three default to false (D16, D26; phase 5 D123)."""

    ai_tenant_documents: bool
    auto_accept_llm: bool
    reminder_emails: bool
    # Phase 6 (migration 0025, D168): switching it on records the member's consent; the
    # other member consents by POST /workspace/settings/ai-consent. Active (private lines
    # reach the model) once two members consented since it was switched on.
    ai_private_accounts: bool = False
    ai_private_accounts_consented_by: list[UUID] = Field(default_factory=list)
    ai_private_accounts_active: bool = False
    # Not a workspace column: whether the process can send mail (TEM configured), set by the
    # route so the settings page can say when the switch has no effect yet.
    reminder_emails_available: bool = False
    # Phase 9 D251 (migration 0048): what the household plan and its explanation may name.
    advice_mode: AdviceMode = AdviceMode.OWN_USE
    # Phase 10 §7.59 1 (D666, migration 0075): where the workspace's AI calls go.
    ai_provider: AiProvider = AiProvider.ANTHROPIC


class AiHealthView(Schema):
    """GET /ai/health (phase 10 §7.59 4, D668): whether the bar „KI ist aus“ shows, why (best
    effort from the provider's error: its limit, refused access, not reachable, any other
    error) and since the first failure of the streak that turned it off. All empty while on."""

    off: bool
    reason: Literal["limit", "auth", "unreachable", "error"] | None = None
    since: datetime | None = None


class WorkspaceSettingsPatch(Patch):
    ai_tenant_documents: bool = Field(default=None)
    auto_accept_llm: bool = Field(default=None)
    reminder_emails: bool = Field(default=None)
    ai_private_accounts: bool = Field(default=None)
    advice_mode: AdviceMode = Field(default=None)
    ai_provider: AiProvider = Field(default=None)


class DocumentUploadResult(Schema):
    """POST /documents with ai = true (§6.1): the document plus the queued proposal to
    poll. proposal_id is null when the upload did not ask for a proposal."""

    document: Document
    proposal_id: UUID | None = None
    proposal_status: ProposalStatus | None = None


class ProposalRerunBody(Schema):
    """POST /documents/{id}/proposals (optional body): read the document again. The
    tenant-data flag is copied from the document's latest proposal; true adds it, false
    never removes it (D16)."""

    contains_tenant_data: bool = False


class AppliedEntity(Schema):
    """One record of an applied proposal and the entity it created or patched (for a link,
    the entity the document was linked to). entity_id is null for a skipped record."""

    key: str
    entity_type: RecordEntity
    mode: Literal["create", "patch", "correction", "unchanged"]
    skipped: bool = False
    entity_id: UUID | None = None


class ProposalApplyResult(Schema):
    """POST /proposals/{id}/apply: the applied proposal and what each record became."""

    proposal: Proposal
    applied: list[AppliedEntity]


class ConfirmAllocationsBody(Schema):
    """PUT /transactions/{id}/allocations: the user's allocation set and the "Künftig immer
    so zuordnen" checkbox.

    Only the set's allocations are read: the rows are written with method `user` and
    confidence 1, whatever method, confidence, rule_id or ai_call_id the body carries. A set
    equal to the current proposed rows confirms those rows as they are (the proposer's method
    stays); one equal to the current confirmed rows changes nothing.

    learn_rule: null = the server default (TransactionAllocations.learn_rule_default for this
    set); true for a set no rule can be learned from is refused with rule.not_learnable.
    The patterns (case-insensitive regular expressions, refused with rule.invalid_pattern
    when they do not compile) narrow the rule, and let a line without an IBAN, or a
    counterparty a matcher owns (D38), have one.
    same_amount_only (D49): the answer to "Gehören die auch zu …?" when other amounts from
    the same IBAN are waiting: true = the rule books only payments of this line's amount (the
    latest confirmed one of its category, read from the ledger); ignored without learn_rule
    and for a rule whose split method checks the amount itself.
    rebook_earlier (phase 6 D160, 14 Nov 2026): with learn_rule, when the name rule is refused
    only for the name's other confirmed lines (rule.conflicts, rule.too_broad), those lines
    are re-booked to this answer's category first, then the rule is learned; refused as
    before when one of them is not a single confirmed row of a learnable household code.
    learn_deposit_iban (phase 6 D162 amended (8), review, 15 Nov 2026): the box „IBAN als
    Einzahlungskonto von <Börse> merken“ the panel shows for TransactionAllocations.
    deposit_iban_offer, ticked. Only when true, sent by a person, and the line, confirmed by
    this answer as internal_transfer_out (alone or with its fee), is still the out leg of the
    link to the deposit the offer named, does the exchange learn the line's counterparty IBAN;
    false or missing (an older client, a bulk confirmation) learns nothing."""

    allocation_set: AllocationSet
    learn_rule: bool | None = None
    counterparty_name_pattern: str | None = Field(default=None, max_length=200)
    purpose_pattern: str | None = Field(default=None, max_length=200)
    same_amount_only: bool = False
    rebook_earlier: bool = False
    learn_deposit_iban: bool = False


class WaitingAmount(Schema):
    """An amount other lines from the same IBAN and sign are waiting with, and how many."""

    amount: Money
    count: int = Field(ge=1)


class NameCategoryCount(Schema):
    """How many earlier lines of the payee are confirmed under one category (phase 6 D160)."""

    category: AllocationCategory
    count: int = Field(ge=1)


class RebookBlockReason(StrEnum):
    """Why an earlier line of the payee cannot be re-booked by „Diese auch auf … umbuchen“
    (phase 6 D160, 14 Nov 2026), in the order the server checks: not_open (excluded, waiting
    for a duplicate decision, or its import not reconciled), split (more than one row),
    scoped (a property, unit, tenancy or loan), document (a Beleg), category (a code no rule
    is learned for), linked (a leg of a transfer link or a depot movement)."""

    NOT_OPEN = "not_open"
    SPLIT = "split"
    SCOPED = "scoped"
    DOCUMENT = "document"
    CATEGORY = "category"
    LINKED = "linked"


class RebookBlocker(Schema):
    """An earlier confirmed line of the payee that „Diese auch auf … umbuchen“ would refuse
    to re-book (phase 6 D160): it must be changed by hand first. category: its one row's
    category, or None for a split; a line already in the chosen category is not re-booked,
    so it blocks nothing for that answer."""

    transaction_id: UUID
    booking_date: date
    amount: Money
    reason: RebookBlockReason
    category: AllocationCategory | None = None


class PurposeStart(Schema):
    """Phase 10 §7.35 (b) 2, D464: one start of a purpose without an IBAN a rule may be learned
    on: `pattern` what the PUT sends as purpose_pattern, `text` the start as the person reads it,
    `waiting` how many waiting lines it books (rules.matching.pattern_waiting)."""

    pattern: str
    text: str
    waiting: int = Field(default=0, ge=0)


class NarrowRuleOffer(Schema):
    """Phase 6 D451 (8 Dec 2026): the narrower rule the panel's box names when the payee's
    name rule is too broad (rule.too_broad) on a private line: „Künftig immer so zuordnen:
    <payee> über <amount>“. `payee`: the payee in plain words (a payment service's as
    „PayPal · <shop>“); `amount`: the line's amount, signed, the only amount the rule books;
    `category`: the one category the payee's earlier lines of this amount were confirmed
    under, the only answer the box is offered for (None: any category a rule may be learned
    for); `waiting`: how many other lines of the payee and this amount wait with a proposal,
    which the re-check after learning books."""

    payee: str
    amount: Money
    category: AllocationCategory | None = None
    waiting: int = Field(default=0, ge=0)


class DepositIbanOffer(Schema):
    """Phase 6 D162 amended (8), review (15 Nov 2026): a private bank debit that is the out
    leg of a current link (the matcher's or a person's) to an exchange's EUR deposit, while
    the exchange has no deposit IBAN and the line's IBAN could become it
    (accounts.deposit_iban_outcome learned). The panel offers the box „IBAN als
    Einzahlungskonto von <exchange_label> merken“, ticked, for an answer of
    internal_transfer_out (alone or with bank_fees), and shows `text`: the paired deposit by
    date and amount and what learning does (rules.matching.deposit_iban_offer_text)."""

    deposit_movement_id: UUID
    exchange_account_id: UUID
    exchange_label: str
    deposit_date: date
    deposit_amount: Money
    text: str


class DepotPayoutChoice(Schema):
    """One depot the button „Aus eigenem Depot ausgezahlt“ offers (phase 10 §7.48, D646)."""

    account_id: UUID
    label: str


class DepotPayoutProvider(Schema):
    """The depots of one provider (`provider` as typed on the first of them, trimmed; None for
    the depots without a provider, listed last), by label."""

    provider: str | None = None
    depots: list[DepotPayoutChoice]


class DepotPayoutOffer(Schema):
    """Phase 10 §7.48 (D646): the button „Aus eigenem Depot ausgezahlt“ on a private current
    account's credit of a reconciled import (not excluded, no open duplicate) naming an IBAN no
    account holds (its IBAN, payment IBAN or an extra IBAN in force), no leg of a current
    transfer link, while the household has a depot: the depots to choose from, grouped by
    provider (compared trimmed and case-folded, as D645 does)."""

    providers: list[DepotPayoutProvider]


class PaidOutFromDepotBody(Schema):
    """POST /transactions/{id}/paid-out-from-depot (phase 10 §7.48, D646): the depot the payout
    came from."""

    account_id: UUID


class TransactionAllocations(Schema):
    """GET / PUT /transactions/{id}/allocations: the line, its current allocation rows
    (proposed or confirmed; none = not matched) and the rule checkbox.

    can_learn_rule: whether a single-category answer for this line can become a rule
    without a typed pattern (false without an IBAN, and for a counterparty a matcher owns,
    D38). learn_rule_default: the checkbox's default for the current rows (off when a rule
    cannot be learned from them, or a category never auto-confirms, review F6).
    no_default_rule_categories: the categories that never auto-confirm (threshold None in
    rules.review.THRESHOLDS), in taxonomy order, so the UI can default the checkbox for rows
    the person types (on unless one of these is among them, §8.1).
    waiting_other_amounts (D49): when a rule can be learned, the other amounts of the lines
    still waiting from the same IBAN hash and sign (reconciled import, not a duplicate, no
    confirmed row), each with its count, most frequent first, at most five; the panel then
    asks whether those belong to the same category (same_amount_only).
    waiting_other_count, waiting_same_amount_count: how many such lines wait in all with
    another amount than this line's and with the same amount, uncapped, so the panel says
    how many waiting lines the rule would book (a payee with many different amounts showed
    only five of them, 14 Nov 2026).
    unlearnable_categories: the categories the line's account takes for which a one-row
    answer can never become a rule, with or without a typed pattern (phase 6 D160 on a
    private account as amended (5): uncategorized, the transfer and depot codes, a
    property bill, work and education; empty on the rental account), in taxonomy order, so
    the UI shows no rule box instead of letting rule.not_learnable refuse the answer.
    rule: the rule this PUT created, if any.
    name_history (phase 6 D160): for a private line whose rule would be on its name (no
    IBAN, or a shared one), the payee's other confirmed lines of the same sign by category,
    most frequent first: what rebook_earlier would re-book. rebook_blockers: with a
    name_history, the payee's earlier confirmed lines rebook_earlier would refuse to re-book
    (rule.rebook_blocked), oldest first, so the panel names them instead of offering it.
    rebooked: how many earlier lines this PUT re-booked.
    suggested_purpose_pattern (14 Nov 2026, principle 7): for a line without an IBAN whose
    answer cannot become a rule on its own (can_learn_rule false) and whose current rows are
    one row of a category a typed pattern learns on this account, `^` + the purpose's first
    word of at least six letters, regex-escaped, when the rule a PUT with it would create
    hits no line with an IBAN and none confirmed under another category or as a split; the
    panel then offers the rule box with this pattern, and learn_rule_default is computed with
    it. None otherwise. suggested_pattern_waiting: how many waiting lines (as in
    waiting_amount_counts, this line excluded, on accounts of its purpose) that rule would
    book.
    payee_label (phase 6 D160 amended (4), 14 Nov 2026): for a payment service's line
    (PayPal, Klarna) the service and the merchant it names („PayPal: DisneyPlus“), whose
    lines the rule books; None for any other line. no_merchant: a payment service's line
    whose merchant cannot be read, so no rule is learned from it (rule.no_merchant) and the
    panel shows no rule box. own_iban (D160 amended (5), review fixes, 15 Nov 2026): a
    private line whose counterparty IBAN is another own account's, always a transfer, so no
    rule is learned from it, typed pattern or not (rule.not_learnable), and the panel shows
    no rule box, no suggested pattern and no pattern field, as for no_merchant.
    deposit_iban_offer (phase 6 D162 amended (8), review, 15 Nov 2026): what the box „IBAN
    als Einzahlungskonto von <Börse> merken“ names, None when no box is shown (no current link
    to an exchange's deposit, or the IBAN would not be learned: the exchange holds one, it
    carries other payees, another own account holds it).
    narrow_rule (phase 6 D451, 8 Dec 2026): when can_learn_rule is false because the payee's
    name rule is too broad (rule.too_broad), the narrower rule „<payee> über <amount>“ a PUT
    with learn_rule and same_amount_only learns (NarrowRuleOffer); None otherwise. The
    suggested purpose pattern is then not offered.
    depot_payout_offer (phase 10 §7.48, D646): the button „Aus eigenem Depot ausgezahlt“ and
    its depots (DepotPayoutOffer); None when it is not offered."""

    transaction: Transaction
    allocations: list[Allocation]
    can_learn_rule: bool
    learn_rule_default: bool
    no_default_rule_categories: list[AllocationCategory]
    waiting_other_amounts: list[WaitingAmount] = Field(default_factory=list)
    waiting_other_count: int = Field(default=0, ge=0)
    waiting_same_amount_count: int = Field(default=0, ge=0)
    unlearnable_categories: list[AllocationCategory] = Field(default_factory=list)
    rule: MatchingRule | None = None
    name_history: list[NameCategoryCount] = Field(default_factory=list)
    rebook_blockers: list[RebookBlocker] = Field(default_factory=list)
    rebooked: int = 0
    suggested_purpose_pattern: str | None = None
    suggested_pattern_waiting: int = Field(default=0, ge=0)
    payee_label: str | None = None
    no_merchant: bool = False
    own_iban: bool = False
    deposit_iban_offer: DepositIbanOffer | None = None
    narrow_rule: NarrowRuleOffer | None = None
    depot_payout_offer: DepotPayoutOffer | None = None
    # Phase 10 §7.35 (b), D463, D464: the starts of the purpose offered to tick (the first is
    # suggested_purpose_pattern), and why no rule can be learned when none is offered
    suggested_purpose_starts: list[PurposeStart] = Field(default_factory=list)
    rule_refusal: str | None = None


class PurposeStarts(Schema):
    """GET /transactions/{id}/purpose-starts?category= (phase 10 §7.46 (3), D630): the starts
    of the purpose offered to tick for another category than the line's current one (or for a
    line with no row yet), checked as the card's own `suggested_purpose_starts`, and the rule
    card's refusal for that category (None while a rule is offered)."""

    category: AllocationCategory
    starts: list[PurposeStart] = Field(default_factory=list)
    rule_refusal: str | None = None


class InboxItemKind(StrEnum):
    """GET /inbox (§8.3): one list, newest first."""

    PROPOSAL = "proposal"  # a ready proposal to review
    READ_FAILED = "read_failed"  # "Konnte nicht gelesen werden"
    BLOCKED_TENANT_DATA = "blocked_tenant_data"
    IMPORT_UNRECONCILED = "import_unreconciled"
    IMPORT_PENDING_BALANCE = "import_pending_balance"
    POSSIBLE_DUPLICATE = "possible_duplicate"
    ALLOCATION_PROPOSED = "allocation_proposed"  # a proposed allocation set to confirm
    UNMATCHED = "unmatched"  # "Nicht zugeordnet": no allocation set at all
    # phase 4b D110: last year's Jahresfragen, from 1 January until every slot is answered
    QUESTIONNAIRE_OPEN = "questionnaire_open"
    # phase 11 step 4 (§12): a tax year with open deduction candidates, counted once (`count`)
    DEDUCTION_CANDIDATES = "deduction_candidates"
    # Phase 5 (§5.4, §6.2, D117, D120, D122); the screen groups them under "Automatisch".
    BANK_APPROVAL_NEEDED = "bank_approval_needed"  # a scheduled sync met a pushTAN demand
    BANK_SYNC_FAILED = "bank_sync_failed"  # a run failed and waits for a person
    BANK_BALANCE_DRIFT = "bank_balance_drift"  # HKSAL differs from the last reconciled closing
    # 14 Nov 2026: the bank refuses the PDF statement fetch for lack of permission (9370)
    BANK_STATEMENTS_REFUSED = "bank_statements_refused"
    EMAIL_RECEIVED = "email_received"  # attachments of forwarded mails, last 24 h
    EMAIL_FAILED = "email_failed"  # a forwarded mail failed three times
    EMAIL_INBOX_FAILED = "email_inbox_failed"  # the poll cannot log in, open its label or connect
    REMINDER = "reminder"  # an action reminder visible today
    # Phase 6 D162: a transfer leg to link (several counterparts fit, or one fits unlinked) or
    # one past its window without a counterpart; `transfer` carries the leg and candidates.
    TRANSFER_LINK = "transfer_link"
    TRANSFER_UNMATCHED = "transfer_unmatched"
    # Phase 6 D161: a private line paying a property bill that has no private_cost row yet
    # (path 2, `private_costs` as POST /transactions/{id}/private-costs records them), and a
    # private line booked hh_property_cost without a bill (path 3, „Beleg hochladen“).
    PROPERTY_COST_ROW = "property_cost_row"
    PROPERTY_COST_BILL = "property_cost_bill"
    # Review F2: the bill's private_cost rows are in another year than the confirmed private
    # line paid them; `tax_year` is the year paid (POST /transactions/{id}/private-costs/year).
    PROPERTY_COST_YEAR = "property_cost_year"
    # Review F4: the line's attached bill yields no row yet (not read, not a bill, no property,
    # no amount or date); `document_id` is the document to open.
    PROPERTY_COST_DOCUMENT = "property_cost_document"
    # Phase 6 step 4 (principle 7): a depot's latest report disagrees with the confirmed
    # movements to its date, re-checked on every read; `account_id` is the depot,
    # `document_id` the report.
    # Phase 6 §19 (D434): a statement whose reading gave no bookings and that no import holds;
    # `document_id` is the statement.
    STATEMENT_NO_BOOKINGS = "statement_no_bookings"
    HOLDINGS_MISMATCH = "holdings_mismatch"
    # Phase 10 §7.47 9 (D642), computed on read: a depot whose IBAN the transfer tick taught
    # and whose statement prints another; `account_id` is the depot („Verrechnungskonto
    # behalten“ or „Vergessen“).
    DEPOT_IBAN_CHECK = "depot_iban_check"
    # Phase 10 §7.47 12 (D645), computed on read: a payout naming a clearing IBAN several
    # depots share, not linked and not answered; `transaction_id` is the bank line,
    # `portfolios` the depots holding the IBAN („Aus welchem Portfolio?“).
    PAYOUT_PORTFOLIO = "payout_portfolio"
    # D292 (1): a trade line of a depot's cash statement whose ISIN or units cannot be read
    # and whose trade no movement carries („Kauf ohne Stückzahl“).
    DEPOT_TRADE_WITHOUT_UNITS = "depot_trade_without_units"
    # D292 amended (b), 23 Nov 2026: a statement line whose trade a confirmation or a report
    # booked with other units or another amount.
    DEPOT_STATEMENT_TRADE_DIFFERS = "depot_statement_trade_differs"
    # Phase 6 step 5b (D174 (4), D167 (1)), computed on read; `asset_id` is the asset:
    # an ETF whose issuer's NAV file failed on seven daily runs in a row („Kurs
    # eintragen“), and a held asset nothing can price („Kursquelle wählen“).
    PRICE_SOURCE_FAILED = "price_source_failed"
    PRICE_NO_SOURCE = "price_no_source"
    # Phase 6 D264 (7), computed on read: on the newest day a depot report priced a fund, its
    # issuer NAV, else its Lang & Schwarz price, is more than 2 % from the report's price;
    # `asset_id` the fund, `document_id` the report („Bericht öffnen“).
    PRICE_REPORT_DIFFERS = "price_report_differs"
    # Phase 6 step 5a (D166 amended, D178): an exchange import waiting for the balances the
    # exchange shows, or whose typed balances disagree (`import_id`, `account_id`); its
    # proposed coin withdrawals, answered all at once (`import_id`); one coin movement that
    # waits for a person, a crypto deposit or an unknown row (`movement_id`).
    EXCHANGE_PENDING_BALANCE = "exchange_pending_balance"
    EXCHANGE_UNRECONCILED = "exchange_unreconciled"
    EXCHANGE_WITHDRAWALS = "exchange_withdrawals"
    EXCHANGE_MOVEMENT = "exchange_movement"
    # Phase 6 D162 amended (7), 15 Nov 2026: a credit on a private account that returns an
    # earlier debit of it (a recalled transfer, a returned direct debit), computed on read;
    # `returned` carries the credit and the debits it may return, `transaction_id` the credit.
    RETURNED_PAYMENT = "returned_payment"
    # Phase 7 wallet screens (D183, D185, D186; principle 7), computed on read; `account_id`
    # is the wallet. wallet_groups: one card per wallet for its proposed groups without a
    # question (a first sync proposes the whole history, answered on the wallet page);
    # wallet_change: a Bitcoin change card (`group_id`, answered by „Ja, eigene Adresse“ or
    # „Nein, Empfänger“); wallet_question: another group a person must look at (`group_id`);
    # wallet_sync: addresses whose source needs a person (a missing key, a refused, failed or
    # throttled run; `error_code` is the state); wallet_unreconciled, wallet_coins_left.
    WALLET_GROUPS = "wallet_groups"
    WALLET_CHANGE = "wallet_change"
    WALLET_QUESTION = "wallet_question"
    WALLET_SYNC = "wallet_sync"
    WALLET_UNRECONCILED = "wallet_unreconciled"
    WALLET_COINS_LEFT = "wallet_coins_left"
    # Phase 6 D260 amended (9), 16 Nov 2026 (principle 7), computed on read: a value typed
    # under Einstellungen › Zugangsschlüssel no longer decrypts (the session key changed); the
    # reasoning names the groups and labels and what stopped, never a value.
    APP_SECRET_UNREADABLE = "app_secret_unreadable"
    # Phase 10 §7.15 (f), D325: „Budget prüfen“, something the saved budget relied on moved.
    BUDGET_CHECK = "budget_check"
    # Phase 10 §7.18 (e) 5 (Q-O204): the AI's kind of a payment below its threshold,
    # „Einmalig?“ or „Ein Abo?“; `transaction_id` the payment, answered on its panel.
    SPENDING_KIND = "spending_kind"


class PortfolioChoice(Schema):
    """One depot a payout_portfolio card offers (phase 10 §7.47 12, D645)."""

    account_id: UUID
    label: str


class PortfolioChosenBody(Schema):
    """POST /transactions/{id}/portfolio (phase 10 §7.47 12, D645): the depot the payout came
    from."""

    account_id: UUID


class PortfolioChosen(Schema):
    """The answer's result: whether the payout was linked to the chosen depot's cash-out."""

    linked: bool


class InboxItem(Schema):
    """One thing to act on, with a one-line reasoning and one question. Exactly the ids its
    action endpoint needs are set."""

    kind: InboxItemKind
    created_at: datetime
    reasoning: str | None = None
    question: str | None = None
    document_id: UUID | None = None
    proposal_id: UUID | None = None
    import_id: UUID | None = None
    possible_duplicate_id: UUID | None = None
    transaction_id: UUID | None = None
    tax_year: int | None = None  # questionnaire_open's year; property_cost_year's year paid
    account_id: UUID | None = None  # phase 5: the bank_* kinds; phase 6: a private line
    sync_id: UUID | None = None  # phase 5: bank_approval_needed, bank_sync_failed
    reminder_id: str | None = Field(default=None, max_length=160)  # phase 5: reminder
    property_id: UUID | None = None  # phase 6: the property_cost_* kinds
    movement_id: UUID | None = None  # phase 6 step 5a: exchange_movement
    transfer: OpenTransfer | None = None  # phase 6: the transfer_* kinds
    returned: OpenReturn | None = None  # phase 6 D162 amended (7): returned_payment
    asset_id: UUID | None = None  # phase 6 step 5b: the price_* kinds
    private_costs: list[TaxInputCreate] = Field(default_factory=list)  # property_cost_row
    # read_failed: the proposal's error code; proposal.bank_file_not_read (a card or depot
    # statement) is answered with „Auf Konto importieren“, not a new read (phase 6 D176 (3));
    # proposal.exchange_export_not_read (step 5a, D166) points to the exchange account's page
    error_code: str | None = None
    # allocation_proposed (phase 6 D159 amended 13 Nov 2026): the proposal's category when it
    # has one part, and whether „Alle bestätigen“ may confirm it with the others of that
    # category (a private line, one part, a plain household code; a model question no longer
    # keeps it out, the list shows it, Luis 14 Nov 2026).
    category: AllocationCategory | None = None
    bulk_confirmable: bool = False
    # holdings_mismatch (phase 6 D165 amended 15 Nov 2026): how many trades of the depot's
    # reports no movement carries, which „Umsätze aus dem Bericht buchen“ books
    # (POST /accounts/{id}/report-trades); None when there are none.
    report_trades: int | None = None
    # the phase 7 wallet cards: wallet_change and wallet_question's movement group
    group_id: UUID | None = None
    # payout_portfolio (phase 10 §7.47 12, D645): the depots to choose from, one button each
    portfolios: list[PortfolioChoice] = Field(default_factory=list)
    # deduction_candidates (phase 11 step 4): the year's open candidates
    count: int | None = None
    # unmatched (phase 10 §7.57 6, D663): a private line no rule or receipt explains while the AI
    # may not see private lines; the payment panel then shows no reason line (the list keeps it)
    ai_off: bool = False


class InboxLines(Schema):
    """GET /inbox/lines (phase 10 §7.3 (5)): the bank lines and statement imports Zu prüfen's
    cards look up, instead of every account's lines and imports. `transactions`: each inbox
    item's line and both lines of every possible duplicate; `imports`: each item's statement
    import and those duplicate lines' imports. Each serialised exactly as
    GET /accounts/{id}/transactions and /imports serialise it."""

    transactions: list[Transaction]
    imports: list[StatementImport]


class AiRetryResult(Schema):
    """POST /inbox/ai-retry (D50): how many waiting lines were sent to the model again."""

    queued: int
    private_held_back: int


class ConfirmCategoryBody(Schema):
    """POST /inbox/confirm-category (phase 6 D159 amended 13 Nov 2026, „Alle bestätigen“):
    the lines the person saw in the list, and the category they were listed under. Never a
    category alone: only these lines are confirmed."""

    category: AllocationCategory
    transaction_ids: list[UUID] = Field(min_length=1, max_length=1000)


class ConfirmCategorySkip(Schema):
    """A listed line left as it is: its proposal is no longer a waiting one-part proposal of
    the category (it changed since the list was shown), or the line no longer counts (merged
    as a duplicate, its import not reconciled). A model question is no reason (14 Nov 2026)."""

    transaction_id: UUID
    reason: Literal["not_open", "not_waiting", "split", "category_changed"]


class ConfirmCategoryResult(Schema):
    confirmed: int
    skipped: list[ConfirmCategorySkip]
