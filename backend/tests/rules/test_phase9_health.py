"""Phase 9 step 1: the real rules of rules/health/ against the fixtures of
tests/fixtures/phase9/ (docs/phases/phase-9.md §4, §5, §15.1), pure, no database.

fixture_models_phase9.py recomputes each `expect` on load with its own reference functions;
this file runs the production functions on the same cases and compares, so a rule and its
fixture can only agree by computing the same figure. A case still marked `pending` is skipped.
Plus what the fixtures cannot hold: the to-do texts, several properties, a month not closed in
the series, the D234 recode of a flagged line, and two stale accounts."""

from collections import defaultdict
from datetime import UTC, date, datetime, time
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from uuid import UUID, uuid4

import fixture_models_phase9 as phase9
import pytest

from hausbuch.rules import investment_split as X
from hausbuch.rules.budget import budget as BU
from hausbuch.rules.health import bands as B
from hausbuch.rules.health import figures as F
from hausbuch.rules.health import month as M
from hausbuch.rules.health import window as W
from hausbuch.rules.household.cashflow import month_cashflow
from hausbuch.rules.plan import levers as L
from hausbuch.rules.plan import paths as P
from hausbuch.rules.plan import projection as N
from hausbuch.rules.plan import savings_plans as S
from hausbuch.rules.plan import surplus as U
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.common import Fraction as ExactShare
from hausbuch.schemas.health import (
    AccountCoverage,
    BandLimits,
    ClosedReasonCode,
    Debt,
    EstimateSource,
    Health,
    HealthTodoCode,
    HouseholdMonth,
    LightColour,
    LimitOrigin,
    MarkedFigure,
    MonthFacts,
    MonthLine,
    PropertyLtv,
    Reserve,
    ReserveBalance,
    ReserveNeedBasis,
    ReserveOrigin,
    ReserveState,
    RunTotals,
    SavingsRate,
    ScenarioValue,
    Window,
    ratio,
)
from hausbuch.schemas.household import BudgetClass, NetWorthClass
from hausbuch.schemas.net_worth import NetWorth, NetWorthLine, NetWorthLineKind
from hausbuch.schemas.plan import HouseholdLevers, ReserveAccounts, SurplusKey

CLOSED = phase9.load("closed_month")
MONTH = phase9.load("household_month")
RATE = phase9.load("savings_rate")
RESERVE = phase9.load("reserve")
DEBT = phase9.load("debt")
SERIES = phase9.load("net_worth_series")
ZERO = Decimal("0.00")
SAVING_KINDS = {"savings", "depot", "exchange"}  # services/transfers.saved_in's in-legs


def _live(case) -> None:
    if case.pending:
        pytest.skip(f"pending step {case.pending}")


def uid(key: str) -> UUID:
    return phase9.key_uuid(key)


# --- closed_month.yaml ---------------------------------------------------------------


def facts(case, month, covered_to, own_opening) -> MonthFacts:
    return MonthFacts(
        month=month,
        accounts=[
            AccountCoverage(
                account_id=uid(a.key),
                label=a.key,
                credit_card=a.kind == "credit_card",
                first_day=a.first_day,
                covered_to=covered_to.get(a.key),
                idle=a.key in case.idle_card,
                own_opening=own_opening,
            )
            for a in case.accounts
        ],
        lines_waiting=case.lines_waiting,
        transfers_open=case.transfers_open,
    )


@pytest.mark.parametrize("case", CLOSED.cases, ids=lambda c: c.id)
def test_closed_month(case):
    _live(case)
    if case.closed_months is not None:
        got = W.window(case.closed_months)
        assert got.months == case.expect_window.months
        assert got.enough == case.expect_window.enough
        assert [t.code for t in W.window_todos(got)] == case.expect_todos
        return
    runs = [(case.month, case.covered_to, False, case.expect)]
    runs += [(v.month, v.covered_to, v.own_opening, v.expect) for v in case.variants]
    for month, covered_to, own, expect in runs:
        if month is None or expect is None:
            continue
        got = W.closed(facts(case, month, covered_to, own))
        assert got.closed == expect.closed, (case.id, month)
        assert [(r.code, r.account_id, r.count) for r in got.reasons] == [
            (r.code, None if r.account is None else uid(r.account), r.count) for r in expect.reasons
        ], (case.id, month)
        assert [t.code for t in got.todos] == expect.todos, (case.id, month)


def test_closed_month_todos_name_the_button():
    month = MonthFacts(
        month="2027-03",
        accounts=[
            AccountCoverage(
                account_id=uid("card"),
                label="Karte",
                credit_card=True,
                first_day=date(2026, 1, 1),
                covered_to=date(2027, 2, 28),
            ),
            AccountCoverage(account_id=uid("new"), label="Neu"),  # nothing imported yet
        ],
        lines_waiting=1,
        transfers_open=3,
    )
    got = W.closed(month)
    assert [r.code for r in got.reasons] == [
        ClosedReasonCode.ACCOUNT_NOT_COVERED,
        ClosedReasonCode.ACCOUNT_NOT_COVERED,
        ClosedReasonCode.LINES_WAITING,
        ClosedReasonCode.TRANSFER_OPEN,
    ]
    card, new, waiting, transfers = got.todos
    assert card.action == "Kreditkartenabrechnung hochladen" and "„Karte“" in card.text
    assert card.href == f"/accounts/{uid('card')}?tab=kontoauszuege"
    assert new.action == "Kontoauszug hochladen"
    assert waiting.action == "Zu prüfen öffnen" and "Ein Umsatz" in waiting.text
    assert transfers.action == "Gegenbuchung zuordnen" and "3 Umbuchungen" in transfers.text


def test_an_idle_card_does_not_cover_a_month_before_its_first_statement():
    """Review finding 5: an idle card (D122 amended (6)) whose first statement starts after
    the month and declares no opening of its own was in use before it, so the month is not
    covered by it; from its first statement on it is."""

    def month(name: str) -> MonthFacts:
        return MonthFacts(
            month=name,
            accounts=[
                AccountCoverage(
                    account_id=uid("card"),
                    label="Karte",
                    credit_card=True,
                    first_day=date(2026, 6, 3),
                    covered_to=date(2026, 6, 30),
                    idle=True,
                    own_opening=False,
                )
            ],
        )

    before = W.closed(month("2026-03"))
    assert not before.closed
    assert [(r.code, r.account_id) for r in before.reasons] == [
        (ClosedReasonCode.ACCOUNT_NOT_COVERED, uid("card"))
    ]
    assert W.closed(month("2026-06")).closed
    assert W.closed(month("2026-09")).closed  # idle: covered after its last statement too


