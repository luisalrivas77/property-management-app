"""Event envelope, the event catalog (phase 1, plus phase 2's in docs/phases/phase-2.md
§3.5), and the History timeline shapes.

Principle 4: domain changes are events; corrections are new events, never overwrites.
The domain tables hold current state and are written in the same transaction as the event.

Rules every event obeys (checked by Event's validator and by the DB):
- type is "<entity_type>.<verb>", and its prefix equals entity_type.
- payload validates against the payload model registered for that type.
- effective_date is required, optional or forbidden per type (EVENT_CATALOG).
- A correction carries corrects_event_id, repeats the same type and entity, and its payload is
  the full corrected payload (not a diff). An event is corrected at most once; chains go forward.
- Tenant personal data never appears in a payload: events outlive GDPR erasure. Phase 2
  payloads carry ids, counts, amounts, hashes, types and field *names*; never a counterparty
  name, a purpose text, a tenant name or a model's text (§3.5).
"""

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import Field, JsonValue, model_validator

from .advice import AdviceMode, ExplanationReason, ExplanationStatus, ViolationCode
from .ai import AiProvider, ConfidenceLevel
from .allocation import (
    HMAC_PATTERN,
    AllocationCategory,
    AllocationMethod,
    HmacHex,
    MatchingRuleCreate,
    SplitMethod,
)
from .app_secrets import AppSecretName
from .bank import StatementFormat
from .bank_sync import (
    PRIMARY_SLOT,
    BankCode,
    BankParameters,
    CredentialSlot,
    LoginMasked,
    SyncStatus,
    SyncTrigger,
)
from .budget import BudgetKeepAnswer
from .chain import AddressKind, Chain, GroupKind
from .common import (
    Area,
    BuildingShare,
    Confidence,
    Fraction,
    MaskedIban,
    Money,
    NonNegativeMoney,
    PositiveMoney,
    Rate,
    Rooms,
    Schema,
    Sha256Hex,
    TaxRate,
    TaxYear,
    Year,
)
from .elster import (
    ElsterCertificateChanged,
    ElsterConfirmed,
    ElsterIdentityRecorded,
    ElsterLiveChanged,
    ElsterNoticesSeen,
    ElsterSenderChanged,
    ElsterTransmitted,
)
from .elster_belege import ElsterBelegDecided
from .emergency_folder import EmergencyFolderUpdated
from .enums import (
    AccountKind,
    AccountPurpose,
    AcquisitionCostKind,
    ActorType,
    BalanceSource,
    DocumentSource,
    DocumentSubtype,
    DocumentType,
    DuplicateStatus,
    EntityType,
    ExtractionKind,
    IncomeInputKind,
    LinkTarget,
    PriceSplitSource,
    PropertyKind,
    QuestionnaireAnswerValue,
    RentChangeReason,
    RentModel,
    ReturnInputKind,
    StateCode,
)
from .health import NameSource
from .household import (
    AssetKind,
    DepositIbanOutcome,
    HoldingSource,
    MovementImportFormat,
    MovementKind,
    MovementSource,
    PriceSourceKind,
    TransferLinkKind,
    TransferMatchedBy,
)
from .performance import INCOME_INPUT_VALUES, IncomeInputValue, Levers, income_value_by_kind
from .property import OwnerShare
from .proposal import FieldDecision, RecordEntity
from .recurring import RecurringInterval, SpendingJudgementKind, SpendingMarkAnswer
from .reminders import (
    NotificationChannel,
    ReminderAckAction,
    ReminderId,
    ReminderKind,
    ReminderScope,
)
from .tax import (
    TAX_INPUT_VALUES,
    FormStatus,
    PriceRenovation,
    PrivateCostValue,
    TaxExportKind,
    TaxInputKind,
    TaxInputValue,
    value_by_kind,
)
from .tenancy import TenancyParty

# --- Payloads ----------------------------------------------------------------


class Empty(Schema):
    """The event itself is the fact (e.g. move-in on effective_date)."""


class FieldChange(Schema):
    old: JsonValue
    new: JsonValue


class Updated(Schema):
    """Non-milestone field changes. Milestone dates change only through a correcting event."""

    changes: dict[str, FieldChange] = Field(min_length=1)
    reason: str | None = None


class OwnerCreated(Schema):
    """owner.created. church_tax and tax_state since migration 0016 (phase 4 D90).
    marginal_tax_rate is legacy: events written before 0016 carry the typed rate, and the event
    log keeps it (the rate moved to an income_input row). exclude=True keeps it out of every
    new payload, while an old payload still validates."""

    church_tax: bool = False
    tax_state: StateCode | None = None
    marginal_tax_rate: TaxRate | None = Field(default=None, exclude=True)


class PropertyCreated(Schema):
    label: str
    kind: PropertyKind
    build_year: Year
    purchase_price: PositiveMoney


class PurchaseNotarized(Schema):
    purchase_price: PositiveMoney


class OwnershipSet(Schema):
    shares: list[OwnerShare] = Field(min_length=1)


class AcquisitionCostRecorded(Schema):
    cost_id: UUID
    kind: AcquisitionCostKind
    amount: PositiveMoney
    document_id: UUID | None = None


class AcquisitionCostUpdated(Schema):
    """A Nebenkosten row's note changed. The note is free text that may name people, so, as
    on create, its value is never recorded: note_changed only says that it changed. A change
    of a traced field (kind, amount, paid_on, document_id) is recorded as a correcting
    property.acquisition_cost_recorded instead (F2, decided 6 Nov 2026), so the service
    leaves `changes` empty."""

    cost_id: UUID
    changes: dict[str, FieldChange] = Field(default_factory=dict)
    note_changed: bool = False

    @model_validator(mode="after")
    def _something_changed(self) -> Self:
        if not self.changes and not self.note_changed:
            raise ValueError("an acquisition cost update must change something")
        return self


class AcquisitionCostRemoved(Schema):
    """A Nebenkosten row entered by mistake was deleted; this keeps what it said (not its
    note, see AcquisitionCostUpdated)."""

    cost_id: UUID
    kind: AcquisitionCostKind
    amount: PositiveMoney
    paid_on: date | None = None
    document_id: UUID | None = None


class PriceSplitRecorded(Schema):
    split_id: UUID
    source: PriceSplitSource
    building_share: BuildingShare
    evidence_document_id: UUID | None = None


class PriceSplitSelected(Schema):
    split_id: UUID


class UnitCreated(Schema):
    label: str
    floor_area_m2: Area
    rooms: Rooms | None = None
    mea: Fraction | None = None


class TenantField(StrEnum):
    FULL_NAME = "full_name"
    EMAIL = "email"
    PHONE = "phone"
    IBAN = "iban"


class ErasureBasis(StrEnum):
    """Why a tenant's personal data could be erased (decided by Luis, 5 Nov 2026)."""

    RETENTION_EXPIRED = "retention_expired"  # the 4-year default after the last tenancy passed
    NO_TENANCY = "no_tenancy"  # an applicant who never had a tenancy
    # The tenant asked (GDPR Art. 17) and the landlord chose to honour it after move-out, inside
    # the claims period. Never possible while a tenancy runs: the data performs the lease.
    DATA_SUBJECT_REQUEST = "data_subject_request"


class TenantErased(Schema):
    """Records the basis of an erasure, never any of the erased values. The counts are what
    the erasure scrub cleared (phase-2.md D42 (3)); they default to 0 so events written
    before the scrub existed still read."""

    basis: ErasureBasis
    proposals_scrubbed: int = Field(default=0, ge=0)
    ai_calls_scrubbed: int = Field(default=0, ge=0)
    rules_disabled: int = Field(default=0, ge=0)


class TenantUpdated(Schema):
    """Names the fields that changed, never their values."""

    changed_fields: list[TenantField] = Field(min_length=1)


class TenancyCreated(Schema):
    """Move-in and move-out are their own milestones (tenancy.started / tenancy.ended), so a
    corrected move-in date never leaves a stale copy here."""

    tenant_ids: list[UUID] = Field(min_length=1)
    rent_model: RentModel
    fixed_term_until: date | None = None
    deposit_amount: NonNegativeMoney


class RentScheduled(Schema):
    rent_schedule_id: UUID
    effective_from: date
    cold_rent: NonNegativeMoney
    operating_costs_prepayment: NonNegativeMoney
    reason: RentChangeReason
    supersedes_id: UUID | None = None


class DepositReceived(Schema):
    amount: PositiveMoney


class TenancyPartiesSet(Schema):
    """The whole party list after a change (a tenant added or removed, another primary):
    tenant ids and roles only, never names (D5)."""

    parties: list[TenancyParty] = Field(min_length=1)


class NoticeGiven(Schema):
    given_by: Literal["tenant", "landlord"]
    ends_on: date


class LoanCreated(Schema):
    lender: str
    principal: PositiveMoney
    nominal_rate: Rate
    monthly_payment: PositiveMoney
    first_payment_on: date
    fixed_until: date | None = None
    follow_up_rate: Rate | None = None
    # Added 8 Nov 2026; events stored before it lack the key and read as false.
    interest_only_before_first_payment: bool = False


class LoanDisbursed(Schema):
    amount: PositiveMoney


class DocumentUploaded(Schema):
    sha256: Sha256Hex
    media_type: str
    size_bytes: int = Field(gt=0)
    source: DocumentSource


class DocumentField(StrEnum):
    TYPE = "type"
    SUBTYPE = "subtype"
    TITLE = "title"
    DOCUMENT_DATE = "document_date"
    TAX_YEAR = "tax_year"


class DocumentTyped(Schema):
    """The typing as it now stands, and which fields changed. The title's value is never
    recorded: it often names the tenant (D5)."""

    type: DocumentType
    subtype: DocumentSubtype | None = None
    document_date: date | None = None  # a retention input, so its value is traced
    tax_year: TaxYear | None = None
    changed_fields: list[DocumentField] = Field(default_factory=list)
    extraction_version: int | None = Field(default=None, ge=1)


class DocumentLinked(Schema):
    target_type: LinkTarget
    target_id: UUID


class DocumentDeleted(Schema):
    """„Dokument löschen“ (D193, 14 Nov 2026): a document nothing depended on was deleted with
    its own readings and suggestions. Only its typing at deletion is kept: no file name, title,
    SHA-256 or content, so the event says that a document was deleted, not which one. The
    document's earlier events stay (principle 4)."""

    type: DocumentType | None = None
    subtype: DocumentSubtype | None = None


# --- Phase 2 payloads (docs/phases/phase-2.md §3.5) ------------------------------


class WorkspaceSetting(StrEnum):
    """The workspace's boolean settings: the two columns migration 0005 adds (D16, D26),
    phase 5's `reminder_emails` (migration 0019, D123) and phase 6's `ai_private_accounts`
    (migration 0025, D168)."""

    AI_TENANT_DOCUMENTS = "ai_tenant_documents"
    AUTO_ACCEPT_LLM = "auto_accept_llm"
    REMINDER_EMAILS = "reminder_emails"
    AI_PRIVATE_ACCOUNTS = "ai_private_accounts"


class WorkspaceSettingsChanged(Schema):
    """Changed setting names and their new values (booleans only). Phase 6 D168: switching
    `ai_private_accounts` on records the member who consented (absent before 0025)."""

    changes: dict[WorkspaceSetting, bool] = Field(min_length=1)
    consented_by: UUID | None = None


class DocumentClassified(Schema):
    ai_call_id: UUID
    type: DocumentType
    subtype: DocumentSubtype | None = None
    confidence: ConfidenceLevel
    contains_tenant_data: bool


class DocumentExtracted(Schema):
    """Field names only: the values may quote tenant data and stay in the extraction."""

    ai_call_id: UUID
    extraction_version: int = Field(ge=1)
    kind: ExtractionKind
    field_names: list[str]


class DocumentReadFailed(Schema):
    error_code: str = Field(min_length=1)
    attempts: int = Field(ge=1)


class ProposalNoted(Schema):
    """proposal.created / .superseded / .rejected. kind is null while unclassified."""

    document_id: UUID
    kind: ExtractionKind | None = None
    record_keys: list[str] = Field(default_factory=list)


class AppliedRecord(Schema):
    """One record of an applied proposal: what it became, and per field what the user did,
    never the value. entity_id is null for a skipped record."""

    key: str
    mode: Literal["create", "patch", "correction", "unchanged"]
    skipped: bool = False
    entity_type: RecordEntity
    entity_id: UUID | None = None
    decisions: dict[str, FieldDecision] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _entity(self) -> Self:
        if not self.skipped and self.entity_id is None:
            raise ValueError("an applied record names the entity it created or patched")
        return self


class ProposalApplied(Schema):
    document_id: UUID
    kind: ExtractionKind | None = None
    records: list[AppliedRecord] = Field(min_length=1)


class UserSignedIn(Schema):
    passkey_id: UUID


class UserSessionsRevoked(Schema):
    count: int = Field(ge=0)


