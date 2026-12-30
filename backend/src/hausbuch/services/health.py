"""The household's key figures: the reads behind them (docs/phases/phase-9.md §4, D230–D234;
phase 9 step 1). The arithmetic is rules/health/; this module reads the stored rows and
hands the rules plain facts.

- `rental_months(conn, first, last)`: §4.1's `RentalMonth` per property and calendar month:
  the confirmed, non-zero allocations of the accounts of purpose `rental` booked in the
  month (D230: the booking date, never §11), summed by phase 4's own category sets
  (rules.performance.year_figures, imported, never copied): the income blocks signed as
  `_signed_in` sums them (a refund to a tenant lowers its block), the cost blocks and
  `invested` as magnitudes as `_signed_out` does, `loan_disbursement` signed as booked (a
  payout is positive). A row is the property's it names; a row with no property is the
  property of its account (the one property the account's current rows name, else the
  workspace's only property, as the Anlage V draft reads such rows); one no property can be
  given (an account carrying rows of several properties) is not guessed but listed in
  `unattributed`, so the caller can say so. Every property owned in the month gets a row,
  zero when nothing was booked.
- `closed_month_facts(conn, months, today)`: what `rules.health.window.closed` reads for
  each month (D231, §4.4, Q-O133) as `MonthFacts`, failing closed: see `CoverageAccount`.
- `read_months`, `health`, `health_months`, `net_worth_series` (§13): the household month
  of rules.health.month.household_month over the Haushalt screen's own private month and
  the rental blocks; the window of the closed months; the key figures over it. GET /health
  takes the reserve and the split from today's net worth and the debt figures from the
  window's newest month-end (its stored run, else that day on read); the free cash is the
  window's mean of each month's F (D244; rules/plan/surplus is step 2's).
- `store_snapshot`, `store_missing_snapshots` (D242, §5.5): a closed month's figures as of
  that month, the reserve, debt and split from the newest run of its month-end, stored with
  `rule_version` (the SHA-256 of rules/health/ and rules/plan/) and its
  `health.snapshot_stored` event, one write at a time per workspace (an advisory lock).
- `health_check` (D259 amended, §16.1): each stored month recomputed from the stored rows
  with the run and the reserve levers it names, figure by figure within the tolerances.
"""

import calendar
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from functools import cache
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from sqlalchemy import Connection, Row, and_, exists, func, insert, or_, select

import hausbuch.rules as rules_package
from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import allocation as allocation_table
from hausbuch.db.tables import bank_sync as sync_table
from hausbuch.db.tables import health_snapshot as health_snapshot_table
from hausbuch.db.tables import household_scenario as household_scenario_table
from hausbuch.db.tables import property_ as property_table
from hausbuch.db.tables import statement_import as import_table
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.rules.budget.account_split import AccountSplitInput, compute_account_split
from hausbuch.rules.budget.budget import need_spending
from hausbuch.rules.budget.differences import (
    compared_by_group,
    compared_group,
    compared_rows,
    differences,
)
from hausbuch.rules.budget.invest_budget import (
    CardSettlementCandidate,
    InvestmentLine,
    compute_invest_budget,
)
from hausbuch.rules.categories import CATEGORY_LABEL
from hausbuch.rules.errors import (
    BANK_BALANCE_DRIFT,
    HEALTH_MONTH_END_INCOMPLETE,
    HEALTH_MONTH_END_MISSING,
    HEALTH_MONTH_NOT_CLOSED,
    HEALTH_RANGE_INVALID,
)
from hausbuch.rules.health.bands import bands_todos, lights, proposals, with_texts
from hausbuch.rules.health.figures import (
    debt,
    reserve,
    reserve_origin,
    savings_rate,
    series,
    split,
)
from hausbuch.rules.health.month import _role, cashflow_rows, household_month, rental_month
from hausbuch.rules.health.window import closed, window, window_todos
from hausbuch.rules.investment_split import PURCHASE_KINDS
from hausbuch.rules.net_worth import FIRST_MONTH_END
from hausbuch.rules.performance.year_figures import (
    INTEREST,
    INVESTED,
    OTHER_INCOME,
    PRINCIPAL,
    RENT,
    RUNNING,
    UMLAGEN_IN,
    UMLAGEN_OUT,
)
from hausbuch.rules.valuation import STALE_AFTER_DAYS
from hausbuch.rules.verdict.verdict import verdict
from hausbuch.schemas.allocation import AllocationCategory, TransferLegSource
from hausbuch.schemas.bank_sync import SyncStatus
from hausbuch.schemas.enums import (
    BANK_ACCOUNT_KINDS,
    AccountKind,
    AccountPurpose,
    AllocationStatus,
    EntityType,
    ImportStatus,
)
from hausbuch.schemas.events import EventType, HealthSnapshotStored
from hausbuch.schemas.health import (
    AccountCoverage,
    AccountInvestmentSplit,
    ClosedMonth,
    ClosedReasonCode,
    Debt,
    EstimateSource,
    ExactShare,
    GroupPayment,
    Health,
    HealthCheckInput,
    HealthCheckOneOff,
    HealthCheckResult,
    HealthCheckRow,
    HealthMonthView,
    HealthSnapshot,
    HealthSnapshotFigures,
    HealthSnapshotOutcome,
    HealthSnapshotResult,
    HealthTodo,
    HealthTodoCode,
    HouseholdMonth,
    InvestBudget,
    LateBooking,
    MoneyMove,
    MonthDifferences,
    MonthFacts,
    MonthLine,
    NetWorthPoint,
    NetWorthSince,
    RentalMonth,
    Reserve,
    ReserveBalance,
    ReserveOrigin,
    RunTotals,
    SavingsRate,
    Window,
    month_of,
)
from hausbuch.schemas.household import HouseholdCashflow, HouseholdGroup
from hausbuch.schemas.net_worth import (
    NetWorth,
    NetWorthLine,
    NetWorthLineKind,
    NetWorthRun,
    NetWorthTodo,
    NetWorthTodoCode,
    SnapshotOutcome,
)
from hausbuch.schemas.plan import HouseholdLevers, ReserveAccounts
from hausbuch.schemas.recurring import SpendingMarkAnswer

from . import carried_iban as carried
from . import plan_inputs
from .allocations import user_id
from .context import CommandContext
from .documents import LOCAL_TIME_ZONE
from .errors import NotFoundError, RuleViolationError
from .events import append_event
from .household import (
    PrivateMonth,
    first_private_month,
    month_bounds,
    months_between,
    private_months,
)
from .net_worth import (
    capture_month_end,
    last_month_end,
    latest_run,
    list_runs,
    merge_transit,
    month_end_figure,
    month_end_figures,
    net_worth,
    shares_on,
    stored_run,
)
from .plan_inputs import PlanInputs
from .reminders import idle_cards
from .scenarios import estimate_on_day
from .transfers import (
    _current_links,
    extra_ibans,
    import_covers_to,
    list_links,
    open_transfers,
    saving_moves,
)
from .transfers import _first_days as history_starts

ZERO = Decimal("0.00")
C = AllocationCategory
_LINK_MARGIN = timedelta(days=7)

# --- The rental block (§4.1) -------------------------------------------------------------

# Every category a RentalMonth block sums (rules.health.month.rental_month decides which).
_COUNTED = (
    RENT | OTHER_INCOME | UMLAGEN_IN | UMLAGEN_OUT | RUNNING | INTEREST | PRINCIPAL | INVESTED
) | {C.LOAN_DISBURSEMENT}


@dataclass(frozen=True)
class RentalMonths:
    """`months`: per calendar month in the range, one RentalMonth per property, by label.
    `unattributed`: per month, the allocation ids of counted rows no property could be
    given; they are in no RentalMonth."""

    months: dict[str, list[RentalMonth]]
    unattributed: dict[str, list[UUID]] = field(default_factory=dict)


def _account_property(conn: Connection, properties: Sequence[UUID]) -> dict[UUID, UUID]:
    """The property a rental account's row without a property belongs to: the one property
    the account's current rows name, else the workspace's only property."""
    a, t, acc = allocation_table.c, transaction_table.c, account_table.c
    named: dict[UUID, set[UUID]] = defaultdict(set)
    for account_id, property_id in conn.execute(
        select(t.account_id, a.property_id)
        .join(transaction_table, t.id == a.transaction_id)
        .join(account_table, acc.id == t.account_id)
        .where(
            acc.purpose == AccountPurpose.RENTAL.value,
            a.status != AllocationStatus.SUPERSEDED.value,
            a.property_id.is_not(None),
        )
        .distinct()
    ):
        named[account_id].add(property_id)
    rental = conn.execute(select(acc.id).where(acc.purpose == AccountPurpose.RENTAL.value))
    out = {}
    for (account_id,) in rental:
        names = named.get(account_id, set())
        if len(names) == 1:
            out[account_id] = next(iter(names))
        elif not names and len(properties) == 1:
            out[account_id] = properties[0]
    return out


def rental_months(conn: Connection, first: str, last: str) -> RentalMonths:
    """§4.1 for every calendar month from `first` to `last` ("YYYY-MM", inclusive)."""
    months = months_between(first, last)
    if not months:
        return RentalMonths(months={})
    start, end = month_bounds(months[0])[0], month_bounds(months[-1])[1]
    p = property_table.c
    properties = conn.execute(
        select(p.id, p.label, p.purchase_date, p.ownership_ended_on).order_by(p.label, p.id)
    ).all()
    by_account = _account_property(conn, [r.id for r in properties])
    a, t, acc = allocation_table.c, transaction_table.c, account_table.c
    rows = conn.execute(
        select(a.id, a.amount, a.category, a.property_id, t.account_id, t.booking_date)
        .join(transaction_table, t.id == a.transaction_id)
        .join(account_table, acc.id == t.account_id)
        .where(
            acc.purpose == AccountPurpose.RENTAL.value,
            a.status == AllocationStatus.CONFIRMED.value,
            a.amount != 0,
            a.category.in_([c.value for c in _COUNTED]),
            t.excluded_as_duplicate_of.is_(None),
            t.booking_date >= start,
            t.booking_date <= end,
        )
        .order_by(t.booking_date, t.id, a.id)
    ).all()
    lines: dict[tuple[str, UUID], list[MonthLine]] = defaultdict(list)
    unattributed: dict[str, list[UUID]] = defaultdict(list)
    for r in rows:
        month = month_of(r.booking_date)
        property_id = r.property_id or by_account.get(r.account_id)
        if property_id is None:
            unattributed[month].append(r.id)
            continue
        lines[(month, property_id)].append(
            MonthLine(allocation_id=r.id, category=C(r.category), amount=r.amount)
        )
    out: dict[str, list[RentalMonth]] = {}
    for month in months:
        m_start, m_end = month_bounds(month)
        out[month] = [
            rental_month(month, prop.id, lines.get((month, prop.id), []))
            for prop in properties
            if (month, prop.id) in lines
            or (
                prop.purchase_date is not None
                and prop.purchase_date <= m_end
                and (prop.ownership_ended_on is None or prop.ownership_ended_on >= m_start)
            )
        ]
    return RentalMonths(months=out, unattributed=dict(unattributed))


# --- Closed months (D231, §4.4, Q-O133) --------------------------------------------------

COVERED_KINDS = BANK_ACCOUNT_KINDS | {AccountKind.CREDIT_CARD}


@dataclass(frozen=True)
class CoverageAccount:
    """One account D231 (a) checks for coverage: every bank account and credit card of purpose
    private or rental. A depot's cash lines do count in the household month, and a waiting one
    keeps its month open (`_lines_waiting`); its statements are not required to reach the
    month's last day, coverage stays on bank accounts and cards (review finding 4, decided by
    the coordinator). An exchange's or a wallet's movements are not bank lines and do not count.

    - `first_day`: the first booking day of its lines of reconciled imports (None: no history
      at all, so no month is covered).
    - `covered_to`: the last day its history covers in full, None when nothing does: the later
      of (a) each reconciled import's last booking day, or the day before it when the import
      was made on or before that day (an export made during a day may miss that day's later
      bookings), or, for a reconciled import whose file states a period (`period_end`, a card
      statement's „Zeitraum“) ending on or after its last booking, that period's end when the
      import was made after it, else the day before the import was made (phase 10 D650,
      amending D231 (a): a reconciled statement balances from its opening to its closing over
      what it covers, so no line of it is missing; transfers.import_covers_to, which
      transfers._last_days reads too), and
      (b) each successful FinTS run's requested_to less one day (a run fetches
      through the moment it ran, so only a fetch after a day covers it, D231 (a)). A reconciled
      import is a gap-free chain from the anchor (a missing statement leaves the next one
      unreconciled, phase 6 D176), so no month inside it is a hole. A quiet account with no
      line after the month's last days stays uncovered until its next line or fetch.
    - `idle`: a credit card idle by phase 5 D122 amended (6) (services.reminders.idle_cards):
      covered for any month.
    - `own_opening`: the account's opening balance is its earliest reconciled statement's own
      opening, dated the day before that statement's first booking (§4.4: the account did not
      exist in the app's history before); False when the statement states no opening (a CSV,
      a sync) or the anchor was typed."""

    account_id: UUID
    label: str
    kind: AccountKind
    purpose: AccountPurpose
    first_day: date | None
    covered_to: date | None
    idle: bool
    own_opening: bool