def test_a_month_missing_from_the_mapping_is_not_closed():
    got = W.window({"2027-01": True, "2027-03": True, "2027-04": True})
    assert got.months == ["2027-03", "2027-04"] and not got.enough
    assert W.window({}).months == [] and W.window_todos(W.window({}))[0].code is (
        HealthTodoCode.TOO_FEW_MONTHS
    )


# --- household_month.yaml ------------------------------------------------------------


def household(month, lines):
    """What the service hands the rule: the private lines (D234's flag from the Beleg link),
    the rental lines per property (one here), and the saved amount of the transfer links
    whose in-leg is a savings, depot or exchange account (phase 6 saved_in)."""
    ids = {id(line): uuid4() for line in lines}

    def as_line(line):
        return MonthLine(
            allocation_id=ids[id(line)],
            category=line.category,
            amount=line.amount,
            purchase_cost=(line.private_cost_for or "").startswith("nebenkosten_"),
        )

    private = [as_line(li) for li in lines if li.account != "rental"]
    rental = [as_line(li) for li in lines if li.account == "rental"]
    legs = defaultdict(list)
    for line in lines:
        if line.links:
            legs[line.links].append(line)
    saved, link_ids = ZERO, []
    for pair in legs.values():
        ins = [li for li in pair if li.amount > 0 and li.account in SAVING_KINDS]
        outs = [li for li in pair if li.amount < 0 and li.account not in SAVING_KINDS]
        if len(pair) == 2 and ins and outs:
            saved += ins[0].amount
            link_ids += [ids[id(li)] for li in pair]
    flow = month_cashflow(month, M.cashflow_rows(private), saved=saved)
    blocks = [M.rental_month(month, uid("flat"), rental)] if rental else []
    got = M.household_month(flow, blocks, lines=private, link_sources=link_ids)
    return got, blocks, ids


def compare(got, blocks, expect, where):
    want = expect.model_dump(exclude_none=True)
    have = got.model_dump()
    have["interest"] = sum((b.interest for b in blocks), ZERO)
    for name, value in want.items():
        assert have[name] == value, (where, name, have[name], value)


@pytest.mark.parametrize("case", MONTH.cases, ids=lambda c: c.id)
def test_household_month(case):
    _live(case)
    if case.months:
        net = ZERO
        for m in case.months:
            got, blocks, _ = household(m.month, m.lines)
            compare(got, blocks, m.expect, (case.id, m.month))
            net += got.invested_property
        assert net == case.net_invested_property
        return
    got, blocks, ids = household(case.month, case.lines)
    compare(got, blocks, case.expect, case.id)
    # principle 2: every id a field names is one of the month's lines
    for name, named in got.sources.items():
        assert set(named) <= set(ids.values()), (case.id, name)


def test_a_flagged_line_counts_as_invested_whatever_it_was_booked_as():
    """D234's recode in the rule: the notary's bill booked as Sonstiges still leaves spending
    once its document is the Beleg of a Nebenkosten row; flagging is idempotent."""
    salary = MonthLine(allocation_id=uuid4(), category=C.HH_SALARY, amount=Decimal("3000.00"))
    notary = MonthLine(
        allocation_id=uuid4(),
        category=C.HH_OTHER,
        amount=Decimal("-1800.00"),
        purchase_cost=True,
    )
    lines = [salary, notary]
    flow = month_cashflow("2027-03", M.cashflow_rows(lines), saved=ZERO)
    got = M.household_month(flow, lines=lines)
    assert got.private_spending == ZERO and got.saved == Decimal("3000.00")
    assert got.invested_property == Decimal("1800.00") and got.invested == Decimal("1800.00")
    assert got.sources["invested_property"] == [notary.allocation_id]
    already = notary.model_copy(update={"category": C.HH_INVESTMENT_PROPERTY})
    assert M.cashflow_rows([already]) == M.cashflow_rows([notary])


def test_two_properties_add_up():
    def rent(prop, amount, principal):
        return M.rental_month(
            "2027-03",
            uid(prop),
            [
                MonthLine(allocation_id=uuid4(), category=C.RENT_COLD, amount=Decimal(amount)),
                MonthLine(
                    allocation_id=uuid4(), category=C.LOAN_PRINCIPAL, amount=Decimal(principal)
                ),
            ],
        )

    flow = month_cashflow("2027-03", [], saved=ZERO)
    got = M.household_month(
        flow, [rent("one", "900.00", "-300.00"), rent("two", "700.00", "-200.00")]
    )
    assert got.rental_result == Decimal("1600.00") and got.principal == Decimal("500.00")
    assert got.rental_cash == Decimal("1100.00") and len(got.sources["rental_result"]) == 2


def test_lines_that_do_not_match_the_cashflow_are_refused():
    line = MonthLine(allocation_id=uuid4(), category=C.HH_SALARY, amount=Decimal("10.00"))
    flow = month_cashflow("2027-03", [], saved=ZERO)
    with pytest.raises(ValueError):
        M.household_month(flow, lines=[line])
    other = M.rental_month("2027-04", uid("flat"), [])
    with pytest.raises(ValueError):
        M.household_month(flow, [other])


def hm(
    month,
    *,
    private_income=ZERO,
    private_spending=ZERO,
    one_off=ZERO,
    rental_result=ZERO,
    principal=ZERO,
) -> HouseholdMonth:
    """A valid HouseholdMonth from its five free fields; the rest follow §4.2."""
    income = private_income + rental_result
    regular = private_spending - one_off
    cash = rental_result - principal
    return HouseholdMonth(
        month=month,
        private_income=private_income,
        private_spending=private_spending,
        one_off_spending=one_off,
        regular_spending=regular,
        rental_result=rental_result,
        rental_cash=cash,
        income=income,
        spending=private_spending,
        saved=income - private_spending,
        principal=principal,
        invested_property=ZERO,
        invested=ZERO,
        free_cash=private_income - regular + cash,
        savings_rate=ratio(income - private_spending, income),
    )


# --- savings_rate.yaml ---------------------------------------------------------------


@pytest.mark.parametrize("case", RATE.cases, ids=lambda c: c.id)
def test_savings_rate(case):
    _live(case)
    window = [
        hm(
            m.month,
            private_income=m.income,
            private_spending=m.income - m.saved,
            one_off=m.one_off_spending,
            principal=m.principal,
        )
        for m in case.months
    ]
    got = F.savings_rate(window)
    want = case.expect
    assert (got.saved, got.income, got.one_off_spending, got.principal) == (
        want.saved,
        want.income,
        want.one_off_spending,
        want.principal,
    )
    assert (got.rate, got.rate_regular, got.rate_without_principal) == (
        want.rate,
        want.rate_regular,
        want.rate_without_principal,
    )
    assert {m.month: m.rate for m in got.months} == want.months


