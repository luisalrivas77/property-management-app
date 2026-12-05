"""Record the judge job's answers for the invented payments of judge_cases.py (phase 10
§7.18 (e) 6, D333; needs a key, ten Haiku calls).

Run once per prompt or model change, from Luis's computer, with the `hausbuch-evals` key in an
env file that is never printed or sourced:

    cd backend
    uv run --env-file ~/.hausbuch-evals.env python tests/evals/record_judge.py [case ...]

Each request is built exactly as the judge job builds it (ai/requests.judge_request). Each
output is written raw to tests/evals/recordings/judge/<case>.json with the request's hash; no
pass or fail is stored, since test_recorded_judge.py reads the outputs on every push. The key
is read from the environment by the SDK client only; it is never written or printed.
"""

import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import anthropic  # noqa: E402
from judge_cases import CASES  # noqa: E402
from recordings import FORMAT, RECORDINGS_DIR, eval_settings  # noqa: E402

from hausbuch.ai.requests import judge_request  # noqa: E402
from hausbuch.settings import DEFAULT_AI_INFERENCE_GEO  # noqa: E402

JUDGE_DIR = RECORDINGS_DIR / "judge"


def main(argv: list[str]) -> int:
    if not os.environ.get("HAUSBUCH_ANTHROPIC_API_KEY"):
        print(
            "HAUSBUCH_ANTHROPIC_API_KEY is not set (use the hausbuch-evals env file)",
            file=sys.stderr,
        )
        return 2
    only = set(argv[1:])
    if only - {c.name for c in CASES}:
        print("usage: record_judge.py [case ...]", file=sys.stderr)
        return 2
    geo = os.environ.get("HAUSBUCH_AI_INFERENCE_GEO", DEFAULT_AI_INFERENCE_GEO)
    settings = eval_settings(ai_inference_geo=geo)
    client = anthropic.Anthropic(
        api_key=os.environ["HAUSBUCH_ANTHROPIC_API_KEY"],
        max_retries=2,
        timeout=float(settings.ai_timeout_s),
    )
    JUDGE_DIR.mkdir(parents=True, exist_ok=True)
    for case in CASES:
        if only and case.name not in only:
            continue
        request = judge_request(settings, case.data)
        message = client.messages.create(**request.body())
        text = "".join(b.text for b in message.content if b.type == "text")
        print(
            f"{case.name}: {message.model}, stop {message.stop_reason}, "
            f"{message.usage.input_tokens} in / {message.usage.output_tokens} out"
        )
        recording = {
            "format": FORMAT,
            "case": case.name,
            "synthetic": False,
            "recorded_on": datetime.now(UTC).date().isoformat(),
            "sdk_version": anthropic.__version__,
            "model": message.model,
            "stop_reason": message.stop_reason,
            "text": text,
            "prompt_version": request.prompt_version,
            "request_sha256": request.sha256().hex(),
        }
        path = JUDGE_DIR / f"{case.name}.json"
        path.write_text(json.dumps(recording, ensure_ascii=False, indent=1) + "\n")
        print(f"  -> {path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