def _covered_to(conn: Connection, ids: Sequence[UUID]) -> dict[UUID, date]:
    s, b = import_table.c, sync_table.c
    found: dict[UUID, date] = {}

    def keep(account_id: UUID, day: date) -> None:
        found[account_id] = max(found.get(account_id, day), day)

    for account_id, last, period_end, created_at in conn.execute(
        select(s.account_id, s.last_booking_on, s.period_end, s.created_at).where(
            s.account_id.in_(ids),
            s.status == ImportStatus.RECONCILED.value,
            s.last_booking_on.is_not(None),
        )
    ):
        # The one rule _last_days reads too (D231 (a), D650).
        keep(account_id, import_covers_to(last, period_end, created_at))
    # The runs transfers._last_days counts: one that ended nothing_new, or done with a
    # reconciled import.
    for account_id, requested_to in conn.execute(
        select(b.account_id, b.requested_to)
        .outerjoin(import_table, import_table.c.id == b.import_id)
        .where(
            b.account_id.in_(ids),
            b.requested_to.is_not(None),
            or_(
                b.status == SyncStatus.NOTHING_NEW.value,
                and_(b.status == SyncStatus.DONE.value, s.status == ImportStatus.RECONCILED.value),
            ),
        )
    ):
        keep(account_id, requested_to - timedelta(days=1))
    return found


def _own_opening(conn: Connection, accounts: Sequence) -> set[UUID]:  # noqa: ANN001
    s = import_table.c
    earliest = {
        r.account_id: r
        for r in conn.execute(
            select(s.account_id, s.first_booking_on, s.declared_opening)
            .where(
                s.account_id.in_([r.id for r in accounts]),
                s.status == ImportStatus.RECONCILED.value,
                s.first_booking_on.is_not(None),
            )
            .distinct(s.account_id)
            .order_by(s.account_id, s.first_booking_on, s.created_at, s.id)
        )
    }
    out = set()
    for r in accounts:
        first = earliest.get(r.id)
        if (
            first is not None
            and first.declared_opening is not None
            and r.opening_balance_on == first.first_booking_on - timedelta(days=1)
            and r.opening_balance == first.declared_opening
        ):
            out.add(r.id)
    return out


def coverage_accounts(conn: Connection) -> tuple[CoverageAccount, ...]:
    """Every account D231 (a) checks, by label, with its coverage (see CoverageAccount)."""
    acc = account_table.c
    accounts = conn.execute(
        select(
            acc.id, acc.label, acc.kind, acc.purpose, acc.opening_balance, acc.opening_balance_on
        )
        .where(
            acc.kind.in_([k.value for k in COVERED_KINDS]),
            acc.purpose.in_([AccountPurpose.PRIVATE.value, AccountPurpose.RENTAL.value]),
        )
        .order_by(acc.label, acc.id)
    ).all()
    if not accounts:
        return ()
    ids = [r.id for r in accounts]
    firsts = history_starts(conn)
    covered = _covered_to(conn, ids)
    idle = idle_cards(conn)
    own = _own_opening(conn, accounts)
    return tuple(
        CoverageAccount(
            account_id=r.id,
            label=r.label,
            kind=AccountKind(r.kind),
            purpose=AccountPurpose(r.purpose),
            first_day=firsts.get(r.id),
            covered_to=covered.get(r.id),
            idle=r.id in idle,
            own_opening=r.id in own,
        )
        for r in accounts
    )


def _lines_waiting(conn: Connection, start: date, end: date) -> dict[str, int]:
    """Per month the lines no confirmed allocation explains on every account whose lines feed
    the household month (review finding 4): each account of purpose private or rental,
    whatever its kind, so a depot's cash line waiting in Zu prüfen keeps its month open too."""
    a, t, acc = allocation_table.c, transaction_table.c, account_table.c
    confirmed = exists().where(
        a.transaction_id == t.id, a.status == AllocationStatus.CONFIRMED.value
    )
    feeding = select(acc.id).where(
        acc.purpose.in_([AccountPurpose.PRIVATE.value, AccountPurpose.RENTAL.value])
    )
    counts: dict[str, int] = defaultdict(int)
    for (day,) in conn.execute(
        select(t.booking_date).where(
            t.account_id.in_(feeding.scalar_subquery()),
            t.excluded_as_duplicate_of.is_(None),
            t.booking_date >= start,
            t.booking_date <= end,
            ~confirmed,
        )
    ):
        counts[month_of(day)] += 1
    return counts


def _coverage(account: CoverageAccount) -> AccountCoverage:
    return AccountCoverage(
        account_id=account.account_id,
        label=account.label,
        credit_card=account.kind is AccountKind.CREDIT_CARD,
        first_day=account.first_day,
        covered_to=account.covered_to,
        idle=account.idle,
        own_opening=account.own_opening,
    )


def closed_month_facts(
    conn: Connection, months: Sequence[str], today: date
) -> dict[str, MonthFacts]:
    """D231's facts for each month ("YYYY-MM"), read once for all of them (GET
    /transfers/open is computed once and bucketed by the leg's booking month), as
    rules.health.window.closed reads them.

    `lines_waiting`: the month's lines on every account feeding the household month (each
    private or rental account, a depot's cash account included; the coverage check stays on
    the bank accounts and cards) that no confirmed allocation
    explains (whatever their import's state, 0 € lines, pending lines and the later line of a
    possible duplicate included: wider than Zu prüfen's list, which shows an unreconciled
    import or a duplicate as one card). `transfers_open`: the euro transfer legs booked in the
    month that GET /transfers/open lists (a leg inside its window that has a counterpart, or
    past it without one); a coin leg (no euro amount) moves no figure of the household month
    and is not counted."""
    if not months:
        return {}
    accounts = [_coverage(a) for a in coverage_accounts(conn)]
    start, end = month_bounds(min(months))[0], month_bounds(max(months))[1]
    waiting = _lines_waiting(conn, start, end)
    legs: dict[str, int] = defaultdict(int)
    for item in open_transfers(conn, today):
        if item.leg.amount is not None and start <= item.leg.booked_on <= end:
            legs[month_of(item.leg.booked_on)] += 1
    return {
        month: MonthFacts(
            month=month,
            accounts=accounts,
            lines_waiting=waiting.get(month, 0),
            transfers_open=legs.get(month, 0),
        )
        for month in months
    }


# --- The household month and the window (§4.2, D231) ---------------------------------------

FIRST_MONTH = month_of(FIRST_MONTH_END)  # the household's bank history starts in Jan 2026
MAX_MONTHS = 24  # GET /health/months reads at most two years at once
CENT = Decimal("0.01")


@dataclass(frozen=True)
class MonthRead:
    """One calendar month on read: the household month (with sources), its rental blocks
    (the debt figures' interest), whether it is closed (D231), and the private accounts' month
    it was read from (the plan's spending per code and the comparison's lines, D263)."""

    household: HouseholdMonth
    rental: list[RentalMonth]
    closed: ClosedMonth
    private: PrivateMonth
    # The payments counted as one-off (phase 10 §7.18 (f) 1, D334: decided per payment by
    # services.judgements; before, the ones a person marked, §7.9 (c) 2): the household month
    # counts them as one-off spending, and every reader of the private lines passes them on.
    one_off_ids: frozenset[UUID] = field(default_factory=frozenset)
    # The codes counted as one-off: none since D334 (D307's codes and their switches no
    # longer count); kept so every reader passes the month's own set on unchanged.
    one_off_codes: frozenset[AllocationCategory] = frozenset()


@dataclass(frozen=True)
class MonthInputs:
    """What read_months reads from the database for its months, before any rule runs: the
    payments marked one-off, the private accounts' months, the rental blocks and the closed
    months' facts. Lever-independent rows only, so services.plan_inputs may keep them for a
    data version (phase 10 §7.10 (b)); months_from_inputs turns them into MonthReads."""

    marked: frozenset[UUID]
    private: Mapping[str, PrivateMonth]
    rental: RentalMonths
    facts: Mapping[str, MonthFacts]


def read_month_inputs(
    conn: Connection,
    months: Sequence[str],
    today: date,
    inputs: PlanInputs | None = None,
) -> MonthInputs:
    """read_months' reads for `months` (consecutive, oldest first, at least one). `marked`:
    the payments counted as one-off (phase 10 D334, services.judgements), read through the last
    month's end when that is after `today`, so a line the months count is always decided.

    Phase 10 §7.23 (a) 1 (D350): every page's shared read. The private months, the rental
    blocks and the months' facts are read once over one span, from the bank history's first
    month (or the first month asked, when earlier) to the running month (or the last month
    asked, when later), kept per data version (services.plan_inputs, `inputs` when the caller
    has one), and each call takes its months from it: each month's rows depend on that month
    alone, so a month read in the span is the month read alone."""
    from .judgements import one_off_ids  # it reads services.recurring, which imports this

    inputs = PlanInputs(conn, today) if inputs is None else inputs
    first, last = months[0], months[-1]
    year, month = int(last[:4]), int(last[5:7])
    on = max(today, date(year, month, calendar.monthrange(year, month)[1]))
    span = (min(first, FIRST_MONTH), max(last, month_of(today)))
    marked = inputs.part(("one_off_ids", on), lambda c: one_off_ids(c, on))
    private = inputs.part(("private_months", span), lambda c: private_months(c, *span))
    rental = inputs.part(("rental_months", span), lambda c: rental_months(c, *span))
    facts = inputs.part(
        ("month_facts", span), lambda c: closed_month_facts(c, months_between(*span), today)
    )
    wanted = set(months)
    return MonthInputs(
        marked=marked,
        private={m: private[m] for m in months},
        rental=RentalMonths(
            months={m: rental.months[m] for m in months},
            unattributed={m: ids for m, ids in rental.unattributed.items() if m in wanted},
        ),
        facts={m: facts[m] for m in months},
    )


def read_months(
    conn: Connection,
    months: Sequence[str],
    today: date,
    one_off_codes: frozenset[AllocationCategory] | None = None,
) -> dict[str, MonthRead]:
    """`months` (consecutive, oldest first) on read: rules.health.month.household_month over
    the private accounts' month (services.household.private_months, the Haushalt screen's
    own read) and the rental blocks (rental_months), and rules.health.window.closed over
    the month's facts. The payments a person marked one-off (services.spending_marks, phase 10
    §7.9 (c) 2) are read once here and carried on every MonthRead. `one_off_codes`: the codes
    counted as one-off (phase 10 D307, `levers_one_off_codes` of the levers read); None reads
    the switches of the default household scenario in force."""
    if not months:
        return {}
    if one_off_codes is None:
        one_off_codes = levers_one_off_codes(household_levers(conn))
    return months_from_inputs(months, read_month_inputs(conn, months, today), one_off_codes)


def months_from_inputs(
    months: Sequence[str], inputs: MonthInputs, one_off_codes: frozenset[AllocationCategory]
) -> dict[str, MonthRead]:
    """read_months' rules over its reads (read_month_inputs): nothing is read here. The
    codes counted as one-off (phase 10 D307) are a lever, applied here by the rules, never
    kept with the inputs."""
    marked, private, rental, facts = inputs.marked, inputs.private, inputs.rental, inputs.facts
    out = {}
    for month in months:
        p = private[month]
        blocks = rental.months.get(month, [])
        out[month] = MonthRead(
            household=household_month(
                p.cashflow,
                blocks,
                lines=p.lines,
                link_sources=p.link_sources,
                one_off_ids=marked,
                one_off_codes=one_off_codes,
            ),
            rental=blocks,
            closed=closed(facts[month]),
            private=p,
            one_off_ids=marked,
            one_off_codes=one_off_codes,
        )
    return out


def levers_one_off_codes(levers: HouseholdLevers) -> frozenset[AllocationCategory]:
    """The codes counted as one-off under `levers`: none since phase 10 D334 (§7.18 (f) 2:
    one-off is decided per payment, services.judgements; the switch „Was als einmalig zählt“
    went). `levers.one_off_overrides` stays readable on stored rows and is no longer read."""
    del levers
    return frozenset()


def ended_months(today: date) -> list[str]:
    """Every month from January 2026 to the last one that has ended before `today`."""
    last = month_of(last_month_end(today))
    return months_between(FIRST_MONTH, last) if last >= FIRST_MONTH else []


def _window(reads: dict[str, MonthRead], up_to: str | None = None) -> Window:
    return window({m: r.closed.closed for m, r in reads.items() if up_to is None or m <= up_to})


# --- The levers (D248: the default household scenario in force) ----------------------------


def household_levers(conn: Connection, scenario_id: UUID | None = None) -> HouseholdLevers:
    """The levers of `scenario_id` (any row of the table, a withdrawn one included, so an
    old scenario can be looked at), else of the default household scenario in force (not
    withdrawn, not superseded; the newest when two are), else the defaults. The rows are
    written by services/household_scenarios.py (POST /household-scenarios, step 2), which
    keeps at most one default in force."""
    hs = household_scenario_table.c
    if scenario_id is not None:
        row = conn.execute(select(hs.levers).where(hs.id == scenario_id)).one_or_none()
        if row is None:
            raise NotFoundError(EntityType.HOUSEHOLD_SCENARIO, scenario_id)
        return HouseholdLevers.model_validate(row.levers)
    later = household_scenario_table.alias("later")
    row = conn.execute(
        select(hs.levers)
        .where(
            hs.is_default.is_(True),
            hs.withdrawn.is_(False),
            ~exists().where(later.c.supersedes_id == hs.id),
        )
        .order_by(hs.created_at.desc(), hs.id)
        .limit(1)
    ).one_or_none()
    return HouseholdLevers() if row is None else HouseholdLevers.model_validate(row.levers)