# --- reserve.yaml --------------------------------------------------------------------


SIX = HouseholdLevers(reserve_target_months=Decimal("6"))


def scenario(key, day, value, *, default=True, withdrawn=False, at=time(8)) -> ScenarioValue:
    """A scenario row written on `day` (the fixture gives the day; the time orders a day)."""
    return ScenarioValue(
        scenario_id=uid(key),
        created_on=day,
        recorded_at=datetime.combine(day, at, tzinfo=UTC),
        default=default,
        withdrawn=withdrawn,
        value_today=Decimal(value),
    )


def owner_ids(cases) -> dict[str, UUID]:
    """Owner keys to ids that sort as the keys do (A before B), as phase 6's cent rule breaks
    a tie by the owner's sort key; key_uuid's order would be arbitrary."""
    keys = sorted({o for c in cases for b in c.balances for o in b.owners})
    return {k: UUID(int=i + 1) for i, k in enumerate(keys)}


OWNERS = owner_ids(RESERVE.cases)


def exact(share: Decimal) -> ExactShare:
    f = Fraction(share)
    return ExactShare(numerator=f.numerator, denominator=f.denominator)


def balance_of(b) -> ReserveBalance:
    return ReserveBalance(
        account_id=uid(b.key),
        label=b.key,
        kind=b.kind,
        rental=b.purpose == "rental",
        balance=b.balance,
        as_of=b.as_of,
        owners={OWNERS[o]: exact(share) for o, share in b.owners.items()},
    )


def private_lines(lines) -> list[MonthLine]:
    """The private lines of `household` (fresh ids; the need's placement reads none)."""
    return [
        MonthLine(
            allocation_id=uuid4(),
            category=li.category,
            amount=li.amount,
            purchase_cost=(li.private_cost_for or "").startswith("nebenkosten_"),
        )
        for li in lines
        if li.account != "rental"
    ]


@pytest.mark.parametrize("case", RESERVE.cases, ids=lambda c: c.id)
def test_reserve(case):
    _live(case)
    # each month's C is the case's mean C, so the window's mean is it
    window = [
        hm(
            phase9.add_months("2027-05", k - len(case.need_months) + 1),
            rental_result=case.mean_rental_cash,
        )
        for k in range(len(case.need_months))
    ]
    levers = HouseholdLevers(
        reserve_target_months=case.levers.reserve_target_months,
        reserve_accounts=ReserveAccounts(
            added=[uid(k) for k in case.levers.reserve_accounts.added],
            removed=[uid(k) for k in case.levers.reserve_accounts.removed],
        ),
    )
    got = F.reserve(
        [balance_of(b) for b in case.balances], window, case.need_months, levers, today=case.today
    )
    want = case.expect
    by_key = {uid(b.key): b.key for b in case.balances}
    origin = {by_key[a.account_id]: a.origin for a in got.accounts}
    assert [k for k, o in origin.items() if o is not ReserveOrigin.REMOVED] == want.counted
    assert [k for k, o in origin.items() if o is ReserveOrigin.ADDED] == want.added
    assert [k for k, o in origin.items() if o is ReserveOrigin.REMOVED] == want.removed
    assert (got.amount, got.need, got.months, got.target, got.gap, got.state) == (
        want.amount,
        want.need,
        want.months,
        want.target,
        want.gap,
        want.state,
    )
    assert got.need_codes == want.need_codes
    assert (got.need_basis, got.need_basis_from) == (ReserveNeedBasis.NEEDS, F.NEED_BASIS_FROM)
    assert got.by_owner == {OWNERS[o]: v for o, v in want.by_owner.items()}
    assert [t.code for t in got.todos] == want.todos


def test_two_stale_accounts_each_get_their_todo():
    owners = {UUID(int=1): exact(Decimal("1"))}
    balances = [
        ReserveBalance(
            account_id=uid(key),
            label=key,
            kind=kind,
            balance=Decimal("100.00"),
            as_of=date(2027, 5, 20),
            owners=owners,
        )
        for key, kind in (("giro", "bank_current"), ("karte", "credit_card"))
    ]
    got = F.reserve(
        balances,
        [hm("2027-05", private_spending=Decimal("100.00"))],
        [{C.HH_RENT: Decimal("100.00")}],
        SIX,
        today=date(2027, 6, 3),
    )
    assert [t.code for t in got.todos] == [HealthTodoCode.BALANCE_STALE] * 2
    assert got.todos[0].action == "Kontoauszug hochladen"
    assert got.todos[1].action == "Kreditkartenabrechnung hochladen"
    assert got.todos[1].href == f"/accounts/{uid('karte')}?tab=kontoauszuege"
    # seven days old is not stale yet (rules/valuation.STALE_AFTER_DAYS)
    fresh = F.reserve(balances, [hm("2027-05")], [{}], SIX, today=date(2027, 5, 27))
    assert fresh.todos == [] and fresh.months is None
    # A card idle by phase 5 D122 amended (6) sends no statement, so its old one is no gap.
    idle = [balances[0], balances[1].model_copy(update={"idle": True, "balance": Decimal("0")})]
    quiet = F.reserve(idle, [hm("2027-05")], [{}], SIX, today=date(2027, 6, 3))
    assert [t.href for t in quiet.todos] == [f"/accounts/{uid('giro')}?tab=kontoauszuege"]


def test_an_account_without_shares_leaves_by_owner_empty():
    plain = ReserveBalance(
        account_id=uid("giro"),
        label="Giro",
        kind="bank_current",
        balance=Decimal("10.00"),
        as_of=date(2027, 6, 2),
    )
    got = F.reserve([plain], [hm("2027-05")], [{}], SIX, today=date(2027, 6, 3))
    assert got.amount == Decimal("10.00") and got.by_owner == {}


def test_a_reserve_below_zero_is_below_zero_months():
    """An overdrawn account or a card's debt above the balances (D237) gives a reserve below
    0: its months are negative, never a validation error (it raised until step 2)."""
    overdrawn = ReserveBalance(
        account_id=uid("giro"),
        label="Giro",
        kind="bank_current",
        balance=Decimal("-300.00"),
        as_of=date(2027, 6, 2),
    )
    window = [hm("2027-05", private_spending=Decimal("100.00"))]
    got = F.reserve(
        [overdrawn], window, [{C.HH_RENT: Decimal("100.00")}], SIX, today=date(2027, 6, 3)
    )
    assert got.amount == Decimal("-300.00")
    assert got.months is not None and got.months < 0
    assert got.state is ReserveState.BELOW


