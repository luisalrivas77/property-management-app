"""DB, RLS, job, and API tests for Build 2: Haushalt › Hauskauf."""

import dataclasses
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from api.api_support import (
    TOKEN_A,
    TOKEN_B,
    FakeResolver,
    auth_for,
    client_for,
    make_settings,
    new_property,
    ok,
)
from db.db_support import _admin, alembic, create_database, drop_database
from db.test_jobs_refresh_crypto import _deps
from sqlalchemy import insert

from hausbuch.api.app import create_app
from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import household_scenario as scenario_table
from hausbuch.db.tables import loan as loan_table
from hausbuch.db.tables import mortgage_rate_series as rate_table
from hausbuch.jobs.fetch_mortgage_rates import run_fetch_mortgage_rates
from hausbuch.rules.mortgage_rates import BUNDESBANK_SERIES
from hausbuch.services import property_purchase as service
from hausbuch.services.prices import http

pytestmark = pytest.mark.db

HEAD = "0085_mortgage_rates"
PREVIOUS = "0084_emergency_folder"


def _csv_for(rate_oct: str, *, rate_sep: str = "3,91") -> bytes:
    return (
        "\ufeff"
        "Zeitraum;Wert;Status\n"
        "Stand vom;02.12.2026 11:51:29 Uhr;\n"
        "2026-08;3,81;\n"
        f"2026-09;{rate_sep};\n"
        f"2026-10;{rate_oct};Vorläufiger Wert\n"
    ).encode()


class FakeBundesbankFetch:
    def __init__(self, responses: dict[str, tuple[int, bytes]] | None = None) -> None:
        self.calls: list[str] = []
        self.responses = responses or {
            BUNDESBANK_SERIES["1_5y"].url: (200, _csv_for("4,44", rate_sep="4,10")),
            BUNDESBANK_SERIES["5_10y"].url: (200, _csv_for("4,12", rate_sep="3,95")),
            BUNDESBANK_SERIES["over_10y"].url: (200, _csv_for("4,38", rate_sep="4,20")),
        }

    def __call__(self, url: str, headers: dict[str, str], timeout: float, max_bytes: int):
        self.calls.append(url)
        return self.responses[url]


@pytest.fixture
def purchase_clients(app_engine, fresh_workspaces, tmp_path):
    ws_a, ws_b = fresh_workspaces
    sessions = {TOKEN_A: auth_for(ws_a), TOKEN_B: auth_for(ws_b)}
    app = create_app(
        make_settings(tmp_path),
        app_engine,
        blob_store=pytest.importorskip("hausbuch.storage").LocalBlobStore(tmp_path / "blobs"),
        session_resolver=FakeResolver(sessions),
        worker=None,
    )
    client_a = client_for(app, TOKEN_A)
    client_b = client_for(app, TOKEN_B)
    yield ws_a, ws_b, client_a, client_b
    client_a.close()
    client_b.close()


def test_0085_runs_up_down_and_up_and_refuses_when_rows_exist():
    name = create_database()
    try:
        alembic(name, "upgrade", HEAD)
        ws_id = uuid4()
        with _admin(name) as conn:
            conn.execute("INSERT INTO workspace (id, name) VALUES (%s, 'Test')", (ws_id,))
            conn.execute(
                """
                INSERT INTO mortgage_rate_series
                    (workspace_id, series_key, bundesbank_key, period, rate, provisional)
                VALUES (%s, '5_10y', 'BBIM1.M.DE.B.A2C.O.R.A.2250.EUR.N', '2026-10', 0.040300, true)
                """,
                (ws_id,),
            )
        with pytest.raises(Exception) as exc_info:
            alembic(name, "downgrade", PREVIOUS)
        assert "mortgage_rate_series" in str(exc_info.value)

        with _admin(name) as conn:
            conn.execute("DELETE FROM mortgage_rate_series WHERE workspace_id = %s", (ws_id,))
        alembic(name, "downgrade", PREVIOUS)
        with _admin(name) as conn:
            exists = conn.execute("SELECT to_regclass('mortgage_rate_series')").fetchone()[0]
            assert exists is None
        alembic(name, "upgrade", HEAD)
    finally:
        drop_database(name)


def test_get_baseline_empty_workspace_uses_fallback_rates(purchase_clients):
    _ws_a, _ws_b, client_a, _client_b = purchase_clients
    body = ok(client_a.get("/api/household-purchase"))

    assert body["baseline"]["liquid_equity"] == "0.00"
    assert body["baseline"]["monthly_net_income"] == "0.00"
    assert body["baseline"]["has_enough_months"] is False
    assert body["rates"]["is_fallback"] is True
    assert body["rates"]["as_of"] == "2026-10"
    assert len(body["rates"]["series"]) == 3
    assert len(body["states"]) == 16
    assert body["default_state"] == "NW"
    assert body["home"]["purchase_price"] == "0.00"
    assert body["rental"]["purchase_price"] == "300000.00"
    assert body["refinancing"] == []
    # Every Decimal field is serialized as a string, never a JSON number.
    assert isinstance(body["rental"]["gross_yield"], str)
    assert isinstance(body["home"]["transfer_tax_rate"], str)