# --- The figures of a window (§5) -----------------------------------------------------------


@dataclass
class _Held:
    """One account's balance for the reserve while _reserve_balances adds it up."""

    label: str
    kind: AccountKind
    value: Decimal
    as_of: date


def _reserve_balances(conn: Connection, figure: NetWorth) -> list[ReserveBalance]:
    """Every valued account balance of a net worth, with its purpose and its owner shares
    on the figure's day. A depot's balance is its value on the day as the net worth reads
    it (phase 10 D304): its cash plus its valued positions at their price, dated by the
    oldest of its balance's day and its prices' days; a position the net worth does not
    value counts nowhere here either (the net worth's to-do names it). Any other position
    is no balance (an exchange's or a wallet's coins are never reserve)."""
    held: dict[UUID, _Held] = {}
    idle: set[UUID] = set()
    moving: dict[UUID, Decimal] = {}
    for line in figure.lines:
        if line.in_transit and line.account_id is not None and line.value_eur is not None:
            moving[line.account_id] = moving.get(line.account_id, ZERO) + line.value_eur
    for line in merge_transit(figure.lines):  # phase 6 D292 (3): one balance per account
        if line.account_id is None or line.account_kind is None or line.value_eur is None:
            continue
        if line.account_kind is AccountKind.EXCHANGE:
            continue  # phase 6 D708: money in transit to an exchange is no reserve balance
        if line.kind is NetWorthLineKind.ACCOUNT:
            day = line.as_of or figure.on
            # The net worth leaves `stale` off an old balance only for a card idle by phase 5
            # D122 amended (6) (services/net_worth: `a.id not in idle`), so that tells it here.
            old = (figure.on - day).days > STALE_AFTER_DAYS
            if line.account_kind is AccountKind.CREDIT_CARD and old and not line.stale:
                idle.add(line.account_id)
        elif line.kind is NetWorthLineKind.POSITION and line.account_kind is AccountKind.DEPOT:
            day = line.price_on or figure.on
        else:
            continue
        seen = held.get(line.account_id)
        if seen is None:
            held[line.account_id] = _Held(
                line.account_label or line.label, line.account_kind, line.value_eur, day
            )
        else:
            seen.value += line.value_eur
            seen.as_of = min(seen.as_of, day)
    ids = list(held)
    acc = account_table.c
    query = select(acc.id, acc.purpose).where(acc.id.in_(ids))
    purposes = {r.id: r.purpose for r in conn.execute(query)}
    shares = shares_on(conn, ids, figure.on)
    return [
        ReserveBalance(
            account_id=account_id,
            label=h.label,
            kind=h.kind,
            rental=purposes.get(account_id) == AccountPurpose.RENTAL.value,
            balance=h.value,
            as_of=h.as_of,
            idle=account_id in idle,
            in_transit=moving.get(account_id, ZERO),
            owners={
                owner: ExactShare(numerator=share.numerator, denominator=share.denominator)
                for owner, share in shares.get(account_id, {}).items()
            },
        )
        for account_id, h in held.items()
    ]


def estimate_sources(conn: Connection, figure: NetWorth) -> dict[UUID, EstimateSource]:
    """Per property with an estimate line: whether its estimate on the figure's day is the
    default scenario's „Wert heute“ or the purchase price (D239 (1)), decided as the net worth
    decided it (services.scenarios.estimate_on_day). Before the handover the line is the price
    paid so far, „Anzahlung Kaufpreis“ (phase 6 D265), and its source says so."""
    ids = {
        line.property_id
        for line in figure.lines
        if line.kind is NetWorthLineKind.PROPERTY and line.property_id is not None
    }
    if not ids:
        return {}
    p = property_table.c
    prices = conn.execute(
        select(p.id, p.purchase_price, p.purchase_date).where(p.id.in_(ids))
    ).all()
    return {
        r.id: (
            EstimateSource.ADVANCE
            if figure.on < r.purchase_date
            else estimate_on_day(conn, r.id, r.purchase_price, figure.on)[0].source
        )
        for r in prices
    }


@dataclass(frozen=True)
class KeyFigures:
    savings_rate: SavingsRate | None
    reserve: Reserve | None
    debt: Debt | None
    free_cash: Decimal | None


def _free_cash(months: Sequence[HouseholdMonth]) -> Decimal:
    """D244: mean private income − mean regular spending + mean C over the window, to the
    cent half-up: the mean of the months' F (F is linear in the three)."""
    total = sum((m.free_cash for m in months), Decimal("0.00"))
    return (total / len(months)).quantize(CENT, rounding=ROUND_HALF_UP)


def key_figures(
    conn: Connection,
    reads: dict[str, MonthRead],
    win: Window,
    levers: HouseholdLevers,
    *,
    balances: NetWorth,
    debt_figure: NetWorth | None,
    today: date,
    balance_rows: Sequence[ReserveBalance] | None = None,
) -> KeyFigures:
    """The flow figures over the window's months, None below three closed months (D231):
    the savings rate (D235), the reserve from `balances` (D237), the debt figures from
    `debt_figure` with the window's rental interest (D239) and the free cash (D244).
    `balance_rows`: `balances`' account balances as _reserve_balances reads them, when
    the caller has them (services.plan_inputs keeps them, phase 10 §7.10 (b)). The
    reserve's need reads each month's Notwendiges as the Budget places it (phase 10 D305:
    `levers.budget_class_overrides`, the month's one-off codes and marked payments)."""
    if not win.enough:
        return KeyFigures(None, None, None, None)
    months = [reads[m].household for m in win.months]
    need_months = [
        need_spending(
            reads[m].household,
            reads[m].private.lines,
            levers.budget_class_overrides,
            one_off_ids=reads[m].one_off_ids,
            one_off_codes=reads[m].one_off_codes,
        )
        for m in win.months
    ]
    interest = sum(
        (block.interest for m in win.months for block in reads[m].rental), Decimal("0.00")
    )
    debt_figures = None
    if debt_figure is not None:
        debt_figures = debt(
            debt_figure,
            months,
            interest=interest,
            estimate_sources=estimate_sources(conn, debt_figure),
        )
    return KeyFigures(
        savings_rate=savings_rate(months),
        reserve=reserve(
            list(balance_rows) if balance_rows is not None else _reserve_balances(conn, balances),
            months,
            need_months,
            levers,
            today=today,
        ),
        debt=debt_figures,
        free_cash=_free_cash(months),
    )


def _run_figure(conn: Connection, month_end: date) -> NetWorth | None:
    run = latest_run(conn, month_end)
    return None if run is None else month_end_figure(conn, run)


def _newest_run_figures(conn: Connection) -> dict[date, tuple[NetWorthRun, NetWorth]]:
    """Per month-end its newest stored run and that run's figure (as `latest_run` and
    `month_end_figure` give them), the newest month-end first, read in one batch.

    Phase 10 §7.32 (e), D416: one of every page's shared reads, kept per data version
    (`run_figures`): GET /health, the net worth's parts, the goal's tracking and the net worth
    series each rebuilt every stored month-end from its rows on every read. The figures are
    shared by every caller and never changed."""
    return dict(plan_inputs.keep(conn, ("run_figures",), _read_newest_run_figures))


def _read_newest_run_figures(conn: Connection) -> dict[date, tuple[NetWorthRun, NetWorth]]:
    newest: dict[date, NetWorthRun] = {}
    for run in list_runs(conn):  # the newest capture of a month-end first
        newest.setdefault(run.as_of, run)
    runs = list(newest.values())
    return {
        run.as_of: (run, figure)
        for run, figure in zip(runs, month_end_figures(conn, runs), strict=True)
    }


def _totals(newest: dict[date, tuple[NetWorthRun, NetWorth]]) -> list[RunTotals]:
    return [
        RunTotals(
            net_worth_run_id=run.net_worth_run_id,
            month_end=run.as_of,
            created_at=run.captured_at,
            total=figure.total,
            by_class=figure.by_class,
            by_owner=figure.by_owner,
        )
        for run, figure in newest.values()
    ]


def run_totals(conn: Connection) -> list[RunTotals]:
    """The newest stored run of every month-end, summed as phase 6 sums it."""
    return _totals(_newest_run_figures(conn))


# --- GET /health, GET /health/months, GET /health/net-worth-series (§13) --------------------


def health(conn: Connection, today: date, scenario_id: UUID | None = None) -> Health:
    """GET /health on `today` (Berlin): the window of the closed months up to the last ended
    one; the savings rate, the need and the free cash over it; the reserve from today's
    balances; the debt figures from the window's newest month-end (its newest stored run,
    else that day on read); the split of today's net worth (D240); the series of the stored
    runs; the marks against the confirmed limits, the proposals while none is confirmed;
    and the to-dos: too few months, what keeps the month after the window open, the limits;
    and the last ended month's household month (`last_ended`, phase 10 §7.3), from the same
    read of the months."""
    levers = household_levers(conn, scenario_id)
    ended = ended_months(today)
    reads = read_months(conn, ended, today, levers_one_off_codes(levers))
    win = _window(reads)
    now = net_worth(conn, today)
    stored = _newest_run_figures(conn)  # the debt figure's month-end and the series
    debt_figure = None
    if win.enough:
        end = month_bounds(win.months[-1])[1]
        debt_figure = stored[end][1] if end in stored else net_worth(conn, end)
    figures = key_figures(
        conn, reads, win, levers, balances=now, debt_figure=debt_figure, today=today
    )
    newest = win.months[-1] if win.months else None
    todos = window_todos(win)
    after = [m for m, r in reads.items() if not r.closed.closed and (newest is None or m > newest)]
    if after:
        todos += reads[after[0]].closed.todos
    todos += bands_todos(levers.bands)
    points = series(_totals(stored), [r.household for r in reads.values() if r.closed.closed])
    out = Health(
        as_of=today,
        window=win,
        newest=None if newest is None else reads[newest].household,
        savings_rate=figures.savings_rate,
        reserve=figures.reserve,
        debt=figures.debt,
        split=split(now),
        free_cash=figures.free_cash,
        series=points,
        net_worth_since=net_worth_since(points),
        proposals=[] if levers.bands else list(proposals()[1].values()),
        todos=todos,
        last_ended=reads[ended[-1]].household if ended else None,
        differences=month_differences(conn, reads, newest, today),
        one_offs_left_out_since=_one_offs_left_out_since(conn),
        first_month=_first_month(conn),
    )
    return out.model_copy(
        update={
            "marks": with_texts(out, lights(out, levers.bands)),
            # Phase 10 §7.6: the one word (rules/verdict, outside rule_version's folders).
            "verdict": verdict(out, levers.bands),
        }
    )


def _first_month(conn: Connection) -> str | None:
    """Health.first_month: the later of FIRST_MONTH and the month of the earliest private line
    with a confirmed allocation, None while there is none."""
    first = first_private_month(conn)
    return None if first is None else max(first, FIRST_MONTH)


def month_differences(
    conn: Connection, reads: dict[str, MonthRead], newest: str | None, today: date | None = None
) -> MonthDifferences | None:
    """Phase 10 §7.6 Haushalt (3), build decision (a): the newest closed month's spending
    groups against their mean over the closed months before it (the unbroken run ending at
    the month before, cut to 12, as `window` takes it), by rules.budget.differences; each
    named group with the payments behind its month. None with no closed month or fewer than
    three before it; the month in progress is never compared (`reads` are ended months)."""
    if newest is None:
        return None
    baseline = _window(reads, up_to=_previous(newest)).months
    spending = {
        m: compared_by_group(
            compared_rows(reads[m].private.lines, reads[m].one_off_ids), reads[m].one_off_codes
        )
        for m in [*baseline, newest]
    }
    named = differences(spending[newest], [spending[m] for m in baseline])
    if named is None:
        return None
    payments = _group_payments(
        conn,
        reads[newest].private.lines,
        {d.group for d in named},
        reads[newest].one_off_ids,
        reads[newest].one_off_codes,
        today=today,
    )
    return MonthDifferences(
        month=newest,
        baseline=baseline,
        groups=[d.model_copy(update={"payments": payments.get(d.group, [])}) for d in named],
    )