def test_the_need_is_taken_from_the_window_means():
    """Phase 10 D305: need-class spending only; the window's regular spending (wants too)
    does not reach it."""
    window = [
        hm("2027-03", private_spending=Decimal("900.00"), rental_result=Decimal("-10.00")),
        hm("2027-04", private_spending=Decimal("900.00"), rental_result=Decimal("-10.00")),
        hm("2027-05", private_spending=Decimal("901.00"), rental_result=Decimal("20.00")),
    ]
    needs = [
        {C.HH_RENT: Decimal("100.00")},
        {C.HH_RENT: Decimal("100.00")},
        {C.HH_RENT: Decimal("101.00")},
    ]
    # mean need-class 100.33, mean C 0.00: no shortfall
    assert F.need(window, needs) == (Decimal("100.33"), {C.HH_RENT: Decimal("100.33")})
    with pytest.raises(ValueError):
        F.need([], [])
    with pytest.raises(ValueError, match="one need-class month"):
        F.need(window, needs[:2])


def test_the_need_is_the_budgets_notwendiges():
    """Phase 10 D305: the need's months are the Budget's Notwendiges, read through the one
    placement (rules.budget.need_spending): an override moves a code into or out of it, a
    want code and a one-off code stay out, a refund in a need code nets, and a payment
    marked one-off leaves its code's line."""
    lines = [
        MonthLine(allocation_id=uid("rent"), category=C.HH_RENT, amount=Decimal("-1000.00")),
        MonthLine(
            allocation_id=uid("market"), category=C.HH_SUPERMARKET, amount=Decimal("-300.00")
        ),
        MonthLine(allocation_id=uid("refund"), category=C.HH_SUPERMARKET, amount=Decimal("20.00")),
        MonthLine(allocation_id=uid("meal"), category=C.HH_RESTAURANT, amount=Decimal("-80.00")),
        MonthLine(allocation_id=uid("car"), category=C.HH_CAR_PURCHASE, amount=Decimal("-9000.00")),
        MonthLine(allocation_id=uid("tv"), category=C.HH_ENERGY, amount=Decimal("-500.00")),
    ]
    month = M.household_month(
        month_cashflow("2027-05", M.cashflow_rows(lines), saved=ZERO), [], lines=lines
    )
    plain = BU.need_spending(month, lines, {})
    assert plain == {
        C.HH_RENT: Decimal("1000.00"),
        C.HH_SUPERMARKET: Decimal("280.00"),
        C.HH_ENERGY: Decimal("500.00"),
    }
    moved = BU.need_spending(
        month, lines, {C.HH_RESTAURANT: BudgetClass.NEED, C.HH_ENERGY: BudgetClass.WANT}
    )
    assert moved == {
        C.HH_RENT: Decimal("1000.00"),
        C.HH_SUPERMARKET: Decimal("280.00"),
        C.HH_RESTAURANT: Decimal("80.00"),
    }
    marked = BU.need_spending(month, lines, {}, one_off_ids=frozenset({uid("tv")}))
    assert marked[C.HH_ENERGY] == ZERO
    # the same codes the Budget's Notwendiges shows for one month
    assert sum(plain.values(), ZERO) == Decimal("1780.00")


# --- debt.yaml -----------------------------------------------------------------------


def net_worth_of(case) -> NetWorth:
    loans = sum((loan.balance for loan in case.loans), ZERO)
    by_class = {**case.classes, NetWorthClass.LIABILITIES: -(loans + case.card_debt)}
    lines = [
        NetWorthLine(
            kind=NetWorthLineKind.PROPERTY,
            net_worth_class=NetWorthClass.PROPERTY,
            label=key,
            property_id=uid(key),
            value_eur=e.value,
            estimate=True,
        )
        for key, e in case.estimates.items()
    ] + [
        NetWorthLine(
            kind=NetWorthLineKind.LOAN,
            net_worth_class=NetWorthClass.LIABILITIES,
            label=f"Darlehen {i}",
            property_id=uid(loan.property),
            loan_id=uid(f"loan{i}"),
            value_eur=-loan.balance,
            estimate=True,
        )
        for i, loan in enumerate(case.loans)
    ]
    estimate = sum((e.value for e in case.estimates.values()), ZERO)
    return NetWorth(
        on=date(2027, 5, 31),
        total=sum(by_class.values(), ZERO),
        by_class=by_class,
        by_owner={},
        property_estimate=estimate,
        loan_balances=loans,
        property_net=estimate - loans,
        lines=lines,
    )


def debt_window(w):
    first = hm("2027-01", private_income=w.income, principal=w.principal)
    return [first, *(hm(f"2027-{k + 2:02d}") for k in range(w.months - 1))]


@pytest.mark.parametrize("case", DEBT.cases, ids=lambda c: c.id)
def test_debt(case):
    _live(case)
    nw = net_worth_of(case)
    got = F.debt(
        nw,
        debt_window(case.window),
        interest=case.window.interest,
        estimate_sources={uid(k): e.source for k, e in case.estimates.items()},
    )
    want = case.expect
    assert (got.gross_assets, got.liabilities, got.debt_ratio) == (
        want.gross,
        want.liabilities,
        want.debt_ratio,
    )
    assert {p.property_id: p.ltv for p in got.properties if p.ltv is not None} == {
        uid(k): v for k, v in want.ltv.items()
    }
    assert (got.debt_service_year, got.income_year) == (want.debt_service_year, want.income_year)
    assert (got.debt_service_ratio, got.debt_to_income) == (
        want.debt_service_ratio,
        want.debt_to_income,
    )
    if want.estimate_source is not None:
        assert {p.property_id: p.estimate_source for p in got.properties} == {
            uid(k): v for k, v in want.estimate_source.items()
        }
    if want.annualised_from_months is not None:
        assert got.months == want.annualised_from_months and got.annualised
    assert F.split(nw) == want.split
    gapped = {g.figure.value for g in got.gaps}
    assert ("debt_to_income" in gapped) == (want.debt_to_income is None)


