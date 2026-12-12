"""A card statement's stated period end (phase 10 §7.50 3, D650; migration 0072): the import
stores it, and the worker job `fill_statement_periods` (queued by `hausbuch
fill-statement-periods`) fills it for the imports stored before 0072 from their stored
originals. Invented statements only (tests/test_card_pdf.py)."""

from datetime import date, timedelta

import pytest
from db.test_cli_evals_report import _owner_url
from db.test_data_version import _version
from db.test_jobs_document_read import _settings
from db.test_services_card_import import T0, _card, _first, _import
from sqlalchemy import insert, select, text, update

from hausbuch import cli
from hausbuch.db.tables import statement_import as import_table
from hausbuch.jobs.document_read import JobDeps
from hausbuch.jobs.enqueue import FILL_STATEMENT_PERIODS_TASK
from hausbuch.jobs.statement_periods import run_fill_statement_periods
from hausbuch.schemas.enums import DocumentSource, ImportStatus
from hausbuch.services import documents
from hausbuch.services.statement_periods import PeriodsFilled

pytestmark = pytest.mark.db


def _period_ends(conn, account_id) -> list[tuple]:
    s = import_table.c
    return conn.execute(
        select(s.last_booking_on, s.period_end, s.status)
        .where(s.account_id == account_id)
        .order_by(s.last_booking_on.nulls_last(), s.created_at)
    ).all()


def test_importing_a_card_statement_stores_its_period_end(run, read, blob_store, fresh_workspaces):
    ws, _ = fresh_workspaces
    account = _card(run, ws)
    imported = _import(run, blob_store, ws, account.id, _first())
    assert imported.status is ImportStatus.RECONCILED
    assert read(ws, _period_ends, account.id) == [
        (date(2026, 2, 9), date(2026, 2, 14), ImportStatus.RECONCILED.value)
    ]


def _set_period_end(ctx, import_id, day) -> None:
    ctx.conn.execute(
        update(import_table).where(import_table.c.id == import_id).values(period_end=day)
    )


def _not_a_card_statement(ctx, store, account_id) -> None:
    """A card import whose stored original no card reader reads (an import made by hand)."""
    doc = documents.upload_document(
        ctx,
        store,
        b"keine Kreditkartenabrechnung",
        media_type="text/plain",
        source=DocumentSource.UPLOAD,
        original_filename="notiz.txt",
    )
    ctx.conn.execute(
        insert(import_table).values(
            workspace_id=ctx.workspace_id,
            account_id=account_id,
            document_id=doc.id,
            format="card_pdf",
            status=ImportStatus.IMPORTED.value,
            created_at=ctx.now,
            updated_at=ctx.now,
        )
    )


def test_the_job_fills_a_stored_card_imports_period_from_its_original(
    run, read, blob_store, fresh_workspaces, app_engine, dbname, tmp_path
):
    """An import stored before 0072 (period end NULL) gets the „Zeitraum“'s last day from its
    original; one that holds a period end is not read (its value stays, even one the file does
    not state); an original no reader reads is counted and left; a dry run writes nothing; a
    second run writes nothing."""
    ws, _ = fresh_workspaces
    account = _card(run, ws)
    old = _import(run, blob_store, ws, account.id, _first())
    filled = _import(run, blob_store, ws, account.id, _first("foreign_currency"), 1)
    run(ws, _set_period_end, old.id, None)  # as stored before 0072
    run(ws, _set_period_end, filled.id, date(2026, 3, 31))  # filled already: left alone
    run(ws, _not_a_card_statement, blob_store, account.id)
    before = read(ws, _period_ends, account.id)
    assert [r.period_end for r in before] == [None, date(2026, 3, 31), None]

    deps = JobDeps(
        engine=app_engine,
        settings=_settings(tmp_path),
        blob_store=blob_store,
        model_client=None,
        clock=lambda: T0 + timedelta(hours=1),
    )
    version = _version(dbname, ws)
    dry = run_fill_statement_periods(deps, workspace_id=ws, dry_run=True)
    assert dry == PeriodsFilled(imports=2, filled=1, unreadable=1)
    assert read(ws, _period_ends, account.id) == before  # a dry run writes nothing
    assert _version(dbname, ws) == version

    done = run_fill_statement_periods(deps, workspace_id=ws)
    assert done == PeriodsFilled(imports=2, filled=1, unreadable=1)
    after = read(ws, _period_ends, account.id)
    assert [r.period_end for r in after] == [date(2026, 2, 14), date(2026, 3, 31), None]
    # The write moves the data version, so the kept answers are refreshed as after any job.
    assert _version(dbname, ws) != version

    again = run_fill_statement_periods(deps, workspace_id=ws)
    assert again == PeriodsFilled(imports=1, unreadable=1)
    assert read(ws, _period_ends, account.id) == after


def test_the_command_queues_exactly_one_job(dbname, read, fresh_workspaces, capsys):
    ws, _ = fresh_workspaces

    def jobs(conn) -> list[tuple]:
        return conn.execute(
            text(
                "SELECT args->>'workspace_id', args->>'dry_run' FROM procrastinate_jobs"
                " WHERE task_name = :t AND args->>'workspace_id' = :ws"
            ),
            {"t": FILL_STATEMENT_PERIODS_TASK, "ws": str(ws)},
        ).all()

    environ = {"HAUSBUCH_ADMIN_DATABASE_URL": _owner_url(dbname)}
    argv = ["fill-statement-periods", "--workspace", str(ws)]
    assert cli.main([*argv, "--dry-run"], environ) == cli.EXIT_OK
    assert "0 card statement import(s)" in capsys.readouterr().out
    assert read(ws, jobs) == [(str(ws), "yes")]
    read(
        ws,
        lambda conn: conn.execute(
            text("DELETE FROM procrastinate_jobs WHERE task_name = :t"),
            {"t": FILL_STATEMENT_PERIODS_TASK},
        ),
    )
    assert cli.main(argv, environ) == cli.EXIT_OK
    assert "queued" in capsys.readouterr().out
    assert read(ws, jobs) == [(str(ws), "no")]
