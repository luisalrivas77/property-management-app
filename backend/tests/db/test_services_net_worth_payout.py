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
