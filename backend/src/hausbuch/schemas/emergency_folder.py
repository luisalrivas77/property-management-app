"""Schemas for the Emergency Folder (Notfallordner) summary, notes patch and audit event."""

from datetime import date
from enum import StrEnum
from uuid import UUID

from pydantic import ConfigDict, Field, field_validator

from .common import Money, Rate, Schema
from .enums import AccountKind, AccountPurpose

MAX_EMERGENCY_TEXT_LENGTH = 4000


class EmergencyAccountItem(Schema):
    """One household bank, depot, exchange, card or wallet account with masked identifiers only."""

    id: UUID
    label: str
    bank: str
    kind: AccountKind
    purpose: AccountPurpose
    provider: str | None = None
    identifier_masked: str | None = None
    extra_ibans_masked: list[str] = Field(default_factory=list)


class EmergencyWalletItem(Schema):
    """One active wallet address, masked only (plaintext address never leaves wallet_address)."""

    account_id: UUID
    account_label: str
    provider: str | None = None
    chain: str
    address_masked: str
    label: str | None = None


class EmergencyLoanItem(Schema):
    """One property loan with masked account IBAN."""

    id: UUID
    lender: str
    contract_number: str | None = None
    principal: Money
    nominal_rate: Rate
    monthly_payment: Money
    fixed_until: date | None = None
    account_iban_masked: str | None = None


class EmergencyTenantContact(Schema):
    """One non-erased tenant of an active tenancy."""

    full_name: str
    email: str | None = None
    phone: str | None = None


class EmergencyPropertyItem(Schema):
    """One active property with its unit labels, active tenants and loans."""

    id: UUID
    label: str
    address: str
    units: list[str] = Field(default_factory=list)
    active_tenants: list[EmergencyTenantContact] = Field(default_factory=list)
    loans: list[EmergencyLoanItem] = Field(default_factory=list)


class EmergencyContractItem(Schema):
    """One active non-cancelled recurring fixed payment from the household's saved budget."""

    category: str
    label: str
    monthly: Money


class EmergencyFolderSummary(Schema):
    """GET /emergency-folder and PATCH /emergency-folder/notes response."""

    generated_on: date
    workspace_name: str
    accounts: list[EmergencyAccountItem]
    wallets: list[EmergencyWalletItem]
    properties: list[EmergencyPropertyItem]
    contracts: list[EmergencyContractItem]
    emergency_contacts: str
    emergency_notes: str
    bank_accounts_count: int
    depots_count: int
    crypto_accounts_count: int
    properties_count: int
    loans_count: int
    contracts_count: int


class EmergencyFolderNotesPatch(Schema):
    """PATCH /emergency-folder/notes body: stripped free text, empty string clears to NULL."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    emergency_contacts: str | None = None
    emergency_notes: str | None = None

    @field_validator("emergency_contacts", "emergency_notes", mode="after")
    @classmethod
    def _strip_and_bound(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if len(stripped) > MAX_EMERGENCY_TEXT_LENGTH:
            raise ValueError(f"must be at most {MAX_EMERGENCY_TEXT_LENGTH} characters")
        return stripped


class EmergencyFolderField(StrEnum):
    """Field names recorded on workspace.emergency_folder_updated (never the text values)."""

    EMERGENCY_CONTACTS = "emergency_contacts"
    EMERGENCY_NOTES = "emergency_notes"


class EmergencyFolderUpdated(Schema):
    """workspace.emergency_folder_updated: names the fields changed, never their contents."""

    fields: list[EmergencyFolderField] = Field(min_length=1)
