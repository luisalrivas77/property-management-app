"""The ERiC runner (phase-12.md §5, D688): the only code that loads ELSTER's C library.

Started as its own child process, one per call (`python -I -m hausbuch.elster.runner`, see
`process.py`): it reads ONE JSON request on stdin, calls ERiC once and writes ONE JSON answer on
stdout, then exits. A crash or a leak in the C library takes only this process, and the memory
ERiC used goes back to the system when it ends. The caller's timeout kills it.

It imports nothing of the app (only the standard library), so the API's settings, database and
secrets are never in this process; whatever it needs comes in the request.

API choice (step 1): ERiC's **single-thread API** (`EricInitialisiere` … `EricBeende`, ericapi.h),
not the instance API (`EricMtInstanzErzeugen`, ericmtapi.h). One process makes exactly one call,
so the instance API's only gain, several independent ERiC instances in one process, is never
used; the single-thread API is what ELSTER's own Python sample (ericdemo-python) uses, and the
handbook (4.1.1) warns against mixing the two in one process.

Request (contract version 1), every key but the marked ones optional:

    {"v": 1,
     "kind": "validate" | "send" | "cert_check" | "preview" | "permission" | "fetch",  (required)
     "data_type_version": "ESt_2026",                    (required for validate and send)
     "xml": "<?xml ...><Elster ...>",                    (required for validate and send)
     "work_dir": "/tmp/hausbuch-eric-…",                 (required; the caller creates and
                                                          deletes it; PDFs are written here)
     "eric_home": "/opt/eric/lib",                       (the directory of libericapi.so)
     "log_dir": "…",                                     (ERiC's eric.log; default work_dir)
     "print": false,                                     (validate: a preview PDF; send: the
                                                          PDF ERiC prints at sending)
     "hints": false,                                     (validate only: ERiC's hint check too)
     "release_date_check": true,                         (validate only: false skips ERiC's
                                                          rule "ERiC_DV_Freigabedatum_pruefen")
     "certificate": {"path": "…"} | {"pfx_b64": "…"},   (send and cert_check)
     "pin": "…",                                         (send and cert_check; never logged
                                                          or answered)
     "secret_dir": "/dev/shm/hausbuch-secret-…",         (where a pfx_b64 certificate is
                                                          written, mode 0600; the caller creates
                                                          and deletes it, §4 „Using it“)
     "live": false}                                      (send only: a real return, see below)

Built: `validate` and `send` (step 1), `cert_check` (step 3: the certificate opened with its
PIN, its expiry and holder read, phase-12.md §4). `preview` is `validate` with `print`. The
Belegabruf's kinds (step 4) answer `elster.not_built`; each kind has its parser and its call in
`_KINDS`, so a later step adds a row there.

A send carries ELSTER's test mark (Testmerker) in its TransferHeader unless the request says
`"live": true`: without the flag a send with no test mark is refused before ERiC is even loaded
(D689, `elster.live_refused`), and a send flagged live that carries a test mark is refused too
(`elster.bad_request`). Only the service sets the flag, for the purpose `send` after its checks
under the workspace lock (§10); the runner's guard keeps any other caller to test sends.

Answer (one JSON object, always, also on failure):

    {"v": 1, "kind": …, "ok": bool,
     "error": null | "elster.not_built" | "elster.bad_request" | "elster.live_refused"
              | "elster.unavailable" | "elster.certificate" | "elster.eric_error"
              | "elster.runner_failed",
     "stage": null | "request" | "load" | "init" | "certificate" | "process",
     "code": ERiC's return code or null, "code_name": "ERIC_OK" | … | null,
     "code_text": ERiC's text for the code (EricHoleFehlerText) or null,
     "eric_version": the ericapi library's product version or null,
     "messages": [{"kind": "error" | "hint", "field": "E0100401", "id": …, "rule": …,
                   "form_index": …, "line": …, "multi_index": …, "text": …}],
     "transfer_ticket": the server's ticket (send) or null,
     "server_codes": [{"code": "0", "text": "…"}],     (send: the server's Rueckgabe codes)
     "pdfs": [file names in work_dir],
     "files": [file names in work_dir],                 (send: "server_answer.xml", the
                                                          server's answer as it came, D696)
     "certificate": {"valid_until": "2029-08-17", "issued_on": …, "id_kind": "Identifikations
                     nummer", "registrant": "Person", "token": "Software",
                     "test": false} | null,            (cert_check; never the subject's CN,
                                                          the ELSTER account's id)
     "seconds_init": float, "seconds_process": float, "seconds": float,
     "peak_rss_mb": this process's peak resident memory}

ERiC's own log (eric.log) is written to log_dir and is never part of the answer.
"""

