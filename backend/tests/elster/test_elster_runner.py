"""The ERiC runner's JSON contract without the library (phase-12.md §5, D688, D689): the request
checks, the test-mark guard, the parsing of ERiC's and the server's answers, and the runner's
own main as a child process on a machine without ERiC."""

import base64
import json
import os
import subprocess
import sys

import pytest

from hausbuch.elster import runner, spike

HID = "987654"


def _request(tmp_path, **overrides):
    raw = {
        "v": 1,
        "kind": "validate",
        "data_type_version": "ESt_2026",
        "xml": spike.build("joint-base", hersteller_id=HID),
        "work_dir": str(tmp_path),
    }
    raw.update(overrides)
    return raw


def _send(tmp_path, **overrides):
    values = {"kind": "send", "certificate": {"path": "/opt/eric/test/x.pfx"}, "pin": "123456"}
    values.update(overrides)
    return _request(tmp_path, **values)


def test_a_validate_request_is_parsed_with_its_defaults(tmp_path):
    request = runner.parse_request(_request(tmp_path))
    assert request.kind == "validate"
    assert request.eric_home == runner.DEFAULT_ERIC_HOME
    assert request.log_dir == str(tmp_path)
    assert request.flags == runner.ERIC_VALIDIERE
    assert request.certificate_path is None and request.pin is None


@pytest.mark.parametrize(
    ("overrides", "flags"),
    [
        ({"release_date_check": False}, runner.ERIC_VALIDIERE_OHNE_FREIGABEDATUM),
        ({"hints": True}, runner.ERIC_VALIDIERE | runner.ERIC_PRUEFE_HINWEISE),
        ({"print": True}, runner.ERIC_VALIDIERE | runner.ERIC_DRUCKE),
    ],
)
def test_validate_flags_follow_the_handbooks_table(tmp_path, overrides, flags):
    assert runner.parse_request(_request(tmp_path, **overrides)).flags == flags


def test_a_send_validates_and_sends_and_prints_on_request(tmp_path):
    request = runner.parse_request(_send(tmp_path, print=True))
    assert request.flags == runner.ERIC_VALIDIERE | runner.ERIC_SENDE | runner.ERIC_DRUCKE
    assert request.certificate_path == "/opt/eric/test/x.pfx"
    assert "123456" not in repr(request)


def test_a_send_takes_the_certificate_as_bytes_too(tmp_path):
    pfx = base64.b64encode(b"pfx bytes").decode()
    request = runner.parse_request(_send(tmp_path, certificate={"pfx_b64": pfx}))
    assert request.certificate_pfx == b"pfx bytes" and request.certificate_path is None


def test_a_send_without_the_test_mark_is_refused_before_eric(tmp_path):
    xml = spike.build("joint-base", hersteller_id=HID).replace(
        "<Testmerker>700000004</Testmerker>", ""
    )
    with pytest.raises(runner.LiveRefused):
        runner.parse_request(_send(tmp_path, xml=xml))
    called = []
    out = runner.handle(_send(tmp_path, xml=xml), call=called.append)
    assert out["error"] == "elster.live_refused" and out["ok"] is False
    assert called == []  # ERiC is never reached


@pytest.mark.parametrize("mark", ["<Testmerker></Testmerker>", "<Testmerker>0</Testmerker>"])
def test_an_empty_or_malformed_test_mark_counts_as_none(tmp_path, mark):
    xml = spike.build("joint-base", hersteller_id=HID).replace(
        "<Testmerker>700000004</Testmerker>", mark
    )
    with pytest.raises(runner.LiveRefused):
        runner.parse_request(_send(tmp_path, xml=xml))


def test_a_validate_needs_no_test_mark(tmp_path):
    xml = spike.build("joint-base", hersteller_id=HID).replace(
        "<Testmerker>700000004</Testmerker>", ""
    )
    assert runner.parse_request(_request(tmp_path, xml=xml)).kind == "validate"


@pytest.mark.parametrize(
    "overrides",
    [
        {"v": 2},
        {"kind": "delete"},
        {"data_type_version": "ESt 2026; rm"},
        {"xml": ""},
        {"work_dir": "relative"},
        {"print": "yes"},
        {"eric_home": "lib"},
    ],
)
def test_requests_outside_the_contract_are_refused(tmp_path, overrides):
    with pytest.raises(runner.BadRequest):
        runner.parse_request(_request(tmp_path, **overrides))


