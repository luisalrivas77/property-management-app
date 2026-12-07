"""The Anlagen ETF tab's read-only figures of the redesign (docs/phases/phase-10.md §7.14,
mockup 33g): a fund's units against its last depot report („Gekauft seit“, „Soll heute“,
„Mehr in der App“), each depot's share of the ETF total, the distributions per payment this
year and the year before (equal to GET /assets/performance's sums), and the depot documents'
counts over all of them. As hausbuch_app under RLS; invented funds and amounts only."""

import hashlib
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from db.db_support import TEST_IBAN_KEY
from db.test_services_prices_fetch import FIRST, NOW, _asset, _held
from db.test_services_prices_overview import _price, _report
from sqlalchemy import insert

from hausbuch.db.tables import asset_movement as movement_table
from hausbuch.db.tables import document as document_table
from hausbuch.db.tables import document_file as file_table
from hausbuch.db.tables import proposal as proposal_table
from hausbuch.schemas.bank import AccountCreate
from hausbuch.schemas.enums import AccountKind
from hausbuch.schemas.prices import PriceSourceKind
from hausbuch.services import etf_tab
from hausbuch.services.accounts import create_account
from hausbuch.services.portfolio_performance import assets_performance
from hausbuch.services.prices import overview

pytestmark = pytest.mark.db
ON = date(2026, 6, 27)


def _depot(run, ws, label):
    return run(
        ws,
        create_account,
        AccountCreate(
            label=label,
            bank="Beispiel",
            kind=AccountKind.DEPOT,
            opening_balance=Decimal("0.00"),
            opening_balance_on=date(2026, 6, 1),
        ),
        iban_key=TEST_IBAN_KEY,
        now=FIRST,
    ).id


def _distribution(ctx, account_id, asset_id, at, gross, tax=None, status="confirmed"):
    ctx.conn.execute(
        insert(movement_table).values(
            workspace_id=ctx.workspace_id,
            account_id=account_id,
            asset_id=asset_id,
            kind="distribution",
            quantity=Decimal(0),
            eur_amount=Decimal(gross),
            tax_withheld_eur=None if tax is None else Decimal(tax),
            occurred_at=at,
            source="user",
            status=status,
            created_at=ctx.now,
        )
    )


def test_a_funds_units_against_its_report_and_each_depots_share(run, read, fresh_workspaces):
    """Gekauft seit = the net units booked after the report's day; Soll heute = the report's
    units + those; Mehr in der App = the units held − Soll heute, for an agreeing fund, a
    disagreeing one, one only the report lists (no Übersicht position) and one without a
    report. Each depot's share is its total ÷ Σ the totals."""
    ws, _ = fresh_workspaces
    main = _depot(run, ws, "Depot A")
    second = _depot(run, ws, "Depot B")
    report_day = date(2026, 6, 25)
    later = datetime(2026, 6, 26, 9, 0, tzinfo=UTC)

    def seed(ctx):
        ids = {
            name: _asset(ctx, kind="etf", isin=f"IE000INVTAB{n}", name=name)
            for n, name in enumerate(("Fonds A", "Fonds B", "Fonds C", "Fonds D"))
        }
        _held(ctx, main, ids["Fonds A"], "2")
        _held(ctx, main, ids["Fonds A"], "1.5", at=later)  # bought after the report
        _report(ctx, main, ids["Fonds A"], report_day, "2")
        _held(ctx, main, ids["Fonds B"], "3")
        _report(ctx, main, ids["Fonds B"], report_day, "2.5")  # 0.5 more in the app
        _report(ctx, main, ids["Fonds C"], report_day, "5")  # nothing booked
        _held(ctx, second, ids["Fonds D"], "4")  # no report on Depot B
        for name, price in (("Fonds A", "20.00"), ("Fonds B", "10.00"), ("Fonds D", "10.00")):
            _price(ctx, ids[name], date(2026, 6, 26), price, PriceSourceKind.USER)
        return ids

    ids = run(ws, seed, now=NOW)
    tab = read(ws, overview.etf_today, ON)
    by_account = {a.account_id: a for a in tab.accounts}
    rows = {p.asset_id: p for p in by_account[main].positions}

    a = rows[ids["Fonds A"]]
    assert (a.report_units, a.units_since_report, a.expected_units, a.units) == (
        Decimal(2),
        Decimal("1.5"),
        Decimal("3.5"),
        Decimal("3.5"),
    )
    assert a.report_difference_units == 0 and a.reconciled is True
    b = rows[ids["Fonds B"]]
    assert (b.units_since_report, b.expected_units) == (Decimal(0), Decimal("2.5"))
    assert b.report_difference_units == Decimal("0.5") and b.reconciled is False
    c = rows[ids["Fonds C"]]  # the match-is-None path of etf_today
    assert c.units == 0 and c.value_today_eur is None
    assert (c.units_since_report, c.expected_units, c.report_difference_units) == (
        Decimal(0),
        Decimal(5),
        Decimal(-5),
    )
    d = by_account[second].positions[0]
    assert (d.units_since_report, d.expected_units, d.report_difference_units) == (
        None,
        None,
        None,
    )

    # Depot A: Fonds A 3.5 x 20 = 70 (Fonds B and C unvalued); Depot B: 4 x 10 = 40.
    assert (by_account[main].total_eur, by_account[second].total_eur) == (
        Decimal("70.00"),
        Decimal("40.00"),
    )
    assert (by_account[main].share, by_account[second].share) == (
        Decimal("0.636364"),
        Decimal("0.363636"),
    )
    assert tab.others_share is None  # two depots: the bar folds none


