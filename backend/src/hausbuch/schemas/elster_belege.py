"""Phase 12 step 4, the Belegabruf (docs/phases/phase-12.md §11, §12, D698): the certificates
ELSTER holds about the household, read by code (`rules/tax/elster/belege.py`) into the fields
the app keeps, and compared with the app's own rows.

A fetched certificate (`ParsedBeleg`) is what ELSTER's field assignment (Zuordnungsinformationen
of 45.2.6.0) says, nothing more: a wage certificate the fields of a read Lohnsteuerbescheinigung
(phase 4b §5.1, `CERTIFICATE_AMOUNTS`), a benefit certificate its benefits, the master data the
identity fields. Its identification number is read to tell whose it is and is never stored,
returned or logged (`idnr` is excluded from every dump).
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, SecretStr, field_validator

from .common import Money, NonNegativeMoney, Schema, TaxYear

# ELSTER's data type names of the certificates (handbook table 9-26).
VastType = Literal[
    "VaSt_LStB",
    "VaSt_LErsL",
    "VaSt_KRV",
    "VaSt_RIE",
    "VaSt_RUE",
    "VaSt_Pers1",
    "VaSt_Pers2",
    "VaSt_Pers3",
    "VaSt_RBM",
    "VaSt_VWL",
    "VaSt_FSA",
    "VaSt_ZUS",
    "VaSt_ZUW",
    "VaSt_GDB",
]
VAST_TYPE_PATTERN = r"^VaSt_[A-Za-z0-9]{1,12}$"

# What the app does with a certificate: compares it (wage, benefit), shows it beside a row
# (insurance, pension), proposes identity values from it (master), or keeps it unread.
BelegKind = Literal["wage", "benefit", "insurance", "riester", "ruerup", "master", "unparsed"]
Benefit = Literal[
    "elterngeld",
    "mutterschaftsgeld",
    "krankengeld",
    "arbeitslosengeld",
    "kurzarbeitergeld",
    "other",
]  # fmt: skip  (ReplacementFact.benefit)


class WageFields(Schema):
    """A Lohnsteuerbescheinigung as ELSTER reports it (VaSt_LStB), in the names of
    `WageCertificate`. None: ELSTER's certificate has no such line (or, for the app's side in
    a comparison, the row does not say). An amount ELSTER does not list is 0 (a certificate
    leaves zero lines out). Amounts may be negative at ELSTER (a correction); the app's rows
    cannot hold that, so a negative value can be shown but never taken over."""

    employer: str | None = Field(default=None, max_length=120)
    period_from: date | None = None
    period_to: date | None = None
    tax_class: int | None = Field(default=None, ge=1, le=6)
    tax_class_factor: bool | None = None
    church_tax_marked: bool | None = None
    gross: Money | None = None
    income_tax: Money | None = None
    soli: Money | None = None
    church_tax: Money | None = None
    church_tax_spouse: Money | None = None
    replacement_benefits: Money | None = None
    short_time_allowance: Money | None = None
    employer_commute_tax_free: Money | None = None
    employer_commute_flat_taxed: Money | None = None
    pension_employer: Money | None = None
    pension_employee: Money | None = None
    pension_employee_professional: Money | None = None
    subsidy_health: Money | None = None
    subsidy_private_health: Money | None = None
    subsidy_care: Money | None = None
    health_employee: Money | None = None
    care_employee: Money | None = None
    unemployment_employee: Money | None = None


class BenefitFields(Schema):
    """One benefit of a VaSt_LErsL: ELSTER's own label (`Art`, free text) and the app's kind
    for it (`benefit`, `other` when the label names none of the app's kinds)."""

    benefit: Benefit
    label: str | None = Field(default=None, max_length=120)
    amount: Money
    period_from: date | None = None
    period_to: date | None = None


class InsuranceAmount(Schema):
    """One contribution line of a VaSt_KRV: ELSTER's contribution kind code (01, 02, 05, …,
    Beitragsart) and the amount."""

    code: str = Field(pattern=r"^[0-9]{2}$")
    amount: Money


class PensionFields(Schema):
    """A Riester (VaSt_RIE) or Rürup (VaSt_RUE) certificate: the provider and the year's
    contributions. `deduction_intended` is False when the certificate says no tax deduction
    is intended (RIE `SteuerlBerueckAV` „Nein“)."""

    provider: str | None = Field(default=None, max_length=120)
    amount: Money
    deduction_intended: bool = True


class MasterFields(Schema):
    """The master data (VaSt_Pers1, VaSt_Pers2) in the identity's names: the owner's
    (OwnerIdentity) and the household's address (HouseholdIdentity). `religion` is the ESt
    form's code (02, 03, 11, …) mapped from ELSTER's letters."""

    last_name: str | None = None
    first_name: str | None = None
    title: str | None = None
    birth_date: date | None = None
    religion: str | None = None
    street: str | None = None
    house_number: str | None = None
    house_number_suffix: str | None = None
    address_extra: str | None = None
    postcode: str | None = None
    city: str | None = None


OWNER_MASTER_FIELDS = ("last_name", "first_name", "title", "birth_date", "religion")
HOUSEHOLD_MASTER_FIELDS = (
    "street",
    "house_number",
    "house_number_suffix",
    "address_extra",
    "postcode",
    "city",
)


class ParsedBeleg(Schema):
    """One fetched certificate read by code. `idnr` (whose certificate it is, by ELSTER) is
    read to assign the certificate to an owner and never leaves the process."""

    type: str = Field(pattern=VAST_TYPE_PATTERN)
    schema_version: str | None = Field(default=None, max_length=16)
    kind: BelegKind
    idnr: SecretStr | None = Field(default=None, exclude=True, repr=False)
    tax_year: int | None = None  # the year the certificate states, when it states one
    wage: WageFields | None = None
    benefits: list[BenefitFields] = Field(default_factory=list)
    insurance: list[InsuranceAmount] = Field(default_factory=list)
    pension: PensionFields | None = None
    master: MasterFields | None = None


# --- The comparison (§11 „What the app does“) ----------------------------------------------


class FetchedBeleg(Schema):
    """A stored certificate as the comparison reads it: its id, whose it is, and its fields."""

    id: str
    owner: str
    parsed: ParsedBeleg


class AppWageRow(Schema):
    id: str
    owner: str
    fields: WageFields


class AppBenefitRow(Schema):
    id: str
    owner: str
    benefit: Benefit
    amount: NonNegativeMoney


class BookedBenefitSum(Schema):
    """What phase 10 D293 proposes from the bookings for one owner and benefit kind."""

    owner: str
    benefit: Benefit
    booked: NonNegativeMoney


class BelegCompareInputs(Schema):
    """Everything the comparison reads for one year. `fetched_owners`: the owners with a
    completed fetch of the year (a row of the app is a note „not reported yet“ only for them:
    an empty first fetch, a failed or unknown one says nothing). `kept`: (certificate id, app
    row id) pairs a person decided to keep („Meinen Wert behalten“)."""

    fetched: list[FetchedBeleg] = Field(default_factory=list)
    wage_rows: list[AppWageRow] = Field(default_factory=list)
    benefit_rows: list[AppBenefitRow] = Field(default_factory=list)
    booked: list[BookedBenefitSum] = Field(default_factory=list)
    identities: dict[str, MasterFields] = Field(default_factory=dict)
    fetched_owners: list[str] = Field(default_factory=list)
    kept: list[tuple[str, str]] = Field(default_factory=list)


BelegOutcome = Literal[
    "confirmed",  # the app's row agrees to the cent: „von ELSTER bestätigt“
    "differs",  # to-do elster.beleg_differs, both values
    "proposed",  # ELSTER has one the app lacks: „Aus ELSTER übernehmen“
    "missing_at_elster",  # a note: „der Arbeitgeber hat noch nicht gemeldet“
    "identity_proposed",  # master data the identity lacks or holds otherwise
    "shown",  # insurance or pension: shown beside the app's row, not compared
    "kept_unparsed",  # a certificate the app does not read: stored, listed, not compared
]


class BelegDifference(Schema):
    """One field that differs: the app's value and ELSTER's, as text (amounts in the plain
    decimal form, the tax class as its digit)."""

    field: str
    app: str | None = None
    elster: str | None = None


class BelegItem(Schema):
    """One line of the comparison. `fetched_ids` and `app_ids` name the certificates and rows
    it is about; `kept` says a person kept the app's value against this certificate (the
    return then sends that value and the check warns); `values` ELSTER's values of a shown or
    proposed certificate."""

    kind: BelegKind
    outcome: BelegOutcome
    owner: str
    fetched_ids: list[str] = Field(default_factory=list)
    app_ids: list[str] = Field(default_factory=list)
    label: str | None = None
    differences: list[BelegDifference] = Field(default_factory=list)
    kept: bool = False
    identity_fields: list[str] = Field(default_factory=list)
    values: dict[str, str] = Field(default_factory=dict)
    negative: bool = False  # ELSTER reports a negative amount: shown, never taken over


# --- What the API shows and takes (§12) ----------------------------------------------------

PermissionStatus = Literal[
    "offen", "genehmigt", "abgelehnt", "abgelaufen", "widerrufen", "ignoriert", "veraltet"
]  # fmt: skip  (handbook table 9-25)
# How the data owner approves: the letter with a code (Ersatzverfahren) or inside her own Mein
# ELSTER (vollelektronisch, an account registered with her identification number); own: the
# certificate holder's own data, approved at once.
PermissionRoute = Literal["own", "letter", "mein_elster"]


class ElsterPermission(Schema):
    """The current state of one application to fetch an owner's certificates (the latest
    reading of it). Never the code of the letter."""

    data_owner_id: UUID
    fetcher_owner_id: UUID
    antrag_id: str | None = None
    status: PermissionStatus
    route: PermissionRoute | None = None
    approve_by: date | None = None
    recorded_at: datetime


class ElsterBelegRow(Schema):
    """One stored certificate: its original (an `elster_beleg` document) and what it is."""

    id: UUID
    owner_id: UUID
    tax_year: TaxYear
    beleg_type: str = Field(pattern=VAST_TYPE_PATTERN)
    schema_version: str | None = None
    document_id: UUID
    recorded_at: datetime


class ElsterBelegeView(Schema):
    """GET /tax/{year}/elster/belege: the permissions, the last fetch per owner, the stored
    certificates of the year and the comparison (owners named by id)."""

    tax_year: TaxYear
    permissions: list[ElsterPermission] = Field(default_factory=list)
    fetched: dict[str, datetime] = Field(default_factory=dict)  # owner id → last fetch
    belege: list[ElsterBelegRow] = Field(default_factory=list)
    items: list[BelegItem] = Field(default_factory=list)


def _pin(value: SecretStr) -> SecretStr:
    if not 1 <= len(value.get_secret_value()) <= 128:
        raise ValueError("the PIN has 1 to 128 characters")
    return value


class ElsterPermissionBody(Schema):
    """POST /tax/{year}/elster/belege/permission: whose certificates (`owner_id`), the
    sender's certificate's PIN for this call, and, for a test only, the e-mail address
    ELSTER sends the code to instead of a letter (handbook 9.9.8; never stored)."""

    owner_id: UUID
    pin: SecretStr
    test: bool = False
    test_email: str | None = Field(default=None, min_length=3, max_length=254)

    _check_pin = field_validator("pin")(_pin)


class ElsterUnlockBody(Schema):
    """POST …/belege/unlock: the 14-character code of ELSTER's letter (four, a dash, four, a
    dash, four; handbook 9.9.1.5), typed once."""

    owner_id: UUID
    code: SecretStr
    pin: SecretStr
    test: bool = False

    _check_pin = field_validator("pin")(_pin)

    @field_validator("code")
    @classmethod
    def _code(cls, value: SecretStr) -> SecretStr:
        if not re.fullmatch(r"[0-9A-Z]{4}-[0-9A-Z]{4}-[0-9A-Z]{4}", value.get_secret_value()):
            raise ValueError("the code has the form XXXX-XXXX-XXXX")
        return value


class ElsterFetchBody(Schema):
    """POST …/belege/fetch: whose certificates, the PIN; a test fetch carries the test mark."""

    owner_id: UUID
    pin: SecretStr
    test: bool = False

    _check_pin = field_validator("pin")(_pin)


BelegDecision = Literal["take_over", "keep", "identity"]


class ElsterBelegDecisionBody(Schema):
    """POST …/belege/decide (an addition to §12): „Aus ELSTER übernehmen“ or „ELSTER-Wert
    übernehmen“ (`take_over`: a new or superseding row from the certificate), „Meinen Wert
    behalten“ (`keep`, naming the app's row), or the master data taken into the identity
    (`identity`)."""

    beleg_id: UUID
    decision: BelegDecision
    return_input_id: UUID | None = None
    benefit: Benefit | None = None  # a benefit certificate: which kind it is about


class ElsterBelegDecided(Schema):
    """Event payload of elster.beleg_decided: ids only."""

    beleg_id: UUID
    decision: BelegDecision
    return_input_id: UUID | None = None
    filer_identity_id: UUID | None = None


class ElsterBelegeResult(Schema):
    """What a permission, unlock or fetch call did: its finished row's outcome, the
    permission's state after it, and (fetch) how many certificates came."""

    transmission_id: UUID
    outcome: Literal["ok", "rejected", "failed", "unknown"]
    eric_code: int | None = None
    server_code: str | None = None
    permission: ElsterPermission | None = None
    fetched: int = 0
    view: ElsterBelegeView