def _group_payments(
    conn: Connection,
    lines: Sequence[MonthLine],
    groups: set[HouseholdGroup],
    one_off_ids: frozenset[UUID] = frozenset(),
    one_off_codes: frozenset[AllocationCategory] = frozenset(),
    *,
    today: date | None = None,
) -> dict[HouseholdGroup, list[GroupPayment]]:
    """The month's private allocations counted under `groups` (D234's recode applied, as
    month_cashflow counts them), oldest booking first, each signed as the group's spending;
    a payment marked one-off left out, as compared_rows leaves it out of the group's sum."""
    wanted: dict[UUID, tuple[HouseholdGroup, AllocationCategory, Decimal]] = {}
    for line, (category, amount) in zip(lines, cashflow_rows(lines), strict=True):
        if line.allocation_id in one_off_ids and line.amount < 0:
            continue
        group = compared_group(category, one_off_codes)
        if group is not None and group in groups:
            wanted[line.allocation_id] = (group, category, -amount)
    if not wanted:
        return {}
    a, t, acc = allocation_table.c, transaction_table.c, account_table.c
    out: dict[HouseholdGroup, list[GroupPayment]] = {}
    for r in conn.execute(
        select(
            a.id,
            t.id.label("transaction_id"),
            acc.id.label("account_id"),
            acc.label,
            t.booking_date,
            t.counterparty_name,
            t.purpose,
        )
        .join(transaction_table, t.id == a.transaction_id)
        .join(account_table, acc.id == t.account_id)
        .where(a.id.in_(list(wanted)))
        .order_by(t.booking_date, t.id, a.id)
    ):
        group, category, amount = wanted[r.id]
        out.setdefault(group, []).append(
            GroupPayment(
                allocation_id=r.id,
                transaction_id=r.transaction_id,
                account_id=r.account_id,
                account_label=r.label,
                booked_on=r.booking_date,
                payee=r.counterparty_name,
                purpose=r.purpose or "",
                category=category,
                amount=amount,
            )
        )
    if out:
        from .payee_names import display_payee_names, named_payment

        day = today or datetime.now(LOCAL_TIME_ZONE).date()
        names = display_payee_names(PlanInputs(conn, day), day)
        if names:
            out = {g: [named_payment(p, names) for p in ps] for g, ps in out.items()}
    return out


def _check_range(first: str, last: str) -> list[str]:
    months = months_between(first, last)
    if not months or len(months) > MAX_MONTHS:
        raise RuleViolationError(
            [HEALTH_RANGE_INVALID],
            f"{first} to {last}: the first month comes first, at most {MAX_MONTHS} months",
        )
    return months


def health_months(conn: Connection, first: str, last: str, today: date) -> list[HealthMonthView]:
    """GET /health/months?from=&to=: each month on read, with the newest snapshot of the
    month and, when its stored month differs from the month on read, the stored one. A month
    that has ended, is closed and has no snapshot gets a to-do when something keeps it from
    being stored: its month-end read again is incomplete (the first gap's text and button,
    `_incomplete`), else no month-end run is stored yet while the daily task would store the
    month (the month before it closed, `_waits_for_previous`). The net worth is read only for
    such months."""
    months = _check_range(first, last)
    before = _previous(months[0])
    reads = read_months(conn, ([before] if before >= FIRST_MONTH else []) + months, today)
    stored = _newest_snapshots(conn, months)
    start = _first_history_month(conn)
    levers = household_levers(conn)
    path = levers.goal_path  # „Sparrate laut Plan“ (mockup 33a)
    plan = None if path is None else path.monthly
    current = month_of(today)
    into, out_of = _moves_by_month(conn, months)
    changed = {
        month: snapshot
        for month, snapshot in stored.items()
        if month in reads and not _same_shown(snapshot.figures.month, reads[month].household)
    }
    late = _late_bookings(conn, reads, changed, today)
    out = []
    for month in months:
        read = reads[month]
        snapshot = stored.get(month)
        held = None
        if snapshot is not None:
            held = snapshot.figures.month
            if _same_shown(held, read.household):
                held = None
        end = month_bounds(month)[1]
        todo = None
        if snapshot is None and read.closed.closed and end < today:
            figure = net_worth(conn, end)
            if _incomplete(figure):
                todo = _incomplete_todo(end, figure)
            elif latest_run(conn, end) is None and not _waits_for_previous(reads, month, start):
                todo = _month_end_todo(end)
        # Haushalt › Monat's „Frei zum Anlegen“ (phase 10 §7.14, mockup 33a): read only.
        free = read.household.free_cash - read.household.one_off_spending
        invest_budget = None
        if month == current:
            prev_month = _previous(month)
            if prev_month >= FIRST_MONTH and prev_month in reads:
                invest_budget = _invest_budget_for_running_month(
                    conn, prev_month, month, reads[prev_month], levers, today
                )
        out.append(
            HealthMonthView(
                month=month,
                household=read.household,
                closed=read.closed,
                snapshot_id=None if snapshot is None else snapshot.id,
                stored=held,
                todo=todo,
                free=free,
                invested=read.private.cashflow.saved,
                still_free=free - read.private.cashflow.saved,
                plan=plan,
                plan_difference=None if plan is None else read.household.free_cash - plan,
                invested_to=_invested_to(into.get(month, {}), read.private.cashflow),
                withdrawn_from=_sorted_moves(out_of.get(month, {}).values()),
                late_bookings=late.get(month) if held is not None else None,
                invest_budget=invest_budget,
            )
        )
    return out


_INVESTMENT_BOOKING_CODES = (
    C.HH_INVESTMENT_SECURITIES,
    C.HH_INVESTMENT_CRYPTO,
    C.HH_INVESTMENT,
    C.HH_INVESTMENT_PROPERTY,
)
_SETTLEMENT_TRANSFER_CODES = frozenset({C.INTERNAL_TRANSFER_OUT.value, C.HH_CREDIT_CARD.value})


def _match_card_settlements(
    conn: Connection,
    basis_month: str,
    current_month: str,
    prev_read: MonthRead,
    covs: tuple[CoverageAccount, ...],
    uncovered_cards: Mapping[UUID, CoverageAccount],
    today: date,
) -> tuple[list[CardSettlementCandidate], dict[UUID, Decimal], bool]:
    """Match confirmed outgoing bank settlements in `[M-1-20, M-10]` to uncovered cards,
    read per-card M-1 spending already in `private_spending`, and verify M-1 open transfers."""
    if not uncovered_cards:
        has_open_transfer = any(
            r.code is ClosedReasonCode.TRANSFER_OPEN for r in prev_read.closed.reasons
        )
        return [], {}, not has_open_transfer

    prev_start, prev_end = month_bounds(basis_month)
    curr_start, _ = month_bounds(current_month)
    win_start = date(prev_start.year, prev_start.month, 20)
    win_end = date(curr_start.year, curr_start.month, 10)
    uncovered_all = {
        r.account_id
        for r in prev_read.closed.reasons
        if r.code is ClosedReasonCode.ACCOUNT_NOT_COVERED and r.account_id is not None
    }
    covered_bank_ids = [
        c.account_id
        for c in covs
        if c.kind in BANK_ACCOUNT_KINDS
        and c.account_id not in uncovered_all
        and c.covered_to is not None
        and c.covered_to >= prev_end
    ]

    prev_spending_alloc_ids = {
        line.allocation_id
        for line, (cat, _) in zip(
            prev_read.private.lines, cashflow_rows(prev_read.private.lines), strict=True
        )
        if _role(cat) == "spending"
    }

    a, t, acc = allocation_table.c, transaction_table.c, account_table.c
    card_spending_in_basis: dict[UUID, Decimal] = {}
    if prev_spending_alloc_ids:
        for r in conn.execute(
            select(t.account_id, a.amount)
            .join(transaction_table, t.id == a.transaction_id)
            .where(
                a.id.in_(sorted(prev_spending_alloc_ids)),
                t.account_id.in_(sorted(uncovered_cards)),
            )
        ):
            card_spending_in_basis[r.account_id] = (
                card_spending_in_basis.get(r.account_id, ZERO) - r.amount
            )

    if not covered_bank_ids:
        has_open_transfer = any(
            r.code is ClosedReasonCode.TRANSFER_OPEN for r in prev_read.closed.reasons
        )
        return [], card_spending_in_basis, not has_open_transfer

    cand_rows = conn.execute(
        select(
            t.id.label("tx_id"),
            t.booking_date,
            t.counterparty_name,
            t.purpose,
            carried.iban_hmac().label("iban_hmac"),
            a.id.label("alloc_id"),
            a.category,
            a.amount,
        )
        .join(transaction_table, t.id == a.transaction_id)
        .where(
            t.account_id.in_(covered_bank_ids),
            t.excluded_as_duplicate_of.is_(None),
            t.booking_date >= win_start,
            t.booking_date <= win_end,
            a.status == AllocationStatus.CONFIRMED.value,
            a.amount < 0,
        )
        .order_by(t.booking_date, t.id, a.id)
    ).all()

    by_tx: dict[UUID, dict] = {}
    for r in cand_rows:
        entry = by_tx.get(r.tx_id)
        if entry is None:
            entry = {
                "tx_id": r.tx_id,
                "booking_date": r.booking_date,
                "counterparty_name": r.counterparty_name,
                "purpose": r.purpose,
                "iban_hmac": r.iban_hmac,
                "allocs": [],
            }
            by_tx[r.tx_id] = entry
        entry["allocs"].append((r.alloc_id, r.category, r.amount))

    linked_to: dict[UUID, tuple[UUID | None, date | None, bool]] = {}
    if by_tx:
        relevant_links = [r for r in _current_links(conn) if r.out_transaction_id in by_tx]
        in_tx_ids = sorted({r.in_transaction_id for r in relevant_links if r.in_transaction_id})
        in_tx_info = (
            {
                r.id: (r.account_id, r.booking_date)
                for r in conn.execute(
                    select(t.id, t.account_id, t.booking_date).where(t.id.in_(in_tx_ids))
                )
            }
            if in_tx_ids
            else {}
        )
        for r in relevant_links:
            assert r.out_transaction_id is not None
            in_meta = in_tx_info.get(r.in_transaction_id) if r.in_transaction_id else None
            linked_to[r.out_transaction_id] = (
                in_meta[0] if in_meta else None,
                in_meta[1] if in_meta else None,
                r.in_movement_id is not None,
            )

    iban_to_cards: dict[bytes, set[UUID]] = defaultdict(set)
    for r in conn.execute(
        select(acc.id, acc.iban_hmac, acc.payment_iban_hmac).where(
            acc.id.in_(sorted(uncovered_cards))
        )
    ):
        for raw in (r.iban_hmac, r.payment_iban_hmac):
            if raw is not None:
                iban_to_cards[bytes(raw)].add(r.id)
    for r in extra_ibans(conn):
        if r.account_id in uncovered_cards and r.iban_hmac is not None:
            iban_to_cards[bytes(r.iban_hmac)].add(r.account_id)

    m2_end = prev_start - timedelta(days=1)

    def _stale_for_card(card: CoverageAccount, booked_on: date) -> bool:
        if card.covered_to is None:
            return False
        if card.covered_to < m2_end:
            return True
        if prev_start <= card.covered_to < prev_end:
            return booked_on <= card.covered_to + timedelta(days=5)
        return booked_on <= card.covered_to

    candidates: list[CardSettlementCandidate] = []
    settled_tx_ids: set[UUID] = set()
    for tx in by_tx.values():
        tx_id = tx["tx_id"]
        booked_on = tx["booking_date"]
        text = f"{tx['counterparty_name'] or ''} {tx['purpose'] or ''}".lower()
        allocs = tx["allocs"]
        categories = {cat for _, cat, _ in allocs}

        matched_card_id: UUID | None = None
        if tx_id in linked_to:
            in_account_id, in_booked_on, is_movement = linked_to[tx_id]
            if is_movement or in_account_id not in uncovered_cards:
                continue
            card = uncovered_cards[in_account_id]
            if (
                card.covered_to is not None
                and in_booked_on is not None
                and in_booked_on <= card.covered_to
            ):
                continue
            if _stale_for_card(card, booked_on):
                continue
            matched_card_id = in_account_id
            relevant_allocs = [x for x in allocs if x[1] in _SETTLEMENT_TRANSFER_CODES] or allocs
        else:
            iban_raw = tx["iban_hmac"]
            iban_matches: set[UUID] = set()
            if iban_raw is not None:
                iban_matches = {
                    cid
                    for cid in iban_to_cards.get(bytes(iban_raw), set())
                    if not _stale_for_card(uncovered_cards[cid], booked_on)
                }
            if iban_matches:
                if len(iban_matches) == 1:
                    matched_card_id = next(iter(iban_matches))
                else:
                    label_hits = [
                        cid for cid in iban_matches if uncovered_cards[cid].label.lower() in text
                    ]
                    if len(label_hits) == 1:
                        matched_card_id = label_hits[0]
                relevant_allocs = [
                    x for x in allocs if x[1] in _SETTLEMENT_TRANSFER_CODES
                ] or allocs
            elif C.HH_CREDIT_CARD.value in categories:
                eligible = [
                    cid
                    for cid, card in uncovered_cards.items()
                    if not _stale_for_card(card, booked_on)
                ]
                if len(uncovered_cards) == 1 and len(eligible) == 1:
                    matched_card_id = eligible[0]
                else:
                    label_hits = [
                        cid for cid in eligible if uncovered_cards[cid].label.lower() in text
                    ]
                    if len(label_hits) == 1:
                        matched_card_id = label_hits[0]
                relevant_allocs = [x for x in allocs if x[1] in _SETTLEMENT_TRANSFER_CODES] or [
                    x for x in allocs if x[1] == C.HH_CREDIT_CARD.value
                ]
            else:
                continue

        if matched_card_id is None:
            continue
        card = uncovered_cards[matched_card_id]
        payment_amount = sum((-amt for _, _, amt in relevant_allocs), ZERO)
        already_booked_amount = sum(
            (-amt for aid, _, amt in relevant_allocs if aid in prev_spending_alloc_ids),
            ZERO,
        )
        settled_tx_ids.add(tx_id)
        candidates.append(
            CardSettlementCandidate(
                account_id=card.account_id,
                account_label=card.label,
                booked_on=booked_on,
                payment_amount=payment_amount,
                already_in_spending=already_booked_amount >= payment_amount,
                upload_href=f"/accounts/{card.account_id}?tab=kontoauszuege",
                already_booked_amount=already_booked_amount,
            )
        )

    open_transfers_are_settled_cards_only = True
    if any(r.code is ClosedReasonCode.TRANSFER_OPEN for r in prev_read.closed.reasons):
        for item in open_transfers(conn, today):
            if item.leg.amount is None or not prev_start <= item.leg.booked_on <= prev_end:
                continue
            if not (
                item.leg.source is TransferLegSource.TRANSACTION and item.leg.id in settled_tx_ids
            ):
                open_transfers_are_settled_cards_only = False
                break

    return candidates, card_spending_in_basis, open_transfers_are_settled_cards_only