def test_shares_and_the_folded_rest():
    a, b, c, d, e = "abcde"
    each, others = etf_tab.shares(
        {a: Decimal(40), b: Decimal(26), c: Decimal(17), d: Decimal(11), e: Decimal(6)}
    )
    assert each == {
        a: Decimal("0.400000"),
        b: Decimal("0.260000"),
        c: Decimal("0.170000"),
        d: Decimal("0.110000"),
        e: Decimal("0.060000"),
    }
    assert others == Decimal("0.340000")  # „+ 3 weitere · 34 %“
    assert etf_tab.shares({a: Decimal(1), b: Decimal(1), c: Decimal(2)})[1] is None  # three: none
    assert etf_tab.shares({}) == ({}, None)
    assert etf_tab.shares({a: Decimal(0), b: Decimal(0)}) == ({a: None, b: None}, None)
    assert etf_tab.shares({a: Decimal(-5), b: Decimal(10)}) == ({a: None, b: Decimal(1)}, None)


def test_distributions_per_payment_equal_the_performance_sums(run, read, fresh_workspaces):
    """Each booked distribution of this year and the last with its fund, depot, gross, tax
    and net (gross − tax), newest first; a proposed one and a later one are left out; the
    year's gross and tax equal GET /assets/performance's sums on the same day."""
    ws, _ = fresh_workspaces
    main = _depot(run, ws, "Depot A")
    second = _depot(run, ws, "Depot B")

    def seed(ctx):
        fund = _asset(ctx, kind="etf", isin="IE000INVDIS1", name="Fonds B")
        other = _asset(ctx, kind="etf", isin="IE000INVDIS2", name="Fonds E")
        _held(ctx, main, fund, "2")
        _held(ctx, second, other, "1")
        _distribution(ctx, main, fund, datetime(2026, 1, 15, 9, tzinfo=UTC), "80.00", "10.00")
        _distribution(ctx, second, other, datetime(2026, 4, 15, 9, tzinfo=UTC), "95.00")
        _distribution(
            ctx, main, fund, datetime(2026, 5, 2, 9, tzinfo=UTC), "7.00", status="proposed"
        )
        _distribution(ctx, main, fund, datetime(2026, 7, 15, 9, tzinfo=UTC), "50.00")  # after ON
        _distribution(ctx, main, fund, datetime(2025, 10, 15, 9, tzinfo=UTC), "70.00", "7.00")
        return fund, other

    fund, other = run(ws, seed, now=NOW)
    tab = read(ws, overview.etf_today, ON)
    this, last = tab.distributions
    assert (this.year, this.gross_eur, this.tax_eur, this.net_eur) == (
        2026,
        Decimal("175.00"),
        Decimal("10.00"),
        Decimal("165.00"),
    )
    assert [
        (p.on, p.name, p.account_label, p.gross_eur, p.tax_eur, p.net_eur) for p in this.payments
    ] == [
        (
            date(2026, 4, 15),
            "Fonds E",
            "Depot B",
            Decimal("95.00"),
            Decimal("0.00"),
            Decimal("95.00"),
        ),
        (
            date(2026, 1, 15),
            "Fonds B",
            "Depot A",
            Decimal("80.00"),
            Decimal("10.00"),
            Decimal("70.00"),
        ),
    ]
    assert (last.year, last.gross_eur, last.tax_eur, last.net_eur, len(last.payments)) == (
        2025,
        Decimal("70.00"),
        Decimal("7.00"),
        Decimal("63.00"),
        1,
    )
    performance = read(ws, assets_performance, ON)
    assert (performance.distributions_eur, performance.distributions_tax_eur) == (
        this.gross_eur,
        this.tax_eur,
    )


