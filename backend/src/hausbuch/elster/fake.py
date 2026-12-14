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
mark is refused here exactly as there.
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


def call_fake(request: runner.Request) -> dict:
    """The fake's stand-in for runner.call_eric."""
    code, messages = check(request)
    ok = code == runner.ERIC_OK
    ticket = None
    pdfs = []
    if ok and request.kind == "send":
        ticket = "fake" + hashlib.sha256(request.xml).hexdigest()[:28]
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
        seconds_init=0.0,
        seconds_process=0.0,
    )


def answer(raw: object) -> dict:
    """One request to one answer, in process (the contract's checks are the runner's)."""
    return runner.handle(raw, call=call_fake)


class FakeRunner:
    """Stands in for `process.run`: records each request and returns the next scripted
    RunResult, or, when the script is empty, the fake's computed answer."""

    def __init__(self, script: Iterable[RunResult] = ()) -> None:
        self.script = list(script)
        self.requests: list[dict] = []

    def __call__(self, request: dict, **_: object) -> RunResult:
        self.requests.append(request)
        if self.script:
            return self.script.pop(0)
        with tempfile.TemporaryDirectory(prefix="hausbuch-eric-fake-") as work_dir:
            payload = {"v": runner.CONTRACT_VERSION, **request, "work_dir": work_dir}
            out = answer(payload)
            pdfs = {}
            for name in out.get("pdfs") or []:
                with open(os.path.join(work_dir, name), "rb") as handle:
                    pdfs[name] = handle.read()
        return RunResult(answer=out, error=out.get("error"), seconds=0.0, peak_mb=None, pdfs=pdfs)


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