def unlinked_investment_transfers(
    conn: Connection,
    start: date,
    end: date,
    source_account_ids: Iterable[UUID],
    linked_out_ids: set[UUID],
) -> list[tuple[UUID, UUID, date, Decimal, UUID, AccountKind, str]]:
    """Unlinked confirmed `internal_transfer_out` debits in `[start, end]` on `source_account_ids`
    whose own or carried counterparty IBAN (`services.carried_iban.iban_hmac`, D292/D437) uniquely
    identifies an own account (via `account.iban_hmac` or active `account_extra_iban`).

    Lets running-month investment tracking (`InvestBudget` and `GoalMonthProgress`) count depot
    and exchange transfers as soon as the bank debit books, before the depot's month-end PDF
    statement arrives and creates a `transfer_link`. Ambiguous shared IBANs (matching >1 own
    account), self-transfers, duplicates, and already-linked legs (`linked_out_ids`) are skipped."""
    sources = sorted(set(source_account_ids))
    if not sources:
        return []
    acc, a, t = account_table.c, allocation_table.c, transaction_table.c
    own_accounts = {
        r.id: (AccountKind(r.kind), r.label, r.iban_hmac)
        for r in conn.execute(select(acc.id, acc.kind, acc.label, acc.iban_hmac))
    }
    iban_to_accounts: dict[bytes, set[UUID]] = defaultdict(set)
    for aid, (_kind, _label, hmac_val) in own_accounts.items():
        if hmac_val is not None:
            iban_to_accounts[bytes(hmac_val)].add(aid)
    for extra in extra_ibans(conn):
        if extra.iban_hmac is not None and extra.account_id in own_accounts:
            iban_to_accounts[bytes(extra.iban_hmac)].add(extra.account_id)
    if not iban_to_accounts:
        return []

    cp_hmac = carried.iban_hmac(transaction_table)
    q = (
        select(
            t.id,
            t.account_id,
            t.booking_date,
            cp_hmac.label("cp_hmac"),
            a.amount,
        )
        .join(transaction_table, t.id == a.transaction_id)
        .where(
            t.account_id.in_(sources),
            t.excluded_as_duplicate_of.is_(None),
            t.booking_date >= start,
            t.booking_date <= end,
            a.status == AllocationStatus.CONFIRMED.value,
            a.category == C.INTERNAL_TRANSFER_OUT.value,
            a.amount < 0,
            cp_hmac.is_not(None),
        )
        .order_by(t.booking_date, t.id, a.id)
    )
    if linked_out_ids:
        q = q.where(t.id.not_in(sorted(linked_out_ids)))

    grouped: dict[UUID, tuple[UUID, date, bytes, Decimal]] = {}
    for r in conn.execute(q):
        if r.cp_hmac is None:
            continue
        prev = grouped.get(r.id)
        if prev is None:
            grouped[r.id] = (r.account_id, r.booking_date, bytes(r.cp_hmac), r.amount)
        else:
            grouped[r.id] = (prev[0], prev[1], prev[2], prev[3] + r.amount)

    out: list[tuple[UUID, UUID, date, Decimal, UUID, AccountKind, str]] = []
    for tx_id, (src_id, booked_on, hmac_bytes, signed_amount) in grouped.items():
        if signed_amount >= 0:
            continue
        targets = iban_to_accounts.get(hmac_bytes, set()) - {src_id}
        if len(targets) != 1:
            continue
        target_id = next(iter(targets))
        target_kind, target_label, _ = own_accounts[target_id]
        out.append((tx_id, src_id, booked_on, signed_amount, target_id, target_kind, target_label))
    return out


def _reserve_direct_invested_for_month(
    conn: Connection,
    month: str,
    reserve_savings: set[UUID],
    reserve_depots: set[UUID],
    acct_meta: Mapping[UUID, tuple[AccountKind, AccountPurpose]],
) -> Decimal:
    """Direct investments made out of private reserve BANK_SAVINGS accounts in `month`.

    Mirrors `services/goal_details.py` so transfers directly from savings/reserve accounts to
    non-reserve depots, exchanges, or wallets reduce the month's excess-reserve slice instead of
    being double-counted.
    """
    if not reserve_savings:
        return ZERO
    start, end = month_bounds(month)
    direct = ZERO
    for link in list_links(conn, start=start - _LINK_MARGIN, end=end + _LINK_MARGIN):
        out_leg, in_leg = link.out_leg, link.in_leg
        if (
            out_leg.source is not TransferLegSource.TRANSACTION
            or out_leg.account_id not in reserve_savings
            or out_leg.amount is None
            or out_leg.amount >= 0
            or not start <= out_leg.booked_on <= end
        ):
            continue
        in_meta = acct_meta.get(in_leg.account_id)
        into_kind = in_leg.account_kind or (in_meta[0] if in_meta else None)
        if in_leg.account_id in reserve_depots or into_kind not in PURCHASE_KINDS:
            continue
        direct += -out_leg.amount

    linked_out_ids = {
        r.out_transaction_id for r in _current_links(conn) if r.out_transaction_id is not None
    }
    for (
        _tx_id,
        _src_id,
        _booked_on,
        signed_amount,
        target_id,
        target_kind,
        _target_label,
    ) in unlinked_investment_transfers(conn, start, end, reserve_savings, linked_out_ids):
        if target_id in reserve_depots or target_kind not in PURCHASE_KINDS:
            continue
        direct += -signed_amount
    return direct


_SPLIT_ACCOUNT_KINDS = frozenset(
    {AccountKind.BANK_CURRENT, AccountKind.BANK_SAVINGS, AccountKind.DEPOT}
)
_SYNC_FRESH_KINDS = frozenset({AccountKind.BANK_CURRENT, AccountKind.BANK_SAVINGS})


def _latest_clean_sync_dates(
    conn: Connection, account_ids: Sequence[UUID], today: date
) -> dict[UUID, date]:
    """Latest local date (<= `today`) on which FinTS confirmed each bank account's balance
    cleanly — either a reconciled `done` sync or a balance-checked `nothing_new` sync — unless
    a newer `bank.balance_drift` run invalidated the stored balance."""
    if not account_ids:
        return {}
    b, s = sync_table.c, import_table.c
    rows = conn.execute(
        select(b.account_id, b.status, b.error_code, b.balance_checked, b.finished_at, s.status)
        .outerjoin(import_table, s.id == b.import_id)
        .where(b.account_id.in_(account_ids), b.finished_at.is_not(None))
        .order_by(b.account_id, b.finished_at.desc(), b.id.desc())
    )
    found: dict[UUID, date] = {}
    decided: set[UUID] = set()
    for account_id, status, error_code, balance_checked, finished_at, import_status in rows:
        if account_id in decided:
            continue
        sync_day = finished_at.astimezone(LOCAL_TIME_ZONE).date()
        if sync_day > today:
            continue
        if error_code == BANK_BALANCE_DRIFT:
            decided.add(account_id)
            continue
        if status == SyncStatus.DONE.value:
            if import_status == ImportStatus.RECONCILED.value:
                found[account_id] = sync_day
            # An un-reconciled done sync means the stored balance is behind the bank: stop here.
            decided.add(account_id)
            continue
        if status == SyncStatus.NOTHING_NEW.value and bool(balance_checked):
            found[account_id] = sync_day
            decided.add(account_id)
    return found


def _compute_live_account_split(
    conn: Connection,
    *,
    current_month: str,
    budget: InvestBudget,
    levers: HouseholdLevers,
    today: date,
    custom_total: Decimal | None = None,
) -> AccountInvestmentSplit | None:
    """Compute the live proportional per-account investment split for the running month."""
    from .household_events import _above as _events_above
    from .household_scenarios import default_scenario
    from .plan import plan_parts
    from .plan_inputs import PlanInputs

    now = net_worth(conn, today)
    balances = _reserve_balances(conn, now)
    all_counted: list[ReserveBalance] = [
        b
        for b in balances
        if reserve_origin(b.account_id, b.kind, b.rental, levers.reserve_accounts)
        in (ReserveOrigin.DEFAULT, ReserveOrigin.ADDED)
    ]
    counted = [b for b in all_counted if b.kind in _SPLIT_ACCOUNT_KINDS]
    if not counted:
        return None
    reserve_card_balance = sum(
        (b.balance for b in all_counted if b.kind is AccountKind.CREDIT_CARD), ZERO
    )

    acc = account_table.c
    acct_rows = list(conn.execute(select(acc.id, acc.kind, acc.purpose, acc.min_buffer)))
    acct_meta = {r.id: (AccountKind(r.kind), AccountPurpose(r.purpose)) for r in acct_rows}
    buffers = {r.id: r.min_buffer for r in acct_rows}

    reserve_depots = {b.account_id for b in counted if b.kind is AccountKind.DEPOT} | {
        aid
        for aid in levers.reserve_accounts.added
        if aid not in levers.reserve_accounts.removed
        and acct_meta.get(aid, (None, None))[0] is AccountKind.DEPOT
    }
    reserve_savings = {b.account_id for b in counted if b.kind is AccountKind.BANK_SAVINGS}

    inputs = PlanInputs(conn, today)
    row = inputs.part(("default_scenario",), default_scenario)
    plan, parts = plan_parts(conn, today, row, levers, inputs=inputs)
    if parts is not None:
        reserve_target = parts.reserve.target
        prepared = parts.prepared
        set_aside_now = sum(
            (p.from_above for p in (prepared.events if prepared is not None else ())), ZERO
        )
        above = _events_above(plan, parts, levers, set_aside_now)
        if above.to_invest > 0 and above.per_month > 0:
            reserve_slice_target: Decimal | None = above.per_month
            reserve_slice_months: int | None = above.months
        else:
            reserve_slice_target = None
            reserve_slice_months = None
    else:
        reserve_target = ZERO
        reserve_slice_target = None
        reserve_slice_months = None

    reserve_direct_invested = _reserve_direct_invested_for_month(
        conn, current_month, reserve_savings, reserve_depots, acct_meta
    )
    synced_on = _latest_clean_sync_dates(
        conn, [b.account_id for b in counted if b.kind in _SYNC_FRESH_KINDS], today
    )
    split_inputs = [
        AccountSplitInput(
            account_id=b.account_id,
            label=b.label,
            kind=b.kind,
            balance=b.balance,
            as_of=max(b.as_of, synced_on[b.account_id]) if b.account_id in synced_on else b.as_of,
            min_buffer=buffers.get(b.account_id, ZERO),
        )
        for b in counted
    ]
    return compute_account_split(
        today=today,
        budget_investable=budget.investable,
        budget_invested_total=budget.invested_total,
        budget_remaining=budget.remaining,
        budget_over=budget.over_budget,
        reserve_slice_target=reserve_slice_target,
        reserve_slice_months=reserve_slice_months,
        reserve_direct_invested=reserve_direct_invested,
        reserve_target=reserve_target,
        accounts=split_inputs,
        reserve_card_balance=reserve_card_balance,
        custom_total=custom_total,
    )


def account_split(
    conn: Connection, today: date, custom_total: Decimal | None = None
) -> AccountInvestmentSplit | None:
    """GET /health/account-split: live proportional investment split for today's running month."""
    current = month_of(today)
    prev = _previous(current)
    if prev < FIRST_MONTH:
        return None
    levers = household_levers(conn)
    reads = read_months(conn, [prev], today)
    if prev not in reads:
        return None
    budget = _invest_budget_for_running_month(
        conn, prev, current, reads[prev], levers, today, include_split=False
    )
    return _compute_live_account_split(
        conn,
        current_month=current,
        budget=budget,
        levers=levers,
        today=today,
        custom_total=custom_total,
    )


