"""A payout from a depot whose statements lag (phase 10 §7.47 11, D644; amends phase 6 D292 (3)).

The current account holds a credit from the depot (its IBAN, or an extra clearing IBAN of
§7.47 2) while the depot's cash statement ends before the credit's day: the depot's own lines
still count the money, so the net worth takes it off the depot as „Von „<Depot>“ ausgezahlt,
Auszug folgt“, at most down to the depot's value, until a depot statement covers the day.
Invented IBANs and amounts only."""

from datetime import date
from decimal import Decimal

import pytest
from db.db_support import TEST_IBAN_KEY
from db.test_services_net_worth import NOW, ON, _account, _import, _snapshot_rows
from db.test_services_net_worth_transit import CURRENT_IBAN, DEPOT_IBAN, _book, _line
from sqlalchemy import insert, select

from hausbuch.db.tables import account_extra_iban
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.enums import AccountKind
from hausbuch.schemas.net_worth import NetWorthLineKind, SnapshotOutcome
from hausbuch.services import net_worth
from hausbuch.services.iban import protect_iban

pytestmark = pytest.mark.db

C = AllocationCategory
CLEARING_IBAN = "DE89370400440532013000"
CREDITED_ON = date(2026, 10, 29)


def _world(run, ws, amount: str, *, depot_through=date(2026, 10, 20), iban=DEPOT_IBAN):
    """A current account of 1,000 € (30 Jun) reconciled to 31 Oct, credited `amount` from the
    depot on 29 Oct; the depot's cash statement (200 € credited on 1 Oct) reaches
    `depot_through`. The depot also holds CLEARING_IBAN as an extra IBAN (§7.47 2)."""
    current = _account(
        run, ws, "Girokonto", AccountKind.BANK_CURRENT, iban=CURRENT_IBAN, opening="1000.00"
    )
    depot = _account(run, ws, "Depot", AccountKind.DEPOT, iban=DEPOT_IBAN)

    def stored(ctx):
        clearing = protect_iban(CLEARING_IBAN, TEST_IBAN_KEY)
        ctx.conn.execute(
            insert(account_extra_iban).values(
                workspace_id=ctx.workspace_id,
                account_id=depot,
                iban_masked=clearing.masked,
                iban_hmac=clearing.hmac,
                created_at=ctx.now,
            )
        )
        statement = _import(ctx, current, date(2026, 7, 1), ON)
        credit = _line(ctx, current, statement, CREDITED_ON, amount, iban=iban)
        cash = _import(ctx, depot, date(2026, 7, 1), depot_through)
        _line(ctx, depot, cash, date(2026, 10, 1), "200.00")
        if depot_through >= CREDITED_ON:  # the statement holds the payout's debit
            _line(ctx, depot, cash, CREDITED_ON, f"-{amount}")
        return credit

    credit = run(ws, stored, now=NOW)
    _book(run, ws, credit, amount, C.INTERNAL_TRANSFER_IN)
    return current, depot


def _paid(figure):
    return [line for line in figure.lines if line.paid_out]


@pytest.mark.parametrize("iban", [DEPOT_IBAN, CLEARING_IBAN], ids=["own_iban", "clearing_iban"])
def test_a_payout_after_the_depots_last_statement_is_taken_off_the_depot(
    run, read, fresh_workspaces, iban
):
    ws, _ = fresh_workspaces
    current, depot = _world(run, ws, "150.00", iban=iban)

    seen = read(ws, net_worth.net_worth, ON)
    balances = {
        line.account_id: line.value_eur
        for line in seen.lines
        if line.kind is NetWorthLineKind.ACCOUNT and not line.paid_out
    }
    assert balances == {current: Decimal("1150.00"), depot: Decimal("200.00")}
    [paid] = _paid(seen)
    assert (paid.account_id, paid.value_eur, paid.as_of) == (depot, Decimal("-150.00"), None)
    assert paid.label == "Von „Depot“ ausgezahlt, Auszug folgt"
    assert "29.10.2026" in paid.note and "Girokonto" in paid.note
    assert not paid.in_transit
    assert seen.total == Decimal("1200.00")  # the 150 € counted once
    # the month-end's stored row folds it into the depot's balance
    merged = net_worth.merge_transit(seen.lines)
    assert [line.value_eur for line in merged if line.account_id == depot] == [Decimal("50.00")]
    first = run(ws, net_worth.capture_month_end, ON, now=NOW)
    assert first.outcome is SnapshotOutcome.WRITTEN
    rows = {r.account_id: r.value_eur for r in _snapshot_rows(read, ws)}
    assert rows == {current: Decimal("1150.00"), depot: Decimal("50.00")}

    # Before the credit's day nothing is taken off.
    assert _paid(read(ws, net_worth.net_worth, date(2026, 10, 28))) == []