@pytest.mark.parametrize(
    "overrides",
    [
        {"certificate": None},
        {"certificate": {"path": "relative.pfx"}},
        {"certificate": {"pfx_b64": "not base64!"}},
        {"pin": ""},
        {"hints": True},
        {"release_date_check": False},
    ],
)
def test_a_send_outside_the_contract_is_refused(tmp_path, overrides):
    with pytest.raises(runner.BadRequest):
        runner.parse_request(_send(tmp_path, **overrides))


def test_a_work_dir_that_does_not_exist_is_refused(tmp_path):
    with pytest.raises(runner.BadRequest):
        runner.parse_request(_request(tmp_path, work_dir=str(tmp_path / "gone")))


@pytest.mark.parametrize("kind", ["preview", "revoke"])
def test_the_kinds_of_later_steps_answer_not_built(kind):
    out = runner.handle({"v": 1, "kind": kind}, call=lambda r: pytest.fail("reached ERiC"))
    assert out["error"] == "elster.not_built" and out["kind"] == kind and out["ok"] is False


def test_the_transfer_header_is_read_without_eric():
    header = runner.transfer_header(spike.build("joint-base", hersteller_id=HID).encode())
    assert header["Testmerker"] == "700000004"
    assert header["HerstellerID"] == HID
    assert header["DatenArt"] == "ESt" and header["Verfahren"] == "ElsterErklaerung"


@pytest.mark.parametrize("xml", [b"<Elster", b"<Other xmlns='urn:x'/>", b"<x/>"])
def test_a_document_that_is_not_elster_is_refused(xml):
    with pytest.raises(runner.BadRequest):
        runner.transfer_header(xml)


ERIC_ANSWER = b"""<?xml version="1.0" encoding="UTF-8"?>
<EricBearbeiteVorgang xmlns="http://www.elster.de/EricXML/1.2/EricBearbeiteVorgang">
  <FehlerRegelpruefung>
    <Nutzdatenticket>t1</Nutzdatenticket>
    <Feldidentifikator>E0100401</Feldidentifikator>
    <LfdNrVordruck>1</LfdNrVordruck>
    <VordruckZeilennummer>7</VordruckZeilennummer>
    <RegelName>ESt1A_Geburtsdatum</RegelName>
    <FachlicheFehlerId>100000001</FachlicheFehlerId>
    <Text>Synthetic error text</Text>
  </FehlerRegelpruefung>
  <Hinweis>
    <Nutzdatenticket>t1</Nutzdatenticket>
    <Feldidentifikator>E0200201</Feldidentifikator>
    <FachlicheHinweisId>200000002</FachlicheHinweisId>
    <Text>Synthetic hint</Text>
  </Hinweis>
</EricBearbeiteVorgang>"""


def test_erics_answer_becomes_messages_by_field():
    errors, hint = runner.parse_eric_answer(ERIC_ANSWER)
    assert errors == {
        "kind": "error",
        "field": "E0100401",
        "id": "100000001",
        "rule": "ESt1A_Geburtsdatum",
        "form_index": "1",
        "line": "7",
        "multi_index": None,
        "text": "Synthetic error text",
    }
    assert hint["kind"] == "hint" and hint["field"] == "E0200201" and hint["id"] == "200000002"


def test_a_success_answer_has_no_messages_and_drops_the_tax_number():
    xml = b"""<EricBearbeiteVorgang xmlns="http://www.elster.de/EricXML/1.2/EricBearbeiteVorgang">
      <Erfolg><Telenummer>1</Telenummer><Ordnungsbegriff>9198011310061</Ordnungsbegriff></Erfolg>
    </EricBearbeiteVorgang>"""
    assert runner.parse_eric_answer(xml) == []
    assert runner.parse_eric_answer(b"") == []


def test_the_servers_answer_gives_the_ticket_and_codes():
    xml = b"""<Elster xmlns="http://www.elster.de/elsterxml/schema/v11">
      <TransferHeader version="11"><TransferTicket>tt123</TransferTicket>
        <RC><Rueckgabe><Code>0</Code><Text>Daten wurden erfolgreich angenommen.</Text></Rueckgabe>
        </RC></TransferHeader>
      <DatenTeil><Nutzdatenblock><NutzdatenHeader version="11">
        <Rueckgabe><Code>0</Code><Text>Verarbeitung fehlerfrei.</Text></Rueckgabe>
      </NutzdatenHeader></Nutzdatenblock></DatenTeil></Elster>"""
    ticket, codes = runner.parse_server_answer(xml)
    assert ticket == "tt123"
    assert [c["code"] for c in codes] == ["0", "0"]
    assert runner.parse_server_answer(b"") == (None, [])


