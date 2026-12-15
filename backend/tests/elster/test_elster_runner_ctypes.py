"""The runner's ctypes layer against a stand-in libericapi.so (mock_ericapi.c, compiled here):
the real runner process, the real caller, every function the runner binds, the parameter
structs and the buffers, on any machine with a C compiler. ERiC itself runs only on x86_64
(phase-12.md D688); this proves the binding before the first run on the VM."""

import base64
import glob
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from hausbuch.elster import process, runner, spike

HID = "987654"
CC = shutil.which("cc") or shutil.which("gcc")
pytestmark = pytest.mark.skipif(CC is None, reason="needs a C compiler for the stand-in library")


def _compile(home: Path, *defines: str) -> Path:
    home.mkdir()
    source = Path(__file__).with_name("mock_ericapi.c")
    subprocess.run(
        [CC, "-shared", "-fPIC", "-O0", *defines, "-o", str(home / "libericapi.so"), str(source)],
        check=True,
        capture_output=True,
        timeout=120,
    )
    return home


@pytest.fixture(scope="module")
def mock_home(tmp_path_factory):
    return _compile(tmp_path_factory.mktemp("eric") / "lib")


@pytest.fixture
def run(mock_home, monkeypatch):
    monkeypatch.setattr(process, "available", lambda environ=os.environ: True)
    environ = {"PATH": os.environ["PATH"], process.ERIC_HOME_ENV: str(mock_home)}

    def call(request, **values):
        return process.run(request, timeout_s=60, environ={**environ, **values})

    return call


def _validate(case="joint-base", **values):
    request = {
        "kind": "validate",
        "data_type_version": "ESt_2026",
        "xml": spike.build(case, hersteller_id=HID),
        "release_date_check": False,
    }
    request.update(values)
    return request


def _send(certificate, pin="123456", **values):
    request = {
        "kind": "send",
        "data_type_version": "ESt_2025",
        "xml": spike.build("joint-base", hersteller_id=HID, year=2025),
        "certificate": certificate,
        "pin": pin,
        "print": True,
    }
    request.update(values)
    return request


def test_a_validation_goes_through_every_bound_function(run):
    result = run(_validate())
    assert result.ok, result.answer
    answer = result.answer
    assert answer["code"] == 0 and answer["code_name"] == "ERIC_OK"
    assert answer["code_text"] == "Verarbeitung fehlerfrei."
    assert answer["eric_version"] == "mock-1.0"
    assert answer["stage"] == "process" and answer["messages"] == []
    assert answer["seconds_process"] >= 0 and result.peak_mb is not None


def test_the_libraries_stdout_does_not_spoil_the_answer(run):
    # mock_ericapi.c prints to stdout in EricInitialisiere; the answer still parses.
    assert run(_validate()).answer["v"] == 1


def test_a_refused_validation_returns_the_messages_by_field(run):
    result = run(_validate("broken"))
    assert not result.ok and result.error == "elster.eric_error"
    assert result.code == runner.ERIC_GLOBAL_PRUEF_FEHLER
    assert result.answer["code_text"] == f"Mock-Fehler {runner.ERIC_GLOBAL_PRUEF_FEHLER}"
    [message] = result.answer["messages"]
    assert message["field"] == "StNr" and message["id"] == "100000013"


def test_a_preview_prints_a_pdf(run):
    result = run(_validate(print=True))
    assert result.ok and result.pdfs["eric.pdf"].startswith(b"%PDF")


def test_the_release_date_rule_is_on_unless_switched_off(run):
    # The mock refuses a call with both or neither of the two validate flags.
    assert run(_validate(release_date_check=True)).ok
    assert run(_validate(release_date_check=False)).ok


def test_a_test_send_with_a_certificate_file(run, tmp_path):
    certificate = tmp_path / "test.pfx"
    certificate.write_bytes(b"pfx")
    result = run(_send({"path": str(certificate)}))
    assert result.ok, result.answer
    assert result.answer["transfer_ticket"] == "mockticket"
    assert result.answer["server_codes"] == [{"code": "0", "text": "angenommen"}]
    assert result.pdfs["eric.pdf"].startswith(b"%PDF")


def test_a_test_send_with_the_certificate_as_bytes_leaves_no_file(run):
    before = set(glob.glob("/dev/shm/hausbuch-cert-*")) | set(glob.glob("/tmp/hausbuch-cert-*"))
    pfx = base64.b64encode(b"pfx").decode()
    result = run(_send({"pfx_b64": pfx}))
    assert result.ok, result.answer
    after = set(glob.glob("/dev/shm/hausbuch-cert-*")) | set(glob.glob("/tmp/hausbuch-cert-*"))
    assert after == before


def test_a_wrong_pin_is_erics_error(run, tmp_path):
    certificate = tmp_path / "test.pfx"
    certificate.write_bytes(b"pfx")
    result = run(_send({"path": str(certificate)}, pin="000000"))
    assert not result.ok and result.answer["stage"] == "process"
    assert "000000" not in str(result.answer)


def test_a_certificate_that_cannot_be_opened_stops_at_its_stage(run, tmp_path):
    result = run(_send({"path": str(tmp_path / "missing.pfx")}))
    assert result.error == "elster.certificate" and result.answer["stage"] == "certificate"


def test_erics_log_is_deleted_with_the_call_unless_a_log_dir_is_kept(run, tmp_path):
    kept = tmp_path / "eric-logs"
    kept.mkdir()
    assert run(_validate(), **{process.ERIC_LOG_DIR_ENV: str(kept)}).ok
    assert (kept / "eric.log").read_text().startswith("mock eric.log")