def test_a_payout_takes_the_depot_at_most_to_zero(run, read, fresh_workspaces):
    ws, _ = fresh_workspaces
    _current, depot = _world(run, ws, "300.00")
    seen = read(ws, net_worth.net_worth, ON)
    [paid] = _paid(seen)
    assert (paid.account_id, paid.value_eur) == (depot, Decimal("-200.00"))
    assert "nur bis zum Wert des Depots" in paid.note
    assert seen.total == Decimal("1300.00")  # 1,300 € on the current account, the depot 0


def test_a_depot_statement_covering_the_payout_takes_nothing_off(run, read, fresh_workspaces):
    ws, _ = fresh_workspaces
    _world(run, ws, "150.00", depot_through=ON)
    seen = read(ws, net_worth.net_worth, ON)
    assert _paid(seen) == []
    assert seen.total == Decimal("1200.00")  # the depot's own statement holds the debit


def test_a_cash_out_the_depots_statement_already_holds_is_not_taken_off_again(
    run, read, fresh_workspaces
):
    """D644 amended (11 Dec 2026): the depot's statement ends on 27 Oct and holds the 150 €
    cash-out that day; the current account's credit is booked on 29 Oct, after the depot's
    history ends. The depot's value already lacks the money, so no „ausgezahlt“ line takes it
    off a second time."""
    ws, _ = fresh_workspaces
    current = _account(
        run, ws, "Girokonto", AccountKind.BANK_CURRENT, iban=CURRENT_IBAN, opening="1000.00"
    )
    depot = _account(run, ws, "Depot", AccountKind.DEPOT, iban=DEPOT_IBAN)
    cashed_out = date(2026, 10, 27)

    def stored(ctx):
        statement = _import(ctx, current, date(2026, 7, 1), ON)
        credit = _line(ctx, current, statement, CREDITED_ON, "150.00", iban=DEPOT_IBAN)
        cash = _import(ctx, depot, date(2026, 7, 1), cashed_out)
        _line(ctx, depot, cash, date(2026, 10, 1), "200.00")
        _line(ctx, depot, cash, cashed_out, "-150.00")
        return credit

    credit = run(ws, stored, now=NOW)
    _book(run, ws, credit, "150.00", C.INTERNAL_TRANSFER_IN)
    seen = read(ws, net_worth.net_worth, ON)
    assert _paid(seen) == []
    balances = {
        line.account_id: line.value_eur
        for line in seen.lines
        if line.kind is NetWorthLineKind.ACCOUNT
    }
    assert balances == {current: Decimal("1150.00"), depot: Decimal("50.00")}
    assert seen.total == Decimal("1200.00")  # the 150 € taken off once


def test_a_depot_debit_linked_to_one_payout_does_not_cover_another(run, read, fresh_workspaces):
    """Review of D644 amended (11 Dec 2026): two payouts of 150 € (credited 28 and 29 Oct);
    the depot's statement ends on 27 Oct with one cash-out of 150 €, linked to the first. That
    debit is the first payout's, so the second still counts as „ausgezahlt“."""
    from db.db_support import TEST_IBAN_KEY

    from hausbuch.schemas.household import TransferLinkCreate, TransferLinkKind
    from hausbuch.services import transfers

    ws, _ = fresh_workspaces
    current = _account(
        run, ws, "Girokonto", AccountKind.BANK_CURRENT, iban=CURRENT_IBAN, opening="1000.00"
    )
    depot = _account(run, ws, "Depot", AccountKind.DEPOT, iban=DEPOT_IBAN)

    def stored(ctx):
        statement = _import(ctx, current, date(2026, 7, 1), ON)
        first = _line(ctx, current, statement, date(2026, 10, 28), "150.00", iban=DEPOT_IBAN)
        second = _line(ctx, current, statement, CREDITED_ON, "150.00", iban=DEPOT_IBAN)
        cash = _import(ctx, depot, date(2026, 7, 1), date(2026, 10, 27))
        _line(ctx, depot, cash, date(2026, 10, 1), "400.00")
        debit = _line(ctx, depot, cash, date(2026, 10, 27), "-150.00", iban=CURRENT_IBAN)
        return first, second, debit

    first, second, debit = run(ws, stored, now=NOW)
    _book(run, ws, first, "150.00", C.INTERNAL_TRANSFER_IN)
    _book(run, ws, debit, "-150.00", C.INTERNAL_TRANSFER_OUT)

    def links():
        return {
            (k.out_transaction_id, k.in_transaction_id) for k in read(ws, transfers._current_links)
        }

    if (debit, first) not in links():
        run(
            ws,
            transfers.link_by_hand,
            TransferLinkCreate(
                kind=TransferLinkKind.DEPOT_CASH, out_transaction_id=debit, in_transaction_id=first
            ),
            iban_key=TEST_IBAN_KEY,
            now=NOW,
        )
    _book(run, ws, second, "150.00", C.INTERNAL_TRANSFER_IN)
    assert links() == {(debit, first)}
    seen = read(ws, net_worth.net_worth, ON)
    [paid] = _paid(seen)
    assert (paid.account_id, paid.value_eur) == (depot, Decimal("-150.00"))
    assert "29.10.2026" in paid.note
    assert seen.total == Decimal("1400.00")  # 1,300 € on the bank, 100 € left in the depot


