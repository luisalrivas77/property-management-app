"""A fake ERiC runner for tests and machines without the library (D688; the pattern of
`ai/fake.py`): the same JSON contract as `runner.py`, no C library, no network.

Two ways to use it:

- as a child process, exactly where the real runner would run:
  `process.run(request, module=FAKE_MODULE)` starts `python -I -m hausbuch.elster.fake`, so the
  caller's timeout, crash and memory paths are tested for real. The environment variable
  `HAUSBUCH_ELSTER_FAKE` scripts a failure: `hang` (never answers), `crash` (dies without an
  answer), `garbage` (answers something that is not JSON), `memory:<MB>` (holds that much
  memory, then answers normally), `env` (answers the names of its environment variables);
- in process: `FakeRunner` stands in for `process.run` and records every request.

Its checks are a few of ERiC's, enough to drive the error paths: a well-formed ELSTER document,
the blocked sample Hersteller-ID 74931 (ERIC_IO_TESTHERSTELLERID_GESPERRT, as the real library
answers), the data type version matching the return's year, and a 13-digit tax number in the
Vorsatz. Requests are parsed by the runner's own `parse_request`, so a send without the test
mark (and not flagged live) is refused here exactly as there.

Certificates: `certificate(pin, …)` makes a synthetic certificate file the fake can open (a
marker, the SHA-256 of its PIN and the properties `cert_check` answers; never a real .pfx and
never the package's test certificate). A wrong PIN is ERIC_CRYPT_E_PIN_WRONG at the stage
`certificate`, for a `cert_check` and a send alike. Any other bytes open with any PIN, as the
step 1 tests expect. A send that goes through also writes the server's answer
(`server_answer.xml`), as the runner does.

The Belegabruf (step 4): a `permission` answers one application (an Antrag `offen` with an id
from the document's hash, a Teilnahme `genehmigt`), an `unlock` the application `genehmigt`,
a `permission_list` none, a `fetch` the certificates `FakeRunner(belege=[(type, xml), …])`
holds (none by default), each written to work_dir as the runner writes it. Never a letter's
code, never a server answer file.
"""

from __future__ import annotations

import hashlib
import json
import os
import resource
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from collections.abc import Iterable

from . import runner
from .process import RunResult

FAKE_ENV = "HAUSBUCH_ELSTER_FAKE"
FAKE_VERSION = "fake-45.2.6.0"
SAMPLE_HERSTELLER_ID = "74931"
CERT_MARK = b"HAUSBUCH-FAKE-PFX\n"


def certificate(
    pin: str,
    *,
    valid_until: str = "2029-06-30",
    id_kind: str = "Identifikationsnummer",
    registrant: str = "Person",
    token: str = "Software",
    test: bool = False,
) -> bytes:
    """A synthetic certificate file for the fake (see the module docstring)."""
    body = {
        "pin_sha256": hashlib.sha256(pin.encode()).hexdigest(),
        "valid_until": valid_until,
        "issued_on": "2026-06-30",
        "id_kind": id_kind,
        "registrant": registrant,
        "token": token,
        "test": test,
    }
    return CERT_MARK + json.dumps(body, sort_keys=True).encode()


def _opened(request: runner.Request) -> tuple[int, dict | None]:
    """(ERiC's code, the properties) of the request's certificate under its PIN."""
    pfx = request.certificate_pfx
    if pfx is None and request.certificate_path is not None:
        try:
            with open(request.certificate_path, "rb") as handle:
                pfx = handle.read()
        except OSError:
            return runner.ERIC_OK, None  # a path the fake cannot read opens, as in step 1
    if pfx is None or not pfx.startswith(CERT_MARK):
        return runner.ERIC_OK, None
    body = json.loads(pfx[len(CERT_MARK) :])
    if hashlib.sha256((request.pin or "").encode()).hexdigest() != body.pop("pin_sha256"):
        return runner.ERIC_CRYPT_E_PIN_WRONG, None
    return runner.ERIC_OK, body


def _find(root: ET.Element, name: str) -> ET.Element | None:
    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1] == name:
            return node
    return None


def _error(field: str, text: str) -> dict:
    return {
        "kind": "error",
        "field": field,
        "id": "fake",
        "rule": "fake",
        "form_index": None,
        "line": None,
        "multi_index": None,
        "text": text,
    }