class UserPasskeyEnrolled(Schema):
    passkey_id: UUID
    label: str = Field(min_length=1, max_length=100)


class UserPasskeyRef(Schema):
    """user.passkey_renamed / .passkey_removed: the passkey's id only."""

    passkey_id: UUID


class UserInvited(Schema):
    invite_id: UUID
    invited_user_id: UUID


class UserEnrolled(Schema):
    invite_id: UUID


class AccountCreated(Schema):
    """Phase 6 (D156): a depot or an exchange has no IBAN, and every account a kind and a
    purpose; events written before migration 0025 carry neither (the defaults)."""

    label: str
    bank: str
    iban_masked: MaskedIban | None = None
    opening_balance: Money
    opening_balance_on: date
    is_owner_account: bool = False
    kind: AccountKind = AccountKind.BANK_CURRENT
    purpose: AccountPurpose | None = None
    provider: str | None = None
    # Phase 6 D176: a credit card's customer number, masked, when typed at creation
    external_ref_masked: str | None = None


class AccountIbanLearned(Schema):
    """Phase 10 §7.42 (D590, D593): the counterparty IBAN of a bank line became an own
    account's (its IBAN, or a credit card's payment IBAN when `payment`) by a person's tick
    „Künftig solche Überträge automatisch verknüpfen“ on a transfer's link; masked only."""

    iban_masked: MaskedIban
    payment: bool = False
    transaction_id: UUID
    # D593 amended: the learned rules learning switched off, which forgetting switches on.
    rules_switched_off: list[UUID] = Field(default_factory=list)


class AccountIbanForgotten(Schema):
    """Phase 10 §7.42 (D593): a person forgot an IBAN learned by the tick; the account holds
    none again (masked only), and the rules its learning switched off are on again."""

    iban_masked: MaskedIban
    payment: bool = False
    rules_switched_on: list[UUID] = Field(default_factory=list)


class AccountIbanAdded(Schema):
    """Phase 10 §7.47 2 (D635): the counterparty IBAN of a bank line became an extra (clearing)
    IBAN of a depot by a person's tick (or kept so by „Verrechnungskonto behalten“, D642,
    `transaction_id` then the line the tick learned it from); masked only."""

    extra_iban_id: UUID
    iban_masked: MaskedIban
    transaction_id: UUID | None = None
    rules_switched_off: list[UUID] = Field(default_factory=list)


class AccountIbanRemoved(Schema):
    """Phase 10 §7.47 2 (D635): a person forgot an extra IBAN („Vergessen“); masked only."""

    extra_iban_id: UUID
    iban_masked: MaskedIban
    rules_switched_on: list[UUID] = Field(default_factory=list)


class StatementImported(Schema):
    account_id: UUID
    document_id: UUID
    format: StatementFormat
    lines_total: int = Field(ge=0)
    lines_new: int = Field(ge=0)
    lines_skipped: int = Field(ge=0)
    first_booking_on: date | None = None
    last_booking_on: date | None = None
    transaction_ids: list[UUID] = Field(default_factory=list)  # the new lines
    # Phase 6 D173 (3): the balance the file states beside its lines (DKB's „Kontostand
    # vom“), the pre-fill of the closing the user confirms; absent for every other format.
    stated_closing: Money | None = None
    stated_closing_on: date | None = None
    # Phase 6 D176: a card statement's card (its last four digits only, never more of the
    # number) and the payment IBAN it prints, masked: the proposal the account page offers to
    # confirm (D176 (4)); absent for every other format.
    card_last4: str | None = Field(default=None, pattern=r"^[0-9]{4}$")
    payment_iban_masked: MaskedIban | None = None
    # Phase 6 step 4: the IBAN a depot's cash statement prints, masked: the proposal the
    # account page offers to confirm (D156 amended); absent for every other format.
    account_iban_masked: MaskedIban | None = None


class StatementBalanceChecked(Schema):
    """statement.reconciled / .unreconciled. difference = declared_closing - computed_closing;
    opening_difference = declared_opening - computed_opening (null without a declared one)."""

    declared_opening: Money | None = None
    computed_opening: Money
    declared_closing: Money | None = None
    computed_closing: Money
    difference: Money | None = None
    opening_difference: Money | None = None
    balance_source: BalanceSource


class StatementDuplicateResolved(Schema):
    possible_duplicate_id: UUID
    transaction_id: UUID
    other_transaction_id: UUID
    status: DuplicateStatus

    @model_validator(mode="after")
    def _decided(self) -> Self:
        if self.status is DuplicateStatus.OPEN:
            raise ValueError("a resolution is kept_both or merged")
        return self


class AllocatedPart(Schema):
    allocation_id: UUID
    category: AllocationCategory
    amount: Money
    property_id: UUID | None = None
    unit_id: UUID | None = None
    tenancy_id: UUID | None = None
    loan_id: UUID | None = None
    service_period_start: date | None = None
    service_period_end: date | None = None
    recurring: bool


class TransactionAllocated(Schema):
    """transaction.allocated; auto = confirmed without a person (rule or matcher)."""

    allocation_ids: list[UUID] = Field(min_length=1)
    allocations: list[AllocatedPart] = Field(min_length=1)
    method: AllocationMethod
    confidence: Confidence
    rule_id: UUID | None = None
    ai_call_id: UUID | None = None
    auto: bool


class TransactionReallocated(TransactionAllocated):
    supersedes: list[UUID] = Field(min_length=1)


class TransactionResortProposed(TransactionReallocated):
    """transaction.resort_proposed (phase 6 D159 amended 14 Nov 2026, migration 0032): the
    one-off re-sort into the subcategories proposed a finer code for a line booked in its
    group's fallback, and the proposal superseded the confirmed rows (`supersedes`); a person
    confirms it (transaction.allocated) or answers otherwise in Zu prüfen. `auto` is always
    false: the re-sort never books. `prompt_version`: the household prompt the run asked
    with, None when a learned rule or a matcher answered."""

    prompt_version: str | None = None


class TransactionPortfolioChosen(Schema):
    """transaction.portfolio_chosen (phase 10 §7.47 12, D645): a person's answer to „Aus welchem
    Portfolio?“: the depot a payout naming a clearing IBAN several depots share came from. A
    later answer supersedes it (append-only)."""

    account_id: UUID


class RuleRecorded(Schema):
    """rule.created / .disabled. Never an amount (D25), and never a pattern: a pattern is
    free text the user typed or the model inferred (it can name a person), and events are
    kept for good. The full matcher stays on the matching_rule row; the event records the
    IBAN hash, the sign and which patterns exist."""

    counterparty_iban_hmac: HmacHex | None = Field(default=None, pattern=HMAC_PATTERN)
    amount_sign: Literal["credit", "debit"] | None = None
    has_name_pattern: bool
    has_purpose_pattern: bool
    split_method: SplitMethod
    category: AllocationCategory | None = None
    # D51, as_last_split's kind; default None, so events before it still read
    categories: list[AllocationCategory] | None = None
    property_id: UUID | None = None
    tenancy_id: UUID | None = None
    loan_id: UUID | None = None
    recurring: bool = False
    created_from_allocation_id: UUID | None = None
    same_amount_only: bool = False  # D49; default false, so events before it still read

    @model_validator(mode="after")
    def _matches_something(self) -> Self:
        if not (self.counterparty_iban_hmac or self.has_name_pattern or self.has_purpose_pattern):
            raise ValueError("a rule matches on an IBAN hash, a name pattern or a purpose pattern")
        return self

    @classmethod
    def of(cls, rule: MatchingRuleCreate) -> Self:
        """The event payload for a rule: its matcher reduced to hash, sign and pattern flags."""
        m = rule.matcher
        return cls(
            counterparty_iban_hmac=m.counterparty_iban_hmac,
            amount_sign=m.amount_sign,
            has_name_pattern=m.counterparty_name_pattern is not None,
            has_purpose_pattern=m.purpose_pattern is not None,
            **rule.model_dump(exclude={"matcher"}),
        )


# Phase 3 (docs/phases/phase-3.md §6). Amounts and codes only: never a note (free text).


class PrivateCostRecorded(Schema):
    """A private_cost value as the event log keeps it (phase 4b D111): amounts and codes only.
    The label and the trip dates stay in the tax_input row; the payload drops them, whatever
    the caller passes. The category of a bill's part paid from another account (phase 2
    D135) is a code and is kept; older events have none."""

    cost_class: str
    category: AllocationCategory | None = None
    amount: NonNegativeMoney | None = None
    trips: int | None = None
    km_round_trip: int | None = None
    share: Fraction

    @classmethod
    def of(cls, value: PrivateCostValue) -> "PrivateCostRecorded":
        return cls(
            cost_class=value.cost_class,
            category=value.category,
            amount=value.amount,
            trips=value.trips,
            km_round_trip=value.km_round_trip,
            share=value.share,
        )