from __future__ import annotations

import base64
import contextlib
import ctypes
import json
import os
import re
import resource
import sys
import tempfile
import time
import traceback
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

CONTRACT_VERSION = 1
KINDS = ("validate", "preview", "send", "cert_check", "permission", "fetch")
BUILT_KINDS = ("validate", "send", "cert_check")
SERVER_ANSWER_FILE = "server_answer.xml"
DEFAULT_ERIC_HOME = "/opt/eric/lib"
MAX_XML_BYTES = 20 * 1024 * 1024

# Return codes (eric_fehlercodes.h of 45.2.6.0); the rest are answered by number and text.
ERIC_OK = 0
ERIC_GLOBAL_PRUEF_FEHLER = 610001002
ERIC_GLOBAL_HINWEISE = 610001003
ERIC_IO_TESTHERSTELLERID_GESPERRT = 610301202
ERIC_CRYPT_E_PIN_WRONG = 610201106
ERIC_CRYPT_E_PIN_LOCKED = 610201107
CODE_NAMES = {
    ERIC_OK: "ERIC_OK",
    ERIC_GLOBAL_PRUEF_FEHLER: "ERIC_GLOBAL_PRUEF_FEHLER",
    ERIC_GLOBAL_HINWEISE: "ERIC_GLOBAL_HINWEISE",
    ERIC_IO_TESTHERSTELLERID_GESPERRT: "ERIC_IO_TESTHERSTELLERID_GESPERRT",
    ERIC_CRYPT_E_PIN_WRONG: "ERIC_CRYPT_E_PIN_WRONG",
    ERIC_CRYPT_E_PIN_LOCKED: "ERIC_CRYPT_E_PIN_LOCKED",
}
# EricPruefeZertifikatPin's keyType: the signature key (ericapi.h).
SIGNATURE_KEY = 0

# Processing flags (eric_types.h, eric_bearbeitung_flag_t) and the allowed combinations of the
# handbook's table 6-2: validate (EBV-1/2/8/9) or validate and send with send-Auth (EBV-5/6).
ERIC_VALIDIERE = 1 << 1
ERIC_SENDE = 1 << 2
ERIC_DRUCKE = 1 << 5
ERIC_PRUEFE_HINWEISE = 1 << 7
ERIC_VALIDIERE_OHNE_FREIGABEDATUM = 1 << 8

ELSTER_NS = "http://www.elster.de/elsterxml/schema/v11"
_DATA_TYPE_VERSION = re.compile(r"[A-Za-z0-9_]{1,64}")
_TEST_MARK = re.compile(r"[0-9]{9}")


class BadRequest(Exception):
    """The request breaks the contract; the message names the key, never a value."""


class LiveRefused(Exception):
    """A send without ELSTER's test mark that the request does not flag live (D689)."""


@dataclass(frozen=True)
class Request:
    kind: str
    work_dir: str
    eric_home: str
    log_dir: str
    data_type_version: str = ""
    xml: bytes = field(default=b"", repr=False)
    print_pdf: bool = False
    hints: bool = False
    release_date_check: bool = True
    certificate_path: str | None = None
    certificate_pfx: bytes | None = field(default=None, repr=False)
    pin: str | None = field(default=None, repr=False)
    secret_dir: str | None = None
    live: bool = False

    @property
    def flags(self) -> int:
        if self.kind == "send":
            flags = ERIC_VALIDIERE | ERIC_SENDE
        else:
            flags = ERIC_VALIDIERE if self.release_date_check else ERIC_VALIDIERE_OHNE_FREIGABEDATUM
            if self.hints:
                flags |= ERIC_PRUEFE_HINWEISE
        if self.print_pdf:
            flags |= ERIC_DRUCKE
        return flags

    @property
    def pdf_path(self) -> str:
        return os.path.join(self.work_dir, "eric.pdf")


