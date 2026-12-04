"""The read-only fields Anlagen › Immobilie's panels show (phase 10 §7.14, mockup 33j): the
year's cash paid out in its two parts (actuals' `paid_out`), the sale before and after the
typed levers (the projection's `compared`) and paid_in in its parts (the payback's
`price_and_costs`, `own_loan_costs`, `loan_principal`). Nothing here is stored."""

from datetime import datetime
from decimal import Decimal

import pytest
from api_support import TOKEN_A, auth_for, create, loan_body, new_property, ok
from db.db_support import _admin

from hausbuch.schemas.performance import YearFigures, YearKind
from hausbuch.services.documents import LOCAL_TIME_ZONE
from hausbuch.services.performance import paid_out

pytestmark = pytest.mark.db

THIS_YEAR = datetime.now(LOCAL_TIME_ZONE).year


@pytest.fixture
def sessions(fresh_workspaces, dbname):
    """A session whose user exists, so a scenario's recorded_by (FK to app_user) is real."""
    a, _ = fresh_workspaces
    auth = auth_for(a)
    with _admin(dbname) as conn:
        conn.execute(
            "INSERT INTO app_user (id, workspace_id, email, display_name)"
            " VALUES (%s, %s, %s, 'Test')",
            (auth.user_id, auth.workspace_id, f"{auth.user_id}@example.test"),
        )
    return {TOKEN_A: auth}


def _flat_with_loan(client) -> str:
    pid = new_property(
        client,
        notarized_on="2026-03-10",
        purchase_date="2026-07-01",
        purchase_price="300000.00",
    )["id"]
    create(
        client,
        "/api/loans",
        loan_body(pid, disbursed_on="2026-06-15", first_payment_on="2026-07-30"),
    )
    return pid


def _money(value: str) -> Decimal:
    return Decimal(value)


@pytest.mark.rule
def test_paid_out_splits_cash_out_into_the_rate_and_the_other_costs():
    year = YearFigures(
        year=2026,
        kind=YearKind.ACTUAL_PARTIAL,
        rent_in=Decimal("12600.00"),
        other_income=Decimal("0.00"),
        umlagen_in=Decimal("900.00"),
        umlagen_out=Decimal("1100.00"),
        umlagen_net=Decimal("-200.00"),
        interest=Decimal("6100.00"),
        principal_repaid=Decimal("3888.00"),
        running_costs=Decimal("600.00"),
        cash_out=Decimal("11688.00"),
        taxable_result=None,
        afa=None,
        tax_effect=None,
        net_cash=Decimal("1812.00"),
    )
    got = paid_out(year)
    assert (got.year, got.loan_payments, got.other_costs) == (
        2026,
        Decimal("9988.00"),
        Decimal("1700.00"),
    )
    assert got.loan_payments + got.other_costs == year.cash_out


def test_actuals_serve_one_split_per_year_that_adds_to_cash_out(client_a):
    pid = _flat_with_loan(client_a)
    got = ok(client_a.get(f"/api/properties/{pid}/performance/actuals"))
    assert [p["year"] for p in got["paid_out"]] == [y["year"] for y in got["years"]]
    for year, part in zip(got["years"], got["paid_out"], strict=True):
        assert _money(part["loan_payments"]) == _money(year["interest"]) + _money(
            year["principal_repaid"]
        )
        assert _money(part["loan_payments"]) + _money(part["other_costs"]) == _money(
            year["cash_out"]
        )


def test_compared_only_with_a_typed_lever_and_its_changes_add_up(client_a, sessions):
    pid = _flat_with_loan(client_a)
    path = f"/api/properties/{pid}/performance/projection"
    create(
        client_a,
        f"/api/properties/{pid}/scenarios",
        {
            "property_id": pid,
            "name": "Standard",
            "is_default": True,
            "levers": {"sale_year": THIS_YEAR + 10, "value_growth": "0.02"},
        },
    )
    saved = ok(client_a.get(path))
    assert saved["compared"] is None

    # The saved value typed again changes nothing: no comparison.
    assert ok(client_a.get(path, params={"value_growth": "0.02"}))["compared"] is None

    got = ok(client_a.get(path, params={"value_growth": "0.03"}))
    compared = got["compared"]
    assert compared["levers"]["value_growth"] == "0.02"
    assert compared["profit"] == saved["sale"]["profit"]
    assert compared["value"] == saved["sale"]["value"]
    assert compared["sale_tax"] == saved["sale"]["sale_tax"]
    assert compared["cagr"] == saved["sale"]["cagr"]
    change = _money(got["sale"]["profit"]) - _money(saved["sale"]["profit"])
    assert _money(compared["profit_change"]) == change > 0
    rows = {row["key"]: row for row in compared["bridge"]}
    assert set(rows) == {row["key"] for row in got["sale"]["bridge"]}
    assert sum(_money(row["change"]) for row in compared["bridge"]) == change
    for row in compared["bridge"]:
        assert _money(row["change"]) == _money(row["after"]) - _money(row["before"])
    assert _money(rows["appreciation"]["change"]) > 0
    assert _money(rows["selling_costs"]["change"]) < 0  # higher selling costs, a minus

    # An earlier sale year against the saved one.
    earlier = ok(client_a.get(path, params={"sale_year": THIS_YEAR + 5}))
    assert earlier["compared"]["levers"]["sale_year"] == THIS_YEAR + 10
    assert _money(earlier["compared"]["profit_change"]) == _money(
        earlier["sale"]["profit"]
    ) - _money(saved["sale"]["profit"])


def test_payback_serves_paid_in_in_its_parts(client_a):
    pid = _flat_with_loan(client_a)
    got = ok(client_a.get("/api/properties/payback"))
    row = next(p for p in got["properties"] if p["property_id"] == pid)
    assert row["price_and_costs"] == "300000.00"
    assert row["own_loan_costs"] == "0.00"
    assert row["loan_principal"] == "240000.00"
    assert _money(row["price_and_costs"]) - _money(row["loan_principal"]) == _money(row["paid_in"])