def _iban(account_number: int) -> str:
    """A valid German IBAN on the Bundesbank's test bank code (invented)."""
    bban = f"10000000{account_number:010d}"
    return f"DE{98 - int(f'{bban}131400') % 97:02d}{bban}"


def test_a_payout_from_one_of_several_portfolios_waits_for_the_answer(run, read, fresh_workspaces):
    """§7.47 12 (D645): three portfolios share one clearing IBAN. A payout naming it is taken
    off no portfolio until „Aus welchem Portfolio?“ is answered (one card, three buttons, no
    transfer card); then off the chosen one only; the chosen portfolio's statement with the
    cash-out links it and the line is gone."""
    from hausbuch.schemas.api import InboxItemKind, PortfolioChosenBody
    from hausbuch.services import accounts, transfers

    ws, _ = fresh_workspaces
    current = _account(
        run, ws, "Girokonto", AccountKind.BANK_CURRENT, iban=CURRENT_IBAN, opening="1000.00"
    )
    depots = [
        _account(run, ws, label, AccountKind.DEPOT, iban=_iban(number))
        for label, number in (("Rente", 601), ("Kinder", 602), ("Reise", 603))
    ]

    def stored(ctx):
        clearing = protect_iban(CLEARING_IBAN, TEST_IBAN_KEY)
        for depot in depots:
            ctx.conn.execute(
                insert(account_extra_iban).values(
                    workspace_id=ctx.workspace_id,
                    account_id=depot,
                    iban_masked=clearing.masked,
                    iban_hmac=clearing.hmac,
                    created_at=ctx.now,
                )
            )
            cash = _import(ctx, depot, date(2026, 7, 1), date(2026, 10, 20))
            _line(ctx, depot, cash, date(2026, 10, 1), "200.00")
        statement = _import(ctx, current, date(2026, 7, 1), ON)
        return _line(ctx, current, statement, CREDITED_ON, "150.00", iban=CLEARING_IBAN)

    credit = run(ws, stored, now=NOW)
    _book(run, ws, credit, "150.00", C.INTERNAL_TRANSFER_IN)

    seen = read(ws, net_worth.net_worth, ON)
    assert _paid(seen) == []
    assert seen.total == Decimal("1750.00")  # 1,150 € + 3 × 200 €: unanswered, counted twice
    [card] = read(ws, accounts.portfolio_items)
    assert (card.kind, card.transaction_id) == (InboxItemKind.PAYOUT_PORTFOLIO, credit)
    assert card.question == "Aus welchem Portfolio?"
    assert [c.label for c in card.portfolios] == ["Kinder", "Reise", "Rente"]
    later = date(2026, 12, 1)  # past the window: it would be transfer.unmatched_leg
    assert credit not in {o.leg.id for o in read(ws, transfers.open_transfers, later)}

    kinder = depots[1]
    chosen = run(
        ws, accounts.choose_portfolio, credit, PortfolioChosenBody(account_id=kinder), now=NOW
    )
    assert chosen.linked is False
    assert read(ws, accounts.portfolio_items) == []
    seen = read(ws, net_worth.net_worth, ON)
    [paid] = _paid(seen)
    assert (paid.account_id, paid.value_eur) == (kinder, Decimal("-150.00"))
    assert seen.total == Decimal("1600.00")

    # Review of 11 Dec 2026: „Vergessen“ on the chosen depot (two holders left): the answer
    # names no holder any more, so the question is back and no depot is charged
    x = account_extra_iban.c
    extra = read(
        ws,
        lambda c: c.execute(
            select(x.id).where(x.account_id == kinder, x.removed_at.is_(None))
        ).scalar_one(),
    )
    run(ws, accounts.forget_extra_iban, kinder, extra, now=NOW)
    [card] = read(ws, accounts.portfolio_items)
    assert card.transaction_id == credit
    assert [c.label for c in card.portfolios] == ["Reise", "Rente"]
    assert credit not in {o.leg.id for o in read(ws, transfers.open_transfers, later)}
    seen = read(ws, net_worth.net_worth, ON)
    assert _paid(seen) == []
    rente = depots[0]
    run(ws, accounts.choose_portfolio, credit, PortfolioChosenBody(account_id=rente), now=NOW)
    assert read(ws, accounts.portfolio_items) == []
    [paid] = _paid(read(ws, net_worth.net_worth, ON))
    assert (paid.account_id, paid.value_eur) == (rente, Decimal("-150.00"))

    def statement_follows(ctx):
        cash = _import(ctx, rente, date(2026, 10, 21), ON)
        return _line(ctx, rente, cash, CREDITED_ON, "-150.00", iban=CURRENT_IBAN)

    cash_out = run(ws, statement_follows, now=NOW)
    _book(run, ws, cash_out, "-150.00", C.INTERNAL_TRANSFER_OUT)
    links = {
        (k.out_transaction_id, k.in_transaction_id) for k in read(ws, transfers._current_links)
    }
    assert links == {(cash_out, credit)}
    seen = read(ws, net_worth.net_worth, ON)
    assert _paid(seen) == []
    assert seen.total == Decimal("1600.00")


