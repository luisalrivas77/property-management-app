"""„Aus eigenem Depot ausgezahlt“ (phase 10 §7.48, D646): a bank credit naming a depot
provider's clearing IBAN that no account holds yet, booked as something else, while the depot's
statements end before it. The button books it as a transfer in from the chosen depot, teaches
the IBAN to every depot of that provider, records the portfolio when several hold it, and links
it once the depot's statement brings the cash-out. Invented IBANs, names and amounts only."""

import hashlib
import uuid
from datetime import date
from decimal import Decimal

import pytest
from db.db_support import TEST_IBAN_KEY
from db.test_services_net_worth import NOW, ON, _account, _import
from db.test_services_net_worth_transit import CURRENT_IBAN, _book, _line
from sqlalchemy import insert, select, update

from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import account_extra_iban
from hausbuch.db.tables import allocation as allocation_table
from hausbuch.db.tables import event as event_table
from hausbuch.db.tables import matching_rule as rule_table
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.schemas.allocation import (
    AllocationCategory,
    AllocationDraft,
    AllocationMethod,
    AllocationSet,
)
from hausbuch.schemas.api import ConfirmAllocationsBody, PaidOutFromDepotBody
from hausbuch.schemas.enums import AccountKind
from hausbuch.schemas.household import TransferLinkKind, TransferLinkRequest
from hausbuch.services import accounts, net_worth, review, transfers
from hausbuch.services.errors import ConflictError
from hausbuch.services.iban import protect_iban

pytestmark = pytest.mark.db

C = AllocationCategory
CREDITED_ON = date(2026, 10, 29)
TODAY = date(2026, 11, 1)


def _iban(account_number: int) -> str:
    """A valid German IBAN on the Bundesbank's test bank code (invented)."""
    bban = f"10000000{account_number:010d}"
    return f"DE{98 - int(f'{bban}131400') % 97:02d}{bban}"


CLEARING = _iban(9911)


def _depots(run, ws, specs):
    """Depots (label, provider), each with its own IBAN and a cash statement (200 € on 1 Oct)
    reaching 20 Oct."""
    ids = []
    for number, (label, provider) in enumerate(specs, start=801):
        depot = _account(run, ws, label, AccountKind.DEPOT, iban=_iban(number))
        run(
            ws,
            lambda ctx, d=depot, p=provider: ctx.conn.execute(
                update(account_table).where(account_table.c.id == d).values(provider=p)
            ),
        )
        ids.append(depot)

    def statements(ctx):
        for depot in ids:
            cash = _import(ctx, depot, date(2026, 7, 1), date(2026, 10, 20))
            _line(ctx, depot, cash, date(2026, 10, 1), "200.00")

    run(ws, statements, now=NOW)
    return ids


def _answer(run, ws, tx, amount, category, *, learn=False):
    body = ConfirmAllocationsBody(
        allocation_set=AllocationSet(
            transaction_id=tx,
            allocations=[AllocationDraft(amount=Decimal(amount), category=category)],
            method=AllocationMethod.USER,
            confidence=Decimal(1),
        ),
        learn_rule=learn,
    )
    return run(ws, review.allocate_transaction, tx, body, iban_key=TEST_IBAN_KEY, now=NOW)


def _household(run, ws, specs):
    """A current account of 1,000 € (30 Jun) reconciled to 31 Oct, an earlier 80 € from the
    clearing IBAN answered as an investment with a learned rule, and the payout of 150 € on
    29 Oct confirmed as securities; the depots' statements end on 20 Oct."""
    current = _account(
        run, ws, "Girokonto", AccountKind.BANK_CURRENT, iban=CURRENT_IBAN, opening="1000.00"
    )
    depots = _depots(run, ws, specs)

    def stored(ctx):
        statement = _import(ctx, current, date(2026, 7, 1), ON)
        earlier = _line(ctx, current, statement, date(2026, 9, 15), "80.00", iban=CLEARING)
        credit = _line(ctx, current, statement, CREDITED_ON, "150.00", iban=CLEARING)
        return earlier, credit

    earlier, credit = run(ws, stored, now=NOW)
    _answer(run, ws, earlier, "80.00", C.HH_INVESTMENT, learn=True)
    _book(run, ws, credit, "150.00", C.HH_INVESTMENT_SECURITIES)
    return current, depots, credit