def test_a_missing_symbol_answers_runner_failed_with_a_traceback(monkeypatch, tmp_path):
    home = _compile(tmp_path / "lib", "-DMOCK_WITHOUT_VERSION")
    monkeypatch.setattr(process, "available", lambda environ=os.environ: True)
    environ = {"PATH": os.environ["PATH"], process.ERIC_HOME_ENV: str(home)}
    result = process.run(_validate(), timeout_s=60, environ=environ)
    assert result.error == "elster.runner_failed" and result.answer["detail"] == "AttributeError"
    assert "EricVersion" in result.stderr_tail


def _cert_check(certificate, pin="123456"):
    return {"kind": "cert_check", "certificate": certificate, "pin": pin}


def test_a_certificate_check_reads_the_expiry_and_the_holder(run, monkeypatch):
    pfx = base64.b64encode(b"pfx").decode()
    made: list[str] = []
    real_mkdtemp = tempfile.mkdtemp

    def recording_mkdtemp(*args, **kwargs):
        path = real_mkdtemp(*args, **kwargs)
        made.append(path)
        return path

    # Only the folders this call made: parallel workers make their own at the same time.
    monkeypatch.setattr(process.tempfile, "mkdtemp", recording_mkdtemp)
    result = run(_cert_check({"pfx_b64": pfx}))
    assert result.ok, result.answer
    assert result.answer["certificate"] == {
        "valid_until": "2029-08-17",
        "issued_on": "2026-08-17",
        "id_kind": "Identifikationsnummer",
        "registrant": "Person",
        "token": "Software",
        "test": True,
    }
    assert "1000872896" not in str(result.answer)  # the subject's CN, the account's id
    assert any(path.startswith("/dev/shm/hausbuch-secret-") for path in made)
    assert not [path for path in made if os.path.exists(path)]  # nothing it made is left


def test_a_certificate_check_with_a_wrong_pin_stops_at_the_certificate(run):
    pfx = base64.b64encode(b"pfx").decode()
    result = run(_cert_check({"pfx_b64": pfx}, pin="000000"))
    assert result.error == "elster.certificate" and result.answer["stage"] == "certificate"
    assert result.code == runner.ERIC_CRYPT_E_PIN_WRONG and result.answer["certificate"] is None
    assert "000000" not in str(result.answer)


def test_a_send_returns_the_servers_answer_as_a_file(run, tmp_path):
    certificate = tmp_path / "test.pfx"
    certificate.write_bytes(b"pfx")
    result = run(_send({"path": str(certificate)}))
    assert result.ok and result.answer["files"] == [runner.SERVER_ANSWER_FILE]
    assert b"mockticket" in result.files[runner.SERVER_ANSWER_FILE]


# --- The Belegabruf (step 4) -------------------------------------------------------------------


def _belegabruf(certificate, kind, data_type, payload, pin="123456"):
    from hausbuch.elster import brm

    return {
        "kind": kind,
        "data_type_version": brm.data_type_version(data_type),
        "xml": brm.document(data_type, payload, hersteller_id=HID, supplier="Test", test=True),
        "certificate": certificate,
        "pin": pin,
    }


def test_a_permission_returns_the_application_without_the_letters_code(run, tmp_path):
    from datetime import date

    from hausbuch.elster import brm

    cert = tmp_path / "c.pfx"
    cert.write_bytes(b"cert")
    payload = brm.antrag(
        idnr="99999999999", birth_date=date(1990, 1, 2), email=None, reference=None
    )
    result = run(_belegabruf({"path": str(cert)}, "permission", "SpezRechtAntrag", payload))
    out = result.answer
    assert out["ok"] and out["transfer_ticket"] == "mockticket"
    assert [(p["antrag_id"], p["status"]) for p in out["permissions"]] == [("mockantrag1", "offen")]
    assert "MOCK-CODE" not in json.dumps(out) and result.files == {}


def test_a_fetch_asks_fetches_and_decodes_every_certificate(run, tmp_path):
    from hausbuch.elster import brm

    cert = tmp_path / "c.pfx"
    cert.write_bytes(b"cert")
    payload = brm.anfrage(idnr="99999999999", tax_year=2026)
    result = run(_belegabruf({"path": str(cert)}, "fetch", "ElsterVaStDaten", payload))
    out = result.answer
    assert out["ok"], out
    assert [(b["file"], b["id"], b["type"]) for b in out["belege"]] == [
        ("beleg-1.xml", "mockbelegA", "VaSt_LStB"),
        ("beleg-2.xml", "mockbelegB", "VaSt_Pers2"),
    ]
    assert b"Mock GmbH" in result.files["beleg-1.xml"]
    assert b"<Religion>rk</Religion>" in result.files["beleg-2.xml"]


def test_a_fetch_with_a_wrong_pin_stops_at_the_decode(run, tmp_path, monkeypatch):
    # The mock's signed send accepts any PIN on the handle; the decode checks it.
    from hausbuch.elster import brm

    cert = tmp_path / "c.pfx"
    cert.write_bytes(b"cert")
    payload = brm.anfrage(idnr="99999999999", tax_year=2026)
    out = run(
        _belegabruf({"path": str(cert)}, "fetch", "ElsterVaStDaten", payload, "000000")
    ).answer
    assert not out["ok"] and out["stage"] in ("process", "decode") and out["belege"] == []
