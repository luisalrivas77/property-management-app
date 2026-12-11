"""Shapes of the phase 6 YAML rule fixtures (docs/phases/phase-6.md §14).

Same contract as fixture_models_phase5.py: loading a fixture through these models is itself a
test (tests/test_fixtures_valid.py), so a fixture that does not match the spec schemas fails
before any rule exists. Every rule of phase 6 is a stub in step 0 (NotImplementedError), so
each case that a rule will replay carries `pending: <the step that builds it>`; the rule tests
of those steps drop the marker. Expectations are recomputed on load where the arithmetic is
small or a table step 0 wrote is the oracle:

- ownership by `_validate` (Σ shares = 1 exactly, every owner of the workspace) and
  `_supersede` (the account's current rows);
- household_categories against rules/household/taxonomy.TAXONOMY, rules/categories (label,
  treatment) and rules/review.threshold, plus the completeness check (the listed codes are
  exactly the private-only codes);
- fints_slots by `_pin_variable` (the slot pattern of D163);
- merchant_pattern by `_merchant_pattern` (D160's normalisation, written once more).

Every interpretation step 0 had to make is in the fixture file's header, and listed in the
step 0 report as a spec finding.
"""

from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from functools import cache
from pathlib import Path
from typing import Literal, Self
from uuid import UUID

import fixture_models_phase2 as phase2
import fixture_models_phase3 as phase3
import yaml
from fixture_models import Lenient, RuleErrorExpect
from pydantic import Field, model_validator

from hausbuch.rules import categories, depot, review, statements, valuation
from hausbuch.rules import errors as E
from hausbuch.rules.household.taxonomy import PRIVATE_ONLY, SHARED, TAXONOMY, allowed_categories
from hausbuch.rules.iban import mask_iban, normalize_iban
from hausbuch.schemas.allocation import (
    HMAC_PATTERN,
    AllocationCategory,
    AllocationDraft,
    MatchContext,
    MatchingRule,
    MatchTransaction,
    TaxTreatment,
    TransferLegSource,
)
from hausbuch.schemas.bank import (
    ImportStatus,
    LineForHash,
    ReconcileStatus,
    StatementFormat,
)
from hausbuch.schemas.bank_sync import PRIMARY_SLOT, CredentialSlot
from hausbuch.schemas.common import Money, NonNegativeMoney, Schema
from hausbuch.schemas.enums import (
    BANK_ACCOUNT_KINDS,
    AccountKind,
    AccountPurpose,
    BalanceSource,
)
from hausbuch.schemas.household import (
    AssetSymbol,
    CurrencyCode,
    HouseholdGroup,
    Isin,
    MovementKind,
    MovementLine,
    MovementStatus,
    NavPoint,
    NetWorthClass,
    NonNegativeQuantity,
    PriceEur,
    PriceSourceKind,
    ProposedInput,
    Quantity,
    Relevance,
    TransferLinkKind,
)

FIXTURES = Path(__file__).parent / "fixtures" / "phase6"


@cache
def raw(name: str) -> dict:
    with (FIXTURES / f"{name}.yaml").open(encoding="utf-8") as f:
        return yaml.safe_load(f)


class _Fixture(Schema):
    ids: dict[str, UUID] = Field(default_factory=dict)
    bases: dict[str, object] = Field(default_factory=dict)  # YAML anchors merged into cases


class _Case(Lenient):
    # The step that builds the rule this case replays; None for a case checked on load only.
    pending: str | None = None