def test_simulate_recalculates_eigenheim_and_kapitalanlage(purchase_clients):
    _ws_a, _ws_b, client_a, _client_b = purchase_clients
    sim = ok(
        client_a.post(
            "/api/household-purchase/simulate",
            json={
                "state_code": "BY",
                "selected_series": "5_10y",
                "interest_rate": "0.038000",
                "initial_repayment_rate": "0.020000",
                "include_broker": False,
                "include_current_rent": True,
                "equity_override": "120000.00",
                "monthly_budget_override": "2200.00",
                "rental_purchase_price": "320000.00",
                "rental_monthly_cold_rent": "1300.00",
                "rental_equity_override": "80000.00",
                "extra_repayment": "15000.00",
            },
        )
    )
    assert sim["home"]["state_code"] == "BY"
    assert sim["home"]["transfer_tax_rate"] == "0.035000"
    assert sim["home"]["broker_amount"] == "0.00"
    assert Decimal(sim["home"]["purchase_price"]) > Decimal("400000.00")
    assert sim["rental"]["purchase_price"] == "320000.00"
    assert sim["rental"]["closing_costs_covered"] is True


def test_simulate_handles_mid_typing_small_price_and_large_valid_budget_and_enforces_cap(
    purchase_clients,
):
    _ws_a, _ws_b, client_a, _client_b = purchase_clients
    sim = ok(
        client_a.post(
            "/api/household-purchase/simulate",
            json={
                "state_code": "NW",
                "selected_series": "5_10y",
                "interest_rate": "0.040300",
                "initial_repayment_rate": "0.020000",
                "equity_override": "10000.00",
                "monthly_budget_override": "100000000.00",
                "rental_purchase_price": "1.00",
                "rental_monthly_cold_rent": "1150.00",
                "rental_equity_override": "0.00",
            },
        )
    )
    assert sim["rental"]["purchase_price"] == "1.00"
    assert sim["rental"]["gross_yield"] == "13800.000000"
    assert isinstance(sim["rental"]["gross_yield"], str)
    assert sim["home"]["monthly_budget_cap"] == "100000000.00"
    assert Decimal(sim["home"]["purchase_price"]) > Decimal("0.00")

    over_cap = client_a.post(
        "/api/household-purchase/simulate",
        json={"monthly_budget_override": "100000000.01"},
    )
    assert over_cap.status_code == 422


def test_refresh_persists_rls_isolated_and_maps_source_error_to_502(purchase_clients, monkeypatch):
    _ws_a, _ws_b, client_a, client_b = purchase_clients
    fake = FakeBundesbankFetch()
    monkeypatch.setattr(http, "urllib_fetch", fake)
    monkeypatch.setattr(service, "urllib_fetch", fake)

    refreshed = ok(client_a.post("/api/household-purchase/rates/refresh"))
    assert refreshed["is_fallback"] is False
    assert refreshed["source_updated_at"] == "02.12.2026 11:51:29 Uhr"
    by_key = {s["series_key"]: s for s in refreshed["series"]}
    assert by_key["5_10y"]["latest_rate"] == "0.041200"
    assert by_key["5_10y"]["delta"] == "0.001700"
    assert by_key["5_10y"]["provisional"] is True

    # Workspace A now reads DB-backed live rates; Workspace B still reads fallback (RLS isolation).
    view_a = ok(client_a.get("/api/household-purchase"))
    view_b = ok(client_b.get("/api/household-purchase"))
    assert view_a["rates"]["is_fallback"] is False
    assert view_b["rates"]["is_fallback"] is True

    # SourceError (HTTP 503) -> HTTP 502 with error code mortgage_rates.fetch_failed.
    failing = FakeBundesbankFetch(
        {spec.url: (503, b"service unavailable") for spec in BUNDESBANK_SERIES.values()}
    )
    monkeypatch.setattr(service, "urllib_fetch", failing)
    res = client_a.post("/api/household-purchase/rates/refresh")
    assert res.status_code == 502
    assert res.json()["code"] == "mortgage_rates.fetch_failed"

    # Malformed CSV payloads (NUL byte / oversized line -> csv.Error -> SourceError) -> HTTP 502.
    for bad_csv in (b"2026-09;3,50;\x00\n", b"a" * 200_000):
        malformed = FakeBundesbankFetch(
            {spec.url: (200, bad_csv) for spec in BUNDESBANK_SERIES.values()}
        )
        monkeypatch.setattr(service, "urllib_fetch", malformed)
        bad_res = client_a.post("/api/household-purchase/rates/refresh")
        assert bad_res.status_code == 502
        assert bad_res.json()["code"] == "mortgage_rates.fetch_failed"