# --- The pure part: the request, the test mark, ERiC's and the server's answers --------------


def _flag(raw: dict, key: str, default: bool) -> bool:
    value = raw.get(key, default)
    if not isinstance(value, bool):
        raise BadRequest(f"{key} must be true or false")
    return value


def _directory(raw: dict, key: str, default: str | None = None) -> str:
    value = raw.get(key, default)
    if not isinstance(value, str) or not os.path.isabs(value):
        raise BadRequest(f"{key} must be an absolute path")
    return value


def _certificate(raw: dict) -> tuple[str | None, bytes | None, str]:
    """The certificate (a path or the file's bytes) and its PIN, for a kind that signs or
    opens one."""
    certificate = raw.get("certificate")
    if not isinstance(certificate, dict):
        raise BadRequest(f"{raw.get('kind')} needs a certificate")
    path = pfx = None
    if isinstance(certificate.get("path"), str) and os.path.isabs(certificate["path"]):
        path = certificate["path"]
    elif isinstance(certificate.get("pfx_b64"), str):
        try:
            pfx = base64.b64decode(certificate["pfx_b64"], validate=True)
        except ValueError:
            raise BadRequest("certificate.pfx_b64 is not base64") from None
        if not pfx:
            raise BadRequest("certificate.pfx_b64 is empty")
    else:
        raise BadRequest("certificate needs an absolute path or pfx_b64")
    pin = raw.get("pin")
    if not isinstance(pin, str) or not pin:
        raise BadRequest(f"{raw.get('kind')} needs the certificate's pin")
    return path, pfx, pin


def _common(raw: dict) -> dict:
    """What every kind has: its directories."""
    work_dir = _directory(raw, "work_dir")
    if not os.path.isdir(work_dir):
        raise BadRequest("work_dir must exist")
    secret_dir = raw.get("secret_dir")
    if secret_dir is not None:
        secret_dir = _directory(raw, "secret_dir")
        if not os.path.isdir(secret_dir):
            raise BadRequest("secret_dir must exist")
    return {
        "kind": raw["kind"],
        "work_dir": work_dir,
        "eric_home": _directory(raw, "eric_home", DEFAULT_ERIC_HOME),
        "log_dir": _directory(raw, "log_dir", work_dir),
        "secret_dir": secret_dir,
    }


def _parse_return(raw: dict) -> Request:
    """validate and send: a return's XML and its data type version."""
    kind = raw["kind"]
    dtv = raw.get("data_type_version")
    if not isinstance(dtv, str) or not _DATA_TYPE_VERSION.fullmatch(dtv):
        raise BadRequest("data_type_version must look like ESt_2026")
    xml = raw.get("xml")
    if not isinstance(xml, str) or not xml.strip():
        raise BadRequest("xml must be a non-empty string")
    data = xml.encode("utf-8")
    if len(data) > MAX_XML_BYTES:
        raise BadRequest("xml is larger than 20 MB")
    common = _common(raw)
    print_pdf = _flag(raw, "print", False)
    hints = _flag(raw, "hints", False)
    release_date_check = _flag(raw, "release_date_check", True)
    live = _flag(raw, "live", False)

    certificate_path = certificate_pfx = pin = None
    if kind == "send":
        if hints or not release_date_check:
            # Table 6-2: ERIC_PRUEFE_HINWEISE and ERIC_VALIDIERE_OHNE_FREIGABEDATUM never go
            # together with ERIC_SENDE.
            raise BadRequest("hints and release_date_check=false are for validate only")
        if live:
            if _TEST_MARK.fullmatch(transfer_header(data).get("Testmerker", "")):
                raise BadRequest("a send flagged live carries no test mark")
        else:
            require_test_mark(data)
        certificate_path, certificate_pfx, pin = _certificate(raw)
    elif live:
        raise BadRequest("live is for a send only")
    return Request(
        **common,
        data_type_version=dtv,
        xml=data,
        print_pdf=print_pdf,
        hints=hints,
        release_date_check=release_date_check,
        certificate_path=certificate_path,
        certificate_pfx=certificate_pfx,
        pin=pin,
        live=live,
    )


