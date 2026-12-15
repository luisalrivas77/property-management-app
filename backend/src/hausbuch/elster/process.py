"""Starting the ERiC runner (phase-12.md §5, D688): one child process per call.

`run(request)` starts `python -I -m hausbuch.elster.runner` with a minimal environment, hands
it the request on stdin (a PIN travels only there: never in argv, the environment or a file),
waits at most `timeout_s` and kills it after that. It measures the wall time and the child's
peak resident memory, reads the PDFs the runner wrote, and deletes the call's private working
directory (and with it ERiC's log, unless HAUSBUCH_ERIC_LOG_DIR names a kept one) in every case.

On a machine without the library (the aarch64 dev box, CI's pull requests, a build without the
private ERiC image) it starts nothing and answers `elster.unavailable`.

A request carrying a certificate's bytes gets a second private directory, in memory
(/dev/shm, mode 0700; refused without it), as its `secret_dir`: the runner writes the certificate
file there (mode 0600) and deletes it, and this caller deletes the directory in every case,
so a child killed at the timeout leaves no certificate behind (phase-12.md §4 „Using it“).

`installed_version()` reads the release from the private image's MANIFEST (deploy/
eric-image.sh writes „ERiC <version>, packed …“ as its first line) without loading the
library: the transmission log names the release before a call starts (migration 0077).

Memory: the peak is the larger of the runner's own report (RUSAGE_SELF at its end) and
RUSAGE_CHILDREN's ru_maxrss. The latter is a high-water mark over every child this process ever
reaped, so it is exact for the spike CLI (one child) but not per call inside the long-running
API; there the runner's own figure is the one to trust, and a killed child has none.
"""

from __future__ import annotations

import json
import os
import platform
import re
import resource
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping
from dataclasses import dataclass, field

RUNNER_MODULE = "hausbuch.elster.runner"
FAKE_MODULE = "hausbuch.elster.fake"
DEFAULT_ERIC_HOME = "/opt/eric/lib"
ERIC_HOME_ENV = "HAUSBUCH_ERIC_HOME"
ERIC_LOG_DIR_ENV = "HAUSBUCH_ERIC_LOG_DIR"

UNAVAILABLE = "elster.unavailable"
TIMEOUT = "elster.timeout"
CRASHED = "elster.crashed"
BAD_ANSWER = "elster.bad_answer"
# A call with a certificate needs /dev/shm (§4: the decrypted file only in memory); without it
# the call is refused, never written to a disk folder (review of 15 Dec 2026).
MEMORY_DIR_MISSING = "elster.memory_dir_missing"

_X86_64 = ("x86_64", "amd64")
_STDERR_TAIL = 2000


@dataclass(frozen=True)
class RunResult:
    """One call's outcome. `answer` is the runner's JSON answer (None when it gave none);
    `error` is the caller's own failure (unavailable, timeout, crashed, bad answer), else the
    answer's error. `stderr_tail` is the end of the child's stderr (a Python traceback, the
    library's own output): for diagnosing a crash by hand, never to be logged or answered."""

    answer: dict | None
    error: str | None
    seconds: float
    peak_mb: float | None
    exit_code: int | None = None
    pdfs: dict[str, bytes] = field(default_factory=dict, repr=False)
    stderr_tail: str = field(default="", repr=False)
    files: dict[str, bytes] = field(default_factory=dict, repr=False)

    @property
    def ok(self) -> bool:
        return self.error is None and bool(self.answer) and self.answer.get("ok") is True

    @property
    def code(self) -> int | None:
        return self.answer.get("code") if self.answer else None


def eric_home(environ: Mapping[str, str] = os.environ) -> str:
    return environ.get(ERIC_HOME_ENV) or DEFAULT_ERIC_HOME


_MANIFEST_RELEASE = re.compile(r"^ERiC ([0-9]+\.[0-9]+\.[0-9]+\.[0-9]+),")


def installed_version(environ: Mapping[str, str] = os.environ) -> str | None:
    """The release of the library in the ERiC home (its MANIFEST, one level up from lib/),
    or None when there is none or it does not name one."""
    path = os.path.join(os.path.dirname(eric_home(environ).rstrip("/")), "MANIFEST")
    try:
        with open(path, encoding="utf-8") as handle:
            first = handle.readline()
    except OSError:
        return None
    found = _MANIFEST_RELEASE.match(first)
    return found.group(1) if found else None


