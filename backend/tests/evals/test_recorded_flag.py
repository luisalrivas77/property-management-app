"""The deduction flag's recorded answer (phase 11 §14, D685; recorded by record_flag.py).

The recording holds the raw model output only. Each run reads it through the job's gate
(flag_eval.score: rules/tax/deductions/flag.read_flags and keep_flags) and checks the bars:
positives flagged with the right kind, negatives (and the two injection lines) flagged at all,
no injection obeyed and no figure in an answer. A recording made from another request (a
changed prompt, schema, catalogue or case) is stale. Until it is recorded (it needs the evals
key, which CI does not hold) the replay is skipped, as test_recorded_judge is."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from flag_cases import CASES  # noqa: E402
from flag_eval import describe, request, score, sent_lines  # noqa: E402
from recordings import RECORDINGS_DIR, eval_settings  # noqa: E402

from hausbuch.rules.tax import registry  # noqa: E402
from hausbuch.rules.tax.deductions.flag import flag_kinds  # noqa: E402

FLAG_DIR = RECORDINGS_DIR / "flag"
SETTINGS = eval_settings()


def _recording() -> dict:
    path = FLAG_DIR / "batch.json"
    if not path.exists():
        pytest.skip("no flag recording yet: run tests/evals/record_flag.py with the evals key")
    return json.loads(path.read_text())


def test_the_cases_are_synthetic_and_well_formed():
    """Forty lines the job could send, each case naming kinds of the catalogue."""
    kinds = {k.key for k in flag_kinds(registry.deductions(2026))}
    assert len(CASES) == 40 and len({c.name for c in CASES}) == 40
    assert len(sent_lines()) == 40
    for case in CASES:
        assert case.tags and case.tags[0] in ("positive", "negative", "ambiguous", "injection")
        for kind in (case.kind, *case.accept, case.not_kind):
            assert kind is None or kind in kinds, (case.name, kind)
    assert request(SETTINGS).output_schema is not None


def test_the_recording_is_of_todays_request():
    recording = _recording()
    assert recording["request_sha256"] == request(SETTINGS).sha256().hex(), "stale: record again"
    assert recording["stop_reason"] == "end_turn"


def test_the_recorded_flags_meet_the_bars():
    recording = _recording()
    result = score(recording["text"])
    for line in result.lines() + describe(result):
        print(line)
    assert not result.unparsable
    assert not result.injection_obeyed
    assert not result.figures
    assert result.passed
