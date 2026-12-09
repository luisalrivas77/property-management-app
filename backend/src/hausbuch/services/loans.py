"""Loan commands: current-state row plus loan.* events in the same transaction (D4).

The repayment schedule is computed from the stored terms on every read, never stored (D10).
Principal and disbursement date are the loan.disbursed milestone, so update_loan leaves them;
they change only through correct_disbursement, which appends a correcting loan.disbursed.
Loan events carry the property's History scope. Creating a loan, or changing what the loan
matcher reads, queues rematch_waiting for the instalments already waiting in the inbox.

The paying account (phase 10 §7.41 (a), D577, D578): the own bank account the instalments
leave from, chosen by the person through update_loan (a loan.updated with the old and new
account id, so a change is a correction on the record) and proposed by loan_paying_account
from the confirmed instalments while none is chosen; never stored without that choice.
"""

from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Row, func, insert, select, update

from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import allocation as allocation_table
from hausbuch.db.tables import loan as loan_table
from hausbuch.db.tables import property_ as property_table
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.jobs import enqueue
from hausbuch.rules.loan_schedule import build_schedule, initial_repayment_rate
from hausbuch.rules.net_worth import loan_balance
from hausbuch.schemas.enums import BANK_ACCOUNT_KINDS, EntityType
from hausbuch.schemas.events import EventType, LoanCreated, LoanDisbursed, Updated
from hausbuch.schemas.loan import (
    Loan,
    LoanCreate,
    LoanPayingAccount,
    LoanPayingAccountProposal,
    LoanSchedule,
    LoanSummary,
    LoanTerms,
)

from .context import CommandContext
from .errors import NotFoundError
from .events import append_event, diff_changes, latest_in_chain, milestone_root
from .iban import protect_iban
from .lookup import require_row
from .owners import UNSET, Unset

_TERMS = tuple(LoanTerms.model_fields)
_CREATE_FIELDS = set(LoanCreate.model_fields) - {"account_iban"}


def create_loan(
    ctx: CommandContext, data: LoanCreate, *, iban_key: bytes, signed_on: date | None = None
) -> Loan:
    """The loan row plus loan.created (History date = signed_on, when given) and
    loan.disbursed (disbursed_on, amount = principal)."""
    if signed_on is not None and signed_on > data.disbursed_on:
        raise ValueError("a loan cannot be paid out before its contract is signed")
    account = None if data.account_iban is None else protect_iban(data.account_iban, iban_key)
    require_row(ctx.conn, property_table, EntityType.PROPERTY, data.property_id)
    row = ctx.conn.execute(
        insert(loan_table)
        .values(
            workspace_id=ctx.workspace_id,
            **data.model_dump(exclude={"account_iban"}),
            account_iban_masked=None if account is None else account.masked,
            account_iban_hmac=None if account is None else account.hmac,
            created_at=ctx.now,
            updated_at=ctx.now,
        )
        .returning(*loan_table.c)
    ).one()
    loan = _to_loan(row)
    terms, scope = loan.terms, {"property_id": loan.property_id}
    append_event(
        ctx,
        EventType.LOAN_CREATED,
        loan.id,
        LoanCreated(
            lender=loan.lender,
            principal=terms.principal,
            nominal_rate=terms.nominal_rate,
            monthly_payment=terms.monthly_payment,
            first_payment_on=terms.first_payment_on,
            fixed_until=terms.fixed_until,
            follow_up_rate=terms.follow_up_rate,
            interest_only_before_first_payment=terms.interest_only_before_first_payment,
        ),
        effective_date=signed_on,
        **scope,
    )
    append_event(
        ctx,
        EventType.LOAN_DISBURSED,
        loan.id,
        LoanDisbursed(amount=terms.principal),
        effective_date=terms.disbursed_on,
        **scope,
    )
    _rematch_waiting(ctx, loan.id)
    return loan