def test_document_counts_over_all_depot_documents(run, read, fresh_workspaces):
    """All the depot's documents (its private subtypes, not the rest), the ones whose latest
    reading is not applied, the count per kind largest first, and the ones stored since the
    first day of the month before (frame 11's „neu seit“)."""
    ws, _ = fresh_workspaces
    old = datetime(2026, 4, 20, 9, tzinfo=UTC)
    recent = datetime(2026, 5, 3, 9, tzinfo=UTC)

    def document(ctx, subtype, at, applied=False):
        sha = hashlib.sha256(f"{subtype}{at}{applied}".encode()).digest()
        ctx.conn.execute(
            insert(file_table).values(
                workspace_id=ctx.workspace_id,
                sha256=sha,
                size_bytes=1,
                media_type="application/pdf",
                storage_key=f"test/{sha.hex()}",
                created_at=at,
            )
        )
        doc = ctx.conn.execute(
            insert(document_table)
            .values(
                workspace_id=ctx.workspace_id,
                file_sha256=sha,
                source="upload",
                type="other",
                subtype=subtype,
                received_at=at,
                created_at=at,
                updated_at=at,
            )
            .returning(document_table.c.id)
        ).scalar_one()
        if applied:
            ctx.conn.execute(
                insert(proposal_table).values(
                    workspace_id=ctx.workspace_id,
                    document_id=doc,
                    status="applied",
                    decided_at=at,
                    applied_entities=[],
                    decisions={},
                    created_at=at,
                    updated_at=at,
                )
            )

    def seed(ctx):
        document(ctx, "depot_report", old, applied=True)
        document(ctx, "depot_report", recent, applied=True)
        document(ctx, "trade_confirmation", recent)
        document(ctx, "depot_statement", old)
        document(ctx, "quote", recent)  # not a depot document

    run(ws, seed, now=NOW)
    tab = read(ws, overview.etf_today, ON)
    assert etf_tab.new_since(ON) == date(2026, 5, 1)
    assert etf_tab.new_since(date(2026, 1, 9)) == date(2025, 12, 1)
    assert tab.documents_new_since == date(2026, 5, 1)
    assert (tab.documents_total, tab.documents_unread, tab.documents_new) == (4, 2, 2)
    assert [(k.subtype, k.count) for k in tab.documents_by_kind] == [
        ("depot_report", 2),
        ("depot_statement", 1),
        ("trade_confirmation", 1),
    ]