def test_two_properties_each_get_their_ltv():
    base = DEBT.cases[0]  # one_loan
    case = base.model_copy(
        update={
            "estimates": {
                "p1": base.estimates["p1"],
                "p2": base.estimates["p1"].model_copy(update={"value": Decimal("100000.00")}),
            },
            "loans": [
                *base.loans,
                base.loans[0].model_copy(update={"property": "p2", "balance": Decimal("50000.00")}),
            ],
        }
    )
    sources = {uid("p1"): EstimateSource.SCENARIO, uid("p2"): EstimateSource.PURCHASE_PRICE}
    got = F.debt(
        net_worth_of(case),
        debt_window(case.window),
        interest=case.window.interest,
        estimate_sources=sources,
    )
    assert {p.property_id: p.ltv for p in got.properties} == {
        uid("p1"): Decimal("0.7388"),
        uid("p2"): Decimal("0.5000"),
    }
    with pytest.raises(ValueError):
        F.debt(net_worth_of(case), debt_window(case.window), interest=ZERO, estimate_sources={})


def test_a_property_without_a_loan_has_no_ltv():
    case = next(c for c in DEBT.cases if c.id == "no_loan")
    got = F.debt(
        net_worth_of(case),
        debt_window(case.window),
        interest=ZERO,
        estimate_sources={uid("p1"): EstimateSource.SCENARIO},
    )
    assert [(p.ltv, p.loan_balance) for p in got.properties] == [(None, ZERO)]


# --- net_worth_series.yaml -----------------------------------------------------------


def check_estimate(scenarios, month_end, purchase_price, want):
    got = F.estimate_on(scenarios, month_end, purchase_price)
    assert got.value == Decimal(want["property_estimate"])
    key = want["scenario"]
    assert got.scenario_id == (None if key is None else uid(key))
    assert got.source is (EstimateSource.PURCHASE_PRICE if key is None else EstimateSource.SCENARIO)


@pytest.mark.parametrize("case", SERIES.cases, ids=lambda c: c.id)
def test_net_worth_series(case):
    _live(case)
    if case.capture is not None:
        cap = case.capture
        rows = [scenario(s.id, s.created, s.value_today, default=s.default) for s in cap.scenarios]
        check_estimate(rows, cap.month_end, cap.purchase_price, case.expect)
        for v in case.variants:
            check_estimate(rows, v.month_end, cap.purchase_price, v.expect.model_dump())
        return
    want = phase9.NsExpect.model_validate(case.expect)
    runs = [
        RunTotals(
            net_worth_run_id=uid(r.id), month_end=r.month_end, created_at=r.created, total=r.total
        )
        for r in case.runs
    ]
    closed = [hm(m, private_income=s) for m, s in case.saved.items()]
    got = F.series(runs, closed)
    points = [p for p in got if p.net_worth_run_id is not None]
    assert [
        (p.month_end, p.net_worth_run_id, p.total, p.change, p.saved, p.other) for p in points
    ] == [
        (p.month_end, None if p.run is None else uid(p.run), p.total, p.change, p.saved, p.other)
        for p in want.points
    ]
    gaps = [p for p in got if p.net_worth_run_id is None]
    assert [p.month_end for p in gaps] == want.gaps
    assert sorted({p.todo.code for p in gaps}) == want.todos
    assert all(p.todo.action == "Monatsabschluss festhalten" for p in gaps)


def test_a_month_not_closed_has_a_change_but_no_saved():
    runs = [
        RunTotals(
            net_worth_run_id=uid(key),
            month_end=end,
            created_at=f"{end.isoformat()}T08:00:00Z",
            total=Decimal(total),
        )
        for key, end, total in (
            ("r1", date(2027, 3, 31), "100.00"),
            ("r2", date(2027, 4, 30), "150.00"),
        )
    ]
    _, second = F.series(runs, [])
    assert second.change == Decimal("50.00") and second.saved is None and second.other is None
    assert F.series([], []) == []


def test_the_estimate_skips_a_withdrawn_scenario():
    rows = [
        scenario("s1", date(2026, 12, 1), "310000.00"),
        scenario("s2", date(2027, 1, 5), "1.00", withdrawn=True),
    ]
    got = F.estimate_on(rows, date(2027, 1, 31), Decimal("300000.00"))
    assert got.scenario_id == uid("s1") and got.value == Decimal("310000.00")


def test_two_scenarios_of_one_day_the_later_wins_whatever_the_order():
    """„Wert heute“ changed twice on one day: the later row is the default of that evening,
    as services/scenarios.default_scenario orders it, not the first one handed in."""
    day = date(2027, 1, 5)
    morning = scenario("s1", day, "310000.00", at=time(9))
    evening = scenario("s2", day, "315000.00", at=time(18))
    for rows in ([morning, evening], [evening, morning]):
        got = F.estimate_on(rows, date(2027, 1, 31), Decimal("300000.00"))
        assert got.scenario_id == uid("s2") and got.value == Decimal("315000.00")
    # the same instant: the smallest id, as the service's `ORDER BY recorded_at DESC, id`
    twin = evening.model_copy(update={"scenario_id": UUID(int=1), "value_today": Decimal("1.00")})
    assert F.estimate_on([evening, twin], day, Decimal("0.00")).scenario_id == UUID(int=1)


# --- lights.yaml ---------------------------------------------------------------------

LIGHTS = phase9.load("lights")
WINDOW = Window(months=["2027-03", "2027-04", "2027-05"], enough=True)
INCOME = Decimal("10000.00")


def health_of(figures) -> Health:
    """A Health whose figures are the case's values (rates exact over an income of 10,000)."""
    rate = None
    if figures.savings_rate is not None:
        # Phase 10 D308: a case without savings_rate_regular is a rate that leaves the
        # one-offs out already (rate_regular gone); one with it is a row stored before
        regular = figures.savings_rate_regular
        rate = SavingsRate(
            saved=figures.savings_rate * INCOME,
            income=INCOME,
            one_off_spending=ZERO if regular is None else (regular - figures.savings_rate) * INCOME,
            principal=ZERO,
            rate=figures.savings_rate,
            rate_regular=regular,
            rate_without_principal=figures.savings_rate,
            one_offs_left_out=regular is None,
        )
    reserve = None
    if figures.reserve is not None:
        amount, target = figures.reserve.amount, figures.reserve.target
        reserve = Reserve(
            amount=amount,
            need=target,
            months=(amount / target).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP),
            target_months=Decimal("1"),
            target=target,
            gap=max(ZERO, target - amount),
            state=ReserveState.REACHED if amount >= target else ReserveState.BELOW,
        )
    properties = []
    if figures.ltv is not None:
        properties.append(
            PropertyLtv(
                property_id=uid("p1"),
                loan_balance=ZERO,
                estimate=ZERO,
                estimate_source=EstimateSource.SCENARIO,
                ltv=figures.ltv,
            )
        )
    debt = Debt(
        properties=properties,
        liabilities=ZERO,
        gross_assets=ZERO,
        debt_ratio=figures.debt_ratio,
        interest=ZERO,
        principal=ZERO,
        debt_service_year=ZERO,
        income_year=ZERO,
        debt_service_ratio=figures.debt_service_ratio,
        debt_to_income=figures.debt_to_income,
        months=3,
    )
    return Health(
        as_of=date(2027, 6, 3), window=WINDOW, savings_rate=rate, reserve=reserve, debt=debt
    )