def check(request: runner.Request) -> tuple[int, list[dict]]:
    """(return code, messages) for the request's XML."""
    try:
        root = ET.fromstring(request.xml)
        header = runner.transfer_header(request.xml)
    except (ET.ParseError, runner.BadRequest):
        return runner.ERIC_GLOBAL_PRUEF_FEHLER, [_error("", "kein ELSTER-Dokument")]
    if header.get("HerstellerID") == SAMPLE_HERSTELLER_ID:
        return runner.ERIC_IO_TESTHERSTELLERID_GESPERRT, []
    messages = []
    period = _find(root, "Zeitraum")
    year = (period.text or "").strip() if period is not None else ""
    if not request.data_type_version.endswith("_" + year):
        messages.append(_error("Zeitraum", "Zeitraum passt nicht zur Datenartversion"))
    tax_number = _find(root, "StNr")
    if tax_number is None or not ((tax_number.text or "").isdigit() and len(tax_number.text) == 13):
        messages.append(_error("StNr", "Steuernummer muss 13 Ziffern haben"))
    return (runner.ERIC_GLOBAL_PRUEF_FEHLER if messages else runner.ERIC_OK), messages


def _certificate_refused(request: runner.Request, code: int) -> dict:
    return runner.answer(
        request.kind,
        ok=False,
        error="elster.certificate",
        stage="certificate",
        code=code,
        code_text="Falsche PIN (Fake)",
        eric_version=FAKE_VERSION,
    )


def _permission(request: runner.Request) -> list[dict]:
    root = ET.fromstring(request.xml)
    data_type = runner.transfer_header(request.xml).get("DatenArt")
    if data_type == "SpezRechtListe":
        return []
    found = _find(root, "AntragsID")
    antrag_id = (
        (found.text or "").strip()
        if found is not None
        else "fake" + hashlib.sha256(request.xml).hexdigest()[:28]
    )
    status = "offen" if data_type == "SpezRechtAntrag" else "genehmigt"
    idnr = _find(root, "DateninhaberIdNr")
    return [
        {
            "antrag_id": antrag_id,
            "status": status,
            "approve_by": None,
            "valid_until": "9999-12-31" if data_type == "SpezRechtAntrag" else None,
            "procedure": None,
            "idnr": (idnr.text or "").strip() if idnr is not None else None,
            "right": "AbrufEBelege",
            "role": "fetcher",
        }
    ]


def _fetch(request: runner.Request, belege: list[tuple[str, bytes]]) -> list[dict]:
    out = []
    for number, (beleg_type, xml) in enumerate(belege, start=1):
        name = f"beleg-{number}.xml"
        with open(os.path.join(request.work_dir, name), "wb") as handle:
            handle.write(xml)
        out.append(
            {
                "file": name,
                "id": f"fakebeleg{hashlib.sha256(xml).hexdigest()[:20]}",
                "type": beleg_type,
                "hash": hashlib.md5(xml).hexdigest(),  # noqa: S324 - ELSTER's own hashwert form
                "schema_version": None,
            }
        )
    return out