def _offer(read, ws, tx):
    view = read(ws, review.transaction_allocations, tx, iban_key=TEST_IBAN_KEY, today=TODAY)
    return view.depot_payout_offer


def _paid(figure):
    return [line for line in figure.lines if line.paid_out]


def _extras(read, ws):
    x = account_extra_iban.c
    return read(
        ws,
        lambda c: sorted(
            c.execute(select(x.account_id).where(x.removed_at.is_(None))).scalars().all()
        ),
    )


def _rows(read, ws, tx):
    a = allocation_table.c
    return read(
        ws,
        lambda c: (
            c.execute(
                select(a.category, a.status, a.method)
                .where(a.transaction_id == tx)
                .order_by(a.recorded_at, a.id)
            )
            .tuples()
            .all()
        ),
    )


def _chosen(read, ws):
    e = event_table.c
    return read(
        ws,
        lambda c: (
            c.execute(
                select(e.entity_id, e.payload).where(e.type == "transaction.portfolio_chosen")
            )
            .tuples()
            .all()
        ),
    )


def test_a_payout_from_one_of_three_portfolios_is_booked_taught_and_linked(
    run, read, fresh_workspaces
):
    ws, _ = fresh_workspaces
    _current, depots, credit = _household(
        run, ws, [("Rente", " anbieter a "), ("Kinder", "Anbieter A"), ("Reise", "Anbieter A")]
    )
    kinder = depots[1]
    offer = _offer(read, ws, credit)
    assert offer is not None
    [group] = offer.providers
    assert group.provider == "Anbieter A"  # as the first depot by label („Kinder“) has it
    assert [d.label for d in group.depots] == ["Kinder", "Reise", "Rente"]
    before = read(ws, net_worth.net_worth, ON)
    assert _paid(before) == []
    assert before.total == Decimal("1830.00")  # 1,230 € + 3 × 200 €: the 150 € counted twice
    rules = lambda: read(ws, lambda c: c.execute(select(rule_table.c.enabled)).scalars().all())  # noqa: E731
    assert rules() == [True]

    view = run(
        ws,
        accounts.paid_out_from_depot,
        credit,
        PaidOutFromDepotBody(account_id=kinder),
        iban_key=TEST_IBAN_KEY,
        now=NOW,
    )

    assert [(a.category, a.status.value, a.method.value) for a in view.allocations] == [
        (C.INTERNAL_TRANSFER_IN, "confirmed", "user")
    ]
    assert view.depot_payout_offer is None
    assert sorted(_rows(read, ws, credit)) == [
        ("hh_investment_securities", "superseded", "user"),
        ("internal_transfer_in", "confirmed", "user"),
    ]
    assert _extras(read, ws) == sorted(depots)  # the IBAN on all three portfolios
    assert rules() == [False]  # the learned rule on the clearing IBAN is off
    assert [(tx, p["account_id"]) for tx, p in _chosen(read, ws)] == [(credit, str(kinder))]
    assert read(ws, accounts.portfolio_items) == []  # no „Aus welchem Portfolio?“
    seen = read(ws, net_worth.net_worth, ON)
    [paid] = _paid(seen)
    assert (paid.account_id, paid.value_eur) == (kinder, Decimal("-150.00"))
    assert seen.total == Decimal("1680.00")
    assert _offer(read, ws, credit) is None  # the IBAN is an own one now

    def statement_follows(ctx):
        cash = _import(ctx, kinder, date(2026, 10, 21), ON)
        return _line(ctx, kinder, cash, CREDITED_ON, "-150.00", iban=CURRENT_IBAN)

    cash_out = run(ws, statement_follows, now=NOW)
    _book(run, ws, cash_out, "-150.00", C.INTERNAL_TRANSFER_OUT)
    links = {
        (k.out_transaction_id, k.in_transaction_id) for k in read(ws, transfers._current_links)
    }
    assert links == {(cash_out, credit)}
    seen = read(ws, net_worth.net_worth, ON)
    assert _paid(seen) == []
    assert seen.total == Decimal("1680.00")