def lights_runs(case):
    runs = [(case.figures, case.bands, case.expect)] if case.expect else []
    return runs + [(v.figures, v.bands, v.expect) for v in case.variants]


@pytest.mark.parametrize("case", LIGHTS.cases, ids=lambda c: c.id)
def test_lights(case):
    _live(case)
    for figures, bands, expect in lights_runs(case):
        got = B.lights(health_of(figures), bands)
        assert set(got) == set(MarkedFigure)
        for figure, want in expect.lights.items():
            mark = got[figure]
            assert (mark.colour, mark.sentences) == (want.colour, want.sentences), figure
            if mark.colour is not None:
                assert mark.origin is LimitOrigin.OWN_LEVER
        assert [t.code for t in B.bands_todos(bands)] == expect.todos


def test_an_empty_list_of_limits_is_unconfirmed():
    case = next(c for c in LIGHTS.cases if c.id == "worked")
    got = B.lights(health_of(case.figures), [])
    assert all(mark.colour is None and mark.origin is None for mark in got.values())
    todo = B.bands_todos([])
    assert [t.code for t in todo] == [HealthTodoCode.BANDS_UNCONFIRMED]
    assert todo[0].action == "Ampel-Grenzen festlegen"
    assert B.bands_todos(case.bands) == []


def test_the_highest_ltv_is_marked():
    case = next(c for c in LIGHTS.cases if c.id == "worked")
    health = health_of(case.figures)
    second = health.debt.properties[0].model_copy(
        update={"property_id": uid("p2"), "ltv": Decimal("1.0500")}
    )
    health.debt.properties.append(second)
    assert B.lights(health, case.bands)[MarkedFigure.LTV].colour is LightColour.RED


def test_the_reserve_mark_keeps_its_limits():
    band = BandLimits(figure=MarkedFigure.RESERVE, red=Decimal("0.5"))
    mark = B.light(Decimal("13410.00"), band, MarkedFigure.RESERVE, target=Decimal("26820.00"))
    assert (mark.colour, mark.green, mark.red) == (LightColour.AMBER, None, Decimal("0.5"))
    # without a target there is nothing to compare
    assert B.light(Decimal("1.00"), band, MarkedFigure.RESERVE).colour is None


# --- health_worked.yaml: §15.2 end to end (step 1's figures and marks) ----------------

WORKED = phase9.load("health_worked")


def run_net_worth(run, properties) -> NetWorth:
    """The newest run as phase 6's NetWorth: its classes, its liabilities negative, and one
    property and one loan line per property (the run's lines)."""
    loans = run.liabilities["loans"]
    by_class = {**run.by_class, NetWorthClass.LIABILITIES: -(loans + run.liabilities["other"])}
    lines = []
    for key, prop in properties.items():
        lines.append(
            NetWorthLine(
                kind=NetWorthLineKind.PROPERTY,
                net_worth_class=NetWorthClass.PROPERTY,
                label=key,
                property_id=uid(key),
                value_eur=prop.default_scenario.value_today,
                estimate=True,
            )
        )
        lines += [
            NetWorthLine(
                kind=NetWorthLineKind.LOAN,
                net_worth_class=NetWorthClass.LIABILITIES,
                label=f"Darlehen {i}",
                property_id=uid(key),
                loan_id=uid(f"{key}-loan{i}"),
                value_eur=-loan.balance,
                estimate=True,
            )
            for i, loan in enumerate(prop.loans)
        ]
    estimate = sum((p.default_scenario.value_today for p in properties.values()), ZERO)
    return NetWorth(
        on=run.month_end,
        total=run.total,
        by_class=by_class,
        by_owner={},
        property_estimate=estimate,
        loan_balances=loans,
        property_net=estimate - loans,
        lines=lines,
    )


# The sentences mockups 13 (limits not yet confirmed) and 13b (confirmed) print for §15.2,
# word for word: the mark's sentences when marked, an unmarked figure's intro sentence alone.
_INTROS = {
    MarkedFigure.LTV: ["Die Kredite der Wohnung machen 73,9 % ihres geschätzten Werts aus."],
    MarkedFigure.DEBT_SERVICE_RATIO: [
        "15,4 % eures Einkommens gehen für Zins und Tilgung an die Bank."
    ],
    MarkedFigure.DEBT_RATIO: ["Eure Schulden machen 64,9 % eures Vermögens aus."],
    MarkedFigure.DEBT_TO_INCOME: ["Eure Schulden sind 3,2 mal so hoch wie euer Jahreseinkommen."],
}
WORKED_TEXTS = {
    "figures_and_marks": {
        # Phase 10 D305: the need from need-class spending only (3853.33, 4470.00 before)
        MarkedFigure.RESERVE: [
            "Eure Reserve reicht für 4,4 Monate. Bis zu eurem eigenen Ziel fehlen 6.290 €."
        ],
        # Phase 10 D308: the Sparquote leaves the one-offs out (0.2571), no colour
        MarkedFigure.SAVINGS_RATE: [],
        MarkedFigure.LTV: [
            *_INTROS[MarkedFigure.LTV],
            "Das liegt zwischen euren Grenzen von 60,0 % und 100,0 %.",
        ],
        MarkedFigure.DEBT_SERVICE_RATIO: [
            *_INTROS[MarkedFigure.DEBT_SERVICE_RATIO],
            "Das liegt unter eurer Grenze von 30,0 %.",
        ],
        MarkedFigure.DEBT_RATIO: _INTROS[MarkedFigure.DEBT_RATIO],
        MarkedFigure.DEBT_TO_INCOME: _INTROS[MarkedFigure.DEBT_TO_INCOME],
    },
    "before_confirm_no_mark": {
        MarkedFigure.RESERVE: [],
        MarkedFigure.SAVINGS_RATE: [],
        **_INTROS,
    },
}


