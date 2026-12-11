"""The IBAN a skipped line states, carried to its twin (phase 6 §19 (b″), D436–D439): a DKB CSV
imported after the DKB PDF of the same days hands its lines' IBANs to the PDF lines that cover
them; matching and the transfer matcher read it (D437); the waiting lines among them are
re-checked by the rules, a confirmed one never (D438); `hausbuch carry-ibans` re-derives the
carry for a CSV imported before it existed, once, and its dry run writes nothing (D439).
The pure pairing is tests/test_carried_iban.py's. Invented data only."""

import logging
from datetime import date
from decimal import Decimal

import pytest
from db.db_support import TEST_IBAN_KEY
from db.matching_support import World
from db.test_cli_evals_report import _owner_url
from db.test_dkb_pdf_import import CSV, PDF, T0, _account, _import
from db.test_services_private_matching import _deps
from db.test_services_transfer_named_leg import _depot
from sqlalchemy import func, select, text
from test_dkb_pdf import DKB, draw

from hausbuch import cli
from hausbuch.ai.fake import FakeModelClient
from hausbuch.db.tables import allocation as allocation_table
from hausbuch.db.tables import carried_counterparty as carry_table
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.db.tables import transfer_link as link_table
from hausbuch.jobs import enqueue
from hausbuch.jobs.matching import run_rematch_waiting
from hausbuch.schemas.allocation import (
    AllocationDraft,
    AllocationMethod,
    AllocationSet,
    MatchingRuleCreate,
    RuleMatcher,
    SplitMethod,
)
from hausbuch.schemas.bank import AccountCreate
from hausbuch.schemas.enums import AccountPurpose
from hausbuch.services import (
    allocations,
    carried_iban,
    iban_carry,
    matching,
    review,
    rules_learned,
    statements,
    transfers,
)
from hausbuch.services.accounts import create_account
from hausbuch.services.iban import protect_iban

INSURER = "DE45100000000000003001"  # the CSV constant's IBAN on its 20.03. -87,50 line
OTHER = "DE18100000000000003002"
STREAM = "DE88100000000000003003"
WALLET = "DE61100000000000003004"  # the own account the 24.03. transfer goes to


@pytest.fixture(autouse=True)
def _no_matching(monkeypatch):
    monkeypatch.setattr(statements, "_on_reconciled", lambda ctx, import_id: None)


def _csv(*rows: tuple[str, str, str, str]) -> bytes:
    """A DKB CSV export of the account (the test_dkb_pdf_import layout): (day DD.MM.YY, amount
    as printed, payee, IBAN or "")."""
    head = (
        '﻿"Girokonto";"DE91 1000 0000 0123 4567 89"\n""\n'
        '"Kontostand vom 11.04.2025:";"4.000,00 €"\n""\n'
        '"Buchungsdatum";"Wertstellung";"Status";"Zahlungspflichtige*r";"Zahlungsempfänger*in";'
        '"Verwendungszweck";"Umsatztyp";"IBAN";"Betrag (€)";"Gläubiger-ID";"Mandatsreferenz";'
        '"Kundenreferenz"\n'
    )
    body = "".join(
        f'"{day}";"{day}";"Gebucht";"Owner A";"{payee}";"Beispiel";"Ausgang";"{iban}";'
        f'"{amount}";"";"";""\n'
        for day, amount, payee, iban in rows
    )
    return (head + body).encode()


def _hmac(iban: str) -> bytes:
    return protect_iban(iban, TEST_IBAN_KEY).hmac


def _line(read, ws, account_id, day: date, amount: str):
    return read(
        ws,
        lambda c: c.execute(
            select(transaction_table).where(
                transaction_table.c.account_id == account_id,
                transaction_table.c.booking_date == day,
                transaction_table.c.amount == Decimal(amount),
            )
        ).one(),
    )


def _carries(read, ws):
    return read(
        ws, lambda c: c.execute(select(carry_table).order_by(carry_table.c.created_at)).all()
    )


def _queued(read, ws) -> list[str]:
    return read(
        ws,
        lambda c: list(
            c.execute(
                text(
                    "SELECT args->>'trigger' FROM procrastinate_jobs"
                    " WHERE task_name = 'rematch_waiting' AND status = 'todo'"
                    " ORDER BY args->>'trigger'"
                )
            ).scalars()
        ),
    )