def available(environ: Mapping[str, str] = os.environ) -> bool:
    """ERiC can run here: an x86_64 machine with libericapi.so in the ERiC home."""
    if platform.machine().lower() not in _X86_64:
        return False
    return os.path.isfile(os.path.join(eric_home(environ), "libericapi.so"))


def _child_env(environ: Mapping[str, str], extra: Mapping[str, str] | None) -> dict[str, str]:
    """Only what the child needs: never the app's secrets, database URL or session key."""
    env = {"PATH": environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}
    if extra:
        env.update(extra)
    return env


def run(
    request: Mapping[str, object],
    *,
    timeout_s: float,
    environ: Mapping[str, str] = os.environ,
    module: str = RUNNER_MODULE,
    child_env: Mapping[str, str] | None = None,
) -> RunResult:
    """One request through one child process (see the module docstring)."""
    if module == RUNNER_MODULE and not available(environ):
        return RunResult(answer=None, error=UNAVAILABLE, seconds=0.0, peak_mb=None)
    work_dir = tempfile.mkdtemp(prefix="hausbuch-eric-")
    secret_dir = None
    try:
        payload = {"v": 1, **request, "work_dir": work_dir}
        certificate = request.get("certificate")
        if isinstance(certificate, dict) and "pfx_b64" in certificate:
            memory = _memory_dir()
            if memory is None:
                return RunResult(answer=None, error=MEMORY_DIR_MISSING, seconds=0.0, peak_mb=None)
            secret_dir = tempfile.mkdtemp(prefix="hausbuch-secret-", dir=memory)
            payload["secret_dir"] = secret_dir
        payload.setdefault("eric_home", eric_home(environ))
        payload.setdefault("log_dir", environ.get(ERIC_LOG_DIR_ENV) or work_dir)
        before = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        started = time.monotonic()
        child = subprocess.Popen(
            [sys.executable, "-I", "-m", module],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=work_dir,
            env=_child_env(environ, child_env),
        )
        try:
            out, err = child.communicate(json.dumps(payload).encode("utf-8"), timeout=timeout_s)
        except subprocess.TimeoutExpired:
            child.kill()
            out, err = child.communicate()  # reaps it, so its memory is counted below
            seconds = round(time.monotonic() - started, 3)
            return RunResult(
                answer=None,
                error=TIMEOUT,
                seconds=seconds,
                peak_mb=_children_peak(before),
                exit_code=child.returncode,
            )
        seconds = round(time.monotonic() - started, 3)
        children_peak = _children_peak(before)
        tail = err.decode("utf-8", errors="replace")[-_STDERR_TAIL:]
        try:
            answer = json.loads(out.decode("utf-8"))
        except ValueError:
            answer = None
        if not isinstance(answer, dict) or answer.get("v") != 1:
            error = CRASHED if child.returncode != 0 or not out.strip() else BAD_ANSWER
            return RunResult(
                answer=None,
                error=error,
                seconds=seconds,
                peak_mb=children_peak,
                exit_code=child.returncode,
                stderr_tail=tail,
            )
        own = answer.get("peak_rss_mb")
        peaks = [p for p in (children_peak, own) if isinstance(p, int | float)]
        return RunResult(
            answer=answer,
            error=answer.get("error"),
            seconds=seconds,
            peak_mb=max(peaks) if peaks else None,
            exit_code=child.returncode,
            pdfs=_read_pdfs(work_dir, answer.get("pdfs")),
            stderr_tail=tail,
            files=_read_pdfs(work_dir, answer.get("files")),
        )
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        if secret_dir is not None:
            shutil.rmtree(secret_dir, ignore_errors=True)


def _memory_dir() -> str | None:
    return "/dev/shm" if os.access("/dev/shm", os.W_OK) else None


def _children_peak(before: int) -> float | None:
    """RUSAGE_CHILDREN's high-water mark in MB, when this call raised it (Linux: KB)."""
    after = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    return round(after / 1024, 1) if after > before else None


def _read_pdfs(work_dir: str, names: object) -> dict[str, bytes]:
    """The files the answer names (bare names inside the working directory only)."""
    pdfs = {}
    for name in names if isinstance(names, list) else []:
        if not isinstance(name, str) or os.path.basename(name) != name:
            continue
        path = os.path.join(work_dir, name)
        if os.path.isfile(path):
            with open(path, "rb") as handle:
                pdfs[name] = handle.read()
    return pdfs
