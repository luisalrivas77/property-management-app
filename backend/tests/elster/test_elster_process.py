"""The caller of the ERiC runner (phase-12.md §5, D688): one child process per call, a timeout
that kills it, the peak memory, `elster.unavailable` without the library. The child is the
fake runner (`python -I -m hausbuch.elster.fake`), so every path is a real process."""

import base64
import os
import tempfile

import pytest

from hausbuch.elster import fake, process, runner, spike

HID = "987654"


def _validate(case: str = "joint-base", **values) -> dict:
    request = {
        "kind": "validate",
        "data_type_version": "ESt_2026",
        "xml": spike.build(case, hersteller_id=HID),
    }
    request.update(values)
    return request


def _run(request, **kwargs):
    kwargs.setdefault("timeout_s", 60)
    return process.run(request, module=process.FAKE_MODULE, **kwargs)


@pytest.fixture
def private_tmp(tmp_path, monkeypatch):
    """The call's working directory lands here, so a test can see it was deleted."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    return tmp_path


def test_a_valid_case_is_accepted_through_a_child_process(private_tmp):
    result = _run(_validate())
    assert result.ok and result.error is None and result.code == runner.ERIC_OK
    assert result.answer["eric_version"] == fake.FAKE_VERSION
    assert result.peak_mb is not None and result.seconds > 0
    assert list(private_tmp.iterdir()) == []  # the working directory is gone


def test_a_broken_case_comes_back_with_messages_by_field():
    result = _run(_validate("broken"))
    assert not result.ok and result.error == "elster.eric_error"
    assert result.code == runner.ERIC_GLOBAL_PRUEF_FEHLER
    assert [m["field"] for m in result.answer["messages"]] == ["StNr"]


def test_the_blocked_sample_hersteller_id_is_refused_as_eric_does():
    request = _validate(xml=spike.build("joint-base", hersteller_id=fake.SAMPLE_HERSTELLER_ID))
    assert _run(request).code == runner.ERIC_IO_TESTHERSTELLERID_GESPERRT


def test_a_send_without_the_test_mark_never_leaves_the_child():
    xml = spike.build("joint-base", hersteller_id=HID).replace(
        "<Testmerker>700000004</Testmerker>", ""
    )
    request = {
        "kind": "send",
        "data_type_version": "ESt_2026",
        "xml": xml,
        "certificate": {"path": "/x.pfx"},
        "pin": "123456",
    }
    result = _run(request)
    assert result.error == "elster.live_refused" and result.answer["transfer_ticket"] is None


def test_a_test_send_returns_the_ticket_and_the_printed_pdf(private_tmp):
    request = {
        "kind": "send",
        "data_type_version": "ESt_2026",
        "xml": spike.build("joint-base", hersteller_id=HID),
        "certificate": {"path": "/x.pfx"},
        "pin": "123456",
        "print": True,
    }
    result = _run(request)
    assert result.ok and result.answer["transfer_ticket"].startswith("fake")
    assert list(result.pdfs) == ["eric.pdf"] and result.pdfs["eric.pdf"].startswith(b"%PDF")
    assert list(private_tmp.iterdir()) == []


def test_a_child_that_hangs_is_killed_at_the_timeout(private_tmp):
    result = _run(_validate(), timeout_s=2, child_env={fake.FAKE_ENV: "hang"})
    assert result.error == process.TIMEOUT and result.answer is None
    assert 2 <= result.seconds < 30
    assert result.exit_code is not None and result.exit_code < 0  # killed by a signal
    assert list(private_tmp.iterdir()) == []


def test_a_child_that_dies_without_an_answer_is_a_crash():
    result = _run(_validate(), child_env={fake.FAKE_ENV: "crash"})
    assert result.error == process.CRASHED and result.exit_code == 3 and not result.ok


def test_an_answer_that_is_not_json_is_a_bad_answer():
    result = _run(_validate(), child_env={fake.FAKE_ENV: "garbage"})
    assert result.error == process.BAD_ANSWER and result.answer is None


def test_the_childs_peak_memory_is_measured():
    result = _run(_validate(), child_env={fake.FAKE_ENV: "memory:80"})
    assert result.ok
    assert result.peak_mb is not None and result.peak_mb >= 80


def test_the_child_gets_none_of_the_apps_environment():
    environ = {
        "PATH": os.environ["PATH"],
        "HAUSBUCH_SESSION_KEY": "secret",
        "HAUSBUCH_DATABASE_URL": "postgresql://x",
        "HAUSBUCH_ELSTER_HERSTELLER_ID": HID,
    }
    result = _run(_validate(), environ=environ, child_env={fake.FAKE_ENV: "env"})
    assert set(result.answer["env"]) <= {"PATH", "LANG", "LC_ALL", fake.FAKE_ENV}


def test_without_the_library_nothing_is_started(tmp_path, monkeypatch):
    def no_child(*args, **kwargs):
        raise AssertionError("a child process was started")

    monkeypatch.setattr(process.subprocess, "Popen", no_child)
    environ = {process.ERIC_HOME_ENV: str(tmp_path)}
    assert not process.available(environ)
    result = process.run(_validate(), timeout_s=5, environ=environ)
    assert result.error == process.UNAVAILABLE and not result.ok


def test_on_another_architecture_the_library_is_unavailable(tmp_path, monkeypatch):
    (tmp_path / "libericapi.so").write_bytes(b"")
    environ = {process.ERIC_HOME_ENV: str(tmp_path)}
    monkeypatch.setattr(process.platform, "machine", lambda: "aarch64")
    assert not process.available(environ)
    monkeypatch.setattr(process.platform, "machine", lambda: "x86_64")
    assert process.available(environ)


def test_the_in_process_fake_records_requests_and_follows_a_script():
    scripted = process.RunResult(answer=None, error=process.TIMEOUT, seconds=1.0, peak_mb=None)
    runner_ = fake.FakeRunner([scripted])
    assert runner_(_validate(), timeout_s=5) is scripted
    computed = runner_(_validate("broken"), timeout_s=5)
    assert computed.code == runner.ERIC_GLOBAL_PRUEF_FEHLER
    assert [r["kind"] for r in runner_.requests] == ["validate", "validate"]


def test_a_certificate_check_through_the_fake_reads_a_synthetic_certificate(private_tmp):
    pfx = fake.certificate("pin-fixture-1", valid_until="2028-03-31", id_kind="Steuernummer")
    request = {
        "kind": "cert_check",
        "certificate": {"pfx_b64": base64.b64encode(pfx).decode()},
        "pin": "pin-fixture-1",
    }
    result = _run(request)
    assert result.ok, result.answer
    assert result.answer["certificate"]["valid_until"] == "2028-03-31"
    assert result.answer["certificate"]["id_kind"] == "Steuernummer"
    wrong = _run({**request, "pin": "pin-fixture-2"})
    assert wrong.error == "elster.certificate" and wrong.code == runner.ERIC_CRYPT_E_PIN_WRONG
    assert "pin-fixture" not in str(wrong.answer)
    assert list(private_tmp.iterdir()) == []


def test_the_secret_dir_is_removed_after_a_child_killed_at_the_timeout(monkeypatch):
    made = []
    real = tempfile.mkdtemp

    def mkdtemp(*args, **kwargs):
        path = real(*args, **kwargs)
        made.append(path)
        return path

    monkeypatch.setattr(process.tempfile, "mkdtemp", mkdtemp)
    pfx = base64.b64encode(fake.certificate("pin-fixture-1")).decode()
    request = {"kind": "cert_check", "certificate": {"pfx_b64": pfx}, "pin": "pin-fixture-1"}
    result = _run(request, timeout_s=2, child_env={fake.FAKE_ENV: "hang"})
    assert result.error == process.TIMEOUT
    assert len(made) == 2 and not any(os.path.exists(p) for p in made)


def test_the_installed_release_is_read_from_the_images_manifest(tmp_path):
    (tmp_path / "lib").mkdir()
    environ = {process.ERIC_HOME_ENV: str(tmp_path / "lib")}
    assert process.installed_version(environ) is None
    (tmp_path / "MANIFEST").write_text("ERiC 45.2.6.0, packed 2026-12-14T10:00:00Z from x\n")
    assert process.installed_version(environ) == "45.2.6.0"
    (tmp_path / "MANIFEST").write_text("something else\n")
    assert process.installed_version(environ) is None


def test_a_fake_send_returns_the_servers_answer_file():
    request = {
        "kind": "send",
        "data_type_version": "ESt_2026",
        "xml": spike.build("joint-base", hersteller_id=HID),
        "certificate": {"path": "/x.pfx"},
        "pin": "123456",
    }
    result = fake.FakeRunner()(request)
    assert result.ok and b"TransferTicket" in result.files[runner.SERVER_ANSWER_FILE]


def test_without_dev_shm_a_call_with_a_certificate_is_refused(private_tmp, monkeypatch):
    """Review of 15 Dec 2026: no disk folder for the certificate; no child process starts."""
    monkeypatch.setattr(process, "_memory_dir", lambda: None)
    monkeypatch.setattr(process.subprocess, "Popen", None)  # a child would fail loudly
    pfx = base64.b64encode(fake.certificate("pin-fixture-1")).decode()
    request = {"kind": "cert_check", "certificate": {"pfx_b64": pfx}, "pin": "pin-fixture-1"}
    result = _run(request)
    assert result.error == process.MEMORY_DIR_MISSING and result.answer is None
    assert list(private_tmp.iterdir()) == []