def _count(read, ws) -> int:
    return read(
        ws, lambda c: c.execute(select(func.count()).select_from(transaction_table)).scalar_one()
    )


def _clear_jobs(read, ws) -> None:
    read(ws, lambda c: c.execute(text("DELETE FROM procrastinate_jobs")))


def test_the_csv_after_the_pdf_carries_its_iban_to_the_pdf_line(
    run, read, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    account = _account(run, ws)
    _import(run, blob_store, ws, account.id, PDF, "application/pdf")
    before = _line(read, ws, account.id, date(2025, 3, 20), "-87.50")
    assert before.counterparty_iban_hmac is None
    csv = _import(run, blob_store, ws, account.id, CSV, "text/csv", 1)
    assert (csv.lines_new, csv.lines_skipped) == (0, 2)

    (carry,) = _carries(read, ws)
    protected = protect_iban(INSURER, TEST_IBAN_KEY)
    assert carry.transaction_id == before.id and carry.source_import_id == csv.id
    assert (bytes(carry.iban_hmac), carry.iban_masked) == (protected.hmac, protected.masked)
    assert carry.counterparty_name is None  # the PDF line names its payee already
    # The line as its file stated it, fingerprint included (D437); matching reads the carry.
    after = _line(read, ws, account.id, date(2025, 3, 20), "-87.50")
    assert after.counterparty_iban_hmac is None and after.line_hash == before.line_hash
    line = read(ws, matching.load_line, before.id)
    assert line.tx.counterparty_iban_hmac == protected.hmac.hex()
    assert line.counterparty_iban_hmac == protected.hmac
    found = read(
        ws,
        lambda c: list(
            c.execute(
                select(transaction_table.c.id).where(carried_iban.has_iban(protected.hmac))
            ).scalars()
        ),
    )
    assert found == [before.id]
    (shown,) = [t for t in read(ws, statements.list_transactions, account.id) if t.id == before.id]
    assert shown.counterparty_iban_masked is None  # Q-O283: the page shows the file's own


def test_the_pdf_after_the_csv_keeps_the_csvs_own_iban(run, read, blob_store, fresh_workspaces):
    ws, _ = fresh_workspaces
    account = _account(run, ws)
    _import(run, blob_store, ws, account.id, CSV, "text/csv")
    pdf = _import(run, blob_store, ws, account.id, PDF, "application/pdf", 1)
    assert pdf.lines_skipped == 2
    assert _carries(read, ws) == []
    kept = _line(read, ws, account.id, date(2025, 3, 20), "-87.50")
    assert bytes(kept.counterparty_iban_hmac) == _hmac(INSURER)


def test_two_equal_bookings_carry_nothing_and_are_counted(
    run, read, blob_store, fresh_workspaces, caplog
):
    """The PDF holds two -250,00 debits on 11.04.: which CSV line is which is unknown, so
    neither IBAN is carried; the 31,20 credit of 20.03. pairs for certain."""
    ws, _ = fresh_workspaces
    account = _account(run, ws)
    _import(run, blob_store, ws, account.id, PDF, "application/pdf")
    data = _csv(
        ("11.04.25", "-250,00", "Muster Bausparkasse", OTHER),
        ("11.04.25", "-250,00", "Muster Sparplan", STREAM),
        ("20.03.25", "31,20", "Beispiel Handel GmbH", INSURER),
    )
    with caplog.at_level(logging.INFO, logger="hausbuch.services.statements"):
        csv = _import(run, blob_store, ws, account.id, data, "text/csv", 1)
    assert (csv.lines_new, csv.lines_skipped) == (0, 3)
    (carry,) = _carries(read, ws)
    assert carry.transaction_id == _line(read, ws, account.id, date(2025, 3, 20), "31.20").id
    (record,) = [r for r in caplog.records if r.getMessage() == "statement ibans carried"]
    assert record.fields["ibans_carried"] == 1 and record.fields["ibans_not_carried"] == 2


DEPOT_A = "DE24100000000000000081"  # two own depots, each paid by one savings-plan debit
DEPOT_B = "DE94100000000000000082"
TOKEN_A = "Ab12Cd34Ef56Gh78Ij90K"
TOKEN_B = "Zy98Xw76Vu54Ts32Rq10P"


def _twins_pdf() -> bytes:
    """The PDF fixture with its two -250,00 debits of 11.04. as two savings plans: each prints
    the account holders, its own „Aufstockung <token>“ and its creditor ID."""
    pages = DKB.case_pages("two_pages_and_the_rechnungsabschluss")
    tails = iter(
        [
            (f"Aufstockung {TOKEN_A}", "Gläubiger-ID: DE00ZZZ00000000011"),
            (f"Aufstockung {TOKEN_B}", "Gläubiger-ID: DE00ZZZ00000000012"),
        ]
    )
    out = []
    for raw in pages[1].splitlines():
        if raw.strip() == "Sparplan Beispieldepot AG":
            indent = raw[: len(raw) - len(raw.lstrip())]
            out += [indent + part for part in next(tails)]
        else:
            out.append(raw)
    pages[1] = "\n".join(out) + "\n"
    return draw(pages)


def _twins_csv() -> bytes:
    """The same account's CSV export of 11.04.: the twins in the other order, each with its
    depot's IBAN, its „Aufstockung <token>“ and DKB's reference columns."""
    head = (
        '\ufeff"Girokonto";"DE91 1000 0000 0123 4567 89"\n""\n'
        '"Kontostand vom 11.04.2025:";"4.000,00 €"\n""\n'
        '"Buchungsdatum";"Wertstellung";"Status";"Zahlungspflichtige*r";"Zahlungsempfänger*in";'
        '"Verwendungszweck";"Umsatztyp";"IBAN";"Betrag (€)";"Gläubiger-ID";"Mandatsreferenz";'
        '"Kundenreferenz"\n'
    )
    body = "".join(
        f'"11.04.25";"11.04.25";"Gebucht";"Owner A";"Beispiel Depot {name}";'
        f'"Aufstockung {token}";"Ausgang";"{iban}";"-250,00";"DE00ZZZ0000000001{n}";'
        f'"MREF-000{n}";""\n'
        for name, token, iban, n in (("B", TOKEN_B, DEPOT_B, 2), ("A", TOKEN_A, DEPOT_A, 1))
    )
    return (head + body).encode()


def _with_token(read, ws, account_id, token: str):
    return read(
        ws,
        lambda c: c.execute(
            select(transaction_table).where(
                transaction_table.c.account_id == account_id,
                transaction_table.c.purpose.contains(token),
            )
        ).one(),
    )


def test_savings_plan_twins_carry_each_its_own_depot_and_are_linked(
    run, read, app_engine, blob_store, fresh_workspaces, tmp_path
):
    """D436 amended (twins): the PDF holds two -250,00 debits of 11.04. into two own depots;
    the CSV of the same day names a different depot IBAN on each. The „Aufstockung <token>“
    both files print pairs them one-to-one, so each PDF line carries its own depot's IBAN,
    the private account's re-match is queued, and running it books both as transfers, each
    linked to its depot's cash line."""
    ws, _ = fresh_workspaces
    account = _account(run, ws)
    world = World(app_engine, ws, now=T0)
    depot_a, depot_b = _depot(world, DEPOT_A), _depot(world, DEPOT_B)
    cash_a = depot_a.line(date(2025, 4, 11), "250.00", purpose="Lastschrift Einzug")
    cash_b = depot_b.line(date(2025, 4, 11), "250.00", purpose="Lastschrift Einzug")
    _import(run, blob_store, ws, account.id, _twins_pdf(), "application/pdf")
    twin_a = _with_token(read, ws, account.id, TOKEN_A).id
    twin_b = _with_token(read, ws, account.id, TOKEN_B).id
    _clear_jobs(read, ws)

    csv = _import(run, blob_store, ws, account.id, _twins_csv(), "text/csv", 1)
    assert (csv.lines_new, csv.lines_skipped) == (0, 2)
    carried = {row.transaction_id: bytes(row.iban_hmac) for row in _carries(read, ws)}
    assert carried == {twin_a: _hmac(DEPOT_A), twin_b: _hmac(DEPOT_B)}
    trigger = enqueue.waiting_trigger(enqueue.TRIGGER_PRIVATE_LINES, account.id)
    assert _queued(read, ws) == [trigger]

    client = FakeModelClient()  # any model request fails the test
    run_rematch_waiting(
        _deps(app_engine, tmp_path, client), workspace_id=ws, trigger=trigger, attempt=0
    )
    assert client.requests == []
    for twin in (twin_a, twin_b):
        (row,) = _current(read, ws, twin)
        assert (row.category, row.status, row.method) == (
            "internal_transfer_out",
            "confirmed",
            "matcher_transfer",
        )
    links = read(
        ws,
        lambda c: c.execute(
            select(link_table.c.out_transaction_id, link_table.c.in_transaction_id)
        ).all(),
    )
    assert sorted(links) == sorted([(twin_a, cash_a), (twin_b, cash_b)])

    # A second CSV of the same day (another byte) carries nothing new.
    again = _twins_csv().replace(b"4.000,00", b"4.000,01")
    _import(run, blob_store, ws, account.id, again, "text/csv", 2)
    assert len(_carries(read, ws)) == 2


def test_a_later_csv_keeps_the_first_iban_and_dedupes_by_the_stated_fingerprint(
    run, read, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    account = _account(run, ws)
    pdf = _import(run, blob_store, ws, account.id, PDF, "application/pdf")
    _import(run, blob_store, ws, account.id, CSV, "text/csv", 1)
    assert _count(read, ws) == 8
    # A longer export of the same days, whose insurer line now names another IBAN, and one day
    # the PDF does not hold.
    data = _csv(
        ("20.03.25", "-87,50", "Muster Versicherung AG", OTHER),
        ("18.03.25", "-5,00", "Kiosk Beispiel", STREAM),
    )
    later = _import(run, blob_store, ws, account.id, data, "text/csv", 2)
    assert (later.lines_new, later.lines_skipped) == (1, 1)
    (carry,) = _carries(read, ws)
    assert bytes(carry.iban_hmac) == _hmac(INSURER)  # the first carried IBAN stays
    assert _count(read, ws) == 9
    again = _import(run, blob_store, ws, account.id, PDF, "application/pdf", 3)
    assert again.id == pdf.id  # the same PDF again stores nothing (D9)
    # The same statement in other bytes (another address line): every line's hash is the one
    # stored, computed over the line as stated, so nothing is booked twice (D437).
    pages = DKB.case_pages("two_pages_and_the_rechnungsabschluss")
    assert "Beispielstraße 1" in pages[0]
    redrawn = draw([pages[0].replace("Beispielstraße 1", "Beispielstraße 2"), *pages[1:]])
    assert redrawn != PDF
    other = _import(run, blob_store, ws, account.id, redrawn, "application/pdf", 4)
    assert other.id != pdf.id and (other.lines_new, other.lines_skipped) == (0, 8)
    assert _count(read, ws) == 9 and len(_carries(read, ws)) == 1


def test_the_transfer_matcher_reads_the_carried_own_account(
    run, read, blob_store, fresh_workspaces
):
    ws, _ = fresh_workspaces
    account = _account(run, ws)
    _import(run, blob_store, ws, account.id, PDF, "application/pdf")
    _import(
        run,
        blob_store,
        ws,
        account.id,
        _csv(("24.03.25", "-750,00", "Owner A", WALLET)),
        "text/csv",
        1,
    )
    line = _line(read, ws, account.id, date(2025, 3, 24), "-750.00")
    t = transaction_table.c
    (leg,) = read(ws, transfers._line_legs, t.id == line.id)
    assert leg.leg.counterparty_iban_hmac == _hmac(WALLET).hex()


@pytest.mark.parametrize(
    ("answered", "booked_by_rule"),
    [
        ("hh_streaming", True),
        # D49: a confirmed answer of another kind on the same IBAN keeps the rule from booking
        # (no history line of the rule's kind at that amount); the proposal stays.
        ("hh_gaming", False),
    ],
)
def test_the_rematch_rechecks_the_waiting_line_and_never_the_confirmed_one(
    run, read, app_engine, blob_store, fresh_workspaces, tmp_path, answered, booked_by_rule
):
    """A learned rule on the streaming service's IBAN; the PDF's two lines of it, one with the
    model's proposal, one a person confirmed. The CSV carries the IBAN to both and queues the
    private account's re-match: the confirmed line keeps its row; the proposed one is booked by
    the rule when the person's answer agrees with it."""
    ws, _ = fresh_workspaces
    account = _account(run, ws)
    _import(run, blob_store, ws, account.id, PDF, "application/pdf")
    waiting = _line(read, ws, account.id, date(2025, 4, 8), "-7.49").id
    confirmed = _line(read, ws, account.id, date(2025, 3, 17), "-12.34").id
    run(
        ws,
        allocations.record_set,
        AllocationSet(
            transaction_id=waiting,
            method=AllocationMethod.LLM,
            confidence=Decimal("0.700"),
            reasoning="Spiele-Abo.",
            allocations=[AllocationDraft(amount=Decimal("-7.49"), category="hh_gaming")],
        ),
        confirm=False,
        auto=False,
    )
    run(
        ws,
        allocations.record_set,
        AllocationSet(
            transaction_id=confirmed,
            method=AllocationMethod.USER,
            confidence=Decimal("1.000"),
            allocations=[AllocationDraft(amount=Decimal("-12.34"), category=answered)],
        ),
        confirm=True,
        auto=False,
    )
    (kept_before,) = _current(read, ws, confirmed)
    run(
        ws,
        rules_learned.create_rule,
        MatchingRuleCreate(
            matcher=RuleMatcher(counterparty_iban_hmac=_hmac(STREAM).hex(), amount_sign="debit"),
            split_method=SplitMethod.SINGLE_CATEGORY,
            category="hh_streaming",
        ),
    )
    _clear_jobs(read, ws)

    _import(
        run,
        blob_store,
        ws,
        account.id,
        _csv(
            ("08.04.25", "-7,49", "Streaming Beispiel", STREAM),
            ("17.03.25", "-12,34", "Streaming Beispiel", STREAM),
        ),
        "text/csv",
        1,
    )
    assert len(_carries(read, ws)) == 2
    trigger = enqueue.waiting_trigger(enqueue.TRIGGER_PRIVATE_LINES, account.id)
    assert _queued(read, ws) == [trigger]

    client = FakeModelClient()  # any model request fails the test
    plans = run_rematch_waiting(
        _deps(app_engine, tmp_path, client), workspace_id=ws, trigger=trigger, attempt=0
    )
    assert client.requests == []
    assert [p.outcome for p in plans].count("written") == int(booked_by_rule)
    (booked,) = _current(read, ws, waiting)
    expected = ("hh_streaming", "rule") if booked_by_rule else ("hh_gaming", "llm")
    assert (booked.category, booked.method) == expected
    (kept,) = _current(read, ws, confirmed)
    assert (kept.id, kept.category, kept.status) == (kept_before.id, answered, "confirmed")


@pytest.mark.parametrize(
    ("other_name", "shared"),
    [("Buchhandlung Sued OHG", True), ("Fitness Studio Nord GmbH", False)],
    ids=["two_payees", "one_payee"],
)
def test_a_carried_iban_is_shared_by_the_names_its_file_stated(
    run, read, app_engine, blob_store, fresh_workspaces, tmp_path, other_name, shared
):
    """Review of §19 (b″), D452: one CSV IBAN on two skipped lines of two payees, carried onto
    two PDF lines. It is shared exactly as if the CSV lines were stored themselves (judged by
    the names the CSV stated, carried_counterparty.stated_name), so the answer on one line
    learns no IBAN-only rule and the re-match never books the other payee's line; one payee's
    carried lines alone are not shared."""
    ws, _ = fresh_workspaces
    account = _account(run, ws)
    _import(run, blob_store, ws, account.id, PDF, "application/pdf")
    rows = (
        ("08.04.25", "-7,49", "Fitness Studio Nord GmbH", OTHER),
        ("17.03.25", "-12,34", other_name, OTHER),
    )
    _import(run, blob_store, ws, account.id, _csv(*rows), "text/csv", 1)
    carries = _carries(read, ws)
    # Stated on every carry, also where the PDF line names its payee itself.
    assert sorted(c.stated_name for c in carries) == sorted(r[2] for r in rows)
    assert read(ws, matching.is_shared_iban, _hmac(OTHER)) is shared

    answered = _line(read, ws, account.id, date(2025, 3, 17), "-12.34").id
    other = _line(read, ws, account.id, date(2025, 4, 8), "-7.49").id

    def proposed(conn):
        line = matching.load_line(conn, answered)
        context = review._context(conn, T0.date(), line, TEST_IBAN_KEY)
        confirmed = AllocationSet(
            transaction_id=answered,
            method=AllocationMethod.USER,
            confidence=Decimal("1.000"),
            allocations=[AllocationDraft(amount=Decimal("-12.34"), category="hh_streaming")],
        )
        return rules_learned.proposed_rule_or_refusal(
            line.tx, confirmed, context, names=review._names(conn, line)
        )

    rule, _ = read(ws, proposed)
    if not shared:
        assert rule is not None and rule.matcher.counterparty_iban_hmac == _hmac(OTHER).hex()
        return
    # Shared: never a rule on the IBAN alone (D160 amended), so the other payee is safe.
    assert rule is None or rule.matcher.counterparty_iban_hmac is None
    if rule is not None:
        run(ws, rules_learned.create_rule, rule)
        client = FakeModelClient()  # any model request fails the test
        for trigger in _queued(read, ws):
            run_rematch_waiting(
                _deps(app_engine, tmp_path, client), workspace_id=ws, trigger=trigger, attempt=0
            )
    assert [r.category for r in _current(read, ws, other)] != ["hh_streaming"]


def test_a_rental_account_queues_the_trigger_of_the_own_account_it_names(
    run, read, blob_store, fresh_workspaces
):
    """D438 on a rental account (Q-O282): the triggers that hold the carried IBAN, here the own
    savings account the transfer goes to; its waiting_lines finds the carried line."""
    ws, _ = fresh_workspaces
    rental = run(
        ws,
        create_account,
        AccountCreate(
            label="Mietkonto DKB",
            bank="DKB",
            iban="DE91100000000123456789",
            opening_balance=Decimal("2500.00"),
            opening_balance_on=date(2025, 3, 14),
            purpose=AccountPurpose.RENTAL,
            provider="DKB",
        ),
        iban_key=TEST_IBAN_KEY,
        now=T0,
    )
    savings = run(
        ws,
        create_account,
        AccountCreate(
            label="Tagesgeld",
            bank="Beispielbank",
            iban=WALLET,
            opening_balance=Decimal("0.00"),
            opening_balance_on=date(2025, 1, 1),
            purpose=AccountPurpose.PRIVATE,
        ),
        iban_key=TEST_IBAN_KEY,
        now=T0,
    )
    _import(run, blob_store, ws, rental.id, PDF, "application/pdf")
    _clear_jobs(read, ws)
    _import(
        run,
        blob_store,
        ws,
        rental.id,
        _csv(("24.03.25", "-750,00", "Owner A", WALLET)),
        "text/csv",
        1,
    )
    line = _line(read, ws, rental.id, date(2025, 3, 24), "-750.00")
    trigger = enqueue.waiting_trigger(enqueue.TRIGGER_ACCOUNT, savings.id)
    assert _queued(read, ws) == [trigger]
    assert read(ws, matching.waiting_lines, enqueue.TRIGGER_ACCOUNT, savings.id) == [line.id]


def _current(read, ws, transaction_id):
    return read(
        ws,
        lambda c: c.execute(
            select(allocation_table).where(
                allocation_table.c.transaction_id == transaction_id,
                allocation_table.c.status != "superseded",
            )
        ).all(),
    )


def _without_carry(monkeypatch) -> None:
    """The import as it ran before D436: nothing carried."""
    monkeypatch.setattr(
        iban_carry,
        "carry_skipped",
        lambda *a, **k: iban_carry.CarryOutcome(carried=[], not_carried=0),
    )


def test_the_backfill_carries_once_and_its_dry_run_writes_nothing(
    run, read, blob_store, fresh_workspaces, monkeypatch
):
    ws, _ = fresh_workspaces
    account = _account(run, ws)
    _import(run, blob_store, ws, account.id, PDF, "application/pdf")
    with monkeypatch.context() as patched:
        _without_carry(patched)
        _import(run, blob_store, ws, account.id, CSV, "text/csv", 1)
    assert _carries(read, ws) == []
    _clear_jobs(read, ws)

    dry = run(ws, iban_carry.backfill, blob_store, iban_key=TEST_IBAN_KEY, dry_run=True)
    # The job re-checks every waiting line of the private account: the PDF's 8, unanswered.
    assert (dry.imports_read, dry.carried, dry.not_carried, dry.waiting) == (1, 1, 0, 8)
    assert _carries(read, ws) == [] and _queued(read, ws) == []

    done = run(ws, iban_carry.backfill, blob_store, iban_key=TEST_IBAN_KEY, dry_run=False)
    assert (done.carried, done.waiting) == (1, 8)
    (carry,) = _carries(read, ws)
    assert carry.transaction_id == _line(read, ws, account.id, date(2025, 3, 20), "-87.50").id
    assert _queued(read, ws) == [enqueue.waiting_trigger(enqueue.TRIGGER_PRIVATE_LINES, account.id)]

    second = run(ws, iban_carry.backfill, blob_store, iban_key=TEST_IBAN_KEY, dry_run=False)
    assert (second.imports_read, second.carried, second.not_carried) == (1, 0, 0)
    assert len(_carries(read, ws)) == 1


def test_the_command_runs_where_the_store_is_and_prints_counts_only(
    dbname, run, read, blob_store, fresh_workspaces, monkeypatch, tmp_path, capsys
):
    ws, _ = fresh_workspaces
    account = _account(run, ws)
    _import(run, blob_store, ws, account.id, PDF, "application/pdf")
    with monkeypatch.context() as patched:
        _without_carry(patched)
        _import(run, blob_store, ws, account.id, CSV, "text/csv", 1)
    environ = {
        "HAUSBUCH_ADMIN_DATABASE_URL": _owner_url(dbname),
        "HAUSBUCH_DATABASE_URL": "postgresql+psycopg://hausbuch_app@localhost/unused",
        "HAUSBUCH_IBAN_HMAC_KEY": TEST_IBAN_KEY.hex(),
        "HAUSBUCH_SESSION_KEY": bytes(range(1, 33)).hex(),
        "HAUSBUCH_RP_ID": "testserver",
        "HAUSBUCH_ORIGIN": "https://testserver",
        "HAUSBUCH_BLOB_STORE": "local",
        "HAUSBUCH_BLOB_ROOT": str(tmp_path / "blobs"),
    }
    argv = ["carry-ibans", "--workspace", str(ws)]
    assert cli.main([*argv, "--dry-run"], environ) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "would carry an IBAN onto 1 line(s)" in out and "dry run" in out
    assert _carries(read, ws) == []
    assert cli.main(argv, environ) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "carried an IBAN onto 1 line(s)" in out
    assert "DE" not in out.replace("DKB", "")  # never an IBAN, masked or not
    assert len(_carries(read, ws)) == 1
    assert cli.main(argv, environ) == cli.EXIT_OK  # a second run writes nothing
    assert "carried an IBAN onto 0 line(s)" in capsys.readouterr().out


def test_a_carried_iban_a_depot_holds_as_its_extra_iban_queues_that_depot(
    run, read, blob_store, fresh_workspaces
):
    """§7.47 2 (D635): an account holding the carried IBAN as its extra (clearing) IBAN is a
    trigger too; its waiting_lines finds the carried line."""
    from hausbuch.db.tables import account_extra_iban as extra_table

    ws, _ = fresh_workspaces
    rental = run(
        ws,
        create_account,
        AccountCreate(
            label="Mietkonto DKB",
            bank="DKB",
            iban="DE91100000000123456789",
            opening_balance=Decimal("2500.00"),
            opening_balance_on=date(2025, 3, 14),
            purpose=AccountPurpose.RENTAL,
            provider="DKB",
        ),
        iban_key=TEST_IBAN_KEY,
        now=T0,
    )
    depot = run(
        ws,
        create_account,
        AccountCreate(
            label="Depot",
            bank="Beispielbank",
            iban=OTHER,
            opening_balance=Decimal("0.00"),
            opening_balance_on=date(2025, 1, 1),
            purpose=AccountPurpose.PRIVATE,
        ),
        iban_key=TEST_IBAN_KEY,
        now=T0,
    )
    clearing = protect_iban(WALLET, TEST_IBAN_KEY)
    read(
        ws,
        lambda c: c.execute(
            extra_table.insert().values(
                workspace_id=ws,
                account_id=depot.id,
                iban_masked=clearing.masked,
                iban_hmac=clearing.hmac,
            )
        ),
    )
    _import(run, blob_store, ws, rental.id, PDF, "application/pdf")
    _clear_jobs(read, ws)
    _import(
        run,
        blob_store,
        ws,
        rental.id,
        _csv(("24.03.25", "-750,00", "Owner A", WALLET)),
        "text/csv",
        1,
    )
    line = _line(read, ws, rental.id, date(2025, 3, 24), "-750.00")
    trigger = enqueue.waiting_trigger(enqueue.TRIGGER_ACCOUNT, depot.id)
    assert _queued(read, ws) == [trigger]
    assert read(ws, matching.waiting_lines, enqueue.TRIGGER_ACCOUNT, depot.id) == [line.id]