def test_the_library_version_is_read_from_ericversion():
    xml = b"""<EricVersion xmlns="http://www.elster.de/EricXML/1.0/EricVersion">
      <Bibliothek><Name>libericxerces.so</Name><Produktversion>3.3.0</Produktversion></Bibliothek>
      <Bibliothek><Name>libericapi.so</Name><Produktversion>45.2.6.0</Produktversion></Bibliothek>
    </EricVersion>"""
    assert runner.parse_version(xml) == "45.2.6.0"


def test_a_missing_library_answers_unavailable_at_the_load_stage(tmp_path):
    request = runner.parse_request(_request(tmp_path, eric_home=str(tmp_path)))
    out = runner.call_eric(request)
    assert out["ok"] is False and out["error"] == "elster.unavailable" and out["stage"] == "load"


def _run_runner(stdin: bytes) -> dict:
    done = subprocess.run(
        [sys.executable, "-I", "-m", "hausbuch.elster.runner"],
        input=stdin,
        capture_output=True,
        timeout=60,
        check=True,
    )
    return json.loads(done.stdout)


def test_the_runners_main_answers_one_json_object_without_the_library(tmp_path):
    out = _run_runner(json.dumps(_request(tmp_path, eric_home=str(tmp_path))).encode())
    assert out["v"] == 1 and out["error"] == "elster.unavailable" and out["stage"] == "load"
    assert out["peak_rss_mb"] > 0 and out["seconds"] >= 0


@pytest.mark.parametrize(
    ("stdin", "error"),
    [(b"not json", "elster.bad_request"), (b'{"v": 1, "kind": "revoke"}', "elster.not_built")],
)
def test_the_runners_main_answers_bad_input_too(stdin, error):
    assert _run_runner(stdin)["error"] == error


def test_the_runner_imports_nothing_of_the_app():
    code = (
        "import sys, hausbuch.elster.runner; "
        "print(sorted(m for m in sys.modules if m.startswith('hausbuch')))"
    )
    done = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True, timeout=60
    )
    assert done.stdout.strip() == str(["hausbuch", "hausbuch.elster", "hausbuch.elster.runner"])


def _live(xml):
    return xml.replace("<Testmerker>700000004</Testmerker>", "")


def test_a_send_flagged_live_needs_no_test_mark(tmp_path):
    xml = _live(spike.build("joint-base", hersteller_id=HID))
    request = runner.parse_request(_send(tmp_path, xml=xml, live=True))
    assert request.live and request.flags == runner.ERIC_VALIDIERE | runner.ERIC_SENDE


def test_a_send_flagged_live_with_a_test_mark_is_refused(tmp_path):
    with pytest.raises(runner.BadRequest):
        runner.parse_request(_send(tmp_path, live=True))


@pytest.mark.parametrize("live", ["yes", 1])
def test_only_true_flags_a_send_live(tmp_path, live):
    xml = _live(spike.build("joint-base", hersteller_id=HID))
    with pytest.raises(runner.BadRequest):
        runner.parse_request(_send(tmp_path, xml=xml, live=live))


def test_a_validate_cannot_be_flagged_live(tmp_path):
    with pytest.raises(runner.BadRequest):
        runner.parse_request(_request(tmp_path, live=True))


def _cert_check(tmp_path, **overrides):
    raw = {
        "v": 1,
        "kind": "cert_check",
        "certificate": {"pfx_b64": base64.b64encode(b"pfx").decode()},
        "pin": "123456",
        "work_dir": str(tmp_path),
    }
    raw.update(overrides)
    return raw


def test_a_certificate_check_needs_only_the_certificate_and_its_pin(tmp_path):
    request = runner.parse_request(_cert_check(tmp_path))
    assert request.kind == "cert_check" and request.certificate_pfx == b"pfx"
    assert request.xml == b"" and "123456" not in repr(request)


@pytest.mark.parametrize(
    "overrides",
    [
        {"certificate": None},
        {"certificate": {"pfx_b64": ""}},
        {"pin": None},
        {"secret_dir": "relative"},
    ],
)
def test_a_certificate_check_outside_the_contract_is_refused(tmp_path, overrides):
    with pytest.raises(runner.BadRequest):
        runner.parse_request(_cert_check(tmp_path, **overrides))


