"""Shapes of tests/fixtures/phase10/rest_of_year.yaml (phase 10 §7.28 (f), (g), D388, D389) and
fund_price_sources.yaml (§7.28 (a), D383), registered in fixture_models_phase10.MODELS.
tests/rules/test_rest_of_year.py and tests/rules/test_fund_sources.py replay the rules on every
case."""

from __future__ import annotations

from datetime import date

from pydantic import Field, model_validator

from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.common import Money, Schema

# --- rest_of_year ----------------------------------------------------------------------------


class RentIn(Schema):
    from_: date = Field(alias="from")
    cold: Money
    nk: Money


class TenancyIn(Schema):
    id: str
    start: date
    end: date | None = None
    rent_due_day: int = Field(ge=1, le=31)
    included: bool = False  # operating costs included in the rent: no NK row
    rents: list[RentIn]


class EntryIn(Schema):
    due_on: date
    interest: Money
    principal: Money


class LoanIn(Schema):
    id: str
    entries: list[EntryIn]


class PaidIn(Schema):
    """Lines the running year counts (§11, as its figures do), flagged recurring or not, with a
    service period or not: one payment per listed month (a month listed twice is two payments).
    `months` are the lines' booking months (January for a line of an earlier year)."""

    category: AllocationCategory
    of: str | None = None  # a tenancy's or a loan's id; None when the line names neither
    amount: Money  # signed, as booked
    months: list[int]

    @model_validator(mode="after")
    def _months(self) -> PaidIn:
        if any(not 1 <= m <= 12 for m in self.months):
            raise ValueError("a month outside 1–12")
        return self


class CostIn(Schema):
    category: AllocationCategory
    last: date
    amount: Money  # signed, as booked (a cost −)
    cadence: int = Field(ge=1, le=12)
    first: date | None = None  # the category's first booking; None: before the year


class RowOut(Schema):
    month: int = Field(ge=1, le=12)
    category: AllocationCategory
    amount: Money
    basis: str  # the tenancy's or loan's id, or the cost line's category


class RestExpect(Schema):
    through_month: int | None
    months: list[int]
    rows: list[RowOut]
    rent_in: Money
    umlagen_in: Money
    loan_payments: Money
    other_costs: Money
    net_cash: Money

    @model_validator(mode="after")
    def _months_are_the_rows(self) -> RestExpect:
        if self.months != sorted({r.month for r in self.rows}):
            raise ValueError("months are the rows' months, ascending")
        return self


class RestCase(Schema):
    id: str
    today: date
    first_month: int = Field(ge=1, le=12)
    # the first month a line counted in the year belongs to (§7.28 (g)); None: none is counted
    booked_from: int | None = Field(default=None, ge=1, le=12)
    tenancies: list[TenancyIn]
    loans: list[LoanIn]
    paid: list[PaidIn]
    costs: list[CostIn]
    expect: RestExpect


class PaymentIn(Schema):
    month: int = Field(ge=1, le=12)
    amount: Money


class RateExpect(Schema):
    months: int = Field(ge=0)
    rate: Money | None


class RateCase(Schema):
    id: str
    payments: list[PaymentIn]
    expect: RateExpect


class RestOfYearFixture(Schema):
    cases: list[RestCase]
    loan_rates: list[RateCase]


# --- fund_price_sources ------------------------------------------------------------------------


class FundIn(Schema):
    name: str
    isin: str | None
    chosen: str | None = None
    registry_issuer: str | None = None
    stored_issuer: str | None = None
    exchange_stored: bool = False
    branded: list[str] = Field(default_factory=list)


class OffersExpect(Schema):
    proposed: str | None
    offers: list[str]


class OffersCase(Schema):
    id: str
    fund: FundIn
    expect: OffersExpect


class FundSourcesFixture(Schema):
    issuers: list[str]
    cases: list[OffersCase]

    @model_validator(mode="after")
    def _known(self) -> FundSourcesFixture:
        keys = {*self.issuers, "ls_tc"}
        for case in self.cases:
            named = [case.fund.chosen, case.fund.registry_issuer, case.fund.stored_issuer]
            if any(k is not None and k not in keys for k in named + case.fund.branded):
                raise ValueError(f"{case.id}: an issuer outside `issuers`")
        return self