def test_the_portfolio_answer_is_refused_for_a_depot_without_the_iban(run, read, fresh_workspaces):
    from hausbuch.schemas.api import PortfolioChosenBody
    from hausbuch.services import accounts
    from hausbuch.services.errors import ConflictError

    ws, _ = fresh_workspaces
    current, depot = _world(run, ws, "150.00", iban=CLEARING_IBAN)
    credit = read(
        ws,
        lambda c: c.execute(
            select(transaction_table.c.id).where(transaction_table.c.account_id == current)
        ).scalar_one(),
    )
    with pytest.raises(ConflictError):  # the IBAN is one depot's, nothing to choose
        run(ws, accounts.choose_portfolio, credit, PortfolioChosenBody(account_id=depot), now=NOW)


def test_a_pending_payout_matches_across_anlagen_views_and_disappears_with_the_statement(
    run, read, fresh_workspaces
):
    """Amends D644: a pending depot payout appears in depot_cash, etf_today (reducing total_eur
    but excluded from cash_total_eur), assets_overview (matching net_worth depot total),
    depot_cash_basis (payouts) and assets_performance (value_eur reduced, taken_out_eur and
    PAID_OUT flow added, gain_eur unchanged), and drops cleanly once the statement covers it."""
    from datetime import UTC, datetime

    from db.test_services_net_worth import _asset, _price

    from hausbuch.db.tables import asset_movement as movement_table
    from hausbuch.schemas.portfolio import PortfolioFlowKind
    from hausbuch.services.portfolio_performance import assets_performance
    from hausbuch.services.prices.overview import assets_overview, etf_today

    ws, _ = fresh_workspaces
    current = _account(
        run, ws, "Girokonto", AccountKind.BANK_CURRENT, iban=CURRENT_IBAN, opening="1000.00"
    )
    depot = _account(run, ws, "Depot", AccountKind.DEPOT, iban=DEPOT_IBAN)

    def seed(ctx):
        fund = _asset(ctx, kind="etf", isin="IE000PAYOUT1", name="Welt-ETF", currency="EUR")
        ctx.conn.execute(
            insert(movement_table).values(
                workspace_id=ctx.workspace_id,
                account_id=depot,
                asset_id=fund,
                kind="acquisition",
                quantity=Decimal("10"),
                eur_amount=Decimal("1000.00"),
                occurred_at=datetime(2026, 6, 30, 9, 0, tzinfo=UTC),
                source="user",
                status="confirmed",
                created_at=ctx.now,
            )
        )
        _price(ctx, fund, date(2026, 6, 30), "100.00", "user")
        _price(ctx, fund, ON, "100.00", "user")
        statement = _import(ctx, current, date(2026, 7, 1), ON)
        credit = _line(ctx, current, statement, CREDITED_ON, "150.00", iban=DEPOT_IBAN)
        cash = _import(ctx, depot, date(2026, 7, 1), date(2026, 10, 20))
        deposit = _line(ctx, depot, cash, date(2026, 10, 1), "200.00")
        return credit, deposit

    credit, deposit = run(ws, seed, now=NOW)
    _book(run, ws, credit, "150.00", C.INTERNAL_TRANSFER_IN)
    _book(run, ws, deposit, "200.00", C.INTERNAL_TRANSFER_IN)

    nw = read(ws, net_worth.net_worth, ON, today=ON)
    nw_depot = sum(
        (line.value_eur for line in nw.lines if line.account_id == depot and line.value_eur),
        Decimal("0.00"),
    )
    assert nw_depot == Decimal("1050.00")

    cash_lines = read(ws, lambda c: net_worth.depot_cash(c, ON, today=ON))[depot]
    assert [line.value_eur for line in cash_lines] == [Decimal("200.00"), Decimal("-150.00")]
    assert [line.paid_out for line in cash_lines] == [False, True]

    etf = read(ws, etf_today, ON)
    [etf_depot] = etf.accounts
    assert etf_depot.value_eur == Decimal("1000.00")
    assert etf_depot.total_eur == Decimal("1050.00")
    assert [line.paid_out for line in etf_depot.cash] == [False, True]
    assert etf.cash_total_eur == Decimal("200.00")

    ov = read(ws, lambda c: assets_overview(c, ON, today=ON))
    [ov_depot] = ov.accounts
    assert ov_depot.total_eur == nw_depot == Decimal("1050.00")
    assert ov.by_kind == {"etf": Decimal("1000.00"), "cash": Decimal("50.00")}
    assert sum(ov.by_kind.values(), Decimal("0.00")) == ov.total_eur == Decimal("1050.00")

    basis = read(ws, lambda c: net_worth.depot_cash_basis(c, ON, today=ON))
    assert basis[depot].payouts == ((credit, CREDITED_ON, Decimal("150.00"), True),)

    perf = read(ws, assets_performance, ON)
    [portfolio] = perf.portfolios
    assert portfolio.figures.value_eur == Decimal("1050.00")
    assert portfolio.figures.paid_in_eur == Decimal("1200.00")
    assert portfolio.figures.taken_out_eur == Decimal("150.00")
    assert portfolio.figures.gain_eur == Decimal("0.00")
    [payout_flow] = [f for f in portfolio.flows if f.kind is PortfolioFlowKind.PAID_OUT]
    assert (payout_flow.on, payout_flow.amount_eur, payout_flow.transaction_id) == (
        CREDITED_ON,
        Decimal("-150.00"),
        credit,
    )
    assert not payout_flow.internal

    # Once the depot statement covers the payout debit, the pending line disappears cleanly.
    def statement_follows(ctx):
        cash = _import(ctx, depot, date(2026, 10, 21), ON)
        return _line(ctx, depot, cash, CREDITED_ON, "-150.00", iban=CURRENT_IBAN)

    debit = run(ws, statement_follows, now=NOW)
    _book(run, ws, debit, "-150.00", C.INTERNAL_TRANSFER_OUT)

    assert [
        line.paid_out for line in read(ws, lambda c: net_worth.depot_cash(c, ON, today=ON))[depot]
    ] == [False]
    assert read(ws, lambda c: net_worth.depot_cash_basis(c, ON, today=ON))[depot].payouts == ()
    etf_after = read(ws, etf_today, ON)
    assert etf_after.accounts[0].total_eur == Decimal("1050.00")
    assert etf_after.cash_total_eur == Decimal("50.00")
    ov_after = read(ws, lambda c: assets_overview(c, ON, today=ON))
    assert ov_after.accounts[0].total_eur == Decimal("1050.00")
    perf_after = read(ws, assets_performance, ON)
    [portfolio_after] = perf_after.portfolios
    assert [f for f in portfolio_after.flows if f.kind is PortfolioFlowKind.PAID_OUT] == []
    assert portfolio_after.figures.value_eur == Decimal("1050.00")
    assert portfolio_after.figures.taken_out_eur == Decimal("150.00")
    assert portfolio_after.figures.gain_eur == Decimal("0.00")