def _parse_cert_check(raw: dict) -> Request:
    """cert_check: a certificate and its PIN, nothing else (§4: checked once at upload)."""
    common = _common(raw)
    certificate_path, certificate_pfx, pin = _certificate(raw)
    return Request(
        **common,
        certificate_path=certificate_path,
        certificate_pfx=certificate_pfx,
        pin=pin,
    )


def parse_request(raw: object) -> Request:
    """The request as the contract allows it, or BadRequest / LiveRefused. Checks only what
    needs no library: the shape, and that a send is a test case unless flagged live."""
    if not isinstance(raw, dict):
        raise BadRequest("the request must be a JSON object")
    if raw.get("v") != CONTRACT_VERSION:
        raise BadRequest(f"v must be {CONTRACT_VERSION}")
    kind = raw.get("kind")
    if kind not in BUILT_KINDS:
        raise BadRequest("kind must be one of " + ", ".join(BUILT_KINDS))
    return _PARSERS[kind](raw)


_PARSERS = {"validate": _parse_return, "send": _parse_return, "cert_check": _parse_cert_check}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def transfer_header(xml: bytes) -> dict[str, str]:
    """The TransferHeader's simple elements (Verfahren, DatenArt, Vorgang, Testmerker,
    HerstellerID, …) by local name, read with the standard library before ERiC is loaded.
    BadRequest when the XML is not an ELSTER document."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        raise BadRequest("xml is not well-formed") from None
    if root.tag != f"{{{ELSTER_NS}}}Elster":
        raise BadRequest("xml is not an ELSTER v11 document")
    header = root.find(f"{{{ELSTER_NS}}}TransferHeader")
    if header is None:
        raise BadRequest("xml has no TransferHeader")
    return {_local(child.tag): (child.text or "").strip() for child in header if len(child) == 0}


def require_test_mark(xml: bytes) -> str:
    """The TransferHeader's test mark, or LiveRefused: without a test mark ELSTER treats the
    data as a real return (handbook 6.5.5), and step 1 never sends one."""
    mark = transfer_header(xml).get("Testmerker", "")
    if not _TEST_MARK.fullmatch(mark):
        raise LiveRefused("the TransferHeader carries no test mark (Testmerker)")
    return mark


def _text(node: ET.Element, name: str) -> str | None:
    for child in node:
        if _local(child.tag) == name:
            return (child.text or "").strip() or None
    return None


def parse_eric_answer(xml: bytes) -> list[dict]:
    """ERiC's return buffer of EricBearbeiteVorgang (EricBearbeiteVorgang.xsd): one message per
    FehlerRegelpruefung (an error) and per Hinweis (a hint), by field. Erfolg (Telenummer,
    Ordnungsbegriff: the tax number) is left out on purpose."""
    if not xml.strip():
        return []
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return [{"kind": "error", "field": None, "text": "ERiC's answer is not well-formed XML"}]
    messages = []
    for node in root.iter():
        name = _local(node.tag)
        if name not in ("FehlerRegelpruefung", "Hinweis"):
            continue
        messages.append(
            {
                "kind": "error" if name == "FehlerRegelpruefung" else "hint",
                "field": _text(node, "Feldidentifikator"),
                "id": _text(node, "FachlicheFehlerId") or _text(node, "FachlicheHinweisId"),
                "rule": _text(node, "RegelName"),
                "form_index": _text(node, "LfdNrVordruck"),
                "line": _text(node, "VordruckZeilennummer"),
                "multi_index": _text(node, "Mehrfachzeilenindex"),
                "text": _text(node, "Text"),
            }
        )
    return messages


def parse_server_answer(xml: bytes) -> tuple[str | None, list[dict]]:
    """The ELSTER server's answer to a send: its transfer ticket and every Rueckgabe's code
    and text (TransferHeader and NutzdatenHeader). The rest stays unread."""
    if not xml.strip():
        return None, []
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return None, [{"code": None, "text": "the server's answer is not well-formed XML"}]
    ticket = None
    codes = []
    for node in root.iter():
        name = _local(node.tag)
        if name == "TransferTicket" and ticket is None:
            ticket = (node.text or "").strip() or None
        elif name == "Rueckgabe":
            codes.append({"code": _text(node, "Code"), "text": _text(node, "Text")})
    return ticket, codes


def parse_version(xml: bytes) -> str | None:
    """libericapi's product version from EricVersion's XML (EricVersion.xsd)."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return None
    for node in root.iter():
        if _local(node.tag) == "Bibliothek" and "ericapi" in (_text(node, "Name") or ""):
            return _text(node, "Produktversion")
    return None