def _invest_budget_for_running_month(
    conn: Connection,
    basis_month: str,
    current_month: str,
    prev_read: MonthRead,
    levers: HouseholdLevers,
    today: date,
    *,
    include_split: bool = True,
) -> InvestBudget:
    """Build `HealthMonthView.invest_budget` for running month `M` from prior month `M-1`."""
    covs = coverage_accounts(conn)
    cov_by_id = {c.account_id: c for c in covs}
    uncovered_in_basis = {
        r.account_id
        for r in prev_read.closed.reasons
        if r.code is ClosedReasonCode.ACCOUNT_NOT_COVERED and r.account_id is not None
    }
    uncovered_cards = {
        cid: cov_by_id[cid]
        for cid in uncovered_in_basis
        if cid in cov_by_id
        and cov_by_id[cid].kind is AccountKind.CREDIT_CARD
        and not cov_by_id[cid].idle
    }
    candidates, card_spending_in_basis, open_settled_only = _match_card_settlements(
        conn, basis_month, current_month, prev_read, covs, uncovered_cards, today
    )

    acc, a, t = account_table.c, allocation_table.c, transaction_table.c
    accounts = {r.id: r for r in conn.execute(select(acc.id, acc.label, acc.kind, acc.purpose))}
    private_ids = {aid for aid, r in accounts.items() if r.purpose == AccountPurpose.PRIVATE.value}
    reserve_depots = set(levers.reserve_accounts.added)
    curr_start, curr_end = month_bounds(current_month)

    current_moves: list[InvestmentLine] = []
    if private_ids:
        for view in list_links(conn, start=curr_start - _LINK_MARGIN, end=curr_end + _LINK_MARGIN):
            out_leg, in_leg = view.out_leg, view.in_leg
            if (
                out_leg.source is not TransferLegSource.TRANSACTION
                or out_leg.account_id not in private_ids
                or out_leg.amount is None
                or not curr_start <= out_leg.booked_on <= curr_end
            ):
                continue
            out_kind = out_leg.account_kind or AccountKind(accounts[out_leg.account_id].kind)
            if out_kind is not AccountKind.BANK_CURRENT:
                continue
            into_acc = accounts.get(in_leg.account_id)
            if into_acc is None:
                continue
            into_kind = in_leg.account_kind or AccountKind(into_acc.kind)
            current_moves.append(
                InvestmentLine(
                    booked_on=out_leg.booked_on,
                    amount=out_leg.amount,
                    label=in_leg.account_label or into_acc.label,
                    account_id=in_leg.account_id,
                    account_kind=into_kind,
                )
            )

        linked_out_ids = {
            r.out_transaction_id for r in _current_links(conn) if r.out_transaction_id is not None
        }
        current_private_ids = {
            aid
            for aid in private_ids
            if AccountKind(accounts[aid].kind) is AccountKind.BANK_CURRENT
        }
        for (
            _tx_id,
            _src_id,
            booked_on,
            signed_amount,
            target_id,
            target_kind,
            target_label,
        ) in unlinked_investment_transfers(
            conn, curr_start, curr_end, current_private_ids, linked_out_ids
        ):
            current_moves.append(
                InvestmentLine(
                    booked_on=booked_on,
                    amount=signed_amount,
                    label=target_label,
                    account_id=target_id,
                    account_kind=target_kind,
                )
            )

        booking_codes = [c.value for c in _INVESTMENT_BOOKING_CODES]
        unlinked_q = (
            select(t.booking_date, a.amount, a.category, t.counterparty_name)
            .join(transaction_table, t.id == a.transaction_id)
            .where(
                t.account_id.in_(sorted(private_ids)),
                t.excluded_as_duplicate_of.is_(None),
                a.status == AllocationStatus.CONFIRMED.value,
                a.category.in_(booking_codes),
                a.amount < 0,
                t.booking_date >= curr_start,
                t.booking_date <= curr_end,
            )
            .order_by(t.booking_date, t.id, a.id)
        )
        if linked_out_ids:
            unlinked_q = unlinked_q.where(t.id.not_in(sorted(linked_out_ids)))
        for r in conn.execute(unlinked_q):
            category = C(r.category)
            current_moves.append(
                InvestmentLine(
                    booked_on=r.booking_date,
                    amount=r.amount,
                    label=r.counterparty_name or CATEGORY_LABEL.get(category, category.value),
                    category=category,
                )
            )

    budget = compute_invest_budget(
        basis_month=basis_month,
        current_month=current_month,
        basis_household=prev_read.household,
        basis_private_lines=prev_read.private.lines,
        basis_closed=prev_read.closed,
        uncovered_card_ids=set(uncovered_cards),
        card_candidates=candidates,
        card_spending_in_basis=card_spending_in_basis,
        open_transfers_are_settled_cards_only=open_settled_only,
        buffer_percent=levers.buffer_percent,
        current_moves=current_moves,
        reserve_accounts=reserve_depots,
    )
    if not include_split:
        return budget
    split_result = _compute_live_account_split(
        conn, current_month=current_month, budget=budget, levers=levers, today=today
    )
    return budget.model_copy(update={"account_split": split_result})


def _moves_by_month(
    conn: Connection, months: Sequence[str]
) -> tuple[dict[str, dict[UUID, MoneyMove]], dict[str, dict[UUID, MoneyMove]]]:
    """Per month and own account, what the links moved into a savings, depot or exchange
    account from a current account (the in-leg's account) and back out of one (the out-leg's
    account), by the in-leg's booking month, as private_months counts `saved`."""
    start, end = month_bounds(months[0])[0], month_bounds(months[-1])[1]
    into_links, out_links = saving_moves(conn, start=start, end=end)
    into: dict[str, dict[UUID, MoneyMove]] = {}
    out_of: dict[str, dict[UUID, MoneyMove]] = {}
    for links, by_month, saving_leg in ((into_links, into, "in"), (out_links, out_of, "out")):
        for view in links:
            amount = view.in_leg.amount
            if amount is None:
                continue
            leg = view.in_leg if saving_leg == "in" else view.out_leg
            moves = by_month.setdefault(month_of(view.in_leg.booked_on), {})
            held = moves.get(leg.account_id)
            moves[leg.account_id] = MoneyMove(
                account_id=leg.account_id,
                account_label=leg.account_label,
                account_kind=leg.account_kind,
                amount=amount + (ZERO if held is None else held.amount),
            )
    return into, out_of


def _invested_to(
    accounts: Mapping[UUID, MoneyMove], cashflow: HouseholdCashflow
) -> list[MoneyMove]:
    """HealthMonthView.invested_to: the month's saving links by own account and its
    Geldanlage codes, adding up to the private cashflow's `saved`."""
    codes = [
        MoneyMove(category=category, amount=amount)
        for category, amount in cashflow.invested_by_category.items()
    ]
    return _sorted_moves([*accounts.values(), *codes])


def _sorted_moves(moves: Iterable[MoneyMove]) -> list[MoneyMove]:
    return sorted(
        moves,
        key=lambda m: (-m.amount, m.account_label or "", str(m.account_id or m.category or "")),
    )


def _late_bookings(
    conn: Connection,
    reads: Mapping[str, MonthRead],
    changed: Mapping[str, HealthSnapshot],
    today: date | None = None,
) -> dict[str, list[LateBooking]]:
    """Per month whose stored copy differs from the month on read, the allocations its
    household month counts (any field's sources) confirmed after that snapshot was stored; one
    query for every such month, none when no month changed."""
    out: dict[str, list[LateBooking]] = {month: [] for month in changed}
    owner: dict[UUID, list[str]] = defaultdict(list)
    for month in changed:
        for i in {i for ids in reads[month].household.sources.values() for i in ids}:
            owner[i].append(month)
    if not owner:
        return out
    a, t = allocation_table.c, transaction_table.c
    confirmed = func.coalesce(a.confirmed_at, a.recorded_at)
    rows = list(
        conn.execute(
            select(
                a.id,
                a.transaction_id,
                a.category,
                a.amount,
                confirmed.label("confirmed_at"),
                t.booking_date,
                t.counterparty_name,
                t.purpose,
            )
            .join(transaction_table, t.id == a.transaction_id)
            .where(a.id.in_(sorted(owner)), confirmed > min(s.created_at for s in changed.values()))
            .order_by(t.booking_date, a.transaction_id, a.id)
        )
    )
    if not rows:
        return out
    from .payee_names import display_payee_names

    day = today or datetime.now(LOCAL_TIME_ZONE).date()
    names = display_payee_names(PlanInputs(conn, day), day)
    for r in rows:
        found = names.of_text(r.counterparty_name, r.purpose) if names else None
        for month in owner[r.id]:
            if r.confirmed_at > changed[month].created_at:
                out[month].append(
                    LateBooking(
                        allocation_id=r.id,
                        transaction_id=r.transaction_id,
                        booked_on=r.booking_date,
                        confirmed_at=r.confirmed_at,
                        payee=r.counterparty_name,
                        category=AllocationCategory(r.category),
                        amount=r.amount,
                        name=None if found is None else found.name,
                        name_source=None if found is None else found.source,
                    )
                )
    return out


# What „seit dem Abschluss geändert“ compares: the month's own figures the panel shows, whose
# meaning no one-off switch changes (phase 10 D307, D308). The one-off and regular spending and
# the free cash move with the codes counted as one-off, which a household may switch after a
# month was stored; health-check compares those under the switches of their day.
_SHOWN = ("income", "spending", "saved", "savings_rate")


def _same_shown(stored: HouseholdMonth, read: HouseholdMonth) -> bool:
    return all(getattr(stored, name) == getattr(read, name) for name in _SHOWN)


def _month_end_todo(end: date) -> HealthTodo:
    """A closed month whose complete month-end has no run yet: the daily task captures it and
    stores the key figures beside it the next morning; the button that captures it at once
    (POST /net-worth/snapshots {as_of} takes a past month-end, D241) is the to-do itself, and
    its link opens Anlagen › Übersicht, where the month-end card lives since phase 10 §7.6
    (the same to-do from rules/health/figures and rules/plan/projection keeps `/?month_end=`,
    since those folders feed rule_version(); Übersicht forwards that link to Anlagen)."""
    return HealthTodo(
        code=HealthTodoCode.MONTH_END_MISSING,
        text=(
            f"Für den {end.strftime('%d.%m.%Y')} ist noch kein Monatsabschluss gespeichert; "
            "Hausbuch hält ihn am nächsten Morgen selbst fest, mit „Monatsabschluss "
            "festhalten“ sofort."
        ),
        action="Monatsabschluss festhalten",
        href=f"/assets?month_end={end.isoformat()}",
    )


# The net worth's to-dos that leave a month-end without a value it should hold (review of PR
# #426, findings 1 and 2): a position with no price or a stale one, a depot report that does
# not agree or lists an unbooked fund, a balance not reconciled to the day or older than it, a
# wallet's waiting coins, a loan without a balance (or, before the handover, without its
# booked payout, D265). The owner-share to-dos move no total and
# do not count.
MONTH_END_GAPS = frozenset(
    {
        NetWorthTodoCode.BALANCE_UNRECONCILED,
        NetWorthTodoCode.BALANCE_OUTDATED,
        NetWorthTodoCode.PRICE_MISSING,
        NetWorthTodoCode.PRICE_STALE,
        NetWorthTodoCode.POSITION_NOT_RECONCILED,
        NetWorthTodoCode.POSITION_NOT_BOOKED,
        NetWorthTodoCode.LOAN_NOT_VALUED,
        # D265 (2): a loan paid out before the handover whose payout is not booked.
        NetWorthTodoCode.LOAN_PAYOUT_MISSING,
        NetWorthTodoCode.WALLET_WAITING,
    }
)


def _incomplete(figure: NetWorth) -> list[NetWorthTodo]:
    """The gaps of a month-end read again (MONTH_END_GAPS), empty when it is complete; a
    position without a value and no to-do of its own (none is known) still counts."""
    gaps = [todo for todo in figure.todos if todo.code in MONTH_END_GAPS]
    if not gaps and figure.unvalued_positions:
        gaps = [
            NetWorthTodo(
                code=NetWorthTodoCode.PRICE_MISSING,
                text=f"{figure.unvalued_positions} Positionen haben am Monatsende keinen Wert.",
                action="Anlagen öffnen",
                href="/assets",
            )
        ]
    return gaps


def _incomplete_todo(end: date, figure: NetWorth) -> HealthTodo:
    """The month's to-do while its month-end is incomplete: the first gap's text, button and
    link, and how many more there are. The code is MONTH_END_MISSING (a complete month-end is
    what is missing), so HealthTodoCode is unchanged."""
    gaps = _incomplete(figure)
    more = len(gaps) - 1
    tail = "" if not more else f" ({more} weitere Lücke{'n' if more > 1 else ''} im Nettovermögen)"
    return HealthTodo(
        code=HealthTodoCode.MONTH_END_MISSING,
        text=(
            f"Das Nettovermögen zum {end.strftime('%d.%m.%Y')} ist noch unvollständig, deshalb "
            f"werden die Kennzahlen des Monats noch nicht festgehalten: {gaps[0].text}{tail}"
        ),
        action=gaps[0].action,
        href=gaps[0].href,
    )


def _previous(month: str) -> str:
    return month_of(month_bounds(month)[0] - timedelta(days=1))


def _first_history_month(conn: Connection) -> str | None:
    """The first month of the household's history (review of PR #426, finding 3): the month
    of the day after the earliest opening balance of the accounts D231 checks (an opening
    balance is the balance at the end of its day, so the history starts the day after); None
    without such an account."""
    acc = account_table.c
    day = conn.execute(
        select(func.min(acc.opening_balance_on)).where(
            acc.kind.in_([k.value for k in COVERED_KINDS]),
            acc.purpose.in_([AccountPurpose.PRIVATE.value, AccountPurpose.RENTAL.value]),
        )
    ).scalar()
    return None if day is None else month_of(day + timedelta(days=1))


def _waits_for_previous(reads: dict[str, MonthRead], month: str, start: str | None) -> bool:
    """The daily task stores a month only once the month before it is closed, or when that
    month is before the household's history (before January 2026 or before `start`), so a
    month is never frozen with a window that a still-open month before it would later
    lengthen (review of PR #426, finding 3; POST /health/snapshots does not wait)."""
    before = _previous(month)
    if before < FIRST_MONTH or (start is not None and before < start):
        return False
    read = reads.get(before)
    return read is None or not read.closed.closed


