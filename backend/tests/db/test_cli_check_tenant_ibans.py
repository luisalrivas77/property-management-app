"""`hausbuch check-tenant-ibans` (phase 10 §7.41 (a), D576): the release check of migration
0070, counts only. Invented tenants and IBANs only."""

from datetime import UTC, datetime, timedelta

import pytest
from db.db_support import TEST_IBAN_KEY
from db.test_cli_evals_report import _owner_url
from sqlalchemy import text

from hausbuch import cli
from hausbuch.db.session import workspace_transaction
from hausbuch.rules.iban import iban_hmac
from hausbuch.schemas.tenancy import TenantCreate
from hausbuch.services.tenants import create_tenant, erase_tenant

pytestmark = pytest.mark.db

IBAN = "DE89370400440532013000"


def _cli(ws, dbname, since, until=None):
    argv = ["check-tenant-ibans", "--workspace", str(ws), "--since", since.isoformat()]
    if until is not None:
        argv += ["--until", until.isoformat()]
    return cli.main(argv, {"HAUSBUCH_ADMIN_DATABASE_URL": _owner_url(dbname)})


def test_the_check_counts_the_window_the_old_column_and_erased_rows(
    run, app_engine, fresh_workspaces, dbname, capsys
):
    a, _ = fresh_workspaces
    before = datetime.now(UTC) - timedelta(hours=1)
    anna = run(
        a,
        create_tenant,
        TenantCreate(full_name="Anna Beispiel", iban=IBAN),
        iban_key=TEST_IBAN_KEY,
    )
    run(a, create_tenant, TenantCreate(full_name="Bert Beispiel"), iban_key=TEST_IBAN_KEY)
    # An IBAN the old image saved in the row only (no list row), as in the release window.
    with workspace_transaction(app_engine, a) as conn:
        conn.execute(
            text(
                "UPDATE tenant SET iban_masked = 'DE89 **** 3000', iban_hmac = :h"
                " WHERE full_name = 'Bert Beispiel'"
            ),
            {"h": iban_hmac(IBAN, TEST_IBAN_KEY)},
        )

    assert _cli(a, dbname, before) == cli.EXIT_ERROR
    assert capsys.readouterr().out.splitlines() == [
        "tenant.created events in the window: 2",
        "tenant.updated events in the window: 0",
        "tenant.erased events in the window: 0",
        "tenants with an IBAN only in the old column: 1",
        "IBAN rows of an erased tenant: 0",
    ]

    # A window after the writes counts no event; Bert's old-column IBAN is still counted.
    run(a, erase_tenant, anna.id)
    later = datetime.now(UTC) + timedelta(seconds=5)
    assert _cli(a, dbname, later, later + timedelta(hours=1)) == cli.EXIT_ERROR
    assert capsys.readouterr().out.splitlines() == [
        "tenant.created events in the window: 0",
        "tenant.updated events in the window: 0",
        "tenant.erased events in the window: 0",
        "tenants with an IBAN only in the old column: 1",
        "IBAN rows of an erased tenant: 0",
    ]


def test_a_clean_release_exits_zero(run, fresh_workspaces, dbname, capsys):
    a, _ = fresh_workspaces
    run(
        a,
        create_tenant,
        TenantCreate(full_name="Anna Beispiel", iban=IBAN),
        iban_key=TEST_IBAN_KEY,
    )
    after = datetime.now(UTC)  # 0070 applied after Anna was saved; nothing since
    assert _cli(a, dbname, after) == cli.EXIT_OK
    assert capsys.readouterr().out.splitlines()[3:] == [
        "tenants with an IBAN only in the old column: 0",
        "IBAN rows of an erased tenant: 0",
    ]


def test_a_time_without_its_offset_is_refused(fresh_workspaces, dbname, capsys):
    a, _ = fresh_workspaces
    with pytest.raises(SystemExit):
        cli.main(
            ["check-tenant-ibans", "--workspace", str(a), "--since", "2026-12-10T18:00:00"],
            {"HAUSBUCH_ADMIN_DATABASE_URL": _owner_url(dbname)},
        )
    assert "UTC offset" in capsys.readouterr().err
