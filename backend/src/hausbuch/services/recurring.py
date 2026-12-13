"""The recurring payments on read (docs/phases/phase-10.md §7.9 (b) 5; D296). Every figure
comes from rules/recurring over the confirmed private lines; the only stored input is a
person's answers (services.spending_marks). The search for payments that may be one-off
(§7.9 (c) 1, D297, GET /household/one-off-candidates) went with phase 10 §7.12 (b), D307:
the one-offs are categories now, and a single payment is marked from its detail panel.

- **The lines**: every confirmed, non-zero allocation of a private account's line that is no
  duplicate, booked from 1 Jan 2026 (the household's bank history, §7.9 (b) 1) to `today`,
  with its account, payee and purpose; its code as the household month counts it (D234's
  recode applied by rules.health.month.cashflow_rows, the one place it lives).
- **GET /household/one-off-marks?transaction_id=** and **GET /household/one-offs?month=**
  moved to services.judgements with phase 10 §7.18 (D334); GET /household/one-off-codes
  went with the switch (§7.18 (f) 2).
- **GET /household/recurring**: rules.recurring.recurring over those lines, the series
  answers and each payment's newest judgement under the AI gate (services.judgements; the
  AI's subscriptions, source `ai`, D335), as of `today` (Berlin). A series' state and the
  yearly detection read the day, so the kept answer's key (it holds the Berlin day, §7.4)
  covers it. The state also reads how
  far each private account's lines reach (D296 amended 24 Nov 2026): the newest booking date
  of any line on it that is no duplicate, up to `today`, whatever its status or sign.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import Connection, func, select

from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import allocation as allocation_table
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.rules.health.month import cashflow_rows
from hausbuch.rules.recurring import SeriesMark, SpendingLine, recurring
from hausbuch.rules.recurring.series import Groups, PayeeAnswer, SeriesJudged, counted_groups
from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.enums import AllocationStatus
from hausbuch.schemas.health import MonthLine
from hausbuch.schemas.recurring import RecurringPayments

from .household import _private_lines, _purchase_cost

if TYPE_CHECKING:
    from .plan_inputs import PlanInputs
from .spending_marks import HISTORY_START, one_off_marked, payee_marks, series_marks


def spending_lines(conn: Connection, today: date) -> list[SpendingLine]:
    """The confirmed private lines from HISTORY_START to `today` (see the module), oldest
    booking first."""
    a, t, acc = allocation_table.c, transaction_table.c, account_table.c
    out = []
    for r in conn.execute(
        select(
            a.id,
            a.category,
            a.amount,
            _purchase_cost().label("purchase_cost"),
            t.id.label("transaction_id"),
            t.booking_date,
            t.counterparty_name,
            t.purpose,
            acc.id.label("account_id"),
            acc.label.label("account_label"),
        )
        .join(transaction_table, t.id == a.transaction_id)
        .join(account_table, acc.id == t.account_id)
        .where(
            a.transaction_id.in_(_private_lines(HISTORY_START, today).scalar_subquery()),
            a.status == AllocationStatus.CONFIRMED.value,
            a.amount != 0,
        )
        .order_by(t.booking_date, t.id, a.id)
    ):
        # the database's own values, so not validated again (phase 10 §7.29 (d): 1 200 lines)
        line = MonthLine.model_construct(
            allocation_id=r.id,
            category=AllocationCategory(r.category),
            amount=r.amount,
            purchase_cost=bool(r.purchase_cost),
        )
        ((category, _),) = cashflow_rows([line])
        out.append(
            SpendingLine(
                allocation_id=r.id,
                transaction_id=r.transaction_id,
                account_id=r.account_id,
                account_label=r.account_label,
                booked_on=r.booking_date,
                payee=r.counterparty_name,
                purpose=r.purpose,
                category=category,
                amount=r.amount,
            )
        )
    return out


def payee_texts(
    conn: Connection, allocation_ids: Collection[UUID]
) -> dict[UUID, tuple[str | None, str | None]]:
    """Phase 10 §7.54, D657: per allocation its transaction's payee and purpose, as
    `spending_lines` reads them, in one read; an id not found is left out."""
    if not allocation_ids:
        return {}
    a, t = allocation_table.c, transaction_table.c
    rows = conn.execute(
        select(a.id, t.counterparty_name, t.purpose)
        .join(transaction_table, t.id == a.transaction_id)
        .where(a.id.in_(list(allocation_ids)))
    )
    return {r.id: (r.counterparty_name, r.purpose) for r in rows}


def accounts_through(conn: Connection, today: date) -> dict[UUID, date]:
    """Per private account the newest booking date of a line on it from HISTORY_START to
    `today`, any line that is no duplicate (see the module)."""
    t = transaction_table.c
    rows = conn.execute(
        select(t.account_id, func.max(t.booking_date))
        .where(t.id.in_(_private_lines(HISTORY_START, today).scalar_subquery()))
        .group_by(t.account_id)
    )
    return {account_id: day for account_id, day in rows}


@dataclass(frozen=True)
class RecurringInputs:
    """The database side of the recurring payments as of one day: the lines, the series
    answers and how far each private account reaches. Lever-free, so services.plan_inputs may
    keep it per data version and day (GET /household-budget's fixed payments, §7.10 (c))."""

    lines: tuple[SpendingLine, ...]
    marks: tuple[SeriesMark, ...]
    through: tuple[tuple[UUID, date], ...]
    # Phase 10 D335: each payment's newest judgement under the AI gate (none while closed)
    judged: tuple[tuple[UUID, SeriesJudged], ...] = ()
    # Phase 10 §7.35 (a): the payee answers in the order stored, a person's „Abo“ among them
    payees: tuple[PayeeAnswer, ...] = ()
    # D459 (amended after the review of 8 Dec 2026): the payments a person marked „Einmalig“,
    # which never set a `mark` series' amount
    one_offs: frozenset[UUID] = frozenset()


def recurring_inputs(conn: Connection, today: date) -> RecurringInputs:
    from .judgements import counted_judgements, series_judged  # they import this module

    return RecurringInputs(
        lines=tuple(spending_lines(conn, today)),
        marks=tuple(series_marks(conn)),
        through=tuple(accounts_through(conn, today).items()),
        judged=tuple(series_judged(counted_judgements(conn)).items()),
        payees=tuple(payee_marks(conn)),
        one_offs=one_off_marked(conn),
    )


def recurring_found(inputs: "PlanInputs", today: date) -> RecurringPayments:
    """`recurring_from` over the kept inputs, kept itself per data version and day (phase 10
    §7.24 (b) 7, D361): the Budget, the plan's reserve need and every „Behalten“ read find the
    same series, which a preview asked six times. Never changed by a reader."""
    return inputs.part(
        ("recurring_found",),
        lambda _c: recurring_from(
            inputs.part(("recurring",), lambda c: recurring_inputs(c, today)),
            today,
            recurring_groups(inputs, today),
        ),
    )


def recurring_groups(inputs: "PlanInputs", today: date) -> Groups:
    """The joined payee groups of the kept lines (rules.recurring.series counted_groups), kept
    per data version and day (phase 10 §7.55 3, D660): the series and the payee names read the
    same groups, computed once."""
    return inputs.part(
        ("recurring_groups",),
        lambda _c: counted_groups(
            inputs.part(("recurring",), lambda c: recurring_inputs(c, today)).lines
        ),
    )


def recurring_from(
    inputs: RecurringInputs, today: date, groups: Groups | None = None
) -> RecurringPayments:
    """rules.recurring over the inputs, as GET /household/recurring computes it; `groups` the
    lines' counted groups when the caller has them."""
    return recurring(
        inputs.lines,
        inputs.marks,
        today=today,
        history_start=HISTORY_START,
        accounts_through=dict(inputs.through),
        judged=dict(inputs.judged),
        payees=inputs.payees,
        one_offs=inputs.one_offs,
        groups=groups,
    )


def recurring_payments(conn: Connection, today: date) -> RecurringPayments:
    """GET /household/recurring (see the module): the kept series the Budget, the plan and
    „Behalten“ read (`recurring_found`), so the route computes them at most once per data
    version and day, and not again after a write to a table they do not read (phase 10
    §7.29 (d)); the same answer as `recurring_from(recurring_inputs(conn, today), today)`."""
    from .plan_inputs import PlanInputs  # services.plan_inputs reads this module

    return recurring_found(PlanInputs(conn, today), today)
