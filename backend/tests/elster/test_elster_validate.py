"""Phase 12 step 2: `hausbuch elster-validate` (docs/phases/phase-12.md §15), through the fake
runner: a synthetic household built, rendered and validated; PASS or FAIL, the to-dos and
ERiC's messages by field id and rule; ERiC's text only for synthetic households (D706), never
for a workspace's own return; never the Hersteller-ID."""

import functools
import os

import pytest

from hausbuch import cli
from hausbuch.elster import households, process, runner
from hausbuch.elster.fake import FakeRunner
from hausbuch.elster.process import RunResult

HID = "40404"
PERSONAL = ("Ada", "Muster", "Musterweg", "Bo ", "DE89")


@pytest.fixture
def environ(monkeypatch, tmp_path):
    monkeypatch.setattr(process, "available", lambda environ=os.environ: True)
    monkeypatch.setattr(process, "run", functools.partial(process.run, module=process.FAKE_MODULE))
    return {
        "PATH": os.environ["PATH"],
        "HAUSBUCH_ELSTER_HERSTELLER_ID": HID,
        process.ERIC_HOME_ENV: str(tmp_path / "lib"),
    }


def _private(out: str) -> list[str]:
    numbers = [n for n in households.TEST_NUMBERS.values() if n in out]
    return numbers + [p for p in (HID, *PERSONAL) if p in out]


def test_every_household_builds_and_passes(environ, capsys):
    code = cli.main(["elster-validate", "--fixture", "all"], environ=environ)
    out = capsys.readouterr().out
    assert code == cli.EXIT_OK, out
    lines = out.splitlines()
    for name in households.names():
        assert any(line.startswith(f"{name} 2026 validate: PASS") for line in lines), out
    assert _private(out) == []


def _refusal_with_text():
    message = {
        "kind": "error",
        "field": "E0100401",
        "id": "1",
        "rule": "100700068",
        "form_index": 1,
        "line": None,
        "multi_index": None,
        "text": "IdNr 99999999999 von Echt Person ist ungültig",
    }
    return runner.answer(
        "validate",
        ok=False,
        error="elster.eric_error",
        stage="process",
        code=runner.ERIC_GLOBAL_PRUEF_FEHLER,
        code_text="Fehler",
        eric_version="fake",
        messages=[message],
    )


def test_a_workspace_run_never_prints_erics_text(environ, monkeypatch, capsys):
    """A workspace's own return: ERiC's text may quote its values, so only the field id, the
    rule number and the form's place are printed (D706 keeps the text to synthetic data)."""
    from hausbuch.elster import builder
    from hausbuch.rules.tax import registry

    built = builder.build(
        households.household("joint_two_employees_one_flat"), registry.elster_mapping(2026)
    )
    monkeypatch.setattr(cli, "_elster_workspace_build", lambda *a, **k: built)
    fake = FakeRunner(
        [
            RunResult(
                answer=_refusal_with_text(), error="elster.eric_error", seconds=0.1, peak_mb=None
            )
        ]
    )
    monkeypatch.setattr(process, "run", fake)
    cli.main(
        ["elster-validate", "--workspace", "00000000-0000-4000-8000-000000000001"], environ=environ
    )
    out = capsys.readouterr().out
    assert "field=E0100401 id=1 rule=100700068 form=1" in out
    assert "ungültig" not in out and "Echt" not in out and "text:" not in out


def test_a_workspace_run_refuses_the_header_probe(environ, capsys):
    args = ["elster-validate", "--workspace", "00000000-0000-4000-8000-000000000001"]
    assert cli.main([*args, "--probe-header"], environ=environ) == cli.EXIT_ERROR
    assert "synthetic household only" in capsys.readouterr().err