def test_a_providers_only_depot_needs_no_portfolio_answer(run, read, fresh_workspaces):
    ws, _ = fresh_workspaces
    _current, depots, credit = _household(
        run, ws, [("Einziges", "Anbieter B"), ("Fremdes", "Anbieter C"), ("Ohne", None)]
    )
    only = depots[0]
    offer = _offer(read, ws, credit)
    assert [(g.provider, [d.label for d in g.depots]) for g in offer.providers] == [
        ("Anbieter B", ["Einziges"]),
        ("Anbieter C", ["Fremdes"]),
        (None, ["Ohne"]),
    ]
    run(
        ws,
        accounts.paid_out_from_depot,
        credit,
        PaidOutFromDepotBody(account_id=only),
        iban_key=TEST_IBAN_KEY,
        now=NOW,
    )
    assert _extras(read, ws) == [only]
    assert _chosen(read, ws) == []
    [paid] = _paid(read(ws, net_worth.net_worth, ON))
    assert (paid.account_id, paid.value_eur) == (only, Decimal("-150.00"))

    # Taking it back (§7.48 3): the line re-booked to another category in the same panel
    view = _answer(run, ws, credit, "150.00", C.HH_INVESTMENT_SECURITIES)
    assert [a.category for a in view.allocations] == [C.HH_INVESTMENT_SECURITIES]
    assert _paid(read(ws, net_worth.net_worth, ON)) == []


def test_lines_that_are_no_such_payout_get_no_button(run, read, fresh_workspaces):
    ws, _ = fresh_workspaces
    current, depots, credit = _household(run, ws, [("Rente", "Anbieter A")])
    [depot] = depots
    elsewhere = _iban(9922)

    def stored(ctx):
        statement = _import(ctx, current, date(2026, 7, 1), ON)
        debit = _line(ctx, current, statement, date(2026, 10, 5), "-60.00", iban=elsewhere)
        own = _line(ctx, current, statement, date(2026, 10, 6), "70.00", iban=_iban(801))
        cash = _import(ctx, depot, date(2026, 10, 21), ON)
        cash_out = _line(ctx, depot, cash, date(2026, 10, 26), "-90.00")
        linked = _line(ctx, current, statement, date(2026, 10, 26), "90.00", iban=elsewhere)
        return debit, own, cash_out, linked

    debit, own, cash_out, linked = run(ws, stored, now=NOW)
    _book(run, ws, cash_out, "-90.00", C.INTERNAL_TRANSFER_OUT)
    _book(run, ws, linked, "90.00", C.INTERNAL_TRANSFER_IN)
    run(
        ws,
        transfers.link_by_hand,
        TransferLinkRequest(
            kind=TransferLinkKind.DEPOT_CASH,
            out_transaction_id=cash_out,
            in_transaction_id=linked,
        ),
        iban_key=TEST_IBAN_KEY,
        now=NOW,
    )
    assert _offer(read, ws, credit) is not None
    for tx in (debit, own, linked):
        assert _offer(read, ws, tx) is None
        with pytest.raises(ConflictError):
            run(
                ws,
                accounts.paid_out_from_depot,
                tx,
                PaidOutFromDepotBody(account_id=depot),
                iban_key=TEST_IBAN_KEY,
                now=NOW,
            )
    with pytest.raises(ConflictError):  # the account is no depot
        run(
            ws,
            accounts.paid_out_from_depot,
            credit,
            PaidOutFromDepotBody(account_id=current),
            iban_key=TEST_IBAN_KEY,
            now=NOW,
        )
    assert _extras(read, ws) == []


def test_no_depot_no_button(run, read, fresh_workspaces):
    ws, _ = fresh_workspaces
    _current, _depots_none, credit = _household(run, ws, [])
    assert _offer(read, ws, credit) is None