def test_the_plans_monthly_sum_per_class_and_each_plans_last_payment_day():
    """GET /household-plan's read-only `plans_monthly` and `plans_last_paid` (33g frame 10):
    Σ monthly per class, and per plan key the last day a line paid that destination, keyed
    as the detection keys it (an account by its id, a payee folded); an incoming line and a
    destination no plan has are left out."""
    from uuid import uuid4

    from hausbuch.rules.plan import savings_plans as S
    from hausbuch.schemas.allocation import AllocationCategory
    from hausbuch.schemas.plan import PlanClass
    from hausbuch.services.plan import plans_last_paid, plans_monthly

    depot, exchange, other = uuid4(), uuid4(), uuid4()
    lines = [
        S.PlanLine(date(2026, 9, 3), Decimal("-600"), depot, AccountKind.DEPOT),
        S.PlanLine(date(2026, 10, 3), Decimal("-600"), depot, AccountKind.DEPOT),
        S.PlanLine(date(2026, 11, 4), Decimal("-600"), depot, AccountKind.DEPOT),
        S.PlanLine(date(2026, 11, 20), Decimal("50"), depot, AccountKind.DEPOT),  # incoming
        S.PlanLine(date(2026, 11, 1), Decimal("-100"), exchange, AccountKind.EXCHANGE),
        S.PlanLine(date(2026, 11, 9), Decimal("-5"), other, AccountKind.DEPOT),
        S.PlanLine(
            date(2026, 11, 3),
            Decimal("-400"),
            payee="Broker AG",
            category=AllocationCategory.HH_INVESTMENT_SECURITIES,
        ),
    ]
    months = ["2026-09", "2026-10", "2026-11"]
    plans = [
        p
        for p in S.detect(lines, months)
        if p.key != str(other)  # as if the household dropped it
    ]
    assert plans_monthly(plans) == {PlanClass.DEPOT: Decimal("600")}
    assert plans_last_paid(lines, plans) == {str(depot): date(2026, 11, 4)}

    broker = S.detect(
        [
            S.PlanLine(
                date(2026, m, 3),
                Decimal("-400"),
                payee="Broker AG",
                category=AllocationCategory.HH_INVESTMENT_SECURITIES,
            )
            for m in (9, 10, 11)
        ],
        months,
    )
    assert plans_last_paid(lines, broker) == {"broker-ag": date(2026, 11, 3)}
    assert plans_monthly(broker + plans) == {PlanClass.DEPOT: Decimal("1000")}


def test_each_document_names_its_one_depot_and_the_cash_is_summed(run, read, fresh_workspaces):
    """§7.28 (c), (d): a document read onto one depot names it, one read onto two depots or
    none names none; `cash_total_eur` is Σ of the depots' cash lines not in transit."""
    ws, _ = fresh_workspaces
    main = _depot(run, ws, "Depot A")
    second = _depot(run, ws, "Depot B")
    at = datetime(2026, 6, 20, 9, tzinfo=UTC)

    def document(ctx, name):
        sha = hashlib.sha256(name.encode()).digest()
        ctx.conn.execute(
            insert(file_table).values(
                workspace_id=ctx.workspace_id,
                sha256=sha,
                size_bytes=1,
                media_type="application/pdf",
                storage_key=f"test/{sha.hex()}",
                created_at=at,
            )
        )
        return ctx.conn.execute(
            insert(document_table)
            .values(
                workspace_id=ctx.workspace_id,
                file_sha256=sha,
                source="upload",
                type="other",
                subtype="trade_confirmation",
                title=name,
                received_at=at,
                created_at=at,
                updated_at=at,
            )
            .returning(document_table.c.id)
        ).scalar_one()

    def moved(ctx, account_id, asset_id, document_id):
        ctx.conn.execute(
            insert(movement_table).values(
                workspace_id=ctx.workspace_id,
                account_id=account_id,
                asset_id=asset_id,
                kind="acquisition",
                quantity=Decimal(1),
                eur_amount=Decimal("-10.00"),
                occurred_at=at,
                source="user",
                status="confirmed",
                document_id=document_id,
                created_at=ctx.now,
            )
        )

    def seed(ctx):
        fund = _asset(ctx, kind="etf", isin="IE000INVDOC1", name="Fonds A")
        one, both, none = document(ctx, "one"), document(ctx, "both"), document(ctx, "none")
        moved(ctx, main, fund, one)
        moved(ctx, main, fund, both)
        moved(ctx, second, fund, both)
        return one, both, none

    one, both, none = run(ws, seed, now=NOW)
    tab = read(ws, overview.etf_today, ON)
    named = {d.document_id: (d.account_id, d.account_label) for d in tab.documents}
    assert named[one] == (main, "Depot A")
    assert named[both] == (None, None)
    assert named[none] == (None, None)
    cash = [
        x.value_eur
        for a in tab.accounts
        for x in a.cash
        if x.value_eur is not None and not x.in_transit
    ]
    assert tab.cash_total_eur == (sum(cash, Decimal("0.00")) if cash else None)