def _generalized_time(value: str | None) -> str | None:
    """An ISO date from the certificate's time (EricHoleZertifikatEigenschaften.xsd: ASN.1
    GeneralizedTime YYYYMMDDHH[MM[SS]] with an optional zone; the handbook's own example
    `230817152116Z` is a 12-digit UTCTime YYMMDDHHMMSS, so 12 digits are read that way)."""
    digits = re.match(r"[0-9]+", value or "")
    if digits is None:
        return None
    text = digits.group(0)
    try:
        if len(text) == 12:  # UTCTime: YYMMDDHHMMSS (RFC 5280: 50-99 are 19xx)
            year = int(text[:2])
            year += 1900 if year >= 50 else 2000
            month, day = int(text[2:4]), int(text[4:6])
        elif len(text) >= 10:
            year, month, day = int(text[:4]), int(text[4:6]), int(text[6:8])
        else:
            return None
        return f"{year:04d}-{month:02d}-{day:02d}" if 1 <= month <= 12 and 1 <= day <= 31 else None
    except ValueError:
        return None


def parse_certificate(xml: bytes) -> dict | None:
    """What the app keeps of EricHoleZertifikatEigenschaften's answer: the signature
    certificate's validity and holder kind (the encryption certificate's when there is no
    signature one). Never the subject (its CN is the ELSTER account's id) or the issuer."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return None
    found = {_local(n.tag): n for n in root}
    node = found.get("Signaturzertifikateigenschaften")
    if node is None:  # an Element with no children is falsy: never `or` two of them
        node = found.get("Verschluesselungszertifikateigenschaften")
    if node is None:
        return None
    valid_until = _generalized_time(_text(node, "GueltigBis"))
    if valid_until is None:
        return None
    return {
        "valid_until": valid_until,
        "issued_on": _generalized_time(_text(node, "AusgestelltAm")),
        "id_kind": _text(node, "Identifikationsmerkmaltyp"),
        "registrant": _text(node, "Registrierertyp"),
        "token": _text(node, "TokenTyp"),
        "test": (_text(node, "Testzertifikat") or "").lower() == "true",
    }


def answer(kind: object, *, ok: bool, error: str | None = None, **values: object) -> dict:
    out = {
        "v": CONTRACT_VERSION,
        "kind": kind if isinstance(kind, str) else None,
        "ok": ok,
        "error": error,
        "stage": None,
        "code": None,
        "code_name": None,
        "code_text": None,
        "eric_version": None,
        "messages": [],
        "transfer_ticket": None,
        "server_codes": [],
        "pdfs": [],
        "files": [],
        "certificate": None,
    }
    out.update(values)
    if isinstance(out.get("code"), int):
        out["code_name"] = CODE_NAMES.get(out["code"])
    return out


def handle(raw: object, call=None) -> dict:
    """One request to one answer. `call` is the function that talks to ERiC (`call_eric`,
    or a stand-in in fake.py); it is reached only by a request the contract allows."""
    kind = raw.get("kind") if isinstance(raw, dict) else None
    if kind in KINDS and kind not in BUILT_KINDS:
        return answer(kind, ok=False, error="elster.not_built", stage="request")
    try:
        request = parse_request(raw)
    except LiveRefused as exc:
        return answer(kind, ok=False, error="elster.live_refused", stage="request", detail=str(exc))
    except BadRequest as exc:
        return answer(kind, ok=False, error="elster.bad_request", stage="request", detail=str(exc))
    return (call or call_eric)(request)


# --- The library: ctypes over ericapi.h (45.2.6.0) ---------------------------------------------


class _PrintParameters(ctypes.Structure):
    # eric_druck_parameter_t, version 4
    _fields_ = [
        ("version", ctypes.c_uint32),
        ("vorschau", ctypes.c_uint32),
        ("duplexDruck", ctypes.c_uint32),
        ("pdfName", ctypes.c_char_p),
        ("fussText", ctypes.c_char_p),
        ("pdfCallback", ctypes.c_void_p),
        ("pdfCallbackBenutzerdaten", ctypes.c_void_p),
    ]


class _CryptoParameters(ctypes.Structure):
    # eric_verschluesselungs_parameter_t, version 3
    _fields_ = [
        ("version", ctypes.c_uint32),
        ("zertifikatHandle", ctypes.c_uint32),
        ("pin", ctypes.c_char_p),
    ]


class Eric:
    """The loaded libericapi.so with the signatures of the functions the runner calls. Every
    restype is set: a buffer handle is a pointer and must not be cut to an int."""

    def __init__(self, home: str) -> None:
        lib = ctypes.CDLL(os.path.join(home, "libericapi.so"))
        p, u32, i, vp = ctypes.c_char_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_void_p
        signatures = {
            "EricInitialisiere": (i, [p, p]),
            "EricBeende": (i, []),
            "EricVersion": (i, [vp]),
            "EricHoleFehlerText": (i, [i, vp]),
            "EricRueckgabepufferErzeugen": (vp, []),
            "EricRueckgabepufferFreigeben": (i, [vp]),
            "EricRueckgabepufferInhalt": (vp, [vp]),
            "EricRueckgabepufferLaenge": (u32, [vp]),
            "EricGetHandleToCertificate": (i, [ctypes.POINTER(u32), ctypes.POINTER(u32), p]),
            "EricCloseHandleToCertificate": (i, [u32]),
            "EricPruefeZertifikatPin": (i, [p, p, u32]),
            "EricHoleZertifikatEigenschaften": (i, [u32, p, vp]),
            "EricBearbeiteVorgang": (
                i,
                [
                    p,
                    p,
                    u32,
                    ctypes.POINTER(_PrintParameters),
                    ctypes.POINTER(_CryptoParameters),
                    vp,
                    vp,
                ],
            ),
        }
        for name, (restype, argtypes) in signatures.items():
            function = getattr(lib, name)
            function.restype = restype
            function.argtypes = argtypes
        self.lib = lib

    def initialise(self, home: str, log_dir: str) -> int:
        return self.lib.EricInitialisiere(os.fsencode(home), os.fsencode(log_dir))

    def finish(self) -> int:
        return self.lib.EricBeende()

    def _new_buffer(self) -> int:
        handle = self.lib.EricRueckgabepufferErzeugen()
        if not handle:
            raise RuntimeError("EricRueckgabepufferErzeugen returned no buffer")
        return handle

    def _content(self, handle: int) -> bytes:
        length = self.lib.EricRueckgabepufferLaenge(handle)
        if not length:
            return b""
        return ctypes.string_at(self.lib.EricRueckgabepufferInhalt(handle), length)

    def version(self) -> str | None:
        handle = self._new_buffer()
        try:
            if self.lib.EricVersion(handle) != ERIC_OK:
                return None
            return parse_version(self._content(handle))
        finally:
            self.lib.EricRueckgabepufferFreigeben(handle)

    def error_text(self, code: int) -> str | None:
        handle = self._new_buffer()
        try:
            if self.lib.EricHoleFehlerText(code, handle) != ERIC_OK:
                return None
            return self._content(handle).decode("utf-8", errors="replace") or None
        finally:
            self.lib.EricRueckgabepufferFreigeben(handle)

    def open_certificate(self, path: str) -> tuple[int, int]:
        token, pin_support = ctypes.c_uint32(0), ctypes.c_uint32(0)
        code = self.lib.EricGetHandleToCertificate(
            ctypes.byref(token), ctypes.byref(pin_support), os.fsencode(path)
        )
        return code, token.value

    def close_certificate(self, token: int) -> None:
        self.lib.EricCloseHandleToCertificate(token)

    def check_pin(self, path: str, pin: str) -> int:
        """EricPruefeZertifikatPin on the signature key: ERIC_OK when the PIN opens it."""
        return self.lib.EricPruefeZertifikatPin(os.fsencode(path), pin.encode(), SIGNATURE_KEY)

    def certificate_properties(self, token: int, pin: str) -> tuple[int, bytes]:
        handle = self._new_buffer()
        try:
            code = self.lib.EricHoleZertifikatEigenschaften(token, pin.encode(), handle)
            return code, self._content(handle) if code == ERIC_OK else b""
        finally:
            self.lib.EricRueckgabepufferFreigeben(handle)

    def process(self, request: Request, certificate: int | None) -> tuple[int, bytes, bytes]:
        """EricBearbeiteVorgang once: (return code, ERiC's answer, the server's answer)."""
        print_parameters = None
        if request.print_pdf:
            print_parameters = _PrintParameters(
                version=4,
                vorschau=0 if request.kind == "send" else 1,
                duplexDruck=0,
                pdfName=os.fsencode(request.pdf_path),
                fussText=None,
                pdfCallback=None,
                pdfCallbackBenutzerdaten=None,
            )
        crypto = None
        if certificate is not None:
            crypto = _CryptoParameters(
                version=3, zertifikatHandle=certificate, pin=(request.pin or "").encode()
            )
        answer_buffer = self._new_buffer()
        server_buffer = self._new_buffer() if request.kind == "send" else None
        try:
            code = self.lib.EricBearbeiteVorgang(
                request.xml,
                request.data_type_version.encode(),
                request.flags,
                ctypes.byref(print_parameters) if print_parameters is not None else None,
                ctypes.byref(crypto) if crypto is not None else None,
                answer_buffer,
                server_buffer,
            )
            server = self._content(server_buffer) if server_buffer else b""
            return code, self._content(answer_buffer), server
        finally:
            self.lib.EricRueckgabepufferFreigeben(answer_buffer)
            if server_buffer:
                self.lib.EricRueckgabepufferFreigeben(server_buffer)


MEMORY_DIR = "/dev/shm"


class MemoryDirMissing(Exception):
    """/dev/shm is not writable: the certificate is never written to a disk folder."""


def _private_certificate(pfx: bytes, directory: str | None) -> str:
    """The certificate file in a private directory in memory (§4 „Using it“): the caller's
    `secret_dir` (created and deleted by process.run, so a killed child leaves nothing), else
    /dev/shm; MemoryDirMissing without it. Mode 0600. The caller deletes the file too."""
    if directory is None:
        if not os.access(MEMORY_DIR, os.W_OK):
            raise MemoryDirMissing  # never a disk folder (review of 15 Dec 2026)
        directory = MEMORY_DIR
    fd, path = tempfile.mkstemp(prefix="hausbuch-cert-", suffix=".pfx", dir=directory)
    with os.fdopen(fd, "wb") as handle:
        handle.write(pfx)
    return path


def _failed(kind: str, eric: Eric, stage: str, code: int, **values: object) -> dict:
    return answer(
        kind,
        ok=False,
        error="elster.certificate" if stage == "certificate" else "elster.eric_error",
        stage=stage,
        code=code,
        code_text=eric.error_text(code),
        **values,
    )


def _call_return(eric: Eric, request: Request, path: str | None, base: dict) -> dict:
    """validate and send: one EricBearbeiteVorgang, under the certificate for a send."""
    kind = request.kind
    token = None
    try:
        if kind == "send":
            code, token = eric.open_certificate(path or "")
            if code != ERIC_OK:
                token = None
                return _failed(kind, eric, "certificate", code, **base)
        started = time.monotonic()
        code, eric_answer, server_answer = eric.process(request, token)
        seconds_process = round(time.monotonic() - started, 3)
        ticket, server_codes = parse_server_answer(server_answer)
        files = []
        if server_answer.strip():
            with open(os.path.join(request.work_dir, SERVER_ANSWER_FILE), "wb") as handle:
                handle.write(server_answer)
            files.append(SERVER_ANSWER_FILE)
        ok = code == ERIC_OK or (request.hints and code == ERIC_GLOBAL_HINWEISE)
        pdfs = sorted(n for n in os.listdir(request.work_dir) if n.endswith(".pdf"))
        return answer(
            kind,
            ok=ok,
            error=None if ok else "elster.eric_error",
            stage="process",
            code=code,
            code_text=eric.error_text(code),
            messages=parse_eric_answer(eric_answer),
            transfer_ticket=ticket,
            server_codes=server_codes,
            pdfs=pdfs,
            files=files,
            seconds_process=seconds_process,
            **base,
        )
    finally:
        if token is not None:
            eric.close_certificate(token)


def _call_cert_check(eric: Eric, request: Request, path: str | None, base: dict) -> dict:
    """cert_check: the PIN against the signature key, then the certificate's properties."""
    kind = request.kind
    pin = request.pin or ""
    code = eric.check_pin(path or "", pin)
    if code != ERIC_OK:
        return _failed(kind, eric, "certificate", code, **base)
    code, token = eric.open_certificate(path or "")
    if code != ERIC_OK:
        return _failed(kind, eric, "certificate", code, **base)
    try:
        code, properties = eric.certificate_properties(token, pin)
    finally:
        eric.close_certificate(token)
    if code != ERIC_OK:
        return _failed(kind, eric, "certificate", code, **base)
    certificate = parse_certificate(properties)
    if certificate is None:
        return answer(
            kind,
            ok=False,
            error="elster.certificate",
            stage="certificate",
            code=code,
            detail="the certificate's properties could not be read",
            **base,
        )
    return answer(kind, ok=True, stage="process", code=ERIC_OK, certificate=certificate, **base)