def test_due_check_and_daily_fetch_job(app_engine, blob_store, fresh_workspaces):
    ws_a, ws_b = fresh_workspaces
    now = datetime(2026, 12, 17, 6, 20, tzinfo=UTC)
    with workspace_transaction(app_engine, ws_a) as conn:
        assert service.mortgage_rates_due(conn, now.date(), now=now) is True

    deps = dataclasses.replace(_deps(app_engine, blob_store), clock=lambda: now)
    fake = FakeBundesbankFetch()
    result = run_fetch_mortgage_rates(deps, fetch=fake, workspace_ids=[ws_a, ws_b])
    assert (result.due, result.stored, result.failed_workspaces) == (2, 2, 0)
    assert len(fake.calls) == 3  # fetched once for both due workspaces

    # Immediately afterwards (and even 20 days later if newest period >= prev month): not due!
    with workspace_transaction(app_engine, ws_a) as conn:
        assert service.mortgage_rates_due(conn, now.date(), now=now) is False
        # In December 2026, prev_month is 2026-11 and stored max_period is 2026-10:
        # at 8 days old (> 7 days) and max_period ("2026-10") < "2026-11", it becomes due again.
        later = now + timedelta(days=8)
        assert service.mortgage_rates_due(conn, later.date(), now=later) is True
        # When stored period matches prev_month (2026-11 in Dec 2026), 30 days later is not due.
        conn.execute(
            insert(rate_table).values(
                [
                    {
                        "workspace_id": ws_a,
                        "series_key": key,
                        "bundesbank_key": BUNDESBANK_SERIES[key].bundesbank_key,
                        "period": "2026-11",
                        "rate": Decimal("0.041000"),
                        "provisional": False,
                        "fetched_at": now,
                    }
                    for key in ("1_5y", "5_10y", "over_10y")
                ]
            )
        )
        assert service.mortgage_rates_due(conn, later.date(), now=now + timedelta(days=30)) is False


def test_daily_fetch_job_records_parse_error_without_crashing(
    app_engine, blob_store, fresh_workspaces
):
    ws_a, _ws_b = fresh_workspaces
    now = datetime(2026, 12, 17, 6, 20, tzinfo=UTC)
    deps = dataclasses.replace(_deps(app_engine, blob_store), clock=lambda: now)
    for bad_csv in (b"2026-09;3,50;\x00\n", b"a" * 200_000):
        malformed = FakeBundesbankFetch(
            {spec.url: (200, bad_csv) for spec in BUNDESBANK_SERIES.values()}
        )
        result = run_fetch_mortgage_rates(deps, fetch=malformed, workspace_ids=[ws_a])
        assert result.due == 1
        assert result.stored == 0
        assert result.error == "parse"


def test_refinancing_and_sondertilgung_for_active_property_loan(app_engine, purchase_clients):
    ws_a, _ws_b, client_a, _client_b = purchase_clients
    prop = new_property(client_a, label="Stadtwohnung Köln")

    with workspace_transaction(app_engine, ws_a) as conn:
        conn.execute(
            insert(loan_table).values(
                [
                    {
                        "workspace_id": ws_a,
                        "property_id": prop["id"],
                        "lender": "ING-DiBa",
                        "principal": Decimal("240000.00"),
                        "nominal_rate": Decimal("0.014500"),
                        "monthly_payment": Decimal("790.00"),
                        "disbursed_on": date(2021, 5, 1),
                        "first_payment_on": date(2021, 6, 1),
                        "fixed_until": date(2031, 5, 31),
                    },
                    {
                        # Already paid off before today (2026+) -> must be skipped from refinancing.
                        "workspace_id": ws_a,
                        "property_id": prop["id"],
                        "lender": "KfW-Alt",
                        "principal": Decimal("10000.00"),
                        "nominal_rate": Decimal("0.010000"),
                        "monthly_payment": Decimal("1000.00"),
                        "disbursed_on": date(2020, 1, 1),
                        "first_payment_on": date(2020, 2, 1),
                        "fixed_until": date(2030, 1, 31),
                    },
                ]
            )
        )
        conn.execute(
            insert(scenario_table).values(
                workspace_id=ws_a,
                name="Standard",
                is_default=True,
                levers={"value_change": {"depot": "0.080"}},
            )
        )

    view = ok(client_a.get("/api/household-purchase"))
    assert view["baseline"]["depot_return_assumption"] == "0.080"
    assert len(view["refinancing"]) == 1
    refi = view["refinancing"][0]
    assert refi["property_label"] == "Stadtwohnung Köln"
    assert refi["lender"] == "ING-DiBa"
    assert refi["fixed_until"] == "2031-05-31"
    assert Decimal(refi["interest_saved"]) > Decimal("0.00")
    assert refi["depot_return_rate"] == "0.080"
    assert Decimal(refi["depot_growth_comparison"]) > Decimal(refi["interest_saved"])

    # Interactive Sondertilgung update recalculates server-side.
    sim = ok(
        client_a.post(
            "/api/household-purchase/simulate",
            json={"extra_repayment": "20000.00", "refinancing_market_rate": "0.045000"},
        )
    )
    assert sim["refinancing"][0]["applied_extra"] == "20000.00"
    assert Decimal(sim["refinancing"][0]["interest_saved"]) > Decimal(refi["interest_saved"])
    assert Decimal(sim["refinancing"][0]["new_monthly_payment"]) > Decimal(
        refi["new_monthly_payment"]
    )