def test_the_certificate_is_written_into_the_callers_secret_dir(tmp_path):
    secret = tmp_path / "secret"
    secret.mkdir()
    path = runner._private_certificate(b"pfx", str(secret))
    try:
        assert os.path.dirname(path) == str(secret)
        assert os.stat(path).st_mode & 0o777 == 0o600
    finally:
        os.unlink(path)


CERTIFICATE_ANSWER = b"""<EricHoleZertifikatEigenschaften
  xmlns="http://www.elster.de/EricXML/2.0/EricHoleZertifikatEigenschaften">
  <Signaturzertifikateigenschaften>
    <AusgestelltAm>20260817152116Z</AusgestelltAm><GueltigBis>20290817152116Z</GueltigBis>
    <Subjekt><Info><Name>CN</Name><Wert>1000872896</Wert></Info></Subjekt>
    <Identifikationsmerkmaltyp>Steuernummer</Identifikationsmerkmaltyp>
    <Registrierertyp>Organisation</Registrierertyp><TokenTyp>Software</TokenTyp>
  </Signaturzertifikateigenschaften>
</EricHoleZertifikatEigenschaften>"""


def test_the_certificates_properties_are_read_without_its_subject():
    assert runner.parse_certificate(CERTIFICATE_ANSWER) == {
        "valid_until": "2029-08-17",
        "issued_on": "2026-08-17",
        "id_kind": "Steuernummer",
        "registrant": "Organisation",
        "token": "Software",
        "test": False,
    }


@pytest.mark.parametrize(
    ("value", "day"),
    [
        ("290817152116Z", "2029-08-17"),  # UTCTime, as the handbook's example
        ("20290817152116Z", "2029-08-17"),
        ("2029081715", "2029-08-17"),
        ("991231235959Z", "1999-12-31"),
        ("garbage", None),
        ("20291317", None),
    ],
)
def test_the_certificates_time_is_read_in_both_asn1_forms(value, day):
    assert runner._generalized_time(value) == day


def test_a_certificate_answer_without_its_expiry_is_none():
    assert runner.parse_certificate(b"<EricHoleZertifikatEigenschaften/>") is None
    assert runner.parse_certificate(b"not xml") is None


def test_without_dev_shm_the_certificate_is_never_written(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "MEMORY_DIR", str(tmp_path / "missing"))
    monkeypatch.setattr(runner.tempfile, "tempdir", str(tmp_path))
    with pytest.raises(runner.MemoryDirMissing):
        runner._private_certificate(b"pfx", None)
    assert list(tmp_path.iterdir()) == []


# --- The Belegabruf (step 4, §11) --------------------------------------------------------------

from datetime import date  # noqa: E402

from hausbuch.elster import brm  # noqa: E402

IDNR = "99999999999"  # a placeholder, never a real or ELSTER test number


def _brm(tmp_path, kind="permission", data_type="SpezRechtAntrag", test=True, **overrides):
    payload = {
        "SpezRechtAntrag": lambda: brm.antrag(
            idnr=IDNR, birth_date=date(1990, 1, 2), email="a@example.org", reference="B"
        ),
        "SpezRechtTeilnahme": lambda: brm.teilnahme(email=None, reference=None),
        "SpezRechtFreischaltung": lambda: brm.freischaltung(
            antrag_id="abc123", code="ABCD-EFGH-IJKL"
        ),
        "SpezRechtListe": brm.liste,
        "ElsterVaStDaten": lambda: brm.anfrage(idnr=IDNR, tax_year=2026),
    }[data_type]()
    xml = brm.document(data_type, payload, hersteller_id=HID, supplier="Test", test=test)
    values = {
        "kind": kind,
        "data_type_version": brm.data_type_version(data_type),
        "xml": xml,
        "certificate": {"path": "/opt/eric/test/x.pfx"},
        "pin": "123456",
    }
    values.update(overrides)
    return _request(tmp_path, **values)


@pytest.mark.parametrize(
    ("kind", "data_type"),
    [
        ("permission", "SpezRechtAntrag"),
        ("permission", "SpezRechtTeilnahme"),
        ("unlock", "SpezRechtFreischaltung"),
        ("permission_list", "SpezRechtListe"),
        ("fetch", "ElsterVaStDaten"),
    ],
)
def test_the_belegabrufs_calls_are_signed_sends(tmp_path, kind, data_type):
    request = runner.parse_request(_brm(tmp_path, kind, data_type))
    assert request.flags == runner.ERIC_VALIDIERE | runner.ERIC_SENDE
    assert request.pin == "123456" and not request.live
    assert runner.transfer_header(request.xml)["Testmerker"] == brm.TEST_MARK