# Each built kind's call; a later step's kind (permission, unlock, fetch) adds its row here
# and its parser in _PARSERS.
_CALLS = {"validate": _call_return, "send": _call_return, "cert_check": _call_cert_check}


def call_eric(request: Request) -> dict:
    """One call through the single-thread API, with every stage named."""
    kind = request.kind
    private_file = None
    try:
        try:
            eric = Eric(request.eric_home)
        except OSError as exc:
            # Not there, the wrong architecture or a missing system library: say which kind of
            # failure (the loader's message names a path, never data).
            return answer(
                kind, ok=False, error="elster.unavailable", stage="load", detail=str(exc)[:300]
            )
        started = time.monotonic()
        code = eric.initialise(request.eric_home, request.log_dir)
        seconds_init = round(time.monotonic() - started, 3)
        if code != ERIC_OK:
            return answer(
                kind,
                ok=False,
                error="elster.eric_error",
                stage="init",
                code=code,
                seconds_init=seconds_init,
            )
        try:
            base = {"eric_version": eric.version(), "seconds_init": seconds_init}
            path = request.certificate_path
            if request.certificate_pfx is not None:
                try:
                    private_file = path = _private_certificate(
                        request.certificate_pfx, request.secret_dir
                    )
                except MemoryDirMissing:
                    return answer(
                        kind, ok=False, error="elster.memory_dir_missing", stage="certificate"
                    )
            return _CALLS[kind](eric, request, path, base)
        finally:
            eric.finish()
    finally:
        if private_file is not None:
            with contextlib.suppress(OSError):
                os.unlink(private_file)


def main() -> int:
    # ERiC is a C library: anything it prints must not end up inside the JSON answer, so the
    # answer goes to a private copy of stdout and fd 1 points at stderr from here on.
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    started = time.monotonic()
    try:
        raw = json.loads(sys.stdin.buffer.read() or b"null")
    except ValueError:
        result = answer(
            None,
            ok=False,
            error="elster.bad_request",
            stage="request",
            detail="the request is not JSON",
        )
    else:
        try:
            result = handle(raw)
        except Exception as exc:  # the one answer is always written
            traceback.print_exc()  # to stderr: process.run keeps its tail, never logged
            result = answer(
                raw.get("kind") if isinstance(raw, dict) else None,
                ok=False,
                error="elster.runner_failed",
                detail=type(exc).__name__,
            )
    result["seconds"] = round(time.monotonic() - started, 3)
    result["peak_rss_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    out.write(json.dumps(result, ensure_ascii=False))
    out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