def test_the_sentences_render_each_format():
    """The formats of the marks' sentences (money, percent, months, multiple, a sign)."""
    assert B.format_money(Decimal("111.50")) == "112 €"
    assert B.format_money(Decimal("-11770.00")) == "-11.770 €"
    assert B.format_percent(Decimal("-0.4648")) == "-46,5 %"
    assert B.format_percent(Decimal("0")) == "0,0 %"
    assert B.format_months(Decimal("1.0")) == "1,0 Monate"
    assert B.format_multiple(Decimal("3.20")) == "3,2"
    with pytest.raises(ValueError, match="slot"):
        B.render("Eure Reserve von {f:unknown}.", {})
    reserve = Reserve(
        amount=Decimal("10000.00"),
        need=Decimal("4470.00"),
        months=Decimal("2.2"),
        target_months=Decimal("6"),
        target=Decimal("26820.00"),
        gap=Decimal("16820.00"),
        state=ReserveState.BELOW,
    )
    health = Health(as_of=date(2027, 6, 3), window=WINDOW, reserve=reserve)
    band = BandLimits(figure=MarkedFigure.RESERVE, red=Decimal("0.5"))
    marks = {
        MarkedFigure.RESERVE: B.light(
            reserve.amount, band, MarkedFigure.RESERVE, target=reserve.target
        )
    }
    assert B.with_texts(health, marks)[MarkedFigure.RESERVE].texts == [
        "Eure Reserve von 10.000 € liegt unter der Grenze von 13.410 €,"
        " die ihr selbst gesetzt habt."
    ]


@pytest.mark.parametrize(
    ("amount", "colour", "text"),
    [
        (
            Decimal("500.00"),
            LightColour.GREEN,
            "Eure Reserve von 500 € erreicht euer eigenes Ziel von 0 €.",
        ),
        (
            Decimal("-200.00"),
            LightColour.RED,
            "Eure Reserve von -200 € liegt unter der Grenze von 0 €, die ihr selbst gesetzt habt.",
        ),
    ],
)
def test_a_reserve_mark_without_a_need_has_no_months(amount, colour, text):
    """A need of 0 leaves `months` None and the target 0: the mark is green or red (amber
    cannot be reached) and its sentence renders without the months slot (PR #434 review A)."""
    reserve = Reserve(
        amount=amount,
        need=ZERO,
        months=None,
        target_months=Decimal("6"),
        target=ZERO,
        gap=max(ZERO, -amount),
        state=ReserveState.REACHED if amount >= 0 else ReserveState.BELOW,
    )
    health = Health(as_of=date(2027, 6, 3), window=WINDOW, reserve=reserve)
    band = BandLimits(figure=MarkedFigure.RESERVE, red=Decimal("0.5"))
    mark = B.light(amount, band, MarkedFigure.RESERVE, target=reserve.target)
    assert mark.colour is colour
    texts = B.with_texts(health, {MarkedFigure.RESERVE: mark})[MarkedFigure.RESERVE].texts
    assert texts == [text]


def test_a_red_savings_rate_above_zero_names_the_limit_not_a_deficit():
    """A red limit of 10 % and a rate of 5 %: the household earned more than it spent, so the
    sentence names the limit; below 0 the deficit sentences stay (PR #434 review F)."""
    band = BandLimits(figure=MarkedFigure.SAVINGS_RATE, red=Decimal("0.10"))
    rate = SavingsRate(
        saved=Decimal("500.00"),
        income=Decimal("10000.00"),
        one_off_spending=ZERO,
        principal=ZERO,
        rate=Decimal("0.0500"),
        rate_regular=Decimal("0.0500"),
        rate_without_principal=Decimal("0.0500"),
    )
    health = Health(as_of=date(2027, 6, 3), window=WINDOW, savings_rate=rate)
    mark = B.light(rate.rate, band, MarkedFigure.SAVINGS_RATE, regular=rate.rate_regular)
    assert (mark.colour, mark.sentences) == (LightColour.RED, ["savings_rate.red_limit"])
    texts = B.with_texts(health, {MarkedFigure.SAVINGS_RATE: mark})[MarkedFigure.SAVINGS_RATE]
    assert texts.texts == ["Eure Sparquote von 5,0 % liegt unter eurer Grenze von 10,0 %."]
    # at 0 exactly the limit sentence too; below 0 the deficit and the regular rate
    at_zero = B.light(ZERO, band, MarkedFigure.SAVINGS_RATE, regular=ZERO)
    assert at_zero.sentences == ["savings_rate.red_limit"]
    below = B.light(Decimal("-0.0100"), band, MarkedFigure.SAVINGS_RATE, regular=Decimal("0.0300"))
    assert below.sentences == ["savings_rate.red", "savings_rate.red_regular"]


@pytest.mark.parametrize("case", WORKED.cases, ids=lambda c: c.id)
def test_health_worked(case):
    """The whole of step 1 on §15.2's household: lines → months → window → figures → marks."""
    _live(case)
    hh, want = case.household, case.expect
    closed = [phase9.add_months(hh.newest_closed, -k) for k in (2, 1, 0)]
    win = W.window(dict.fromkeys(closed, True))
    months, interest = [], ZERO
    need_months = []
    for month in win.months:
        in_month = [li for li in hh.lines if str(li.booked)[:7] == month]
        got, blocks, _ = household(month, in_month)
        months.append(got)
        need_months.append(BU.need_spending(got, private_lines(in_month), {}))
        interest += sum((b.interest for b in blocks), ZERO)
        if want.months is not None:
            expect = next(m for m in want.months if m.month == month)
            compare(got, blocks, expect, (case.id, month))
    if want.window is not None:
        assert (win.months, win.enough) == (want.window.months, want.window.enough)
    rate = F.savings_rate(months)
    if want.savings_rate is not None:
        assert (
            phase9.HwSavingsRate.model_validate(rate.model_dump(exclude={"months"}))
            == want.savings_rate
        )
    kinds = {a.key: a for a in hh.accounts}
    balances = [
        ReserveBalance(
            account_id=uid(b.account),
            label=b.account,
            kind=kinds[b.account].kind,
            rental=kinds[b.account].purpose == "rental",
            balance=b.balance,
            as_of=b.as_of,
            owners={OWNERS[o]: exact(s) for o, s in kinds[b.account].owners.items()},
        )
        for b in hh.balances
    ]
    levers = HouseholdLevers(reserve_target_months=hh.levers.reserve_target_months)
    reserve = F.reserve(balances, months, need_months, levers, today=hh.today)
    if want.reserve is not None:
        r = want.reserve
        names = {uid(b.account): b.account for b in hh.balances}
        assert [names[a.account_id] for a in reserve.accounts] == r.counted
        assert (reserve.amount, reserve.need, reserve.months) == (r.amount, r.need, r.months)
        assert reserve.need_codes == r.need_codes
        assert (reserve.target, reserve.gap, reserve.state) == (r.target, r.gap, r.state)
        assert reserve.todos == []
    run = max(hh.runs, key=lambda r: (r.month_end, r.created))
    nw = run_net_worth(run, hh.properties)
    debt = F.debt(
        nw,
        months,
        interest=interest,
        estimate_sources={uid(k): EstimateSource.SCENARIO for k in hh.properties},
    )
    if want.net_worth is not None:
        assert (debt.gross_assets, debt.liabilities, nw.total) == (
            want.net_worth.gross,
            want.net_worth.liabilities,
            want.net_worth.total,
        )
    if want.debt is not None:
        d = want.debt
        assert {p.property_id: p.ltv for p in debt.properties} == {
            uid(k): v for k, v in d.ltv.items()
        }
        assert (debt.debt_ratio, debt.debt_service_year, debt.income_year) == (
            d.debt_ratio,
            d.debt_service_year,
            d.income_year,
        )
        assert (debt.debt_service_ratio, debt.debt_to_income) == (
            d.debt_service_ratio,
            d.debt_to_income,
        )
        assert F.split(nw) == d.split
    runs = [
        RunTotals(
            net_worth_run_id=uid(r.id), month_end=r.month_end, created_at=r.created, total=r.total
        )
        for r in hh.runs
    ]
    series = F.series(runs, months)
    if want.series is not None:
        assert [(p.month_end, p.total, p.change, p.saved, p.other) for p in series] == [
            (p.month_end, p.total, p.change, p.saved, p.other) for p in want.series
        ]
    health = Health(
        as_of=hh.today,
        window=win,
        newest=months[-1],
        savings_rate=rate,
        reserve=reserve,
        debt=debt,
        split=F.split(nw),
        series=series,
    )
    if want.lights is not None:
        marks = B.lights(health, hh.levers.bands)
        for figure, expect in want.lights.items():
            assert (marks[figure].colour, marks[figure].sentences) == (
                expect.colour,
                expect.sentences,
            ), figure
        assert [t.code for t in B.bands_todos(hh.levers.bands)] == (want.todos or [])
        texts = {f: m.texts for f, m in B.with_texts(health, marks).items()}
        assert texts == WORKED_TEXTS[case.id], case.id
    if want.surplus is not None:
        worked_plan(hh, want, months, reserve, run, kinds)


