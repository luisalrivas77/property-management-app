"""The spike's synthetic returns and the `hausbuch elster-spike` command (phase-12.md §15
item 1). The real library never runs here; the command is driven through the fake runner."""

import functools
import os
import xml.etree.ElementTree as ET

import pytest

from hausbuch import cli
from hausbuch.elster import process, runner, spike

HID = "987654"
E10 = "{http://finkonsens.de/elster/elstererklaerung/est/e10/v%d}"


@pytest.mark.parametrize("year", spike.SPIKE_YEARS)
@pytest.mark.parametrize("case", ["joint-base", "joint-v", "broken"])
def test_each_case_is_a_test_return_of_its_year(case, year):
    xml = spike.build(case, hersteller_id=HID, year=year)
    header = runner.transfer_header(xml.encode())
    assert header["Testmerker"] == spike.TEST_MARK and header["HerstellerID"] == HID
    root = ET.fromstring(xml.encode())
    e10 = root.find(f".//{E10 % year}E10")
    assert e10 is not None and e10.get("version") == str(year)
    assert e10.find(f"{E10 % year}Vorsatz/{E10 % year}Zeitraum").text == str(year)
    persons = e10.find(f"{E10 % year}ESt1A/{E10 % year}Allg")
    assert persons.find(f"{E10 % year}Vlg_Art/{E10 % year}E0101201").text == "X"  # joint
    has_v = e10.find(f"{E10 % year}V") is not None
    assert has_v == (case == "joint-v")
    tax_number = e10.find(f"{E10 % year}Vorsatz/{E10 % year}StNr").text
    assert len(tax_number) == (12 if case == "broken" else 13)
    # Q-O426 as answered: the assessment's data come back electronically
    notice = e10.find(f"{E10 % year}Vorsatz/{E10 % year}Rueckuebermittlung/{E10 % year}Bescheid")
    assert notice.text == "1"


def test_the_hersteller_id_must_be_digits():
    with pytest.raises(ValueError):
        spike.build("joint-base", hersteller_id="12<x>")
    with pytest.raises(ValueError):
        spike.build("joint-base", hersteller_id=HID, year=2024)


def test_the_elster_sample_is_read_from_the_eric_image_with_our_id(tmp_path):
    home = tmp_path / "lib"
    home.mkdir()
    (tmp_path / "samples").mkdir()
    (tmp_path / "samples" / "est_e10_2026.xml").write_text(
        "<Elster><HerstellerID>74931<!-- replace --></HerstellerID></Elster>", encoding="utf-8"
    )
    xml = spike.build("elster-sample", hersteller_id=HID, eric_home=str(home))
    assert f"<HerstellerID>{HID}</HerstellerID>" in xml and "74931" not in xml
    with pytest.raises(spike.CaseUnavailable):
        spike.build("elster-sample", hersteller_id=HID, year=2025, eric_home=str(home))


# --- the command ------------------------------------------------------------------------------


@pytest.fixture
def through_fake(monkeypatch, tmp_path):
    """The command as on the VM, with the fake runner as its child process."""
    monkeypatch.setattr(process, "available", lambda environ=os.environ: True)
    monkeypatch.setattr(process, "run", functools.partial(process.run, module=process.FAKE_MODULE))
    return {
        "PATH": os.environ["PATH"],
        "HAUSBUCH_ELSTER_HERSTELLER_ID": HID,
        process.ERIC_HOME_ENV: str(tmp_path / "lib"),
    }


def test_validate_all_meets_every_expectation_and_never_prints_the_id(through_fake, capsys):
    code = cli.main(["elster-spike", "validate", "--case", "all"], environ=through_fake)
    out = capsys.readouterr().out
    assert code == cli.EXIT_OK
    lines = out.splitlines()
    assert any(line.startswith("joint-base 2026 validate") and "PASS" in line for line in lines)
    assert any(line.startswith("joint-v 2026") and "PASS" in line for line in lines)
    broken = next(line for line in lines if line.startswith("broken 2026"))
    assert "PASS" in broken and "refused" in broken and "610001002" in broken
    assert any(line.startswith("elster-sample 2026: skipped") for line in lines)
    assert "without the release-date rule" in out
    assert HID not in out
    assert "StNr" not in out  # messages by field only with --messages


def test_messages_are_printed_only_when_asked(through_fake, capsys):
    cli.main(["elster-spike", "validate", "--case", "broken", "--messages"], environ=through_fake)
    out = capsys.readouterr().out
    assert "field=StNr" in out


def test_a_test_send_prints_the_ticket_and_keeps_the_pdf_on_request(through_fake, capsys, tmp_path):
    pdf_dir = tmp_path / "pdfs"
    pdf_dir.mkdir()
    argv = ["elster-spike", "send-test", "--year", "2025", "--pdf-out", str(pdf_dir)]
    assert cli.main(argv, environ=through_fake) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "joint-base 2025 send-test: PASS" in out and "transfer ticket fake" in out
    assert (pdf_dir / "joint-base-2025-eric.pdf").read_bytes().startswith(b"%PDF")


def test_an_unexpected_outcome_fails_the_command(through_fake, monkeypatch, capsys):
    monkeypatch.setattr(
        spike, "CASES", {**spike.CASES, "broken": spike.SpikeCase("broken", "", True)}
    )
    assert cli.main(["elster-spike", "validate", "--case", "broken"], environ=through_fake) == 1
    assert "FAIL" in capsys.readouterr().out


def test_without_the_library_the_command_says_so(tmp_path, capsys):
    environ = {"HAUSBUCH_ELSTER_HERSTELLER_ID": HID, process.ERIC_HOME_ENV: str(tmp_path)}
    assert cli.main(["elster-spike", "validate"], environ=environ) == cli.EXIT_ERROR
    assert "elster.unavailable" in capsys.readouterr().out


def test_without_a_hersteller_id_the_command_refuses(through_fake, capsys):
    environ = {k: v for k, v in through_fake.items() if k != "HAUSBUCH_ELSTER_HERSTELLER_ID"}
    assert cli.main(["elster-spike", "validate"], environ=environ) == cli.EXIT_ERROR
    assert "HAUSBUCH_ELSTER_HERSTELLER_ID" in capsys.readouterr().err


def test_a_refusal_counts_only_when_eric_itself_refused(monkeypatch, tmp_path, capsys):
    # The real runner with no library: `broken` must not pass because nothing loaded.
    monkeypatch.setattr(process, "available", lambda environ=os.environ: True)
    environ = {
        "PATH": os.environ["PATH"],
        "HAUSBUCH_ELSTER_HERSTELLER_ID": HID,
        process.ERIC_HOME_ENV: str(tmp_path),
    }
    argv = ["elster-spike", "validate", "--case", "broken", "--messages"]
    assert cli.main(argv, environ=environ) == cli.EXIT_ERROR
    out = capsys.readouterr().out
    assert "FAIL" in out and "elster.unavailable" in out and "stopped at stage load" in out