def call_fake(request: runner.Request, belege: list[tuple[str, bytes]] = ()) -> dict:
    """The fake's stand-in for runner.call_eric."""
    if request.kind in runner.BRM_TYPES:
        opened, _ = _opened(request)
        if opened != runner.ERIC_OK:
            return _certificate_refused(request, opened)
        if runner.transfer_header(request.xml).get("HerstellerID") == SAMPLE_HERSTELLER_ID:
            code = runner.ERIC_IO_TESTHERSTELLERID_GESPERRT
            return runner.answer(
                request.kind, ok=False, error="elster.eric_error", stage="process", code=code,
                eric_version=FAKE_VERSION,
            )  # fmt: skip
        found = _fetch(request, list(belege)) if request.kind == "fetch" else []
        return runner.answer(
            request.kind,
            ok=True,
            stage="process",
            code=runner.ERIC_OK,
            code_text="Verarbeitung fehlerfrei.",
            eric_version=FAKE_VERSION,
            transfer_ticket="fake" + hashlib.sha256(request.xml).hexdigest()[:28],
            server_codes=[{"code": "0", "text": "fake"}],
            permissions=_permission(request) if request.kind != "fetch" else [],
            belege=found,
            files=[b["file"] for b in found],
            seconds_init=0.0,
            seconds_process=0.0,
        )
    if request.kind in ("send", "cert_check"):
        opened, properties = _opened(request)
        if opened != runner.ERIC_OK:
            return _certificate_refused(request, opened)
        if request.kind == "cert_check":
            properties = properties or certificate_properties_default()
            return runner.answer(
                "cert_check",
                ok=True,
                stage="process",
                code=runner.ERIC_OK,
                code_text="Verarbeitung fehlerfrei.",
                eric_version=FAKE_VERSION,
                certificate=properties,
            )
    code, messages = check(request)
    ok = code == runner.ERIC_OK
    ticket = None
    pdfs = []
    files = []
    if ok and request.kind == "send":
        ticket = "fake" + hashlib.sha256(request.xml).hexdigest()[:28]
        with open(os.path.join(request.work_dir, runner.SERVER_ANSWER_FILE), "wb") as handle:
            handle.write(
                b'<Elster xmlns="http://www.elster.de/elsterxml/schema/v11"><TransferHeader>'
                b"<TransferTicket>" + ticket.encode() + b"</TransferTicket><RC><Rueckgabe>"
                b"<Code>0</Code><Text>fake</Text></Rueckgabe></RC></TransferHeader></Elster>"
            )
        files = [runner.SERVER_ANSWER_FILE]
    if ok and request.print_pdf:
        with open(request.pdf_path, "wb") as handle:
            handle.write(b"%PDF-1.4\n% fake ERiC print, synthetic\n%%EOF\n")
        pdfs = [os.path.basename(request.pdf_path)]
    return runner.answer(
        request.kind,
        ok=ok,
        error=None if ok else "elster.eric_error",
        stage="process",
        code=code,
        code_text="Verarbeitung fehlerfrei." if ok else "Fehler (Fake)",
        eric_version=FAKE_VERSION,
        messages=messages,
        transfer_ticket=ticket,
        server_codes=[{"code": "0", "text": "fake"}] if ticket else [],
        pdfs=pdfs,
        files=files,
        seconds_init=0.0,
        seconds_process=0.0,
    )


def certificate_properties_default() -> dict:
    """What cert_check answers for bytes that are not a synthetic certificate."""
    return {
        "valid_until": "2029-06-30",
        "issued_on": "2026-06-30",
        "id_kind": "Identifikationsnummer",
        "registrant": "Person",
        "token": "Software",
        "test": True,
    }


def answer(raw: object, belege: Iterable[tuple[str, bytes]] = ()) -> dict:
    """One request to one answer, in process (the contract's checks are the runner's)."""
    held = list(belege)
    return runner.handle(raw, call=lambda request: call_fake(request, held))


class FakeRunner:
    """Stands in for `process.run`: records each request and returns the next scripted
    RunResult, or, when the script is empty, the fake's computed answer."""

    def __init__(
        self, script: Iterable[RunResult] = (), belege: Iterable[tuple[str, bytes]] = ()
    ) -> None:
        self.script = list(script)
        self.belege = list(belege)
        self.requests: list[dict] = []

    def __call__(self, request: dict, **_: object) -> RunResult:
        self.requests.append(request)
        if self.script:
            return self.script.pop(0)
        with tempfile.TemporaryDirectory(prefix="hausbuch-eric-fake-") as work_dir:
            payload = {"v": runner.CONTRACT_VERSION, **request, "work_dir": work_dir}
            out = answer(payload, self.belege)
            pdfs, files = {}, {}
            for target, key in ((pdfs, "pdfs"), (files, "files")):
                for name in out.get(key) or []:
                    with open(os.path.join(work_dir, name), "rb") as handle:
                        target[name] = handle.read()
        return RunResult(
            answer=out, error=out.get("error"), seconds=0.0, peak_mb=None, pdfs=pdfs, files=files
        )


def main() -> int:
    mode = os.environ.get(FAKE_ENV, "")
    raw_text = sys.stdin.read()
    if mode == "hang":
        time.sleep(3600)
    if mode == "crash":
        os._exit(3)
    if mode == "env":  # which variables reached the child (names only)
        sys.stdout.write(json.dumps({"v": 1, "ok": True, "error": None, "env": sorted(os.environ)}))
        return 0
    if mode == "garbage":
        sys.stdout.write("this is not JSON")
        return 0
    held = None
    if mode.startswith("memory:"):
        held = bytearray(int(mode.split(":", 1)[1]) * 1024 * 1024)
        for index in range(0, len(held), 4096):  # touch every page so it is resident
            held[index] = 1
    try:
        raw = json.loads(raw_text or "null")
    except ValueError:
        result = runner.answer(None, ok=False, error="elster.bad_request", stage="request")
    else:
        result = answer(raw)
    result["seconds"] = 0.0
    result["peak_rss_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    del held
    return 0


if __name__ == "__main__":
    sys.exit(main())