def test_a_belegabruf_call_without_the_test_mark_needs_the_live_flag(tmp_path):
    with pytest.raises(runner.LiveRefused):
        runner.parse_request(_brm(tmp_path, test=False))
    assert runner.parse_request(_brm(tmp_path, test=False, live=True)).live
    with pytest.raises(runner.BadRequest):
        runner.parse_request(_brm(tmp_path, live=True))


@pytest.mark.parametrize(
    "overrides",
    [
        {"data_type_version": "ESt_2026"},
        {"data_type_version": "SpezRechtListe"},  # not the document's DatenArt
        {"certificate": None},
        {"pin": ""},
        {"print": True},
    ],
)
def test_a_belegabruf_call_outside_the_contract_is_refused(tmp_path, overrides):
    with pytest.raises(runner.BadRequest):
        runner.parse_request(_brm(tmp_path, **overrides))


def test_a_fetch_carries_one_anfrage(tmp_path):
    raw = _brm(tmp_path, "fetch", "ElsterVaStDaten")
    raw["xml"] = raw["xml"].replace('veranlagungsjahr="2026"', "")
    with pytest.raises(runner.BadRequest):
        runner.parse_request(raw)


def test_the_abholung_is_built_from_the_anfrage():
    xml = brm.document(
        "ElsterVaStDaten",
        brm.anfrage(idnr=IDNR, tax_year=2026),
        hersteller_id=HID,
        supplier="Test",
        test=True,
    ).encode()
    out = runner.abholung_document(xml, ["idA", "idB"])
    header = runner.transfer_header(out)
    assert header["Testmerker"] == brm.TEST_MARK and header["DatenArt"] == "ElsterVaStDaten"
    assert out.count(b"<Nutzdatenblock>") == 2 and b"<Anfrage" not in out
    assert b"<NutzdatenTicket>1</NutzdatenTicket>" in out
    assert b"<NutzdatenTicket>2</NutzdatenTicket>" in out
    assert b'<Abholung id="idB" idnr="' + IDNR.encode() + b'" veranlagungsjahr="2026"/>' in out
    with pytest.raises(runner.BadRequest):
        runner.abholung_document(xml, ['x" evil="1'])


def test_the_permissions_never_carry_the_letters_code():
    answer = (
        b'<Elster xmlns="http://www.elster.de/elsterxml/schema/v11"><DatenTeil>'
        b'<SpezRechtAntrag version="3"><DateninhaberIdNr>' + IDNR.encode() + b"</DateninhaberIdNr>"
        b"<AntragAntwort><AntragsID>a1</AntragsID><GenehmigenBis>2027-03-31</GenehmigenBis>"
        b"<AntragsStatus>offen</AntragsStatus><Freischaltcode>ABCD-EFGH-IJKL</Freischaltcode>"
        b"</AntragAntwort></SpezRechtAntrag>"
        b'<SpezRechtListe version="7"><Antrag xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
        b' xsi:type="DatenabruferAntragCType"><AntragsID>a2</AntragsID><AntragsStatus>offen'
        b"</AntragsStatus><Verfahren>ERSATZVERFAHREN</Verfahren></Antrag></SpezRechtListe>"
        b"</DatenTeil></Elster>"
    )
    found = runner.parse_permissions(answer)
    assert [(p["antrag_id"], p["status"], p["role"]) for p in found] == [
        ("a1", "offen", None),
        ("a2", "offen", "fetcher"),
    ]
    assert found[0]["idnr"] == IDNR and found[0]["approve_by"] == "2027-03-31"
    assert found[1]["procedure"] == "ERSATZVERFAHREN"
    assert "ABCD" not in json.dumps(found)


def test_the_fetchs_answers_are_read():
    ids = runner.parse_fetch_ids(
        b'<X><Anfrage><Id id="i1" belegart="VaSt_LStB" hashwert="h" schemaversion="202601"/>'
        b"</Anfrage></X>"
    )
    assert ids == [{"id": "i1", "type": "VaSt_LStB", "hash": "h", "schema_version": "202601"}]
    packages = runner.parse_packages(
        b'<X><Abholung id="i1"><Datenpaket>AAA\n  BBB</Datenpaket></Abholung></X>'
    )
    assert packages == {"i1": "AAABBB"}