def update_loan(
    ctx: CommandContext,
    loan_id: UUID,
    *,
    lender: str | Unset = UNSET,
    contract_number: str | None | Unset = UNSET,
    nominal_rate: Decimal | Unset = UNSET,
    monthly_payment: Decimal | Unset = UNSET,
    first_payment_on: date | Unset = UNSET,
    fixed_until: date | None | Unset = UNSET,
    follow_up_rate: Decimal | None | Unset = UNSET,
    interest_only_before_first_payment: bool | Unset = UNSET,
    account_iban: str | None | Unset = UNSET,
    paying_account_id: UUID | None | Unset = UNSET,
    iban_key: bytes | None = None,
) -> Loan:
    """Change only the fields passed (None clears an optional one). The account IBAN shows in
    the event as its mask only. No-op if nothing changes. `paying_account_id` (D577) must name
    an own bank account (current or savings) of the workspace; it books no waiting line."""
    requested = {
        name: value
        for name, value in (
            ("lender", lender),
            ("contract_number", contract_number),
            ("nominal_rate", nominal_rate),
            ("monthly_payment", monthly_payment),
            ("first_payment_on", first_payment_on),
            ("fixed_until", fixed_until),
            ("follow_up_rate", follow_up_rate),
            ("interest_only_before_first_payment", interest_only_before_first_payment),
        )
        if value is not UNSET
    }
    account = None
    if account_iban is not UNSET and account_iban is not None:
        if iban_key is None:
            raise ValueError("iban_key is required to change a loan's account IBAN")
        account = protect_iban(account_iban, iban_key)

    row = require_row(ctx.conn, loan_table, EntityType.LOAN, loan_id, for_update=True)
    current = _to_loan(row)
    fields = set(requested)
    flat = _flat(current)
    old = {name: flat[name] for name in fields}
    # Validate the result as a whole loan, with the same rules as on create.
    new = LoanCreate.model_validate({name: flat[name] for name in _CREATE_FIELDS} | requested)
    values = new.model_dump(include=fields)
    if not diff_changes(old, values):
        values = {}
    if paying_account_id is not UNSET and paying_account_id != row.paying_account_id:
        if paying_account_id is not None:
            _require_bank_account(ctx.conn, paying_account_id)
        values["paying_account_id"] = paying_account_id
    if account_iban is not UNSET:
        new_hmac = None if account is None else account.hmac
        if new_hmac != row.account_iban_hmac:
            values["account_iban_masked"] = None if account is None else account.masked
            values["account_iban_hmac"] = new_hmac
    if not values:
        return current

    updated_row = ctx.conn.execute(
        update(loan_table)
        .where(loan_table.c.id == loan_id)
        .values(**values, updated_at=ctx.now)
        .returning(*loan_table.c)
    ).one()
    updated = _to_loan(updated_row)
    shown = fields | ({"account_iban_masked"} if "account_iban_hmac" in values else set())
    shown |= {"paying_account_id"} & set(values)
    before = flat | {
        "account_iban_masked": current.account_iban_masked,
        "paying_account_id": current.paying_account_id,
    }
    after = _flat(updated) | {
        "account_iban_masked": updated.account_iban_masked,
        "paying_account_id": updated.paying_account_id,
    }
    changes = diff_changes(
        {name: before[name] for name in shown}, {name: after[name] for name in shown}
    )
    append_event(
        ctx,
        EventType.LOAN_UPDATED,
        loan_id,
        Updated(changes=changes),
        property_id=updated.property_id,
    )
    if set(values) - _NOT_MATCHED:
        _rematch_waiting(ctx, loan_id)
    return updated


def correct_disbursement(
    ctx: CommandContext,
    loan_id: UUID,
    *,
    new_date: date | None = None,
    principal: Decimal | None = None,
) -> Loan:
    """Correct the loan.disbursed milestone: the payout date and/or the principal (None keeps
    the recorded value). Updates the row, so the schedule follows it, and appends a correcting
    loan.disbursed against the latest event of its chain. The loan as a whole must pass
    create's rules, and it cannot be paid out before its contract date (loan.created).
    No-op (no write, no event) if nothing changes."""
    row = require_row(ctx.conn, loan_table, EntityType.LOAN, loan_id, for_update=True)
    current = _to_loan(row)
    flat = _flat(current)
    changes = {
        "disbursed_on": current.terms.disbursed_on if new_date is None else new_date,
        "principal": current.terms.principal if principal is None else principal,
    }
    LoanCreate.model_validate({name: flat[name] for name in _CREATE_FIELDS} | changes)
    if all(flat[name] == value for name, value in changes.items()):
        return current
    signed = latest_in_chain(ctx.conn, milestone_root(ctx.conn, EventType.LOAN_CREATED, loan_id).id)
    if signed.effective_date is not None and signed.effective_date > changes["disbursed_on"]:
        raise ValueError("a loan cannot be paid out before its contract is signed")

    latest = latest_in_chain(
        ctx.conn, milestone_root(ctx.conn, EventType.LOAN_DISBURSED, loan_id).id
    )
    updated_row = ctx.conn.execute(
        update(loan_table)
        .where(loan_table.c.id == loan_id)
        .values(**changes, updated_at=ctx.now)
        .returning(*loan_table.c)
    ).one()
    updated = _to_loan(updated_row)
    append_event(
        ctx,
        EventType.LOAN_DISBURSED,
        loan_id,
        LoanDisbursed(amount=updated.terms.principal),
        property_id=updated.property_id,
        effective_date=updated.terms.disbursed_on,
        corrects_event_id=latest.id,
    )
    _rematch_waiting(ctx, loan_id)  # the schedule follows the payout date and principal
    return updated


def get_loan(conn: Connection, loan_id: UUID) -> Loan | None:
    row = conn.execute(select(loan_table).where(loan_table.c.id == loan_id)).one_or_none()
    return None if row is None else _to_loan(row)


def list_loans(conn: Connection, property_id: UUID) -> list[Loan]:
    rows = conn.execute(
        select(loan_table)
        .where(loan_table.c.property_id == property_id)
        .order_by(loan_table.c.disbursed_on, loan_table.c.id)
    )
    return [_to_loan(r) for r in rows]


def loan_schedule(conn: Connection, loan_id: UUID) -> LoanSchedule:
    """The repayment schedule from the stored terms (rules.loan_schedule.build_schedule).
    Raises RuleError loan.payment_does_not_cover_interest for a loan that never amortizes."""
    loan = get_loan(conn, loan_id)
    if loan is None:
        raise NotFoundError(EntityType.LOAN, loan_id)
    return build_schedule(loan.terms)


