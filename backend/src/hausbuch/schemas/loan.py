"""Loan terms and the deterministic repayment schedule derived from them."""

from datetime import date
from typing import Self
from uuid import UUID

from pydantic import ConfigDict, Field, model_validator

from .common import IbanInput, MaskedIban, Money, MutableRecord, PositiveMoney, Rate, Schema


class LoanTerms(Schema):
    """Everything the schedule is computed from. Input to rules.loan_schedule."""

    principal: PositiveMoney
    nominal_rate: Rate  # p.a., fraction
    monthly_payment: PositiveMoney  # annuity (Zins + Tilgung)
    disbursed_on: date
    first_payment_on: date
    fixed_until: date | None = None  # end of Zinsbindung
    # Rate after fixed_until. Null = keep nominal_rate (the "today's rate" default).
    follow_up_rate: Rate | None = None
    # Before first_payment_on the lender charges interest only, outside the schedule (a loan
    # paid out in parts); the annuity schedule starts at first_payment_on (rules.loan_schedule).
    interest_only_before_first_payment: bool = False

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.first_payment_on <= self.disbursed_on:
            raise ValueError("first_payment_on must be after disbursed_on")
        if self.fixed_until is not None and self.fixed_until < self.first_payment_on:
            raise ValueError("fixed_until must not be before first_payment_on")
        if self.follow_up_rate is not None and self.fixed_until is None:
            raise ValueError("follow_up_rate needs fixed_until")
        return self


class LoanCreate(LoanTerms):
    # Validation errors never echo input: IBANs must not reach a log or an API error.
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    property_id: UUID
    lender: str = Field(min_length=1)
    contract_number: str | None = None
    account_iban: IbanInput | None = None


class Loan(MutableRecord):
    property_id: UUID
    lender: str
    contract_number: str | None
    account_iban_masked: MaskedIban | None
    terms: LoanTerms
    # Phase 10 §7.41 (a), D577: the own account the instalments are paid from, as chosen.
    paying_account_id: UUID | None = None


class ScheduleEntry(Schema):
    """interest = opening_balance * (nominal * (interest_days - follow_up_days)
    + follow_up * follow_up_days) / 360, rounded half-up (principle 2: traceable)."""

    number: int = Field(ge=1)
    due_on: date
    rate: Rate  # the rate in force on the period's last day
    interest_days: int = Field(ge=0)  # 30E/360 days the period accrues
    # Of those, days after fixed_until, charged at the follow-up rate (which is the nominal
    # rate when no follow_up_rate is set). 0 before the switch, interest_days after it.
    follow_up_days: int = Field(ge=0)
    opening_balance: Money
    interest: Money  # Schuldzinsen: deductible
    principal: Money  # Tilgung: not deductible
    payment: Money
    closing_balance: Money

    @model_validator(mode="after")
    def _days(self) -> Self:
        if self.follow_up_days > self.interest_days:
            raise ValueError("follow_up_days cannot exceed interest_days")
        return self


class YearTotals(Schema):
    """Per calendar year of due_on. Interest here is what Anlage V will reconcile against."""

    year: int
    interest: Money
    principal: Money
    payment: Money
    closing_balance: Money


class LoanSchedule(Schema):
    entries: list[ScheduleEntry]
    years: list[YearTotals]


class LoanSummary(Schema):
    """GET /loans/{id}/summary (phase 10, mockup 25): the loan page's two figures the stored
    terms do not state. balance_today: what is owed on balance_on (today, Berlin time) by the
    schedule of the stored terms, rules.net_worth.loan_balance as the net worth reads it; None
    before the payout (balance_on < disbursed_on). initial_repayment_rate: the anfängliche
    Tilgung, rules.loan_schedule.initial_repayment_rate; None outside a Rate's range."""

    balance_today: Money | None
    balance_on: date
    initial_repayment_rate: Rate | None


class LoanPayingAccountProposal(Schema):
    """The own account the loan's confirmed instalments were paid from (D578): the one the
    latest of them left, with how many of them left it."""

    account_id: UUID
    label: str
    instalments: int = Field(ge=1)
    last_paid_on: date


class LoanPayingAccount(Schema):
    """GET /loans/{id}/paying-account (phase 10 §7.41 (a), D577, D578): the account chosen, its
    name, and a proposal while none is chosen (never stored without the person's choice)."""

    account_id: UUID | None
    label: str | None
    proposal: LoanPayingAccountProposal | None