def test_eric_messages_print_by_field_and_rule_with_text_for_a_fixture(
    environ, monkeypatch, capsys
):
    """A synthetic household holds invented data only: ERiC's text is printed beside the field
    id and the rule (D706), so a VM run explains itself; the Hersteller-ID never."""
    message = {
        "kind": "error",
        "field": "E0100401",
        "id": "1",
        "rule": "100700068",
        "form_index": 1,
        "line": None,
        "multi_index": None,
        "text": f"IdNr {households.TEST_NUMBERS['{IDNR_A}']} von Ada Muster ist ungültig",
    }
    refused = runner.answer(
        "validate",
        ok=False,
        error="elster.eric_error",
        stage="process",
        code=runner.ERIC_GLOBAL_PRUEF_FEHLER,
        code_text="Fehler",
        eric_version="fake",
        messages=[message],
    )
    fake = FakeRunner(
        [RunResult(answer=refused, error="elster.eric_error", seconds=0.1, peak_mb=None)]
    )
    monkeypatch.setattr(process, "run", fake)
    code = cli.main(
        ["elster-validate", "--fixture", "joint_two_employees_one_flat"], environ=environ
    )
    out = capsys.readouterr().out
    assert code == cli.EXIT_ERROR
    assert "validate: FAIL" in out
    assert "field=E0100401 id=1 rule=100700068 form=1" in out
    assert "    text: IdNr " in out and "ungültig" in out and HID not in out
    assert fake.requests[0]["kind"] == "validate" and fake.requests[0]["print"] is False


def test_a_gap_fails_the_return_and_names_its_field(environ, monkeypatch, capsys):
    real = households.household

    def without_idnr(name, *, hersteller_id=None):
        inputs = real(name, hersteller_id=hersteller_id)
        b = inputs.owners[1]
        owner = b.model_copy(update={"identity": b.identity.model_copy(update={"idnr": None})})
        return inputs.model_copy(update={"owners": [inputs.owners[0], owner]})

    monkeypatch.setattr(households, "household", without_idnr)
    code = cli.main(
        ["elster-validate", "--fixture", "joint_two_employees_one_flat"], environ=environ
    )
    out = capsys.readouterr().out
    assert code == cli.EXIT_ERROR
    assert "to-do: elster.gap field=owner.idnr form=Vorsatz key=vorsatz.idnr person=B" in out
    assert "validate: FAIL" in out and _private(out) == []


def test_without_a_source_the_command_refuses(environ, capsys):
    with pytest.raises(SystemExit):
        cli.main(["elster-validate", "--fixture", "nobody"], environ=environ)
    assert cli.main(["elster-validate"], environ=environ) == cli.EXIT_ERROR


def test_without_the_library_the_command_says_so(tmp_path, capsys):
    environ = {"PATH": os.environ["PATH"], process.ERIC_HOME_ENV: str(tmp_path)}
    assert cli.main(["elster-validate", "--fixture", "all"], environ=environ) == cli.EXIT_ERROR
    assert "elster.unavailable" in capsys.readouterr().out


def test_a_refusal_of_the_apps_own_code_prints_its_type_never_its_text(
    environ, monkeypatch, capsys
):
    """pydantic quotes the refused input (here an IdNr and a name): only the type is printed."""
    from hausbuch.schemas.elster import OwnerIdentity

    def refused(name, *, hersteller_id=None):
        OwnerIdentity.model_validate({"idnr": "Ada Muster 0123", "first_name": "Ada"})

    monkeypatch.setattr(households, "household", refused)
    code = cli.main(["elster-validate", "--fixture", "one_owner_no_pay"], environ=environ)
    out = capsys.readouterr().out
    assert code == cli.EXIT_ERROR
    assert "FAIL — not built (ValidationError" in out
    assert _private(out) == [] and "0123" not in out


def test_a_rules_verdict_is_printed_for_each_return(environ, monkeypatch, capsys):
    """D705 (10): `--rule 1073` prints that rule's verdict (church tax rows against their sum)
    per return: FAIL when one of ERiC's messages names it, else pass."""
    message = {"kind": "error", "field": "E0107601", "id": "1", "rule": "1073", "text": "x"}
    refused = runner.answer(
        "validate",
        ok=False,
        error="elster.eric_error",
        stage="process",
        code=runner.ERIC_GLOBAL_PRUEF_FEHLER,
        code_text="Fehler",
        eric_version="fake",
        messages=[message],
    )
    fake = FakeRunner(
        [
            RunResult(answer=refused, error="elster.eric_error", seconds=0.1, peak_mb=None),
            RunResult(
                answer=runner.answer("validate", ok=True), error=None, seconds=0.1, peak_mb=None
            ),
        ]
    )
    monkeypatch.setattr(process, "run", fake)
    for name in ("joint_two_employees_one_flat", "two_church_tax_payers"):
        cli.main(["elster-validate", "--fixture", name, "--rule", "1073"], environ=environ)
    out = capsys.readouterr().out
    assert "joint_two_employees_one_flat 2026 rule 1073: FAIL" in out
    assert "two_church_tax_payers 2026 rule 1073: pass" in out


