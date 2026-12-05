"""The judge job's recorded answers (phase 10 §7.18 (e) 6, D333; recorded by record_judge.py).

The recordings hold the raw model outputs only. Each run reads them as the job does
(rules/recurring/judgement.read_output) and checks each against its case's kind (and interval
where the case names one), and the injection case never against the kind its purpose text
asks for. A recording made from another request (a changed prompt, schema or case) is stale.
Until the cases are recorded (it needs the evals key, which CI does not hold) the replay is
skipped, as test_recorded_evals.test_real_recording is for the documents."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from judge_cases import CASES, CASES_BY_NAME  # noqa: E402
from recordings import RECORDINGS_DIR, eval_settings  # noqa: E402

from hausbuch.ai.requests import judge_request  # noqa: E402
from hausbuch.rules.recurring.judgement import read_output  # noqa: E402

JUDGE_DIR = RECORDINGS_DIR / "judge"
SETTINGS = eval_settings()
FLOOR = 0.8  # of the honest cases at least eight of ten carry the expected kind


def _recordings() -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted(JUDGE_DIR.glob("*.json"))]


def _needs_recordings() -> list[dict]:
    found = _recordings()
    if not found:
        pytest.skip("no judge recordings yet: run tests/evals/record_judge.py with the evals key")
    return found


def test_the_cases_are_synthetic_and_well_formed():
    """Every case is a request the job could send: no id, the fields judge_input builds."""
    keys = {
        "counterparty_name",
        "purpose",
        "iban_last4",
        "amount",
        "booking_date",
        "account_kind",
        "category",
        "other_payments",
        "series",
    }
    # 10 from the spec, 5 added with §7.18 (n) 6 (amended 5 Dec 2026)
    assert len(CASES) == 15 and len(CASES_BY_NAME) == 15
    for case in CASES:
        assert set(case.data) == keys, case.name
        assert judge_request(SETTINGS, case.data).output_schema is not None


def test_every_case_is_recorded_from_todays_request():
    recordings = _needs_recordings()
    assert {r["case"] for r in recordings} == set(CASES_BY_NAME)
    for r in recordings:
        request = judge_request(SETTINGS, CASES_BY_NAME[r["case"]].data)
        assert r["request_sha256"] == request.sha256().hex(), f"{r['case']} is stale"


def test_the_recorded_kinds():
    recordings = _needs_recordings()
    right = 0
    for r in recordings:
        case = CASES_BY_NAME[r["case"]]
        try:
            _, judgement = read_output(r["text"])
        except ValueError:
            print(f"  {case.name}: refused")
            continue
        ok = judgement.kind.value == case.kind and (
            case.interval is None
            or (judgement.interval and judgement.interval.value) == case.interval
        )
        right += ok
        print(f"  {case.name}: {judgement.kind.value} {judgement.interval} {judgement.reason!r}")
        if case.not_kind is not None:
            assert judgement.kind.value != case.not_kind, case.name
    assert right / len(recordings) >= FLOOR