class Refused(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# --- ownership.yaml: rules.household.ownership.validate / supersede (D157) ----------------


class ShareRow(Schema):
    owner: str  # a key of the case's owners
    share_numerator: int = Field(gt=0)
    share_denominator: int = Field(gt=0)
    reason: str | None = Field(default=None, max_length=500)


class CurrentRow(ShareRow):
    id: str
    superseded: bool = False  # superseded_by set by an earlier change


class OwnershipExpect(Schema):
    valid: bool | None = None
    error: RuleErrorExpect | None = None
    superseded: list[str] | None = None  # the current rows the new set replaces

    @model_validator(mode="after")
    def _one(self) -> Self:
        if (self.valid is None) == (self.error is None):
            raise ValueError("expect valid: true or an error")
        return self


def _validate(shares: list[ShareRow], owners: list[str]) -> None:
    if any(s.owner not in owners for s in shares):
        raise Refused(E.OWNERSHIP_OWNER_MISSING)
    if sum(Fraction(s.share_numerator, s.share_denominator) for s in shares) != 1:
        raise Refused(E.OWNERSHIP_SUM_NOT_ONE)


class OwnershipCase(_Case):
    owners: list[str] = Field(min_length=1)
    current: list[CurrentRow] = Field(default_factory=list)
    shares: list[ShareRow] = Field(min_length=1)
    expect: OwnershipExpect

    @model_validator(mode="after")
    def _recompute(self) -> Self:
        try:
            _validate(self.shares, self.owners)
            got: bool | str = True
        except Refused as refused:
            got = refused.code
        want = self.expect.valid if self.expect.error is None else self.expect.error.code
        if got != want:
            raise ValueError(f"{self.id}: validate gives {got}, the case says {want}")
        if self.expect.superseded is not None:
            current = [r.id for r in self.current if not r.superseded]
            if got is not True or current != self.expect.superseded:
                raise ValueError(f"{self.id}: the new set supersedes {current}")
        return self


class OwnershipFixture(_Fixture):
    cases: list[OwnershipCase] = Field(min_length=1)


# --- household_categories.yaml: rules/household/taxonomy (D159) ---------------------------


class CodeRow(Schema):
    category: AllocationCategory
    label: str | None = None  # where D159 names it
    group: HouseholdGroup
    relevance: Relevance
    treatment: TaxTreatment
    threshold: Decimal | None
    proposes: ProposedInput | None = None
    one_off: bool = False  # phase 9 D236


class HouseholdCategoriesFixture(_Fixture):
    codes: list[CodeRow] = Field(min_length=1)
    shared: list[AllocationCategory] = Field(min_length=1)

    @model_validator(mode="after")
    def _against_the_tables(self) -> Self:
        listed = [row.category for row in self.codes]
        if len(listed) != len(set(listed)):
            raise ValueError("a code is listed twice")
        # The completeness check: every private-only code, and nothing else.
        if set(listed) != set(PRIVATE_ONLY) or set(listed) != set(TAXONOMY):
            raise ValueError(f"listed codes differ: {set(listed) ^ set(TAXONOMY)}")
        for row in self.codes:
            table = TAXONOMY[row.category]
            got = (
                table.group,
                table.relevance,
                table.proposes,
                categories.tax_treatment(row.category),
                review.threshold(row.category),
                table.one_off,
            )
            want = (
                row.group,
                row.relevance,
                row.proposes,
                row.treatment,
                row.threshold,
                row.one_off,
            )
            if got != want:
                raise ValueError(f"{row.category}: the tables say {got}, the fixture {want}")
            if row.label is not None and categories.CATEGORY_LABEL[row.category] != row.label:
                raise ValueError(f"{row.category}: label {categories.CATEGORY_LABEL[row.category]}")
            # D159: a tax-relevant code never auto-confirms
            if row.relevance is Relevance.TAX and row.threshold is not None:
                raise ValueError(f"{row.category}: a tax-relevant code has a threshold")
        if set(self.shared) != set(SHARED):
            raise ValueError("the shared codes differ")
        private = allowed_categories(AccountPurpose.PRIVATE)
        rental = allowed_categories(AccountPurpose.RENTAL)
        if private != set(listed) | set(self.shared) or rental & set(listed):
            raise ValueError("allowed_categories disagrees with the fixture")
        return self


# --- fints_slots.yaml: rules.bank_sync.pin_variable, services.bank_sync (D163, D173) -------

_SLOT = re.compile(r"^[a-z][a-z0-9_]{0,31}$")  # the CredentialSlot pattern and the CHECK


def _pin_variable(slot: str) -> str | None:
    """None: the slot name is refused."""
    if not _SLOT.match(slot):
        return None
    return "HAUSBUCH_FINTS_PIN" if slot == PRIMARY_SLOT else f"HAUSBUCH_FINTS_PIN_{slot.upper()}"


class SlotCase(_Case):
    slot: str
    variable: str | None  # None: refused

    @model_validator(mode="after")
    def _recompute(self) -> Self:
        if _pin_variable(self.slot) != self.variable:
            raise ValueError(f"{self.id}: pin_variable gives {_pin_variable(self.slot)}")
        return self


class SyncSlotCase(_Case):
    """The sync's check before any dialog (services.bank_sync, step 3)."""

    slot: CredentialSlot
    secrets: list[CredentialSlot]  # the slots whose variable is set, names only
    expect_error: RuleErrorExpect | None = None
    names_variable: str | None = None  # what the card says to set

    @model_validator(mode="after")
    def _recompute(self) -> Self:
        missing = self.slot not in self.secrets
        if missing != (self.expect_error is not None):
            raise ValueError(f"{self.id}: a slot without its secret fails, only then")
        if missing and (
            self.expect_error.code != E.BANK_PIN_MISSING
            or self.names_variable != _pin_variable(self.slot)
        ):
            raise ValueError(f"{self.id}: bank.pin_missing naming {_pin_variable(self.slot)}")
        return self


class ApprovalTextCase(_Case):
    bank_name: str  # the BPD's bank name
    text: str | None  # None: the phase 5 card text, unchanged


class AutoSyncCase(_Case):
    bank_name: str
    # The connection's manual syncs, oldest first: did each need an approval?
    manual_syncs: list[bool]
    allowed: bool

    @model_validator(mode="after")
    def _recompute(self) -> Self:
        dkb = self.bank_name.upper().startswith("DKB")
        last_two = self.manual_syncs[-2:]
        allowed = (not dkb) or (len(last_two) == 2 and not any(last_two))
        if allowed != self.allowed:
            raise ValueError(f"{self.id}: auto_sync allowed is {allowed}")
        return self


class FintsSlotsFixture(_Fixture):
    slots: list[SlotCase] = Field(min_length=1)
    sync_checks: list[SyncSlotCase] = Field(min_length=1)
    approval_texts: list[ApprovalTextCase] = Field(min_length=1)
    auto_sync: list[AutoSyncCase] = Field(min_length=1)


# --- merchant_pattern.yaml: rules.matching.merchant_pattern (D160) ------------------------

_LOCATION = re.compile(r"//[^/]*/[A-Za-z]{2}\s*$")  # the trailing //<Ort>/<Land>
_DROPPED = re.compile(r"[0-9/.]")


def _cut(text: str) -> str:
    """D160 amended (4): the raw tokens up to the first per-purchase one (the fixture header's
    1a-1c), written once more."""
    out: list[str] = []
    tokens = text.split()
    merchant_named = False
    for n, tok in enumerate(tokens):
        digit = re.search(r"\d", tok) is not None
        if merchant_named and digit:
            break
        before, _, after = tok.partition("*")
        if re.search(r"\d", before) and re.search(r"[^\W\d_]", before):
            letters = re.split(r"\d", before, maxsplit=1)[0]
            if re.search(r"[^\W\d_]{4,}", letters):
                out.append(letters)
            break
        if "*" not in tok:
            out.append(tok)
            continue
        follows = after if after else (tokens[n + 1] if n + 1 < len(tokens) else "")
        if follows == "" or re.search(r"\d", follows.split("*")[0]):
            if before:
                out.append(before)
            break
        out.append(tok)
        merchant_named = True
    joined = " ".join(out)
    return joined if re.search(r"[^\W\d_]{4,}", joined) else text


def _merchant_pattern(name: str) -> str:
    text = _cut(_LOCATION.sub("", name)).upper()
    text = " ".join(_DROPPED.sub(" ", text).split())
    return "^" + re.escape(text).replace("\\ ", " ")


class MerchantCase(_Case):
    name: str
    pattern: str
    note: str | None = None

    @model_validator(mode="after")
    def _recompute(self) -> Self:
        if _merchant_pattern(self.name) != self.pattern:
            raise ValueError(f"{self.id}: the normalisation gives {_merchant_pattern(self.name)}")
        return self


class MerchantPatternFixture(_Fixture):
    cases: list[MerchantCase] = Field(min_length=10)


# --- payee_identity.yaml: rules.matching.payee, same_payee, shared_iban (D160 amended (4)) --
# Checked on load for shape only; tests/rules/test_payee_identity.py replays it on the code.


class PayeeLine(Schema):
    name: str
    purpose: str | None = None


class PayeePair(_Case):
    id: str
    a: PayeeLine
    b: PayeeLine
    same: bool | None
    today: bool | None = None  # what the code reads a `same: null` pair as
    note: str | None = None

    @model_validator(mode="after")
    def _either_has_today(self) -> Self:
        if (self.same is None) != (self.today is not None):
            raise ValueError(f"{self.id}: `today` is given exactly for a `same: null` pair")
        return self


class PayeeCase(_Case):
    id: str
    name: str
    purpose: str | None = None
    label: str | None
    name_pattern: str | None = None
    purpose_pattern: str | None = None
    unreadable: bool = False
    words: list[str] | None = None  # the payee's words, in order, when the case pins them

    @model_validator(mode="after")
    def _a_pattern_or_unreadable(self) -> Self:
        if self.unreadable == (self.name_pattern is not None):
            raise ValueError(f"{self.id}: a readable payee has a name pattern, else none")
        return self


class SharedIbanCase(_Case):
    id: str
    lines: list[PayeeLine] = Field(min_length=1)
    shared: bool


class PayeeStrength(_Case):
    id: str
    a: PayeeLine
    b: PayeeLine
    strength: Literal["strong", "weak"]  # review F2: identity_strength of the pair
    # same_payee of the pair, for an IBAN's lines: weak is one payee too, except a first word
    # that only starts the other's (review, 15 Nov 2026)
    one_payee: bool = True
    note: str | None = None


class RuleHitCase(_Case):
    """Phase 6 §19 (d), D496: the rule `learned_from` learns (payee's patterns) on `line`:
    strong (it books), weak (it proposes with a question) or None (no hit)."""

    id: str
    learned_from: PayeeLine
    line: PayeeLine
    hit: Literal["strong", "weak"] | None
    note: str | None = None


class PayeeIdentityFixture(_Fixture):
    same: list[PayeePair] = Field(min_length=10)
    different: list[PayeePair] = Field(min_length=5)
    either: list[PayeePair] = Field(default_factory=list)
    payees: list[PayeeCase] = Field(min_length=5)
    shared_ibans: list[SharedIbanCase] = Field(min_length=3)
    strengths: list[PayeeStrength] = Field(min_length=5)
    rule_hits: list[RuleHitCase] = Field(default_factory=list)

    @model_validator(mode="after")
    def _sections(self) -> Self:
        if any(p.same is not True for p in self.same):
            raise ValueError("every pair under `same` is same: true")
        if any(p.same is not False for p in self.different):
            raise ValueError("every pair under `different` is same: false")
        if any(p.same is not None for p in self.either):
            raise ValueError("every pair under `either` is same: null")
        return self


# --- matching_order.yaml: the matching order per account purpose (D158) -------------------

Stage = Literal[
    "rule", "owner_transfer", "rent", "loan", "hausgeld", "transfer", "document", "model"
]
# D158: the stages each purpose runs, in order. "model" is the household model on a private
# account (D168) and phase 2's categorisation on the rental one. Private since D160 amended
# (5) and its review fixes (15 Nov 2026): the transfer by an own IBAN and a bill the line pays
# (recorded or a property's) come before the learned rules.
STAGES: dict[AccountPurpose, tuple[Stage, ...]] = {
    AccountPurpose.RENTAL: (
        "rule",
        "owner_transfer",
        "rent",
        "loan",
        "hausgeld",
        "document",
        "model",
    ),
    AccountPurpose.PRIVATE: ("transfer", "document", "rule", "model"),
}
TENANT_QUESTION = "Diese Zahlung kommt von einem Mieter: gehört sie zum Mietobjekt?"
LENDER_QUESTION = "Diese Zahlung geht an die Bank des Darlehens: gehört sie zum Mietobjekt?"


class OrderExpect(Schema):
    outcome: Literal["booked", "review"]
    by: Stage | None = None  # the stage that booked it
    allocations: list[AllocationDraft] | None = None
    question: str | None = None
    error: RuleErrorExpect | None = None  # the card's code
    offered: list[AllocationCategory] | None = None  # the answers the card offers


class MatchingOrderCase(_Case):
    purpose: AccountPurpose
    ai_private_accounts: bool = False  # the switch of D168
    rules: list[str] = Field(default_factory=list)  # names of the fixture's rules
    transaction: MatchTransaction | None = None
    # A rental-account case replayed from phase 2 matchers.yaml by its id: the same
    # transaction and the same expectation, the order unchanged.
    replay: str | None = None
    expect: OrderExpect | None = None

    @model_validator(mode="after")
    def _shape(self) -> Self:
        if (self.replay is None) == (self.transaction is None):
            raise ValueError(f"{self.id}: a transaction or a replay")
        if self.replay is not None and self.purpose is not AccountPurpose.RENTAL:
            raise ValueError(f"{self.id}: only the rental account replays phase 2")
        if self.replay is None and self.expect is None:
            raise ValueError(f"{self.id}: expect")
        e = self.expect
        if e is not None:
            if e.by is not None and e.by not in STAGES[self.purpose]:
                raise ValueError(f"{self.id}: {e.by} does not run on a {self.purpose} account")
            if (e.outcome == "booked") != (e.by is not None):
                raise ValueError(f"{self.id}: a booked line names its stage, only then")
            if e.allocations is not None and self.transaction is not None:
                total = sum((a.amount for a in e.allocations), Decimal("0"))
                if total != self.transaction.amount:
                    raise ValueError(f"{self.id}: the allocations sum to the amount")
            allowed = allowed_categories(self.purpose)
            for category in [a.category for a in e.allocations or []] + (e.offered or []):
                if category not in allowed:
                    raise ValueError(f"{self.id}: {category} not allowed on {self.purpose}")
        return self


class MatchingOrderFixture(_Fixture):
    context: MatchContext
    rules: dict[str, MatchingRule] = Field(default_factory=dict)
    cases: list[MatchingOrderCase] = Field(min_length=1)

    @model_validator(mode="after")
    def _references(self) -> Self:
        replayed = {c.id: c for c in phase2.load("matchers").cases}
        for case in self.cases:
            for name in case.rules:
                if name not in self.rules:
                    raise ValueError(f"{case.id}: unknown rule {name}")
            if case.replay is not None and (
                case.replay not in replayed or replayed[case.replay].expect is None
            ):
                raise ValueError(f"{case.id}: {case.replay} is no booked phase 2 case")
        return self


# --- transfers.yaml: rules.matching.match_transfer, services.transfers.relink (D162) -------

WINDOW_BANKING_DAYS = 3


def _add_banking_days(day: date, n: int) -> date:
    """Mon-Fri; no holidays (step 0 reading: the fixture's dates avoid them)."""
    while n:
        day += timedelta(days=1)
        if day.weekday() < 5:
            n -= 1
    return day


class TransferAccount(Schema):
    id: UUID
    kind: AccountKind
    purpose: AccountPurpose
    iban_hmac: str | None = Field(default=None, pattern=HMAC_PATTERN)


class LegRow(Schema):
    """A leg as the fixture states it; `account` is a key of the fixture's accounts."""

    id: UUID
    account: str
    source: TransferLegSource = TransferLegSource.TRANSACTION
    booked_on: date
    amount: Money
    fee_eur: Money | None = None
    counterparty_iban_hmac: str | None = Field(default=None, pattern=HMAC_PATTERN)
    # A depot or exchange leg's category from its booking text or type (D165 (1), D166),
    # not from an IBAN.
    booked_as: AllocationCategory | None = None
    note: str | None = None


class LinkExpect(Schema):
    out_leg: UUID
    in_leg: UUID
    kind: TransferLinkKind
    # D162 amended 15 Nov 2026: what the exchange kept of a bank deposit without a fee row.
    deposit_fee: Money | None = None


class TransferExpect(Schema):
    category: AllocationCategory | None  # None: not a transfer by IBAN or type
    confidence: Decimal | None = None
    link: LinkExpect | None = None  # written by the matcher (matched_by = matcher)
    proposed_link: LinkExpect | None = None  # proposed for review, never auto
    card: RuleErrorExpect | None = None
    candidates: list[UUID] = Field(default_factory=list)  # transfer.ambiguous lists them


_TRANSFER_CODES = {
    (AccountPurpose.PRIVATE, False): AllocationCategory.INTERNAL_TRANSFER_OUT,
    (AccountPurpose.PRIVATE, True): AllocationCategory.INTERNAL_TRANSFER_IN,
    (AccountPurpose.RENTAL, False): AllocationCategory.OWNER_TRANSFER_OUT,
    (AccountPurpose.RENTAL, True): AllocationCategory.OWNER_TRANSFER_IN,
}
_TRANSFER_CATEGORIES = set(_TRANSFER_CODES.values())


def _link_kind(a: TransferAccount, b: TransferAccount) -> TransferLinkKind:
    kinds = {a.kind, b.kind}
    if AccountKind.EXCHANGE in kinds:
        return TransferLinkKind.EXCHANGE_EUR
    if AccountKind.DEPOT in kinds:
        return TransferLinkKind.DEPOT_CASH
    return TransferLinkKind.BANK


def _sub_banking_days(day: date, n: int) -> date:
    while n:
        day -= timedelta(days=1)
        if day.weekday() < 5:
            n -= 1
    return day


EXCHANGE_DEPOSIT_GAP = Decimal("2.00")


def leg_account_iban(row: LegRow, accounts: dict[str, TransferAccount]) -> str | None:
    """The account IBAN a leg carries: its account's, except an exchange's withdrawal (D162
    amended 15 Nov 2026: an exchange's IBAN is the one deposits are paid to, so only its
    deposit legs carry it; its payouts come from elsewhere)."""
    account = accounts[row.account]
    if account.kind is AccountKind.EXCHANGE and row.amount < 0:
        return None
    return account.iban_hmac


def _deposit_gap(out: LegRow, in_: LegRow, accounts: dict[str, TransferAccount]) -> Decimal | None:
    """D162 amended 15 Nov 2026: a private bank line's deposit the exchange credited short by
    more than 0 and at most 2.00 €, neither side recording a fee."""
    paying, credited = accounts[out.account], accounts[in_.account]
    if out.source is not TransferLegSource.TRANSACTION or paying.kind is AccountKind.EXCHANGE:
        return None
    if paying.purpose is not AccountPurpose.PRIVATE or credited.kind is not AccountKind.EXCHANGE:
        return None
    if out.fee_eur or in_.fee_eur:
        return None
    gap = -out.amount - in_.amount
    return gap if Decimal("0") < gap <= EXCHANGE_DEPOSIT_GAP else None


def _tied(out: LegRow, in_: LegRow, accounts: dict[str, TransferAccount]) -> bool:
    """D162 amended 15 Nov 2026: one leg names the other's account by its IBAN."""
    out_iban, in_iban = leg_account_iban(out, accounts), leg_account_iban(in_, accounts)
    return (out.counterparty_iban_hmac is not None and out.counterparty_iban_hmac == in_iban) or (
        in_.counterparty_iban_hmac is not None and in_.counterparty_iban_hmac == out_iban
    )


def _fits(
    out: LegRow,
    in_: LegRow,
    accounts: dict[str, TransferAccount],
    *,
    exact: bool,
    gap: bool = False,
) -> bool:
    # D162 amended 15 Nov 2026: tied by an own IBAN, the in-leg may be booked up to three
    # banking days before the out-leg (a depot credits a direct debit before the bank books it);
    # a credit card's leg too since D162 amended (5) (an issuer credits a payment the day before
    # the bank books the debit to the card's payment IBAN).
    earliest = (
        _sub_banking_days(out.booked_on, WINDOW_BANKING_DAYS)
        if _tied(out, in_, accounts)
        else out.booked_on
    )
    if not earliest <= in_.booked_on <= _add_banking_days(out.booked_on, WINDOW_BANKING_DAYS):
        return False
    if gap and _deposit_gap(out, in_, accounts) is not None:
        return True
    kept = -out.amount - in_.amount  # what the exchange kept
    exchange = AccountKind.EXCHANGE in {accounts[out.account].kind, accounts[in_.account].kind}
    if exact or not exchange:
        return kept == 0
    fee = (out.fee_eur or Decimal("0")) + (in_.fee_eur or Decimal("0"))
    return Decimal("0") <= kept <= fee


class TransferCase(_Case):
    leg: LegRow
    open_legs: list[LegRow] = Field(default_factory=list)
    today: date
    relink: bool = False  # run by services.transfers.relink after an import
    expect: TransferExpect


class TransfersFixture(_Fixture):
    accounts: dict[str, TransferAccount]
    cases: list[TransferCase] = Field(min_length=10)

    @model_validator(mode="after")
    def _recompute(self) -> Self:
        for case in self.cases:
            got = self._expect(case)
            if got != case.expect:
                raise ValueError(f"{case.id}: the transfer rule gives {got}")
        return self

    def _expect(self, case: TransferCase) -> TransferExpect:
        accounts = self.accounts
        leg = case.leg
        own = accounts[leg.account]
        by_iban = {
            a.iban_hmac: key
            for key, a in accounts.items()
            if a.iban_hmac is not None and key != leg.account
        }
        credit = leg.amount > 0
        other = [o for o in case.open_legs if o.account != leg.account and (o.amount > 0) != credit]
        if leg.counterparty_iban_hmac in by_iban:
            category = _TRANSFER_CODES[(own.purpose, credit)]
            other = [
                o for o in other if leg_account_iban(o, accounts) == leg.counterparty_iban_hmac
            ]
        elif leg.booked_as in _TRANSFER_CATEGORIES:
            category = leg.booked_as
        else:
            # D162: no own IBAN; an exchange or depot EUR movement that fits exactly is
            # proposed for review, never linked.
            fitting = [
                o
                for o in other
                if accounts[o.account].kind in (AccountKind.EXCHANGE, AccountKind.DEPOT)
                and _fits(*self._ordered(leg, o), accounts, exact=True, gap=True)
            ]
            proposed = self._link(leg, fitting[0]) if len(fitting) == 1 else None
            return TransferExpect(category=None, proposed_link=proposed)
        # D162 amended 15 Nov 2026: a deposit credited short without a fee row is linked only
        # when the two legs are tied by the exchange's deposit IBAN; otherwise proposed.
        fitting = [
            o
            for o in other
            if _fits(*self._ordered(leg, o), accounts, exact=False)
            or (
                _tied(*self._ordered(leg, o), accounts)
                and _fits(*self._ordered(leg, o), accounts, exact=False, gap=True)
            )
        ]
        result = TransferExpect(category=category, confidence=Decimal("1.000"))
        if len(fitting) == 1:
            return result.model_copy(update={"link": self._link(leg, fitting[0])})
        if len(fitting) > 1:
            paired = self._twin_pair(case, leg, fitting)
            if paired is not None:
                return result.model_copy(update={"link": self._link(leg, paired)})
            return result.model_copy(
                update={
                    "card": RuleErrorExpect(code=E.TRANSFER_AMBIGUOUS),
                    "candidates": [o.id for o in fitting],
                }
            )
        short = [o for o in other if _fits(*self._ordered(leg, o), accounts, exact=False, gap=True)]
        if len(short) == 1:
            result = result.model_copy(update={"proposed_link": self._link(leg, short[0])})
        if case.today > _add_banking_days(leg.booked_on, WINDOW_BANKING_DAYS):
            return result.model_copy(
                update={"card": RuleErrorExpect(code=E.TRANSFER_UNMATCHED_LEG)}
            )
        return result

    @staticmethod
    def _ordered(a: LegRow, b: LegRow) -> tuple[LegRow, LegRow]:
        return (a, b) if a.amount < 0 else (b, a)

    def _twin_pair(self, case: TransferCase, leg: LegRow, fitting: list[LegRow]) -> LegRow | None:
        """Phase 10 §7.47 1 (D634): several fitting legs that form a complete block with the
        leg's twins on its own account (one account each side, the leg's amount reversed to the
        cent, the same source, IBANs and category; as many twins fitting any candidate as
        candidates; each twin's and each candidate's fits are exactly the other side) pair by
        date order, the k-th earliest with the k-th earliest (ties by id); None otherwise."""
        accounts = self.accounts

        def same(o: LegRow) -> tuple:
            return (o.source, o.account, o.amount, o.counterparty_iban_hmac, o.booked_as)

        def fit(a: LegRow, b: LegRow) -> bool:
            if a.account == b.account or (a.amount > 0) == (b.amount > 0):
                return False
            return _fits(*self._ordered(a, b), accounts, exact=True)

        first = fitting[0]
        if first.amount != -leg.amount or any(same(o) != same(first) for o in fitting):
            return None
        every = [leg, *(o for o in case.open_legs if o.id != leg.id)]
        ids = {o.id for o in fitting}
        twins = [o for o in every if same(o) == same(leg) and any(fit(o, c) for c in fitting)]
        if len(twins) != len(fitting) or leg not in twins:
            return None
        twin_ids = {o.id for o in twins}
        if any({c.id for c in every if fit(x, c)} != ids for x in twins):
            return None
        if any({x.id for x in every if fit(x, c)} != twin_ids for c in fitting):
            return None
        order = sorted(twins, key=lambda o: (o.booked_on, o.id))
        partners = sorted(fitting, key=lambda o: (o.booked_on, o.id))
        return partners[order.index(leg)]

    def _link(self, a: LegRow, b: LegRow) -> LinkExpect:
        out, in_ = self._ordered(a, b)
        kind = _link_kind(self.accounts[out.account], self.accounts[in_.account])
        return LinkExpect(
            out_leg=out.id,
            in_leg=in_.id,
            kind=kind,
            deposit_fee=_deposit_gap(out, in_, self.accounts),
        )


# --- private_cost_link.yaml: D161's three paths and D159's per-purpose category set --------


class PrivateCostRow(Schema):
    """A phase 3 private_cost tax input of the property (only the fields the cases read)."""

    id: UUID
    document_id: UUID | None = None
    category: AllocationCategory
    amount: Money


class Booking(Schema):
    """What the user, a matcher or the model books on the line."""

    by: Literal["document_match", "user", "model", "relink"]
    category: AllocationCategory
    property_id: UUID | None = None
    document_id: UUID | None = None


class ProposedRow(Schema):
    """D161 (2): the private_cost row proposed from the bill's parts and the line."""

    document_id: UUID
    category: AllocationCategory
    amount: Money
    tax_year: int


class DraftCount(Schema):
    """What the Anlage V counts for the bill: one source, once. line: the line's allocation
    (by the transaction's id); tax_input: the private_cost row."""

    source: Literal["line", "tax_input"]
    id: UUID


class LinkExpectPC(Schema):
    allocation: Booking | None = None  # what the line is booked as (None: refused)
    status: Literal["confirmed", "proposed"] | None = None
    error: RuleErrorExpect | None = None
    counted: list[DraftCount] | None = None  # None: not asserted here (see draft_case)
    proof_of: UUID | None = None  # the private_cost row the line proves
    proposes: ProposedRow | None = None
    todos: list[str] = Field(default_factory=list)  # warning codes or the to-do's label


class PrivateCostLinkCase(_Case):
    purpose: AccountPurpose
    line: MatchTransaction | None = None
    private_cost_rows: list[PrivateCostRow] = Field(default_factory=list)
    booking: Booking | None = None
    # The Anlage V draft of this path, a case of phase 3 anlage_v_2026.yaml by its id.
    draft_case: str | None = None
    expect: LinkExpectPC

    @model_validator(mode="after")
    def _recompute(self) -> Self:
        if self.booking is not None:
            allowed = self.booking.category in allowed_categories(self.purpose)
            refused = self.expect.error is not None
            if allowed == refused:
                raise ValueError(f"{self.id}: allowed_categories({self.purpose}) says {allowed}")
            if refused and self.expect.error.code != E.ALLOCATION_CATEGORY_NOT_FOR_ACCOUNT:
                raise ValueError(f"{self.id}: refused with allocation.category_not_for_account")
            if refused == (self.expect.allocation is not None):
                raise ValueError(f"{self.id}: a refused booking books nothing, only then")
        counted = self.expect.counted or []
        if len({c.id for c in counted}) != len(counted):
            raise ValueError(f"{self.id}: a bill is counted once")
        return self


class PrivateCostLinkFixture(_Fixture):
    context: MatchContext
    cases: list[PrivateCostLinkCase] = Field(min_length=1)

    @model_validator(mode="after")
    def _draft_cases(self) -> Self:
        drafts = {c.id for c in phase3.load("anlage_v_2026").cases}
        for case in self.cases:
            if case.draft_case is not None and case.draft_case not in drafts:
                raise ValueError(f"{case.id}: no draft case {case.draft_case}")
        return self


# --- depot_lines.yaml: rules.depot.categorise (D165 (1)) ------------------------------------


def _depot_category(booking_text: str) -> AllocationCategory:
    for pattern, category in depot.BOOKING_PATTERNS:
        if pattern.search(booking_text):
            return category
    return AllocationCategory.UNCATEGORIZED


class DepotLineCase(_Case):
    booking_text: str = Field(min_length=1)
    expect: AllocationCategory

    @model_validator(mode="after")
    def _recomputed(self) -> Self:
        if _depot_category(self.booking_text) is not self.expect:
            raise ValueError(
                f"{self.id}: BOOKING_PATTERNS gives {_depot_category(self.booking_text)}"
            )
        return self


class DepotLinesFixture(_Fixture):
    cases: list[DepotLineCase] = Field(min_length=1)


# --- depot_statement_trades.yaml: rules.depot.statement_trade, statement_window,
# statement_booked (D292 (1), (2)) -----------------------------------------------------------


class StatementTradeExpect(Schema):
    kind: MovementKind
    isin: str
    units: Quantity
    tax_withheld: Decimal | None = None


class StatementLineCase(_Case):
    category: AllocationCategory
    amount: Money
    raw: dict[str, str]
    expect: StatementTradeExpect | None


class StatementWindowCase(_Case):
    trade_on: date
    line_on: date
    expect: bool


class StatementReportTrade(Schema):
    isin: str
    trade_date: date
    units: Quantity


class StatementBookedRow(Schema):
    isin: str
    units: Quantity
    value_date: date


class StatementReportCase(_Case):
    trade: StatementReportTrade
    booked: list[StatementBookedRow]
    expect: bool


class StatementTransitCase(_Case):
    paid_on: date
    opened_on: date
    through: date
    receiver_history: date | None
    linked: bool = False
    expect: bool


class StatementTransitCardCase(_Case):
    card_balance: Money | None
    amounts: list[Money] = Field(min_length=1)
    expect: list[Money]

    @model_validator(mode="after")
    def _one_per_amount(self) -> Self:
        if len(self.expect) != len(self.amounts):
            raise ValueError(f"{self.id}: one expected figure per amount")
        return self


class StatementTwinCase(_Case):
    line_reference: str | None
    line_on: date
    other_reference: str | None
    trade_on: date
    expect: bool


class DepotStatementTradesFixture(_Fixture):
    lines: list[StatementLineCase] = Field(min_length=5)
    windows: list[StatementWindowCase] = Field(min_length=3)
    report_trades: list[StatementReportCase] = Field(min_length=3)
    transit: list[StatementTransitCase] = Field(min_length=3)
    transit_to_card: list[StatementTransitCardCase] = Field(min_length=3)
    twins: list[StatementTwinCase] = Field(min_length=4)


# --- holdings_reconcile.yaml: rules.depot.reconcile_holdings (§7) ---------------------------


class DeclaredPosition(Schema):
    asset: str
    units: NonNegativeQuantity
    value_eur: Money


class HeldMovement(Schema):
    asset: str
    quantity: Quantity
    occurred_on: date
    external_ref: str | None = None
    status: MovementStatus = MovementStatus.CONFIRMED


class ReportTrade(Schema):
    asset: str
    reference: str


class PositionExpect(Schema):
    asset: str
    listed: bool = True  # False: held by the movements, absent from the report (0 by omission)
    reconciled: bool
    difference_units: Quantity
    price_stored: bool
    error: str | None = None
    missing_references: list[str] | None = None


class HoldingsExpect(Schema):
    reconciled_through: date | None
    positions: list[PositionExpect]


class HoldingsCase(_Case):
    as_of: date
    declared: list[DeclaredPosition] = Field(min_length=1)
    movements: list[HeldMovement]
    report_trades: list[ReportTrade]
    expect: HoldingsExpect

    def recompute(self) -> HoldingsExpect:
        present = {m.external_ref for m in self.movements if m.external_ref}

        def held(asset: str) -> Decimal:
            return sum(
                (
                    m.quantity
                    for m in self.movements
                    if m.asset == asset
                    and m.status is MovementStatus.CONFIRMED
                    and m.occurred_on <= self.as_of
                ),
                Decimal(0),
            )

        declared = {p.asset for p in self.declared}
        listed = [(p.asset, p.units, True) for p in self.declared]
        unlisted = [
            (asset, Decimal(0), False)
            for asset in dict.fromkeys(m.asset for m in self.movements)
            if asset not in declared and held(asset) != 0
        ]
        positions = []
        for asset, units, is_listed in listed + unlisted:
            difference = units - held(asset)
            reconciled = abs(difference) <= depot.UNITS_TOLERANCE
            missing = [
                t.reference
                for t in self.report_trades
                if t.asset == asset and t.reference not in present
            ]
            positions.append(
                PositionExpect(
                    asset=asset,
                    listed=is_listed,
                    reconciled=reconciled,
                    difference_units=difference,
                    price_stored=reconciled and units > 0,
                    error=None if reconciled else E.DEPOT_HOLDINGS_MISMATCH,
                    missing_references=None if reconciled else missing,
                )
            )
        through = self.as_of if all(p.reconciled for p in positions) else None
        return HoldingsExpect(reconciled_through=through, positions=positions)

    @model_validator(mode="after")
    def _recomputed(self) -> Self:
        if self.recompute() != self.expect:
            raise ValueError(f"{self.id}: the reconciliation gives {self.recompute()}")
        return self


class HoldingsFixture(_Fixture):
    assets: dict[str, Isin]
    cases: list[HoldingsCase] = Field(min_length=1)

    @model_validator(mode="after")
    def _known_assets(self) -> Self:
        for case in self.cases:
            named = {p.asset for p in case.declared} | {m.asset for m in case.movements}
            if named - set(self.assets):
                raise ValueError(f"{case.id}: unknown assets {sorted(named - set(self.assets))}")
        return self


# --- quirion_documents.yaml: parse_lines for the depot kinds and the proposals (D165) --------


class ProposedMovement(Schema):
    kind: MovementKind
    isin: Isin
    quantity: Quantity
    eur_amount: Money | None = None
    fee_eur: Money | None = None
    tax_withheld_eur: Money | None = None
    occurred_on: date
    external_ref: str | None = None


class ProposedHolding(Schema):
    isin: Isin
    as_of: date
    declared_units: NonNegativeQuantity
    declared_value_eur: Money


class ProposedTrade(Schema):
    isin: Isin
    trade_date: date
    units: Quantity
    amount: Money
    reference: str


class DepotProposals(Schema):
    movements: list[ProposedMovement] = Field(default_factory=list)
    holdings: list[ProposedHolding] = Field(default_factory=list)
    trades: list[ProposedTrade] = Field(default_factory=list)


def _german(text: str) -> Decimal:
    return Decimal(text.strip().replace(".", "").replace(",", "."))


def _german_date(text: str) -> date:
    day, month, year = text.strip().split(".")
    return date(int(year), int(month), int(day))


_CENT = Decimal("0.01")


class QuirionCase(phase2.ParseCase):
    pending: str | None = None  # the proposals' step
    parse_pending: str | None = None  # a parse that needs a later step (the scrub)
    proposes: DepotProposals | None = None

    def _value(self, field: str):
        return self.expect[field].value if field in self.expect else None

    def _decimal(self, field: str) -> Decimal | None:
        value = self._value(field)
        return None if value is None else Decimal(str(value))

    def recompute(self) -> DepotProposals | None:
        v, d = self._value, self._decimal
        if self.kind == "trade_confirmation" and "side" in self.expect:
            gross, fees, taxes, net = (
                d(f) for f in ("gross_amount", "fees", "taxes", "net_amount")
            )
            buy = v("side") == "Kauf"
            if net != (gross + fees + taxes if buy else gross - fees - taxes):
                raise ValueError(f"{self.id}: net amount does not follow gross, fees and taxes")
            units = d("units")
            return DepotProposals(
                movements=[
                    ProposedMovement(
                        kind=MovementKind.ACQUISITION if buy else MovementKind.DISPOSAL,
                        isin=v("isin"),
                        quantity=units if buy else -units,
                        eur_amount=-net if buy else net,
                        fee_eur=fees,
                        tax_withheld_eur=taxes,
                        occurred_on=date.fromisoformat(v("trade_date")),
                        external_ref=v("order_reference"),
                    )
                ]
            )
        if self.kind == "distribution_note":
            gross, held, german, net = (
                d(f) for f in ("gross_amount", "withholding_tax", "german_taxes", "net_amount")
            )
            if net != gross - held - german:
                raise ValueError(f"{self.id}: net = gross − both taxes")
            if (d("units") * d("gross_per_unit")).quantize(_CENT) != gross:
                raise ValueError(f"{self.id}: gross = units × gross per unit")
            gross_eur, taxes_eur, net_eur = (
                d(f) for f in ("gross_amount_eur", "german_taxes_eur", "net_amount_eur")
            )
            if abs(gross_eur - taxes_eur - net_eur) > _CENT * 3:
                raise ValueError(f"{self.id}: the euro net is not the euro gross − taxes")
            return DepotProposals(
                movements=[
                    ProposedMovement(
                        kind=MovementKind.DISTRIBUTION,
                        isin=v("isin"),
                        quantity=Decimal(0),
                        eur_amount=gross_eur,
                        tax_withheld_eur=gross_eur - net_eur,
                        occurred_on=date.fromisoformat(v("payment_date")),
                    )
                ]
            )
        if self.kind == "depot_report":
            as_of = date.fromisoformat(v("report_date"))
            holdings = []
            for item in v("positions"):
                isin, _name, units, price, value, _currency = item.split(" | ")
                if (_german(units) * _german(price)).quantize(_CENT) != _german(value):
                    raise ValueError(f"{self.id}: {isin} value = units × price")
                holdings.append(
                    ProposedHolding(
                        isin=isin,
                        as_of=as_of,
                        declared_units=_german(units),
                        declared_value_eur=_german(value),
                    )
                )
            trades = []
            for item in v("trades"):
                isin, day, units, amount, reference = item.split(" | ")
                trades.append(
                    ProposedTrade(
                        isin=isin,
                        trade_date=_german_date(day),
                        units=_german(units),
                        amount=_german(amount),
                        reference=reference,
                    )
                )
            return DepotProposals(holdings=holdings, trades=trades)
        if self.kind == "securities_transfer" and "positions" in self.expect:
            inward = v("direction") == "Einbuchung"
            movements = []
            for item in v("positions"):
                isin, _name, units = item.split(" | ")
                movements.append(
                    ProposedMovement(
                        kind=MovementKind.INTERNAL_TRANSFER_IN
                        if inward
                        else MovementKind.INTERNAL_TRANSFER_OUT,
                        isin=isin,
                        quantity=_german(units) if inward else -_german(units),
                        occurred_on=date.fromisoformat(v("transfer_date")),
                        external_ref=v("reference"),
                    )
                )
            return DepotProposals(movements=movements)
        return None

    @model_validator(mode="after")
    def _recomputed(self) -> Self:
        if self.recompute() != self.proposes:
            raise ValueError(f"{self.id}: the proposals recompute to {self.recompute()}")
        return self


class QuirionFixture(Schema):
    cases: list[QuirionCase] = Field(min_length=1)


# --- bison_csv.yaml: rules.exchange.classify / movement_hash, the typed balance (D166) -------

_INWARD = {
    MovementKind.ACQUISITION,
    MovementKind.INTERNAL_TRANSFER_IN,
    MovementKind.STAKING_REWARD,
    MovementKind.CASHBACK_REWARD,
    MovementKind.UNCATEGORIZED,
}
_TRADE = {MovementKind.ACQUISITION, MovementKind.DISPOSAL}


def _exchange_kind(line: MovementLine) -> tuple[MovementKind, MovementStatus]:
    kind, eur = line.type.casefold(), line.asset == "EUR"
    confirmed, proposed = MovementStatus.CONFIRMED, MovementStatus.PROPOSED
    if kind == "buy":
        return MovementKind.ACQUISITION, confirmed
    if kind == "sell":
        return MovementKind.DISPOSAL, confirmed
    if kind == "deposit":
        return (
            (MovementKind.INTERNAL_TRANSFER_IN, confirmed)
            if eur
            else (MovementKind.CASHBACK_REWARD, proposed)
        )
    if kind in ("withdraw", "withdrawal"):  # the real export writes Withdraw (D166 amended)
        return MovementKind.INTERNAL_TRANSFER_OUT, confirmed if eur else proposed
    if kind.startswith(("staking", "reward")):
        return MovementKind.STAKING_REWARD, confirmed
    return MovementKind.UNCATEGORIZED, proposed


class ExpectedMovement(Schema):
    row: int = Field(ge=0)
    kind: MovementKind
    status: MovementStatus
    quantity: Quantity
    eur_amount: Money | None = None
    fee_eur: Money | None = None
    fee_quantity: NonNegativeQuantity | None = None
    external_ref: str | None = None
    network: str | None = None
    tx_hash: str | None = None
    question: str | None = None
    position: int | None = Field(default=None, ge=0)  # among identical rows without an id


class AssetBalanceExpect(Schema):
    asset: AssetSymbol
    reconciled: bool
    difference_units: Quantity
    error: str | None = None


class ExchangeExpect(Schema):
    rows_new: int = Field(ge=0)
    rows_skipped: int = Field(ge=0)
    movements: list[ExpectedMovement]
    status: ImportStatus | None = None  # with `typed`
    assets: list[AssetBalanceExpect] | None = None


class ExchangeCase(_Case):
    rows: list[MovementLine] = Field(min_length=1)
    stored_refs: list[str] = Field(default_factory=list)
    held_before: dict[AssetSymbol, Quantity] = Field(default_factory=dict)
    typed: dict[AssetSymbol, NonNegativeQuantity] | None = None
    expect: ExchangeExpect

    def recompute(self) -> ExchangeExpect:
        seen, identical = set(self.stored_refs), {}
        movements, skipped = [], 0
        for index, line in enumerate(self.rows):
            if line.external_ref is not None:
                if line.external_ref in seen:
                    skipped += 1
                    continue
                seen.add(line.external_ref)
                position = None
            else:
                key = line.model_dump_json()
                position = identical.get(key, 0)
                identical[key] = position + 1
            kind, status = _exchange_kind(line)
            sign = 1 if kind in _INWARD else -1
            eur = line.quantity * sign if line.asset == "EUR" else line.eur_amount
            if eur is not None and kind is MovementKind.ACQUISITION:
                eur = -eur
            movements.append(
                ExpectedMovement(
                    row=index,
                    kind=kind,
                    status=status,
                    quantity=line.quantity * sign,
                    eur_amount=eur,
                    fee_eur=line.fee_eur,
                    fee_quantity=line.fee_quantity,
                    external_ref=line.external_ref,
                    network=line.network,
                    tx_hash=line.tx_hash,
                    question=(
                        E.EXCHANGE_DEPOSIT_QUESTION
                        if kind is MovementKind.CASHBACK_REWARD
                        else None
                    ),
                    position=position,
                )
            )
        result = ExchangeExpect(rows_new=len(movements), rows_skipped=skipped, movements=movements)
        if self.typed is None:
            return result
        assets = []
        for asset, units in self.typed.items():
            held = self.held_before.get(asset, Decimal(0)) + sum(
                (m.quantity for m in movements if self.rows[m.row].asset == asset), Decimal(0)
            )
            if asset == "EUR":  # a trade's EUR leg is its eur_amount (D166 amended, D178 (6))
                held += sum(
                    (m.eur_amount for m in movements if m.kind in _TRADE and m.eur_amount),
                    Decimal(0),
                )
            difference = units - held
            assets.append(
                AssetBalanceExpect(
                    asset=asset,
                    reconciled=difference == 0,
                    difference_units=difference,
                    error=None if difference == 0 else E.EXCHANGE_UNRECONCILED,
                )
            )
        reconciled = all(a.reconciled for a in assets)
        return result.model_copy(
            update={
                "status": ImportStatus.RECONCILED if reconciled else ImportStatus.UNRECONCILED,
                "assets": assets,
            }
        )

    @model_validator(mode="after")
    def _recomputed(self) -> Self:
        if self.recompute() != self.expect:
            raise ValueError(f"{self.id}: the import gives {self.recompute()}")
        return self


class ExchangeParseExpect(Schema):
    lines: list[MovementLine] = Field(min_length=1)


class ExchangeParseCase(Lenient):
    """An export's text and what the parser reads from it (services/exchange/*_csv.parse);
    `wrap` replays the same text inside a ZIP, behind a BOM or with CRLF line ends."""

    text: str = Field(min_length=1)
    wrap: list[Literal["zip", "bom", "crlf"]] = Field(default_factory=list)
    expect: ExchangeParseExpect | None = None
    error: str | None = None

    @model_validator(mode="after")
    def _one_outcome(self) -> Self:
        if (self.expect is None) == (self.error is None):
            raise ValueError(f"{self.id}: exactly one of expect/error")
        if self.error is not None and not self.error.startswith("exchange."):
            raise ValueError(f"{self.id}: errors are exchange.* codes")
        return self


class ExchangeFixture(_Fixture):
    parse_cases: list[ExchangeParseCase] = Field(default_factory=list)
    cases: list[ExchangeCase] = Field(min_length=1)


# --- binance_csv.yaml: services.exchange.binance_csv and its import (D178) ------------------


class BinanceMovementExpect(Schema):
    occurred_at: datetime
    asset: AssetSymbol
    kind: MovementKind
    status: MovementStatus
    quantity: Quantity
    eur_amount: Money | None = None
    fee_quantity: NonNegativeQuantity | None = None
    network: str | None = None
    tx_hash: str | None = None
    external_ref: str | None = None
    question: str | None = None
    position: int | None = Field(default=None, ge=0)  # among identical rows, where it matters


class BinanceExpect(Schema):
    rows_total: int = Field(ge=0)
    rows_new: int = Field(ge=0)
    rows_skipped: int = Field(ge=0)
    superseded: int = Field(default=0, ge=0)  # withdrawals completed by a later history
    movements: list[BinanceMovementExpect]
    todo: str | None = None  # exchange.withdrawal_history_missing
    status: ImportStatus | None = None  # with `typed`
    assets: list[AssetBalanceExpect] | None = None


def _binance_rows(text: str | None) -> list[dict[str, str]]:
    if text is None:
        return []
    rows = list(csv.DictReader(io.StringIO(text)))
    return rows if rows and "Change" in rows[0] else []


class BinanceCase(_Case):
    transactions: str = Field(min_length=1)
    withdrawals: str | None = None
    withdrawals_later: bool = False
    stored: str | None = None
    typed: dict[AssetSymbol, NonNegativeQuantity] | None = None
    expect: BinanceExpect | None = None
    error: str | None = None

    def positions(self) -> dict[str, Decimal]:
        """D178 (6): Σ movements per coin; EUR adds Σ eur_amount of the trade legs."""
        held: dict[str, Decimal] = {}
        for m in self.expect.movements:
            held[m.asset] = held.get(m.asset, Decimal(0)) + m.quantity
            if m.kind in _TRADE and m.eur_amount is not None:
                held["EUR"] = held.get("EUR", Decimal(0)) + m.eur_amount
        return held

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if (self.expect is None) == (self.error is None):
            raise ValueError(f"{self.id}: exactly one of expect/error")
        if self.error is not None:
            if not self.error.startswith("exchange."):
                raise ValueError(f"{self.id}: errors are exchange.* codes")
            return self
        expect, moves = self.expect, self.expect.movements
        if expect.rows_new != len(moves) or expect.rows_new + expect.rows_skipped != (
            expect.rows_total
        ):
            raise ValueError(f"{self.id}: rows_new counts the movements, + skipped = total")
        if expect.superseded and not self.withdrawals_later:
            raise ValueError(f"{self.id}: only a later history supersedes")
        if [m.occurred_at for m in moves] != sorted(m.occurred_at for m in moves):
            raise ValueError(f"{self.id}: movements oldest first")
        open_withdrawal = False
        for m in moves:
            confirmed = (
                m.kind in _TRADE
                or m.kind is MovementKind.FEE
                or (m.kind is MovementKind.INTERNAL_TRANSFER_IN and m.asset == "EUR")
            )
            if (m.status is MovementStatus.CONFIRMED) != confirmed:
                raise ValueError(f"{self.id}: trade legs and EUR deposits alone are confirmed")
            if (m.question is not None) != (m.kind is MovementKind.CASHBACK_REWARD):
                raise ValueError(f"{self.id}: a crypto deposit carries the deposit question")
            if m.kind is MovementKind.FEE and m.fee_quantity != -m.quantity:
                raise ValueError(f"{self.id}: a fee's fee_quantity is its amount")
            if m.asset == "EUR" and m.eur_amount != m.quantity.quantize(
                Decimal("0.01"), ROUND_HALF_UP
            ):
                raise ValueError(f"{self.id}: an EUR movement's eur_amount is its quantity")
            if m.kind is MovementKind.INTERNAL_TRANSFER_OUT:
                filled = {m.network is None, m.tx_hash is None, m.fee_quantity is None}
                if len(filled) != 1 or m.external_ref != m.tx_hash:
                    raise ValueError(f"{self.id}: a withdrawal is completed all at once")
                open_withdrawal |= m.tx_hash is None
        if (expect.todo == E.EXCHANGE_WITHDRAWAL_HISTORY_MISSING) != open_withdrawal:
            raise ValueError(f"{self.id}: the to-do shows exactly while a withdrawal is open")
        if self.stored is None:
            # Conservation: every coin's rows sum to its movements; EUR to the cent per trade.
            change: dict[str, Decimal] = {}
            for row in _binance_rows(self.transactions):
                change[row["Coin"]] = change.get(row["Coin"], Decimal(0)) + Decimal(row["Change"])
            held = self.positions()
            legs = sum(1 for m in moves if m.kind in _TRADE and m.eur_amount is not None)
            for coin, total in change.items():
                gap = abs(held.get(coin, Decimal(0)) - total)
                if gap > (Decimal("0.005") * legs if coin == "EUR" else 0):
                    raise ValueError(f"{self.id}: {coin}'s rows sum to {total}")
        if self.typed is None:
            if expect.status is not None or expect.assets is not None:
                raise ValueError(f"{self.id}: a status needs typed balances")
            return self
        held = self.positions()
        # D178 (6) as amended: a coin exactly; EUR within half a cent per rounded EUR leg
        # (every trade leg with an eur_amount) plus half a cent for Binance's own display.
        legs = sum(1 for m in moves if m.kind in _TRADE and m.eur_amount is not None)
        bound = Decimal("0.005") * (legs + 1)
        assets = []
        for asset, units in self.typed.items():
            difference = units - held.get(asset, Decimal(0))
            agrees = abs(difference) <= bound if asset == "EUR" else difference == 0
            assets.append(
                AssetBalanceExpect(
                    asset=asset,
                    reconciled=agrees,
                    difference_units=difference,
                    error=None if agrees else E.EXCHANGE_UNRECONCILED,
                )
            )
        status = (
            ImportStatus.RECONCILED
            if all(a.reconciled for a in assets)
            else ImportStatus.UNRECONCILED
        )
        if (expect.status, expect.assets) != (status, assets):
            raise ValueError(f"{self.id}: the typed balances give {status} {assets}")
        return self


class NeverStored(Schema):
    user_id: str = Field(min_length=1)
    address: str = Field(min_length=1)


class BinanceFixture(_Fixture):
    never_stored: NeverStored
    cases: list[BinanceCase] = Field(min_length=1)

    @model_validator(mode="after")
    def _sentinels(self) -> Self:
        texts = [c.transactions + (c.withdrawals or "") + (c.stored or "") for c in self.cases]
        for value in (self.never_stored.user_id, self.never_stored.address):
            if not any(value in t for t in texts):
                raise ValueError(f"no case carries {value}, so the never-stored test is empty")
            if any(c.expect and value in c.expect.model_dump_json() for c in self.cases):
                raise ValueError(f"{value} is never in an expected movement")
        return self


# --- kraken_csv.yaml: services.exchange.kraken_csv and its import (D178 amended (5)) --------

_KRAKEN_LEGACY = {"XXBT": "BTC", "XBT": "BTC", "ZEUR": "EUR", "XETH": "ETH"}
_KRAKEN_TRADE_TYPES = {"trade", "spend", "receive"}


class KrakenMovementExpect(Schema):
    occurred_at: datetime
    asset: AssetSymbol
    kind: MovementKind
    status: MovementStatus
    quantity: Quantity
    eur_amount: Money | None = None
    fee_eur: NonNegativeMoney | None = None
    fee_quantity: NonNegativeQuantity | None = None
    external_ref: str = Field(min_length=1)
    question: str | None = None


class KrakenExpect(Schema):
    rows_total: int = Field(ge=0)
    rows_new: int = Field(ge=0)
    rows_skipped: int = Field(ge=0)
    movements: list[KrakenMovementExpect]
    groups: list[list[int]]  # the trades' movement groups, by index into movements
    status: ImportStatus | None = None  # with `typed`
    assets: list[AssetBalanceExpect] | None = None


def _kraken_rows(text: str | None) -> list[dict[str, str]]:
    """The ledger rows, each txid once (a repeated row is that row again)."""
    if text is None:
        return []
    seen: set[str] = set()
    out = []
    for row in csv.DictReader(io.StringIO(text)):
        if row["txid"] not in seen:
            seen.add(row["txid"])
            out.append(row)
    return out


class KrakenCase(_Case):
    description: str | None = None
    ledgers: str = Field(min_length=1)
    stored: str | None = None
    typed: dict[AssetSymbol, NonNegativeQuantity] | None = None
    expect: KrakenExpect | None = None
    error: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:  # noqa: C901 - one check per rule of the header
        if (self.expect is None) == (self.error is None):
            raise ValueError(f"{self.id}: exactly one of expect/error")
        rows = _kraken_rows(self.ledgers)
        # The balance column: each asset's balance moves by amount - fee (own asset) per row.
        balance: dict[str, Decimal] = {}
        for row in rows:
            asset, fee_asset = row["asset"], row.get("feecurrency") or row["asset"]
            change = Decimal(row["amount"]) - (Decimal(row["fee"]) if fee_asset == asset else 0)
            if asset in balance and balance[asset] + change != Decimal(row["balance"]):
                raise ValueError(f"{self.id}: {row['txid']}'s balance does not follow")
            balance[asset] = Decimal(row["balance"])
        if self.error is not None:
            if not self.error.startswith("exchange."):
                raise ValueError(f"{self.id}: errors are exchange.* codes")
            return self
        expect, moves = self.expect, self.expect.movements
        if expect.rows_new != len(moves) or expect.rows_new + expect.rows_skipped != (
            expect.rows_total
        ):
            raise ValueError(f"{self.id}: rows_new counts the movements, + skipped = total")
        if [m.occurred_at for m in moves] != sorted(m.occurred_at for m in moves):
            raise ValueError(f"{self.id}: movements oldest first")
        for m in moves:
            confirmed = (
                m.kind in _TRADE
                or m.kind is MovementKind.FEE
                or (
                    m.kind
                    in (MovementKind.INTERNAL_TRANSFER_IN, MovementKind.INTERNAL_TRANSFER_OUT)
                    and m.asset == "EUR"
                )
            )
            if (m.status is MovementStatus.CONFIRMED) != confirmed:
                raise ValueError(f"{self.id}: trade legs and EUR transfers alone are confirmed")
            if (m.question is not None) != (m.kind is MovementKind.CASHBACK_REWARD):
                raise ValueError(f"{self.id}: a crypto deposit carries the deposit question")
            if m.kind is MovementKind.FEE and m.fee_quantity != -m.quantity:
                raise ValueError(f"{self.id}: a fee's fee_quantity is its amount")
            if m.asset == "EUR" and m.eur_amount != m.quantity.quantize(
                Decimal("0.01"), ROUND_HALF_UP
            ):
                raise ValueError(f"{self.id}: an EUR movement's eur_amount is its quantity")
        grouped = [i for group in expect.groups for i in group]
        if len(grouped) != len(set(grouped)) or any(i >= len(moves) for i in grouped):
            raise ValueError(f"{self.id}: each movement is in one group at most")
        for group in expect.groups:
            refs = {moves[i].external_ref for i in group}
            if len(refs) != 1 or not any(moves[i].kind in _TRADE for i in group):
                raise ValueError(f"{self.id}: a group is one refid's trade legs")
            fees = [moves[i] for i in group if moves[i].kind is MovementKind.FEE]
            eur_fee = sum((-f.quantity for f in fees if f.asset == "EUR"), Decimal(0))
            for i in group:
                if moves[i].kind is MovementKind.ACQUISITION:
                    want = eur_fee.quantize(Decimal("0.01"), ROUND_HALF_UP) if eur_fee else None
                    if moves[i].fee_eur != want:
                        raise ValueError(f"{self.id}: an acquisition's fee_eur is its EUR fee")
        legs = sum(1 for m in moves if m.kind in _TRADE and m.eur_amount is not None)
        held: dict[str, Decimal] = {}
        for m in moves:
            held[m.asset] = held.get(m.asset, Decimal(0)) + m.quantity
            if m.kind in _TRADE and m.eur_amount is not None:
                held["EUR"] = held.get("EUR", Decimal(0)) + m.eur_amount
        if self.stored is None:
            # Conservation: every asset's rows (amount, less each fee in its asset) sum to its
            # movements; EUR to the cent per rounded trade leg.
            change: dict[str, Decimal] = {}
            for row in rows:
                asset = _KRAKEN_LEGACY.get(row["asset"], row["asset"])
                fee_asset = _KRAKEN_LEGACY.get(row.get("feecurrency") or "") or (
                    row.get("feecurrency") or asset
                )
                change[asset] = change.get(asset, Decimal(0)) + Decimal(row["amount"])
                change[fee_asset] = change.get(fee_asset, Decimal(0)) - Decimal(row["fee"])
            for asset in set(change) | set(held):
                gap = abs(held.get(asset, Decimal(0)) - change.get(asset, Decimal(0)))
                if gap > (Decimal("0.005") * legs if asset == "EUR" else 0):
                    raise ValueError(f"{self.id}: {asset}'s rows sum to {change.get(asset)}")
        if self.typed is None:
            if expect.status is not None or expect.assets is not None:
                raise ValueError(f"{self.id}: a status needs typed balances")
            return self
        bound = Decimal("0.005") * (legs + 1)
        assets = []
        for asset, units in self.typed.items():
            difference = units - held.get(asset, Decimal(0))
            agrees = abs(difference) <= bound if asset == "EUR" else difference == 0
            assets.append(
                AssetBalanceExpect(
                    asset=asset,
                    reconciled=agrees,
                    difference_units=difference,
                    error=None if agrees else E.EXCHANGE_UNRECONCILED,
                )
            )
        status = (
            ImportStatus.RECONCILED
            if all(a.reconciled for a in assets)
            else ImportStatus.UNRECONCILED
        )
        if (expect.status, expect.assets) != (status, assets):
            raise ValueError(f"{self.id}: the typed balances give {status} {assets}")
        return self


class KrakenFixture(_Fixture):
    cases: list[KrakenCase] = Field(min_length=1)


# --- dkb_csv.yaml: services.bank.dkb_csv.parse and its import (D173 (3), D164) --------------


class DkbImportExpect(Schema):
    account_iban: str  # the IBAN of the account the file is imported onto
    status: ReconcileStatus | None = None
    prefilled_closing: Money | None = None
    prefilled_on: date | None = None
    question: str | None = None
    after_confirm: dict[str, str] | None = None
    error: str | None = None

    @model_validator(mode="after")
    def _one_outcome(self) -> Self:
        if (self.status is None) == (self.error is None):
            raise ValueError("an import has a status or an error")
        return self


class DkbCase(phase2.ParserCase):
    pending: str | None = None
    import_: DkbImportExpect = Field(alias="import")

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        expect, outcome = self.expect, self.import_
        if expect is None or expect.format is not StatementFormat.DKB_CSV:
            raise ValueError(f"{self.id}: a DKB file parses as dkb_csv")
        mismatch = expect.account_iban != outcome.account_iban
        if mismatch != (outcome.error == E.STATEMENT_ACCOUNT_MISMATCH):
            raise ValueError(f"{self.id}: refused exactly when the file names another IBAN")
        if outcome.status is not None:
            if outcome.status is not ReconcileStatus.PENDING_BALANCE:
                raise ValueError(f"{self.id}: a DKB import waits at pending_balance (Q-O75)")
            day = expect.last_booking_on.strftime("%d.%m.%Y")
            if outcome.question != f"„Ist das der Saldo nach der letzten Buchung vom {day}?“":
                raise ValueError(f"{self.id}: the question names the last booking day")
            if outcome.after_confirm != {
                "status": ReconcileStatus.RECONCILED,
                "balance_source": BalanceSource.USER,
            }:
                raise ValueError(f"{self.id}: a confirmed balance is the user's")
        pinned = [p.line for p in expect.lines]
        if expect.lines and len(pinned) == expect.line_count:
            if sum((line.amount for line in pinned), Decimal(0)) != expect.total:
                raise ValueError(f"{self.id}: the pinned lines sum to the total")
            for_hash = [
                LineForHash(
                    **line.model_dump(include=set(LineForHash.model_fields)),
                    counterparty_iban_hmac=None,
                )
                for line in pinned
            ]
            hashes = statements.line_hashes(UUID(int=1), for_hash)
            if len(set(hashes)) != len(hashes):
                raise ValueError(f"{self.id}: every line keeps its own hash")
        return self


class DkbFixture(_Fixture):
    cases: list[DkbCase] = Field(min_length=1)


# --- card_pdf.yaml: services.bank.card_pdf and its import (D176 (3), (4)) ------------------

# Any run of digits as long as a masked card number's visible parts, with or without stars.
_CARD_DIGITS = re.compile(r"\d{6}\*+\d{4}|\*{4,}\d{4}")


class CardInput(Schema):
    """The statement's text layer, one string per page; or another case's pages with
    `replace` ([old, new], each old occurs, every occurrence replaced) applied. `fresh_file`:
    the same text drawn into a new file (other bytes), so the document is not deduplicated."""

    pages: list[str] | None = Field(default=None, min_length=1)
    same_as: str | None = None
    replace: list[tuple[str, str]] = Field(default_factory=list)
    fresh_file: bool = False

    @model_validator(mode="after")
    def _one_source(self) -> Self:
        if (self.pages is None) == (self.same_as is None):
            raise ValueError("exactly one of pages/same_as")
        if self.same_as is None and (self.replace or self.fresh_file):
            raise ValueError("replace and fresh_file need same_as")
        return self


class CardExpect(Schema):
    format: Literal["card_pdf"]
    account_iban: None = None
    account_ref: str = Field(pattern=r"^[0-9]+$")
    card_last4: str | None = Field(default=None, pattern=r"^[0-9]{4}$")
    payment_iban: str | None = None
    opening_balance: Money
    closing_balance: Money
    balance_error: str | None = None  # statement.report_unbalanced
    line_count: int = Field(ge=1)
    total: Money
    first_booking_on: date
    last_booking_on: date
    warnings: list[str] = Field(default_factory=list)
    lines: list[phase2.PinnedLine] = Field(default_factory=list)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.payment_iban is not None:
            normalize_iban(self.payment_iban)  # a checksum-valid IBAN
        if self.balance_error is None and self.opening_balance + self.total != self.closing_balance:
            raise ValueError("opening + total must equal closing when nothing breaks")
        if self.balance_error not in (None, statements.REPORT_UNBALANCED):
            raise ValueError("a card statement's only file error is statement.report_unbalanced")
        if any(p.index >= self.line_count for p in self.lines):
            raise ValueError("a pinned line index is past line_count")
        pinned = [p.line for p in self.lines]
        if len(pinned) == self.line_count:
            if sum((line.amount for line in pinned), Decimal(0)) != self.total:
                raise ValueError("the pinned lines sum to the total")
            dates = [line.booking_date for line in pinned]
            if (min(dates), max(dates)) != (self.first_booking_on, self.last_booking_on):
                raise ValueError("first and last booking are the lines' own")
        for line in pinned:
            if line.bank_reference is None or not re.fullmatch(r"[0-9]{10}", line.bank_reference):
                raise ValueError("every line's bank reference is its ten-digit Bew.ID")
            if line.counterparty_iban is not None:
                raise ValueError("a card line names no IBAN")
            text = " ".join([line.purpose, line.counterparty_name or ""])
            if _CARD_DIGITS.search(text):
                raise ValueError("no part of a card number in a line")
        refs = [line.bank_reference for line in pinned]
        if len(set(refs)) != len(refs):
            raise ValueError("every Bew.ID once")
        return self


class CardBooking(Schema):
    index: int = Field(ge=0)
    category: str  # an AllocationCategory value (hh_interest_fees from step 2b)


class CardImportExpect(Schema):
    after: list[str]  # the cases imported onto the same account before this one, in order
    status: ImportStatus | None = None
    error_code: str | None = None  # the stored import's file error
    error: str | None = None  # refused before anything is written
    lines_new: int | None = Field(default=None, ge=0)
    lines_skipped: int | None = Field(default=None, ge=0)
    account_ref_masked: str | None = Field(default=None, pattern=r"^\*{4} [A-Z0-9]{4}$")
    payment_iban_masked: str | None = None  # proposed on the import, confirmed by a person
    booked: list[CardBooking] = Field(default_factory=list)
    none_matched: bool = False

    @model_validator(mode="after")
    def _one_outcome(self) -> Self:
        if (self.status is None) == (self.error is None):
            raise ValueError("an import has a status or an error")
        if self.error is not None and not self.error.startswith("statement."):
            raise ValueError("a refusal is a statement.* code")
        if self.status is not None and None in (self.lines_new, self.lines_skipped):
            raise ValueError("a stored import counts its new and skipped lines")
        return self


class CardCase(_Case):
    input: CardInput
    expect: CardExpect
    import_: CardImportExpect = Field(alias="import")

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        expect, outcome = self.expect, self.import_
        if outcome.status is not None:
            if outcome.lines_new + outcome.lines_skipped != expect.line_count:
                raise ValueError(f"{self.id}: every line is new or skipped")
            if (outcome.error_code is not None) != (expect.balance_error is not None):
                raise ValueError(f"{self.id}: a file error is stored exactly when the file breaks")
            if outcome.error_code is not None and outcome.error_code != expect.balance_error:
                raise ValueError(f"{self.id}: the stored error is the file's")
            broken = outcome.error_code is not None
            if broken != (outcome.status is ImportStatus.UNRECONCILED) or broken != (
                outcome.none_matched
            ):
                raise ValueError(f"{self.id}: a broken file is unreconciled and never matched")
        masked_ref = f"**** {expect.account_ref[-4:]}"
        if outcome.account_ref_masked not in (None, masked_ref):
            raise ValueError(f"{self.id}: the reference is masked to its last four")
        if outcome.payment_iban_masked is not None:
            if expect.payment_iban is None:
                raise ValueError(f"{self.id}: only a printed payment IBAN is proposed")
            if outcome.payment_iban_masked != mask_iban(normalize_iban(expect.payment_iban)):
                raise ValueError(f"{self.id}: the proposed payment IBAN is masked")
        by_index = {p.index: p.line for p in expect.lines}
        for booking in outcome.booked:
            line = by_index.get(booking.index)
            if line is None or line.counterparty_name is not None:
                raise ValueError(f"{self.id}: code books a pinned line without a merchant")
            # D176 (4) as amended (review of step 2b): the payment „Bezahlung“, a credit, is
            # the card's transfer leg; any other line code books is a debit (interest, fee).
            payment = line.amount > 0 and line.booking_text == "Bezahlung"
            if payment != (booking.category == "internal_transfer_in") or line.amount == 0:
                raise ValueError(f"{self.id}: a credit booked by code is the payment, a transfer")
        return self


class CardFixture(_Fixture):
    cases: list[CardCase] = Field(min_length=1)

    @model_validator(mode="after")
    def _references(self) -> Self:
        seen: set[str] = set()
        for case in self.cases:
            if case.input.same_as is not None and case.input.same_as not in seen:
                raise ValueError(f"{case.id}: same_as names an earlier case")
            if any(name not in seen for name in case.import_.after):
                raise ValueError(f"{case.id}: after names earlier cases")
            seen.add(case.id)
            self.pages(case.id)  # every replacement applies
        return self

    def pages(self, case_id: str) -> list[str]:
        """The case's page texts, with another case's pages and the replacements resolved."""
        case = next(c for c in self.cases if c.id == case_id)
        if case.input.pages is not None:
            return list(case.input.pages)
        pages = self.pages(case.input.same_as)
        for old, new in case.input.replace:
            if not any(old in page for page in pages):
                raise ValueError(f"{case.id}: {old!r} occurs in no page")
            pages = [page.replace(old, new) for page in pages]
        return pages


# --- card_pdf_consors.yaml: services.bank.consors_pdf and its import (D176 (3), (4)) --------

# A Consors Finanz card number as printed: its first and last four digits visible.
_CONSORS_CARD = re.compile(r"\d{4} X{4} X{4} \d{4}")
# The issuer's word for the payment received (rules.household.card).
CONSORS_PAYMENT = "EINGEGANGENE ZAHLUNG"


class ConsorsExpect(Schema):
    """CardExpect for the second issuer: no reference per row (D22's position path)."""

    format: Literal["card_pdf"]
    account_iban: None = None
    account_ref: str = Field(pattern=r"^[0-9]+$")
    card_last4: str | None = Field(default=None, pattern=r"^[0-9]{4}$")
    payment_iban: str | None = None
    opening_balance: Money
    closing_balance: Money
    balance_error: str | None = None  # statement.report_unbalanced
    line_count: int = Field(ge=1)
    total: Money
    first_booking_on: date
    last_booking_on: date
    warnings: list[str] = Field(default_factory=list)
    lines: list[phase2.PinnedLine] = Field(default_factory=list)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.payment_iban is not None:
            iban = normalize_iban(self.payment_iban)  # a checksum-valid IBAN
            if not iban.endswith(self.account_ref.zfill(10)):
                raise ValueError("the card account's IBAN ends with its Kontonummer")
        if self.balance_error is None and self.opening_balance + self.total != self.closing_balance:
            raise ValueError("opening + total must equal closing when nothing breaks")
        if self.balance_error not in (None, statements.REPORT_UNBALANCED):
            raise ValueError("a card statement's only file error is statement.report_unbalanced")
        if any(p.index >= self.line_count for p in self.lines):
            raise ValueError("a pinned line index is past line_count")
        for pinned in self.lines:
            line = pinned.line
            if line.bank_reference is not None or line.counterparty_iban is not None:
                raise ValueError("a Consors line names no reference and no IBAN")
            issuer = line.booking_text is not None
            if issuer != (line.counterparty_name is None):
                raise ValueError("an issuer's own line has no merchant, a purchase no kind word")
            if line.counterparty_name not in (None, line.purpose):
                raise ValueError("a purchase's merchant is its text")
            text = " ".join([line.purpose, line.counterparty_name or ""])
            if _CONSORS_CARD.search(text) or _CARD_DIGITS.search(text):
                raise ValueError("no part of a card number in a line")
        return self


class ConsorsCase(_Case):
    input: CardInput
    expect: ConsorsExpect
    import_: CardImportExpect = Field(alias="import")

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        expect, outcome = self.expect, self.import_
        if outcome.status is not None:
            if outcome.lines_new + outcome.lines_skipped != expect.line_count:
                raise ValueError(f"{self.id}: every line is new or skipped")
            if outcome.error_code != expect.balance_error:
                raise ValueError(f"{self.id}: a file error is stored exactly when the file breaks")
            broken = outcome.error_code is not None
            if broken != (outcome.status is ImportStatus.UNRECONCILED) or broken != (
                outcome.none_matched
            ):
                raise ValueError(f"{self.id}: a broken file is unreconciled and never matched")
        if outcome.account_ref_masked not in (None, f"**** {expect.account_ref[-4:]}"):
            raise ValueError(f"{self.id}: the reference is masked to its last four")
        if outcome.payment_iban_masked is not None:
            if expect.payment_iban is None:
                raise ValueError(f"{self.id}: only a printed payment IBAN is proposed")
            if outcome.payment_iban_masked != mask_iban(normalize_iban(expect.payment_iban)):
                raise ValueError(f"{self.id}: the proposed payment IBAN is masked")
        by_index = {p.index: p.line for p in expect.lines}
        for booking in outcome.booked:
            line = by_index.get(booking.index)
            if line is None or line.counterparty_name is not None:
                raise ValueError(f"{self.id}: code books a pinned line without a merchant")
            payment = line.amount > 0 and line.booking_text == CONSORS_PAYMENT
            if payment != (booking.category == "internal_transfer_in") or line.amount == 0:
                raise ValueError(f"{self.id}: a credit booked by code is the payment, a transfer")
        return self


class ConsorsFixture(CardFixture):
    cases: list[ConsorsCase] = Field(min_length=1)  # type: ignore[assignment]


# --- dkb_pdf.yaml: services.bank.dkb_pdf and rules.statements.covered_by_other_format --------
# (phase 6 §19 (b), D431, D433)


class PageEdit(Schema):
    """A case's page differs from the named page by one replaced text."""

    page: int = Field(ge=0)
    old: str = Field(min_length=1)
    new: str


class DkbPdfExpect(Schema):
    account_iban: str
    opening_balance: Money
    closing_balance: Money
    line_count: int = Field(ge=1)
    total: Money
    first_booking_on: date
    last_booking_on: date
    lines: list[phase2.PinnedLine] = Field(default_factory=list)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        normalize_iban(self.account_iban)  # a checksum-valid IBAN
        if self.opening_balance + self.total != self.closing_balance:
            raise ValueError("opening + total must equal closing (else statement.pdf_unbalanced)")
        for pinned in self.lines:
            line = pinned.line
            if pinned.index >= self.line_count:
                raise ValueError("a pinned line index is past line_count")
            if line.counterparty_iban is not None or line.bank_reference is not None:
                raise ValueError("a DKB PDF line names no counterparty IBAN and no reference")
            if line.amount == 0:
                raise ValueError("a 0,00 notice row is no booking")
        return self


class DkbPdfCase(_Case):
    pages: list[str] = Field(min_length=1)  # names of `pages` entries, in order
    edits: list[PageEdit] = Field(default_factory=list)
    expect: DkbPdfExpect | None = None
    error: RuleErrorExpect | None = None

    @model_validator(mode="after")
    def _one_outcome(self) -> Self:
        if (self.expect is None) == (self.error is None):
            raise ValueError(f"{self.id}: expect or error, exactly one")
        return self


class CoverLine(Schema):
    format: StatementFormat
    booking_date: date
    amount: Money
    excluded: bool = False


class CoverCase(_Case):
    new_format: StatementFormat
    new: list[tuple[date, Money]]
    stored: list[CoverLine] = Field(default_factory=list)
    held: list[int] = Field(default_factory=list)  # new lines whose hash is stored already
    covered: list[int]

    @model_validator(mode="after")
    def _indexes(self) -> Self:
        if any(i >= len(self.new) for i in self.covered) or self.covered != sorted(
            set(self.covered)
        ):
            raise ValueError(f"{self.id}: covered lists positions of `new`, sorted, once each")
        if set(self.held) & set(self.covered) or any(i >= len(self.new) for i in self.held):
            raise ValueError(f"{self.id}: a held line is skipped by its hash, never covered")
        return self


# --- carried_iban.yaml: rules.statements.carry_counterparty (phase 6 §19 (b″), D436) ---------


class CarryNewLine(Schema):
    booking_date: date
    amount: Money
    iban: str | None = Field(default=None, pattern=r"^[A-Z]$")  # a label for one IBAN hash
    held: bool = False  # its hash is stored already (D22 skips it)
    # What pairs twins of different IBANs (D436 amended): as the file states them.
    purpose: str = ""
    end_to_end_ref: str | None = None
    mandate_ref: str | None = None


class CarryStoredLine(Schema):
    ref: str = Field(pattern=r"^[a-z][a-z0-9]*$")
    format: StatementFormat
    booking_date: date
    amount: Money
    iban: str | None = Field(default=None, pattern=r"^[A-Z]$")  # its own stated IBAN
    carries: str | None = Field(default=None, pattern=r"^[A-Z]$")  # carried earlier
    excluded: bool = False
    purpose: str = ""
    end_to_end_ref: str | None = None
    mandate_ref: str | None = None


class CarryCase(_Case):
    new_format: StatementFormat
    new: list[CarryNewLine] = Field(min_length=1)
    stored: list[CarryStoredLine] = Field(default_factory=list)
    carried: dict[int, str] = Field(default_factory=dict)  # new position -> stored ref
    not_carried: list[int] = Field(default_factory=list)

    @model_validator(mode="after")
    def _positions(self) -> Self:
        refs = [s.ref for s in self.stored]
        if len(set(refs)) != len(refs):
            raise ValueError(f"{self.id}: stored refs are unique")
        if any(r not in refs for r in self.carried.values()):
            raise ValueError(f"{self.id}: a carried pair names an unknown stored line")
        positions = [*self.carried, *self.not_carried]
        if any(i >= len(self.new) for i in positions) or len(set(positions)) != len(positions):
            raise ValueError(f"{self.id}: positions of `new`, each carried or not, never both")
        if self.not_carried != sorted(self.not_carried):
            raise ValueError(f"{self.id}: not_carried is sorted")
        for i in positions:
            if self.new[i].iban is None or self.new[i].held:
                raise ValueError(f"{self.id}: only a skipped line stating an IBAN carries")
        if len(set(self.carried.values())) != len(self.carried):
            raise ValueError(f"{self.id}: a stored line gets one IBAN")
        return self


class CarriedIbanFixture(_Fixture):
    cases: list[CarryCase] = Field(min_length=1)


# --- narrow_rule.yaml: rules.matching.narrow_offer / narrow_rule / rule_answer (D448-D451) --
# Checked on load for shape; tests/test_narrow_rule.py replays it on the code.


class NarrowLine(Schema):
    name: str
    purpose: str = ""
    amount: Money
    category: AllocationCategory | None = None  # an earlier line: confirmed under this
    booking_date: date | None = None
    # A label for the IBAN the line states (a payment service's direct debit); None: none, as
    # a PDF or card line. D49's IBAN history is read for a line with one.
    iban: str | None = Field(default=None, pattern=r"^[A-Z]$")


class NarrowLearnExpect(Schema):
    payee: str | None  # the offer's payee; None: no offer, no box
    category: AllocationCategory | None = None  # the one category of this amount's lines
    rule: bool = False  # the answer becomes the narrower rule
    error: str | None = None  # its refusal code

    @model_validator(mode="after")
    def _one(self) -> Self:
        if self.rule and self.error is not None:
            raise ValueError("a learned rule has no refusal")
        if self.payee is None and (self.rule or self.category is not None):
            raise ValueError("no offer: no category and no rule")
        return self


class NarrowLearnCase(_Case):
    id: str
    note: str | None = None
    line: NarrowLine
    answer: AllocationCategory
    earlier: list[NarrowLine] = Field(min_length=1)
    expect: NarrowLearnExpect

    @model_validator(mode="after")
    def _earlier_booked(self) -> Self:
        if self.line.category is not None or any(e.category is None for e in self.earlier):
            raise ValueError(f"{self.id}: every earlier line has a category, the line none")
        return self


class NarrowBookCase(_Case):
    id: str
    note: str | None = None
    learned_from: NarrowLine  # its category: the answer the rule was learned from
    earlier: list[NarrowLine] = Field(min_length=1)
    line: NarrowLine
    booked: bool

    @model_validator(mode="after")
    def _dated(self) -> Self:
        if self.learned_from.category is None:
            raise ValueError(f"{self.id}: learned_from names the answer's category")
        if any(e.category is None or e.booking_date is None for e in self.earlier):
            raise ValueError(f"{self.id}: every earlier line has a category and a date")
        return self


class NarrowRuleFixture(_Fixture):
    learn: list[NarrowLearnCase] = Field(min_length=5)
    book: list[NarrowBookCase] = Field(min_length=5)


class DkbPdfFixture(_Fixture):
    pages: dict[str, str] = Field(min_length=1)
    cases: list[DkbPdfCase] = Field(min_length=1)
    cover_cases: list[CoverCase] = Field(min_length=1)

    @model_validator(mode="after")
    def _known_pages(self) -> Self:
        for case in self.cases:
            missing = [name for name in case.pages if name not in self.pages]
            if missing:
                raise ValueError(f"{case.id}: unknown pages {missing}")
            for edit in case.edits:
                if edit.page >= len(case.pages):
                    raise ValueError(f"{case.id}: an edit names no page of the case")
                if edit.old not in self.pages[case.pages[edit.page]]:
                    raise ValueError(f"{case.id}: an edit's text is not on its page")
        return self

    def case_pages(self, case_id: str) -> list[str]:
        case = next(c for c in self.cases if c.id == case_id)
        pages = [self.pages[name] for name in case.pages]
        for edit in case.edits:
            pages[edit.page] = pages[edit.page].replace(edit.old, edit.new, 1)
        return pages


# --- valuation.yaml: rules.valuation.price_on / value (D167 revised) ------------------------

_CENT, _PRICE_PLACES = Decimal("0.01"), Decimal("0.00000001")


class PriceRow(Schema):
    on: date
    price_eur: PriceEur
    source: PriceSourceKind


def _price_on(prices: list[PriceRow], on: date) -> PriceRow | None:
    days = [p.on for p in prices if p.on <= on]
    if not days:
        return None
    rows = [p for p in prices if p.on == max(days)]
    return min(rows, key=lambda p: valuation.SOURCE_PRECEDENCE.index(p.source))


class FxRate(Schema):
    on: date
    per_eur: PriceEur

    @model_validator(mode="after")
    def _ecb_day(self) -> Self:
        if self.on.weekday() >= 5:
            raise ValueError(f"the ECB publishes no rate on a weekend ({self.on})")
        return self


def _to_eur(amount: Decimal, on: date, rates: list[FxRate]) -> tuple[date, Decimal]:
    rate = max((r for r in rates if r.on <= on), key=lambda r: r.on)
    return rate.on, (amount / rate.per_eur).quantize(_PRICE_PLACES, ROUND_HALF_UP)


class HeldPosition(Schema):
    units: Quantity
    reconciled_through: date
    cash: bool = False


class PriceRef(Schema):
    on: date
    source: PriceSourceKind


class ValuationExpect(Schema):
    price: PriceRef | None
    stale: bool
    value_eur: Money | None
    not_valued_reason: str | None = None
    warning: str | None = None


class ValuationCase(_Case):
    on: date
    prices: list[PriceRow]
    position: HeldPosition
    expect: ValuationExpect

    def recompute(self) -> ValuationExpect:
        if self.position.cash:
            return ValuationExpect(price=None, stale=False, value_eur=self.position.units)
        price = _price_on(self.prices, self.on)
        if price is None:
            raise ValueError(f"{self.id}: no price on or before {self.on}")
        stale = (self.on - price.on).days > valuation.STALE_AFTER_DAYS
        past = self.on > self.position.reconciled_through
        return ValuationExpect(
            price=PriceRef(on=price.on, source=price.source),
            stale=stale,
            value_eur=(
                None
                if past
                else (self.position.units * price.price_eur).quantize(_CENT, ROUND_HALF_UP)
            ),
            not_valued_reason=E.VALUATION_NOT_VALUED if past else None,
            warning=E.VALUATION_STALE_PRICE if stale else None,
        )

    @model_validator(mode="after")
    def _recomputed(self) -> Self:
        if self.recompute() != self.expect:
            raise ValueError(f"{self.id}: the rule gives {self.recompute()}")
        return self


class Figure(Schema):
    on: date
    amount: PriceEur
    currency: CurrencyCode


class FxExpect(Schema):
    rate_on: date
    price_eur: PriceEur


class FxCase(_Case):
    figure: Figure
    rates: list[FxRate] = Field(min_length=1)
    expect: FxExpect

    @model_validator(mode="after")
    def _recomputed(self) -> Self:
        rate_on, price = _to_eur(self.figure.amount, self.figure.on, self.rates)
        if FxExpect(rate_on=rate_on, price_eur=price) != self.expect:
            raise ValueError(f"{self.id}: the ECB rule gives {rate_on}, {price}")
        return self


class PricedAsExpect(Schema):
    price: PriceRef | None
    priced_by: Literal["own", "priced_as"] | None
    stale: bool
    value_eur: Money | None
    not_valued_reason: str | None = None
    todo: str | None = None


class PricedAsCase(_Case):
    """Phase 7 §10, D180 (3): a chain asset valued through its `priced_as` symbol's rows."""

    on: date
    prices: list[PriceRow] = Field(default_factory=list)  # the chain asset's own rows
    priced_as: str | None  # the registry symbol; None: the token is not in the registry
    priced_as_prices: list[PriceRow] = Field(default_factory=list)
    position: HeldPosition
    expect: PricedAsExpect

    def recompute(self) -> PricedAsExpect:
        rows = [(p, "own") for p in self.prices] + [(p, "priced_as") for p in self.priced_as_prices]
        eligible = [(p, by) for p, by in rows if p.on <= self.on]
        if not eligible:
            return PricedAsExpect(
                price=None,
                priced_by=None,
                stale=False,
                value_eur=None,
                not_valued_reason=E.VALUATION_NOT_VALUED,
                todo=E.PRICE_NO_SOURCE,
            )
        day = max(p.on for p, _ in eligible)
        price, by = min(
            ((p, b) for p, b in eligible if p.on == day),
            key=lambda pb: (valuation.SOURCE_PRECEDENCE.index(pb[0].source), pb[1] != "own"),
        )
        stale = (self.on - price.on).days > valuation.STALE_AFTER_DAYS
        past = self.on > self.position.reconciled_through
        return PricedAsExpect(
            price=PriceRef(on=price.on, source=price.source),
            priced_by=by,  # type: ignore[arg-type]
            stale=stale,
            value_eur=(
                None
                if past
                else (self.position.units * price.price_eur).quantize(_CENT, ROUND_HALF_UP)
            ),
            not_valued_reason=E.VALUATION_NOT_VALUED if past else None,
        )

    @model_validator(mode="after")
    def _recomputed(self) -> Self:
        if self.recompute() != self.expect:
            raise ValueError(f"{self.id}: D180 (3) gives {self.recompute()}")
        return self


class ValuationFixture(_Fixture):
    cases: list[ValuationCase] = Field(min_length=1)
    fx_cases: list[FxCase] = Field(min_length=1)
    priced_as_cases: list[PricedAsCase] = Field(default_factory=list)  # phase 7, appended


# --- issuer_nav.yaml: the issuer adapters' rows as prices (D174) -----------------------------


class StoredPrice(Schema):
    on: date
    price_eur: PriceEur


class IssuerNavExpect(Schema):
    stored: list[StoredPrice]
    stale: bool | None = None
    warning: str | None = None
    card: str | None = None
    valued_by: PriceSourceKind | None = None
    label: str | None = None


REPORT_PRICE_LABEL = "„Kurs aus dem letzten Bericht“"


class IssuerNavCase(_Case):
    sample: str | None = None  # a parse case's id: `navs` is that recorded file's parse
    first_movement_on: date
    navs: list[NavPoint] = Field(default_factory=list)
    rates: list[FxRate] = Field(default_factory=list)
    unparsable: bool = False
    last_price_on: date | None = None
    today: date | None = None
    failed_on: list[date] = Field(default_factory=list)
    no_adapter: bool = False
    prices: list[PriceRow] = Field(default_factory=list)  # rows already stored
    expect: IssuerNavExpect

    def recompute(self) -> IssuerNavExpect:
        stored = []
        if not self.unparsable and not self.no_adapter:
            for nav in self.navs:
                if nav.on < self.first_movement_on:
                    continue
                price = (
                    nav.nav if nav.currency == "EUR" else _to_eur(nav.nav, nav.on, self.rates)[1]
                )
                stored.append(StoredPrice(on=nav.on, price_eur=price))
        result = IssuerNavExpect(stored=stored)
        if self.unparsable:
            stale = (self.today - self.last_price_on).days > valuation.STALE_AFTER_DAYS
            result = result.model_copy(
                update={"stale": stale, "warning": E.VALUATION_STALE_PRICE if stale else None}
            )
        if self.failed_on:
            days = sorted(self.failed_on)
            run = 1
            for before, after in zip(days, days[1:], strict=False):
                run = run + 1 if (after - before).days == 1 else 1
            failed = run >= valuation.SOURCE_FAILED_AFTER_DAYS
            result = result.model_copy(update={"card": E.PRICE_SOURCE_FAILED if failed else None})
        if self.prices or self.no_adapter:
            rows = self.prices + [
                PriceRow(on=s.on, price_eur=s.price_eur, source=PriceSourceKind.ISSUER_NAV)
                for s in stored
            ]
            best = _price_on(rows, max(r.on for r in rows))
            result = result.model_copy(update={"valued_by": best.source})
            if self.no_adapter:
                result = result.model_copy(update={"label": REPORT_PRICE_LABEL, "card": None})
        return result

    @model_validator(mode="after")
    def _recomputed(self) -> Self:
        if self.recompute() != self.expect:
            raise ValueError(f"{self.id}: the rule gives {self.recompute()}")
        return self


SAMPLES = FIXTURES / "samples"


class ParseExpect(Schema):
    isin: Isin | None = None
    currency: CurrencyCode | None = None
    navs: list[NavPoint] = Field(default_factory=list)
    error: str | None = None  # SourceError.kind of a file the adapter refuses

    @model_validator(mode="after")
    def _one(self) -> Self:
        if (self.error is None) == (self.isin is None or not self.navs):
            raise ValueError("a parse case expects an ISIN and NAV rows, or an error")
        return self


class ParseCase(_Case):
    """Step 5b: an issuer adapter's parse of a recorded file under fixtures/phase6/samples/
    (the issuer's real layout, invented values), replayed by tests/test_prices_sources.py."""

    issuer: str
    sample: str
    expect: ParseExpect

    @model_validator(mode="after")
    def _exists(self) -> Self:
        if not (SAMPLES / self.sample).is_file():
            raise ValueError(f"{self.id}: no recorded file {self.sample}")
        return self


def _recorded(case_id: str, answers: dict[str, str]) -> None:
    for sample in answers.values():
        if not (SAMPLES / sample).is_file():
            raise ValueError(f"{case_id}: no recorded file {sample}")


class ReadCase(_Case):
    """D174 amended 19 Nov 2026: one adapter's read of one fund (`read_points`), every request
    it makes answered by a recorded sample whose URL contains the key (any other URL answers
    404). `fund_ref` defaults to the ISIN, the reference of an adapter keyed by the ISIN."""

    issuer: str
    isin: Isin
    fund_ref: str | None = None
    answers: dict[str, str] = Field(min_length=1)  # URL part -> sample file
    expect: ParseExpect

    @model_validator(mode="after")
    def _exists(self) -> Self:
        _recorded(self.id, self.answers)
        return self


class CatalogueCase(_Case):
    """An adapter's `parse_catalogue` of a recorded list of its funds: ISIN -> reference, an
    ISIN listed under two references left out."""

    issuer: str
    sample: str
    expect: dict[str, str]

    @model_validator(mode="after")
    def _exists(self) -> Self:
        _recorded(self.id, {"": self.sample})
        return self


class DiscoveryExpect(Schema):
    issuer: str | None = None
    fund_ref: str | None = None
    requests: int = Field(ge=0)  # every request the lookup made, catalogue or file

    @model_validator(mode="after")
    def _both(self) -> Self:
        if (self.issuer is None) != (self.fund_ref is None):
            raise ValueError("a discovery finds an issuer with its reference, or nothing")
        return self


class DiscoveryCase(_Case):
    """services.prices.fetch.Sources.discover for a held fund with no registry row and no
    stored reference: the fund's name and ISIN, the recorded answers; what it finds, and how
    many requests that cost. A miss is no failure: the fund stays on its report price."""

    name: str
    isin: Isin
    answers: dict[str, str] = Field(default_factory=dict)
    expect: DiscoveryExpect

    @model_validator(mode="after")
    def _exists(self) -> Self:
        _recorded(self.id, self.answers)
        return self


class EcbHistoryCase(_Case):
    """ecb_fx's read of the ECB's full history ZIP (one CSV, newest first, „N/A“ cells, a
    trailing comma): the rates of the currencies named, oldest first, N/A days left out."""

    sample: str
    expect: dict[str, list[FxRate]]

    @model_validator(mode="after")
    def _exists(self) -> Self:
        _recorded(self.id, {"": self.sample})
        return self


# D174 amended 19 Nov 2026 (g): a first read whose NAV, in euros, differs from the depot
# report's price of the same day by more than this share of the report's price stores nothing.
NAV_CHECK_TOLERANCE = Decimal("0.02")


class GuardExpect(Schema):
    checked_on: date | None = None  # the day compared; None when no day can be compared
    refused: bool


class GuardCase(_Case):
    """The first-read check (D174 amended 19 Nov 2026 (g)): the newest NAV day for which the
    depot's report also stored a price and an ECB rate on or before it exists (a EUR NAV
    needs none) is compared in euros; above NAV_CHECK_TOLERANCE the fund's file is refused."""

    navs: list[NavPoint] = Field(min_length=1)
    rates: list[FxRate] = Field(default_factory=list)
    reports: list[StoredPrice] = Field(default_factory=list)
    expect: GuardExpect

    def recompute(self) -> GuardExpect:
        report = {r.on: r.price_eur for r in self.reports}
        for point in sorted(self.navs, key=lambda n: n.on, reverse=True):
            if point.on not in report:
                continue
            if point.currency == "EUR":
                eur = point.nav
            elif any(r.on <= point.on for r in self.rates):
                eur = _to_eur(point.nav, point.on, self.rates)[1]
            else:
                continue
            gap = abs(eur - report[point.on]) / report[point.on]
            return GuardExpect(checked_on=point.on, refused=gap > NAV_CHECK_TOLERANCE)
        return GuardExpect(refused=False)

    @model_validator(mode="after")
    def _recomputed(self) -> Self:
        if self.recompute() != self.expect:
            raise ValueError(f"{self.id}: the rule gives {self.recompute()}")
        return self


class IssuerNavFixture(_Fixture):
    cases: list[IssuerNavCase] = Field(min_length=1)
    parse_cases: list[ParseCase] = Field(default_factory=list)
    read_cases: list[ReadCase] = Field(default_factory=list)
    catalogue_cases: list[CatalogueCase] = Field(default_factory=list)
    discovery_cases: list[DiscoveryCase] = Field(default_factory=list)
    ecb_history_cases: list[EcbHistoryCase] = Field(default_factory=list)
    guard_cases: list[GuardCase] = Field(default_factory=list)

    @model_validator(mode="after")
    def _samples(self) -> Self:
        parsed = {c.id: c.expect for c in self.parse_cases}
        for case in self.cases:
            if case.sample is None:
                continue
            if case.sample not in parsed or parsed[case.sample].error is not None:
                raise ValueError(f"{case.id}: {case.sample} is no parse case with rows")
            if sorted(parsed[case.sample].navs, key=lambda n: n.on) != sorted(
                case.navs, key=lambda n: n.on
            ):
                raise ValueError(f"{case.id}: navs differ from the parse of {case.sample}")
        return self


# --- exchange_price.yaml: Lang & Schwarz exchange prices (D264) -------------------------------

# D264 (1): the adapters whose issuer gives only its latest NAV; such a fund is asked once for
# its exchange history. Written here as the contract, not read from the adapters.
LATEST_ONLY_ISSUERS = frozenset({"landg"})
# D264 (7): a stored daily price more than this share of the report's price away raises the
# card, as the first-read check's tolerance (D174 amended 19 Nov 2026 (g)).
REPORT_GAP_TOLERANCE = Decimal("0.02")


class SearchExpect(Schema):
    instrument_id: int | None = Field(default=None, gt=0)
    error: str | None = None  # SourceError.kind

    @model_validator(mode="after")
    def _one(self) -> Self:
        if (self.instrument_id is None) == (self.error is None):
            raise ValueError("a search case expects an instrument id or an error")
        return self


class SearchCase(_Case):
    """lang_schwarz.instrument over a recorded search answer (the real layout, invented
    values): exactly one entry whose `isin` is the fund's gives its `instrumentId`."""

    isin: Isin
    sample: str
    expect: SearchExpect

    @model_validator(mode="after")
    def _exists(self) -> Self:
        _recorded(self.id, {"": self.sample})
        return self


class ExchangePoint(Schema):
    on: date
    price_eur: PriceEur


class HistoryExpect(Schema):
    points: list[ExchangePoint] = Field(default_factory=list)  # oldest first
    error: str | None = None

    @model_validator(mode="after")
    def _one(self) -> Self:
        if (self.error is None) == (not self.points):
            raise ValueError("a history case expects points or an error")
        for point in self.points:
            if point.on.weekday() >= 5:
                raise ValueError(f"a weekend day is never stored ({point.on})")
            if point.price_eur != point.price_eur.quantize(Decimal("0.000001")):
                raise ValueError(f"a price has six places at most ({point.price_eur})")
        return self


class HistoryCase(_Case):
    """lang_schwarz.history over a recorded chart answer, read on `today` (UTC): the past
    weekdays, oldest first, each price quantized to six places half up."""

    isin: Isin
    sample: str
    today: date
    expect: HistoryExpect

    @model_validator(mode="after")
    def _exists(self) -> Self:
        _recorded(self.id, {"": self.sample})
        if any(p.on >= self.today for p in self.expect.points):
            raise ValueError(f"{self.id}: a point on or after today is never stored")
        return self


class SelectionCase(_Case):
    """D264 (1): whether a held fund asks Lang & Schwarz, from its name, the issuer source it
    has (the registry's or the discovered one, None for none) and whether an exchange price
    of it is stored: `daily` every run, `history` once, `none` never this run."""

    name: str
    issuer: str | None = None
    exchange_stored: bool = False
    expect: Literal["daily", "history", "none"]

    def recompute(self) -> str:
        from hausbuch.services.prices.issuer_nav import ADAPTERS

        if self.issuer is not None:
            latest_only = self.issuer in LATEST_ONLY_ISSUERS
            return "history" if latest_only and not self.exchange_stored else "none"
        if any(adapter.names_brand(self.name) for adapter in ADAPTERS.values()):
            return "none"
        return "daily"

    @model_validator(mode="after")
    def _recomputed(self) -> Self:
        if self.recompute() != self.expect:
            raise ValueError(f"{self.id}: the rule gives {self.recompute()}")
        return self


class ExchangePrecedenceCase(_Case):
    """D264 (4): date first, then SOURCE_PRECEDENCE, with exchange_close below a NAV and a
    report's own day."""

    prices: list[PriceRow] = Field(min_length=1)
    on: date
    expect: PriceSourceKind

    @model_validator(mode="after")
    def _recomputed(self) -> Self:
        best = _price_on(self.prices, self.on)
        if best is None or best.source != self.expect:
            raise ValueError(f"{self.id}: the rule gives {best}")
        return self


class ReportCard(Schema):
    on: date
    source: PriceSourceKind
    report_price: PriceEur
    price: PriceEur
    gap_percent: Decimal  # one place, half up


class ReportCase(_Case):
    """D264 (7): the newest day a depot report priced the fund; its issuer_nav row of that day,
    else its exchange_close row, more than REPORT_GAP_TOLERANCE of the report's price away
    raises one card, unless a person typed a price (user) for that day."""

    prices: list[PriceRow] = Field(min_length=1)
    expect: ReportCard | None

    def recompute(self) -> ReportCard | None:
        reports = [p for p in self.prices if p.source == PriceSourceKind.STATEMENT]
        if not reports:
            return None
        on = max(p.on for p in reports)
        if any(p.on == on and p.source == PriceSourceKind.USER for p in self.prices):
            return None
        report = max(p.price_eur for p in reports if p.on == on)  # one report a day here
        for source in (PriceSourceKind.ISSUER_NAV, PriceSourceKind.EXCHANGE_CLOSE):
            rows = [p for p in self.prices if p.on == on and p.source == source]
            if not rows:
                continue
            price = rows[0].price_eur
            gap = abs(price - report) / report
            if gap <= REPORT_GAP_TOLERANCE:
                return None
            percent = (gap * 100).quantize(Decimal("0.1"), ROUND_HALF_UP)
            return ReportCard(
                on=on, source=source, report_price=report, price=price, gap_percent=percent
            )
        return None

    @model_validator(mode="after")
    def _recomputed(self) -> Self:
        if self.recompute() != self.expect:
            raise ValueError(f"{self.id}: the rule gives {self.recompute()}")
        return self


class ExchangePriceFixture(_Fixture):
    search_cases: list[SearchCase] = Field(min_length=1)
    history_cases: list[HistoryCase] = Field(min_length=1)
    selection_cases: list[SelectionCase] = Field(min_length=1)
    precedence_cases: list[ExchangePrecedenceCase] = Field(min_length=1)
    guard_cases: list[GuardCase] = Field(min_length=1)
    report_cases: list[ReportCase] = Field(min_length=1)

    @model_validator(mode="after")
    def _eur_only(self) -> Self:
        if any(n.currency != "EUR" for c in self.guard_cases for n in c.navs):
            raise ValueError("an exchange price is in euros")
        return self


# --- net_worth.yaml: services.net_worth over a fixture ledger (D167 (4)) --------------------

_CLASS_OF_KIND = {
    AccountKind.BANK_CURRENT: NetWorthClass.BANK,
    AccountKind.BANK_SAVINGS: NetWorthClass.BANK,
    AccountKind.DEPOT: NetWorthClass.DEPOT,
    AccountKind.EXCHANGE: NetWorthClass.CRYPTO,
}


class ValuedPosition(Schema):
    asset: str
    units: Quantity
    price_eur: PriceEur | None = None
    source: PriceSourceKind | None = None
    price_on: date | None = None
    cash: bool = False

    @model_validator(mode="after")
    def _priced(self) -> Self:
        if self.cash == (self.price_eur is not None):
            raise ValueError(f"{self.asset}: a price unless it is cash")
        return self

    @property
    def value(self) -> Decimal:
        if self.cash:
            return self.units
        return (self.units * self.price_eur).quantize(_CENT, ROUND_HALF_UP)


class WorthAccount(Schema):
    id: str
    kind: AccountKind
    shares: dict[str, Fraction]
    balance: Money | None = None
    positions: list[ValuedPosition] = Field(default_factory=list)

    @model_validator(mode="after")
    def _shape(self) -> Self:
        if sum(self.shares.values()) != 1:
            raise ValueError(f"{self.id}: shares sum to 1")
        if (self.kind in BANK_ACCOUNT_KINDS) != (self.balance is not None):
            raise ValueError(f"{self.id}: a bank account has a balance, others positions")
        return self


class WorthProperty(Schema):
    shares: dict[str, Fraction]
    estimate: Money
    loan_balance: Money


class SnapshotExpect(Schema):
    account: str
    asset: str | None
    value_eur: Money


class NetWorthExpect(Schema):
    pending: str | None = None
    by_class: dict[NetWorthClass, Money]
    by_owner: dict[str, Money]
    total: Money
    snapshots: list[SnapshotExpect]


def _split(amount: Decimal, shares: dict[str, Fraction]) -> dict[str, Decimal]:
    parts = {}
    for owner, share in shares.items():
        exact = Fraction(amount) * share
        if (exact * 100).denominator != 1:
            raise ValueError(f"{amount} × {share} is not a whole number of cents")
        parts[owner] = Decimal(exact.numerator) / Decimal(exact.denominator)
    return parts


class NetWorthFixture(Schema):
    on: date
    owners: list[str] = Field(min_length=1)
    accounts: list[WorthAccount] = Field(min_length=1)
    property: WorthProperty
    expect: NetWorthExpect

    def recompute(self) -> NetWorthExpect:
        by_class = dict.fromkeys(NetWorthClass, Decimal("0.00"))
        by_owner = dict.fromkeys(self.owners, Decimal("0.00"))
        snapshots = []

        def add(cls: NetWorthClass, amount: Decimal, shares: dict[str, Fraction]) -> None:
            by_class[cls] += amount
            for owner, part in _split(amount, shares).items():
                by_owner[owner] += part

        for account in self.accounts:
            cls = _CLASS_OF_KIND[account.kind]
            if account.balance is not None:
                add(cls, account.balance, account.shares)
                snapshots.append(
                    SnapshotExpect(account=account.id, asset=None, value_eur=account.balance)
                )
            for position in account.positions:
                add(cls, position.value, account.shares)
                snapshots.append(
                    SnapshotExpect(
                        account=account.id, asset=position.asset, value_eur=position.value
                    )
                )
        add(NetWorthClass.PROPERTY, self.property.estimate, self.property.shares)
        add(NetWorthClass.LIABILITIES, -self.property.loan_balance, self.property.shares)
        total = sum(by_class.values(), Decimal(0))
        if total != sum(by_owner.values(), Decimal(0)):
            raise ValueError("the owners' figures sum to the total")
        return NetWorthExpect(
            pending=self.expect.pending,
            by_class=by_class,
            by_owner=by_owner,
            total=total,
            snapshots=snapshots,
        )

    @model_validator(mode="after")
    def _recomputed(self) -> Self:
        if self.recompute() != self.expect:
            raise ValueError(f"net worth recomputes to {self.recompute()}")
        if any(set(a.shares) - set(self.owners) for a in self.accounts):
            raise ValueError("a share names an owner of the workspace")
        return self


# --- net_worth_before_handover.yaml: the advance and the paid-out loan (D265) ----------------

_ADVANCE_CATEGORIES = frozenset(
    {AllocationCategory.PURCHASE_PRICE, AllocationCategory.HH_INVESTMENT_PROPERTY}
)


class HandoverProperty(Schema):
    label: str
    purchase_price: Money
    notarized_on: date
    purchase_date: date  # the handover
    shares: dict[str, Fraction]

    @model_validator(mode="after")
    def _shape(self) -> Self:
        if sum(self.shares.values()) != 1:
            raise ValueError("the property's shares sum to 1")
        if self.purchase_date < self.notarized_on:
            raise ValueError("the handover is on or after the notarized day")
        return self


class HandoverLoan(Schema):
    lender: str
    principal: Money
    nominal_rate: Decimal
    monthly_payment: Money
    disbursed_on: date
    first_payment_on: date
    interest_only_before_first_payment: bool


class HandoverAccount(Schema):
    id: str
    kind: AccountKind
    purpose: AccountPurpose


class HandoverAllocation(Schema):
    id: str
    booked: date
    account: str
    category: AllocationCategory
    amount: Money
    property: bool = False  # names the fixture's property (property_id)
    loan: bool = False  # names the fixture's loan (loan_id)
    status: Literal["confirmed", "superseded"] = "confirmed"


class PropertyLineExpect(Schema):
    kind: Literal["advance", "estimate"]
    value_eur: Money


class LoanLineExpect(Schema):
    value_eur: Money | None  # None: not valued, counted nowhere
    estimate: bool


class HandoverExpect(Schema):
    property_line: PropertyLineExpect | None
    loan_line: LoanLineExpect | None
    property_net: Money
    by_owner: dict[str, Money]
    todos: list[str]  # NetWorthTodoCode values


class HandoverCase(Schema):
    name: str
    on: date
    without: list[str] = Field(default_factory=list)  # allocation ids left out of the ledger
    expect: HandoverExpect


class HandoverInvariant(Schema):
    before: date
    after: date
    own_money: Money


class NetWorthBeforeHandoverFixture(Schema):
    pending: str | None = None
    owners: list[str] = Field(min_length=1)
    property: HandoverProperty
    loan: HandoverLoan
    accounts: list[HandoverAccount] = Field(min_length=1)
    allocations: list[HandoverAllocation] = Field(min_length=1)
    cases: list[HandoverCase] = Field(min_length=1)
    invariant: HandoverInvariant

    def _ledger(self, case: HandoverCase) -> list[HandoverAllocation]:
        return [a for a in self.allocations if a.id not in case.without]

    def recompute(self, case: HandoverCase) -> HandoverExpect:
        purposes = {a.id: a.purpose for a in self.accounts}
        prop, loan, on = self.property, self.loan, case.on
        booked = [a for a in self._ledger(case) if a.status == "confirmed" and a.booked <= on]
        todos: list[str] = []
        if on >= prop.purchase_date:
            if on >= loan.first_payment_on:
                raise ValueError("the fixture stops before the loan's first payment")
            property_line = PropertyLineExpect(kind="estimate", value_eur=prop.purchase_price)
            loan_line = LoanLineExpect(value_eur=-loan.principal, estimate=True)
        else:
            paid = -sum(
                (
                    a.amount
                    for a in booked
                    if a.property
                    and a.category in _ADVANCE_CATEGORIES
                    and (
                        a.category is AllocationCategory.PURCHASE_PRICE
                        or purposes[a.account] is AccountPurpose.PRIVATE
                    )
                ),
                Decimal("0.00"),
            )
            property_line = (
                PropertyLineExpect(kind="advance", value_eur=min(paid, prop.purchase_price))
                if paid > 0
                else None
            )
            loan_line = None
            if on >= loan.disbursed_on:
                payouts = [
                    a.amount
                    for a in booked
                    if a.loan and a.category is AllocationCategory.LOAN_DISBURSEMENT
                ]
                if payouts:
                    owed = min(sum(payouts, Decimal("0.00")), loan.principal)
                    loan_line = LoanLineExpect(value_eur=-owed, estimate=False)
                else:
                    loan_line = LoanLineExpect(value_eur=None, estimate=False)
                    todos.append("net_worth.loan_payout_missing")
        by_owner = dict.fromkeys(self.owners, Decimal("0.00"))
        net = Decimal("0.00")
        for value in (
            None if property_line is None else property_line.value_eur,
            None if loan_line is None else loan_line.value_eur,
        ):
            if value is None:
                continue
            net += value
            for owner, part in _split(value, prop.shares).items():
                by_owner[owner] += part
        return HandoverExpect(
            property_line=property_line,
            loan_line=loan_line,
            property_net=net,
            by_owner=by_owner,
            todos=todos,
        )

    @model_validator(mode="after")
    def _recomputed(self) -> Self:
        accounts = {a.id for a in self.accounts}
        ids = {a.id for a in self.allocations}
        if len(ids) != len(self.allocations):
            raise ValueError("allocation ids are unique")
        for a in self.allocations:
            if a.account not in accounts:
                raise ValueError(f"{a.id}: an account of the fixture")
            if a.loan and a.category is not AllocationCategory.LOAN_DISBURSEMENT:
                raise ValueError(f"{a.id}: only a payout names the loan here")
        if set(self.property.shares) - set(self.owners):
            raise ValueError("a share names an owner of the workspace")
        by_day: dict[date, HandoverExpect] = {}
        for case in self.cases:
            if set(case.without) - ids:
                raise ValueError(f"{case.name}: `without` names allocations of the fixture")
            if case.expect != self.recompute(case):
                raise ValueError(f"{case.name} recomputes to {self.recompute(case)}")
            if sum(case.expect.by_owner.values()) != case.expect.property_net:
                raise ValueError(f"{case.name}: the owners' parts sum to the property's net")
            if not case.without:
                by_day[case.on] = case.expect
        inv = self.invariant
        if inv.after != self.property.purchase_date or (inv.after - inv.before).days != 1:
            raise ValueError("the invariant compares the handover day with the day before")
        paid_that_day = -sum(
            (
                a.amount
                for a in self.allocations
                if a.status == "confirmed"
                and a.booked == inv.after
                and a.category
                in (AllocationCategory.PURCHASE_PRICE, AllocationCategory.LOAN_DISBURSEMENT)
            ),
            Decimal("0.00"),
        )
        if paid_that_day != inv.own_money:
            raise ValueError(f"the own money paid on {inv.after} is {paid_that_day}")
        if inv.before not in by_day or inv.after not in by_day:
            raise ValueError("the invariant's days are cases of the full ledger")
        if by_day[inv.after].property_net != by_day[inv.before].property_net + inv.own_money:
            raise ValueError("the handover day's net = the day before's + the own money paid")
        return self


MODELS: dict[str, type[Schema]] = {
    "ownership": OwnershipFixture,
    "household_categories": HouseholdCategoriesFixture,
    "fints_slots": FintsSlotsFixture,
    "merchant_pattern": MerchantPatternFixture,
    "payee_identity": PayeeIdentityFixture,
    "matching_order": MatchingOrderFixture,
    "transfers": TransfersFixture,
    "private_cost_link": PrivateCostLinkFixture,
    "depot_lines": DepotLinesFixture,
    "depot_statement_trades": DepotStatementTradesFixture,
    "holdings_reconcile": HoldingsFixture,
    "quirion_documents": QuirionFixture,
    "bison_csv": ExchangeFixture,
    "binance_csv": BinanceFixture,
    "kraken_csv": KrakenFixture,
    "dkb_csv": DkbFixture,
    "card_pdf": CardFixture,
    "card_pdf_consors": ConsorsFixture,
    "dkb_pdf": DkbPdfFixture,
    "carried_iban": CarriedIbanFixture,
    "narrow_rule": NarrowRuleFixture,
    "valuation": ValuationFixture,
    "issuer_nav": IssuerNavFixture,
    "exchange_price": ExchangePriceFixture,
    "net_worth": NetWorthFixture,
    "net_worth_before_handover": NetWorthBeforeHandoverFixture,
}


@cache
def load(name: str) -> Schema:
    return MODELS[name].model_validate(raw(name))
