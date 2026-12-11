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
from sqlalchemy import insert

from hausbuch.db.tables import account_extra_iban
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