def test_a_credit_booked_as_a_transfer_already_learns_and_answers(run, read, fresh_workspaces):
    """A line a person booked as a transfer in already: the booking stays (the same answer),
    the IBAN and the portfolio are still recorded, and the payout comes off the chosen one."""
    ws, _ = fresh_workspaces
    _current, depots, credit = _household(
        run, ws, [("Rente", "Anbieter A"), ("Kinder", "Anbieter A"), ("Reise", "Anbieter A")]
    )
    _answer(run, ws, credit, "150.00", C.INTERNAL_TRANSFER_IN)
    assert _offer(read, ws, credit) is not None
    reise = depots[2]
    view = run(
        ws,
        accounts.paid_out_from_depot,
        credit,
        PaidOutFromDepotBody(account_id=reise),
        iban_key=TEST_IBAN_KEY,
        now=NOW,
    )
    assert [a.category for a in view.allocations] == [C.INTERNAL_TRANSFER_IN]
    assert _extras(read, ws) == sorted(depots)
    assert [(tx, p["account_id"]) for tx, p in _chosen(read, ws)] == [(credit, str(reise))]
    [paid] = _paid(read(ws, net_worth.net_worth, ON))
    assert (paid.account_id, paid.value_eur) == (reise, Decimal("-150.00"))


def test_an_equal_cash_out_on_another_portfolio_is_not_linked(run, read, fresh_workspaces):
    """The IBAN and the answer are written before the booking, so the booking's own matching
    and the answer's search look at the chosen portfolio only: an equal cash-out on another
    portfolio of the provider, a day before, stays unlinked."""
    ws, _ = fresh_workspaces
    _current, depots, credit = _household(
        run, ws, [("Rente", "Anbieter A"), ("Kinder", "Anbieter A"), ("Reise", "Anbieter A")]
    )
    rente, kinder, _reise = depots

    def other_cash_out(ctx):
        cash = _import(ctx, rente, date(2026, 10, 21), ON)
        return _line(ctx, rente, cash, date(2026, 10, 28), "-150.00")

    elsewhere = run(ws, other_cash_out, now=NOW)
    _book(run, ws, elsewhere, "-150.00", C.INTERNAL_TRANSFER_OUT)
    assert read(ws, transfers._current_links) == []
    run(
        ws,
        accounts.paid_out_from_depot,
        credit,
        PaidOutFromDepotBody(account_id=kinder),
        iban_key=TEST_IBAN_KEY,
        now=NOW,
    )
    assert read(ws, transfers._current_links) == []
    [paid] = _paid(read(ws, net_worth.net_worth, ON))
    assert paid.account_id == kinder


def test_an_iban_two_payees_use_gets_no_button(run, read, fresh_workspaces):
    """Review of §7.48: the lines already show the IBAN with two payees (D160), so teaching it
    would let the matcher book the other payee's lines as own transfers: no button, 409."""
    ws, _ = fresh_workspaces
    current, depots, credit = _household(run, ws, [("Rente", "Anbieter A")])
    [depot] = depots
    shared = _iban(7733)

    def stored(ctx):
        statement = _import(ctx, current, date(2026, 7, 1), ON)
        protected = protect_iban(shared, TEST_IBAN_KEY)
        ids = []
        for day, amount, name in (
            (2, "40.00", "Erika Beispiel"),
            (3, "55.00", "Muster Handel GmbH"),
        ):
            ids.append(
                ctx.conn.execute(
                    insert(transaction_table)
                    .values(
                        workspace_id=ctx.workspace_id,
                        account_id=current,
                        import_id=statement,
                        line_hash=hashlib.sha256(uuid.uuid4().bytes).digest(),
                        booking_date=date(2026, 10, day),
                        value_date=date(2026, 10, day),
                        amount=Decimal(amount),
                        counterparty_name=name,
                        counterparty_iban_masked=protected.masked,
                        counterparty_iban_hmac=protected.hmac,
                        purpose="Gutschrift",
                        created_at=ctx.now,
                    )
                    .returning(transaction_table.c.id)
                ).scalar_one()
            )
        return ids[0]

    first = run(ws, stored, now=NOW)
    assert _offer(read, ws, credit) is not None  # the clearing IBAN itself is not shared
    assert _offer(read, ws, first) is None
    with pytest.raises(ConflictError):
        run(
            ws,
            accounts.paid_out_from_depot,
            first,
            PaidOutFromDepotBody(account_id=depot),
            iban_key=TEST_IBAN_KEY,
            now=NOW,
        )
    assert _extras(read, ws) == []