class TaxInputRecorded(Schema):
    """property.tax_input_recorded: one tax_input row as written (a correction or withdrawal
    is a new row, so a new event with supersedes_id; D58). A private_cost value is recorded as
    PrivateCostRecorded (no free text); a price_renovation value without its quoted clause
    (phase 3 D287: the Kaufvertrag's wording stays in the row)."""

    tax_input_id: UUID
    kind: TaxInputKind
    tax_year: TaxYear | None = None
    unit_id: UUID | None = None
    loan_id: UUID | None = None
    allocation_id: UUID | None = None
    document_id: UUID | None = None
    value: TaxInputValue | PrivateCostRecorded
    supersedes_id: UUID | None = None
    carried_from_id: UUID | None = None  # phase 4b D110
    withdrawn: bool = False

    @model_validator(mode="before")
    @classmethod
    def _value_by_kind(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("kind") == TaxInputKind.PRIVATE_COST:
            value = data.get("value")
            if isinstance(value, dict) and "label" in value:
                value = PrivateCostValue.model_validate(value)
            if isinstance(value, PrivateCostValue):
                value = PrivateCostRecorded.of(value)
            elif isinstance(value, dict):
                value = PrivateCostRecorded.model_validate(value)
            return data | {"value": value}
        parsed = value_by_kind(data)
        if isinstance(parsed, dict) and isinstance(parsed.get("value"), PriceRenovation):
            return parsed | {"value": parsed["value"].model_copy(update={"clause": None})}
        return parsed

    @model_validator(mode="after")
    def _value_matches_kind(self) -> Self:
        expected = (
            PrivateCostRecorded
            if self.kind is TaxInputKind.PRIVATE_COST
            else TAX_INPUT_VALUES[self.kind]
        )
        if type(self.value) is not expected:
            raise ValueError("value does not match the kind")
        return self


class AnlageVExported(Schema):
    """property.anlage_v_exported: what was handed over (D65, D68)."""

    tax_export_id: UUID
    tax_year: TaxYear
    kind: TaxExportKind
    rule_set_version: str
    form_year: TaxYear
    form_status: FormStatus
    file_sha256: Sha256Hex
    size_bytes: int = Field(gt=0)
    result: Money  # the cent result (Z85)
    document_count: int | None = Field(default=None, ge=0)  # archive: the originals inside


# Phase 4 (docs/phases/phase-4.md §6). Amounts, codes and ids only: never a note (free text)
# and never a scenario's name.


class IncomeInputRecorded(Schema):
    """owner.income_input_recorded (expected_gross_pay, deductions_override; entity = the
    owner) and workspace.income_input_recorded (bescheid_zve, marginal_rate_override; entity =
    the workspace): one income_input row as written (D83)."""

    income_input_id: UUID
    kind: IncomeInputKind
    tax_year: TaxYear
    owner_id: UUID | None = None
    document_id: UUID | None = None
    value: IncomeInputValue
    supersedes_id: UUID | None = None
    withdrawn: bool = False

    @model_validator(mode="before")
    @classmethod
    def _value_by_kind(cls, data: Any) -> Any:
        return income_value_by_kind(data)

    @model_validator(mode="after")
    def _value_matches_kind(self) -> Self:
        if type(self.value) is not INCOME_INPUT_VALUES[self.kind]:
            raise ValueError("value does not match the kind")
        return self


class ScenarioRecorded(Schema):
    """property.scenario_recorded: one projection_scenario row as written (D87). The name is
    the user's free text and stays in the row, not in the log."""

    scenario_id: UUID
    is_default: bool
    levers: Levers
    supersedes_id: UUID | None = None
    withdrawn: bool = False


# Phase 4b (docs/phases/phase-4b.md §6). Amounts, codes, months and ids only: never an
# employer, a workplace, an item label, a recipient, a note, or a child's date of birth.


class ReturnInputRecorded(Schema):
    """owner.return_input_recorded (the owner kinds; entity = the owner) and
    workspace.return_input_recorded (the household kinds; entity = the workspace): one
    return_input row as written (D97). amounts: the value's money fields by name (a payslip's
    pairs as "gross.month" / "gross.ytd"), see employment.return_input_amounts. months_in_year:
    a child's months in tax_year (D109), never the birth date."""

    return_input_id: UUID
    kind: ReturnInputKind
    tax_year: TaxYear
    document_id: UUID | None = None
    supersedes_id: UUID | None = None
    carried_from_id: UUID | None = None
    withdrawn: bool = False
    amounts: dict[str, Money] = Field(default_factory=dict)
    months_in_year: int | None = Field(default=None, ge=0, le=12)

    @model_validator(mode="after")
    def _child_months(self) -> Self:
        if (self.months_in_year is not None) != (self.kind is ReturnInputKind.CHILD):
            raise ValueError("months_in_year is set exactly for a child")
        return self


class QuestionnaireAnswered(Schema):
    """workspace.questionnaire_answered: one questionnaire_answer row as written (D110)."""

    questionnaire_answer_id: UUID
    question_key: str = Field(max_length=64)
    tax_year: TaxYear
    answer: QuestionnaireAnswerValue
    choice: str | None = Field(default=None, max_length=32)
    owner_id: UUID | None = None
    property_id: UUID | None = None
    supersedes_id: UUID | None = None
    carried_from_id: UUID | None = None
    withdrawn: bool = False


class AnlageNExported(Schema):
    """owner.anlage_n_exported: one owner's Anlage N sheet as handed over (D104)."""

    tax_export_id: UUID
    tax_year: TaxYear
    kind: TaxExportKind
    rule_set_version: str
    form_year: TaxYear
    form_status: FormStatus
    file_sha256: Sha256Hex
    size_bytes: int = Field(gt=0)
    result: Money  # the Anlage N result


# Phase 5 (docs/phases/phase-5.md §4.3, §5.4, §6.3, §8). Counts, codes, ids and dates only:
# never a PIN, a TAN, the login in clear, the FinTS URL, the bank's message text, an amount,
# a mail address, a subject or a tenant's name (D119, D121, D122). §8 names the bank events
# `bank.*`, but an event's type prefix must equal its entity type and the entity is the
# account, so they are `account.*` (step 0 finding); the `bank.*` strings stay error codes.


class BankConnectionRecorded(Schema):
    """account.connection_created and account.connection_updated (D119): the BLZ, the masked
    login and the switch; `changed` names the fields an update changed (never their values
    beyond these)."""

    connection_id: UUID
    account_id: UUID
    bank_code: BankCode
    login_masked: LoginMasked
    # Phase 6 D163: the slot's name, a label (never the PIN); absent before 0025 = primary.
    credential_slot: CredentialSlot = PRIMARY_SLOT
    auto_sync: bool
    fetch_statements: bool = False  # D154 (7); absent from events written before 0024
    changed: list[
        Literal[
            "auto_sync",
            "credential_slot",
            "fetch_statements",
            "fints_url",
            "login_name",
            "tan_mechanism",
        ]
    ] = Field(default_factory=list)


class BankStatementFetched(Schema):
    """account.statement_fetched (D154 (5)): one PDF statement the bank delivered and the app
    stored, by its number and year as the bank numbers them. Never the PDF, its size or the
    bank's Quittungscode."""

    sync_id: UUID
    document_id: UUID
    year: int = Field(ge=1000, le=9999)
    number: int = Field(ge=1, le=99999)


class BankStatementsRefused(Schema):
    """account.statements_refused (14 Nov 2026): the bank refused an HKEKP because this access
    may not fetch PDF statements at all (rules.bank_statements.NOT_PERMITTED_CODES, e.g. 9370
    „keine Auftragsberechtigung“), with the number and year asked. Written when the
    connection's latest statement answer was not already this refusal, so a daily run adds
    no duplicate. Never the bank's text, the login or an IBAN."""

    connection_id: UUID
    sync_id: UUID
    code: str = Field(pattern=r"^[0-9]{4}$")
    year: int = Field(ge=1000, le=9999)
    number: int = Field(ge=1, le=99999)


class BankStatementsAnswered(Schema):
    """account.statements_answered (14 Nov 2026): after an account.statements_refused, a run's
    HKEKP was answered without that refusal (a statement delivered, or a number not there
    yet): the refusal is resolved and the Bankabruf card's notice ends."""

    connection_id: UUID
    sync_id: UUID


class BankParametersRead(BankParameters):
    """account.bank_parameters_read (phase 6 D173 (7)): what the bank's parameters said in a
    run, recorded when they differ from the connection's last record. The bank's public
    parameters only: never a login, system id, IBAN, PIN or product id."""

    connection_id: UUID
    sync_id: UUID


class BankSyncStarted(Schema):
    sync_id: UUID
    connection_id: UUID
    trigger: SyncTrigger
    requested_from: date
    requested_to: date


class BankSyncApprovalNeeded(Schema):
    sync_id: UUID
    trigger: SyncTrigger


class BankSyncCompleted(Schema):
    """account.sync_completed (§4.3): done or nothing_new, with the counts (D127)."""

    sync_id: UUID
    status: Literal[SyncStatus.DONE, SyncStatus.NOTHING_NEW]
    import_id: UUID | None = None  # set exactly for done
    lines_total: int = Field(ge=0)
    lines_new: int = Field(ge=0)
    balance_source: BalanceSource | None = None
    balance_checked: bool
    reconciled: bool | None = None  # the import's reconciliation; None for nothing_new

    @model_validator(mode="after")
    def _import(self) -> Self:
        if (self.status is SyncStatus.DONE) != (self.import_id is not None):
            raise ValueError("import_id is set exactly for a run that imported")
        if self.status is SyncStatus.NOTHING_NEW and self.lines_new != 0:
            raise ValueError("nothing_new has no new line (D127)")
        return self


class BankSyncFailed(Schema):
    """account.sync_failed. `response_code` (step 1) is the four digits of a 9xxx answer for
    bank.refused, never the bank's text (§4.3); or 3938 (access temporarily locked), the one
    warning python-fints ends a run on, when the bank sent no 9xxx code (D151)."""

    sync_id: UUID
    error_code: str = Field(pattern=r"^(bank|statement)\.[a-z_]+$", max_length=64)
    response_code: str | None = Field(default=None, pattern=r"^(9[0-9]{3}|3938)$")


class DocumentReceivedByEmail(Schema):
    """document.received_by_email (§8): which inbound_mail row brought it, and whether it was
    imported as a statement."""

    inbound_mail_id: UUID
    imported: bool


# The poll-level outcomes of email-in that a person must fix (D121, §5.5): the app password
# refused, the label missing, the server not reached for several polls. Codes only (D5).
InboxPollCode = Literal["email.auth_rejected", "email.label_missing", "email.unreachable"]


class InboxPollFailed(Schema):
    """workspace.inbox_poll_failed: written when the poll's outcome changes to this code,
    never once per poll."""

    code: InboxPollCode


class InboxPollRecovered(Schema):
    """workspace.inbox_poll_recovered: the first completed poll after a failure."""

    previous_code: InboxPollCode


class ReminderAcknowledged(Schema):
    """workspace.reminder_acknowledged (§6.3)."""

    reminder_key: ReminderKind
    scope_type: ReminderScope
    scope_id: UUID | None = None
    due_on: date | None = None
    action: ReminderAckAction
    snoozed_until: date | None = None


class NotificationSent(Schema):
    """workspace.notification_sent (§8): how many members a digest line reached, never who."""

    reminder_id: ReminderId
    lead_days: int
    channel: NotificationChannel
    recipient_count: int = Field(ge=1)


# --- Phase 6 payloads (docs/phases/phase-6.md §11) -----------------------------------
#
# §11 names some events by a table (`movement_import.*`, `holding_statement.*`) or by a thing
# that is not an entity (`price.*`, `valuation.*`). An event's type prefix is its entity type
# (the event_entity_type_check of migration 0005), so, as phase 5 did with `bank.*`, they are
# carried on the entity they belong to: the import's and the holdings' events on the account
# (`account.movements_imported`, `account.holdings_reconciled`, ...), a failing price source
# on the asset (`asset.price_source_failed`), and the daily price run and the month-end
# snapshot on the workspace (`workspace.prices_fetched`,
# `workspace.valuation_snapshot_written`). The second owner's consent of D168 is
# `workspace.ai_consent_recorded`. No payload carries an amount of a private line, an
# ownership reason (the household's own words) or a balance.


class AccountKindSet(Schema):
    """account.kind_set (D156): kind, purpose or provider changed."""

    kind: AccountKind
    purpose: AccountPurpose
    provider: str | None = None


class AccountShare(Schema):
    owner_id: UUID
    share_numerator: int = Field(gt=0)
    share_denominator: int = Field(gt=0)


class AccountOwnershipSet(Schema):
    """account.ownership_set (D157): the full new set; the reason stays in the rows."""

    effective_from: date
    shares: list[AccountShare] = Field(min_length=1)
    superseded: list[UUID] = Field(default_factory=list)  # the account_ownership rows replaced


class WalletAddressAdded(Schema):
    """wallet.address_added (phase 7 D179 (2), step 1), on the wallet account: the masked form,
    never the address or its HMAC."""

    address_id: UUID
    chain: Chain
    address_masked: str
    label: str | None = None
    kind: AddressKind


class WalletAddressUpdated(Schema):
    """wallet.address_updated: its label or active changed (retired or reactivated)."""

    address_id: UUID
    chain: Chain
    address_masked: str
    changes: dict[str, FieldChange] = Field(min_length=1)


class WalletAddressRevealed(Schema):
    """wallet.address_revealed: „kopieren“ read the full address (D179, §4); the audit of the
    one endpoint that returns it."""

    address_id: UUID
    chain: Chain
    address_masked: str


class MovementImportRecorded(Schema):
    """account.movements_imported (D166): the statement.imported of an exchange export."""

    import_id: UUID
    document_id: UUID
    format: MovementImportFormat
    rows_total: int = Field(ge=0)
    rows_new: int = Field(ge=0)
    rows_skipped: int = Field(ge=0)
    # D178 amended (4), 16 Nov 2026: a Binance export's time zone as minutes east of UTC, read
    # from its file name, and whether it was assumed (no name named one, so the times were read
    # as UTC and the exchange page asks for the export again). None on BISON's exports and on
    # every Binance import before the amendment (its zone unknown). Never the name itself.
    utc_offset_minutes: int | None = None
    time_zone_assumed: bool | None = None


class WithdrawalHistoryChecked(Schema):
    """account.withdrawal_history_checked (D178 (4)): Binance's withdrawal history checked
    against the account's open withdrawals; counts only, nothing read from the file."""

    document_id: UUID
    withdrawals_completed: int = Field(ge=0)
    withdrawals_open: int = Field(ge=0)
    utc_offset_minutes: int | None = None  # D178 amended (4), as MovementImportRecorded's
    time_zone_assumed: bool | None = None


class MovementTimesCorrected(Schema):
    """account.movement_times_corrected (D178 amended (4), 16 Nov 2026): a Binance import's
    times, read as UTC before its time zone was known, moved to UTC by the zone a file name
    gave. `document_id` the file whose name gave the zone (the import's own, or a later export
    of the same rows); `movements_corrected` the rows superseded with the corrected time (each
    has its own movement.superseded). Ids and counts only, never a name, an amount or an
    address."""

    import_id: UUID
    document_id: UUID
    utc_offset_minutes: int
    movements_corrected: int = Field(ge=0)
    links_moved: int = Field(ge=0)


class MovementImportChecked(Schema):
    """account.movements_reconciled and account.movements_unreconciled (D166)."""

    import_id: UUID
    assets_checked: int = Field(ge=0)
    assets_mismatched: int = Field(ge=0)


class BalanceCorrected(Schema):
    """account.balance_corrected (D178 amended, 0030): a person booked one coin's difference
    of an import's typed balance as a correction. Ids only: the quantity is the movement's,
    and the reason the person wrote stays on the movement."""

    import_id: UUID
    movement_id: UUID
    asset_id: UUID


class HoldingsChecked(Schema):
    """account.holdings_confirmed, account.holdings_reconciled, account.holdings_mismatch
    (D165 (3)): ids and counts; the units stay in holding_statement."""

    holding_statement_ids: list[UUID] = Field(min_length=1)
    as_of: date
    source: HoldingSource
    document_id: UUID | None = None
    assets_mismatched: int = Field(default=0, ge=0)


class HoldingCorrected(Schema):
    """account.holding_corrected (step 4, 0027): a report read again with other figures; the
    new position supersedes the old one of the same asset and date. Ids only."""

    holding_statement_id: UUID
    superseded_by: UUID
    asset_id: UUID
    as_of: date
    document_id: UUID | None = None


class HoldingsExported(Schema):
    """account.holdings_exported (phase 7 D190, step 6): a year-end holdings statement written
    as a `holdings_export` row. Ids and hashes only; never an address."""

    holdings_export_id: UUID
    as_of: date
    pdf_sha256: str
    csv_sha256: str


class MovementRecorded(Schema):
    """movement.proposed and movement.confirmed (D165, D166)."""

    account_id: UUID
    asset_id: UUID
    kind: MovementKind
    source: MovementSource
    document_id: UUID | None = None


class WalletSyncRecorded(Schema):
    """wallet.sync_completed and wallet.sync_failed (phase 7 D182 (1)): one run of one
    address, by ids and counts only. No address, cursor, transaction hash or URL: the host
    name is the provider's, never the household's (D181)."""

    sync_id: UUID
    address_id: UUID
    status: Literal["succeeded", "failed", "throttled", "refused"]
    source_host: str
    txs_seen: int = Field(ge=0)
    movements_new: int = Field(ge=0)
    reconciled: bool | None = None  # None: not checked (failed, or the history not read yet)
    deferred: bool = False  # the run's budget ended before the history did (wallet.sync_deferred)
    # Balances read, and every asset that differs is named by an open question of the run's
    # scope (a Bitcoin change card's native coin, a question's legs), so the difference is
    # „wartet auf Antwort“, not a mismatch.
    waiting: bool = False
    error_code: str | None = None
    document_id: UUID | None = None  # the run's stored original (D182 (3))


class WalletPayeeAnswered(Schema):
    """wallet.payee_answered (phase 7 D185 (2), step 4), on the wallet account: a person
    answered „Nein, Empfänger“ on a Bitcoin change card, so this address is a payee of the
    account and never asked about again there, in a later spend or a replay. The address is
    kept as its masked form and its keyed HMAC (as rules/chain/address.address_hmac gives it,
    the form a learned rule keeps a counterparty IBAN in, `RuleRecorded`), never in clear: it
    is no own address, so it has no wallet_address row. `group_id` the card answered."""

    group_id: UUID
    chain: Chain
    address_masked: str
    address_hmac: HmacHex = Field(pattern=HMAC_PATTERN)


class WalletDepositLookedUp(Schema):
    """wallet.deposit_looked_up (phase 7 D181 (c) amended 16 Nov 2026), on the wallet
    account: the sync of a balance-only address (BNB Smart Chain) asked its node for an
    exchange withdrawal by its hash and got a lasting answer, so it does not ask again every
    run. `absent` (the transaction is final and credited this address nothing) is never asked
    again on this address; `unknown` (the node does not know the hash) is not asked again of
    the same node (`source_host`), only after the withdrawal is a day old. A found deposit is
    its movement; pending and unasked lookups are not recorded. Ids only: never the hash."""

    sync_id: UUID
    address_id: UUID
    movement_id: UUID  # the exchange's withdrawal
    outcome: Literal["absent", "unknown"]
    source_host: str = Field(min_length=1, max_length=253)


class MovementGroupRecorded(Schema):
    """movement_group.proposed and movement_group.confirmed (phase 7 D183, D186 (1)): the
    group's kind and how it was routed; its transaction hash stays in the row only."""

    account_id: UUID
    chain: str
    kind: str
    reason: str  # the routing reason (rules.review)
    sync_id: UUID | None = None


class MovementSuperseded(Schema):
    """movement.superseded: the row that replaces it (D23 pattern); `document_id` the file
    that corrected it, when one did (Binance's withdrawal history, D178 (4))."""

    superseded_by: UUID
    document_id: UUID | None = None


class MovementAnswerUndone(Schema):
    """movement.answer_undone (phase 10 §7.43 (a), D601, D602), on the new proposed row: a
    person took back the answer to an exchange movement („Antwort zurücknehmen“). The answered
    row (`undone_movement_id`, of kind `answered_kind`) is superseded by a proposed row of
    `proposed_kind`, the kind the movement was last proposed as; `by_app` when the answer taken
    back was a booking by code (an entry under a cent, §7.42 (c)). The marker that code never
    books the movement again (services.tiny_entries)."""

    undone_movement_id: UUID
    answered_kind: MovementKind
    proposed_kind: MovementKind
    by_app: bool = False


class ExchangeTradeGrouped(Schema):
    """movement_group.trade_recorded: one exchange trade's legs tied as one group (phase 6
    D178 amended (3), migration 0043), by id only: the movements it holds, the export they
    came from. Its own type, not movement_group.confirmed, which phase 7 step 2 gives a chain
    transaction's routing (a chain and a reason an exchange trade has not)."""

    account_id: UUID
    kind: GroupKind
    movement_ids: list[UUID] = Field(min_length=1)
    document_id: UUID | None = None


class ExchangeDepositAddressLearned(Schema):
    """account.deposit_address_learned (phase 7 D261 (2)), on the exchange account: a person
    linked a wallet's plain send to this exchange's deposit with „Adresse als
    Einzahlungsadresse von <Börse> merken“ ticked, so the address the send paid is the
    exchange's deposit address on its chain. Ids and the masked address only, never the
    address or its HMAC (D179); the HMAC sits on the row."""

    learned_id: UUID
    chain: Chain
    address_masked: str
    learned_from: UUID  # the wallet's send


class ExchangeDepositAddressForgotten(Schema):
    """account.deposit_address_forgotten (D261 (2)): „Vergessen“ ended the learned row; the
    links already written stay. unlinked_link_id: the row ended because a person released the
    link code wrote from it („Verknüpfung lösen“, D261 review fixes 16 Nov 2026)."""

    learned_id: UUID
    chain: Chain
    address_masked: str
    unlinked_link_id: UUID | None = None


class ExchangeWithdrawalPairLearned(Schema):
    """account.withdrawal_pair_learned (D261 (3)), on the exchange account: a person linked an
    exchange withdrawal to a receipt on the own wallet address `address_id` with „Abhebungen
    von <Börse> an diese Adresse künftig automatisch verknüpfen“ ticked."""

    learned_id: UUID
    address_id: UUID
    learned_from: UUID  # the exchange's withdrawal


class ExchangeWithdrawalPairForgotten(Schema):
    """account.withdrawal_pair_forgotten (D261 (3)): „Vergessen“ ended the pair, or (with
    unlinked_link_id) „Verknüpfung lösen“ on a link code wrote from it."""

    learned_id: UUID
    address_id: UUID
    unlinked_link_id: UUID | None = None


class TransferLinked(Schema):
    """transfer.linked (D162): the two legs, by id only. deposit_iban (D162 amended 15 Nov
    2026, review): on the first link by hand of a deposit an exchange credited short, or (D162
    amended (8)) of an exact deposit whose bank line a person confirmed as a transfer out,
    whether the bank line's counterparty IBAN became the exchange's deposit IBAN or why not;
    None on every other link (an IBAN learned when a person confirms a line the matcher had
    linked, with the panel's box ticked, is recorded by its account.updated only)."""

    kind: TransferLinkKind
    matched_by: TransferMatchedBy
    out_transaction_id: UUID | None = None
    out_movement_id: UUID | None = None
    in_transaction_id: UUID | None = None
    in_movement_id: UUID | None = None
    deposit_iban: DepositIbanOutcome | None = None
    # Phase 7 step 5, review of PR #396: the coin movements and chain groups a matcher's link
    # confirmed (proposed until it), by id only, so services.chain.transfers.relink returns
    # them to proposed once the link is no longer current. Empty on every other link.
    confirmed_movements: list[UUID] = Field(default_factory=list)
    confirmed_groups: list[UUID] = Field(default_factory=list)
    # Phase 7 D261 (16 Nov 2026): why a matcher's coin link was written: `hash` (both legs
    # under one transaction hash), `deposit_address` (a send to an exchange's learned deposit
    # address), `withdrawal_pair` (an exchange's withdrawal to an own address it was linked to
    # before), `confirmed` (both legs confirmed already). None on a person's link and on
    # every EUR link.
    # D181 (c) amended 16 Nov 2026: `own_wallet` on a person's link of an exchange's
    # withdrawal to a deposit the app wrote on a balance-only address. D180/D181 amended (e):
    # `balance_rise` on code's link of such a withdrawal to the address whose balance rose by it;
    # D180/D181 amended (f): `first_reading` when the address's earliest stored reading already
    # held exactly its units.
    reason: (
        Literal[
            "hash",
            "deposit_address",
            "withdrawal_pair",
            "confirmed",
            "own_wallet",
            "balance_rise",
            "first_reading",
        ]
        | None
    ) = None


class TransferUnlinked(Schema):
    """transfer.unlinked (D162): a person undid a link; a replacing link when there is one."""

    superseded_by: UUID | None = None


class AssetRecorded(Schema):
    """asset.created (D167)."""

    kind: AssetKind
    symbol: str | None = None
    isin: str | None = None
    name: str


class PriceSourceChosen(Schema):
    """asset.price_source_chosen (phase 10 §7.28 (a), D383): the fund's daily price source the
    household chose: an issuer adapter's key, `ls_tc` (Lang & Schwarz), or None for the
    automatic lookup (phase 6 D174, D264). The asset's latest such event is its choice."""

    source: str | None = None


class PriceRecorded(Schema):
    """asset.price_recorded: a price typed by a person or read from a document (D167)."""

    price_id: UUID
    on: date
    source: PriceSourceKind
    document_id: UUID | None = None


class PriceSourceFailed(Schema):
    """asset.price_source_failed (D174): one per asset when the card is raised."""

    source: PriceSourceKind
    failed_days: int = Field(ge=1)
    last_price_on: date | None = None


class SellReadyMarked(Schema):
    """asset.sell_ready / asset.sell_unready (phase 10 §7.26 (b), D372): the coin (the event's
    entity, its `coin_id`) entered or left „bereit“ in the Verkaufsplan on the Berlin day `on`,
    as the recording after the day's prices saw it. Never a price, an amount or a lot."""

    on: date


class FundSourceNote(Schema):
    """A fund whose issuer file failed in a daily run, or whose NAV currency no ECB rate
    converts (D174 amended 16 Nov 2026, follow-ups B and C; a fund read fine with no new NAV
    day is not named): the issuer and reference asked, so the card names the source
    of a fund whose reference came from the issuer's catalogue and has no stored row yet; and
    `currency` when the file was read but the ECB publishes no rate for the NAV's currency.
    Never a price or an amount."""

    asset_id: UUID
    issuer: str = Field(min_length=1, max_length=40)
    fund_ref: str | None = Field(default=None, min_length=1, max_length=200)
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")


class SoldStretchNote(Schema):
    """An asset no account holds today, asked in a daily run for one held stretch, its first
    and last held day (D174 amended 20 Nov 2026, „When a sold asset is done“). `settled`: the
    run read its sources successfully, stored nothing new for those days, cut nothing for
    the row limit and skipped nothing for a missing rate; such a run ends the asking for
    the stretch, and a stretch is asked at most fetch.MAX_SOLD_RUNS runs. Never a price or
    an amount."""

    asset_id: UUID
    first_on: date
    last_on: date
    settled: bool = False

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.last_on < self.first_on:
            raise ValueError("last_on before first_on")
        return self


class PricesFetched(Schema):
    """workspace.prices_fetched: one per daily run (§11). Step 5b adds the failed assets' ids
    (never a price or an amount): D174's card counts an asset's failed days from these
    events, on read, so no table holds a fetch's state. `fund_sources` (16 Nov 2026) names,
    per fund whose issuer file failed or whose NAV currency could not be converted, the
    issuer source asked (FundSourceNote); a fund read fine with no new NAV day is not named.
    `nav_disagreed` (D174 amended 19 Nov 2026 (g)) names the funds whose first read differed
    from the depot report by more than 2 % and stored nothing; they are not failed fetches.
    `nav_unresolved` (D174 amended after the review (h)) names the funds whose issuer
    reference could not be decided (BNP answering in none or several currencies, or a
    stored currency that stopped answering while another answers); nothing was stored
    for them, and they are not failed fetches either. `exchange_disagreed` (D264 (5)) names
    the funds whose first Lang & Schwarz read differed from the depot report by more than 2 %
    and stored nothing; not failed fetches. `sold_stretches` (D174 amended 20 Nov 2026) names
    each asset no account holds today that the run asked, with its held stretch and whether
    the run settled it; the plan reads them to stop asking (SoldStretchNote), and a source's
    failure streak for the cards counts only the runs after the asset's latest sold one."""

    sources: list[PriceSourceKind] = Field(min_length=1)
    assets: int = Field(ge=0)
    rows_new: int = Field(ge=0)
    assets_failed: int = Field(ge=0)
    failed_asset_ids: list[UUID] = Field(default_factory=list)
    fund_sources: list[FundSourceNote] = Field(default_factory=list)
    nav_disagreed: list[UUID] = Field(default_factory=list)
    nav_unresolved: list[UUID] = Field(default_factory=list)
    exchange_disagreed: list[UUID] = Field(default_factory=list)
    sold_stretches: list[SoldStretchNote] = Field(default_factory=list)


class CryptoRefreshed(Schema):
    """workspace.crypto_refreshed (phase 10 D291): one finished press of „Jetzt
    aktualisieren“, counts only (never an address, a pair, a price or an amount), so GET
    /crypto/refresh can say what the run did not read. `job_id`: the refresh_crypto job.
    `coins`: held coins with a price source (a Kraken pair or a CoinGecko id); `stored`:
    those that got a current price, `unpriced`: those that kept their daily close.
    `addresses`: wallet addresses read again; `wallets_failed`: those whose run did not
    succeed; `wallets_aborted`: the wallet step stopped as a whole (no count known). Not
    the daily fetch's workspace.prices_fetched: a press never counts in a source's failure
    streak (D174)."""

    job_id: int | None = None
    coins: int = Field(ge=0)
    stored: int = Field(ge=0)
    unpriced: int = Field(ge=0)
    addresses: int = Field(ge=0)
    wallets_failed: int = Field(ge=0)
    wallets_aborted: bool = False


class ValuationSnapshotWritten(Schema):
    """workspace.valuation_snapshot_written (D167): one month-end run."""

    net_worth_run_id: UUID
    as_of: date
    rows: int = Field(ge=1)


class HealthSnapshotStored(Schema):
    """health.snapshot_stored (phase 9 D242, §11.6): one closed month's key figures stored,
    beside the net worth run they read. No amount and no label."""

    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    net_worth_run_id: UUID


class HouseholdScenarioRecorded(Schema):
    """household_scenario.created and household_scenario.withdrawn (phase 9 D248, §11.6): one
    new household_scenario row (entity_id = the new row). Ids and flags only: the levers hold
    amounts and the name is free text, so neither is in the event; both are on the row."""

    is_default: bool
    supersedes_id: UUID | None = None


class PayeeNamedEvent(Schema):
    """household.payee_named (phase 10 §7.55 3, D660; entity_id = payee_name.id): a member named
    a payee group or confirmed the AI's name (`person`), or the AI suggested one (`ai`). Never
    the name nor the payee's key: they are the payee's words, kept on the row only."""

    source: NameSource


class BudgetKeepRecordedEvent(Schema):
    """household.budget_keep_recorded (phase 10 §7.18 (c), D331; entity_id = budget_keep.id):
    „Behalten“ or „Nicht mehr behalten“ on a category (its code) or a fixed payment (its
    interval only). Never the series' payee key: it is the payee's words, kept on the row
    only."""

    category: AllocationCategory | None = None
    interval: RecurringInterval | None = None
    answer: BudgetKeepAnswer

    @model_validator(mode="after")
    def _target(self) -> Self:
        if (self.category is None) == (self.interval is None):
            raise ValueError("a keep targets a category or a fixed payment, not both")
        return self


class SpendingMarkRecordedEvent(Schema):
    """household.mark_recorded (phase 10 §7.9 (f), D295 (2); entity_id = spending_mark.id): a
    person's answer on one payment (its allocation) or on a recurring series (its interval
    only). Never the series' payee key, a payee's name, a purpose or an amount: the key is
    the payee's words, kept on the row only."""

    allocation_id: UUID | None = None
    interval: RecurringInterval | None = None
    answer: SpendingMarkAnswer

    @model_validator(mode="after")
    def _target(self) -> Self:
        if self.answer in (
            SpendingMarkAnswer.PAYEE_REGULAR,
            SpendingMarkAnswer.PAYEE_AUTO,
            SpendingMarkAnswer.PAYEE_SUBSCRIPTION,  # §7.35 (a): its amount stays on the row
        ):
            # Phase 10 §7.18 (g): a payee's answer names neither (its key is the payee's words)
            if self.allocation_id is not None or self.interval is not None:
                raise ValueError("a payee's answer carries no payment and no interval")
            return self
        if (self.allocation_id is None) == (self.interval is None):
            raise ValueError("a mark targets a payment or a series, not both")
        return self


class SpendingJudgedEvent(Schema):
    """household.spending_judged (phase 10 §7.18 (e) 4, D333; entity_id =
    spending_judgement.id): the AI's kind of one household payment, with its confidence.
    Never the reason (it may name what was bought), a payee or an amount."""

    allocation_id: UUID
    kind: SpendingJudgementKind
    confidence: Confidence


class AdviceModeChanged(Schema):
    """workspace.advice_mode_changed (phase 9 D251, §11.6): what the plan and its explanation
    may name, from one mode to the other."""

    from_mode: AdviceMode
    to_mode: AdviceMode


class AiProviderChanged(Schema):
    """workspace.ai_provider_changed (phase 10 §7.59 1, D666; migration 0075): the provider
    the workspace's AI calls go to, from one to the other."""

    from_provider: AiProvider
    to_provider: AiProvider


class DeductionRecorded(Schema):
    """deduction.found, .confirmed, .linked, .dismissed, .reopened (phase 11 §9; migration
    0076; entity_id = the deduction_candidate row): ids and codes only, never a line's text,
    a payee or an amount of a line. `candidate_key` is the candidate's stable key, `subject`
    which column names its subject."""

    candidate_key: UUID
    tax_year: int
    deduction_key: str = Field(min_length=1, max_length=40)
    subject: Literal["transaction", "document", "group"]
    found_by: Literal["rule", "model"]
    status: Literal["open", "confirmed", "linked", "dismissed"]
    supersedes_id: UUID | None = None
    dismiss_reason: (
        Literal["private", "reimbursed", "already_claimed", "not_ours", "other"] | None
    ) = None
    return_input_id: UUID | None = None
    tax_input_id: UUID | None = None


class PlanExplanationStored(Schema):
    """plan.explanation_stored (phase 9 D257, §11.6; entity_id = plan_explanation.id): one
    explanation stored. Status, reason, mode and the violation codes of the rejected attempts
    only: no amount, no label and no text."""

    status: ExplanationStatus
    reason: ExplanationReason | None = None
    mode: AdviceMode
    violation_codes: list[ViolationCode] = Field(default_factory=list)


class AiConsentRecorded(Schema):
    """workspace.ai_consent_recorded (D168): the second owner's own click, by the member it
    concerns; the first consent is the settings_changed event's consented_by."""

    setting: WorkspaceSetting
    consented_by: UUID


class BankPinChanged(Schema):
    """workspace.bank_pin_set and workspace.bank_pin_deleted (phase 6 D196): a credential
    slot's PIN typed into the app (stored encrypted) or deleted, by the actor of the event.
    The slot's name only: never the PIN, its ciphertext, its length or the login."""

    credential_slot: CredentialSlot


class AppSecretChanged(Schema):
    """workspace.app_secret_set and workspace.app_secret_deleted (phase 6 D260): a provider
    key or URL typed into the app (stored encrypted) or deleted, by the actor of the event.
    The name only: never the value, its ciphertext or its length."""

    name: AppSecretName


# --- Catalog -----------------------------------------------------------------

EffectiveDate = Literal["required", "optional", "forbidden"]


@dataclass(frozen=True)
class EventSpec:
    payload: type[Schema]
    effective_date: EffectiveDate
    meaning: str


class EventType(StrEnum):
    OWNER_CREATED = "owner.created"
    OWNER_UPDATED = "owner.updated"
    OWNER_INCOME_INPUT_RECORDED = "owner.income_input_recorded"  # phase 4
    OWNER_RETURN_INPUT_RECORDED = "owner.return_input_recorded"  # phase 4b
    OWNER_ANLAGE_N_EXPORTED = "owner.anlage_n_exported"  # phase 4b

    PROPERTY_CREATED = "property.created"
    PROPERTY_UPDATED = "property.updated"
    PROPERTY_PURCHASE_NOTARIZED = "property.purchase_notarized"
    PROPERTY_POSSESSION_TRANSFERRED = "property.possession_transferred"
    PROPERTY_OWNERSHIP_SET = "property.ownership_set"
    PROPERTY_ACQUISITION_COST_RECORDED = "property.acquisition_cost_recorded"
    PROPERTY_ACQUISITION_COST_UPDATED = "property.acquisition_cost_updated"
    PROPERTY_ACQUISITION_COST_REMOVED = "property.acquisition_cost_removed"
    PROPERTY_PRICE_SPLIT_RECORDED = "property.price_split_recorded"
    PROPERTY_PRICE_SPLIT_SELECTED = "property.price_split_selected"
    # Phase 3
    PROPERTY_TAX_INPUT_RECORDED = "property.tax_input_recorded"
    PROPERTY_ANLAGE_V_EXPORTED = "property.anlage_v_exported"
    # Phase 4
    PROPERTY_SCENARIO_RECORDED = "property.scenario_recorded"

    UNIT_CREATED = "unit.created"
    UNIT_UPDATED = "unit.updated"

    TENANT_CREATED = "tenant.created"
    TENANT_UPDATED = "tenant.updated"
    TENANT_ERASED = "tenant.erased"

    TENANCY_CREATED = "tenancy.created"
    TENANCY_UPDATED = "tenancy.updated"
    TENANCY_PARTIES_SET = "tenancy.parties_set"
    TENANCY_STARTED = "tenancy.started"
    TENANCY_RENT_SCHEDULED = "tenancy.rent_scheduled"
    TENANCY_DEPOSIT_RECEIVED = "tenancy.deposit_received"
    TENANCY_NOTICE_GIVEN = "tenancy.notice_given"
    TENANCY_ENDED = "tenancy.ended"

    LOAN_CREATED = "loan.created"
    LOAN_UPDATED = "loan.updated"
    LOAN_DISBURSED = "loan.disbursed"

    DOCUMENT_UPLOADED = "document.uploaded"
    DOCUMENT_TYPED = "document.typed"
    DOCUMENT_LINKED = "document.linked"
    DOCUMENT_UNLINKED = "document.unlinked"
    DOCUMENT_DELETED = "document.deleted"  # D193
    # Phase 2
    DOCUMENT_CLASSIFIED = "document.classified"
    DOCUMENT_EXTRACTED = "document.extracted"
    DOCUMENT_READ_FAILED = "document.read_failed"
    DOCUMENT_RECEIVED_BY_EMAIL = "document.received_by_email"  # phase 5

    WORKSPACE_SETTINGS_CHANGED = "workspace.settings_changed"
    WORKSPACE_INCOME_INPUT_RECORDED = "workspace.income_input_recorded"  # phase 4
    WORKSPACE_RETURN_INPUT_RECORDED = "workspace.return_input_recorded"  # phase 4b
    WORKSPACE_QUESTIONNAIRE_ANSWERED = "workspace.questionnaire_answered"  # phase 4b
    # Phase 5. §8's `workspace.reminder_emails_changed` is not added: the switch is a member of
    # WorkspaceSetting and changes through workspace.settings_changed like the other two.
    WORKSPACE_REMINDER_ACKNOWLEDGED = "workspace.reminder_acknowledged"
    WORKSPACE_NOTIFICATION_SENT = "workspace.notification_sent"
    WORKSPACE_INBOX_POLL_FAILED = "workspace.inbox_poll_failed"
    WORKSPACE_INBOX_POLL_RECOVERED = "workspace.inbox_poll_recovered"
    # Phase 6 (see the payloads' comment for the names)
    WORKSPACE_AI_CONSENT_RECORDED = "workspace.ai_consent_recorded"
    WORKSPACE_PRICES_FETCHED = "workspace.prices_fetched"
    WORKSPACE_VALUATION_SNAPSHOT_WRITTEN = "workspace.valuation_snapshot_written"
    WORKSPACE_CRYPTO_REFRESHED = "workspace.crypto_refreshed"  # phase 10 D291
    WORKSPACE_BANK_PIN_SET = "workspace.bank_pin_set"  # D196
    WORKSPACE_BANK_PIN_DELETED = "workspace.bank_pin_deleted"  # D196
    WORKSPACE_APP_SECRET_SET = "workspace.app_secret_set"  # D260
    WORKSPACE_APP_SECRET_DELETED = "workspace.app_secret_deleted"  # D260
    WORKSPACE_ADVICE_MODE_CHANGED = "workspace.advice_mode_changed"  # phase 9 D251
    WORKSPACE_AI_PROVIDER_CHANGED = "workspace.ai_provider_changed"  # phase 10 D666

    PROPOSAL_CREATED = "proposal.created"
    PROPOSAL_SUPERSEDED = "proposal.superseded"
    PROPOSAL_REJECTED = "proposal.rejected"
    PROPOSAL_APPLIED = "proposal.applied"

    USER_SIGNED_IN = "user.signed_in"
    USER_SIGNED_OUT = "user.signed_out"
    USER_SESSIONS_REVOKED = "user.sessions_revoked"
    USER_PASSKEY_ENROLLED = "user.passkey_enrolled"
    USER_PASSKEY_RENAMED = "user.passkey_renamed"
    USER_PASSKEY_REMOVED = "user.passkey_removed"
    USER_INVITED = "user.invited"
    USER_ENROLLED = "user.enrolled"

    ACCOUNT_CREATED = "account.created"
    ACCOUNT_UPDATED = "account.updated"
    ACCOUNT_IBAN_LEARNED = "account.iban_learned"  # phase 10 §7.42 (D590)
    ACCOUNT_IBAN_FORGOTTEN = "account.iban_forgotten"  # phase 10 §7.42 (D593)
    ACCOUNT_IBAN_ADDED = "account.iban_added"  # phase 10 §7.47 2 (D635)
    ACCOUNT_IBAN_REMOVED = "account.iban_removed"  # phase 10 §7.47 2 (D635)
    # Phase 5 (§8 names them bank.*; see the payloads' comment)
    ACCOUNT_CONNECTION_CREATED = "account.connection_created"
    ACCOUNT_CONNECTION_UPDATED = "account.connection_updated"
    ACCOUNT_SYNC_STARTED = "account.sync_started"
    ACCOUNT_SYNC_APPROVAL_NEEDED = "account.sync_approval_needed"
    ACCOUNT_SYNC_COMPLETED = "account.sync_completed"
    ACCOUNT_SYNC_FAILED = "account.sync_failed"
    ACCOUNT_STATEMENT_FETCHED = "account.statement_fetched"  # D154, step 2b
    ACCOUNT_STATEMENTS_REFUSED = "account.statements_refused"  # 14 Nov 2026 (9370)
    ACCOUNT_STATEMENTS_ANSWERED = "account.statements_answered"  # 14 Nov 2026
    ACCOUNT_BANK_PARAMETERS_READ = "account.bank_parameters_read"  # phase 6 D173 (7), step 3
    # Phase 6
    ACCOUNT_KIND_SET = "account.kind_set"
    ACCOUNT_OWNERSHIP_SET = "account.ownership_set"
    ACCOUNT_MOVEMENTS_IMPORTED = "account.movements_imported"
    ACCOUNT_MOVEMENTS_RECONCILED = "account.movements_reconciled"
    ACCOUNT_MOVEMENTS_UNRECONCILED = "account.movements_unreconciled"
    ACCOUNT_WITHDRAWAL_HISTORY_CHECKED = "account.withdrawal_history_checked"  # step 5a
    ACCOUNT_BALANCE_CORRECTED = "account.balance_corrected"  # D178 amended (0030)
    ACCOUNT_MOVEMENT_TIMES_CORRECTED = "account.movement_times_corrected"  # D178 amended (4)
    ACCOUNT_HOLDINGS_CONFIRMED = "account.holdings_confirmed"
    ACCOUNT_HOLDINGS_RECONCILED = "account.holdings_reconciled"
    ACCOUNT_HOLDINGS_MISMATCH = "account.holdings_mismatch"
    ACCOUNT_HOLDING_CORRECTED = "account.holding_corrected"  # step 4, 0027
    ACCOUNT_HOLDINGS_EXPORTED = "account.holdings_exported"  # phase 7 D190, step 6
    ACCOUNT_DEPOSIT_ADDRESS_LEARNED = "account.deposit_address_learned"  # phase 7 D261
    ACCOUNT_DEPOSIT_ADDRESS_FORGOTTEN = "account.deposit_address_forgotten"  # phase 7 D261
    ACCOUNT_WITHDRAWAL_PAIR_LEARNED = "account.withdrawal_pair_learned"  # phase 7 D261
    ACCOUNT_WITHDRAWAL_PAIR_FORGOTTEN = "account.withdrawal_pair_forgotten"  # phase 7 D261

    # Phase 7 (entity_type wallet, entity_id = the wallet account)
    WALLET_ADDRESS_ADDED = "wallet.address_added"
    WALLET_ADDRESS_UPDATED = "wallet.address_updated"
    WALLET_ADDRESS_REVEALED = "wallet.address_revealed"

    ASSET_CREATED = "asset.created"  # phase 6
    ASSET_UPDATED = "asset.updated"
    ASSET_PRICE_RECORDED = "asset.price_recorded"
    ASSET_PRICE_SOURCE_CHOSEN = "asset.price_source_chosen"  # phase 10 §7.28 (a), D383
    ASSET_PRICE_SOURCE_FAILED = "asset.price_source_failed"
    ASSET_SELL_READY = "asset.sell_ready"  # phase 10 D372
    ASSET_SELL_UNREADY = "asset.sell_unready"

    MOVEMENT_PROPOSED = "movement.proposed"  # phase 6
    MOVEMENT_CONFIRMED = "movement.confirmed"
    MOVEMENT_SUPERSEDED = "movement.superseded"
    MOVEMENT_ANSWER_UNDONE = "movement.answer_undone"  # phase 10 §7.43 (a), D601

    WALLET_SYNC_COMPLETED = "wallet.sync_completed"  # phase 7 step 2 (core)
    WALLET_SYNC_FAILED = "wallet.sync_failed"
    WALLET_PAYEE_ANSWERED = "wallet.payee_answered"  # phase 7 step 4 (Bitcoin change card)
    WALLET_DEPOSIT_LOOKED_UP = "wallet.deposit_looked_up"  # phase 7 D181 (c) amended
    MOVEMENT_GROUP_PROPOSED = "movement_group.proposed"
    MOVEMENT_GROUP_CONFIRMED = "movement_group.confirmed"
    MOVEMENT_GROUP_TRADE_RECORDED = "movement_group.trade_recorded"  # phase 6 D178 amended (3)

    TRANSFER_LINKED = "transfer.linked"  # phase 6
    TRANSFER_UNLINKED = "transfer.unlinked"

    STATEMENT_IMPORTED = "statement.imported"
    STATEMENT_RECONCILED = "statement.reconciled"
    STATEMENT_UNRECONCILED = "statement.unreconciled"
    STATEMENT_DUPLICATE_RESOLVED = "statement.duplicate_resolved"

    TRANSACTION_ALLOCATED = "transaction.allocated"
    TRANSACTION_REALLOCATED = "transaction.reallocated"
    TRANSACTION_RESORT_PROPOSED = "transaction.resort_proposed"
    TRANSACTION_PORTFOLIO_CHOSEN = "transaction.portfolio_chosen"  # phase 10 §7.47 12 (D645)

    RULE_CREATED = "rule.created"
    RULE_DISABLED = "rule.disabled"
    RULE_ENABLED = "rule.enabled"  # phase 10 D593 amended: a forgotten tick's rules back on

    HEALTH_SNAPSHOT_STORED = "health.snapshot_stored"  # phase 9 D242, §11.6
    HOUSEHOLD_SCENARIO_CREATED = "household_scenario.created"  # phase 9 D248, §11.6
    HOUSEHOLD_SCENARIO_WITHDRAWN = "household_scenario.withdrawn"  # phase 9 D248, §11.6
    PLAN_EXPLANATION_STORED = "plan.explanation_stored"  # phase 9 D257, §11.6
    HOUSEHOLD_MARK_RECORDED = "household.mark_recorded"  # phase 10 §7.9 (f), D295 (2)
    HOUSEHOLD_SPENDING_JUDGED = "household.spending_judged"  # phase 10 §7.18 (e), D333
    HOUSEHOLD_BUDGET_KEEP_RECORDED = "household.budget_keep_recorded"  # phase 10 §7.18, D331
    HOUSEHOLD_PAYEE_NAMED = "household.payee_named"  # phase 10 §7.55 3, D660

    # Phase 11 §9 (migration 0076): a deduction candidate's rows
    DEDUCTION_FOUND = "deduction.found"
    DEDUCTION_CONFIRMED = "deduction.confirmed"
    DEDUCTION_LINKED = "deduction.linked"
    DEDUCTION_DISMISSED = "deduction.dismissed"
    DEDUCTION_REOPENED = "deduction.reopened"
    # Phase 12 §8 (migration 0077): the certificate, every call to ELSTER, the confirmations
    # (ids, codes and hashes only; never a PIN, a value or a message text)
    ELSTER_CERTIFICATE_STORED = "elster.certificate_stored"
    ELSTER_CERTIFICATE_REMOVED = "elster.certificate_removed"
    ELSTER_VALIDATED = "elster.validated"
    ELSTER_TEST_SENT = "elster.test_sent"
    ELSTER_SENT = "elster.sent"
    ELSTER_SEND_UNKNOWN = "elster.send_unknown"
    ELSTER_SEND_RESOLVED = "elster.send_resolved"
    ELSTER_PERMISSION_REQUESTED = "elster.permission_requested"
    ELSTER_PERMISSION_UNLOCKED = "elster.permission_unlocked"
    ELSTER_BELEGE_FETCHED = "elster.belege_fetched"
    ELSTER_CONFIRMED = "elster.confirmed"
    ELSTER_WAIVED = "elster.waived"
    WORKSPACE_ELSTER_NOTICES_SEEN = "workspace.elster_notices_seen"  # D699
    WORKSPACE_ELSTER_LIVE_CHANGED = "workspace.elster_live_changed"  # D689
    WORKSPACE_ELSTER_SENDER_CHANGED = "workspace.elster_sender_changed"  # Q-O433 (a), 0081
    ELSTER_IDENTITY_RECORDED = "elster.identity_recorded"  # D692, step 3
    ELSTER_PERMISSIONS_LISTED = "elster.permissions_listed"  # §11, step 4 (0082)
    ELSTER_BELEG_DECIDED = "elster.beleg_decided"  # §11, step 4 (0082)
    WORKSPACE_EMERGENCY_FOLDER_UPDATED = "workspace.emergency_folder_updated"  # Notfallordner, 0084


E = EventType
EVENT_CATALOG: dict[EventType, EventSpec] = {
    E.OWNER_CREATED: EventSpec(OwnerCreated, "forbidden", "Owner recorded"),
    E.OWNER_UPDATED: EventSpec(Updated, "forbidden", "Owner fields changed"),
    E.OWNER_INCOME_INPUT_RECORDED: EventSpec(
        IncomeInputRecorded, "forbidden", "Expected gross pay or deductions recorded"
    ),
    E.OWNER_RETURN_INPUT_RECORDED: EventSpec(
        ReturnInputRecorded, "forbidden", "Employment fact or pay document recorded"
    ),
    E.OWNER_ANLAGE_N_EXPORTED: EventSpec(AnlageNExported, "forbidden", "Anlage N sheet exported"),
    E.PROPERTY_CREATED: EventSpec(PropertyCreated, "forbidden", "Property record created"),
    E.PROPERTY_UPDATED: EventSpec(Updated, "forbidden", "Property fields changed"),
    E.PROPERTY_PURCHASE_NOTARIZED: EventSpec(
        PurchaseNotarized, "required", "Kaufvertrag notarized (Spekulationsfrist starts)"
    ),
    E.PROPERTY_POSSESSION_TRANSFERRED: EventSpec(
        Empty, "required", "Besitz, Nutzen und Lasten transferred (AfA starts)"
    ),
    E.PROPERTY_OWNERSHIP_SET: EventSpec(OwnershipSet, "optional", "Ownership shares set"),
    E.PROPERTY_ACQUISITION_COST_RECORDED: EventSpec(
        AcquisitionCostRecorded, "optional", "Anschaffungsnebenkosten item recorded"
    ),
    E.PROPERTY_ACQUISITION_COST_UPDATED: EventSpec(
        AcquisitionCostUpdated, "forbidden", "Anschaffungsnebenkosten item changed"
    ),
    E.PROPERTY_ACQUISITION_COST_REMOVED: EventSpec(
        AcquisitionCostRemoved, "optional", "Anschaffungsnebenkosten item removed (date = paid_on)"
    ),
    E.PROPERTY_PRICE_SPLIT_RECORDED: EventSpec(
        PriceSplitRecorded, "forbidden", "Building/land split candidate recorded"
    ),
    E.PROPERTY_PRICE_SPLIT_SELECTED: EventSpec(
        PriceSplitSelected, "forbidden", "Split chosen as the AfA basis"
    ),
    E.PROPERTY_TAX_INPUT_RECORDED: EventSpec(
        TaxInputRecorded, "forbidden", "Tax decision or certificate figure recorded"
    ),
    E.PROPERTY_ANLAGE_V_EXPORTED: EventSpec(
        AnlageVExported, "forbidden", "Anlage V draft exported"
    ),
    E.PROPERTY_SCENARIO_RECORDED: EventSpec(
        ScenarioRecorded, "forbidden", "Projection scenario recorded"
    ),
    E.UNIT_CREATED: EventSpec(UnitCreated, "forbidden", "Unit recorded"),
    E.UNIT_UPDATED: EventSpec(Updated, "forbidden", "Unit fields changed"),
    E.TENANT_CREATED: EventSpec(Empty, "forbidden", "Tenant recorded"),
    E.TENANT_UPDATED: EventSpec(TenantUpdated, "forbidden", "Tenant contact data changed"),
    E.TENANT_ERASED: EventSpec(TenantErased, "forbidden", "Tenant personal data erased"),
    E.TENANCY_CREATED: EventSpec(TenancyCreated, "optional", "Lease signed (date = signed_on)"),
    E.TENANCY_UPDATED: EventSpec(Updated, "forbidden", "Tenancy fields changed"),
    E.TENANCY_PARTIES_SET: EventSpec(
        TenancyPartiesSet, "optional", "Parties changed (date = from when, if known)"
    ),
    E.TENANCY_STARTED: EventSpec(Empty, "required", "Move-in"),
    E.TENANCY_RENT_SCHEDULED: EventSpec(
        RentScheduled, "required", "Rent row added (date = effective_from)"
    ),
    E.TENANCY_DEPOSIT_RECEIVED: EventSpec(DepositReceived, "required", "Kaution received"),
    E.TENANCY_NOTICE_GIVEN: EventSpec(NoticeGiven, "required", "Notice given (date = given on)"),
    E.TENANCY_ENDED: EventSpec(Empty, "required", "Move-out"),
    E.LOAN_CREATED: EventSpec(LoanCreated, "optional", "Loan contract recorded (date = signed)"),
    E.LOAN_UPDATED: EventSpec(Updated, "forbidden", "Loan fields changed"),
    E.LOAN_DISBURSED: EventSpec(LoanDisbursed, "required", "Loan paid out"),
    E.DOCUMENT_UPLOADED: EventSpec(DocumentUploaded, "forbidden", "Original stored"),
    E.DOCUMENT_TYPED: EventSpec(DocumentTyped, "forbidden", "Type and fields set"),
    E.DOCUMENT_LINKED: EventSpec(DocumentLinked, "forbidden", "Linked to an entity"),
    E.DOCUMENT_UNLINKED: EventSpec(DocumentLinked, "forbidden", "Link removed"),
    E.DOCUMENT_DELETED: EventSpec(
        DocumentDeleted, "forbidden", "Deleted by a person; nothing depended on it (D193)"
    ),
    # Phase 2
    E.DOCUMENT_CLASSIFIED: EventSpec(DocumentClassified, "forbidden", "Classified by the model"),
    E.DOCUMENT_EXTRACTED: EventSpec(DocumentExtracted, "forbidden", "Fields read by the model"),
    E.DOCUMENT_READ_FAILED: EventSpec(DocumentReadFailed, "forbidden", "Could not be read"),
    # Phase 5
    E.DOCUMENT_RECEIVED_BY_EMAIL: EventSpec(
        DocumentReceivedByEmail, "forbidden", "Received as a forwarded mail's attachment"
    ),
    E.WORKSPACE_SETTINGS_CHANGED: EventSpec(
        WorkspaceSettingsChanged, "forbidden", "Workspace settings changed"
    ),
    E.WORKSPACE_INCOME_INPUT_RECORDED: EventSpec(
        IncomeInputRecorded, "forbidden", "Bescheid zvE or typed tax rate recorded"
    ),
    E.WORKSPACE_RETURN_INPUT_RECORDED: EventSpec(
        ReturnInputRecorded, "forbidden", "Child or household tax fact recorded"
    ),
    E.WORKSPACE_QUESTIONNAIRE_ANSWERED: EventSpec(
        QuestionnaireAnswered, "forbidden", "Yearly tax question answered"
    ),
    # Phase 5
    E.WORKSPACE_REMINDER_ACKNOWLEDGED: EventSpec(
        ReminderAcknowledged, "forbidden", "Reminder done, snoozed, muted or unmuted"
    ),
    E.WORKSPACE_NOTIFICATION_SENT: EventSpec(
        NotificationSent, "forbidden", "Reminder sent by email"
    ),
    E.WORKSPACE_INBOX_POLL_FAILED: EventSpec(
        InboxPollFailed, "forbidden", "Email-in cannot log in, find its label or reach Gmail"
    ),
    E.WORKSPACE_INBOX_POLL_RECOVERED: EventSpec(
        InboxPollRecovered, "forbidden", "Email-in works again"
    ),
    # Phase 6
    E.WORKSPACE_AI_CONSENT_RECORDED: EventSpec(
        AiConsentRecorded, "forbidden", "Second owner's consent to the model recorded"
    ),
    E.WORKSPACE_PRICES_FETCHED: EventSpec(PricesFetched, "forbidden", "Daily prices fetched"),
    E.WORKSPACE_CRYPTO_REFRESHED: EventSpec(
        CryptoRefreshed, "forbidden", "Crypto values refreshed on demand"
    ),
    E.WORKSPACE_VALUATION_SNAPSHOT_WRITTEN: EventSpec(
        ValuationSnapshotWritten, "forbidden", "Month-end net worth snapshot written"
    ),
    E.WORKSPACE_BANK_PIN_SET: EventSpec(
        BankPinChanged, "forbidden", "Bank PIN stored in the app, encrypted (D196)"
    ),
    E.WORKSPACE_BANK_PIN_DELETED: EventSpec(
        BankPinChanged, "forbidden", "Bank PIN deleted from the app (D196)"
    ),
    E.WORKSPACE_APP_SECRET_SET: EventSpec(
        AppSecretChanged, "forbidden", "Provider key stored in the app, encrypted (D260)"
    ),
    E.WORKSPACE_APP_SECRET_DELETED: EventSpec(
        AppSecretChanged, "forbidden", "Provider key deleted from the app (D260)"
    ),
    E.PROPOSAL_CREATED: EventSpec(ProposalNoted, "forbidden", "Pre-fill proposal created"),
    E.PROPOSAL_SUPERSEDED: EventSpec(ProposalNoted, "forbidden", "Proposal replaced by a re-run"),
    E.PROPOSAL_REJECTED: EventSpec(ProposalNoted, "forbidden", "Proposal rejected"),
    E.PROPOSAL_APPLIED: EventSpec(ProposalApplied, "forbidden", "Proposal applied"),
    E.USER_SIGNED_IN: EventSpec(UserSignedIn, "forbidden", "Signed in with a passkey"),
    E.USER_SIGNED_OUT: EventSpec(Empty, "forbidden", "Signed out"),
    E.USER_SESSIONS_REVOKED: EventSpec(UserSessionsRevoked, "forbidden", "Sessions revoked"),
    E.USER_PASSKEY_ENROLLED: EventSpec(UserPasskeyEnrolled, "forbidden", "Passkey added"),
    E.USER_PASSKEY_RENAMED: EventSpec(UserPasskeyRef, "forbidden", "Passkey renamed"),
    E.USER_PASSKEY_REMOVED: EventSpec(UserPasskeyRef, "forbidden", "Passkey removed"),
    E.USER_INVITED: EventSpec(UserInvited, "forbidden", "Enrollment link created"),
    E.USER_ENROLLED: EventSpec(UserEnrolled, "forbidden", "Enrolled through a link"),
    E.ACCOUNT_CREATED: EventSpec(AccountCreated, "forbidden", "Bank account recorded"),
    E.ACCOUNT_UPDATED: EventSpec(Updated, "forbidden", "Bank account fields changed"),
    # Phase 10 §7.42
    E.ACCOUNT_IBAN_LEARNED: EventSpec(
        AccountIbanLearned, "forbidden", "An own account's IBAN learned from a transfer's tick"
    ),
    E.ACCOUNT_IBAN_FORGOTTEN: EventSpec(
        AccountIbanForgotten, "forbidden", "An IBAN learned from a transfer's tick forgotten"
    ),
    # Phase 10 §7.47 2
    E.ACCOUNT_IBAN_ADDED: EventSpec(
        AccountIbanAdded, "forbidden", "A depot's extra (clearing) IBAN learned"
    ),
    E.ACCOUNT_IBAN_REMOVED: EventSpec(
        AccountIbanRemoved, "forbidden", "A depot's extra (clearing) IBAN forgotten"
    ),
    # Phase 5
    E.ACCOUNT_CONNECTION_CREATED: EventSpec(
        BankConnectionRecorded, "forbidden", "Bank connection (FinTS) recorded"
    ),
    E.ACCOUNT_CONNECTION_UPDATED: EventSpec(
        BankConnectionRecorded, "forbidden", "Bank connection (FinTS) changed"
    ),
    E.ACCOUNT_SYNC_STARTED: EventSpec(BankSyncStarted, "forbidden", "Bank sync started"),
    E.ACCOUNT_SYNC_APPROVAL_NEEDED: EventSpec(
        BankSyncApprovalNeeded, "forbidden", "Bank sync waits for a pushTAN approval"
    ),
    E.ACCOUNT_SYNC_COMPLETED: EventSpec(BankSyncCompleted, "forbidden", "Bank sync finished"),
    E.ACCOUNT_SYNC_FAILED: EventSpec(BankSyncFailed, "forbidden", "Bank sync failed"),
    E.ACCOUNT_STATEMENT_FETCHED: EventSpec(
        BankStatementFetched, "forbidden", "Bank PDF statement fetched (FinTS)"
    ),
    E.ACCOUNT_STATEMENTS_REFUSED: EventSpec(
        BankStatementsRefused, "forbidden", "Bank refused the PDF statement fetch (no permission)"
    ),
    E.ACCOUNT_STATEMENTS_ANSWERED: EventSpec(
        BankStatementsAnswered, "forbidden", "Bank answered the PDF statement fetch again"
    ),
    E.ACCOUNT_BANK_PARAMETERS_READ: EventSpec(
        BankParametersRead, "forbidden", "Bank parameters read (FinTS)"
    ),
    # Phase 6
    E.ACCOUNT_KIND_SET: EventSpec(AccountKindSet, "forbidden", "Account kind or purpose set"),
    E.ACCOUNT_OWNERSHIP_SET: EventSpec(
        AccountOwnershipSet, "optional", "Account ownership shares set"
    ),
    E.ACCOUNT_MOVEMENTS_IMPORTED: EventSpec(
        MovementImportRecorded, "optional", "Exchange export imported (date = last movement)"
    ),
    E.ACCOUNT_MOVEMENTS_RECONCILED: EventSpec(
        MovementImportChecked, "forbidden", "Exchange export reconciled to its balances"
    ),
    E.ACCOUNT_MOVEMENTS_UNRECONCILED: EventSpec(
        MovementImportChecked, "forbidden", "Exchange export does not match its balances"
    ),
    E.ACCOUNT_WITHDRAWAL_HISTORY_CHECKED: EventSpec(
        WithdrawalHistoryChecked, "forbidden", "Withdrawal history checked (Binance)"
    ),
    E.ACCOUNT_BALANCE_CORRECTED: EventSpec(
        BalanceCorrected, "forbidden", "Exchange balance difference booked as a correction"
    ),
    E.ACCOUNT_MOVEMENT_TIMES_CORRECTED: EventSpec(
        MovementTimesCorrected, "forbidden", "Exchange export's times moved to UTC (Binance)"
    ),
    E.ACCOUNT_HOLDINGS_CONFIRMED: EventSpec(
        HoldingsChecked, "optional", "Holdings confirmed (date = as of)"
    ),
    E.ACCOUNT_HOLDINGS_RECONCILED: EventSpec(
        HoldingsChecked, "optional", "Holdings match the movements (date = as of)"
    ),
    E.ACCOUNT_HOLDINGS_MISMATCH: EventSpec(
        HoldingsChecked, "optional", "Holdings differ from the movements (date = as of)"
    ),
    E.ACCOUNT_HOLDING_CORRECTED: EventSpec(
        HoldingCorrected, "optional", "A report's position corrected (date = as of)"
    ),
    E.ACCOUNT_HOLDINGS_EXPORTED: EventSpec(
        HoldingsExported, "required", "Year-end holdings statement exported (date = as of)"
    ),
    E.ACCOUNT_DEPOSIT_ADDRESS_LEARNED: EventSpec(
        ExchangeDepositAddressLearned, "forbidden", "Exchange deposit address learned"
    ),
    E.ACCOUNT_DEPOSIT_ADDRESS_FORGOTTEN: EventSpec(
        ExchangeDepositAddressForgotten, "forbidden", "Exchange deposit address forgotten"
    ),
    E.ACCOUNT_WITHDRAWAL_PAIR_LEARNED: EventSpec(
        ExchangeWithdrawalPairLearned, "forbidden", "Exchange withdrawals to an address learned"
    ),
    E.ACCOUNT_WITHDRAWAL_PAIR_FORGOTTEN: EventSpec(
        ExchangeWithdrawalPairForgotten, "forbidden", "Exchange withdrawals to an address forgotten"
    ),
    # Phase 7
    E.WALLET_ADDRESS_ADDED: EventSpec(WalletAddressAdded, "forbidden", "Wallet address added"),
    E.WALLET_ADDRESS_UPDATED: EventSpec(
        WalletAddressUpdated, "forbidden", "Wallet address relabelled, retired or reactivated"
    ),
    E.WALLET_ADDRESS_REVEALED: EventSpec(
        WalletAddressRevealed, "forbidden", "Wallet address copied in full („kopieren“)"
    ),
    E.ASSET_CREATED: EventSpec(AssetRecorded, "forbidden", "Asset recorded"),
    E.ASSET_UPDATED: EventSpec(Updated, "forbidden", "Asset name or price ids changed"),
    E.ASSET_PRICE_RECORDED: EventSpec(PriceRecorded, "optional", "Price recorded"),
    E.ASSET_PRICE_SOURCE_CHOSEN: EventSpec(
        PriceSourceChosen, "forbidden", "Fund's price source chosen"
    ),
    E.ASSET_PRICE_SOURCE_FAILED: EventSpec(
        PriceSourceFailed, "forbidden", "Price source failing for this asset"
    ),
    E.ASSET_SELL_READY: EventSpec(
        SellReadyMarked, "required", "Coin entered „bereit“ in the Verkaufsplan"
    ),
    E.ASSET_SELL_UNREADY: EventSpec(
        SellReadyMarked, "required", "Coin left „bereit“ in the Verkaufsplan"
    ),
    E.MOVEMENT_PROPOSED: EventSpec(MovementRecorded, "optional", "Movement proposed"),
    E.MOVEMENT_CONFIRMED: EventSpec(MovementRecorded, "optional", "Movement confirmed"),
    E.MOVEMENT_SUPERSEDED: EventSpec(MovementSuperseded, "forbidden", "Movement corrected"),
    E.MOVEMENT_ANSWER_UNDONE: EventSpec(
        MovementAnswerUndone, "forbidden", "Answer to an exchange movement taken back"
    ),
    E.WALLET_SYNC_COMPLETED: EventSpec(
        WalletSyncRecorded, "forbidden", "Wallet address read from its chain"
    ),
    E.WALLET_SYNC_FAILED: EventSpec(WalletSyncRecorded, "forbidden", "Wallet sync failed"),
    E.WALLET_PAYEE_ANSWERED: EventSpec(
        WalletPayeeAnswered, "forbidden", "Bitcoin output answered „Nein, Empfänger“"
    ),
    E.WALLET_DEPOSIT_LOOKED_UP: EventSpec(
        WalletDepositLookedUp,
        "forbidden",
        "Exchange withdrawal looked up on a balance-only address, nothing credited",
    ),
    E.MOVEMENT_GROUP_PROPOSED: EventSpec(
        MovementGroupRecorded, "forbidden", "Chain transaction waiting for review"
    ),
    E.MOVEMENT_GROUP_CONFIRMED: EventSpec(
        MovementGroupRecorded, "forbidden", "Chain transaction confirmed"
    ),
    E.MOVEMENT_GROUP_TRADE_RECORDED: EventSpec(
        ExchangeTradeGrouped, "optional", "Exchange trade grouped"
    ),
    E.TRANSFER_LINKED: EventSpec(TransferLinked, "forbidden", "Transfer legs linked"),
    E.TRANSFER_UNLINKED: EventSpec(TransferUnlinked, "forbidden", "Transfer link undone"),
    E.STATEMENT_IMPORTED: EventSpec(
        StatementImported, "optional", "Statement imported (date = last booking day)"
    ),
    E.STATEMENT_RECONCILED: EventSpec(
        StatementBalanceChecked, "forbidden", "Statement reconciled to its balance"
    ),
    E.STATEMENT_UNRECONCILED: EventSpec(
        StatementBalanceChecked, "forbidden", "Statement does not match its balance"
    ),
    E.STATEMENT_DUPLICATE_RESOLVED: EventSpec(
        StatementDuplicateResolved, "forbidden", "Possible duplicate decided"
    ),
    E.TRANSACTION_ALLOCATED: EventSpec(
        TransactionAllocated, "required", "Transaction allocated (date = booking date)"
    ),
    E.TRANSACTION_REALLOCATED: EventSpec(
        TransactionReallocated, "required", "Allocation corrected (date = booking date)"
    ),
    E.TRANSACTION_RESORT_PROPOSED: EventSpec(
        TransactionResortProposed,
        "required",
        "Finer category proposed by the re-sort (date = booking date)",
    ),
    E.TRANSACTION_PORTFOLIO_CHOSEN: EventSpec(
        TransactionPortfolioChosen,
        "required",
        "A payout's portfolio chosen (date = booking date)",
    ),
    E.RULE_CREATED: EventSpec(RuleRecorded, "forbidden", "Matching rule learned"),
    E.RULE_DISABLED: EventSpec(RuleRecorded, "forbidden", "Matching rule disabled"),
    E.RULE_ENABLED: EventSpec(RuleRecorded, "forbidden", "Matching rule enabled again"),
    # Phase 9
    E.HEALTH_SNAPSHOT_STORED: EventSpec(
        HealthSnapshotStored, "forbidden", "A closed month's key figures stored (D242)"
    ),
    E.HOUSEHOLD_SCENARIO_CREATED: EventSpec(
        HouseholdScenarioRecorded, "forbidden", "Household scenario recorded (D248)"
    ),
    E.HOUSEHOLD_SCENARIO_WITHDRAWN: EventSpec(
        HouseholdScenarioRecorded, "forbidden", "Household scenario withdrawn (D248)"
    ),
    E.PLAN_EXPLANATION_STORED: EventSpec(
        PlanExplanationStored, "forbidden", "The plan's explanation stored (D257)"
    ),
    E.WORKSPACE_ADVICE_MODE_CHANGED: EventSpec(
        AdviceModeChanged, "forbidden", "What the plan may name changed (D251)"
    ),
    E.WORKSPACE_AI_PROVIDER_CHANGED: EventSpec(
        AiProviderChanged, "forbidden", "The AI provider changed (D666)"
    ),
    # Phase 10 wave 3
    E.HOUSEHOLD_MARK_RECORDED: EventSpec(
        SpendingMarkRecordedEvent, "forbidden", "A payment or recurring series answered (D295)"
    ),
    # Phase 10 §7.18 (e), D333
    E.HOUSEHOLD_SPENDING_JUDGED: EventSpec(
        SpendingJudgedEvent, "forbidden", "The AI said what kind a household payment is (D333)"
    ),
    # Phase 10 §7.18
    E.HOUSEHOLD_BUDGET_KEEP_RECORDED: EventSpec(
        BudgetKeepRecordedEvent, "forbidden", "A proposed cut kept or released (D331)"
    ),
    E.HOUSEHOLD_PAYEE_NAMED: EventSpec(
        PayeeNamedEvent, "forbidden", "A payee named or its suggested name confirmed (D660)"
    ),
    # Phase 11 §9
    E.DEDUCTION_FOUND: EventSpec(DeductionRecorded, "forbidden", "A deduction candidate found"),
    E.DEDUCTION_CONFIRMED: EventSpec(
        DeductionRecorded, "forbidden", "A deduction candidate taken over as a fact"
    ),
    E.DEDUCTION_LINKED: EventSpec(
        DeductionRecorded, "forbidden", "A deduction candidate linked to a fact already there"
    ),
    E.DEDUCTION_DISMISSED: EventSpec(
        DeductionRecorded, "forbidden", "A deduction candidate dismissed as not deductible"
    ),
    E.DEDUCTION_REOPENED: EventSpec(
        DeductionRecorded, "forbidden", "A dismissed deduction candidate brought back"
    ),
    # Phase 12 §8
    E.ELSTER_CERTIFICATE_STORED: EventSpec(
        ElsterCertificateChanged, "forbidden", "An owner's ELSTER certificate stored, encrypted"
    ),
    E.ELSTER_CERTIFICATE_REMOVED: EventSpec(
        ElsterCertificateChanged, "forbidden", "An owner's ELSTER certificate removed"
    ),
    E.ELSTER_VALIDATED: EventSpec(ElsterTransmitted, "forbidden", "A return checked by ERiC"),
    E.ELSTER_TEST_SENT: EventSpec(
        ElsterTransmitted, "forbidden", "A return sent with the test mark (deleted by ELSTER)"
    ),
    E.ELSTER_SENT: EventSpec(ElsterTransmitted, "forbidden", "The tax return sent to ELSTER"),
    E.ELSTER_SEND_UNKNOWN: EventSpec(
        ElsterTransmitted, "forbidden", "A send whose outcome is unknown; never retried"
    ),
    E.ELSTER_SEND_RESOLVED: EventSpec(
        ElsterTransmitted, "forbidden", "An unknown send answered by a person"
    ),
    E.ELSTER_PERMISSION_REQUESTED: EventSpec(
        ElsterTransmitted, "forbidden", "Permission to fetch certificates requested"
    ),
    E.ELSTER_PERMISSION_UNLOCKED: EventSpec(
        ElsterTransmitted, "forbidden", "Permission to fetch certificates unlocked with a code"
    ),
    E.ELSTER_BELEGE_FETCHED: EventSpec(
        ElsterTransmitted, "forbidden", "Certificates fetched from ELSTER"
    ),
    E.ELSTER_CONFIRMED: EventSpec(
        ElsterConfirmed, "forbidden", "A person confirmed the return as previewed"
    ),
    E.ELSTER_WAIVED: EventSpec(
        ElsterConfirmed, "forbidden", "A claim given up for this year's return"
    ),
    E.WORKSPACE_ELSTER_NOTICES_SEEN: EventSpec(
        ElsterNoticesSeen, "forbidden", "A member saw the ELSTER notices"
    ),
    E.WORKSPACE_ELSTER_LIVE_CHANGED: EventSpec(
        ElsterLiveChanged, "forbidden", "Real filing through ELSTER allowed or not"
    ),
    E.WORKSPACE_ELSTER_SENDER_CHANGED: EventSpec(
        ElsterSenderChanged, "forbidden", "The owner who sends the joint return chosen"
    ),
    E.ELSTER_IDENTITY_RECORDED: EventSpec(
        ElsterIdentityRecorded, "forbidden", "Identity data for the return recorded, encrypted"
    ),
    E.ELSTER_PERMISSIONS_LISTED: EventSpec(
        ElsterTransmitted, "forbidden", "The permissions to fetch certificates read from ELSTER"
    ),
    E.ELSTER_BELEG_DECIDED: EventSpec(
        ElsterBelegDecided,
        "forbidden",
        "A fetched certificate taken over, kept against or taken into the identity",
    ),
    E.WORKSPACE_EMERGENCY_FOLDER_UPDATED: EventSpec(
        EmergencyFolderUpdated,
        "forbidden",
        "Emergency folder contacts or notes updated",
    ),
}
del E


# --- Envelope ----------------------------------------------------------------


class EventRef(Schema):
    """The identity of an event, as far as correction rules care."""

    type: EventType
    entity_type: EntityType
    entity_id: UUID


class Event(Schema):
    id: UUID
    workspace_id: UUID
    seq: int = Field(ge=1)  # global recording order
    type: EventType
    entity_type: EntityType
    entity_id: UUID
    # Scope for History views. property_id is set on every event of a property, its units,
    # tenancies and loans; unit_id additionally on unit and tenancy events.
    property_id: UUID | None = None
    unit_id: UUID | None = None
    effective_date: date | None = None  # domain date (move-in day); null = not a milestone
    recorded_at: datetime
    actor_type: ActorType
    actor_id: str  # user id, job name, or model id
    correlation_id: UUID  # groups the events of one command
    corrects_event_id: UUID | None = None
    payload: dict[str, JsonValue]
    payload_version: int = 1

    @model_validator(mode="after")
    def _well_formed(self) -> Self:
        if self.type.split(".", 1)[0] != self.entity_type:
            raise ValueError(f"type {self.type} does not belong to entity_type {self.entity_type}")
        spec = EVENT_CATALOG[self.type]
        if spec.effective_date == "required" and self.effective_date is None:
            raise ValueError(f"{self.type} needs effective_date")
        if spec.effective_date == "forbidden" and self.effective_date is not None:
            raise ValueError(f"{self.type} must not carry effective_date")
        if self.corrects_event_id == self.id:
            raise ValueError("an event cannot correct itself")
        spec.payload.model_validate(self.payload)
        return self


# --- History timeline (rules.timeline) ---------------------------------------


class TimelineScope(Schema):
    """property_id alone = the property's history; with unit_id = that unit's history,
    which also includes property-level events (unit_id null), e.g. purchase and loans."""

    property_id: UUID
    unit_id: UUID | None = None


class TimelineEntry(Schema):
    """One milestone. For a correction chain A → B → C only one entry appears, showing C."""

    event_id: UUID  # latest event in the chain (C)
    root_event_id: UUID  # first event in the chain (A); equals event_id when uncorrected
    type: EventType
    entity_type: EntityType
    entity_id: UUID
    effective_date: date
    corrected: bool
    original_effective_date: date | None = None  # A's date, when corrected
    payload: dict[str, JsonValue]

    @model_validator(mode="after")
    def _corrected(self) -> Self:
        if self.corrected != (self.event_id != self.root_event_id):
            raise ValueError("corrected exactly when event_id differs from root_event_id")
        if not self.corrected and self.original_effective_date is not None:
            raise ValueError("original_effective_date only on corrected entries")
        return self
