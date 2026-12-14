"""`hausbuch elster-spike --workspace` reads the Hersteller-ID typed in Einstellungen (phase 6
D260, phase-12.md D701) under RLS as hausbuch_app, the path the VM uses inside the API
container. The runner is the fake; every value here is invented."""

import functools
import os
from datetime import UTC, datetime

import pytest
from db.db_support import TEST_IBAN_KEY
from pydantic import SecretStr

from hausbuch import cli
from hausbuch.elster import process
from hausbuch.schemas.app_secrets import AppSecretName
from hausbuch.services import app_secrets
from hausbuch.settings import Settings

pytestmark = pytest.mark.db

T0 = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)


@pytest.fixture
def command(app_engine, tmp_path, monkeypatch):
    settings = Settings(
        database_url="postgresql+psycopg://hausbuch_app@localhost/unused",
        iban_hmac_key=TEST_IBAN_KEY,
        session_key=bytes(range(1, 33)),
        rp_id="testserver",
        origin="https://testserver",
        blob_store="local",
        blob_root=tmp_path / "blobs",
    )
    monkeypatch.setattr("hausbuch.settings.load_settings", lambda environ: settings)
    monkeypatch.setattr(cli, "create_app_engine", lambda url, **kwargs: app_engine)
    monkeypatch.setattr(process, "available", lambda environ=os.environ: True)
    monkeypatch.setattr(process, "run", functools.partial(process.run, module=process.FAKE_MODULE))
    environ = {"PATH": os.environ["PATH"], process.ERIC_HOME_ENV: str(tmp_path / "lib")}

    def _main(ws):
        return cli.main(["elster-spike", "validate", "--workspace", str(ws)], environ=environ)

    return settings, _main


def test_the_typed_hersteller_id_goes_into_the_return(run, fresh_workspaces, command, capsys):
    ws, _ = fresh_workspaces
    settings, main = command
    # ELSTER's blocked sample ID: the fake refuses it as ERiC does, so the refusal proves the
    # typed value reached the XML.
    run(
        ws,
        app_secrets.set_secret,
        AppSecretName.ELSTER_HERSTELLER_ID,
        SecretStr("74931"),
        settings=settings,
        now=T0,
    )
    assert main(ws) == cli.EXIT_ERROR
    out = capsys.readouterr().out
    assert "610301202 ERIC_IO_TESTHERSTELLERID_GESPERRT" in out
    assert "74931" not in out


def test_a_workspace_without_one_is_refused(fresh_workspaces, command, capsys):
    _, other = fresh_workspaces
    _, main = command
    assert main(other) == cli.EXIT_ERROR
    assert "no Hersteller-ID" in capsys.readouterr().err