def worked_plan(hh, want, months, reserve, run, kinds):
    """Step 2 on §15.2's household: surplus → savings plans → paths → net worth in 5 years,
    through rules/plan/ only (the service's assembly is tests/db/test_household_plan.py's)."""
    surplus = U.surplus(months, hh.levers.buffer_percent)
    for key in SurplusKey:
        assert surplus.amount(key) == getattr(want.surplus, key.value), key
    legs = defaultdict(list)
    for line in hh.lines:
        if line.links is not None:
            legs[line.links].append(line)
    lines = []
    for pair in legs.values():
        out = next(leg for leg in pair if leg.amount < 0)
        into = next(leg for leg in pair if leg.amount > 0)
        kind = kinds[into.account].kind
        lines.append(S.PlanLine(out.booked, out.amount, uid(into.account), kind))
    plans = S.detect(lines, [m.month for m in months[-3:]])
    names = {str(uid(a)): a for a in kinds}
    assert [(names[p.key], p.asset_class, p.monthly) for p in plans] == [
        (p.key, p.asset_class, p.monthly) for p in want.savings_plans
    ]
    investable = surplus.amount(SurplusKey.INVESTABLE)
    assert S.already_invested(plans) == want.already_invested
    assert investable - S.already_invested(plans) == want.investable_left
    basis = L.MonthBasis(
        newest_closed=hh.newest_closed,
        mean_income=surplus.amount(SurplusKey.MEAN_INCOME),
        mean_regular_spending=surplus.amount(SurplusKey.MEAN_REGULAR_SPENDING),
        mean_rental_cash=surplus.amount(SurplusKey.MEAN_RENTAL_CASH),
        buffer_percent=hh.levers.buffer_percent,
    )
    flats = {
        k: N.FlatScenario(
            sale_year=prop.default_scenario.sale_year,
            years={
                y: L.FlatYear(f.net_cash, f.tax_effect, f.value, f.loan_balance)
                for y, f in prop.default_scenario.years.items()
            },
        )
        for k, prop in hh.properties.items()
    }
    flat_years = L.flat_by_year({k: f.years for k, f in flats.items()})
    plan_months = L.months(basis, hh.levers.horizon_months, flat_years)
    paths = P.paths(reserve.amount, reserve.target, plans, plan_months, hh.newest_closed)
    for got, expect in zip(paths.rows, want.paths, strict=True):
        named = expect.model_fields_set
        key = f"pause:{names[got.key[6:]]}" if got.key.startswith("pause:") else got.key
        assert {**got.model_dump(include=named), "key": key} == expect.model_dump(include=named)
    # mockup 12's sub-line „ab Januar 2028: 1.139 € im Monat“ and its note „−201 € im Monat
    # statt im Schnitt −353 €“: the month the flat's scenario takes over, each path from then
    change = P.flat_change(plans, plan_months, basis.mean_rental_cash)
    assert change is not None
    assert (change.month, change.before_is_mean) == ("2028-01", True)
    assert (round(change.flat), round(change.before)) == (-201, -353)
    later = {p.key: p.to_reserve for p in change.paths}
    assert [later[r.key] for r in paths.rows] == [
        Decimal("1139.09"),
        *[later[r.key] for r in paths.rows[1:-1]],
        Decimal("589.09"),
    ]
    assert P.flat_change(plans, plan_months[:1], basis.mean_rental_cash) is None
    c, liabilities = run.by_class, run.liabilities
    start = N.ProjectionStart(
        month_end=run.month_end,
        bank=c[NetWorthClass.BANK],
        depot=c[NetWorthClass.DEPOT],
        crypto=c[NetWorthClass.CRYPTO],
        property=c[NetWorthClass.PROPERTY],
        loans=liabilities["loans"],
        other_liabilities=liabilities["other"],
    )
    levers = HouseholdLevers(
        value_change=hh.levers.value_change, net_worth_years=hh.levers.net_worth_years
    )
    # Phase 10 D301: the money above the reserve target moves in the split the plans give.
    split = X.effective_split(None, plans, (), levers.value_change, frozenset()).shares
    got = N.project_net_worth(
        basis,
        start,
        run.month_end,
        reserve.amount,
        plans,
        flats,
        levers,
        target=reserve.target,
        split=split,
    ).projection
    assert [phase9.as_np(p) for p in got.points] == want.projection.points
    assert got.points[-1].change == want.projection.change
    assert got.todos == [] and want.todos == []