# Below three stored month-ends the change since the first is the last month-end's own change.
NET_WORTH_SINCE_MIN_POINTS = 3


def net_worth_since(points: Sequence[NetWorthPoint]) -> NetWorthSince | None:
    """Phase 10 §7.14 (mockup 34 B2b): the newest stored month-end's total less the first
    stored month-end's total, for the net worth card's chip „seit <Monat>“; None below three
    month-ends with a total. Read only: outside rules/ (no `rule_version()` change), never
    stored."""
    stored = [p for p in points if p.total is not None]
    if len(stored) < NET_WORTH_SINCE_MIN_POINTS:
        return None
    first, last = stored[0], stored[-1]
    assert first.total is not None and last.total is not None
    return NetWorthSince(
        from_month_end=first.month_end,
        to_month_end=last.month_end,
        change=last.total - first.total,
    )


def net_worth_series(conn: Connection, today: date) -> list[NetWorthPoint]:
    """GET /health/net-worth-series: the stored runs per month-end (D241), with each closed
    month's S beside its change."""
    reads = read_months(conn, ended_months(today), today)
    return series(run_totals(conn), [r.household for r in reads.values() if r.closed.closed])


# --- health_snapshot (D242, §5.5) ------------------------------------------------------------


@cache
def rule_version() -> str:
    """The SHA-256 of rules/health/ and rules/plan/: every file's path and bytes, sorted by
    path (§5.5), so a stored row names the rules that computed it."""
    digest = sha256()
    base = Path(rules_package.__file__).parent
    for folder in ("health", "plan"):
        for path in sorted((base / folder).rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            digest.update(path.relative_to(base).as_posix().encode())
            digest.update(b"\0")
            digest.update(path.read_bytes())
            digest.update(b"\0")
    return digest.hexdigest()


def _to_snapshot(row: Row) -> HealthSnapshot:
    return HealthSnapshot.model_validate(row._asdict())


def _newest_snapshots(conn: Connection, months: Sequence[str]) -> dict[str, HealthSnapshot]:
    """Per month the newest stored row (by created_at, then id)."""
    if not months:
        return {}
    h = health_snapshot_table.c
    ends = [month_bounds(m)[1] for m in months]
    out: dict[str, HealthSnapshot] = {}
    for row in conn.execute(
        select(health_snapshot_table)
        .where(h.month_end.in_(ends))
        .order_by(h.month_end, h.created_at.desc(), h.id)
    ):
        out.setdefault(month_of(row.month_end), _to_snapshot(row))
    return out


def list_snapshots(conn: Connection) -> list[HealthSnapshot]:
    """Every stored row, the newest month first, within a month the newest row first."""
    h = health_snapshot_table.c
    rows = conn.execute(
        select(health_snapshot_table).order_by(h.month_end.desc(), h.created_at.desc(), h.id)
    )
    return [_to_snapshot(r) for r in rows]


def snapshot_figures(
    conn: Connection,
    reads: dict[str, MonthRead],
    month: str,
    run_figure: NetWorth,
    levers: HouseholdLevers,
) -> HealthSnapshotFigures:
    """The figures of a closed month as of that month (§5.5): the window of the closed
    months up to it; the reserve, the debt figures and the split from its stored run, the
    reserve's day the run's; the month without sources."""
    win = _window(reads, up_to=month)
    figures = key_figures(
        conn,
        reads,
        win,
        levers,
        balances=run_figure,
        debt_figure=run_figure,
        today=run_figure.on,
    )
    return HealthSnapshotFigures(
        month=reads[month].household.model_copy(update={"sources": {}}),
        window=win,
        savings_rate=figures.savings_rate,
        reserve=figures.reserve,
        debt=figures.debt,
        split=split(run_figure),
        free_cash=figures.free_cash,
    )


def _lock(ctx: CommandContext) -> None:
    """One snapshot write at a time per workspace (the button and the daily task)."""
    key = func.hashtextextended(f"health:{ctx.workspace_id}", 0)
    ctx.conn.execute(select(func.pg_advisory_xact_lock(key)))


def _refuse_unclosed(month: str, read: MonthRead | None, today: date) -> None:
    if month < FIRST_MONTH or month_bounds(month)[1] >= today or read is None:
        raise RuleViolationError(
            [HEALTH_MONTH_NOT_CLOSED], f"{month} has not ended yet, or is before January 2026"
        )
    if not read.closed.closed:
        texts = "; ".join(todo.text for todo in read.closed.todos)
        raise RuleViolationError([HEALTH_MONTH_NOT_CLOSED], f"{month} is not closed: {texts}")


def _store(
    ctx: CommandContext,
    reads: dict[str, MonthRead],
    month: str,
    levers: HouseholdLevers,
    today: date,
    figure: NetWorth | None = None,
) -> HealthSnapshotResult:
    """Store `month` beside a complete, current month-end (review of PR #426, findings 1 and
    2): its month-end is read again (`figure` when the caller has read it); an incomplete
    reading is refused with health.month_end_incomplete, naming its gaps; a complete one is
    captured through net_worth.capture_month_end, insert-only, which writes a run when none
    holds the day or the newest differs from the reading and otherwise returns the newest,
    and the snapshot is stored beside that run. A day with nothing to value is refused with
    health.month_end_missing."""
    _refuse_unclosed(month, reads.get(month), today)
    end = month_bounds(month)[1]
    figure = net_worth(ctx.conn, end) if figure is None else figure
    gaps = _incomplete(figure)
    if gaps:
        raise RuleViolationError(
            [HEALTH_MONTH_END_INCOMPLETE],
            f"the net worth of {end.isoformat()} is incomplete: "
            + "; ".join(gap.text for gap in gaps),
        )
    captured = capture_month_end(ctx, end)
    run = captured.run
    if captured.outcome is SnapshotOutcome.EMPTY or run is None:
        raise RuleViolationError(
            [HEALTH_MONTH_END_MISSING], f"nothing holds a value on {end.isoformat()}"
        )
    figures = snapshot_figures(ctx.conn, reads, month, month_end_figure(ctx.conn, run), levers)
    version = rule_version()
    held = _newest_snapshots(ctx.conn, [month]).get(month)
    if (
        held is not None
        and held.net_worth_run_id == run.net_worth_run_id
        and held.rule_version == version
        and held.figures == figures
    ):
        return HealthSnapshotResult(outcome=HealthSnapshotOutcome.UNCHANGED, snapshot=held)
    row = ctx.conn.execute(
        insert(health_snapshot_table)
        .values(
            workspace_id=ctx.workspace_id,
            month_end=end,
            net_worth_run_id=run.net_worth_run_id,
            figures=figures.model_dump(mode="json"),
            rule_version=version,
            created_by=user_id(ctx),
            created_at=ctx.now,
        )
        .returning(*health_snapshot_table.c)
    ).one()
    snapshot = _to_snapshot(row)
    append_event(
        ctx,
        EventType.HEALTH_SNAPSHOT_STORED,
        snapshot.id,
        HealthSnapshotStored(month=month, net_worth_run_id=run.net_worth_run_id),
    )
    return HealthSnapshotResult(outcome=HealthSnapshotOutcome.STORED, snapshot=snapshot)


def store_snapshot(ctx: CommandContext, month: str) -> HealthSnapshotResult:
    """POST /health/snapshots {month}: store a closed month's key figures beside its
    month-end run, captured first when none holds the day or the newest differs from the day
    read again (`_store`). Refused with health.month_not_closed (not ended, or D231's checks
    fail; the message names the month's to-dos), health.month_end_incomplete (the month-end
    read again has a gap) or health.month_end_missing (nothing to value that day). It does
    not wait for the month before (the daily task does). A new row only when the newest row
    of the month differs (its run, its rule version or its figures); otherwise that row,
    `unchanged`."""
    _lock(ctx)
    today = ctx.now.astimezone(LOCAL_TIME_ZONE).date()
    months = months_between(FIRST_MONTH, month) if month >= FIRST_MONTH else []
    levers = household_levers(ctx.conn)
    reads = read_months(ctx.conn, months, today, levers_one_off_codes(levers))
    return _store(ctx, reads, month, levers, today)


def store_missing_snapshots(ctx: CommandContext) -> list[HealthSnapshotResult]:
    """The daily task's step (§11.5): a snapshot for every month that has ended, is closed
    and has no snapshot yet, oldest first, when the month before it is closed or before the
    household's history (`_waits_for_previous`, review of PR #426 finding 3) and its
    month-end read again is complete (`_incomplete`). The month-end is captured as `_store`
    does, so past months fill in without a click and a run frozen before the month's lines
    arrived is captured again first. A month that waits or is incomplete is skipped, its
    to-do on GET /health/months. Idempotent: a second run the same day stores nothing."""
    _lock(ctx)
    today = ctx.now.astimezone(LOCAL_TIME_ZONE).date()
    levers = household_levers(ctx.conn)
    reads = read_months(ctx.conn, ended_months(today), today, levers_one_off_codes(levers))
    held = _newest_snapshots(ctx.conn, list(reads))
    start = _first_history_month(ctx.conn)
    out = []
    for month, read in reads.items():
        if month in held or not read.closed.closed or _waits_for_previous(reads, month, start):
            continue
        figure = net_worth(ctx.conn, month_bounds(month)[1])
        if _incomplete(figure) or not any(line.value_eur is not None for line in figure.lines):
            continue
        out.append(_store(ctx, reads, month, levers, today, figure))
    return out


# --- hausbuch recapture-months (phase 6 D265 (5)) -------------------------------------------


@dataclass(frozen=True)
class MonthRecapture:
    """One month of `recapture_months`. `run`: the capture's outcome, None when the month had
    no stored run (left to the daily task) or the capture was refused. `snapshot`: the key
    figures' outcome, None when the month had no stored snapshot or it was refused.
    `refused`: the refusal's codes (the run's or the snapshot's) and, for an incomplete
    month-end, its gaps' to-do codes; never a text, since a to-do's text can carry amounts.
    `gaps`: the month-end's gap codes (D172's to-dos) when the month was skipped for them,
    nothing captured or stored (D265 amended (b))."""

    month: str
    run: SnapshotOutcome | None
    snapshot: HealthSnapshotOutcome | None = None
    refused: tuple[str, ...] = ()
    gaps: tuple[str, ...] = ()


def recapture_months(ctx: CommandContext, first: str, last: str) -> list[MonthRecapture]:
    """Phase 6 D265 (5), `hausbuch recapture-months`: for each month from `first` to `last`
    (YYYY-MM, oldest first) that already holds a stored month-end run, capture it again
    through net_worth.capture_month_end (a new run only when the reading differs, the old
    run kept); where the month holds a stored key-figures snapshot, store one beside the new
    run through store_snapshot, the path of POST /health/snapshots („Kennzahlen
    festhalten“; a new row only when the figures differ). A refusal is returned with its
    codes and never forced: the snapshot's runs in a savepoint, so it writes nothing. A
    month without a stored run is skipped. Insert-only, like both paths it calls.

    D265 amended (the build's review): (a) the key figures' lock is taken before the
    month-end's (inside capture_month_end), the order of „Kennzahlen festhalten“ and the
    daily task, so they never wait on each other; (b) a month whose reading has a month-end
    gap (`_incomplete`, D172's to-dos) is skipped with its gap codes, nothing captured or
    stored, since a stored run is never changed and a gapped one would miss a debt."""
    months = months_between(first, last)
    held = _newest_snapshots(ctx.conn, months)
    out: list[MonthRecapture] = []
    for month in months:
        _lock(ctx)  # (a): the health lock first, held to the transaction's end
        end = month_bounds(month)[1]
        if latest_run(ctx.conn, end) is None:
            out.append(MonthRecapture(month=month, run=None))
            continue
        gaps = _incomplete(net_worth(ctx.conn, end))
        if gaps:  # (b)
            codes = tuple(dict.fromkeys(gap.code.value for gap in gaps))
            out.append(MonthRecapture(month=month, run=None, gaps=codes))
            continue
        try:
            captured = capture_month_end(ctx, end)
        except RuleViolationError as exc:
            out.append(MonthRecapture(month=month, run=None, refused=exc.codes))
            continue
        if month not in held:
            out.append(MonthRecapture(month=month, run=captured.outcome))
            continue
        savepoint = ctx.conn.begin_nested()
        try:
            stored = store_snapshot(ctx, month)
        except RuleViolationError as exc:
            savepoint.rollback()
            codes = exc.codes
            if HEALTH_MONTH_END_INCOMPLETE in codes:
                gaps = _incomplete(net_worth(ctx.conn, end))
                codes = (*codes, *(gap.code.value for gap in gaps))
            out.append(MonthRecapture(month=month, run=captured.outcome, refused=codes))
            continue
        savepoint.commit()
        out.append(MonthRecapture(month=month, run=captured.outcome, snapshot=stored.outcome))
    return out


# --- hausbuch health-check (D259 amended 17 Nov 2026, §16.1) --------------------------------

EURO = Decimal("1")
POINT = Decimal("0.001")  # 0.1 percentage points of a ratio
TENTH = Decimal("0.1")


def levers_in_force_at(conn: Connection, at: datetime) -> HouseholdLevers:
    """The levers of the default household scenario in force at the instant `at` (phase 10
    D307: what a stored month's recomputation reads): created at or before it, not withdrawn,
    not superseded by a row created at or before it, the newest first (then the id, as
    household_levers orders it); the defaults when none was."""
    hs = household_scenario_table.c
    later = household_scenario_table.alias("later")
    row = conn.execute(
        select(hs.levers)
        .where(
            hs.is_default.is_(True),
            hs.withdrawn.is_(False),
            hs.created_at <= at,
            ~exists().where(later.c.supersedes_id == hs.id, later.c.created_at <= at),
        )
        .order_by(hs.created_at.desc(), hs.id)
        .limit(1)
    ).one_or_none()
    return HouseholdLevers() if row is None else HouseholdLevers.model_validate(row.levers)


def _one_offs_left_out_since(conn: Connection) -> str | None:
    """Phase 10 D308: the first month of the newest unbroken run of stored months whose key
    figures leave the one-offs out of the savings rate („Seit <Monat>: Einmaliges nicht im
    Schnitt“), from the newest row of each month, so a month stored again under D308 before
    one that kept its old figures (`recapture-months`) never names a start that months with
    one-offs follow; None while the newest stored month does not leave them out. The months
    stored before keep their figures (D242)."""
    h = health_snapshot_table.c
    rows = conn.execute(
        select(h.month_end, h.figures).order_by(h.month_end, h.created_at.desc(), h.id)
    )
    seen: set[date] = set()
    since: str | None = None
    for row in rows:
        if row.month_end in seen:
            continue
        seen.add(row.month_end)
        rate = (row.figures or {}).get("savings_rate") or {}
        if not rate.get("one_offs_left_out"):
            since = None
        elif since is None:
            since = month_of(row.month_end)
    return since


def _stored_levers(figures: HealthSnapshotFigures, in_force: HouseholdLevers) -> HouseholdLevers:
    """The reserve levers a snapshot was computed with, read back from its stored reserve
    (the target in months and the accounts the lever added or removed), so a lever changed
    since does not move the recomputation; the needs-and-wants overrides (phase 10 D305: the
    reserve's need) from `in_force`, the default scenario in force when it was stored."""
    if figures.reserve is None:
        return HouseholdLevers(budget_class_overrides=in_force.budget_class_overrides)
    accounts = figures.reserve.accounts
    return HouseholdLevers(
        budget_class_overrides=in_force.budget_class_overrides,
        reserve_target_months=figures.reserve.target_months,
        reserve_accounts=ReserveAccounts(
            added=[a.account_id for a in accounts if a.origin is ReserveOrigin.ADDED],
            removed=[a.account_id for a in accounts if a.origin is ReserveOrigin.REMOVED],
        ),
    )


def _compared(
    figures: HealthSnapshotFigures, net_worth_total: Decimal
) -> dict[str, tuple[Decimal | None, Decimal]]:
    """§16.1's figures with their tolerance step: amounts to the euro, ratios to 0.1
    percentage points, months to 0.1."""
    rate, reserve_, debt_ = figures.savings_rate, figures.reserve, figures.debt
    out: dict[str, tuple[Decimal | None, Decimal]] = {
        "net_worth": (net_worth_total, EURO),
        "savings_rate_month": (figures.month.savings_rate, POINT),
        "savings_rate_window": (None if rate is None else rate.rate, POINT),
        "reserve_amount": (None if reserve_ is None else reserve_.amount, EURO),
        "reserve_months": (None if reserve_ is None else reserve_.months, TENTH),
        "debt_ratio": (None if debt_ is None else debt_.debt_ratio, POINT),
        "debt_service_ratio": (None if debt_ is None else debt_.debt_service_ratio, POINT),
        "debt_to_income": (None if debt_ is None else debt_.debt_to_income, TENTH / 10),
        "free_cash": (figures.free_cash, EURO),
    }
    for item in [] if debt_ is None else debt_.properties:
        out[f"ltv:{item.property_id}"] = (item.ltv, POINT)
    return out


def _rounded(value: Decimal | None, step: Decimal) -> Decimal | None:
    return None if value is None else value.quantize(step, rounding=ROUND_HALF_UP)


def _input_checks(month: str, stored: NetWorth, now: NetWorth) -> list[HealthCheckInput]:
    """Each account and position line of the month-end run against the same day read again
    from its sources (a statement's balance, a depot's report, an exchange's typed balance,
    a wallet's chain balance, as the net worth reads them): agrees when the value is equal
    to the cent. The reading's own gaps disagree too (review of PR #426): a line of the
    reading without a value that the run does not hold (a holding the run omitted), and each
    gap to-do of the reading (`_incomplete`) beyond what such a line already names, its text
    the reason."""
    run_id = None if stored.run is None else stored.run.net_worth_run_id

    def key(line: NetWorthLine) -> tuple:
        return (line.account_id, line.asset_id)

    # Phase 6 D292 (3): a stored run holds money in transit inside the receiving account's
    # balance row, so the reading is compared with it folded in the same way.
    now_lines = merge_transit(now.lines)
    current = {key(line): line for line in now_lines if line.account_id is not None}
    out = []
    for line in stored.lines:
        if line.account_id is None:
            continue
        again = current.get(key(line))
        if again is None or again.value_eur is None:
            reason = "Am Monatsende heute nicht mehr bewertet"
        elif again.value_eur != line.value_eur:
            reason = "Der Wert am Monatsende weicht heute vom gespeicherten ab"
        else:
            reason = None
        out.append(
            HealthCheckInput(
                month=month,
                net_worth_run_id=run_id,
                account_id=line.account_id,
                agrees=reason is None,
                reason=reason,
            )
        )
    held = {key(line) for line in stored.lines if line.account_id is not None}
    for line in now_lines:
        if line.account_id is None or line.value_eur is not None or key(line) in held:
            continue
        where = (
            line.label if line.account_label is None else f"{line.label} („{line.account_label}“)"
        )
        out.append(
            HealthCheckInput(
                month=month,
                net_worth_run_id=run_id,
                account_id=line.account_id,
                agrees=False,
                reason=f"Am Monatsende ohne Wert und nicht im gespeicherten Abschluss: {where}",
            )
        )
    for gap in _incomplete(now):
        if gap.code in UNVALUED_LINE_GAPS:
            continue  # its line, valued or not, is checked above
        out.append(
            HealthCheckInput(month=month, net_worth_run_id=run_id, agrees=False, reason=gap.text)
        )
    return out


# The gaps a position line without a value carries itself (net_worth._positions and
# _unbooked_funds), so health-check names the line rather than the to-do as well.
UNVALUED_LINE_GAPS = frozenset(
    {
        NetWorthTodoCode.PRICE_MISSING,
        NetWorthTodoCode.POSITION_NOT_RECONCILED,
        NetWorthTodoCode.POSITION_NOT_BOOKED,
    }
)


# The rule versions of the months stored before phase 10 D334 (§7.18 (f) 1): their one-offs
# were read by code (D307's codes under the switches in force, and the payments marked), so
# health-check reads them that way; a month stored since reads D334's decision over the
# answers and judgements stored by then. The hashes are tests/rules/test_phase10_budget.py's.
PRE_D334_RULE_VERSIONS = frozenset(
    {
        "1a81f62877cf958eca3c22b40e99c3ba14a5862844d95ed1e0fe983fe1cf9784",
        "3d24e195585146a011f8ec677ef054a8d19cccd92998db4b178c357317f4551d",
        "19e42b2973de12a8fc88b5186f811b2939d19bab14168566651054e806ddc9b2",
        "2b975321a70b2f6db315190b54d89f696e96b793c6f4093ac5363cadd26e9ed0",
        "5f75a9856b0a2a7e0d14cc596036e57a561920b9e08355d5e01eb4cb3c407d0a",
        "95bb50becb8276c0d43ceb4b819340a35d49ef35a7018fc9c4f140b7b278162e",
        "4d93304a45a87d60a55580af5a3118b2b004c181472c00a9a0cefc254910a849",
        "2be79766313295eca12f6e626be167d119bfb12d15f7c90649cb32c1335bb350",
        "391f44a767b0342776c899186896dab7b982cf421b6f54281447477e51cc7acc",
        # part (i) of §7.18, live before D334 (PR #929)
        "6c6921f3230a87b8734b6c333619d07d3aef8b299e7087fd5fe3f4d15954d8fe",
        "518363fca732c09c9b144e374947f6405df5349e46505eaf8d1475879fb6df23",
    }
)


def _one_off_changes(
    conn: Connection,
    month: str,
    snapshot: HealthSnapshot,
    in_force: HouseholdLevers,
    now,  # noqa: ANN001 - services.judgements.OneOffReading
    today: date,
) -> list[HealthCheckOneOff]:
    """The month's payments whose one-off reading now differs from the reading when it was
    stored (see PRE_D334_RULE_VERSIONS)."""
    from hausbuch.rules.household.taxonomy import one_off_codes

    from .judgements import one_off_reading
    from .spending_marks import allocation_answers

    lines = [d.line for d in now.decided.values()]
    if snapshot.rule_version in PRE_D334_RULE_VERSIONS:
        codes = one_off_codes(in_force.one_off_overrides)
        answers = allocation_answers(conn, snapshot.created_at)

        def then(allocation_id: UUID, category: AllocationCategory) -> bool:
            return category in codes or answers.get(allocation_id) is SpendingMarkAnswer.ONE_OFF

    else:
        before = one_off_reading(conn, today, lines, answers_as_of=snapshot.created_at)

        def then(allocation_id: UUID, category: AllocationCategory) -> bool:
            del category
            return allocation_id in before.one_off_ids

    out = []
    for d in now.decided.values():
        line = d.line
        if f"{line.booked_on.year:04d}-{line.booked_on.month:02d}" != month:
            continue
        stored = then(line.allocation_id, line.category)
        if stored != d.decision.one_off:
            out.append(
                HealthCheckOneOff(
                    month=month,
                    allocation_id=line.allocation_id,
                    stored=stored,
                    now=d.decision.one_off,
                    step=d.decision.step.value,
                )
            )
    out.sort(key=lambda r: str(r.allocation_id))
    return out


def health_check(conn: Connection, first: str, last: str, today: date) -> HealthCheckResult:
    """D259 amended: each month from `first` to `last` with a stored snapshot (its newest
    row) is recomputed from the stored rows, with the month-end run the snapshot names and
    the reserve levers it stored, and each §16.1 figure compared within its tolerance; the
    net worth is the run's total against the same day read again, and each of the run's
    account lines is an input checked against that read. A month without a snapshot is
    left out at either end of the range; raises health.range_invalid for an empty range and
    health.month_end_missing when no month of it has a snapshot or one between two that do
    has none (the months compared are consecutive)."""
    months = months_between(first, last)
    if not months:
        raise RuleViolationError([HEALTH_RANGE_INVALID], f"{first} comes after {last}")
    stored = _newest_snapshots(conn, months)
    if not stored:
        raise RuleViolationError(
            [HEALTH_MONTH_END_MISSING], f"no month from {first} to {last} has a snapshot"
        )
    checked = sorted(stored)
    gaps = [m for m in months_between(checked[0], checked[-1]) if m not in stored]
    if gaps:
        raise RuleViolationError(
            [HEALTH_MONTH_END_MISSING],
            f"the months between have no snapshot: {', '.join(gaps)} („Kennzahlen festhalten“)",
        )
    from .judgements import one_off_reading

    span = months_between(FIRST_MONTH, checked[-1])
    by_codes: dict[frozenset[AllocationCategory], dict[str, MonthRead]] = {}
    rows: list[HealthCheckRow] = []
    inputs: list[HealthCheckInput] = []
    one_offs: list[HealthCheckOneOff] = []
    reading = one_off_reading(conn, today)
    for month in checked:
        snapshot = stored[month]
        run = stored_run(conn, snapshot.net_worth_run_id)
        if run is None:  # unreachable: runs are append-only
            raise RuleViolationError([HEALTH_MONTH_END_MISSING], f"{month}: its run is gone")
        # Phase 10 D307: the switches of the default scenario in force when it was stored
        in_force = levers_in_force_at(conn, snapshot.created_at)
        codes = levers_one_off_codes(in_force)
        if codes not in by_codes:
            by_codes[codes] = read_months(conn, span, today, codes)
        reads = by_codes[codes]
        again = net_worth(conn, run.on)
        recomputed = snapshot_figures(
            conn, reads, month, run, _stored_levers(snapshot.figures, in_force)
        )
        held = _compared(snapshot.figures, run.total)
        fresh = _compared(recomputed, again.total)
        for figure in sorted(held.keys() | fresh.keys()):
            value, step = held.get(figure, (None, EURO))
            new, step = fresh.get(figure, (None, step))
            rows.append(
                HealthCheckRow(
                    month=month,
                    figure=figure,
                    stored=None if value is None else str(value),
                    recomputed=None if new is None else str(new),
                    equal=_rounded(value, step) == _rounded(new, step),
                )
            )
        inputs += _input_checks(month, run, again)
        one_offs += _one_off_changes(conn, month, snapshot, in_force, reading, today)
    return HealthCheckResult(
        months=checked,
        rows=rows,
        inputs=inputs,
        match=all(r.equal for r in rows) and all(i.agrees for i in inputs),
        one_offs=one_offs,
    )