def test_a_payout_on_a_zero_cash_depot_keeps_overview_by_kind_and_basis_valid(
    run, read, fresh_workspaces
):
    """A depot with 1,000 € in funds, a 0.00 € reconciled cash statement, and a pending 150 €
    payout: assets_overview has negative by_kind['cash'] summing cleanly to total_eur (and
    validates against AssetsOverview JSON schema), depot_cash_basis records payouts, and
    assets_performance books PAID_OUT."""
    from datetime import UTC, datetime

    from db.test_services_net_worth import _asset, _price

    from hausbuch.db.tables import asset_movement as movement_table
    from hausbuch.schemas.portfolio import PortfolioFlowKind
    from hausbuch.schemas.prices import AssetsOverview
    from hausbuch.services.portfolio_performance import assets_performance
    from hausbuch.services.prices.overview import assets_overview

    ws, _ = fresh_workspaces
    current = _account(
        run, ws, "Girokonto", AccountKind.BANK_CURRENT, iban=CURRENT_IBAN, opening="1000.00"
    )
    depot = _account(run, ws, "Fonds-Depot", AccountKind.DEPOT, iban=DEPOT_IBAN)

    def seed(ctx):
        fund = _asset(ctx, kind="etf", isin="IE000PAYOUT2", name="Welt-ETF 2", currency="EUR")
        ctx.conn.execute(
            insert(movement_table).values(
                workspace_id=ctx.workspace_id,
                account_id=depot,
                asset_id=fund,
                kind="acquisition",
                quantity=Decimal("10"),
                eur_amount=Decimal("1000.00"),
                occurred_at=datetime(2026, 6, 30, 9, 0, tzinfo=UTC),
                source="user",
                status="confirmed",
                created_at=ctx.now,
            )
        )
        _price(ctx, fund, date(2026, 6, 30), "100.00", "user")
        _price(ctx, fund, ON, "100.00", "user")
        from sqlalchemy import update

        from hausbuch.db.tables import statement_import as import_table

        cash = _import(ctx, depot, date(2026, 7, 1), date(2026, 10, 20))
        ctx.conn.execute(
            update(import_table)
            .where(import_table.c.id == cash)
            .values(period_end=date(2026, 10, 20))
        )
        statement = _import(ctx, current, date(2026, 7, 1), ON)
        return _line(ctx, current, statement, CREDITED_ON, "150.00", iban=DEPOT_IBAN)

    credit = run(ws, seed, now=NOW)
    _book(run, ws, credit, "150.00", C.INTERNAL_TRANSFER_IN)

    nw = read(ws, net_worth.net_worth, ON, today=ON)
    nw_depot = sum(
        (line.value_eur for line in nw.lines if line.account_id == depot and line.value_eur),
        Decimal("0.00"),
    )
    ov = read(ws, lambda c: assets_overview(c, ON, today=ON))
    ov_roundtrip = AssetsOverview.model_validate_json(ov.model_dump_json())
    assert ov_roundtrip.by_kind == {"etf": Decimal("1000.00"), "cash": Decimal("-150.00")}
    assert (
        sum(ov_roundtrip.by_kind.values(), Decimal("0.00"))
        == ov_roundtrip.total_eur
        == nw_depot
        == Decimal("850.00")
    )

    basis = read(ws, lambda c: net_worth.depot_cash_basis(c, ON, today=ON))
    assert basis[depot].payouts == ((credit, CREDITED_ON, Decimal("150.00"), True),)

    perf = read(ws, assets_performance, ON)
    [portfolio] = perf.portfolios
    assert portfolio.figures.value_eur == Decimal("850.00")
    assert portfolio.figures.paid_in_eur == Decimal("1000.00")
    assert portfolio.figures.taken_out_eur == Decimal("150.00")
    assert portfolio.figures.gain_eur == Decimal("0.00")
    assert [f.kind for f in portfolio.flows if f.kind is PortfolioFlowKind.PAID_OUT] == [
        PortfolioFlowKind.PAID_OUT
    ]