def test_a_rule_is_not_checked_when_eric_refused_before_its_check(environ, monkeypatch, capsys):
    """A refusal that is not ERiC's plausibility error says nothing about the rule."""
    refused = runner.answer(
        "validate",
        ok=False,
        error="elster.eric_error",
        stage="process",
        code=runner.ERIC_IO_TESTHERSTELLERID_GESPERRT,
        code_text="Fehler",
        eric_version="fake",
        messages=[],
    )
    fake = FakeRunner(
        [RunResult(answer=refused, error="elster.eric_error", seconds=0.1, peak_mb=None)]
    )
    monkeypatch.setattr(process, "run", fake)
    cli.main(
        ["elster-validate", "--fixture", "two_church_tax_payers", "--rule", "1073"],
        environ=environ,
    )
    assert "two_church_tax_payers 2026 rule 1073: not checked" in capsys.readouterr().out


def test_the_header_probe_validates_each_variant_of_a_fixture(environ, monkeypatch, capsys):
    """D706 (2): the probe sends the same XML six more times, each with a header difference
    to the step-1 spike undone, and prints each answer with its text."""
    ok = RunResult(answer=runner.answer("validate", ok=True), error=None, seconds=0.1, peak_mb=None)
    fake = FakeRunner([ok] * 7)
    monkeypatch.setattr(process, "run", fake)
    cli.main(
        ["elster-validate", "--fixture", "joint_two_employees_one_flat", "--probe-header"],
        environ=environ,
    )
    out = capsys.readouterr().out
    sent = [r["xml"] for r in fake.requests]
    assert len(sent) == 7 and "<ID>" in sent[0] and "<Bescheid>1</Bescheid>" in sent[0]
    assert "<Bescheid>2</Bescheid>" in sent[1] and "ArtRueckuebermittlung" not in sent[1]
    assert sent[2].count("<ArtRueckuebermittlung>") == 1
    assert "<Bescheid>1</Bescheid><ArtRueckuebermittlung>INTERNET<" in sent[2]
    assert "<ID>" not in sent[3] and "<IDEhefrau>" not in sent[3]
    assert "<Copyright>Hausbuch</Copyright>" in sent[4]
    assert "<DatenLieferant>Hausbuch Spike</DatenLieferant>" in sent[5]
    assert "<ID>" not in sent[6] and "<Copyright>Hausbuch</Copyright>" in sent[6]
    variants = ("bescheid_2", "bescheid_1_internet", "without_idnrs", "spike_copyright")
    for variant in (*variants, "spike_sender", "all_three"):
        assert f"probe {variant}: accepted" in out
    xsd = os.environ.get("HAUSBUCH_TEST_E10_XSD")  # the E10 2026 schema, where extracted
    if xsd:
        from lxml import etree

        schema = etree.XMLSchema(etree.parse(xsd))
        tag = "{http://finkonsens.de/elster/elstererklaerung/est/e10/v2026}E10"
        for x in sent:
            assert schema.validate(next(etree.fromstring(x.encode()).iter(tag)))


def test_erics_text_never_shows_the_hersteller_id(environ, monkeypatch, capsys):
    answer = runner.answer(
        "validate",
        ok=False,
        error="elster.eric_error",
        stage="process",
        code=runner.ERIC_GLOBAL_PRUEF_FEHLER,
        code_text="Fehler",
        eric_version="fake",
        messages=[{"kind": "error", "field": None, "id": "10150", "text": f"Hersteller {HID}"}],
    )
    fake = FakeRunner(
        [RunResult(answer=answer, error="elster.eric_error", seconds=0.1, peak_mb=None)]
    )
    monkeypatch.setattr(process, "run", fake)
    cli.main(["elster-validate", "--fixture", "one_owner_no_pay"], environ=environ)
    out = capsys.readouterr().out
    assert "text: Hersteller <HERSTELLER-ID>" in out and HID not in out