def loan_summary(conn: Connection, loan_id: UUID, *, on: date) -> LoanSummary:
    """The loan page's Restschuld on `on` and its anfängliche Tilgung (phase 10, mockup 25).
    The balance is rules.net_worth.loan_balance over the schedule of the stored terms, as the
    net worth computes a loan's line (services/net_worth._from_handover), and None before the
    payout. The stored terms, not a scenario's follow-up rate: the page shows this schedule.
    Raises RuleError like loan_schedule for terms that never amortise."""
    loan = get_loan(conn, loan_id)
    if loan is None:
        raise NotFoundError(EntityType.LOAN, loan_id)
    terms = loan.terms
    return LoanSummary(
        balance_today=balance_on(terms, on),
        balance_on=on,
        initial_repayment_rate=initial_repayment_rate(terms),
    )


def loan_paying_account(conn: Connection, loan_id: UUID) -> LoanPayingAccount:
    """GET /loans/{id}/paying-account (D577, D578): the account chosen and its name, and while
    none is chosen the proposal: the own account the latest confirmed instalment of this loan
    left (a confirmed allocation naming the loan on an outgoing line), with how many of the
    loan's confirmed instalments left it. Instalments from two accounts propose the one paid
    from last. Two statements."""
    row = require_row(conn, loan_table, EntityType.LOAN, loan_id)
    if row.paying_account_id is not None:
        label = conn.execute(
            select(account_table.c.label).where(account_table.c.id == row.paying_account_id)
        ).scalar_one()
        return LoanPayingAccount(account_id=row.paying_account_id, label=label, proposal=None)
    a, t, acc = allocation_table, transaction_table, account_table
    paid = (
        select(
            t.c.account_id,
            func.count(func.distinct(t.c.id)).label("instalments"),
            func.max(t.c.booking_date).label("last_paid_on"),
        )
        .select_from(a.join(t, t.c.id == a.c.transaction_id))
        .where(
            a.c.loan_id == loan_id,
            a.c.status == "confirmed",
            t.c.amount < 0,
            t.c.excluded_as_duplicate_of.is_(None),
        )
        .group_by(t.c.account_id)
        .subquery()
    )
    found = conn.execute(
        select(paid.c.account_id, paid.c.instalments, paid.c.last_paid_on, acc.c.label)
        .join(acc, acc.c.id == paid.c.account_id)
        .where(acc.c.kind.in_([k.value for k in BANK_ACCOUNT_KINDS]))
        .order_by(paid.c.last_paid_on.desc(), paid.c.instalments.desc(), paid.c.account_id)
        .limit(1)
    ).first()
    proposal = (
        None
        if found is None
        else LoanPayingAccountProposal(
            account_id=found.account_id,
            label=found.label,
            instalments=found.instalments,
            last_paid_on=found.last_paid_on,
        )
    )
    return LoanPayingAccount(account_id=None, label=None, proposal=proposal)


def _require_bank_account(conn: Connection, account_id: UUID) -> None:
    """The paying account is an own current or savings account of this workspace (D577)."""
    found = require_row(conn, account_table, EntityType.ACCOUNT, account_id)
    if found.kind not in {k.value for k in BANK_ACCOUNT_KINDS}:
        raise ValueError("a loan is paid from a current or savings account")


def balance_on(terms: LoanTerms, on: date) -> Decimal | None:
    """What is owed on `on` by the schedule of `terms` (rules.net_worth.loan_balance), None
    before the payout; loan_summary's and the Immobilien card's (phase 10 D535). Raises
    RuleError like build_schedule for terms that never amortise."""
    entries = build_schedule(terms).entries
    if on < terms.disbursed_on:
        return None
    return loan_balance(entries, terms.principal, terms.disbursed_on, on)


def _flat(loan: Loan) -> dict[str, Any]:
    return {
        "property_id": loan.property_id,
        "lender": loan.lender,
        "contract_number": loan.contract_number,
        **loan.terms.model_dump(),
    }


def _to_loan(row: Row) -> Loan:
    values = dict(row._mapping)
    terms = {name: values.pop(name) for name in _TERMS}
    values.pop("account_iban_hmac")
    return Loan.model_validate(values | {"terms": terms})


# The loan matcher reads the account IBAN hash, the lender's name and the schedule terms; a
# change to anything else (the contract number, the mask beside the hash) books no waiting
# line.
# The paying account (D577) is the household's side of the line: the matcher never reads it.
_NOT_MATCHED = frozenset({"contract_number", "account_iban_masked", "paying_account_id"})


def _rematch_waiting(ctx: CommandContext, loan_id: UUID) -> None:
    """Queue rematch_waiting: instalments imported before the loan (or before this change)
    may now fit its schedule (phase-2.md §8.1)."""
    enqueue.enqueue_rematch_waiting(
        ctx.conn, workspace_id=ctx.workspace_id, kind=enqueue.TRIGGER_LOAN, entity_id=loan_id
    )