@pytest.mark.parametrize(
    ("fund_cost", "fund_price_now", "expected"),
    [
        # Uncapped: taken=150 == credit=150 -> paired as internal in combined ETF totals.
        (
            "80.00",
            "100.00",
            {
                "full": True,
                "internal": True,
                "value": Decimal("1000.00"),
                "paid_in": Decimal("800.00"),
                "taken_out": Decimal("0.00"),
                "gain": Decimal("200.00"),
                "ratio": Decimal("0.250000"),
            },
        ),
        # Capped: taken=100 < credit=150 -> NOT paired, no phantom +50 gain.
        (
            "8.00",
            "10.00",
            {
                "full": False,
                "internal": False,
                "value": Decimal("150.00"),
                "paid_in": Decimal("230.00"),
                "taken_out": Decimal("100.00"),
                "gain": Decimal("20.00"),
                "ratio": Decimal("0.086957"),
            },
        ),
    ],
    ids=["uncapped_paired", "capped_unpaired"],
)
def test_a_payout_between_two_own_depots_pairs_only_when_uncapped(
    run, read, fresh_workspaces, fund_cost, fund_price_now, expected
):
    """Uncapped PAID_OUT from depot_A whose credit sits as a TRANSFER on depot_B pairs both legs
    as internal so combined ETF totals exclude the internal move; a capped payout stays unpaired
    so gain_eur never gains a phantom (credit - taken)."""
    from datetime import UTC, datetime

    from db.test_services_net_worth import _asset, _price
    from sqlalchemy import update

    from hausbuch.db.tables import asset_movement as movement_table
    from hausbuch.db.tables import statement_import as import_table
    from hausbuch.schemas.portfolio import PortfolioFlowKind
    from hausbuch.services.portfolio_performance import assets_performance

    ws, _ = fresh_workspaces
    depot_a = _account(run, ws, "Depot A", AccountKind.DEPOT, iban=DEPOT_IBAN)
    depot_b = _account(run, ws, "Depot B", AccountKind.DEPOT, iban=_iban(701))

    def seed(ctx):
        fund = _asset(ctx, kind="etf", isin="IE000PAYOUT3", name="Welt-ETF 3", currency="EUR")
        ctx.conn.execute(
            insert(movement_table).values(
                workspace_id=ctx.workspace_id,
                account_id=depot_a,
                asset_id=fund,
                kind="acquisition",
                quantity=Decimal("10"),
                eur_amount=Decimal(fund_cost) * 10,
                occurred_at=datetime(2026, 6, 30, 9, 0, tzinfo=UTC),
                source="user",
                status="confirmed",
                created_at=ctx.now,
            )
        )
        _price(ctx, fund, date(2026, 6, 30), fund_cost, "user")
        _price(ctx, fund, ON, fund_price_now, "user")
        cash_a = _import(ctx, depot_a, date(2026, 7, 1), date(2026, 10, 20))
        ctx.conn.execute(
            update(import_table)
            .where(import_table.c.id == cash_a)
            .values(period_end=date(2026, 10, 20))
        )
        cash_b = _import(ctx, depot_b, date(2026, 7, 1), ON)
        return _line(ctx, depot_b, cash_b, CREDITED_ON, "150.00", iban=DEPOT_IBAN)

    credit = run(ws, seed, now=NOW)
    _book(run, ws, credit, "150.00", C.INTERNAL_TRANSFER_IN)

    basis = read(ws, lambda c: net_worth.depot_cash_basis(c, ON, today=ON))
    assert basis[depot_a].payouts[0][3] is expected["full"]

    perf = read(ws, assets_performance, ON)
    by_id = {p.account_id: p for p in perf.portfolios}
    [payout_flow] = [f for f in by_id[depot_a].flows if f.kind is PortfolioFlowKind.PAID_OUT]
    [transfer_flow] = [f for f in by_id[depot_b].flows if f.kind is PortfolioFlowKind.TRANSFER]
    assert payout_flow.internal is expected["internal"]
    assert transfer_flow.internal is expected["internal"]
    if expected["internal"]:
        assert payout_flow.counterpart_account_id == depot_b
        assert transfer_flow.counterpart_account_id == depot_a
    else:
        assert payout_flow.counterpart_account_id is None
        assert transfer_flow.counterpart_account_id is None

    assert perf.etf.value_eur == expected["value"]
    assert perf.etf.paid_in_eur == expected["paid_in"]
    assert perf.etf.taken_out_eur == expected["taken_out"]
    assert perf.etf.gain_eur == expected["gain"]
    assert perf.etf.gain_ratio == expected["ratio"]
